#!/usr/bin/env python3
"""watch3.py — definitive job watch: every poll lists ALL jobs in
world.jobs whose pos is the box tile (any type, with worker) plus
the global counts of the mining job types, alongside the
designation, tick, and tile class. Settles "no job of any type"
for the vanishing dig.

Usage:
    /home/mikey/urist/.venv/bin/python watch3.py --box 3,95,50
        --mode dig --secs 30 --poll 0.5 --out run-e2.json
"""
import argparse
import json
import sys
import time
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness.actions import (  # noqa: E402
    act, _run_helper, get_paused, set_paused)
from dfagent_harness.digging import tile_class_at  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

PORT = 5040
ALL_TYPES = ["Dig", "CarveDownwardStaircase", "CarveUpwardStaircase",
             "CarveUpDownStaircase", "CarveRamp"]


def probe_desig(client, box6):
    try:
        p = _run_helper(client, "probe_dig.lua",
                        {"x0": box6[0], "y0": box6[1], "z0": box6[2],
                         "x1": box6[3], "y1": box6[4], "z1": box6[5]})
        return p.get("dig_total")
    except Exception as exc:  # noqa: BLE001
        return f"error: {exc}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--box", required=True)
    ap.add_argument("--mode", default="dig")
    ap.add_argument("--secs", type=int, default=60)
    ap.add_argument("--poll", type=float, default=0.5)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    vals = [int(v) for v in args.box.split(",")]
    box6 = tuple(vals) if len(vals) == 6 else (vals[0], vals[1], vals[2],
                                               vals[0], vals[1], vals[2])
    client = DFHackClient("127.0.0.1", PORT, timeout=30.0)
    client.connect()
    # The job scan runs inline via run_lua (no new committed lua).
    rec = {"box": list(box6), "mode": args.mode, "polls": []}
    rec["tile_class_before"] = tile_class_at(client, box6[0], box6[1],
                                             box6[2])
    print(f"watch3: paused={get_paused(client)} desig="
          f"{probe_desig(client, box6)} class={rec['tile_class_before']}",
          flush=True)
    res = act(client, "designate_dig", box=list(box6), mode=args.mode)
    print(f"watch3: designate -> ok={res.ok} reason={res.reason}",
          flush=True)
    rec["designate"] = {"ok": res.ok, "reason": res.reason}
    try:
        set_paused(client, False)
        print(f"watch3: unpaused, paused now={get_paused(client)}",
              flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"watch3: unpause FAILED: {exc}", flush=True)
    lua = ("local bx,by,bz=%d,%d,%d\n" % box6[:3]) + """
local at = {}
local counts = {}
local node = df.global.world.jobs.list
local guard = 0
while node ~= nil and guard < 100000 do
  guard = guard + 1
  local j = node.item
  if j ~= nil then
    local t = tostring(df.job_type[j.job_type])
    counts[t] = (counts[t] or 0) + 1
    if j.pos.x == bx and j.pos.y == by and j.pos.z == bz then
      local w = dfhack.job.getWorker(j)
      at[#at + 1] = j.id .. ':' .. t .. ':w' .. (w and w.id or -1)
    end
  end
  node = node.next
end
local mining = 0
for _, t in ipairs({'Dig','CarveDownwardStaircase','CarveUpwardStaircase','CarveUpDownStaircase','CarveRamp'}) do mining = mining + (counts[t] or 0) end
print('JOBSBOX mining=' .. mining .. ' dig=' .. (counts['Dig'] or 0) .. ' at=[' .. table.concat(at, ';') .. ']')
"""
    t0 = time.time()
    while time.time() - t0 < args.secs:
        time.sleep(args.poll)
        el = round(time.time() - t0, 1)
        jb = "?"
        try:
            out = client.run_lua(lua)
            for line in str(out).splitlines():
                if "JOBSBOX" in line:
                    jb = line.strip()
                    break
        except Exception as exc:  # noqa: BLE001
            jb = f"error: {exc}"
        entry = {"t": el, "paused": get_paused(client),
                 "desig": probe_desig(client, box6), "jobs": jb}
        rec["polls"].append(entry)
        print(f"watch3: t+{el}s paused={entry['paused']} "
              f"desig={entry['desig']} {jb}", flush=True)
        if entry["paused"]:
            try:
                set_paused(client, False)
            except Exception as exc:  # noqa: BLE001
                print(f"watch3: re-unpause failed: {exc}", flush=True)
        if entry["desig"] == 0:
            cls = tile_class_at(client, box6[0], box6[1], box6[2])
            if cls != rec["tile_class_before"]:
                print(f"watch3: carved (class now {cls}); stopping "
                      f"early", flush=True)
                break
    rec["tile_class_after"] = tile_class_at(client, box6[0], box6[1],
                                            box6[2])
    rec["desig_final"] = probe_desig(client, box6)
    try:
        set_paused(client, True)
        print(f"watch3: re-paused, paused={get_paused(client)}",
              flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"watch3: re-pause FAILED: {exc}", flush=True)
    out = Path(args.out)
    out.write_text(json.dumps(rec, indent=2))
    print(f"watch3: wrote {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
