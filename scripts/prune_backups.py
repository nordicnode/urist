#!/usr/bin/env python3
"""Prune dated autobackup folders for one save (reliability H9).

Keeps the newest ``N`` dated backups + one per in-game week + the
pinned lineage, and deletes the rest. Default mode is DRY-RUN: it
only prints what it WOULD delete. Pass ``--delete`` to actually
delete — and never run that against the live save dir until Mikey
has approved the policy (the first runs are dry-run only).

Guards (IN CODE, not policy — a pruning bug deleting the wrong dir
is catastrophic):

* never the pinned save folder itself (``--save``);
* never the live-save pointer's folder (``--save-pointer``,
  2026-12-11: a deliberate older rollback pointer is not the
  newest backup and must not be pruned under the supervisor);
* never the newest dated backup;
* never anything younger than ``--min-age-days`` (wall-clock age
  of the backup's ``world.sav``);
* never ``dead-*`` / ``crash*`` / ``damaged`` folders — crash
  evidence, deleted only on Mikey's direct call (standing rule
  from DOCS-1). The delete path re-checks every guard at delete
  time, so a stale plan can never delete a backup that has
  become young or newest since the plan was built.

Backup matching uses the same rule as the restore path
(``fort_watch._dated_backups``): a dated backup is
``<stem>-YYYYY-MM-DD`` holding a ``world.sav``, where ``<stem>``
is the save's full name or its first 20 chars — DF truncates
the autobackup stem to 20 chars (S2's folder
``gen2-region7-00332-01-15`` backs up as
``gen2-region7-00332-0-YYYYY-MM-DD``). A folder under any other
stem is never a candidate, so a same-prefix sibling save's
backups are never touched.

An in-game week is 7 in-game days (DF months are 28 days, years
336 days); the weekly keep is the newest backup in each 7-day
block of absolute in-game days.

The disk-space guard lives in the daemon, not here: when free
disk on the save filesystem falls below
``DaemonConfig.min_free_disk_bytes`` (default 10 GiB) the daemon
skips the quicksave and journals a ``daemon_error`` — it never
fails the game to save disk. This script reports the free space
alongside the plan so the operator sees it.

Usage:
    .venv/bin/python scripts/prune_backups.py [--save SAVE]
        [--save-dir DIR] [--keep-newest N] [--min-age-days X]
        [--min-free-gb G] [--delete] [--json]
"""

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

HARNESS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HARNESS / "src"))
sys.path.insert(0, str(HARNESS / "scripts"))

import fort_watch as fw  # noqa: E402
from dfagent_harness import fort_reload as fr  # noqa: E402
from dfagent_harness import save_pointer as sp  # noqa: E402

#: No default save (2026-12-14): the lineage anchor derives
#: from --save-pointer. The old hardcoded default named the
#: retired Mörulethad base while the live fort was a
#: different lineage, so the pruner planned against a fort
#: with no backups and never saw the live lineage's.
#: Default policy (proposed, Mikey to approve): keep the newest
#: 24 dated backups; never delete anything younger than 7 days.
DEFAULT_KEEP_NEWEST = 24
DEFAULT_MIN_AGE_DAYS = 7.0
#: Disk-space report threshold, GiB (matches the daemon guard's
#: 10 GiB default — see DaemonConfig.min_free_disk_bytes).
DEFAULT_MIN_FREE_GB = 10.0

#: Substrings marking crash-evidence folders, which are never
#: pruned. Matched as ``-<marker>`` so ``dead2``/``crash2``
#: asides match too (``<save>-dead2-...`` contains ``-dead``);
#: a real dated backup ``<stem>-YYYYY-MM-DD`` can never
#: contain one of these.
_PROTECTED_MARKERS = ("-dead", "-crash", "-damaged")

#: DF year/month lengths, for the in-game-week bucket.
DAYS_PER_MONTH = 28
DAYS_PER_YEAR = 336
DAYS_PER_WEEK = 7


def _is_protected(name: str, save: str) -> bool:
    """True when ``name`` must never be pruned: the pinned save
    folder itself, or a crash-evidence folder (``dead-*`` /
    ``crash*`` / ``damaged``)."""
    if name == save:
        return True
    return any(marker in name for marker in _PROTECTED_MARKERS)


