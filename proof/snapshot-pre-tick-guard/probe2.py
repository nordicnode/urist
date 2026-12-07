#!/usr/bin/env python
"""Run B for snapshot-pre-tick-guard: re-verify the in-flight window.

Run A (probe.py) proves the pre-tick window now 503s: before the fix,
the cold-window fetch at +35 s / +50 s after daemon start landed
BEFORE the first tick's flag was set (the planner thread starts
~+21-26 s, waits one 30 s interval, then runs _pause_guard() before
setting _first_tick_in_flight) and took the free lock for its own
fresh collect (200 fresh=true, 4.5-9.0 s), delaying cache-warm by +7
to +36 s.

This run targets the window the old 97aea38 flag covered and the new
route-time gate must cover the same way: the first tick in flight,
cache still cold. Trigger: poll /v1/health every 1 s; the moment it
reports busy=true at offset >= +56 s (the tick holds rpc_lock for
its whole body) AND the prompt route still 503s, fire ONE snapshot
fetch, then a second one 8 s later. Expected: both 503
COLLECT_IN_PROGRESS with the warming detail, in well under a second,
and cache-warm at ~baseline (the 503s hold nothing). The detail
differs from the old proof: the flag is gone, so there is no
first_tick_in_flight key — warming alone names the branch.

Usage: <worktree .venv python> probe2.py
Writes results-run-b.jsonl + summary-run-b.json into the proof dir.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROOF_DIR = Path("/home/hatch/workspace/df-agent-harness-worktrees"
                 "/snapshot-pre-tick-guard/proof"
                 "/snapshot-pre-tick-guard")
sys.path.insert(0, str(PROOF_DIR))

from probe import (  # noqa: E402
    WARM_FETCHES, fetch, log, read_token, restart_daemon,
    wait_health,
)

RESULTS_B = PROOF_DIR / "results-run-b.jsonl"
BUSY_FROM_S = 56.0
SECOND_FETCH_GAP_S = 8.0


def emit_b(rec: dict) -> None:
    rec["wall"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    with open(RESULTS_B, "a") as fh:
        fh.write(json.dumps(rec) + "\n")


def run_phase_b(phase: int, token: str) -> dict:
    t_start, proc = restart_daemon(phase)
    health_off = wait_health(token, t_start)
    warm_off: float | None = None
    cold_fetches: list[dict] = []
    fired_at: list[float] = []
    busy_first_at: float | None = None
    deadline = time.monotonic() + 600.0
    while time.monotonic() < deadline:
        now = time.monotonic() - t_start
        busy = _health_busy(token)
        if busy and busy_first_at is None:
            busy_first_at = now
            log(f"phase {phase}: health busy first seen at +{now:.1f}s")
            emit_b({"event": "health_busy", "phase": phase,
                    "offset_s": round(now, 2)})
        pres = fetch("/v1/decider/prompt", token, timeout=5.0)
        if pres["status"] == 200:
            warm_off = time.monotonic() - t_start
            log(f"phase {phase}: cache warm (prompt 200) at +{warm_off:.1f}s")
            emit_b({"event": "cache_warm", "phase": phase,
                    "offset_s": round(warm_off, 2)})
            break
        # Fire fetch 1 on busy at/after +56 s; fetch 2 eight seconds
        # later, while the cache is still cold.
        if busy and now >= BUSY_FROM_S and len(fired_at) == 0:
            res = fetch("/v1/snapshot", token, timeout=10.0)
            res["offset_s"] = round(time.monotonic() - t_start, 2)
            fired_at.append(time.monotonic() - t_start)
            cold_fetches.append(res)
            emit_b({"event": "cold_fetch", "phase": phase, **res})
            log(f"phase {phase}: cold fetch 1 @{res['offset_s']}s -> "
                f"{res['status']} {res['error']} in {res['latency_s']}s")
        elif (len(fired_at) == 1
                and time.monotonic() - t_start
                >= fired_at[0] + SECOND_FETCH_GAP_S):
            res = fetch("/v1/snapshot", token, timeout=10.0)
            res["offset_s"] = round(time.monotonic() - t_start, 2)
            fired_at.append(time.monotonic() - t_start)
            cold_fetches.append(res)
            emit_b({"event": "cold_fetch", "phase": phase, **res})
            log(f"phase {phase}: cold fetch 2 @{res['offset_s']}s -> "
                f"{res['status']} {res['error']} in {res['latency_s']}s")
        time.sleep(1.0)
    if warm_off is None:
        raise SystemExit(f"phase {phase}: cache never warmed in 600 s")
    warm_lat: list[dict] = []
    for i in range(WARM_FETCHES):
        res = fetch("/v1/snapshot", token, timeout=30.0)
        res["offset_s"] = round(time.monotonic() - t_start, 2)
        res["n"] = i + 1
        warm_lat.append(res)
        emit_b({"event": "warm_fetch", "phase": phase, **res})
    lats = [r["latency_s"] for r in warm_lat if r["status"] == 200]
    summary = {
        "phase": phase, "cold_fetch": True, "run": "B",
        "daemon_pid": proc.pid, "health_at_s": round(health_off, 2),
        "busy_first_at_s": (round(busy_first_at, 2)
                            if busy_first_at is not None else None),
        "cache_warm_at_s": round(warm_off, 2),
        "cold_fetches": cold_fetches,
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
    emit_b({"event": "phase_summary", **summary})
    log(f"phase {phase}: warm={warm_off:.1f}s "
        f"lat min/med/max={summary['warm_latency_s']['min']}/"
        f"{summary['warm_latency_s']['median']}/"
        f"{summary['warm_latency_s']['max']}s "
        f"tick={summary['snapshot_tick']} loop={summary['loop_tick']}")
    return summary


def _health_busy(token: str) -> bool:
    # fetch() drops the body for 200s except the snapshot fields;
    # re-read health raw here for the busy flag.
    import urllib.request
    req = urllib.request.Request(
        "http://127.0.0.1:8802/v1/health",
        headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return bool(json.loads(resp.read().decode()).get("busy"))
    except Exception:  # noqa: BLE001 - a failed read is not busy
        return False


def main() -> int:
    PROOF_DIR.mkdir(parents=True, exist_ok=True)
    if RESULTS_B.exists():
        RESULTS_B.unlink()
    token = read_token()
    from probe import daemon_pid  # noqa: E402
    if daemon_pid() is None:
        raise SystemExit("no daemon running — run bringup.py first")
    summaries = [run_phase_b(4, token), run_phase_b(5, token)]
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
    (PROOF_DIR / "summary-run-b.json").write_text(
        json.dumps(summary, indent=2) + "\n")
    print("PROBE2-OK " + json.dumps(summary["verdict"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
