"""Automatic candidate capture from worked deviations (R2-28).

Deviation detection (deviation.py) notices; reflection distils
the lesson; this module mints. A worked deviation becomes a
skill candidate only when every piece of evidence is in the
journal record itself -- nothing is invented to satisfy the
skills store's shape:

- fort identity: the planner journals ``fort`` (the status
  collect's fort_name, read from the game) and ``save_dir``
  with every ``suggestion_offered`` event;
- absolute tick: the same record carries ``abs_tick`` (the
  year*403200+year_tick clock), and the outcome verdict event
  carries its own tick+year, so the evidence tick range is
  [deviation tick, verdict tick] on one clock;
- metric evidence: the outcome tracker's before/peak read,
  already parsed by deviation.detect, strictly improving;
- the tactic: one deviating action that names a catalog
  action with only that action's real parameters (unknown
  parameters refuse the capture -- they are never dropped
  silently, because the stored sequence must be the tactic
  that actually ran);
- the model's stated reason, verbatim (a missing reason
  refuses: it is the only record of why the agent deviated).

A second worked deviation of the same pattern, verified by a
DISTINCT outcome verdict, records a second success and
promotes the candidate (skills.record_success). The same
verdict credited to two deviation ticks -- the tracker judges
a route, not an actor, so one verdict can credit several
ticks -- is one success, never two: capture dedupes by
outcome event id within a pass and by the recorded evidence
across passes.

Event tags (which briefing kinds the skill is relevant to)
are derived from the outcome route, never guessed from the
reason text: food routes tag ``low_food``, drink routes tag
``low_drink``, and the production routes that directly answer
a briefing tag it (coffins/slabs/cages/charcoal); anything
else tags nothing and is offered on demand only. Capture
breadth is the outcome tracker's breadth: survival ladders
plus the verification-only production routes (outcome.py).

Capture is idempotent: re-running reflection over the same
journal mints nothing twice and promotes nothing twice.
Refusals are reported per pattern with the reason named, so
the reflection lesson can say why no candidate was minted
instead of staying silent.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Optional

# Outcome need/route -> briefing kind the tactic is relevant
# to. Food/drink map by need; production routes (RR4-3) map
# only where the tactic directly answers that briefing
# (coffins for unburied dead, slabs for ghosts, cages for a
# jail shortage, charcoal for no fuel) -- every other
# production tactic tags nothing and is offered on demand,
# never guessed from the reason text.
_NEED_EVENTS = {"food": "low_food", "drink": "low_drink"}
_ROUTE_EVENTS = {"production:coffins": "unburied_dead",
                 "production:slabs": "ghost",
                 "production:cages": "jail_short",
                 "production:charcoal": "fuel_out"}
_METRIC_EVENTS = {"eat_now": "low_food", "meals": "low_food",
                  "drink": "low_drink",
                  "brewable_units": "low_drink",
                  "total_barrels": "low_drink",
                  "coffin_units": "unburied_dead",
                  "slab_items": "ghost",
                  "cage_items": "jail_short",
                  "charcoal_items": "fuel_out"}


def event_kinds_for(goal_key: Any, metric: Any) -> list[str]:
    """Briefing kinds a worked deviation is relevant to, from
    its outcome route (``food:gather``) or metric (``eat_now``).
    Empty when neither names a known need."""
    if isinstance(goal_key, str) and ":" in goal_key:
        kind = _ROUTE_EVENTS.get(goal_key) or _NEED_EVENTS.get(
            goal_key.split(":", 1)[0])
        if kind:
            return [kind]
    if isinstance(metric, str):
        kind = _METRIC_EVENTS.get(metric)
        if kind:
            return [kind]
    return []


def _params(action: str, kwargs: Any) -> tuple[Optional[dict], str]:
    params = kwargs
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            return None, "journal kwargs are not JSON"
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return None, "journal kwargs are not an object"
    from .catalog import describe
    spec = describe(action)
    if spec is None:
        return None, f"{action} is not a catalog action"
    legal = spec.get("params") or {}
    unknown = sorted(set(params) - set(legal))
    if unknown:
        return None, (f"params {unknown} are not parameters of "
                      f"{action}; refusing to drop them")
    return dict(params), ""


def candidate_name(action: str, params: dict, goal_key: Any,
                   suggestion_job: Any, metric: str) -> str:
    """Deterministic candidate name for one deviation pattern:
    the same tactic in the same context always mints (or
    finds) the same candidate, across reflection passes and
    daemon restarts."""
    slug = re.sub(r"[^a-z0-9]+", "-",
                  action.lower()).strip("-")[:32] or "action"
    digest = hashlib.sha256(json.dumps(
        [action, params, goal_key, suggestion_job, metric],
        sort_keys=True, default=str).encode()).hexdigest()[:10]
    return f"dev-{slug}-{digest}"


def candidate_payload(record: Any, action: Any
                      ) -> tuple[Optional[dict], str]:
    """(skills.record_candidate payload, "") for one worked
    deviation action, or (None, refusal reason). Pure: reads
    only the deviation record deviation.detect produced."""
    if not isinstance(record, dict) \
            or record.get("verdict") != "worked":
        return None, "deviation did not work"
    if not isinstance(action, dict) or action.get("ok") != 1:
        return None, "deviating action did not succeed"
    name_action = action.get("action")
    if not isinstance(name_action, str) or not name_action:
        return None, "deviating action has no name"
    fort = record.get("fort")
    save_dir = record.get("save_dir")
    fort = fort.strip() if isinstance(fort, str) \
        and fort.strip() else None
    save_dir = save_dir.strip() if isinstance(save_dir, str) \
        and save_dir.strip() else None
    if fort is None and save_dir is None:
        return None, ("journal records no fort identity for "
                      "this deviation (pre-capture record)")
    abs_tick = record.get("abs_tick")
    if isinstance(abs_tick, bool) \
            or not isinstance(abs_tick, int) or abs_tick < 0:
        return None, ("journal records no absolute tick for "
                      "this deviation (pre-capture record)")
    outcome = record.get("outcome")
    if not isinstance(outcome, dict):
        return None, "no outcome verdict evidence"
    metric = outcome.get("metric")
    if not isinstance(metric, dict) \
            or not isinstance(metric.get("metric"), str) \
            or not metric["metric"]:
        return None, "outcome verdict carries no metric read"
    before, peak = metric.get("before"), metric.get("peak")
    if isinstance(before, bool) or isinstance(peak, bool) \
            or not isinstance(before, (int, float)) \
            or not isinstance(peak, (int, float)) \
            or not peak > before:
        return None, (f"{metric['metric']} {before} -> {peak} "
                      "is not a strict improvement")
    outcome_tick = outcome.get("abs_tick")
    if isinstance(outcome_tick, bool) \
            or not isinstance(outcome_tick, int) \
            or outcome_tick < abs_tick:
        return None, ("outcome verdict has no absolute tick "
                      "at/after the deviation")
    reason = action.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        return None, "model stated no reason for the deviation"
    if len(reason) > 2000:
        return None, ("model reason longer than the skill "
                      "store limit; refusing to truncate it")
    params, refusal = _params(name_action, action.get("kwargs"))
    if params is None:
        return None, refusal
    goal_key = action.get("goal_key")
    suggestion_job = record.get("suggestion_job")
    fort_label = (f"{fort} ({save_dir})"
                  if fort and save_dir else fort or save_dir)
    if len(fort_label) > 200:
        return None, ("fort identity longer than the skill "
                      "store limit; refusing to truncate it")
    detail = outcome.get("detail")
    payload = {
        "name": candidate_name(name_action, params, goal_key,
                               suggestion_job, metric["metric"]),
        "sequence": [{"action": name_action, "params": params}],
        "preconditions": [
            f"the {suggestion_job} suggestion was in force and "
            "the model deviated from it",
            f"{metric['metric']} read {before} before the "
            "outcome window"],
        "verification": {
            "metric": metric["metric"], "direction": "higher",
            "description": (
                f"{metric['metric']} rises after {name_action} "
                "(outcome tracker before/peak read from the "
                "game)")},
        "reason": reason,
        "evidence": {
            "fort": fort_label,
            "tick_start": abs_tick, "tick_end": outcome_tick,
            "before": before, "after": peak,
            "note": (detail[:500] if isinstance(detail, str)
                     and detail.strip()
                     else "outcome_verified deviation")},
        "events": event_kinds_for(goal_key, metric["metric"]),
    }
    return payload, ""


def capture_worked(state_dir: Path,
                   deviations: Any) -> dict[str, Any]:
    """Mint/promote candidates for every worked deviation.

    Returns {minted, promoted, recorded, skipped} -- names for
    the first three, {name, reason} refusals for skipped.
    A corrupt skill store raises SkillError (loud, like every
    other reader); a per-candidate refusal is reported, never
    fatal to the pass."""
    from . import skills as skills_mod
    report: dict[str, Any] = {"minted": [], "promoted": [],
                              "recorded": [], "skipped": []}
    records = deviations.get("deviations") \
        if isinstance(deviations, dict) else None
    if not isinstance(records, list):
        return report
    worked = [r for r in records if isinstance(r, dict)
              and r.get("verdict") == "worked"]
    worked.sort(key=lambda r: (r.get("abs_tick")
                               if isinstance(r.get("abs_tick"),
                                             int) else -1,
                               (r.get("decision_ids") or [0])[0]
                               or 0))
    library = {r["name"]: r
               for r in skills_mod.list_skills(Path(state_dir))}
    # One outcome verdict is one success, however many
    # deviation ticks it credits.
    seen_outcomes: set[Any] = set()
    for record in worked:
        outcome = record.get("outcome") \
            if isinstance(record.get("outcome"), dict) else {}
        for action in record.get("actions") or []:
            payload, refusal = candidate_payload(record, action)
            if payload is None:
                report["skipped"].append(
                    {"name": None, "reason": refusal,
                     "action": (action.get("action")
                                if isinstance(action, dict)
                                else None)})
                continue
            name = payload["name"]
            event_id = outcome.get("event_id")
            outcome_key = (name, event_id) \
                if event_id is not None else None
            if outcome_key is not None \
                    and outcome_key in seen_outcomes:
                report["skipped"].append({
                    "name": name,
                    "reason": "same outcome verdict already "
                              "recorded for this candidate"})
                continue
            if outcome_key is not None:
                seen_outcomes.add(outcome_key)
            existing = library.get(name)
            evidence = payload["evidence"]
            try:
                if existing is None:
                    made = skills_mod.record_candidate(
                        Path(state_dir), payload)
                    library[name] = made
                    report["minted"].append(name)
                    continue
                if existing["sequence"] != payload["sequence"] \
                        or existing["verification"]["metric"] \
                        != payload["verification"]["metric"]:
                    report["skipped"].append({
                        "name": name,
                        "reason": "name already held by a "
                                  "different tactic"})
                    continue
                if any((e["fort"], e["tick_start"])
                       == (evidence["fort"],
                           evidence["tick_start"])
                       for e in existing["successes"]):
                    report["skipped"].append({
                        "name": name,
                        "reason": "success already recorded"})
                    continue
                if any(e["tick_end"] == evidence["tick_end"]
                       and e["before"] == evidence["before"]
                       and e["after"] == evidence["after"]
                       for e in existing["successes"]):
                    report["skipped"].append({
                        "name": name,
                        "reason": "same outcome verdict already "
                                  "recorded for this candidate"})
                    continue
                was = existing["status"]
                updated = skills_mod.record_success(
                    Path(state_dir), name, evidence)
                library[name] = updated
                report["recorded"].append(name)
                if was == "candidate" \
                        and updated["status"] == "skill":
                    report["promoted"].append(name)
            except skills_mod.SkillError as exc:
                report["skipped"].append(
                    {"name": name, "reason": str(exc)})
    return report
