# INTEGRATION.md — VG-53 ground-level fix: the surface is the highest corroborated building z, not the modal

Branch: `track/vg53-ground-level-fix`, base `origin/main` `864d54a`.
Offline track only — no live game touched, no live proof run. This
section is self-contained; the coordinator moves it to
`docs/integrations/INTEGRATION-VG53-GROUND-LEVEL.md` at merge time.

## The symptom (pinned live, coordinator log 2026-12-01 ~21:53 UTC)

On the scratch fort (Udibendok, region5), the diag journal row reads
`levels=[49] centre=(87, 87); z49: ok=True total=0 unmarked=0
brewable_unmarked=0; box=None` — z50 is NEVER probed, while a live
shrub census shows 2236 shrubs at z50 (1000 brewable, 1000 unmarked
brewable) and the real probe_plants.lua runs in 681 ms with ok=true.
The building census (dfhack-run, guarded per building) shows z49: 7
buildings (FarmPlots 2/3/5, Carpenters #7, Beds 9/10/11; Stockpile
#4's z unreadable by that probe because stockpiles have no
construction_stage field) vs z50: 5 (FarmPlot 1, Stills 12/13,
Craftsdwarfs 14, Kitchen 15). So placement_anchor's "most common
building z" returns 49, and the areas surface_z is also 49 (or
absent — levels=[49] only, so it adds nothing). The true surface is
z50 (all shrubs and trees at z50).

Root cause: the modal-building-z definition of ground level is
wrong for a dug-in fort — most buildings sit BELOW ground. This one
wrong level kills THREE things that all read surface_z from
_ground_levels (daemon.py:2981) via _derive_dig_site /
_derive_sites: (1) the gather box (_derive_gather_box probes z49,
finds 0 shrubs → None → VG-53 held logs, 0 gathers ever, LP-26 Run
B blocked); (2) the farm crop rule (planner.py ~2355: surface_z=49
→ no plot is underground relative to 49 → plump helmet never
matches → VG-54, 0 farm decisions in 902+ rows despite 50 plump
helmet seeds and a fallow underground plot 5); (3) likely the dig
site (dig decisions sit blocked — the §7.2 gate may be refusing
them on the wrong surface_z; see §5, unconfirmed).

## The change (behavior change, in the definition — not a probe or a rule)

One definition, changed in one place and used everywhere it was
already used. The ground level is now the HIGHEST CORROBORATED
building z: the highest z with at least two buildings on it, with
the modal as fallback when no level reaches two. All in
`src/dfagent_harness/spatial.py` (+ `placement.py`,
`daemon.py`, two comment-only lines in `store.py` /
`server/context.py`, + tests). No planner, materials, action, or
Lua change; the gather-box diagnostic row is untouched.

### 1. `spatial.ground_building_z(buildings)` (new, public)

Counts validated building centres per z (3-int list, a bool z is
not a level; anything else skipped — the list comes from the
observe state, i.e. Lua JSON, so it is untrusted input) and
returns the highest z with count >= 2, else the modal (max count,
first-inserted tie-break, as before), else None. The two helpers
it sits beside are `modal_building_z` (the fort's MAIN level —
kept, because ScoreContext.main_z wants exactly that) and
`max_building_z` (the highest building z — the gather probe's
last candidate, never the surface on its own).

### 2. `spatial._surface_z` — the areas pin

Priority is now the ground building z first (live state, so it
survives a clear_timeline wipe exactly the way LP-10's modal
did), then embark_z, then min citizen z, then the open-block
heuristic — everything below the first step unchanged. The
LP-10 tests still pass untouched (10 buildings at one z are
corroborated at that z). `derive_areas` carries the pin through
to `surface_z` as before; only its docstring changes.

### 3. `placement.placement_anchor` — the anchor

The buildings branch now takes its surface_z from
`ground_building_z` (already imported from spatial — no new
cycle) instead of its inline modal count. The centroid, the
from-point (nearest citizen), and the citizen / areas fallbacks
are unchanged. One fail-closed tightening: when every centre is
malformed (all bool-z), the old code counted a bool as a level
and returned it; the anchor now falls through to the citizen /
areas branches instead of returning a None level.

### 4. `daemon._ground_levels` — the candidate list

