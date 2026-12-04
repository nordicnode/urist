# INTEGRATION-R2-20 — industries

Track: R2-20, branch `track/r2-20-industries-design`. Status: DESIGN
ONLY (2026-12-04) — no harness code changed by this track; the
implementation track is briefed by this file. Worktree root
already holds `INTEGRATION.md` (R2-1's note), so this is a
separate file — same precedent as R2-4, R2-5, R2-8, R2-15, R2-16,
R2-17, R2-18.

## What the system is

Industries are the production chains that turn raw map, farm,
and animal inputs into finished goods — deliberately, on the
model's decision, instead of stumbled into. The depth lives in
the per-industry docs (`docs/METALWORKING.md`,
`docs/GLASSMAKING.md`, `docs/CERAMICS.md`, `docs/SOAP_MAKING.md`,
`docs/WOODWORKING.md`, `docs/BONE_CARVING.md`,
`docs/LEATHERWORKING.md`, `docs/GEMCUTTING.md`,
`docs/MILLING_AND_PRESSING.md`, `docs/CLOTHING.md`); this file
is the integration spec — what the harness observes, what
actions it offers, what the planner does — and it does NOT
re-derive their mechanics. Where those docs disagree with the
live 0.47.05-r8 game or with the current code, the live reading
wins; the known stale spots are listed under "Findings".

The chains, each with its live-verified job shape (probed
2026-12-04 on scratch, RPC 5006 — see "What the live probe
settled"; job_type ids are the live runtime values, reaction
indices are `df.reaction.find(i)` positions over the 449
reactions):

- **Metals.** Smelter (Furnace, `Smelter` = 1) smelts ore
  (`SmeltOre` 90), melts loot (`MeltMetalObject` 91), makes
  coke (`LIGNITE_TO_COKE` 69, `BITUMINOUS_COAL_TO_COKE` 68)
  and alloys (CustomReaction 211; `BRONZE_MAKING` 72/73,
  `BRASS_MAKING` 70/71, `BILLON_MAKING` 76/77, `STEEL_MAKING`
  84 via `PIG_IRON_MAKING` 83, `ELECTRUM_MAKING` 74,
  `ROSE_GOLD_MAKING` 88, `BLACK_BRONZE_MAKING` 86,
  `BISMUTH_BRONZE_MAKING` 89, `STERLING_SILVER_MAKING` 87,
  pewters 78/80/82, `NICKEL_SILVER_MAKING` 85,
  `ADAMANTINE_WAFERS` 90). Forge (`MetalsmithsForge` = 5)
  forges weapons (`MakeWeapon` 97), armor (`MakeArmor` 101),
  anvils (`ForgeAnvil` 98), furniture / blocks / mechanisms
  (`ConstructMechanisms` 141, `ConstructBlocks` 81), crafts
  and chains. Fuel: 1 charcoal/coke per job (wiki); magma
  variants (`MagmaSmelter` 4, `MagmaForge` 6) burn none.
  Labors: `SMELT` 45, `FORGE_WEAPON` 46, `FORGE_ARMOR` 47,
  `FORGE_FURNITURE` 48, `METAL_CRAFT` 49. There is NO
  `FURNACE_OPERATOR` labor in r8 — the smelter labor is
  SMELT (the wiki's "Furnace Operator" is the skill name,
  not a labor).
- **Fuel.** Wood furnace (Furnace, `WoodFurnace` = 0) makes
  charcoal (`MakeCharcoal` 186, 1 log) and ash (`MakeAsh`
  187, 1 log). Labor `BURN_WOOD` 64. The charcoal bootstrap
  is the whole metal/glass/ceramic economy: no fuel, no
  smelting, no glass, no kiln work except by magma.
- **Glass.** Glass furnace (Furnace, `GlassFurnace` = 2)
  collects sand (`CollectSand` 22, needs a sand zone +
  empty bags) and makes raw glass (`MakeRawGlass` 82),
  then glass goods (`MakeGoblet` 123, `MakeFlask` 122,
  `MakeWindow` 129, `CutGlass` 86, `MakeTrapComponent`
  142). Grades are green / clear / crystal (clear needs
  pearlash, crystal needs pearlash + rock crystal — wiki).
  Labor `GLASSMAKER` 55. Magma variant `MagmaGlassFurnace`
  = 5.
- **Ceramics.** Kiln (Furnace, `Kiln` = 3) collects clay
  (`CollectClay` 219, needs a clay zone) and fires wares
  (CustomReaction: `MAKE_CLAY_JUG` 30, `MAKE_CLAY_BRICKS`
  31, `MAKE_CLAY_STATUE` 32, `MAKE_LARGE_CLAY_POT` 33,
  `MAKE_CLAY_CRAFTS` 34, `MAKE_CLAY_HIVE` — index
  unverified, see below) and glazes them (`GLAZE_JUG` 35,
  `GLAZE_STATUE` 36, `GLAZE_LARGE_POT` 37, `GLAZE_CRAFT`
  38). The same kiln makes plaster powder
  (`MAKE_PLASTER_POWDER` 27, hospital), quicklime
  (`MAKE_QUICKLIME` 48), milk of lime (`MAKE_MILK_OF_LIME`
  49), parchment (`MAKE_PARCHMENT` 50), and pearlash
  (`MAKE_PEARLASH` 26, the glass crossover). Labors:
  `POTTERY` 68, `GLAZING` 69. There is NO `POTTER` labor in
  r8. Magma variant `MagmaKiln` = 6.
- **Soap.** Ashery (Workshop, `Ashery` = 20) makes lye
  (`MakeLye` 188, 1 ash bar + 1 empty bucket) and potash
  (`MakePotashFromLye` 189, `MakePotashFromAsh` 191).
  Labors `LYE_MAKING` 62, `POTASH_MAKING` 61. Soap
  maker's workshop (Custom — see the Custom gap below)
  makes soap (CustomReaction: `MAKE_SOAP_FROM_TALLOW` 24,
  `MAKE_SOAP_FROM_OIL` 25; 150 lye + 150 tallow/oil per bar
  (wiki — game units, not items). Tallow comes from rendering fat (`RENDER_FAT`
  23, AUTOMATIC flag — whether the game auto-schedules it
  is UNVERIFIED); oil from pressing (`PRESS_OIL` 39,
  `PRESS_OIL_FRUIT` 40) at the screw press (Custom).
  Labor `SOAP_MAKER` 31.
- **Wood.** Carpenter's workshop (exists) + wood furnace
  (above) + bowyer (`Bowyers` = 7, exists in catalog).
  Carpenter reactions: 23 `MAKE WOODEN *` reactions in
  the raws; JOB_SPECS covers 9 (bed/table/chair/door/
  barrel/bucket/bin/chest/cabinet) — casket, hatch cover,
  grate, bookcase, pedestal, display case, stepladder,
  splint, crutch, shield, buckler, training weapons are
  the same mechanism, still missing. Hardcoded carpenter
  jobs: `MakeCage` 120, `MakeChain` 121, `MakeAnimalTrap`
  126, `MakePipeSection` 195, `ConstructBlocks` 81.
  Labor `CARPENTER` 11, `WOODCUTTER` is `CUTWOOD` 10.
- **Bone / stone / shell crafts.** Craftsdwarf's workshop
  (`Craftsdwarfs` = 3, exists in catalog). Jobs:
  `MakeCrafts` 83 (material via `job_items_alternatives`
  — the bare-job defect is proven: a bare MakeCrafts
  vanishes producing nothing, 2026-12-04), the figurine
  jobs `MakeFigurine` 232, `MakeAmulet` 233, `MakeScepter`
  234, `MakeCrown` 235, `MakeRing` 236, `MakeEarring` 237,
  `MakeBracelet` 238, `MakeGem` 239, `MakeAmmo` 131 (bone
  bolts — there is NO `MakeBoneBolt` job type in r8),
  `MakeTotem` 130, `MakeTrapComponent` 142. Labors:
  `BONE_CARVE` 54, `STONE_CRAFT` 53, `WOOD_CRAFT` 52.
  There is NO `BONECARVER` / `STONECRAFT` labor in r8 —
  the enum names are `BONE_CARVE` / `STONE_CRAFT`.
- **Leather.** Tanner (`Tanners` = 12, R2-19) tans hides
  (`TAN_A_HIDE` 22, CustomReaction). Leather works
  (`Leatherworks` = 11, R2-19) makes bags, backpacks,
  quivers, waterskins, armor, shields, crafts. Labor
  `LEATHER` 27, `TANNER` 28. Raw hides are CORPSEPIECE
  items (uncounted today — see the read-back spec).
- **Gems.** Jeweler's workshop (`Jewelers` = 4, exists in
  catalog). Jobs: `CutGems` 85 (there is NO `CutGem` in
  r8 — the name is `CutGems`), `CutGlass` 86,
  `EncrustWithGems` 87, `EncrustWithGlass` 88. Labors:
  `CUT_GEM` 50, `ENCRUST_GEM` 51. There is NO `GEM_CUTTER`
  / `GEM_SETTER` labor in r8.
- **Milling / pressing.** Quern (`Quern` = 17) and
  millstone (`Millstone` = 22) — R2-19 builds, from
  furniture items, not raw material. Jobs: `MillPlants`
  107 (the plant choice is the open problem — R2-19:
  a PLANT job_item fetched a non-millable plant and
  vanished), `MILL_SEEDS_NUTS_TO_PASTE` 29
  (CustomReaction), `ProcessPlants` 111. Screw press
  (Custom) presses oil / honeycomb / paper
  (`PRESS_OIL` 39, `PRESS_OIL_FRUIT` 40,
  `PRESS_HONEYCOMB` 42, `PRESS_PLANT_PAPER` — index
  unverified). Labor `MILLER` 34, `PRESSING` 70. There
  is NO `PRESSER` labor in r8.

## Boundary with R2-19 clothing (explicit — do NOT re-scope it)

R2-19 (merged 282f3ce) owns the clothing chain end to end:
the loom / clothier / tanner / leatherworks / dyer /
farmers / quern / millstone builds, the weave + garment
jobs (`weave_cloth`, `make_shoes` / `make_shirt` /
`make_trousers` / `make_gloves` / `make_helm`), the
coverage floor (population + population//5 per slot), the
`clothing` snapshot section, the four attention kinds, the
planner §4c rules, and `GET /v1/clothing`. R2-20 does not
touch any of that. The overlap points, and who owns what:

- **Tanner build** — R2-19's. **Tanning the job**
  (`TAN_A_HIDE` 22) — R2-20 owns the JOB_SPEC, because
  leatherworking is an R2-20 chain and R2-19 left Tan
  without one; R2-20 also owns counting raw hides
  (CORPSEPIECE), which R2-19 could not count either.
- **Leatherworks build** — R2-19's. **Leather goods**
  (bags, backpacks, quivers, waterskins, armor, shields,
  crafts) — R2-20 owns the jobs + the leather floor.
- **Loom / weave** — R2-19's, for clothing. R2-20 reads
  cloth/thread stocks and owns only the BAG-supply rule
  for sand collection (bags are the glass chain's hidden
  dependency): how many empty bags exist, where they come
  from (clothier / leatherworks / trade) — never cloth
  production itself.
- **Dyer** — R2-19's, including its broken build (places
  stage 0, job unclaimed; root cause unknown). R2-20 does
  not touch dye or dyeing.
- **Farmers workshop / quern / millstone builds** —
  R2-19's. **Milling and pressing jobs** — R2-20's
  (`MillPlants`, `MILL_SEEDS_NUTS_TO_PASTE`, `PRESS_OIL`,
  `PRESS_HONEYCOMB`), because milling/pressing is an
  R2-20 chain feeding soap oil and paste.
- **Thread / cloth / leather / dye headlines** — R2-19's
  (`thread_units`, `cloth_units`, `leather_units`,
  `dye_units`, `garments{}`). R2-20 reads them, never
  re-adds them.

## Boundary with the other tracks (what R2-20 does NOT own)

- **R2-21 farming** owns crop choice and the season plan
  (pig tail thread, sweet pod syrup/oil, quarry bush
  leaves, dimple cup dye). R2-20 consumes the outputs and
  never re-decides what to plant.
- **Military** owns uniform tiers, weapon damage types,
  and the ammunition pipeline (MILITARY.md §5/§9). The
  forge serves those numbers; it does not re-decide them.
  Bone bolts feed the marksdwarf kit the military sizes.
- **Trading** owns the buy/sell lists (steel, flux, an
  anvil are the named buys). R2-20 feeds live numbers into
  them (ore on the map, flux in stock, anvil owned) and
  never maintains its own list. The never-sell list's
  "last anvil" gets its first real read here
  (`anvil_units`).
- **Traps** own trap placement and loadouts. The forge
  makes trap components (`MakeTrapComponent` 142); the
  trap plan decides where they go.
- **Hospital** owns plaster use (CERAMICS.md §8). The
  kiln makes plaster powder; the hospital decides when a
  cast is needed.
- **R2-17 moods** own strange-mood handling and the
  workshop claim. Industry workshops are claimable, and
  the mood reserve for bones/gems (BONE_CARVING.md §2.9,
  GEMCUTTING.md §2.8) is a reserve the industry planner
  must respect — the reserve rule itself stays with the
  moods/gem/bone docs, R2-20 only reads it.
- **R2-14 flood / R2-15 burrows / R2-18 engraving** —
  no overlap. Engraving (`designate_engrave`) and gem
  setting (`EncrustWithGems`) are different verbs on
  different objects; do not conflate them.
- **R2-16 justice** — no overlap, except that chains for
  restraints are forge goods (`MakeChain` 121) and the
  justice doc's restraint probe may use the R2-20 chain
  read-back. The restraint probe itself stays R2-16's.

## What the harness has today (verified against code at a472afd)

Read from the code 2026-12-04, not from the per-industry
docs' §9 snapshots (several of those were written
2026-11-27 against a four-workshop catalog — see
"Findings" for what they get wrong now).

