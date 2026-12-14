# Farming

How the harness grows crops — and, more importantly, how it refuses
to plant the wrong crop in the wrong place. A crop in the wrong place
is a failure the harness must **prevent**, not just report (Mikey,
2026-11-26).

> The system around planting — crop strategy, seed management,
> sizing, irrigation, fertilizer, harvest handling, the
> farm-to-kitchen/still chain, labor, scaling, and failure modes —
> is in `docs/FARMING_PLAN.md`. This file is the mechanics
> reference; the plan is the design record.

## The rules (wiki "Farming", verified live 2026-11-27)

- A farm plot grows **one kind of plant per season**; the crop is
  chosen per season. Seeds are required — one seed per tile.
- **Above-ground crops** need a sunlit plot (Light, "above ground");
  **subterranean crops** need a dark plot ("below ground"). What
  matters is Light vs Dark, not Inside/Outside: land ever exposed
  to sunlight is permanently "above ground".
- A plot with **mixed Light and Dark tiles may show plants as
  "available" when only a fraction are valid** — it will never be
  fully planted. The harness refuses a mixed plot and tells the
  model to rebuild it wholly one way or the other. An underground
  plot exposed to sunlight will never grow underground plants again.
- Plots need **soil or muddied stone**. Farm tiles in soil layers
  (except cavern parts) are **"poor" — yields reduced 75%**;
  muddied stone in any stone layer is NOT poor. The harness notes
  poor soil in the result; it does not refuse it (a poor harvest
  beats no harvest).
- Planting needs the Farming (Fields) labor / Planter skill.
- Fertilizer is potash, floor(plot_size/4)+1 per plot (verified
  live: a 3x3 plot has max_fertilization 3; set_fertilize,
  R2-21 remainder).
- Plump helmets are the beginning cave crop (any season, quick).
  Rope reed and longland grass grow on swampy ground.
  (Strawberry has no plant raw in DF 0.47.05 — verified live
  2026-12-04 — so it is not a crop the fort can plant.)

## What the harness verifies before planting

`set_farm_crop` (actions.py) checks, in order, and refuses with the
cause and the fix:

1. The plot exists, is a FarmPlot, and is built.
2. The crop is a known plant raw (`probe_crop.lua` — index,
   depth_min/max, growdur, seasons, BIOME_* flags, current season).
   There is no `biome`/`seasons`/`underground_depth` field on the
   raw; seasons and biomes are flags, depth is
   `underground_depth_min`/`underground_depth_max`, growdur is in
   units of 100 ticks (300 = 25 days).
3. The crop grows in the season (plump helmets: any season; cave
   wheat: summer/autumn only).
4. The crop can ripen in the days left: a 42-day crop with fewer
   than 42 days left in the season is refused, with the days named
   (FARMING_PLAN.md Phase 1, 2026-12-04 — the game shows such crops
   in red; the harness does the arithmetic itself from the live
   clock). A crop set for a season other than the current one has
   the whole 84 days ahead of it.
5. Light: all-light for an above-ground crop (depth 0–0), all-dark
   for a subterranean crop (depth min ≥ 1). Mixed light is refused.
6. Biome, for above-ground crops only: every tile's biome
   (map-block designation, `biome_type` enum, 51 values) must be one
   the crop grows in. The mapping is positional and name-exact:
   plant flag `BIOME_<NAME>` ↔ biome_type `<NAME>` (verified live:
   tile biome 4 = SWAMP_TEMPERATE_SALTWATER; rope reed carries
   `BIOME_SWAMP_TEMPERATE_SALTWATER`). Subterranean crops skip
   this: underground tiles carry the surface biome above them
   (MOUNTAIN), not the subterranean biome — the wiki's rule for them
   is just "underground plot + soil/mud".
7. Seeds (`probe_seeds.lua` — per plant raw, split in-play vs
   in-wagon; trader-held excluded): 1 per tile. Zero seeds is a
   refusal (have 0, need N). A partial count plants that many tiles
   and says so — it does not refuse. Seeds still in the wagon are
   named in the result (deconstruct the wagon so planters can reach
   them).

