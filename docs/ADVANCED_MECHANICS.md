# Advanced-mechanics library — design and build plan

The harness must provide a way for the model to do every advanced
DF mechanic, because the mechanics cannot be explained to the model
in the prompt. The harness holds the knowledge (a composed
task/recipe); the model names the goal, the harness walks it through
the steps with material checks at each one. Each mechanic is a
composed task with prerequisites, ordered steps, per-step
verification, failure diagnosis with cause + fix, and the same
have/need material checks as the general material-awareness work.
Steps come from the local DF wiki index, verified live against the
game, never guessed.

Synthesized 2026-11-27 from three file-only research passes (wiki
research, DFHack/code anchors, burrows/squads/floods). Every fact
below traces to one of those passes; "unknown" means the research
could not establish it from files and it needs a live probe.

## 0. The framework first (foundation for everything)

`Daemon.run_task` today is single-action only: one `queue_job` (or
one designation for `gather`) + wait-for-disappearance + a
cancellation check. There are no steps, no per-step prerequisites
beyond the single `need` workshop, and no step-by-step
verification. `TASK_DEFS` has only 5 tasks (brew, cook, make_bed,
make_barrel, gather) — basic production only. `wait_job` is recorded
but unused by verification. `_task_plan` fabricates its 4 steps from
the single spec.

Generalize before building any mechanic:
- A task is an ordered step list. Each step names a harness action
  (or a sub-task), its prerequisites (site, materials, labor), and
  its end-effect verification (a state re-read that proves the step
  happened, not just that the action returned ok).
- A step that fails stops the task and returns the diagnosis: what
  failed, why (the cause in game terms), and the exact fix (the
  corrective action + what it needs). Same rule as the action
  fail-fast work: every failure names the fix.
- Materials for each step go through the have/need machinery
  (exact counts, fail fast naming the gathering step).
- `TASK_DEFS` gains a `steps` form; the single-action form stays
  as a one-step task. `_task_plan` renders the real steps.
- Verify the framework live with the first mechanic (the well),
  not with a mock: a run where the model requests the well (or the
  harness suggests it) and the well gets built through the composed
  task, each step verified.

## 1. Wells (first mechanic — water access)

Materials (wiki *Well* infobox; DFHack `building_inputs[Well]`
confirms): **1 block + 1 bucket (lye/milk-free) + 1 chain + 1
mechanism**. The wiki says "1 chain **or** 1 rope" but DFHack's
filter table lists only CHAIN — verify live before promising rope
support. Labor depends on block material (stone: Masonry; wood:
Carpentry; metal: Blacksmithing/Weaponsmithing/Armoring/Metalcrafting).

Rules (wiki *Well*, *Well guide*):
- Built on an open-space or downward-slope tile (usually channeled),
  with adjacent floor tiles. No water needs to be underneath to
  build it — only for it to be active.
- Clear vertical pathway straight down to the water source is
  mandatory. Wells cannot function through a stairwell. Hatches,
  floor bars and floor grates block function if between well and
  water (they allow function again if opened with a lever).
- Water source: any water **≥3/7 deep**, at least 1 z-level
  somewhere directly below the opening; any distance below (deeper
  = slower bucket travel). If 7/7 water is somewhere directly
  below, the top tile's depth doesn't matter.
- Brooks: channel off the surface first. Aquifer: channel a 1×1
  square above it; "it will automatically fill and never flood."
- Using the well 10 times removes 1/7 water from the tile below.
  A well above-ground in a freezing biome loses its water tile to
  freezing and is dismantled — keep it ≥1 z-level above outdoor
  water or put the source underground.
- Well water is not cleaned or desalinated. Drinking stagnant water
  gives a bad thought and can infect wounds. Badly wounded dwarves
  drink only water while recuperating and won't go to the well
  themselves.
- A well is a hole in the floor: dwarves can fall through it;
  swimming enemies can path in (grates block swimmers but not
  building destroyers from below).

Construction route: `dfhack.buildings.constructBuilding` with
`type=df.building_type.Well`, `subtype=-1` (no well subtype enum;
the `act_furniture.lua` pattern). Named material args (`bucket`,
`chain`, `mechanism`) can pin specific items. No `build_well`
action exists; `PLACEMENT_KINDS` has no "well" entry yet.

Verification: working well reads "active"; obstructed or
insufficient water reads "dry". No well-specific state is read by
the harness today (`building_wellst` fields are not defined
anywhere in the repo — no df-structures XML). Verify "well works"
indirectly: check the tile(s) below for water (slice/column reads)
and/or observe dwarves drinking from it.

Ordered steps (from scratch): secure a water source ≥3/7 deep (or
dig a reservoir and fill it) → channel a 1×1 open-space tile
directly above it, keeping a clear vertical shaft → make/acquire 1
block, 1 bucket, 1 chain/rope, 1 mechanism → build (`b-m-L`) →
verify "active" (if "dry", check depth and obstructions).

## 2. Screw pumps (second — moves water up 1 z)

Materials: **1 block + 1 enormous corkscrew + 1 pipe section**.
Any material for water; each component must be magma-safe for
magma. Labor: carpentry, metalsmithing, or masonry depending on
block material. Job requirement: Pump operator (manual operation).

Rules (wiki *Screw pump*, *Power*, *Machine component*):
- Pump is 2 tiles × 1 tile but needs 4 tiles in a row: fluid
  source, 2 pump tiles, fluid output. The tile clicked becomes the
  output side; orientation is chosen at construction and cannot be
  changed afterwards (deconstruct and rebuild).
- Fluid is taken from one level below the tile next to the input
  side and moved to the tile next to the output side — it lifts
  fluid **up one z-level, to the pump's own level**. It never pushes
  fluid above its own level; higher lifts need a pump stack.
- Intake liquid must be **≥2/7 deep**. The space above the fluid
  source cannot be a floor, stairway or wall; pumps can pull through
  a grate, floor bars, or constructed fortification below. Stairs in
  the intake tile block it entirely.
- The input tile is where fluid enters and where the operator
  stands; it does not block flow or movement. The output tile is
  impassable to both fluid and movement.
- Pumping salt/stagnant water produces clean water.
- Needs **10 power**. Windmill (40/20/0 by wind level; 4 logs +
  Carpentry; center tile must be "outside") or water wheel (100,
  net +90; 3 logs + Carpentry; flowing water ≥4/7 deep under at
  least one of its 3 tiles). Gear assemblies cost 5 power each,
  axles 1 per tile. A pump accepts/transfers power through either
  tile; adjacent pumps transfer power automatically. Manually
  operated pumps do NOT generate power. Pumps keep running 49 ticks
  after losing power.
- Exact numeric flow rate: the wiki does not give one — do not
  assert a number.

## 3. Reservoirs

A cistern: a room mined out and sealed (wall, floodgate, or bridge),
with water routed into it. Most are made refillable via levers
attached to the floodgate linking source to container (pressure
plates can automate it).

Rules (wiki *Reservoir*, *Well guide*):
- Properly constructed, water in a reservoir never freezes or
  evaporates and always stays fresh. A secured 20×25×1 underground
  reservoir "can last for many years without needing to be
  refilled" — but a reservoir for a well should be deeper, to
  prevent hauled water being "laced with mud".
- Desalinated water touching salt water becomes salty; fresh water
  touching stagnant water becomes stagnant — then all water must be
  pumped out for an attached well to be useful again. Stagnant
  water must be cleaned and salt water desalinated, both by a screw
  pump.
- If there is a path from the reservoir into the fortress (e.g.
  through a channeled hole or a well), it should be sealable —
  amphibious foes can path through the cistern and up the well. A
  fortification + isolation works against building destroyers;
  fortifications let 7/7 water through but block all else.
- Uses: internal well supply (wounded dwarves need fresh water and
  will die of dehydration without it, often during sieges); drowning
  chambers; mist generators; storing magma from a pump stack.

Ordered steps: mine out a sealed room → connect it to a water
supply via a channel with a **floodgate** (lever-linked) in the
connection → seal all other openings → open the floodgate to flood
the room; close it when full → build the well above it (see §1),
with a sealable barrier against swimmers.

## 4. Traps (next after wells — sites already exist)

Placement already computes trap sites (1×1, weapon/cage/stonefall)
but no creation action exists. General rule (wiki *Trap*):
- Built on a vacant floor (natural or constructed), indoors or
  outdoors. All need **one mechanism + a dwarf with mechanic labor**
  (higher skill = faster build). Only mechanics reload/clean them.
- Mechanism quality determines attack skill for weapon and
  stone-fall traps (Basic = Dabbling 0 … Masterwork = Legendary 15);
  it has **no effect on cage traps**.
- Conscious dwarves, guests, allies, caravans and domestic animals
  do NOT set off self-triggered traps; any unconscious creature
  (including your own dwarves) will trigger them. Thieves, flying
  creatures and some invaders may avoid/recognize them. Traps block
  caravan wagons but not traders with pack animals.

Per type:
- Stone-fall (`b-t-t`): **1 mechanism + 1 ordinary stone**
  (respects economic stone restrictions; cannot be loaded with
  clay). Usually won't kill outright but can break a bone; stone
  weight affects damage. **Re-arming required after every use** — a
  mechanic automatically reloads with a new stone. Does not alert
  to ambushes; the reload job can send mechanics into danger.
- Weapon (`b-t-o`): **1 mechanism + 1–10 weapons** (any weapon,
  including training weapons and trap-only weapons — menacing spike,
  spiked ball, enormous corkscrew, large serrated disc, giant axe
  blade). All weapons attack at once. Ranged weapons: one bolt per
  crossbow per trigger; when bolts run out the trap signals reload
  and stops firing. **No reset needed — resets automatically after
  an unknown period of time** (the wiki's own words — do not assert
  a number). **50% chance a kill jams the trap** (victim stuck);
  a mechanic automatically tries to clean it. Only jams on a direct
  kill, not a bleed-out.
- Cage (`b-t-g`): **1 mechanism + 1 cage** (any material; glass
  terrarium is as strong as a steel cage). Victim is captured
  unharmed. **Alerts to ambushes** when triggered by hidden
  invaders. **Re-arming: yes** — reset by hauling an empty cage to
  it (automatic by a mechanic, only when the Trap Rearming standing
  order permits). Dwarves only load empty cages. Captured creatures
  survive indefinitely in a cage; if left alone ~a year or longer
  the prisoner escapes. Titans, forgotten beasts and certain
  creatures are immune to traps entirely — except a webbed cage trap.
