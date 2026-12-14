# DF Agent Harness — Observation Layer (Phase 1)

Read-only state dump of a live Dwarf Fortress 0.47.05 + DFHack 0.47.05-r8
fort, as structured JSON and as a compact text rendering. Verified live
on the fort **Athelunol** ("Ringedsouls", world "Mitom Kodor", save
`region1`): 7 starting dwarves, Spring 306.

## Running it

```sh
# Full dump (all fast sections), JSON on stdout:
.venv/bin/python scripts/dfh-observe.py

# Compact text (what an LLM agent reads first):
.venv/bin/python scripts/dfh-observe.py --format text

# One section only:
.venv/bin/python scripts/dfh-observe.py --section units
.venv/bin/python scripts/dfh-observe.py --section stocks,items --format text

# Include the slow designation scan (~4 s), and measure FPS (1 s sample,
# only while unpaused):
.venv/bin/python scripts/dfh-observe.py --section all,designations --fps

# Write to a file instead of stdout:
.venv/bin/python scripts/dfh-observe.py --format json --output /tmp/state.json
```

Exit 0 on success (even if individual sections fail — see `errors`).
Exit 1 with a JSON error on stderr when the game is not reachable.
Exit 2 for bad flags (e.g. unknown `--section`).

**Read safety (world-model design §8): the dump runs only while
the game is verified paused.** Every read goes through the
pause-before-read gate (`dfagent_harness.read_safety.paused_read`):
pause (verified), read, restore the prior pause state. If pause
cannot be verified the read is refused ("outcome unknown"), never
performed while running. The earlier claim that the dump "is safe
to run while unpaused" is **retracted** — it is contradicted by the
three DF deaths of 2026-11-25 (one ended `free(): double free
detected in tcache 2`), when RPC reads of game structures while the
game ticked caught a freed struct. While running, the harness
listens (the eventful watcher writes a file); while paused, it reads
(RPC). The `--fps` flag is the one exception: it measures the tick
counter while the game runs (single-value reads, explicitly opt-in).

## How it works

```
scripts/dfh-observe.py
  -> dfagent_harness.observe.collect(client, sections)
    -> one Lua helper per section, via DFHackClient.run_lua_json()
       (RunCommand("lua", <prelude + helper>); helper prints one JSON object)
    -> sections assembled into one state document (dict)
  -> render_text(state) for --format text
```

- **Transport:** the existing `dfhack_rpc` client (no duplication).
  One TCP connection, calls serialized.
