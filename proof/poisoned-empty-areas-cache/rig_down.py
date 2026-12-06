"""Stop the poisoned-empty-areas-cache scratch rig (own rig only).

Usage: rig_down.py <state-dir>
Stops: our daemon (dfh.py stop), our DF (PID + cwd confirmed,
SIGKILL — DF ignores SIGTERM), our Xvfb :107 (cmdline confirmed).
Never touches :99/:98/:102/:104/:105/:106, the live daemon (8766),
or any other track's processes.
"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

STATE_DIR = Path(sys.argv[1])
DF_DIR = Path("/home/mikey/urist/scratch/poisoned-empty-areas-cache/df")
WORKTREE = Path("/home/mikey/urist-worktrees/poisoned-empty-areas-cache")


def log(msg):
    print(f"rig_down: {msg}", flush=True)


def pids_by_cwd(name_bytes):
    out = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            if Path(f"/proc/{pid}/cwd").resolve() != DF_DIR:
                continue
            if name_bytes in Path(f"/proc/{pid}/cmdline").read_bytes():
                out.append(int(pid))
        except OSError:
            continue
    return out


def main():
    # Daemon.
    r = subprocess.run(
        [str(WORKTREE / ".venv/bin/python"), "scripts/dfh.py", "stop",
         "--state-dir", str(STATE_DIR)],
        cwd=WORKTREE, capture_output=True, text=True)
    log(f"dfh stop: rc={r.returncode} {r.stdout.strip()[:200]} "
        f"{r.stderr.strip()[:200]}")
    time.sleep(2)
    # Any leftover daemon for our port.
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
            if b"dfh.py" in cmd and b"8779" in cmd:
                log(f"killing leftover daemon pid {pid}")
                os.kill(int(pid), signal.SIGTERM)
        except OSError:
            continue
    time.sleep(2)
    # DF (ours only).
    for pid in pids_by_cwd(b"Dwarf_Fortress"):
        log(f"killing our DF pid {pid}")
        os.kill(pid, signal.SIGKILL)
    time.sleep(2)
    left = pids_by_cwd(b"Dwarf_Fortress")
    log(f"DF left after kill: {left}" if left else "DF stopped")
    # Xvfb :107 (cmdline confirmed).
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
            if b"Xvfb" in cmd and b":107" in cmd:
                log(f"killing Xvfb :107 pid {pid}")
                os.kill(int(pid), signal.SIGTERM)
        except OSError:
            continue
    time.sleep(1)
    log("RIG DOWN done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
