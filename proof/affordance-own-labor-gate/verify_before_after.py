#!/usr/bin/env python3
"""Corrected before/after in-process comparison for the
affordance-own-labor-gate track.

The full verify.py run proved everything except its own final
strict comparison: `live_matches_in_process` was False. The
difference is ONLY the verified-site note, not the labor gate:

  live:  ...; clothier blocked (no citizen holds CLOTHESMAKER
         — enable CLOTHESMAKER on a citizen first
         (labor_toggle)); no verified free site on hand — use a
         verified site from Placement
  new (in-process, sites from /v1/sites): identical up to the
         labor clause, then ends — /v1/sites computes sites
         live on demand, so _free_site found one and the note
         is absent.

The daemon's snapshot was assembled with its placement cache
cold (no workshop sites on hand — hence the note), while
/v1/sites scores fresh. The faithful same-input comparison is
therefore sites=None (the daemon's effective input): with it
the new module's line must equal the live line exactly, and
the base module's line must carry no labor signal under either
input. This script re-runs ONLY that comparison from the saved
gate-case evidence (state-gate.json, snapshot-gate.txt) — the
live phases are not repeated.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \\
    proof/affordance-own-labor-gate/verify_before_after.py
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))


def render_line(item: dict) -> str:
    if item["status"] == "available" and item.get("detail"):
        return f"  {item['family']}: {item['detail']}"
    if item["status"] == "blocked":
        line = f"  BLOCKED {item['family']}: {item['blocker']}"
        if item.get("unblock"):
            line += f" — {item['unblock']}"
        return line
    return f"  {item['family']}: {item.get('detail') or ''}"


def build_line(items: list) -> str:
    for it in items:
        if it["family"] == "build":
            return render_line(it)
    return ""


def main() -> int:
    gate_state = json.loads(
        (HERE / "state-gate.json").read_text())
    gate_text = (HERE / "snapshot-gate.txt").read_text()
    live_line = next(
        line for line in gate_text.splitlines()
        if line.startswith("  build:")
        or line.startswith("  BLOCKED build:"))
    # The daemon's effective sites input: placement cache cold,
    # no workshop sites on hand (the live line's own note says
    # so). sites=None reproduces it exactly.
    from dfagent_harness import affordances as aff_new
    new_none = build_line(
        aff_new.affordance_items(gate_state, sites=None))
    spec = importlib.util.spec_from_file_location(
        "dfagent_harness.affordances_base",
        str(HERE / "affordances_base_dc0aec9.py"))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "dfagent_harness"
    sys.modules["dfagent_harness.affordances_base"] = mod
    spec.loader.exec_module(mod)
    base_none = build_line(
        mod.affordance_items(gate_state, sites=None))
    print("LIVE:     " + live_line)
    print("NEW none: " + new_none)
    print("BASE none:" + base_none)
    out = {
        "live_gate_build_line": live_line,
        "new_in_process_build_line_sites_none": new_none,
        "base_in_process_build_line_sites_none": base_none,
        "live_matches_in_process_sites_none":
            live_line == new_none,
        "base_names_gate_sites_none":
            "CLOTHESMAKER" in base_none,
    }
    (HERE / "before-after.json").write_text(
        json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    ok = (live_line == new_none
          and "CLOTHESMAKER" not in base_none)
    print("OK" if ok else "MISMATCH")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
