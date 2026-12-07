#!/usr/bin/env python
"""Reproduce the scratch-bus job_completed question (Phase A).

Daemon running (loop paused), queue a real job via the API,
advance the clock in slices, and watch both sources:
  - watch log  scratch/.../df/dfh-events.jsonl  (JOB_COMPLETED rows)
  - bus        scratch/.../state/events.jsonl    (job_completed rows)
Usage: repro_phase_a.py [task]  (default task: make_barrel)
Prints progress and writes repro-phase-a.json next to this file.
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
         tries: int = 5) -> dict:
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
            with urllib.request.urlopen(req, timeout=180) as resp:
                return json.loads(resp.read().decode())
        except Exception as exc:  # noqa: BLE001 - transient 503 while busy
            last = exc
            time.sleep(2.0)
    raise last  # type: ignore[misc]


def rpc_state() -> dict:
    from dfhack_rpc import DFHackClient
    from dfagent_harness.observe import collect

    c = DFHackClient("127.0.0.1", 5010, timeout=30.0)
    c.connect()
    try:
        st = collect(c, sections=("status", "stocks")) or {}
        tick = c.run_lua("print(df.global.cur_year_tick)").strip()
        return {"tick": tick,
                "date": (st.get("status") or {}).get("date"),
                "drink": (st.get("stocks") or {}).get("drink_units"),
                "paused": (st.get("status") or {}).get("paused")}
    finally:
        c.close()


def count_job_completed(path: Path) -> tuple[int, list[dict]]:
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


def main() -> int:
    task = sys.argv[1] if len(sys.argv) > 1 else "make_barrel"
    out: dict = {"phase": "A", "task": task, "events": []}
    st0 = rpc_state()
    out["start"] = st0
    bus0, _ = count_job_completed(BUS)
    wl0, _ = count_job_completed(WATCH_LOG)
    out["baseline"] = {"bus_job_completed": bus0,
                       "watch_JOB_COMPLETED": wl0}
    print(f"baseline bus={bus0} watch={wl0} state={st0}", flush=True)

    res = call("POST", f"/v1/tasks/{task}", {"count": 1, "wait": 120})
    out["task_result"] = res
    print(f"task {task}: {json.dumps(res)[:500]}", flush=True)

    completed = False
    deadline = time.monotonic() + 900
    slices = 0
    while time.monotonic() < deadline:
        adv = call("POST", "/v1/control/advance-clock", {"sleep_s": 30})
        slices += 1
        bus_n, bus_rows = count_job_completed(BUS)
        wl_n, wl_rows = count_job_completed(WATCH_LOG)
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
    bus_n, bus_rows = count_job_completed(BUS)
    wl_n, wl_rows = count_job_completed(WATCH_LOG)
    st = rpc_state()
    out["final"] = {"bus_job_completed": bus_n, "watch_JOB_COMPLETED": wl_n,
                    "bus_rows": bus_rows, "watch_rows": wl_rows,
                    "state": st}
    print(f"FINAL bus={bus_n} watch={wl_n} state={st}", flush=True)
    (Path(__file__).parent / "repro-phase-a.json").write_text(
        json.dumps(out, indent=2))
    return 0 if completed else 1


if __name__ == "__main__":
    raise SystemExit(main())
