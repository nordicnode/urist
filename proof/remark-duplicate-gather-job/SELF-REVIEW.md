# SELF-REVIEW — remark-duplicate-gather-job (pre-push gate)

Critic's re-read of the full diff (`tests/test_actions.py` only,
+135 lines; no production code touched). The branch is a NEGATIVE:
the game dedups the duplicate itself, so the deliverable is the
observation plus a fake that models the live lifecycle and two
tests pinning it.

## What the diff does

1. `FakeGame.gather_plants` — positions a test says were gathered
   on the next tick; the plant is removed and ALL its jobs leave
   with it.
2. Tick rule in `FakeClient.call` (`SetPauseState(False)`): a
   marked plant with a job at its tile has its designation
   consumed; gathered plants remove plant + jobs.
3. Unmark else-branch (`act_plants`, shrubs only): unmarking a
   shrub whose mark was already consumed still queues its
   GatherPlants jobs for removal on ticks.
4. Two new `TestPlants` tests: the duplicate-then-gather-dedups
   test and the unmark-after-consumption test.

## Critic's checks

- **Comment/code scope mismatch (fixed):** the tick-consumption
  rule is written generally (any job at the tile, so it covers
  FellTree too) while the comment framed it as GatherPlants-only.
  The generalisation is the natural reading of the mechanism, but
  only the GatherPlants case was observed live — claiming FellTree
  consumption as observed would be an unverified fixture claim.
  Fixed by making the comment say so explicitly.
- **Broken sentence from that edit (fixed):** the first attempt
  at the comment fix ate the word "The" from the following
  sentence ("# fake spawns the job synchronously…"). Caught on
  re-read and repaired; the two new tests + ruff re-run green
  after the repair.
- **Gather removes jobs by position, not by plant:** a job of
  another type at the same tile would also be removed. Impossible
  in-game (a tile holds one plant); the fake's jobs always sit at
  their plant's `des`. Not a defect.
- **Stale-reference risk in the duplicate test:** `shrub` holds
  the live dict from `self.game.plants`; the gather tick rebuilds
  that list. The `marked` assertion precedes the gather tick, so
  the reference is live at every use. Not a defect.
- **Unmark else-branch vs `process_cancels=False`:** jobs queued
  there are only removed when `process_cancels` is True, matching
  "cancellations never land". The existing
  `test_gather_unmark_reports_unremoved_jobs_and_repauses` takes
  the changed branch (its mark is never consumed — the mark
  wait short-circuits on the synchronous job), so it is
  unaffected. Suite green confirms.
- **Sterile plants:** they never spawn jobs, so the new
  consumption rule cannot touch them; the existing sterile rule
  still governs. `test_mark_consumed_without_job_is_failure` and
  `test_mark_consumed_with_rot_reports_both` pass.
- **Chop tests:** the consumption rule also covers trees, but no
  chop test ticks after marking and then asserts `marked`, so no
  behaviour change surfaces there. Suite green confirms.
- **PROOF.md numbers re-verified against the jsonl files:**
  run 2 (92+93, BROAD_BEAN (44,94,179)): mark2 tick 109592,
  last joint sighting 110440 (848 ticks), 92 gone and 5412 on 93
  at 110654, both gone by 111081, plant still standing. Run 3
  (95+96, HEMP): gather between polls 112581 and 112646,
  jobs_after=[]. Run 4 (99+100, MUSKMELON): 99 gone between
  114051–114116, 100 gone between 114440–114503, plant standing.
  Run 5 rounds match `probe5-summary.json` exactly.
- **Negative honesty:** no production behaviour changed. The
  harness still spawns the duplicate on re-mark — now pinned as
  intended by `test_remark_jobbed_shrub_duplicates_then_gather_dedups`
  ("re-mark must spawn the duplicate (no skip)"). A future reader
  who "fixes" this by skipping jobbed shrubs will break that test
  and find the reason in its comment and in PROOF.md.
- **No scope creep:** no changes to gather-box derivation, the
  whole-field gather path, Lua helpers, or any production file.
  The fake-only change is exactly what the brief asks for a
  negative ("the test that documents the game's own dedup").

## Verification

- Full offline suite: 7470 passed, 2 skipped, 13 deselected,
  1680 subtests passed in 346.71s (2026-12-07).
- `.venv/bin/ruff check src scripts tests`: all checks passed.
- Two new tests pass in isolation (2 passed, 314 deselected).

## Teardown

Done 2026-12-07: `teardown_scratch.py teardown` killed DF pid
34182 and Xvfb pid 34168 (daemon pid 34218 was already gone);
`teardown_scratch.py check` exit 0, stack DOWN, all pids gone,
ports free. Other tracks' stacks untouched.
