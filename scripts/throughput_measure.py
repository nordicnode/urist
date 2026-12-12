#!/usr/bin/env python3
"""throughput_measure — read-only cost/throughput numbers from a journal.

The THR-B/D/E measurement pass (2026-12-12) sized the throughput
steps from actual journal data instead of code-traced estimates.
This script is that measurement, reproducible: point it at one or
more ``journal.db`` files (opened ``mode=ro`` — it never writes,
never touches the game or the daemon) and it prints, per journal:

- decision/status/decider counts and planner-tick groups
  (contiguous rows sharing year+game-tick; consecutive planner
  ticks on a frozen game tick merge into one group — the journal
  has no planner-tick id on decision rows, which is exactly the
  limit the tick_timing counts added alongside this script
  address going forward);
- budget evidence: executed-per-group distribution, groups with
  2 survival + >=1 other executed (step B bar 1), deferred rows
  by budget text;
- deferred ages reconstructed from successive deferred rows of
  the same goal_key (rows journaled before 2026-12-12 carry no
  age_ticks detail; newer rows do, and the count of each is
  reported);
- took_ms by action (executed and failed separately; task:*
  composed tasks split out — they wait for completion and are
  not comparable to act() calls);
- tick_timing / collect_timing / model_call_timing phase and
  duration splits, including how many timing rows carry a NULL
  game tick (unjoinable except by timestamp).

    .venv/bin/python scripts/throughput_measure.py \
        ~/.config/df-agent-harness-scratch-s2/journal.db

Malformed rows (unparseable detail JSON, non-int took_ms) are
counted and skipped, never a crash: the journal is untrusted
input to this reader, same rule as every other journal reader.
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import sqlite3
import statistics
import sys
from pathlib import Path
from typing import Any


def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile; None on an empty sample."""
    if not values:
        return None
    ordered = sorted(values)
    rank = math.ceil(pct / 100 * len(ordered))
    return ordered[max(0, min(len(ordered) - 1, rank - 1))]


def summarize(values: list[float]) -> dict[str, Any]:
    """n/median/p90/p95/max/mean for one sample (empty -> n=0)."""
    clean = [v for v in values
             if isinstance(v, (int, float))
             and not isinstance(v, bool)]
    if not clean:
        return {"n": 0}
    return {
        "n": len(clean),
        "median": statistics.median(clean),
        "p90": percentile(clean, 90),
        "p95": percentile(clean, 95),
        "max": max(clean),
        "mean": statistics.mean(clean),
    }


def _is_survival(row: dict[str, Any]) -> bool:
    """Step B's survival set: threat P1 + needs P1/P2 (static)."""
    return ((row.get("domain") == "threat"
             and row.get("priority") == 1)
            or (row.get("domain") == "needs"
                and row.get("priority") in (1, 2)))


def planner_groups(rows: list[dict[str, Any]]) -> list[list[dict]]:
    """Contiguous decision rows sharing (year, game tick)."""
    groups: list[list[dict]] = []
    for row in rows:
        if groups and groups[-1][0].get("year") == row.get("year") \
                and groups[-1][0].get("tick") == row.get("tick"):
            groups[-1].append(row)
        else:
            groups.append([row])
    return groups


