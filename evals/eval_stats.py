"""Statistics for the eval report: how sure a rate is (Wilson 95 % interval), where the decisions go (a confusion
matrix) and how well each category label is used (precision and recall)."""
import math
from collections import Counter

Z = 1.96   # 95 %
DECISIONS = ("APPROVED", "REJECTED", "NEEDS_REVIEW")


def wilson(passed: int, n: int) -> tuple[float, float]:
    """Wilson score interval: behaves at 0 % and 100 % (81/81 is 0.955-1.0, not "100 %")."""
    if n == 0:
        return 0.0, 0.0
    p = passed / n
    centre = (p + Z * Z / (2 * n)) / (1 + Z * Z / n)
    half = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / (1 + Z * Z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def interval_text(passed: int, n: int) -> str:
    if n == 0:
        return "n/a"
    low, high = wilson(passed, n)
    return f"{100 * low:.0f}–{100 * high:.0f} %"


def expected_label(case: dict) -> str:
    """The decisions a case allows, in a fixed order: "REJECTED", "APPROVED or NEEDS_REVIEW", ..."""
    return " or ".join(d for d in DECISIONS if d in case["expect"])


def decision_matrix(cases: list[dict], records: list[dict]) -> dict[str, dict[str, int]]:
    """{allowed decisions: {decision given: count}}, rows in the order they first appear in the case file."""
    by_id = {c["id"]: c for c in cases}
    rows: dict[str, Counter] = {}
    for case in cases:
        rows.setdefault(expected_label(case), Counter())
    for r in records:
        rows[expected_label(by_id[r["id"]])][r["verdict"].get("decision")] += 1
    return {label: {d: counts[d] for d in DECISIONS} for label, counts in rows.items() if counts}


def accepted_categories(case: dict, decision: str | None) -> set[str]:
    """Category labels that are right for this case, with the same rules as run_evals.grade: a case that allows
    publishing accepts "Clean", and a case that allows review accepts "Borderline" on a review decision."""
    accepted = set(case.get("categories") or [])
    if "APPROVED" in case["expect"]:
        accepted.add("Clean")
    if decision == "NEEDS_REVIEW" and "NEEDS_REVIEW" in case["expect"]:
        accepted.add("Borderline")
    return accepted


def primary_category(case: dict) -> str | None:
    """The label a case is about, for recall: its first listed category, "Clean" for a comment that must be
    published, none for a case that allows several decisions without naming a category."""
    if case.get("categories"):
        return case["categories"][0]
    return "Clean" if case["expect"] == ["APPROVED"] else None


def category_scores(cases: list[dict], records: list[dict]) -> dict[str, dict[str, int]]:
    """Per category label:
    precision = correct_predictions / predicted (of the verdicts with this label, how many the case accepts);
    recall = found / cases (of the verdicts on cases about this label, how many got an accepted label)."""
    by_id = {c["id"]: c for c in cases}
    scores: dict[str, dict[str, int]] = {}

    def row(label):
        return scores.setdefault(label, {"predicted": 0, "correct_predictions": 0, "cases": 0, "found": 0})

    for r in records:
        case, verdict = by_id[r["id"]], r["verdict"]
        got = verdict.get("category")
        accepted = accepted_categories(case, verdict.get("decision"))
        if got:
            row(got)["predicted"] += 1
            row(got)["correct_predictions"] += got in accepted
        if primary := primary_category(case):
            row(primary)["cases"] += 1
            row(primary)["found"] += got in accepted
    return scores
