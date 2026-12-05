#!/usr/bin/env python3
"""glm-load.py — load the pristine region5 scratch fort for the
GLM Tier 1/2 scratch proof (adapted from the dig-site-tick1 loader).

Restores the pristine save, kills any DF in the df dir, starts
Xvfb on our own display if needed, launches ./dfhack, waits for
RPC, skips the intro, loads the save via RPC, waits for the fort,
and verifies GUARD 1 (game paused). Never touches the live DF
(port 5000), the live daemon (8766), or the live fort.

Usage:
    /home/mikey/urist/.venv/bin/python glm-load.py \
        --df-dir .../scratch/glm-proof/df --display :96 --port 5020 \
        --region region5-00243-12-18 \
        --pristine .../scratch/glm-proof/pristine-save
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
    ap.add_argument("--df-dir", required=True)
    ap.add_argument("--display", default=":96")
    ap.add_argument("--port", type=int, default=5020)
    ap.add_argument("--region", default="region5-00243-12-18")
    ap.add_argument("--pristine", required=True,
                    help="dir holding a pristine copy of the region dir")
    ap.add_argument("--no-restore", action="store_true",
                    help="skip restoring the pristine save")
    args = ap.parse_args()

    df_dir = Path(args.df_dir)
    save_dir = df_dir / "data" / "save" / args.region
    pristine = Path(args.pristine) / args.region
    if not args.no_restore:
        if not (pristine / "world.sav").is_file():
            print(f"load: PRE-FLIGHT FAILED — pristine save missing: "
                  f"{pristine / 'world.sav'}")
            return 2
        print(f"load: restoring pristine save {args.region} ...",
              flush=True)
        if save_dir.exists():
            shutil.rmtree(save_dir)
        shutil.copytree(pristine, save_dir)
    save = save_dir / "world.sav"
    if not save.is_file() or save.stat().st_size == 0:
        print(f"load: PRE-FLIGHT FAILED — {save} missing/empty")
        return 2

    print("load: killing DF in", df_dir, flush=True)
    killed = rf.kill_df(df_dir)
    print(f"load: killed DF pids {killed}", flush=True)
    time.sleep(2)

    sock = Path(f"/tmp/.X11-unix/X{args.display[1:]}")
    if not sock.exists():
        print(f"load: starting Xvfb {args.display}", flush=True)
        log = open(WORKTREE / "scratch" / "glm-proof" / "xvfb-96.log",
                   "ab")
        subprocess.Popen(
            ["Xvfb", args.display, "-screen", "0", "1024x768x24"],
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
        print(f"load: Xvfb {args.display} already up", flush=True)

    print("load: launching ./dfhack ...", flush=True)
    env = launch_env(args.display)
    log = open(WORKTREE / "scratch" / "glm-proof" / "dfhack.log", "ab")

    def _detach():
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    proc = subprocess.Popen(["./dfhack"], cwd=df_dir, env=env,
                            stdin=subprocess.DEVNULL,
                            stdout=log, stderr=subprocess.STDOUT,
                            start_new_session=True, preexec_fn=_detach)
    print(f"load: dfhack pid {proc.pid}", flush=True)
    client = wait_rpc(args.port)
    print("load: RPC up; waiting for title before skipping intro ...",
          flush=True)
    time.sleep(5)
    rf.send_space(client)
    time.sleep(2)
    print(f"load: loading save {args.region} ...", flush=True)
    client.run_command("load-save", args.region)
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
        print("load: GUARD 1 FAILED — pause flag did not stick")
        return 4
    print(f"loaded: focus={st.get('focus')} date={st.get('date')} "
          f"tick={st.get('year_tick')} paused={paused_now} "
          f"citizens={pop.get('citizens')} "
          f"drink={sk.get('drink_units')} food={sk.get('food_units')} "
          f"wood={sk.get('wood_units')}", flush=True)
    print("load: GUARD 1 OK", flush=True)
    # Liaison-meeting trap check: focus must be the map view and the
    # tick must move when unpaused. The game is paused here, so check
    # focus only; the dig proof unpauses briefly and watches the tick.
    from dfagent_harness.ui import get_focus
    probe = get_focus(client, timeout=10.0)
    print(f"load: focus probe after load: {probe}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
