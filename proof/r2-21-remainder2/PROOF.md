# R2-21 remainder2 — training, cage/taming, clutch forbidding

Branch `track/r2-21-remainder2` off main `d9454b9`.
Probe: `proof/r2-21-remainder2/probe.py` (legs A–D, run
in order; each writes results JSON to the scratch dir).
Scratch stack record:
`~/workspace/df-agent-harness/scratch/r2-21-remainder2/stack.json`
— display `:172`, DF RPC 5072, HTTP 8862 (no daemon),
DF pid 36899, Xvfb pid 24913. Save `r2212-zok` copied
from the r2-21-remainder scratch DF (Zokunthob, loaded
1052-02-08, 19 citizens, 1 dog / 7 cats / 4 yaks).

Exploration setup before the proof legs (disclosed):
animal_training zone #22 created via harness, ANIMALTRAIN
enabled on 3 citizens, a manual Lua training assignment
war-trained the fort's only dog 10130 after it was
pastured in zone #20 (unpastured + zoneless it sat
untrained ~2000 ticks — the pasture/zone requirement is
live-observed), cage made at carpenter #3 and built as
Cage #23 via harness, cat caged/released once manually.
The proof legs then re-prove each mechanism through the
new harness actions + planner decisions.

## Leg A — war + hunting training (live)

Fort had one female dog (breeding core), so two adult
male dogs were staged via `modtools/create-unit`
(domesticate, age 2; disclosed staging, ids 10300/10301,
trainable_war/hunting true, level 7 Domesticated).
Both pastured in zone #20 via harness. Planner
`animal_decisions` emitted P3 `assign_training
{unit_id: 10300, mode: war}` (goal `food:train-war:10300`);
executed exactly. Hunting assigned to 10301 via harness.
Refusals live: cat 10206 war (no TRAINABLE_WAR), citizen
10122 (not a tame animal), dog 10130 already
TRAINED_WAR, trainer_id 10130 (not a citizen).
~31 s unpaused: 10300 profession TRAINED_WAR, 10301
TRAINED_HUNTER. Summary after: war_trained [10130,
10300], hunting_trained [10301], training_candidates [].
Side finding fixed: the fresh war dog read as a surplus
slaughter candidate; `slaughter_candidates` now excludes
TRAINED_WAR/TRAINED_HUNTER (regression test).

Mechanism: `ui.equipment.training_assignments` records
(animal_id, trainer_id, any_trainer +
any_unassigned_trainer, train_war/train_hunt). The game
clears train_war on completion; profession is the done
read. No generic caste TRAINABLE flag exists live
(BitArray read errors) — only TRAINABLE_WAR/HUNTING.

## Leg B — cage assignment (live)

Cage #23 stage 1 in probe `cages`. Refusals live: yak
10133 grazer (would starve), workshop #3 (not a Cage),
citizen 10122. `assign_cage` cat 10206 → #23; ~32 s
unpaused a HAUL_ANIMALS dwarf caged it (caged true,
cage 23). `unassign_cage` → released ~16 s later
(caged false, cage null). Pets and grazers refused in
Lua; assignment listing read back verified.

## Leg C — clutch forbidding (live)

No nest boxes / poultry on the save: `make_nest_box`
queued at craftsdwarf #10, NestBox #24 built via
harness, hen + rooster staged via create-unit
(disclosed; hen 10310). Hen laid 10 eggs in box #24.
Planner emitted P3 `forbid_clutch {building_id: 24,
enable: true}` (small flock + male); executed exactly:
eggs 10, eggs_forbidden 10, held through a 180 s
unpaused window (6 polls). Unforbidden → eggs collected
to 0 within ~31 s. Hatching itself not claimed (window
too short; forbidding prevents collection, which is the
mechanism). Planner never forbids at food critical or
without a male (tests).

## Leg D — taming a caged wild animal (live)

Wild wolf staged via create-unit (no domesticate, level
9 WildUntamed) and put in the cage-trap capture state by
disclosed Lua writes (cage #23 assigned_units, caged
flag, contained-in-item ref) — no cage trap was run;
the taming itself is the real game job. Probe
`wild_caged`: wolf 10312, tamable true, cage 23.
Planner emitted P3 `assign_training {unit_id: 10312,
mode: tame}`; executed exactly. First attempt stalled:
trainers idle, no TameAnimal job — the fort had no meat
(PLANT 399, EGG 10, MEAT 0) and a wolf is a carnivore.
A surplus cat was slaughtered via harness
(mark_slaughter + slaughter_animal at butcher #13,
BUTCHER labor enabled) to supply meat; then the trainer
tamed the wolf: training_level 9 → 0 (SemiWild),
flags1.tame true, civ_id set, still caged in #23,
`wild_caged` empty. Lesson recorded in guidance/reason
text: taming needs diet-appropriate food in stock.

## Planner / wiring

- `training_candidates`: adult trainable, breeding female
  per race kept untrained, excludes pets/caged/trained/
  in-flight/marked-slaughter/juveniles; males first.
- Planner P3: war-train pastured/zoned candidate, else
  pasture it, else create animal_training zone; tame
  caged wild when a training zone stands; forbid clutch
  for small flock with male, never at food critical.
- ANIMALTRAIN labor_toggle emitted by animal planner
  when a candidate / caged wild animal waits and no sane
  citizen holds it (an unconditional labor want fired in
  every hungry fort; suite caught it, gated instead).
- Catalog entries for the 4 actions; cap 52,800 →
  55,200 measured (full 55,042, live 54,219, nothing
  omitted).
- Suspended-job labor map: Train*/TameAnimal →
  ANIMALTRAIN, Cage*Creature → HAUL_ANIMALS.

## Tests

- `tests/test_r221_remainder2.py`: live-grounded fixtures
  (dog 10130, zone #22, cage #23, hen, wolf), normalize/
  summary, candidates, planner routes, refusals.
- Targeted: 199 passed (remainder2 + remainder +
  decision_llm + outcome audit).
- Full offline suite (exact AGENTS invocation): 9106 passed, 2 skipped, 13 deselected (first run 13 failed: unconditional ANIMALTRAIN labor want + postcondition/typed-ids audit tables + 1 load-flaky dfh zombie test that passes on rerun; all fixed/gated, rerun green)
- Ruff `src tests proof/r2-21-remainder2/probe.py`: clean.

## Remainder (honest)

R2-21 stays OPEN: irrigation, seed-reserve, lye potash
route, yield-stack measurement, milk-completion,
remaining UNVERIFIED marks, per-animal history,
work-animal assignment to a dwarf, restraint assignment.
Taming proven for initial taming only (level 9 → 0);
retraining/reversion over time not observed. Clutch
hatching not observed. Cage-trap capture itself not run
(wolf capture state staged, disclosed above).

## Teardown

Scratch :172/5072 torn down via teardown_scratch.py teardown rc=0, check rc=0: DF pid 36899 and Xvfb pid 24913 gone-confirmed, ports 5072/8862 free, display :172 socket free. Main fort untouched.
