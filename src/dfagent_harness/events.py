"""Event system for the DF Agent Harness (phase 3).

The harness watches the game and PINGS the agent when things happen —
push, not poll-only. Two sources feed one ordered stream (PROTOCOL.md
§5):

1. **In-game push (primary):** the eventful watcher
   (``lua/watch.lua``) registers DFHack eventful handlers that append
   one JSON object per line to ``dfh-events.jsonl`` in the DF directory.
   :class:`WatcherDrainer` reads that file by byte offset and converts
   raw watcher records into catalog events.
2. **Poll-diff (fallback + coverage):** :class:`DiffDetector` compares
   consecutive :mod:`dfagent_harness.observe` snapshots and emits
   events on changes. This covers everything eventful misses (dwarf
   distress derived from unit state, stock levels, season changes) and
   keeps working if the watcher fails to load.

Both paths feed :class:`EventBus`, an in-process pub/sub with
deduplication (same underlying change emits once, even if both sources
see it) and replay (a reconnecting SSE client gets events since its
``Last-Event-ID``).

Event envelope (PROTOCOL.md §5.3, plus ``urgency``):

    {"seq": 1042, "id": "evt-1042", "type": "threat",
     "severity": "critical", "urgency": "immediate",
     "tick": 123456, "year": 306, "at": 1764020123,
     "source": "eventful", "dedup_key": "threat:88",
     "data": {"unit_id": 88, "name": "Goblin thief", "pos": [98, 102, 54]}}

``severity`` is ``info`` | ``notice`` | ``warning`` | ``critical``.
``urgency`` is derived from severity (``critical`` → ``immediate``,
``warning`` → ``soon``, ``notice`` → ``routine``, ``info`` → ``low``)
unless a detector overrides it. ``dedup_key`` is the bus-level dedup
identity; it is omitted (``None``) for events that are inherently
unique. ``seq``/``id`` are assigned by the bus, not by producers.

Thresholds — measured live on Athelunol 2026-11-26, not guessed
(see docs/EVENTS.md for the full measurement log):

* ``counters2`` hunger/thirst/sleepiness timers climb 1 tick per game
  tick. Dwarves start an ``Eat`` job when hunger crosses ~40,000
  (observed trigger window 39,630–40,043 across 7 dwarves) and a
  ``Drink2`` job when thirst crosses ~20,000 (window 19,731–20,186);
  the timer resets to ~0–450 on eating/drinking.
* Sleepiness never reset below ~49,700 in run 1; run 2 pinned the
  trigger at ~50,000 (maxima before reset 49,661–50,240 across 7
  dwarves; resets land at ~300–4,700).
* Stress categories come from ``dfhack.units.getStressCategory`` with
  cutoffs 50000/25000/10000/-10000/-25000/-50000/-100000 (category 0 =
  most stressed). Baseline fort: all citizens category 3, levels
  -20..83.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections import Counter, deque
from pathlib import Path
from typing import Any, Callable, Optional

from dfhack_rpc import DFHackClient

from .cancel_names import _cancel_names_job, _job_cancel_names
from .clock import absolute_tick_from_state
from .watcher import WatcherContinuity

__all__ = [
    # Thresholds (measured — see module docstring / docs/EVENTS.md).
    "HUNGER_EAT_TRIGGER",
    "THIRST_DRINK_TRIGGER",
    "SLEEP_TRIGGER",
    "STARVING_WARN",
    "STARVING_CRITICAL",
    "THIRSTY_WARN",
    "THIRSTY_CRITICAL",
    "EXHAUSTED_WARN",
    "DRINK_LOW_WARN",
    "DRINK_LOW_CRITICAL",
    "FOOD_LOW_WARN",
    "FOOD_LOW_CRITICAL",
    "SEVERITY_URGENCY",
    "EVENT_TYPES",
    "make_event",
    "DiffDetector",
    "EventBus",
    "WatcherDrainer",
    "drain_watch_log",
    "watcher_record_to_event",
    "known_arrival_ids_from_journal",
    "known_completed_jobs_from_journal",
    "event_absolute_tick",
    "watcher_event_identity",
    "void_bus_journal",
    "same_fort_save",
    "install_watcher",
    "uninstall_watcher",
    "watcher_status",
    "collect_mandates",
    "EventPoller",
]

#: Hunger timer value at which a dwarf starts an Eat job (measured).
HUNGER_EAT_TRIGGER = 40_000
#: Thirst timer value at which a dwarf starts a Drink2 job (measured).
THIRST_DRINK_TRIGGER = 20_000
#: Sleepiness timer value at which a dwarf goes to sleep (measured:
#: maxima before reset 49,661–50,240 across 7 dwarves).
SLEEP_TRIGGER = 50_000

#: Dwarf-distress thresholds. A dwarf that has not eaten 10k ticks past
#: the eat trigger is in trouble (food unreachable/absent); the critical
#: line is inferred, not observed — no dwarf has starved on this fort.
STARVING_WARN = HUNGER_EAT_TRIGGER + 10_000       # 50,000
STARVING_CRITICAL = HUNGER_EAT_TRIGGER + 30_000   # 70,000
THIRSTY_WARN = THIRST_DRINK_TRIGGER + 10_000      # 30,000
THIRSTY_CRITICAL = THIRST_DRINK_TRIGGER + 30_000  # 50,000
EXHAUSTED_WARN = SLEEP_TRIGGER + 10_000           # 60,000 (provisional)

#: Stock thresholds (units). Adopted from dfkit's daemon policy
#: (PROTOCOL.md §3.1: drink < 20 → brew, food < 15 → cook), for a
#: 7-dwarf fort; not measured against starvation.
DRINK_LOW_WARN = 20
DRINK_LOW_CRITICAL = 5
FOOD_LOW_WARN = 15
FOOD_LOW_CRITICAL = 5

#: Severity -> default urgency.
SEVERITY_URGENCY = {
    "critical": "immediate",
    "warning": "soon",
    "notice": "routine",
    "info": "low",
}

#: Event types this module can emit (PROTOCOL.md §5.4 catalog plus
#: phase-3 additions marked with a ``+`` in docs/EVENTS.md).
EVENT_TYPES = (
    "daemon_started", "daemon_stopped", "daemon_error",
    "state", "mode", "pause", "year", "season_change",
    "citizen_new", "citizen_gone",
    "threat", "invasion", "hostile_spawn",
    "unit_death", "dwarf_distress", "report", "job_cancelled",
    "job_completed", "job_vanished", "stock_low", "mandate",
    "task_completed", "task_failed", "goal_satisfied", "save",
    "new_arrival",
    "caravan", "caravan_departed",
    "strange_mood",
    # R2-16 (justice): a new crime, a new active punishment, a
    # mandate crossing into its final stretch. The crime event
    # also fires as an early warning on a CRIME_WITNESS_*
    # announcement (theft only — there is no generic CRIME
    # announcement type).
    "crime", "punishment", "mandate_expiring",
    # LP-25: the rewind void marker — bus rows past the rewound
    # clock were removed from the journal/ring; this row (stamped
    # at the rewound clock) keeps seq monotonic across the void
    # and tells replay clients the timeline was abandoned.
    "timeline_void",
    # R2-14 (flood wiring): water in fort areas where it should
    # not be. Fired by the daemon's planner tick from
    # flood.flood_event, on a NEW cluster only — never on every
    # tick a flood persists. The poll-diff detector cannot fire
    # it: it has no water data (the scan is slow-cadence).
    "flood",
)

#: Crime-witness announcement types (live-verified
#: df.announcement_type numbers 330-333, 2026-12-04). The only
#: announcement kinds that witness a crime — murder / vandalism /
#: disorderly conduct have no announcement kind of their own, so
#: the reports section alone cannot catch those; the crimes.all
#: diff is the reliable signal and these are the early warning
#: for theft.
_CRIME_WITNESS_TYPES = frozenset({
    "CRIME_WITNESS_HANDOFF",
    "CRIME_WITNESS_STOLEN",
    "CRIME_WITNESS_ITEM_MOVED",
    "CRIME_WITNESS_ITEM_MISSING",
})

_LUA_DIR = Path(__file__).resolve().parent / "lua"
_DEFAULT_DF_DIR = (
    Path(__file__).resolve().parent.parent.parent
    / "third_party" / "df_47_05"
)
DEFAULT_WATCH_LOG = _DEFAULT_DF_DIR / "dfh-events.jsonl"


def make_event(
    type: str,
    severity: str,
    data: Optional[dict[str, Any]] = None,
    source: str = "poll",
    tick: Optional[int] = None,
    year: Optional[int] = None,
    urgency: Optional[str] = None,
    dedup_key: Optional[str] = None,
    at: Optional[float] = None,
) -> dict[str, Any]:
    """Build one catalog event (without ``seq``/``id`` — the bus adds
    those). ``urgency`` defaults from severity; ``at`` defaults to now.
    """
    if severity not in SEVERITY_URGENCY:
        raise ValueError(f"unknown severity: {severity!r}")
    event: dict[str, Any] = {
        "seq": None,
        "id": None,
        "type": type,
        "severity": severity,
        "urgency": urgency or SEVERITY_URGENCY[severity],
        "tick": tick,
        "year": year,
        "at": int(at if at is not None else time.time()),
        "source": source,
        "data": data or {},
    }
    if dedup_key is not None:
        event["dedup_key"] = dedup_key
    return event


def event_absolute_tick(event: Any) -> Optional[int]:
    """The absolute tick a bus event is dated at, or None.

    A bus event carries the clock in two halves — ``tick`` is
    the year-local tick (0..403199) and ``year`` the calendar
    year (the detector's ``_tick_year``, the watcher's record
    halves) — so the absolute tick is ``year * 403200 + tick``.
    Anything malformed (a non-dict event, a missing/non-int/
    bool half, a year < 1, a tick outside the year) returns
    None: such a row proves no future, so the rewind void
    keeps it (fail closed — daemon lifecycle rows carry no
    clock at all and are wall-clock history, not fort facts).
    """
    if not isinstance(event, dict):
        return None
    tick = event.get("tick")
    year = event.get("year")
    if type(tick) is not int or type(year) is not int:
        return None
    if year < 1 or tick < 0 or tick >= 403200:
        return None
    return year * 403200 + tick


def watcher_event_identity(event: Any) -> Optional[tuple]:
    """Durable identity of one watcher (eventful) occurrence, or None.

    The watch log lives in the DF dir, is shared across forts and
    timelines, and its rows carry no fort identity. When the drain
    offset is lost or stops matching the file (DF tree replaced,
    log truncated/rotated, offset file gone) the drain replays the
    whole log from byte 0 — deliberately, for M7 accounting
    corroboration — and every historical record converts to an
    event again. Ring dedup cannot stop that: the ring holds 1000
    events and a replay burst is tens of thousands, so each key is
    evicted long before its duplicate arrives (live 2026-12-12:
    the same log replayed 4x in a day; unit 10280's year-243 death
    from another fort republished at seq 10217/50305/105491/
    160053 and read as a current Zokunthob death). LP-25 voiding
    cannot stop it either: it voids only rows dated AFTER the
    fort clock, and replayed history is past-dated.

    Identity is (type, dedup_key, year, tick) for a dated
    eventful event — the same record replayed has the same
    identity and is dropped at publish, however old; a genuinely
    new occurrence (same unit dying again in a rewound timeline
    at a different tick) has a different identity and publishes.
    Events without a dedup_key (invasion) fall back to a canonical
    rendering of ``data``. Undated, non-eventful, or malformed
    events return None: no durable identity, ring dedup only —
    poll-diff events re-fire legitimately across restarts and
    must not be pinned forever. Never raises.
    """
    if not isinstance(event, dict):
        return None
    if event.get("source") != "eventful":
        return None
    if event_absolute_tick(event) is None:
        return None
    key = event.get("dedup_key")
    if event.get("type") == "unit_death":
        # Canonicalize across the dedup-key format change: rows
        # journaled before the occurrence-carrying key read
        # ``unit_death:{uid}``; the same death replayed now
        # carries ``unit_death:{uid}:{year}:{tick}``. Identity
        # must match or the first post-change replay republishes
        # every historical death once.
        data = event.get("data")
        uid = data.get("unit_id") if isinstance(data, dict) \
            else None
        if type(uid) is int:
            key = (f"unit_death:{uid}:{event.get('year')}:"
                   f"{event.get('tick')}")
    if not isinstance(key, str) or not key:
        try:
            key = json.dumps(event.get("data") or {},
                             sort_keys=True, default=str)
        except (TypeError, ValueError):
            return None
    return (event.get("type"), key,
            event.get("year"), event.get("tick"))


def _require_void_tick(absolute_tick: Any) -> int:
    if isinstance(absolute_tick, bool) \
            or not isinstance(absolute_tick, int):
        raise TypeError(
            "absolute_tick must be an int, got "
            f"{type(absolute_tick).__name__}")
    if absolute_tick < 0:
        raise ValueError(
            f"absolute_tick must be >= 0, got {absolute_tick}")
    return absolute_tick


def void_bus_journal(
        path: Path | str, absolute_tick: int,
        marker_tick: Optional[int] = None,
        marker_year: Optional[int] = None
        ) -> tuple[int, Optional[dict[str, Any]]]:
    """Void bus-journal rows dated past ``absolute_tick`` (LP-25).

    Rewrites ``events.jsonl`` without the rows whose
    ``event_absolute_tick`` is past the rewound clock — the
    run-A events a re-reached day's diary feed, the death
    backfill and the restart seeds would otherwise read as
    this timeline's facts. Kept lines are preserved verbatim
    (malformed lines included: they prove no future), rows
    AT the tick stay (the shared ancestor moment), and the
    rewrite is atomic (temp file in the same dir + replace),
    so a crash mid-void leaves the old journal whole.

    When rows were removed, a ``timeline_void`` marker row is
    appended, stamped at the rewound clock
    (``marker_year``/``marker_tick``) with ``seq`` one past
    the highest seq the journal ever held — seq must never be
    reused, or an SSE client's Last-Event-ID and every
    journal reference to a voided seq would silently name a
    different event after the next restart. Returns
    ``(removed_count, marker_event_or_None)``. A missing
    journal voids nothing. A malformed ``absolute_tick``
    raises and voids nothing.
    """
    tick = _require_void_tick(absolute_tick)
    journal = Path(path)
    try:
        lines = journal.read_text(
            encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return 0, None
    kept: list[str] = []
    removed = 0
    max_seq = 0
    for line in lines:
        event = None
        try:
            parsed = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            event = parsed
            seq = event.get("seq")
            if type(seq) is int and seq > max_seq:
                max_seq = seq
        dated = event_absolute_tick(event) \
            if event is not None else None
        if dated is not None and dated > tick:
            removed += 1
            continue
        kept.append(line)
    if not removed:
        return 0, None
    marker = make_event(
        "timeline_void", "notice",
        {"voided_after_absolute_tick": tick,
         "removed": removed},
        source="daemon", tick=marker_tick, year=marker_year)
    marker["seq"] = max_seq + 1
    marker["id"] = f"evt-{max_seq + 1}"
    kept.append(json.dumps(marker))
    tmp = journal.with_name(journal.name + ".void-tmp")
    tmp.write_text("\n".join(kept) + "\n", encoding="utf-8")
    tmp.replace(journal)
    return removed, marker


# ----------------------------------------------------------------------
# Poll-diff detector
# ----------------------------------------------------------------------

def _citizens(state: dict[str, Any]) -> dict[int, dict[str, Any]]:
    units = state.get("units")
    if not isinstance(units, dict):
        return {}
    citizens = units.get("citizens")
    if not isinstance(citizens, list):
        return {}
    out: dict[int, dict[str, Any]] = {}
    for c in citizens:
        if isinstance(c, dict) and c.get("id") is not None:
            try:
                out[c["id"]] = c
            except TypeError:
                continue  # unhashable id: skip, never kill the tick
    return out


def _hostiles(state: dict[str, Any]) -> dict[int, dict[str, Any]]:
    units = state.get("units")
    if not isinstance(units, dict):
        return {}
    hostiles = units.get("hostiles")
    if not isinstance(hostiles, list):
        return {}
    out: dict[int, dict[str, Any]] = {}
    for h in hostiles:
        if isinstance(h, dict) and h.get("id") is not None:
            try:
                out[h["id"]] = h
            except TypeError:
                continue  # unhashable id: skip, never kill the tick
    return out


def _other_units(state: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Non-citizen, non-hostile units: wildlife, visitors, livestock.

    These are the classes the per-tick snapshot hides behind counts
    (design §4: only counts by race, hostiles in full), so a unit in
    one of these classes is invisible to the agent unless the poll
    diff says it arrived. The watcher drops non-hostile
    UNIT_NEW_ACTIVE for exactly these classes, so this diff is the
    only path that tells the agent — it must not be silent.
    """
    units = state.get("units")
    if not isinstance(units, dict):
        return {}
    out: dict[int, dict[str, Any]] = {}
    for key in ("wildlife", "visitors", "livestock"):
        records = units.get(key)
        if not isinstance(records, list):
            continue
        for rec in records:
            if isinstance(rec, dict) and rec.get("id") is not None:
                try:
                    out[rec["id"]] = rec
                except TypeError:
                    continue  # unhashable id: skip, never kill the tick
    return out


