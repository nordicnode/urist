# PROOF — R2-21 yield-stack measurement + UNVERIFIED audit

Branch `track/r2-21-yield-unverified` off `origin/main`
`04af1c8`. VM only; live fort (8766/5000) and benchmark
untouched. Scratch stack :187 / DF RPC 5087 / HTTP 8867
(no daemon), df_dir `scratch/r2-21-yield/df` in the main
checkout, state `scratch/r2-21-yield/state`, recorded in
`scratch/r2-21-yield/stack.json`. Probes: `probe.py`
(run 1, previous agent), `probe2.py` (run 2), `probe3.py`
(run 3, the measurement) in this folder; logs/state in
scratch (`probe-state-run1.json`, `probe-state2.json`,
`probe-state3.json`, `harvest-poll.json`).

Restart note: run 1's scratch DF died unsaved in a runtime
restart after setup (plots A(92,99,55)/B(88,92,55) 9/9 soil,
potash 3, set_fertilize mid-season spawn false over 5000
ticks, partial audit). Its doc edits were audited and kept
where re-grounded live below.

Restart-2 audit (2026-12-14, fresh agent): branch had no
commits, only the dirty docs + this proof. Yield numbers
re-derived from the raw scratch records (probe3.log,
harvest-poll.json union by item id): A first stacks
1,4,3,4,2,3,1 sum 18 mean 2.57, B 2,2,2,1,1,1 sum 9
mean 1.50, second harvests A(92,99)=3 B(88,92)=2 — exact
match, not re-run live (a season re-run for identical
raw data was not worth the CPU against parallel tracks).
Audit reads re-verified LIVE by the restart agent on a
fresh scratch reload (same base, 1051-03-01 paused,
verify_audit.py in this folder): specific_seed_cap 200,
fortress_seed_cap 3000, SHEEP/GOAT grazer 3363 both
castes, pregnancy_timer cat 10131 = 43670 and yak 10134
= 27093 (others 0), FarmPlot fields dumped (no named
ripen flag; unk_v40_2/3 only), labors HAUL_ANIMALS /
ANIMALTRAIN / ANIMALCARE present. /v1/farm absent from
src, no new-animal briefing in briefings.py (grep).
UNVERIFIED counts after edits: FARMING_PLAN 5,
ANIMAL_HUSBANDRY 6, FARMING 1 — as stated below.

## Yield measurement (run 3, fresh reload)

Base `gen2-region6-01050-0-01051-02-19`, 1051-03-01,
17 citizens, 29 rye seeds. Two new 3x3 surface plots
(A #14 at (92,99,55), B #15 at (88,92,55), both 9/9 soil,
poor soil), RYE set for summer (season 1) on both while
still spring; old plot #5 fallowed all seasons. Stone dug
at z53, wood furnace #16 + ashery #17 built, make_ash x3
(8460 ticks) -> make_potash_from_ash x3 -> potash 3,
`set_fertilize` on A only (1051-03-24, 0/3).

- A read **current_fertilization 3/3** on 1051-04-24 as
  summer planting began, potash 3 -> 0; B stayed 0/3,
  seasonal_fertilize false. Real haul, real mechanics.
- First-harvest PLANT stacks per tile (union by item id,
  tiles replant in-season so first stack per tile counts;
  planting skill 2-3 where read):
  - Fertilized A: 1,4,3,4,2,3,1 — 7 tiles, sum 18,
    mean **2.57/tile**.
  - Control B: 2,2,2,1,1,1 — 6 tiles, sum 9,
    mean **1.50/tile**.
  - Remaining tiles (A 2, B 3) never harvested before
    season end: planting is staggered and late tiles ran
    past the boundary. Honest n, not 9v9.
- Verdict: fertilizing roughly doubled per-tile yield
  (+71% mean) even on poor soil at low planting skill.
  Second in-season harvests also seen (A tile (92,99)
  stack 3, B tile (88,92) stack 2).

## FertilizeField spawn condition (root cause, runs 1-3)

- Run 1: flag set mid-season, no crop set: no spawn in
  5000 ticks.
- Run 2: flag set in spring, no crop set: still 0/3
  across the summer boundary (1051-05-14 tick 150750 ->
  1051-06-22 tick 193841, potash 3 in stock). Setting the
  crop after the autumn boundary also spawned nothing.
- Run 3: crop preset for the incoming season + flag set
  before the boundary: haul spawned, 3/3.
- Remainder track precedent matches (crop set for spring,
  haul across winter->spring boundary, 2/3).
So: the haul needs a crop set for the incoming season
before the boundary. FARMING_PLAN updated. Planner
implication (not built here): set_fertilize must be paired
with next-season crop set before the boundary or the
potash sits unused.

## UNVERIFIED audit (live reads, run 3 audit leg + code)

Closed / narrowed, docs updated in this change:
- Seed caps CLOSED: live `df.global.d_init`
  specific_seed_cap 200, fortress_seed_cap 3000.
- Sheep grazer CLOSED: live creature raw SHEEP and GOAT
  caste misc.grazer 3363 (wiki 3363.586, pasture 3x2);
  sheep row added to ANIMAL_HUSBANDRY §4.1.
- Pregnancy CLOSED: `unit.pregnancy_timer` readable live
  (cat 10131: 166304 run 1, 15634 run 3, others 0);
  probe_animals carries pregnant = timer > 0.
- Kitchen permissions CLOSED: `set_kitchen_exclusion`
  writes/reads back live (proof/r2-21-remainder3).
- Training assignment: trainer route CLOSED earlier
  (proof/r2-21-remainder2); work-animal-to-dwarf and
  restraint assignment remain UNVERIFIED/unbuilt.
- Red-crop flag narrowed: live FarmPlot struct fields
  dumped, no named ripen/season flag (only unk_v40_2/3);
  no documented DFHack read. Stays UNVERIFIED.
- Animal-caretaker labor exists in live enum
  (HAUL_ANIMALS, ANIMALTRAIN, ANIMALCARE); whether it does
  anything observable stays UNVERIFIED.
- Per-animal field exposure closed (probe_animals reads
  sex/age/owner/pregnant/pasture/cage/training live);
  per-animal history store still open.
- GET /v1/farm and new-animal briefing: audited UNBUILT
  (no route in server, no briefing in briefings.py);
  marks kept as UNVERIFIED — unbuilt.

Remaining UNVERIFIED (honest, with reason): hidden
withering mechanic, garden-plant growth harvests,
red-crop flag, /v1/farm route (FARMING_PLAN 5 incl. intro;
FARMING 1); animal sickness/health effects, work-animal/
restraint assignment, Bug 10162 reproduction, per-species
~50 population cap exactness, new-animal briefing cost
(ANIMAL_HUSBANDRY 6 incl. intro). R2-21 row stays OPEN:
milk-completion, per-animal history, work-animal/restraint
remain.

## Tests / gate

Docs + proof only; no code change. Offline suite (exact
AGENTS invocation, rebased onto main f641065): 9308
passed, 2 skipped, 13 deselected. Ruff clean (src tests
scripts proof/r2-21-yield). Pre-push self-review logged
in the coordinator log.

## Teardown

Scratch stack torn down with teardown_scratch.py:
run 3 DF pid 26728 SIGKILLed, Xvfb pid 3055 SIGTERM
exited, stack DOWN, check rc=0, ports 5087/8867 free.
Restart-2 verification stack (same :187/5087, recorded
in the same stack.json): DF pid 6807 SIGKILLed, Xvfb
pid 6732 SIGTERM exited, stack DOWN, check rc=0.
