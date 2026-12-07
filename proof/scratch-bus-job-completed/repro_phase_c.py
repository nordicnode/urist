#!/usr/bin/env python
"""Phase C: brew on scratch with the daemon running.

Build a still (POST /v1/actions/build — the route holds the RPC
lock + pause ownership across the build), queue a brew, advance
the clock, and check the bus for the brew's job_completed row
plus the drink rise. The brew is the brief's canonical job
completion; phases A/B already proved the writer with barrels.
Writes repro-phase-c.json next to this file.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, "/home/hatch/workspace/df-agent-harness-worktrees"
                   "/scratch-bus-job-completed/src")

SCRATCH = Path("/home/hatch/workspace/df-agent-harness/scratch"
               "/scratch-bus-job-completed")
STATE = SCRATCH / "state"
WATCH_LOG = SCRATCH / "df" / "dfh-events.jsonl"
BUS = STATE / "events.jsonl"
PORT = 8795

TOKEN = (STATE / "token").read_text().strip()


def call(method: str, path: str, body: dict | None = None,
         tries: int = 5, timeout: int = 600) -> dict:
    last: Exception | None = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{PORT}{path}",
                method=method,
                data=json.dumps(body or {}).encode()
                if method == "POST" else None,
                headers={"Authorization": f"Bearer {TOKEN}",
                         "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except Exception as exc:  # noqa: BLE001 - transient 503
            last = exc
            time.sleep(2.0)
    raise last  # type: ignore[misc]


def rpc_state() -> dict:
    from dfhack_rpc import DFHackClient
    from dfagent_harness.observe import collect

    c = DFHackClient("127.0.0.1", 5010, timeout=30.0)
    c.connect()
    try:
        st = collect(c, sections=("status", "stocks", "buildings")) or {}
        tick = c.run_lua("print(df.global.cur_year_tick)").strip()
        blds = (st.get("buildings") or {}).get("list") or []
        return {"tick": tick,
                "date": (st.get("status") or {}).get("date"),
                "drink": (st.get("stocks") or {}).get("drink_units"),
                "brewable": (st.get("stocks") or {}).get("brewable_stacks"),
                "barrels": (st.get("stocks") or {}).get("barrels"),
                "paused": (st.get("status") or {}).get("paused"),
                "workshops": [(b.get("subtype"), b.get("id"))
                              for b in blds
                              if b.get("type") == "Workshop"]}
    finally:
        c.close()


def count_completed(path: Path) -> tuple[int, list[dict]]:
    rows: list[dict] = []
    if not path.exists():
        return 0, rows
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("type") == "job_completed" or \
                obj.get("kind") == "JOB_COMPLETED":
            rows.append(obj)
    return len(rows), rows


def find_still_site() -> list[int]:
    from dfhack_rpc import DFHackClient
    from dfagent_harness.placement import find_sites

    c = DFHackClient("127.0.0.1", 5010, timeout=30.0)
    c.connect()
    try:
        res = find_sites(c, "workshop", 3, 3, centre=(93, 105),
                         surface_z=175, from_pos=(93, 105, 175),
                         subtype="Still")
        sites = res.get("sites") or []
        print(f"find_sites: {len(sites)} sites, "
              f"{len(res.get('blocked') or [])} blocked", flush=True)
        for s in sites[:3]:
            print("  site:", s.get("pos"), "score",
                  s.get("score"), flush=True)
        if not sites:
            raise SystemExit(f"no still site: {res.get('blocked')}")
        return list(sites[0]["pos"])
    finally:
        c.close()


def main() -> int:
    out: dict = {"phase": "C", "events": []}
    st0 = rpc_state()
    out["start"] = st0
    print(f"start state: {st0}", flush=True)
    bus0, _ = count_completed(BUS)
    wl0, _ = count_completed(WATCH_LOG)
    out["baseline"] = {"bus": bus0, "watch": wl0}
    print(f"baseline bus={bus0} watch={wl0}", flush=True)

    pos = find_still_site()
    out["still_pos"] = pos
    build = call("POST", "/v1/actions/build",
                 {"kind": "still", "pos": pos}, timeout=900)
    out["build"] = build
    print(f"build still: {json.dumps(build)[:400]}", flush=True)
    if not build.get("ok"):
        print("FAIL: still build failed", flush=True)
        (Path(__file__).parent / "repro-phase-c.json").write_text(
            json.dumps(out, indent=2))
        return 1
    st1 = rpc_state()
    out["after_build"] = st1
    print(f"after build: {st1}", flush=True)

    brew = call("POST", "/v1/tasks/brew", {"count": 1, "wait": 120})
    out["brew_task"] = brew
    print(f"brew task: {json.dumps(brew)[:400]}", flush=True)

    completed = False
    deadline = time.monotonic() + 900
    slices = 0
    while time.monotonic() < deadline:
        adv = call("POST", "/v1/control/advance-clock", {"sleep_s": 30})
        slices += 1
        bus_n, bus_rows = count_completed(BUS)
        wl_n, wl_rows = count_completed(WATCH_LOG)
        st = rpc_state()
        print(f"slice {slices}: advanced={adv.get('advanced')} "
              f"tick={st.get('tick')} date={st.get('date')} "
              f"drink={st.get('drink')} bus={bus_n} watch={wl_n}",
              flush=True)
        out["events"].append({"slice": slices, "advanced": adv.get("advanced"),
                              "tick": st.get("tick"), "date": st.get("date"),
                              "drink": st.get("drink"),
                              "bus": bus_n, "watch": wl_n})
        if wl_n > wl0:
            completed = True
            out["watch_rows"] = wl_rows
            out["bus_rows"] = bus_rows
            break
    out["completed_in_watch_log"] = completed
    out["slices"] = slices
    bus_n, bus_rows = count_completed(BUS)
    wl_n, wl_rows = count_completed(WATCH_LOG)
    st = rpc_state()
    out["final"] = {"bus": bus_n, "watch": wl_n,
                    "bus_rows": bus_rows, "watch_rows": wl_rows,
                    "state": st}
    print(f"FINAL bus={bus_n} watch={wl_n} state={st}", flush=True)
    (Path(__file__).parent / "repro-phase-c.json").write_text(
        json.dumps(out, indent=2))
    return 0 if completed else 1


if __name__ == "__main__":
    raise SystemExit(main())
