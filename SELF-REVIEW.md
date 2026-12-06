# SELF-REVIEW.md — workshop-construction-labors-map (pre-push)

## What changed

- `src/dfagent_harness/actions.py`: `WORKSHOP_CONSTRUCTION_LABORS`
  extended from 2 kinds (clothier, forge) to 12: +carpenter
  (CARPENTER), kitchen (COOK), craftsdwarf (WOOD_CRAFT), loom
  (WEAVER), bowyer (BOWYER), tanner (TANNER), leatherworks
  (LEATHER), jeweler (CUT_GEM), mason (MASON), mechanic
  (MECHANIC). Each entry carries a comment citing the live
  grounding (claimer, tick offset, building id) and the kinds
  deliberately left unmapped (VG-55: still, farmers, butcher,
  ashery; ungroundable: dyer, magmaforge). No other production
  code changed — the affordance own-labor gate reads this map,
  so it now covers the 10 new kinds automatically.
- `tests/test_actions.py`: 14 new TestBuild cases (10 fail-fast,
  one per newly mapped kind; 4 VG-55 no-gate cases for still,
  farmers, butcher, ashery). 5 existing tests updated, all
  consequences of the map extension, none weakening a check:
  - `test_build_no_construction_labor_builds_anyway` now builds
    a still (VG-55, unmapped) instead of a carpenter (now
    mapped — the old premise is false for carpenter).
  - The 4 VG-34 pending-workshop tests seed a WOOD_CRAFT holder
    in `_seed_pending` (craftsdwarf is mapped; the guard path
    fail-fasts with no holder, and those tests are about the
    guard/wait, not the labor gate).
- `tests/test_affordances.py`: 5 tests updated to hold the newly
  mapped labors where the test isolates a different gate
  (all_kinds_ready, clothier/forge_labor_blocked,
  stone_kinds_blocked), and `test_unmapped_kind_has_no_gate`
  now asserts the still-unmapped VG-55 set instead of mason/loom.
- `tests/test_assembler.py`: `test_fit_applies_cut_order` uncut
  total 1569 -> 1712 (+143, the five new own-labor gate clauses
  in the Affordances build line on that fixture state). Snapshot
  text, not catalog drift; catalog pins untouched.
- Proof + driver (not shipped as product code):
  `proof/workshop-construction-labors-map/` — `verify.py`
  (driver), `verify.jsonl` (raw log), `PROOF.md`, `start_scratch.py`,
  `census.py`, `scan.py`, `probe_materials.py`, `dig_stone.py`,
  `dig_more.py`, `dig_big.py`, `dyer_wood.py`.

## Uniform bar

- Live verification: all 16 kinds attempted live on scratch
  (see PROOF.md). 10 grounded (claim by the enabled citizen +
  stage 3), 4 VG-55 (claim by a labor-less dwarf + stage 3),
  2 ungroundable with the cause recorded (dyer mat NONE both
  materials; magmaforge cancelled, no magma on the fort).
  Live fail-fast re-verified after the map change on the
  restarted scratch daemon (worktree code): jeweler and mechanic
  builds refuse fast naming CUT_GEM / MECHANIC, nothing placed.
- Offline suite (exact AGENTS.md invocation): 6986 passed,
  2 skipped, 13 deselected, 1519 subtests passed, 0 failed.
- Ruff: `ruff check` clean on the changed files. `ruff format
  --check` fails on these files on the BASE too (pre-existing
  catalog style drift) — not introduced by this change, and the
  repo gate is `ruff check`.
- Catalog pins re-measured: full 43570 / cap 43600 (headroom 30),
  live 37615 / cap 37700 (headroom 85) — unchanged from the
  prior track, no cap move needed.
- Fixtures: no fixture values changed. The new tests use the
  existing FakeGame (default WOOD material; BOULDER/BLOCKS
  seeded where the kind needs them, same shape as the forge test).
- No dig-now, no UI keystrokes, no live daemon/fort touched
  (scratch :102/5002/8787 only). DF 0.47.05 throughout.

## Risks and limitations (honest)

- Multi-candidate kinds stop at the first grounding; the map
  entry is the proven labor only. Untested: STONE_CRAFT /
  BONE_CARVE / GLASSMAKER (craftsdwarf), ENCRUST_GEM (jeweler),
  FORGE_ARMOR / FORGE_FURNITURE / METAL_CRAFT (magmaforge —
  untestable here). A fort where only an untested labor is held
  will fail-fast a kind the game might allow. This is the
  honest-partial tradeoff the brief demands; the untested
  candidates are named in PROOF.md and the map comment.
- The bowyer grounding re-enabled the labor on the original
  holder (Kib) rather than a never-held citizen — valid (same
  shape as the clothier precedent), but weaker than the fresh-
  citizen groundings for the other kinds.
- The mechanic grounding's build took 8689 ticks from claim to
  done, most of it frozen by the liaison meeting; the claim
  evidence itself is clean (+329 ticks).
- The dyer and magmaforge are unmapped, so the affordance gate
  will not warn for them (fail open, old behaviour). That is
  correct for the dyer (unbuildable) but the magmaforge would
  gate on a forge labor on a fort WITH magma — unproven here.
