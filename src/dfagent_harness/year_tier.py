"""Year tier (R2-6): one full in-game year as a benchmark tier.

The day tier is DONE (live6, 9/10 valid, mean v1 89.9) and the
season tier exists as pure logic (84 days, no live run yet). This
module is the year tier: 336 in-game days (one year: 12 months of
28 days), 6 scenarios x 1 repeat, per docs/EVALUATION.md. Its
purpose is migrants, the first siege season, and winter — the
things a 1-day or 1-season run cannot show.

What this module is (pure logic, zero harness imports beyond the
scoring/evaluation layer; no game, no daemon, no driver):
- year-tier run configuration (fixed budgets, run matrix,
  wall-clock estimate);
- year-tier scoring: the v1 dimensions UNCHANGED (EVALUATION.md:
  "The current seven dimensions and their definitions do not
  change"), computed by scoring.compute_score, plus the year
  layer on top: year milestones, year validity, and the
  comparison against the season-tier baseline;
- the year manifest (the base manifest plus a ``year`` block)
  and year suite statistics;
- a fixed-shape human-readable year report.

What it deliberately does NOT do:
- It does NOT redefine v1. The v1 composite comes from
  scoring.compute_score exactly as the day tier computes it, with
  the v1 milestone set exactly as scoring.milestones_from_log
  defines it. The year milestones detected here (first migrant
  wave, first siege/ambush, first winter survived, first mood
  resolved) ARE folded into the v1 composite (wired 2026-11-29:
  milestones_from_log calls year_milestones_from_log, +2 each,
  total milestone bonus capped at +10) and are reported
  separately here with their standalone bonus, for audit.
- It does NOT push anything into the snapshot. Evaluation pushes
  nothing into a running model (EVALUATION.md Model presentation:
  showing a live score would steer the model toward the metric
  instead of the fort). Scores are read after the run.
- It does NOT invent a score. A run that cannot be scored
  honestly says so: days_planned != 336 raises (a season log is
  not a year run), a dimension with no evidence is None, a
  milestone with no evidence is not achieved.

How it relates to the season tier (R2-6 season track):
- Same shape at a different length: config, matrix, estimate,
  validity, milestones, scoring, baseline comparison, manifest,
  suite stats, report. The season tier's caravan-cycle detector
  is NOT duplicated here — a year run's caravan cycles are still
  visible in its events journal, and the season module owns that
  detector; the coordinator may reuse it for year manifests.
- The mood detector below mirrors the season tier's
  _mood_milestone line for line (the season module lives in a
  parallel track worktree, not in this repo yet, so the year
  module cannot import it). At merge the coordinator may factor
  the shared detectors out; until then the duplication is
  deliberate and noted here, not accidental.

Known gaps, recorded here rather than worked around:
- The driver logs run_end reason "day complete" for EVERY tier
  (m1_driver.py hardcodes it). A year run that reaches its
  planned duration is valid, and the tier is proven by
  days_planned + end tick, not by the reason string. The driver
  fix (emit "year complete" by days) is a coordinator change,
  already specified in the season tier's wiring list — this track
  does NOT duplicate that item.
- Only S0 has a restorable start save today. S1 is verified
  (2026-11-28) but the registry records no start save for it.
  S2 is verified (2026-11-29, gen 1 + gen 2 agree) but the
  registry likewise records no start save for it — the gen saves
  (scenario-saves/S2/gen1-region7-00332-01-15 and
  gen2-region7-00332-01-15) appear only in the verification note,
  not as a registered ``save`` field, so the runner cannot
  restore S2 from the registry entry. S3 is screened (seed
  310031, 28 matches) with generation in progress, unverified.
  S4-S5 are unverified. The run matrix reports each scenario's
  status honestly instead of pretending all six are runnable.
- "First trade" and "first caravan traded" are still not
  detectable: no trade action exists in actions.ACTIONS (only
  trade-depot placement) and no trade-completion event exists. A
  caravan arriving and leaving is a cycle, not a trade, and this
  module never calls it one.
- "First artifact" is still not detectable: no artifact event
  exists in the harness. Report text contains "artifact" as a
  diary keep-substring (day_events.py), but the exact artifact
  completion announcement is unverified in the repo, so no
  text matcher is claimed — matching on an unvalidated substring
  would be guessing, not detection.
- Wall clock: the 97 s/day driver pace gives ~9 h per year run,
  but the daemon's live pace (~2.5 decision ticks/min) is far
  slower — at that rate a year run takes ~18 h, not ~9 h. The
  estimate below is the driver-pace figure; the suite runner
  must measure actual wall time per run.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from dfagent_harness import evaluation as ev
from dfagent_harness.scoring import (
    TICKS_PER_DAY, milestone_bonus, parse_run_log)

# -- year constants -------------------------------------------------------
# One in-game year: 12 months of 28 days, the same year length dkta
# used; a season is 84 days.
YEAR_DAYS = 336
YEAR_TICKS = YEAR_DAYS * TICKS_PER_DAY  # 403200
DECISION_TICKS_PER_DAY = 8
TICKS_PER_DECISION_TICK = 150
# The M1 driver's per-turn action cap, recorded in the year-tier
# run manifest for provenance. It is metadata only — the driver
# enforces the cap (scripts/m1_driver.py MAX_ACTIONS_PER_TICK).
# Keep the two in step: throughput D raised both 2 -> 6.
MAX_ACTIONS_PER_TICK = 6
YEAR_DECISION_TICKS = YEAR_DAYS * DECISION_TICKS_PER_DAY  # 2688

# Measured wall clock: 97 s per in-game day on the verified 1-day
# run (log m1-20261127-071025.jsonl, 07:10:26 to 07:12:03). The
# estimate only; the runner reports actuals per run, and it will
# get worse as forts grow — and the daemon's live pace (~2.5
# decision ticks/min, ~18 h per year run) is far slower than this
# driver-pace figure.
SECONDS_PER_DAY = 97.0
# At the daemon's live pace, one year run takes this long: 2688
# decision ticks at 2.5/min = ~1075 min.
DAEMON_DECISION_TICKS_PER_MIN = 2.5

YEAR_SCENARIOS = ("S0", "S1", "S2", "S3", "S4", "S5")
YEAR_REPEATS = 1
PROVIDERS = ("freepi", "freeinference")

# The v1 milestones the day/season tiers cannot show, and what the
# year tier can now detect them from (scoring.milestones_from_log
# leaves them False; this module detects them where evidence
# exists).
YEAR_MILESTONES = ("first migrant wave", "first siege/ambush",
                   "first winter survived", "first mood resolved")

# A migrant wave is 2+ new citizens arriving within one in-game
# season (84 days = 100800 ticks). Births are singletons; a wave
# is a group.
MIGRANT_WAVE_WINDOW_TICKS = 84 * TICKS_PER_DAY  # 100800
MIGRANT_WAVE_MIN = 2
# A siege/ambush is an invasion event, or 3+ distinct hostile
# units appearing within one in-game season. One hostile is a
# lone animal or thief, never a siege.
SIEGE_WINDOW_TICKS = 84 * TICKS_PER_DAY  # 100800
SIEGE_MIN_HOSTILES = 3

# Run-end reasons that mean the fort was alive when the run ended
# (evaluation.validity_verdict's completion set).
_COMPLETION_REASONS = ("day complete", "season complete",
                       "year complete", "run complete")


# -- validation helpers ---------------------------------------------------
# Mirrors the track style (trading.py, season_tier.py): malformed
# input raises loudly, never a half-read value treated as whole.

def _require_dict(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{field} must be a dict, got "
                        f"{type(value).__name__}")
    return value


def _require_list(value: Any, field: str) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError(f"{field} must be a list, got "
                        f"{type(value).__name__}")
    return value


def _require_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an int, got "
                        f"{type(value).__name__}")
    return value


def _require_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number, got "
                        f"{type(value).__name__}")
    return float(value)


def _require_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty str, got "
                         f"{value!r}")
    return value


# -- configuration --------------------------------------------------------

def year_tier_config(model: str, provider: str = "freeinference",
                     scenarios: list[str] | None = None,
                     repeats: int = 1) -> dict[str, Any]:
    """The year tier's fixed run configuration.

    Everything the suite freezes: the tier, the run length (336
    days / 403200 ticks / 2688 decision ticks), the tick and action
    budgets, the model and provider, the scenario set and repeats.
    Raises ValueError on anything that would make two runs
    incomparable (unknown provider, a held-out scenario, a repeat
    count below 1, an empty model id).
    """
    model = _require_str(model, "model")
    if not isinstance(provider, str) or provider not in PROVIDERS:
        raise ValueError(f"provider must be one of {PROVIDERS}, "
                         f"got {provider!r}")
    repeats = _require_int(repeats, "repeats")
    if repeats < 1:
        raise ValueError(f"repeats must be >= 1, got {repeats}")
    if scenarios is None:
        scenarios = list(YEAR_SCENARIOS)
    else:
        scenarios = _require_list(scenarios, "scenarios")
        if not scenarios:
            raise ValueError("scenarios must not be empty")
        for sid in scenarios:
            if not isinstance(sid, str):
                raise TypeError("scenario ids must be str, got "
                                f"{type(sid).__name__}")
            if sid == "S6":
                raise ValueError(
                    "S6 is held out of the published set and is "
                    "never run as part of a tier")
            if sid not in YEAR_SCENARIOS:
                raise ValueError(
                    f"unknown year scenario {sid!r}: the year "
                    f"tier runs {list(YEAR_SCENARIOS)}")
    return {
        "tier": "year",
        "days": YEAR_DAYS,
        "ticks": YEAR_TICKS,
        "decision_ticks": YEAR_DECISION_TICKS,
        "decision_ticks_per_day": DECISION_TICKS_PER_DAY,
        "ticks_per_decision_tick": TICKS_PER_DECISION_TICK,
        "max_actions_per_tick": MAX_ACTIONS_PER_TICK,
        "model": model,
        "provider": provider,
        "scenarios": list(scenarios),
        "repeats": repeats,
        "runs": len(scenarios) * repeats,
        "estimated_wall_clock_hours": estimate_wall_clock(
            YEAR_DAYS, len(scenarios) * repeats)["hours_total"],
    }


def year_run_matrix(registry: dict[str, Any]
                    ) -> list[dict[str, Any]]:
    """The year tier's run matrix from a loaded scenario registry
    (the shape evaluation.load_scenarios returns).

    One entry per scenario in S0-S5 order, repeat 1. Status is
    "ready" only when the scenario is verified AND the registry
    records a start save; otherwise the entry names why it is
    blocked instead of pretending it is runnable. Today that is:
    S0 ready; S1 blocked (verified, no start save registered);
    S2 blocked (verified 2026-11-29, no start save registered —
    the gen saves live only in the verification note); S3-S5
    blocked (unverified).
    """
    registry = _require_dict(registry, "registry")
    scenarios = _require_list(registry.get("scenarios"),
                              "registry scenarios")
    by_id: dict[str, Any] = {}
    for s in scenarios:
        if not isinstance(s, dict):
            raise TypeError("scenario entries must be dicts, got "
                            f"{type(s).__name__}")
        sid = s.get("id")
        if not isinstance(sid, str):
            raise TypeError("scenario id must be a str, got "
                            f"{type(sid).__name__}")
        by_id[sid] = s
    matrix: list[dict[str, Any]] = []
    for sid in YEAR_SCENARIOS:
        entry: dict[str, Any] = {"scenario_id": sid, "repeat": 1,
                                 "verified": False,
                                 "start_save": None, "status": "",
                                 "reason": ""}
        s = by_id.get(sid)
        if s is None:
            entry["status"] = "blocked-missing-from-registry"
            entry["reason"] = (f"{sid} is not in the scenario "
                               "registry")
            matrix.append(entry)
            continue
        entry["verified"] = bool(s.get("verified"))
        save = s.get("save")
        entry["start_save"] = save if isinstance(save, str) else None
        if not entry["verified"]:
            entry["status"] = "blocked-unverified"
            entry["reason"] = (
                f"{sid} is unverified — generate it live twice "
                "from its registry entry first")
        elif entry["start_save"] is None:
            entry["status"] = "blocked-no-start-save"
            entry["reason"] = (
                f"{sid} is verified but the registry records no "
                "start save for it, so the runner cannot restore "
                "it")
        else:
            entry["status"] = "ready"
            entry["reason"] = (f"verified, start save "
                               f"{entry['start_save']}")
        matrix.append(entry)
    return matrix


def estimate_wall_clock(days: float = YEAR_DAYS,
                        runs: int = 6) -> dict[str, Any]:
    """Wall-clock estimate for a year-tier run set, from the
    measured 97 s per in-game day. An estimate only: the runner
    reports actuals per run, and the rate grows as forts grow —
    and the daemon's live pace (~2.5 decision ticks/min) is far
    slower than this driver-pace figure, so the suite runner must
    measure actual wall time."""
    days = _require_number(days, "days")
    runs = _require_int(runs, "runs")
    if days <= 0:
        raise ValueError(f"days must be > 0, got {days}")
    if runs < 1:
        raise ValueError(f"runs must be >= 1, got {runs}")
    hours_per_run = days * SECONDS_PER_DAY / 3600.0
    daemon_hours_per_run = (
        days * DECISION_TICKS_PER_DAY
        / DAEMON_DECISION_TICKS_PER_MIN / 60.0)
    return {
        "seconds_per_day": SECONDS_PER_DAY,
        "days_per_run": days,
        "runs": runs,
        "hours_per_run": round(hours_per_run, 2),
        "hours_total": round(hours_per_run * runs, 2),
        "daemon_hours_per_run": round(daemon_hours_per_run, 2),
        "note": ("estimate from the measured 97 s/day on the "
                 "verified 1-day run; grows as forts grow — the "
                 "runner reports actuals per run. The daemon's "
                 "live pace (~2.5 decision ticks/min) is far "
                 "slower: at that rate a 336-day run takes "
                 f"~{daemon_hours_per_run:.1f} h, not "
                 f"~{hours_per_run:.1f} h — measure actual wall "
                 "time, do not trust this estimate for scheduling"),
    }


# -- year validity --------------------------------------------------------
# A year run is valid on the same rule as the day tier (a run is
# valid if it reached its planned duration or the fort died by game
# causes; discarded only for infrastructure), with one year
# difference: the driver logs run_end reason "day complete" for
# EVERY tier (m1_driver.py hardcodes it), so the reason string
# cannot tell a year run from a day run. The tier is proven by
# days_planned + end tick. A log whose days_planned is not 336 is
# not a year run at all.

def year_validity(run: dict[str, Any]) -> tuple[str, str]:
    """(verdict, reason) for one parsed run log as a year run.
    Verdicts: valid | discarded | unclassified | in_progress — the
    same set as evaluation.validity_verdict."""
    run = _require_dict(run, "run")
    days_planned = run.get("days_planned")
    if days_planned is None:
        return ("unclassified",
                "no days_planned in the log: cannot tell a year "
                "run from any other run")
    if not isinstance(days_planned, (int, float)) or isinstance(
            days_planned, bool):
        return ("unclassified",
                "days_planned is not a number: "
                f"{days_planned!r}")
    if abs(float(days_planned) - YEAR_DAYS) > 1e-9:
        return ("unclassified",
                "not a year run: days_planned is "
                f"{days_planned}, want {YEAR_DAYS}")
    verdict, reason = ev.validity_verdict(run)
    run_end = run.get("run_end") or {}
    end_reason = str(run_end.get("reason", "") or "")
    if verdict == "valid" and end_reason.lower() == "day complete":
        return ("valid",
                "reached planned duration (336 days); the driver "
                "logs 'day complete' for every tier — the tier is "
                "proven by days_planned and end tick, not the "
                "reason string")
    return verdict, reason


# -- year milestones ------------------------------------------------------
# The v1 milestones the day/season tiers cannot show, detected here
# where the evidence now exists. Conservative, like the v1
# detectors: positive evidence only, never a queue, never a claim
# before the system exists. These are reported as year_milestones
# and ARE folded into the v1 composite (scoring.milestones_from_log
# calls year_milestones_from_log, wired 2026-11-29).

_MOOD_RE = re.compile(r"^\s+(.+?) \([^)]*\) .*\| mood ([^|\s]+)",
                      re.MULTILINE)
_NO_MOOD = ("none", "None")


def _read_events_in_window(events_path: str | Path | None,
                           start_tick: int,
                           last_tick: int) -> list[dict[str, Any]]:
    """Daemon events journal rows in [start_tick, last_tick].
    Empty list when no journal is supplied or it cannot be read."""
    if events_path is None:
        return []
    out: list[dict[str, Any]] = []
    try:
        with open(events_path, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(e, dict):
                    continue
                t = e.get("tick")
                if t is not None and start_tick <= t <= last_tick:
                    out.append(e)
    except OSError:
        return []
    return out


def _event_tick(event: dict[str, Any]) -> Optional[int]:
    t = event.get("tick")
    return t if isinstance(t, int) and not isinstance(t, bool) else None


def _in_window(ticks: list[int], window: int,
               minimum: int) -> tuple[bool, str]:
    """Whether ``minimum`` or more of ``ticks`` fall inside any
    one ``window``-tick span. A group arriving together is a wave
    (migrants) or a party (a siege); a trickle is neither."""
    ticks = sorted(ticks)
    best = 0
    for i, t in enumerate(ticks):
        inside = sum(1 for u in ticks[i:] if u - t <= window)
        best = max(best, inside)
        if inside >= minimum:
            return True, (f"{inside} within one "
                          f"{window // TICKS_PER_DAY}-day window")
    return False, (f"at most {best} in any one "
                   f"{window // TICKS_PER_DAY}-day window — a "
                   "trickle, not a group")


def _migrant_wave(run: dict[str, Any],
                  events: list[dict[str, Any]] | None
                  ) -> tuple[bool, str]:
    """First migrant wave: 2+ ``citizen_new`` events inside one
    in-game season (the journal path), or, with no journal, a
    citizen count that grew by 2+ across the run (the log path:
    diary_citizens start/end — births are singletons over a year,
    so a gain of 2+ is migrants in practice, and the reason says
    which evidence was used). A single new citizen is a birth or
    a lone arrival, never a wave."""
    if events is not None:
        ticks = [_event_tick(e) for e in events
                 if e.get("type") == "citizen_new"]
        ticks = [t for t in ticks if t is not None]
        if not ticks:
            return False, ("no citizen_new events in the journal: "
                           "no migrants arrived")
        ok, detail = _in_window(ticks, MIGRANT_WAVE_WINDOW_TICKS,
                                MIGRANT_WAVE_MIN)
        if ok:
            return True, (f"migrant wave: {len(ticks)} new "
                          f"citizen(s) in the journal, {detail}")
        return False, (f"new citizens arrived ({len(ticks)}) but "
                       f"{detail}")
    start = run.get("citizens_start")
    end = run.get("citizens_end")
    if (isinstance(start, int) and isinstance(end, int)):
        if end - start >= MIGRANT_WAVE_MIN:
            return True, (f"population grew {start} -> {end} "
                          "(no events journal: counted as a "
                          "migrant wave — births are singletons "
                          "over a year, so a gain of 2+ is "
                          "migrants in practice)")
        return False, (f"population grew {start} -> {end}: fewer "
                       "than 2 new citizens, not a wave")
    return False, ("no events journal and no citizen counts in "
                   "the log: cannot tell whether migrants arrived")


def _siege_milestone(events: list[dict[str, Any]] | None
                     ) -> tuple[bool, str]:
    """First siege/ambush: an ``invasion`` event (the game
    announced an invasion — the watcher fires INVASION for it),
    or 3+ distinct hostile units (``threat`` / ``hostile_spawn``)
    inside one in-game season (a siege party arriving together).
    A lone hostile is an animal or a thief, never a siege. With
    no events journal the milestone is not detectable: the run
    log's snapshots never list hostiles."""
    if events is None:
        return False, ("not detectable: no events journal "
                       "supplied, and the run log never lists "
                       "hostiles")
    if any(e.get("type") == "invasion" for e in events):
        return True, "invasion event in the journal"
    hostile_ticks: dict[int, int] = {}
    for e in events:
        if e.get("type") not in ("threat", "hostile_spawn"):
            continue
        data = e.get("data")
        uid = (data.get("unit_id") if isinstance(data, dict)
               else None)
        t = _event_tick(e)
        if isinstance(uid, int) and t is not None:
            hostile_ticks.setdefault(uid, t)
    if not hostile_ticks:
        return False, "no hostile units in the journal"
    ticks = sorted(hostile_ticks.values())
    ok, detail = _in_window(ticks, SIEGE_WINDOW_TICKS,
                            SIEGE_MIN_HOSTILES)
    if ok:
        return True, (f"siege/ambush party: "
                      f"{len(hostile_ticks)} distinct hostile "
                      f"unit(s) in the journal, {detail}")
    return False, (f"{len(hostile_ticks)} hostile unit(s) in the "
                   f"journal but {detail} — a lone hostile is "
                   "an animal or a thief, not a siege")


