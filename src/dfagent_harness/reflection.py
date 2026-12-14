"""Reflection/dreaming outside the tick loop (R2-28 remainder).

GOAL step 6 / HARNESS_ROLE 2.8: periodic synthesis over the
causal journal, triggered by an importance sum, never costing a
planner tick. This slice is deterministic -- no model call --
and honest about what the record supports:

- ``assess(state_dir)`` scores journal rows written since the
  last reflection watermark (a failed decision weighs more than
  a success; fort-ending / loop / postcondition events weigh
  most) and says whether the importance threshold is met.
- ``reflect(state_dir)`` runs only when due (or forced): it
  distils lessons from the whole journal + history season
  records + the skill library, upserts them by pattern key into
  ``<state_dir>/reflection.json``, and advances the watermark.
  Re-running over the same journal is idempotent: counts are
  recomputed from the record, never incremented blindly.

Lessons distilled (each carries its evidence pointers):

- ``repeated_failure``: one (action, goal_key) failed >= 2
  times. The mistake-ledger shape; reflection names it, the
  tick loop never has to notice.
- ``shared_cause``: >= 3 failures across >= 2 actions share the
  exact same recorded result text -- one cause, not several
  lessons. Exact-string grouping only; no guessed similarity.
- ``skill_proposal``: one catalog action with identical params
  succeeded at >= 2 distinct ticks and is not already in the
  skill library. This is a proposal, NOT a candidate: the
  journal holds no before/after metric read, so reflection
  cannot mint the mechanical evidence skills.record_candidate
  requires. The lesson says so (``needs_evidence``).
- ``skill_reinforced``: the same repeated success already
  matches a library record's single-step sequence; the lesson
  references it by name instead of proposing a duplicate.
- ``history_pattern``: one notable event kind (death, siege,
  mood, distress) recorded in >= 2 distinct season records.
- ``deviation_worked``: the model ignored the suggestion in
  force, acted otherwise, and the outcome tracker verified a
  measurable improvement (deviation.py). The lesson carries the
  model's reason verbatim + the parsed metric evidence, and
  the same pass mints a skill candidate from it (capture.py:
  fort identity + absolute ticks now ride the journal record;
  a second distinct verdict promotes). A deviation whose
  record predates that journaling is refused by name in the
  lesson evidence, never minted on invented identity.

Each run also writes a synthesis over the lessons + capture
report + library: bounded lines naming what worked, what
keeps failing, and what is offered where, stored beside the
lessons and read back with them. When the caller wires a
model (``reflect(..., synthesize_fn=...)`` -- the daemon does
so only under the llm decider), the model rewrites the
deterministic distillation into prose lines under strict
validation (``model_synthesize``): same bounds, by_event
kinds only from the deterministic set, counts/deviations
carried unchanged from the record. Any model failure --
transport, auth, malformed or out-of-bounds reply -- falls
back to the deterministic synthesis with the failure named
in ``model_error``; reflection never fails on the model.
``briefing_offerings`` folds the
promoted skills, deviation lessons, and per-event synthesis
lines into the attention briefings (promoted skills only,
declared event tags only, bounded per kind).

The daemon runs ``reflect`` on its own thread
(``reflection_interval_s`` / ``reflection_threshold`` config);
the routes (GET /v1/reflection, POST /v1/reflection/run) read
and force it from the HTTP thread. Nothing here runs on the
planner tick or touches the game.

Persistence mirrors skills.py: atomic write, a missing file is
an empty store, a corrupt/inconsistent file fails loudly.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

STORE_VERSION = 1
DEFAULT_THRESHOLD = 20
_MAX_RUNS = 50
_LESSON_KINDS = ("repeated_failure", "shared_cause",
                 "skill_proposal", "skill_reinforced",
                 "history_pattern", "deviation_worked")
_HISTORY_KINDS = ("death", "siege", "mood", "distress")
# Only named important kinds carry importance. Everything else
# (daemon bookkeeping, timing/diag chatter, the startup
# new_arrival baseline flood -- 36 rows on the live scratch
# proof) weighs zero: counting it made reflection due on
# chatter alone, with no decisions read.
_EVENT_WEIGHTS = {"fort_ended": 10, "postcondition_failed": 5,
                  "model_failure": 5, "loop_detected": 5,
                  "daemon_error": 5, "outcome_failed": 5,
                  "outcome_verified": 3, "menu_stalled": 3,
                  "dialog_blocked": 3, "model_action_rejected": 3}


# One pass at a time per process: the daemon thread and a
# forced HTTP run must not interleave load/save on the store.
_REFLECT_LOCK = threading.Lock()


class ReflectionError(ValueError):
    """A reflection store or request was refused."""


def _check_threshold(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) \
            or not 1 <= value <= 100000:
        raise ReflectionError(
            f"threshold must be an int in 1..100000, got {value!r}")
    return value


def store_path(state_dir: Path) -> Path:
    return Path(state_dir) / "reflection.json"


def _validate_lesson(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {
            "key", "kind", "summary", "count", "evidence",
            "first_seen_run", "last_seen_run"}:
        raise ReflectionError("stored lesson has the wrong shape")
    if value["kind"] not in _LESSON_KINDS:
        raise ReflectionError(
            f"stored lesson kind {value['kind']!r} invalid")
    for field in ("key", "summary"):
        if not isinstance(value[field], str) \
                or not value[field].strip() \
                or len(value[field]) > 2000:
            raise ReflectionError(f"stored lesson {field} invalid")
    for field in ("count", "first_seen_run", "last_seen_run"):
        if isinstance(value[field], bool) \
                or not isinstance(value[field], int) \
                or value[field] < 0:
            raise ReflectionError(f"stored lesson {field} invalid")
    if not isinstance(value["evidence"], dict):
        raise ReflectionError("stored lesson evidence invalid")
    return value


def _validate_synthesis(value: Any) -> Any:
    if value is None:
        return None
    if not isinstance(value, dict) or not {
            "method", "headline", "lines", "by_event",
            "counts", "deviations", "run"} <= set(value) <= {
            "method", "headline", "lines", "by_event",
            "counts", "deviations", "run", "model",
            "model_error"} \
            or value["method"] not in ("deterministic",
                                       "model") \
            or (value["method"] == "model"
                and not (isinstance(value.get("model"), str)
                         and value["model"].strip()
                         and len(value["model"]) <= 200)) \
            or ("model_error" in value
                and not (isinstance(value["model_error"], str)
                         and value["model_error"].strip()
                         and len(value["model_error"]) <= 500)) \
            or not isinstance(value["headline"], str) \
            or not value["headline"].strip() \
            or len(value["headline"]) > 500 \
            or not isinstance(value["lines"], list) \
            or len(value["lines"]) > 12 \
            or any(not isinstance(x, str) or len(x) > 300
                   for x in value["lines"]) \
            or not isinstance(value["by_event"], dict) \
            or not isinstance(value["counts"], dict) \
            or not isinstance(value["deviations"], dict) \
            or isinstance(value["run"], bool) \
            or not isinstance(value["run"], int) \
            or value["run"] < 0:
        raise ReflectionError("stored synthesis has the wrong "
                              "shape")
    for kind, lines in value["by_event"].items():
        if not isinstance(kind, str) \
                or not isinstance(lines, list) \
                or len(lines) > 4 \
                or any(not isinstance(x, str) or len(x) > 300
                       for x in lines):
            raise ReflectionError(
                "stored synthesis by_event invalid")
    return value


def _load(state_dir: Path) -> dict[str, Any]:
    path = store_path(state_dir)
    if not path.exists():
        return {"version": STORE_VERSION,
                "watermark": {"decision_id": 0, "event_id": 0},
                "lessons": [], "runs": [], "synthesis": None}
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ReflectionError(
            f"reflection store {path} is unreadable: {exc}")
    # "synthesis" is optional on load: stores written before
    # synthesis existed load with None and gain one next run.
    if not isinstance(raw, dict) or not {
            "version", "watermark", "lessons", "runs"} \
            <= set(raw) <= {
            "version", "watermark", "lessons", "runs",
            "synthesis"} \
            or raw["version"] != STORE_VERSION \
            or not isinstance(raw["lessons"], list) \
            or not isinstance(raw["runs"], list) \
            or not isinstance(raw["watermark"], dict) \
            or set(raw["watermark"]) != {"decision_id", "event_id"} \
            or any(isinstance(v, bool) or not isinstance(v, int)
                   or v < 0 for v in raw["watermark"].values()):
        raise ReflectionError(
            f"reflection store {path} has the wrong shape")
    raw["synthesis"] = _validate_synthesis(
        raw.get("synthesis"))
    lessons = [_validate_lesson(x) for x in raw["lessons"]]
    keys = [x["key"] for x in lessons]
    if len(set(keys)) != len(keys):
        raise ReflectionError(
            f"reflection store {path} has duplicate lesson keys")
    raw["lessons"] = lessons
    return raw


def _save(state_dir: Path, store: dict[str, Any]) -> None:
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    path = store_path(state_dir)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(store, indent=1, sort_keys=True)
                   + "\n")
    os.replace(tmp, path)


def _read_journal(state_dir: Path) -> tuple[list[dict[str, Any]],
                                             list[dict[str, Any]]]:
    """Decisions + daemon events. No journal.db (or no tables
    yet) is an empty record, not an error; a corrupt database
    fails loudly by name. The connection is read/write even
    though every query is a SELECT: after an unclean daemon
    death a hot -journal file needs rollback recovery, which
    a mode=ro open cannot do ("attempt to write a readonly
    database", RR4-3 scratch proof) -- reflection must read
    the journal the crash left, not refuse it."""
    path = Path(state_dir) / "journal.db"
    if not path.exists():
        return [], []
    try:
        db = sqlite3.connect(path, timeout=5.0)
        try:
            tables = {r[0] for r in db.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table'")}
            decisions, events = [], []
            if "decisions" in tables:
                cols = {r[1] for r in db.execute(
                    "PRAGMA table_info(decisions)")}
                want = ["id", "at", "tick", "year", "domain",
                        "reason", "action", "goal_key", "ok",
                        "result", "kwargs", "decider"]
                sel = ", ".join(
                    c if c in cols else f"NULL AS {c}"
                    for c in want)
                decisions = [dict(zip(want, row)) for row in
                             db.execute(
                                 f"SELECT {sel} FROM decisions "
                                 "ORDER BY id ASC")]
            if "daemon_events" in tables:
                ecols = {r[1] for r in db.execute(
                    "PRAGMA table_info(daemon_events)")}
                year_sel = "year" if "year" in ecols \
                    else "NULL AS year"
                events = [{"id": r[0], "at": r[1], "tick": r[2],
                           "year": r[3], "kind": r[4],
                           "detail": r[5]}
                          for r in db.execute(
                              "SELECT id, at, tick, "
                              f"{year_sel}, kind, detail "
                              "FROM daemon_events ORDER BY id ASC")]
            return decisions, events
        finally:
            db.close()
    except sqlite3.Error as exc:
        raise ReflectionError(f"journal {path} unreadable: {exc}")


def _importance(decisions: list[dict[str, Any]],
                events: list[dict[str, Any]],
                watermark: dict[str, int]) -> tuple[int, dict]:
    score, counts = 0, Counter()
    for row in decisions:
        if row["id"] <= watermark["decision_id"]:
            continue
        if row["ok"] == 0:
            score += 3
            counts["failed_decisions"] += 1
        elif row["ok"] == 1:
            score += 1
            counts["successful_decisions"] += 1
    for row in events:
        weight = _EVENT_WEIGHTS.get(row["kind"], 0)
        if row["id"] <= watermark["event_id"] or not weight:
            continue
        score += weight
        counts["events"] += 1
    return score, dict(counts)


def assess(state_dir: Path,
           threshold: Any = DEFAULT_THRESHOLD) -> dict[str, Any]:
    """Importance since the last reflection; no writes."""
    threshold = _check_threshold(threshold)
    store = _load(Path(state_dir))
    decisions, events = _read_journal(Path(state_dir))
    score, counts = _importance(decisions, events,
                                store["watermark"])
    return {"due": score >= threshold, "importance": score,
            "threshold": threshold, "since": store["watermark"],
            "new": counts,
            "lessons": len(store["lessons"]),
            "runs": len(store["runs"])}


def _key(kind: str, identity: Any) -> str:
    digest = hashlib.sha256(json.dumps(
        identity, sort_keys=True, default=str).encode()
    ).hexdigest()[:16]
    return f"{kind}:{digest}"


def _ids(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ticks = [r["tick"] for r in rows if isinstance(r["tick"], int)]
    return {"decision_ids": [r["id"] for r in rows[:5]],
            "first_tick": min(ticks) if ticks else None,
            "last_tick": max(ticks) if ticks else None}


def _distil(state_dir: Path, decisions, events,
            deviations: Any = None,
            capture: Any = None) -> list[dict]:
    lessons: list[dict[str, Any]] = []
    failed = [r for r in decisions if r["ok"] == 0]
    succeeded = [r for r in decisions if r["ok"] == 1]

    by_pattern: dict[tuple, list] = defaultdict(list)
    for row in failed:
        by_pattern[(row["action"], row["goal_key"])].append(row)
    for (action, goal_key), rows in sorted(by_pattern.items()):
        if len(rows) < 2:
            continue
        results = Counter(r["result"] for r in rows if r["result"])
        lessons.append({
            "key": _key("repeated_failure", [action, goal_key]),
            "kind": "repeated_failure", "count": len(rows),
            "summary": f"{action} ({goal_key}) failed "
                       f"{len(rows)} times in the journal",
            "evidence": {"action": action, "goal_key": goal_key,
                         "results": [t for t, _ in
                                     results.most_common(3)],
                         **_ids(rows)}})

    by_result: dict[str, list] = defaultdict(list)
    for row in failed:
        if isinstance(row["result"], str) and row["result"].strip():
            by_result[row["result"]].append(row)
    for result, rows in sorted(by_result.items()):
        actions = sorted({r["action"] for r in rows})
        if len(rows) < 3 or len(actions) < 2:
            continue
        lessons.append({
            "key": _key("shared_cause", result),
            "kind": "shared_cause", "count": len(rows),
            "summary": f"{len(rows)} failures across "
                       f"{', '.join(actions)} share one recorded "
                       f"cause: {result[:200]}",
            "evidence": {"result": result[:500],
                         "actions": actions, **_ids(rows)}})

    # Repeated identical success -> proposal or reinforcement.
    from . import skills as skills_mod
    try:
        library = skills_mod.list_skills(Path(state_dir))
    except skills_mod.SkillError as exc:
        raise ReflectionError(str(exc))
    known = {}
    for record in library:
        if len(record["sequence"]) == 1:
            step = record["sequence"][0]
            known[(step["action"], json.dumps(
                step["params"], sort_keys=True))] = record["name"]
    by_success: dict[tuple, list] = defaultdict(list)
    for row in succeeded:
        try:
            params = json.loads(row["kwargs"]) \
                if isinstance(row["kwargs"], str) else None
        except ValueError:
            params = None
        if not isinstance(params, dict):
            continue
        by_success[(row["action"], json.dumps(
            params, sort_keys=True))].append((row, params))
    from .catalog import describe
    for (action, params_json), pairs in sorted(by_success.items()):
        rows = [r for r, _ in pairs]
        ticks = {r["tick"] for r in rows
                 if isinstance(r["tick"], int)}
        if len(ticks) < 2 or describe(action) is None:
            continue
        params = pairs[0][1]
        name = known.get((action, params_json))
        if name is not None:
            lessons.append({
                "key": _key("skill_reinforced", [action, params]),
                "kind": "skill_reinforced", "count": len(rows),
                "summary": f"library record {name} ({action}) "
                           f"succeeded {len(rows)} times in the "
                           "journal",
                "evidence": {"skill": name, "action": action,
                             "params": params, **_ids(rows)}})
        else:
            lessons.append({
                "key": _key("skill_proposal", [action, params]),
                "kind": "skill_proposal", "count": len(rows),
                "summary": f"{action} with identical params "
                           f"succeeded at {len(ticks)} distinct "
                           "ticks; capture it as a candidate "
                           "once before/after metric evidence is "
                           "read from the game",
                "evidence": {
                    "sequence": [{"action": action,
                                  "params": params}],
                    "needs_evidence": True, **_ids(rows)}})

    from .history import list_season_records
    try:
        records = list_season_records(Path(state_dir))
    except (TypeError, ValueError) as exc:
        raise ReflectionError(f"history unreadable: {exc}")
    for kind in _HISTORY_KINDS:
        seasons = [(r["year"], r["season"]) for r in records
                   if any(e["kind"] == kind for e in r["events"])]
        total = sum(1 for r in records for e in r["events"]
                    if e["kind"] == kind)
        if len(seasons) < 2:
            continue
        lessons.append({
            "key": _key("history_pattern", kind),
            "kind": "history_pattern", "count": total,
            "summary": f"{kind} recorded {total} times across "
                       f"{len(seasons)} seasons",
            "evidence": {"event_kind": kind,
                         "seasons": [f"{s} {y}" for y, s in seasons]}})

    # Deviations that worked (deviation.py). One lesson per
    # (action, goal_key, suggestion job) pattern, count =
    # worked ticks. The evidence carries the model's stated
    # reason verbatim, the outcome tracker's parsed metric
    # read, the fort identity + absolute ticks the journal now
    # records, and what capture did with it this pass (minted
    # / promoted / already recorded / refused, named).
    if deviations is None:
        from .deviation import detect as _detect_deviations
        deviations = _detect_deviations(decisions, events)
    capture = capture if isinstance(capture, dict) else {}
    worked: dict[tuple, list] = defaultdict(list)
    for record in deviations["deviations"]:
        if record["verdict"] != "worked":
            continue
        seen = set()
        for action in record["actions"]:
            pattern = (action["action"], action["goal_key"],
                       record["suggestion_job"])
            if action["ok"] == 1 and pattern not in seen:
                seen.add(pattern)
                worked[pattern].append((record, action))
    for (action, goal_key, suggestion_job), pairs in sorted(
            worked.items()):
        record, act = pairs[-1]
        outcome = record["outcome"] or {}
        from .capture import (candidate_payload,
                              event_kinds_for)
        _payload, _refusal = candidate_payload(record, act)
        if _payload is not None:
            _name = _payload["name"]
            _events = _payload["events"]
            if _name in capture.get("promoted", []):
                _capture = f"promoted skill {_name}"
            elif _name in capture.get("minted", []):
                _capture = f"candidate minted as {_name}"
            elif _name in capture.get("recorded", []):
                _capture = (f"further success recorded on "
                            f"{_name}")
            else:
                _skipped = [x["reason"] for x in
                            capture.get("skipped", [])
                            if isinstance(x, dict)
                            and x.get("name") == _name]
                if _skipped:
                    _capture = f"candidate {_name}: {_skipped[0]}"
                elif _name in {r["name"] for r in library}:
                    _capture = f"already recorded as {_name}"
                else:
                    _capture = (f"candidate {_name} not in the "
                                "library (dropped on re-test "
                                "or verdict already captured)")
        else:
            _name = None
            _metric = (outcome.get("metric") or {}).get(
                "metric")
            _events = event_kinds_for(goal_key, _metric)
            _capture = f"not captured: {_refusal}"
        lessons.append({
            "key": _key("deviation_worked",
                        [action, goal_key, suggestion_job]),
            "kind": "deviation_worked", "count": len(pairs),
            "summary": f"model deviated from the {suggestion_job} "
                       f"suggestion with {action} ({goal_key}) "
                       f"and it worked {len(pairs)} time(s): "
                       f"{(outcome.get('detail') or '')[:200]}",
            "evidence": {
                "action": action, "goal_key": goal_key,
                "suggestion_job": suggestion_job,
                "suggestion": (record["suggestion"] or "")[:500],
                "reason": (act["reason"][:500]
                           if isinstance(act["reason"], str)
                           else None),
                "kwargs": act["kwargs"],
                "outcome": outcome.get("detail"),
                "metric": outcome.get("metric"),
                "fort": record.get("fort"),
                "save_dir": record.get("save_dir"),
                "abs_tick": record.get("abs_tick"),
                "outcome_abs_tick": outcome.get("abs_tick"),
                "outcome_event_id": outcome.get("event_id"),
                "events": _events,
                "candidate": _name,
                "capture": _capture,
                "decision_ids": [a["id"] for _, a in pairs[:5]],
                "first_tick": pairs[0][0]["tick"],
                "last_tick": record["tick"]}})
    return lessons


def deviation_summary(state_dir: Path) -> dict[str, Any]:
    """Deviation counts/rates over the whole journal
    (deviation.detect), read-only. Offered with the reflection
    read so the 8.2 numbers sit beside the lessons."""
    from .deviation import detect
    decisions, events = _read_journal(Path(state_dir))
    return detect(decisions, events)["counts"]


def synthesize(lessons: Any, capture: Any,
               deviation_counts: Any, library: Any,
               run_no: int) -> dict[str, Any]:
    """Deterministic synthesis over one reflection pass.

    Structured lines, bounded (12), each traceable to a lesson,
    a capture outcome, or a library record -- no prose is
    invented beyond naming the record. ``by_event`` carries
    the lines relevant to one briefing kind (from deviation
    lessons' declared event tags and promoted skills' tags),
    which is what briefing fold-in surfaces. This is also the
    fallback ``model_synthesize`` returns on any model
    failure, and the record its prose must stay inside.
    """
    lessons = [x for x in lessons if isinstance(x, dict)] \
        if isinstance(lessons, list) else []
    capture = capture if isinstance(capture, dict) else {}
    library = [r for r in library if isinstance(r, dict)] \
        if isinstance(library, list) else []
    by_kind = Counter(x.get("kind") for x in lessons)
    candidates = [r for r in library
                  if r.get("status") == "candidate"]
    promoted = [r for r in library
                if r.get("status") == "skill"]
    lines: list[str] = []
    by_event: dict[str, list[str]] = defaultdict(list)
    for lesson in sorted(
            lessons, key=lambda x: (-(x.get("count") or 0),
                                    str(x.get("key")))):
        summary = lesson.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            continue
        line = summary.strip()[:300]
        if len(lines) < 12:
            lines.append(line)
        evidence = lesson.get("evidence") \
            if isinstance(lesson.get("evidence"), dict) else {}
        for kind in evidence.get("events") or []:
            if isinstance(kind, str) \
                    and len(by_event[kind]) < 4:
                by_event[kind].append(line)
    for record in sorted(promoted, key=lambda r: r["name"]):
        events = record.get("events") or []
        line = (f"verified skill {record['name']}: "
                f"{len(record.get('successes') or [])} live "
                f"successes"
                + (f", offered on {', '.join(events)}"
                   if events else ", offered on demand"))[:300]
        if len(lines) < 12 and line not in lines:
            lines.append(line)
        for kind in events:
            if len(by_event[kind]) < 4 \
                    and line not in by_event[kind]:
                by_event[kind].append(line)
    counts = {"lessons": len(lessons),
              "lessons_by_kind": dict(sorted(
                  (str(k), v) for k, v in by_kind.items())),
              "candidates": len(candidates),
              "skills": len(promoted),
              "minted": len(capture.get("minted") or []),
              "promoted": len(capture.get("promoted") or [])}
    headline = (f"{len(lessons)} lesson(s), "
                f"{len(candidates)} candidate(s), "
                f"{len(promoted)} verified skill(s)")[:500]
    return _validate_synthesis({
        "method": "deterministic", "headline": headline,
        "lines": lines[:12],
        "by_event": {k: v[:4] for k, v in
                     sorted(by_event.items())},
        "counts": counts,
        "deviations": (deviation_counts
                       if isinstance(deviation_counts, dict)
                       else {}),
        "run": run_no})


def _synthesis_prompt(deterministic: dict[str, Any],
                      lessons: list[dict[str, Any]]) -> str:
    """The model prompt: the deterministic record, nothing
    else. Bounded: at most 12 lesson summaries."""
    lesson_lines = [
        f"- [{x.get('kind')}] {str(x.get('summary'))[:300]}"
        for x in lessons[:12] if isinstance(x, dict)]
    return (
        "You are the reflection synthesis for an autonomous "
        "Dwarf Fortress harness. Rewrite the record below as "
        "brief prose for the deciding model. Use ONLY facts "
        "in the record: invent no numbers, names, causes or "
        "events. Reply with ONLY a JSON object: "
        '{"headline": "<=500 chars", "lines": ["<=300 chars", '
        '... at most 12], "by_event": {"<kind>": ["<=300 '
        'chars", ... at most 4]}}. by_event kinds must come '
        "only from: "
        + (", ".join(sorted(deterministic["by_event"]))
           or "(none -- by_event must be {})")
        + ".\n\nDeterministic headline: "
        + deterministic["headline"]
        + "\nDeterministic lines:\n"
        + "\n".join(f"- {x}" for x in deterministic["lines"])
        + "\nLessons:\n" + "\n".join(lesson_lines)
        + "\nCounts: " + json.dumps(deterministic["counts"],
                                     sort_keys=True)
        + "\nDeviations: "
        + json.dumps(deterministic["deviations"],
                     sort_keys=True))


def _parse_model_synthesis(text: Any,
                           deterministic: dict[str, Any]
                           ) -> dict[str, Any]:
    """Validate a model reply into a synthesis, or raise
    ReflectionError naming the defect. Untrusted input: every
    type/bound/kind is checked; counts, deviations and run
    are carried from the deterministic record, never taken
    from the model."""
    if not isinstance(text, str) or not text.strip():
        raise ReflectionError("model synthesis reply is empty")
    body = text.strip()
    if body.startswith("```"):
        body = body.strip("`").strip()
        if body.lower().startswith("json"):
            body = body[4:].strip()
    try:
        parsed = json.loads(body)
    except ValueError as exc:
        raise ReflectionError(
            f"model synthesis reply is not JSON: {exc}")
    if not isinstance(parsed, dict) or set(parsed) != {
            "headline", "lines", "by_event"}:
        raise ReflectionError(
            "model synthesis reply has the wrong shape")
    headline, lines, by_event = (parsed["headline"],
                                 parsed["lines"],
                                 parsed["by_event"])
    if not isinstance(headline, str) \
            or not headline.strip() or len(headline) > 500:
        raise ReflectionError(
            "model synthesis headline invalid")
    if not isinstance(lines, list) or not lines \
            or len(lines) > 12 or any(
                not isinstance(x, str) or not x.strip()
                or len(x) > 300 for x in lines):
        raise ReflectionError("model synthesis lines invalid")
    if not isinstance(by_event, dict):
        raise ReflectionError(
            "model synthesis by_event invalid")
    allowed = set(deterministic["by_event"])
    for kind, kind_lines in by_event.items():
        if kind not in allowed:
            raise ReflectionError(
                f"model synthesis by_event kind {kind!r} is "
                "not in the deterministic record")
        if not isinstance(kind_lines, list) \
                or len(kind_lines) > 4 or any(
                    not isinstance(x, str) or not x.strip()
                    or len(x) > 300 for x in kind_lines):
            raise ReflectionError(
                "model synthesis by_event lines invalid")
    return {"headline": headline.strip(),
            "lines": [x.strip() for x in lines],
            "by_event": {k: [x.strip() for x in v]
                         for k, v in sorted(by_event.items())}}


def model_synthesize(deterministic: dict[str, Any],
                     lessons: Any, synthesize_fn: Any
                     ) -> dict[str, Any]:
    """Model-written synthesis over the deterministic record.

    ``synthesize_fn(prompt) -> (text, model_label)`` is the
    caller's transport (decision_llm.synthesize_text in the
    daemon). Any failure -- the fn raising, a malformed
    return, an invalid reply -- returns the deterministic
    synthesis with ``model_error`` naming why; the model can
    never fail a reflection pass or widen the record."""
    lessons = [x for x in lessons if isinstance(x, dict)] \
        if isinstance(lessons, list) else []
    try:
        result = synthesize_fn(
            _synthesis_prompt(deterministic, lessons))
        if not (isinstance(result, tuple) and len(result) == 2):
            raise ReflectionError(
                "synthesize_fn must return (text, model_label)")
        text, label = result
        if not isinstance(label, str) or not label.strip() \
                or len(label) > 200:
            raise ReflectionError(
                "synthesize_fn model label invalid")
        prose = _parse_model_synthesis(text, deterministic)
    except Exception as exc:  # noqa: BLE001 - fallback contract
        fallback = dict(deterministic)
        fallback["model_error"] = (
            f"{type(exc).__name__}: {exc}")[:500]
        return _validate_synthesis(fallback)
    return _validate_synthesis({
        "method": "model", "model": label.strip(),
        **prose,
        "counts": deterministic["counts"],
        "deviations": deterministic["deviations"],
        "run": deterministic["run"]})


def briefing_offerings(state_dir: Path) -> dict[str, Any]:
    """What attention briefings fold in, per briefing kind:
    promoted skills declared relevant to the kind (never
    candidates), deviation lessons tagged for it, and the
    synthesis lines for it. Bounded: 2 skills, 2 lessons,
    2 synthesis lines per kind. Read-only; a corrupt store
    raises (the snapshot caller degrades + journals)."""
    from . import skills as skills_mod
    state_dir = Path(state_dir)
    store = _load(state_dir)
    offerings: dict[str, dict[str, Any]] = {}

    def slot(kind: str) -> dict[str, Any]:
        return offerings.setdefault(
            kind, {"skills": [], "lessons": [],
                   "synthesis": []})

    try:
        library = skills_mod.list_skills(state_dir)
    except skills_mod.SkillError as exc:
        raise ReflectionError(str(exc))
    promoted = sorted(
        (r for r in library if r["status"] == "skill"),
        key=lambda r: (-len(r["successes"]), r["name"]))
    for record in promoted:
        summary = {
            "name": record["name"],
            "sequence": record["sequence"],
            "verification": record["verification"],
            "successes": len(record["successes"]),
            "evidence": record["successes"][-1]}
        for kind in record["events"]:
            if len(slot(kind)["skills"]) < 2:
                slot(kind)["skills"].append(summary)
    for lesson in sorted(
            store["lessons"],
            key=lambda x: (-x["count"], x["key"])):
        if lesson["kind"] != "deviation_worked":
            continue
        for kind in lesson["evidence"].get("events") or []:
            if isinstance(kind, str) \
                    and len(slot(kind)["lessons"]) < 2:
                slot(kind)["lessons"].append({
                    "kind": lesson["kind"],
                    "summary": lesson["summary"][:300],
                    "count": lesson["count"],
                    "candidate": lesson["evidence"].get(
                        "candidate")})
    synthesis = store.get("synthesis") or {}
    for kind, lines in (synthesis.get("by_event")
                        or {}).items():
        slot(kind)["synthesis"] = lines[:2]
    return {k: v for k, v in offerings.items()
            if v["skills"] or v["lessons"] or v["synthesis"]}


def reflect(state_dir: Path, *, force: Any = False,
            threshold: Any = DEFAULT_THRESHOLD,
            synthesize_fn: Any = None) -> dict[str, Any]:
    """One reflection pass. Skips (no writes) when not due and
    not forced; otherwise distils, upserts, advances watermark.
    ``synthesize_fn`` (optional) is the model transport for
    model-written synthesis; None or any model failure leaves
    the deterministic synthesis (failure named in it)."""
    if not isinstance(force, bool):
        raise ReflectionError(f"force must be a bool, got {force!r}")
    if synthesize_fn is not None and not callable(synthesize_fn):
        raise ReflectionError(
            f"synthesize_fn must be callable or None, "
            f"got {synthesize_fn!r}")
    threshold = _check_threshold(threshold)
    with _REFLECT_LOCK:
        return _reflect_locked(state_dir, force, threshold,
                               synthesize_fn)


def _reflect_locked(state_dir: Path, force: bool,
                    threshold: int,
                    synthesize_fn: Any = None) -> dict[str, Any]:
    state_dir = Path(state_dir)
    store = _load(state_dir)
    decisions, events = _read_journal(state_dir)
    score, counts = _importance(decisions, events,
                                store["watermark"])
    if not force and score < threshold:
        return {"ran": False, "due": False, "importance": score,
                "threshold": threshold, "new": counts,
                "lessons": store["lessons"],
                "synthesis": store.get("synthesis")}
    run_no = (store["runs"][-1]["run"] + 1) if store["runs"] else 1
    # Capture before distillation so each deviation lesson can
    # name what capture did; synthesis after, over both.
    from .capture import capture_worked
    from .deviation import detect as _detect
    from . import skills as skills_mod
    deviations = _detect(decisions, events)
    # Capture only verdicts newer than the last watermark: a
    # candidate dropped on re-test (skills.record_failure)
    # must stay dropped, not re-mint from its old verdict on
    # the next pass. A failed pass raises before the
    # watermark advances, so its verdicts retry next pass.
    _since = store["watermark"]["event_id"]
    _fresh = {"counts": deviations["counts"], "deviations": [
        r for r in deviations["deviations"]
        if isinstance((r.get("outcome") or {}).get("event_id"),
                      int)
        and r["outcome"]["event_id"] > _since]}
    try:
        capture = capture_worked(state_dir, _fresh)
        library = skills_mod.list_skills(state_dir)
    except skills_mod.SkillError as exc:
        raise ReflectionError(str(exc))
    distilled = _distil(state_dir, decisions, events,
                        deviations=deviations, capture=capture)
    existing = {x["key"]: x for x in store["lessons"]}
    added, updated = [], []
    for lesson in distilled:
        old = existing.get(lesson["key"])
        lesson["first_seen_run"] = \
            old["first_seen_run"] if old else run_no
        lesson["last_seen_run"] = run_no
        (updated if old else added).append(lesson["key"])
        existing[lesson["key"]] = _validate_lesson(lesson)
    store["lessons"] = sorted(existing.values(),
                              key=lambda x: x["key"])
    deterministic = synthesize(
        store["lessons"], capture, deviations["counts"],
        library, run_no)
    store["synthesis"] = (
        model_synthesize(deterministic, store["lessons"],
                         synthesize_fn)
        if synthesize_fn is not None else deterministic)
    store["watermark"] = {
        "decision_id": max([r["id"] for r in decisions], default=0),
        "event_id": max([r["id"] for r in events], default=0)}
    run = {"run": run_no, "forced": force, "importance": score,
           "threshold": threshold, "new": counts,
           "decisions_read": len(decisions),
           "events_read": len(events),
           "lessons_added": added, "lessons_updated": updated,
           "capture": capture,
           "watermark": dict(store["watermark"])}
    store["runs"] = (store["runs"] + [run])[-_MAX_RUNS:]
    _save(state_dir, store)
    return {"ran": True, "due": score >= threshold, **run,
            "lessons": store["lessons"],
            "synthesis": store["synthesis"]}


def read_reflection(state_dir: Path,
                    threshold: Any = DEFAULT_THRESHOLD
                    ) -> dict[str, Any]:
    store = _load(Path(state_dir))
    return {"assessment": assess(state_dir, threshold),
            "lessons": store["lessons"], "runs": store["runs"],
            "watermark": store["watermark"],
            "synthesis": store.get("synthesis"),
            "deviations": deviation_summary(state_dir)}
