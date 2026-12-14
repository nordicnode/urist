"""Automatic deviation detection (R2-28 remainder, HARNESS_ROLE
6.2 step 1).

The skill library's capture route starts with noticing: the
model ignored the suggestion in force, the action it chose
instead succeeded, and the fort measurably improved on the
dimension that action addressed -- read from the game, never
asserted by the model. Until now nothing noticed; the run-log
review was the human step.

What makes it computable is the journal record this slice adds:
the planner journals one ``suggestion_offered`` daemon event per
tick a model decider could decide from (detail is JSON:
``{"suggestion": <text or null>, "job": <job or null>}``), so the
suggestion in force is part of the audit record instead of
living only in the snapshot text the model read. Detection is
then a pure read over journal rows:

- A model tick is the model-decider decision rows
  (``decider`` ``hal`` / ``llm:<model>``) assigned to the latest
  ``suggestion_offered`` event at the same game tick written
  before them. Rule / safety-net rows never count: the rule
  engine cannot deviate from its own suggestion, and a tick the
  model failed (rule fallback) is not a model tick. Rows with no
  preceding suggestion event (journals from before this record
  existed) are unassigned and never counted -- absence of the
  record is not evidence of deviation.
- The tick *followed* when any model row's job equals the
  suggestion's job (job-level matching, as in scoring: queueing
  brew via ``queue_job`` follows a "run the brew task"
  suggestion). It *deviated* when the suggestion named a job,
  the model acted, and no model row matches it. A suggestion
  with no extractable job, or no suggestion at all, is counted
  separately (``no_job`` / ``no_suggestion``) and is never a
  deviation: "acted where there was none" is most ticks, and
  calling it deviation would flood the signal. A model tick
  with no actions writes no rows and is invisible here -- idle
  deviation is a named limit, not silently zero.
- A deviating tick *worked* only on mechanical evidence: a
  deviating row with ``ok=1`` AND a later ``outcome_verified``
  event for the same (goal_key, action) route -- the outcome
  tracker's own before/peak metric read from the game
  (``drink:brew via task:brew: drink 509 -> peak 512 ...``,
  live journal shape). ``ok`` alone is not improvement. It
  *failed* when every deviating row failed, or the route's
  outcome verdict is ``outcome_failed`` with no verified one.
  Anything else is *pending*: the outcome window has not judged
  it, or the route carries no outcome expectation at all.

``detect(decisions, events)`` returns the per-tick records plus
the HARNESS_ROLE 8.2 aggregates (deviation rate, deviation
success rate) computed from the journal alone. Reflection turns
worked deviations into ``deviation_worked`` lessons carrying the
model's stated reason verbatim and the parsed metric evidence,
and capture.py mints a skill candidate from each worked
deviation whose record carries fort identity + absolute ticks
(a second distinct verdict promotes it).
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

# Explicit-action extraction, tried before scoring's prose
# patterns: a live suggestion names the catalog action
# ("queue_job brew at Still bldg_3", "run the brew task",
# "build_workshop kind=still ..."), and that name is the job.
# scoring.suggestion_job stays the eval-tier prose matcher; this
# is the journal-tier one, and the job it extracts is what gets
# journaled, so detection never re-parses prose.
_EXPLICIT_PATTERNS: list[tuple[str, Any]] = [
    (r"queue_job\s+([a-z][a-z0-9_]*)", lambda m: m.group(1)),
    (r"run the ([a-z][a-z0-9_]*) task", lambda m: m.group(1)),
    (r"build_workshop[^a-z]*kind\s*=\s*([a-z][a-z0-9_]*)",
     lambda m: f"build_{m.group(1)}"),
    (r"build a ([a-z][a-z0-9_]*) workshop",
     lambda m: f"build_{m.group(1)}"),
    (r"build a farm plot", lambda m: "build_farm_plot"),
    (r"designate_gather|gather (?:plants|shrubs)",
     lambda m: "gather"),
    (r"designate_chop|chop (?:trees|wood)", lambda m: "chop"),
    (r"designate_dig", lambda m: "dig"),
    (r"set_farm_crop", lambda m: "farm"),
]

# Journal action -> job, for the action forms the live journal
# actually carries (model rows, 2026-12-13: task:cook,
# designate_gather, queue_job, build_workshop, labor_toggle,
# dig_to_completion, ...). Anything unmapped is its own job: it
# matches only a suggestion naming that exact action.
_ACTION_JOBS = {
    "designate_gather": "gather",
    "designate_chop": "chop",
    "designate_dig": "dig",
    "dig_to_completion": "dig",
    "set_farm_crop": "farm",
}

# outcome_verified / outcome_failed detail, live shape:
# "drink:brew via task:brew: drink 509 -> peak 512 within
# window (deadline 424218347)" /
# "food:gather via task:gather: eat_now never rose above 2 in
# 3600 ticks (peak 2, now 2) -- ...".
_OUTCOME_RE = re.compile(r"^(\S+) via (\S+): (.*)$", re.DOTALL)
# outcome_expected detail, live shape: "food:gather via
# task:gather (task:gather:f40fc3c5): expect eat_now > 32 by
# tick 50504923" -- the parenthetical is the route key the
# decision row carries as goal_key when the model proposed a
# composed task (external-decider rows hash it), while the
# verdict events name the need goal (food:gather). Matching
# verdicts to rows needs this bridge or no composed-task
# deviation can ever verify.
_EXPECTED_RE = re.compile(
    r"^(\S+) via (\S+) \(([^)]+)\): expect ")
_METRIC_RE = re.compile(
    r"^([a-z][a-z0-9_]*) (-?\d+(?:\.\d+)?) -> peak "
    r"(-?\d+(?:\.\d+)?)\b")


def suggestion_job(text: Any) -> Optional[str]:
    """The job a suggestion names, or None when it names none
    extractable. Explicit catalog-action forms first, then
    scoring's prose patterns (brew/gather/cook/...)."""
    if not isinstance(text, str) or not text.strip():
        return None
    low = text.lower()
    # Earliest mention wins: the live still suggestion names
    # build_workshop kind=still first and queue_job brew later
    # ("Only then queue_job brew") -- pattern order alone
    # extracted brew, the second step, as the job in force.
    best = None
    for pattern, job in _EXPLICIT_PATTERNS:
        match = re.search(pattern, low)
        if match and (best is None or match.start() < best[0]):
            best = (match.start(), job(match))
    if best is not None:
        return best[1]
    from .scoring import suggestion_job as _prose_job
    return _prose_job(text)


