#!/usr/bin/env python
"""Duplicate GatherPlants job — decisive run 5 (reachable shrub +
TWO herbalists).

Run 3 (1 herbalist): the duplicate was never claimed; it vanished
when the plant was gathered — no waste. Run 4 (2 herbalists):
the duplicate WAS claimed immediately by the second dwarf, who
walked to the same shrub — but that shrub's jobs all failed their
skill check (both dwarves are skill-0 herbalists; the wiki says a
skill check runs per shrub and only Proficient+ always harvests),
so the waste was entangled with the failures.

Run 5 isolates the normal case: loop over fresh shrubs with both
herbalists active (5412 + 5407, the latter enabled in run 4) until
one round resolves decisively:
  FIRST_GATHERS: the first dwarf gathers the plant while the second
    is walking to it — the second dwarf's walk is wasted labour.
  SECOND_GATHERS: the first dwarf's job vanishes (failed check) and
    the second gathers it — the duplicate was a useful retry.
  BOTH_FAIL: both jobs vanish, plant stands — inconclusive, next shrub.
Stops after FIRST_GATHERS, or after 6 shrubs (report the spread).

Usage: .venv/bin/python proof/remark-duplicate-gather-job/probe5.py
Writes probe5-results.jsonl + probe5-summary.json in this directory.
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
RESULTS = HERE / "probe5-results.jsonl"
SUMMARY = HERE / "probe5-summary.json"
PRELUDE = (_LUA_DIR / "json.lua").read_text()

PICK_SRC = (HERE / "screen.py").read_text()
_PS = PICK_SRC.index("PICK_LUA = r\"\"\"") + len("PICK_LUA = r\"\"\"")
_PE = PICK_SRC.index("\"\"\"\n\nUNIT_WATCH_LUA")
PICK_LUA = PICK_SRC[_PS:_PE]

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
    code = (PRELUDE + "\nPARAMS = {unit_id = %d}\n" % unit_id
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


def one_round(client: DFHackClient, tried: set) -> dict:
    """One shrub: mark, re-mark while jobbed, watch the pair.

    Returns a dict with outcome in {FIRST_GATHERS, SECOND_GATHERS,
    BOTH_FAIL, NO_DUPLICATE, TIMEOUT} plus the job/worker detail.
    """
    excl = "{" + ", ".join(
        "{" + ",".join(str(v) for v in t) + "}" for t in tried) + "}"
    pick = client.run_lua_json(
        PRELUDE + "\nPARAMS = {exclude = " + excl + "}\n" + PICK_LUA,
        timeout=30.0)
    assert isinstance(pick, dict) and pick.get("ok"), f"pick: {pick!r:.300}"
    shrub = pick["shrub"]
    pos = [shrub["x"], shrub["y"], shrub["z"]]
    if tuple(pos) in tried:
        return {"outcome": "ALREADY_TRIED", "pos": pos}
    tried.add(tuple(pos))
    box = pos + pos
    log("round_target", pos=pos, species=shrub.get("species"),
        shrub_dist=pick["shrub_dist"])
    if probe_plants(client, box).get("total") != 1:
        return {"outcome": "NO_SHRUB", "pos": pos}
    if probe_jobs(client, pos).get("count") != 0:
        return {"outcome": "ALREADY_JOBBED", "pos": pos}

    res1 = actions.act(client, "designate_gather", box=tuple(box))
    log("mark1", tick=tick(client), pos=pos, ok=res1.ok,
        reason=res1.reason)
    if not res1.ok:
        return {"outcome": "MARK1_FAILED", "pos": pos, "reason": res1.reason}
    jobs1 = probe_jobs(client, pos).get("jobs") or []
    if len(jobs1) != 1:
        return {"outcome": "NO_JOB1", "pos": pos, "jobs": jobs1}
    job1, w1 = jobs1[0]["id"], jobs1[0].get("worker")
    if w1 is None:
        # Wait briefly for a claim; if none, the round cannot show
        # the two-dwarf interaction.
        for _ in range(6):
            run_ticks(client, 100, "claim_wait")
            jobs1 = probe_jobs(client, pos).get("jobs") or []
            if jobs1 and jobs1[0].get("worker") is not None:
                break
        if not jobs1 or jobs1[0].get("worker") is None:
            return {"outcome": "JOB1_UNCLAIMED", "pos": pos, "job1": job1}
        job1, w1 = jobs1[0]["id"], jobs1[0].get("worker")
    log("job1_claimed", tick=tick(client), pos=pos, job=job1, worker=w1,
        worker_pos=watch_unit(client, w1).get("pos"))

    # Re-mark while job1 is listed (asserted) — the duplicate.
    before = probe_jobs(client, pos).get("jobs") or []
    if len(before) != 1 or before[0]["id"] != job1:
        return {"outcome": "JOB1_GONE_BEFORE_REMARK", "pos": pos,
                "job1": job1, "jobs": before}
    res2 = actions.act(client, "designate_gather", box=tuple(box))
    log("mark2_remark", tick=tick(client), pos=pos, ok=res2.ok,
        reason=res2.reason)
    if not res2.ok:
        return {"outcome": "MARK2_FAILED", "pos": pos, "job1": job1,
                "reason": res2.reason}
    jobs2 = probe_jobs(client, pos).get("jobs") or []
    log("after_mark2", tick=tick(client), pos=pos, jobs=jobs2)
    if len(jobs2) != 2:
        return {"outcome": "NO_DUPLICATE", "pos": pos, "job1": job1,
                "jobs": jobs2}
    job2 = [j["id"] for j in jobs2 if j["id"] != job1][0]
    w2 = [j.get("worker") for j in jobs2 if j["id"] == job2][0]
    # Wait for the duplicate to be claimed (bounded).
    for _ in range(10):
        if w2 is not None:
            break
        run_ticks(client, 100, "dup_claim_wait")
        cur = probe_jobs(client, pos).get("jobs") or []
        for j in cur:
            if j["id"] == job2:
                w2 = j.get("worker")
        if not plant_state(client, box)["present"]:
            break
    log("duplicate_claim", tick=tick(client), pos=pos, job1=job1, w1=w1,
        job2=job2, w2=w2)
    if w2 is None:
        # Duplicate never claimed: it will vanish at the gather (run 3).
        # Not the two-dwarf case; keep watching for the gather.
        pass

    # Watch the pair until the plant is gathered or both jobs are
    # gone (or the budget is spent). Attribution: the gatherer is the
    # worker standing ON the shrub tile at the last pre-gather poll;
    # if exactly one is, he gathered it. If both are on the tile,
    # attribution is ambiguous (recorded as such).
    start_pos = {}
    for jid, w in ((job1, w1), (job2, w2)):
        if w is not None:
            start_pos[jid] = watch_unit(client, w).get("pos")
    log("watch_start_pos", pos=pos, start_pos=start_pos)
    outcome = "TIMEOUT"
    prev = None
    for i in range(40):  # ~2000 ticks at 50/burst
        run_ticks(client, 50, f"watch_{i}")
        pl = plant_state(client, box)
        jb = probe_jobs(client, pos).get("jobs") or []
        wpos = {}
        for j in jb:
            w = j.get("worker")
            if w is not None:
                wpos[j["id"]] = watch_unit(client, w).get("pos")
        row = {"i": i, "tick": tick(client), "pos": pos, "plant": pl,
               "jobs": jb, "worker_pos": wpos}
        log("watch", **row)
        if not pl["present"]:
            # Plant gathered: attribute via the last pre-gather poll.
            on_tile = []
            if prev is not None:
                for jid, p in (prev.get("worker_pos") or {}).items():
                    if p == pos:
                        on_tile.append(jid)
            if len(on_tile) == 1:
                outcome = ("FIRST_GATHERS" if on_tile[0] == job1
                           else "SECOND_GATHERS")
            else:
                outcome = "GATHERED_AMBIGUOUS"
            fin = probe_jobs(client, pos).get("jobs") or []
            log("gathered", tick=tick(client), pos=pos, outcome=outcome,
                gatherer_job=on_tile, jobs_after=fin,
                prev_worker_pos=(prev or {}).get("worker_pos"),
                loser_start_pos=start_pos)
            break
        if not jb:
            outcome = "BOTH_FAIL"
            break
        if len(jb) == 1:
            # One job vanished (failed skill check) while the other
            # is still worked: keep watching — the survivor may
            # still gather it (SECOND_GATHERS) or also fail.
            log("one_job_left", tick=tick(client), pos=pos, jobs=jb)
        prev = row
    return {"outcome": outcome, "pos": pos, "species": shrub.get("species"),
            "job1": job1, "worker1": w1, "job2": job2, "worker2": w2,
            "start_pos": start_pos}


def main() -> int:
    if RESULTS.exists():
        RESULTS.unlink()
    client = DFHackClient("127.0.0.1", DF_PORT, timeout=30.0)
    assert actions.get_paused(client) is True, "game must start paused"
    t0 = tick(client)
    log("start", tick=t0, date="125-04-11",
        note="both herbalists active: 5412 (native) + 5407 (enabled run 4)")
    tried: set = set()
    rounds = []
    verdict = "unresolved"
    for r in range(6):
        log("round_begin", r=r)
        res = one_round(client, tried)
        rounds.append(res)
        log("round_end", r=r, **res)
        if res.get("outcome") in ("FIRST_GATHERS", "SECOND_GATHERS"):
            verdict = res["outcome"]
            break
    actions.set_paused(client, True)
    summary = {"tick_at_start": t0, "verdict": verdict, "rounds": rounds,
               "final_tick": tick(client)}
    with open(SUMMARY, "w") as fh:
        json.dump(summary, fh, indent=2)
    log("summary", **summary)
    print("PROBE5-DONE " + json.dumps(summary), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
