"""Backfill the Store's deaths table from the durable bus journal.

LP-9 follow-up (2026-11-29): ``daemon._record_recent_deaths`` sweeps
only ``self._recent_events``, an in-memory rolling buffer capped at
the last 200 events — a death is recorded only if its ``unit_death``
bus event is still inside that window when a snapshot runs. Live
proof: the deaths table held 158 rows and contained Mûthkat (5065)
@374306 + Sazir (5679) @374983, but NOT Shorast (5064) @369706, Avuz
(5067) @371223, or Cog (1778) @373156 — all three died in the LP-13
window and their bus events exist in the durable journal
(``~/.config/df-agent-harness/events.jsonl``, evt-9188/9249/9339)
but had scrolled out of the 200-event window before the sweep ran.

The fix is the LP-12 precedent (commit 3fb7e50): seed from the
durable journal at daemon start. This module is the pure scan +
filter half of that fix — it reads the journal, collects the
``unit_death`` events, and returns the ones whose ``(unit_id, tick)``
pair is not yet in the Store. The coordinator wires it in at daemon
start (see docs/integrations/INTEGRATION-lp9-death-backfill.md); this module never
touches the daemon, the live game, or the bus.

Tolerance follows :func:`events.known_arrival_ids_from_journal` and
:meth:`events.EventBus._load_journal`: a missing journal file means
a fresh fort (empty result), and malformed lines are skipped — a
corrupt line must not kill daemon start. One deliberate asymmetry:
a ``unit_death`` event whose ``unit_id`` is present but not a strict
``int`` raises :class:`TypeError` loudly (bools are not ints), like
the LP-12 seed validation in ``DiffDetector.__init__`` — silently
dropping a death on a type error would hide a corrupt journal. A
``unit_death`` event with a missing or non-int ``tick`` (``make_event``
can stamp ``tick=None``) cannot be keyed (the Store's deaths PRIMARY
KEY is ``(unit_id, tick)``) and is skipped.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from .store import diagnose_death

if TYPE_CHECKING:
    from .store import Store

__all__ = ["JournalDeath", "collect_journal_deaths", "missing_deaths",
           "record_missing_deaths"]


@dataclass(frozen=True)
class JournalDeath:
    """One death announced on the bus: ``unit_id`` died at ``tick``.

    ``tick`` is the ABSOLUTE tick (LP-14): the journal event's
    year_tick converted with its calendar year. Frozen and
    hashable, so a list of them dedupes with a set and compares
    directly against the Store's ``(unit_id, tick)`` keys.
    """
    unit_id: int
    tick: int


def _iter_journal_events(path: Path | str):
    """Yield the dict events of a bus journal, skipping bad lines.

    A missing file (or an unreadable one) yields nothing, like
    ``known_arrival_ids_from_journal``. Lines that are not JSON or
    not dicts are skipped here; the callers below apply the
    ``unit_death``-specific checks.
    """
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        yield event


def collect_journal_deaths(path: Path | str) -> list[JournalDeath]:
    """Every ``unit_death`` in the bus journal, deduped, in order.

    Scans the full journal, not just the bus ring's last 1000
    events — a death announced long ago must still backfill. The
    journal is ~2.4 MB; a full scan at daemon start is acceptable
    (LP-12 review). Duplicates in the journal (the same death
    published twice) collapse to one entry: the first occurrence
    wins, journal order is preserved.

    Raises :class:`TypeError` on a ``unit_death`` event whose
    ``data.unit_id`` is present but not a strict ``int`` — bools
    included (``type(uid) is int``, not ``isinstance``). Events
    with no ``data`` dict, no ``unit_id`` key, or a missing /
    non-int ``tick`` are skipped: they cannot be attributed or
    keyed. LP-14: the returned tick is ABSOLUTE — the event's
    year_tick converted with its calendar ``year``. An event with
    no usable year keeps its bare year_tick (a pre-fix-style row,
    still readable by the year-local readers; the upsert in
    ``record_death`` makes re-recording it harmless).
    """
    from .clock import absolute_tick
    out: list[JournalDeath] = []
    seen: set[JournalDeath] = set()
    for event in _iter_journal_events(path):
        if event.get("type") != "unit_death":
            continue
        data = event.get("data")
        if not isinstance(data, dict):
            continue
        if "unit_id" not in data:
            continue
        uid = data["unit_id"]
        if type(uid) is not int:
            raise TypeError(
                "unit_death event has non-int unit_id: "
                f"{uid!r} (seq {event.get('seq')!r})")
        tick = event.get("tick")
        if type(tick) is not int:
            continue
        year = event.get("year")
        if type(year) is int:
            tick = absolute_tick(year, tick)
        death = JournalDeath(unit_id=uid, tick=tick)
        if death not in seen:
            seen.add(death)
            out.append(death)
    return out


def _validate_recorded(
        recorded: set[tuple[int, int]] | frozenset[tuple[int, int]]
        ) -> set[tuple[int, int]]:
    """A ``recorded`` set must be exactly ``(unit_id, tick)`` int
    pairs — a bug, not a default, like the LP-12 seed validation:
    it raises :class:`TypeError` instead of silently treating a
    wrong-typed set as empty (which would re-record everything).
    """
    if not isinstance(recorded, (set, frozenset)):
        raise TypeError(
            "recorded must be a set of (unit_id, tick) int pairs, "
            f"got {type(recorded).__name__}")
    for pair in recorded:
        if not isinstance(pair, tuple) or len(pair) != 2 \
                or type(pair[0]) is not int or type(pair[1]) is not int:
            raise TypeError(
                "recorded must contain only (unit_id, tick) int "
                f"pairs, got {pair!r}")
    return set(recorded)


def missing_deaths(
        path: Path | str,
        recorded: set[tuple[int, int]] | frozenset[tuple[int, int]]
        ) -> list[JournalDeath]:
    """Journal deaths whose ``(unit_id, tick)`` is not in ``recorded``.

    ``recorded`` is the Store's deaths keys — ``{(d["unit_id"],
    d["tick"]) for d in store.deaths()}``. Idempotent: calling it
    twice with the same ``recorded`` set returns the same list, and
    a death already recorded never comes back. Journal order is
    preserved (oldest first), so the daemon records them in the
    order they happened.
    """
    known = _validate_recorded(recorded)
    return [d for d in collect_journal_deaths(path)
            if (d.unit_id, d.tick) not in known]


def record_missing_deaths(
        store: "Store", journal_path: Path | str,
        reports: Optional[list[str]] = None
        ) -> list[JournalDeath]:
    """Backfill every missing journal death into ``store``.

    The one-call wiring for daemon start: reads the Store's recorded
    ``(unit_id, tick)`` pairs, finds the journal deaths not yet in
    them, attributes each cause with :func:`store.diagnose_death`
    from the unit's Store history (same attribution the per-snapshot
    sweep uses), and records it with ``store.record_death``.
    ``record_death`` upserts on ``(unit_id, tick)``, so a death
    recorded between the read and the write is still harmless.
    Returns the deaths actually recorded (empty when the Store is
    already complete). ``reports`` is the snapshot's announcements
    list, passed through to ``diagnose_death``; ``None`` at daemon
    start, when no snapshot has run yet, is fine.
    """
    recorded = {(d["unit_id"], d["tick"]) for d in store.deaths()}
    missing = missing_deaths(journal_path, recorded)
    for death in missing:
        history = store.unit_history(death.unit_id)
        cause, ref = diagnose_death(death.unit_id, history, reports)
        store.record_death(death.tick, death.unit_id, cause, ref)
    return missing
