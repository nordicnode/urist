"""R2-29 checkpoints: verified save copies outside the DF save dir.

Fixture file names are live-grounded in the clean base save
(saves-clean/region2-00125-04-01-clean: world.sav, unit-0.dat,
feature-1-1.dat, raw/ subdir).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from dfagent_harness.checkpoints import (
    CheckpointError, create_checkpoint, list_checkpoints,
    restore_checkpoint, verify_checkpoint)


def make_save(root: Path, name: str = "region2-00125-04-01") -> Path:
    save = root / "data" / "save" / name
    (save / "raw").mkdir(parents=True)
    (save / "world.sav").write_bytes(b"world-bytes" * 100)
    (save / "unit-0.dat").write_bytes(b"unit0")
    (save / "feature-1-1.dat").write_bytes(b"feature")
    (save / "raw" / "objects.txt").write_text("raws")
    return save


def test_create_verify_restore_roundtrip(tmp_path):
    save = make_save(tmp_path / "df")
    root = tmp_path / "state" / "checkpoints"
    manifest = create_checkpoint(save, root, "before-siege",
                                 note="clean base")
    assert manifest["file_count"] == 4
    assert manifest["source_save"] == "region2-00125-04-01"
    assert verify_checkpoint(root / "before-siege") == manifest
    # Mutate the live save, then return to the checkpoint.
    (save / "world.sav").write_bytes(b"mutated")
    (save / "unit-0.dat").unlink()
    restore_checkpoint(root / "before-siege", save, overwrite=True)
    assert (save / "world.sav").read_bytes() == b"world-bytes" * 100
    assert (save / "unit-0.dat").read_bytes() == b"unit0"
    assert (save / "raw" / "objects.txt").read_text() == "raws"


def test_create_refuses_root_inside_save_tree(tmp_path):
    save = make_save(tmp_path / "df")
    with pytest.raises(CheckpointError, match="outside"):
        create_checkpoint(save, save.parent / "checkpoints", "x1")
    with pytest.raises(CheckpointError, match="outside"):
        create_checkpoint(save, save / "checkpoints", "x1")


def test_create_refuses_existing_and_non_save(tmp_path):
    save = make_save(tmp_path / "df")
    root = tmp_path / "checkpoints"
    create_checkpoint(save, root, "dup")
    with pytest.raises(CheckpointError, match="already exists"):
        create_checkpoint(save, root, "dup")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(CheckpointError, match="world.sav"):
        create_checkpoint(empty, root, "nope")
    with pytest.raises(CheckpointError, match="does not exist"):
        create_checkpoint(tmp_path / "missing", root, "nope")


@pytest.mark.parametrize("name", [
    "", "..", ".", "../escape", "a/b", "a\\b", "-leading",
    ".hidden", "a..b", "x" * 65, None, 42, ["x"],
])
def test_bad_names_refused(tmp_path, name):
    save = make_save(tmp_path / "df")
    with pytest.raises(CheckpointError, match="invalid checkpoint name"):
        create_checkpoint(save, tmp_path / "cp", name)


def test_verify_catches_corruption_extra_and_missing(tmp_path):
    save = make_save(tmp_path / "df")
    root = tmp_path / "cp"
    create_checkpoint(save, root, "c1")
    target = root / "c1" / "save" / "unit-0.dat"
    target.write_bytes(b"tampered!")
    with pytest.raises(CheckpointError, match="unit-0.dat"):
        verify_checkpoint(root / "c1")
    target.write_bytes(b"unit0")
    (root / "c1" / "save" / "extra.dat").write_bytes(b"x")
    with pytest.raises(CheckpointError, match="extra extra.dat"):
        verify_checkpoint(root / "c1")
    (root / "c1" / "save" / "extra.dat").unlink()
    (root / "c1" / "save" / "feature-1-1.dat").unlink()
    with pytest.raises(CheckpointError, match="missing feature"):
        verify_checkpoint(root / "c1")


@pytest.mark.parametrize("mutate", [
    lambda m: m.update(version=2),
    lambda m: m.update(name="other"),
    lambda m: m.update(files="world.sav"),
    lambda m: m.update(files=[]),
    lambda m: m["files"][0].update(path="../escape"),
    lambda m: m["files"][0].update(path="/abs"),
    lambda m: m["files"][0].update(size="12"),
    lambda m: m["files"][0].update(size=True),
    lambda m: m["files"][0].update(sha256="zz"),
    lambda m: m.update(file_count=99),
    lambda m: m.update(total_bytes=99),
    lambda m: m["files"].append(dict(m["files"][0])),
])
def test_malformed_manifest_refused(tmp_path, mutate):
    save = make_save(tmp_path / "df")
    root = tmp_path / "cp"
    create_checkpoint(save, root, "c1")
    path = root / "c1" / "manifest.json"
    manifest = json.loads(path.read_text())
    mutate(manifest)
    path.write_text(json.dumps(manifest))
    with pytest.raises(CheckpointError):
        verify_checkpoint(root / "c1")


def test_restore_refuses_corrupt_leaving_dest_untouched(tmp_path):
    save = make_save(tmp_path / "df")
    root = tmp_path / "cp"
    create_checkpoint(save, root, "c1")
    (root / "c1" / "save" / "world.sav").write_bytes(b"corrupt")
    before = (save / "world.sav").read_bytes()
    with pytest.raises(CheckpointError, match="verification"):
        restore_checkpoint(root / "c1", save, overwrite=True)
    assert (save / "world.sav").read_bytes() == before


def test_restore_existing_needs_overwrite(tmp_path):
    save = make_save(tmp_path / "df")
    root = tmp_path / "cp"
    create_checkpoint(save, root, "c1")
    dest = tmp_path / "df" / "data" / "save" / "restored"
    restore_checkpoint(root / "c1", dest)
    assert (dest / "world.sav").is_file()
    with pytest.raises(CheckpointError, match="overwrite"):
        restore_checkpoint(root / "c1", dest)


def test_list_reports_corrupt_entries(tmp_path):
    save = make_save(tmp_path / "df")
    root = tmp_path / "cp"
    create_checkpoint(save, root, "good")
    bad = root / "bad"
    bad.mkdir()
    (bad / "manifest.json").write_text("{not json")
    listed = {e["name"]: e for e in list_checkpoints(root)}
    assert listed["good"]["ok"] is True
    assert listed["good"]["file_count"] == 4
    assert listed["bad"]["ok"] is False
    assert "error" in listed["bad"]
    assert list_checkpoints(tmp_path / "missing") == []


# -- scheduled live checkpoints (2026-12-13) -------------------
# The live save was lost when the DF tree vanished because
# nothing scheduled R2-29 checkpoints for live. These pin the
# scheduled mechanism: dedupe, bounded retention that never
# touches manual checkpoints, torn-copy refusal, latest restore.

from datetime import datetime, timedelta, timezone  # noqa: E402

from dfagent_harness.checkpoints import (  # noqa: E402
    create_live_checkpoint, latest_live_checkpoint,
    prune_live_checkpoints, restore_latest_live_checkpoint)

_T0 = datetime(2026, 12, 13, tzinfo=timezone.utc)


def _live(tmp_path, world=b"world-v1", minutes=0, keep=8):
    save = tmp_path / "df" / "data" / "save" / \
        "region2-00125-04-01"
    if not save.is_dir():
        save = make_save(tmp_path / "df")
    (save / "world.sav").write_bytes(world)
    root = tmp_path / "state" / "checkpoints"
    return save, root, create_live_checkpoint(
        save, root, keep=keep, now=_T0 + timedelta(minutes=minutes))


def test_live_checkpoint_created_verified_and_deduped(tmp_path):
    save, root, first = _live(tmp_path)
    assert first["created"] is True
    assert verify_checkpoint(root / first["name"])["kind"] == \
        "live-auto"
    again = create_live_checkpoint(
        save, root, now=_T0 + timedelta(minutes=30))
    assert again["created"] is False
    assert again["name"] == first["name"]
    assert len(list_checkpoints(root)) == 1


def test_live_checkpoint_retention_bounded_manual_kept(tmp_path):
    save, root, _first = _live(tmp_path, keep=3)
    create_checkpoint(save, root, "before-siege")
    for i in range(1, 6):
        _s, _r, result = _live(
            tmp_path, world=f"world-v{i + 1}".encode(),
            minutes=i * 30, keep=3)
        assert result["created"] is True
    names = {e["name"] for e in list_checkpoints(root)}
    assert "before-siege" in names  # manual: never pruned
    live = [n for n in names if n.startswith("live-")]
    assert len(live) == 3
    latest = latest_live_checkpoint(root)
    assert latest is not None
    assert latest[1]["name"] == max(live)


def test_live_checkpoint_retention_keeps_corrupt(tmp_path):
    save, root, first = _live(tmp_path, keep=1)
    (root / first["name"] / "save" / "world.sav").write_bytes(
        b"corrupt")
    _s, _r, second = _live(tmp_path, world=b"world-v2",
                           minutes=30, keep=1)
    assert second["kept_corrupt"] == [first["name"]]
    assert (root / first["name"]).is_dir()


def test_live_checkpoint_bad_keep_refused(tmp_path):
    save = make_save(tmp_path / "df")
    for keep in (0, -1, 101, True, "8", None):
        with pytest.raises(CheckpointError, match="keep"):
            create_live_checkpoint(save, tmp_path / "cp", keep=keep)
        with pytest.raises(CheckpointError, match="keep"):
            prune_live_checkpoints(tmp_path / "cp", keep=keep)


def test_restore_latest_live_checkpoint(tmp_path):
    _live(tmp_path)
    _s, root, second = _live(tmp_path, world=b"world-v2",
                             minutes=30)
    dest = tmp_path / "newdf" / "data" / "save" / \
        "region2-00125-04-01"
    manifest = restore_latest_live_checkpoint(root, dest)
    assert manifest["name"] == second["name"]
    assert (dest / "world.sav").read_bytes() == b"world-v2"
    with pytest.raises(CheckpointError, match="no live-auto"):
        restore_latest_live_checkpoint(tmp_path / "empty", dest)


def test_daemon_config_live_checkpoint_validation():
    from dfagent_harness.daemon import DaemonConfig
    assert DaemonConfig().live_checkpoint_keep == 8
    assert DaemonConfig(live_checkpoint_keep=0) \
        .live_checkpoint_keep == 0
    for kwargs in ({"live_checkpoint_keep": -1},
                   {"live_checkpoint_keep": True},
                   {"live_checkpoint_keep": "8"},
                   {"live_checkpoint_interval": 1},
                   {"live_checkpoint_interval": "x"}):
        with pytest.raises(ValueError):
            DaemonConfig(**kwargs)


def test_live_checkpoint_torn_copy_discarded(tmp_path, monkeypatch):
    """A save landing mid-copy must not be stored under a
    verified manifest: the checkpoint is discarded loudly."""
    import dfagent_harness.checkpoints as cp
    save = make_save(tmp_path / "df")
    root = tmp_path / "state" / "checkpoints"
    real = cp.create_checkpoint

    def mutating(*args, **kwargs):
        manifest = real(*args, **kwargs)
        (save / "world.sav").write_bytes(b"landed-mid-copy")
        return manifest

    monkeypatch.setattr(cp, "create_checkpoint", mutating)
    with pytest.raises(CheckpointError, match="discarded"):
        create_live_checkpoint(save, root, now=_T0)
    assert list_checkpoints(root) == []