- One citizen died during the runs (48 -> 47); the dead dwarf
  was not a unique holder for any remaining kind, and the driver
  resolves holders live per kind, so no result depends on it.
- The map comment is long (it carries per-kind evidence). It
  follows the existing comment style for clothier/forge.

## Not done (by design)

- No merge, no deploy. Branch pushed for the coordinator.
- No cron changes, no coordinator spawned, no live state touched.
- The scratch daemon was restarted with the worktree code for
  the live re-verification; it stays on the scratch rig
  (:102/5002/8787) and must not be confused with the live
  daemon (8766).

## Fix: VG-34 fixtures for holder-first + WOOD_CRAFT (2026-12-06, de5453f)

Coordinator gate on the test-merge tree (branch into origin/main
a27598c) failed 33 tests (11 FAILED + 22 SUBFAILED, all VG-34 /
rule-1e2 construction-boundary tests in tests/test_planner.py and
tests/test_lp13_survival.py). Root cause: the fixtures' pending
craftsdwarf workshop is now a mapped kind (craftsdwarf ->
WOOD_CRAFT, live-grounded this track), and rule 1e2's holder-first
change (42f3889, merged to main after this branch forked at
1ed5019) suspends only the own-labor holder for a mapped kind.
The fixture citizens held CARPENTER/MASON, not WOOD_CRAFT, so no
suspend fired. The map and the rule are right; the fixtures
encoded the refuted VG-55 premise for craftsdwarf ("no
construction labor gates uptake"). Test-only change — no src/
touched, no map/rule/production behaviour changed.

- tests/test_planner.py: `_construction_state` default labors now
  ["MINE", "HAUL_STONE", "CARPENTER", "WOOD_CRAFT"] (docstring
  cites the PROOF.md grounding: phase A expired unclaimed 3255
  ticks with all four craft labors off on all 9 holders; phase B
  Bembul #13525 claimed in 477 ticks, built stage 3 in 4455
  ticks); new `subtype` parameter (default "Craftsdwarfs") so a
  test can swap the pending kind. `test_suspends_without_
  construction_labor` now uses a still (genuinely unmapped VG-55:
  Cog #5075 built still #45 with no BREWER, stage 3 in 2747
  ticks) instead of the craftsdwarf workshop. The other failing
  tests (DecideConstructionBoundaryTests re-suspend subtests,
  DecideSuspendedConstructionTests no-log, the three
  PlannerConstructionSuspensionTests tick tests) ride on the
  fixture and pass unchanged.
- tests/test_lp13_survival.py: `_construction_citizen` default
  labors now ("CARPENTER", "WOOD_CRAFT"); class docstring updated
  to the live grounding; new `_still_workshop` (subtype "Still",
  VG-55 unmapped) and `_mason_workshop` (subtype "Masons", mason
  -> MASON) fixtures. `test_suspends_without_construction_labor`
  now uses the still. `test_mason_holder_suspends` is re-aimed at
  a mason pending job, plus a negative half: the same MASON holder
  is NOT suspended for a craftsdwarf job (WOOD_CRAFT, not MASON).
  `test_no_suspend_when_any_citizen_idle` now needs an idle
  WOOD_CRAFT holder (the old CARPENTER / MINE-BREWER idle citizens
  do not count under holder-first — that is why the test passed
  vacuously before, and why it would have failed once the fixture
  held WOOD_CRAFT); new `test_idle_non_holder_does_not_block_
  holder` pins the idle-gate scoping for the mapped kind. The
  malformed-map / re-suspend subtests ride on the fixture and pass
  unchanged. No check was weakened: every suspend assertion still
  asserts a suspend (with an able holder), every no-suspend still
  asserts no-suspend for the right reason.
- Validation was done on a simulated test-merge tree (temp
  worktree /tmp/wclm-gate, origin/main a27598c merged with this
  branch — the branch alone cannot validate the fix, its src
  predates holder-first and would pass vacuously). The test files
  merged with no conflict; SELF-REVIEW.md / STATE.md conflicted
  (whole-file rewrites on both sides) and were resolved
  branch-side in the temp tree only. Affected files
  (test_planner.py + test_lp13_survival.py) on the merged tree:
  547 passed, 296 subtests passed, 1 failed — the single failure
  is test_mapped_plus_unmapped_keeps_old_behaviour, which exists
  ONLY on main (added by 42f3889) and still uses the craftsdwarf
  workshop as its unmapped half. It is fixed by the same still
  swap, verified in the gate tree (test_lp13_survival.py 142
  passed, 204 subtests passed after the swap) — but the test does
  not exist on this branch, so the swap cannot be in this commit;
  the coordinator must apply it on main / at merge time (exact
  patch in the fix agent's handoff report). With the swap applied,
  the full offline suite (exact AGENTS.md invocation) is green:
  7040 passed, 2 skipped, 13 deselected, 1521 subtests passed,
  0 failed, in 233.49 s. (Gate was 33 failed / 7028 passed /
  1499 subtests; +12 passed is the 11 FAILED fixed plus the 1 new
  test, +22 subtests is the 22 SUBFAILED fixed.)
- Ruff: `ruff check` clean on both changed files (ruff 0.17.6).
- No live verification needed (test-only change); no daemon or
  live fort touched.
