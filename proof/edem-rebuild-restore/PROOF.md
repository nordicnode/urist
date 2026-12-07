# PROOF — edem-rebuild-restore (rebuild + save-restore: a resume must not succeed on a job that was never suspended)

Branch `track/edem-rebuild-restore`. Scratch triple
display :117 / DFHack RPC 5017 / daemon HTTP 8801. The live
daemon/fort (S2, :99/5000/8766) was never touched.

## The gap (live S2 evidence, from the edem PROOF)

Edem PROOF.md, "Rebuild + save-restore interaction": decision
221, tick 181185, `resume GatherPlants for Litast Aknûnònul
(fed)`, job #391, unit #1700, ok=1 — fired through the journal
rebuild, but the job id came from the pre-restore journal (the
checkpoint rewinds the game state while the journal keeps the
old run's rows). The normal restart case (no restore) is
consistent — the journal and the game advance together. The
rewind case is not: a crash recovery rewinds the game ~15 days
while the journal keeps the pre-rewind rows, so the rebuilt map
holds suspends from a future the game no longer has.

## Mechanism (verified in the code)

- `Planner._eat_suspended` is rebuilt at construction by
  `rebuild_eat_suspended` (`survival.py`), replaying journal
  `needs:eat-suspend:<uid>` / `needs:eat-resume:<uid>` rows
  oldest → newest.
- The prune, `_prune_suspended_map` (`planner.py`), dropped
  records whose job or citizen is GONE — but NOT records whose
  job exists and is simply NOT suspended. After a rewind, job
  #391 exists in the rewound game but was never suspended
  there, so the prune kept the stale entry and the resume fired.
- `resume_job` (`_set_job_suspended` in `actions.py`): a
  missing job fails the precondition, but a job that EXISTS
  with an already-clear flag passes the pre-check, the
  flag-clear is a no-op, and the verification (flag reads
  clear) passes — so it returns **ok=1 for doing nothing**.

## The fix (two parts; the choice and why)

1. **Prune (primary, planner-level)** —
   `_prune_suspended_map` (the shared eat/construction body)
   now also drops a record whose job exists but whose suspend
   flag is clear (neither `suspend` nor `suspended` is True).
   A present-but-unsuspended job is not ours in this game
   state — the flag is the game state — exactly like a gone
   job. The phantom resume never fires: no failure, no
   backoff, no ghost-chasing; the drop is journalled like
   every other prune drop. It belongs in the shared body
   because BOTH maps have the same shape: the construction
   resume path also keys on map membership without a flag
   check, so one code path closes both rules. Precedent: the
   VG-35b game-suspended-set prune already prunes to "jobs
   still suspended".
2. **Action precondition (last line)** — `_set_job_suspended`:
   on resume only, a job that exists but whose flag is already
   clear fails closed as a precondition ("not suspended")
   BEFORE any helper call — no flag is written. This closes
   the direct-call shape the prune cannot see: a HAL-posted
   resume with a stale id, or the race where the flag cleared
   between the planner's decision and the action. A failed
   resume backs its goal off at most once: the prune drops the
   stale entry on the next tick, so it never re-fires.

Why not prune-only: a direct call could still lie ok=1.
Why not precondition-only: the planner path would fire, fail,
back off the goal, and re-fire after the backoff (a failed
resume leaves the map untouched) until the job finished.
Why not a rule-level flag check in `eat_boundary_actions`:
the prune runs in tick() on the same state decide() reads,
so a stale entry provably never reaches the rule in the
planner flow — the check would be dead code in production.

Composition with stale-suspend (`0cc3139`): the already-gone
reclassification is suspend-only and writes NO map entry; the
resume side never reclassifies (a vanished job cannot be
resumed). This change touches neither: an ok suspend with
`already_gone` still writes no entry (a non-dict detail reads
as not already-gone), and a failed resume leaves the map
untouched for the prune to drop next tick.

Still holds:
- Re-adoption: only emits resume_job when the flag IS set in
  the snapshot, so the precondition passes. (Unit: re-adopt
  tests unchanged and green.)
- Normal restart (no restore): a genuinely suspended job's
  flag is set, so the prune keeps it and the resume still
  returns ok=1. (Unit: `test_tick_keeps_present_suspended_job`;
  live: see "Fixed" below.)
- Suspend stays idempotent (deliberate — edem Fix 1 skips at
  the planner; the stale-suspend already-gone shape is
  unchanged).

## Baseline — live on scratch (before the fix)

(TBD — live numbers.)

## Fixed — live on scratch (after the fix)

(TBD — live numbers.)

## Tests + suite

- New tests (TDD, red confirmed on baseline first):
  `tests/test_actions.py` TestSuspendResumeJob — 3 new
  (clear-flag resume is a precondition; both flag spellings,
  set and clear). Baseline: 3 failed. After the fix: all pass.
  `tests/test_planner.py` PlannerEatSuspensionTests — 2 new
  (present-but-unsuspended job pruned, journal event names
  "not suspended"; flag-set job kept and resumed);
  PlannerConstructionSuspensionTests — 1 new
  (present-but-unsuspended job drops, flag-set survivor kept).
  Baseline: 2 failed. After the fix: all pass.
  `test_exact_target_suspend_addresses_the_need`: the tick-3
  fixture now uses the post-suspend fresh collect (flag set)
  instead of replaying the pre-suspend state — replaying it
  would model a rewind, where dropping the entry is exactly
  this fix. (First full-suite run caught this: 1 failed; the
  fixture was the unrealistic part, not the prune.)
- Full offline suite, exact AGENTS.md invocation:
  **7394 passed, 13 deselected, 1629 subtests passed in
  263.01 s** (commit `88ee03b`; the watch_journal argv fix
  `3c06c5a` touches a proof script only).
- Ruff: `ruff check src scripts tests` — **All checks
  passed!**

## Teardown verification

(TBD — `scripts/teardown_scratch.py check` exit code.)

## Honest gaps

(TBD.)