- **Workshop builds.** `WORKSHOP_CATALOG` (actions.py)
  has 20 kinds: carpenter, mason, still, kitchen,
  craftsdwarf, jeweler, forge, magmaforge, loom, farmers,
  glassfurnace, butcher, tanner, bowyer, mechanic,
  clothier, leatherworks, dyer, quern, millstone.
  `act_build.lua` does the type-aware subtype lookup
  (`df.furnace_type` for Furnaces — landed R2-17). MISSING
  from the catalog: smelter, wood furnace, kiln, magma
  smelter, magma glass furnace, magma kiln, ashery, soap
  maker's workshop, screw press. The forge entry exists
  but its two-material build (fire-safe material + anvil)
  has no code path for the second material and has never
  been built by the harness — see the forge gap below.
- **Jobs.** `JOB_SPECS` has brew, brew_fruit, cook,
  make_bed/table/chair/door/barrel/bucket/bin/chest/
  cabinet, make_slab, engrave_slab, make_craft (with
  `job_items_alternatives`), pull_lever, weave_cloth,
  make_shoes/shirt/trousers/gloves/helm,
  construct_quern/millstone/mechanisms. MISSING: every
  industry job in the chain table above except the
  carpenter nine, the garment six, and make_craft.
  `queue_job` already drives both shapes it needs:
  CustomReaction jobs (211, by reaction code) and plain
  jobs with `job_items` (slab precedent). `manager_order_
  create` exists and takes a `df.job_type` name directly
  — the fallback route for a plain job whose items the
  game fills in (cook works this way; whether it works
  for SmeltOre is UNVERIFIED).
