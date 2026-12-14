#!/usr/bin/env python
"""RR4-1 live proof: deferred ages + loop memory survive a real
daemon restart (crash kill, the VM-replacement shape).

Scratch stack :176 / RPC 5076 / HTTP 8876 (bringup.py), fort
brew-warn-base paused. The daemon runs the external decider;
the proof submits live-shape decisions (needs:craft P4
queue_job make_craft at Craftsdwarfs #10 — the live THR-B row;
fresh P1 production make_barrel/make_cage at Carpenters #3)
through POST /v1/decider/decision and resumes/pauses the loop
per leg, so every tick is the production daemon path: collect,
safety-net merge + starved-tier sort, budgets, act() execution
with postcondition verification, journal.

Disclosed staging: the pre-existing deferral history. The
journal is seeded before daemon 1 with the latest-batch
deferred rows a long-running daemon would have written —
needs:craft age 26544 (the live journal's actual age, id 971)
and production:aged-cage age 15000 — plus one loop_blocked
event, instead of advancing the scratch game ~26k ticks under
deferral. Everything after the seed is real: daemon 1 must
rebuild the ages at construction to execute craft ahead of
fresh P1; daemon 1 is then SIGKILLed (crash restart; journal
rows commit per write) and daemon 2, a fresh process on the
same state dir, must still execute aged-cage ahead of fresh
P1 — its age survived the restart — and must still refuse the
loop-blocked barrel as "blocked".

Leg 1 (daemon 1): fresh P1 + craft(26544) + aged-cage(15000)
  + blocked-barrel P1 -> craft executed (starved, oldest),
  aged-cage deferred again at age >= 15000, fresh deferred.
-- SIGKILL daemon 1, start daemon 2 (same state dir) --
Leg 2 (daemon 2): fresh P1 + aged-cage + blocked-barrel ->
  aged-cage executed ahead of fresh P1 (age survived restart;
  pre-fix it would defer at age 0 behind the fresh P1).
Leg 3 (daemon 2): blocked-barrel P1 + fresh cage P1 ->
  blocked-barrel journalled "blocked" (loop memory survived),
  fresh executed.
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "rr4-1"
STATE_DIR = SCRATCH / "state"
PORT = 8876
DF_PORT = 5076
DISPLAY = ":176"
sys.path.insert(0, str(REPO / "src"))

from dfagent_harness.planner import Decision, Journal  # noqa: E402


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def http(method: str, path: str, body=None, token=None):
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json",
                 **({"Authorization": f"Bearer {token}"}
                    if token else {})})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read() or b"{}")


def token() -> str:
    return (STATE_DIR / "token").read_text().strip()


def daemon_pid() -> int:
    for name in ("daemon.pid", "pid", "dfh.pid"):
        p = STATE_DIR / name
        if p.exists():
            return int(p.read_text().strip())
    # Fall back: the listener on PORT whose cmdline is dfh.py.
    out = subprocess.run(
        ["ss", "-ltnp", f"sport = :{PORT}"],
        capture_output=True, text=True).stdout
    for part in out.replace(",", " ").split():
        if part.startswith("pid="):
            return int(part[4:])
    raise SystemExit("daemon pid not found")


def start_daemon(label: str) -> int:
    proc = subprocess.run(
        [str(VENV), str(REPO / "scripts" / "dfh.py"), "start",
         "--port", str(PORT), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
        cwd=str(REPO), capture_output=True, text=True, timeout=300)
    log(f"{label} start rc={proc.returncode}: "
        f"{(proc.stdout + proc.stderr).strip()[-400:]}")
    if proc.returncode != 0:
        raise SystemExit(f"{label} failed to start")
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        try:
            health = http("GET", "/v1/health")
            if health.get("ok") or health.get("status"):
                break
        except Exception:
            pass
        time.sleep(2.0)
    pid = daemon_pid()
    cmdline = Path(f"/proc/{pid}/cmdline").read_bytes() \
        .replace(b"\0", b" ").decode(errors="replace")
    assert "dfh.py" in cmdline and str(STATE_DIR) in cmdline, \
        cmdline
    log(f"{label} up pid={pid}")
    # Re-record the stack with the live daemon pid.
    stack = json.loads((SCRATCH / "stack.json").read_text())
    rec = subprocess.run(
        [str(VENV), str(REPO / "scripts" / "teardown_scratch.py"),
         "record", "--track", "rr4-1-ages",
         "--df-dir", stack["df_dir"],
         "--state-dir", str(STATE_DIR),
         "--display", DISPLAY, "--http-port", str(PORT),
         "--df-port", str(DF_PORT), "--daemon-pid", str(pid),
         "--df-pid", str(stack["pids"]["df"]),
         "--xvfb-pid", str(stack["pids"]["xvfb"]),
         "--out", str(SCRATCH / "stack.json")],
        cwd=str(REPO), capture_output=True, text=True, timeout=60)
    log(f"stack re-record rc={rec.returncode}")
    if rec.returncode != 0:
        raise SystemExit("stack re-record failed")
    return pid


def journal_rows(after_id: int):
    con = sqlite3.connect(
        f"file:{STATE_DIR / 'journal.db'}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT id, tick, year, goal_key, status, detail "
            "FROM decisions WHERE id > ? ORDER BY id",
            (after_id,)).fetchall()
    finally:
        con.close()
    out = []
    for rid, tick, year, goal, status, detail in rows:
        try:
            detail = json.loads(detail) if detail else None
        except ValueError:
            detail = None
        out.append({"id": rid, "tick": tick, "year": year,
                    "goal_key": goal, "status": status,
                    "detail": detail})
    return out


def max_decision_id() -> int:
    con = sqlite3.connect(
        f"file:{STATE_DIR / 'journal.db'}?mode=ro", uri=True)
    try:
        return con.execute(
            "SELECT COALESCE(MAX(id), 0) FROM decisions"
        ).fetchone()[0]
    finally:
        con.close()


def run_leg(label: str, actions: list[dict],
            want: dict[str, str], timeout_s: float = 420.0):
    """Submit one external decision, resume the loop, wait for
    the wanted journal rows, pause the loop again."""
    after = max_decision_id()
    clock = json.loads((SCRATCH / "fort-clock.json").read_text())
    resp = http("POST", "/v1/decider/decision", {
        "base_snapshot_tick": clock["abs_tick"],
        "actions": actions,
        "reasoning": f"rr4-1 proof {label}"}, token=token())
    log(f"{label} submitted: {resp}")
    http("POST", "/v1/control/daemon/resume", {}, token=token())
    deadline = time.monotonic() + timeout_s
    rows: list[dict] = []
    try:
        while time.monotonic() < deadline:
            rows = journal_rows(after)
            got = {r["goal_key"]: r["status"] for r in rows
                   if r["goal_key"] in want}
            if all(got.get(g) == s for g, s in want.items()):
                break
            time.sleep(2.0)
        else:
            raise SystemExit(
                f"{label} timed out; rows={rows}")
    finally:
        http("POST", "/v1/control/daemon/pause", {},
             token=token())
    for r in rows:
        if r["goal_key"] in want or r["status"] == "deferred":
            log(f"  journal #{r['id']} {r['goal_key']} "
                f"{r['status']} detail={r['detail']}")
    got = {r["goal_key"]: r["status"] for r in rows
           if r["goal_key"] in want}
    assert got == want, (label, got, want, rows)
    log(f"{label} PASS: {got}")
    return rows


def act(priority, domain, goal, job, building=3, count=1):
    # Model-path ids are typed (bldg_<n>); a bare int is
    # rejected by the validator (observed leg-1 first run).
    return {"action": "queue_job",
            "kwargs": {"building_id": f"bldg_{building}",
                       "job": job, "count": count},
            "priority": priority, "domain": domain,
            "goal_key": goal,
            "reason": "rr4-1 restart-memory proof"}


def main() -> int:
    clock = json.loads((SCRATCH / "fort-clock.json").read_text())
    year, tick = clock["year"], clock["year_tick"]
    log(f"fort clock year={year} year_tick={tick} "
        f"abs={clock['abs_tick']}")

    # -- Seed the pre-restart journal (disclosed staging) ----
    journal_path = STATE_DIR / "journal.db"
    if journal_path.exists():
        journal_path.unlink()
    journal = Journal(journal_path)
    craft = Decision(4, "needs", "make a wood craft (craft relief)",
                     "CraftObject need deeply unmet (live shape)",
                     "queue_job",
                     {"building_id": 10, "job": "make_craft",
                      "count": 1},
                     goal_key="needs:craft")
    aged_cage = Decision(4, "production", "make a cage",
                         "aged production (rr4-1 proof)",
                         "queue_job",
                         {"building_id": 3, "job": "make_cage",
                          "count": 1},
                         goal_key="production:aged-cage")
    for dec, age in ((craft, 26544), (aged_cage, 15000)):
        journal.log_decision(
            dec, tick, year, ok=None, status="deferred",
            result="deferred: non-survival budget cap reached "
                   "(1 per tick)",
            fallback_reason="decider_rule",
            detail={"age_ticks": age, "effective_priority": 1,
                    "budget": "other"})
    journal.log_event(
        "loop_blocked",
        "queue_job goal=production:blocked-barrel is blocked "
        "until its cause clears :: no wood for barrels "
        "(rr4-1 proof block)",
        tick=tick, year=year)
    journal.close()
    log("seeded journal: needs:craft deferred age 26544, "
        "production:aged-cage deferred age 15000, "
        "production:blocked-barrel loop-blocked")

    # -- Leg 1: daemon 1 rebuilds ages at construction -------
    pid1 = start_daemon("daemon1")
    rows = run_leg("LEG1", [
        act(1, "production", "production:fresh-1", "make_barrel"),
        act(4, "needs", "needs:craft", "make_craft", building=10),
        act(4, "production", "production:aged-cage", "make_cage"),
        act(1, "production", "production:blocked-barrel",
            "make_barrel", count=2),
    ], {"needs:craft": "executed",
        "production:aged-cage": "deferred",
        "production:fresh-1": "deferred"})
    aged = [r for r in rows
            if r["goal_key"] == "production:aged-cage"][0]
    age1 = (aged["detail"] or {}).get("age_ticks")
    assert isinstance(age1, int) and age1 >= 15000, aged
    log(f"LEG1 aged-cage re-deferred at age {age1} "
        f"(>= seeded 15000: daemon1 rebuilt the age)")

    # -- Crash restart: SIGKILL daemon 1, start daemon 2 -----
    os.kill(pid1, signal.SIGKILL)
    for _ in range(50):
        if not Path(f"/proc/{pid1}").exists():
            break
        time.sleep(0.2)
    assert not Path(f"/proc/{pid1}").exists(), "daemon1 survived"
    log(f"daemon1 pid {pid1} SIGKILLed (crash restart)")
    # Loop was paused before the kill; config persists that.
    pid2 = start_daemon("daemon2")
    assert pid2 != pid1

    # -- Leg 2: aged-cage age survived the restart -----------
    run_leg("LEG2", [
        act(1, "production", "production:fresh-2", "make_barrel"),
        act(4, "production", "production:aged-cage", "make_cage"),
        act(1, "production", "production:blocked-barrel",
            "make_barrel", count=2),
    ], {"production:aged-cage": "executed",
        "production:fresh-2": "deferred"})
    log("LEG2 aged-cage executed ahead of fresh P1 after a "
        "real daemon restart (pre-fix: age 0, deferred)")

    # -- Leg 3: loop block survived both restarts ------------
    run_leg("LEG3", [
        act(1, "production", "production:blocked-barrel",
            "make_barrel", count=2),
        act(1, "production", "production:fresh-3", "make_cage"),
    ], {"production:blocked-barrel": "blocked",
        "production:fresh-3": "executed"})
    log("LEG3 loop-blocked barrel refused as blocked after "
        "restart; fresh work executed")

    log("PROOF-OK rr4-1 ages + loop memory survive daemon restart")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
