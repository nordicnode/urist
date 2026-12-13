"""Scratch disk guard: prune old scratch DF trees/state and
thin inherited dated save backups, never live/proofs/
scenario/retired/young/occupied.

Fixture shapes are live-grounded (sampled 2026-12-12):
scratch/<track>/{df,state,stack.json,results.json},
~/.config/df-agent-harness-scratch-<track>/ state dirs, live
state df-agent-harness-scratch-s2 plus its .retired-*
archive, and inside scratch df/ trees ~150 save folders
named like gen2-region7-00332-0-00334-07-15 / region4 /
current (no world.sav, only .dat files) /
region2-00125-04-12-dead-00129-05-26. DF binaries are
hardlinked between scratch copies.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import prune_scratch as ps  # noqa: E402

NOW = time.time()
OLD = NOW - 30 * 86400


def _tree(path: Path, age_s: float = OLD) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "blob.bin").write_bytes(b"x" * 1024)
    os.utime(path / "blob.bin", (age_s, age_s))
    os.utime(path, (age_s, age_s))
    return path


@pytest.fixture()
def layout(tmp_path):
    scratch = tmp_path / "scratch"
    config = tmp_path / "config"
    live_state = config / "df-agent-harness-scratch-s2"
    _tree(live_state)
    live_df = tmp_path / "third_party" / "df_47_05"
    _tree(live_df)
    proc = tmp_path / "proc"
    proc.mkdir()
    return scratch, config, live_state, live_df, proc


def _pruner(layout, **kwargs):
    scratch, config, live_state, live_df, proc = layout
    return ps.ScratchPruner(
        scratch, config, live_state, proc_root=proc,
        live_df_dir=live_df, now=NOW, **kwargs)


def test_old_scratch_df_and_state_pruned_evidence_kept(layout):
    scratch, config, *_ = layout
    entry = scratch / "old-track"
    save = _tree(entry / "df" / "data" / "save" / "region1")
    (save / "world.sav").write_bytes(b"w" * 2048)
    os.utime(save / "world.sav", (OLD, OLD))
    _tree(entry / "state")
    (entry / "results.json").write_text("{}")
    os.utime(entry / "results.json", (OLD, OLD))
    _tree(config / "df-agent-harness-scratch-oldtrack")
    result = _pruner(layout).execute()
    assert not (entry / "df").exists()
    assert not (entry / "state").exists()
    assert (entry / "results.json").is_file()  # evidence kept
    assert not (config / "df-agent-harness-scratch-oldtrack") \
        .exists()
    assert result["reclaimable_bytes"] > 0


def test_never_live_retired_young_or_protected(layout):
    scratch, config, live_state, live_df, _proc = layout
    _tree(scratch / "young-track" / "df", age_s=NOW - 3600)
    _tree(scratch / "retired-fort" / "df")
    _tree(scratch / "crash-evidence" / "state")
    _tree(config / "df-agent-harness-scratch-s2"
          ".retired-morulethad-20261211")
    # A scratch entry that IS the live tree via overlap:
    _tree(scratch / "sneaky" / "df")
    plan = _pruner(layout).plan()
    doomed = {r["path"] for r in plan["delete"]}
    assert str(scratch / "sneaky" / "df") in doomed
    assert len(doomed) == 1
    assert live_state.is_dir() and live_df.is_dir()
    reasons = " ".join(r["reason"] for r in plan["keep"])
    assert "too young" in reasons
    assert "protected name" in reasons


def test_occupied_tree_kept(layout, tmp_path):
    scratch, _config, _ls, _ld, proc = layout
    df = _tree(scratch / "running-track" / "df")
    pid_dir = proc / "4242"
    pid_dir.mkdir()
    (pid_dir / "cwd").symlink_to(df)
    plan = _pruner(layout).plan()
    assert plan["delete"] == []
    assert "occupied by running pid 4242" in \
        plan["keep"][0]["reason"]


def test_symlink_candidate_kept(layout, tmp_path):
    scratch, *_ = layout
    real = _tree(tmp_path / "elsewhere")
    entry = scratch / "link-track"
    entry.mkdir(parents=True)
    (entry / "df").symlink_to(real)
    plan = _pruner(layout).plan()
    assert plan["delete"] == []
    assert real.is_dir()


def test_banned_roots_refused(layout, tmp_path):
    scratch, config, live_state, live_df, proc = layout
    for banned in ("proof", "scenario-saves", "saves-clean",
                   "third_party"):
        with pytest.raises(ValueError, match="refusing root"):
            ps.ScratchPruner(
                tmp_path / banned / "scratch", config,
                live_state, proc_root=proc, live_df_dir=live_df,
                now=NOW)


def test_bad_min_age_refused(layout):
    with pytest.raises(ValueError, match="min_age_days"):
        _pruner(layout, min_age_days=-1)
    with pytest.raises(ValueError, match="min_age_days"):
        _pruner(layout, min_age_days=True)


def test_dry_run_deletes_nothing(layout):
    scratch, *_ = layout
    _tree(scratch / "old-track" / "df")
    plan = _pruner(layout).plan()
    assert len(plan["delete"]) == 1
    assert (scratch / "old-track" / "df").is_dir()


def _save(df_dir: Path, name: str, age_days: float,
          size: int = 4096) -> Path:
    """A save folder in the real shape: world.sav + art .dat
    files, dated by world.sav mtime."""
    folder = df_dir / "data" / "save" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "world.sav").write_bytes(b"w" * size)
    (folder / "art_image-0.dat").write_bytes(b"a" * 512)
    when = NOW - age_days * 86400
    os.utime(folder / "world.sav", (when, when))
    os.utime(folder, (when, when))
    return folder


def _young_df_with_saves(scratch: Path, entry: str) -> Path:
    """A df/ tree too young for whole-tree prune (newest save
    4d < 7d) carrying inherited dated backups."""
    df = scratch / entry / "df"
    df.mkdir(parents=True)
    # Newest 3 ordinary saves: retained.
    _save(df, "gen2-region7-00332-01-15", 4)
    _save(df, "gen2-region7-00332-0-00341-04-05", 5)
    _save(df, "food-zok-20261212", 6)
    # Older dated backups: thinned.
    _save(df, "gen2-region7-00332-0-00334-07-15", 8)
    _save(df, "region4-00440-01-15", 9)
    _save(df, "region4", 10)
    # current: no world.sav in the real trees, only .dat.
    current = df / "data" / "save" / "current"
    current.mkdir(parents=True)
    (current / "art_image-8.dat").write_bytes(b"a" * 128)
    # Protected-marker save, no world.sav (real shape).
    dead = df / "data" / "save" \
        / "region2-00125-04-12-dead-00129-05-26"
    dead.mkdir(parents=True)
    (dead / "world.sav").write_bytes(b"w" * 4096)
    when = NOW - 20 * 86400
    os.utime(dead / "world.sav", (when, when))
    return df


def test_young_tree_saves_thinned_newest_kept(layout):
    scratch, *_ = layout
    df = _young_df_with_saves(scratch, "recent-track")
    (scratch / "recent-track" / "results.json") \
        .write_text("{}")
    result = _pruner(layout).execute()
    save_root = df / "data" / "save"
    assert df.is_dir()  # tree kept whole (too young)
    assert (scratch / "recent-track" / "results.json") \
        .is_file()
    for kept in ("gen2-region7-00332-01-15",
                 "gen2-region7-00332-0-00341-04-05",
                 "food-zok-20261212", "current",
                 "region2-00125-04-12-dead-00129-05-26"):
        assert (save_root / kept).is_dir(), kept
    for thinned in ("gen2-region7-00332-0-00334-07-15",
                    "region4-00440-01-15", "region4"):
        assert not (save_root / thinned).exists(), thinned
    kinds = [r["kind"] for r in result["delete"]]
    assert kinds == ["save"] * 3
    assert result["reclaimable_bytes"] == 3 * (4096 + 512)
    assert result["save_keep_reasons"]["current"] == 1
    assert result["save_keep_reasons"]["protected name"] == 1
    assert result["save_keep_reasons"][
        "retained newest saves"] == 3


def test_young_saves_beyond_retention_kept(layout):
    scratch, *_ = layout
    df = scratch / "active-track" / "df"
    df.mkdir(parents=True)
    for i in range(5):
        _save(df, f"region1-0012{i}-01-15", 1 + i * 0.1)
    plan = _pruner(layout).plan()
    assert plan["delete"] == []
    assert plan["save_keep_reasons"]["too young"] == 2


def test_occupied_and_protected_trees_not_thinned(layout):
    scratch, _config, _ls, _ld, proc = layout
    df = _young_df_with_saves(scratch, "running-track")
    pid_dir = proc / "4242"
    pid_dir.mkdir()
    (pid_dir / "cwd").symlink_to(df)
    _young_df_with_saves(scratch, "scenario-gen-df")
    plan = _pruner(layout).plan()
    assert plan["delete"] == []
    reasons = " ".join(r["reason"] for r in plan["keep"])
    assert "occupied by running pid 4242" in reasons
    assert "protected name" in reasons


def test_df_tree_ages_out_before_state(layout):
    scratch, config, *_ = layout
    eight_days = NOW - 8 * 86400
    _tree(scratch / "week-old" / "df", age_s=eight_days)
    _tree(scratch / "week-old" / "state", age_s=eight_days)
    _tree(config / "df-agent-harness-scratch-weekold",
          age_s=eight_days)
    result = _pruner(layout).execute()
    assert not (scratch / "week-old" / "df").exists()
    assert (scratch / "week-old" / "state").is_dir()
    assert (config / "df-agent-harness-scratch-weekold") \
        .is_dir()
    assert [r["kind"] for r in result["delete"]] == ["tree"]


def test_checkpoints_never_pruned(layout):
    scratch, config, *_ = layout
    state = _tree(scratch / "ckpt-track" / "state")
    ckpt = state / "checkpoints" / "live-20261213-022835"
    ckpt.mkdir(parents=True)
    (ckpt / "world.sav").write_bytes(b"w" * 2048)
    cfg = _tree(config / "df-agent-harness-scratch-ckpt")
    (cfg / "checkpoints").mkdir()
    (cfg / "checkpoints" / "manifest.json") \
        .write_text("{}")
    plan = _pruner(layout).plan()
    assert plan["delete"] == []
    reasons = " ".join(r["reason"] for r in plan["keep"])
    assert reasons.count("checkpoints/") == 2


def test_hardlinked_files_not_counted_reclaimable(
        layout, tmp_path):
    scratch, *_ = layout
    df = _tree(scratch / "old-track" / "df")
    # DF binaries are hardlinked between scratch copies:
    # deleting this tree frees nothing for the shared file.
    shared = tmp_path / "elsewhere" / "Dwarf_Fortress"
    shared.parent.mkdir()
    shared.write_bytes(b"b" * 100000)
    libs = df / "libs"
    libs.mkdir()
    os.link(shared, libs / "Dwarf_Fortress")
    os.utime(df, (OLD, OLD))  # adding libs/ touched the dir
    plan = _pruner(layout).plan()
    assert len(plan["delete"]) == 1
    assert plan["reclaimable_bytes"] == 1024  # blob.bin only
    _pruner(layout).execute()
    assert shared.is_file()
    assert shared.stat().st_size == 100000


def test_delete_time_recheck_refuses_stale_save(layout):
    scratch, *_ = layout
    df = _young_df_with_saves(scratch, "recent-track")
    pruner = _pruner(layout)
    stale = pruner.plan()
    assert len(stale["delete"]) == 3
    # The oldest backup becomes the newest save after the
    # plan (track resumed from it): delete must refuse it.
    save = df / "data" / "save" / "region4"
    os.utime(save / "world.sav", (NOW, NOW))
    pruner.plan = lambda: stale
    result = pruner.execute()
    assert save.is_dir()
    assert [r["path"] for r in result["refused"]] == [str(save)]


def test_bad_save_params_refused(layout):
    for bad in (0, -1, True, "3", 2.5):
        with pytest.raises(ValueError, match="save_keep"):
            _pruner(layout, save_keep=bad)
    with pytest.raises(ValueError, match="df_min_age_days"):
        _pruner(layout, df_min_age_days=-1)
    with pytest.raises(ValueError, match="save_min_age_days"):
        _pruner(layout, save_min_age_days=True)
    # NaN comparisons are all False: it would disable the
    # age guard entirely if accepted.
    with pytest.raises(ValueError, match="min_age_days"):
        _pruner(layout, min_age_days=float("nan"))
    with pytest.raises(ValueError, match="df_min_age_days"):
        _pruner(layout, df_min_age_days=float("inf"))


def test_default_live_df_dir_shape():
    live = ps.default_live_df_dir()
    assert live.parts[-2:] == ("third_party", "df_47_05")
