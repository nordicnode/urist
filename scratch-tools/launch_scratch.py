#!/usr/bin/env python3
"""Launch the r2-20 scratch stack (UNCOMMITTED probe tooling).

Own DF copy /home/mikey/urist/scratch/r2-20-industries/df, Xvfb :93, DFHack RPC 5006,
daemon port 8774, state dir ~/.config/df-agent-harness-scratch-r220.
Mirrors scripts/reload_fort.py (title wait, Space skip, load-save,
GUARD 1 pause + GUARD 2 drink floor) but parameterized for the
scratch dir/port instead of the hardcoded main DF dir / RPC 5000.

Usage:
  launch_scratch.py           launch Xvfb + DF, load clean-base save
  launch_scratch.py --stop    kill scratch DF (by cwd-verified PID)
                              + Xvfb :93; does NOT touch other DFs
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent
MAIN = Path("/home/mikey/urist")
sys.path.insert(0, str(WORKTREE / "src"))
sys.path.insert(0, str(WORKTREE / "scripts"))

DF_DIR = Path("/home/mikey/urist/scratch/r2-20-industries/df")
SAVE = "region2-00125-04-01"
DISPLAY = ":93"
RPC_PORT = 5006
XVFB_LOG = Path(__file__).resolve().parent / "xvfb.log"
DF_LOG = Path(__file__).resolve().parent / "df.log"

from dfhack_rpc import DFHackClient  # noqa: E402
from dfhack_rpc.proto import CoreProtocol_pb2 as core  # noqa: E402
from dfhack_rpc.proto import RemoteFortressReader_pb2 as rfr  # noqa: E402
from dfagent_harness import deblibs as _deblibs  # noqa: E402


def launch_env() -> dict:
    env = dict(os.environ)
    env["DISPLAY"] = DISPLAY
    env["TERM"] = "xterm"
    ld = _deblibs.deblibs_ld_library_path(MAIN)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    return env


def df_pids() -> list[int]:
    out = subprocess.run(["pgrep", "-x", "Dwarf_Fortress"],
                         capture_output=True, text=True)
    pids = []
    for line in out.stdout.splitlines():
        line = line.strip()
        if not line.isdigit():
            continue
        pid = int(line)
        try:
            cwd = Path(os.readlink(f"/proc/{pid}/cwd")).resolve()
        except OSError:
            continue
        if cwd == DF_DIR.resolve():
            pids.append(pid)
    return pids


def xvfb_pid() -> int | None:
    out = subprocess.run(["pgrep", "-f", "Xvfb :93 "],
                         capture_output=True, text=True)
    for line in out.stdout.splitlines():
        if line.strip().isdigit():
            return int(line.strip())
    return None


def wait_rpc(timeout: int = 120) -> DFHackClient:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            c = DFHackClient("127.0.0.1", RPC_PORT, timeout=10.0)
            c.connect()
            return c
        except Exception:
            time.sleep(2)
    raise RuntimeError(f"RPC {RPC_PORT} did not come up")


def wait_title(client, timeout: float = 120.0) -> bool:
    from dfagent_harness.ui import get_focus
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            probe = get_focus(client, timeout=10.0)
            if probe.get("ok") and probe.get("focus") == "title":
                return True
        except Exception:
            pass
        time.sleep(2)
    print("launch_scratch: title screen did not appear; proceeding",
          flush=True)
    return False


def send_space(client) -> None:
    wait_title(client)
    for ev_type, state in ((2, 1), (3, 0)):
        client.call("PassKeyboardEvent",
                    rfr.KeyboardEvent(type=ev_type, sym=32, state=state,
                                      unicode=32, scancode=0, mod=0),
                    core.EmptyMessage)
        time.sleep(0.05)


def wait_fort(client, timeout: int = 300) -> dict:
    from dfagent_harness.observe import collect
    from dfagent_harness.ui import get_focus
    from dfagent_harness.read_safety import paused_read
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        try:
            probe = get_focus(client, timeout=10.0)
            if probe.get("ok") and probe.get("focus") == "dwarfmode/Default":
                return paused_read(client, lambda: collect(client))
        except Exception as exc:
            last_err = exc
        time.sleep(10)
    raise RuntimeError(f"fort did not load in {timeout}s: {last_err}")


def cmd_stop() -> int:
    for pid in df_pids():
        print(f"launch_scratch: killing scratch DF pid {pid}", flush=True)
        os.kill(pid, signal.SIGKILL)
    xp = xvfb_pid()
    if xp:
        print(f"launch_scratch: killing Xvfb :93 pid {xp}", flush=True)
        os.kill(xp, signal.SIGTERM)
    return 0


def cmd_launch() -> int:
    if df_pids():
        print("launch_scratch: scratch DF already running",
              flush=True)
        return 1
    if xvfb_pid() is None:
        log = open(XVFB_LOG, "ab")
        subprocess.Popen(["Xvfb", DISPLAY, "-screen", "0",
                          "1024x768x24"],
                         stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL,
                         start_new_session=True)
        print(f"launch_scratch: Xvfb {DISPLAY} started", flush=True)
        time.sleep(2)
    env = launch_env()
    log = open(DF_LOG, "ab")

    def _detach():
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    subprocess.Popen(["./dfhack"], cwd=DF_DIR, env=env,
                     stdin=subprocess.DEVNULL,
                     stdout=log, stderr=subprocess.STDOUT,
                     start_new_session=True, preexec_fn=_detach)
    print("launch_scratch: ./dfhack launched", flush=True)
    client = wait_rpc()
    print("launch_scratch: RPC up; waiting for title ...", flush=True)
    time.sleep(5)
    send_space(client)
    time.sleep(2)
    print(f"launch_scratch: loading save {SAVE} ...", flush=True)
    client.run_command("load-save", SAVE)
    state = wait_fort(client)
    from dfagent_harness.actions import get_paused, set_paused
    st = state.get("status") or {}
    sk = state.get("stocks") or {}
    pop = st.get("population") or {}
    if not st.get("paused"):
        print("launch_scratch: GUARD 1 — unpaused on load; pausing",
              flush=True)
        set_paused(client, True)
    paused_now = get_paused(client)
    if not paused_now:
        print("launch_scratch: GUARD 1 FAILED", flush=True)
        return 4
    drink = sk.get("drink_units")
    print(f"loaded: focus={st.get('focus')} date={st.get('date')} "
          f"paused={paused_now} citizens={pop.get('citizens')} "
          f"drink={drink} food={sk.get('food_units')} "
          f"wood={sk.get('wood_units')} stone={sk.get('stone_units')}",
          flush=True)
    if drink is not None and drink < 10:
        print("launch_scratch: GUARD 2 REFUSAL — drink < 10",
              flush=True)
        return 3
    print("launch_scratch: GUARD 1+2 OK", flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stop", action="store_true")
    args = ap.parse_args()
    return cmd_stop() if args.stop else cmd_launch()


if __name__ == "__main__":
    sys.exit(main())
