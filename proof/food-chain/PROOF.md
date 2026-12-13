# Food-chain proof — Zokunthob starvation root cause + fix (2026-12-12)

Branch `track/food-chain` off main `4c2c75f`. Scratch stack:
display `:114`, DFHack RPC 5014, HTTP 8799, state dir
`~/.config/df-agent-harness-scratch-food-chain-20261212`, DF tree
`scratch/m2-embark/df`, save `food-zok-20261212` copied from the
live dated backup `gen2-region6-01050-0-01051-11-19`. Live fort
read-only throughout (journal `mode=ro`, snapshot GET).

## Diagnosis (evidence)

Live journal decisions 531–577, live snapshot 1051-11-20 tick
359133, scratch probes of the 1051-11-19 copy at tick 358629:

1. **Gather targeted drink, not food.** `_derive_gather_box`
   scored unmarked *brewable* shrubs only. Live-probed species
   traits (STRUCTURAL material flags): CABBAGE 315 + LEEK 328
   shrubs are edible but not brewable and were never targeted;
   RYE 306 / GRAPE 401 / RASPBERRY 379 / QUINOA / millets are
   brewable but inedible — gathering them yields no edible
   stock. WEED_RAT 41 is both. Season was not the cause:
   1051-11 (winter), ~3,453 shrubs, ~15% dead, 543 live
   unmarked edible shrubs on the map.
2. **`task:gather` bypassed the verified box.** It anchored an
   11x11 box on the first shrub in probe order, repeatedly
   `[60,38,55,70,48,55]` (8 marked, 4 jobs, sparse mixed
   species), while the model believed it was gathering the
   verified rich box. `ok=1` meant jobs spawned, never that
   food was yielded/hauled/eaten.
3. **Kitchen K2/K3 deadlock.** K2 brew-forbade *every* brewable
   species when food was critical, including inedible RYE
   (decisions 560–561). K3 only cleared the brew ban when food
   recovered, so once drink also fell the fort could never brew
   again. Live: the only brewable stack was RYE 1u,
   brew-forbidden; every brew cancelled "Needs unrotten
   DRINK_MAT-producing plants" (decision 572, report tick
   358535).
4. **Observation semantics lied.** `brewable_stacks` excluded
   rotten/forbidden but not kitchen brew-excluded species, so
   the snapshot said "1 more brews possible", brew affordance
   ready, brew opportunity offered — all doomed.
   `raw_food_stacks` counted process-only/rotten plants: live
   raw 1 was the inedible RYE, yet planner `_cook_affordable`,
   daemon `task:cook`, materials and assembler cook opportunity
   all read it, creating PrepareMeal orders 28/29/30
   (amount_left 2+5+5=12) that pended forever; later cooks
   refused at "have -11 free of 1 (12 held)" (decision 574).
   The ANY_COOKABLE category (391, mostly seeds) includes the
   same RYE stack the cook refused — it is not meal-ingredient
   truth. Field shrub count wording implied 1,466 shrubs *at*
   the verified box; that was the whole-map total.
5. **Craft-relief consumed crisis slots.** Safety-net relief
   steps did not check loop-detector blocked goal keys;
   futile `needs:craft` queue_job was journaled blocked every
   tick (decisions 532–575) while food was critical.
6. **Farm route dead.** Only plot #5, above ground, biome
   BIOME_GLACIER/BIOME_SWAMP_TEMPERATE_SALTWATER grows none of
   the seeds on hand; underground staple plot is priority-5
   expansion and needs a verified dug-room site. No butcher
   shop (yak 7, sheep 1, goose/chicken present), no fishery,
   no depot/caravan — no alternative route was converted into
   action. Gather/cook/brew repeated with no escalation when
   edible stock did not rise. Cook cancels run from tick
   140235 and "Give Food: No food available" from tick 138535
   in the save's reports — feedback existed ~200k ticks before
   the crisis decisions.
7. **Death unit 10280: not established.** Journal shows it as a
   newcomer at tick 305776; `events.jsonl` carries
   `unit_death 10280` at year 243 tick 13854 (and 10284 at
   year 243) — replayed events from an older fort contaminate
   the current journal, and the snapshot surfaces "DEATH unit
   10284 — unknown, no history". The unit is absent from the
   1051-11-19 save. No starvation death is claimed; the
   event-replay contamination is itself a finding.

## Fix (general mechanism, no fort-specific cases)

- `stocks.lua`: kitchen exclusions read once; `brewable_stacks`
  excludes brew-forbidden species, new `brewable_excluded_stacks`
  reported separately; new `cookable_stacks` = edible-raw
  stacks minus cook-excluded species + unrotten/unforbidden
  MEAT/FISH/CHEESE/EGG. PLANT `by_material` entries carry
  `edible` / `brew_excluded` / `cook_excluded`.
- `probe_plants.lua`: per-shrub `edible` (STRUCTURAL EDIBLE_RAW,
  fail-closed).
