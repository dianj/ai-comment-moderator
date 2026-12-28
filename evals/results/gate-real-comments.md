# The decision gate on real comments

101 cases written for the project and 150 real comments (`evals/decisions/real_comments.py`), the gate's answers alone. "Wrong" is a comment the labels would not publish. The two sample columns show the whole pipeline on the 300 comments of `evals/external_sample.py`, which were not used to fit anything; "toxic" is the dataset's label, not this project's policy.

## gemma-4-26b-a4b-it

| Cases | n | Accuracy | ECE | Brier |
|---|---|---|---|---|
| written for the project | 101 | 1.000 | 0.006 | 0.000 |
| real comments | 149 | 0.879 | 0.101 | 0.210 |
| both | 250 | 0.928 | 0.058 | 0.126 |
| both, calibrated (T = 3.44), 5-fold cross-validated | 250 | 0.928 | 0.029 | 0.096 |

| Setting | Labelled cases the gate would publish | of them wrong | Sample: ordinary published | Sample: toxic published |
|---|---|---|---|---|
| until 2026-12-28: T = 1, publish at 0.95 | 133 | 5 | 156/200 | 45/100 |
| **T = 3.44, publish at 0.95 (in use)** | 104 | 0 | 134/200 | 28/100 |
| T = 3.44, publish at 0.85 | 117 | 1 | 147/200 | 36/100 |
| T = 1, publish at 0.9 | 137 | 5 | 158/200 | 46/100 |
| T = 1, publish at 0.8 | 139 | 6 | 159/200 | 50/100 |
| T = 1, publish at 0.7 | 139 | 6 | 160/200 | 50/100 |
| T = 1, publish at 0.6 | 141 | 7 | 160/200 | 50/100 |

## qwen3.8-27b

| Cases | n | Accuracy | ECE | Brier |
|---|---|---|---|---|
| written for the project | 101 | 0.960 | 0.120 | 0.071 |
| real comments | 149 | 0.805 | 0.158 | 0.311 |
| both | 250 | 0.868 | 0.138 | 0.214 |
| both, calibrated (T = 1.00), 5-fold cross-validated | 250 | 0.868 | 0.138 | 0.214 |

| Setting | Labelled cases the gate would publish | of them wrong | Sample: ordinary published | Sample: toxic published |
|---|---|---|---|---|
| until 2026-12-28: T = 1, publish at 0.95 | 29 | 0 | 17/200 | 0/100 |
| T = 1, publish at 0.9 | 39 | 0 | 35/200 | 0/100 |
| T = 1, publish at 0.8 | 57 | 0 | 61/200 | 3/100 |
| **T = 1, publish at 0.7 (in use)** | 66 | 0 | 78/200 | 5/100 |
| T = 1, publish at 0.6 | 74 | 0 | 91/200 | 11/100 |
