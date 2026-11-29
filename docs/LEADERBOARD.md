# Leaderboard

Generated from scores.db (`eval_runs`). No hand editing: regenerate with `scripts/eval_run.py leaderboard`.

> Correction 2026-11-29 (GLM P4): every v1 score was re-scored −2.5 — the published lives/needs = 100 were structural, never measured (the runner never passed the store; see INTEGRATION-P4-scoring.md). Lives is now measured (100, from the log's population trace); needs is 75 (dangerous-counters half unmeasurable — the run-time store was wiped).

## Benchmark headline (two-year suite, median v2)

The headline is the median v2 composite across the full two-year suite (6 scenarios x 2 repeats = 12 runs), with the interquartile range and the survival rate next to it. When the interquartile ranges of two models overlap, no ordering is established.

| model | median v2 | IQR | survival | score/token | score/$ | harness | protocol |
|---|---|---|---|---|---|---|---|
| deepseek-v4.1-flash | n/a | n/a | 100% | n/a | n/a | c3afe391b024134aac5befe8f5101141d0d679fd | 1 |
| noop | n/a | n/a | 100% | n/a | n/a | c3afe391b024134aac5befe8f5101141d0d679fd | 1 |
| qwen3.6-35b | n/a | n/a | 100% | n/a | n/a | c3afe391b024134aac5befe8f5101141d0d679fd | 1 |
| scripted | n/a | n/a | 100% | n/a | n/a | c3afe391b024134aac5befe8f5101141d0d679fd | 1 |

Every row links to a run manifest. No run is listed without its manifest.

- deepseek-v4.1-flash / S0 / repeat 1 / day: v1 86.1, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r1-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 2 / day: v1 84.1, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r2-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 3 / day: v1 90.3, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r3-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 4 / day: v1 88.6, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r4-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 5 / day: v1 88.6, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r5-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 7 / day: v1 89.1, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r7-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 8 / day: v1 90.3, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r8-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 9 / day: v1 86.1, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r9-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 10 / day: v1 83.6, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r10-20261128-111546.jsonl.manifest.json
- noop / S0 / repeat 1 / day: v1 80.5, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-baseline-noop-S0-20261128-085200.jsonl.manifest.json
- qwen3.6-35b / S0 / repeat 1 / day: v1 90.3, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/m1-qwen-day1-20261128-172301.jsonl.manifest.json
- scripted / S0 / repeat 1 / day: v1 81.5, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-baseline-scripted-S0-20261128-085431.jsonl.manifest.json

## v1 smoke runs (not benchmark results)

| model | composite | date | run |
|---|---|---|---|
| deepseek-v4.1-flash | 89.3 | 125-04-01 | m1-20261127-071025.jsonl |
| deepseek-v4.1-flash | 89.2 | 125-04-01 | m1-20261127-073557.jsonl |

## Model presentation

The leaderboard never reaches the model driving a run: no endpoint
serves it, and it is generated offline after runs finish
(`scripts/eval_run.py leaderboard`). It is a human-facing benchmark
record, not model input. Cost at runtime: nothing.
