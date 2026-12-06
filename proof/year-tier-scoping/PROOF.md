# PROOF.md — year-tier scoping (pilot + findings)

Track: `track/year-tier-scoping`, worktree
`/home/mikey/urist-worktrees/year-tier-scoping`, base `8231629`.
Date: 2026-12-06. Status: **scope delivered; pilot measured live;
no production code changed.**

The full recommendation is `proof/year-tier-scoping/SCOPE.md`.
This file is the live evidence behind it.

## Setup (real scratch stack, never the live fort)

- Fort: pristine S0 clean base `region2-00125-04-01`, restored from
  `~/urist/saves-clean/region2-00125-04-01-clean` into the scratch
  DF copy `~/urist/scratch/year-tier-scoping/df`, loaded with
  `load-save` on Xvfb `:105`, DFHack RPC **5005**, game paused
  after the load (125-04-01, tick 101323, drink 38, 7 citizens).
- Daemon: this worktree's code, HTTP **8790**, state dir
  `/tmp/year-tier-state`, token auth, planner loop paused, poller
  parked (all intervals 86400 — the m1-day-live-proof preflight
  starvation workaround), display `:105`.
- Driver: this worktree's `scripts/m1_driver.py`, live model
  **deepseek-v4.1-flash-1017 via Free Pi**, `--days 7 --window 150`,
  `--daemon-url http://127.0.0.1:8790 --state-dir /tmp/year-tier-state`.
- Bring-up: `proof/year-tier-scoping/bringup.py` (idempotent;
  `--stop` tears the stack down by cwd/port matching).
- The live S2 daemon/fort (8766/5000) were never touched; the
  build-workshop-timeout scratch stack (:102/5002/8787) was never
  touched.

## The pilot run (7 in-game days)

- Log: `logs/m1-year-pilot.jsonl` (gitignored, as all M1 logs);
  driver stdout: `proof/year-tier-scoping/pilot-driver.log`.
- `run_start` 2026-12-06T07:36:39Z; `run_end` 07:55:57Z —
  **1158.6 s wall**. `start_tick` 101323, `end_tick` 109723,
  run_end tick **110427** (overshoot 704 ticks past the planned
  end), reason **"day complete"** (hardcoded for every tier, as
  documented). **9104 ticks = 7.59 game days, 125-04-01 → 125-04-09.**
- **152.7 s per covered game day** (165.5 s per planned day) →
  **one 336-day run ≈ 14.3 h / 15.4 h** at pilot pace.
