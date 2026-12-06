#!/usr/bin/env python3
"""Probe idle churn on the pristine 337-04-08 scratch fort.

Census (full collect, game paused): citizens, CLOTHESMAKER
holders, Bembul's job, idle count, suspendable-busy count.
Then unpause and sample every 15 s for ~3 min: tick, idle
count, Bembul's job, suspendable-busy count. Rule 1e2 (base)
fires only when NO sane citizen is idle, so this measures
whether a BASE firing state occurs naturally on the 32-dwarf
fort — and whether the FIXED firing state (Bembul busy on a
suspendable job, non-holders idle or not) occurs.

Leaves the game paused. Logs JSONL to probe.jsonl next to
this script.

Usage (on Mikey's machine, from the worktree, scratch DF up):
  /home/mikey/urist/.venv/bin/python \\
    proof/rule-1e2-holder-first/probe.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions, observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.planner import state_summary  # noqa: E402
from dfagent_harness.survival import EAT_SUSPENDABLE_JOBS  # noqa: E402

RPC_PORT = 5006
OUT = HERE / "probe.jsonl"
BEMBUL = 13525


def log(obj: dict) -> None:
    obj["t_wall"] = time.time()
    with OUT.open("a") as f:
        f.write(json.dumps(obj, default=str) + "\n")
    print(json.dumps(obj, default=str)[:400], flush=True)


def sample(state: dict) -> dict:
    s = state_summary(state)
    citizens = s["citizen_list"]
    idle = [c for c in citizens if c.get("job") is None]
    busy_susp = [c for c in citizens
                 if isinstance(c.get("job"), dict)
                 and c["job"].get("type") in EAT_SUSPENDABLE_JOBS]
    bembul = next((c for c in citizens if c.get("id") == BEMBUL),
                  None)
    hist: dict[str, int] = {}
    for c in citizens:
        job = c.get("job")
        key = job.get("type") if isinstance(job, dict) else "idle"
        hist[key] = hist.get(key, 0) + 1
    return {
        "tick": (state.get("status") or {}).get("tick"),
        "citizens": len(citizens),
        "idle": len(idle),
        "idle_names": [(c.get("name"), c.get("id")) for c in idle],
        "suspendable_busy": len(busy_susp),
        "bembul_job": (bembul.get("job") or {}).get("type")
        if bembul is not None else None,
        "bembul_job_id": (bembul.get("job") or {}).get("id")
        if bembul is not None else None,
        "bembul_labors": bembul.get("labors")
        if bembul is not None else None,
        "bembul_mood": bembul.get("mood")
        if bembul is not None else None,
        "job_hist": hist,
    }


def main() -> int:
    if OUT.exists():
        OUT.unlink()
    client = DFHackClient(port=RPC_PORT)
    client.run_lua("dfh_print('hi')")
    assert actions.get_paused(client), "game not paused at start"
    state = observe.collect(client, timeout=120.0)
    log({"phase": "census_paused", **sample(state)})
    clothes = [c for c in state_summary(state)["citizen_list"]
               if "CLOTHESMAKER" in (c.get("labors") or [])]
    log({"phase": "holders",
         "clothesmaker": [(c.get("name"), c.get("id"),
                           c.get("mood")) for c in clothes]})
    assert clothes, "no CLOTHESMAKER holder on the pristine fort"
    actions.set_paused(client, False)
    log({"phase": "unpaused"})
    try:
        for i in range(12):
            time.sleep(15)
            st = observe.collect(client, timeout=120.0)
            log({"phase": "sample", "i": i, **sample(st)})
    finally:
        actions.set_paused(client, True)
    log({"phase": "paused_at_end",
         "paused": actions.get_paused(client)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
