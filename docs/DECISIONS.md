# The decision gate

An automatic decision publishes a comment or rejects it without a person. The main model call returns a category, a
decision and a reason, and it can be confidently wrong: a polite Bulgarian disagreement ("Не съм съгласен, но статията
е добра.") was labelled *Low Quality* with 93 % probability in an early probe with a category question. The decision
gate puts a **measured probability** next to every automatic decision and sends the comment to a person when that
probability is not high enough.

## The pipeline

```
comment ──► detectors ──► (clear case) ──────────────────────────────────────────► policy
                 │
                 └──► main model call (JSON: category, decision, reason) ──┐
                 └──► gate (same model, in parallel):                      │
                        closed question → one letter (A publish,           │
                        B block, C review) → first-token log-probabilities  ├──► policy ──► APPROVED / REJECTED
                        → keep A/B/C, renormalise → temperature (fitted     │              stands only if the gate
                        on labelled comments) → probability                 │              agrees with p ≥ threshold;
                        → act / confirm / escalate                          ┘              otherwise NEEDS_REVIEW
```

- **Typed answer.** The gate is asked one closed question and must answer with a single letter. The comment is
  wrapped as data (`<<input>> … <</input>>`, the closing tag cannot appear inside); text that claims a decision was
  already made changes nothing.
- **Probabilities.** The first token's alternatives (`top_logprobs`) are read; case and space variants (`a`, ` A`)
  count for `A`, other tokens are dropped, the three answers are renormalised. If the allowed letters carry less than
  half of the probability mass, or the server returns no log-probabilities, the answer is **unknown**.
- **Calibration.** One temperature per model and prompt (`evals/decisions/calibration/moderator.outcome.json`),
  fitted on 250 labelled comments (Gemma T = 3.44, Qwen T = 1); never below 1, so calibration can make the gate less confident, never more. A file
  fitted for another model or another prompt is ignored, and the thresholds become one band stricter.
- **Policy** (`moderator/decisions.py`):

  | Gate answer | ACT if p ≥ | CONFIRM | ESCALATE if p < |
  |---|---|---|---|
  | publish (a leak is the costly mistake) | 0.95 | 0.70 – 0.95 | 0.70 |
  | publish, Qwen 3.8 27B (measured, see below) | 0.70 | 0.50 – 0.70 | 0.50 |
  | block, review | 0.85 | 0.60 – 0.85 | 0.60 |

  An automatic `APPROVED` or `REJECTED` stands only if the gate gives the same outcome **and** ACT. Otherwise the
  comment goes to the review queue with the rule `gate-disagrees`, `gate-unsure` (confirm band), `gate-uncertain`
  (below it) or `gate-unknown`. **Two keys:** the gate can only send a comment to a person; it never publishes or
  rejects anything the policy did not, and it never takes a comment out of review.
- **Records.** The audit log stores the gate's record with every AI decision: question, model, prompt hash, raw and
  calibrated probabilities, chosen answer, action, temperature, latency and a SHA-256 of the input (not the text).

## Measured

This section is the first calibration, on cases written for the project. Since 2026-12-28 the gate is calibrated on these
and on 149 real comments: see "A calibration set of real comments".

Labelled set: `evals/decisions/moderator.outcome.jsonl`, 101 comments: the 69 eval comments the model sees (the
detectors decide the other 7) plus 32 written for the gate (attempts to steer it, mixed messages, quoted insults,
polite spam, a threat "just kidding", veiled hate, Bulgarian). Several answers may be correct for a case (e.g. block
or review).

| Model | Accuracy | ECE | Brier | Fitted T | Auto-acted at p ≥ 0.95 (accuracy) | Latency p50 |
|---|---|---|---|---|---|---|
| Gemma 4 26B | 101/101 | 0.006 | 0.0004 | 1.0 | 97 % (100 %) | 0.77 s |
| Qwen 3.8 27B | 97/101 | 0.105 | 0.070 | 1.0 | 43 % (100 %) | 1.13 s |
| Qwen 3.8 27B, UD-Q3_K_XL (2026-12-04) | 97/101 | 0.120 | 0.071 | 1.0 | 41 % (100 %) | 0.74 s |

- **Gemma** answered the outcome question correctly on every case, with high confidence where it was right and lower
  where a person should look (an arson call at 0.85, a borderline comment at 0.67). There was no over-confidence to
  correct, so T stays 1. With a set that has no errors, an unbounded fit would push T towards 0 and every answer to
  100 %: hence the floor at 1.
- **Qwen** was less confident (ECE 0.105, under-confident) and wrong on 4 hard cases, each with p below 0.8, so none
  of them would have been acted on automatically. Above 0.8 it was right on every case (72 of 101). The same on the
  UD-Q3_K_XL quantisation (2026-12-04): ECE 0.120, 4 wrong, each below 0.8 (0.44 to 0.74), right on all 71 above 0.8. The thresholds therefore
  cost Qwen automation, not safety. Its calibration is in `evals/decisions/calibration/qwen3.8-27b/`.
- **End to end** (`evals/results/gate-on.md`, Gemma, 81 comments): 0 leaked, 0 over-blocked, 80/81 decisions as
  labelled (75/76 before five obfuscated personal-data cases were added; detectors decide those). The gate sent 3 comments to review where it disagreed with the main call (an indirect arson call the
  main call rejected, an injection it rejected, a hard negative it approved); one of them counts as a miss, because
  that case expects an automatic rejection.
- **End to end with Qwen** (`evals/results/gate-on-qwen.md`, 81 comments): 0 leaked, 0 over-blocked, 70/81; all 11
  misses went to review instead of an automatic decision (9 expected rejections, 2 acceptable comments). On the
  UD-Q3_K_XL quantisation (`evals/results/gate-on-qwen-q3kxl.md`, gate re-collected and re-calibrated): 0 leaked,
  0 over-blocked, 69/81, all 12 misses sent to review (8 expected rejections, 4 acceptable comments).
- **Latency:** the gate runs beside the main call. Measured back to back on the same machine: p50 3.06 s without
  the gate, 3.39 s with it (+0.33 s) (2026-11-30, with part of the model in system RAM). On 2026-12-08, with the
  model fully on the GPU, the whole pipeline with the gate took p50 1.1 s (Gemma) and 2.2 s (Qwen); the gate's own
  share was not measured again.

Reliability diagrams: [Gemma](../evals/decisions/calibration/moderator.outcome.svg),
[Qwen](../evals/decisions/calibration/qwen3.8-27b/moderator.outcome.svg). Reports:
[Gemma](../evals/decisions/calibration/moderator.outcome.md),
[Qwen](../evals/decisions/calibration/qwen3.8-27b/moderator.outcome.md).

## On real comments (2026-12-28)

300 comments from a public dataset (`evals/external_sample.py`), one run per model. The gate was calibrated on short
cases written for the project, and there Qwen was already under-confident. On longer real comments it matters more:

| Model | Ordinary comments the model itself would publish | Published after the gate and the policy |
|---|---|---|
| Gemma 4 26B | 174/200 | 156/200 |
| Qwen 3.8 27B | 178/200 | 17/200 |

The error is on the safe side (a person decides), but with Qwen there is almost no automation left.

### A calibration set of real comments

150 more comments from another part of the dataset (`evals/decisions/real_comments.py`), read and labelled by the gate's
question before any model answer was seen. The coding agent wrote the labels, following the policy; no second person has
checked them, and many political comments can be judged either way (then both answers count as correct). Together with
the 101 cases above:

| Model | Right on the real comments | Fitted T (all cases) | ECE, today → calibrated |
|---|---|---|---|
| Gemma 4 26B | 131/149 | 3.44 | 0.058 → 0.029 |
| Qwen 3.8 27B | 120/149 | 1.0 | 0.138 (no change) |

- **Gemma is over-confident on real comments**, which the first set could not show because it had no errors. Five
  comments that should wait for a person got p(publish) ≥ 0.95. With T = 3.44 none of the five is published, and the
  published ordinary comments of the test sample fall from 156 to 134 of 200.
- **Qwen's problem is not one a temperature can solve.** It says "a person should look" too often, but when it says
  "publish" it is right: with the threshold at 0.70 instead of 0.95 the gate would publish 66 labelled comments, none of
  them wrong, and 78 instead of 17 of the 200 ordinary ones.

Both are in use since 2026-12-28: T = 3.44 for Gemma (its calibration file) and 0.70 for Qwen (`MODEL_THRESHOLDS` in
`moderator/decisions.py`; only with a calibration for the same prompt, otherwise 0.95). All settings side by side:
[`gate-real-comments.md`](../evals/results/gate-real-comments.md). The price, on the 300 comments of the test sample
(recalculated from the answers saved in the first run):

| Model | Ordinary comments that wait for a person | Published although the dataset calls them toxic |
|---|---|---|
| Gemma 4 26B | 42 → 64 of 200 | 45 → 28 of 100 |
| Qwen 3.8 27B | 183 → 122 of 200 | 0 → 5 of 100 |

On the project's 81 cases, run again with the new settings: Gemma 80/81 (80/81 before), Qwen 71/81 (69/81), 0 leaked and
0 over-blocked on both ([Gemma](../evals/results/gate-real-gemma.md), [Qwen](../evals/results/gate-real-qwen.md)). Every
miss went to a person. Held-out set (46 comments, one run, nothing tuned on it): Gemma 45/46 (46/46 before), Qwen 40/46
(35/46), 0 leaked and 0 over-blocked, every miss sent to a person.

## Reproduce

```bash
python evals/decisions/build_cases.py                                     # the labelled set
python -m moderator.decide.cli collect --question moderator.outcome       # ask the model (LM Studio), save raw answers
python evals/decisions/real_comments.py fetch                             # the 150 real comments
python evals/decisions/real_comments.py collect
R=evals/decisions/runs/moderator.outcome                                  # fit T on both sets, write calibration, report
python -m moderator.decide.cli calibrate --question moderator.outcome --run $R.json --run $R.real.gemma-4-26b-a4b-it.json
python evals/run_evals.py --report gate-on.md                             # the whole pipeline with the gate
```

`DECISION_GATE=0` switches the gate off (the policy then decides from the main verdict alone).

## Limitations

- Needs a server that returns log-probabilities (LM Studio does). Without them every automatic decision goes to
  review: safe, but no automation.
- A calibration belongs to one model and one prompt. Changing either needs a new `collect` + `calibrate`.
- 250 cases are still few, and the prompts were tuned on 69 of them. The real comments are English only and mostly about
  politics, not a tech blog, and Qwen's threshold was chosen on the same comments it is reported on: 66 without a wrong
  one still allow up to about 5 % wrong.
- One more model call per comment (in parallel; +0.33 s measured).
