#!/usr/bin/env python
"""Live proof: external-decider loop -> detection -> block -> restart.

Phase 1: submit the same futile labor_toggle (unit_999999, no such
citizen) through POST /v1/decider/decision once per planner tick
until the loop detector blocks it (loop_blocked journal event),
then submit once more and require a "blocked" decision row.
Phase 2: restart the scratch daemon (same state dir/journal),
submit the same decision again, and require "blocked" with zero
new failed executions — the LP-6 rebuild. Before the fix the
restart reset the block and the action executed (and failed)
again. Writes results.jsonl beside this script.
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import time
import urllib.request
from pathlib import Path

WT = Path(__file__).resolve().parent.parent.parent
MAIN = WT.parent.parent / "df-agent-harness"
SCRATCH = WT / "scratch" / "loop-detector-intervention"
STATE = SCRATCH / "state"
PORT = 8810
GOAL = "loop-proof:labor"
PY = MAIN / ".venv" / "bin" / "python"
OUT = Path(__file__).resolve().parent / "results.jsonl"


def log(obj: dict) -> None:
    obj = {"t": round(time.time(), 1), **obj}
    print(json.dumps(obj), flush=True)
    with OUT.open("a") as fh:
        fh.write(json.dumps(obj) + "\n")


def token() -> str:
    return (STATE / "token").read_text().strip()


def http(method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}", method=method,
        data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {token()}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode() or "{}")


def rows(sql: str, args: tuple = ()) -> list[dict]:
    db = sqlite3.connect(f"file:{STATE / 'journal.db'}?mode=ro",
                         uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in db.execute(sql, args)]
    finally:
        db.close()


def goal_rows() -> list[dict]:
    return rows(
        "SELECT id, tick, action, goal_key, ok, status, result "
        "FROM decisions WHERE goal_key=? ORDER BY id", (GOAL,))


def loop_events() -> list[dict]:
    return rows(
        "SELECT id, tick, kind, detail FROM daemon_events "
        "WHERE kind IN ('loop_detected','loop_blocked',"
        "'loop_unblocked') ORDER BY id")


def submit() -> None:
    status, body = http("POST", "/v1/decider/decision", {
        "base_snapshot_tick": 0,
        "actions": [{
            "action": "labor_toggle",
            "kwargs": {"unit": "unit_999999", "labor": "BREWER",
                       "on": True},
            "reason": "loop proof: enable BREWER",
            "goal_key": GOAL,
        }],
        "reasoning": "loop-detector-intervention proof",
    })
    log({"submit_status": status, "submit_body": body})
    if status != 200:
        raise SystemExit(f"submit failed: {status} {body}")


def submit_and_wait(prev_count: int, timeout_s: float = 240) -> dict:
    submit()
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        current = goal_rows()
        if len(current) > prev_count:
            row = current[-1]
            log({"decision_row": row})
            return row
        time.sleep(2)
    raise SystemExit("decision never landed in journal")


def wait_health(timeout_s: float = 180) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            status, body = http("GET", "/v1/health")
            if status == 200 and body.get("ok"):
                log({"health": body})
                return
        except Exception:
            pass
        time.sleep(2)
    raise SystemExit("daemon never healthy")


def main() -> int:
    OUT.write_text("")
    wait_health()
    # Phase 1: repeat the futile action until blocked.
    blocked = None
    for attempt in range(1, 16):
        row = submit_and_wait(len(goal_rows()))
        events = [e for e in loop_events()
                  if e["kind"] == "loop_blocked"
                  and GOAL in (e["detail"] or "")]
        log({"attempt": attempt, "status": row["status"],
             "loop_events": loop_events()})
        if events:
            blocked = events[-1]
            break
    if blocked is None:
        log({"verdict": "FAIL no loop_blocked after 15 attempts"})
        return 1
    log({"phase1_blocked_event": blocked})
    row = submit_and_wait(len(goal_rows()))
    if row["status"] != "blocked":
        log({"verdict": f"FAIL post-block row {row['status']}"})
        return 1
    failed_before = sum(1 for r in goal_rows()
                        if r["status"] == "failed")
    log({"phase1_ok": True, "failed_executions": failed_before})

    # Phase 2: restart daemon on same state dir; block must hold.
    pid = int((STATE / "daemon.pid").read_text().strip())
    cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode(
        errors="replace")
    if str(PORT) not in cmdline or str(STATE) not in cmdline:
        raise SystemExit(f"daemon pid {pid} cmdline mismatch: "
                         f"{cmdline!r}")
    log({"restarting_daemon_pid": pid})
    os.kill(pid, signal.SIGTERM)
    for _ in range(120):
        if not Path(f"/proc/{pid}").exists():
            break
        time.sleep(0.5)
    subprocess.run(
        [str(PY), str(WT / "scripts" / "dfh.py"), "start",
         "--port", str(PORT), "--df-port", "5034",
         "--display", ":135", "--state-dir", str(STATE)],
        cwd=WT, check=True)
    new_pid = int((STATE / "daemon.pid").read_text().strip())
    log({"daemon_new_pid": new_pid})
    # Re-record the stack with the new daemon pid for teardown.
    stack = json.loads((SCRATCH / "stack.json").read_text())
    subprocess.run(
        [str(PY), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "loop-detector-intervention",
         "--df-dir", str(SCRATCH / "df"), "--state-dir", str(STATE),
         "--display", ":135", "--http-port", str(PORT),
         "--df-port", "5034", "--daemon-pid", str(new_pid),
         "--df-pid", str(stack["pids"]["df"]),
         "--xvfb-pid", str(stack["pids"]["xvfb"]),
         "--out", str(SCRATCH / "stack.json")],
        cwd=WT, check=True)
    wait_health()
    row = submit_and_wait(len(goal_rows()))
    failed_after = sum(1 for r in goal_rows()
                       if r["status"] == "failed")
    log({"phase2_row": row, "failed_before": failed_before,
         "failed_after": failed_after,
         "loop_events": loop_events()})
    if row["status"] != "blocked" or failed_after != failed_before:
        log({"verdict": "FAIL block did not survive restart"})
        return 1
    # Snapshot must name the block for the decider.
    for _ in range(30):
        status, snap = http("GET", "/v1/snapshot")
        text = snap.get("text") or ""
        # The Attention LOOP line names action + cause, not the
        # goal_key (attention.py loop items).
        if status == 200 and ("LOOP: labor_toggle is blocked"
                              in text):
            log({"snapshot_names_block": True,
                 "snapshot_status": status})
            break
        time.sleep(5)
    else:
        log({"snapshot_names_block": False})
        return 1
    log({"verdict": "PASS detection+block+restart-rebuild"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
