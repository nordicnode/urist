# STATE.md — year-tier-scoping

Track: `track/year-tier-scoping`, worktree
`/home/mikey/urist-worktrees/year-tier-scoping`, base `8231629`
(just merged: farm-plan-fallow-why-biome).
Status: **DONE — scope final, pilot measured, branch ready for gate.**

## What this track owes

The year tier is pure logic only (`src/dfagent_harness/year_tier.py`,
merged `2446534`): config, run matrix, wall-clock estimate, validity,
milestones, scoring, manifest, report. Owed: proving it live — a real
336-in-game-day run, driven end to end and scored by the year-tier
scorer. This track scopes that run (STATE.md + scoping note) and runs
a short pilot to measure the real pace; it does NOT launch the full
336-day run (that is a follow-up track with its own scheduling
decision). It does NOT prove the season tier.

## Recommendation (final)

- **"Year-tier proven" = ONE full 336-day run on the anchor S0**,
  M1 driver, Free Pi deepseek-v4.1-flash-1017, scored by
  `score_year_run`, valid per `year_validity`. Full 6-scenario
  matrix OUT of the first proof (S1–S5 have no registered start
  save; 6 runs serial ≈ 4 days).
- **Measured pilot pace: 152.7 s per covered game day** (1158.6 s
  for 7.59 days) → **one 336-day run ≈ 14–16 h** at pilot pace
  (floor, not promise — pace decays as the fort grows).
  The 97 s/day estimate is stale (~60% slow).
- **Driving route: M1 driver**, not the daemon loop.
- Full scope: `proof/year-tier-scoping/SCOPE.md`. Live proof:
  `proof/year-tier-scoping/PROOF.md`.

## Facts verified (2026-12-06, from the repo at base + live pilot)

- A year is 336 in-game days (12 x 28). `YEAR_DAYS = 336`,
  `YEAR_TICKS = 403200`, `YEAR_DECISION_TICKS = 2688`
  (8 decision ticks/day, 150 ticks per decision tick).
- Day tier DONE per the module docstring: live6, 9/10 valid, mean v1 89.9.
  (Day-tier precedent: 10 repeats on the anchor scenario.) Note:
  the 9 scored S0 day runs in `docs/LEADERBOARD.md` average 87.4,
  exactly 89.9 − 2.5 (the 2026-11-29 re-score correction) — the
  docstring mean is pre-correction; the precedent's shape is what
  this scope mirrors.
- Scenario registry (`scenarios/scenarios.json`, all verified=true now):
  S0 has a registered start save (`region2-00125-04-01-clean`); S1–S5
  are verified (gen 1 + gen 2 agree) but the registry records NO `save`
  field for any of them — so `year_run_matrix` reports S1–S5
  `blocked-no-start-save`. The gen saves exist on disk under
  `~/urist/scenario-saves/S<N>/gen1-region…` / `gen2-…` (per the
  verification notes), but they are not registered as start saves.
  The year_tier.py docstring is stale on S3–S5 (says unverified;
  they were verified 2026-11-29 / 2026-12-05).
- No `season_tier.py` exists in the repo at this base — the season
  tier's "pure logic" lives in a parallel track worktree, not merged.
  year_tier.py mirrors its mood detector line for line.
- The driver has NO `--resume` flag (the usage line mentions it;
  argparse does not define it). A restarted driver writes a fresh
  `run_start` record; `parse_run_log` takes the LAST `run_start`'s
  `days_planned` / `start_tick`. A year run split across driver
  restarts therefore cannot be scored as one 336-day run from a
  single log as-is — this is the main resume gap, confirmed live
  by the pilot's continuation run (fort continues, log splits).
- The driver does NO periodic quicksave: only an exit quicksave on
  rc 0 (`m1_driver.py` main finally-block). A DF crash mid-run loses
  in-memory progress back to the last save. DF crash count is >= 9
  historically.
- Wall-clock honesty: the 97 s/day figure in `year_tier.py` /
  `docs/EVALUATION.md` comes from ONE measured 1-day run
  (log m1-20261127-071025.jsonl, 07:10:26–07:12:03). **Pilot
  measured 152.7 s per covered game day** — schedule on that,
  re-measured mid-run; treat 14–16 h per year run as a floor.
- Driver route: `scripts/m1_driver.py`, defaults `--days 1`,
  `--window 150`, `--provider freepi`, `--model deepseek-v4.1-flash`
  (freepi.py maps that id to `deepseek-v4.1-flash-1017`).
  M1 precedent model: deepseek-v4.1-flash-1017 via Free Pi.
  Free Pi JWT present on the machine; FreeInference key present
  but NOT used for scratch LLM ticks (single-consumer rule:
  the live fort decides on it).
