# Calibration: moderator.outcome

Model `qwen3.8-27b`, prompt `76e9344633ab`, 250 labelled cases, fitted temperature **T = 1.0** (2026-12-28).

| | accuracy | ECE | Brier |
|---|---|---|---|
| raw (T = 1) | 0.868 | 0.138 | 0.214 |
| calibrated, 5-fold cross-validated | 0.868 | 0.138 | 0.214 |

Risk-coverage (calibrated): the share of cases at or above each threshold and their accuracy.

| threshold | coverage | accuracy | n |
|---|---|---|---|
| 0.5 | 0.88 | 0.904 | 219 |
| 0.6 | 0.66 | 0.951 | 164 |
| 0.7 | 0.52 | 0.977 | 131 |
| 0.8 | 0.42 | 1.000 | 106 |
| 0.85 | 0.37 | 1.000 | 92 |
| 0.9 | 0.29 | 1.000 | 72 |
| 0.95 | 0.20 | 1.000 | 50 |
| 0.99 | 0.07 | 1.000 | 17 |

Cases labelled *unclear* (graded by action, not label): 1.

![Reliability diagram](moderator.outcome.svg)
