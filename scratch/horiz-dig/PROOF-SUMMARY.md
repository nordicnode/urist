# PROOF SUMMARY — horizontal-surface-dig-vanishing

Track: `track/horizontal-surface-dig-vanishing`, base `origin/main`
Scratch fort: Udibendok (region5-00243-12-18), RPC 5040, Xvfb :105.
All runs on scratch; the live daemon (8766) and live fort S2 were never touched.

## Root cause (found, not assumed)

The "surface stone outcrop" at (3,95,50) is a **tree trunk**, not stone:
tiletype `TreeTrunkPillar`, material `TREE` (enum 23), shape `WALL`.
`column.lua` classified any solid tile by material with a `stone` fallback,
so the trunk read as class `"stone"` and the gate passed a dig on it.
The game drops a dig designation on a tree-trunk tile **within ~1 tick of
unpausing** and queues an unclaimed **FellTree (chop) job** at the tile
instead — no Dig job, no cancel announcement.

## Reproduction (pre-fix, all on the scratch fort)

| run | tile | observation |
|-----|------|-------------|
| A | (3,95,50) | designation gone by t+2 s; 0 Dig jobs; 0 new reports; tile unchanged |
| B (paused control) | (3,95,50) | designation persists 60+ s while paused (tick frozen 9098) — vanish needs game ticks |
| C1 | (15,95,50) | vanished by t+1 s; 0 Dig jobs |
| C2 | (18,58,50), 2×2 connected block | vanished by t+1 s — rules out pillar isolation |
| C3 | (5,101,50) | vanished by t+1 s |
| E2/E2b | (3,95,50), all-job-types watch, 0.5–1 s polls | mining=0 throughout; only FellTree jobs at the tile |
| E3 | (20,95,50), fresh tile | 0 FellTree before; exactly one new FellTree job (id 13870, unclaimed) after designating; designation gone, tile unchanged |

Controls that carve fine: down-stair (7,87,50) floor→passage; down-stair
(2,76,50) floor→passage; up-stair (7,87,49) soil→passage (CarveUpwardStaircase
job 13863, worker 4931, t+1–6.4 s); underground horizontal dig (8,87,49)
soil→floor (Dig job 13867, worker 4931, t+1.0–8.6 s, carved by t+9.7 s).
Designation lifecycle: consumed at job creation (~0.5–1 s); carve ~7–9 s later.

Scan of z=50 WALL tiles (x0..95, y50..140): 177–180 tiles, nearly all
isolated; every one has a solid cap at z=51 (RAMP 88, WALL 73, BRANCH 19),
zero with open air above — no no-cap surface-wall test exists on this fort.
`probe_stone_scan.lua` is material-based (STONE/MINERAL only), unaffected.

FellTree jobs never leave `world.jobs` — each futile dig designation
leaves a permanent stale FellTree job behind.

## Fix

- `src/dfagent_harness/lua/column.lua`: solid tiles with material `TREE`
  now classify as `"tree"` (before the `stone` fallback).
- `src/dfagent_harness/column.py`: `describe_column` names it `"tree trunk …"`;
  `dig_down` words it `"tree trunk"`. `ground_level` needs no change (`tree`
  is not in its solid set, so ground level at a tree tile is now correctly
  one above the stone at z49).
- `src/dfagent_harness/digging.py`: `check_dig_site` refuses any mode on a
  tile whose class is `"tree"`, after the building check and **before** the
  hazards / §7.2 / §7.3 sections (non-tree tiles reach those exactly as
  before; §7.2 gate not weakened). A tree tile also no longer counts as an
  open/standable neighbour.
- `src/dfagent_harness/catalog.py`: model-facing constraint on
  `designate_dig` — surface "stone outcrops" may be tree trunks; a dig on
  one vanishes and the game queues a chop job, never a Dig job.
- `docs/ACTIONS.md`: finding recorded under `designate_dig`.
- Tests: 5 new in `tests/test_digging.py`, 4 new in `tests/test_column.py`.
- Compact catalog cap re-measured 43200 → 43300 (smelt-ore precedent:
  teaching the model needs is not trimmed to a nub). Compact 43212,
  omitted []; live 37257, omitted [] (live pin 37500 untouched).

## Verification (post-fix, scratch fort, `verify-fix.py`)

1. Column (3,95) live: z50=`tree`, z51=`tree`, z49=`stone`, ground=50,
   profile "tree trunk z51..z50".
2. Gate refuses `dig` on (3,95,50) with the tree reason (names FellTree);
   designations before=0, after=0.
3. `dig_to_completion` on (3,95,50) refuses: "dig site refused: tile
   (x3, y95, z50) is a tree trunk, not stone — …"; 0 designations.
4. Positive controls: down-stair gate passes on fresh floor (10,87,50);
   underground dig gate passes on (8,87,49).
5. Live catalog carries the tree warning (37257 chars, omitted []).

Suite (exact invocation): 6652 passed, 2 skipped, 13 deselected,
1487 subtests passed. Ruff: all checks passed.

## Known gap (out of scope, for the queue)

The GLM Tier 1/2 merge is held, not in main — the route's `dig` action
calls `act(designate_dig)` with no `_dig_gate` in main, so a model calling
the direct route can still designate a tree dig. The planner routes digs
through `dig_to_completion`, which runs `check_dig_box` — that is the gate
this fix covers. Gating the direct route is a coordinator decision.
