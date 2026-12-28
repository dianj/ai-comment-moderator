"""SQLite storage: the comments and an append-only audit log of every moderation event.

The audit log keeps no personal data: detector findings are stored as kind, position and a keyed hash, and model or
moderator text is masked before it is written. Rows cannot be updated or deleted (triggers), and each row carries a
hash of the previous one, so a change made with the triggers removed is found by verify_audit_chain().
"""
import hashlib
import hmac
import json
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime

from . import config, detectors

STATUSES = ("APPROVED", "REJECTED", "NEEDS_REVIEW")
SORT_ORDERS = {
    "newest": "id DESC",
    "oldest": "id ASC",
    "toxic": "toxicity_score DESC, id DESC",
}


def _now() -> str:
    """Stored times are UTC ISO 8601 with the offset, e.g. 2026-12-08T08:00:00+00:00; the page shows local time."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def parse_time(value: str) -> datetime:
    """A stored time as an aware datetime. Rows written before schema version 2 have no offset
    ("2026-11-20 10:00[:00]"): they were the server's local time."""
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.astimezone()


def _unicode_lower(value):
    # SQLite's LOWER() and LIKE only fold ASCII; this also handles Cyrillic.
    return value.lower() if isinstance(value, str) else value


@contextmanager
def connect():
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.create_function("ulower", 1, _unicode_lower, deterministic=True)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                author TEXT,
                content TEXT,
                status TEXT,          -- APPROVED, REJECTED, NEEDS_REVIEW
                category TEXT,
                toxicity_score INTEGER,
                ai_reason TEXT,
                created_at TEXT
            )""")
        # Columns added after the first version; older databases get them on start-up.
        existing = {r["name"] for r in conn.execute("PRAGMA table_info(comments)")}
        for column in ("decided_by", "reviewed_by", "reviewed_at", "site", "post_ref"):
            if column not in existing:
                conn.execute(f"ALTER TABLE comments ADD COLUMN {column} TEXT")
        # Append-only: rows are only ever inserted. A deleted comment keeps its history.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS moderation_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                comment_id INTEGER NOT NULL,
                at TEXT NOT NULL,
                actor TEXT NOT NULL,      -- rule | ai | fallback | human | system
                action TEXT NOT NULL,     -- created | override | deleted | notified
                from_status TEXT,
                to_status TEXT,
                details TEXT              -- JSON: model, prompt version, latency, verdict, findings (no values)
            )""")
        event_columns = {r["name"] for r in conn.execute("PRAGMA table_info(moderation_events)")}
        for column in ("prev_hash", "hash"):
            if column not in event_columns:
                conn.execute(f"ALTER TABLE moderation_events ADD COLUMN {column} TEXT")
        conn.execute("CREATE TABLE IF NOT EXISTS audit_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT OR IGNORE INTO audit_meta (key, value) VALUES ('hash_key', ?)", (secrets.token_hex(32),))
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 1:
            _migrate_events(conn)
        if version < 2:
            _migrate_comment_times(conn)
        if version < AUDIT_SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version = {AUDIT_SCHEMA_VERSION}")
        # Rejected comments are not stored (moderator/strikes.py): only what was decided, never the text or the IP.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS rejected_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts INTEGER NOT NULL,
                visitor TEXT,             -- keyed hash of the IP; cleared when the strike window has passed
                text_key TEXT,            -- keyed hash of the normalised text, to answer a repeat without the model
                is_repeat INTEGER NOT NULL DEFAULT 0,
                category TEXT,
                toxicity_score INTEGER,
                rule TEXT,
                decided_by TEXT,
                model TEXT,
                prompt_version TEXT,
                findings TEXT             -- kinds only, e.g. "phone,email"
            )""")
        if "policy_version" not in {r["name"] for r in conn.execute("PRAGMA table_info(rejected_attempts)")}:
            conn.execute("ALTER TABLE rejected_attempts ADD COLUMN policy_version TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS rejected_attempts_visitor ON rejected_attempts (visitor, ts)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS visitor_blocks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                visitor TEXT,
                created_ts INTEGER NOT NULL,
                until_ts INTEGER NOT NULL,
                attempts INTEGER NOT NULL,
                lifted_ts INTEGER,
                lifted_by TEXT,
                lift_reason TEXT
            )""")
        for statement in ("UPDATE", "DELETE"):
            conn.execute(f"""
                CREATE TRIGGER IF NOT EXISTS moderation_events_no_{statement.lower()}
                BEFORE {statement} ON moderation_events
                BEGIN SELECT RAISE(ABORT, 'moderation_events is append-only'); END""")
        if conn.execute("SELECT COUNT(*) FROM comments").fetchone()[0] == 0:
            now = _now()
            conn.executemany(
                "INSERT INTO comments (author, content, status, category, toxicity_score, ai_reason,"
                " created_at, decided_by) VALUES (?, ?, ?, ?, ?, ?, ?, 'seed')",
                [
                    ("Мария Иванова", "Страхотна статия! Много полезно обяснение за локалните AI модели.",
                     "APPROVED", "Clean", 2, "Constructive and polite feedback.", now),
                    ("Alex Petrov", "Great breakdown of the architecture, looking forward to part 2!",
                     "APPROVED", "Clean", 0, "Positive community comment.", now),
                    ("SpamBot99", "BUY CHEAP CRYPTO NOW!!! Visit http://scam-link.example",
                     "REJECTED", "Spam", 88, "Unsolicited promotional spam and suspicious link.", now),
                ])