def _week_key(date: tuple[int, int, int]) -> int:
    """In-game-week bucket for an in-game ``(year, month, day)``
    date: absolute in-game days // 7."""
    year, month, day = date
    absolute = (year - 1) * DAYS_PER_YEAR + (month - 1) * DAYS_PER_MONTH + (day - 1)
    return absolute // DAYS_PER_WEEK


def _backup_age_days(save_dir: Path, name: str, now: float) -> float | None:
    """Wall-clock age in days of a backup, from its
    ``world.sav`` mtime (falling back to the dir mtime). None
    when neither can be read — the caller keeps it (an
    unreadable backup is never deleted)."""
    for path in (save_dir / name / "world.sav", save_dir / name):
        try:
            return (now - path.stat().st_mtime) / 86400.0
        except OSError:
            continue
    return None


def _backup_size(save_dir: Path, name: str) -> int:
    """Total bytes of a backup dir (0 when unreadable — the
    report then understates the freed space, never overstates
    it)."""
    total = 0
    try:
        for path in (save_dir / name).rglob("*"):
            try:
                if path.is_file():
                    total += path.stat().st_size
            except OSError:
                continue
    except OSError:
        pass
    return total


def disk_free_bytes(path: Path | str) -> int:
    """Free bytes on the filesystem holding ``path`` (-1 when
    unreadable — the caller treats that as unknown, never as
    plenty)."""
    try:
        return shutil.disk_usage(str(path)).free
    except OSError:
        return -1


def plan_prune(
    save_dir: Path | str,
    save: str,
    keep_newest: int = DEFAULT_KEEP_NEWEST,
    min_age_days: float = DEFAULT_MIN_AGE_DAYS,
    now: float | None = None,
    protected_names: frozenset[str] = frozenset(),
) -> dict:
    """Plan which dated backups to keep and which to delete.

    Returns a dict with ``save``, ``save_dir``, ``backups`` (one
    entry per dated backup, ascending by in-game date, each with
    ``name``, ``date``, ``size`` (world.sav bytes or None),
    ``age_days``, ``keep_reasons`` and ``delete``), ``kept``,
    ``to_delete`` (names, ascending by date) and
    ``would_free_bytes``. Raises ValueError on a bad save name,
    ``keep_newest < 1`` or ``min_age_days < 0``; FileNotFoundError
    when the save dir or the pinned save folder does not exist
    (the plan is anchored on the pinned folder — pruning a dir
    that does not hold the save it claims to is refused).
    Nothing here deletes anything.
    """
    save = fr.validate_save_name(save)
    if isinstance(keep_newest, bool) or not isinstance(keep_newest, int):
        raise ValueError(f"keep_newest must be an int >= 1, got {keep_newest!r}")
    if keep_newest < 1:
        raise ValueError(f"keep_newest must be >= 1, got {keep_newest}")
    if isinstance(min_age_days, bool) or not isinstance(min_age_days, (int, float)):
        raise ValueError(f"min_age_days must be a number >= 0, got {min_age_days!r}")
    if min_age_days < 0:
        raise ValueError(f"min_age_days must be >= 0, got {min_age_days}")
    save_dir = Path(save_dir)
    if not save_dir.is_dir():
        raise FileNotFoundError(f"save dir does not exist: {save_dir}")
    if not (save_dir / save).is_dir():
        raise FileNotFoundError(
            f"pinned save folder {save} not in {save_dir} — "
            f"refusing to prune an unanchored dir"
        )
    if now is None:
        now = time.time()

    dated = fw._dated_backups(save_dir, save)
    entries = []
    for date, name, size in dated:
        age = _backup_age_days(save_dir, name, now)
        entries.append(
            {
                "name": name,
                "date": date,
                "size": size,
                "age_days": age,
                "keep_reasons": [],
                "delete": False,
            }
        )
    if not entries:
        return {
            "save": save,
            "save_dir": str(save_dir),
            "backups": [],
            "kept": [],
            "to_delete": [],
            "would_free_bytes": 0,
        }

    keep: dict[str, list[str]] = {}
    newest = entries[-1]["name"]
    keep.setdefault(newest, []).append("newest")
    for entry in entries[-keep_newest:]:
        keep.setdefault(entry["name"], []).append("newest-N")
    weekly: dict[int, str] = {}
    for entry in entries:
        week = _week_key(entry["date"])
        weekly[week] = entry["name"]  # ascending: last wins
    for name in weekly.values():
        keep.setdefault(name, []).append("weekly")
    for entry in entries:
        if entry["age_days"] is None:
            keep.setdefault(entry["name"], []).append("age-unknown")
        elif entry["age_days"] < min_age_days:
            keep.setdefault(entry["name"], []).append("young")
    for entry in entries:
        name = entry["name"]
        if _is_protected(name, save):
            keep.setdefault(name, []).append("protected")
        if name in protected_names:
            keep.setdefault(name, []).append("live-save-pointer")
        reasons = keep.get(name, [])
        entry["keep_reasons"] = sorted(set(reasons))
        entry["delete"] = not reasons
    to_delete = [e["name"] for e in entries if e["delete"]]
    kept = [e["name"] for e in entries if not e["delete"]]
    freed = sum(_backup_size(save_dir, name) for name in to_delete)
    return {
        "save": save,
        "save_dir": str(save_dir),
        "backups": entries,
        "kept": kept,
        "to_delete": to_delete,
        "would_free_bytes": freed,
    }


