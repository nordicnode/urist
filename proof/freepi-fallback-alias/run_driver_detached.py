#!/usr/bin/env python3
"""Launch the M1 driver DETACHED (no SSH-attached stdout).

Same pattern as proof/freepi-model-id-flake/run_driver_detached.py:
the driver prints every log record to stdout, so it runs in a new
session with stdout/stderr redirected to a file — a dead SSH
session can never kill a run mid-tick. Poll the driver's --out
jsonl for progress.

Own ports: scratch daemon 8789 (this track's rig).

IMPORTANT: --model is NOT passed unless --model is given: the
point of this track's driver proof is the driver's OWN default,
so the flag is omitted and the driver must request the alias
itself.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \
    proof/freepi-fallback-alias/run_driver_detached.py \
    --out proof/freepi-fallback-alias/run-1.jsonl \
    --state-dir /tmp/ffba-state-run1 \
    [--max-ticks 3] [--model deepseek-v4.1-flash] [--extra-args ...]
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
    ap.add_argument("--model", default=None)
    ap.add_argument("--days", type=float, default=1.0)
    ap.add_argument("--window", type=int, default=150)
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--daemon-url",
                    default="http://127.0.0.1:8789")
    # The daemon's token lives in its own state dir (/tmp/ffba-state);
    # --state-dir is the RUN's dir (own world.db), so the token is
    # passed explicitly — resolve_target lets --token-path win.
    ap.add_argument("--token-path",
                    default="/tmp/ffba-state/token")
    args = ap.parse_args()
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = WORKTREE / out_path
    cmd = [VENV_PY, str(WORKTREE / "scripts" / "m1_driver.py"),
           "--days", str(args.days), "--window", str(args.window),
           "--daemon-url", args.daemon_url,
           "--token-path", args.token_path,
           "--state-dir", args.state_dir,
           "--out", str(out_path)]
    if args.model:
        cmd += ["--model", args.model]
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
