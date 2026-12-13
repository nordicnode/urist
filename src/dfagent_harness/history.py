"""Fortress history: one record per in-game season, markdown + JSON.

The history is the fort's ledger, not its story (that is the diary).
One small file per season lives in ``history/`` under the daemon
state dir, in both JSON (the source of truth) and markdown (rendered
from the same record, so the two can never disagree).

This module is pure logic over plain data: it takes no daemon, no
store, no game read. The daemon builds a season's inputs from what
it already has (the observe snapshot stocks, the store's deaths, the
journal, the day events) and hands them to the writer. The live
proof happens after the coordinator merges this work.

Honesty rules, enforced here, not by convention:

- A count with no evidence is None, never zero.
- An eventless season is recorded honestly: the markdown says
  nothing notable happened, and no event is ever invented.
- A death with no recorded cause is written with no cause, not
  with a plausible one.
- A complete record is never overwritten by a partial one, and a
  complete record is never overwritten by another complete one.
  A second complete write for the same season is an error.

Malformed input fails loudly (TypeError for a wrong type,
ValueError for an out-of-range value or an unknown name). A
corrupt history file is an error on read, never a silent skip.
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Optional

# DF calendar: 1200 ticks/day, 28 days/month, 12 months/year.
TICKS_PER_DAY = 1200
TICKS_PER_MONTH = 33600
TICKS_PER_SEASON = 3 * TICKS_PER_MONTH
TICKS_PER_YEAR = 12 * TICKS_PER_MONTH

SEASONS = ("Spring", "Summer", "Autumn", "Winter")

#: Month (1-12) to season. Spring is Granite, Slate, Felsite;
#: Summer is Hematite, Malachite, Galena; Autumn is Limestone,
#: Sandstone, Timber; Winter is Moonstone, Opal, Obsidian.
_MONTH_TO_SEASON = tuple(
    SEASONS[(m - 1) // 3] for m in range(1, 13))

#: Event kinds a season record may carry. Routine work (a dwarf
#: drinking, eating, sleeping) is not an event; job completions
#: live in the aggregate ``jobs`` counts, not one line per job.
EVENT_KINDS = frozenset({
    "birth", "death", "arrival", "departure", "mood", "siege",
    "trade", "caravan", "liaison", "completion", "cancellation",
    "distress",
    # R2-30 battle play-by-play: hostile spawn/tier/gone/clear/
    # fall (detail carries the battle kind + tier/count) and
    # shelter decision steps, so a season record replays a
    # siege without opening the journal.
    "battle", "shelter",
})

#: Stock fields a season record tracks. The same fields the diary
#: ledger uses, from the observe snapshot.
STOCK_FIELDS = ("drink", "food", "wood")

RECORD_VERSION = 1


# ----------------------------------------------------------------------
# Season arithmetic
# ----------------------------------------------------------------------

def season_of_year_tick(year_tick: int) -> str:
    """Season name for a year_tick (0..403199)."""
    _require_int("year_tick", year_tick, 0, TICKS_PER_YEAR - 1)
    month = year_tick // TICKS_PER_MONTH + 1
    return _MONTH_TO_SEASON[month - 1]


def season_key(year: int, year_tick: int) -> tuple[int, str]:
    """(year, season) for a calendar year and a year_tick.

    ``year`` comes from the observe status (cur_year): year_tick
    alone does not carry it, the same reason diary.date_of_tick
    takes a year.
    """
    _require_int("year", year, 1, None)
    return year, season_of_year_tick(year_tick)


def season_tick_range(year_tick: int) -> tuple[int, int]:
    """(first, last) year_tick of the season containing year_tick."""
    _require_int("year_tick", year_tick, 0, TICKS_PER_YEAR - 1)
    first = (year_tick // TICKS_PER_SEASON) * TICKS_PER_SEASON
    return first, first + TICKS_PER_SEASON - 1


def season_index(season: str) -> int:
    """0..3 for Spring..Winter. Raises ValueError on an unknown name."""
    if not isinstance(season, str) or season not in SEASONS:
        raise ValueError(f"unknown season: {season!r}")
    return SEASONS.index(season)


class SeasonTracker:
    """Tracks the current season across planner ticks.

    The daemon holds one and calls :meth:`observe` every tick with
    the year and year_tick from the observe status. When the season
    changes, it returns the key of the season that just ended, so
    the daemon can write that season's record. The first observe
    returns None: there is no previous season to close. A year
    rollover (Winter 125 to Spring 126) closes Winter 125.
    """

    def __init__(self) -> None:
        self._last: Optional[tuple[int, str]] = None

    def observe(self, year: int, year_tick: int
                ) -> Optional[tuple[int, str]]:
        """Return the ended season key on a change, else None."""
        key = season_key(year, year_tick)
        ended = self._last if self._last is not None \
            and self._last != key else None
        self._last = key
        return ended

    def seed(self, year: int, season: str) -> None:
        """Seed the tracked season from durable state (a restart).

        The tracker is in-memory, so a daemon restart across a
        season boundary would otherwise lose the ended season:
        the first observe after the restart is already in the new
        season and returns None ("no previous season to close").
        Seeding from the latest PARTIAL history record restores
        the previous season, so the first observe in the new
        season closes it and the complete record is written.
        Only a partial record may seed: a complete record's
        season already ended and was written, and re-closing it
        would rewrite it with new-season end stocks.
        """
        _require_int("year", year, 1, None)
        season_index(season)  # raises on an unknown season name
        self._last = (year, season)

    def current_key(self) -> Optional[tuple[int, str]]:
        """The season of the last observe, or None before any."""
        return self._last

    def reset(self) -> None:
        """Forget the tracked season (reload, new fort)."""
        self._last = None


# ----------------------------------------------------------------------
# Validation (malformed input fails loudly)
# ----------------------------------------------------------------------

def _require_int(name: str, value: Any,
                 minimum: Optional[int] = None,
                 maximum: Optional[int] = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be <= {maximum}, got {value}")
    return value


def _require_str(name: str, value: Any,
                 allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str, got {type(value).__name__}")
    if not allow_empty and not value.strip():
        raise ValueError(f"{name} must not be empty")
    return value


def _require_count(name: str, value: Any) -> Optional[int]:
    """An int >= 0, or None when there is no evidence. Never zero
    for unknown: the caller passes None, not 0."""
    if value is None:
        return None
    return _require_int(name, value, 0, None)


def _validate_event(event: Any, tick_start: int,
                    tick_end: int) -> dict[str, Any]:
    if not isinstance(event, dict):
        raise TypeError(
            f"event must be a dict, got {type(event).__name__}")
    allowed = {"kind", "tick", "dwarf", "unit_id", "caravan_id",
               "detail"}
    unknown = set(event) - allowed
    if unknown:
        raise ValueError(f"event has unknown keys: {sorted(unknown)}")
    kind = event.get("kind")
    if kind not in EVENT_KINDS:
        raise ValueError(f"unknown event kind: {kind!r}")
    tick = _require_int("event tick", event.get("tick"),
                        tick_start, tick_end)
    out: dict[str, Any] = {"kind": kind, "tick": tick}
    if "dwarf" in event:
        out["dwarf"] = _require_str("event dwarf", event["dwarf"])
    if "unit_id" in event:
        out["unit_id"] = _require_int("event unit_id",
                                      event["unit_id"], 0, None)
    if "caravan_id" in event:
        out["caravan_id"] = _require_int(
            "event caravan_id", event["caravan_id"], 0, None)
    if "detail" in event:
        out["detail"] = _require_str("event detail", event["detail"])
    return out


def _validate_buildings(buildings: Any) -> list[dict[str, Any]]:
    if not isinstance(buildings, list):
        raise TypeError(
            f"buildings must be a list, got {type(buildings).__name__}")
    out = []
    for i, b in enumerate(buildings):
        if not isinstance(b, dict):
            raise TypeError(
                f"buildings[{i}] must be a dict, "
                f"got {type(b).__name__}")
        unknown = set(b) - {"kind", "count"}
        if unknown:
            raise ValueError(
                f"buildings[{i}] has unknown keys: {sorted(unknown)}")
        out.append({
            "kind": _require_str(f"buildings[{i}] kind", b.get("kind")),
            "count": _require_int(f"buildings[{i}] count",
                                  b.get("count"), 1, None),
        })
    return out


def _validate_jobs(jobs: Any) -> dict[str, Any]:
    if jobs is None:
        return {"completed": 0, "failed": 0, "by_type": {}}
    if not isinstance(jobs, dict):
        raise TypeError(
            f"jobs must be a dict, got {type(jobs).__name__}")
    unknown = set(jobs) - {"completed", "failed", "by_type"}
    if unknown:
        raise ValueError(f"jobs has unknown keys: {sorted(unknown)}")
    completed = _require_int("jobs completed",
                             jobs.get("completed", 0), 0, None)
    failed = _require_int("jobs failed", jobs.get("failed", 0), 0, None)
    by_type = jobs.get("by_type", {})
    if not isinstance(by_type, dict):
        raise TypeError(
            f"jobs by_type must be a dict, "
            f"got {type(by_type).__name__}")
    clean: dict[str, int] = {}
    for kind, count in by_type.items():
        _require_str("jobs by_type key", kind)
        clean[kind] = _require_int(f"jobs by_type[{kind!r}]",
                                   count, 0, None)
    return {"completed": completed, "failed": failed, "by_type": clean}


def _validate_stocks(stocks: Any, name: str) -> dict[str, Optional[int]]:
    if stocks is None:
        return {field: None for field in STOCK_FIELDS}
    if not isinstance(stocks, dict):
        raise TypeError(
            f"{name} must be a dict, got {type(stocks).__name__}")
    unknown = set(stocks) - set(STOCK_FIELDS)
    if unknown:
        raise ValueError(f"{name} has unknown keys: {sorted(unknown)}")
    return {field: _require_count(f"{name}[{field}]",
                                  stocks.get(field))
            for field in STOCK_FIELDS}


def validate_season_record(record: Any) -> dict[str, Any]:
    """Validate a built record dict, return a clean copy.

    Re-checks everything build_season_record already checked, so a
    record read back from disk or handed in by the server layer gets
    the same bar as one just built.
    """
    if not isinstance(record, dict):
        raise TypeError(
            f"record must be a dict, got {type(record).__name__}")
    allowed = {"version", "year", "season", "tick_start", "tick_end",
               "partial", "population", "stocks", "events",
               "buildings", "jobs", "eventless", "summary"}
    unknown = set(record) - allowed
    if unknown:
        raise ValueError(f"record has unknown keys: {sorted(unknown)}")
    if record.get("version") != RECORD_VERSION:
        raise ValueError(
            f"unsupported record version: {record.get('version')!r}")
    year = _require_int("year", record.get("year"), 1, None)
    season = record.get("season")
    if season not in SEASONS:
        raise ValueError(f"unknown season: {season!r}")
    tick_start = _require_int("tick_start", record.get("tick_start"),
                              0, TICKS_PER_YEAR - 1)
    tick_end = _require_int("tick_end", record.get("tick_end"),
                            0, TICKS_PER_YEAR - 1)
    if tick_start > tick_end:
        raise ValueError(
            f"tick_start {tick_start} is after tick_end {tick_end}")
    if season_of_year_tick(tick_start) != season:
        raise ValueError(
            f"tick_start {tick_start} is not in {season}")
    if season_of_year_tick(tick_end) != season:
        raise ValueError(f"tick_end {tick_end} is not in {season}")
    partial = record.get("partial")
    if not isinstance(partial, bool):
        raise TypeError(
            f"partial must be a bool, got {type(partial).__name__}")
    population = record.get("population")
    if not isinstance(population, dict):
        raise TypeError(
            f"population must be a dict, "
            f"got {type(population).__name__}")
    if set(population) - {"start", "end"}:
        raise ValueError(
            f"population has unknown keys: {sorted(set(population))}")
    pop = {"start": _require_count("population start",
                                   population.get("start")),
           "end": _require_count("population end",
                                 population.get("end"))}
    stocks = record.get("stocks")
    if not isinstance(stocks, dict):
        raise TypeError(
            f"stocks must be a dict, got {type(stocks).__name__}")
    if set(stocks) - {"start", "end"}:
        raise ValueError(
            f"stocks has unknown keys: {sorted(set(stocks))}")
    stocks_clean = {
        "start": _validate_stocks(stocks.get("start"), "stocks start"),
        "end": _validate_stocks(stocks.get("end"), "stocks end"),
    }
    events_in = record.get("events")
    if not isinstance(events_in, list):
        raise TypeError(
            f"events must be a list, got {type(events_in).__name__}")
    events = [_validate_event(e, tick_start, tick_end)
              for e in events_in]
    events.sort(key=lambda e: e["tick"])
    buildings = _validate_buildings(record.get("buildings"))
    jobs = _validate_jobs(record.get("jobs"))
    eventless = record.get("eventless")
    if not isinstance(eventless, bool):
        raise TypeError(
            f"eventless must be a bool, got {type(eventless).__name__}")
    if eventless != (len(events) == 0):
        raise ValueError(
            "eventless does not match the events list: "
            f"eventless={eventless}, {len(events)} events")
    summary = _require_str("summary", record.get("summary"))
    return {
        "version": RECORD_VERSION,
        "year": year,
        "season": season,
        "tick_start": tick_start,
        "tick_end": tick_end,
        "partial": partial,
        "population": pop,
        "stocks": stocks_clean,
        "events": events,
        "buildings": buildings,
        "jobs": jobs,
        "eventless": eventless,
        "summary": summary,
    }


# ----------------------------------------------------------------------
# Building a record
# ----------------------------------------------------------------------

def _fmt_count(value: Optional[int]) -> str:
    return "unknown" if value is None else str(value)


def _pop_bit(population: dict[str, Optional[int]]) -> str:
    pop_start, pop_end = population["start"], population["end"]
    if pop_start is None and pop_end is None:
        return "population unknown"
    if pop_start is None:
        return f"{pop_end} citizens"
    if pop_end is None or pop_start == pop_end:
        return f"{pop_start} citizens"
    return f"{pop_start} to {pop_end} citizens"


def _drink_bit(stocks: dict[str, dict[str, Optional[int]]]) -> str:
    drink_start = stocks["start"]["drink"]
    drink_end = stocks["end"]["drink"]
    if drink_start is None and drink_end is None:
        return "drink unknown"
    if drink_start is None:
        return f"drink {drink_end}"
    if drink_end is None or drink_start == drink_end:
        return f"drink {drink_start}"
    return f"drink {drink_start} to {drink_end}"


def _event_counts(events: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for event in events:
        counts[event["kind"]] = counts.get(event["kind"], 0) + 1
    return dict(sorted(counts.items()))


def _event_bit(counts: dict[str, int], period: str) -> str:
    if not counts:
        return f"nothing notable happened this {period}"
    return ", ".join(
        f"{count} {kind}" + ("s" if count != 1 else "")
        for kind, count in sorted(counts.items()))


def _build_summary(year: int, season: str,
                   population: dict[str, Optional[int]],
                   stocks: dict[str, dict[str, Optional[int]]],
                   events: list[dict[str, Any]],
                   partial: bool) -> str:
    line = (f"{season} {year}: {_pop_bit(population)}, "
            f"{_drink_bit(stocks)}; "
            f"{_event_bit(_event_counts(events), 'season')}.")
    if partial:
        line += " (partial season)"
    return line


def build_season_record(
        year: int, season: str, *,
        tick_start: Optional[int] = None,
        tick_end: Optional[int] = None,
        population_start: Optional[int] = None,
        population_end: Optional[int] = None,
        stocks_start: Optional[dict[str, Any]] = None,
        stocks_end: Optional[dict[str, Any]] = None,
        events: Optional[list[dict[str, Any]]] = None,
        buildings: Optional[list[dict[str, Any]]] = None,
        jobs: Optional[dict[str, Any]] = None,
        partial: bool = False) -> dict[str, Any]:
    """Build one season record from the caller's evidence.

    ``tick_start``/``tick_end`` default to the full season bounds
    for the named season in that year. A partial record (run end)
    passes the current tick as ``tick_end``. Stocks and population
    are None when there is no evidence: never pass 0 for unknown.
    """
    _require_int("year", year, 1, None)
    if season not in SEASONS:
        raise ValueError(f"unknown season: {season!r}")
    if not isinstance(partial, bool):
        raise TypeError(
            f"partial must be a bool, got {type(partial).__name__}")
    first, last = season_tick_range(
        SEASONS.index(season) * TICKS_PER_SEASON)
    if tick_start is None:
        tick_start = first
    if tick_end is None:
        tick_end = last
    _require_int("tick_start", tick_start, 0, TICKS_PER_YEAR - 1)
    _require_int("tick_end", tick_end, 0, TICKS_PER_YEAR - 1)
    if tick_start > tick_end:
        raise ValueError(
            f"tick_start {tick_start} is after tick_end {tick_end}")
    if season_of_year_tick(tick_start) != season:
        raise ValueError(
            f"tick_start {tick_start} is not in {season}")
    if season_of_year_tick(tick_end) != season:
        raise ValueError(f"tick_end {tick_end} is not in {season}")
    population = {
        "start": _require_count("population_start", population_start),
        "end": _require_count("population_end", population_end),
    }
    stocks = {
        "start": _validate_stocks(stocks_start, "stocks_start"),
        "end": _validate_stocks(stocks_end, "stocks_end"),
    }
    if events is None:
        events = []
    if not isinstance(events, list):
        raise TypeError(
            f"events must be a list, got {type(events).__name__}")
    clean_events = [_validate_event(e, tick_start, tick_end)
                    for e in events]
    clean_events.sort(key=lambda e: e["tick"])
    clean_buildings = _validate_buildings(
        buildings if buildings is not None else [])
    clean_jobs = _validate_jobs(jobs)
    summary = _build_summary(year, season, population, stocks,
                             clean_events, partial)
    record = {
        "version": RECORD_VERSION,
        "year": year,
        "season": season,
        "tick_start": tick_start,
        "tick_end": tick_end,
        "partial": partial,
        "population": population,
        "stocks": stocks,
        "events": clean_events,
        "buildings": clean_buildings,
        "jobs": clean_jobs,
        "eventless": len(clean_events) == 0,
        "summary": summary,
    }
    return validate_season_record(record)


# ----------------------------------------------------------------------
# Files: layout, rendering, writing, reading
# ----------------------------------------------------------------------

def history_dir(state_dir: str | Path) -> Path:
    """``history/`` under the daemon state dir."""
    return Path(state_dir) / "history"


def season_filename(year: int, season: str) -> str:
    """``125-spring`` for year 125, season Spring."""
    _require_int("year", year, 1, None)
    if season not in SEASONS:
        raise ValueError(f"unknown season: {season!r}")
    return f"{year}-{season.lower()}"


def season_paths(state_dir: str | Path, year: int,
                 season: str) -> tuple[Path, Path]:
    """(markdown path, JSON path) for one season's record."""
    stem = history_dir(state_dir) / season_filename(year, season)
    return stem.with_suffix(".md"), stem.with_suffix(".json")


