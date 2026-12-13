# wood-supply — pre-push self-review

Re-read the full diff as critic before push.

- Untrusted input: `wood_supply_steps` / `score_chop_field` /
  `wood_stockpile_state` validate types throughout (bool is
  not int, malformed summary/field/box/jobbed degrade to
  []/None, never raise) — pinned by malformed tests.
  `_derive_chop_box` wraps probe failures to None (held log,
  never a guessed box, never a dead tick); journal diag is
  exception-wrapped. Safety-net wood block is
  exception-wrapped like the food-stockpile block beside it.
- Error paths: missing chop box at wood <3 = held log P2;
  at/above 3 = silence (no journal spam); stockpile site
  missing = silence (storage, not supply); failed pile
  creation retries next tick because the step is standing
  infrastructure, not floor-gated (live-proved failure mode).
- Reserve consumers checked: craft relief (surplus only),
  charcoal (surplus only), beds (barrel reserve), barrels /
  door / wall-seal are the reserve's purpose and unchanged.
  Stone forbidden-count noted as a gap, not silently fixed
  out of scope.
- No duplicated blocks: labor toggle reuses stress ranking;
  chop derivation reuses gather cache helpers
  (`_derivation_cache_fresh`, `_parse_shrub_field`,
  `_valid_shrub_field`, `_ground_levels`); stockpile state
  mirrors the food contract.
- Docs: PLANNER.md wood section matches the code (floor 10,
  P2, backlog cap, held log, reserve consumers, model P2).
  No new public endpoint; offline tests hit decide(),
  safety net, derivation and scoring directly.
- Fixtures grounded in live shapes: tick 364643 stocks /
  labors / buildings, FellTree job shape, live nearest-tree
  positions z55, forbidden-log count measured live.
- Scratch stack recorded (stack2.json) and torn down
  verified (teardown + check rc=0, ports free) before push.

Findings: none blocking. Known gaps are in PROOF.md.
