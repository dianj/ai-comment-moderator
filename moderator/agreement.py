"""Moderators against the automatic decisions, computed from the audit log.

Two different questions, so two counts:
  published - comments the pipeline published by itself: how many did a moderator take down later (overruled)?
  held      - comments it left to a person: what did the person decide?
Rejected comments are not stored (moderator/strikes.py), so nobody reviews them and a wrong rejection does not show
here. Comments held because the model did not answer are counted apart: they are not its opinion.
"""
import json
from collections import defaultdict

from . import db, detectors


def _history(rows) -> dict[int, dict]:
    """comment id -> the automatic decision and the last human one (APPROVED, REJECTED, DELETED or None)."""
    comments = {}
    for r in rows:
        if r["action"] == "created":
            verdict = (json.loads(r["details"]) if r["details"] else {}).get("verdict") or {}
            comments[r["comment_id"]] = {"actor": r["actor"], "automatic": r["to_status"],
                                         "category": verdict.get("category"), "human": None}
        elif r["actor"] == "human" and r["comment_id"] in comments:
            comments[r["comment_id"]]["human"] = "DELETED" if r["action"] == "deleted" else r["to_status"]
    return comments


def summary() -> dict:
    published = {"total": 0, "overruled": 0}
    held = {"total": 0, "waiting": 0, "approved": 0, "rejected": 0, "deleted": 0}
    by_category = defaultdict(lambda: {"published": 0, "overruled": 0, "held": 0, "approved": 0, "rejected": 0})
    fallback = 0
    for c in _history(db.decision_events()).values():
        if c["actor"] == "fallback":
            fallback += 1
            continue
        category = by_category[c["category"]] if c["category"] else defaultdict(int)     # rules give no category
        if c["automatic"] == "APPROVED":
            overruled = c["human"] in ("REJECTED", "DELETED")
            published["total"] += 1
            published["overruled"] += overruled
            category["published"] += 1
            category["overruled"] += overruled
        elif c["automatic"] == "NEEDS_REVIEW":
            outcome = (c["human"] or "waiting").lower()
            held["total"] += 1
            held[outcome] += 1
            category["held"] += 1
            if outcome in ("approved", "rejected"):
                category[outcome] += 1
    rate = round(published["overruled"] / published["total"], 4) if published["total"] else None
    return {"published": {**published, "overrule_rate": rate}, "held": held, "fallback": fallback,
            "by_category": dict(sorted(by_category.items()))}


def cases() -> list[dict]:
    """The comments a moderator decided, as labelled cases for `evals/run_evals.py --dataset`. Deleted comments are
    gone, and a comment with personal data is left out: the file leaves the moderator panel."""
    history = _history(db.decision_events())
    result = []
    for row in db.comment_texts([cid for cid, c in history.items() if c["human"] in ("APPROVED", "REJECTED")]):
        if detectors.mask(row["content"]) != row["content"]:
            continue
        c = history[row["id"]]
        result.append({"id": f"moderator-{row['id']}", "group": "moderator",
                       "lang": "bg" if detectors.looks_bulgarian(row["content"]) else "en",
                       "content": row["content"], "expect": [c["human"]],
                       "note": f"was {c['automatic']} ({c['category'] or c['actor']})"})
    return result
