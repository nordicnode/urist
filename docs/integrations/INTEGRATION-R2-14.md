# INTEGRATION — R2-14 flood detection/response

Track branch: `track/r2-14-flood`. Three new files only
(`src/dfagent_harness/flood.py`, `tests/test_flood.py`, this file).
Nothing else touched. The coordinator does the wiring at merge time.

## What the module is

Pure logic over observe-state dicts and water-tile lists; zero
harness imports, no DFHack/RPC, no clock. Spec is
`docs/ADVANCED_MECHANICS.md` §6. Public API (see the module
docstring for the full field contract):

- `FORT_WATER_SCAN_LUA` + `parse_fort_water_scan(raw)` — bounded
  fort-bbox water scan probe (same `flow_size` + `liquid_type`
  reads as `survey.lua`) and its parser.
- `FLOOD_CONNECTIVITY_LUA` + `parse_flood_connectivity(raw)` —
  tile-level connectivity probe (BFS from a cluster through
  non-solid tiles to a building/citizen tile; `connected` True /
  False / None) and its parser. Run by `observe.
  run_flood_connectivity` for a cluster whose lived verdict rests
  on the lived-block clause alone, once per cluster per scan.
- `cluster_water_tiles(tiles)` — 6-neighbour connected water bodies.
- `detect_flood(tiles, *, fort_areas, normal_water=None, state=None,
  tick=None, rising=False, lived_blocks=None, map_blocks=None,
  connectivity=None)` — scanned water that touches a lived room;
  returns severity (`none` / `watch` / `danger` / `critical`),
  clusters, at-risk dwarves/workshops/stockpiles. Refuses when no
  fort areas are supplied. At-risk counts are `None` without a
  state — never 0.
  **Lived-room test (2026-12-04):** a cluster counts as a flood
  only when it touches a lived room — a building rect, a citizen
  in or next to the water, or a tile in a lived spatial block
  (`lived_blocks` + `map_blocks`, from `spatial.derive_areas`)
  whose tile-level fill reaches a lived room. Block membership
  alone is NOT connectivity (S2 pocket block 9448 is in
  `lived_blocks` while sealed by WALL): the block clause is
  gated on `connectivity`, a callable taking a candidate cluster
  and returning True / False / None (the daemon passes a
  resolver running `FLOOD_CONNECTIVITY_LUA`, cached once per
  cluster per scan). Only an explicit False isolates the
  cluster; no resolver, a raising resolver, or None all
  fail-safe to a flood. A cluster touching none of those is
  reported in `isolated_clusters` and named in the summary, but
  is not a flood (no P1, no event, no response plan). With no
  lived evidence at all (no state, no `lived_blocks`) the cluster
  is reported as a flood and `lived_evidence` is False. The
  drain's `fort_areas` input is the precise building rects
  (`daemon._building_rects`), not the area bboxes — a whole-map
  bbox makes the outlet clearance unpassable (S2 2026-12-04).
- `diff_scans(before, after, *, ticks=None)` — rise rate.
- `identify_source(cluster, *, survey_water, aquifer_tiles,
  map_size)` — entry candidates, never a single guessed source.
- `drain_check(path, *, fort_areas, outlets, aquifer_tiles=None)` —
  the flood-drain safety check. This is NOT `check_dig_box`:
  `digging.py` `HAZARD_CLASSES` refuses digs into/through water,
  and a deliberate drain channel is exactly what that check refuses.
- `plan_drain_channel(cluster, *, outlets, fort_areas,
  aquifer_tiles=None)` — L-shaped channel proposal, checked before
  it is returned.
- `plan_response(detection, *, state, outlets, fort_areas,
  aquifer_tiles, survey_water, map_size)` — the doc's composed
  flood-response task, in the doc's order, as §0 recipe steps
  (`{"task", "action", "verify"}`): identify source → isolate
  (floodgate / wall) → drain → rescue. Each step carries
  `"executable"`; non-executable steps carry `"decision_owed"`
  with the reason and options. Magma drain is refused.
- `plan_prevention(survey_water, aquifer_levels, *, fort_areas,
  entrances, floodgate_items=None)` — floodgate placements at
  entrance chokepoints + have/need (floodgate items are ITEMS, not
  stocks, so `have` is `None` when no count is supplied).
- `assess_recovery(before_state, after_state, cluster, *,
  after_water_tiles=None)` — water remaining, dwarves
  unaccounted, buildings affected. No re-scan means
  water-remaining is unknown, never "drained".
- `flood_snapshot_lines(detection)` — capped at 3 lines.
- `flood_event(detection)` — `{"kind": "flood", ...}` or None.

## Wiring points (coordinator)

