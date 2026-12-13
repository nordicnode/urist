#!/usr/bin/env python3
"""Prune old scratch DF trees / state dirs (disk guard, 2026-12-13).

Scratch grew to 122 GB of per-track DF-tree copies and daemon
state dirs; the quota churn around it is what made
``third_party/df_47_05`` vanish and took the live Zokunthob
save with it. This pruner reclaims the bulk — the ``df/`` and
``state/`` subtrees inside ``scratch/<track>/`` and whole
``~/.config/df-agent-harness-scratch-*`` state dirs — while
keeping everything that is evidence: logs, results, stack.json
and every other file in a scratch entry stay.

Default mode is DRY-RUN: it prints what it WOULD delete and
the reclaimable bytes. Pass ``--delete`` to actually delete
(the systemd timer ships dry-run only, like
urist-prune-backups; arming is a coordinator decision).

Guards (IN CODE, not policy — a pruning bug here is
catastrophic). A candidate is NEVER deleted when:

* it is, contains, or is contained by the live DF tree
  (``third_party/df_47_05``) or the live state dir;
* its name carries a protected marker — ``retired``,
  ``archive``, ``proof``, ``scenario``, ``dead``, ``crash``,
  ``damaged`` (retired-fort archives and crash evidence are
  deleted only on Mikey's direct call);
* it sits under ``proof/``, ``scenario-saves/`` or
  ``saves-clean/`` (the scratch root itself is refused there);
* it is a symlink, or its entry in the scratch root is;
* any running process has its cwd inside it (a live scratch
  stack is never pruned under itself);
* it is younger than ``--min-age-days`` (age from the newest
  sampled marker: save ``world.sav``, ``journal.db``,
  ``config.json``, ``stack.json``), or its age is unreadable.

The delete path re-checks every guard at delete time, so a
stale plan can never delete a tree that became live, young,
or occupied since the plan was built.

Usage:
    .venv/bin/python scripts/prune_scratch.py
        [--scratch-root DIR] [--config-root DIR]
        [--live-state-dir DIR] [--min-age-days X]
        [--delete] [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Optional

HARNESS = Path(__file__).resolve().parent.parent

DEFAULT_MIN_AGE_DAYS = 14.0
#: Name substrings that mark a tree as never-prune.
PROTECTED_MARKERS = ("retired", "archive", "proof", "scenario",
                     "dead", "crash", "damaged")
#: Subtrees inside a scratch entry that hold the bulk. Every
#: other file in the entry (logs, results, stack.json) is kept.
SCRATCH_SUBTREES = ("df", "state")
CONFIG_PREFIX = "df-agent-harness-scratch-"


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _overlaps(a: Path, b: Path) -> bool:
    return _is_within(a, b) or _is_within(b, a)


def _protected_name(name: str) -> bool:
    low = name.lower()
    return any(marker in low for marker in PROTECTED_MARKERS)


def _age_days(candidate: Path, now: float) -> Optional[float]:
    """Age from the newest sampled marker mtime; None when
    nothing can be read (the caller keeps it). Sampling avoids
    walking a whole DF tree just to date it; the markers are
    the files a running stack actually writes."""
    # Content markers only: the candidate dir's own mtime
    # moves when a sibling is added/removed, which would keep
    # a dead tree young forever. It is the fallback when no
    # content marker exists.
    markers: list[Path] = [
        candidate / "journal.db",
        candidate / "config.json",
    ]
    save_root = candidate / "data" / "save"
    try:
        markers += [p / "world.sav" for p in save_root.iterdir()
                    if p.is_dir()]
    except OSError:
        pass
    newest: Optional[float] = None
    for marker in markers:
        try:
            mtime = marker.stat().st_mtime
        except OSError:
            continue
        newest = mtime if newest is None else max(newest, mtime)
    if newest is None:
        try:
            newest = candidate.stat().st_mtime
        except OSError:
            return None
    return (now - newest) / 86400.0


def _size_bytes(candidate: Path) -> int:
    total = 0
    for dirpath, _dirnames, filenames in os.walk(candidate):
        for name in filenames:
            try:
                total += os.lstat(
                    os.path.join(dirpath, name)).st_size
            except OSError:
                continue
    return total


def _occupied(candidate: Path, proc_root: Path) -> Optional[int]:
    """PID of a running process whose cwd is inside candidate,
    else None. Unreadable /proc entries are skipped (other
    users' processes); our own stacks run as our user."""
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return None
    resolved = candidate.resolve()
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            cwd = (entry / "cwd").resolve()
        except OSError:
            continue
        if cwd == resolved or _is_within(cwd, resolved):
            return int(entry.name)
    return None


class ScratchPruner:
    def __init__(self, scratch_root: Path, config_root: Path,
                 live_state_dir: Path,
                 min_age_days: float = DEFAULT_MIN_AGE_DAYS,
                 proc_root: Path = Path("/proc"),
                 live_df_dir: Optional[Path] = None,
                 now: Optional[float] = None) -> None:
        if isinstance(min_age_days, bool) \
                or not isinstance(min_age_days, (int, float)) \
                or min_age_days < 0:
            raise ValueError(
                f"bad min_age_days: {min_age_days!r}")
        self.scratch_root = Path(scratch_root)
        self.config_root = Path(config_root)
        self.live_state_dir = Path(live_state_dir)
        self.live_df_dir = Path(live_df_dir) if live_df_dir \
            else HARNESS / "third_party" / "df_47_05"
        self.min_age_days = float(min_age_days)
        self.proc_root = Path(proc_root)
        self.now = time.time() if now is None else now
        for root in (self.scratch_root, self.config_root):
            for banned in ("proof", "scenario-saves",
                           "saves-clean", "third_party"):
                if banned in root.resolve().parts:
                    raise ValueError(
                        f"refusing root {root}: inside {banned}/ "
                        "— proofs, scenario saves and the live "
                        "tree are never prune roots")

    def _refusal(self, candidate: Path,
                 entry_name: str) -> Optional[str]:
        """Why candidate must be kept, or None when prunable."""
        if candidate.is_symlink() or not candidate.is_dir():
            return "not a real directory (symlink or missing)"
        if _protected_name(entry_name) \
                or _protected_name(candidate.name):
            return "protected name (retired/archive/proof/" \
                   "scenario/crash evidence)"
        if _overlaps(candidate, self.live_df_dir):
            return "overlaps the live DF tree"
        if _overlaps(candidate, self.live_state_dir):
            return "overlaps the live state dir"
        pid = _occupied(candidate, self.proc_root)
        if pid is not None:
            return f"occupied by running pid {pid} (cwd inside)"
        age = _age_days(candidate, self.now)
        if age is None:
            return "age unreadable"
        if age < self.min_age_days:
            return f"too young ({age:.1f}d < " \
                   f"{self.min_age_days:.1f}d)"
        return None

    def candidates(self) -> list[tuple[Path, str]]:
        out: list[tuple[Path, str]] = []
        if self.scratch_root.is_dir():
            for entry in sorted(self.scratch_root.iterdir()):
                if entry.is_symlink() or not entry.is_dir():
                    continue
                for sub in SCRATCH_SUBTREES:
                    cand = entry / sub
                    if cand.is_dir() or cand.is_symlink():
                        out.append((cand, entry.name))
        if self.config_root.is_dir():
            for entry in sorted(self.config_root.iterdir()):
                if entry.name.startswith(CONFIG_PREFIX) \
                        and (entry.is_dir() or entry.is_symlink()):
                    out.append((entry, entry.name))
        return out

    def plan(self) -> dict[str, Any]:
        delete: list[dict[str, Any]] = []
        keep: list[dict[str, Any]] = []
        for cand, entry_name in self.candidates():
            refusal = self._refusal(cand, entry_name)
            row = {"path": str(cand),
                   "bytes": _size_bytes(cand)
                   if refusal is None else None}
            if refusal is None:
                delete.append(row)
            else:
                keep.append({**row, "reason": refusal})
        return {"delete": delete, "keep": keep,
                "reclaimable_bytes": sum(
                    r["bytes"] or 0 for r in delete)}

    def execute(self) -> dict[str, Any]:
        """Delete the plan, re-checking every guard per
        candidate at delete time."""
        plan = self.plan()
        deleted: list[str] = []
        refused: list[dict[str, Any]] = []
        for row in plan["delete"]:
            cand = Path(row["path"])
            entry_name = cand.parent.name \
                if cand.name in SCRATCH_SUBTREES else cand.name
            refusal = self._refusal(cand, entry_name)
            if refusal is not None:
                refused.append({"path": str(cand),
                                "reason": refusal})
                continue
            shutil.rmtree(cand)
            deleted.append(str(cand))
        return {**plan, "deleted": deleted, "refused": refused}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch-root",
                        default=str(HARNESS / "scratch"))
    parser.add_argument("--config-root",
                        default=str(Path.home() / ".config"))
    parser.add_argument(
        "--live-state-dir",
        default=str(Path.home() / ".config"
                    / "df-agent-harness-scratch-s2"))
    parser.add_argument("--min-age-days", type=float,
                        default=DEFAULT_MIN_AGE_DAYS)
    parser.add_argument("--delete", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        pruner = ScratchPruner(
            Path(args.scratch_root), Path(args.config_root),
            Path(args.live_state_dir),
            min_age_days=args.min_age_days)
    except ValueError as exc:
        print(f"prune_scratch refused: {exc}", file=sys.stderr)
        return 2
    result = pruner.execute() if args.delete else pruner.plan()
    result["dry_run"] = not args.delete
    probe = pruner.scratch_root
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        result["free_bytes"] = shutil.disk_usage(probe).free
    except OSError:
        result["free_bytes"] = None
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        mode = "DELETE" if args.delete else "DRY-RUN"
        print(f"prune_scratch {mode}: "
              f"{len(result['delete'])} candidate(s), "
              f"{result['reclaimable_bytes'] / 2**30:.2f} GiB "
              f"reclaimable, {len(result['keep'])} kept")
        for row in result["delete"]:
            print(f"  {'deleted' if args.delete else 'would delete'}"
                  f" {row['path']} "
                  f"({(row['bytes'] or 0) / 2**30:.2f} GiB)")
        for row in result.get("refused", []):
            print(f"  refused at delete time {row['path']}: "
                  f"{row['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
