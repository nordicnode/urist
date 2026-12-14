#!/usr/bin/env python3
"""fort_watch — the LP-19 fort-fall watcher service entrypoint.

Polls ``journal.db`` for new ``game_over`` events (the daemon's
LP-16 fall signal) and resurrects the fort through the supervisor
— ``systemctl restart urist-df-main.service`` — with the
resurrection-count guard from ``dfagent_harness.fort_reload``.
After a restart it verifies the reload (``GET /v1/status`` shows
citizens > 0) and resumes the planner loop (``POST
/v1/control/daemon/resume``), because the daemon restarts fresh
with ``loop_paused`` persisted True by the LP-16 stop and a
resurrected fort would otherwise sit paused forever.

This script owns no game state and touches no game: it reads the
journal, runs systemctl, and talks to the daemon's HTTP API.
It never kills DF itself and never fights the supervisor — the
restart goes through the supervisor's own unit, and run_df.py
owns the reload sequence (stale-DF kill, pinned-save load, pause
verification, pid watch).

Usage (as root, like the rest of the supervised stack)::

    fort_watch.py run [--state-dir DIR] [--save SAVE]
                      [--poll-interval S] [--once]
    fort_watch.py reset --save SAVE [--state-dir DIR]
    fort_watch.py status [--save SAVE] [--state-dir DIR]

``run`` is the systemd service (``urist-fort-watch.service``).
``reset`` is the deliberate coordinator reset of the guard/count
(the only way a guard-tripped save resurrects again). ``status``
prints the state plus unhandled falls as JSON.

Stale falls (2026-12-11): before acting on a ``game_over`` the
watcher checks whether the fort lived again after it — later
planner decisions, later ticked journal rows, a later fall
(``fr.live_evidence_after_game_over``), or its own continuity
record's last live fort past the fall. A stale fall is marked
handled (journaled ``fort_game_over_stale``) with no count and
no restart: the pulled S2 state carried fall 20753, long since
resurrected by hand and played to year 341, and the watcher
restarted the live fort because its state file had never
marked that event handled. First start follows the same rule
per event — stale falls seed the handled watermark, a fall
with no later live evidence resurrects (it is still the fort's
latest chapter, whoever was watching when it fell). Only a
CORRUPT state file still baselines past every fall: its count
is unknown, and resurrecting from it could bypass the guard.

Eval runs: stop the watcher unit first (``systemctl stop
urist-fort-watch.service``). An eval anchor fall must not be
resurrected or counted against the pinned save. The watcher also
skips any poll while a reload-request file exists (backstop).

Second trigger (VG-10): the ``game_over`` path is blind when DF
dies WITH the daemon — a fall followed by a map-unload abort, or
a DF crash, kills the RPC before the daemon can journal
``game_over`` (proven live 2026-11-29 23:09:54-23:10:12 UTC: the
fort fell, DF died, the daemon stopped via ``Requires=``, no
``game_over`` was ever written, and ``urist-df-main`` loop-failed
20 times on ``load-save: Can't find save`` because the base
folder held ``world.dat`` but no ``world.sav`` — DF renames
``world.sav`` to ``world.dat`` on load). So the watcher also
fires on DF-death evidence from its OWN observations (never the
daemon's journal, which may be dead): the df-main unit
``failed`` (or DF absent for a full poll interval while the unit
claims active/activating), PLUS the base save ``world.dat``-only,
PLUS a last known live fort (newest ticked journal row within
24 h). It then restores the base folder from the newest dated
backup (the coordinator's proven manual pattern), never loads a
backup folder as-is, and verifies the post-load guards (game
paused; drink >= 10) before declaring success. A deliberate
``systemctl stop`` leaves the unit ``inactive``, never
``failed``, and never sustains DF-absent under an active unit —
so it never fires. The N=3 resurrection guard is shared with
the ``game_over`` path: both paths count against the same
``ResurrectionState``.

Second fix (VG-10b): the crash path also restarts
``urist-daemon.service`` explicitly, after the df-main restart
and before waiting for daemon health — the daemon does NOT
auto-start when df-main restarts (proven live 2026-11-29:
df-main came up 23:32:58 UTC, the daemon only at 23:33:26 via a
manual ``systemctl start urist-daemon.service``), despite the
comment in ``urist-daemon.service`` claiming systemd "restarts
it fresh once the DF is reloaded". Without this, gate 1
(daemon health) times out and the recovery fails. A daemon-start
failure leaves a pending crash, and the restart-only retry
(Branch A) now also fires when df-main is active and the daemon
is down — not only when df-main is failed. The daemon restart
is a restart, not a start, so it is idempotent whether the
daemon is down or stale-running.

Third fix (VG-11b): the post-restore drink guard no longer
reads drink from ``GET /v1/status``. That endpoint returns the
poller's pause-gated lite state, which reports drink 0 most of
the time (stocks only on the poller's 60 s slow cadence, and
every 10 s fast collect overwrites it with a stock-less state)
— live-observed drink 0 while the fort had 26 — so the guard
false-failed terminally on a good restore and killed the
recovery. The guard now reads ``paused`` from ``GET /v1/pause``
and drink from ``GET /v1/stocks``: both are fresh RPC reads on
every call, live at guard time before the daemon loop has
ticked. ``GET /v1/snapshot`` was rejected as the drink source
(it returns assembled prose, and the Store diffing can collapse
the stocks section to "unchanged"), as was reload_fort's own
probe (a second RPC client from the watcher, with its own
300 s timeout). See ``verify_post_restore_guards``.

Fourth change (H4/H5/H6, reliability hardening): the watcher
runs against the S1 scratch fort on Mikey's machine as a user
unit — ``--user`` threads ``systemctl --user`` through the
three systemctl helpers, and the unit passes explicit
``--df-dir`` / ``--save-dir`` (the repo default is the VM's
``third_party/df_47_05``, wrong on his machine). A dead-end
denylist (``<state-dir>/dead-saves.txt``, one dated-backup
folder name per line, human-edited only) makes restore
selection skip known-bad saves, and the integrity check
requires a backup's ``world.sav`` to be non-trivial and within
2x of the largest older backup's size. The chosen backup's
size is recorded in the resurrection journal event.

Fifth change (H7, crash-loop escalation): the N=3 guard bounds
the total number of resurrections but not the rate — three
restores can burn in 15 minutes when a restore plays 4 minutes
and dies again. The shared ``ResurrectionState`` now also
carries a windowed fall history, and both decision functions
(``fr.decide`` for ``game_over`` falls, ``decide_crash`` for
DF-death crashes) trip the escalation instead of restoring:
two crashes with distinct signatures within 30 minutes, or
two resurrections within an hour. The fort is left down with
one loud ``fort_crash_loop`` journal event until a human runs
``fort_watch.py reset`` (the same deliberate reset as the N=3
guard). A retry of an already-counted fall never counts again
and never trips the escalation.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any, Callable, Optional

# Allow running from the repo root without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import fort_reload as fr  # noqa: E402
from dfagent_harness import save_pointer as sp  # noqa: E402

# run_df.py owns the (process name, cwd) identification of the DF
# this watcher watches; reuse it rather than duplicating the
# /proc scan. It is stdlib-only at import time (reload_fort is
# imported lazily inside its main()), so this does not pull the
# daemon's import chain into the watchdog. Unavailable -> the
# DF-alive check degrades to "unknown" and the sustained-absent
# trigger simply cannot fire (the unit-failed trigger is
# unaffected).
try:
    sys.path.insert(0, str(Path(__file__).resolve().parent
                           / "supervisor"))
    import run_df as _run_df  # noqa: E402
except Exception:  # noqa: BLE001 - optional, degrades gracefully
    _run_df = None

DEFAULT_BASE_URL = "http://127.0.0.1:8765"
#: Daemon unit, restarted explicitly by the crash path (VG-10b).
#: The daemon does NOT auto-start on a df-main restart — proven
#: live 2026-11-29 — so the watcher restarts it itself rather
#: than trusting the (wrong) comment in urist-daemon.service.
DEFAULT_DAEMON_UNIT = "urist-daemon.service"
DEFAULT_RELOAD_REQUEST = (
    Path.home() / ".config" / "df-agent-harness" / "reload-request")

#: Post-restore drink floor (mirrors reload_fort.py GUARD 2: a
#: save below this is refused, never silently handed to a run).
DRINK_FLOOR = 10
#: How recent the last known live fort must be for the crash
#: trigger to fire. The daemon stops writing ticked journal rows
#: the moment it dies, so the newest ticked row freezes at the
#: fall; older than this, the crash is stale and needs a human.
LIVE_WINDOW_S = 24 * 3600
#: Continuity-file (the watcher's own liveness record) format
#: version and per-save filename prefix.
CONTINUITY_VERSION = 1
CONTINUITY_FILENAME_PREFIX = "fort-watch-continuity-"
#: Dated AUTOBACKUP folders: <base>-YYYYY-MM-DD (same rule as
#: reload_fort.py's _DATE_RE, duplicated so the watcher stays
#: import-independent of reload_fort). <base> is the save
#: folder's full name, or its first BACKUP_STEM_MAX_LEN chars
#: when the folder is longer (DF truncates the stem — S2's
#: gen2-region7-00332-01-15 backs up as gen2-region7-00332-0-*).
_DATE_RE = re.compile(r"^(.+)-(\d{5})-(\d{2})-(\d{2})$")
#: DF truncates the autobackup stem to this many characters
#: (same rule as reload_fort.py's BACKUP_STEM_MAX_LEN, kept in
#: sync — see the comment there for the live evidence).
BACKUP_STEM_MAX_LEN = 20
#: Minimum world.sav size (bytes) for a dated backup to count
#: as intact (H6). Live saves are far larger — region2 ~15.5 MB
#: (design doc §1.1), S1 35,928,968 bytes for the newest backup
#: region6-01050-01-15-01053-02-08 (2026-12-02) — so 1 MB only
#: rejects torn/partial writes, never a real save.
MIN_BACKUP_SAV_BYTES = 1_000_000
#: A candidate backup's world.sav must be within this factor of
#: the largest older backup's world.sav (H6). Live growth is
#: slow (S1: 35,028,792 -> 35,928,968 over ~2.5 in-game years,
#: +2.6%), so 2x is generous; a torn save is far smaller.
BACKUP_SIZE_RATIO_MAX = 2.0
#: Dead-end denylist filename (H5), under the state dir. One
#: dated-backup folder name per line; only a human edits it.
DEAD_SAVES_FILENAME = "dead-saves.txt"


def default_df_dir() -> Path:
    """The DF install dir this repo's stack runs from
    (``third_party/df_47_05`` under the repo root)."""
    return (Path(__file__).resolve().parent.parent
            / "third_party" / "df_47_05")


def default_harness_root() -> Path:
    """The repo root (holds ``logs/df-crashes/``)."""
    return Path(__file__).resolve().parent.parent


def default_state_dir() -> Path:
    """``~/.config/df-agent-harness`` (or ``$XDG_CONFIG_HOME/...``).

    Same rule as ``dfagent_harness.daemon.default_state_dir``,
    reimplemented here so the watcher stays importable (and
    runnable) even if the daemon module itself is broken — a
    watchdog must not share its watched process's import chain.
    """
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / "df-agent-harness"
    return Path.home() / ".config" / "df-agent-harness"


def _log(msg: str) -> None:
    print(f"fort_watch: {msg}", flush=True)



def effective_save(ctx: "WatchContext") -> str:
    """Folder the supervisor will load: the live-save pointer
    when present, else the lineage/base ``ctx.save``.

    The fort may be played from a dated backup folder (live
    2026-12-11: pointer-less manual play at 341, base at
    332); a DF death then leaves THAT folder world.dat-only
    while the base sits loadable and stale. Crash detection
    must look at the loaded folder, not just the base. A
    malformed pointer reads as the base here (run_df refuses
    loudly on it at reload; the watcher must not guess a
    restore target from corruption)."""
    try:
        pointer = sp.read_pointer(
            ctx.state_dir / sp.POINTER_FILENAME)
    except sp.SavePointerError as exc:
        _log(f"live-save pointer unreadable ({exc}); "
             f"watching base save {ctx.save}")
        return ctx.save
    return pointer["save"] if pointer else ctx.save


def refresh_lineage_anchor(ctx: "WatchContext") -> str:
    """Follow the live-save pointer's lineage (2026-12-14).

    ``ctx.save`` is the base/restore anchor. It used to be
    pinned by the unit (--save gen2-region7-00332-01-15);
    when the live fort became a different lineage
    (gen2-region6-*) the pin named a retired fort and a
    crash restore would have searched a lineage with no
    backups in it. Unless the operator pinned --save
    explicitly, the anchor is re-derived from the pointer
    every poll, so a fort change is followed without a unit
    edit. A missing/malformed pointer or an ambiguous
    lineage keeps the current anchor and logs loudly —
    never a guessed restore target."""
    if ctx.save_pinned or ctx.save_dir is None:
        return ctx.save
    try:
        pointer = sp.read_pointer(
            ctx.state_dir / sp.POINTER_FILENAME)
    except sp.SavePointerError as exc:
        _log(f"live-save pointer unreadable ({exc}); "
             f"keeping lineage anchor {ctx.save}")
        return ctx.save
    if pointer is None:
        return ctx.save
    try:
        anchor = sp.derive_lineage_anchor(
            ctx.save_dir, pointer["save"], pinned=ctx.save)
    except sp.SavePointerError as exc:
        _log(f"WARNING: {exc}; keeping lineage anchor "
             f"{ctx.save}")
        return ctx.save
    if anchor != ctx.save:
        _log(f"lineage anchor follows live-save pointer: "
             f"{ctx.save} -> {anchor} "
             f"(pointer save {pointer['save']})")
        ctx.save = anchor
    return ctx.save


def write_restored_pointer(ctx: "WatchContext",
                           backup: str) -> None:
    """Point the supervisor at the restored base folder,
    content-dated by the backup it was restored from.
    Best effort, loud on failure: without it run_df would
    reload the fallen pointer folder and refuse."""
    try:
        sp.write_pointer(
            ctx.state_dir / sp.POINTER_FILENAME, ctx.save,
            source="fort-watch-restore",
            date=sp.parse_save_date(backup))
    except Exception as exc:  # noqa: BLE001 - log, continue
        _log(f"WARNING: live-save pointer write failed "
             f"({exc}); supervisor may refuse the reload")


@dataclass
class WatchContext:
    """Everything one poll / one event handling needs. Plain
    fields (not globals) so tests can inject fakes for the
    systemctl call, the HTTP calls, the clock, and sleep."""
    state_dir: Path
    save: str
    # True only when the operator passed --save explicitly:
    # the anchor then stays pinned instead of following the
    # live-save pointer's lineage (refresh_lineage_anchor).
    save_pinned: bool = False
    df_unit: str = fr.DEFAULT_DF_UNIT
    daemon_unit: str = DEFAULT_DAEMON_UNIT
    base_url: str = DEFAULT_BASE_URL
    poll_interval: float = fr.POLL_INTERVAL_S
    reload_request: Path = DEFAULT_RELOAD_REQUEST
    journal_db: Optional[Path] = None
    token: Optional[str] = None
    # Crash-trigger (VG-10) configuration. ``df_dir``/``save_dir``
    # are None by default: the crash trigger is OFF unless the
    # caller configures it (main() always does, from the repo
    # layout or --df-dir/--save-dir). A default-constructed
    # context — e.g. the LP-19 game_over tests — must never
    # observe the live save dir or the live unit and act on it.
    df_dir: Optional[Path] = None
    save_dir: Optional[Path] = None
    harness_root: Optional[Path] = None
    # H4: True when the stack runs as user units — the three
    # systemctl helpers are then bound with ``--user``.
    systemctl_user: bool = False
    # H5: dated-backup folder names that must never be
    # auto-restored (read from dead-saves.txt by main()).
    denied_saves: frozenset[str] = frozenset()
    unit_state: Callable[[str], Any] = None  # type: ignore[assignment]
    unit_resetter: Callable[[str], bool] = None  # type: ignore[assignment]
    df_alive: Callable[[], Any] = None  # type: ignore[assignment]
    now: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    restarter: Callable[..., bool] = None  # type: ignore[assignment]
    http_get: Callable[..., Any] = fr.http_get_json
    http_post: Callable[..., Any] = fr.http_post_json

    def __post_init__(self) -> None:
        if self.journal_db is None:
            self.journal_db = self.state_dir / "journal.db"
        if self.restarter is None:
            self.restarter = partial(
                restart_df_unit, user=self.systemctl_user)
        if self.harness_root is None:
            self.harness_root = default_harness_root()
        if self.save_dir is None and self.df_dir is not None:
            self.save_dir = Path(self.df_dir) / "data" / "save"
        if self.unit_state is None:
            self.unit_state = partial(
                unit_active_state, user=self.systemctl_user)
        if self.unit_resetter is None:
            self.unit_resetter = partial(
                reset_failed_unit, user=self.systemctl_user)
        if self.df_alive is None:
            self.df_alive = lambda: default_df_alive(self.df_dir)

    @property
    def crash_configured(self) -> bool:
        """True when the crash trigger has a DF/save dir to
        observe. False for a default-constructed context."""
        return self.df_dir is not None and self.save_dir is not None


def _read_token(state_dir: Path) -> Optional[str]:
    """Bearer token for the daemon API (0600, same dir). None
    when absent/unreadable — the watcher then tries unauthenticated
    and the daemon refuses, which the recovery step reports."""
    try:
        token = (Path(state_dir) / "token").read_text(
            encoding="utf-8").strip()
    except (OSError, ValueError):
        return None
    return token or None


def read_dead_saves(path: Path | str) -> set[str]:
    """The H5 dead-end denylist: one dated-backup folder name
    per line. Blank lines and ``#`` comments are skipped;
    entries are matched exactly against backup folder names.
    A missing file reads as empty (no denylist configured yet
    — S1 has no known dead ends); an unreadable file also reads
    as empty, logged. Never raises. Only a human edits the
    file's contents; the watcher only reads it."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return set()
    except (OSError, ValueError) as exc:
        _log(f"dead-saves denylist {path} unreadable ({exc}); "
             f"treating as empty")
        return set()
    denied = set()
    for line in text.splitlines():
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        denied.add(entry)
    return denied


