#!/usr/bin/env python3
"""R2-16 dungeon: flags.justice hypothesis.

Prior ten variants all set is_room (or zones/owners/squads) on a
rope Chain + wooden Cage and every prison sentence downgraded.
Structure introspection (introspect.py) found building.flags has
a `justice` bit designate_jail never sets, and no reserved-count
field exists in ui/viewscreen_justicest (jails_present/needed are
screen-computed). This probe: fresh clean fort, appoint
mayor/captain/sheriff (manufacture as prior tracks), build Cage +
Chain through harness API, set flags.justice (+ designate_jail
is_room in phase A; is_room cleared in phase B to isolate),
sheriff labors stripped (idle officer), mandate expiry staged,
watch punishment.chain assignment by direct lua polling.

Scratch RPC 5074 only.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, events  # noqa: E402

OUT = Path(sys.argv[1])
result: dict = {"phases": []}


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
    p.prison_counter, p.chain, p.unk_10,
    cr and cr.pos.x or -1, cr and cr.pos.y or -1,
    cr and cr.pos.z or -1,
    cj and df.job_type[cj.job_type] or 'none',
    oj and df.job_type[oj.job_type] or 'none')
end
print('tick', df.global.cur_year_tick)
""").strip()
    rows = []
    tick = None
    for line in out.splitlines():
        f = line.split()
        if f and f[0] == "P":
            rows.append({
                "criminal": int(f[1]), "officer": int(f[2]),
                "beating": int(f[3]), "hammer": int(f[4]),
                "prison_counter": int(f[5]), "chain": int(f[6]),
                "unk_10": int(f[7]),
                "criminal_pos": [int(f[8]), int(f[9]), int(f[10])],
                "criminal_job": f[11], "officer_job": f[12]})
        elif f and f[0] == "tick":
            tick = int(f[1])
    return tick, rows


def watch(c, budget=900):
    """Watch until jailed / downgraded / queue clears."""
    samples = []
    verdict = "NO_PUNISHMENT"
    # ignore punishments already jailed before this watch (phase B
    # masking bug: phase A's prisoner made B read JAILED while the
    # new sentence downgraded)
    _, pre = punishments(c)
    pre_jailed = {r["criminal"] for r in pre if r["chain"] >= 0}
    deadline = time.monotonic() + budget
    actions.set_paused(c, False)
    while time.monotonic() < deadline:
        time.sleep(2)
        tick, rows = punishments(c)
        active = [r for r in rows if r["criminal"] not in pre_jailed
                  and (r["prison_counter"] > 0
                       or r["chain"] >= 0 or r["beating"] > 0)]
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
            # serve a while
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
    return verdict, samples


def mandate_cycle(c, label):
    """Cycle mandates to a Make mandate, expire it, watch sentence."""
    for cycle in range(12):
        if not events.collect_mandates(c):
            actions.set_paused(c, True)
            c.run_lua("df.unit.find(5410).status.mandate_timeout = 1")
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
        # force Make mode so expiry is a production-order crime
        c.run_lua("local m=df.global.world.mandates[0] m.mode=1 "
                  "m.timeout_counter = m.timeout_limit - 3")
        verdict, samples = watch(c)
        log(f"{label} cycle {cycle} verdict {verdict}")
        if verdict != "NO_PUNISHMENT":
            return verdict, samples
    return "NO_PUNISHMENT", []


def main():
    c = DFHackClient("127.0.0.1", 5074, timeout=300.0)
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
appoint(9, 10614, {2, 3, 18})   -- mayor Lor (unit 5410)
appoint(7, 10615, {1})          -- captain Zulban (5411)
appoint(6, 10617, {1})          -- sheriff Ral (5413)
print('justice_active before', df.global.ui.justice_active)
df.global.ui.justice_active = true
df.unit.find(5410).status.mandate_timeout = 1
-- idle sheriff: strip labors
local sh = df.unit.find(5413)
for i = 0, 94 do pcall(function() sh.status.labors[i] = false end) end
print('sheriff labors stripped')
""").strip()
    log(result["staging"])

    actions.set_paused(c, False)
    q = actions.queue_job(c, 7, "make_cage")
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
    log(f"cage {cage.ok} {cage.reason}; chain {chain.ok} "
        f"{chain.reason}")
    actions.set_paused(c, True)
    result["restraints_before"] = c.run_lua(r"""
for _, b in ipairs(df.global.world.buildings.all) do
  local t = df.building_type[b:getType()]
  if t == 'Chain' or t == 'Cage' then
    print(t, b.id, b.centerx, b.centery, b.z, 'is_room', b.is_room,
      'flags.justice', b.flags.justice, 'owner', b.owner_id,
      'mat_type', b.mat_type, 'mat_index', b.mat_index)
    for _, ci in ipairs(b.contained_items) do
      local mat = dfhack.matinfo.decode(ci.item)
      print('  item', ci.item.id, df.item_type[ci.item:getType()],
        mat and mat:toString() or '?')
    end
  end
end
""").strip()
    log("restraints_before:\n" + result["restraints_before"])

    # Phase A: designate_jail (is_room) + flags.justice=true (lua;
    # the harness fix is built from this result if it jails).
    bids = [int(x) for x in c.run_lua(r"""
for _, b in ipairs(df.global.world.buildings.all) do
  local t = df.building_type[b:getType()]
  if t == 'Chain' or t == 'Cage' then print(b.id) end
end
""").split()]
    for bid in bids:
        r = actions.designate_jail(c, bid)
        log(f"designate_jail #{bid}: {r.ok} {r.reason}")
    result["phaseA_setup"] = c.run_lua(r"""
for _, b in ipairs(df.global.world.buildings.all) do
  local t = df.building_type[b:getType()]
  if t == 'Chain' or t == 'Cage' then
    b.flags.justice = true
    print(t, b.id, 'is_room', b.is_room, 'justice', b.flags.justice)
  end
end
dfhack.job.checkBuildingsNow()
""").strip()
    log("phaseA_setup:\n" + result["phaseA_setup"])
    verdict_a, samples_a = mandate_cycle(c, "A(flag+room)")
    result["phases"].append({"phase": "A flag+room",
                             "verdict": verdict_a,
                             "samples": samples_a})

    if verdict_a == "JAILED":
        # Phase B: isolate — clear is_room, keep flags.justice.
        result["phaseB_setup"] = c.run_lua(r"""
for _, b in ipairs(df.global.world.buildings.all) do
  local t = df.building_type[b:getType()]
  if t == 'Chain' or t == 'Cage' then
    b.is_room = false
    print(t, b.id, 'is_room', b.is_room, 'justice', b.flags.justice)
  end
end
dfhack.job.checkBuildingsNow()
""").strip()
        log("phaseB_setup:\n" + result["phaseB_setup"])
        verdict_b, samples_b = mandate_cycle(c, "B(flag only)")
        result["phases"].append({"phase": "B flag only",
                                 "verdict": verdict_b,
                                 "samples": samples_b})

    actions.set_paused(c, True)
    result["final"] = c.run_lua(r"""
for _, b in ipairs(df.global.world.buildings.all) do
  local t = df.building_type[b:getType()]
  if t == 'Chain' or t == 'Cage' then
    print(t, b.id, 'is_room', b.is_room, 'justice', b.flags.justice,
      'parents', #b.parents, 'children', #b.children)
  end
end
print('tick', df.global.cur_year_tick)
""").strip()
    log("final:\n" + result["final"])
    OUT.write_text(json.dumps(result, indent=2, default=str))
    log(f"VERDICTS {[p['verdict'] for p in result['phases']]} -> {OUT}")
    return 0 if verdict_a == "JAILED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