def render_season_markdown(record: dict[str, Any]) -> str:
    """Render the markdown file from a validated record."""
    rec = validate_season_record(record)
    lines = [f"## {rec['season']} {rec['year']}"]
    if rec["partial"]:
        lines.append("")
        lines.append("Partial season: the run ended before it finished.")
    lines.append("")
    pop = rec["population"]
    lines.append(f"Population: {_fmt_count(pop['start'])} to "
                 f"{_fmt_count(pop['end'])} citizens.")
    start = rec["stocks"]["start"]
    end = rec["stocks"]["end"]
    lines.append(
        "Stocks: drink "
        f"{_fmt_count(start['drink'])} to {_fmt_count(end['drink'])}, "
        f"food {_fmt_count(start['food'])} to {_fmt_count(end['food'])}, "
        f"wood {_fmt_count(start['wood'])} to {_fmt_count(end['wood'])}.")
    jobs = rec["jobs"]
    lines.append(f"Jobs: {jobs['completed']} completed, "
                 f"{jobs['failed']} failed.")
    if rec["buildings"]:
        built = ", ".join(
            f"{b['kind']} x{b['count']}" for b in rec["buildings"])
        lines.append(f"Buildings created: {built}.")
    else:
        lines.append("Buildings created: none.")
    lines.append("")
    if rec["eventless"]:
        lines.append("Nothing notable happened this season.")
    else:
        lines.append("Notable events:")
        for event in rec["events"]:
            who = ""
            if "dwarf" in event:
                who = f" {event['dwarf']}"
            elif "unit_id" in event:
                who = f" unit {event['unit_id']}"
            detail = event.get("detail", "")
            lines.append(f"- {event['kind']}{who}"
                         f" (tick {event['tick']}): {detail}"
                         if detail else
                         f"- {event['kind']}{who}"
                         f" (tick {event['tick']})")
    lines.append("")
    lines.append(rec["summary"])
    return "\n".join(lines) + "\n"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def write_season_record(state_dir: str | Path,
                        record: dict[str, Any]
                        ) -> tuple[Path, Path]:
    """Write one season record (JSON, then markdown), atomically.

    Overwrite guard: a complete record is never replaced by a
    partial one, and a complete record is never replaced by another
    complete one. A partial record may be replaced by a complete
    one, or by a newer partial one (a later run end).
    """
    rec = validate_season_record(record)
    md_path, json_path = season_paths(
        state_dir, rec["year"], rec["season"])
    if json_path.exists():
        try:
            existing = json.loads(json_path.read_text())
        except (OSError, ValueError) as exc:
            raise ValueError(
                f"existing history file is unreadable: "
                f"{json_path}: {exc}") from exc
        if not isinstance(existing, dict):
            raise ValueError(
                f"existing history file is not a record: {json_path}")
        if not existing.get("partial"):
            # A complete record (or one with no partial flag, which
            # is treated as complete) is never overwritten.
            raise ValueError(
                f"refusing to overwrite the complete record for "
                f"{rec['season']} {rec['year']}")
    _atomic_write(json_path,
                  json.dumps(rec, indent=2) + "\n")
    _atomic_write(md_path, render_season_markdown(rec))
    return md_path, json_path


