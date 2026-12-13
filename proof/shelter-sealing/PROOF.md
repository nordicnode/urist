# Shelter-sealing — audit, fix, live proof

Branch `track/shelter-sealing` off `875d2ad`. VM only; main fort
Zokunthob never touched. Scratch stack :98 / RPC 5001 / recorded
HTTP 8770 (no daemon; proof drives `decide()` + `act()` directly),
save `shelter-sealing-clean` (fresh copy of the clean base).
Stack file: `~/workspace/df-agent-harness/scratch/shelter-sealing/stack.json`.

## Audit findings (live fort + journal, 2026-12-13)

Live Zokunthob snapshot (tick 331759, paused): 17 citizens, surface
camp z55, Still/Kitchen/Carpenters/Loom/Craftsdwarfs/FarmPlot/Wagon/
Chair/3 Civzones, **no Door, no burrows, alert Inactive**, military
section: "No door to lock (no seal possible)". Journal: decision 523
(tick 300164) `make_door` queued ok=1; decision 548 (tick 339445)
build shelter door at (96,95,54) ok=0 "site not free: tile 96,95 is
WALL". No shelter decisions after the restore.

Root gaps found:

1. **Deep read as shelter-dug.** The daemon's deep branch set
   `shelter_stage="dug"` unconditionally and the planner forced
   deep⇒dug, so the doorway/room beside the stair landing were never
   dug; the route stuck on a failing/banned `build_door` against a
   wall tile. Burrow+alert was the only "shelter" the fort ever got.
2. **Surface Shelter burrow read as complete.** The route treated
   burrow-exists as done; the burrow collect carried no bbox, so a
   625-tile surface burrow was indistinguishable from the 9-tile room.
3. **Open doorway flank.** The §5 room dug around the doorway leaves
   a walk-around; a door there seals nothing. No wall-build action
   existed.
4. **Lock rule sealed empty rooms.** Near/critical tier was
   hostile-to-nearest-citizen distance: a far gatherer with hostiles
   near him locked the door while the camp was still pathing in.
5. **Cadence.** 1200-tick advance window / 30 s between decides; a
   hostile at ~1 tile/10 ticks crosses the 99-tile spawn distance
   inside one window.
6. **A forbidden door is not a seal** (found live on scratch, below).
7. **Dead invaders counted as hostiles** (found live, below):
   stand-down never fired after a siege was killed.
8. After shelter completion the derived dig-site stairs move a level
   down and the route dug an up-stair below the finished shelter.

## The door-lock finding (live scratch, staged)

Lock = `door_flags.forbidden` write, verified read-back. But
citizens touching the door clear the forbidden bit and pass, at any
re-lock cadence tried (300 ticks): an outsider citizen re-entered,
and with a real goblin invader staged at the landing beside the
doorway, the goblin was inside the room (97,94,174) within 7
re-lock cycles. A hostile standing on the door tile also captures
it (`taken_by_invaders`), after which `lock_door` refuses.
Conclusion: burrow+alert+locked door is not a seal; the doorway
must be walled.

Wall-seal construction has its own trap: idle citizens in the 3x3
room stand on the wall tile and the ConstructBuilding job suspends
("Creature occupying site") — one run exceeded the 120 s action
timeout. `build_wall` now traffic-restricts the tile and its
orthogonal neighbours and clears the job suspension on every poll;
the wall then built in 4–69 s across runs. Shrinking the burrow to
exclude the wall tile does not work (job outside the burrow is
never taken) — measured, rejected.

## Fix

- Daemon derives shelter stage/geometry from tiles in the deep
  branch too; direction probe prefers solid doorway flanks, records
  open flanks as `shelter_flank_open`, abstains when unreadable.
- Burrow probe carries `bbox`; new `retarget_burrow` action moves a
  surface Shelter burrow underground (same id/alert/units, verified
  tiles+bbox). Unreadable bbox ⇒ abstain, never assume complete.
- New `build_wall` / `remove_wall` actions (nearest wood/boulder/
  block; verified by tile shape; idempotent; occupancy handling
  above; removal via `dfhack.constructions.designateRemove`).
- Planner route: wall open flank → dig doorway → dig room →
  make/build door → create or retarget burrow → food stockpile →
  1x1 wood stockpile (wall-seal material reserve). Completion is
  read from door + Shelter bbox, independent of the moved dig site.
