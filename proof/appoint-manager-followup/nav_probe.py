#!/usr/bin/env python3
"""nav_probe.py — screenshot the nobles-list cursor after each Down.

Reloads the S2 copy fresh on scratch :98, opens the nobles screen
('n'), then sends Down x4 with a screenshot after 'n' and after
each Down. Ground truth for the -1 row finding: does the highlight
move 0->1->2->3->4 (manager), or does one Down get lost (lands on
hammerer, 3)? Screenshots land in proof/appoint-manager-followup/
as nav-0.png .. nav-4.png. Leaves the game on the nobles screen —
the driver exits without Escape; a later run must reload the save.
"""
import importlib.util
import subprocess
import sys
import time
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/appoint-manager-followup")
MAIN = Path("/home/mikey/urist")
SCRATCH_DF = MAIN / "scratch" / "m2-embark" / "df"
PROOF = WORKTREE / "proof" / "appoint-manager-followup"

sys.path.insert(0, str(WORKTREE / "src"))
sys.path.insert(0, str(WORKTREE / "scripts"))

from dfagent_harness import actions, ui  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "rf_worktree", WORKTREE / "scripts" / "reload_fort.py")
rf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rf)
rf.HARNESS = MAIN
rf.DF_DIR = SCRATCH_DF
rf.SAVE_DIR = SCRATCH_DF / "data" / "save"


def shot(display: str, name: str) -> None:
    import os
    env = dict(os.environ)
    env["DISPLAY"] = display
    png = PROOF / (name + ".png")
    subprocess.run(["import", "-window", "root", str(png)],
                   capture_output=True, timeout=15, env=env)
    print(f"shot {png}", flush=True)


def _detach() -> None:
    import signal
    signal.signal(signal.SIGHUP, signal.SIG_IGN)


def wait_rpc(port: int, timeout: int = 180) -> DFHackClient:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            c = DFHackClient("127.0.0.1", port, timeout=10.0)
            c.connect()
            return c
        except Exception:
            time.sleep(2)
    raise RuntimeError(f"RPC {port} did not come up")


def main() -> int:
    env = rf.launch_env()
    assert env.get("SDL_VIDEODRIVER") == "x11"
    env["DISPLAY"] = ":98"
    print(f"killed stale: {rf.kill_df(SCRATCH_DF)}", flush=True)
    time.sleep(2)
    dflog = open(MAIN / "logs" / "dfhack-scratch.log", "ab")
    subprocess.Popen(["./dfhack"], cwd=SCRATCH_DF, env=env,
                     stdin=subprocess.DEVNULL,
                     stdout=dflog, stderr=subprocess.STDOUT,
                     start_new_session=True, preexec_fn=_detach)
    client = wait_rpc(5001)
    rf.send_space(client)
    time.sleep(2)
    client.run_command("load-save", "s2copy-0119")
    state = rf.wait_fort(client)
    st = state.get("status") or {}
    print(f"loaded focus={st.get('focus')} paused={st.get('paused')}",
          flush=True)
    if not st.get("paused"):
        actions.set_paused(client, True)
    wid = ui.df_window_id(":98")
    print(f"window {wid} focus={ui.get_focus(client)}", flush=True)
    assert wid is not None
    # Open the nobles screen exactly as appoint_noble does.
    subprocess.run(["xdotool", "key", "--window", wid, "n"],
                   capture_output=True, timeout=10,
                   env={**__import__("os").environ, "DISPLAY": ":98"},
                   check=True)
    time.sleep(0.8)
    print(f"focus after n: {ui.get_focus(client)}", flush=True)
    shot(":98", "nav-0")
    for i in range(1, 5):
        subprocess.run(["xdotool", "key", "--window", wid, "Down"],
                       capture_output=True, timeout=10,
                       env={**__import__("os").environ,
                            "DISPLAY": ":98"},
                       check=True)
        time.sleep(0.8)
        print(f"focus after Down {i}: {ui.get_focus(client)}",
              flush=True)
        shot(":98", f"nav-{i}")
    print("nav_probe done — game left on the nobles screen", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