1. **Water scan — `observe.collect` (new, slow cadence).** Run
   `FORT_WATER_SCAN_LUA` over the fort bbox (derive the bbox from
   the fort-area rects) and parse it with `parse_fort_water_scan`.
   Run it on the **designations cadence** — on-demand, when a dig
   warning fires, or a periodic slow poll — **never per tick** and
   **never full-map**. The survey's lesson applies: a per-tile
   designation read is ~30 us and a full-map per-tile read wedged
   DF for 180 s+. Store the last scan + tick in the daemon state
   so `diff_scans` can compute the rise rate.
2. **Detection per tick — `daemon.py::_planner_tick`.** Call
   `detect_flood` on the cached scan (cheap pure-dict work) after
   the state collect. On `flood: True`, call `plan_response` and
   put the steps in the journal; `decisions_owed` go to the model
   as decisions, never auto-executed.
3. **Flood event — `events.py`.** New event kind `"flood"` (no
   flood event kind exists today). Fire it from `flood_event`
   when a NEW cluster appears (diff vs the previous scan), not on
   every tick a flood persists. Fields: severity, clusters,
   summary, tick.
4. **Snapshot — `assembler.py`.** Flood section via
   `flood_snapshot_lines` (capped at 3 lines, per the scaling
   invariant).
5. **Briefing — `briefings.py`.** Fire a flood briefing on the
   flood event (per the doc's "Briefing: per mechanic, fired by
   its event").
6. **Drain execution — `daemon.py` task composition.** The
   executable drain step becomes a composed task: `Channel`
   designations along the returned path via `designate_dig`
   (mode `"channel"`) + `dig_to_completion`, verified by a
   re-scan showing fewer water tiles. The daemon MUST call
   `drain_check` for this — never `check_dig_box`.
7. **GET /v1/flood (phase 2, live work).** A read route returning
   the last detection. Optional; not required for the merge.

## Shared-file changes the coordinator must make at merge

- **`buildings.lua`: floodgate/hatch/grate state read-back.** Add
  `gate_flags` (closed / closing / opening / collapsing /
  has_support, timer) for `Floodgate` / `Hatch` / `GrateWall` /
  `GrateFloor` / `BarsVertical` / `BarsFloor` buildings. The
  module treats gate state as `"unknown"` until this lands; it
  never claims a floodgate is open or closed.
- **Wall-build action (does not exist).** `actions.py` has
  build_workshop / build_farm_plot / build_furniture — no wall.
  The "wall off the source" step stays decision-owed until a
  wall-build action exists.
- **No burrow-create in DFHack** (ADVANCED_MECHANICS §7: direct
  struct construction is the route, unbuilt). Evacuation stays a
  proposal the model decides.
- **Lever linking has no DFHack API** (ADVANCED_MECHANICS §6:
  `advfort.lua` `fake_linking` is self-described fake;
  `lever.rb` `PullLever` pulls but does not link). The
  "close the floodgate" step stays decision-owed. The lever
  deep-dive track owns resolving this — this module does not
  try to solve it.
- **Do NOT use `drain-aquifer.lua`** (strips aquifer flags
  map-wide, irreversible) and do NOT use `liquids.paint`
  (unprobed, undocumented arguments). Neither is a drain route.

## Live-proof bar (coordinator, after merge)

1. `FORT_WATER_SCAN_LUA` runs live against the scratch fort:
   returns tiles, bbox cost measured, output shape matches the
   parser. (Probe never run live yet — cost and shape unproven.)
2. A real flood is detected: water touching a lived room (e.g. a
   deliberately breached aquifer or reservoir on the scratch
   fort) fires the flood event with location, depth, and what is
   at risk in plain words; normal water (well / brook /
   reservoir) does NOT fire.
3. The drain channel digs live and water tiles decrease on the
   re-scan. (Never dug live — whether a `Channel` toward a safe
   outlet drains a flooded area, and how fast, is unproven.)
4. A floodgate's state reads live (after the buildings.lua
   read-back lands).
5. Recovery assessment on a real drained flood: water remaining
   0 on the re-scan, dwarves accounted for, buildings assessed.
6. Severity tiers and rise-rate thresholds are reasoned, not
   measured — no flood has ever been observed live on the fort.
   The first live flood is the measurement; record what it shows
   and correct the thresholds if it disagrees.

## What is deliberately NOT wired

- No lever link call (blocked, see above).
- No `drain-aquifer.lua`, no `liquids.paint`.
- No per-tick water scan (too slow; designations cadence only).
- No wall-build action, no burrow-create (both need their own
  tracks).
- The general hazard pattern: detection clusters any liquid and
  the response shape is the same for any liquid; only the drain
  step is water-specific (magma is sealed, not drained). Fire /
  cave-in reuse this shape when they are added — not a one-off
  flood hack.
