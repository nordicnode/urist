#!/usr/bin/env python
"""Sealable-shelter live proof on the scratch stack (:98/5001).

Clean base region2-00125-04-01. Loop: real collect -> daemon
dig-site derivation (Daemon._derive_dig_site on a shim carrying
the real areas cache) -> planner.decide() -> execute the
threat:shelter_route decision via actions.act, until the door
is built and the Shelter burrow exists underground. Then staged
siege (disclosed): alert raised on injected hostiles,
citizens path inside, 3 real goblin invaders spawned, decide()
locks the door with everyone inside, and over advancing
ticks (invader path goals pointed at the room) no hostile
enters the doorway/room and citizens stay alive.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/sealable-shelter")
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
    out = c.run_lua(
        "print(df.global.cur_year_tick)")
    return int(out.strip().split()[-1])


def advance(c, ticks: int) -> None:
    """Unpause until ~ticks game ticks pass, then re-pause."""
    start = tick(c)
    actions.set_paused(c, False, send_space=False)
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        if tick(c) - start >= ticks:
            break
        time.sleep(1.0)
    actions.set_paused(c, True, send_space=False)
    log(f"advanced {tick(c) - start} ticks (wanted {ticks})")


def main() -> int:
    c = DFHackClient("127.0.0.1", DF_PORT, timeout=60.0)
    assert actions.get_paused(c) is True
    state = collect(c)
    st = state.get("status") or {}
    citizens = (state.get("units") or {}).get("citizens") or []
    buildings = (state.get("buildings") or {}).get("list") or []
    log(f"loaded date={st.get('date')} citizens={len(citizens)} "
        f"buildings={[(b.get('type'), b.get('subtype')) for b in buildings]} "
        f"stocks={ {k: (state.get('stocks') or {}).get(k) for k in ('drink_units','wood_units','stone_units')} }")

    areas = spatial.derive_areas(state, spatial.scan_blocks(c))
    shim = Daemon.__new__(Daemon)
    shim.client = c
    shim.server = SimpleNamespace(
        spatial_cache={"areas": areas})
    shim._dig_site = None
    shim._dig_site_memo = None

    def dig_site(state):
        shim._dig_site_memo = None
        return shim._derive_dig_site(state)

    doorway = room = None
    failures: dict = {}
    for i in range(60):
        state = collect(c)
        site = dig_site(state)
        log(f"iter {i}: dig_site={site}")
        if site and site.get("shelter_dir"):
            doorway, room = _shelter_geometry(
                site["stairs"], site["shelter_dir"])
            log(f"doorway={doorway} room={room} "
                f"dir={site['shelter_dir']}")
        decisions = decide(
            state, dig_site=site,
            readiness=readiness_from_state(state))
        route = [d for d in decisions
                 if d.goal_key.startswith("threat:shelter_route:")]
        if not route:
            doors = [b for b in
                     (state.get("buildings") or {}).get("list") or []
                     if b.get("type") == "Door"
                     and list(b.get("center") or []) == list(doorway)]
            burrows = (state.get("burrows") or {}).get("burrows") or []
            shelter = [b for b in burrows
                       if b.get("name") == "Shelter"]
            log(f"no route decision; doors_at_doorway={doors} "
                f"shelter_burrow={shelter}")
            if doors and shelter:
                break
            # A queued make_door job is the expected wait.
            jobs = (state.get("jobs") or {}).get("list") or []
            if any(j.get("type") == "CustomReaction"
                   for j in jobs if isinstance(j, dict)):
                log("waiting on queued workshop job")
                advance(c, 1500)
                continue
            log("decisions: " + "; ".join(
                f"{d.priority}/{d.domain}/{d.action}/{d.goal_key}"
                for d in decisions))
            raise SystemExit("route stalled with no wait reason")
        d = route[0]
        log(f"route: {d.decision} -> {d.action} {d.kwargs}")
        result = actions.act(c, d.action, **d.kwargs)
        log(f"  ok={result.ok} reason={result.reason}")
        if not result.ok:
            # Planner backoff retries next tick; so does the
            # proof (a miner busy elsewhere can miss the dig
            # claim window once — observed live).
            failures[d.goal_key] = failures.get(d.goal_key, 0) + 1
            if failures[d.goal_key] > 3:
                raise SystemExit(
                    f"route action failed 4x: {d.action}")
            advance(c, 800)
        assert actions.get_paused(c) is True
    else:
        raise SystemExit("route did not complete in 60 iterations")

    # -- staged siege -------------------------------------------
    # Alert first (hostiles injected into the collected state,
    # disclosed staging like proof/siege-defense): citizens
    # path into the underground burrow before any real hostile
    # exists, so the lock timing is the far-tier inside check,
    # not the near-tier emergency lock.
    state = collect(c)
    injected = dict(state)
    units = dict(state.get("units") or {})
    units["hostiles"] = [
        {"id": 9001 + i, "name": "invader", "race": "HUMAN",
         "pos": [10, 10 + i, doorway[2] + 1]} for i in range(5)]
    injected["units"] = units
    decisions = decide(injected, dig_site=dig_site(state),
                       readiness=readiness_from_state(state))
    for d in decisions:
        if d.action == "set_civilian_alert":
            result = actions.act(c, d.action, **d.kwargs)
            log(f"alert ok={result.ok} {result.reason}")
            assert result.ok

    def inside_count(state) -> int:
        citizens = (state.get("units") or {}).get("citizens") or []
        return sum(1 for ct in citizens
                   if room[0] <= ct["pos"][0] <= room[3]
                   and room[1] <= ct["pos"][1] <= room[4]
                   and ct["pos"][2] == room[2])

    for i in range(30):
        state = collect(c)
        n = inside_count(state)
        total = len((state.get("units") or {}).get("citizens") or [])
        log(f"gather iter {i}: citizens inside {n}/{total}")
        if n == total and total >= 7:
            break
        advance(c, 1500)
    else:
        raise SystemExit("citizens never all gathered inside")

    # Real staged invaders: goblins of the EVIL civ (id read
    # from the world, not hardcoded), active_invader set.
    out = c.run_lua(
        "for _,e in ipairs(df.global.world.entities.all) do "
        "if e.type==0 and e.entity_raw and "
        "e.entity_raw.code=='EVIL' then print(e.id) break end end")
    civ_id = out.strip().split()[-1]
    log(f"goblin civ id {civ_id}")
    surface_z = doorway[2] + 1
    spawn_x = doorway[0] - 16
    for n in range(3):
        c.run_command(
            "modtools/create-unit", "-race", "GOBLIN",
            "-caste", "MALE", "-nick", f"Invader{n}",
            "-location", "[", str(spawn_x),
            str(doorway[1] - 1 + n), str(surface_z), "]",
            "-civId", civ_id)
    out = c.run_lua(
        "local n=0 for _,u in ipairs(df.global.world.units.active) "
        "do if dfhack.units.getRaceName(u)=='GOBLIN' then "
        "u.flags1.active_invader=true n=n+1 end end "
        "print('invaders flagged', n)")
    log(out.strip())

    state = collect(c)
    hostiles = (state.get("units") or {}).get("hostiles") or []
    log(f"hostiles={hostiles}")
    assert len(hostiles) >= 3, "staged invaders not hostile"
    decisions = decide(state, dig_site=dig_site(state),
                       readiness=readiness_from_state(state))
    locks = [d for d in decisions if d.action == "lock_door"]
    log(f"lock decisions at {inside_count(state)} inside: "
        f"{[d.goal_key for d in locks]}")
    assert locks, "no lock decision with citizens inside"
    for d in locks:
        result = actions.act(c, d.action, **d.kwargs)
        log(f"  lock ok={result.ok} {result.reason}")
        assert result.ok

    # Siege run: point each invader's path goal at the room
    # centre (spawned units have no orders of their own —
    # disclosed staging), advance, and verify none enters the
    # doorway/room, citizens stay alive, and the door stays
    # locked (re-locking via decide() if a thirsty citizen
    # slips out and clears the bit, as observed live).
    room_centre = ((room[0] + room[3]) // 2, doorway[1], room[2])
    for i in range(6):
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
        entered = [h for h in hostiles
                   if h["pos"][2] == doorway[2]
                   and doorway[0] <= h["pos"][0] <= room[3]
                   and room[1] <= h["pos"][1] <= room[4]]
        doors = [b for b in
                 (state.get("buildings") or {}).get("list") or []
                 if b.get("type") == "Door"]
        log(f"siege run {i}: hostiles="
            f"{[h['pos'] for h in hostiles]} "
            f"citizens={len(citizens)} inside="
            f"{inside_count(state)} entered={entered} "
            f"door_forbidden={[d.get('forbidden') for d in doors]}")
        assert not entered, "hostile entered the shelter"
        assert len(citizens) >= 7, "citizen died during siege"
        decisions = decide(state, dig_site=dig_site(state),
                           readiness=readiness_from_state(state))
        for d in decisions:
            if d.action == "lock_door":
                result = actions.act(c, d.action, **d.kwargs)
                log(f"  re-lock ok={result.ok} {result.reason}")
                assert result.ok
    state = collect(c)
    doors = [b for b in (state.get("buildings") or {}).get("list") or []
             if b.get("type") == "Door"]
    log(f"final doors={doors}")
    assert doors and doors[0].get("forbidden") is True
    assert actions.get_paused(c) is True
    print("LIVE PROOF PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
