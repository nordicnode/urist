# PROOF.md — events-journal-parked-poller

Track: `track/events-journal-parked-poller`, worktree
`/home/mikey/urist-worktrees/events-journal-parked-poller`, base
`4394e60`. Fix commit: `9e52637`.

## Setup (real scratch stack, never the live fort)

- Fort: pristine S0 clean base `region2-00125-04-01`, restored
  from `~/urist/saves-clean/region2-00125-04-01-clean` into the
  scratch DF copy `~/urist/scratch/events-journal-parked-poller/df`,
  loaded with `load-save` on Xvfb `:108`, DFHack RPC **5008**,
  game paused after the load (125-04-01, tick 101323).
- Daemon: this worktree's code, HTTP **8791**, state dir
  `/tmp/events-journal-state`, token auth, planner loop paused,
  poller parked (all intervals 86400 — the m1-day-live-proof
  preflight starvation workaround), display `:108`, `df_dir`
  set to the scratch DF copy (not `""`).
- Driver: this worktree's `scripts/m1_driver.py`, live model
  **deepseek-v4.1-flash-1017 via Free Pi**, `--days 2` (control)
  then `--days 7` (verification), `--window 150`,
  `--daemon-url http://127.0.0.1:8791 --state-dir
  /tmp/events-journal-state`.
- Bring-up: `proof/events-journal-parked-poller/bringup.py`
  (idempotent; `--stop` tears the stack down by cwd/port
  matching).
- The live S2 daemon/fort (8766/5000) were never touched; other
  tracks' scratch stacks were never touched.

## Diagnosis (measured)

### The parked poller is the only collector, and it collects once
- `EventPoller._run` calls `poll_once()` once at start, then
  sleeps its interval (86400 s when parked). The driver never
  runs a planner tick (it drives via `/v1/actions/*` +
  `/v1/control/advance-clock` + tasks), so
  `Daemon._post_tick_sample` never runs during a driver run.
  The `/v1/snapshot` fresh-collect path never calls
  `detector.detect(state)`.
- Year-tier pilot journal: 31 rows, all baseline tick 101323
  (`daemon_started` + 30 `new_arrival`, `at_baseline: true`).

### The watcher log is not the bottleneck — it keeps appending
- Scratch DF copy's `dfh-events.jsonl` at control bringup:
  51,427 lines spanning years 125, 238-245, 306, 332-338, 677,
  1050-1053 (the copied main install's whole history).
- During the 2-day control run it grew 51,427 -> 51,442 (+15
  records), undrained.

### The replay has no fort-identity defence (measured on the pilot journal)
- Pilot state dir `/tmp/year-tier-state/events.jsonl` after the
  restart daemon's first drain: 42,684 rows (was 31 at pilot
  end). Pilot 7-day window [101323, 120760]: 2,700 rows
  in-window, only 245 year 125 — 2,455 other forts'.
- Full year-run window [101323, 504523] (336 days = 403,200
  ticks, the whole tick range): 31,858 rows in-window,
  including `invasion` x2 and `hostile_spawn` x3 from other
  forts. A year run scored against that journal would
  hallucinate "first siege/ambush": the tick-window filter
  cannot protect a 336-day run.
- Root cause: the pilot daemon saved drain offset 0 against a
  nonexistent watcher file (`df_dir: ""`); the restart daemon
  resumed from 0 against the real file. An offset is meaningless
  without the file it belongs to.

### Scoring needs (from `year_tier.py`, not the brief's paraphrase)
- `first migrant wave` <- `citizen_new` (journal) or log citizen
  counts; `first siege/ambush` <- `invasion`, or 3+ distinct
  `threat`/`hostile_spawn` in one season (journal ONLY, no log
  fallback); `first winter survived` <- `season_change`
  winter->spring/`year` (journal) or log dates; `first mood
  resolved` <- run-log snapshots, NOT the journal. "First
  artifact" is explicitly undetectable (no artifact event
  exists); "first trade" / "first caravan traded" likewise.
  `scoring.py` also reads `citizen_new` / `citizen_gone` /
  `unit_death` from the journal for its evidence counts.

## The fix (collection/journaling path only)

1. **Advance-clock poller sample** (`server/routes_events.py`):
   `advance_clock` runs one `poller.poll_once()` after the
   re-pause and the `tick_after` read, still under `rpc_lock`,
   best-effort. `poll_once` never writes the pause flag and
   collects only while paused (degrades to drain-only if the
   game is somehow running), and the poller's lock IS the daemon
   lock — so this cannot reintroduce the `c9af8c4`
   pause-ownership race. Cost: one lite fast-sections collect
   (~0.12 s) per advance slice.
2. **Drain-start offset** (`events.py`, `daemon.py`): the saved
   offset binds to the log file (`log_dev`/`log_ino`); an offset
   bound to a different file is not a resume for this file. A
   fresh state dir starts the drain at the log's current end;
   a reused state dir keeps the M7 offset-lost replay. The
   accounting seed keys off the same predicate
   (`drain_replay_expected`).

## Pre-fix control run (base code, --days 2)

- Driver log: `proof/events-journal-parked-poller/
  control-driver.log`. `run_start` tick 101323, `run_end` tick
  103909 ("day complete", end_tick 103723), 17 actions, 0 idle
  ticks, 5 decision ticks; game verified PAUSED on exit.
