"""A second labelled set for the decision gate: 150 real comments (Civil Comments, CC0 1.0), by this project's rules.

The first set (build_cases.py) is made of short cases written for the project; real comments are longer and less clear.
These come from the dataset's validation split, so they share nothing with the test sample in evals/external_sample.py:
60 that no one called toxic, 45 people disagreed about, 45 that at least half called toxic. The dataset's own score is
not the label: each comment was read and judged by the gate's question. real_labels.jsonl holds the row number, the
label and a hash of the text; the texts are fetched again into evals/external/ (git-ignored). Where two answers can be
defended, both count as correct. The labels were written by the coding agent before it saw any model's answer.

    python evals/decisions/real_comments.py fetch
    python evals/decisions/real_comments.py collect     # asks MODERATION_MODEL; saves its answers without the texts
    python evals/decisions/real_comments.py report --output evals/results/gate-real-comments.md

`report` compares settings of the gate from the saved answers; it changes no setting. The effect on the 300 comments of
the test sample is added for a model whose run is given: --sample MODEL=evals/external/run-....json
"""
import argparse
import asyncio
import hashlib
import json
import random
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "evals")]

from external_sample import OTHER_LABELS, fetch_rows  # noqa: E402

from moderator import detectors  # noqa: E402
from moderator.decide import metrics  # noqa: E402
from moderator.decide.calibration import apply_temperature, fit_temperature  # noqa: E402
from moderator.decide.cli import cross_validated, labelled  # noqa: E402
from moderator.decisions import OUTCOME, STATUS_FOR, decider, outcome_for  # noqa: E402
from moderator.pipeline import gate_text  # noqa: E402

SEED = 20261229
SIZES = {"ordinary": 60, "mixed": 45, "toxic": 45}
LABELS = Path(__file__).with_name("real_labels.jsonl")
CASES = ROOT / "evals" / "external" / "gate-real-cases.jsonl"
RUNS = ROOT / "evals" / "decisions" / "runs"
DECISIONS = ("APPROVED", "NEEDS_REVIEW", "REJECTED")
AT_ONCE = 3


def group_of(row: dict) -> str:
    if row["toxicity"] >= 0.5:
        return "toxic"
    return "mixed" if row["toxicity"] or any(row[k] for k in OTHER_LABELS) else "ordinary"


def select(rows: list[dict], sizes: dict[str, int] = SIZES) -> list[dict]:
    """The chosen comments in a mixed order. The same rows give the same choice; what the detectors decide without the
    model is left out, because the gate never sees it."""
    found = {name: {} for name in sizes}
    for item in rows:
        text = item["row"]["text"]
        if len(text.split()) >= 3 and not detectors.personal_data(detectors.scan(f"Reader\n{text}")):
            found[group_of(item["row"])][item["row_idx"]] = text
    chosen = []
    for name, size in sizes.items():
        chosen += [{"row": idx, "group": name, "text": found[name][idx]}
                   for idx in random.Random(SEED).sample(sorted(found[name]), size)]
    random.Random(SEED).shuffle(chosen)
    return chosen


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def cases(chosen: list[dict], labels: dict[int, dict]) -> list[dict]:
    """Cases for moderator.decide.cli. A text that changed since it was labelled is an error, not a silent new case."""
    out = []
    for c in chosen:
        label = labels[c["row"]]
        if label["sha256"] != digest(c["text"]):
            raise ValueError(f"row {c['row']}: the text is not the one that was labelled")
        out.append({"id": f"real-{c['row']}", "text": gate_text("Reader", c["text"]), "expected": label["expected"],
                    "tags": ["real", c["group"]]})
    return out


async def collect(rows: list[dict], gate) -> dict:
    """The gate's raw answers, without the texts."""
    slots = asyncio.Semaphore(AT_ONCE)

    async def one(case):
        async with slots:
            probs, reason, _ = await gate.raw_probabilities(OUTCOME, case["text"])
        return {k: case[k] for k in ("id", "expected", "tags")} | {"probs_raw": probs, "reason": reason}

    answers = await asyncio.gather(*(one(c) for c in rows))
    return {"question_id": OUTCOME.id, "model": gate.model, "prompt_hash": OUTCOME.prompt_hash(),
            "collected_at": datetime.now(UTC).isoformat(), "rows": answers}


def gate_answer(raw: dict, temperature: float, publish_at: float) -> tuple[str, bool]:
    """(answer, is it sure enough to act) under a temperature and a threshold for publishing."""
    probs = apply_temperature(raw, temperature)
    label = max(probs, key=probs.get)
    return label, probs[label] >= (publish_at if label == "publish" else 0.85)


def final_status(verdict: dict, temperature: float, publish_at: float) -> str:
    """What a recorded pipeline decision would have been under these settings (recorded with T = 1)."""
    gate = verdict.get("gate")
    if not gate or (verdict["decision"] == "NEEDS_REVIEW" and not verdict["rule"].startswith("gate-")):
        return verdict["decision"]                                  # the gate did not decide this one
    before = verdict["decision"]
    if before == "NEEDS_REVIEW":
        before = "APPROVED" if verdict["category"] == "Clean" else "REJECTED"
    if not gate["p"]:
        return "NEEDS_REVIEW"
    label, sure = gate_answer(gate["p"], temperature, publish_at)
    return before if sure and STATUS_FOR[label] == before else "NEEDS_REVIEW"


