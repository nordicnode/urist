# STATE.md — rule-1e2-per-kind-able-check

Branch: `track/rule-1e2-per-kind-able-check`
Base: origin/main `36f178b`
Status: **DONE — live-verified, awaiting coordinator merge. Do NOT merge or
deploy from this track.**

## What changed

- `src/dfagent_harness/survival.py` — `construction_boundary_actions`:
  per-kind able check. Each pending construction job resolves to its own
  kind; a citizen counts as able for THAT job only when he holds one of THAT
  kind's labors. `_mapped_labors` / `_is_able` / `idle_able` removed.
  Docstring updated to per-kind wording.
- `tests/test_lp13_survival.py` — 5 new `TestConstructionBoundary` tests
  (two mapped kinds pending: clothier + mason fixtures):
  idle-other-holder does not block; cross-holder never suspended; both
  holders busy both suspended; both idle no suspend; re-suspension is
  per-kind. No existing test updated or deleted (none pinned the union).

## Verification (all green, 2026-12-06)

- Live run 5, scratch only: phase 1 + phase 2 both gate-passed, script
  exit 0. BASE silent, FIXED exactly one own-kind suspend, both holders
  took their own constructions, both cleared. See
  `proof/rule-1e2-per-kind-able-check/PROOF.md`.
- Offline suite (exact AGENTS.md invocation): 7045 passed, 2 skipped,
  13 deselected, 1521 subtests, 232.52s.
- TestConstructionBoundary: 42 passed (37 + 5 new), 54 subtests.
- Ruff clean. Mutation check: 4/5 new tests fail on BASE union code.
- Proof: `proof/rule-1e2-per-kind-able-check/PROOF.md`, firing states
  `state-firing-phase1.json` / `state-firing-phase2.json`, summary
  `verify-summary.json`, log `verify.jsonl`.

## Commits

- `82cf47d` — code + 5 tests (not yet pushed; pushed with the branch).
- Proof commit (this state): proof scripts + PROOF.md + STATE.md +
  SELF-REVIEW.md — to be pushed with the branch; do NOT merge.

## Scratch state left behind

- Scratch DF on display `:107` / RPC 5007, paused, phase-2 fort with both
  workshops built. Daemon 8792 stopped (verify stops it at start).
  Other tracks' DFs untouched. Live daemon 8766 / live fort S2 untouched
  throughout.

## Known gaps (recorded in PROOF.md)

- Resume leg never executed live (suspended gather jobs vanish first);
  resume stays unit-test-only.
- Mason not covered live (0 accessible boulders in the pristine fort);
  per-kind logic is kind-agnostic and offline tests cover mason/forge/
  craftsdwarf.