def action_job(action: Any, kwargs: Any) -> Optional[str]:
    """The job a journal decision row ran, or None for a row
    with no usable action name."""
    if not isinstance(action, str) or not action:
        return None
    name = action.lower()
    if name.startswith("task:"):
        return name[len("task:"):].strip() or None
    params = kwargs
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            params = None
    if not isinstance(params, dict):
        params = {}
    if name == "queue_job":
        job = params.get("job")
        return job.lower() if isinstance(job, str) and job else None
    if name == "build_workshop":
        kind = params.get("kind")
        return (f"build_{kind.lower()}"
                if isinstance(kind, str) and kind else None)
    return _ACTION_JOBS.get(name, name)


def _is_model_row(row: dict[str, Any]) -> bool:
    decider = row.get("decider")
    return decider == "hal" or (
        isinstance(decider, str) and decider.startswith("llm:"))


def _at(row: dict[str, Any]) -> float:
    at = row.get("at")
    return at if isinstance(at, (int, float)) \
        and not isinstance(at, bool) else 0.0


def _parse_suggestion(event: dict[str, Any]) -> Optional[dict]:
    detail = event.get("detail")
    if not isinstance(detail, str):
        return None
    try:
        parsed = json.loads(detail)
    except ValueError:
        return None
    if not isinstance(parsed, dict) or set(parsed) - {
            "suggestion", "job", "fort", "save_dir", "abs_tick"}:
        return None
    suggestion, job = parsed.get("suggestion"), parsed.get("job")
    if suggestion is not None and not isinstance(suggestion, str):
        return None
    if job is not None and not isinstance(job, str):
        return None
    fort, save_dir = parsed.get("fort"), parsed.get("save_dir")
    for value in (fort, save_dir):
        if value is not None and (not isinstance(value, str)
                                  or not value.strip()
                                  or len(value) > 200):
            return None
    abs_tick = parsed.get("abs_tick")
    if abs_tick is not None and (isinstance(abs_tick, bool)
                                 or not isinstance(abs_tick, int)
                                 or abs_tick < 0):
        return None
    return {"event_id": event.get("id"), "tick": event.get("tick"),
            "at": _at(event), "suggestion": suggestion, "job": job,
            "fort": fort, "save_dir": save_dir,
            "abs_tick": abs_tick}


