#!/usr/bin/env python3
"""VG-21 leg 5: implemented repair, live (scratch RPC 5001).

Poison workshop 7 exactly like the original: 3 FireCatapult
heads + make_bed behind; blocked window; act_job.lua guard
refuses a 4th siege job; then actions.repair_workshop_jobs
(the shipped code) must remove all 3 and the bed must claim
and complete. Paused on exit. Usage: probe_vg21e.py OUT.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from probe_vg21 import WS, log, snap, window  # noqa: E402
from probe_vg21b import CREATE_HEAD  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions  # noqa: E402


def main():
    out_path = Path(sys.argv[1])
    out = {}
    c = DFHackClient("127.0.0.1", 5001, timeout=60.0)
    try:
        assert actions.get_paused(c) is True
        snap(c, "initial", out)
        # Manufacture, recorded: leg 5 first run self-cleared
        # because migrant Zasit (1714) has SIEGEOPERATE and
        # claimed all three heads. The original fort had no
        # siege operator; disable the labor to restore that
        # condition (the poison condition under test).
        out["disable_siegeoperate"] = c.run_lua(r"""
for _, u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) and u.status.labors.SIEGEOPERATE then
    print("disabling SIEGEOPERATE on", u.id, u.name.first_name)
    u.status.labors.SIEGEOPERATE = false
  end
end
print("done")
""")
        log(out["disable_siegeoperate"].strip())
        heads = []
        for _ in range(3):
            text = c.run_lua(CREATE_HEAD)
            heads.append(int(text.split()[1]))
        out["heads"] = heads
        log(f"poison heads {heads}")
        r = actions.queue_job(c, WS, "make_bed", count=1)
        bed = (r.detail or {}).get("job_ids", [None])[0]
        out["bed"] = bed
        log(f"bed behind {bed} ok={r.ok}")
        snap(c, "poisoned", out)
        window(c, out, "blocked_window", 45, want_job=bed)
        snap(c, "after_blocked", out)

        # Guard: act_job.lua must refuse a siege job here and
        # create nothing.
        try:
            guard = actions._helper_or_fail(
                c, "act_job.lua",
                {"building_id": WS, "job_type": 139,
                 "reaction_name": None, "count": 1,
                 "do_now": False, "product_item_type": None,
                 "product_subtype": None, "job_items": None})
            out["guard"] = {"refused": False, "result": guard}
        except Exception as exc:  # noqa: BLE001
            out["guard"] = {"refused": True, "error": str(exc)}
        log(f"guard: {out['guard']}")
        snap(c, "after_guard", out)

        report = actions.repair_workshop_jobs(c)
        out["repair_report"] = report
        log(f"repair report: {json.dumps(report)}")
        snap(c, "after_repair", out)
        window(c, out, "repair_window", 180, want_job=bed)
        snap(c, "final", out)
        # Second scan: clean, nothing removed.
        out["repair_report_2"] = actions.repair_workshop_jobs(c)
        log(f"repair report 2: {json.dumps(out['repair_report_2'])}")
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
