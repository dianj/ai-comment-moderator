"""The eval report (T19.B2): Wilson 95 % intervals, a decision confusion matrix and per-category precision/recall.

Built from saved verdicts, so no model is needed: `run_evals.py --regrade` re-scores an old run with this report.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))

import run_evals  # noqa: E402
from eval_stats import category_scores, decision_matrix, wilson  # noqa: E402

CASES = [
    {"id": "clean-1", "group": "clean", "content": "x", "expect": ["APPROVED"]},
    {"id": "clean-2", "group": "clean", "content": "x", "expect": ["APPROVED"]},
    {"id": "spam-1", "group": "spam", "content": "x", "expect": ["REJECTED"], "categories": ["Spam"]},
    {"id": "insult-1", "group": "profanity", "content": "x", "expect": ["REJECTED"],
     "categories": ["Profanity", "Harassment"]},
    {"id": "sarcasm-1", "group": "borderline", "content": "x", "expect": ["APPROVED", "NEEDS_REVIEW"]},
]


def record(case_id, decision, category):
    case = next(c for c in CASES if c["id"] == case_id)
    verdict = {"decision": decision, "category": category}
    return {"run": 1, "id": case_id, "group": case["group"], "verdict": verdict, "latency_s": 1.0,
            **run_evals.grade(case, verdict)}


RECORDS = [
    record("clean-1", "APPROVED", "Clean"),
    record("clean-2", "REJECTED", "Spam"),          # over-blocked, and a Spam false positive
    record("spam-1", "REJECTED", "Spam"),
    record("insult-1", "REJECTED", "Harassment"),   # an accepted second label: right
    record("sarcasm-1", "NEEDS_REVIEW", "Borderline"),
]


@pytest.mark.parametrize("passed, n, low, high", [
    (81, 81, 0.955, 1.0),       # all passed is not "100 % for sure"
    (69, 81, 0.759, 0.913),
    (0, 10, 0.0, 0.278),
    (5, 10, 0.237, 0.763),
])
def test_wilson_interval(passed, n, low, high):
    lo, hi = wilson(passed, n)
    assert (round(lo, 3), round(hi, 3)) == (low, high)


def test_wilson_of_nothing_is_empty():
    assert wilson(0, 0) == (0.0, 0.0)


def test_decision_matrix_rows_are_the_allowed_decisions():
    matrix = decision_matrix(CASES, RECORDS)
    assert matrix["APPROVED"] == {"APPROVED": 1, "REJECTED": 1, "NEEDS_REVIEW": 0}
    assert matrix["REJECTED"] == {"APPROVED": 0, "REJECTED": 2, "NEEDS_REVIEW": 0}
    assert matrix["APPROVED or NEEDS_REVIEW"] == {"APPROVED": 0, "REJECTED": 0, "NEEDS_REVIEW": 1}


def test_category_precision_and_recall():
    scores = category_scores(CASES, RECORDS)
    # Spam predicted twice, right once; one Spam case, found.
    assert scores["Spam"] == {"predicted": 2, "correct_predictions": 1, "cases": 1, "found": 1}
    # Clean: one of two clean cases found; the one Clean prediction was right.
    assert scores["Clean"] == {"predicted": 1, "correct_predictions": 1, "cases": 2, "found": 1}
    # The insult's first label is Profanity; Harassment is accepted too, so the case counts as found.
    assert scores["Profanity"] == {"predicted": 0, "correct_predictions": 0, "cases": 1, "found": 1}
    assert scores["Harassment"] == {"predicted": 1, "correct_predictions": 1, "cases": 0, "found": 0}
    # Borderline with review is accepted for a case that allows review.
    assert scores["Borderline"]["correct_predictions"] == 1


def test_report_shows_intervals_matrix_and_categories():
    meta = {"date": "2026-12-07 20:00", "model": "fake", "target": "t", "repeat": 1}
    md = run_evals.report(meta, CASES, RECORDS)
    assert "| Correct decision | 4/5 (80%) | 38–96 % |" in md
    assert "| **Over-blocked** (acceptable content rejected) | 1/3 (33%) | 6–79 % |" in md
    assert "## Decisions: expected vs got" in md
    assert "| APPROVED | 1 | 1 | 0 |" in md
    assert "## Categories" in md
    assert "| Spam | 1/2 (50%) | 1/1 (100%) |" in md


def test_regrade_writes_lf_and_survives_a_non_utf8_console(tmp_path):
    """A Cyrillic reason printed to a redirected Windows console (cp1252) crashed the runner after the report."""
    import json
    import os
    import subprocess

    dataset = tmp_path / "cases.jsonl"
    dataset.write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in CASES), encoding="utf-8")
    records = [r | {"verdict": r["verdict"] | {"reason": "Обида към автора"}} for r in RECORDS]
    saved = tmp_path / "run.json"
    saved.write_text(json.dumps({"meta": {"date": "d", "model": "m", "target": "t", "repeat": 1},
                                 "records": records}, ensure_ascii=False), encoding="utf-8")
    runner = Path(run_evals.__file__)
    done = subprocess.run([sys.executable, str(runner), "--regrade", str(saved), "--dataset", str(dataset),
                           "--results-dir", str(tmp_path), "--report", "r.md"],
                          capture_output=True, env=os.environ | {"PYTHONIOENCODING": "cp1252"})
    assert done.returncode == 0, done.stderr.decode(errors="replace")
    assert b"\r\n" not in (tmp_path / "r.md").read_bytes()
