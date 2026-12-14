#!/usr/bin/env python3
"""R2-21 milk-completion live proof.

Scratch :191 / DF RPC 5091 / HTTP 8891 (no daemon), fresh
reload of r2212-zok (Zokunthob 1052-05-09, 24 citizens,
food 394, yaks 10133/10134 milk-ready, cat 10206 owned by
10205, work dog 10295 owned by 10122, war dogs 10294
chained on #22 / 10297 assigned #25 unchained, no farmer's
workshop). Exploration on the same stack before this probe
(disclosed in PROOF.md) established: bare MakeCheese job
converts milk (manager order never dispatched), slots hold
unit ids, chain #25 tile reads walkable. This probe
re-proves through harness actions/planner after the fresh
reload.

Legs:
  relations  probe_unit owner/pet/spouse direction reads.
  cheese     build farmer's workshop (harness), milk via
             planner decisions (eat_crit staged by argument
             — food is 394 live, disclosed; herd/shop/jobs
             real), then cheese via planner at NORMAL food
             level: labor MAKE_CHEESE + order MakeCheese
             executed, milk -> 0, cheese_units rises,
             buckets freed.
  guard      restraint reachable reads; unassign 10297
             from #25, planner guard decision on the real
             probe, execute, wait chained. Door-lock
             unreachable staging attempt recorded honestly.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees"
          "/r2-21-milk-completion")
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions, animals  # noqa: E402
from dfagent_harness.animal_planner import (  # noqa: E402
    animal_decisions)
from dfhack_rpc import DFHackClient  # noqa: E402

c = DFHackClient("127.0.0.1", 5091, timeout=240)
RESULTS: dict = {}


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def record(k, v):
    RESULTS[k] = v
    log(f"{k}: {json.dumps(v, default=str)[:700]}")


def stocks():
    s = actions._run_helper(c, "stocks.lua", {}, timeout=180)
    return s.get("stocks") or s


def probe():
    return animals.normalize_probe(
        actions._run_helper(c, "probe_animals.lua", {},
                            timeout=120))


def summary():
    b = actions._run_helper(c, "buildings.lua", {},
                            timeout=120)
    j = actions._run_helper(c, "jobs.lua", {}, timeout=120)
    st = stocks()
    return {
        "buildings": b["buildings"]["list"],
        "jobs": j["jobs"]["list"],
        "manager_orders": j["jobs"].get(
            "manager_orders", []),
        "milk_units": st.get("milk_units"),
        "bucket_units": st.get("bucket_units"),
        "wood": st.get("wood_units"),
        # Lite citizen shape (no labors field), live ids.
        "citizen_list": [{"id": 10122}, {"id": 10205}],
    }


def execute(decisions, keys):
    done = []
    for d in decisions:
        if d["goal_key"] not in keys and not any(
                d["goal_key"].startswith(k) for k in keys):
            continue
        fn = getattr(actions, d["action"])
        r = fn(c, **d["kwargs"])
        done.append({"goal": d["goal_key"], "ok": r.ok,
                     "reason": r.reason})
        log(f"executed {d['goal_key']}: {r.ok} {r.reason}")
    return done


def wait(label, pred, timeout=1200):
    dl = time.monotonic() + timeout
    while time.monotonic() < dl:
        if actions.get_paused(c):
            actions.set_paused(c, False)
        r = pred()
        if r:
            log(f"{label}: {r}")
            return r
        time.sleep(15)
    raise SystemExit(f"timeout {label}")


def leg_relations():
    out = {}
    for uid in (10205, 10206, 10122, 10295):
        r = actions._run_helper(c, "probe_unit.lua",
                                {"id": uid}, timeout=120)
        rec = r.get("unit") or {}
        out[uid] = {"name": rec.get("name"),
                    "owner": rec.get("owner"),
                    "relations": rec.get("relations")}
    record("relations", out)
    rel = {u: {(x["type"], x.get("unit_id")): x
               for x in (v["relations"] or [])}
           for u, v in out.items()}
    assert ("pet", 10206) in rel[10205], rel[10205]
    assert ("pet", 10295) in rel[10122], rel[10122]
    assert rel[10122][("spouse", 10124)]["name"].startswith(
        "Uvash"), rel[10122]
    assert ("pet_owner", 10205) in rel[10206], rel[10206]
    assert ("pet_owner", 10122) in rel[10295], rel[10295]
    assert not [x for x in out[10295]["relations"]
                if x["type"] == "pet"], out[10295]
    record("relations_assert", "pet/pet_owner/spouse ok")


def leg_cheese():
    if not any(b.get("subtype") == "Farmers"
               for b in summary()["buildings"]):
        r = actions.build_workshop(c, kind="farmers",
                                   pos=(109, 96, 55))
        record("build_farmers",
               {"ok": r.ok, "reason": r.reason})
    farmers = wait("farmers built", lambda: next(
        (b for b in summary()["buildings"]
         if b.get("subtype") == "Farmers"
         and b.get("construction_stage") == 3), None))
    record("farmers", farmers["id"])
    st = stocks()
    record("stocks_before_milk", {
        k: st.get(k) for k in
        ("milk_units", "cheese_units", "bucket_units")})
    # Milk: eat_crit staged by argument (food 394 live).
    # Skipped on a resumed run with milk already in stock.
    if (stocks().get("milk_units") or 0) >= 1:
        record("milk_resumed", stocks().get("milk_units"))
    else:
        _milk_leg()
    st = stocks()
    record("stocks_after_milk", {
        k: st.get(k) for k in
        ("milk_units", "cheese_units", "bucket_units")})
    _cheese_leg(st)


def _milk_leg():
    decisions = animal_decisions(
        summary(), probe(), {}, [], set(), True, True,
        "food staged-critical")
    record("milk_decisions",
           [d["goal_key"] for d in decisions])
    execute(decisions, ("labor:MILK:", "food:milk"))
    wait("milk in stock",
         lambda: (stocks().get("milk_units") or 0) >= 1
         and stocks().get("milk_units"))


def _cheese_leg(st):
    # Cheese at NORMAL food level — the completion leg.
    decisions = animal_decisions(
        summary(), probe(), {}, [], set(), False, False,
        "food 394")
    record("cheese_decisions",
           [d["goal_key"] for d in decisions])
    assert "food:cheese" in [d["goal_key"]
                              for d in decisions]
    execute(decisions, ("labor:MAKE_CHEESE:", "food:cheese"))
    cheese_before = st.get("cheese_units") or 0
    # One job converts ONE container; milk 2 in two buckets
    # needs a second planner tick. Loop decide/execute until
    # the milk is gone (also proves the re-fire).
    for round_no in range(4):
        wait(f"cheese round {round_no}",
             lambda: (stocks().get("cheese_units") or 0)
             > cheese_before
             and stocks().get("cheese_units"))
        st = stocks()
        record(f"stocks_cheese_round_{round_no}", {
            k: st.get(k) for k in
            ("milk_units", "cheese_units", "bucket_units")})
        if (st.get("milk_units") or 0) == 0:
            break
        cheese_before = st.get("cheese_units") or 0
        decisions = animal_decisions(
            summary(), probe(), {}, [], set(), False, False,
            "food 394")
        record(f"cheese_decisions_{round_no}",
               [d["goal_key"] for d in decisions])
        assert "food:cheese" in [d["goal_key"]
                                  for d in decisions]
        execute(decisions, ("food:cheese",))
    st = stocks()
    record("stocks_after_cheese", {
        k: st.get(k) for k in
        ("milk_units", "cheese_units", "bucket_units")})
    assert (st.get("cheese_units") or 0) > cheese_before


def leg_guard():
    p = probe()
    record("restraints", p["restraints"])
    # Free both war dogs: 10294 chained on #22 (reachable),
    # 10297 assigned #25 (reachable false — boxed in, never
    # chained in ~60k ticks; same dog chained on #22 in
    # ~20 s in exploration). The planner must post the
    # guard on #22, never #25.
    assert {r["id"]: r["reachable"]
            for r in p["restraints"]}[25] is False
    assert {r["id"]: r["reachable"]
            for r in p["restraints"]}[22] is True
    for uid in (10294, 10297):
        r = actions.unassign_restraint(c, unit_id=uid)
        record(f"unassign_{uid}",
               {"ok": r.ok, "reason": r.reason})
    wait("dogs released", lambda: all(
        a.get("restraint") is None
        and a.get("chained") is not True
        for a in probe()["animals"]
        if a["id"] in (10294, 10297)) or None)
    decisions = animal_decisions(
        summary(), probe(), {}, [], set(), False, False,
        "food 394")
    guard = [d for d in decisions
             if d["goal_key"].startswith("food:guard")]
    record("guard_decisions", guard)
    assert guard, [d["goal_key"] for d in decisions]
    assert guard[0]["kwargs"]["building_id"] == 22, guard
    execute(guard, ("food:guard",))
    chained = wait("guard chained", lambda: next(
        (a for a in probe()["animals"]
         if a["id"] == guard[0]["kwargs"]["unit_id"]
         and a.get("chained") is True), None),
        timeout=900)
    record("guard_chained", {
        "unit": chained["id"],
        "restraint": chained.get("restraint")})


if __name__ == "__main__":
    leg = sys.argv[1] if len(sys.argv) > 1 else "all"
    if leg in ("all", "relations"):
        leg_relations()
    if leg in ("all", "cheese"):
        leg_cheese()
    if leg in ("all", "guard"):
        leg_guard()
    print(json.dumps(RESULTS, default=str, indent=1))
