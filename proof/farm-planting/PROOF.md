# farm-planting — proof

Track `track/farm-planting` off `origin/main` `ce4da8e`. VM only;
live fort untouched (scratch display `:141`, DF RPC 5041, daemon
HTTP 8831, df_dir `scratch/farm-planting/df` in the main checkout,
state `scratch/farm-planting/state`, recorded in `stack.json`).

## Root cause (four stacked defects, all measured)

Live journal (read-only): 38 `task:farm` proposals, 34 failed,
4 deferred, **0 ever succeeded**. Recent failures (650/660/786/
795/806/816) all: "no crop can be planted on farm plot #5 this
season … This plot's biome (BIOME_GLACIER,
BIOME_SWAMP_TEMPERATE_SALTWATER) grows none of the seeds on hand",
while the fort held 29 RYE:SEED and edible food sat at 2 units.

Scratch copy of the live save (`gen2-region6-01050-0-01051-02-19`,
1051-02-19 spring, 17 citizens, paused on load): plot #5 is
96–98 × 102–104, z55, light all, soil 9/9. Per-tile biomes:
7 SWAMP_TEMPERATE_SALTWATER + 2 GLACIER (98,102 / 98,103).
Seed stock: RYE 29, WHITE_MILLET 25, QUINOA 21,
MUSHROOM_HELMET_PLUMP 20, WEED_RAT 9, REED_ROPE 8, underground
crops 5 each, RASPBERRY 1. No Farmers workshop. One citizen with
the PLANT labor.

1. **All-biomes gate.** `farm_plan._ranked_candidates` and
   `actions.set_farm_crop` required a crop to grow in *every*
   biome the plot touches. No plant raw carries BIOME_GLACIER,
   so any plot touching a glacier tile was permanently
   biome-dead. DF does not work that way (wiki Farming: farming
   is possible "on tiles that lie in a biome which supports
   their growth" — per tile). Experiment: RYE set directly via
   `act_farm_crop.lua` on plot #5 spawned PlantSeeds jobs on
   all 9 tiles; every planted seed's `grow_counter` advanced,
   glacier tiles included (19 and 6 when swamp tiles read 99).
2. **Candidate set excluded the actual seed stock.**
   `SURFACE_CANDIDATES` is 7 crops; the fort's plantable surface
   seeds (RYE/WHITE_MILLET/QUINOA/WEED_RAT, 84 units) are not
   in it, and the daemon only probed candidate raws. The only
   seeded surface candidates were REED_ROPE (industrial, needs
   the absent Farmers workshop) and RASPBERRY (1 seed).
3. **Success guard waited for a plant object that never
   exists.** A planted farm crop is the SEED item contained in
   the plot building (`flags.in_building`) carrying
   `grow_counter` (0..growdur, +1/100 ticks) and
   `planting_skill` — live: 8 RYE seed items in plot #5 with
   grow_counter 6..99 while `world.plants.all` held zero RYE
   on the rect. The 2026-12-05 guard ("42 controlled jobs, 0
   plants") therefore could never pass; even a working planting
   reported failure with fix text telling the planner to leave
   the plot fallow.
4. **No outcome-route classification for `task:farm`.**
   `outcome.classify` mapped `build_farm_plot`/`set_farm_crop`
   but not `task:farm`, so repeat proposals never met a
   failed-route ban; the model re-proposed it 34 times. (The
   planner's biome-dead underground-plot P2 route exists in
   `decide()` but the safety net does not carry farm steps, so
   on model ticks it never fired — journal shows one
   `expansion:farm-underground` row ever, deferred. With the
   surface route fixed this is no longer the binding defect;
   noted as a residual gap below.)

## Fix

- `farm_plan.py`: biome gate is ANY tile biome; candidate set
  includes every probed crop (daemon now probes every seeded
  raw), unlisted crops rank as variety with no workshop gate;
  season/depth/biome/ripeness still from live facts (trees have
  no season flags and stay excluded). Seed-remaining accounting
  covers dynamic crops.
- `actions.py` (`set_farm_crop`): same ANY-biome gate; refusal
  only when the crop grows in none of the plot's biomes.
- `daemon.py`: `_season_plan` probes candidates + all seeded
  raws; farm-task guard counts planted seed items
  (`probe_farm_plants.lua` "planted") new since baseline.
- `probe_farm_plants.lua`: reports planted seed items
  (pos/species/grow_counter/planting_skill) alongside plant
  objects.
- `outcome.py`: `task:farm` classifies to the farm route
  (record still excluded — planting does not raise the
  plot-count metric).

## Live scratch proof

Harvest leg (pre-fix code, crop set via Lua to isolate DF
mechanics): RYE planted 9/9 tiles from tick 55471; planted seed
items 9, grow_counter advancing; harvest from ~tick 86888:
rye plant units **16 → 25** (+9, one per tile at planting
skill 0 on poor soil) by tick 103454, planted count cycling
9 → 7 → 9 as tiles harvested and replanted. Seed stock after:
20 free + 9 planted = 29 (brewing/eating the harvested plants
returns seeds — the renewable loop).

Daemon leg (fixed code, fresh reload of the same save, loop
paused, rule decider): `POST /v1/tasks/farm {"building_id":5,
"wait":300}` →

```json
{"ok": true, "action": "task:farm",
 "reason": "farm plot #5 planted with RYE (9 of 9 tiles growing) — variety, seeded crop on hand",
 "evidence": {"building_id": 5, "plant": "RYE",
   "plan_why": "variety, seeded crop on hand",
   "tiles_plantable": 9, "tiles": 9, "plants_found": 9,
   "plants_baseline": 0, "stuck_job_ids": []},
 "took_ms": 188606}
```

The plan picked RYE itself (most seeds, variety tier), the
action gate passed the mixed-biome plot, PlantSeeds jobs
finished, and the planted-seed guard verified 9/9.

## Tests

- `test_farm_plan.py`: mixed-biome plot plants (live shape),
  seeded unlisted crop is a candidate (RYE over REED_ROPE/
  RASPBERRY), seeded tree excluded.
- `test_farming.py`: biome refusal wording; mixed swamp+glacier
  plot accepted for RYE.
- `test_tasks.py`: guard mock now uses the live planted-seed
  shape; guard failure strings/fix updated.
- `test_outcome_verify.py`: `task:farm` classifies food/farm.
- Targeted: 168 passed, 3 skipped (farming/farm_plan/animal/
  tasks/outcome).
- Full offline suite (exact AGENTS.md invocation):
  **8837 passed, 2 skipped, 13 deselected, 1961 subtests**
  (430 s).
- Ruff clean on touched files.

## Teardown

`teardown_scratch.py teardown` on the recorded stack: daemon
40729 SIGTERM graceful, DF 40562 SIGKILLed (cwd/display
verified), Xvfb 39020 (:141) SIGTERM exited, "stack
'farm-planting' is DOWN (all pids gone, ports free)".
`check` rc=0; ports 5041/8831 free. Live stack (:99/5000/8766)
and sibling wood-supply scratch never touched.

## Known gaps

- Safety net still carries no farm step: on model ticks, if a
  plot is truly biome-dead everywhere (no seeded crop grows in
  any tile biome) the underground-plot build only fires from
  `decide()`/survival escalation, not the net. The affordance
  line reports BLOCKED with the plan why, and a banned farm
  route now drops repeat `task:farm`. Extracting the farm
  section of `decide()` into a shared step is the follow-up if
  a fort hits a genuinely dead surface again.
- One planter + ~1500 ticks/tile planting is slow; labor
  assignment for PLANT is out of scope here.
