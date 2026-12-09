#!/usr/bin/env python3
"""Live proof for trade-screen-route broker appoint (R2-5), scratch.

Stack: Xvfb :133, DF RPC 5032, daemon HTTP 8808, state
scratch/trade-screen-route/state, clean base region2-00125-04-01.

Phases (argv[1]):
  baseline    paused reads: nobles (broker absent?), buildings
              (no depot), caravans, GET /v1/trading depot plan,
              decide(broker=False) on the live collect -> no
              nobles:broker decision (no depot yet)
  build-depot POST /v1/actions/build_depot at the trading
              cache plan's site/material (loop paused)
  appoint     decide(broker=False) on the live collect -> the
              nobles:broker decision; then resume the daemon
              loop (rule decider) and poll the journal for the
              nobles:broker row; pause the loop again
  verify      nobles probe read-back (TRADE holder), buildings,
              caravans (none expected), trade-screen refusal
              naming via dialogs route_for on the attested
              tradegoods/NoTraders focus with no caravan

Every phase appends one JSON record to live-proof.jsonl next to
this script and prints it. The daemon token is read from the
state dir and never printed.
"""
from __future__ import annotations

import json
import sqlite3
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
from dfagent_harness.trade_screen import route_for  # noqa: E402

RPC_PORT = 5032
HTTP = "http://127.0.0.1:8808"
STATE_DIR = WORKTREE / "scratch" / "trade-screen-route" / "state"
LOG = HERE / "live-proof.jsonl"


def log(rec: dict) -> None:
    rec["t_wall"] = round(time.time(), 1)
    with open(LOG, "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")
    print(json.dumps(rec, indent=1, default=str), flush=True)


def http(method: str, path: str, body=None, timeout=900):
    token = (STATE_DIR / "token").read_text().strip()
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


def collect(client):
    return observe.collect(client)


def nobles_of(client):
    probe = actions.nobles(client)
    return probe


def depot_buildings(state):
    return [b for b in (state.get("buildings") or {}).get("list")
            or [] if isinstance(b, dict)
            and b.get("type") == "TradeDepot"]


def broker_decisions(state, broker):
    return [{"goal_key": d.goal_key, "action": d.action,
             "kwargs": d.kwargs, "priority": d.priority,
             "reason": d.reason}
            for d in decide(state, broker=broker)
            if d.goal_key == "nobles:broker"]


def baseline() -> int:
    client = DFHackClient(port=RPC_PORT)
    state = collect(client)
    status = state.get("status") or {}
    code, trading = http("GET", "/v1/trading")
    cache = trading.get("trading") or trading
    log({
        "phase": "baseline",
        "paused": actions.get_paused(client),
        "date": status.get("date"),
        "focus": status.get("focus"),
        "nobles": nobles_of(client),
        "depots": depot_buildings(state),
        "caravans": state.get("caravans"),
        "trading_http": code,
        "trading_broker": cache.get("broker"),
        "trading_depot": cache.get("depot"),
        "depot_plan": cache.get("depot_plan"),
        "broker_decisions_no_depot": broker_decisions(state, False),
    })
    return 0


def warm_cache() -> int:
    # /v1/trading 503s before the first planner tick (no cache).
    # Resume the loop (rule decider), poll until the cache
    # exists, pause again. The first tick may also act on its
    # own rules (manager appoint etc.) — that is the real loop.
    code, res = http("POST", "/v1/control/daemon/resume", {})
    log({"phase": "warm-resume", "http": code, "result": res})
    deadline = time.time() + 600
    code, trading = 503, {}
    while time.time() < deadline:
        code, trading = http("GET", "/v1/trading")
        if code == 200 and (trading.get("depot_plan") is not None
                            or "no placement context" not in str(
                                trading.get("depot_plan_status"))):
            break
        time.sleep(5)
    pcode, pres = http("POST", "/v1/control/daemon/pause", {})
    cache = trading.get("trading") or trading
    log({"phase": "warm-cache", "trading_http": code,
         "broker": cache.get("broker"),
         "depot": cache.get("depot"),
         "depot_plan": cache.get("depot_plan"),
         "depot_plan_status": cache.get("depot_plan_status"),
         "loop_pause_http": pcode, "loop_pause": pres})
    return 0 if code == 200 else 1


