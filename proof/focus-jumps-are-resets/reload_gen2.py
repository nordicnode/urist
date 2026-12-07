#!/usr/bin/env python3
"""Reload the scratch DF onto the gen2-region7 334-07-11 save.

Used by the focus-jumps-are-resets track for the DEEP-depth craft
test: the clean-base fort's dwarves sit at CraftObject ~-8k, while
a 2-year-old fort's citizens have decayed far deeper. Restores the
save (copied from the main repo tree, never the live tree) into
this track's OWN scratch DF tree, relaunches ./dfhack on the same
display/RPC port (:117 / 5017), loads the save, verifies GUARD 1
(paused after load).

The 334-07-15 save of the same fort was tried first and abandoned:
the game sits on a `topicmeeting` screen with the tick frozen, which
cannot be advanced without keystrokes/dialog changes.

Scratch only. Kills DF by PID after the cwd check
(reload_fort.kill_df) — never a bare pkill.

Usage (from the worktree):
  /home/hatch/workspace/df-agent-harness/.venv/bin/python \
    proof/focus-jumps-are-resets/reload_gen2.py
"""

from __future__ import annotations

import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
MAIN_REPO = Path("/home/hatch/workspace/df-agent-harness")
sys.path.insert(0, str(WORKTREE / "scripts"))
sys.path.insert(0, str(WORKTREE / "src"))

import reload_fort as rf  # noqa: E402
from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

SCRATCH_DF = MAIN_REPO / "scratch" / "focus-jumps-are-resets" / "df"
SAVE_SRC = (
    MAIN_REPO
    / "third_party"
    / "df_47_05"
    / "data"
    / "save"
    / "gen2-region7-00332-0-00334-07-11"
)
SAVE = "gen2-region7-00332-0-00334-07-11"
DISPLAY = ":117"
RPC_PORT = 5017
DF_LOG = MAIN_REPO / "scratch" / "focus-jumps-are-resets" / "dfhack-gen2.log"


def main() -> int:
    if not SAVE_SRC.is_dir():
        print(f"save missing: {SAVE_SRC}", file=sys.stderr)
        return 1
    save_dir = SCRATCH_DF / "data" / "save" / SAVE
    print("killing any scratch DF on this tree ...", flush=True)
    killed = rf.kill_df(SCRATCH_DF)
    print(f"scratch: killed DF pids {killed} in {SCRATCH_DF}", flush=True)
    time.sleep(2)
    print("restoring gen2 save ...", flush=True)
    if save_dir.exists():
        shutil.rmtree(save_dir)
    shutil.copytree(SAVE_SRC, save_dir)
    out = subprocess.run(
        ["pgrep", "-f", f"Xvfb {DISPLAY}"], capture_output=True, text=True
    )
    if out.returncode != 0:
        print(f"starting Xvfb {DISPLAY} ...", flush=True)
        xvfb_log = open(
            MAIN_REPO / "scratch" / "focus-jumps-are-resets" / "xvfb.log", "ab"
        )
        subprocess.Popen(
            ["Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
            stdin=subprocess.DEVNULL,
            stdout=xvfb_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        for _ in range(30):
            out = subprocess.run(
                ["pgrep", "-f", f"Xvfb {DISPLAY}"], capture_output=True, text=True
            )
            if out.returncode == 0:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError(f"Xvfb {DISPLAY} did not come up")
    else:
        print(f"Xvfb {DISPLAY} already running", flush=True)
    env = rf.launch_env()
    env["DISPLAY"] = DISPLAY
    # Post-VM-replacement the system SDL libs are gone; the
    # extracted deblibs live under the MAIN repo tree (the
    # worktree has no scratch/deblibs, so launch_env's own
    # lookup returns None). Same pattern as the aolg starter.
    if not env.get("LD_LIBRARY_PATH"):
        from dfagent_harness import deblibs as _dl

        ld = _dl.deblibs_ld_library_path(MAIN_REPO)
        if ld:
            env["LD_LIBRARY_PATH"] = ld
    log = open(DF_LOG, "ab")

    def _detach() -> None:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    subprocess.Popen(
        ["./dfhack"],
        cwd=SCRATCH_DF,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        preexec_fn=_detach,
    )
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
        print("GUARD 1 — came up UNPAUSED; pausing at once", flush=True)
        paused = actions.set_paused(client, True)
    paused_now = actions.get_paused(client)
    print(
        f"loaded: focus={st.get('focus')} date={st.get('date')} "
        f"paused={paused_now} citizens={pop.get('citizens')} "
        f"drink={sk.get('drink_units')} "
        f"food={sk.get('food_units')} wood={sk.get('wood_units')}",
        flush=True,
    )
    print(f"GUARD 1 {'OK' if paused_now else 'FAILED'}", flush=True)
    return 0 if paused_now else 4


if __name__ == "__main__":
    raise SystemExit(main())
