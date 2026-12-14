#!/usr/bin/env python3
"""Scratch stack :183/RPC5083/HTTP8813, pristine S0, parked poller,
loop paused, diary off. Prints PIDs for stack record."""
import json, os, shutil, subprocess, sys, time
from pathlib import Path
REPO=Path("/home/hatch/workspace/df-agent-harness")
WT=Path("/home/hatch/workspace/urist-worktrees/r2-6-r2-35-benchmark")
SCR=REPO/"scratch/r2-6-r2-35"; DF=SCR/"df"; STATE=SCR/"state"
sys.path.insert(0,str(WT/"src"))
def log(m): print(m,flush=True)
if not DF.exists():
    shutil.copytree(REPO/"scratch/r2-1/df",DF)
# pristine S0 only
save_dir=DF/"data/save"
for d in list(save_dir.iterdir()):
    if d.is_dir(): shutil.rmtree(d)
shutil.copytree(REPO/"saves-clean/region2-00125-04-01-clean",
                save_dir/"region2-00125-04-01")
rs=DF/"dfhack-config/remote-server.json"
cfg=json.loads(rs.read_text()); cfg["port"]=5083; rs.write_text(json.dumps(cfg))
STATE.mkdir(parents=True,exist_ok=True)
(STATE/"config.json").write_text(json.dumps({
 "http_host":"127.0.0.1","http_port":8813,"df_host":"127.0.0.1",
 "df_port":5083,"display":":183","df_dir":str(DF),
 "allow_raw_actions":False,"no_auth":False,"loop_paused":True,
 "fast_interval":86400.0,"paused_interval":86400.0,
 "slow_interval":86400.0,"planner_interval":86400.0,
 "diary_enabled":False,"decider":"rule"},indent=2))
xv=subprocess.Popen(["/usr/bin/Xvfb",":183","-screen","0","1024x768x24"],
 stdout=open(SCR/"xvfb.log","ab"),stderr=subprocess.STDOUT,start_new_session=True)
log(f"xvfb {xv.pid}"); time.sleep(1)
from dfagent_harness import deblibs
env=dict(os.environ); env["DISPLAY"]=":183"; env.setdefault("SDL_VIDEODRIVER","x11")
ld=deblibs.deblibs_ld_library_path(REPO)
if ld: env["LD_LIBRARY_PATH"]=ld
dfw=subprocess.Popen(["./dfhack"],cwd=str(DF),env=env,
 stdout=open(SCR/"df.log","ab"),stderr=subprocess.STDOUT,start_new_session=True)
log(f"df wrapper {dfw.pid}")
from dfhack_rpc import DFHackClient
from dfagent_harness import actions
c=None; dl=time.monotonic()+180
while time.monotonic()<dl:
    cand=DFHackClient("127.0.0.1",5083,timeout=10)
    try: actions.get_paused(cand); c=cand; break
    except Exception: cand.close(); time.sleep(2)
if c is None: raise SystemExit("RPC never up")
log("rpc up, loading region2-00125-04-01")
c.run_command("load-save","region2-00125-04-01")
from dfagent_harness.observe import collect
dl=time.monotonic()+300
while time.monotonic()<dl:
    try:
        st=collect(c); cit=(st.get("units") or {}).get("citizens") or []
        if cit:
            log(f"loaded tick={(st.get('status') or {}).get('year_tick')} date={(st.get('status') or {}).get('date')} citizens={len(cit)} drink={(st.get('stocks') or {}).get('drink_units')} paused={(st.get('status') or {}).get('paused')}")
            break
    except Exception as e: log(f"collect wait {type(e).__name__}")
    time.sleep(3)
else: raise SystemExit("save never loaded")
if not actions.get_paused(c): actions.set_paused(c,True)
log(f"paused={actions.get_paused(c)}")
# daemon from worktree code, main venv
dm=subprocess.Popen([str(REPO/".venv/bin/python"),str(WT/"scripts/dfh.py"),
 "daemon","--port","8813","--df-port","5083","--display",":183",
 "--state-dir",str(STATE)],cwd=str(WT),
 stdout=open(SCR/"daemon.log","ab"),stderr=subprocess.STDOUT,start_new_session=True)
log(f"daemon {dm.pid}")
df_pid=None
for e in Path("/proc").iterdir():
    if e.name.isdigit():
        try:
            if (e/"comm").read_text().strip()=="Dwarf_Fortress" and os.readlink(e/"cwd")==str(DF):
                df_pid=int(e.name)
        except OSError: pass
log(f"PIDS df={df_pid} daemon={dm.pid} xvfb={xv.pid}")
