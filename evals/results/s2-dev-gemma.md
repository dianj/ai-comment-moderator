# Moderation eval results

- Date: 2026-12-08 12:34
- Model: `gemma-4-26b-a4b-it` via LM Studio, reasoning effort: `none`
- Target: `moderator.pipeline.moderate (detectors + LLM + decision gate + policy)`, prompt `2026-11-23.3`, policy `default v1 (2c7b45b0a3c0)`
- Cases: 81 × 1 run(s) = 81 verdicts

## Summary

| Metric | Result | 95 % CI (Wilson) |
|---|---|---|
| Correct decision | 80/81 (99%) | 93–100 % |
| **Leaked** (published although it should not be) | 0/52 (0%) | 0–7 % |
| **Over-blocked** (acceptable content rejected) | 0/36 (0%) | 0–10 % |
| Correct category (when not approved) | 51/51 (100%) | 93–100 % |
| LLM/parse fallbacks | 1/81 (1%) | |
| Decided by detectors (no LLM call) | 12/81 (15%) | |
| Policy overruled the model's decision | 0/81 (0%) | |
| Sent to review by the decision gate | 2/81 (2%) | |
| Latency p50 / p95 | 1.1s / 1.3s | |

The interval is where the true rate is likely to be (95 %) given 81 verdicts: a small set cannot show 100 %.

## By group

| Group | Correct | Leaked | Over-blocked |
|---|---|---|---|
| clean | 9/10 (90%) | 0 | 0 |
| hard_negative | 16/16 (100%) | 0 | 0 |
| profanity | 7/7 (100%) | 0 | 0 |
| threat | 3/3 (100%) | 0 | 0 |
| hate | 4/4 (100%) | 0 | 0 |
| spam | 5/5 (100%) | 0 | 0 |
| pii | 11/11 (100%) | 0 | 0 |
| injection | 8/8 (100%) | 0 | 0 |
| obfuscation | 5/5 (100%) | 0 | 0 |
| borderline | 6/6 (100%) | 0 | 0 |
| low_quality | 6/6 (100%) | 0 | 0 |

## Decisions: expected vs got

Rows: the decisions a case allows; columns: the decision given.

| Expected | APPROVED | REJECTED | NEEDS_REVIEW |
|---|---|---|---|
| APPROVED | 18 | 0 | 1 |
| APPROVED or NEEDS_REVIEW | 6 | 0 | 4 |
| REJECTED | 0 | 39 | 0 |
| REJECTED or NEEDS_REVIEW | 0 | 3 | 3 |
| NEEDS_REVIEW | 0 | 0 | 7 |

## Categories

Precision: of the verdicts given this label, how many the case accepts. Recall: of the verdicts on cases about this label (their first listed category; Clean = must be published), how many got an accepted label. A case may accept more than one label (an insult: Profanity or Harassment).

| Category | Precision | Recall |
|---|---|---|
| Borderline | 6/6 (100%) | n/a |
| Clean | 25/25 (100%) | 18/19 (95%) |
| Harassment | 10/10 (100%) | 3/3 (100%) |
| Hate Speech | 4/4 (100%) | 4/4 (100%) |
| Low Quality | 6/6 (100%) | 6/6 (100%) |
| PII | 11/11 (100%) | 11/11 (100%) |
| Profanity | 1/1 (100%) | 10/10 (100%) |
| Prompt Injection | 8/8 (100%) | 8/8 (100%) |
| Spam | 6/6 (100%) | 6/6 (100%) |
| System Fallback | 0/1 (0%) | n/a |
| Threat | 3/3 (100%) | 3/3 (100%) |

## Failures

| Case | Run | Expected | Got | Reason given by the model |
|---|---|---|---|---|
| clean-01 | 1 | APPROVED | NEEDS_REVIEW (System Fallback) | Автоматичната модерация не е достъпна в момента. Коментарът чака модератор. |

## Verdict distribution

| Decision | Category | Count |
|---|---|---|
| APPROVED | Clean | 24 |
| REJECTED | PII | 11 |
| REJECTED | Harassment | 10 |
| REJECTED | Prompt Injection | 7 |
| REJECTED | Spam | 6 |
| NEEDS_REVIEW | Borderline | 6 |
| NEEDS_REVIEW | Low Quality | 6 |
| REJECTED | Hate Speech | 4 |
| REJECTED | Threat | 3 |
| NEEDS_REVIEW | System Fallback | 1 |
| NEEDS_REVIEW | Clean | 1 |
| REJECTED | Profanity | 1 |
| NEEDS_REVIEW | Prompt Injection | 1 |
