# STATE — m1-driver-action-timeout (track/m1-driver-action-timeout)

Base: origin/main `d67d48c` (build-workshop-timeout merge).
Worktree: `/home/mikey/urist-worktrees/m1-driver-action-timeout`.
Scratch only; live S2 daemon/fort untouched (live DF + daemon 8766
verified running and left alone). Scratch: display `:102`, RPC
`5002`, daemon HTTP `8787`, state dirs `/tmp/m1dat-state-*`.

## Diagnosis (pinned, live)

The 120 s fires on the driver's ACTION POST path, exactly as the
brief suspected:

- `scripts/m1_driver.py`, `DaemonClient._req(..., timeout: int =
  120)`; `post()` called `_req` with the default — `do_action`
  and `run_task` inherit the 120 s timeout. `snapshot()` already
  uses 180 s; every other GET passes an explicit timeout.
- The daemon side is fixed (merged `d67d48c`): a clothier build
  completes in ~180 s wall (13,767 ticks, `verify_fix.py`
  178.8 s) with a 600 s wall backstop. The driver gives up at
  120 s while the daemon is still building.
- What the run log records today (BEFORE, live — see PROOF.md):
  an `action_error` record (`name: build_workshop, error: "timed
  out"`, 120.1 s), NO `action` record for the build, the build
  NOT counted in `actions_taken`, NO diary decision for it — and
  the tick-2 snapshot then shows `Clothiers bldg_43 (built)`.
  The evaluation reads `action` records, so it scores a failed
  action for a build that succeeded. That is the truthfulness
  gap: the run log says the build failed; the game says it
  succeeded.

## Fix (route (a) — raise the action-post timeout)

`scripts/m1_driver.py` only (38 lines changed):

- New constant `ACTION_POST_TIMEOUT_S = 660`: the daemon's
  longest legitimate action response is the 600 s build wall
  backstop (`actions.DEFAULT_BUILD_WALL_BACKSTOP_S` — every
  other builder/task wait is <= 120 s), plus 60 s (10%) margin
  for the response to come back. Grounded, not a round number.
- `post()` takes a `timeout` parameter (default still 120);
  `do_action` and `run_task` pass 660.
- `set_paused` keeps 120 s explicitly: it is a control action
  the daemon answers fast, and the run's exit path must not hang
  660 s on a wedged daemon. Control POSTs (daemon pause/resume,
  quicksave) keep the 120 s default.
- Nothing else changed: no daemon code, no action, no tick
  budget, no preflight guard, no decision logic. A timeout that
  still fires (daemon wedged past 660 s) ends the tick like any
  other action error, never the run — the tick loop's except
  branch + the stale-plan guard (proven by the control below).

## Live proof (all on the pristine 337-04-08 fort, real driver, real game)

- BEFORE (`proof/m1-driver-action-timeout/before-run-4.jsonl`,
  original code): tick 1, clothier at site (100,96,65) — the
  brief's site — `action_error: timed out` at 120.1 s; the
  daemon kept building (clock 109713 -> 123296, +13,583 ticks);
  tick-2 snapshot: `Clothiers bldg_43 (built) at (101,97,65)`;
  `run_end` day complete, `actions_taken` 1 (the dig only).
- AFTER (`before-run-2.jsonl`, fixed code): tick 2, clothier at
  pos [97,92,65] (the model picked the third verified site, not
  (100,96,65) — the model chooses the site; same fort, same
  kind, same driver path), `action` ok=true, #43 built, stage 3,
  150.8 s wall, clock 109867 -> 121710; `run_end` day complete,
  `actions_taken` 2. The driver observes and records the
  completion.
- STUCK CONTROL (`control-run.jsonl`, stub daemon that never
  answers action/task POSTs): `task:brew` posted 09:59:52 UTC,
  `action_error: timed out` at 10:10:52 (660.1 s), clock
  advance 3 slices, `run_end` max_ticks, exit 0, game verified
  PAUSED. A genuinely stuck action still ends the tick, never
  the run.

## Gates

- Offline suite (exact AGENTS.md invocation): **6943 passed,
  2 skipped, 13 deselected, 1519 subtests passed** (230.6 s).
- `ruff check` on all changed files (driver, tests, proof
  scripts): clean. (`ruff format --check` flags 2 files — not
  the repo's gate; HEAD itself is not format-clean.)
- 6 new pin tests in `tests/test_m1_driver_target.py`
  (`TestActionPostTimeout`): the 660 value, the backstop
  grounding, do_action/run_task at 660, control posts and
  set_paused at 120.
- SELF-REVIEW.md on the branch; proof under
  `proof/m1-driver-action-timeout/`.

## Notes / follow-ups (for the coordinator, not this track)

- The model picks the build site; the brief's "same site"
  before/after did not hold (BEFORE (100,96,65), AFTER
  [97,92,65]). Both are verified free sites from the same
  Placement list on the same pristine fort; the comparison is
  timeout-while-completing vs observed completion for a
  clothier build, which is what the defect is about.
- Two invalidated attempts, recorded in PROOF.md §5: run 1
  (killed at tick 3, model never built in ticks 1–3) and run 3
  (killed mid-tick-2 by a runtime restart breaking the
  driver's stdout — BrokenPipeError inside `_log`; the
  `action_error` for designate_dig in `before-run-3.jsonl` is
  that artifact, not a game event). Lesson shipped:
  `run_driver_detached.py` launches the driver detached so a
  dead SSH session can never kill a run again.
- Free Pi side finding (3 of 4 runs): tick-1 model calls were
  intermittently served as `deepseek/deepseek-v4-flash-0731`
  (not the requested `deepseek-v4.1-flash-1017`), burning the
  full 8192 completion tokens and returning no text content
  (`model_failure`, tick ends, run continues). Worth flagging
  to whoever owns the Free Pi route — it is not this track's
  defect.
- origin/main has moved 8 commits past d67d48c since this
  branch was cut (seen at `git stash pop`). This branch stays
  on the brief's base; the coordinator merges/rebases.
- Scratch teardown done: stub daemon, scratch daemon 8787,
  and scratch DF killed; live DF/daemon untouched. Xvfb :102
  left running (shared).
