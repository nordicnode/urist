#!/usr/bin/env python3
"""Start the scratch DF for the mark-consumed-trigger-idea track.

Restores the S2-lineage save gen2-region7-00332-0-00334-06-21
(334-06-21, year_tick 192000 — 9,600 ticks before the Limestone
season boundary at 201600) from the VM's main DF tree into this
track's OWN scratch DF tree, starts Xvfb :113, launches ./dfhack
there (RPC 5019), loads the save with DFHack `load-save`, and
verifies GUARD 1 (paused after load).

No daemon: the probes drive RPC directly and own the pause state
themselves (a daemon's pause ownership would confound the
burst timing the probes measure).

Scratch only: never third_party/df_47_05, never the live fort.
Own tree / display / RPC port / log paths — the
live-shrub-sterility-residual stack (:118 / RPC 5018 / HTTP 8803)
and the focus-jumps-are-resets stack (:117 / RPC 5017) are left
alone. Any DF already running with cwd == THIS tree is killed by
PID after the cwd check (reload_fort.kill_df).

Usage (from the worktree, with the main checkout's venv):
  /home/hatch/workspace/df-agent-harness/.venv/bin/python \\
    proof/mark-consumed-trigger-idea/start_scratch.py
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

SCRATCH_ROOT = Path(
    "/home/hatch/workspace/df-agent-harness/scratch/"
    "mark-consumed-trigger-idea")
SCRATCH_DF = SCRATCH_ROOT / "df"
MAIN_DF = Path("/home/hatch/workspace/df-agent-harness/"
               "third_party/df_47_05")
SAVE = "gen2-region7-00332-0-00334-06-21"
SAVE_SRC = MAIN_DF / "data" / "save" / SAVE
DISPLAY = ":113"
RPC_PORT = 5019
XVFB_LOG = SCRATCH_ROOT / "xvfb.log"
DF_LOG = SCRATCH_ROOT / "dfhack.log"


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
    SCRATCH_ROOT.mkdir(parents=True, exist_ok=True)
    if not SAVE_SRC.is_dir():
        print(f"save source missing: {SAVE_SRC}", file=sys.stderr)
        return 1
    if not SCRATCH_DF.is_dir():
        print(f"copying DF tree {MAIN_DF} -> {SCRATCH_DF} ...",
              flush=True)
        shutil.copytree(MAIN_DF, SCRATCH_DF)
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
    print("restoring save ...", flush=True)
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
        # The worktree has no scratch/deblibs (gitignored, local to
        # the main checkout): fall back to the main checkout's.
        from dfagent_harness import deblibs as _dl
        ld = _dl.deblibs_ld_library_path(
            Path("/home/hatch/workspace/df-agent-harness"))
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