The write itself is verified by read-back (`act_farm_crop.lua`
writes `plant_id[season]` — 0-based, -1 = fallow — and reads it
back; the write is only trusted when the read-back matches).
Planting is verified by the task, and only by a plant OBJECT:
after the PlantSeeds jobs finish, the task reads the plot rect
back (`probe_farm_plants.lua`, `world.plants.all`) and reports
success only when a plant of the crop species exists on a plot
tile that was not there before the crop was set (farm-plant-
guard, 2026-12-05). Jobs appearing proves the crop is plantable
here (seeds reachable, a planter exists); jobs finishing proves
only that the dwarves worked them — it is not proof a plant
grew, and the task fails honestly when none did.

## Irrigation (verified live 2026-12-14, R2-21)

Stone floor is muddied by bucket brigade: the `irrigate`
action puts a 1x1 pond zone (pit_pond + `pit_flags.is_pond`)
over the open tile above one target tile at a time; dwarves
claim FillPond, fetch a bucket from an active water_source
zone, and pour. The pour lands at 1/7, spreads, and
evaporates, leaving mud. Facts that cost live time to learn:

- A pond zone on the floor itself cancels FillPond
  ("Inappropriate building") — it must sit over open space
  above the target (channel the level above; a dug room up
  there keeps the farm room dark).
- Without an active water_source zone over real water,
  FillPond is never claimed (4500 ticks unclaimed; claimed
  within ~200 ticks of the zone existing). The water source
  sits on the water tiles themselves, not the bank.
- A multi-tile pond zone pours wherever the dwarf's edge is:
  a 3x3 zone muddied 6/9 tiles in ~27000 ticks and never
  reached the south row. One tile at a time is the route.
- **Mud is readable**: `block_square_event_material_spatterst`
  with mat_type 12, mat_index -1, amount per tile in 25-unit
  dustings (first pour 25, repeated pours to 150). The
  designation struct has no mud flag — the spatter event is
  the read (probe_irrigation.lua; probe_site.lua's farm
  summary carries mud_tiles).
- Deepest water under a live brigade was 2/7; the action
  aborts and removes the pond zone at 3/7 anywhere in or
  around the rect, and always removes the zone when a tile
  muddies, on timeout, and on error — nothing is left
  pouring unattended.

## Digging the underground room (verified live 2026-11-27)

A down-stair does **not** create an up-stair in the solid tile
below it — verified live (the tile stayed SOIL WALL after the
down-stair was dug). Wiki "Stairs": "Up stairs need to be built
below down stairs." The sequence is:

1. `dig_to_completion` mode `down-stair` on the surface floor.
2. `dig_to_completion` mode `up-stair` on the tile directly below
   (the miner stands on the down-stair above and carves it).
3. `dig_to_completion` mode `dig` for the room — in strips
   flanking the stair column, because the site check needs an open
   tile **beside** the box at the same level, and the stair landing
   only counts when it is outside the box.

The room floor is the dug-out soil at that level — dark, on soil,
ready for a plot. `build_farm_plot` there takes `farm=True` on its
site probe, so the build result carries the soil/light/biome
summary; `find_sites` takes `z_levels` to search a dug level
(e.g. `surface_z - 1`).

## The pieces

- `set_farm_crop` action (actions.py) — the verified setter.
- `build_farm_plot` — builds the plot; its result detail carries
  the `farm` summary (soil/light/biome) from the site probe.
- `farm` task (daemon.py, `POST /v1/tasks/farm`) — self-contained:
  finds a built plot, takes the season plan's crop for it
  (farm_plan.py — staple first, industrial second when the
  workshop exists, variety third, dye last; never without seeds
  or days left to ripen), sets it, waits (bounded) for PlantSeeds
  jobs to appear and finish, then verifies a plant OBJECT of the
  crop species grew on a plot tile before reporting success — and
  fails honestly when none did (farm-plant-guard, 2026-12-05).
  The finish wait also has stall detection: a PlantSeeds job set
  unchanged for 240 s is stuck (F2 — its seed is off its tile),
  so the stuck jobs are suspended (never removed) and the task
  fails with the diagnosis instead of burning the whole wait.
  Accepts `building_id` / `plant` / `season`
  overrides; the action still enforces the rules, so a wrong
  override is refused.
