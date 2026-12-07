#!/usr/bin/env python3
"""Post one name-issued suspend/resume to the scratch daemon and
wait for its journal row.

Builds the decision body from the LIVE snapshot ticks (so the
staleness check passes), posts via scripts/hal_decider.py (the
same route HAL uses — explicit --daemon-url / --state-dir, never
the live defaults), then polls the scratch journal (read-only)
until the row lands and prints the planner counts before/after.

Usage (on Mikey's machine, from the worktree):
  post.py --state baseline|fixed --action suspend_job|resume_job \
      --name "Edem Ulzesttulon" --job-id 5754
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
SCRATCH = Path("/home/mikey/urist/scratch/planner-map-name-suspend")
BASE = "http://127.0.0.1:8802"
VENV = "/home/mikey/urist/.venv/bin/python"

sys.path.insert(0, str(HERE))
import scratch_client as sc  # noqa: E402


def _post(state: str, body: dict) -> dict:
    tmp = SCRATCH / f"decision-{state}.json"
    tmp.write_text(json.dumps(body, indent=2))
    out = subprocess.run(
        [VENV, str(WORKTREE / "scripts" / "hal_decider.py"),
         "--daemon-url", BASE,
         "--state-dir", str(SCRATCH / f"state-{state}"),
         "post", "--file", str(tmp)],
        capture_output=True, text=True, timeout=180)
    print(out.stdout.strip())
    if out.returncode != 0:
        print(out.stderr.strip(), file=sys.stderr)
        raise SystemExit(f"hal_decider post failed rc={out.returncode}")
    return json.loads(out.stdout)


def _wait_row(state: str, after_id: int, action: str, job_id: int,
              timeout_s: int = 180):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        rows = sc.journal_rows(20)
        for row in rows:
            if (row["id"] > after_id and row["action"] == action
                    and (row["kwargs"] or {}).get("job_id") == job_id):
                return row
        time.sleep(5)
    raise SystemExit(
        f"no {action} row for job {job_id} after {timeout_s}s")


def _pick_target(state: str):
    # Observe live and pick in the SAME process as the post, so
    # the pick -> post gap is seconds, not a command round trip:
    # a post waits ~one tick cycle (~4000-5000 game ticks) for
    # its decide, and a short job is gone by then (job #340, an
    # old gather; job #470, a StoreItemInBag haul). Prefer a
    # long job (workshop reaction, fish, weave, construction —
    # anything but the known-short types) on a fed dwarf; else
    # the fed dwarf on the HIGHEST gather job id (ids rise with
    # creation, so the highest is the youngest gather job). Fed
    # means the eat rule will not suspend him itself (suspend
    # line ~45840).
    SHORT = {"GatherPlants", "Sleep", "Eat", "Drink", "Drink2",
             "StoreItemInBag", "StoreItemInStockpile",
             "StoreItemInBarrel", "StoreItemInBin",
             "PickupEquipment"}
    s = sc.observe()
    best = None
    gather = None
    for c in (s.get("units") or {}).get("citizens") or []:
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
        row = (name, jid, jtype)
        if jtype not in SHORT:
            best = row
            break
        if jtype == "GatherPlants" and (
                gather is None or jid > gather[1]):
            gather = row
    target = best or gather
    if target is None:
        raise SystemExit("no fed dwarf on a job to pick")
    print(f"picked: {target[0]} job {target[2]}#{target[1]}")
    return target


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True,
                    choices=["baseline", "fixed"])
    ap.add_argument("--action", required=True,
                    choices=["suspend_job", "resume_job"])
    ap.add_argument("--name", required=False, default=None)
    ap.add_argument("--job-id", required=False, default=None,
                    type=int)
    ap.add_argument("--pick", action="store_true",
                    help="pick a live target (name + job) in-process")
    args = ap.parse_args()
    sc.STATE = SCRATCH / f"state-{args.state}"
    if args.pick:
        args.name, args.job_id, _jtype = _pick_target(args.state)
    if args.name is None or args.job_id is None:
        raise SystemExit("--name/--job-id or --pick required")
    before = sc.counts()
    print(f"counts before: {json.dumps(before)}")
    snap = sc.snapshot()
    last = sc.journal_rows(1)
    last_id = last[0]["id"] if last else 0
    verb = "suspend" if args.action == "suspend_job" else "resume"
    # Typed ids: the validator rejects a bare job int — the model
    # posts "job_<n>" (typed_ids.validate_kwargs normalises it to
    # the bare int the journal row carries). The unit NAME passes
    # through as-is: ("suspend_job"/"resume_job", "unit") are in
    # NAME_OK_PARAMS — that is the bug's whole surface.
    body = {
        "base_snapshot_tick": snap.get("snapshot_tick"),
        "base_loop_tick": snap.get("loop_tick"),
        "actions": [{
            "action": args.action,
            "kwargs": {"job_id": f"job_{args.job_id}",
                       "unit": args.name},
            "reason": (f"proof: {verb} job #{args.job_id} by name "
                       f"({args.name})")}],
        "reasoning": "planner-map-name-suspend live proof"}
    _post(args.state, body)
    row = _wait_row(args.state, last_id, args.action, args.job_id)
    after = sc.counts()
    print(f"journal row: {json.dumps(row)}")
    print(f"counts after: {json.dumps(after)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