def _season_of(event: dict[str, Any]) -> Optional[int]:
    """Season index for a season_change event: 0 spring, 1 summer,
    2 autumn, 3 winter. The event carries season_index; older
    rows carry only the season name."""
    data = event.get("data")
    if isinstance(data, dict):
        idx = data.get("season_index")
        if isinstance(idx, int) and not isinstance(idx, bool) \
                and 0 <= idx <= 3:
            return idx
        name = data.get("season")
        if isinstance(name, str):
            names = ("spring", "summer", "autumn", "winter")
            low = name.strip().lower()
            if low in names:
                return names.index(low)
    return None


def _winter_from_log(run: dict[str, Any]) -> tuple[bool, str]:
    """Winter survived, from the run log alone: the run's end date
    falls in a later in-game year than its start date (any
    336-day run crosses the year's end, and winter is months
    10-12 of the start year), and the fort was still alive then
    (citizens_end > 0, or a completion run_end reason when no
    citizen count was recorded)."""
    date = run.get("date")
    start_tick = run.get("start_tick") or 0
    run_end = run.get("run_end") or {}
    last_tick = (run_end.get("tick") or run.get("end_tick")
                 or start_tick)
    days_lasted = max(0.0, (last_tick - start_tick) / TICKS_PER_DAY)
    if not isinstance(date, str):
        return False, ("no start date in the log: cannot tell "
                       "whether the run crossed into a new year")
    try:
        year, month, day = (int(p) for p in date.split("-"))
    except ValueError:
        return False, (f"start date {date!r} is not YYYY-MM-DD: "
                       "cannot tell whether the run crossed into "
                       "a new year")
    # 28-day months, 12 months a year.
    total_days = (month - 1) * 28 + (day - 1) + int(days_lasted)
    end_year = year + total_days // 336
    if end_year <= year:
        return False, (f"run lasted {days_lasted:.0f} day(s) from "
                       f"{date}: it never reached the next year, "
                       "so no winter was survived")
    end_citizens = run.get("citizens_end")
    if isinstance(end_citizens, int) and end_citizens > 0:
        return True, (f"fort alive at {end_citizens} citizens "
                      f"after reaching year {end_year}: it lived "
                      "through winter (months 10-12)")
    if isinstance(end_citizens, int) and end_citizens <= 0:
        return False, (f"run reached year {end_year} but ended "
                       "with 0 citizens: the fort did not "
                       "survive winter")
    if run.get("in_progress"):
        return False, ("run is in progress and has no current "
                       "citizen count: the earlier segment's "
                       "completion reason cannot prove this winter")
    end_reason = str(run_end.get("reason", "") or "").lower()
    if end_reason in _COMPLETION_REASONS:
        return True, (f"run reached year {end_year} and ended "
                      f"'{run_end.get('reason')}': the fort was "
                      "alive past winter")
    return False, (f"run reached year {end_year} but no citizen "
                   "count and no completion reason say whether "
                   "the fort was alive past winter")


