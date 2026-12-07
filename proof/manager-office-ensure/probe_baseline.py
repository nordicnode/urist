#!/usr/bin/env python3
"""probe_baseline.py — read-only baseline probe on a FRESH copy of the
S2 save (gen2-region7-00332-0-00338-01-19).

Decisive question: was job 15825 (PrepareMeal, worker Aban 12520)
already in the save, or was it created during the prove_chain run?
- If in the save: nothing dispatched during the run; the blocker is
  validation (Kib never visiting his office).
- If NOT in the save: validation happened during the run and a job
  dispatched; the blocker is the cook (Aban frozen mid-job).

Also records Kib/Aban/Catten baseline state (sleepiness, pos, job)
and the old manager orders (17-28) to see what the fort did
historically. Leaves the scratch DF running, paused.
"""
import importlib.util
import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/manager-office-ensure")
MAIN = Path("/home/mikey/urist")
SCRATCH = MAIN / "scratch" / "manager-office-ensure"
SCRATCH_DF = SCRATCH / "df"
PROOF = WORKTREE / "proof" / "manager-office-ensure"
LOG = PROOF / "probe_baseline.log"
RESULT = PROOF / "probe_baseline_result.json"
SRC_SAVE = (MAIN / "third_party" / "df_47_05" / "data" / "save"
            / "gen2-region7-00332-0-00338-01-19")
DST_SAVE = SCRATCH_DF / "data" / "save" / "s2copy-0119"

sys.path.insert(0, str(WORKTREE / "src"))
sys.path.insert(0, str(WORKTREE / "scripts"))

from dfagent_harness import actions, observe  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "pc_worktree", WORKTREE / "proof" / "manager-office-ensure"
    / "prove_chain.py")
pc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pc)
pc.LOG = LOG


def log(msg: str) -> None:
    line = f"[{datetime.now(timezone.utc):%H:%M:%S}] {msg}"
    print(line, flush=True)
    with LOG.open("a") as fh:
        fh.write(line + "\n")


def main() -> int:
    LOG.unlink(missing_ok=True)
    log("probe_baseline: starting")
    if DST_SAVE.exists():
        shutil.rmtree(DST_SAVE)
    shutil.copytree(SRC_SAVE, DST_SAVE)
    log(f"copied {SRC_SAVE.name} -> {DST_SAVE.name}")
    client = pc._launch()
    loaded = pc._load(client, "s2copy-0119")
    log(f"loaded: {loaded}")
    assert loaded["citizens"] == 61 and loaded["date"] == "338-01-19"

    result: dict = {"loaded": loaded}
    jobs = observe.collect(client, sections=("jobs",))
    jl = jobs.get("jobs") or {}
    jlist = jl.get("list") or []
    result["jobs"] = [
        {k: j.get(k) for k in
         ("id", "type", "job_type", "worker", "pos", "suspend",
          "job_item_count")}
        for j in jlist if isinstance(j, dict)]
    log(f"baseline jobs ({len(jlist)}): {result['jobs']}")
    orders = jl.get("manager_orders") or []
    result["orders_n"] = len(orders)
    result["orders_old"] = [
        {k: o.get(k) for k in ("id", "job_type_name", "amount_left",
                               "amount_total")}
        for o in orders if isinstance(o, dict) and o.get("id", 999) < 30]
    result["orders_preparemeal"] = [
        {k: o.get(k) for k in ("id", "amount_left", "amount_total")}
        for o in orders
        if isinstance(o, dict) and o.get("job_type_name") == "PrepareMeal"]
    log(f"orders: n={len(orders)} old={result['orders_old']}")
    log(f"PrepareMeal orders: {result['orders_preparemeal']}")

    units = observe.collect(client, sections=("units",))
    cit = {u.get("id"): u for u in
           (units.get("units") or {}).get("citizens") or []}
    result["units"] = {}
    for uid in (13524, 8709, 12520):
        u = cit.get(uid) or {}
        result["units"][uid] = {
            k: u.get(k) for k in
            ("id", "name", "profession", "pos", "job", "idle",
             "counters")}
        log(f"unit {uid}: {result['units'][uid]}")

    rooms = pc._rooms(client)
    result["rooms"] = {
        "chairs": len([r for r in rooms if r.get("type") == "Chair"]),
        "offices": [(r.get("building_id"), r.get("owner_id"),
                     r.get("description")) for r in rooms
                    if r.get("is_room")
                    and "Office" in str(r.get("description") or "")]}
    log(f"rooms: {result['rooms']}")
    result["raw_food_stacks"] = pc._raw_stacks(client)
    log(f"raw_food_stacks: {result['raw_food_stacks']}")
    assert actions.get_paused(client) is True
    RESULT.write_text(json.dumps(result, indent=2, default=str))
    log("probe_baseline done — DF left running paused on :98")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
