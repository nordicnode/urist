#!/usr/bin/env python3
"""R2-1 run monitor: poll scratch journal, print new decisions/
events, pause daemon loop at stop condition.
Stop: tick >= start+1200 AND (block fired AND >=3 model
decision rows after block) OR tick >= start+1800 (no-block
attempt cap). Start tick from argv."""
import json, sqlite3, sys, time, urllib.request
from pathlib import Path
SCR = Path("/home/hatch/workspace/df-agent-harness/scratch/r2-1")
START = int(sys.argv[1])
DB = SCR / "state/journal.db"
TOKEN = (SCR / "state/token").read_text().strip()
def pause():
    req = urllib.request.Request(
        "http://127.0.0.1:8812/v1/control/daemon/pause",
        data=b"{}", method="POST",
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            print("PAUSE", r.status, r.read()[:200], flush=True)
    except Exception as e:
        print("PAUSE FAILED", e, flush=True)
last_d = last_e = 0
block_id = None
post_block_model = 0
max_tick = START
t0 = time.time()
while time.time() - t0 < 7200:
    try:
        c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        for r in c.execute(
                "select id,tick,action,goal_key,status,decider,"
                "substr(result,1,110) from decisions where id>? "
                "order by id", (last_d,)):
            last_d = r[0]
            if r[1] and r[1] > max_tick: max_tick = r[1]
            print(f"D{r[0]} tick={r[1]} {r[2]} goal={r[3]} "
                  f"{r[4]} decider={r[5]} :: {r[6]}", flush=True)
            if block_id is not None and r[0] > block_id \
                    and str(r[5]).startswith("llm"):
                post_block_model += 1
        for r in c.execute(
                "select id,tick,kind,substr(detail,1,180) from "
                "daemon_events where id>? and kind like 'loop%' "
                "order by id", (last_e,)):
            print(f"E{r[0]} tick={r[1]} {r[2]} :: {r[3]}",
                  flush=True)
            if r[2] == "loop_blocked" and block_id is None:
                # decisions after this point count as post-block;
                # use current last decision id as watermark
                block_id = last_d
                print(f"BLOCK FIRED watermark D{block_id} "
                      f"tick={r[1]}", flush=True)
        row = c.execute(
            "select max(id) from daemon_events").fetchone()
        if row and row[0]: last_e = row[0]
        c.close()
    except Exception as e:
        print("poll err", e, flush=True)
    done_day = max_tick >= START + 1200
    if done_day and block_id is not None and post_block_model >= 3:
        print(f"STOP success-shape max_tick={max_tick} "
              f"advanced={max_tick-START} post_block_model="
              f"{post_block_model}", flush=True)
        pause(); break
    if max_tick >= START + 7200:
        print(f"STOP cap max_tick={max_tick} advanced="
              f"{max_tick-START} block={block_id} "
              f"post_block_model={post_block_model}", flush=True)
        pause(); break
    time.sleep(10)
else:
    print("STOP monitor timeout", flush=True)
    pause()