def _winter_milestone(run: dict[str, Any],
                      events: list[dict[str, Any]] | None
                      ) -> tuple[bool, str]:
    """First winter survived: a ``season_change`` to winter
    followed by a later ``season_change`` to spring or a ``year``
    event (the journal path), or the log path (the run crossed
    into a new year with the fort alive). Either positive
    evidence counts; the reason names which fired."""
    if events is not None:
        seasons = [(t, _season_of(e)) for e in events
                   if e.get("type") == "season_change"
                   for t in [_event_tick(e)] if t is not None]
        seasons = [(t, s) for t, s in seasons if s is not None]
        years = [t for e in events if e.get("type") == "year"
                 for t in [_event_tick(e)] if t is not None]
        winter_ticks = [t for t, s in seasons if s == 3]
        if winter_ticks:
            first_winter = min(winter_ticks)
            spring_after = [t for t, s in seasons
                            if s == 0 and t > first_winter]
            year_after = [t for t in years if t > first_winter]
            if spring_after:
                return True, ("winter survived: season_change to "
                              "winter, then to spring in the "
                              "journal")
            if year_after:
                return True, ("winter survived: season_change to "
                              "winter, then a new-year event in "
                              "the journal")
            # Winter began but the journal never shows spring:
            # that silence is not evidence the fort died in
            # winter (a polling gap drops season_change rows),
            # so fall through to the log path below.
    return _winter_from_log(run)


