# STATE.md — m1-clock-advance-overshoot

Track: `track/m1-clock-advance-overshoot`
Worktree: `/home/mikey/urist-worktrees/m1-clock-advance-overshoot`
Base: `origin/main` @ `15b5ab3` (H9 pruner enablement merged)
Status: fix built, live-proved on scratch, gates running — see below.

## What this track is

The M1 day run (2026-12-06) found `_advance_clock` overshooting its
150-tick window: the tick-2 advance slept 1.803 s on an 83/s rate
estimate and the game ran 218 ticks (+45%), ending the day early with
only two re-mark chances. (The 10,191-tick jump in the same run was
the build_workshop wait, not the advance — established by the
brew-false-block track; the advance's own overshoot was 218 vs 150.)

## Step 1 — re-measurement (done, overshoot reproduced)

Scratch only: pristine `gen2-region7-00332-0-00337-04-08` (337-04-08,
32 citizens, drink 828, food 59, tick 109713), own DF copy at
`scratch/m1-clock-advance/df`, Xvfb `:103`, DFHack RPC 5003, daemon
HTTP 8788, state dir `/tmp/m1-clock-state`, poller parked, loop
paused. The live S2 daemon/fort (8766/5000/:99) and the other track's
`:102`/5002/8787 scratch stack were never touched. Real
`M1Driver._advance_clock`, current main code, 10 × 150-tick windows
from a fresh driver (rate 400.0), plus a 5-window run with M1-like
load (PrepareMeal x8 manager order).

- Idle: 61, 176, 158, 153, 152, 155, 153, 148, 155, 154.
  Total 1465/1500 (-2.3%). Worst window +17.3% (176 vs 150).
  Window 1 -59.3% (initial 400/s vs true ~100/s), window 2 +17.3%
  (rate read off the short, ramp-affected first window).
- Loaded: 45, 143, 158, 153, 153. Total 652/750 (-13.1%).
  Worst +5.3%. (The dig designation failed its precondition —
  not all tiles in the box are diggable — so the load was the
  manager order plus the fort's own jobs; the rate stayed ~100/s.)
- Verdict: the overshoot is NOT gone. No later change closed it
  (`_advance_clock` is unchanged since the M1 run except the
  tick_before logging). Fix built per the brief.

## The fix (scripts/m1_driver.py only, no daemon change)

`_advance_clock` advances in slices of at most `CLOCK_SLICE_TICKS`
(50), re-reading the tick and recalibrating the rate after every
slice through the same atomic `POST /v1/control/advance-clock`
endpoint (RPC lock held across each unpause — the runs #12/#13
crash protection is unchanged). The tail is landed short when the
remainder is within tolerance (one 0.25 s minimum slice at the
current rate, floored 10, capped 25) instead of spending the
endpoint's 0.25 s floor on it. Max 40 slices; a slice that
advances 0 runs the existing advance check and stops, as before.
One `clock_advance` summary record per call (same fields as before,
plus `slices`/`stuck`); each slice logs `clock_advance_slice`.
Pre-flight guards untouched; day-window semantics untouched (the
run loop checks day-complete from the snapshot tick each tick, so
landing a few ticks short just costs another tick — all three
callers ignore the return value).

Tests: `TestAdvanceClockSlicing` (5 tests) + two fake daemons in
`tests/test_m1_driver_helpers.py` — slicing/landing, the M1-day
shape (83/s in, 121/s true), stuck clock, zero/tiny window,
malformed-response table (bad `advanced`/`tick_after`/`tick_before`/
`unpaused_s`).

## Live proof, post-fix (same scratch fort)

10 × 150-tick windows, fresh driver: 136, 152, 156, 154, 155, 153,
152, 151, 154, 155. Total 1518/1500 (+1.2%). Worst window +4.0%
(156 vs 150). Every window 3 slices, all chained, game paused
before/after. Raw data: `proof/m1-clock-advance-overshoot/`
(`measure.py`, `load.py`, `measurement-prefix-*.jsonl`); write-up:
`proof/m1-clock-advance-overshoot/PROOF.md`.

## Gates

- New tests: 8 passed (`TestAdvanceClockSlicing` + `TestClockMoved`).
- Ruff check (`ruff check`, the repo's gate per ruff.toml): clean.
  (`ruff format --check` is NOT a gate — the repo never adopted
  format; the files were already non-format-clean at HEAD.)
- Full offline suite (AGENTS.md invocation): **6895 passed, 2 skipped,
  13 deselected, 1506 subtests passed** (209 s, final tree re-run;
  an identical 6895-passed run on the pre-review tree preceded it).
- Pre-push self-review: `SELF-REVIEW.md` (4 findings, all fixed).

## Known limits / follow-ups (not fixed here)

- Residual steady-state overshoot +0.7–4.0% per window remains:
  `advanced/unpaused_s` slightly understates the true rate because
  `unpaused_s` includes the re-pause verification round trip, so
  each slice sleeps marginally long. Bounded and small; the M1
  failure mode (one advance ending the day early) is closed.
- At tick rates above ~200/s the endpoint's 0.25 s floor exceeds a
  50-tick slice, so the slice bound degrades there; only a server
  clamp change fixes that regime. The live fort measured ~100–121/s.
- No full M1 day run was driven with the fix (the brief's bar is
  the direct advance proof, which is recorded); the day-complete
  path itself is unchanged.

## Scratch teardown (done 2026-12-06 ~07:55 UTC)

- Scratch daemon 8788 stopped (`dfh.py stop`, pid 2277124).
- Scratch DF killed by PID (2276140) after cwd check
  (`.../m1-clock-advance-overshoot/scratch/m1-clock-advance/df`);
  live DF 2132383 and the other track's DF 2261459 untouched.
- Xvfb :103 stopped by PID; :99/:98/:102 still running.
- Scratch ports 8788/5003 free. Live daemon verified healthy
  afterwards (`/v1/health` ok:true, df_reachable:true — via the
  Tailscale IP; it binds 100.73.234.47, not loopback).

Note for merge: `origin/main` moved while this track ran (now
`a4b13a6`, diary-rejected-text-logging merged); this branch is
based on `15b5ab3` and will need a rebase at merge time.
