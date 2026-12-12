#!/usr/bin/env python3
"""VG-5 + VG-1 (SIGTERM legs) live proof, lp-vg-live scratch.

VG-5: the exact daemon surface _derive_sell_list against the
live scratch fort (RPC 5001), trade_possible=True forced (the
clean base has no depot, so the tick gate would skip the probe
by design — recorded manufacture). Probe failure is injected
with a client wrapper whose run_lua_json sleeps 3 s then raises
(the timeout-burn shape, compressed); six tick-equivalent calls
must produce exactly one trading_error journal row, a retry
status, and ~0 s latency after the first. Recovery: real
client restored and the attempt stamp aged past the interval
(manufactured time passage, recorded) -> real probe succeeds
against the live fort and a sell list is derived.

VG-1 leg B: SIGTERM the recorded scratch daemon after ready
(exit time, journal rows). Leg C: respawn on the same state
dir/port and SIGTERM during startup (first starting phase
observed); daemon must exit promptly with no planner tick and
no stop-quicksave journal rows, port freed. Leg D: respawn,
wait ready, re-record the stack with the new daemon pid, and
fetch a normal authenticated snapshot.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/lp-vg-live")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "lp-vg-live"
SCRATCH_DF = REPO / "scratch" / "m2-embark" / "df"
STATE_DIR = SCRATCH / "state"
PROBE_STATE = SCRATCH / "probe-state-vg5"
STACK_JSON = SCRATCH / "stack.json"
DISPLAY = ":98"
DF_PORT = 5001
PORT = 8770

sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402

OUT: dict = {"manufactured": [], "vg5": {}, "vg1": {}}


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def http_get(path: str, token: str | None = None):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30.0) as resp:
            raw = resp.read().decode()
            try:
                return resp.status, json.loads(raw)
            except ValueError:
                return resp.status, {"text_len": len(raw),
                                     "head": raw[:200]}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"text_len": len(raw), "head": raw[:200]}


def journal_counts(db_path: Path) -> dict:
    db = sqlite3.connect(str(db_path))
    rows = db.execute(
        "SELECT kind, COUNT(*) FROM daemon_events GROUP BY kind"
    ).fetchall()
    db.close()
    return {k: n for k, n in rows}


def journal_rows(db_path: Path, kind: str) -> list[dict]:
    db = sqlite3.connect(str(db_path))
    rows = db.execute(
        "SELECT id, tick, detail FROM daemon_events WHERE kind=? "
        "ORDER BY id", (kind,)).fetchall()
    db.close()
    return [{"id": r[0], "tick": r[1], "detail": r[2]} for r in rows]


class FailingClient:
    """Injected probe failure: burn 3 s, then raise."""

    def __init__(self) -> None:
        self.calls = 0

    def run_lua_json(self, code, timeout=None):
        self.calls += 1
        time.sleep(3.0)
        raise RuntimeError("injected item-values probe failure")


def vg5() -> None:
    c = DFHackClient("127.0.0.1", DF_PORT, timeout=30.0)
    c.connect()
    state = collect(c)
    log(f"VG-5 state tick {state['status']['year_tick']}")
    if PROBE_STATE.exists():
        shutil.rmtree(PROBE_STATE)
    daemon = Daemon(
        config=DaemonConfig(http_port=8779, df_port=DF_PORT,
                            display=DISPLAY,
                            df_dir=str(SCRATCH_DF),
                            loop_paused=True, diary_enabled=False),
        state_dir=PROBE_STATE)
    failing = FailingClient()
    daemon.client = failing  # type: ignore[assignment]
    OUT["manufactured"].append(
        "VG-5 trade_possible=True forced (no depot on clean base) "
        "and probe failure injected via client wrapper "
        "(3 s burn then raise)")
    calls = []
    for i in range(6):
        t0 = time.monotonic()
        sell, status = daemon._derive_sell_list(
            state, None, trade_possible=True)
        dt = time.monotonic() - t0
        calls.append({"call": i + 1, "s": round(dt, 3),
                      "sell_is_none": sell is None,
                      "status": status})
        log(f"VG-5 call {i + 1}: {dt:.2f}s sell={sell is not None} "
            f"status={status!r}")
    errors = journal_rows(PROBE_STATE / "journal.db", "trading_error")
    OUT["vg5"].update({
        "calls": calls, "probe_attempts": failing.calls,
        "trading_error_rows": errors,
        "interval_s": daemon._item_values_interval,
        "failures": daemon._item_values_failures})
    log(f"VG-5 probe attempts {failing.calls}, trading_error "
        f"rows {len(errors)}, interval "
        f"{daemon._item_values_interval:.0f}s")
    # Recovery: real client, attempt stamp aged past interval.
    daemon.client = c
    daemon._item_values_at -= daemon._item_values_interval + 60.0
    OUT["manufactured"].append(
        "VG-5 attempt stamp aged past the backoff interval "
        "(simulated 600 s+ passage) before recovery call")
    t0 = time.monotonic()
    sell, status = daemon._derive_sell_list(
        state, None, trade_possible=True)
    dt = time.monotonic() - t0
    OUT["vg5"]["recovery"] = {
        "s": round(dt, 2), "sell_is_none": sell is None,
        "status": status,
        "sell_keys": sorted(sell)[:12] if isinstance(sell, dict)
        else None,
        "failures_after": daemon._item_values_failures,
        "error_after": daemon._item_values_error}
    log(f"VG-5 recovery: {dt:.2f}s sell={sell is not None} "
        f"status={status!r}")
    c.close()


def spawn_daemon(log_name: str) -> subprocess.Popen:
    env = dict(os.environ)
    env.pop("DFH_AGENT_TOKEN", None)
    env["PYTHONPATH"] = str(WT / "src")
    env["PYTHONUNBUFFERED"] = "1"
    fh = open(SCRATCH / log_name, "wb")
    return subprocess.Popen(
        [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
         "--port", str(PORT), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
        cwd=str(WT), env=env, stdout=fh, stderr=subprocess.STDOUT,
        start_new_session=True)


def wait_exit(pid: int, timeout: float = 180.0) -> float:
    # A zombie child still answers kill(pid, 0); /proc state Z
    # is exited for our purposes (the parent reaps on poll).
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
            if stat.rsplit(")", 1)[1].split()[0] == "Z":
                return time.monotonic() - t0
        except (FileNotFoundError, IndexError):
            return time.monotonic() - t0
        time.sleep(0.1)
    raise SystemExit(f"pid {pid} did not exit in {timeout}s")


def vg1() -> None:
    stack = json.loads(STACK_JSON.read_text())
    log(f"stack record: {stack}")
    daemon_pid = stack["pids"]["daemon"]
    if not Path(f"/proc/{daemon_pid}").exists():
        # Rerun after a previous leg stopped the daemon: spawn a
        # fresh ready daemon as the leg-B target.
        proc0 = spawn_daemon("daemon-vg1b0.log")
        daemon_pid = proc0.pid
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            try:
                code, body = http_get("/v1/health")
            except Exception:
                code, body = None, {}
            if code == 200 and body.get("ready") is True:
                break
            time.sleep(0.05)
        log(f"leg B target respawned pid {daemon_pid} ready")
    counts0 = journal_counts(STATE_DIR / "journal.db")
    # Leg B: SIGTERM after ready.
    t0 = time.monotonic()
    os.kill(daemon_pid, signal.SIGTERM)
    exit_s = wait_exit(daemon_pid)
    counts1 = journal_counts(STATE_DIR / "journal.db")
    OUT["vg1"]["sigterm_after_ready"] = {
        "pid": daemon_pid, "exit_s": round(exit_s, 2),
        "journal_delta": {k: counts1.get(k, 0) - counts0.get(k, 0)
                          for k in set(counts0) | set(counts1)
                          if counts1.get(k, 0) != counts0.get(k, 0)}}
    log(f"VG-1 leg B SIGTERM ready daemon {daemon_pid}: exited "
        f"in {exit_s:.2f}s delta "
        f"{OUT['vg1']['sigterm_after_ready']['journal_delta']}")
    # Leg C: respawn, SIGTERM during startup.
    counts2 = journal_counts(STATE_DIR / "journal.db")
    proc = spawn_daemon("daemon-vg1c.log")
    t_spawn = time.monotonic()
    phase_seen = None
    deadline = t_spawn + 120
    while time.monotonic() < deadline:
        try:
            code, body = http_get("/v1/health")
        except Exception:
            code, body = None, {}
        if code == 200 and body.get("starting"):
            phase_seen = body.get("startup_phase")
            break
        if code == 200 and body.get("ready"):
            phase_seen = "ready (missed starting window)"
            break
        time.sleep(0.02)
    at_s = time.monotonic() - t_spawn
    os.kill(proc.pid, signal.SIGTERM)
    exit_s = wait_exit(proc.pid)
    counts3 = journal_counts(STATE_DIR / "journal.db")
    delta = {k: counts3.get(k, 0) - counts2.get(k, 0)
             for k in set(counts2) | set(counts3)
             if counts3.get(k, 0) != counts2.get(k, 0)}
    OUT["vg1"]["sigterm_during_startup"] = {
        "pid": proc.pid, "phase_at_sigterm": phase_seen,
        "sigterm_at_s": round(at_s, 2),
        "exit_s": round(exit_s, 2), "journal_delta": delta}
    log(f"VG-1 leg C SIGTERM during startup phase={phase_seen} "
        f"at {at_s:.2f}s: exited in {exit_s:.2f}s delta {delta}")
    # Leg D: respawn to ready, re-record stack, snapshot.
    proc = spawn_daemon("daemon-vg1d.log")
    t_spawn = time.monotonic()
    first_health = None
    ready_s = None
    while time.monotonic() - t_spawn < 300:
        try:
            code, body = http_get("/v1/health")
        except Exception:
            code, body = None, {}
        now = time.monotonic() - t_spawn
        if code == 200 and body.get("ok"):
            if first_health is None:
                first_health = now
            if body.get("ready") is True:
                ready_s = now
                break
        time.sleep(0.05)
    if ready_s is None:
        raise SystemExit("leg D daemon never ready")
    token = (STATE_DIR / "token").read_text().strip()
    t0 = time.monotonic()
    code, body = http_get("/v1/snapshot", token)
    snap_s = time.monotonic() - t0
    OUT["vg1"]["respawn_ready"] = {
        "pid": proc.pid, "first_health_s": round(first_health, 2),
        "ready_s": round(ready_s, 2),
        "snapshot_code": code, "snapshot_s": round(snap_s, 2),
        "snapshot_keys": sorted(body)[:15]
        if isinstance(body, dict) else None}
    log(f"VG-1 leg D daemon {proc.pid} health "
        f"{first_health:.2f}s ready {ready_s:.2f}s snapshot "
        f"{code} in {snap_s:.2f}s keys "
        f"{OUT['vg1']['respawn_ready']['snapshot_keys']}")
    rec = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "lp-vg-live",
         "--df-dir", str(SCRATCH_DF), "--state-dir", str(STATE_DIR),
         "--display", DISPLAY, "--http-port", str(PORT),
         "--df-port", str(DF_PORT), "--daemon-pid", str(proc.pid),
         "--df-pid", str(stack["pids"]["df"]),
         "--xvfb-pid", str(stack["pids"]["xvfb"]),
         "--out", str(STACK_JSON)],
        cwd=str(WT), capture_output=True, text=True, timeout=60)
    log(f"re-record rc={rec.returncode}: "
        f"{(rec.stdout + rec.stderr).strip()}")
    if rec.returncode != 0:
        raise SystemExit("re-record failed")
    OUT["vg1"]["final_daemon_pid"] = proc.pid


def main() -> int:
    vg5()
    vg1()
    (SCRATCH / "vg-probe.json").write_text(
        json.dumps(OUT, indent=2, default=str))
    log("wrote vg-probe.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