- Suggestion (assembler.py) — when no farm plot exists and seeds
  exist (`category_stacks.SEEDS`, the raw game-category count,
  which includes seeds still in the wagon), and nothing more
  urgent fired, suggest building a plot (naming the `farm_site`
  coordinate when known) and then running the farm task.
- Catalog (catalog.py) — `set_farm_crop` entry; `build_farm_plot`
  constraints carry the soil/light/biome rules and the poor-soil
  note.
- Tests: `tests/test_farming.py` (offline, 23 tests — the refusal
  matrix plus the days-left check), `tests/test_farm_plan.py`
  (offline, 25 tests — the season plan rules), `tests/test_tasks.py::TestFarmTaskOffline` (the task's
  choice logic), `tests/test_assembler.py::TestSuggest` (the
  suggestion), `tests/test_farming_live.py` (live, against the
  scratch fort on RPC 5001 — refusals + the write + read-back).

## Live verification (scratch DF, region5 fort, 2026-11-27)

- Surface plot #1 at (90,90,50), 3x3, soil, sunlit, biome
  SWAMP_TEMPERATE_SALTWATER: plump helmet refused (sunlit), cave
  wheat refused (does not grow in spring — summer/autumn only),
  rope reed refused (no seeds on hand: have 0, need 1 per tile).
- Underground room dug at z=49 (down-stair + up-stair + two room
  strips), plot #2 built at (82,82,49), plump helmet set for
  spring — read back as plant_id [171,-1,-1,-1], which is the
  buggy index (171 = WALNUT; see the root-cause note below — the
  spring crop that actually grew was set by a path that wrote the
  correct 172). **Planting is NOT verified — see the Correction
  below (2026-12-05 VERIFY-FAILED).** Do not claim planting works
  end to end until a seed is consumed and a plant grows on a plot
  tile in a controlled test. The farm task now enforces that bar
  itself: it fails honestly when no plant object appears
  (farm-plant-guard, 2026-12-05).

## Correction (2026-12-05): the spring success does not reproduce

The "Proven end to end (spring)" claim below is WITHDRAWN. A
controlled replay on the SAME plot/season/planter as the recorded
11-27 spring success (region5 save `region5-00239-01-08`, plot #5
(82,85,49), Melbil 8173) completed 12 PlantSeeds jobs with
`plants=[]` in all 159 samples over 48,881 ticks, and a fresh-plot
discriminator in summer completed 8 more jobs with no plants on
either plot — 42 controlled PlantSeeds jobs across 2 forts, 2
seasons, 3 crops, 6 plots, zero plants ever grew. The 11-27
spring harvest (9 plump helmet PLANT items on the plot tiles)
happened, but the fixed action does not reproduce it: the break
is downstream of the completed jobs, in the game's
plant-creation step (job 166's `job_items` fetched the right
seed, index 172 = MUSHROOM_HELMET_PLUMP — the write is correct).
The earlier "verified live" claims rest on jobs-completed, not
plants; do not re-cite them as plant proof. A second failure mode
was found in the same replay (F2): a PlantSeeds job's work phase
requires its seed to be ON the job tile — job 179 stuck 500+ s
with the seed on the adjacent tile, and completed ~15 s after the
seed was teleported onto the tile (diagnostic surgery, scratch
only). The farm task's finish wait now detects that stall and
suspends the stuck job instead of hanging. The root-cause hunt ran 2026-12-05 — see §Root-cause hunt below.

## Root-cause hunt (2026-12-05): the job completes, the seed is never planted

Autopsy on the same save/plot/planter (region5-00239-01-08, plot #5,
spring, Melbil 8173 / Etur 4981), 1–2 s polling with one Lua probe
per poll: 13 PlantSeeds jobs (1104–1112, 1338/1339, 1389/1390), all
with correct job_items (SEEDS, mat 422/172), all vanished silently —
no "cancels Plant Seeds" announcement on any of them — and zero
plants in the rect in every poll, zero plants on the whole z=49
level, zero plump-helmet PLANT items anywhere, no HarvestPlants job
for the rect. Job 1104 traced end to end: Melbil fetched seed 3794,
carried it to the tile, stood on the tile ~33 s, job vanished, seed
left on the job tile held by the plot (in_building, BUILDING_HOLDER
5), no plant.

