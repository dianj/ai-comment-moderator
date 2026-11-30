"""Rejected comments are not stored; repeated rejections lead to a 24-hour block."""
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from moderator import api, config, db, strikes

SPAM = "BUY CHEAP CRYPTO NOW http://scam.example"
PHONE_POST = "Обадете се на 0888 123 456"


@pytest.fixture()
def clock(monkeypatch):
    t = {"now": 1_800_000_000}
    monkeypatch.setattr(strikes, "now", lambda: t["now"])
    return t


def post(client, content, author="Тест"):
    api.rate_limiter.reset()                 # the per-minute limit is not what these tests are about
    return client.post("/api/comments", json={"author": author, "content": content})


def table(name):
    with closing(sqlite3.connect(config.DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(f"SELECT * FROM {name} ORDER BY id")]


def comment_count():
    with closing(sqlite3.connect(config.DB_PATH)) as conn:
        return conn.execute("SELECT COUNT(*) FROM comments").fetchone()[0]


def test_a_rejected_comment_is_not_stored(client, fake_lm, clock):
    before = comment_count()
    fake_lm.verdict("REJECTED", "Spam", 90, "Advertising.")
    body = post(client, SPAM).json()
    assert (body["status"], body["reason"], body["strikes"]) == ("REJECTED", "Advertising.", 1)
    assert comment_count() == before
    [attempt] = table("rejected_attempts")
    assert (attempt["category"], attempt["rule"], attempt["decided_by"]) == ("Spam", "blocked-category", "ai")
    assert "CRYPTO" not in str(attempt) and "scam" not in str(attempt)       # no content kept


def test_personal_data_never_reaches_the_database(client, clock):
    body = post(client, PHONE_POST).json()
    assert body["status"] == "REJECTED"
    with open(config.DB_PATH, "rb") as f:
        assert b"0888 123 456" not in f.read()
    assert table("rejected_attempts")[0]["findings"] == "phone"


def test_the_same_text_again_is_refused_without_calling_the_model(client, fake_lm, clock):
    fake_lm.verdict("REJECTED", "Spam", 90, "Advertising.")
    post(client, SPAM)
    calls = len(fake_lm.requests)
    body = post(client, "  buy cheap   crypto now http://scam.example ").json()      # case and spacing do not count
    assert len(fake_lm.requests) == calls
    assert body["status"] == "REJECTED" and body["category"] == "Spam" and body["strikes"] == 2
    assert body["reason"] == "This comment was already rejected and will not be accepted."


def test_the_ladder_with_changed_text(client, fake_lm, clock):
    for i in range(3):
        fake_lm.verdict("REJECTED", "Harassment", 80, "Insulting.")
        body = post(client, f"You idiot number {i}").json()
    assert body["strikes"] == 3
    assert body["reason"].startswith("Despite the changes, the comment is still not acceptable. Insulting.")
    assert "One more rejected comment and you will be blocked" in body["reason"]

    fake_lm.verdict("REJECTED", "Harassment", 80, "Insulting.")
    body = post(client, "You idiot number 4").json()
    assert body["strikes"] == 4 and "now blocked" in body["reason"] and body["blocked_until"]

    calls = len(fake_lm.requests)
    r = post(client, "A perfectly nice comment")
    assert r.status_code == 403 and "blocked from commenting until" in r.json()["error"]
    assert len(fake_lm.requests) == calls                                    # refused before any check


def test_messages_follow_the_comment_language(client, clock):
    post(client, PHONE_POST)
    body = post(client, PHONE_POST).json()
    assert body["reason"] == "Този коментар вече беше отхвърлен и няма да бъде приет."


def test_review_and_approved_comments_are_not_strikes(client, fake_lm, clock):
    for verdict in (("NEEDS_REVIEW", "Borderline", 40, "Sarcasm."), ("APPROVED", "Clean", 0, "Fine.")) * 3:
        fake_lm.verdict(*verdict)
        assert post(client, f"Comment {verdict[0]} {len(fake_lm.requests)}").status_code == 200
    assert table("rejected_attempts") == [] and table("visitor_blocks") == []


def test_strikes_expire_after_the_window_and_the_block_after_its_hours(client, fake_lm, clock):
    for i in range(3):
        fake_lm.verdict("REJECTED", "Spam", 90, "Ad.")
        post(client, f"ad {i}")
    clock["now"] += config.STRIKE_WINDOW_H * 3600 + 1
    fake_lm.verdict("REJECTED", "Spam", 90, "Ad.")
    assert post(client, "ad 3").json()["strikes"] == 1                       # old strikes no longer count
    assert table("rejected_attempts")[0]["visitor"] is None                  # and their visitor hash is gone

    for i in range(3):
        fake_lm.verdict("REJECTED", "Spam", 90, "Ad.")
        post(client, f"more ad {i}")
    assert post(client, "hello").status_code == 403
    clock["now"] += config.BLOCK_HOURS * 3600 + 1
    fake_lm.verdict("APPROVED", "Clean", 0, "Fine.")
    assert post(client, "hello").status_code == 200


def test_visitors_are_counted_apart_and_ips_are_not_stored(fake_lm, clock):
    a = TestClient(api.app, client=("203.0.113.7", 50000))
    b = TestClient(api.app, client=("198.51.100.9", 50000))
    for i in range(4):
        fake_lm.verdict("REJECTED", "Spam", 90, "Ad.")
        post(a, f"ad {i}")
    assert post(a, "hi").status_code == 403
    fake_lm.verdict("APPROVED", "Clean", 0, "Fine.")
    assert post(b, "hi").status_code == 200
    with open(config.DB_PATH, "rb") as f:
        assert b"203.0.113.7" not in f.read()


# --- the moderator's side -----------------------------------------------------------------------

def test_admin_sees_a_summary_and_can_lift_a_block_with_a_reason(client, fake_lm, clock, admin_headers):
    post(client, PHONE_POST)
    for i in range(3):
        fake_lm.verdict("REJECTED", "Spam", 90, "Ad.")
        post(client, f"ad {i}")
    summary = client.get("/api/admin/rejections", headers=admin_headers).json()
    assert summary["total"] == 4 and summary["by_category"] == {"Spam": 3, "PII": 1}
    [block] = summary["blocked"]
    assert block["attempts"] == 4 and len(block["visitor"]) == 8 and block["until"]

    lift = f"/api/admin/blocks/{block['id']}/lift"
    assert client.post(lift, json={"reason": "Lift"}).status_code == 401
    assert client.post(lift, headers=admin_headers, json={"reason": "no"}).status_code == 422
    assert client.post(lift, headers=admin_headers, json={"reason": "Talked to the author"}).status_code == 200
    assert client.post(lift, headers=admin_headers, json={"reason": "Talked to the author"}).status_code == 404

    assert client.get("/api/admin/rejections", headers=admin_headers).json()["blocked"] == []
    [lifted] = table("visitor_blocks")
    assert (lifted["lifted_by"], lifted["lift_reason"]) == ("admin", "Talked to the author")
    fake_lm.verdict("REJECTED", "Spam", 90, "Ad.")
    assert post(client, "ad again").json()["strikes"] == 1                   # a lifted block starts the count again


def test_rejections_need_the_admin_token(client):
    assert client.get("/api/admin/rejections").status_code == 401


def test_keyed_hash_is_stable_and_short():
    assert db.keyed_hash("x") == db.keyed_hash("x") != db.keyed_hash("y")
    assert len(db.keyed_hash("x")) == 16


def test_the_page_can_ask_whether_this_visitor_is_blocked(client, fake_lm, clock):
    assert client.get("/api/visitor").json() == {"blocked_until": None}
    for i in range(4):
        fake_lm.verdict("REJECTED", "Spam", 90, "Ad.")
        post(client, f"ad {i}")
    assert client.get("/api/visitor").json()["blocked_until"].endswith("UTC")


def test_recent_actions_show_deletions_and_unblocks_newest_first(client, fake_lm, clock, admin_headers):
    r = client.request("DELETE", "/api/admin/comments/3", headers=admin_headers,
                       json={"reason": f"Spam, author called from {PHONE_POST[-12:]}"})
    assert r.status_code == 200
    for i in range(4):
        fake_lm.verdict("REJECTED", "Spam", 90, "Ad.")
        post(client, f"ad {i}")
    block = client.get("/api/admin/rejections", headers=admin_headers).json()["blocked"][0]
    client.post(f"/api/admin/blocks/{block['id']}/lift", headers=admin_headers, json={"reason": "Talked to them"})

    assert client.get("/api/admin/actions").status_code == 401
    actions = client.get("/api/admin/actions", headers=admin_headers).json()["actions"]
    assert [(a["action"], a["target"], a["moderator"], a["reason"]) for a in actions] == [
        ("unblocked", f"visitor {block['visitor']}", "admin", "Talked to them"),
        ("deleted", "comment #3", "admin", "Spam, author called from [phone]"),
    ]
    assert all(a["at"] for a in actions)
