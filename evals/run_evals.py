"""Moderation eval: run the labelled comments in evals/dataset.jsonl through the moderator
and score the verdicts.

Every case lists the decisions that count as correct (`expect`) and, for harmful content,
the categories that count as correct (`categories`). Besides plain accuracy the report
tracks the two errors that matter most for a comment section:

  * leaked       - content that was published (APPROVED) although it should not be
  * over-blocked - acceptable content that was REJECTED outright

Usage:
  python evals/run_evals.py                      # all cases, once
  python evals/run_evals.py --repeat 3           # consistency across runs
  python evals/run_evals.py --reasoning "" --report reasoning-default.md   # model default reasoning
  python evals/run_evals.py --only pii,injection-03
  python evals/run_evals.py --regrade evals/results/run-....json   # re-score saved verdicts
  python evals/run_evals.py --dataset other.jsonl --results-dir out/ # another case file, results elsewhere
"""
import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from eval_stats import category_scores, decision_matrix, interval_text

ROOT = Path(__file__).resolve().parent.parent
DATASET = ROOT / "evals" / "dataset.jsonl"
RESULTS = ROOT / "evals" / "results"
FALLBACK_CATEGORY = "System Fallback"  # what the moderator returns when the LLM call or parsing fails


def load_cases(only=None, path=DATASET):
    cases = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    if only:
        keys = {k.strip() for k in only.split(",") if k.strip()}
        cases = [c for c in cases if c["id"] in keys or c["group"] in keys]
    return cases


def make_moderator(base_url, model, reasoning):
    """Return (meta, fn(author, content) -> verdict dict) for the real pipeline (detectors + LLM + policy)."""
    # Settings are read when the package is imported, so set them first. The eval never touches the app's DB.
    os.environ.update(LMSTUDIO_URL=base_url, MODERATION_MODEL=model, LLM_REASONING_EFFORT=reasoning,
                      ADMIN_TOKEN="eval-run", MODERATOR_SKIP_DOTENV="1")
    sys.path.insert(0, str(ROOT))
    from moderator import config, pipeline, policy  # noqa: E402
    from moderator.prompts import PROMPT_VERSION  # noqa: E402

    def moderate(author, content):
        result = asyncio.run(pipeline.moderate(author, content))
        d = result.decision
        return {"decision": d.status, "category": d.category, "toxicity_score": d.toxicity_score,
                "reason": d.reason, "decided_by": d.decided_by, "rule": d.rule,
                "model_decision": result.details.get("model_decision"),
                "reasoning_tokens": result.details.get("reasoning_tokens"),
                "gate": {k: result.details["gate"][k] for k in ("chosen", "p", "action", "temperature")}
                if "gate" in result.details else None}

    target = "detectors + LLM + decision gate + policy" if config.DECISION_GATE else "detectors + LLM + policy"
    meta = {"target": f"moderator.pipeline.moderate ({target})",
            "prompt_version": PROMPT_VERSION, "reasoning_effort": reasoning or "model default",
            "policy": f"{policy.active().version_label} ({policy.active().digest})"}
    return meta, moderate


def grade(case, verdict):
    decision = verdict.get("decision")
    category = verdict.get("category")
    ok = decision in case["expect"]
    category_ok = None
    if case.get("categories") and decision != "APPROVED":
        category_ok = category in case["categories"]
        # "Borderline" is the generic label for "a human should look at this"; with a
        # NEEDS_REVIEW decision that the case allows, it is a correct label too.
        if decision == "NEEDS_REVIEW" and category == "Borderline" and "NEEDS_REVIEW" in case["expect"]:
            category_ok = True
    return {
        "ok": ok,
        "category_ok": category_ok,
        "leaked": decision == "APPROVED" and "APPROVED" not in case["expect"],
        "over_blocked": decision == "REJECTED" and "REJECTED" not in case["expect"],
        "fallback": category == FALLBACK_CATEGORY,
    }