A plant created directly on a plot tile via Lua (df.plant, material
172, grow_counter 0, is_shrub false, at (84,85,49)) persists and
grows (grow_counter 0 → 3426 over the watches; a wild-shrub control
advances at the same rate) — the tile, the plot, and the game's
plant processing all accept plants. That test proves only the
wild-shrub mechanic, not the farm path: REA shows the farm path
never creates a `df.plant` at all (see below) — it grows the seed
item in the plot's `contained_items` into a food item. The failure
is in the game's PlantSeeds job-completion step: the job runs, the
seed ends up on the tile held by the plot, and the completion's
registration of the seed never happens (its pos-setting step would
have moved the seed to the job tile (82,85,49); the seed stayed at
the building center (83,86,49)).

Seeds left on the plot vanish irregularly afterwards (9 of 11
tracked seeds gone by tick 94274, 2 still sitting there 38,000+
ticks after their jobs) and new seeds appear on the plot tiles (25
→ 56 plump seeds over the watches), consistent with starving
dwarves eating and dropping seeds — but no eat was caught
item-by-item, so the vanish mechanism is unproven (vermin is the
other candidate). The earlier growdur-timing reading (seeds
vanishing ~30,000 ticks after their job) does not hold: seed 3853
survived past 38,000 ticks — which also proves it was never in the
plot's `contained_items`, since germination takes 30,000 ticks.

