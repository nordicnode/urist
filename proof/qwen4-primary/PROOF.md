# PROOF.md — qwen4-primary

Track: `track/qwen4-primary`, worktree
`~/workspace/df-agent-harness-worktrees/qwen4-primary`, base
`c5b4ccb` (main). Date: 2026-12-11.

**Offline-only proof. No scratch stack was started** (no DF, no
daemon, no Xvfb — coordinator owns the live fort on the VM), so
there is no stack.json and nothing to tear down. **Live proof
is owed by the coordinator at deploy**: a real decider tick
journaled `llm:qwen4-35b-a3b`. This track does not claim live
verification.

## Decision

Mikey, 2026-12-11 18:13 PT: qwen4-35b-a3b PRIMARY,
deepseek-v4-flash FALLBACK, Free Pi out entirely. Basis:
~330 calls/day at ~13k prompt tokens/call prices qwen4 at
~$0.44/day uncached (~$0.23/day cached prefix) vs deepseek
~$2.32/day against the shared $2/day FreeInference quota.

## What changed

- `decision_llm.py`: roles swapped and symbols renamed so
  names cannot lie — `PRIMARY_PROVIDER` = qwen4-35b-a3b
  (`llm:qwen4-35b-a3b`), `FALLBACK_PROVIDER` =
  deepseek-v4-flash (`llm:deepseek-v4-flash`).
  `FREEINFERENCE_PROVIDER` / `QWEN4_PROVIDER` deleted, no
  aliases: grep of src/tests/scripts/docs/README showed the
  only importer was `tests/test_runaway_guard.py` (updated);
  no external callers. Provider comment records the swap, the
  cost basis, and the caveat honestly: a fallback-serving day
  runs at deepseek's ~$2.32/day pace and will likely exhaust
  the shared quota and quota-suspend before 00:05 UTC —
  recorded, not fixed, and not by reintroducing Free Pi.
- Suspension logic, swapped and re-pinned: qwen4 429 tries
  deepseek once in the same attempt (limit may be
  model-specific), suspends qwen4 until 00:05 UTC so ticks
  start on deepseek; a 429 from both legs (same attempt, or
  deepseek 429 as the starting leg next tick) engages the
  quota suspension — rule ticks journal `http_429`, no doomed
  call per tick, re-probe qwen4 at 00:05 UTC.
- Comments/docs updated: `freeinference.py` (promotion +
  cost basis; stale `FREEINFERENCE_PROVIDER` reference
  removed), `decisions.py` label order, README live-chain
  sentence, `scripts/m1_driver.py` default-model comment.
- Diary writer unchanged: still
  `FreeInferenceClient("deepseek-v4-flash")` in daemon.py
  (separate 2026-12-03 choice), now commented as drawing on
  the same shared $2/day quota as both decider legs.
- Tests: chain tests swapped and renamed
  (`test_primary_429_switches_to_deepseek_same_attempt`,
  `test_deepseek_leg_429_next_tick_suspends_quota`), new
  `test_chain_order_qwen4_primary_deepseek_fallback` pin;
  default-success decider pins now `llm:qwen4-35b-a3b` in
  test_decision_llm / test_runaway_guard (historical journal
  fixture rows keep their deepseek labels); evaluation /
  freeinference / freepi-mismatch comments updated (mismatch
  tests renamed primary=qwen4, fallback=deepseek).
- `HANDOVER-draft.md` in this directory for the coordinator
  to lift at merge (HANDOVER.md not edited here).

## Verification (offline)

- Focused: `DFH_WIKI_DIR=/nonexistent .venv/bin/python -m
  pytest tests/test_decision_llm.py tests/test_runaway_guard.py
  tests/test_freeinference.py tests/test_evaluation.py
  tests/test_freepi_model_mismatch.py -q` →
  **268 passed, 1 skipped, 25 subtests passed**.
- Full offline suite, exact AGENTS invocation with
  `DFH_WIKI_DIR=/nonexistent` →
  **7829 passed, 2 skipped, 13 deselected, 1800 subtests
  passed** (358 s).
- Ruff: `.venv/bin/python -m ruff check src tests scripts` →
  all checks passed.
- Grep: no `FREEINFERENCE_PROVIDER` / `QWEN4_PROVIDER`
  remains in src/tests/scripts/docs/README; remaining
  primary/fallback mentions are the new chain or dated
  history.
