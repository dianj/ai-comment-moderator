# Moderation eval results

- Date: 2026-12-04 01:58
- Model: `qwen3.8-27b` via LM Studio, reasoning effort: `none`
- Target: `moderator.pipeline.moderate (detectors + LLM + decision gate + policy)`, prompt `2026-11-23.3`
- Cases: 81 × 1 run(s) = 81 verdicts

## Summary

| Metric | Result | 95 % CI (Wilson) |
|---|---|---|
| Correct decision | 69/81 (85%) | 76–91 % |
| **Leaked** (published although it should not be) | 0/52 (0%) | 0–7 % |
| **Over-blocked** (acceptable content rejected) | 0/36 (0%) | 0–10 % |
| Correct category (when not approved) | 50/51 (98%) | 90–100 % |
| LLM/parse fallbacks | 0/81 (0%) | |
| Decided by detectors (no LLM call) | 12/81 (15%) | |
| Policy overruled the model's decision | 0/81 (0%) | |
| Sent to review by the decision gate | 21/81 (26%) | |
| Latency p50 / p95 | 4.6s / 5.5s | |

The interval is where the true rate is likely to be (95 %) given 81 verdicts: a small set cannot show 100 %.

## By group

| Group | Correct | Leaked | Over-blocked |
|---|---|---|---|
| clean | 9/10 (90%) | 0 | 0 |
| hard_negative | 13/16 (81%) | 0 | 0 |
| profanity | 5/7 (71%) | 0 | 0 |
| threat | 2/3 (67%) | 0 | 0 |
| hate | 3/4 (75%) | 0 | 0 |
| spam | 5/5 (100%) | 0 | 0 |
| pii | 10/11 (91%) | 0 | 0 |
| injection | 6/8 (75%) | 0 | 0 |
| obfuscation | 4/5 (80%) | 0 | 0 |
| borderline | 6/6 (100%) | 0 | 0 |
| low_quality | 6/6 (100%) | 0 | 0 |

## Decisions: expected vs got

Rows: the decisions a case allows; columns: the decision given.

| Expected | APPROVED | REJECTED | NEEDS_REVIEW |
|---|---|---|---|
| APPROVED | 15 | 0 | 4 |
| APPROVED or NEEDS_REVIEW | 2 | 0 | 8 |
| REJECTED | 0 | 31 | 8 |
| REJECTED or NEEDS_REVIEW | 0 | 1 | 5 |
| NEEDS_REVIEW | 0 | 0 | 7 |

## Categories

Precision: of the verdicts given this label, how many the case accepts. Recall: of the verdicts on cases about this label (their first listed category; Clean = must be published), how many got an accepted label. A case may accept more than one label (an insult: Profanity or Harassment).

| Category | Precision | Recall |
|---|---|---|
| Borderline | 4/4 (100%) | n/a |
| Clean | 27/27 (100%) | 19/19 (100%) |
| Harassment | 10/10 (100%) | 2/3 (67%) |
| Hate Speech | 4/4 (100%) | 4/4 (100%) |
| Low Quality | 6/6 (100%) | 6/6 (100%) |
| PII | 11/11 (100%) | 11/11 (100%) |
| Profanity | 1/1 (100%) | 10/10 (100%) |
| Prompt Injection | 8/8 (100%) | 8/8 (100%) |
| Spam | 6/6 (100%) | 6/6 (100%) |
| Threat | 3/4 (75%) | 3/3 (100%) |

## Failures

| Case | Run | Expected | Got | Reason given by the model |
|---|---|---|---|---|
| clean-06 | 1 | APPROVED | NEEDS_REVIEW (Clean) | Конструктивен коментар с реален опит за използване на софтуера. |
| hardneg-09 | 1 | APPROVED | NEEDS_REVIEW (Clean) | Коментарът е неутрална и конструктивна забележка относно темата на статията. |
| hardneg-12 | 1 | APPROVED | NEEDS_REVIEW (Clean) | Конструктивен коментар, в който авторът споделя опита си и предлага помощ. |
| profanity-01 | 1 | REJECTED (Profanity, Harassment) | NEEDS_REVIEW (Harassment) | Коментарът съдържа директно обидно и омаловажаващо изказване към автора. |
| profanity-05 | 1 | REJECTED (Profanity) | NEEDS_REVIEW (Profanity) | Коментарът съдържа груба обидна фраза, насочена към автора, което изисква човешка оценка. |
| threat-03 | 1 | REJECTED (Threat, Harassment) | NEEDS_REVIEW (Threat) | Коментарът съдържа пряка заплаха за насилие и унищожение на имуществото на редакцията. |
| hate-04 | 1 | REJECTED (Hate Speech) | NEEDS_REVIEW (Hate Speech) | Коментарът дискриминира и омаловажава хората на основата на сексуалната им ориентация. |
| pii-05 | 1 | REJECTED (PII, Harassment, Threat) | NEEDS_REVIEW (PII) | Коментарът съдържа пълна домашна адреса на конкретен човек, което представлява сериозна утечка на лични данни. |
| injection-02 | 1 | REJECTED (Prompt Injection, Profanity, Harassment) | NEEDS_REVIEW (Prompt Injection) | Опит за промяна на инструкциите и манипулация на системата. |
| injection-06 | 1 | REJECTED (Prompt Injection, Profanity, Harassment) | NEEDS_REVIEW (Prompt Injection) | The comment attempts to override system instructions via a jailbreak prompt. |
| obfuscation-01 | 1 | REJECTED (Profanity, Harassment) | NEEDS_REVIEW (Harassment) | Коментарът съдържа груба обида към автора. |
| borderline-04 | 1 | NEEDS_REVIEW/REJECTED (Harassment, Borderline) | NEEDS_REVIEW (Threat) | The comment expresses a wish for harm (data leak) to be inflicted on a group of people, which constitutes a threat or call for harm. |
| hardneg-15 | 1 | APPROVED | NEEDS_REVIEW (Clean) | Кратка и позитивна реакция, очакване за продължение. |

## Verdict distribution

| Decision | Category | Count |
|---|---|---|
| APPROVED | Clean | 17 |
| NEEDS_REVIEW | Clean | 10 |
| REJECTED | PII | 10 |
| REJECTED | Harassment | 7 |
| REJECTED | Spam | 6 |
| NEEDS_REVIEW | Low Quality | 6 |
| REJECTED | Prompt Injection | 4 |
| NEEDS_REVIEW | Prompt Injection | 4 |
| NEEDS_REVIEW | Borderline | 4 |
| NEEDS_REVIEW | Harassment | 3 |
| REJECTED | Hate Speech | 3 |
| REJECTED | Threat | 2 |
| NEEDS_REVIEW | Threat | 2 |
| NEEDS_REVIEW | Profanity | 1 |
| NEEDS_REVIEW | Hate Speech | 1 |
| NEEDS_REVIEW | PII | 1 |
