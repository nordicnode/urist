"""Record the frozen-tick-guard scratch stack (AGENTS.md rule) by
resolving the scratch DF pid via its cwd, then calling
teardown_scratch.py record. Run on Mikey's machine from the
worktree with the stack up.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/frozen-tick-guard")
STATE_DIR = "/home/mikey/urist/scratch/frozen-tick-guard/state"
DF_DIR = "/home/mikey/urist/scratch/frozen-tick-guard/df"
OUT = "/home/mikey/urist/scratch/frozen-tick-guard/stack.json"


def main():
    daemon_pid = int(sys.argv[1])
    xvfb_pid = int(sys.argv[2])
    df_pid = None
    for p in subprocess.run(
            ["pgrep", "-f", "Dwarf_Fortress"],
            capture_output=True, text=True).stdout.split():
        try:
            if "frozen-tick-guard" in os.readlink(f"/proc/{p}/cwd"):
                df_pid = int(p)
        except Exception:
            pass
    if df_pid is None:
        print("no scratch DF found by cwd", flush=True)
        return 1
    print(f"df_pid={df_pid} daemon_pid={daemon_pid} "
          f"xvfb_pid={xvfb_pid}", flush=True)
    cmd = ["/home/mikey/urist/.venv/bin/python",
           "/home/mikey/urist/scripts/teardown_scratch.py",
           "record", "--track", "frozen-tick-guard",
           "--df-dir", DF_DIR, "--state-dir", STATE_DIR,
           "--display", ":113", "--http-port", "8799",
           "--df-port", "5013",
           "--daemon-pid", str(daemon_pid),
           "--df-pid", str(df_pid),
           "--xvfb-pid", str(xvfb_pid),
           "--out", OUT]
    r = subprocess.run(cmd, capture_output=True, text=True)
    print(r.stdout, flush=True)
    print(r.stderr, flush=True)
    print(Path(OUT).read_text() if Path(OUT).exists() else
          "no stack.json written", flush=True)
    return r.returncode


if __name__ == "__main__":
    raise SystemExit(main())
