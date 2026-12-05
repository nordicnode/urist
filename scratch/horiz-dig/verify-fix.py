#!/usr/bin/env python3
"""verify-fix.py — scratch verification of the tree-trunk fix on the
live scratch fort (RPC 5040, no daemon): the column now reads the
trunk as class "tree", the gate refuses a dig on it naming the tree
with 0 designations, dig_to_completion refuses the same way, a
legitimate down-stair and the underground dig still pass, and the
live catalog carries the tree warning.
"""
import json
import sys
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import column as col_mod  # noqa: E402
from dfagent_harness.actions import (  # noqa: E402
    _run_helper, dig_to_completion)
from dfagent_harness.digging import (  # noqa: E402
    check_dig_box, tile_class_at)
from dfagent_harness.decision_llm import compact_catalog_text  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

PORT = 5040


def desig(client, box6):
    p = _run_helper(client, "probe_dig.lua",
                    {"x0": box6[0], "y0": box6[1], "z0": box6[2],
                     "x1": box6[3], "y1": box6[4], "z1": box6[5]})
    return p.get("dig_total")


def main():
    client = DFHackClient("127.0.0.1", PORT, timeout=30.0)
    client.connect()
    results = {}
    # 1. Live column on the trunk tile.
    col = col_mod.read_column(client, 3, 95)
    results["column_3_95_z50"] = tile_class_at(client, 3, 95, 50)
    results["column_3_95_z51"] = tile_class_at(client, 3, 95, 51)
    results["column_3_95_z49"] = tile_class_at(client, 3, 95, 49)
    desc = col_mod.describe_column(col, surface_z=50)
    results["profile"] = desc["profile"]
    results["ground_level_3_95"] = col_mod.ground_level(
        col.get("strata") or [], 50)
    print("1. column (3,95): z50=%s z51=%s z49=%s ground=%s" % (
        results["column_3_95_z50"], results["column_3_95_z51"],
        results["column_3_95_z49"], results["ground_level_3_95"]))
    print("   profile:", results["profile"])
    assert results["column_3_95_z50"] == "tree", results
    assert results["column_3_95_z51"] == "tree", results
    assert results["column_3_95_z49"] == "stone", results
    assert "tree trunk" in results["profile"], results
    assert results["ground_level_3_95"] == 50, results
    # 2. Gate refuses the vanishing shape.
    box = (3, 95, 50, 3, 95, 50)
    before = desig(client, box)
    out = check_dig_box(client, box, "dig", surface_z=50,
                        entrance=(7, 87))
    results["gate_tree"] = out
    print("2. gate dig (3,95,50): ok=%s reason=%s" % (
        out["ok"], out["reason"]))
    print("   designations before=%s after=%s" % (
        before, desig(client, box)))
    assert out["ok"] is False and "tree trunk" in out["reason"] \
        and "FellTree" in out["reason"], out
    assert desig(client, box) == 0
    # 3. dig_to_completion (the planner path) refuses the same way.
    try:
        res = dig_to_completion(client, box, mode="dig", surface_z=50,
                                entrance=(7, 87))
        results["dig_to_completion_tree"] = {
            "ok": res.ok, "reason": res.reason}
    except Exception as exc:  # noqa: BLE001 - _Fail is the refusal
        results["dig_to_completion_tree"] = {
            "ok": False, "reason": str(exc), "raised": type(exc).__name__}
    print("3. dig_to_completion (3,95,50): %s" % (
        results["dig_to_completion_tree"],))
    assert results["dig_to_completion_tree"]["ok"] is False
    assert "tree trunk" in results["dig_to_completion_tree"]["reason"]
    assert "dig site refused" in results["dig_to_completion_tree"]["reason"]
    assert desig(client, box) == 0
    # 4a. Positive control: a legitimate down-stair still passes
    # the gate (fresh floor tile; the dig IS the entrance).
    floor_tile = None
    for (x, y) in [(10, 87), (3, 76), (2, 77), (9, 87), (11, 87)]:
        if tile_class_at(client, x, y, 50) == "floor":
            floor_tile = (x, y)
            break
    assert floor_tile is not None, "no fresh floor tile found"
    fx, fy = floor_tile
    out2 = check_dig_box(client, (fx, fy, 50, fx, fy, 50),
                         "down-stair", surface_z=50,
                         entrance=(fx, fy))
    results["gate_down_stair"] = {"tile": [fx, fy, 50], **out2}
    print("4a. gate down-stair (%s,50): ok=%s reason=%s" % (
        floor_tile, out2["ok"], out2["reason"]))
    assert out2["ok"] is True, out2
    # 4b. Positive control: the underground horizontal dig still passes.
    out3 = check_dig_box(client, (8, 87, 49, 8, 87, 49), "dig",
                         surface_z=50, entrance=(7, 87))
    results["gate_underground_dig"] = out3
    print("4b. gate dig (8,87,49) underground: ok=%s reason=%s" % (
        out3["ok"], out3["reason"]))
    assert out3["ok"] is True, out3
    # 5. Model-facing guidance: the live catalog carries the warning.
    text, omitted = compact_catalog_text(include_tasks=False,
                                         include_query_routes=False)
    results["live_catalog_chars"] = len(text)
    results["live_catalog_omitted"] = omitted
    results["live_catalog_has_tree_warning"] = (
        "may be tree trunks" in text)
    print("5. live catalog: %d chars omitted=%s has_tree_warning=%s"
          % (len(text), omitted,
             results["live_catalog_has_tree_warning"]))
    assert results["live_catalog_has_tree_warning"]
    assert omitted == []
    out = Path(__file__).with_name("verify-fix.json")
    out.write_text(json.dumps(results, indent=2, default=str))
    print("VERIFY-FIX: ALL CHECKS PASSED; wrote", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
