# PROOF — suggest-food-branch-slab-route

Track branch: `track/suggest-food-branch-slab-route`, base
`origin/main` `278229a` (HANDOVER: ghost-slab-chain-stone-zero
merged f53e153).
Worktree: `/home/hatch/workspace/df-agent-harness-worktrees/suggest-food-branch-slab-route`.
Scratch: `/home/hatch/workspace/df-agent-harness/scratch/suggest-food-branch-slab-route`
(display `:113`, RPC `5017`, HTTP `8801`; DF pid `10745`,
Xvfb pid `10732`, daemon pid `12622`).
Save: S1 `region2-00125-04-12-00129-07-03` (copied FROM the main
repo's save dir, never written to). Live daemon/fort untouched
throughout.

## The hole (what the fix changes)

`assembler.py::suggest`, food branch: a `dying_dwarf` item whose
dwarf is breaking, not hungry (`_dying_food_low` false — food in
stock), just did `continue`, skipping the item with no slab
attempt, so `suggest()` fell through to a later item or the
proactive cook — the exact wrong step the slab suggestion exists
to prevent. The drink branch (merged ghost-slab `b8da10a`, then
extended by ghost-slab-chain-stone-zero `f53e153`) routes the
same case to `_slab_step_suggestion` first and falls through
only when it returns None.

The fix mirrors the drink branch exactly, in its post-merge
form: the food branch now calls `_slab_step_suggestion(state,
sites, live=live, dig_site=dig_site)` and returns its result
when non-None, `continue` otherwise. Stone 0 alone no longer
blocks the slab route (the merged chain change): the step is
the dig for stone when the `dig_gate` gates pass, the held
diagnosis when they pass but no site can be named, and None
(gates failing) — then the fall-through applies as before.
No change to the drink branch, the planner rules, or
`_slab_step_suggestion` itself.

## Mid-task rebase (origin/main moved under the track)

While this track ran, the coordinator merged
ghost-slab-chain-stone-zero (`f53e153`, 13:32 UTC) into
origin/main. The branch was created from the pre-merge
`e3a102a` and rebased onto `278229a` before handoff. The
rebase conflicted in `tests/test_assembler.py` only (both
tracks added tests at the same anchor): resolved by keeping
upstream's `_slab_stone_zero_state` / `_dig_site` helpers and
three drink stone-zero tests, and re-adding the food tests
after them, reworked for the post-merge world (the food
`dig_site` threading, and the old "stone 0 → no slab" test
replaced by the gates-fail test plus three stone-zero tests
mirroring the drink ones). `src/dfagent_harness/assembler.py`
rebased cleanly; the food-branch call was then updated to pass
`dig_site=dig_site` like the drink branch.

## Tests (new, in tests/test_assembler.py, TestSuggest)

All six fail without the fix (baseline check below) except
the guard-rail one, and pass with it:

- `test_dying_dwarf_food_insane_with_ghost_suggests_slab`
  (stone 500, live=True): slab route names the memorial and
  Goden Zonurvad; no `queue_job cook` / `run the cook task`.
- `test_dying_dwarf_food_insane_with_ghost_suggests_slab_offline`
  (stone 500, live=False): "slab route lays the ghost to rest".
- `test_dying_dwarf_food_insane_stone_zero_digs` (stone 0,
  miner + dig site): `dig_to_completion`, "dig down for
  stone", `mode=down-stair`, ghost named; no cook.
- `test_dying_dwarf_food_insane_stone_zero_no_site` (stone 0,
  miner, no site): "slab blocked on stone" held diagnosis;
  no cook.
- `test_dying_dwarf_food_insane_stone_zero_mason_missing`
  (stone 0, no mason's, miner + site): the dig is suggested.
- `test_dying_dwarf_food_insane_stone_zero_gates_fail_no_slab`
  (stone 0, no able miner): no slab, no cook — fall-through
  as before; the live S1 shape.

Fixture values are the live S2 drink-branch ones (ghost Goden
Zonurvad, stone 500, site (96, 105, 175)) with the hunger half
substituted; food in stock reads edible_raw 25, above the
`_dying_food_low` warn line (15). The stone-zero helper
mirrors upstream's `_slab_stone_zero_state` (MINE labor on
citizen 0 so the dig gates pass; without it they fail).

## Baseline check

Src stashed (tests kept), targeted run
`-k dying_dwarf_food_insane`: **5 failed, 1 passed** — the
five slab-positive tests fail without the fix (the three
`dig_site=` calls fail with `TypeError` on baseline
`suggest()`, which takes no such parameter; the two
stone-500 tests fail on the missing memorial text); the
gates-fail guard-rail passes on baseline, as designed. Fix
restored; targeted run: **6 passed**.

## Live leg (S1 129-07-03 — the case presents, the slab route is gated out)

Scratch DF loaded the S1 save (GUARD 1 paused OK, GUARD 2
drink 25 OK). Live-collected state (`state-s1.json`,
`dfh-observe.py` against RPC 5017, tick 204217, paused):

- **1 citizen**: Logem Uzolònul, raving (mood 6), stress
  category 0 (breaking point).
- **11 ghosts** named (äs Oslanlumash Vathezoddom, Olon
  Medtobalod, Lòr Mebzuthkin, Zulban Rithgemesh, Mestthos
  Zassezuk, Litast Aknûnònul, Bomrek Bêngengkadol, Sazir
  Zozstukos Ralâthtîrdug, Dastot Thimshurushat, Catten
  Tiristkol, Mûthkat Gatizdumat).
- **stone 0**, drink 25, food 325 (eat-now 325), wood 83.
  Buildings: Carpenters, Still — **no Kitchen, no mason's**.
- Attention list (live `build_attention`) has BOTH halves,
  priority 0, in this order:
  - dying_dwarf thirst: "Logem Uzolònul is dying of thirst
    (thirst 60200) — insane: he will not drink reliably even
    with drink in stock, so brewing will not save him."
  - dying_dwarf hunger: "Logem Uzolònul is starving (hunger
    89912) — insane: he will not eat, so cooking will not
    save him."
  - plus breaking_dwarf ("Logem Uzolònul is raving"), 10
    justice cases, naked_dwarf, last_living_citizen,
    jail_short, distress, no_sheriff.

