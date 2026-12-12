#!/usr/bin/env python3
"""VG-21 leg 4: removeJob on claimed job + trade-rollback shape.

A claimed make_bed (worker fetching/working): pause, removeJob,
  scalar diff, window -- does the dwarf abandon or complete?
B BringItemToDepot-shaped job (holder=workshop 7 stand-in for
  depot, Hauled wood log from far away): removeJob only, window
  -- claimed/hauled anyway? (act_trade rollback shape minus its
  depot.jobs erase)
C same shape, rollback candidate erase building.jobs + unlink
  world node (no removeJob): window -- never claimed, item put.
Paused on exit. Usage: probe_vg21d.py OUT.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from probe_vg21 import WS, log, snap, window  # noqa: E402
from probe_vg21b import scalars  # noqa: E402
from probe_vg21c import erase_head  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions  # noqa: E402

CREATE_DEPOT_JOB = r"""
local b = df.building.find(%d)
local item = nil
for _, it in ipairs(df.global.world.items.all) do
  if tostring(df.item_type[it:getType()]) == "WOOD"
     and not it.flags.forbid and not it.flags.in_job
     and it.pos.x > 115 then item = it break end
end
print("item", item.id, item.pos.x, item.pos.y, item.pos.z)
local holder = df.general_ref_building_holderst:new()
holder.building_id = b.id
local job = df.job:new()
job.job_type = df.job_type.BringItemToDepot
job.pos.x = b.centerx
job.pos.y = b.centery
job.pos.z = b.z
job.items:insert('#', {new = true, item = item,
                       role = df.job_item_ref.T_role.Hauled})
b.jobs:insert('#', job)
job.general_refs:insert('#', holder)
dfhack.job.linkIntoWorld(job, true)
print("depot_job", job.id)
""" % WS


def removejob(c, job_id):
    return c.run_lua(r"""
local b = df.building.find(%d)
for i, j in ipairs(b.jobs) do
  if j.id == %d then print("removeJob", dfhack.job.removeJob(j)) end
end
""" % (WS, job_id))


def main():
    out_path = Path(sys.argv[1])
    out = {}
    c = DFHackClient("127.0.0.1", 5001, timeout=60.0)
    try:
        assert actions.get_paused(c) is True
        snap(c, "initial", out)

        # A claimed job removeJob
        r = actions.queue_job(c, WS, "make_bed", count=1)
        bed = (r.detail or {}).get("job_ids", [None])[0]
        out["a_bed"] = bed
        # unpause briefly until claimed, then pause mid-job
        actions.set_paused(c, False)
        import time
        for _ in range(12):
            time.sleep(2.0)
            text = c.run_lua(
                "local b=df.building.find(%d) "
                "for i,j in ipairs(b.jobs) do "
                "local w=dfhack.job.getWorker(j) "
                "print(j.id, w and w.id or -1) end" % WS)
            log(f"A claim poll: {text.strip()}")
            if "\t-1" not in text and str(bed) in text:
                break
        actions.set_paused(c, True)
        snap(c, "a_claimed", out)
        out["a_scalars_before"] = scalars(c, bed)
        out["a_removejob"] = removejob(c, bed)
        log("A removeJob claimed: " + out["a_removejob"].strip())
        out["a_scalars_after"] = scalars(c, bed)
        snap(c, "a_after_removejob", out)
        window(c, out, "a_window", 120, want_job=bed)
        snap(c, "a_final", out)

        # B depot-shape removeJob only
        out["b_create"] = c.run_lua(CREATE_DEPOT_JOB)
        log("B create:\n" + out["b_create"])
        job_b = int(out["b_create"].splitlines()[-1].split()[1])
        out["b_job"] = job_b
        snap(c, "b_queued", out)
        out["b_removejob"] = removejob(c, job_b)
        log("B removeJob: " + out["b_removejob"].strip())
        snap(c, "b_after_removejob", out)
        window(c, out, "b_window", 60, want_job=job_b)
        snap(c, "b_final", out)
        # cleanup B if still listed: erase+unlink
        out["b_cleanup"] = erase_head(c, job_b, unlink_world=True)
        log("B cleanup:\n" + out["b_cleanup"])

        # C depot-shape erase+unlink rollback
        out["c_create"] = c.run_lua(CREATE_DEPOT_JOB)
        log("C create:\n" + out["c_create"])
        job_c = int(out["c_create"].splitlines()[-1].split()[1])
        out["c_job"] = job_c
        snap(c, "c_queued", out)
        out["c_rollback"] = erase_head(c, job_c, unlink_world=True)
        log("C rollback:\n" + out["c_rollback"])
        snap(c, "c_after_rollback", out)
        window(c, out, "c_window", 45, want_job=job_c)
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
