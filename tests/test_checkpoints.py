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
