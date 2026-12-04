# Calibration: moderator.outcome

Model `qwen3.8-27b`, prompt `76e9344633ab`, 101 labelled cases, fitted temperature **T = 1.0** (2026-12-03).

| | accuracy | ECE | Brier |
|---|---|---|---|
| raw (T = 1) | 0.960 | 0.120 | 0.071 |
| calibrated, 5-fold cross-validated | 0.960 | 0.120 | 0.071 |

Risk-coverage (calibrated): the share of cases at or above each threshold and their accuracy.

| threshold | coverage | accuracy | n |
|---|---|---|---|
| 0.5 | 0.98 | 0.970 | 99 |
| 0.6 | 0.87 | 0.989 | 88 |
| 0.7 | 0.77 | 0.987 | 78 |
| 0.8 | 0.70 | 1.000 | 71 |
| 0.85 | 0.65 | 1.000 | 66 |
| 0.9 | 0.54 | 1.000 | 55 |
| 0.95 | 0.41 | 1.000 | 41 |
| 0.99 | 0.17 | 1.000 | 17 |

![Reliability diagram](moderator.outcome.svg)
