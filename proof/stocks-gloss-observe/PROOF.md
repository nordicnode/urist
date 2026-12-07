# PROOF — stocks-gloss-observe (track/stocks-gloss-observe)

## The defect
`observe.py:render_text` printed the stocks line unglossed —
`food 346u (187 stacks), edible raw 329u` — so a reader could not
tell what "food" counts vs what "edible raw" counts, or how stacks
relate to units. The assembler head already fixed the same
confusion (audit #13 / VG-17) with `food N total (edible raw M)`.

## The assembler gloss it matches
`src/dfagent_harness/assembler.py:_stocks` (head line), with its
comments:

- `food N total` — "the food number is the TOTAL (food_units
  counts inedible stock)".
- `(edible raw M)` nested inside the food entry — "edible raw is
  the eat-now subset of it".
- `food_units` "counts inedible stock (rotten / forbidden /
  process-only plants) and is NOT what a dwarf can eat".

## Before / after (live 04-22 fixture: food 346 / 187 stacks / edible raw 329)

Before (observe):
```
Stocks: drink 9u (4 stacks), food 346u (187 stacks), edible raw 329u, seeds 30, wood 3, stone 0u, cloth 5, thread 389, metal bars 0, barrels 15, bins 0
```

After (observe):
```
Stocks: drink 9u in 4 stacks, food 346u total in 187 stacks (incl. rotten/forbidden/process-only plants + prepared meals), edible raw 329u (eat-now subset: raw edibles only, excl. rotten/forbidden/meals), seeds 30, wood 3, stone 0u, cloth 5, thread 389, metal bars 0, barrels 15, bins 0
```

Assembler head, same fixture (unchanged):
```
Stocks: drink 9, food 346 total (edible raw 329), wood 3, stone 0, brewable plants 15, food stacks 187.
```

Old collect (no `edible_raw_units` key) after:
```
Stocks: drink 60u in 12 stacks, food 45u total in 9 stacks, seeds 30, wood 3, stone 0u, cloth 5, thread 389, metal bars 0, barrels 15, bins 0
```
No edible-raw clause and no incl./excl. detail — but the food
number is still labelled the total, never a bare "food N",
exactly as the assembler head does on an old collect
(`food 25 total`).

## Grounding: the gloss follows the code that computes the numbers
Read `src/dfagent_harness/lua/stocks.lua` (the computing code),
not just the assembler comments:

- `food_units` = MEAT + FISH + FISH_RAW + PLANT + PLANT_GROWTH
  + CHEESE + EGG + FOOD (prepared meals) units. PLANT stays in
  the sum, so rotten/forbidden/process-only plants count — "total
  incl. rotten/forbidden/process-only plants + prepared meals"
  is exactly what the sum computes.
- `edible_raw_units` = units of items in the game's
  `ANY_EDIBLE_RAW` category: raw edibles only (fruit, edible
  plants), rotten/forbidden excluded, prepared meals NOT in it
  (cooked food sits under `ANY_GOOD_FOOD`) — "eat-now subset:
  raw edibles only, excl. rotten/forbidden/meals" is exactly
  what the category holds.
- Units vs stacks: each item IS one stack (`getStackSize` is the
  units in it), so `346u in 187 stacks` = 187 item piles holding
  346 units total. "in N stacks" states that relation.
- Subset claim checked: `ANY_EDIBLE_RAW` items are PLANT /
  PLANT_GROWTH (live FP3 breakdown of all 177 stacks, recorded
  in `tests/test_vg17_food_counter.py`), both in the food sum —
  so edible raw is a subset of food, as both glosses say.

## Disagreements between the two renderings
**None on what a number means.** Both render the same keys
(`food_units`, `food_stacks`, `edible_raw_units`) with the same
meanings: food = total, edible raw = eat-now subset. Two
deliberate structural differences, both meaning-preserving:

1. The assembler nests edible raw inside the food entry
   (`food 346 total (edible raw 329)`); observe keeps it a
   separate comma entry (`food 346u total in 187 stacks (...),
   edible raw 329u (eat-now subset: ...)`) because the observe
   line is a flat comma list and the subset relationship is
   stated in words instead. Pinned by
   `test_observe_gloss_agrees_with_assembler_head`, which
   asserts both renderings carry `food 346`, `total`,
   `edible raw 329`, exactly one `edible raw` each, and no
   bare `food 346,`.
2. Observe keeps its `u` suffix (`346u`) and prints stacks
   inline (`in 187 stacks`); the assembler prints bare numbers
   and a separate `food stacks 187` head entry. Pre-existing
   style difference between the two renderings, not a meaning
   difference — left alone.

## The incl./excl. detail is gated on the VG-17 key
The `(incl. ...)` / `(eat-now subset: ...)` detail only rides
on collects carrying `edible_raw_units`, mirroring the existing
conditional in `render_text`. Rationale, recorded here: the
VG-17 Lua change added fruit + prepared meals to the food sums
in the same change that added `edible_raw_units`, so the detail
is only asserted for collects new enough to have the VG-17
sums. A pre-VG-17 collect's `food_units` would not have
included prepared meals, so asserting the detail there would
be wrong.

## Tests
- `tests/test_vg17_food_counter.py::TestSnapshotRendering`:
  `test_observe_line_carries_edible_raw` now pins the exact
  glossed strings; `test_observe_line_without_key_is_unchanged`
  pins the old-collect form (total, no detail);
  `test_observe_gloss_agrees_with_assembler_head` (new) pins
  the two renderings agreeing on the same fixture.
- `tests/test_observe.py::TestRenderText::test_stocks_line`
  updated to the new `in N stacks` / `total` form.
- Full offline suite (exact AGENTS.md invocation):
  **7469 passed, 2 skipped, 13 deselected, 1680 subtests
  passed** in 333.32s. (Run on the identical logic; only
  ruff-format paren placement in my own hunk changed after
  it, re-verified by the targeted files below.)
- Targeted: `tests/test_observe.py tests/test_vg17_food_counter.py`
  — **72 passed, 15 subtests passed**.
- Ruff: `ruff check` on the three touched files — **all checks
  passed**. `ruff format --check` flags these files, but that
  is pre-existing drift: verified by `git stash` that the
  pristine base files fail the same check; my own hunk is
  format-clean. No repo-wide reformat was done.

## Scratch stack
No scratch stack was started (rendering-only change; the
fixture is the live 04-22 shape already recorded in
`test_vg17_food_counter.py`). Nothing to tear down.

## Pre-push self-review
`proof/stocks-gloss-observe/SELF-REVIEW.md`.
