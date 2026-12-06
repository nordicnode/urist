#!/usr/bin/env python
"""Fix proof for the planner-first-tick wedge (FIXED code).

Same shape as repro2 (dense cadence): restarts ONLY the scratch
daemon (DF stays loaded), then hammers /v1/snapshot with 6
concurrent fetchers in a tight loop from the moment the daemon is
healthy. Difference from repro2: each fetcher stops after its
first 200 — once the cache is warm the fetches serve cached and
do not touch the lock, so continued hammering would only churn
request threads (repro2's post-warm hot loop hit ~200k fetches).

Expected on the fixed code: fetches in the cold window 503 with
COLLECT_IN_PROGRESS (flag set once the first tick starts, or the
lock busy with another fetch's collect) instead of queueing
behind the planner; the planner's first tick lands on its
uncontended timing (~+50 s, repro v1) instead of repro2's +120 s;
decisions land and /v1/decider/prompt goes 200. The fetch END
lines are the evidence: early 503s with first_tick_in_flight
true, then 200s once the cache warms.

Runs until the first decision + 60 s (max 240 s). Writes
fixproof.log + fixproof-threads.log.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import sqlite3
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
LOG = PROOF_DIR / "fixproof.log"
THREADS_LOG = PROOF_DIR / "fixproof-threads.log"

FETCHERS = 6
MAX_S = 240.0
AFTER_FIRST_DECISION_S = 60.0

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
        return exc.code, exc.read().decode(errors="replace")[:300]
    except Exception as exc:  # noqa: BLE001 - timeout etc.
        return "ERR", f"{type(exc).__name__}: {exc}"


def http_get_raw(path: str, token: str, timeout: float
                 ) -> tuple[int | str, bytes]:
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
            interesting = next(
                (f for f in stack if "threading.py" not in f), top)
            return f"planner top: {top[:150]} || first-nonthreading: {interesting[:200]}"
    return "planner thread absent from dump"


def fetch_worker(n: int, token: str, stop: threading.Event,
                 counts: dict) -> None:
    i = 0
    while not stop.is_set():
        i += 1
        t0 = time.monotonic()
        status, info = http_get("/v1/snapshot", token, 240.0)
        dt = time.monotonic() - t0
        key = str(status)
        counts[key] = counts.get(key, 0) + 1
        log(f"fetch#{n}.{i} END status={status} after {dt:.1f}s "
            f"info={info}")
        if status == 200:
            return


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
    status, body = http_get_raw("/v1/debug/threads", token, 10.0)
    _th.write(f"===== healthy +0s status={status} =====\n".encode()
              + body + b"\n")
    _th.flush()

    stop = threading.Event()
    counts: dict = {}
    fetchers = []
    for n in range(1, FETCHERS + 1):
        th = threading.Thread(target=fetch_worker,
                              args=(n, token, stop, counts),
                              daemon=True)
        th.start()
        fetchers.append(th)
    log(f"{FETCHERS} fetchers started (tight loop, stop on first 200)")

    first_decision_at = None
    end = t_healthy + MAX_S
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
        dec = decisions_count()
        if first_decision_at is None and isinstance(dec, int) and dec > 0:
            first_decision_at = time.monotonic()
            log(f"FIRST DECISION at +{el:.0f}s")
        log(f"sample#{sample} +{el:.0f}s planner_cpu={planner_cpu(dproc.pid)} "
            f"decisions={dec} prompt_status={ps} fetch_counts={counts} "
            f"{planner_stack(token)}")
        if (first_decision_at is not None
                and time.monotonic() - first_decision_at
                > AFTER_FIRST_DECISION_S):
            break
    stop.set()
    for th in fetchers:
        th.join(timeout=30.0)
    status, body = http_get_raw("/v1/debug/threads", token, 10.0)
    _th.write(f"\n===== FINAL status={status} =====\n".encode()
              + body + b"\n")
    _th.flush()
    log(f"FINAL decisions={decisions_count()} "
        f"planner_cpu={planner_cpu(dproc.pid)} fetch_counts={counts}")
    ps, info = http_get("/v1/decider/prompt", token, 5.0)
    log(f"FINAL prompt_status={ps} info={info}")
    log("FIXPROOF-DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
