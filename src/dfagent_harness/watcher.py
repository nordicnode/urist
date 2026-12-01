"""Watcher continuity (R2-4, harness-level).

The daemon's eventful watcher must keep working across daemon
restarts, DF reloads, and long runs without silently dropping events
or duplicating them.

The gap (gap register R2-4, OPEN): ``install_watcher`` runs only in
``Daemon.start`` — once, at daemon start. A DF reload clears the
eventful Lua handlers (the ``onStateChange`` re-install hook in
``lua/watch.lua`` is designed, not live-tested), so after a reload
the watcher can silently stop producing events and the raw log
``dfh-events.jsonl`` just ends (observed: the log ends ~06-14 with
nothing noticing). Two more silent holes sit underneath it:

* ``drain_watch_log`` resets the byte offset to 0 when the log
  shrank (rotation) and replays the whole log from the start — the
  drainer does not dedup (the bus does), and the bus ring is bounded
  (1000), so a replay after the ring turned over re-fires old
  events as new.
* The drainer's byte offset is persisted (``drain-offset.json``),
  so a daemon restart resumes the drain — but if the log stopped
  growing because the watcher died, the drainer returns nothing
  forever and nobody can tell the difference from a quiet fort.

This module is the detection half: pure logic over the drain
stream, no DFHack/RPC calls, no game state. The poller calls
:meth:`WatcherContinuity.note_drain` once per drain cycle with the
drainer's offsets, the converted events, and the current game tick,
and acts on the report; the wiring lives in docs/integrations/INTEGRATION.md (the
coordinator does it at merge time).

What it guarantees, and how:

``resume``\n    State (byte offset, last record tick, recently-seen record\n    identities, stall counters) is persisted to a JSON file after\n    every drain and restored on construction, so a daemon restart\n    resumes where it left off: no re-processing of records already\n    seen, no skipping of new ones. A missing or corrupt state file\n    starts fresh — and says so (``restored`` / ``state_error``),\n    never silently.\n\n``deduplication``\n    Every converted event gets a canonical identity\n    (:func:`record_identity`): its ``dedup_key`` when it has one,\n    else ``type:year:tick:canonical-json(data)`` (the year is part\n    of the identity since VG-48 — the same tick in two years is a\n    different record). Identities seen in\n    the last ``MAX_SEEN`` records are dropped and *counted* in the\n    report (``duplicates_dropped``) — a replay is reported, never\n    silently swallowed. The window is bounded (1000, matching the\n    bus ring): a replay of records older than the window is the\n    one case this layer cannot catch, and the bus dedup is the\n    backstop there. The window is a named constant, not a hidden\n    assumption.\n\n``log_truncated``\n    The drainer resets its offset to 0 when the log shrank. This\n    module reports it explicitly (``kind="log_truncated"``) instead\n    of letting the replay pass unnoticed. Truncation alone does\n    not need a reinstall — the watcher is still installed; the log\n    file was rotated.\n\n``tick_regression``\n    A genuinely new record (it passed dedup) whose ABSOLUTE game\n    tick (``year * 403200 + year_tick``) is below the last-seen\n    absolute tick means the game was reloaded — the tick counter\n    restarted. The year tick alone wraps 403199 -> 0 at every New\n    Year, so a raw comparison fired a false regression at every\n    boundary (VG-48: fall 30 and fall 33 — the game was never\n    reloaded; the clock just rolled over). The message names the\n    REGRESSING record's clock, not the batch max, which misled\n    the fall-30 forensics. The Lua re-install hook is untested, so\n    the verdict is ``needs_reinstall=True`` (reinstalling is\n    idempotent: same handler key, baseline re-taken); the daemon\n    verifies against the game first and skips the reinstall when\n    the hook already reinstalled. On a regression the identity\n    window is cleared — a reloaded world reuses ids, so the old\n    run's identities must not suppress the new run's records — and\n    the tick baseline resets to the new run.\n\n``watcher_stalled``\n    No new records for ``STALL_POLLS`` consecutive drains *while*\n    the game tick advanced by at least ``STALL_TICKS`` since the\n    last record. Both conditions must hold: the poll count guards\n    against one long poll, the tick count guards against a paused\n    game (a paused fort legitimately produces no watcher records).\n    The verdict asks for a reinstall only on the first drain past\n    the thresholds, then every ``STALL_REPEAT_POLLS`` drains\n    (VG-48): silence while the tick advances is not proof the\n    watcher died. A fort with one melancholy dwarf legitimately\n    emits almost nothing, so the thresholds — tuned on a\n    7-citizen fort — false-positive on a dying fort, and the old\n    code reinstalled on every such drain. The daemon verifies\n    against the game (``watcher_status``) before acting, so a\n    quiet fort gets no reinstall. Thresholds (named constants,\n    rationale below) are tuned so a healthy watcher is not\n    reinstalled spuriously — reinstalling is cheap (one Lua call,\n    idempotent) but a false positive still re-baselines the\n    watcher, which is worth avoiding.\n\nThresholds — measured behaviour, not guessed:\n\n* ``STALL_POLLS = 30``: at the 6 s fast interval ≈ 3 min wall.\n  A single RPC hiccup or a slow poll must not trigger.\n* ``STALL_TICKS = 3000``: at ~7 FPS ≈ 7 min of game time. Job\n  completions fire roughly once per ~1300 ticks in a live fort\n  (14 Eat/Drink2 completions in ~18k ticks, watch.lua comment),\n  so 3000 ticks of running silence is well outside normal quiet.\n* ``STALL_REPEAT_POLLS = 100``: at the 6 s fast interval ≈ 10\n  min wall between repeat stall verifications. A still-stalled\n  watcher is re-checked (a watcher that dies mid-quiet-stretch\n  must be caught), but a quiet fort is not re-verified every\n  drain.\n* ``MAX_SEEN = 1000``: matches the bus ring size.\n\nMalformed input fails loudly: a non-list ``events``, a non-dict\nrecord, a negative offset, or a wrong-typed ``game_tick`` raises\ninstead of silently passing — a continuity check that swallows\nbad input would report \"no gap\" for a stream it never\nunderstood. A gap or duplicate is always reported explicitly in\nthe returned report dict, never silently ignored.
"""

