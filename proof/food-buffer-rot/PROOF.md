# food-buffer-rot — proof

Track: food buffer / rotten stock. Branch `track/food-buffer-rot`
off `origin/main` `de058dc`. VM only; live fort untouched (all
game actions on scratch RPC 5031).

## Root cause (measured, not guessed)

Live journal (read-only, decisions to 701, tick ~262k): edible
food 12–14 vs threshold 15, 10 rotten brewable stacks at decision
693, 13 at 697, gather/cook/brew cycling, no buffer.
`create_stockpile` was proposed 6 times in 701 decisions
(59/145/283/315/521/558), every one deferred by the
one-per-tick non-survival budget; no stockpile ever executed.

Scratch copy of the live save (`gen2-region6-01050-0-01050-08-28`,
tick 267926, 17 citizens): drink 215, eat-now **5**, edible raw 5,
brewable 9 stacks, brewable rotten 11 stacks, **zero stockpiles
of any kind**. Item probe: 12 rotten PLANT stacks (25u) on the
ground at distant gather sites (e.g. 184,113 / 187,116), fresh
plants on the ground where gathered, all citizens had HAUL_FOOD.
DF mechanics (wiki Miasma): food does not rot in a stockpile;
outside one it rots/withers, container or not. Gathered food had
nowhere to be hauled to, so it rotted where it fell and the cook
fetched stacks from the gather sites.

Baseline advance, no intervention, 267926 → 271954 (4,028
ticks): eat-now 5 → 11, food 55 → 41, rotten PLANT stacks 12 → 1
only because rotten plants withered away, fresh plants still on
the ground at gather sites, the same PrepareMeal job still
present after 4,028 ticks, still zero stockpiles.

Four mechanism defects, each measured live on scratch:

1. Food stockpile was expansion P5, proposed only by `decide()`
   (not on model ticks), and buildings collect carried no
   stockpile categories, so the planner could not tell a food
   pile from a wood pile. Snapshot suggestion never named it.
2. Site derivation: no verified free 5x5 exists near this fort's
   centre (shrubs/saplings/buildings); derivation fell through
   to `derive_sites`' unverified fixed-offset box, which the
   action rejected twice ("site not free: SHRUB / sapling /
   stale building occupancy", scratch decisions 6 and 16), and
   no verified alternative was named.
3. `act_stockpile.lua` left `max_barrels=0`: the first created
   pile (#10, 3x3) stored one loose stack per tile (5 stacks
   held), gathered plants stayed on the ground rotting
   (brewable rotten 2 → 6 stacks while it stood).
4. Warn-level food production was P3 non-survival and
   cook-or-gather exclusive: cook deferred behind aged
   production on 4 of 5 ticks (scratch decisions 35/39/68/72)
   with eat-now 13–15 for 17 citizens; a meal in flight silenced
   gathering entirely; cook order capped at x2.

## Fix

- `buildings.lua`: stockpiles report `stockpile_categories`
  (from `settings.flags`) and `max_barrels`; unreadable settings
  omit the fields.
- `planner.py`: tri-state `food_stockpile_state` (True / False /
  None-unknown; unknown abstains, never guessed). Shared
  `food_stockpile_decision` at needs P2 (survival budget) used
  by `decide()` and the model-tick safety net; held log names a
  missing verified site. Warn cook/gather are P2, run in
  parallel, gather fires with a meal in flight, cook cap x4
  (critical and warn). LP-26 gather backlog gate unchanged.
- `daemon.py`: stockpile site search falls back 5x5 → 3x3;
  `food_stockpile_box` is a verified site or `None`, never the
  fixed offset. Placement cache carries the fallback sites.
- `act_stockpile.lua`: food piles get `max_barrels = w*h`.
- `decision_llm.py`: model-proposed food stockpile derives
  needs P2; other categories stay expansion P5.
- `assembler.py`: snapshot suggestion names the missing food
  stockpile with the concrete verified site when known.

## Live scratch proof

Scratch stack: display `:132`, DF RPC 5031, daemon HTTP 8820,
df_dir `scratch/food-buffer-rot/df`, state
`scratch/food-buffer-rot/state`, recorded in `stack.json`
(daemon/DF/Xvfb pids re-recorded after a VM restart killed the
first stack; fort reloaded from its daemon quicksave
`foodrot-01050-09-07`). Rule decider, planner interval 5 s,
advance target 1200 ticks. No manual stockpile creation: every
pile below was created by the planner step. One scratch-only
manipulation: pile #10 (created by intermediate code with
`max_barrels=0`) was deconstructed via Lua so the daemon would
recreate it with the barrel fix; recreation was the planner's.

