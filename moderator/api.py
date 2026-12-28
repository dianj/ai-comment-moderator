"""HTTP API and the single-page UI."""
import json
import logging
import secrets
import threading
import time
from collections import defaultdict, deque
from typing import Annotated, Literal

import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field, StringConstraints
from starlette.concurrency import run_in_threadpool

from . import agreement, config, db, pipeline, policy, strikes, webhooks
from .detectors import looks_bulgarian


class RateLimiter:
    """Sliding one-minute window per client key (IP). In memory: enough for a single-process demo. Addresses whose
    window has passed are dropped once per window, so the map holds only the last minute's visitors.
    Behind a reverse proxy every request comes from the proxy's address: start uvicorn with --proxy-headers and
    --forwarded-allow-ips set to the proxy, so the limit applies per visitor (README, "Running behind a proxy")."""

    def __init__(self, limit, window_s=60.0):
        self.limit, self.window_s = limit, window_s
        self.hits = defaultdict(deque)
        self.lock = threading.Lock()
        self.clock = time.monotonic
        self.last_prune = None

    def _prune(self, now):
        if self.last_prune is not None and now - self.last_prune <= self.window_s:
            return
        self.last_prune = now
        for key in [k for k, q in self.hits.items() if not q or now - q[-1] > self.window_s]:
            del self.hits[key]

    def allow(self, key):
        now = self.clock()
        with self.lock:
            self._prune(now)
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
site_limiter = RateLimiter(config.CLIENT_RATE_LIMIT_PER_MINUTE)      # per client site, not per visitor


def require_admin(x_admin_token: str = Header(default="")) -> str:
    """The name of the moderator the token belongs to. Every token is compared, so timing does not reveal which."""
    name = None
    for candidate, token in config.ADMIN_TOKENS.items():
        if secrets.compare_digest(x_admin_token.encode(), token.encode()):
            name = candidate
    if name is None:
        raise HTTPException(status_code=401, detail="Admin token required.")
    return name


def require_site(x_api_key: str = Header(default="")) -> str:
    """The client site the key belongs to (CLIENT_SITES)."""
    site = None
    for candidate, key in config.CLIENT_SITES.items():
        if secrets.compare_digest(x_api_key.encode(), key.encode()):
            site = candidate
    if site is None:
        raise HTTPException(status_code=401, detail="API key required.")
    return site


# Why a moderator overrode or deleted a comment: required, kept in the audit log (personal data masked).
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]


class CommentSubmission(BaseModel):
    author: str = Field(default="", max_length=config.MAX_AUTHOR_CHARS)
    content: str = Field(max_length=config.MAX_COMMENT_CHARS)


class SiteSubmission(CommentSubmission):
    post_ref: str | None = Field(default=None, max_length=200)    # the site's own id of the post, for moderators


class ModerationAction(BaseModel):
    comment_id: int
    new_status: Literal["APPROVED", "REJECTED"]
    reason: Reason


class WithReason(BaseModel):
    reason: Reason


app = FastAPI(title="AI Content Moderation Guardrail Agent")
db.init_db()


@app.get("/", response_class=HTMLResponse)
def serve_ui():
    return config.INDEX_HTML.read_text(encoding="utf-8")


log = logging.getLogger("moderator.api")


def is_admin(x_admin_token: str = Header(default="")) -> bool:
    try:
        require_admin(x_admin_token)
        return True
    except HTTPException:
        return False


@app.get("/api/health")
def health(admin: bool = Depends(is_admin)):
    """Liveness for the Docker healthcheck and CI. 200 while the database answers, also when LM Studio is down (comments
    then wait for a moderator); no internal addresses or error texts in the answer. Without the admin token only
    whether it runs; with it also the model, the gate and the policy (that check calls LM Studio)."""
    try:
        db.ping()
        database = {"ok": True}
    except Exception:
        log.exception("Health check: the database could not be read")
        database = {"ok": False}
    body = {"status": "ok" if database["ok"] else "degraded", "database": database}
    if not admin:
        return JSONResponse(body, status_code=200 if database["ok"] else 503)
    try:
        models = httpx.get(f"{config.LLM_BASE_URL}/models", timeout=3,
                           headers={"Authorization": f"Bearer {config.LLM_API_KEY}"}).json()
        llm = {"reachable": True, "model": config.MODEL_NAME,
               "model_listed": any(m.get("id") == config.MODEL_NAME for m in models.get("data", []))}
    except (httpx.HTTPError, ValueError, AttributeError):
        llm = {"reachable": False, "model": config.MODEL_NAME, "model_listed": False}
    return JSONResponse(body | {"llm": llm, "decision_gate": config.DECISION_GATE,
                                "policy": policy.active().version_label},
                        status_code=200 if database["ok"] else 503)


