"""Save checkpoints outside the DF save dir (R2-29, GOAL step 11).

A checkpoint is a verified copy of one DF save folder stored
OUTSIDE the DF save tree, so a run can return to a known fort
state after a failure and be repeatable — and so DF's own
autosaves/backups inside ``data/save`` can never overwrite the
only copy. Layout::

    <checkpoint_root>/<name>/manifest.json
    <checkpoint_root>/<name>/save/<the save folder's files>

The manifest records every file's relative path, size, and
sha256. Create copies to a temp sibling, hashes the copy, writes
the manifest, then renames into place — a checkpoint that exists
is complete. Restore verifies the checkpoint against its
manifest BEFORE touching the destination, copies to a temp
sibling of the destination, re-verifies the copy, then swaps it
in (the replaced folder is removed only after the new one is in
place). A corrupt checkpoint therefore never destroys the
current save.

This copies the ON-DISK save. To checkpoint the fort as it
currently stands in memory, save/quicksave first, then create
the checkpoint. Operator tooling only: nothing here is pushed
to the model or the snapshot.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

MANIFEST_VERSION = 1
#: Manifest ``kind`` for daemon-scheduled live checkpoints
#: (2026-12-13: the live Zokunthob save was lost when the DF
#: tree vanished; R2-29 checkpoints existed but nothing ever
#: scheduled one for the live fort). Only checkpoints carrying
#: this kind are retention-pruned — a manual checkpoint is
#: never deleted by the scheduler, whatever its name.
LIVE_KIND = "live-auto"
#: Default bounded retention for live-auto checkpoints. A
#: mature save is ~35-50 MB, so 8 is ~400 MB worst case in the
#: state dir — bounded, unlike the dated backups inside the DF
#: tree that grew scratch to 122 GB.
DEFAULT_LIVE_KEEP = 8
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class CheckpointError(ValueError):
    """A checkpoint operation was refused or failed verification."""


def _validate_name(name: Any) -> str:
    if not isinstance(name, str) or not _NAME_RE.match(name) \
            or name in (".", "..") or ".." in name:
        raise CheckpointError(
            f"invalid checkpoint name {name!r}: use 1-64 chars of "
            "letters, digits, '.', '_' or '-', starting with a "
            "letter or digit, with no '..'")
    return name


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inventory(save_dir: Path) -> list[dict[str, Any]]:
    """Every regular file under save_dir, sorted, with hashes.

    Symlinks are refused: a checkpoint must be self-contained,
    and a link could point back into the live save tree.
    """
    files: list[dict[str, Any]] = []
    for entry in sorted(save_dir.rglob("*")):
        if entry.is_symlink():
            raise CheckpointError(
                f"refusing to checkpoint symlink {entry} — a "
                "checkpoint must be self-contained")
        if entry.is_dir():
            continue
        if not entry.is_file():
            raise CheckpointError(
                f"refusing to checkpoint non-regular file {entry}")
        files.append({
            "path": entry.relative_to(save_dir).as_posix(),
            "size": entry.stat().st_size,
            "sha256": _hash_file(entry),
        })
    return files


def _check_save_dir(save_dir: Path) -> Path:
    save_dir = Path(save_dir)
    if not save_dir.is_dir():
        raise CheckpointError(f"save dir does not exist: {save_dir}")
    if not (save_dir / "world.sav").is_file():
        raise CheckpointError(
            f"{save_dir} has no world.sav — not a DF save folder")
    return save_dir


def create_checkpoint(save_dir: Path, checkpoint_root: Path,
                      name: str, note: Optional[str] = None,
                      kind: Optional[str] = None,
                      ) -> dict[str, Any]:
    """Copy save_dir into checkpoint_root/name, verified.

    Refuses a checkpoint root inside the DF save tree (the
    save folder's parent): R2-29's whole point is a copy DF
    itself cannot overwrite. Refuses an existing name — a
    checkpoint is never silently replaced.
    """
    name = _validate_name(name)
    if note is not None and not isinstance(note, str):
        raise CheckpointError("note must be a string")
    if kind is not None and not isinstance(kind, str):
        raise CheckpointError("kind must be a string")
    save_dir = _check_save_dir(Path(save_dir))
    root = Path(checkpoint_root)
    if _is_within(root, save_dir.parent) or _is_within(save_dir, root):
        raise CheckpointError(
            f"checkpoint root {root} is inside the DF save tree "
            f"{save_dir.parent} (or contains the save) — "
            "checkpoints live outside the DF save dir")
    dest = root / name
    if dest.exists() or dest.is_symlink():
        raise CheckpointError(
            f"checkpoint {name!r} already exists at {dest}; "
            "refusing to overwrite it")
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / f".tmp-{name}-{os.getpid()}-{int(time.time() * 1000)}"
    try:
        shutil.copytree(save_dir, tmp / "save")
        files = _inventory(tmp / "save")
        if not any(f["path"] == "world.sav" for f in files):
            raise CheckpointError("copied save has no world.sav")
        manifest: dict[str, Any] = {
            "version": MANIFEST_VERSION,
            "name": name,
            "created_at": datetime.now(timezone.utc).isoformat(
                timespec="seconds"),
            "source_save": save_dir.name,
            "note": note,
            "kind": kind,
            "file_count": len(files),
            "total_bytes": sum(f["size"] for f in files),
            "files": files,
        }
        (tmp / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        os.rename(tmp, dest)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return manifest


def _load_manifest(checkpoint_dir: Path) -> dict[str, Any]:
    path = checkpoint_dir / "manifest.json"
    if not path.is_file():
        raise CheckpointError(f"no manifest.json in {checkpoint_dir}")
    try:
        manifest = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise CheckpointError(
            f"unreadable manifest {path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise CheckpointError(f"manifest {path} is not an object")
    if manifest.get("version") != MANIFEST_VERSION:
        raise CheckpointError(
            f"manifest version {manifest.get('version')!r} != "
            f"{MANIFEST_VERSION}")
    _validate_name(manifest.get("name"))
    if manifest["name"] != checkpoint_dir.name:
        raise CheckpointError(
            f"manifest name {manifest['name']!r} does not match "
            f"checkpoint folder {checkpoint_dir.name!r}")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise CheckpointError("manifest files is not a non-empty list")
    seen: set[str] = set()
    for entry in files:
        if not isinstance(entry, dict):
            raise CheckpointError(f"manifest file entry not an "
                                  f"object: {entry!r}")
        rel = entry.get("path")
        size = entry.get("size")
        sha = entry.get("sha256")
        if not isinstance(rel, str) or not rel \
                or rel.startswith("/") or ".." in Path(rel).parts:
            raise CheckpointError(f"bad manifest path {rel!r}")
        if rel in seen:
            raise CheckpointError(f"duplicate manifest path {rel!r}")
        seen.add(rel)
        if not isinstance(size, int) or isinstance(size, bool) \
                or size < 0:
            raise CheckpointError(f"bad manifest size for {rel!r}")
        if not isinstance(sha, str) or not _SHA256_RE.match(sha):
            raise CheckpointError(f"bad manifest sha256 for {rel!r}")
    if "world.sav" not in seen:
        raise CheckpointError("manifest has no world.sav")
    if manifest.get("file_count") != len(files):
        raise CheckpointError("manifest file_count does not match "
                              "its file list")
    if manifest.get("total_bytes") != sum(f["size"] for f in files):
        raise CheckpointError("manifest total_bytes does not match "
                              "its file list")
    return manifest


def verify_checkpoint(checkpoint_dir: Path) -> dict[str, Any]:
    """Re-hash a checkpoint's save copy against its manifest.

    Missing, extra, resized, or changed files all fail, named.
    Returns the manifest on success.
    """
    checkpoint_dir = Path(checkpoint_dir)
    manifest = _load_manifest(checkpoint_dir)
    save_copy = checkpoint_dir / "save"
    if not save_copy.is_dir():
        raise CheckpointError(f"no save/ folder in {checkpoint_dir}")
    actual = {f["path"]: f for f in _inventory(save_copy)}
    expected = {f["path"]: f for f in manifest["files"]}
    problems: list[str] = []
    for rel in sorted(set(expected) - set(actual)):
        problems.append(f"missing {rel}")
    for rel in sorted(set(actual) - set(expected)):
        problems.append(f"extra {rel}")
    for rel in sorted(set(expected) & set(actual)):
        if actual[rel]["size"] != expected[rel]["size"]:
            problems.append(f"size changed {rel}")
        elif actual[rel]["sha256"] != expected[rel]["sha256"]:
            problems.append(f"content changed {rel}")
    if problems:
        raise CheckpointError(
            f"checkpoint {checkpoint_dir.name!r} failed "
            f"verification: " + "; ".join(problems[:10])
            + (f" (+{len(problems) - 10} more)"
               if len(problems) > 10 else ""))
    return manifest


def list_checkpoints(checkpoint_root: Path) -> list[dict[str, Any]]:
    """One summary per checkpoint folder; a corrupt entry is
    reported with its error, never hidden and never fatal."""
    root = Path(checkpoint_root)
    if not root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for entry in sorted(root.iterdir()):
        if entry.name.startswith(".tmp-") or not entry.is_dir():
            continue
        try:
            manifest = _load_manifest(entry)
        except CheckpointError as exc:
            out.append({"name": entry.name, "ok": False,
                        "error": str(exc)})
            continue
        out.append({
            "name": manifest["name"], "ok": True,
            "created_at": manifest.get("created_at"),
            "source_save": manifest.get("source_save"),
            "note": manifest.get("note"),
            "file_count": manifest["file_count"],
            "total_bytes": manifest["total_bytes"],
        })
    return out


def restore_checkpoint(checkpoint_dir: Path, dest_save_dir: Path,
                       overwrite: bool = False) -> dict[str, Any]:
    """Restore a verified checkpoint to dest_save_dir.

    Verification happens before the destination is touched, and
    the copy is re-verified in a temp sibling before the swap,
    so a corrupt checkpoint leaves the current save untouched.
    An existing destination needs overwrite=True.
    """
    checkpoint_dir = Path(checkpoint_dir)
    manifest = verify_checkpoint(checkpoint_dir)
    dest = Path(dest_save_dir)
    if _is_within(dest, checkpoint_dir) \
            or _is_within(checkpoint_dir, dest):
        raise CheckpointError(
            "destination and checkpoint contain one another; "
            "refusing to restore")
    if (dest.exists() or dest.is_symlink()) and not overwrite:
        raise CheckpointError(
            f"destination {dest} already exists; pass "
            "overwrite=True to replace it")
    dest.parent.mkdir(parents=True, exist_ok=True)
    stamp = f"{os.getpid()}-{int(time.time() * 1000)}"
    tmp = dest.parent / f".tmp-restore-{dest.name}-{stamp}"
    replaced = dest.parent / f".replaced-{dest.name}-{stamp}"
    try:
        shutil.copytree(checkpoint_dir / "save", tmp)
        copied = {f["path"]: f for f in _inventory(tmp)}
        expected = {f["path"]: f for f in manifest["files"]}
        if copied != expected:
            raise CheckpointError(
                "restored copy does not match the manifest; "
                "destination untouched")
        if dest.exists() or dest.is_symlink():
            os.rename(dest, replaced)
        try:
            os.rename(tmp, dest)
        except BaseException:
            if replaced.exists() and not dest.exists():
                os.rename(replaced, dest)
            raise
        shutil.rmtree(replaced, ignore_errors=True)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return manifest


def _live_checkpoints(
        checkpoint_root: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Every readable live-auto checkpoint, oldest first.

    A folder whose manifest cannot be read is not returned:
    retention never deletes what it cannot identify, and the
    caller reports it via list_checkpoints instead.
    """
    root = Path(checkpoint_root)
    if not root.is_dir():
        return []
    out: list[tuple[Path, dict[str, Any]]] = []
    for entry in sorted(root.iterdir()):
        if entry.name.startswith(".tmp-") or not entry.is_dir() \
                or entry.is_symlink():
            continue
        try:
            manifest = _load_manifest(entry)
        except CheckpointError:
            continue
        if manifest.get("kind") == LIVE_KIND:
            out.append((entry, manifest))
    out.sort(key=lambda pair: (str(pair[1].get("created_at")),
                               pair[1]["name"]))
    return out


def latest_live_checkpoint(
        checkpoint_root: Path) -> Optional[tuple[Path, dict[str, Any]]]:
    """The newest live-auto checkpoint (path, manifest), or None."""
    live = _live_checkpoints(checkpoint_root)
    return live[-1] if live else None


def _validate_keep(keep: Any) -> int:
    if isinstance(keep, bool) or not isinstance(keep, int) \
            or not 1 <= keep <= 100:
        raise CheckpointError(
            f"keep must be an int in 1..100, got {keep!r}")
    return keep


def prune_live_checkpoints(checkpoint_root: Path,
                           keep: int = DEFAULT_LIVE_KEEP,
                           ) -> dict[str, Any]:
    """Bounded retention: delete live-auto checkpoints beyond
    the newest ``keep``. Manual checkpoints (any other kind,
    including none) are never touched. A checkpoint that fails
    verification is KEPT and named — retention must not
    silently destroy the evidence that a copy went bad, and
    the newest checkpoint is never deleted whatever ``keep``
    says. Deletion re-verifies immediately before removing.
    """
    keep = _validate_keep(keep)
    live = _live_checkpoints(checkpoint_root)
    excess = live[:-keep] if len(live) > keep else []
    pruned: list[str] = []
    kept_corrupt: list[str] = []
    for path, manifest in excess:
        try:
            verify_checkpoint(path)
        except CheckpointError:
            kept_corrupt.append(manifest["name"])
            continue
        shutil.rmtree(path)
        pruned.append(manifest["name"])
    return {"pruned": pruned, "kept_corrupt": kept_corrupt,
            "remaining": len(live) - len(pruned)}


def create_live_checkpoint(save_dir: Path, checkpoint_root: Path,
                           keep: int = DEFAULT_LIVE_KEEP,
                           note: Optional[str] = None,
                           now: Optional[datetime] = None,
                           ) -> dict[str, Any]:
    """Checkpoint the on-disk live save, deduped and bounded.

    This is the scheduled path (daemon, after a verified
    quicksave and on a periodic pointer check): the copy lands
    in the state dir, OUTSIDE the DF tree, so losing
    ``third_party/df_47_05`` — VM replacement, disk-quota
    churn, a stray cleanup — no longer loses the fort.

    - Deduped: when the newest live-auto checkpoint already
      holds this exact ``world.sav`` (same source save, same
      sha256), nothing is copied and ``created`` is False.
    - Torn-copy proof: the source ``world.sav`` is hashed
      before the copy and the copied hash must match it, and
      its (mtime, size) must not move during the copy — a save
      landing mid-copy discards the checkpoint loudly instead
      of storing a torn fort under a verified manifest.
    - Verified: the new checkpoint is re-hashed against its
      manifest before retention runs.
    - Bounded: retention prunes to the newest ``keep``.
    """
    keep = _validate_keep(keep)
    save_dir = _check_save_dir(Path(save_dir))
    root = Path(checkpoint_root)
    world = save_dir / "world.sav"
    before_stat = world.stat()
    source_sha = _hash_file(world)
    latest = latest_live_checkpoint(root)
    if latest is not None:
        _path, manifest = latest
        held = {f["path"]: f["sha256"]
                for f in manifest["files"]}
        if manifest.get("source_save") == save_dir.name \
                and held.get("world.sav") == source_sha:
            return {"created": False, "name": manifest["name"],
                    "source_save": save_dir.name,
                    "reason": "newest live checkpoint already "
                              "holds this world.sav",
                    "pruned": [], "kept_corrupt": []}
    stamp = (now or datetime.now(timezone.utc)).strftime(
        "%Y%m%d-%H%M%S")
    name = f"live-{stamp}"
    suffix = 2
    while (root / name).exists():
        name = f"live-{stamp}-{suffix}"
        suffix += 1
    manifest = create_checkpoint(
        save_dir, root, name,
        note=note or "scheduled live checkpoint",
        kind=LIVE_KIND)
    after_stat = world.stat()
    held = {f["path"]: f["sha256"] for f in manifest["files"]}
    if held.get("world.sav") != source_sha \
            or (after_stat.st_mtime_ns, after_stat.st_size) != \
            (before_stat.st_mtime_ns, before_stat.st_size):
        shutil.rmtree(root / name, ignore_errors=True)
        raise CheckpointError(
            f"source save {save_dir} changed while checkpointing "
            f"({name} discarded) — a save was landing mid-copy; "
            "the next scheduled checkpoint retries")
    verify_checkpoint(root / name)
    retention = prune_live_checkpoints(root, keep=keep)
    return {"created": True, "name": name,
            "source_save": save_dir.name,
            "file_count": manifest["file_count"],
            "total_bytes": manifest["total_bytes"],
            "world_sav_sha256": source_sha,
            "pruned": retention["pruned"],
            "kept_corrupt": retention["kept_corrupt"]}


def restore_latest_live_checkpoint(
        checkpoint_root: Path, dest_save_dir: Path,
        overwrite: bool = False) -> dict[str, Any]:
    """Restore the newest live-auto checkpoint — the recovery
    path when the DF tree (and its save dir) is gone: rebuild
    the tree, restore into ``data/save/<source_save>``, reload.
    Verification is restore_checkpoint's, unchanged."""
    latest = latest_live_checkpoint(checkpoint_root)
    if latest is None:
        raise CheckpointError(
            f"no live-auto checkpoint under {checkpoint_root} — "
            "nothing to restore")
    path, _manifest = latest
    return restore_checkpoint(path, dest_save_dir,
                              overwrite=overwrite)
