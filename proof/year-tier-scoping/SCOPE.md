# Year-tier scoping note

Track: `track/year-tier-scoping`, base `8231629`.
Date: 2026-12-06. Status: FINAL — pilot measured, scope recommended.

## 1. What counts as "year-tier proven"?

**Recommendation: anchor-only first. "Year-tier proven" = ONE full
336-day run on the anchor scenario S0, driven end to end by the M1
driver, scored by `year_tier.score_year_run`, valid per
`year_validity`, with its year manifest (`build_year_manifest`) and
year report (`format_year_summary`) on file.**

The full 6-scenario matrix (6 runs x 1 repeat) is OUT of the first
proof, for two independent reasons:

- **It is not runnable as-is.** `year_run_matrix` on the current
  registry reports S1–S5 `blocked-no-start-save`: all five are
  verified (gen 1 + gen 2 agree) but the registry records no `save`
  field for any of them. The gen saves exist on disk
  (`scenario-saves/S<N>/gen1-region…` / `gen2-…`) but are not
  registered, so the runner cannot restore them. Making the matrix
  runnable is a registry-only change (record each gen1 save as the
  scenario's start save) plus a restore check per scenario — real
  follow-up work, not part of proving the tier.
- **Cost.** At the pilot-measured pace (§3), one year run is
  ~14–16 h of serial machine time; six runs serial is ~4 days, on
  a machine that also runs the live S2 fort and other tracks'
  scratch stacks. The day-tier precedent is anchor-first too: 10
  repeats on S0, tight confidence where it is cheap, and the
  matrix only at longer tiers.

Cost of each option, at the measured pilot pace of ~153 s per
covered game day (§3):

| Option | Runs | Serial wall (driver pace) |
|---|---|---|
| Anchor-only (recommended) | 1 x 336 d | ~14–16 h |
| Full matrix | 6 x 336 d | ~86–96 h (~4 days) |
| Day-tier style (10x anchor) | 10 x 336 d | ~6 days — not proposed; one valid anchor run proves the tier, repeats buy confidence the tier does not need yet |

The tier's purpose (EVALUATION.md) is migrants, the first siege
season, and winter — all observable in a single S0 year. A second
anchor repeat, or the matrix, is a confidence upgrade for later,
not part of "proven".

Validity, per `year_validity` (verified live against the pilot
logs, §3): `days_planned` must be exactly 336 (a log whose
`days_planned` is not 336 is not a year run at all — the pilot's
7-day log returns `unclassified: not a year run: days_planned is
7.0, want 336`, and `score_year_run` raises `ValueError` on it,
as designed); valid if it reached its planned duration or the
fort died by game causes; discarded only for infrastructure.
The driver logs `run_end` reason "day complete" for EVERY tier
(hardcoded — the pilot's run_end says exactly that) — the tier
is proven by `days_planned` + end tick, not the reason string.
(Fixing the reason string is a coordinator change already
specified in the season tier's wiring list; this track does not
duplicate it.)

Note on the day-tier precedent numbers: the year-tier module
docstring says the day tier is "live6, 9/10 valid, mean v1 89.9".
The 9 scored S0 day runs in `docs/LEADERBOARD.md` average 87.4,
not 89.9 — exactly 89.9 − 2.5, the 2026-11-29 re-score correction
(GLM P4: every v1 re-scored −2.5). The docstring number is
pre-correction; the precedent's *shape* (anchor, repeats, scored
manifests in `logs/`) is what this scope mirrors, not the stale
mean. No code change in this track for that; the coordinator may
refresh the docstring when the year tier merges.

## 2. Driving route

**Recommendation: the M1 driver (`scripts/m1_driver.py`), NOT the
live daemon loop.**

- The driver is the established run vehicle (every M1 / day-tier
  run used it), it owns the run log the scorer reads, and its
  preflight guards (game paused, drink >= 10, citizens > 0,
  daemon loop paused) are the run's safety net. The pilot's
  preflight passed first time on the parked-poller stack.
- The daemon loop is far slower: the module's figure is ~2.5
  decision ticks/min, i.e. 2688 decision ticks ≈ 18 h per year
  run *before* FPS decay — and the daemon loop is the live fort's
  loop; pointing a year run at it would contend with S2. The
  driver's measured pace (§3) beats it and is the established
  vehicle.
- The driver's measured pace is the pilot's number (§3). The
  module's 97 s/day estimate is NOT used for scheduling — the
  pilot measured ~153 s per covered game day, ~60% slower than
  the estimate, and the estimate came from a single 1-day run.

Model/provider: **Free Pi, `deepseek-v4.1-flash-1017`** — the M1
precedent, the model the day tier was proven with. The FreeInference
key was NOT used for scratch LLM ticks (single-consumer rule: the
live fort decides on it while S2 is live). Cost is not the binding
constraint (Free Pi is free; token counts are logged per call in
the run log for the record — pilot: 288,018 prompt / 50,578
completion tokens for 7 days).

## 3. Pilot measurement (7 in-game days, anchor S0)

Run: `logs/m1-year-pilot.jsonl`, driver `--days 7 --window 150
--model deepseek-v4.1-flash-1017 --provider freepi`, daemon 8790,
state dir `/tmp/year-tier-state`, scratch stack :105 / RPC 5005.
Fort: pristine S0 clean base, loaded 125-04-01, tick 101323,
drink 38 (preflight-verified), 7 citizens. Analysis:
`proof/year-tier-scoping/analyze_pilot.py` (plus `inspect_logs.py`,
`inspect_cont.py`, `events_summary.py`, `probe_quicksave.py`).

Measured actuals:

- Wall clock: **1158.6 s (19.3 min)** for 7 days planned
  (run_start 07:36:39 UTC → run_end 07:55:57 UTC, 2026-12-06).
  Ticks covered 101323 → 110427 = 9104 ticks = **7.59 game days**
  (overshoot 0.59 d past the planned end — the run ends when the
  tick passes end_tick). **152.7 s per covered game day**,
  165.5 s per planned day. **One 336-day run ≈ 14.3 h**
  (covered basis) / 15.4 h (planned basis) at pilot pace.
- Decision density: **17 decision ticks for 7.59 days ≈ 2.2
  ticks/day, not 8.** Action waits routinely advance 1000+
  ticks per tick early on (tick 1 advanced 1295 ticks); the
  nominal 150-tick clock advance is a small part of the clock
  movement. A 336-day run is therefore ~750 decision ticks /
  ~750 model calls, not 2688 — model latency alone is ~12 h
  of the ~15 h total.
- Model calls: **16 calls, mean latency 58.2 s, max 134.9 s**;
  288,018 prompt / 50,578 completion tokens. **1 model failure**
  (tick 8, "model call returned no text content", consecutive 1)
  — the run continued; a failed call ends the tick, never the run.
- Actions: 44 taken, 0 idle ticks, 27 clock-advance slices.
  Clock rate sustained **~94–99 ticks/s** (the 242–485 readings
  are short-slice calibration noise, not the sustained rate).
- End state: **7 citizens (2 idle, 1 wounded), drink 102
  (38 → 102 — brewing worked), food 23, wood 116, stone 0,
  brewable 0, 1 empty barrel.** Fort alive and drinking.
- Log growth: run log **331,448 B for 7 days → ~16 MB for a
  336-day run** (fine). Daemon `events.jsonl` 12K / 31 rows —
  ALL at the baseline tick 101323, nothing during the run (see
  §4, journal tension). `world.db` 260K → 266K. Diary 4K.
- Year-tier guards on the real log: `year_validity` →
  `unclassified: not a year run: days_planned is 7.0, want 336`;
  `score_year_run` raises `ValueError: not a year run:
  days_planned is 7.0, want 336`. Both as designed.

Why the 97 s/day estimate is wrong for scheduling: it comes from
ONE measured 1-day run (log m1-20261127-071025.jsonl, 07:10:26–
07:12:03). The pilot's number is ~60% slower, and the pace
decays as the fort grows (more dwarves, more items, lower FPS)
— a 7-day pilot on a 7-citizen fort UNDERSTATES the late-year
pace. The full-run plan must budget for decay: re-measure pace
at day ~100 and re-forecast, and treat 14–16 h as a floor, not
a promise.

## 4. Resume / robustness

A 336-day run at the measured pace is a ~15-hour serial job. It
will cross machine sleep, other tracks' work, and possibly a DF
crash. What breaks it, and what survives — all pilot-tested:

- **Driver restart: the FORT survives, the LOG does not.**
  Tested by the continuation run (`logs/m1-year-pilot-cont.jsonl`,
  `--days 1` on the progressed fort): it started at tick 110427,
  exactly the pilot's run_end tick — the fort continued from the
  quicksaved state with no tick lost, drink 102 / food 23 intact.
  But there is NO `--resume` flag (the usage line mentions one;
  argparse does not define it), and every start writes a fresh
  `run_start` record — `parse_run_log` takes the LAST
  `run_start`'s `days_planned` and `start_tick`. A year run split
  across driver restarts therefore produces several logs, none of
  which is a 336-day run by itself, and `score_year_run` (which
  raises unless `days_planned == 336`) cannot score the split as
  one run. **This is the load-bearing gap for the full run.**
  Fixes, in order of preference: (a) a driver resume mode that
  re-opens the existing log and keeps the original `run_start`
  (days_planned 336, original start_tick), extending only the
  end; or (b) a log-merge step that concatenates segment logs
  into one 336-day log the scorer accepts. Either is small, but
  one of them must exist before the full run starts — otherwise
  a crash at day 300 orphans the run.
- **Long action waits run the clock while the driver waits.**
  The continuation run is the proof: one `task:farm` wait moved
  the clock 110427 → 120734 (**8.6 game days in one wait**,
  ~95 ticks/s unpaused); the stale-plan guard then skipped the
  next planned action ("clock moved 110427 -> 120734 while
  task:farm ran"). The "1-day" continuation run covered 8.6
  days in 179 s wall with a single model call. Consequences for
  the year run: the fort can jump days with no model decisions
  in between (decision density ~2/day, §3); the run's end tick
  is routinely overshot (pilot +0.59 d, continuation +7.6 d);
  validity is unaffected (reached planned duration) but the
  model's steering thins out during wait-heavy stretches. The
  full-run track should record decision density, not just days.
- **DF crash / quicksave: FOUND BROKEN, FIXED IN SETUP.**
  Both pilot exit quicksaves silently did nothing: the driver
  printed "quicksave requested (progress persisted)", the
  endpoint returned 200 / status `done`, error None — but no
  save landed (world.sav mtime unchanged, no dated backup).
  Journal.db holds the truth, 3 rows: `QUICKSAVE FAILED: save
  dir unknown — the Lua probe failed and no save dir was ever
  read, so there is no dir to verify a save against; the save
  was not attempted` (both driver exits + the probe).
  Root cause: `bringup.py` wrote `"df_dir": ""` in the daemon
  config (copied from run_repro.py, which never quicksaves), so
  the daemon defaulted df_dir to the worktree's
  `third_party/df_47_05` — nonexistent in a worktree — and
  `_vg36c_resolve_save_dir`'s existence check failed for every
  quicksave. **Fix (setup, in this track):** set `df_dir` to the
  scratch DF copy in config.json, restart the daemon only (DF
  untouched, fort still loaded). **Verified:** the next
  quicksave took 9.7 s, world.sav mtime advanced, and dated
  backup `region2-00125-04-01-00125-04-17` was written in the
  scratch save dir. `bringup.py` now sets df_dir correctly from
  the start, so the full-run stack inherits the fix. Residual
  gap (named, not fixed here): the quicksave status endpoint
  reports `done` / error None while the journal holds the
  failure — the full run must verify saves on disk / in
  journal.db, never from the status field alone.
- **Events journal vs parked poller (tension, unresolved).**
  The pilot's `events.jsonl` recorded NOTHING during the run —
  all 31 rows are the tick-101323 baseline (`new_arrival` x30 +
  `daemon_started`). The poller is parked (all intervals 86400)
  because the default 10 s paused poller starves the driver's
  `/v1/pause` preflight read (m1-day-live-proof). With the
  poller parked, the journal-dependent year detectors see
  nothing: first siege/ambush is undetectable (needs
  `invasion` / `threat` / `hostile_spawn` rows) and the migrant
  wave falls back to the log's citizen counts. The full-run
  track must resolve this — e.g. a slow-but-live poller interval
  that does not starve preflight (the preflight read now has a
  120 s timeout, so a modest interval may work), or accept
  log-path detection only for migrants with no siege detection.
  Until then, a year run's siege milestone cannot be scored from
  the journal.
- **Daemon restarts:** not tested in the pilot (the daemon ran
  the whole pilot). The driver re-reads state from the daemon
  each tick and a failed call/action ends the tick, never the
  run — a daemon restart mid-run is an open test for the
  full-run track, not a known break.
- **Other tracks / the live fort:** the year run needs its OWN
  scratch stack (own display, RPC port, daemon port, state dir)
  for its whole duration — it cannot share the live S2 stack or
  another track's scratch stack, and no other driver may run
  concurrently on Free Pi (429 "concurrent" collisions). The
  pilot's stack (:105 / 5005 / 8790, `/tmp/year-tier-state`,
  DF copy `~/urist/scratch/year-tier-scoping/df`) is the
  template; the full run reuses that shape with a fresh state
  dir. Note the scratch DF copy inherits the main DF's whole
  save dir (old dated backups included) — harmless, but the
  full-run track should prune it or copy clean.

## 5. What the full run track needs (follow-up, not this track)

1. A resume story: driver resume mode or a log-merge step (§4),
   live-verified on scratch before the 336-day run starts.
2. A save strategy: periodic quicksave at a stated interval
   (the driver only quicksaves on clean exit; a DF crash loses
   everything since the last save) — with df_dir set to the
   scratch copy (§4) and verification on disk / in journal.db,
   never from the quicksave status field.
3. The events-journal question (§4): a poller interval that
   feeds the journal without starving preflight, or a stated
   decision to score migrants from citizen counts and leave
   siege undetected.
4. The run itself: one 336-day S0 run, M1 driver, Free Pi
   deepseek-v4.1-flash-1017, own scratch stack, parked poller
   (or the §4.3 interval). Scheduled as its own track — it is a
   ~15 h serial job (pilot pace, floor not promise) that must
   survive interruptions via (1) and (2). Re-measure pace at
   day ~100 and re-forecast.
5. Scoring after the run: `score_year_run` on the run log (+ the
   daemon events journal for the siege/migrant detectors),
   `build_year_manifest`, `format_year_summary`; validity per
   `year_validity`. No v1 redefinition, nothing pushed into the
   snapshot, no invented score — a run that cannot be scored
   honestly says so.
6. Later, separately: register S1–S5 gen1 saves as start saves
   and run the full matrix (6 x 336 d) once the anchor proof
   exists — not part of "year-tier proven".

## Gaps found by this track

1. No driver resume / log-split scoring (§4) — the one gap that
   blocks a resilient full run.
2. No periodic quicksave in the driver; and the exit quicksave
   silently did nothing on a worktree scratch stack until df_dir
   was set correctly (§4 — setup fixed, status-field silence
   named as a residual gap).
3. Events journal starved by the parked poller: siege milestone
   undetectable, migrant wave on citizen counts only (§4).
4. S1–S5 have no registered start save; the matrix is not runnable.
5. The 97 s/day estimate is stale for LLM-driven runs (~153 s/day
   measured); schedule on the pilot's pace, re-measured mid-run.
6. Long action waits advance the fort by days with no model
   decisions in between (continuation run: 8.6 days in one wait).
7. `run_end` reason hardcoded "day complete" (known; tier proven
   by days_planned + end tick; fix already specified in the season
   tier's wiring list).
8. year_tier.py docstring stale on S3–S5 verification status and
   on the day-tier mean (89.9 pre-correction; 87.4 post-correction).