def _mood_states(run: dict[str, Any]) -> dict[str, list[str]]:
    """Per-dwarf mood values across the run's snapshots, in order.

    Mirrors the season tier's detector (season_tier.py lives in
    a parallel track worktree, not in this repo yet — see the
    module docstring). The snapshot text carries one line per
    dwarf: ``Name (Profession, 42y, F) ... | mood Fey | wounds 0
    | ...``. A dwarf with no mood reads ``mood none`` (or ``mood
    None`` from an older collect). Snapshots with no unit lines
    (diffed snapshots) contribute nothing. Returns {dwarf name:
    [values]}.
    """
    run = _require_dict(run, "run")
    snapshots = _require_list(run.get("snapshots") or [],
                              "run snapshots")
    states: dict[str, list[str]] = {}
    for snap in snapshots:
        if not isinstance(snap, dict):
            continue
        text = snap.get("text") or ""
        if not isinstance(text, str):
            continue
        for m in _MOOD_RE.finditer(text):
            name, mood = m.group(1).strip(), m.group(2).strip()
            if name:
                states.setdefault(name, []).append(mood)
    return states


def _mood_milestone(run: dict[str, Any]) -> tuple[bool, str]:
    """First mood resolved: a dwarf seen with an active mood in an
    earlier snapshot, then seen with ``mood none`` in a later
    snapshot while still listed (alive). A dwarf that vanishes
    from the snapshots is not counted — it may have died.
    Mirrors the season tier's detector; see _mood_states."""
    states = _mood_states(run)
    resolved: list[str] = []
    vanished: list[str] = []
    for name, values in states.items():
        active_at = next((i for i, v in enumerate(values)
                          if v not in _NO_MOOD), None)
        if active_at is None:
            continue
        if any(v in _NO_MOOD for v in values[active_at + 1:]):
            resolved.append(name)
        else:
            vanished.append(name)
    if resolved:
        return True, ("mood resolved for "
                      + ", ".join(sorted(resolved)))
    if vanished:
        return False, ("dwarf(s) seen in a mood but never seen "
                       "with it cleared: "
                       + ", ".join(sorted(vanished))
                       + " — a vanished dwarf is not a resolved "
                       "mood")
    return False, "no dwarf seen in a strange mood"


