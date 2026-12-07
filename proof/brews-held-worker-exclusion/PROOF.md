# brews-held-worker-exclusion — PROOF

## Verdict

**The brief's named refinement was NOT applied, deliberately, and
the double count it was meant to fix is already gone.** Verification
from the code showed the refinement (exclude `worker != None` from
the queued side of the held count) is unsafe as specified: it
under-counts a real brew whenever the citizen read has not landed,
which flips the guard's safe direction — it would let the guard
allow a brew that cannot land. The observed shape (queued 7,
in-flight 1, held 8 with 7 real brews) is already fixed on
`origin/main` by job-id dedupe, and this track pins that fix plus
the rejection of the worker exclusion with new regression tests.
No production code changed; only tests were added.

## 1. Which side carries the worker field

Verified from the Lua collectors, not assumed:

- **Queued side only — `src/dfagent_harness/lua/jobs.lua:117-134`.**
  Each world-list entry carries `worker`, the claiming dwarf's unit
  id, read from the job's `UNIT_WORKER` general_ref (`nil` when no
  dwarf has taken the job). The entry also carries `id` (the df.job
  id), `job_type`, and `reaction`.
- **In-flight side carries no worker field —
  `src/dfagent_harness/lua/units.lua:175-191`.** A citizen's
  `current_job` carries `id`, `job_type`, and `reaction` only.
  The citizen's own `id` is the worker, implicitly. So the only
  place a worker exclusion could even apply is the queued side,
  exactly as the brief framed it.

## 2. The double count is already fixed — by job id, not by worker