def _event_abs_tick(event: dict[str, Any]) -> Optional[int]:
    """Absolute tick from a journal event's tick+year columns,
    or None when either half is missing/malformed (pre-year
    rows, hand-written fixtures). Never guessed."""
    from .clock import absolute_tick
    year, tick = event.get("year"), event.get("tick")
    if isinstance(year, bool) or isinstance(tick, bool) \
            or not isinstance(year, int) \
            or not isinstance(tick, int):
        return None
    try:
        return absolute_tick(year, tick)
    except (TypeError, ValueError):
        return None


def _parse_outcome(event: dict[str, Any]) -> Optional[dict]:
    detail = event.get("detail")
    if not isinstance(detail, str):
        return None
    match = _OUTCOME_RE.match(detail.strip())
    if not match:
        return None
    goal_key, action, rest = match.groups()
    metric = None
    mm = _METRIC_RE.match(rest.strip())
    if mm:
        metric = {"metric": mm.group(1),
                  "before": float(mm.group(2)),
                  "peak": float(mm.group(3))}
        for field in ("before", "peak"):
            if metric[field].is_integer():
                metric[field] = int(metric[field])
    return {"kind": event.get("kind"), "goal_key": goal_key,
            "action": action, "detail": detail.strip(),
            "at": _at(event), "metric": metric,
            "event_id": event.get("id"),
            "abs_tick": _event_abs_tick(event)}


