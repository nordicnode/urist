# INTEGRATION — LEVER-1: the real LinkBuildingToTrigger job route

## 1. What this track did

LEVER-1 builds the lever-link route the harness will actually use,
and reconciles every doc and plan that still pointed at
`fake_linking` as a way to build a link. Nothing in this track
touches the live game: the code, the tests, and this procedure are
offline work. The coordinator runs the live probe on the scratch
fort after merge (§5), and only the probe's result decides whether
linking works.

Mikey's direction (2026-11-29 ~20:47 PT): "It's fine, as long as
we get around to it. It's important that it gets properly
implemented." The route is the REAL one — the `LinkBuildingToTrigger`
job, worked by a mechanic — and `fake_linking` is never the
implementation.

## 2. Prior work: what happened to `track/levers` (4eb2fb6)

Branch `track/levers`, commit 4eb2fb6 (2026-11-29, "Lever deep-dive:
mechanics, design doc, pure route module"), 127 commits behind main,
unmerged, worktree `~/workspace/df-agent-harness-worktrees/levers`
(clean). Four new files, 1,897 lines: `src/dfagent_harness/levers.py`
(878), `docs/LEVERS.md` (324), `tests/test_levers.py` (562),
`INTEGRATION-levers.md` (133).

Verdict: **cherry-picked, not superseded and not rebased.** The
substance is sound and directly usable — a pure module with no
harness imports, so it applies cleanly onto current main. This
track ran `git cherry-pick --no-commit 4eb2fb6` into branch
`levers-linkjob` and verified its tests pass on current main
unchanged: **73 passed**. Then it made the LEVER-1 changes on top
(§4). The reasons for cherry-pick-over-rebase: the branch contains
only new files with no conflicts against main, and its history is
a single commit whose message already describes the work; a rebase
would have replayed 127 commits of unrelated main history for no
gain.

What changed relative to 4eb2fb6, and why:

- **The fallback is gone.** 4eb2fb6's phase plan said "If route 1
  fails, try route 2 (`fake_linking`)"; its `LINK_ROUTES` listed
  both as candidate routes and its live-proof bar step 2 said
  "If route 1 fails, try route 2". Mikey's direction overrides
  that. `LINK_ROUTES` is replaced by one route (`LINK_JOB_ROUTE`)
  plus a read-back spec (`READBACK_SPEC`); `plan_link`'s step
  reason, fix, and the `routes` key are rewritten; LEVERS.md's
  route section and live-proof bar step 2 are rewritten; and
  MECHANISMS_AND_SIEGE.md §6.4 plus its phase-4 bullet are
  rewritten. `fake_linking` appears nowhere in this track as a
  route, a fallback, or a construction step.
- **The job route is now built, not just named.** 4eb2fb6 named the
  job shape and stopped at `plan_link` returning blocked. This
  track adds the typed spec (`link_job_spec`), the job creator
  (`act_link_lever.lua`), the read-back probe (`probe_link.lua`),
  and the read-back checker (`verify_link_readback`) — the four
  pieces the coordinator's probe runs.
- **The root `INTEGRATION-levers.md` was dropped, not carried
  over.** Its substance (the deep-dive finding, the wiring
  points, the live-proof bar) is folded into this document and
  into docs/LEVERS.md, which is where it belongs now that the
  track has a home in `docs/integrations/`. The wiring points
  from that file are still open and are restated in §6, with one
  change: wiring point 4 ("add a `link_lever` action only when
  live-proof step 2 has proven a route") stands, and the
  "do not wire `fake_linking` without the coordinator's explicit
  decision" is now moot — there is no decision that authorises
  wiring it, because Mikey's direction rules it out as an
  implementation.

## 3. The route

One route: the real in-game `LinkBuildingToTrigger` job.

- `df.job_type.LinkBuildingToTrigger` is index **146** of
  `job_types` in `tests/fixtures/runtime-enums-0.47.05-r8.json`
  (0-based list; `PullLever` is 147). The Lua helper uses the
  enum name; `link_job_spec` pins the number so a fixture drift
  is caught by the tests, not by a live game.
- **Fixture drift found live during this probe (2026-11-30,
  same class of bug as the `_rtti_classname` failure below):
  the fixture's job-type indices are stale.** Fixture says
  `job_types[139] = ConstructMechanisms`; live, 139 =
  FireCatapult and 141 = ConstructMechanisms. Fixture says
  LinkBuildingToTrigger is 146; live it is 148. The Lua
  helper is safe — it uses `df.job_type.LinkBuildingToTrigger`
  BY NAME, which is live-correct — but `LINK_JOB_TYPE_ID` /
  `link_job_spec`'s 146 is fixture-derived and therefore
  wrong live. **The 146 constant is NOT changed in this
  track** (out of scope); the coordinator handles the
  fixture correction separately.
- The shape is the commented-out `makeJob` call in
  `gui/advfort.lua` `LinkBuilding` (~1073–1081) with its two
  helpers: `assign_link_refs` (advfort.lua:1012–1019: holder ref
  to the lever + triggertarget ref to the target) and
  `assign_link_roles` (advfort.lua:1020–1027: `job.items[0].role
  = LinkToTarget`, `job.items[1].role = LinkToTrigger`).
- The job carries two TRAPPARTS job items (quantity 1 each),
  the BUILDING_HOLDER ref to the lever (the ref `act_job.lua`
  proved a job needs, or the game segfaults when a dwarf claims
  it — run #12/#13/#14, 2026-11-27), and the
  BUILDING_TRIGGERTARGET ref to the target. It is linked into
  the world with `linkIntoWorld(job, true)` and inserted into
  the lever's jobs list, with the same fail-fast holder check
  `act_job.lua` has. Job pos is the lever center. A mechanic
  with the MECHANIC labor works it.

THE MAPPING — the role names look backwards and are NOT a bug.
`fake_linking` (advfort.lua:1028–1049) is the record of what the
game does with the two items once the job completes:

| job item | role | ends up | ref it carries |
|---|---|---|---|
| items[0] | LinkToTarget | IN THE LEVER | BUILDING_TRIGGERTARGET → target |
| items[1] | LinkToTrigger | IN THE TARGET | BUILDING_TRIGGER → lever; also the entry in the lever's `linked_mechanisms` |

`link_job_spec`, `act_link_lever.lua`, and `verify_link_readback`
all encode this exact mapping, and `test_role_mapping_is_advforts_not_the_intuitive_one`
pins it so a future reader does not "fix" it backwards.

`fake_linking` is the READ-BACK SPECIFICATION ONLY
(`READBACK_SPEC`): the four end-state conditions
(`linked_mechanisms` holds the LinkToTrigger mechanism; the
LinkToTarget mechanism is in the lever with a
BUILDING_TRIGGERTARGET ref to the target; the LinkToTrigger
mechanism is in the target with a BUILDING_TRIGGER ref to the
lever; doors/hatches have `door_flags.operated_by_mechanisms`
set). `verify_link_readback` checks exactly those four against
the `probe_link.lua` output. It writes nothing. A missing field
makes that check unknown, never a false negative — and `linked`
is True only when every applicable check is explicitly True, so
a half-read link never reports linked.

## 4. The change

Files (branch `levers-linkjob`, from HEAD 189fa7c):

| File | Change |
|---|---|
| `src/dfagent_harness/levers.py` | Cherry-picked from 4eb2fb6 + LEVER-1: `LINK_ROUTES` → `LINK_JOB_ROUTE` + `READBACK_SPEC` + `LINK_JOB_TYPE(_ID)`; `plan_link` names the one route, still blocked; new `link_job_spec` and `verify_link_readback` (+ `_record_items`, `_item_refs`, `_has_ref` helpers). |
| `src/dfagent_harness/lua/act_link_lever.lua` | NEW: creates the LinkBuildingToTrigger job (PARAMS `lever_id`, `target_id`, `mechanism_ids[2]`). Validates the lever (trapst + Lever), the target, and both mechanisms (TRAPPARTS, not in a job, not in a building). No `moveToBuilding` anywhere — the Lua source tests enforce that. |
| `src/dfagent_harness/lua/probe_link.lua` | NEW: read-only read-back (PARAMS `lever_id`, `target_id`): lever state / `linked_mechanisms` / contained items with refs / lever jobs; target contained items with refs / `door_flags.operated_by_mechanisms`. |
| `tests/test_levers.py` | Cherry-picked (73 tests) + 15 new: `TestLinkJobSpec` (shape, exact role mapping, 13-value malformed table), `TestVerifyLinkReadback` (full link, non-door skip, missing/wrong ref, empty `linked_mechanisms`, door flag clear, missing fields unknown, refs-unread regression, malformed table, non-bool door flag), `TestLinkLuaHelpers` (source guards on both Lua files). |
| `tests/test_traps.py` | `test_link_blocked_no_api` → `test_link_blocked_job_route_unproven`: asserts the job route is named, `fake_linking` is named only as never-a-construction-route, and the fix says no fallback. |
| `src/dfagent_harness/traps.py` | `plan_link` docstring, blocked-step reason, plan reason/fix, and the module-docstring UNVERIFIED bullet: the job route is THE route (built, unproven live); `fake_linking` is the read-back spec only. `ok` stays False. |
| `docs/LEVERS.md` | Cherry-picked + reconciled: route section rewritten (one route + read-back spec), live-proof bar step 2 rewritten (no route-2 fallback), "How the AI uses levers" link bullet rewritten, Sources note the dedicated helper. |
| `docs/MECHANISMS_AND_SIEGE.md` | §6.4: "tries the real job first" → "tries the real job" + no-second-route sentence; "The fallback" → "The read-back spec … never constructed"; "last-resort construction route" → "NEVER a construction route". Phase-4 bullet: fallback instructions replaced with report-and-stop; "`link_lever` action on whichever route works" → "on the job route once the probe passes". |
| `README.md` | Lines 66–67: "Lever linking has no DFHack route … blocked until a real route is found" → the LinkBuildingToTrigger job route is named as built and waiting on its live probe on the scratch fort; linking stays blocked until the probe passes. No live result is claimed. |
| `docs/integrations/INTEGRATION-LEVER1.md` | This file. |

Deliberately NOT changed, with reasons:

- **`docs/ADVANCED_MECHANICS.md` §6.** It still says no DFHack
  link-lever API was found and lists `fake_linking` + `lever.rb`
  as the precedents. That statement is about *shipped commands*,
  and it remains accurate: there is no shipped link command; the
  route is a directly created job. MECHANISMS_AND_SIEGE.md §18
  conflict 5 already flags that §6 should gain the lead. A later
  doc track can carry the lead over; this track does not rewrite
  ADVANCED_MECHANICS.md's claims.
- **No `link_lever` action in `actions.py` / `JOB_SPECS`, no
  planner or daemon wiring, no `buildings.lua` read-back.**
  The probe runs the job directly through the Lua helpers
  (§5); wiring a model-facing action before the probe passes
  would tell the model it can link a lever when it cannot yet.
  Wiring is the coordinator's merge-time job after a PASS, per
  the prior track's wiring points (§6).
- **No `trap_type` in the runtime fixture.** The prior track
  noted the fixture has no `trap_type` enum. The Lua helpers
  use `df.trap_type.Lever` from the game itself, which is
  authoritative; the fixture gap is a separate item, not this
  track's.
- **`plan_link` still returns `ok: False`.** The route is built
  but unproven live. The day the probe passes, `plan_link`'s
  blocked step becomes the job-creation step; that edit belongs
  to the probe's follow-up, not to this commit.

## 5. Live-probe procedure (coordinator runs this, after merge, on the SCRATCH fort)

Read this whole section before starting. The track never touches
the live game; the coordinator runs the probe; the main fort is
never involved.

### 5.0 The fort and the safety rules

- **Scratch fort: Udibendok, region5, RPC 5001, display :98.**
  DF dir `scratch/m2-embark/df` (the `dfhack-run` binary lives
  there). Main fort is RPC 5000 / display :99 — never point a
  probe command at 5000.
- **Drink 0, 15 citizens, wood 3** (brief state). The fort is
  one bad unpause from thirst deaths. **Keep the game PAUSED
  except for short, bounded unpause windows** (step 5.5: 60
  seconds of wall clock at a time, then re-pause and re-read
  state). Before EVERY unpause, re-read the units section and
  check no citizen is at a critical thirst/hunger counter; if
  any citizen is critical, do NOT unpause — report and stop.
  The probe is a build + link + pull, not a long wait: if the
  mechanic has not taken the job after three 60-second windows,
  that is evidence (step 5.6), not a reason to leave the game
  running.
- **Depot caveat.** If a depot has been built on the scratch
  fort, the wait to the autumn caravan may dehydrate citizens
  while the probe runs. Assess the depot state in step 5.1; if
  a depot exists and citizens are already thirsty, do not start
  the probe — report the depot state and stop. Fixing the depot
  / caravan timing is not this track's job.
- **Quicksave first.** Before step 5.3, run
  `cd scratch/m2-embark/df && ./dfhack-run quicksave` and note
  the save name. If anything goes wrong, the fort can be
  reloaded from it.
- All commands run from the repo root
  (`~/workspace/df-agent-harness`) with the repo venv
  (`.venv/bin/python`), unless a command says otherwise.

### 5.1 Step 0 — read-only state check (game stays paused)

```sh
.venv/bin/python scripts/dfh-observe.py --port 5001 --section status --format json
.venv/bin/python scripts/dfh-observe.py --port 5001 --section buildings --format json
.venv/bin/python scripts/dfh-observe.py --port 5001 --section stocks --format json
.venv/bin/python scripts/dfh-observe.py --port 5001 --section units --format json
.venv/bin/python scripts/dfh-observe.py --port 5001 --section jobs --format json
```

Record: fort name (must be Udibendok), paused (must be True),
citizen count, drink/food/wood counts, every Trap building and
its `trap_type` (a lever is `type: Trap`, `trap_type: Lever`),
every Door/Floodgate/Hatch, the mechanism stock, every citizen
with the MECHANIC labor, and any depot building. Save the JSON
outputs — they are the probe's baseline evidence.

If there is no lever, no linkable target, or fewer than 2
mechanisms, go to step 5.2. If everything exists, skip to 5.3.

### 5.2 Step 1 — build the missing prerequisites (only what is missing)

Every build below uses the probe driver (§5.3's script, saved
as `/tmp/lever1_probe.py`) except the labor toggle, which has a
CLI. Work paused; build jobs only dispatch during the unpause
windows in step 5.5, so build everything first, then unpause
once to let the builds complete, then re-pause and re-read.

- **Mechanic with the MECHANIC labor.** Pick one idle citizen
  (from the step 5.1 units output) and run:
  `.venv/bin/python scripts/dfh-act.py --port 5001 labor --unit <id> --labor MECHANIC --on`
  Verify with the units section (the labor appears on that
  citizen). If no citizen can take the labor, stop and report.
- **Mechanisms (need 2; 3 if no lever exists yet, since the
  lever itself costs 1).** They are made at a mechanic's
  workshop (`ConstructMechanisms`, job_type 139, 1 boulder
  each). If no mechanic's workshop exists, build one first with
  the driver:
  `python3 /tmp/lever1_probe.py build-workshop --x <x> --y <y> --z <z>`
  (3x3, `type=Workshop`, `subtype=df.workshop_type.Mechanics`,
  on a clear floor tile inside the fort; the driver uses the
  `constructBuilding` call shape from `act_furniture.lua`).
  Then queue two mechanism jobs with the driver:
  `python3 /tmp/lever1_probe.py make-mechanisms --building <workshop_id> --count 2`.
  This constructBuilding one-liner is UNVERIFIED (never run):
  if it errors, capture the exact error, stop, and report — do
  not improvise another build route.
- **Lever.** If none exists, build one with the driver:
  `python3 /tmp/lever1_probe.py build-lever --x <x> --y <y> --z <z>`
  (1x1, `type=Trap`, `subtype=df.trap_type.Lever`, on a clear
  floor tile inside the fort, reachable by the mechanic). Same
  UNVERIFIED caveat as the workshop: an error stops the probe.
- **Target door.** If no Door exists, place one with the
  driver:
  `python3 /tmp/lever1_probe.py place-door --x <x> --y <y> --z <z>`
  (1x1 `Door` via `act_furniture.lua`; needs a door ITEM in
  stock — a carpenter/mason makes one — and a ConstructDoor job
  works it). Prefer an existing door: pick a door whose open /
  closed state is visible in the buildings output, so the pull
  in step 5.7 has something observable to move.
- After building, run ONE 60-second unpause window (step 5.5
  mechanics), re-pause, re-read buildings/stocks, and confirm
  each prerequisite exists before proceeding. If a build job
  never completes, that is probe evidence (step 5.6), not a
  reason to keep the game running.

### 5.3 The probe driver

Save as `/tmp/lever1_probe.py`. It uses the harness's own Lua
loader (`actions._load_lua`, so PARAMS encoding is identical to
production) and the RPC client against the scratch fort only.
Never change `--port` to 5000.

```python
#!/usr/bin/env python3
"""LEVER-1 probe driver: run harness Lua helpers on the SCRATCH fort.

Usage (from the repo root, with the repo venv):
  python3 /tmp/lever1_probe.py link --lever 12 --target 41 --mechs 101,102
  python3 /tmp/lever1_probe.py readback --lever 12 --target 41
  python3 /tmp/lever1_probe.py build-workshop --x 90 --y 80 --z 174
  python3 /tmp/lever1_probe.py build-lever --x 92 --y 80 --z 174
  python3 /tmp/lever1_probe.py place-door --x 94 --y 80 --z 174
  python3 /tmp/lever1_probe.py make-mechanisms --building 7 --count 2
  python3 /tmp/lever1_probe.py pull --lever 12
  python3 /tmp/lever1_probe.py pause-state
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path.home() / "workspace"
                       / "df-agent-harness" / "src"))
from dfagent_harness import actions  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

HOST, PORT = "127.0.0.1", 5001


def run(name, params, timeout=30.0):
    with DFHackClient(HOST, PORT, timeout=timeout) as client:
        code = actions._load_lua(name, params)
        print(client.run_lua_json(code, timeout=timeout))
        return


def run_raw(lua, timeout=30.0):
    with DFHackClient(HOST, PORT, timeout=timeout) as client:
        print(client.run_lua(lua, timeout=timeout))


def main(argv=None):
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("link")
    q.add_argument("--lever", type=int, required=True)
    q.add_argument("--target", type=int, required=True)
    q.add_argument("--mechs", required=True,
                   help="two item ids, e.g. 101,102")
    q = sub.add_parser("readback")
    q.add_argument("--lever", type=int, required=True)
    q.add_argument("--target", type=int, required=True)
    q = sub.add_parser("build-workshop")
    q.add_argument("--x", type=int, required=True)
    q.add_argument("--y", type=int, required=True)
    q.add_argument("--z", type=int, required=True)
    q = sub.add_parser("build-lever")
    q.add_argument("--x", type=int, required=True)
    q.add_argument("--y", type=int, required=True)
    q.add_argument("--z", type=int, required=True)
    q = sub.add_parser("place-door")
    q.add_argument("--x", type=int, required=True)
    q.add_argument("--y", type=int, required=True)
    q.add_argument("--z", type=int, required=True)
    q = sub.add_parser("make-mechanisms")
    q.add_argument("--building", type=int, required=True)
    q.add_argument("--count", type=int, default=2)
    q = sub.add_parser("pull")
    q.add_argument("--lever", type=int, required=True)
    sub.add_parser("pause-state")
    args = p.parse_args(argv)
    if args.cmd == "link":
        mechs = [int(v) for v in args.mechs.split(",")]
        run("act_link_lever.lua", {
            "lever_id": args.lever, "target_id": args.target,
            "mechanism_ids": mechs})
    elif args.cmd == "readback":
        run("probe_link.lua", {
            "lever_id": args.lever, "target_id": args.target})
    elif args.cmd == "build-workshop":
        run_raw(
            "local b, e = dfhack.buildings.constructBuilding{"
            "pos={x=%d,y=%d,z=%d}, type=df.building_type.Workshop, "
            "subtype=df.workshop_type.Mechanics, width=3, height=3} "
            "print(b and ('WORKSHOP '..b.id) or ('ERROR '..tostring(e)))"
            % (args.x, args.y, args.z))
    elif args.cmd == "build-lever":
        run_raw(
            "local b, e = dfhack.buildings.constructBuilding{"
            "pos={x=%d,y=%d,z=%d}, type=df.building_type.Trap, "
            "subtype=df.trap_type.Lever, width=1, height=1} "
            "print(b and ('LEVER '..b.id) or ('ERROR '..tostring(e)))"
            % (args.x, args.y, args.z))
    elif args.cmd == "place-door":
        run("act_furniture.lua", {
            "kind": "Door", "x": args.x, "y": args.y, "z": args.z})
    elif args.cmd == "make-mechanisms":
        run("act_job.lua", {
            "building_id": args.building, "job_type": 139,
            "reaction_name": None, "count": args.count})
    elif args.cmd == "pull":
        # PullLever job (lever.rb lever_pull_job shape, via the
        # harness's linkIntoWorld pattern from act_job.lua).
        run_raw(
            "local b = df.building.find(%d) "
            "local ref = df.general_ref_building_holderst:new() "
            "ref.building_id = b.id "
            "local job = df.job:new() "
            "job.job_type = df.job_type.PullLever "
            "job.pos.x, job.pos.y, job.pos.z = "
            "b.centerx, b.centery, b.z "
            "job.flags.do_now = true "
            "job.general_refs:insert('#', ref) "
            "dfhack.job.linkIntoWorld(job, true) "
            "b.jobs:insert('#', job) "
            "print('PULL_JOB '..job.id)" % args.lever)
    elif args.cmd == "pause-state":
        with DFHackClient(HOST, PORT, timeout=30.0) as client:
            print("paused =", actions.get_paused(client))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

Notes on the driver, so the coordinator trusts it: the `link`
and `readback` subcommands run the new Lua helpers through the
same loader production actions use; `build-workshop` and
`build-lever` are raw `constructBuilding` calls following the
`act_furniture.lua` shape and are marked UNVERIFIED in §5.2;
`make-mechanisms` runs the existing `act_job.lua` with job_type
139 (`ConstructMechanisms`); `pull` mirrors `lever.rb`
`lever_pull_job` (holder ref + PullLever job at the lever
center + `do_now`), with `linkIntoWorld(job, true)` in place
of Ruby's `df.job_link` — if the pull job never dispatches,
that substitution is a named suspect, not a silent difference.

### 5.4 Step 2 — pick the two mechanisms (game paused)

From the step 5.1 stocks output, pick two mechanism item ids
(TRAPPARTS) that are in stock — on the ground or in a stockpile,
not already in a building and not already in a job. Record both
ids and which is which:

- Mechanism A (lever-end, role LinkToTarget): ends up IN THE
  LEVER with a BUILDING_TRIGGERTARGET ref to the target.
- Mechanism B (target-end, role LinkToTrigger): ends up IN THE
  TARGET with a BUILDING_TRIGGER ref to the lever, and in the
  lever's `linked_mechanisms`.

If the stocks section does not give item ids, get them with a
read-only one-liner from the scratch dir:
`./dfhack-run lua 'for _,i in ipairs(df.global.world.items.other.TRAPPARTS) do print(i.id, i.pos.x, i.pos.y, i.pos.z, i.flags.in_job, i.flags.in_building) end'`
(record the full output). Prefer two mechanisms of ordinary
stone; do not pick an artifact mechanism. Note which two were
picked, in the probe log, before creating the job.

### 5.5 Step 3 — create the link job (game paused)

```sh
.venv/bin/python /tmp/lever1_probe.py link --lever <LEVER_ID> --target <TARGET_ID> --mechs <A>,<B>
```

Expected output (exact fields): `{"ok": true, "action":
"link-lever", "job_id": <n>, "job_type":
"LinkBuildingToTrigger", "lever_id": <LEVER_ID>, "target_id":
<TARGET_ID>, "mechanism_ids": [<A>, <B>], "roles":
{"LinkToTarget": <A>, "LinkToTrigger": <B>}}`. Record the
`job_id`.

- If `ok` is false, STOP. Capture the full error output plus a
  fresh `probe_link.lua` read-back (step 5.6) and the jobs
  section. That is the job-route failure evidence (§5.8, FAIL
  case 1). Do not retry with different ids more than once, and
  never "fix" it by moving items or writing refs by hand.
- Immediately read the job back (still paused):
  `.venv/bin/python scripts/dfh-observe.py --port 5001 --section jobs --format json`
  and confirm a job of type `LinkBuildingToTrigger` with the
  returned id exists, attached to the lever, not suspended.
  Also run the read-back and confirm the link is NOT there yet
  (no mechanisms moved, no refs — the job has not been worked):
  `.venv/bin/python /tmp/lever1_probe.py readback --lever <LEVER_ID> --target <TARGET_ID>`
  Record the output; it is the before-state.

### 5.6 Step 4 — let the mechanic work it (bounded unpause windows)

Unpause for **60 seconds of wall clock at a time, then
re-pause**. How: the driver has no unpause subcommand, so use
the harness pause helpers from a Python one-liner, or
`dfhack-run` from the scratch dir — the verified call is the
harness `set_paused` (RFR SetPauseState, verified by
re-reading; note AGENTS.md: SetPauseState sometimes fails to
stick after a reload, so verify after every set):

```sh
.venv/bin/python -c "
import sys; sys.path.insert(0, 'src')
from dfagent_harness import actions
from dfhack_rpc import DFHackClient
with DFHackClient('127.0.0.1', 5001, timeout=30.0) as c:
    print('unpaused:', actions.set_paused(c, False))
"
# wait 60 seconds, then:
.venv/bin/python -c "
import sys; sys.path.insert(0, 'src')
from dfagent_harness import actions
from dfhack_rpc import DFHackClient
with DFHackClient('127.0.0.1', 5001, timeout=30.0) as c:
    print('paused:', actions.set_paused(c, True))
"
```

After each window, re-pause and read (game paused):

```sh
.venv/bin/python scripts/dfh-observe.py --port 5001 --section jobs --format json
.venv/bin/python /tmp/lever1_probe.py readback --lever <LEVER_ID> --target <TARGET_ID>
```

Watch for, in order: (a) a mechanic claims the job (the job
gains a worker — visible in the jobs section / job record);
(b) the job completes and disappears from the jobs list;
(c) the read-back shows the link. **At most three 60-second
windows** (3 minutes of game time at ~7 FPS is ~1,260 ticks —
far more than a mechanic needs to cross a small fort). If the
job is still unclaimed after three windows with a MECHANIC
citizen idle, that is FAIL case 2 (§5.8): record the job
record, the mechanic's position/labors/state, and the jobs
section, re-pause, and stop. Do not leave the game unpaused
"to see if it picks up".

### 5.7 Step 5 — read the link back, then pull

With the game paused, run the read-back and check it with the
harness checker (offline, in the repo — paste the read-back JSON
into a file and run):

```sh
.venv/bin/python /tmp/lever1_probe.py readback --lever <LEVER_ID> --target <TARGET_ID> > /tmp/lever1_readback.json
.venv/bin/python -c "
import json, sys; sys.path.insert(0, 'src')
from dfagent_harness.levers import verify_link_readback
d = json.load(open('/tmp/lever1_readback.json'))
print(json.dumps(verify_link_readback(d['lever'], d['target'], [<A>, <B>]), indent=2))
"
```

PASS at this step needs `linked: true` with no `unknown` —
all four READBACK_SPEC checks green. If `linked` is false,
record which checks failed and stop: that is FAIL case 3.

Then the pull — the proof the device moves. Note the door's
current state first (buildings section: open/closed). Then,
game paused:

```sh
.venv/bin/python /tmp/lever1_probe.py pull --lever <LEVER_ID>
```

Then ONE 60-second unpause window (same mechanics as §5.6),
re-pause, and read the buildings section: the door must have
changed state (closed → open, or open → closed). Doors react
at once; a floodgate/bridge target would need 100 steps — a
door is the right first target for exactly that reason. Then
pull a second time (same commands) and confirm the door returns
to its original state. Record both read-backs.

### 5.8 PASS / FAIL

**PASS — all of these, with evidence saved:**
1. The `link` call returned `ok: true` with the job id and the
   exact roles (`LinkToTarget: A`, `LinkToTrigger: B`).
2. A mechanic claimed and completed the
   `LinkBuildingToTrigger` job (job observed, then gone;
   mechanic id recorded).
3. `verify_link_readback` returns `linked: true`, no unknown:
   B in `linked_mechanisms`, A in the lever with a
   BUILDING_TRIGGERTARGET ref to the target, B in the target
   with a BUILDING_TRIGGER ref to the lever, and (door target)
   `operated_by_mechanisms` set.
4. A PullLever job moved the door, and a second pull moved it
   back. Door states recorded before / after pull 1 / after
   pull 2.

On PASS: the coordinator updates README.md's lever line to name
the outcome (linked live on the scratch fort, door moves on a
pull), `plan_link`'s blocked step becomes the job-creation step
in a follow-up commit, and the LEVER-1 gap-register row closes
with the probe log cited. The `link_lever` action wiring
(§6) is the follow-up.

**FAIL — any of these, with the exact evidence named:**
1. **Job creation fails.** Evidence: the full `link` output
   (`ok: false` + error), the lever/target/mechanism ids used,
   a fresh read-back, the jobs section. Stop. Do not retry with
   different flags or ids beyond one repeat.
2. **Job never dispatches.** Evidence: the job record (id,
   type, suspend flag, pos), the mechanic's id/pos/labors/state
   from the units section, the jobs section after three
   60-second windows, the fort's pause state. Stop.
3. **Job completes but the link does not read back.**
   Evidence: the full `verify_link_readback` output (which
   checks failed), the raw read-back JSON, the job record.
   Stop.
4. **Link reads back but the pull does not move the door.**
   Evidence: the read-back JSON, both pull job records, the
   door state before/after each pull, the mechanic/puller
   state. Stop.

On ANY fail: report the failure with that evidence, keep the
link blocked (`plan_link` stays `ok: False`, README stays as
written in §4), and do NOT fall back to `fake_linking` — there
is no fallback. The failure, not a workaround, is the result.

## 6. Wiring points left for the coordinator (after a PASS)

From the prior track's INTEGRATION-levers.md, restated with the
LEVER-1 changes:

1. **Read-back — `src/dfagent_harness/lua/buildings.lua`.**
   For Trap buildings, emit `trap_type` (from
   `b:getSubtype()` mapped through `df.trap_type`), `state`
   (`b.state`, 0/1), and `linked_mechanisms` (each item's
   holder ref target id, target building type, and target gate
   state when the target responds to `gate_flags`, as
   `lever.rb` `lever_descr` does). Best-effort pattern
   (`dfh_try`, omit when unavailable). The `levers.py` record
   shape is in its module docstring. Until this lands,
   `probe_link.lua` is the read-back; the snapshot cannot see
   levers.
2. **Build — `act_furniture.lua` (or a new `act_build.lua`
   Trap branch).** Trap/Lever build action:
   `trap_inputs[Lever]` = 1 mechanism. `act_build.lua` must
   look the subtype up in `df.trap_type` for Trap, not
   `df.workshop_type` (the same fix INTEGRATION-R2-13.md names
   for trap building).
3. **Pull — `actions.py` JOB_SPECS.** A `pull_lever` entry:
   a PullLever job on the lever with a
   `GeneralRefBuildingHolderst` ref (per `lever.rb`),
   `flags.do_now` when high priority. `queue_job` must support
   that ref type; verify it does before wiring. This is the
   `wiring_needed` entry `plan_pull` returns. (The probe's
   pull chunk in §5.3 is the shape to copy.)
4. **Link — only after a PASS.** Add a `link_lever` action
   (via `act_link_lever.lua` + `link_job_spec`) and flip
   `plan_link` from blocked to the job-creation step. No
   `fake_linking` wiring exists and none is to be added.
5. **Planner — `planner.py` / `daemon.py::_planner_tick`.**
   Call `levers.lever_snapshot_lines(state)` for the snapshot
   Lever section (capped at 5 levers). Call `plan_pull` when
   the model proposes a pull, refuse when `ok` is False. Call
   `plan_link` when the model proposes a link, and surface the
   blocked reason until the probe passes.
6. **Assembler — `assembler.py`.** Add the Lever snapshot
   section from `lever_snapshot_lines` (same shape as the
   Military section).
7. **Fixture — `tests/fixtures/runtime-enums-0.47.05-r8.json`.**
   Add the `trap_type` enum (Lever = 0, plus the other trap
   types as verified live). The fixture has no `trap_type`
   today, and the upright spear/spike `df.trap_type` name is
   UNVERIFIED.

## 7. Verification (offline, this track)

- **Prior work on current main:** cherry-picked 4eb2fb6, its
  tests untouched: **73 passed** in 0.95s.
- **Full offline suite (exact AGENTS.md invocation):**
  `2874 passed, 2 skipped, 13 deselected, 372 subtests passed`
  (140.15s). Baseline on 189fa7c without this track is 2,859
  passed (this track adds 15 tests, all in `test_levers.py`
  (73 cherry-picked → 88); `test_traps.py` stays at 51, one
  test renamed; nothing else moved).
- **Ruff:** `ruff check src tests` — clean.
- **Fail-without-fix:** with the cherry-picked-original
  `levers.py` restored, `test_levers.py` fails at collection
  (`ImportError: cannot import name 'LINK_JOB_ROUTE'`); with
  HEAD `traps.py`, `test_link_blocked_job_route_unproven`
  fails on the old "no DFHack" reason; with the Lua files
  removed, both `TestLinkLuaHelpers` tests fail. With the fix
  restored: `tests/test_levers.py tests/test_traps.py` —
  **139 passed**.
- **Malformed-input tables:** `link_job_spec` (13 bad inputs),
  `verify_link_readback` (7 bad inputs + non-bool door flag),
  `mechanism_needs` (prior). Every function parsing untrusted
  input in this track has one.
- **This track (lever-rtti-fix, 2026-11-30): live failure
  found by the coordinator's probe, fixed offline.**
  - *Live failure.* The probe reached the link step (lever
    building 10, door building 11, mechanisms #6903/#6920
    free) and the link call failed: `(lua command):456:
    Cannot read field building_trapst._rtti_classname: not
    found.` Cause: `act_link_lever.lua:41` read
    `lever._rtti_classname`, which live DFHack 0.47.05-r8
    does not expose on `building_trapst`. The same latent
    failure was in `probe_link.lua:13` (`refs_of` would fail
    the same way once refs exist). Grep confirms these were
    the only two `_rtti_classname` reads in `src/` (Lua or
    Python); `docs/LEVERS.md:15` mentions it only in the
    `lever.rb` (Ruby) context, left unchanged.
  - *Live-verified replacements.* Lever building 10 reads
    Trap/Lever via `getType()` / `getSubtype()`; item #6939
    (the mechanism built into lever 10) has 1 ref reading
    `BUILDING_HOLDER` via
    `df.general_ref_type[ref:getType()]`, building_id 10.
  - *Fix.* `act_link_lever.lua`: the guard is now
    `lever:getType() ~= df.building_type.Trap` (same error
    message; the `getSubtype() ~= df.trap_type.Lever` check
    below it is unchanged). `probe_link.lua`: `ref_type` is
    now `tostring(df.general_ref_type[ref:getType()])`
    (`building_id` keeps its `dfh_try`). The new form also
    emits the label `verify_link_readback` matches on
    (`BUILDING_TRIGGER` / `BUILDING_TRIGGERTARGET`); the old
    form would have emitted RTTI class names, which never
    match. No other change.
  - *Same class of bug, noted not fixed:* the fixture's
    job-type indices drifted (see §3) — fixture 146 vs live
    148 for LinkBuildingToTrigger. The Lua uses the enum
    name (live-correct); `LINK_JOB_TYPE_ID` = 146 stays
    fixture-derived in this track.
  - *Regression tests.* Three new tests in
    `TestLinkLuaHelpers`: the two per-file guards (old form
    fails, new form passes) plus a sweep asserting no Lua
    helper anywhere reads `_rtti_classname`.
    `test_levers.py` 88 → 91. No Lua runtime exists in the
    offline env (no lupa, no `lua` binary; the mock DFHack
    server does not execute Lua), so the Lua helpers are
    guarded by source assertions — the repo's established
    seam for Lua helpers (cf. `act_job.lua`'s holder-ref
    guard in `test_actions.py`).
  - *Fail-without-fix:* with the two old lines restored, all
    3 new tests fail; with the fix restored, `test_levers.py`
    is 91 passed.
  - *Full offline suite (exact AGENTS.md invocation):*
    **2903 passed, 2 skipped, 13 deselected, 394 subtests
    passed** (141.90s). Baseline on this HEAD without this
    track is 2900 passed — this track adds exactly 3 tests,
    nothing else moved.
  - *Ruff:* `ruff check src tests` — clean.
  - *NOT verified live:* the fixed helpers have not been run
    against the game in this track (offline-only). The
    coordinator re-runs the probe link step (§5.5) to
    live-prove the fix; until then the probe stays at FAIL
    case 1 and LEVER-1 stays OPEN.

## 8. Pre-push self-review (gate, logged)

Re-read the full diff as a critic before committing. Findings:

1. **`verify_link_readback` detail-string bug (fixed).** The
   ref-unknown branches used a nested ternary whose `else`
   arm dropped the "mechanism N is in the …" prefix, so the
   detail read " but its refs are unread …" with a leading
   space. Rewrote both branches as plain if/elif/else.
   Regression test `test_refs_unread_is_unknown_with_full_detail`
   added.
2. **`linked` counted unknowns as passes (fixed).** The first
   version computed `linked` over applicable (non-None) checks
   only, so a link with two checks unread still reported
   `linked: true`. Now every applicable check must be
   explicitly True. That exposed a real distinction the code
   was collapsing: "does not apply" (door flag on a
   Floodgate) vs "unknown" (field unread). Added an explicit
   `"applicable"` flag to every check dict; only the non-door
   door-flags check is `applicable: False`. Tests updated
   (`test_non_door_target_skips_door_flag` now asserts
   `applicable` too).
3. **Shadowed local (fixed).** The `linked` local in
   `verify_link_readback` first held the `linked_mechanisms`
   list, then the verdict logic reused the name. Renamed to
   `linked_mechs`.
4. **Stale "whichever route" wording (fixed).**
   MECHANISMS_AND_SIEGE.md phase-4 bullet still said "Add a
   `link_lever` action on whichever route works". Now "on the
   job route once the probe passes".
5. **Over-strict test assertions (fixed, tests were wrong).**
   Two new tests asserted the literal strings `fake_linking`
   / `moveToBuilding` appear nowhere in `act_link_lever.lua`,
   but the header comment named them. Reworded the Lua
   comments so the guard is meaningful (the names appear
   nowhere in the helper), and corrected the `plan_link`
   test's "never a construction route" assertion to match the
   step reason's actual wording ("never a construction route"
   is in the reason; "never the construction route" is the
   read-back note — the test now asserts each in the right
   place).
6. **No other findings.** No duplicated blocks, no stale
   comments (checked: no `LINK_ROUTES` reference remains
   anywhere; every `fake_linking` mention in code is a
   read-back-spec disclaimer), every new public function has
   an offline test, error paths end correctly (Lua `pcall`
   → `ok: false` JSON; Python raises ValueError at the call).

## 9. Live-proof bar (closes LEVER-1)

A live pull on the scratch fort that moves the device (§5.8
PASS, all four points, evidence saved) + the README line
naming the outcome. Until then LEVER-1 stays OPEN in the gap
register and `plan_link` stays blocked. A claim without that
proof stays open.
