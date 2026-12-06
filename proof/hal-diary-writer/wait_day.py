#!/usr/bin/env python3
"""Wait until the scratch fort's current date reaches the target
(337-04-09 by default: the first day, 04-08, has ended and is
owed to the diary), polling the scratch snapshot every 30 s.
Prints each poll's tick / loop tick / date. Exit 0 when the
date is reached, 1 on timeout."""
import json
import subprocess
import sys
import time

WORKTREE = "/home/mikey/urist-worktrees/hal-diary-writer"
TARGET = sys.argv[1] if len(sys.argv) > 1 else "04-09"
POLLS = int(sys.argv[2]) if len(sys.argv) > 2 else 50


def digest():
    # The snapshot read can block behind the daemon's
    # in-progress collect (busy ticks run 30-120 s); a timeout
    # here is a slow daemon, not a dead one — retry.
    try:
        out = subprocess.run(
            ["/home/mikey/urist/.venv/bin/python",
             f"{WORKTREE}/proof/hal-diary-writer/scratch_tools.py",
             "digest"],
            capture_output=True, text=True, timeout=180)
    except Exception:  # noqa: BLE001 - retry on any read failure
        return None, None, ""
    try:
        d = json.loads(out.stdout)
    except ValueError:
        return None, None, ""
    lines = d.get("lines") or {}
    return (d.get("snapshot_tick"), d.get("loop_tick"),
            lines.get("Date", ""))


def main() -> int:
    for i in range(1, POLLS + 1):
        tick, loop, date = digest()
        print(f"poll {i}: tick={tick} loop={loop} date={date}",
              flush=True)
        if TARGET in date:
            print(f"DAY-ENDED: current date reached {TARGET}",
                  flush=True)
            return 0
        time.sleep(30)
    print(f"TIMEOUT waiting for {TARGET}", flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
