#!/usr/bin/env python3
"""RA-1 live proof against the scratch stack (:131/5030/8806).

Collects the reports section from the live scratch DF and checks
every reporting path for weather/combat duplication:

1. render_text (observe.py) — the fixed path: each announcement
   prints exactly as many times as it occurs in the
   announcements list (a repeated weather text at two times is
   two announcements), and the Combat reports block contains no
   announcement duplicate and no weather/season line.
2. assembler._reports — snapshot Reports section: no "combat:"
   weather line, no duplicated announcement line.
3. Daemon bus journal (state/events.jsonl): report dedup_keys
   are unique (watcher + poll paths collapse to one event).

Before the fix, leg 1 printed every announcement twice (second
copy under "Combat reports") — see PROOF.md for the captured
before-render. Run with the main-checkout venv python while the
scratch stack is up; writes demo-result.json beside the scratch
state.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent.parent
SCRATCH = WORKTREE / "scratch" / "ra1-weather-combat-dup"
sys.path.insert(0, str(WORKTREE / "src"))


def main() -> int:
    from dfagent_harness.assembler import _reports
    from dfagent_harness.observe import (
        DFHackClient, collect, render_text)

    client = DFHackClient(port=5030)
    state = collect(client, sections=("status", "reports"))
    reps = state["reports"]
    anns = reps["announcements"]
    raw = reps["reports"]
    ann_keys = [(a["year"], a["time"], a["text"]) for a in anns]
    raw_keys = [(r["year"], r["time"], r["text"]) for r in raw]
    overlap = [k for k in raw_keys if k in set(ann_keys)]
    print(f"announcements={len(anns)} reports={len(raw)} "
          f"overlap={len(overlap)} identical={anns == raw}")
    for a in anns:
        print(f"  ann id={a.get('id')} t={a['time']} "
              f"{a.get('announcement_type')} {a['text']!r}")

    # Leg 1: render_text.
    text = render_text(state)
    print("--- render_text ---")
    print(text)
    counts = Counter(a["text"] for a in anns)
    for txt, n in counts.items():
        got = text.count(txt)
        assert got == n, f"{txt!r}: rendered {got}x, announced {n}x"
    combat_block = text.split("Combat reports", 1)[1]
    for a in anns:
        assert a["text"] not in combat_block, a["text"]
    print("leg1 render_text: no duplication, no weather-as-combat")

    # Leg 2: assembler snapshot Reports section.
    section, _summary = _reports(state)
    print("--- assembler _reports ---")
    print(section)
    assert "combat:" not in section or all(
        "raining" not in ln and "weather" not in ln.lower()
        and "summer" not in ln
        for ln in section.splitlines() if "combat:" in ln)
    for txt, n in counts.items():
        # Snapshot shows only the last MAX_REPORTS announcements;
        # a text may legitimately appear fewer times, never more
        # than announced, and never twice for one announcement.
        assert section.count(txt) <= n, txt
    print("leg2 assembler: no combat weather, no duplicate lines")

    # Leg 3: bus journal report dedup keys unique.
    events_path = SCRATCH / "state" / "events.jsonl"
    report_events = []
    for line in events_path.read_text().splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("type") == "report":
            report_events.append(e)
    keys = [e.get("dedup_key") for e in report_events]
    print(f"bus report events={len(report_events)} keys={keys}")
    assert len(keys) == len(set(keys)), "duplicate report events"
    print("leg3 bus journal: report events unique by dedup_key")

    result = {
        "announcements": len(anns), "reports": len(raw),
        "overlap": len(overlap), "identical": anns == raw,
        "render_counts": dict(counts),
        "bus_report_keys": keys,
        "tick": (state.get("status") or {}).get("year_tick"),
    }
    (SCRATCH / "demo-result.json").write_text(
        json.dumps(result, indent=2))
    print("DEMO-OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
