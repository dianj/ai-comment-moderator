"""T19.A7: the fallback reason in the comment's language, a public feed in pages, and a rate limiter whose memory
does not grow with every address it has seen."""
from moderator import api, db, policy

# --- fallback in Bulgarian ------------------------------------------------------------------------------------------

def test_the_fallback_reason_follows_the_comments_language(client, fake_lm):
    fake_lm.fail_count = 10
    bg = client.post("/api/comments", json={"author": "Иван", "content": "Много полезна статия, благодаря!"}).json()
    en = client.post("/api/comments", json={"author": "Ivan", "content": "Very useful article, thanks!"}).json()
    assert (bg["status"], bg["category"]) == ("NEEDS_REVIEW", "System Fallback")
    assert bg["reason"] == policy.FALLBACK_REASONS["bg"] and "модератор" in bg["reason"]
    assert en["reason"] == policy.FALLBACK_REASONS["en"]


# --- the public feed in pages ---------------------------------------------------------------------------------------

def add_approved(n):
    d = policy.Decision("APPROVED", "Clean", 0, "ok", "clean", "ai")
    return [db.add_comment("Reader", f"Comment {i}", d, {}) for i in range(n)]


def test_the_public_feed_comes_in_pages_newest_first(client):
    ids = add_approved(25)                         # + 2 approved demo comments = 27
    first = client.get("/api/comments").json()
    assert len(first["public"]) == 20 and first["total"] == 27
    assert first["public"][0]["id"] == ids[-1]
    rest = client.get(f"/api/comments?before={first['next_before']}").json()
    assert len(rest["public"]) == 7 and rest["next_before"] is None
    seen = [c["id"] for c in first["public"] + rest["public"]]
    assert seen == sorted(seen, reverse=True) and len(set(seen)) == 27


def test_the_page_size_is_capped(client):
    assert client.get("/api/comments?limit=500").status_code == 422
    assert len(client.get("/api/comments?limit=1").json()["public"]) == 1


# --- the rate limiter forgets addresses -----------------------------------------------------------------------------

def test_the_rate_limiter_drops_addresses_whose_window_has_passed():
    limiter = api.RateLimiter(limit=2, window_s=60)
    now = [1000.0]
    limiter.clock = lambda: now[0]
    for i in range(500):
        limiter.allow(f"10.0.{i // 256}.{i % 256}")
    assert len(limiter.hits) == 500
    now[0] += 61
    limiter.allow("10.9.9.9")
    assert len(limiter.hits) == 1


def test_the_rate_limiter_still_limits():
    limiter = api.RateLimiter(limit=2, window_s=60)
    assert [limiter.allow("a") for _ in range(3)] == [True, True, False]
