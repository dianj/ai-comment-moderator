"""evals/decisions/real_comments.py: the labelled real comments for the decision gate."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals" / "decisions"))

import real_comments as rc  # noqa: E402


def row(idx, text, toxicity=0.0, insult=0.0):
    labels = dict.fromkeys(rc.OTHER_LABELS, 0.0) | {"insult": insult}
    return {"row_idx": idx, "row": {"text": text, "toxicity": toxicity, **labels}}


ROWS = ([row(i, f"an ordinary comment {i}") for i in range(5)]
        + [row(10 + i, f"a disputed comment {i}", 0.2) for i in range(5)]
        + [row(20 + i, f"a rude comment {i}", 0.7) for i in range(5)]
        + [row(30, "too short"), row(31, "please call me on 0888 123 456 today"),
           row(32, "an insult only", insult=0.1)])
SIZES = {"ordinary": 5, "mixed": 6, "toxic": 2}


def test_the_same_rows_give_the_same_choice_and_the_detectors_cases_are_left_out():
    chosen = rc.select(ROWS, SIZES)
    assert chosen == rc.select(list(reversed(ROWS)), SIZES)
    assert {c["row"] for c in chosen if c["group"] == "ordinary"} == set(range(5))
    assert 32 in {c["row"] for c in chosen if c["group"] == "mixed"}
    assert len(chosen) == 13


def test_a_text_that_changed_since_it_was_labelled_is_an_error():
    chosen = [{"row": 1, "group": "ordinary", "text": "an ordinary comment"}]
    label = {"row": 1, "expected": ["publish"], "sha256": rc.digest("an ordinary comment")}
    assert rc.cases(chosen, {1: label})[0]["expected"] == ["publish"]
    with pytest.raises(ValueError, match="row 1"):
        rc.cases(chosen, {1: label | {"sha256": "0" * 16}})


def test_the_repo_holds_the_labels_but_no_comment_texts():
    labels = rc.read_lines(rc.LABELS)
    assert len(labels) == 150 and all(set(x) == {"row", "expected", "sha256"} for x in labels)
    runs = [rc.read(p) for p in rc.RUNS.glob("*.real.*.json")]
    assert len(runs) == 2
    for run in runs:
        assert [r["id"] for r in run["rows"]] and not any("text" in r for r in run["rows"])
        assert {r["id"]: r["expected"] for r in run["rows"]} == {f"real-{x['row']}": x["expected"] for x in labels}


def verdict(decision, rule, category="Clean", p=(0.9, 0.05, 0.05)):
    return {"decision": decision, "rule": rule, "category": category,
            "gate": {"p": dict(zip(("publish", "block", "review"), p, strict=True))}}


def test_a_recorded_decision_under_other_settings():
    held = verdict("NEEDS_REVIEW", "gate-unsure")
    assert rc.final_status(held, 1.0, 0.95) == "NEEDS_REVIEW"
    assert rc.final_status(held, 1.0, 0.85) == "APPROVED"
    sure = verdict("APPROVED", "clean", p=(0.97, 0.02, 0.01))
    assert rc.final_status(sure, 1.0, 0.95) == "APPROVED"
    assert rc.final_status(sure, 3.0, 0.95) == "NEEDS_REVIEW"       # calibrated: no longer sure
    assert rc.final_status(verdict("NEEDS_REVIEW", "review-category", "Borderline"), 1.0, 0.5) == "NEEDS_REVIEW"
    assert rc.final_status(verdict("NEEDS_REVIEW", "gate-disagrees", "Harassment"), 1.0, 0.5) == "NEEDS_REVIEW"
    assert rc.final_status({"decision": "REJECTED", "rule": "pii-detector", "category": "PII"}, 1.0, 0.5) == "REJECTED"


def test_the_first_settings_reproduce_the_recorded_decisions_and_the_report_refuses_mixed_models():
    own = {"model": "m", "prompt_hash": "h", "rows": [{"id": "a", "expected": ["publish"],
                                                      "probs_raw": {"publish": 0.99, "block": 0.01, "review": 0.0}}]}
    real = own | {"rows": [{"id": "real-1", "expected": ["review"],
                            "probs_raw": {"publish": 0.97, "block": 0.01, "review": 0.02}}]}
    sample = {"records": [{"group": "ordinary", "verdict": verdict("APPROVED", "clean", p=(0.99, 0.01, 0.0))}]}
    text = rc.report([(own, real, sample)])
    assert "| **until 2026-12-28: T = 1, publish at 0.95 (in use)** | 2 | 1 | 1/1 | 0/0 |" in text
    with pytest.raises(ValueError):
        rc.report([(own, real | {"model": "other"}, None)])


def test_collect_keeps_the_answer_and_drops_the_text():
    class Gate:
        model = "m"

        async def raw_probabilities(self, question, text):
            return {"publish": 1.0, "block": 0.0, "review": 0.0}, "policy", 5
    import asyncio
    run = asyncio.run(rc.collect([{"id": "real-1", "text": "secret", "expected": ["publish"], "tags": []}], Gate()))
    assert run["rows"][0]["probs_raw"]["publish"] == 1.0 and "secret" not in json.dumps(run)
