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

- 2026-12-06 ~15:56 PT: monitor check-in (this agent). Tick 115803,
  date 125-04-13, 12.07 days covered in 13.8 min wall (~68 s/day,
  still early pace). Journal 114 rows. BUT: 2 model failures already
  logged — Free Pi HTTP 429 `hourly_ceiling` at tick_no 6 (15:51) and
  7 (15:54). Last successful model call tick_no 5 (15:47).
- 2026-12-06 ~15:58 PT: tick 115957, 12.20 days, 3rd consecutive
  429 (tick_no 8). No successful model call since 15:47.
- 2026-12-06 ~16:01 PT: DRIVER ENDED. `run_end` tick_no 10, reason
  "model failed 5 ticks in a row", tick 116111, 12.32 days covered.
  Failure sequence: 429 hourly_ceiling x3 (ticks 6-8), then
  `model_mismatch` x2 (ticks 9-10) — Free Pi served
  `deepseek-v4-flash-0731` instead of requested
  `deepseek-v4.1-flash-1017` and the driver rejects the mismatch.
  Game verified PAUSED at exit. Daemon 8790 healthy throughout.
- 2026-12-06 ~16:03 PT: RESUME #1 (pid 3778097), same log
  `--resume logs/m1-year-run-336.jsonl`, all original args.
  Resumed at tick 116111.
- 2026-12-06 ~16:04 PT: RESUMED DRIVER ENDED TOO. `run_end`
  tick_no 15, reason "model failed 5 ticks in a row", tick 117188
  (~13.2 days covered). All 5 failures `model_mismatch`, Free Pi
  still serving `deepseek-v4-flash-0731` for every call. Driver
  dead again; daemon healthy (200). Each failed segment burns
  ~0.9 game days of unguided clock advance, so resumes are NOT
  being retried blindly — next resume after a wait for Free Pi
  routing to recover. Model is NOT being switched (scope pins
  Free Pi deepseek-v4.1-flash-1017; a switch is the coordinator's
  call, not the monitor's).

- 2026-12-06 ~16:19 PT: RESUME #2 (pid 3793090), same log, after a
  ~15 min wait for Free Pi routing to recover.
- 2026-12-06 ~16:20 PT: RESUMED DRIVER ENDED A THIRD TIME. `run_end`
  tick_no 20, reason "model failed 5 ticks in a row", last clock
  tick 118167, date 125-04-15, ~14.07 days covered. All 5 failures
  again `model_mismatch` — Free Pi still serving
  `deepseek-v4-flash-0731` on every call. Totals: 15 model failures,
  0 successful model calls since tick_no 5 (15:47 PT). Three
  segments, three identical ends. This is a persistent provider-side
  condition now (~30 min), not a blip: first 429 hourly_ceiling
  (15:51-15:57), then consistent wrong-model serving from 16:01.
  The served model answers in ~1.9 s (vs ~58 s mean for the right
  model) — looks like a fallback route. Game paused at exit;
  daemon healthy. Next: wait to ~16:45, resume #3; if that fails,
  retry at the 17:00 top of hour. A model switch or mismatch-check
  change is the coordinator's call, not the monitor's.

- 2026-12-06 ~16:45 PT: RESUME #3 (pid 3818059), same log, after a
  ~25 min wait.
- 2026-12-06 ~16:46 PT: RESUMED DRIVER ENDED A FOURTH TIME.
  `run_end` tick_no 25, reason "model failed 5 ticks in a row",
  all 5 `model_mismatch` — Free Pi STILL serving
  `deepseek-v4-flash-0731`, ~55 min after the last successful call
  (tick_no 5, 15:47 PT). Totals: 20 model failures, 4 segments,
  4 identical ends. The 16:00 top-of-hour did NOT clear it, so this
  is not a simple hourly-boundary reset. Game paused at exit;
  daemon healthy. Next: one probe resume ~16:52 (rolling 60-min
  window from the first 429 at 15:51 clears ~16:51); if that fails,
  the run stays parked and the coordinator decides (wait longer vs
  model switch vs mismatch-check change).

- 2026-12-06 ~16:52 PT: RESUME #4 (probe after the rolling 60-min
  window from the first 429 at 15:51 cleared ~16:51).
- 2026-12-06 ~16:53 PT: RESUMED DRIVER ENDED A FIFTH TIME.
  `run_end` tick_no 30, reason "model failed 5 ticks in a row",
  all 5 `model_mismatch` — Free Pi STILL serving
  `deepseek-v4-flash-0731`. Totals: 25 model failures, 5 segments,
  5 identical ends, 0 successful model calls since tick_no 5
  (15:47 PT, over an hour ago). The rolling-hour hypothesis is
  dead too. RUN PARKED: no further blind resumes — each burns
  ~1 game day of unguided clock advance. Log is resumable (same
  `--resume` invocation). Game paused, daemon 8790 healthy, stack
  intact. Next checkpoint: day-100 pace re-measurement is BLOCKED
  until the run moves again. COORDINATOR DECISION NEEDED: wait
  longer for Free Pi routing to recover, switch model (breaks the
  M1-precedent comparability), or change the mismatch handling.
  Monitor's turn ends here; successor re-dispatch with this brief.

## Leg 2 monitor — probe, don't burn days (coordinator decision: WAIT + lightweight probes)