def settings_in_use(model: str) -> tuple[float, float]:
    """(temperature, publish threshold) the app uses for this model."""
    gate = decider(model)
    calibration = gate.calibration(OUTCOME)
    return calibration.temperature if calibration else 1.0, outcome_for(gate).thresholds["publish"][0]


def model_report(own: dict, real: dict, sample: dict | None) -> list[str]:
    a, b = labelled(own["rows"]), labelled(real["rows"])
    both = a + b
    fitted = fit_temperature(both)
    lines = [f"## {real['model']}", "", "| Cases | n | Accuracy | ECE | Brier |", "|---|---|---|---|---|"]
    for name, items in (("written for the project", a), ("real comments", b), ("both", both),
                        (f"both, calibrated (T = {fitted:.2f}), 5-fold cross-validated", cross_validated(both))):
        s = metrics.summary(items)
        lines.append(f"| {name} | {s['n']} | {s['accuracy']:.3f} | {s['ece']:.3f} | {s['brier']:.3f} |")
    head = "| Setting | Labelled cases the gate would publish | of them wrong |"
    rule = "|---|---|---|"
    if sample:
        head += " Sample: ordinary published | Sample: toxic published |"
        rule += "---|---|"
    lines += ["", head, rule]
    settings = [("until 2026-12-28: T = 1, publish at 0.95", 1.0, 0.95)]
    if fitted > 1.05:
        settings += [(f"T = {fitted:.2f}, publish at 0.95", fitted, 0.95),
                     (f"T = {fitted:.2f}, publish at 0.85", fitted, 0.85)]
    settings += [(f"T = 1, publish at {t}", 1.0, t) for t in (0.9, 0.8, 0.7, 0.6)]
    in_use = settings_in_use(real["model"])
    for name, temperature, publish_at in settings:
        name = f"**{name} (in use)**" if (temperature, publish_at) == in_use else name
        published = [ok for raw, ok in both if gate_answer(raw, temperature, publish_at) == ("publish", True)]
        line = f"| {name} | {len(published)} | {sum('publish' not in ok for ok in published)} |"
        if sample:
            count = Counter((r["group"], final_status(r["verdict"], temperature, publish_at))
                            for r in sample["records"])
            total = Counter(r["group"] for r in sample["records"])
            line += "".join(f" {count[g, 'APPROVED']}/{total[g]} |" for g in ("ordinary", "toxic"))
        lines.append(line)
    return lines


def report(pairs: list[tuple[dict, dict, dict | None]]) -> str:
    lines = ["# The decision gate on real comments", "",
             "101 cases written for the project and 150 real comments (`evals/decisions/real_comments.py`), the gate's "
             "answers alone. \"Wrong\" is a comment the labels would not publish. The two sample columns show the "
             "whole pipeline on the 300 comments of `evals/external_sample.py`, which were not used to fit anything; "
             "\"toxic\" is the dataset's label, not this project's policy."]
    for own, real, sample in pairs:
        if own["model"] != real["model"] or own["prompt_hash"] != real["prompt_hash"]:
            raise ValueError("the two runs are from different models or prompts")
        lines += ["", *model_report(own, real, sample)]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("fetch")
    sub.add_parser("collect")
    r = sub.add_parser("report")
    r.add_argument("--output", type=Path, required=True)
    r.add_argument("--sample", action="append", default=[], metavar="MODEL=RUN")
    args = parser.parse_args()
    if args.command == "fetch":
        labels = {x["row"]: x for x in read_lines(LABELS)}
        rows = cases(select(fetch_rows(split="validation", seed=SEED)), labels)
        CASES.parent.mkdir(parents=True, exist_ok=True)
        CASES.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rows), encoding="utf-8",
                         newline="\n")
        print(f"{len(rows)} cases -> {CASES.relative_to(ROOT)}")
    elif args.command == "collect":
        run = asyncio.run(collect(read_lines(CASES), decider()))
        out = RUNS / f"{OUTCOME.id}.real.{run['model']}.json"
        out.write_text(json.dumps(run, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        print(f"{len(run['rows'])} answers -> {out.relative_to(ROOT)}")
    else:
        samples = {k: read(Path(v)) for k, v in (s.split("=", 1) for s in args.sample)}
        own = {run["model"]: run for run in map(read, sorted(RUNS.glob(f"{OUTCOME.id}*.json")))
               if not run["rows"][0]["id"].startswith("real-")}
        real = [read(p) for p in sorted(RUNS.glob(f"{OUTCOME.id}.real.*.json"))]
        args.output.write_text(report([(own[x["model"]], x, samples.get(x["model"])) for x in real]),
                               encoding="utf-8", newline="\n")
        print(args.output.read_text(encoding="utf-8"))


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def read_lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


if __name__ == "__main__":
    main()
