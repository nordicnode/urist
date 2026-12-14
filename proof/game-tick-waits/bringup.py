#!/usr/bin/env python3
"""game-tick-waits scratch bringup: Xvfb :184, DF RPC 5084, load
r2-1-base (copy of brew-warn-base, Zokunthob winter 1050-12-18,
tick 391170), verify paused + citizens, print PIDs.
Daemon started separately (HTTP 8814)."""
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/urist-worktrees/game-tick-waits")
SCR = REPO / "scratch/game-tick-waits"
DF = SCR / "df"
sys.path.insert(0, str(WT / "src"))


def log(m):
    print(m, flush=True)


SAVE = sys.argv[1] if len(sys.argv) > 1 else "gtw-base"
XVFB_PID = int(sys.argv[2]) if len(sys.argv) > 2 else None
if XVFB_PID is None:
    xv = subprocess.Popen(
        ["/usr/bin/Xvfb", ":184", "-screen", "0", "1024x768x24"],
        stdout=open(SCR / "xvfb.log", "ab"), stderr=subprocess.STDOUT,
        start_new_session=True)
    XVFB_PID = xv.pid
log(f"xvfb {XVFB_PID}")
time.sleep(1)
from dfagent_harness import deblibs  # noqa: E402

env = dict(os.environ)
env["DISPLAY"] = ":184"
env.setdefault("SDL_VIDEODRIVER", "x11")
ld = deblibs.deblibs_ld_library_path(REPO)
if ld:
    env["LD_LIBRARY_PATH"] = ld
dfw = subprocess.Popen(
    ["./dfhack"], cwd=str(DF), env=env,
    stdout=open(SCR / "df.log", "ab"), stderr=subprocess.STDOUT,
    start_new_session=True)
log(f"df wrapper {dfw.pid}")
from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions  # noqa: E402

c = None
dl = time.monotonic() + 180
while time.monotonic() < dl:
    cand = DFHackClient("127.0.0.1", 5084, timeout=10)
    try:
        actions.get_paused(cand)
        c = cand
        break
    except Exception:
        cand.close()
        time.sleep(2)
if c is None:
    raise SystemExit("RPC never up")
log(f"rpc up, loading {SAVE}")
c.run_command("load-save", SAVE)
from dfagent_harness.observe import collect  # noqa: E402

dl = time.monotonic() + 300
while time.monotonic() < dl:
    try:
        st = collect(c)
        cit = (st.get("units") or {}).get("citizens") or []
        if cit:
            log(f"loaded tick={(st.get('status') or {}).get('year_tick')} "
                f"date={(st.get('status') or {}).get('date')} "
                f"citizens={len(cit)} stocks="
                f"{ {k: (st.get('stocks') or {}).get(k) for k in ('drink_units', 'food_units', 'wood_units', 'empty_barrels', 'cookable_stacks', 'brewable_stacks')} } "
                f"paused={(st.get('status') or {}).get('paused')}")
            break
    except Exception as e:
        log(f"collect wait {type(e).__name__}")
    time.sleep(3)
else:
    raise SystemExit("save never loaded")
if not actions.get_paused(c):
    actions.set_paused(c, True)
    log(f"paused set -> {actions.get_paused(c)}")
for e in Path("/proc").iterdir():
    if e.name.isdigit():
        try:
            if (e / "comm").read_text().strip() == "Dwarf_Fortress" \
                    and os.readlink(e / "cwd") == str(DF):
                log(f"DF_PID={e.name} XVFB_PID={XVFB_PID}")
        except OSError:
            pass