- 2026-12-06 ~16:56 PT: LEG-2 PROBE #1 (no driver resume — minimal
  completion, max_tokens=1, via the repo's FreePiClient, script at
  `/home/mikey/urist/scratch/year-run-336/probe_freepi.py`, run with
  the main checkout venv `/home/mikey/urist/.venv/bin/python` — the
  worktree has no .venv of its own). Result: MISMATCH PERSISTS —
  Free Pi still serving `deepseek-v4-flash-0731` for requested
  `deepseek-v4.1-flash-1017` (response
  `chatcmpl-248cbd67-afca-9268-a3cb-ec21c13f5a18`, 2.94 s latency,
  16 completion tokens — the fast fallback route, same as the
  driver segments). No resume: a blind resume would burn ~1 game
  day of unguided clock advance. Run still parked: log 218 rows,
  tick 120338, date 125-04-17, 15.85/336 days. No driver running.
  Daemon 8790 healthy (`/v1/health` ok, df_reachable true, busy
  false). Next probe ~17:56 PT; stop after ~4 probes / ~4 h
  (~20:56 PT) if the mismatch persists, then report back.

- 2026-12-06 ~17:57 PT: LEG-2 PROBE #2 (~60 min after probe #1,
  same minimal completion). Result: MISMATCH PERSISTS — Free Pi
  still serving `deepseek-v4-flash-0731` for requested
  `deepseek-v4.1-flash-1017` (response
  `chatcmpl-3f9d3eaa-d040-9f16-8618-04c7bb5de4b2`, 1.98 s latency,
  12 completion tokens). No resume. Run still parked (tick
  120338, 15.85/336 days, log unchanged at 218 rows). No driver
  running. Daemon 8790 healthy (ok, df_reachable true, busy
  false). Next probe ~18:57 PT; stop after ~4 probes (~20:56 PT)
  if the mismatch persists, then report back.

- 2026-12-06 ~18:57 PT: LEG-2 PROBE #3 (~60 min after probe #2,
  same minimal completion). Result: MISMATCH PERSISTS — Free Pi
  still serving `deepseek-v4-flash-0731` for requested
  `deepseek-v4.1-flash-1017` (response
  `chatcmpl-b1c537bc-12f4-9f45-ac5a-1a44e8a5ca1e`, 3.31 s latency,
  16 completion tokens). No resume. Run still parked (tick
  120338, 15.85/336 days, log unchanged at 218 rows). No driver
  running. Daemon 8790 healthy (ok, df_reachable true, busy
  false). One probe left in the ~4-probe budget: probe #4
  ~19:57 PT; if it also mismatches, STOP probing and report back
  to the coordinator (needs Mikey's input: switch model vs
  accept served model vs keep waiting).

- 2026-12-06 ~19:57 PT: LEG-2 PROBE #4 (~60 min after probe #3,
  same minimal completion — LAST PROBE IN THE BUDGET). Result:
  MISMATCH PERSISTS — Free Pi still serving
  `deepseek-v4-flash-0731` for requested
  `deepseek-v4.1-flash-1017` (response
  `chatcmpl-b2770db30a0547d9a80c175c`, 2.16 s latency,
  3 completion tokens). No resume. Run still parked (tick
  120338, 15.85/336 days, log unchanged at 218 rows). No driver
  running. Daemon 8790 healthy (ok, df_reachable true, busy
  false).
- 2026-12-06 ~19:57 PT: PROBING STOPPED per the leg-2 brief
  (~4 probes / ~4 hours). Tally: 4 leg-2 probes, all mismatch
  (16:56, 17:57, 18:57, 19:57 PT); 5 driver segments, 25 model
  failures, 0 successful model calls since tick_no 5 at 15:47 PT
  — 4 h 10 min without a correct serve. Free Pi has served
  `deepseek-v4-flash-0731` for every `deepseek-v4.1-flash-1017`
  request since ~16:01 PT. This is a persistent provider-side
  routing condition, not a blip, hourly-boundary, or rolling-
  hour ceiling. RUN REMAINS PARKED: log resumable via the same
  `--resume` invocation, game paused, daemon healthy, stack
  intact. COORDINATOR DECISION NEEDED (needs Mikey's input):
  switch model (breaks M1-precedent comparability), accept the
  served model (defeats the mismatch guard), or keep waiting
  (no further probes scheduled — a successor would need a fresh
  probe budget). Day-100 pace re-measurement still BLOCKED.
  Monitor leg 2 ends here.
- 2026-12-06 ~20:05 PT: FRESH PROBE (Mikey's decision): Free Pi STILL serving `deepseek-v4-flash-0731` for requested `deepseek-v4.1-flash-1017` (response `chatcmpl-b82bf29af9a943c989ff398e`, 2.33 s, 16 tokens) — 5/5 probes now. Mikey's call: ACCEPT the served model and resume. Run log records `model_substitution` (tick_no 30, tick 120338): requested 1017 -> accepted 0731, provider-side substitution, guard unchanged. COMPARABILITY CAVEAT: the M1 day proof used deepseek-v4.1-flash-1017; decisions from tick_no 31 on are deepseek-v4-flash-0731 — cross-model comparability vs the M1 day proof is broken for the resumed segment; day-100 pace and outcome comparisons must note the substitution.
- 2026-12-06 ~20:06 PT: RESUMED after the substitution (driver pid 4002605) with `--model deepseek-v4-flash-0731 --resume logs/m1-year-run-336.jsonl`, all other args original (days 336, window 150, quicksave 7.0, daemon 127.0.0.1:8790). Resume accepted: tick continuity 120338 -> 120338 (gap 0), original run_start stands (101323, 125-04-01, end 504523). Tick 31 model_call SUCCEEDED under 0731 (response `chatcmpl-e5c33281c27741f8834b183b`, 108 completion tokens, 2.77 s) — first successful model call since tick_no 5 at 15:47 PT. Tick 32 completed (labor_toggle + designate_dig, clock advance to 133026, ~26.4 days covered). Run is MOVING again. Day-100 pace re-measurement unblocked — re-forecast at day ~100.
