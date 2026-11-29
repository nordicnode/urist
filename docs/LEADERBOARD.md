# Leaderboard

Generated from scores.db (`eval_runs`). No hand editing: regenerate with `scripts/eval_run.py leaderboard`.

## Benchmark headline (two-year suite, median v2)

The headline is the median v2 composite across the full two-year suite (6 scenarios x 2 repeats = 12 runs), with the interquartile range and the survival rate next to it. When the interquartile ranges of two models overlap, no ordering is established.

| model | median v2 | IQR | survival | score/token | score/$ | harness | protocol |
|---|---|---|---|---|---|---|---|
| deepseek-v4.1-flash | n/a | n/a | 100% | n/a | n/a | n/a | 1 |
| noop | n/a | n/a | 100% | n/a | n/a | n/a | 1 |
| scripted | n/a | n/a | 100% | n/a | n/a | n/a | 1 |

Every row links to a run manifest. No run is listed without its manifest.

- deepseek-v4.1-flash / S0 / repeat 1 / day: v1 88.6, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r1-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 2 / day: v1 86.6, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r2-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 3 / day: v1 92.8, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r3-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 4 / day: v1 91.1, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r4-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 5 / day: v1 91.1, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r5-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 7 / day: v1 91.6, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r7-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 8 / day: v1 92.8, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r8-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 9 / day: v1 88.6, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r9-20261128-111546.jsonl.manifest.json
- deepseek-v4.1-flash / S0 / repeat 10 / day: v1 86.1, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-day-S0-r10-20261128-111546.jsonl.manifest.json
- noop / S0 / repeat 1 / day: v1 83.0, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-baseline-noop-S0-20261128-085200.jsonl.manifest.json
- scripted / S0 / repeat 1 / day: v1 84.0, v2 None, manifest: /home/hatch/workspace/df-agent-harness/logs/eval-baseline-scripted-S0-20261128-085431.jsonl.manifest.json

## v1 smoke runs (not benchmark results)

| model | composite | date | run |
|---|---|---|---|
| deepseek-v4.1-flash | 91.8 | 125-04-01 | m1-20261127-071025.jsonl |
| deepseek-v4.1-flash | 91.7 | 125-04-01 | m1-20261127-073557.jsonl |

## Model presentation

The leaderboard never reaches the model driving a run: no endpoint
serves it, and it is generated offline after runs finish
(`scripts/eval_run.py leaderboard`). It is a human-facing benchmark
record, not model input. Cost at runtime: nothing.