def _guarded_delete(
    save_dir: Path,
    save: str,
    name: str,
    newest: str | None,
    min_age_days: float,
    now: float | None = None,
    protected_names: frozenset[str] = frozenset(),
) -> int:
    """Delete one dated backup folder, re-checking every guard
    at delete time (a stale plan can never delete a backup that
    has become newest or young since the plan was built, and a
    hand-built name can never delete a protected folder).
    Returns the bytes freed. Raises ValueError when any guard
    refuses; the folder is left untouched. The caller logs the
    deletion.
    """
    if now is None:
        now = time.time()
    if name == save:
        raise ValueError(f"refusing to delete the pinned save {name}")
    if name in protected_names:
        raise ValueError(
            f"refusing to delete {name}: it is the live-save "
            "pointer's folder")
    if _is_protected(name, save):
        raise ValueError(
            f"refusing to delete protected folder {name} "
            f"(crash evidence — Mikey's direct call only)"
        )
    if newest is not None and name == newest:
        raise ValueError(f"refusing to delete the newest backup {name}")
    if not fw._DATE_RE.match(name):
        raise ValueError(f"refusing to delete {name}: not a dated backup name")
    if not (save_dir / name).is_dir():
        raise ValueError(f"refusing to delete {name}: not a dir")
    age = _backup_age_days(save_dir, name, now)
    if age is None or age < min_age_days:
        raise ValueError(
            f"refusing to delete {name}: younger than "
            f"{min_age_days} days (age "
            f"{'unknown' if age is None else f'{age:.2f}d'})"
        )
    freed = _backup_size(save_dir, name)
    shutil.rmtree(save_dir / name)
    return freed


