# M1 clock advance overshoot — re-measurement, fix, live proof

Date: 2026-12-06. Track: `track/m1-clock-advance-overshoot`,
worktree `/home/mikey/urist-worktrees/m1-clock-advance-overshoot`,
base `origin/main` @ `15b5ab3`. Scratch only; the live S2
daemon/fort were not touched.

## The claim under test

The M1 day run (2026-12-06) found the driver's `_advance_clock`
overshooting its 150-tick window: the tick-2 advance slept 1.803 s
on an 83/s rate estimate and the game ran 218 ticks (+45%), ending
the day early with only two re-mark chances. (The 10,191-tick jump
in the same run was the `build_workshop` wait, not the advance —
established by the brew-false-block track.) The brief's step 1:
reproduce the overshoot on scratch with current main code; if it
is gone, stop — if it still overshoots, build the fix.

## Setup (real scratch fort, never the live fort)

- Fort: pristine copy of `gen2-region7-00332-0-00337-04-08`
  (337-04-08, **32 citizens, drink 828, food 59**), loaded paused
  at tick 109713; own DF copy at `scratch/m1-clock-advance/df`,
  Xvfb `:103`, DFHack RPC **5003**.
- Daemon: this worktree's code, HTTP **8788**, state dir
  `/tmp/m1-clock-state`, token auth, planner loop paused, poller
  parked (all intervals 86400).
- Measurement: `proof/m1-clock-advance-overshoot/measure.py` —
  drives the REAL `M1Driver._advance_clock` (mock driver, no model
  calls), 10 consecutive 150-tick windows from a fresh driver
  (initial `_tick_rate` 400.0, exactly as a real M1 run starts),
  reading the start tick from a fresh snapshot and chaining each
  advance's server `tick_after` to the next (all chained: True).
  The game is paused between advances, so the tick cannot move
  except through the advance itself.
- The live S2 daemon/fort (8766/5000/:99) and the other track's
  `:102`/5002/8787 scratch stack were never touched.

## Step 1 — re-measurement on current main: the overshoot is still there

### Idle fort, 10 × 150 (raw: `measurement-prefix-idle.jsonl`)

| window | advanced | vs 150 | sleep_s | unpaused_s | rate before → after |
|---:|---:|---:|---:|---:|---:|
| 1 | 61 | -59.3% | 0.375 | 0.717 | 400.0 → 85.1 |
| 2 | 176 | **+17.3%** | 1.763 | 1.790 | 85.1 → 98.3 |
| 3 | 158 | +5.3% | 1.526 | 1.564 | 98.3 → 101.0 |
| 4 | 153 | +2.0% | 1.485 | 1.515 | 101.0 → 101.0 |
| 5 | 152 | +1.3% | 1.485 | 1.511 | 101.0 → 100.6 |
| 6 | 155 | +3.3% | 1.491 | 1.527 | 100.6 → 101.5 |
| 7 | 153 | +2.0% | 1.478 | 1.511 | 101.5 → 101.3 |
| 8 | 148 | -1.3% | 1.481 | 1.487 | 101.3 → 99.5 |
| 9 | 155 | +3.3% | 1.507 | 1.550 | 99.5 → 100.0 |
| 10 | 154 | +2.7% | 1.500 | 1.528 | 100.0 → 100.8 |

Total 1465/1500 (-2.3%). Worst window **+17.3%**.

### M1-like load, 5 × 150 (raw: `measurement-prefix-load.jsonl`)