def year_milestones_from_log(
        run: dict[str, Any],
        events_path: str | Path | None = None
        ) -> tuple[set[str], dict[str, str]]:
    """Detect the year milestones from a parsed run log (plus
    the daemon events journal where a detector needs it).

    Returns (achieved, reasons): achieved is the subset of
    YEAR_MILESTONES with positive evidence; reasons records,
    for every milestone, why it did or did not count — so a False
    is auditable, not silent. "First trade", "first caravan
    traded", and "first artifact" are always False with their
    reason: no trade action exists in actions.ACTIONS and no
    trade-completion or artifact event exists, so they are not
    detectable yet — a caravan cycle is not a trade, and report
    text mentioning "artifact" is an unvalidated diary keyword,
    not a verified artifact signal.
    """
    run = _require_dict(run, "run")
    achieved: set[str] = set()
    reasons: dict[str, str] = {}

    start_tick = run.get("start_tick") or 0
    run_end = run.get("run_end") or {}
    last_tick = (run_end.get("tick") or run.get("end_tick")
                 or start_tick)
    events = (_read_events_in_window(events_path, start_tick,
                                     last_tick)
              if events_path is not None else None)

    wave_ok, wave_reason = _migrant_wave(run, events)
    if wave_ok:
        achieved.add("first migrant wave")
    reasons["first migrant wave"] = wave_reason

    siege_ok, siege_reason = _siege_milestone(events)
    if siege_ok:
        achieved.add("first siege/ambush")
    reasons["first siege/ambush"] = siege_reason

    winter_ok, winter_reason = _winter_milestone(run, events)
    if winter_ok:
        achieved.add("first winter survived")
    reasons["first winter survived"] = winter_reason

    mood_ok, mood_reason = _mood_milestone(run)
    if mood_ok:
        achieved.add("first mood resolved")
    reasons["first mood resolved"] = mood_reason

    reasons["first trade"] = (
        "not detectable: no trade action exists in "
        "actions.ACTIONS and no trade-completion event exists")
    reasons["first caravan traded"] = (
        "not detectable: a caravan arriving and leaving is a "
        "cycle, not a trade — no trade-completion event exists")
    reasons["first artifact"] = (
        "not detectable: no artifact event exists in the harness "
        "yet, and report text mentioning 'artifact' is an "
        "unvalidated diary keyword, not a verified artifact "
        "signal")
    return achieved, reasons


