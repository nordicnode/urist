#!/usr/bin/env python
"""Seal-hardening live proof on scratch (:161/5061).

Register RR3-6/7/9. Same staged shelter build as
shelter-sealing (disclosed staging throughout), then:
(1) RR3-7 door leg: citizens inside, a real
TROLL invader (building destroyer level 2) spawned by the
landing — the locked wooden door is destroyed, proving a door
alone is no seal against destroyers. Troll killed, route
rebuilds the door.
(2) RR3-6/7 wall tier: one straggler teleported out, the rest
gather inside on alert; injected trolls 20 tiles from the
doorway (lock tier, half+ inside) must emit wall+lock despite
the straggler; wall built from inside.
(3) RR3-6 admission: hostiles far again, straggler staged at
the landing — decide must emit admit remove_wall+unlock;
straggler enters; all-inside re-walls.
(4) RR3-9 migrant: a new dwarf citizen spawned at the surface
stair mid-siege (arrival staging) while sealed; alert burrow
pulls him in, admission opens the seal, he enters, re-seal.
(5) RR3-7 wall leg: real troll invader at the landing, path
goal room centre — wall holds, nobody entered, citizens alive.
(6) Stand-down removes the wall.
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
from dfagent_harness.planner import _shelter_geometry, decide  # noqa: E402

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


    # -- helpers for the seal legs -----------------------------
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

    def teleport(uid, x, y, z):
        out = c.run_lua(
            f"local u=df.unit.find({uid}) local done=false "
            "for r=0,15 do for dx=-r,r do for dy=-r,r do "
            "for dz=-3,3 do if not done then "
            f"local x,y,z={x}+dx,{y}+dy,{z}+dz "
            "local blk=dfhack.maps.getTileBlock(x,y,z) "
            "if blk then local tt=blk.tiletype[x%16][y%16] "
            "local shape=df.tiletype_shape["
            "df.tiletype.attrs[tt].shape] "
            "if shape=='FLOOR' then "
            "dfhack.units.teleport(u,{x=x,y=y,z=z}) done=true "
            "end end end end end end end "
            "print('teleported', u.pos.x, u.pos.y, u.pos.z, done)")
        assert "true" in out, f"teleport {uid} failed: {out}"
        log(f"teleport {uid} -> {out.strip()}")
        return out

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

    state = collect(c)
    total = len(citizens_of(state))
    log(f"citizens={total} doorway={doorway} room={room}")
    assert door_state(state), "shelter door must exist"

    # -- (1) RR3-7: troll vs locked wooden door ---------------
    # Citizens inside the room (staging): a destroyer only
    # generates the destroy job when the door blocks its path
    # to a target — with citizens evacuated the troll stood
    # inert at the landing for 8000 ticks (measured first run).
    for ct in citizens_of(state):
        teleport(ct["id"], room[0] + 1, doorway[1], room[2])
    # Lock the door via decide (all... nobody inside: use the
    # action directly, staging — the planner lock tiers are
    # proven in legs 2-4; here the door must simply be locked).
    door = door_state(collect(c))[0]
    r = actions.act(c, "lock_door", building_id=door["id"])
    log(f"lock door for troll leg: ok={r.ok} {r.reason}")
    assert r.ok
    spawn("TROLL", "DoorTroll", doorway[0] - 3, doorway[1],
          doorway[2], evil_civ())
    c.run_lua(
        "for _,u in ipairs(df.global.world.units.active) do "
        "if dfhack.units.getRaceName(u)=='TROLL' then "
        "u.flags1.active_invader=true "
        "u.flags1.marauder=true end end")
    door_gone = False
    for i in range(24):
        c.run_lua(
            "for _,u in ipairs(df.global.world.units.active) do "
            "if dfhack.units.getRaceName(u)=='TROLL' then "
            f"u.path.goal.x={doorway[0]} "
            f"u.path.goal.y={doorway[1]} "
            f"u.path.goal.z={doorway[2]} end end")
        advance(c, 300)
        state = collect(c)
        hostiles = (state.get("units") or {}).get("hostiles") or []
        log(f"troll-door {i}: hostiles="
            f"{[(h['race'], h['pos']) for h in hostiles]} "
            f"door={door_state(state)}")
        if not door_state(state):
            door_gone = True
            break
    assert door_gone, "troll never destroyed the locked door"
    log("RR3-7 door leg: locked wooden door DESTROYED by troll")
    c.run_lua(
        "for _,u in ipairs(df.global.world.units.active) do "
        "if dfhack.units.getRaceName(u)=='TROLL' then "
        "u.body.blood_count=0 end end")
    advance(c, 200)

    # Route rebuilds the door.
    for i in range(60):
        state = collect(c)
        if door_state(state):
            break
        shops = [b for b in (state.get("buildings") or {})
                 .get("list") or []
                 if b.get("subtype") == "Carpenters"]
        if not shops:
            # The troll rampaged through the surface workshops
            # after the door (measured); rebuild the carpenter
            # (staging recovery) so the route can make a door.
            for off in ((0, 10), (-6, 10), (6, 10), (0, -10)):
                r = actions.act(
                    c, "build_workshop", kind="Carpenters",
                    pos=[sx + off[0], sy + off[1], sz])
                log(f"rebuild carpenter {off}: ok={r.ok} "
                    f"{r.reason}")
                if r.ok:
                    break
            continue
        decisions = decide(state, dig_site=dig_site(state),
                           readiness=readiness_from_state(state))
        route = [d for d in decisions if d.goal_key.startswith(
            "threat:shelter_route:")]
        if not route:
            advance(c, 300)
            continue
        d = route[0]
        log(f"rebuild route {i}: {d.action} {d.kwargs}")
        result = actions.act(c, d.action, **d.kwargs)
        log(f"  ok={result.ok} {result.reason}")
        if not result.ok:
            advance(c, 800)
    assert door_state(collect(c)), "door never rebuilt"
    log("door rebuilt by planner route")

    # -- (2) RR3-6/7: straggler out, destroyer lock-tier wall -
    state = collect(c)
    straggler = citizens_of(state)[0]
    teleport(straggler["id"], sx - 40, sy, sz)
    decisions = injected_decide(state, "HUMAN", [10, 10, sz])
    assert not [d for d in decisions if d.action == "lock_door"]
    run_decisions(decisions, ["threat:shelter_alert",
                              "threat:shelter_burrow"])
    t0 = tick(c)
    for i in range(40):
        state = collect(c)
        n = inside_count(state)
        log(f"gather {i}: inside {n}/{total} "
            f"elapsed={tick(c) - t0}")
        if n == total - 1:
            break
        advance(c, 300)
    assert inside_count(collect(c)) == total - 1, \
        "citizens (minus straggler) never gathered"
    # Injected trolls 20 tiles from the doorway: lock tier
    # with >=half inside + building destroyer => wall NOW,
    # straggler notwithstanding.
    state = collect(c)
    decisions = injected_decide(
        state, "TROLL", [doorway[0] - 20, doorway[1], doorway[2]])
    walls = [d for d in decisions
             if d.goal_key.startswith("threat:seal_wall:")]
    locks = [d for d in decisions if d.action == "lock_door"]
    log(f"destroyer-tier decisions: walls="
        f"{[(d.goal_key, d.kwargs) for d in walls]} "
        f"locks={[d.goal_key for d in locks]}")
    assert walls and locks, decisions
    wall_pos = walls[0].kwargs["pos"]
    run_decisions(decisions, ["threat:seal_wall:", "threat:seal:"])
    log(f"wall-seal tile {wall_pos} shape={wall_shape(wall_pos)}")
    assert "Constructed" in wall_shape(wall_pos)
    log("RR3-6/7: walled with straggler outside")

    # -- (3) RR3-6 admission -----------------------------------
    teleport(straggler["id"], doorway[0] - 4, doorway[1],
             doorway[2])
    state = collect(c)
    decisions = injected_decide(state, "HUMAN", [10, 10, sz])
    admit = [d for d in decisions
             if d.goal_key.startswith("threat:admit")]
    log(f"admission decisions: "
        f"{[(d.action, d.goal_key) for d in admit]}")
    assert admit, decisions
    run_decisions(decisions, ["threat:admit"])
    log(f"wall tile after admission {wall_shape(wall_pos)}")
    assert "Constructed" not in wall_shape(wall_pos)
    for i in range(30):
        advance(c, 300)
        state = collect(c)
        if inside_count(state) == total:
            break
    log(f"after admission inside={inside_count(state)}/{total}")
    assert inside_count(state) == total
    decisions = injected_decide(state, "HUMAN", [10, 10, sz])
    run_decisions(decisions, ["threat:seal_wall:", "threat:seal:"])
    assert "Constructed" in wall_shape(wall_pos)
    log("RR3-6: straggler admitted, seal re-walled")

    # -- (4) RR3-9 migrant mid-siege ---------------------------
    fort_civ = c.run_lua(
        "print(df.global.ui.civ_id)").strip().split()[-1]
    fort_group = c.run_lua(
        "print(df.global.ui.group_id)").strip().split()[-1]
    before = {ct["id"] for ct in citizens_of(collect(c))}
    spawn("DWARF", "Migrant", sx - 8, sy, sz,
          fort_civ, group=fort_group)
    advance(c, 100)
    state = collect(c)
    new = [ct for ct in citizens_of(state)
           if ct["id"] not in before]
    log(f"migrant citizens: {new}")
    assert new, "spawned dwarf is not a citizen (staging)"
    total += len(new)
    admitted = False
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
        c.run_lua(
            "for _,u in ipairs(df.global.world.units.active) do "
            "if u.id==" + str(new[0]["id"]) + " then "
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
    state = collect(c)
    decisions = injected_decide(state, "HUMAN", [10, 10, sz])
    run_decisions(decisions, ["threat:seal_wall:", "threat:seal:"])
    assert "Constructed" in wall_shape(wall_pos)
    log("RR3-9: migrant admitted, seal re-walled")

    # -- (5) RR3-7: real troll vs wall-seal --------------------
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