def read_season_record(state_dir: str | Path, year: int,
                       season: str) -> Optional[dict[str, Any]]:
    """Read one season record, or None when it does not exist.

    A corrupt file raises ValueError: a broken record is a defect,
    not an absence.
    """
    _require_int("year", year, 1, None)
    if season not in SEASONS:
        raise ValueError(f"unknown season: {season!r}")
    _, json_path = season_paths(state_dir, year, season)
    if not json_path.exists():
        return None
    try:
        record = json.loads(json_path.read_text())
    except (OSError, ValueError) as exc:
        raise ValueError(
            f"history file is unreadable: {json_path}: {exc}") from exc
    return validate_season_record(record)


def list_season_records(state_dir: str | Path
                        ) -> list[dict[str, Any]]:
    """Every season record, chronologically. Empty list when the
    history dir does not exist yet."""
    dir_path = history_dir(state_dir)
    if not dir_path.exists():
        return []
    records = []
    for json_path in sorted(dir_path.glob("*.json")):
        try:
            record = json.loads(json_path.read_text())
        except (OSError, ValueError) as exc:
            raise ValueError(
                f"history file is unreadable: {json_path}: {exc}"
                ) from exc
        records.append(validate_season_record(record))
    records.sort(key=lambda r: (r["year"], season_index(r["season"])))
    return records


