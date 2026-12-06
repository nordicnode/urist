"""Driver-side quicksave verification: disk + journal.db, never the
status field.

The daemon's quicksave status endpoint lies: the year-tier pilot
saw it return 200 / ``done`` / error None while journal.db held
``QUICKSAVE FAILED: save dir unknown`` and no save had landed
(SCOPE.md §4). So the driver verifies each quicksave itself, from
the two sources that cannot lie:

- the disk: ``world.sav`` mtime + the dated backup set under the
  scratch save root (the daemon's ``_quicksave_if_due`` watches
  the same signals);
- ``journal.db``: the ``daemon_events`` rows the daemon wrote
  about this quicksave since it was requested (failure, skip,
  overwrite, blocked).

The quicksave itself is still the daemon's
(``POST /v1/control/quicksave``); this module only judges whether
it landed. Every function is pure over paths + snapshots except
``wait_for_save_signal`` (which sleeps) and the journal reader
(read-only sqlite); all of them degrade to "unknown", never to a
guessed verdict, when a read fails.
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

#: DF truncates the autobackup stem to this many characters (see
#: daemon.BACKUP_STEM_MAX_LEN, reload_fort, fort_watch — keep the
#: four in sync). A save folder longer than this backs up under
#: its first 20 chars, not its full name.
BACKUP_STEM_MAX_LEN = 20

#: Journal kinds that can carry a quicksave outcome. The daemon
#: journals failures as ``daemon_error`` (``QUICKSAVE FAILED`` /
#: ``INCOMPLETE`` / ``OVERWROTE`` / ``no new ... backup
#: appeared``), same-date skips as ``quicksave_skipped``, and
#: blocked attempts as ``quicksave_blocked``. A successful save
#: journals nothing — the disk IS the success signal.
QUICKSAVE_JOURNAL_KINDS = (
    "daemon_error",
    "quicksave_skipped",
    "quicksave_blocked",
)

#: How long the disk poll waits for a save signal (daemon poll
#: 150 s + grace, so a live save is never cut off early), and the
#: poll step. A save that is still writing when the poll expires
#: reads ``failed`` with the journal cause — the backup may still
#: land after, and the next quicksave's before-snapshot will see
#: it.
SAVE_POLL_TIMEOUT_S = 180.0
SAVE_POLL_STEP_S = 5.0


def backup_stems(save_dir: str) -> tuple[str, ...]:
    """Stems DF may write a dated backup under for ``save_dir``:
    the full name, plus its first 20 chars when longer (DF
    truncates the stem). Same rule as daemon._backup_stems,
    reload_fort._backup_stems, fort_watch._backup_stems."""
    if len(save_dir) > BACKUP_STEM_MAX_LEN:
        return (save_dir, save_dir[:BACKUP_STEM_MAX_LEN])
    return (save_dir,)


def backup_sav_mtime(backup_dir: Path) -> Optional[float]:
    """``world.sav`` mtime of a dated backup dir, or None when it
    has no world.sav (a partial backup) or is unreadable. Never
    raises."""
    try:
        path = backup_dir / "world.sav"
        return path.stat().st_mtime if path.exists() else None
    except OSError:
        return None


def snapshot_save_state(save_root: Path,
                        save_dir: str) -> dict[str, Any]:
    """``(world.sav mtime, dated backup dir names + their
    world.sav mtimes)`` for the loaded region, from disk only.
    ``world_sav_mtime`` is None when world.sav is absent or the
    save root is unreadable — an unknown snapshot, never a
    guessed one."""
    stems = backup_stems(save_dir)
    try:
        save_path = save_root / save_dir / "world.sav"
        mtime = (save_path.stat().st_mtime
                 if save_path.exists() else None)
        backups: dict[str, Optional[float]] = {}
        for entry in save_root.iterdir():
            if not entry.is_dir():
                continue
            if not any(entry.name.startswith(s) for s in stems):
                continue
            if entry.name == save_dir:
                continue
            backups[entry.name] = backup_sav_mtime(entry)
        return {"world_sav_mtime": mtime, "backups": backups}
    except OSError:
        return {"world_sav_mtime": None, "backups": {}}


def read_save_dir_from_state_dir(state_dir: Path) -> Optional[str]:
    """The loaded save-dir name from the daemon-written
    ``fort-identity.json`` in the state dir (``{"fort": name}``),
    or None when the file is missing, corrupt, or holds no usable
    name. Same shape as the daemon's ``_read_fort_identity``;
    kept local so the driver never imports the daemon. Best
    effort — a bad file is "unknown", never a dead run."""
    try:
        data = json.loads((state_dir / "fort-identity.json")
                          .read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    name = data.get("fort")
    return name if isinstance(name, str) and name else None


def read_df_dir_from_state_dir(state_dir: Path) -> Optional[str]:
    """The daemon's ``df_dir`` from ``config.json`` in the state
    dir (written by bringup.py), or None when the file is
    missing, corrupt, or holds no usable value. An empty string
    is NOT usable: the pilot's root cause was ``"df_dir": ""``
    defaulting to a nonexistent worktree path, so "" reads as
    unknown here and the quicksave is logged ``unverified``
    rather than verified against the wrong tree."""
    try:
        data = json.loads((state_dir / "config.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    name = data.get("df_dir")
    return name if isinstance(name, str) and name else None


def read_quicksave_journal_rows(
        journal_db: Path, since_wall: float) -> list[dict[str, Any]]:
    """``daemon_events`` rows since ``since_wall`` (unix seconds)
    whose kind can carry a quicksave outcome, oldest first.
    Read-only sqlite (``mode=ro`` — never touches the live DB's
    write path). A missing file, missing table, or malformed row
    yields [] or skips that row: an unreadable journal is
    "unknown", never a guessed verdict. Rows are returned as
    ``{"id", "at", "kind", "detail"}`` with non-str details
    coerced to "" (the malformed-input rule: journal rows are
    untrusted input)."""
    rows: list[dict[str, Any]] = []
    if not journal_db.exists():
        return rows
    try:
        conn = sqlite3.connect(f"file:{journal_db}?mode=ro",
                                uri=True, timeout=5.0)
    except sqlite3.Error:
        return rows
    try:
        try:
            cur = conn.execute(
                "SELECT id, at, kind, detail FROM daemon_events "
                "WHERE at >= ? AND kind IN "
                "(?, ?, ?) ORDER BY id",
                (since_wall, *QUICKSAVE_JOURNAL_KINDS))
        except sqlite3.Error:
            return rows
        for row in cur.fetchall():
            if not isinstance(row, tuple) or len(row) != 4:
                continue
            _id, at, kind, detail = row
            if not isinstance(kind, str):
                continue
            rows.append({
                "id": _id,
                "at": at,
                "kind": kind,
                "detail": detail if isinstance(detail, str) else "",
            })
        return rows
    finally:
        conn.close()


def _journal_has_terminal_row(journal_db: Path,
                              since_wall: float) -> bool:
    """True when the journal already holds a terminal quicksave
    outcome since ``since_wall``: a skip, a block, or a
    QUICKSAVE daemon error. A skip is decided by the daemon
    before any disk write, so waiting out the disk poll for it
    burns the whole timeout (live 2026-12-06: a same-date skip
    took 180.1 s to report). A daemon_error about something
    else is not terminal — the save may still land."""
    for row in read_quicksave_journal_rows(journal_db, since_wall):
        kind = row.get("kind")
        if kind in ("quicksave_skipped", "quicksave_blocked"):
            return True
        if kind == "daemon_error" \
                and "QUICKSAVE" in (row.get("detail") or ""):
            return True
    return False


def wait_for_save_signal(save_root: Path, save_dir: str,
                         before: dict[str, Any],
                         timeout_s: float = SAVE_POLL_TIMEOUT_S,
                         step_s: float = SAVE_POLL_STEP_S,
                         journal_db: Path | None = None,
                         since_wall: float | None = None
                         ) -> tuple[dict[str, Any], bool]:
    """Poll the disk until a save signal appears (a new dated
    backup, or ``world.sav`` advancing past ``before``) or the
    timeout expires. Returns ``(after_snapshot, signal_seen)``.
    The poll is file-only: it never reads the quicksave status
    field. When ``journal_db``/``since_wall`` are given, a
    terminal journal row (skip, block, QUICKSAVE error) ends
    the wait at once — the daemon has already decided, and
    ``verify_quicksave`` classifies from that row. A save that
    lands after the timeout is still seen by the NEXT
    quicksave's before-snapshot."""
    before_mtime = before.get("world_sav_mtime")
    before_backups = set((before.get("backups") or {}).keys())
    deadline = time.monotonic() + timeout_s
    while True:
        after = snapshot_save_state(save_root, save_dir)
        after_mtime = after.get("world_sav_mtime")
        after_backups = set((after.get("backups") or {}).keys())
        new_backup = bool(after_backups - before_backups)
        advanced = (
            isinstance(after_mtime, float)
            and isinstance(before_mtime, float)
            and after_mtime > before_mtime)
        if new_backup or advanced:
            return after, True
        if journal_db is not None and since_wall is not None \
                and _journal_has_terminal_row(journal_db,
                                              since_wall):
            return after, False
        if time.monotonic() >= deadline:
            return after, False
        time.sleep(step_s)