# --- audit log ----------------------------------------------------------------------------------

AUDIT_SCHEMA_VERSION = 2     # 1 = findings hashed, verdict parsed and masked, hash chain; 2 = UTC times


def _hash_key(conn) -> bytes:
    if config.AUDIT_HASH_KEY:
        return config.AUDIT_HASH_KEY.encode()
    return conn.execute("SELECT value FROM audit_meta WHERE key = 'hash_key'").fetchone()[0].encode()


def keyed_hash(value: str) -> str:
    """16 hex of a keyed hash, for values that must be recognised again but never stored (an IP, a rejected text)."""
    with connect() as conn:
        return hmac.new(_hash_key(conn), value.encode(), hashlib.sha256).hexdigest()[:16]


def _fingerprint(key: bytes, value: str) -> str:
    """12 hex of a keyed hash: the same value can be recognised again, but not read back or guessed offline."""
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()[:12]


def _redact(conn, details: dict) -> dict:
    """What may be stored: finding values become keyed hashes; free text is masked."""
    details = dict(details)
    if "findings" in details:
        key = _hash_key(conn)
        details["findings"] = [{k: v for k, v in f.items() if k != "value"}
                               | ({"hash": _fingerprint(key, f["value"])} if "value" in f else {})
                               for f in details["findings"]]
    if "raw" in details:                       # rows written before schema version 1
        try:
            raw = json.loads(details.pop("raw"))
            details["verdict"] = {k: raw.get(k) for k in ("decision", "category", "toxicity_score", "reason")}
        except (TypeError, ValueError, AttributeError):
            details["verdict"] = None
    if isinstance(details.get("verdict"), dict) and isinstance(details["verdict"].get("reason"), str):
        details["verdict"] = details["verdict"] | {"reason": detectors.mask(details["verdict"]["reason"])}
    for text_field in ("error", "reason"):
        if isinstance(details.get(text_field), str):
            details[text_field] = detectors.mask(details[text_field])
    return details


def _event_hash(prev_hash: str, row) -> str:
    canonical = json.dumps([row["comment_id"], row["at"], row["actor"], row["action"], row["from_status"],
                            row["to_status"], row["details"]], ensure_ascii=False)
    return hashlib.sha256(f"{prev_hash}\n{canonical}".encode()).hexdigest()


def _last_hash(conn) -> str:
    row = conn.execute("SELECT hash FROM moderation_events ORDER BY id DESC LIMIT 1").fetchone()
    return (row[0] or "") if row else ""


def _event(conn, comment_id, actor, action, from_status, to_status, details: dict):
    details = _redact(conn, details)
    row = {"comment_id": comment_id, "at": _now(), "actor": actor, "action": action, "from_status": from_status,
           "to_status": to_status, "details": json.dumps(details, ensure_ascii=False) if details else None}
    prev = _last_hash(conn)
    cur = conn.execute(
        "INSERT INTO moderation_events (comment_id, at, actor, action, from_status, to_status, details, prev_hash,"
        " hash) VALUES (:comment_id, :at, :actor, :action, :from_status, :to_status, :details, :prev, :hash)",
        row | {"prev": prev, "hash": _event_hash(prev, row)})
    return cur.lastrowid


