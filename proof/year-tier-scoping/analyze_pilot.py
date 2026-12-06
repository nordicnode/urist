#!/usr/bin/env python
"""Analyze a pilot run log (and optional continuation log): pace,
model cost, log growth, end state, and the year-tier verdicts on a
real driver log (year_validity must say 'not a year run' for a
7-day log; score_year_run must raise). Read-only; prints JSON.
Usage: <venv python> analyze_pilot.py <log> [<continuation-log>]
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

WT = Path("/home/mikey/urist-worktrees/year-tier-scoping")
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import year_tier as yt  # noqa: E402
from dfagent_harness.scoring import parse_run_log  # noqa: E402


def parse_ts(rec: dict) -> datetime | None:
    ts = rec.get("ts") or rec.get("time") or rec.get("timestamp")
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    if isinstance(ts, str):
        try:
            return datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def analyze(path: Path) -> dict:
    recs = [json.loads(l) for l in path.read_text().splitlines()
            if l.strip()]
    by_kind: dict[str, int] = {}
    for r in recs:
        by_kind[r.get("kind", "?")] = by_kind.get(r.get("kind", "?"), 0) + 1
    run = parse_run_log(path)
    starts = [r for r in recs if r.get("kind") == "run_start"]
    ends = [r for r in recs if r.get("kind") == "run_end"]
    snaps = [r for r in recs if r.get("kind") == "snapshot"]
    calls = [r for r in recs if r.get("kind") == "model_call"]
    # Snapshot records carry no "tick" field (the tick is only in
    # the snapshot text), so game days come from the run boundary
    # ticks: run_end tick minus the run's start_tick. The run ends
    # when the tick passes end_tick, so covered days routinely
    # exceed planned days.
    end_tick = ends[-1].get("tick") if ends else None
    start_tick = run.get("start_tick")
    game_days = None
    if isinstance(start_tick, int) and isinstance(end_tick, int):
        game_days = (end_tick - start_tick) / 1200.0
    lat = [c.get("latency_s") for c in calls
           if isinstance(c.get("latency_s"), (int, float))]
    prompt = [c.get("prompt_tokens") for c in calls
              if isinstance(c.get("prompt_tokens"), int)]
    completion = [c.get("completion_tokens") for c in calls
                  if isinstance(c.get("completion_tokens"), int)]
    t0 = parse_ts(starts[0]) if starts else None
    t1 = parse_ts(ends[-1]) if ends else (parse_ts(recs[-1]) if recs else None)
    wall_s = (t1 - t0).total_seconds() if t0 and t1 else None
    days = (run.get("days_planned") or 0)
    validity, validity_reason = yt.year_validity(run)
    try:
        yt.score_year_run(path)
        score_raised = False
    except ValueError as exc:
        score_raised = True
        score_err = str(exc)
    return {
        "log": str(path),
        "size_bytes": path.stat().st_size,
        "records": len(recs),
        "by_kind": by_kind,
        "days_planned": days,
        "start_tick": run.get("start_tick"),
        "end_tick": run.get("end_tick"),
        "snapshot_tick_first": None,  # snapshots carry no tick field
        "snapshot_tick_last": None,
        "game_days_covered": round(game_days, 2) if game_days else None,
        "wall_s": round(wall_s, 1) if wall_s else None,
        "seconds_per_game_day": (round(wall_s / game_days, 1)
                                 if wall_s and game_days else None),
        "projected_336d_hours": (round(wall_s / game_days * 336 / 3600, 1)
                                 if wall_s and game_days else None),
        "model_calls": len(calls),
        "model_latency_mean_s": (round(sum(lat) / len(lat), 1)
                                 if lat else None),
        "model_latency_max_s": (round(max(lat), 1) if lat else None),
        "prompt_tokens_total": sum(prompt) if prompt else None,
        "completion_tokens_total": sum(completion) if completion else None,
        "model_failures": run.get("model_failures"),
        "idle_ticks": run.get("idle_ticks"),
        "actions": len(run.get("actions") or []),
        "citizens_start": run.get("citizens_start"),
        "citizens_end": run.get("citizens_end"),
        "run_end": (ends[-1].get("reason") if ends else None),
        "year_validity": validity,
        "year_validity_reason": validity_reason,
        "score_year_run_raises": score_raised,
        "score_year_run_error": score_err if score_raised else None,
    }


def main() -> int:
    out = {}
    for arg in sys.argv[1:]:
        out[arg] = analyze(Path(arg))
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
