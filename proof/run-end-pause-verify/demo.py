#!/usr/bin/env python3
"""Live legs for run-end-pause-verify, against the scratch stack
(:126 / RPC 5025 / HTTP 8801, started by start_scratch.py).

Legs:
 0. health + pause state + one timed fresh snapshot collect
    (the lock-hold the pause read must survive).
 1. BEFORE: the old run-end read (GET /v1/pause, timeout=15)
    fired inside a fresh collect — starved or not, recorded.
 2. AFTER: game unpaused, fresh collect in flight, the new
    verify_exit_pause — must end verified_paused, and an
    independent fresh read must agree.
 3. UNVERIFIABLE is distinct: verify_exit_pause against a dead
    port returns unverifiable (not verified_unpaused).
Prints one JSON object per leg.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
import time
import urllib.request
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent.parent
SCRATCH = WORKTREE / "scratch" / "run-end-pause-verify"
STATE = SCRATCH / os.environ.get("SCRATCH_STATE", "state")
BASE = "http://127.0.0.1:8801"

_spec = importlib.util.spec_from_file_location(
    "m1_driver", WORKTREE / "scripts" / "m1_driver.py")
m1_driver = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m1_driver)


def health() -> dict:
    with urllib.request.urlopen(BASE + "/v1/health",
                                timeout=10) as resp:
        return json.loads(resp.read().decode())


def wait_busy(timeout_s: float = 120.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if health().get("busy"):
                return True
        except Exception:
            pass
        time.sleep(0.25)
    return False


def start_collect(client) -> tuple[threading.Thread, dict]:
    box: dict = {}

    def run() -> None:
        t0 = time.monotonic()
        try:
            snap = client.snapshot(fresh=True)
            box["tick"] = snap.get("tick")
            box["date"] = snap.get("date")
        except Exception as exc:  # noqa: BLE001 - recorded
            box["error"] = str(exc)[:300]
        box["took_s"] = round(time.monotonic() - t0, 2)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, box


def start_collect_confirmed(client):
    """Start a fresh snapshot collect and confirm it is really
    in flight (not a 503 COLLECT_IN_PROGRESS behind the poller):
    retry until the collect thread is still running after 2 s
    with the daemon reporting busy."""
    for _ in range(20):
        thread, box = start_collect(client)
        time.sleep(2)
        if thread.is_alive() and "error" not in box:
            if wait_busy(timeout_s=10):
                return thread, box
        thread.join(timeout=300)
        # Wait for the poller collect to drain, then retry.
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            try:
                if not health().get("busy"):
                    break
            except Exception:
                pass
            time.sleep(1)
    raise RuntimeError("could not start a confirmed collect")


def main() -> int:
    client = m1_driver.DaemonClient(BASE, STATE / "token")
    print(json.dumps({"leg": "health", **{
        k: health().get(k) for k in
        ("ok", "daemon", "df_reachable", "version", "busy")}}),
        flush=True)
    client.pause_daemon_loop()
    verdict = m1_driver.verify_exit_pause(client)
    print(json.dumps({"leg": "ensure_paused", **verdict}),
          flush=True)

    # Leg 0: timed fresh collect.
    thread, box = start_collect(client)
    busy = wait_busy()
    thread.join(timeout=300)
    print(json.dumps({"leg": "collect_timing", "busy_seen": busy,
                      **box}), flush=True)

    # Leg 1 BEFORE: old 15 s pause read inside a fresh collect.
    thread, box = start_collect_confirmed(client)
    busy = True
    t0 = time.monotonic()
    try:
        paused = client.get("/v1/pause", timeout=15).get("paused")
        result = {"paused": paused}
    except Exception as exc:  # noqa: BLE001 - recorded
        result = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    result["took_s"] = round(time.monotonic() - t0, 2)
    thread.join(timeout=300)
    print(json.dumps({"leg": "before_old_15s_read_in_collect",
                      "busy_seen": busy, **result,
                      "collect": box}), flush=True)

    # Leg 2 AFTER: unpause, collect in flight, verify_exit_pause.
    client.set_paused(False)
    paused = client.get(
        "/v1/pause", timeout=m1_driver.PAUSE_TIMEOUT_S
    ).get("paused")
    print(json.dumps({"leg": "after_unpaused", "paused": paused}),
          flush=True)
    thread, box = start_collect_confirmed(client)
    busy = True
    t0 = time.monotonic()
    verdict = m1_driver.verify_exit_pause(client)
    took = round(time.monotonic() - t0, 2)
    thread.join(timeout=300)
    independent = client.get(
        "/v1/pause", timeout=m1_driver.PAUSE_TIMEOUT_S
    ).get("paused")
    print(json.dumps({"leg": "after_verify_in_collect",
                      "busy_seen": busy, "took_s": took,
                      **verdict,
                      "independent_paused": independent,
                      "collect": box}), flush=True)

    # Leg 3: unverifiable is its own verdict (dead port).
    dead = m1_driver.DaemonClient("http://127.0.0.1:8802",
                                  STATE / "token")
    t0 = time.monotonic()
    verdict = m1_driver.verify_exit_pause(dead, budget_s=20)
    print(json.dumps({"leg": "unverifiable_dead_port",
                      "took_s": round(time.monotonic() - t0, 2),
                      **verdict}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
