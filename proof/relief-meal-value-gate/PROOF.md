# Relief meal value gate — live proof

Track `track/relief-meal-value-gate`, 2026-12-14, VM scratch
`:195` / RPC 5095 (recorded HTTP 8895, no daemon), fresh copy
of `saves-clean/region2-00125-04-01-clean` as
`relief-meal-value-clean` (`bringup.py` records the stack via
`teardown_scratch.py record`). Scripts: `bringup.py`,
`live_proof.py`. Log preserved in
`~/workspace/df-agent-harness/scratch/relief-meal-value-gate/proof.log`.

Staging disclosed: cohort stress/need focus, non-cohort and
cohort hunger timers, elephant-meat stacks (createItem),
raw/cheap-meal forbids. Everything else ran through the
harness's own `decide()` / `act()` / `ui.appoint_noble` paths
and real game mechanics.

## The gap

EatGoodMeal is value-gated (>20☼/unit or preferred;
proof/mood-meal-siege: 12☼/unit biscuits eaten, focus
unmoved). The relief cook route ordered meals blind to value:
on cheap ingredients it re-ordered without satisfying the
need, and it kept ordering while a good meal already sat in
stock.

## Fix

- `stocks.lua`: over the exact cookable population, each
  stack's superior-quality (3: mult 4/3, bonus 10) predicted
  meal value from the game's own `getValue` + material value
  (memoised per type/subtype/material/quality); emits
  `good_meal_units/stacks` (>20☼/unit usable FOOD),
  `valuable_cookable_stacks` (prediction >20),
  `best_cookable_meal_value`,
  `cookable_value_unknown_stacks` (unreadable value, never
  counted as valuable or cheap).
- `stress_relief.meal_value_gate`: `good_meal_in_stock` /
  `valuable` / `unsatisfiable`, or None on no value read (old
  collect keeps pre-gate behaviour; malformed counts are no
  read, never zero).
- `cook_step`: whole route (kitchen build, COOK toggle,
  order) silent unless `valuable`; order amount capped to
  valuable stacks. Survival cooking is not gated.
- Planner: summary carries the read; production kitchen build
  is no longer suppressed by a deep need the gate calls
  unsatisfiable. Idle interventions name the gate honestly.

Calibration (live clean-base census): plump helmet unit 4 /
mat 2 → prediction 17 (its finely-crafted meal read 12☼/unit
in mood-meal-siege, the quality-2 prediction exactly); cheese
unit 10 / mat 1 → 24; elephant meat unit 10 / mat 5 → 29.
A prediction ≤20 crosses only on an exceptional-or-better
roll or a preferred ingredient the collect does not read —
the route does not re-order on that lottery. That is a real
trade: mood-meal-siege's good meal itself came from such a
roll on cheap stock.

## Live run (proof.log, VALUE-GATE-OK)

Cohort 5407 äs / 5408 Rakust / 5409 Olon staged category-1,
EatGoodMeal focus −60000.

Cheap leg, ticks 101323→102510, 4 unpaused slices: collect
read cookable 7, good 0, valuable 0, best predicted 17,
unknown 0, gate `unsatisfiable`; `decide()` emitted **no**
meal-relief step on any slice (no kitchen build, no COOK
toggle, no PrepareMeal order). CHEAP-OK.

Six elephant-meat stacks staged (5u each, value 50/stack):
collect read cookable 13, valuable 6, best 29, gate
`valuable`. Rich leg, ticks 102910→114486:

- Slice 1: `nobles:manager` + `needs:meal:kitchen`; äs
  appointed manager, kitchen #8 built.
- Slice 2: `food:cook` order #0 PrepareMeal x2 (amount ≤
  valuable 6); dispatched (PrepareMeal job, amount_left fell).
- The cook consumed cheap stacks first (valuable held at 6
  while cookable fell 13→9; a manager order names no
  ingredient — selection is the amount cap plus bounded
  re-order, not ingredient choice). Order #1 x2 re-fired
  slice 12 while no good meal existed.
- Slice 19 (tick 112641): good meal in stock, 5 units, gate
  `good_meal_in_stock`, relief todo empty — **no re-order
  while a good meal existed** (`order_while_good: 0` across
  the run). Honest note: valuable still read 6, so this good
  meal came from a quality roll on a cheap stack, not from
  elephant meat; the gate's stop, not ingredient selection,
  is what this leg proves about that meal.
- Hunger staged, raw + cheap meals forbidden (disclosed);
  cohort ate the good meal: EatGoodMeal focus
  −60185 → **+397 / +400 / +397** (slice 25, tick 114486).
  MEAL-SATISFIED, VALUE-GATE-OK.

## Verdicts

- **Cheap-only relief silence: PROVEN live** (4 slices, gate
  unsatisfiable, zero relief steps).
- **Valuable reopening + capped orders + stop on good meal:
  PROVEN live** (orders [(2, valuable 6), (2, valuable 6)],
  order_while_good 0).
- **Focus reset via planner route: PROVEN live**
  (−60000 → +397/+400/+397).
- Ingredient-level selection remains indirect: the cook
  picks the stack, cheap first in this run. A fort with
  endless cheap supply and a valuable stack it never picks
  can still re-order; each order consumes a real stack and
  the route stops the tick a good meal exists, but forcing
  the valuable stack (kitchen exclusions / feeder stockpile)
  is not done here.
- Preferred-ingredient satisfaction is not read; a cheap
  preferred meal could satisfy where the gate stays silent.
- LP-26/VG-49 stay **OPEN**: stress trend, category-0 /
  sole-citizen recovery and PrayOrMeditate are untouched by
  this track.

## Suite / ruff / self-review

Offline suite (exact AGENTS.md invocation): **9368 passed,
2 skipped, 13 deselected, 1989 subtests** (628.93 s).
Ruff clean on touched files. Pre-push self-review done:
malformed gate counts (bool/float/negative/absent) read as
no value read and are pinned by tests; unknown ingredient
values never count as valuable; no new endpoint; docs
updated in same change (KITCHEN.md, PLANNER.md, HANDOVER
entry). Residuals named above (ingredient choice, preferred
foods, quality-roll trade).

## Teardown

Final stack (DF pid 22007, Xvfb pid 21988, :195/5095/8895):
`teardown_scratch.py teardown --stack
scratch/relief-meal-value-gate/stack.json` → DF SIGKILLed,
Xvfb SIGTERM exited, "stack 'relief-meal-value-gate' is DOWN
(all pids gone, ports free)", rc=0; `check` rc=0. The earlier
census stack on the same display/ports (DF 21243, Xvfb
21224) was torn down the same way before the proof bringup.
Main DF untouched.