Timeline (game tick, eat-now, food total, brewable fresh/rotten
stacks):

- 267926 start: eat-now 5, food 55, brewable 9, rotten 11,
  no stockpile.
- Decisions 6/16: stockpile step fired at P2, site rejected
  (defect 2 found) → 3x3 fallback + verified-or-None box.
- Decision 25 (tick 276205): `food stockpile #10 created at
  (108,98,55) (3x3)`. Hauling followed (fresh PLANT stacks in
  pile, probe at 293140: 4 stacks/9u + peach, all fresh);
  eat-now 13 (282578) → 15 (287031, 289501); rotten brewable
  11 → 2, then back to 6 (defect 3, max_barrels=0) → barrel
  fix + warn P2/parallel gather (defect 4).
- Decision 108 (tick 294864): `food stockpile #15 created at
  (96,93,55) (3x3)`, read back `stockpile_categories=['food']`,
  `max_barrels=9`. StoreItemInStockpile jobs observed.
- Decision 120: cook x4 at P2 executed. Decision 147/161/173:
  gather designated (17/23/20 shrubs) in parallel with cooking.
- 300690: eat-now 10, food 24, brewable 4 fresh / 4 rotten.
- 302068: eat-now 12, food 28, brewable 6 / 4.
- 303429: food 48, edible raw 11, brewable 13 / 4, no
  food-low attention (eat-now above warn 17).
- 304783: food 60, edible raw 15, brewable 19 / 4.
- 306020: food 72, edible raw 21, brewable 21 / 4.
- Final probe 306828 (paused): **eat-now 20** (> threshold 15
  and > 17 citizens), food 71, edible raw 20, cookable 16,
  brewable 21 fresh stacks vs 4 rotten (the old far-site
  stacks; rotten count flat while fresh stock tripled), drink
  190, 26 fresh PLANT stacks (45u) in barrels, pile #15
  categories `['food']`, `max_barrels=9`.

Buffer built from eat-now 5 and held above threshold across
~39k game ticks of daemon operation (267926 → 306828, with the
VM-restart gap), ending rising, not hovering.

## Tests

- New `tests/test_food_buffer_rot.py`: tri-state detection
  (no pile / food pile / wood-only / old collect unknown /
  malformed), decide() survival step + held log + dead fort,
  safety-net carry + blocked set + merge dedup, model priority
  derivation, assembler suggestion, malformed box. Fixtures use
  the real observe fixture plus live-shaped stockpile entries.
- Updated `test_planner.py` (warn cook/gather P2, parallel
  gather, cook cap x4, storage isolated in budget/blindness
  states), `test_collect_blindness.py` (stockpile is survival),
  `test_assembler.py` (food pile in branch-isolating states,
  token pin 1872 → 1883).
- Targeted: 982 passed, 233 subtests.
- Full offline suite (exact AGENTS invocation): 8781 passed,
  2 skipped, 13 deselected, 1961 subtests passed. (First run
  8778 + 3 expectation updates in lp21/vg15/vg17 tests for the
  new survival step / cook cap, then rerun clean.)
- Ruff: `ruff check src/ tests/ scripts/` — all checks passed.

## Teardown

`teardown_scratch.py teardown` on the recorded stack: daemon
already gone (stopped cleanly first), DF pid 10130 SIGKILLed
(cwd/display verified), Xvfb pid 10105 SIGTERM exited, "stack
'food-buffer-rot' is DOWN (all pids gone, ports free)".
`check` rc=0, ports 5031/8820 free. Scratch DF tree removed;
probe outputs and journal remain under
`scratch/food-buffer-rot/` in the main checkout.

## Known gaps

- Warn-level brew is still P3 (same shape as the old warn cook);
  drink was never the binding constraint here (190+), so it was
  left alone rather than changed without evidence.
- Far-site rotten stacks (4) are never hauled/cleared; they
  wither in place. No refuse route was added.
- The 3x3 fallback pile is small; with barrels it held the
  buffer here, but a larger fort may want a second pile —
  planner only ensures one food pile exists.
