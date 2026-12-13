#!/usr/bin/env python3
"""Read-only state probe on the hunger-preemption scratch stack."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import client, state, citizens, jobs, tick  # noqa: E402

c = client()
st = state(c, sections=("status", "units", "jobs", "stocks"))
print("tick", tick(c), "status", json.dumps(st.get("status"))[:400])
for cit in citizens(st):
    print("CIT", cit.get("id"), cit.get("name"), "job", cit.get("job"),
          "counters", cit.get("counters"), "labors",
          [k for k, v in (cit.get("labors") or {}).items() if v]
          if isinstance(cit.get("labors"), dict) else cit.get("labors"))
print("jobs", len(jobs(st)))
for j in jobs(st)[:20]:
    print("JOB", j.get("id"), j.get("type"), "worker", j.get("worker"),
          "suspend", j.get("suspend"), "pos", j.get("pos"))
print("stocks", json.dumps(st.get("stocks"))[:800])