def void_season_records_after(state_dir: str | Path, year: int,
                              season: str) -> list[tuple[int, str]]:
    """Delete every season record the fort has not reached yet
    (LP-24: the fort was rewound to ``(year, season)`` and the
    records past it describe a timeline that no longer exists).
    Returns the voided (year, season) keys, chronologically.

    A record is void when its season is strictly after the fort's
    current season — or when it IS the current season and is
    complete. A complete record for the current season is always
    stale: a complete record is written only when the fort LEAVES
    a season (the boundary write, the ended-partials sweep), so a
    fort still in that season cannot have completed it in this
    timeline — and keeping it would block the real complete write
    forever, since write_season_record refuses to overwrite a
    complete record. A PARTIAL record for the current season is
    kept: it describes the season in progress and is overwritten
    by the next run-end partial or the season-end complete write,
    so it self-heals. Earlier seasons are kept whole: Spring
    129's complete record still describes months the rewound fort
    already lived through.

    Both files go (.json and .md): the history route reads the
    JSON, the markdown is its render. A missing history dir voids
    nothing. Raises TypeError/ValueError on a bad (year, season)
    or ValueError on a corrupt history file — the caller fails
    safe (voids nothing) instead of deleting on a half-read
    listing: a corrupt file is an error, never a silent skip
    (module rule), and deleting from a listing that failed to
    validate could drop the wrong seasons.
    """
    _require_int("year", year, 1, None)
    if season not in SEASONS:
        raise ValueError(f"unknown season: {season!r}")
    fort_key = (year, season_index(season))
    records = list_season_records(state_dir)
    voided: list[tuple[int, str]] = []
    for rec in records:
        rec_key = (rec["year"], season_index(rec["season"]))
        stale = rec_key > fort_key or (
            rec_key == fort_key and not rec["partial"])
        if not stale:
            continue
        md_path, json_path = season_paths(
            state_dir, rec["year"], rec["season"])
        json_path.unlink(missing_ok=True)
        md_path.unlink(missing_ok=True)
        voided.append((rec["year"], rec["season"]))
    return voided


