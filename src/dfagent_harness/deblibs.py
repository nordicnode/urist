"""Extracted deblibs: the single source of truth for their
LD_LIBRARY_PATH.

After a VM replacement the apt-installed SDL/GTK/GL libs are gone
until the system package replay restores them, so DF is launched
with the .debs extracted under ``scratch/deblibs/`` instead (see
``scripts/recover.sh``). The package list lived in three places at
once — ``scripts/reload_fort.py`` (``_DEBLIB_PKGS``), a hand-written
ldpath file under ``scratch/`` read by the embark/scenario
launchers, and an older one inside ``scratch/deblibs/`` — and they
drifted: the ``deblibs/`` copy omitted libglu1-mesa + libgl1, so a
post-replacement scratch relaunch died on ``libGLU.so.1`` until the
path was rebuilt from ``reload_fort.py``'s list (2026-12-04).

There is no second copy in Python any more. Every Python launcher
builds the path from :data:`DEBLIB_PACKAGES` here, at launch time,
from the dirs that actually exist on disk — so adding a package is
one line here and nothing can go stale. (The only other list is
``scripts/recover.sh``'s bash-side copy, which cannot import Python;
``tests/test_deblibs.py`` pins the two equal.) The hand-written
ldpath files under ``scratch/`` are dead and should be deleted, not
regenerated.
"""

from __future__ import annotations

import os
from pathlib import Path

#: The extracted .deb packages DF needs, in launch order. This is
#: the canonical list: ``scripts/recover.sh`` extracts exactly these
#: (its own copy is a bash-side duplicate of this tuple — keep the
#: two in sync), and ``scripts/reload_fort.py`` re-exports it.
DEBLIB_PACKAGES = (
    "libsdl1.2debian",
    "libsdl-image1.2",
    "libsdl-ttf2.0-0",
    "libgtk2.0-0t64",
    "libglu1-mesa",
    "libgl1",
)


def harness_root() -> Path:
    """Repo root, derived from this file (``src/dfagent_harness/``)."""
    return Path(__file__).resolve().parent.parent.parent


def deblibs_ld_library_path(root: Path | None = None) -> str | None:
    """LD_LIBRARY_PATH for the extracted deblibs, or None when they
    are absent (then the system libs are used as-is). Only dirs that
    exist are included, so a partial extraction never breaks the
    launch with a dangling path entry. An existing
    LD_LIBRARY_PATH is preserved after the deblibs dirs.

    ``root`` is the repo root; it defaults to :func:`harness_root`
    and exists so tests can point at a fake deblibs tree.
    """
    base = (root or harness_root()) / "scratch" / "deblibs"
    dirs = []
    for pkg in DEBLIB_PACKAGES:
        d = base / pkg / "usr" / "lib" / "x86_64-linux-gnu"
        if d.is_dir():
            dirs.append(str(d))
    if not dirs:
        return None
    existing = os.environ.get("LD_LIBRARY_PATH")
    return ":".join(dirs) + (f":{existing}" if existing else "")