- Gather derivation scores edible+brewable minus travel
  distance (1 useful shrub ≈ 10 tiles; live richest box was
  24 useful shrubs 112 tiles out vs 17 at 12 tiles); edible-only
  box is a valid box; probe timeout 30s→90s (full-map probe
  measured 51–74s under CPU contention, derivation silently
  returned None). `task:gather` uses the same derivation.
- Kitchen: K2 only brew-bans species that are food; K3 clears
  inedible brew bans at any level, brew bans when drink
  critical, cook bans when food critical (K2 re-fires only
  above DRINK_CRITICAL, so no oscillation).
- Cook/brew semantics unified on `cookable_stacks` /
  brew-excluded-aware brewable counts across planner, daemon
  task, materials, assembler, affordances, idle, stress
  relief, postcondition, suspended-job diagnoser, catalog.
- Blocked relief steps (craft/meal) are not re-emitted by
  `decide()` or the safety net while loop-blocked.
- Snapshot wording: field shrubs are "across the map", gather
  box is one 11x11 patch scored for edible+brewable;
  brew-forbidden stacks named with the clear-the-ban fix.

## Live scratch proof (real mechanics, sustained)

Scratch copy, tick 360302: citizens 26, edible 0 stacks,
drink 57, plant units 1 (RYE, later rotten), PrepareMeal
orders_left 12, max hunger 52185, 9 citizens hunger >40k.

Actions through the harness action layer:
`set_kitchen_exclusion RYE brew enable=false` (row 110 -> -1);
`designate_gather [80,89,55,90,99,55]` (derived box: 5 edible
+ 12 brewable of 24 useful; marked 30, 24 GatherPlants jobs
3167–3190, workers claimed incl. Doren 10123).

Monitor (small Lua probe, ~45s wall):
- tick 361371: edible 7 stacks/7u, plant 12u, gather 11 left,
  PrepareMeal job dispatched from the pending orders, Eat
  jobs 4, max hunger 45523.
- tick 364757: edible 6/8, meals food_units 4, orders_left 10,
  hungry>40k 0, max hunger 37304.
- tick 368059: food_units 5, orders_left 8, edible 7/7.
- Second derived box `[132,55,55,142,65,55]` (7 edible + 12
  brewable; marked 27, 21 jobs): tick 374800 edible 10
  stacks/20u, plant 46u.
- `queue_job brew x3` at still #1 (jobs 3258–3260; first two
  attempts failed on stocks read-back timeout under CPU
  contention, outcome unknown, no jobs queued — verified):
  drink 35 -> 54 (tick 379634) -> 64 (tick 382828), plant
  units consumed 46 -> 34.
- tick 384764 collect (fixed `stocks.lua`): drink 53,
  food_units 37, edible_raw 5 stacks/12u, cookable_stacks 5
  vs raw_food_stacks 12, brewable_stacks 3,
  brewable_excluded_stacks 0, kitchen exclusions 111 (only
  WEED_RAT brew ban remains — edible, correct).
  `decide()` on that real state emits no survival decisions
  (food/drink recovered), craft relief + production only.

Sustained window tick 360302 -> 384764 (24,462 ticks):
citizens 26 throughout, no deaths, hunger>40k 9 -> 0,
PrepareMeal orders_left 12 -> 3 (pending orders dispatch as
cookable stacks arrive — they were an asset once gathering
worked, not a permanent block; amount_left decrements on
dispatch, no double-count observed), repeated gather -> cook
-> eat and brew -> drink production, not one job.

Planner-tick caveat: two fixed-code daemon ticks under heavy
CPU contention (live fort + 2 other scratch DFs on a 1.5-CPU
quota) collected degraded sections and emitted only jail-log
+ food-stockpile decisions — no survival decision. Section
collects measured stocks.lua ~29.6s, units.lua ~27.5s. The
decide()-on-real-state leg above plus the action-layer proof
cover the mechanism; a clean planner-tick leg needs a quieter
VM. This collect-latency blindness is a survival blocker in
its own right (see report).

## Gate

- `tests/test_food_chain.py`: 14 passed (live-grounded).
- Focused: planner 525, assembler+affordances+diagnose 415,
  food_chain+kitchen+materials+catalog 139, daemon
  gather/cook/brew subsets passed.
- Full offline suite (exact AGENTS.md invocation, quiet VM
  after a restart): 8548 passed, 2 skipped, 8 failed — all 8
  the known worktree install-supervisor failures (live-save
  pointer / no third_party tree in worktree; pass in main).
  First run under load: 8491 passed / 65 failed, reconciled:
  36 test_tasks database-locked (rerun 79 passed), 1 scratch
  disk-quota (rerun passed), 20 real pins/mocks fixed and
  rerun green, 8 install-supervisor.
- Ruff: clean (`ruff check src/ tests/`).
- Teardown: VM restart killed all DF processes (live included;
  coordinator/supervisor owns live restore). Scratch stack
  verified DOWN via `teardown_scratch.py check` rc=0 (daemon
  23517, DF 23236, Xvfb 22857 all gone; ports 5014/8799 free);
  scratch DF remote-server port restored 5014 -> 5001.
