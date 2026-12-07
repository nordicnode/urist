#!/usr/bin/env python3
"""Minimal client for the edem-chain-gap scratch daemon (HTTP 8800).

Reads the bearer token from the scratch state dir. The state dir
is picked by --state (baseline|fixed, default fixed). Usage:
  scratch_client.py snapshot [FIELD...]  — print snapshot summary
  scratch_client.py resume              — resume the planner loop
  scratch_client.py pause               — pause the planner loop
  scratch_client.py health
"""
import json
import sys
import urllib.request
from pathlib import Path

SCRATCH = Path("/home/mikey/urist/scratch/edem-chain-gap")
BASE = "http://127.0.0.1:8800"


def _state_dir() -> Path:
    which = "fixed"
    if "--state" in sys.argv:
        which = sys.argv[sys.argv.index("--state") + 1]
        sys.argv.remove("--state")
        sys.argv.remove(which)
    return SCRATCH / f"state-{which}"


STATE = _state_dir()


def _token() -> str:
    return (STATE / "token").read_text().strip()


def call(method: str, path: str, body=None):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + _token(),
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def snapshot():
    return call("GET", "/v1/snapshot")


def main(argv):
    if not argv or argv[0] == "health":
        print(json.dumps(call("GET", "/v1/health"), indent=1)[:400])
        return 0
    if argv[0] == "snapshot":
        s = snapshot()
        st = s.get("status") or {}
        sk = s.get("stocks") or {}
        pop = st.get("population") or {}
        print(f"tick={st.get('year_tick')} paused={st.get('paused')} "
              f"citizens={pop.get('citizens')} drink={sk.get('drink_units')} "
              f"food={sk.get('food_units')} wood={sk.get('wood_units')}")
        for c in (s.get("units") or {}).get("citizens") or []:
            ctr = c.get("counters") or {}
            job = c.get("job") or {}
            print(f"  {c.get('name')} id={c.get('id')} "
                  f"hunger={ctr.get('hunger')} thirst={ctr.get('thirst')} "
                  f"job={job.get('type')}#{job.get('id')} "
                  f"idle={c.get('idle')}")
        for j in (s.get("jobs") or {}).get("list") or []:
            if j.get("suspend"):
                print(f"  SUSPENDED job #{j.get('id')} {j.get('type')} "
                      f"pos={j.get('pos')}")
        return 0
    if argv[0] == "resume":
        print(call("POST", "/v1/control/daemon/resume", {}))
        return 0
    if argv[0] == "pause":
        print(call("POST", "/v1/control/daemon/pause", {}))
        return 0
    print("unknown command", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