@app.get("/api/comments")
def get_comments(limit: int = Query(default=20, ge=1, le=100), before: int | None = Query(default=None, ge=1)):
    """Public feed: approved comments only, newest first, a page at a time (next page: ?before=<next_before>)."""
    rows, total = db.public_comments(limit + 1, before)           # one more tells whether a next page exists
    next_before = rows[limit - 1]["id"] if len(rows) > limit else None
    rows = rows[:limit]
    return JSONResponse({"public": rows, "total": total, "next_before": next_before})


@app.get("/api/visitor")
def get_visitor(request: Request):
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
    visitor = await run_in_threadpool(db.keyed_hash, f"ip:{client_ip}")
    if until := await run_in_threadpool(db.active_block, visitor, now):
        return JSONResponse({"error": strikes.blocked_message(until, lang),
                             "blocked_until": strikes.format_time(until)}, status_code=403)

    text_key = await run_in_threadpool(db.keyed_hash, f"text:{strikes.text_key_source(content)}")
    count, same = await run_in_threadpool(db.strike_state, visitor, text_key, strikes.window_start(now))
    if same:            # the same text was rejected before: same answer, no model call
        d = policy.Decision("REJECTED", same["category"], same["toxicity_score"], "", "repeat", "rule")
        details = {"policy_version": policy.active().version_label}
    else:
        result = await pipeline.moderate(author, content)
        d, details = result.decision, result.details
        if d.status != "REJECTED":
            comment_id = await run_in_threadpool(db.add_comment, author, content, d, details)
            return JSONResponse({"id": comment_id, "status": d.status, "category": d.category,
                                 "toxicity_score": d.toxicity_score, "reason": d.reason})

    # Rejected: nothing of the comment is stored, the visitor gets a strike.
    strike = count + 1
    await run_in_threadpool(db.record_rejection, visitor, text_key, now, d, details, bool(same),
                            strikes.window_start(now))
    blocked_until = None
    if strike >= config.BLOCK_AFTER_REJECTIONS:
        until = now + config.BLOCK_HOURS * 3600
        await run_in_threadpool(db.block_visitor, visitor, now, until, strike)
        blocked_until = strikes.format_time(until)
    return JSONResponse({"id": None, "status": "REJECTED", "category": d.category, "toxicity_score": d.toxicity_score,
                         "reason": strikes.message(strike, bool(same), d.reason, lang), "strikes": strike,
                         "blocked_until": blocked_until})


@app.post("/api/v1/moderate")
async def moderate_for_site(payload: SiteSubmission, site: str = Depends(require_site)):
    """A client site asks before it publishes a comment. APPROVED: publish; NEEDS_REVIEW: hold it as pending, a
    moderator decides here and the site hears about it through its webhook; REJECTED: refuse it with the reason.
    Rejected comments are not stored, as on this server's own page."""
    content = payload.content.strip()
    if not content:
        return JSONResponse({"error": "Comment cannot be empty."}, status_code=400)
    if not site_limiter.allow(site):
        return JSONResponse({"error": "Too many requests from this site. Please wait a minute."}, status_code=429)
    result = await pipeline.moderate(payload.author.strip() or "Anonymous", content)
    d, details = result.decision, result.details
    comment_id = None
    if d.status == "REJECTED":
        await run_in_threadpool(db.record_rejection, None, None, strikes.now(), d, details, False,
                                strikes.window_start(strikes.now()))
    else:
        comment_id = await run_in_threadpool(db.add_comment, payload.author.strip() or "Anonymous", content, d,
                                              details, site, payload.post_ref)
    return JSONResponse({"id": comment_id, "status": d.status, "category": d.category,
                         "toxicity_score": d.toxicity_score, "reason": d.reason,
                         "policy_version": details.get("policy_version")})