from __future__ import annotations

import json
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional

__all__ = [
    "STALL_POLLS",
    "STALL_TICKS",
    "STALL_REPEAT_POLLS",
    "MAX_SEEN",
    "TICKS_PER_YEAR",
    "STATE_VERSION",
    "record_identity",
    "WatcherContinuity",
]

#: Consecutive empty drains before the watcher is called stalled
#: (at the 6 s fast interval ≈ 3 min wall). A single long poll or
#: RPC hiccup must not trigger a reinstall.
STALL_POLLS = 30
#: Game ticks advanced since the last record before the watcher is
#: called stalled (at ~7 FPS ≈ 7 min). Job completions fire roughly
#: once per ~1300 ticks in a live fort, so 3000 ticks of running
#: silence is well outside normal quiet. Both STALL_POLLS and
#: STALL_TICKS must hold — a paused game never triggers.
STALL_TICKS = 3000
#: Recently-seen record identities remembered for dedup (matches
#: the EventBus ring size). A replay older than this window is the
#: one case this layer cannot catch; the bus dedup is the backstop.
MAX_SEEN = 1000
#: Ticks in one DF year (12 months x 28 days x 1200 ticks/day).
#: Mirrors ``store.TICKS_PER_YEAR`` — duplicated, not imported:
#: ``store`` imports this module, so importing it back would be a
#: cycle. A drift test in tests/test_watcher.py pins the two equal.
TICKS_PER_YEAR = 403200
#: Drains between repeat stall verifications once a stall has
#: already been reported (at the 6 s fast interval ≈ 10 min wall).
#: A quiet fort must not re-verify every drain, but a watcher that
#: dies mid-quiet-stretch must still be re-checked — see
#: ``note_drain`` §3.
STALL_REPEAT_POLLS = 100
#: State-file format version. A file with another version is
#: treated as corrupt and the tracker starts fresh (reported).
STATE_VERSION = 1


def _canonical_json(value: Any) -> str:
    """Canonical JSON for identity building (sorted keys).

    Raises ValueError on a value JSON cannot represent — the caller
    turns that into a loud failure, never a silent pass.
    """
    try:
        return json.dumps(value, sort_keys=True, default=str)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"identity data is not JSON-serialisable: "
                         f"{exc}") from exc


