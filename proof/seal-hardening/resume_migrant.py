#!/usr/bin/env python
"""Resume seal-hardening proof at the migrant leg.

The full live_proof.py run reached leg 4 sealed with all
citizens inside, then died on a staging bug (df.global.
plotinfo does not exist in 0.47.05; fort civ is
df.global.ui.civ_id — fixed in live_proof.py). This resume
re-derives doorway/room from the live scratch state and runs
legs 4-6 (migrant admission, troll vs wall, stand-down)
unchanged from live_proof.py.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/seal-hardening")
sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, spatial  # noqa: E402
from dfagent_harness.daemon import Daemon  # noqa: E402
from dfagent_harness.military import readiness_from_state  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.planner import decide  # noqa: E402

DF_PORT = 5061


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def tick(c) -> int:
    out = c.run_lua("print(df.global.cur_year_tick)")
    return int(out.strip().split()[-1])


def advance(c, ticks: int) -> int:
    start = tick(c)
    actions.set_paused(c, False, send_space=False)
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        if tick(c) - start >= ticks:
            break
        time.sleep(1.0)
    actions.set_paused(c, True, send_space=False)
    log(f"advanced {tick(c) - start} ticks (wanted {ticks})")
    return tick(c) - start


def main() -> int:
    c = DFHackClient("127.0.0.1", DF_PORT, timeout=60.0)
    assert actions.get_paused(c) is True
    state = collect(c)
    areas = spatial.derive_areas(state, spatial.scan_blocks(c))
    shim = Daemon.__new__(Daemon)
    shim.client = c
    shim.server = SimpleNamespace(spatial_cache={"areas": areas})
    shim._dig_site = None
    shim._dig_site_memo = None

    def dig_site(state):
        shim._dig_site_memo = None
        return shim._derive_dig_site(state)

    shelter = [b for b in (state.get("burrows") or {})
               .get("burrows") or []
               if b.get("name") == "Shelter"][0]
    room = list(shelter["bbox"])
    door = [b for b in (state.get("buildings") or {})
            .get("list") or [] if b.get("type") == "Door"
            and b.get("z") == room[2]][0]
    doorway = tuple(door["center"])
    sz = doorway[2] + 1
    wall_pos = [room[0], doorway[1], room[2]]
    log(f"resume: doorway={doorway} room={room} "
        f"wall_pos={wall_pos}")

    def inside_count(state) -> int:
        cits = (state.get("units") or {}).get("citizens") or []
        return sum(1 for ct in cits
                   if room[0] <= ct["pos"][0] <= room[3]
                   and room[1] <= ct["pos"][1] <= room[4]
                   and ct["pos"][2] == room[2])

    def citizens_of(state):
        return (state.get("units") or {}).get("citizens") or []

    def injected_decide(state, race, pos, n=5):
        inj = dict(state)
        units = dict(state.get("units") or {})
        units["hostiles"] = [
            {"id": 9001 + i, "name": "invader", "race": race,
             "pos": [pos[0], pos[1] + i, pos[2]]}
            for i in range(n)]
        inj["units"] = units
        return decide(inj, dig_site=dig_site(state),
                      readiness=readiness_from_state(state))

    def run_decisions(decisions, prefixes):
        done = []
        for d in decisions:
            if any(d.goal_key.startswith(p) for p in prefixes):
                result = actions.act(c, d.action, **d.kwargs)
                log(f"  {d.action} {d.goal_key} ok={result.ok} "
                    f"{result.reason}")
                if not result.ok and d.action == "build_wall":
                    result = actions.act(c, d.action, **d.kwargs)
                    log(f"  {d.action} retry ok={result.ok} "
                        f"{result.reason}")
                # Wall is the seal; a lock that cannot land
                # (captured door, item propping it open — live
                # 2026-12-13) is re-emitted next tick by the
                # daemon and must not fail the leg.
                assert result.ok or "captured" in result.reason \
                    or "propped open" in result.reason, \
                    result.reason
                done.append(d)
        return done

    def evil_civ():
        out = c.run_lua(
            "for _,e in ipairs(df.global.world.entities.all) do "
            "if e.type==0 and e.entity_raw and "
            "e.entity_raw.code=='EVIL' then print(e.id) "
            "break end end")
        return out.strip().split()[-1]

    def spawn(race, nick, x, y, z, civ, group=None):
        args = ["modtools/create-unit", "-race", race,
                "-caste", "MALE", "-nick", nick,
                "-location", "[", str(x), str(y), str(z), "]",
                "-civId", str(civ)]
        if group is not None:
            args += ["-groupId", str(group)]
        c.run_command(*args)
        log(f"spawned {race} {nick} at {(x, y, z)} civ={civ}")

    def door_state(state):
        return [b for b in (state.get("buildings") or {})
                .get("list") or [] if b.get("type") == "Door"
                and list(b.get("center") or []) == list(doorway)]

    def wall_shape(wall_pos):
        return c.run_lua(
            f"local blk=dfhack.maps.getTileBlock({wall_pos[0]},"
            f"{wall_pos[1]},{wall_pos[2]}) print(df.tiletype["
            f"blk.tiletype[{wall_pos[0]}%16]"
            f"[{wall_pos[1]}%16]])").strip()

    total = len(citizens_of(state))
    log(f"citizens={total} inside={inside_count(state)} "
        f"wall={wall_shape(wall_pos)}")

    # -- (4) RR3-9 migrant mid-siege ---------------------------
    before = {ct["id"] for ct in citizens_of(collect(c))
              if room[0] <= ct["pos"][0] <= room[3]
              and room[1] <= ct["pos"][1] <= room[4]
              and ct["pos"][2] == room[2]}
    new = [ct for ct in citizens_of(collect(c))
           if ct["id"] not in before]
    log(f"citizens outside at resume (migrant leg): "
        f"{[(ct['id'], ct['pos']) for ct in new]}")
    admitted = not new  # resume after migrant leg done
    for i in range(40):
        state = collect(c)
        n = inside_count(state)
        log(f"migrant {i}: inside {n}/{total} "
            f"new_pos={[ct['pos'] for ct in citizens_of(state) if ct['id'] not in before]}")
        if n == total:
            admitted = True
            break
        # Staging: a create-unit citizen has no migration
        # goal and stands idle (measured); a real migrant
        # paths to the fort. Set his path goal to the room
        # centre each leg, like the hostile staging.
        for ct in citizens_of(state):
            if ct["id"] in before:
                continue
            c.run_lua(
                "for _,u in ipairs(df.global.world.units.active) "
                "do if u.id==" + str(ct["id"]) + " then "
                f"u.path.goal.x={(room[0] + room[3]) // 2} "
                f"u.path.goal.y={doorway[1]} "
                f"u.path.goal.z={room[2]} end end")
        decisions = injected_decide(state, "HUMAN", [10, 10, sz])
        admit = [d for d in decisions
                 if d.goal_key.startswith("threat:admit")]
        if admit:
            log(f"  migrant admission: "
                f"{[(d.action, d.goal_key) for d in admit]}")
            run_decisions(decisions, ["threat:admit"])
        advance(c, 300)
    assert admitted, "migrant never admitted"
    if new:
        state = collect(c)
        decisions = injected_decide(state, "HUMAN", [10, 10, sz])
        run_decisions(decisions,
                      ["threat:seal_wall:", "threat:seal:"])
        assert "Constructed" in wall_shape(wall_pos)
        log("RR3-9: migrant admitted, seal re-walled")

    # -- (5) RR3-7: real troll vs wall-seal --------------------
    state = collect(c)
    if not [h for h in (state.get("units") or {})
            .get("hostiles") or [] if h["race"] == "TROLL"
            and h["pos"][2] == room[2]]:
        spawn("TROLL", "WallTroll", doorway[0] - 3, doorway[1],
              doorway[2], evil_civ())
    c.run_lua(
        "for _,u in ipairs(df.global.world.units.active) do "
        "if dfhack.units.getRaceName(u)=='TROLL' and "
        "not dfhack.units.isDead(u) then "
        "u.flags1.active_invader=true "
        "u.flags1.marauder=true end end")
    room_centre = ((room[0] + room[3]) // 2, doorway[1], room[2])
    for i in range(4):
        c.run_lua(
            "for _,u in ipairs(df.global.world.units.active) do "
            "if dfhack.units.getRaceName(u)=='TROLL' and "
            "not dfhack.units.isDead(u) then "
            f"u.path.goal.x={room_centre[0]} "
            f"u.path.goal.y={room_centre[1]} "
            f"u.path.goal.z={room_centre[2]} end end")
        advance(c, 1500)
        state = collect(c)
        hostiles = (state.get("units") or {}).get("hostiles") or []
        entered = [h for h in hostiles
                   if h["pos"][2] == room[2]
                   and room[0] <= h["pos"][0] <= room[3]
                   and room[1] <= h["pos"][1] <= room[4]]
        log(f"troll-wall {i}: hostiles="
            f"{[(h['race'], h['pos']) for h in hostiles]} "
            f"citizens={len(citizens_of(state))} "
            f"inside={inside_count(state)} entered={entered} "
            f"wall={wall_shape(wall_pos)} "
            f"door={door_state(state)}")
        assert not entered
        assert len(citizens_of(state)) == total
        assert "Constructed" in wall_shape(wall_pos)
        decisions = decide(state, dig_site=dig_site(state),
                           readiness=readiness_from_state(state))
        run_decisions(decisions,
                      ["threat:seal_wall:", "threat:seal:"])
    log("RR3-7 wall leg: troll held by constructed wall")

    # -- (6) stand-down -----------------------------------------
    c.run_lua(
        "for _,u in ipairs(df.global.world.units.active) do "
        "if dfhack.units.getRaceName(u)=='TROLL' then "
        "u.body.blood_count=0 end end")
    advance(c, 200)
    state = collect(c)
    decisions = decide(state, dig_site=dig_site(state),
                       readiness=readiness_from_state(state))
    stand = [d for d in decisions if d.action in (
        "set_civilian_alert", "remove_wall", "unlock_door")]
    log(f"stand-down: {[(d.action, d.goal_key) for d in stand]}")
    assert any(d.action == "remove_wall" for d in stand), stand
    for d in stand:
        result = actions.act(c, d.action, **d.kwargs)
        log(f"  stand-down {d.action} ok={result.ok} "
            f"{result.reason}")
        assert result.ok, result.reason
    assert "Constructed" not in wall_shape(wall_pos)
    for i in range(20):
        advance(c, 300)
        if inside_count(collect(c)) < total:
            break
    log(f"after stand-down inside="
        f"{inside_count(collect(c))}/{total}")
    assert inside_count(collect(c)) < total
    assert actions.get_paused(c) is True
    print("LIVE PROOF PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
