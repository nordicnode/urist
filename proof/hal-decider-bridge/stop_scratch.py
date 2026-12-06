#!/usr/bin/env python3
"""Stop the hal-decider-bridge scratch rig: daemon (SIGTERM by
PID file), DF (kill by PID after the cwd check — never a bare
pkill), Xvfb :109 (this track's display only)."""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, "/home/mikey/urist-worktrees/hal-decider-bridge/scripts")
sys.path.insert(0, "/home/mikey/urist-worktrees/hal-decider-bridge/src")
import reload_fort as rf  # noqa: E402

SCRATCH_DF = Path("/home/mikey/urist/scratch/hal-decider-bridge")
DAEMON_PID = Path("/tmp/hal-decider-daemon.pid")


def main() -> int:
    if DAEMON_PID.exists():
        pid = int(DAEMON_PID.read_text().strip())
        try:
            os.kill(pid, signal.SIGTERM)
            print(f"daemon {pid}: SIGTERM sent", flush=True)
        except ProcessLookupError:
            print(f"daemon {pid}: already gone", flush=True)
        for _ in range(20):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.5)
        else:
            os.kill(pid, signal.SIGKILL)
            print(f"daemon {pid}: SIGKILL", flush=True)
        print(f"daemon {pid}: stopped", flush=True)
    killed = rf.kill_df(SCRATCH_DF)
    print(f"scratch DF killed: {killed}", flush=True)
    out = subprocess.run(["pgrep", "-f", "Xvfb :109"],
                         capture_output=True, text=True)
    for line in out.stdout.split():
        try:
            os.kill(int(line), signal.SIGTERM)
            print(f"Xvfb :109 pid {line}: SIGTERM", flush=True)
        except (ProcessLookupError, ValueError):
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
