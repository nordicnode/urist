#!/usr/bin/env python3
"""watch.py — fine-grained vanish watch for one dig box on the scratch
fort (RPC 5040, NO daemon running): designate via act(), then poll
every N seconds: designation count (probe_dig), Dig jobs in
world.jobs (all of them, with pos + worker), new announcements, and
the game tick. Answers: never-created vs created-then-removed,
and whether a cancel announcement exists.

Usage:
    /home/mikey/urist/.venv/bin/python watch.py --box 3,95,50 --mode dig
        [--secs 90] [--poll 2] [--paused] [--out run-a.json]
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


def dig_jobs(client):
    try:
        out = client.run_lua(DIG_JOBS_LUA)
        txt = str(out)
        for line in txt.splitlines():
            line = line.strip()
            if line.startswith("DIGJOBS"):
                parts = line.split(" ", 2)
                n = int(parts[1])
                jobs = parts[2].split(";") if len(parts) > 2 and parts[2] else []
                return n, [j for j in jobs if j]
        return -1, [f"unparsed: {txt[:200]!r}"]
    except Exception as exc:  # noqa: BLE001
        return -1, [f"error: {exc}"]


def tick(client):
    try:
        out = client.run_lua("print(df.global.world.frame_counter)")
        for line in str(out).strip().splitlines():
            line = line.strip()
            if line.lstrip("-").isdigit():
                return int(line)
        return f"unparsed: {out!r}"[:120]
    except Exception as exc:  # noqa: BLE001
        return f"error: {exc}"


def probe_desig(client, box6):
    try:
        p = _run_helper(client, "probe_dig.lua",
                        {"x0": box6[0], "y0": box6[1], "z0": box6[2],
                         "x1": box6[3], "y1": box6[4], "z1": box6[5]})
        return p.get("dig_total")
    except Exception as exc:  # noqa: BLE001
        return f"error: {exc}"


def new_reports(client, seen_max):
    """Reports with id > seen_max; returns (list, new_max)."""
    try:
        rep = _run_helper(client, "reports.lua", {})
        reports = (rep.get("reports") or {}).get("reports") or []
        new = [r for r in reports
               if isinstance(r, dict) and isinstance(r.get("id"), int)
               and r["id"] > seen_max]
        mx = seen_max
        for r in reports:
            if isinstance(r, dict) and isinstance(r.get("id"), int):
                mx = max(mx, r["id"])
        return ([{"id": r.get("id"), "text": (r.get("text") or "")[:200],
                  "type": r.get("announcement_type")}
                 for r in new], mx)
    except Exception as exc:  # noqa: BLE001
        return [{"error": str(exc)}], seen_max


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--box", required=True,
                    help="x,y,z single tile (or x0,y0,z0,x1,y1,z1)")
    ap.add_argument("--mode", default="dig")
    ap.add_argument("--secs", type=int, default=90)
    ap.add_argument("--poll", type=float, default=2.0)
    ap.add_argument("--paused", action="store_true",
                    help="keep the game paused for the whole watch")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    vals = [int(v) for v in args.box.split(",")]
    box6 = tuple(vals) if len(vals) == 6 else (vals[0], vals[1], vals[2],
                                               vals[0], vals[1], vals[2])
    client = DFHackClient("127.0.0.1", PORT, timeout=30.0)
    client.connect()
    rec = {"box": list(box6), "mode": args.mode,
           "paused_run": args.paused, "polls": []}
    cls_before = tile_class_at(client, box6[0], box6[1], box6[2])
    rec["tile_class_before"] = cls_before
    base_reports, seen_max = new_reports(client, -1)
    rec["baseline_report_max_id"] = seen_max
    print(f"watch: paused={get_paused(client)} tick={tick(client)} "
          f"desig={probe_desig(client, box6)} class={cls_before}",
          flush=True)
    res = act(client, "designate_dig", box=list(box6), mode=args.mode)
    print(f"watch: designate -> ok={res.ok} reason={res.reason}",
          flush=True)
    rec["designate"] = {"ok": res.ok, "reason": res.reason}
    print(f"watch: desig after designate={probe_desig(client, box6)}",
          flush=True)
    if not args.paused:
        try:
            set_paused(client, False)
            print(f"watch: unpaused, paused now={get_paused(client)}",
                  flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"watch: unpause FAILED: {exc}", flush=True)
            rec["unpause_failed"] = str(exc)
    t0 = time.time()
    while time.time() - t0 < args.secs:
        time.sleep(args.poll)
        el = round(time.time() - t0, 1)
        nj, jobs = dig_jobs(client)
        new, seen_max = new_reports(client, seen_max)
        entry = {"t": el, "paused": get_paused(client),
                 "tick": tick(client),
                 "desig": probe_desig(client, box6),
                 "dig_jobs_total": nj, "dig_jobs": jobs,
                 "new_reports": new}
        rec["polls"].append(entry)
        print(f"watch: t+{el}s paused={entry['paused']} "
              f"tick={entry['tick']} desig={entry['desig']} "
              f"digjobs={nj} {jobs} new_reports={new}", flush=True)
        if not args.paused and entry["paused"]:
            try:
                set_paused(client, False)
                print("watch: pause_guard re-paused; unpaused again",
                      flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"watch: re-unpause failed: {exc}", flush=True)
    rec["tile_class_after"] = tile_class_at(client, box6[0], box6[1],
                                            box6[2])
    rec["desig_final"] = probe_desig(client, box6)
    try:
        set_paused(client, True)
        print(f"watch: re-paused, paused={get_paused(client)}",
              flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"watch: re-pause FAILED: {exc}", flush=True)
    out = Path(args.out)
    out.write_text(json.dumps(rec, indent=2))
    print(f"watch: wrote {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
