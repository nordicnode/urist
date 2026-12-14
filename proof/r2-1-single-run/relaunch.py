#!/usr/bin/env python3
"""Relaunch scratch DF on existing Xvfb :182, load r2-1-single-base."""
import os, subprocess, sys, time
from pathlib import Path
REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/urist-worktrees/r2-1-single-run")
SCR = REPO / "scratch/r2-1-single"; DF = REPO / "scratch/r2-1/df"
sys.path.insert(0, str(WT / "src"))
from dfagent_harness import deblibs, actions
env = dict(os.environ); env["DISPLAY"] = ":182"
env.setdefault("SDL_VIDEODRIVER", "x11")
ld = deblibs.deblibs_ld_library_path(REPO)
if ld: env["LD_LIBRARY_PATH"] = ld
dfw = subprocess.Popen(["./dfhack"], cwd=str(DF), env=env,
    stdout=open(SCR / "df.log", "ab"), stderr=subprocess.STDOUT,
    start_new_session=True)
print(f"df wrapper {dfw.pid}", flush=True)
from dfhack_rpc import DFHackClient
c = None; dl = time.monotonic() + 180
while time.monotonic() < dl:
    cand = DFHackClient("127.0.0.1", 5082, timeout=10)
    try:
        actions.get_paused(cand); c = cand; break
    except Exception:
        cand.close(); time.sleep(2)
if c is None: raise SystemExit("RPC never up")
print("rpc up, loading r2-1-single-base", flush=True)
c.run_command("load-save", "r2-1-single-base")
from dfagent_harness.observe import collect
dl = time.monotonic() + 300
while time.monotonic() < dl:
    try:
        st = collect(c)
        cit = (st.get("units") or {}).get("citizens") or []
        if cit:
            print(f"loaded tick={(st.get('status') or {}).get('year_tick')} "
                  f"citizens={len(cit)} stocks="
                  f"{ {k: (st.get('stocks') or {}).get(k) for k in ('drink_units','food_units','seeds_units')} } "
                  f"paused={(st.get('status') or {}).get('paused')}",
                  flush=True)
            break
    except Exception as e:
        print("wait", type(e).__name__, flush=True)
    time.sleep(3)
else:
    raise SystemExit("save never loaded")
if not actions.get_paused(c):
    actions.set_paused(c, True)
print("paused", actions.get_paused(c), flush=True)
for e in Path("/proc").iterdir():
    if e.name.isdigit():
        try:
            if (e / "comm").read_text().strip() == "Dwarf_Fortress" \
                    and os.readlink(e / "cwd") == str(DF):
                print(f"DF_PID={e.name}", flush=True)
        except OSError: pass
