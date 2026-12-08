# PROOF — ra2-just-arrived-baselines (RA-2)

## Verdict: REAL BUG, FIXED (year-boundary stale "just arrived")

RA-2 was reopened because the age<=300 fix for stale "It just
arrived." was proven only by a docstring. The audit found the
original same-year behaviour correct (live-proved below), but a
real stale-baseline hole beside it: arrival ticks are year_ticks
and every age was a bare year_tick subtraction, which wraps at
the year boundary. A late-December arrival read "It just
arrived." in January and never aged out of attention until the
following December; a future-dated record left by a rewind did
the same. Fixed by computing ages on the absolute timeline
(`year * 403200 + year_tick`, the record already carried its
year — it was just never read).

## Audit map (current main c3043f0, pre-fix lines)

- Detection: `events.DiffDetector.detect` — first snapshot is
  the baseline; `_baseline_arrivals` (events.py:1564) fires
  `new_arrival` (at_baseline) for present non-citizens not in
  the seed; `_diff_arrivals` (:1573) fires for units new since
  the previous snapshot, also seed-suppressed. Citizens are
  separate: `_diff_citizens` (:1670) fires `citizen_new` on
  diff only — migrants/births present at baseline do not
  re-fire, and one arriving while the daemon is down is
  baselined silently (known shape, not RA-2).
- Restart: daemon seeds `known_arrival_ids` from the full bus
  journal (`known_arrival_ids_from_journal`, events.py:441;
  daemon.py:2427/2513, LP-12) so announced units never re-fire
  after a restart. The seed is not extended by the detector's
  own emissions, so leave-and-return within a run re-fires
  (genuine). Fort change mid-run: `note_fort`/`reset_for_fort`
  (events.py:1268/1295) clear seed + arrivals. Attention's
  arrival list itself is in-memory only: after a restart,
  seeded units leave attention (journal retains them) rather
  than re-reporting — no stale text, verified live below.
- Wording/window: `attention.describe_arrival` — baseline =>
  "already here when monitoring started"; age <= 300 => "just
  arrived"; older => "arrived on <date>", but the date used the
  CURRENT year (wrong across the boundary). `build_attention`
  kept arrivals 1,200 ticks (8,400 baseline) by the same bare
  subtraction. Both ignored `rec["year"]` (stored by
  `_make_arrival` since the record existed).

## Fix (attention.py only)

- `_arrival_age` (:261): strict-int ticks (bool excluded);
  absolute age when both years known, bare difference as the
  legacy fallback, None when undatable (kept, as before —
  malformed records degrade, never raise).
- `build_attention` (:1318): drop age > window OR age < 0
  (future-dated rewind record — not happened in this timeline).
  Cohort grouping also keys on year.
- `describe_arrival` (:290): `year` is now the arrival year,
  new `now_year`; age > 300 or < 0 names the arrival's own
  date, never "just arrived".

## Live proof (VM scratch :132 / RPC 5031 / HTTP 8807)

Stack: own DF copy `scratch/ra2-just-arrived-baselines/df`
(clean base region2-00125-04-01), Xvfb :132 pid 65805, DF pid
65820, daemon HTTP 8807 (66530, restarted 68691, 71048), own
state dir, recorded in `scratch/ra2-just-arrived-baselines/
stack.json`. S2 untouched (not on this VM). `demo.py` raw
results in the scratch dir (`demo-before.json`,
`demo-after.json`).

Before (unmodified main):
- Baseline: 30 `new_arrival` journal events at tick 101323;
  after advancing 866 ticks to 102189, baseline items read
  "They were already here when monitoring started." (2 imp
  fires, unit 5488/5489 at (22,5,z12)) — original RA-2 bar
  holds same-year. Genuinely new magma crabs/crundles sampled
  at 102189 read "They just arrived." (age 0, correct).
- Year-wrap leg (live record unit 5488 IMP_FIRE re-dated):
  arrival tick 402000 year 125 read at tick 2000 year 126
  (age 3,200, past window) => "It just arrived." and retained.
  Age 1,000 across the boundary => also "It just arrived."
  (should name 125-12-28). Future record (age -100,000) =>
  "It just arrived."

After (fixed code):
- Same legs: stale => no item; age 1,000 => "It arrived on
  125-12-28."; fresh age 300 across boundary => "It just
  arrived."; future => no item. DEMO-OK.
- Daemon restart leg (game paused): journal `new_arrival`
  50 before, 50 after (seed suppresses re-fire), attention
  arrivals 0, no baseline "just arrived". (One earlier restart
  attempt lost dfh's health wait; daemon came up healthy on
  retry, journal still 50 — demo now waits on health itself.)

## Tests

3 new in `tests/test_attention.py` (live-grounded values):
absolute age across boundary (stale/fresh/dated), baseline
never-just-arrived + baseline window across boundary, future
rewind dropped + malformed tick/year table. Focused
test_attention+test_events: 233 passed.

## Suite / lint / teardown

- Full offline suite, exact AGENTS.md invocation: **7759 passed, 2 skipped, 13 deselected, 1749 subtests in 346.99 s** (main-checkout venv, run in this worktree)
- Ruff: `ruff check` on attention.py, test_attention.py, proof scripts — all checks passed
- Teardown: `teardown_scratch.py teardown --stack
  scratch/ra2-just-arrived-baselines/stack.json` rc 0, stack
  DOWN (daemon 71048 SIGTERM, DF 65820 SIGKILL, Xvfb 65805
  SIGTERM; ports 5031/8807 and :132 free); `check` rc 0.
- Pre-push self-review: SELF-REVIEW.md beside this file.
