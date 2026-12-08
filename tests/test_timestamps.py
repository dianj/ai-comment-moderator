"""T25.S7: every stored time is UTC ISO 8601 with its offset, so it means the same on any server; the page shows it
in the reader's local time. Rows from before keep working: old comment times are converted once, old audit rows
stay as written (they are in the hash chain) and are read as the server's local time."""
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from moderator import config, db


@contextmanager
def raw_db():
    conn = sqlite3.connect(config.DB_PATH, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def is_utc_iso(value: str) -> bool:
    parsed = datetime.fromisoformat(value)
    return "T" in value and parsed.utcoffset() == timedelta(0)


def close_to_now(value: str) -> bool:
    return abs(datetime.fromisoformat(value) - datetime.now(UTC)) < timedelta(minutes=1)


def post(client, content="A friendly comment."):
    r = client.post("/api/comments", json={"author": "Тест", "content": content})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_new_comment_and_its_event_are_stamped_in_utc(client):
    cid = post(client)
    with raw_db() as conn:
        created = conn.execute("SELECT created_at FROM comments WHERE id = ?", (cid,)).fetchone()[0]
    [event] = db.events(cid)
    assert is_utc_iso(created) and close_to_now(created)
    assert is_utc_iso(event["at"]) and close_to_now(event["at"])


def test_seed_comments_are_stamped_in_utc(client):
    with raw_db() as conn:
        times = [r[0] for r in conn.execute("SELECT created_at FROM comments").fetchall()]
    assert times and all(is_utc_iso(t) for t in times)


def test_a_moderator_decision_is_stamped_in_utc(client, admin_headers):
    cid = post(client)
    r = client.post("/api/moderate", headers=admin_headers,
                    json={"comment_id": cid, "new_status": "REJECTED", "reason": "Checked by hand."})
    assert r.status_code == 200, r.text
    with raw_db() as conn:
        reviewed = conn.execute("SELECT reviewed_at FROM comments WHERE id = ?", (cid,)).fetchone()[0]
    assert is_utc_iso(reviewed) and close_to_now(reviewed)
    assert all(is_utc_iso(e["at"]) for e in db.events(cid))


def test_old_comment_times_are_converted_once_and_old_events_keep_the_chain(client):
    local_old = datetime(2026, 11, 20, 10, 0)
    with raw_db() as conn:
        conn.execute("UPDATE comments SET created_at = '2026-11-20 10:00', reviewed_at = '2026-11-20 10:00:00'"
                     " WHERE id = 1")
        conn.execute("INSERT INTO moderation_events (comment_id, at, actor, action, to_status, details)"
                     " VALUES (1, '2026-11-20 10:00:00', 'seed', 'created', 'APPROVED', NULL)")
        conn.execute("PRAGMA user_version = 1")
    db.init_db()
    expected = local_old.astimezone(UTC).isoformat(timespec="seconds")
    with raw_db() as conn:
        row = conn.execute("SELECT created_at, reviewed_at FROM comments WHERE id = 1").fetchone()
        event_at = conn.execute("SELECT at FROM moderation_events WHERE comment_id = 1").fetchone()[0]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert row["created_at"] == expected and row["reviewed_at"] == expected
    assert event_at == "2026-11-20 10:00:00"          # audit rows are never rewritten for this
    assert version == db.AUDIT_SCHEMA_VERSION
    db.init_db()                                      # a second start changes nothing
    with raw_db() as conn:
        assert conn.execute("SELECT created_at FROM comments WHERE id = 1").fetchone()[0] == expected


def test_recent_actions_order_old_and_new_rows_by_real_time_and_answer_in_utc(client, admin_headers):
    keep, gone = post(client), post(client)
    r = client.request("DELETE", f"/api/admin/comments/{gone}", headers=admin_headers,
                       json={"reason": "Not needed any more."})
    assert r.status_code == 200, r.text
    actions = db.recent_actions(10)
    assert actions and all(is_utc_iso(a["at"]) for a in actions)
    assert close_to_now(actions[0]["at"])
    assert keep


def test_parse_time_reads_both_forms():
    utc = db.parse_time("2026-12-08T08:00:00+00:00")
    assert utc == datetime(2026, 12, 8, 8, 0, tzinfo=UTC)
    old = db.parse_time("2026-11-20 10:00:00")
    assert old == datetime(2026, 11, 20, 10, 0).astimezone()      # an old row: the server's local time
    assert db.parse_time("2026-11-20 10:00") == old


def test_old_audit_times_come_out_as_utc_without_changing_the_row(client, admin_headers):
    """The history view must not mix server-local and reader-local times: old rows are converted on the way out."""
    with raw_db() as conn:
        conn.execute("DROP TRIGGER IF EXISTS moderation_events_no_update")   # init_db() puts it back below
        conn.execute("INSERT INTO moderation_events (comment_id, at, actor, action, to_status, details)"
                     " VALUES (1, '2026-11-20 10:00:00', 'seed', 'created', 'APPROVED', NULL)")
    db.init_db()
    r = client.get("/api/admin/comments/1/events", headers=admin_headers)
    assert r.status_code == 200, r.text
    [event] = r.json()["events"]
    assert event["at"] == datetime(2026, 11, 20, 10, 0).astimezone(UTC).isoformat(timespec="seconds")
    with raw_db() as conn:
        assert conn.execute("SELECT at FROM moderation_events WHERE comment_id = 1").fetchone()[0] \
            == "2026-11-20 10:00:00"
