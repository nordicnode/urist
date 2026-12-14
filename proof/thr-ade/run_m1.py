#!/usr/bin/env python3
"""THR-D live scratch M1 run at driver cap 6 (2026-12-14).

Reloads the pristine brew-warn-base save on the thr-ade scratch
DF (:176/RPC 5076), starts a scratch daemon (HTTP 8876, loop
paused, diary OFF, decider rule, poller parked), re-records the
stack with the daemon pid, then runs the real M1 driver for one
game day against qwen4-35b-a3b via FreeInference (the live
primary decider model). Diary stays off: the RR3-8 gate is
about the live fort's diary; this scratch run writes no diary.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/thr-ade")
SCRATCH = REPO / "scratch" / "thr-ade"
VENV = REPO / ".venv" / "bin" / "python"
sys.path.insert(0, str(WT / "src"))


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main() -> int:
    from dfhack_rpc import DFHackClient
    from dfagent_harness import actions
    from dfagent_harness.observe import collect

    # Fort is the pristine brew-warn-base loaded by bringup.py
    # (load-save only works from the title screen, so a fresh
    # bringup is the reload).
    c = DFHackClient("127.0.0.1", 5076, timeout=60)
    st = (collect(c, sections=("status",)) or {}).get(
        "status") or {}
    log(f"fort date={st.get('date')} paused="
        f"{actions.get_paused(c)}")
    c.close()

    state_dir = SCRATCH / "state-daemon"
    if state_dir.exists():
        shutil.rmtree(state_dir)
    state_dir.mkdir(parents=True)
    (state_dir / "config.json").write_text(json.dumps({
        "loop_paused": True,
        "diary_enabled": False,
        "decider": "rule",
        "fast_interval": 86400,
        "paused_interval": 86400,
        "slow_interval": 86400,
        "planner_interval": 86400,
    }))
    env = dict(os.environ)
    env["PYTHONPATH"] = str(WT / "src")
    daemon_log = open(SCRATCH / "daemon.log", "ab")
    daemon = subprocess.Popen(
        [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
         "--port", "8876", "--df-port", "5076",
         "--display", ":176", "--state-dir", str(state_dir)],
        cwd=str(WT), env=env, stdout=daemon_log,
        stderr=subprocess.STDOUT, start_new_session=True)
    log(f"daemon pid {daemon.pid}")
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(
                    "http://127.0.0.1:8876/v1/health",
                    timeout=5) as r:
                body = json.loads(r.read() or b"{}")
                # health 200 precedes readiness (starting_planner
                # 503s routes): wait for ready, not just 200.
                if r.status == 200 and (
                        body.get("ready") is True
                        or (body.get("startup") or {}).get(
                            "ready") is True):
                    break
        except Exception:
            time.sleep(2)
    else:
        raise SystemExit("daemon never healthy")
    log("daemon healthy")

    # Re-record stack including the daemon pid.
    stack = json.loads((SCRATCH / "stack.json").read_text())
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "thr-ade",
         "--df-dir", str(SCRATCH / "df"),
         "--state-dir", str(state_dir),
         "--display", ":176", "--http-port", "8876",
         "--df-port", "5076",
         "--daemon-pid", str(daemon.pid),
         "--df-pid", str(stack["pids"]["df"]),
         "--xvfb-pid", str(stack["pids"]["xvfb"]),
         "--out", str(SCRATCH / "stack.json")],
        cwd=str(WT), capture_output=True, text=True, timeout=60)
    log(f"record rc={proc.returncode}: "
        f"{(proc.stdout + proc.stderr).strip()}")
    if proc.returncode != 0:
        raise SystemExit("record failed")

    out = SCRATCH / "m1-run.jsonl"
    started = time.time()
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "m1_driver.py"),
         "--days", "1", "--provider", "freeinference",
         "--model", "qwen4-35b-a3b",
         "--daemon-url", "http://127.0.0.1:8876",
         "--state-dir", str(state_dir),
         "--out", str(out)],
        cwd=str(WT), env=env, timeout=3600)
    log(f"m1 driver rc={proc.returncode} wall="
        f"{time.time() - started:.0f}s log={out}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