def record_identity(event: dict[str, Any]) -> str:
    """Canonical identity of one converted watcher event.

    Prefers the event's ``dedup_key`` (the same identity the bus
    uses, so the two dedup layers agree). Events without one —
    ``invasion`` has none — fall back to
    ``type:year:tick:canonical-json(data)``, so two invasions at the
    same tick with the same args are one record and two with
    different args are not — and the same tick in a different year
    is a different record (VG-48: without the year, a genuine
    new-year record would be dropped as a duplicate of last
    year's). Raises ValueError on a non-dict event or a missing /
    non-string ``type``.
    """
    if not isinstance(event, dict):
        raise ValueError(f"watcher event must be a dict, got "
                         f"{type(event).__name__}")
    etype = event.get("type")
    if not isinstance(etype, str) or not etype:
        raise ValueError("watcher event has no string 'type'")
    key = event.get("dedup_key")
    if isinstance(key, str) and key:
        return key
    tick = event.get("tick")
    year = event.get("year")
    data = event.get("data") or {}
    if not isinstance(data, dict):
        raise ValueError("watcher event 'data' must be a dict")
    return f"{etype}:{year}:{tick}:{_canonical_json(data)}"


def _clock_half(value: Any) -> Optional[int]:
    """A clock half as a strict int, or None when it is missing or
    not an int. Bools are rejected (``isinstance(True, int)`` is
    True, but a JSON ``true`` is not a tick)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _event_absolute_tick(event: dict[str, Any],
                         last_absolute: Optional[int]) -> Optional[int]:
    """Absolute tick (``year * TICKS_PER_YEAR + tick``) of one
    converted watcher event, or None when it cannot be ordered.

    Both halves must be present and in range (``year >= 1``,
    ``0 <= tick < TICKS_PER_YEAR``). A record with no year falls
    back to the last-seen year — converted watcher records always
    carry the year (``watch.lua`` emits it, ``make_event`` keeps
    it), so this covers old log lines, not the live stream. A
    record with an invalid half (a bool, a string, a negative
    tick, ``year < 1``) is unorderable: it still counts as new and
    still resets the stall counters, but it can neither trigger
    nor clear a regression.
    """
    tick = _clock_half(event.get("tick"))
    if tick is None or tick < 0 or tick >= TICKS_PER_YEAR:
        return None
    year = _clock_half(event.get("year"))
    if year is not None:
        if year < 1:
            return None
        return year * TICKS_PER_YEAR + tick
    if last_absolute is None:
        # Fresh tracker, year-less record: the raw tick is the only
        # clock available; the next year-ful record is orders of
        # magnitude larger, so no false regression.
        return tick
    return ((last_absolute // TICKS_PER_YEAR) * TICKS_PER_YEAR
            + tick)


def _format_clock(absolute: int) -> str:
    """``year 129 tick 5000 (absolute 52017800)`` for a message."""
    return (f"year {absolute // TICKS_PER_YEAR} "
            f"tick {absolute % TICKS_PER_YEAR} "
            f"(absolute {absolute})")


class WatcherContinuity:
    """Tracks one watcher drain stream across restarts and reloads.

    Construct once per daemon run (optionally with ``state_path``,
    the JSON file the state is persisted to after every drain).
    Call :meth:`note_drain` once per drain cycle. The returned
    report always names what happened — a gap or duplicate is
    reported explicitly, never silently ignored.
    """

    def __init__(self, state_path: Optional[Path | str] = None,
                 stall_polls: int = STALL_POLLS,
                 stall_ticks: int = STALL_TICKS,
                 max_seen: int = MAX_SEEN,
                 stall_repeat_polls: int = STALL_REPEAT_POLLS) -> None:
        if stall_polls < 1:
            raise ValueError("stall_polls must be >= 1")
        if stall_ticks < 1:
            raise ValueError("stall_ticks must be >= 1")
        if max_seen < 1:
            raise ValueError("max_seen must be >= 1")
        if stall_repeat_polls < 1:
            raise ValueError("stall_repeat_polls must be >= 1")
        self.state_path = (Path(state_path) if state_path else None)
        self.stall_polls = stall_polls
        self.stall_ticks = stall_ticks
        self.max_seen = max_seen
        self.stall_repeat_polls = stall_repeat_polls
        # Last byte offset seen from the drainer (not owned here —
        # the drainer persists it in drain-offset.json; this copy
        # exists only to spot a reset).
        self.offset = 0
        # Absolute game tick of the newest record seen (None until
        # the first). VG-48: absolute, not year_tick — the year tick
        # wraps 403199 -> 0 at every New Year and the old raw
        # comparison fired a false tick_regression at every
        # boundary (fall 30, fall 33).
        self.last_tick: Optional[int] = None
        # Absolute game tick at the moment the last new record
        # arrived; the stall check measures ticks advanced since
        # then.
        self.tick_at_last_record: Optional[int] = None
        self.polls_since_record = 0
        # Recently-seen record identities, oldest first; ``_seen_set``
        # is the same identities for O(1) membership.
        self._seen: deque[str] = deque()
        self._seen_set: set[str] = set()
        # True when state was restored from the file; ``state_error``
        # names why not (missing file is not an error — it is a
        # fresh start, and ``restored`` is False with no error).
        self.restored = False
        self.state_error: Optional[str] = None
        if self.state_path is not None:
            self._load_state()

    # -- state persistence -------------------------------------------
    def _load_state(self) -> None:
        assert self.state_path is not None
        try:
            raw = json.loads(self.state_path.read_text())
        except FileNotFoundError:
            return  # fresh start, not an error
        except (OSError, ValueError) as exc:
            self.state_error = f"state file unreadable: {exc}"
            return
        if not isinstance(raw, dict) or raw.get("version") != STATE_VERSION:
            self.state_error = ("state file has an unknown format "
                                f"(version {raw.get('version')!r} "
                                "if a dict)")
            return
        try:
            self.offset = int(raw.get("offset", 0))
            # VG-48: last_tick is an absolute tick now. A state
            # file written before the fix holds a raw year_tick
            # (< 403200) — stale-but-harmless: it is smaller than
            # any post-fix absolute tick, so the first comparison
            # can only miss a reload for one drain, and the seen
            # window is preserved (a version bump would drop it).
            last_tick = raw.get("last_tick")
            self.last_tick = (int(last_tick) if last_tick is not None
                              else None)
            tick_at = raw.get("tick_at_last_record")
            self.tick_at_last_record = (
                int(tick_at) if tick_at is not None else None)
            self.polls_since_record = int(
                raw.get("polls_since_record", 0))
            seen = raw.get("seen") or []
            if not isinstance(seen, list):
                raise ValueError("'seen' must be a list")
            for identity in seen[-self.max_seen:]:
                if isinstance(identity, str):
                    self._remember(identity)
        except (TypeError, ValueError) as exc:
            self.state_error = f"state file is malformed: {exc}"
            self.offset = 0
            self.last_tick = None
            self.tick_at_last_record = None
            self.polls_since_record = 0
            self._seen.clear()
            self._seen_set.clear()
            return
        self.restored = True

    def _save_state(self) -> None:
        if self.state_path is None:
            return
        payload = {
            "version": STATE_VERSION,
            "offset": self.offset,
            "last_tick": self.last_tick,
            "tick_at_last_record": self.tick_at_last_record,
            "polls_since_record": self.polls_since_record,
            "seen": list(self._seen),
        }
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload))
            tmp.replace(self.state_path)
        except OSError:
            pass  # best-effort, like WatcherDrainer._save_offset

    def resume_report(self) -> dict[str, Any]:
        """What the constructor restored, for the daemon to log on
        start. ``restored`` is False on a fresh start (first run, or
        a missing/corrupt state file — ``state_error`` says which).
        """
        return {
            "restored": self.restored,
            "state_error": self.state_error,
            "offset": self.offset,
            "last_tick": self.last_tick,
            "seen_count": len(self._seen),
            "polls_since_record": self.polls_since_record,
        }

    # -- dedup window --------------------------------------------------
    def _remember(self, identity: str) -> None:
        if identity in self._seen_set:
            return
        self._seen.append(identity)
        self._seen_set.add(identity)
        while len(self._seen) > self.max_seen:
            self._seen_set.discard(self._seen.popleft())

    # -- per-drain check -------------------------------------------------
    def note_drain(self, *, offset_before: int, offset_after: int,
                   events: list[dict[str, Any]],
                   game_tick: Optional[int],
                   now: Optional[float] = None) -> dict[str, Any]:
        """Record one drain cycle and report what it found.

        ``offset_before`` / ``offset_after`` are the drainer's byte
        offset before and after this drain; ``events`` are the
        converted events the drain returned (in drain order);
        ``game_tick`` is the current ABSOLUTE game tick
        (``year * 403200 + year_tick``) from the poller's last state
        (None when unknown — the stall check then cannot measure
        tick advance and does not fire). Raw year_ticks wrap at the
        New Year; the caller must convert (VG-48). ``now`` is wall
        time (defaults to ``time.time()``); it is accepted for
        symmetry with the other trackers and recorded nowhere —
        the stall check is measured in polls and game ticks, not
        wall time, because the game may be paused.

        Returns a report dict::

            {"status": "ok" | "gap",
             "kind": None | "log_truncated" | "watcher_stalled"
                     | "tick_regression",
             "detail": str,  # always present, human-readable
             "needs_reinstall": bool,
             "events_new": int, "duplicates_dropped": int,
             "polls_since_record": int, "ticks_since_record": int,
             "offset": int}  # offset_after

        Priority when several findings coincide in one drain:
        ``tick_regression`` first (a reload is the most actionable),
        then ``log_truncated``, then ``watcher_stalled``. The
        ``detail`` names every finding that applied.
        """
        if not isinstance(events, list):
            raise TypeError("events must be a list")
        if not isinstance(offset_before, int) \
                or not isinstance(offset_after, int):
            raise TypeError("offsets must be ints")
        if offset_before < 0 or offset_after < 0:
            raise ValueError("offsets must be >= 0")
        if game_tick is not None and not isinstance(game_tick, int):
            raise TypeError("game_tick must be an int or None")
        if now is None:
            now = time.time()
        if not isinstance(now, (int, float)):
            raise TypeError("now must be a number")

        findings: list[str] = []
        kind: Optional[str] = None
        needs_reinstall = False
        duplicates_dropped = 0
        events_new = 0

        # 1. Truncation: the drainer reset its offset (the log file
        #    shrank — rotation). The drainer replays from byte 0;
        #    dedup below drops the replays, and this finding makes
        #    the replay explicit instead of silent.
        truncated = offset_after < offset_before
        if truncated:
            findings.append(
                f"watch log truncated/rotated: drain offset reset "
                f"{offset_before} -> {offset_after}; replayed records "
                f"are deduped below")

        # 2. Dedup + tick regression, in drain order. A replayed
        #    record is dropped before the tick check — an old tick
        #    on a duplicate is a replay, not a reload. The check
        #    runs on ABSOLUTE ticks (VG-48): the year tick wraps
        #    403199 -> 0 at every New Year, and comparing raw
        #    year_ticks fired a false tick_regression at every
        #    boundary (fall 30: last-seen 402475, then new-year
        #    records at ticks 1128-7508; fall 33: tick 215 below
        #    397026 after the boundary passed during a quiet
        #    stretch). A genuine reload still regresses: same year
        #    with a lower tick, or any earlier year, gives a lower
        #    absolute tick.
        last_seen = self.last_tick
        max_new_tick: Optional[int] = None
        regressed = False
        regressed_record: Optional[int] = None
        new_identities: list[str] = []
        for event in events:
            identity = record_identity(event)  # raises on malformed
            if identity in self._seen_set:
                duplicates_dropped += 1
                continue
            self._remember(identity)
            new_identities.append(identity)
            events_new += 1
            absolute = _event_absolute_tick(event, last_seen)
            if absolute is None:
                continue  # unorderable record: new, but no verdict
            if max_new_tick is None or absolute > max_new_tick:
                max_new_tick = absolute
            if (last_seen is not None
                    and absolute < last_seen
                    and regressed_record is None):
                regressed = True
                regressed_record = absolute
        if duplicates_dropped:
            findings.append(
                f"dropped {duplicates_dropped} duplicate record(s) "
                f"already seen (replay after offset reset or restart)")
        if regressed:
            # A reloaded world reuses ids, so the old run's identity
            # window must not suppress the new run's records. The
            # window restarts from this drain's NEW records only —
            # the dropped duplicates stay dropped.
            self._seen.clear()
            self._seen_set.clear()
            for identity in new_identities:
                self._remember(identity)
            # The message names the REGRESSING record's clock, not
            # the batch max (VG-48): the old message printed
            # max_new_tick, so the fall-30 forensics read "a new
            # record arrived at tick 403197" for a drain whose
            # regressing records were new-year ticks 1128-7508.
            # The batch max is still reported, as context.
            assert regressed_record is not None  # set with regressed
            assert last_seen is not None  # regressed needs a baseline
            detail = (
                f"game tick regressed: a new record at "
                f"{_format_clock(regressed_record)} arrived below "
                f"last-seen {_format_clock(last_seen)} — the game "
                f"was reloaded; the watcher re-install hook is "
                f"untested, so verify by reinstalling")
            if max_new_tick is not None:
                detail += (f" (drain max "
                           f"{_format_clock(max_new_tick)} over "
                           f"{events_new} new record(s))")
            findings.append(detail)
            kind = "tick_regression"
            needs_reinstall = True
            if max_new_tick is not None:
                self.last_tick = max_new_tick
            # Anchor the stall check on the records' own ticks when
            # the poller's game tick is unknown.
            self.tick_at_last_record = (
                game_tick if game_tick is not None else max_new_tick)
            self.polls_since_record = 0
        elif events_new:
            if max_new_tick is not None:
                self.last_tick = max_new_tick
            self.tick_at_last_record = (
                game_tick if game_tick is not None else max_new_tick)
            self.polls_since_record = 0

        # 3. Stall: no new records this drain. Both conditions must
        #    hold — polls guard one long poll, ticks guard a paused
        #    game. game_tick None means the tick is unknown: count
        #    the poll but do not fire (a paused fort is silent).
        #    ``game_tick`` is an ABSOLUTE tick here (the poller
        #    converts it — VG-48): raw year_ticks would go negative
        #    across a New Year and the stall check would go blind
        #    for the first week of the new year.
        #    A stall verdict asks for a reinstall only on the first
        #    drain past the thresholds, then every
        #    ``stall_repeat_polls`` drains (VG-48): "no new records
        #    while the tick advances" is NOT by itself proof the
        #    watcher died — a fort with one melancholy dwarf
        #    legitimately emits almost nothing (2026-12-01: 30+
        #    drains, 6010 ticks, sole citizen insane), and the old
        #    code reinstalled the watcher on EVERY such drain,
        #    churning the journal and re-baselining the Lua replay
        #    suppression each time. The daemon verifies against the
        #    game (``watcher_status``) before acting on a verdict,
        #    so a repeat verdict is a re-check, not a re-install.
        ticks_since_record = 0
        if events_new == 0:
            self.polls_since_record += 1
            if (game_tick is not None
                    and self.tick_at_last_record is not None):
                ticks_since_record = max(
                    0, game_tick - self.tick_at_last_record)
            if (self.polls_since_record >= self.stall_polls
                    and ticks_since_record >= self.stall_ticks):
                since_first = (self.polls_since_record
                               - self.stall_polls)
                due = (since_first % self.stall_repeat_polls == 0)
                if due:
                    findings.append(
                        f"watcher stalled: no new records for "
                        f"{self.polls_since_record} drains while "
                        f"the game tick advanced "
                        f"{ticks_since_record} ticks since the last "
                        f"record (thresholds {self.stall_polls} "
                        f"drains / {self.stall_ticks} ticks) — the "
                        f"watcher likely died on a reload; verify "
                        f"against the game and reinstall if it is "
                        f"gone")
                    needs_reinstall = True
                else:
                    to_next = (self.stall_repeat_polls
                               - since_first % self.stall_repeat_polls)
                    findings.append(
                        f"watcher still stalled: no new records "
                        f"for {self.polls_since_record} drains "
                        f"while the game tick advanced "
                        f"{ticks_since_record} ticks (already "
                        f"reported; next verification in {to_next} "
                        f"drain(s))")
                if kind is None:
                    kind = "watcher_stalled"
        if kind is None and truncated:
            kind = "log_truncated"

        self.offset = offset_after
        self._save_state()
        return {
            "status": "gap" if kind is not None else "ok",
            "kind": kind,
            "detail": ("; ".join(findings) if findings else
                       f"ok: {events_new} new record(s), "
                       f"{duplicates_dropped} duplicate(s) dropped, "
                       f"offset {offset_after}"),
            "needs_reinstall": needs_reinstall,
            "events_new": events_new,
            "duplicates_dropped": duplicates_dropped,
            "polls_since_record": self.polls_since_record,
            "ticks_since_record": ticks_since_record,
            "offset": offset_after,
        }
