#!/usr/bin/env python
"""Live check: does unmarking a jobbed shrub remove its GatherPlants
job even though the game already consumed the designation at spawn?

Background: runs 1-3 showed the designation is consumed (marked=false)
as soon as the job spawns, so a re-mark spawns a duplicate. The
harness's unmark path assumes the game removes GatherPlants jobs once
the designation is cleared — but if the mark is already consumed, the
unmark writes nothing new. This check decides whether the fake's
unmark-removes-job model (and the offline dedup test built on it)
matches the live game.

Protocol: pick a fresh shrub (centroid pick), mark it, confirm job +
marked=false, unmark it via act(), run ~600 ticks in bursts, probe
the job list. Writes unmark-check-results.jsonl in this directory.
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
RESULTS = HERE / "unmark-check-results.jsonl"

PRELUDE = (_LUA_DIR / "json.lua").read_text()
PICK_SRC = (HERE / "screen.py").read_text()
_PICK_START = PICK_SRC.index("PICK_LUA = r\"\"\"") + len("PICK_LUA = r\"\"\"")
_PICK_END = PICK_SRC.index("\"\"\"\n\nUNIT_WATCH_LUA")
PICK_LUA = PICK_SRC[_PICK_START:_PICK_END]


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


def main() -> int:
    if RESULTS.exists():
        RESULTS.unlink()
    client = DFHackClient("127.0.0.1", DF_PORT, timeout=30.0)
    assert actions.get_paused(client) is True, "game must start paused"
    pick = client.run_lua_json(PRELUDE + "\n" + PICK_LUA, timeout=30.0)
    assert isinstance(pick, dict) and pick.get("ok"), f"pick: {pick!r:.300}"
    shrub = pick["shrub"]
    pos = [shrub["x"], shrub["y"], shrub["z"]]
    log("target", pos=pos, species=shrub.get("species"))
    box = pos + pos

    res = actions.act(client, "designate_gather", box=tuple(box))
    log("mark", tick=tick(client), ok=res.ok, reason=res.reason)
    assert res.ok, res.reason
    jobs = probe_jobs(client, pos).get("jobs") or []
    marked = probe_plants(client, box)["plants"][0]["marked"]
    log("after_mark", tick=tick(client), jobs=jobs, marked=marked)
    assert len(jobs) == 1 and marked is False, (jobs, marked)
    job = jobs[0]["id"]

    res2 = actions.act(client, "designate_gather", box=tuple(box),
                       mark=False, job_timeout=5.0)
    log("unmark", tick=tick(client), ok=res2.ok, reason=res2.reason,
        detail=res2.detail)
    jobs2 = probe_jobs(client, pos).get("jobs") or []
    log("after_unmark", tick=tick(client), jobs=jobs2)

    for i in range(6):
        run_ticks(client, 100, f"watch_{i}")
        jb = probe_jobs(client, pos).get("jobs") or []
        log("watch", i=i, tick=tick(client), jobs=jb)
        if not jb:
            log("job_left", tick=tick(client), job=job,
                ticks_after_unmark=tick(client) - 0)
            break
    else:
        log("job_still_listed_after_600_ticks", tick=tick(client), job=job)
    actions.set_paused(client, True)
    print("UNMARK-CHECK-DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
