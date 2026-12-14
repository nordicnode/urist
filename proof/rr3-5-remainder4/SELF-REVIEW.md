# rr3-5-remainder4 — pre-push self-review

Re-read the full diff as critic before push.

- Extraction fidelity: blocks moved verbatim; only
  `decisions.append` -> `out.append`, claimed reads ->
  `claimed + out`, section gates/kitchen/carpenter/clothing
  recomputed or passed in, drink:still suppression reads the
  `blocked` parameter. decide() calls at the same
  positions/order (4, 4c, 4a-family unchanged, 4b, 4d,
  section-5 stairwell, food stockpile, farm, depot).
  Full-output parity vs origin/main over 13 staged states
  identical. Now-unused decide() locals (`has_j`, `has_i`,
  `kitchen`) removed after ruff flagged them.
- Untrusted input: non-dict `depot_plan` is silence (was a
  `.get` raise in decide()); malformed stairwell `next`
  (non-int coords, missing/empty mode) is silence (was
  KeyError); non-dict clothing summary treated as
  unavailable in clothing and expansion helpers; malformed
  bed sites skip the beds family in the net rather than
  reading as "no sites" and firing make_bed; stairwell
  shelter-route gate recompute failure fails closed
  (digging held). Each net family isolated in try/except —
  a malformed input degrades to that family staying out,
  never a dead tick.
- Suppression / double-fire: `_route_suppressed` extended
  for model `build_depot` and model dig vs stairwell;
  earlier net dig deliberately does not suppress the
  stairwell (stone dig and stairwell coexist in decide() in
  different budgets — suppressing would lose the
  thread-stranded route whenever stone digging rides).
  One-build-per-tick gates in clothing/industries read
  `claimed + out`, so a model or earlier net workshop build
  sequences loom/clothier/furnace builds. Pos-collision
  guard: a net build on a pos a claimed decision took waits
  a tick (carpenter/kitchen fixed sites, bed/depot pos).
  Live check: drink chain's carpenter build suppressed
  `production:carpenter` exactly as designed.
- Budget/aging: new rows are P4/P5 like their decide()
  counterparts; they ride the same other-budget slot and
  starved-tier aging. Live legs showed deferred rows aging
  into execution (kitchen, bed, woodfurnace, charcoal,
  trousers, stairwell) without starving survival rows.
- Log volume: forge held log and farm fallow logs stay
  rule-tick only (fallow dedup set is not threaded to the
  net); no new per-tick log rate invented.
- Insane-dwarf gate: families not gated on
  `last_dwarf_insane`, matching decide() parity.
- Docs: `docs/PLANNER.md` farm bullet amended (P5 scaling
  builds joined the net) and remainder4 bullet added; the
  "every enumerated family rides" claim matches the audit
  enumeration, with held/fallow logs named as the only
  rule-tick remainder. Memorial slab 4a not claimed.
- Tests: 27 new tests pin net behaviour per family
  including suppression and malformed inputs; fixtures from
  live observe dump shapes and live clean-base clothing
  shapes. One planner executed-set expectation updated for
  the genuine behaviour change; one farm test flipped to
  assert the P5 build rides. No test weakened to pass.
