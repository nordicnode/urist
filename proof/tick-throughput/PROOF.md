# Tick throughput — guaranteed advance window (2026-12-12)

Branch `track/tick-throughput` off main `9003634`. Scratch stack
`:119` / DFHack RPC 5019 / HTTP 8804, state
`scratch/tick-throughput/state`, DF tree
`scratch/tick-throughput/df` (real copy of a scratch DF tree,
saves excluded), save `region2-00125-04-01` copied real from
`saves-clean/region2-00125-04-01-clean`. Live fort read-only
(journal/config only); live DF tree was absent mid-track
(coordinator recovery), so the starving Zokunthob save could not
be copied — the mechanism proof below uses the clean base with
designated gather jobs, and the live numbers are cited from the
live journal. Stack recorded at
`scratch/tick-throughput/stack.json` (daemon 62374, DF 58817,
Xvfb 58784); teardown at the end of this file.

## Diagnosis (live journal, read-only)

Decisions 597-609 on Zokunthob: game tick 369484 -> 369487 ->
369489 -> 369492 -> 369495 -> 369497, i.e. 0-3 ticks per
decision cycle, while each paused tick body took 200-700 s
(collect 27-135 s, pre_snapshot 44-134 s, derive 19-255 s,
planner 97-297 s; flood probe 16-19 s on restart ticks,
gather_box probe 21-90 s). Between ticks the loop waited a
fixed `planner_interval` of 30 wall seconds unpaused — the
only guaranteed advance in the cycle, and under CPU contention
it bought almost no game ticks. The tick-end unpause itself
was also failing first-try on restart ticks (VG-46 Space retry
fired at clock 369486 and 369496, newest announcement stale by
8151/8161 ticks, so no live popup). Earlier the same fort
advanced 2000-14000 ticks/cycle, so the collapse is pacing +
contention + restart churn, not a permanently frozen clock:
on scratch, the clean fort unpaused with no daemon advanced
6092 ticks in 60 s (101.5 ticks/s, focus dwarfmode/Default,
paused=False throughout), and the VG-46 Space shape
(Space + SetPauseState(False) + immediate verify) did not
re-pause it (+102 ticks/s after). What pauses: `paused_read`
at collect, actions re-pausing after bursts, threat hold,
daemon shutdown, and the tick body staying paused through
derive/model/act by design (read safety). Nothing re-unpaused
mid-window if the flag flipped, and nothing measured the
window's actual advance — a 0-tick window was silent.

Flood waste root cause: cadence was `planner.ticks % 10 == 0`;
`planner.ticks` resets to 0 on daemon restart and 0 % 10 == 0,
so every restart tick paid the 16-19 s water scan. Restart
ticks came every 1-2 decisions in the frozen stretch.

## Fix (general mechanism)

- **Advance window** (`Daemon._advance_window`, config
  `advance_target_ticks=1200`, `advance_max_seconds=240`,
  `advance_poll_seconds=2`): between planner ticks, wait until
  BOTH `planner_interval` wall seconds pass AND the game tick
  advances 1200 ticks (one in-game day — a gather/eat job can
  complete), capped at 240 s wall. It runs after the tick's
  actions, so decision atomicity is untouched (next tick still
  collects paused; no world-state read while running — only
  the clock print, the RFR pause flag, and a focus probe on
  stall/flip). Watchdog: a pause flag that flips back while
  the loop owns the clock is re-unpaused through the guarded
  tick-end path (max 3); a modal focus breaks the window so
  the next tick's dialog advance owns it; a new critical
  watcher event (invasion/hostile), loop-pause, in-flight
  task, fort-ended, or stop breaks early (siege/shelter
  responsiveness). Paused-at-start / unreadable clock / loop
  paused / target 0 fall back to the plain interval. Every
  clock-owning window journals one `advance_window` row with
  measured advance, wall time, exit reason, and reunpauses —
  a frozen window (`stalled_cap`, advanced 0) is never silent.
  Unpausing during collect/model wait was rejected: collect
  and probes are paused reads by design, and model-wait
  unpause would act on stale state; the window gives the same
  game time after actions instead.
- **Flood cadence in game ticks**: scan due when the clock has
  advanced `WATER_SCAN_EVERY_GAME_TICKS=12000` since the last
  scan (10 advance windows = the old 10-planner-tick cadence),
  last-scan absolute tick persisted to
  `state_dir/flood-scan.json` so restarts do not rescan;
  rewind is due at once; planner-tick modulo only as the
  never-scanned/no-clock fallback.

## Live scratch proof (results.json)

Designated gather on 9 edible shrubs (box [24,81,179]-[34,91,179],
9 GatherPlants jobs spawned, edible_raw_units 32). Daemon
rule decider, `planner_interval=2` s both legs so the window
is the variable:

- **Before** (`advance_target_ticks=0`, old fixed wait):
  2 cycles, collect game ticks 108565 -> 109620
  (1055 ticks/cycle, mostly action bursts), wall 163 s,
  gather jobs 9 -> 7, **edible_raw_units flat 32**,
  food flat 32. Flood probe_ms 195 then 1.
- **After** (`advance_target_ticks=1200`): 3 windows journaled
  `advanced` 1221 / 1225 / 1222 ticks in 12.2-12.3 s each
  (reason `target`, reunpauses 0); collect game ticks
  110258 -> 113354 -> 115844 -> 118216
  (3096 / 2490 / 2372 ticks/cycle). Final stocks tick 123714:
  **gather jobs 7 -> 0 (completed), edible_raw_units 32 -> 35,
  food_units 32 -> 38**, drink 32 -> 28 (dwarves drank).
  Flood probe_ms 7 / 0 / 0 / 0 across the daemon restart —
  no rescan.

## Gate

- `tests/test_tick_throughput.py`: 16 tests (target reached,
  slow game extends to cap, frozen journals stalled_cap,
  pause-flip watchdog, modal break, critical-event break,
  loop-paused/paused-at-start/unreadable fallbacks, config
  validation/round-trip, flood persisted cadence/rewind/
  malformed). Flood wiring tests updated to game-tick cadence
  (dry rescan after 12000 ticks; new-cluster scan tick is the
  current absolute tick).
- Full offline suite (exact AGENTS.md invocation, sparse
  worktree): 8661 passed, 1 skipped, 13 failed — 8 known
  worktree install-supervisor failures + 5 evaluation
  failures from `scenarios/` being outside the sparse cone;
  with `scenarios` added to the cone, test_evaluation rerun
  71 passed, 1 skipped. Ruff clean (`ruff check src/ tests/`).
  Pre-push self-review done: malformed config/persisted-scan
  inputs fail closed, window never reads world state while
  running, journal spam while loop-paused suppressed.
- Teardown: `teardown_scratch.py teardown` rc=0 (daemon
  62374, DF 58817, Xvfb 58784 all gone-confirmed), `check`
  rc=0, ports 5019/8804 free, :119 socket gone.
