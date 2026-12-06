# STATE — events-journal-parked-poller

## Branch / base
- Branch: `track/events-journal-parked-poller`, worktree
  `/home/mikey/urist-worktrees/events-journal-parked-poller`
- Base: `origin/main` 4394e60 (build-workshop-tick-budget merged
  35ea786 + HANDOVER).
- No merge by this track; coordinator gates and merges. No
  deploy, no live daemon touch (live S2: 8766 / RPC 5000).

## Task (brief: hidden_files/events-journal-parked-poller-brief.md)
The year-tier scoping track (`c6d96b4`) named a load-bearing gap
for the full 336-day S0 year run: the events journal is starved
by the parked poller. The pilot run's journal held 31 rows, all
baseline, so a siege milestone would be undetectable from the
journal. Diagnose where milestone events are lost, fix at the
diagnosed layer so milestones land in the journal during
driver/M1 runs, respecting pause ownership (no unparking that
reintroduces the race the poller fix `c9af8c4` closed).
Live-verify on scratch with a driver run long enough to observe
at least one real milestone event class end to end, plus a
negative control.

## Diagnosis (measured, not inferred)

### 1. Nothing collects during a driver run — the poller is the only collector, and it is parked
- `EventPoller._run` calls `poll_once()` once at start, then
  sleeps `paused_interval`/`fast_interval` — 86400 s in the
  pilot's daemon config (the m1-day-live-proof preflight
  starvation workaround: a ~37 s full collect holding `rpc_lock`
  starved the driver's `/v1/pause` preflight read).
- The driver never runs a planner tick: it drives the game via
  `/v1/actions/*` + `/v1/control/advance-clock` (+ tasks), so
  `Daemon._planner_tick` and its `_post_tick_sample` (the one
  `poll_once` per action tick) never run during a driver run.
- The `/v1/snapshot` fresh-collect path never calls
  `detector.detect(state)` — it only passes the detector to the
  assembler for attention rendering.
- Net: during 8+ days of pilot play, `poll_once` ran exactly
  once (daemon start). The journal's 31 rows are exactly that
  one poll's output: `daemon_started` + 30 baseline
  `new_arrival` (wildlife/visitor/livestock present at load,
  all tick 101323, `at_baseline: true`).

### 2. The watcher log is NOT the bottleneck for eventful classes — it kept appending
- After the pilot, the restart daemon (correct `df_dir`) drained
  the scratch DF copy's `dfh-events.jsonl` (49,980 raw records,
  spanning years 125, 238-245, 306, 332-337, 677, 1050-1053 —
  the copied main install's whole history): the pilot state
  dir's `events.jsonl` grew 31 -> **42,684 rows**
  (`job_completed` 16,491, `report` 21,838, `unit_death` 4,299,
  `new_arrival` 42, `hostile_spawn` 5, `invasion` 3, `save` 2,
  `daemon_*` 4; drain offset 4,754,545).
- So the game-side watcher records everything while the game
  runs; the loss is purely that nobody drains it (and nobody
  diffs) during the run. The diff classes (`citizen_new`,
  `threat`, `season_change`, `year`, `strange_mood`,
  `citizen_gone`, `stock_low`, `dwarf_distress`) exist NOWHERE
  for the pilot window — they only exist if a collect is diffed.

### 3. The replay that followed PROVES the journal has no fort-identity defence
- Pilot 7-day window [101323, 120760]: 2,700 journal rows
  in-window, only 245 of them year 125 — **2,455 rows are other
  forts'** (years 239-243, 306, 332-337, 677, 1050-1053).
- Full year-run window [101323, 504523] (336 days = 403,200
  ticks, i.e. the whole tick range): **31,858 rows in-window,
  including `invasion` x2 and `hostile_spawn` x3 from other
  forts** — a year run scored against this journal would
  hallucinate "first siege/ambush". The tick-window filter
  (`_read_events_in_window`) cannot protect a 336-day run.
