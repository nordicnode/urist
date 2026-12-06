# SELF-REVIEW — rule-1e2-per-kind-able-check (pre-push)

## Scope

- In scope: `src/dfagent_harness/survival.py` construction-boundary code
  and its tests, plus the proof scripts under
  `proof/rule-1e2-per-kind-able-check/`. No change to the map, suspend/resume
  mechanics, VG-34 guard, or timeouts. Verified by `git status` / `git diff`
  before commit: the code commit touches exactly `survival.py` and
  `tests/test_lp13_survival.py`; the proof commit adds only the proof dir,
  `PROOF.md`, `STATE.md`, `SELF-REVIEW.md`.
- No live daemon (8766) or live fort S2 touched at any point; all live work
  on the own scratch DF (:107 / RPC 5007 / daemon 8792). No merge, no deploy.
- No credential touched, rotated, or re-issued. Scratch LLM work: none
  (rule-only decider; no LLM calls in the proof).

## Correctness

- The per-kind resolution reuses the existing pending-job → workshop-center
  → subtype → kind path; unmapped kinds still fail open (any sane citizen
  able for THAT job), preserving `test_mapped_plus_unmapped_keeps_old_behaviour`.
- The suspend branch suspends a citizen only for uncovered pending jobs he
  is able for; the reason's `pending_ids` names only those jobs.
- No existing test pinned the union behaviour — checked by reading the
  two-kinds tests before changing anything. The 5 new tests encode the
  per-kind contract directly (cross-holder cases in both directions).
- Fixtures use live-observed values: Bembul #13525 sole CLOTHESMAKER,
  Kib #13524 sole CARPENTER, workshop sites from the daemon's verified list,
  willow wood (probe_material WOOD 199, BOULDER 0).

## Verification (honest numbers)

- Live run 5 exit 0; both phases: BASE silent, FIXED one own-kind suspend,
  busy holder took his construction, idle holder took his own, both cleared.
  Firing ticks: phase 1 120596 (clothier 13672 / carpenter 13673), phase 2
  114271 (carpenter 13459 / clothier 13460).
- Offline suite exact invocation: 7045 passed, 2 skipped, 13 deselected,
  1521 subtests, 232.52s. TestConstructionBoundary 42 passed, 54 subtests.
- Ruff check clean. `ruff format` not used (not the repo style).
- Mutation check via `git stash` of `survival.py` only: 4/5 new tests fail
  on BASE; the 2 "both holders" tests pass on BASE too (regression pins).
- Gaps recorded in PROOF.md, not hidden: resume leg never fired live;
  mason not covered live; runs 2–4 failed for documented reasons with
  fixes applied (conjunction wait, stale-skip, site fallback).

## Push plan

- Fetch first, never force-push. Push branch
  `track/rule-1e2-per-kind-able-check` to origin. Coordinator merges.