def year_evidence(run: dict[str, Any],
                  events_path: str | Path | None = None
                  ) -> dict[str, Any]:
    """The raw counts behind the year milestones, for audit: how
    many citizen_new / hostile / invasion / season_change events
    the journal held in the run window, and the citizen counts
    from the log. Unknown (None) when no journal was supplied —
    never 0."""
    run = _require_dict(run, "run")
    start_tick = run.get("start_tick") or 0
    run_end = run.get("run_end") or {}
    last_tick = (run_end.get("tick") or run.get("end_tick")
                 or start_tick)
    evidence: dict[str, Any] = {
        "citizens_start": run.get("citizens_start"),
        "citizens_end": run.get("citizens_end"),
        "citizen_new_events": None,
        "hostile_units": None,
        "invasion_events": None,
        "winter_seen": None,
    }
    if events_path is None:
        return evidence
    events = _read_events_in_window(events_path, start_tick,
                                    last_tick)
    evidence["citizen_new_events"] = sum(
        1 for e in events if e.get("type") == "citizen_new")
    hostile_ids = set()
    for e in events:
        if e.get("type") in ("threat", "hostile_spawn"):
            data = e.get("data")
            uid = (data.get("unit_id") if isinstance(data, dict)
                   else None)
            if isinstance(uid, int):
                hostile_ids.add(uid)
    evidence["hostile_units"] = len(hostile_ids)
    evidence["invasion_events"] = sum(
        1 for e in events if e.get("type") == "invasion")
    evidence["winter_seen"] = any(
        _season_of(e) == 3 for e in events
        if e.get("type") == "season_change")
    return evidence


# -- year scoring ---------------------------------------------------------

def compare_to_season_baseline(year_v1: float,
                               season_baseline: dict[str, Any]
                               ) -> dict[str, Any]:
    """Compare one year run's v1 composite against the season-tier
    baseline (the season suite's median, IQR, survival rate, and
    n, as evaluation.suite_stats reports them).

    A single year run never establishes an ordering: the verdict
    says where the run sits relative to the season IQR and stops
    there. A thin baseline (fewer than 3 season runs, or no IQR)
    gives no comparison at all.
    """
    year_v1 = _require_number(year_v1, "year_v1")
    season_baseline = _require_dict(season_baseline,
                                    "season_baseline")
    median = season_baseline.get("median")
    q1 = season_baseline.get("q1")
    q3 = season_baseline.get("q3")
    n = season_baseline.get("n")
    out: dict[str, Any] = {
        "year_v1": round(year_v1, 1),
        "season_median_v1": (round(median, 1)
                             if isinstance(median, (int, float))
                             and not isinstance(median, bool)
                             else None),
        "season_q1": (round(q1, 1) if isinstance(q1, (int, float))
                      and not isinstance(q1, bool) else None),
        "season_q3": (round(q3, 1) if isinstance(q3, (int, float))
                      and not isinstance(q3, bool) else None),
        "season_n": n if isinstance(n, int) else None,
        "delta": None,
        "within_season_iqr": None,
        "verdict": "",
    }
    if (not isinstance(n, int) or n < 3
            or not isinstance(median, (int, float))
            or isinstance(median, bool)
            or not isinstance(q1, (int, float))
            or isinstance(q1, bool)
            or not isinstance(q3, (int, float))
            or isinstance(q3, bool)):
        out["verdict"] = (
            "no comparison: season baseline too thin (need n >= 3 "
            "with an IQR)")
        return out
    out["delta"] = round(year_v1 - float(median), 1)
    within = float(q1) <= year_v1 <= float(q3)
    out["within_season_iqr"] = within
    if within:
        out["verdict"] = (
            "year score sits inside the season-tier IQR — no "
            "ordering claim from one run")
    elif year_v1 > float(q3):
        out["verdict"] = (
            "year score above the season-tier IQR — suggestive, "
            "not conclusive (one run)")
    else:
        out["verdict"] = (
            "year score below the season-tier IQR — suggestive, "
            "not conclusive (one run)")
    return out


