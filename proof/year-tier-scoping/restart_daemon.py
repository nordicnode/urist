#!/usr/bin/env python
"""Restart ONLY the pilot scratch daemon (8790) with df_dir fixed to
the scratch DF copy. DF stays loaded and paused; the fort is untouched.
Then the caller re-probes quicksave."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import time
import urllib.request
from pathlib import Path

WT = Path("/home/mikey/urist-worktrees/year-tier-scoping")
REPO = Path("/home/mikey/urist")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH_DF = REPO / "scratch" / "year-tier-scoping" / "df"
PORT = 8790
DF_PORT = 5005
DISPLAY = ":105"
STATE_DIR = Path("/tmp/year-tier-state")


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def daemon_pids() -> list[int]:
    out = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().decode(errors="replace")
        except OSError:
            continue
        if "dfh.py" in cmd and "daemon" in cmd and f"--port\x00{PORT}\x00" in cmd:
            out.append(int(entry.name))
    return out


for pid in daemon_pids():
    log(f"stopping daemon pid {pid}")
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
for _ in range(40):
    if not daemon_pids():
        break
    time.sleep(0.25)

cfg_path = STATE_DIR / "config.json"
cfg = json.loads(cfg_path.read_text())
cfg["df_dir"] = str(SCRATCH_DF)
cfg_path.write_text(json.dumps(cfg, indent=2))
log(f"config.json df_dir -> {SCRATCH_DF}")

env = dict(os.environ)
env["PYTHONPATH"] = str(WT / "src")
env["PYTHONUNBUFFERED"] = "1"
fh = open(WT / "proof" / "year-tier-scoping" / "daemon.log", "ab")
dproc = subprocess.Popen(
    [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
     "--port", str(PORT), "--df-port", str(DF_PORT),
     "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
    cwd=str(WT), env=env,
    stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
log(f"daemon pid {dproc.pid} restarted")
deadline = time.monotonic() + 120
while time.monotonic() < deadline:
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{PORT}/v1/health", timeout=5) as resp:
            body = json.loads(resp.read().decode())
        if resp.status == 200 and body.get("ok"):
            print("DAEMON-RESTART-OK", body.get("df_reachable"))
            raise SystemExit(0)
    except SystemExit:
        raise
    except Exception:
        time.sleep(1.0)
raise SystemExit("daemon never became healthy")
