# DF Agent Harness — Verified Action Layer (Phase 2)

Every action follows one contract: read the world state **before**,
execute the mutation, then read the world state **after** through the
observation layer (`docs/OBSERVE.md`) and check the postcondition. A
success means "verified in the game", never "command sent". On any
failure the action stops at the first failure with an honest blocking
reason. There are no retries anywhere — a caller that wants to retry
must re-read state first and call `act()` again with fresh eyes.

Verified live on the Athelunol fort (region1, Mitom Kodor), DF 0.47.05
+ DFHack 0.47.05-r8, 2026-11-25/26. The full suite
(`.venv/bin/python -m unittest discover -s tests -v`) passes: 82 tests
(26 unit with a mocked transport, 8 live action tests, the rest phase-1
observation/RPC tests).

## Entry point

```python
from dfagent_harness import act
result = act(client, "designate_chop", box=(108, 96, 32, 112, 100, 32))
result.to_dict()
# {"ok": true, "action": "designate_chop",
#  "before": {"total": 1, "marked": 0},
#  "after": {"total": 1, "marked": 1},
#  "reason": "marked 1 tree(s) in [108, 96, 32, 112, 100, 32]; ...",
#  "error_kind": null, "detail": {...}, "took_ms": 1234,
#  "mechanism": "lua"}
```

`act(client, name, **kwargs)` returns an `ActionResult` and never
raises for a failed action. An unknown action name raises `ValueError`
(a caller bug, not game state). All actions are also importable
directly (`designate_dig`, `designate_chop`, `designate_gather`,
`manager_order_create`, `manager_order_remove`, `build_workshop`,
`labor_toggle`). The CLI `scripts/dfh-act.py` runs one action and
prints the JSON result (exit 0 ok / 1 action failed / 2 bad args).

## Mechanism: Lua, except pause

Mutations and targeted read-backs run as Lua helpers
(`src/dfagent_harness/lua/act_*.lua`, `probe_*.lua`) over the
`dfhack_rpc` transport via `RunCommand("lua", ...)` — the proven path
from phase 1. The one exception is pause/unpause, which uses RFR
`GetPauseState`/`SetPauseState` (verified to stick, phase 1). No other
RFR method offered a better call: RFR has no designation, order, labor
or building API, and its `SendDigCommand` only covers the dig modes the
Lua path already handles with a precise read-back.

| Action | Mechanism |
|---|---|
| `designate_dig` | Lua (designation bits + probe) |
| `designate_smooth`, `designate_engrave` | Lua (`act_smooth.lua` + `probe_smooth.lua`: designation.smooth ints + block flag + `checkDesignationsNow`) |
| `designate_chop`, `designate_gather` | Lua (designation bits + probes) + RFR pause for the job-spawn/removal waits |
| `manager_order_create`, `manager_order_remove` | Lua (`act_order.lua`) + observe `jobs` section |
| `build_workshop` | Lua (`act_build.lua`, `probe_site.lua`, `probe_material.lua`) + observe `buildings`/`jobs` sections + RFR pause for the construction wait |
| `labor_toggle` | Lua (`act_labor.lua`) + observe `units` section |
| `suspend_job`, `resume_job` | Lua (`act_job_suspend.lua`) + observe `jobs` section (before-read) + observe `units` section (VG-26 dwarf-still-on-it re-verification on suspend) |

## Error model

`ActionResult.error_kind` is one of:

* `null` — the action succeeded and its effect was observed.
* `"precondition"` — refused before writing anything (no trees in the
  area, no accessible material, site occupied, unknown name/kind).
  Nothing was written.
* `"transport"` — the RPC call failed or the read-back was unavailable,
  so the outcome is *unknown*. The caller must re-read state before
  deciding anything; it must never assume the mutation did or did not
  happen.
* `"verification"` — the mutation ran but the effect was not observed
  on re-read (or the game rejected it, e.g. a construction cancelled).
* `"timeout"` — an async effect (job spawn, workshop construction) did
  not appear within its bounded wait. The mutation itself may have
  taken effect; the caller must re-read state. Bounded waits are
  game-tick-bounded first (wall timeout × 5 ticks, so a 120 s task
  wait spans at most 600 game ticks — half a day) with the wall
  timeout as safety cap on a slow/frozen fort (game-tick-waits;
  workshop construction keeps its own 38,000-tick budget). A timeout
  means "not finished within the tick budget", not "cancelled" —
  the job keeps running in the background.

## Action catalog

### `designate_dig(box, mode="dig")`

Designate a rectangle for digging, or clear it (`mode="clear"`).
Modes: `dig`, `channel`, `ramp`, `up-stair`, `down-stair`,
`up-down-stair`, `clear`.

* **Preconditions:** the box is 6 ints in order and inside the map;
  every tile in the rect is a wall (checked by `act_dig.lua`, which
  refuses floor tiles before writing anything).
* **Postcondition:** a targeted probe counts dig designations in the
  rect before and after. A set requires every tile designated in the
  requested mode; a clear requires none remaining.
* **Verification:** designation-level only, while paused. No Dig job
  spawns and no terrain changes while paused — the job-spawn proof
  lives on chop/gather instead (see below).
* **Also:** after a successful set, the action flags the game's
  `process_dig` (see "The process_dig flag" below) so the game will
  act on the designation on later ticks. The game stays paused, so no
  Dig job spawns during the action.
* **Live evidence:** rect (90,90,41)–(91,91,41) went 0→4 designated
  tiles, then 4→0 on clear; no Dig job spawned while paused.
* **Tree trunks are not stone (2026-12-05, Udibendok):** a tree-trunk
  tile (tiletype `TreeTrunk*`, material TREE) has WALL shape, so the
  column used to read it as stone — and a horizontal dig designated
  on one vanished within a tick of unpausing (7 instances: (3,95,50),
  (15,95,50), (18,58,50), (5,101,50), (20,95,50)), with no Dig job
  and no cancel announcement: the game queues a FellTree (chop) job
  at the tile instead. Each futile designation leaves a permanent
  stale FellTree job behind (FellTree jobs never leave the list, see
  below). The dig gate (`check_dig_box`, used by
  `dig_to_completion`) now refuses a dig on a tree-trunk tile naming
  the tree (column.lua reads the trunk as class `"tree"`); chop it
  with `designate_chop` for wood, or dig stone underground (the
  underground horizontal dig at (8,87,49) carved normally).

### `designate_smooth(box, mode="smooth")` / `designate_engrave(box, mode="engrave")`

Designate a rectangle for smoothing or engraving, or clear it
(`mode="clear"`). Both write `designation.smooth` per tile plus the
map-block flag, then force the game's check with
`dfhack.job.checkDesignationsNow()` — the `act_dig.lua` pattern.

* **The enum that isn't:** `designation.smooth` is a plain integer,
  not an enum — `df.tile_smooth_designation` does not exist (the
  global is nil, probed live 2026-12-04). The values are DFHack's
  own quickfort dig module (`hack/scripts/internal/quickfort/dig.lua`,
  `values_run`): 0 = none, 1 = smooth, 2 = engrave. The read-back
  (`probe_smooth.lua`) counts by value, so a smooth designation IS
  distinguishable from an engrave designation, and both from a dig
  designation (different field, `d.dig`).