- **Lua helpers:** `src/dfagent_harness/lua/*.lua`. Each prints exactly
  one JSON object. A shared prelude (`lua/json.lua`, a minimal JSON
  encoder — DFHack's Lua has no `json` module) is prepended by the
  Python side before execution. Helpers never write files, never call
  mutating APIs, and wrap their body in `pcall`: on any Lua error they
  print `{"ok": false, "error": "..."}` and the Python side records it
  under `errors` instead of failing the whole dump.
- **Dev helper:** `scripts/lua_probe.py <file.lua>` runs an arbitrary Lua
  file against the live game and prints its output (used while probing
  the API; not part of the shipped CLI).

## Schema (state document, `schema_version: 1`)

Top level: `meta`, `errors`, plus one key per collected section.
`errors` is a list of `{"section", "error"}` for helpers that failed;
missing sections are reported there, never silently dropped.

### `meta`

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `collected_at` | Unix epoch seconds (wall clock) when collection started |
| `took_ms` | Wall time for the whole collection |
| `version` | RFR `GetVersionInfo`: `dwarf_fortress_version`, `dfhack_version`, `remote_fortress_reader_version` (or `{"error": ...}` if the call failed) |
| `fps` / `fps_measured` | Ticks/second over a 1 s sample, only with `--fps` and only while unpaused; `null`/`false` otherwise (ticks do not advance while paused) |

### `status`

| Field | Meaning |
|---|---|
| `year`, `year_tick` | In-game year and tick within the year (403200 ticks/year) |
| `season`, `season_index`, `season_tick` | Season name (Spring/Summer/Autumn/Winter), 0-3, tick within the season |
| `month`, `day`, `date` | Derived from `year_tick` (28-day months, 1200 ticks/day): `date` is `"306-01-16"` style. Verified against the UI date display. |
| `paused` | `df.global.pause_state` |
| `gametype` | e.g. `DWARF_MAIN` (fortress mode) |
| `focus` | `dfhack.gui.getCurFocus()`, e.g. `dwarfmode/Default` |
| `fort_name` | Fort site name (the unique type-0 site in `world_data`), e.g. `Athelunol` |
| `save_dir` | Save folder, e.g. `region1` |
| `population` | `{citizens, ghosts, dead, jobless, animals, total_active_units, threats}`. `citizens` is the LIVING count (VG-14: ghosts are partitioned out with `dfhack.units.isGhost` — `isCitizen(u, true)` counts them, LP-23; VG-15: killed-but-not-risen units are partitioned out with `dfhack.units.isDead` — `isCitizen(u, true)` counts them too, 12 at 04-22). `ghosts` is the ghost count. `dead` is the killed-not-yet-risen count. `jobless` = living citizens with no `current_job`. `threats` = active units that are `isOpposedToLife` or have `flags1.active_invader`. `animals` = active units where `isAnimal` (includes pets, livestock, and wild animals on the map). |

### `units`

| Field | Meaning |
|---|---|
| `citizens` | One object per LIVING citizen (see below), in `world.units.active` order. Ghosts are never here (VG-14) — see `ghosts`. Dead-not-risen citizens are never here either (VG-15) — see `dead`. |
| `ghosts`, `ghost_count` | Ghosts (dead citizens still haunting), compact `{id, name, race, profession, pos}` records — the slab route names them from here. A ghost is `dfhack.units.isGhost`; the "Ghostly " profession prefix exists only in announcement text, never on a unit record. |
| `dead`, `dead_count` | Killed citizens who have not risen as ghosts yet, compact `{id, name, race, profession, pos}` records — they will become ghosts. A dead-not-risen unit is `dfhack.units.isDead` and `dfhack.units.isCitizen(u, true)` but not `isGhost`; `isDead` is `isKilled`-or-`isGhost` (r8 Lua API). Their frozen need counters are NOT distress — never use needs as a liveness signal. |
| `citizen_count`, `hostiles`, `hostile_count` | Hostiles are active units matching the same threat test as `population.threats`, with `{id, name, race, pos}` |

Per citizen:

| Field | Meaning |
|---|---|
| `id`, `name`, `race`, `profession`, `profession_id` | `name` is the translated visible name; CP437 bytes are decoded to Unicode (ä, ò, â, ë — verified on real names) |
| `sex` | 0 = female, 1 = male (DF convention) |
| `age` | Years (float, from `dfhack.units.getAge`) |
| `pos` | `[x, y, z]` tile coordinates |
| `idle` | `true` when `job.current_job` is null |
| `job` | `null`, or `{type, id, pos}` — `type` is the `df.job_type` name |
| `mood`, `mood_name` | `-1`/`"none"` when no strange mood, else the `df.mood_type` name |
| `stress` | `{level, category}` — raw `personality.stress_level` and `dfhack.units.getStressCategory` (0 = most stressed, 6 = least; cutoffs from `getStressCutoffs`) |
| `counters` | `{hunger, thirst, sleepiness}` — raw `counters2` timers (ticks since last satisfied; thresholds are **not** defined in phase 1 — see Limitations) |
| `needs` | All needs: `{need, level, focus}` — `need` is the `df.need_type` name, `level` is `need_level`, `focus` is `focus_level` (more negative = more unmet). The text renderer shows the 3 worst by `focus`. |
| `skills` | Skills with `rating > 0`: `{skill, rating, rating_num, experience}` — `skill` is the `df.job_skill` name, `rating` the `df.skill_rating` name |
| `labors` | Enabled labor names, sorted |
| `wounds`, `wound_count` | `{id, parts}` per wound in `body.wounds` (count of affected body parts). A healthy dwarf has `[]`. `unit.health` does not exist as a field in this DFHack build — wounds are the health signal. |
| `goal` | `{type, name}` — the dwarf's dream goal via `getGoalType(u, 0)` / `getGoalName(u, 0)`, e.g. `Master a Skill`; `null` when absent |
| `clothing` | Worn clothing only (inventory mode Worn): `[{type, subtype, wear}]` per item — `type` is the `df.item_type` name (ARMOR/PANTS/SHOES/GLOVES/HELM), `wear` is 0 new, 1 x, 2 X, 3 XX. R2-19: `clothing.py` turns this into per-slot coverage; a citizen with NO `clothing` key reads as unknown, never naked. |

### `stocks`

Headline fortress stocks, counted over `world.items.other.IN_PLAY`
(items actually in play at the fort, not world-gen leftovers).
`units` = sum of stack sizes; `stacks` = number of item stacks.
Every headline (and every `by_material` row) counts **usable**
stock only: not forbidden, not rotten (perishables), not
construction material (`in_building` without a container — a
planted seed, a placed bed), not inside a forbidden container
(2026-12-13 audit; before that, drink/seeds/barrels/etc. counted
forbidden and planted stock). `in_job` is excluded only on the
loose/placeable headlines (bed, coffin, well/pump parts, empty
barrels). `items.by_type` units/stacks and `category_stacks` stay
raw inventory; `by_type` also carries `usable_units`/
`usable_stacks` per type, which availability consumers read.

| Field | Meaning |
|---|---|
| `drink_stacks`, `drink_units` | Drink items |
| `food_stacks`, `food_units` | Usable MEAT + FISH + FISH_RAW + PLANT + PLANT_GROWTH + CHEESE + EGG + FOOD, summed. Legacy total: it counts process-only plants as food (rotten/forbidden excluded), so it is NOT the "can eat now" number — see `edible_raw_units` below. |
| `edible_raw_stacks`, `edible_raw_units` | IN_PLAY items in the game's own `ANY_EDIBLE_RAW` category, trader-filtered like the rest of the collect (VG-17). The "can eat now" number: raw edibles only (fruit, edible plants); rotten/forbidden items are excluded by the game's category. Prepared meals (FOOD) ARE in the game's category (live 2026-12-13); stocks.lua filters them out so this count is raw-only and the planner's eat-now signal adds usable meals from `items.by_type` exactly once. |
| `seeds_stacks`, `seeds_units` | Seeds |
| `wood_stacks`, `wood_units` | Wood logs a dwarf can pick up: logs built into a building (`in_building` construction material) are excluded. |
| `stone_stacks`, `stone_units` | BOULDER + ROUGH + BLOCKS a dwarf can pick up: construction material (`in_building` — e.g. the boulder a workshop is built from) is excluded. |
| `bed_stacks`, `bed_units` | BED items a dwarf can actually place: placed beds (`in_building` — the Bed building's own item) and beds reserved by a job (`in_job` — being hauled, or taken by a Construct job) are excluded. The bed rule reads this, not `items.by_type` BED. |
| `cloth_units`, `thread_units`, `wood_units`, `stone_units`, `blocks_units`, `corpse_units` | Headlines (usable stock, cavern stock included); `*_reachable_units` + `*_reachable_known` + `*_reach_levels` ride alongside from the reach probe — usable stock is reachable stock when known, unreachable named separately (RR3-1 textiles, RR4-4 wood/stone/blocks/corpses). `boulder_units` / `rough_gem_units` are probe-synthesised headlines (subsets of stone) with the same reachable pair. `garments_reachable` / `garments_loose_total` are per-slot loose-garment tables (worn excluded) with `garments_reachable_known`; clothing on-hand is reachable loose when known. |
| `leather_units`, `dye_units` | Tanned skin (SKIN_TANNED) / dye powder (POWDER_MISC). R2-19. |
| `quern_units`, `millstone_units` | Quern / millstone furniture items in play — what a quern/millstone workshop build consumes (R2-19). |
| `garments` | `{upper_clothes, upper_armor, lower, footwear, hand, head}` — IN_PLAY garment totals by slot, worn included. ARMOR splits by `armorlevel` (0 = clothes, ≥1 = armor). R2-19. |
| `metal_bar_stacks`, `metal_bar_units` | Metal bars (`BAR`) |
| `fuel_units`, `fuel_by_kind` | Fuel bars: charcoal + coke (`BAR|COAL:CHARCOAL` + `BAR|COAL:COKE`), and the split `{charcoal, coke}`. R2-20. Charcoal token read live; coke is a pattern guess (UNVERIFIED — charcoal/coke are hardcoded in the binary, absent from `raw/objects/inorganic*.txt`). Pearlash is NOT fuel. |
| `ash_units` | Ash bars (`BAR|ASH`) — the soap chain's first step (make_ash). R2-20. |
| `anvil_units` | Anvils in play — the forge build's requirement. FORGE_ANVIL_STEP is PROVEN (live 2026-12-04, fresh scratch fort: forge #8 stage 3, anvil consumed into the building). `anvil_units` counts anvils in play INCLUDING one inside a building, so it does not by itself prove consumption — read the anvil item's `in_building` flag / position. The forge needs a forge labor to build. R2-20 + forge-anvil track. |
| `blocks_units` | BLOCKS items — what the ashery build consumes (1 boulder makes 4 blocks at the mason's). R2-20. `stone_units` counts BOULDER + ROUGH + BLOCKS together and cannot answer "how many blocks". |
| `barrels`, `bins`, `buckets` | Container counts |
| `category_stacks` | Raw `items.other` category counts for the headline categories DF players use: `ANY_GOOD_FOOD`, `ANY_COOKABLE`, `ANY_EDIBLE_RAW`, `ANY_DRINK`, `WOOD`, `BAR`, `CLOTH`, `SEEDS`. Note `ANY_GOOD_FOOD` (50 stacks at embark) counts more than the `food_*` sum — it is DFHack's own category, not a subset of the food types above. |
| `by_material` | `[{type, material, units}]`, sorted by units desc. `material` is the `dfhack.matinfo` token, e.g. `PLANT:GRASS_WHEAT_CAVE:DRINK`, `CREATURE:SPIDER_CAVE_GIANT:SILK`. Items whose material cannot be decoded (e.g. fish) are omitted here, not guessed. |

### `items`

| Field | Meaning |
|---|---|
| `total_stacks`, `total_units` | Totals over IN_PLAY |
| `by_type` | `[{type, stacks, units, usable_stacks, usable_units}]` for every item type present, sorted by units desc. units/stacks are raw inventory; usable_* exclude forbidden/rotten/construction/container-forbidden. |

### `buildings`

| Field | Meaning |
|---|---|
| `list` | One object per building: `{id, type, type_id, x1, y1, x2, y2, z, center, construction_stage, jobs, contained_items}`. `type` is the `df.building_type` name (e.g. `Wagon`). `jobs` is the count of queued jobs on the building (`null` if the field is absent); `contained_items` the count of items inside it. |
| `count`, `summary` | Total count and `[{type, count}]` sorted by count desc |

### `jobs`

| Field | Meaning |
|---|---|
| `list` | Queued jobs from the `world.jobs` linked list: `{id, type, pos, suspend, repeat_}`. `type` is the `df.job_type` name. Verified on non-empty lists in phase 2 (FellTree, Dig, GatherPlants, Drink2, RecoverWounded, ConstructBuilding jobs all walked). |
| `count`, `counts_by_type` | Total and `[{type, count}]` |
| `manager_orders`, `manager_order_count` | Manager orders from `world.manager_orders`. Each order is a generic scalar dump of its struct fields plus `job_type_name` where readable. Verified on non-empty data in phase 2 (MakeBarrel x5 created and removed; observed fields include `id`, `job_type`, `job_type_name`, `amount_left`, `amount_total`). |

### `reports`

| Field | Meaning |
|---|---|
| `announcements`, `announcement_count` | Last 20 announcements (oldest→newest of the tail) + total count. Each entry is a generic scalar dump of its struct fields plus best-effort `text`, `year`, `time`, `pos` (the struct field is `time`, tick within the year — not `year_tick`) and `announcement_type`: the game's own kind, resolved from `df.report.type` through `df.announcement_type` (e.g. `STRANGE_MOOD`, `WEATHER_BECOMES_RAIN`; the numeric `type` rides along in the dump). No siege value exists in the game's enum (0–338, dumped live 2026-12-03), so sieges are still prose-detected downstream. Verified on non-empty lists in phase 2 (build-cancellation and weather announcements; the 0-based `take_tail` fix in `reports.lua` was required for non-empty lists to read at all). |
| `reports`, `report_count` | Same entry shape, for `world.status.reports`. That vector repeats every announcement (live scratch 2026-12-08: announcements and reports were the identical 6 entries, weather included), so consumers must dedupe against `announcements` and never label a weather/season entry combat — `assembler._reports` and `render_text` both do (RA-1). Genuine combat entries appear in this list only. |

### `map`

| Field | Meaning |
|---|---|
| `size_tiles` | `[x_count, y_count]` in tiles, e.g. `[192, 192]` (12×12 blocks) |
| `z_levels` | `z_count`, e.g. 58 |
| `region_x`, `region_y` | `world.map` region coordinates (opaque; not world-tile coords) |
| `plants_total`, `trees`, `shrubs` | Plant counts (`is_shrub` splits trees/shrubs) |

### `designations` (opt-in only)

Full map-block scan: counts of `dig` designations by `df.tile_dig_designation`
name (`Default`, `Channel`, `Ramp`, `UpDownStair`, `DownStair`, `UpStair`),
`smooth_total`, `smooth_by_value` (designation.smooth decoded by value:
`{value: 1, count}` = smooth designations, `{value: 2, count}` = engrave
designations — the field is a plain int, not an enum; see ACTIONS.md),
`dig_total`, and `scan_seconds`. **~4 s on a 192×192×58
embark** — this is why it is not in the default set.

### `moods` (on demand, not a collect section)

Attached by the daemon on the planner tick when a dwarf is in a
strange mood (`observe.run_mood_probe`, `lua/mood.lua` — one Lua
call, not a per-tick section). `{active, dwarf_id, name, mood,
mood_name, job_type, job_id, job_pos, claimed_workshop, demands}`.
`claimed_workshop` is `{id, type, subtype, center}` matched by the
mood job's pos against building centres (or `null` when nothing is
claimed yet). `demands` is the mood job's `job_items` in the order
the dwarf takes them: `{item_type, item_subtype, material, quantity,
flags1/2/3, label}` — `material` is the `dfhack.matinfo` token (the
`stocks.by_material` format, so the have/need lookup matches), the
flags are the raw whole values (the game marks fetched items on
them). `active: false` means no mood is on, not a probe failure; a
failed probe is journaled as `mood_probe_error` and the tick
continues with demands unknown.

### `justice` (fast section, R2-16)

From `lua/probe_justice.lua` (one Lua call, bounded — see below).
`{justice_active, crimes, incidents, punishments, officers, guard,
counts}`.
`justice_active` is `df.global.ui.justice_active`. It flips
true only when the z status screen opens with a sheriff or
captain seated — appointment alone never flips it (live
2026-12-14), so an officer with `justice_active` false means
justice has never been activated (`activate_justice`; the
planner emits it). `crimes` / `incidents` are bounded windows over
`world.crimes.all` (a `crime_handlerst`; `.all` is the list —
`.order_load` does NOT exist in r8) and `world.incidents.all`:
those vectors are unbounded history and the unbounded probe hit
the 30 s RPC timeout on the year-341 fort (2026-12-11), so the
probe full-records only the last 100 OPEN crimes
(`flags.sentenced` not true) plus the last 50 crimes overall,
only incidents linked to a shown crime, and the first 200 active
punishments; per-record witnesses/victims cap at 20 with the true
total in `witness_count` / `victim_count`. `counts` carries every
total, shown count, and truncation flag (`crimes_total`,
`crimes_open_total`, `crimes_shown`, `incidents_total`,
`incidents_matched`, `incidents_shown`, `punishments_total`,
`punishments_shown`, `*_truncated`) — dropped history is explicit,
never silent. Each crime record: `{id, mode, mode_name, punishment, criminal, accused,
victim, criminal_hf, accused_hf, victim_hf, flags, incident_id,
event_year, event_time, discovered_year, discovered_time, site,
entity, item_id, witnesses, agreement_id, raw}` — `mode` is the raw
number (the r8 `df.crime_type` enum names do NOT name fortress
crimes: mode 5 is "Disorderly Conduct" per the justice screen,
live 2026-12-04, and mode 0 is a production-mandate violation,
not the enum's "Bribery", live 2026-12-12; `mode_name` is nil
from the probe and Python names modes only from its live-crime
map), the crime struct has no
`accused` field and no victim unit id (only `victim_hf`; the
victim unit id comes from the linked incident), `flags` is the
`crime_flag` dump (`sentenced` / `discovered` / `needs_trial`
— `needs_trial` stays true after sentencing; openness is
decided by `sentenced`), `witnesses` is the
`witness_reportst` list (no readable `type` field), `raw` is
the generic scalar dump.
Each incident record: `{id, type, type_name,
witnesses, witness_count, victim, criminal, victim_hf, criminal_hf, victim_race,
victim_caste, criminal_race, criminal_caste, crime_id, site, entity,
event_year, event_time, flags, death_cause, conflict_level, world_x,
world_y, world_z, raw}` — type 0 is Death, type 1 is Crime, and a
Crime incident links to its crime by `crime_id`. `punishments` is
`ui.punishments`, the ACTIVE sentences queue: each `{criminal,
officer, beating, hammer_strikes, prison_counter, time_to_assign,
chain, victims, victim_count, raw}` — `chain` is the restraint
building id, `beating` is a bool normalised from the live int
counter (0 at sentencing, 10 in the beating phase, 2026-12-12).
A record appears on the run after conviction and clears
once delivered; a prison sentence with no valid jail
downgrades to a beating (live 2026-12-04: Avuz's 1-month
sentence became a beating with Chain #10 standing outside
a dungeon).
`officers` is `{LAW_ENFORCEMENT: [...], EXECUTIONS: [...]}` from the
fortress entity's `assignments_by_type` (responsibilities 1 and 13),
each entry `{id, position_id, histfig_id, unit_id, name}` — an empty
list is VACANT, never a guess. `guard` is `{squad_count, first_id,
first_name}` — the first squad in `ui.squads.list` is the fortress
guard by the wiki's rule. Mandates are NOT in this section: they
come from the existing `mandates.lua` probe on the poller's slow
cadence (`state["mandates"]`), and the daemon attaches the poller's
latest read to the planner tick state. Live mandate shape
(2026-12-12, r2-16-rest): no `id`, no `flags`; `{unit_id, mode,
item_type, item_subtype, item_type_name, item_subtype_id,
mat_type, mat_index, amount_total, amount_remaining,
timeout_counter, timeout_limit, punish_multiple, punishment:
{hammerstrikes, prison_time, give_beating}}` — mode 0 = Export,
1 = Make (announcement-proven; no `df.mandate_mode` enum in r8),
`timeout_counter` counts once per 10 frames. An empty `crimes` list is
valid (no crimes recorded); a failed probe is a collect error, never
a silent empty list. Verified live 2026-12-04 on the scratch fort:
first with no crime (crimes 0, incidents 1 — a real Death
incident — punishments 0, justice_active false, officers
vacant), then with 3 real crimes + a conviction + a served
beating (case 0 sentenced, punishment record seen live,
cases 1–2 still open); mandates, mandate expiry/violation, and
the punishment event firing were proven live 2026-12-12
(proof/r2-16-rest).
The incident `victim_hf` / `criminal_hf` are `incident_hfid`
compounds — the probe reads `.hfid`, and the validator
degrades any other shape to None rather than dropping the
whole section.

## Text rendering

`render_text(state)` prints sections in order: header (fort, date,
season, tick, pause, focus, versions), population, FPS line (only when
measured or when paused), stocks + material breakdown (top 12), items
(top 15 types), citizens (one line each: name, profession, age, sex,
job/pos, stress, hunger/thirst/sleepiness timers, mood, wounds, worst 3
needs, top 4 skills; plus a labors line), hostiles if any, buildings,
jobs (+ first 15) and manager orders, announcements, then combat reports (only reports-vector entries that are not already shown as announcements and are not weather/season — RA-1),
map, designations (if present), then any `SECTION FAILED` lines.
Example dumps: `tests/fixtures/observe-athelunol.txt` (and `.json`).

## Tests

```sh
.venv/bin/python -m unittest discover -s tests -v   # 48 tests
```

- `tests/test_observe.py` — offline unit tests against the recorded
  fixture: schema shape, text rendering, section assembly (incl. the
  shared `stocks.lua` call and the items-only no-leak case), unknown
  section rejection, failed-section handling.
- `tests/test_observe_live.py` — integration test against the live game;
  **skips itself when no game answers on 127.0.0.1:5000**
  (`DFH_TEST_LIVE=0` forces the skip). Asserts the real fort's
  population/stocks, JSON serializability, and the designations scan.
- `tests/test_client.py` — includes the CP437 TEXT-fragment regression
  test (see below).

## Known limitations / quirks found live

1. **Live verification (phase 1).** Handshake + 8-byte framing accepted
   by the real r8 server; `GetVersionInfo` returns DF 0.47.05 / DFHack
   0.47.05-r8 / RFR 0.21.0; `RunCommand("lua", ...)` returns TEXT.
   `SetPauseState` works and sticks (verified by re-reading
   `GetPauseState`). See PROTOCOL.md §8 for the resolved open questions.
   Note: PROTOCOL.md says DFHack r5 in places; the installed server is
   **r8** — the wire protocol is unchanged.
2. **CP437 in RPC TEXT fragments (client bug, fixed).** The protobuf
   runtime returns `bytes` (not `str`) for a `string` field whose bytes
   are not valid UTF-8. DF sends CP437 bytes (dwarf names: 0x84 = ä),
   so `run_lua` crashed with `TypeError: sequence item 0: expected str
   instance, bytes found` on any output containing a non-ASCII name.
   Fixed in `dfhack_rpc/client.py` (`_collect_reply` decodes each
   fragment with `decode_df_string`); regression test in
   `tests/test_client.py`. The Lua JSON encoder maps CP437 bytes to
   Unicode in the JSON itself, so observe output was never affected —
   only raw `print()` output was.
3. **UI "Idlers" ≠ jobless count (open).** The UI status bar shows
   `Idlers: 2` while all 7 citizens have no `current_job` and no path,
   and the count stays 2 after 2.5 game days of running. The UI's
   definition of "idler" is unknown (possibly excludes dwarves in
   non-job activities such as socializing). The layer therefore reports
   `population.jobless` (citizens with no `current_job` — precisely
   defined) and does **not** claim to match the UI number.
4. **Hunger/thirst/sleepiness thresholds unknown.** `counters2` timers
   are reported raw (ticks since last satisfied). What values mean
   "hungry" / "thirsty" / "exhausted" is not established — do not
   invent thresholds until phase 3 measures them on a live fort.
5. **Manager orders and announcements verified on non-empty data
   (phase 2, 2026-11-25/26).** Manager orders were exercised by
   creating/removing a MakeBarrel x5 order; announcements by the
   build-cancellation and weather entries. Combat reports are still
   unverified on non-empty data (no combat on this fort).
6. **Jobs enumeration verified on non-empty lists (phase 2).** The
   `world.jobs` linked-list walk (`.item` / `.next`) was confirmed
   against FellTree, Dig, GatherPlants, Drink2, RecoverWounded and
   ConstructBuilding jobs. One caveat lives in the action layer, not
   the observation layer: see `docs/ACTIONS.md` (FellTree jobs are
   never removed from the list by the game).
7. **Designation scan is slow (~4 s).** Full block scan, 8352 blocks ×
   256 tiles. Opt-in only. Job counts by type are the cheap proxy for
   designation activity in the default dump.
8. **FPS is ticks/second, not a game counter.** No FPS value is exposed
   by DFHack r8's Lua (`df.global.fps` does not exist,
   `dfhack.getFPS` does not exist). `--fps` samples `cur_year_tick`
   twice 1 s apart while unpaused. It measured ~117/s on this VM at
   this fort size (above the nominal 100 cap — the cap setting was not
   investigated). While paused it is `null`.
9. **Quicksave blocks RPC for ~30-40 s.** While a `quicksave` is
   writing, the RPC server stops answering (observed: version call
   timed out after 30 s, a section returned empty text). The collector
   survives this — failed sections land in `errors`, exit code stays
   0 — but do not observe concurrently with a save, and treat a
   timeout during a save as "game busy", not "game dead".
10. **DFHack Lua is slow at function calls.** Measured in-game:
    arithmetic is fast, but each Lua function call costs ~75 µs
    (and per-byte `string.sub` ~80 µs/byte — 10 k subs ≈ 0.8 s).
    Consequences: the JSON encoder uses `gsub` (not per-byte loops)
    and skips key-sorting and array-detection passes. Full default
    observe still takes ~1.6 s (units ~0.9 s, stocks ~0.5 s, the rest
    ~0.1 s). Per-section timings are in the phase-1 log.
11. **Map summary is shallow.** No water-tile counts, no cavern info,
    no site features: those need a block scan (slow, see 7) or struct
    fields that were not found (`world.map.features`,
    `world.map.underground_regions` do not exist in this build).
    `region_x`/`region_y` are reported as-is; they are **not** world
    map tile coordinates (values 12, 92 exceed the 65×65 world).
12. **embark-assistant's info overlay overlaps DF's own panel text**
    at 1024×768, making its resource lines hard to read in
    screenshots. The finder itself works (see the phase-1 log for its
    key bindings — `f` opens the *assistant* finder from the plain
    embark screen, lowercase `f` starts the search, **not** `F`).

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

This doc is the observation layer, so its product IS the
presentation: the state document (§Schema) rendered as the
per-tick snapshot text (§Text rendering). There is no separate
system to present; this section states what the layer pushes,
what it costs, and what it refuses.

### Snapshot: the whole snapshot, in sections

The per-tick snapshot is the observation layer rendered as text:
header, attention, goals, status, materials, stocks, units,
entities, buildings, jobs, placement, reports, areas, events,
history, and the per-system sections each design doc specifies.
Each section is counts, exceptions, and diffs only, built from
the fresh collect, in plain words. Each section is hashed and
compared with the Store's last snapshot for that section; an
unchanged section prints its short form ("buildings: unchanged"),
so the snapshot costs its full price only on ticks when state
actually moves. The assembler drops secondary sections by
priority when the total would exceed the target, and THREATS,
ATTENTION, and FAILURE FEEDBACK are never cut.

**Token cost.** At 7 dwarves the snapshot is about 4,700 tokens
typical (the figure the presentation constraint states). At 50
dwarves it is larger, but it does not grow linearly with
population: the per-section caps (8 exceptions in Units, 3
workshop clauses per system section, 3 opportunities, Attention
capped at 12 urgent + 8 lower-priority items with identical
briefings rendered once) and the
accountant's cut order hold it under the 30K target, with the
60K warning and 100K compaction thresholds behind it. The exact
cost at 50 dwarves is UNVERIFIED: no 50-dwarf fort has been
assembled and measured live. The invariant is stated in
assembler.py: no section of the per-tick snapshot may grow
linearly with population. If a section does, the section is
capped or cut, not the budget raised.

### Query route: GET /v1/snapshot (live)

GET /v1/snapshot returns the assembled snapshot text. By
default it answers from the tick's cached snapshot: the daemon
assembles the tick state a second time in the live=False wording
on every tick (the peek in `_record_snapshot`), so the route
needs no fresh collect and answers in milliseconds even while
a tick, a site derivation, or a quicksave holds the RPC lock.
The response is labelled, never presented as fresh:
`fresh: false` plus the snapshot's tick (`snapshot_tick`) and
its age in seconds (`snapshot_age_s`). A cache older than
600 s is never served as the current tick: the route falls
through to a fresh collect (503 `COLLECT_IN_PROGRESS` while a
tick holds the lock), and `GET /v1/decider/prompt` 503s
`NO_SNAPSHOT` with a `stale` detail instead of handing the
decider a duplicate tick. `?fresh=1` forces the
old fresh-collect path (same live=False wording) — that collect
takes 30-40 s on a mature fort, so a fresh request can still
time out on a short client timeout. The full state document
behind it is behind GET /v1/state. The agent asks for the
snapshot once per decision tick and queries the detail routes
when it needs to choose, never as a matter of routine. The
schema (`schema_version: 1`) is versioned so the model can tell
when the shape changes.

### Query route: GET /v1/clothing (live, R2-19)

GET /v1/clothing returns the clothing read on a fresh paused
collect: `cloth` / `thread` / `leather` / `dye` (with `*_known`
flags — a missing read is unknown, never 0), `thread_top` (top 2
materials), `citizens` / `covered`, and per-citizen `coverage`
rows plus the `barefoot` / `uncovered` / `naked` / `tattered`
name lists. 503s when the collect fails or the read is
unavailable.

### Briefing: none from this layer

Observation does not brief. Briefings come from briefings.py,
fired by events, each a few hundred tokens at most. The
observation layer's job is to make the state true and current;
the briefing layer's job is to say what just happened. An
observation section never carries briefing text.

### Opportunities: none from this layer

Observation does not suggest. The opportunities section carries
at most 3 entries per tick, each from a system doc, each facts
plus a query route. The observation layer reports state; the
systems decide what is actionable. An observation entry that
suggested an action would be the layer choosing for the model.

### What the system deliberately does NOT push, and why

- **The full state document.** The state document is behind
  GET /v1/state. The snapshot is the index. A full state dump
  every tick would break the budgets this section states.
- **Per-tile data.** Where each item, boulder, or tile sits is
  survey data, pulled by region when the model needs it. The
  snapshot never carries the map.
- **Raw JSON.** The snapshot is plain words, never raw JSON.
  Numbers carry units and floors. A number without its unit and
  its floor is a number the agent cannot act on.
- **Stale state.** The snapshot is the tick's cached snapshot,
  labelled with its tick and age — never a stale number
  presented as fresh. (Before 2026-12-05 it was built from a
  fresh collect every call; that collect takes 30-40 s on a
  mature fort, so a 30 s client timed out on most attempts
  while the server was still working. `?fresh=1` still buys a
  fresh collect.) When a collect fails, the section says so
  ("Stocks: unavailable (section failed to collect)"), never a
  stale number presented as fresh.
