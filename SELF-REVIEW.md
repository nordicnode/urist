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
