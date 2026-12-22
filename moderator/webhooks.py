"""Tell a client site about a moderator's decision on one of its comments.

The site's comment waits as "pending" in its own system (WordPress) until a moderator here approves, rejects or
deletes it; then this module POSTs {event, id, status, site, at, event_id} to the site's URL. event_id is the audit
event of the decision: it only grows, so the site applies a webhook only if its event_id is above the last one it
applied to that comment, and a captured older decision cannot be replayed. The body is signed with the
site's key: X-Moderator-Signature = "sha256=" + HMAC-SHA256(key, timestamp + "." + body), with the timestamp in
X-Moderator-Timestamp, so the site can check the sender and refuse an old replay. No comment text and no moderator
name leave this server. A failed delivery is retried, recorded in the audit log, and never undoes the decision.
The site answers 204 when it applied the decision (the WordPress plugin does); any other answer is recorded as not
applied, including a 200 page: a wrong URL (/wp-json/... on a WordPress site with Plain permalinks) gets the home
page with 200.
"""
import hashlib
import hmac
import json
import logging
import time
from datetime import UTC, datetime

import httpx

from . import config, db

log = logging.getLogger("moderator.webhooks")
RETRY_DELAYS_S = (1, 4)          # three attempts in all
APPLIED = 204                    # the site's answer when it applied the decision
TIMEOUT_S = 5.0


def sign(key: str, timestamp: str, body: bytes) -> str:
    return "sha256=" + hmac.new(key.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()


def notify(site: str, comment_id: int, status: str, event_id: int):
    """Runs after the response (FastAPI background task). status: APPROVED | REJECTED | DELETED."""
    url, key = config.CLIENT_WEBHOOKS.get(site), config.CLIENT_SITES.get(site)
    if not url or not key:
        return
    body = json.dumps({"event": "decision", "id": comment_id, "status": status, "site": site,
                       "at": datetime.now(UTC).isoformat(timespec="seconds"), "event_id": event_id}).encode()
    http_status, error, attempts = None, None, 0
    for delay in (0, *RETRY_DELAYS_S):
        time.sleep(delay)
        attempts += 1
        timestamp = str(int(time.time()))
        try:
            response = httpx.post(url, content=body, timeout=TIMEOUT_S, headers={
                "Content-Type": "application/json", "X-Moderator-Timestamp": timestamp,
                "X-Moderator-Signature": sign(key, timestamp, body)})
        except httpx.HTTPError as e:
            http_status, error = None, type(e).__name__
            continue
        http_status, error = response.status_code, None
        if response.status_code < 500:          # delivered, or refused for a reason a retry will not change
            break
    applied = http_status == APPLIED
    if not applied:
        log.warning("Webhook to %s for comment %s not applied: %s (the site answers %s when it applies a decision; "
                    "check the webhook URL)", site, comment_id, error or http_status, APPLIED)
    details = {"site": site, "status": status, "http_status": http_status, "attempts": attempts, "applied": applied}
    if error:
        details["error"] = error
    db.record_notification(comment_id, details)