So S1 presents the food-branch case (dying-insane dwarf +
food in stock + named ghosts) — but the slab route is
blocked at the gates, not at stone 0: `dig_gate` on the live
summary returns `ready False` with AND without a §5 site,
hold reason "no miner able to dig — Logem Uzolònul at
breaking point (stress category 0); waiting on stress
recovery or migrants". Logem holds MINE but is at breaking
point, so `dig_allowed` fails.

Measured on the live state + live attention items, both
`live=True` and `live=False`:

- Fixed code: "Suggested action: gather the brewing
  materials first — need 1 brewable plant stack, have 0 …
  Only then queue_job brew at the still." (live=False: "…
  Only then run the brew task (POST /v1/tasks/brew).")
- Baseline code (same state, same items): byte-identical
  output, both variants.
- Fixed code re-checked after the rebase with `dig_site`
  set to the §5 site shape: identical output again.

The food branch IS reached live (the thirst item's slab
attempt returns None and `continue`s past it), attempts the
slab route, gets None (gates fail), and falls through —
exactly the designed behaviour for a blocked route. The
fix changes nothing observable on S1.

## Live gap, stated plainly

No available save presents the slab-routing leg of this
fix (a dying-insane dwarf + food in stock + a named ghost +
the dig gates passing, so the suggestion is the slab step
or the dig for stone). S1 has the dwarf, the food, and the
ghosts, but the gates fail (1 citizen, at breaking point).
S2 334-07-15 has no dying-dwarf item (per the brief's
record of the ghost-slab-chain track's legs; not re-loaded
here). The slab routing itself is therefore pinned offline
only, by the six new tests above (which fail without the
fix and pass with it). An invented live proof is not
claimed.

Two observations, out of scope, recorded not fixed:

- The RPC server wedged transiently mid-leg (handshake
  timed out for ~5 minutes while the daemon held a collect,
  then recovered on its own; `PROBE3-OK` after a retry).
  `dfh-observe.py` then collected cleanly.
- The `last_living_citizen` attention item says "0 ghost(s)
  haunt the fort" while `units.ghosts` lists 11 named
  ghosts — the count in that item's text does not match the
  ghosts section. `_slab_step_suggestion` reads the ghosts
  section (11 named), so the slab route itself is
  unaffected; the item text is a separate rendering question.

## Offline verification

- Full suite (exact AGENTS.md invocation, from the
  worktree, on the final rebased code): **7570 passed,
  2 skipped, 13 deselected, 1694 subtests passed** in
  378.41s.
- Targeted (final code): `tests/test_assembler.py -k
  dying_dwarf_food_insane` — **6 passed**.
- `ruff check src scripts tests`: **All checks passed**.
  (`ruff format --check` flags both touched files, but
  their HEAD versions flag identically — the codebase is
  not format-clean; `ruff check` is the gate and it is
  clean.)

## Teardown

- Stack recorded at
  `/home/hatch/workspace/df-agent-harness/scratch/suggest-food-branch-slab-route/stack.json`.
- `teardown_scratch.py teardown`: daemon pid 12622
  SIGTERM, exited gracefully; DF pid 10745 SIGKILLed;
  Xvfb pid 10732 SIGTERM, exited — "stack
  'suggest-food-branch-slab-route' is DOWN (all pids gone,
  ports free)".
- `teardown_scratch.py check` **exit 0** (daemon, DF,
  Xvfb all down). The other running scratch DF (pid 2431,
  insane-dig-allowed track) was never touched.
- Scratch dirs (`df/`, `state/`, `state-s1.json`,
  `snapshot-s1.json`, `stack.json`) left on disk as the
  record; the live daemon/fort were never touched.
