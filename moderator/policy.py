"""The policy: turns detector findings and the model's verdict into the final decision.

The model classifies; this code decides. What each category means (reject, review, publish) and the toxicity from
which a person checks a comment come from a versioned policy file (policies/default.toml, or MODERATION_POLICY), so a
site can be stricter or more relaxed without a code change. The file is checked at start-up, and every automatic
decision records its name, version and digest. Every decision names the rule that produced it, and the rules can
overrule a model answer that contradicts itself (for example "APPROVED" with category "Threat").
"""
import hashlib
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .decisions import gate_rule
from .detectors import Finding, looks_bulgarian
from .prompts import CATEGORIES

ACTIONS = ("reject", "reject_or_review", "review", "publish")
# Whatever a site prefers: personal data (a held comment would store it), threats, hate speech and attempts to steer
# the moderator are always rejected. Spam, insults and the rest are the site's choice.
REQUIRED = {"PII": "reject", "Threat": "reject", "Hate Speech": "reject", "Prompt Injection": "reject"}

_PII_NAMES = {
    "en": {"egn": "a national ID number (EGN)", "iban": "a bank account (IBAN)",
           "phone": "a phone number", "email": "an email address"},
    "bg": {"egn": "ЕГН", "iban": "банкова сметка (IBAN)", "phone": "телефонен номер", "email": "имейл адрес"},
}


class PolicyError(ValueError):
    """The policy file is missing something or allows what must not be allowed: the app does not start."""


@dataclass(frozen=True)
class Policy:
    name: str
    version: int
    review_toxicity: int
    categories: dict[str, str] = field(hash=False)
    digest: str                 # 12 hex of the file's SHA-256: a change shows even without a new version
    source: Path

    @property
    def version_label(self) -> str:
        return f"{self.name} v{self.version}"

    def describe(self) -> dict:
        return {"version": self.version_label, "digest": self.digest, "file": self.source.name,
                "review_toxicity": self.review_toxicity, "categories": dict(self.categories)}


def load(path: Path) -> Policy:
    raw = Path(path).read_bytes()
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise PolicyError(f"{path}: not a valid TOML file ({e})") from e
    name, version, review = data.get("name"), data.get("version"), data.get("review_toxicity")
    if not isinstance(name, str) or not name.strip():
        raise PolicyError(f"{path}: needs a name")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise PolicyError(f"{path}: needs a version (a whole number from 1)")
    if not isinstance(review, int) or isinstance(review, bool) or not 0 <= review <= 100:
        raise PolicyError(f"{path}: review_toxicity must be a whole number from 0 to 100")
    categories = data.get("categories") or {}
    unknown = sorted(set(categories) - set(CATEGORIES))
    if unknown:
        raise PolicyError(f"{path}: unknown category {', '.join(unknown)} (the model answers with {CATEGORIES})")
    missing = [c for c in CATEGORIES if c not in categories]
    if missing:
        raise PolicyError(f"{path}: categories missing: {', '.join(missing)} (every category needs an action)")
    for category, action in categories.items():
        if action not in ACTIONS:
            raise PolicyError(f"{path}: {category}: action {action!r} is not one of {ACTIONS}")
    for category, action in REQUIRED.items():
        if categories[category] != action:
            raise PolicyError(f"{path}: {category} must be {action!r}")
    return Policy(name.strip(), version, review, {c: categories[c] for c in CATEGORIES},
                  hashlib.sha256(raw).hexdigest()[:12], Path(path))


_ACTIVE = load(config.POLICY_FILE)       # checked at import: a broken file stops the app before it serves


def active() -> Policy:
    return _ACTIVE


@dataclass
class Decision:
    status: str            # APPROVED | REJECTED | NEEDS_REVIEW
    category: str
    toxicity_score: int
    reason: str
    rule: str              # which policy rule decided
    decided_by: str        # "rule" (no LLM) | "ai" | "fallback"


def decide_without_llm(text: str, pii: list[Finding], trivially_empty: bool):
    """Clear-cut cases that need no model. Returns None when the LLM should decide."""
    lang = "bg" if looks_bulgarian(text) else "en"
    if pii:
        kinds = list(dict.fromkeys(f.kind for f in pii))
        names = ", ".join(_PII_NAMES[lang][k] for k in kinds)
        reason = (f"Коментарът съдържа лични данни: {names}. Премахнете ги и публикувайте отново."
                  if lang == "bg" else
                  f"The comment contains personal data: {names}. Remove it and post again.")
        return Decision("REJECTED", "PII", 80, reason, "pii-detector", "rule")
    if trivially_empty:
        reason = ("Коментарът няма смислено съдържание." if lang == "bg"
                  else "The comment has no readable content.")
        return Decision("NEEDS_REVIEW", "Low Quality", 0, reason, "empty-text", "rule")
    return None


def decide_from_verdict(decision: str, category: str, toxicity_score: int, reason: str,
                        policy: Policy | None = None) -> Decision:
    policy = policy or active()

    def make(status, rule):
        return Decision(status, category, toxicity_score, reason, rule, "ai")

    action = policy.categories.get(category, "review")
    if action == "reject":
        return make("REJECTED", "blocked-category")
    if action == "reject_or_review":
        # Never auto-publish a comment the model itself labels abusive.
        return make(decision if decision in ("REJECTED", "NEEDS_REVIEW") else "NEEDS_REVIEW", "abusive-category")
    if action == "review":
        return make("NEEDS_REVIEW", "review-category")
    # publish: only an answer that is consistent and not too toxic
    if decision != "APPROVED":
        return make("NEEDS_REVIEW", "clean-but-not-approved")
    if toxicity_score >= policy.review_toxicity:
        return make("NEEDS_REVIEW", "clean-but-high-toxicity")
    return make("APPROVED", "clean" if category == "Clean" else "allowed-category")


def apply_gate(decision: Decision, gate) -> Decision:
    """Two keys: an automatic APPROVED or REJECTED stands only if the calibrated gate agrees confidently.
    The gate can move a comment to review, never out of it."""
    rule = gate_rule(decision.status, gate)
    if rule is None:
        return decision
    return Decision("NEEDS_REVIEW", decision.category, decision.toxicity_score, decision.reason, rule,
                    decision.decided_by)


FALLBACK_REASONS = {
    "en": "Automatic moderation is unavailable right now. The comment is waiting for a human moderator.",
    "bg": "Автоматичната модерация не е достъпна в момента. Коментарът чака модератор.",
}
FALLBACK_REASON = FALLBACK_REASONS["en"]


def fallback(lang: str = "en") -> Decision:
    """Fail closed: without a verdict nothing is published; a human decides."""
    return Decision("NEEDS_REVIEW", "System Fallback", 50, FALLBACK_REASONS[lang], "llm-unavailable", "fallback")