def detect(decisions: list[dict[str, Any]],
           events: list[dict[str, Any]]) -> dict[str, Any]:
    """Deviation records + aggregates over journal rows.

    ``decisions`` / ``events`` are journal row dicts (id, at,
    tick, action, goal_key, ok, kwargs, reason, decider /
    id, at, tick, kind, detail). Malformed rows are skipped,
    never guessed at. Pure: no I/O, no writes."""
    suggestions = []
    outcomes = []
    route_keys: dict[tuple, set] = {}
    for event in events or []:
        if not isinstance(event, dict):
            continue
        if event.get("kind") == "suggestion_offered":
            parsed = _parse_suggestion(event)
            if parsed is not None:
                suggestions.append(parsed)
        elif event.get("kind") in ("outcome_verified",
                                   "outcome_failed"):
            parsed = _parse_outcome(event)
            if parsed is not None:
                outcomes.append(parsed)
        elif event.get("kind") == "outcome_expected":
            detail = event.get("detail")
            if isinstance(detail, str):
                match = _EXPECTED_RE.match(detail.strip())
                if match:
                    route_keys.setdefault(
                        (match.group(1), match.group(2)),
                        set()).add(match.group(3))
    suggestions.sort(key=lambda s: s["at"])

    # Assign each model row to the latest suggestion event at
    # the same game tick written before it. The planner journals
    # the suggestion before deciding, so the tick's rows all
    # follow it; a second model tick at the same game tick gets
    # its own, later event.
    by_tick: dict[Any, list[dict[str, Any]]] = {}
    for cand in suggestions:
        by_tick.setdefault(cand["tick"], []).append(cand)
    by_suggestion: dict[int, list[dict[str, Any]]] = {}
    unassigned = 0
    for row in decisions or []:
        if not isinstance(row, dict) or not _is_model_row(row):
            continue
        owner = None
        for cand in by_tick.get(row.get("tick"), []):
            if cand["at"] <= _at(row) + 0.001:
                owner = cand
            else:
                break
        if owner is None:
            unassigned += 1
            continue
        by_suggestion.setdefault(id(owner), []).append(row)
    owner_by_id = {id(s): s for s in suggestions}

    records = []
    counts = {"model_ticks": 0, "followed": 0, "deviated": 0,
              "worked": 0, "failed": 0, "pending": 0,
              "no_suggestion": 0, "no_job": 0,
              "unassigned_model_rows": unassigned}
    for owner_id, rows in by_suggestion.items():
        owner = owner_by_id[owner_id]
        rows = sorted(rows, key=lambda r: (r.get("id") or 0))
        counts["model_ticks"] += 1
        if owner["suggestion"] is None:
            counts["no_suggestion"] += 1
            continue
        if owner["job"] is None:
            counts["no_job"] += 1
            continue
        jobs = [action_job(r.get("action"), r.get("kwargs"))
                for r in rows]
        if owner["job"] in jobs:
            counts["followed"] += 1
            continue
        counts["deviated"] += 1
        deviating = [r for r, job in zip(rows, jobs)
                     if job != owner["job"]]
        # First outcome verdict per deviating route decides
        # that route: a verified verdict credits the deviation,
        # a failed verdict first means a later same-route
        # success (maybe the rule engine's) does not.
        verdict, evidence = "pending", None
        route_verdicts = []
        for row in deviating:
            if row.get("ok") != 1:
                continue
            later = [o for o in outcomes
                     if o["action"] == row.get("action")
                     and (o["goal_key"] == row.get("goal_key")
                          or row.get("goal_key") in route_keys.get(
                              (o["goal_key"], o["action"]), ()))
                     and o["at"] > _at(row)]
            if later:
                first = min(later, key=lambda o: o["at"])
                route_verdicts.append(first)
                if first["kind"] == "outcome_verified" \
                        and evidence is None:
                    evidence = first
        if evidence is not None:
            verdict = "worked"
        elif route_verdicts or all(
                r.get("ok") == 0 for r in deviating):
            verdict = "failed"
        counts[verdict] += 1
        records.append({
            "tick": owner["tick"],
            "fort": owner.get("fort"),
            "save_dir": owner.get("save_dir"),
            "abs_tick": owner.get("abs_tick"),
            "suggestion": owner["suggestion"],
            "suggestion_job": owner["job"],
            "verdict": verdict,
            "decision_ids": [r.get("id") for r in deviating],
            "actions": [{
                "id": r.get("id"), "action": r.get("action"),
                "goal_key": r.get("goal_key"), "ok": r.get("ok"),
                "job": job,
                "reason": r.get("reason"),
                "kwargs": r.get("kwargs"),
            } for r, job in zip(rows, jobs)
                if job != owner["job"]],
            "outcome": ({"detail": evidence["detail"],
                         "metric": evidence["metric"],
                         "event_id": evidence.get("event_id"),
                         "abs_tick": evidence.get("abs_tick")}
                        if evidence else None),
        })
    records.sort(key=lambda r: (r["decision_ids"][0] or 0)
                 if r["decision_ids"] else 0)
    judged = counts["followed"] + counts["deviated"]
    counts["deviation_rate"] = (
        round(counts["deviated"] / judged, 4) if judged else None)
    counts["deviation_success_rate"] = (
        round(counts["worked"] / counts["deviated"], 4)
        if counts["deviated"] else None)
    return {"counts": counts, "deviations": records}
