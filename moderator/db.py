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
from datetime import datetime

from . import config, detectors

STATUSES = ("APPROVED", "REJECTED", "NEEDS_REVIEW")
SORT_ORDERS = {
    "newest": "id DESC",
    "oldest": "id ASC",
    "toxic": "toxicity_score DESC, id DESC",
}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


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
        for column in ("decided_by", "reviewed_by", "reviewed_at"):
            if column not in existing:
                conn.execute(f"ALTER TABLE comments ADD COLUMN {column} TEXT")
        # Append-only: rows are only ever inserted. A deleted comment keeps its history.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS moderation_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                comment_id INTEGER NOT NULL,
                at TEXT NOT NULL,
                actor TEXT NOT NULL,      -- rule | ai | fallback | human
                action TEXT NOT NULL,     -- created | override | deleted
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
        if conn.execute("PRAGMA user_version").fetchone()[0] < AUDIT_SCHEMA_VERSION:
            _migrate_events(conn)
            conn.execute(f"PRAGMA user_version = {AUDIT_SCHEMA_VERSION}")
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

AUDIT_SCHEMA_VERSION = 1     # 1 = findings hashed, verdict parsed and masked, hash chain


def _hash_key(conn) -> bytes:
    if config.AUDIT_HASH_KEY:
        return config.AUDIT_HASH_KEY.encode()
    return conn.execute("SELECT value FROM audit_meta WHERE key = 'hash_key'").fetchone()[0].encode()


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
    conn.execute(
        "INSERT INTO moderation_events (comment_id, at, actor, action, from_status, to_status, details, prev_hash,"
        " hash) VALUES (:comment_id, :at, :actor, :action, :from_status, :to_status, :details, :prev, :hash)",
        row | {"prev": prev, "hash": _event_hash(prev, row)})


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


def add_comment(author, content, decision, details) -> int:
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")    # the chain needs the last hash and the insert under one write lock
        cur = conn.execute(
            "INSERT INTO comments (author, content, status, category, toxicity_score, ai_reason,"
            " created_at, decided_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (author, content, decision.status, decision.category, decision.toxicity_score, decision.reason,
             datetime.now().strftime("%Y-%m-%d %H:%M"), decision.decided_by))
        _event(conn, cur.lastrowid, decision.decided_by, "created", None, decision.status, details)
        return cur.lastrowid


def set_status(comment_id: int, status: str, moderator: str, reason: str) -> bool:
    """A moderator's decision. Returns False if the comment does not exist."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status FROM comments WHERE id = ?", (comment_id,)).fetchone()
        if row is None:
            return False
        conn.execute("UPDATE comments SET status = ?, reviewed_by = ?, reviewed_at = ? WHERE id = ?",
                     (status, moderator, _now(), comment_id))
        _event(conn, comment_id, "human", "override", row["status"], status,
               {"moderator": moderator, "reason": reason})
        return True


def delete_comment(comment_id: int, moderator: str, reason: str) -> bool:
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status FROM comments WHERE id = ?", (comment_id,)).fetchone()
        if row is None:
            return False
        conn.execute("DELETE FROM comments WHERE id = ?", (comment_id,))
        _event(conn, comment_id, "human", "deleted", row["status"], None, {"moderator": moderator, "reason": reason})
        return True


def public_comments():
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT id, author, content, toxicity_score, created_at FROM comments"
            " WHERE status = 'APPROVED' ORDER BY id DESC")]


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
    return rows
