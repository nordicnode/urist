"""Skill library: verified reusable action sequences (R2-28 first slice).

GOAL step 6 / docs/HARNESS_ROLE.md section 6.2 define the capture
route: a tactic that worked is recorded as a *candidate* skill --
a named action sequence over the typed catalog, with preconditions,
a verification check, and success evidence attached -- and becomes
a *skill* only after a second live verified success on a different
run or fort state. One success is a story; two is a skill. A
candidate that fails on re-test is dropped, not kept as a lesson
(that is the mistake ledger's job). Skills are DATA, never runtime
codegen, and are offered on demand (GET /v1/skills) as an option
with its evidence, and pre-fetched on relevant events
(GET /v1/skills?event=<kind>, promoted skills only) -- never
injected into the snapshot as an instruction or a suggestion.

This module is that store and its rules, nothing more:

- ``record_candidate(state_dir, payload)`` validates and persists
  a candidate with its first success evidence. The sequence must
  name real catalog actions with only their real parameters
  (required ones present), so a stored skill can never name an
  action the harness does not have.
- ``record_success(state_dir, name, evidence)`` appends a further
  verified success; the second distinct one promotes the
  candidate to a skill. A repeat of the same (fort, tick_start)
  is refused -- the same success counted twice is not a second
  success.
- ``record_failure(state_dir, name, evidence)`` records a re-test
  that did not improve the verification metric: a candidate is
  dropped (removed), a promoted skill keeps the failure on its
  record and stays a skill.
- ``list_skills`` / ``get_skill`` read the store back.
- ``prefetch_for_event(state_dir, event_kind)`` is the event
  offering: promoted skills whose capture declared that event
  kind relevant (the optional ``events`` list on the candidate,
  validated against the briefing kinds in briefings.BRIEFINGS --
  the kinds attention items actually carry). Candidates are
  never pre-fetched: one success is not yet a skill to offer
  unasked. Records captured before event tags existed load with
  ``events: []`` and are simply never pre-fetched.

Evidence is mechanical, not asserted: every success carries the
verification metric's before/after values read from the game, and
the store refuses evidence whose after value does not strictly
improve on the before value in the verification's direction.
What the store cannot do is check that the caller really read
those values from the game -- that honesty is the capture
caller's, the same trust boundary as every other journal write.
Automatic deviation detection + candidate capture are built
(deviation.py + capture.py, driven by reflection): a worked
deviation mints a candidate through record_candidate here, a
second distinct verdict promotes through record_success, and
promoted skills fold into attention briefings for their
declared event kinds. This module stays the store and its
rules; capture honesty (fort identity, absolute ticks, metric
evidence, verbatim reason) is capture.py's gate.
Reflection/dreaming lives in reflection.py: repeated-success
proposals still cannot capture (the journal holds no
before/after metric read for them), only worked deviations can.

Persistence: ``<state_dir>/skills.json``, written atomically
(temp sibling + rename). A missing file is an empty library; a
corrupt or internally inconsistent file fails loudly by name --
silently treating it as empty would discard verified skills.
"""
from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any

STORE_VERSION = 1
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_METRIC_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,63}$")
_DIRECTIONS = ("higher", "lower")
_STATUSES = ("candidate", "skill")


class SkillError(ValueError):
    """A skill record or operation was refused."""


class SkillConflict(SkillError):
    """The named skill already exists."""


class SkillNotFound(SkillError):
    """No skill or candidate with that name."""


def _is_number(value: Any) -> bool:
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value))


def _check_text(value: Any, field: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SkillError(f"{field} must be a non-empty string")
    if len(value) > limit:
        raise SkillError(f"{field} is longer than {limit} chars")
    return value


def _check_json_value(value: Any, field: str, depth: int = 0) -> None:
    if depth > 4:
        raise SkillError(f"{field} is nested too deeply")
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, str):
        if len(value) > 500:
            raise SkillError(f"{field} string longer than 500 chars")
        return
    if _is_number(value):
        return
    if isinstance(value, list):
        if len(value) > 64:
            raise SkillError(f"{field} list longer than 64 items")
        for item in value:
            _check_json_value(item, field, depth + 1)
        return
    if isinstance(value, dict):
        if len(value) > 32:
            raise SkillError(f"{field} object larger than 32 keys")
        for key, item in value.items():
            if not isinstance(key, str):
                raise SkillError(f"{field} has a non-string key")
            _check_json_value(item, field, depth + 1)
        return
    raise SkillError(
        f"{field} holds a non-JSON value {type(value).__name__}")


