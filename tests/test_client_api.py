"""T19.C2: client sites (a blog's WordPress) moderate a comment before publishing it, with an API key per site, and
hear about a moderator's later decision through a signed webhook."""
import hashlib
import hmac
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import CLIENT_KEY, CLIENT_SITE

from moderator import config, db, webhooks

HEADERS = {"X-API-Key": CLIENT_KEY}


def moderate(client, content, headers=HEADERS, **extra):
    return client.post("/api/v1/moderate", json={"author": "Reader", "content": content, **extra}, headers=headers)


# --- the key --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong-key-123456"}, {"X-Admin-Token": "test-admin-token"}])
def test_a_site_needs_its_key(client, headers):
    assert moderate(client, "Nice post", headers).status_code == 401


def test_site_keys_are_parsed_like_admin_tokens():
    assert config.parse_name_tokens("a:12345678,b:abcdefgh", "CLIENT_SITES") == {"a": "12345678", "b": "abcdefgh"}
    with pytest.raises(ValueError, match="CLIENT_SITES"):
        config.parse_name_tokens("a:short", "CLIENT_SITES")


def test_webhook_urls_must_belong_to_a_site_and_be_http():
    sites = {"blog": "k" * 16}
    assert config.parse_webhooks("blog:https://blog.example/hook", sites) == {"blog": "https://blog.example/hook"}
    with pytest.raises(ValueError, match="unknown site"):
        config.parse_webhooks("other:https://x.example/hook", sites)
    with pytest.raises(ValueError, match="http"):
        config.parse_webhooks("blog:file:///etc/passwd", sites)


# --- moderating for a site ------------------------------------------------------------------------------------------

def test_a_clean_comment_is_approved_and_stored_with_its_site(client, fake_lm, admin_headers):
    fake_lm.verdict("APPROVED", "Clean", 2, "Fine.")
    r = moderate(client, "Nice post", post_ref="wp-post-42")
    assert r.status_code == 200
    body = r.json()
    assert (body["status"], body["category"]) == ("APPROVED", "Clean")
    assert body["policy_version"] == "default v1"
    row = next(c for c in client.get("/api/admin/comments", headers=admin_headers).json()["audit_log"]
               if c["id"] == body["id"])
    assert (row["site"], row["post_ref"]) == (CLIENT_SITE, "wp-post-42")


def test_comments_from_a_site_stay_off_this_sites_public_feed(client, fake_lm):
    fake_lm.verdict("APPROVED", "Clean", 2, "Fine.")
    moderate(client, "Only on the client's blog")
    assert "Only on the client's blog" not in str(client.get("/api/comments").json())


def test_a_rejected_comment_is_not_stored(client, fake_lm, admin_headers):
    fake_lm.verdict("REJECTED", "Spam", 90, "Advertising.")
    body = moderate(client, "Visit cheap-pills-unique-shop now").json()
    assert (body["id"], body["status"]) == (None, "REJECTED")
    assert "cheap-pills-unique-shop" not in str(client.get("/api/admin/comments", headers=admin_headers).json())
    assert client.get("/api/admin/rejections", headers=admin_headers).json()["by_category"] == {"Spam": 1}


def test_personal_data_is_rejected_without_the_model(client, fake_lm):
    body = moderate(client, "Call me on 0888 123 456").json()
    assert (body["status"], body["category"]) == ("REJECTED", "PII")
    assert fake_lm.requests == []


def test_a_site_has_its_own_rate_limit(client, fake_lm, monkeypatch):
    from moderator import api
    monkeypatch.setattr(api.site_limiter, "limit", 2)
    for _ in range(2):
        fake_lm.verdict("APPROVED", "Clean", 2, "Fine.")
        assert moderate(client, "ok").status_code == 200
    assert moderate(client, "ok").status_code == 429


# --- the webhook after a moderator's decision ------------------------------------------------------------------------

class Receiver:
    """A client site's webhook endpoint, recording what arrives."""

    def __init__(self, answers=(204,)):
        self.calls, self.answers = [], list(answers)
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                receiver.calls.append((dict(self.headers), body))
                code = receiver.answers.pop(0) if len(receiver.answers) > 1 else receiver.answers[0]
                self.send_response(code)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/hook"

    def close(self):
        self.server.shutdown()


@pytest.fixture()
def receiver(monkeypatch):
    r = Receiver()
    monkeypatch.setattr(config, "CLIENT_WEBHOOKS", {CLIENT_SITE: r.url})
    monkeypatch.setattr(webhooks, "RETRY_DELAYS_S", (0, 0))
    yield r
    r.close()


def held_for_review(client, fake_lm):
    fake_lm.verdict("NEEDS_REVIEW", "Borderline", 40, "Sarcasm.")
    return moderate(client, "Sure, genius").json()["id"]


def override(client, admin_headers, cid, status):
    r = client.post("/api/moderate", json={"comment_id": cid, "new_status": status, "reason": "Checked."},
                    headers=admin_headers)
    assert r.status_code == 200


