"""HAL decider routes (hal-decider-bridge, Shape B).

- ``POST /v1/decider/decision``: HAL (or the decider worker)
  submits one decision into the daemon's one-slot inbox. Bearer
  token, same auth as the other control endpoints (the handler
  enforces it before dispatch). A newer decision overwrites an
  older unconsumed one; a daemon restart drops the inbox.
- ``GET /v1/decider/prompt``: the exact prompt the model WOULD
  have seen for the current tick (system prompt + catalog +
  snapshot text) — pure text assembly, no provider call — so HAL
  decides on identical input and the coordinator can audit
  parity against ``ModelDecider._prompt``.

Neither route calls FreeInference or Free Pi. The prompt route
builds its prompt from a throwaway ModelDecider (construction
reads no credential file; _catalog / _prompt are pure text).
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler
from typing import Any, Optional

from ..decision_llm import (
    EXTERNAL_DECIDER_INBOX,
    ModelDecider,
    prompt_budget_report,
    validate_decision_body,
)
from .context import ServerContext
from .helpers import (_error, _json, _snapshot_cache_age_s,
                      _snapshot_cache_stale)

#: The prompt-assembly decider, built once: the catalog is
#: static per code version, so rebuilding it per request would
#: pay the full compaction every 5 minutes for nothing. It is
#: never used to call a provider — only _catalog() / _prompt().
_PROMPT_DECIDER: ModelDecider | None = None


def _prompt_decider() -> ModelDecider:
    global _PROMPT_DECIDER
    if _PROMPT_DECIDER is None:
        _PROMPT_DECIDER = ModelDecider(None)
    return _PROMPT_DECIDER


def decider_decision(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # The handler already rejected a non-dict JSON body; an
    # absent body (no Content-Length) reads as {} and fails the
    # shape check below, never as a stored empty decision.
    try:
        entry = validate_decision_body(body)
    except ValueError as exc:
        _error(handler, 400, "BAD_REQUEST", str(exc))
        return
    replaced_entry = EXTERNAL_DECIDER_INBOX.submit_replacing(entry)
    if replaced_entry is not None:
        # The overwritten decision never runs; journal what was
        # dropped (R3-P2-11) instead of leaving only the
        # replaced flag in this response. Best-effort, like
        # routes_actions' memory events: a journal failure
        # never breaks the submit.
        try:
            journal = getattr(ctx.daemon, "journal", None) \
                if ctx.daemon is not None else None
            if journal is not None:
                names = ", ".join(
                    str(a.get("action"))
                    for a in replaced_entry.get("actions") or []
                    if isinstance(a, dict))
                journal.log_event(
                    "hal_decision_replaced",
                    (f"unconsumed decision from snapshot tick "
                     f"{replaced_entry.get('base_snapshot_tick')} "
                     f"overwritten before it ran; dropped "
                     f"action(s): {names or '(none)'}")[:300],
                    tick=entry["base_snapshot_tick"])
        except Exception:  # noqa: BLE001 - journaling never breaks
            pass
    _json(handler, 200, {
        "ok": True,
        "base_snapshot_tick": entry["base_snapshot_tick"],
        "base_loop_tick": entry["base_loop_tick"],
        "actions": len(entry["actions"]),
        "replaced": replaced_entry is not None,
    })


def decider_prompt(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # The prompt is the CURRENT tick's: the daemon's last
    # assembled snapshot (the same text the live decider gets),
    # not a fresh collect — a fresh collect would take 30-40 s
    # and answer a different tick than the loop is on.
    if ctx.daemon is None:
        _error(handler, 503, "NO_DAEMON",
               "decider prompt needs the daemon (its last snapshot)")
        return
    cached = getattr(ctx.daemon, "_last_http_snapshot", None)
    if (not isinstance(cached, dict)
            or not isinstance(cached.get("snap"), dict)):
        _error(handler, 503, "NO_SNAPSHOT",
               "no assembled snapshot yet; wait for a planner tick")
        return
    # Stale-cache guard (snapshot-section-starvation,
    # 2026-12-08): the prompt IS the decider's input, so a
    # cache past SNAPSHOT_CACHE_MAX_AGE_S must not be handed
    # out as the current tick — live, the same tick was served
    # across multiple 5-minute visits (age 889.6 s) and the
    # decider re-acted on it. NO_SNAPSHOT is the worker's
    # retryable code: it waits for a fresh tick (or triggers
    # the snapshot route's fresh collect, which restashes the
    # cache) instead of deciding on a duplicate.
    if _snapshot_cache_stale(cached):
        _age = _snapshot_cache_age_s(cached)
        _error(handler, 503, "NO_SNAPSHOT",
               "the cached snapshot is stale; wait for a fresh "
               "planner tick",
               {"stale": True,
                "snapshot_age_s": (round(_age, 1)
                                   if _age is not None else None),
                "snapshot_tick": cached.get("tick")})
        return
    snap = cached["snap"]
    text = snap.get("text")
    if not isinstance(text, str) or not text.strip():
        _error(handler, 503, "NO_SNAPSHOT",
               "the last snapshot carries no text")
        return
    tick = cached.get("tick")
    decider = _prompt_decider()
    catalog_text, omitted = decider._catalog()
    if omitted:
        # Parity with ModelDecider.decide: an incomplete catalog
        # is a catalog_incomplete failure before any prompt is
        # built, so there is no prompt to serve — not a prompt
        # with a hole in it.
        _error(handler, 503, "CATALOG_INCOMPLETE",
               "catalog omits actions; no prompt to serve",
               {"omitted": sorted(omitted)})
        return
    # RR4-7 budget parity with ModelDecider.decide: an
    # over-budget prompt is refused, not served, and every
    # served prompt carries its measured token cost by part.
    budget = prompt_budget_report(catalog_text, text)
    if not (budget["within_catalog_budget"]
            and budget["within_prompt_budget"]):
        _error(handler, 503, "CATALOG_OVER_BUDGET",
               "prompt over token budget; no prompt to serve",
               {"prompt_budget": budget})
        return
    messages = decider._prompt(catalog_text, text, tick)
    _json(handler, 200, {
        "messages": messages,
        "system": messages[0]["content"],
        "user": messages[1]["content"],
        "snapshot_tick": tick,
        "snapshot_age_s": round(
            _snapshot_cache_age_s(cached) or 0.0, 1),
        "loop_tick": cached.get("loop_tick"),
        "catalog_omitted": omitted,
        "prompt_budget": budget,
        "inbox_waiting": EXTERNAL_DECIDER_INBOX.waiting(),
        "decider_loop_tick": EXTERNAL_DECIDER_INBOX.loop_tick,
    })