- Live S2 daemon/fort (8766/5000) never touched. Scratch stack for
  this track: Xvfb :105, DF RPC 5005, daemon 8790, state dir
  `/tmp/year-tier-state`, DF copy
  `~/urist/scratch/year-tier-scoping/df`. (:102/5002/8787 is
  build-workshop-timeout's live scratch stack; :103 has a stale
  X socket.) Bring-up: `proof/year-tier-scoping/bringup.py`.

## Pilot (DONE — measured 2026-12-06)

- 7 in-game days on the anchor (S0 clean base), same driver/model/
  provider as the planned full run: `--days 7 --window 150 --model
  deepseek-v4.1-flash-1017 --provider freepi`, daemon 8790,
  state dir /tmp/year-tier-state, log
  `logs/m1-year-pilot.jsonl` (gitignored, as all M1 logs).
- **1158.6 s wall, 101323 → 110427 (7.59 game days), 152.7 s/day,
  17 decision ticks, 16 model calls (mean 58.2 s, max 134.9 s;
  288,018 prompt / 50,578 completion tokens), 1 model failure
  (recovered), 44 actions, 0 idle ticks. End: 7 citizens, drink
  102 (38 → 102), food 23. Run log 331 KB → ~16 MB/year.**
- Continuation run (`logs/m1-year-pilot-cont.jsonl`, `--days 1`):
  started at tick 110427 = pilot's run_end tick exactly (fort
  continues, log splits); one farm-task wait moved the clock
  110427 → 120734 (8.6 days); ended 125-04-17, drink 102, food 25.
- **Quicksave found broken, fixed in setup:** exit quicksaves
  silently did nothing (journal.db `QUICKSAVE FAILED: save dir
  unknown` x3; status still reported `done`). Root cause: daemon
  config `df_dir: ""` defaulted to the worktree's nonexistent
  `third_party/df_47_05`. Fixed by pointing df_dir at the scratch
  DF copy + daemon-only restart; verified: 9.7 s quicksave,
  world.sav mtime advanced, dated backup
  `region2-00125-04-01-00125-04-17` in the scratch save dir.
  `bringup.py` now sets df_dir correctly from the start.
- Year guards on real logs: `year_validity` → unclassified
  ("not a year run: days_planned is 7.0, want 336");
  `score_year_run` raises ValueError — as designed.
- Events journal recorded NOTHING during the run (31 rows, all
  baseline tick 101323) with the poller parked — siege milestone
  undetectable from the journal; migrant wave falls back to
  citizen counts. Open for the full-run track.

## Open gaps (for the follow-up full-run track)

1. Driver has no resume: split logs can't be scored as one year run.
2. No periodic quicksave in the driver; exit quicksave's status
   field reports `done` while the journal holds the failure —
   verify saves on disk / in journal.db, never from status alone.
3. Events journal starved by the parked poller: siege milestone
   undetectable, migrant wave on citizen counts only.
4. S1–S5 no registered start save: full matrix not runnable.
5. 97 s/day estimate stale; schedule on the measured ~153 s/day,
   re-measured mid-run.
6. Long action waits advance the fort by days with no model
   decisions in between (continuation run: 8.6 days in one wait).
7. `run_end` reason hardcoded "day complete" for every tier (known,
   recorded in year_tier.py; tier proven by days_planned + end tick).
8. year_tier.py docstring stale on S3–S5 verification status and
   on the day-tier mean (89.9 pre-correction; 87.4 post-correction).

## Log

- 2026-12-06 ~00:00 PT: track started; worktree created at 8231629;
  registry + driver + year_tier.py read; scratch stack bring-up
  written (`proof/year-tier-scoping/bringup.py`).
- 2026-12-06 ~00:30 PT: scratch stack up (:105/5005/8790); pilot
  launched (7 d, Free Pi deepseek-v4.1-flash-1017); offline suite
  started in parallel.
- 2026-12-06 ~00:45 PT: offline suite green — 6919 passed,
  2 skipped, 13 deselected, 1510 subtests passed in 210.70 s.
- 2026-12-06 ~00:55 PT: pilot finished (19.3 min, 7.59 days,
  drink 102); continuation run proved fort-resume + log-split.
- 2026-12-06 ~01:10 PT: quicksave found silently broken
  (df_dir "" → nonexistent worktree path); fixed in setup and
  verified live (9.7 s, world.sav + dated backup landed).
- 2026-12-06 ~01:20 PT: SCOPE.md + PROOF.md final; branch ready
  for gate. Scratch stack torn down after verification.