- **Stocks.** `stocks.lua` counts `by_type` for every
  item type in play and `by_material` for every item
  type (the old "only ten types" limit is gone —
  `add_mat` runs on every IN_PLAY item). Headlines exist
  for drink, food, wood, stone, cloth, thread, leather,
  dye, quern/millstone furniture, garments by slot,
  `metal_bar_units`/`metal_bar_stacks` (undifferentiated
  BAR total), barrels/empty barrels, bins, buckets, seeds.
  MISSING as headlines: fuel (charcoal vs coke vs
  pearlash — all inside the BAR total), ore, sand bags,
  raw glass, clay, soap, lye, tallow, bone, rough/cut
  gems, anvil. `stone_units` counts BOULDER + ROUGH +
  BLOCKS together, so rough gems and ore boulders hide
  inside it (R2-17's note stands).
- **Buildings read-back.** `buildings.lua` iterates all
  buildings but reads `subtype` ONLY for Workshops —
  a Furnace reads back with no subtype, so the harness
  cannot tell a smelter from a kiln in the observe state
  today. Custom workshops have no subtype read at all.
- **Labor.** `labor_toggle` enables any `df.unit_labor`
  by name with read-back. No industry labor floors exist
  in LABOR.md and the planner assigns no industry labor
  except WEAVER/CLOTHESMAKER wants (R2-19 §4c).
- **Planner.** `planner.decide` §4 production rules cover
  carpenter / kitchen / still / loom / clothier / weave /
  shoes / beds. Nothing emits a smelt, charcoal, glass,
  kiln, soap, bone, gem, mill, or press step. The
  planner's metalworking deferral ("deferred for lack of
  ore and forge inputs") is honest and stays until the
  inputs exist.
- **Daemon tasks.** `TASK_DEFS` has brew, cook, make_bed,
  make_barrel, gather, farm, plus R2-19's garment tasks
  and construct_quern/millstone/mechanisms. No industry
  task exists. `create_stockpile` exists (categories incl.
  wood/stone/bars); `create_zone` exists with a `sand`
  kind (verified live on civzone #9, 2026-11-26) and a
  `clay` kind in `ZONE_KINDS`.
- **Survey.** `survey.py` finds mineral bodies and
  measures the nearest of each kind, but reports them as
  "mineral vein (unidentified)" — it cannot name the ore.
  It counts soil tiles by z-level and cannot say whether
  a z-level's soil is sand, clay, or loam.
- **Docs.** The per-industry docs are the mechanics
  reference (see "Findings" for their stale spots).
  `docs/ADVANCED_MECHANICS.md` has no industries section.

## What the harness must observe

### INDUSTRIES_READBACK_SPEC (the probes the implementation track lands)

One stocks extension (`lua/stocks.lua` headlines — no new
section) plus one buildings extension (`lua/buildings.lua`
Furnace subtype), in the pattern of R2-19's headlines. What
it reads (all fields are counts the game already exposes;
the tokens that identify each material are the UNVERIFIED
half — see the open list):

- `fuel_units` / `fuel_by_kind`: charcoal vs coke, split
  out of the BAR total by `by_material` token. The tokens
  themselves are UNVERIFIED (no charcoal, coke, or pearlash
  bar existed on the clean base to read them off — the
  implementation track reads them off a fort that has them,
  or off the inorganic raws, and records the exact token
  strings).
- `ore_units` / `ore_by_kind`: BOULDER items whose material
  is an ore (hematite / magnetite / limonite / native copper
  / galena / tetrahedrite / cassiterite / sphalerite /
  lignite / bituminous coal / flux stone), split from
  `stone_units` by `by_material` token. The token rule is
  UNVERIFIED until the first ore boulder is read live.
- `anvil_units`: ANVIL items (1 on the clean base — the
  only industry headline already provable from `by_type`).
- `sand_bags` / `empty_bags`: BOX items holding sand vs
  empty (how to tell a sand bag from an empty bag in the
  collect is UNVERIFIED — a bag's contents are not an item
  count; the candidate read is the bag's contained items).
- `raw_glass_units`: ROUGH items with a glass material
  (green / clear / crystal split by token — UNVERIFIED).
- `clay_units`: clay collected (item form UNVERIFIED —
  clay arrives as a boulder-like item; the read is the
  `CollectClay` product's item type, to be named live).
- `soap_units` / `lye_units` / `tallow_units` / `ash_units`
  / `potash_units` / `pearlash_units`: soap is a BAR item
  (token UNVERIFIED); lye lives in buckets as LIQUID_MISC
  (counting it needs the bucket-contents read —
  UNVERIFIED); tallow is a GLOB item; ash / potash /
  pearlash are BAR items (tokens UNVERIFIED).
- `bone_units`: CORPSEPIECE items (bones, skulls, shells,
  horns, teeth, ivory — split by token where the token
  exists; the clean base had REMAINS 82 and no CORPSEPIECE
  row at all, so the split is UNVERIFIED).
- `rough_gem_units` / `cut_gem_units`: ROUGH (non-glass)
  vs SMALLGEM, split by token (the 127 gems are verified
  from the raws in GEMCUTTING.md §2.2; the token split is
  UNVERIFIED live).
- `hide_units`: CORPSEPIECE items that are raw hides
  (R2-19: "raw hides are CORPSEPIECE" — the hide-vs-bone
  split inside CORPSEPIECE is UNVERIFIED).
- Furnace subtype in the buildings section: read
  `df.furnace_type` for `Furnace` buildings exactly as the
  Workshop branch reads `df.workshop_type` today. A
  smelter, kiln, and glass furnace must read back as
  different subtypes, or the planner cannot tell which
  furnace it has.
- Custom workshop identity: a Custom-subtype building's
  def code (`SOAP_MAKER` / `SCREW_PRESS`) read back —
  the route is UNVERIFIED (see the Custom gap).
- Survey extension: ore identity per mineral vein (the
  survey's "unidentified" must become a named ore — the
  read is the vein's material, and whether DFHack exposes
  it is UNVERIFIED) and a sand/clay tile read (the tile
  material for soil tiles — a tiletype-name scan does NOT
  distinguish them, proven live: 65 Soil tiles, 0
  Sand/Clay names in the sampled outdoor area).

### What the harness must NOT assume it can read

- No melt designation exists as an item flag the harness
  writes — "mark for melting" is a UI stockpile/job
  action (MELT_DESIGNATION_PROBE below). Until it lands,
  goblinite melting is a named gap, not a feature.
- No sand/clay quantity in stocks until the collection
  jobs run — the map read (survey) and the stock read
  (bags) are different numbers and must never be merged.
- No lye count from `by_type` alone — lye is a liquid in
  a bucket, not a counted item type; any lye headline
  that just counts LIQUID_MISC items is wrong until the
  bucket-contents read lands.
- No fuel number from the BAR total — charcoal, coke,
  pearlash, soap, and metal bars are all BAR items; the
  undifferentiated total is not fuel.
- No ore number from `stone_units` — BOULDER + ROUGH +
  BLOCKS are counted together; ore is a subset, never the
  total.

## What the module does

`src/dfagent_harness/industries.py` — pure logic over the
observe state (zero harness imports), in the pattern of
`moods.py` / `burrows.py` / `clothing.py`:

- `chain_status(state)` — per chain (metal / fuel / glass /
  ceramics / soap / wood / bone / leather / gems / milling):
  workshop present (by subtype, from the buildings read),
  inputs on hand (from the new headlines), missing piece
  named, and whether the chain can run at all. Unknown is
  `None` with a reason, never 0.
- `fuel_have_need(stocks, jobs)` — charcoal + coke on hand
  against the fuel the queued smelt/forge/glass/kiln jobs
  need (1 per job, wiki). A smelt queued with 0 fuel is a
  refusal with the reason, never a silent queue.
- `ore_have_need(stocks, ...)` — ore by kind against the
  next alloy / bar goal; flux stone counted separately
  (steel needs it; the steel rule refuses without flux
  named, it does not substitute).
- `alloy_have_need(stocks, alloy)` — per alloy reaction:
  the two inputs (ore or bars) with have/need, from the
  reaction's reagents as recorded in the module (from the
  raws, not guessed — the `_2` reactions are the
  bar-from-bars variants, the plain ones the ore variants;
  the exact reagent lists are read off
  `raw/objects/reaction_smelter.txt` by the implementation
  track and pinned in the module with their source).
- `soap_ledger(stocks)` — the SOAP_MAKING.md §6 ledger:
  lye on hand, tallow/oil on hand, ash on hand, and the
  bars each supports; the lye-vs-potash allocation rule
  (potash takes lye only when soap is covered — §7).
- `wood_ledger(stocks)` — the WOODWORKING.md §6 ledger:
  logs on hand, the charcoal / bed / barrel / craft claims
  on them, and days-remaining at the observed burn rate.
- `bone_reserve(stocks, ...)` — the bone ledger with the
  mood reserve held back (BONE_CARVING.md §5.1); the
  reserve is a number from the moods module, never a
  constant invented here.
- `gem_floor(stocks, ...)` — rough gems by value tier with
  the mood reserve held back (GEMCUTTING.md §2.8); cut
  gems are not re-cut, set gems are not re-set.
- `industries_snapshot_lines(state, *, limit=3)` — capped
  lines, exceptions only, 0 lines when every chain that
  can run is running and nothing is short.
- `industry_event(prev, curr, *, tick=None)` — a
  `{"kind": "industry_shortage", ...}` record when a
  running chain's input hits zero (fuel out, ore out,
  lye out), edge-triggered, not per tick.

## What actions it must offer the model

### Catalog additions (WORKSHOP_CATALOG + materials.py)

| kind | type / subtype (live) | build material (live) |
|---|---|---|
| `smelter` | Furnace / Smelter (1) | fire-safe stone — UNVERIFIED which stones count; see the fire-safe gap |
| `woodfurnace` | Furnace / WoodFurnace (0) | WOOD (log) — placement proven, construction NOT (reachability gap) |
| `kiln` | Furnace / Kiln (3) | fire-safe stone — same gap as the smelter |
| `magmasmelter` | Furnace / MagmaSmelter (4) | stone only (magma-safe) — UNVERIFIED live |
| `magmaglassfurnace` | Furnace / MagmaGlassFurnace (5) | stone only — UNVERIFIED live |
| `magmakiln` | Furnace / MagmaKiln (6) | stone only — UNVERIFIED live |
| `ashery` | Workshop / Ashery (20) | BLOCKS, not logs — proven live ("Needs oaken blocks") |
| `soapmaker` | Workshop / Custom (`SOAP_MAKER`) | UNVERIFIED — Custom route unproven |
| `screwpress` | Workshop / Custom (`SCREW_PRESS`) | UNVERIFIED — Custom route unproven; also needs 2 mechanisms (TRAPPARTS) |

The forge entry already exists; its build is NOT proven.
The forge needs two things — a fire-safe building material
AND an anvil — and no code path supplies the second one.
The implementation track proves the forge build live (anvil
in stock: 1 on the clean base) before the planner ever
emits it, and records whether `constructBuilding` takes
the anvil from stock by itself or the action must name it.

### JOB_SPECS additions

Plain jobs (job_type, live id — `reaction_name: None`,
with `job_items` proven live per job; a bare plain job is
NOT shippable — the slab precedent: bare ConstructSlab /
EngraveSlab jobs ran their timer and vanished producing
nothing, 2026-12-04):

- `smelt_ore` (SmeltOre 90), `melt_object`
  (MeltMetalObject 91), `make_charcoal` (MakeCharcoal 186),
  `make_ash` (MakeAsh 187), `make_lye` (MakeLye 188),
  `make_potash_lye` (MakePotashFromLye 189),
  `make_potash_ash` (MakePotashFromAsh 191),
  `collect_sand` (CollectSand 22), `collect_clay`
  (CollectClay 219), `make_raw_glass` (MakeRawGlass 82),
  `cut_gems` (CutGems 85), `cut_glass` (CutGlass 86),
  `encrust_gems` (EncrustWithGems 87),
  `encrust_glass` (EncrustWithGlass 88),
  `make_weapon` (MakeWeapon 97), `make_armor` (MakeArmor
  101), `forge_anvil` (ForgeAnvil 98),
  `make_trap_component` (MakeTrapComponent 142),
  `construct_mechanisms` (already in JOB_SPECS via R2-19),
  `make_blocks` (ConstructBlocks 81), `make_ammo`
  (MakeAmmo 131), `make_totem` (MakeTotem 130),
  `mill_plants` (MillPlants 107), `process_plants`
  (ProcessPlants 111), `spin_thread` (SpinThread 215),
  `shear_creature` (ShearCreature 214).

Reaction jobs (CustomReaction 211, by code — the reaction
mechanism is already proven by brew / carpenter jobs):

- Alloys + coke: `LIGNITE_TO_COKE` 69,
  `BITUMINOUS_COAL_TO_COKE` 68, `BRONZE_MAKING` 72,
  `BRASS_MAKING` 70, `BILLON_MAKING` 76,
  `STEEL_MAKING` 84, `PIG_IRON_MAKING` 83,
  `ELECTRUM_MAKING` 74, `ROSE_GOLD_MAKING` 88,
  `BLACK_BRONZE_MAKING` 86, `BISMUTH_BRONZE_MAKING` 89,
  `STERLING_SILVER_MAKING` 87, pewters 78/80/82,
  `NICKEL_SILVER_MAKING` 85, `ADAMANTINE_WAFERS` 90.
  (The `_2` variants are the bar-from-bars forms; the
  implementation track records which variant each
  JOB_SPEC names and why — do not ship both unnamed.)
- Soap / ashery / kiln: `MAKE_SOAP_FROM_TALLOW` 24,
  `MAKE_SOAP_FROM_OIL` 25, `MAKE_PEARLASH` 26,
  `MAKE_PLASTER_POWDER` 27, `MAKE_QUICKLIME` 48,
  `MAKE_MILK_OF_LIME` 49, `MAKE_PARCHMENT` 50,
  `MAKE_CLAY_JUG` 30, `MAKE_CLAY_BRICKS` 31,
  `MAKE_CLAY_STATUE` 32, `MAKE_LARGE_CLAY_POT` 33,
  `MAKE_CLAY_CRAFTS` 34, `GLAZE_JUG` 35,
  `GLAZE_STATUE` 36, `GLAZE_LARGE_POT` 37,
  `GLAZE_CRAFT` 38, `TAN_A_HIDE` 22, `RENDER_FAT` 23,
  `PRESS_OIL` 39, `PRESS_OIL_FRUIT` 40,
  `PRESS_HONEYCOMB` 42, `MILL_SEEDS_NUTS_TO_PASTE` 29,
  `PROCESS_PLANT_TO_BAG` 47.
- Carpenter fourteen (same mechanism, 1 log each):
  casket, hatch cover, grate, bookcase, pedestal, display
  case, stepladder, splint, crutch, shield, buckler,
  training axe / short sword / spear (reaction codes in
  `raw/objects/reaction_other.txt` / `reaction_adv_
  carpenter.txt` — read them off the raws, do not guess
  the `MAKE WOODEN *` spellings).
- Bone figurine reactions (`CARVE_BONE_AMULET` etc. in
  the raws) vs the hardcoded figurine jobs 232–239:
  the implementation track settles which route the game
  actually uses for a bone figurine and ships one, not
  both — the raws and the enum disagree in shape here
  and the live job is the arbiter.

### The material-reachability rule (the probe-3/4 finding)

`probe_material.lua`'s "accessible" (not in a building,
not in a job) is NOT a sufficient precondition for a
build. Proven live on the clean base: seven furnace /
workshop placements with the probe's pick all cancelled
with "Needs pecan/oaken/ashen item" while the fort held
123 logs — 53 pecan, 23 oak, 3 ash — and a carpenter
reaction job in the same window completed using one of
the 3 ash logs sitting on the carpenter's own tile.
The outdoor logs sit 20–30 tiles out on dry ground and
are never fetched for construction; the clean base has
ZERO stockpiles, so nothing ever hauls them in. The
implementation track MUST land a reachability-aware
material pick before any industry build is listed as
proven — candidates, in order: (a) a wood/stone
stockpile near the fort + a hauling wait, then retry
(the `create_stockpile` route already exists);
(b) picking the material with stock nearest the site
instead of most numerous overall; (c) a direct
pathability probe. Until one of those lands and the
builds re-prove, every industry build in this doc is
UNVERIFIED, including the wood furnace — placement
succeeding is not construction succeeding.

### What the implementation track does NOT ship

- NO melt-designation action until MELT_DESIGNATION_PROBE
  lands. No item gets marked for melting by guessing a
  flag.
- NO magma-variant build until a magma source is
  observed on a scratch fort (depth-to-magma read from
  the survey is not a magma workshop).
- NO glass-grade selection until GLASS_GRADE_PROBE lands
  (which job material fields select green / clear /
  crystal). The planner queues raw glass only, never a
  named grade it cannot express.
- NO alloy choice the model cannot express: the planner
  queues a named reaction (e.g. bronze-from-ore), never
  "make bronze somehow".
- NO UI-keystroke route for anything. Sand/clay zone
  creation goes through `create_zone`; slaughter /
  butchering (the tallow/hide supply) has no harness
  route today and stays out — the soap/leather chains
  start from hides/fat already in stock or traded, and
  the missing slaughter route is named as a gap, not
  worked around with keystrokes.
- NO appointment / manager / noble action. Manager
  orders (`manager_order_create`) are the fallback job
  route only, and only for job types the manager is
  proven to dispatch without an appointed manager
  (UNVERIFIED per job — cook is proven, the rest are
  not).

## Planner rules (minimal, R2-20 scope)

1. Fuel first: no smelt / forge / glass / kiln step is
   emitted while `fuel_units` is 0. The first production
   rule in a fuel-less fort is charcoal (wood furnace
   build -> `make_charcoal`), never a smelt.
2. Ore before smelter: no smelter build while no ore is
   observed (survey mineral vein or ore in stocks) and
   none is on the trade buy list with a caravan coming.
   A smelter with no ore is clutter.
3. One chain at a time at the bootstrap: wood furnace,
   then smelter, then forge — in that order, one build
   per tick (the R2-19 one-build-per-tick gate shape).
   Kiln / glass furnace / ashery wait for fuel to exist.
4. Alloy choice is a decision owed to the model when two
   alloys compete for the same ore (e.g. tetrahedrite ->
   copper bars + silver vs billon); the planner names the
   have/need for each and never picks silently.
5. Steel is gated: no `STEEL_MAKING` step without flux
   stone observed and iron bars on hand; the refusal
   names the missing piece.
6. Soap is P2, never P1: soap serves the hospital and
   hygiene, not survival this tick. Lye is allocated to
   soap before potash (SOAP_MAKING.md §7); potash takes
   lye only when the soap floor is covered.
7. The bone / gem mood reserves are never consumed by a
   production step: `bone_reserve` / `gem_floor` hold
   them back, and a step that would breach the reserve
   returns `decision_owed: True` (the R2-17 `reserved`
   shape).
8. The planner never queues a job for a workshop that
   does not read back in the buildings section (with its
   subtype, once the Furnace read lands), and never
   re-queues a job the game cancelled for materials —
   a cancel is surfaced with the game's reason, and the
   rule that produced it is the thing that gets fixed.

## What the snapshot / attention carry

- The stocks headlines above (FAST section — the same
  collect that already runs every tick). No new observe
  section beyond the buildings subtype fix.
- `industries_snapshot_lines(state, limit=3)` in the
  snapshot: one line per short chain, capped at 3,
  exceptions only. No new snapshot section beyond the
  attention item + these lines (same pattern as R2-17's
  mood lines feeding attention).
- Attention items: `fuel_out` (P1 — a running chain
  with 0 fuel), `ore_out` (P2 — smelter idle for ore),
  `industry_blocked` (P2 — a build cancelled, with the
  game's reason), `soap_out` (P3), `alloy_choice` (P2,
  decision owed). Each carries its briefing
  (`briefings.py`: same what/matters/options/cost shape
  as `strange_mood`).
- Events: `industry_shortage` (warning), edge-triggered
  via the DiffDetector, same as moods.
- `GET /v1/industries` returning the module's
  `chain_status` output plus the headline numbers, in
  the `GET /v1/clothing` pattern (fresh paused collect,
  503 on failure/unavailable), with an OFFLINE test that
  hits it.
- The diary / fortress-history writer gets one line per
  first-of-chain completion (first charcoal, first bar,
  first steel, first soap) — the existing history shape;
  the implementation track wires it once the read-back
  exists.

## What the live probe settled (scratch fort, 2026-12-04)

Run on the region2 clean base, scratch DF RPC 5006,
display :93 (Xvfb PID 36901, DF PID 37050), save
`region2-00125-04-01` in `scratch/r2-20-industries/df/`
(main checkout). Probe scripts live in `scratch-tools/`
in this worktree (uncommitted, per the design-track
rule). The fort is left PAUSED at 125-05-19, drink 18,
7 citizens, 1 carpenter's workshop, 1 bed made — a used
scratch fort, not a clean base; restore from
`saves-clean/` if a clean base is wanted.

1. **The clean base's industry state.** 7 citizens,
   drink 38, food 32, wood 123, stone 0, metal bars 0,
   1 anvil in stock, 1 carpenter's workshop (#7,
   92–94/104–106/175). Thread 275 (270 of it unreachable
   cavern silk — the R2-19 reachability finding, same
   shape as the wood finding below). No ore, no fuel, no
   glass, no sand bags, no clay, no soap, no bones
   (REMAINS 82, CORPSEPIECE 0), no gems in stock.
   Zero stockpiles exist on the clean base.
