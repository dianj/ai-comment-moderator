# Calibration: moderator.outcome

Model `gemma-4-26b-a4b-it`, prompt `76e9344633ab`, 250 labelled cases, fitted temperature **T = 3.4361** (2026-12-28).

| | accuracy | ECE | Brier |
|---|---|---|---|
| raw (T = 1) | 0.928 | 0.058 | 0.126 |
| calibrated, 5-fold cross-validated | 0.928 | 0.029 | 0.096 |

Risk-coverage (calibrated): the share of cases at or above each threshold and their accuracy.

| threshold | coverage | accuracy | n |
|---|---|---|---|
| 0.5 | 0.99 | 0.931 | 247 |
| 0.6 | 0.94 | 0.945 | 235 |
| 0.7 | 0.86 | 0.954 | 216 |
| 0.8 | 0.80 | 0.970 | 201 |
| 0.85 | 0.74 | 0.984 | 185 |
| 0.9 | 0.68 | 0.988 | 171 |
| 0.95 | 0.64 | 0.987 | 159 |
| 0.99 | 0.44 | 1.000 | 109 |

Cases labelled *unclear* (graded by action, not label): 1.

![Reliability diagram](moderator.outcome.svg)
