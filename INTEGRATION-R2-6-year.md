# INTEGRATION — R2-6 year tier

Track: `track/r2-6-year-tier` (worktree `year-tier`, base ca1db9d).
New files only: `src/dfagent_harness/year_tier.py`,
`tests/test_year_tier.py`, `INTEGRATION-R2-6-year.md`. Nothing
else touched. The coordinator does the wiring below at merge
time. (Separate filename: the worktree-root `INTEGRATION.md`
already holds other notes, same precedent as R2-4/R2-5/R2-8 and
the season tier's `INTEGRATION-R2-6.md`.)

## What this track built

`year_tier.py` is the year tier as pure logic: 336 in-game days
(one year), 6 scenarios x 1 repeat, per docs/EVALUATION.md. It
mirrors the season tier's shape exactly, at a different length.

- `year_tier_config` — the frozen run configuration (336 days /
  403200 ticks / 2688 decision ticks; 150 ticks per decision
  tick, 8 decision ticks per day, max 2 actions per tick; model +
  provider). Refuses held-out S6, unknown scenarios, unknown
  providers, repeats < 1.
- `year_run_matrix` — the run matrix from the scenario registry,
  with honest per-scenario status against the CURRENT registry
  (read 2026-11-29): S0 ready; S1 blocked (verified 2026-11-28,
  no start save registered); S2 blocked (verified 2026-11-29,
  gen 1 + gen 2 agree, but no start save registered — the gen
  saves `scenario-saves/S2/gen1-region7-00332-01-15` and
  `gen2-region7-00332-01-15` appear only in the verification
  note, not as a registered `save` field, so the runner cannot
  restore S2 from the registry entry); S3 blocked (unverified —
  screening done, seed 310031, 28 matches, generation in
  progress); S4–S5 blocked (unverified).
- `estimate_wall_clock` — 97 s/day measured, ~9.05 h per year
  run, ~54.32 h for the 6-run suite serial. It also reports the
  daemon-pace figure (~17.92 h per year run at ~2.5 decision
  ticks/min) and says plainly that the daemon's live pace is far
  slower than the driver pace the estimate uses: the suite
  runner must measure actual wall time, not trust the estimate
  for scheduling.
- `year_validity` — the validity rule with the driver-gap
  handling: the driver logs "day complete" for every tier, so
  the tier is proven by days_planned + end tick, not the reason
  string.
- `year_milestones_from_log` — first migrant wave (2+ new
  citizens in one in-game season in the journal, or a 2+
  citizen gain in the log with no journal), first siege/ambush
  (an `invasion` event, or 3+ distinct hostile units in one
  in-game season — a lone hostile is an animal or a thief, never
  a siege), first winter survived (winter then spring in the
  journal, or the run crossing into a new year with the fort
  alive), first mood resolved (same detector as the season
  tier). First trade / first caravan traded / first artifact
  stay not detectable, with reasons — a cycle is not a trade,
  and report text mentioning "artifact" is an unvalidated diary
  keyword, not a verified artifact signal. `year_evidence`
  returns the raw counts behind the milestones for audit.
- `score_year_run` — v1 via scoring.compute_score (unchanged),
  v2 + run summary via the same layer, plus the year layer.
  Raises ValueError on a non-336-day log. Year milestones are
  reported separately with the bonus they would add (+2 each,
  cap +10; all four is +8.0) and are NOT folded into the v1
  composite.
- `compare_to_season_baseline` — one year run against the
  season-tier median/IQR; never claims an ordering from one run.
- `build_year_manifest` / `write_year_manifest` — the base
  manifest plus a `year` block; validity replaced by the year
  rule. Written as `<log>.year-manifest.json`.
- `year_suite_stats` — median v1, IQR, survival, per-scenario
  medians, year milestones seen.
- `format_year_summary` — fixed-shape human report.

## What the year tier reuses from the season tier

- The whole shape: config / matrix / estimate / validity /
  milestones / scoring / baseline comparison / manifest / suite
  stats / report, with the same validation-helper style and the
  same "positive evidence only, never a queue" milestone
  discipline.
- The mood detector is mirrored line for line (the season
  module lives in a parallel track worktree, not in this repo
  yet, so the year module cannot import it). At merge the
  coordinator may factor the shared detectors out; until then
  the duplication is deliberate and noted in the module
  docstring, not accidental.
- The caravan-cycle detector is NOT duplicated: a year run's
  caravan cycles are still visible in its events journal, and
  the season module owns that detector. The coordinator may
  reuse it for year manifests; this track takes no position.

## Shared-file changes the coordinator must make

WIRED 2026-11-29 (coordinator commit; gate + re-score live proof
in the coordinator log). What landed: (1) `scripts/eval_run.py`
`run` + `replay` build the year manifest for tier year via
`_build_manifest`/`_write_manifest` (year manifests are
`<log>.year-manifest.json`; the `year` block is carried into the
suite log; a non-year log replayed as year fails cleanly with
"not a year run"); (2) the four detectable year milestones are
folded into `scoring.milestones_from_log` at +2 each, cap +10
(via `year_milestones_from_log`, deferred import — year_tier
imports scoring at module level; `compute_score` and the v2 path
pass `events_path` through so the siege detector sees the
journal); the 14 verified 1-day runs re-scored after the fold,
composites unchanged; (3) `docs/EVALUATION.md` Phase 3 status
updated. The driver run_end reason mapping was NOT touched, per
the 20:55 UTC decision. The year module's "would-be bonus" note
now says the bonus is folded into v1; the field name is kept
for manifest-shape stability.

1. **`scripts/eval_run.py` — wire the year manifest into `run`
   and `replay`.** For tier year, build the manifest with
   `year_tier.build_year_manifest` (tier="year") instead of
   `ev.build_manifest`, and carry the `year` block into the
   suite log. `replay --tier year` likewise. Mirror the season
   wiring exactly. Also: the runner still skips non-S0
   scenarios ("live generation not wired") and only the S0
   anchor has a reload path — S1–S2 need their start saves
   registered in scenarios.json (S2's gen saves exist, they
   just are not registered) plus a per-scenario reload before
   the full 6-run year suite can execute. That is R2-6 scenario
   work, not this track.
2. **`src/dfagent_harness/scoring.py` — milestone folding is a
   separate coordinator decision.** What the year module
   detects, with positive evidence: first migrant wave
   (citizen_new events / citizen-count gain), first
   siege/ambush (invasion event / grouped hostiles), first
   winter survived (season_change winter→spring / year
   crossing with the fort alive), first mood resolved
   (snapshot mood lines, dwarf still listed). What it does NOT
   detect: first trade, first caravan traded, first artifact —
   no evidence exists for them yet, and no detector is claimed.
   Whether to fold any of the four detected milestones into
   `milestones_from_log`, and at what bonus, is the
   coordinator's call — this track states the detections and
   leaves the folding to the coordinator. After any folding
   lands, the year module's "would-be bonus" becomes the real
   bonus and the note in `score_year_run` should be updated.
   Re-score the verified 1-day runs after the change and
   confirm their v1 composites do not move (no 1-day run has a
   migrant wave, a siege, a winter, or a mood).
3. **`docs/EVALUATION.md` — implementation status.** Phase 3:
   the year tier exists as pure logic (this track); the live
   year suite has not run. Update the status block at merge.

NOTE — do NOT duplicate the driver item: the driver run_end
reason mapping (336 days -> "year complete") is already
specified in the season tier's wiring list
(`INTEGRATION-R2-6.md`, item 1: 1 day -> "day complete", 84 ->
"season complete", 336 -> "year complete", 672 -> "run
complete"). This track specifies nothing about the driver.

## Live-proof bar (coordinator owns; do not run from a track)

A real 336-day run is far out: ~9 h wall clock at the measured
driver pace, far longer under the daemon (~18 h at ~2.5
decision ticks/min, before forts grow). So the bar is:

1. The offline gate on this commit (exact AGENTS.md offline
   invocation, plus ruff clean) — done on this track, see the
   report back.
2. A short driver run at a non-day length reading the run_end
   reason back, when the coordinator schedules it (this also
   proves the driver reason mapping from the season tier's
   wiring list).
3. A real 336-day year run on S0 (live, scheduled) producing a
   `<log>.year-manifest.json` with every field filled: v1/v2,
   year milestones, wall clock actual vs estimate, validity
   valid.
4. The season-baseline comparison on that run against the live
   season suite (which itself has not run yet — no season
   baseline exists today, so the comparison is untestable live
   until the season suite lands).
5. The full 6-scenario year suite once S1–S5 are verified and
   their start saves are registered.

## Model presentation

Nothing is pushed into the snapshot: evaluation pushes no score,
dimension, or milestone into a running model (EVALUATION.md
Model presentation — showing a live score would steer the model
toward the metric instead of the fort). Scores are read after the
run, via `score_run.py` / the year manifest / the leaderboard.
The year report is a fixed shape for the human and the log,
never fed back into a running model.