def _systemctl_base(user: bool) -> list[str]:
    """``["systemctl", "--user"]`` for user units (H4 — the S1
    stack on Mikey's machine), else plain ``["systemctl"]``."""
    return ["systemctl", "--user"] if user else ["systemctl"]


def restart_df_unit(unit: str,
                    timeout: float = fr.RESTART_TIMEOUT_S,
                    user: bool = False) -> bool:
    """``systemctl restart <unit>`` (argv, never a shell). True
    on exit 0; any failure (nonzero exit, timeout, missing
    systemctl) is False, never an exception. ``user=True`` runs
    ``systemctl --user`` (H4)."""
    base = _systemctl_base(user)
    label = " ".join(base)
    try:
        proc = subprocess.run(base + ["restart", unit],
                              timeout=timeout, capture_output=True,
                              text=True)
    except (subprocess.TimeoutExpired, OSError) as exc:
        _log(f"{label} restart {unit} failed: {exc}")
        return False
    if proc.returncode != 0:
        _log(f"{label} restart {unit} exited {proc.returncode}: "
             f"{(proc.stderr or '').strip()}")
        return False
    return True


def unit_active_state(unit: str, timeout: float = 15,
                      user: bool = False) -> Optional[str]:
    """``systemctl show <unit> --property=ActiveState --value``.

    Returns the state (``active``, ``inactive``, ``failed``,
    ``activating``, ``deactivating``, ...) or None when it cannot
    be determined (no systemd, unknown unit, timeout, empty or
    multi-line output). Never raises: an unknown unit state is
    "no crash evidence", not a crash. Silent on failure — the
    ``status`` command surfaces the state (or "unknown") for an
    operator, and a failed lookup must not spam the journal
    every poll. ``user=True`` runs ``systemctl --user`` (H4)."""
    try:
        proc = subprocess.run(
            _systemctl_base(user) + ["show", unit,
                                     "--property=ActiveState",
                                     "--value"], timeout=timeout,
            capture_output=True, text=True)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0:
        return None
    state = (proc.stdout or "").strip()
    if not state or "\n" in state:
        return None
    return state


def reset_failed_unit(unit: str, timeout: float = 30,
                      user: bool = False) -> bool:
    """``systemctl reset-failed <unit>`` (best-effort). A
    start-limit-hit unit refuses new starts until its failure
    state is cleared — the coordinator's proven manual pattern
    is reset-failed THEN start, so the crash path does the same
    before its restart. True on exit 0; any failure is False,
    never an exception (the caller still attempts the restart).
    ``user=True`` runs ``systemctl --user`` (H4).
    """
    base = _systemctl_base(user)
    label = " ".join(base)
    try:
        proc = subprocess.run(base + ["reset-failed", unit],
                              timeout=timeout, capture_output=True,
                              text=True)
    except (subprocess.TimeoutExpired, OSError) as exc:
        _log(f"{label} reset-failed {unit} failed: {exc}")
        return False
    if proc.returncode != 0:
        _log(f"{label} reset-failed {unit} exited "
             f"{proc.returncode}: {(proc.stderr or '').strip()}")
        return False
    return True


def default_df_alive(df_dir: Optional[Path]) -> Optional[bool]:
    """True when a Dwarf_Fortress process has ``df_dir`` as its
    cwd (via run_df.find_df_pid), False when none does, None
    when the check is unavailable (run_df unimportable, no
    df_dir, or /proc unreadable). None means "unknown", never
    "dead": only a positive False feeds the sustained-absent
    trigger."""
    if df_dir is None or _run_df is None:
        return None
    try:
        return _run_df.find_df_pid(Path(df_dir)) is not None
    except Exception:  # noqa: BLE001 - degrades to unknown
        return None