def test_the_site_hears_the_moderators_decision_signed_with_its_key(client, fake_lm, admin_headers, receiver):
    cid = held_for_review(client, fake_lm)
    override(client, admin_headers, cid, "APPROVED")
    [(headers, body)] = receiver.calls
    payload = json.loads(body)
    assert payload == {"event": "decision", "id": cid, "status": "APPROVED", "site": CLIENT_SITE,
                       "at": payload["at"], "event_id": payload["event_id"]}
    # the event id is the moderator's audit event for this decision
    assert [e["id"] for e in db.events(cid) if e["action"] == "override"] == [payload["event_id"]]
    ts = headers["X-Moderator-Timestamp"]
    expected = hmac.new(CLIENT_KEY.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    assert headers["X-Moderator-Signature"] == f"sha256={expected}"
    assert abs(int(ts) - time.time()) < 60
    # nothing about the comment's text or the moderator goes to the site
    assert "genius" not in body.decode() and "admin" not in body.decode()


def test_a_deletion_is_sent_too(client, fake_lm, admin_headers, receiver):
    cid = held_for_review(client, fake_lm)
    r = client.request("DELETE", f"/api/admin/comments/{cid}", json={"reason": "Personal data."},
                       headers=admin_headers)
    assert r.status_code == 200
    assert json.loads(receiver.calls[0][1])["status"] == "DELETED"


def test_the_delivery_is_retried_and_recorded_in_the_audit_log(client, fake_lm, admin_headers, receiver):
    receiver.answers = [503, 204]
    cid = held_for_review(client, fake_lm)
    override(client, admin_headers, cid, "REJECTED")
    assert len(receiver.calls) == 2
    notified = [e for e in db.events(cid) if e["action"] == "notified"]
    assert notified[0]["actor"] == "system"
    assert notified[0]["details"] == {"site": CLIENT_SITE, "status": "REJECTED", "http_status": 204, "attempts": 2,
                                     "applied": True}


def test_a_failed_delivery_does_not_undo_the_decision(client, fake_lm, admin_headers, receiver):
    receiver.answers = [500]
    cid = held_for_review(client, fake_lm)
    override(client, admin_headers, cid, "APPROVED")
    assert len(receiver.calls) == 3                              # tried three times
    [notified] = [e for e in db.events(cid) if e["action"] == "notified"]
    assert notified["details"]["http_status"] == 500 and notified["details"]["attempts"] == 3
    row = next(c for c in client.get("/api/admin/comments", headers=admin_headers).json()["audit_log"]
               if c["id"] == cid)
    assert row["status"] == "APPROVED"


def test_a_200_page_is_not_taken_for_the_plugins_answer(client, fake_lm, admin_headers, receiver, caplog):
    # A WordPress site with Plain permalinks answers /wp-json/... with its home page (200): nothing was applied.
    receiver.answers = [200]
    cid = held_for_review(client, fake_lm)
    with caplog.at_level("WARNING", logger="moderator.webhooks"):
        override(client, admin_headers, cid, "APPROVED")
    assert len(receiver.calls) == 1                              # a retry would get the same page
    [notified] = [e for e in db.events(cid) if e["action"] == "notified"]
    assert notified["details"]["http_status"] == 200 and notified["details"]["applied"] is False
    assert "not applied" in caplog.text


def test_an_unreachable_site_is_recorded_as_an_error(client, fake_lm, admin_headers, monkeypatch):
    monkeypatch.setattr(config, "CLIENT_WEBHOOKS", {CLIENT_SITE: "http://127.0.0.1:9/hook"})
    monkeypatch.setattr(webhooks, "TIMEOUT_S", 0.2)
    monkeypatch.setattr(webhooks, "RETRY_DELAYS_S", (0, 0))
    cid = held_for_review(client, fake_lm)
    override(client, admin_headers, cid, "APPROVED")
    [notified] = [e for e in db.events(cid) if e["action"] == "notified"]
    assert notified["details"]["http_status"] is None and notified["details"]["error"]


def test_comments_from_this_page_send_no_webhook(client, fake_lm, admin_headers, receiver):
    fake_lm.verdict("NEEDS_REVIEW", "Borderline", 40, "Sarcasm.")
    cid = client.post("/api/comments", json={"author": "a", "content": "Sure, genius"}).json()["id"]
    override(client, admin_headers, cid, "APPROVED")
    assert receiver.calls == []


def test_the_signature_matches_the_vector_the_wordpress_plugin_is_tested_with():
    """integrations/wordpress/tests/signature-test.php checks the plugin's verify function on the same vector."""
    from pathlib import Path
    vector = json.loads((Path(__file__).resolve().parent.parent / "integrations" / "wordpress" / "tests"
                         / "signature-vector.json").read_text(encoding="utf-8"))
    assert webhooks.sign(vector["key"], vector["timestamp"], vector["body"].encode()) == vector["signature"]


def test_later_decisions_carry_higher_event_ids(client, fake_lm, admin_headers, receiver):
    """The plugin refuses a webhook whose event id is not above the last one it applied to that comment, so a
    captured APPROVED cannot be replayed after a later decision."""
    cid = held_for_review(client, fake_lm)
    override(client, admin_headers, cid, "APPROVED")
    override(client, admin_headers, cid, "REJECTED")
    first, second = (json.loads(body) for _, body in receiver.calls)
    assert second["event_id"] > first["event_id"]
