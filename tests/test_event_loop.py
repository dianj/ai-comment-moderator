"""T19.D: SQLite calls are blocking; inside an `async def` endpoint they stopped every other request while they ran.
Endpoints now run them in the thread pool, so a slow database call holds only its own request."""
import asyncio
import time

import httpx
import pytest

from moderator import api, db

DELAY_S = 0.4


def slow(fn):
    def wrapper(*args, **kwargs):
        time.sleep(DELAY_S)
        return fn(*args, **kwargs)
    return wrapper


async def timed(requests):
    transport = httpx.ASGITransport(app=api.app, client=("127.0.0.1", 50000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        start = time.perf_counter()
        responses = await asyncio.gather(*(client.request(m, url, **kw) for m, url, kw in requests))
        return time.perf_counter() - start, responses


@pytest.mark.parametrize("name, request_", [
    ("public_comments", ("GET", "/api/comments", {})),
    ("active_block", ("GET", "/api/visitor", {})),
    ("admin_comments", ("GET", "/api/admin/comments", {"headers": {"X-Admin-Token": "test-admin-token"}})),
    ("rejection_summary", ("GET", "/api/admin/rejections", {"headers": {"X-Admin-Token": "test-admin-token"}})),
])
def test_a_slow_database_call_does_not_hold_other_requests(monkeypatch, name, request_):
    monkeypatch.setattr(db, name, slow(getattr(db, name)))
    elapsed, responses = asyncio.run(timed([request_] * 3))
    assert all(r.status_code == 200 for r in responses)
    assert elapsed < 2 * DELAY_S, f"3 requests took {elapsed:.2f} s: they ran one after another"


def test_posting_a_comment_does_not_hold_the_feed(monkeypatch, fake_lm):
    """The database work of posting (block check, strikes, insert) runs off the event loop."""
    monkeypatch.setattr(db, "active_block", slow(db.active_block))
    fake_lm.verdict("APPROVED", "Clean", 2, "Fine.")
    elapsed, responses = asyncio.run(timed([
        ("POST", "/api/comments", {"json": {"author": "a", "content": "Nice post"}}),
        ("GET", "/api/visitor", {}),
        ("GET", "/api/visitor", {}),
    ]))
    assert all(r.status_code == 200 for r in responses)
    assert elapsed < 2 * DELAY_S