# ----------------------------------------------------------------------
# Querying (the GET /v1/history filters)
# ----------------------------------------------------------------------

def query_history(state_dir: str | Path, *,
                  year: Optional[int] = None,
                  season: Optional[str] = None,
                  kind: Optional[str] = None,
                  dwarf: Optional[Any] = None,
                  limit: Optional[int] = None
                  ) -> list[dict[str, Any]]:
    """Query season records, chronologically.

    ``year`` and ``season`` narrow the records. ``kind`` keeps
    only records with an event of that kind, and narrows each
    record's events list to that kind (the counts stay
    whole-season). ``dwarf`` is a name (str) or a unit id (int)
    and keeps only records with an event naming that dwarf.
    ``limit`` returns the last N matching records. A missing
    history dir returns an empty list. Malformed filter values
    raise ValueError.
    """
    if year is not None:
        _require_int("year", year, 1, None)
    if season is not None and season not in SEASONS:
        raise ValueError(f"unknown season: {season!r}")
    if kind is not None and kind not in EVENT_KINDS:
        raise ValueError(f"unknown event kind: {kind!r}")
    if dwarf is not None:
        if isinstance(dwarf, bool) or not isinstance(dwarf, (str, int)):
            raise TypeError(
                "dwarf must be a name (str) or a unit id (int), "
                f"got {type(dwarf).__name__}")
        if isinstance(dwarf, str) and not dwarf.strip():
            raise ValueError("dwarf must not be empty")
        if isinstance(dwarf, int) and dwarf < 0:
            raise ValueError(f"dwarf unit id must be >= 0, got {dwarf}")
    if limit is not None:
        _require_int("limit", limit, 1, None)
    records = list_season_records(state_dir)
    out: list[dict[str, Any]] = []
    for record in records:
        if year is not None and record["year"] != year:
            continue
        if season is not None and record["season"] != season:
            continue
        events = record["events"]
        if kind is not None:
            events = [e for e in events if e["kind"] == kind]
            if not events:
                continue
        if dwarf is not None:
            def _names(e: dict[str, Any]) -> bool:
                if isinstance(dwarf, str):
                    return e.get("dwarf") == dwarf
                return e.get("unit_id") == dwarf
            events = [e for e in events if _names(e)]
            if not events:
                continue
        if kind is not None or dwarf is not None:
            record = dict(record)
            record["events"] = events
            record["eventless"] = len(events) == 0
        out.append(record)
    if limit is not None:
        out = out[-limit:]
    return out


# ----------------------------------------------------------------------
# Yearly rolling summaries (R2-27 remainder, yearly half)
# ----------------------------------------------------------------------