def _validate_sequence(value: Any) -> list[dict[str, Any]]:
    from .catalog import describe

    if not isinstance(value, list) or not 1 <= len(value) <= 20:
        raise SkillError("sequence must be a list of 1-20 steps")
    steps = []
    for i, step in enumerate(value):
        if not isinstance(step, dict) \
                or set(step) - {"action", "params"}:
            raise SkillError(
                f"sequence[{i}] must be an object with action/params")
        action = step.get("action")
        if not isinstance(action, str) or not action:
            raise SkillError(f"sequence[{i}].action must be a string")
        spec = describe(action)
        if spec is None:
            raise SkillError(
                f"sequence[{i}].action {action!r} is not a catalog "
                "action")
        params = step.get("params", {})
        if not isinstance(params, dict):
            raise SkillError(f"sequence[{i}].params must be an object")
        legal = spec.get("params") or {}
        unknown = sorted(set(params) - set(legal))
        if unknown:
            raise SkillError(
                f"sequence[{i}] params {unknown} are not parameters "
                f"of {action}")
        missing = sorted(
            name for name, info in legal.items()
            if isinstance(info, dict) and info.get("required")
            and name not in params)
        if missing:
            raise SkillError(
                f"sequence[{i}] is missing required {action} "
                f"params {missing}")
        for key, item in params.items():
            _check_json_value(item, f"sequence[{i}].params.{key}")
        steps.append({"action": action, "params": dict(params)})
    return steps


def _validate_verification(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) \
            or set(value) != {"metric", "direction", "description"}:
        raise SkillError(
            "verification must be an object with metric, direction "
            "and description")
    metric = value["metric"]
    if not isinstance(metric, str) or not _METRIC_RE.match(metric):
        raise SkillError(
            "verification.metric must be a lowercase slug")
    if value["direction"] not in _DIRECTIONS:
        raise SkillError(
            "verification.direction must be 'higher' or 'lower'")
    _check_text(value["description"], "verification.description", 500)
    return {"metric": metric, "direction": value["direction"],
            "description": value["description"]}


def _improved(direction: str, before: float, after: float) -> bool:
    return after > before if direction == "higher" else after < before


def _validate_evidence(value: Any, verification: dict[str, Any],
                       *, success: bool) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) - {
            "fort", "tick_start", "tick_end", "before", "after",
            "note"}:
        raise SkillError(
            "evidence must be an object with fort, tick_start, "
            "tick_end, before, after and optional note")
    fort = _check_text(value.get("fort"), "evidence.fort", 200)
    ticks = {}
    for field in ("tick_start", "tick_end"):
        tick = value.get(field)
        if not isinstance(tick, int) or isinstance(tick, bool) \
                or tick < 0:
            raise SkillError(
                f"evidence.{field} must be an int >= 0")
        ticks[field] = tick
    if ticks["tick_end"] < ticks["tick_start"]:
        raise SkillError("evidence.tick_end is before tick_start")
    for field in ("before", "after"):
        if not _is_number(value.get(field)):
            raise SkillError(f"evidence.{field} must be a number")
    before, after = value["before"], value["after"]
    improved = _improved(verification["direction"], before, after)
    if success and not improved:
        raise SkillError(
            f"evidence does not verify: {verification['metric']} "
            f"{before} -> {after} is not an improvement "
            f"({verification['direction']} is better)")
    if not success and improved:
        raise SkillError(
            f"evidence verifies ({verification['metric']} "
            f"{before} -> {after}); record it as a success, "
            "not a failure")
    evidence = {"fort": fort, "tick_start": ticks["tick_start"],
                "tick_end": ticks["tick_end"],
                "before": before, "after": after}
    if "note" in value:
        evidence["note"] = _check_text(
            value["note"], "evidence.note", 500)
    return evidence