def latest_ticked_journal_row(
        journal_db: Path) -> Optional[dict[str, Any]]:
    """The newest journal row that carries a game tick
    (``at``, ``tick``), or None when there is none (or no
    journal DB). The daemon writes ticked rows (notably
    ``watcher_continuity`` with the last live tick) while the
    fort lives and stops the moment it dies, so this freezes at
    the fall — it is the watcher's "last known live fort" and
    needs no live daemon. A malformed row raises ValueError
    (loud, like the game_over reader); a corrupt DB raises
    sqlite3.DatabaseError. Un-ticked rows (``daemon_started``,
    the watcher's own appends) prove the daemon ran, not that a
    fort was live, so they are ignored."""
    if not Path(journal_db).exists():
        return None
    conn = sqlite3.connect(f"file:{Path(journal_db)}?mode=ro",
                           uri=True, timeout=10)
    try:
        row = conn.execute(
            "SELECT at, tick FROM daemon_events WHERE tick IS NOT "
            "NULL ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    at, tick = row
    if isinstance(at, bool) or not isinstance(at, (int, float)):
        raise ValueError(
            f"malformed journal row: at must be a number, got "
            f"{at!r}")
    if isinstance(tick, bool) or not isinstance(tick, int):
        raise ValueError(
            f"malformed journal row: tick must be an int, got "
            f"{tick!r}")
    return {"at": float(at), "tick": tick}


def base_save_state(save_dir: Path, save: str) -> str:
    """State of the pinned base save folder, by its files:

    - ``"dat_only"`` — ``world.dat`` present, no ``world.sav``:
      the fort was loaded when DF died (DF renames
      ``world.sav`` to ``world.dat`` on load) and nothing
      saved it back. This is the fall/crash signature.
    - ``"loadable"`` — ``world.sav`` present (a blind
      ``load-save`` could work; the crash path must not fire).
    - ``"missing"`` — neither file (the base folder is gone or
      empty; same as ``dat_only`` with nothing to preserve).
    - ``"both"`` — both present (should not happen; treated as
      loadable — a load could work — so the crash path does not
      fire).

    Raises ValueError on a bad save name."""
    fr.validate_save_name(save)
    base = Path(save_dir) / save
    has_dat = (base / "world.dat").is_file()
    has_sav = (base / "world.sav").is_file()
    if has_dat and not has_sav:
        return "dat_only"
    if has_sav and not has_dat:
        return "loadable"
    if has_dat and has_sav:
        return "both"
    return "missing"


def _backup_stems(save: str) -> tuple[str, ...]:
    """Stems DF may use for ``save``'s autobackups: the full
    folder name, plus its first ``BACKUP_STEM_MAX_LEN`` chars
    when it is longer (DF truncates the stem — see the
    constant). A short name has exactly one stem. Same rule as
    reload_fort.py's helper; keep the two in sync."""
    if len(save) > BACKUP_STEM_MAX_LEN:
        return (save, save[:BACKUP_STEM_MAX_LEN])
    return (save,)


def _usable_backup_stems(save: str, folders: list[str]
                         ) -> frozenset[str]:
    """Candidate stems for ``save`` that no other save in the
    dir claims. A stem is contested when another save claims it
    (named it, or a longer folder truncating to it) — two saves
    sharing a truncated stem would write indistinguishable
    backups, so the contested stem is dropped and the caller
    falls back (no match -> refuse loudly, never a wrong
    restore). When ``save`` names a folder in the dir, that
    folder is the owner and ANY other claimant contests; when
    it does not (a bare stem argument), one claimant is the
    owner and two contest. Claimants that are part of this
    save's own lineage do not count: its dated backups (same
    stem, later date) and folders derived from the save or
    from a claimant — ``<save>-dead-...`` asides from a
    restore, ``<save>-<date>`` full-stem backups, crash
    copies. (A restore's aside folder truncates to the same
    20 chars, so without this the first restore would break
    the next one.) A renamed copy of the save (``<save>-fix``)
    shares the lineage by name, so its backups are
    indistinguishable from this save's — do not play one in
    the same dir. All directories count as potential
    competitors, world.sav or not: a save whose world.sav DF
    destroyed still owns its backups. Residual limit: if a
    same-stem sibling's base folder is gone, only its backups
    remain under the shared stem and names alone cannot
    separate them — do not delete a long-named save's base
    while a same-stem sibling lives in the dir. Same rule as
    reload_fort.py's helper; keep the two in sync."""
    stems = _backup_stems(save)
    is_folder = save in folders
    usable = set()
    for stem in stems:
        raw = []
        for folder in folders:
            if folder == save:
                continue
            m = _DATE_RE.match(folder)
            if m and m.group(1) in stems:
                continue  # own dated backup, not a competing save
            if folder == stem or (
                    len(folder) > BACKUP_STEM_MAX_LEN
                    and folder[:BACKUP_STEM_MAX_LEN] == stem):
                raw.append(folder)
        owners = [
            folder for folder in raw
            if not folder.startswith(save + "-")
            and not any(other != folder
                        and folder.startswith(other + "-")
                        for other in raw)]
        if not owners or (not is_folder and len(owners) == 1):
            usable.add(stem)
    return frozenset(usable)


def _dated_backups(save_dir: Path, save: str
                    ) -> list[tuple[tuple[int, int, int], str,
                                    Optional[int]]]:
    """Dated autobackup folders for ``save`` — ``(in-game date,
    folder name, world.sav size in bytes or None when its size
    cannot be read)`` — ascending by in-game date, NOT mtime
    (mtime is unreliable after a copy). Only folders named
    ``<stem>-YYYYY-MM-DD`` holding a ``world.sav`` file, where
    ``<stem>`` is the save's full name or its first
    ``BACKUP_STEM_MAX_LEN`` chars (DF truncates long stems),
    and the stem is not contested by another save in the dir
    (see ``_usable_backup_stems``). Empty when the save dir
    does not exist."""
    fr.validate_save_name(save)
    if not Path(save_dir).is_dir():
        return []
    folders = [entry.name for entry in sorted(Path(save_dir).iterdir())
               if entry.is_dir()]
    stems = _usable_backup_stems(save, folders)
    found = []
    for name in folders:
        m = _DATE_RE.match(name)
        if not m or m.group(1) not in stems:
            continue
        entry = Path(save_dir) / name
        if not (entry / "world.sav").is_file():
            continue
        try:
            size = (entry / "world.sav").stat().st_size
        except OSError:
            size = None
        date = (int(m.group(2)), int(m.group(3)), int(m.group(4)))
        found.append((date, name, size))
    found.sort(key=lambda item: item[0])
    return found


def newest_dated_backup(save_dir: Path, save: str) -> Optional[str]:
    """Newest dated autobackup folder for ``save`` — a folder
    named ``<stem>-YYYYY-MM-DD`` holding a ``world.sav``,
    where ``<stem>`` is the save's full name or its first
    ``BACKUP_STEM_MAX_LEN`` chars (DF truncates long stems),
    newest by the in-game date in the suffix, NOT by mtime
    (same rule as reload_fort.resolve_save; mtime is
    unreliable after a copy). Returns the folder name, or None
    when no dated backup with a ``world.sav`` exists. Raises
    ValueError on a bad save name. Presence-only: it does NOT
    apply the denylist (H5) or the integrity check (H6) — the
    restore path uses ``newest_intact_backup`` for that."""
    cands = _dated_backups(save_dir, save)
    return cands[-1][1] if cands else None


def backup_sav_size(save_dir: Path, backup: str) -> Optional[int]:
    """``world.sav`` size (bytes) of one dated backup folder,
    or None when it cannot be read."""
    try:
        return (Path(save_dir) / backup / "world.sav").stat().st_size
    except OSError:
        return None


def newest_intact_backup(save_dir: Path, save: str,
                         denied: frozenset[str] = frozenset(),
                         log: bool = True
                         ) -> Optional[str]:
    """Newest dated backup that is safe to restore (H5 + H6):
    newest by in-game date, skipping — with a loud log line for
    each skip — (a) backups on the dead-end denylist and (b)
    backups failing the integrity check: ``world.sav`` must be
    at least ``MIN_BACKUP_SAV_BYTES`` and within
    ``BACKUP_SIZE_RATIO_MAX`` of the largest older backup's
    ``world.sav`` (the largest older size is the reference so
    one torn older backup cannot poison a good newest; a
    candidate with no older backup is judged on the floor
    alone). Returns the folder name, or None when nothing
    passes — the caller then stops and a human picks a save.
    ``log=False`` silences the skip lines (``status`` prints
    JSON to stdout, which the lines would corrupt)."""
    fr.validate_save_name(save)
    cands = _dated_backups(save_dir, save)
    for i in range(len(cands) - 1, -1, -1):
        _date, name, size = cands[i]
        if name in denied:
            if log:
                _log(f"DENIED-BACKUP {name}: on the dead-end "
                     f"denylist; skipping")
            continue
        if size is None or size < MIN_BACKUP_SAV_BYTES:
            if log:
                _log(f"REJECTED-BACKUP {name}: world.sav size "
                     f"{size} bytes is below the "
                     f"{MIN_BACKUP_SAV_BYTES}-byte floor (torn or "
                     f"partial save); skipping")
            continue
        older = [s for (_d, _n, s) in cands[:i]
                 if s is not None and s >= MIN_BACKUP_SAV_BYTES]
        if older:
            ref = max(older)
            if (size < ref / BACKUP_SIZE_RATIO_MAX
                    or size > ref * BACKUP_SIZE_RATIO_MAX):
                if log:
                    _log(f"REJECTED-BACKUP {name}: world.sav "
                         f"{size} bytes is outside "
                         f"{BACKUP_SIZE_RATIO_MAX}x of the largest "
                         f"older backup ({ref} bytes); skipping")
                continue
        return name
    return None


def crash_signature(save: str, save_dir: Path,
                    last_live_tick: Optional[int]) -> str:
    """Fingerprint of one crash, stable while unrestored: the
    fallen ``world.dat``'s mtime/size plus the last live tick.
    A retry of the same crash (same unrestored base, same frozen
    journal) has the same signature and must not count again;
    a new crash (different base state or tick) differs. The
    journal's max id is deliberately NOT part of it: the
    watcher's own failure appends would change it and turn a
    retry into a "new" crash."""
    base = Path(save_dir) / save
    dat = base / "world.dat"
    try:
        st = dat.stat()
        mtime_ns, size = st.st_mtime_ns, st.st_size
    except OSError:
        mtime_ns, size = 0, 0
    return f"crash:{save}:{mtime_ns}:{size}:{last_live_tick}"


def preserve_crash_evidence(df_dir: Path,
                            harness_root: Path) -> list[str]:
    """Copy DF's log streams aside BEFORE killing/relaunching
    DF — the same evidence reload_fort.preserve_crash_evidence
    saves, in the same place (``logs/df-crashes/*-<UTC ts>.log``)
    and the same names. Duplicated (not imported) so the
    watcher stays import-independent of reload_fort, which
    pulls the harness/DFHack chain at import time; keep the two
    in sync if either changes. Returns the copied basenames.
    Never raises: evidence must never block a restore."""
    copied: list[str] = []
    try:
        crash_dir = Path(harness_root) / "logs" / "df-crashes"
        crash_dir.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        for name in ("stderr.log", "stdout.log"):
            src = Path(df_dir) / name
            if src.is_file() and src.stat().st_size > 0:
                shutil.copy2(src, crash_dir / f"{name[:-4]}-{ts}.log")
                copied.append(f"{name[:-4]}-{ts}.log")
        dfhack_log = Path(harness_root) / "logs" / "dfhack.log"
        if dfhack_log.is_file() and dfhack_log.stat().st_size > 0:
            shutil.copy2(dfhack_log, crash_dir / f"dfhack-{ts}.log")
            copied.append(f"dfhack-{ts}.log")
    except Exception as exc:  # noqa: BLE001 - never block a restore
        _log(f"crash evidence preservation failed (continuing): "
             f"{exc}")
    return copied


def restore_base_from_newest_backup(
        save_dir: Path, save: str, now: Optional[float] = None,
        denied: frozenset[str] = frozenset(),
        allow_loadable_base: bool = False
        ) -> tuple[Optional[str], Optional[str]]:
    """Restore the pinned base folder from its newest dated
    backup — the coordinator's proven manual pattern (4th time
    2026-11-29): preserve the fallen save aside, then copy the
    backup into the base folder. The supervisor pin keeps
    pointing at the base folder; a backup folder is NEVER
    loaded as-is (its autosaves would overwrite the only good
    copy). The backup is the newest INTACT one
    (``newest_intact_backup``: denylist + integrity check, H5 +
    H6), never a denied or torn save. Returns ``(backup_folder,
    None)`` on success or ``(None, error)`` on failure. The
    aside folder is ``<save>-dead-<UTC ts>`` (UTC wall time —
    the watcher cannot know the fallen save's in-game date; the
    manual pattern used the in-game date, e.g.
    ``region2-00125-04-12-dead-00129-07-15``). A failed copy
    rolls the aside folder back into place, so the base is
    never left half-restored."""
    fr.validate_save_name(save)
    base = Path(save_dir) / save
    state = base_save_state(save_dir, save)
    # allow_loadable_base (live-save pointer, 2026-12-11):
    # the loaded folder was a dated backup and it fell; the
    # base is loadable but STALE. Restoring over it (after
    # preserving it aside, below) is the recovery — refusing
    # would leave only the stale base to load.
    if state not in ("dat_only", "missing") and not (
            allow_loadable_base
            and state in ("loadable", "both")):
        return None, (f"base save {save} is {state}, not "
                      f"world.dat-only; refusing to restore over it")
    backup = newest_intact_backup(save_dir, save, denied)
    if backup is None:
        if newest_dated_backup(save_dir, save) is None:
            return None, (f"no dated backup with world.sav for "
                          f"{save}")
        return None, (f"no dated backup for {save} passed the "
                      f"denylist/integrity checks; a human must "
                      f"pick a save")
    aside = None
    if state != "missing":
        ts = time.strftime("%Y%m%d-%H%M%S",
                           time.gmtime(now if now is not None
                                       else time.time()))
        aside = Path(save_dir) / f"{save}-dead-{ts}"
        n = 2
        while aside.exists():
            aside = Path(save_dir) / f"{save}-dead-{ts}-{n}"
            n += 1
        try:
            shutil.move(str(base), str(aside))
        except OSError as exc:
            return None, (f"could not preserve fallen save aside "
                          f"({base} -> {aside}): {exc}")
    try:
        shutil.copytree(str(Path(save_dir) / backup), str(base))
    except OSError as exc:
        if aside is not None:
            try:
                shutil.move(str(aside), str(base))
            except OSError:
                # The base folder is gone, but the fallen save
                # survives aside — say so plainly, so the
                # operator knows exactly where to recover from.
                return None, (
                    f"could not copy backup {backup} into {base}: "
                    f"{exc}; AND the rollback failed — the base "
                    f"folder is gone, the fallen save survives "
                    f"aside at {aside}")
        return None, (f"could not copy backup {backup} into "
                      f"{base}: {exc}")
    return backup, None


def continuity_path(state_dir: Path | str, save: str) -> Path:
    """Continuity-file path for a save (per-save, like the
    resurrection state file)."""
    return Path(state_dir) / (
        CONTINUITY_FILENAME_PREFIX + fr.validate_save_name(save)
        + ".json")


@dataclass(frozen=True)
class Continuity:
    """The watcher's own liveness record for one save: the last
    live fort it observed, whether DF has been absent, and
    which DF-death crashes it already handled or has pending.

    This file — NOT the daemon's journal — is the crash
    trigger's memory of "the fort was live". The daemon may be
    dead (that is the point of the trigger), so nothing the
    daemon wrote after the fall can be trusted, and nothing in
    memory survives a watcher restart. It lives in the daemon
    state dir (survives restarts and VM replacements, like the
    resurrection state file).
    """
    version: int = CONTINUITY_VERSION
    save: str = fr.DEFAULT_SAVE
    last_live_at: Optional[float] = None
    last_live_tick: Optional[int] = None
    df_absent_since: Optional[float] = None
    pending_crash: Optional[dict[str, Any]] = None
    last_handled_crash_signature: Optional[str] = None
    last_handled_crash_at: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "save": self.save,
            "last_live_at": self.last_live_at,
            "last_live_tick": self.last_live_tick,
            "df_absent_since": self.df_absent_since,
            "pending_crash": self.pending_crash,
            "last_handled_crash_signature":
                self.last_handled_crash_signature,
            "last_handled_crash_at": self.last_handled_crash_at,
        }

    @classmethod
    def from_dict(cls, data: Any, save: str) -> "Continuity":
        """Strict parse: any wrong-typed field raises ValueError
        and the caller starts fresh (reported), never silently
        trusting a half-written file. A fresh file has no last
        live fort, so the crash trigger cannot fire until one is
        observed — the safe first-run behaviour."""
        if not isinstance(data, dict):
            raise ValueError("continuity must be a JSON object")
        version = data.get("version")
        if version != CONTINUITY_VERSION:
            raise ValueError(
                f"unsupported continuity version: {version!r}")
        stored_save = data.get("save")
        if stored_save != save:
            raise ValueError(
                f"continuity file is for save {stored_save!r}, not "
                f"{save!r}")

        def _float_or_none(key: str) -> Optional[float]:
            val = data.get(key)
            if val is None:
                return None
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError(
                    f"continuity {key} must be a number or null, "
                    f"got {val!r}")
            return float(val)

        def _int_or_none(key: str) -> Optional[int]:
            val = data.get(key)
            if val is None:
                return None
            if isinstance(val, bool) or not isinstance(val, int):
                raise ValueError(
                    f"continuity {key} must be an int or null, "
                    f"got {val!r}")
            return val

        pending = data.get("pending_crash")
        if pending is not None:
            if not isinstance(pending, dict):
                raise ValueError(
                    "continuity pending_crash must be an object or "
                    f"null, got {pending!r}")
            sig = pending.get("signature")
            if not isinstance(sig, str) or not sig:
                raise ValueError(
                    "continuity pending_crash.signature must be a "
                    f"non-empty str, got {sig!r}")
            for key in ("first_seen_at", "last_attempt_at"):
                val = pending.get(key)
                if (isinstance(val, bool)
                        or not isinstance(val, (int, float))):
                    raise ValueError(
                        "continuity pending_crash."
                        f"{key} must be a number, got {val!r}")
            if not isinstance(pending.get("counted"), bool):
                raise ValueError(
                    "continuity pending_crash.counted must be a "
                    f"bool, got {pending.get('counted')!r}")
            restored = pending.get("restored_backup")
            if restored is not None and (
                    not isinstance(restored, str) or not restored):
                raise ValueError(
                    "continuity pending_crash.restored_backup "
                    "must be a non-empty str or null, got "
                    f"{restored!r}")
            restored_stat = {}
            for key in ("restored_sav_mtime_ns",
                        "restored_sav_size"):
                val = pending.get(key)
                if val is not None and (
                        isinstance(val, bool)
                        or not isinstance(val, int)):
                    raise ValueError(
                        "continuity pending_crash."
                        f"{key} must be an int or null, got "
                        f"{val!r}")
                restored_stat[key] = val
            if restored is None and (
                    restored_stat["restored_sav_mtime_ns"] is not None
                    or restored_stat["restored_sav_size"] is not None):
                raise ValueError(
                    "continuity pending_crash has a restored-save "
                    "stat but no restored_backup")
            pending = {
                "signature": sig,
                "first_seen_at": float(pending["first_seen_at"]),
                "last_attempt_at": float(pending["last_attempt_at"]),
                "counted": pending["counted"],
                "restored_backup": restored,
                "restored_sav_mtime_ns":
                    restored_stat["restored_sav_mtime_ns"],
                "restored_sav_size":
                    restored_stat["restored_sav_size"],
            }
        handled_sig = data.get("last_handled_crash_signature")
        if handled_sig is not None and (
                not isinstance(handled_sig, str) or not handled_sig):
            raise ValueError(
                "continuity last_handled_crash_signature must be a "
                f"non-empty str or null, got {handled_sig!r}")
        return cls(
            version=CONTINUITY_VERSION,
            save=save,
            last_live_at=_float_or_none("last_live_at"),
            last_live_tick=_int_or_none("last_live_tick"),
            df_absent_since=_float_or_none("df_absent_since"),
            pending_crash=pending,
            last_handled_crash_signature=handled_sig,
            last_handled_crash_at=_float_or_none(
                "last_handled_crash_at"),
        )

    @classmethod
    def load(cls, path: Path | str,
             save: str) -> tuple["Continuity", Optional[str]]:
        """Load continuity, or a fresh record plus an error note
        when the file is missing (note None — a first run is not
        an error), corrupt, the wrong version, or for another
        save."""
        path = Path(path)
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls(save=save), None
        except OSError as exc:
            return cls(save=save), f"cannot read continuity file: {exc}"
        try:
            data = json.loads(raw)
        except ValueError as exc:
            return cls(save=save), f"corrupt continuity file (bad JSON): {exc}"
        try:
            return cls.from_dict(data, save), None
        except ValueError as exc:
            return cls(save=save), f"corrupt continuity file: {exc}"

    def save_to(self, path: Path | str) -> None:
        """Atomic save (temp file + rename in the same dir)."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), indent=2),
                       encoding="utf-8")
        tmp.replace(path)


def decide_crash(state: fr.ResurrectionState, signature: str,
                 already_counted: bool, now: float
                 ) -> tuple[str, Optional[str], Optional[str],
                            fr.ResurrectionState]:
    """Decide what one DF-death crash does — the crash-path twin
    of ``fr.decide``, against the SAME count and guard (the two
    paths share one ``ResurrectionState``; a fall costs one
    resurrection however it was detected).

    Returns ``(action, journal_kind, journal_detail, new_state)``:
    - ``"restart"`` — count below the max (or this fall was
      already counted — by a pending ``game_over`` event, or by
      a pending crash retry — so a retry does not count again):
      restore and restart. ``last_handled_event_id`` /
      ``pending_event_id`` are the ``game_over`` path's fields
      and are left alone here; on success ``handle_crash``
      advances them past a pending event for the same fall.
      A counted crash is recorded in the H7 fall history.
    - ``"escalate"`` — H7: this crash is the second distinct
      crash signature within 30 minutes: trip the escalation
      latch, no restart. The detail names the save, both
      signatures, the window, and the reset command.
    - ``"skip_escalated"`` — the escalation already tripped: no
      restart, no new journal event (the trip was already
      logged loudly once).
    - ``"guard_trip"`` — this fall would exceed the max: trip
      the guard, no restart. The detail names the save, the
      count, the max, and the reset command.
    - ``"skip_guarded"`` — the guard already tripped: no
      restart, no new journal event (the trip was already
      logged loudly once). Pure: returns a new state, never
      mutates the input."""
    if not isinstance(signature, str) or not signature:
        raise ValueError(
            f"crash signature must be a non-empty str, got "
            f"{signature!r}")
    if state.escalation_tripped:
        return ("skip_escalated", None, None, state)
    if state.guard_tripped:
        return ("skip_guarded", None, None, state)
    if not already_counted:
        escalation = fr.escalation_check(state, signature, "crash",
                                         now)
        if escalation is not None:
            return ("escalate", fr.JOURNAL_ESCALATION, escalation,
                    replace(state, escalation_tripped=True,
                            escalated_at=now))
    if state.resurrections >= fr.MAX_RESURRECTIONS \
            and not already_counted:
        detail = (
            f"fort_resurrection_guard: save {state.save} has fallen "
            f"{state.resurrections + 1} times; max resurrections "
            f"({fr.MAX_RESURRECTIONS}) reached — NOT restarting. "
            f"The fort keeps dying from the same save; a human "
            f"must look at why before it is resurrected again. "
            f"Reset deliberately with: fort_watch.py reset --save "
            f"{state.save}")
        return ("guard_trip", fr.JOURNAL_GUARD, detail,
                replace(state, guard_tripped=True,
                        guard_tripped_at=now))
    n = state.resurrections if already_counted \
        else state.resurrections + 1
    detail = (
        f"resurrecting save {state.save} (resurrection {n}/"
        f"{fr.MAX_RESURRECTIONS}) after DF-death crash "
        f"{signature}"
        + (" (retry)" if already_counted else ""))
    new_state = replace(state, resurrections=n,
                        last_restart_attempt_at=now)
    if not already_counted:
        new_state = replace(
            new_state,
            fall_history=fr.record_fall(
                state.fall_history, signature, "crash", now))
    return ("restart", fr.JOURNAL_RESURRECTED, detail, new_state)


def _wait_for(ctx: WatchContext, label: str, check: Callable[[], bool],
              deadline: float) -> bool:
    """Poll ``check`` until True or the deadline. Any exception
    from a check is a failed poll, not a crash — the wait keeps
    going until the deadline."""
    while ctx.now() < deadline:
        try:
            if check():
                return True
        except Exception as exc:  # noqa: BLE001 - keep waiting
            _log(f"recovery {label}: check failed ({exc}); retrying")
        ctx.sleep(5)
    _log(f"recovery {label}: timed out")
    return False


def verify_post_restore_guards(ctx: WatchContext,
                               deadline: float
                               ) -> tuple[bool, str]:
    """Post-restore guards (VG-10, live source VG-11b): the game
    must be paused and drink must be at or above the floor,
    read LIVE — ``paused`` from ``GET /v1/pause`` and ``drink``
    from ``GET /v1/stocks``.

    VG-11b: the VG-10 guard read both from ``GET /v1/status``,
    which returns the poller's pause-gated lite state
    (``ctx.get_state`` prefers ``poller.last_state``). The
    poller collects stocks only on its 60 s slow cadence and
    overwrites ``last_state`` with a stock-less fast collect
    every 10 s while paused, so ``state_summary`` reports
    ``drink: stocks.get("drink_units") or 0`` — 0 most of the
    time — and the guard false-failed terminally on a good
    restore (live-observed: /v1/status drink 0, fort drink 26).
    ``GET /v1/stocks`` is a fresh paused RPC collect of exactly
    the stocks section on every call (``collect_section`` ->
    ``paused_read`` -> ``observe.collect(sections=("stocks",))``),
    returning the raw ``drink_units`` int — the same field
    reload_fort.py's GUARD 2 reads — and ``GET /v1/pause`` is a
    fresh RPC read of the pause flag, not the poller's cached
    state (which only updates while paused). Both are live by
    construction at guard time: they need only the daemon up
    and DF reachable (gate 1 already proved that) and work
    before the daemon loop has ticked.

    Why not the other live sources: ``GET /v1/snapshot`` is
    also live, but it returns assembled PROSE — drink only as
    "Stocks: drink 26, ..." in the stocks section text, which
    the Store diffing can collapse to "stocks: unchanged
    (drink 26, ...)", and it carries no machine-readable
    ``paused`` at all — a terminal guard must not regex-parse
    prose. reload_fort's own probe (``fr.wait_fort``) is live
    too, but it opens a second DFHack RPC client from the
    watcher (which otherwise talks to the daemon only via HTTP
    + systemctl), polls focus every 10 s, and carries its own
    300 s timeout that would fight this guard's deadline.

    Returns ``(ok, reason)`` with reason one of ``""``,
    ``"not_paused"``, ``"drink_low"``, ``"guard_timeout"``.
    A readable ``paused: false`` or ``drink < DRINK_FLOOR`` is
    terminal — polling longer cannot change a fact about the
    loaded save, so fail fast. An unreadable read (daemon
    down, 503, malformed body) is transient and is retried
    until the deadline. A malformed ``paused`` (not a bool) is
    transient too: the guard never decides on a
    half-established read."""
    while ctx.now() < deadline:
        try:
            status, body = ctx.http_get(
                f"{ctx.base_url}/v1/pause", ctx.token, timeout=10)
        except Exception as exc:  # noqa: BLE001 - transient
            _log(f"post-restore guards: pause read failed ({exc}); "
                 f"retrying")
            ctx.sleep(5)
            continue
        if status != 200 or not isinstance(body, dict):
            ctx.sleep(5)
            continue
        paused = body.get("paused")
        if paused is False:
            return False, "not_paused"
        if not isinstance(paused, bool):
            ctx.sleep(5)
            continue
        try:
            status, body = ctx.http_get(
                f"{ctx.base_url}/v1/stocks", ctx.token, timeout=30)
        except Exception as exc:  # noqa: BLE001 - transient
            _log(f"post-restore guards: stocks read failed ({exc}); "
                 f"retrying")
            ctx.sleep(5)
            continue
        if status != 200 or not isinstance(body, dict):
            ctx.sleep(5)
            continue
        drink = body.get("drink_units")
        if isinstance(drink, bool) or not isinstance(drink, int):
            ctx.sleep(5)
            continue
        if drink >= DRINK_FLOOR:
            _log(f"post-restore guards OK: paused, drink {drink} "
                 f">= {DRINK_FLOOR}")
            return True, ""
        return False, "drink_low"
    _log("post-restore guards: timed out waiting for a readable "
         "pause/stocks read")
    return False, "guard_timeout"


def recover_after_restart(ctx: WatchContext,
                          post_restore_guards: bool = False
                          ) -> tuple[bool, str]:
    """Verify a restart actually brought the fort back, then
    resume the loop. Three gates, in order:

    1. ``GET /v1/health`` reports DF reachable (the daemon is up
       and bound to a live DF — note this alone does NOT prove a
       fort is loaded, only that DF answers RPC).
    2. ``GET /v1/status`` shows citizens > 0 (a fort is loaded
       with living citizens — the live read, not the stale
       ``/v1/status`` cache rule's exception: this IS the live
       endpoint, and it is the check AGENTS.md prescribes).
    3. ``POST /v1/control/daemon/resume`` + ``GET
       /v1/control/daemon`` shows ``loop_paused`` false.

    With ``post_restore_guards`` (crash path only) there is an
    extra gate between 2 and 3: ``GET /v1/pause`` must show the
    game paused and ``GET /v1/stocks`` must show drink >=
    DRINK_FLOOR, before the loop is resumed (VG-11b: live reads,
    not the poller's lite ``/v1/status`` — see
    ``verify_post_restore_guards``).

    Returns ``(ok, stage)`` where stage names the gate that
    failed ("" when all passed)."""
    deadline = ctx.now() + fr.RECOVERY_TIMEOUT_S

    def _healthy() -> bool:
        status, body = ctx.http_get(
            f"{ctx.base_url}/v1/health", ctx.token, timeout=10)
        return status == 200 and bool(
            isinstance(body, dict) and body.get("df_reachable"))

    if not _wait_for(ctx, "daemon healthy + DF reachable", _healthy,
                     deadline):
        return False, "health"
    _log("recovery: daemon healthy, DF reachable")

    def _loaded() -> bool:
        status, body = ctx.http_get(
            f"{ctx.base_url}/v1/status", ctx.token, timeout=30)
        return status == 200 and fr.is_fort_loaded(body)

    if not _wait_for(ctx, "fort loaded (citizens > 0)", _loaded,
                     deadline):
        return False, "fort_loaded"
    _log("recovery: fort loaded (citizens > 0)")

    if post_restore_guards:
        # VG-10 crash path only: the restore replays from a
        # backup, so verify the post-load guards (paused, drink
        # floor) BEFORE resuming the loop. A guard failure here
        # is terminal for this crash — the caller marks it
        # handled (no retry: the same backup would fail the
        # same guard) and leaves the fort paused, loudly logged.
        ok, reason = verify_post_restore_guards(ctx, deadline)
        if not ok:
            _log(f"recovery: POST-RESTORE GUARD FAILED ({reason}) — "
                 f"NOT resuming the loop; the fort is left paused "
                 f"for a human to look at")
            return False, "post_restore_guard"

    try:
        status, _ = ctx.http_post(
            f"{ctx.base_url}/v1/control/daemon/resume", ctx.token,
            timeout=10)
    except urllib.error.URLError as exc:
        _log(f"recovery resume: request failed: {exc}")
        return False, "resume"
    if status != 200:
        _log(f"recovery resume: daemon returned {status}")
        return False, "resume"

    def _resumed() -> bool:
        status, body = ctx.http_get(
            f"{ctx.base_url}/v1/control/daemon", ctx.token, timeout=10)
        return status == 200 and fr.daemon_resumed(body)

    if not _wait_for(ctx, "loop resumed", _resumed, deadline):
        return False, "resume"
    _log("recovery: planner loop resumed")
    return True, ""


def handle_event(ctx: WatchContext, state: fr.ResurrectionState,
                 event: dict[str, Any]) -> fr.ResurrectionState:
    """Handle one unhandled ``game_over`` event. Returns the new
    state (the caller saves it)."""
    now = ctx.now()
    action, kind, detail, new_state = fr.decide(state, event["id"], now)
    if action == "skip_escalated":
        _log(f"game_over {event['id']}: crash-loop escalation "
             f"already tripped for {state.save}; no restart")
        return new_state
    if action == "escalate":
        _log(f"game_over {event['id']}: CRASH-LOOP ESCALATION for "
             f"{state.save} — no restart")
        if fr.append_journal_event(ctx.journal_db, kind, detail) is None:
            _log("WARNING: could not write escalation event to "
                 "journal.db; the escalation still holds in the "
                 "state file")
        return new_state
    if action == "skip_guarded":
        _log(f"game_over {event['id']}: guard already tripped for "
             f"{state.save}; no restart")
        return new_state
    if action == "guard_trip":
        _log(f"game_over {event['id']}: GUARD TRIPPED for {state.save} "
             f"— no restart")
        if fr.append_journal_event(ctx.journal_db, kind, detail) is None:
            _log("WARNING: could not write guard event to journal.db; "
                 "the guard still holds in the state file")
        return new_state
    # action == "restart": record the intent in the journal first
    # (the daemon is about to be stopped by the restart, so this
    # write must happen before systemctl runs), then restart.
    _log(f"game_over {event['id']}: {detail}")
    if fr.append_journal_event(ctx.journal_db, kind, detail) is None:
        _log("WARNING: could not write resurrection event to "
             "journal.db; continuing with the restart")
    if not ctx.restarter(ctx.df_unit):
        _log(f"restart of {ctx.df_unit} failed; will retry after "
             f"the {fr.RETRY_BACKOFF_S:.0f}s backoff")
        fr.append_journal_event(
            ctx.journal_db, fr.JOURNAL_FAILED,
            f"resurrection of save {state.save} after game_over "
            f"event {event['id']}: systemctl restart "
            f"{ctx.df_unit} failed; retrying after backoff, "
            f"count stays {new_state.resurrections}/"
            f"{fr.MAX_RESURRECTIONS}")
        return new_state
    # Restarting df-main stops the daemon (Requires=) and does
    # NOT bring it back (VG-10b, proven live 2026-11-29; again
    # 2026-12-11, daemon stopped 1 s into this restart). The
    # old comment here claimed the daemon stays alive on this
    # path — it does not, and without this explicit restart
    # recovery gate 1 (daemon health) can only time out and
    # leave a pending retry against a fort that may already be
    # back. Restart, not start: idempotent either way.
    if not ctx.restarter(ctx.daemon_unit):
        _log(f"restart of {ctx.daemon_unit} failed; will retry "
             f"after the {fr.RETRY_BACKOFF_S:.0f}s backoff")
        fr.append_journal_event(
            ctx.journal_db, fr.JOURNAL_FAILED,
            f"resurrection of save {state.save} after game_over "
            f"event {event['id']}: systemctl restart "
            f"{ctx.daemon_unit} failed; retrying after backoff, "
            f"count stays {new_state.resurrections}/"
            f"{fr.MAX_RESURRECTIONS}")
        return new_state
    ok, stage = recover_after_restart(ctx)
    if not ok:
        _log(f"recovery failed at stage {stage!r} after restarting "
             f"{ctx.df_unit}; will retry after the backoff")
        fr.append_journal_event(
            ctx.journal_db, fr.JOURNAL_FAILED,
            f"resurrection of save {state.save} after game_over "
            f"event {event['id']}: restart issued but recovery "
            f"failed at stage {stage}; retrying after backoff, "
            f"count stays {new_state.resurrections}/"
            f"{fr.MAX_RESURRECTIONS}")
        return new_state
    _log(f"RESURRECTED-OK save={state.save} "
         f"count={new_state.resurrections}/{fr.MAX_RESURRECTIONS} "
         f"event={event['id']}")
    return replace(new_state, last_handled_event_id=event["id"],
                   pending_event_id=None,
                   last_resurrected_at=ctx.now())


def _update_continuity_observations(
        ctx: WatchContext,
        continuity: Continuity) -> Continuity:
    """Refresh the continuity record from this poll's
    observations (best-effort; any failure keeps the old
    values, never raises):

    - Last live fort: the newest ticked journal row (the daemon
      stops writing them the moment it dies, so this freezes at
      the fall). A newer row replaces the stored one; an older
      or missing journal never moves it backwards.
    - DF absence: when DF is positively absent while the unit
      reports active/activating, record when the absence
      started (first poll that saw it); when DF is alive, or
      the unit is inactive/failed/deactivating, clear it. The
      sustained-absent trigger needs the absence to span a full
      poll interval — a healthy restart leaves DF absent for
      seconds, never a whole interval.
    Returns the (possibly new) continuity; the caller saves it
    when it changed."""
    new = continuity
    try:
        row = latest_ticked_journal_row(ctx.journal_db)
    except Exception as exc:  # noqa: BLE001 - keep old values
        _log(f"continuity: cannot read journal ({exc}); keeping "
             f"last live fort as-is")
        row = None
    if row is not None:
        if (new.last_live_at is None
                or row["at"] > new.last_live_at):
            new = replace(new, last_live_at=row["at"],
                          last_live_tick=row["tick"])
    try:
        alive = ctx.df_alive()
    except Exception:  # noqa: BLE001 - unknown, keep as-is
        alive = None
    try:
        unit = ctx.unit_state(ctx.df_unit)
    except Exception:  # noqa: BLE001 - unknown, keep as-is
        unit = None
    if not isinstance(unit, str):
        unit = None
    if alive is True or unit in ("inactive", "failed",
                                "deactivating"):
        if new.df_absent_since is not None:
            new = replace(new, df_absent_since=None)
    elif alive is False and unit in ("active", "activating"):
        if new.df_absent_since is None:
            new = replace(new, df_absent_since=ctx.now())
    return new


def _base_is_restored_copy(save_dir: Path, save: str,
                           pending: dict[str, Any]) -> bool:
    """True when the base folder's ``world.sav`` is still the
    copy a previous attempt restored (same mtime_ns + size as
    recorded right after that restore). This is what makes a
    restart-only retry safe: it proves nobody has since loaded
    a different save into the base folder — the retry restarts
    the restore it already made, it never restarts a stranger's
    fort. Any unreadable file, or a mismatch, is False."""
    mtime_ns = pending.get("restored_sav_mtime_ns")
    size = pending.get("restored_sav_size")
    if mtime_ns is None or size is None:
        return False
    try:
        st = (Path(save_dir) / save / "world.sav").stat()
    except OSError:
        return False
    return (st.st_mtime_ns, st.st_size) == (mtime_ns, size)


def detect_crash(ctx: WatchContext, state: fr.ResurrectionState,
                 continuity: Continuity) -> Optional[dict[str, Any]]:
    """Evaluate the DF-death crash trigger. Returns a crash dict
    (``signature``, ``backup``, ``base_state``,
    ``last_live_tick``, ``last_live_at``, ``unit_state``,
    ``already_counted``, ``restored_already``) when ALL of these
    hold, else None:

    A. Restart-only retry of a pending resurrection whose
       restore already landed: the unit is still ``failed`` —
       or (VG-10b) df-main is active/activating while the
       daemon is down, which is what a failed daemon start
       leaves behind — the backoff has elapsed, and the base
       folder is still the restored copy (its ``world.sav``
       stat matches the one recorded at restore time). Inside
       the backoff the retry is suppressed — but only while
       there is no fresh-crash evidence (Branch B's death
       evidence plus the loaded/pointer folder
       ``world.dat``-only or missing); when the fort fell
       again, Branch B evaluates the fresh crash on its own
       terms without waiting out the backoff, and it wins
       over the retry even after the backoff (VG-12). The
       fresh-crash trigger below cannot see this case — the
       restore consumed it (the base is loadable now) — so
       without this branch a failed restart/recovery after a
       successful restore would never be retried.
    B. Fresh crash: death evidence (unit ``failed``, or DF
       absent for a full poll interval under an
       active/activating unit) PLUS the loaded (pointer)
       folder ``world.dat``-only (or missing) PLUS the last known
       live fort (newest ticked journal row) within
       LIVE_WINDOW_S PLUS this crash signature not already
       handled and not inside the retry backoff.

    (Checked by the handler, not here:) a newest dated backup
    exists — when it does not, this still returns a crash dict
    with ``backup`` None, so the handler can log loudly once
    and mark it handled instead of spamming every poll with a
    crash it cannot fix.

    ``already_counted`` is True when this fall was already
    counted — a pending ``game_over`` event for the same fall,
    or a pending crash retry — so a retry/restore does not
    count as a second resurrection. Raises on a malformed
    journal row (loud); a missing journal means no live fort
    was ever observed, so no crash."""
    if not ctx.crash_configured:
        return None
    now = ctx.now()
    try:
        unit = ctx.unit_state(ctx.df_unit)
    except Exception:  # noqa: BLE001 - unknown unit state
        unit = None
    if not isinstance(unit, str):
        return None
    row = latest_ticked_journal_row(ctx.journal_db)
    if row is None or now - row["at"] > LIVE_WINDOW_S:
        return None
    pending = continuity.pending_crash
    # Fresh-crash evidence, computed BEFORE Branch A so it can
    # win over the pending retry: death evidence plus the
    # loaded folder (the pointer save when one exists — a
    # dated backup played directly) world.dat-only or missing.
    # Its world.dat-only state is the crash signature even
    # when the base folder is loadable-but-stale.
    failed = unit == "failed"
    sustained_absent = (
        unit in ("active", "activating")
        and continuity.df_absent_since is not None
        and now - continuity.df_absent_since >= ctx.poll_interval)
    loaded_save = ctx.save
    base_state = "loadable"
    if failed or sustained_absent:
        loaded_save = effective_save(ctx)
        base_state = base_save_state(ctx.save_dir, loaded_save)
    fresh_evidence = (
        (failed or sustained_absent)
        and base_state in ("dat_only", "missing"))
    if (pending is not None and pending.get("restored_backup")
            and not fresh_evidence):
        # Branch A: the restore landed; only the restart or
        # the recovery failed. Retry the restart alone, after
        # the backoff, only while the unit is still failed —
        # or (VG-10b) df-main is up but the daemon is down,
        # which is exactly what a failed daemon start leaves
        # behind: the df restart succeeded, the daemon start
        # did not, and gate 1 (daemon health) timed out. The
        # base must still be our restored copy in both cases.
        # A deliberate stop leaves df-main inactive with NO
        # pending restore, so it can never match this branch
        # (and an inactive df-main matches neither arm here).
        # VG-12: the backoff suppresses a retry of the SAME
        # crash only while there is no fresh-crash evidence.
        # When the fort fell again — a new world.dat, no
        # world.sav, in the loaded folder — this is not a
        # retry at all, so Branch A is skipped above and
        # Branch B evaluates the new fall on its own terms
        # instead of waiting out the backoff: a new fall
        # during a pending crash's backoff was invisible to
        # the watcher (verified live 2026-11-30 ~00:41 UTC:
        # crash 1 restored 07-03, its recovery failed at
        # gate 2, the fort fell again ~00:30:30 with a new
        # signature, df-main hit failed at ~00:40:06, but the
        # watcher did not fire until the backoff elapsed
        # ~00:58:52). The base-stat check alone (the first
        # fix) missed the pointer-folder variant: the daemon
        # quicksave moves live-save.json to a dated backup,
        # the supervisor loads THAT folder, and its fall
        # leaves the base restored copy untouched — so the
        # suppression, and after the backoff the restart-only
        # rewind to the older base restore, both masked the
        # fresh fall. Fresh evidence now wins at any age.
        restored_copy = _base_is_restored_copy(
            ctx.save_dir, ctx.save, pending)
        if (now - pending["last_attempt_at"] < fr.RETRY_BACKOFF_S
                and restored_copy):
            return None
        daemon_down = False
        if unit in ("active", "activating"):
            try:
                daemon_state = ctx.unit_state(ctx.daemon_unit)
            except Exception:  # noqa: BLE001 - unknown daemon state
                daemon_state = None
            daemon_down = daemon_state in ("inactive", "failed")
        if (unit == "failed" or daemon_down) and restored_copy:
            return {"signature": pending["signature"],
                    "backup": pending["restored_backup"],
                    "base_state": "loadable",
                    "last_live_tick": row["tick"],
                    "last_live_at": row["at"], "unit_state": unit,
                    "already_counted": True,
                    "restored_already": True,
                    "restored_sav_mtime_ns":
                        pending["restored_sav_mtime_ns"],
                    "restored_sav_size":
                        pending["restored_sav_size"]}
        # The base is no longer our restore (something else
        # intervened) — fall through: a fresh crash is
        # evaluated on its own terms below, and the stale
        # pending record simply never matches again.
    if not fresh_evidence:
        return None
    signature = crash_signature(loaded_save, ctx.save_dir,
                                row["tick"])
    if signature == continuity.last_handled_crash_signature:
        return None
    already_counted = state.pending_event_id is not None
    if pending is not None and pending["signature"] == signature:
        if now - pending["last_attempt_at"] < fr.RETRY_BACKOFF_S:
            _log(f"crash {signature}: restore failed recently; "
                 f"backing off")
            return None
        already_counted = already_counted or bool(
            pending["counted"])
    backup = newest_intact_backup(ctx.save_dir, ctx.save,
                                  ctx.denied_saves)
    return {"signature": signature, "backup": backup,
            "base_state": base_state,
            "last_live_tick": row["tick"],
            "last_live_at": row["at"], "unit_state": unit,
            "already_counted": already_counted,
            "restored_already": False,
            "restored_sav_mtime_ns": None,
            "restored_sav_size": None}


def handle_crash(ctx: WatchContext, state: fr.ResurrectionState,
                 continuity: Continuity,
                 crash: dict[str, Any]
                 ) -> tuple[fr.ResurrectionState, Continuity]:
    """Handle one detected DF-death crash. Returns the new
    (resurrection state, continuity); the caller saves both.

    Order (the proven manual pattern, automated): journal the
    intent, preserve crash evidence, restore the base folder
    from the newest dated backup, ``reset-failed`` the unit,
    restart it, restart the daemon unit explicitly (VG-10b —
    it does not auto-start on a df-main restart), then verify
    the recovery INCLUDING the post-restore guards (paused;
    drink floor) before resuming the loop. A guard failure
    leaves the fort paused and the crash handled (no retry —
    the same backup would fail the same guard); any other
    failure records a pending crash for a retry after the
    backoff, without counting again."""
    now = ctx.now()
    signature = crash["signature"]
    handled = replace(
        continuity, last_handled_crash_signature=signature,
        last_handled_crash_at=now, pending_crash=None)
    if crash["backup"] is None:
        # No backup to restore from: nothing to count and no
        # guard to trip — log loudly once, mark handled, and
        # let a human pick a save. (Checked before decide_crash
        # so a backup-less crash never spends a resurrection or
        # trips the guard.)
        _log(f"CRASH-NO-BACKUP save={state.save} unit="
             f"{crash['unit_state']} base={crash['base_state']} "
             f"last_live_tick={crash['last_live_tick']}: DF died "
             f"with the daemon and there is NO dated backup to "
             f"restore from — NOT restarting; a human must pick a "
             f"save. No resurrection counted.")
        fr.append_journal_event(
            ctx.journal_db, fr.JOURNAL_FAILED,
            f"fort_resurrection_failed: save {state.save} crashed "
            f"(DF-death, {signature}) but no dated backup with "
            f"world.sav exists; NOT restarting; a human must "
            f"pick a save")
        return state, handled
    action, kind, detail, new_state = decide_crash(
        state, signature, crash["already_counted"], now)
    if action == "skip_escalated":
        _log(f"crash {signature}: crash-loop escalation already "
             f"tripped for {state.save}; no restart")
        return new_state, handled
    if action == "escalate":
        _log(f"crash {signature}: CRASH-LOOP ESCALATION for "
             f"{state.save} — no restart")
        if fr.append_journal_event(ctx.journal_db, kind, detail) is None:
            _log("WARNING: could not write escalation event to "
                 "journal.db; the escalation still holds in the "
                 "state file")
        return new_state, handled
    if action == "skip_guarded":
        _log(f"crash {signature}: guard already tripped for "
             f"{state.save}; no restart")
        return new_state, handled
    if action == "guard_trip":
        _log(f"crash {signature}: GUARD TRIPPED for {state.save} "
             f"— no restart")
        if fr.append_journal_event(ctx.journal_db, kind, detail) is None:
            _log("WARNING: could not write guard event to "
                 "journal.db; the guard still holds in the state "
                 "file")
        return new_state, handled
    # action == "restart"
    backup = crash["backup"]
    # H6: record the chosen backup's world.sav size in the
    # resurrection journal event, so a bad pick is diagnosable
    # after the fact. A retry already knows it (Branch A records
    # the restored size); otherwise stat the backup now — the
    # size is of the file that is about to be restored.
    backup_size = crash.get("restored_sav_size")
    if not backup_size:
        backup_size = backup_sav_size(ctx.save_dir, backup)
    if backup_size is not None:
        detail = (f"{detail}; backup {backup} world.sav "
                  f"{backup_size} bytes")
    if crash["restored_already"]:
        # The restore already landed on an earlier attempt;
        # only the restart/recovery failed. Restart alone —
        # re-restoring would needlessly rewind the base.
        _log(f"crash {signature}: {detail}; base already "
             f"restored from backup {backup}, restarting only")
        restored = backup
        restored_stat = (crash["restored_sav_mtime_ns"],
                         crash["restored_sav_size"])
    else:
        _log(f"crash {signature}: {detail}; restoring from "
             f"backup {backup}")
        restored = None
        restored_stat = (None, None)
    if fr.append_journal_event(ctx.journal_db, kind, detail) is None:
        _log("WARNING: could not write resurrection event to "
             "journal.db; continuing with the restore")
    copied = preserve_crash_evidence(ctx.df_dir, ctx.harness_root)
    if copied:
        _log(f"crash {signature}: crash evidence preserved "
             f"({', '.join(copied)})")
    if not crash["restored_already"]:
        restored, error = restore_base_from_newest_backup(
            ctx.save_dir, ctx.save, now=now,
            denied=ctx.denied_saves,
            allow_loadable_base=(
                effective_save(ctx) != ctx.save))
        if restored is None:
            _log(f"crash {signature}: RESTORE FAILED ({error}); "
                 f"will retry after the "
                 f"{fr.RETRY_BACKOFF_S:.0f}s backoff")
            fr.append_journal_event(
                ctx.journal_db, fr.JOURNAL_FAILED,
                f"resurrection of save {state.save} after DF-death "
                f"crash {signature}: restore from backup failed "
                f"({error}); retrying after backoff, count stays "
                f"{new_state.resurrections}/{fr.MAX_RESURRECTIONS}")
            return new_state, replace(
                continuity,
                pending_crash={"signature": signature,
                               "first_seen_at": now,
                               "last_attempt_at": now,
                               "counted": True,
                               "restored_backup": None,
                               "restored_sav_mtime_ns": None,
                               "restored_sav_size": None})
        _log(f"crash {signature}: restored base {ctx.save} from "
             f"backup {restored}")
        try:
            sav_stat = (Path(ctx.save_dir) / ctx.save
                        / "world.sav").stat()
            restored_stat = (sav_stat.st_mtime_ns, sav_stat.st_size)
        except OSError:
            restored_stat = (None, None)
    # From here on the restore has landed (this attempt or an
    # earlier one): a failure is a pending resurrection whose
    # retry restarts only, identified by the restored save's
    # stat (see detect_crash branch A).
    # The supervisor loads the pointer, not the base pin:
    # aim it at the restored base before restarting.
    write_restored_pointer(ctx, restored)
    pending = replace(
        continuity,
        pending_crash={"signature": signature,
                       "first_seen_at": now,
                       "last_attempt_at": now,
                       "counted": True,
                       "restored_backup": restored,
                       "restored_sav_mtime_ns": restored_stat[0],
                       "restored_sav_size": restored_stat[1]})
    if not ctx.unit_resetter(ctx.df_unit):
        _log(f"crash {signature}: reset-failed {ctx.df_unit} "
             f"failed; attempting the restart anyway")
    if not ctx.restarter(ctx.df_unit):
        _log(f"crash {signature}: restart of {ctx.df_unit} "
             f"failed; will retry after the "
             f"{fr.RETRY_BACKOFF_S:.0f}s backoff")
        fr.append_journal_event(
            ctx.journal_db, fr.JOURNAL_FAILED,
            f"resurrection of save {state.save} after DF-death "
            f"crash {signature}: systemctl restart "
            f"{ctx.df_unit} failed; retrying after backoff, "
            f"count stays {new_state.resurrections}/"
            f"{fr.MAX_RESURRECTIONS}")
        return new_state, pending
    # VG-10b: the daemon does NOT auto-start when df-main
    # restarts (proven live 2026-11-29: df-main up 23:32:58
    # UTC, the daemon only at 23:33:26 via a manual start),
    # despite the comment in urist-daemon.service claiming
    # otherwise. Restart it explicitly — restart, not start,
    # so this is idempotent whether it is down or
    # stale-running — BEFORE waiting on daemon health, or
    # gate 1 times out and the recovery fails. A failure here
    # is retryable like any other recovery failure: the
    # pending crash stays, and Branch A retries it once the
    # backoff elapses (df-main active, daemon down). The
    # game_over path restarts the daemon the same way: a
    # df-main restart stops it via Requires= either way.
    if not ctx.restarter(ctx.daemon_unit):
        _log(f"crash {signature}: restart of {ctx.daemon_unit} "
             f"failed; will retry after the "
             f"{fr.RETRY_BACKOFF_S:.0f}s backoff")
        fr.append_journal_event(
            ctx.journal_db, fr.JOURNAL_FAILED,
            f"resurrection of save {state.save} after DF-death "
            f"crash {signature}: systemctl restart "
            f"{ctx.daemon_unit} failed; retrying after backoff, "
            f"count stays {new_state.resurrections}/"
            f"{fr.MAX_RESURRECTIONS}")
        return new_state, pending
    ok, stage = recover_after_restart(ctx, post_restore_guards=True)
    if not ok:
        if stage == "post_restore_guard":
            # The restore+reload worked but the loaded save
            # fails the post-load guards (unpaused, or drink
            # below the floor): the same backup would fail the
            # same guard, so there is no retry — mark handled,
            # log loudly, leave the fort paused.
            _log(f"CRASH-GUARD-FAILED save={state.save} "
                 f"signature={signature} backup={restored}: "
                 f"post-restore guard failed; NOT retrying and "
                 f"NOT resuming the loop; the fort is left paused "
                 f"for a human to look at")
            fr.append_journal_event(
                ctx.journal_db, fr.JOURNAL_FAILED,
                f"resurrection of save {state.save} after "
                f"DF-death crash {signature}: restored from "
                f"backup {restored} but the post-restore guard "
                f"failed; NOT retrying (the same backup would "
                f"fail the same guard); the fort is left paused")
            return new_state, handled
        _log(f"crash {signature}: recovery failed at stage "
             f"{stage!r} after restarting {ctx.df_unit}; will "
             f"retry after the backoff")
        fr.append_journal_event(
            ctx.journal_db, fr.JOURNAL_FAILED,
            f"resurrection of save {state.save} after DF-death "
            f"crash {signature}: restart issued but recovery "
            f"failed at stage {stage}; retrying after backoff, "
            f"count stays {new_state.resurrections}/"
            f"{fr.MAX_RESURRECTIONS}")
        return new_state, pending
    _log(f"RESURRECTED-OK-CRASH save={state.save} "
         f"count={new_state.resurrections}/{fr.MAX_RESURRECTIONS} "
         f"crash={signature} backup={restored}"
         + (f" world.sav {restored_stat[1]} bytes"
            if restored_stat[1] is not None else ""))
    # A pending game_over event for the same fall (the blind
    # reload already counted it) is now handled via the crash
    # path: advance past it so the game_over path does not
    # retry a fall that is already resurrected.
    success_state = replace(
        new_state,
        last_handled_event_id=(
            state.pending_event_id
            if state.pending_event_id is not None
            else new_state.last_handled_event_id),
        pending_event_id=None,
        last_resurrected_at=ctx.now())
    return success_state, handled


def _stale_evidence(ctx: WatchContext,
                    event: dict[str, Any]
                    ) -> Optional[dict[str, Any]]:
    """Proof this ``game_over`` is stale — the fort lived again
    after it — or None. Journal evidence first
    (``fr.live_evidence_after_game_over``: later decisions,
    ticked rows, a later fall); then the watcher's own
    continuity record, whose last live fort may postdate the
    fall even if the journal was rotated/truncated since.
    Continuity counts only past the same grace/different-tick
    rule as journal rows, so a last-live observation from the
    fall's own shutdown cannot cancel a fresh fall. A corrupt
    continuity file is no evidence (the crash poll reports it
    loudly); a malformed journal raises, and the caller
    retries next poll rather than acting blind."""
    evidence = fr.live_evidence_after_game_over(
        ctx.journal_db, event["id"], event["at"], event["tick"])
    if evidence is not None:
        return evidence
    continuity, _error = Continuity.load(
        continuity_path(ctx.state_dir, ctx.save), ctx.save)
    if continuity.last_live_at is None \
            or not math.isfinite(continuity.last_live_at):
        return None
    if continuity.last_live_at <= event["at"]:
        return None
    if continuity.last_live_at < event["at"] \
            + fr.STALE_EVIDENCE_GRACE_S \
            and continuity.last_live_tick in (None,
                                              event["tick"]):
        return None
    return {"source": "continuity", "id": None,
            "at": continuity.last_live_at,
            "tick": continuity.last_live_tick, "kind": None}


def poll_once(ctx: WatchContext) -> fr.ResurrectionState:
    """One poll cycle. Returns the (saved) state."""
    refresh_lineage_anchor(ctx)
    path = fr.state_path(ctx.state_dir, ctx.save)
    existed = path.exists()
    state, error = fr.ResurrectionState.load(path, ctx.save)
    if error is not None:
        # An unreadable state file: baseline past falls as
        # handled. Its resurrection count is unknown, so acting
        # on a fall from it could bypass the N=3 guard — and a
        # corrupt file must not resurrect the whole past either
        # (that would spend up to 3 resurrections on falls that
        # predate the watcher, then trip the guard). A MISSING
        # file is different (below): a fresh watcher judges each
        # fall on its evidence.
        _log(f"state file {path}: {error}; baselining past falls")
        baseline = fr.max_game_over_id(ctx.journal_db)
        state = fr.ResurrectionState(
            save=ctx.save, last_handled_event_id=baseline)
        state.save_to(path)
        _log(f"baselined last_handled_event_id={baseline} (past "
             f"game_over events ignored)")
        return state
    if not existed:
        _log("first start (no resurrection state file): stale "
             "falls seed the handled watermark; a fall with no "
             "later live evidence resurrects")
    if fr.should_skip_poll(ctx.reload_request):
        _log("reload-request file present (eval-directed restart in "
             "flight); skipping this poll")
        return state
    try:
        events = fr.find_unhandled_game_over_events(
            ctx.journal_db, state.last_handled_event_id or 0)
    except Exception as exc:  # noqa: BLE001 - retry next poll
        _log(f"cannot read journal.db ({exc}); retrying next poll")
        return state
    for event in events:
        try:
            evidence = _stale_evidence(ctx, event)
        except Exception as exc:  # noqa: BLE001 - retry next poll
            _log(f"game_over {event['id']}: cannot check for "
                 f"later live evidence ({exc}); retrying next "
                 f"poll, NOT restarting blind")
            return state
        if evidence is not None:
            # The fort lived again after this fall (resurrected
            # by hand, by an earlier watcher whose state file
            # never reached here, or by a restart this watcher
            # timed out on): mark it handled, clear a pending
            # retry for it, count nothing, restart nothing.
            # Checked before the retry backoff so a pending
            # retry against a recovered fort dies at once, not
            # after 30 min.
            detail = (
                f"fort_game_over_stale: save {state.save} "
                f"game_over event {event['id']} is stale — the "
                f"fort lived again after it ({evidence['source']} "
                f"at {evidence['at']:.0f}, tick "
                f"{evidence['tick']}); marking handled, NOT "
                f"restarting, count stays "
                f"{state.resurrections}/{fr.MAX_RESURRECTIONS}")
            _log(f"game_over {event['id']}: STALE — {detail}")
            if fr.append_journal_event(
                    ctx.journal_db, fr.JOURNAL_STALE,
                    detail) is None:
                _log("WARNING: could not write stale-fall event "
                     "to journal.db; the state file still "
                     "advances past it")
            state = replace(
                state,
                last_handled_event_id=max(
                    state.last_handled_event_id or 0, event["id"]),
                pending_event_id=(
                    None if state.pending_event_id == event["id"]
                    else state.pending_event_id))
            state.save_to(path)
            continue
        if (state.pending_event_id == event["id"]
                and state.last_restart_attempt_at is not None
                and ctx.now() - state.last_restart_attempt_at
                < fr.RETRY_BACKOFF_S):
            _log(f"game_over {event['id']}: restart failed recently; "
                 f"backing off")
            continue
        state = handle_event(ctx, state, event)
        state.save_to(path)
    if not existed and not events:
        # Persist the fresh state so first-start semantics run
        # once, even when the journal held no fall to judge.
        state.save_to(path)
    if ctx.crash_configured:
        state = _poll_crash(ctx, state, path)
    return state


def _poll_crash(ctx: WatchContext, state: fr.ResurrectionState,
                state_path: Path) -> fr.ResurrectionState:
    """The VG-10 crash half of a poll: refresh the continuity
    record, evaluate the DF-death trigger, and handle a crash.
    Any failure here leaves the (game_over) state as-is and
    retries next poll — a crash-check failure must never lose a
    game_over resurrection. The continuity file is saved when
    it changed; the resurrection state is saved after a crash
    is handled."""
    cpath = continuity_path(ctx.state_dir, ctx.save)
    continuity, error = Continuity.load(cpath, ctx.save)
    if error is not None:
        _log(f"continuity file {cpath}: {error}; starting fresh "
             f"(no last live fort until one is observed)")
    updated = _update_continuity_observations(ctx, continuity)
    if updated.to_dict() != continuity.to_dict():
        continuity = updated
        continuity.save_to(cpath)
    try:
        crash = detect_crash(ctx, state, continuity)
    except Exception as exc:  # noqa: BLE001 - retry next poll
        _log(f"cannot evaluate crash trigger ({exc}); retrying "
             f"next poll")
        return state
    if crash is None:
        return state
    new_state, new_continuity = handle_crash(ctx, state, continuity,
                                             crash)
    new_state.save_to(state_path)
    if new_continuity.to_dict() != continuity.to_dict():
        new_continuity.save_to(cpath)
    return new_state


def run_loop(ctx: WatchContext, once: bool = False) -> int:
    """Poll forever (or once with --once). Takes an exclusive
    flock on the state-dir lock file so two watchers can never
    double-restart the same fall."""
    ctx.state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = ctx.state_dir / "fort-resurrection.lock"
    try:
        lock_fh = open(lock_path, "w", encoding="utf-8")
    except OSError as exc:
        _log(f"cannot open lock file {lock_path}: {exc}")
        return 2
    try:
        fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _log("another fort_watch is already running; exiting")
        return 2
    crash_note = (f"crash_trigger=on (df_dir={ctx.df_dir})"
                  if ctx.crash_configured else
                  "crash_trigger=off (no df-dir configured)")
    _log(f"watching save={ctx.save} journal={ctx.journal_db} "
         f"unit={ctx.df_unit} interval={ctx.poll_interval:.0f}s "
         f"{crash_note}")
    if ctx.denied_saves:
        _log(f"denylist: {len(ctx.denied_saves)} denied backup(s): "
             f"{', '.join(sorted(ctx.denied_saves))}")
    else:
        _log("denylist: empty (no dead-saves.txt entries)")
    try:
        while True:
            try:
                poll_once(ctx)
            except Exception as exc:  # noqa: BLE001 - never die on a poll
                _log(f"poll failed: {exc}")
            if once:
                return 0
            ctx.sleep(ctx.poll_interval)
    finally:
        try:
            fcntl.flock(lock_fh, fcntl.LOCK_UN)
        except OSError:
            pass
        lock_fh.close()
    return 0


def cmd_reset(ctx: WatchContext) -> int:
    """Deliberate coordinator reset of the count/guard."""
    refresh_lineage_anchor(ctx)
    path = fr.state_path(ctx.state_dir, ctx.save)
    state, error = fr.ResurrectionState.load(path, ctx.save)
    if error is not None:
        _log(f"state file {path}: {error}; resetting from fresh")
    new_state = fr.reset_state(state)
    new_state.save_to(path)
    detail = (f"fort_resurrection_reset: save {ctx.save} resurrection "
              f"count reset from {state.resurrections}/"
              f"{fr.MAX_RESURRECTIONS} (guard was "
              f"{'tripped' if state.guard_tripped else 'clear'}); "
              f"the fort may be resurrected again")
    if fr.append_journal_event(ctx.journal_db, fr.JOURNAL_RESET,
                               detail) is None:
        _log("WARNING: could not write reset event to journal.db")
    _log(detail)
    return 0


def cmd_status(ctx: WatchContext) -> int:
    """Print state + unhandled falls as JSON."""
    refresh_lineage_anchor(ctx)
    path = fr.state_path(ctx.state_dir, ctx.save)
    state, error = fr.ResurrectionState.load(path, ctx.save)
    stale: list[dict[str, Any]] = []
    try:
        unhandled = []
        for event in fr.find_unhandled_game_over_events(
                ctx.journal_db, state.last_handled_event_id or 0):
            # A stale fall is not actionable: report it apart
            # from the falls a poll would actually resurrect,
            # with the evidence that condemns it.
            evidence = _stale_evidence(ctx, event)
            if evidence is None:
                unhandled.append(event)
            else:
                stale.append({**event, "evidence": evidence})
    except Exception as exc:  # noqa: BLE001 - status is read-only
        unhandled = []
        stale = []
        journal_error = f"cannot read journal.db: {exc}"
        error = f"{error}; {journal_error}" if error else journal_error
    out = {"state": state.to_dict(),
           "state_error": error,
           "unhandled_game_over": unhandled,
           "stale_game_over": stale,
           "max_resurrections": fr.MAX_RESURRECTIONS}
    if ctx.crash_configured:
        # Best-effort crash-trigger inputs (never raise: status
        # is read-only). A missing/corrupt continuity reads as
        # a fresh record with its error noted.
        cpath = continuity_path(ctx.state_dir, ctx.save)
        continuity, cerror = Continuity.load(cpath, ctx.save)
        crash_info: dict[str, Any] = {
            "continuity": continuity.to_dict(),
            "continuity_error": cerror,
        }
        try:
            crash_info["base_save_state"] = base_save_state(
                ctx.save_dir, ctx.save)
        except Exception as exc:  # noqa: BLE001 - read-only
            crash_info["base_save_state"] = None
            crash_info["base_save_state_error"] = str(exc)
        try:
            crash_info["newest_backup"] = newest_intact_backup(
                ctx.save_dir, ctx.save, ctx.denied_saves, log=False)
        except Exception as exc:  # noqa: BLE001 - read-only
            crash_info["newest_backup"] = None
            crash_info["newest_backup_error"] = str(exc)
        try:
            # The presence-only newest, for contrast: when it
            # differs from newest_backup, a denylisted or torn
            # backup was skipped (see the journal for why).
            crash_info["newest_dated"] = newest_dated_backup(
                ctx.save_dir, ctx.save)
        except Exception as exc:  # noqa: BLE001 - read-only
            crash_info["newest_dated"] = None
            crash_info["newest_dated_error"] = str(exc)
        # H5: what the denylist holds (a denied newest is why
        # newest_backup may be older than the newest dated
        # folder, or None).
        crash_info["denied_saves"] = sorted(ctx.denied_saves)
        try:
            unit = ctx.unit_state(ctx.df_unit)
            crash_info["df_unit_state"] = unit if isinstance(
                unit, str) else None
        except Exception:  # noqa: BLE001 - read-only
            crash_info["df_unit_state"] = None
        try:
            daemon = ctx.unit_state(ctx.daemon_unit)
            crash_info["daemon_unit_state"] = daemon if isinstance(
                daemon, str) else None
        except Exception:  # noqa: BLE001 - read-only
            crash_info["daemon_unit_state"] = None
        out["crash"] = crash_info
    print(json.dumps(out, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    """The fort_watch CLI parser (extracted so tests can prove
    the systemd unit's ExecStart line parses — the LP-19 unit
    shipped `run --save ...`, which argparse rejects because
    --save is a global option that must precede the subcommand,
    and the watcher crash-looped until a coordinator caught it
    live on 2026-11-29)."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--state-dir", default=None,
                    help="daemon state dir (default: "
                         "~/.config/df-agent-harness)")
    ap.add_argument("--save", default=None,
                    help="base/lineage save to watch, pinned "
                         "(default: derive from the live-save "
                         "pointer in --state-dir and follow it; "
                         "a hardcoded pin goes stale when the "
                         "fort changes)")
    ap.add_argument("--df-unit", default=fr.DEFAULT_DF_UNIT,
                    help="supervisor unit to restart")
    ap.add_argument("--daemon-unit", default=DEFAULT_DAEMON_UNIT,
                    help="daemon unit the crash path restarts after "
                         "the DF unit (it does not auto-start on a "
                         "DF restart)")
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL,
                    help="daemon HTTP base URL")
    ap.add_argument("--journal-db", default=None,
                    help="journal.db path (default: <state-dir>/"
                         "journal.db)")
    ap.add_argument("--reload-request", default=None,
                    help="requested-reload file (default: "
                         "~/.config/df-agent-harness/reload-request)")
    ap.add_argument("--df-dir", default=None,
                    help="DF install dir (default: the repo's "
                         "third_party/df_47_05); enables the "
                         "VG-10 DF-death crash trigger")
    ap.add_argument("--save-dir", default=None,
                    help="save dir (default: <df-dir>/data/save)")
    ap.add_argument("--user", action="store_true",
                    help="use systemctl --user for the DF/daemon "
                         "units (H4: the S1 stack on Mikey's "
                         "machine runs as user units, not system "
                         "units)")
    ap.add_argument("--dead-saves", default=None,
                    help="dead-end denylist file (H5; default: "
                         "<state-dir>/dead-saves.txt, one "
                         "dated-backup folder name per line, "
                         "human-edited only)")
    sub = ap.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run", help="poll for falls and resurrect")
    run_p.add_argument("--poll-interval", type=float,
                       default=fr.POLL_INTERVAL_S)
    run_p.add_argument("--once", action="store_true",
                       help="one poll cycle, then exit")
    sub.add_parser("reset", help="deliberately reset the count/guard")
    sub.add_parser("status", help="print state + unhandled falls")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.save is not None:
        try:
            fr.validate_save_name(args.save)
        except ValueError as exc:
            ap.error(str(exc))
    state_dir = Path(args.state_dir) if args.state_dir \
        else default_state_dir()
    df_dir = Path(args.df_dir) if args.df_dir else default_df_dir()
    save_dir = (Path(args.save_dir) if args.save_dir else
                df_dir / "data" / "save")
    save = args.save
    if save is None:
        # No pin: the anchor comes from the live-save
        # pointer's lineage. No pointer = no fort chosen
        # yet; refuse loudly (systemd retries) rather than
        # watch a hardcoded retired fort.
        try:
            pointer = sp.read_pointer(
                state_dir / sp.POINTER_FILENAME)
            if pointer is None:
                _log("no --save and no live-save pointer at "
                     f"{state_dir / sp.POINTER_FILENAME}; "
                     "refusing to guess the fort — set it "
                     "with install-supervisor.sh --save "
                     "<folder>")
                return 2
            save = sp.derive_lineage_anchor(
                save_dir, pointer["save"])
        except sp.SavePointerError as exc:
            _log(f"cannot derive lineage anchor: {exc}; "
                 "pass --save explicitly to disambiguate")
            return 2
        _log(f"lineage anchor derived from live-save "
             f"pointer: {save} (pointer save "
             f"{pointer['save']})")
    dead_path = (Path(args.dead_saves) if args.dead_saves
                 else state_dir / DEAD_SAVES_FILENAME)
    ctx = WatchContext(
        state_dir=state_dir,
        save=save,
        save_pinned=args.save is not None,
        df_unit=args.df_unit,
        daemon_unit=args.daemon_unit,
        base_url=args.base_url,
        poll_interval=getattr(args, "poll_interval", fr.POLL_INTERVAL_S),
        reload_request=(Path(args.reload_request)
                        if args.reload_request else DEFAULT_RELOAD_REQUEST),
        journal_db=(Path(args.journal_db) if args.journal_db else None),
        token=_read_token(state_dir),
        df_dir=df_dir,
        save_dir=save_dir,
        systemctl_user=args.user,
        denied_saves=frozenset(read_dead_saves(dead_path)),
    )
    if args.command == "run":
        return run_loop(ctx, once=args.once)
    if args.command == "reset":
        return cmd_reset(ctx)
    return cmd_status(ctx)


if __name__ == "__main__":
    raise SystemExit(main())
