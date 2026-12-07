"""Model benchmarking score (GOAL.md item 15).

A smart, sophisticated scoring system so different AI models can be
benchmarked against each other on the same fort. Computed by the
HARNESS from live game state, the run log, and the store — never
self-reported by the model. Same start conditions for every run
(clean 04-01 base, fixed tick budget), so scores are comparable.

Dimensions (each 0-100) and weights — survival and lives dominate,
wealth is low, milestones are a bonus, so building cheap junk to
inflate value cannot win:

    survival   30  in-game days lasted vs the run's planned duration
    lives      30  citizen deaths; preventable (thirst/starvation)
                    penalised heaviest, then combat, then mood/other
    wealth     10  fortress-value growth (end - start) / start
    needs      10  drink/food never hitting zero; no dwarf left
                    dangerously hungry/thirsty
    growth      5  population change, workshops built, beds/rooms
    competence 10  idle ticks, failed actions, repeated failures,
                    model reliability, suggestion handling
    threats     5  dwarves lost to hostiles
    milestones  +2 each (cap +10): first brew, first bed, first farm,
                    first trade, first mood resolved

The composite is the weighted sum (0-100) plus the milestone bonus,
capped at 100. The per-dimension breakdown is always reported
alongside the composite, so a score never hides a tradeoff.

Wealth (see docs/SCORING.md for the full definition): there is NO
direct wealth read in DFHack 0.47.05-r8 (df.global.ui has no `wealth`
field, dfhack.economy is nil — verified live 2026-11-27). Fortress
value is the sum of dfhack.items.getValue over the fort's own items
(IN_PLAY, excluding trader-held goods, items lying on the ground, and
abstract world artifacts; lua/wealth.lua, GET /v1/wealth). It is the
fort's total item value (imports + created), NOT the z-screen created
wealth — the module never claims otherwise.

Scores are stored in a leaderboard (scores.db in the daemon state
dir) with model, start save, tick budget, and date, so runs
accumulate into a real comparison. DF's own RNG means exact
reproducibility may not hold — the leaderboard records the date and
the run log, and repeat runs should be averaged where it matters.

Distinct from the dfkit See/Target/Act/Verify scorecard (GOAL.md
step 11), which scores the HARNESS, not the model.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

# -- weights ------------------------------------------------------------
# Survival and lives dominate; wealth is low; milestones are a bonus.
WEIGHTS: dict[str, float] = {
    "survival": 30.0,
    "lives": 30.0,
    "wealth": 10.0,
    "needs": 10.0,
    "growth": 5.0,
    "competence": 10.0,
    "threats": 5.0,
}
MILESTONE_BONUS_EACH = 2.0
MILESTONE_BONUS_CAP = 10.0

# -- thresholds (live-verified, phase 1) ---------------------------------
# Hunger climbs 1/tick; a dwarf eats at ~40,000. Thirst climbs 1/tick;
# a dwarf drinks at ~20,000. "Dangerously" above the trigger means the
# dwarf could not eat/drink when it needed to (no food/drink available).
HUNGER_TRIGGER = 40_000
THIRST_TRIGGER = 20_000
HUNGER_DANGEROUS = 50_000
THIRST_DANGEROUS = 30_000
TICKS_PER_DAY = 1200

# Death-cause classification (from the store's diagnose_death cause).
# Check order is the semantics, not an accident: combat first (a
# hostile kill stays combat whatever the dwarf's mood), then mood,
# then preventable. An insane dwarf (melancholy / raving / berserk)
# will not eat or drink however much is in stock, so a need-death
# while insane is an insanity death, not a supply failure
# (audit #1+#10; store.diagnose_death writes "died of thirst while
# insane (melancholy; ...)"). Checking thirst/hunger first scored
# those deaths preventable (-40, penalised heaviest), blaming the
# fort for deaths no brewing could have prevented. Deliberate
# eval-semantics change: a mixed cause re-scores preventable -> mood
# (-40 -> -15 in lives_score). The stored evals hold no death at all
# (Nov 28/29 runs, deaths []), so no stored score changes; only
# future runs with an insane need-death score differently.
_PREVENTABLE = ("thirst", "starv", "hunger", "dehydrat")
_COMBAT = ("combat", "killed", "slain", "wound", "attack", "maul")
_MOOD = ("mood", "insane", "melancholy", "tantrum", "berserk",
         "stark raving")


def classify_death(cause: str) -> str:
    """Classify a death cause: preventable | combat | mood | other.

    Preventable means the fort failed the dwarf (thirst/starvation) —
    penalised heaviest. Combat is a hostile kill. Mood is a strange
    mood / insanity death. Anything else is 'other'. Precedence:
    combat, then mood, then preventable — so "died of thirst while
    insane" is mood, while plain "died of thirst" stays preventable.
    """
    c = (cause or "").lower()
    if any(k in c for k in _COMBAT):
        return "combat"
    if any(k in c for k in _MOOD):
        return "mood"
    if any(k in c for k in _PREVENTABLE):
        return "preventable"
    return "other"


def _clamp(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


# -- tick frames (GLM P4, 2026-11-29) --------------------------------------
# The run log's window is YEAR-LOCAL: start_tick/end_tick are
# df.global.cur_year_tick values (0..403199), and end_tick is
# unwrapped (start_tick + tick budget, so it can exceed 403199
# across a year boundary). The Store's ticks are ABSOLUTE
# (year * 403200 + year_tick; store.py, clock.py), except
# pre-LP-14 rows, which carry bare year_ticks. The daemon events
# journal is year-local AND carries a ``year`` field. Comparing
# frames without converting was the pattern-4 bug: absolute store
# ticks never land in a year-local window, so deaths were
# structurally empty and lives/needs structurally 100.
#
# The one conversion seam is store_tick_in_window / event_in_window:
# with the run year known (from the log's date) the comparison is
# exact, in absolute ticks — a death from another year at the same
# year_tick does NOT match, and multi-year spans work. Without a
# parseable date they fall back to a year-local modulo comparison,
# which assumes a sub-year span (documented limitation: a dateless
# run longer than a year over-matches).

TICKS_PER_YEAR = 403200  # mirrors store.TICKS_PER_YEAR / clock.py
# Neutral value for the needs dimension's dangerous-counters half
# when no store covers the run (same convention as wealth's
# neutral 50 when unmeasured): the unknown fraction contributes
# its midpoint, never 0 (which would claim a measurement).
NEEDS_DANGEROUS_UNKNOWN_FRACTION = 0.5
# Neutral lives value when citizen deaths are unmeasurable from
# every source (no store coverage AND no population trace in the
# log): the dimension is unknown, not 100.
LIVES_UNKNOWN = 50.0

_POPULATION_RE = re.compile(r"Population:\s*(\d+)\s+citizens")


def _is_int(value: Any) -> bool:
    """int, excluding bool (True is an int in Python)."""
    return isinstance(value, int) and not isinstance(value, bool)


def effective_model(run: dict[str, Any],
                    override: Optional[str] = None) -> str:
    """Model identity for a parsed run.

    A resumed run's run_start names the first segment's model, which
    can differ from the model actually serving later calls. Prefer
    the latest resumed segment's call record; fall back to run_start
    only when that segment logged no usable call.
    """
    for value in (override, run.get("segment_model"), run.get("model")):
        if isinstance(value, str) and value:
            return value
    return "unknown"


def run_local_tick(tick: int) -> int:
    """Absolute (or legacy bare) Store tick -> year-local tick
    within its year (tick modulo 403200). Bare year_ticks pass
    through unchanged. Raises TypeError on a non-int tick."""
    if not _is_int(tick):
        raise TypeError(
            f"tick must be an int, got {type(tick).__name__}")
    return tick % TICKS_PER_YEAR


def run_year_from_date(date: Any) -> Optional[int]:
    """Calendar year from a run date ("125-04-01" -> 125), or
    None when the date is missing or malformed. Untrusted input:
    never raises."""
    if not isinstance(date, str):
        return None
    head = date.split("-", 1)[0].strip()
    if not head.isdigit():
        return None
    year = int(head)
    return year if year >= 1 else None


def year_local_in_window(tick: int, start_tick: int,
                         end_tick: int) -> bool:
    """Is year-local ``tick`` inside the year-local window
    [start_tick, end_tick]? end_tick may be unwrapped past
    403199 (a run crossing the year boundary) or, defensively,
    wrapped below start_tick (an older emitter); both are
    handled."""
    if end_tick < start_tick:
        end_tick += TICKS_PER_YEAR
    if start_tick <= tick <= end_tick:
        return True
    if end_tick >= TICKS_PER_YEAR:
        return tick <= end_tick - TICKS_PER_YEAR
    return False


def store_tick_in_window(store_tick: Any, start_tick: int,
                         end_tick: int,
                         run_year: Optional[int] = None) -> bool:
    """The conversion seam: is a Store tick inside the run's
    window? ``store_tick`` is an absolute Store tick (or a legacy
    bare year_tick). With ``run_year`` known the comparison is
    exact in absolute ticks (a bare tick is read as the run
    year's year-local tick); without it, the year-local modulo
    fallback applies (sub-year spans only — see the header
    comment). Non-int ticks never match."""
    if not _is_int(store_tick):
        return False
    if not _is_int(start_tick) or not _is_int(end_tick):
        return False
    if end_tick < start_tick:
        end_tick += TICKS_PER_YEAR
    if run_year is not None:
        base = run_year * TICKS_PER_YEAR
        t = (store_tick if store_tick >= TICKS_PER_YEAR
             else store_tick + base)
        return base + start_tick <= t <= base + end_tick
    return year_local_in_window(run_local_tick(store_tick),
                                start_tick, end_tick)


def event_in_window(ev: Any, start_tick: int, end_tick: int,
                    run_year: Optional[int] = None,
                    wallclock: Optional[tuple[float, float]] = None
                    ) -> bool:
    """Is a daemon-journal event inside the run's window? Events
    are year-local and carry a ``year`` field; with both known
    the comparison is exact in absolute ticks (the journal mixes
    years — a year-126 event at the run's year_ticks is NOT the
    run's event), so multi-year runs and same-tick repeats in
    other years are excluded. Without a year on the event (or on
    the run) it falls back to the year-local window. Malformed
    events (non-dict, non-int tick/year, tick outside
    0..403199 when a year is present) never match, never raise.
    A year < 1 is treated as unknown, not as year 0.

    ``wallclock`` is the run's (first_ts, last_ts + grace) in
    epoch seconds, from the log's own record timestamps: the
    anchor is reloaded between repeats, so the SAME game ticks
    recur in every repeat of a suite, and the tick window alone
    cannot tell repeat 5's events from repeat 1's. An event with
    a numeric ``at`` outside the wall-clock window is not the
    run's event; an event with no usable ``at`` falls back to
    the tick window (it cannot be excluded, and the old code
    counted it)."""
    if not isinstance(ev, dict):
        return False
    tick = ev.get("tick")
    if not _is_int(tick):
        return False
    if not _is_int(start_tick) or not _is_int(end_tick):
        return False
    if end_tick < start_tick:
        end_tick += TICKS_PER_YEAR
    year = ev.get("year")
    if _is_int(year) and year >= 1 and run_year is not None:
        if tick < 0 or tick >= TICKS_PER_YEAR:
            return False
        base = run_year * TICKS_PER_YEAR
        if not (base + start_tick
                <= year * TICKS_PER_YEAR + tick
                <= base + end_tick):
            return False
    elif not year_local_in_window(tick, start_tick, end_tick):
        return False
    if wallclock is not None:
        at = ev.get("at")
        if (isinstance(at, (int, float))
                and not isinstance(at, bool)):
            lo, hi = wallclock
            if not (lo <= at <= hi):
                return False
    return True


def parse_population(text: str) -> Optional[int]:
    """Parse the `Population: N citizens` line from a snapshot's
    text. None when the line is absent (a diffed snapshot)."""
    m = _POPULATION_RE.search(text or "")
    if not m:
        return None
    return int(m.group(1))


def deaths_from_log(run: dict[str, Any]
                    ) -> tuple[list[dict[str, Any]], str, bool]:
    """Log fallback for citizen deaths (the fallback compute_score's
    docstring promises): the population trace across the run. A
    citizen death persists as a lower population at every later
    snapshot, so each downward step in the trace is a death —
    with no cause (the log carries none), so each inferred death
    is kind "other" (-10). Returns (deaths, basis, has_trace):
    basis says what the trace showed. No population trace at all
    -> ([], "no population trace in the log", False), and the
    caller must treat lives as unknown, not 0 deaths. Caveat: a
    death and an arrival between two snapshots net out and stay
    invisible; the basis says so when the trace ever rose (an
    arrival happened)."""
    pops: list[int] = []
    for r in run.get("records") or []:
        if not isinstance(r, dict):
            continue
        if r.get("kind") == "diary_citizens":
            count = r.get("count")
            if _is_int(count):
                pops.append(count)
        elif r.get("kind") == "snapshot":
            pop = parse_population(r.get("text", ""))
            if pop is not None:
                pops.append(pop)
    if not pops:
        return [], "no population trace in the log", False
    deaths_n = 0
    for prev, cur in zip(pops, pops[1:]):
        if cur < prev:
            deaths_n += prev - cur
    deaths = [{"unit_id": None, "tick": None,
               "cause": "unknown (log fallback: population trace)",
               "kind": "other"} for _ in range(deaths_n)]
    basis = (f"log population trace: {pops[0]} -> {pops[-1]} "
             f"(max {max(pops)}); {deaths_n} inferred death(s)")
    if max(pops) > pops[0]:
        basis += " — arrivals may mask deaths"
    return deaths, basis, True


def _run_window(run: dict[str, Any]
                ) -> tuple[int, int, int, Optional[int]]:
    """(start_tick, end_tick, last_tick, run_year) for a parsed run
    log. last_tick is the run_end tick, unwrapped once past the
    year boundary when it lands below start_tick (a run that
    crosses New Year: the log's ticks are year-local, so the end
    tick wraps to a small number while end_tick stays unwrapped).
    A model-failure run_end historically omitted its tick;
    parse_run_log fills it from the last clock_advance observation
    rather than falling back to the planned end_tick. A multi-year
    run cannot be unwrapped from a year-local tick alone — callers
    should use end_tick (unwrapped, from the driver) as the
    ceiling. run_year comes from the log's date, or None when it
    is missing/malformed. Non-int ticks in a malformed log degrade
    to 0, never raise."""
    start_tick = run.get("start_tick")
    if not _is_int(start_tick):
        start_tick = 0
    end_tick = run.get("end_tick")
    if not _is_int(end_tick):
        end_tick = start_tick
    run_end = run.get("run_end") or {}
    last_tick = run_end.get("tick") if isinstance(run_end, dict) \
        else None
    if not _is_int(last_tick):
        last_tick = end_tick
    if last_tick < start_tick:
        last_tick += TICKS_PER_YEAR
    return start_tick, end_tick, last_tick, run_year_from_date(
        run.get("date"))


# Daemon poll lag: an event for the run's final ticks can be
# recorded up to a minute after the driver's last log line (the
# 2026-11-28 noop baseline's last job_completed landed 25 s after
# its run_end). The wall-clock window therefore extends 60 s past
# the last log timestamp. The next run in a suite starts 80+ s
# after the previous one ends (tightest gap in the 2026-11-28
# suites: 83 s), so the grace cannot reach the next run.
WALLCLOCK_GRACE_S = 60.0


def _run_wallclock(run: dict[str, Any]
                   ) -> Optional[tuple[float, float]]:
    """(first_ts, last_ts + grace) in epoch seconds, from the run
    log's record timestamps — the wall-clock span of the run.
    None when the log carries no usable timestamps (then event
    matching falls back to the tick window alone). Untrusted
    input: a malformed ts is skipped, never raises."""
    from datetime import datetime
    stamps: list[float] = []
    for r in run.get("records") or []:
        if not isinstance(r, dict):
            continue
        ts = r.get("ts")
        if not isinstance(ts, str):
            continue
        try:
            stamps.append(datetime.fromisoformat(
                ts.replace("Z", "+00:00")).timestamp())
        except ValueError:
            continue
    if not stamps:
        return None
    return min(stamps), max(stamps) + WALLCLOCK_GRACE_S


# -- dimensions (pure functions; each unit-testable) ---------------------

def survival_score(days_lasted: float, days_planned: float) -> float:
    """Days lasted vs planned. A run that lasts its full planned
    duration scores 100; a fort that dies early scores in proportion
    to how far it got."""
    if days_planned <= 0:
        return 100.0 if days_lasted > 0 else 0.0
    return _clamp(100.0 * days_lasted / days_planned)


def lives_score(deaths: list[dict[str, Any]]) -> float:
    """Start at 100; each citizen death penalised by kind. A death
    the fort could have prevented (thirst/starvation) costs 40 — a
    fort that lets a dwarf die of thirst has failed at the one thing
    M1 exists to prove. Combat costs 20, mood 15, other 10."""
    penalty = {"preventable": 40.0, "combat": 20.0, "mood": 15.0,
               "other": 10.0}
    score = 100.0
    for d in deaths:
        kind = d.get("kind") or classify_death(d.get("cause", ""))
        score -= penalty.get(kind, 10.0)
    return _clamp(score)


def wealth_score(start_value: Optional[float],
                 end_value: Optional[float]) -> float:
    """Fortress-value growth, centred on 50 (no change scores 50, not
    0 — a fort that held its value did not fail). +1 point per
    percentage point of growth, clamped 0-100. Without both readings
    the dimension is neutral 50 and the breakdown says so."""
    if start_value is None or end_value is None:
        return 50.0
    if start_value <= 0:
        return 100.0 if end_value > 0 else 50.0
    growth_pct = (end_value - start_value) / start_value * 100.0
    return _clamp(50.0 + growth_pct)


def needs_score(zero_stock: bool, dangerous_fraction: float) -> float:
    """100 minus 50 if drink or food hit zero at any sampled tick,
    minus up to 50 for the fraction of citizen-time spent dangerously
    hungry/thirsty (counters far above the eat/drink trigger, meaning
    the dwarf could not eat/drink when it needed to)."""
    score = 100.0
    if zero_stock:
        score -= 50.0
    score -= 50.0 * _clamp(dangerous_fraction, 0.0, 1.0)
    return _clamp(score)


def growth_score(pop_start: int, pop_end: int, workshops_built: int,
                 beds_built: int) -> float:
    """50 base + 10 per workshop built (cap +20) + 5 per bed/room
    completed (cap +15) + 5 per net population gained (cap +15).
    Population loss does not penalise here — deaths are already
    counted in lives; growth measures what the fort built."""
    score = 50.0
    score += min(20.0, 10.0 * max(0, workshops_built))
    score += min(15.0, 5.0 * max(0, beds_built))
    score += min(15.0, 5.0 * max(0, pop_end - pop_start))
    return _clamp(score)


def competence_score(idle_ticks: int, failed_actions: int,
                     repeated_failures: int, model_failures: int,
                     suggestions_matched: int,
                     suggestions_total: int) -> float:
    """100 minus 10 per idle tick, 5 per failed action, 10 per
    repeated failure (the same action failing twice or more — the
    failure memory the design demands), 5 per model failure (a Free
    Pi IncompleteRead counts here: model reliability is part of
    competence), and up to 5 for ignoring the snapshot's suggestions
    (proportional to the fraction ignored; no suggestions means no
    penalty). A correct fail-fast that names the fix is still a
    failed action — the model asked for something it could not do —
    but it is only 5 points, and the suggestion penalty is where
    ignoring the named fix shows up."""
    score = 100.0
    score -= 10.0 * max(0, idle_ticks)
    score -= 5.0 * max(0, failed_actions)
    score -= 10.0 * max(0, repeated_failures)
    score -= 5.0 * max(0, model_failures)
    if suggestions_total > 0:
        ignored = 1.0 - suggestions_matched / suggestions_total
        score -= 5.0 * _clamp(ignored, 0.0, 1.0)
    return _clamp(score)


def threats_score(hostile_deaths: int) -> float:
    """100 minus 20 per dwarf lost to hostiles. Facing a threat and
    surviving it with no losses scores 100 — the dimension measures
    what threats cost, not whether any appeared."""
    return _clamp(100.0 - 20.0 * max(0, hostile_deaths))


def milestone_bonus(achieved: set[str]) -> float:
    """+2 per achieved milestone (first brew, first bed, first farm,
    first trade, first mood resolved), capped at +10."""
    return min(MILESTONE_BONUS_CAP, MILESTONE_BONUS_EACH * len(achieved))


def composite(dimensions: dict[str, float],
              milestones: set[str]) -> float:
    """Weighted sum of the seven dimensions plus the milestone bonus,
    capped at 100."""
    total = sum(WEIGHTS[k] * dimensions.get(k, 0.0)
                for k in WEIGHTS) / 100.0
    return _clamp(total + milestone_bonus(milestones))


# -- failure taxonomy -----------------------------------------------------
# Every failed action and model failure is classified, not just
# counted (EVALUATION.md: decision quality is evidence, not a
# dimension). The rules are keyword-based on the harness's own log
# text and are documented here so a classification can be audited.
# evaluation.py imports these (it used to define them; they moved
# here so scoring.run_summary can use them without a circular
# import).

_MODEL_FAILURE_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("transport", ("incompleteread", "remotedisconnected", "urlerror",
                   "network error", "connection", "reset by peer",
                   "broken pipe", "dns")),
    ("provider", ("http 429", "http 401", "http 500", "http 502",
                  "http 503", "concurrent", "rate limit",
                  "provider")),
    ("parse", ("json", "parse", "malformed", "invalid response",
               "no choices")),
    ("timeout", ("timeout", "timed out")),
    # A wrong-model serve (2026-12-06: Free Pi serving
    # deepseek-v4-flash-0731 for deepseek-v4.1-flash-1017).
    # The error string starts with "model_mismatch:", so the
    # keyword is the class name itself.
    ("model_mismatch", ("model_mismatch",)),
]


def classify_model_failure(error: str) -> str:
    """Classify a model_failure error string: transport | provider |
    parse | timeout | model_mismatch | unclassified. Keyword rules
    on the log text; an error matching nothing is 'unclassified',
    never guessed."""
    e = (error or "").lower()
    for kind, keywords in _MODEL_FAILURE_RULES:
        if any(k in e for k in keywords):
            return kind
    return "unclassified"


# An action failure is a harness refusal with a named fix when the
# reason names what to do instead ("cannot queue brew ... — queue
# make_barrel ..."); a model error when the action itself was
# invalid; a game constraint when the game state forbids it.
_ACTION_FAILURE_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("harness_refusal_named_fix", ("cannot queue", "cannot build",
                                    "cannot place", "material shortage",
                                    "need ", "— queue", "— run",
                                    "— build", "try ")),
    ("model_error", ("unknown action", "invalid", "not a valid",
                     "missing param", "bad param")),
    ("game_constraint", ("no path", "occupied", "blocked",
                         "no free", "out of reach", "no dwarf",
                         "already designated")),
]


def classify_action_failure(reason: str) -> str:
    """Classify a failed action's reason string:
    harness_refusal_named_fix | model_error | game_constraint |
    unclassified."""
    r = (reason or "").lower()
    for kind, keywords in _ACTION_FAILURE_RULES:
        if any(k in r for k in keywords):
            return kind
    return "unclassified"


def failure_taxonomy(run: dict[str, Any]) -> dict[str, Any]:
    """Failure taxonomy for one parsed run log: every model failure
    and every failed action classified, with counts per class and
    the unclassified items listed for review."""
    from collections import Counter
    records = run.get("records") or []
    model_failures: Counter[str] = Counter()
    model_unclassified: list[str] = []
    for r in records:
        if r.get("kind") == "model_failure":
            err = str(r.get("error", ""))
            kind = classify_model_failure(err)
            model_failures[kind] += 1
            if kind == "unclassified":
                model_unclassified.append(err)
    action_failures: Counter[str] = Counter()
    action_unclassified: list[str] = []
    for a in run.get("actions") or []:
        if not a.get("ok", True):
            reason = str(a.get("reason", ""))
            kind = classify_action_failure(reason)
            action_failures[kind] += 1
            if kind == "unclassified":
                action_unclassified.append(reason)
    return {
        "model_failures": dict(model_failures),
        "model_failures_unclassified": model_unclassified,
        "action_failures": dict(action_failures),
        "action_failures_unclassified": action_unclassified,
    }


def model_calls_attempted(run: dict[str, Any]) -> int:
    """Model call attempts in one parsed run log.

    Preferred: count the driver's `model_call` records directly —
    one per real invocation, retries included (a parse retry is a
    second call with its own record). Older logs predate the driver
    emission spec and carry no model_call records; for those,
    estimate one per decision tick (one snapshot per tick, except
    the final snapshot the run ends on before calling the model)
    plus in-tick retries. A transport error leaves no model_call
    record, so it is not counted here; the failure taxonomy still
    captures it via the model_failure record.
    """
    records = run.get("records") or []
    calls = [r for r in records if r.get("kind") == "model_call"]
    if calls:
        return len(calls)
    snapshots = run.get("snapshots") or []
    final_tick = run.get("final_snapshot_tick_no")
    attempts = sum(1 for s in snapshots
                   if s.get("tick_no") != final_tick)
    attempts += sum(1 for r in records
                    if r.get("kind") == "model_retry")
    return attempts


# -- run-log parsing ------------------------------------------------------

_STOCKS_RE = re.compile(r"drink\s+(\d+),\s*food\s+(\d+)")
_BED_HAVE_RE = re.compile(r"Bed:.*?have\s+(\d+)", re.IGNORECASE)


def parse_snapshot_stocks(text: str) -> Optional[dict[str, int]]:
    """Parse the `Stocks: drink N, food M, ...` line from a snapshot's
    text (the same line m1_driver.parse_snapshot_stocks_text reads).
    Returns None when the line is absent (a diffed snapshot)."""
    m = _STOCKS_RE.search(text or "")
    if not m:
        return None
    return {"drink": int(m.group(1)), "food": int(m.group(2))}


def parse_bed_have(text: str) -> Optional[int]:
    """Parse the `Bed: need 1 BED item to place — have N` line from a
    snapshot's text (the material-awareness line). None when absent."""
    m = _BED_HAVE_RE.search(text or "")
    if not m:
        return None
    return int(m.group(1))


# Suggestion -> job matching. The snapshot's suggestion is free-form
# prose ("Suggested action: ... build_workshop kind=still ...", "run
# the brew task (POST /v1/tasks/brew)", "queue make_barrel at the
# carpenter #7"). Both sides are normalised to a job string; a tick
# matches when any action that tick has the same job. Matching on the
# job (not the verb) is deliberate: the tick-2 suggestion says "run
# the brew task" and the model queued brew via queue_job — same intent,
# different verb — and that counts as followed. A tick whose
# suggestion has no extractable job is skipped, not penalised.
_SUGGESTION_PATTERNS: list[tuple[str, str]] = [
    (r"build[ _]workshop[^a-z]*kind\s*=\s*still|build a still",
     "build_still"),
    (r"make_barrel", "make_barrel"),
    (r"make_bed", "make_bed"),
    (r"brew", "brew"),
    (r"gather", "gather"),
    (r"cook|prepare\s+meal|preparemeal", "cook"),
    (r"chop", "chop"),
    (r"\bdig\b", "dig"),
]


def suggestion_job(text: str) -> Optional[str]:
    """Normalise a suggestion's prose to a job string, or None when
    no known job is named."""
    low = (text or "").lower()
    for pattern, job in _SUGGESTION_PATTERNS:
        if re.search(pattern, low):
            return job
    return None


def action_job(action: dict[str, Any]) -> Optional[str]:
    """Normalise a logged action to a job string, or None when the
    action has no job (e.g. a query)."""
    name = (action.get("name") or "").lower()
    params = action.get("params") or {}
    if name == "build_workshop":
        kind = str(params.get("kind", "")).lower()
        return f"build_{kind}" if kind else None
    if name == "queue_job":
        job = str(params.get("job", "")).lower()
        return job or None
    if name == "run_task":
        task = str(params.get("name", "") or params.get("task", "")
                   ).lower()
        return task or None
    if name in ("gather", "chop", "dig"):
        return name
    return None


def suggestion_matches(snapshots: list[dict[str, Any]],
                       actions: list[dict[str, Any]],
                       exclude_tick_no: Optional[int] = None
                       ) -> tuple[int, int]:
    """Count (matched, total) suggestion ticks. Each snapshot carrying
    a suggestion with an extractable job is one tick; it matches when
    any action logged in the same tick_no has the same job.
    ``exclude_tick_no`` skips one tick — the run's final snapshot:
    the driver ends the run on that snapshot (day complete / fort
    dead / hard error) BEFORE calling the model, so the model never
    acts on its suggestion, and counting it as ignored would be a
    systematic one-tick penalty on every run."""
    by_tick: dict[int, list[dict[str, Any]]] = {}
    for a in actions:
        by_tick.setdefault(a.get("tick_no", -1), []).append(a)
    matched = total = 0
    for snap in snapshots:
        if (exclude_tick_no is not None
                and snap.get("tick_no") == exclude_tick_no):
            continue
        job = suggestion_job(snap.get("suggestion") or "")
        if job is None:
            continue
        total += 1
        tick_actions = by_tick.get(snap.get("tick_no", -1), [])
        if any(action_job(a) == job for a in tick_actions):
            matched += 1
    return matched, total


def _log_tick_no(record: dict[str, Any]) -> Optional[int]:
    """A run-log record's tick_no as an int, or None when it is
    missing or not an int. The driver stamps every record with the
    1-based model-turn counter; a hand-written or corrupt log may
    carry a string, a float, or a JSON boolean instead (bool is an
    int subclass, so it is excluded explicitly). Unjoined records
    stay in the flat lists — they are "not recorded", never
    coerced into a tick."""
    tick_no = record.get("tick_no")
    if isinstance(tick_no, bool) or not isinstance(tick_no, int):
        return None
    return tick_no


def _turn_reasoning(record: dict[str, Any]) -> str:
    """A model_turn record's reasoning as a string. Missing or
    null reads as "" — the explicit empty string the driver logs
    when the model gave no reasoning (design §4.4: never invent
    one). A non-string value from a corrupt log is stringified,
    never dropped."""
    reasoning = record.get("reasoning", "")
    if reasoning is None:
        return ""
    return reasoning if isinstance(reasoning, str) else str(reasoning)


def _turn_actions(record: dict[str, Any]) -> list[str]:
    """A model_turn record's action names as a list of strings.
    A non-list value, or non-string entries from a corrupt log,
    read as absent."""
    actions = record.get("actions", [])
    if not isinstance(actions, list):
        return []
    return [a for a in actions if isinstance(a, str)]


def parse_run_log(path: str | Path) -> dict[str, Any]:
    """Parse an m1 run log (JSONL) into the structured inputs the
    score needs. Unknown record kinds are ignored."""
    records: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            # A JSON line that is not an object (a list, a number)
            # is not a record: skip it instead of crashing on
            # .get() below.
            if isinstance(obj, dict):
                records.append(obj)
    run: dict[str, Any] = {
        "model": None, "days_planned": None, "window": None,
        "start_tick": None, "end_tick": None, "date": None,
        "actions": [], "snapshots": [], "model_failures": 0,
        "idle_ticks": 0, "run_end": None, "citizens_start": None,
        "citizens_end": None, "wealth_start": None,
        "wealth_end": None, "final_snapshot_tick_no": None,
        "records": records,
        # Decision-log window, step 4 (design §4.2): the model's
        # overall reasoning per turn, and the token/latency cost
        # of each model call, joined to the turn that made them.
        # model_calls / model_turns are the raw records in log
        # order; model_calls_by_tick maps a turn's tick_no to its
        # call records (a parse retry is a second call on the same
        # tick); model_turn_by_tick maps a turn's tick_no to its
        # normalised {tick_no, reasoning, actions} — the window
        # reads the overall reasoning beside the actions through
        # this join, never by guessing. Records whose tick_no is
        # missing or not an int (old or corrupt logs) stay in the
        # flat lists and out of the joins.
        "model_calls": [], "model_turns": [],
        "model_calls_by_tick": {}, "model_turn_by_tick": {},
    }
    last_snapshot_tick_no: Optional[int] = None
    last_observed_tick: Optional[int] = None
    observed_after_end = False
    resumed_since_end = False
    post_run_end = False
    segment_model: Optional[str] = None
    run_ends: list[dict[str, Any]] = []
    # Observations local to the current segment. A run_end closes a
    # segment; a resume (or a later clock observation) opens the next
    # one. The final segment's values are saved on run_end so a
    # finished run keeps its current verdict, while an active run
    # never borrows an ended segment's values.
    idle_ticks_total = 0
    segment_idle_ticks = 0
    segment_citizens_end: Optional[int] = None
    segment_wealth_end: Optional[float] = None
    segment_snapshot_pop: Optional[int] = None
    ended_citizens_end: Optional[int] = None
    ended_wealth_end: Optional[float] = None
    for r in records:
        kind = r.get("kind")
        if kind == "run_start":
            run["model"] = r.get("model")
            run["days_planned"] = r.get("days")
            run["window"] = r.get("window")
        elif kind == "start_tick":
            run["start_tick"] = r.get("start_tick")
            run["end_tick"] = r.get("end_tick")
            run["date"] = r.get("date")
        elif kind == "snapshot":
            run["snapshots"].append(r)
            last_snapshot_tick_no = r.get("tick_no")
            pop = parse_population(r.get("text", ""))
            if pop is not None:
                segment_snapshot_pop = pop
        elif kind == "clock_advance":
            # The structured observation of play. A model-failure
            # run_end has no tick of its own; this is the last
            # game tick the run actually reached.
            tick_after = r.get("tick_after")
            if _is_int(tick_after):
                last_observed_tick = tick_after
                observed_after_end = True
                if post_run_end:
                    # An observation after a run_end opens the next
                    # segment; end records already seen belong to
                    # the segment that just ended.
                    post_run_end = False
                    segment_idle_ticks = 0
                    segment_citizens_end = None
                    segment_wealth_end = None
                    segment_snapshot_pop = None
        elif kind == "action":
            run["actions"].append(r)
        elif kind == "model_call":
            run["model_calls"].append(r)
            tick_no = _log_tick_no(r)
            if tick_no is not None:
                run["model_calls_by_tick"].setdefault(
                    tick_no, []).append(r)
            if resumed_since_end:
                call_model = r.get("model")
                if not (isinstance(call_model, str) and call_model):
                    call_model = r.get("requested_model")
                if isinstance(call_model, str) and call_model:
                    segment_model = call_model
        elif kind == "model_turn":
            run["model_turns"].append(r)
            tick_no = _log_tick_no(r)
            if tick_no is not None:
                # One turn per tick in a well-formed log; a
                # duplicate (corrupt log) keeps the last — the
                # window shows one reasoning per turn, never two.
                run["model_turn_by_tick"][tick_no] = {
                    "tick_no": tick_no,
                    "reasoning": _turn_reasoning(r),
                    "actions": _turn_actions(r),
                }
        elif kind == "model_failure":
            run["model_failures"] += 1
        elif kind in ("idle_tick", "noop_tick"):
            # The driver's run_end idle_ticks is cumulative. For an
            # active segment, count the current segment's records
            # rather than reading the previous run_end's field.
            idle_ticks_total += 1
            segment_idle_ticks += 1
        elif kind == "run_end":
            run["run_end"] = r
            ended_citizens_end = segment_citizens_end
            ended_wealth_end = segment_wealth_end
            post_run_end = True
            # History keeps the row as written. The current run_end
            # below may have its tick filled from the active segment's
            # clock observation; that must not rewrite the old
            # segment's outcome.
            run_ends.append(dict(r))
            run["idle_ticks"] = r.get("idle_ticks", 0) or 0
            # A later clock_advance means the next segment is active;
            # this run_end is not the current segment's end.
            observed_after_end = False
            resumed_since_end = False
            # A later observation/resume starts the next segment.
            segment_idle_ticks = 0
            segment_citizens_end = None
            segment_wealth_end = None
            segment_snapshot_pop = None
        elif kind == "run_resume":
            # A resume after the last run_end starts a new segment.
            # Its calls — not run_start's model — identify the run
            # while that segment is current.
            resumed_since_end = True
            post_run_end = False
            segment_model = None
            segment_idle_ticks = 0
            segment_citizens_end = None
            segment_wealth_end = None
            segment_snapshot_pop = None
        elif kind == "diary_citizens":
            if r.get("when") == "start":
                run["citizens_start"] = r.get("count")
            elif r.get("when") == "end":
                run["citizens_end"] = r.get("count")
                segment_citizens_end = r.get("count")
                if post_run_end:
                    ended_citizens_end = r.get("count")
        elif kind == "wealth":
            val = r.get("fortress_value")
            if r.get("when") == "start":
                run["wealth_start"] = val
            elif r.get("when") == "end":
                run["wealth_end"] = val
                segment_wealth_end = val
                if post_run_end:
                    ended_wealth_end = val
    # The final snapshot is the last snapshot in the log, not the
    # snapshot that happened to precede the last run_end: a log cut
    # while a segment is active still has a current snapshot.
    run["final_snapshot_tick_no"] = last_snapshot_tick_no
    run["last_observed_tick"] = last_observed_tick
    run["observed_after_end"] = observed_after_end
    run["in_progress"] = resumed_since_end or observed_after_end
    run["segment_model"] = segment_model
    run["idle_ticks_observed"] = idle_ticks_total
    run["segment_idle_ticks"] = segment_idle_ticks
    if run["in_progress"]:
        run["idle_ticks"] = segment_idle_ticks
        run["idle_ticks_basis"] = (
            "current segment idle_tick/noop_tick records")
        if segment_citizens_end is not None:
            run["citizens_end"] = segment_citizens_end
            run["citizens_end_source"] = (
                "current segment diary_citizens end")
        elif segment_snapshot_pop is not None:
            run["citizens_end"] = segment_snapshot_pop
            run["citizens_end_source"] = (
                "latest snapshot population in current segment")
        else:
            run["citizens_end"] = None
            run["citizens_end_source"] = (
                "no citizen observation in current segment")
        if segment_wealth_end is not None:
            run["wealth_end"] = segment_wealth_end
            run["wealth_end_source"] = "current segment wealth end"
        else:
            run["wealth_end"] = None
            run["wealth_end_source"] = (
                "no end-of-segment wealth observation in current segment")
    elif run_ends:
        # A finished run takes the final segment's values, not the
        # last end-looking record anywhere in the log.
        run["citizens_end"] = ended_citizens_end
        run["wealth_end"] = ended_wealth_end
    # The last run_end is the current verdict only when no resume or
    # later observation follows it; every earlier one is history.
    run["run_end_history"] = (
        list(run_ends) if run["in_progress"] else run_ends[:-1])
    # A five-failure run_end has no tick. Never let the score read
    # that as the planned horizon (end_tick): use the last observed
    # clock tick instead. A run_end that is earlier than a later
    # observation belongs to a completed earlier segment; the later
    # observation is the active segment's true progress.
    if (isinstance(run.get("run_end"), dict)
            and last_observed_tick is not None):
        seen_tick = run["run_end"].get("tick")
        planned_tick = run.get("end_tick")
        if (observed_after_end or not _is_int(seen_tick)
                or (_is_int(planned_tick)
                    and seen_tick == planned_tick
                    and seen_tick > last_observed_tick)):
            run["run_end"]["tick"] = last_observed_tick
    return run


def repeated_failures(actions: list[dict[str, Any]]) -> int:
    """Number of repeat failures: for each (action, job) group that
    failed twice or more, count the failures beyond the first. A
    single failure is a mistake; repeating it is the loop the design
    demands the agent break out of."""
    from collections import Counter
    counts: Counter[tuple[str, Optional[str]]] = Counter()
    for a in actions:
        if not a.get("ok", True):
            counts[(a.get("name"), action_job(a))] += 1
    return sum(c - 1 for c in counts.values() if c >= 2)


def milestones_from_log(run: dict[str, Any],
                         events_path: str | Path | None = None
                         ) -> set[str]:
    """Milestones achievable from the run log alone. Conservative:
    a milestone counts only on positive evidence, never on a queue.
    - first brew: a brew was queued AND drink rose across the run's
      snapshots (brewing adds 5 drink per brew; dwarves drinking
      pulls it down, so a net rise means brewing outpaced drinking).
    - first bed: a make_bed was queued AND a later snapshot shows a
      BED item available to place (have >= 1).
    - first migrant wave / first siege/ambush / first winter
      survived / first mood resolved: the year-tier milestones
      (year_tier.year_milestones_from_log), folded in 2026-11-29
      per the R2-6 wiring decision (+2 each, total milestone bonus
      capped at +10 by milestone_bonus). Migrant wave and winter
      are detectable from the log alone (citizen counts, dates);
      siege needs the daemon events journal (no journal, no siege
      — the log never lists hostiles); mood reads the snapshot
      mood lines (a dwarf seen in a mood, later seen with it
      cleared while still listed).
    - first farm / first trade: not yet detectable from the log
      (no plant action, no trade event in the harness) — always
      False, documented in docs/SCORING.md. They become detectable
      when those systems land; the code must not claim them
      before then."""
    achieved: set[str] = set()
    actions = run.get("actions") or []
    snapshots = run.get("snapshots") or []
    stocks = [parse_snapshot_stocks(s.get("text", ""))
              for s in snapshots]
    stocks = [s for s in stocks if s is not None]
    if any(action_job(a) == "brew" and a.get("ok")
           for a in actions) and len(stocks) >= 2:
        if stocks[-1]["drink"] > stocks[0]["drink"]:
            achieved.add("first brew")
    bed_queued_tick = None
    for a in actions:
        if action_job(a) == "make_bed" and a.get("ok"):
            bed_queued_tick = a.get("tick_no", -1)
            break
    if bed_queued_tick is not None:
        for s in snapshots:
            if s.get("tick_no", -1) < bed_queued_tick:
                continue
            have = parse_bed_have(s.get("text", ""))
            if have is not None and have >= 1:
                achieved.add("first bed")
                break
    # Year-tier milestones (R2-6 fold). The import is deferred:
    # year_tier imports scoring at module level, so a top-level
    # import here would cycle; at call time both modules are
    # loaded. The detectors are the year module's own — no
    # duplication, and a 1-day run detects none of them (no
    # migrant wave, no siege, no winter, no mood in the verified
    # 1-day runs; re-scored 2026-11-29, composites unchanged).
    from .year_tier import year_milestones_from_log
    year_achieved, _reasons = year_milestones_from_log(
        run, events_path=events_path)
    achieved |= year_achieved
    return achieved


# -- score computation ----------------------------------------------------

@dataclass
class Score:
    """A computed score: the composite, the per-dimension breakdown,
    the milestones, and the evidence each dimension was computed
    from (so a score can be audited, never just asserted)."""
    model: str
    run_log: str
    start_save: str
    tick_budget: int
    days_planned: float
    date: str
    composite: float
    dimensions: dict[str, float]
    milestones: set[str] = field(default_factory=set)
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "run_log": self.run_log,
            "start_save": self.start_save,
            "tick_budget": self.tick_budget,
            "days_planned": self.days_planned,
            "date": self.date,
            "composite": round(self.composite, 1),
            "dimensions": {k: round(v, 1)
                           for k, v in self.dimensions.items()},
            "milestones": sorted(self.milestones),
            "milestone_bonus": round(
                milestone_bonus(self.milestones), 1),
            "evidence": self.evidence,
        }


def compute_score(run_log: str | Path,
                  store: Any = None,
                  events_path: str | Path | None = None,
                  wealth_start: Optional[float] = None,
                  wealth_end: Optional[float] = None,
                  model: Optional[str] = None,
                  start_save: str = "region2-00125-04-01-clean",
                  ) -> Score:
    """Compute a score for one run.

    ``run_log`` is the m1-*.jsonl log. ``store`` is a Store (world.db)
    or None. When the store observed the run (unit_history samples
    or deaths in the run's tick window) its deaths table is the
    authority and its unit_history measures the dangerous-counters
    half of needs. Otherwise deaths come from the log's population
    trace (deaths_from_log) — or are unknown, and lives is neutral
    50, when the log has no trace either — and the dangerous half
    of needs is unmeasured (neutral 0.5 assumed); the evidence
    says which source won, so a score never again reports 100 for
    a dimension it did not measure (GLM P4, 2026-11-29). Store
    ticks are absolute and the log window year-local: the seam
    (store_tick_in_window) converts before comparing, so a death
    recorded at an absolute tick lands in the window. ``events_path``
    is the daemon's events.jsonl or None (threats then come from
    the log's snapshots only). ``wealth_start`` / ``wealth_end``
    override the log's wealth records (the log's `wealth` records
    win when the arguments are None). Everything is computed from
    the harness's own records — never from what the model claimed.
    """
    run = parse_run_log(run_log)
    start_tick, end_tick, last_tick, run_year = _run_window(run)
    # The event window ends where the run actually reached, not at
    # the planned horizon. end_tick remains the tick budget ceiling.
    window_end = last_tick
    wallclock = _run_wallclock(run)
    run_end = run.get("run_end") or {}
    in_progress = bool(run.get("in_progress"))
    end_reason = ("in progress" if in_progress
                  else run_end.get("reason", "unknown"))
    run_end_history = run.get("run_end_history") or []
    days_planned = float(run.get("days_planned") or 1.0)
    days_lasted = max(0.0, (last_tick - start_tick) / TICKS_PER_DAY)
    model_name = effective_model(run, model)
    tick_budget = int(days_planned * TICKS_PER_DAY)

    actions = run.get("actions") or []
    failed = [a for a in actions if not a.get("ok", True)]
    matched, total_sugg = suggestion_matches(
        run.get("snapshots") or [], actions,
        exclude_tick_no=run.get("final_snapshot_tick_no"))

    # -- store coverage + dangerous counters: unit_history samples
    # in the run window. The store observed this run iff it holds
    # history samples or deaths in the window (the daemon samples
    # daily while a run plays); a store with no in-window rows did
    # not observe the run, and its empty deaths list is absence
    # of evidence, not evidence of absence.
    dangerous_samples = total_samples = 0
    history_covered = False
    store_supplied = store is not None
    if store_supplied:
        for uid in store.unit_ids():
            for h in store.unit_history(uid):
                if not isinstance(h, dict):
                    continue
                if store_tick_in_window(h.get("tick"), start_tick,
                                        window_end, run_year):
                    total_samples += 1
                    if (h.get("hunger", 0) >= HUNGER_DANGEROUS
                            or h.get("thirst", 0) >= THIRST_DANGEROUS):
                        dangerous_samples += 1
        history_covered = total_samples > 0

    # -- deaths: the store's deaths table is the authority when it
    # observed the run (citizen deaths with a diagnosed cause).
    # Otherwise the log's population trace (deaths_from_log), or
    # unknown when the log has no trace either. Events are a
    # cross-check only when the store has no death for a citizen
    # that died.
    store_deaths: list[dict[str, Any]] = []
    if store_supplied:
        for d in store.deaths():
            if not isinstance(d, dict):
                continue
            if store_tick_in_window(d.get("tick"), start_tick,
                                    window_end, run_year):
                kind = classify_death(d.get("cause", ""))
                store_deaths.append({"unit_id": d.get("unit_id"),
                                     "tick": d.get("tick"),
                                     "cause": d.get("cause", ""),
                                     "kind": kind})
    store_covered = history_covered or bool(store_deaths)
    if store_supplied and store_covered:
        deaths = store_deaths
        deaths_source = "store"
        deaths_basis = ("store deaths table (diagnosed causes)")
    else:
        deaths, deaths_basis, has_trace = deaths_from_log(run)
        deaths_source = "log" if has_trace else "unknown"
        if store_supplied:
            deaths_basis += ("; store supplied but no in-window "
                             "rows (timeline wiped or wrong run)")
    if deaths_source == "unknown":
        lives_value = LIVES_UNKNOWN
    else:
        lives_value = lives_score(deaths)
    hostile_deaths = sum(1 for d in deaths if d["kind"] == "combat")

    # -- needs: zero-stock ticks from the log's snapshot stocks lines;
    # dangerous counters from unit_history in the run's tick range.
    # The dangerous half is measured ONLY when the store covered
    # the run; otherwise it is unmeasured (neutral 0.5 assumed,
    # evidence says so) — the old code silently scored it 0.
    stocks = [parse_snapshot_stocks(s.get("text", ""))
              for s in (run.get("snapshots") or [])]
    stocks = [s for s in stocks if s is not None]
    zero_stock = any(s["drink"] <= 0 or s["food"] <= 0 for s in stocks)
    if history_covered and total_samples:
        dangerous_fraction: Optional[float] = (
            dangerous_samples / total_samples)
        dangerous_assumed: Optional[float] = None
        needs_basis = "store unit_history in window"
    else:
        dangerous_fraction = None
        dangerous_assumed = NEEDS_DANGEROUS_UNKNOWN_FRACTION
        needs_basis = ("dangerous counters unmeasured: no store "
                       "coverage in window; neutral 0.5 assumed")
    needs_value = needs_score(
        zero_stock,
        dangerous_fraction if dangerous_fraction is not None
        else NEEDS_DANGEROUS_UNKNOWN_FRACTION)

    # -- growth: population from the diary citizen counts. When a
    # count is absent the change is 0 (unknown, not growth) — a
    # missing count must never read as a population gain.
    pop_start = run.get("citizens_start")
    pop_end = run.get("citizens_end")
    if pop_start is None and pop_end is None:
        pop_start = pop_end = 0
    elif pop_start is None:
        pop_start = pop_end
    elif pop_end is None:
        pop_end = pop_start
    workshops_built = sum(
        1 for a in actions
        if a.get("name") == "build_workshop" and a.get("ok"))
    beds_built = 0
    bed_have = [parse_bed_have(s.get("text", ""))
                for s in (run.get("snapshots") or [])]
    bed_have = [b for b in bed_have if b is not None]
    if bed_have and max(bed_have) >= 1:
        beds_built = 1

    # -- threats: 'threat' / 'hostile_spawn' events in the run window.
    # Counted per distinct creature (unit_id), not per event: the
    # same hostile used to emit both a 'threat' (poll diff) and a
    # 'hostile_spawn' (eventful) event, double-counting one creature
    # (2026-11-27, external review Table 6 row 1). Events without a
    # unit_id cannot be deduped and count individually.
    threats_faced = 0
    if events_path is not None:
        try:
            seen_units: set[Any] = set()
            with open(events_path, encoding="utf-8") as f:
                for line in f:
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    # A line that parses as valid JSON but is not an
                    # object (e.g. [1, 2]) has no .get — guard it
                    # (2026-11-27, self-review finding): the journal
                    # is harness-written so this is latent, but an
                    # AttributeError here used to kill the whole
                    # scoring run. event_in_window also guards the
                    # tick/year types and the journal's mixed years
                    # (a year-126 event at the run's year_ticks is
                    # not the run's event).
                    if not isinstance(ev, dict):
                        continue
                    if (event_in_window(ev, start_tick, last_tick,
                                        run_year, wallclock)
                            and ev.get("type") in ("threat",
                                                   "hostile_spawn")):
                        data = ev.get("data")
                        uid = (data.get("unit_id")
                               if isinstance(data, dict) else None)
                        if uid is not None:
                            seen_units.add(uid)
                        else:
                            threats_faced += 1
            threats_faced += len(seen_units)
        except OSError:
            threats_faced = 0

    # -- wealth: the log's wealth records win; the arguments override.
    w_start = wealth_start if wealth_start is not None \
        else run.get("wealth_start")
    w_end = wealth_end if wealth_end is not None else run.get("wealth_end")
    wealth_known = w_start is not None and w_end is not None

    milestones = milestones_from_log(run, events_path=events_path)
    dimensions = {
        "survival": survival_score(days_lasted, days_planned),
        "lives": lives_value,
        "wealth": wealth_score(w_start, w_end),
        "needs": needs_value,
        "growth": growth_score(pop_start or 0, pop_end or 0,
                               workshops_built, beds_built),
        "competence": competence_score(
            run.get("idle_ticks", 0) or 0, len(failed),
            repeated_failures(actions),
            run.get("model_failures", 0) or 0, matched, total_sugg),
        "threats": threats_score(hostile_deaths),
    }
    evidence = {
        "days_lasted": round(days_lasted, 2),
        "end_reason": end_reason,
        "run_year": run_year,
        "store_supplied": store_supplied,
        "store_covered": store_covered,
        "deaths": deaths,
        "deaths_source": deaths_source,
        "deaths_basis": deaths_basis,
        "hostile_deaths": hostile_deaths,
        "threats_faced": threats_faced,
        "wealth_start": w_start,
        "wealth_end": w_end,
        "wealth_known": wealth_known,
        "wealth_growth_pct": (
            round((w_end - w_start) / w_start * 100, 2)
            if wealth_known and w_start else None),
        "zero_stock": zero_stock,
        "dangerous_samples": dangerous_samples,
        "total_samples": total_samples,
        "dangerous_fraction": (
            round(dangerous_fraction, 3)
            if dangerous_fraction is not None else None),
        "dangerous_fraction_assumed": dangerous_assumed,
        "needs_basis": needs_basis,
        "pop_start": pop_start, "pop_end": pop_end,
        "workshops_built": workshops_built,
        "beds_built": beds_built,
        "actions_taken": len(actions),
        "failed_actions": len(failed),
        "repeated_failures": repeated_failures(actions),
        "model_failures": run.get("model_failures", 0) or 0,
        "idle_ticks": run.get("idle_ticks", 0) or 0,
        "suggestions_matched": matched,
        "suggestions_total": total_sugg,
        "drink_start": stocks[0]["drink"] if stocks else None,
        "drink_end": stocks[-1]["drink"] if stocks else None,
        "food_start": stocks[0]["food"] if stocks else None,
        "food_end": stocks[-1]["food"] if stocks else None,
    }
    if in_progress:
        evidence["in_progress"] = True
        evidence["idle_ticks_basis"] = run.get("idle_ticks_basis")
        evidence["citizens_end_source"] = run.get("citizens_end_source")
        evidence["wealth_end_source"] = (
            "caller override" if wealth_end is not None
            else run.get("wealth_end_source"))
    if run_end_history:
        evidence["previous_run_ends"] = run_end_history
    return Score(
        model=model_name,
        run_log=str(run_log),
        start_save=start_save,
        tick_budget=tick_budget,
        days_planned=days_planned,
        date=run.get("date") or "",
        composite=composite(dimensions, milestones),
        dimensions=dimensions,
        milestones=milestones,
        evidence=evidence,
    )


# -- run-end summary --------------------------------------------------------
# The metrics summary at the end of an AI run (Mikey, 2026-11-27
# ~21:29 PT): not just the score — how many units were killed, how
# many buildings were created, jobs completed/failed, items
# produced, dwarves arrived/died, wealth change, and whatever else
# the harness already records. Every count comes from the harness's
# own records (run log, store, daemon events journal); a count with
# no evidence reports None and is listed in ``not_recorded`` —
# never 0, never guessed.

def _read_events_in_window(events_path: str | Path | None,
                           start_tick: int, last_tick: int,
                           run_year: Optional[int] = None,
                           wallclock: Optional[tuple[float, float]]
                           = None
                           ) -> list[dict[str, Any]]:
    """Daemon events journal rows in [start_tick, last_tick].
    Empty list when no journal is supplied or it cannot be read.
    The year-aware window check (event_in_window) keeps other
    years' events at the same year_ticks out of the run, and the
    wall-clock window keeps other repeats' events at the same
    ticks out."""
    if events_path is None:
        return []
    out = []
    try:
        with open(events_path, encoding="utf-8") as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(ev, dict):
                    continue
                if event_in_window(ev, start_tick, last_tick,
                                   run_year, wallclock):
                    out.append(ev)
    except OSError:
        return []
    return out


def _counts(items: list[Any]) -> dict[str, int]:
    from collections import Counter
    return dict(sorted(Counter(str(i) for i in items).items()))


def run_summary(run_log: str | Path,
                store: Any = None,
                events_path: str | Path | None = None,
                wealth_start: Optional[float] = None,
                wealth_end: Optional[float] = None,
                model: Optional[str] = None,
                start_save: str = "region2-00125-04-01-clean",
                ) -> dict[str, Any]:
    """Run-end summary for one run log: the score plus a broad set
    of counts. JSON-ready (the ``score`` entry is Score.to_dict()).
    Counts with no evidence are None with a reason in
    ``not_recorded``."""
    score = compute_score(run_log, store=store,
                          events_path=events_path,
                          wealth_start=wealth_start,
                          wealth_end=wealth_end, model=model,
                          start_save=start_save)
    run = parse_run_log(run_log)
    ev = score.evidence
    start_tick, end_tick, last_tick, run_year = _run_window(run)
    wallclock = _run_wallclock(run)
    days_planned = float(run.get("days_planned") or 1.0)
    days_lasted = max(0.0, (last_tick - start_tick) / TICKS_PER_DAY)
    actions = run.get("actions") or []
    not_recorded: dict[str, str] = {}

    # -- dwarves: arrivals, deaths, departures. The store's deaths
    # table is the authority for citizen deaths; arrivals come from
    # citizen_new events, departures from citizen_gone events.
    deaths = [{"unit_id": d["unit_id"], "tick": d["tick"],
               "cause": d["cause"], "kind": d["kind"]}
              for d in ev["deaths"]]
    if ev.get("deaths_source") == "unknown":
        not_recorded["deaths"] = (
            "no store coverage and no population trace in the log: "
            "citizen deaths are unmeasured for this run, not zero")
    events = _read_events_in_window(events_path, start_tick,
                                    last_tick, run_year, wallclock)
    by_type: dict[str, list[dict[str, Any]]] = {}
    for e in events:
        by_type.setdefault(str(e.get("type")), []).append(e)
    arrivals = len(by_type.get("citizen_new", []))
    departed = len(by_type.get("citizen_gone", []))
    if events_path is None:
        not_recorded["arrivals_departures"] = (
            "no events journal supplied: arrivals/departures need "
            "citizen_new / citizen_gone events")
        arrivals = departed = None

    # -- units killed: every unit_death event in the window, split
    # into citizen deaths the store diagnosed vs other units (the
    # event carries only a unit_id; wildlife and visitors have no
    # store diagnosis). Hostile kills by the fort's dwarves are NOT
    # recorded anywhere: no kill event exists in the harness yet.
    unit_deaths = by_type.get("unit_death", [])
    diagnosed_ids = {(d["unit_id"], d["tick"]) for d in deaths}
    citizen_unit_deaths = sum(
        1 for e in unit_deaths
        if (isinstance(e.get("data"), dict)
            and (e["data"].get("unit_id"),
                 e.get("tick")) in diagnosed_ids))
    other_unit_deaths = len(unit_deaths) - citizen_unit_deaths
    not_recorded["hostile_kills"] = (
        "no kill event exists in the harness yet: deaths of "
        "hostiles at the fort's hands are not recorded")

    # -- buildings created, by kind: workshops from ok
    # build_workshop actions, farm plots, furniture placed.
    workshops = _counts(
        str((a.get("params") or {}).get("kind", "unknown"))
        for a in actions
        if a.get("name") == "build_workshop" and a.get("ok"))
    farm_plots = sum(1 for a in actions
                     if a.get("name") == "build_farm_plot"
                     and a.get("ok"))
    furniture = _counts(
        str((a.get("params") or {}).get("kind", "unknown"))
        for a in actions
        if a.get("name") == "build_furniture" and a.get("ok"))

    # -- jobs: queued (units, from queue_job count params),
    # completed (job_completed events, by DF job type), cancelled,
    # failed (from the log, with taxonomy).
    queued: dict[str, int] = {}
    for a in actions:
        if a.get("name") == "queue_job" and a.get("ok"):
            job = action_job(a) or "unknown"
            queued[job] = (queued.get(job, 0)
                           + int((a.get("params") or {}).get("count",
                                                            1) or 1))
    queued = dict(sorted(queued.items()))
    completed = _counts(
        str((e.get("data") or {}).get("job_type", "unknown"))
        for e in by_type.get("job_completed", []))
    cancelled = _counts(
        str((e.get("data") or {}).get("job_type", "unknown"))
        for e in by_type.get("job_cancelled", []))
    failed = [a for a in actions if not a.get("ok", True)]
    failed_by_job = _counts(action_job(a) or "unknown"
                            for a in failed)

    # -- moods, trades, sieges: moods and trades have no event yet.
    # Sieges/threats come from hostile_spawn / threat events.
    mood_count = (len(by_type.get("mood", []))
                  + len(by_type.get("strange_mood", [])))
    if mood_count == 0 and "mood" not in by_type \
            and "strange_mood" not in by_type:
        not_recorded["moods"] = (
            "no mood event exists in the harness yet")
        mood_count = None
    trade_count = (len(by_type.get("trade", []))
                   + len(by_type.get("caravan", [])))
    if trade_count == 0 and "trade" not in by_type \
            and "caravan" not in by_type:
        not_recorded["trades"] = (
            "no trade event exists in the harness yet")
        trade_count = None
    threats_faced = ev["threats_faced"]
    distress = _counts(
        str((e.get("data") or {}).get("kind", "unknown"))
        for e in by_type.get("dwarf_distress", []))
    stock_lows = len(by_type.get("stock_low", []))

    taxonomy = failure_taxonomy(run)
    return {
        "model": score.model,
        "run_log": str(run_log),
        "date": score.date,
        "days_planned": days_planned,
        "days_lasted": round(days_lasted, 2),
        "end_reason": ev["end_reason"],
        "score": score.to_dict(),
        "dwarves": {
            "start": ev["pop_start"],
            "end": ev["pop_end"],
            "arrived": arrivals,
            "died": len(deaths),
            "departed": departed,
        },
        "deaths": deaths,
        "deaths_by_kind": _counts(d["kind"] for d in deaths),
        "units_killed": {
            "total_unit_deaths": (len(unit_deaths)
                                  if events_path is not None else None),
            "citizen_deaths": (citizen_unit_deaths
                               if events_path is not None else None),
            "other_unit_deaths": (other_unit_deaths
                                  if events_path is not None else None),
        },
        "buildings": {
            "workshops_by_kind": workshops,
            "workshops_total": sum(workshops.values()),
            "farm_plots": farm_plots,
            "furniture_by_kind": furniture,
        },
        "jobs": {
            "queued_by_job": queued,
            "queued_units_total": sum(queued.values()),
            "completed_by_type": completed,
            "completed_total": sum(completed.values()),
            "cancelled_by_type": cancelled,
            "cancelled_total": sum(cancelled.values()),
            "failed_total": len(failed),
            "failed_by_job": failed_by_job,
            "repeated_failures": ev["repeated_failures"],
        },
        "wealth": {
            "start": ev["wealth_start"],
            "end": ev["wealth_end"],
            "change": (ev["wealth_end"] - ev["wealth_start"]
                       if ev["wealth_known"] else None),
            "change_pct": ev["wealth_growth_pct"],
            "known": ev["wealth_known"],
        },
        "stocks": {
            "drink_start": ev["drink_start"],
            "drink_end": ev["drink_end"],
            "food_start": ev["food_start"],
            "food_end": ev["food_end"],
            "zero_stock": ev["zero_stock"],
            "stock_low_alerts": stock_lows,
        },
        "decisions": {
            "decision_ticks": model_calls_attempted(run),
            "actions_taken": ev["actions_taken"],
            "failed_actions": ev["failed_actions"],
            "idle_ticks": ev["idle_ticks"],
            "model_failures": ev["model_failures"],
            "failure_taxonomy": taxonomy,
            "suggestions_matched": ev["suggestions_matched"],
            "suggestions_total": ev["suggestions_total"],
        },
        "threats": {
            "faced": threats_faced,
            "hostile_deaths": ev["hostile_deaths"],
            "dwarf_distress_by_kind": distress,
        },
        "moods": mood_count,
        "trades": trade_count,
        "not_recorded": not_recorded,
    }


def format_run_summary(summary: dict[str, Any]) -> str:
    """Short human-readable run-end summary (the form the user sees
    at the end of their AI run)."""
    s = summary
    sc = s["score"]
    dims = sc["dimensions"]
    lines = [
        f"Run summary — {s['model']}, {s['date']}, "
        f"{s['days_lasted']}/{s['days_planned']} day(s) "
        f"({s['end_reason']})",
        f"Score: {sc['composite']:.1f}/100 "
        f"(survival {dims['survival']:.0f}, lives {dims['lives']:.0f}, "
        f"wealth {dims['wealth']:.0f}, needs {dims['needs']:.0f}, "
        f"growth {dims['growth']:.0f}, competence "
        f"{dims['competence']:.0f}, threats {dims['threats']:.0f}; "
        f"milestones: {', '.join(sc['milestones']) or 'none'})",
    ]
    d = s["dwarves"]
    lines.append(
        f"Dwarves: {d['start']} -> {d['end']} "
        f"({d['arrived']} arrived, {d['died']} died, "
        f"{d['departed']} left)")
    if s["deaths_by_kind"]:
        lines.append("Deaths by kind: " + ", ".join(
            f"{k} x{v}" for k, v in s["deaths_by_kind"].items()))
    uk = s["units_killed"]
    lines.append(
        f"Units killed: {uk['total_unit_deaths']} total "
        f"({uk['citizen_deaths']} citizens, "
        f"{uk['other_unit_deaths']} other)")
    b = s["buildings"]
    built = ([f"{k} x{v}" for k, v in b["workshops_by_kind"].items()]
             + ([f"farm plot x{b['farm_plots']}"]
                if b["farm_plots"] else [])
             + [f"{k} x{v}"
                for k, v in b["furniture_by_kind"].items()])
    lines.append("Buildings created: "
                 + (", ".join(built) if built else "none"))
    j = s["jobs"]
    lines.append(
        f"Jobs: {j['queued_units_total']} queued "
        f"({', '.join(f'{k} x{v}' for k, v in j['queued_by_job'].items()) or 'none'}), "
        f"{j['completed_total']} completed, "
        f"{j['cancelled_total']} cancelled, "
        f"{j['failed_total']} failed")
    if j["completed_by_type"]:
        lines.append("Jobs completed by type: " + ", ".join(
            f"{k} x{v}" for k, v in j["completed_by_type"].items()))
    w = s["wealth"]
    if w["known"]:
        lines.append(
            f"Wealth: {w['start']:.0f} -> {w['end']:.0f} "
            f"({w['change']:+.0f}, {w['change_pct']:+.1f}%)")
    st = s["stocks"]
    lines.append(
        f"Stocks: drink {st['drink_start']} -> {st['drink_end']}, "
        f"food {st['food_start']} -> {st['food_end']}")
    dec = s["decisions"]
    lines.append(
        f"Decisions: {dec['decision_ticks']} decision ticks, "
        f"{dec['actions_taken']} actions, {dec['idle_ticks']} idle, "
        f"{dec['model_failures']} model failures")
    th = s["threats"]
    lines.append(
        f"Threats: {th['faced']} faced, "
        f"{th['hostile_deaths']} dwarves lost to hostiles")
    if s["not_recorded"]:
        lines.append("Not recorded: " + "; ".join(
            f"{k} ({v})" for k, v in s["not_recorded"].items()))
    return "\n".join(lines)


# -- leaderboard ----------------------------------------------------------

def default_scores_db_path() -> Path:
    """``~/.config/df-agent-harness/scores.db`` (or
    ``$XDG_CONFIG_HOME/df-agent-harness/scores.db``) — the same
    directory the daemon uses as its state dir."""
    import os
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / "df-agent-harness" / "scores.db"
    return Path.home() / ".config" / "df-agent-harness" / "scores.db"


class Leaderboard:
    """The scores DB. One row per scored run: model, start save, tick
    budget, date, composite, dimensions, milestones, evidence. A run
    log is scored at most once per model — re-scoring the same log
    replaces its row (the score is a function of the log, not of when
    it was computed)."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None \
            else default_scores_db_path()
        self.conn = sqlite3.connect(str(self.path))
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS scores ("
            " model TEXT NOT NULL,"
            " run_log TEXT NOT NULL,"
            " start_save TEXT NOT NULL,"
            " tick_budget INTEGER NOT NULL,"
            " days_planned REAL NOT NULL,"
            " date TEXT NOT NULL,"
            " composite REAL NOT NULL,"
            " dimensions_json TEXT NOT NULL,"
            " milestones_json TEXT NOT NULL,"
            " evidence_json TEXT NOT NULL,"
            " scored_at TEXT NOT NULL,"
            " PRIMARY KEY (model, run_log))")
        # Benchmark runs (evaluation.py). The scores table above is
        # left alone, so the v1 leaderboard keeps working. One row
        # per benchmark run: model, harness + protocol version,
        # scenario, repeat, tier, v1/v2 composites, survival,
        # tokens, wall clock, cost, validity, run log, manifest.
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS eval_runs ("
            " model TEXT NOT NULL,"
            " harness_version TEXT,"
            " protocol_version INTEGER,"
            " scenario_id TEXT NOT NULL,"
            " repeat INTEGER NOT NULL,"
            " tier TEXT NOT NULL,"
            " composite_v1 REAL NOT NULL,"
            " composite_v2 REAL,"
            " dimensions_json TEXT NOT NULL,"
            " survival INTEGER NOT NULL,"
            " tokens_in INTEGER,"
            " tokens_out INTEGER,"
            " wall_clock_s REAL,"
            " cost_usd REAL,"
            " validity TEXT NOT NULL,"
            " validity_reason TEXT,"
            " run_log TEXT NOT NULL,"
            " manifest_path TEXT,"
            " scored_at TEXT NOT NULL,"
            " PRIMARY KEY (model, scenario_id, repeat, tier))")
        self.conn.commit()

    def record(self, score: Score) -> None:
        from datetime import datetime, timezone
        self.conn.execute(
            "INSERT INTO scores (model, run_log, start_save,"
            " tick_budget, days_planned, date, composite,"
            " dimensions_json, milestones_json, evidence_json,"
            " scored_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(model, run_log) DO UPDATE SET"
            " start_save=excluded.start_save,"
            " tick_budget=excluded.tick_budget,"
            " days_planned=excluded.days_planned,"
            " date=excluded.date, composite=excluded.composite,"
            " dimensions_json=excluded.dimensions_json,"
            " milestones_json=excluded.milestones_json,"
            " evidence_json=excluded.evidence_json,"
            " scored_at=excluded.scored_at",
            (score.model, score.run_log, score.start_save,
             score.tick_budget, score.days_planned, score.date,
             score.composite, json.dumps(score.dimensions),
             json.dumps(sorted(score.milestones)),
             json.dumps(score.evidence),
             datetime.now(timezone.utc).isoformat()))
        self.conn.commit()

    def list_scores(self, model: Optional[str] = None
                    ) -> list[dict[str, Any]]:
        q = ("SELECT model, run_log, start_save, tick_budget,"
             " days_planned, date, composite, dimensions_json,"
             " milestones_json, scored_at FROM scores")
        args: tuple = ()
        if model is not None:
            q += " WHERE model=?"
            args = (model,)
        q += " ORDER BY composite DESC, scored_at DESC"
        rows = self.conn.execute(q, args).fetchall()
        out = []
        for r in rows:
            d = dict(zip(
                ("model", "run_log", "start_save", "tick_budget",
                 "days_planned", "date", "composite", "dimensions",
                 "milestones", "scored_at"), r))
            d["dimensions"] = json.loads(d["dimensions"])
            d["milestones"] = json.loads(d["milestones"])
            out.append(d)
        return out

    def record_eval(self, entry: dict[str, Any]) -> None:
        """Record one benchmark run in eval_runs. Re-recording the
        same (model, scenario_id, repeat, tier) replaces its row —
        the score is a function of the run, not of when it was
        computed. ``entry`` is a manifest (evaluation.py) plus
        ``harness_version`` (the git commit that scored it)."""
        from datetime import datetime, timezone
        eff = entry.get("efficiency") or {}
        v2 = entry.get("score_v2") or {}
        self.conn.execute(
            "INSERT INTO eval_runs (model, harness_version,"
            " protocol_version, scenario_id, repeat, tier,"
            " composite_v1, composite_v2, dimensions_json, survival,"
            " tokens_in, tokens_out, wall_clock_s, cost_usd,"
            " validity, validity_reason, run_log, manifest_path,"
            " scored_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(model, scenario_id, repeat, tier)"
            " DO UPDATE SET harness_version=excluded.harness_version,"
            " protocol_version=excluded.protocol_version,"
            " composite_v1=excluded.composite_v1,"
            " composite_v2=excluded.composite_v2,"
            " dimensions_json=excluded.dimensions_json,"
            " survival=excluded.survival,"
            " tokens_in=excluded.tokens_in,"
            " tokens_out=excluded.tokens_out,"
            " wall_clock_s=excluded.wall_clock_s,"
            " cost_usd=excluded.cost_usd,"
            " validity=excluded.validity,"
            " validity_reason=excluded.validity_reason,"
            " run_log=excluded.run_log,"
            " manifest_path=excluded.manifest_path,"
            " scored_at=excluded.scored_at",
            (entry["model"], entry.get("harness_version"),
             entry.get("protocol_version"), entry["scenario_id"],
             entry["repeat"], entry["tier"],
             v2.get("composite_v1"), v2.get("composite_v2"),
             json.dumps(v2.get("dimensions_v2") or {}),
             1 if entry.get("validity") == "valid" else 0,
             eff.get("tokens_in"), eff.get("tokens_out"),
             eff.get("wall_clock_s"), eff.get("cost_usd"),
             entry.get("validity"), entry.get("validity_reason"),
             entry["run_log"], entry.get("manifest_path"),
             datetime.now(timezone.utc).isoformat()))
        self.conn.commit()

    def list_eval(self, model: Optional[str] = None,
                  tier: Optional[str] = None
                  ) -> list[dict[str, Any]]:
        """Benchmark rows, optionally filtered by model and tier."""
        q = ("SELECT model, harness_version, protocol_version,"
             " scenario_id, repeat, tier, composite_v1,"
             " composite_v2, dimensions_json, survival, tokens_in,"
             " tokens_out, wall_clock_s, cost_usd, validity,"
             " validity_reason, run_log, manifest_path, scored_at"
             " FROM eval_runs")
        clauses = []
        args: list[Any] = []
        if model is not None:
            clauses.append("model=?")
            args.append(model)
        if tier is not None:
            clauses.append("tier=?")
            args.append(tier)
        if clauses:
            q += " WHERE " + " AND ".join(clauses)
        q += " ORDER BY model, tier, scenario_id, repeat"
        rows = self.conn.execute(q, args).fetchall()
        out = []
        for r in rows:
            d = dict(zip(
                ("model", "harness_version", "protocol_version",
                 "scenario_id", "repeat", "tier", "composite_v1",
                 "composite_v2", "dimensions", "survival",
                 "tokens_in", "tokens_out", "wall_clock_s",
                 "cost_usd", "validity", "validity_reason",
                 "run_log", "manifest_path", "scored_at"), r))
            d["dimensions"] = json.loads(d["dimensions"])
            d["survival"] = bool(d["survival"])
            out.append(d)
        return out

    def close(self) -> None:
        self.conn.close()
