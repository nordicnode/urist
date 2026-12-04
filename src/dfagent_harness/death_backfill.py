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
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from .store import diagnose_death

if TYPE_CHECKING:
    from .store import Store

__all__ = ["JournalDeath", "RefutedDeath", "collect_journal_deaths",
           "journal_refuted_death", "journal_refuted_deaths",
           "latest_sample_tick",
           "missing_deaths", "parse_refuted_death_detail",
           "record_missing_deaths",
           "refuted_death_detail", "refuting_sample_tick"]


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


@dataclass(frozen=True)
class RefutedDeath:
    """A ``unit_death`` the corroboration gate refused to record:
    ``unit_id`` was reported dead at ``death_tick`` (absolute),
    but the Store holds a unit_history sample for it at
    ``sample_tick`` — AFTER the death tick, so the unit was
    alive after it supposedly died. Frozen and hashable, so a
    list of them dedupes with a set and compares directly in
    tests.
    """
    unit_id: int
    death_tick: int
    sample_tick: int


def latest_sample_tick(store: "Store", unit_id: int) -> Optional[int]:
    """The latest Store unit_history sample tick for ``unit_id``,
    or None when the unit has no samples. Only strict-int ticks
    count (bools are not ints); a sample dict without an int
    ``tick`` is ignored, never treated as a refutation. A store
    without a ``unit_history`` method (an older test fake) yields
    None — the gate then fails OPEN (records the death) rather
    than gating on data it cannot read.
    """
    getter = getattr(store, "unit_history", None)
    if not callable(getter):
        return None
    latest: Optional[int] = None
    for sample in getter(unit_id) or []:
        if not isinstance(sample, dict):
            continue
        tick = sample.get("tick")
        if type(tick) is not int:
            continue
        if latest is None or tick > latest:
            latest = tick
    return latest


def refuting_sample_tick(store: "Store", unit_id: int,
                         death_tick: int) -> Optional[int]:
    """The corroboration gate (diary GAP fix, 2026-11-30): the
    Store sample tick that refutes a death at ``death_tick``
    (absolute), or None when the death is NOT refuted.

    A death is refuted iff the unit has a Store sample AFTER
    the death tick — the unit was alive after it supposedly
    died, so the bus/journal event is from a rewound timeline
    or a crash-day false report, not a real death. Live case:
    Logem (5073) has Store samples to tick 52285428, past both
    false death ticks 52177256 (bus seq 11724, tick 164456 —
    a death from a rewound timeline) and 52243087 (bus seq
    13101, tick 230287 — the LP-25 false death from the
    2026-11-30 15:10 UTC DF crash). Both rows were recorded by
    the un-gated backfill, and a death row is forever
    (``diary._dead_uids`` trusts it unconditionally), so the
    diary feed skipped the fort's only living citizen for 29
    straight GAP days.

    Strictly after: a sample AT the death tick does not refute
    (the unit may have been sampled that tick and died later
    in it). No later sample — or no samples at all — means not
    refuted: genuine deaths still land.
    """
    latest = latest_sample_tick(store, unit_id)
    if latest is not None and latest > death_tick:
        return latest
    return None


def refuted_death_detail(refuted: RefutedDeath) -> str:
    """One human-readable line for a gated-out death, naming
    the unit, the death tick, and the refuting sample tick —
    the refusal must be visible, never a silent drop (no event
    data is ever silently discarded)."""
    return (f"unit {refuted.unit_id} death at tick "
            f"{refuted.death_tick} refuted by Store sample at "
            f"tick {refuted.sample_tick} — not recorded")


# The detail line above, parsed back: the journal's
# ``death_refuted`` rows are the DURABLE refutation record
# (VG-41). The Store's unit_history is rewound by the
# crash-restart rewind-clear, but journal.db is append-only
# and is never rewound — so a refutation established when the
# evidence existed (e.g. Logem 5073 @52243087, refuted by the
# sample at 52257168, journal rows 8792/8793) survives the
# clear that wipes the refuting sample itself. The feed gate
# reads these rows back through this parser.
_REFUTED_DETAIL_RE = re.compile(
    r"unit (\d+) death at tick (\d+) refuted by Store sample "
    r"at tick (\d+)")


