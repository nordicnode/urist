# INTEGRATION.md — G3: the game cancels the derived dig site ("Inappropriate dig square") and the planner retries it forever

Track: `track/g3-dig-site-cancelled` (base `680e7c4`, HEAD of
`origin/main`). Worktree:
`~/workspace/df-agent-harness-worktrees/g3-dig-site-cancelled`.
Status: **implemented + offline tests green; NOT proven live.**
G3 stays OPEN until the live-proof bar below runs (the
coordinator deploys + live-proves; this track does not touch the
live game, daemon, or DF processes).

## 1. Pinned mechanism (live evidence, S1 fort, 2026-12-02)

The embark wagon stands on the derived dig site. Everything else
follows from that one fact.

**Live probes** (read-only Lua via `scripts/lua_probe.py --port
5001`, probe files `scratch/g3_probe1.lua` / `g3_probe2.lua` on
Mikey's machine, run 2026-12-02 ~16:25 UTC and re-verified by
this track's probes the same day):

- Building #0 is type 32, `df.building_type[32]` = "Wagon", rect
  x94..96, y94..96, z55 — exactly covering the dig tile
  (95, 95, 55). It is the only building in the 13x13
  neighbourhood.
- Site tile live: GrassDarkFloor4 (FLOOR); below z54 SoilWall
  (solid); above z56 OpenSpace. Designation dig=0, no plant, no
  Dig job, no unit on it. 66 items piled on the tile (15 barrels,
  11 boxes, an anvil, etc.). Ring-2 tiles (93,95), (97,95),
  (95,93), (95,97) are all FLOOR, no plant / building / items.
- Stockpile #1 is at x93..97, y82..86, z55 — does not cover the
  site. (Probe 1's empty stockpile list was a probe bug:
  `tostring(b:getType())` yields numeric strings like `'32'`, so
  the `:lower() == 'stockpile'` filter never matched; probe 2
  with `df.building_type[t]` names corrected this.)

**Cancel evidence** (files read on his machine):

- `events.jsonl` has exactly 3 `job_cancelled` events (evt-11041
  tick 41247 pos [94,95,55]; evt-11198 tick 74465 pos [113,94,55];
  evt-11363 tick 115659 pos [123,93,55] — the pos is the dwarf's
  position, not the job site) with text "Fikod Bâsenlorbam,
  manager cancels Carve Downward Staircase: " (reason empty in
  the announcement). The reason arrives as separate `report`
  events: "Inappropriate dig square." at ticks 40335 / 72935 /
  111035 (report_index 3/6/10, source "eventful").
- Journal `journal.db` decisions table: dig decisions
  7/11/17/19/24/28/30/35/38/43/45/46/48/52/53/54/57/58/59/61/62/
  63/65/67/68/70, all box `[95,95,55,95,95,55]` mode down-stair,
  surface_z 55, entrance [95,95]. Decision 19 (tick 38341):
  "Dig job 107 was not claimed by any miner within 30.0s: a
  citizen holds a pick but no miner claimed the job (picks in
  play: 2, on the ground: 0, held by a citizen: 1, forbidden: 0):
  box [95, 95, 55, 95, 95, 55] down-stair: designation gone but
  terrain unchanged — (x95, y95, z55) still floor, want passage".
  Decisions 30/35 identical for jobs 232/289. Decisions 24/43:
  "designation set (1 tiles) but no Dig job appeared at their
  tiles within 60.0s". Decision 11 (tick 22940): site check
  refused — "tile at z55 is plant, not a floor or passage".

