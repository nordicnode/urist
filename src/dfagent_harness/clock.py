"""Absolute game clock: one monotonic tick across year boundaries.

LP-14 (2026-11-29): the year tick wraps 403199 -> 0 at every New
Year, and ``sample_daily`` compared raw year ticks. Its reload check
(``tick < last_sample_tick``) therefore fired at EVERY year boundary
— not just on a genuine reload — and ``Store.clear_timeline`` wiped
trends, unit_history AND deaths. Proven live 2026-11-29: the fort
crossed year 127 -> 128 and the deaths table collapsed from 158 rows
to ~50, unit_history was wiped (later death diagnoses read
"unknown — no history recorded for this dwarf"), and burn-rate
trends reset. The LP-9 backfilled death rows would be wiped again
at the 129 boundary.

The fix (option (a)): compare ABSOLUTE ticks — ``year *
TICKS_PER_YEAR + year_tick`` — everywhere the timeline is ordered.
The observe status carries both halves (``status.lua``: ``year`` is
``df.global.cur_year``, ``year_tick`` is ``df.global.cur_year_tick``
in 0..403199, and ``date`` is the ``"128-02-13"`` form of the same
pair), so the absolute tick is exact, with no new data to collect.

Why absolute ticks, not a (year, year_tick) pair comparison
(option (b)): a pair comparison needs the year of the last sample
persisted alongside the year_tick rows, leaving two clocks in the
Store and the same trap — any future reader comparing raw ticks —
in a new place. Absolute ticks are one clock: the reload check, the
day-advance gate, and the 7-day burn-rate windows all become plain
integer comparisons, and the burn windows keep working across a
boundary instead of going blind for the first week of each year
(``until_tick=year_tick`` excludes last year's rows today).

Edge cases and traps, all covered by tests/test_clock.py:

- The day-advance gate has the SAME wrap bug as the reload check:
  after a boundary the last sampled year_tick day is 335 and the new
  day is 0, so ``335 >= 0`` would skip sampling FOREVER. Fixing only
  the reload check freezes sampling; the gate must run on absolute
  days too. ``sample_decision`` orders the two checks (reload first,
  then the gate) so a reload still clears instead of skipping.
- An unparseable clock must NEVER clear: a missing/non-int/out-of-
  range ``year`` or ``year_tick`` (or a non-dict status/state) makes
  the parsers return None, and the caller then samples nothing and
  clears nothing. Fail closed, never wipe on bad input.
- Booleans are not ints here (``type(x) is int``): ``True`` as a
  year or tick is rejected, not read as 1.
- ``year`` must be >= 1 (DF calendar years; matches
  ``history.season_key``) and ``year_tick`` in 0..403199; 403200 is
  already next year's tick 0, never a valid year_tick.
- A reload to an earlier save is still detected: same year with a
  lower tick, or any earlier year, gives ``now < last`` and the
  decision is "reload" (the coordinator still calls
  ``clear_timeline`` there — the genuine-reload behaviour is kept).

Pre-existing rows (migration): rows written before this fix carry
year_ticks (< 403200) with no recorded year, so they cannot be
re-stamped exactly. They go stale-but-harmless: a post-fix absolute
tick (~51M at year 128) is greater than any of them, so no reload is
detected; the 7-day burn windows (``since = now - 7 * 1200``)
exclude them; ``ORDER BY tick`` sorts them before the new rows, so
``unit_history``'s most-recent-first reads and ``diagnose_death``'s
``history[-1]`` still land on the newest absolute row. The
coordinator must NOT clear the timeline at migration to "fix" the
old rows — that would destroy exactly the LP-9 deaths this fix
exists to protect. See docs/integrations/INTEGRATION.md for the full wiring list:
the Store writers that must convert to absolute ticks
(``sample_daily``, daemon deaths, death backfill), the readers
that must convert (``_stocks`` burn rates, the diary's year-local
day bounds), and the sites that stay year-local (season tracking,
the diary write trigger).
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from .store import TICKS_PER_DAY, TICKS_PER_YEAR

__all__ = [
    "SampleDecision",
    "absolute_tick",
    "absolute_tick_from_state",
    "absolute_tick_from_status",
    "day_index",
    "is_reload",
    "parse_clock",
    "sample_decision",
    "year_of",
    "year_tick_of",
]

#: What ``sample_decision`` returns: "sample" (take the day's
#: sample), "skip" (this absolute day was already sampled), or
#: "reload" (the clock went backwards — clear the timeline, then
#: sample). The coordinator maps "reload" to
#: ``store.clear_timeline()`` followed by the normal sample path.
SampleDecision = Literal["sample", "skip", "reload"]


def _require_clock_int(name: str, value: Any) -> int:
    """A clock half as a strict int (bools rejected), else TypeError.

    Mirrors ``history._require_int``'s type rule: ``isinstance``
    alone would accept ``True`` as 1.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(
            f"{name} must be an int, got {type(value).__name__}")
    return value


