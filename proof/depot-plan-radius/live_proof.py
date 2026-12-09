#!/usr/bin/env python3
"""Live proof phases for depot-plan-radius (scratch :136/5035/8811).

Phases:
  warm <label>   resume daemon loop, poll /v1/trading until depot
                 derivation settles past "no placement context",
                 pause loop, log depot_plan/status + tick/date.
  build <x> <y> <z>  POST build_depot wood at derived rect, log
                 result + depot building read-back.
  decide         decide() on live collect with a composed
                 buildable plan at the built/derived site
                 (would-fire leg; live plan itself is logged by
                 warm) -> trade:depot decision or none.
Token read from state dir, never printed."""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions, observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.planner import decide  # noqa: E402

HTTP = "http://127.0.0.1:8811"
STATE = WORKTREE / "scratch" / "depot-plan-radius" / "state"
LOG = HERE / "live-proof.jsonl"


def log(rec):
    rec["t_wall"] = round(time.time(), 1)
    with open(LOG, "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")
    print(json.dumps(rec, indent=1, default=str), flush=True)


def http(method, path, body=None, timeout=900):
    token = (STATE / "token").read_text().strip()
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        HTTP + path, data=data, method=method,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def warm(label):
    client = DFHackClient(port=5035)
    t0 = time.monotonic()
    code, res = http("POST", "/v1/control/daemon/resume", {})
    log({"phase": f"warm-{label}-resume", "http": code,
         "result": res})
    deadline = time.time() + 900
    code, trading = 503, {}
    while time.time() < deadline:
        code, trading = http("GET", "/v1/trading")
        status = str(trading.get("depot_plan_status") or "")
        if code == 200 and "no placement context" not in status:
            break
        time.sleep(5)
    pcode, pres = http("POST", "/v1/control/daemon/pause", {})
    # Let in-flight tick settle; verify game paused eventually.
    for _ in range(60):
        if actions.get_paused(client):
            break
        time.sleep(2)
    state = observe.collect(client)
    st = state.get("status") or {}
    log({"phase": f"warm-{label}", "secs": round(
        time.monotonic() - t0, 1),
        "trading_http": code,
        "depot": trading.get("depot"),
        "depot_plan": trading.get("depot_plan"),
        "depot_plan_status": trading.get("depot_plan_status"),
        "loop_pause_http": pcode,
        "paused": actions.get_paused(client),
        "date": st.get("date"), "focus": st.get("focus"),
        "buildings": [
            {k: b.get(k) for k in ("id", "type", "subtype",
                                   "center", "categories")}
            for b in (state.get("buildings") or {}).get("list")
            or []]})
    return 0 if code == 200 else 1


def build(x, y, z):
    client = DFHackClient(port=5035)
    code, result = http("POST", "/v1/actions/build_depot",
                        {"pos": [x, y, z], "material": "wood_units"})
    state = observe.collect(client)
    depots = [b for b in (state.get("buildings") or {}).get("list")
              or [] if isinstance(b, dict)
              and b.get("type") == "TradeDepot"]
    log({"phase": "build-depot", "site": [x, y, z],
         "material": "wood_units", "http": code, "result": result,
         "paused_after": actions.get_paused(client),
         "depots": depots})
    return 0


def decide_leg(x, y, z):
    client = DFHackClient(port=5035)
    state = observe.collect(client)
    # Remove any built depot from the composed state so the rule's
    # no-depot gate reads as it did before the build; plan is the
    # composed buildable shape plan_depot returns (site+material).
    buildings = (state.get("buildings") or {}).get("list") or []
    state = dict(state)
    state["buildings"] = {"list": [
        b for b in buildings
        if not (isinstance(b, dict)
                and b.get("type") == "TradeDepot")]}
    plan = {"buildable": True,
            "site": {"pos": [x, y, z], "wagon_path_length": None},
            "material": {"stock": "wood_units"},
            "summary": f"depot buildable at ({x}, {y}, {z})"}
    decs = [{"goal_key": d.goal_key, "action": d.action,
             "kwargs": d.kwargs, "priority": d.priority,
             "reason": d.reason}
            for d in decide(state, depot_plan=plan)
            if d.goal_key == "trade:depot"]
    log({"phase": "decide-would-fire", "site": [x, y, z],
         "composed_plan": plan, "trade_depot_decisions": decs,
         "paused": actions.get_paused(client)})
    return 0 if decs else 1


if __name__ == "__main__":
    phase = sys.argv[1]
    if phase == "warm":
        raise SystemExit(warm(sys.argv[2]))
    if phase == "build":
        raise SystemExit(build(*(int(v) for v in sys.argv[2:5])))
    if phase == "decide":
        raise SystemExit(decide_leg(*(int(v) for v in sys.argv[2:5])))
    raise SystemExit(2)
