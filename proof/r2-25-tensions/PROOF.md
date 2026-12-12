# PROOF — R2-25 stall-counter remainder + doc tensions

**Branch:** `track/r2-25-tensions` (from main; coordinator gates
merge/deploy/push — none done here).
**Offline only:** no live DF started (scratch slots busy, main
stopped after fort fall, per brief). No scratch stack was started,
so no teardown applies.

## Verdict per register claim (verified against main first)

1. **"Stall-counter reset bug CONFIRMED still present
   (m1_driver.py:1101)" — STALE as filed, REAL remainder found.**
   The filed bug (reset after a fallback attempt that raised) was
   fixed in `8525087`, merged `6b6a3f1`, live-proved 2026-12-08
   (`proof/m1-stall-counter-reset/PROOF.md`). Line 1101 is now the
   `stall_ticks = 0` initialiser. The remainder: a fallback task
   that completed with `ok: False` (verification failed), or a
   malformed result (non-dict, missing `ok`, non-boolean `ok`),
   still reset the counter and counted as an action taken —
   hiding the stall the same way. Fixed here.
2. **"PROTOCOL.md drift confirmed" — REAL.** Phase-0 design header
   ("nothing verified", DFHack r5), RPC default 5001, a §3.4
   lifecycle that never shipped (`dfh start` launching DF,
   `--ascii` profile swap, `dfh stop` killing DF via `die`), and
   invented read routes (`/v1/blocks`, `/v1/scan`, `/v1/screen`)
   with the real `/v1/snapshot` + `/v1/catalog` missing.
   Reconciled to code.
3. **HARNESS_ROLE.md tensions — PARTLY STALE.** Cap argued as 2
   (driver cap is 6 since 2026-12-01; planner cap still 2);
   "no opportunities section" (built, max 3, behaviour effect
   UNVERIFIED); stall reset described pre-fix. Still real and now
   marked UNVERIFIED: no `waiting_for` signal, no
   `fallback_unavailable` log, no daemon-side fallback policy
   (GOAL.md promise — still does not exist as a separate thing;
   the only stall fallback is the driver's suggestion runner).
4. **MISTAKES.md — design, not built.** No `mistakes` table,
   lesson routes, or `record_lesson` in code; status banner added,
   §1 audit corrected (feedback window is 6 lines; a loop detector
   now exists in `loop_detector.py`, but detection is not a
   lesson). All §9 live bars remain UNVERIFIED.

## The code fix

`scripts/m1_driver.py`: new `fallback_succeeded(kind, res)` —
a task fallback succeeds only on explicit boolean `ok: True`;
a query fallback (result is the queried record, no `ok` field)
succeeds on a completed dict result; anything else (including
unknown kind) is failure. The tick loop resets `stall_ticks`
and increments `actions_taken` only on success; malformed
results are logged as FAILED with the result repr instead of
raising on `.get`. On failure the counter keeps counting, the
fallback retries next idle turn, escalation stays on.

## Tests

`tests/test_m1_driver_stall_counter.py`: 4 → 9 tests.
New: failed fallback (`ok: False`) does not reset / retries /
escalation stays / `actions_taken` 0; malformed results
(missing ok, `ok: 1`, `ok: "true"`, list, string) do not reset
or crash; query fallback success resets; query malformed does
not; `fallback_succeeded` malformed-input table (12 cases).
Focused: 9 passed, 17 subtests passed.
Ruff (`src scripts tests`): clean.
Full offline suite (exact AGENTS.md invocation): 8140 passed, 2 skipped, 13 deselected, 1887 subtests passed,
8 failed (348 s). All 8 failures are
`tests/test_install_supervisor.py::TestInstallSupervisorStep2`
exiting 7 (the install pre-flight save-pointer resolve refusing)
in this worktree, which has no `third_party/` save tree; the same
file passes 10/10 in the main checkout, and this diff touches
none of that code — environmental, not a regression. Coordinator
gate should re-run on the merged tree.

## Live proof

UNVERIFIED for the `ok: False`/malformed remainder — offline
only per brief (no live DF available). The original errored-
fallback fix keeps its 2026-12-08 live proof. Owed: a scratch
run with a suggestion task that returns `ok: False` showing the
counter climbing past 6 with retries, mirroring the 2026-12-08
before/after shape. R2-25 should not close on the uniform bar
until that runs; the doc reconciliation and the stale-claim
verdicts stand on code reading alone.