* **Preconditions (`act_smooth.lua`, atomic — nothing is written when
  any tile fails):** the box is 6 ints in order and inside the map;
  every tile is a natural-stone FLOOR or WALL (hard material: STONE,
  FEATURE, LAVA_STONE, MINERAL, FROZEN_LIQUID), not hidden, not a
  construction. Smooth additionally refuses an already-smooth tile.
  Engrave additionally requires the tile already SMOOTH and carrying
  no engraving (a tile can only be engraved once).
* **Why engrave refuses a rough tile:** the game does NOT enforce
  smooth-first itself. Smooth=2 on a rough tile spawns a
  DetailWall/DetailFloor job that SMOOTHS the tile and never engraves
  it (proved live 2026-12-04 on a scratch fort: job 94 on a rough
  stone floor completed as `StoneFloorSmooth`, no engraving). The
  action refuses the rough tile rather than silently producing a
  smooth instead of an engrave.
* **Postcondition:** a targeted probe counts smooth designations in
  the rect before and after, split by value. A set requires every
  tile designated with the requested value; a clear requires none
  remaining.
* **Verification:** designation-level only, while paused. No
  DetailWall/DetailFloor job spawns and no terrain changes while
  paused — the designation is consumed when the game creates the job
  (`d.smooth` reads back 0 afterwards), so the bits are only readable
  while paused. The job-spawn and completion proof is the live probe
  below, not the action itself.
* **Labor:** smoothing and engraving are DetailWall/DetailFloor jobs
  done by a dwarf with the DETAIL labor (skill DETAILSTONE). The
  action only designates; it does not enable the labor.
* **Live evidence (scratch fort, region2 clean base, 2026-12-04):**
  smooth=1 on stone floor (94,100,175): DetailFloor job in ~1 s,
  tile `StoneFloorSmooth` / SMOOTH in ~7 s. Smooth=1 on mineral wall
  (93,92,175): DetailWall job in ~1 s, tile SMOOTH in ~7 s.
  Smooth=2 on the smoothed floor: DetailFloor job in ~1 s, an
  Ordinary engraving (artist unit, `df.global.world.engravings`) at
  the tile in ~7 s. The same sequence re-proved on second tiles
  (floor (99,96,175), wall (94,91,175)). The negative: smooth=2 on
  rough floor (100,99,175) spawned a DetailFloor job that completed
  as a smooth, no engraving — the finding above.

### `designate_chop(box, mark=True)` / `designate_gather(box, mark=True)`

Mark trees for chopping / shrubs for gathering in a rect
(`mark=False` undoes it).

* **Preconditions:** the box is valid; at least one tree (chop) or
  shrub (gather) is in the rect. Classification is by structure: a
  tree has `tree_info` set, a shrub has `is_shrub` set. A *sapling*
  has neither and is excluded from both (see "Saplings" below). A
  gather box whose shrubs are ALL dead is refused before marking
  (see "Dead shrubs never yield a job" below).
* **Postcondition (mark):** two tiers. (1) The designation bits read
  back marked while paused. (2) Only when something was newly marked:
  the game is unpaused (bounded, default 60 s, 0.25 s poll) and the
  action waits for a FellTree/GatherPlants job **with a new id** at one
  of the designation tiles — or for a marked plant to disappear
  (harvested faster than the poll). Either proves the game saw the
  designation. A job already at the tile before marking does not count
  as evidence (the game does not duplicate a job for a re-marked tree
  promptly — see "Sweep latency"). A plant that merely loses its mark
  while still standing proves the opposite — the designation was
  consumed with no job and nothing gathered — and reports as a
  `mark_consumed` failure, never as "already gathered/felled" (see
  "Dead shrubs never yield a job" below).
* **Postcondition (unmark):** the designation bits read back cleared.
  Jobs remaining at the tiles are then handled per type (see "Job
  removal" below) and reported in `detail["remaining_jobs"]`.
* **Live evidence:** chop on the tree at (110,98,32): 0→1 marked, a
  FellTree job spawned at the tile. Gather on the shrub at (97,98,42):
  0→1 marked, a GatherPlants job spawned at the tile. Both unmark to
  0 marked.

### `manager_order_create(job_type, amount=1, mat_type=None, mat_index=None, ore_token=None)`

Create a manager order (e.g. `MakeBarrel` x5). Follows DFHack's own
`workorder.lua` pattern: id from `world.manager_order_next_id`,
`df.manager_order:new()`, `job_type`/`amount_left`/`amount_total`/
`frequency` set, inserted into `world.manager_orders`.

* **Preconditions:** `amount >= 1`.
* **Postcondition:** the order appears in the observe `jobs` section
  with the returned id, job type and amounts.
* **Known limit:** the order is verified to *exist*, not to be
  *validated* by the game. The game validates orders on ticks and
  only works them when a manager noble is appointed — with no
  manager the order sits unvalidated indefinitely (live 2026-12-04:
  a PrepareMeal order sat 120 s unvalidated on a fort with no
  manager). The harness can appoint one: `ui.appoint_noble`
  (on the scratch fort the appoint landed on Olon Medtobalod,
  unit 5409 — the appoint call targeted Lòr Mebzuthkin, unit
  5410, and read-back showed 5409 instead: a chooser
  off-by-one in `ui.appoint_noble`, noted for the coordinator,
  not fixed here; the planner emits the appoint decision when
  no manager exists). The daemon must not assume a created order
  will be worked.
* **`PrepareMeal`: the cook route (live 2026-12-04).** Cooking
  goes through a manager order, never `queue_job` (a direct
  PrepareMeal job produces nothing — see `queue_job` below).
  Preconditions: an appointed manager, a built Kitchen, a dwarf
  with the COOK labor, and 1 raw food stack per meal
  (`raw_food_stacks` in the stocks section — NOT `food_stacks`,
  which counts prepared meals too). One meal consumes one raw
  stack and lands as one FOOD stack of the same size; the order's
  `amount_left` drops by 1 per meal and the order vanishes at 0.
  `food_units` / `food_stacks` do NOT rise when cooking, so the
  verification is FOOD stacks in the items section. `task:cook`
  and the planner cook step both route through this action.
* **`MakeWeapon`: the forge route (live 2026-12-04).** Forging
  goes through a NAMED manager order, never `queue_job` (the
  direct path is unproven for material-derived products — the
  smelt precedent). The order names the weapon (`item_type`
  `WEAPON`, `item_subtype` the 0-based
  `raws.itemdefs.weapons` index — short sword is 3, resolved
  live, never guessed) and the bar metal (`mat_type` 0,
  `mat_index` the metal's `raws.inorganics` index — GOLD is 1,
  resolved live from the metal token by `ore_index.lua`).
  Preconditions: a built Metalsmith's forge with its anvil
  consumed, an appointed manager WITH an office, 1 metal bar +
  1 fuel per weapon, and a forge labor (FORGE_WEAPON) on some
  dwarf before the job is claimed. One bar + one fuel yields
  ONE weapon (live: 1 gold bar + 1 charcoal → 1 gold short
  sword, quality 1, in ~25 s). A BARE order (item_subtype -1)
  is refused by this action: two bare orders were each followed
  by an identical DF SIGABRT (`rb_bug` + `viewscreen_overlay`)
  ~60 s after unpausing with the order pending, while an idle
  control survived 211 s and the named order dispatched and
  completed cleanly — correlation, causation unproven.
  `task:make_weapon` routes through this action.
* **`SmeltOre`: the smelt route (live 2026-12-04).** Smelting
  goes through a MATERIAL-SPECIFIC manager order, never
  `queue_job` (four direct SmeltOre shapes consumed ore+fuel
  and produced no bar — see `docs/ADVANCED_MECHANICS.md` §9).
  The order MUST name the ore: `ore_token` (e.g.
  `"NATIVE_GOLD"`, resolved live to the ore's 0-based
  `raws.inorganics` index by `ore_index.lua`) or an explicit
  `mat_type`/`mat_index` pair. A bare SmeltOre order is refused
  by this action — a bare order dispatches as "Smelt unknown
  material Ore", completes vacuously, and eats 1 fuel + 1
  arbitrary boulder with no bar (live 2026-12-04). One boulder
  + one fuel yields FOUR bars of the ore's metal (gold proven:
  1 boulder + 1 charcoal → 4 gold bars). Preconditions: an
  appointed manager WITH an office (see
  `ensure_manager_office` — on forts with 20+ dwarves an
  order with no office sits unvalidated), a built Smelter, ore
  on hand, and fuel. `task:smelt_ore` and the planner smelt
  rule (§4d rule 9) both route through this action.