2. **The enums.** `df.furnace_type`: WoodFurnace 0,
   Smelter 1, GlassFurnace 2, Kiln 3, MagmaSmelter 4,
   MagmaGlassFurnace 5, MagmaKiln 6, Custom 7.
   `df.workshop_type` 0–24 only (Carpenters 0 … Tool 24);
   there is NO `SoapMakers` / `SoapMaker` / `ScrewPress`
   entry — the soap shop and screw press are Custom
   workshops (`building_custom.txt`: `SOAP_MAKER`,
   `SCREW_PRESS`, DIM 3×3 / 1×1). `df.job_type` 0–240
   (237 types): the ids in the chain table above are the
   live values — including the corrections to guessed
   names: `CutGems` 85 (not `CutGem`), `MakeAmmo` 131
   (bone bolts — no `MakeBoneBolt`), `MakePotashFromLye`
   189 / `MakePotashFromAsh` 191 (no `MakePotash`),
   `ConstructBlocks` 81 (no `MakeBlock`), `Construct-
   Mechanisms` 141, figurine jobs 232–239. Labors by
   number: SMELT 45, FORGE_WEAPON 46, FORGE_ARMOR 47,
   FORGE_FURNITURE 48, METAL_CRAFT 49, CUT_GEM 50,
   ENCRUST_GEM 51, WOOD_CRAFT 52, STONE_CRAFT 53,
   BONE_CARVE 54, GLASSMAKER 55, POTASH_MAKING 61,
   LYE_MAKING 62, BURN_WOOD 64, SHEARER 66, SPINNER 67,
   POTTERY 68, GLAZING 69, PRESSING 70, SOAP_MAKER 31,
   LEATHER 27, TANNER 28, MILLER 34, MECHANIC 60, DYER
   63, WEAVER 32, CLOTHESMAKER 33. Names that do NOT
   exist in r8: FURNACE_OPERATOR, POTTER, BONECARVER,
   STONECRAFT, GEM_CUTTER, GEM_SETTER, LEATHERWORKER,
   PRESSER — any module or catalog row using them is
   wrong and must use the live names above.