def _jobs(state: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Job records by id. Never raises — a malformed jobs section
    degrades to an empty mapping: the live collect never produces
    these shapes (jobs come from ``jobs.lua``), so a malformed
    section means the collect itself is suspect. Same discipline
    as :func:`_job_type_key` below."""
    jobs = state.get("jobs")
    if not isinstance(jobs, dict):
        return {}
    lst = jobs.get("list")
    if not isinstance(lst, list):
        return {}
    out: dict[int, dict[str, Any]] = {}
    for j in lst:
        if isinstance(j, dict) and j.get("id") is not None:
            try:
                out[j["id"]] = j
            except TypeError:
                continue  # unhashable id: skip, never kill the tick
    return out


def _job_type_key(job: Any) -> str:
    """The accounting key for one job record (M7): its type as a
    stripped string, "?" when missing or blank. Never raises — a
    malformed job record must not kill the tick."""
    if isinstance(job, dict):
        t = job.get("type")
        if isinstance(t, str) and t.strip():
            return t.strip()
        if t is not None:
            text = str(t).strip()
            if text:
                return text
    return "?"


def _orders(state: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Manager orders by id. Never raises — same discipline as
    :func:`_jobs` above: a malformed jobs section degrades to an
    empty mapping."""
    jobs = state.get("jobs")
    if not isinstance(jobs, dict):
        return {}
    orders = jobs.get("manager_orders")
    if not isinstance(orders, list):
        return {}
    out: dict[int, dict[str, Any]] = {}
    for o in orders:
        if isinstance(o, dict) and o.get("id") is not None:
            try:
                out[o["id"]] = o
            except TypeError:
                continue  # unhashable id: skip, never kill the tick
    return out


def _report_key(entry: dict[str, Any]) -> str:
    return "%s|%s|%s" % (entry.get("year"), entry.get("time"),
                         entry.get("text"))


def _announcement_type(entry: dict[str, Any]) -> str | None:
    """A reports-section entry's (or watcher record's)
    ``announcement_type`` name, or None. reports.lua / watch.lua
    resolve df.announcement_type to a name string; anything else
    (a number — the raw ``type`` field — a non-string, blank) is
    not a type, and the classifiers fall back to the text. This is
    pass-through only: the name-to-kind mapping lives in
    day_events.report_kind."""
    value = entry.get("announcement_type")
    if not isinstance(value, str) or not value.strip():
        return None
    return value


def _coerced_int(value: Any, default: Any = 0) -> Any:
    """A Lua-collect int, or ``default`` when the value is not a real
    int. Bool is not an int (``True`` is not a hunger of 1), and
    neither are str / float / None — a malformed value degrades to
    the default, never raises, never poisons a neighbouring value.
    ``type(...) is int`` (not ``isinstance``) is what excludes bool:
    ``isinstance(True, int)`` is True."""
    return value if type(value) is int else default


def _distress_for(citizen: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Active distress kinds for one citizen.

    Returns ``{kind: {"severity": ..., "detail": ...}}``. Edge-triggered
    by the detector: a kind fires when it appears or its severity
    rises, and re-arms when it clears.

    Per-value coercion: every value read here is coerced on its
    own, so one malformed value degrades only its own kind, never
    the whole citizen and never the tick. A non-dict ``counters`` /
    ``stress`` reads as empty; a non-int counter / wound count
    reads as 0 (that kind does not fire — a malformed reading must
    not invent distress); a non-int stress category fires no
    stress kind (``True`` is not category 1, ``"0"`` is not
    category 0).
    """
    out: dict[str, dict[str, Any]] = {}
    counters = citizen.get("counters")
    if not isinstance(counters, dict):
        counters = {}
    hunger = _coerced_int(counters.get("hunger"))
    thirst = _coerced_int(counters.get("thirst"))
    sleepiness = _coerced_int(counters.get("sleepiness"))
    if hunger >= STARVING_CRITICAL:
        out["starving"] = {"severity": "critical",
                           "detail": f"hunger timer {hunger} "
                           f"(eat trigger {HUNGER_EAT_TRIGGER})"}
    elif hunger >= STARVING_WARN:
        out["starving"] = {"severity": "warning",
                           "detail": f"hunger timer {hunger} "
                           f"(eat trigger {HUNGER_EAT_TRIGGER})"}
    if thirst >= THIRSTY_CRITICAL:
        out["thirsty"] = {"severity": "critical",
                          "detail": f"thirst timer {thirst} "
                          f"(drink trigger {THIRST_DRINK_TRIGGER})"}
    elif thirst >= THIRSTY_WARN:
        out["thirsty"] = {"severity": "warning",
                          "detail": f"thirst timer {thirst} "
                          f"(drink trigger {THIRST_DRINK_TRIGGER})"}
    if sleepiness >= EXHAUSTED_WARN:
        out["exhausted"] = {"severity": "warning",
                            "detail": f"sleepiness timer {sleepiness} "
                            f"(sleep trigger ~{SLEEP_TRIGGER})"}
    stress = citizen.get("stress")
    if not isinstance(stress, dict):
        stress = {}
    category = stress.get("category")
    if type(category) is int and category == 0:
        out["tantrum_risk"] = {
            "severity": "warning",
            "detail": f"stress level {stress.get('level')} "
            "(category 0, most stressed)"}
    elif type(category) is int and category == 1:
        out["unhappy"] = {
            "severity": "warning",
            "detail": f"stress level {stress.get('level')} "
            "(category 1)"}
    wounds = _coerced_int(citizen.get("wound_count"))
    if wounds > 0:
        out["wounded"] = {"severity": "warning",
                          "detail": f"{wounds} wound(s)"}
    mood = citizen.get("mood_name")
    if mood not in (None, "none"):
        # A strange mood is not distress by itself, but the daemon
        # wants to know: a mood dwarf without a workshop goes insane.
        # Reported as info-level distress kind "mood" — hmm, keep the
        # catalog kinds only; moods surface via the units snapshot.
        pass
    return out


def known_arrival_ids_from_journal(path: Path | str) -> set[int]:
    """Unit ids already announced as ``new_arrival`` in a bus journal
    (``events.jsonl``): the seed a fresh :class:`DiffDetector` needs
    so a daemon restart cannot re-fire them (LP-12).

    The journal is the only durable record of announced arrivals:
    the Store's ``unit_history`` is per-citizen daily samples, and
    the re-fired units are wildlife / visitors / livestock, which
    the Store never records. The full file is scanned, not just the
    bus ring's last 1000 events — an arrival announced long ago
    must still seed. A missing journal means a fresh fort: an empty
    set. Malformed lines are skipped, like
    :meth:`EventBus._load_journal` — a corrupt line must not kill
    daemon start.
    """
    out: set[int] = set()
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") != "new_arrival":
            continue
        data = event.get("data")
        if not isinstance(data, dict):
            continue
        uid = data.get("unit_id")
        if type(uid) is int:
            out.add(uid)
    return out


def known_completed_jobs_from_journal(path: Path | str
                                      ) -> set[tuple[int, str]]:
    """(job_id, job_type) pairs already published as
    ``job_completed`` in a bus journal (``events.jsonl``): the
    seed a fresh :class:`DiffDetector` needs so a daemon restart
    cannot re-count them.

    Every watcher completion the poller drains is published to
    the bus before the detector sees it, so a pair in the journal
    was already handled by a previous run — either counted
    event-side or corroborated for the diff. The pair is what
    guards the drain-offset hazard: a missing/corrupt
    ``drain-offset.json`` restarts the drainer at offset 0
    (``WatcherDrainer``), replaying the whole watcher log, and
    without this seed every replayed completion would count
    queued + completed a second time. A missing journal means a
    fresh fort: an empty set. Malformed lines are skipped, like
    :func:`known_arrival_ids_from_journal` — a corrupt line must
    not kill daemon start.

    The pair is (id, type), not the bare id: ids alone are not
    unique across forts (finding: id 540 was an Eat job on S1
    and a PrepareMeal job on S3). The residual, stated honestly:
    the same (id, type) can occur on two different forts, so a
    genuinely new completion on a new fort whose pair an older
    fort already published is corroborated-only (a lost count,
    never a double count) — and the seed is consulted only for
    pre-baseline drains, never for steady-state counting.
    """
    out: set[tuple[int, str]] = set()
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") != "job_completed":
            continue
        data = event.get("data")
        if not isinstance(data, dict):
            continue
        jid = data.get("job_id")
        jtype = data.get("job_type")
        if type(jid) is int and isinstance(jtype, str) \
                and jtype.strip():
            out.add((jid, jtype.strip()))
    return out


# Dated AUTOBACKUP folders: ``<base>-YYYYY-MM-DD`` — the same
# shape as ``reload_fort._DATE_RE`` / ``daemon._dated_backup_name``;
# keep the three in sync. DF truncates a long base's backup stem
# to 20 chars (live 2026-12-03: S2's ``gen2-region7-00332-01-15``
# backs up as ``gen2-region7-00332-0-YYYYY-MM-DD``); the same
# constant lives in ``reload_fort`` / ``fort_watch`` / ``daemon``.
_FORT_DATE_RE = re.compile(r"^(.+)-(\d{5})-(\d{2})-(\d{2})$")
_FORT_BACKUP_STEM_MAX_LEN = 20


def _fort_backup_stems(save: str) -> tuple[str, ...]:
    """Stems DF may use for ``save``'s autobackups: the full
    folder name, plus its first 20 chars when it is longer."""
    if len(save) > _FORT_BACKUP_STEM_MAX_LEN:
        return (save, save[:_FORT_BACKUP_STEM_MAX_LEN])
    return (save,)


def same_fort_save(old: Any, new: Any) -> bool:
    """True when two loaded save-dir names are the SAME fort.

    The raw dir name changes across a same-fort reload: a crash
    restore loads the newest dated backup (``<base>-YYYYY-MM-DD``,
    under the full base name — or its first 20 chars when the
    base is longer), and a restore aside (``<base>-dup``,
    ``<base>-dead-...``, ``<base>-clean``) is a copy of the same
    fort's content. All of those share the fort's job-id space,
    so none of them may reset the accounting. A different fort
    is a name that is none of those: a different base
    (``region2-00125-04-01`` vs ``region2-00125-04-12``), a
    different world (``region2-...`` vs ``gen2-region7-...``).
    A non-string or empty name carries no information and is
    never the same fort — the caller treats it as "unknown", not
    as a change. The rule is pairwise (old vs new), not a
    canonical key: a dated folder's name alone cannot say
    whether it is a base (``region2-00125-04-12`` is a base) or
    another base's backup (``region2-00125-04-01-00125-04-02``
    is a backup of ``region2-00125-04-01``) — the pair can.
    The one shape the pair cannot separate is a dated folder
    read as a backup of the BARE region (``region2-00125-04-12``
    vs ``region2``): both readings are the same world, so the
    id space is shared either way and no id can collide — the
    only cost of unifying them is window pollution, never id
    corruption.
    """
    if not isinstance(old, str) or not old:
        return False
    if not isinstance(new, str) or not new:
        return False
    if old == new:
        return True
    # A dated backup of the other, either direction (loading
    # the backup after the base, or the base after a backup).
    for first, second in ((old, new), (new, old)):
        m = _FORT_DATE_RE.match(second)
        if m and m.group(1) in _fort_backup_stems(first):
            return True
    # A derived aside/copy of the other: <base>-dup,
    # <base>-dead-..., <base>-crash-..., <base>-clean.
    if new.startswith(old + "-") or old.startswith(new + "-"):
        return True
    return False


class DiffDetector:
    """Compares consecutive observe snapshots and emits catalog events.

    Stateful: the first snapshot passed to :meth:`detect` is the
    baseline. It emits ``new_arrival`` events for every non-citizen
    unit already present — the agent has not seen those units yet, and
    the per-tick snapshot hides them behind counts, so baselining them
    away silently would leave the agent unaware of a troll in the
    caverns (observed 2026-11-26: the troll was found only by pulling
    /v1/units). Nothing else fires on the baseline. Later calls emit
    one event per change (edge-triggered — a persisting condition does
    not re-fire unless its severity rises). All state is per-instance;
    create a fresh detector per fort run.

    ``known_arrival_ids`` (LP-12): unit ids a previous detector run
    already announced as ``new_arrival`` — the daemon seeds this from
    the bus journal on start (see
    :func:`known_arrival_ids_from_journal`). A seeded id never fires
    ``new_arrival`` again, on the baseline or on a later diff: a
    fresh detector's baseline used to re-publish every present
    non-citizen unit after a daemon restart (2026-11-29: all 13
    present units re-fired, each 5–7 times across history), and the
    bus dedup could not catch it — the new detector's activation
    counter restarted at 1, minting fresh dedup keys. The seed is
    deliberately NOT extended by this detector's own emissions: a
    unit that arrives, leaves, and returns within one run still
    re-fires (its return is a genuine new arrival); the seed is the
    previous runs' memory, and the journal records this run's
    emissions for the next restart to seed from. A seed that is not
    a set of ints is a bug, not a default: it raises TypeError.
    """

    # A vanished job is corroborated as completed for this many
    # detect() calls after the watcher reports it: the drain runs
    # before the collect in the same poll, so the completion and
    # the vanishing are usually one cycle apart; 20 polls of
    # slack covers a completion whose vanishing is seen late.
    # Entries are consumed when the job vanishes, and aged out.
    _COMPLETED_MAX_AGE = 20

    # Event-counted jobs (job_id -> (type key, poll index)):
    # watcher completions for jobs no sample ever saw — the
    # short-lived autonomous class (Drink2/Eat/Sleep, a few
    # hundred ticks, usually created and completed entirely
    # between planner ticks) plus any model-queued job the
    # post-tick sample missed. Bounded by count (10,000
    # completions is weeks of live play) AND by age, on the
    # same _COMPLETED_MAX_AGE bound as the corroboration
    # memory: a completed job leaves the list within a poll or
    # two of its completion, so an entry older than 20 polls
    # whose id is still listed can only be a REUSED id — a
    # later, different job (a save reload re-bases the id
    # counter, so ids are NOT monotonic across reloads) — and
    # must not suppress its queued count or swallow its
    # outcome (2026-12-05: id 13529). The type rides with the
    # id because ids alone are not unique across forts
    # (finding: id 540 was an Eat job on S1 and a PrepareMeal
    # job on S3) — a completion for the same id under a
    # different type is a different job and counts separately.
    _EVENT_COUNTED_MAX = 10_000

    def __init__(self,
                 known_arrival_ids: Optional[set[int] | frozenset[int]]
                 = None,
                 accounting: Any = None,
                 known_live_job_ids: Optional[
                     set[int] | frozenset[int]] = None,
                 known_completed_jobs: Optional[
                     set[tuple[int, str]] | frozenset[tuple[int, str]]
                     ] = None,
                 fort_name: Optional[str] = None) -> None:
        # ``accounting`` is the job-accounting sink (the Store's
        # record_job_queued / record_job_outcome /
        # record_job_completions / seed_job_accounting — error
        # surfacing M7). None means no accounting: the detector
        # behaves exactly as before.
        # Duck-typed, so tests can pass a fake; no import of the
        # Store here (it would cycle).
        # ``known_live_job_ids`` / ``known_completed_jobs`` are
        # the restart-baseline seeds (see
        # :meth:`note_watcher_completions`): job ids the previous
        # run saw live at its last sample (the Store's
        # job_first_seen table), and (job_id, job_type) pairs it
        # already published as completed (the bus journal). The
        # daemon builds both at start; None means unseeded, and
        # the detector behaves exactly as before (pre-baseline
        # completions corroborate only). ``fort_name`` is the
        # loaded save dir the seeds belong to (None = unknown);
        # :meth:`note_fort` keeps it current and resets the
        # per-fort state when the fort changes.
        self._accounting = accounting
        # job_id -> (type key, poll index) of the watcher
        # completion for it. The type rides with the id: a bare
        # id is NOT unique across jobs — a save reload re-bases
        # the id counter, so a later, different-type job reuses
        # an id whose completion is still in here, and a bare-id
        # lookup mis-buckets its vanishing as "completed"
        # (2026-12-07 live repro: a Dig completion for id 99
        # corroborated a GatherPlants job reusing id 99). The
        # type key is the watcher's job_type string, or None for
        # an untyped corroboration (note_completed) or a
        # completion with no usable type — None is a wildcard
        # and corroborates any vanishing job with that id, which
        # is the pinned untyped behaviour. _diff_jobs matches a
        # typed entry only against the same type (strict: a
        # missing/blank job type, keyed "?", never matches a
        # typed corroboration); on a type mismatch it drops the
        # stale entry and falls through to cancels/vanished.
        # Same-type id reuse within _COMPLETED_MAX_AGE polls is
        # still indistinguishable (a known residual, not fixed
        # here — the completion and the reuse are the same type,
        # so no signal separates them).
        self._completed_ids: dict[int, tuple[Optional[str], int]] = {}
        # job_id -> (type key, poll index) for jobs the watcher
        # completion counted event-side (see
        # note_watcher_completions): the diff path must never
        # count these again, in either direction.
        self._event_counted_ids: dict[int, tuple[str, int]] = {}
        self._poll_index = 0
        if known_arrival_ids is None:
            self._known_arrivals: set[int] = set()
        else:
            if not isinstance(known_arrival_ids, (set, frozenset)):
                raise TypeError(
                    "known_arrival_ids must be a set of ints, got "
                    f"{type(known_arrival_ids).__name__}")
            bad = [v for v in known_arrival_ids
                   if type(v) is not int]
            if bad:
                raise TypeError(
                    "known_arrival_ids must contain only ints, got "
                    f"{bad[0]!r}")
            self._known_arrivals = set(known_arrival_ids)
        if known_live_job_ids is None:
            self._known_live_ids: set[int] = set()
        else:
            if not isinstance(known_live_job_ids, (set, frozenset)):
                raise TypeError(
                    "known_live_job_ids must be a set of ints, got "
                    f"{type(known_live_job_ids).__name__}")
            bad_live = [v for v in known_live_job_ids
                        if type(v) is not int]
            if bad_live:
                raise TypeError(
                    "known_live_job_ids must contain only ints, got "
                    f"{bad_live[0]!r}")
            self._known_live_ids = set(known_live_job_ids)
        if known_completed_jobs is None:
            self._known_completed_jobs: set[tuple[int, str]] = set()
        else:
            if not isinstance(known_completed_jobs,
                              (set, frozenset)):
                raise TypeError(
                    "known_completed_jobs must be a set of "
                    "(job_id, job_type) pairs, got "
                    f"{type(known_completed_jobs).__name__}")
            bad_done = [v for v in known_completed_jobs
                        if not (isinstance(v, tuple) and len(v) == 2
                                and type(v[0]) is int
                                and isinstance(v[1], str)
                                and v[1].strip())]
            if bad_done:
                raise TypeError(
                    "known_completed_jobs must contain only "
                    "(int, non-blank str) pairs, got "
                    f"{bad_done[0]!r}")
            self._known_completed_jobs = {
                (jid, jtype.strip())
                for jid, jtype in known_completed_jobs}
        if fort_name is not None and not isinstance(fort_name, str):
            raise TypeError(
                "fort_name must be a str or None, got "
                f"{type(fort_name).__name__}")
        self._fort_name: Optional[str] = fort_name
        # Whether this detector holds a valid seed for the
        # current fort: True only when BOTH seeds were provided.
        # An unseeded detector (None — no persisted state was
        # available) cannot tell a previously-counted job from a
        # genuinely new one, so it keeps the old corroborate-only
        # behaviour pre-baseline. Empty sets are a valid seed, not
        # "no seed": they mean the previous run knew nothing (a
        # fresh fort, or a Store wiped on a fort change) — but
        # only when the daemon could bound the replay to a delta
        # (a saved drain offset; see
        # ``Daemon._accounting_restart_seed``). With no saved
        # offset the first drain replays the whole watcher log,
        # whose rows carry no fort identity, so empty seeds would
        # count another fort's history as this fort's — the
        # daemon passes None instead.
        self._seeded = (known_live_job_ids is not None
                        and known_completed_jobs is not None)
        self._prev: Optional[dict[str, Any]] = None
        # unit_id -> {kind: severity} currently active
        self._distress: dict[int, dict[str, str]] = {}
        # (unit_id, kind) -> activation counter, so a re-armed distress
        # gets a fresh dedup key (the bus drops keys it has seen).
        self._distress_activations: dict[tuple[int, str], int] = {}
        # (kind,) -> activation counter for stock_low, same reason.
        self._stock_activations: dict[str, int] = {}
        # unit_id -> wound_count last seen (for wounded re-fire on change)
        self._wounds: dict[int, int] = {}
        # Report keys already emitted (announcements + combat reports).
        self._seen_reports: set[str] = set()
        # R2-17: strange-mood tracking. _prev_moods is the previous
        # tick's detect_moods records; _mood_started maps unit id ->
        # the tick its mood started (None when the mood was already
        # active at the baseline — its start tick is unknown, never
        # guessed). The attention section reads _mood_started for
        # the insanity-clock line; a mood that ends drops out.
        self._prev_moods: list[dict[str, Any]] = []
        self._mood_started: dict[int, Optional[int]] = {}
        # unit_id -> activation counter, so a second mood (a new
        # dwarf, after the first ends) gets a fresh dedup key.
        self._mood_activations: dict[int, int] = {}
        # Industry-shortage activation counter (chain:input -> n),
        # so a chain that goes short, recovers, and goes short
        # again gets a fresh dedup key (R2-20).
        self._industry_activations: dict[str, int] = {}
        # Stock level state: "ok" | "warning" | "critical" per kind.
        # "unknown" is transient: a malformed reading at baseline
        # (see _stock_levels) — the next good reading diffs against
        # it like any other previous level, and _diff_stocks never
        # stores it (an unknown kind keeps its last known-good
        # level).
        self._stock_state: dict[str, str] = {"drink": "ok", "food": "ok"}
        # Mandate keys already emitted.
        self._seen_mandates: set[str] = set()
        # Arrival records, in emission order: each is {tick, year,
        # data, at_baseline}. Bounded (last 100) — the attention
        # section reads this, and the bus/journal holds the full
        # history. A unit that leaves and returns gets a fresh
        # activation counter (see _arrival_activations).
        self._arrivals: list[dict[str, Any]] = []
        self._arrival_activations: dict[int, int] = {}

    def _tick_year(self, state: dict[str, Any]) -> tuple[Optional[int],
                                                         Optional[int]]:
        status = state.get("status")
        if not isinstance(status, dict):
            return None, None
        return status.get("year_tick"), status.get("year")

    def note_completed(self, job_ids: Any) -> None:
        """Record watcher-corroborated completions (job ids from
        the eventful drain, fed by the poller before the diff):
        a job that vanishes with its id in this set really
        completed — the watcher's JOB_COMPLETED is the
        authoritative signal (docs/EVENTS.md). Non-int ids are
        ignored, never a raise.

        This is the untyped form: it corroborates only, for
        jobs the diff path already knows (live at the last
        sample). The typed form is
        :meth:`note_watcher_completions`, which the poller
        calls with the drained events — it is the one that
        event-counts completions for jobs no sample ever saw.
        """
        if job_ids is None:
            return
        try:
            ids = list(job_ids)
        except TypeError:
            return
        for jid in ids:
            if isinstance(jid, int) and not isinstance(jid, bool):
                # Untyped corroboration: the type is None, a
                # wildcard — it corroborates any vanishing job
                # with this id (the pinned behaviour: an
                # untyped note must still count a typed job
                # completed).
                self._completed_ids[jid] = (None, self._poll_index)

    def note_watcher_completions(self, events: Any) -> None:
        """Count watcher JOB_COMPLETED events the diff path can
        never see (event-driven accounting, M7 residual).

        A job whose whole life falls between two detector
        samples is invisible to the diff: it never appears, so
        it never counts as queued, and its vanishing is never
        visited, so it never counts as completed. The short-lived
        autonomous class (Drink2/Eat/Sleep: a few hundred ticks,
        seconds of wall time) lives that way most of the time —
        live year 332, S3: Drink2 225 watcher completions vs 55
        counted, Eat 98 vs 30, Sleep 81 vs 52. No poller pass
        can fix that; only the watcher drain can, because the
        drain runs while the game is running and the collect
        does not.

        For each drained completion, exactly one of three
        things happens:

        * the job is live at the last sample (in ``_prev``):
          known to the diff — corroborate only, exactly like
          :meth:`note_completed`. The diff counts the outcome
          when the job vanishes; this path counts nothing.
        * the job is in no sample and the detector has no
          baseline yet (first poll after a daemon restart):
          seeded, or corroborate only. A completion drained
          before the baseline may belong to a job the previous
          run already counted as queued, and counting queued
          again would double-count it — so the detector starts
          from what the previous run knew, not from empty. Two
          seeds, both built by the daemon at start: the previous
          run's live job ids (the Store's job_first_seen table —
          every job the diff ever saw live is recorded there on
          every sample, see :meth:`detect`) and the (job_id,
          job_type) pairs it already published as completed (the
          bus journal — the guard against a lost/corrupt drain
          offset replaying the whole watcher log). An unseeded
          detector — no persisted state was available at
          construction — cannot distinguish the two at all, so
          it keeps the old corroborate-only behaviour for every
          pre-baseline completion. That is also what the daemon
          hands it when there is no saved drain offset (see
          ``Daemon._accounting_restart_seed``): a full-log replay
          on a fresh state dir carries no fort identity on its
          rows, so a seeded-but-empty set would count another
          fort's history as this fort's (2026-12-04 scratch
          retry: 9,102 stale pairs). A completion
          whose id the previous run saw live, or whose pair it
          already published, is corroborated only. A completion
          for a job in neither seed is genuinely new — created
          and completed while the daemon was down, never live
          at any sample — so it counts queued + completed here,
          exactly like the baseline-exists case. The seeds are
          consulted ONLY pre-baseline, never in steady state:
          a (job_id, job_type) pair can recur on a different
          fort, and consulting the journal mid-run would
          suppress genuinely new completions on the new fort.
          The honest residual: a job live at a restart
          baseline whose type already had a row was never
          counted queued (``seed_job_accounting`` inserts only
          types with no row yet), so the persisted state cannot
          tell it from a job that WAS counted queued — both
          are corroborated only, and the count is lost rather
          than risked. Likewise a job the previous run counted
          queued in a sample the Store never recorded is
          impossible: every sample records its live ids.
        * the job is in no sample and a baseline exists: the
          watcher completion proves the job both existed and
          completed, so count queued AND completed together,
          under the watcher's type (the same
          ``df.job_type`` name ``jobs.lua`` emits, so the
          event-side key and the diff-side key agree).
          The window reconciles by construction, and the id
          is remembered in ``_event_counted_ids`` so the diff
          can never also count it (see ``_diff_jobs``) — even
          if the job is still listed when the next collect
          walks it.

        Deliberately NOT counted queued at creation time from
        the action's verified job ids: a job created by an
        action and then cancelled or vanished between samples
        has no per-id outcome signal (the watcher reports
        completions only; cancels arrive as text with no job
        id), so creation-time queued counting would leave a
        queued count with no outcome and break the window.
        Counting queued only together with a known completion
        is what keeps queued = completed + cancelled +
        vanished. The residual, stated honestly: short-lived
        jobs that cancel or vanish between samples — with no
        completion event — are still invisible; only
        completions are recoverable this way.

        Without an accounting sink this is a no-op beyond the
        corroboration above (the detector behaves as before).
        Malformed events, non-int ids, and a completion with
        no usable type never raise and never event-count — a
        missing type cannot be keyed reliably, so the count
        is dropped rather than risk a mis-keyed double count.

        Counted completions flush to the Store in ONE transaction
        after the loop (``record_job_completions``), not one pair
        of commits per completion: a full watcher-log replay
        (9,102 distinct completions on the 2026-12-04 scratch
        retry) cost ~18,000 commits inside a single poller pass
        and stalled the daemon for 12+ minutes holding the daemon
        lock. A sink without the batch method falls back to the
        per-event pair. A failed flush remembers nothing, so the
        diff path may still see the jobs.
        """
        if events is None:
            return
        try:
            items = list(events)
        except TypeError:
            return
        # The counted completions accumulate here and flush once
        # after the loop (see the flush below).
        counted: Counter = Counter()
        to_remember: list[tuple[int, str]] = []
        seen_in_call: set[tuple[int, str]] = set()
        record_batch = None
        record_queued = record_outcome = None
        if self._accounting is not None:
            record_batch = getattr(
                self._accounting, "record_job_completions", None)
            if record_batch is None:
                # An old sink without the batch method (test doubles
                # included): fall back to the per-event pair.
                record_queued = getattr(
                    self._accounting, "record_job_queued", None)
                record_outcome = getattr(
                    self._accounting, "record_job_outcome", None)
        for event in items:
            if not isinstance(event, dict):
                continue
            if event.get("type") != "job_completed":
                continue
            data = event.get("data")
            if not isinstance(data, dict):
                continue
            jid = data.get("job_id")
            if not isinstance(jid, int) or isinstance(jid, bool):
                continue
            # Already event-counted under this type: a duplicate
            # drain (or a bus re-delivery) counts once. A
            # different type under the same id is a different
            # job (id reuse across forts) and falls through.
            key = self._event_type_key(data.get("job_type"))
            if key is None:
                # No usable type: corroborate only, never
                # event-count under a guessed key. The type is
                # None (wildcard): a typeless completion cannot
                # be attributed to one type, so it corroborates
                # like the untyped form.
                self._completed_ids[jid] = (None, self._poll_index)
                continue
            seen = self._event_counted_ids.get(jid)
            if seen is not None and seen[0] == key:
                continue
            if (jid, key) in seen_in_call:
                # Counted earlier in this same call: the batch has
                # not flushed yet, so _event_counted_ids cannot see
                # it — the local set is the in-call dedup.
                continue
            if self._prev is not None and jid in _jobs(self._prev):
                # Live at the last sample: corroborate only, with
                # the watcher's type — the diff matches it against
                # the vanishing job's own type.
                self._completed_ids[jid] = (key, self._poll_index)
                continue
            if self._prev is None:
                # Restart-baseline seeding (above): an unseeded
                # detector cannot distinguish the two, so it
                # corroborates only, exactly as before. A seeded
                # id or pair was already handled by the previous
                # run — corroborate only. A seeded-but-unlisted
                # completion is genuinely new and falls through
                # to the count below. With no accounting sink the
                # count cannot land, so corroborate exactly as
                # before.
                if not self._seeded or \
                        jid in self._known_live_ids or \
                        (jid, key) in self._known_completed_jobs:
                    self._completed_ids[jid] = (key, self._poll_index)
                    continue
                if self._accounting is None:
                    self._completed_ids[jid] = (key, self._poll_index)
                    continue
            if self._accounting is None:
                continue
            if record_batch is not None:
                counted[key] += 1
                seen_in_call.add((jid, key))
                to_remember.append((jid, key))
                continue
            if record_queued is None or record_outcome is None:
                continue
            try:
                record_queued(key)
                record_outcome(key, "completed")
            except Exception:  # noqa: BLE001 - accounting must
                # never kill the tick; a half-counted job is
                # left unremembered so the diff path may still
                # see it, exactly as the diff path degrades.
                continue
            self._event_counted_ids[jid] = (key, self._poll_index)
            if len(self._event_counted_ids) > self._EVENT_COUNTED_MAX:
                oldest = min(self._event_counted_ids,
                             key=lambda i: self._event_counted_ids[i][1])
                del self._event_counted_ids[oldest]
        if counted and record_batch is not None:
            try:
                record_batch(counted)
            except Exception:  # noqa: BLE001 - accounting must
                # never kill the tick; nothing counted means
                # nothing is remembered, so the diff path may
                # still see these jobs — the all-or-nothing
                # version of the per-event failure degrade.
                return
            for jid, key in to_remember:
                self._event_counted_ids[jid] = (key, self._poll_index)
            # One bulk trim, not one min-scan per id: a replay
            # batch can hold ~9,000 ids against a 10,000 cap, and
            # the per-id trim would re-scan the whole map for every
            # overflow. Same invariant as the per-event trim
            # (oldest poll index evicted first), applied once.
            if len(self._event_counted_ids) > self._EVENT_COUNTED_MAX:
                excess = (len(self._event_counted_ids)
                          - self._EVENT_COUNTED_MAX)
                oldest = sorted(
                    self._event_counted_ids,
                    key=lambda i: self._event_counted_ids[i][1],
                )[:excess]
                for jid in oldest:
                    del self._event_counted_ids[jid]

    @staticmethod
    def _event_type_key(job_type: Any) -> Optional[str]:
        """The accounting key for a watcher completion's type, or
        None when the type is missing or blank (unkeyable)."""
        if isinstance(job_type, str) and job_type.strip():
            return job_type.strip()
        return None

    def _is_event_counted(self, job_id: Any,
                          job: Any) -> bool:
        """True when this job record is one the watcher
        completion already counted event-side (same id, same
        type) — the diff must skip it in both directions."""
        if not isinstance(job_id, int) or isinstance(job_id, bool):
            return False
        seen = self._event_counted_ids.get(job_id)
        if seen is None:
            return False
        return seen[0] == _job_type_key(job)

    def _age_completed_ids(self) -> None:
        """Drop corroborations older than _COMPLETED_MAX_AGE polls:
        a completion whose job never vanishes is stale (a job id
        reused by a later, different job must not inherit it). The
        event-counted memory ages on the same bound: a completed
        job leaves the list within a poll or two of its completion
        (the drain runs before the collect in the same poll), so an
        entry older than 20 polls whose id is still listed can only
        be a REUSED id — a later, different job — and must not
        suppress its queued count or swallow its outcome
        (2026-12-05: id 13529 completed as PlantSeeds, then reused
        by a CustomReaction barrel)."""
        cutoff = self._poll_index - self._COMPLETED_MAX_AGE
        for jid in [k for k, (_, p) in self._completed_ids.items() if p <= cutoff]:
            del self._completed_ids[jid]
        for jid in [k for k, (_, p)
                    in self._event_counted_ids.items()
                    if p <= cutoff]:
            del self._event_counted_ids[jid]

    def _record_live_job_ids(self, state: dict[str, Any]) -> None:
        """Record this sample's live job ids in the accounting
        sink's first-seen table (``Store.job_ages``) — the seed
        the next daemon run judges pre-baseline completions
        against (see :meth:`note_watcher_completions`).

        Every detector sample records, not just planner-tick
        assembles: a job the diff counts queued in a poller-only
        collect must be in the seed, or its downtime completion
        would count queued a second time after a restart. Only
        when the jobs section is actually present as a list — a
        failed section leaves no ``jobs`` key (observe.collect),
        and recording an absent section would prune live ids the
        sink still holds. A malformed clock, a sink without the
        method, or any failure degrades to silence: accounting
        must never kill the tick.
        """
        if self._accounting is None:
            return
        jobs = state.get("jobs")
        if not isinstance(jobs, dict):
            return
        listing = jobs.get("list")
        if not isinstance(listing, list):
            return
        record = getattr(self._accounting, "job_ages", None)
        if record is None:
            return
        tick = absolute_tick_from_state(state)
        if tick is None:
            return
        try:
            record(tick, [j.get("id") for j in listing
                          if isinstance(j, dict)])
        except Exception:  # noqa: BLE001 - accounting must
            # never kill the tick.
            pass

    def _seed_accounting(self, state: dict[str, Any]) -> None:
        """Opening balance for the accounting window (M7): the
        jobs live at the baseline, counted as queued. The Store
        seeds only types with no row yet, so a daemon restart
        mid-window never double-counts the jobs still live.
        Silent bookkeeping — no events."""
        if self._accounting is None:
            return
        by_type: dict[str, int] = {}
        for j in _jobs(state).values():
            key = _job_type_key(j)
            by_type[key] = by_type.get(key, 0) + 1
        seed = getattr(self._accounting, "seed_job_accounting",
                       None)
        if seed is None:
            return
        for key, n in by_type.items():
            try:
                seed(key, n)
            except Exception:  # noqa: BLE001 - accounting must
                # never kill the tick; the line degrades to absent.
                pass

    def detect(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        """Diff ``state`` against the previous snapshot; return new
        events (without ``seq`` — the bus assigns it).

        The first call is the baseline: it returns ``new_arrival``
        events for the non-citizen units already present (wildlife,
        visitors, livestock) and nothing else — the agent has not seen
        those units yet, and the snapshot hides them behind counts.
        """
        tick, year = self._tick_year(state)
        self._poll_index += 1
        self._age_completed_ids()
        self._record_live_job_ids(state)
        if self._prev is None:
            self._prev = state
            self._baseline_reports(state)
            self._baseline_distress(state)
            self._baseline_stocks(state)
            self._baseline_mandates(state)
            self._seed_accounting(state)
            self._baseline_moods(state)
            return self._baseline_arrivals(state, tick, year)
        prev = self._prev
        self._prev = state
        events: list[dict[str, Any]] = []
        events.extend(self._diff_status(prev, state, tick, year))
        events.extend(self._diff_citizens(prev, state, tick, year))
        events.extend(self._diff_moods(prev, state, tick, year))
        events.extend(self._diff_industry_shortage(prev, state, tick, year))
        events.extend(self._diff_hostiles(prev, state, tick, year))
        events.extend(self._diff_arrivals(prev, state, tick, year))
        events.extend(self._diff_jobs(prev, state, tick, year))
        events.extend(self._diff_reports(prev, state, tick, year))
        events.extend(self._diff_stocks(state, tick, year))
        events.extend(self._diff_mandates(state, tick, year))
        events.extend(self._diff_justice(prev, state, tick, year))
        events.extend(self._diff_caravans(prev, state, tick, year))
        return events

    @property
    def known_arrival_ids(self) -> set[int]:
        """Unit ids seeded as already-announced arrivals (a copy)."""
        return set(self._known_arrivals)

    @property
    def fort_name(self) -> Optional[str]:
        """Loaded save dir this detector's state belongs to
        (None = unknown yet)."""
        return self._fort_name

    @property
    def known_live_job_ids(self) -> set[int]:
        """Job ids seeded as live at the previous run's last
        sample (a copy)."""
        return set(self._known_live_ids)

    @property
    def known_completed_jobs(self) -> set[tuple[int, str]]:
        """(job_id, job_type) pairs seeded as already published
        as completed (a copy)."""
        return set(self._known_completed_jobs)

    def note_fort(self, save_dir: Any) -> Optional[tuple[str, str]]:
        """Record the loaded save dir; reset on a fort change.

        Returns ``(old, new)`` when the fort changed to a
        DIFFERENT fort (see :func:`same_fort_save`), and the
        detector's per-fort state was reset — or None when
        nothing changed. A missing/malformed name carries no
        information and is ignored, never a reset: the game
        reports no save dir while loading, and a reload must
        not look like a fort change. The first sighting only
        sets the name (the daemon seeds this detector for that
        fort at construction, so there is nothing to reset).
        The caller (the poller) reports a returned change to
        the daemon — the Store-side reset lives there, not here.
        """
        if not isinstance(save_dir, str) or not save_dir:
            return None
        if self._fort_name is None:
            self._fort_name = save_dir
            return None
        if same_fort_save(self._fort_name, save_dir):
            return None
        old = self._fort_name
        self.reset_for_fort()
        self._fort_name = save_dir
        return (old, save_dir)

    def reset_for_fort(self) -> None:
        """Clear all per-fort state for a DIFFERENT fort.

        Job ids are not unique across forts (id 540 was an Eat
        job on S1 and a PrepareMeal job on S3), so the baseline,
        the counted ids, the job ages' seed, and every other
        diff memory belong to the old fort and would corrupt the
        new fort's accounting and events. The accounting sink
        itself is kept (the daemon wipes its tables through the
        fort-change callback); the fort name is NOT cleared here
        — :meth:`note_fort` sets it to the new fort right after
        the reset. Never raises: the poller calls this mid-poll.
        """
        self._prev = None
        self._completed_ids = {}
        self._event_counted_ids = {}
        self._known_live_ids = set()
        self._known_completed_jobs = set()
        # _seeded is KEPT, not cleared: the seeds are now empty,
        # and that empty seed is valid for the new fort — the
        # poller drains the old-fort tail BEFORE this reset in
        # the same poll, so every completion drained after it
        # belongs to the new fort and counts as genuinely new.
        self._known_arrivals = set()
        self._distress = {}
        self._distress_activations = {}
        self._wounds = {}
        self._seen_reports = set()
        self._stock_state = {"drink": "ok", "food": "ok"}
        self._stock_activations = {}
        self._seen_mandates = set()
        self._arrivals = []
        self._arrival_activations = {}
        self._poll_index = 0

    def reset_for_rewind(self, state: Any) -> None:
        """Clear the diff memory of the void timeline (R2-23).

        A same-fort reload to an older save rewinds the clock;
        diffing the rewound state against the future baseline
        invents events that never happened in this timeline
        (live 2026-12-12: 13 ``new_arrival`` rows for units
        present in the rewound save but absent from the future
        sample). The next :meth:`detect` is a fresh baseline:
        reports/distress/stocks/mandates/moods seed silently.

        Unlike :meth:`reset_for_fort` this is the SAME fort, so
        the activation counters are kept — counters keep dedup
        keys fresh. The restart seeds are NOT kept (LP-25):
        they were read from the bus journal / Store rows the
        rewind voids, and a seed has no tick, so the void
        span's arrivals/completions cannot be told from the
        ancestor timeline's. Keeping them would suppress a
        genuine arrival/completion in the rewound timeline
        whose unit/job the abandoned future already announced.
        The seeds are therefore re-based on the rewound state
        itself: ``_known_arrivals`` is exactly the non-citizen
        units present in it (so the baseline does not
        re-announce the fort's existing wildlife as newcomers,
        while a unit that arrives later — even one run A
        announced — announces), ``_known_live_ids`` is its
        live job ids, and ``_known_completed_jobs`` is empty
        (the drain offset persists across a rewind, so no
        replay needs the pair guard; a completion drained
        after the baseline counts on its own evidence).
        Completed / event-counted job ids are void: a
        completion in the abandoned timeline must not
        corroborate a vanishing job whose id the rewound
        timeline reuses. A malformed ``state`` degrades to
        empty seeds, never a raise: the poller calls this
        mid-poll.
        """
        present: dict = {}
        live_jobs: dict = {}
        if isinstance(state, dict):
            try:
                present = _other_units(state)
            except Exception:  # noqa: BLE001 - seeding is advisory
                present = {}
            try:
                live_jobs = _jobs(state)
            except Exception:  # noqa: BLE001 - seeding is advisory
                live_jobs = {}
        self._known_arrivals = {
            uid for uid in present if type(uid) is int}
        self._known_live_ids = {
            jid for jid in live_jobs if type(jid) is int}
        self._known_completed_jobs = set()
        self._prev = None
        self._completed_ids = {}
        self._event_counted_ids = {}
        self._distress = {}
        self._wounds = {}
        self._seen_reports = set()
        self._prev_moods = []
        self._mood_started = {}
        self._stock_state = {"drink": "ok", "food": "ok"}
        self._seen_mandates = set()
        self._arrivals = []

    @property
    def arrivals(self) -> list[dict[str, Any]]:
        """Arrival records in emission order (see __init__).

        The attention section reads this: it is the detector's own
        memory of which non-citizen units the agent has been told
        about, and when — so an arrival is never silently dropped
        between the event stream and the per-tick snapshot.
        """
        return list(self._arrivals)

    def note_pause(self, paused: bool) -> Optional[dict[str, Any]]:
        """Record a pause-flag change observed without a full collect.

        The poller reads the pause flag (a single RFR GetPauseState
        call, safe while running) and reports it here, so pause
        toggles are still detected while the full collect is skipped
        (read safety, design §8). Updates the baseline's paused flag
        in place, so the next full detect() diffs from the true value
        instead of re-firing or missing the return transition.
        Returns the pause event, or None when nothing changed or
        there is no baseline yet.
        """
        if self._prev is None:
            return None
        prev_status = self._prev.get("status")
        if not isinstance(prev_status, dict):
            prev_status = {}
        if prev_status.get("paused") == paused:
            return None
        # Keep the baseline current (in place: _prev is the last
        # collected state, shared with the poller's last_state, so
        # the poll interval picker also sees the true pause state).
        # A malformed status is replaced, not written into.
        if not isinstance(self._prev.get("status"), dict):
            self._prev["status"] = {}
        self._prev["status"]["paused"] = paused
        return make_event("pause", "notice", {"paused": paused})

    # -- baselines ------------------------------------------------------
    def _baseline_reports(self, state: dict[str, Any]) -> None:
        reports = state.get("reports")
        if not isinstance(reports, dict):
            return
        for key in ("announcements", "reports"):
            entries = reports.get(key)
            if not isinstance(entries, list):
                continue
            for e in entries:
                if isinstance(e, dict):
                    self._seen_reports.add(_report_key(e))

    def _baseline_distress(self, state: dict[str, Any]) -> None:
        for uid, c in _citizens(state).items():
            kinds = _distress_for(c)
            if kinds:
                self._distress[uid] = {k: v["severity"]
                                       for k, v in kinds.items()}
            self._wounds[uid] = _coerced_int(c.get("wound_count"))

    def _baseline_stocks(self, state: dict[str, Any]) -> None:
        stocks = state.get("stocks")
        if isinstance(stocks, dict):
            self._stock_state = self._stock_levels(stocks)

    def _baseline_mandates(self, state: dict[str, Any]) -> None:
        mandates = state.get("mandates")
        if not isinstance(mandates, list):
            return
        for m in mandates:
            if isinstance(m, dict):
                self._seen_mandates.add(self._mandate_key(m))

    @property
    def mood_started(self) -> dict[int, Optional[int]]:
        """Unit id -> tick its strange mood started (None when the
        mood was already active at the baseline). The attention
        section reads this for the insanity-clock line."""
        return dict(self._mood_started)

    def _baseline_moods(self, state: dict[str, Any]) -> None:
        # A mood already active at the baseline fires no event (the
        # baseline fires nothing but arrivals) — but it is recorded,
        # with an unknown start tick, so a later end still clears
        # it and attention still shows it.
        from . import moods as _moods
        units = state.get("units")
        citizens = units.get("citizens") \
            if isinstance(units, dict) else []
        citizens = citizens or []
        # Malformed citizens degrade to "no moods at baseline",
        # never a failed poll: detect_moods validates and raises
        # ValueError on a bad entry.
        try:
            self._prev_moods = _moods.detect_moods(citizens)
        except ValueError:
            self._prev_moods = []
        for mood in self._prev_moods:
            uid = mood.get("dwarf_id")
            if isinstance(uid, int):
                self._mood_started[uid] = None

    def _diff_moods(self, prev, state, tick, year):
        """R2-17: a strange mood starting fires a ``strange_mood``
        event (warning) — the way a siege or a breaking dwarf
        surfaces. Edge-triggered: a persisting mood does not
        re-fire. The mood-start tick is recorded for attention's
        insanity-clock line; a mood that ends drops out of the
        record. Mood announcements also arrive as report text
        ("taken by a fey mood") — those stay generic report events;
        this diff is the mood signal, not a reports rebuild.
        """
        from . import moods as _moods
        units = state.get("units")
        citizens = units.get("citizens") \
            if isinstance(units, dict) else []
        citizens = citizens or []
        # Malformed citizens degrade to no mood event this tick,
        # never a failed poll (see _baseline_moods). _prev_moods
        # is left untouched so a later good tick can still fire
        # the start event.
        try:
            curr = _moods.detect_moods(citizens)
        except ValueError:
            return []
        prev_moods = self._prev_moods
        self._prev_moods = curr
        curr_ids = {m.get("dwarf_id") for m in curr}
        for mood in curr:
            uid = mood.get("dwarf_id")
            if isinstance(uid, int) and uid not in self._mood_started \
                    and isinstance(tick, int):
                self._mood_started[uid] = tick
        for uid in [u for u in self._mood_started
                    if u not in curr_ids]:
            del self._mood_started[uid]
        event = _moods.mood_event(prev_moods, curr, tick=tick)
        if event is None:
            return []
        uid = event.get("dwarf_id")
        act_n = 0
        if isinstance(uid, int):
            act_n = self._mood_activations.get(uid, 0) + 1
            self._mood_activations[uid] = act_n
        data = {"dwarf_id": event.get("dwarf_id"),
                "dwarf_name": event.get("dwarf_name"),
                "mood_type": event.get("mood_type"),
                "stage": event.get("stage")}
        if event.get("note"):
            data["note"] = event["note"]
        return [make_event(
            "strange_mood", "warning", data,
            tick=tick, year=year,
            dedup_key=f"strange_mood:{uid}:{act_n}")]

    def _diff_industry_shortage(self, prev, state, tick, year):
        """R2-20: a running chain's input hitting zero fires an
        ``industry_shortage`` event (warning). Edge-triggered via
        industries.industry_event (prev vs curr chain_status): a
        chain that was already short fires nothing, and a chain
        that recovers and goes short again re-fires with a fresh
        dedup key (the activation counter). The baseline at fort
        load fires nothing — this diff only runs when a previous
        snapshot exists.
        """
        from . import industries as _industries
        try:
            prev_status = _industries.chain_status(prev)
            curr_status = _industries.chain_status(state)
        except Exception:
            return []
        event = _industries.industry_event(
            prev_status, curr_status, tick=tick)
        if event is None:
            return []
        chain = event.get("chain")
        input_name = event.get("input")
        key = f"{chain}:{input_name}"
        act_n = self._industry_activations.get(key, 0) + 1
        self._industry_activations[key] = act_n
        data = {"chain": chain, "input": input_name}
        return [make_event(
            "industry_shortage", "warning", data,
            tick=tick, year=year,
            dedup_key=f"industry_shortage:{key}:{act_n}")]

    # -- arrivals (wildlife / visitors / livestock) ---------------------
    # The gap that hid the troll (2026-11-26): the watcher drops
    # non-hostile UNIT_NEW_ACTIVE, and the poll diff only covered
    # citizens (citizen_new) and hostiles (threat). A visitor in the
    # caverns fired nothing anywhere and was found only by pulling
    # /v1/units. These two methods close it: the baseline surfaces
    # what is already here, the diff surfaces what arrives.

    @staticmethod
    def _arrival_severity(rec: dict[str, Any]) -> str:
        kind = rec.get("kind")
        if kind == "visitor":
            # A stranger on the map is always worth a look — even a
            # harmless one, and especially one in the caverns.
            return "warning"
        if kind == "wildlife":
            dist = rec.get("dist_nearest_citizen")
            # Bool is not an int: a True distance is malformed,
            # not 1 tile away.
            if type(dist) is int and dist <= 15:
                return "warning"
            return "info"
        return "info"  # livestock: a birth, good news

    def _make_arrival(self, rec: dict[str, Any], tick, year,
                      at_baseline: bool) -> dict[str, Any]:
        uid = rec.get("id")
        n = self._arrival_activations.get(uid, 0) + 1
        self._arrival_activations[uid] = n
        data: dict[str, Any] = {
            "unit_id": uid, "name": rec.get("name"),
            "race": rec.get("race"), "kind": rec.get("kind"),
            "role": rec.get("role"), "pos": rec.get("pos"),
            "at_baseline": at_baseline,
        }
        dist = rec.get("dist_nearest_citizen")
        if type(dist) is int:
            data["dist_nearest_citizen"] = dist
        event = make_event(
            "new_arrival", self._arrival_severity(rec), data,
            tick=tick, year=year,
            dedup_key=f"new_arrival:{uid}:{n}")
        self._arrivals.append({"tick": tick, "year": year,
                               "data": data,
                               "at_baseline": at_baseline})
        self._arrivals = self._arrivals[-100:]
        return event

    def _baseline_arrivals(self, state: dict[str, Any], tick,
                           year) -> list[dict[str, Any]]:
        # LP-12: a unit a previous run already announced is known,
        # not new — the baseline surfaces only units nobody has
        # told the agent about yet.
        return [self._make_arrival(rec, tick, year, True)
                for rec in _other_units(state).values()
                if rec.get("id") not in self._known_arrivals]

    def _diff_arrivals(self, prev, state, tick, year):
        events: list[dict[str, Any]] = []
        po, co = _other_units(prev), _other_units(state)
        for uid, rec in co.items():
            # LP-12: same as the baseline — a seeded id was already
            # announced by a previous run, even if it was absent
            # from this run's baseline snapshot and only shows up
            # now (off-map at restart, back later).
            if uid not in po and uid not in self._known_arrivals:
                events.append(
                    self._make_arrival(rec, tick, year, False))
        return events

    def _diff_caravans(self, prev, state, tick, year):
        """R2-5: caravan arrival/departure from the ``caravans``
        section (observe.collect, trade_screen.describe_caravan).

        A caravan whose state becomes ``at_depot`` (and was not
        ``at_depot`` on the previous collect) fires a ``caravan``
        event — the existing caravan briefing in briefings.py
        attaches to it. A caravan whose state becomes ``leaving``
        fires a ``caravan_departed`` note. Edge-triggered: a
        caravan that stays at the depot does not re-fire. A
        section that is absent (not collected) fires nothing.
        """
        def _by_id(s):
            caravans = s.get("caravans")
            if not isinstance(caravans, dict):
                return {}
            lst = caravans.get("list")
            if not isinstance(lst, list):
                return {}
            out = {}
            for car in lst:
                if isinstance(car, dict) and type(car.get("id")) is int:
                    out[car["id"]] = car
            return out

        prev_cars = _by_id(prev)
        cur_cars = _by_id(state)
        events: list[dict[str, Any]] = []
        for cid, car in cur_cars.items():
            prev_state = (prev_cars.get(cid) or {}).get("state")
            if car.get("state") == "at_depot" and \
                    prev_state != "at_depot":
                events.append(make_event(
                    "caravan", "notice",
                    {"caravan": car,
                     "summary": car.get("summary")},
                    tick=tick, year=year,
                    dedup_key=f"caravan-{cid}-at_depot"))
            elif car.get("state") == "leaving" and \
                    prev_state != "leaving":
                events.append(make_event(
                    "caravan_departed", "notice",
                    {"caravan": car,
                     "summary": car.get("summary")},
                    tick=tick, year=year,
                    dedup_key=f"caravan-{cid}-leaving"))
        return events

    # -- status ---------------------------------------------------------
    def _diff_status(self, prev, state, tick, year):
        events: list[dict[str, Any]] = []
        ps = prev.get("status")
        cs = state.get("status")
        if not isinstance(ps, dict):
            ps = {}
        if not isinstance(cs, dict):
            cs = {}
        if not cs:
            return events
        if ps.get("paused") != cs.get("paused") and ps:
            events.append(make_event(
                "pause", "notice", {"paused": cs.get("paused")},
                tick=tick, year=year))
        if ps.get("focus") != cs.get("focus") and ps:
            events.append(make_event(
                "mode", "info",
                {"viewscreen": cs.get("focus"),
                 "game_mode": cs.get("gametype")},
                tick=tick, year=year))
        if ps and ps.get("year") != cs.get("year"):
            events.append(make_event(
                "year", "info", {"year": cs.get("year")},
                tick=tick, year=year,
                dedup_key=f"year:{cs.get('year')}"))
        if ps and ps.get("season_index") != cs.get("season_index"):
            events.append(make_event(
                "season_change", "info",
                {"season": cs.get("season"),
                 "season_index": cs.get("season_index")},
                tick=tick, year=year,
                dedup_key=f"season:{cs.get('year')}:{cs.get('season_index')}"))
        return events

    # -- citizens / distress --------------------------------------------
    def _diff_citizens(self, prev, state, tick, year):
        events: list[dict[str, Any]] = []
        pc, cc = _citizens(prev), _citizens(state)
        if not cc and not pc:
            return events
        for uid, c in cc.items():
            if uid not in pc:
                events.append(make_event(
                    "citizen_new", "info",
                    {"unit_id": uid, "name": c.get("name"),
                     "pos": c.get("pos"),
                     "profession": c.get("profession")},
                    tick=tick, year=year,
                    dedup_key=f"citizen_new:{uid}"))
        for uid, c in pc.items():
            if uid not in cc:
                events.append(make_event(
                    "citizen_gone", "notice",
                    {"unit_id": uid, "name": c.get("name"),
                     "pos": c.get("pos")},
                    tick=tick, year=year,
                    dedup_key=f"citizen_gone:{uid}"))
        # Distress: edge-triggered per kind, re-fire on severity rise
        # or wound-count change.
        for uid, c in cc.items():
            kinds = _distress_for(c)
            active = self._distress.setdefault(uid, {})
            for kind, info in kinds.items():
                prev_sev = active.get(kind)
                wounds_now = _coerced_int(c.get("wound_count"))
                wounds_changed = (
                    kind == "wounded"
                    and self._wounds.get(uid) != wounds_now)
                if prev_sev is None or prev_sev != info["severity"] \
                        or wounds_changed:
                    act_n = self._distress_activations.get((uid, kind), 0)
                    if prev_sev is None or wounds_changed:
                        act_n += 1
                        self._distress_activations[(uid, kind)] = act_n
                    events.append(make_event(
                        "dwarf_distress", info["severity"],
                        {"unit_id": uid, "name": c.get("name"),
                         "kind": kind, "detail": info["detail"]},
                        tick=tick, year=year,
                        dedup_key=f"distress:{uid}:{kind}:"
                        f"{info['severity']}:{act_n}"))
                active[kind] = info["severity"]
            for kind in [k for k in active if k not in kinds]:
                del active[kind]
            self._wounds[uid] = _coerced_int(c.get("wound_count"))
        for uid in [u for u in self._distress if u not in cc]:
            del self._distress[uid]
        return events

    # -- hostiles ---------------------------------------------------------
    def _diff_hostiles(self, prev, state, tick, year):
        events: list[dict[str, Any]] = []
        ph, ch = _hostiles(prev), _hostiles(state)
        for uid, h in ch.items():
            if uid not in ph:
                events.append(make_event(
                    "threat", "critical",
                    {"unit_id": uid, "name": h.get("name"),
                     "race": h.get("race"), "pos": h.get("pos")},
                    tick=tick, year=year,
                    dedup_key=f"threat:{uid}"))
        return events

    # -- jobs / orders ----------------------------------------------------
    def _diff_jobs(self, prev, state, tick, year):
        events: list[dict[str, Any]] = []
        pj, cj = _jobs(prev), _jobs(state)
        cancels = self._new_cancels(state)
        # M7 accounting: appearances are queued (the window's
        # opening side); disappearances are outcomes. The sink is
        # optional — without it the detector behaves as before
        # except for the event shape below.
        if self._accounting is not None:
            record_queued = getattr(self._accounting,
                                    "record_job_queued", None)
            record_outcome = getattr(self._accounting,
                                     "record_job_outcome", None)
        else:
            record_queued = None
            record_outcome = None
        for uid, j in cj.items():
            if uid not in pj and record_queued is not None \
                    and not self._is_event_counted(uid, j):
                # An event-counted job (its watcher completion
                # already counted queued + completed) must not
                # count queued again if it is still listed when
                # a sample walks it — the race where the
                # completion fired before the list dropped it.
                try:
                    record_queued(_job_type_key(j))
                except Exception:  # noqa: BLE001 - accounting
                    # must never kill the tick.
                    pass
        # A vanished job is a completion ONLY when the watcher
        # already corroborated it (note_completed) — the poll diff
        # alone cannot tell a completion from a silent vanishing,
        # and the old code labelled every vanishing a completion
        # (2026-12-02 23:50–23:54 UTC: Still #5 brew x31 +
        # Carpenters make_barrel x1 → 0 jobs, drink 32 → 52, no
        # cancel text — the "completed" bucket was inflated and
        # the vanishing invisible). The honest bucket for an
        # uncorroborated vanishing is "vanished", never
        # "completed".
        vanished_by_type: dict[str, int] = {}
        for uid, j in pj.items():
            if uid in cj:
                continue
            if self._is_event_counted(uid, j):
                # Already counted event-side (queued +
                # completed at the watcher drain): this
                # vanishing is the same job leaving the list,
                # not a second outcome. Consume the memory.
                del self._event_counted_ids[uid]
                continue
            key = _job_type_key(j)
            entry = self._completed_ids.get(uid)
            if entry is not None:
                # Watcher-corroborated: the eventful JOB_COMPLETED
                # already fired for this id (its job_completed
                # event is the authoritative signal) — but only
                # when the corroboration is for the SAME job. The
                # entry carries the completing job's type (or None
                # for an untyped corroboration, which is a
                # wildcard); a typed entry for a different type
                # is a stale completion for an id this job reused
                # (a reload re-bases the id counter), so it must
                # NOT corroborate — drop it and fall through to
                # cancels/vanished below. Strict on "?": a
                # missing/blank job type never matches a typed
                # corroboration. This check runs BEFORE the
                # name-matched cancels check below: an unrelated
                # cancel report in the same batch must not
                # mislabel a corroborated completion as cancelled
                # (2026-12-04 PrepareMeal windows:
                # watcher completions 99/145 vs accounting
                # completed +63/+100, ZERO "Prepare Meal"
                # cancel reports).
                stored_type, _poll = entry
                if stored_type is None or stored_type == key:
                    del self._completed_ids[uid]
                    if record_outcome is not None:
                        try:
                            record_outcome(key, "completed")
                        except Exception:  # noqa: BLE001
                            pass
                    continue
                del self._completed_ids[uid]
            if cancels and any(
                    _cancel_names_job(text, _job_cancel_names(j))
                    for text in cancels):
                # A cancellation in this batch NAMES this job:
                # the disappearance was a cancellation (the
                # job_cancelled event from _diff_reports carries
                # the text). Name-matched, not timing-only — the
                # old batch-wide heuristic counted every
                # uncorroborated vanishing cancelled whenever ANY
                # cancel arrived in the batch, so one dwarf's
                # Drink cancel relabelled a whole brew window.
                # Only uncorroborated vanishings reach here.
                if record_outcome is not None:
                    try:
                        record_outcome(key, "cancelled")
                    except Exception:  # noqa: BLE001
                        pass
                continue
            if record_outcome is not None:
                try:
                    record_outcome(key, "vanished")
                except Exception:  # noqa: BLE001
                    pass
            vanished_by_type[key] = vanished_by_type.get(key, 0) + 1
        # One aggregated job_vanished event per type per batch
        # (not one per job — a 232-job designate clearing at once
        # must not flood the bus ring or the Events section). No
        # dedup key: the aggregation already bounds it to one per
        # type per batch, and a vanishing cannot re-fire (the job
        # is gone from the previous set).
        for key, count in vanished_by_type.items():
            events.append(make_event(
                "job_vanished", "info",
                {"job_type": key, "count": count},
                tick=tick, year=year))
        po, co = _orders(prev), _orders(state)
        for oid, o in po.items():
            if oid not in co:
                left = o.get("amount_left")
                if isinstance(left, int) and not isinstance(left, bool) \
                        and left > 0:
                    # Removed with work remaining — not a
                    # completion. An explicit manager_order_remove
                    # by the harness lands here too (2026-11-27,
                    # external review Table 6 row 2).
                    events.append(make_event(
                        "order_removed", "notice",
                        {"manager_order_id": oid,
                         "job_type": o.get("job_type_name")
                         or o.get("job_type"),
                         "amount_left": left,
                         "amount_total": o.get("amount_total")},
                        tick=tick, year=year,
                        dedup_key=f"order_removed:{oid}"))
                    continue
                events.append(make_event(
                    "job_completed", "info",
                    {"manager_order_id": oid,
                     "job_type": o.get("job_type_name") or o.get("job_type"),
                     "amount_total": o.get("amount_total")},
                    tick=tick, year=year,
                    dedup_key=f"job_completed:order:{oid}"))
        return events

    def _new_cancels(self, state: dict[str, Any]) -> list[str]:
        # The cancellation texts that arrived in this batch — the
        # reports _diff_jobs may attribute to vanished jobs. Only
        # cancels among reports NOT already seen count: the tail
        # holds the last 20 reports, so a lingering 'X cancels Y'
        # used to suppress every job_completed each poll until it
        # scrolled out — and a cancel that scrolled out yielded a
        # false completion (2026-11-27, external review H9).
        # _diff_reports runs after _diff_jobs, so _seen_reports
        # holds exactly the previous polls' reports: a cancel is
        # "new" here iff it arrived in this batch.
        #
        # The classifier is the same one _diff_reports uses, so
        # the event feed and the accounting agree on what counts
        # as a cancellation: the game's CANCEL_JOB type when the
        # type is present — the text need not say "cancels" —
        # and the substring when it is not (old collects,
        # malformed rows). _diff_jobs then name-matches each
        # text against the vanished job (see _job_cancel_names):
        # timing alone never attributes a cancel to a job.
        #
        # No time comparison is made here, so the year-boundary
        # wrap cannot bite: a report is ordered by its
        # (year, time) pair only through _report_key, which keys
        # on both, and a year-243 cancel with a high within-year
        # time is simply a new report in a year-244 batch — it
        # attributes only to the job it names, never by being
        # "after" a boundary.
        reports = state.get("reports")
        if not isinstance(reports, dict):
            return []
        found: list[str] = []
        for key in ("announcements", "reports"):
            entries = reports.get(key)
            if not isinstance(entries, list):
                continue
            for e in entries:
                if not isinstance(e, dict):
                    continue
                if _report_key(e) in self._seen_reports:
                    continue
                # A cancellation is the game's CANCEL_JOB type when
                # the type is present — the text need not say
                # "cancels" — and the substring when it is not
                # (old collects, malformed rows).
                if _announcement_type(e) == "CANCEL_JOB":
                    found.append(str(e.get("text") or ""))
                elif "cancels" in str(e.get("text") or "").lower():
                    found.append(str(e.get("text") or ""))
        return found

    # -- reports ----------------------------------------------------------
    def _diff_reports(self, prev, state, tick, year):
        events: list[dict[str, Any]] = []
        reports = state.get("reports")
        if not isinstance(reports, dict):
            return events
        for key in ("announcements", "reports"):
            entries = reports.get(key)
            if not isinstance(entries, list):
                continue
            for e in entries:
                if not isinstance(e, dict):
                    continue
                rk = _report_key(e)
                if rk in self._seen_reports:
                    continue
                self._seen_reports.add(rk)
                text = str(e.get("text") or "")
                atype = _announcement_type(e)
                data: dict[str, Any] = {
                    "text": text, "pos": e.get("pos"),
                    "announcement": key == "announcements"}
                if atype is not None:
                    data["announcement_type"] = atype
                # A cancellation is the game's CANCEL_JOB type when
                # the type is present — the text need not say
                # "cancels" — and the substring when it is not
                # (old collects, malformed rows).
                if atype == "CANCEL_JOB" or "cancels" in text.lower():
                    events.append(make_event(
                        "job_cancelled", "warning", data,
                        tick=tick, year=year,
                        dedup_key=f"report:{rk}"))
                else:
                    events.append(make_event(
                        "report", "notice", data,
                        tick=tick, year=year,
                        dedup_key=f"report:{rk}"))
                # R2-16: a crime-witness announcement is the early
                # warning for theft — there is NO generic CRIME
                # announcement type, so murder / vandalism /
                # disorderly conduct witnessing has no announcement
                # of its own and only the crimes.all diff catches
                # those. The witness types (live-verified 330-333)
                # feed the same crime event, flagged early-warning.
                if atype in _CRIME_WITNESS_TYPES:
                    events.append(make_event(
                        "crime", "warning",
                        {"text": text, "pos": e.get("pos"),
                         "announcement_type": atype,
                         "early_warning": True},
                        tick=tick, year=year,
                        dedup_key=f"crime_witness:{rk}"))
        return events

    # -- stocks -----------------------------------------------------------
    @staticmethod
    def _stock_levels(stocks: dict[str, Any],
                      items: Any = None) -> dict[str, str]:
        # VG-17: the food level is the eat-now number (edible raw +
        # prepared meals), not the legacy food total — a fort on
        # 300 inedible plants is starving, a fort on 329 fruit is
        # not. items is the state's items section (for the meals);
        # callers without it get edible_raw alone, and a collect
        # predating edible_raw falls back to food_units (see
        # materials.eat_now_units).
        #
        # Per-value coercion: a stock whose units cannot be coerced
        # to a real int (str / float / bool / None — bool is not an
        # int, and the old ``or 0`` default turned a malformed food
        # reading into an invented critical shortage) reads as
        # "unknown", not "ok" and not "critical". _diff_stocks skips
        # an unknown kind entirely — no event, no state update — so
        # the last known-good level survives until a good reading
        # arrives, and the neighbouring kind still updates.
        from .materials import eat_now_units
        drink = stocks.get("drink_units")
        drink = drink if type(drink) is int else None
        food = eat_now_units(stocks, items)
        food = food if type(food) is int else None

        def _level(units: Optional[int], warn: int,
                   crit: int) -> str:
            if units is None:
                return "unknown"
            return ("critical" if units <= crit
                    else "warning" if units <= warn else "ok")

        return {
            "drink": _level(drink, DRINK_LOW_WARN, DRINK_LOW_CRITICAL),
            "food": _level(food, FOOD_LOW_WARN, FOOD_LOW_CRITICAL),
        }

    def _diff_stocks(self, state, tick, year):
        events: list[dict[str, Any]] = []
        stocks = state.get("stocks")
        if not isinstance(stocks, dict):
            return events
        from .materials import eat_now_units
        levels = self._stock_levels(stocks, state.get("items"))
        for kind, level in levels.items():
            if level == "unknown":
                # Malformed reading for this kind only: keep the
                # last known-good level (do not invent a shortage
                # and do not clear a real one); the other kind
                # still diffs below.
                continue
            prev_level = self._stock_state.get(kind, "ok")
            if level != "ok" and level != prev_level:
                if kind == "drink":
                    # Coerced, not raw: level != "unknown" means
                    # the coercion in _stock_levels succeeded.
                    units = _coerced_int(stocks.get("drink_units"))
                else:
                    # VG-17: the event carries the eat-now number,
                    # matching the level above.
                    units = eat_now_units(stocks, state.get("items"))
                act_n = self._stock_activations.get(kind, 0) + 1
                self._stock_activations[kind] = act_n
                events.append(make_event(
                    "stock_low",
                    "critical" if level == "critical" else "warning",
                    {"kind": kind, "units": units,
                     "threshold": (DRINK_LOW_WARN if kind == "drink"
                                   else FOOD_LOW_WARN)},
                    tick=tick, year=year,
                    dedup_key=f"stock_low:{kind}:{level}:{act_n}"))
            self._stock_state[kind] = level
        return events

    # -- mandates ---------------------------------------------------------
    @staticmethod
    def _mandate_key(mandate: dict[str, Any]) -> str:
        # Shared stable identity (justice.mandate_key): the live
        # mandate has no id and its timeout_counter ticks every
        # poll, so a whole-record key re-fired the mandate event
        # on every collect (live shape 2026-12-12, r2-16-rest).
        from . import justice as _justice
        return _justice.mandate_key(mandate)

    def _diff_mandates(self, state, tick, year):
        events: list[dict[str, Any]] = []
        mandates = state.get("mandates")
        if not isinstance(mandates, list):
            return events
        for m in mandates:
            if not isinstance(m, dict):
                continue
            key = self._mandate_key(m)
            if key in self._seen_mandates:
                continue
            self._seen_mandates.add(key)
            events.append(make_event(
                "mandate", "warning",
                {"mandate": {k: v for k, v in m.items()
                             if k != "id"},
                 "mandate_id": m.get("id")},
                tick=tick, year=year,
                dedup_key=key))
        return events

    # -- justice ----------------------------------------------------------
    def _diff_justice(self, prev, state, tick, year):
        """R2-16: a new crime, a new active punishment, or a mandate
        crossing into its final stretch fires a ``crime`` /
        ``punishment`` / ``mandate_expiring`` event (warning).
        Edge-triggered via justice.justice_event on the prev/curr
        states: a crime already present at the baseline fires
        nothing, and a persisting crime / punishment / expiring
        mandate does not re-fire. A malformed justice section
        degrades to no events, never a failed poll."""
        from . import justice as _justice
        try:
            records = _justice.justice_event(prev, state, tick=tick)
        except Exception:  # noqa: BLE001 - advisory, never kill poll
            return []
        events: list[dict[str, Any]] = []
        for record in records:
            kind = record.get("kind")
            data = {k: v for k, v in record.items()
                    if k not in ("kind", "tick")}
            if kind == "crime":
                key = f"crime:{record.get('id')}"
            elif kind == "punishment":
                key = ("punishment:"
                       f"{record.get('criminal')}:"
                       f"{record.get('officer')}:"
                       f"{record.get('hammer_strikes')}:"
                       f"{record.get('prison_counter')}")
            elif kind == "mandate_expiring":
                key = f"mandate_expiring:{record.get('key')}"
            else:
                continue
            events.append(make_event(
                kind, "warning", data,
                tick=tick, year=year, dedup_key=key))
        return events


# ----------------------------------------------------------------------
# Event bus
# ----------------------------------------------------------------------

class EventBus:
    """In-process pub/sub with ordering, dedup, replay, and an
    optional JSONL journal (one event per line) so replay survives a
    daemon restart.

    Subscribers receive events in ``seq`` order. :meth:`publish`
    assigns the monotonic ``seq``/``id``. Events carrying a
    ``dedup_key`` already seen among the events still in the ring are
    dropped (the safety net for the same underlying change arriving
    from both eventful and poll-diff); keys leave the seen set when
    their event leaves the ring, so a genuinely new occurrence with
    the same key can fire again after the ring turns over. Watcher
    (eventful) events additionally carry a durable identity
    (:func:`watcher_event_identity`) remembered for the whole
    journal, not just the ring: an offset-lost drain replays the
    entire watch log, and identical historical records must never
    republish as current events (event-replay contamination).
    Detectors that re-fire a condition (distress, stock levels) also mint a
    fresh key per activation, so they are never blocked by an earlier
    firing still in the ring.
    """

    def __init__(self, maxlen: int = 1000,
                 journal_path: Optional[Path | str] = None) -> None:
        self.maxlen = maxlen
        self.journal_path = Path(journal_path) if journal_path else None
        self._lock = threading.Lock()
        self._ring: deque[dict[str, Any]] = deque()
        self._key_counts: dict[str, int] = {}
        # Durable watcher identities (see watcher_event_identity):
        # every eventful occurrence this journal has ever accepted,
        # rebuilt from the journal at load and after a rewind void.
        self._watcher_identities: set[tuple] = set()
        self._subscribers: list[Callable[[dict[str, Any]], None]] = []
        self._seq = 0
        if self.journal_path is not None:
            self._load_journal()

    def _load_journal(self) -> None:
        assert self.journal_path is not None
        if not self.journal_path.exists():
            return
        try:
            lines = self.journal_path.read_text().splitlines()
        except OSError:
            return
        for line in lines:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict) or "seq" not in event:
                continue
            identity = watcher_event_identity(event)
            if identity is not None:
                self._watcher_identities.add(identity)
            self._ring.append(event)
            while len(self._ring) > self.maxlen:
                self._ring.popleft()
            self._seq = max(self._seq, int(event["seq"]))
        for event in self._ring:
            if event.get("dedup_key"):
                key = event["dedup_key"]
                self._key_counts[key] = self._key_counts.get(key, 0) + 1

    def publish(self, event: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Assign ``seq``/``id`` and deliver. Returns the stamped event,
        or ``None`` when it was a duplicate (``dedup_key`` already
        seen). Never raises for a subscriber failure."""
        key = event.get("dedup_key")
        identity = watcher_event_identity(event)
        with self._lock:
            if identity is not None \
                    and identity in self._watcher_identities:
                return None
            if key is not None and key in self._key_counts:
                return None
            if identity is not None:
                self._watcher_identities.add(identity)
            self._seq += 1
            stamped = dict(event)
            stamped["seq"] = self._seq
            stamped["id"] = f"evt-{self._seq}"
            if key is not None:
                self._key_counts[key] = self._key_counts.get(key, 0) + 1
            self._ring.append(stamped)
            while len(self._ring) > self.maxlen:
                evicted = self._ring.popleft()
                ekey = evicted.get("dedup_key")
                if ekey is not None:
                    remaining = self._key_counts.get(ekey, 1) - 1
                    if remaining <= 0:
                        self._key_counts.pop(ekey, None)
                    else:
                        self._key_counts[ekey] = remaining
            subscribers = list(self._subscribers)
            # The journal append rides the same lock (LP-25):
            # seq assignment, ring and file must move together,
            # or two publishers can append out of seq order and
            # a rewind void's atomic rewrite can replace the
            # file under a concurrent append, losing the row.
            if self.journal_path is not None:
                try:
                    with open(self.journal_path, "a") as fh:
                        fh.write(json.dumps(stamped) + "\n")
                except OSError:
                    pass
        for fn in subscribers:
            try:
                fn(stamped)
            except Exception:  # noqa: BLE001 - one bad subscriber
                # must not break delivery to the rest.
                import traceback
                traceback.print_exc()
        return stamped

    def has_future_in_ring(self, absolute_tick: int) -> bool:
        """True when the ring holds an event dated past
        ``absolute_tick`` (LP-25 residue check — cheap, in
        memory; the journal file itself is scanned by
        :meth:`void_after`). A malformed tick raises."""
        tick = _require_void_tick(absolute_tick)
        with self._lock:
            return any(
                (dated := event_absolute_tick(event)) is not None
                and dated > tick for event in self._ring)

    def void_after(self, absolute_tick: int,
                   marker_tick: Optional[int] = None,
                   marker_year: Optional[int] = None) -> int:
        """Void bus residue past ``absolute_tick`` (LP-25):
        the journal file (:func:`void_bus_journal`) and the
        in-memory ring/dedup keys together, under the bus
        lock so no publish can interleave. Returns the number
        of journal rows removed (ring-only removals — rows
        already evicted from the file's tail window — are not
        double-counted; without a journal the ring count is
        returned).

        Dedup keys of voided rows leave the seen set, so a
        genuine event in the rewound timeline whose key run A
        already used (``unit_death:{uid}`` above all) can
        publish again. ``_seq`` never goes backward: the
        ``timeline_void`` marker takes the next seq past the
        journal's highest, is ringed and delivered to
        subscribers like any event, and keeps seq monotonic
        across the void and the next restart. Subscribers
        that already saw a voided row cannot unsee it — the
        marker is their signal the timeline was abandoned.
        """
        tick = _require_void_tick(absolute_tick)
        marker = None
        with self._lock:
            if self.journal_path is not None:
                removed, marker = void_bus_journal(
                    self.journal_path, tick,
                    marker_tick=marker_tick,
                    marker_year=marker_year)
            else:
                removed = 0
            kept_ring: deque[dict[str, Any]] = deque()
            ring_removed = 0
            for event in self._ring:
                dated = event_absolute_tick(event)
                if dated is not None and dated > tick:
                    ring_removed += 1
                    continue
                kept_ring.append(event)
            self._ring = kept_ring
            if self.journal_path is None:
                removed = ring_removed
                if removed:
                    marker = make_event(
                        "timeline_void", "notice",
                        {"voided_after_absolute_tick": tick,
                         "removed": removed},
                        source="daemon", tick=marker_tick,
                        year=marker_year)
                    self._seq += 1
                    marker["seq"] = self._seq
                    marker["id"] = f"evt-{self._seq}"
            elif marker is not None:
                # The marker's seq is one past the journal's
                # highest; the bus counter follows it so the
                # next publish cannot reuse a voided seq.
                self._seq = max(self._seq, marker["seq"])
            if marker is not None:
                self._ring.append(marker)
                while len(self._ring) > self.maxlen:
                    self._ring.popleft()
            self._key_counts = {}
            for event in self._ring:
                key = event.get("dedup_key")
                if key:
                    self._key_counts[key] = \
                        self._key_counts.get(key, 0) + 1
            # Durable identities follow the void: an occurrence
            # from the abandoned timeline must be able to publish
            # again when the rewound fort re-reaches it, so the
            # set is rebuilt from what survived — the journal
            # file when there is one (it holds more than the
            # ring), else the ring. A journal that cannot be
            # re-read keeps the pre-void set (fail closed: a
            # suppressed re-occurrence beats a phantom replay).
            if self.journal_path is not None:
                try:
                    surviving = self.journal_path.read_text(
                        encoding="utf-8",
                        errors="replace").splitlines()
                except OSError:
                    surviving = None
                if surviving is not None:
                    identities: set[tuple] = set()
                    for line in surviving:
                        try:
                            row = json.loads(line)
                        except (json.JSONDecodeError, ValueError):
                            continue
                        ident = watcher_event_identity(row)
                        if ident is not None:
                            identities.add(ident)
                    self._watcher_identities = identities
            else:
                self._watcher_identities = {
                    ident for event in self._ring
                    if (ident := watcher_event_identity(event))
                    is not None}
            subscribers = list(self._subscribers)
        if marker is not None:
            for fn in subscribers:
                try:
                    fn(marker)
                except Exception:  # noqa: BLE001 - one bad
                    # subscriber must not break the void
                    import traceback
                    traceback.print_exc()
        return removed

    def subscribe(self, fn: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if fn not in self._subscribers:
                self._subscribers.append(fn)

    def unsubscribe(self, fn: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if fn in self._subscribers:
                self._subscribers.remove(fn)

    def replay(self, since_seq: Optional[int] = None,
               limit: Optional[int] = None) -> list[dict[str, Any]]:
        """Events with ``seq`` greater than ``since_seq`` (all of them
        when ``since_seq`` is ``None``), oldest first. ``limit`` caps
        the count (most recent ``limit`` when ``since_seq`` is None,
        first ``limit`` after ``since_seq`` otherwise)."""
        with self._lock:
            events = list(self._ring)
        if since_seq is not None:
            events = [e for e in events if e["seq"] > since_seq]
        elif limit is not None:
            events = events[-limit:]
        if limit is not None and since_seq is not None:
            events = events[:limit]
        return events

    @property
    def latest_seq(self) -> int:
        with self._lock:
            return self._seq

    def __len__(self) -> int:
        with self._lock:
            return len(self._ring)


# ----------------------------------------------------------------------
# Eventful watcher: drain + install
# ----------------------------------------------------------------------

def watcher_record_to_event(
        record: dict[str, Any],
        resolve_unit: Optional[Callable[[int], Optional[dict[str, Any]]]]
        = None) -> Optional[dict[str, Any]]:
    """Convert one raw watcher JSONL record into a catalog event (no
    ``seq``), or ``None`` when the record is not an event the daemon
    surfaces (non-hostile UNIT_NEW_ACTIVE is covered by poll-diff's
    ``new_arrival`` — the diff classifies the unit as wildlife,
    visitor or livestock, which the watcher record cannot tell apart;
    hostile arrivals surface here as ``hostile_spawn``).

    ``resolve_unit`` maps a unit id to ``{name, citizen, race, pos}``
    from the daemon's last snapshot — used for UNIT_DEATH, whose unit
    is already gone from the game. Without it, deaths carry the id
    only. A pet's record also carries ``owner_id``/``owner_name``
    (the pet_owner relation, resolved against the previous
    snapshot's citizens) so the diary can name whose pet died;
    malformed owner fields are dropped, never guessed.
    """
    kind = record.get("kind")
    tick = record.get("tick")
    year = record.get("year")
    if kind == "JOB_COMPLETED":
        job_id = record.get("job_id")
        # The dedup key distinguishes two different jobs that reuse
        # one id (a save reload re-bases the id counter): id alone
        # dropped the second job's completion from the feed while
        # the first was still in the bus ring (2026-12-05: id
        # 13529, PlantSeeds tick 10354 then the CustomReaction
        # barrel tick 24995 — the barrel's completion never
        # published, although the drain offset passed its row).
        # The same record replayed still dedups: same id, type,
        # year and tick.
        return make_event(
            "job_completed", "info",
            {"job_id": job_id, "job_type": record.get("job_type"),
             "worker_id": record.get("worker_id"),
             "pos": record.get("pos")},
            source="eventful", tick=tick, year=year,
            dedup_key=(f"job_completed:{job_id}:"
                       f"{record.get('job_type')}:{year}:{tick}"
                       if job_id is not None else None))
    if kind == "UNIT_DEATH":
        uid = record.get("unit_id")
        data: dict[str, Any] = {"unit_id": uid}
        if resolve_unit is not None and type(uid) is int:
            resolved = resolve_unit(uid)
            if resolved:
                data.update({"name": resolved.get("name"),
                             "citizen": resolved.get("citizen", True),
                             "race": resolved.get("race"),
                             "pos": resolved.get("pos")})
                owner_id = resolved.get("owner_id")
                owner_name = resolved.get("owner_name")
                if type(owner_id) is int and isinstance(
                        owner_name, str) and owner_name.strip():
                    data["owner_id"] = owner_id
                    data["owner_name"] = owner_name.strip()
        # The dedup key carries the occurrence (year/tick), like
        # job_completed: id alone blocked a genuine second death
        # of the same unit id (rewound timeline, id reuse across
        # forts) while the first was still in the ring, and gave
        # the durable identity nothing to distinguish. The same
        # record replayed still dedups: same id, year and tick.
        return make_event(
            "unit_death", "warning", data,
            source="eventful", tick=tick, year=year,
            dedup_key=(f"unit_death:{uid}:{year}:{tick}"
                       if uid is not None else None))
    if kind == "REPORT":
        text = record.get("text")
        data: dict[str, Any] = {
            "text": text, "year": record.get("year"),
            "time": record.get("time"),
            "announcement": record.get("announcement"),
            "report_index": record.get("index")}
        atype = _announcement_type(record)
        if atype is not None:
            data["announcement_type"] = atype
        return make_event(
            "report", "notice", data,
            source="eventful", tick=tick, year=year,
            dedup_key=(f"report:{record.get('year')}|"
                       f"{record.get('time')}|{text}"
                       if text else f"report-idx:{record.get('index')}"))
    if kind == "INVASION":
        return make_event(
            "invasion", "critical",
            {"args": record.get("args") or []},
            source="eventful", tick=tick, year=year)
    if kind == "UNIT_NEW_ACTIVE":
        if not record.get("hostile"):
            return None
        uid = record.get("unit_id")
        # The dedup key is shared with the poll diff's 'threat'
        # event (threat:{uid}): the same hostile used to emit both
        # under different keys, so the bus's cross-source dedup
        # never collapsed them and the agent saw two critical
        # events for one creature (2026-11-27, external review
        # Table 6 row 1). Whichever publishes first wins.
        return make_event(
            "hostile_spawn", "critical",
            {"unit_id": uid, "name": record.get("name"),
             "race": record.get("race"), "pos": record.get("pos")},
            source="eventful", tick=tick, year=year,
            dedup_key=(f"threat:{uid}"
                       if uid is not None else None))
    return None


def drain_watch_log(path: Path | str,
                    offset: int = 0,
                    resolve_unit: Optional[
                        Callable[[int], Optional[dict[str, Any]]]]
                    = None) -> tuple[list[dict[str, Any]], int]:
    """Read watcher JSONL records from ``offset``; return ``(events,
    new_offset)``. A trailing partial line (watcher mid-write) is left
    for the next drain — ``new_offset`` stops before it. Malformed
    lines are skipped, never fatal."""
    path = Path(path)
    if not path.exists():
        return [], offset
    size = path.stat().st_size
    if size < offset:
        offset = 0  # log rotated/truncated; re-read from the start
    # Seek to the stored offset and read only the tail (2026-11-27,
    # external review Table 4 row 5): the old code read the whole
    # file on every poll, so per-poll cost grew linearly with total
    # events. The offset always sits on a line boundary (new_offset
    # stops before a trailing partial line), so the tail parses
    # exactly like the full read did.
    with path.open("rb") as f:
        f.seek(offset)
        chunk = f.read()
    if not chunk:
        return [], offset
    events: list[dict[str, Any]] = []
    new_offset = offset
    # The last element is partial unless the chunk ends with a newline;
    # parts[:-1] are the complete lines in both cases.
    parts = chunk.split(b"\n")
    consumed = 0
    for raw in parts[:-1]:
        consumed += len(raw) + 1
        if not raw.strip():
            continue
        try:
            record = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict):
            continue
        event = watcher_record_to_event(record, resolve_unit)
        if event is not None:
            events.append(event)
    new_offset = offset + consumed
    return events, new_offset


def read_saved_drain_offset(path: Path | str) -> Optional[int]:
    """The watcher drain's saved byte offset, or None when there
    is none to resume from.

    A missing, unreadable, or malformed file means the next drain
    replays the whole watcher log from byte 0 — the daemon treats
    that as a full replay (see ``Daemon._accounting_restart_seed``),
    not as a resume. A saved ``0`` IS a resume: a previous drain
    saw an empty log, so the replay is bounded to what was appended
    since. A JSON array (or any other non-object) is malformed,
    never a crash: the daemon must never fail to start on a corrupt
    offset file.
    """
    try:
        saved = json.loads(Path(path).read_text())
        return int(saved.get("offset", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _log_file_identity(path: Path | str) -> Optional[tuple[int, int]]:
    """(st_dev, st_ino) of the watcher log file, or None when it
    cannot be statted (missing, deleted). The identity a saved
    drain offset is bound to: an offset is a byte position in ONE
    file, and a file replaced since the offset was saved (a fresh
    DF copy, a new inode) is a different log — resuming into it
    from the old offset replays another file's history. Identity
    alone is NOT sufficient: inode numbers are reused after
    unlink, so a replacement can land on the same inode (CI
    failure 2026-12-06: unlink + recreate reused the inode and
    the stale offset 307 was trusted). The content check in
    :func:`saved_drain_offset_for_log` (:func:`_offset_window_hash`)
    is what actually verifies the file; identity is only the
    fast-path mismatch signal."""
    try:
        st = Path(path).stat()
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _saved_offset_record(path: Path | str) -> Optional[dict[str, Any]]:
    """The parsed drain-offset file as a dict, or None when it is
    missing, unreadable, malformed, or not an object. Never raises:
    the daemon must never fail to start on a corrupt offset file."""
    try:
        saved = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(saved, dict):
        return None
    return saved


def _offset_window_hash(log_path: Path | str,
                        offset: int) -> Optional[str]:
    """SHA-256 (hex) of the log bytes immediately before ``offset``
    — the last :data:`_OFFSET_HASH_WINDOW` bytes, or the whole
    file when the offset is smaller. The content fingerprint a
    saved offset is verified against: the bytes before the resume
    point are append-only, so they are identical if and only if
    this is the same file history (growth after the save does not
    touch them; a replacement with different content changes
    them). Returns None when the file cannot be read or is
    shorter than ``offset`` (truncated/replaced with a shorter
    file) — both are untrusted, never a hash of a partial
    window."""
    try:
        start = max(0, offset - _OFFSET_HASH_WINDOW)
        with open(log_path, "rb") as f:
            f.seek(start)
            data = f.read(offset - start)
    except OSError:
        return None
    if len(data) != offset - start:
        return None
    return hashlib.sha256(data).hexdigest()


_OFFSET_HASH_WINDOW = 1024


def saved_drain_offset_for_log(offset_path: Path | str,
                               log_path: Path | str) -> Optional[int]:
    """The saved drain offset when it belongs to THIS watcher log
    file, or None when there is no trustworthy resume point.

    The offset file holds ``{"offset": N}`` plus, since this
    change, the log file's identity (``log_dev`` / ``log_ino``,
    written by :meth:`WatcherDrainer._save_offset`) and a
    content fingerprint (``tail_hash``, the SHA-256 of the last
    1024 bytes before the offset — see
    :func:`_offset_window_hash`). A bound offset whose identity
    does not match the current file is not a resume for this file
    (2026-12-06 year-tier pilot: the daemon saved offset 0 against
    a nonexistent watcher file — ``df_dir: ""`` defaulted to the
    worktree's ``third_party/df_47_05`` — and the restart daemon
    resumed from 0 against the real file, replaying 49,980 records
    from other forts into the journal). Identity alone is not
    enough: inode numbers are reused after unlink, so a
    replacement can land on the same inode and pass the identity
    check with a stale offset (CI failure 2026-12-06:
    ``test_replaced_log_file_does_not_resume``, 307 != 0 — the
    replaced file reused the inode). A record carrying
    ``tail_hash`` is therefore verified against the current
    file's bytes before the offset; a mismatch, a malformed
    hash, or a file shorter than the offset is no saved offset.
    An UNBOUND offset (old format, no identity fields and no
    hash) is trusted — the live daemon's offset file predates
    the binding, and its value is the resume point for the live
    log; treating it as untrusted would skip every record
    appended since the last pre-change drain. A malformed
    identity (non-int dev/ino, only one present) is unbound, not
    a mismatch. A missing/corrupt offset file, or an offset that
    is not an int, is no saved offset — exactly like
    :func:`read_saved_drain_offset`."""
    record = _saved_offset_record(offset_path)
    if record is None:
        return None
    try:
        offset = int(record.get("offset", 0))
    except (TypeError, ValueError):
        return None
    dev = record.get("log_dev")
    ino = record.get("log_ino")
    # Bound only when both identity fields are present ints;
    # unbound (old format) or malformed identity is trusted
    # (see the docstring) and skips the identity check.
    if dev is not None and ino is not None \
            and type(dev) is int and type(ino) is int:
        current = _log_file_identity(log_path)
        if current is None:
            # The log file is missing right now: there is nothing
            # to resume into, and the offset cannot be verified —
            # treat it as no saved offset, so the caller starts
            # at 0 (a missing log drains nothing either way).
            return None
        if (dev, ino) != current:
            return None
    tail = record.get("tail_hash")
    if tail is not None:
        if not isinstance(tail, str):
            return None
        if _offset_window_hash(log_path, offset) != tail:
            return None
    return offset


def drain_replay_expected(offset_path: Path | str,
                          log_path: Path | str,
                          journal_path: Path | str) -> bool:
    """True when the first drain of this run replays the watcher
    log from byte 0 with unattributable rows: no saved offset
    belongs to this log file, and the state dir already holds
    journal history (a previous run's events). A fresh state dir
    (empty/absent journal) does NOT replay — see
    :func:`drain_start_offset`: there is nothing to recover, and
    the replay's rows would be other forts' history (the log
    lives in the DF dir, shared across forts, its rows carrying
    no fort identity). The M7 accounting seed keys off this
    predicate: replay expected -> unseeded (corroborate-only);
    otherwise the seeds stand."""
    if saved_drain_offset_for_log(offset_path, log_path) is not None:
        return False
    try:
        return Path(journal_path).stat().st_size > 0
    except OSError:
        return False


def drain_start_offset(log_path: Path | str,
                       offset_path: Path | str,
                       journal_path: Path | str) -> int:
    """Byte offset the first drain of this daemon run starts from.

    A saved offset for this log file resumes (including a saved
    0 — a previous drain saw an empty log). Otherwise: when the
    state dir already holds journal history, 0 — the M7
    offset-lost recovery, a full replay whose pre-baseline
    completions the detector corroborates only (see
    :func:`drain_replay_expected`); when the state dir is fresh,
    the log's current end — the first drain journals only what
    this fort appends from now on. A fresh state dir has nothing
    to recover (Store and journal are empty, so the replay's
    completions would be corroborate-only anyway), and replaying
    a copied DF install's whole watcher history into the journal
    poisons year scoring: a 336-day run's tick window spans the
    full 403,200-tick year range, so EVERY stale row falls
    in-window (measured 2026-12-06: 31,858 in-window rows
    including 2 `invasion` + 3 `hostile_spawn` from other
    forts). A missing log file starts at 0 (it drains nothing
    either way). Never raises."""
    saved = saved_drain_offset_for_log(offset_path, log_path)
    if saved is not None:
        return saved
    if drain_replay_expected(offset_path, log_path, journal_path):
        return 0
    try:
        return Path(log_path).stat().st_size
    except OSError:
        return 0


class WatcherDrainer:
    """Stateful drainer over the watcher JSONL file: remembers the byte
    offset so no record is delivered twice.

    With ``offset_path`` given, the offset is persisted to that file
    after every drain and restored on construction — a daemon restart
    resumes where it left off instead of replaying the whole log
    (phase-3 known limitation, fixed in phase 4). The file holds one
    JSON object: ``{"offset": <int>}`` plus, since the
    events-journal-parked-poller fix, the log file's identity
    (``log_dev`` / ``log_ino``) and a content fingerprint
    (``tail_hash``, the SHA-256 of the last 1024 bytes before
    the offset — see :func:`saved_drain_offset_for_log`).
    Identity alone cannot prove the file is the same one
    (inodes are reused after unlink), so the hash is what
    actually verifies a resume. A missing/corrupt file starts
    at 0 (see :func:`read_saved_drain_offset`), unless
    ``initial_offset`` is given: the daemon passes the log's current
    end for a fresh state dir (see :func:`drain_start_offset`), so
    the first drain journals only this fort's events instead of
    replaying a copied install's whole watcher history.
    """

    def __init__(self, path: Path | str = DEFAULT_WATCH_LOG,
                 offset_path: Optional[Path | str] = None,
                 initial_offset: Optional[int] = None) -> None:
        self.path = Path(path)
        self.offset_path = (Path(offset_path) if offset_path else None)
        self.offset = 0
        if self.offset_path is not None:
            saved = saved_drain_offset_for_log(
                self.offset_path, self.path)
            if saved is not None:
                self.offset = saved
            elif initial_offset is not None:
                self.offset = initial_offset

    def _save_offset(self) -> None:
        if self.offset_path is None:
            return
        try:
            self.offset_path.parent.mkdir(parents=True, exist_ok=True)
            record: dict[str, Any] = {"offset": self.offset}
            identity = _log_file_identity(self.path)
            if identity is not None:
                record["log_dev"], record["log_ino"] = identity
            # Content fingerprint of the bytes before the offset
            # (see _offset_window_hash): inode numbers are reused
            # after unlink, so identity alone cannot prove this
            # is the same file — the hash can. When the file
            # cannot be read here the fields are omitted and the
            # record reads as the old format (identity only).
            tail = _offset_window_hash(self.path, self.offset)
            if tail is not None:
                record["tail_hash"] = tail
            self.offset_path.write_text(json.dumps(record))
        except OSError:
            pass

    def drain(self, resolve_unit: Optional[
            Callable[[int], Optional[dict[str, Any]]]] = None
            ) -> list[dict[str, Any]]:
        events, self.offset = drain_watch_log(
            self.path, self.offset, resolve_unit)
        self._save_offset()
        return events


def _load_watch_lua(log_path: Path) -> str:
    prelude = (_LUA_DIR / "json.lua").read_text()
    watcher = (_LUA_DIR / "watch.lua").read_text()
    # The path goes into a Lua double-quoted literal; JSON escaping is
    # valid Lua escaping for the characters that can appear in a path
    # (ASCII printable, no control characters).
    path_str = str(log_path)
    assert all(32 <= ord(c) < 127 for c in path_str), \
        "watch log path must be printable ASCII"
    lua_path = json.dumps(path_str)
    watcher = watcher.replace("'__DFH_EVENT_LOG__'", lua_path)
    return prelude + "\n" + watcher


def install_watcher(client: DFHackClient,
                    log_path: Path | str = DEFAULT_WATCH_LOG) -> str:
    """Install (or re-install) the eventful watcher in the live game.
    Idempotent. Returns the watcher's ``DFH-WATCH-OK ...`` line."""
    code = _load_watch_lua(Path(log_path))
    out = client.run_lua(code)
    for line in out.splitlines():
        if "DFH-WATCH-OK" in line:
            return line.strip()
    raise RuntimeError(f"watcher install did not confirm: {out!r:.300}")


def uninstall_watcher(client: DFHackClient) -> str:
    """Remove the watcher's eventful handlers (stops the JSONL flow).
    The daemon's drain offset is unaffected."""
    code = (
        "local ev = require('plugins.eventful')\n"
        "for _, t in ipairs({'onJobCompleted','onUnitDeath','onReport',"
        "'onInvasion','onUnitNewActive'}) do\n"
        "  if ev[t] then ev[t]['dfh-watch'] = nil end\n"
        "end\n"
        "dfhack.onStateChange.dfh_watch = nil\n"
        "print('DFH-WATCH-REMOVED')\n"
    )
    out = client.run_lua(code)
    for line in out.splitlines():
        if "DFH-WATCH-REMOVED" in line:
            return line.strip()
    raise RuntimeError(f"watcher removal did not confirm: {out!r:.300}")


def watcher_status(client: DFHackClient) -> dict[str, Any]:
    """Report whether the watcher handlers are currently registered."""
    prelude = (_LUA_DIR / "json.lua").read_text()
    code = prelude + "\n" + (
        "local ev = require('plugins.eventful')\n"
        "local function has(t) "
        "return ev[t] ~= nil and ev[t]['dfh-watch'] ~= nil end\n"
        "result = {ok = true, installed = has('onJobCompleted') "
        "and has('onUnitDeath') and has('onReport') "
        "and has('onInvasion') and has('onUnitNewActive'), "
        "on_state_change = dfhack.onStateChange.dfh_watch ~= nil}\n"
        "dfh_print(result)\n"
    )
    return client.run_lua_json(code)


def collect_mandates(client: DFHackClient) -> list[dict[str, Any]]:
    """Read the fort's mandates (``df.global.world.mandates``) via a
    small Lua probe. Returns a list of generic scalar dumps (the struct
    has no live instance to probe field names against — the fort has
    no mandates yet). Used by the poller to feed ``state['mandates']``
    to the detector."""
    prelude = (_LUA_DIR / "json.lua").read_text()
    helper = (_LUA_DIR / "mandates.lua").read_text()
    out = client.run_lua_json(prelude + "\n" + helper)
    if not isinstance(out, dict) or not out.get("ok", False):
        raise RuntimeError(
            f"mandates probe failed: {out.get('error', out)!r:.200}")
    return out.get("mandates", [])


# ----------------------------------------------------------------------
# Poller: owns the RPC client, feeds the bus
# ----------------------------------------------------------------------

class EventPoller:
    """Background poll loop: cheap sections every fast tick, slow
    sections (stocks, mandates) on a longer cadence, watcher drain
    every tick. All events go to the bus.

    Cost (measured live, Athelunol, 7 citizens, paused — see
    docs/EVENTS.md): the fast set with lite units costs ~0.12 s
    (status ~0.05 s, units_lite ~0.08 s, jobs/reports ~0.01 s each);
    with full units it would be ~0.7 s (full units alone ~0.65 s).
    Stocks costs ~0.9 s, hence the slow cadence. Defaults (6 s fast
    while running, 10 s while paused, 60 s slow) — raised from
    2 s / 30 s on 2026-11-26 after measuring ~98% RPC server
    saturation at the old rates (lite ~1.6 s every 2 s + planner
    ~3 s/30 s + slow ~5 s/30 s -> queueing -> 30 s timeouts).
    """

    FAST_SECTIONS = ("status", "units", "jobs", "reports", "justice")
    SLOW_EVERY = 15  # fast ticks between slow collections

    def __init__(self, client: DFHackClient, bus: EventBus,
                 drainer: Optional[WatcherDrainer] = None,
                 fast_interval: float = 6.0,
                 paused_interval: float = 10.0,
                 slow_interval: float = 60.0,
                 lock: Optional[threading.RLock] = None,
                 continuity: Optional[WatcherContinuity] = None,
                 on_continuity: Optional[
                     Callable[[dict[str, Any]], None]] = None,
                 known_arrival_ids: Optional[
                     set[int] | frozenset[int]] = None,
                 accounting: Any = None,
                 known_live_job_ids: Optional[
                     set[int] | frozenset[int]] = None,
                 known_completed_jobs: Optional[
                     set[tuple[int, str]] | frozenset[tuple[int, str]]
                     ] = None,
                 fort_name: Optional[str] = None,
                 on_fort_change: Optional[
                     Callable[[str, str], None]] = None,
                 on_clock_rewind: Optional[
                     Callable[[Any], None]] = None,
                 on_state: Optional[
                     Callable[[dict[str, Any]], None]] = None
                 ) -> None:
        self.client = client
        self.bus = bus
        self.drainer = drainer
        # R2-4: watcher continuity tracker and the callback the
        # daemon passes to act on its reports (reinstall +
        # journal). Both optional: without them the poller drains
        # exactly as before.
        self.continuity = continuity
        self.on_continuity = on_continuity
        self.fast_interval = fast_interval
        self.paused_interval = paused_interval
        self.slow_interval = slow_interval
        self.lock = lock or threading.RLock()
        # LP-12: unit ids a previous run already announced as
        # new_arrival (seeded from the bus journal by the daemon),
        # so a restart cannot re-fire them. None = unseeded: the
        # detector behaves exactly as before.
        # ``accounting`` is the M7 job-accounting sink (the Store),
        # passed through to the detector; None means no accounting.
        # ``known_live_job_ids`` / ``known_completed_jobs`` are the
        # restart-baseline seeds for pre-baseline watcher
        # completions (see DiffDetector.note_watcher_completions);
        # ``fort_name`` is the loaded save dir they belong to.
        # ``on_fort_change`` is called (old, new) when a collect
        # shows a DIFFERENT fort loaded (the daemon wipes the
        # Store's per-fort accounting there); None means the
        # detector still resets, only the Store side is skipped.
        self.on_fort_change = on_fort_change
        # R2-23: called with the collect's status when the fort
        # clock moves BACKWARD between polls (a same-fort reload
        # to an older save while the daemon survived). The daemon
        # voids the diary/season future and drops the timeline
        # caches there; without it those only happened at daemon
        # start or on a planner tick, so with the loop paused
        # /v1/snapshot served the void timeline for up to its
        # 600 s max age (live 2026-12-12). None = detector reset
        # only, exactly the pre-fix cache behaviour.
        self.on_clock_rewind = on_clock_rewind
        # R2-30: called with each paused collect's state (the
        # daemon's battle tracker observes it, so spawn/tier/
        # gone changes persist at poll cadence while paused,
        # not only at planner-tick starts). Advisory: a failing
        # callback must not kill the poll. None = no observer.
        self.on_state = on_state
        self.detector = DiffDetector(
            known_arrival_ids=known_arrival_ids,
            accounting=accounting,
            known_live_job_ids=known_live_job_ids,
            known_completed_jobs=known_completed_jobs,
            fort_name=fort_name)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_state: Optional[dict[str, Any]] = None
        self._last_state_lock = threading.Lock()
        self._fast_ticks = 0
        self._last_slow_at = 0.0
        self._last_error_at = 0.0
        # GLM Tier 2 (status freshness): when each section was
        # last collected (wall-clock epoch), and when the last
        # successful collect ran. The fast sections refresh every
        # poll; stocks/mandates only on the slow cadence, so a
        # caller that only sees last_state cannot tell a fresh
        # null from a 60s-stale missing section — freshness()
        # makes the ages explicit.
        self._section_collected_at: dict[str, float] = {}
        self._last_poll_at: Optional[float] = None
        self.poll_count = 0
        self.last_poll_ms: Optional[float] = None
        # Tick-collect-latency: while a planner tick runs, the
        # game is paused for minutes and this poller used to
        # lite-collect every paused_interval (10 s) through the
        # whole tick — each collect holds the daemon lock and
        # queues its 5-6 section RPCs on DF's single RPC thread
        # against the tick's own collect/probes/actions (the
        # 360-452 s ticks on fort 341; an 88 s queue_job under
        # the same contention). The daemon suppresses poller
        # collects for the tick's duration: the watcher drain
        # (file-only, P0 events) still runs every poll, ONE
        # lite collect is allowed per suppression episode (the
        # detector still gets a sample of the paused world, so
        # diff/accounting never starve on a no-action tick),
        # and explicit samples (post-tick, advance-clock) pass
        # force=True. Guarded by its own lock: the planner
        # thread flips it while a poll may hold self.lock.
        self._suppress_lock = threading.Lock()
        self._collect_suppressed = False
        self._suppressed_collect_used = False

    @property
    def last_state(self) -> Optional[dict[str, Any]]:
        with self._last_state_lock:
            return self._last_state

    def freshness(self) -> dict[str, Any]:
        """How old the poller's last state is, per section.

        ``sections`` maps each section to its age in seconds
        (None: never collected — the section is absent from
        last_state, not zero). ``stocks`` is the headline: the
        slow section refreshes every ``slow_interval``, so an age
        within one slow interval is fresh, older is stale, and
        never-collected is missing. ``polled_at`` / ``age_s``
        are the last successful collect (any section), or None
        when the poller has never collected.
        """
        now = time.time()
        ages: dict[str, Optional[float]] = {}
        for sec in ("status", "units", "jobs", "reports", "justice",
                    "stocks", "mandates"):
            at = self._section_collected_at.get(sec)
            ages[sec] = None if at is None else round(now - at, 1)
        stocks_age = ages["stocks"]
        if stocks_age is None:
            stocks = "missing"
        elif stocks_age <= self.slow_interval:
            stocks = "fresh"
        else:
            stocks = "stale"
        age = (None if self._last_poll_at is None
               else round(now - self._last_poll_at, 1))
        return {"polled_at": self._last_poll_at, "age_s": age,
                "sections": ages, "stocks": stocks}

    def set_collect_suppressed(self, suppressed: bool) -> None:
        """Suppress (or re-allow) background lite collects.

        Called by the daemon around each planner tick. Turning
        suppression on re-arms the one-collect allowance for the
        episode; turning it off restores the normal cadence.
        The watcher drain is never suppressed."""
        with self._suppress_lock:
            self._collect_suppressed = bool(suppressed)
            if suppressed:
                self._suppressed_collect_used = False

    def _suppression_blocks_collect(self) -> bool:
        with self._suppress_lock:
            return (self._collect_suppressed
                    and self._suppressed_collect_used)

    def _claim_suppressed_collect(self) -> None:
        with self._suppress_lock:
            if self._collect_suppressed:
                self._suppressed_collect_used = True

    def poll_once(self, force: bool = False) -> list[dict[str, Any]]:
        """One poll cycle: drain the watcher log, collect the fast
        sections (plus slow ones when due), diff, publish. Returns the
        events published this cycle. Raises nothing — an RPC failure
        emits ``daemon_error`` (rate-limited to one per minute) and
        returns whatever the watcher drain produced. The whole cycle
        holds the poller's lock, so the daemon's single RPC connection
        is never shared with a concurrent HTTP handler call.

        ``force`` is for explicit samples (the post-tick sample,
        the advance-clock sample): they collect even while
        background collects are suppressed for a planner tick.
        """
        from . import observe  # deferred: avoid a cycle at import time

        with self.lock:
            return self._poll_once_locked(observe, force=force)

    def _poll_once_locked(self, observe,
                          force: bool = False) -> list[dict[str, Any]]:
        published: list[dict[str, Any]] = []
        # Deaths resolve against the PREVIOUS snapshot (the unit was
        # alive then; it is gone from the game now).
        prev_state = self.last_state
        resolver = None
        if prev_state is not None:
            lookup: dict[int, dict[str, Any]] = {}
            for uid, c in _citizens(prev_state).items():
                lookup[uid] = {"name": c.get("name"), "citizen": True,
                               "race": c.get("race"), "pos": c.get("pos")}
            for uid, h in _hostiles(prev_state).items():
                lookup.setdefault(uid, {"name": h.get("name"),
                                        "citizen": False,
                                        "race": h.get("race"),
                                        "pos": h.get("pos")})
            # Livestock/pets: a pet death must name its owner in
            # the diary. units.lua carries the animal's owner
            # unit id (its Pet slot); the owner's name resolves
            # against the same previous snapshot's citizens. An
            # owner who is not a citizen in that snapshot (dead,
            # departed, malformed) leaves owner_name unset — the
            # death still lands, unnamed-owner, never guessed.
            citizen_names = {
                uid: c.get("name")
                for uid, c in _citizens(prev_state).items()
                if isinstance(c.get("name"), str) and c.get("name")}
            for uid, a in _other_units(prev_state).items():
                if a.get("kind") != "livestock":
                    continue
                entry = {"name": a.get("name"),
                         "citizen": False,
                         "race": a.get("race"),
                         "pos": a.get("pos")}
                owner = a.get("owner")
                if type(owner) is int and owner in citizen_names:
                    entry["owner_id"] = owner
                    entry["owner_name"] = citizen_names[owner]
                lookup.setdefault(uid, entry)

            def resolver(uid: int) -> Optional[dict[str, Any]]:
                return lookup.get(uid)

        if self.drainer is not None:
            try:
                # R2-4: the continuity check runs on every drain.
                # Read the offset before and after, then hand the
                # drained events + the game tick to the tracker. A
                # tracker/callback failure must not kill the poll
                # or drop the drained events — both are caught
                # below and the events still publish.
                offset_before = self.drainer.offset
                drained = self.drainer.drain(resolve_unit=resolver)
                offset_after = self.drainer.offset
                if self.continuity is not None:
                    # VG-48: the continuity tracker orders on
                    # ABSOLUTE ticks — a raw year_tick wraps
                    # 403199 -> 0 at every New Year, which the
                    # tracker would read as a reload and which
                    # would blind the stall check for the first
                    # week of the new year. A malformed clock
                    # yields None (fail closed, as before).
                    game_tick = absolute_tick_from_state(
                        self.last_state)
                    try:
                        report = self.continuity.note_drain(
                            offset_before=offset_before,
                            offset_after=offset_after,
                            events=drained,
                            game_tick=game_tick)
                    except Exception:  # noqa: BLE001 - continuity
                        # is advisory; a bad drain must not end the
                        # poll or drop the events.
                        report = None
                    if report is not None and \
                            self.on_continuity is not None:
                        try:
                            self.on_continuity(report)
                        except Exception:  # noqa: BLE001 - the
                            # daemon's reaction must not end the poll.
                            pass
                for event in drained:
                    stamped = self.bus.publish(event)
                    if stamped is not None:
                        published.append(stamped)
                # M7: the drain runs before the collect in this
                # poll, so a watcher JOB_COMPLETED lands before
                # the diff sees the job vanish — feed the
                # completions to the detector so the vanishing
                # counts as a corroborated completion, not a
                # silent vanishing. Event-driven accounting:
                # a completion for a job no sample ever saw
                # (the short-lived autonomous class — Drink2 /
                # Eat / Sleep, created and completed entirely
                # between samples) is counted queued +
                # completed right here, with dedup against the
                # diff path inside the detector. Advisory only:
                # a failure here must not drop the drained
                # events.
                try:
                    self.detector.note_watcher_completions(drained)
                except Exception:  # noqa: BLE001 - advisory
                    pass
            except OSError:
                pass
        if not force and self._suppression_blocks_collect():
            # Planner tick in flight and this episode's one
            # detector sample is already taken: drain-only, the
            # same shape as the running-game path below (P0
            # watcher events above still published). No focus /
            # pause-flag RPC either — those queue on the same
            # single RPC thread the tick is waiting on.
            return published
        started = time.time()
        try:
            # Focus first: while the game is loading (title / load /
            # movie) the world is absent or mid-rebuild and a full
            # Lua collect can crash it (double-free abort, 2026-11-26
            # x2). getCurFocus reads GUI state only, so the probe is
            # the one call that is safe to make here. The watcher
            # drain above is file-only and already ran.
            from .ui import fort_loaded, get_focus
            try:
                probe = get_focus(self.client, timeout=10.0)
                focus = probe.get("focus") if probe.get("ok") else None
            except Exception:  # noqa: BLE001 - probe failure skips
                focus = None
            if not fort_loaded(focus):
                return published
            # Read safety (world-model design §8): the poller must
            # NOT read world state while the game is running. While
            # running it drains only the watcher JSONL (file reads,
            # above) and skips the collect; the diff-based derived
            # events then run at the next paused read (the planner
            # tick's collect). P0 events still arrive via the watcher
            # drain. The poller never pauses the game itself — it
            # collects only when the game is already paused.
            # One exception: the pause flag itself is a single RFR
            # read (safe while running), and the detector is told
            # about a toggle so pause events still fire live and the
            # baseline stays true for the next full diff.
            from .actions import get_paused
            if not get_paused(self.client):
                event = self.detector.note_pause(False)
                if event is not None:
                    stamped = self.bus.publish(event)
                    if stamped is not None:
                        published.append(stamped)
                return published
            # Paused and about to collect: spend this
            # suppression episode's one allowance (a running-game
            # return above does not spend it).
            if not force:
                self._claim_suppressed_collect()
            sections = list(self.FAST_SECTIONS)
            now = time.time()
            slow_due = (now - self._last_slow_at) >= self.slow_interval
            if slow_due:
                sections.append("stocks")
            state = observe.collect(self.client, sections=tuple(sections),
                                    lite_units=True)
            if slow_due:
                self._last_slow_at = now
                try:
                    state["mandates"] = collect_mandates(self.client)
                except Exception:
                    pass
            self.last_poll_ms = round((time.time() - started) * 1000)
            self.poll_count += 1
            # GLM Tier 2: stamp every section this collect
            # actually read. A fast collect refreshes only the
            # fast sections; stocks/mandates ride the slow one.
            self._last_poll_at = now
            for _sec in sections:
                self._section_collected_at[_sec] = now
            if slow_due:
                self._section_collected_at["mandates"] = now
            with self._last_state_lock:
                self._last_state = state
            # Fort-change reset: the collect's status carries the
            # loaded save dir (status.lua: cur_savegame.save_dir).
            # The drain above already ran, so an old-fort tail
            # completion was judged against the old fort's state
            # (correct — it IS an old-fort job); the reset below
            # clears the detector BEFORE this state is diffed, so
            # the new fort starts from a clean baseline instead
            # of diffing against the old fort's jobs. A same-fort
            # reload (base <-> dated backup, restore aside) does
            # NOT reset (same_fort_save). The daemon's callback
            # wipes the Store's per-fort tables; a failing
            # callback must not kill the poll or the diff.
            # A malformed status (a non-dict Lua read) degrades
            # to "unknown fort", never raises: _run has no
            # per-cycle guard, so an exception here would kill
            # the poller thread outright (its own status read in
            # _run guards the same way).
            status = state.get("status")
            if not isinstance(status, dict):
                status = {}
            # R2-23 poller half: a backward fort clock between
            # polls is a rewind the daemon survived (DF relaunched
            # on an older save, loop possibly paused, so neither
            # the start half nor a planner tick has run). Reset
            # the detector BEFORE this state is diffed — diffing
            # it against the future baseline invents arrivals /
            # deaths / job outcomes from the void timeline — and
            # hand the status to the daemon, which voids the
            # diary/season future and drops the timeline caches
            # (incl. the HTTP snapshot). Absolute ticks, so the
            # New Year wrap (403199 -> 0, year + 1) is forward,
            # never a rewind. A malformed clock on either side
            # proves nothing and resets nothing. A failing
            # callback must not kill the poll or the diff.
            prev_abs = absolute_tick_from_state(prev_state) \
                if prev_state is not None else None
            new_abs = absolute_tick_from_state(state)
            if prev_abs is not None and new_abs is not None \
                    and new_abs < prev_abs:
                self.detector.reset_for_rewind(state)
                if self.on_clock_rewind is not None:
                    try:
                        self.on_clock_rewind(status)
                    except Exception:  # noqa: BLE001 - advisory
                        pass
            changed = self.detector.note_fort(status.get("save_dir"))
            if changed is not None and self.on_fort_change is not None:
                try:
                    self.on_fort_change(changed[0], changed[1])
                except Exception:  # noqa: BLE001 - advisory
                    pass
            for event in self.detector.detect(state):
                stamped = self.bus.publish(event)
                if stamped is not None:
                    published.append(stamped)
            if self.on_state is not None:
                try:
                    self.on_state(state)
                except Exception:  # noqa: BLE001 - advisory
                    pass
        except Exception as exc:  # noqa: BLE001 - poll must not die
            now = time.time()
            if now - self._last_error_at >= 60.0:
                self._last_error_at = now
                stamped = self.bus.publish(make_event(
                    "daemon_error", "critical",
                    {"error": str(exc), "context": "poll_once"},
                    source="daemon"))
                if stamped is not None:
                    published.append(stamped)
        return published

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="dfh-event-poller")
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            # Only drop the reference when the thread is actually
            # dead (2026-11-27, external review Table 4 row 6): if
            # it is still blocked in a 30 s RPC after the timed-out
            # join, clearing the reference lets a later start()
            # spawn a second poller (duplicate drains and publishes)
            # while the first is still running. start() already
            # refuses to spawn while a thread is alive, so keeping
            # the reference is safe — the next start() after it exits
            # replaces it.
            if not self._thread.is_alive():
                self._thread = None

    def _run(self) -> None:
        while not self._stop.is_set():
            paused = True
            state = self.last_state
            if state is not None:
                status = state.get("status")
                if isinstance(status, dict):
                    paused = bool(status.get("paused"))
            self.poll_once()
            interval = (self.paused_interval if paused
                        else self.fast_interval)
            self._stop.wait(interval)
