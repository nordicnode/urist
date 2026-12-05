# INTEGRATION-R2-18 — smooth + engrave designations

Track: R2-18 (ADVANCED_MECHANICS §5 "Engraving").
Branch: `track/r2-18-engraving`. Status: wired in-repo by this
track (2026-12-04); coordinator owns the merge gate + live
proof on S2. Worktree root already holds `INTEGRATION.md`
(R2-1's note), so this is a separate file — same precedent
as R2-4, R2-5, R2-8, R2-15, R2-17.

## What the track built

`designate_smooth` + `designate_engrave` actions (Lua +
Python wrapper + ACTIONS dispatch + catalog NOTES +
ACTION_DEFAULTS rows + postcondition checks that verify the
designation is observably present on re-read, the same bar as
the burrows re-read verification). The observe `designations`
section now decodes smooth by value, so the model can see what
is designated smooth vs engraved. This file — the wiring record
below.

## Wiring done by this track (in-repo, verified live)

1. **Lua helpers** (`src/dfagent_harness/lua/`):
   `act_smooth.lua` (set/clear smooth/engrave designations in a
   rect, atomic preconditions, block flag +
   `checkDesignationsNow`) and `probe_smooth.lua` (targeted
   read-back: `smooth_total` / `smooth_count` / `engrave_count`
   / `unallocated`).
2. **Actions** (`actions.py`): `designate_smooth(client, box,
   mode="smooth"|"clear")` and `designate_engrave(client, box,
   mode="engrave"|"clear")`, sharing `_designate_smooth_impl`.
   Both registered in `ACTIONS` and `__all__`; `SMOOTH_VALUES`
   maps kind → int. Both verify by re-reading the probe while
   paused and flag `process_dig` after a set (same as dig).
3. **Observe** (`lua/designations.lua`, `observe.py`): the full
   scan now emits `smooth_by_value` (`{value: 1, count}` smooth,
   `{value: 2, count}` engrave); the text render shows the split.
   `docs/OBSERVE.md` updated.
4. **Postcondition** (`postcondition.py`):
   `_check_designate_smooth` (value-1 count increases) and
   `_check_designate_engrave` (value-2 count increases), both
   registered in `_CHECKS`. A section without the by-value
   split is UNVERIFIABLE for a set (the undifferentiated
   `smooth_total` cannot tell smooth from engrave); clear only
   needs the total to decrease. Both checks are global deltas,
   not per-box — the reason says so, as with dig.
5. **Catalog + decision defaults** (`catalog.py`,
   `decision_llm.py`): both actions listed, with params /
   constraints / examples; both are ("expansion", 5). The
   engrave NOTES name the smooth-first rule, the DETAIL labor,
   and the no-happiness rule. The compact-catalog caps were
   re-measured (driver 37,072 chars at 30 actions →
   `CATALOG_MAX_CHARS` 38800; live 33,934 → test pin 36000).
6. **Docs**: `ADVANCED_MECHANICS.md` §5 rewritten as VERIFIED
   with the probed values; `ACTIONS.md` has the new sections;
   `STONEWORKING.md` §11 corrected (DETAIL labor, no happiness
   claim). No README change (coordinator decides at the gate).

## What the live probe settled (scratch fort, 2026-12-04)

Run on the region2 clean base (7 citizens), scratch DF RPC
5002, display :97. Probe scripts live in
`scratch/r2-18-engraving/` (main checkout, not the worktree).

1. **The enum that isn't.** `df.tile_smooth_designation`
   does NOT exist (the global is nil). `designation.smooth`
   is a PLAIN INTEGER: 0 = none, 1 = smooth, 2 = engrave.
   Source: DFHack's own quickfort dig module
   (`hack/scripts/internal/quickfort/dig.lua`, `values_run`),
   confirmed by live writes. `pairs()` does not enumerate
   DFHack enums at all (fixture source note) — index by name
   or number instead.
2. **Smooth, floor.** smooth=1 on natural stone floor
   (94,100,175): read-back 1, DetailFloor job in ~1 s, tile
   `StoneFloorSmooth` / SMOOTH in ~7 s. Re-proved on
   (99,96,175). Designation consumed when the job spawns
   (`d.smooth` reads back 0 afterwards).
3. **Smooth, wall.** smooth=1 on natural mineral wall
   (93,92,175): DetailWall job in ~1 s, tile SMOOTH in ~7 s.
   Re-proved on (94,91,175).
4. **Engrave.** smooth=2 on the smoothed floor (94,100,175):
   DetailFloor job in ~1 s, an Ordinary engraving
   (`df.global.world.engravings`, artist unit id, quality
   Ordinary) at the tile in ~7 s. Re-proved on (99,96,175).
   Job type follows tile SHAPE (wall vs floor), not
   smooth-vs-engrave.
5. **The game does NOT enforce smooth-first (the finding
   that shapes the action).** smooth=2 on rough stone floor
   (100,99,175) spawned DetailFloor job 94, which completed
   as `StoneFloorSmooth` with NO engraving. The designation
   is consumed at spawn, so the dwarf smooths and the
   engraving never happens. The action therefore refuses a
   rough tile as a precondition instead of silently
   producing a smooth instead of an engrave.
6. **Engraving struct.** `df.engraving` fields: `pos`,
   `tile`, `quality`, `artist`, `art_id`, `flags`. There is
   NO `id` or `name` field (the first mechanism-probe run
   died on `e.id` — caught before any code was written).
7. **Labor.** 0.47.05 has ONE stone-detailing labor, DETAIL
   (value 12, skill DETAILSTONE) — not separate Stonecutting /
   Engraver labors. One citizen on the clean base (Rakust
   Cattenaval, id 5408) already has it enabled.
8. **Read-back CAN distinguish.** `d.smooth` 1 vs 2 are
   distinct ints in a different field from `d.dig`, so the
   observe section decodes smooth vs engrave vs dig — the
   brief's "if the observe section cannot distinguish, say
   so" does not trigger.

## Live proof bar (R2-18 closes when all of these hold)

1. A smooth designation lands on a natural-stone floor and
   wall, verified on re-read while paused (the action's own
   contract). ✅ (scratch, via `tests/test_engraving_live.py`;
   S2 proof is the coordinator's live-proof turn.)
2. DetailWall/DetailFloor jobs spawn at the designated tiles
   and complete (tiles SMOOTH). ✅ (scratch; same file.)
3. An engrave designation on a smoothed tile spawns a
   DetailFloor job and an engraving appears at the tile. ✅
   (scratch; same file.)
4. Engrave on a rough tile is refused (precondition), never
   silently smoothed. ✅ (scratch; same file + mechanism
   probe step 5 above.)
5. The `designations` section distinguishes smooth from
   engrave designations on re-read. ✅ (scratch; same file.)

## Wiring NOT done (coordinator / follow-up)

* **Planner smooth rule**: no planner rule emits
  `designate_smooth` / `designate_engrave` yet. The model
  calls the actions directly. A rule (room development →
  smooth) is a follow-up, not this track — the brief names
  it optional stretch, and the core (actions + read-back)
  is the deliverable.
* **Ghost-slab chain end to end**: slab making/engraving/
  placement is covered by bare-plain-jobs + this track's
  engrave action; the full chain's live proof is a
  coordinator matter, not this track's.
* **Room-value read-back**: smoothing raises room value,
  but the harness has no room-value read-back to verify
  the increase — the value numbers are wiki values, not
  live-measured. A room-value probe is a follow-up.

## Findings for the coordinator (not wiring, just facts)

* `df.engraving` has no `id` — any code reading
  engravings must key by `pos` (quickfort's
  `engravings_cache` does exactly this).
* The compact-catalog caps are measurement pins, not
  magic: driver 37,072 / live 33,934 at 30 actions
  (2026-12-04). The next action added will push the
  driver past 38800 again — re-measure, don't silently
  keep the cap (the tests say so in their comments).
* Scratch stack for this track: Xvfb :97 (PID 53071),
  DF RPC 5002, save `region2-00125-04-01` in
  `scratch/r2-18-engraving/df/`. Kill by PID only, never
  bare-pkill a display server.
