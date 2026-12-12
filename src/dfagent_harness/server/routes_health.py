from __future__ import annotations

import os
from http.server import BaseHTTPRequestHandler
from typing import Any, Optional

from .context import ServerContext
from .helpers import _error, _json
from ..actions import get_paused
from ..planner import state_summary
from ..read_safety import ReadRefused


def health(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # Never block on rpc_lock (T3 row 6): a long RPC call
    # (or a slow client) used to stall /v1/health for
    # seconds. Try the lock; when it is held, fall back to
    # the poller's last state and say busy, so a caller can
    # tell "game up, just busy" from "game down".
    version: dict[str, Any] = {}
    reachable = False
    busy = False
    if ctx.client is not None:
        if ctx.rpc_lock.acquire(blocking=False):
            try:
                version = ctx.client.get_version()
                reachable = True
            except Exception:
                reachable = False
            finally:
                ctx.rpc_lock.release()
        elif ctx.poller is not None \
                and ctx.poller.last_state is not None:
            version = (ctx.poller.last_state.get("meta") or {}).get(
                "version") or {}
            reachable = True
            busy = True
        else:
            busy = True
    elif ctx.poller is not None and ctx.poller.last_state is not None:
        version = (ctx.poller.last_state.get("meta") or {}).get(
            "version") or {}
        reachable = True
    # H10: the tick-watch state, from the daemon's cached snapshot
    # only — this handler must never make an RPC read or block on
    # the RPC lock (a concurrent quicksave answers busy instead),
    # so a daemon without the detector (older fakes in tests)
    # reads as "not stagnant", never as an error.
    tick_stagnant = False
    stagnant_seconds = None
    last_tick = None
    guard_engaged = False
    guard_frozen_tick = None
    guard_engaged_seconds = None
    status_fn = getattr(ctx.daemon, "tick_watch_status", None) \
        if ctx.daemon is not None else None
    if callable(status_fn):
        try:
            watch = status_fn() or {}
        except Exception:  # noqa: BLE001 - health must answer
            watch = {}
        tick_stagnant = bool(watch.get("tick_stagnant", False))
        stagnant_seconds = watch.get("stagnant_seconds")
        last_tick = watch.get("last_tick")
        guard_engaged = bool(watch.get("guard_engaged", False))
        guard_frozen_tick = watch.get("guard_frozen_tick")
        guard_engaged_seconds = watch.get("guard_engaged_seconds")
    # Identity: which daemon is answering. `dfh status` only
    # reports health ok when the answering daemon is THIS state
    # dir's daemon — without pid/state_dir here, a second state
    # dir configured for the same port reported the first
    # daemon's health as its own (running:false, health.ok:true).
    # Localhost-only bind; a local caller can read the same from
    # /proc/<pid>/cmdline. A daemon fake without a real state
    # dir reports None, never a stringified mock.
    # VG-1 startup state: health binds before init finishes
    # and must say starting honestly (ready/phase/elapsed),
    # never plain ok-as-ready. No daemon / fake without
    # startup_status: a standalone server is ready by
    # construction. A raising/garbage status fails closed
    # (starting, phase unknown), matching the route gate.
    startup: dict[str, Any] = {"ready": True, "starting": False,
                               "phase": "ready", "error": None,
                               "elapsed_s": None}
    startup_fn = getattr(ctx.daemon, "startup_status", None) \
        if ctx.daemon is not None else None
    if callable(startup_fn):
        try:
            got = startup_fn()
        except Exception:  # noqa: BLE001 - health must answer
            got = None
        if isinstance(got, dict):
            startup = {
                "ready": got.get("ready") is True,
                "starting": got.get("starting") is True,
                "phase": got.get("phase")
                if isinstance(got.get("phase"), str) else "unknown",
                "error": got.get("error")
                if isinstance(got.get("error"), str) else None,
                "elapsed_s": got.get("elapsed_s")
                if isinstance(got.get("elapsed_s"), (int, float))
                and not isinstance(got.get("elapsed_s"), bool)
                else None,
            }
        else:
            startup = {"ready": False, "starting": True,
                       "phase": "unknown", "error": None,
                       "elapsed_s": None}
    raw_state_dir = getattr(ctx.daemon, "state_dir", None) \
        if ctx.daemon is not None else None
    state_dir = str(raw_state_dir) if isinstance(
        raw_state_dir, (str, os.PathLike)) else None
    _json(handler, 200, {
        "ok": True,
        "daemon": "dfh/phase4",
        "pid": os.getpid(),
        "state_dir": state_dir,
        "df_reachable": reachable,
        "version": version,
        "busy": busy,
        "tick_stagnant": tick_stagnant,
        "tick_stagnant_seconds": stagnant_seconds,
        "tick_stagnant_last_tick": last_tick,
        "tick_guard_engaged": guard_engaged,
        "tick_guard_frozen_tick": guard_frozen_tick,
        "tick_guard_engaged_seconds": guard_engaged_seconds,
        "ready": startup["ready"],
        "starting": startup["starting"],
        "startup_phase": startup["phase"],
        "startup_error": startup["error"],
        "startup_elapsed_s": startup["elapsed_s"],
    })

def pause(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # Fresh RPC read of the pause flag (not the poller's
    # cached state, which only updates while paused).
    # Used by run-script pre-flight checks.
    if ctx.client is None:
        _error(handler, 503, "GAME_NOT_RUNNING",
               "no DFHack client")
        return
    try:
        with ctx.rpc_lock:
            paused = get_paused(ctx.client)
        _json(handler, 200, {"paused": paused})
    except Exception as exc:  # noqa: BLE001
        _error(handler, 503, "RPC_ERROR",
               f"pause read failed: {exc}")

def state(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    try:
        state = ctx.get_state()
    except ReadRefused as exc:
        # Read safety: pause could not be verified, so the
        # read was refused (outcome unknown). 503, retryable.
        _error(handler, 503, "READ_REFUSED", str(exc),
               {"error": str(exc)})
        return
    except Exception as exc:  # noqa: BLE001 - game down, etc.
        _error(handler, 503, "GAME_NOT_RUNNING",
               "DFHack RPC is not reachable or state is "
               "unavailable",
               {"error": str(exc)})
        return
    _json(handler, 200, state)

def status(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    try:
        state = ctx.get_state()
    except ReadRefused as exc:
        _error(handler, 503, "READ_REFUSED", str(exc),
               {"error": str(exc)})
        return
    except Exception as exc:  # noqa: BLE001
        _error(handler, 503, "GAME_NOT_RUNNING",
               "DFHack RPC is not reachable",
               {"error": str(exc)})
        return
    s = state_summary(state)
    _json(handler, 200, {
        "paused": s["paused"], "year": s["year"],
        "tick": s["tick"], "population": s["citizens"],
        "animals": s["animals"],
        "threats": len(s["hostiles"]),
        "threat_list": s["hostiles"],
        "food": s["food"], "drink": s["drink"],
        "wood": s["wood"], "stone": s["stone"],
        "seeds": s["seeds"], "barrels": s["barrels"],
        "jobs": len(s["jobs"]),
        "wounded": sum(1 for c in s["citizen_list"]
                       if (c.get("wound_count") or 0) > 0),
        "buildings": s["building_summary"],
        # GLM Tier 2: the poller's last state is returned
        # silently — a caller could not tell a fresh null from a
        # 60s-stale missing stocks section. Freshness names the
        # ages per section (None: never collected) and whether
        # stocks are fresh / stale / missing.
        "freshness": ctx.get_freshness(),
        "meta": {"tick": s["tick"]},
    })