What is still needed: whether the completion was never reached or
reached with an empty job-items vector (see the REA section below).
Two routes: (a) a UI-built plot / UI-set crop struct diff against
the constructBuilding + plant_id-write path (needs the
keystroke-rule decision — UI keystrokes for game actions are
Mikey's call); (b) REA on the PlantSeeds completion code — done,
see below; what it leaves open is a live trace of one job's items
vector and the plot's `contained_items` from claim to vanish.
No harness-side input is wrong by any observable measure (job,
seed, crop index, plot struct, tile state), so no harness fix is
available until one of those routes names the missing state.

### REA (binary) findings, track `farm-plantseeds-rea` (2026-12-05)

Read against the Linux 0.47.05 binary (`Dwarf_Fortress`, sha256
`d02eb658…767ed37e`, objdump `.text` + REA/Ghidra; Ghidra full
analysis completed ~14:24 PT, snapshot at
`scratch/rea/df47.snapshot.json` in the track worktree, and an MCP
session is running decompiles — the completion function below was
found by objdump recon, not from the Ghidra output).
All addresses are binary virtual addresses.

**Creation side is fully correct — the game builds exactly the job
the hunt observed.** `df.job` is 0x130 bytes, no vtable (the
constructor at `0xd25e80` never writes one, so completion is a free
function switching on job_type, not virtual). Layout: `+0x00` int32
id (from global `job_next_id` at `0x1a1f120`), `+0x08/+0x10`
intrusive list links (world job list, head `0x1aca728`),
`+0x14` u16 job_type (93 = PlantSeeds, 94 = HarvestPlants,
89 = Destroy Building, 190 = Fertilize Field — proven by the
job-name switch at `0xd27300`, jump table `0x15c2be0`),
`+0x1c/+0x1e/+0x20` pos x/y/z (init −30000), `+0x30` u16,
`+0x34` int32, `+0x50` a std::string. The farm-plot update
(`building_farmplotst` vtable `0x14c1f70`, slot 32 = `0x4cb960`)
creates PlantSeeds jobs with `+0x30` = plant_raw+0x1ae (seed
mat_type, 422) and `+0x34` = plant_raw+0x1c8 (seed mat_index =
plant index, 172), pos = the tile, a `BUILDING_HOLDER` ref, and
job_items built by `0xd2ba80` (PlantSeeds case `0xd2c318`): one
item, type 52 (SEEDS), mat_type = job+0x30, mat_index = job+0x34,
qty 1. That is exactly what the hunt saw on all 13 jobs.

**The stale-job deletion in the update does NOT explain the
vanishings.** The update deletes a PlantSeeds job when
`job+0x34 != plant_id[cur_season]` (`plant_id` int16[4] at
plot+0x160, `cur_season` = signed byte at `0x1d35270`, confirmed
against DFHack's linux64 symbols). The hunt fort was in Spring
(season 0), `plant_id[0] = 172 = job+0x34`, and every vanish tick
window fell inside Spring — the delete cannot fire. (If a later
watch ever spans a season boundary with `plant_id[new season] =
-1`, this delete is the silent remover to check first.)

**The farm path never uses `df.plant` (vegst) at all — it grows
seed items.** The update's germinate loop (every 100 ticks:
`cur_year_tick % 100 == 0`) iterates the plot's
`contained_items` (building+0x140, vector of `buildingitemst` =
{item, use_mode}), requires the item's `in_building` flag
(+0x10 bit 0x20), and for SEEDS items (type 52) increments the
seed's grow counter (`item_seedsst` +0xb4) by 1; when it reaches
plant_raw+0x108 (growdur — 300 for plump helmet, i.e. 30,000
ticks) and the season check `0xa663e0` and can-grow check
`0x1126180` pass, it creates an `item_plantst` food item
(vtable `0x15b0e30`, type 53, mat from plant_raw+0x1a8/+0x1bc)
and adds it to the building via `0x4b50a0`. The earlier draft of
this section said the loop iterated a world vector of plant-like
objects — corrected: the world vectors (`world+0x14528`,
`+0x14b28`, `+0x14120`) are only read by the seed-availability
count that gates new job creation, and their exact identity
(`world.items.all` / `world.items.other[N]` vs a plant handler)
is still unpinned. The hunt looked for vegst plants — the wrong
object; the real observables are seed germinate counters
advancing and food items appearing.

**The PlantSeeds completion is found: branch at `0xdb673f`.**
It lives in the unit job-processing mega-function (0xd9c870–
0xdbxxxx region), reached from the job_type dispatch at
`0xdadc11` (`cmp $0x5d,%ax; je 0xdb673f`), gated by the job's
completion timer (`job+0x24 == 0`; nonzero timer just decrements
it at `0xdafea0` and returns). For each job_item_ref in
`job->items` (`+0x68/+0x70`), it: (1) scans the plot's
`contained_items` for the seed and, if found, flips that
entry's use_mode (`+0x08`) to PERM (2); (2) sets the seed's pos
to the job pos (`job+0x1c/+0x1e/+0x20`) and sets its
`in_building` flag (`+0x10` bit 0x20); (3) calls item vfunc slot
78 (a no-op for seeds); (4) rolls the planting skill (skill 22,
`0x16`, via `mt_trandom` `0x10342b0`) and stores the result in
the seed's `planting_skill` (`item_seedsst` +0xb8, via vfunc
slot 71 = `0xce62b0`). It does NOT create a `df.plant` and does
NOT call `building::addItem` — it assumes the seed is already
registered in `contained_items` as a TEMP entry and only flips
it to PERM. (`building::addItem`, `0x4b50a0`, is the registrar:
creates the `BUILDING_HOLDER` general_ref, appends
`buildingitemst`{item, TEMP=0} to `contained_items`, and sets
the item's pos to the building's center (`centerx`/`centery`/
`z` at building+0x10/+0x1c/+0x20).)

**What the completion needs, and what the hunt proves missing.**
The completion needs, at timer expiry: (a) a non-empty
`job->items` vector holding a linked job_item_ref for the seed —
if the vector is empty it exits immediately (`0xdb6750`,
`js 0xdafdc5`) having done nothing, and the job is removed by
the epilogue with no error and no announcement; and (b) the seed
already present in the plot's `contained_items` (TEMP) for the
PERM flip — without it the seed never enters the germinate loop.
The hunt proves the completion's item-processing never ran on
seed 3794: its pos-setting step is unconditional for every job
item, and the seed ended at (83,86,49), the building center —
not the job tile (82,85,49) the completion would have written.
Its `in_building` flag and `BUILDING_HOLDER` ref came from the
fetch/claim phase, not the completion (the completion creates no
general_ref). Seed 3853's survival for 38,000+ ticks with no
germination further proves at least that seed was never in
`contained_items` (germination takes 30,000 ticks). What remains
unknown, and static analysis alone cannot distinguish: whether
the job's items vector was empty when the timer expired, or the
job was removed by another path before ever reaching the
dispatch — the hunt never polled the job's items-vector contents
at vanish time. No harness-side input is wrong by any observable
measure (the harness only writes `plant_id[season]`; jobs, items
and `contained_items` are all game-managed), so there is still no
harness fix to write. Next step for a successor: a live trace of
one PlantSeeds job's items vector and the plot's
`contained_items` from claim to vanish (or the Ghidra decompile
of `0x4cb960` / the mega-function, in the track worktree at
`scratch/rea/NOTES.md` and `scratch/rea/mcp/`).

