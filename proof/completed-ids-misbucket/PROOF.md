# Proof — `_completed_ids` cross-type mis-bucket

Track: `track/completed-ids-misbucket` (branch off `origin/main` `6a2a761`).
Worktree: `~/workspace/df-agent-harness-worktrees/completed-ids-misbucket/`.
Scratch stack: display `:116`, RPC `5016`, HTTP `8801`, save
`region2-00125-04-01` (clean base), loop paused, diary off.
All live work VM-side on scratch forts only. Mikey's machine was
asleep throughout; nothing was deployed live, nothing was woken.

## The bug

`DiffDetector._completed_ids` (`src/dfagent_harness/events.py`) was
`dict[int, int]` — bare job id → poll index. A watcher
`JOB_COMPLETED` for job N (type T1) lands in it; a different-type job
later reuses id N (a save reload re-bases the id counter) and
vanishes within 20 polls (`_COMPLETED_MAX_AGE`); the diff looked the
id up bare and bucketed the vanished job "completed" — wrong bucket,
not an absent outcome.

## The fix

`_completed_ids` is now `dict[int, tuple[Optional[str], int]]` — job
id → (type key or `None`, poll index). `note_completed` (untyped)
stores `(None, poll)` — a wildcard, preserving the pinned
untyped-corroboration behaviour. `note_watcher_completions` stores
`(key, poll)` on its typed branches and `(None, poll)` where the
completion has no usable type. `_diff_jobs` corroborates only when
the stored type is `None` or equals the vanished job's
`_job_type_key`; on a type mismatch it deletes the stale entry and
falls through to cancels/vanished. Strict on `"?"`: a missing/blank
job type never matches a typed corroboration. `docs/EVENTS.md`
updated to state the type match. Files: `src/dfagent_harness/events.py`,
`tests/test_events.py`, `docs/EVENTS.md`.

## Live repro procedure (`proof/completed-ids-misbucket/prove.py`)

The repro is a two-daemon relay on one scratch fort:

1. **Phase A (old daemon up):** designate one Dig tile (job A, id 87)
   and a 3-wide Dig corridor west into solid rock
   `(30,56,177)-(79,58,177)`; the miners dig ~52 Dig jobs in ~45 s.
   Their ids (87..~137) are the stale-completion map.
2. Stop the old daemon (wait for the PROCESS to exit, not just
   health-down — its graceful shutdown holds port 8801 ~30 s after
   it stops answering; starting the new daemon on the merely-quiet
   port fails with EADDRINUSE).
3. Reload the same save — the job-id counter re-bases to 87.
4. **Phase B (daemon down, game paused):** mark the near-fort shrub
   box `(95,105,175)-(114,124,175)` (set 1, 33 jobs), unmark, mark
   again (set 2, 25 jobs). Two jobs per shrub: when a dwarf gathers
   a shrub one completes legitimately and its duplicate drops with
   no completion row — the drop is the signal. B = 44 jobs,
   ids 96..147.
5. **Start the new daemon on the OLD state dir with
   `drain-offset.json` deleted** (the offset-lost replay path). The
   first drain replays the whole watcher log from byte 0 and the
   detector is unseeded, so every pre-baseline completion
   corroborates into `_completed_ids` (poll 0).
6. **Gather run:** unpause (re-unpausing on every outcome check,
   because the loop-paused daemon re-pauses the game ~18 s after
   each unpause). Dwarves gather the shrubs; each gather completes
   one job and drops its duplicate; the daemon counts the outcomes.
7. **Analysis (join, no assumptions):** `stale[id]` = last
   `JOB_COMPLETED` type per id in the watcher log before the new
   daemon started; `legit` = B jobs with a GatherPlants row;
   `dropped` = B jobs with no row. Pre-fix expectation: completed
   == #dropped-with-any-stale + #legit. Post-fix: completed ==
   #dropped-same-type + #legit.

Three findings that shaped the procedure (each verified live, each
cost a failed run):

- **A fresh state dir never replays.** `drain_start_offset` starts
  a fresh dir's first drain at the log's end and the detector is
  seeded-empty, so the new daemon never sees the stale completions
  at all. The first full run on a fresh dir counted 47 completed ==
  47 log rows — zero mis-buckets — because `_completed_ids` was
  never seeded. The replay happens only on the offset-lost path:
  a state dir with journal history but no valid drain offset.
- **GatherPlants jobs do NOT leave the list on unmark.** The docs'
  "cleanup" reading is wrong; what the live test saw was a dwarf
  gathering the shrub. A far batch (z=124 shrubs) sat 83/84 listed
  after ~11,000 unpaused ticks; a near batch's exits were all
  legitimate gathers. FellTree and Dig jobs never leave either.
  The duplicate-drop (mark/unmark/mark) is the exit that produces
  row-less vanishings.