**The mechanism, in one paragraph:** `derive_dig_site` clamps
the Surface bbox centre — the embark centre, where the wagon
lands — so it deterministically returns the wagon tile
(95, 95, 55) every attempt. Fikod claims the Carve Downward
Staircase job and the game cancels it ("Inappropriate dig
square": a dig designation on a tile a building stands on).
The cancel takes the job AND its designation while the terrain
stays unchanged, so by the time the 30 s claim watch polls, the
job is gone and the watch reads "no worker" — a slow claim.
And the loop detector's "slow claim" cause never holds a block
(`planner.py`: a "citizen holds a pick but no miner claimed the
job" reason NEVER holds a block), so the planner retries the
identical doomed site indefinitely. 8 failed digs, 0 stone.

**Cancel signature** (job gone + designation gone + terrain
unchanged = game cancel; a never-claimed job keeps its job
entry and designation — the decisions 24/43 shape). The wiki
corroborates: stairs cannot be created through stockpiles /
buildings.

**Hypotheses ruled out:**

- **Shrub on the tile: NOT the cancel cause.** No plant on the
  site tile at probe time; 14 plant tiles in the 13x13 hood,
  none at (95,95). A shrub explains decision 11's refusal and
  possibly the 24/43 no-spawn shape (circumstantial only — the
  tile alternates plant/clear as shrubs grow and gathering
  clears them), not the cancels.
- **Stockpile covering the site: dead** (see rect above).
- **Below-tile rule: dead** (z54 is solid SoilWall).
- **The item pile / sleeper on the tile:** unproven either way;
  the wagon alone fully explains the cancels, and the fix moves
  the dig off the wagon tile. If a dig still cancels on a
  building-free tile, the pile is the next suspect — but there is
  no evidence for it now, and none is asserted.

**Residual known gap:** if the derived tile has a shrub,
`check_dig_box` refuses it as "plant" and the existing
fail-closed plant branch blocks it for the run (pre-existing
behaviour, unchanged by this fix).

## 2. Fix summary

Five source files, minimal and root-cause (no dig-now, no
routing around the dig action, claim timeout untouched at
30 s):

1. **`digging.py`** — new `DIG_CANCELLED_REASON = "cancelled by
   the game"` (must never contain either claim-watch phrase).
   New `_building_covering(buildings, x, y, z)` (validated like
   `_site_occupied`; None / non-list = unknown, never a refusal;
   malformed entries skipped). New `_nearest_uncovered_tile`
   (Chebyshev rings from centre, ties by Euclidean distance then
   x then y, deterministic). `check_dig_site(..., buildings=None)`
   refuses a covered tile, naming type + id (e.g. "Wagon #0")
   with `detail["building"]`. `check_dig_box` threads it
   through. `derive_dig_site(..., buildings=None)` picks the
   nearest building-free tile — on S1: (93, 95, 55) — and raises
   ValueError if none is free. No buildings data = old centre
   behaviour.
2. **`actions.py`** — `dig_to_completion(..., buildings=None)`
   passes buildings to `check_dig_box`. New module helpers
   `_pick_census` / `_census_text` (failed census = "unknown",
   never zeros; shared by both failure branches so they cannot
   drift). `_claimed()` now returns `{"cancelled": v}` when the
   job is gone + verify not complete + `designations_left == 0`,
   `{"completed": v}` when complete, else None. New cancel branch
   returns reason `Dig job {id} was cancelled by the game: job
   and designation both gone, terrain unchanged — {verify reason}
   {census}` with `detail["cancelled"]=True`, containing neither
   claim-watch phrase. `act()` pops `buildings` and forwards it
   only to actions accepting it (mirrors `entrance`).
3. **`planner.py`** — `decide()` adds `"buildings":
   s["buildings"]` to all four dig Decision kwargs (up-stair,
   room, down-stair, deep). `_cause_still_holds` gains a cancel
   branch BEFORE the slow-claim branch: the block holds while a
   building overlaps the site (`_site_occupied`), clears when the
   building is gone; fails closed on missing / malformed / empty
   buildings or an empty site. Docstring updated.
4. **`daemon.py`** — `_derive_dig_site` passes `buildings` from
   `state["buildings"]["list"]` (missing / malformed section →
   None → old centre).
5. **`diagnose.py`** — dig section, new "cancelled" branch
   FIRST: fix says pick a different site, do not re-designate
   the same tile, use `digging.derive_dig_site`.

**Deliberate scope decisions:**

- The HTTP route (`server/routes_actions.py`) was NOT changed —
  it has no reliable buildings source (the poller's `last_state`
  is lite, no buildings — `daemon.py:3656`). Model-driven digs
  run the check without building data and rely on the
  claim-watch cancel distinction as the backstop.
- Wagon deconstruction is out of scope (no action for it in G3;
  the fix moves the dig off the wagon).
- **Branch-ordering proof (self-review gate):** the cancel
  reason cannot be shadowed — it contains none of "site not
  free" / "overlaps" / "occupied" / "stale building", no entrance
  phrase, does not match the stress regex (`^cancelled by .+
  \(stress category [01]\)$`), and `stress_cause` only rewrites
  empty / unknown reasons. The cancel branch sits before the
  slow-claim branch, and the cancel reason contains neither
  claim-watch phrase. `s["buildings"]` is a list
  (`planner.py:304`, `buildings.get("list") or []`), matching
  what `_building_covering` and `_site_occupied` expect; the
  daemon passes the same `.get("list")` shape. No Lua job shape
  carries a `"cancelled"` key, so `_claimed`'s marker dicts
  cannot collide with a real job dict (same idiom as the
  pre-existing `{"cancelled": True}` construction-job pattern).

## 3. Tests

Offline tests with fixtures grounded in the live-observed
values above (exact cancel strings, exact site tiletypes, job
ids 107/232/289, wagon rect x94..96/y94..96/z55, pick ids 6785
held by Fikod / 6698 loose, decision-19 census 2/0/1/0 and
verify text, loop-detector rows):

- `tests/test_digging.py`: `_s1_wagon()`, `_s1_col()`,
  `_s1_areas()` fixtures; wagon refusal (names "Wagon #0",
  detail building), same tile OK without buildings,
  malformed / other-z / beside-stockpile cases; wagon box
  refused with tile [95,95,55], (93,95,55) passes; derive off
  wagon → stairs (93,95,55), room (90,92,54,96,98,54), reason
  "moved off"; centre without buildings → (95,95,55);
  all-covered bbox → ValueError.
- `tests/test_actions.py`: cancel test with live decision-19
  values (job 107, box (95,95,55), census 2/0/1/0, verify text
  "designation gone but terrain unchanged — (x95, y95, z55)
  still floor, want passage"); asserts cancel marker present,
  both claim phrases absent, census in reason/detail,
  `detail["cancelled"]` True, `took_ms < 10000`; control test
  (job gone, designations_left 1) → NOT a cancel, slow-claim
  reason instead.
- `tests/test_planner.py`: `test_cause_still_holds_cancelled_dig`
  — wagon overlapping site holds; stockpile-only list clears;
  empty list / missing section / malformed list hold;
  non-spatial record holds; reason contains neither claim phrase.
- `tests/test_diagnose.py`: cancel reason → fix names a
  different site + `derive_dig_site` + "Do not re-designate".
- `tests/test_daemon.py` (`DigSiteTests`): stair moves off wagon
  → (96,97,55) (areas bbox 0..192 centres at (96,96); ring-1
  free tiles (97,96)/(96,97) tie at distance 1, lowest x wins →
  (96,97)), room (93,94,54,99,100,54); control with centre-only
  building entry → (96,96,55).

**Results:** full offline suite (exact AGENTS.md invocation,
main repo venv, from the worktree): **3942 passed, 2 skipped,
13 deselected, 887 subtests passed in 177.95s** (exit 0).
Ruff: `ruff check src tests scripts` — **all checks passed**.

## 4. Live-proof bar (coordinator runs after gate + merge + deploy)

1. A dig lands live on S1 with the new code: a down-stair (or
   room) is designated off the wagon tile, claimed, and
   completes — **stone > 0** in stocks afterwards. The derived
   site must not be (95, 95, 55) while the wagon stands there.
2. The journal reason distinguishes cancel from unclaim: if any
   dig still fails, its reason must say "cancelled by the game"
   (with `detail.cancelled`) when the game cancels it, and must
   NOT say that when the job was merely unclaimed.
3. The loop detector must not retry a cancelled site while the
   wagon overlaps it (no repeat of decisions 7–70's identical
   box after a cancel).

**What this track did NOT do (explicitly out of scope):** deploy
or restart the daemon, stop/start DF, mutate live state beyond
read-only probes, touch the VG-35 design doc, the G2 fix
branch, the VM Udibendok stack, or the daemon config.

**If the live proof still fails:** a live mutation test that
would pin the mechanism further is: designate a down-stair on
the wagon tile (95, 95, 55) with the OLD code path (or by hand
through the harness dig action) and confirm the game cancels it
with "Inappropriate dig square", then designate the derived
(93, 95, 55) tile and confirm it completes. That test was NOT
run by this track — it mutates live state and belongs to the
coordinator's live-proof run. If a dig still cancels on a
building-free tile, the item pile on the tile is the next
suspect to probe (clear the pile, re-designate, watch for a
cancel) — again a coordinator live test, not asserted here.
