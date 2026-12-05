#!/usr/bin/env python3
"""watch2.py — like watch.py but cross-checks the Dig-job count two
ways each poll: the inline world.jobs scan AND probe_jobs_at.lua
(types=["Dig"], tiles=[box]). Settles whether "0 Dig jobs" is real
or a broken counter, and shows the designation lifecycle on a
known-good down-stair.

Usage:
    /home/mikey/urist/.venv/bin/python watch2.py --box 2,76,50
        --mode down-stair --secs 60 --poll 0.5 --out run-e1.json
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
DIG_JOBS_LUA = """
local c = 0
local arr = {}
local node = df.global.world.jobs.list
local guard = 0
while node ~= nil and guard < 100000 do
  guard = guard + 1
  local j = node.item
  if j ~= nil and tostring(df.job_type[j.job_type]) == 'Dig' then
    c = c + 1
    local w = dfhack.job.getWorker(j)
    arr[#arr + 1] = j.id .. '@' .. j.pos.x .. ',' .. j.pos.y .. ',' .. j.pos.z .. ':w' .. (w and w.id or -1)
  end
  node = node.next
end
print('DIGJOBS ' .. c .. ' ' .. table.concat(arr, ';'))
"""


def dig_jobs_inline(client):
    try:
        out = client.run_lua(DIG_JOBS_LUA)
        for line in str(out).splitlines():
            line = line.strip()
            if line.startswith("DIGJOBS"):
                parts = line.split(" ", 2)
                n = int(parts[1])
                jobs = parts[2].split(";") if len(parts) > 2 and parts[2] else []
                return n, [j for j in jobs if j]
        return -1, [f"unparsed: {str(out)[:200]!r}"]
    except Exception as exc:  # noqa: BLE001
        return -1, [f"error: {exc}"]


def dig_jobs_at(client, box6):
    try:
        p = _run_helper(client, "probe_jobs_at.lua",
                        {"tiles": [[box6[0], box6[1], box6[2]]],
                         "types": ["Dig"]})
        found = p.get("found") or p.get("jobs") or []
        return p, found
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}, []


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
    rec = {"box": list(box6), "mode": args.mode, "polls": []}
    rec["tile_class_before"] = tile_class_at(client, box6[0], box6[1],
                                             box6[2])
    print(f"watch2: paused={get_paused(client)} desig="
          f"{probe_desig(client, box6)} class={rec['tile_class_before']}",
          flush=True)
    res = act(client, "designate_dig", box=list(box6), mode=args.mode)
    print(f"watch2: designate -> ok={res.ok} reason={res.reason}",
          flush=True)
    rec["designate"] = {"ok": res.ok, "reason": res.reason}
    try:
        set_paused(client, False)
        print(f"watch2: unpaused, paused now={get_paused(client)}",
              flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"watch2: unpause FAILED: {exc}", flush=True)
    t0 = time.time()
    while time.time() - t0 < args.secs:
        time.sleep(args.poll)
        el = round(time.time() - t0, 1)
        nj, jobs = dig_jobs_inline(client)
        _raw, found = dig_jobs_at(client, box6)
        entry = {"t": el, "paused": get_paused(client),
                 "desig": probe_desig(client, box6),
                 "dig_inline": nj, "dig_inline_jobs": jobs,
                 "dig_at": found}
        rec["polls"].append(entry)
        print(f"watch2: t+{el}s paused={entry['paused']} "
              f"desig={entry['desig']} inline={nj}{jobs} "
              f"at={found}", flush=True)
        if entry["paused"]:
            try:
                set_paused(client, False)
                print("watch2: re-unpaused", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"watch2: re-unpause failed: {exc}", flush=True)
        # Stop early once carved: designation gone AND tile changed.
        if entry["desig"] == 0:
            cls = tile_class_at(client, box6[0], box6[1], box6[2])
            if cls != rec["tile_class_before"]:
                print(f"watch2: carved (class now {cls}); stopping "
                      f"early", flush=True)
                break
    rec["tile_class_after"] = tile_class_at(client, box6[0], box6[1],
                                            box6[2])
    rec["desig_final"] = probe_desig(client, box6)
    try:
        set_paused(client, True)
        print(f"watch2: re-paused, paused={get_paused(client)}",
              flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"watch2: re-pause FAILED: {exc}", flush=True)
    out = Path(args.out)
    out.write_text(json.dumps(rec, indent=2))
    print(f"watch2: wrote {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
