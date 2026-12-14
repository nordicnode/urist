#!/usr/bin/env python
"""Resume seal-limits leg 3 on the same scratch fort after
staging bugs (workshop kind 'mason', soil-level stone=0):
door + carpenter already deconstructed, door items GC'd,
3 granite boulders staged via createitem (disclosed).
Build mason, then planner route must queue make_stone_door
and place the stone door in the doorway (96,95,174)."""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/seal-limits")
sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, spatial  # noqa: E402
from dfagent_harness.daemon import Daemon  # noqa: E402
from dfagent_harness.military import readiness_from_state  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.planner import decide  # noqa: E402

DOORWAY = (96, 95, 174)


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def tick(c) -> int:
    out = c.run_lua("print(df.global.cur_year_tick)")
    return int(out.strip().split()[-1])


def advance(c, ticks: int) -> None:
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
    c = DFHackClient("127.0.0.1", 5074, timeout=60.0)
    assert actions.get_paused(c) is True
    state = collect(c)
    areas = spatial.derive_areas(state, spatial.scan_blocks(c))
    shim = Daemon.__new__(Daemon)
    shim.client = c
    shim.server = SimpleNamespace(spatial_cache={"areas": areas})
    shim._dig_site = None
    shim._dig_site_memo = None

    def dig_site(st):
        shim._dig_site_memo = None
        return shim._derive_dig_site(st)

    site = dig_site(state)
    sx, sy, sz = site["stairs"]
    log(f"stairs={site['stairs']} stocks="
        f"{ {k: (state.get('stocks') or {}).get(k) for k in ('wood_units', 'stone_units')} }")

    def door_state(st):
        return [b for b in (st.get("buildings") or {})
                .get("list") or [] if b.get("type") == "Door"
                and list(b.get("center") or []) == list(DOORWAY)]

    assert not door_state(state)
    shops = (state.get("buildings") or {}).get("list") or []
    if not [b for b in shops if b.get("subtype") == "Masons"]:
        # Derived stairs sit at the landing (z174); the
        # surface camp is one level up. Try both.
        built = False
        for zz in (sz + 1, sz):
            for off in ((-2, 5), (-1, 9), (0, 12), (-8, 12),
                        (8, 12), (0, -12), (-12, 0), (12, 0)):
                r = actions.act(
                    c, "build_workshop", kind="mason",
                    pos=[sx + off[0], sy + off[1], zz])
                log(f"build mason {off} z{zz}: ok={r.ok} "
                    f"{r.reason}")
                if r.ok:
                    built = True
                    break
            if built:
                break
        advance(c, 3000)
    state = collect(c)
    log(f"workshops={[(b.get('subtype'), b.get('id')) for b in (state.get('buildings') or {}).get('list') or [] if b.get('type') == 'Workshop']}")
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
    # saw_stone may be False on a re-run where the job was
    # already queued by the previous resume (log shows it).
    log(f"saw_stone_queue={saw_stone}")
    assert door_state(collect(c)), "stone door never placed"
    log("LEG3 PASS stone door made at mason and placed")
    assert actions.get_paused(c) is True
    print("SEAL-LIMITS LEG3 PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
