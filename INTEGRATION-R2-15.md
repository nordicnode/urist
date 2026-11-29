# INTEGRATION-R2-15 — burrows / rooms / zones

Track: R2-15 (gap register: "room assignment has no code;
burrows have no DFHack create"; `create_zone` exists).
Commit: (filled in by the track on commit).
Worktree root already holds `INTEGRATION.md` (R2-1's note),
so this is a separate file — same precedent as R2-4, R2-5,
R2-8, fortress history, trading, military, hospital, traps,
wells, flood.

## What the track built

`src/dfagent_harness/burrows.py` — pure logic, zero harness
imports, no DFHack/RPC calls. `tests/test_burrows.py` — 102
tests. This file — the wiring points below.

API (all pure, all fail loudly on malformed input):

* `design_burrow(name, rects, purpose, *, inside_only,
  active)` — "safe" defaults to SUSPENDED (the safe pattern:
  define it, activate only on threat); "work" defaults to
  active. Rects may be multi-z and non-contiguous (wiki).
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
  not excluded, is a decision owed to the model. Suspended
  is safe to define. The harness never auto-activates.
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
  "unknown", never guessed (buildings.lua emits no zone kind
  today — see the Lua extension below).
* `zone_needs(state)` — hospital needed when patients > 0,
  pen/pasture when animals > 0, meeting_area always; the rest
  report no trigger.
* `BURROW_DUMP_LUA` / `ROOM_DUMP_LUA` + `parse_burrow_dump` /
  `parse_room_dump` — the live probes (see below).
* `summarize(state)` — one-call brief (burrows / rooms /
  zones + one-line brief); absent data is "unknown".

## Wiring points (coordinator does these at merge time)

1. **`daemon.py::_planner_tick`, after the state collect**
   (next to the diary / history blocks): call
   `burrows.summarize(state)` and put the brief in the prompt;
   call `room_needs` / `zone_needs` for the prompt's needs
   section; call `burrow_needs_check` + `assignment_risk`
   for any burrow the model proposes, and journal a refusal
   when `assignment_risk` returns safe=False. The daemon
   NEVER auto-activates a burrow or assigns a room — the
   model decides on the proposal.
2. **Observe: new `burrows` + `rooms` sections.** Run
   `BURROW_DUMP_LUA` and `ROOM_DUMP_LUA` as observe sections
   (same pattern as the other `*.lua` readers) so the state
   carries real burrows and furniture rooms. Until they land,
   `summarize` reports both as unknown.
3. **`buildings.lua`: `zone_kind` + rect for Civzone
   entries.** The hospital track's finding #1, repeated here
   because zone management hits the same wall: without it,
   `zone_inventory` can only count zones, not name their
   kinds. Small, named extension; the read-back shape is in
   `zone_inventory`'s `zones` argument.
4. **New actions — ONLY after the live probe (below).**
   `create_burrow` (raw-struct candidate), `assign_room`
   (write route TBD by probe), `activate_burrow` /
   `suspend_burrow` (active flag + `setAssignedUnit`). Each
   gets a `postcondition.py` checker (a `_check_create_zone`
   already exists — follow it). Do NOT wire any of these
   before the probe passes.
5. **`assembler.py` snapshot section** ("Burrows / Rooms /
   Zones", capped, exceptions only — the `summarize` brief
   plus the worst missing need). Do not put the full room
   list on the snapshot; the model queries `/v1/burrows`
   when it needs the detail.
6. **`server/` — `GET /v1/burrows`** returning the module's
   `summarize` output plus the full room / zone lists, with
   the same filters as `history` (by kind, by dwarf).
   Needs an OFFLINE test that hits it (AGENTS.md gate).
7. **`planner.py` docstring** — replace "burrow-based
   shelter (no working creation API)" once the create route
   is proven live; until then the note stays accurate.
   `military.py`'s response selection can propose the safe
   burrow (it already names the hospital step "unavailable";
   the same pattern applies here).

## What the live probe must settle (coordinator, after merge)

Run on the scratch fort (never the main fort first):

1. **Burrow dump.** Run `BURROW_DUMP_LUA` via dfhack-run.
   Record the burrows list and `create_probe`:
   `constructor_exists` and `has_name_field`. This settles
   whether `df.burrow:new()` exists in r8 at all.
2. **Burrow create attempt (only if step 1 says the
   constructor exists).** In a scratch Lua session: create
   a burrow via `df.burrow:new()`, insert it into
   `df.global.world.burrows.all`, name it `URIST-PROBE`,
   add one tile with `dfhack.burrows.setAssignedTile` and
   one citizen with `setAssignedUnit`, then re-run the dump
   and confirm it reads back. Leave it SUSPENDED (a
   suspended burrow behaves as deleted). If the insert
   fails or the burrow does not read back, the create route
   stays blocked and the module's "no working creation API"
   stands — record the error verbatim.
3. **Room dump.** Run `ROOM_DUMP_LUA`. Record the furniture
   rooms and `world_rooms`. Then designate one bedroom from
   a bed by hand (UI, once) and re-run the dump: what
   changed tells the coordinator where room ownership lives
   and what the write route must touch. Until that is known,
   `assign_rooms` stays proposals-only.
4. **Zone kind extension.** Add `zone_kind` + rect to the
   Civzone entries in `buildings.lua`, create a hospital
   zone via the (already proven) `create_zone` action, and
   confirm the read-back names its kind.

## Live proof bar (R2-15 closes when all of these hold)

1. A safe burrow is created, kept suspended, then activated
   on a threat: civilians are inside it, soldiers are
   excluded, and the activation names the burrow.
2. A work burrow limits a named group's jobs to its area
   (verified by a job accepted inside and a job outside
   refused / not taken — the wiki behaviour, checked live).
3. A bedroom is assigned to a dwarf and reads back with
   that owner (room write route proven by step 3 above).
4. A hospital zone created via `create_zone` is reported
   with its kind by `zone_inventory` (zone_kind extension
   proven by step 4 above).
5. `GET /v1/burrows` returns the live burrows / rooms /
   zones from a real daemon state dir.

## Findings for the coordinator (not wiring, just facts)

* The `dfhack.burrows` module has NO create/delete — only
  find/clear/assign on an existing burrow. The `burrows`
  plugin adds rename/copy/set-by-keyword — still no create.
  The raw-struct candidate (`df.burrow:new()` + insert)
  is the only route on the table, and it is UNVERIFIED.
* Rooms are designated from furniture, not zones; the room
  write route is UNVERIFIED. `getRoomDescription` is
  read-only.
* The flood track (R2-14) notes its isolate/rescue steps
  are decision-owed partly because there is no
  burrow-create — this track is the pure-logic half of
  closing that; the live create probe is the other half.
* The levers deep-dive (track/levers, commit 4eb2fb6) found
  two candidate link routes (LinkBuildingToTrigger job, and
  fake_linking data manipulation). Levers do not touch this
  module, but any burrow plan that needs a lever-linked
  floodgate inherits that gate.
* `ROOM_RANKS` thresholds (0/100/250/500/1000/1500/2500/
  10000) and names are verbatim from the wiki "Zone" page.
  Room VALUE is the game's number; this module never
  computes a value from furniture.
