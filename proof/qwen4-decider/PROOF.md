# PROOF.md — qwen4-decider

Track: `track/qwen4-decider`, worktree
`~/workspace/df-agent-harness-worktrees/qwen4-decider`, base
`493a162` (main). Date: 2026-12-11.

**Offline-only proof. No scratch stack was started** (no DF, no
daemon, no Xvfb — coordinator owns the live game serially), so
there is no stack.json and nothing to tear down. **Live proof
is owed by the coordinator** at merge/deploy: a real decider
tick on the primary leg, and ideally a forced primary-429 (or
the first natural one) showing the qwen4 leg serving with
decider `llm:qwen4-35b-a3b` in the journal. This track does
not claim live verification.

## What changed

- `decision_llm.py`: Free Pi leg removed from the live chain.
  `FREEPI_PROVIDER` → `QWEN4_PROVIDER`
  (`freeinference` / `qwen4-35b-a3b`, context 1,048,576,
  decider label `llm:qwen4-35b-a3b`). Primary stays
  FreeInference `deepseek-v4-flash`. Shared-quota caveat
  recorded in the provider comment (both legs, one $2/day
  FreeInference account quota; a quota 429 takes out both; do
  not reintroduce Free Pi) — coordinator to lift into
  HANDOVER.md at merge (not edited here, per instructions).
  Suspension logic reworked for the shared quota: primary 429
  suspends the primary until 00:05 UTC and tries qwen4 in the
  same attempt; a 429 from both legs suspends model calls
  until 00:05 UTC (rule ticks journal `http_429`, no doomed
  call per tick). The Free Pi-only wrong-model-serve check in
  `_chat_once` was removed with the leg; freepi's own client
  guard remains for M1/eval.
- `freeinference.py`: `qwen4-35b-a3b` added to `RATES`
  (prompt $0.08, cache_read $0.02, cache_write $0.02,
  completion $0.28 per M tokens — verified 2026-12-11), which
  also registers it in `FREEINFERENCE_MODEL_IDS` (evaluation
  manifests now classify it `freeinference`). Every model
  gained an explicit `cache_write` rate (qwen3.6/deepseek
  $0, glm $0.30).
- Cost model (cache write): no verified usage field carries a
  cache-write count (recorded usage has `cached_tokens`
  only), so `cost_usd` takes an optional verified
  `cache_write_tokens` and, without one, assumes every
  uncached prompt token was written — an upper bound, never a
  silent understatement. `total_cost_usd` exact=False covers
  missing write counts on nonzero-write models; evaluation's
  upper-bound gap text updated. glm costs rise to the honest
  bound (its $0.30 write was previously unmodelled).
- `decisions.py` decider-label docs and the README live-chain
  sentence updated to qwen4 (historical labels kept).
- Diary writer unchanged: daemon.py still
  `FreeInferenceClient("deepseek-v4-flash")` (Mikey's explicit
  2026-12-03 choice; no evidence to move it). It draws on the
  same shared quota — reported, not changed.

## Remaining Free Pi references (deliberate, not live-decider)

- `scripts/m1_driver.py`: `--provider` default still `freepi`
  (M1/eval path; flip is a separate call).
- `scripts/eval_run.py`: `--provider` default still `freepi`.
- `scripts/rebuild_diary.py`: `FreePiClient()` for rebuilds.
- `scripts/freepi_token_poll.py`, `freepi.py` itself: kept.
- `evaluation.py` FREEPI_MODEL_IDS / FREEPI_RESOLVED_IDS /
  FREEPI_MODEL_PARAMS: historical manifest classification.
- `year_tier.py` PROVIDERS still lists `freepi` as an allowed
  tier provider.
- `decision_llm.py` / `freeinference.py` still import shared
  constants/helpers from freepi (MAX_COMPLETION_TOKENS, retry
  policy) — one definition, no Free Pi routing.
- AGENTS.md "The M1 model" and docs/EVALUATION.md describe
  the Free Pi M1/eval route, which remains true for those
  defaults.

## Verification (offline)

- Focused: `pytest tests/test_decision_llm.py
  tests/test_freeinference.py tests/test_runaway_guard.py
  tests/test_freepi_model_mismatch.py tests/test_evaluation.py
  -q` → **267 passed, 1 skipped, 25 subtests passed**.
- Full offline suite, exact AGENTS.md invocation with
  `DFH_WIKI_DIR=/nonexistent` (CI-simulated), run with the
  main checkout's `.venv` (worktree has none):
  **7807 passed, 2 skipped, 13 deselected, 1774 subtests
  passed** in 321.49 s.
- Ruff on all changed Python files: **all checks passed**
  (one unused import in test_freepi_model_mismatch.py found
  and removed).
- New/changed tests pin: primary-429→qwen4 same attempt +
  next-tick qwen4; both-legs-429 quota suspension with zero
  calls until 00:05 UTC; qwen4-leg 429 next tick engaging
  the suspension; 00:05 re-probe; qwen4 rates/registry;
  cache-write upper bound, explicit-count exact term,
  malformed-count table, clamp; total-cost exact flag;
  qwen4 manifest provider; neither FI leg failing on
  served-id mismatch; 429 classification on both legs.

Self-review: `proof/qwen4-decider/SELF-REVIEW.md`.
Not pushed, not merged — coordinator merges.
