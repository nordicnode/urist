"""Durable live-save pointer for the supervised stack.

The supervisor used to pin one save folder in
``systemd/urist-df-main.service`` (``gen2-region7-00332-01-15
--exact``). That pin goes stale the moment the fort is played
from a dated backup folder instead of the base folder: on
2026-12-11 the live fort was the dated backup
``gen2-region7-00332-0-00341-04-05`` while the unit still pinned
the 332 base, so installing the supervisor as-is would have
rolled the fort back ~9 in-game years against the journal.

The pin now follows a durable pointer file,
``<state-dir>/live-save.json``::

    {"save": "<folder>", "source": "<who wrote it>",
     "date": [year, month, day] | null, "updated_at": <epoch>}

Writers (each names the folder that holds the newest saved
state it just verified):

- the daemon, after a verified quicksave (the new dated
  backup, or the loaded folder when only ``world.sav``
  advanced);
- fort_watch, after restoring the base folder from a dated
  backup (the base folder, with the backup's date as the
  content date);
- ``install-supervisor.sh --save <folder>`` (a deliberate
  operator choice; ``source="manual-install"``);
- run_df itself, when it resolves a missing/stale pointer to
  a newer dated backup, so the next restart is deterministic.

Lineage anchor (2026-12-14): the base folder a fort's dated
backups belong to is DERIVED from the pointer save
(``derive_lineage_anchor``), never hardcoded in a unit or
script. The hardcoded anchor went stale exactly like the old
folder pin: the units/install script/pruner still named the
retired Mörulethad base ``gen2-region7-00332-01-15`` while the
live pointer lineage was ``gen2-region6-*``, so a crash
restore would have searched a lineage with no backups in it.
Derivation: a dated-backup pointer names its base by the
backup-stem rule (stem = base name, or its first 20 chars);
the unique on-disk base folder matching that stem is the
anchor. A base-folder pointer is its own anchor. Ambiguity
(two bases sharing a truncated stem) refuses unless an
explicitly pinned save disambiguates — never a guess.

Resolution (``resolve_live_save``, run by run_df before every
supervised reload, and by install-supervisor as a pre-flight):

1. Pointer present: the named folder must exist with a
   non-empty ``world.sav``. Missing/torn/malformed REFUSES
   (``SavePointerError``; run_df exits 2, which systemd's
   ``RestartPreventExitStatus=2`` turns into a loud unit
   failure). There is deliberately NO fallback to the stale
   unit pin — silently loading an older save is the defect
   this module exists to kill.
2. Pointer present but a NEWER intact dated backup of the
   same lineage exists on disk, and the journal proves the
   fort lived to/past that backup's date: the pointer merely
   lagged (crash between the backup landing and the pointer
   write, or play that never went through the daemon), so
   resolution advances to that backup. A deliberate
   ``manual-install`` pointer is exempt: an operator rollback
   is respected, loudly logged, never silently overridden.
3. Pointer missing (first install, pre-pointer state dir):
   with no pointer there is no lineage to derive, so
   resolution REFUSES unless the operator passes an explicit
   fallback save (bootstrap override, not shipped in any
   unit); with one, it advances to the newest intact dated
   backup of that lineage when newer than the fallback
   folder's own date, otherwise the fallback itself loads.
   The normal bootstrap is ``install-supervisor.sh --save``,
   which writes the pointer every consumer then derives
   from.
4. Journal check: ``journal.db``'s latest (year, year_tick)
   is read offline. It never refuses a load by itself — the
   journal is normally ahead of the last save (unsaved play
   is lost in a crash; that is expected) — but it gates the
   advance in (2)/(3) so a stray future-dated backup from
   another lineage/era cannot hijack the load, and a load
   that lands behind the journal is logged loudly, never
   silent. When the journal is missing/unreadable the advance
   still happens (the backup on disk is the newest saved
   state either way) and the log says the check was skipped.

Dated-backup naming reuses the established rule, not a new
one: ``<stem>-YYYYY-MM-DD`` where the stem is the save folder
name or its first 20 chars (DF truncates; S2's
``gen2-region7-00332-01-15`` backs up as
``gen2-region7-00332-0-YYYYY-MM-DD``). Same rule as
``reload_fort._backup_stems`` / ``fort_watch._backup_stems`` /
``daemon._backup_stems``; keep in sync. A contested stem (a
sibling save truncating to the same stem) is dropped, never
guessed — same rule as ``_usable_backup_stems`` there. The
dead-saves denylist (``<state-dir>/dead-saves.txt``, fort_watch
H5) and the 1 MB torn-save floor (H6) apply to advance
candidates.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Optional

#: Pointer filename inside the daemon state dir. Same
#: small-JSON-file precedent as fort-identity.json /
#: drain-offset.json.
POINTER_FILENAME = "live-save.json"

#: Sources that mark a deliberate operator choice. Resolution
#: respects these even when a newer backup exists (rollback).
MANUAL_SOURCES = frozenset({"manual-install"})

# Dated AUTOBACKUP folders: <stem>-YYYYY-MM-DD (same shape as
# reload_fort._DATE_RE / fort_watch._DATE_RE).
_DATE_RE = re.compile(r"^(.+)-(\d{5})-(\d{2})-(\d{2})$")
#: DF truncates the autobackup stem to 20 chars (see module
#: docstring). Same constant as reload_fort/fort_watch/daemon.
BACKUP_STEM_MAX_LEN = 20
#: Torn-save floor for advance candidates (fort_watch H6).
MIN_BACKUP_SAV_BYTES = 1_000_000
#: Ticks per in-game day / year (daemon._dated_backup_name).
TICKS_PER_DAY = 1200
TICKS_PER_YEAR = 403200

Date = tuple[int, int, int]


class SavePointerError(Exception):
    """Resolution refusal: loading anything would risk a
    silent rollback or a wrong save. run_df maps this to
    exit 2 (RestartPreventExitStatus)."""


def parse_save_date(name: object) -> Optional[Date]:
    """In-game date from a dated folder name, or None.

    ``gen2-region7-00332-0-00341-04-05`` -> ``(341, 4, 5)``;
    the base ``gen2-region7-00332-01-15`` -> ``(332, 1, 15)``
    (its name carries the embark date in the same shape).
    Non-strings and undated names return None, never a guess.
    """
    if not isinstance(name, str):
        return None
    m = _DATE_RE.match(name)
    if not m:
        return None
    year, month, day = (int(m.group(2)), int(m.group(3)),
                        int(m.group(4)))
    if year < 1 or not 1 <= month <= 12 or not 1 <= day <= 28:
        return None
    return (year, month, day)


def format_date(date: Optional[Date]) -> str:
    if date is None:
        return "unknown date"
    return f"{date[0]:05d}-{date[1]:02d}-{date[2]:02d}"


def validate_save_name(name: object) -> str:
    """A plain save-folder name, or raise SavePointerError.

    Rejects non-strings, empty, ``.``/``..``, separators and
    whitespace/control characters — a pointer is operator /
    daemon written, and anything else is corruption, not a
    save to go hunting for.
    """
    if not isinstance(name, str) or not name:
        raise SavePointerError(
            f"save name must be a non-empty string, got {name!r}")
    if name in (".", "..") or "/" in name or "\\" in name:
        raise SavePointerError(f"save name {name!r} is not a "
                               "plain folder name")
    if any(c.isspace() or ord(c) < 32 for c in name):
        raise SavePointerError(
            f"save name {name!r} contains whitespace/control")
    return name


def _coerce_date(value: object) -> Optional[Date]:
    """A ``[year, month, day]`` pointer field, or None when
    absent/malformed (a bad recorded date is unknown, never
    a guessed one; the folder name date is the backstop)."""
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    if any(isinstance(v, bool) or not isinstance(v, int)
           for v in value):
        return None
    year, month, day = value
    if year < 1 or not 1 <= month <= 12 or not 1 <= day <= 28:
        return None
    return (year, month, day)


def read_pointer(path: Path | str) -> Optional[dict]:
    """The pointer dict, None when the file is missing.

    A present-but-malformed pointer RAISES SavePointerError:
    corruption must refuse loudly, never fall back to a
    possibly-stale pin.
    """
    p = Path(path)
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise SavePointerError(
            f"cannot read save pointer {p}: {exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise SavePointerError(
            f"save pointer {p} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SavePointerError(
            f"save pointer {p} must hold a JSON object, got "
            f"{type(data).__name__}")
    save = validate_save_name(data.get("save"))
    source = data.get("source")
    return {
        "save": save,
        "source": source if isinstance(source, str) else "",
        "date": _coerce_date(data.get("date")),
    }


def write_pointer(path: Path | str, save: str, source: str,
                  date: Optional[Date] = None,
                  now: Optional[float] = None) -> dict:
    """Atomically write the pointer (temp + rename, same dir).

    ``date`` is the CONTENT date when it differs from the
    folder name's date (a base folder restored from a dated
    backup); None records the folder name's date. Raises
    SavePointerError on a bad name, OSError on a failed
    write — callers that must not die on this (daemon
    quicksave) catch and journal it.
    """
    save = validate_save_name(save)
    record = {
        "save": save,
        "source": source,
        "date": list(date or parse_save_date(save) or ()) or None,
        "updated_at": time.time() if now is None else now,
    }
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".tmp-{os.getpid()}")
    tmp.write_text(json.dumps(record) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return record


def journal_latest_date(journal_db: Path | str | None
                        ) -> Optional[Date]:
    """Latest in-game date the journal proves the fort reached.

    Reads ``decisions`` and ``daemon_events`` (year, tick)
    read-only; tick is the year_tick, so rows outside
    ``0 <= tick < TICKS_PER_YEAR`` are ignored (some
    daemon_events rows carry an absolute tick). Returns None
    when the DB is missing, unreadable, or holds no usable
    row — unknown, never a guess.
    """
    if journal_db is None or not Path(journal_db).exists():
        return None
    best: Optional[tuple[int, int]] = None
    try:
        conn = sqlite3.connect(
            f"file:{Path(journal_db)}?mode=ro", uri=True,
            timeout=10)
        try:
            for table in ("decisions", "daemon_events"):
                try:
                    row = conn.execute(
                        f"SELECT year, tick FROM {table} "
                        "WHERE year IS NOT NULL AND tick IS NOT "
                        "NULL AND tick >= 0 AND tick < ? "
                        "ORDER BY year DESC, tick DESC LIMIT 1",
                        (TICKS_PER_YEAR,)).fetchone()
                except sqlite3.Error:
                    continue
                if row is None:
                    continue
                year, tick = row
                if isinstance(year, bool) or not isinstance(
                        year, int) or year < 1:
                    continue
                if isinstance(tick, bool) or not isinstance(
                        tick, int):
                    continue
                if best is None or (year, tick) > best:
                    best = (year, tick)
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        return None
    if best is None:
        return None
    year, tick = best
    day_of_year = tick // TICKS_PER_DAY
    return (year, day_of_year // 28 + 1, day_of_year % 28 + 1)


def read_dead_saves(path: Path | str | None) -> frozenset[str]:
    """The H5 denylist: one folder name per line, ``#``
    comments and blanks ignored. Missing file = empty set."""
    if path is None:
        return frozenset()
    try:
        lines = Path(path).read_text(
            encoding="utf-8").splitlines()
    except OSError:
        return frozenset()
    return frozenset(
        line.strip() for line in lines
        if line.strip() and not line.strip().startswith("#"))


def _backup_stems(save: str) -> tuple[str, ...]:
    if len(save) > BACKUP_STEM_MAX_LEN:
        return (save, save[:BACKUP_STEM_MAX_LEN])
    return (save,)


def _usable_backup_stems(save: str,
                         folders: list[str]) -> frozenset[str]:
    """Stems no sibling save claims (same rule as
    reload_fort._usable_backup_stems; see module docstring)."""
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
                continue  # own dated backup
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


def _sav_size(save_dir: Path, folder: str) -> Optional[int]:
    try:
        return (save_dir / folder / "world.sav").stat().st_size
    except OSError:
        return None


#: Crash-evidence aside markers (fort_watch restore asides are
#: ``<save>-dead-<ts>``); an aside is never a lineage anchor.
_ASIDE_MARKERS = ("-dead", "-crash", "-damaged")


def derive_lineage_anchor(save_dir: Path | str, save: str,
                          pinned: str | None = None) -> str:
    """Base/lineage folder for ``save`` (usually the pointer
    save), derived from the folders on disk — see the module
    docstring. Returns ``save`` itself when it is a base
    folder, or when its base folder is gone (restoring into
    the loaded folder is then the only anchor left). Raises
    SavePointerError when two base folders share the
    truncated backup stem and ``pinned`` does not
    disambiguate: restoring/pruning the wrong lineage is
    worse than refusing."""
    save = validate_save_name(save)
    if pinned is not None:
        pinned = validate_save_name(pinned)
    m = _DATE_RE.match(save)
    date = parse_save_date(save)
    if m is None or date is None:
        return save
    stem = m.group(1)
    save_dir = Path(save_dir)
    try:
        folders = [e.name for e in save_dir.iterdir()
                   if e.is_dir()]
    except OSError:
        return save
    candidates: list[str] = []
    for folder in folders:
        if folder == save:
            continue
        if any(marker in folder for marker in _ASIDE_MARKERS):
            continue
        folder_date = parse_save_date(folder)
        if folder_date is None or folder_date > date:
            continue
        if stem == folder:
            pass  # full-name backup stem (base <= 20 chars)
        elif (len(stem) == BACKUP_STEM_MAX_LEN
                and len(folder) > BACKUP_STEM_MAX_LEN
                and folder[:BACKUP_STEM_MAX_LEN] == stem):
            pass  # truncated backup stem (base > 20 chars)
        else:
            continue
        fm = _DATE_RE.match(folder)
        if fm is not None and fm.group(1) == stem:
            continue  # a dated backup of the same lineage
        candidates.append(folder)
    if pinned is not None and pinned in candidates:
        return pinned
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        raise SavePointerError(
            f"lineage of {save!r} is ambiguous: base folders "
            f"{sorted(candidates)} share its backup stem "
            f"{stem!r}; pass an explicit save to disambiguate")
    return save


def newest_intact_backup(save_dir: Path | str, save: str,
                         denied: frozenset[str] = frozenset()
                         ) -> Optional[tuple[Date, str]]:
    """``(date, folder)`` of the newest intact dated backup
    of ``save``'s lineage, or None. Intact = world.sav at
    least the H6 floor and not denylisted (H5)."""
    save_dir = Path(save_dir)
    if not save_dir.is_dir():
        return None
    folders = [e.name for e in save_dir.iterdir() if e.is_dir()]
    stems = _usable_backup_stems(save, folders)
    best: Optional[tuple[Date, str]] = None
    for name in folders:
        m = _DATE_RE.match(name)
        if not m or m.group(1) not in stems or name in denied:
            continue
        date = parse_save_date(name)
        if date is None:
            continue
        size = _sav_size(save_dir, name)
        if size is None or size < MIN_BACKUP_SAV_BYTES:
            continue
        if best is None or date > best[0]:
            best = (date, name)
    return best


def _require_loadable(save_dir: Path, save: str, what: str) -> None:
    size = _sav_size(save_dir, save)
    if size is None or size <= 0:
        raise SavePointerError(
            f"{what} save {save!r} has no non-empty world.sav "
            f"under {save_dir} — refusing to load anything "
            "else (no silent fallback to an older save)")


def resolve_live_save(save_dir: Path | str,
                      pointer_path: Path | str,
                      fallback_save: str | None = None,
                      journal_db: Path | str | None = None,
                      dead_saves: Path | str | None = None,
                      ) -> tuple[str, list[str]]:
    """Resolve the save folder the supervisor must load.

    Returns ``(folder, log_lines)``. Raises SavePointerError
    on any refusal (see module docstring for the rules).
    Pure/read-only: persisting an advance is the caller's
    job (run_df writes the pointer back).
    """
    save_dir = Path(save_dir)
    if fallback_save is not None:
        fallback_save = validate_save_name(fallback_save)
    pointer = read_pointer(pointer_path)
    journal_date = journal_latest_date(journal_db)
    denied = read_dead_saves(dead_saves)
    log: list[str] = []

    if pointer is not None:
        candidate = pointer["save"]
        source = pointer["source"] or "unknown"
        _require_loadable(save_dir, candidate, "pointer")
        # Effective content date: the recorded date when the
        # writer knew it (restored base), else the folder
        # name's date. The later of the two wins — a dated
        # folder's name date is its content date by
        # construction, and a recorded date can only be
        # newer knowledge.
        dates = [d for d in (pointer["date"],
                             parse_save_date(candidate)) if d]
        cand_date = max(dates) if dates else None
        log.append(
            f"save pointer: {candidate} "
            f"({format_date(cand_date)}, source={source})")
        # Advance check against the lineage DERIVED from the
        # pointer save (2026-12-14): backups are named from
        # the base stem even when the loaded folder is itself
        # a dated backup, and a hardcoded anchor goes stale
        # when the fort changes (region7 anchor, region6
        # pointer). An ambiguous lineage skips the advance
        # loudly — loading the pointer save is still safe,
        # guessing a lineage is not.
        try:
            anchor = derive_lineage_anchor(
                save_dir, candidate, pinned=fallback_save)
        except SavePointerError as exc:
            log.append(f"WARNING: {exc}; not advancing")
            anchor = candidate
        if anchor != candidate:
            log.append(
                f"lineage anchor derived from pointer: "
                f"{anchor}")
        newest = newest_intact_backup(save_dir, anchor,
                                      denied)
        if (newest is not None and cand_date is not None
                and newest[0] > cand_date
                and newest[1] != candidate):
            if source in MANUAL_SOURCES:
                log.append(
                    f"WARNING: newer dated backup {newest[1]} "
                    f"({format_date(newest[0])}) exists but "
                    f"the pointer is a deliberate {source} "
                    "choice; loading the pointer save as "
                    "directed")
            elif (journal_date is not None
                    and newest[0] > journal_date):
                log.append(
                    f"WARNING: dated backup {newest[1]} "
                    f"({format_date(newest[0])}) is newer than "
                    "the journal's latest date "
                    f"{format_date(journal_date)}; not "
                    "advancing to a save the journal never "
                    "reached")
            else:
                log.append(
                    f"save pointer lagged: advancing to newer "
                    f"dated backup {newest[1]} "
                    f"({format_date(newest[0])})")
                candidate, cand_date = newest[1], newest[0]
    else:
        if fallback_save is None:
            raise SavePointerError(
                "no save pointer present and no explicit "
                "fallback save given; refusing to guess the "
                "fort's lineage — set the pointer with "
                "install-supervisor.sh --save <folder>")
        log.append("save pointer: none present; resolving "
                   f"from fallback lineage {fallback_save}")
        fallback_date = parse_save_date(fallback_save)
        newest = newest_intact_backup(save_dir, fallback_save,
                                      denied)
        if (newest is not None
                and (fallback_date is None
                     or newest[0] > fallback_date)):
            if (journal_date is not None
                    and newest[0] > journal_date):
                log.append(
                    f"WARNING: newest dated backup {newest[1]} "
                    f"({format_date(newest[0])}) is newer than "
                    "the journal's latest date "
                    f"{format_date(journal_date)}; refusing to "
                    "guess between it and the fallback")
                raise SavePointerError(
                    f"no save pointer and newest backup "
                    f"{newest[1]} ({format_date(newest[0])}) "
                    "postdates the journal "
                    f"({format_date(journal_date)}); set the "
                    "pointer explicitly with "
                    "install-supervisor.sh --save")
            log.append(
                f"fallback pin is stale: advancing to newest "
                f"dated backup {newest[1]} "
                f"({format_date(newest[0])}) instead of "
                f"{fallback_save} "
                f"({format_date(fallback_date)})")
            candidate, cand_date = newest[1], newest[0]
        else:
            _require_loadable(save_dir, fallback_save,
                              "fallback")
            candidate, cand_date = fallback_save, fallback_date
            log.append(f"loading fallback save {candidate} "
                       f"({format_date(cand_date)})")

    if journal_date is not None and cand_date is not None \
            and cand_date < journal_date:
        log.append(
            f"WARNING: loading {candidate} "
            f"({format_date(cand_date)}) behind the journal's "
            f"latest date {format_date(journal_date)} — this "
            "is the newest saved state on disk; play after "
            "that date was never saved (or set the pointer "
            "with install-supervisor.sh --save if a newer "
            "save exists elsewhere)")
    elif journal_date is None:
        log.append("journal date check skipped (no readable "
                   "journal.db)")
    return candidate, log


def check_manual_save(save_dir: Path | str, save: str,
                      fallback_save: str | None = None,
                      journal_db: Path | str | None = None,
                      dead_saves: Path | str | None = None,
                      allow_older: bool = False) -> list[str]:
    """Validate an operator ``--save`` choice. Raises
    SavePointerError when the folder is missing/torn, or —
    without ``allow_older`` — when it is older than the
    newest intact dated backup / the journal's latest date
    (a rollback must be explicit, never a typo)."""
    save_dir = Path(save_dir)
    save = validate_save_name(save)
    _require_loadable(save_dir, save, "requested")
    log = [f"requested save {save} "
           f"({format_date(parse_save_date(save))})"]
    if allow_older:
        log.append("older-save rollback explicitly allowed")
        return log
    save_date = parse_save_date(save)
    # Rollback check against the requested save's OWN lineage
    # (derived), not a hardcoded anchor: a newer backup of a
    # retired fort must not block choosing the live one, and
    # a newer backup of the chosen fort must not be missed
    # because the anchor named another fort.
    anchor = derive_lineage_anchor(
        save_dir, save,
        pinned=(validate_save_name(fallback_save)
                if fallback_save is not None else None))
    newest = newest_intact_backup(
        save_dir, anchor, read_dead_saves(dead_saves))
    if (newest is not None and save_date is not None
            and newest[0] > save_date and newest[1] != save):
        raise SavePointerError(
            f"requested save {save} "
            f"({format_date(save_date)}) is older than the "
            f"newest dated backup {newest[1]} "
            f"({format_date(newest[0])}); pass "
            "--allow-older-save for a deliberate rollback")
    journal_date = journal_latest_date(journal_db)
    if (journal_date is not None and save_date is not None
            and save_date < journal_date
            and (newest is None or newest[1] == save)):
        # Behind the journal but it IS the newest save on
        # disk: normal unsaved-play gap, not a rollback.
        log.append(
            f"note: {save} is behind the journal's latest "
            f"date {format_date(journal_date)} but is the "
            "newest save on disk")
    return log


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Live-save pointer for the supervisor "
                    "(see module docstring).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("resolve", "set"):
        p = sub.add_parser(name)
        p.add_argument("--pointer", required=True)
        p.add_argument("--save-dir", required=True)
        p.add_argument("--fallback-save", default=None,
                       help="explicit bootstrap anchor "
                       "(default: derive from the "
                       "pointer lineage)")
        p.add_argument("--journal-db", default=None)
        p.add_argument("--dead-saves", default=None)
        if name == "set":
            p.add_argument("--save", required=True)
            p.add_argument("--allow-older-save",
                           action="store_true")
            p.add_argument("--check-only", action="store_true",
                           help="validate without writing")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "resolve":
            save, log = resolve_live_save(
                args.save_dir, args.pointer, args.fallback_save,
                args.journal_db, args.dead_saves)
            for line in log:
                print(f"save-pointer: {line}")
            print(f"save-pointer: resolved {save}")
            return 0
        log = check_manual_save(
            args.save_dir, args.save, args.fallback_save,
            args.journal_db, args.dead_saves,
            allow_older=args.allow_older_save)
        for line in log:
            print(f"save-pointer: {line}")
        if args.check_only:
            print(f"save-pointer: {args.save} validated "
                  "(check only, pointer not written)")
            return 0
        write_pointer(args.pointer, args.save,
                      source="manual-install")
        print(f"save-pointer: pointer set to {args.save}")
        return 0
    except SavePointerError as exc:
        print(f"save-pointer: REFUSING: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(_main())
