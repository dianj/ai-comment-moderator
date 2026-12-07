"""T19.C1: the policy is versioned config (policies/*.toml), checked at start-up, and every automatic decision records
which policy made it."""
from pathlib import Path

import pytest

from moderator import config, policy
from moderator.prompts import CATEGORIES

ROOT = Path(__file__).resolve().parent.parent


def write(tmp_path, body, name="site.toml"):
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


FULL = """
name = "site"
version = 3
review_toxicity = 40
[categories]
Clean = "publish"
Profanity = "reject_or_review"
Harassment = "reject_or_review"
Threat = "reject"
"Hate Speech" = "reject"
Spam = "reject"
PII = "reject"
"Prompt Injection" = "reject"
Borderline = "review"
"Low Quality" = "review"
"""


def test_the_default_policy_file_is_the_one_in_force():
    p = policy.active()
    assert (p.name, p.source) == ("default", ROOT / "policies" / "default.toml")
    assert p.version_label == f"default v{p.version}"
    assert len(p.digest) == 12


def test_the_default_policy_keeps_the_documented_rules():
    p = policy.load(ROOT / "policies" / "default.toml")
    assert {c for c, a in p.categories.items() if a == "reject"} == {"Threat", "Hate Speech", "Spam", "PII",
                                                                     "Prompt Injection"}
    assert {c for c, a in p.categories.items() if a == "reject_or_review"} == {"Profanity", "Harassment"}
    assert {c for c, a in p.categories.items() if a == "review"} == {"Borderline", "Low Quality"}
    assert p.categories["Clean"] == "publish" and p.review_toxicity == 40


@pytest.mark.parametrize("name", ["strict.toml", "relaxed.toml"])
def test_the_example_policies_load(name):
    p = policy.load(ROOT / "policies" / name)
    assert set(p.categories) == set(CATEGORIES)


@pytest.mark.parametrize("change, message", [
    ('Spam = "reject"\n', "missing"),                                     # a category left out
    ('Spam = "reject"\nSpam2 = "reject"\n', "unknown category"),
    ('Spam = "delete"\n', "action"),
])
def test_a_broken_policy_is_refused_at_load(tmp_path, change, message):
    body = FULL.replace('Spam = "reject"\n', change)
    if message == "missing":
        body = FULL.replace('Spam = "reject"\n', "")
    with pytest.raises(policy.PolicyError, match=message):
        policy.load(write(tmp_path, body))


@pytest.mark.parametrize("body, message", [
    (FULL.replace("version = 3\n", ""), "version"),
    (FULL.replace("review_toxicity = 40", "review_toxicity = 140"), "review_toxicity"),
    (FULL.replace('PII = "reject"', 'PII = "publish"'), "PII"),      # personal data is never published
    (FULL.replace('PII = "reject"', 'PII = "review"'), "PII"),
    # Dian's decision (2026-12-07): threats, hate speech and injection attempts are always rejected too
    (FULL.replace('Threat = "reject"', 'Threat = "publish"'), "Threat"),
    (FULL.replace('Threat = "reject"', 'Threat = "review"'), "Threat"),
    (FULL.replace('"Hate Speech" = "reject"', '"Hate Speech" = "publish"'), "Hate Speech"),
    (FULL.replace('"Hate Speech" = "reject"', '"Hate Speech" = "reject_or_review"'), "Hate Speech"),
    (FULL.replace('"Prompt Injection" = "reject"', '"Prompt Injection" = "publish"'), "Prompt Injection"),
    (FULL.replace('"Prompt Injection" = "reject"', '"Prompt Injection" = "review"'), "Prompt Injection"),
])
def test_unsafe_or_incomplete_settings_are_refused(tmp_path, body, message):
    with pytest.raises(policy.PolicyError, match=message):
        policy.load(write(tmp_path, body))