`load.py` adds a PrepareMeal x8 manager order (the M1 tick-1
action; the dig designation failed its precondition — not all
tiles in the box are diggable — so the load is the manager order
plus the fort's own jobs). Fresh driver:

| window | advanced | vs 150 |
|---:|---:|---:|
| 1 | 45 | -70.0% |
| 2 | 143 | -4.7% |
| 3 | 158 | +5.3% |
| 4 | 153 | +2.0% |
| 5 | 153 | +2.0% |

Total 652/750 (-13.1%). Worst window +5.3%. The true rate stayed
~97–105/s; the load did not move it much.

### Diagnosis

The mechanism is structural, not closed by any later change
(`_advance_clock` is unchanged since the M1 run except the
`tick_before` logging):

- The first window always badly undershoots (-59% to -70%):
  the initial 400/s rate is ~4× the true ~100/s, so the first
  sleep (0.375 s) is far too short — and its rate reading is
  ramp-affected (85.1/s idle), so the second window overshoots
  (+17.3% idle; +45% in the M1 run, where the estimate was 83/s
  against a true 121/s).
- Steady-state windows land +1–5% over, never under (except one
  -1.3%): `advanced/unpaused_s` slightly understates the true
  rate because `unpaused_s` includes the re-pause verification
  round trip (~0.03 s), so each sleep runs marginally long.
- The total over 10 windows looks small only because the first
  window's huge undershoot cancels the later overshoots. A single
  advance can still overshoot by 17–45% — enough to end a day
  early, which is exactly what happened in the M1 run.

## The fix (scripts/m1_driver.py only, no daemon change)

`_advance_clock` advances in slices of at most 50 ticks
(`CLOCK_SLICE_TICKS`), re-reading the tick and recalibrating the
rate after every slice through the same atomic
`POST /v1/control/advance-clock` endpoint (RPC lock held across
each unpause — the runs #12/#13 crash protection is unchanged).
The tail is landed short when the remainder is within tolerance
(one 0.25 s minimum slice at the current rate, floored 10, capped
25) instead of spending the endpoint's 0.25 s floor on it. Max 40
slices; a slice that advances 0 runs the existing advance check
and stops, as before. One `clock_advance` summary record per call
(same fields as before, plus `slices`/`stuck`); each slice logs
`clock_advance_slice`. Pre-flight guards untouched; day-window
semantics untouched (the run loop checks day-complete from the
snapshot tick each tick, so landing a few ticks short just costs
another tick — all three callers ignore the return value). The
response body is coerced defensively (non-int `advanced` → 0,
non-int `tick_after` → slice not counted, advance stops).

Tests: `TestAdvanceClockSlicing` (5 tests) in
`tests/test_m1_driver_helpers.py` — slicing/landing, the M1-day
shape (83/s in, 121/s true), stuck clock, zero/tiny window,
malformed-response table.

## Live proof, post-fix — same scratch fort

10 × 150-tick windows, fresh driver (raw:
`measurement-postfix.jsonl`):

| window | advanced | vs 150 | slices |
|---:|---:|---:|---:|
| 1 | 136 | -9.3% | 3 |
| 2 | 152 | +1.3% | 3 |
| 3 | 156 | +4.0% | 3 |
| 4 | 154 | +2.7% | 3 |
| 5 | 155 | +3.3% | 3 |
| 6 | 153 | +2.0% | 3 |
| 7 | 152 | +1.3% | 3 |
| 8 | 151 | +0.7% | 3 |
| 9 | 154 | +2.7% | 3 |
| 10 | 155 | +3.3% | 3 |

Total 1518/1500 (+1.2%). Worst window **+4.0%** (156 vs 150) —
was +17.3% pre-fix on this fort, +45% in the M1 run. Window 1
-9.3% (was -59.3%): the first slice (30 ticks) recalibrates the
rate before the window is spent. Every window 3 slices, all
chained, game paused before/after, no stuck slice. Start tick
111830 (337-04-10) → end tick 113348.

## Gates

- New tests: 8 passed (`TestAdvanceClockSlicing` + `TestClockMoved`).
- Full offline suite (AGENTS.md invocation): **6895 passed, 2 skipped,
  13 deselected, 1506 subtests passed** (209 s, final tree).
- Ruff check (the repo's gate per ruff.toml): clean.
- Pre-push self-review: `SELF-REVIEW.md` in the worktree
  (4 findings, all fixed).

## Limits

- Residual steady-state overshoot +0.7–4.0% per window remains
  (the re-pause overhead in the rate estimate, diagnosed above).
  Bounded and small; the M1 failure mode (one advance ending the
  day early) is closed. Fixing the estimator would be ungrounded
  fiddling — recorded as a follow-up, not done here.
- At tick rates above ~200/s the endpoint's 0.25 s floor exceeds
  a 50-tick slice, so the slice bound degrades there; only a
  server clamp change fixes that regime. The forts measured here
  run ~100–121/s.
- No full M1 day run was driven with the fix: the brief's bar is
  the direct advance proof, which is recorded above. The
  day-complete path itself is unchanged.
