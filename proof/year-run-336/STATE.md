# STATE — year-run-336 (one full 336-day S0 year run)

Track: `track/year-run-336`, base `cfe1ff7`. Worktree:
`/home/mikey/urist-worktrees/year-run-336`.
Scope authority: `proof/year-tier-scoping/SCOPE.md` (FINAL, 2026-12-06).
Brief: `~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/year-run-336-brief.md`.

## Stack (own scratch, verified free 2026-12-06 ~15:37 PT)

- Display `:105`, RPC `5005`, daemon HTTP `8790` (pilot's triple;
  pilot stack torn down, no X105 socket, no listeners on 5005/8790).
- NOT touched: live S2 (`:99` / 5000 / 8766), crash-cluster soak
  (`:107` / 5012 / 8795, still running), year-run-save-strategy
  (`:111` / 5011 / 8797, still running), manager-office-ensure DF
  (`:98`).
- DF copy: `/home/mikey/urist/scratch/year-run-336/df`
- Daemon state dir: `/home/mikey/urist/scratch/year-run-336/state`
  (NOT /tmp). `df_dir` set to the scratch DF copy in config.json.
- Poller parked (all intervals 86400); `advance_clock` runs one
  `poll_once()` after the re-pause (merged `600b955`), so the
  journal should feed during the run — verify live.
- No other M1 driver running at start (checked 2026-12-06 ~15:37 PT).
- Stack recorded: `/home/mikey/urist/scratch/year-run-336/stack.json`
  (daemon 3754188, DF 3754082, Xvfb 3754069) via
  `teardown_scratch.py record`. Bringup's own copy also at
  `proof/year-run-336/stack.json`.

## Scenario / vehicle

- S0 anchor, registry `ready`, start save `region2-00125-04-01-clean`
  (verified via `year_run_matrix` 2026-12-06: S1–S5 still
  `blocked-no-start-save`, as scoped).
- M1 driver, Free Pi `deepseek-v4.1-flash-1017`, `--window 150`,
  `--quicksave-every-days 7.0` (default).
- Run log: `logs/m1-year-run-336.jsonl` (worktree).
- Driver invocation:
  `scripts/m1_driver.py --days 336 --provider freepi --model
  deepseek-v4.1-flash-1017 --quicksave-every-days 7.0 --window 150
  --daemon-url http://127.0.0.1:8790 --state-dir
  /home/mikey/urist/scratch/year-run-336/state --out
  logs/m1-year-run-336.jsonl`

## Resume point

- RUNNING since 2026-12-06 ~15:42 PT (driver pid 3757258).
  `run_start`: days 336.0, start_tick 101323, date 125-04-01.
- On every driver restart: `--resume logs/m1-year-run-336.jsonl`
  (same log, original `run_start`, `days_planned` 336). Never a
  fresh log for this run.

## Pace

- Pilot-measured floor: **152.7 s / covered game day**
  (~14.3 h for 336 days covered, ~15.4 h planned basis).
  Pace decays as the fort grows — treat as a floor, not a promise.
- Early pace (first ~3 min wall): 101323 → 103266 (1943 ticks,
  ~1.6 days) — long action waits, not yet representative.
- Re-measure at day ~100 and re-forecast here.
- Pilot decision density: ~2.2 ticks/day (~750 model calls total).

## Log

- 2026-12-06 ~15:37 PT: branch `track/year-run-336` created from
  `cfe1ff7`, worktree `/home/mikey/urist-worktrees/year-run-336`.
  Registry checked (S0 ready). `proof/year-run-336/bringup.py`
  written (adapted from the save-strategy track's bringup:
  `:105` / 5005 / 8790, scratch dirs under
  `/home/mikey/urist/scratch/year-run-336/`).
- 2026-12-06 ~15:40 PT: BRINGUP-OK. DF copy fresh from main DF
  (7 GB), 4 inherited save dirs pruned, pristine save restored,
  loaded 125-04-01 tick 101323 paused True, focus
  dwarfmode/Default. Daemon 8790 healthy, DF 0.47.05 / DFHack
  0.47.05-r8, `df_reachable: true`. Bringup's `citizens=None
  drink=None` was a collect key-naming artifact — daemon snapshot
  verified live: **7 citizens, drink 38, food 32** (matches pilot).
- 2026-12-06 ~15:42 PT: driver started (pid 3757258). Free Pi
  HEALTHY — model calls succeeding (tick 3: designate_gather ok,
  queue_job make_barrel x2 ok; build_workshop failed "site not
  free: stale building occupancy" — game state, not provider).
  Tick 4 snapshot at 103266, date 125-04-03.
- 2026-12-06 ~15:52 PT: run healthy at tick 115639, date 125-04-13
  (~12.7 days covered in ~10 min wall, ~47 s/day early pace —
  long waits, not representative; re-forecast at day ~100).
  0 model failures, Free Pi healthy. First periodic quicksave
  fired tick 114599 verdict ok, dated backup
  `region2-00125-04-01-00125-04-12` verified ON DISK.
  Journal FEEDING (unlike the pilot): 100 rows, 69 during the run
  (job_completed 43, unit_death 15, new_arrival 7, dwarf_distress
  2, report 2). All 7 citizens alive (1 idle, 0 wounded); the 15
  unit_death rows are non-citizens (animals 25 -> 17, cavern
  wildlife). Drink 32 (38 at start, 5 brews queued/in progress),
  food 52. NOTE: background `sleep` monitor was SIGTERMed when the
  turn ended — long background waits do not survive turn end;
  monitoring continues via per-check-in foreground polls.
