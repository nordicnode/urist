#!/usr/bin/env python3
"""Start the scratch DF for the workshop-construction-labors-map track.

Restores the pristine gen2-region7-00332-0-00337-04-08 save
(337-04-08, 32 citizens, drink 828) into this track's OWN
scratch DF tree, starts Xvfb :102, launches ./dfhack there
(RPC 5002), loads the save with DFHack `load-save`, and
verifies GUARD 1 (paused after load).

Adapted from proof/build-workshop-timeout/start_scratch.py.
Scratch only: never third_party/df_47_05, never the live fort.
Own tree / display / RPC port / log paths — the
build-workshop-timeout rig (:102 / RPC 5002 / daemon 8787) is
down and its ports are free (verified 2026-12-06 ~02:40 PT:
no listener on 5002/8787); other tracks' rigs (:106/5006/8791,
:107/5007/8779) are left alone. Any DF already running with
cwd == THIS tree is killed by PID after the cwd check
(reload_fort.kill_df).

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist-worktrees//home/mikey/urist/.venv/bin/python \
    proof/workshop-construction-labors-map/start_scratch.py
  (the main repo venv; the worktree has no .venv -- precedent from
  build-workshop-timeout -- code is imported from the worktree)
"""

from __future__ import annotations

import json
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "scripts"))
sys.path.insert(0, str(WORKTREE / "src"))

import reload_fort as rf  # noqa: E402
from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

SCRATCH_DF = Path(
    "/home/mikey/urist/scratch/workshop-construction-labors-map/df")
PRISTINE = Path(
    "/home/mikey/urist/scratch/snapshot-affordance-layer/"
    "pristine-save/gen2-region7-00332-0-00337-04-08")
SAVE = "gen2-region7-00332-0-00337-04-08"
DISPLAY = ":102"
RPC_PORT = 5002
XVFB_LOG = Path("/tmp/wclm-xvfb.log")
DF_LOG = Path("/tmp/wclm-dfhack.log")


def _xvfb_running() -> bool:
    out = subprocess.run(["pgrep", "-f", f"Xvfb {DISPLAY}"],
                         capture_output=True, text=True)
    return out.returncode == 0


def _start_xvfb() -> None:
    log = open(XVFB_LOG, "ab")
    subprocess.Popen(["Xvfb", DISPLAY, "-screen", "0",
                      "1024x768x24"],
                     stdin=subprocess.DEVNULL, stdout=log,
                     stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(30):
        if _xvfb_running():
            return
        time.sleep(0.5)
    raise RuntimeError(f"Xvfb {DISPLAY} did not come up")


def main() -> int:
    if not PRISTINE.is_dir():
        print(f"pristine save missing: {PRISTINE}", file=sys.stderr)
        return 1
    # Own RPC port, baked into this copy's tree only.
    cfg = SCRATCH_DF / "dfhack-config" / "remote-server.json"
    cfg.write_text(json.dumps({"allow_remote": False,
                               "port": RPC_PORT}, indent="\t") + "\n")
    save_dir = SCRATCH_DF / "data" / "save" / SAVE
    print("killing any scratch DF on this tree ...", flush=True)
    killed = rf.kill_df(SCRATCH_DF)
    print(f"scratch: killed DF pids {killed} in {SCRATCH_DF}",
          flush=True)
    time.sleep(2)
    print("restoring pristine save ...", flush=True)
    if save_dir.exists():
        shutil.rmtree(save_dir)
    shutil.copytree(PRISTINE, save_dir)
    if not _xvfb_running():
        print(f"starting Xvfb {DISPLAY} ...", flush=True)
        _start_xvfb()
    else:
        print(f"Xvfb {DISPLAY} already running", flush=True)
    env = rf.launch_env()
    env["DISPLAY"] = DISPLAY
    if not env.get("LD_LIBRARY_PATH"):
        from dfagent_harness import deblibs as _dl
        ld = _dl.deblibs_ld_library_path(
            Path("/home/mikey/urist"))
        if ld:
            env["LD_LIBRARY_PATH"] = ld
    log = open(DF_LOG, "ab")

    def _detach() -> None:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    subprocess.Popen(["./dfhack"], cwd=SCRATCH_DF, env=env,
                     stdin=subprocess.DEVNULL, stdout=log,
                     stderr=subprocess.STDOUT, start_new_session=True,
                     preexec_fn=_detach)
    client = DFHackClient(port=RPC_PORT)
    for _ in range(60):
        try:
            client.run_lua("dfh_print('hi')")
            break
        except Exception:
            time.sleep(2)
    else:
        print("scratch RPC never came up", file=sys.stderr)
        return 1
    print("scratch RPC up; skipping intro ...", flush=True)
    time.sleep(5)
    rf.send_space(client)
    time.sleep(2)
    print(f"loading save {SAVE} ...", flush=True)
    client.run_command("load-save", SAVE)
    state = rf.wait_fort(client)
    st = state.get("status") or {}
    pop = st.get("population") or {}
    sk = state.get("stocks") or {}
    paused = st.get("paused")
    if not paused:
        print("GUARD 1 — came up UNPAUSED; pausing at once",
              flush=True)
        paused = actions.set_paused(client, True)
    paused_now = actions.get_paused(client)
    print(f"loaded: focus={st.get('focus')} date={st.get('date')} "
          f"paused={paused_now} citizens={pop.get('citizens')} "
          f"drink={sk.get('drink_units')} "
          f"food={sk.get('food_units')} wood={sk.get('wood_units')}",
          flush=True)
    print(f"GUARD 1 {'OK' if paused_now else 'FAILED'}", flush=True)
    return 0 if paused_now else 4


if __name__ == "__main__":
    raise SystemExit(main())
