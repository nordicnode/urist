# PROOF.md — daemon poller can unpause the game under an in-progress task

Branch: `track/daemon-poller-unpause` (from `origin/main` 69657e1).
Driver: `proof/daemon-poller-unpause/run_repro.py` (`--arm pre|post`).
Scratch only: DF copy `~/urist/scratch/daemon-poller-unpause/df`
(Xvfb :104, RPC 5004), daemon 8795, save
`gen2-region7-00332-0-00336-05-02`. Live S2 never touched.

## The corrected mechanism (the brief's literal one is wrong)

`EventPoller` never calls `set_paused` or `paused_read` — verified
in code on main and on the farm branch. It only collects when the
game is already paused. There is no poller restore to fix, and no
20 s poller default exists (defaults: fast 6 / paused 10 / slow 60 /
planner 30). The race that DOES reproduce is the same class via the
other writers: the planner tick-end unpause and `paused_read`
restores, with task actions running outside the daemon lock. The
fix targets those writers: (1) every `set_paused` write+verify runs
under the daemon's RPC lock, and `_wait_for_paused` holds it across
each pause+verify+read triple; (2) restores are skipped while a
foreign pause owner is active (task / tick / action / snapshot
scopes); (3) the tick-end unpause skips while a task is in flight.
Full design in `STATE.md`.

## Before (pre arm, main 69657e1, 2026-12-06 ~21:05–21:13 PT)

- **Phase N** (loop LIVE, `planner_interval=20`, 3× farm task +
  snapshot every 20 s, 0.2 s pause trace): **1 distinct `_Fail`
  incident** in the daemon log — `2026-12-06T05:12:17 dfh actions:
  set_paused Space fallback suppressed (send_space=False; wanted
  True, got False)`, traceback `routes_tasks.task_run -> run_task ->
  _run_single_task -> _run_farm_task -> _wait_for_paused
  (actions.py:1166, re-pause) -> _Fail("verification", "pause flag
  did not stick: wanted True, got False")`, surfacing as HTTP **502**
  on farm run 2 (runs 0–1 ended on the known no-PlantSeeds-job
  state). 43 pause transitions in ~7 min. (Note: `pre/summary.json`
  records `phase_n_fail_count: 2` — that was the driver's old
  counting, which double-counted one incident across the
  suppression print + the traceback line. Re-counted from
  `pre/daemon.log` with the distinct-incident substring
  `pause flag did not stick: wanted True, got False`: **1**.)
- **Phase D** (deterministic, direct RPC): `restore_undid_pause:
  true` — entry RUNNING (tick 148213→148314), the task paused
  mid-read, the reader's restore wrote False and the game was
  running afterwards (`paused_after_restore: false`) although the
  task never unpaused it. No `set_paused` failure fired in this
  phase.

## After (post arm, this branch, 2026-12-06 ~21:27–21:37 PT)

- **Phase N**: **0 distinct `_Fail` incidents** in the daemon log
  (`grep -c "pause flag did not stick: wanted True, got False"
  post/daemon.log` → 0). All three farm runs HTTP **200** ending
  on the known no-job reason (`ok: false`, "crop FINGER_MILLET set
  on farm plot #8 but no PlantSeeds job appeared within 60s") — no
  502. 23 pause transitions, 16 snapshot calls. The fix's
  mechanisms are visible firing live in the log: 2×
  `paused_read restore skipped (another pause owner is active)`
  (05:33:57, 05:36:49) and 2× `tick-end unpause skipped (1 task(s)
  in flight; the task owns the pause flag)` (05:34:53, 05:37:22).
- **Phase D**: `restore_undid_pause: false` — entry RUNNING (tick
  148448→148550), the task paused mid-read, the reader's restore
  was skipped (`dfh read_safety: paused_read restore skipped
  (another pause owner is active)` printed during the run) and the
  game stayed paused. `set_paused` failures 0, flips [].

## Attribution caveat

The 0.2 s pause trace cannot name which writer landed in the
pre-arm window (the snapshot call ending 05:12:14 and planner tick
2 were both in flight around the 05:12:17 hit). The fix covers all
writers rather than one, and the post arm shows zero incidents
across the same shape — that is the claim, not a single-writer
attribution.

## Offline gates

- Exact AGENTS.md suite: **6887 passed, 2 skipped, 13 deselected,
  1506 subtests passed** (219.91 s).
- `ruff check` clean on `src/dfagent_harness/` and the new test
  file (one fix during review: two unused imports in the test).
- New tests: `tests/test_pause_ownership.py`, 14 tests — two-thread
  paused_read restore skip/proceed, no-owner behaviour preserved,
  same-owner nested writes, foreign-owner visibility, token
  scoping, `_wait_for_paused` finally skip/proceed, concurrent
  write serialisation, VG-42 stuck-flag behaviour (loud fail
  without Space; one Space + retry with it), tick-end unpause
  skip/run.

## What is NOT fixed here

- The farm task still fails on the no-PlantSeeds-job game-side
  state (known, unrelated to this race) — all post-arm farm runs
  end there.
- `dialogs.advance` and the advance-clock route still write pause
  state outside the ownership check (deliberate control transfers,
  not stale-entry restores; narrow, unproven live). See STATE.md
  follow-ups.
