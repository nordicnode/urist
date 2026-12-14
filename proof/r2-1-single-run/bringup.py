#!/usr/bin/env python3
"""R2-1 scratch bringup: Xvfb :182, DF RPC 5082, load r2-1-base
(copy of brew-warn-base, Zokunthob winter 1050-12-18), verify
paused + citizens, print PIDs. Daemon started separately."""
import os, subprocess, sys, time
from pathlib import Path
REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/urist-worktrees/r2-1-single-run")
SCR = REPO / "scratch/r2-1-single"; DF = REPO / "scratch/r2-1/df"
sys.path.insert(0, str(WT / "src"))
def log(m): print(m, flush=True)
xv = subprocess.Popen(["/usr/bin/Xvfb", ":182", "-screen", "0",
                       "1024x768x24"],
    stdout=open(SCR / "xvfb.log", "ab"), stderr=subprocess.STDOUT,
    start_new_session=True)
log(f"xvfb {xv.pid}"); time.sleep(1)
from dfagent_harness import deblibs
env = dict(os.environ); env["DISPLAY"] = ":182"
env.setdefault("SDL_VIDEODRIVER", "x11")
ld = deblibs.deblibs_ld_library_path(REPO)
if ld: env["LD_LIBRARY_PATH"] = ld
dfw = subprocess.Popen(["./dfhack"], cwd=str(DF), env=env,
    stdout=open(SCR / "df.log", "ab"), stderr=subprocess.STDOUT,
    start_new_session=True)
log(f"df wrapper {dfw.pid}")
from dfhack_rpc import DFHackClient
from dfagent_harness import actions
c = None; dl = time.monotonic() + 180
while time.monotonic() < dl:
    cand = DFHackClient("127.0.0.1", 5082, timeout=10)
    try:
        actions.get_paused(cand); c = cand; break
    except Exception:
        cand.close(); time.sleep(2)
if c is None: raise SystemExit("RPC never up")
log("rpc up, loading r2-1-base")
c.run_command("load-save", "r2-1-base")
from dfagent_harness.observe import collect
dl = time.monotonic() + 300
while time.monotonic() < dl:
    try:
        st = collect(c)
        cit = (st.get("units") or {}).get("citizens") or []
        if cit:
            log(f"loaded tick={(st.get('status') or {}).get('year_tick')} "
                f"date={(st.get('status') or {}).get('date')} "
                f"citizens={len(cit)} stocks="
                f"{ {k: (st.get('stocks') or {}).get(k) for k in ('drink_units','food_units','wood_units','stone_units','empty_barrels','seeds_units','cookable_stacks','brewable_stacks')} } "
                f"paused={(st.get('status') or {}).get('paused')}")
            break
    except Exception as e:
        log(f"collect wait {type(e).__name__}")
    time.sleep(3)
else: raise SystemExit("save never loaded")
if not actions.get_paused(c):
    actions.set_paused(c, True)
    log(f"paused set -> {actions.get_paused(c)}")
for e in Path("/proc").iterdir():
    if e.name.isdigit():
        try:
            if (e / "comm").read_text().strip() == "Dwarf_Fortress" \
                    and os.readlink(e / "cwd") == str(DF):
                log(f"DF_PID={e.name} XVFB_PID={xv.pid}")
        except OSError: pass