def score_year_run(run_log: str | Path,
                   store: Any = None,
                   events_path: str | Path | None = None,
                   wealth_start: Optional[float] = None,
                   wealth_end: Optional[float] = None,
                   model: Optional[str] = None,
                   start_save: str = "region2-00125-04-01-clean",
                   scenario_id: Optional[str] = None,
                   repeat: Optional[int] = None,
                   harness_commit: Optional[str] = None,
                   cost_usd: Optional[float] = None,
                   season_baseline: Optional[dict[str, Any]] = None,
                   ) -> dict[str, Any]:
    """Score one year run log.

    Raises ValueError when the log is not a year run
    (days_planned != 336) — a season log scored as a year would
    be a lie, not a comparison. The v1 composite is computed by
    scoring.compute_score exactly as the day tier computes it;
    the v2 score and run summary come from the same layer. The
    year layer adds: year milestones (folded into the v1
    composite via scoring.milestones_from_log, +2 each, cap +10;
    reported separately here with their standalone bonus for
    audit), year validity (the driver-gap-aware rule), the
    wall-clock estimate vs actual, and the season-baseline
    comparison when a baseline is supplied. The base manifest is
    included under "manifest" so build_year_manifest can enrich
    it without recomputing anything.
    """
    run = parse_run_log(run_log)
    days_planned = run.get("days_planned")
    if (days_planned is None
            or not isinstance(days_planned, (int, float))
            or isinstance(days_planned, bool)
            or abs(float(days_planned) - YEAR_DAYS) > 1e-9):
        raise ValueError(
            f"not a year run: days_planned is {days_planned!r}, "
            f"want {YEAR_DAYS}")

    manifest = ev.build_manifest(
        run_log, store=store, events_path=events_path,
        wealth_start=wealth_start, wealth_end=wealth_end,
        model=model, start_save=start_save,
        scenario_id=scenario_id, tier="year", repeat=repeat,
        harness_commit=harness_commit, cost_usd=cost_usd)
    score_v1 = manifest["score_v1"]

    milestones, reasons = year_milestones_from_log(
        run, events_path=events_path)
    would_be_bonus = milestone_bonus(milestones)
    validity, validity_reason = year_validity(run)
    evidence = year_evidence(run, events_path=events_path)

    efficiency = manifest["efficiency"]
    wall_actual = efficiency.get("wall_clock_s")
    wall_est = estimate_wall_clock(YEAR_DAYS, 1)
    wall = {
        "actual_s": wall_actual,
        "actual_hours": (round(wall_actual / 3600.0, 2)
                         if wall_actual is not None else None),
        "estimated_hours_per_run": wall_est["hours_per_run"],
        "daemon_hours_per_run": wall_est["daemon_hours_per_run"],
        "wall_clock_s_per_day": efficiency.get(
            "wall_clock_s_per_day"),
    }

    comparison = None
    if season_baseline is not None:
        comparison = compare_to_season_baseline(
            float(score_v1["composite"]), season_baseline)

    run_end = run.get("run_end") or {}
    gaps = list(manifest.get("gaps") or [])
    if (run_end.get("reason", "") or "").lower() == "day complete":
        gaps.append(
            "driver run_end reason is 'day complete' for a year "
            "run (the driver hardcodes it; the tier is proven by "
            "days_planned and end tick)")
    if events_path is None:
        gaps.append(
            "no events journal supplied: first siege/ambush is "
            "not detectable, and the migrant wave rests on the "
            "log's citizen counts alone")

    not_recorded: dict[str, str] = {}
    if "first trade" not in milestones:
        not_recorded["first trade"] = reasons["first trade"]
    if "first caravan traded" not in milestones:
        not_recorded["first caravan traded"] = (
            reasons["first caravan traded"])
    if "first artifact" not in milestones:
        not_recorded["first artifact"] = reasons["first artifact"]

    return {
        "tier": "year",
        "scenario_id": scenario_id,
        "repeat": repeat,
        "days_planned": YEAR_DAYS,
        "days_lasted": manifest["score_v1"]["evidence"][
            "days_lasted"],
        "validity": validity,
        "validity_reason": validity_reason,
        "score_v1": score_v1,
        "score_v2": manifest["score_v2"],
        "run_summary": manifest["run_summary"],
        "year_milestones": sorted(milestones),
        "year_milestone_reasons": reasons,
        "year_milestone_bonus_would_be": round(would_be_bonus, 1),
        "year_milestone_note": (
            "year milestones are folded into the v1 composite "
            "(scoring.milestones_from_log, +2 each, total "
            "milestone bonus capped at +10); this field is "
            "milestone_bonus() of the year milestones alone, not "
            "the marginal contribution when the cap binds"),
        "year_evidence": evidence,
        "wall_clock": wall,
        "season_baseline_comparison": comparison,
        "gaps": gaps,
        "not_recorded": not_recorded,
        "manifest": manifest,
    }


# -- year manifest ----------------------------------------------------------

