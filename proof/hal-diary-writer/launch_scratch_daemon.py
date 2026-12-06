#!/usr/bin/env python3
"""Launch the hal-diary-writer SCRATCH daemon.

Writes a fresh state dir (decider "external", diary_writer
"external", diary_enabled TRUE, loop paused at start) and
starts the worktree's daemon on HTTP 8796 / DFHack 5010 /
display :110 against this track's own scratch DF tree — never
the live daemon (8766) or live fort S2.

diary_enabled TRUE is deliberate: it proves the diary_writer
gate alone stops the daemon's own diary writes — in external
mode the daemon must never auto-write (and never auto-GAP) a
day, even with the kill-switch on. The HAL worker owns diary
writes and GAPs through the /v1/diary/* routes.

Zero-provider-traffic proof: the daemon runs with HOME pointed
at an empty dir (/tmp/hal-diary-nohome), so the FreeInference
key (~/.freeinference/api_key.txt) and the Free Pi JWT
(~/.free-pi/agent/jwt.txt) are unreachable even if any code
path ever looked for them. In external mode no transport is
ever constructed, so nothing looks.

Usage: /home/mikey/urist/.venv/bin/python \
    proof/hal-diary-writer/launch_scratch_daemon.py
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/hal-diary-writer")
SCRATCH_DF = Path("/home/mikey/urist/scratch/hal-diary-writer")
STATE_DIR = SCRATCH_DF / "state"
DAEMON_LOG = Path("/tmp/hal-diary-daemon.log")
DAEMON_PID = Path("/tmp/hal-diary-daemon.pid")
EMPTY_HOME = Path("/tmp/hal-diary-nohome")

CONFIG = {
    "http_host": "127.0.0.1",
    "http_port": 8796,
    "df_host": "127.0.0.1",
    "df_port": 5010,
    "display": ":110",
    "df_dir": str(SCRATCH_DF),
    "allow_raw_actions": False,
    "no_auth": False,
    "loop_paused": True,
    "fast_interval": 6.0,
    "paused_interval": 10.0,
    "slow_interval": 60.0,
    "planner_interval": 15.0,
    "planner_max_actions": 2,
    "planner_other_actions": 1,
    "dialog_advance": True,
    "diary_enabled": True,
    "diary_writer": "external",
    "decider": "external",
    "backoff_s": 180.0,
    "quicksave_interval": 1800.0,
    "quicksave_poll_seconds": 150.0,
    "quicksave_progress_extension_seconds": 30.0,
    "quicksave_grace_seconds": 2.0,
    "min_free_disk_bytes": 10737418240,
    "drink_warn": 20,
    "drink_critical": 5,
    "food_warn": 15,
    "food_critical": 5,
}


def main() -> int:
    if STATE_DIR.exists():
        # Fresh state: never reuse another run's token/journal.
        shutil.rmtree(STATE_DIR)
    STATE_DIR.mkdir(parents=True)
    (STATE_DIR / "config.json").write_text(
        json.dumps(CONFIG, indent=2) + "\n")
    EMPTY_HOME.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["HOME"] = str(EMPTY_HOME)
    env.pop("DFH_AGENT_TOKEN", None)
    env.pop("FREEINFERENCE_API_KEY", None)
    env.pop("FREEPI_JWT", None)
    log = open(DAEMON_LOG, "ab")

    def _detach() -> None:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    proc = subprocess.Popen(
        ["/home/mikey/urist/.venv/bin/python",
         str(WORKTREE / "scripts" / "dfh.py"), "daemon",
         "--port", "8796", "--df-port", "5010",
         "--state-dir", str(STATE_DIR), "--display", ":110"],
        cwd=str(WORKTREE), env=env, stdin=subprocess.DEVNULL,
        stdout=log, stderr=subprocess.STDOUT,
        start_new_session=True, preexec_fn=_detach)
    DAEMON_PID.write_text(str(proc.pid))
    print(f"daemon pid {proc.pid}, log {DAEMON_LOG}", flush=True)
    for _ in range(30):
        try:
            with urllib.request.urlopen(
                    "http://127.0.0.1:8796/v1/health",
                    timeout=15) as resp:
                health = json.loads(resp.read())
            if health.get("df_reachable"):
                print(f"healthy: {health}", flush=True)
                return 0
        except Exception as exc:  # noqa: BLE001 - retry
            print(f"health retry: {exc}"[:150], flush=True)
        time.sleep(5)
    print("scratch daemon never healthy", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
