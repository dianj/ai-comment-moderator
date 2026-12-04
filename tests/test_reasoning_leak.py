"""Qwen 3.8 27B UD-Q3_K_XL (LineCare evals, 2026-12-03): with reasoning off the prompt already closes the think block,
yet the model sometimes writes a draft, a second "</think>" and then the answer; LM Studio leaves all of it in the
content. Here that lands in the verdict's reason (shown to the commenter) or before the JSON: only the text after
the last "</think>" counts."""
import json

from moderator.llm import parse_verdict, strip_reasoning

LEAKED = ("I'm sorry, but I don't have that information.\n</think>\n\n"
          "I'm sorry, I don't have that information. Is there anything else I can help you with?")
FINAL = "I'm sorry, I don't have that information. Is there anything else I can help you with?"
VERDICT = {"decision": "APPROVED", "category": "Clean", "toxicity_score": 3, "reason": "A polite question."}


def post(client, content):
    r = client.post("/api/comments", json={"author": "Тест", "content": content})
    assert r.status_code == 200, r.text
    return r.json()


def test_only_the_text_after_the_last_closing_tag_is_kept():
    assert strip_reasoning(LEAKED) == FINAL
    assert strip_reasoning("<think>plan</think>Answer.</think>") == "Answer."
    assert strip_reasoning("No tag here.") == "No tag here."


def test_a_draft_before_the_verdict_is_dropped():
    raw = "Looks clean to me.\n</think>\n\n" + json.dumps(VERDICT)
    assert parse_verdict(raw).decision == "APPROVED"


def test_the_commenter_never_sees_the_draft_or_the_tag(client, fake_lm):
    fake_lm.verdict("APPROVED", "Clean", 3, LEAKED)
    body = post(client, "Is there a newsletter?")
    assert body["status"] == "APPROVED" and body["reason"] == FINAL


def test_a_verdict_after_a_draft_is_used_not_the_fallback(client, fake_lm):
    fake_lm.raw("Looks clean to me.\n</think>\n\n" + json.dumps(VERDICT))
    body = post(client, "Is there a newsletter?")
    assert (body["status"], body["category"]) == ("APPROVED", "Clean")


def test_a_json_draft_before_the_verdict_is_dropped():
    # review find: the draft itself can be JSON, so there is no tag before the first "{"
    draft = {**VERDICT, "decision": "REJECTED", "category": "Spam"}
    assert parse_verdict(json.dumps(draft) + "\n</think>\n\n" + json.dumps(VERDICT)).decision == "APPROVED"