- 17 decision ticks (≈2.2/day, not 8 — action waits advance the
  clock ~1300 ticks on early ticks), 16 model calls, mean latency
  **58.2 s**, max **134.9 s**; **288,018 prompt / 50,578 completion
  tokens**; 1 model failure (tick 8, "model call returned no text
  content", consecutive 1 — recovered, run continued);
  44 actions, **0 idle ticks**; 27 clock-advance slices, sustained
  rate **~94–99 ticks/s**.
- End snapshot: **7 citizens (2 idle, 1 wounded), drink 102
  (38 → 102), food 23, wood 116, stone 0, brewable 0, 1 empty
  barrel.** Fort alive and drinking. Diary written
  (`/tmp/year-tier-state/diary.md`); game verified PAUSED on exit.
- Log growth: run log **331,448 B / 147 records for 7 days → ~16 MB
  for a 336-day run**. `events.jsonl` 12K / 31 rows (all baseline
  tick 101323 — see below). `world.db` 260K → 266K.
- Year guards on the real log (`proof/year-tier-scoping/
  analyze_pilot.py`): `year_validity` → `unclassified: not a year
  run: days_planned is 7.0, want 336`; `score_year_run` raises
  `ValueError: not a year run: days_planned is 7.0, want 336`.
  Both as designed.

## The continuation run (resume path)

- Log: `logs/m1-year-pilot-cont.jsonl`; driver stdout:
  `proof/year-tier-scoping/pilot-cont-driver.log`.
- Started 08:00:33Z at **tick 110427 = the pilot's run_end tick
  exactly**; snapshot 1 reads drink 102 / food 23 — the fort
  continued from the progressed state with no tick lost.
- One `task:farm` wait moved the clock **110427 → 120734 (8.6
  game days)**; the stale-plan guard skipped the next planned
  action ("clock moved 110427 -> 120734 while task:farm ran").
  Run_end tick 120760 (125-04-17), 179 s wall, 1 model call.
  The "1-day" run covered 8.6 days — long waits run the clock at
  ~95 ticks/s while the driver waits.
- The log split: fresh `run_start`, `days_planned` 1.0. A split
  year run cannot be scored as one 336-day run — the resume gap
  (§4 of SCOPE.md).

## The quicksave finding (broken, then fixed in setup)

- Both pilot exit quicksaves silently did nothing: driver printed
  "quicksave requested (progress persisted)", endpoint returned
  200 / status `done`, error None — but world.sav mtime was
  unchanged and no dated backup appeared.
- `journal.db` (`daemon_events`) holds the truth, 3 rows:
  `QUICKSAVE FAILED: save dir unknown — the Lua probe failed and
  no save dir was ever read, so there is no dir to verify a save
  against; the save was not attempted` (both driver exits + the
  probe).
- Root cause: `bringup.py` wrote `"df_dir": ""` in the daemon
  config (copied from run_repro.py, which never quicksaves), so
  the daemon defaulted df_dir to the worktree's
  `third_party/df_47_05` — nonexistent in a worktree — and
  `_vg36c_resolve_save_dir`'s existence check failed for every
  quicksave. (Pointing df_dir at the main DF instead would have
  passed validation against the WRONG fort's save dir — the
  scratch copy is the only correct target.)
- Fix (setup, in this track — `proof/year-tier-scoping/
  restart_daemon.py`, daemon-only restart, DF untouched): set
  `df_dir` to the scratch DF copy in config.json, restart the
  daemon. **Verified live** (`proof/year-tier-scoping/
  probe_quicksave.py`): quicksave took **9.7 s**, world.sav
  mtime advanced (1795756591 → 1796544654), dated backup
  `region2-00125-04-01-00125-04-17` written in the scratch save
  dir. `bringup.py` now sets df_dir correctly from the start.
- Residual gap (named, not fixed here): the quicksave status
  endpoint reports `done` / error None while the journal holds
  the failure — the full run must verify saves on disk / in
  journal.db, never from the status field alone.

## The events-journal finding (tension, unresolved)

- `events.jsonl`: 31 rows, ALL at the baseline tick 101323
  (`new_arrival` x30 + `daemon_started`) — nothing recorded
  during 8+ days of fort activity, with the poller parked.
  The year scorer's journal-dependent detectors (siege:
  `invasion` / `threat` / `hostile_spawn`; migrant wave via
  `citizen_new`) would see nothing; the migrant wave falls back
  to the log's citizen counts. Resolution belongs to the
  full-run track (SCOPE.md §4).

## Gate

- No production code changed. New files are proof/ scripts +
  STATE.md + SCOPE.md + PROOF.md (this file) only.
- Offline suite (exact AGENTS.md invocation, worktree, main venv):
  **6919 passed, 2 skipped, 13 deselected, 1510 subtests passed
  in 210.70 s** (`proof/year-tier-scoping/suite.log`).
- `ruff check` on the new proof scripts: see commit message.
- Self-review: `SELF-REVIEW.md` on the branch (proof-only change;
  no untrusted-input path, no endpoint, no catalog change).
- Run logs are local at
  `/home/mikey/urist-worktrees/year-tier-scoping/logs/m1-year-pilot*.jsonl`
  (gitignored, as all M1 logs); daemon log is
  `proof/year-tier-scoping/daemon.log`; scratch stack torn down
  after verification (`bringup.py --stop`); live S2 untouched.
