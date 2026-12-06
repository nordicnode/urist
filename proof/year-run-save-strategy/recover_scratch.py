#!/usr/bin/env python
"""Recover the year-run-save-strategy scratch fort after a DF kill.

Crash-recovery proof (SCOPE.md §5 item 2): DF was SIGKILLed
mid-run. This reloads the fort from its NEWEST dated backup —
the quicksave's dated backup is what recovery loads — using
reload_fort.py's own resolution (resolve_save: newest by
in-game date suffix, never filesystem mtime) and its cwd-checked
SIGKILL helper for the kill. reload_fort.py itself is hardcoded
to the main DF dir (third_party/df_47_05, RPC 5000, :99), so
this script rebinds only its SAVE_DIR for the resolution and
does the scratch launch itself (./dfhack in the scratch copy,
DISPLAY :111, RPC 5011), mirroring bringup.py's launch.

Usage (on Mikey's machine, from the worktree):
  # 1. kill DF (already dead in the crash proof, or kill it now):
  <venv python> recover_scratch.py --kill-only
  # 2. relaunch from the newest dated backup:
  <venv python> recover_scratch.py
  # --list only prints the resolution without touching anything.
  # An explicit dated folder loads that backup as-is — needed
  # because the base name itself (region2-00125-04-01) matches
  # reload_fort's date regex, so bare resolve_save(SAVE) returns
  # the live folder, not the newest dated backup:
  <venv python> recover_scratch.py region2-00125-04-01-00125-04-12

The daemon is NOT restarted here: after the reload, check
whether the still-running daemon (8797) answers /v1/snapshot
again on its own; if its RPC client does not reconnect, restart
it with the same state dir (never wipe it — journal.db is the
proof). Record which happened in PROOF.md.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path("/home/mikey/urist")
WT = Path("/home/mikey/urist-worktrees/year-run-save-strategy")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH_DF = REPO / "scratch" / "year-run-save-strategy" / "df"
SAVE = "region2-00125-04-01"
DISPLAY = ":111"
DF_PORT = 5011

sys.path.insert(0, str(WT / "src"))
sys.path.insert(0, str(WT / "scripts"))

import reload_fort as rf  # noqa: E402
from dfagent_harness import deblibs  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def resolve_newest() -> str:
    """Newest dated backup for SAVE, by reload_fort's own rule
    (in-game date suffix, never mtime). An explicit dated folder
    on the command line loads as-is (resolve_save returns an
    exact dated name unchanged)."""
    rf.SAVE_DIR = SCRATCH_DF / "data" / "save"
    explicit = [a for a in sys.argv[1:] if not a.startswith("--")]
    if explicit:
        folder = rf.resolve_save(explicit[0])
        log(f"explicit backup folder: {folder}")
        return folder
    folder = rf.resolve_save(SAVE)
    log(f"newest dated backup for {SAVE}: {folder}")
    return folder


def kill_scratch_df() -> list[int]:
    killed = rf.kill_df(SCRATCH_DF)
    log(f"killed scratch DF pids {killed} in {SCRATCH_DF}")
    return killed


def start_df() -> subprocess.Popen:
    env = dict(os.environ)
    env["DISPLAY"] = DISPLAY
    env["TERM"] = "xterm"
    ld = deblibs.deblibs_ld_library_path(REPO)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    fh = open(WT / "proof" / "year-run-save-strategy"
              / "recover-df.log", "ab")

    def _detach() -> None:
        import signal
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    proc = subprocess.Popen(["./dfhack"], cwd=str(SCRATCH_DF), env=env,
                            stdin=subprocess.DEVNULL,
                            stdout=fh, stderr=subprocess.STDOUT,
                            start_new_session=True, preexec_fn=_detach)
    log(f"scratch DF wrapper pid {proc.pid}")
    return proc


def wait_rpc(timeout_s: float = 180.0) -> DFHackClient:
    deadline = time.monotonic() + timeout_s
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            c = DFHackClient("127.0.0.1", DF_PORT, timeout=10.0)
            c.connect()
            return c
        except Exception as exc:  # noqa: BLE001 - retry until up
            last = exc
            time.sleep(2.0)
    raise SystemExit(f"RPC {DF_PORT} never came up: {last}")


def main() -> int:
    rf.SAVE_DIR = SCRATCH_DF / "data" / "save"
    if "--list" in sys.argv:
        for s in rf.list_saves():
            print(s)
        resolve_newest()
        return 0
    if "--kill-only" in sys.argv:
        kill_scratch_df()
        return 0
    folder = resolve_newest()
    kill_scratch_df()
    time.sleep(2)
    start_df()
    client = wait_rpc()
    log("RPC up; waiting for title screen before skipping intro")
    rf.send_space(client)
    time.sleep(2)
    log(f"loading save {folder} ...")
    client.run_command("load-save", folder)
    state = rf.wait_fort(client)
    st = state.get("status") or {}
    pop = st.get("population") or {}
    sk = state.get("stocks") or {}
    from dfagent_harness.actions import get_paused, set_paused  # noqa: E402
    paused = st.get("paused")
    if not paused:
        log("GUARD 1 — game came up UNPAUSED; pausing at once")
        paused = set_paused(client, True)
    paused_now = get_paused(client)
    if not paused_now:
        log("GUARD 1 FAILED — pause flag did not stick after load")
        return 4
    tick = client.run_lua("print(df.global.cur_year_tick)").strip()
    log(f"loaded: focus={st.get('focus')} date={st.get('date')} "
        f"paused={paused_now} tick={tick} "
        f"citizens={pop.get('citizens')} drink={sk.get('drink_units')} "
        f"food={sk.get('food_units')} wood={sk.get('wood_units')}")
    print(f"RECOVER-OK folder={folder} date={st.get('date')} "
          f"tick={tick} paused={paused_now} "
          f"citizens={pop.get('citizens')} drink={sk.get('drink_units')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