3. **The reactions.** `df.reaction.find(i)` over 0–448
   returns exactly 449 reactions (materials.py's "449
   reactions, probed live 2026-11-27" re-confirmed). All
   industry codes in the chain table verified with their
   indices — including `TAN_A_HIDE` 22 (confirming
   CLOTHING.md §18 Q5), `BREW_DRINK_FROM_PLANT` 44/45,
   `RENDER_FAT` 23, `MAKE_SOAP_FROM_TALLOW` 24 /
   `MAKE_SOAP_FROM_OIL` 25, `MAKE_PEARLASH` 26,
   `MAKE_PLASTER_POWDER` 27, `MAKE_CLAY_*` 30–34,
   `GLAZE_*` 35–38, `PRESS_OIL` 39 / `PRESS_OIL_FRUIT`
   40, `LIGNITE_TO_COKE` 69 / `BITUMINOUS_COAL_TO_COKE`
   68, alloys 70–90. NOTE the access quirk:
   `df.global.world.raws.reactions` does NOT enumerate
   via `ipairs` (0 items) and `[0]` / `[1]` throw
   ("Cannot read field world_raws.T_reactions.0") — the
   integer `df.reaction.find(i)` route is the working
   enumeration, and any probe that iterates the vector
   directly will read an empty list. Same for
   `raws.buildings`. The on-disk raws
   (`raw/objects/reaction_*.txt`) agree with the live
   indices and are the citable source.
4. **Seven placements, seven cancels — the reachability
   finding.** Via the harness's own `act_build.lua` +
   `probe_material.lua` (mat_type 420): wood furnace,
   kiln (pecan 167), then wood furnace, ashery, smelter,
   glass furnace (oak 197), then wood furnace (ash 218)
   — every placement returned ok with a building id and
   stage 0, and every construction cancelled live:
   "Needs pecan wood item" ×2, "Needs oaken item" ×3,
   "Needs ashen item" ×1, "Needs oaken blocks" ×1
   (ashery — blocks, not logs). The game never refused a
   placement for fire-safety: a wooden smelter and a
   wooden kiln both placed fine, so the fire-safe rule is
   NOT enforced at placement (whether it fires at
   construction or as burning later is UNVERIFIED — no
   wood smelter ever got its material). The ashery's
   block demand is the one material rule this probe
   settled positively: an ashery build needs BLOCKS.
5. **The control that proves the mechanism is
   reachability, not the filter.** A `make_bed` queued
   through the harness's own `queue_job` at the existing
   carpenter completed (BED 0 → 1, wood 123 → 122,
   no cancel in the gamelog) using one of the 3 ash logs
   sitting on the carpenter's own tile (93,105,175).
   The outdoor logs — 53 pecan at z=177, 23 oak and the
   rest at x≥110/y≥110 on dry outdoor ground, flow 0,
   not in water, not forbidden, not in a job — are never
   fetched for construction. Only 3 of 124 logs sit
   inside the fort block, and all 3 are the carpenter's
   contained ash. The clean base has no stockpile to haul
   them in. `probe_material`'s "accessible" is therefore
   the wrong precondition for builds, and R2-17's glass-
   furnace failure ("Needs pecan wood item") and R2-19's
   loom failures ("Needs ashen item") are the same defect
   in three tracks, not three different bugs.
6. **The observe gaps, confirmed on the live collect.**
   The full `collect()` on the clean base returns state
   keys buildings / burrows / caravans / errors / items /
   jobs / kitchen / map / meta / reports / status / stocks
   / units — no industry section, no fuel/ore/glass/soap
   headline. `by_material` DOES break down every IN_PLAY
   item type (the 2026-11-27 "only ten types" limit is
   gone), so the fuel/ore splits are a headline +
   token-mapping job, not a new collect. `buildings.lua`
   reads subtype for Workshops only (code-read, plus the
   vanished furnaces never appeared in the section).
7. **Sand and clay are not in tiletype names.** A scan
   of x100–140, y100–140, z175/177 found 65 Soil tiles
   and 0 Sand / Clay / Loam / Silt / Peat tiletype names.
   The survey's "cannot identify sand" (GLASSMAKING.md
   §11.3) extends to tiletype names: the sand/clay read
   needs the tile material, not the tiletype.
