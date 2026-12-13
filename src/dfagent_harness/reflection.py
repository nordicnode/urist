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
  model's reason verbatim + the parsed metric evidence; it does
  not mint a skill candidate (the journal records no fort
  identity or absolute tick to mint honest evidence from).

The daemon runs ``reflect`` on its own thread
(``reflection_interval_s`` / ``reflection_threshold`` config);
the routes (GET /v1/reflection, POST /v1/reflection/run) read
and force it from the HTTP thread. Nothing here runs on the
planner tick, touches the game, or injects anything into the
snapshot -- lessons are offered on demand, like skills.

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


def _load(state_dir: Path) -> dict[str, Any]:
    path = store_path(state_dir)
    if not path.exists():
        return {"version": STORE_VERSION,
                "watermark": {"decision_id": 0, "event_id": 0},
                "lessons": [], "runs": []}
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ReflectionError(
            f"reflection store {path} is unreadable: {exc}")
    if not isinstance(raw, dict) or set(raw) != {
            "version", "watermark", "lessons", "runs"} \
            or raw["version"] != STORE_VERSION \
            or not isinstance(raw["lessons"], list) \
            or not isinstance(raw["runs"], list) \
            or not isinstance(raw["watermark"], dict) \
            or set(raw["watermark"]) != {"decision_id", "event_id"} \
            or any(isinstance(v, bool) or not isinstance(v, int)
                   or v < 0 for v in raw["watermark"].values()):
        raise ReflectionError(
            f"reflection store {path} has the wrong shape")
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
    """Decisions + daemon events, read-only. No journal.db (or
    no tables yet) is an empty record, not an error; a corrupt
    database fails loudly by name."""
    path = Path(state_dir) / "journal.db"
    if not path.exists():
        return [], []
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True,
                             timeout=5.0)
        try:
            tables = {r[0] for r in db.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table'")}
            decisions, events = [], []
            if "decisions" in tables:
                cols = {r[1] for r in db.execute(
                    "PRAGMA table_info(decisions)")}
                want = ["id", "at", "tick", "domain", "reason",
                        "action", "goal_key", "ok", "result",
                        "kwargs", "decider"]
                sel = ", ".join(
                    c if c in cols else f"NULL AS {c}"
                    for c in want)
                decisions = [dict(zip(want, row)) for row in
                             db.execute(
                                 f"SELECT {sel} FROM decisions "
                                 "ORDER BY id ASC")]
            if "daemon_events" in tables:
                events = [{"id": r[0], "at": r[1], "tick": r[2],
                           "kind": r[3], "detail": r[4]}
                          for r in db.execute(
                              "SELECT id, at, tick, kind, detail "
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


def _distil(state_dir: Path, decisions, events) -> list[dict]:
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

    # Deviations that worked (deviation.py): the capture raw
    # material. One lesson per (action, goal_key, suggestion
    # job) pattern, count = worked ticks. The evidence carries
    # the model's stated reason verbatim and the outcome
    # tracker's parsed metric read, so a candidate capture has
    # everything except what the journal cannot give it: fort
    # identity and an absolute tick. Reflection does NOT mint
    # the candidate -- inventing a fort name to satisfy the
    # evidence shape would be a fabricated success record.
    from .deviation import detect as _detect_deviations
    worked: dict[tuple, list] = defaultdict(list)
    for record in _detect_deviations(
            decisions, events)["deviations"]:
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
                "capture": "candidate-ready except fort identity "
                           "and absolute tick, which the journal "
                           "does not record",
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


def reflect(state_dir: Path, *, force: Any = False,
            threshold: Any = DEFAULT_THRESHOLD) -> dict[str, Any]:
    """One reflection pass. Skips (no writes) when not due and
    not forced; otherwise distils, upserts, advances watermark."""
    if not isinstance(force, bool):
        raise ReflectionError(f"force must be a bool, got {force!r}")
    threshold = _check_threshold(threshold)
    with _REFLECT_LOCK:
        return _reflect_locked(state_dir, force, threshold)


def _reflect_locked(state_dir: Path, force: bool,
                    threshold: int) -> dict[str, Any]:
    state_dir = Path(state_dir)
    store = _load(state_dir)
    decisions, events = _read_journal(state_dir)
    score, counts = _importance(decisions, events,
                                store["watermark"])
    if not force and score < threshold:
        return {"ran": False, "due": False, "importance": score,
                "threshold": threshold, "new": counts,
                "lessons": store["lessons"]}
    run_no = (store["runs"][-1]["run"] + 1) if store["runs"] else 1
    distilled = _distil(state_dir, decisions, events)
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
    store["watermark"] = {
        "decision_id": max([r["id"] for r in decisions], default=0),
        "event_id": max([r["id"] for r in events], default=0)}
    run = {"run": run_no, "forced": force, "importance": score,
           "threshold": threshold, "new": counts,
           "decisions_read": len(decisions),
           "events_read": len(events),
           "lessons_added": added, "lessons_updated": updated,
           "watermark": dict(store["watermark"])}
    store["runs"] = (store["runs"] + [run])[-_MAX_RUNS:]
    _save(state_dir, store)
    return {"ran": True, "due": score >= threshold, **run,
            "lessons": store["lessons"]}


def read_reflection(state_dir: Path,
                    threshold: Any = DEFAULT_THRESHOLD
                    ) -> dict[str, Any]:
    store = _load(Path(state_dir))
    return {"assessment": assess(state_dir, threshold),
            "lessons": store["lessons"], "runs": store["runs"],
            "watermark": store["watermark"],
            "deviations": deviation_summary(state_dir)}
