"""Fort resurrection (LP-19): auto-reload the fort after it falls.

The problem (proven live 2026-11-29): when the fort falls the DF
process does NOT die — the game sits at the title screen. So
``run_df.py``'s pid watch never fires, the daemon stops itself via
the LP-16 ``game_over`` path (journal event + loop paused; it does
NOT kill DF), and nothing restarts the fort until a human runs
``systemctl restart urist-df-main``. That manual restart is the
manual step to kill.

The watcher (``scripts/fort_watch.py``) closes it: it polls
``journal.db`` for new ``game_over`` events — the daemon's own
authoritative fall signal, written only when an ``export_region``
screen was actually cleared (LP-16) — and restarts
``urist-df-main.service`` through the supervisor, then verifies the
reload (``GET /v1/status`` shows citizens > 0) and resumes the
planner loop (``POST /v1/control/daemon/resume``). Without the
resume the resurrected fort would sit paused forever: the daemon
restarts fresh with ``loop_paused`` persisted True by the LP-16
stop, so the watcher is the explicit resumption LP-16 calls for.

Detection route, decided: the journal event ONLY. A title-screen
focus read was evaluated and rejected as the detection route: it
needs a live RPC connection to a DF that may be mid-shutdown, it
duplicates the daemon's own focus read, and it cannot distinguish
"title screen because the fort fell" from "title screen because
the eval suite just loaded another save / a human reloaded / DF
just started". The journal event is unambiguous and needs no RPC
and no game interaction — the watcher works even if the daemon
died right after logging it.

Resurrection-count guard, decided: MAX_RESURRECTIONS = 3. A
reload replays from the pinned save, an earlier state — not the
death state — so each resurrection is a genuine second chance at
the same stretch of history. One would end the run on a single
fluke (one bad siege, one mistake), which defeats the point of
autonomy. A fort that dies three times from the same save has
demonstrated a structural cause, not bad luck: the same stretch
kills it repeatedly, and each replay costs hours of wall-clock
game time (~7 FPS). Three restarts is also far below the
supervisor's StartLimitBurst (20/30 min), and falls are hours
apart, so this guard — not systemd's burst limit — is the binding
stop. The fourth fall trips the guard: no restart, one loud
``fort_resurrection_guard`` journal event, and the watcher takes
no further restart action for that save until a coordinator
deliberately resets the count (``fort_watch.py reset``). There is
no time-based auto-reset: a decaying count would let a
structurally doomed fort loop forever on a slow schedule. A
different save gets its own count (the state file is keyed by
save name).

Stale falls (2026-12-11): a ``game_over`` is only actionable
while it is still the fort's latest chapter. The pulled S2
state carried an old fall (event 20753) the fort had long
since been resurrected from by hand and played past (year 341,
decisions in the thousands); the watcher, whose state file
had never marked it handled, restarted the live fort. So
before acting, the watcher checks for evidence the fort lived
again after the event — later planner decisions, later ticked
journal rows, a later fall, or its own continuity record
(``live_evidence_after_game_over``) — and marks a stale event
handled without counting or restarting. A fall with no later
live evidence resurrects even on the watcher's first start:
blanket first-run baselining hid exactly the state/journal
mismatch above, so only a CORRUPT state file still baselines
(its count is unknown; spending resurrections from it could
bypass the guard).

Crash-loop escalation (H7): the N=3 guard bounds the total but
not the rate — 3 resurrections can burn in 15 minutes (proven
live: a restore played 4 minutes and died). So the state also
carries a windowed fall history (``fall_history``: one entry
per counted resurrection, with its time, signature, and path)
and an escalation latch. Two crashes with distinct signatures
within 30 minutes, or two resurrections within an hour, trip
the escalation: no restore, one loud ``fort_crash_loop``
journal event, and the fort stays down until a coordinator
deliberately resets (``fort_watch.py reset`` clears the latch
and the window, like the N=3 guard). A retry of an
already-counted fall never counts again and never trips the
escalation; a single fall restores exactly as before. The
history entries are parsed leniently — a missing or odd
timestamp/signature is dropped, never raised — because a
watcher crash is the worst place for a new crash.

This module is pure logic over the journal DB, the resurrection
state file, and the daemon HTTP API: no systemctl, no sleeps, no
game calls. The service loop lives in ``scripts/fort_watch.py``.
Malformed input fails loudly (repo rule): bad save names, bad
state files, bad journal rows, and malformed HTTP bodies raise
instead of silently passing — except the journal *append* path,
which is best-effort observability and must never block a
restart (it returns None on failure and the caller logs it).
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

__all__ = [
    "MAX_RESURRECTIONS",
    "CRASH_LOOP_WINDOW_S",
    "RESURRECTION_RATE_WINDOW_S",
    "MAX_FALL_HISTORY",
    "STATE_VERSION",
    "STATE_FILENAME_PREFIX",
    "DEFAULT_SAVE",
    "DEFAULT_DF_UNIT",
    "POLL_INTERVAL_S",
    "RESTART_TIMEOUT_S",
    "STALE_EVIDENCE_GRACE_S",
    "RECOVERY_TIMEOUT_S",
    "RETRY_BACKOFF_S",
    "JOURNAL_GAME_OVER",
    "JOURNAL_RESURRECTED",
    "JOURNAL_GUARD",
    "JOURNAL_FAILED",
    "JOURNAL_RESET",
    "JOURNAL_ESCALATION",
    "JOURNAL_STALE",
    "ResurrectionState",
    "append_journal_event",
    "daemon_resumed",
    "decide",
    "escalation_check",
    "find_unhandled_game_over_events",
    "live_evidence_after_game_over",
    "http_get_json",
    "http_post_json",
    "is_fort_loaded",
    "max_game_over_id",
    "record_fall",
    "reset_state",
    "should_skip_poll",
    "state_path",
    "validate_save_name",
]

#: Max resurrections from the same save before the guard trips.
#: The fourth fall from that save gets no restart. See the module
#: docstring for the reasoning.
MAX_RESURRECTIONS = 3
#: Crash-loop window (H7): two crashes with distinct
#: signatures inside this window trip the escalation.
CRASH_LOOP_WINDOW_S = 1800.0
#: Resurrection-rate window (H7): two resurrections inside this
#: window trip the escalation.
RESURRECTION_RATE_WINDOW_S = 3600.0
#: Fall-history entries kept in the state file. Entries older
#: than the longest window can never fire either rule, so the
#: list is pruned on every record; the cap only bounds a
#: hand-edited file.
MAX_FALL_HISTORY = 10
#: State-file format version. A file with another version is
#: treated as corrupt and the tracker starts fresh (reported).
STATE_VERSION = 1
#: State files are per-save: ``fort-resurrection-<save>.json``.
STATE_FILENAME_PREFIX = "fort-resurrection-"
#: The pinned main save (matches urist-df-main.service).
DEFAULT_SAVE = "region2-00125-04-12"
#: The supervisor unit a resurrection restarts.
DEFAULT_DF_UNIT = "urist-df-main.service"
#: Seconds between journal polls (a fall is not time-critical;
#: the daemon already stopped the loop, so nothing is burning).
POLL_INTERVAL_S = 60.0
#: Seconds ``systemctl restart`` may take before it counts as
#: failed. ``systemctl restart`` WAITS for the restart job: it
#: does not return when the restart is merely issued. For
#: urist-df-main (Type=notify) the job spans stopping the daemon
#: that Requires= it (TimeoutStopSec=180; its stop-time
#: quicksave measured ~130 s worst case), stopping DF itself
#: (TimeoutStopSec=30), and starting DF until run_df sends
#: ready (TimeoutStartSec=600). The old 120 s was shorter than
#: the daemon stop alone: live 2026-12-11 the watcher timed
#: out a healthy restart, journaled a failure, and left a
#: pending retry that would have re-restarted the fort 30 min
#: later (killing the subprocess does not cancel the systemd
#: job). 900 covers 180 + 30 + 600 with margin; a genuinely
#: hung restart still fails, just at systemd's own bounds.
RESTART_TIMEOUT_S = 900
#: A ticked journal row / decision this soon after a
#: ``game_over`` at the SAME tick is shutdown noise (an
#: in-flight tick completing, a poller row), not proof the fort
#: lives again. Evidence past the grace, or at a different tick
#: (a reloaded fort rewinds to its save's tick), is proof. See
#: ``live_evidence_after_game_over``.
STALE_EVIDENCE_GRACE_S = 120.0
#: Seconds to wait after a restart for the daemon to answer,
#: the fort to load (citizens > 0), and the loop to resume.
RECOVERY_TIMEOUT_S = 600.0
#: Seconds before a failed restart for the same event is
#: retried. Without this a permanently failing reload would be
#: re-issued every poll (60 s) on top of systemd's own
#: Restart=on-failure loop.
RETRY_BACKOFF_S = 1800.0

JOURNAL_GAME_OVER = "game_over"
JOURNAL_RESURRECTED = "fort_resurrected"
JOURNAL_GUARD = "fort_resurrection_guard"
JOURNAL_FAILED = "fort_resurrection_failed"
JOURNAL_RESET = "fort_resurrection_reset"
#: H7 crash-loop escalation: the fort fell again inside the
#: rate window, so no restore was attempted.
JOURNAL_ESCALATION = "fort_crash_loop"
#: A ``game_over`` the watcher did NOT act on because the
#: journal proves the fort lived again after it (stale fall).
JOURNAL_STALE = "fort_game_over_stale"

_SAVE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def validate_save_name(name: Any) -> str:
    """Validate a save name (used as a state-file key and in
    journal text). Rejects anything that could escape the state
    dir (``/``, ``..``), shell- or journal-hostile characters,
    and non-strings. Raises ValueError on a bad name."""
    if not isinstance(name, str) or not _SAVE_NAME_RE.match(name):
        raise ValueError(f"bad save name: {name!r}")
    if name in (".", ".."):
        raise ValueError(f"bad save name: {name!r}")
    return name


def state_path(state_dir: Path | str, save: str) -> Path:
    """State-file path for a save. Per-save, so a different save
    (e.g. an eval anchor) never inherits another save's count."""
    return Path(state_dir) / (
        STATE_FILENAME_PREFIX + validate_save_name(save) + ".json")


