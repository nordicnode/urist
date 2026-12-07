#!/usr/bin/env python3
"""Start the scratch DF for the edem-chain-gap track, S2-copy vehicle.

Restores a read-only copy of the live S2 fort's newest dated
backup (gen2-region7-00332-0-00338-09-21, in-game 338-09-21)
into this track's OWN scratch DF tree, starts Xvfb :116,
launches ./dfhack there (RPC 5016), loads the save with DFHack
load-save, and verifies GUARD 1 (paused after load).
The live fort is never touched: the backup is copied, the copy
is the scratch fort. Purpose: the edem checkpoint's only
eat-suspendable job is GatherPlants, which vanishes within about
310 ticks of a suspend, so the re-suspend and resume-all cannot
fire there; the mature S2 fort chains PickupEquipment (about
5000 ticks per job, proven live by VG-35), the vehicle the fix
was built for.

Adapted from proof/edem-suspend-never-resume/start_scratch.py.
Scratch only: never third_party/df_47_05, never the live fort.
Own tree / display / RPC port / log paths. Any DF already
running with cwd == THIS tree is killed by PID after the cwd
check (reload_fort.kill_df).

The DF tree is copied once from the main repo's install
(excluding data/save — the live saves stay out of scratch);
a later run reuses the tree and only re-restores the save.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \
    proof/edem-chain-gap/start_scratch.py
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

MAIN_DF = Path("/home/mikey/urist/third_party/df_47_05")
SCRATCH = Path("/home/mikey/urist/scratch/edem-chain-gap")
SCRATCH_DF = SCRATCH / "df"
PRISTINE = Path(
    "/home/mikey/urist/third_party/df_47_05/data/save/"
    "gen2-region7-00332-0-00338-09-21")
SAVE = "gen2-region7-00332-0-00338-09-21"
DISPLAY = ":116"
RPC_PORT = 5016
XVFB_LOG = SCRATCH / "xvfb.log"
DF_LOG = SCRATCH / "dfhack.log"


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


def _copy_df_tree() -> None:
    # Copy the DF install, excluding data/save (the live saves
    # stay out of scratch). The ignore callable only drops the
    # save dir directly under data/ — no other dir named save.
    def _ignore(dirpath: str, names: list[str]) -> list[str]:
        if Path(dirpath) == MAIN_DF / "data":
            return [n for n in names if n == "save"]
        return []

    print(f"copying DF tree {MAIN_DF} -> {SCRATCH_DF} ...",
          flush=True)
    shutil.copytree(MAIN_DF, SCRATCH_DF, ignore=_ignore)


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--save-src", default=str(PRISTINE),
                    help="save folder to restore (default: edem "
                         "presuspend checkpoint)")
    args = ap.parse_args()
    SAVE_SRC = Path(args.save_src)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    if not SAVE_SRC.is_dir():
        print(f"save source missing: {SAVE_SRC}", file=sys.stderr)
        return 1
    if not (SCRATCH_DF / "dfhack").exists():
        _copy_df_tree()
    else:
        print(f"reusing scratch DF tree {SCRATCH_DF}", flush=True)
    # Own RPC port, baked into this copy's tree only.
    cfg = SCRATCH_DF / "dfhack-config" / "remote-server.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"allow_remote": False,
                               "port": RPC_PORT}, indent="\t") + "\n")
    save_dir = SCRATCH_DF / "data" / "save" / SAVE
    print("killing any scratch DF on this tree ...", flush=True)
    killed = rf.kill_df(SCRATCH_DF)
    print(f"scratch: killed DF pids {killed} in {SCRATCH_DF}",
          flush=True)
    time.sleep(2)
    print(f"restoring save from {SAVE_SRC} ...", flush=True)
    if save_dir.exists():
        shutil.rmtree(save_dir)
    shutil.copytree(SAVE_SRC, save_dir)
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
    drink = sk.get("drink_units")
    print(f"loaded: focus={st.get('focus')} date={st.get('date')} "
          f"paused={paused_now} citizens={pop.get('citizens')} "
          f"drink={drink} "
          f"food={sk.get('food_units')} wood={sk.get('wood_units')}",
          flush=True)
    print(f"GUARD 1 {'OK' if paused_now else 'FAILED'}", flush=True)
    g2_ok = isinstance(drink, int) and drink >= 10
    print(f"GUARD 2 {'OK' if g2_ok else 'FAILED'} (drink={drink})",
          flush=True)
    return 0 if paused_now else 4


if __name__ == "__main__":
    raise SystemExit(main())