def verify_quicksave(save_root: Path, save_dir: str,
                     journal_db: Path,
                     before: dict[str, Any],
                     after: dict[str, Any],
                     since_wall: float) -> dict[str, Any]:
    """Classify a quicksave from its before/after disk snapshots
    plus the journal rows since the request. The status field is
    never consulted — it is not even a parameter.

    Verdicts:
    - ``ok``: a new dated backup appeared AND world.sav advanced.
    - ``ok_sav_only``: world.sav advanced but no new backup (dated
      backups off, or the save landed on the base only). The base
      dir still holds the current state, so a reload recovers —
      but the row is loud: the dated restore point is missing.
    - ``skipped_already_saved``: the daemon journaled a
      same-date skip AND the named backup exists on disk with a
      world.sav — the existing backup IS the restore point.
    - ``failed``: neither disk signal; the journal rows name the
      cause when the daemon wrote one.
    - ``failed_overwrite``: a pre-existing dated backup's
      world.sav mtime changed (VG-44 tripwire): the restore
      point for that date is lost.
    - ``unverified``: the before-snapshot could not be read
      (unknown disk state) — never a guessed verdict.
    """
    journal = read_quicksave_journal_rows(journal_db, since_wall)
    journal_texts = [r["detail"] for r in journal]
    before_mtime = before.get("world_sav_mtime")
    after_mtime = after.get("world_sav_mtime")
    before_backups = before.get("backups") or {}
    after_backups = after.get("backups") or {}
    if not isinstance(before_mtime, float) \
            and before_mtime is not None:
        before_mtime = None
    if not isinstance(after_mtime, float) \
            and after_mtime is not None:
        after_mtime = None
    new_backups = sorted(set(after_backups) - set(before_backups))
    overwritten = sorted(
        name for name, mtime in before_backups.items()
        if name != save_dir
        and after_backups.get(name) is not None
        and after_backups.get(name) != mtime)
    sav_advanced = (
        isinstance(before_mtime, float)
        and isinstance(after_mtime, float)
        and after_mtime > before_mtime)
    result: dict[str, Any] = {
        "verdict": "unverified",
        "new_backup": new_backups[0] if new_backups else None,
        "new_backups": new_backups,
        "world_sav_advanced": sav_advanced,
        "overwritten_backups": overwritten,
        "journal": journal,
        "reason": "",
    }
    if before_mtime is None and not before_backups:
        result["reason"] = (
            "before-snapshot unreadable (world.sav absent and no "
            "backups listed) — disk state unknown, verdict "
            "unverified, never guessed")
        return result
    if overwritten:
        result["verdict"] = "failed_overwrite"
        result["reason"] = (
            "QUICKSAVE OVERWROTE existing dated backup(s) "
            f"{', '.join(overwritten)} — the backup's world.sav "
            "changed during the quicksave; the restore point for "
            "that date is lost")
        return result
    # Same-date skip (VG-44): the daemon refuses to fire when the
    # target dated backup already holds a complete save. The
    # backup IS the restore point, so a skip whose backup exists
    # on disk with a world.sav is a good outcome, not a failure.
    # The journal row names the backup; the disk check confirms
    # it is complete (a dir without world.sav is partial, and
    # the daemon would have saved over it instead of skipping).
    for detail in journal_texts:
        if "already exists" in detail and "skipped" in detail:
            for name in after_backups:
                if name in detail \
                        and after_backups.get(name) is not None:
                    result["verdict"] = "skipped_already_saved"
                    result["new_backup"] = name
                    result["reason"] = (
                        f"dated backup {name} already exists for "
                        "this in-game date; quicksave skipped — "
                        "the existing backup is the restore point")
                    return result
    if new_backups and sav_advanced:
        result["verdict"] = "ok"
        result["reason"] = (
            f"dated backup {new_backups[0]} landed and world.sav "
            "advanced")
        return result
    if sav_advanced:
        result["verdict"] = "ok_sav_only"
        result["reason"] = (
            "world.sav advanced but no new dated backup appeared "
            "— dated backups may be off (AUTOBACKUP:NO); the "
            "base dir holds the current state, but there is no "
            "dated restore point for this save")
        return result
    if new_backups:
        # A new backup dir appeared without world.sav advancing:
        # the backup landed (its own world.sav is the state), so
        # recovery still has a restore point — but the base not
        # advancing is unexpected, so it reads as ok with the
        # anomaly named, not as a silent ok.
        result["verdict"] = "ok"
        result["reason"] = (
            f"dated backup {new_backups[0]} landed but world.sav "
            "did not advance — restore point exists; base mtime "
            "anomaly noted")
        return result
    cause = ""
    for row in journal:
        detail = row["detail"]
        if "QUICKSAVE FAILED" in detail \
                or "QUICKSAVE INCOMPLETE" in detail \
                or "quicksave" in detail.lower():
            cause = detail
            break
    result["verdict"] = "failed"
    result["reason"] = (
        "no new dated backup appeared and world.sav did not "
        f"advance; journal cause: {cause or 'none recorded'}")
    return result
