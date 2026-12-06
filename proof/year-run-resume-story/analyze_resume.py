#!/usr/bin/env python
"""Verify a resumed run log: the join is ONE run.

Checks, on a driver run log that was split (killed) and resumed
with --resume:
  - exactly one run_start (the original: days_planned, model) and
    exactly one start_tick (the original start/end ticks);
  - every run_resume boundary records prev_last_tick,
    resume_tick and tick_gap, and resume_tick >= prev_last_tick
    (no tick lost — a rewind would have been refused);
  - tick_no is strictly increasing across the join (no
    decision-log join collision);
  - the final run_end's actions_taken / idle_ticks equal the
    counts of action / idle_tick records in the whole log;
  - parse_run_log reads the original days_planned / start_tick;
  - score_year_run behaviour: raises for a short run (the 336
    guard intact), accepts a 336-day joined log (no raise);
    year_validity for the joined log;
  - decision density across the join (model_turn records per
    game day covered) and model cost (calls, latency, tokens).

Usage: <venv python> analyze_resume.py <log> [more logs...]
Read-only; prints JSON.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

WT = Path("/home/mikey/urist-worktrees/year-run-resume-story")
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import year_tier as yt  # noqa: E402
from dfagent_harness.scoring import parse_run_log  # noqa: E402


def parse_ts(rec: dict) -> datetime | None:
    ts = rec.get("ts")
    if isinstance(ts, str):
        try:
            return datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def analyze(path: Path) -> dict:
    recs = [json.loads(line) for line in path.read_text().splitlines()
            if line.strip()]
    run = parse_run_log(path)
    starts = [r for r in recs if r.get("kind") == "run_start"]
    start_ticks = [r for r in recs if r.get("kind") == "start_tick"]
    resumes = [r for r in recs if r.get("kind") == "run_resume"]
    ends = [r for r in recs if r.get("kind") == "run_end"]
    turns = [r for r in recs if r.get("kind") == "model_turn"]
    calls = [r for r in recs if r.get("kind") == "model_call"]
    actions = [r for r in recs if r.get("kind") == "action"]
    idles = [r for r in recs if r.get("kind") == "idle_tick"]
    # Tick-number continuity: tick_no must never go backwards
    # across the join (a resumed segment restarting at 1 would
    # collide in the model_turn_by_tick / model_calls_by_tick
    # joins).
    tick_nos = [r.get("tick_no") for r in recs
                if isinstance(r.get("tick_no"), int)]
    tick_no_monotonic = all(b >= a for a, b in zip(tick_nos, tick_nos[1:]))
    # Continuity at each boundary: resume_tick >= prev_last_tick.
    boundaries = [{
        "prev_last_tick": r.get("prev_last_tick"),
        "resume_tick": r.get("resume_tick"),
        "tick_gap": r.get("tick_gap"),
        "continuous": (isinstance(r.get("resume_tick"), int)
                       and isinstance(r.get("prev_last_tick"), int)
                       and r["resume_tick"] >= r["prev_last_tick"]),
    } for r in resumes]
    end_tick = ends[-1].get("tick") if ends else None
    start_tick = run.get("start_tick")
    game_days = None
    if isinstance(start_tick, int) and isinstance(end_tick, int):
        game_days = (end_tick - start_tick) / 1200.0
    t0 = parse_ts(starts[0]) if starts else None
    t1 = parse_ts(ends[-1]) if ends else (parse_ts(recs[-1])
                                          if recs else None)
    wall_s = (t1 - t0).total_seconds() if t0 and t1 else None
    lat = [c.get("latency_s") for c in calls
           if isinstance(c.get("latency_s"), (int, float))]
    prompt = [c.get("prompt_tokens") for c in calls
              if isinstance(c.get("prompt_tokens"), int)]
    completion = [c.get("completion_tokens") for c in calls
                  if isinstance(c.get("completion_tokens"), int)]
    validity, validity_reason = yt.year_validity(run)
    try:
        scored = yt.score_year_run(path)
        score_raised = False
        score_err = None
        score_days_lasted = scored.get("days_lasted")
        score_validity = scored.get("validity")
    except ValueError as exc:
        score_raised = True
        score_err = str(exc)
        score_days_lasted = None
        score_validity = None
    return {
        "log": str(path),
        "size_bytes": path.stat().st_size,
        "records": len(recs),
        "one_run_start": len(starts) == 1,
        "run_start_days": starts[0].get("days") if starts else None,
        "one_start_tick": len(start_ticks) == 1,
        "start_tick": start_tick,
        "end_tick": run.get("end_tick"),
        "model": run.get("model"),
        "resume_boundaries": boundaries,
        "tick_no_monotonic": tick_no_monotonic,
        "max_tick_no": max(tick_nos) if tick_nos else None,
        "run_end": (ends[-1].get("reason") if ends else None),
        "run_end_tick": end_tick,
        "game_days_covered": round(game_days, 2) if game_days else None,
        "wall_s": round(wall_s, 1) if wall_s else None,
        "seconds_per_game_day": (round(wall_s / game_days, 1)
                                 if wall_s and game_days else None),
        "actions_logged": len(actions),
        "run_end_actions_taken": (ends[-1].get("actions_taken")
                                  if ends else None),
        "actions_count_match": (
            bool(ends) and ends[-1].get("actions_taken") == len(actions)),
        "idle_ticks_logged": len(idles),
        "run_end_idle_ticks": (ends[-1].get("idle_ticks")
                              if ends else None),
        "idle_count_match": (
            bool(ends) and ends[-1].get("idle_ticks") == len(idles)),
        "model_turns": len(turns),
        "decision_density_per_day": (
            round(len(turns) / game_days, 2)
            if game_days else None),
        "model_calls": len(calls),
        "model_latency_mean_s": (round(sum(lat) / len(lat), 1)
                                 if lat else None),
        "model_latency_max_s": (round(max(lat), 1) if lat else None),
        "prompt_tokens_total": sum(prompt) if prompt else None,
        "completion_tokens_total": (sum(completion)
                                    if completion else None),
        "model_failures": run.get("model_failures"),
        "citizens_start": run.get("citizens_start"),
        "citizens_end": run.get("citizens_end"),
        "wealth_start": run.get("wealth_start"),
        "wealth_end": run.get("wealth_end"),
        "year_validity": validity,
        "year_validity_reason": validity_reason,
        "score_year_run_raises": score_raised,
        "score_year_run_error": score_err,
        "score_days_lasted": score_days_lasted,
        "score_validity": score_validity,
    }


def main() -> int:
    out = {}
    for arg in sys.argv[1:]:
        out[arg] = analyze(Path(arg))
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
