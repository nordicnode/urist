#!/usr/bin/env python3
"""Direct live proof for planner-map-name-suspend.

Drives Planner._finish_action against the LIVE scratch game with
no daemon loop in the path. The daemon-loop route was tried first
and is documented in PROOF.md: the full HAL route works (the
baseline leg's journal row 66 proves a name decision reaches
_finish_action with the resolved detail), but a post waits ~one
50-144 s tick cycle for its decide — ~3000-11000 game ticks at
full speed — and every job picked on this fort (gather #340,
haul #470, reaction #476) finished before its tick. The direct
route removes the wait, not the mechanics: the action is the real
act() against the live game (name resolved from a fresh live
units read, flag written and verified on re-read), and the
recording is the real _finish_action. The game stays paused
throughout, so no job can finish mid-proof.

Steps:
  1. Observe live units+jobs; pick a fed dwarf on a job.
  2. act() suspend_job by NAME; _finish_action; assert the eat
     map keys the RESOLVED id and the live flag reads set.
  3. act() resume_job by NAME; _finish_action; assert the map
     clears and the live flag reads clear.
  4. Same pair with needs:construction-suspend:/resume: goal
     keys (construction map branch — routing is by goal key).
  5. Negative control: suspend by an UNKNOWN name fails closed
     (ok=False) and records nothing.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \
    proof/planner-map-name-suspend/direct_probe.py
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.actions import act  # noqa: E402
from dfagent_harness.observe import DFHackClient, collect  # noqa: E402
from dfagent_harness.planner import Decision, Journal, Planner  # noqa: E402

RPC_PORT = 5018
SHORT = {"GatherPlants", "Sleep", "Eat", "Drink", "Drink2",
         "StoreItemInBag", "StoreItemInStockpile",
         "StoreItemInBarrel", "StoreItemInBin", "PickupEquipment"}


def _pick(state: dict) -> tuple[str, int, int, str]:
    """(name, unit id, job id, job type): prefer a long job on a
    fed dwarf, else the fed dwarf on the highest gather job id
    (ids rise with creation — the highest is the youngest)."""
    best = None
    gather = None
    for c in (state.get("units") or {}).get("citizens") or []:
        job = c.get("job") or {}
        jid = job.get("id")
        jtype = job.get("type")
        if jid is None or jtype is None:
            continue
        hunger = (c.get("counters") or {}).get("hunger")
        if not isinstance(hunger, int) or hunger >= 40000:
            continue
        name = c.get("name")
        if not name:
            continue
        row = (name, c["id"], jid, jtype)
        if jtype not in SHORT:
            best = row
            break
        if jtype == "GatherPlants" and (
                gather is None or jid > gather[2]):
            gather = row
    target = best or gather
    if target is None:
        raise SystemExit("no fed dwarf on a job to pick")
    return target


def _job_flag(client: DFHackClient, job_id: int) -> bool | None:
    state = collect(client, sections=("jobs",))
    for j in (state.get("jobs") or {}).get("list") or []:
        if j.get("id") == job_id:
            return j.get("suspend") is True
    return None


def _finish(planner: Planner, action: str, name: str, job_id: int,
            goal_key: str, result, tick: int | None,
            citizens) -> bool:
    decision = Decision(
        1, "needs", f"{action} for {name}",
        f"{name} is mid-job {job_id}", action,
        {"job_id": job_id, "unit": name}, goal_key=goal_key)
    _record, effective_ok = planner._finish_action(
        decision, result, result.reason, None, tick, 125,
        time.monotonic(), result.took_ms, citizens)
    return effective_ok


def main() -> int:
    client = DFHackClient(port=RPC_PORT)
    state = collect(client, sections=("units", "jobs", "status"))
    tick = (state.get("status") or {}).get("year_tick")
    citizens = (state.get("units") or {}).get("citizens") or []
    if not actions.get_paused(client):
        print("game not paused — pausing for the probe")
        actions.set_paused(client, True)
    assert actions.get_paused(client), "game must stay paused"
    name, uid, job_id, jtype = _pick(state)
    print(f"picked: {name} (unit #{uid}) job {jtype}#{job_id} "
          f"at tick {tick}")
    with tempfile.TemporaryDirectory() as tmp:
        journal = Journal(Path(tmp) / "j.db")
        planner = Planner(client=client, journal=journal,
                          backoff_s=60.0, max_actions_per_tick=2)
        assert planner._eat_suspended == {}
        assert planner._construction_suspended == {}

        # 2. Suspend by NAME, eat branch.
        result = act(client, "suspend_job", job_id=job_id,
                     unit=name)
        print(f"suspend: ok={result.ok} reason={result.reason!r} "
              f"detail={result.detail}")
        assert result.ok, "live suspend must land"
        assert result.detail["unit"] == uid
        assert result.detail.get("unit_name") == name
        ok = _finish(planner, "suspend_job", name, job_id,
                     "suspend_job:direct-proof", result, tick,
                     citizens)
        assert ok
        print(f"eat map after name-suspend: "
              f"{planner._eat_suspended}")
        assert planner._eat_suspended == {uid: job_id}, \
            "name-suspend must land in the eat map under the " \
            "resolved id"
        assert _job_flag(client, job_id) is True, \
            "live job flag must read suspended"

        # 3. Resume by NAME, eat branch.
        result = act(client, "resume_job", job_id=job_id,
                     unit=name)
        print(f"resume: ok={result.ok} reason={result.reason!r} "
              f"detail={result.detail}")
        assert result.ok, "live resume must land"
        assert result.detail["unit"] == uid
        ok = _finish(planner, "resume_job", name, job_id,
                     "resume_job:direct-proof", result, tick,
                     citizens)
        assert ok
        print(f"eat map after name-resume: {planner._eat_suspended}")
        assert planner._eat_suspended == {}, \
            "name-resume must clear the eat map"
        assert _job_flag(client, job_id) is False, \
            "live job flag must read clear"

        # 4. Construction branch (routing is by goal key).
        result = act(client, "suspend_job", job_id=job_id,
                     unit=name)
        assert result.ok
        ok = _finish(planner, "suspend_job", name, job_id,
                     f"needs:construction-suspend:{uid}", result,
                     tick, citizens)
        assert ok
        print(f"construction map after name-suspend: "
              f"{planner._construction_suspended}")
        assert planner._construction_suspended == {uid: {job_id}}
        assert planner._eat_suspended == {}, \
            "construction suspend must not touch the eat map"
        result = act(client, "resume_job", job_id=job_id,
                     unit=name)
        assert result.ok
        ok = _finish(planner, "resume_job", name, job_id,
                     f"needs:construction-resume:{uid}", result,
                     tick, citizens)
        assert ok
        print(f"construction map after name-resume: "
              f"{planner._construction_suspended}")
        assert planner._construction_suspended == {}, \
            "name-resume must clear the construction map"
        assert _job_flag(client, job_id) is False

        # 5. Negative control: an unknown name fails closed.
        result = act(client, "suspend_job", job_id=job_id,
                     unit="Nobody Here")
        print(f"unknown-name suspend: ok={result.ok} "
              f"reason={result.reason!r}")
        assert not result.ok, "unknown name must fail closed"
        ok = _finish(planner, "suspend_job", "Nobody Here",
                     job_id, "suspend_job:direct-proof", result,
                     tick, citizens)
        assert not ok
        assert planner._eat_suspended == {}
        assert planner._construction_suspended == {}
        assert _job_flag(client, job_id) is False, \
            "failed suspend must not write the flag"
        journal.close()
    print("DIRECT-PROOF-OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