def _migrate_events(conn):
    """Once, for databases from before schema version 1: remove personal data from old rows and chain them."""
    conn.execute("DROP TRIGGER IF EXISTS moderation_events_no_update")
    conn.execute("DROP TRIGGER IF EXISTS moderation_events_no_delete")
    prev = ""
    for r in [dict(r) for r in conn.execute("SELECT * FROM moderation_events ORDER BY id")]:
        details = _redact(conn, json.loads(r["details"])) if r["details"] else None
        r["details"] = json.dumps(details, ensure_ascii=False) if details else None
        r["prev_hash"], r["hash"] = prev, _event_hash(prev, r)
        conn.execute("UPDATE moderation_events SET details = ?, prev_hash = ?, hash = ? WHERE id = ?",
                     (r["details"], r["prev_hash"], r["hash"], r["id"]))
        prev = r["hash"]


def _migrate_comment_times(conn):
    """Once, for databases from before schema version 2: comment times (server local, no offset) become UTC ISO.
    Audit rows keep the time they were written with: it is part of their hash, and parse_time() reads both forms."""
    for column in ("created_at", "reviewed_at"):
        for r in conn.execute(f"SELECT id, {column} FROM comments WHERE {column} IS NOT NULL"
                              f" AND instr({column}, 'T') = 0").fetchall():
            utc = parse_time(r[column]).astimezone(UTC).isoformat(timespec="seconds")
            conn.execute(f"UPDATE comments SET {column} = ? WHERE id = ?", (utc, r["id"]))


def verify_audit_chain() -> dict:
    """{"ok": True, "events": n}, or {"ok": False, "first_broken_id": id} for the first row that was changed or
    follows a removed row. (Removing the newest rows cannot be seen from the chain alone; keeping a copy of the last
    hash elsewhere would cover that.)"""
    with connect() as conn:
        prev, count = "", 0
        for r in conn.execute("SELECT * FROM moderation_events ORDER BY id"):
            if r["prev_hash"] != prev or r["hash"] != _event_hash(prev, r):
                return {"ok": False, "first_broken_id": r["id"]}
            prev, count = r["hash"], count + 1
    return {"ok": True, "events": count}


def add_comment(author, content, decision, details, site: str | None = None, post_ref: str | None = None) -> int:
    """site: the client site the comment came from (None = this server's own page); post_ref: the site's own id
    for the post, kept for the moderator."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")    # the chain needs the last hash and the insert under one write lock
        cur = conn.execute(
            "INSERT INTO comments (author, content, status, category, toxicity_score, ai_reason,"
            " created_at, decided_by, site, post_ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (author, content, decision.status, decision.category, decision.toxicity_score, decision.reason,
             _now(), decision.decided_by, site, post_ref))
        _event(conn, cur.lastrowid, decision.decided_by, "created", None, decision.status, details)
        return cur.lastrowid


def set_status(comment_id: int, status: str, moderator: str, reason: str) -> int | None:
    """A moderator's decision. Returns the id of its audit event, or None if the comment does not exist."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status FROM comments WHERE id = ?", (comment_id,)).fetchone()
        if row is None:
            return None
        conn.execute("UPDATE comments SET status = ?, reviewed_by = ?, reviewed_at = ? WHERE id = ?",
                     (status, moderator, _now(), comment_id))
        return _event(conn, comment_id, "human", "override", row["status"], status,
                      {"moderator": moderator, "reason": reason})


def delete_comment(comment_id: int, moderator: str, reason: str) -> int | None:
    """Returns the id of the deletion's audit event, or None if the comment does not exist."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status FROM comments WHERE id = ?", (comment_id,)).fetchone()
        if row is None:
            return None
        conn.execute("DELETE FROM comments WHERE id = ?", (comment_id,))
        return _event(conn, comment_id, "human", "deleted", row["status"], None,
                      {"moderator": moderator, "reason": reason})


def ping():
    """Raises if the database cannot be read (GET /api/health)."""
    with connect() as conn:
        conn.execute("SELECT COUNT(*) FROM moderation_events").fetchone()


def comment_site(comment_id: int) -> str | None:
    with connect() as conn:
        row = conn.execute("SELECT site FROM comments WHERE id = ?", (comment_id,)).fetchone()
    return row["site"] if row else None


def record_notification(comment_id: int, details: dict):
    """The outcome of telling a client site about a decision (moderator/webhooks.py)."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _event(conn, comment_id, "system", "notified", None, None, details)