8. **The vectors that throw.** DFHack r8 Lua vectors
   throw on out-of-bounds `[0]` instead of returning nil
   (the R2-16 finding, re-confirmed here on
   `raws.reactions[0]`), `#vec` does not work on these
   userdata vectors, and `ipairs` silently yields 0 on
   the raws vectors. Any implementation-track probe
   reading `raws.reactions`, `raws.buildings`, or a
   `.all` vector must guard with the length first and
   prefer `df.reaction.find(i)` / `ipairs` on the
   containers that support it.

## Still open (not this track — the implementation track inherits these)

- **REACHABILITY_PROBE** (the first job): the material
  pick that makes a wood furnace actually construct on
  the clean base — stockpile + hauling wait, nearest-
  species pick, or a pathability probe — then the
  builds above re-proven (wood furnace, kiln, smelter,
  glass furnace, ashery-with-blocks — plus the
  never-placed forge). Until
  this lands, NO industry build is proven, and the
  catalog additions above are unproven rows.
- **FUEL_TOKENS**: the exact `by_material` token strings
  for charcoal, coke, pearlash, soap, and metal bars,
  read off a fort that holds them. Until then no fuel
  headline can be written.
- **ORE_TOKENS**: the exact `by_material` token strings
  for ore boulders (hematite / magnetite / limonite /
  native copper / galena / tetrahedrite / cassiterite /
  sphalerite / lignite / bituminous coal / flux), read
  off the first mined ore. Until then no ore headline
  can be written, and the survey's "unidentified" stands.
