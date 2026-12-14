# PROOF — R2-21 irrigation remainder

Branch `track/r2-21-irrigation` off `origin/main` `1aba92d`.
VM only; live fort untouched. Scratch stack :184 / DF RPC
5084 / daemon HTTP 8864, df_dir
`scratch/r2-21-irrigation/df` in the main checkout, state
`scratch/r2-21-irrigation/state`, recorded in
`scratch/r2-21-irrigation/stack.json`. Probe: `probe.py` in
this folder (log + results in scratch).

## Audit (what was missing)

Irrigation was not attempted: no pond setting
(`pit_flags.is_pond` was never written), no mud read (docs
claimed mud unverifiable), `create_zone` could not place a
water_source zone on water or a pond over open space (its
floor site probe refused every tile), and the planner would
propose `build_farm_plot` on a dry-stone underground rect
for the game to cancel. FARMING_PLAN §7.1/§7.3 and §16
carried the UNVERIFIED marks.

## Live facts established first (experiment, same scratch)

Fresh reload of `gen2-region6-01050-0-01051-02-19`
(1051-03-01, tick 67718, 17 citizens, 3 buckets, 20
plump-helmet seeds; stone z53 under soil z54, surface z55,
west murky pool water on ramp tiles z53):

- Civzone carries `pit_flags.is_pond`. A pond zone on the
  stone floor itself spawns FillPond, dwarves fetch water,
  then cancel: "cancels Fill Pond: Inappropriate building."
  The pond must sit over open space above the target.
- Without a water_source zone, FillPond sat unclaimed
  4500 ticks; within ~200 ticks of a water_source zone over
  the pool it was claimed. The zone sits on the water tiles
  (ramp), not the bank — `create_zone` refused it
  ("tile 66,86 is RAMP").
- A 3x3 pond zone over channelled holes muddied only 6/9
  tiles in ~27000 ticks (pours land at the dwarf's edge,
  water spreads 1/7 and evaporates); deepest water 2/7.
  Per-tile pond zones are the bounded route.
- Mud is readable: `block_square_event_material_spatterst`
  mat_type 12, mat_index -1, amount per tile in 25-unit
  dustings (first pour 25, repeated pours to 150). Closes
  FARMING_PLAN §7.3.

## What landed

- `lua/probe_irrigation.lua` — per-tile shape/material/
  light/flow/liquid/mud/above-shape/building, wet ring,
  standable pour edge, free buckets, water_source zones
  with wet counts, pond zones, FillPond jobs.
- `lua/act_irrigation.lua` — create 1x1 pond zone over one
  tile (flags read back), remove pit_pond zone (refuses
  anything else, verified gone).
- `actions.irrigate` — preconditions refused before any
  write, each naming the fix (non-floor/non-stone-or-soil,
  building, magma, standing depth >= 2, no open space
  above a dry stone tile, no pour edge, no bucket, no wet
  water_source; soil-only rect refused as needing none).
  Soil tiles skipped, already-muddy rect idempotent.
  One tile pours at a time; pond zone removed when its
  tile muddies and on timeout/flood/error (verified);
  abort at 3/7 depth in rect or ring naming tile+depth;
  success only when mud reads back on every stone tile.
  Strict probe-payload validation (malformed table in
  tests).
- `create_zone` — water_source/pit_pond get kind-specific
  site checks (wet water tile required, magma refused;
  pond `is_pond=true` requires open space, wrong kind
  refused); act_zone.lua writes `pit_flags.is_pond`.
- `probe_site.lua` farm summary gains `mud_tiles`;
  daemon derivation carries `underground_farm_farm` and
  ranks soil+mud-ready rects first; planner (rule +
  safety-net + outcome escalation) proposes `irrigate`
  on a dry-stone underground rect instead of a doomed
  plot build, and the build once muddy. Outcome:
  irrigate classifies to the farm route, enabling (never
  recorded/ban-dropped). Catalog entry + create_zone
  notes; catalog cap 55,200 -> 57,100 (full 56,975 /
  live 56,152 measured, nothing omitted).
- Docs: FARMING.md irrigation section, FARMING_PLAN
  §7.1/§7.3/§16 UNVERIFIED marks closed.

## Live scratch proof (fresh reload, harness actions + HTTP)

Dig stairs (85,95) z55->z53, stone room z53 and soil room
z54 (86-90 x 93-97), all `dig_to_completion` ok. Then:

- `irrigate 87,94,53 3x3` refused: "tile (87,94,53) has
  FLOOR above it, not open space — channel the tile above
  (87,94,54)…". Channel 3x3 z54 ok (room stays dark).
- `irrigate` refused: "no active water_source zone holding
  water — FillPond is never claimed without one…".
- `create_zone pit_pond is_pond` on the floor refused
  naming "Inappropriate building".
- `create_zone water_source (66,86,53) 2x3` ok, zone #14,
  5 wet tiles, 3 buckets, pour edge 16.
- `irrigate` ok: **8/8 stone tiles muddy** (centre tile is
  soil, skipped), 15 FillPond jobs, deepest water 1/7,
  tick 76170 -> 83040, mud amounts
  [25,25,25,25,0,25,25,25,25], flow <= 1/7, ring dry,
  pond zones left: none.
- HTTP `POST /v1/actions/irrigate` 200 idempotent
  ("already muddy 8/8"); `GET /v1/catalog/irrigate` 200.
- `build_farm_plot 87,94,53` placed #23 on the mud, farm
  summary stone 8 / soil 1 / **mud_tiles 8** / dark;
  construction finished stage 3 (extra burst wait — the
  600-tick build budget expired with the planter busy).
- `set_farm_crop MUSHROOM_HELMET_PLUMP`: current-season
  refused honestly (14 days left, needs 25); summer set ok,
  9/9 tiles plantable, `poor_soil: false` (muddied stone
  full yield), dark. After the season turn a planted seed
  item read back on (87,94,53) with grow_counter 2 —
  crop growing on irrigated mud. Game left paused.

Remainder honesty: R2-21 stays OPEN (yield-stack
measurement, milk-completion, remaining design-doc
UNVERIFIED marks, per-animal history, work-animal/
restraint assignment per the register; irrigation itself
is done). Flood abort and timeout paths are unit-pinned
with live-shaped fixtures, not live-staged (staging a real
3/7 flood to prove the abort would be the hazard the
safeguard exists to prevent; deepest live water was 2/7
under an unmanaged 3x3 zone, 1/7 under the action).

## Tests / suite / teardown

- `tests/test_irrigation.py`: 39 passed (success sequence
  + zone removal, idempotent, mixed soil, 10 refusals
  writing nothing, bad params, flood/ring abort, timeout,
  malformed probe table, zone site rules, planner
  stone->irrigate / muddy->build, catalog/outcome).
- Offline suite (exact AGENTS.md invocation): 9282
  passed, 2 skipped, 13 deselected, 1973 subtests.
- Ruff clean.
- Teardown: `teardown_scratch.py teardown` rc=0 — daemon
  7648 SIGTERM graceful, DF 7466 SIGKILLed, Xvfb 845
  SIGTERM; stack DOWN, ports 5084/8864 free, :184 socket
  gone; `check` rc=0. (Live :99/5000/8766 were not
  listening at teardown time and were never touched; the
  other track's :183 scratch was left running.)
- Pre-push self-review: logged in HANDOVER entry.
