#!/usr/bin/env python3
"""RR4-2 live proof: metal-cage production route + jail.

Scratch :183/5083/8813, fresh clean fort rr42-clean (125-04-01,
7 citizens, carpenter only, anvil 1, no bars/fuel/stone).

Manufacture, recorded plainly (scratch only, not harness
behaviour): createItem 1 granite boulder + 4 iron bars + 2
charcoal bars (the clean fort has no stone/ore/fuel; the
smelt/charcoal/forge-build planner chain that produces these
in real play is already live-proven, R2-20); noble row-fill +
histfig links (manager/mayor/captain/sheriff, dungeon-track
shape); justice_active=true by lua (flip mechanism still
open, R2-16 remainder); sheriff labors stripped (idle
officer); mayor mandate forced Make + expiry (dungeon shape).

Everything else is harness: labor_toggle FORGE_FURNITURE,
build_workshop forge, planner.decide on the live collect
(expect justice:jail -> manager_order_create MakeCage IRON),
that order executed, cage item produced (bars/fuel consumed),
build_furniture Cage, designate_jail, jail_inventory, mandate
sentence jailed in the forged cage serving.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import (  # noqa: E402
    actions, events, justice, observe, planner)

OUT = Path(sys.argv[1])
result: dict = {}


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def punishments(c):
    out = c.run_lua(r"""
for _, p in ipairs(df.global.ui.punishments) do
  local cr = df.unit.find(p.criminal)
  local of = df.unit.find(p.officer)
  local cj = cr and cr.job.current_job
  local oj = of and of.job.current_job
  print('P', p.criminal, p.officer, p.beating, p.hammer_strikes,
    p.prison_counter, p.chain,
    cr and cr.pos.x or -1, cr and cr.pos.y or -1,
    cr and cr.pos.z or -1,
    cj and df.job_type[cj.job_type] or 'none',
    oj and df.job_type[oj.job_type] or 'none')
end
print('tick', df.global.cur_year_tick)
""").strip()
    rows, tick = [], None
    for line in out.splitlines():
        f = line.split()
        if f and f[0] == "P":
            rows.append({
                "criminal": int(f[1]), "officer": int(f[2]),
                "beating": int(f[3]), "hammer": int(f[4]),
                "prison_counter": int(f[5]), "chain": int(f[6]),
                "criminal_pos": [int(f[7]), int(f[8]), int(f[9])],
                "criminal_job": f[10], "officer_job": f[11]})
        elif f and f[0] == "tick":
            tick = int(f[1])
    return tick, rows


def mandate_cycle(c, label):
    for cycle in range(12):
        if not events.collect_mandates(c):
            actions.set_paused(c, True)
            c.run_lua(
                "df.unit.find(5410).status.mandate_timeout = 1")
            deadline = time.monotonic() + 600
            actions.set_paused(c, False)
            while time.monotonic() < deadline:
                time.sleep(2)
                if events.collect_mandates(c):
                    break
                if actions.get_paused(c):
                    actions.set_paused(c, False)
        mandates = events.collect_mandates(c)
        log(f"{label} cycle {cycle}: {mandates}")
        if not mandates:
            return "NO_MANDATE", []
        actions.set_paused(c, True)
        c.run_lua("local m=df.global.world.mandates[0] m.mode=1 "
                  "m.timeout_counter = m.timeout_limit - 3")
        _, pre = punishments(c)
        pre_jailed = {r["criminal"] for r in pre
                      if r["chain"] >= 0}
        samples, verdict = [], "NO_PUNISHMENT"
        deadline = time.monotonic() + 900
        actions.set_paused(c, False)
        while time.monotonic() < deadline:
            time.sleep(2)
            tick, rows = punishments(c)
            active = [r for r in rows
                      if r["criminal"] not in pre_jailed
                      and (r["prison_counter"] > 0
                           or r["chain"] >= 0
                           or r["beating"] > 0)]
            for r in active:
                s = {"tick": tick, **r}
                if not samples or samples[-1] != s:
                    samples.append(s)
                    log(f"PUNISHMENT {s}")
                if r["chain"] >= 0:
                    verdict = "JAILED"
                elif r["beating"] > 0 and verdict != "JAILED":
                    verdict = "DOWNGRADED"
            if verdict == "JAILED":
                end = time.monotonic() + 90
                while time.monotonic() < end:
                    time.sleep(5)
                    tick, rows = punishments(c)
                    for r in rows:
                        if r["chain"] >= 0 and \
                                r["criminal"] not in pre_jailed:
                            s = {"tick": tick, **r}
                            samples.append(s)
                            log(f"SERVING {s}")
                    if actions.get_paused(c):
                        actions.set_paused(c, False)
                break
            if verdict == "DOWNGRADED" and not any(
                    r["prison_counter"] > 0 for r in rows):
                break
            if samples and not active:
                break
            if actions.get_paused(c):
                actions.set_paused(c, False)
        actions.set_paused(c, True)
        log(f"{label} cycle {cycle} verdict {verdict}")
        if verdict != "NO_PUNISHMENT":
            return verdict, samples
    return "NO_PUNISHMENT", []


def stocks_snapshot(c):
    st = observe.collect(c, sections=("stocks",), timeout=120)
    s = st["stocks"]
    bars = {r["material"]: r["units"]
            for r in (s.get("by_material") or [])
            if r.get("type") == "BAR"}
    return {"fuel_units": s.get("fuel_units"), "bars": bars}


def main():
    c = DFHackClient("127.0.0.1", 5083, timeout=300.0)
    assert actions.get_paused(c) is True
    result["manufacture"] = c.run_lua(r"""
