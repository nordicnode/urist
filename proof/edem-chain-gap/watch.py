#!/usr/bin/env python3
"""Watch the edem-chain-gap scratch fort: Mestthos hunger + jobs.

Polls dfh-observe (read-only) every 180 s and appends one JSON
line per poll to watch.jsonl in this dir. SPARSE by design: the
edem track wedged its daemon once with dense manual full
collects + 120 s watch polls on the unfair RLock — so this
watches at half that rate and the journal tail (journal.py) is
the primary evidence source; this only supplies the hunger
trajectory between decisions.

Run in background:
  nohup /home/mikey/urist/.venv/bin/python \
    proof/edem-chain-gap/watch.py &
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
         "--port", "5016", "--section", "units,jobs,status",
         "--format", "json"],
        capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        return {"error": out.stderr.strip()[:200]}
    s = json.loads(out.stdout)
    citizens = (s.get("units") or {}).get("citizens") or []
    mest = None
    best = None
    for c in citizens:
        ctr = c.get("counters") or {}
        h = ctr.get("hunger")
        job = c.get("job") or {}
        row = {"name": c.get("name"), "id": c.get("id"),
               "hunger": h, "thirst": ctr.get("thirst"),
               "job": job.get("type"), "job_id": job.get("id"),
               "idle": c.get("idle")}
        if c.get("id") == 5412:
            mest = row
        if isinstance(h, int) and (best is None
                                   or h > best["hunger"]):
            best = row
    susp = [{"id": j.get("id"), "type": j.get("type")}
            for j in (s.get("jobs") or {}).get("list") or []
            if j.get("suspend")]
    return {"tick": (s.get("status") or {}).get("year_tick"),
            "paused": (s.get("status") or {}).get("paused"),
            "mestthos": mest, "max_hunger": best,
            "suspended": susp}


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
        time.sleep(180)


if __name__ == "__main__":
    main()
