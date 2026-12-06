# SELF-REVIEW — edem-suspend-never-resume (pre-push gate)

Re-read the full diff as a critic (2026-12-06 ~23:20 UTC).
Branch `track/edem-suspend-never-resume`, 6 files, +496/−9.

## Files

- `src/dfagent_harness/survival.py` — Fix 1 (skip already-suspended
  in the suspend branch), Fix 2 (re-adoption in the resume path),
  `rebuild_eat_suspended()` (new pure function), docstring update.
- `src/dfagent_harness/planner.py` — `Journal.eat_suspend_history()`
  (new read method), `Planner.__init__` journal rebuild (Fix 3).
- `tests/test_lp13_survival.py` — 7 new tests (TestEatBoundary).
- `tests/test_planner.py` — 8 new tests (PlannerEatSuspensionTests
  + JournalDecisionLogTests).
- `proof/edem-suspend-never-resume/start_scratch.py` —
  `--save-src` option (default: pristine clean base, unchanged
  behaviour) so a checkpoint save can be restored instead.
- `STATE.md` — progress + resume point.
- New (untracked, to be added): `proof/.../PROOF.md`,
  `proof/.../scratch_client.py`, `proof/.../watch.py`.
  (`watch.jsonl` is a 5 KB poll log — NOT committed; its numbers
  are cited in PROOF.md.)

## Critic checks

- Untrusted input (model replies, HTTP bodies, Lua JSON):
  `eat_boundary_actions` already validates every field it reads
  (int hunger, dict job, int job id, bool exclusion) and the new
  code follows the same pattern — the re-adoption block checks
  `isinstance(_cur_job, dict)`, int (non-bool) `_rid`, membership
  in `EAT_SUSPENDABLE_JOBS`, and a dict `_listed` before reading
  the flag. `rebuild_eat_suspended` validates every row field
  (ok==1, str goal_key, dict kwargs, int unit/job_id) and skips
  malformed rows, never raises. `eat_suspend_history` validates
  `limit` (non-int/bool/<1 raises ValueError; huge clamps to the
  read cap) and the SQL uses only literal patterns plus a bound
  parameter — no injection surface. The `__init__` rebuild wraps
  the whole call in `except Exception` -> {} so a broken journal
  never kills startup (pinned by
  `test_rebuild_survives_broken_journal`).
- Flag check strictness: the new code uses `is True` for the
  `suspend`/`suspended` flag, matching `actions.py:2205/3319/4387`
  and the `jobs.lua` bool. Both keys are checked because the
  fixture and the live records use `suspend` while the design
  named `suspended` as well; the real key is `suspend`.
- Error paths end the right thing: Fix 1's skip `continue`s to
  the next citizen (no decision for a hungry dwarf on an
  already-suspended job — correct, he goes idle and eats).
  The re-adoption `continue`s after appending the resume (it
  never falls through to the suspend branch). The `other`
  (VG-34) skip precedes the re-adoption, so a construction
  suspension is never resumed by the eat rule (pinned by
  `test_no_readopt_when_other_rule_owns_the_suspension`).
  A job absent from the jobs list does NOT skip the suspend
  (the action fails its precondition loudly) — pinned by
  `test_malformed_jobs_list_blocks_resume_not_suspend`.
- Duplicated blocks: the re-adoption resume dict repeats the
  existing resume dict's shape (same fields, same goal_key
  form) — intentional, it IS the same decision, with a reason
  that names the re-adoption. No logic duplicated.
- Stale comments/docs: the `eat_boundary_actions` docstring
  was updated (flag check + re-adoption paragraphs). The
  `Planner.__init__` comment above `_eat_suspended` still says
  "a restart loses it, and a job suspended by us then stays
  suspended until the R2-3 diagnosis" — now STALE: the rebuild
  below it changes exactly that. Flagged (see below); the
  comment should be updated to name the rebuild.
- New public endpoint: none. `eat_suspend_history` is a
  Journal read method (offline-tested), not an HTTP route.
- The deferred import in `__init__` (`from .survival import
  rebuild_eat_suspended`) cannot go circular: survival.py has
  no harness imports at top level ("Pure functions only").
- `rebuild_eat_suspended` sort: rows without a valid int id
  sort to 0 (processed first). Their id is only used for
  ordering, never for the map — harmless.
- `start_scratch.py --save-src`: default is PRISTINE, so
  existing invocations are unchanged. The arg is a plain
  path; no new failure mode (missing dir -> exit 1, as
  before).
- Tests are grounded in live-observed values (Edëm hunger
  45840, job 15471, post-meal hunger 1019, VG-18 V25) and
  were red on baseline first (survival 4 failed/3 passed,
  planner 8 failed/5 passed) before the fix turned them
  green.

## Findings (one to fix before push)

1. STALE COMMENT (planner.py, above `self._eat_suspended`):
   "It is per daemon run: a restart loses it, and a job
   suspended by us then stays suspended until the R2-3
   diagnosis ... — see INTEGRATION-VG23.md." The rebuild
   immediately below it now recovers the map from the
   journal on restart, so "a restart loses it" is no longer
   the whole story. Update the comment to name the rebuild
   (the map is re-derived from the journal at construction;
   only a journal failure leaves it empty).

## Verdict

Finding 1 fixed (the `_eat_suspended` comment now names the
journal rebuild). No logic issue found. Suite: 7260 passed,
2 skipped, 13 deselected, 1605 subtests passed (full offline
run) + teardown file 29 passed with the daemon down. Ruff
check clean. Ready to push.
