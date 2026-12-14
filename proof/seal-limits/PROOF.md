# Seal-limits — seal-hardening remainder limits

Branch `track/seal-limits` off `ed12561`. VM only; main fort
never touched. Scratch stack :174 / RPC 5074 / recorded HTTP
8874 (no daemon; proof drives `decide()` + `act()` directly),
own DF copy under `scratch/seal-limits/df`, save
`seal-limits-clean` (fresh clean base). Stack file:
`~/workspace/df-agent-harness/scratch/seal-limits/stack.json`.
Log: `~/workspace/df-agent-harness/scratch/seal-limits/live-proof.log`.

## Scope pick

Seal-hardening (b259ada) honest limits: (A) no admission
while hostiles ≤25 tiles; (B) FB/demon/werebeast destroyers
unflagged by race; (C) door rebuild waits if carpenter +
door items destroyed. Highest survival subset = B + C.
A stays: opening the seal with hostiles inside 25 tiles
trades the room for one citizen, and the remove-wall →
enter → re-wall race cannot be made safe at that range.

Audit also found B was worse than recorded: the shelter
rule's count tiers (≥3 any distance, ≥2 near/critical)
never fired for a LONE destroyer at all — one forgotten
beast produced no alert, no lock, no wall until it arrived.

## Fix

- Observe (units.lua + units_lite.lua): hostile records
  carry `building_destroyer`, the caste-raw level
  `caste.misc.buildingdestroyer` (live-probed 2026-12-13:
  2 for troll / FORGOTTEN_BEAST_1 / DEMON_1 / TITAN_1 /
  NIGHT_CREATURE_*, 1 for CROCODILE_CAVE, 0 for goblin;
  162 destroyer races in this world). Race-name list in
  military.py is now only the fallback for older states;
  malformed levels (bool/str/negative) are ignored.
- `assess_threat` passes the level through (it previously
  rebuilt hostile dicts and dropped it — classify never
  saw it); `classify_hostile` flags from level ≥1.
- Shelter rule fires on any single flagged destroyer at
  any distance (lone goblin thief still does not trigger).
  The destroyer-tier wall (≤25 tiles, ≥half inside) now
  covers generated destroyers too.
- Stone door fallback: new `make_stone_door` job spec
  (ConstructDoor 69, live-probed; mason, 1 boulder, the
  make_coffin direct-queue shape) wired through materials,
  postcondition, catalog, suspended-job diagnosis
  (workshop-determined labor + stone/wood alternatives).
  Shelter route queues wooden door at carpenter first,
  stone at mason when carpenter/wood is gone; waits when a
  CustomReaction (possible wooden door) is already queued.

## Live proof (staging disclosed)

Shelter built by planner route as in seal-hardening
(doorway (96,95,174), room [97,94,174,99,96,174], stocked
BARREL/WOOD). `bringup.py` + `live_proof.py`, leg 3
finished via `resume_leg3.py` after staging bugs
(workshop kind `mason` not `Masons`; derived stairs z174
sited the mason underground; soil level = stone 0, so 3
granite boulders staged via createitem — a real fort digs
to rock).

1. **Lone destroyer**: real FORGOTTEN_BEAST_1 invader
   (EVIL civ, active_invader+marauder) 40 tiles out →
   observe hostile `{race: FORGOTTEN_BEAST_1,
   building_destroyer: 2}`; decide emitted shelter
   decisions. Lone GOBLIN control: `building_destroyer: 0`,
   no shelter decisions.
2. **Destroyer-tier wall**: straggler teleported out,
   6/7 inside, alert up, real FB 20 tiles from doorway
   (lock tier, not critical) → `build_wall
   threat:seal_wall:bldg_9` + lock emitted despite the
   straggler; wall ConstructedPillar at (97,95,174);
   FB entered=[], citizens 7/7 alive.
3. **Stone door**: stand-down + wall removed; shelter door
   and carpenter deconstructed (staging the rampage
   outcome), door items GC-flagged, mason built → route
   queued `make_stone_door` at mason #13 (job 178, boulder
   consumed stone 3→2), then `build_furniture Door` at
   (96,95,174); door #14 stands there, material granite
   (mat 0:172 read back live). The resume run's final
   assert tripped on its own re-run bookkeeping
   (saw_stone from the previous run) after the door was
   placed — recorded honestly; every leg assert passed.

## Tests / suite / teardown

- New: caste-level flags generated destroyers
  (FB/demon/night creature/cave crocodile, goblin 0),
  malformed level never guessed + race fallback, lone
  destroyer shelters at any distance vs lone goblin,
  destroyed-door stone fallback without carpenter (+ no
  stone abstains). Fixtures grounded in live values above.
- Full offline suite (exact AGENTS invocation): 9120 passed, 2 skipped, 13 deselected,
  1963 subtests (7:22).
- Ruff clean on changed src/tests/proof.
- Pre-push self-review: full diff re-read as critic;
  one finding fixed (stone fallthrough while a wooden-door
  CustomReaction may be queued — now waits). Malformed
  level table covered; no new endpoints.
- Teardown: df pid 71651 SIGKILLed, xvfb pid 71627 SIGTERM
  exited, stack DOWN, `teardown_scratch.py check` rc=0.

## Honest limits

- Admission still only opens while every hostile is >25
  tiles from the doorway (limit A, deliberate — see scope).
- Door rebuild still waits if BOTH carpenter and mason
  (or wood and stone) are gone; the wall-seal seals
  without a door meanwhile.
- A lone destroyer anywhere on the map (e.g. an unbreached
  cavern FB reading hostile) raises the shelter alert;
  stand-down fires when the map clears. Survival trade,
  deliberate.
- Level-1 destroyers (cave crocodile etc.) trigger the
  same seal as level 2; a stone door would stop them, but
  the wall tier does not distinguish — conservative.
