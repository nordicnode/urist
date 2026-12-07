#!/usr/bin/env python
"""Live proof for hal-decider-worker-timeout on the scratch stack.

Restarts the scratch daemon (cold snapshot cache), then runs a
worker fetch through the cold window while a prober samples
GET /v1/decider/prompt (cache warmth) and GET /v1/journal
(first decision) every 5 s. Two modes:

  --old   the origin/main worker (30 s snapshot timeout, no
          retry) — the control: it must fail in the cold window.
  --new   this worktree's worker — it must poll through the
          NO_SNAPSHOT 503s and succeed once the first tick
          warms the cache, without delaying that tick.

The fetch starts at +5 s after the daemon restart (inside the
cold window: the first tick fires one planner interval, 30 s,
after start and warms the cache at ~+45-50 s on this scratch
fort). The prober's prompt samples are the cache-warm clock;
the journal samples are the first-decision clock. Nothing here
touches the live daemon/fort (scratch only: :112 / 5012 / 8798).

Usage: <main venv python> live_proof.py --old|--new
Writes live-proof-<mode>.jsonl + live-proof-<mode>.summary.json
into proof/hal-decider-worker-timeout/.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/hal-decider-worker-timeout")
VENV = Path("/home/hatch/workspace/df-agent-harness/.venv/bin/python")
SCRATCH = Path("/home/hatch/workspace/df-agent-harness/scratch"
               "/hal-decider-worker-timeout")
STATE_DIR = SCRATCH / "state"
PROOF_DIR = WT / "proof" / "hal-decider-worker-timeout"
PORT = 8798
DF_PORT = 5012
DISPLAY = ":112"
DAEMON_URL = f"http://127.0.0.1:{PORT}"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _token() -> str:
    return (STATE_DIR / "token").read_text().strip()


def _get(path: str, timeout: float = 5.0):
    req = urllib.request.Request(
        f"{DAEMON_URL}{path}",
        headers={"Authorization": f"Bearer {_token()}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode())
        except Exception:  # noqa: BLE001 - raw status is the report
            body = {"error": {"code": "UNPARSEABLE"}}
        return exc.code, body
    except Exception as exc:  # noqa: BLE001 - probe is best-effort
        return None, {"error": {"code": "PROBE_FAILED",
                                "message": str(exc)}}


def _daemon_pid() -> int | None:
    # The daemon runs as `dfh.py daemon` (foreground, via
    # Popen), so dfh writes no pid file — the recorded stack
    # is the pid source. Read it fresh every time: the pid
    # changes across restarts.
    stack_path = SCRATCH / "stack.json"
    try:
        stack = json.loads(stack_path.read_text())
        return int(stack["pids"]["daemon"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _record_daemon_pid(pid: int) -> None:
    stack_path = SCRATCH / "stack.json"
    stack = json.loads(stack_path.read_text())
    stack["pids"]["daemon"] = pid
    stack_path.write_text(json.dumps(stack, indent=2) + "\n")


def _start_daemon() -> tuple[subprocess.Popen, float]:
    env = dict(os.environ)
    env.pop("DFH_AGENT_TOKEN", None)
    env["PYTHONPATH"] = str(WT / "src")
    env["PYTHONUNBUFFERED"] = "1"
    fh = open(PROOF_DIR / "daemon-restart.log", "ab")
    proc = subprocess.Popen(
        [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
         "--port", str(PORT), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
        cwd=str(WT), env=env,
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    log(f"daemon restarted, pid {proc.pid}")
    return proc, time.monotonic()


def _wait_listen(t0: float, timeout_s: float = 120.0) -> float:
    """Seconds from t0 until the daemon's HTTP port first
    accepts a TCP connect (the server binds long before the
    first tick warms the cache — the listen moment, not the
    healthy moment, is when a worker visit can start
    polling)."""
    import socket  # noqa: E402
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(
                    ("127.0.0.1", PORT), timeout=1.0):
                return time.monotonic() - t0
        except OSError:
            time.sleep(0.5)
    raise SystemExit(f"daemon HTTP :{PORT} never listened")


def _restart_daemon() -> tuple[subprocess.Popen, float]:
    pid = _daemon_pid()
    if pid is None:
        raise SystemExit("no daemon pid file — is the stack up?")
    log(f"stopping daemon pid {pid} (SIGTERM)")
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        log(f"recorded daemon pid {pid} already gone")
        proc, t0 = _start_daemon()
        _record_daemon_pid(proc.pid)
        return proc, t0
    # SIGTERM is graceful: the handler runs only once the
    # current planner tick finishes, and a cold first tick
    # took 97 s on this scratch fort (07:33:44, 97407 ms) —
    # the 60 s wait below timed out on a live tick, not a
    # stuck daemon. 180 s covers a slow tick.
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.5)
    else:
        raise SystemExit(f"daemon pid {pid} did not exit on SIGTERM")
    proc, t0 = _start_daemon()
    _record_daemon_pid(proc.pid)
    return proc, t0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", action="store_true",
                    help="origin/main worker (control)")
    ap.add_argument("--new", action="store_true",
                    help="worktree worker (fix)")
    ap.add_argument("--probe-only", action="store_true",
                    help="no worker fetch: restart + prober only, "
                         "the no-fetch baseline for the cache-warm "
                         "clock (proves the worker's polling adds "
                         "no delay)")
    ap.add_argument("--fetch-at", type=float, default=5.0,
                    help="seconds after the restart to start the "
                         "fetch (default 5: inside the cold "
                         "window; the old control uses 35: the "
                         "first-tick flag window)")
    args = ap.parse_args()
    if sum((args.old, args.new, args.probe_only)) != 1:
        ap.error("exactly one of --old / --new / --probe-only")
    mode = ("old" if args.old else
            "new" if args.new else "probe-only")
    script = ("/tmp/hal_decider_old.py" if args.old
              else str(WT / "scripts" / "hal_decider.py"))
    timeline_path = PROOF_DIR / f"live-proof-{mode}.jsonl"
    summary_path = PROOF_DIR / f"live-proof-{mode}.summary.json"

    wall0 = time.time()
    proc, t0 = _restart_daemon()
    timeline: list[dict] = []
    stop_probe = threading.Event()

    def probe() -> None:
        while not stop_probe.is_set():
            t = time.monotonic() - t0
            p_status, p_body = _get("/v1/decider/prompt")
            j_status, j_body = _get("/v1/journal?limit=1")
            decisions = (j_body.get("decisions")
                         if isinstance(j_body, dict) else None)
            timeline.append({
                "t": round(t, 1),
                "prompt_status": p_status,
                "prompt_code": (p_body.get("error") or {}).get("code")
                if isinstance(p_body, dict) else None,
                "journal_status": j_status,
                "journal_first_id": (
                    decisions[0].get("id") if decisions else None),
            })
            stop_probe.wait(5.0)

    prober = threading.Thread(target=probe, daemon=True)
    prober.start()
    # The fetch starts at +fetch_at seconds after the daemon
    # process started — inside the cold window (the first tick
    # fires at +30 s, the cache warms ~+45-50 s on this scratch
    # fort) — but never before the HTTP port first listens: a
    # fetch before listen would fail fast on connection
    # refused, which is the correct daemon-down behaviour, not
    # the cold-cache behaviour this proof measures. The new
    # worker starts at +5 s, the old control at +35 s (the
    # first-tick flag window — the brief's exact failure shape).
    # Probe-only skips the fetch entirely: the prober runs
    # until the cache warms (or 180 s), giving the no-fetch
    # baseline for the cache-warm clock.
    t_listen = _wait_listen(t0)
    log(f"daemon HTTP listening at +{t_listen:.1f}s")
    if args.probe_only:
        deadline = t0 + 180.0
        while time.monotonic() < deadline:
            last = timeline[-1] if timeline else {}
            if last.get("prompt_status") == 200:
                break
            time.sleep(1.0)
        fetch_start = None
        fetch_elapsed = None
        fetch = None
        stop_probe.set()
        prober.join(timeout=10.0)
        p_status, p_body = _get("/v1/decider/prompt")
        timeline.append({
            "t": round(time.monotonic() - t0, 1),
            "prompt_status": p_status,
            "prompt_code": (p_body.get("error") or {}).get("code")
            if isinstance(p_body, dict) else None,
            "journal_status": None, "journal_first_id": None,
        })
        with timeline_path.open("w") as fh:
            for row in timeline:
                fh.write(json.dumps(row) + "\n")
        warm = next((r["t"] for r in timeline
                     if r["prompt_status"] == 200), None)
        baseline = next(
            (r["journal_first_id"] for r in timeline
             if r["journal_first_id"] is not None), None)
        first_decision = next(
            (r["t"] for r in timeline
             if r["journal_first_id"] is not None
             and (baseline is None
                  or r["journal_first_id"] > baseline)), None)
        summary = {
            "mode": mode,
            "daemon_pid": proc.pid,
            "http_listen_s": round(t_listen, 1),
            "cache_warm_prompt_200_s": warm,
            "journal_baseline_id": baseline,
            "first_journal_decision_s": first_decision,
            "timeline": str(timeline_path),
            "wall_start": time.strftime(
                "%Y-%m-%d %H:%M:%S", time.localtime(wall0)),
        }
        summary_path.write_text(json.dumps(summary, indent=2) + "\n")
        log(f"probe-only: cache_warm={warm}s "
            f"first_decision={first_decision}s")
        print(json.dumps(summary, indent=2))
        return 0
    wait_until_fetch = args.fetch_at - (time.monotonic() - t0)
    if wait_until_fetch > 0:
        time.sleep(wait_until_fetch)
    fetch_start = time.monotonic() - t0
    env = dict(os.environ)
    env.pop("DFH_AGENT_TOKEN", None)
    env["PYTHONPATH"] = str(WT / "src")
    log(f"starting {mode} worker fetch at +{fetch_start:.1f}s")
    fetch = subprocess.run(
        [str(VENV), script, "fetch",
         "--daemon-url", DAEMON_URL,
         "--state-dir", str(STATE_DIR)],
        cwd=str(WT), env=env, capture_output=True, text=True,
        timeout=600)
    fetch_elapsed = time.monotonic() - t0 - fetch_start
    stop_probe.set()
    prober.join(timeout=10.0)
    # One last probe so the timeline covers the fetch's end.
    p_status, p_body = _get("/v1/decider/prompt")
    timeline.append({
        "t": round(time.monotonic() - t0, 1),
        "prompt_status": p_status,
        "prompt_code": (p_body.get("error") or {}).get("code")
        if isinstance(p_body, dict) else None,
        "journal_status": None, "journal_first_id": None,
    })
    with timeline_path.open("w") as fh:
        for row in timeline:
            fh.write(json.dumps(row) + "\n")
    warm = next((r["t"] for r in timeline
                 if r["prompt_status"] == 200), None)
    # The journal survives a daemon restart (same state dir),
    # so the first-decision clock is the first row whose id
    # exceeds the baseline — the first non-None id the prober
    # saw, which is the newest pre-restart row (no new decision
    # can land before the first tick completes, and the early
    # probes fail while the server is still starting).
    baseline = next(
        (r["journal_first_id"] for r in timeline
         if r["journal_first_id"] is not None), None)
    first_decision = next(
        (r["t"] for r in timeline
         if r["journal_first_id"] is not None
         and (baseline is None
              or r["journal_first_id"] > baseline)), None)
    out = {}
    try:
        out = json.loads(fetch.stdout) if fetch.stdout else {}
    except ValueError:
        out = {"_unparsed_stdout": fetch.stdout[:500]}
    summary = {
        "mode": mode,
        "script": script,
        "daemon_pid": proc.pid,
        "http_listen_s": round(t_listen, 1),
        "fetch_start_s": round(fetch_start, 1),
        "fetch_elapsed_s": round(fetch_elapsed, 1),
        "fetch_returncode": fetch.returncode,
        "fetch_stderr": fetch.stderr.strip()[:500],
        "fetch_snapshot_tick": out.get("snapshot_tick"),
        "fetch_loop_tick": out.get("loop_tick"),
        "cache_warm_prompt_200_s": warm,
        "journal_baseline_id": baseline,
        "first_journal_decision_s": first_decision,
        "timeline": str(timeline_path),
        "wall_start": time.strftime(
            "%Y-%m-%d %H:%M:%S", time.localtime(wall0)),
    }
    summary_path.write_text(json.dumps(summary, indent=2) + "\n")
    log(f"{mode}: rc={fetch.returncode} "
        f"fetch_elapsed={fetch_elapsed:.1f}s "
        f"cache_warm={warm}s first_decision={first_decision}s")
    log(f"stderr: {fetch.stderr.strip()[:300]}")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
