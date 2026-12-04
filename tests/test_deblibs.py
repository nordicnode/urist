"""Offline tests for dfagent_harness.deblibs — the single source of
truth for the extracted-deblibs LD_LIBRARY_PATH.

Regression: a hand-written ldpath file went stale omitting
libglu1-mesa + libgl1, and a post-replacement scratch relaunch died
on libGLU.so.1 (2026-12-04). These tests pin the package list, the
launch-time assembly from dirs that exist, and the fact that no
launcher reads a hand-written ldpath file any more.
"""
from __future__ import annotations

import importlib.util
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import deblibs  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def _tree(tmp_path, pkgs=None):
    base = tmp_path / "scratch" / "deblibs"
    for pkg in (deblibs.DEBLIB_PACKAGES if pkgs is None else pkgs):
        (base / pkg / "usr" / "lib" / "x86_64-linux-gnu").mkdir(
            parents=True)
    return base


def test_package_list_has_all_six_in_order():
    assert deblibs.DEBLIB_PACKAGES == (
        "libsdl1.2debian",
        "libsdl-image1.2",
        "libsdl-ttf2.0-0",
        "libgtk2.0-0t64",
        "libglu1-mesa",
        "libgl1",
    )


def test_path_includes_all_six_packages(tmp_path, monkeypatch):
    _tree(tmp_path)
    monkeypatch.delenv("LD_LIBRARY_PATH", raising=False)
    ld = deblibs.deblibs_ld_library_path(tmp_path)
    assert ld is not None
    for pkg in deblibs.DEBLIB_PACKAGES:
        assert str(tmp_path / "scratch" / "deblibs" / pkg
                   / "usr" / "lib" / "x86_64-linux-gnu") in ld
    # libglu1-mesa + libgl1 are the two the stale file omitted.
    assert "libglu1-mesa" in ld
    assert "libgl1" in ld


def test_path_none_when_absent(tmp_path):
    assert deblibs.deblibs_ld_library_path(tmp_path) is None


def test_path_partial_extraction(tmp_path):
    _tree(tmp_path, pkgs=("libsdl1.2debian",))
    ld = deblibs.deblibs_ld_library_path(tmp_path)
    assert ld is not None
    assert "libsdl1.2debian" in ld
    assert "libgl1" not in ld


def test_path_preserves_existing_ld_library_path(tmp_path, monkeypatch):
    _tree(tmp_path)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/extra/lib")
    ld = deblibs.deblibs_ld_library_path(tmp_path)
    assert ld.endswith(":/opt/extra/lib")


def test_reload_fort_reexports_same_package_list():
    spec = importlib.util.spec_from_file_location(
        "reload_fort", ROOT / "scripts" / "reload_fort.py")
    reload_fort = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reload_fort)
    # Same object, not a copy: one list, one place to update.
    assert reload_fort._DEBLIB_PKGS is deblibs.DEBLIB_PACKAGES


def test_recover_sh_package_list_matches():
    # recover.sh cannot import Python, so it keeps a bash-side copy
    # of the list — but it must be the same list. Parse the single
    # DEBLIB_PKGS assignment (used for both its extraction loop and
    # its LD_LIBRARY_PATH assembly) and compare.
    text = (ROOT / "scripts" / "recover.sh").read_text()
    m = re.search(r'^\s*DEBLIB_PKGS="([^"]+)"', text, re.M)
    assert m, "recover.sh has no DEBLIB_PKGS assignment"
    assert tuple(m.group(1).split()) == deblibs.DEBLIB_PACKAGES


def test_no_launcher_reads_a_hand_written_ldpath_file():
    # The stale file was a second copy of this list. No .py or .sh
    # in the repo may reference a hand-written ldpath file any more
    # (this test file itself is excluded: it names the pattern).
    # Walk with pruning: .venv / scratch hold thousands of files
    # that are not repo code.
    hits = []
    skip = {".git", ".venv", "scratch", "__pycache__", "third_party"}
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in skip]
        for name in filenames:
            if not (name.endswith(".py") or name.endswith(".sh")):
                continue
            path = Path(dirpath) / name
            if path.resolve() == Path(__file__).resolve():
                continue
            if "ldpath.txt" in path.read_text(errors="ignore"):
                hits.append(str(path.relative_to(ROOT)))
    assert hits == []