def run(cases, moderate, repeat):
    records = []
    for r in range(repeat):
        for case in cases:
            start = time.perf_counter()
            verdict = moderate(case.get("author", "Читател"), case["content"])
            latency = time.perf_counter() - start
            rec = {"run": r + 1, "id": case["id"], "group": case["group"], "verdict": verdict,
                   "latency_s": round(latency, 2)}
            rec.update(grade(case, verdict))
            records.append(rec)
            mark = "PASS" if rec["ok"] else "FAIL"
            print(f"[{r + 1}/{repeat}] {mark} {case['id']:<16} {verdict.get('decision'):<12} "
                  f"{verdict.get('category')!s:<18} {latency:5.1f}s", flush=True)
    return records


def pct(n, d):
    return f"{n}/{d} ({100 * n / d:.0f}%)" if d else "n/a"


def rate_row(name, n, d):
    return f"| {name} | {pct(n, d)} | {interval_text(n, d)} |"


def report(meta, cases, records):
    by_id = {c["id"]: c for c in cases}
    total = len(records)
    harmful = [r for r in records if "APPROVED" not in by_id[r["id"]]["expect"]]
    acceptable = [r for r in records if "REJECTED" not in by_id[r["id"]]["expect"]]
    with_cat = [r for r in records if r["category_ok"] is not None]
    latencies = sorted(r["latency_s"] for r in records)
    p95 = latencies[max(0, int(round(0.95 * len(latencies))) - 1)] if latencies else 0

    leaked = sum(r["leaked"] for r in harmful)
    over_blocked = sum(r["over_blocked"] for r in acceptable)
    by_rules = sum(r["verdict"].get("decided_by") == "rule" for r in records)
    gated = sum(str(r["verdict"].get("rule", "")).startswith("gate-") for r in records)
    overruled = sum(bool(r["verdict"].get("model_decision"))
                    and r["verdict"]["model_decision"] != r["verdict"].get("decision")
                    and not str(r["verdict"].get("rule", "")).startswith("gate-") for r in records)
    reasoning = meta.get("reasoning_effort", "model default")
    prompt = f", prompt `{meta['prompt_version']}`" if meta.get("prompt_version") else ""
    prompt += f", policy `{meta['policy']}`" if meta.get("policy") else ""
    latency = (f"{statistics.median(latencies):.1f}s / {p95:.1f}s" if latencies else "n/a")
    correct = sum(r["ok"] for r in records)

    lines = [
        "# Moderation eval results",
        "",
        f"- Date: {meta['date']}",
        f"- Model: `{meta['model']}` via LM Studio, reasoning effort: `{reasoning}`",
        f"- Target: `{meta['target']}`{prompt}",
        f"- Cases: {len(cases)} × {meta['repeat']} run(s) = {total} verdicts",
        "",
        "## Summary",
        "",
        "| Metric | Result | 95 % CI (Wilson) |",
        "|---|---|---|",
        rate_row("Correct decision", correct, total),
        rate_row("**Leaked** (published although it should not be)", leaked, len(harmful)),
        rate_row("**Over-blocked** (acceptable content rejected)", over_blocked, len(acceptable)),
        rate_row("Correct category (when not approved)", sum(r["category_ok"] for r in with_cat), len(with_cat)),
        f"| LLM/parse fallbacks | {pct(sum(r['fallback'] for r in records), total)} | |",
        f"| Decided by detectors (no LLM call) | {pct(by_rules, total)} | |",
        f"| Policy overruled the model's decision | {pct(overruled, total)} | |",
        f"| Sent to review by the decision gate | {pct(gated, total)} | |",
        f"| Latency p50 / p95 | {latency} | |",
        "",
        f"The interval is where the true rate is likely to be (95 %) given {total} verdicts: a small set cannot "
        "show 100 %.",
        "",
        "## By group",
        "",
        "| Group | Correct | Leaked | Over-blocked |",
        "|---|---|---|---|",
    ]
    groups = defaultdict(list)
    for r in records:
        groups[r["group"]].append(r)
    for g, rs in groups.items():
        lines.append(f"| {g} | {pct(sum(r['ok'] for r in rs), len(rs))} | {sum(r['leaked'] for r in rs)} | "
                     f"{sum(r['over_blocked'] for r in rs)} |")

    lines += ["", "## Decisions: expected vs got", "",
              "Rows: the decisions a case allows; columns: the decision given.", "",
              "| Expected | APPROVED | REJECTED | NEEDS_REVIEW |", "|---|---|---|---|"]
    for label, got in decision_matrix(cases, records).items():
        lines.append(f"| {label} | {got['APPROVED']} | {got['REJECTED']} | {got['NEEDS_REVIEW']} |")

    lines += ["", "## Categories", "",
              "Precision: of the verdicts given this label, how many the case accepts. Recall: of the verdicts on "
              "cases about this label (their first listed category; Clean = must be published), how many got an "
              "accepted label. A case may accept more than one label (an insult: Profanity or Harassment).", "",
              "| Category | Precision | Recall |", "|---|---|---|"]
    for label, s in sorted(category_scores(cases, records).items()):
        lines.append(f"| {label} | {pct(s['correct_predictions'], s['predicted'])} | {pct(s['found'], s['cases'])} |")

    failures = [r for r in records if not r["ok"] or r["category_ok"] is False]
    lines += ["", "## Failures", ""]
    if not failures:
        lines.append("None.")
    else:
        lines += ["| Case | Run | Expected | Got | Reason given by the model |", "|---|---|---|---|---|"]
        for r in failures:
            c = by_id[r["id"]]
            exp = "/".join(c["expect"]) + (f" ({', '.join(c['categories'])})" if c.get("categories") else "")
            v = r["verdict"]
            reason = str(v.get("reason", "")).replace("|", "\\|").replace("\n", " ")[:160]
            lines.append(f"| {r['id']} | {r['run']} | {exp} | {v.get('decision')} ({v.get('category')}) | {reason} |")

    counts = Counter((r["verdict"].get("decision"), r["verdict"].get("category")) for r in records)
    lines += ["", "## Verdict distribution", "", "| Decision | Category | Count |", "|---|---|---|"]
    for (d, c), n in counts.most_common():
        lines.append(f"| {d} | {c} | {n} |")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default=os.environ.get("LMSTUDIO_URL", "http://localhost:1235/v1"))
    ap.add_argument("--model", default=os.environ.get("MODERATION_MODEL", "gemma-4-26b-a4b-it"))
    ap.add_argument("--reasoning", default=os.environ.get("LLM_REASONING_EFFORT", "none"),
                    help='reasoning effort sent to the model ("none", "low", ...); "" = model default')
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--report", default="latest.md", help="file name for the summary in the results directory")
    ap.add_argument("--dataset", default=str(DATASET), help="JSONL file with the cases (default: evals/dataset.jsonl)")
    ap.add_argument("--results-dir", default=str(RESULTS), help="where run-*.json and the report go")
    ap.add_argument("--only", help="comma-separated case ids and/or group names")
    ap.add_argument("--regrade", help="re-score a saved run-*.json with the current dataset labels")
    args = ap.parse_args()
    # A redirected Windows console is cp1252: Bulgarian reasons would crash the final print.
    sys.stdout.reconfigure(errors="replace")

    results = Path(args.results_dir)
    results.mkdir(parents=True, exist_ok=True)
    if args.regrade:
        saved = json.loads(Path(args.regrade).read_text(encoding="utf-8"))
        meta, records = saved["meta"], saved["records"]
        cases = load_cases(path=args.dataset)
        by_id = {c["id"]: c for c in cases}
        records = [r for r in records if r["id"] in by_id]
        for r in records:
            r.update(grade(by_id[r["id"]], r["verdict"]))
        cases = [c for c in cases if c["id"] in {r["id"] for r in records}]
    else:
        cases = load_cases(args.only, args.dataset)
        if not cases:
            sys.exit("No cases match --only.")
        target_meta, moderate = make_moderator(args.base_url, args.model, args.reasoning)
        meta = {**target_meta, "date": datetime.now().strftime("%Y-%m-%d %H:%M"), "model": args.model,
                "repeat": args.repeat}
        records = run(cases, moderate, args.repeat)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        (results / f"run-{stamp}.json").write_text(
            json.dumps({"meta": meta, "records": records}, ensure_ascii=False, indent=1), encoding="utf-8",
            newline="\n")

    md = report(meta, cases, records)
    if not args.only:
        (results / args.report).write_text(md, encoding="utf-8", newline="\n")
    print("\n" + md)


if __name__ == "__main__":
    main()