def parse_refuted_death_detail(detail: Any) -> Optional[RefutedDeath]:
    """The RefutedDeath a journal ``death_refuted`` detail line
    records, or None when the line does not parse.

    Only the exact format :func:`refuted_death_detail` writes
    parses: a hand-edited or truncated detail, a detail from
    another kind, or a non-string detail is skipped, never
    guessed at — an unparseable row fails OPEN (the Store rule
    still applies), it never refutes a death on a misread.
    The numbers are ``\\d+`` so int() cannot raise; the
    (unit_id, death_tick) pair is the refutation's scope."""
    if not isinstance(detail, str):
        return None
    m = _REFUTED_DETAIL_RE.search(detail)
    if m is None:
        return None
    return RefutedDeath(unit_id=int(m.group(1)),
                        death_tick=int(m.group(2)),
                        sample_tick=int(m.group(3)))


def journal_refuted_deaths(
        journal: object) -> dict[tuple[int, int], int]:
    """The durable refutations a journal holds: ``(unit_id,
    death_tick) -> sample_tick`` for every ``death_refuted``
    row it can read.

    VG-41: the feed gate consults this in addition to the
    Store, because the rewind-clear wipes the Store samples
    the VG-40 gate relied on. A journal without a
    ``refuted_deaths`` reader (None, or an older test fake)
    yields {} — fail-open, the Store rule still applies — and
    a reader that raises, or returns a malformed mapping,
    also yields {} rather than failing the feed: a death the
    gate cannot check must LAND, never be silently dropped.
    Malformed entries inside an otherwise good mapping are
    skipped individually (strict-int keys and values only —
    bools are not ints). First occurrence wins for a
    duplicated (unit_id, death_tick) pair.
    """
    if journal is None:
        return {}
    reader = getattr(journal, "refuted_deaths", None)
    if not callable(reader):
        return {}
    try:
        raw = reader()
    except Exception:  # noqa: BLE001 - fail-open, Store rule applies
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[tuple[int, int], int] = {}
    for key, value in raw.items():
        if (not isinstance(key, tuple) or len(key) != 2
                or type(key[0]) is not int or type(key[1]) is not int
                or type(value) is not int):
            continue
        out.setdefault(key, value)
    return out


def journal_refuted_death(journal: object,
                          refuted: RefutedDeath) -> None:
    """Journal a gated-out death as a ``death_refuted`` daemon
    event (kind ``death_refuted``, tick = the death tick), so
    the refusal is visible in journal.db. A ``None`` journal,
    or one without ``log_event``, is a no-op — the caller still
    holds the refusal in its ``refuted`` out-list, so the
    refusal is never lost silently."""
    log = getattr(journal, "log_event", None)
    if not callable(log):
        return
    log("death_refuted", refuted_death_detail(refuted),
        tick=refuted.death_tick)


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
        reports: Optional[list[Any]] = None,
        journal: object = None,
        refuted: Optional[list[RefutedDeath]] = None,
        fort: str = ""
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
    start, when no snapshot has run yet, is fine. ``fort`` is the
    loaded save-dir name the deaths are recorded under (the
    daemon's resolved save dir at start); '' leaves them
    unattributed and the diary falls back to the year filter.

    Corroboration gate (diary GAP fix, 2026-11-30): a death whose
    unit has a Store sample AFTER the death tick is NOT recorded
    — see :func:`refuting_sample_tick`. Each gated-out death is
    appended to ``refuted`` (when the caller supplies the list)
    and journaled as a ``death_refuted`` event via ``journal``
    (the daemon's Journal; ``None`` means journaling is skipped
    but the ``refuted`` list still holds the refusal, so it is
    never silently dropped).
    """
    recorded = {(d["unit_id"], d["tick"]) for d in store.deaths()}
    missing = missing_deaths(journal_path, recorded)
    actually_recorded: list[JournalDeath] = []
    for death in missing:
        sample_tick = refuting_sample_tick(
            store, death.unit_id, death.tick)
        if sample_tick is not None:
            refusal = RefutedDeath(death.unit_id, death.tick,
                                   sample_tick)
            if refuted is not None:
                refuted.append(refusal)
            journal_refuted_death(journal, refusal)
            continue
        history = store.unit_history(death.unit_id)
        cause, ref = diagnose_death(death.unit_id, history, reports)
        store.record_death(death.tick, death.unit_id, cause, ref,
                           fort=fort)
        actually_recorded.append(death)
    return actually_recorded
