#!/usr/bin/env python
"""Reproduce the planner-first-tick wedge on scratch (OLD code) — v2.

Dense cadence: restarts ONLY the scratch daemon (DF stays loaded),
then hammers /v1/snapshot with N concurrent fetchers in a tight
loop from the moment the daemon is healthy — the decider worker's
5-min cadence compressed to saturation. Before the first tick
there is no cached snapshot, so EVERY fetch takes the fresh path:
it holds rpc_lock for its whole collect (+ the one-off placement
warm), and the planner's first tick — which needs the same lock
for its own cold collect — waits behind it. CPython's RLock is
unfair, so a fresh fetch barges ahead of the waiting planner
again and again; the planner starves with 0 CPU while fetchers
cycle through the lock.

Samples every 5 s via the in-process /v1/debug/threads endpoint
(no ptrace: py-spy is blocked by yama ptrace_scope=1 on this
machine): planner thread CPU + stack, snapshot handler stacks,
journal decision count, /v1/decider/prompt status. After the
fetch window ends the fetchers stop and the run watches the
planner recover — recovery on fetcher-stop is itself the
signature of starvation (a circular wait would not clear).

Runs ~7 min. Writes repro2.log + repro2-threads.log.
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
LOG = PROOF_DIR / "repro2.log"
THREADS_LOG = PROOF_DIR / "repro2-threads.log"

FETCHERS = 6
FETCH_WINDOW_S = 300.0
RECOVERY_S = 90.0

_fh = open(LOG, "wb")
_th = open(THREADS_LOG, "wb")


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
    """utime+stime (clock ticks) + wchan of the dfh-planner thread."""
    try:
        for entry in Path(f"/proc/{pid}/task").iterdir():
            try:
                comm = (entry / "comm").read_text().strip()
            except OSError:
                continue
            if comm != "dfh-planner":
                continue
            parts = (entry / "stat").read_text().split()
            try:
                wchan = (entry / "wchan").read_text().strip()
            except OSError:
                wchan = "?"
            return (f"tid={entry.name} "
                    f"utime+stime={int(parts[13]) + int(parts[14])} "
                    f"wchan={wchan}")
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


def http_get_raw(path: str, token: str, timeout: float
                 ) -> tuple[int | str, bytes]:
    """GET returning the raw body (http_get returns only a summary)."""
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}",
        headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except Exception as exc:  # noqa: BLE001 - timeout etc.
        return "ERR", f"{type(exc).__name__}: {exc}".encode()


def planner_stack(token: str) -> str:
    """One-line summary of the dfh-planner thread's stack top."""
    status, body = http_get_raw("/v1/debug/threads", token, 10.0)
    if status != 200:
        return f"threads-endpoint status={status}"
    try:
        data = json.loads(body)
    except Exception as exc:  # noqa: BLE001
        return f"threads-endpoint unparsable: {exc}"
    for t in data.get("threads", []):
        if t.get("name") == "dfh-planner":
            stack = t.get("stack") or []
            top = stack[0] if stack else "(empty)"
            # The interesting frame: the first frame outside
            # threading.py internals.
            interesting = next(
                (f for f in stack if "threading.py" not in f), top)
            return f"planner top: {top[:150]} || first-nonthreading: {interesting[:200]}"
    return "planner thread absent from dump"


def fetch_worker(n: int, token: str, stop: threading.Event) -> None:
    i = 0
    while not stop.is_set():
        i += 1
        t0 = time.monotonic()
        status, info = http_get("/v1/snapshot", token, 240.0)
        log(f"fetch#{n}.{i} END status={status} "
            f"after {time.monotonic() - t0:.1f}s info={info}")


def main() -> int:
    import bringup  # noqa: E402

    stack = json.loads(STACK_JSON.read_text())
    old_pid = stack["daemon_pid"]
    log(f"old daemon pid {old_pid}")
    log(f"baseline decisions before restart: {decisions_count()}")
    os.kill(old_pid, signal.SIGTERM)
    deadline = time.monotonic() + 240.0
    while pid_alive(old_pid) and time.monotonic() < deadline:
        time.sleep(2.0)
    if pid_alive(old_pid):
        log("old daemon did NOT exit in 240 s — aborting, no SIGKILL")
        return 2
    log("old daemon exited after SIGTERM")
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
    # Full threads dump at healthy, for the record.
    status, body = http_get_raw("/v1/debug/threads", token, 10.0)
    _th.write(f"===== healthy +0s status={status} =====\n".encode()
              + body + b"\n")
    _th.flush()

    stop = threading.Event()
    fetchers = []
    for n in range(1, FETCHERS + 1):
        th = threading.Thread(target=fetch_worker, args=(n, token, stop),
                              daemon=True)
        th.start()
        fetchers.append(th)
    log(f"{FETCHERS} fetchers started (tight loop, /v1/snapshot)")

    end = t_healthy + FETCH_WINDOW_S
    sample = 0
    while time.monotonic() < end:
        time.sleep(5.0)
        sample += 1
        el = time.monotonic() - t_healthy
        status, body = http_get_raw("/v1/debug/threads", token, 10.0)
        _th.write(f"\n===== +{el:.0f}s status={status} =====\n".encode()
                  + body + b"\n")
        _th.flush()
        ps, _ = http_get("/v1/decider/prompt", token, 5.0)
        log(f"sample#{sample} +{el:.0f}s planner_cpu={planner_cpu(dproc.pid)} "
            f"decisions={decisions_count()} prompt_status={ps} "
            f"{planner_stack(token)}")
    stop.set()
    log("fetchers stopped; watching recovery for "
        f"{RECOVERY_S:.0f}s")
    for th in fetchers:
        th.join(timeout=30.0)
    rec_end = time.monotonic() + RECOVERY_S
    while time.monotonic() < rec_end:
        time.sleep(10.0)
        el = time.monotonic() - t_healthy
        ps, _ = http_get("/v1/decider/prompt", token, 5.0)
        log(f"recovery +{el:.0f}s planner_cpu={planner_cpu(dproc.pid)} "
            f"decisions={decisions_count()} prompt_status={ps} "
            f"{planner_stack(token)}")
    status, body = http_get_raw("/v1/debug/threads", token, 10.0)
    _th.write(f"\n===== FINAL status={status} =====\n".encode()
              + body + b"\n")
    _th.flush()
    log(f"FINAL decisions={decisions_count()} "
        f"planner_cpu={planner_cpu(dproc.pid)}")
    ps, info = http_get("/v1/decider/prompt", token, 5.0)
    log(f"FINAL prompt_status={ps} info={info}")
    log("REPRO2-DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
