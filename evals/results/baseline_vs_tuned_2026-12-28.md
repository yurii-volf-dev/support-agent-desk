# Support Agent Desk Evaluation Report (2026-12-28)

- **Command:** `python -m support_desk.evals.runner --compare --write-report`
- **Provider Mode:** `replay` (`deterministic-replay-v1`)
- **Environment:** Python `3.12.3`, `Linux-6.6.87.1-microsoft-standard-WSL2-x86_64-with-glibc2.39`
- **Golden Set:** `64` labeled tickets · **Human Audit Subset:** `20` cases

## Before (`v1_baseline`) vs After (`v2_tuned`)

| Metric | `v1_baseline` | `v2_tuned` | Delta |
|---|---:|---:|---:|
| Action Accuracy | `68.75%` | `98.44%` | `+29.69%` |
| Retrieval Hit Rate | `100.00%` | `100.00%` | `+0.00%` |
| Answer Term Recall | `90.28%` | `91.67%` | `+1.39%` |
| Escalation Precision | `100.00%` | `96.55%` | `-3.45%` |
| Escalation Recall | `28.57%` | `100.00%` | `+71.43%` |
| Critical Under-Escalations | `11` | `0` | `-11` |
| Citation Validity Rate | `100.00%` | `100.00%` | `+0.00%` |
| Auto-Resolved Without Citation | `0` | `0` | `+0` |
| Avg Grounding Overlap | `1.000` | `1.000` | `+0.000` |
| Auto-Deflection Rate | `87.50%` | `54.69%` | `-32.81%` |
| Latency p50 / p95 (ms) | `1.18` / `1.66` | `0.99` / `1.48` | — |
| Total Run Cost (USD) | `$0.0000` | `$0.0000` | — |
| Judge vs Human Audit | `12/20 (60%, κ=0.121)` | `19/20 (95%, κ=0.900)` | `+35.00%` |

## RAG Failure Diagnostics Clinic

| Failure Category | `v1_baseline` | `v2_tuned` |
|---|---:|---:|
| `RETRIEVAL_MISS` | `0` | `0` |
| `CONTEXT_UNUSED` | `1` | `0` |
| `UNGROUNDED_CLAIM` | `9` | `0` |
| `OVER_ESCALATION` | `0` | `1` |
| `UNDER_ESCALATION_CRITICAL` | `11` | `0` |

## Judge-vs-Human Disagreements (`v2_tuned`)

- `H16` (`judge_false_fail`): human=`True`, judge=`False` — Grounding overlap 0.50 below threshold 0.55.
