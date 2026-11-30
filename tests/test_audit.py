"""The audit log: no personal data survives deletion, it cannot be edited quietly, and every human
action names who did it and why."""
import hashlib
import hmac
import json
import re
import sqlite3
from contextlib import contextmanager

import pytest

from moderator import config, db

PHONE, EGN = "0888 123 456", "8503154126"
REASON = "Contains someone's phone number."


def post(client, content, author="Тест"):
    r = client.post("/api/comments", json={"author": author, "content": content})
    assert r.status_code == 200, r.text
    return r.json()["id"]


@contextmanager
def raw_db():
    """A plain connection to the app's database, as someone with file access would open it."""
    conn = sqlite3.connect(config.DB_PATH, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def raw_events():
    with raw_db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM moderation_events ORDER BY id")]


def delete(client, headers, cid, reason=REASON):
    return client.request("DELETE", f"/api/admin/comments/{cid}", headers=headers, json={"reason": reason})


def override(client, headers, cid, status, reason="Checked by hand."):
    return client.post("/api/moderate", headers=headers,
                       json={"comment_id": cid, "new_status": status, "reason": reason})


# --- A1: no personal data in the events ------------------------------------------------------

def test_deleted_comment_leaves_no_personal_data_in_the_events(client, fake_lm, admin_headers):
    # Personal data the detectors miss (spelled out) reaches the model, which may quote it in its reason.
    fake_lm.verdict("NEEDS_REVIEW", "Borderline", 40, f"Spells out the phone {PHONE} and the EGN {EGN}.")
    cid = post(client, "Call me: zero eight eight eight, one two three, four five six", author="Иван")
    assert delete(client, admin_headers, cid).status_code == 200
    dump = json.dumps(raw_events(), ensure_ascii=False)
    assert PHONE not in dump and EGN not in dump and "zero eight" not in dump


URL = "https://example.org/ivan-profile"


def test_findings_keep_kind_position_and_a_keyed_hash_only(client, admin_headers):
    cid = post(client, f"See {URL}")
    [finding] = db.events(cid)[0]["details"]["findings"]
    assert set(finding) == {"kind", "start", "end", "hash"}
    assert finding["kind"] == "url" and re.fullmatch(r"[0-9a-f]{12}", finding["hash"])
    # the same value gives the same hash, so repeat posters can still be spotted
    again = post(client, f"Again: {URL}")
    assert db.events(again)[0]["details"]["findings"][0]["hash"] == finding["hash"]
    assert URL not in json.dumps(raw_events())


def test_the_model_answer_is_stored_parsed_and_masked(client, fake_lm, admin_headers):
    fake_lm.verdict("NEEDS_REVIEW", "Borderline", 30, f"Mentions {PHONE} indirectly.")
    cid = post(client, "Call the number from my last post")
    d = db.events(cid)[0]["details"]
    assert "raw" not in d
    assert d["verdict"] == {"decision": "NEEDS_REVIEW", "category": "Borderline", "toxicity_score": 30,
                            "reason": "Mentions [phone] indirectly."}
    delete(client, admin_headers, cid)
    assert PHONE not in json.dumps(raw_events(), ensure_ascii=False)


def test_old_rows_are_masked_once_on_start_up(client):
    old = {"findings": [{"kind": "phone", "value": PHONE}],
           "raw": json.dumps({"decision": "REJECTED", "category": "PII", "toxicity_score": 80,
                              "reason": f"Has {PHONE}"})}
    with raw_db() as conn:
        conn.execute("DROP TRIGGER IF EXISTS moderation_events_no_update")
        conn.execute("INSERT INTO moderation_events (comment_id, at, actor, action, to_status, details)"
                     " VALUES (1, '2026-11-20 10:00:00', 'ai', 'created', 'REJECTED', ?)", (json.dumps(old),))
        conn.execute("PRAGMA user_version = 0")
    db.init_db()
    [event] = raw_events()
    assert PHONE not in event["details"]
    details = json.loads(event["details"])
    assert details["findings"][0]["kind"] == "phone" and "value" not in details["findings"][0]
    assert details["verdict"]["reason"] == "Has [phone]"
    assert db.verify_audit_chain() == {"ok": True, "events": 1}


# --- A2: append-only, tamper-evident ---------------------------------------------------------

@pytest.mark.parametrize("statement", ["UPDATE moderation_events SET to_status = 'APPROVED'",
                                       "DELETE FROM moderation_events"])
def test_events_cannot_be_changed_or_removed(client, statement):
    post(client, "Nice post")
    with raw_db() as conn, pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute(statement)


def test_verify_reports_an_intact_chain(client, fake_lm, admin_headers):
    cid = post(client, "Nice post")
    override(client, admin_headers, cid, "REJECTED")
    r = client.get("/api/admin/audit/verify", headers=admin_headers)
    assert r.status_code == 200 and r.json() == {"ok": True, "events": 2}
    assert client.get("/api/admin/audit/verify").status_code == 401


@pytest.mark.parametrize("tamper", [
    "UPDATE moderation_events SET actor = 'human' WHERE id = {id}",
    "DELETE FROM moderation_events WHERE id = {id}",
])
def test_verify_names_the_first_tampered_event(client, fake_lm, admin_headers, tamper):
    ids = [post(client, f"Comment {i}") for i in range(3)]
    middle = db.events(ids[1])[0]["id"]
    with raw_db() as conn:           # someone with file access drops the guard
        conn.execute("DROP TRIGGER moderation_events_no_update")
        conn.execute("DROP TRIGGER moderation_events_no_delete")
        conn.execute(tamper.format(id=middle))
    body = client.get("/api/admin/audit/verify", headers=admin_headers).json()
    assert body["ok"] is False
    assert body["first_broken_id"] == (middle if tamper.startswith("UPDATE") else middle + 1)


# --- A6: who and why -------------------------------------------------------------------------

@pytest.mark.parametrize("reason", [None, "", "ok", "x" * 301])
def test_override_needs_a_reason(client, admin_headers, reason):
    payload = {"comment_id": 3, "new_status": "APPROVED"} | ({} if reason is None else {"reason": reason})
    assert client.post("/api/moderate", headers=admin_headers, json=payload).status_code == 422


def test_delete_needs_a_reason(client, admin_headers):
    assert client.delete("/api/admin/comments/3", headers=admin_headers).status_code == 422
    assert delete(client, admin_headers, 3, reason="no").status_code == 422


def test_each_moderator_has_a_token_and_the_name_is_audited(client, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_TOKENS", config.parse_admin_tokens("maria:tok-maria-123, ivan:tok-ivan-456"))
    assert override(client, {"X-Admin-Token": "tok-ivan-456"}, 3, "APPROVED", "Satire, not spam.").status_code == 200
    assert delete(client, {"X-Admin-Token": "tok-maria-123"}, 3, f"Asked by the author, tel {PHONE}").status_code == 200
    assert override(client, {"X-Admin-Token": "test-admin-token"}, 1, "REJECTED").status_code == 401

    overridden, deleted = db.events(3)          # a seeded comment: no "created" event
    assert overridden["actor"] == "human"
    assert overridden["details"] == {"moderator": "ivan", "reason": "Satire, not spam."}
    assert deleted["details"] == {"moderator": "maria", "reason": "Asked by the author, tel [phone]"}


def test_single_token_default_is_named_admin(client, admin_headers):
    override(client, admin_headers, 3, "APPROVED")
    assert db.events(3)[-1]["details"]["moderator"] == "admin"


@pytest.mark.parametrize("value", ["maria", "maria:", ":tok", "maria:a,maria:b"])
def test_bad_admin_tokens_setting_is_refused(value):
    with pytest.raises(ValueError):
        config.parse_admin_tokens(value)


def test_a_configured_hash_key_is_used(client, monkeypatch):
    monkeypatch.setattr(config, "AUDIT_HASH_KEY", "key-from-the-environment")
    cid = post(client, f"See {URL}")
    expected = hmac.new(b"key-from-the-environment", URL.encode(), hashlib.sha256).hexdigest()[:12]
    assert db.events(cid)[0]["details"]["findings"][0]["hash"] == expected


def test_an_unreadable_old_raw_answer_is_dropped(client):
    with raw_db() as conn:
        conn.execute("INSERT INTO moderation_events (comment_id, at, actor, action, to_status, details)"
                     " VALUES (1, '2026-11-20 10:00:00', 'ai', 'created', 'APPROVED', ?)",
                     (json.dumps({"raw": f"not JSON, but {PHONE}"}),))
        conn.execute("PRAGMA user_version = 0")
    db.init_db()
    assert json.loads(raw_events()[0]["details"]) == {"verdict": None}
