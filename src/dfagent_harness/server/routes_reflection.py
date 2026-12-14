"""Reflection routes (R2-28): lessons distilled outside the tick.

GET reads the assessment + lessons + runs; POST /run forces (or
threshold-checks) one pass in the HTTP thread -- never the
planner tick. The daemon's own reflection thread is the
periodic path; this route is the on-demand one.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Optional

from .context import ServerContext
from .helpers import _error, _json


def _state_dir(ctx: ServerContext) -> Path:
    from ..daemon import default_state_dir
    return ctx.daemon.state_dir if ctx.daemon is not None \
        else default_state_dir()


def _call(handler: BaseHTTPRequestHandler, fn: Any) -> None:
    from ..reflection import ReflectionError
    try:
        result = fn()
    except ReflectionError as exc:
        _error(handler, 400, "BAD_REQUEST", str(exc))
    else:
        _json(handler, 200, result)


def reflection_read(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    from ..reflection import read_reflection
    unknown = sorted(set(query) - {"threshold"})
    if unknown:
        _error(handler, 400, "BAD_REQUEST",
               f"unknown reflection filters {unknown}")
        return
    raw = query.get("threshold", [None])[0]
    if raw is None:
        _call(handler, lambda: read_reflection(_state_dir(ctx)))
        return
    try:
        threshold = int(raw)
    except ValueError:
        _error(handler, 400, "BAD_REQUEST",
               f"threshold must be an int, got {raw!r}")
        return
    _call(handler,
          lambda: read_reflection(_state_dir(ctx), threshold))


def reflection_run(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    from ..reflection import DEFAULT_THRESHOLD, reflect
    if body is None:
        body = {}
    if not isinstance(body, dict) \
            or set(body) - {"force", "threshold"}:
        _error(handler, 400, "BAD_REQUEST",
               "reflection run body must be an object with "
               "optional force/threshold")
        return
    synthesize_fn = None
    getter = getattr(ctx.daemon, "_reflection_synthesize_fn",
                     None) if ctx.daemon is not None else None
    if callable(getter):
        synthesize_fn = getter()
    _call(handler, lambda: reflect(
        _state_dir(ctx), force=body.get("force", False),
        threshold=body.get("threshold", DEFAULT_THRESHOLD),
        synthesize_fn=synthesize_fn))