def absolute_tick(year: int, year_tick: int) -> int:
    """Absolute tick for a calendar year + a tick within that year.

    ``year * TICKS_PER_YEAR + year_tick``. Monotonic across year
    boundaries: (127, 403199) -> 51,609,599 and (128, 0) ->
    51,609,600 — a boundary advance is +1, never a wrap to 0.
    Raises TypeError on a non-int half (bool included) and
    ValueError on ``year < 1`` or ``year_tick`` outside
    0..403199.
    """
    _require_clock_int("year", year)
    _require_clock_int("year_tick", year_tick)
    if year < 1:
        raise ValueError(f"year must be >= 1, got {year}")
    if year_tick < 0 or year_tick >= TICKS_PER_YEAR:
        raise ValueError(
            f"year_tick must be in 0..{TICKS_PER_YEAR - 1}, "
            f"got {year_tick}")
    return year * TICKS_PER_YEAR + year_tick


def parse_clock(status: Any) -> Optional[tuple[int, int]]:
    """(year, year_tick) from an observe ``status`` dict, or None.

    The parser for untrusted input (a Lua JSON section): anything
    malformed — a non-dict status, a missing half, a non-int half,
    a bool, ``year < 1``, ``year_tick`` outside 0..403199 —
    returns None instead of raising, so the caller fails closed
    (no sample, no clear) instead of wiping on bad input.
    """
    if not isinstance(status, dict):
        return None
    year = status.get("year")
    year_tick = status.get("year_tick")
    if isinstance(year, bool) or not isinstance(year, int):
        return None
    if isinstance(year_tick, bool) or not isinstance(year_tick, int):
        return None
    if year < 1 or year_tick < 0 or year_tick >= TICKS_PER_YEAR:
        return None
    return year, year_tick


def absolute_tick_from_status(status: Any) -> Optional[int]:
    """Absolute tick from an observe ``status`` dict, or None when
    its clock is missing or malformed (see :func:`parse_clock`)."""
    parsed = parse_clock(status)
    if parsed is None:
        return None
    return absolute_tick(parsed[0], parsed[1])


def absolute_tick_from_state(state: Any) -> Optional[int]:
    """Absolute tick from a full observe ``state`` dict, or None.

    Reads ``state["status"]``; a non-dict state, a missing status,
    or a malformed clock all return None (fail closed).
    """
    if not isinstance(state, dict):
        return None
    return absolute_tick_from_status(state.get("status"))


def year_of(absolute: int) -> int:
    """Calendar year of an absolute tick."""
    _require_clock_int("absolute_tick", absolute)
    if absolute < 0:
        raise ValueError(
            f"absolute_tick must be >= 0, got {absolute}")
    return absolute // TICKS_PER_YEAR


def year_tick_of(absolute: int) -> int:
    """Tick within the year (0..403199) of an absolute tick.

    The read-side seam for year-local consumers (the diary's day
    bounds, season math): a Store tick reduced back to the
    year-local clock it is compared against.
    """
    _require_clock_int("absolute_tick", absolute)
    if absolute < 0:
        raise ValueError(
            f"absolute_tick must be >= 0, got {absolute}")
    return absolute % TICKS_PER_YEAR


def day_index(absolute: int) -> int:
    """Absolute day number of an absolute tick (``// 1200``).

    Monotonic across year boundaries — the day-advance gate runs
    on this, never on ``year_tick // 1200`` (which wraps 335 -> 0
    and would skip sampling forever after a boundary).
    """
    _require_clock_int("absolute_tick", absolute)
    if absolute < 0:
        raise ValueError(
            f"absolute_tick must be >= 0, got {absolute}")
    return absolute // TICKS_PER_DAY


def is_reload(last_absolute: Optional[int],
              now_absolute: int) -> bool:
    """True when the clock went backwards past the last sample.

    ``last_absolute`` is ``Store.latest_sample_tick()`` once the
    Store records absolute ticks (None when nothing was ever
    sampled — then nothing can have gone backwards). A year
    boundary is forward (``now > last``), never a reload.
    """
    _require_clock_int("now_absolute", now_absolute)
    if now_absolute < 0:
        raise ValueError(
            f"now_absolute must be >= 0, got {now_absolute}")
    if last_absolute is None:
        return False
    _require_clock_int("last_absolute", last_absolute)
    if last_absolute < 0:
        raise ValueError(
            f"last_absolute must be >= 0, got {last_absolute}")
    return now_absolute < last_absolute


def sample_decision(last_absolute: Optional[int],
                    now_absolute: int) -> SampleDecision:
    """What ``sample_daily`` should do with this tick.

    Reload is checked FIRST: a backwards clock must clear the
    timeline even though the (absolute) day also went backwards
    and the gate below would otherwise just skip. Then the gate:
    the same absolute day already sampled means "skip"; any
    forward move to a new absolute day means "sample". ``None``
    (never sampled) is always "sample".
    """
    if is_reload(last_absolute, now_absolute):
        return "reload"
    if last_absolute is not None \
            and day_index(last_absolute) >= day_index(now_absolute):
        return "skip"
    return "sample"
