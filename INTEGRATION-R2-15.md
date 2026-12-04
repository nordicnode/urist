# INTEGRATION-R2-15 — burrows / rooms / zones

Track: R2-15 (gap register: "room assignment has no code;
burrows have no DFHack create"; `create_zone` exists).
Branch: `track/r2-15-burrows`. Status: wired in-repo by this
track (2026-12-04); coordinator owns the merge gate + live
proof on S2. Worktree root already holds `INTEGRATION.md`
(R2-1's note), so this is a separate file — same precedent
as R2-4, R2-5, R2-8, fortress history, trading, military,
hospital, traps, wells, flood.

## What the track built

`src/dfagent_harness/burrows.py` — pure logic, zero harness
imports, no DFHack/RPC calls. `tests/test_burrows.py` — 125
tests. Lua helpers: `probe_burrows.lua` (observe reader),
`act_burrow.lua` (create), `act_alert.lua` (raise/lower).
`tests/test_burrows_live.py` — 6 live tests (run against a
scratch fort on RPC 5003; see the docstring for the restore
rule). This file — the wiring record below.

API (all pure, all fail loudly on malformed input):

* `design_burrow(name, rects, purpose, *, inside_only,
  active)` — "safe" defaults to defined-but-unassigned
  (`active=False`); "work" defaults to active. Rects may be
  multi-z and non-contiguous (wiki). NOTE: there is NO
  suspended state in 0.47.05 (see findings) — "safe" means
  nobody is assigned yet, not "suspended".
* `burrow_covers(plan, pos)` — tile inside any rect?
* `burrow_needs_check(plan, state)` — food / drink / beds /
  dining / worship (+ workshops for "work"). Unknown is
  `None` with a reason, never 0.
* `assign_dwarves(plan, citizens, squad_member_ids=None)` —
  "safe" assigns civilians only; soldiers excluded because
  military orders override burrows. Squad membership unknown
  is reported, never silently included.
* `assignment_risk(assignment, plan, needs)` — the safety
  gate: an active burrow missing food/drink, or with soldiers
  not excluded, is a decision owed to the model. Unassigned
  is safe to define (it restricts nobody). The harness never
  auto-activates.
* `design_alert(burrow_name, *, alert_name="Shelter Alert")`
  — the civilian-alert plan: raise restricts ALL civilians
  to the named burrow; lower returns to "Inactive".
* `room_rank(room_type, value)` — the 8 wiki ranks (0 / 100 /
  250 / 500 / 1000 / 1500 / 2500 / 10000), verbatim names.
* `assign_rooms(rooms, citizens, priority=None)` — PROPOSALS,
  not facts: the room-designation write route is UNVERIFIED.
  Best bedroom first, owners keep their rooms, communal
  (dining / office) rooms reported not assigned.
* `room_needs(rooms, citizens, officials=None)` — bedrooms
  needed, dining hall present, offices needed (officials must
  be caller-supplied; the observe state has no office field).
* `plan_zone(zone_type, pos, width=5, height=5)` — the
  `create_zone` argument shape, validated against the 11 live
  `ZONE_KINDS`.
* `zone_inventory(buildings, zones=None)` — counts by kind;
  without a caller-supplied `zones` list, Civzone kinds are
  "unknown", never guessed.
* `zone_needs(state)` — hospital needed when patients > 0,
  pen/pasture when animals > 0, meeting_area always; the rest
  report no trigger.
* `BURROW_DUMP_LUA` / `ROOM_DUMP_LUA` + `parse_burrow_dump` /
  `parse_room_dump` — the live probes. `BURROW_DUMP_LUA` is
  byte-identical to `probe_burrows.lua` (drift-guard test
  enforces it); `parse_burrow_dump` also parses alerts,
  `civ_alert_idx` and the next ids, and accepts both the raw
  probe shape (top-level `ok`) and the nested observe-section
  shape (no `ok` key).
* `summarize(state)` — one-call brief (burrows / rooms /
  zones + one-line brief); absent data is "unknown".
* `burrow_snapshot_lines(state)` — assembler lines: one per
  burrow (capped at 3) + one civilian-alert line (max 4).

## Wiring done by this track (in-repo, verified live)

1. **Observe: `burrows` section** (`observe.py`: SECTIONS,
   `_SECTION_LUA`, `_LUA_PROVIDES`). `probe_burrows.lua`
   nests everything under one top-level `burrows` key so
   `collect` exposes it as `state["burrows"]` (the
   parse_burrow_dump input shape). FAST section. NOTE: Lua
   lists must be built with `dfh_arr()` (json.lua) — a plain
   `{}` encodes as a JSON object with "1"/"2" keys, not an
   array (caught live: `alerts` came back a dict and
   `set_civilian_alert` died with `KeyError: 0`).
2. **Actions** (`actions.py`): `create_burrow(client, burrow_name,
   rect, *, assign_all_citizens, citizen_ids,
   limit_workshops)` and `set_civilian_alert(client,
   burrow_name=None, *, alert_name)` — both registered in
   `ACTIONS`, both verify by re-reading the burrows section.
   `create_burrow` validates the rect (6 ints, one z-level)
   and the citizen ids Python-side; `set_civilian_alert`
   with `None` lowers the alert.
3. **Postcondition** (`postcondition.py`):
   `_check_create_burrow` (new burrow with the name, tile
   count and unit ids) and `_check_set_civilian_alert`
   (raised entry name + burrow id, or lowered to Inactive),
   both registered in `_CHECKS`.
4. **Assembler** (`assembler.py`): `_burrows(state)` +
   `_guard("burrows", ...)` + `_section("burrows", ...)`
   after "levers" (75-token budget, first-line cut) +
   display-name mapping. Missing section renders
   unavailable, never "none defined".
5. **Catalog + decision defaults** (`catalog.py`,
   `decision_llm.py`): both actions listed, with params /
   constraints / examples; `create_burrow` is
   ("threat", 3), `set_civilian_alert` is ("threat", 2).
6. **Docs**: `ADVANCED_MECHANICS.md` §7 rewritten as
   VERIFIED; `MILITARY.md` §6.2/§6.3 rewritten (no suspend,
   alert construction verified); `PLANNER.md` status table
   row updated; `planner.py` docstring updated ("creation
   proven live 2026-12-04 ... no planner rule emits shelter
   steps yet"). No README change (coordinator decides at
   the gate).

## Wiring NOT done (coordinator / follow-up)

* **`daemon.py::_planner_tick` prompt wiring**: call
  `burrows.summarize(state)` and put the brief in the
  prompt; call `room_needs` / `zone_needs` for the needs
  section; call `burrow_needs_check` + `assignment_risk`
  for any burrow the model proposes, and journal a refusal
  when `assignment_risk` returns safe=False. The daemon
  NEVER auto-activates a burrow or assigns a room — the
  model decides on the proposal. (Was item 1 of the old
  wiring list; still open.)
* **`server/` — `GET /v1/burrows`** returning the module's
  `summarize` output plus the full room / zone lists, with
  the same filters as `history` (by kind, by dwarf).
  Needs an OFFLINE test that hits it (AGENTS.md gate).
  (Was item 6; still open.)
* **Planner shelter rule**: no planner rule emits
  `create_burrow` / `set_civilian_alert` yet. The model
  calls the actions directly. A rule (threat → shelter)
  is a follow-up, not this track.
* **Room write route**: still UNVERIFIED (see findings).
  `assign_rooms` stays proposals-only; no `assign_room`
  action exists.
* **`buildings.lua` zone_kind extension**: already present
  (buildings.lua emits `zone_kind` since R2-11) — no work
  needed here.

## What the live probe settled (scratch fort, 2026-12-04)

Run on the region2 clean base (7 citizens), scratch DF RPC
5003, display :96. Probe scripts live in
`scratch/r2-15-burrows/` (main checkout, not the worktree).

1. **Burrow dump / container.** `df.global.world.burrows`
   does NOT exist (access throws). The container is
   `df.global.ui.burrows.list`; `df.burrow:new()` exists.
2. **UI defaults.** A UI-created burrow ("Burrow 1", id 0)
   reads fg_color=11, bg_color=3, tile=43 ('+'),
   limit_workshops=0, name="". These are the defaults
   `act_burrow.lua` copies — nothing else was guessed.
   `limit_workshops` is an INTEGER (assigning a bool raises
   "integer expected" — probe22).
3. **Burrow create.** `df.burrow:new()` + id from
   `ui.burrows.next_id` + insert into `ui.burrows.list`
   works. 121 tiles over an 11×11 rect via
   `setAssignedTile` (spot checks correct, `listBlocks` =
   4); 7 citizens via `setAssignedUnit` (`unit.burrows`
   populated); tiles highlight cyan '+' in the `w` screen;
   the `w` list number beside a name is the UNIT count.
4. **No suspend.** `df.burrow` has exactly ten fields and
   NO active/suspended flag; `Ui_TBurrows` has none either,
   and the `w` screen has no suspend control. Assignment
   (or the alert) is the on/off switch. `design_burrow`
   "safe" semantics and `assignment_risk` reason strings
   were revised accordingly.
5. **Alerts.** A fresh fort already has id 0 "Inactive"
   and id 1 "Active/Training"; `civ_alert_idx` is the
   INDEX (0 = Inactive, NOT -1). New entries are built by
   `df.new()`-copying the "Inactive" template (the copy
   inherits its burrows — clear first), then id/name/
   burrows overwritten + insert + `next_id` bump.
6. **Alert restriction, behaviourally proven.** Alert
   raised on the shelter burrow: an outside dig went
   unworked for 1009 ticks while an inside dig completed
   and all 7 citizens sat idle inside the rect (gamelog:
   "cancels Fish: Forbidden area", "cancels Dig:
   Inappropriate dig square"). Alert lowered: the same
   outside tile was dug within 999 ticks, citizens
   dispersed. (The outside designation was consumed with
   no lasting Dig job while the alert was up — observed,
   mechanism not over-claimed.)
7. **Save/load.** Burrow (name, colours, symbol, 7 units,
   4 blocks, tile spot) + alert (burrows, `civ_alert_idx`)
   + next ids all survive quicksave + relaunch. Quicksave
   only lands while unpaused; `load-save` from dwarfmode
   fails — quit/relaunch instead.
8. **Rooms (stretch, INCOMPLETE).** `world.rooms` does not
   exist. The fort had 0 beds placed and 1 loose BED item —
   but it is a MOOD ARTIFACT in limbo (not in stock), so
   `build_furniture Bed` fails precondition and no bedroom
   could be designated. The room write route remains
   UNVERIFIED. Also: a `queue_job make_bed` at the
   carpenter's sat unclaimed for 360 s unpaused with the
   alert OFF and an idle carpenter — reason undetermined,
   recorded as a finding, not chased.
9. **Struct notes.** `block_x/y/z` are an offset frame, not
   block coords (local (5,5) → 2489/2330/146); read back
   only via `isAssignedTile`/`listBlocks`.
   `MapBlock.block_burrows` head node is a sentinel (no
   item); real entries follow via `.next`.
   `BlockBurrow.tile_bitmask` is not `[0]`-indexable from
   Lua — use `isAssignedTile`/`isAssignedBlockTile`.
   Tile-shape reads must use `df.tiletype.attrs[tt].shape`
   (and a real wall needs a tiletype name containing
   "Wall" — tree trunks have shape WALL).

## Live proof bar (R2-15 closes when all of these hold)

1. ~~A safe burrow is created, kept suspended, then
   activated on a threat~~ — REWRITTEN: no suspend exists.
   Proven instead: a safe burrow is created unassigned
   (restricts nobody), citizens are assigned / the alert is
   raised on a threat, and the alert restricts all
   civilians (probe step 6 above). ✅ (scratch; S2 proof
   is the coordinator's live-proof turn.)
2. A work burrow limits a named group's jobs to its area
   (verified by a job accepted inside and a job outside
   refused / not taken). NOT proven by this track — open.
3. A bedroom is assigned to a dwarf and reads back with
   that owner (room write route). NOT proven — open (no
   bed obtainable on the scratch fort; see finding 8).
4. A hospital zone created via `create_zone` is reported
   with its kind by `zone_inventory` (zone_kind extension).
   The extension already exists (R2-11); this track did
   not re-prove it — coordinator to confirm at the gate.
5. `GET /v1/burrows` returns the live burrows / rooms /
   zones from a real daemon state dir. NOT built — open
   (see "Wiring NOT done").

## Findings for the coordinator (not wiring, just facts)

* The `dfhack.burrows` module has NO create/delete — only
  find/clear/assign on an existing burrow. The `burrows`
  plugin adds rename/copy/set-by-keyword — still no create.
  Creation is raw-struct construction (VERIFIED, see
  above); there is no delete — a created burrow stays,
  empty or not, so the harness must never create one
  speculatively.
* Rooms are designated from furniture, not zones; the room
  write route is UNVERIFIED. `getRoomDescription` is
  read-only.
* The flood track (R2-14) notes its isolate/rescue steps
  are decision-owed partly because there is no
  burrow-create — that half is now closed on the creation
  side; the live create probe is done.
* `ROOM_RANKS` thresholds (0/100/250/500/1000/1500/2500/
  10000) and names are verbatim from the wiki "Zone" page.
  Room VALUE is the game's number; this module never
  computes a value from furniture.
* UI-driving notes from the probes (for future tracks):
  `gui.simulateInput(screen, <D_* binding>)` works; raw
  letter keys do not trigger bound actions. The burrow
  screen is a dwarfmode mode, not a viewscreen
  (`getCurViewscreen()` stays `viewscreen_dwarfmodest`).
  Game simulation barely advances while the `w` screen is
  open — always exit UI screens before unpaused waits.