- **SAND_READ**: the tile-material read that names a
  soil tile sand (candidates: the map block's tile
  material accessors, DFHack `prospect` output, or the
  embark `find` data) — proven by a sand zone placed on
  it and a `CollectSand` job returning a sand bag.
- **CLAY_READ**: the same read for clay, proven by a
  clay zone + `CollectClay` job.
- **SAND_BAG_COUNT**: how to tell a sand bag from an
  empty bag in the collect (bag contained-items read).
- **LYE_COUNT**: the bucket-contents read for lye
  (LIQUID_MISC in buckets) — a count that just counts
  LIQUID_MISC items is wrong.
- **CUSTOM_WORKSHOP_ROUTE**: the DFHack route to build
  a Custom-subtype workshop (`SOAP_MAKER`,
  `SCREW_PRESS`) — candidates: `constructBuilding` with
  a custom-type index, the `building_def` vector read,
  or the workshop plugin — proven by a soap maker /
  screw press placed through it and reading back in the
  buildings section with its def code.
- **FORGE_ANVIL_STEP**: whether `constructBuilding`
  takes the anvil from stock by itself, or the build
  action must name it as a second material. Proven by a
  forge built live with 1 anvil in stock (the clean base
  has one).
- **FIRESAFE_RULE**: which materials the game accepts
  for a smelter / kiln / glass furnace, and when it
  refuses (placement? construction? burning?). A wooden
  smelter places fine; the refusal, if any, is later.
  Proven by a stone smelter built and a wood smelter
  carried through construction, or by the game's
  material filter read.