Commit `43fd6b3` ("Count a claimed brew once: dedupe brews_held by
job id", 2026-12-05, ancestor of this branch's base `8f95efb`)
fixed the observed shape in `materials.held_count`
(`src/dfagent_harness/materials.py:703-755`): the queued side's
job ids are collected, and an in-flight job whose id is already
queued is skipped. A claimed-but-not-started brew is in both
lists with the *same* df.job id, so it counts once. An id-less
job (an old collect) cannot be deduped and is always counted, so
the count never under-counts a real brew — the never-under-counts
rule, kept.

## 3. Why the worker exclusion is wrong

Three independent reasons, all grounded in the code:

1. **It under-counts when the citizen read has not landed.**
   A queued brew with `worker` set but no citizen carrying it
   yet is a real brew holding a barrel and a plant stack.
   Excluding it drops held to 0 for that brew and reopens the
   duplicate-brew hole (run #12: 4 brews queued against 2 empty
   barrels). Pinned by the pre-existing
   `test_brews_held_counts_worker_set_queued_brew` and by the new
   guard-level `test_worker_set_queued_brew_still_blocks`.
2. **The worker field is not a reliable claim signal in the
   other direction either.** `daemon.py:941` (and
   `daemon.py:8947`): "jobs.lua reports worker=None even for a
   CLAIMED PlantSeeds job, so the stall signal is the job-id
   set alone — never the worker." A claimed brew whose `UNIT_WORKER`
   ref has not landed reads `worker=None`, so the exclusion would
   not remove it from the queued side at all — the double count
   it was meant to fix survives exactly when the ref is absent.
3. **On the observed shape it is a no-op when the ref has
   landed.** If the claimed brew's queued entry carries
   `worker=100`, excluding it drops the queued count 7 → 6 while
   the in-flight side still counts 1 — total still 7. The
   exclusion changes the number only in the case where it is
   wrong (case 1) and never in the case where it would help
   (case 2). The id dedupe is correct in all three cases.

## 4. Negative control (the exclusion, tried and reverted)

The exclusion was applied temporarily to `held_count` (skip
queued entries with `worker is not None`), the tests run, and
the change reverted with `git checkout` — `git diff` afterwards
shows only the two test files. Under the exclusion exactly 2
tests failed, both reading held 0 instead of 1:

- `test_brews_held_counts_worker_set_queued_brew`
  (pre-existing)
- `test_worker_set_queued_brew_still_blocks` (new)

The two new 7-shape guard tests still passed under the
exclusion, confirming reason 3 above: the exclusion does not
move the observed shape's number at all.

## 5. The three consumers — all funnel through `held_count`

Checked all three named consumers plus every other reader.
`held_count` / `brews_held` semantics did not change, so no
consumer changes meaning; the list below is the audit trail:

| Consumer | Location | Reads | Effect of this track |
|---|---|---|---|
| Planner `_held_brews` | `planner.py:621-647` (used `:721`, `:760`) | `held_count` ×2 reactions, off summary `jobs` + `citizen_list` | None — same function, same count |
| `queue_job` fail-fast | `actions.py:4419-4425` | `held_count(jobs, units, spec job_type/reaction)` → `check_job(..., already_queued=...)` | None |
| Daemon task guard | `daemon.py:12207-12217` | `brews_held(state)` → `check_job("brew", ..., already_queued=already_held)` | None |
| Snapshot Stocks head | `assembler.py:832-838` | `brews_held` (remaining-brews line) | None |
| Suggestion blockers | `assembler.py:3682` | `brews_held` | None |
| Brew opportunity | `assembler.py:3849` | `brews_held` | None |
| Affordances `_brew` | `affordances.py:396` | `brews_held` | None |
| Materials line | `materials.py:1016` | `brews_held` | None |

The guard's safe direction is preserved: after this track the
guard still never allows a brew that cannot land — a claimed
brew counts once by id, a worker-set brew with no citizen read
still counts, and an id-less job still counts on each side it
appears on (fail-open, never an under-count).

## 6. New tests

- `tests/test_materials.py`
  `TestCheckJob.test_brews_held_counts_claimed_brew_once_with_worker_set`:
  queued ids 1–7 with the claimed entry (id 7) carrying
  `worker=100`, in flight id 7 → queued 7, in-flight 1,
  held 7.
- `tests/test_daemon.py` `TaskBrewGuardTests` (helper `_state`
  gained an optional `queued_workers` parameter, mirroring
  `queued_ids`):
  - `test_observed_shape_seven_queued_one_claimed_allows_eighth`:
    the brief's exact shape — queued 7 (ids 1–7), in flight id 7,
    stock for exactly 8 brews → held 7, guard allows the 8th
    (`act` called once, "brew x1 completed on building #8").
    The refuse/allow boundary moved by exactly the
    double-counted 1 (before the id dedupe it counted 8 held
    and refused).
  - `test_observed_shape_seven_held_refuses_at_stock_seven`:
    same shape, stock for exactly 7 → held 7, guard refuses.
    The boundary moved by 1, not to zero.
  - `test_worker_set_queued_brew_still_blocks`: queued brew
    id 42 with `worker=100`, no citizen carrying it, stock for
    exactly 1 → held 1, guard refuses. Pins the rejection of
    the worker exclusion at the guard.

## 7. Suite + ruff

- Targeted (before): 26 passed
  (`test_materials.py` + `test_daemon.py`, `-k "TestCheckJob or
  TaskBrewGuardTests"`).
- Targeted (after adding the 4 tests): 30 passed.
- Negative control: 2 failed under the temporary exclusion,
  reverted, 30 passed again.
- Full offline suite (exact AGENTS.md invocation):
  **7473 passed, 2 skipped, 13 deselected, 1680 subtests passed
  in 316.69s.**
- Ruff: `ruff check` on `src/dfagent_harness` plus the two
  touched test files: **All checks passed** (ruff 0.17.6).
  A repo-wide `ruff check .` reports 40 errors, all in
  pre-existing `proof/` scratch scripts from other tracks
  (e.g. `proof/frozen-tick-guard/`, `proof/daemon-poller-unpause/`);
  none in `src/`, `tests/`, or this track's files, and none
  touched by this diff.

## 8. Live scratch demo

**Not run.** The brief makes the offline tests the bar and the
live demo the confirmation. No behaviour changed in this track —
the double-count fix being pinned was already live-proven by
commit `43fd6b3` (2026-12-05) — so a scratch run would only
re-observe the already-pinned numbers (held 7 on the 7/1 shape)
at the cost of a full scratch-stack setup and a ~2600-tick brew
wait. The new tests pin the same numbers offline, and the
negative control proves they bite on exactly the change the
brief named. No scratch stack was started.

## 9. Teardown verification

No scratch stack was started, so there is nothing to tear down.
No DF, daemon, or Xvfb process was started by this track; the
live S2 daemon/fort and the year-run-336 stack were never
touched, and Mikey's machine was never contacted.

## 10. Self-review

`proof/brews-held-worker-exclusion/SELF-REVIEW.md` — pre-push
self-review gate, logged before the push.
