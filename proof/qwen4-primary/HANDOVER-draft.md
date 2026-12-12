# HANDOVER draft — qwen4-primary (coordinator lifts at merge)

- Decider chain swapped (Mikey, 2026-12-11 18:13 PT):
  qwen4-35b-a3b PRIMARY, deepseek-v4-flash FALLBACK, Free Pi
  out entirely. Basis: ~330 calls/day at ~13k prompt
  tokens/call prices qwen4 at ~$0.44/day uncached (~$0.23/day
  cached prefix) vs deepseek ~$2.32/day against the shared
  $2/day FreeInference quota. Symbols renamed so names cannot
  lie: `decision_llm.PRIMARY_PROVIDER` (qwen4) /
  `FALLBACK_PROVIDER` (deepseek); `FREEINFERENCE_PROVIDER` and
  `QWEN4_PROVIDER` deleted (no external callers; only
  test_runaway_guard imported them).
- Suspension, swapped: qwen4 429 -> deepseek tried once in the
  same attempt (limit may be model-specific), qwen4 suspended
  until 00:05 UTC, ticks start on deepseek; both legs 429 ->
  quota suspension, rule ticks journal `http_429` until 00:05
  UTC.
- CAVEAT (recorded, not fixed): a fallback-serving day runs at
  deepseek's ~$2.32/day pace and will likely exhaust the
  shared quota and quota-suspend before 00:05 UTC. Do not fix
  by reintroducing Free Pi.
- Diary writer stays deepseek-v4-flash (separate choice,
  2026-12-03) and draws on the same shared $2/day quota.
- Live proof owed at deploy: a real decider tick journaled
  `llm:qwen4-35b-a3b`.
