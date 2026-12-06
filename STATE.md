# STATE — affordance-own-labor-gate

Branch `track/affordance-own-labor-gate`, base origin/main `dc0aec9`.
Worktree `/home/mikey/urist-worktrees/affordance-own-labor-gate`.
Status: fix implemented + live-proved BEFORE/AFTER + tests green
(full suite green 6958 passed, 0 failed).

## Diagnosis (from evidence, before any code change)

The clothier/forge fail-fast (`d67d48c`) is live, but the model
only learns the gate by proposing the build and getting ok=0.
The affordance layer exists so the model knows BEFORE failing.
The question was whether the layer can see the gate's inputs
per tick — it can, with no new snapshot section and no new
snapshot input.

### Where the gate lives

- `actions.WORKSHOP_CONSTRUCTION_LABORS` (the single source of
  truth): `clothier -> (CLOTHESMAKER,)`, `forge ->
  (FORGE_WEAPON, FORGE_ARMOR, FORGE_FURNITURE, METAL_CRAFT)`.
  Unmapped kinds fail open; insane holders (mood 5/6/7, VG-14)
  don't count; unknown pool fails open; a holder whose mood
  field is missing reads as sane. (`actions._construction_labor_holders`,
  `actions._fail_fast_no_construction_labor`.)
- The gate's fail-fast text: "no citizen holds {labors} — a
  {kind} workshop's construction job can only be claimed by a
  dwarf with one of those labors; enable {labors[0]} on a dwarf
  first (labor_toggle) and retry".

### What the affordance layer already has

- `affordances.affordance_items(state, ...)` is computed per
  tick over the FULL collect (the planner's full state, and the
  snapshot route's fresh collect) — NOT the poller's lite state.
  Verified live the hard way: `/v1/state` returns the lite
  poller state, whose citizens carry NO `labors` key at all; the
  full collect (`observe.collect`) carries `labors` + `mood` per
  citizen (emitted by `lua/units.lua`, validated by
  `observe.py`). The first verify run failed its census on
  `/v1/state` for exactly this reason; the census was moved to
  a direct-RPC full collect.
- The existing `build` family (`affordances._build`) is the
  composite over `_BUILD_KINDS` and already groups kinds by
  material shortage in its detail. It is the slot: no new family
  (a workshop family does not exist, and the gate is a property
  of the build kinds, not a separate action).
- Precedent for reading citizen labors in this module:
  `_gather` reads `state["units"]["citizens"][i]["labors"]` for
  HERBALIST the same way.

### Design (decided from the diagnosis, not assumed)

- New helper `_own_labor_block(state, kind) -> (blocker,
  unblock) | None`: the same verdict as
  `actions._construction_labor_holders`, read off snapshot
  state. Lazy-imports the map from `.actions` (like
  `_free_site`'s lazy assembler import), so the module stays
  importable without actions. Fail-open exactly like the gate:
  unmapped kind → None; unknown pool (no units section, no
  citizens list) → None; missing mood → sane. Insane-only pool
  → BLOCKED, the same side as the gate (the gate refuses that
  build, so the line says so too).
- `_build` checks the gate ONLY for material-ready kinds: a
  kind already blocked on material names the material shortage,
  not the labor. A labor-blocked kind leaves the ready list and
  its clause joins the detail:
  `clothier blocked (no citizen holds CLOTHESMAKER — enable
  CLOTHESMAKER on a citizen first (labor_toggle))`.
  Holder present → nothing new (no AVAILABLE line: the existing
  pattern states availability only via the ready list).
- If the ready list empties on labor alone (unreachable with
  the current two-kind map — every mapped kind shares its
  material with an unmapped kind — but the verdict is the labor
  unblock when the map grows), the family is BLOCKED with the
  labor unblock. Tested by stubbing the helper, with a comment
  that no labor mapping is asserted there.
- Render: the clause rides the build detail, so it appears in
  the full snapshot and is dropped by the compact form exactly
  like material-blocked kinds (verdicts survive, prose does
  not — consistent, not a special case).

## Change

- `src/dfagent_harness/affordances.py` (+102): `_INSANE_MOODS`,
  `_own_labor_block`, `_build` split + detail clauses, module
  docstring build evidence + FAMILIES comment.
- `tests/test_affordances.py` (+147): healthy-fixture citizens
  now hold CLOTHESMAKER + FORGE_WEAPON (the holder-present
  control); TestBuild gains clothier-blocked, forge-blocked,
  insane-holder, unknown-pool-fails-open, only-labor-blocked;
  new TestOwnLabor pins the helper contract (unmapped, holder,
  no-holder text for both kinds, insane moods 5/6/7, missing
  mood sane, unknown pool).
- `tests/test_assembler.py` (+12): TokenAccountant uncut-total
  pin re-measured 1490 → 1569 (+79, the two clauses on a
  fixture whose citizens hold no labors) with the
  deliberate-addition comment, per the 1465/1490 precedent.
- No change to the gate, the map, the build path, the catalog,
  any timeout, any guard. Affordance text only.

## Live proof (summary; full text in proof/affordance-own-labor-gate/PROOF.md)

Same pristine 337-04-08 scratch fort (own tree / :104 / RPC
5004 / daemon 8789 / loop paused; live daemon/fort untouched).
Census: sole CLOTHESMAKER holder Bëmbul Ustuthvúsh id 13525
mood -1; no forge-labor holder on the fort; stone 0, wood 199.

- Baseline (holder present): clothier ready, no labor clause.
- Gate live (CLOTHESMAKER off): `clothier blocked (no citizen
  holds CLOTHESMAKER — enable CLOTHESMAKER on a citizen first
  (labor_toggle))`; forge stays on the stone group.
- Same `build_workshop clothier` proposal fails identically:
  ok=False, precondition, reason names CLOTHESMAKER, 19.3 s,
  nothing placed.
- Control (CLOTHESMAKER back on): baseline line restored
  exactly, no false BLOCKED.
- In-process on the same saved gate-case state: base (dc0aec9)
  names no gate; this branch reproduces the live line
  character-identically (sites=None — see PROOF.md correction
  note on the first run's site-note-only mismatch).
- Catalog pins unchanged: full 43570 (< 43600), live 37615
  (< 37700).

## Gate

- Offline suite (exact AGENTS.md invocation): 6958 passed,
  0 failed, 2 skipped, 13 deselected, 1519 subtests passed
  in 232.36 s.
- `ruff check`: clean.
- SELF-REVIEW.md on the branch; proof under
  `proof/affordance-own-labor-gate/`.
- Do NOT merge from this track — the coordinator gates and
  merges.
