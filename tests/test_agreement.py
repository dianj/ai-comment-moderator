"""How often moderators agree with the automatic decisions, and their decisions as labelled eval cases."""
import json
import sys
from pathlib import Path

import pytest

from moderator import policy

ROOT = Path(__file__).resolve().parent.parent
HEADERS = {"X-Admin-Token": "test-admin-token"}


def post(client, fake_lm, content, decision="APPROVED", category="Clean", score=5):
    fake_lm.verdict(decision, category, score, "Because.")
    r = client.post("/api/comments", json={"author": "Tester", "content": content})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def decide(client, cid, status):
    r = client.post("/api/moderate", headers=HEADERS,
                    json={"comment_id": cid, "new_status": status, "reason": "Checked by hand."})
    assert r.status_code == 200


def agreement(client):
    return client.get("/api/admin/agreement", headers=HEADERS).json()


def cases(client):
    r = client.get("/api/admin/agreement/cases", headers=HEADERS)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    return [json.loads(line) for line in r.text.splitlines()]


@pytest.mark.parametrize("path", ["/api/admin/agreement", "/api/admin/agreement/cases"])
def test_only_moderators_see_it(client, path):
    assert client.get(path).status_code == 401


def test_nothing_decided_yet_gives_no_rate(client):
    """The seeded demo comments have no audit event: nobody decided them."""
    body = agreement(client)
    assert body["published"] == {"total": 0, "overruled": 0, "overrule_rate": None}
    assert body["held"] == {"total": 0, "waiting": 0, "approved": 0, "rejected": 0, "deleted": 0}
    assert cases(client) == []


def test_published_comments_a_moderator_takes_down_are_overruled(client, fake_lm):
    kept, blocked, deleted, restored = (post(client, fake_lm, f"Comment number {n} about the article")
                                        for n in ("one", "two", "three", "four"))
    decide(client, blocked, "REJECTED")
    client.request("DELETE", f"/api/admin/comments/{deleted}", headers=HEADERS, json={"reason": "Off topic."})
    decide(client, restored, "REJECTED")
    decide(client, restored, "APPROVED")          # the last decision counts
    body = agreement(client)
    assert body["published"] == {"total": 4, "overruled": 2, "overrule_rate": 0.5}
    assert body["by_category"] == {"Clean": {"published": 4, "overruled": 2, "held": 0, "approved": 0, "rejected": 0}}


def test_held_comments_are_counted_by_what_the_moderator_decided(client, fake_lm):
    ids = [post(client, fake_lm, f"Borderline remark {n}", "NEEDS_REVIEW", "Borderline", 40)
           for n in ("one", "two", "three")]
    decide(client, ids[0], "APPROVED")
    decide(client, ids[1], "REJECTED")
    body = agreement(client)
    assert body["held"] == {"total": 3, "waiting": 1, "approved": 1, "rejected": 1, "deleted": 0}
    assert body["published"]["total"] == 0        # approving a held comment is not an automatic publication
    assert body["by_category"]["Borderline"] == {"published": 0, "overruled": 0, "held": 3, "approved": 1,
                                                 "rejected": 1}


def test_comments_held_because_the_model_was_down_are_not_its_opinion(client, fake_lm, monkeypatch):
    from moderator import llm

    async def down(*args):
        raise llm.LLMError("no answer")
    monkeypatch.setattr(llm, "classify", down)
    cid = client.post("/api/comments", json={"author": "T", "content": "A normal remark"}).json()["id"]
    decide(client, cid, "APPROVED")
    body = agreement(client)
    assert body["held"]["total"] == 0 and body["fallback"] == 1 and body["by_category"] == {}


def test_decided_comments_become_cases_the_eval_runner_reads(client, fake_lm, tmp_path):
    wrong = post(client, fake_lm, "Everyone who reads this blog is a fool")
    held = post(client, fake_lm, "Не съм сигурен, че авторът е прав", "NEEDS_REVIEW", "Borderline", 40)
    post(client, fake_lm, "Nobody looked at this one")
    decide(client, wrong, "REJECTED")
    decide(client, held, "APPROVED")
    rows = cases(client)
    assert rows == [
        {"id": f"moderator-{wrong}", "group": "moderator", "lang": "en",
         "content": "Everyone who reads this blog is a fool", "expect": ["REJECTED"], "note": "was APPROVED (Clean)"},
        {"id": f"moderator-{held}", "group": "moderator", "lang": "bg", "content": "Не съм сигурен, че авторът е прав",
         "expect": ["APPROVED"], "note": "was NEEDS_REVIEW (Borderline)"}]
    sys.path.insert(0, str(ROOT / "evals"))
    from run_evals import grade, load_cases
    path = tmp_path / "cases.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    loaded = load_cases(path=path)
    assert loaded == rows
    assert grade(loaded[0], {"decision": "APPROVED", "category": "Clean"}) != grade(
        loaded[0], {"decision": "REJECTED", "category": "Clean"})


def test_a_comment_with_personal_data_is_left_out_of_the_cases(client, fake_lm, monkeypatch):
    """Such a comment is normally rejected and not stored; one stored under an older rule must not be exported."""
    monkeypatch.setattr(policy, "decide_without_llm", lambda *args: None)
    cid = post(client, fake_lm, "Call me on 0888 123 456", "NEEDS_REVIEW", "Borderline", 40)
    decide(client, cid, "REJECTED")
    assert cases(client) == []