def event_kinds() -> frozenset[str]:
    """The event kinds a skill may declare relevant: the briefing
    kinds (briefings.BRIEFINGS), which are the kinds attention
    items carry -- a tag outside that set could never pre-fetch,
    so it is refused at capture instead of stored dead."""
    from .briefings import BRIEFINGS
    return frozenset(BRIEFINGS)


def _validate_events(value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) > 20:
        raise SkillError(
            "events must be a list of at most 20 event kinds")
    kinds = event_kinds()
    for item in value:
        if not isinstance(item, str) or item not in kinds:
            raise SkillError(
                f"events entry {item!r} is not a briefing event "
                f"kind (one of {sorted(kinds)})")
    if len(set(value)) != len(value):
        raise SkillError("events lists a kind twice")
    return list(value)


def _validate_record(value: Any) -> dict[str, Any]:
    # "events" is optional on load: records captured before event
    # tags existed have no such key and load as never pre-fetched.
    if not isinstance(value, dict) or not {
            "name", "sequence", "preconditions", "verification",
            "reason", "status", "successes", "failures",
            } <= set(value) <= {
            "name", "sequence", "preconditions", "verification",
            "reason", "status", "successes", "failures", "events"}:
        raise SkillError("stored skill record has the wrong shape")
    name = value["name"]
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise SkillError(f"stored skill name {name!r} is invalid")
    preconditions = value["preconditions"]
    if not isinstance(preconditions, list) \
            or not 1 <= len(preconditions) <= 20:
        raise SkillError(
            "preconditions must be a list of 1-20 strings")
    for item in preconditions:
        _check_text(item, "precondition", 500)
    verification = _validate_verification(value["verification"])
    _check_text(value["reason"], "reason", 2000)
    if value["status"] not in _STATUSES:
        raise SkillError(f"stored status {value['status']!r} invalid")
    if not isinstance(value["successes"], list) \
            or not isinstance(value["failures"], list):
        raise SkillError("successes/failures must be lists")
    successes = [_validate_evidence(e, verification, success=True)
                 for e in value["successes"]]
    failures = [_validate_evidence(e, verification, success=False)
                for e in value["failures"]]
    seen = [(e["fort"], e["tick_start"]) for e in successes]
    if len(set(seen)) != len(seen):
        raise SkillError(
            f"skill {name} counts one success twice")
    # Promotion rule, enforced on load too: a candidate has exactly
    # its first success; a skill has two or more distinct ones.
    if value["status"] == "candidate" and len(successes) != 1:
        raise SkillError(
            f"candidate {name} has {len(successes)} successes")
    if value["status"] == "skill" and len(successes) < 2:
        raise SkillError(
            f"skill {name} has only {len(successes)} success(es); "
            "promotion needs a second live verified success")
    return {"name": name,
            "sequence": _validate_sequence(value["sequence"]),
            "preconditions": list(preconditions),
            "verification": verification,
            "reason": value["reason"],
            "status": value["status"],
            "successes": successes,
            "failures": failures,
            "events": _validate_events(value.get("events", []))}


def store_path(state_dir: Path) -> Path:
    return Path(state_dir) / "skills.json"


def _load(state_dir: Path) -> list[dict[str, Any]]:
    path = store_path(state_dir)
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise SkillError(f"skill store {path} is unreadable: {exc}")
    if not isinstance(raw, dict) or set(raw) != {"version", "skills"} \
            or raw["version"] != STORE_VERSION \
            or not isinstance(raw["skills"], list):
        raise SkillError(f"skill store {path} has the wrong shape")
    records = [_validate_record(r) for r in raw["skills"]]
    names = [r["name"] for r in records]
    if len(set(names)) != len(names):
        raise SkillError(f"skill store {path} has duplicate names")
    return records


def _save(state_dir: Path, records: list[dict[str, Any]]) -> None:
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    path = store_path(state_dir)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(
        {"version": STORE_VERSION, "skills": records},
        indent=1, sort_keys=True) + "\n")
    os.replace(tmp, path)


