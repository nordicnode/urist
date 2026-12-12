# PROOF — LP-8 diary feed bugs

Branch `track/lp8-diary-feed` off main `3791784`. VM only; main
fort Zokunthob (:99/5000/8766) never touched, its
`diary_enabled=false` never flipped — ports still listening
after teardown. No merge/push of main.

The two OPEN gap rows (LP-8 diary feed; LP-8 diary missed days)
already had their first fixes on main (`e9dcd51` catch-up +
dead/baby strip, `1c5f969` day-bounded feed). This track
root-caused the residual holes those fixes left:

## Root causes + fixes

1. **Year-boundary diary drop** (`daemon.py`): the diary block
   gated on `isinstance(tick, int) and tick >= TICKS_PER_DAY`
   where `tick` is the year-LOCAL tick. A planner tick spanning
   the year boundary and landing in day 0 (year_tick < 1200)
   sampled the days but wrote nothing — no entry, no gap
   marker — and the next call's ended list no longer contained
   them. Same silent drop for a malformed year_tick. Fix: gate
   on `days` only (absolute starts, clock already validated by
   `sample_daily_days`); the per-day `_d <= 0` guard covers day
   zero. Adjacent: `_write_season_if_ended` let a bool
   year_tick through `isinstance` and `observe()` raised out of
   `_record_snapshot`, killing the tick and the diary block
   after it — now strict-int + range, malformed clock = no
   season write.
2. **Catch-up back-stamp fabricated citizens**
   (`assembler.py`): a missed day was stamped with ALL current
   citizens, so a migrant/baby who arrived during the gap was
   listed alive on the missed day, today's population was
   carried backwards, and buildings gained a first-seen tick
   before they were observed. Fix: missed days back-stamp only
   citizens already sampled at/before the last sampled tick;
   population trend = back-stamped count; buildings record
   only on the current day. A newcomer first appears on the
   current day's real sample (arrival still reaches the missed
   day via the events feed).
3. **Stale per-dwarf record listed as today** (`diary.py`):
   `curr` is the last full sample at/before day end, however
   old — a dwarf with no in-day sample (dead without a death
   row yet, departed, unsampled) was listed alive with that
   record's mood/wounds whenever any other dwarf had an in-day
   sample. Fix: curr must fall inside the day; excluded dwarves
   count toward `unnamed_citizens`. Same in-day rule for a
   relation's current mood/stress. Population's sampled-uid
   count was year-blind and ever-sampled (departed/long-gone
   inflated it, fabricating unnamed citizens) — now in-day +
   in-year only.
4. **Baby mood through the lite shape** (`diary.py`,
   `dwarves.py`): the lite feed applied the full sample's
   profession AFTER `dwarf_record` stripped the mood, and
   `open_threads` checked `is_minor(curr)` on a lite curr with
   no profession — a baby's mood survived both. Fix: strip on
   the latest full sample's profession in both paths.
   `is_minor` now normalises case/whitespace and bare
   "Baby"/"Child". `_dead_uids` strict-int (a bool uid marked
   unit 1 dead). `record_citizens`: a citizen without a real
   int id is skipped (was merged into phantom unit 0 / bool
   into unit 1); non-str name/profession/mood_name and bool
   mood coerced. `_sample_state_at` malformed sections read as
   empty.

## Live proof — scratch :112 / RPC 5012 / daemon 8797

Stack recorded (`scratch/lp8-diary-feed/stack.json` in the main
checkout: daemon 11594, DF 11216, Xvfb 11202), daemon
loop-paused, scratch config `diary_enabled: false`, save
`lp8-clean` copied from saves-clean. Probe: `probe.py` in this
folder; results in `scratch/lp8-diary-feed/results.json` (main
checkout). PROBE-OK df=v0.47.05 linux64 dfhack=0.47.05-r8.

- Loaded paused: 125-04-01, year_tick 101323, citizens 7
  (äs, Rakust, Olon, Lòr, Zulban, Mestthos, Ral), drink 38.
  Daemon health 200 ready.
- Composed on real citizens (scratch store only, stated in
  probe): äs recorded dead during the missed day + absent from
  the second collect; Rakust composed Dwarven Baby + fey mood;
  newcomer "New Baby" (999001, baby + fey) first seen in the
  second collect.
- Day D sampled: days1 [50500800]. Scratch daemon stopped for
  the advance (a loop-paused daemon's pause guard re-pauses
  the game — first probe run: tick +8 in 5.5 min; that stack
  was torn down verified DOWN before the rerun), real game
  advanced 101323 -> 104355 (+3032 ticks, 125-04-03), paused,
  daemon restarted (pid 13020).
- Catch-up: days2 [50502000, 50503200] — missed 125-04-02 +
  current 125-04-03, consecutive. Newcomer sample ticks all
  >= current day start (not back-stamped).
- Missed-day feed (125-04-02): fresh + writable, names = the
  6 living known citizens, äs absent, New Baby absent, Rakust
  mood "none", population 6, no "in a fey mood" in prompt, no
  strange_mood thread.
- Current-day feed (125-04-03): fresh + writable, 7 names
  incl. New Baby mood "none", äs absent, population 7, no fey
  in prompt.
- Year-boundary wiring leg: in-process Daemon over the probe
  store, real `build_diary_feed`, enqueue captured (no model
  call), state year_tick=100 (day 0 of the next year): enqueued
  ['125-04-01', '125-04-02'] — both ended days written; the
  old gate dropped both silently.

Teardown: `teardown_scratch.py teardown` rc 0 (recorded daemon
11594 already gone, restarted daemon 13020 stopped via the
verified port-listener path, DF 11216 SIGKILLed, Xvfb 11202
SIGTERM; stack DOWN, ports free), `check` rc 0. Main
5000/8766 still listening; :112 socket gone (X113/X99 belong
to other work / live).

## Verification

- New tests: test_diary_lp8 TestFeedFreshnessHoles (stale curr
  excluded, population not inflated by previous-year sample,
  baby mood stripped in lite-without-profession + no thread,
  _dead_uids malformed table, is_minor variants,
  record_citizens malformed identity), test_assembler catch-up
  newcomer-not-backstamped (+ population/buildings),
  test_daemon year-boundary day-0 + malformed year_tick wiring.
- Focused: diary feed/lp8/hal + assembler 602 passed;
  daemon diary/season 33 passed.
- Full offline suite (exact AGENTS.md invocation): 8533
  passed, 2 skipped, 13 deselected, 1948 subtests, + 8 known
  worktree install-supervisor failures (that file: 10 passed
  in the main checkout, verified this track).
- Ruff: clean (`ruff check src/ tests/ proof/lp8-diary-feed/`).
- Pre-push self-review gate: full diff re-read as critic —
  untrusted-input validation (bool/str/float ticks, ids,
  professions, sections), error paths (malformed clock no
  longer kills the tick; no silent diary drop), no duplicated
  blocks, comments updated at each site, offline tests for
  every new behaviour. Findings during review, fixed before
  proof: unused `_MINOR_PROFESSIONS` (now used), malformed
  citizens/status sections in `_sample_state_at`, bool tick in
  `_feed_samples`. No other issues.

## What remains

- LP-8 rows: coordinator to close on merge with this proof
  cited; diary still off on live, so no live diary entry has
  exercised the feed since — first entries after cutover are
  the remaining live bar for entry CONTENT (validator + both
  bars per AGENTS.md), not the feed.
- Known convention kept: a missed day's known citizens carry
  the state first observed after the day ended (mood/wounds
  may postdate the missed day); only identity/population/
  buildings are no longer backdated.
