"""Cached Lua helper source loading.

Every RPC helper call used to re-read ``json.lua`` (the shared
prelude, ~14 KB) plus the helper file from disk and rebuild the
chunk string. On a planner tick that is dozens of identical reads
(collect sections, placement probes, gather/dig probes), all on
the daemon's Python side while DF's single RPC thread is the
bottleneck being measured — small, but pure waste, and it makes
per-section timing noisier than it needs to be.

The cache is keyed by (path, mtime_ns, size): an edited helper is
picked up on the next call exactly as before (no daemon restart
needed to iterate on Lua), an unedited one is served from memory.
The returned string is byte-identical to a fresh ``read_text()``.
"""

from __future__ import annotations

import threading
from pathlib import Path

_LOCK = threading.Lock()
_CACHE: dict[Path, tuple[int, int, str]] = {}


def load_lua_text(path: Path) -> str:
    """The text of one Lua file, cached until it changes on disk.

    Raises whatever ``stat``/``read_text`` raise for a missing or
    unreadable file — a missing helper is a broken install, never
    a silently empty chunk. A file that changes between the stat
    and the read is cached under the pre-read stamp, so the next
    call re-stats, sees the newer stamp, and re-reads: the cache
    can be one edit stale for at most the call that raced it,
    exactly like the uncached read.
    """
    path = Path(path)
    st = path.stat()
    stamp = (st.st_mtime_ns, st.st_size)
    with _LOCK:
        hit = _CACHE.get(path)
        if hit is not None and hit[0] == stamp[0] \
                and hit[1] == stamp[1]:
            return hit[2]
    text = path.read_text()
    with _LOCK:
        _CACHE[path] = (stamp[0], stamp[1], text)
    return text