def build_year_summary(records: Any) -> dict[str, Any]:
    """Roll one year's season records up into a yearly summary.

    Derived, never persisted: the summary is computed from the
    season records on disk at query time, so it can never disagree
    with them and a rewind that voids season records voids the
    yearly view with them (no second file to keep in sync, and no
    yearly ``.json`` for ``list_season_records`` to misread as a
    season record). ``records`` must be a non-empty list of season
    records all from one year, at most one per season; each is
    re-validated, so malformed input fails loudly.

    Honesty rules carry over: population/stocks start come from
    the earliest recorded season's start and end from the latest
    recorded season's end, None when that evidence is None (never
    backfilled from a neighbouring season, never zero). A year is
    ``complete`` only with all four seasons present and none
    partial; anything else is ``partial`` and names the seasons
    actually recorded, so a one-season year never reads as a
    whole year.
    """
    if not isinstance(records, list):
        raise TypeError(
            f"records must be a list, got {type(records).__name__}")
    if not records:
        raise ValueError("records must not be empty")
    clean = [validate_season_record(r) for r in records]
    years = {r["year"] for r in clean}
    if len(years) != 1:
        raise ValueError(
            f"records span multiple years: {sorted(years)}")
    year = clean[0]["year"]
    seasons_seen = [r["season"] for r in clean]
    if len(set(seasons_seen)) != len(seasons_seen):
        raise ValueError(
            f"duplicate season records for year {year}: "
            f"{sorted(seasons_seen)}")
    clean.sort(key=lambda r: season_index(r["season"]))
    complete = len(clean) == len(SEASONS) and not any(
        r["partial"] for r in clean)
    population = {"start": clean[0]["population"]["start"],
                  "end": clean[-1]["population"]["end"]}
    stocks = {"start": dict(clean[0]["stocks"]["start"]),
              "end": dict(clean[-1]["stocks"]["end"])}
    events = [e for r in clean for e in r["events"]]
    counts = _event_counts(events)
    buildings: dict[str, int] = {}
    for r in clean:
        for b in r["buildings"]:
            buildings[b["kind"]] = buildings.get(b["kind"], 0) \
                + b["count"]
    jobs = {"completed": sum(r["jobs"]["completed"] for r in clean),
            "failed": sum(r["jobs"]["failed"] for r in clean),
            "by_type": {}}
    for r in clean:
        for kind, count in r["jobs"]["by_type"].items():
            jobs["by_type"][kind] = jobs["by_type"].get(kind, 0) \
                + count
    jobs["by_type"] = dict(sorted(jobs["by_type"].items()))
    seasons = [r["season"] for r in clean]
    summary = (f"Year {year}: {_pop_bit(population)}, "
               f"{_drink_bit(stocks)}; "
               f"{_event_bit(counts, 'year')}.")
    if not complete:
        summary += (f" (partial year: {', '.join(seasons)} "
                    f"recorded)")
    return {
        "version": RECORD_VERSION,
        "year": year,
        "seasons": seasons,
        "seasons_complete": sum(1 for r in clean
                                if not r["partial"]),
        "complete": complete,
        "partial": not complete,
        "population": population,
        "stocks": stocks,
        "event_counts": counts,
        "event_total": len(events),
        "eventless": len(events) == 0,
        "buildings": [{"kind": kind, "count": count}
                      for kind, count in sorted(buildings.items())],
        "jobs": jobs,
        "season_summaries": {r["season"]: r["summary"]
                             for r in clean},
        "summary": summary,
    }


def query_year_summaries(state_dir: str | Path, *,
                         year: Optional[int] = None,
                         limit: Optional[int] = None
                         ) -> list[dict[str, Any]]:
    """Yearly rolling summaries, chronologically.

    One summary per year that has at least one season record,
    derived from those records (see ``build_year_summary``).
    ``year`` narrows to one year; ``limit`` returns the last N
    years. A missing history dir returns an empty list.
    Malformed filter values raise TypeError/ValueError.
    """
    if year is not None:
        _require_int("year", year, 1, None)
    if limit is not None:
        _require_int("limit", limit, 1, None)
    by_year: dict[int, list[dict[str, Any]]] = {}
    for record in list_season_records(state_dir):
        if year is not None and record["year"] != year:
            continue
        by_year.setdefault(record["year"], []).append(record)
    out = [build_year_summary(by_year[y]) for y in sorted(by_year)]
    if limit is not None:
        out = out[-limit:]
    return out


# ----------------------------------------------------------------------
# General question retrieval (R2-27 remainder, retrieval half)
# ----------------------------------------------------------------------

#: Words that carry no retrieval signal in a question ("when did
#: Moldath die?" -> moldath + death). Dropped before matching; a
#: question of only stopwords is malformed, never "match all".
_QUESTION_STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "of", "in", "on", "at", "to",
    "for", "from", "with", "was", "were", "is", "are", "did", "do",
    "does", "when", "what", "who", "where", "why", "how", "which",
    "any", "there", "have", "has", "had", "been", "it", "its",
    "this", "that", "ever", "happen", "happened",
})

#: Question words mapped to the record's own vocabulary, so "die"
#: finds the death event even when its detail says "bled out".
#: Applied to query terms and indexed tokens alike.
_TERM_SYNONYMS = {
    "die": "death", "died": "death", "dead": "death",
    "killed": "death", "arrive": "arrival", "arrived": "arrival",
    "migrant": "arrival", "born": "birth", "baby": "birth",
    "left": "departure", "departed": "departure",
    "sieged": "siege", "invasion": "siege", "attacked": "siege",
    "traded": "trade", "trading": "trade",
    "cancelled": "cancellation", "canceled": "cancellation",
    "finished": "completion", "completed": "completion",
}

_MAX_QUESTION_CHARS = 500
_MAX_QUESTION_TERMS = 20


def _search_tokens(text: str) -> list[str]:
    """Normalised tokens: accent-folded, case-folded, split on
    non-alphanumerics, naive plural strip, synonym-canonicalised.
    The same normalisation runs on the question and on the record,
    so "Uzolònul" and "uzolonul" meet, and "arrivals" meets the
    arrival kind."""
    folded = "".join(
        ch for ch in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(ch)).casefold()
    tokens = []
    for raw in re.findall(r"[a-z0-9]+", folded):
        token = raw
        if len(token) > 3 and token.endswith("s") \
                and not token.endswith("ss"):
            token = token[:-1]
        tokens.append(_TERM_SYNONYMS.get(token, token))
    return tokens


def _question_terms(question: Any) -> list[str]:
    if not isinstance(question, str):
        raise TypeError(
            "question must be a string, got "
            f"{type(question).__name__}")
    if len(question) > _MAX_QUESTION_CHARS:
        raise ValueError(
            f"question too long (>{_MAX_QUESTION_CHARS} chars)")
    terms: list[str] = []
    for token in _search_tokens(question):
        if token in _QUESTION_STOPWORDS or token in terms:
            continue
        terms.append(token)
    if not terms:
        raise ValueError(
            "question has no searchable terms: " f"{question!r}")
    if len(terms) > _MAX_QUESTION_TERMS:
        raise ValueError(
            f"question has too many terms (>{_MAX_QUESTION_TERMS})")
    return terms


