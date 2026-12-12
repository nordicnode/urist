"""Skill-library routes (R2-28): capture and on-demand offering.

GET offers skills/candidates with their evidence (?event=<kind>
pre-fetches promoted skills declared relevant to that event);
POST records a candidate, a further verified success (the second
promotes), or a
failed re-test (a candidate drops). No game read: the evidence
values are the caller's mechanical read from the game, validated
for shape and improvement by dfagent_harness.skills.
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


def _call(handler: BaseHTTPRequestHandler, fn: Any,
           ok_status: int = 200) -> None:
    from ..skills import SkillConflict, SkillError, SkillNotFound
    try:
        result = fn()
    except SkillNotFound as exc:
        _error(handler, 404, "NOT_FOUND", str(exc))
    except SkillConflict as exc:
        _error(handler, 409, "CONFLICT", str(exc))
    except SkillError as exc:
        _error(handler, 400, "BAD_REQUEST", str(exc))
    else:
        _json(handler, ok_status, result)


def skills_list(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    from ..skills import list_skills, prefetch_for_event
    status = query.get("status", [None])[0]
    event = query.get("event", [None])[0]
    unknown = sorted(set(query) - {"status", "event"})
    if unknown:
        _error(handler, 400, "BAD_REQUEST",
               f"unknown skills filters {unknown}")
        return
    if event is not None and status not in (None, "skill"):
        # Pre-fetch offers promoted skills only; asking for
        # candidates by event is a contradiction, not an empty
        # result.
        _error(handler, 400, "BAD_REQUEST",
               "event pre-fetch offers promoted skills only; "
               "drop status or use status=skill")
        return
    def _list() -> dict[str, Any]:
        if event is not None:
            records = prefetch_for_event(_state_dir(ctx), event)
            return {"skills": records, "count": len(records),
                    "event": event}
        records = list_skills(_state_dir(ctx), status)
        return {"skills": records, "count": len(records)}
    _call(handler, _list)


def skill_get(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    from ..skills import get_skill
    name = path[len("/v1/skills/"):]
    _call(handler, lambda: get_skill(_state_dir(ctx), name))


def skill_create(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    from ..skills import record_candidate
    if not isinstance(body, dict):
        _error(handler, 400, "BAD_REQUEST",
               "candidate body must be a JSON object")
        return
    _call(handler,
          lambda: record_candidate(_state_dir(ctx), body), 201)


def _evidence_route(ctx: ServerContext, handler: BaseHTTPRequestHandler,
                    path: str, body: Optional[dict[str, Any]],
                    suffix: str, fn_name: str) -> None:
    from .. import skills
    if not isinstance(body, dict):
        _error(handler, 400, "BAD_REQUEST",
               "evidence body must be a JSON object")
        return
    name = path[len("/v1/skills/"):-len(suffix)]
    fn = getattr(skills, fn_name)
    _call(handler, lambda: fn(_state_dir(ctx), name, body))


def skill_success(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    _evidence_route(ctx, handler, path, body, "/success",
                    "record_success")


def skill_failure(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    _evidence_route(ctx, handler, path, body, "/failure",
                    "record_failure")
