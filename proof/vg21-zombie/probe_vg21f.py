#!/usr/bin/env python3
"""VG-21 leg 6: daemon startup scan heals poison (scratch).

Poison workshop 7 (1 FireCatapult head + bed behind, game
paused), restart the scratch daemon on the new code, verify
the startup scan removed the head (building list + journal
workshop_jobs_repaired), then bed dispatches. The daemon
restart itself is done by the operator shell between the two
phases of this script via --phase poison|verify; stack record
updated by the operator. Paused on exit.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from probe_vg21 import WS, log, snap, window  # noqa: E402
from probe_vg21b import CREATE_HEAD  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions  # noqa: E402

STATE = Path("/home/hatch/workspace/df-agent-harness"
             "/scratch/vg21-zombie/state")


def main():
    phase = sys.argv[1]
    out_path = Path(sys.argv[2])
    out = {"phase": phase}
    c = DFHackClient("127.0.0.1", 5001, timeout=60.0)
    try:
        assert actions.get_paused(c) is True
        if phase == "poison":
            text = c.run_lua(CREATE_HEAD)
            out["head"] = int(text.split()[1])
            r = actions.queue_job(c, WS, "make_bed", count=1)
            out["bed"] = (r.detail or {}).get("job_ids", [None])[0]
            log(f"poisoned head {out['head']} bed {out['bed']}")
            snap(c, "poisoned", out)
        else:
            snap(c, "after_daemon_restart", out)
            db = sqlite3.connect(f"file:{STATE}/journal.db?mode=ro",
                                 uri=True)
            rows = db.execute(
                "SELECT id, tick, kind, detail FROM daemon_events "
                "WHERE kind LIKE 'workshop%' ORDER BY id").fetchall()
            out["journal_workshop_rows"] = rows
            log(f"journal workshop rows: {rows}")
            # bed is the only remaining building job
            text = c.run_lua(
                "local b=df.building.find(%d) "
                "for i,j in ipairs(b.jobs) do print(j.id) end" % WS)
            ids = [int(x) for x in text.split()]
            out["remaining_bjobs"] = ids
            log(f"remaining bjobs {ids}")
            if ids:
                window(c, out, "dispatch_window", 180,
                       want_job=ids[0])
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