def build_depot() -> int:
    client = DFHackClient(port=RPC_PORT)
    code, trading = http("GET", "/v1/trading")
    cache = trading.get("trading") or trading
    plan = cache.get("depot_plan") or {}
    site = (plan.get("site") or {}).get("pos")
    material = (plan.get("material") or {}).get("stock")
    if not plan.get("buildable") or not site or not material:
        # The daemon plan refused on this fort (depot_plan_status
        # in warm-cache: no verified 5x5 rects within its
        # radius-20 search). For the broker proof the depot
        # just has to exist, built through the harness action
        # at a verified-free site: widen the same placement
        # search and log what it finds. The plan derivation's
        # refusal is recorded as owed, not worked around in
        # product code.
        from dfagent_harness import placement
        state = collect(client)
        bldgs = [b["center"] for b in
                 (state.get("buildings") or {}).get("list") or []
                 if isinstance(b, dict) and b.get("center")]
        xs = sorted(c[0] for c in bldgs)
        ys = sorted(c[1] for c in bldgs)
        zs = sorted(c[2] for c in bldgs)
        pos0 = [xs[len(xs) // 2], ys[len(ys) // 2],
                zs[len(zs) // 2]]
        found = placement.find_sites(
            client, "depot", 5, 5, (pos0[0], pos0[1]), pos0[2],
            tuple(pos0), limit=5, search_radius=30,
            probe_budget=30, z_levels=(pos0[2],))
        log({"phase": "depot-site-wide-search",
             "centre": pos0,
             "sites": found.get("sites"),
             "blocked": found.get("blocked")})
        sites = found.get("sites") or []
        if not sites:
            return 1
        s0 = sites[0]
        site = s0.get("pos") or [s0.get("x"), s0.get("y"),
                                 s0.get("z")]
        material = "wood_units"
    code, result = http("POST", "/v1/actions/build_depot",
                        {"pos": site, "material": material})
    state = collect(client)
    log({
        "phase": "build-depot",
        "site": site, "material": material, "http": code,
        "result": result,
        "paused_after": actions.get_paused(client),
        "depots": depot_buildings(state),
    })
    return 0


def appoint() -> int:
    client = DFHackClient(port=RPC_PORT)
    state = collect(client)
    before = broker_decisions(state, False)
    log({"phase": "appoint-decide",
         "depots": depot_buildings(state),
         "broker_decisions": before,
         "nobles_before": nobles_of(client)})
    if not before:
        return 1
    db = STATE_DIR / "journal.db"
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    max_id = con.execute(
        "SELECT COALESCE(MAX(id), 0) FROM decisions").fetchone()[0]
    con.close()
    code, res = http("POST", "/v1/control/daemon/resume", {})
    log({"phase": "loop-resumed", "http": code, "result": res,
         "journal_max_id_before": max_id})
    row = None
    deadline = time.time() + 900
    while time.time() < deadline:
        time.sleep(10)
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute(
            "SELECT * FROM decisions WHERE goal_key = ? "
            "AND id > ? ORDER BY id DESC LIMIT 3",
            ("nobles:broker", max_id))]
        con.close()
        if rows:
            row = rows
            if rows[0].get("ok") is not None:
                break
    code, res = http("POST", "/v1/control/daemon/pause", {})
    log({"phase": "appoint-journal", "rows": row,
         "loop_pause_http": code, "loop_pause": res})
    return 0 if row and row[0].get("ok") == 1 else 1


def verify() -> int:
    client = DFHackClient(port=RPC_PORT)
    # Give any in-flight tick a moment to settle paused.
    for _ in range(30):
        if actions.get_paused(client):
            break
        time.sleep(2)
    state = collect(client)
    status = state.get("status") or {}
    log({
        "phase": "verify",
        "paused": actions.get_paused(client),
        "date": status.get("date"),
        "focus": status.get("focus"),
        "nobles": nobles_of(client),
        "depots": depot_buildings(state),
        "caravans": state.get("caravans"),
        "broker_decisions_after": broker_decisions(state, True),
        "trade_screen_route_no_caravan": route_for(
            "tradegoods/NoTraders", caravan=None),
    })
    return 0


if __name__ == "__main__":
    phase = sys.argv[1]
    raise SystemExit({
        "baseline": baseline,
        "warm-cache": warm_cache,
        "build-depot": build_depot,
        "appoint": appoint,
        "verify": verify,
    }[phase]())
