"""On-demand thread-stack diagnostics (planner-first-tick-deadlock).

``GET /v1/debug/threads`` dumps every daemon thread's Python stack
from inside the process (``sys._current_frames``) — no ptrace, no
debugger attach, so it works against the live daemon from SSH
where ``gdb -p`` is blocked by yama ``ptrace_scope=1`` and py-spy
is not installed. Token-auth, like every route except
``/v1/health`` (the Handler enforces the bearer token before
dispatch). Read-only: it takes no lock and touches no game state,
so it answers even while the planner is wedged behind ``rpc_lock``.
"""
from __future__ import annotations

import linecache
import sys
import threading
from http.server import BaseHTTPRequestHandler
from typing import Any, Optional

from .context import ServerContext
from .helpers import _json

_MAX_FRAMES = 40


def _format_frame(frame: Any) -> str:
    """One frame as ``path:lineno in func: source`` (source when the
    line is readable, omitted otherwise — a missing line must never
    fail the dump)."""
    code = frame.f_code
    line = linecache.getline(code.co_filename, frame.f_lineno,
                             frame.f_globals).strip()
    text = (f"{code.co_filename}:{frame.f_lineno} "
            f"in {code.co_name}")
    if line:
        text += f": {line}"
    return text


def threads(ctx: ServerContext, handler: BaseHTTPRequestHandler,
            query: dict[str, list[str]], path: str,
            body: Optional[dict[str, Any]]) -> None:
    # sys._current_frames is a snapshot: a thread that exits mid-dump
    # simply does not appear; a thread object without a live frame
    # (a Thread that never started) is listed with an empty stack.
    frames = sys._current_frames()
    by_ident = {t.ident: t for t in threading.enumerate()}
    out = []
    for ident, frame in sorted(frames.items()):
        thread = by_ident.get(ident)
        stack: list[str] = []
        depth = 0
        while frame is not None and depth < _MAX_FRAMES:
            stack.append(_format_frame(frame))
            frame = frame.f_back
            depth += 1
        # Innermost first (the blocked call on top), py-spy style:
        # the frame the thread is stuck in is the first line, not
        # buried at the end of the list.
        out.append({
            "id": ident,
            "name": thread.name if thread is not None else None,
            "native_id": (thread.native_id
                          if thread is not None else None),
            "daemon": thread.daemon if thread is not None else None,
            "stack": stack,
        })
    _json(handler, 200, {"threads": out})