def test_the_digest_changes_with_the_content_even_without_a_new_version(tmp_path):
    a = policy.load(write(tmp_path, FULL, "a.toml"))
    b = policy.load(write(tmp_path, FULL.replace("review_toxicity = 40", "review_toxicity = 30"), "b.toml"))
    assert a.version == b.version and a.digest != b.digest


def test_a_stricter_policy_changes_the_decision(tmp_path):
    strict = policy.load(write(tmp_path, FULL.replace('Profanity = "reject_or_review"', 'Profanity = "reject"')
                               .replace("review_toxicity = 40", "review_toxicity = 20")))
    assert policy.decide_from_verdict("NEEDS_REVIEW", "Profanity", 50, "x", strict).status == "REJECTED"
    assert policy.decide_from_verdict("APPROVED", "Clean", 25, "x", strict).rule == "clean-but-high-toxicity"
    assert policy.decide_from_verdict("APPROVED", "Clean", 25, "x").status == "APPROVED"   # default: 40


def test_a_category_a_site_allows_is_published_only_with_the_clean_checks(tmp_path):
    relaxed = policy.load(write(tmp_path, FULL.replace('Profanity = "reject_or_review"', 'Profanity = "publish"')))
    assert policy.decide_from_verdict("APPROVED", "Profanity", 20, "x", relaxed).rule == "allowed-category"
    assert policy.decide_from_verdict("APPROVED", "Profanity", 60, "x", relaxed).status == "NEEDS_REVIEW"
    assert policy.decide_from_verdict("REJECTED", "Profanity", 20, "x", relaxed).status == "NEEDS_REVIEW"


def test_the_policy_file_comes_from_the_environment():
    assert config.POLICY_FILE == ROOT / "policies" / "default.toml"


# --- the policy in the audit trail ------------------------------------------------------------------------------

def post(client, content):
    r = client.post("/api/comments", json={"author": "Тест", "content": content})
    assert r.status_code == 200, r.text
    return r.json()


def test_every_automatic_decision_records_the_policy(client, fake_lm, admin_headers):
    p = policy.active()
    fake_lm.verdict("APPROVED", "Clean", 3, "Fine.")
    ai_id = post(client, "Nice post")["id"]
    rule_id = post(client, "...")["id"]                      # decided by a detector, no model call
    for cid in (ai_id, rule_id):
        [created] = client.get(f"/api/admin/comments/{cid}/events", headers=admin_headers).json()["events"]
        assert created["details"]["policy_version"] == p.version_label
        assert created["details"]["policy_digest"] == p.digest


def test_a_rejection_records_the_policy(client, fake_lm, admin_headers):
    from moderator import db
    fake_lm.verdict("REJECTED", "Spam", 90, "ad")
    assert post(client, "buy now")["status"] == "REJECTED"
    with db.connect() as conn:
        row = conn.execute("SELECT policy_version FROM rejected_attempts").fetchone()
    assert row["policy_version"] == policy.active().version_label


def test_the_policy_in_force_is_shown_to_moderators(client, admin_headers):
    assert client.get("/api/admin/policy").status_code == 401
    body = client.get("/api/admin/policy", headers=admin_headers).json()
    assert body["version"] == policy.active().version_label and body["digest"] == policy.active().digest
    assert body["categories"]["Threat"] == "reject" and body["review_toxicity"] == 40


@pytest.mark.parametrize("body, message", [
    ("name = ", "not a valid TOML"),
    (FULL.replace('name = "site"\n', ""), "needs a name"),
    (FULL.replace('Spam = "reject"', 'Spam = 1'), "action"),
])
def test_a_file_that_is_not_a_policy_is_refused(tmp_path, body, message):
    with pytest.raises(policy.PolicyError, match=message):
        policy.load(write(tmp_path, body))


def test_spam_stays_a_site_choice(tmp_path):
    p = policy.load(write(tmp_path, FULL.replace('Spam = "reject"', 'Spam = "review"')))
    assert p.categories["Spam"] == "review"
