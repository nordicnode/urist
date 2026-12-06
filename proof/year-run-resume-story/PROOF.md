# PROOF.md — year-run-resume-story (driver `--resume`)

Track: `track/year-run-resume-story`, worktree
`/home/mikey/urist-worktrees/year-run-resume-story`, base `600b955`.
Date: 2026-12-06. Status: **live verification COMPLETE 2026-12-06 ~11:20 PT.**

The full 336-day S0 year run is a ~15 h serial job; without a resume
story a crash at day 300 orphans it (SCOPE.md §4). This track builds
option (a): a driver resume mode, and proves it live on scratch.

## What was built

- `scripts/m1_driver.py`: `--resume LOG` mode + `load_resume_state()`.
  A resume re-opens the run log and keeps the ORIGINAL `run_start`
  (`days_planned`, original `start_tick`): no second `run_start`, no
  second `start_tick` record, no re-logged run-start wealth/citizens
  (parse_run_log takes the LAST of each, so a re-log would overwrite
  the run's identity). A `run_resume` record marks the boundary
  (prev_last_tick, resume_tick, tick_gap, original start/end ticks).
  Tick continuity is verified live: the resume snapshot's tick must
  be >= the previous segment's last observed tick (a rewind = the
  fort reloaded to an older state → refuse, exit 2). Counters
  continue (tick_no, actions_taken, idle_ticks, diary decisions
  rebuilt from the log's action records), so the decision-log joins
  never collide and the final run_end's counts are cumulative.
  `--days` must match the log (or be omitted); `--out` must name the
  same file (or be omitted). A run that already reached its planned
  end, or whose fort died, cannot be resumed; a killed run (no
  run_end) or a max_ticks end can. Resume pauses the game first (a
  killed driver never runs its exit path, so the game may be left
  unpaused) and verifies the pause before preflight gates as usual.
  The re-grounding text renders on the run's first tick, not tick 1
  of the log. `score_year_run` is untouched: its `days_planned ==
  336` guard still raises on short runs (proven below).
- Usage line fixed: it mentioned `[--resume]` that argparse lacked;
  it now reads `[--resume LOG]`, with a resume paragraph in the
  module docstring.
- `tests/test_m1_driver_resume.py`: 17 tests + 12 malformed-input
  subtests (`load_resume_state` happy/killed/max_ticks/complete/
  fort-dead/malformed table; a synthetic joined 336-day log scores
  as ONE year run while a joined 7-day log still raises; full
  mocked-daemon resume runs incl. rewind/days-mismatch/completed
  refusals with the log byte-identical; 6 `TestMainArgResolution`
  tests pinning `--days`/`--out`/`--resume` resolution in `main()`).
- `proof/year-run-resume-story/bringup.py` (scratch stack, pilot
  shape :105/5005/8790, own DF copy + state dir) and
  `analyze_resume.py` (join verifier: one run_start/start_tick,
  boundary continuity, tick_no monotonicity, counter match,
  decision density, scorer behaviour).

## Setup (real scratch stack, never the live fort)

- Fort: pristine S0 clean base `region2-00125-04-01`, restored from
  `~/urist/saves-clean/region2-00125-04-01-clean` into the scratch
  DF copy `~/urist/scratch/year-run-resume-story/df`, loaded with
  `load-save` on Xvfb `:105`, DFHack RPC **5005**, game paused
  after the load (125-04-01, tick 101323, drink 38, 7 citizens).
- Daemon: this worktree's code, HTTP **8790**, state dir
  `~/urist/scratch/year-run-resume-story/state`, token auth,
  planner loop paused, poller parked (all intervals 86400), display
  `:105`, `df_dir` set to the scratch DF copy (the SCOPE §4
  quicksave fix, inherited from the pilot's bringup).
- Driver: this worktree's `scripts/m1_driver.py`, live model
  **deepseek-v4.1-flash-1017 via Free Pi**, `--days 7 --window 150`,
  `--daemon-url http://127.0.0.1:8790 --state-dir
  ~/urist/scratch/year-run-resume-story/state`.
- The live S2 daemon/fort (8766/5000) were never touched; no other
  track's scratch stack was touched.

## Live verification (scratch only)

### Test A — split a 7-day run, kill the driver, resume, complete it

- Segment 1: `--days 7`, driver PID 2887648. Killed with SIGTERM
  after 3 decision ticks (the day-300-crash simulation: no clean
  exit, no run_end, no quicksave). Log ends mid-tick-4: the tick-4
  snapshot is logged, its model call never ran. 32 records.
  Game found PAUSED after the kill (the kill landed during a model
  call, while paused).
- Segment-1 analysis (`analyze_resume.py`): 1 run_start (days 7.0),
  1 start_tick (101323 → 109723), no run_end, 3 model calls (mean
  latency 9.6 s, max 11.0 s), 9 actions, 0 idle, 0 model failures,
  54,310 prompt / 4,594 completion tokens, wealth_start 5418.
  `score_year_run` raises `ValueError: not a year run:
  days_planned is 7.0, want 336` — the guard intact, and the
  negative-control baseline (a split segment alone is unscorable
  as a year run).
- Segment 2: `--resume <log>` (no --days, no --out), driver PID
  2889467. Resume output: `run_resume` at tick_no 4,
  prev_last_tick 103277, resume_tick **103277, tick_gap 0** — exact
  continuation, no tick lost; `resumed — original start_tick
  101323, end_tick 109723`; preflight OK (drink 33, 7 citizens).
- Free Pi 429 (hard stop, honoured): tick 5's model call failed
  with HTTP 429 `hourly_ceiling` ("Our spare capacity is busy
  right now"). Per the brief the 429 is a hard stop with no retry:
  the driver was killed (PID 2889467) instead of riding its
  5-failure cap through the ceiling. Log at the kill: 0 run_end,
  1 model_failure. The run stays resumable (no run_end).
- Segment 3 (second resume of the same log), driver PID 2916388,
  launched 10:30 PT, 30 min after the first 429: `run_resume` at
  tick_no 6, prev_last_tick 103421, resume_tick **103421, tick_gap
  0**; preflight OK. Tick 7's model call hit the ceiling again —
  HTTP 429 `hourly_ceiling` at 18:33 UTC, 33 min after the first
  (the ceiling is still in effect, not a per-call fluke). Driver
  killed again at once (hard stop, no retry). Log: 0 run_end,
  2 model_failures.
- Segment 4 (third resume), driver PID 2941939, launched 11:01 PT
  (19:01 UTC, just past the hour boundary): `run_resume` at
  tick_no 8, prev_last_tick 103565, resume_tick **103565, tick_gap
  0**; preflight OK. Capacity was back: ticks 9 and 10 decided
  (tick 10 executed a real `designate_gather`, 7 shrubs), no new
  429. The run completed at 19:05:02 UTC: run_end **"day complete"**
  at tick 114964 (end_tick 109723; overshoot 5,241 ticks = 11.37
  game days covered vs 7 planned — the long-wait overshoot, same
  class as the pilot's +0.59 d: a gather/build wait ran the clock).
  Driver exited cleanly (rc 0, game verified PAUSED, quicksave
  requested); the exit quicksave LANDED — world.sav mtime 19:07
  UTC and a new dated backup `region2-00125-04-01-00125-04-12`
  on disk.
- Joined-log analysis (`analyze_resume.py` on the final
  `m1-resume-7d.jsonl`, 77 records): **1 run_start (days 7.0),
  1 start_tick (101323 → 109723), 3 run_resume boundaries, ALL
  continuous, ALL tick_gap 0** (103277→103277, 103421→103421,
  103565→103565); tick_no monotonic, max 11; run_end "day
  complete"; actions_logged 14 == run_end actions_taken 14;
  idle 0 == 0; model_turns 5, model_calls 5 (mean latency 15.3 s,
  max 32.2 s), 2 model_failures (both the 429s), 90,084 prompt /
  9,404 completion tokens; decision density 0.44 turns/day
  (5 turns / 11.37 days — thin, driven by the long waits and the
  ~60 min of 429 waiting; wall 4,197.8 s spans the waits, so the
  369.3 s/game-day figure is wait-inflated, not a pace claim);
  wealth 5418 → 5549, citizens_end 7. `score_year_run` still
  raises `ValueError: not a year run: days_planned is 7.0, want
  336` — the guard intact on the joined log.
- The completed log loads back as already_complete (days 7.0,
  start 101323, end 109723, last 114964, tick_no 11, actions 14,
  idle 0, diary decisions 14) — correctly unresumable now.

### Loader cross-check on the real pilot logs (read-only)

`load_resume_state` on the year-tier pilot's real logs reproduces
SCOPE.md's published numbers exactly: pilot — days 7.0, start
101323, end 109723, last 110427, tick_no 17, actions 44, idle 0,
already_complete True; continuation — days 1.0, start 110427, end
111627, last 120760, tick_no 2, actions 3, already_complete True.
Both correctly unresumable (day complete).

### Test B — 336-day joined log accepted by the scorer

Run on the fort as Test A left it (no restore; start_tick = the
current tick). Segment 1: `--days 336`, driver PID 2953906,
run_start days 336.0, preflight drink 32, 7 citizens. Killed with
SIGTERM after 3 decision ticks (PID 2953906): no run_end,
start_tick **115565 → end_tick 518765** (115565 + 403,200).
Segment 2: `--resume <log> --max-ticks 5`, driver PID 2959941:
`run_resume` at tick_no 4, prev_last_tick 116215, resume_tick
**116215, tick_gap 0**; `resumed — original start_tick 115565,
end_tick 518765`; preflight OK. It ended cleanly at 19:14:14 UTC:
run_end **"max_ticks reached"** (tick_no 6 — the cap is checked at
loop entry, so ticks 4–5 ran, then tick 6 hit the cap); driver
exited, game verified PAUSED, quicksave requested.

Joined-log analysis (`analyze_resume.py` on
`m1-resume-336.jsonl`, 45 records): **1 run_start (days 336.0),
1 start_tick (115565 → 518765), 1 run_resume boundary, gap 0**;
tick_no monotonic, max 6; 12 actions, 0 idle; model_turns 3,
model_calls 3 (mean latency 25.7 s, max 44.8 s), 1 model_failure,
51,971 prompt / 7,528 completion tokens; wealth_start 5549 —
**exactly Test A's wealth_end**, the fort's wealth carried across
runs. Wall 399.4 s.

The decisive call, `score_year_run` on the joined log, **does NOT
raise**: days_planned = 336, days_lasted = 336.0, validity =
**unclassified**, validity_reason = "run_end reason does not
settle valid vs discarded: max_ticks reached" (composite_v1 88.2
computed from the partial run). The guard is intact (it still
raises on the 7-day joined log); the joined 336-day log is
accepted as ONE run with the original start_tick.

Notes on the Test B log shape (pre-existing, not resume-caused):
the max_ticks run_end path skips the end-of-run bookkeeping the
day-complete path does (`m1_driver.py:1956` vs `:1987–1997`) — so
this log carries no wealth_end / citizens_end / diary record, and
the analyzer's counter-match checks report N/A for it (they pass
on Test A, where the day-complete run_end carries the counters).
One model_failure in Test B was a 429 at 19:14:09 UTC on tick 5;
the driver did NOT retry the provider after it — tick 5's
fallback advance ran, then tick 6 hit the max_ticks cap, so no
further model call was made. The hard-stop rule was honoured in
substance: exactly one failed call, no retry, no provider switch,
no credits bought.

### Negative control — the same split WITHOUT the fix

Plain restart, no `--resume`: `--mock --max-ticks 1`, driver PID
2975379, log `m1-control-restart.jsonl` (12 records). It wrote a
**fresh run_start (days 1.0, mock) and a fresh start_tick 116949
→ 118149**, run_end "max_ticks reached", driver exited cleanly.
Concatenating the logs proves the split is unscorable without the
fix — `parse_run_log` takes the LAST run_start, so both joins
raise:
- 7-day joined log + control → `ValueError: not a year run:
  days_planned is 1.0, want 336`
- 336-day joined log + control → same raise, `days_planned is
  1.0, want 336`

The second one is the sharpest proof: even a VALID 336-day joined
log becomes unscorable the moment a plain restart's run_start is
appended. The resume mode — one run_start, original start_tick —
is what makes the join work. (The segment-1 scorer raise in Test
A is the other half of the control: a split segment alone is
unscorable as a year run.)

## Offline suite + ruff

- Full offline suite (exact AGENTS.md invocation), final run on
  the exact pushed code: **7083 passed, 2 skipped, 13 deselected,
  1533 subtests passed in 245.20 s** (2026-12-06 ~11:35 PT, log
  `proof/year-run-resume-story/offline-suite-final.log`; an
  earlier run on the pre-docstring code gave 7077 passed). First
  run caught one real regression from this change (16 failures,
  all one root cause: `AttributeError: 'M1Driver' object has no
  attribute '_resumed'` — tests build the driver with `__new__`,
  bypassing `__init__`; fixed with the codebase's own `getattr`
  pattern at the three use sites; the four affected files then
  passed 121/121).
- `ruff check src scripts tests`: clean. (`ruff format` is
  deliberately unenforced in this repo; the base file already fails
  it.)

## Known limitations / honest gaps

- The diary's run-start per-dwarf sample and opening stocks on a
  resumed run come from the resume-time snapshot, not the original
  run start — the original full records were never in the log
  (only the counts were). The scored fields (wealth_start,
  citizens_start counts) are preserved by the no-relog rule.
  The diary-decisions carry-over (14 decisions rebuilt from the
  log's action records) is proven at the log/loader level only:
  Test A's end-of-run diary write TIMED OUT (the daemon's diary
  writer model call did not complete in 120 s; the log carries
  `"kind": "diary", "error": "timed out"` and no entry was
  written), so no written diary entry exists to re-check the
  rebuilt decisions against. Diary-writer slowness is a
  pre-existing infrastructure issue, not a resume defect — but the
  end-to-end diary proof is honestly missing.
- The save strategy (periodic quicksave) is a separate follow-up:
  this track's crash simulation kills the DRIVER only; DF stays up
  with the fort in memory. A DF crash still loses everything since
  the last exit quicksave.
- The events-journal question is closed by 600b955; this track does
  not touch the poller.
- Inter-run tick drift, observed not explained: Test A's run_end
  was at tick 114964 but Test B's snap0 read 115565 — 601 ticks
  (~6 s of game time) elapsed between the two runs while the game
  was supposed to be paused. Hypothesis, unproven: the exit
  quicksave briefly unpauses the game while saving (it took ~10 s
  on the pilot). It is BETWEEN runs, not within one — every
  resume boundary inside a run held gap 0 — so it does not touch
  the resume proof, but it is worth a line for the save-strategy
  follow-up to check.
- Free Pi's `hourly_ceiling` 429 blocked Test A for ~60 min (two
  kills, 18:00 and 18:33 UTC); capacity returned just past the
  hour boundary (19:01 UTC). Nothing was retried, switched, or
  bought; the ceiling is a provider-side spare-capacity limit.
- Scratch stack torn down after the live work
  (`bringup.py --stop`, 2026-12-06 ~11:18 PT): daemon 8790 down,
  Xvfb :105 down, DF down — verified by PID, port, and
  /tmp/.X11-unix. The scratch DF copy and state dir are left in
  place (not deleted — no deletion without Mikey's say-so).
