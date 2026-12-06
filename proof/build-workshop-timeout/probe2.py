#!/usr/bin/env python3
"""Follow-up diagnosis for the build_workshop timeout (probe 2).

Phase A — the already-claimed clothier (#43, worker Bembul
13525): burst-observe until construction_stage reaches 3 or
600 s wall. Measures claim -> completion: does the worker walk
over and build, or stall?

Phase B — reload the pristine state, place a clothier at
(100,96,65) AND a craftsdwarf's workshop at (109,88,65)
(VG-55: any idle dwarf builds a craftsdwarf's workshop), then
burst-observe BOTH jobs' claims with wall + tick timestamps and
claimer identities. If the craftsdwarf claims in seconds while
the clothier takes minutes, the slow claim is clothier-specific
(one eligible dwarf: the sole CLOTHESMAKER) rather than a
general construction-claim pace.

Tick fix vs probe_build.py: _read_section("status") returns the
inner dict directly, so year_tick is top-level.

Scratch only. Ends with the game paused. Logs JSONL to
probe2.jsonl next to this script; summary to probe2-summary.json.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

RPC_PORT = 5002
BURST_S = 2.0
MAX_WALL_S = 600.0
LOG_PATH = HERE / "probe2.jsonl"
SUMMARY_PATH = HERE / "probe2-summary.json"


def log(rec: dict) -> None:
    rec["t_wall"] = round(time.time(), 1)
    with open(LOG_PATH, "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")
    print(json.dumps(rec, default=str), flush=True)


def read(client, section: str) -> dict:
    return actions._read_section(client, section, timeout=30.0)


def tick_of(status: dict):
    return status.get("year_tick")


def burst(client, seconds: float = BURST_S) -> None:
    actions.unpause_with_guard(client)
    time.sleep(seconds)
    actions.set_paused(client, True, send_space=False)


def sample(client, bids, tag):
    """Paused read of the watched buildings + Bembul."""
    if not actions.get_paused(client):
        actions.set_paused(client, True, send_space=False)
    buildings = read(client, "buildings")
    jobs = read(client, "jobs")
    units = read(client, "units")
    status = read(client, "status")
    cits = list(units.get("citizens") or [])
    out = {"phase": tag, "tick": tick_of(status),
           "n_idle_sane": len([c for c in cits if c.get("idle")])}
    bembul = next((c for c in cits if c.get("id") == 13525), None)
    out["bembul"] = None if bembul is None else {
        "idle": bembul.get("idle"), "pos": bembul.get("pos"),
        "job": bembul.get("job")}
    out["buildings"] = []
    for bid in bids:
        b = next((x for x in buildings.get("list") or []
                  if x.get("id") == bid), None)
        if b is None:
            out["buildings"].append({"id": bid, "gone": True})
            continue
        job = next((j for j in jobs.get("list") or []
                    if j.get("type") == "ConstructBuilding"
                    and j.get("pos") == b.get("center")), None)
        out["buildings"].append({
            "id": bid, "subtype": b.get("subtype"),
            "center": b.get("center"),
            "stage": b.get("construction_stage"),
            "job": None if job is None else {
                "id": job.get("id"), "worker": job.get("worker"),
                "suspend": job.get("suspend"),
                "items": job.get("job_item_count")}})
    log(out)
    return out


def phase_a(client):
    """Watch #43 to completion (or 600 s)."""
    t0 = time.time()
    last = None
    while time.time() - t0 < MAX_WALL_S:
        burst(client)
        last = sample(client, [43], "A-claimed-clothier")
        b = last["buildings"][0]
        if b.get("gone") or b.get("stage") == 3:
            break
    return last


def phase_b(client):
    """Reload pristine; place clothier + craftsdwarf; watch claims."""
    # Reload via the track's own start script (kills scratch DF
    # by PID after cwd check; restores the pristine save).
    r = subprocess.run(
        ["/home/mikey/urist/.venv/bin/python",
         str(HERE / "start_scratch.py")],
        capture_output=True, text=True, timeout=300)
    print(r.stdout, flush=True)
    print(r.stderr, file=sys.stderr, flush=True)
    if r.returncode != 0:
        return {"error": "reload failed", "rc": r.returncode}
    # RPC is back once the script exits; reconnect.
    client2 = DFHackClient(port=RPC_PORT)
    if not actions.get_paused(client2):
        actions.set_paused(client2, True, send_space=False)
    units = read(client2, "units")
    cits = list(units.get("citizens") or [])
    log({"phase": "B-baseline",
         "tick": tick_of(read(client2, "status")),
         "holders": {
             lab: [c.get("name") for c in cits
                   if lab in (c.get("labors") or [])]
             for lab in ("CLOTHESMAKER", "CARPENTER", "MASON",
                         "WEAVER", "STONE_CRAFT", "WOOD_CRAFT",
                         "BONE_CARVE")},
         "n_idle": len([c for c in cits if c.get("idle")])})
    placed = {}
    for kind, site in (("clothier", (100, 96, 65)),
                       ("craftsdwarf", (109, 88, 65))):
        t_place = time.time()
        try:
            res = actions.build_workshop(
                client2, kind, site, build_timeout=15.0)
        except Exception as exc:  # noqa: BLE001
            log({"phase": "B-place", "kind": kind,
                 "raised": repr(exc)})
            continue
        bid = (res.detail or {}).get("building_id")
        placed[kind] = {"id": bid, "t_place": t_place,
                        "ok": res.ok,
                        "reason": res.reason}
        log({"phase": "B-place", "kind": kind, "site": site,
             "ok": res.ok, "reason": res.reason,
             "building_id": bid})
    bids = [v["id"] for v in placed.values() if v.get("id")]
    kind_of = {v["id"]: k for k, v in placed.items() if v.get("id")}
    t0 = time.time()
    claimed: dict[int, dict] = {}
    last = None
    while time.time() - t0 < MAX_WALL_S:
        burst(client2)
        last = sample(client2, bids, "B-claim-watch")
        for b in last["buildings"]:
            job = b.get("job") or {}
            if job.get("worker") is not None and \
                    b["id"] not in claimed:
                kind = kind_of.get(b["id"])
                claimed[b["id"]] = {
                    "kind": kind,
                    "worker": job["worker"],
                    "t_wall_since_place": round(
                        time.time() - placed[kind]["t_place"], 1),
                    "tick": last["tick"]}
        if len(claimed) == len(bids):
            break
        if all((b.get("gone") or b.get("stage") == 3)
               for b in last["buildings"]):
            break
    # Keep watching until both built (or the bound).
    while time.time() - t0 < MAX_WALL_S:
        if last is not None and all(
                (b.get("gone") or b.get("stage") == 3)
                for b in last["buildings"]):
            break
        burst(client2)
        last = sample(client2, bids, "B-build-watch")
    return {"placed": placed, "claimed": claimed, "last": last}


def main() -> int:
    client = DFHackClient(port=RPC_PORT)
    if not actions.get_paused(client):
        actions.set_paused(client, True, send_space=False)
    summary: dict = {}
    summary["phaseA_last"] = phase_a(client)
    summary["phaseB"] = phase_b(client)
    actions.set_paused(client, True, send_space=False)
    with open(SUMMARY_PATH, "w") as f:
        json.dump(summary, f, indent=2, default=str)
    print("SUMMARY " + json.dumps(summary, default=str), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
