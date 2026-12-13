"""Scratch disk guard (2026-12-13): prune old scratch DF
trees/state, never live/proofs/scenario/retired/young/occupied.

Fixture shapes are live-grounded: scratch/<track>/{df,state,
stack.json,results.json} and ~/.config/df-agent-harness-
scratch-<track>/ state dirs, live state
df-agent-harness-scratch-s2 plus its .retired-* archive.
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
