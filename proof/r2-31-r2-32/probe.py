#!/usr/bin/env python3
"""R2-31/R2-32 live scratch probe (stack :186/5086/8866).

1. Meeting read: real focus + describe_liaison_meeting with the
   fort's real depot/leader state.
2. Story beat: force a strange mood (DFHack strangemood, the
   documented synthetic route for <20 citizens), let the daemon
   poller diff fire the typed bus event, then build the diary
   feed for that day from the scratch state dir and show the
   story_beats + prompt Noted line.
"""
import json
import sys
import time
import urllib.request
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/r2-31-r2-32")
STATE = Path("/home/hatch/workspace/df-agent-harness/scratch/"
             "r2-31-r2-32/state")
sys.path.insert(0, str(WT / "src"))

from dfhack_rpc.client import DFHackClient  # noqa: E402
from dfagent_harness import dialogs, trading  # noqa: E402

client = DFHackClient(port=5086)
focus = dialogs.current_focus(client)
print("focus:", focus)
trading_cache = json.loads(
    (STATE.parent / "trading.json").read_text())
meeting = trading.describe_liaison_meeting(
    focus, has_depot=bool(trading_cache.get("depot")),
    leader_available=bool(trading_cache.get("leader_available")))
print("meeting read:", json.dumps(meeting, indent=1))
print("presentation summary:",
      (trading_cache.get("agreement_presentation") or {})
      .get("summary"))

# Force a mood on a citizen, game briefly unpaused by the daemon
# loop resume (poller diff needs a collect after the change).
token = (STATE / "token").read_text().strip()


def post(path):
    req = urllib.request.Request(
        f"http://127.0.0.1:8866{path}", method="POST",
        headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


out = client.run_lua(
    "local u=nil for _,x in ipairs(df.global.world.units.active) "
    "do if dfhack.units.isCitizen(x) and x.mood==-1 then u=x "
    "break end end "
    "print(u and (u.id..' '..dfhack.units.getReadableName(u)) "
    "or 'none')")
print("mood candidate:", out)
print(post("/v1/control/daemon/resume"))
out = client.run_lua(
    "print(dfhack.run_command('strangemood', '-force'))")
print("strangemood:", out)
deadline = time.time() + 240
beat = None
while time.time() < deadline:
    for line in (STATE / "events.jsonl").read_text().splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("type") == "strange_mood":
            beat = e
    if beat:
        break
    time.sleep(10)
print("bus strange_mood:", json.dumps(beat))
print(post("/v1/control/daemon/pause"))

if beat:
    from dfagent_harness.day_events import read_day_events
    from dfagent_harness.clock import TICKS_PER_DAY
    tick = beat["tick"]
    day_start = tick - (tick % TICKS_PER_DAY)
    events = read_day_events(STATE / "events.jsonl",
                             beat["year"], day_start)
    print("story_beats:", events["story_beats"])
    print("has_events:", events["has_events"])