- Upright spear/spike traps (`b-t-u`, 1–10 spears/spikes, no
  mechanism unless linked) are a fourth type: they do not
  self-trigger and do not discriminate friend/foe.

Construction route: `dfhack.buildings.constructBuilding` with
`type=df.building_type.Trap`, `subtype=<df.trap_type value>`
(`StoneFallTrap`, `WeaponTrap`, `CageTrap`, `Lever`,
`PressurePlate`, `TrackStop` — from DFHack's own
`buildings.lua:298-338` `trap_inputs` table). Filters default via
`buildings.getFiltersByType`, so passing only type+subtype suffices.
**Discrepancy to resolve live:** the DFHack table lists mechanism
only for cage traps (no cage in the filter list) while the wiki
says a cage must be provided — verify live before trusting either.
The harness's `act_build.lua` hardcodes the subtype lookup to
`df.workshop_type[...]` — a trap subtype would error as "unknown
workshop subtype". It needs a type-aware lookup (`df.trap_type` for
`Trap`). The `act_furniture.lua` pattern (non-workshop types,
`subtype=-1`) is the model; traps use a real subtype instead.
Trap state (loaded/unloaded, contents, jammed) is not read by the
harness today (`building_trapst` fields not collected) — add a
read-back or verify via the `t` query state.

## 5. Strange moods (fey moods), artifacts, engraving

### Detection (anchors already exist)
- Per citizen, the harness already collects `mood` (raw int) and
  `mood_name` (`units.lua:112-125`, `units_lite.lua`, `probe_unit.lua`).
  `docs/OBSERVE.md:118` documents them (`-1`/`"none"` when no mood).
- Current job is also collected (`u.job.current_job` → type/id/pos).
  Exact job types (fixture `runtime-enums-0.47.05-r8.json`):
  `SeekArtifact`, `StrangeMoodCrafter`, `StrangeMoodJeweller`,
  `StrangeMoodForge`, `StrangeMoodMagmaForge`, `StrangeMoodBrooding`,
  `StrangeMoodFell`, `StrangeMoodCarpenter`, `StrangeMoodMason`,
  `StrangeMoodBowyer`, `StrangeMoodTanner`, `StrangeMoodWeaver`,
  `StrangeMoodGlassmaker`, `StrangeMoodMechanics`.