def record_candidate(state_dir: Path,
                     payload: Any) -> dict[str, Any]:
    """Persist a candidate skill with its first verified success."""
    if not isinstance(payload, dict) or not {
            "name", "sequence", "preconditions", "verification",
            "reason", "evidence"} <= set(payload) <= {
            "name", "sequence", "preconditions", "verification",
            "reason", "evidence", "events"}:
        raise SkillError(
            "candidate must be an object with name, sequence, "
            "preconditions, verification, reason, evidence and "
            "optional events")
    name = payload["name"]
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise SkillError(
            "name must be a lowercase slug (letters, digits, '-')")
    verification = _validate_verification(payload["verification"])
    record = _validate_record({
        "name": name,
        "sequence": payload["sequence"],
        "preconditions": payload["preconditions"],
        "verification": verification,
        "reason": payload["reason"],
        "status": "candidate",
        "successes": [_validate_evidence(
            payload["evidence"], verification, success=True)],
        "failures": [],
        "events": payload.get("events", []),
    })
    records = _load(state_dir)
    if any(r["name"] == name for r in records):
        raise SkillConflict(f"skill {name!r} already exists")
    records.append(record)
    _save(state_dir, records)
    return record


def _find(records: list[dict[str, Any]],
          name: Any) -> dict[str, Any]:
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise SkillError("name must be a lowercase slug")
    for record in records:
        if record["name"] == name:
            return record
    raise SkillNotFound(f"no skill or candidate named {name!r}")


def record_success(state_dir: Path, name: Any,
                   evidence: Any) -> dict[str, Any]:
    """Append a verified success; the second distinct one promotes."""
    records = _load(state_dir)
    record = _find(records, name)
    checked = _validate_evidence(
        evidence, record["verification"], success=True)
    if any((e["fort"], e["tick_start"])
           == (checked["fort"], checked["tick_start"])
           for e in record["successes"]):
        raise SkillError(
            "that success is already recorded; promotion needs a "
            "second success on a different run or fort state")
    record["successes"].append(checked)
    if len(record["successes"]) >= 2:
        record["status"] = "skill"
    _save(state_dir, records)
    return record


def record_failure(state_dir: Path, name: Any,
                   evidence: Any) -> dict[str, Any]:
    """Record a failed re-test: candidates drop, skills keep it."""
    records = _load(state_dir)
    record = _find(records, name)
    checked = _validate_evidence(
        evidence, record["verification"], success=False)
    record["failures"].append(checked)
    if record["status"] == "candidate":
        records = [r for r in records if r["name"] != record["name"]]
        _save(state_dir, records)
        return {"name": record["name"], "status": "dropped",
                "failures": record["failures"]}
    _save(state_dir, records)
    return record


def list_skills(state_dir: Path,
                status: Any = None) -> list[dict[str, Any]]:
    if status is not None and status not in _STATUSES:
        raise SkillError(
            f"status must be one of {_STATUSES}, got {status!r}")
    records = _load(state_dir)
    if status is not None:
        records = [r for r in records if r["status"] == status]
    return records


def get_skill(state_dir: Path, name: Any) -> dict[str, Any]:
    return _find(_load(state_dir), name)


def prefetch_for_event(state_dir: Path,
                       event_kind: Any) -> list[dict[str, Any]]:
    """Promoted skills declared relevant to one event kind.

    The wiki-style offering (HARNESS_ROLE 6.2 step 4): when an
    event of this kind fires, these skills are offered as an
    option with their evidence. Only promoted skills -- a
    candidate's single success is not offered unasked -- and only
    kinds the capture declared; relevance is never guessed from
    the reason text. An unknown kind is refused by name rather
    than returning an empty list that reads as "no skill fits".
    """
    if not isinstance(event_kind, str) \
            or event_kind not in event_kinds():
        raise SkillError(
            f"event must be a briefing event kind (one of "
            f"{sorted(event_kinds())}), got {event_kind!r}")
    return [r for r in _load(state_dir)
            if r["status"] == "skill"
            and event_kind in r["events"]]