def search_history(state_dir: str | Path, question: Any, *,
                   year: Optional[int] = None,
                   season: Optional[str] = None,
                   limit: Optional[int] = None
                   ) -> list[dict[str, Any]]:
    """Answer a general question from the season records (R2-27).

    Deterministic retrieval, no model and no guessing: the
    question is tokenised (stopwords dropped, synonyms mapped to
    the record vocabulary, accents folded) and a season record
    is a hit only when EVERY term appears somewhere in it --
    summary, season/year, an event's kind/dwarf/detail, a
    building kind, a job type, or a stock/population field that
    actually has evidence (a null stock never matches its name).
    Hits are chronological, ``limit`` keeps the last N, and each
    hit carries its evidence: the matched terms, which fields
    matched, and the events/buildings that matched at least one
    term. A question nothing matches returns [], never a
    near-miss dressed as an answer. Malformed questions and
    filters raise TypeError/ValueError.
    """
    terms = _question_terms(question)
    if year is not None:
        _require_int("year", year, 1, None)
    if season is not None and season not in SEASONS:
        raise ValueError(f"unknown season: {season!r}")
    if limit is not None:
        _require_int("limit", limit, 1, None)
    wanted = set(terms)
    hits: list[dict[str, Any]] = []
    for record in list_season_records(state_dir):
        if year is not None and record["year"] != year:
            continue
        if season is not None and record["season"] != season:
            continue
        fields: dict[str, set[str]] = {
            "season": set(_search_tokens(
                f"{record['season']} {record['year']}")),
            "summary": set(_search_tokens(record["summary"])),
            "jobs": set(_search_tokens(
                " ".join(record["jobs"]["by_type"]))),
        }
        stocks = [name for name in STOCK_FIELDS
                  if record["stocks"]["start"][name] is not None
                  or record["stocks"]["end"][name] is not None]
        fields["stocks"] = set(stocks)
        if record["population"]["start"] is not None \
                or record["population"]["end"] is not None:
            fields["population"] = {"population", "citizen"}
        event_tokens = [
            set(_search_tokens(" ".join(
                str(event.get(key) or "")
                for key in ("kind", "dwarf", "detail"))))
            for event in record["events"]]
        building_tokens = [
            set(_search_tokens(building["kind"]))
            for building in record["buildings"]]
        present = set().union(*fields.values(), *event_tokens,
                              *building_tokens) \
            if (fields or event_tokens or building_tokens) else set()
        if not wanted <= present:
            continue
        matched_in = sorted(
            name for name, tokens in fields.items()
            if wanted & tokens)
        events = [event for event, tokens
                  in zip(record["events"], event_tokens)
                  if wanted & tokens]
        if events:
            matched_in.append("events")
        buildings = [building for building, tokens
                     in zip(record["buildings"], building_tokens)
                     if wanted & tokens]
        if buildings:
            matched_in.append("buildings")
        hits.append({
            "year": record["year"],
            "season": record["season"],
            "partial": record["partial"],
            "summary": record["summary"],
            "matched_terms": list(terms),
            "matched_in": sorted(matched_in),
            "events": events,
            "buildings": buildings,
        })
    if limit is not None:
        hits = hits[-limit:]
    return hits


# ----------------------------------------------------------------------
# Causal linking (R2-27 remainder, causal half -- first slice)
# ----------------------------------------------------------------------

#: Link rules: (relation, cause kinds, effect kinds, identity,
#: window in ticks, strength). Identity is "unit" (same unit_id,
#: or same dwarf name when neither event carries an id),
#: "caravan" (same caravan_id when both carry one, else plain
#: sequence), or "temporal" (order + window only). Strength says
#: how much the record itself supports: "same_unit"/"same_caravan"
#: links rest on a recorded identity, "precondition" on a recorded
#: identity plus a life-course ordering (an arrival precedes that
#: unit's later distress/death; it does not explain it), and
#: "temporal_only" is a candidate the record cannot confirm (a
#: death inside a siege window may have another cause entirely).
#: No rule invents a cause the record does not show, and every
#: link carries its basis so a reader can discount it.
_CAUSAL_RULES = (
    ("distress_preceded_death", ("distress",), ("death",),
     "unit", TICKS_PER_SEASON, "same_unit"),
    ("need_relieved", ("distress",), ("completion",),
     "unit", 7 * TICKS_PER_DAY, "same_unit"),
    ("mood_outcome", ("mood",), ("completion", "cancellation"),
     "unit", TICKS_PER_SEASON, "same_unit"),
    ("caravan_visit_outcome", ("caravan",), ("trade", "departure"),
     "caravan", TICKS_PER_SEASON, "same_caravan"),
    ("death_during_siege_window", ("siege",), ("death",),
     "temporal", 14 * TICKS_PER_DAY, "temporal_only"),
    ("same_unit_later", ("arrival", "birth"),
     ("distress", "death", "departure"),
     "unit", TICKS_PER_YEAR, "precondition"),
)

#: Need-relief detail pairs: a distress detail naming the need
#: ("thirst timer ...", the live _distress_for shape) relieved by
#: a completion whose detail is the matching job type ("Drink2",
#: the live job_completed shape). A distress/completion pair for
#: the same unit whose details do not line up is NOT linked: a
#: thirsty dwarf finishing a bed is not relief.
_NEED_RELIEF = (
    ("thirst", "drink"),
    ("hunger", "eat"),
    ("sleepiness", "sleep"),
)


def _event_ref(record: dict[str, Any],
               event: dict[str, Any]) -> dict[str, Any]:
    ref: dict[str, Any] = {"year": record["year"],
                           "season": record["season"],
                           "kind": event["kind"],
                           "tick": event["tick"]}
    for key in ("dwarf", "unit_id", "caravan_id", "detail"):
        if key in event:
            ref[key] = event[key]
    return ref


