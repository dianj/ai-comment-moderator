"""Settings, read once at import from environment variables.

A local .env file (git-ignored, see .env.example) fills in the ones that are not set.
Tests set MODERATOR_SKIP_DOTENV so a developer's .env cannot change their results.
"""
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
if not os.environ.get("MODERATOR_SKIP_DOTENV"):
    load_dotenv(ROOT / ".env")

INDEX_HTML = ROOT / "index.html"

# LLM (any OpenAI-compatible server; LM Studio by default)
LLM_BASE_URL = os.environ.get("LMSTUDIO_URL", "http://localhost:1235/v1")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "lm-studio")
MODEL_NAME = os.environ.get("MODERATION_MODEL", "gemma-4-26b-a4b-it")
# "none" skips the model's hidden reasoning (seconds instead of a minute per comment);
# an empty value leaves the model's default. See evals/results for the measured trade-off.
REASONING_EFFORT = os.environ.get("LLM_REASONING_EFFORT", "none")
LLM_TIMEOUT_S = float(os.environ.get("LLM_TIMEOUT_S", "120"))

# Decision gate: a calibrated second opinion before anything is published or rejected automatically
# (docs/DECISIONS.md). 0 = the policy decides from the main verdict alone, as before.
DECISION_GATE = os.environ.get("DECISION_GATE", "1") == "1"
CALIBRATION_DIR = ROOT / os.environ.get("CALIBRATION_DIR", "evals/decisions/calibration")  # relative to the repo

# Storage
DB_PATH = os.environ.get("MODERATION_DB", str(ROOT / "moderation.db"))

# Abuse limits
MAX_AUTHOR_CHARS = 80
MAX_COMMENT_CHARS = int(os.environ.get("MAX_COMMENT_CHARS", "2000"))
RATE_LIMIT_PER_MINUTE = int(os.environ.get("RATE_LIMIT_PER_MINUTE", "10"))

# Repeat offenders (moderator/strikes.py): rejected comments are not stored; the Nth rejection within the window
# blocks the visitor (a keyed hash of the IP) for BLOCK_HOURS.
STRIKE_WINDOW_H = int(os.environ.get("STRIKE_WINDOW_H", "24"))
BLOCK_AFTER_REJECTIONS = max(2, int(os.environ.get("BLOCK_AFTER_REJECTIONS", "4")))
BLOCK_HOURS = int(os.environ.get("BLOCK_HOURS", "24"))

# Policy: what each category means for the comment, and the toxicity from which a person checks what would be
# published. A versioned file (policies/*.toml); the default is policies/default.toml. Relative to the repo.
POLICY_FILE = ROOT / os.environ.get("MODERATION_POLICY", "policies/default.toml")

# Admin endpoints need a token in the X-Admin-Token header. ADMIN_TOKENS="maria:<token>,ivan:<token>" gives each
# moderator a token, and the name goes into the audit log with every override or deletion. Without it, ADMIN_TOKEN is
# the single moderator "admin"; without either, a random token is generated at start-up and printed to the console,
# so the admin panel is never left open.


def parse_name_tokens(value: str, variable: str) -> dict[str, str]:
    """"name:token,name:token" -> {name: token}. Names and tokens must be unique; tokens at least 8 characters."""
    tokens: dict[str, str] = {}
    for item in value.split(","):
        name, sep, token = (part.strip() for part in item.partition(":"))
        if not sep or not name or len(token) < 8:
            raise ValueError(f"{variable}: expected name:token (token of 8+ characters), got {item.strip()!r}")
        if name in tokens or token in tokens.values():
            raise ValueError(f"{variable}: duplicate name or token for {name!r}")
        tokens[name] = token
    return tokens


def parse_admin_tokens(value: str) -> dict[str, str]:
    return parse_name_tokens(value, "ADMIN_TOKENS")


def parse_webhooks(value: str, sites: dict[str, str]) -> dict[str, str]:
    """"site:https://...,site:https://..." -> {site: url}, for sites listed in CLIENT_SITES only."""
    urls: dict[str, str] = {}
    for item in value.split(","):
        site, _, url = (part.strip() for part in item.partition(":"))
        if site not in sites:
            raise ValueError(f"CLIENT_WEBHOOKS: unknown site {site!r} (add it to CLIENT_SITES first)")
        if not url.startswith(("http://", "https://")):
            raise ValueError(f"CLIENT_WEBHOOKS: {site}: the URL must start with http:// or https://")
        urls[site] = url
    return urls


ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN") or secrets.token_urlsafe(16)
if os.environ.get("ADMIN_TOKENS"):
    ADMIN_TOKENS = parse_admin_tokens(os.environ["ADMIN_TOKENS"])
else:
    ADMIN_TOKENS = {"admin": ADMIN_TOKEN}
    if not os.environ.get("ADMIN_TOKEN"):
        _banner = "=" * 64
        print(f"\n{_banner}\n  Admin token for this run: {ADMIN_TOKEN}\n"
              f"  Set ADMIN_TOKEN in .env to keep the same token between restarts.\n{_banner}\n", flush=True)

# Key for the hashes of personal data in the audit log. Empty = a random key kept in the database (audit_meta).
AUDIT_HASH_KEY = os.environ.get("AUDIT_HASH_KEY", "")

# Client sites (a blog's WordPress, through integrations/wordpress) call POST /api/v1/moderate with their key in the
# X-API-Key header: CLIENT_SITES="myblog:<key>". Unset = the endpoint refuses every call. CLIENT_WEBHOOKS
# ="myblog:https://..." is where a moderator's later decision on that site's comment is sent, signed with the key.
CLIENT_SITES = parse_name_tokens(os.environ["CLIENT_SITES"], "CLIENT_SITES") if os.environ.get("CLIENT_SITES") else {}
CLIENT_WEBHOOKS = (parse_webhooks(os.environ["CLIENT_WEBHOOKS"], CLIENT_SITES)
                   if os.environ.get("CLIENT_WEBHOOKS") else {})
CLIENT_RATE_LIMIT_PER_MINUTE = int(os.environ.get("CLIENT_RATE_LIMIT_PER_MINUTE", "120"))