def public_comments(limit: int = 20, before: int | None = None) -> tuple[list[dict], int]:
    """This page's approved comments, newest first, `limit` at a time below the id `before`, and how many there are
    in all. A client site's comments are published on that site."""
    where = "status = 'APPROVED' AND site IS NULL"
    with connect() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM comments WHERE {where}").fetchone()[0]
        rows = [dict(r) for r in conn.execute(
            f"SELECT id, author, content, toxicity_score, created_at FROM comments WHERE {where} AND id < ?"
            " ORDER BY id DESC LIMIT ?", (before if before is not None else 2**62, limit))]
    return rows, total


def admin_comments(status: str | None, category: str | None, min_toxicity: int, q: str | None,
                   sort: str, limit: int, offset: int) -> dict:
    # Filters other than status; status counts are computed under these, so each status chip
    # in the UI can show how many comments it would list.
    where, params = ["toxicity_score >= ?"], [min_toxicity]
    if category:
        where.append("category = ?")
        params.append(category)
    if q and q.strip():
        where.append("instr(ulower(author || ' ' || content), ?) > 0")  # literal match, no LIKE wildcards
        params.append(q.strip().lower())

    with connect() as conn:
        base = " AND ".join(where)
        counts = {r["status"]: r["n"] for r in conn.execute(
            f"SELECT status, COUNT(*) AS n FROM comments WHERE {base} GROUP BY status", params)}
        status_counts = {"ALL": sum(counts.values()), **{s: counts.get(s, 0) for s in STATUSES}}
        if status:
            base += " AND status = ?"
            params = params + [status]
        total = conn.execute(f"SELECT COUNT(*) FROM comments WHERE {base}", params).fetchone()[0]
        rows = [dict(r) for r in conn.execute(
            f"SELECT * FROM comments WHERE {base} ORDER BY {SORT_ORDERS[sort]} LIMIT ? OFFSET ?",
            params + [limit, offset])]
        categories = [r[0] for r in conn.execute("SELECT DISTINCT category FROM comments ORDER BY category")]
    return {"audit_log": rows, "total": total, "status_counts": status_counts, "categories": categories}


def events(comment_id: int) -> list[dict]:
    with connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM moderation_events WHERE comment_id = ? ORDER BY id", (comment_id,))]
    for r in rows:
        r["details"] = json.loads(r["details"]) if r["details"] else None
        r["at"] = parse_time(r["at"]).astimezone(UTC).isoformat(timespec="seconds")   # old rows: server local
    return rows


def decision_events() -> list[dict]:
    """Every automatic and human decision, oldest first (moderator/agreement.py)."""
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT comment_id, actor, action, to_status, details FROM moderation_events"
            " WHERE action IN ('created', 'override', 'deleted') ORDER BY id")]


def comment_texts(ids: list[int]) -> list[dict]:
    """id and content of these comments, by id; a deleted one is left out."""
    wanted = set(ids)
    with connect() as conn:
        return [dict(r) for r in conn.execute("SELECT id, content FROM comments ORDER BY id") if r["id"] in wanted]


# --- rejected attempts and visitor blocks (moderator/strikes.py) --------------------------------

def active_block(visitor: str, now: int) -> int | None:
    """The end of the visitor's current block, or None."""
    with connect() as conn:
        row = conn.execute("SELECT MAX(until_ts) FROM visitor_blocks WHERE visitor = ? AND lifted_ts IS NULL"
                           " AND until_ts > ?", (visitor, now)).fetchone()
    return row[0]


def strike_state(visitor: str, text_key: str, since: int) -> tuple[int, dict | None]:
    """Rejections of this visitor since `since` (or since a moderator lifted their last block), and the earlier
    rejection of the same text, if any."""
    with connect() as conn:
        lifted = conn.execute("SELECT MAX(lifted_ts) FROM visitor_blocks WHERE visitor = ?", (visitor,)).fetchone()[0]
        since = max(since, lifted or 0)
        count = conn.execute("SELECT COUNT(*) FROM rejected_attempts WHERE visitor = ? AND ts > ?",
                             (visitor, since)).fetchone()[0]
        same = conn.execute("SELECT category, toxicity_score FROM rejected_attempts WHERE visitor = ? AND ts > ?"
                            " AND text_key = ? ORDER BY id DESC LIMIT 1", (visitor, since, text_key)).fetchone()
    return count, dict(same) if same else None


