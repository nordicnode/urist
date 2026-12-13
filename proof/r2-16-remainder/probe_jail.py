#!/usr/bin/env python3
"""R2-16 remainder: dungeon/jail positive leg.

Hypothesis (47.05 mechanics): a jail is a ROOM designated from a
Chain/Cage building (q-menu make-room, is_room=true), NOT a
civzone — the dungeon zone is the 50.x form, and the raw-96
civzone of r2-16-rest was never honoured (two prison sentences
downgraded to beatings, chain -1). This probe stages the same
mandate-violation sentencing as r2-16-rest phase 8, but first
designates Chain+Cage as rooms (lua manufacture in phase 1 of
this script; the harness action built from the result is then
re-proved through the API in probe_api.py) and watches whether
the prison sentence assigns the restraint (punishment.chain ==
restraint building id, prison_counter serving, criminal at the
restraint) instead of downgrading to a beating.

Scratch RPC 5071 only. Manufacture recorded: noble appointments
+ histfig links, justice_active=true by lua (flip mechanism
still open, r2-16-rest), mandate_timeout=1, mandate
timeout_counter forced to expiry. Everything else real game
mechanics through the harness API.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, events, justice, observe  # noqa: E402

OUT = Path(sys.argv[1])
MODE = sys.argv[2] if len(sys.argv) > 2 else "lua"
result: dict = {"mode": MODE, "events": [], "announcements": [],
                "cycles": [], "punishment_samples": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def snapshot(c, full=False):
    sections = ("status", "justice", "reports", "units",
                "buildings") if full else (
                    "status", "justice", "reports")
    st = observe.collect(c, sections=sections, timeout=120.0)
    st["mandates"] = events.collect_mandates(c)
    return st


def main():
    c = DFHackClient("127.0.0.1", 5071, timeout=300.0)
    assert actions.get_paused(c) is True
    result["staging"] = c.run_lua(r"""
local ent = df.global.world.entities.all[601]
assert(ent.id == 601)
local function appoint(pos_id, hf, buckets)
  local row = nil
  for _, a in ipairs(ent.positions.assignments) do
    if a.position_id == pos_id then row = a end
  end
  assert(row ~= nil and row.histfig == -1)
  row.histfig = hf; row.histfig2 = hf
  for _, b in ipairs(buckets) do
    ent.assignments_by_type[b]:insert('#', row)
  end
  local fig = df.historical_figure.find(hf)
  local link = df.new(df.histfig_entity_link_positionst)
  link.entity_id = 601; link.link_strength = 100
  link.assignment_id = row.id; link.start_year = df.global.cur_year
  fig.entity_links:insert('#', link)
  print('appointed pos', pos_id, 'row', row.id, 'hf', hf)
end
appoint(9, 10614, {2, 3, 18})   -- mayor Lor
appoint(7, 10615, {1})          -- captain Zulban
appoint(6, 10617, {1})          -- sheriff Ral
print('justice_active before', df.global.ui.justice_active)
df.global.ui.justice_active = true
print('justice_active after', df.global.ui.justice_active)
df.unit.find(5410).status.mandate_timeout = 1
""").strip()
    log(result["staging"])

    actions.set_paused(c, False)
    q = actions.queue_job(c, 7, "make_cage")
    result["queue_make_cage"] = {"ok": q.ok, "reason": q.reason}
    log(f"make_cage {q.ok} {q.reason}")
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        time.sleep(5)
        n = int(c.run_lua(
            "local n=0 for _,it in ipairs(df.global.world.items.all) "
            "do if it:getType()==df.item_type.CAGE then n=n+1 end "
            "end print(n)").strip().split()[-1])
        if n >= 1:
            break
        if actions.get_paused(c):
            actions.set_paused(c, False)
    cage = actions.build_furniture(c, "Cage", (96, 104, 175),
                                   build_timeout=900)
    chain = actions.build_furniture(c, "Chain", (95, 104, 175),
                                    build_timeout=900)
    result["build_cage"] = {"ok": cage.ok, "reason": cage.reason,
                            "detail": cage.detail}
    result["build_chain"] = {"ok": chain.ok, "reason": chain.reason,
                             "detail": chain.detail}
    log(f"cage {cage.ok} {cage.reason}; chain {chain.ok} "
        f"{chain.reason}")
    actions.set_paused(c, True)

    # Restraint room designation. MODE=lua: direct is_room write
    # (hypothesis probe). MODE=api: actions.designate_jail.
    if MODE == "api":
        bids = []
        st = snapshot(c, full=True)
        for b in (st.get("buildings") or {}).get("list") or []:
            if b.get("type") in ("Chain", "Cage"):
                bids.append(b.get("id"))
        result["restraint_ids"] = bids
        result["designate"] = []
        for bid in bids:
            r = actions.designate_jail(c, bid)
            result["designate"].append(
                {"building_id": bid, "ok": r.ok, "reason": r.reason,
                 "detail": r.detail, "after": r.after})
            log(f"designate_jail #{bid}: {r.ok} {r.reason}")
    result["room_probe"] = c.run_lua(r"""
