# PROOF — THR-A/D/E throughput rows (2026-12-14)

Branch `track/thr-ade-throughput` from main `5c16f8f`. VM only.
Live fort (:99/5000/8766) never touched. Scratch stack
:176 / RPC 5076 / HTTP 8876, brew-warn-base (live-save copy),
recorded at `~/workspace/df-agent-harness/scratch/thr-ade/stack.json`,
torn down rc=0 and check rc=0 (daemon 87702, DF 87628,
Xvfb 87614 all gone, ports free). Earlier stacks in this track
(DF 82570/83558) also torn down rc=0 each time.

## Root-cause fix: the bars were unprovable from the journal

THR-A's batch/per-action split, collect count, and verdicts were
never journaled; THR-E's rendered Work queue was never journaled
(thr-measure/thr-eb). So both rows stayed open on observability,
not behaviour. Fixed generally:

- `planner.py`: one `verification` journal event per tick that
  executed/failed an act() action — `{collects, collect_ms,
  batch:[{action,goal_key,outcome}], per_action:[...],
  failed_not_verified}`. Collects counted in
  `_collect_batch_state` itself (attempts, incl. refused reads).
- `daemon.py` + `assembler.work_queue_summary`: one
  `workqueue_render` event per snapshot — pending total, oldest
  age, per-domain count/oldest; None queue journals null, never
  zero. Same list the assembler renders.
- THR-D follow-up: stale "max 2 actions per tick" driver prose
  fixed to 6 (EVALUATION, HARNESS_ROLE query limit, eval_run,
  AGENTS). DAEMON.md/HARNESS_ROLE planner "max 2" left: that is
  the survival budget, still 2.
- Tests: `tests/test_thr_ade_journaling.py` (9 tests incl.
  malformed verdict outcome and malformed queue rows).

## THR-A live scratch proof (`live_proof.py`, `live-proof.log`)

Real Planner.tick, stub decider with live-shaped decisions,
safety net merges, act() + verification collect for real under
an RPC lock. All four legs PASS:

- A1 batch (bar 1+5): alert + labor_toggle + queue_job
  batch-verified, **collects=1, collect_ms=35072**, all pass.
  One collect serves 3 actions; per-action would have cost
  ~2 extra collects (~35 s each under current VM contention;
  thr-measure median collect 11.4 s uncontended). Bar 1's
  "~3 s lower tick_ms" traced model is superseded by the
  measured collect cost — the saving is one collect per extra
  verified action, measured, not 3 s.
- A2 interfering (bar 2): barrel + cage on Carpenters #3 fell
  back to per-action (both pass), collects=3 incl. one batch
  collect for the safety-net stand-down. Fallback proven live.
- A3 failed-first (bars 3/5, partial): queue at building 99999
  failed, slot freed (survival-cap-1 planner), barrel + craft
  executed and batch-verified, collects=1,
  failed_not_verified=1. The other half of bar 3 — a
  postcondition *failure* in the batch keeps the slot and
  defers the third — remains unit-pinned
  (`test_batch_failure_keeps_slot_consumed`); no natural
  postcondition fail could be staged live (material fail-fast
  and action self-verification prevent ok-but-absent effects
  by design). Honest remainder, stated not hidden.
- Bar 4 (no regression) passed live 2026-12-01; bar 5 (nothing
  skipped) now journaled every tick.

Verdict: THR-A closable on merge/deploy except bar-3
postcondition-fail half, which is unit-pinned only. Split
honestly in the register: THR-A closes, bar-3 remainder noted.

## THR-E live scratch proof (same run)

- E1: craft deferred age 0 behind a manager order in the other
  slot; rendered "Work queue: 1 pending … (oldest 0 ticks)",
  summary matches.
- Game unpaused, advanced 1520 ticks; E2: craft deferred
  **age=1520**, rendered "(oldest 1520 ticks)", summary
  oldest_age_ticks=1520. Ages advance in the render, not just
  the journal (journal ages already proven live 3215→26544,
  cheap-closures). Count match bar 1 passed live thr-eb;
  bars 3/4/5/6 passed 2026-12-01.
- `workqueue_render` journaling makes bars 1/2 checkable from
  the journal after deploy, no snapshot read needed.

Verdict: THR-E closable on merge/deploy (post-deploy journal
spot-check owed to coordinator).

## THR-D live scratch M1 at cap 6 (`run_m1.py`, `m1-run.jsonl`)

Fresh pristine fort, scratch daemon (loop paused,
diary_enabled=false, decider rule, poller parked), real M1
driver 1 day, qwen4-35b-a3b via FreeInference (live primary
model), cost $0.0071. Note: the driver's own end-of-run diary
wrote to the scratch state dir only; the live diary gate
(RR3-8) is untouched.

- 4 model turns, actions proposed 5/5/4/4 (cap 6 never bound,
  0 action_dropped). 15 executed, 3 stale-skipped (task waits
  moved the clock 537 and 3717 ticks mid-turn), 7 ok / 8 failed.
- Tokens: 81,383 prompt / 4 calls; 5,426 prompt tokens per
  executed action. At cap 2 the same 4 calls could execute at
  most 8 actions (≥10,173 tokens/action) — cap 6 roughly
  halves tokens/action on this run.
- Wall: 10.9 min, 1.38 executed/min — NOT better than the
  thr-measure cap-2 baseline (1.5–4.6/min). Collect + task
  waits dominate; the cap is not the wall-clock constraint on
  this fort under VM contention (3 DFs sharing 1.5 CPU).
- Failure rate 53%, and it is repetition, not within-batch
  poisoning: build_workshop site-not-free x3 (unit standing on
  the site), dig_to_completion entrance-refused x2,
  task:farm no-crop x2 — same failures re-proposed across
  turns despite outcome feedback. Coherence within turns was
  fine (each turn read as one plan); across turns the model
  does not learn from the 6 outcome lines on this evidence.
- Outcomes feedback: turns maxed at 5 actions, so the 6-line
  outcome block was not exercised live; unit-pinned
  (test_m1_driver_throughput_d). Drop note likewise unexercised
  live (0 drops), unit-pinned.

Verdict: THR-D measurement bar done on scratch; cap 6 works
mechanically and halves tokens/action, wall throughput and
failure rate do not improve. Closable as measured; the
repetition finding is a model-feedback issue, not a cap issue.

## Verification

- Targeted: test_thr_ade_journaling + step A/B/E + driver D —
  115 passed.
- Full offline suite (exact AGENTS invocation): **9243 passed,
  2 skipped, 13 deselected, 1973 subtests** (469 s).
- `ruff check src tests scripts`: clean.
- Pre-push self-review: logged in HANDOVER entry.