def record_rejection(visitor: str, text_key: str, now: int, decision, details: dict, is_repeat: bool,
                     forget_before: int):
    kinds = ",".join(dict.fromkeys(f["kind"] for f in details.get("findings", []))) or None
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        # Visitor and text hashes are only needed inside the strike window.
        conn.execute("UPDATE rejected_attempts SET visitor = NULL, text_key = NULL"
                     " WHERE ts <= ? AND visitor IS NOT NULL", (forget_before,))
        conn.execute("UPDATE visitor_blocks SET visitor = NULL WHERE until_ts <= ? AND created_ts <= ?",
                     (forget_before, forget_before))
        conn.execute(
            "INSERT INTO rejected_attempts (ts, visitor, text_key, is_repeat, category, toxicity_score, rule,"
            " decided_by, model, prompt_version, findings, policy_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (now, visitor, text_key, int(is_repeat), decision.category, decision.toxicity_score, decision.rule,
             decision.decided_by, details.get("model"), details.get("prompt_version"), kinds,
             details.get("policy_version")))


def block_visitor(visitor: str, now: int, until: int, attempts: int):
    with connect() as conn:
        conn.execute("INSERT INTO visitor_blocks (visitor, created_ts, until_ts, attempts) VALUES (?, ?, ?, ?)",
                     (visitor, now, until, attempts))


def lift_block(block_id: int, now: int, moderator: str, reason: str) -> bool:
    """False if there is no such block or it is no longer active."""
    with connect() as conn:
        cur = conn.execute("UPDATE visitor_blocks SET lifted_ts = ?, lifted_by = ?, lift_reason = ?"
                           " WHERE id = ? AND lifted_ts IS NULL AND until_ts > ?",
                           (now, moderator, detectors.mask(reason), block_id, now))
        return cur.rowcount == 1


def rejection_summary(since: int, now: int) -> dict:
    with connect() as conn:
        by_category = {r[0]: r[1] for r in conn.execute(
            "SELECT category, COUNT(*) FROM rejected_attempts WHERE ts > ? GROUP BY category ORDER BY 2 DESC, 1",
            (since,))}
        blocked = [{"id": r["id"], "visitor": r["visitor"][:8], "until": r["until_ts"], "attempts": r["attempts"]}
                   for r in conn.execute("SELECT * FROM visitor_blocks WHERE lifted_ts IS NULL AND until_ts > ?"
                                         " ORDER BY until_ts DESC", (now,))]
    return {"total": sum(by_category.values()), "by_category": by_category, "blocked": blocked}


def recent_actions(limit: int) -> list[dict]:
    """Moderator actions that leave no row in the comment list: deletions and lifted blocks, newest first."""
    with connect() as conn:
        deleted = [{"ts": parse_time(r["at"]).timestamp(), "action": "deleted",
                    "target": f"comment #{r['comment_id']}", **json.loads(r["details"] or "{}")}
                   for r in conn.execute("SELECT comment_id, at, details FROM moderation_events"
                                         " WHERE action = 'deleted' ORDER BY id DESC LIMIT ?", (limit,))]
        lifted = [{"ts": r["lifted_ts"], "action": "unblocked", "target": f"visitor {(r['visitor'] or '')[:8]}".strip(),
                   "moderator": r["lifted_by"], "reason": r["lift_reason"]}
                  for r in conn.execute("SELECT * FROM visitor_blocks WHERE lifted_ts IS NOT NULL"
                                        " ORDER BY lifted_ts DESC LIMIT ?", (limit,))]
    actions = sorted(deleted + lifted, key=lambda a: a["ts"], reverse=True)[:limit]
    return [{"at": datetime.fromtimestamp(a["ts"], UTC).isoformat(timespec="seconds"), "action": a["action"],
             "target": a["target"], "moderator": a.get("moderator"), "reason": a.get("reason")} for a in actions]