Levels, best first, deduped: [anchor (ground building z), areas
surface_z, modal building z, max building z]. The modal stays
probed so the gather box's richness comparison arbitrates
between the levels instead of trusting the first guess blindly
(if the anchor ever overshoots — a tower above the surface —
the shrubs at the true surface still get probed and win). The
max stays probed so a lone surface building's shrubs get
counted (see §4, known limitation). Only the FIRST level feeds
the dig site and (via _derive_sites / farm_site) the farm rule;
the gather box probes every level. The diag row is unchanged
and keeps logging every derivation — it is how the coordinator
live-proves this fix.

### 5. What did NOT change

- `placement.build_score_context` still computes `main_z` as the
  modal building z — correctly: main_z IS the main level (the
  dug-in level on a dug-in fort), a different concept from
  surface_z.
- The farm crop rule, the dig site derivation, the §7.2 gate,
  and the gather-box scoring are untouched — they were reading
  the wrong input, not computing wrong.
- No hardcoded level anywhere: no z=50 constant, no stale
  Athelunol-style fallback (LP-4 rule). Every level comes from
  the live building list.

## Candidate ground-level sources evaluated

| Source | Verdict | Why (code + live evidence) |
|---|---|---|
| (a) Surface area bbox z | REJECTED as primary | The Surface area is the flood region holding the fort centre; it spans the outdoor ground up to the hilltops. `spatial._surface_z`'s own docstring establishes the hills rise above the embark level (main fort: modal citizen z 180 on hilltops vs embark 175), so the bbox z1 is the hilltop, not the embark level. Also UNVERIFIABLE offline what Udibendok's Surface bbox z1 reads — the areas table in the scratch world.db is EMPTY (in-memory cache only) — so it cannot be the fix's evidence. Not used as a bound either: a hilltop bound constrains nothing. |
| (b) Max building z | USED, as a probe candidate only, NOT the primary | Works on Udibendok (50) but breaks on any building above the surface — a tower/roof, or a hill-slope workshop at surface_z + 1, which `find_sites` searches by default. As the primary it would overshoot unboundedly (a tall tower) and the overshoot fails OPEN: surface plots read as underground (wrong crops planted) and dig stairs in mid-air (gate refuses → dig blocked). As a later probe candidate it can only add shrubs to the richness comparison, never move the dig/farm level. |
| (c) Trees'/shrubs' z | REJECTED as the definition | No trees section exists in the observe state, and `probe_plants.lua` takes a single z — shrub z cannot define the levels to probe, it is circular. The shrubs stay what they are: the gather box's arbiter BETWEEN candidate levels (richest wins), not a source of levels. |
| (d) Embark / region surface level in state (`Store.earliest_unit_z`) | REJECTED as primary, kept as fallback | Store-derived and wipe-fragile (LP-10: pinned 170 vs 175 live on Erushtathtat). On Udibendok the daemon started mid-game, so the earliest samples are underground citizens at 49 — the same wrong answer. It stays exactly where it was: the fallback when the fort has no buildings yet. |
| (e) Min / modal citizen z | REJECTED | Citizens stand underground in a dug-in fort; the min is the deepest wanderer/miner and the modal is the hilltop (180 vs 175 live). Unchanged as the last fallbacks. |
| (f) CHOSEN: highest corroborated building z | PRIMARY | Buildings sit on the ground or in dug rooms below it, so the surface is the highest level the buildings corroborate. Two buildings at a level rule out the lone-tower / lone-hill-workshop failure; the modal fallback covers one- and two-building forts. Fixes Udibendok (50) and leaves every surface fort unchanged (all buildings at one z). |

## Tests

New: 4 `GroundLevelsTests` (daemon — dug-in levels `[50, 49]`,
surface fort collapses to `[175]`, no-buildings/no-citizens falls
back to areas, lone surface building still listed as `[49, 50]`),
1 dug-in `DigSiteTests` (stairs z50, room z49, surface_z 50),
1 dug-in `GatherBoxDiagTests` (z49 probe empty, z50 probe holds
the cluster → box `(95, 95, 50, 105, 105, 50)`, diag row
`levels=[50, 49]` with both per-level segments), 2
`test_placement_anchor` tests (dug-in → 50, lone tower ignored),
3 `TestSurfaceZPin` tests (dug-in pins 50 end to end through
`derive_areas`, lone building above ignored, single surface
building falls back to modal — pinned limitation), 1
`TestGroundBuildingZ` class (malformed-input table, 10 subtests:
non-dict entries, short centre, string coordinates, bool z, bool
x, missing/None centre, float z, mixed valid + malformed; plus
highest-corroborated-beats-modal and no-corroboration-falls-back),
2 `DecideFarmTests` (VG-54: dug-in fort plants plump helmet on
fallow plot 5 with surface_z=50; the old surface_z=49 never fires
— the exact live symptom, pinned so a regression fails loudly).
Renamed, same body: `test_modal_building_z_beats_stale_embark_z`
→ `test_ground_building_z_beats_stale_embark_z`.