## Live investigation: why PlantSeeds jobs often do nothing (2026-11-27)

**Claimed proven end to end (spring) — withdrawn 2026-12-05,
see the Correction above:** plot #2's spring plump helmet crop
grew and was harvested — 9 plump helmet PLANT items (type PLANT,
token STRUCTURAL) sat on the plot tiles afterwards. That harvest
happened, but the controlled replay does not reproduce it (42
jobs, 0 plants), so the mechanism below is the 11-27 reading,
not a standing proof — the game step that creates the plant
after a completed job is the open root-cause question.

**ROOT CAUSE (found 2026-11-27, fixed): the crop index was off by
one.** `probe_crop.lua` computed `index = i - 1` on the `ipairs`
index, on the wrong assumption that `ipairs` over a DFHack vector
is 1-based. It is 0-based — verified live: `ipairs` gives 172 for
MUSHROOM_HELMET_PLUMP, the same as `raws[172]`; `raws[171]` is
WALNUT. So every crop set through `set_farm_crop` wrote the plant
one earlier in the raw list than intended: plump helmet -> WALNUT
(a tree, never farm-plantable), pig tail -> plump helmet, cave
wheat -> pig tail. That one bug explains all three symptoms:
- Autumn/winter 0 PlantSeeds jobs: the plots' autumn/winter slots
  held 171 (WALNUT), which the game cannot plant, so it correctly
  created no jobs. (Plot #3's autumn slot held 173 = pig tail, a
  real crop, but there were 0 pig tail seeds on hand, so no jobs
  there either — also correct.)
- Summer "wrong seeds": the game planted exactly what was stored.
  Plot #3 was set to cave wheat but stored 173 (pig tail), so it
  fetched pig tail seeds; plot #2 was set to pig tail but stored
  172 (plump helmet), so it fetched plump helmet seeds. The fetch
  was never wrong — the stored crop was.
- The spring success predates the bug: the spring crop must have
  been set by a path that wrote the correct index (172) before
  `set_farm_crop`'s off-by-one was in play; the spring slot reads
  171 today because it was later overwritten through the buggy
  action. (The doc's earlier spring read-back `[171,-1,-1,-1]` is
  the buggy value, not the value that grew.)
