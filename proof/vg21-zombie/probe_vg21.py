#!/usr/bin/env python3
"""VG-21 workshop removeJob zombie mechanism (scratch only, RPC 5001).

A/B/A on the clean-base carpenter's workshop #7 (carpenter Lor
5410, CARPENTER, idle; wood logs on the workshop tile):
  A1 baseline: queue make_bed, unpause, expect claim/completion.
  B  poison: queue make_chair (Z), dfhack.job.removeJob(Z) while
     paused, queue make_door (A) behind it, unpause a window,
     expect A never claimed. Dump Z vs A structure before/after.
  A2 repair: erase zombie entries (in building.jobs but not in
     world.jobs.list) from building.jobs only -- struct NOT
     deleted -- unpause, expect A claimed/completed.
Game paused on exit whatever happens. Usage: probe_vg21.py OUT.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions  # noqa: E402

WS = 7
CARPENTER = 5410

SNAP_LUA = r"""
local b = df.building.find(%d)
print("tick", df.global.cur_year_tick, "paused", df.global.pause_state)
local world = {}
local node = df.global.world.jobs.list
local guard = 0
while node ~= nil and guard < 100000 do
  guard = guard + 1
  if node.item ~= nil then world[node.item.id] = true end
  node = node.next
end
local function dumpjob(tag, idx, j)
  local flags = {}
  for k, v in pairs(j.flags) do if v then flags[#flags+1] = tostring(k) end end
  table.sort(flags)
  local refs = {}
  for _, r in ipairs(j.general_refs) do
    refs[#refs+1] = tostring(df.general_ref_type[r:getType()])
  end
  local holder = dfhack.job.getHolder(j)
  local worker = dfhack.job.getWorker(j)
  print(tag, idx, j.id, tostring(df.job_type[j.job_type]),
        tostring(j.reaction_name), "in_world", world[j.id] == true,
        "flags", table.concat(flags, ","),
        "refs", table.concat(refs, ","),
        "holder", holder and holder.id or -1,
        "worker", worker and worker.id or -1,
        "job_items", #j.job_items, "items", #j.items,
        "completion_timer", j.completion_timer)
end
print("building_jobs", #b.jobs)
for i, j in ipairs(b.jobs) do dumpjob("BJOB", i, j) end
for _, u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) then
    print("CIT", u.id, u.name.first_name,
          u.job.current_job and u.job.current_job.id or -1,
          u.job.current_job and
            tostring(df.job_type[u.job.current_job.job_type]) or "-")
  end
end
local beds, doors, chairs = 0, 0, 0
for _, it in ipairs(df.global.world.items.all) do
  local t = tostring(df.item_type[it:getType()])
  if t == "BED" then beds = beds + 1
  elseif t == "DOOR" then doors = doors + 1
  elseif t == "CHAIR" then chairs = chairs + 1 end
end
print("ITEMS bed", beds, "door", doors, "chair", chairs)
""" % WS


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def snap(c, label, out):
    text = c.run_lua(SNAP_LUA)
    out[label] = text
    log(f"--- {label} ---\n{text.strip()}")
    return text


def parse_bjobs(text):
    jobs = []
    for line in text.splitlines():
        parts = line.split("\t")
        if parts and parts[0] == "BJOB":
            jobs.append({"idx": int(parts[1]), "id": int(parts[2]),
                         "type": parts[3], "reaction": parts[4],
                         "raw": line})
    return jobs


def tick_of(text):
    for line in text.splitlines():
        p = line.split("\t")
        if p and p[0] == "tick":
            return int(p[1])
    return None


def window(c, out, label, seconds, want_job=None, want_item=None):
    """Unpause, poll snapshots, pause. Stop early when want_job is
    claimed/gone from building list or want_item count rises."""
    base = snap(c, label + "_before", out)
    base_tick = tick_of(base)
    log(f"{label}: unpausing up to {seconds}s (tick {base_tick})")
    actions.set_paused(c, False)
    t0 = time.monotonic()
    polls = []
    try:
        while time.monotonic() - t0 < seconds:
            time.sleep(5.0)
            # announcement auto-pause: re-unpause
            if actions.get_paused(c):
                log(f"{label}: auto-paused, re-unpausing")
                actions.set_paused(c, False)
            text = c.run_lua(SNAP_LUA)
            polls.append(text)
            jobs = parse_bjobs(text)
            ids = [j["id"] for j in jobs]
            claimed = [ln for ln in text.splitlines()
                       if f"\tworker\t{CARPENTER}" in ln
                       or f"worker\t{CARPENTER}" in ln]
            cit = [ln for ln in text.splitlines()
                   if ln.startswith(f"CIT\t{CARPENTER}\t")]
            log(f"{label} +{time.monotonic()-t0:.0f}s tick "
                f"{tick_of(text)} bjobs={ids} carpenter={cit} "
                f"claimed_lines={claimed}")
            if want_job is not None and want_job not in ids:
                log(f"{label}: job {want_job} left building list")
                break
            if claimed and want_job is not None:
                # claimed: keep going a bit for completion, but
                # record first claim
                if "first_claim_s" not in out.setdefault(label, {}):
                    out[label]["first_claim_s"] = round(
                        time.monotonic() - t0, 1)
                    out[label]["first_claim_tick"] = tick_of(text)
    finally:
        actions.set_paused(c, True)
    end = snap(c, label + "_after", out)
    out[label] = {**out.get(label, {}),
                  "seconds": round(time.monotonic() - t0, 1),
                  "tick_before": base_tick,
                  "tick_after": tick_of(end),
                  "polls": len(polls)}
    return end


def main():
    out_path = Path(sys.argv[1])
    out = {}
    c = DFHackClient("127.0.0.1", 5001, timeout=60.0)
    try:
        assert actions.get_paused(c) is True
        snap(c, "initial", out)

        # A1 baseline dispatch
        r = actions.queue_job(c, WS, "make_bed", count=1)
        log(f"baseline queue make_bed: ok={r.ok} {r.reason} {r.detail}")
        out["baseline_queue"] = {"ok": r.ok, "reason": r.reason,
                                 "detail": r.detail}
        bed_job = (r.detail or {}).get("job_ids", [None])[0]
        snap(c, "baseline_queued", out)
        window(c, out, "baseline_window", 240, want_job=bed_job)

        # B poison
        r = actions.queue_job(c, WS, "make_chair", count=1)
        log(f"zombie queue make_chair: ok={r.ok} {r.reason} {r.detail}")
        z = (r.detail or {}).get("job_ids", [None])[0]
        out["zombie_job"] = z
        snap(c, "zombie_queued", out)
        # full scalar dump of Z before removal
        out["zombie_scalars_before"] = c.run_lua(r"""
local b = df.building.find(%d)
for i, j in ipairs(b.jobs) do
  if j.id == %d then
    for k, v in pairs(j) do print("FIELD", tostring(k), tostring(v)) end
    for k, v in pairs(j.flags) do print("FLAG", tostring(k), tostring(v)) end
  end
end
""" % (WS, z))
        log("zombie scalars before:\n" + out["zombie_scalars_before"])
        out["removejob_result"] = c.run_lua(r"""
local b = df.building.find(%d)
for i, j in ipairs(b.jobs) do
  if j.id == %d then
    print("removeJob returned", dfhack.job.removeJob(j))
  end
end
""" % (WS, z))
        log("removeJob: " + out["removejob_result"].strip())
        snap(c, "after_removejob", out)
        out["zombie_scalars_after"] = c.run_lua(r"""
local b = df.building.find(%d)
local found = false
for i, j in ipairs(b.jobs) do
  if j.id == %d then
    found = true
    for k, v in pairs(j) do print("FIELD", tostring(k), tostring(v)) end
    for k, v in pairs(j.flags) do print("FLAG", tostring(k), tostring(v)) end
  end
end
print("zombie_still_in_building_jobs", found)
""" % (WS, z))
        log("zombie scalars after:\n" + out["zombie_scalars_after"])

        r = actions.queue_job(c, WS, "make_door", count=1)
        log(f"behind queue make_door: ok={r.ok} {r.reason} {r.detail}")
        a = (r.detail or {}).get("job_ids", [None])[0]
        out["behind_job"] = a
        snap(c, "poisoned_queued", out)
        window(c, out, "poison_window", 120, want_job=a)

        # A2 repair candidate: erase building.jobs entries whose
        # job is not in world.jobs.list (struct not deleted)
        out["repair_result"] = c.run_lua(r"""
local world = {}
local node = df.global.world.jobs.list
local guard = 0
while node ~= nil and guard < 100000 do
  guard = guard + 1
  if node.item ~= nil then world[node.item.id] = true end
  node = node.next
end
for _, b in ipairs(df.global.world.buildings.all) do
  local ok, nj = pcall(function() return #b.jobs end)
  if ok and nj then
    for i = #b.jobs - 1, 0, -1 do
      local j = b.jobs[i]
      if j ~= nil and not world[j.id] then
        print("ERASE building", b.id, "idx", i, "job", j.id,
              tostring(df.job_type[j.job_type]),
              tostring(j.reaction_name))
        b.jobs:erase(i)
      end
    end
  end
end
print("repair done")
""")
        log("repair:\n" + out["repair_result"])
        snap(c, "after_repair", out)
        window(c, out, "repair_window", 240, want_job=a)
        snap(c, "final", out)
    finally:
        try:
            actions.set_paused(c, True)
            out["paused_on_exit"] = actions.get_paused(c)
        except Exception as exc:  # noqa: BLE001
            out["paused_on_exit"] = f"ERROR {exc}"
        out_path.write_text(json.dumps(out, indent=2, default=str))
        log(f"wrote {out_path}; paused_on_exit={out['paused_on_exit']}")
        c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
