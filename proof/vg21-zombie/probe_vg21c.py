#!/usr/bin/env python3
"""VG-21 leg 3 discriminators (scratch RPC 5001, paused on exit).

A removeJob immediate scalar diff (paused, zero ticks) on a
  fresh FireCatapult head; then full cancel candidate: erase
  building.jobs entry + unlink world-list node (struct NOT
  deleted); bed behind must dispatch; head absent both lists.
B suspended valid head (make_chair suspended) + bed behind:
  does dispatch skip a suspended head?
C mismatched plain head ConstructMechanisms(141, WOOD item)
  at Carpenters + bed behind: blocked? erase head -> dispatch.
D bare CustomReaction head (MAKE WOODEN CHAIR, no job_items)
  + bed behind: blocked? erase head -> dispatch.
Usage: probe_vg21c.py OUT.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from probe_vg21 import WS, log, snap, window  # noqa: E402
from probe_vg21b import CREATE_HEAD, scalars  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions  # noqa: E402


def create_plain(c, job_type_name, item_type="WOOD", job_items=1,
                 reaction=None):
    return c.run_lua(r"""
local b = df.building.find(%d)
local job = df.job:new()
job.job_type = df.job_type.%s
job.pos.x = b.centerx
job.pos.y = b.centery
job.pos.z = b.z
%s
for n = 1, %d do
  local ji = df.job_item:new()
  ji.item_type = df.item_type.%s
  ji.item_subtype = -1
  ji.mat_type = -1
  ji.mat_index = -1
  ji.quantity = 1
  job.job_items:insert('#', ji)
end
local ref = df.general_ref_building_holderst:new()
ref.building_id = b.id
job.general_refs:insert('#', ref)
dfhack.job.linkIntoWorld(job, true)
b.jobs:insert('#', job)
print("head_job", job.id, tostring(df.job_type[job.job_type]))
""" % (WS, job_type_name,
       f'job.reaction_name = "{reaction}"' if reaction else "",
       job_items, item_type))


def erase_head(c, job_id, unlink_world=False):
    return c.run_lua(r"""
local b = df.building.find(%d)
for i = #b.jobs - 1, 0, -1 do
  if b.jobs[i].id == %d then
    print("erase building.jobs idx", i)
    b.jobs:erase(i)
  end
end
%s
print("building_jobs_now", #b.jobs)
""" % (WS, job_id, r"""
local node = df.global.world.jobs.list
while node ~= nil do
  if node.item ~= nil and node.item.id == %d then
    print("unlink world node prev", tostring(node.prev),
          "next", tostring(node.next))
    if node.prev ~= nil then node.prev.next = node.next end
    if node.next ~= nil then node.next.prev = node.prev end
    break
  end
  node = node.next
end
""" % job_id if unlink_world else ""))


def queue_bed(c, out, label):
    r = actions.queue_job(c, WS, "make_bed", count=1)
    log(f"{label} make_bed ok={r.ok} {r.reason}")
    bed = (r.detail or {}).get("job_ids", [None])[0]
    out[label + "_bed"] = bed
    return bed


def main():
    out_path = Path(sys.argv[1])
    out = {}
    c = DFHackClient("127.0.0.1", 5001, timeout=60.0)
    try:
        assert actions.get_paused(c) is True
        snap(c, "initial", out)

        # A: immediate removeJob diff + full cancel candidate
        out["a_create"] = c.run_lua(CREATE_HEAD)
        head = int(out["a_create"].split()[1])
        out["a_head"] = head
        bed = queue_bed(c, out, "a")
        out["a_scalars_before"] = scalars(c, head)
        out["a_removejob"] = c.run_lua(r"""
local b = df.building.find(%d)
for i, j in ipairs(b.jobs) do
  if j.id == %d then print("removeJob", dfhack.job.removeJob(j)) end
end
""" % (WS, head))
        out["a_scalars_after"] = scalars(c, head)
        log("A removeJob immediate:\n" + out["a_removejob"]
            + "before posting etc:\n"
            + "\n".join(ln for ln in
                        out["a_scalars_before"].splitlines()
                        if "posting" in ln or "expire" in ln)
            + "\nafter:\n"
            + "\n".join(ln for ln in
                        out["a_scalars_after"].splitlines()
                        if "posting" in ln or "expire" in ln))
        snap(c, "a_after_removejob", out)
        out["a_full_cancel"] = erase_head(c, head, unlink_world=True)
        log("A full cancel:\n" + out["a_full_cancel"])
        snap(c, "a_after_full_cancel", out)
        out["a_head_scalars_final"] = scalars(c, head)
        log("A head final:\n" + out["a_head_scalars_final"])
        window(c, out, "a_window", 180, want_job=bed)

        # B: suspended valid head
        r = actions.queue_job(c, WS, "make_chair", count=1)
        chair = (r.detail or {}).get("job_ids", [None])[0]
        out["b_chair"] = chair
        log(f"B chair {chair} ok={r.ok}")
        sr = actions.suspend_job(c, chair)
        log(f"B suspend ok={sr.ok} {sr.reason}")
        out["b_suspend"] = {"ok": sr.ok, "reason": sr.reason}
        bed = queue_bed(c, out, "b")
        snap(c, "b_queued", out)
        window(c, out, "b_window_suspended_head", 120, want_job=bed)
        snap(c, "b_after_window", out)
        # cleanup: resume chair so it completes, window
        rr = actions.resume_job(c, chair)
        log(f"B resume ok={rr.ok} {rr.reason}")
        out["b_resume"] = {"ok": rr.ok, "reason": rr.reason}
        window(c, out, "b_window_resumed", 180, want_job=chair)
        snap(c, "b_final", out)

        # C: mismatched plain ConstructMechanisms at Carpenters
        out["c_create"] = create_plain(c, "ConstructMechanisms")
        head = int(out["c_create"].split()[1])
        out["c_head"] = head
        bed = queue_bed(c, out, "c")
        snap(c, "c_queued", out)
        window(c, out, "c_window_blocked", 45, want_job=bed)
        out["c_erase"] = erase_head(c, head)
        log("C erase:\n" + out["c_erase"])
        window(c, out, "c_window_repair", 180, want_job=bed)
        snap(c, "c_final", out)

        # D: bare CustomReaction head, no job_items
        out["d_create"] = create_plain(
            c, "CustomReaction", job_items=0,
            reaction="MAKE WOODEN CHAIR")
        head = int(out["d_create"].split()[1])
        out["d_head"] = head
        bed = queue_bed(c, out, "d")
        snap(c, "d_queued", out)
        window(c, out, "d_window_blocked", 45, want_job=bed)
        out["d_erase"] = erase_head(c, head)
        log("D erase:\n" + out["d_erase"])
        window(c, out, "d_window_repair", 180, want_job=bed)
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