- Root cause of the replay: the pilot daemon saved drain offset
  0 against a NONEXISTENT watcher file (`df_dir: ""` defaulted
  to the worktree's `third_party/df_47_05`); the restart daemon
  resumed from 0 against the REAL file. An offset is meaningless
  without the file it belongs to. The M7 accounting defence
  (unseeded -> corroborate-only) protects the tallies, not the
  journal — the journal publishes replayed rows regardless.
- Scoring needs, from `year_tier.py` (not the brief's
  paraphrase): `first migrant wave` <- `citizen_new` (journal)
  or log citizen counts; `first siege/ambush` <- `invasion`, or
  3+ distinct `threat`/`hostile_spawn` in one season (journal
  ONLY, no log fallback); `first winter survived` <-
  `season_change` winter->spring/`year` (journal) or log dates;
  `first mood resolved` <- run-log snapshots, NOT the journal.
  "First artifact" is explicitly undetectable (no artifact event
  exists) and "first trade"/"first caravan traded" likewise —
  out of scope. `scoring.py` also reads `citizen_new` /
  `citizen_gone` / `unit_death` from the journal for its
  evidence counts.

## Fix (two parts, both in the collection/journaling path; no scoring, diary, or poller-ownership change)

### A. Advance-clock post-pause poller sample (`server/routes_events.py`)
- In `advance_clock`, after the re-pause and the `tick_after`
  read, still under `rpc_lock`, call `ctx.daemon.poller.
  poll_once()` best-effort (never fails the advance).
- Why this hook: the advance is the one place the game moves
  during a driver run, it ends paused, and the handler already
  owns the pause cycle. `poll_once` never writes the pause flag
  and collects only while paused (its own read-safety rule
  degrades to drain-only if the game is somehow running), so
  this cannot reintroduce the `c9af8c4` race. The poller's lock
  IS the daemon lock (`EventPoller(..., lock=self.lock)`), so
  calling it under `rpc_lock` re-enters the same RLock — no
  lock-order hazard. Cost: one lite fast-sections collect
  (~0.12 s) per advance slice, slow sections every 15th poll.
- Covers per slice: watcher drain (`invasion`, `hostile_spawn`,
  `unit_death`, `job_completed`, `report`) + diff
  (`citizen_new`, `threat`, `citizen_gone`, `season_change`,
  `year`, `strange_mood`, `stock_low`, `dwarf_distress`). Task
  waits are covered at the next advance (watcher log is
  append-only; diffs are edge-triggered on state difference).
  The parked poller's start-time poll still baselines the
  detector, so the first sample diffs against it.

### B. Drain-start offset: bind to the file, start a fresh run at EOF (`events.py`, `daemon.py`)
- `WatcherDrainer._save_offset` now writes the log file's
  identity (`log_dev`/`log_ino`) with the offset; a saved offset
  bound to a different file is not a resume for this file
  (new `saved_drain_offset_for_log`). An unbound offset (old
  format) is trusted — backward compat, so the live daemon's
  first start after deploy resumes exactly as before (zero
  loss: `stop()` never drains past the last poll, the offset is
  the resume point).
- New `drain_start_offset(log, offset, journal)`: saved offset
  for this file -> resume; else if the state dir's journal
  already holds history -> 0 (the M7 offset-lost recovery,
  replay + unseeded corroboration, preserved); else -> current
  EOF of the watch log (fresh state dir: nothing to recover —
  Store/journal are empty, so the replay's completions would be
  corroborate-only anyway — and the replay can only pollute the
  journal with other forts' rows).
- `_accounting_restart_seed` keys its seeded/unseeded decision
  off the same predicate (`drain_replay_expected`): replay
  expected -> unseeded as before; fresh EOF start -> seeded
  (empty seeds are correct: the first drain is a post-start
  delta, so a completion in neither seed is genuinely new).
  This changes `test_fresh_state_dir_no_offset_is_unseeded`
  (it pins the old replay behaviour for a fresh dir — the exact
  behaviour this track changes); `test_no_offset_unseeded_even_
  with_journal_pairs` and `test_corrupt_offset_file_is_unseeded`
  are unchanged (journal present -> replay -> unseeded).
- Residuals (named, not fixed): a bound-mismatch WITH journal
  history still replays (M7 recovery wins over pollution —
  the year run uses a fresh state dir, so it never hits this);
  same-year other-fort rows can still collide in the tick
  window (no fort identity on rows); a same-fort restart whose
  offset file is lost still replays (rare, M7 recovery).

## Rig
- Own scratch DF tree `/home/mikey/urist/scratch/
  events-journal-parked-poller`, display :108, RPC 5008,
  daemon HTTP 8791, state dir `/tmp/events-journal-state`,
  pristine S0 save `region2-00125-04-01` from
  `~/urist/saves-clean/region2-00125-04-01-clean`.
  Live S2 (:99/5000/8766) never touched; other tracks' stacks
  (:102/5002/8787, :103/5003, :106/5006, :107/5007) never touched.
- Bring-up: `proof/events-journal-parked-poller/bringup.py`
  (adapted from the year-tier track's; own ports/display).
- Driver: this worktree's `scripts/m1_driver.py`, model
  DeepSeek V4.1 Flash via **Free Pi** (never the live
  FreeInference key), `--daemon-url http://127.0.0.1:8791
  --state-dir /tmp/events-journal-state`.

## Runs
- **Pre-fix control (base 4394e60, --days 2, 2026-12-06 ~16:26–16:30Z):**
  driver log `proof/events-journal-parked-poller/control-driver.log`;
  run log `logs/m1-*.jsonl` (worktree). `run_start` tick 101323,
  `run_end` tick 103909 ("day complete", end_tick 103723),
  17 actions, 0 idle ticks, 5 decision ticks; game verified
  PAUSED on exit. Journal: **43,976 rows, ALL with wall-time
  `at` in [1796574228, 1796574231] — a 3 s window at daemon
  start — zero rows journaled during the run**; drain offset
  frozen at 4,897,663. In-window [101323, 103909]: 294 rows,
  all replayed stale rows (only 104 year 125; 97 year 241, 22
  year 332, ...). Watcher log grew 51,427 -> 51,442 lines (+15
  records) during the run, undrained. Control reproduces the
  pilot finding on a fresh stack AND shows the replay: the
  daemon-start poll alone journaled 43,975 stale rows from the
  copied install's watcher history. (Side observation, not this
  track: the end diary POST timed out.)
- **Post-fix verification (fix 9e52637, --days 7, 2026-12-06
  ~16:35–16:54Z):** driver log
  `proof/events-journal-parked-poller/verify-driver.log`;
  `run_start` tick 101323, `run_end` tick 115250 ("day
  complete", end_tick 109723), 22 actions, 0 idle ticks,
  citizens 7 at end; game verified PAUSED on exit. Bringup
  with the fix, fresh state dir, same pristine save: journal
  at daemon start = **31 rows** (no replay); drain offset
  `{"offset": 4899324, "log_dev": 57, "log_ino": 29629346}`
  (current EOF, identity-bound). Journal grew **31 -> 185**
  over 8 advance slices. Continuation `--days 17` (log
  `verify-cont-driver.log`): tick 115250 -> 116450, then
  ended by itself — Free Pi hourly ceiling (HTTP 429), 5
  model failures in a row, game verified PAUSED; journal
  **185 -> 194**. Total: ticks 101323 -> 116450 (15,127
  ticks, 12.6 game days), journal 31 -> 194, all year 125.
  End-to-end: `new_arrival` tick 102723 (MAGMA_CRAB,
  SPIDER_CAVE_GIANT), `job_completed` tick 101347 (job 81
  Drink2), `unit_death` tick 101529 (unit 5488),
  `dwarf_distress` tick 102723 (Lòr Mebzuthkin, Zulban
  Rithgemesh, wounded), `report` tick 103829 / 107154,
  `job_cancelled` tick 103941, `save` 1. Negative control:
  zero non-125 rows, zero duplicate dedup keys (162 in-run
  rows / 162 distinct keys), no `citizen_new` / `invasion` /
  `threat` / `hostile_spawn` / `season_change` / `year` —
  none fired naturally in 12.6 days; they share the proven
  code paths but are NOT proven. (Side observations: end
  diary POST timed out in both runs; Free Pi ceiling ended
  the continuation.)

## Gates (uniform bar)
- Offline suite, exact AGENTS.md invocation; ruff clean;
  pre-push self-review in SELF-REVIEW.md; STATE.md current.
- Live verification on scratch (see above) + PROOF.md with
  before/after journal row counts per class and per-event
  end-to-end capture (game tick -> journal row).