- Lock rule: hostile distance to the doorway + inside fraction.
  Lock when all inside; or hostiles ≤25 tiles from doorway with
  ≥half inside; or ≤8 tiles regardless. With **every** citizen
  inside, also wall the room tile beside the door
  (`threat:seal_wall:bldg_<id>`), emitted even when the door is
  already locked or captured; the lock step itself is skipped for
  captured doors (`captured` now probed in buildings.lua).
- Stand-down: lower alert, then `remove_wall`, re-open door.
- Daemon siege window: while ≥3 hostiles and unsealed (alert not up
  on Shelter, or any unlocked door, or malformed sections), advance
  window shortens to ~150 ticks / 5 s.
- `units.lua` / `status.lua`: dead units are not hostiles/threats.
- Catalog: three new actions registered; cap re-measured
  50,800 → 51,200 (live catalog 50,120, omitted []).

## Live proof (final run, staging disclosed)

`proof/shelter-sealing/bringup.py` + `live_proof.py`, log at
`~/workspace/df-agent-harness/scratch/shelter-sealing/live-proof.log`.
Staged live-fort shape first: stair + daemon-derived §5 room dug so
the site reads deep with shelter doorway solid
(`shelter_stage=doorway`, `shelter_flank_open=[[96,96,174]]`,
doorway (96,95,174), room [97,94,174,99,96,174]), plus a
pre-existing 625-tile surface Shelter burrow. Planner route then
ran unaided: wall flank → dig doorway → dig room → make_door →
build_door (#9) → retarget (625 tiles cleared, bbox = room, 9
tiles) → food stockpile #10 → wood stockpile #11. Haulers stocked
the room: `WOOD=1 BARREL=4 BOX=1`.

Siege leg: one citizen teleported 50 tiles out (gatherer staging,
onto a verified FLOOR tile); injected 5 far hostiles ⇒ no lock
before gather, alert raised; all 7 inside after **1069 ticks**
(earlier runs 1279–3685). All-inside decide emitted lock + wall;
wall built at (97,95,174) ConstructedPillar from the reserve log,
door locked. Four real GOBLIN invaders spawned (EVIL civ,
`active_invader`; three at the stair, one at the landing beside
the doorway), path goals set to the room centre, 4×1500-tick runs:
hostiles moved around the stair/landing/door tile, **entered=[]
every leg, citizens 7/7 inside alive**. The door's forbidden bit
read False (citizen touch / capture) — the wall, not the door, is
the seal, and it held.

Stand-down: goblins killed (`blood_count=0` staging; corpse
hostile-count bug found and fixed above), decide emitted
lower-alert + `remove_wall`; wall removed (FurrowedSoil),
citizens left (inside 1/7 after 310 ticks). **LIVE PROOF PASS.**

## Tests / suite / teardown

- Targeted: planner Shelter/Sealable, actions Wall/Burrow,
  battle Siege, decision_llm Catalog — green (60 passed in the
  combined targeted run; fixtures grounded in the live shapes
  above, incl. captured/locked-door wall emission, stand-down
  order, malformed flank/bbox abstention).
- Full offline suite (exact AGENTS invocation): 8817 passed, 2 skipped, 13 deselected, 1961 subtests (6:07). First run caught two pins (postcondition kwargs for the three new actions, VG-15 isDead call count) — fixed, suite re-run green.
- Ruff clean on `src/`, `tests/`, `proof/shelter-sealing/`.
- Teardown: df pid 30377 SIGKILLed, xvfb pid 30363 SIGTERM exited,
  stack DOWN (all pids gone, ports free), teardown rc=0;
  `teardown_scratch.py check` rc=0 (both pids down). Earlier
  scratch stacks in this track were likewise torn down rc=0.

## Honest limits

- Wall-seal only when every citizen is inside; stragglers cut off
  by the ≤25/≤8-tile lock tiers rely on the door lock alone until
  they are in or the map clears.
- Wall material is the nearest accessible log/block; the room wood
  reserve makes that the in-room log in the normal case, but if the
  reserve was consumed the builder may haul from outside.
- Building-destroyer hostiles were not staged; a constructed wall
  is not proof against them.
- Gather time varies (1069–3685 ticks measured); the 150-tick siege
  window bounds decision latency, not dwarf pathing.
- Migrants arriving mid-siege are outside the seal; the alert
  burrow pulls them toward the room but the wall blocks entry
  until stand-down.
