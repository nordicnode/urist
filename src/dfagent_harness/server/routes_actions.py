from __future__ import annotations

import time
from http.server import BaseHTTPRequestHandler
from typing import Any, Optional

from .context import ServerContext
from .helpers import KEYSYMS, _action_envelope, _error, _json, _req_int, _req_seq
from ..actions import ActionResult, act
from ..actions import (pause_owner, pause_rpc_lock,
                       popup_resolver, set_paused)
from ..digging import check_dig_box, designation_for_site
from dfhack_rpc.proto import CoreProtocol_pb2 as core
from dfhack_rpc.proto import RemoteFortressReader_pb2 as rfr


def action(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    name = path[len("/v1/actions/"):]
    if ctx.client is None:
        _error(handler, 503, "GAME_NOT_RUNNING",
               "no DFHack client")
        return
    if name in ("lua", "command") and not ctx.allow_raw_actions:
        _error(handler, 403, "BAD_REQUEST",
               f"raw action {name!r} is disabled (start the "
               f"ctx.daemon with ctx.allow_raw_actions to enable it)")
        return
    # The daemon's existing LP-17 resolver is installed for this
    # action: a wait blocked by a fresh announcement popup captures/
    # dismisses it (text recorded first) and proceeds, instead of
    # re-raising on the paused frozen game-tick age. A daemon-less
    # server has no resolver and keeps the old loud failure.
    resolver = (getattr(ctx.daemon, "_resolve_announcement_popup", None)
                if ctx.daemon is not None else None)
    if not callable(resolver):
        resolver = None
    try:
        with ctx.rpc_lock, popup_resolver(resolver), \
                pause_owner("action"), \
                pause_rpc_lock(ctx.rpc_lock):
            result = _dispatch_action(ctx, handler, name, body)
    except ValueError as exc:
        _error(handler, 400, "BAD_REQUEST", str(exc))
        return
    except Exception as exc:  # noqa: BLE001 - transport etc.
        _error(handler, 502, "RPC_ERROR",
               f"action {name!r} failed at the transport",
               {"error": str(exc)})
        return
    _journal_memory_event(ctx, result)
    _json(handler, 200, result)


def _journal_memory_event(ctx: ServerContext,
                          result: Any) -> None:
    """Journal a harness-memory intervention
    (verified-sites-and-gather): a build substituted onto a
    verified alternative site, or a gather refused on a
    picked-out area. The journal is the durable record — the
    live loop's planner path journals the same interventions
    through its decision rows (the result reason carries the
    substitution note), so the HTTP path journals them as
    events instead. Best-effort: a journal failure never breaks
    the action response."""
    if not isinstance(result, dict):
        return
    detail = result.get("detail")
    if not isinstance(detail, dict):
        return
    journal = getattr(ctx.daemon, "journal", None) \
        if ctx.daemon is not None else None
    if journal is None:
        return
    try:
        if detail.get("substituted_from") is not None:
            req = detail.get("substituted_from") or []
            to = detail.get("substituted_to") or []
            verb = "used" if result.get("ok") else "tried"
            journal.log_event(
                "site_substituted",
                f"{result.get('action')}: requested {req} was "
                f"blocked ({detail.get('blocked_reason') or ''}); "
                f"{verb} verified alternative {to}")
        elif (result.get("action") == "designate_gather"
                and detail.get("picked_out") is True):
            journal.log_event(
                "gather_picked_out",
                f"gather area {detail.get('box')} is picked out "
                "— re-designation refused without touching the "
                "game")
    except Exception:  # noqa: BLE001 - best-effort journaling
        pass

def _placement_cache(ctx: ServerContext, handler: BaseHTTPRequestHandler) -> Optional[dict[str, Any]]:
    # The daemon's verified-site cache (kind -> [site, ...]),
    # for the placement-aware build actions' verified-
    # alternative naming. None when the daemon has not
    # derived sites yet — the action then searches fresh.
    if ctx.daemon is None:
        return None
    return getattr(ctx.daemon, "_placement_cache", None)

def _placement_from(ctx: ServerContext, handler: BaseHTTPRequestHandler) -> Optional[tuple[int, int, int]]:
    # The walkable origin (the fort centre) the placement
    # cache's reachability was verified from. None when the
    # cache is missing — the action then cannot verify
    # reachability and says so instead of naming an
    # unverified site.
    cache = _placement_cache(ctx, handler)
    if not cache:
        return None
    frm = cache.get("from")
    return tuple(frm) if frm else None


def _blocked_sites(ctx: ServerContext, handler: BaseHTTPRequestHandler) -> Any:
    # The daemon's blocked-sites memory (verified-sites-and-
    # gather): a repeat build at a recorded blocked site is
    # rebuilt at a verified alternative instead of failing
    # again. None when the daemon has no memory — the action
    # then runs as before.
    if ctx.daemon is None:
        return None
    return getattr(ctx.daemon, "_blocked_sites", None)


def _picked_out(ctx: ServerContext, handler: BaseHTTPRequestHandler) -> Any:
    # The daemon's picked-out-areas memory
    # (verified-sites-and-gather): a repeat gather on a
    # recorded picked-out area fails fast without touching the
    # game. None when the daemon has no memory.
    if ctx.daemon is None:
        return None
    return getattr(ctx.daemon, "_picked_out_areas", None)

def _entrance(ctx: ServerContext, handler: BaseHTTPRequestHandler) -> Optional[tuple[int, int]]:
    # The planned entrance (the daemon's derived dig site stairs),
    # for the §7.2 new-surface gate. None when the daemon has not
    # derived a dig site yet — the gate then fails closed and
    # every surface dig is refused until one exists.
    if ctx.daemon is None:
        return None
    site = getattr(ctx.daemon, "_dig_site", None)
    if not site:
        return None
    stairs = site.get("stairs")
    if not stairs:
        return None
    return (stairs[0], stairs[1])

def _surface_z(ctx: ServerContext) -> Optional[int]:
    # The embark level for the §7.2 / §7.3 dig gates, daemon-owned:
    # the derived dig site's surface_z first, the cached areas'
    # surface_z second. None when the daemon has derived nothing
    # yet — check_dig_box then falls back to the column's ground
    # level for the sky/cavern labels, and the §7.2 gate still
    # fails closed on a missing entrance. A model-supplied
    # surface_z never reaches here (GLM Tier 1: surface_z=999
    # disabled the new-surface check).
    if ctx.daemon is not None:
        site = getattr(ctx.daemon, "_dig_site", None)
        if isinstance(site, dict):
            z = site.get("surface_z")
            if type(z) is int:
                return z
    cached = ctx.spatial_cache.get("areas")
    if isinstance(cached, dict):
        z = cached.get("surface_z")
        if type(z) is int:
            return z
    return None

def _dig_gate(ctx: ServerContext, handler: BaseHTTPRequestHandler,
              box: Any, mode: Any) -> Optional[ActionResult]:
    """The §7.2 / §7.3 dig gates, run here at the route — the
    model-facing chokepoint — with daemon-owned inputs, never
    from the body. Returns None when the box may be designated,
    else the failed ActionResult to return instead of designating.
    mode 'clear' never gates (undesignating opens nothing). A
    malformed box/mode is NOT gated here: act() rejects it
    without designating anything, so there is nothing to gate.
    designate_dig itself takes only box + mode — the gate inputs
    lived on its signature in the first GLM Tier 1 cut and grew
    the model catalog past its pin while making the decider's
    dig rewrite stuff them onto designate_dig decisions (the
    rewrite sniffs the signature for the actions that accept
    them)."""
    if mode == "clear":
        return None
    if (not isinstance(box, (tuple, list)) or len(box) != 6
            or not all(type(v) is int for v in box)
            or not isinstance(mode, str)):
        return None
    verdict = check_dig_box(ctx.client, tuple(box), mode,
                            surface_z=_surface_z(ctx),
                            entrance=_entrance(ctx, handler),
                            allow_new_entrance=False,
                            allow_cavern=False)
    if verdict.get("ok"):
        return None
    return ActionResult(
        ok=False, action="designate_dig",
        reason=f"dig site refused: {verdict.get('reason') or 'gate failed'}",
        error_kind="precondition")

def _dispatch_action(ctx: ServerContext, handler: BaseHTTPRequestHandler, name: str, body: dict[str, Any]) -> None:
    if name == "pause":
        paused = bool(body.get("paused"))
        if set_paused(ctx.client, paused) != paused:
            raise RuntimeError("pause flag did not stick")
        return {"ok": True, "action": "pause",
                "detail": f"game {'paused' if paused else 'running'}",
                "evidence": {"paused": paused}, "took_ms": 0}
    if name == "dig":
        # Gated designation (GLM Tier 1): the alias used to call
        # designate_dig with no gate at all, so a model box could
        # open a new surface hole or a cavern. The gate runs here
        # with daemon-owned inputs — never from the body — and
        # designate_dig itself takes only box + mode.
        mode = body.get("mode", "dig")
        box = _req_seq(body.get("box"), "box", 6)
        refused = _dig_gate(ctx, handler, box, mode)
        if refused is not None:
            return _action_envelope(refused)
        return _action_envelope(act(
            ctx.client, "designate_dig", box=box, mode=mode))
    if name == "undesignate":
        return _action_envelope(act(
            ctx.client, "designate_dig",
            box=_req_seq(body.get("box"), "box", 6), mode="clear"))
    if name in ("chop", "gather"):
        return _action_envelope(act(
            ctx.client, f"designate_{name}",
            box=_req_seq(body.get("box"), "box", 6),
            mark=bool(body.get("mark", True)),
            picked_out=_picked_out(ctx, handler)))
    if name == "build":
        return _action_envelope(act(
            ctx.client, "build_workshop", kind=body.get("kind"),
            pos=_req_seq(body.get("pos"), "pos", 3),
            placement=_placement_cache(ctx, handler),
            from_pos=_placement_from(ctx, handler),
            blocked=_blocked_sites(ctx, handler)))
    if name == "deconstruct":
        return _action_envelope(act(
            ctx.client, "deconstruct_building",
            building_id=_req_int(body.get("building_id"),
                                 "building_id")))
    if name == "stockpile":
        # Programmatic stockpile (constructBuilding
        # abstract=true) — the ui.create_stockpile keystroke
        # route is forbidden for game actions. The body
        # takes pos + width/height + category (the old box
        # + single-letter category form is still accepted).
        box = body.get("box")
        if box is not None:
            box = _req_seq(box, "box", 6)
            pos = (box[0], box[1], box[2])
            width = box[3] - box[0] + 1
            height = box[4] - box[1] + 1
        else:
            pos = _req_seq(body.get("pos"), "pos", 3)
            width = _req_int(body.get("width", 5), "width")
            height = _req_int(body.get("height", 5), "height")
        category = body.get("category", "food")
        if len(str(category)) == 1:
            # Old single-letter form (f = food, w = wood,
            # s = stone, r = refuse) from the ui route.
            category = {"f": "food", "w": "wood",
                        "s": "stone", "r": "refuse"}.get(
                str(category).lower(), str(category))
        return _action_envelope(act(
            ctx.client, "create_stockpile", category=category,
            pos=pos, width=width, height=height,
            placement=_placement_cache(ctx, handler),
            from_pos=_placement_from(ctx, handler),
            blocked=_blocked_sites(ctx, handler)))
    if name == "zone":
        return _action_envelope(act(
            ctx.client, "create_zone",
            zone_type=body.get("zone_type", "meeting_area"),
            pos=_req_seq(body.get("pos"), "pos", 3),
            width=_req_int(body.get("width", 5), "width"),
            height=_req_int(body.get("height", 5), "height"),
            placement=_placement_cache(ctx, handler),
            from_pos=_placement_from(ctx, handler),
            blocked=_blocked_sites(ctx, handler)))
    if name == "farm":
        return _action_envelope(act(
            ctx.client, "build_farm_plot",
            x=_req_int(body.get("x"), "x"),
            y=_req_int(body.get("y"), "y"),
            z=_req_int(body.get("z"), "z"),
            width=_req_int(body.get("width", 3), "width"),
            height=_req_int(body.get("height", 3), "height"),
            placement=_placement_cache(ctx, handler),
            from_pos=_placement_from(ctx, handler),
            blocked=_blocked_sites(ctx, handler)))
    if name == "furniture":
        return _action_envelope(act(
            ctx.client, "build_furniture", kind=body.get("kind"),
            pos=_req_seq(body.get("pos"), "pos", 3),
            placement=_placement_cache(ctx, handler),
            from_pos=_placement_from(ctx, handler),
            blocked=_blocked_sites(ctx, handler)))
    if name == "order":
        return _action_envelope(act(
            ctx.client, "manager_order_create",
            job_type=body.get("job_type"),
            amount=_req_int(body.get("amount", 1), "amount")))
    if name == "order-remove":
        return _action_envelope(act(
            ctx.client, "manager_order_remove",
            order_id=_req_int(body.get("order_id"), "order_id")))
    if name == "queue-job":
        return _action_envelope(act(
            ctx.client, "queue_job",
            building_id=_req_int(body.get("building_id"),
                                 "building_id"),
            job=body.get("job"),
            count=_req_int(body.get("count", 1), "count")))
    if name == "labor":
        unit = body.get("unit_id", body.get("unit"))
        if isinstance(unit, str) and unit.isdigit():
            unit = int(unit)
        return _action_envelope(act(
            ctx.client, "labor_toggle", unit=unit,
            labor=body.get("labor"),
            on=bool(body.get("on", True))))
    if name == "key":
        return _send_keys(ctx, handler, body.get("keys") or [])
    if name == "cursor":
        from ..ui import set_cursor
        out = set_cursor(
            ctx.client, *_req_seq(body.get("pos"), "pos", 3))
        return {"ok": bool(out.get("ok")), "action": "cursor",
                "detail": "cursor moved",
                "evidence": {"cursor": out.get("cursor")},
                "took_ms": 0}
    if name == "lua":
        text = ctx.client.run_lua(body.get("code", ""))
        return {"ok": True, "action": "lua",
                "detail": "lua executed (raw, guarded)",
                "evidence": {"text": text}, "took_ms": 0}
    if name == "command":
        cmd = body.get("command", "")
        args = body.get("args") or []
        text = ctx.client.run_command(cmd, *args)
        return {"ok": True, "action": "command",
                "detail": f"ran DFHack command {cmd!r}",
                "evidence": {"text": text}, "took_ms": 0}
    # Registry names: the catalog (GET /v1/catalog) lists the
    # ACTIONS registry names (designate_gather, labor_toggle,
    # build_farm_plot, ...), so accept them here too, not just
    # the short aliases above. The model follows the catalog
    # and was getting "unknown action" for every catalog name
    # (M1, 2026-11-26). Coerce coordinate params from JSON
    # lists to tuples, as the alias branches do.
    from ..actions import ACTIONS
    if name in ACTIONS:
        kwargs = dict(body)
        for key in ("box", "pos"):
            if isinstance(kwargs.get(key), list):
                kwargs[key] = tuple(kwargs[key])
        # Placement-aware actions need the daemon's verified-
        # site cache + the walkable from-point, or a failed
        # build cannot name a verified alternative (the
        # registry-name route is the one the model actually
        # uses — the catalog lists registry names). act()
        # forwards placement/from_pos only to functions that
        # accept them, so passing them here is safe for every
        # action.
        kwargs.setdefault("placement",
                          _placement_cache(ctx, handler))
        kwargs.setdefault("from_pos", _placement_from(ctx, handler))
        # The harness memories (verified-sites-and-gather):
        # blocked-site substitution and picked-out fail-fast
        # ride the registry-name route too — it is the one the
        # model actually uses (the catalog lists registry
        # names). act() consumes them for the actions they
        # apply to, so passing them here is safe for every
        # action.
        kwargs.setdefault("blocked", _blocked_sites(ctx, handler))
        kwargs.setdefault("picked_out", _picked_out(ctx, handler))
        if name == "designate_dig":
            # The snapshot's documented no-box form: "propose
            # designate_dig with no box or mode — the harness
            # digs this site." The live decider rewrites that
            # sentence through ModelDecider._rewrite_dig; this
            # route is the other model-facing path (the M1
            # driver, MCP), and it used to hand the missing box
            # straight to act(), which died as a transport
            # TypeError — the model followed the snapshot and
            # the harness called it a transport failure. Map the
            # same derived site through the same shared function
            # before the gate, so both paths designate one site.
            if kwargs.get("box") is None:
                site = (getattr(ctx.daemon, "_dig_site", None)
                        if ctx.daemon is not None else None)
                box, mode, why = designation_for_site(site)
                if box is None:
                    return _action_envelope(ActionResult(
                        ok=False, action="designate_dig",
                        reason=(f"no derived dig site — {why}; "
                                "wait for the daemon's derivation "
                                "or use dig_to_completion"),
                        error_kind="precondition"))
                kwargs["box"] = box
                kwargs["mode"] = mode
            # Dig gates, daemon-owned (GLM Tier 1): designate_dig
            # takes only box + mode, so model-supplied gate values
            # are stripped (passing them would TypeError-fail
            # inside act() as a transport failure) and the gate
            # runs here with the daemon's values before act().
            # allow_* are always False here — the deliberate
            # per-dig exceptions belong to the daemon's own tasks,
            # never to a model call.
            for _key in ("surface_z", "allow_cavern",
                         "allow_new_entrance", "enforce_gates"):
                kwargs.pop(_key, None)
            refused = _dig_gate(ctx, handler, kwargs.get("box"),
                                kwargs.get("mode", "dig"))
            if refused is not None:
                return _action_envelope(refused)
        elif name == "dig_to_completion":
            # Dig gates, daemon-owned (GLM Tier 1): the model body
            # used to flow surface_z / allow_cavern /
            # allow_new_entrance straight through. Strip all three
            # and inject the daemon's values; dig_to_completion
            # accepts them and gates internally. allow_* are always
            # False here — the deliberate per-dig exceptions belong
            # to the daemon's own tasks, never to a model call.
            kwargs.pop("surface_z", None)
            kwargs.pop("allow_cavern", None)
            kwargs.pop("allow_new_entrance", None)
            kwargs["surface_z"] = _surface_z(ctx)
            kwargs["allow_cavern"] = False
            kwargs["allow_new_entrance"] = False
        # The planned entrance (the daemon's derived dig site): the
        # §7.2 new-surface gate needs it, and it must come from the
        # daemon, never the model — a model-supplied entrance would
        # bypass the gate. Plain assignment, NOT setdefault, so a
        # model value here is overridden. act() forwards it only
        # to functions that accept it (dig_to_completion).
        kwargs["entrance"] = _entrance(ctx, handler)
        return _action_envelope(act(ctx.client, name, **kwargs))
    raise ValueError(f"unknown action {name!r}")

def _send_keys(ctx: ServerContext, handler: BaseHTTPRequestHandler, keys: list[str]) -> dict[str, Any]:
    unknown = [k for k in keys
               if str(k).lower() not in KEYSYMS]
    if unknown:
        raise ValueError(f"unknown key(s): {unknown}")
    for key in keys:
        sym = KEYSYMS[str(key).lower()]
        for ev_type, state in ((2, 1), (3, 0)):
            ctx.client.call(
                "PassKeyboardEvent",
                rfr.KeyboardEvent(type=ev_type, sym=sym,
                                  state=state,
                                  unicode=sym if 32 <= sym < 127
                                  else 0,
                                  scancode=0, mod=0),
                core.EmptyMessage)
            time.sleep(0.05)
    try:
        focus = ctx.client.run_lua(
            "print(dfhack.gui.getCurFocus())")
    except Exception:  # noqa: BLE001 - viewscreen is best-effort
        focus = ""
    return {"ok": True, "action": "key",
            "detail": f"sent keys {keys}; viewscreen now "
                      f"{focus.strip()!r}",
            "evidence": {"viewscreen": focus.strip()},
            "took_ms": 0}