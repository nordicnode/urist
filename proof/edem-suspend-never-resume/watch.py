#!/usr/bin/env python3
"""Watch the edem scratch fort: max hunger + suspendable long jobs.

Polls dfh-observe (read-only) every 120 s and appends one JSON line
per poll to watch.jsonl in this dir. Run in background:
  nohup .venv/bin/python proof/edem-suspend-never-resume/watch.py &
"""
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
OUT = HERE / "watch.jsonl"
VENV = "/home/mikey/urist/.venv/bin/python"


def poll():
    out = subprocess.run(
        [VENV, str(WORKTREE / "scripts" / "dfh-observe.py"),
         "--port", "5014", "--section", "units,jobs,status",
         "--format", "json"],
        capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        return {"error": out.stderr.strip()[:200]}
    s = json.loads(out.stdout)
    citizens = (s.get("units") or {}).get("citizens") or []
    best = None
    for c in citizens:
        ctr = c.get("counters") or {}
        h = ctr.get("hunger")
        if isinstance(h, int) and (best is None or h > best["hunger"]):
            job = c.get("job") or {}
            best = {"name": c.get("name"), "id": c.get("id"),
                    "hunger": h, "thirst": ctr.get("thirst"),
                    "job": job.get("type"), "job_id": job.get("id"),
                    "idle": c.get("idle")}
    susp = [{"id": j.get("id"), "type": j.get("type")}
            for j in (s.get("jobs") or {}).get("list") or []
            if j.get("suspend")]
    return {"tick": (s.get("status") or {}).get("year_tick"),
            "paused": (s.get("status") or {}).get("paused"),
            "max_hunger": best, "suspended": susp}


def main():
    while True:
        row = {"at": time.strftime("%H:%M:%S", time.gmtime())}
        try:
            row.update(poll())
        except Exception as exc:  # noqa: BLE001 - watch must not die
            row["error"] = repr(exc)[:200]
        with OUT.open("a") as f:
            f.write(json.dumps(row) + "\n")
        sys.stdout.write(json.dumps(row) + "\n")
        sys.stdout.flush()
        time.sleep(120)


if __name__ == "__main__":
    main()