local creator = df.unit.find(5410)
local function make(itype, token, x, y)
  local mat = dfhack.matinfo.find(token)
  assert(mat, token)
  local id = dfhack.items.createItem(itype, -1, mat.type,
                                     mat.index, creator)
  local it = df.item.find(id)
  it.pos.x, it.pos.y, it.pos.z = x, y, 175
  it.flags.on_ground = true
  pcall(function() it.dimension = 150 end)
  print('made', id, df.item_type[it:getType()], token)
  return id
end
local have_iron = 0
for _, it in ipairs(df.global.world.items.all) do
  if it:getType() == df.item_type.BAR then
    local m = dfhack.matinfo.decode(it)
    if m and m:toString() == 'INORGANIC:IRON' then
      have_iron = have_iron + 1
    end
  end
end
print('iron bars already', have_iron)
if have_iron == 0 then
make(df.item_type.BOULDER, 'INORGANIC:GRANITE', 95, 104)
for i = 0, 3 do
  make(df.item_type.BAR, 'INORGANIC:IRON', 95 + i, 103)
end
make(df.item_type.BAR, 'COAL:CHARCOAL', 95, 102)
make(df.item_type.BAR, 'COAL:CHARCOAL', 96, 102)
end
local ent = df.global.world.entities.all[601]
assert(ent.id == 601)
local function appoint(pos_id, unit_id, buckets)
  local hf = df.unit.find(unit_id).hist_figure_id
  local row = nil
  for _, a in ipairs(ent.positions.assignments) do
    if a.position_id == pos_id then row = a end
  end
  assert(row ~= nil, pos_id)
  if row.histfig ~= -1 then print('already appointed', pos_id) return end
  row.histfig = hf; row.histfig2 = hf
  for _, b in ipairs(buckets) do
    ent.assignments_by_type[b]:insert('#', row)
  end
  local fig = df.historical_figure.find(hf)
  local link = df.new(df.histfig_entity_link_positionst)
  link.entity_id = 601; link.link_strength = 100
  link.assignment_id = row.id
  link.start_year = df.global.cur_year
  fig.entity_links:insert('#', link)
  print('appointed pos', pos_id, 'unit', unit_id, 'hf', hf)