def _same_unit(cause: dict[str, Any], effect: dict[str, Any]) -> bool:
    if "unit_id" in cause and "unit_id" in effect:
        return cause["unit_id"] == effect["unit_id"]
    if "unit_id" in cause or "unit_id" in effect:
        # One side identified, the other only named: the record
        # cannot prove they are the same unit.
        return False
    return ("dwarf" in cause and "dwarf" in effect
            and cause["dwarf"] == effect["dwarf"])


def _need_relieved(cause: dict[str, Any],
                   effect: dict[str, Any]) -> bool:
    need = str(cause.get("detail") or "").casefold()
    job = str(effect.get("detail") or "").casefold()
    return any(n in need and job.startswith(j)
               for n, j in _NEED_RELIEF)


def causal_links(state_dir: str | Path, *,
                 year: Optional[int] = None,
                 season: Optional[str] = None,
                 kind: Optional[str] = None,
                 dwarf: Optional[Any] = None,
                 limit: Optional[int] = None
                 ) -> list[dict[str, Any]]:
    """Causal links between recorded events, across seasons.

    Derived at query time from the season records (never
    persisted, so a rewind that voids records voids their links
    too). Events from every record are flattened onto one
    absolute timeline -- (year, year_tick), so a Winter distress
    can link to a Spring death -- and each rule in
    ``_CAUSAL_RULES`` links an effect to the NEAREST preceding
    cause that satisfies it (identity + window), never to every
    earlier candidate: repeated distress for one dwarf links the
    death to the latest distress, not to all of them. A link is
    evidence, not a verdict: ``strength`` and ``basis`` say what
    the record supports, and a ``temporal_only`` link (death in a
    siege window) is a candidate, not an asserted cause. Events
    with no rule-satisfying predecessor get no link; nothing is
    invented to complete a chain.

    Filters narrow the EFFECT: ``year``/``season`` its record,
    ``kind`` its event kind, ``dwarf`` (name or unit id) either
    endpoint. ``limit`` keeps the last N links, chronological by
    effect. Malformed filters raise TypeError/ValueError.
    """
    if year is not None:
        _require_int("year", year, 1, None)
    if season is not None and season not in SEASONS:
        raise ValueError(f"unknown season: {season!r}")
    if kind is not None and kind not in EVENT_KINDS:
        raise ValueError(f"unknown event kind: {kind!r}")
    if dwarf is not None:
        if isinstance(dwarf, bool) \
                or not isinstance(dwarf, (str, int)):
            raise TypeError(
                "dwarf must be a name (str) or a unit id (int), "
                f"got {type(dwarf).__name__}")
        if isinstance(dwarf, str) and not dwarf.strip():
            raise ValueError("dwarf must not be empty")
        if isinstance(dwarf, int) and dwarf < 0:
            raise ValueError(
                f"dwarf unit id must be >= 0, got {dwarf}")
    if limit is not None:
        _require_int("limit", limit, 1, None)
    # Flatten onto one absolute timeline. The absolute tick is
    # year * TICKS_PER_YEAR + year_tick: monotone across the year
    # rollover, which a bare year_tick comparison is not.
    flat: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
    for record in list_season_records(state_dir):
        for event in record["events"]:
            absolute = record["year"] * TICKS_PER_YEAR \
                + event["tick"]
            flat.append((absolute, record, event))
    flat.sort(key=lambda item: item[0])
    links: list[dict[str, Any]] = []
    for relation, cause_kinds, effect_kinds, identity, window, \
            strength in _CAUSAL_RULES:
        causes = [item for item in flat
                  if item[2]["kind"] in cause_kinds]
        if not causes:
            continue
        for absolute, record, effect in flat:
            if effect["kind"] not in effect_kinds:
                continue
            # Nearest preceding cause: scan causes newest-first
            # and stop at the first that satisfies the rule (or
            # when the window closes). Records can hold thousands
            # of routine completions, so an all-pairs scan would
            # grow quadratically with fort age.
            best: Optional[tuple[int, dict[str, Any],
                                 dict[str, Any]]] = None
            for cand in reversed(causes):
                gap = absolute - cand[0]
                if gap > window:
                    break
                if gap <= 0:
                    continue
                if identity == "unit" and not _same_unit(
                        cand[2], effect):
                    continue
                if relation == "need_relieved" and not \
                        _need_relieved(cand[2], effect):
                    continue
                if identity == "caravan" \
                        and "caravan_id" in cand[2] \
                        and "caravan_id" in effect \
                        and cand[2]["caravan_id"] \
                        != effect["caravan_id"]:
                    continue
                best = cand
                break
            if best is None:
                continue
            link_strength = strength
            if identity == "caravan" and not (
                    "caravan_id" in best[2]
                    and "caravan_id" in effect):
                # Sequence only: the nearest caravan before a
                # departure/trade, with no recorded identity
                # proving it is the same caravan.
                link_strength = "sequence"
            links.append({
                "relation": relation,
                "strength": link_strength,
                "basis": identity,
                "tick_gap": absolute - best[0],
                "cause": _event_ref(best[1], best[2]),
                "effect": _event_ref(record, effect),
                "_effect_absolute": absolute,
            })
    links.sort(key=lambda link: (link["_effect_absolute"],
                                 link["relation"]))
    out: list[dict[str, Any]] = []
    for link in links:
        effect = link["effect"]
        if year is not None and effect["year"] != year:
            continue
        if season is not None and effect["season"] != season:
            continue
        if kind is not None and effect["kind"] != kind:
            continue
        if dwarf is not None:
            def _names(ref: dict[str, Any]) -> bool:
                if isinstance(dwarf, str):
                    return ref.get("dwarf") == dwarf
                return ref.get("unit_id") == dwarf
            if not (_names(link["cause"]) or _names(effect)):
                continue
        out.append({k: v for k, v in link.items()
                    if not k.startswith("_")})
    if limit is not None:
        out = out[-limit:]
    return out
