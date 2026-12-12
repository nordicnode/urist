#!/usr/bin/env python3
"""VG-21 leg 2: exact original shape -- FireCatapult head job.

Probe 1 showed removeJob on an unclaimed CustomReaction workshop
job is a no-op (job claimed + completed normally). Original
VG-21 shape: plain FireCatapult (139) jobs with a BOULDER
job_item at a Mechanics workshop, never claimable there, then
removeJob, then valid jobs behind never dispatched.

Here: FireCatapult head (WOOD job_item, material available, so
material shortage cannot be the blocker) at carpenter #7, valid
make_bed behind it.
  W1 no removeJob yet: does the bed dispatch past the head?
  removeJob(head); dump structure.
  W2: does the bed dispatch now?
  Repair: erase head from building.jobs only.
  W3: does the bed dispatch now?
Paused on exit. Usage: probe_vg21b.py OUT.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from probe_vg21 import WS, log, snap, window  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions  # noqa: E402

CREATE_HEAD = r"""
local b = df.building.find(%d)
local job = df.job:new()
job.job_type = df.job_type.FireCatapult
job.pos.x = b.centerx
job.pos.y = b.centery
job.pos.z = b.z
local ji = df.job_item:new()
ji.item_type = df.item_type.WOOD
ji.item_subtype = -1
ji.mat_type = -1
ji.mat_index = -1
ji.quantity = 1
job.job_items:insert('#', ji)
local ref = df.general_ref_building_holderst:new()
ref.building_id = b.id
job.general_refs:insert('#', ref)
dfhack.job.linkIntoWorld(job, true)
b.jobs:insert('#', job)
print("head_job", job.id, tostring(df.job_type[job.job_type]))
""" % WS


def scalars(c, job_id):
    return c.run_lua(r"""
local b = df.building.find(%d)
local found = false
for i, j in ipairs(b.jobs) do
  if j.id == %d then
    found = true
    for k, v in pairs(j) do print("FIELD", tostring(k), tostring(v)) end
    for k, v in pairs(j.flags) do print("FLAG", tostring(k), tostring(v)) end
  end
end
print("in_building_jobs", found)
local node = df.global.world.jobs.list
local inworld = false
while node ~= nil do
  if node.item ~= nil and node.item.id == %d then inworld = true end
  node = node.next
end
print("in_world_list", inworld)
""" % (WS, job_id, job_id))


def main():
    out_path = Path(sys.argv[1])
    out = {}
    c = DFHackClient("127.0.0.1", 5001, timeout=60.0)
    try:
        assert actions.get_paused(c) is True
        snap(c, "initial", out)
        out["create_head"] = c.run_lua(CREATE_HEAD)
        log(out["create_head"].strip())
        head = int(out["create_head"].split()[1])
        out["head_job"] = head
        r = actions.queue_job(c, WS, "make_bed", count=1)
        log(f"behind make_bed ok={r.ok} {r.reason} {r.detail}")
        bed = (r.detail or {}).get("job_ids", [None])[0]
        out["bed_job"] = bed
        snap(c, "head_and_bed_queued", out)
        out["head_scalars_before"] = scalars(c, head)
        log("head scalars before removeJob:\n"
            + out["head_scalars_before"])

        window(c, out, "w1_head_no_remove", 90, want_job=bed)
        snap(c, "after_w1", out)

        out["removejob_result"] = c.run_lua(r"""
local b = df.building.find(%d)
for i, j in ipairs(b.jobs) do
  if j.id == %d then print("removeJob returned", dfhack.job.removeJob(j)) end
end
""" % (WS, head))
        log(out["removejob_result"].strip())
        snap(c, "after_removejob", out)
        out["head_scalars_after"] = scalars(c, head)
        log("head scalars after removeJob:\n"
            + out["head_scalars_after"])

        window(c, out, "w2_after_removejob", 90, want_job=bed)
        snap(c, "after_w2", out)

        # Repair candidate: erase head entry from building.jobs
        # only (struct not deleted, world list untouched).
        out["repair_erase_building"] = c.run_lua(r"""
local b = df.building.find(%d)
for i = #b.jobs - 1, 0, -1 do
  if b.jobs[i].id == %d then
    print("erasing building.jobs idx", i, "job", b.jobs[i].id)
    b.jobs:erase(i)
  end
end
print("building_jobs_now", #b.jobs)
""" % (WS, head))
        log(out["repair_erase_building"].strip())
        snap(c, "after_repair_erase", out)
        out["head_scalars_after_repair"] = scalars(c, head)
        log("head scalars after repair:\n"
            + out["head_scalars_after_repair"])

        window(c, out, "w3_after_repair", 180, want_job=bed)
        snap(c, "final", out)
    finally:
        try:
            actions.set_paused(c, True)
            out["paused_on_exit"] = actions.get_paused(c)
        except Exception as exc:  # noqa: BLE001
            out["paused_on_exit"] = f"ERROR {exc}"
        out_path.write_text(json.dumps(out, indent=2, default=str))
        log(f"wrote {out_path}; paused={out['paused_on_exit']}")
        c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