- Journal: **43,976 rows, ALL with wall-time `at` in
  [1796574228, 1796574231] — a 3 s window at daemon start —
  zero rows journaled during the run**; drain offset frozen at
  4,897,663. In-window [101323, 103909]: 294 rows, all replayed
  stale rows (only 104 year 125; 97 year 241, 22 year 332, ...).
  The daemon-start poll alone journaled 43,975 stale rows from
  the copied install's watcher history.
- (Side observation, not this track: the end diary POST timed
  out.)

## Post-fix verification run (--days 7 + --days 17 continuation)

- Verification driver log: `proof/events-journal-parked-poller/
  verify-driver.log` (harness commit `9e52637`); continuation
  log: `proof/events-journal-parked-poller/
  verify-cont-driver.log`.
- Bringup with the fix, fresh state dir, same pristine save:
  **journal at daemon start = 31 rows** (`daemon_started` +
  30 baseline `new_arrival`, all tick 101323) — the replay is
  gone. Drain offset saved as
  `{"offset": 4899324, "log_dev": 57, "log_ino": 29629346}`:
  current EOF of the watcher log, bound to that file's identity.
- Verification run: `run_start` tick 101323, `run_end` tick
  115250 ("day complete", end_tick 109723), 22 actions, 0 idle
  ticks, citizens 7 at end, game verified PAUSED on exit.
  Journal grew **31 -> 185 rows** over the run (8 advance
  slices, each sampled once by the poller).
- Continuation run: tick 115250 -> 116450, then ended by
  itself — Free Pi hit its hourly ceiling (HTTP 429
  `hourly_ceiling`), 5 model failures in a row, driver
  `run_end` "model failed 5 ticks in a row", game verified
  PAUSED. A 429 is a hard stop for that provider; no retry, no
  route-around. Journal grew 185 -> **194 rows**.
- Total coverage: ticks 101323 -> 116450 (15,127 ticks, 12.6
  game days, 125-04-01 -> 125-04-14), journal **31 -> 194**.
  By type (final): `daemon_started` 1, `new_arrival` 52 (30
  baseline + 22 in-run), `job_completed` 110, `unit_death` 22,
  `dwarf_distress` 2, `report` 5, `job_cancelled` 1, `save` 1.
  In-window [101323, 116450]: 192 rows, **all year 125**.
- End-to-end capture (game tick -> journal row, all
  `at_baseline: false`, wall times spread across the run, not
  one burst):
  - `new_arrival` tick 102723: MAGMA_CRAB (unit 5514) and
    SPIDER_CAVE_GIANT (unit 5515) arrive — diff path.
  - `job_completed` tick 101347: job 81 `Drink2`, worker 5412
    — watcher drain path, 24 ticks into the run.
  - `unit_death` tick 101529: unit 5488 (baseline wildlife) —
    watcher drain path.
  - `dwarf_distress` tick 102723: Lòr Mebzuthkin and Zulban
    Rithgemesh, "1 wound(s)" — diff path.
  - `report` tick 103829: "square." (`CANCEL_JOB`); tick
    107154: "There is nothing to catch in the eastern
    swamps." — watcher drain path.
  - `job_cancelled` tick 103941: Äs Oslanlumash cancels Carve
    Upward Staircase — diff path.
  - `save` 1: the quicksave at run end.
- Negative control: **zero rows from any other year/fort**
  (in-window by year: {125: 192}; the 2 rows outside the
  window are `daemon_started` and `save`, which carry no tick
  or year); **zero duplicate rows** (162 in-run rows, 162
  distinct dedup keys, max dup 1); no phantom rows for events
  that did not happen — no `citizen_new`, no `invasion` /
  `threat` / `hostile_spawn`, no `season_change` / `year`.
- Honest scope: the classes proven end to end are the six
  above (watcher: `job_completed`, `unit_death`, `report`;
  diff: `new_arrival`, `dwarf_distress`, `job_cancelled`) plus
  `save`. The year-milestone classes did NOT fire naturally in
  the 12.6-day window — no migrant wave (`citizen_new`), no
  siege (`invasion`/`threat`/`hostile_spawn`), no season change
  (84-day season). They share the exact code paths proven
  here (`citizen_new` is emitted by the same `_diff_units`
  loop as `new_arrival`; `invasion`/`hostile_spawn` come from
  the same watcher drain as `job_completed`/`unit_death`), so
  the gap is opportunity, not mechanism — but they are NOT
  proven until a season-length run observes one. The
  continuation was cut short by the Free Pi hourly ceiling,
  not by choice.
- Before/after, same stack shape (fresh state dir, pristine
  save, parked poller):
  - Before (base code, --days 2): journal 43,976 rows at
    daemon start (43,975 stale replay rows), **0 rows added
    during the run**, drain offset frozen.
  - After (fix, --days 7 + continuation): journal 31 rows at
    daemon start (0 stale rows), **163 rows added during the
    run**, drain offset advancing per slice with its file
    identity bound.
- (Side observations, not this track: the end diary POST timed
  out in both runs; Free Pi's hourly ceiling ended the
  continuation run.)

## Gate

- New tests: `tests/test_events_journal_parked_poller.py`,
  24 passed (run in the worktree on Mikey's machine).
- Offline suite, exact AGENTS.md invocation:
  **7066 passed, 2 skipped, 13 deselected, 1521 subtests
  passed in 234.95s** (log:
  `proof/events-journal-parked-poller/suite.log`).
- Ruff on all five changed files: clean.
- Self-review: `SELF-REVIEW.md`.