Pre-existing tests that pin the derivation (unchanged, still
passing): all 7 `GatherBoxTests`, all 4 `GatherBoxDiagTests`,
all `DigSiteTests` (anchor-175-vs-areas-170 included), all
`TestSurfaceZPin` LP-10 tests, `test_placement_anchor_*`.

## Verification (offline, this worktree)

- Full offline suite (AGENTS.md invocation, final tree):
  **3808 passed, 2 skipped, 13 deselected, 858 subtests passed**
  (2 min 41 s). The +16 tests over the 864d54a baseline (3792
  passed, 2 skipped, 13 deselected, 848 subtests — the VG-53 diag
  merge's own count) are this track's: 4 GroundLevelsTests, 1
  DigSiteTests dug-in, 1 GatherBoxDiagTests dug-in, 2
  placement-anchor, 3 TestSurfaceZPin dug-in/tower/single, 3
  TestGroundBuildingZ (+10 subtests in the malformed-input
  table), 2 DecideFarmTests.
- `ruff check` on touched files: clean (ruff 0.17.6).
  (`ruff format --check` is not the repo gate — it also fails on
  untouched base files.)

## Live-proof bar (NOT run — for the coordinator)

Deploy on the scratch daemon (Udibendok) and read the scratch
journal + planner decisions:

1. `gather_box_diag` rows read `levels=[50, 49]` (not `[49]`)
   with the z50 segment showing the live shrub counts
   (`brewable_unmarked` in the hundreds) and `box=(…, 50, …)`
   non-None. The row is the proof the derivation changed.
2. A `designate_gather` decision executes on the box (VG-53
   closed: 0 gathers ever → a gather fires).
3. A `set_farm_crop` decision fires on plot 5 for
   MUSHROOM_HELMET_PLUMP and the plot's crop_index reads back as
   the plump helmet raw (VG-54 closed).
4. Regression: the scratch daemon ticks normally on the deployed
   code (new decision ids advance; no new `daemon_error` rows
   attributable to the change; the VG-53 held logs stop firing
   once the box exists).
5. Dig-site read (informational, not a pass/fail for this track):
   the derived dig site's stairs read z50 with the room at z49.
   Whether dig decisions then EXECUTE is a separate question —
   see §5.

## What this does NOT do / known limitations

- Does NOT confirm the dig-site block is fixed. The derivation
  now points at the right levels (stairs z50, room z49), but
  execution still depends on (a) a working dwarf — VG-49's
  breaking-point dwarf takes NO work jobs at all, so dig
  decisions may still sit unexecuted for that reason alone —
  and (b) the live §7.2 gate reading on the corrected site,
  which cannot be verified offline. If dig decisions still sit
  blocked after this deploy, the next check is the gate's
  refusal reason in the journal, not the surface level.
- Single-surface-building fort: with only ONE building on the
  surface and the rest dug in, the corroboration bar is not met
  and the anchor stays the modal (the dug-in level). The gather
  box still probes the lone surface level (max building z rides
  as a later candidate, richness wins), but the dig site and the
  farm rule read the modal until a second surface building
  corroborates the level. Pinned by
  `test_single_surface_building_falls_back_to_modal` and by the
  `[49, 50]` levels test — not silently wrong.
- Two-or-more buildings above the nominal surface (e.g. two
  hill-slope workshops at surface_z + 1) would overshoot the
  anchor by one. The gather box self-corrects (the modal stays
  probed, richness wins); the dig/farm levels do not. No such
  fort is observed; the diag row would show it as
  `levels=[<high>, <modal>, …]`.
- The Surface area bbox z1 on Udibendok was never read live
  (areas table empty in world.db) — the fix does not depend on
  it, and §(a) above records why it was rejected anyway.
- One extra shrub probe per tick on forts where the max building
  z differs from the anchor (tower forts, lone-surface-building
  forts): ~681 ms live per the diag track's probe timing. On
  normal and dug-in forts the levels dedupe to one probe.
