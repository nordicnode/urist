# PROOF — R2-21 farming breadth / animal handling breadth

Branch `track/r2-21-farming` off main `841acbb`. VM only; main
fort Zokunthob (:99/5000/8766) never touched — ports still
listening after teardown. No merge/push to main, no deploy;
coordinator gates merge/deploy.

## Audit (what existed)

Farming core is solved (build_farm_plot, set_farm_crop with
seed/season/biome/days-left refusals, season plan, farm task).
Animal handling was zero: no pasture assignment route, no
slaughter/milk/shear action, livestock records count-only
(docs/ANIMAL_HUSBANDRY.md §3, §15 UNVERIFIED). For a starving
fort the missing sustainable routes are pasture (grazers
starve without grass), milk, and slaughter of owned livestock
— this slice builds those end to end. R2-21 stays OPEN:
fertilizer/irrigation/seed-reserve phases (FARMING_PLAN
§15.2–4), gelding, training, cages, eggs, planner/snapshot
animal task wiring, live shear (no shearable animal on the
clean base).

## What landed

- `lua/probe_animals.lua` — every living tame animal: race,
  sex (0 female/1 male), age, pos, pet owner, grazer value
  (GRAZER caste flag gates misc.grazer — 32767 for non-grazers,
  live dog), milkable/milk_ready (isMilkable + no MilkCounter
  trait, workorder.lua rule), shearable/shear_ready
  (shearable_tissue_layer vs bp_modifiers), egg_layer,
  pregnant (pregnancy_timer), marked_slaughter
  (flags2.slaughter), gelded/marked_gelding, pasture (both
  assignment halves), training, wounds, job. Plus pen/pasture
  zones with assigned ids. Dead tame animals excluded (live:
  slaughtered dog stayed in units.active).
- `animals.py` — validates the untrusted probe payload
  (malformed table in tests; absent Lua-nil optionals are
  null; pasture halves disagreeing is refused), pasture
  capacity (ceil(20000/grazer) tiles), summary + guidance
  (grazers unpastured, milk/shear-ready, marked,
  over-capacity).
- Actions `assign_pasture` / `unassign_pasture` /
  `mark_slaughter` (act_animal.lua: validates before writing,
  reads back after; pets refused for slaughter; assignment =
  zone assigned_units + unit BuildingCivzoneAssigned ref).
- `queue_job` specs milk_creature (109), shear_creature
  (214), slaughter_animal (185) + materials rows + catalog.
- `GET /v1/animals` (fresh read through read-safety gate;
  unknown filters 400; malformed probe 503). Catalog entries,
  typed-id rows, decision defaults (needs), building-id check
  (Civzone), query-route prompt mention.
- Docs: ANIMAL_HUSBANDRY §3/§15/§17.2 updated (9 UNVERIFIED
  remain, down from 11).

## Live proof — scratch :115 / RPC 5015 / HTTP 8800

Stack recorded (`scratch/r2-21-farming/stack.json` in the
main checkout: daemon 26268, DF 25325, Xvfb 22904). Probe:
`probe.py` in this folder (log in scratch probe.log). Clean
base r221-clean 125-04-01: yak 5418 + water buffalo 5419
(milkable grazers, no pasture), dogs 5414/5415, cats
5416/5417, carpenter #7.

- `GET /v1/animals` 200: grazers_unpastured [5418, 5419],
  milk_ready [5418, 5419], guidance naming assign_pasture /
  milk_creature. `?bogus=1` → 400.
- Refusals, nothing written: assign yak to workshop #7
  ("not a pen/pasture zone"), mark citizen 5407 ("not a tame
  animal"), assign unit 999999 ("no unit").
- `create_zone pen_pasture` 5x5 grass at (92,87,176) → zone
  #8; `assign_pasture` yak + buffalo ok; unassign buffalo
  (pasture null on re-probe) + reassign ok. Route then:
  grazers_unpastured [], pastures_over_capacity [8]
  (yak needs 44 + buffalo 57 tiles > 25) with guidance.
- Farmer's workshop #9 (95,108,175) and butcher's #10
  (96,103,175) built stage 3. First build sat at stage 0 for
  18934 ticks: clean base has no CARPENTER/MASON/MILK labor
  holder — probe now enables CARPENTER/MASON/MILK/BUTCHER
  before building.
- Yak led into the pasture by a dwarf: pos (94,89,176)
  inside zone #8, buffalo likewise (96,89,176).
- `queue_job milk_creature` at #9 (job 110): buffalo milked,
  milk_ready [5418, 5419] → [5418]; item read-back
  LIQUID_MISC CREATURE:WATER_BUFFALO:MILK x1.
- `mark_slaughter` dog 5414: game generated the slaughter
  job itself, PET_DEATH "The Stray Dog (Tame) has been
  slaughtered" at tick 137113; dog gone from probe (after
  the dead-filter fix), GLOB CREATURE:DOG:FAT x13 in stock.
  Direct `queue_job slaughter_animal` at #10 queued job 151
  and cancelled "No creature" once no marked animal lived —
  the spec is the real q-menu job.
- Final route summary: count 6 (dog 1, cats 2, yak, buffalo,
  migrant donkey 5566), donkey flagged grazer-unpastured +
  milk-ready, pasture #8 still over capacity.

## Suite / ruff

Offline suite (AGENTS.md exact invocation): 8571 passed,
2 skipped, 13 deselected, 1948 subtests; 8 failures all
test_install_supervisor in the worktree (verified passing
10/10 in the main checkout — known worktree artifact, not
this change). Ruff clean on src/ + changed tests + probe.
Catalog cap moved 48,400 -> 49,600 (full 49,548 / live
48,725 measured, nothing omitted).

## Teardown

`teardown_scratch.py teardown` rc 0: daemon 26268 SIGTERM
graceful, DF 25325 SIGKILLed, Xvfb 22904 SIGTERM; stack
DOWN, ports 5015/8800 free, :115 socket gone. `check` rc 0.
Main Zokunthob untouched (5000/8766 still listening, X99).
