# SELF-REVIEW — build-workshop-tick-budget

## What I changed
- `src/dfagent_harness/actions.py`: `DEFAULT_BUILD_TICK_BUDGET`
  15,000 → 38,000 (+ comment re-grounding the number on the
  measured distribution, + one docstring line in
  `build_workshop`). The 600 s wall backstop and the M1 driver
  timeout (660 s) are untouched.
- `docs/ACTIONS.md`: `build_workshop` signature default
  15000.0 → 38000.0 and the bound prose re-grounded (claim
  4.2–9.7k, walk ~1.2–1.5k, build phase 5.0–25.5k, worst
  finished 34,405, one run unfinished past 40k).
- `tests/test_actions.py`: new `TestBuildTickBudgetGrounding`
  (2 tests) — the bound covers the worst finished build
  (34,405) and stays inside the wall backstop at the measured
  live pace (38,000/77 < 600).
- `proof/build-workshop-tick-budget/`: measure/start/census/
  diagnose/after scripts + per-run `.jsonl` / `-summary.json`
  + `PROOF.md` (this track's evidence).
- `STATE.md`: rewritten for this track.

## What I checked
- Full offline suite (exact AGENTS.md invocation): 6,999
  passed, 2 skipped, 13 deselected, 1,521 subtests passed
  (220.60 s). `ruff check` clean on changed files.
- Live scratch proof (never live S2): 5 clothier measurement
  runs + guard run + slow-poll control + 60k-cap tail repeat +
  daemon-route AFTER run, all on fresh pristine 337-04-08
  reloads. Totals: 10,688 / 14,945 / 17,862 / 23,420 / 34,405
  finished, one censored >40,000. VG-34 guard verified live
  (second call refused, buildings 34 → 34). AFTER run:
  daemon POST ok=True, stage 3, 199.6 s wall, detail
  `tick_budget: 38000.0`. See PROOF.md for the phase table,
  the mechanism, and the honest limits.
- Catalog pins: full compact cap 43,600 and live pin 37,700
  both held in the suite run — no cap moves.
- No other track's scratch tree, ports, or display touched
  (own tree, :107 / RPC 5007 / daemon 8793). Live daemon
  (8766) and live fort S2 untouched. No merges, no deploys.
  Commits as nordicnode only, fetch first, never force-push.
- Diff reviewed (`git diff`): only the constant + its comment,
  one docstring line, the docs signature/prose, and the new
  test class. No fail-fast gate, labor map, rule 1e2, or
  affordance gate touched.

## Things I got wrong / corrected during the track
- First assumed the rule-1e2 case (claim ~6k, unfinished at
  15k) meant the WALK from the far corner was the driver. The
  measurements refute it: walk is 1,179–1,497 ticks from any
  distance; the driver is claim variance + need interruptions
  in the build phase. The distance-aware option was dropped on
  the numbers, not on a hunch.
- First read the build-phase length as continuous construction
  work. The poll transitions show it is not: the holder drops
  the same job (id persists, stage stuck at 0) to Drink/Eat,
  wanders, and re-claims. PROOF.md names the mechanism with
  the transition evidence instead of the first reading.
- The thread-rig wall pace (~17 ticks/s) made every build
  thread hit the 600 s wall backstop at ~10k ticks. I first
  treated one such timeout as a tick-budget outcome; it is a
  rig artifact (the probe's own collects hold the game paused).
  Tick totals come from the poll ticks, and the AFTER run went
  through the daemon route specifically so the tick budget
  binds there instead.
- The after-run's `/v1/snapshot` tick read the same value
  before and after the build (118,291) — the daemon's snapshot
  tick lags the live game by thousands of ticks (planner ticks
  take 160–290 s). I bounded the after-run total from the
  sidecar's direct-collect polls instead and said so in
  PROOF.md, rather than reporting the snapshot-derived 0.
- `measure.py` had no early exit for a failed placement: the
  F-NEAR run polled ~19k ticks with no building placed before
  I killed it. The placement failure was then reproduced
  deterministically by `diagnose_forge.py` (no accessible
  boulder). The wasted run is recorded in PROOF.md, not hidden.

## Known gaps (not hidden)
- The forge was not measured: the pristine fort has no
  forge-labor holder and no accessible boulder (0/1), so a
  forge cannot be placed there at all. A forge measurement
  would first need a dig for stone. The decision rests on the
  clothier distribution (the slowest, single-holder kind); a
  forge would sample the same holder and the same
  need-interruption mechanics.
- One clothier run in seven (C-FAR-NE) never finished inside
  40,000 ticks. The 38,000 bound covers the worst FINISHED
  build, not the tail. The residual mode is documented in
  PROOF.md §6 with its mechanism and the VG-34 mitigation.
- The after-run's total (~8.8–10.7k ticks) is below the old
  15,000 bound, so it confirms the new code end to end but
  does not by itself discriminate the bound. The
  discrimination is the measurement table (three finished
  totals above 15,000).
- `clean_control.py` was written but not run: the timeout
  track's verify_fix already supplies the clean idle-holder
  data point (13,767 ticks), and C-SLOWPOLL is the stronger
  control for this track's question.

## What I did not do
- No distance-aware bound (refuted by the walk numbers).
- No wall-backstop or M1 driver timeout change (38,000 ticks
  is ~490 s wall at the measured live pace, inside 600 s).
- No change to the fail-fast gate, the labor map, rule 1e2, or
  the affordance gate. No merge, no deploy, no live touch.
