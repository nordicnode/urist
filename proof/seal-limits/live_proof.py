#!/usr/bin/env python
"""Seal-limits live proof on scratch (:174/5074).

Shelter built by planner route (seal-hardening staging), then:
(1) lone FORGOTTEN_BEAST_1 invader far away: observe carries
caste building_destroyer=2, decide raises shelter alert
(count tiers alone never fired for one destroyer); lone
goblin control does not.
(2) FB 20 tiles from doorway, straggler out, >=half inside,
alert up: destroyer-tier wall+lock emitted, wall built,
FB held out.
(3) Door + carpenter destroyed (staging), mason standing:
route queues make_stone_door, stone door made and placed
in the doorway.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/seal-limits")
sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, spatial  # noqa: E402
from dfagent_harness.daemon import Daemon  # noqa: E402
from dfagent_harness.military import readiness_from_state  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.planner import _shelter_geometry, decide  # noqa: E402

DF_PORT = 5074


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

    def spawn(race, nick, x, y, z, civ, group=None,
              caste="MALE"):
        args = ["modtools/create-unit", "-race", race,
                "-caste", caste, "-nick", nick,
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


    # -- (1) lone forgotten beast triggers shelter -----------
    state = collect(c)
    total = len(citizens_of(state))
    log(f"citizens={total} doorway={doorway} room={room}")
    assert door_state(state), "shelter door must exist"

    def mark_invader(nick):
        c.run_lua(
            "for _,u in ipairs(df.global.world.units.active) do "
            f"if u.name.nickname=='{nick}' then "
            "u.flags1.active_invader=true "
            "u.flags1.marauder=true end end")

    def kill_nick(nick):
        c.run_lua(
            "for _,u in ipairs(df.global.world.units.active) do "
            f"if u.name.nickname=='{nick}' then "
            "u.body.blood_count=0 end end")
        advance(c, 200)

    spawn("FORGOTTEN_BEAST_1", "LoneFB", sx + 40, sy, sz,
          evil_civ(), caste="DEFAULT")
    mark_invader("LoneFB")
    state = collect(c)
    hostiles = (state.get("units") or {}).get("hostiles") or []
    log(f"lone FB hostiles={hostiles}")
    fb = [h for h in hostiles
          if h.get("building_destroyer") == 2]
    assert fb, "observe must carry caste destroyer level 2"
    decisions = decide(state, dig_site=dig_site(state),
                       readiness=readiness_from_state(state))
    shelter = [d for d in decisions
               if d.goal_key.startswith("threat:shelter")]
    log(f"lone FB shelter decisions="
        f"{[(d.action, d.goal_key) for d in shelter]}")
    assert shelter, "lone destroyer must trigger shelter"
    kill_nick("LoneFB")

    spawn("GOBLIN", "LoneGob", sx + 40, sy, sz, evil_civ())
    mark_invader("LoneGob")
    state = collect(c)
    hostiles = (state.get("units") or {}).get("hostiles") or []
    log(f"lone goblin hostiles={hostiles}")
    assert hostiles and all(
        h.get("building_destroyer") == 0 for h in hostiles)
    decisions = decide(state, dig_site=dig_site(state),
                       readiness=readiness_from_state(state))
    shelter = [d for d in decisions
               if d.goal_key.startswith("threat:shelter")]
    log(f"lone goblin shelter decisions={shelter}")
    assert not shelter, "lone goblin must not trigger shelter"
    kill_nick("LoneGob")
    log("LEG1 PASS lone FB shelters, lone goblin does not")

    # -- (2) destroyer-tier wall, straggler out --------------
    state = collect(c)
    cits = citizens_of(state)
    straggler = cits[0]
    teleport(straggler["id"], sx - 40, sy, sz)
    for ct in cits[1:]:
        teleport(ct["id"], room[0] + 1, doorway[1], room[2])
    # Alert up via the planner decision path (staging: act
    # directly; leg 1 proved decide emits it).
    r = actions.act(c, "set_civilian_alert",
                    burrow_name="Shelter")
    log(f"alert up: ok={r.ok} {r.reason}")
    assert r.ok
    # FB 20 tiles from the doorway (surface, same x/y offset):
    # lock tier, not critical tier — wall only via destroyer.
    spawn("FORGOTTEN_BEAST_1", "TierFB", doorway[0] + 20,
          doorway[1], sz, evil_civ(), caste="DEFAULT")
    mark_invader("TierFB")
    state = collect(c)
    log(f"inside={inside_count(state)}/{total} "
        f"hostiles={(state.get('units') or {}).get('hostiles')}")
    assert inside_count(state) * 2 >= total
    decisions = decide(state, dig_site=dig_site(state),
                       readiness=readiness_from_state(state))
    walls = [d for d in decisions
             if d.goal_key.startswith("threat:seal_wall:")]
    log(f"tier decisions="
        f"{[(d.action, d.goal_key) for d in decisions if d.goal_key.startswith('threat:')]}")
    assert walls, "destroyer tier must emit wall with straggler out"
    run_decisions(decisions, ("threat:seal_wall:",
                              "threat:seal:"))
    wall_pos = walls[0].kwargs["pos"]
    for i in range(10):
        advance(c, 1000)
        shape = wall_shape(wall_pos)
        log(f"wall check {i}: {shape} inside="
            f"{inside_count(collect(c))}")
        if "Constructed" in shape:
            break
    assert "Constructed" in wall_shape(wall_pos), wall_shape(wall_pos)
    state = collect(c)
    entered = [h for h in (state.get("units") or {})
               .get("hostiles") or []
               if room[0] <= h["pos"][0] <= room[3]
               and room[1] <= h["pos"][1] <= room[4]
               and h["pos"][2] == room[2]]
    log(f"FB entered={entered} citizens={len(citizens_of(state))}")
    assert not entered
    assert len(citizens_of(state)) == total
    kill_nick("TierFB")
    log("LEG2 PASS destroyer-tier wall built, FB held out")

    # -- stand down, remove wall -----------------------------
    r = actions.act(c, "set_civilian_alert", burrow_name=None)
    log(f"alert down: ok={r.ok} {r.reason}")
    r = actions.act(c, "remove_wall", pos=wall_pos)
    log(f"remove wall: ok={r.ok} {r.reason}")
    advance(c, 1500)
    log(f"wall shape after removal: {wall_shape(wall_pos)}")

    # -- (3) stone door without carpenter --------------------
    # Mason standing (build if absent — staging).
    state = collect(c)
    shops = [b for b in (state.get("buildings") or {})
             .get("list") or []]
    log(f"workshops={[(b.get('subtype'), b.get('id')) for b in shops if b.get('type') == 'Workshop']}")
    if not [b for b in shops if b.get("subtype") == "Masons"]:
        for off in ((-2, 5), (-1, 9), (0, 12), (-8, 12),
                    (8, 12), (0, -12), (-12, 0), (12, 0)):
            r = actions.act(c, "build_workshop", kind="mason",
                            pos=[sx + off[0], sy + off[1], sz])
            log(f"build mason {off}: ok={r.ok} {r.reason}")
            if r.ok:
                break
        advance(c, 3000)
    # Destroy shelter door + carpenter + any door items
    # (staging the destroyer rampage outcome).
    out = c.run_lua(
        "local gone={} "
        "for _,b in ipairs(df.global.world.buildings.all) do "
        "local st=b:getSubtype() "
        "local wt=st>=0 and df.workshop_type[st] or '' "
        f"if (b:getType()==df.building_type.Door and "
        f"b.centerx=={doorway[0]} and b.centery=={doorway[1]} "
        f"and b.z=={doorway[2]}) or wt=='Carpenters' then "
        "gone[#gone+1]=b.id end end "
        "for _,id in ipairs(gone) do local b=df.building.find(id) "
        "if b then dfhack.buildings.deconstruct(b) end end "
        "print('deconstructed', table.concat(gone,','))")
    log(f"destroy door+carpenter: {out.strip()}")
    advance(c, 500)
    out = c.run_lua(
        "local n=0 for _,it in ipairs(df.global.world.items.all) "
        "do if df.item_type[it:getType()]=='DOOR' then "
        "it.flags.garbage_collect=true n=n+1 end end "
        "print('door items gc-flagged', n)")
    log(out.strip())
    advance(c, 500)
    # Stone staging (disclosed): the shelter level is soil,
    # so digging produced no boulders (stone_units=0); a real
    # fort digs to rock. Stage 3 granite boulders at the camp.
    c.run_lua(f"df.global.cursor.x={sx} "
              f"df.global.cursor.y={sy} "
              f"df.global.cursor.z={sz}")
    c.run_command("createitem", "BOULDER",
                  "INORGANIC:GRANITE", "3")
    state = collect(c)
    log(f"door={door_state(state)} stocks="
        f"{ {k: (state.get('stocks') or {}).get(k) for k in ('wood_units','stone_units')} } "
        f"workshops={[(b.get('subtype'), b.get('id')) for b in (state.get('buildings') or {}).get('list') or [] if b.get('type') == 'Workshop']}")
    assert not door_state(state)
    saw_stone = False
    for i in range(60):
        state = collect(c)
        if door_state(state):
            break
        decisions = decide(state, dig_site=dig_site(state),
                           readiness=readiness_from_state(state))
        route = [d for d in decisions
                 if d.goal_key.startswith(
                     "threat:shelter_route:")]
        if not route:
            advance(c, 500)
            continue
        d = route[0]
        log(f"stone route {i}: {d.action} {d.kwargs}")
        if d.kwargs.get("job") == "make_stone_door":
            saw_stone = True
        result = actions.act(c, d.action, **d.kwargs)
        log(f"  ok={result.ok} {result.reason}")
        if not result.ok:
            advance(c, 800)
    assert saw_stone, "route never queued make_stone_door"
    assert door_state(collect(c)), "stone door never placed"
    log("LEG3 PASS stone door made at mason and placed")
    assert actions.get_paused(c) is True
    print("SEAL-LIMITS LIVE PROOF PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
