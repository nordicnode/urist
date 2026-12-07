#!/usr/bin/env python
"""Phase B: does a job completed BEFORE the daemon starts (fresh
state dir) reach the scratch bus?

  1. Stop the scratch daemon (DF keeps running, paused).
  2. Queue a make_barrel directly over RPC, unpause, wait for its
     JOB_COMPLETED row in the watch log, re-pause.
  3. Restart the daemon with a FRESH state dir.
  4. Read state/events.jsonl: the pre-start completion must be
     absent if drain_start_offset (fresh state dir -> start at the
     log's current end) is the mechanism.
  5. Control: queue another barrel with the daemon running -> the
     bus must gain that row.

Writes repro-phase-b.json next to this file.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, "/home/hatch/workspace/df-agent-harness-worktrees"
                   "/scratch-bus-job-completed/src")
sys.path.insert(0, "/home/hatch/workspace/df-agent-harness-worktrees"
                   "/scratch-bus-job-completed/proof"
                   "/scratch-bus-job-completed")

SCRATCH = Path("/home/hatch/workspace/df-agent-harness/scratch"
               "/scratch-bus-job-completed")
STATE = SCRATCH / "state"
WATCH_LOG = SCRATCH / "df" / "dfh-events.jsonl"
BUS = STATE / "events.jsonl"
PORT = 8795

import bringup  # noqa: E402  (reuse start_daemon / wait_health)


def token() -> str:
    return (STATE / "token").read_text().strip()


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
                headers={"Authorization": f"Bearer {token()}",
                         "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=180) as resp:
                return json.loads(resp.read().decode())
        except Exception as exc:  # noqa: BLE001 - transient 503
            last = exc
            time.sleep(2.0)
    raise last  # type: ignore[misc]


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


def rpc_client():
    from dfhack_rpc import DFHackClient

    c = DFHackClient("127.0.0.1", 5010, timeout=30.0)
    c.connect()
    return c


def stop_daemon() -> int:
    stack = json.loads((SCRATCH / "stack.json").read_text())
    pid = int(stack["pids"]["daemon"])
    print(f"stopping daemon pid {pid} (SIGTERM)", flush=True)
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        print(f"daemon pid {pid} already gone", flush=True)
        return pid
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            print(f"daemon pid {pid} gone", flush=True)
            return pid
        time.sleep(1.0)
    print(f"daemon pid {pid} ignored SIGTERM, SIGKILL", flush=True)
    os.kill(pid, signal.SIGKILL)
    time.sleep(2.0)
    return pid


def main() -> int:
    out: dict = {"phase": "B", "events": []}
    bus0, _ = count_completed(BUS)
    wl0, wl_rows0 = count_completed(WATCH_LOG)
    out["before_stop"] = {"bus": bus0, "watch": wl0}
    print(f"before stop: bus={bus0} watch={wl0}", flush=True)

    stop_daemon()
    time.sleep(3.0)

    # Queue + run a barrel with the daemon DOWN.
    from dfagent_harness import actions
    c = rpc_client()
    try:
        res = actions.queue_job(c, 7, "make_barrel", count=1)
        print(f"queue_job: {res}", flush=True)
        out["queued_job_ids"] = res.detail.get("job_ids") \
            if res.detail else None
        actions.set_paused(c, False)
        print("game unpaused (daemon down)", flush=True)
    finally:
        c.close()
    # Wait for the JOB_COMPLETED row in the watch log.
    target = None
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        n, rows = count_completed(WATCH_LOG)
        if n > wl0:
            target = [r for r in rows if r not in wl_rows0]
            break
        time.sleep(5.0)
    if target is None:
        print("FAIL: no new JOB_COMPLETED in watch log in 600 s",
              flush=True)
        return 1
    print(f"watch log gained: {target}", flush=True)
    out["pre_start_completion"] = target
    c = rpc_client()
    try:
        actions.set_paused(c, True)
        print("game re-paused", flush=True)
    finally:
        c.close()
    # The bus file is stale (daemon down): it must not have grown.
    bus_down, _ = count_completed(BUS)
    out["while_daemon_down"] = {"bus": bus_down, "watch": wl0 + len(target)}
    print(f"while daemon down: bus={bus_down} (was {bus0})", flush=True)

    # Restart the daemon with a FRESH state dir.
    dproc = bringup.start_daemon()
    health = bringup.wait_health()
    print(f"daemon restarted pid {dproc.pid}: {health}", flush=True)
    out["restarted_daemon_pid"] = dproc.pid
    # Keep stack.json current so teardown kills the new daemon pid.
    stack_path = SCRATCH / "stack.json"
    stack = json.loads(stack_path.read_text())
    stack["pids"]["daemon"] = dproc.pid
    stack_path.write_text(json.dumps(stack, indent=2) + "\n")
    # Let the poller run several cycles (paused interval 10 s).
    time.sleep(45)
    bus1, bus_rows1 = count_completed(BUS)
    wl1, _ = count_completed(WATCH_LOG)
    out["after_fresh_restart"] = {"bus": bus1, "watch": wl1,
                                  "bus_rows": bus_rows1}
    print(f"after fresh restart: bus={bus1} watch={wl1}", flush=True)
    try:
        off = json.loads((STATE / "drain-offset.json").read_text())
    except Exception:  # noqa: BLE001
        off = None
    out["drain_offset_after_restart"] = off
    print(f"drain-offset.json: {off}", flush=True)
    print(f"watch log size now: {WATCH_LOG.stat().st_size}", flush=True)

    # Control: another barrel with the daemon running.
    res = call("POST", "/v1/tasks/make_barrel",
               {"count": 1, "wait": 120})
    print(f"control task: {json.dumps(res)[:300]}", flush=True)
    out["control_task"] = res
    time.sleep(30)
    bus2, bus_rows2 = count_completed(BUS)
    wl2, _ = count_completed(WATCH_LOG)
    out["after_control"] = {"bus": bus2, "watch": wl2,
                            "bus_rows": bus_rows2}
    print(f"after control: bus={bus2} watch={wl2}", flush=True)
    (Path(__file__).parent / "repro-phase-b.json").write_text(
        json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