def _detail(event: dict[str, Any]) -> dict[str, Any] | None:
    raw = event.get("detail")
    if not isinstance(raw, str):
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def measure(path: Path) -> dict[str, Any]:
    """All measurements for one journal.db, opened read-only."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in con.execute(
            "SELECT * FROM decisions ORDER BY id")]
        events = [dict(r) for r in con.execute(
            "SELECT * FROM daemon_events ORDER BY id")]
    finally:
        con.close()

    groups = planner_groups(rows)
    executed_per = [sum(1 for r in g if r.get("status") == "executed")
                    for g in groups]
    deferred = [r for r in rows if r.get("status") == "deferred"]

    # Deferred ages from successive deferred rows of one goal.
    last_seen: dict[str, tuple[Any, Any]] = {}
    repeat_ages: list[float] = []
    detail_ages = 0
    for row in rows:
        if row.get("status") != "deferred":
            continue
        detail = _detail(row)
        if detail is not None and isinstance(
                detail.get("age_ticks"), int):
            detail_ages += 1
        key = row.get("goal_key")
        if not isinstance(key, str):
            continue
        prev = last_seen.get(key)
        if prev is not None and prev[0] == row.get("year") \
                and isinstance(prev[1], int) \
                and isinstance(row.get("tick"), int) \
                and row["tick"] >= prev[1]:
            repeat_ages.append(row["tick"] - prev[1])
        last_seen[key] = (row.get("year"), row.get("tick"))

    took: dict[str, dict[str, Any]] = {}
    for status in ("executed", "failed"):
        by_action: dict[str, list[float]] = collections.defaultdict(list)
        for row in rows:
            if row.get("status") == status \
                    and isinstance(row.get("took_ms"), int) \
                    and not isinstance(row.get("took_ms"), bool):
                by_action[str(row.get("action"))].append(row["took_ms"])
        took[status] = {
            action: summarize(values)
            for action, values in sorted(
                by_action.items(), key=lambda kv: -len(kv[1]))}
        took[status]["ALL"] = summarize(
            [v for values in by_action.values() for v in values])
        took[status]["task:*"] = summarize(
            [v for a, values in by_action.items()
             if a.startswith("task:") for v in values])
        took[status]["non-task"] = summarize(
            [v for a, values in by_action.items()
             if not a.startswith("task:") for v in values])

    timing: dict[str, Any] = {}
    for kind in ("tick_timing", "collect_timing", "model_call_timing"):
        selected = [e for e in events if e.get("kind") == kind]
        details = [d for d in (_detail(e) for e in selected)
                   if d is not None]
        entry: dict[str, Any] = {
            "n": len(selected),
            "tick_null": sum(1 for e in selected
                             if e.get("tick") is None),
            "malformed_detail": len(selected) - len(details),
        }
        if kind == "tick_timing":
            for phase in ("total_ms", "collect_ms",
                          "pre_snapshot_ms", "snapshot_ms",
                          "derive_ms", "planner_ms", "tail_ms"):
                entry[phase] = summarize(
                    [d[phase] for d in details
                     if isinstance(d.get(phase), (int, float))])
        elif kind == "collect_timing":
            entry["took_ms"] = summarize(
                [d["took_ms"] for d in details
                 if isinstance(d.get("took_ms"), (int, float))])
            sections: dict[str, list[float]] = \
                collections.defaultdict(list)
            for d in details:
                section_ms = d.get("section_ms")
                if isinstance(section_ms, dict):
                    for name, value in section_ms.items():
                        if isinstance(value, (int, float)):
                            sections[str(name)].append(value)
            entry["section_ms"] = {
                name: summarize(values)
                for name, values in sorted(
                    sections.items(),
                    key=lambda kv: -(statistics.median(kv[1])
                                     if kv[1] else 0))}
        else:
            by_model: dict[str, list[float]] = \
                collections.defaultdict(list)
            for d in details:
                if isinstance(d.get("duration_ms"), (int, float)):
                    by_model[f"{d.get('model')}/{d.get('outcome')}/"
                             f"{d.get('kind')}"].append(
                                 d["duration_ms"])
            entry["by_model_outcome"] = {
                name: summarize(values)
                for name, values in sorted(
                    by_model.items(), key=lambda kv: -len(kv[1]))}
            entry["detail_keys"] = sorted(
                {k for d in details for k in d})
        timing[kind] = entry

    return {
        "journal": str(path),
        "decisions": len(rows),
        "events": len(events),
        "status": dict(collections.Counter(
            str(r.get("status")) for r in rows)),
        "decider": dict(collections.Counter(
            str(r.get("decider")) for r in rows)),
        "planner_groups": len(groups),
        "executed_per_group": dict(sorted(
            collections.Counter(executed_per).items())),
        "groups_2survival_plus_other": sum(
            1 for g in groups
            if sum(1 for r in g if r.get("status") == "executed"
                   and _is_survival(r)) >= 2
            and sum(1 for r in g if r.get("status") == "executed"
                    and not _is_survival(r)) >= 1),
        "groups_over_3_executed": sum(
            1 for n in executed_per if n > 3),
        "deferred_rows": len(deferred),
        "deferred_by_result": dict(collections.Counter(
            str(r.get("result")) for r in deferred)),
        "deferred_with_age_detail": detail_ages,
        "deferred_repeat_age_ticks": summarize(repeat_ages),
        "threat_rows": sum(1 for r in rows
                           if r.get("domain") == "threat"),
        "took_ms": took,
        "timing": timing,
    }


def _fmt(summary: dict[str, Any]) -> str:
    if not summary.get("n"):
        return "n=0"
    return (f"n={summary['n']} med={summary['median']:.0f} "
            f"p90={summary['p90']:.0f} p95={summary['p95']:.0f} "
            f"max={summary['max']:.0f} mean={summary['mean']:.0f}")


def render(report: dict[str, Any]) -> str:
    lines = [
        f"== {report['journal']}",
        f"decisions={report['decisions']} events={report['events']} "
        f"planner_groups={report['planner_groups']}",
        f"status={report['status']}",
        f"decider={report['decider']}",
        f"executed/group={report['executed_per_group']} "
        f"groups_2survival+other="
        f"{report['groups_2survival_plus_other']} "
        f"groups_over_3_executed={report['groups_over_3_executed']}",
        f"deferred_rows={report['deferred_rows']} "
        f"with_age_detail={report['deferred_with_age_detail']} "
        f"repeat_age_ticks={_fmt(report['deferred_repeat_age_ticks'])}",
        f"deferred_by_result={report['deferred_by_result']}",
        f"threat_rows={report['threat_rows']}",
    ]
    for status in ("executed", "failed"):
        lines.append(f"-- took_ms {status}")
        for action, summary in report["took_ms"][status].items():
            if summary.get("n", 0) >= 3 or action in (
                    "ALL", "task:*", "non-task"):
                lines.append(f"   {action}: {_fmt(summary)}")
    for kind, entry in report["timing"].items():
        lines.append(
            f"-- {kind} n={entry['n']} tick_null={entry['tick_null']} "
            f"malformed_detail={entry['malformed_detail']}")
        for key, value in entry.items():
            if isinstance(value, dict) and "n" in value:
                lines.append(f"   {key}: {_fmt(value)}")
            elif isinstance(value, dict):
                for name, summary in value.items():
                    if isinstance(summary, dict) \
                            and summary.get("n", 0) >= 3:
                        lines.append(f"   {name}: {_fmt(summary)}")
            elif key == "detail_keys":
                lines.append(f"   detail_keys={value}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journals", nargs="+", type=Path,
                        help="journal.db paths (opened read-only)")
    parser.add_argument("--json", action="store_true",
                        help="emit the full report as JSON")
    args = parser.parse_args(argv)
    reports = [measure(path) for path in args.journals]
    if args.json:
        print(json.dumps(reports, indent=2, sort_keys=True))
    else:
        for report in reports:
            print(render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