@app.get("/api/admin/comments", dependencies=[Depends(require_admin)])
def get_audit_log(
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
def get_events(comment_id: int):
    """The audit trail of one comment: who decided what, when, and with which model and prompt."""
    return JSONResponse({"events": db.events(comment_id)})


@app.get("/api/admin/policy", dependencies=[Depends(require_admin)])
def get_policy():
    """The policy in force: name, version, digest, the action per category and the review threshold."""
    return JSONResponse(policy.active().describe())


@app.get("/api/admin/agreement", dependencies=[Depends(require_admin)])
def get_agreement():
    """How often moderators took down what was published automatically, and how they decided what was held."""
    return JSONResponse(agreement.summary())


@app.get("/api/admin/agreement/cases", dependencies=[Depends(require_admin)])
def get_agreement_cases():
    """The moderators' decisions as labelled eval cases (JSON lines), for evals/run_evals.py --dataset."""
    lines = "".join(json.dumps(case, ensure_ascii=False) + "\n" for case in agreement.cases())
    return Response(lines, media_type="application/x-ndjson",
                    headers={"Content-Disposition": 'attachment; filename="moderator-cases.jsonl"'})


@app.get("/api/admin/audit/verify", dependencies=[Depends(require_admin)])
def verify_audit():
    """Checks the hash chain of the audit log: ok, or the id of the first event that was changed or follows a
    removed one."""
    return JSONResponse(db.verify_audit_chain())


@app.post("/api/moderate")
def manual_override(action: ModerationAction, background: BackgroundTasks,
                          moderator: str = Depends(require_admin)):
    site = db.comment_site(action.comment_id)
    event_id = db.set_status(action.comment_id, action.new_status, moderator, action.reason)
    if event_id is None:
        raise HTTPException(status_code=404, detail="Comment not found.")
    if site:
        background.add_task(webhooks.notify, site, action.comment_id, action.new_status, event_id)
    return JSONResponse({"status": "updated"})


@app.delete("/api/admin/comments/{comment_id}")
def delete_comment(comment_id: int, body: WithReason, background: BackgroundTasks,
                         moderator: str = Depends(require_admin)):
    """Permanently remove a comment, e.g. one that contains someone's personal data. The audit log keeps who, when
    and why, but none of the personal data. A client site is told to delete its copy too."""
    site = db.comment_site(comment_id)
    event_id = db.delete_comment(comment_id, moderator, body.reason)
    if event_id is None:
        raise HTTPException(status_code=404, detail="Comment not found.")
    if site:
        background.add_task(webhooks.notify, site, comment_id, "DELETED", event_id)
    return JSONResponse({"status": "deleted"})


@app.get("/api/admin/rejections", dependencies=[Depends(require_admin)])
def get_rejections():
    """Rejected comments are not stored: how many there were in the strike window, by category, and who is blocked."""
    now = strikes.now()
    summary = db.rejection_summary(strikes.window_start(now), now)
    for b in summary["blocked"]:
        b["until"] = strikes.format_time(b["until"])
    return JSONResponse({**summary, "window_hours": config.STRIKE_WINDOW_H})


@app.post("/api/admin/blocks/{block_id}/lift")
def lift_block(block_id: int, body: WithReason, moderator: str = Depends(require_admin)):
    """A moderator ends a visitor's block early; the visitor's strikes start again from zero."""
    if not db.lift_block(block_id, strikes.now(), moderator, body.reason):
        raise HTTPException(status_code=404, detail="No active block with this id.")
    return JSONResponse({"status": "lifted"})


@app.get("/api/admin/actions", dependencies=[Depends(require_admin)])
def get_recent_actions(limit: int = Query(default=20, ge=1, le=100)):
    """The latest deletions and unblocks, with who and why: actions that no longer show in the comment list."""
    return JSONResponse({"actions": db.recent_actions(limit)})
