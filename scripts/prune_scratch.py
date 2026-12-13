#!/usr/bin/env python3
"""Prune old scratch DF trees / state dirs (disk guard).

Scratch grew to 122 GB; the quota churn around it is what
made ``third_party/df_47_05`` vanish and took the live
Zokunthob save with it. The first version of this pruner
(2026-12-13) only deleted whole ``df/`` / ``state/`` subtrees
older than 14 days — and its first dry-run against the real
scratch root found 2 candidates / 0.28 GiB reclaimable of
122 GB, because every scratch DF tree's newest save was
under 14 days old. Root cause (sampled 2026-12-12): the bulk
is not the DF binaries (~100 MB/tree, largely hardlinked
between copies) or the state dirs (~100 KB); it is the save
folders inside each copied DF tree. Every scratch ``df/``
tree is a full copy of a tree whose ``data/save/`` had
accumulated ~150 dated save backups (~30-46 MB each), so
55 trees held 4,061 save folders. Whole-tree age can never
reclaim that while tracks keep copying fresh trees.

So the pruner now works at three grains, keeping everything
that is evidence (logs, results, stack.json and every other
file in a scratch entry stay):

* save thinning: inside an unprotected, unoccupied scratch
  ``df/`` tree, save folders beyond the newest
  ``--save-keep`` (default 3, by ``world.sav`` mtime) and
  older than ``--save-min-age-days`` (default 3) are pruned,
  whatever the tree's own age. The track's latest saves
  survive; the ~150 inherited dated backups do not.
* whole ``df/`` trees older than ``--df-min-age-days``
  (default 7): a DF tree is re-extractable from the kept
  tarballs in ``third_party/downloads/``, so it ages out
  faster than evidence.
* ``state/`` subtrees and whole
  ``~/.config/df-agent-harness-scratch-*`` state dirs older
  than ``--min-age-days`` (default 14): journals are
  evidence and small, so they keep the long guard.

Default mode is DRY-RUN: it prints what it WOULD delete and
the reclaimable bytes. Pass ``--delete`` to actually delete
(the systemd timer ships dry-run only, like
urist-prune-backups; arming is a coordinator decision).

Guards (IN CODE, not policy — a pruning bug here is
catastrophic). A candidate is NEVER deleted when:

* it is, contains, or is contained by the live DF tree
  (``third_party/df_47_05``, resolved from the git common
  dir so a worktree invocation still refuses the REAL live
  tree) or the live state dir;
* its name (or its scratch entry's name, or a save folder's
  own name) carries a protected marker — ``retired``,
  ``archive``, ``proof``, ``scenario``, ``dead``, ``crash``,
  ``damaged`` (retired-fort archives and crash evidence are
  deleted only on Mikey's direct call);
* it sits under ``proof/``, ``scenario-saves/`` or
  ``saves-clean/`` (the scratch root itself is refused there);
* it is a symlink, or its entry in the scratch root is;
* any running process has its cwd inside it (a live scratch
  stack is never pruned under itself — this also blocks
  save thinning inside an occupied tree);
* it contains a non-empty ``checkpoints/`` dir (live
  checkpoints are recovery state, never prune fodder);
* it is younger than its grain's age guard, or its age is
  unreadable (a save folder with no ``world.sav`` — the
  ``current`` folder, dead/crash saves — is never thinned);
* a save folder is named ``current`` or ranks among the
  newest ``--save-keep`` saves in its tree.

The delete path re-checks every guard at delete time (for
saves, the tree's whole save plan is recomputed), so a stale
plan can never delete a tree or save that became live,
young, occupied, or retained since the plan was built.

Reclaimable bytes count only files with a single hard link:
scratch DF copies hardlink their binaries between trees, so
deleting one copy reclaims nothing for a shared file, and
the report must not claim it does.

Usage:
    .venv/bin/python scripts/prune_scratch.py
        [--scratch-root DIR] [--config-root DIR]
        [--live-state-dir DIR] [--live-df-dir DIR]
        [--min-age-days X] [--df-min-age-days X]
        [--save-keep N] [--save-min-age-days X]
        [--delete] [--json]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

HARNESS = Path(__file__).resolve().parent.parent

DEFAULT_MIN_AGE_DAYS = 14.0
#: Whole df/ trees are re-extractable from the kept
#: tarballs; they age out faster than state evidence.
DEFAULT_DF_MIN_AGE_DAYS = 7.0
#: Save thinning: keep the newest few saves per scratch DF
#: tree (the track's latest state), prune older backups.
DEFAULT_SAVE_KEEP = 3
DEFAULT_SAVE_MIN_AGE_DAYS = 3.0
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


def _git_common_dir(checkout: Path) -> Optional[Path]:
    """The git common dir for ``checkout``, or None when git
    cannot answer. A linked worktree's common dir is the MAIN
    checkout's ``.git`` — that is the property the live-tree
    lookup relies on.

    Deliberate duplicate of the same-named helper in
    ``scripts/teardown_scratch.py`` / ``scripts/
    scratch_daemon.py`` (same fix, same shape): these scripts
    are stdlib-only, import-independent CLIs, so sharing
    would couple them through an importlib path trick; a
    small private helper duplicated beats that coupling.
    Keep them in sync if either changes.
    """
    try:
        proc = subprocess.run(
            ["git", "-C", str(checkout), "rev-parse",
             "--git-common-dir"],
            capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    out = proc.stdout.strip()
    if not out:
        return None
    try:
        common = Path(out)
        if not common.is_absolute():
            common = checkout / common
        common = common.resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if common.name != ".git":
        return None
    return common


def default_live_df_dir() -> Path:
    """The LIVE DF tree: ``<main checkout>/third_party/
    df_47_05``, resolved from the git common dir so running
    this script from a linked worktree still refuses the
    real live tree (the worktree's own ``third_party/`` is a
    different directory — resolving from this file's repo
    root would let a worktree invocation point the pruner at
    the live fort with no identity guard firing). When git
    cannot answer, fall back to this checkout's own tree:
    the script's own tree is still refused, which is the
    fail-closed direction for a non-git copy.
    """
    common = _git_common_dir(HARNESS)
    if common is not None:
        return common.parent / "third_party" / "df_47_05"
    return HARNESS / "third_party" / "df_47_05"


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
    """Bytes actually reclaimed by deleting candidate: files
    with a single hard link only. Scratch DF copies hardlink
    their binaries (and other static files) between trees,
    so a shared file frees nothing when one copy goes;
    counting it would overstate the reclaim. Symlinks are
    never followed."""
    total = 0
    stack = [candidate]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    st = entry.stat(follow_symlinks=False)
                    if st.st_nlink == 1:
                        total += st.st_size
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


def _has_checkpoints(candidate: Path) -> bool:
    """A non-empty checkpoints/ dir inside candidate: live
    checkpoints are recovery state and are never pruned,
    whatever tree they sit in."""
    ckpt = candidate / "checkpoints"
    try:
        return ckpt.is_dir() and not ckpt.is_symlink() \
            and any(ckpt.iterdir())
    except OSError:
        return True  # unreadable: fail closed, keep it


def _check_age(value: Any, name: str) -> float:
    # NaN/inf must be refused: every age comparison against
    # NaN is False, which would silently disable the guard.
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)) \
            or not math.isfinite(value) or value < 0:
        raise ValueError(f"bad {name}: {value!r}")
    return float(value)


class ScratchPruner:
    def __init__(self, scratch_root: Path, config_root: Path,
                 live_state_dir: Path,
                 min_age_days: float = DEFAULT_MIN_AGE_DAYS,
                 df_min_age_days: float =
                 DEFAULT_DF_MIN_AGE_DAYS,
                 save_keep: int = DEFAULT_SAVE_KEEP,
                 save_min_age_days: float =
                 DEFAULT_SAVE_MIN_AGE_DAYS,
                 proc_root: Path = Path("/proc"),
                 live_df_dir: Optional[Path] = None,
                 now: Optional[float] = None) -> None:
        self.min_age_days = _check_age(
            min_age_days, "min_age_days")
        self.df_min_age_days = _check_age(
            df_min_age_days, "df_min_age_days")
        self.save_min_age_days = _check_age(
            save_min_age_days, "save_min_age_days")
        if isinstance(save_keep, bool) \
                or not isinstance(save_keep, int) \
                or save_keep < 1:
            # Never thin a tree to zero saves: the newest
            # save is the track's latest state.
            raise ValueError(f"bad save_keep: {save_keep!r}")
        self.save_keep = save_keep
        self.scratch_root = Path(scratch_root)
        self.config_root = Path(config_root)
        self.live_state_dir = Path(live_state_dir)
        self.live_df_dir = Path(live_df_dir) if live_df_dir \
            else default_live_df_dir()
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

    def _hard_refusal(self, candidate: Path,
                      entry_name: str) -> Optional[str]:
        """Age-independent guards: why candidate must be kept
        at ANY age (and why its saves must not be thinned)."""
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
        if _has_checkpoints(candidate):
            return "contains checkpoints/ (recovery state)"
        pid = _occupied(candidate, self.proc_root)
        if pid is not None:
            return f"occupied by running pid {pid} (cwd inside)"
        return None

    def _tree_refusal(self, candidate: Path, entry_name: str,
                      min_age_days: float) -> Optional[str]:
        """Why the whole candidate tree must be kept, or None
        when it is prunable whole."""
        refusal = self._hard_refusal(candidate, entry_name)
        if refusal is not None:
            return refusal
        age = _age_days(candidate, self.now)
        if age is None:
            return "age unreadable"
        if age < min_age_days:
            return f"too young ({age:.1f}d < " \
                   f"{min_age_days:.1f}d)"
        return None

    def candidates(self) -> list[tuple[Path, str, float]]:
        """(candidate, entry_name, whole-tree min age)."""
        out: list[tuple[Path, str, float]] = []
        if self.scratch_root.is_dir():
            for entry in sorted(self.scratch_root.iterdir()):
                if entry.is_symlink() or not entry.is_dir():
                    continue
                for sub in SCRATCH_SUBTREES:
                    cand = entry / sub
                    if cand.is_dir() or cand.is_symlink():
                        age = self.df_min_age_days \
                            if sub == "df" \
                            else self.min_age_days
                        out.append((cand, entry.name, age))
        if self.config_root.is_dir():
            for entry in sorted(self.config_root.iterdir()):
                if entry.name.startswith(CONFIG_PREFIX) \
                        and (entry.is_dir() or entry.is_symlink()):
                    out.append((entry, entry.name,
                                self.min_age_days))
        return out

    def _save_plan(self, df_dir: Path) -> tuple[list[Path],
                                                Counter]:
        """Save folders inside one scratch df/ tree that
        thinning would delete, plus keep-reason counts.

        Caller must have passed the tree's hard guards; this
        applies the per-save guards: protected marker,
        ``current``, symlink, unreadable age (no world.sav),
        newest-``save_keep`` retention, save min age.
        Protected/current/unreadable saves do not consume
        retention slots — the slots protect the newest
        ordinary saves, which are the track's latest state.
        """
        keep_reasons: Counter = Counter()
        save_root = df_dir / "data" / "save"
        try:
            folders = sorted(save_root.iterdir())
        except OSError:
            return [], keep_reasons
        ranked: list[tuple[float, Path]] = []
        for folder in folders:
            if folder.is_symlink() or not folder.is_dir():
                keep_reasons["not a real directory"] += 1
                continue
            if folder.name == "current":
                keep_reasons["current"] += 1
                continue
            if _protected_name(folder.name):
                keep_reasons["protected name"] += 1
                continue
            try:
                mtime = (folder / "world.sav").stat().st_mtime
            except OSError:
                keep_reasons["age unreadable (no world.sav)"] += 1
                continue
            ranked.append((mtime, folder))
        ranked.sort(key=lambda item: item[0], reverse=True)
        delete: list[Path] = []
        for rank, (mtime, folder) in enumerate(ranked):
            if rank < self.save_keep:
                keep_reasons["retained newest saves"] += 1
                continue
            age = (self.now - mtime) / 86400.0
            if age < self.save_min_age_days:
                keep_reasons["too young"] += 1
                continue
            delete.append(folder)
        return delete, keep_reasons

    def plan(self) -> dict[str, Any]:
        delete: list[dict[str, Any]] = []
        keep: list[dict[str, Any]] = []
        save_keep_reasons: Counter = Counter()
        for cand, entry_name, min_age in self.candidates():
            hard = self._hard_refusal(cand, entry_name)
            refusal = hard
            if refusal is None:
                age = _age_days(cand, self.now)
                if age is None:
                    refusal = "age unreadable"
                elif age < min_age:
                    refusal = f"too young ({age:.1f}d < " \
                              f"{min_age:.1f}d)"
            if refusal is None:
                delete.append({
                    "path": str(cand), "kind": "tree",
                    "bytes": None})
                continue
            keep.append({"path": str(cand), "kind": "tree",
                         "bytes": None, "reason": refusal})
            # A young df/ tree is kept whole, but its
            # inherited dated save backups are still bulk:
            # thin them when every hard guard passes.
            if cand.name == "df" and hard is None:
                saves, reasons = self._save_plan(cand)
                save_keep_reasons.update(reasons)
                for save in saves:
                    delete.append({
                        "path": str(save), "kind": "save",
                        "bytes": None})
        # Sizing is the slow part (thousands of save folders,
        # ~750 files each, cold cache): stat is IO-bound and
        # releases the GIL, so fan it out. Order is preserved
        # by map; the sum is exact, not sampled.
        if delete:
            with ThreadPoolExecutor(max_workers=8) as pool:
                sizes = pool.map(
                    _size_bytes,
                    [Path(r["path"]) for r in delete])
                for row, size in zip(delete, sizes):
                    row["bytes"] = size
        return {"delete": delete, "keep": keep,
                "save_keep_reasons": dict(save_keep_reasons),
                "reclaimable_bytes": sum(
                    r["bytes"] or 0 for r in delete)}

    def execute(self) -> dict[str, Any]:
        """Delete the plan, re-checking every guard per
        candidate at delete time."""
        plan = self.plan()
        deleted: list[str] = []
        refused: list[dict[str, Any]] = []
        save_rows: dict[Path, list[dict[str, Any]]] = {}
        for row in plan["delete"]:
            cand = Path(row["path"])
            if row["kind"] == "save":
                # .../scratch/<entry>/df/data/save/<folder>
                save_rows.setdefault(
                    cand.parents[2], []).append(row)
                continue
            entry_name = cand.parent.name \
                if cand.name in SCRATCH_SUBTREES else cand.name
            min_age = self.df_min_age_days \
                if cand.name == "df" else self.min_age_days
            refusal = self._tree_refusal(
                cand, entry_name, min_age)
            if refusal is not None:
                refused.append({"path": str(cand),
                                "reason": refusal})
                continue
            shutil.rmtree(cand)
            deleted.append(str(cand))
        for df_dir, rows in save_rows.items():
            # Recompute the tree's save plan fresh: hard
            # guards, retention ranking and ages all re-check
            # at delete time, so a save that became retained,
            # young, protected or occupied since the plan is
            # refused, not deleted.
            entry_name = df_dir.parent.name
            if self._hard_refusal(df_dir, entry_name) \
                    is not None:
                still = set()
            else:
                fresh, _reasons = self._save_plan(df_dir)
                still = {str(p) for p in fresh}
            for row in rows:
                if row["path"] not in still:
                    refused.append({
                        "path": row["path"],
                        "reason": "no longer prunable at "
                                  "delete time (guard, "
                                  "retention or age changed)"})
                    continue
                shutil.rmtree(row["path"])
                deleted.append(row["path"])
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
    parser.add_argument("--live-df-dir", default=None,
                        help="live DF tree (default: resolved "
                             "from the git common dir)")
    parser.add_argument("--min-age-days", type=float,
                        default=DEFAULT_MIN_AGE_DAYS,
                        help="whole-tree age guard for state "
                             "dirs (evidence)")
    parser.add_argument("--df-min-age-days", type=float,
                        default=DEFAULT_DF_MIN_AGE_DAYS,
                        help="whole-tree age guard for df/ "
                             "trees (re-extractable)")
    parser.add_argument("--save-keep", type=int,
                        default=DEFAULT_SAVE_KEEP,
                        help="newest saves kept per scratch "
                             "df/ tree")
    parser.add_argument("--save-min-age-days", type=float,
                        default=DEFAULT_SAVE_MIN_AGE_DAYS,
                        help="age guard for thinned save "
                             "backups")
    parser.add_argument("--delete", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        pruner = ScratchPruner(
            Path(args.scratch_root), Path(args.config_root),
            Path(args.live_state_dir),
            min_age_days=args.min_age_days,
            df_min_age_days=args.df_min_age_days,
            save_keep=args.save_keep,
            save_min_age_days=args.save_min_age_days,
            live_df_dir=Path(args.live_df_dir)
            if args.live_df_dir else None)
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
        trees = [r for r in result["delete"]
                 if r["kind"] == "tree"]
        saves = [r for r in result["delete"]
                 if r["kind"] == "save"]
        print(f"prune_scratch {mode}: "
              f"{len(trees)} tree(s) + {len(saves)} save "
              f"folder(s), "
              f"{result['reclaimable_bytes'] / 2**30:.2f} GiB "
              f"reclaimable, {len(result['keep'])} tree(s) kept")
        for row in trees:
            print(f"  {'deleted' if args.delete else 'would delete'}"
                  f" {row['path']} "
                  f"({(row['bytes'] or 0) / 2**30:.2f} GiB)")
        if saves:
            save_bytes = sum(r["bytes"] or 0 for r in saves)
            print(f"  {'deleted' if args.delete else 'would thin'}"
                  f" {len(saves)} save folder(s) "
                  f"({save_bytes / 2**30:.2f} GiB) across "
                  f"{len({str(Path(r['path']).parents[2]) for r in saves})}"
                  " df/ tree(s); newest "
                  f"{pruner.save_keep} saves per tree kept")
        for row in result.get("refused", []):
            print(f"  refused at delete time {row['path']}: "
                  f"{row['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