* **Live evidence:** MakeBarrel x5 created as order #1,
  `manager_order_count` 0→1, `amount_left`/`amount_total` 5/5.
  PrepareMeal x1/x2: six meals on the scratch fort (orders #0–#4),
  FOOD stacks 0→6, one raw stack per meal; planner `food:cook`
  decision executed live 2026-12-04 (FOOD 0→2 in ~47 s) and
  `task:cook` (FOOD +1). SmeltOre x1 (NATIVE_GOLD): job #1271,
  "Smelt native gold Ore (1) has been completed", gold boulders
  7→6, charcoal 3→2, `BAR|INORGANIC:GOLD` ×4.

### `ensure_manager_office()`

Make sure the appointed manager has an office — the
precondition every manager order silently depends on. With
20+ dwarves the manager must go to his office to "validate"
each work order before it is acted on (DF wiki, Manager
page); without an office the orders sit unvalidated
indefinitely (live 2026-12-04: a SmeltOre and a MakeCharcoal
order sat 150 s+ and 13+ game days with a manager appointed
but no office, then dispatched within ~30 s of the office
being assigned). A meager office suffices — one chair.

* **Steps:** read the manager's unit id from the nobles probe
  (fails when no manager is appointed — appoint one first
  with `ui:appoint_noble`); read the rooms; return ok at once
  when an office is already owned by the manager; else assign
  an unassigned chair (`assign_office.lua` — the Lua write
  route, `is_room` + `owner_id`, read back as "Meager Office"
  via `dfhack.buildings.getRoomDescription`); else make a chair
  at the Carpenter's workshop, place it on a free tile beside
  the workshop, and assign it. Every step is verified by a
  rooms re-read — the action never claims an office the game
  does not show.
* **Preconditions:** a manager is appointed; a Carpenter's
  workshop exists when no chair is on the fort.
* **Postcondition:** the rooms read shows an office owned by
  the manager, and the returned detail names its building id.
* **Live evidence:** chair #17 at (91,105,175) assigned as
  Olon Medtobalod's office ("Meager Office") on the scratch
  fort, 2026-12-04; both pending orders (SmeltOre #0,
  MakeCharcoal #1) dispatched within ~30 s. Harness run the
  same day: the chair was unassigned first, and
  `ensure_manager_office` re-assigned it live (manager #5409,
  chair #17, "Meager Office") before `task:smelt_ore` ran.

### `appoint_noble(noble, unit, display=None, timeout=30.0)`

Seat a citizen in a noble position. `noble` is one of
`manager`, `broker`, `bookkeeper`, `expedition_leader`,
`militia_commander`, `sheriff`, `hammerer`,
`chief_medical_dwarf`; `unit` is the citizen's unit id (the typed
`unit_<n>` form is coerced by the route). This is the catalog
route for the nobles screen, so a model can appoint a broker
without a hand-written `ui:` step.

* **Mechanism:** `ui.appoint_noble` — opens the nobles screen
  with keys, finds the position row by its code (never by
  index), and navigates the two-list chooser closed-loop until
  the target unit is selected. The Lua write path is still not
  used: it does not register live (2026-11-26, 2026-12-04).
* **Preconditions, all before any key is sent:** a known
  position name; an integer unit id; and a display. `display`
  is the X display the game window lives on. When it is
  omitted the action reads `DF_AGENT_DISPLAY`. When neither is
  set the action refuses and names both fixes — there is no
  fallback to `:99`, because a guessed display sends
  keystrokes to whatever window happens to be there.
* **Postcondition:** `ui.appoint_noble`'s own nobles-screen
  read-back — the seat's holder is the target unit, and on a
  replace the old holder is out. A `ok=False` result (an insane
  candidate, the chooser not reaching the target) is a
  `verification` failure with the UI's reason, never a success
  on a key feed alone. A refusal before the screen opens sends
  nothing.
* **Postcondition check:** `unverifiable` in the harness's own
  table, with the reason that the observe state carries no
  nobles section; the screen read-back inside the action is the
  evidence until state exposes the seat.
* **Live evidence:** none for the action itself. Its mechanism
  is `ui.appoint_noble`, proven live (manager #5409 appointed,
  then broker seats on the scratch fort); the catalog wrapper
  is offline-tested only — see `proof/trade-caravan-leg/PROOF.md`.

### `activate_justice(display=None, timeout=30.0)`

Activate the justice system. `justice_active` flips when the
z status screen opens with a sheriff or captain of the guard
seated — appointment alone never flips it (live 2026-12-14,
proof/r2-16-remainder4), which is why harness forts sat with
justice inactive and mandate violations produced no crime.
Already active is a no-op success (no keys sent); no officer
seated is a named refusal. The planner emits this directly
(rule 7) when an officer is seated and justice is inactive.
Build jail cells first: activation starts sentences, and a
prison sentence with no designated cell downgrades to a
beating.

### `interrogate(unit, display=None, timeout=30.0)`

Order an interrogation of a suspect via the justice screen
(z -> Justice tab -> `i` -> choice, navigated closed-loop
off the screen probe). Needs an open case and a captain of
the guard, who carries out the InterrogateSubject job on
game time (live 2026-12-14); a success can reveal a
conspiracy on the counterintelligence screen. Interrogating
an innocent dwarf costs only work time. Never convicts —
conviction stays a player decision.

### `manager_order_remove(order_id)`

Remove a manager order by id (erase from `world.manager_orders` +
`o:delete()`).

* **Preconditions:** an order with that id exists.
* **Postcondition:** it is gone on re-read.
* **Live evidence:** order #1 removed, `manager_order_count` 1→0.

### `build_workshop(kind, pos, build_timeout=600.0, build_tick_budget=38000.0)`

Place a workshop (`carpenter`, `mason`, `still`, `kitchen`,
`craftsdwarf`, `loom`, `glassfurnace`, `butcher`, `tanner`,
`bowyer`, `mechanic`, `clothier`, `leatherworks`, `dyer`,
`farmers`, `quern`, `millstone`, `woodfurnace`, `smelter`,
`kiln`, `ashery` — all 3×3) at a corner position
and wait for construction to complete. `craftsdwarf` builds from
stone or wood (LP-26: the CraftObject relief needs the workshop;
subtype `Craftsdwarfs`); `kitchen` builds from stone or wood
(LP-26 stress fix: DF wiki 23a Kitchen infobox — "Materials: 1
of Block Stone Wood" — and the still, the same class of food
workshop, was proven wood-buildable live 2026-11-26; the
kitchen's own wood build is UNVERIFIED live). Loom, clothier,
farmers, leatherworks, and mechanic's are built live (stage 3);
quern and millstone are built live (stage 1 — furniture
workshops complete in one stage). The dyer does NOT build via
this action on the scratch fort (R2-19 §6.2: mat-NONE placement,
unclaimed job) — do not claim it does.
* **Furnaces are fire-safe only (R2-20, VERIFIED live
  2026-12-04).** `woodfurnace`, `smelter`, `kiln`, and `forge`
  build from STONE (`BOULDER`) only — ordinary wood cancels in
  ~2s ("Needs pecan wood item"). A wood furnace from a
  limestone boulder builds (stage 3, 56.5s); a smelter builds
  (stage 3, underground room). Limestone (a flux stone) IS
  accepted. `ashery` builds from BLOCKS (1 boulder makes 4
  blocks at the mason's). The forge build completes to stage 3
  and consumes the anvil (FORGE_ANVIL_STEP PROVEN live
  2026-12-04, fresh scratch fort) — but only when a dwarf holds
  a forge labor (FORGE_WEAPON etc.); with MASON only the
  ConstructBuilding job sits unclaimed.

* **Preconditions:** the kind is known; the site is free (see
  "Stale building occupancy" — the probe now checks the occupancy
  flag, which `constructBuilding` itself checks); at least one
  **accessible** unit of the required material exists. Material inside
  a building does not count: all 3 embark logs sit inside the wagon
  (`flags.in_building=true`), and jobs cannot use them — the live test
  deconstructs the wagon first as setup when no accessible wood
  exists. No construction-labor precondition for the build
  MATERIAL (VG-55, 2026-12-02): the VG-33 premise that a build
  needs the labor for its material (CARPENTER for wood, MASON
  for stone) is false live — a labor-less dwarf built
  craftsdwarf's workshops #21-#24 on Udibendok, #24 with no
  citizen holding CARPENTER, MASON or BUILD_CONSTRUCTION — so
  the build never refuses on a missing MATERIAL labor. A
  workshop's OWN construction labor DOES gate the build
  (forge-anvil track, live 2026-12-04): the forge needs a forge
  labor (FORGE_WEAPON etc.); with MASON only its
  ConstructBuilding job sat unclaimed 15+ min. The clothier's
  shop is the same shape (build-workshop-timeout track, live
  2026-12-06): only a CLOTHESMAKER holder can claim it, and the
  sole holder took ~9.5k game ticks to claim it while idle, then
  ~4k ticks to walk over and build — with no holder the action
  fails fast naming CLOTHESMAKER. The construction wait is
  bounded by game ticks (38,000; the 600 s wall is only a
  dead-game backstop): a 120 s wall wait advances the game only
  ~10k ticks on a mature fort while the clothier's claim+build
  costs 10.7–34.4k ticks across holder positions
  (build-workshop-tick-budget track, live 2026-12-06: claim
  4.2–9.7k, walk only ~1.2–1.5k even from the far map corner,
  build phase 5.0–25.5k — the holder drops the job to Drink/Eat
  and re-claims it; worst finished build 34,405, one run still
  unfinished past 40k), so the wall bound timed out on builds
  proceeding normally. What can still
  strand a build is no dwarf ever going idle (VG-34/35), which
  rule 1e2 addresses by suspending.
* **Pending construction (VG-34):** when a workshop of the
  requested kind is already under construction (an unsuspended
  ConstructBuilding job at a standing workshop's center), no
  second workshop is placed: the action waits on the pending one
  instead and returns its outcome (ok with the finished stage,
  timeout, or the cancellation), with
  `already_under_construction` in the detail. The planner keys
  its build rules on workshop existence, so it never re-orders a
  build for a workshop that stands — but a build can still be
  re-ordered on a tick whose buildings collect failed (the state
  reads as "no workshop"), and the model can retry the build
  after an ok=0 timeout (live: decision 1686 placed #22, still
  unbuilt ~16,000 ticks later). A suspended pending job does NOT
  trigger the guard: a suspended construction never runs until
  resumed, so the caller places (the old behaviour) and the R2-3
  diagnosis names the resume. The postcondition verifier accepts
  the guard's success: a same-subtype workshop that advanced
  from stage 0 to stage 1+ under the same id passes (no new
  workshop at the requested pos is required).
* **Postcondition:** the building appears in the `buildings` list
  immediately with a ConstructBuilding job; the game is then unpaused
  (if it was paused) and the action waits, bounded, for that job to
  finish. Completion is judged by the job disappearing while the
  building remains — `construction_stage` is recorded as evidence, not
  assumed. If the building vanishes instead, the game cancelled the
  job; the reason is taken from the newest matching announcement
  ("cancels" / "unable to complete").
* **Material pick (R2-19):** `probe_material.lua` returns the MOST
  NUMEROUS accessible material, not the first hit — the first hit is
  IN_PLAY order, which shifts, and it landed on ash (2 logs) while 53
  pecan logs sat in stock, cancelling the planner's loom builds with
  "Needs ashen item". The mat-NONE fail-fast is skipped for quern /
  millstone: their building mat reads −1 until the furniture item is
  installed, so the wait (stage / cancel) is the verification. A
  quern workshop consumes 1 quern item, a millstone workshop 1
  millstone item (+ 1 mechanism in stock); the placement passes the
  furniture item's own material, so the job's demand matches the
  item on hand — passing raw wood cancels with "Needs pecan wood
  quern" when the quern on hand is another wood.
* **Live evidence:** carpenter's workshop built at (100,85)–(102,87,42)
  (building #2, `construction_stage` 3), then deconstructed by the
  test. An earlier attempt at (85,85) was cancelled by the game with
  "Needs building material non-economic item" because the wood was
  still in the wagon — that failure is what the material precondition
  now guards against.

### `queue_job(building_id, job, count=1)`

Queue `count` copies of a `JOB_SPECS` job on a workshop
(`brew`, `cook`, `make_bed`, `make_slab`, `engrave_slab`,
`make_craft`, `weave_cloth`, `make_shoes`, `make_shirt`,
`make_trousers`, `make_gloves`, `make_helm`,
`construct_quern`, `construct_millstone`,
`construct_mechanisms`, `make_charcoal`, `make_ash`, … — plain jobs carry no reaction;
reaction jobs carry a `reaction_name`). The material fail-fast
(`JOB_MATERIALS`, plus `JOB_MATERIAL_ALTERNATIVES` for jobs
with an either-or material — a craft passes on stone OR wood)
refuses a queue whose materials are short, counting
already-queued copies against the same stock.

* **Industry jobs (R2-20): VERIFIED live 2026-12-04.**
  `make_charcoal` (MakeCharcoal 186, WOOD_BURNING, WOOD qty 1)
  and `make_ash` (MakeAsh 187, same shape) complete on a wood
  furnace: jobs 145/146 in ~37s, wood 122 → 120, bars 0 → 2
  (charcoal bar token `COAL:CHARCOAL`, ash bar `ASH`). These
  are the ONLY industry JOB_SPECS shipped: `smelt_ore` (90)
  and `cut_gems` (85) are BLOCKED live — four smelt shapes and
  two cut shapes all consume their inputs and produce nothing
  via the direct job path (plain jobs with material-derived
  products fail; plain jobs with fixed products work). Do not
  ship a smelt or cut spec until a live run produces a bar or
  a gem.

* **Clothing jobs (R2-19): VERIFIED live 2026-12-04.**
  `weave_cloth` (WeaveCloth 116, WEAVING, THREAD qty 15000)
  turns 1 accessible thread into 1 cloth — the fort's 270 silk
  thread is unreachable in the caverns, so the game's own weave
  jobs cancel with "Needs 1 unused thread" once reachable
  thread is spent. `make_shoes` (118), `make_shirt` (101),
  `make_trousers` (103), `make_gloves` (117), `make_helm`
  (102) — all CLOTHESMAKING (there is no SHOEMAKING skill or
  labor in 0.47.05), CLOTH qty 1, mat −1/−1: shoes → SHOES +2
  (one pair), the rest +1/+2 per pair. No subtype choice: the
  game picks the garment from the job type. A bare Make* job
  (no job_item) runs its timer and vanishes producing nothing.
  `construct_quern` (203) / `construct_millstone` (204) /
  `construct_mechanisms` (141, MECHANICS), WOOD qty 1 each:
  QUERN / MILLSTONE / TRAPPARTS +1, counted live — mechanisms
  are TRAPPARTS, not TRAPCOMP (the TRAPCOMP items on the fort
  are phantoms at −30000). Job-type ids are the LIVE values
  from `df.job_type`; the runtime-enums fixture is indexed by
  live value since its 2026-12-04 re-derivation
  (scripts/derive_runtime_enums.lua) and agrees with them.
* **MillPlants: UNPROVEN (R2-19).** A MillPlants job (107) at
  the quern with a PLANT job_item (mat −1/−1) was claimed and
  worked but vanished with no dye and no cancel: the dwarf
  fetched a non-millable plant instead of the spawned dimple
  cups. No `mill_plants` JOB_SPEC exists until the job_item
  names the millable plant.
* **Plain-job numbers drift — verify by name.** The numeric
  `job_type` for a plain job comes from the runtime-enums fixture,
  and the fixture used to drift against the live game (PrepareMeal:
  fixture 114, live 115; PullLever: fixture 147, live 149) before
  its 2026-12-04 re-derivation, which re-indexed it by live value.
  The postcondition verifier therefore matches plain jobs
  (`cook`, `make_slab`, `engrave_slab`, `make_craft`) by the live
  job-type NAME from the `jobs` list, not by the number — a queue
  that lands under the wrong number fails loudly instead of
  passing. `make_slab` (ConstructSlab 212) / `engrave_slab`
  (EngraveSlab 213) are the LP-13 memorial specs (GLM T2f); the
  memorial placement itself verifies via `build_furniture`
  kind `Slab`.
* **`make_craft` (LP-26): VERIFIED live 2026-12-04.** A craft is
  the plain job MakeCrafts (fixture 83) at the craftsdwarf's
  workshop, 1 stone OR 1 wood (LP-26 stress fix:
  `JOB_MATERIAL_ALTERNATIVES` — the fail-fast passes on either,
  and the diagnosis names both when neither is on hand), labor
  STONE_CRAFT. A bare MakeCrafts job is claimed and "worked" and
  vanishes producing nothing (same defect as the bare slab). The
  spec carries explicit material job_items, chosen at queue time
  from what is on hand, stone first: 1 BOULDER → 3 stone crafts
  (stone 8 → 7), 1 WOOD → 2 oak crafts per job (live, scratch
  fort). One job produces several crafts, so the count is jobs,
  not crafts.
* **`cook`: direct jobs do NOT cook — manager orders only
  (live 2026-12-04).** A bare PrepareMeal (115) is claimed and
  "worked" and vanishes with no food transformed, and the same
  holds for 1 placeholder, 2 placeholders, specific ingredients,
  +by_manager, and +order_id job_items — the job structs are
  identical to the manager-created job except order_id /
  by_manager, and copying those does not make a direct job cook.
  Only manager-order jobs cooked (one raw stack → one FOOD stack
  each time). The spec therefore deliberately carries no
  job_items, and the postcondition FAILS a queued bare cook
  instead of passing "job queued". Cook routes through manager
  orders since 2026-12-04: `task:cook` and the planner cook step
  both create a PrepareMeal manager order (see
  `manager_order_create` above); one meal needs 1 raw food stack
  (`raw_food_stacks`), an appointed manager, a Kitchen, and the
  COOK labor.
* **`make_slab` / `engrave_slab`: material job_items, VERIFIED
  live 2026-12-04.** A bare ConstructSlab (212) runs its timer
  and vanishes producing nothing (8 queued, 0 slabs); with 1
  BOULDER it makes a slab (stone −1). A bare EngraveSlab (213)
  likewise vanishes with the slab blank; with 1 SLAB item
  (item_type 86) it engraves (engraving_type −1 → 0, description
  becomes "In memory of..."). The jobs section carries
  `job_item_count` per job so the postcondition can fail a bare
  queued job instead of passing "job queued".
* **Postcondition:** the returned job ids appear in the world
  jobs list on re-read (an id < 0 is corrupt, never a pass —
  see the holder-ref note in `act_job.lua`).

### `labor_toggle(unit, labor, on)`

Enable/disable a labor on one citizen, by exact name (CP437-encoded)
or unit id. Labors are indexed by enum name (`u.status.labors.MINE`,
`CUTWOOD`, `CARPENTER`, `HERBALIST`, …).

* **Preconditions:** the citizen exists; the labor name is a valid
  `df.unit_labor` enum name — an unknown name fails fast in the
  Python action layer, before any Lua call, as a precondition
  naming the token and the closest legal values (e.g. `FARMING`
  → "did you mean PLANT?"; the full set is `UNIT_LABORS` in
  `actions.py`, generated from the live-probed runtime-enums
  fixture); the citizen is sane — an insane citizen (mood
  Melancholy/Raving/Berserk) is refused as a precondition naming
  the mood, before any Lua call (the snapshot lists him, LP-21,
  but the helper can only match sane citizens;
  proof/insane-dwarf-labor/PROOF.md).
* **Postcondition:** the citizen's labor list in the observe `units`
  section contains (or lacks) the labor.
* **Live evidence:** toggling CARPENTER on Deduk Stâkudunib off and
  back on; toggling MINE on a citizen by id; the insane-dwarf
  refusal and the sane off→on roundtrip on the scratch forts in
  proof/insane-dwarf-labor/PROOF.md.

### `suspend_job(job_id, unit=None)` / `resume_job(job_id, unit=None)`

Set / clear a job's suspend flag (`job.flags.suspend`) by job id
(VG-23). Suspending is the harness's established way to stop a job:
the dwarf abandons it and goes idle, and the job itself is
untouched, so it can be resumed later. It is NOT a removal:
`dfhack.job.removeJob` does not remove an unclaimed job at all
(VG-21, proven live 2026-12-12: it is the cancel vmethod — it
detaches attached items but leaves the job in both
`building.jobs` and `world.jobs.list`, still dispatchable), and
a manual unlink+delete of a job struct crashed the game once —
neither is ever used here. Workshop dispatch is head-of-line:
a head job nobody present can claim (e.g. a FireCatapult job
on a Mechanics workshop with no SIEGEOPERATE dwarf, the
original VG-21 shape) blocks every job behind it indefinitely;
a suspended head does not block. The daemon's
`repair_workshop_jobs` scan heals such queues (erase the
building entry + unlink the world node, struct not deleted),
and `act_job.lua` refuses to queue a siege-engine job on a
non-SiegeEngine building. `unit` is planner bookkeeping (the citizen the job
was suspended for); it is validated and carried in the result, and
on suspend it is also the re-verification subject (VG-26 below).

* **Preconditions:** `job_id` is a non-negative int; the job is in
  the world jobs list. Immediately before writing the flag, the
  action re-verifies from fresh reads (never the decision's
  snapshot) that the job still exists and — on suspend, when
  `unit` is given — that the dwarf is still on it (VG-26: the
  decision's snapshot can go stale in the planner gap, as decision
  1512 did on job #5864). A stale job or a dwarf who moved on is
  a clean precondition failure with the distinct "stale suspend
  (VG-26 race)" text and writes nothing; the decision retries next
  tick from fresh state. Resume re-verifies only the job's
  existence (a suspended dwarf is idle by design).
* **Postcondition:** the flag reads as set (suspend) / clear
  (resume) in the observe `jobs` section on re-read; a flag that
  did not move, or a job that vanished on re-read, is a
  verification failure.
* **Live evidence:** none yet — offline only (FakeGame). Live proof
  is the coordinator's VG-23 gate: suspend Logem's PickupEquipment
  job at hunger ≥30000, watch him eat, resume the job after the
  meal (see INTEGRATION-VG23.md).

### `set_kitchen_exclusion(plant, exc_type="cook", enable=True)` (VG-52)

Forbid (or allow) cooking or brewing one plant species, via the
kitchen exclusions in `df.global.ui.kitchen` (five parallel
vectors: `exc_types`, `item_types`, `item_subtypes`, `mat_types`,
`mat_indices`). There is no `kitchen` console command and no
`kitchen.plug.so` — the `dfhack.kitchen` Lua API
(`findExclusion` / `addExclusion` / `removeExclusion`, documented
in the bundled DFHack docs, Lua API, Kitchen module) is the only
route. An exclusion forbids COOKING or BREWING the item — it does
NOT stop a hungry dwarf eating the plant raw.

* **Preconditions:** `plant` is a plant raw id (resolved by
  `probe_crop.lua`); `exc_type` is `"cook"` or `"brew"`; `enable`
  is a bool. The exclusion key is the ITEM's own fields, read off
  a live PLANT item of that species in stock by the Lua helper —
  with no live plant in stock the action refuses (precondition)
  instead of guessing a key.
* **Postcondition:** `findExclusion` after the write agrees with
  the requested state. Idempotent: setting an exclusion that
  already exists (or clearing one already absent) succeeds
  without writing.
* **Live evidence:** the mechanism itself was verified live on the
  scratch fort 2026-12-01 (a real seed item's key matched default
  row 93; a remove/re-add cycle moved the vectors 110→109→110).
  The action's own live proof is the coordinator's VG-52 gate
  (see INTEGRATION-VG52-KITCHEN.md §6).

### `set_item_forbidden(item_id, enable=True)` (VG-35b)

Forbid (or unforbid) one item in play by id, by setting
`item.flags.forbid` directly — the game's own forbid flag (the
one the look (`k`) screen's forbid toggle sets). There is no `forbid` console command
and no item-forbid API in DFHack, so the Lua write is the only
route. A forbidden item is one no dwarf will pick up, haul, or
use; unforbidding returns it to normal use.

* **Preconditions:** `item_id` is a non-negative int; `enable`
  is a bool. The item must exist and be IN_PLAY (a member of
  `df.global.world.items.other.IN_PLAY` — the same membership
  test `probe_picks.lua` uses). A missing item or one outside
  the in-play set is refused (precondition) before anything is
  written.
* **Postcondition:** `item.flags.forbid` reads as requested
  after the write (the helper's own read-back; the observe
  `items` section is aggregate by-type counts and cannot name
  one item, so there is no Python-side re-read). Idempotent:
  forbidding an already-forbidden item (or unforbidding an
  unforbidden one) succeeds without writing.
* **Design:** the flag is set IN PLACE — wherever the item is.
  That is the only shape the flag supports, and it is what the
  VG-35b trigger needs: a forbidden item lying on a workshop
  site suspends the builder's ConstructBuilding job (the dwarf
  cannot pick it up to clear the tile), and unforbidding is the
  reversal. But the trigger still needs a loose item lying on
  the chosen 3x3 site first, and no action moves an item onto a
  site today — item-hauling is out of scope for this action.
* **Live evidence:** none yet — offline only (FakeGame). Live
  proof is the coordinator's VG-35b gate: forbid a loose item on
  a 3x3 site, `build_workshop` craftsdwarf there, watch for
  `construction_suspended` + a blocked decision within one tick,
  unforbid, `resume_job` `ok=1`, workshop completes (see
  INTEGRATION-forbid-item-action.md).

## Trading (caravan leg)

Seven actions drive the trade screen. All read back from the game's own
state (`df.global.world.buildings.other.TRADE_DEPOT`, the caravan
units, `df.global.game.main_interface.tradegoods` and its
`viewscreen_tradegoodsst`). Shared code: `trade_caravan.py` (pure
plans, gates and verdicts) and `lua/act_trade.lua` (`PARAMS.op`
dispatch). **Live evidence: none.** No caravan has been at a depot
under the harness, so each step is offline-tested only; the exact
live steps owed are in `proof/trade-caravan-leg/PROOF.md`.

Common preconditions: exactly one trade depot (none — or two, which
breaks caravan pathing — is a named refusal), and a parsed dump that
strictly validates; a malformed read is an error, never a success.

### `trade_request_trader(broker_only=True)`

Sets `trade_flags.trader_requested` (or `anyone_can_trade`) on the
single depot. **Postcondition:** the flag reads back as requested.
It marks the request only: the trader must still walk to the depot,
so `trade_enter` can still refuse "no trader is at depot".

### `trade_move_goods(items)`

`items` is `[{item_id, count?}]`. Creates the game's own
`BringItemToDepot` jobs — the recipe the depot screen uses
(`autotrade.cpp`): one Hauled job item per stack, a
`general_ref_building_holderst` to the depot, the job put in
`depot.jobs` and `dfhack.job.linkIntoWorld`. **Preconditions, all
before writing:** the depot exists, a caravan is present, and no
item is forbidden, already in a job, in a building, trader-owned or
already at the depot (that last one is also in the plan's refusal
list). **Postcondition:** the job ids created by the helper appear
in the jobs read-back with type `BringItemToDepot`. Success means
"marked for hauling", not "at the depot".

### `trade_enter(timeout=30.0)`

Requires a caravan in `AtDepot` state and a caravan merchant whose
`job` is at the depot. Puts the cursor on the depot centre and feeds
`BUILDJOB` then `BUILDJOB_DEPOT_TRADE`. **Postcondition:**
`main_interface.tradegoods` is the trade screen and `has_traders` is
true. A screen that does not open is a verification failure; any
other screen already up is a precondition failure. On every failure
the helper sends `LEAVESCREEN` so a half-open screen never blocks
the clock. The screen is left open on success (that is the point), until
`trade_confirm` and `trade_leave` close it.

### `trade_leave()`

Feeds `LEAVESCREEN` up to three times while the trade screen is up.
**Postcondition:** the focus read-back is no longer a trade screen;
still up after three feeds is a verification failure. No trade screen
open is a success that says "nothing to close". Needed because a
refused confirm leaves the screen up, and an open game screen takes
the input feed away from every later action.

### `trade_sell(items)` / `trade_buy(items)`

`sell` = fort goods, `buy` = caravan goods. **Preconditions:** the
trade screen is open, `has_traders`, and every id is on that side's
list (the reader's `broker` list for sell, `trader` list for buy);
an unknown id is refused by name before anything is written. The
helper writes the screen's own selection flag (and the count when
one is given) — the same `broker_selected` / `trader_selected`
fields the game's select key writes, with no UI keystroke.
**Postcondition:** the screen dump shows each stack selected with at
least the requested count (a clamp is a named failure). The trade is
not confirmed and no goods move.

### `trade_confirm(sell, buy, offer_approved=True)`

The only game-committing action. **Preconditions:**
`offer_approved` is literally `True` (the agent approved this named
offer), and the screen's selection equals the approved `sell` + `buy`
exactly — an item not selected, a short count, or an extra selected
stack is a refusal before `TRADE_TRADE` is fed. **Postcondition:**
`trade_reply` reads `TradeAccepted` **and** the depot read-back proves
the approved quantities moved, both ways: every sold stack's count fell
by exactly its approved count (a partly sold stack may stay with
less), and every bought stack's count rose by exactly its approved
count. The depot probe carries each item's stack count; a count the
game omits is a named verification failure, never an assumed zero. A
counteroffer, a "Refused*" reply or an unattested reply is a named
failure, not a retry. The harness never seizes and never gifts. A
failed confirm leaves the screen up (the agent may change the offer);
call `trade_leave` when done.

## Findings that shaped this layer

### The `process_dig` flag

Setting dig bits directly in Lua does **not** set the game's
`process_dig` flag — only the UI does that — so the game may not scan
a new designation for a long time. Verified live: a marked tree
spawned no FellTree job in 65 s of ticks; after
`dfhack.job.checkDesignationsNow()` (which just sets that flag) the
job appeared within 2 s. The mark path (and dig-set) therefore calls
`checkDesignationsNow()` after writing the bits and before the
unpaused wait. It is only a hint and is safe to set while paused.

### Sweep latency

Even with the flag set, the game's designation sweep is slow and
variable: a FellTree job took ~2 s once, ~6 s once, and >30 s once.
The job-spawn bound (`DEFAULT_JOB_TIMEOUT`, 60 s) is generous for
this reason; the wait ends as soon as the job appears. Do not lower
it without re-measuring.

### Job removal: GatherPlants clears, FellTree never does

Unmarking clears the designation (verified), but what happens to the
job differs by type — verified repeatedly, 2026-11-25/26:

* **GatherPlants** jobs leave `world.jobs.list` within seconds of
  ticks after the designation is cleared (whether by
  `dfhack.job.removeJob` or by the game itself). The unmark path
  therefore waits (bounded by `job_timeout`) for them to vanish and
  reports any that remain.
* **FellTree** jobs (and Dig jobs) **never** leave the list: not via
  `dfhack.job.removeJob` (returns `true`, job stays listed through
  thousands of ticks), not via the game's own designation processing
  (`process_dig` set + ticks with the designation cleared), and not
  via the game's cleanup on its own. The designation being cleared
  means the game will not create a *new* job, but the stale job stays
  listed — and a dwarf can still take it if the tree is reachable.
  The unmark therefore succeeds on the verified designation and
  reports remaining FellTree jobs in `detail["remaining_jobs"]`
  instead of failing on them: failing would make chop-unmark
  unusable while hiding nothing. The live chop test asserts exactly
  this (designation cleared + stale job reported). Five stale FellTree
  jobs now sit at the test tree (110,98,32) — one per chop mark
  across the test runs. The tree is in an unreachable cavern pocket,
  so no dwarf ever takes them; they are inert fort state.
* **Do not manually delete a job struct.** `dfhack.job.removeJob`
  (the sanctioned path, mirroring DFHack's own `unmarkPlant`) is all
  this layer uses. Manually unlinking the list node and deleting the
  job struct removed one Dig job cleanly, then **crashed the game**
  when applied to three FellTree jobs (probable double-free of an
  already-freed struct). The game was recovered
  from its 01:01 save; nothing else was lost. Manual job deletion is
  not used anywhere in this layer.

### Saplings are neither trees nor shrubs

A sapling has `is_shrub=false` but `tree_info=nil`. The first
version of the plant helpers classified by `is_shrub` alone, so a
sapling counted as a "tree": marking it set a dig designation on a
floor tile, which the game read as a **Dig** job. Classification is
now by structure (tree ⇔ `tree_info` set; shrub ⇔ `is_shrub` set)
in both `act_plants.lua` and `probe_plants.lua`, and saplings are
excluded from both actions (unit-tested with a fake sapling).

### Dead shrubs never yield a job

A dead shrub (tiletype `ShrubDead`, `special=DEAD`) can be
designated for gathering — the bits set and read back marked — but
the game never creates a GatherPlants job for it: there is nothing
to gather from a dead plant. Scratch-proved 2026-12-05 on an S2
backup (gen2-region7-00332-0-00336-09-04): 665/665 dead shrubs never
produced a job (whole-field sweep, 4 minutes of ticks), 0/1387
fertile shrubs were dead, and all 104 stale gather marks the live
fort was carrying were dead shrubs. The brief's shrub (98,109,65)
failed twice with the full 60 s timeout before the cause was known.
The species and the season do not explain it: a STRING_BEAN and a
SOYBEAN with identical growth timings behave oppositely, and the
discriminator is the tile (live `Shrub` vs dead `ShrubDead`).

* `probe_plants.lua` reports `dead` per plant (read off the
  designation tile's `special`, never `shape`); `probe_site.lua`
  reports a blocking dead shrub as `"dead shrub at x,y"`.
* `designate_gather` refuses an all-dead box as a precondition
  *before* marking (nothing written), naming the species; a mixed
  box proceeds, and a timed-out gather names how many of the marked
  shrubs were dead. A missing `dead` flag (old probe) reads as live
  — fail open, never block a gather on missing data.
* `_derive_gather_box` counts dead shrubs in no pool, so the
  derived gather box anchors on live shrubs only.
* `_site_fix_hint` treats a dead shrub like a sapling: the site
  cannot be cleared, so the hint says to pick a different site
  instead of sending the model to gather it.

Residual (open, 2026-12-05; re-measured 2026-12-07): 4 live
shrubs out of 2,070 never produced a job in the sweep and still
failed a 30 s re-trial ((39,48,65), (106,68,65), (171,176,65),
(173,179,65)); 6 more live shrubs that failed the sweep produced
jobs on re-trial, so live-shrub sterility is at least partly
transient. No rule for those four is known yet — they are not
dead, not one species, and not one growth-timing pattern.
Re-measurement on the closest available save
(gen2-region7-00332-0-00334-07-15 — the 336-09-04 save is not
on the VM): a whole-field re-sweep found 0 residuals out of
1,584 live shrubs; (39,48,65) and (106,68,65) hold no plant at
all, and (171,176,65) CRANBERRY and (173,179,65) CELERY are
fertile at normal latency (jobs in one ~3 s burst, 309–312
ticks — indistinguishable from same-species controls, and from
each other on every readable feature: tile, growth timings,
water, traffic). No stable sterile class was found, so no new
rule was added and the gather timeout was left alone — the
current behaviour (treat residuals as unknown) stands. See
`proof/live-shrub-sterility-residual/PROOF.md`.

### A consumed mark with no job is a failure, not a harvest

The game can clear a plant designation without creating a job and
without gathering anything: scratch-proved 2026-12-05, dead
STRING_BEAN (41,44,65) had its mark consumed at ~59s with no
GatherPlants job appearing, the shrub still standing unmarked — and
the action reported ok=True "1 plant(s) already gathered/felled".
That reading is wrong (nothing was gathered) and it told the planner
the work was done. The mark path now reports that outcome as
`mark_consumed` (ok=False): the designation was consumed without a
job, the plant(s) are still standing unmarked — or, for dead shrubs,
rotted away (the same (41,44) shrub despawned after its mark was
consumed, so a dead shrub vanishing mid-wait reads as rot, not a
harvest). A vanished LIVE plant still reads as harvested. The
outcome only fires once it is settled: nothing this action newly
marked remains marked, or (shrubs only) only dead shrubs remain
marked — dead shrubs can never yield a job, so their marks pending
does not hold the wait open. While live marks are still pending the
wait continues, so a dead shrub rotting early in a mixed box cannot
cut off a live job that is still to spawn.

### Stale building occupancy

Deconstructing a building does not clear its tiles' `occupancy`
"building" flag (it reads `2` where free tiles read `0`), and
`dfhack.buildings.constructBuilding` (via
`Buildings::checkFreeTiles`) refuses such tiles. The first
`probe_site.lua` did not check occupancy, so it reported a
deconstructed workshop's site (85,85) as free while placement failed
with "cannot place at this position". The probe now reports
`occupancy.building != 0` as a problem (the field is numeric, not
boolean — test `~= 0`, not `== true`). The live test's deconstruction
helper clears the flag on the footprint after the building vanishes,
so sites stay reusable. The wagon's old site (95,95) had the same
stale flag and was cleared the same way.

### RFR unpause flake

`SetPauseState(False)` failed to stick twice in a row after a reload
(raising a verification failure), then worked again after a Space
keypress and has worked since (3/3 retries). Cause unknown, possibly
a transient post-load state. The action layer already handles it
honestly: `set_paused` raises a verification failure and the action
reports it rather than hanging. Do not add retries around it.

Correction 2026-12-02: the flake is NOT bounded at two — a later
live observation (live fort, 2026-12-01) was three Space-fallback
firings in a row, after which the loop recovered on its own. Those
firings were on an action's `set_paused` path (send_space=True), so
they never reached the LP-17 stuck-unpause counter, which counts
only refusals on the daemon's tick-end unpause path.

## How the daemon will call `act()` (phase 4)

* Call `act(client, name, **kwargs)` once per decision; read
  `ok`/`before`/`after`/`reason`/`detail` from the returned dict.
* On `error_kind == "transport"`, re-read state with `observe.collect`
  before deciding anything — the outcome is unknown.
* On `error_kind == "timeout"`, the mutation may have taken effect;
  re-read state (e.g. check whether the job/building appeared) before
  retrying.
* `detail["remaining_jobs"]` on a chop/gather unmark lists jobs the
  game left behind; the daemon must treat a stale FellTree job as
  permanent (see above) and must not re-mark a tree whose stale job
  would be taken by a dwarf if the tree is reachable.
* `detail["job_evidence"]` on a mark carries the job(s) the game
  spawned (fresh ids only — a pre-existing job at the tile does not
  count).
* The game is left paused by every action that unpauses (construction,
  job spawn/removal waits) — the pause state is restored even on
  failure. The daemon must not assume the game is running after an
  action.

## Files

* `src/dfagent_harness/actions.py` — `ActionResult`, `act()`, the
  seven actions, pause helpers, Lua plumbing.
* `src/dfagent_harness/lua/act_*.lua`, `probe_*.lua` — the helpers.
  `des_tile()` is duplicated in `act_plants.lua`/`probe_plants.lua`
  (keep in sync).
* `scripts/dfh-act.py` — CLI (`dig`, `chop`, `gather`,
  `order-create`, `order-remove`, `build`, `labor`).
* `tests/test_actions.py` — 26 unit tests (FakeClient/FakeGame
  simulating the game at the transport level, including deferred job
  removal on ticks and the sapling exclusion).
* `tests/test_actions_live.py` — 8 live tests on Athelunol, all
  cleaning up after themselves (the build test deconstructs the wagon
  first as one-time setup — all embark wood is trapped inside it —
  and deconstructs the workshop afterwards).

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

### Snapshot: no action section; the catalog carries it

Actions reach the model through the catalog, not through the
snapshot. There is no per-tick action section, because the action
set does not change tick to tick. The catalog (GET /v1/catalog,
live today) is self-describing and built from live-verified
runtime enums, so the model sees what the harness can actually
do, never a capability the harness does not have. The per-tick
snapshot carries the suggestion (one action, with parameters and
a one-line why) and the action results from the last tick; the
catalog carries the full set.

**Token cost.** At 7 dwarves and at 50 dwarves alike, the action
layer costs 0 tokens in the snapshot: there is no action section
to render. The catalog is delivered once per session and on
query, not per tick, so its per-tick cost is 0. The one-time size
of the catalog text is UNVERIFIED: it has not been measured
against the accountant. It does not grow with population,
because the action set does not grow with the fort.

### Query route: GET /v1/catalog (live), POST /v1/actions/ (live)

GET /v1/catalog returns the action catalog: each action with its
parameters, its preconditions, and its result shape. POST
/v1/actions/ executes one action and returns its result, with
the postcondition read-back where the action has one. The
catalog is the route the model asks when it needs to know what
it can do; the snapshot's suggestion names the action to
consider, never the whole catalog.

### Briefing: none from this layer

Actions do not brief. A failed action is failure feedback in the
snapshot (THREATS, ATTENTION, and FAILURE FEEDBACK are never
cut), not a briefing. A briefing is for something the model
needs to understand right now; a failed action is something the
model already knows it tried.

### Opportunities: none from this layer

Actions are tools, not opportunities. The opportunities section
carries facts about the fort the model can act on, each with a
query route. An action listed as an opportunity would be the
harness suggesting its own tool, which is the suggestion's job,
once per tick, not the opportunities' job.

### What the system deliberately does NOT push, and why

- **The Lua internals.** The model never sees the Lua helpers,
  the DFHack calls, or the raw struct writes. It sees the action
  name, its parameters, and its result. The internals are
  harness implementation, not something the model decides.
- **The full catalog per tick.** The catalog is delivered once
  per session and on query. Pushing it every tick would be a
  dump of a document that does not change.
- **Unverified actions.** An action the harness cannot verify
  live is not in the catalog. The catalog is built from
  live-verified runtime enums; a capability the harness does
  not have is never presented as available.
- **Raw error text.** Errors are typed (the error model in §Error
  model): a failure names what failed and why in plain words,
  with the precondition that was not met. Raw DFHack error text
  is never pushed; it is logged, not presented.
