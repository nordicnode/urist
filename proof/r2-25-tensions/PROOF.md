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

## Live proof — run 2026-12-12 (track/r2-25-live, main 3286571)

**PASS. The owed scratch before/after for the ok:False /
malformed remainder is done; R2-25 is closable on the uniform
bar pending the coordinator gate (merge/push/deploy not done
here).** VM only; main fort Zokunthob (:99 / RPC 5000 / HTTP
8766, DF 24878 / daemon 25319 throughout) never touched.
Clean-machine rehearsal clone not touched.

Scratch stack (own ports, recorded at startup in
`scratch/r2-25-live/stack.json` in the main checkout): Xvfb
:98 (25942), scratch DF RPC 5001 (25967, own DF tree
`scratch/r2-25-live/df`, clean base `region2-00125-04-01`
restored into it, loaded paused tick 101323, 7 citizens,
drink 38, PROBE-OK df=v0.47.05 linux64 dfhack=0.47.05-r8),
scratch daemon HTTP 8770 (26110, state
`~/.config/df-agent-harness-scratch-r225live`, loop paused,
diary off), fault-injection proxy :8771 (26328; forwards
verbatim except the mode's intercept). Note:
`scratch_daemon.py init` refuses a DF tree without a region5
save, so the daemon config was written with its own
`scratch_config()` builder and started via `dfh.py start
--state-dir … --port 8770 --df-port 5001 --display :98`.

Still built for real through the harness API:
`build_workshop kind=still pos=[97,104,175]` -> ok, Still #8,
construction_stage 3. Fresh snapshot tick 102640, drink 33,
suggestion flipped to the real `run the brew task
(POST /v1/tasks/brew)`.

Runner (`scratch/r2-25-live/stall_run.py`, gitignored): the
real M1 tick loop against the real fort/daemon via the proxy;
only the model is stubbed (idle, no actions, every turn; no
live decider quota burned). 16 idle ticks per run
(max_ticks reached; window advance undershoots on this fort).
Before-driver = `8301d8a^:scripts/m1_driver.py` (parent of
the remainder fix); after-driver = main 3286571. Query runs
replace only the snapshot suggestion text with
`query unit 5407` (a real citizen, verified via
GET /v1/unit/5407 -> completed dict, Miner, no `ok` field);
everything else is the real snapshot/daemon/fort.

### Evidence (idle_tick stall sequence / fallbacks / actions_taken)

- **Before, ok:False** (proxy: POST /v1/tasks/brew ->
  `{"ok": false, "reason": "injected verification failure"}`):
  seq **[1,2,3,4,5,6,1,2,3,4,5,6,1,2,3,4]**, 2 fallback
  attempts, **actions_taken 2** — each failed fallback reset
  the counter and counted as an action. Exactly the bug.
- **After, ok:False**: seq **[1..16]**, 11 attempts (retried
  every idle turn from 6), **actions_taken 0**, FAILED logged
  (`task:brew -> FAILED: injected verification failure`),
  no action_error, escalation on model calls 3-15.
- **Before, malformed `{"ok": "true"}`**: seq
  [1..6,1..6,1..4], 2 attempts, actions_taken 2 (truthy
  string read as success).
- **After, malformed `{"ok": "true"}`**: seq [1..16], 11
  attempts, actions_taken 0, FAILED logged, no raise.
- **After, malformed non-dict `["malformed-result"]`**: seq
  [1..16], 11 attempts, actions_taken 0, action log
  `ok: null, reason: "malformed result: ['malformed-result']"`,
  FAILED logged not raised, no action_error.
- **After, query real unit 5407** (completed dict, no `ok`):
  seq [1..6,1..6,1..4], 2 query fallbacks, actions_taken 2 —
  the completed-dict requirement is the success signal.
  (Before-driver same seq/counts, but it logged that dict as
  FAILED for lacking `ok` while still resetting.)
- **After, query malformed** (proxy: GET /v1/unit/5407 ->
  `"not-a-record"`): seq [1..16], 11 attempts,
  actions_taken 0, FAILED `malformed result: 'not-a-record'`
  logged not raised.

Proxy log: 48 INTERCEPT lines (13 okfalse, 13 malformed-ok,
11 malformed-list, 11 query-malformed — before+after counts).
No tick_errors in any run. Final fort state: paused, tick
109511, 7 citizens, drink 32, suggestion still brew.
Run-log review: no new issues; no root-cause fix was exposed
(the fix on main behaved exactly as specified), so no code
change in this track — proof + HANDOVER only.

### Teardown verification

Proxy 26328 killed by PID after cmdline check, gone, 8771
free. `teardown_scratch.py teardown --stack
scratch/r2-25-live/stack.json`: daemon 26110 SIGTERM
graceful, DF 25967 SIGKILLed, Xvfb 25942 SIGTERM — stack
DOWN. Merge-gate `check` after: exit 0, all PIDs down.
Ports 5001/8770/8771 free; /tmp/.X11-unix holds only X99.
Main DF 24878 / daemon 25319 alive throughout. No bare
pkill anywhere.

Suite (exact AGENTS.md offline invocation, worktree):
8365 passed, 2 skipped, 13 deselected, 1927 subtests passed,
8 failed (365 s) — all 8 `TestInstallSupervisorStep2`
exiting 7 (install pre-flight save-pointer resolve) in this
worktree, which has no `third_party/` save tree; the same
file passes 10/10 in the main checkout and this diff touches
no code — environmental, not a regression. Focused stall
tests 9 passed. Ruff (`src scripts tests`): clean.
Pre-push self-review: diff is PROOF + HANDOVER only, re-read
as critic, no issues; no push/merge/deploy done.
