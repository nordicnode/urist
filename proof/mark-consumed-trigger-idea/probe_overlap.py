#!/usr/bin/env python3
"""Probe 3: overlapping designations — can a different job type, or
a second gather mark, eat a shrub's designation?

Mechanism M4 from the brief: "a designation eaten by a different
job type". The designation sweep reads dig=Default on a tile and
creates a job from the tile contents; for a shrub tile that is a
GatherPlants job. This probe checks the harness-level version of
the family: overlapping designate calls on the same rect.

Predictions before running:
  P3a. Re-marking an already-marked dead-shrub box is a no-op
       (`changed`=0, `already`=N) and every mark is still set
       afterwards.
  P3b. A chop designation over the same rect touches no shrubs
       (act_plants kind=tree finds no trees in a shrub-only rect;
       the shrub marks are untouched).
  P3c. One unmark/remark cycle on a single dead shrub toggles the
       mark off and back on exactly, and the shrub stays present
       throughout (the unmark path does not consume or delete
       the plant).

Method: all through act_plants.lua directly (no waiting on jobs).
Game left PAUSED. Writes overlap.json next to this script.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

RPC_PORT = 5019
Z = 65
OUT = HERE / "overlap.json"


def _retry(fn, attempts=4):
    last = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - retried, then raised
            last = exc
            print(f"  rpc retry {i + 1}/{attempts}: {exc!r:.120}",
                  flush=True)
            time.sleep(2.0)
    raise last


def _helper(client, name, params, timeout=120.0):
    return _retry(lambda: actions._run_helper(client, name, params,
                                              timeout=timeout))


def _probe_box(client, box):
    return _helper(client, "probe_plants.lua", box)


def main() -> int:
    client = DFHackClient(port=RPC_PORT)
    if not actions.get_paused(client):
        actions.set_paused(client, True, send_space=False)
    # Find one marked dead shrub to use for the single-tile cycle.
    whole = {"x0": 0, "y0": 0, "z0": Z, "x1": 191, "y1": 191,
             "z1": Z, "kind": "shrub"}
    census = _probe_box(client, whole)
    marked_dead = [p for p in census["plants"]
                   if p.get("dead") is True and p.get("marked") is True]
    print(f"marked_dead_available={len(marked_dead)}", flush=True)
    if not marked_dead:
        print("no marked dead shrub to test with", flush=True)
        return 2
    target = marked_dead[0]
    tx, ty, tz = target["pos"]
    print(f"target dead shrub {target['pos']} "
          f"species={target.get('species')}", flush=True)
    box1 = {"x0": tx, "y0": ty, "z0": tz, "x1": tx, "y1": ty,
            "z1": tz, "kind": "shrub"}

    # P3a: re-mark the whole field (already marked).
    re_mark = _helper(client, "act_plants.lua", dict(whole, mark=True))
    after_remark = _probe_box(client, whole)
    marked_dead_after = sum(
        1 for p in after_remark["plants"]
        if p.get("dead") is True and p.get("marked") is True)
    print(f"P3a re-mark changed={len(re_mark.get('changed') or [])} "
          f"already={len(re_mark.get('already') or [])} "
          f"marked_dead_after={marked_dead_after}", flush=True)

    # P3b: chop designation over the same rect (shrub-only rect:
    # act kind=tree should find nothing).
    chop = _helper(client, "act_plants.lua", dict(whole, mark=True,
                                                  kind="tree"))
    after_chop = _probe_box(client, whole)
    marked_dead_after_chop = sum(
        1 for p in after_chop["plants"]
        if p.get("dead") is True and p.get("marked") is True)
    print(f"P3b chop ok={chop.get('ok')} error={chop.get('error')} "
          f"marked_dead_after={marked_dead_after_chop}", flush=True)

    # P3c: unmark/remark cycle on the single dead shrub.
    unmark = _helper(client, "act_plants.lua", dict(box1, mark=False))
    mid = _probe_box(client, box1)
    remark = _helper(client, "act_plants.lua", dict(box1, mark=True))
    end = _probe_box(client, box1)
    mid_p = mid["plants"][0] if mid["plants"] else None
    end_p = end["plants"][0] if end["plants"] else None
    print(f"P3c unmark changed={len(unmark.get('changed') or [])} "
          f"mid_present={mid_p is not None} "
          f"mid_marked={mid_p.get('marked') if mid_p else None} "
          f"remark changed={len(remark.get('changed') or [])} "
          f"end_present={end_p is not None} "
          f"end_marked={end_p.get('marked') if end_p else None}",
          flush=True)

    result = {
        "target": target["pos"],
        "species": target.get("species"),
        "p3a_remark_changed": len(re_mark.get("changed") or []),
        "p3a_remark_already": len(re_mark.get("already") or []),
        "p3a_marked_dead_before": len(marked_dead),
        "p3a_marked_dead_after": marked_dead_after,
        "p3b_chop_ok": chop.get("ok"),
        "p3b_chop_error": chop.get("error"),
        "p3b_marked_dead_after": marked_dead_after_chop,
        "p3c_unmark_changed": len(unmark.get("changed") or []),
        "p3c_mid_present": mid_p is not None,
        "p3c_mid_marked": mid_p.get("marked") if mid_p else None,
        "p3c_remark_changed": len(remark.get("changed") or []),
        "p3c_end_present": end_p is not None,
        "p3c_end_marked": end_p.get("marked") if end_p else None,
    }
    OUT.write_text(json.dumps(result, indent=2) + "\n")
    print(f"WROTE {OUT}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