def build_year_manifest(run_log: str | Path,
                        store: Any = None,
                        events_path: str | Path | None = None,
                        wealth_start: Optional[float] = None,
                        wealth_end: Optional[float] = None,
                        model: Optional[str] = None,
                        start_save: str = "region2-00125-04-01-clean",
                        scenario_id: Optional[str] = None,
                        repeat: Optional[int] = None,
                        harness_commit: Optional[str] = None,
                        cost_usd: Optional[float] = None,
                        season_baseline: Optional[dict[str, Any]] = None,
                        ) -> dict[str, Any]:
    """Build the year manifest for one year run log: the base
    manifest (evaluation.build_manifest, tier="year") plus a
    ``year`` block carrying the year layer, with the validity
    verdict replaced by the year rule. A score without a
    manifest is not a benchmark result; the year manifest is
    the reproducibility record for a year run."""
    scored = score_year_run(
        run_log, store=store, events_path=events_path,
        wealth_start=wealth_start, wealth_end=wealth_end,
        model=model, start_save=start_save,
        scenario_id=scenario_id, repeat=repeat,
        harness_commit=harness_commit, cost_usd=cost_usd,
        season_baseline=season_baseline)
    manifest = scored["manifest"]
    manifest["validity"] = scored["validity"]
    manifest["validity_reason"] = scored["validity_reason"]
    manifest["gaps"] = scored["gaps"]
    manifest["year"] = {
        "days_planned": scored["days_planned"],
        "days_lasted": scored["days_lasted"],
        "milestones": scored["year_milestones"],
        "milestone_reasons": scored["year_milestone_reasons"],
        "milestone_bonus_would_be": (
            scored["year_milestone_bonus_would_be"]),
        "milestone_note": scored["year_milestone_note"],
        "evidence": scored["year_evidence"],
        "wall_clock": scored["wall_clock"],
        "season_baseline_comparison": (
            scored["season_baseline_comparison"]),
        "not_recorded": scored["not_recorded"],
    }
    return manifest


def write_year_manifest(run_log: str | Path,
                        path: str | Path | None = None,
                        **kwargs: Any) -> Path:
    """Build a year manifest for ``run_log`` and write it as JSON
    next to the log (``<log>.year-manifest.json`` by default).
    Returns the path."""
    manifest = build_year_manifest(run_log, **kwargs)
    out = (Path(path) if path is not None
           else Path(str(run_log) + ".year-manifest.json"))
    out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return out


def load_year_manifest(path: str | Path) -> dict[str, Any]:
    """Load a year manifest written by write_year_manifest."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


# -- year suite statistics --------------------------------------------------

def year_suite_stats(manifests: list[dict[str, Any]]
                     ) -> dict[str, Any]:
    """Aggregate suite statistics for a list of year manifests
    (build_year_manifest output).

    The headline is the median v1 composite across the suite, with
    IQR, min/max, and survival rate (evaluation.suite_stats).
    With 1 repeat per scenario, each per-scenario median is that
    scenario's single run, and the both-repeats rate is None —
    the suite has no repeated scenario to measure reliability
    from. The year milestones seen across the suite are reported
    alongside.
    """
    manifests = _require_list(manifests, "manifests")
    entries: list[dict[str, Any]] = []
    milestones_seen: set[str] = set()
    for m in manifests:
        m = _require_dict(m, "year manifest")
        score_v1 = _require_dict(m.get("score_v1"), "score_v1")
        entries.append({
            "composite": score_v1.get("composite"),
            "survived": m.get("validity") == "valid",
            "scenario_id": m.get("scenario_id") or "unknown",
        })
        year = m.get("year") or {}
        for ms in year.get("milestones") or []:
            if isinstance(ms, str):
                milestones_seen.add(ms)
    stats = ev.suite_stats(entries)
    stats["scenarios_covered"] = sorted(
        {e["scenario_id"] for e in entries})
    stats["year_milestones_seen"] = sorted(milestones_seen)
    return stats


# -- year reporting ---------------------------------------------------------

def format_year_summary(manifest: dict[str, Any]) -> str:
    """Short human-readable year report (the form the user sees
    at the end of a year run). Fixed shape; only the numbers in
    it change, never its length class. The report goes to the
    human and to the log, never back into a running model."""
    manifest = _require_dict(manifest, "manifest")
    score_v1 = _require_dict(manifest.get("score_v1"), "score_v1")
    dims = score_v1.get("dimensions") or {}
    year = manifest.get("year") or {}
    lines = [
        f"Year run — {manifest.get('model')}, "
        f"{manifest.get('scenario_id') or 'unknown scenario'}, "
        f"{manifest.get('date')}, "
        f"{year.get('days_lasted')}/{year.get('days_planned')} "
        f"day(s) ({manifest.get('validity')}: "
        f"{manifest.get('validity_reason')})",
        f"Score: {score_v1.get('composite')}/100 "
        f"(survival {dims.get('survival')}, "
        f"lives {dims.get('lives')}, wealth {dims.get('wealth')}, "
        f"needs {dims.get('needs')}, growth {dims.get('growth')}, "
        f"competence {dims.get('competence')}, "
        f"threats {dims.get('threats')}; "
        f"milestones: "
        f"{', '.join(score_v1.get('milestones') or []) or 'none'})",
        "Year milestones: "
        + (", ".join(year.get("milestones") or []) or "none")
        + (f" (would add "
           f"+{year.get('milestone_bonus_would_be')} to v1 if "
           "folded in — not folded in; see the milestone note)"
           if year.get("milestones") else ""),
    ]
    wall = year.get("wall_clock") or {}
    actual = wall.get("actual_hours")
    lines.append(
        "Wall clock: "
        + (f"{actual:.2f} h actual vs "
           f"{wall.get('estimated_hours_per_run')} h estimated"
           if actual is not None else
           "unknown actual vs "
           f"{wall.get('estimated_hours_per_run')} h estimated")
        + (f" (daemon pace would be "
           f"~{wall.get('daemon_hours_per_run')} h)"
           if wall.get("daemon_hours_per_run") is not None else ""))
    comp = year.get("season_baseline_comparison")
    if comp:
        lines.append(
            "Season-tier baseline: year v1 "
            f"{comp.get('year_v1')} vs season median "
            f"{comp.get('season_median_v1')} "
            f"(delta {comp.get('delta')}) — {comp.get('verdict')}")
    not_recorded = year.get("not_recorded") or {}
    if not_recorded:
        lines.append("Not recorded: " + "; ".join(
            f"{k} ({v})" for k, v in not_recorded.items()))
    return "\n".join(lines)
