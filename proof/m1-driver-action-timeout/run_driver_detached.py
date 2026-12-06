#!/usr/bin/env python3
"""Launch the M1 driver DETACHED (no SSH-attached stdout).

The driver prints every log record to stdout; when the launching
SSH session dies, the next print raises BrokenPipeError inside
_log and kills the run mid-tick (run 3, 2026-12-06: the runtime
restart broke the pipe right after the tick-2 designate_dig,
before the build_workshop post). This launcher spawns the driver
in a new session with stdout/stderr redirected to a file, prints
its PID, and exits at once — the driver then survives any
session death. Poll the driver's --out jsonl for progress.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \\
    proof/m1-driver-action-timeout/run_driver_detached.py \\
    --out proof/m1-driver-action-timeout/before-run-4.jsonl \\
    --state-dir /tmp/m1dat-state-before4 \\
    [--max-ticks 300] [--extra-args ...]
"""

from __future__ import annotations

import argparse
import signal
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
VENV_PY = "/home/mikey/urist/.venv/bin/python"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--state-dir", required=True)
    ap.add_argument("--max-ticks", type=int, default=0)
    ap.add_argument("--days", type=float, default=1.0)
    ap.add_argument("--window", type=int, default=150)
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--daemon-url",
                    default="http://127.0.0.1:8787")
    args = ap.parse_args()
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = WORKTREE / out_path
    cmd = [VENV_PY, str(WORKTREE / "scripts" / "m1_driver.py"),
           "--days", str(args.days), "--window", str(args.window),
           "--model", "deepseek-v4.1-flash-1017",
           "--daemon-url", args.daemon_url,
           "--state-dir", args.state_dir,
           "--out", str(out_path)]
    if args.max_ticks:
        cmd += ["--max-ticks", str(args.max_ticks)]
    if args.mock:
        cmd += ["--mock"]
    log_path = out_path.with_suffix(".stdout.log")
    log = open(log_path, "ab")

    def _detach() -> None:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    proc = subprocess.Popen(cmd, cwd=WORKTREE,
                            stdin=subprocess.DEVNULL,
                            stdout=log, stderr=subprocess.STDOUT,
                            start_new_session=True,
                            preexec_fn=_detach)
    print(f"driver pid {proc.pid} out={out_path} stdout={log_path}",
          flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
