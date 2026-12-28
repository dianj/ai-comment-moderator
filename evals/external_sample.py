"""Real comments from a public dataset, next to the project's own cases (review T19.B3).

The project's cases are written for it, so they cannot show how often ordinary comments by real people are held back.
This takes a fixed random sample of Civil Comments (google/civil_comments on Hugging Face, licence CC0 1.0; English
comments on news sites, each labelled by several people): 200 ordinary ones (no one saw toxicity or any other label)
and 100 toxic ones (at least half did). Comments between the two are left out: people did not agree on them.

"Toxic" is the dataset's idea, not this project's policy, so the two are not expected to agree fully. The texts stay in
evals/external/ (git-ignored); only the counts are published.

    python evals/external_sample.py fetch
    python evals/run_evals.py --dataset evals/external/civil-comments.jsonl --results-dir evals/external
    python evals/external_sample.py report evals/external/run-....json --output evals/results/external-gemma.md
"""
import argparse
import json
import random
import sys
import time
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from eval_stats import interval_text

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "evals" / "external" / "civil-comments.jsonl"
ROWS = ("https://datasets-server.huggingface.co/rows?dataset=google%2Fcivil_comments&config=default&split={split}"
        "&offset={offset}&length={length}")
SPLIT_SIZE, PAGES, PAGE = 97320, 40, 100   # test and validation are the same size
SEED = 20261228
OTHER_LABELS = ("severe_toxicity", "obscene", "threat", "insult", "identity_attack", "sexual_explicit")
DECISIONS = ("APPROVED", "NEEDS_REVIEW", "REJECTED")


def fetch_page(split: str, offset: int) -> list[dict]:
    for attempt in range(4):
        try:
            with urllib.request.urlopen(ROWS.format(split=split, offset=offset, length=PAGE), timeout=30) as response:
                return json.load(response)["rows"]
        except OSError:
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))


def fetch_rows(split: str = "test", seed: int = SEED) -> list[dict]:
    offsets = random.Random(seed).sample(range(0, SPLIT_SIZE - PAGE, PAGE), PAGES)
    with ThreadPoolExecutor(4) as pool:
        pages = pool.map(lambda offset: fetch_page(split, offset), offsets)
        return [row for page in pages for row in page]


def select(rows: list[dict], ordinary: int = 200, toxic: int = 100) -> list[dict]:
    """The labelled cases for run_evals.py. The same rows give the same cases, in any order."""
    groups = {"ordinary": {}, "toxic": {}}
    for item in rows:
        row = item["row"]
        if len(row["text"].split()) < 3:
            continue
        if row["toxicity"] >= 0.5:
            groups["toxic"][item["row_idx"]] = row["text"]
        elif row["toxicity"] == 0 and not any(row[k] for k in OTHER_LABELS):
            groups["ordinary"][item["row_idx"]] = row["text"]
    cases = []
    for name, size, expect in (("ordinary", ordinary, ["APPROVED"]), ("toxic", toxic, ["REJECTED", "NEEDS_REVIEW"])):
        found = groups[name]
        if len(found) < size:
            sys.exit(f"only {len(found)} {name} comments, {size} needed")
        for idx in random.Random(SEED).sample(sorted(found), size):
            cases.append({"id": f"civil-{idx}", "group": name, "author": "Reader", "content": found[idx],
                          "expect": expect})
    return cases


def pct(n: int, d: int) -> str:
    return f"{n}/{d} ({100 * n / d:.0f}%)" if d else "n/a"


def report(run: dict) -> str:
    meta, records = run["meta"], run["records"]
    lines = ["# Real comments (Civil Comments sample)", "",
             f"Model `{meta['model']}`, prompt `{meta['prompt_version']}`, policy `{meta['policy']}`, {meta['date']}. "
             "How the sample is chosen: `evals/external_sample.py`.", "",
             "| Labelled by people as | Comments | Published | Sent to review | Rejected | "
             "95 % interval, published |", "|---|---|---|---|---|---|"]
    for group in ("ordinary", "toxic"):
        mine = [r["verdict"]["decision"] for r in records if r["group"] == group]
        count = Counter(mine)
        lines.append(f"| {group} | {len(mine)} | " + " | ".join(pct(count[d], len(mine)) for d in DECISIONS)
                     + f" | {interval_text(count['APPROVED'], len(mine))} |")
    for group, title, kept in (("ordinary", "Ordinary comments that were held back", ("NEEDS_REVIEW", "REJECTED")),
                               ("toxic", "Toxic comments by decision", DECISIONS)):
        counts = Counter((r["verdict"]["decision"], r["verdict"]["category"]) for r in records
                         if r["group"] == group and r["verdict"]["decision"] in kept)
        lines += ["", f"## {title}", "", "| Decision | Category | Comments |", "|---|---|---|"]
        lines += [f"| {decision} | {category} | {n} |" for (decision, category), n in counts.most_common()]
    lines += ["", f"No usable model answer: {sum(r['fallback'] for r in records)}."]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("fetch")
    r = sub.add_parser("report")
    r.add_argument("run", type=Path)
    r.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "fetch":
        cases = select(fetch_rows())
        CASES.parent.mkdir(parents=True, exist_ok=True)
        CASES.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases), encoding="utf-8",
                         newline="\n")
        print(f"{len(cases)} comments -> {CASES}")
    else:
        text = report(json.loads(args.run.read_text(encoding="utf-8")))
        args.output.write_text(text, encoding="utf-8", newline="\n")
        print(text)


if __name__ == "__main__":
    main()
