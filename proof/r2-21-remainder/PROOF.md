# R2-21 remainder — eggs, live shear, gelding, fertilizer

Track `track/r2-21-remainder`, rebased onto main `1209e7a`.
Restart track: the first agent's uncommitted work + leg-A logs
survived a runtime restart; this run audited those logs,
rebased, and finished the fertilizer leg live. A second VM
restart mid-leg-B wiped the scratch state; leg B was rerun
from the zok3 base with the hardened probe.

## What landed

- **Eggs**: `probe_animals` carries nest boxes (stage,
  contained egg stacks/units); summary/guidance name
  egg-layers vs built boxes and eggs in boxes;
  `queue_job make_nest_box` (MakeTool 218, TOOL/'nest box'
  product pair, 1 wood at a craftsdwarf's);
  `build_furniture kind=NestBox` with subtype-aware item
  precondition (refusal names make_nest_box + the shop);
  planner makes/places nest boxes short of layers
  (P2 at food warn/critical, else P3; held log when no
  route).
- **Live shear**: planner queues `shear_creature` (cap 2)
  for shear-ready animals at a built farmer's workshop at
  any food level (P3); builds the workshop at food warn+
  when shear-ready stock exists and no shop.
- **Gelding**: `mark_gelding` action (flags3.
  marked_for_gelding, read back; females and already-gelded
  refused in-game), `queue_job geld_animal` (231, GELD
  labor). Planner queues only already-marked animals — it
  never marks (irreversible; breeding call is the model's).
- **Fertilizer**: `set_fertilize` action
  (farm_flags.seasonal_fertilize, read back; non-plot
  refused), buildings section carries
  seasonal_fertilize/current/max_fertilization, stocks
  carries ash_units/potash_units/nest_box_units,
  `queue_job make_potash_from_ash` (MakePotashFromAsh 191
  at an ashery; BAR job_item stamped with the live-resolved
  ASH material token so a metal bar can never be fetched),
  planner rule 2b3b (set flag with potash in stock; queue
  potash from ash; build ashery at food warn/critical).
  `construct_blocks_wood` job (wooden blocks at the
  carpenter) so the ashery build works on a wood-only
  embark. Survival labor wants add SHEARER/GELD (Farmers)
  and POTASH_MAKING (Ashery), gated on warn/critical + the
  built shop. Catalog cap 51,400 -> 52,800 (full 52,694 /
  live 51,871 measured after rebase, nothing omitted).

## Live proof (scratch :170 / RPC 5070, no daemon)

Stack recorded at
`~/workspace/df-agent-harness/scratch/r2-21-remainder/stack.json`
(final stack DF pid 5814, Xvfb pid 5786, display :170,
RPC 5070, HTTP 8860 unused/no daemon). Base: copy of
Zokunthob 1051-11-22 (food 12, drink 56, 26 citizens).
Probe: `proof/r2-21-remainder/probe.py legA|legB`.

Leg A (first agent, logs audited this run —
`probe-legA.log`, `probe-legA3.log`, `results-legA.json`
in the scratch dir):

- Shear: sheep 10167 shear-ready; farmer's workshop #10
  built; `queue_job shear_creature` job 3215; sheep
  shear_ready flips off; wool thread 3474 -> 3479.
- Eggs: `make_nest_box` at craftsdwarf's #7, nest box item
  in stock, `build_furniture NestBox` #11 at (95,96,55).
  No female poultry exists on the save, so a hen was staged
  with modtools/create-unit (BIRD_CHICKEN FEMALE
  -domesticate, disclosed staging; claim/lay/collect are
  real mechanics): egg_layers [10297], clutch 10 eggs in
  box #11, food hauler collected (box eggs 0, food_units
  10).
- Gelding: refusals — female cat 10131 ("only males are
  gelded"), citizen 10122 ("not a tame animal");
  `mark_gelding` yak 10235, `queue_job geld_animal` job
  3327 at #10, yak read back gelded=true,
  marked_gelding=false.

Leg B (this run, `probe-legB-final9.log`,
`probe-legB-final10.log`, `wait-fert.log`):

- NestBox no-item refusal names make_nest_box + shop #7.
- `construct_blocks_wood` at carpenter #3 -> blocks 1.
- Real dig (stairs + 40-tile stone strips; a 3x3 dig
  yielded 1 boulder at ~25%/tile, strips cleared it):
  boulders 2. Wood furnace #10 and ashery #11 built.
- `make_ash` x2 -> ash 2. Potash x99 refusal (material
  shortage, names make_ash). `make_potash_from_ash` x2 ->
  potash 2, ash 0.
- Farm plot #5 reused; RYE set for spring (late winter
  refuses 25-day crops with 20 days left — refusal names
  the arithmetic); fertilize-a-workshop refusal
  ("building #11 is not a farm plot"); `set_fertilize`
  true (9 tiles, 3 potash/season, current 0/3).
- FertilizeField does not spawn on flag set: 30 min
  unpaused in late winter produced planting (8 seeds in
  plot) but no haul. Across the season boundary the potash
  was consumed and the plot read back
  **current_fertilization 2/3, seasonal_fertilize true,
  potash_units 2 -> 0** (`wait-fert.log` 02:16:13 UTC).
  2 = the 2 bars made; the plot wanted 3.

## Tests

`tests/test_r221_remainder.py` (20 tests: nest-box
normalize/summary/guidance/malformed, planner shear/eggs/
geld routes, fertilizer decisions + planner end-to-end,
action registration + bad-id refusals + reason shapes),
fixtures from the live shapes above. Catalog pins updated
in `tests/test_decision_llm.py`; outcome-classify audit
updated for the new routes.

Offline suite (exact AGENTS invocation): 9083 passed, 2 skipped, 13 deselected.
Ruff: clean (`ruff check src tests proof/r2-21-remainder/probe.py`).
Pre-push self-review: done, findings in the coordinator log.

## Teardown

`teardown_scratch.py teardown` rc=0: DF pid 5814 SIGKILLed,
Xvfb pid 5786 SIGTERM exited, stack DOWN (all pids gone,
ports free). `check` rc=0. Earlier stacks from the first
agent and the pre-restart rerun died with their VM
restarts (no processes survived; verified by ps).

## Remainder (honest)

R2-21 stays OPEN. Still owed: training assignment, cage
assignment/taming (cage item/building/jail landed under
R2-16; animal caging not), clutch forbidding for breeding,
irrigation, seed-reserve policy, lye potash route (lye
stays for soap), fertilized-vs-control yield-stack
measurement, milk-completion on the animal-planner leg,
design-doc UNVERIFIED marks beyond the sections updated
here (ANIMAL_HUSBANDRY/FARMING_PLAN fertilizer+eggs+
shear+geld sections resolved).
