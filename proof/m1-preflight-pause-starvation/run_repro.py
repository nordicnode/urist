#!/usr/bin/env python3
"""Re-measure the M1 pre-flight pause-read starvation (brief step 1).

Runs the driver's EXACT pause read (DaemonClient.get("/v1/pause",
timeout=--pause-timeout)) and the driver's EXACT pre-flight
(M1Driver._preflight, mock model, no model calls) against a
scratch daemon on current main code, under two conditions:

  Phase A — natural: 20 pause reads, 10 s apart (~200 s), sampling
    across the poller's default 10 s paused cycle (including the
    60 s slow/stocks collect). Records latency + outcome per read,
    and the poller's last_poll_ms / poll_count before and after.
  Phase B — deterministic, 3 rounds: a full collect
    (GET /v1/snapshot?fresh=1, holds rpc_lock for the whole
    collect, ~37 s on this fort) is started in a background
    thread; once /v1/health reports busy (the lock is held), the
    driver's pause read is fired, then the real _preflight,
    while the collect is still in flight. Records latencies,
    outcomes, and the collect's own duration.

A read that times out (or returns paused=None) is the starvation
the first M1 attempt hit at 02:17:06 on 2026-12-06
("pause flag unreadable: timed out" + "game not paused
(paused=None)"). If no read starves in either phase, the
starvation is gone on current code and this track stops here
(no fix to build).

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \
    proof/m1-preflight-pause-starvation/run_repro.py \
    --daemon-url http://127.0.0.1:8787 \
    --state-dir /tmp/m1-preflight-state \
    --out proof/m1-preflight-pause-starvation/results.json

Scratch only: never pointed at the live daemon (8766) or the
live fort. The --daemon-url default is the scratch port; the
script refuses 8766 outright.

--pause-timeout must match the driver's pre-flight pause-read
timeout (scripts/m1_driver.py _preflight): 15 s reproduced the
starvation (5/20 natural reads + 3/3 in-collect pre-flight
refusals, 2026-12-06); 120 s is the fixed value. The direct
reads in phases A/B use it, and the _preflight calls use the
driver's own value — the two must agree, or the direct reads
stop measuring the driver.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "scripts"))
sys.path.insert(0, str(WORKTREE / "src"))

from m1_driver import DaemonClient, M1Driver  # noqa: E402

LIVE_HTTP_PORT = 8766
# The driver's pre-flight pause-read timeout, set from
# --pause-timeout in main() — it must match _preflight's value.
PAUSE_TIMEOUT_S = 120


def http_get_json(url: str, timeout: float = 10.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def pause_read(client: DaemonClient) -> dict:
    """One driver-exact pause read: latency, outcome, value."""
    t0 = time.monotonic()
    try:
        res = client.get("/v1/pause", timeout=PAUSE_TIMEOUT_S)
        return {"ok": True, "paused": res.get("paused"),
                "latency_s": round(time.monotonic() - t0, 3),
                "error": None}
    except Exception as exc:  # noqa: BLE001 - the outcome IS the error
        return {"ok": False, "paused": None,
                "latency_s": round(time.monotonic() - t0, 3),
                "error": f"{type(exc).__name__}: {exc}"[:300]}


def daemon_control(client: DaemonClient) -> dict:
    try:
        return client.daemon_control()
    except Exception as exc:  # noqa: BLE001 - advisory
        return {"error": str(exc)[:200]}


def health_busy(base: str) -> bool | None:
    """/v1/health's busy flag: True while rpc_lock is held by a
    collect, False when free, None when unreadable."""
    try:
        return bool(http_get_json(base + "/v1/health",
                                  timeout=5).get("busy"))
    except Exception:  # noqa: BLE001 - advisory
        return None


def make_mock_driver(client: DaemonClient, args) -> M1Driver:
    ns = SimpleNamespace(
        mock=True, provider="freepi", model="mock",
        out=str(Path(args.out).parent / "m1-preflight-driver.jsonl"),
        daemon_url=args.daemon_url, state_dir=args.state_dir,
        token_path=None, scripted=False)
    drv = M1Driver(ns)
    # M1Driver.__init__ builds its own DaemonClient from the same
    # target; swap in the caller's client so there is exactly one
    # client (and one token read) in play.
    drv.daemon = client
    return drv


def phase_a(client: DaemonClient, base: str, n: int = 20,
            gap_s: float = 10.0) -> dict:
    reads = []
    ctrl_before = daemon_control(client)
    for i in range(n):
        r = pause_read(client)
        r["i"] = i
        reads.append(r)
        print(f"A[{i:02d}] ok={r['ok']} paused={r['paused']} "
              f"latency={r['latency_s']}s "
              f"{r['error'] or ''}", flush=True)
        if i < n - 1:
            time.sleep(gap_s)
    ctrl_after = daemon_control(client)
    starved = [r for r in reads if not r["ok"]
               or r["paused"] is not True]
    return {"reads": reads, "starved": len(starved),
            "control_before": ctrl_before,
            "control_after": ctrl_after}


def phase_b_round(client: DaemonClient, base: str, args,
                  round_no: int) -> dict:
    result: dict = {"round": round_no}
    snap_result: dict = {}

    def _snap() -> None:
        t0 = time.monotonic()
        try:
            client.snapshot(fresh=True)
            snap_result["ok"] = True
            snap_result["error"] = None
        except Exception as exc:  # noqa: BLE001
            snap_result["ok"] = False
            snap_result["error"] = str(exc)[:300]
        snap_result["duration_s"] = round(time.monotonic() - t0, 3)

    thread = threading.Thread(target=_snap, daemon=True,
                              name=f"snap-round-{round_no}")
    thread.start()
    # Wait until the collect holds rpc_lock (/v1/health busy),
    # so the pause read below is guaranteed to land inside it.
    busy_at = None
    for _ in range(40):
        if health_busy(base) is True:
            busy_at = round(time.monotonic(), 3)
            break
        if not thread.is_alive():
            break
        time.sleep(0.5)
    result["collect_busy_seen"] = busy_at is not None
    if not thread.is_alive():
        result["note"] = ("snapshot thread finished before the "
                          "pause read could land inside it")
        thread.join(timeout=200)
        result["snapshot"] = snap_result
        return result
    # The driver's exact pause read, inside the collect.
    pr = pause_read(client)
    result["pause_read_in_collect"] = pr
    print(f"B[{round_no}] pause-in-collect ok={pr['ok']} "
          f"paused={pr['paused']} latency={pr['latency_s']}s "
          f"{pr['error'] or ''}", flush=True)
    # The driver's exact pre-flight, still inside the collect
    # when the pause read timed out (collect ~37 s, pause read
    # 15 s) — the full refusal shape, not just the one read.
    drv = make_mock_driver(client, args)
    t0 = time.monotonic()
    failures = drv._preflight({})
    result["preflight_in_collect"] = {
        "failures": failures,
        "duration_s": round(time.monotonic() - t0, 3)}
    print(f"B[{round_no}] preflight-in-collect failures={failures} "
          f"({result['preflight_in_collect']['duration_s']}s)",
          flush=True)
    thread.join(timeout=200)
    result["snapshot"] = snap_result
    result["snapshot_thread_alive_after"] = thread.is_alive()
    print(f"B[{round_no}] snapshot ok={snap_result.get('ok')} "
          f"duration={snap_result.get('duration_s')}s", flush=True)
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--daemon-url",
                    default="http://127.0.0.1:8787")
    ap.add_argument("--state-dir", default="/tmp/m1-preflight-state")
    ap.add_argument("--out", default=None)
    ap.add_argument("--phase-a-reads", type=int, default=20)
    ap.add_argument("--phase-b-rounds", type=int, default=3)
    ap.add_argument("--pause-timeout", type=int, default=120,
                    help="pause-read timeout in seconds — must "
                    "match the driver's _preflight value")
    ap.add_argument("--skip-phase-a", action="store_true")
    args = ap.parse_args()
    global PAUSE_TIMEOUT_S
    PAUSE_TIMEOUT_S = args.pause_timeout
    if ":8766" in args.daemon_url:
        print("refusing: 8766 is the LIVE daemon", file=sys.stderr)
        return 2
    out_path = Path(args.out) if args.out else \
        HERE / "results.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    base = args.daemon_url.rstrip("/")
    client = DaemonClient(base=base,
                          token_path=Path(args.state_dir) / "token")
    results: dict = {
        "daemon_url": base, "state_dir": args.state_dir,
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                     time.gmtime()),
        "pause_timeout_s": PAUSE_TIMEOUT_S,
    }
    try:
        results["health"] = http_get_json(base + "/v1/health")
        results["status"] = client.status()
        results["control"] = daemon_control(client)
    except Exception as exc:  # noqa: BLE001
        print(f"sanity check failed: {exc}", file=sys.stderr)
        return 1
    print(f"sanity: paused={results['status'].get('paused')} "
          f"drink={results['status'].get('drink')} "
          f"pop={results['status'].get('population')} "
          f"loop={results['control'].get('loop_paused')} "
          f"poll_count={results['control'].get('poll_count')} "
          f"last_poll_ms={results['control'].get('last_poll_ms')}",
          flush=True)
    if results["status"].get("paused") is not True:
        print("refusing: game is not paused", file=sys.stderr)
        return 2
    if args.skip_phase_a:
        results["phase_a"] = {"skipped": True}
    else:
        print("phase A: natural pause reads across poller cycles",
              flush=True)
        results["phase_a"] = phase_a(client, base,
                                     n=args.phase_a_reads)
    print("phase B: pause read + pre-flight inside a full collect",
          flush=True)
    rounds = [phase_b_round(client, base, args, i)
              for i in range(args.phase_b_rounds)]
    results["phase_b"] = {"rounds": rounds}
    starved_b = sum(
        1 for r in rounds
        if not (r.get("pause_read_in_collect") or {}).get("ok")
        or (r.get("pause_read_in_collect") or {}).get("paused")
        is not True)
    preflight_refused_b = sum(
        1 for r in rounds
        if (r.get("preflight_in_collect") or {}).get("failures"))
    results["verdict"] = {
        "phase_a_starved":
            results.get("phase_a", {}).get("starved"),
        "phase_b_starved_rounds": starved_b,
        "phase_b_preflight_refused_rounds": preflight_refused_b,
        "starvation_reproduced":
            (results.get("phase_a", {}).get("starved") or 0) > 0
            or starved_b > 0 or preflight_refused_b > 0,
    }
    out_path.write_text(json.dumps(results, indent=2) + "\n")
    print(f"verdict: starvation_reproduced="
          f"{results['verdict']['starvation_reproduced']} "
          f"(A: {results['verdict']['phase_a_starved']} starved, "
          f"B: {starved_b}/{len(rounds)} reads starved, "
          f"{preflight_refused_b}/{len(rounds)} pre-flights "
          f"refused) — results in {out_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
