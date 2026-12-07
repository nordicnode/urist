#!/usr/bin/env python
"""remark-duplicate-gather-job — live scratch experiment (run 2).

Question: re-marking a jobbed shrub spawns a DUPLICATE GatherPlants job
(observed on S2: jobs 12401 + 14040 at (0,1,65)). Does the game dedup
them itself, or does the duplicate waste dwarf labour?

Run 1 found the mechanism but not the duplicate's fate: the game
CONSUMES the designation when the GatherPlants job spawns (marked
goes true -> false as soon as the job exists), so a re-mark re-sets
it and a second job follows. But run 1's tick runner slept before
polling, overshooting 300 ticks to 4289 — job 88 had already vanished
(unobserved: gathered or cancelled?) before the re-mark, so no
duplicate ever coexisted.

Run 2 fixes the runner (poll during the run, ~100-tick bursts) and:
  1. Marks one live shrub, watches job 88 in ~100-tick bursts until
     it is claimed.
  2. Re-marks WHILE job 88 is still listed (asserted) and probes the
     tile immediately: two jobs?
  3. Watches both jobs in ~200-tick bursts until the shrub is
     gathered or the budget (~4000 ticks) is spent: does one complete
     and the other cancel promptly (game dedups — negative), does the
     second linger / get worked (waste), or do both complete?
  The plant's species is logged every poll so a gathered-then-regrown
  shrub cannot masquerade as an ungathered one.

Usage: .venv/bin/python proof/remark-duplicate-gather-job/probe.py
Writes probe-results.jsonl + probe-summary.json in this directory.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/remark-duplicate-gather-job")
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.actions import _LUA_DIR, _run_helper  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

DF_PORT = 5013
HERE = Path(__file__).resolve().parent
RESULTS = HERE / "probe-results.jsonl"
SUMMARY = HERE / "probe-summary.json"

FIND_SHRUB_LUA = r"""
local counts = {}
local examples = {}
for _, p in ipairs(df.global.world.plants.all) do
  if p.flags.is_shrub then
    local b = dfhack.maps.getTileBlock(p.pos.x, p.pos.y, p.pos.z)
    local dead = false
    if b then
      local tt = b.tiletype[p.pos.x % 16][p.pos.y % 16]
      dead = df.tiletype.attrs[tt].special == df.tiletype_special.DEAD
    end
    if not dead then
      local z = p.pos.z
      counts[z] = (counts[z] or 0) + 1
      -- Keep the live shrub nearest the embark centre (96,96) on
      -- each level: the surface field's shrubs cluster there, and
      -- a near-centre shrub is the reachable one a dwarf can
      -- actually gather (completion is part of the observation).
      local d = math.abs(p.pos.x - 96) + math.abs(p.pos.y - 96)
      local cur = examples[z]
      if cur == nil or d < cur.d then
        local raw = dfh_try(function()
          return df.global.world.raws.plants.all[p.material] end, nil)
        examples[z] = {x = p.pos.x, y = p.pos.y, z = z, d = d,
                       species = raw and raw.id or nil}
      end
    end
  end