- **The corroboration window is 20 polls.** The stale entries
  seeded at poll 0 age out after 20 polls (~2–3 min), so the
  gather run must finish inside it — hence the small (~20-shrub)
  box and the Dig corridor fattening the stale map to 29
  cross-type reuses (autonomous completions alone left only 6
  stale ids in 180 s).

## Live results

### Pre-fix (`prove-results-prefixed.json`, `prove-prefixed-run.log`)

- B: 44 GatherPlants jobs, ids 96..147; join: cross-type stale 29,
  same-type 0, no stale 15.
- New daemon store at baseline: GatherPlants
  `queued=44, completed=0, cancelled=0, vanished=0`.
- Final: GatherPlants `queued=44, completed=41, cancelled=0,
  vanished=3`. Window reconciles (44 = 41 + 0 + 3).
- Legit B completions (log rows): 33. Dropped B (no row): 11, of
  which 8 carried a cross-type stale entry
  (`[99, 131, 134, 135, 137, 138, 143, 146]`).
- **Verdict: `mis-bucket-observed`** — observed completed 41 ==
  pre-fix expectation 41 (8 dropped-cross + 0 dropped-same + 33
  legit), not the post-fix 33. The 8 dropped cross-type jobs were
  counted completed; only 3 drops (no stale entry) counted vanished.

### Post-fix (`prove-results-postfixed.json`, `prove-postfix-run.log`)

- Same procedure, same B size (44 jobs, ids 96..147; cross 29,
  same 0). Run-to-run variation in which shrubs dwarves gather
  vs drop: legit 31 (was 33), dropped 13 (was 11), dropped-cross 9
  (was 8).
- Final: GatherPlants `queued=44, completed=31, cancelled=0,
  vanished=13`. Window reconciles (44 = 31 + 0 + 13).
- **Verdict: `fixed`** — observed completed 31 == post-fix
  expectation 31 (0 dropped-same + 31 legit), not the pre-fix 40
  (9 dropped-cross + 31 legit). All 9 dropped cross-type reuses
  (`[99, 113, 131, 134, 135, 137, 138, 143, 146]`) counted
  vanished, not completed.

## Known residuals (not fixed here)

- **Same-type id reuse within 20 polls** is still
  indistinguishable: a completion and a reuse of the same type
  under the same id carry no signal that separates them. The fix
  only separates different types. Documented in the
  `_completed_ids` comment.
- **`unit_death:{uid}` id-only dedup key** is out of scope: it is a
  different structure (unit-death event dedup, not job
  corroboration) and the fix does not touch it.

## Offline suite + lint

- Exact offline invocation (AGENTS.md): `.venv/bin/python -m pytest
  tests/ -q --ignore-glob='tests/*_live.py' -k "not
  TestBriefingsLive and not TestCatalogLive and not
  TestDiagnoseLive and not TestSitesLive and not TestTasksLive and
  not TestWikiLive"` → **7448 passed, 2 skipped, 13 deselected,
  1687 subtests passed** (309 s). Run before the two final
  test-cleanliness edits (fresh list literal for the second cycle;
  hoisted `_state` helper out of the subTest loop); the affected
  class was re-run after them: `TestDiffDetectorJobAccounting`
  **33 passed, 10 subtests passed**.
- `ruff check src/ tests/` → **all checks passed**. `ruff format`
  would reformat both files, but the diffs are pre-existing style
  (verified: the same files fail `ruff format --check` on the
  unmodified tree); CI runs `ruff check` only per `ruff.toml`, and
  none of the format diff hunks touch the changed lines.
- Pinned behaviour preserved: `test_watcher_completion_counts_as_completed`
  (`note_completed([7])` still corroborates a typed FellTree job)
  passes, as do the three new tests
  (`test_typed_completion_does_not_corroborate_other_type`,
  `test_typed_completion_corroborates_same_type`,
  `test_malformed_job_type_against_typed_and_untyped` — 5
  malformed-type cases × typed/untyped = 10 subtests).

## Teardown verification

- Scratch stack torn down with
  `.venv/bin/python scripts/teardown_scratch.py teardown --stack
  ~/workspace/df-agent-harness/scratch/completed-ids-misbucket/stack.json`:
  daemon pid 63886 (SIGTERM, exited gracefully), DF pid 63499
  (SIGKILLed), Xvfb pid 62088 (SIGTERM, exited) — **stack DOWN (all
  pids gone, ports free)**.
- Verified by hand afterwards: no `dfh.py` / `Dwarf_Fortress` /
  `Xvfb` processes for this track remain, ports 8801/5016 free, no
  `:116` socket. (An Xvfb `:117` + DF that remain belong to another
  track, started 11:01 — not touched.)
- Merge-gate check: run `teardown_scratch.py check --stack
  <stack.json>` before merging; exit 0 = down.
