# Seal-hardening — RR3-6/7/9 audit, fix, live proof

Branch `track/seal-hardening` off `a073137`. VM only; main fort
and food-buffer scratch never touched. Scratch stack :161 /
RPC 5061 / recorded HTTP 8851 (no daemon; proof drives
`decide()` + `act()` directly), own DF copy under
`scratch/seal-hardening/df`, save `seal-hardening-clean`
(fresh clean base). Stack file:
`~/workspace/df-agent-harness/scratch/seal-hardening/stack.json`.
Log: `~/workspace/df-agent-harness/scratch/seal-hardening/live-proof.log`.

## Audit (mechanics, wiki + live)

- **Building destroyers** (wiki "Building destroyer", checked
  2026-12-13): level 2 (troll, ogre, ettin, cyclops, minotaur,
  giant, hydra, dragon, …) destroys doors of any material;
  level 1 (cave crocodile, giant cave spider/olm/toad) wooden
  doors/hatches only. **Completed constructions are safe from
  both** — a constructed wall is terrain to them. Material
  choice therefore does not save a door against level 2; the
  wall-seal (any material) is the only seal. A destroyer only
  generates the destroy job when the door blocks its path to a
  target: with citizens evacuated, a staged troll stood inert
  at the landing for ~8000 ticks; with citizens inside it
  smashed the locked wooden door (twice, ~1500–4500 ticks).
  After the door it rampaged surface workshops (carpenter
  destroyed in one run) — door rebuild must not assume the
  carpenter survives.
- **Stragglers**: wall-seal waited for every citizen inside;
  at the ≤25/≤8 lock tiers a cut-off straggler relied on the
  forbidden door, which leaks (citizens clear its bit,
  hostiles follow/capture — shelter-sealing proof).
- **Migrants**: alert burrow restricts jobs, not movement; a
  mid-siege arrival outside a walled seal had no admission
  path until stand-down. A create-unit citizen has no
  migration goal and stands idle (measured); real migrants
  path to the fort (a real 4-dwarf wave arrived during this
  proof and entered).
- **Door rebuild gap** (found live): after the troll smashed
  the door, the shelter route derived the doorway from the
  moved dig-site stairs and dug an up-stair below the room
  instead of replacing the door.

## Fix

- `military.BUILDING_DESTROYER_RACES`: full level-1 + level-2
  list (was troll/giant/titan/dragon only), so assessment
  flags ogres/ettins/etc. Forgotten beasts/demons/werebeasts
  carry the tag but race ids do not name it — unflagged,
  recorded below.
- Wall-seal emission (`_shelter_lock_decisions`) now also
  fires: hostiles ≤8 tiles from doorway with ≥1 citizen
  inside (RR3-6: waiting loses the room, not just the
  straggler); or a building-destroyer hostile ≤25 tiles with
  ≥half inside (RR3-7: do not wait for the last straggler
  while a troll eats the door).
- Admission (RR3-6/9): alert up, ≥1 inside, a citizen
  outside within 12 tiles of the doorway, every hostile
  >25 tiles away, and evidence a seal exists (door forbidden
  or outsider at the door — touching it clears the bit) →
  `remove_wall` + `unlock_door` (`threat:admit_*`); the
  all-inside rule re-walls behind him. Hostiles closer than
  25 keep the seal shut.
- Door rebuild: burrowed room with no adjacent door →
  rebuild in the doorway derived from the room (food
  stockpile sits at the far corner, naming the doorway side;
  else dig-site shelter direction; else abstain), make_door
  first when no door item. Independent of moved dig site.

## Live proof (staging disclosed)

`bringup.py` + `live_proof.py`, legs 4–6 finished via
`resume_migrant.py` after staging bugs (fort civ is
`df.global.ui.civ_id`/`group_id`, not plotinfo; create-unit
citizen idle). Shelter built by planner route as in
shelter-sealing (doorway (96,95,174), room
[97,94,174,99,96,174], stocked BARREL/WOOD/BOX).

1. **RR3-7 door**: citizens staged inside, door locked, real
   TROLL invader (EVIL civ, active_invader+marauder) at the
   landing → locked wooden door **destroyed**; route rebuilt
   it (`queue_job make_door` → `build_furniture` at
   (96,95,174)).
2. **RR3-6/7 wall tier**: straggler teleported 40 out, rest
   gathered inside on alert (3353 ticks to 6/7); injected
   trolls 20 tiles from doorway → wall+lock emitted despite
   straggler; wall built at (97,95,174) ConstructedPillar.
3. **RR3-6 admission**: hostiles far, straggler staged at
   landing → `admit_wall`+`admit_unlock` emitted, wall
   removed (FurrowedSoil), straggler entered 7/7, re-walled.
4. **RR3-9 migrant**: real 4-dwarf migrant wave arrived
   mid-proof outside the seal; admission fired as they
   neared, all 11 inside, seal re-walled. (Path goals set
   per leg, disclosed; admission/re-seal are planner's.)
5. **RR3-7 wall**: real troll invader at landing, path goal
   room centre, 4×1500 ticks: entered=[] every leg,
   citizens 11/11 inside alive, wall ConstructedPillar
   throughout; door propped open/forbidden cleared — wall,
   not door, held.
6. **Stand-down**: alert lowered, wall removed, citizens
   left (inside 2/11). Final paused assert was interrupted
   by my teardown killing DF first — every leg assert before
   it passed; recorded honestly, not claimed as PASS print.

## Tests / suite / teardown

- New: critical-doorway wall with straggler out (and empty
  room no-wall), destroyer lock-tier wall vs goblin control,
  admission open/closed gates (far outsider, closing
  hostiles, gathering-phase no-spam, at-door outsider),
  destroyed-door rebuild with moved dig site, destroyer race
  coverage. Fixtures grounded in live shapes above.
- Full offline suite (exact AGENTS invocation): 9011 passed,
  2 skipped, 13 deselected, 1963 subtests (6:39).
- Ruff clean on changed src/tests/proof.
- Teardown: df pid 40871 SIGKILLed, xvfb pid 40850 SIGTERM
  exited, stack DOWN, `teardown_scratch.py check` rc=0.
  Earlier stacks in this track likewise torn down rc=0.

## Honest limits

- Admission only opens while every hostile is >25 tiles from
  the doorway and the outsider is within 12; a straggler or
  migrant arriving with the siege already close stays outside
  until stand-down — opening then trades the room for one
  citizen. No second shelter exists for them.
- Forgotten-beast/demon/werebeast destroyers are not flagged
  by race; they still get the ≤8 critical wall and the
  all-inside wall, just not the ≤25 destroyer tier.
- If the carpenter (and every door item) is destroyed with
  the door, rebuild waits on workshop recovery outside this
  route; the wall-seal still seals without a door.
- Wall material is nearest log/block; reserve log in room in
  the normal case (unchanged from shelter-sealing).
