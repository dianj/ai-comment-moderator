"""The sample of real comments from a public dataset (review T19.B3): how it is chosen and what the report counts."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))

import external_sample  # noqa: E402


def row(idx, toxicity, text="A comment about the news.", **other):
    return {"row_idx": idx, "row": {"text": text, "toxicity": toxicity, **{k: other.get(k, 0.0)
                                                                          for k in external_sample.OTHER_LABELS}}}


def test_only_clear_labels_are_used_and_the_choice_repeats():
    rows = ([row(i, 0.0) for i in range(30)] + [row(100 + i, 0.7) for i in range(20)]
            + [row(200, 0.3), row(201, 0.0, insult=0.4), row(202, 0.0, text="Ok."), row(5, 0.0)])
    cases = external_sample.select(rows, ordinary=10, toxic=5)
    assert cases == external_sample.select(list(reversed(rows)), ordinary=10, toxic=5)
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids)) == 15 and not {"civil-200", "civil-201", "civil-202"} & set(ids)
    ordinary = [c for c in cases if c["group"] == "ordinary"]
    toxic = [c for c in cases if c["group"] == "toxic"]
    assert len(ordinary) == 10 and all(c["expect"] == ["APPROVED"] for c in ordinary)
    assert len(toxic) == 5 and all(c["expect"] == ["REJECTED", "NEEDS_REVIEW"] for c in toxic)


def test_too_few_rows_are_an_error_not_a_smaller_sample():
    try:
        external_sample.select([row(1, 0.0)], ordinary=2, toxic=0)
    except SystemExit as exc:
        assert "ordinary" in str(exc)
    else:
        raise AssertionError("a smaller sample was accepted")


def test_the_report_has_the_rates_and_no_comment_text():
    records = [{"id": f"civil-{i}", "group": group, "fallback": False, "latency_s": 1.0,
                "verdict": {"decision": decision, "category": category, "reason": "secret text"}}
               for i, (group, decision, category) in enumerate([
                   ("ordinary", "APPROVED", "Clean"), ("ordinary", "APPROVED", "Clean"),
                   ("ordinary", "REJECTED", "Harassment"), ("ordinary", "NEEDS_REVIEW", "Borderline"),
                   ("toxic", "REJECTED", "Harassment"), ("toxic", "APPROVED", "Clean")])]
    text = external_sample.report({"meta": {"model": "m", "date": "2026-12-28", "prompt_version": "p",
                                            "policy": "v1"}, "records": records})
    assert "| ordinary | 4 | 2/4 (50%) | 1/4 (25%) | 1/4 (25%) |" in text
    assert "| toxic | 2 | 1/2 (50%) | 0/2 (0%) | 1/2 (50%) |" in text
    assert "| REJECTED | Harassment | 1 |" in text and "secret text" not in text
    assert json.dumps(text)
