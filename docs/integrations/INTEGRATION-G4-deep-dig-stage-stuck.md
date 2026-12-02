# INTEGRATION-G4 — the LP-13 deep-dig stage machine never advances on S1

Status: **fix implemented, offline suite green — LIVE PROOF OWED** (the
coordinator runs it after gate + merge + deploy; nothing here was
deployed or run against the live daemon by the track agent).

## The gap (G4, gap register)

On the S1 fort the deep dig dug its first down-stair and then stuck:
decision 150 (tick 347394) dug the deep down-stair at (92, 95, 54)
ok=1 (job 823, "dug"), then decision 152 (tick 350783) proposed the
SAME box [92, 95, 54] down-stair and failed ok=0 ("not all tiles
are a valid shape for DownStair" — the tile is already a stair, not
a floor), and decision 158 (tick 359968) repeated the identical box
and refusal. Stone stays 0: the dug material is soil and the stair
column cannot reach the stone layer below.

## Mechanism (confirmed from code + live journal + live tile probe)

`daemon._deep_advance` advanced the deep stage only when its Dig job
was SEEN in the snapshot jobs list and had since left it ("a job
that disappears was worked; one still listed is still running").
But `dig_to_completion` spawns the job and waits for completion
INSIDE one daemon tick — the daemon plans from the tick-start
snapshot, then executes the decision synchronously in the same
tick — so the job never appears in any snapshot's jobs list.
`deep_seen` never set, `deep_stage` never left "deep_stairs", and
every retry failed fast at the site check (the tile is already
dug), so no new job was ever created: a deadlock. The shallow
stage machine is tile-class-based (`column_classes_at` — robust);
only the deep machine was job-observation-based. It worked on
Udibendok because digs there were slow (jobs spanned ticks); on
fast S1 they complete within a tick.

Evidence (all read-only, 2026-12-02):

- Journal (`~/.config/df-agent-harness-scratch-s1/journal.db`,
  decisions table, read-only sqlite3): 146 ok=1 up-stair
  [93, 95, 54], 147 ok=1 room dig [90, 92, 54, 92, 98, 54], 150
  ok=1 down-stair [92, 95, 54, 92, 95, 54] (job 823), 152 and 158
  ok=0 with the identical box and the identical reason
  ("stone 0u and the z174 room is dug out — carry the stair
  column one level down: down-stair on the room floor at
  (92, 95, 54)"). Surface_z 55, entrance [93, 95], wagon
  building #0 at x94..96, y94..96, z55 in kwargs.
- Live tile probe (read-only `lua_probe.py`, scratch
  `g4_column_probe.lua`, port 5001): (92, 95, 55) GrassLightFloor1
  FLOOR; (92, 95, 54) SoilStairD STAIR_DOWN SOIL — the down-stair
  IS dug; (92, 95, 53) StoneWall WALL STONE — solid stone below,
  not yet dug; (92, 95, 52) StoneWall. So the classes at the deep
  column already distinguish every stage, and the tile below is
  stone: the up-stair at z53 will produce stone.
- Code: `daemon.py` `_derive_dig_site` calls `_deep_advance(site,
  state)` with the tick-start snapshot `state` before
  `planner.tick`, and the decision is executed after planning in
  the same tick; `actions.dig_to_completion` designates, waits
  for spawn, runs the claim watch and waits for completion
  inside that execution. `digging.EXPECTED_DIG_CLASS` maps
  down-stair / up-stair to "passage" and column.lua maps STAIR_*
  shapes to "passage", so a dug stair reads "passage" and an
  undug room floor reads "floor".

The original design's justification for job observation was wrong
for the deep column: it argued the STAIR column's class cannot
tell "down-stair designated" from "down-stair dug" (the z174
landing already reads "passage"). True of the stair column — but
the deep column stands on a room-floor tile (`deep_xy`), where
floor vs passage is exactly the dug/not-dug signal, and the tile
below is solid vs passage for the up-stair. A designation does
not change a tile's shape, so a designated-but-undug stair still
reads "floor" and the plan is simply re-emitted;
`dig_to_completion` dedupes on the existing job instead of
re-designating.

Side issue fixed in the same change: the deep-dig reason text
said "the z174 room" — a stale Udibendok-era string (the room is
at z54 on S1, and the journal carried it verbatim). Reasons now
name the actual room level (`room_z` / `room_z - 1`).

## Fix (this branch)

`daemon._deep_advance` now derives the stage fresh every tick
from ONE column read at `deep_xy` for `[room_z, room_z - 1]`,
mirroring the shallow machine:

- room-level tile `"floor"` → `"deep_stairs"` (down-stair not dug)
- room-level `"passage"`, tile below solid → `"deep_upstairs"`
- both open (`"passage"` / `"open space"` / …) → `"deep_room"`
  (room box derived once, cached; centre read decides exhaustion)
- unreadable column (`None`) → stage left where it was; the site
  check is the backstop, never a blind advance
- no `deep_xy` → exhausted (never dig blind)

`deep_seen` and all job-list observation are removed from the
machine (the `state` parameter is kept for the call shape and is
now unused). `deep_stage` is still cached in the site dict and
restored across ticks, but `_deep_advance` overwrites it from
the classes every tick, so a restart mid-dig lands on the right
stage immediately (on S1 at deploy time: `"deep_upstairs"`,
since z54 already reads "passage" and z53 is solid stone).

Also renamed: `stone_dig.deep_dig_plan`'s `room_173_centre_class`
parameter → `deep_room_centre_class` (planner call site, tests,
and the INTEGRATION.md snippet updated). The deep reasons name
the actual level: `"stone 0u and the z{room_z} room is dug out
— …"` and `"stair column open to z{room_z - 1}, …"`. The
LP-13 design doc and INTEGRATION.md mechanism paragraphs were
corrected to the tile-class advance; the remaining "z174"/"z173"
mentions in those docs are the Udibendok fort's historical
levels, not live labels.

What was NOT changed: the site check is untouched (a wrong stage
still fails closed there); no dig-now, no routing around the dig
action; `deep_dig_plan`'s transition table is unchanged apart
from the reason strings and the parameter rename; the planner's
deep branch guard is unchanged.

## Offline proof

Exact AGENTS.md offline invocation from the worktree dir, using
the main repo's venv (worktrees have no `.venv` of their own):

```
~/workspace/df-agent-harness/.venv/bin/python -m pytest tests/ -q \
  --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not \
      TestDiagnoseLive and not TestSitesLive and not TestTasksLive \
      and not TestWikiLive"
```

Result: **3954 passed, 2 skipped, 13 deselected, 887 subtests
passed** in 164.53s (worktree run, 2026-12-02; the 13 deselected
are the live classes per the AGENTS.md invocation, the 2 skipped
are pre-existing offline skips).

New tests (fixtures grounded in the live values above — decision
147/150 boxes, job ids in comments, the live probe's
SoilStairD/StoneWall classes):

- `tests/test_daemon.py` `DigSiteTests`:
  `test_deep_stage_advances_without_any_job_seen` (the S1
  deadlock regression — EMPTY jobs list, passage/stone →
  `"deep_upstairs"`, then passage/passage → `"deep_room"`),
  `test_deep_stairs_stage_when_room_floor_undug`,
  `test_deep_stage_holds_when_column_unreadable`,
  `test_deep_room_exhausted_when_centre_open`,
  `test_deep_room_no_box_is_exhausted`,
  `test_no_deep_xy_is_exhausted`,
  `test_derive_dig_site_advances_deep_without_jobs` (two
  `_derive_dig_site` ticks, empty jobs, stage holds at
  `"deep_upstairs"` instead of re-proposing the dug down-stair).
  `test_room_exhausted_when_centre_open` updated: first deep
  stage is now `"deep_stairs"`, not `None`.
- `tests/test_lp13_stone_dig.py`:
  `test_reason_names_actual_room_z` (S1 site: "z54 room",
  "(92, 95, 54)", no "z174"),
  `test_deep_room_reason_names_level_below` (S1 site: "z53", no
  "z173"). Kwarg renamed to `deep_room_centre_class` throughout.

Ruff: **`ruff check` clean** ("All checks passed!") on all five
touched Python files. Note: `ruff format --check` fails on these
files — and on untouched files (`actions.py`, `digging.py`) too —
so the repo does not use ruff format; the `ruff check` lint gate
is the bar and it passes. No `ruff format` run was applied, to
avoid reformatting hundreds of pre-existing lines.

## Live proof bar (owed — coordinator runs after gate + merge + deploy)

Do NOT deploy or restart the daemon from this track. After the
fix is deployed on S1, the proof is:

1. The next deep dig decision after deploy is the UP-STAIR at
   [92, 95, 53, 92, 95, 53] (mode `up-stair`), ok=1 — NOT another
   [92, 95, 54] down-stair. (This is the discriminating step:
   on the old code the very next decision repeats the down-stair
   and fails.)
2. The deep room at z53 is dug (a `dig` decision with a z53 box,
   ok=1).
3. Stone > 0 in stocks (the z53 tile is live-verified StoneWall,
   so the up-stair and room digs should yield boulders).
4. The journal reason for the deep down-stair, if it ever fires
   again on a fresh site, names the actual room level (e.g.
   "the z54 room"), never "z174".

No live mutation test was needed to pin the mechanism: the
journal + the read-only column probe + the code path together
determine it (a job that completes inside a tick cannot appear
in any snapshot's jobs list, and the tile classes at the deep
column already carry the stage). If live step 1 instead repeats
the down-stair, the fix did not deploy (stale daemon) — check
the deployed commit before re-investigating the mechanism.

## Files changed

- `src/dfagent_harness/daemon.py` — `_deep_advance` rewritten
  (tile-class derivation, `deep_seen` removed); `_derive_dig_site`
  comment + cache restore updated.
- `src/dfagent_harness/stone_dig.py` — dynamic reason levels,
  `deep_room_centre_class` rename, module/docstring mechanism
  correction.
- `src/dfagent_harness/planner.py` — comment + kwarg rename.
- `docs/LP13_FORT_SURVIVAL.md`, `docs/integrations/INTEGRATION.md`
  — mechanism paragraphs corrected (historical Udibendok levels
  left where they describe that fort).
- `tests/test_daemon.py`, `tests/test_lp13_stone_dig.py` — G4
  tests above.
- `docs/integrations/INTEGRATION-G4-deep-dig-stage-stuck.md` —
  this file.
