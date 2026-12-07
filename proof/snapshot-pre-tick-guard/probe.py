#!/usr/bin/env python
"""Restart proof driver for snapshot-pre-tick-guard.

Own scratch stack only (display :118, RPC 5018, HTTP 8802, state dir
~/workspace/df-agent-harness/scratch/snapshot-pre-tick-guard/state).
Never the live S2 daemon/fort (Mikey's machine is asleep; live work
is blocked).

What it does, per phase (phase 0 = baseline, phases 1-2 = cold-fetch):
  1. SIGTERM the scratch daemon, wait for the port to free, relaunch
     it with the same argv (state dir kept: token/journal/store),
     and RE-RECORD the stack (teardown_scratch.py record) with the
     new daemon pid — the proof track's teardown caught a stale-pid
     survivor via the port check (PROOF.md §6 there); this probe
     never lets the recorded pid go stale.
  2. Wait for /v1/health 200.
  3. Poll the lock-free /v1/decider/prompt every 2 s until it answers
     200 — that is the cache-warm moment (first planner tick landed).
     Prompt polls can never barge the cold collect.
  4. In phases 1-2 only: at +35 s and +50 s after daemon start,
     issue ONE authenticated GET /v1/snapshot each and record
     status / error code / latency. Expected (the fix under proof):
     503 COLLECT_IN_PROGRESS with the warming detail, in well under
     a second. BEFORE the fix those fetches landed BEFORE the first
     tick's flag was set (the planner thread starts ~+21-36 s, waits
     one 30 s interval, then runs _pause_guard() before setting
     _first_tick_in_flight — the flag lands ~+51-66 s, not ~+30 s),
     so they took the free lock and ran their own fresh collect
     instead of 503ing (proof/snapshot-endpoint-live-proof/PROOF.md
     §4.1). Run B (probe2.py) targets the in-flight window and
     re-verifies the 503 there.
  5. Once warm, measure the warm-cache path: 10 sequential
     authenticated GET /v1/snapshot, record every latency.

Phase 0 issues NO snapshot fetch before warm, so its warm time is
the uncontended baseline the cold-fetch phases are compared against
(a barging fetch would push the warm time out).

Usage: <worktree .venv python> probe.py
Writes results.jsonl + summary.json into the proof dir.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/snapshot-pre-tick-guard")
VENV = Path("/home/hatch/workspace/df-agent-harness/.venv/bin/python")
SCRATCH = Path("/home/hatch/workspace/df-agent-harness/scratch"
               "/snapshot-pre-tick-guard")
STATE_DIR = SCRATCH / "state"
SCRATCH_DF = SCRATCH / "df"
STACK_JSON = SCRATCH / "stack.json"
PROOF_DIR = WT / "proof" / "snapshot-pre-tick-guard"
PORT = 8802
DF_PORT = 5018
DISPLAY = ":118"
BASE = f"http://127.0.0.1:{PORT}"
RESULTS = PROOF_DIR / "results.jsonl"

COLD_FETCH_AT = (35.0, 50.0)  # seconds after daemon start
WARM_FETCHES = 10


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def emit(rec: dict) -> None:
    rec["wall"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    with open(RESULTS, "a") as fh:
        fh.write(json.dumps(rec) + "\n")


def read_token() -> str:
    token = (STATE_DIR / "token").read_text().strip()
    if not token:
        raise SystemExit("state-dir token file empty")
    return token


def fetch(path: str, token: str, timeout: float) -> dict:
    """One authenticated GET. Never raises: the outcome IS the data."""
    url = f"{BASE}{path}"
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {token}"})
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode(errors="replace")
            lat = time.monotonic() - t0
            out: dict = {"path": path, "status": resp.status,
                         "latency_s": round(lat, 4), "error": None}
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                return {**out, "body": body[:200]}
            if resp.status == 200:
                return {**out,
                        "fresh": data.get("fresh"),
                        "snapshot_tick": data.get("snapshot_tick"),
                        "loop_tick": data.get("loop_tick"),
                        "snapshot_age_s": data.get("snapshot_age_s")}
            return {**out, "error": data.get("error"),
                    "message": (data.get("message") or "")[:160]}
    except urllib.error.HTTPError as exc:
        lat = time.monotonic() - t0
        try:
            data = json.loads(exc.read().decode(errors="replace"))
        except Exception:  # noqa: BLE001
            data = {}
        return {"path": path, "status": exc.code,
                "latency_s": round(lat, 4),
                "error": data.get("error"),
                "message": (data.get("message") or "")[:160]}
    except Exception as exc:  # noqa: BLE001 - timeout/refused recorded
        return {"path": path, "status": None,
                "latency_s": round(time.monotonic() - t0, 4),
                "error": type(exc).__name__, "message": str(exc)[:160]}


def port_free(port: int) -> bool:
    # SO_REUSEADDR, like the daemon's own HTTP server: a plain bind
    # fails while TIME_WAIT sockets from the dead daemon's recent
    # connections still hold the local port (60 s), even though no
    # listener exists. Without this the probe refused to relaunch
    # after phase 0 (probe attempt 1: "port 8802 never freed").
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def daemon_pid() -> int | None:
    """Scratch daemon pid by cmdline match (the ``daemon`` subcommand
    does not write daemon.pid — only ``dfh.py start`` does)."""
    needle = f"--port\x00{PORT}\x00".encode()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmd = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if b"dfh.py" in cmd and b"daemon" in cmd and needle in cmd:
            return int(entry.name)
    return None


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except OSError:
        return False


def restart_daemon(phase: int) -> tuple[float, subprocess.Popen]:
    """Stop the scratch daemon and relaunch it. Returns (t_start, proc)."""
    pid = daemon_pid()
    if pid is not None and pid_alive(pid):
        log(f"phase {phase}: SIGTERM daemon pid {pid}")
        os.kill(pid, signal.SIGTERM)
        # Grace is 90 s, not 30: a daemon SIGTERMed mid-tick finishes
        # the tick first (attempt 1: tick 1 ran 52 s, "stopped" 28 s
        # after SIGTERM), and a SIGKILL mid-tick is a crash, not a
        # deploy stop. If it is still alive after 90 s, SIGKILL and
        # say so in the log.
        deadline = time.monotonic() + 90.0
        while pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.25)
        if pid_alive(pid):
            log(f"phase {phase}: daemon pid {pid} ignored SIGTERM, SIGKILL")
            os.kill(pid, signal.SIGKILL)
            time.sleep(1.0)
    deadline = time.monotonic() + 30.0
    while not port_free(PORT) and time.monotonic() < deadline:
        time.sleep(0.25)
    if not port_free(PORT):
        raise SystemExit(f"phase {phase}: port {PORT} never freed")
    env = dict(os.environ)
    env.pop("DFH_AGENT_TOKEN", None)
    env["PYTHONPATH"] = str(WT / "src")
    env["PYTHONUNBUFFERED"] = "1"
    fh = open(PROOF_DIR / f"daemon-restart-{phase}.log", "wb")
    t_start = time.monotonic()
    proc = subprocess.Popen(
        [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
         "--port", str(PORT), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
        cwd=str(WT), env=env,
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    log(f"phase {phase}: daemon relaunched pid {proc.pid} "
        f"(log daemon-restart-{phase}.log)")
    emit({"event": "daemon_restart", "phase": phase,
          "pid": proc.pid, "t_start_offset_s": 0.0})
    _rerecord_stack(proc.pid, phase)
    return t_start, proc


def _rerecord_stack(daemon_pid: int, phase: int) -> None:
    """Re-record the stack with the relaunched daemon's pid.

    The proof track's teardown caught a stale-pid survivor via the
    port check: its stack.json still named the bringup daemon after
    6 restarts. The df/xvfb pids never change across a daemon
    restart, so they are read back from the recorded stack; only
    the daemon pid is replaced. A failed re-record aborts the
    probe — running restarts against a stale stack file is how
    the survivor happened."""
    try:
        stack = json.loads(STACK_JSON.read_text())
    except Exception as exc:  # noqa: BLE001 - abort, never guess pids
        raise SystemExit(
            f"phase {phase}: cannot read {STACK_JSON}: {exc}") from exc
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "snapshot-pre-tick-guard",
         "--df-dir", str(SCRATCH_DF),
         "--state-dir", str(STATE_DIR),
         "--display", DISPLAY, "--http-port", str(PORT),
         "--df-port", str(DF_PORT),
         "--daemon-pid", str(daemon_pid),
         "--df-pid", str(stack["pids"]["df"]),
         "--xvfb-pid", str(stack["pids"]["xvfb"]),
         "--out", str(STACK_JSON)],
        cwd=str(WT), capture_output=True, text=True, timeout=60)
    log(f"phase {phase}: teardown re-record rc={proc.returncode}: "
        f"{(proc.stdout + proc.stderr).strip()}")
    if proc.returncode != 0:
        raise SystemExit(
            f"phase {phase}: teardown_scratch re-record failed")


def wait_health(token: str, t_start: float, timeout_s: float = 120.0) -> float:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        res = fetch("/v1/health", token, timeout=5.0)
        if res["status"] == 200:
            off = time.monotonic() - t_start
            log(f"health 200 at +{off:.1f}s")
            emit({"event": "health_ok", "offset_s": round(off, 2)})
            return off
        time.sleep(1.0)
    raise SystemExit("daemon never became healthy after restart")


def run_phase(phase: int, token: str, cold_fetch: bool) -> dict:
    t_start, proc = restart_daemon(phase)
    health_off = wait_health(token, t_start)
    # Poll the lock-free prompt route until the cache warms. Snapshot
    # fetches (phases 1-3) go out only at the +35 s / +50 s marks,
    # after the first tick (~+30 s) has started.
    warm_off: float | None = None
    prompt_samples: list[dict] = []
    cold_fetches: list[dict] = []
    fired = [False, False]
    deadline = time.monotonic() + 600.0
    while time.monotonic() < deadline:
        now = time.monotonic() - t_start
        if cold_fetch:
            for i, at in enumerate(COLD_FETCH_AT):
                if not fired[i] and now >= at:
                    fired[i] = True
                    res = fetch("/v1/snapshot", token, timeout=10.0)
                    res["offset_s"] = round(time.monotonic() - t_start, 2)
                    cold_fetches.append(res)
                    emit({"event": "cold_fetch", "phase": phase, **res})
                    log(f"phase {phase}: cold fetch @{res['offset_s']}s -> "
                        f"{res['status']} {res['error']} "
                        f"in {res['latency_s']}s")
        pres = fetch("/v1/decider/prompt", token, timeout=5.0)
        pres["offset_s"] = round(time.monotonic() - t_start, 2)
        if len(prompt_samples) < 3 or pres["status"] == 200:
            prompt_samples.append(pres)
        if pres["status"] == 200:
            warm_off = time.monotonic() - t_start
            log(f"phase {phase}: cache warm (prompt 200) at +{warm_off:.1f}s")
            emit({"event": "cache_warm", "phase": phase,
                  "offset_s": round(warm_off, 2),
                  "prompt_latency_s": pres["latency_s"]})
            break
        time.sleep(2.0)
    if warm_off is None:
        raise SystemExit(f"phase {phase}: cache never warmed in 600 s")
    # Warm-cache latency: 10 sequential snapshot fetches.
    warm_lat: list[dict] = []
    for i in range(WARM_FETCHES):
        res = fetch("/v1/snapshot", token, timeout=30.0)
        res["offset_s"] = round(time.monotonic() - t_start, 2)
        res["n"] = i + 1
        warm_lat.append(res)
        emit({"event": "warm_fetch", "phase": phase, **res})
    lats = [r["latency_s"] for r in warm_lat if r["status"] == 200]
    summary = {
        "phase": phase, "cold_fetch": cold_fetch,
        "daemon_pid": proc.pid, "health_at_s": round(health_off, 2),
        "cache_warm_at_s": round(warm_off, 2),
        "cold_fetches": cold_fetches,
        "prompt_first_samples": prompt_samples[:3],
        "warm_fetch_count": len(warm_lat),
        "warm_fetch_ok": len(lats),
        "warm_latency_s": {
            "min": round(min(lats), 4) if lats else None,
            "median": round(sorted(lats)[len(lats) // 2], 4)
            if lats else None,
            "max": round(max(lats), 4) if lats else None,
            "all": [round(x, 4) for x in lats],
        },
        "snapshot_tick": warm_lat[-1].get("snapshot_tick")
        if warm_lat else None,
        "loop_tick": warm_lat[-1].get("loop_tick") if warm_lat else None,
    }
    emit({"event": "phase_summary", **summary})
    log(f"phase {phase}: warm={warm_off:.1f}s "
        f"lat min/med/max={summary['warm_latency_s']['min']}/"
        f"{summary['warm_latency_s']['median']}/"
        f"{summary['warm_latency_s']['max']}s "
        f"tick={summary['snapshot_tick']} loop={summary['loop_tick']}")
    return summary


def main() -> int:
    PROOF_DIR.mkdir(parents=True, exist_ok=True)
    if RESULTS.exists():
        RESULTS.unlink()
    token = read_token()
    if daemon_pid() is None:
        raise SystemExit("no daemon running — run bringup.py first")
    summaries = []
    summaries.append(run_phase(0, token, cold_fetch=False))
    for phase in (1, 2):
        summaries.append(run_phase(phase, token, cold_fetch=True))
    summary = {"phases": summaries,
               "verdict": {
                   "warm_latency_max_s": max(
                       s["warm_latency_s"]["max"] or 0 for s in summaries),
                   "warm_times_s": [s["cache_warm_at_s"] for s in summaries],
                   "cold_fetch_codes": [
                       (c["status"], c["error"])
                       for s in summaries for c in s["cold_fetches"]],
                   "cold_fetch_max_latency_s": max(
                       (c["latency_s"] for s in summaries
                        for c in s["cold_fetches"]), default=None),
               }}
    (PROOF_DIR / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n")
    print("PROBE-OK " + json.dumps(summary["verdict"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