- Consumers already exist: `events.py:295-300` (mood ≠ "none" →
  info-level distress note), `attention.py:178-180` ("in a <mood>
  mood" in the unit state line), `briefings.py:81-93`
  (`strange_mood` briefing). What is missing: detection of a mood
  STARTING (attention event), what the dwarf claimed, and the
  actions to satisfy it.

### Rules (wiki *Strange mood*, *Legendary artifact*)
- Requires **≥20 dwarves** in the fortress; at most one mood active
  at a time; artifact caps apply (max artifacts = lower of
  items-created ÷ 100, or revealed subterranean tiles ÷ 2304).
  **The fort has 7 citizens — live verification of a real mood
  needs a synthetic test (DFHack `strangemood` can force one:
  `-force -unit -type <type> -skill <skill>`) or a bigger fort.**
  Do not claim a live mood verification that did not happen.
- Frequency: internal counter starts at 1000, decremented every 100
  frames, reaching zero in ~3 months; then a 1-in-500 chance per
  check (~2.4%/day, ~52%/month, no guarantee).
- Eligibility: `[STRANGE_MOODS]` token (dwarves by default);
  permanent resident only; decided by actual profession. A dwarf who
  already made an artifact is never eligible again (at most one mood
  per dwarf per lifetime). On-duty military (other than Recruit)
  cannot enter moods; children can (babies cannot).
- Stages: announcement (does not pause the game) → claim a workshop
  matching their highest "moodable" skill (they kick out any dwarf
  using it; if no appropriate workshop exists/is accessible they
  don't claim one — **a moody dwarf cannot build a workshop
  themselves**; another dwarf must build it) → gather materials in
  order (you must provide the next one before they continue) →
  construction (the game pauses and centers; usually +20,000 XP in
  the skill → Legendary, except possessed). Live 2026-12-04: a
  forced mood arrives as the `StrangeMood*` job with `job_pos`
  `[-30000, -30000, -30000]` (DF's unset-coordinate sentinel)
  while unclaimed — the null pos, not a workshop at those
  coordinates, is the "not claimed yet" signal. The demands
  already exist in the job's `job_items` before the claim
  (a forced mason mood demanded 2 inorganic boulders, flags
  `0/0/64`, before any workshop existed).
- Demands: first demand is based on the mood skill (stoneworkers →
  boulders, woodworkers → logs, leatherworkers/tanners → leather,
  weavers/clothiers → cloth, metalworkers → metal bars, gem
  cutters/setters → rough gems, glassmakers → raw glass, bone
  carvers → bones). Then 1–3 base items + up to 7 decoration items
  (wood logs, metal bars, small gems, rock blocks, rough gems,
  boulders, bones, leather, cloth, raw glass). Fey states demands
  plainly; secretive sketches pictures (examine the claimed workshop
  while the dwarf waits inside); possessed mutters cryptically.
  Preferences matter (metalworkers demand adamantine/divine metals
  if available, else a preferred metal if ever smelted).
- Failure: if the dwarf cannot get the workshop/materials, they go
  insane after **exactly 50,000 ticks (~41.66 days)** of idling
  without the required workshop or item. The countdown resets after
  every item brought and doesn't run while fetching, working, or
  traveling. Insanity: stark raving mad, melancholy, catatonic
  (harmless) or berserk (attacks everybody). Any insane dwarf "will
  soon die, one way or another." Mood also fails immediately if the
  claimed magma forge loses power, the claimed workshop is
  deconstructed/destroyed/toppled, or a permanent building material
  of the claimed workshop is forbidden. Moody dwarves don't eat,
  drink, or sleep.
- Types: Fey (plain demands), Secretive (sketches), Possessed
  (cryptic, **no XP gain**), Fell (claims a butcher's/tanner's shop,
  murders the nearest dwarf, bone/leather object; only highly
  stressed dwarves), Macabre (like fell but no murder; needs bones,
  skulls, or vermin remains; only highly stressed dwarves).
- The artifact: unique, named, unsurpassable quality; each dwarf at
  most one in their life. Artifact weapons/armor get a **×3 quality
  bonus** to accuracy/deflection (vs ×2 masterwork); blades are not
  sharper and do no more damage; artifact weapons never dull.
  Artifact clothing is immune to wear. Artifact doors/hatches are
  **indestructible, instantly-lockable gates, immune to building
  destroyers**. Artifact furniture greatly raises room value.
  Creator gets a very strong happy thought plus partial immunity to
  insanity from prolonged stress.

### What is missing (build list)
- Claimed workshop / demanded materials: nothing in the repo reads
  them. `units.lua`/`probe_unit.lua` collect only job type/id/pos —
  no `job_items`, no worker link. The struct field exists in
  principle (`act_job.lua:60` proves `df.job` has `job_items`; each
  `df.job_item` carries `item_type`, `item_subtype`, `mat_type`,
  `mat_index`, `quantity`, `flags1/2/3`). A new probe must read the
  moody dwarf's current `StrangeMood*`/`SeekArtifact` job's
  `job_items` to get the demanded materials in order. The claimed
  workshop is findable by matching the mood job's `pos` to a
  building's centre, or via `buildings.lua` (`jobs` count per
  building — count only, not job ids).
- `showmood` is the DFHack-native answer but is **not Lua** (compiled
  plugin; "Shows all items needed for the active strange mood").
  Callable only via the guarded `/v1/actions/command` route, not a
  typed endpoint. Use it as a cross-check, not the route.
- Mood announcements reach the harness only by substring on report
  text ("taken by a fey mood") — `reports.lua` collects no
  announcement-type field.
- Not found anywhere: `df.mood_type` enum member names/values; any
  `unit.mood_skill` field; any `unit.flags1/flags2` mood bit.

### Engraving — VERIFIED (live, scratch fort, 2026-12-04)

- Only natural stone can be smoothed (soil cannot; constructions are
  already smooth for most purposes). Designate smooth with `v-m`,
  engrave with `v-g`. Requires the DETAIL labor to smooth and to
  engrave (skill DETAILSTONE — 0.47.05 has one stone-detailing
  labor, not separate Stonecutting/Engraver labors). Natural stone
  must be smoothed FIRST; constructions do not need smoothing first.
- Smoothing increases zone/room value (smooth cave floor 4×, smooth
  cave wall 5×; constructed floor 7×, constructed wall 9×).
  Engraving adds 10 × material value × quality modifier (quality
  levels — 1×, -Well-crafted- 2×, +Finely-crafted+ 3×, *Superior*
  4×, ≡Exceptional≡ 5×, ☼Masterful☼ 12×). Wall engravings are
  directional (only the room containing the floor tile the engraver
  stood on gets the value). A wall can only be engraved once.
- **Happiness: "It is unknown if dwarves currently look at
  engravings" (marked [Verify] on the wiki) — do not claim
  engravings make dwarves happy.** The verified effect is room and
  fortress value. Removing a masterwork engraving causes an unhappy
  thought in the artist. Engraving gives only 10 XP per job — the
  lowest of any skill.
- Job types exist: `DetailWall`, `DetailFloor`, `EngraveSlab`
  (fixture). The job type depends on the tile SHAPE (wall vs floor),
  not on smooth-vs-engrave: smoothing and engraving a floor both
  spawn `DetailFloor`, a wall both spawn `DetailWall`.
- Designation struct: `blk.designation[x][y]`. **`designation.smooth`
  is a plain integer, not an enum** — `df.tile_smooth_designation`
  does not exist (the global is nil, probed live 2026-12-04). The
  values are DFHack's own quickfort dig module
  (`hack/scripts/internal/quickfort/dig.lua`, `values_run`):
  **0 = none, 1 = smooth, 2 = engrave**. The read-back counts by
  value, so smooth and engrave designations ARE distinguishable
  (and both from dig designations, which live in `d.dig`).
- The `designate_smooth` / `designate_engrave` actions follow the
  `act_dig.lua` pattern (new Lua file + `actions.py` wrapper +
  dispatch entry), writing `d.smooth` per tile **plus the block flag**
  (`b.flags.designated = true` — the digging gap proved the game's
  sweep only processes flagged blocks), then verifying via a
  re-read while paused (the designation is consumed when the game
  creates the job — `d.smooth` reads back 0 afterwards).
  `dfhack.job.checkDesignationsNow()` forces the check.
  No `dfhack.designations.*` Lua module exists.
- **The game does NOT enforce smooth-first.** Smooth=2 on a rough
  tile spawns a DetailWall/DetailFloor job that SMOOTHS the tile and
  never engraves it (proved live 2026-12-04: job 94 on rough stone
  floor (100,99,175) completed as `StoneFloorSmooth`, no engraving).
  The harness action refuses a rough tile outright rather than
  silently producing a smooth instead of an engrave. Preconditions
  mirror quickfort's `do_smooth` / `do_engrave`: smooth needs a
  hard natural material (STONE, FEATURE, LAVA_STONE, MINERAL,
  FROZEN_LIQUID), FLOOR or WALL shape, not hidden, not construction,
  not already smooth; engrave needs the tile already SMOOTH, not
  hidden, not construction, and carrying no engraving yet
  (`df.global.world.engravings` — fields `pos`, `tile`, `quality`,
  `artist`, `art_id`, `flags`; there is NO `id` or `name` field).
- Live proof (scratch fort, region2 clean base, 2026-12-04):
  smooth=1 on stone floor (94,100,175) → DetailFloor job in ~1 s,
  tile `StoneFloorSmooth` / SMOOTH in ~7 s; smooth=1 on mineral
  wall (93,92,175) → DetailWall job in ~1 s, tile SMOOTH in ~7 s;
  smooth=2 on the smoothed floor → DetailFloor job in ~1 s, an
  Ordinary engraving at the tile in ~7 s. Re-proved on second tiles
  (floor (99,96,175), wall (94,91,175)).

## 6. Floods — detection and response (general hazard pattern)

Prevention exists; detection and response do not. `digging.py`
warns "aquifer rock at z{z} — digging here floods the fort" and
"water at z{z} — digging here floods the fort"; `column.py` warns
the same. Every "flood" hit in the code is flood-FILL (the region
algorithm), not a fort flooding. No flood event kind, no flood
attention item.

- Detection: the observation already reads water per tile
  (`flow_size > 0`). A flood is scanned water that touches a
  lived room. The water scan is bounded to the bbox the fort
  areas union to, and the detector classifies every scanned
  cluster by the lived-room test below — it does not re-filter
  clusters by rect. Diff water tiles between snapshots and fire
  a flood event when water appears where it wasn't, with the
  location, depth, and what is at risk (dwarves, workshops,
  stockpiles) in plain words. It must distinguish a flood from
  normal water (a well, a brook, a reservoir) — only water
  touching the fort's lived/worked areas counts. **Lived-room
  test (2026-12-04, S2):** a fort-area rect is a bounding box —
  one area can span the whole map — so "inside a rect" alone is
  not enough. A cluster counts as a flood only when it touches
  a real lived room: a tile inside a building rect, a tile a
  citizen stands in or next to, or a tile in a lived spatial
  region whose tile-level flood-fill reaches a lived room. Block
  membership alone is NOT connectivity: the region flood-fill
  joins blocks by adjacency and a block is open when ANY tile
  is walkable, so a sealed pocket's block can sit in the lived
  region (S2 block 9448) while its tiles are walled off — the
  lived-block clause is gated on the `FLOOD_CONNECTIVITY_LUA`
  probe, which flood-fills from the cluster through open tiles,
  level and downhill only (unpressurized water never climbs to
  a higher z — the pocket's RAMP_TOP tiles sit directly above
  the water with the level above dry for in-game months), and
  is lived only on reaching a building or citizen tile.
  Only an explicit "not connected" isolates the cluster; no
  probe, a failed probe, or a capped fill all fail-safe to a
  flood. Water in an isolated dug pocket, or undug aquifer
  water, is reported as an isolated pocket and named, but never
  fires P1. (S2: 12 RAMP tiles, depth 5-6, at (67,124,z65),
  walled off in solid rock, fired P1 on every scan until the
  connectivity gate landed — the rect test and then the
  block-membership test both fired on it first.) Surface areas
  are excluded from the lived-region blocks (their open tiles
  include the outdoors), so on a fort whose main region is
  surface-labelled, corridor water is isolated until it reaches
  a room or a dwarf — the building-touch and citizen clauses
  carry detection there.
- Reading (already exists): `TileDesignation.flow_size` bits 0–2
  (0–7 depth), `liquid_type` bit 21 (false = water, true = magma),
  via `dfhack.maps.getTileBlock`. `survey.lua:60–110` does a full-map
  scan per block (verified live 2026-11-26: pool at z=174, (162,122),
  flow 7; aquifer water shows no `flow_size` until exposed). Slow
  (~10–15 s), cached per kind, never per tick. `slice.lua:106–180`
  and `column.lua:54–55` read per tile/block. The flood scan reads
  water in the fort bbox on the slow cadence, and `detect_flood`
  is the "water where it shouldn't be" detector (lived-room
  test above).
- Response (composed flood-response task): identify the source, wall
  it off or close the floodgate, drain it, rescue drowning dwarves —
  with per-step verification and failure diagnosis, same pattern as
  §0.
- Drain route: `Channel` a floor-tile path from the flooded area
  toward a lower outlet / map edge / cistern (`act_dig.lua` modes;
  `dig_to_completion` wraps it). **Tension:** `digging.py:58`
  `HAZARD_CLASSES` refuses digs into/through water ("digging here
  floods the fort"). A deliberate drain channel toward water is
  exactly what the current check refuses, so a flood-drain action
  needs its own check (channel away from the fort, toward a safe
  outlet), not `check_dig_box` as-is. The drain check's fort-area
  input is the precise building rects, not the spatial area
  bboxes: a bbox spans the whole map, so the outlet-clearance
  rule (outlet >= 3 tiles from a fort area) can never pass on
  such a fort (S2 2026-12-04).
- Flood control buildings: `Floodgate` (gate_flags: closed/closing/
  opening/collapsing/has_support; timer), `Hatch` (door_flags,
  close_timer), `GrateWall`/`GrateFloor`/`BarsVertical`/`BarsFloor`
  (same gate pattern). The harness already builds Floodgate, Hatch,
  Grate via `act_furniture.lua` (1×1, Construct job). No Trap/Lever
  in the furniture map.
- Lever linking: a lever is **not** a `building_type` — it is
  `building_trapst` with `trap_type == TrapType.Lever` (0);
  `BuildingTrapst` carries `linked_mechanisms` (vector of mechanism
  items). A link is a mechanism item in the lever's
  `contained_items` carrying general refs `BUILDING_TRIGGER`
  (lever) and `BUILDING_TRIGGERTARGET` (target). **No DFHack "link
  lever" API was found.** Precedents, both partial:
  `advfort.lua:1032–1044` `fake_linking` (self-described "fake",
  with a TODO for real linking) and `lever.rb` (legit pull: create
  a `PullLever` job on the lever; cheat pull: iterate
  `linked_mechanisms` and call `setTriggerState`). Lever
  construction has its material filter defined
  (`trap_inputs[Lever]` = 1 mechanism) but the harness has no
  Trap/Lever build action.
- General hazard pattern: floods are one case; the same detection +
  response shape covers other environmental hazards (magma,
  cave-ins, fire) as they are added — not a one-off flood hack.
  (Do NOT use `drain-aquifer.lua` — it strips aquifer flags
  map-wide, irreversible. `liquids.paint` is unprobed and its
  argument semantics are undocumented.)

## 7. Invasions and burrows

### Invasions — detection exists, response does not
- `events.py` has an INVASION handler (fires a critical event),
  `briefings.py` has an invasion briefing, the planner has threat
  tiers (near 15 tiles, critical 5 tiles; at critical it holds the
  game paused until the threat moves away). But the briefing tells
  the model to "muster the military" and there IS no military —
  `planner.py:337` says "no military exists; shelter by pausing
  only if it...". The only response is pause and wait.
- **Briefing drift (flagged by research):** `briefings.py`
  invasion/hostile/new_arrival options promise "muster the
  military", "seal the entrance (raise the drawbridge / lock the
  door)", "let the military intercept them away from civilians" —
  none of those actions exist. Fix the briefings when the military
  lands (or now, to stop promising what the harness cannot do).

### Military / squads — no creation API
- Two lists: `df.global.world.squads.all` (master) and
  `df.global.ui.squads.list` (UI). `df.squad` fields are known
  (id, name, alias, positions, orders, schedule, cur_alert_idx,
  rooms, rack_combat/rack_training, uniform_priority, activity,
  ammunition, train_weapon_free/inuse, ammo_items/units,
  carry_food/water, entity_id, leader_position/assignment).
  Unit side: `df.unit.military.squad_id`/`squad_position`.
- Grep of all DFHack scripts/lua/docs: **no `df.squad:new()`, no
  create-squad function, no squad tool, no `next_squad_id` counter**
  (only `next_uniform_id` exists, on the entity). No squads/military
  module in the Lua API at all. Orders exist as structs
  (`SquadOrderMovest`, `SquadOrderDefendBurrowsst`,
  `SquadOrderPatrolRoutest`, `SquadOrderTrainst`,
  `SquadOrderKillHfst`, `SquadOrderKillListst`, etc.) and can in
  principle be constructed — but **no precedent exists for inserting
  an order into `squad.orders` / `position.orders` and having the
  game execute it**. Member assignment would presumably be
  `df.squad_position:new()`, `occupant = unit.hist_figure_id`,
  insert into `squad.positions`, set
  `unit.military.squad_id`/`squad_position` — inferred, not found;
  no precedent. All unproven; needs live testing from scratch.
- Equipping/uniforms: `SquadPosition.uniform` (7 categories: Body,
  Head, Pants, Gloves, Shoes, Shield, Weapon), `SquadUniformSpec`
  (item, item_filter, color, assigned, indiv_choice),
  `SquadAmmoSpec`. No script writes a uniform spec or assigns an
  item to a squad member (only `clone-uniform.lua` clones
  entity-level uniform templates).
- Barracks: **there is no barracks zone type** (`CivzoneType` has no
  barracks). Barracks assignment is per-furniture, via the room
  system: beds, armor stands and weapon racks each have `squads`
  (vector of `BuildingSquadUse` {squad_id, mode}) +
  `specific_squad`/`specific_position` + `users`; the squad side
  mirrors it (`squad.rooms` = {building_id, mode}). `SquadUseFlags`
  bits: sleep 0, train 1, indiv_eq 2, squad_eq 3. No write precedent.

### Burrows — direct struct construction, VERIFIED live (2026-12-04)
- `df.burrow` (sizeof 128): id, name, tile (uint8 — the burrow's
  symbol: 43 is '+', the UI default), fg_color, bg_color,
  block_x/block_y/block_z (parallel vectors — NOT map-block
  coords: for local blocks (5,5),(6,5),(5,6),(6,6) at z 175 they
  read (2489/2490, 2330/2331, 146), an offset frame the game
  owns; do not construct or interpret them),
  units (vector of unit ids), limit_workshops (an INTEGER —
  assigning a bool raises "integer expected").
  **There is NO active/suspended flag** on the struct or in
  `Ui_TBurrows`: in 0.47.05 a burrow restricts its assigned
  citizens from the moment they are assigned. The wiki's
  "define suspended, activate on threat" pattern does not apply;
  the 0.47.05 equivalents are assignment itself (an unassigned
  burrow restricts nobody) and the civilian alert (below).
- Container: `df.global.ui.burrows` (`Ui_TBurrows`): list
  (vector of `Burrow*`), next_id, sel_index/sel_id, list_units,
  sel_units, unit_cursor_pos, rect_start, brush/symbol pickers.
  (`df.global.world.burrows` does NOT exist — the earlier draft
  of this doc and of burrows.py named it; do not use it.)
- **Critical:** tile membership is NOT stored in `df.burrow`. It
  lives per map block: `MapBlock.block_burrows` is a linked list of
  `BlockBurrow` (id, tile_bitmask 16×16, link) whose HEAD node is
  a sentinel (no item); real entries follow via `.next`. The
  burrow's own block_x/y/z vectors list the blocks it touches.
  `dfhack.burrows.setAssignedTile` maintains both sides. The raw
  `tile_bitmask` is not `[0]`-indexable from Lua ("Cannot read
  field tile_bitmask.0") — read tile membership through
  `isAssignedTile` / `isAssignedBlockTile` instead.
- What `dfhack.burrows` offers (blocker confirmed): `findByName`,
  `clearUnits`, `isAssignedUnit`, `setAssignedUnit`,
  `clearTiles`, `listBlocks`, `isAssignedTile`, `setAssignedTile`,
  `isAssignedBlockTile`, `setAssignedBlockTile`; plugin:
  `renameBurrow`, `copyUnits`, `copyTiles`, `setTilesByKeyword`
  (keywords: ABOVE_GROUND SUBTERRANEAN INSIDE OUTSIDE LIGHT DARK
  HIDDEN REVEALED). **No create command, no create function
  anywhere** — creation is raw struct construction (below), and
  there is no delete either: a created burrow stays, empty or not.
- Direct-construction route (VERIFIED live 2026-12-04, scratch
  fort, region2 clean base, 7 citizens — `actions.create_burrow`
  / `act_burrow.lua`):
  1. `local b = df.burrow:new()`
  2. `b.id = df.global.ui.burrows.next_id;` increment next_id
  3. `b.name = 'Shelter'`; UI-copied defaults read off a
     UI-created burrow: fg_color=11, bg_color=3, tile=43 ('+'),
     limit_workshops=0
  4. `df.global.ui.burrows.list:insert('#', b)`
  5. Tiles: `dfhack.burrows.setAssignedTile(b, {x,y,z}, true)` per
     tile — verified: 121 tiles over an 11×11 rect, `isAssignedTile`
     spot checks correct (inside true, outside false, other z
     false), `listBlocks` = 4, tiles highlight in the `w` screen
     in the burrow colour. Do NOT hand-build `BlockBurrow` entries.
  6. Units: `dfhack.burrows.setAssignedUnit(b, unit, true)` per
     citizen — verified: all 7 citizens, `isAssignedUnit` true,
     `unit.burrows` populated, the `w` list shows the unit count
     beside the name.
  7. Verified live: burrow appears in the `w` burrow UI list,
     tiles highlight, `unit.burrows` is populated, and it survives
     save/load (quicksave + relaunch: name, colours, symbol, 7
     units, 4 blocks, tile spot all intact).
- Civilian alerts (VERIFIED live 2026-12-04, same fort —
  `actions.set_civilian_alert` / `act_alert.lua`):
  `df.global.ui.alerts` (`Ui_TAlerts`): list of entries {id, name,
  burrows (vector of burrow ids)}, next_id, `civ_alert_idx` (the
  INDEX of the active alert into the list — 0 = "Inactive", NOT
  -1). A fresh fort already has two entries: id 0 "Inactive" and
  id 1 "Active/Training". The entry type is an anonymous compound
  (`Ui_TAlerts_TList`) with no discoverable Lua constructor name,
  but `df.new()` on an EXISTING entry copies it — a fresh entry is
  a copy with id/name/burrows overwritten (the copy inherits the
  template's burrows vector, so clear it first). Raising an alert
  on a burrow restricts ALL civilians to it, regardless of their
  individual assignments — proven behaviourally: with the alert
  raised, an outside dig went unworked for 1009 ticks while an
  inside dig completed and all 7 citizens sat idle inside the
  rect; with the alert lowered, the same outside tile was dug
  within 999 ticks and the citizens dispersed (gamelog: "cancels
  Fish: Forbidden area", "cancels Dig: Inappropriate dig square").
  The alert survives save/load with its burrows and with
  `civ_alert_idx` intact.

## 8. Justice — observe + surface, never judge

### What the harness reads — VERIFIED (live, scratch fort, 2026-12-04)
- `lua/probe_justice.lua` (`justice` observe section, FAST):
  `df.global.ui.justice_active` reads `false` on a fort with no
  sheriff; `world.crimes` is a `crime_handlerst` whose list is
  `.all` (length 0 on the clean base — `.order_load` does NOT
  exist in r8, whatever df-structures master says);
  `world.incidents.all` reads (length 0 at load, 1 after a death);
  `ui.punishments` reads (length 0). `world.mandates` is a PLAIN
  vector in r8 — `.all` throws — so the existing `mandates.lua`
  direct iteration is correct and must NOT be "fixed" to `.all`.
- Officers: LAW_ENFORCEMENT = 1, EXECUTIONS = 13 (live numerics);
  SHERIFF position id 6, CAPTAIN_OF_THE_GUARD id 7, HAMMERER id
  20; `assignments_by_type` for both responsibilities is empty
  (VACANT). `ui.squads.list` is empty — no fortress guard squad
  exists yet.
- The incident read-back works on a real Death incident: victim
  unit 5529 (CRUNDLE, dead, `death_cause` 9, `event_time`
  153038), `type` 0 (Death), `crime_id` -1, `criminal` -1. A Crime
  incident (type 1) with a linked `crime_id` is the shape a
  witnessed crime will take — not yet observed.
- The live `df.crime_type` enum has exactly 4 values (NONE=-1,
  Bribery=0, BringIntoNetwork=1, Corruption=2, Embezzlement=3).
  The wiki's 19-value list is NOT what r8 exposes. Any mode-name
  table is built live, from a real crime — never copied from
  df-structures master.
- Announcements: CRIME_WITNESS_HANDOFF=330,
  CRIME_WITNESS_STOLEN=331, CRIME_WITNESS_ITEM_MOVED=332,
  CRIME_WITNESS_ITEM_MISSING=333; CITIZEN_TANTRUM=181,
  POSSESSED_TANTRUM=283; NEW_MANDATE=273, MANDATE_ENDS=261,
  NEW_WORK_MANDATE=279. There is NO generic CRIME announcement
  type — the `crimes.all` / `incidents.all` diff is the reliable
  signal, and the witness types are the early warning for theft
  only.
- Jobs: BeatCriminal=27, GuardTaxCollector=30, MakeCage=120,
  MakeChain=121, ChainAnimal=156, InterrogateSubject=242. There
  is NO Jail / Punish / EscortPrisoner / ServeSentence job type
  in 0..300 — imprisonment is not a job the harness can queue.
- Buildings: Chain=27, Cage=28, Civzone=30. `zone_flags` on a
  freshly constructed Civzone has exactly the 11 known kind bits
  + active — no dungeon bit. `df.civzone_type` by number resolves
  Home=0 through ForgingWorkshop=68 and nothing beyond; `Dungeon`
  does not resolve by name. The type field takes an integer, so
  the raw-96 route is writable — whether the game honours it is
  UNVERIFIED.
- `df.new` cannot construct `crime`, `punishment`,
  `punishmentst`, `mandate`, `incident`, `witness_reportst`
  ("invalid option") — crimes and mandates only ever arrive from
  the game, and the module's tests use hand-built dicts in the
  observed shapes.
- DFHack vectors throw on out-of-bounds `[0]` instead of
  returning nil — guard with the length first. `#vec` does NOT
  work on these userdata vectors — count with `ipairs`.

### What the harness does with it — VERIFIED (offline) + live probe
- `src/dfagent_harness/justice.py` (pure logic, zero harness
  imports): `parse_justice_probe`, `detect_new_crimes`,
  `summarize_case`, `punishment_readiness`, `jail_inventory`,
  `mandate_watch`, `justice_event`, `justice_snapshot_lines`
  (capped 3, exceptions only), plus the older caller-supplied
  case-record path (`classify_case`, `detect_crimes`,
  `punishment_options`, `plan_punishment`, `assess_jail`,
  `plan_jail`, `staffing`, `justice_summary`). Unknown is `None`,
  never a guessed name or mode.
- Events (`crime` / `punishment` / `mandate_expiring`, warning,
  edge-triggered) and attention items (`crime` P1,
  `punishment_downgrade` P1, `mandate_expiring` P2, `no_sheriff`
  P3, `jail_short` P2) with their briefings; the planner's rules
  1–6 surface the gap as log decisions and emit NO build step
  until the probes land. A case with `needs_trial` is a decision
  owed to the PLAYER, never the model.
- Punishment downgrades: no jail -> beating; hammering with no
  free chain -> beating (hammering needs a CHAIN, a cage cannot
  be used, Bug:5172). Beatings can kill (head strikes, Bug:2907)
  — a metal helm on the criminal helps. Restraint occupancy is
  derived from active punishments' `chain` fields (a chain
  assigned to a sentence is not free); the harness cannot read
  who is chained any other way.
- The requested restraint count (~population/10) is the wiki's
  rule, labelled as such — the game's exact number is UI state
  the harness does not read.

### What is still UNVERIFIED (open probes)
- **CRIME_READBACK_SPEC** (PROVEN 2026-12-04, scratch fort,
  resume half): three live crimes, all by Avuz Vucaroshur (unit
  2650, animal trainer, stress forced to 500000) in one tantrum:
  punches on Zasit Bistöklòr (unit 1714) + two grabs of a stray
  cat (unit 5416). All mode 5. The r8 `df.crime_type` enum has
  NO 5 (only NONE -1, Bribery 0, BringIntoNetwork 1,
  Corruption 2, Embezzlement 3) — never name mode 5 from the
  df-structures master list. The justice screen labels mode-5
  cases **"Disorderly Conduct"** (open-cases tab, all three
  cases) — that screen label is the `CRIME_MODE_NAMES[5]`
  entry, marked as a screen label, not an enum value. The
  crime struct has NO `accused` field (criminal == accused)
  and NO victim unit id — only `victim_hf` (7171 for case 0);
  the victim unit id lives on the linked Crime incident
  (`victim` 1714 / 5416), and `summarize_case` resolves it
  from there (then from `victim_hf` against citizens'
  histfig ids). Witness `type` is unreadable (no such field
  in r8's `witness_reportst`); the witness raw dump's
  `accused_identity_id` values are garbage. `punishment` is
  `{hammerstrikes 0, prison_time 1}` plus a `give_beating: 1`
  field the probe does not surface. Flags: `discovered` true,
  `needs_trial` true, `sentenced` false at creation — and
  `needs_trial` STAYS true after sentencing; openness is
  decided by `sentenced`, never by `needs_trial`. The
  `sentenced` flag flips only once the game RUNS after the
  conviction (it was still false while paused on the justice
  screen showing "Convicted"). The incident's `victim_hf` /
  `criminal_hf` are `incident_hfid` compounds, not ints —
  the probe reads `.hfid` (7171 / 6274) and the validator
  degrades any other shape to None instead of killing the
  section (the first live crimes' stringified
  `'<incident_hfid: 0x...>'` values used to drop every crime
  event, attention item, and snapshot line). Thîkut Koganesis
  is an incident witness but NOT a reporter — he cancelled
  "Report Crime: Too depressed" en route — and the screen
  lists only the 3 reporters. Forcing notes: stress-setting
  alone produced 0 crimes in two attempts (~17 min); the
  crimes came from a migrant-wave tantrum (Avuz, stress
  500000, staged at a workshop with witnesses adjacent).
  Undiscovered crimes exist (live 2026-12-12, scratch,
  vg234-r216): Olon Medtobalod's tantrum crime (mode 5,
  victim cat unit 5416) sat in `crimes.all` with
  `discovered` False, 0 witnesses, `discovered_time` -1 for
  ~18k ticks — recorded, never reported, no justice-screen
  case to convict. The harness surfaces it as "not yet
  discovered/reported" (event record and summary carry
  `discovered`/`sentenced`); it must never claim a player
  conviction is awaited or a sentence imposed for such a
  case. The `punishment` struct carries the prospective
  sentence from creation, so "sentenced to" is only true
  once `flags.sentenced` flips.
- **PUNISHMENT_FLOW** (PROVEN 2026-12-04, scratch fort,
  resume half): conviction is a UI probe action, never a
  harness feature. Path on 0.47.05: `z` status screen, `6`
  moves the tab highlight right (highlight starts on
  Animals; the screen remembers the last tab), `Enter`
  opens the tab — 4x `6` + `Enter` from Animals opens
  Justice (`j` is the JOB LIST in 0.47.05, not justice;
  `Tab` does nothing on this screen; mouse clicks on the
  tabs do nothing; the DFHack `status_overlay` forwards
  keys to the vanilla screen). On a case: `Enter` opens the
  suspect list (Avuz first, "3 witnesses"), `Enter` on the
  suspect opens a DFHack "Confirm conviction" dialog
  ("irreversible"), `Enter` confirms. The screen then shows
  the case green + "Convicted: Avuz Vucaroshur". On the
  next run the `sentenced` flag flips true and a
  `ui.punishments` record appears: `{criminal 2650,
  officer 5411 (Zulban, the sheriff), hammer_strikes 0,
  beating 0, prison_counter 0, chain -1, unk_10 10080}`.
  The sentence was NOT served as prison: with Chain #10
  the fort's only restraint and no dungeon, the game
  downgraded to a beating — gamelog: "Zulban Rithgemesh:
  I beat somebody as a punishment", "Avuz Vucaroshur: I
  was beaten as a punishment", Avuz took 2 wounds, the
  punishment record cleared, and Avuz (stress 100000)
  went stark raving mad. That is the downgrade path the
  planner already predicts, now live-proven: a prison
  sentence with no valid jail becomes a beating. The
  `punishment` event firing live was NOT observed (the
  record cleared before a detect ran); the record's shape
  is live-proven and the detector branch is unit-tested.
  Cases 1–2 were left open deliberately (a second beating
  on a mad, wounded dwarf, for a detector branch that
  shares the proven crime-event code path).
- **MANDATE_READBACK_SPEC**: the first live `mandate` struct
  dump. Needs a mandate-issuing noble (mayor at 50 population,
  or a baron) — a long chain on a scratch fort.
- **DUNGEON_PROBE** (part-proven 2026-12-04): the raw-96
  `type` write works — `built.type = 96` succeeds and reads
  back 96 on a constructed Civzone, `df.civzone_type[96]` is
  nil (no name), no `zone_flags` bit flips, and the zone
  survives quicksave + full DF restart + load-save with
  `type: 96` intact (zone #9, (90–92, 90–92, 175), then
  deconstructed and re-quicksaved). What is STILL open is
  whether the game honours it as a dungeon — verified by the
  Fortress guard tab's restraint count or by a guard jailing
  a criminal there, which needs a real crime. Until that
  lands, `create_zone` gains no `dungeon` kind and the
  planner cannot designate a dungeon. (The name route is
  dead: `df.civzone_type.Dungeon` does not resolve in r8, so
  assigning it fails "integer expected".) NEGATIVE result
  live 2026-12-04: a Chain OUTSIDE a dungeon does NOT count
  as jail — Avuz's 1-month prison sentence downgraded to a
  beating with Chain #10 built and standing (the screen
  counts it as inventory, "Cages&Chains: 0 of 1", but the
  sentence still downgraded). The positive case — a dungeon
  that DOES count — is still open.
- **RESTRAINT_PROBE** (Chain proven 2026-12-04, Cage open):
  `build_furniture` with kind `Chain` works through the
  furniture route — Chain #10 built at (95, 104, 175) from a
  stock chain item (4 in stock on the clean base), the
  Construct job cleared, and the buildings section reads it
  back (`type` Chain, `type_id` 27, `contained_items` 1,
  `jobs` 0); `jail_inventory` counts it (restraints 1,
  requested 1, missing 0). `Chain`/`Cage` are now in
  `FURNITURE_ITEMS` and the catalog names Chain. Cage is
  still live-UNPROVEN: the clean base has 0 cage items and
  no forge / metal bars to MakeCage with, so no Cage build
  has been run. Note for the planner: the Chain *route* is
  proven, but the planner still emits log-only decisions —
  the game counts only restraints inside a dungeon, and the
  dungeon is not yet proven to count. The downgrade is now
  live-proven, not hypothetical: Chain #10 standing outside
  a dungeon did NOT prevent Avuz's prison sentence becoming
  a beating (see PUNISHMENT_FLOW).
- **SHERIFF_APPOINT_PROBE** (PROVEN 2026-12-04, scratch fort,
  resume half): the fort's site-government entity is id 601
  "Engigast" (type 1) — proven by the expedition leader's
  position link pointing at entity 601, assignment 8 (entity
  68 is a second site-government entity with the same 13
  position codes; it is NOT the fort's — do not write to it).
  SHERIFF is position id 6; its assignment row EXISTS vacant
  (id 10, histfig -1/-1) — there is no need to insert a new
  row, and `next_assignment_id` (12) is NOT consumed by the
  appointment. Assignment struct fields in r8: flags,
  histfig, histfig2, id, position_id, squad_id, unk_1..unk_6
  — there is NO `position_vector_idx` field on the
  assignment. Live assignments carry histfig == histfig2 ==
  the holder (the expedition-leader row, id 8, carries 10614
  / 10614); -1/-1 is what VACANT rows carry. The programmatic
  appointment is two writes, no construction: (a) fill the
  existing vacant row (`histfig = histfig2 = <holder hf id>`,
  mirroring the leader row); (b) insert the row POINTER into
  `ent.assignments_by_type[1]` (LAW_ENFORCEMENT — the only
  responsibility the SHERIFF raw carries; the index lists
  FILLED rows only, and its entries are the same objects as
  the `positions.assignments` rows, same address). Proven
  live: Zulban Rithgemesh (unit 5411, hf 10615) appointed
  sheriff this way — the nobles screen lists him as sheriff
  (screenshot), the `justice` section reports him as the
  LAW_ENFORCEMENT officer, the appointment survives quicksave
  + full DF restart + load-save (row and bucket both intact),
  and `justice_active` reads true afterwards. CAVEATS, all
  live-verified: `df.new` CANNOT construct the assignment
  (`entity_position_assignment` — the `-st` name does not
  exist in r8 Lua) or the link (`histfig_entity_link_positionst`,
  "invalid option" for both), so the histfig's position link
  (`{entity_id, assignment_id, link_strength=100, start_year}`)
  is NOT created by this route, the game does NOT rebuild it
  on ticks or on load, and `dfhack.units.getNoblePositions`
  (which reads the link, not the rows) still returns nil for
  the appointee — it is NOT a valid read-back for a
  programmatic appointment; the nobles screen and
  `assignments_by_type` are. Whether any game system that
  reads the link (rather than the assignments) treats the
  appointee as sheriff is open — only a live crime +
  punishment flow settles the functional side. The harness
  still NEVER appoints a sheriff speculatively: appointing
  one activates punishments, and an unprepared fort (no jail)
  turns every sentence into a beating.
- **GUARD_SQUAD_PROBE**: whether appointing a captain of the
  guard creates the fortress guard squad, and how the squad
  reads back (first squad in `ui.squads.list`).
- **PUNISHMENT_FLOW_PROBE**: a sentenced dwarf actually dragged
  to a chain / beaten / hammered, with the `ui.punishments`
  entry clearing and the downgrade rules observed.
- **INTERROGATION_PROBE**: a case with `needs_trial`,
  interrogation via the justice screen, and the report /
  Intelligence tab result — read-back only; the harness never
  initiates it.
- **R2-16 remainder update (2026-12-12, proof/r2-16-rest)**:
  MANDATE_READBACK + expiry PROVEN — mayor appointed
  programmatically (row fill + buckets) issued NO mandate in
  ~35k ticks and `mandate_timeout` never decremented until the
  histfig position link was inserted; the link IS constructible
  via `df.new(df.histfig_entity_link_positionst)` (type object,
  not the string name that fails "invalid option"), after which
  `getNoblePositions` reads the appointee and mandates issue.
  Live mandate: no `id`/`flags`, mode 0 = Export / 1 = Make
  (announcement-proven, no `df.mandate_mode` enum),
  `timeout_counter` once per 10 frames, punishment compound
  `{hammerstrikes, prison_time, give_beating}`. Export expiry
  ends clean (MANDATE_ENDS, no crime); Make expiry unfulfilled
  creates a mode-0 crime (Violation of Production Order — NOT
  the `df.crime_type` enum's "Bribery"; enum names 0–3 removed
  from `CRIME_MODE_NAMES`) discovered+sentenced at creation,
  but ONLY with `justice_active` true — appointments+links
  alone did not flip it in ~35k ticks (flip mechanism still
  open; the proof set it as recorded manufacture).
  PUNISHMENT event firing PROVEN live (crime+punishment events
  on the violation transition, entry clearing after the
  beating); two defects fixed on the way: live `p.beating` is
  an int counter (0 sentencing, 10 beating phase) that the
  strict bool validator rejected, dropping the section, and
  `prison_counter` in the dedup key re-fired the event
  mid-sentence (3360 → 0). Mandate dedup keys likewise had to
  exclude the ticking `timeout_counter` (no mandate `id`
  exists). Cage PROVEN: new `make_cage` job spec (MakeCage
  120, carpenter, 1 wood) → Cage #8 built via
  `build_furniture`. GUARD_SQUAD: captain appointment alone
  creates NO squad (`squad_count` 0); a constructed squad
  (captain leader, assignment `squad_id`, world+ui lists,
  histfig squad link, unit military fields) reads back
  `{squad_count: 1, first_id: 0, first_name: "Fortress Guard"}`
  after fixing `first_name` (was a `language_name` pointer
  string). DUNGEON positive STILL OPEN, raw-96 negative
  strengthened: two prison sentences (4mo+4 hammer, 2mo+5
  hammer, the second with the guard squad present) downgraded
  to beatings with Chain+Cage inside a raw-96 civzone,
  `chain: -1` never assigned — raw 96 is not honoured as a
  dungeon by the sentencing path, or jailing needs a further
  piece not yet identified. INTERROGATION still open:
  InterrogateSubject = 242 exists, no harness route,
  initiation is justice-screen UI with a captain + open case.
- **RR4-2 metal-cage production (2026-12-14,
  proof/rr4-2-metal-cage)**: a jail cage must be metal but
  make_cage only made the wooden one. `make_metal_cage`
  (MakeCage 120, BLACKSMITH/FORGE_FURNITURE, manager-order
  only) + bare-MakeCage refusal + planner rule 5 forging a
  named-metal cage when the jail is short and forge/bars
  (≥3 of one metal)/fuel/manager are ready (held piece named
  otherwise). Live scratch: planner emitted MakeCage IRON on
  the live collect, order validated after office ensure,
  iron cage forged (3 bars + 1 fuel), built, designate_jail
  True/True/True, mandate criminal jailed chain=<cage>
  serving. R2-16 remainder: justice_active flip,
  interrogation, guild/export modes, literal Zokunthob crime.
- **R2-16 remainder4 (2026-12-14, proof/r2-16-remainder4)**:
  justice_active flip SOLVED — opening the z status screen
  with a sheriff seated flips it in the same paused tick; no
  officer, no flip; nobles-screen appointment alone, no flip
  (reproduced twice, incl. after a VM restart). Built
  `activate_justice` (planner rule 7 emits it when an officer
  is seated and justice inactive) + `interrogate` (justice
  screen closed-loop: page value 7 tab, 'i' choice list,
  captain posts InterrogateSubject, meets subject, job
  clears; non-conspiracy crime yields no counterintelligence
  info). Guild mode SOLVED: mandate mode 2 = Guild, expiry
  creates mode-2 crime screen-labelled "Violation of Job
  Order" (mode field forced as recorded manufacture; natural
  guild-mandate generation unobserved). Export-violation
  crime mode still UNMAPPED (no live export crime produced;
  stays raw, not inferred). Sheriff-only interrogation
  UNVERIFIED (captain route proven; sheriff was dead in the
  first attempt, tantrum staging did not re-fire in 50k
  ticks for the retry). R2-16 remainder: export-violation
  mode, natural guild mandate, sheriff-only interrogation,
  literal Zokunthob crime.

## 9. Industries — production chains (R2-20)

The metal / fuel / glass / ceramics / soap / wood / bone /
leather / gems / milling chains, as pure logic in
`src/dfagent_harness/industries.py` (zero harness imports),
surfaced by `GET /v1/industries`, the `industry_shortage`
event, five attention items, and planner §4d rules 1–9.

### VERIFIED (live on the region2 scratch fort, 2026-12-04)

- **FIRESAFE_RULE** — every furnace-type workshop must be built
  from fire-safe materials. A wood furnace from pecan wood
  cancels in ~2s ("Needs pecan wood item"); the same furnace
  from a limestone boulder builds (stage 3, 56.5s). The design
  doc's "WOOD (log)" build material for the wood furnace was
  wrong, and its R2-17 comment blaming glass-furnace cancels on
  "no reachable log left" was wrong. Furnace/forge catalog rows
  are stone-only (`BOULDER`); ordinary wood never builds a
  furnace. Limestone (a flux stone) IS accepted — the infobox
  "(non-economic)" qualifier is not enforced by the construction
  lookup; fire-safety is the gate.
- **Wood furnace builds through `build_workshop`** — furnace #13
  at (93,100,175), stage 3, 56.5s, from a limestone boulder.
- **Smelter builds** — smelter #14 at (93,102,174), stage 3, in
  an underground z=174 room. **Jeweler's workshop builds** —
  #15 at (96,102,174), stage 3.
- **FORGE_ANVIL_STEP — forge builds and the anvil is consumed**
  (forge-anvil track, live 2026-12-04, fresh region2 scratch
  fort): forge #8 at (93,106,174), stage 3, from a limestone
  boulder; the iron anvil (id 631) was consumed into the building
  (`in_building`, moved from (97,95,175) to the forge centre).
  The r2-20 stall was a missing construction labor, not
  drink/food: the ConstructBuilding job sat unclaimed 15+ min
  with MASON only and was claimed 20 s after FORGE_WEAPON was
  enabled. The forge needs a forge labor (FORGE_WEAPON /
  FORGE_ARMOR / FORGE_FURNITURE / METAL_CRAFT, per the wiki
  Metalsmith's forge infobox) — the VG-55 "no labor gate"
  conclusion checked only the material labors. Note
  `anvil_units` counts anvils in play INCLUDING one inside a
  building, so it does not by itself prove consumption; read the
  anvil item's `in_building` flag / position. make_weapon is
  VERIFIED on the same fort — see "Make weapon, proven" below:
  a named MakeWeapon order forged 1 gold bar + 1 charcoal into
  1 gold short sword in ~25 s.
- **make_charcoal + make_ash complete** — jobs 145/146 on furnace
  #13, ~37s, wood 122 → 120, bars 0 → 2. Fuel tokens read live:
  charcoal `COAL:CHARCOAL`, ash `ASH`. The `fuel_units` /
  `fuel_by_kind` / `ash_units` / `anvil_units` headlines read
  them back (fuel 1, ash 1, anvil 1 after the run).
- **Mining drop rates differ by what is mined** (DF wiki Mining
  page; verified live on the region2 scratch fort, 2026-12-04):
  plain stone 25% (26 boulders from 102 tiles mined), vein ore
  ~33% (15 galena boulders from 49 vein tiles), small clusters
  100% (18 mineral tiles → 18 rough gems / ore boulders). The
  earlier 28-tile limestone observation (2 boulders) is
  superseded by the controlled counts. Dig ~4x the boulders
  needed when planning stone (exact for stone at 25%, a safe
  margin for vein ore at 33%).
- **Furnace subtype read-back** — buildings.lua reads the
  Furnace subtype via `df.furnace_type` (WoodFurnace / Smelter
  / GlassFurnace / Kiln / Magma* / Custom).
- **Smelt completes via a MATERIAL-SPECIFIC manager order**
  (smelt-ore track, 2026-12-04, region2 scratch fort) — see
  "Smelt, proven" below for the dump and the three traps.
  One boulder + one fuel yields FOUR bars of the ore's metal
  (gold proven: 1 native-gold boulder + 1 charcoal → 4 gold
  bars). The smelt_ore JOB_SPEC ships on this proof, with the
  manager-order route only — the direct queue_job path stays
  disproved.
- **Make weapon completes via a NAMED manager order**
  (full-industry-chain track, 2026-12-04, region2 scratch
  fort) — see "Make weapon, proven" below for the dump and the
  bare-order abort correlation. One bar + one fuel yields ONE
  weapon (gold proven: 1 gold bar + 1 charcoal → 1 gold short
  sword). The make_weapon JOB_SPEC ships on this proof, with
  the manager-order route only — the direct queue_job path
  stays unproven (never attempted).

### Smelt, proven (2026-12-04, smelt-ore track)

The working SmeltOre job is manager-created, never direct.
The route, in order:

1. **A manager must be appointed** — an order with no manager
   sits unvalidated. (The harness appoints one with
   `ui:appoint_noble`.)
2. **The manager must have an office.** With 20+ dwarves the
   manager must go to his office to "validate" each work order
   before it is acted on (DF wiki, Manager page); without an
   office the orders sit unvalidated indefinitely — live: a
   SmeltOre and a MakeCharcoal order sat 150 s+ and 13+ game
   days with a manager appointed but no office, and dispatched
   within ~30 s of the office being assigned. A meager office
   suffices (one chair). The harness ensures it at runtime
   (`ensure_manager_office`: assign an unassigned chair, else
   make a chair at the Carpenter's, place it beside the
   workshop, and assign it — the office read-back is
   `dfhack.buildings.getRoomDescription` returning "Meager
   Office"). The planner does NOT check the office — the
   snapshot carries no office field — the task ensures it.
3. **The order must name the ore.** A BARE SmeltOre order
   (mat_type / mat_index -1) dispatches as "Smelt unknown
   material Ore", completes vacuously, and consumes 1 fuel +
   1 arbitrary boulder while producing NO bar (live: a
   hornblende boulder + charcoal gone, no bar). The order is
   created with mat_type 0 and mat_index the ore's 0-based
   `raws.inorganics` index — resolved live from the ore token
   by `ore_index.lua`, never guessed or cached across forts.
   The index is world-specific, and DFHack vectors are
   0-based: an `ipairs` scan reads one too low (188 is
   GARNIERITE; the gold boulder's own mat_index is 189). The
   wrong index is caught live — the job announces the wrong
   ore ("Smelt garnierite Ore") and the worker cancels it
   ("Needs garnierite") — and the order is removed, not
   retried.
4. **One boulder + one fuel per smelt, four bars out.** The
   job below consumed 1 native-gold boulder + 1 charcoal and
   produced 4 gold bars (gamelog: "Smelt native gold Ore (1)
   has been completed"; gold boulders 7 → 6, charcoal 3 → 2,
   `BAR|INORGANIC:GOLD` ×4). Galena → 4 lead + 0–4 silver,
   tetrahedrite → 4 copper + 0–4 silver (variable secondary,
   never counted by the postcondition). The old "one boulder,
   one bar" line was wrong; the need math is
   `ceil(bars_wanted / 4)`.

Ground-truth dump — SmeltOre job #1271 (scratch fort, smelter
#14 at (93,102,174), worker äs Oslanlumash #5407):

- Job: id 1271, type `SmeltOre`, job_type 90, pos
  [93,102,174], `reaction_name: ""`, `flags.by_manager:
  true`, `flags.fetching: true`, `fields.order_id: 3`,
  `fields.mat_type: 0`, `fields.mat_index: 189`.
- `general_refs`: `BUILDING_HOLDER` + `UNIT_WORKER` unit_id
  5407. `specific_refs`: [].
- `job_items[0]` (ore): `item_type: 4` (BOULDER), `mat_type:
  0`, `mat_index: 189` (NATIVE_GOLD), `quantity: 1`,
  `metal_ore: -1`, `reaction_id: -1`, `reagent_index: -1`,
  `vector_id: 19`, `flags4: 0`.
- `job_items[1]` (fuel): `item_type: 0` (BAR), `mat_type: 7`
  (COAL), `mat_index: -1`, `quantity: 1`, `metal_ore: -1`,
  `reaction_id: -1`, `reagent_index: -1`, `vector_id: 91`.

Discriminators vs the four failed direct shapes: the
manager-created job carries `mat_index: 189` at job level AND
in job_item[0], `by_manager: true`, and `order_id`.
`reaction_id` / `reagent_index` are -1 on the WORKING job too
— not the discriminator. `metal_ore` is -1 on both items —
the metal_ore=1 hypothesis is definitively dead. The product
bar reads in `by_material` as `BAR|INORGANIC:GOLD` (not
`BAR|METAL:GOLD`).

Ore → metal (DF wiki, Ore page): NATIVE_ALUMINUM → ALUMINUM,
BISMUTHINITE → BISMUTH, CASSITERITE → TIN, NATIVE_COPPER →
COPPER, GALENA → LEAD (+SILVER), GARNIERITE → NICKEL,
NATIVE_GOLD → GOLD, HEMATITE → IRON, HORN_SILVER → SILVER,
LIMONITE → IRON, MAGNETITE → IRON, MALACHITE → COPPER,
NATIVE_PLATINUM → PLATINUM, NATIVE_SILVER → SILVER,
SPHALERITE → ZINC, TETRAHEDRITE → COPPER (+SILVER).
PYROLUSITE / RUTILE / CHROMITE / COBALTITE / ILMENITE are in
`ORE_TOKENS` but have no smeltable product — no smelt rule
fires for them.

A second finding from the same session, in `stocks.lua`:
`by_material` NEVER carried a BOULDER row before this fix —
the `add_mat` gate covered only the 12 food/drink/bar/wood/
cloth types — so `industries.ore_on_hand`, `flux_have`,
`ore_have_need`, and the alloy ore reagents ALWAYS read
unknown even with 7 native-gold boulders lying in the open
(IN_PLAY, token INORGANIC:NATIVE_GOLD, verified live), and
the "ore before smelter" planner rule could never fire. The
gate now includes BOULDER + ROUGH.

Two more read-path traps, found when the shipped code first
ran live (2026-12-04, same fort — both fixed, both re-proved
by the harness task run: `ensure_manager_office` assigned
chair #17 to manager #5409 live, then `task:smelt_ore`
completed order #4, gold bars 4 → 8):

- **Nobles are dicts, not lists.** `probe_nobles.lua`
  returns each responsibility as a dict keyed by assignment
  id (`{"1": {...}}`, as `ui.appoint_noble` already knew);
  `ensure_manager_office` iterated it as a list, read its
  keys, and failed "no manager appointed" with Olon
  appointed. `actions.nobles()` now normalizes each
  responsibility to a list sorted by assignment id — which
  also fixes the daemon's `_broker_name` and
  `_leader_available`, which iterated the raw dict the same
  way. The offline fakes now use the dict shape.
- **by_material rows carry the material prefix.**
  `INORGANIC:NATIVE_GOLD`, not `NATIVE_GOLD` — so
  `ore_on_hand` (bare-token comparison) and every
  `_by_material_units` caller (`flux_have`,
  `ore_have_need`, the alloy ore reagents) read None with
  ore on the fort; the first harness smelt run failed
  "NATIVE_GOLD ore unreadable (no BOULDER row)" with 6 gold
  boulders in stock. Both now strip / suffix-match the
  prefix (exact match wins first). The offline fakes now use
  the prefixed shape. Still blind, flagged not fixed:
  `alloy_have_need`'s bar reagents ask for `BAR|METAL:<name>`
  and no such prefix exists live (bars read
  `INORGANIC:<metal>`).

### Make weapon, proven (2026-12-04, full-industry-chain track)

The working MakeWeapon job is manager-created, never direct.
The route, in order:

1. **A forge must stand with its anvil consumed** — forge #12
   at (92,105,174), stage 3, from a limestone boulder; the
   iron anvil (id 631) was consumed into the building
   (`in_building`, moved to the forge centre (93,106,174)).
   The forge needs a forge labor before its ConstructBuilding
   job is claimed (FORGE_WEAPON enabled on a dwarf 20 s before
   the claim, live on both runs).
2. **A manager must be appointed, WITH an office** — same
   rule as smelt: an order with no manager, or a manager with
   no office on a 20+ dwarf fort, sits unvalidated. The task
   ensures the office (`ensure_manager_office`).
3. **The order must name its weapon AND its metal.** A BARE
   MakeWeapon order (item_subtype -1) names no weapon and is
   refused by `manager_order_create` (it is unactionable as
   written). The order is created with mat_type 0 and mat_index
   the bar metal's 0-based `raws.inorganics` index — resolved
   live from the metal token by `ore_index.lua` (any inorganic
   id: GOLD → 1, the gold bar's own mat_index) — plus item_type
   `WEAPON` and item_subtype the weapon's 0-based
   `raws.itemdefs.weapons` index (short sword is 3; resolve
   live, never guess — the same `ipairs` off-by-one applies, a
   naive scan reads 2).
4. **A forge labor must be on some dwarf before the job is
   claimed** — the job is claimed by a FORGE_WEAPON dwarf
   (live: migrant Dîshmab 5550, who held all forge labors).
   The planner's forge rule owns this gate; the task does not
   change the planner.
5. **One bar + one fuel per weapon, one weapon out.** The job
   below consumed 1 gold bar + 1 charcoal and produced 1 gold
   short sword (quality 1, "well-crafted") in ~25 s; gold bars
   4 → 3, charcoal 2 → 1, `WEAPON|INORGANIC:GOLD` ×1 at the
   forge centre (93,106,174).

Ground-truth dump — MakeWeapon job #266 (scratch fort, forge
#12 at (92,105,174), worker Dîshmab #5550):

- Job: id 266, type `MakeWeapon`, job_type 97, pos
  [93,106,174], `by_manager: true`, `flags.fetching: true`,
  `item_type: 24` (WEAPON), `item_subtype: 3` (short sword),
  `mat_type: 0`, `mat_index: 1` (GOLD).
- `job_items[0]` (bar): `item_type: 0` (BAR), `mat_type: 0`,
  `mat_index: 1` (GOLD), `quantity: 150`, `metal_ore: -1`,
  `reaction_id: -1`, `reagent_index: -1`.
- `job_items[1]` (fuel): `item_type: 0` (BAR), `mat_type: 7`
  (COAL), `mat_index: -1`, `quantity: 1`, `metal_ore: -1`,
  `reaction_id: -1`, `reagent_index: -1`.

The shape mirrors the working SmeltOre job exactly: [material
BAR] + [fuel BAR], `metal_ore` -1, `reaction_id` /
`reagent_index` -1, `by_manager: true`. `reaction_id` /
`reagent_index` are -1 on the WORKING job too — not the
discriminator. The product weapon reads in `by_material` as
`WEAPON|INORGANIC:GOLD` (not `WEAPON|GOLD`): the `stocks.lua`
`by_material` gate now includes WEAPON, after the same
missing-row trap as BOULDER (the gate covered only the 12
food/drink/bar/wood/cloth types, so no WEAPON row existed to
prove the forged weapon against).

The bare-order abort correlation (causation NOT proven): two
bare MakeWeapon orders were each followed by a DF abort —
SIGABRT, identical `rb_bug` + `viewscreen_overlay` stack —
~60 s after unpausing with the order pending, and no
MakeWeapon job ever dispatched. An idle control (180 s
unpaused, no order) survived 211 s, and the named order
dispatched at t+20 s and completed without a crash. The bare
order is refused and the named order is the shippable shape;
the abort may still be DFHack-Ruby flakiness.

### BLOCKED live (do not ship the spec)

- **cut_gems** — two shapes (rough -1/-1, rough white jade
  0:81) both consume the rough gem and produce NO cut gem.
  Same material-derived-product failure. The jeweler catalog
  row stays; the cut_gems JOB_SPEC must NOT ship.

### UNVERIFIED (recorded, not claimed)

- **FUEL_TOKENS** — charcoal + ash read live; coke `COAL:COKE`
  is a pattern guess (charcoal/coke are hardcoded in the
  binary, absent from `raw/objects/inorganic*.txt`).
- **ORE_TOKENS, SAND_READ, CLAY_READ, SAND_BAG_COUNT,
  LYE_COUNT, CUSTOM_WORKSHOP_ROUTE, PLAIN_JOB_ITEMS** (beyond
  make_charcoal/make_ash), **GLASS_GRADE_PROBE,
  MILL_PLANT_CHOICE, MELT_DESIGNATION_PROBE, MAGMA_PROBE,
  BONE_FIGURINE_ROUTE, CARPENTER_FOURTEEN, GEM_WINDOW_PROBE**
  — each lands with its live bar or stays marked UNVERIFIED.
  Clay may not exist on the region2 map (prospect shows no
  clay layer: SANDY_LOAM, LIMESTONE, SILT, MARBLE only).
  Soap likely stays unverified without tallow (no
  slaughter/butchering harness route, and no tallow on the
  fort). The soap maker + screw press need the Custom
  workshop route (build + read back the def code), unverified.
- **Tanning (`TAN_A_HIDE` 22) + hide counting** — no hide on
  the fort (CORPSEPIECE 0), so the reaction cannot be proven
  live. Not shipped.
- **Kiln + ashery builds** — the catalog rows ship on the
  fire-safe rule (kiln, a Furnace) and the design track's
  BLOCKS material proof (ashery, "Needs oaken blocks");
  neither build has completed live.

### Planner rules (§4d)

1. Fuel first — never queue a fuel-needing job with 0 fuel;
   make_charcoal is the proven fuel job. 2. Ore before
   smelter — the smelter build fires only when an ore boulder
   is on hand. 3. One chain at a time at bootstrap (wood
   furnace → smelter → forge, one build per tick); the forge
   fires only behind a forge-labor precondition (a forge labor
   held, else FORGE_WEAPON enabled first via labor_toggle;
   held with a reason if no dwarf can take one). 4. Alloy
   choice is owed to the model, never a default. 5. Steel is gated on flux + iron
   bars. 6. Soap is P2, never P1 — lye to soap before potash;
   no potash job fires, and make_lye does NOT fire (no JOB_SPEC
   proven live — the rule stays dormant until one lands). 7.
   Bone/gem mood reserves are never consumed (the planner
   queues no bone or gem job). 8. Never queue a job for a
   workshop that does not read back; never re-queue a
   material-cancelled job.

## Build order

1. **Framework generalization (§0)** — the foundation. Verify with
   the well.
2. **Wells (§1)** — most needed (water access). Then screw pumps
   (§2) and reservoirs (§3).
3. **Traps (§4)** — sites already exist; the creation route is the
   missing piece. Generalize `act_build.lua`'s subtype lookup first.
4. **Floods (§6)** — detection (water diff in the scanned fort
   volume) +
   composed flood-response task + the general hazard pattern.
5. **Fey moods / engraving / artifacts (§5)** — mood detection +
   claimed-materials probe (smooth/engrave actions verified live
   2026-12-04). Live verification of a real mood needs ≥20 dwarves
   (synthetic force via `strangemood` or a bigger fort).
6. **Invasions / burrows / military (§7)** — the hardest (no creation
   APIs anywhere; burrow + alert construction verified live
   2026-12-04, squads/barracks still unproven). Squad
   creation, training, equipping, invasion-response task; burrow
   creation + civilian-alert assignment; fix the briefing drift.
7. **Industries (§9)** — the production chains. Wood furnace +
   make_charcoal / make_ash proven live 2026-12-04 (furnace #13,
   smelter #14, jeweler's #15 built; smelt_ore + cut_gems BLOCKED
   live — do not ship those specs; forge construction proven
   (FORGE_ANVIL_STEP, forge #8 stage 3).

## Standing rules for this library

- Every mechanic is verified live against the real game before it is
  committed and pushed — a mock or unit test alone is not
  verification. If a mechanic cannot be verified live (e.g. DF is
  down), log it as unverified and re-attempt. Nothing unverified
  gets pushed.
- Steps come from the local DF wiki index, verified live, never
  guessed. Where the wiki and DFHack's tables disagree (well rope,
  cage-trap cage), verify live and record which one was right.
- Where a value is unknown from files (burrow colors, `tile` field,
  alert entry constructor), read it off a live game or a
  UI-created instance first — never guess a default into the code.
  (`designation.smooth` was on this list until 2026-12-04, when a
  live probe showed it is a plain int — 0/1/2 — not an enum.)
- If some screen/route genuinely has NO programmatic route after a
  real investigation, report that specific thing with the evidence —
  that is a finding, not a punt.
- The model triggers a mechanic by naming the goal ("I need a well")
  or by the harness suggesting it when the fort needs it; the
  harness does the rest. The model never guesses coordinates or
  steps — the placement system and the composed task supply them.

## Model presentation

This section is required by the 2026-11-27 presentation constraint
(GOAL.md, coordinator log 2026-11-27 ~17:47 PT): every new system
must state how its information reaches the model, what it costs,
and what it deliberately does not push. The snapshot stays an
index: counts, exceptions, and diffs only, about 4,700 tokens
typical, never a replacement for full state. Budgets hold (target
30K, warning 60K, compaction 100K, hard cap 140K on a 200K
window), enforced by the assembler's token accountant with its
cut order. No system bolts its own dump onto the snapshot.

This doc is the advanced-mechanics library: wells, screw pumps,
reservoirs, traps, strange moods, artifacts, engraving, floods,
invasions, and burrows, each as a composed task or recipe the
model names and the harness walks through step by step, with
material checks at each step. The presentation of each mechanic
to the model lives in its own design doc where one exists
(MILITARY.md for invasions and burrows, MECHANISMS_AND_SIEGE.md
for traps, FARMING_PLAN.md for irrigation). This section states
the shared presentation rule for the library: mechanics reach
the model as tasks and recipes, never as doc text.

### Snapshot: the mechanic as a task, not a lecture

No mechanic from this library enters the snapshot as prose. A
mechanic reaches the model in two forms, both capped:

- **A task.** The model names the goal ("build a well"), and the
  harness walks it through the steps with material checks at
  each one (have/need from the fresh collect). The snapshot
  carries the task's current step and its material check, in one
  line, the same way every composed task is presented.
- **An attention entry.** A flood, an invasion, or a strange
  mood is an event first: it fires the event system, lands in
  attention, and may carry a briefing. The mechanic's detail is
  behind the query route, never in the snapshot.

**Token cost.** At 7 dwarves and at 50 dwarves alike, this
library costs 0 tokens in the snapshot on its own: its content
is carried by the task lines and attention entries of the
systems that use it, whose costs are stated in their own docs.
A task line is one line at any population. The library adds no
text of its own at any population.

### Query route: the task catalog and GET /v1/tasks (live)

The mechanics are reached through the task catalog: the model
names the goal, the harness runs the recipe. GET /v1/tasks
returns the composed tasks, live today. Each mechanic's detail
(well depth, pump chain, reservoir capacity, trap layout, mood
demands) is behind the mechanic's own route where one exists,
and behind the task result where it does not. The agent asks
when it needs to choose, never as a matter of routine.

### Briefing: per mechanic, fired by its event

The library has no standing briefing of its own. Each mechanic
briefs through its event: a strange mood starting, a flood
detected, an invasion arriving. The briefing states what changed,
what is urgent, and what can wait, in a few hundred tokens at
most, fired once when the event starts. The cost and trigger of
each are stated in the mechanic's own doc. A briefing never
carries the mechanic's full procedure: the procedure is the
task, and the task is walked step by step.

### Opportunities: at most 3, facts only, per system

The library carries no opportunities of its own. The systems
that use it name their entries (at most 3 per tick, facts plus a
query route, never a suggestion, never a pause). A mechanic is
an opportunity only when the fact is actionable and the snapshot
alone does not already say it: "Well: none, water 3 z below"
is an entry; "wells exist" is not.

### What the system deliberately does NOT push, and why

- **The library as text.** The doc is never pasted into the
  snapshot or the prompt. The model is not expected to know
  advanced DF mechanics; that is the library's whole point.
  The mechanic arrives as a task, not a lecture.
- **Unproven routes as available.** Every mechanic in this
  library carries its proof state (§Standing rules for this
  library). A route that is plausible and unproven (squad
  creation, burrow creation, order construction) is never
  presented as working. The task catalog lists only what the
  harness can actually do.
- **The whole procedure up front.** The harness walks the
  model through the steps with material checks at each one.
  Pushing the whole procedure at once would be a dump, and
  the model cannot act on step 5 before step 1 is verified.
- **Flood detection as a certainty.** Flood detection is spot
  water where it should not be, wall it off, drain it. The
  snapshot says water was spotted where it should not be. The
  response is a task. The presentation never claims a flood is
  contained before the wall is up.
