#!/usr/bin/env python
"""Reproduce the planner-first-tick deadlock on scratch (OLD code).

Restarts ONLY the scratch daemon (DF stays loaded), then fires a
/ v1/snapshot fetch every 45 s from just after the daemon becomes
healthy — the first fetch lands in the window between daemon start
and the planner's first tick (30 s), wins the rpc_lock race, and
runs its minutes-long cold collect while the planner's first tick
waits. Later fetches queue behind it, mimicking the decider
worker's 5-min cadence (compressed) — the unfair RLock lets a
queued snapshot holder grab the lock ahead of the waiting planner,
so the planner starves across successive holders.

Samples every 10 s: py-spy thread dump of the daemon, the
dfh-planner thread's CPU, the scratch journal's decision count,
and /v1/decider/prompt status. Runs ~6 min. Writes repro.log.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
import urllib.error
from pathlib import Path

sys.path.insert(0, "/home/mikey/urist-worktrees/planner-first-tick-deadlock"
                   "/proof/planner-first-tick-deadlock")

WT = Path("/home/mikey/urist-worktrees/planner-first-tick-deadlock")
SCRATCH = Path("/home/mikey/urist/scratch/planner-first-tick-deadlock")
STATE_DIR = SCRATCH / "state"
PROOF_DIR = WT / "proof" / "planner-first-tick-deadlock"
STACK_JSON = PROOF_DIR / "stack.json"
PORT = 8791
LOG = PROOF_DIR / "repro.log"

_fh = open(LOG, "wb")


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}\n"
    print(line, end="", flush=True)
    _fh.write(line.encode())
    _fh.flush()


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def planner_cpu(pid: int) -> str:
    """utime+stime (clock ticks) of the dfh-planner thread, or ?."""
    try:
        for entry in Path(f"/proc/{pid}/task").iterdir():
            try:
                comm = (entry / "comm").read_text().strip()
            except OSError:
                continue
            if comm != "dfh-planner":
                continue
            parts = (entry / "stat").read_text().split()
            return f"tid={entry.name} utime+stime={int(parts[13]) + int(parts[14])}"
    except OSError:
        pass
    return "planner-thread-not-found"


def decisions_count() -> int | str:
    try:
        uri = f"file:{STATE_DIR / 'journal.db'}?mode=ro"
        c = sqlite3.connect(uri, uri=True, timeout=5.0)
        n = c.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
        c.close()
        return n
    except Exception as exc:  # noqa: BLE001 - report, don't die
        return f"?({exc})"


def http_get(path: str, token: str, timeout: float) -> tuple[int | str, str]:
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}",
        headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, f"{len(body)} bytes"
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")[:160]
    except Exception as exc:  # noqa: BLE001 - timeout etc.
        return "ERR", f"{type(exc).__name__}: {exc}"


def fetch_worker(n: int, token: str, timeout: float = 240.0) -> None:
    t0 = time.monotonic()
    log(f"fetch#{n} START GET /v1/snapshot")
    status, info = http_get("/v1/snapshot", token, timeout)
    log(f"fetch#{n} END status={status} after {time.monotonic() - t0:.1f}s "
        f"info={info}")


def main() -> int:
    import bringup  # noqa: E402

    stack = json.loads(STACK_JSON.read_text())
    old_pid = stack["daemon_pid"]
    log(f"old daemon pid {old_pid}")
    shutil.copy(PROOF_DIR / "daemon.log",
                PROOF_DIR / "repro-baseline-daemon.log")
    log(f"baseline decisions before restart: {decisions_count()}")
    os.kill(old_pid, signal.SIGTERM)
    deadline = time.monotonic() + 240.0
    while pid_alive(old_pid) and time.monotonic() < deadline:
        time.sleep(2.0)
    if pid_alive(old_pid):
        log("old daemon did NOT exit in 240 s — aborting, no SIGKILL")
        return 2
    log(f"old daemon exited after SIGTERM")
    t_start = time.monotonic()
    dproc = bringup.start_daemon()
    health = bringup.wait_health()
    t_healthy = time.monotonic()
    log(f"new daemon pid {dproc.pid} healthy at +{t_healthy - t_start:.1f}s: "
        f"{health.get('busy')=}")
    stack["daemon_pid"] = dproc.pid
    STACK_JSON.write_text(json.dumps(stack, indent=2))
    token = (STATE_DIR / "token").read_text().strip()
    log(f"token loaded ({len(token)} chars)")

    stop = threading.Event()

    def sampler() -> None:
        while not stop.wait(10.0):
            el = time.monotonic() - t_healthy
            try:
                dump = subprocess.run(
                    ["/home/mikey/.local/bin/py-spy", "dump",
                     "--pid", str(dproc.pid)],
                    capture_output=True, text=True, timeout=20.0)
                out = (dump.stdout or "") + (dump.stderr or "")
            except Exception as exc:  # noqa: BLE001
                out = f"py-spy failed: {exc}"
            with open(PROOF_DIR / "repro-pyspy.log", "ab") as pf:
                pf.write(f"\n===== +{el:.0f}s =====\n{out}".encode())
            ps, _ = http_get("/v1/decider/prompt", token, 5.0)
            log(f"sample +{el:.0f}s planner_cpu={planner_cpu(dproc.pid)} "
                f"decisions={decisions_count()} prompt_status={ps}")

    st = threading.Thread(target=sampler, daemon=True)
    st.start()
    # Six fetches, 45 s apart, starting +2 s after healthy.
    threads = []
    for i in range(6):
        target = t_healthy + 2.0 + i * 45.0
        delay = target - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        th = threading.Thread(target=fetch_worker,
                              args=(i + 1, token), daemon=True)
        th.start()
        threads.append(th)
    end = t_healthy + 330.0
    while time.monotonic() < end:
        time.sleep(5.0)
    stop.set()
    time.sleep(1.0)
    for th in threads:
        th.join(timeout=10.0)
    log(f"FINAL decisions={decisions_count()} "
        f"planner_cpu={planner_cpu(dproc.pid)}")
    ps, info = http_get("/v1/decider/prompt", token, 5.0)
    log(f"FINAL prompt_status={ps} info={info}")
    log("REPRO-DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