end
local zs = dfh_arr()
for z, n in pairs(counts) do
  zs[#zs + 1] = {z = z, n = n, ex = examples[z]}
end
table.sort(zs, function(a, b) return a.n > b.n end)
result = {ok = true, counts = zs}
dfh_print(result)
"""

# Unit position + current job, for watching the claiming dwarf walk.
UNIT_WATCH_LUA = r"""
local u = nil
for _, cand in ipairs(df.global.world.units.active) do
  if cand.id == PARAMS.unit_id then u = cand break end
end
if u == nil then
  result = {ok = false, error = 'no such unit'}
else
  local job = dfh_try(function() return u.job.current_job end, nil)
  result = {ok = true, unit_id = u.id,
            pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
            job_id = job and job.id or nil,
            job_type = job and tostring(df.job_type[job.job_type]) or nil}
end
dfh_print(result)
"""


def log(event: str, **fields: object) -> None:
    row = {"t_wall": time.strftime("%H:%M:%S"), "event": event, **fields}
    with open(RESULTS, "a") as fh:
        fh.write(json.dumps(row) + "\n")
    print(json.dumps(row), flush=True)


def tick(client: DFHackClient) -> int:
    out = client.run_lua("print(df.global.cur_year_tick)").strip()
    return int(out.split()[-1])


def probe_jobs(client: DFHackClient, tile: list[int]) -> dict:
    return _run_helper(client, "probe_jobs_at.lua",
                       {"tiles": [tile], "types": ["GatherPlants"]},
                       timeout=30.0)


def probe_plants(client: DFHackClient, box: list[int]) -> dict:
    return _run_helper(client, "probe_plants.lua",
                       {"x0": box[0], "y0": box[1], "z0": box[2],
                        "x1": box[3], "y1": box[4], "z1": box[5],
                        "kind": "shrub"}, timeout=30.0)


def watch_unit(client: DFHackClient, unit_id: int) -> dict:
    prelude = (_LUA_DIR / "json.lua").read_text()
    code = (prelude + "\nPARAMS = {unit_id = %d}\n" % unit_id
            + UNIT_WATCH_LUA)
    return client.run_lua_json(code, timeout=30.0)


def plant_state(client: DFHackClient, box: list[int]) -> dict:
    pl = probe_plants(client, box)
    plants = pl.get("plants") or []
    if not plants:
        return {"present": False, "marked": None, "species": None}
    return {"present": True, "marked": plants[0].get("marked"),
            "species": plants[0].get("species")}


def run_ticks(client: DFHackClient, n_ticks: int, label: str) -> int:
    """Unpause and let ~n_ticks pass, polling the tick so the run
    cannot overshoot the way a blind sleep did in run 1."""
    t0 = tick(client)
    actions.set_paused(client, False)
    try:
        deadline = time.monotonic() + 120.0
        while time.monotonic() < deadline:
            time.sleep(0.2)
            if tick(client) - t0 >= n_ticks:
                break
    finally:
        actions.set_paused(client, True)
    t1 = tick(client)
    log("ran_ticks", label=label, from_tick=t0, to_tick=t1,
        advanced=t1 - t0)
    return t1


def snapshot(client: DFHackClient, box: list[int],
             tile: list[int]) -> dict:
    return {"tick": tick(client),
            "plant": plant_state(client, box),
            "jobs": (probe_jobs(client, tile).get("jobs") or [])}


def main() -> int:
    if RESULTS.exists():
        RESULTS.unlink()
    client = DFHackClient("127.0.0.1", DF_PORT, timeout=30.0)
    assert actions.get_paused(client) is True, "game must start paused"
    from dfagent_harness.observe import collect  # noqa: E402
    status = (collect(client, sections=("status",)) or {}).get("status") or {}
    t0 = tick(client)
    log("start", tick=t0, date=status.get("date"),
        fort="region2-00125-04-01 (pristine clean base)")

    # Phase 0: pick a live shrub on the richest shrub level.
    prelude = (_LUA_DIR / "json.lua").read_text()
    raw = client.run_lua_json(prelude + "\n" + FIND_SHRUB_LUA,
                              timeout=30.0)
    assert isinstance(raw, dict) and raw.get("ok"), f"shrub scan: {raw!r:.300}"
    counts = raw["counts"]
    assert counts, "no live shrubs anywhere"
    best = counts[0]
    target = best["ex"]
    pos = [target["x"], target["y"], target["z"]]
    log("target", pos=pos, species=target.get("species"),
        live_shrubs_on_level=best["n"], level=best["z"],
        levels=[(c["z"], c["n"]) for c in counts[:4]])
    box = pos + pos

    plants0 = probe_plants(client, box)
    jobs0 = probe_jobs(client, pos)
    assert plants0.get("total") == 1, plants0
    assert plants0["plants"][0]["marked"] is False, plants0
    assert jobs0.get("count") == 0, jobs0
    log("baseline", tick=tick(client), marked=False, jobs=[])

    # Phase 1: first mark via the real action path.
    res1 = actions.act(client, "designate_gather", box=tuple(box))
    log("mark1", tick=tick(client), ok=res1.ok, reason=res1.reason,
        detail=res1.detail)
    assert res1.ok, f"first mark failed: {res1.reason}"
    snap1 = snapshot(client, box, pos)
    log("after_mark1", **snap1)
    assert len(snap1["jobs"]) == 1, snap1
    job1 = snap1["jobs"][0]["id"]
    # Designation consumed on job spawn (run 1): re-verify.
    log("designation_after_job", tick=tick(client),
        marked=snap1["plant"]["marked"], job=job1)
    assert snap1["plant"]["marked"] is False, snap1

    # Phase 2: watch job1 in ~100-tick bursts until claimed.
    claimed = False
    for i in range(12):
        run_ticks(client, 100, f"claim_watch_{i}")
        snap = snapshot(client, box, pos)
        worker = snap["jobs"][0].get("worker") if snap["jobs"] else None
        log("claim_watch", i=i, **snap, worker=worker)
        if not snap["jobs"]:
            log("job1_vanished_before_claim", tick=tick(client),
                plant=snap["plant"])
            break
        if worker is not None:
            claimed = True
            log("job1_claimed", tick=tick(client), job=job1,
                worker=worker,
                unit=watch_unit(client, worker))
            break
        if not snap["plant"]["present"]:
            log("plant_gone_before_claim", tick=tick(client))
            break
    assert claimed, "job1 was never claimed in 1200 ticks — shrub " \
        "may be ungatherable; see claim_watch rows"

    # Phase 3: re-mark WHILE job1 is still listed (asserted).
    before = snapshot(client, box, pos)
    assert len(before["jobs"]) == 1 and before["jobs"][0]["id"] == job1, \
        f"job1 not still listed before re-mark: {before}"
    assert before["plant"]["present"] is True, before
    res2 = actions.act(client, "designate_gather", box=tuple(box))
    log("mark2_remark", tick=tick(client), ok=res2.ok, reason=res2.reason,
        detail=res2.detail)
    assert res2.ok, f"re-mark failed: {res2.reason}"
    after2 = snapshot(client, box, pos)
    log("after_mark2", **after2)
    job_ids = sorted(j["id"] for j in after2["jobs"])
    duplicate = len(after2["jobs"]) == 2 and job1 in job_ids
    log("duplicate_check", tick=tick(client), job_ids=job_ids,
        duplicate_coexists=duplicate)
    assert duplicate, f"expected job1 + a new job, got {after2}"
    job2 = [j for j in job_ids if j != job1][0]

    # Phase 4: watch both jobs until the shrub is gathered or the
    # budget (~4000 ticks) is spent.
    outcome = "unresolved"
    gathered_tick = None
    for i in range(20):
        run_ticks(client, 200, f"watch_{i}")
        snap = snapshot(client, box, pos)
        workers = {j["id"]: j.get("worker") for j in snap["jobs"]}
        log("watch", i=i, **snap, workers=workers)
        if not snap["plant"]["present"]:
            gathered_tick = snap["tick"]
            # One more read: which jobs are still listed now?
            fin = snapshot(client, box, pos)
            log("gathered", tick=gathered_tick, jobs_after=fin["jobs"])
            outcome = ("gathered; jobs still listed after gather: "
                       f"{[j['id'] for j in fin['jobs']]}")
            break
        if not snap["jobs"]:
            outcome = "both jobs gone, plant still standing"
            break
    else:
        outcome = "budget spent, plant still standing"

    actions.set_paused(client, True)
    fin = snapshot(client, box, pos)
    summary = {
        "fort": "region2-00125-04-01",
        "date_at_start": status.get("date"),
        "tick_at_start": t0,
        "shrub": {"pos": pos, "species": target.get("species")},
        "first_job_id": job1,
        "second_job_id": job2,
        "designation_still_set_after_job_spawn": False,
        "mark1_ok": res1.ok,
        "mark2_ok": res2.ok,
        "mark2_reason": res2.reason,
        "mark2_detail": res2.detail,
        "duplicate_coexisted": duplicate,
        "outcome": outcome,
        "gathered_tick": gathered_tick,
        "final_tick": fin["tick"],
        "final_plant": fin["plant"],
        "final_jobs": fin["jobs"],
    }
    with open(SUMMARY, "w") as fh:
        json.dump(summary, fh, indent=2)
    log("summary", **summary)
    print("PROBE-DONE " + json.dumps(summary), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
