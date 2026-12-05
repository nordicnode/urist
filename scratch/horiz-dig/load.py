#!/usr/bin/env python3
"""load.py — load the pristine region5 Udibendok fort for the
horizontal-surface-dig-vanishing track. Adapted from the GLM proof
loader (glm-load.py). Own display :105, own RPC 5040, own df dir
scratch/horiz-dig/df. Never touches the live DF (5000), live daemon
(8766), or live fort S2.

Usage:
    /home/mikey/urist/.venv/bin/python load.py [--no-restore]
"""
import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent.parent
MAIN = Path("/home/mikey/urist")
sys.path.insert(0, str(WORKTREE / "src"))
sys.path.insert(0, str(WORKTREE / "scripts"))
sys.path.insert(0, str(MAIN / "src"))

from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.read_safety import paused_read  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402
import reload_fort as rf  # noqa: E402
from dfagent_harness import deblibs as _deblibs  # noqa: E402

DF_DIR = WORKTREE / "scratch" / "horiz-dig" / "df"
PRISTINE = Path("/home/mikey/urist-worktrees/glm-tier1-tier2-scratch-proof"
                "/scratch/glm-proof/pristine-save")
REGION = "region5-00243-12-18"
DISPLAY = ":105"
PORT = 5040


def launch_env(display):
    env = dict(os.environ)
    env["DISPLAY"] = display
    env["TERM"] = "xterm"
    ld = _deblibs.deblibs_ld_library_path(MAIN)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    return env


def wait_rpc(port, timeout=180):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            c = DFHackClient("127.0.0.1", port, timeout=10.0)
            c.connect()
            return c
        except Exception:
            time.sleep(2)
    raise RuntimeError(f"RPC {port} did not come up")


def wait_fort(client, timeout=300):
    from dfagent_harness.ui import get_focus
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        try:
            probe = get_focus(client, timeout=10.0)
            focus = probe.get("focus") if probe.get("ok") else None
            if focus == "dwarfmode/Default":
                return paused_read(client, lambda: collect(client))
        except Exception as exc:
            last_err = exc
        time.sleep(10)
    raise RuntimeError(f"fort did not load in {timeout}s: {last_err}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-restore", action="store_true")
    args = ap.parse_args()
    save_dir = DF_DIR / "data" / "save" / REGION
    pristine = PRISTINE / REGION
    if not args.no_restore:
        if not (pristine / "world.sav").is_file():
            print(f"load: PRE-FLIGHT FAILED — pristine save missing: "
                  f"{pristine / 'world.sav'}")
            return 2
        print(f"load: restoring pristine save {REGION} ...", flush=True)
        if save_dir.exists():
            shutil.rmtree(save_dir)
        shutil.copytree(pristine, save_dir)
    save = save_dir / "world.sav"
    if not save.is_file() or save.stat().st_size == 0:
        print(f"load: PRE-FLIGHT FAILED — {save} missing/empty")
        return 2
    print("load: killing DF in", DF_DIR, flush=True)
    killed = rf.kill_df(DF_DIR)
    print(f"load: killed DF pids {killed}", flush=True)
    time.sleep(2)
    sock = Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}")
    if not sock.exists():
        print(f"load: starting Xvfb {DISPLAY}", flush=True)
        log = open(WORKTREE / "scratch" / "horiz-dig" / "xvfb-105.log",
                   "ab")
        subprocess.Popen(
            ["Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True)
        for _ in range(30):
            if sock.exists():
                break
            time.sleep(1)
        if not sock.exists():
            print("load: Xvfb did not come up")
            return 1
    else:
        print(f"load: Xvfb {DISPLAY} already up", flush=True)
    print("load: launching ./dfhack ...", flush=True)
    env = launch_env(DISPLAY)
    log = open(WORKTREE / "scratch" / "horiz-dig" / "dfhack.log", "ab")
    pids_before = set()
    try:
        out = subprocess.run(["pgrep", "-f", "Dwarf_Fortress"],
                             capture_output=True, text=True)
        pids_before = set(out.stdout.split())
    except Exception:
        pass

    def _detach():
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    proc = subprocess.Popen(["./dfhack"], cwd=DF_DIR, env=env,
                            stdin=subprocess.DEVNULL,
                            stdout=log, stderr=subprocess.STDOUT,
                            start_new_session=True, preexec_fn=_detach)
    print(f"load: dfhack pid {proc.pid}", flush=True)
    client = wait_rpc(PORT)
    print("load: RPC up; waiting for title before skipping intro ...",
          flush=True)
    time.sleep(5)
    rf.send_space(client)
    time.sleep(2)
    print(f"load: loading save {REGION} ...", flush=True)
    client.run_command("load-save", REGION)
    state = wait_fort(client)
    st = state.get("status") or {}
    pop = st.get("population") or {}
    sk = state.get("stocks") or {}
    from dfagent_harness.actions import set_paused, get_paused
    if not st.get("paused"):
        print("load: GUARD 1 — game came up UNPAUSED; pausing",
              flush=True)
        try:
            set_paused(client, True)
        except Exception as exc:
            print(f"load: GUARD 1 FAILED — could not pause: {exc}")
            return 4
    try:
        paused_now = get_paused(client)
    except Exception as exc:
        print(f"load: GUARD 1 FAILED — could not read flag: {exc}")
        return 4
    if not paused_now:
        print("load: PAUSE FLAG DID NOT STICK")
        return 4
    print(f"loaded: focus={st.get('focus')} date={st.get('date')} "
          f"tick={st.get('year_tick')} paused={paused_now} "
          f"citizens={pop.get('citizens')} "
          f"drink={sk.get('drink_units')} food={sk.get('food_units')} "
          f"wood={sk.get('wood_units')}", flush=True)
    print("load: GUARD 1 OK", flush=True)
    from dfagent_harness.ui import get_focus
    probe = get_focus(client, timeout=10.0)
    print(f"load: focus probe after load: {probe}", flush=True)
    out = subprocess.run(["pgrep", "-f", "Dwarf_Fortress"],
                         capture_output=True, text=True)
    new_pids = [p for p in out.stdout.split()
                if p not in pids_before]
    print(f"load: Dwarf_Fortress pids (new): {new_pids} "
          f"dfhack wrapper pid: {proc.pid}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
