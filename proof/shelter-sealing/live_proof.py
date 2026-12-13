#!/usr/bin/env python
"""Shelter-sealing live proof on scratch (:98/5001).

Clean base. Staged (disclosed) live-fort shape first: dig the
stair + a west room so the daemon reads the site deep with
the shelter doorway still solid (Zokunthob decision-548
shape), plus a pre-existing surface Shelter burrow. Then the
planner route must dig doorway+room, make/build the door,
RETARGET the surface burrow underground, and place food +
wood stockpiles; haulers stock them. Siege: one citizen
teleported 50 tiles out (gatherer staging), alert on
injected hostiles, measure ticks to all-inside; only then
lock + WALL the room tile beside the door (a forbidden door
alone leaks live: citizens clear its bit, a goblin followed
one in). Real goblin invaders spawned at the stair/landing,
none enters the walled room. Stand-down lowers the alert,
removes the wall, unlocks; citizens can leave/enter again.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

WT = Path("/home/hatch/workspace/urist-worktrees/shelter-sealing")
sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, spatial  # noqa: E402
from dfagent_harness.daemon import Daemon  # noqa: E402
from dfagent_harness.military import readiness_from_state  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.planner import _shelter_geometry, decide  # noqa: E402

DF_PORT = 5001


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
    citizens = (state.get("units") or {}).get("citizens") or []
    log(f"citizens={len(citizens)} "
        f"burrows={state.get('burrows')}")
    areas = spatial.derive_areas(state, spatial.scan_blocks(c))
    shim = Daemon.__new__(Daemon)
    shim.client = c
    shim.server = SimpleNamespace(spatial_cache={"areas": areas})
    shim._dig_site = None
    shim._dig_site_memo = None

    def dig_site(state):
        shim._dig_site_memo = None
        return shim._derive_dig_site(state)

    site = dig_site(state)
    log(f"initial dig_site={site}")
    stairs = site["stairs"]
    sx, sy, sz = stairs

    # -- stage live shape: stair, landing, §5 room (deep) --
    # The west box breaches the slope; dig the daemon-derived
    # §5 room box itself, exactly how the live fort got deep
    # with the shelter doorway still solid.
    for box, mode in (
            ([sx, sy, sz, sx, sy, sz], "down-stair"),
            ([sx, sy, sz - 1, sx, sy, sz - 1], "up-stair")):
        r = actions.act(c, "dig_to_completion", box=box,
                        mode=mode, surface_z=sz,
                        buildings=(state.get("buildings") or {})
                        .get("list") or [],
                        entrance=[sx, sy])
        log(f"stage dig {mode} {box}: ok={r.ok} {r.reason}")
        tries = 0
        while not r.ok and tries < 4:
            tries += 1
            advance(c, 800)
            state = collect(c)
            r = actions.act(
                c, "dig_to_completion", box=box, mode=mode,
                surface_z=sz,
                buildings=(state.get("buildings") or {})
                .get("list") or [], entrance=[sx, sy])
            log(f"stage dig retry {tries} {mode}: "
                f"ok={r.ok} {r.reason}")
        assert r.ok, r.reason
        state = collect(c)

    site = dig_site(state)
    log(f"landing dig_site={site}")
    room_box = list(site["room"])
    for tries in range(5):
        r = actions.act(
            c, "dig_to_completion", box=room_box, mode="dig",
            surface_z=sz,
            buildings=(state.get("buildings") or {})
            .get("list") or [], entrance=[sx, sy])
        log(f"stage §5 room {room_box}: ok={r.ok} {r.reason}")
        if r.ok:
            break
        advance(c, 800)
        state = collect(c)
    assert r.ok, r.reason
    state = collect(c)
    site = dig_site(state)
    log(f"deep-shape dig_site={site}")
    assert site.get("deep") is True, "site must read deep"
    assert site.get("shelter_stage") == "doorway", (
        f"shelter_stage must derive doorway, got "
        f"{site.get('shelter_stage')!r} (pre-fix: 'dug')")
    log(f"shelter_flank_open={site.get('shelter_flank_open')}")
    doorway, room = _shelter_geometry(
        stairs, site.get("shelter_dir"))
    log(f"doorway={doorway} room={room} dir={site.get('shelter_dir')}")

    # -- pre-existing surface Shelter burrow ------------------
    r = actions.act(c, "create_burrow", burrow_name="Shelter",
                    rect=(sx - 12, sy - 12, sz, sx + 12, sy + 12, sz),
                    assign_all_citizens=False)
    log(f"surface burrow: ok={r.ok} {r.reason}")
    assert r.ok
    state = collect(c)
    shelter = [b for b in (state.get("burrows") or {})
               .get("burrows") or [] if b.get("name") == "Shelter"]
    log(f"shelter burrow read: {shelter}")
    assert shelter and shelter[0].get("bbox") == [
        sx - 12, sy - 12, sz, sx + 12, sy + 12, sz], shelter

    # -- planner route to completion --------------------------
    seen = []
    failures: dict = {}
    for i in range(80):
        state = collect(c)
        site = dig_site(state)
        decisions = decide(
            state, dig_site=site,
            readiness=readiness_from_state(state))
        route = [d for d in decisions
                 if d.goal_key.startswith("threat:shelter_route:")]
        if not route:
            doors = [b for b in (state.get("buildings") or {})
                     .get("list") or []
                     if b.get("type") == "Door"
                     and list(b.get("center") or [])
                     == list(doorway)]
            burrows = (state.get("burrows") or {}).get(
                "burrows") or []
            shelter = [b for b in burrows
                       if b.get("name") == "Shelter"]
            piles = [b for b in (state.get("buildings") or {})
                     .get("list") or []
                     if b.get("type") == "Stockpile"
                     and b.get("z") == room[2]]
            log(f"no route: doors={doors} shelter={shelter} "
                f"piles={piles} seen={seen}")
            if doors and shelter \
                    and shelter[0].get("bbox") == list(room) \
                    and piles:
                break
            jobs = (state.get("jobs") or {}).get("list") or []
            if any(j.get("type") == "CustomReaction"
                   for j in jobs if isinstance(j, dict)):
                log("waiting on queued workshop job")
                advance(c, 1500)
                continue
            raise SystemExit("route ended incomplete")
        d = route[0]
        seen.append(d.goal_key)
        log(f"route {i}: {d.decision} -> {d.action} {d.kwargs}")
        result = actions.act(c, d.action, **d.kwargs)
        log(f"  ok={result.ok} {result.reason}")
        if not result.ok:
            failures[d.goal_key] = failures.get(d.goal_key, 0) + 1
            if failures[d.goal_key] > 3:
                raise SystemExit(f"route failed 4x: {d.action}")
            advance(c, 800)
        assert actions.get_paused(c) is True
    else:
        raise SystemExit("route did not complete in 80 iters")
    assert "threat:shelter_route:wall" in seen, seen
    assert "threat:shelter_route:retarget" in seen, seen
    assert "threat:shelter_route:stockpile" in seen, seen
    assert "threat:shelter_route:woodpile" in seen, seen

    # -- haulers stock the reserve ----------------------------
    def room_items() -> str:
        return c.run_lua(
            "local n=0 local kinds={} "
            "for _,it in ipairs(df.global.world.items.all) do "
            f"if it.pos.z=={room[2]} and it.pos.x>={room[0]} "
            f"and it.pos.x<={room[3]} and it.pos.y>={room[1]} "
            f"and it.pos.y<={room[4]} then n=n+1 "
            "local t=df.item_type[it:getType()] "
            "kinds[t]=(kinds[t] or 0)+1 end end "
            "local s='' for k,v in pairs(kinds) do "
            "s=s..k..'='..v..' ' end "
            "print('room_items', n, s)").strip()

    for i in range(6):
        log(f"stock check {i}: {room_items()}")
        items = room_items()
        if ("BARREL" in items or "DRINK" in items
                or "FOOD" in items) and "WOOD" in items:
            break
        advance(c, 3000)
    log(f"stock final: {room_items()}")

    # -- siege: far gatherer + alert timing -------------------
    state = collect(c)
    citizens = (state.get("units") or {}).get("citizens") or []
    gatherer = citizens[0]
    gx, gy = sx - 50, sy
    # Teleport onto a real floor tile near the target: the
    # first staging landed inside a StoneWall tile and the
    # dwarf never moved (staging artifact, not alert failure).
    out = c.run_lua(
        f"local u=df.unit.find({gatherer['id']}) "
        "local done=false "
        "for r=0,15 do for dx=-r,r do for dy=-r,r do "
        "for dz=-3,3 do if not done then "
        f"local x,y,z={gx}+dx,{gy}+dy,{sz}+dz "
        "local blk=dfhack.maps.getTileBlock(x,y,z) "
        "if blk then "
        "local tt=blk.tiletype[x%16][y%16] "
        "local shape=df.tiletype_shape["
        "df.tiletype.attrs[tt].shape] "
        "if shape=='FLOOR' then "
        "dfhack.units.teleport(u,{x=x,y=y,z=z}) done=true "
        "end end end end end end end "
        "print('teleported', u.pos.x, u.pos.y, u.pos.z, done)")
    assert "true" in out, f"gatherer teleport failed: {out}"
    log(f"gatherer {gatherer['id']} staged 50 tiles out: "
        f"{out.strip()}")

    def inside_count(state) -> int:
        cits = (state.get("units") or {}).get("citizens") or []
        return sum(1 for ct in cits
                   if room[0] <= ct["pos"][0] <= room[3]
                   and room[1] <= ct["pos"][1] <= room[4]
                   and ct["pos"][2] == room[2])

    injected = dict(state)
    units = dict(state.get("units") or {})
    units["hostiles"] = [
        {"id": 9001 + i, "name": "invader", "race": "HUMAN",
         "pos": [10, 10 + i, sz]} for i in range(5)]
    injected["units"] = units
    decisions = decide(injected, dig_site=dig_site(state),
                       readiness=readiness_from_state(state))
    locks = [d for d in decisions if d.action == "lock_door"]
    log(f"lock decisions before gather (must be none): {locks}")
    assert not locks
    for d in decisions:
        if d.action == "set_civilian_alert":
            result = actions.act(c, d.action, **d.kwargs)
            log(f"alert ok={result.ok} {result.reason}")
            assert result.ok

    t0 = tick(c)
    total = len(citizens)
    for i in range(40):
        state = collect(c)
        n = inside_count(state)
        log(f"gather {i}: inside {n}/{total} "
            f"elapsed_ticks={tick(c) - t0}")
        if n == total:
            break
        advance(c, 300)
    else:
        raise SystemExit("citizens never all gathered inside")
    gather_ticks = tick(c) - t0
    log(f"all inside after {gather_ticks} ticks "
        f"(far gatherer included)")

    # Lock via decide on injected far hostiles (all inside).
    state = collect(c)
    injected = dict(state)
    units = dict(state.get("units") or {})
    units["hostiles"] = [
        {"id": 9001 + i, "name": "invader", "race": "HUMAN",
         "pos": [10, 10 + i, sz]} for i in range(5)]
    injected["units"] = units
    decisions = decide(injected, dig_site=dig_site(state),
                       readiness=readiness_from_state(state))
    locks = [d for d in decisions if d.action == "lock_door"]
    walls = [d for d in decisions
             if d.goal_key.startswith("threat:seal_wall:")]
    log(f"seal decisions all-inside: locks="
        f"{[d.goal_key for d in locks]} walls="
        f"{[(d.goal_key, d.kwargs) for d in walls]}")
    assert locks and walls, decisions
    wall_pos = walls[0].kwargs["pos"]
    for d in walls + locks:
        result = actions.act(c, d.action, **d.kwargs)
        log(f"  {d.action} ok={result.ok} {result.reason}")
        if not result.ok and d.action == "build_wall":
            # Daemon re-emits next tick; mirror that once.
            result = actions.act(c, d.action, **d.kwargs)
            log(f"  {d.action} retry ok={result.ok} "
                f"{result.reason}")
        assert result.ok, result.reason
    shape = c.run_lua(
        f"local blk=dfhack.maps.getTileBlock({wall_pos[0]},"
        f"{wall_pos[1]},{wall_pos[2]}) print(df.tiletype["
        f"blk.tiletype[{wall_pos[0]}%16][{wall_pos[1]}%16]])")
    log(f"wall-seal tile {wall_pos} shape={shape.strip()}")
    assert "Constructed" in shape

    # -- real invaders at the stair ---------------------------
    out = c.run_lua(
        "for _,e in ipairs(df.global.world.entities.all) do "
        "if e.type==0 and e.entity_raw and "
        "e.entity_raw.code=='EVIL' then print(e.id) break end end")
    civ_id = out.strip().split()[-1]
    for n in range(3):
        c.run_command(
            "modtools/create-unit", "-race", "GOBLIN",
            "-caste", "MALE", "-nick", f"Invader{n}",
            "-location", "[", str(sx - 2), str(sy - 1 + n),
            str(sz), "]", "-civId", civ_id)
    # One more at the landing beside the doorway: the tile a
    # hostile reaches first; the wall must stop it there.
    c.run_command(
        "modtools/create-unit", "-race", "GOBLIN",
        "-caste", "MALE", "-nick", "DoorGoblin",
        "-location", "[", str(doorway[0] - 1),
        str(doorway[1]), str(doorway[2]), "]",
        "-civId", civ_id)
    c.run_lua(
        "for _,u in ipairs(df.global.world.units.active) do "
        "if dfhack.units.getRaceName(u)=='GOBLIN' then "
        "u.flags1.active_invader=true end end")
    room_centre = ((room[0] + room[3]) // 2, doorway[1], room[2])
    for i in range(4):
        c.run_lua(
            "for _,u in ipairs(df.global.world.units.active) do "
            "if dfhack.units.getRaceName(u)=='GOBLIN' then "
            f"u.path.goal.x={room_centre[0]} "
            f"u.path.goal.y={room_centre[1]} "
            f"u.path.goal.z={room_centre[2]} end end")
        advance(c, 1500)
        state = collect(c)
        hostiles = (state.get("units") or {}).get("hostiles") or []
        citizens = (state.get("units") or {}).get("citizens") or []
        # Inside the ROOM is entry; standing on the door
        # tile itself (outside the wall) is not.
        entered = [h for h in hostiles
                   if h["pos"][2] == room[2]
                   and room[0] <= h["pos"][0] <= room[3]
                   and room[1] <= h["pos"][1] <= room[4]]
        doors = [b for b in (state.get("buildings") or {})
                 .get("list") or [] if b.get("type") == "Door"]
        log(f"siege {i}: hostiles={[h['pos'] for h in hostiles]} "
            f"citizens={len(citizens)} inside={inside_count(state)} "
            f"entered={entered} "
            f"forbidden={[d.get('forbidden') for d in doors]}")
        assert not entered
        assert len(citizens) == total
        decisions = decide(state, dig_site=dig_site(state),
                           readiness=readiness_from_state(state))
        for d in decisions:
            if d.action in ("lock_door", "build_wall") and \
                    d.goal_key.startswith("threat:seal"):
                result = actions.act(c, d.action, **d.kwargs)
                log(f"  re-seal {d.action} ok={result.ok} "
                    f"{result.reason}")
                # A door captured by a hostile standing on
                # it cannot be re-locked; the wall is the
                # seal. Anything else must succeed.
                assert result.ok or "captured" in result.reason

    # -- stand-down: lower alert, remove wall, unlock -------
    c.run_lua(
        "for _,u in ipairs(df.global.world.units.active) do "
        "if dfhack.units.getRaceName(u)=='GOBLIN' then "
        "u.body.blood_count=0 end end")
    advance(c, 100)
    state = collect(c)
    decisions = decide(state, dig_site=dig_site(state),
                       readiness=readiness_from_state(state))
    stand = [d for d in decisions if d.action in (
        "set_civilian_alert", "remove_wall", "unlock_door")]
    log(f"stand-down decisions: "
        f"{[(d.action, d.goal_key) for d in stand]}")
    assert any(d.action == "remove_wall" for d in stand), stand
    for d in stand:
        result = actions.act(c, d.action, **d.kwargs)
        log(f"  stand-down {d.action} ok={result.ok} "
            f"{result.reason}")
        assert result.ok, result.reason
    shape = c.run_lua(
        f"local blk=dfhack.maps.getTileBlock({wall_pos[0]},"
        f"{wall_pos[1]},{wall_pos[2]}) print(df.tiletype["
        f"blk.tiletype[{wall_pos[0]}%16][{wall_pos[1]}%16]])")
    log(f"wall-seal tile after stand-down shape={shape.strip()}")
    assert "Constructed" not in shape
    # Citizens can leave the room again.
    for i in range(20):
        advance(c, 300)
        state = collect(c)
        if inside_count(state) < total:
            break
    log(f"after stand-down inside={inside_count(state)}/{total}")
    assert inside_count(state) < total
    assert actions.get_paused(c) is True
    print("LIVE PROOF PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