end
appoint(10, 5409, {4})  -- manager Olon
appoint(9, 5410, {2, 3, 18})   -- mayor Lor
appoint(7, 5411, {1})          -- captain Zulban
appoint(6, 5413, {1})          -- sheriff Ral
print('justice_active before', df.global.ui.justice_active)
df.global.ui.justice_active = true
df.unit.find(5410).status.mandate_timeout = 1
local sh = df.unit.find(5413)
for i = 0, 94 do pcall(function() sh.status.labors[i] = false end) end
print('sheriff labors stripped')
""").strip()
    log(result["manufacture"])
    result["stocks_before"] = stocks_snapshot(c)
    log(f"stocks_before {result['stocks_before']}")

    # Harness: forge labor + forge build (stone + anvil).
    r = actions.labor_toggle(c, 5412, "FORGE_FURNITURE", True)
    result["labor"] = {"ok": r.ok, "reason": r.reason}
    log(f"labor_toggle FORGE_FURNITURE 5412: {r.ok} {r.reason}")
    st0 = observe.collect(c, sections=("buildings",), timeout=120)
    if any(b.get("subtype") == "MetalsmithsForge"
           for b in st0["buildings"]["list"]):
        result["build_forge"] = {"ok": True,
                                 "reason": "already built (resume)"}
        log("forge already built (resume)")
    else:
        actions.set_paused(c, False)
        r = actions.build_workshop(c, "forge", (95, 108, 175))
        result["build_forge"] = {"ok": r.ok, "reason": r.reason}
        log(f"build_workshop forge: {r.ok} {r.reason}")
    deadline = time.monotonic() + 900
    forge_id = None
    while time.monotonic() < deadline:
        time.sleep(5)
        st = observe.collect(c, sections=("buildings",),
                             timeout=120)
        for b in st["buildings"]["list"]:
            if b.get("subtype") == "MetalsmithsForge" and \
                    b.get("construction_stage") == 3:
                forge_id = b["id"]
        if forge_id is not None:
            break
        if actions.get_paused(c):
            actions.set_paused(c, False)
    result["forge_id"] = forge_id
    log(f"forge built id={forge_id}")
    assert forge_id is not None
    actions.set_paused(c, True)

    # Planner on the live collect: justice active, jail short,
    # forge/bars/fuel ready -> MakeCage order decision.
    st = observe.collect(
        c, sections=("buildings", "stocks", "units", "jobs",
                     "justice", "status"), timeout=180)
    result["jail_before"] = justice.jail_inventory(
        st["buildings"]["list"],
        citizens=st["units"]["citizens"], occupied={})
    log(f"jail_before {result['jail_before']}")
    decisions = planner.decide(st, manager=True)
    jail = [d for d in decisions if d.goal_key == "justice:jail"]
    result["planner_jail"] = [
        {"priority": d.priority, "action": d.action,
         "kwargs": d.kwargs, "decision": d.decision,
         "reason": d.reason} for d in jail]
    log(f"planner justice:jail {result['planner_jail']}")
    assert len(jail) == 1 and \
        jail[0].action == "manager_order_create" and \
        jail[0].kwargs.get("job_type") == "MakeCage", jail

    # Manager office (harness): orders sit unvalidated without
    # one (live 2026-12-04); in real play the planner's
    # appoint->office chain arms this, manufacture bypassed it.
    actions.set_paused(c, False)
    r = actions.ensure_manager_office(c)
    result["office"] = {"ok": r.ok, "reason": r.reason}
    log(f"ensure_manager_office: {r.ok} {r.reason}")
    actions.set_paused(c, True)

    # Execute the planner's order through the harness action.
    r = actions.manager_order_create(c, **jail[0].kwargs)
    result["order"] = {"ok": r.ok, "reason": r.reason,
                       "detail": r.detail}
    log(f"manager_order_create {jail[0].kwargs}: {r.ok} "
        f"{r.reason} {r.detail}")
    assert r.ok

    # Watch the cage item land; record the dispatched job shape.
    actions.set_paused(c, False)
    deadline = time.monotonic() + 1200
    cage_items = []
    job_shapes = []
    while time.monotonic() < deadline:
        time.sleep(5)
        out = c.run_lua(r"""