@dataclass(frozen=True)
class ResurrectionState:
    """Durable resurrection state for one save.

    Lives in the daemon state dir (``~/.config/df-agent-harness``,
    which survives daemon restarts, DF restarts, and VM
    replacements — unlike anything in memory or /tmp). The count
    must survive the fall itself, which restarts DF but not the
    daemon — and the daemon may restart too, so memory alone
    would lose it exactly when it matters.
    """
    version: int = STATE_VERSION
    save: str = DEFAULT_SAVE
    resurrections: int = 0
    last_handled_event_id: Optional[int] = None
    guard_tripped: bool = False
    guard_tripped_at: Optional[float] = None
    pending_event_id: Optional[int] = None
    last_restart_attempt_at: Optional[float] = None
    last_resurrected_at: Optional[float] = None
    # H7: one entry per counted resurrection — {"at": float,
    # "signature": str, "kind": "crash" | "game_over"} — plus
    # the escalation latch. Entries are parsed leniently (see
    # _clean_fall_history): a bad entry is dropped, never
    # raised.
    fall_history: tuple[dict[str, Any], ...] = ()
    escalation_tripped: bool = False
    escalated_at: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "save": self.save,
            "resurrections": self.resurrections,
            "last_handled_event_id": self.last_handled_event_id,
            "guard_tripped": self.guard_tripped,
            "guard_tripped_at": self.guard_tripped_at,
            "pending_event_id": self.pending_event_id,
            "last_restart_attempt_at": self.last_restart_attempt_at,
            "last_resurrected_at": self.last_resurrected_at,
            "fall_history": [dict(entry)
                             for entry in self.fall_history],
            "escalation_tripped": self.escalation_tripped,
            "escalated_at": self.escalated_at,
        }

    @classmethod
    def from_dict(cls, data: Any, save: str) -> "ResurrectionState":
        """Strict parse: any wrong-typed field raises ValueError
        and the caller starts fresh (reported), never silently
        trusting a half-written state file."""
        if not isinstance(data, dict):
            raise ValueError("resurrection state must be a JSON object")
        version = data.get("version")
        if version != STATE_VERSION:
            raise ValueError(
                f"unsupported resurrection state version: {version!r}")
        stored_save = data.get("save")
        if stored_save != save:
            raise ValueError(
                f"state file is for save {stored_save!r}, not {save!r}")

        def _int_or_none(key: str) -> Optional[int]:
            val = data.get(key)
            if val is None:
                return None
            if isinstance(val, bool) or not isinstance(val, int):
                raise ValueError(
                    f"resurrection state {key} must be an int or null, "
                    f"got {val!r}")
            return val

        def _float_or_none(key: str) -> Optional[float]:
            val = data.get(key)
            if val is None:
                return None
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError(
                    f"resurrection state {key} must be a number or null, "
                    f"got {val!r}")
            return float(val)

        resurrections = data.get("resurrections")
        if (isinstance(resurrections, bool)
                or not isinstance(resurrections, int)
                or resurrections < 0):
            raise ValueError(
                "resurrection state resurrections must be a "
                f"non-negative int, got {resurrections!r}")
        guard_tripped = data.get("guard_tripped")
        if not isinstance(guard_tripped, bool):
            raise ValueError(
                "resurrection state guard_tripped must be a bool, "
                f"got {guard_tripped!r}")
        escalation_tripped = data.get("escalation_tripped", False)
        if not isinstance(escalation_tripped, bool):
            raise ValueError(
                "resurrection state escalation_tripped must be a "
                f"bool, got {escalation_tripped!r}")
        return cls(
            version=STATE_VERSION,
            save=save,
            resurrections=resurrections,
            last_handled_event_id=_int_or_none("last_handled_event_id"),
            guard_tripped=guard_tripped,
            guard_tripped_at=_float_or_none("guard_tripped_at"),
            pending_event_id=_int_or_none("pending_event_id"),
            last_restart_attempt_at=_float_or_none(
                "last_restart_attempt_at"),
            last_resurrected_at=_float_or_none("last_resurrected_at"),
            fall_history=_clean_fall_history(
                data.get("fall_history", ())),
            escalation_tripped=escalation_tripped,
            escalated_at=_float_or_none("escalated_at"),
        )

    @classmethod
    def load(cls, path: Path | str,
             save: str) -> tuple["ResurrectionState", Optional[str]]:
        """Load state, or a fresh state plus an error note when
        the file is missing (note None — a first run is not an
        error), corrupt, the wrong version, or for another save."""
        path = Path(path)
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls(save=save), None
        except OSError as exc:
            return cls(save=save), f"cannot read state file: {exc}"
        try:
            data = json.loads(raw)
        except ValueError as exc:
            return cls(save=save), f"corrupt state file (bad JSON): {exc}"
        try:
            return cls.from_dict(data, save), None
        except ValueError as exc:
            return cls(save=save), f"corrupt state file: {exc}"

    def save_to(self, path: Path | str) -> None:
        """Atomic save (temp file + rename in the same dir) so a
        crash mid-write never leaves a half-written state file
        behind for the next load to choke on."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), indent=2),
                       encoding="utf-8")
        tmp.replace(path)


def _read_only_connection(journal_db: Path | str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(journal_db)}?mode=ro",
                           uri=True, timeout=10)


def find_unhandled_game_over_events(
        journal_db: Path | str, after_id: Any,
        limit: int = 100) -> list[dict[str, Any]]:
    """``game_over`` journal rows with id > ``after_id``, oldest
    first. A missing journal DB means the daemon never ran: no
    events, not an error. A corrupt DB raises sqlite3.DatabaseError
    (loud — the watcher must not act blind). A malformed row
    raises ValueError. ``after_id`` must be a non-negative int
    (bools are not ints here); ``limit`` must be a positive int."""
    if isinstance(after_id, bool) or not isinstance(after_id, int):
        raise ValueError(f"after_id must be an int, got {after_id!r}")
    if after_id < 0:
        raise ValueError(f"after_id must be >= 0, got {after_id}")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError(f"limit must be a positive int, got {limit!r}")
    if not Path(journal_db).exists():
        return []
    conn = _read_only_connection(journal_db)
    try:
        rows = conn.execute(
            "SELECT id, at, tick, detail FROM daemon_events "
            "WHERE kind = ? AND id > ? ORDER BY id ASC LIMIT ?",
            (JOURNAL_GAME_OVER, after_id, limit)).fetchall()
    finally:
        conn.close()
    events = []
    for row in rows:
        event_id, at, tick, detail = row
        if isinstance(event_id, bool) or not isinstance(event_id, int):
            raise ValueError(
                f"malformed game_over row: id must be an int, got "
                f"{event_id!r}")
        if not isinstance(at, (int, float)) or isinstance(at, bool):
            raise ValueError(
                f"malformed game_over row {event_id}: at must be a "
                f"number, got {at!r}")
        if tick is not None and (isinstance(tick, bool)
                                 or not isinstance(tick, int)):
            raise ValueError(
                f"malformed game_over row {event_id}: tick must be an "
                f"int or null, got {tick!r}")
        if detail is not None and not isinstance(detail, str):
            raise ValueError(
                f"malformed game_over row {event_id}: detail must be a "
                f"string or null, got {detail!r}")
        events.append({"id": event_id, "at": float(at), "tick": tick,
                       "detail": detail or ""})
    return events


def max_game_over_id(journal_db: Path | str) -> Optional[int]:
    """Newest ``game_over`` id, or None when there is none (or no
    journal DB). Used to baseline a first run: past falls are
    already handled (by hand, before the watcher existed) and
    must not trigger a resurrection on install."""
    if not Path(journal_db).exists():
        return None
    conn = _read_only_connection(journal_db)
    try:
        row = conn.execute(
            "SELECT MAX(id) FROM daemon_events WHERE kind = ?",
            (JOURNAL_GAME_OVER,)).fetchone()
    finally:
        conn.close()
    if row is None or row[0] is None:
        return None
    if isinstance(row[0], bool) or not isinstance(row[0], int):
        raise ValueError(
            f"malformed game_over row: id must be an int, got {row[0]!r}")
    return row[0]


#: Journal kinds that never prove the fort lives: the fall
#: itself and the watcher's own appends. ``fort_resurrected``
#: in particular is journaled BEFORE the restart it announces
#: (intent, not success — the 2026-12-11 incident journaled it
#: and then failed), and ``daemon_started`` proves only that
#: the daemon process ran, which it also does against a title
#: screen; neither may cancel a resurrection on its own. A
#: daemon that came back to a live fort leaves ticked rows and
#: decisions, which do count.
_NON_EVIDENCE_KINDS = (
    JOURNAL_GAME_OVER, JOURNAL_RESURRECTED, JOURNAL_GUARD,
    JOURNAL_FAILED, JOURNAL_RESET, JOURNAL_ESCALATION,
    JOURNAL_STALE, "daemon_started", "daemon_stopped",
    "daemon_stopping", "daemon_error")


def live_evidence_after_game_over(
        journal_db: Path | str, event_id: Any, event_at: Any,
        event_tick: Any) -> Optional[dict[str, Any]]:
    """Earliest proof the fort lived again after one
    ``game_over`` event, or None when the journal holds none.

    Proof is any of:
    - a planner decision (``decisions`` table) after the fall:
      the loop only decides against a loaded fort;
    - a ticked ``daemon_events`` row after the fall whose kind
      is not the fall itself, a watcher append, or a daemon
      lifecycle row (see ``_NON_EVIDENCE_KINDS``);
    - a later ``game_over``: the fort lived to fall again
      (the later fall is then judged on its own evidence).

    A decision/ticked row counts only when it is past
    ``STALE_EVIDENCE_GRACE_S`` after the fall or carries a
    different tick: same-tick rows inside the grace are the
    fall's own shutdown noise (an in-flight tick completing),
    while a resurrected fort rewinds to its save's tick and
    then plays on past the grace. Decisions are compared by
    wall time (``at``) — their ids are a different sequence
    from ``daemon_events`` ids.

    Returns ``{"source", "id", "at", "tick", "kind"}`` (kind
    only for daemon_events). A missing journal DB or missing
    table is no evidence, not an error; a malformed candidate
    row raises ValueError (loud, like the game_over reader —
    the watcher must not guess staleness from corruption)."""
    if isinstance(event_id, bool) or not isinstance(event_id, int):
        raise ValueError(
            f"event_id must be an int, got {event_id!r}")
    if isinstance(event_at, bool) \
            or not isinstance(event_at, (int, float)) \
            or not math.isfinite(event_at):
        raise ValueError(
            f"event_at must be a number, got {event_at!r}")
    if event_tick is not None and (
            isinstance(event_tick, bool)
            or not isinstance(event_tick, int)):
        raise ValueError(
            f"event_tick must be an int or null, got "
            f"{event_tick!r}")
    if not Path(journal_db).exists():
        return None
    grace_end = float(event_at) + STALE_EVIDENCE_GRACE_S
    # Same-tick rows need the grace; a different tick is proof
    # at once. With no fall tick there is nothing to differ
    # from, so only the grace arm applies.
    tick_arm = "tick != ?" if event_tick is not None else "0"
    tick_params: tuple[Any, ...] = \
        (event_tick,) if event_tick is not None else ()
    conn = _read_only_connection(journal_db)
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        candidates: list[dict[str, Any]] = []

        def _add(source: str, row: Any, kind: Any = None) -> None:
            if row is None:
                return
            row_id, at, tick = row
            if isinstance(row_id, bool) \
                    or not isinstance(row_id, int):
                raise ValueError(
                    f"malformed {source} row: id must be an "
                    f"int, got {row_id!r}")
            if isinstance(at, bool) \
                    or not isinstance(at, (int, float)) \
                    or not math.isfinite(at):
                raise ValueError(
                    f"malformed {source} row {row_id}: at must "
                    f"be a number, got {at!r}")
            if tick is not None and (
                    isinstance(tick, bool)
                    or not isinstance(tick, int)):
                raise ValueError(
                    f"malformed {source} row {row_id}: tick "
                    f"must be an int or null, got {tick!r}")
            if kind is not None and not isinstance(kind, str):
                raise ValueError(
                    f"malformed {source} row {row_id}: kind "
                    f"must be a string, got {kind!r}")
            candidates.append({"source": source, "id": row_id,
                               "at": float(at), "tick": tick,
                               "kind": kind})

        if "decisions" in tables:
            _add("decision", conn.execute(
                "SELECT id, at, tick FROM decisions "
                "WHERE tick IS NOT NULL AND at > ? "
                f"AND (at >= ? OR {tick_arm}) "
                "ORDER BY at ASC, id ASC LIMIT 1",
                (float(event_at), grace_end) + tick_params
            ).fetchone())
        if "daemon_events" in tables:
            placeholders = ", ".join("?" * len(_NON_EVIDENCE_KINDS))
            row = conn.execute(
                "SELECT id, at, tick, kind FROM daemon_events "
                "WHERE id > ? AND tick IS NOT NULL AND at > ? "
                f"AND kind NOT IN ({placeholders}) "
                f"AND (at >= ? OR {tick_arm}) "
                "ORDER BY at ASC, id ASC LIMIT 1",
                (event_id, float(event_at))
                + _NON_EVIDENCE_KINDS
                + (grace_end,) + tick_params).fetchone()
            if row is not None:
                _add("daemon_event", row[:3], kind=row[3])
            row = conn.execute(
                "SELECT id, at, tick FROM daemon_events "
                "WHERE id > ? AND kind = ? "
                "ORDER BY id ASC LIMIT 1",
                (event_id, JOURNAL_GAME_OVER)).fetchone()
            _add("later_game_over", row, kind=JOURNAL_GAME_OVER)
    finally:
        conn.close()
    if not candidates:
        return None
    return min(candidates, key=lambda c: (c["at"], c["id"]))


def append_journal_event(journal_db: Path | str, kind: str,
                         detail: str = "") -> Optional[int]:
    """Best-effort journal append (same ``daemon_events`` table
    the daemon writes). Returns the new row id, or None when the
    journal is missing or the write fails — observability must
    never block a restart, and the state file (not the journal)
    is the source of truth for the guard. A bad kind raises
    ValueError: that is a programmer error, not a runtime one."""
    if not isinstance(kind, str) or not kind:
        raise ValueError(f"journal kind must be a non-empty str, got "
                         f"{kind!r}")
    if detail is None:
        detail = ""
    if not isinstance(detail, str):
        raise ValueError(f"journal detail must be a str, got {detail!r}")
    path = Path(journal_db)
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(str(path), timeout=10)
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS daemon_events ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "at REAL NOT NULL, tick INTEGER, kind TEXT NOT NULL, "
                "detail TEXT)")
            cur = conn.execute(
                "INSERT INTO daemon_events (at, tick, kind, detail) "
                "VALUES (?, NULL, ?, ?)",
                (time.time(), kind, detail))
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def _clean_fall_history(raw: Any) -> tuple[dict[str, Any], ...]:
    """Lenient parse of the H7 fall history. A missing history
    is empty; a non-list history is empty; any entry that is
    not a dict, or has a missing/odd timestamp (non-number,
    bool, non-finite), a missing/empty/non-str signature, or
    an unknown kind is dropped. Never raises: the counting
    must tolerate a hand-edited or half-written state file
    without killing the watcher."""
    if not isinstance(raw, (list, tuple)):
        return ()
    cleaned = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        at = entry.get("at")
        if isinstance(at, bool) or not isinstance(at, (int, float)):
            continue
        if not math.isfinite(at):
            continue
        signature = entry.get("signature")
        if not isinstance(signature, str) or not signature:
            continue
        kind = entry.get("kind")
        if kind not in ("crash", "game_over"):
            continue
        cleaned.append({"at": float(at), "signature": signature,
                        "kind": kind})
    return tuple(cleaned)


def record_fall(history: tuple[dict[str, Any], ...],
                 signature: str, kind: str,
                 now: float) -> tuple[dict[str, Any], ...]:
    """Append one counted fall to the history, pruning entries
    older than the longest window (they can never fire either
    rule) and capping the length. Malformed entries are dropped,
    never raised — see _clean_fall_history."""
    kept = []
    for entry in history:
        if not isinstance(entry, dict):
            continue
        at = entry.get("at")
        if isinstance(at, bool) or not isinstance(at, (int, float)):
            continue
        if not math.isfinite(at):
            continue
        if 0 <= now - at <= RESURRECTION_RATE_WINDOW_S:
            kept.append(entry)
    kept.append({"at": now, "signature": signature, "kind": kind})
    return tuple(kept[-MAX_FALL_HISTORY:])


def escalation_check(state: ResurrectionState, signature: str,
                     kind: str, now: float) -> Optional[str]:
    """The H7 rate check for one new (not already counted) fall.
    Returns the escalation detail when this fall must NOT be
    restored, else None. ``kind`` is the path deciding:
    - ``"crash"`` — two crashes with distinct signatures
      within CRASH_LOOP_WINDOW_S (30 min).
    - ``"game_over"`` — two resurrections (either path) within
      RESURRECTION_RATE_WINDOW_S (an hour).
    A bad ``kind`` raises ValueError (programmer error). Odd
    history entries are skipped, never raised — they were
    already filtered at load, and this is the last line of
    defence before the watcher acts on them."""
    if kind not in ("crash", "game_over"):
        raise ValueError(f"escalation kind must be 'crash' or "
                         f"'game_over', got {kind!r}")
    for entry in state.fall_history:
        if not isinstance(entry, dict):
            continue
        at = entry.get("at")
        if isinstance(at, bool) or not isinstance(at, (int, float)):
            continue
        if not math.isfinite(at):
            continue
        age = now - at
        if age < 0 or age > RESURRECTION_RATE_WINDOW_S:
            continue
        entry_kind = entry.get("kind")
        entry_sig = entry.get("signature")
        if kind == "crash":
            if (entry_kind != "crash"
                    or not isinstance(entry_sig, str)
                    or entry_sig == signature
                    or age > CRASH_LOOP_WINDOW_S):
                continue
            return (
                f"fort_crash_loop: save {state.save} crashed "
                f"again {age:.0f}s after crash {entry_sig} — two "
                f"crashes with distinct signatures within "
                f"{CRASH_LOOP_WINDOW_S:.0f}s; NOT restoring. The "
                f"fort keeps dying from the same save; a human "
                f"must look at why before it is resurrected "
                f"again. Reset deliberately with: fort_watch.py "
                f"reset --save {state.save}")
        if entry_kind not in ("crash", "game_over"):
            continue
        return (
            f"fort_crash_loop: save {state.save} fell again "
            f"{age:.0f}s after a resurrection — two "
            f"resurrections within "
            f"{RESURRECTION_RATE_WINDOW_S:.0f}s; NOT restarting. "
            f"The fort keeps dying from the same save; a human "
            f"must look at why before it is resurrected again. "
            f"Reset deliberately with: fort_watch.py reset "
            f"--save {state.save}")
    return None


def decide(state: ResurrectionState, event_id: int,
           now: float) -> tuple[str, Optional[str], Optional[str],
                                 ResurrectionState]:
    """Decide what one ``game_over`` event does.

    Returns ``(action, journal_kind, journal_detail, new_state)``:
    - ``"restart"`` — count below the max: resurrect. The new
      state counts the resurrection and records the event as
      pending; ``last_handled_event_id`` advances only when the
      restart + recovery succeeds, so a failed restart is
      retried (after the backoff) instead of silently dropped.
      A retry of the same pending event does NOT count again:
      one fall costs one resurrection however many attempts its
      reload takes, and a retry is allowed even at the max (it
      was already counted when it first fired). A counted
      restart is recorded in the H7 fall history.
    - ``"escalate"`` — H7: this fall is the second resurrection
      within an hour: trip the escalation latch, advance past
      the event, no restart. The detail names the save, the
      window, and the reset command.
    - ``"skip_escalated"`` — the escalation already tripped: no
      restart, no new journal event (the trip was already
      logged loudly once). The event is still advanced past so
      it is never re-seen.
    - ``"guard_trip"`` — this fall would exceed the max: trip
      the guard, advance past the event, no restart. The detail
      names the save, the count, the max, and the reset command.
    - ``"skip_guarded"`` — the guard already tripped: no
      restart, no new journal event (the trip was already logged
      loudly once; re-logging every poll would spam the journal).
      The event is still advanced past so it is never re-seen.
    Pure: returns a new state, never mutates the input.
    """
    if isinstance(event_id, bool) or not isinstance(event_id, int):
        raise ValueError(f"event_id must be an int, got {event_id!r}")
    if state.escalation_tripped:
        return ("skip_escalated", None, None,
                replace(state, last_handled_event_id=event_id,
                        pending_event_id=None))
    if state.guard_tripped:
        return ("skip_guarded", None, None,
                replace(state, last_handled_event_id=event_id,
                        pending_event_id=None))
    is_retry = state.pending_event_id == event_id
    if not is_retry:
        escalation = escalation_check(
            state, f"game_over:{event_id}", "game_over", now)
        if escalation is not None:
            return ("escalate", JOURNAL_ESCALATION, escalation,
                    replace(state, escalation_tripped=True,
                            escalated_at=now,
                            last_handled_event_id=event_id,
                            pending_event_id=None))
    if state.resurrections >= MAX_RESURRECTIONS and not is_retry:
        detail = (
            f"fort_resurrection_guard: save {state.save} has fallen "
            f"{state.resurrections + 1} times; max resurrections "
            f"({MAX_RESURRECTIONS}) reached — NOT restarting. The fort "
            f"keeps dying from the same save; a human must look at "
            f"why before it is resurrected again. Reset deliberately "
            f"with: fort_watch.py reset --save {state.save}")
        return ("guard_trip", JOURNAL_GUARD, detail,
                replace(state, guard_tripped=True,
                        guard_tripped_at=now,
                        last_handled_event_id=event_id,
                        pending_event_id=None))
    n = state.resurrections if is_retry else state.resurrections + 1
    detail = (
        f"resurrecting save {state.save} (resurrection {n}/"
        f"{MAX_RESURRECTIONS}) after game_over event {event_id}"
        + (" (retry)" if is_retry else ""))
    new_state = replace(state, resurrections=n,
                        pending_event_id=event_id,
                        last_restart_attempt_at=now)
    if not is_retry:
        new_state = replace(
            new_state,
            fall_history=record_fall(
                state.fall_history, f"game_over:{event_id}",
                "game_over", now))
    return ("restart", JOURNAL_RESURRECTED, detail, new_state)


def reset_state(state: ResurrectionState) -> ResurrectionState:
    """Deliberate coordinator reset: zero the count, clear the
    guard, clear the H7 escalation latch and fall-history
    window. ``last_handled_event_id`` is preserved — already-seen
    falls stay seen, so a reset never re-fires an old fall."""
    return replace(state, resurrections=0, guard_tripped=False,
                   guard_tripped_at=None, pending_event_id=None,
                   last_restart_attempt_at=None, fall_history=(),
                   escalation_tripped=False, escalated_at=None)


def is_fort_loaded(status: Any) -> bool:
    """True when a live ``GET /v1/status`` body shows a fort with
    living citizens. Anything malformed is False, never an
    exception — a bad status body must read as "not loaded yet",
    not crash the recovery wait."""
    if not isinstance(status, dict):
        return False
    population = status.get("population")
    if isinstance(population, bool) or not isinstance(population, int):
        return False
    return population > 0


def daemon_resumed(control: Any) -> bool:
    """True when a ``GET /v1/control/daemon`` body shows the
    planner loop unpaused. Malformed input is False, never an
    exception."""
    if not isinstance(control, dict):
        return False
    return control.get("loop_paused") is False


def should_skip_poll(reload_request_path: Path | str) -> bool:
    """True while a requested-reload file exists: an eval-directed
    restart is in flight, and a fall from an eval anchor save must
    not be resurrected or counted against the pinned save. The
    primary eval rule is still to stop the watcher unit during
    eval runs; this is the backstop for the window between the
    suite writing the request and run_df consuming it."""
    return Path(reload_request_path).exists()


def _http_json(method: str, url: str, token: Optional[str],
               timeout: float) -> tuple[int, Optional[dict[str, Any]]]:
    """One HTTP call returning ``(status, parsed-JSON-dict)``.
    On 2xx the body must parse to a JSON object, else ValueError
    (a malformed daemon reply is loud, never treated as success).
    On non-2xx the body is parsed best-effort and returned as-is
    (possibly None). Connection errors raise URLError."""
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
        if not raw:
            return status, None
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return status, None
        return status, parsed if isinstance(parsed, dict) else None
    if not raw:
        if 200 <= status < 300:
            raise ValueError(f"empty {status} body from {url}")
        return status, None
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError(
            f"malformed JSON from {url}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(
            f"malformed JSON from {url}: expected an object, got "
            f"{type(parsed).__name__}")
    return status, parsed


def http_get_json(url: str, token: Optional[str] = None,
                  timeout: float = 10.0) -> tuple[int, Optional[dict]]:
    """GET a daemon endpoint, returning ``(status, body-dict)``."""
    return _http_json("GET", url, token, timeout)


def http_post_json(url: str, token: Optional[str] = None,
                   timeout: float = 10.0) -> tuple[int, Optional[dict]]:
    """POST a daemon endpoint with an empty body, returning
    ``(status, body-dict)``."""
    return _http_json("POST", url, token, timeout)