def run_prune(
    save_dir: Path | str,
    save: str | None = None,
    keep_newest: int = DEFAULT_KEEP_NEWEST,
    min_age_days: float = DEFAULT_MIN_AGE_DAYS,
    delete: bool = False,
    min_free_gb: float = DEFAULT_MIN_FREE_GB,
    now: float | None = None,
    log=print,
    save_pointer: Path | str | None = None,
) -> dict:
    """Build the plan, report it, and — only with
    ``delete=True`` — delete exactly the planned set through
    :func:`_guarded_delete`, logging every deletion. Returns
    the plan plus ``deleted`` (names actually deleted) and
    ``freed_bytes``. Dry-run (the default) deletes nothing.
    """
    # Live-save pointer guard: a malformed pointer refuses
    # the whole prune (never guess which folder is live).
    protected = frozenset()
    pointer = None
    if save_pointer is not None:
        pointer = sp.read_pointer(save_pointer)
        if pointer is not None:
            protected = frozenset({pointer["save"]})
    if save is None:
        if pointer is None:
            raise sp.SavePointerError(
                "no --save and no live-save pointer; "
                "refusing to guess which lineage to prune")
        save = sp.derive_lineage_anchor(save_dir,
                                        pointer["save"])
        log(f"lineage anchor derived from live-save "
            f"pointer: {save} (pointer save "
            f"{pointer['save']})")
    plan = plan_prune(save_dir, save, keep_newest, min_age_days,
                      now=now, protected_names=protected)
    save_dir = Path(save_dir)
    free = disk_free_bytes(save_dir)
    plan["free_bytes"] = free
    plan["min_free_bytes"] = int(min_free_gb * 1024**3)
    plan["disk_ok"] = free >= 0 and free >= plan["min_free_bytes"]
    plan["deleted"] = []
    plan["freed_bytes"] = 0
    for entry in plan["backups"]:
        if entry["delete"]:
            log(
                f"WOULD DELETE {entry['name']} "
                f"({entry['date'][0]:05d}-{entry['date'][1]:02d}-"
                f"{entry['date'][2]:02d}, "
                f"{entry['size'] or 0} bytes world.sav)"
            )
        else:
            log(f"KEEP {entry['name']} ({', '.join(entry['keep_reasons'])})")
    log(
        f"save {save}: {len(plan['backups'])} dated backups, "
        f"{len(plan['kept'])} kept, {len(plan['to_delete'])} to "
        f"delete, would free {plan['would_free_bytes']} bytes; "
        f"disk free {free} bytes "
        f"({'OK' if plan['disk_ok'] else 'BELOW THRESHOLD'})"
    )
    if not delete:
        return plan
    newest = plan["backups"][-1]["name"] if plan["backups"] else None
    for name in plan["to_delete"]:
        freed = _guarded_delete(save_dir, save, name, newest,
                                min_age_days, now=now,
                                protected_names=protected)
        plan["deleted"].append(name)
        plan["freed_bytes"] += freed
        log(f"DELETED {name} ({freed} bytes)")
    return plan


def main(argv=None) -> int:
    """CLI: dry-run by default; ``--delete`` deletes."""
    parser = argparse.ArgumentParser(
        description="Prune dated DF autobackups (dry-run by default)."
    )
    parser.add_argument(
        "--save",
        default=None,
        help="base/lineage save folder, pinned (default: "
             "derive from --save-pointer)",
    )
    parser.add_argument(
        "--save-dir",
        default=None,
        help="save dir (default: repo third_party/df_47_05/data/save)",
    )
    parser.add_argument(
        "--save-pointer",
        default=None,
        help="live-save pointer file; its folder is never "
        "pruned",
    )
    parser.add_argument(
        "--keep-newest",
        type=int,
        default=DEFAULT_KEEP_NEWEST,
        help=f"newest dated backups to keep (default {DEFAULT_KEEP_NEWEST})",
    )
    parser.add_argument(
        "--min-age-days",
        type=float,
        default=DEFAULT_MIN_AGE_DAYS,
        help="never delete anything younger "
        "than this many days "
        f"(default {DEFAULT_MIN_AGE_DAYS})",
    )
    parser.add_argument(
        "--min-free-gb",
        type=float,
        default=DEFAULT_MIN_FREE_GB,
        help=f"disk-space report threshold in GiB (default {DEFAULT_MIN_FREE_GB})",
    )
    parser.add_argument(
        "--delete",
        action="store_true",
        help="actually delete (default: dry-run "
        "only — never use against the live "
        "save dir until Mikey approves the "
        "policy)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the plan as JSON instead of human lines",
    )
    args = parser.parse_args(argv)
    save_dir = (
        Path(args.save_dir)
        if args.save_dir is not None
        else HARNESS / "third_party" / "df_47_05" / "data" / "save"
    )
    lines: list[str] = []
    try:
        plan = run_prune(
            save_dir,
            args.save,
            args.keep_newest,
            args.min_age_days,
            delete=args.delete,
            min_free_gb=args.min_free_gb,
            log=(lines.append if args.json else print),
            save_pointer=args.save_pointer,
        )
    except (ValueError, FileNotFoundError,
            sp.SavePointerError) as exc:
        print(f"prune_backups: refusing: {exc}", file=sys.stderr)
        return 2
    if args.json:
        serialisable = dict(plan)
        serialisable["backups"] = [
            {**entry, "date": list(entry["date"])} for entry in plan["backups"]
        ]
        print(json.dumps(serialisable, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
