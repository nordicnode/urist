#!/usr/bin/env python3
"""Start the scratch daemon for the freepi-fallback-alias track.

Starts THIS worktree's daemon on HTTP 8789, DFHack RPC 5004,
display :108, with the given --state-dir (default /tmp/ffba-state).
Own ports: 8787/5002/:102 belong to workshop-construction-labors-map,
8788/5003/:103 to freepi-model-id-flake (idle, merged). Kills any
daemon already on port 8789 first (matched on the exact port flag,
so the live 8766 daemon and other tracks' daemons are untouched),
waits for GET /v1/health, then pauses the daemon loop and verifies
loop_paused via GET /v1/control/daemon.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \
    proof/freepi-fallback-alias/start_daemon.py \
    [--state-dir /tmp/ffba-state]
"""

from __future__ import annotations

import argparse
import json
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
VENV_PY = "/home/mikey/urist/.venv/bin/python"
PORT = 8789
BASE = f"http://127.0.0.1:{PORT}"
LOG = Path("/tmp/ffba-daemon.log")


def _kill_port_8789() -> list[int]:
    out = subprocess.run(["pgrep", "-f", "dfh.py daemon --port 8789"],
                         capture_output=True, text=True)
    pids = [int(p) for p in out.stdout.split() if p.strip().isdigit()]
    for pid in pids:
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
            if b"--port" not in cmdline or b"8789" not in cmdline:
                continue
            print(f"killing stale scratch daemon pid {pid}", flush=True)
            import os
            os.kill(pid, signal.SIGTERM)
        except (FileNotFoundError, ProcessLookupError):
            pass
    if pids:
        time.sleep(3)
    return pids


def _req(method: str, path: str, token: str | None = None,
         body: dict | None = None, timeout: float = 15.0) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = urllib.request.Request(BASE + path, data=data, method=method,
                               headers=headers)
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", default="/tmp/ffba-state")
    args = ap.parse_args()
    state_dir = Path(args.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    _kill_port_8789()
    log = open(LOG, "ab")

    def _detach() -> None:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    print(f"starting scratch daemon on {PORT} "
          f"(state {state_dir}) ...", flush=True)
    subprocess.Popen(
        [VENV_PY, str(WORKTREE / "scripts" / "dfh.py"), "daemon",
         "--port", str(PORT), "--df-port", "5004",
         "--display", ":108", "--state-dir", str(state_dir)],
        cwd=WORKTREE, stdin=subprocess.DEVNULL, stdout=log,
        stderr=subprocess.STDOUT, start_new_session=True,
        preexec_fn=_detach)
    health = None
    for _ in range(60):
        try:
            health = _req("GET", "/v1/health", timeout=5.0)
            break
        except Exception:
            time.sleep(2)
    if health is None:
        print("scratch daemon never came up (no /v1/health)",
              file=sys.stderr)
        return 1
    print(f"health: {health}", flush=True)
    token_path = state_dir / "token"
    for _ in range(30):
        if token_path.exists():
            break
        time.sleep(1)
    token = token_path.read_text().strip()
    paused = _req("POST", "/v1/control/daemon/pause", token, {},
                  timeout=30.0)
    print(f"loop pause: {paused}", flush=True)
    ctrl = _req("GET", "/v1/control/daemon", token, timeout=15.0)
    print(f"control: {ctrl}", flush=True)
    ok = ctrl.get("loop_paused") is True
    print(f"LOOP {'PAUSED' if ok else 'NOT PAUSED'}", flush=True)
    return 0 if ok else 4


if __name__ == "__main__":
    raise SystemExit(main())
