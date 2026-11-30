"""HTTP API and the single-page UI."""
import secrets
import threading
import time
from collections import defaultdict, deque
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from . import config, db, pipeline, policy, strikes
from .detectors import looks_bulgarian


class RateLimiter:
    """Sliding one-minute window per client key (IP). In memory: enough for a single-process demo."""

    def __init__(self, limit, window_s=60.0):
        self.limit, self.window_s = limit, window_s
        self.hits = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key):
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > self.window_s:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True

    def reset(self):
        with self.lock:
            self.hits.clear()


rate_limiter = RateLimiter(config.RATE_LIMIT_PER_MINUTE)


def require_admin(x_admin_token: str = Header(default="")) -> str:
    """The name of the moderator the token belongs to. Every token is compared, so timing does not reveal which."""
    name = None
    for candidate, token in config.ADMIN_TOKENS.items():
        if secrets.compare_digest(x_admin_token.encode(), token.encode()):
            name = candidate
    if name is None:
        raise HTTPException(status_code=401, detail="Admin token required.")
    return name


# Why a moderator overrode or deleted a comment: required, kept in the audit log (personal data masked).
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]


class CommentSubmission(BaseModel):
    author: str = Field(default="", max_length=config.MAX_AUTHOR_CHARS)
    content: str = Field(max_length=config.MAX_COMMENT_CHARS)


class ModerationAction(BaseModel):
    comment_id: int
    new_status: Literal["APPROVED", "REJECTED"]
    reason: Reason


class WithReason(BaseModel):
    reason: Reason


app = FastAPI(title="AI Content Moderation Guardrail Agent")
db.init_db()


@app.get("/", response_class=HTMLResponse)
async def serve_ui():
    return config.INDEX_HTML.read_text(encoding="utf-8")


@app.get("/api/comments")
async def get_comments():
    """Public feed: approved comments only. Blocked ones may contain PII and stay in the admin log."""
    return JSONResponse({"public": db.public_comments()})


@app.get("/api/visitor")
async def get_visitor(request: Request):
    """Whether this visitor is blocked, so the page can disable the form. The server refuses their comments anyway."""
    client_ip = request.client.host if request.client else "unknown"
    until = db.active_block(db.keyed_hash(f"ip:{client_ip}"), strikes.now())
    return JSONResponse({"blocked_until": strikes.format_time(until) if until else None})


@app.post("/api/comments")
async def post_comment(payload: CommentSubmission, request: Request):
    author = payload.author.strip() or "Anonymous"
    content = payload.content.strip()
    if not content:
        return JSONResponse({"error": "Comment cannot be empty."}, status_code=400)
    client_ip = request.client.host if request.client else "unknown"
    if not rate_limiter.allow(client_ip):
        return JSONResponse({"error": "Too many comments. Please wait a minute."}, status_code=429)

    lang = "bg" if looks_bulgarian(content) else "en"
    now = strikes.now()
    visitor = db.keyed_hash(f"ip:{client_ip}")
    if until := db.active_block(visitor, now):
        return JSONResponse({"error": strikes.blocked_message(until, lang),
                             "blocked_until": strikes.format_time(until)}, status_code=403)

    text_key = db.keyed_hash(f"text:{strikes.text_key_source(content)}")
    count, same = db.strike_state(visitor, text_key, strikes.window_start(now))
    if same:            # the same text was rejected before: same answer, no model call
        d = policy.Decision("REJECTED", same["category"], same["toxicity_score"], "", "repeat", "rule")
        details = {}
    else:
        result = await pipeline.moderate(author, content)
        d, details = result.decision, result.details
        if d.status != "REJECTED":
            comment_id = db.add_comment(author, content, d, details)
            return JSONResponse({"id": comment_id, "status": d.status, "category": d.category,
                                 "toxicity_score": d.toxicity_score, "reason": d.reason})

    # Rejected: nothing of the comment is stored, the visitor gets a strike.
    strike = count + 1
    db.record_rejection(visitor, text_key, now, d, details, bool(same), strikes.window_start(now))
    blocked_until = None
    if strike >= config.BLOCK_AFTER_REJECTIONS:
        until = now + config.BLOCK_HOURS * 3600
        db.block_visitor(visitor, now, until, strike)
        blocked_until = strikes.format_time(until)
    return JSONResponse({"id": None, "status": "REJECTED", "category": d.category, "toxicity_score": d.toxicity_score,
                         "reason": strikes.message(strike, bool(same), d.reason, lang), "strikes": strike,
                         "blocked_until": blocked_until})


@app.get("/api/admin/comments", dependencies=[Depends(require_admin)])
async def get_audit_log(
    status: Literal["APPROVED", "REJECTED", "NEEDS_REVIEW"] | None = None,
    category: str | None = Query(default=None, max_length=50),
    min_toxicity: int = Query(default=0, ge=0, le=100),
    q: str | None = Query(default=None, max_length=200),
    sort: Literal["newest", "oldest", "toxic"] = "newest",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    """Moderator view: every comment, filtered, sorted and paged on the server."""
    return JSONResponse(db.admin_comments(status, category, min_toxicity, q, sort, limit, offset))


@app.get("/api/admin/comments/{comment_id}/events", dependencies=[Depends(require_admin)])
async def get_events(comment_id: int):
    """The audit trail of one comment: who decided what, when, and with which model and prompt."""
    return JSONResponse({"events": db.events(comment_id)})


@app.get("/api/admin/audit/verify", dependencies=[Depends(require_admin)])
async def verify_audit():
    """Checks the hash chain of the audit log: ok, or the id of the first event that was changed or follows a
    removed one."""
    return JSONResponse(db.verify_audit_chain())


@app.post("/api/moderate")
async def manual_override(action: ModerationAction, moderator: str = Depends(require_admin)):
    if not db.set_status(action.comment_id, action.new_status, moderator, action.reason):
        raise HTTPException(status_code=404, detail="Comment not found.")
    return JSONResponse({"status": "updated"})


@app.delete("/api/admin/comments/{comment_id}")
async def delete_comment(comment_id: int, body: WithReason, moderator: str = Depends(require_admin)):
    """Permanently remove a comment, e.g. one that contains someone's personal data. The audit log keeps who, when
    and why, but none of the personal data."""
    if not db.delete_comment(comment_id, moderator, body.reason):
        raise HTTPException(status_code=404, detail="Comment not found.")
    return JSONResponse({"status": "deleted"})


@app.get("/api/admin/rejections", dependencies=[Depends(require_admin)])
async def get_rejections():
    """Rejected comments are not stored: how many there were in the strike window, by category, and who is blocked."""
    now = strikes.now()
    summary = db.rejection_summary(strikes.window_start(now), now)
    for b in summary["blocked"]:
        b["until"] = strikes.format_time(b["until"])
    return JSONResponse({**summary, "window_hours": config.STRIKE_WINDOW_H})


@app.post("/api/admin/blocks/{block_id}/lift")
async def lift_block(block_id: int, body: WithReason, moderator: str = Depends(require_admin)):
    """A moderator ends a visitor's block early; the visitor's strikes start again from zero."""
    if not db.lift_block(block_id, strikes.now(), moderator, body.reason):
        raise HTTPException(status_code=404, detail="No active block with this id.")
    return JSONResponse({"status": "lifted"})


@app.get("/api/admin/actions", dependencies=[Depends(require_admin)])
async def get_recent_actions(limit: int = Query(default=20, ge=1, le=100)):
    """The latest deletions and unblocks, with who and why: actions that no longer show in the comment list."""
    return JSONResponse({"actions": db.recent_actions(limit)})
