#!/usr/bin/env python3
"""Leg C: a genuinely new death still surfaces.

Scratch-only staging: set citizen 5413's blood_count to 0 via
DFHack Lua (diagnostic surgery on the scratch fort, same class
as prior tracks' strangemood staging), unpause, and let the
game kill her by blood loss. The real watcher UNIT_DEATH must
drain, journal exactly once, and render in the snapshot
Events section — while the phantom 10280 still does not.
"""
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path("/home/hatch/workspace/urist-event-replay")
sys.path.insert(0, str(ROOT / "src"))
from dfhack_rpc import DFHackClient  # noqa: E402

SCRATCH = ROOT / "scratch/event-replay-contamination"
STATE = SCRATCH / "state"
JOURNAL = STATE / "events.jsonl"
UID = 5413


def deaths(uid):
    out = []
    for line in JOURNAL.read_text().splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "unit_death" and \
                (e.get("data") or {}).get("unit_id") == uid:
            out.append(e)
    return out


def snapshot_text():
    token = (STATE / "token").read_text().strip()
    req = urllib.request.Request(
        "http://127.0.0.1:8810/v1/snapshot",
        headers={"Authorization": f"Bearer {token}"})
    for _ in range(60):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read()).get("text", "")
        except urllib.error.HTTPError as exc:
            if exc.code != 503:
                raise
            time.sleep(5)
        except urllib.error.URLError:
            time.sleep(5)
    raise RuntimeError("snapshot stayed 503")


client = DFHackClient(port=5026, timeout=30)
client.connect()
print(client.run_lua(
    f"for _,u in ipairs(df.global.world.units.active) do "
    f"if u.id == {UID} then u.body.blood_count = 0 "
    f"print('blood set', u.id, u.body.blood_count) end end"))
print(client.run_lua(
    "df.global.pause_state = false print('unpaused', "
    "df.global.cur_year_tick)"))
deadline = time.time() + 240
found = []
while time.time() < deadline:
    found = deaths(UID)
    if found:
        break
    time.sleep(3)
print(client.run_lua(
    "df.global.pause_state = true print('repaused', "
    "df.global.cur_year_tick)"))
time.sleep(8)  # poller drain + snapshot cache refresh
text = snapshot_text()
events = [ln for ln in text.splitlines()
          if "unit_death" in ln or "Events" in ln]
result = {
    "genuine_death_rows": len(found),
    "genuine_death": found[0] if found else None,
    "phantom_rows": len(deaths(10280)),
    "snapshot_event_lines": events,
    "snapshot_shows_genuine": str(UID) in text,
    "snapshot_shows_phantom": "10280" in text,
}
result["passed"] = (len(found) == 1
                    and result["phantom_rows"] == 1
                    and result["snapshot_shows_genuine"]
                    and not result["snapshot_shows_phantom"])
(ROOT / "proof/event-replay-contamination/results-c.json"
 ).write_text(json.dumps(result, indent=2, default=str))
print(json.dumps(result, indent=2, default=str))
sys.exit(0 if result["passed"] else 1)
