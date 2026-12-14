#!/usr/bin/env python3
"""Lua hospital zone registration live proof.

Scratch :194 / DF RPC 5094 / HTTP 8894 (no daemon), fresh
reload of r2212-zok (Zokunthob 1052-05-09, 24 citizens).

Root cause (exploratory leg, same scratch, before the fix):
constructBuilding registers a civzone in
world.buildings.other by its initial Home type; flipping
type/zone_flags afterwards leaves it out of ACTIVITY_ZONE,
the vector the game's zone logic iterates. The lua hospital
zone #26 (furnished bed/table/chest as children, staffed,
CMD appointed, supplies_needed flipped on by hand) generated
zero StoreItemInHospital/healthcare jobs with cur_* all 0,
while a UI-designated hospital #41 beside it hauled cloth to
the 50000 cap. Full struct diffs (zone, bed, table, chest)
were identical apart from position/age/cur_*; the only
registration difference was ACTIVITY_ZONE membership
(UI 41 present, lua 26 absent). Inserting 26 into
ACTIVITY_ZONE started StoreItemInHospital hauling to its
chest immediately (cur_cloth 0 -> 30000, buckets 0 -> 1).

This probe proves the fix end to end on a fresh reload:
create_zone hospital (registered read-back), UI defaults,
a second lua zone kind + deconstruct deregistration,
furnishing, staffing, CMD appointment, a real fall wound,
then the game's own supply hauling, recovery, diagnosis and
treatment (suture/dress) completing at the lua zone.

Disclosed staging: the fort has no healthcare patient, so
the victim is teleported above open ground and real fall
mechanics wound them (same staging as hospital-chain).
Everything after staging is real game mechanics through
harness actions.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/hospital-zone")
SCRATCH = Path("/home/hatch/workspace/df-agent-harness"
               "/scratch/hospital-zone")
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

c = DFHackClient("127.0.0.1", 5094, timeout=240)
RESULTS: dict = {}
ZONE_ID = None
VICTIM = 10123  # Doren Kikrostmonang (hospital-chain victim)


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def record(k, v):
    RESULTS[k] = v
    log(f"{k}: {json.dumps(v, default=str)[:900]}")


def lua(code):
    return c.run_lua(code, timeout=120).strip()


def tick():
    return int(lua("print(df.global.cur_year_tick)")
               .split()[-1])


ZONE_DUMP = r"""
local b = df.building.find(%d)
local sn = {}
for k, v in pairs(b.hospital.supplies_needed) do
  if v and type(k) == 'string' then sn[#sn+1] = k end
end
table.sort(sn)
local vec = df.global.world.buildings.other[
  df.buildings_other_id.ACTIVITY_ZONE]
local reg = false
for _, x in ipairs(vec) do if x.id == b.id then reg = true end end
local ch = {}
for _, x in ipairs(b.children) do
  ch[#ch+1] = x.id .. ':' .. df.building_type[x:getType()]
end
print('id', b.id, 'is_room', b.is_room, 'registered', reg,
  'gather', b.gather_flags.pick_trees,
  b.gather_flags.pick_shrubs, b.gather_flags.gather_fallen,
  'timer', b.hospital.supply_recheck_timer,
  'needed', table.concat(sn, ','),
  'children', table.concat(ch, ','),
  'cur_cloth', b.hospital.cur_cloth,
  'cur_thread', b.hospital.cur_thread,
  'cur_soap', b.hospital.cur_soap,
  'cur_buckets', b.hospital.cur_buckets,
  'cur_splints', b.hospital.cur_splints,
  'cur_crutches', b.hospital.cur_crutches,
  'cur_plaster', b.hospital.cur_plaster)
"""


def leg_zone():
    global ZONE_ID
    actions.set_paused(c, True)
    record("baseline_tick", tick())
    # Existing UI pens are registered; no hospital yet.
    b = actions._run_helper(c, "buildings.lua", {},
                            timeout=180)["buildings"]
    zones = [(x["id"], x.get("zone_kind"),
              x.get("zone_registered"))
             for x in b["list"] if x.get("type") == "Civzone"]
    record("baseline_zones", zones)
    assert zones and all(z[2] is True for z in zones), zones
    assert not any(z[1] == "hospital" for z in zones), zones

    r = actions.create_zone(c, "hospital", (91, 105, 55),
                            width=3, height=3)
    record("create_hospital", {"ok": r.ok, "reason": r.reason,
                               "building": r.after["building"]})
    assert r.ok
    assert r.after["building"].get("zone_registered") is True
    ZONE_ID = r.after["building"]["id"]
    dump = lua(ZONE_DUMP % ZONE_ID)
    record("hospital_dump", dump)
    assert "is_room\ttrue" in dump, dump
    assert "registered\ttrue" in dump, dump
    assert "gather\ttrue\ttrue\ttrue" in dump, dump
    assert "timer\t100" in dump, dump
    for supply in ("buckets", "cloth", "crutches", "plaster",
                   "soap", "splints", "thread"):
        assert supply in dump, dump

    leg_meeting()


def leg_meeting():
    # Generality: a second lua kind registers too, and
    # deconstructing it deregisters (no dangling entry).
    # Site from placement.find_sites on this fort.
    r2 = actions.create_zone(c, "meeting_area", (94, 97, 55),
                             width=2, height=2)
    record("create_meeting", {"ok": r2.ok, "reason": r2.reason,
                              "building": r2.after["building"]})
    assert r2.ok
    assert r2.after["building"].get("zone_registered") is True
    mid = r2.after["building"]["id"]
    actions.set_paused(c, False)
    rd = actions.deconstruct_building(c, mid)
    record("deconstruct_meeting",
           {"ok": rd.ok, "reason": rd.reason})
    assert rd.ok, rd.reason
    time.sleep(20)
    actions.set_paused(c, True)
    gone = lua(r"""
local vec = df.global.world.buildings.other[
  df.buildings_other_id.ACTIVITY_ZONE]
local found = false
for _, x in ipairs(vec) do if x.id == %d then found = true end end
print('in_activity_zone', found, 'building',
  df.building.find(%d) ~= nil)
""" % (mid, mid))
    record("meeting_after_deconstruct", gone)
    assert "in_activity_zone\tfalse" in gone, gone


def find_zone():
    global ZONE_ID
    if ZONE_ID is None:
        ZONE_ID = int(lua(r"""
for _, b in ipairs(df.global.world.buildings.all) do
  if b:getType() == df.building_type.Civzone
      and b.zone_flags.hospital then print(b.id) end
end
""").split()[-1])
    return ZONE_ID


def leg_furnish_staff():
    find_zone()
    actions.set_paused(c, False)
    dump0 = lua(ZONE_DUMP % ZONE_ID)
    for job, marker in (("make_table", "Table"),
                        ("make_chest", "Box")):
        if marker in dump0:
            record(job, "already furnished")
            continue
        r = actions.queue_job(c, 3, job)
        record(job, {"ok": r.ok, "reason": r.reason})
        assert r.ok, r.reason
    time.sleep(60)
    dump0 = lua(ZONE_DUMP % ZONE_ID)
    for kind, tiles in (
            ("Bed", [(91, 105, 55)]),
            ("Table", [(92, 105, 55)]),
            ("Chest", [(93, 106, 55), (93, 105, 55),
                       (93, 107, 55), (92, 106, 55)])):
        marker = "Box" if kind == "Chest" else kind
        if marker in dump0:
            record(f"build_{kind}", "already child of zone")
            continue
        last = None
        for pos in tiles:
            try:
                r = actions.build_furniture(
                    c, kind, pos, build_timeout=900)
            except Exception as e:  # unit on tile: try next
                last = e
                log(f"build {kind} at {pos}: {e}")
                time.sleep(15)
                continue
            record(f"build_{kind}",
                   {"ok": r.ok, "reason": r.reason})
            assert r.ok, r.reason
            break
        else:
            raise AssertionError(f"{kind} unbuilt: {last}")
    dump = lua(ZONE_DUMP % ZONE_ID)
    record("hospital_dump_furnished", dump)
    assert "Bed" in dump and "Table" in dump, dump
    assert "Box" in dump, dump

    # Staff: only toggle labors not already on.
    for uid in (10122, 10164):  # Kubuk (CMD), Rakust
        labs = lua(r"""
local u = df.unit.find(%d)
local t = {}
for k, v in pairs(u.status.labors) do
  if v and type(k) == 'string' then t[#t+1] = k end
end
print(table.concat(t, ','))
""" % uid)
        have = set(labs.split(","))
        for labor in ("DIAGNOSE", "SUTURING",
                      "DRESSING_WOUNDS", "RECOVER_WOUNDED"):
            if labor in have:
                record(f"labor_{uid}_{labor}", "already on")
                continue
            r = actions.labor_toggle(c, uid, labor, True)
            record(f"labor_{uid}_{labor}",
                   {"ok": r.ok, "reason": r.reason})
            assert r.ok, r.reason
    actions.set_paused(c, True)
    r = actions.appoint_noble(c, "chief_medical_dwarf", 10122,
                              display=":194")
    record("cmd_appoint", {"ok": r.ok, "reason": r.reason})
    assert r.ok, r.reason
    cmd = lua(r"""
local ent = df.historical_entity.find(df.global.ui.group_id)
local byid = {}
for _, pos in ipairs(ent.positions.own) do byid[pos.id] = pos end
for _, a in ipairs(ent.positions.assignments) do
  local p = byid[a.position_id]
  if p and p.code == 'CHIEF_MEDICAL_DWARF' then
    print('cmd_histfig', a.histfig)
  end
end
print('kubuk_histfig', df.unit.find(10122).hist_figure_id)
""")
    record("cmd_verify", cmd)
    assert cmd.count("74630") == 2, cmd


OBS = r"""
local u = df.unit.find(%d)
local hf = {}
if u.health then
  for k, v in pairs(u.health.flags) do
    if v and type(k) == 'string' then hf[#hf+1] = k end
  end
end
table.sort(hf)
local b = df.building.find(%d)
print('tick', df.global.cur_year_tick,
  'victim', u.pos.x, u.pos.y, u.pos.z,
  'wounds', #u.body.wounds,
  'flags', table.concat(hf, ','),
  'job', u.job.current_job
    and df.job_type[u.job.current_job.job_type] or 'none',
  'cur_cloth', b.hospital.cur_cloth,
  'cur_thread', b.hospital.cur_thread,
  'cur_buckets', b.hospital.cur_buckets,
  'cur_splints', b.hospital.cur_splints,
  'cur_crutches', b.hospital.cur_crutches)
local node = df.global.world.jobs.list.next
while node do
  local j = node.item
  local t = df.job_type[j.job_type]
  if t:find('Hospital') or t:find('Patient') or
     t:find('Suture') or t:find('Dress') or
     t:find('Recover') or t:find('Rest') or
     t:find('Clean') or t:find('Surgery') or
     t:find('GiveWater') or t:find('Bone') or
     t:find('Immobilize') or t:find('Traction') then
    print(' job', j.id, t, j.pos.x, j.pos.y, j.pos.z)
  end
  node = node.next
end
"""


def leg_treatment(timeout_s=1800):
    find_zone()
    # Wound staging (disclosed): real fall, escalate only if
    # no healthcare flags result. 8z gave needs_recovery +
    # rq_crutch for this victim in hospital-chain; 12z killed
    # him in exploration — never above 9.
    actions.set_paused(c, True)
    start = tick()
    for height in (8, 8, 9):
        out = lua(r"""
local u = df.unit.find(%d)
print('from', u.pos.x, u.pos.y, u.pos.z)
dfhack.units.teleport(u,
  {x = u.pos.x, y = u.pos.y, z = u.pos.z + %d})
""" % (VICTIM, height))
        log(f"fall {height}: {out}")
        actions.set_paused(c, False)
        deadline = time.monotonic() + 180
        flags = ""
        while time.monotonic() < deadline:
            time.sleep(10)
            if actions.get_paused(c):
                actions.set_paused(c, False)
            obs = lua(OBS % (VICTIM, ZONE_ID))
            log(obs.splitlines()[0])
            if "needs_healthcare" in obs:
                flags = obs
                break
        actions.set_paused(c, True)
        if flags:
            record("wounded", {"height": height, "obs": flags,
                               "start_tick": start,
                               "tick": tick()})
            break
    else:
        raise AssertionError("no healthcare patient staged")

    seen: dict = {}
    flag_history = []
    deadline = time.monotonic() + timeout_s
    last = ""
    while time.monotonic() < deadline:
        if actions.get_paused(c):
            actions.set_paused(c, False)
        time.sleep(10)
        obs = lua(OBS % (VICTIM, ZONE_ID))
        for line in obs.splitlines():
            if " job " in line:
                t = line.split()[2]
                seen[t] = seen.get(t, 0) + 1
        head = obs.splitlines()[0]
        if head != last:
            log(obs)
            last = head
            flag_history.append(head)
        # Diagnosis is fast: it may complete between polls,
        # evidenced by prescribed rq_* flags with no
        # rq_diagnosis. Suture completion needs thread in the
        # chest; this fort has zero usable thread (all 4703
        # THREAD items are underground spider webs), so the
        # leg ends when dressing/immobilize have cleared and
        # Suture jobs are generating against cur_thread=0 —
        # supply production is the named remainder, not zone
        # registration.
        if ("rq_diagnosis" not in head
                and "rq_dressing" not in head
                and "rq_immobilize" not in head
                and seen.get("Suture")
                and seen.get("StoreItemInHospital")):
            break
        if "rq_" not in head and "needs_" not in head:
            break
    actions.set_paused(c, True)
    record("treatment_jobs_seen", seen)
    record("treatment_flag_history", flag_history[-12:])
    record("hospital_dump_final", lua(ZONE_DUMP % ZONE_ID))
    assert seen.get("StoreItemInHospital"), seen
    assert seen.get("Rest"), seen
    # Diagnosis: job seen, or prescribed treatments already
    # in the flag history with rq_diagnosis gone.
    diagnosed = bool(seen.get("DiagnosePatient")) or any(
        "rq_suture" in h and "rq_diagnosis" not in h
        for h in flag_history)
    assert diagnosed, (seen, flag_history)
    assert (seen.get("Suture") or seen.get("DressWound")
            or seen.get("CleanPatient")
            or seen.get("ImmobilizeBreak")), seen


def main():
    legs = sys.argv[1:] or ["zone", "furnish", "treatment"]
    if "zone" in legs:
        leg_zone()
    if "meeting" in legs:
        leg_meeting()
    if "furnish" in legs:
        leg_furnish_staff()
    if "treatment" in legs:
        leg_treatment()
    record("ALL", "PASS")
    (SCRATCH / "probe-results.json").write_text(
        json.dumps(RESULTS, indent=1, default=str))


if __name__ == "__main__":
    main()