for _, j in ipairs(df.global.world.jobs.list) do
  if df.job_type[j.job_type] == 'MakeCage' then
    local items = {}
    for _, ji in ipairs(j.job_items) do
      items[#items + 1] = df.item_type[ji.item_type] .. ':' ..
        ji.mat_type .. '/' .. ji.mat_index .. 'x' .. ji.quantity
    end
    print('JOB', j.id, 'by_manager', j.flags.by_manager,
      'order', j.order_id, 'items', table.concat(items, ','))
  end
end
for _, it in ipairs(df.global.world.items.all) do
  if it:getType() == df.item_type.CAGE then
    local mat = dfhack.matinfo.decode(it)
    print('CAGE', it.id, mat and mat:toString() or '?',
      it.pos.x, it.pos.y, it.pos.z)
  end
end
""").strip()
        for line in out.splitlines():
            if line.startswith("JOB") and line not in job_shapes:
                job_shapes.append(line)
                log(line)
            if line.startswith("CAGE"):
                cage_items.append(line)
        if cage_items:
            break
        if actions.get_paused(c):
            actions.set_paused(c, False)
    result["job_shapes"] = job_shapes
    result["cage_items"] = sorted(set(cage_items))
    log(f"cage_items {result['cage_items']}")
    assert cage_items, "no cage item produced"
    actions.set_paused(c, True)
    result["stocks_after"] = stocks_snapshot(c)
    log(f"stocks_after {result['stocks_after']}")

    # Build + designate the forged cage, then jail in it.
    actions.set_paused(c, False)
    r = actions.build_furniture(c, "Cage", (96, 104, 175),
                                build_timeout=900)
    result["build_cage"] = {"ok": r.ok, "reason": r.reason}
    log(f"build_furniture Cage: {r.ok} {r.reason}")
    assert r.ok
    actions.set_paused(c, True)
    st = observe.collect(c, sections=("buildings", "units",
                                      "justice"), timeout=120)
    cages = [b for b in st["buildings"]["list"]
             if b.get("type") == "Cage"]
    assert len(cages) == 1, cages
    cage = cages[0]
    result["cage_before"] = {k: cage.get(k) for k in
                             ("id", "type", "is_room", "justice",
                              "is_metal", "center")}
    log(f"cage_before {result['cage_before']}")
    r = actions.designate_jail(c, cage["id"])
    result["designate"] = {"ok": r.ok, "reason": r.reason}
    log(f"designate_jail #{cage['id']}: {r.ok} {r.reason}")
    assert r.ok
    st = observe.collect(c, sections=("buildings", "units",
                                      "justice"), timeout=120)
    after = [b for b in st["buildings"]["list"]
             if b["id"] == cage["id"]][0]
    result["cage_after"] = {k: after.get(k) for k in
                            ("id", "type", "is_room", "justice",
                             "is_metal", "center")}
    result["jail_after"] = justice.jail_inventory(
        st["buildings"]["list"],
        citizens=st["units"]["citizens"],
        occupied=justice.occupied_from_punishments(
            st["justice"]["punishments"]))
    log(f"cage_after {result['cage_after']} "
        f"jail_after {result['jail_after']}")

    verdict, samples = mandate_cycle(c, "metal-cage")
    result["verdict"] = verdict
    result["samples"] = samples
    result["cage_building_id"] = cage["id"]
    actions.set_paused(c, True)
    OUT.write_text(json.dumps(result, indent=2, default=str))
    log(f"VERDICT {verdict} cage_building={cage['id']} -> {OUT}")
    return 0 if verdict == "JAILED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