for _, b in ipairs(df.global.world.buildings.all) do
  local t = df.building_type[b:getType()]
  if t == 'Chain' or t == 'Cage' then
    local desc = ''
    pcall(function()
      desc = dfhack.buildings.getRoomDescription(b) or '' end)
    print(t, b.id, 'is_room', b.is_room, 'owner', b.owner_id,
      'desc', desc, 'room', b.room.x, b.room.y, b.room.width,
      b.room.height)
  end
end
""").strip()
    log("room_probe:\n" + result["room_probe"])
    if MODE == "lua":
        result["designate_lua"] = c.run_lua(r"""
for _, b in ipairs(df.global.world.buildings.all) do
  local t = df.building_type[b:getType()]
  if t == 'Chain' or t == 'Cage' then
    b.is_room = true
    local desc = ''
    pcall(function()
      desc = dfhack.buildings.getRoomDescription(b) or '' end)
    print(t, b.id, 'is_room', b.is_room, 'owner', b.owner_id,
      'desc', desc)
  end
end
dfhack.job.checkBuildingsNow()
""").strip()
        log("designate_lua:\n" + result["designate_lua"])

    prev = snapshot(c)
    seen = {a.get("id") for a in
            (prev.get("reports") or {}).get("announcements") or []}
    jailed = False
    saw_crime = False
    downgraded = False

    def poll_until(pred, budget=900):
        nonlocal prev, jailed, saw_crime, downgraded
        deadline = time.monotonic() + budget
        actions.set_paused(c, False)
        while time.monotonic() < deadline:
            time.sleep(2)
            try:
                st = snapshot(c)
            except Exception as exc:  # noqa: BLE001
                log(f"collect failed {exc!r}")
                continue
            tick = (st.get("status") or {}).get("year_tick")
            ev = justice.justice_event(prev, st, tick=tick)
            if ev:
                result["events"].append({"tick": tick, "events": ev})
                log(f"EVENTS tick={tick}: {ev}")
            for ann in (st.get("reports") or {}).get(
                    "announcements") or []:
                if ann.get("id") not in seen:
                    seen.add(ann.get("id"))
                    result["announcements"].append(
                        {k: ann.get(k) for k in
                         ("id", "announcement_type", "text", "time")})
                    log(f"ann {ann.get('announcement_type')}: "
                        f"{ann.get('text')}")
            j = st.get("justice") or {}
            if j.get("crimes"):
                saw_crime = True
            for p in j.get("punishments") or []:
                sample = {"tick": tick, **{
                    k: p.get(k) for k in (
                        "criminal", "officer", "beating",
                        "hammer_strikes", "prison_counter",
                        "time_to_assign", "chain")}}
                if not result["punishment_samples"] or \
                        result["punishment_samples"][-1] != sample:
                    result["punishment_samples"].append(sample)
                    log(f"PUNISHMENT {sample}")
                if isinstance(p.get("chain"), int) \
                        and p["chain"] >= 0:
                    jailed = True
                elif p.get("beating"):
                    downgraded = True
            prev = st
            if pred(st):
                return st
            if actions.get_paused(c):
                actions.set_paused(c, False)
        return prev

    for cycle in range(10):
        if jailed:
            break
        if not events.collect_mandates(c):
            actions.set_paused(c, True)
            c.run_lua("df.unit.find(5410).status.mandate_timeout = 1")
            prev = snapshot(c)
            poll_until(lambda s: bool(s["mandates"]))
        mandates = events.collect_mandates(c)
        result["cycles"].append({"cycle": cycle, "mandate": mandates})
        log(f"cycle {cycle}: {mandates}")
        if not mandates:
            break
        actions.set_paused(c, True)
        c.run_lua("local m=df.global.world.mandates[0] "
                  "m.timeout_counter = m.timeout_limit - 3")
        prev = snapshot(c)
        poll_until(lambda s: not s["mandates"])
        if mandates[0].get("mode") == 1:
            # Watch the sentence: jailed (chain assigned) or
            # downgraded (beating, then queue clears).
            poll_until(
                lambda s: jailed or downgraded or (
                    saw_crime
                    and not (s.get("justice") or {}).get(
                        "punishments")),
                budget=600)
            if downgraded and not jailed:
                break
    if jailed:
        # Let the prisoner serve a while: prison_counter should
        # count down with the criminal held at the restraint.
        poll_until(lambda s: False, budget=120)
    actions.set_paused(c, True)
    final = snapshot(c, full=True)
    result["final_justice"] = final.get("justice")
    result["final_buildings"] = [
        b for b in (final.get("buildings") or {}).get("list") or []
        if b.get("type") in ("Chain", "Cage", "Civzone")]
    result["citizens"] = [
        {k: u.get(k) for k in ("id", "name", "pos", "mood_name")}
        for u in (final.get("units") or {}).get("citizens") or []]
    result["jail_inventory"] = justice.jail_inventory(
        (final.get("buildings") or {}).get("list") or [],
        citizens=(final.get("units") or {}).get("citizens") or [],
        occupied=justice.occupied_from_punishments(
            (final.get("justice") or {}).get("punishments") or []))
    result["verdict"] = ("JAILED" if jailed else
                         "CRIME_NO_JAIL" if saw_crime else "NO_CRIME")
    OUT.write_text(json.dumps(result, indent=2, default=str))
    log(f"VERDICT {result['verdict']} -> {OUT}")
    return 0 if jailed else 1


if __name__ == "__main__":
    raise SystemExit(main())