- **PLAIN_JOB_ITEMS**: per plain job in the JOB_SPECS
  table, the `job_items` the game needs — proven live
  per job (the slab bar: queue, watch the product
  appear, read the job's items back). SmeltOre is first
  (ore + fuel attachment), then MakeCharcoal (1 log),
  MakeRawGlass (sand + fuel + pearlash for clear), and
  the forge jobs (bar + fuel).
- **GLASS_GRADE_PROBE**: which job material fields
  select green / clear / crystal glass on `MakeRawGlass`
  (or whether the grade is chosen by the furnace's
  material instead). Until it lands, the planner queues
  raw glass only.
- **MILL_PLANT_CHOICE**: which `job_items` make
  `MillPlants` mill the intended plant (R2-19: a PLANT
  item fetched a non-millable plant and vanished).
- **MELT_DESIGNATION_PROBE**: the route to mark an item
  for melting and read the melt fraction back.
- **MAGMA_PROBE**: a magma smelter / forge / kiln /
  glass furnace built and worked on a fort with observed
  magma — the magma variants are catalog rows only
  until then.
- **BONE_FIGURINE_ROUTE**: hardcoded figurine jobs
  232–239 vs `CARVE_BONE_*` reactions — which the game
  uses for a bone figurine, proven by one made live.
- **CARPENTER_FOURTEEN**: the 14 missing carpenter
  reactions' exact codes from the raws, each queued
  once live (1 log each, same mechanism as make_bed).
- **GEM_WINDOW_PROBE**: a glass window made and placed
  (`MakeWindow` 129 + the furniture route — there is no
  Window kind in FURNITURE_ITEMS today).

## Wiring points (coordinator / implementation track)

1. **Probe** (`lua/stocks.lua` headlines,
   `lua/buildings.lua` Furnace subtype): land
   INDUSTRIES_READBACK_SPEC; FUEL_TOKENS and ORE_TOKENS
   first, because every planner rule reads them.
   Register nothing new in SECTIONS — the headlines ride
   the existing stocks section; the Furnace subtype rides
   the existing buildings section.
2. **Module** (`industries.py`,
   `tests/test_industries.py`): pure logic, zero harness
   imports, malformed-input tests for the probe JSON (the
   AGENTS.md rule applies to the Lua consumer too).
   Fixtures are hand-built dicts in the observed shapes
   — no synthesised game structs exist. The alloy reagent
   lists are pinned from `raw/objects/reaction_smelter.
   txt` with their source, never guessed.
3. **Catalog + materials** (`actions.py`,
   `materials.py`): the catalog table above, one kind at
   a time, each proven by REACHABILITY_PROBE first; the
   ashery row carries BLOCKS, not WOOD/BOULDER; the forge
   row waits for FORGE_ANVIL_STEP. `JOB_SPECS` gains the
   plain + reaction jobs above, each with its live id /
   index and its proven `job_items`.
4. **Reachability first.** Before any other industry
   work, land the reachability-aware material pick and
   re-prove the builds. This is the same defect that
   has now bitten R2-17 (glass furnace), R2-19 (loom),
   and this track — fix it once, in `probe_material.lua`
   or the build path, not once per workshop.
5. **Events** (`events.DiffDetector`):
   `_diff_industry_shortage`, edge-triggered, with the
   `industry_shortage` kind; baseline at fort load fires
   nothing.
6. **Attention** (`attention.build_attention`): the five
   items in "Planner rules", with their briefings.
   `industries_snapshot_lines(state, limit=3)` feeds the
   snapshot; no new snapshot section.
7. **Briefings** (`briefings.py`): `fuel_out`, `ore_out`,
   `industry_blocked`, `soap_out`, `alloy_choice` — same
   what/matters/options/cost shape as `strange_mood`.
8. **Planner** (`planner.decide`): rules 1–8 above, in
   the production domain (§4, after the clothing §4c
   rules). Build steps are emitted only for workshops
   whose probe has landed; until then the planner
   surfaces the gap.
9. **Daemon** (`daemon.py`): TASK_DEFS gains the
   industry tasks (charcoal, smelt, forge, glass, kiln,
   soap, cut, mill) ONLY after their JOB_SPECS land;
   no task is listed before its job is proven.
10. **Server** (`server/routes_observe.py` +
    `handler.py`): `GET /v1/industries` in the
    `/v1/clothing` pattern, with an OFFLINE test that
    hits it.
11. **Docs**: `ADVANCED_MECHANICS.md` gains §9
    (industries), written as VERIFIED where this doc's
    live probe settled it and UNVERIFIED elsewhere — it
    does NOT copy the wiki's claims as verified.
    `docs/OBSERVE.md` gains the new headlines;
    `docs/ACTIONS.md` gains the new catalog rows and job
    specs. No README change (coordinator decides at the
    gate; the README is not a changelog).
12. **Catalog caps**: the compact-catalog caps are
    measurement pins (R2-18, R2-19). The next action
    added re-measures them — do not silently keep the
    cap (the tests say so in their comments).

## Live-proof bar (R2-20 closes when all of these hold)

1. A wood furnace builds and constructs on a scratch
   fort through `build_workshop` (REACHABILITY_PROBE),
   and `make_charcoal` completes in it (charcoal bar in
   stocks, `fuel_units` reads it). NOT proven by this
   track — open (seven cancels, zero constructions).
2. A smelter builds (fire-safe material) and `smelt_ore`
   completes on ore mined on the scratch fort
   (ORE_TOKENS read, bar in stocks). NOT proven — open.
3. A forge builds with an anvil (FORGE_ANVIL_STEP) and
   `make_weapon` completes in it. NOT proven — open.
4. A glass furnace builds, sand is collected
   (SAND_READ + a sand bag counted), and `make_raw_glass`
   completes (raw glass in stocks). NOT proven — open.
5. A kiln builds and a clay ware completes
   (CLAY_READ + a fired jug in stocks). NOT proven —
   open.
6. An ashery builds from blocks and `make_lye`
   completes (LYE_COUNT reads it), and a soap maker's
   workshop builds through the Custom route
   (CUSTOM_WORKSHOP_ROUTE) and `MAKE_SOAP_FROM_TALLOW`
   completes (soap bar in stocks). NOT proven — open.
7. `cut_gems` completes in a jeweler's workshop (rough
   gem in, cut gem in stocks) and `make_ammo` completes
   at a craftsdwarf's workshop (bone bolts in stocks).
   NOT proven — open.
8. The `industries` module, events, attention items,
   planner rules, and `GET /v1/industries` fire end to
   end on a scratch fort with a real chain running, and
   the offline suite + ruff are green. NOT proven — open
   (no code yet).

## Assumptions (challenge them)

- 1 fuel per smelt / forge / glass / kiln job, 1 log per
  charcoal / ash job, 150 lye + 150 tallow/oil per soap bar,
  1 log per carpenter item — all wiki arithmetic
  (Metal industry / Soap / Woodworking pages), not
  live-measured. The live bar for each is one job
  completing with the named inputs consumed.
- Coke yields (lignite 1 fuel in → 5 out, bituminous 1
  → 9) are wiki numbers; the live bar is one coke job
  completing with the named output count.
- The `_2` alloy reactions are the bar-from-bars
  variants and the plain ones the ore variants — read
  off the reaction file names, not the reagents; the
  implementation track reads the reagents and pins them.
- The ashery's "Needs oaken blocks" cancel means the
  build material is blocks — the alternative (the game
  demanding blocks only because the log pick was wrong)
  is not supported by the cancel text, but the
  implementation track re-proves it with a block in
  stock.
- `MAKE_CLAY_HIVE` and `PRESS_PLANT_PAPER` reaction
  indices were not resolved live (they were not in the
  verified list) — the implementation track resolves
  them from the 449-reaction enumeration before
  shipping them as JOB_SPECS.
- Steel needs flux stone (wiki); whether the game
  refuses a steel reaction without flux, or just fails
  the job, is UNVERIFIED.

## Findings for the coordinator (not wiring, just facts)

- The per-industry docs' §9 "what the harness has"
  snapshots are stale in five places (all written
  2026-11-27 against the four-workshop catalog): (a)
  "no furnace build" — the glass furnace is now in the
  catalog and `act_build.lua` does the type-aware
  lookup (R2-17); smelter / kiln / wood furnace /
  ashery are still missing. (b) "no plain-job item
  attachment" — the slab precedent and make_craft's
  `job_items_alternatives` now exist; the bar is per-job
  proof, not mechanism research. (c) "`by_material`
  covers only ten types" — it now covers every IN_PLAY
  item type; the gap is headlines + token mapping.
  (d) "no craftsdwarf kind" — it exists, with
  make_craft. (e) "no bone job can be queued" —
  make_craft with alternatives exists; bone-specific
  jobs (ammo, totem, figurines) still do not. The
  implementation track must verify against the code at
  its base, not re-derive from those snapshots.
- The material-reachability defect is now a three-track
  finding (R2-17 glass furnace, R2-19 loom, R2-20 seven
  placements) with a clean control (make_bed completes on
  the carpenter's own tile). It is the first thing the
  implementation track fixes, and it likely also
  explains R2-19's dyer build (places stage 0, job
  unclaimed) — worth re-testing the dyer once the pick
  lands, before assuming a separate root cause.
- The clean base is a hostile starting point for
  industry probes: stone 0 (no smelter material until
  something is dug), no stockpiles (nothing is ever
  hauled in), and all wood outdoors. The implementation
  track should budget a dig-for-stone step (the
  prerequisite chain) and a stockpile step before it
  expects any industry build to construct — or use a
  scenario fort with stone and stockpiles already in
  place.
- Scratch stack for this track: Xvfb :93 (PID 36901),
  DF RPC 5006 (PID 37050), save `region2-00125-04-01`
  in `scratch/r2-20-industries/df/` (main checkout).
  Kill by PID only, never bare-pkill a display server.
  The fort is left PAUSED at 125-05-19, drink 18, with
  1 bed made and no industry workshop standing.
- The RPC server is single-threaded and slow under load
  (a 48k-tile scan blocked all RPC for ~90 s; a 14 KB
  Lua chunk took 7.7 s against the 5 s default client
  timeout). Probe scripts should pass generous timeouts
  and keep scans small.