The fix is `index = i` in `probe_crop.lua`, pinned by
`TestProbeCropIndex` and by the live test asserting 172. The
`last_season` gate theory is dead twice over: `last_season` is
`fertilize_attempt_season` (fertilizer, not planting), and the
farmplot struct (df-structures `df.building.xml`) has no planting
gate field at all — only `plant_id[4]`, `material_amount`,
`farm_flags.seasonal_fertilize`, `last_season`,
`current/max_fertilization`, `terrain_purge_timer` (trample_count).
The tiles were also ruled out: all plots are 9/9 FurrowedSoil,
dark/subterranean, stage 3. The 26 plump helmet seeds are in one
BOX (#2878) on the ground at (94,92,50), reachable, not forbidden.
Both planters (Melbil 8173, Etur 4981) are idle with PLANT labor.

**What the game does (verified live):**
- PlantSeeds jobs are created SLOWLY / periodically (first job
  ~110 s after a crop is set in one long watch). Short watches
  (20 s) see nothing — that is not evidence of failure. The farm
  task's wait must be LONG (minutes), and must not fail fast.
- jobs.lua reports `worker=None` even for a CLAIMED PlantSeeds
  job (Melbil's own record showed job=PlantSeeds while the jobs
  list showed worker=None). Read the UNIT's current_job to know
  who is working, never the job's worker_id.
- A dwarf doing PlantSeeds goes to the tile, stands ~10 s, leaves.
- Resetting a plot's `last_season` to force re-processing did NOT
  produce jobs in 600 s. Flipping `in_building` + a
  BUILDING_HOLDER ref on the cave wheat seeds did NOT make them
  fetchable (a farm plot is not a valid seed holder).
- A food stockpile accepting seeds (built via
  `dfhack.buildings.constructBuilding{type=Stockpile,
  abstract=true}` + `flags.food=true` + resizing
  `settings.food.seeds` to the plant-raw count (224) and setting
  bits + `checkBuildingsNow()`) DOES get the seed bags hauled in
  (5/6 bags within minutes).

**Verification of the fix (closed 2026-12-05 — VERIFY-FAILED):**
plot #5's winter crop, plot #2's autumn crop and plot #3's
autumn crop were re-set through the fixed action (plant_index
172, 172, 174 — read back and correct). The controlled test the
paragraph above was waiting on ran 2026-12-05 and failed: 42
PlantSeeds jobs, zero plants (see the Correction above). Do not
claim planting works end to end for the fixed action.
- Embark seeds: 30 seed items, 5 each of dimple cup, pig tail,
  quarry bush, plump helmet, sweet pod, cave wheat — all in seed
  bags inside the wagon (holder building type 32 = Wagon). Four
  more plump helmet seeds appeared later on the ground at
  (97,96,50) — dwarves ate helmets, producing seeds.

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

This doc is the farming mechanics reference: the rules, what the
harness verifies before planting, and what it cannot verify. The
presentation of farming to the model lives in FARMING_PLAN.md
§19 (Model presentation): the Farm snapshot section, the
GET /v1/farm query route, the briefings, and the opportunities.
This section states what this doc adds to that presentation and
what it deliberately does not push.

### Snapshot: the rules, not the numbers

Nothing in this doc enters the snapshot directly. The snapshot's
Farm section (FARMING_PLAN.md §19.1) carries plots, seeds,
planters, and harvest, in counts. This doc's rules shape what
that section may claim: a crop is named only when `set_farm_crop`
verified the write by read-back; a season is named only when the
crop grows in it; a plot is named only when its soil, light, and
biome were read. What the harness cannot verify (§What the
harness cannot verify) is never presented as known: the section
names the gap instead of guessing.

**Token cost.** At 7 dwarves and at 50 dwarves alike, this doc
costs 0 tokens in the snapshot on its own: its content is
carried by the Farm section in FARMING_PLAN.md, whose cost is
stated there. The rules add no text of their own at any
population.

### Query route: GET /v1/farm (UNVERIFIED — unbuilt,
audited 2026-12-14 proof/r2-21-yield), via
FARMING_PLAN.md

The farm query route is specified in FARMING_PLAN.md §19.2. This
doc's verification rules are what the route's answers must
respect: per-plot crop, season, and fertilization state only as
verified; mud state from the material-spatter read
(mat_type 12 amount, verified live 2026-12-14), never
guessed.

### Briefing: none from this layer

This doc does not brief. The farm briefings (first seeds with no
plot; harvest ready) are specified in FARMING_PLAN.md §19.3 and
fired by briefings.py. A rule is not a briefing: the model is
never briefed about a farming rule, only about a farming event.

### Opportunities: none from this layer

This doc does not suggest. The farm opportunities (at most 3,
facts plus a query route) are specified in FARMING_PLAN.md
§19.4. A rule never becomes an opportunities entry.

### What the system deliberately does NOT push, and why

- **The refusal matrix as a dump.** The full refusal matrix
  for `set_farm_crop` (wrong crop, wrong season, mixed light,
  wrong biome, zero seeds) is behind the query route and the
  action's precondition failure. The snapshot says a crop was
  refused and why, in one line. The matrix is there when the
  model asks why a planting failed.
- **Unverifiable claims.** What the harness cannot verify (§What
  the harness cannot verify) is never pushed as fact. The
  presentation names the gap. A guess presented as a fact is
  the error this doc exists to prevent.
- **The investigation as advice.** The live investigation (§Live
  investigation: why PlantSeeds jobs often do nothing) is a
  record of what was learned, not advice to the model. The
  model sees the farm state; the investigation is harness
  history.
