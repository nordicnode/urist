from __future__ import annotations

from http.server import BaseHTTPRequestHandler
from typing import Any, Optional

from .context import ServerContext
from .helpers import _error, _json
from ..read_safety import ReadRefused


def units(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # fresh=1 forces a fresh FULL units collect (units.lua)
    # instead of the poller's lite cache. The poller's units
    # are the cheap lite records (no needs, wounds list,
    # relations, labors, skills, sex, age, goals) — not
    # enough for a per-dwarf sample. The diary's run-start/
    # run-end samples come from here (the M1 driver fetches
    # ?kind=citizens&fresh=1). A fresh collect is a paused
    # read, so it is safe while the game is paused.
    fresh = ((query.get("fresh") or [""])[0].lower()
             in ("1", "true"))
    try:
        if fresh and ctx.collect_section is not None:
            state = ctx.collect_section("units")
        else:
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
    units = state.get("units") or {}
    citizens = units.get("citizens") or []
    # kind filter (design §4.2): citizens | hostiles |
    # wildlife | visitors | livestock. Default: citizens +
    # hostiles (the old behaviour).
    kind = (query.get("kind") or [""])[0].lower()
    by_kind = {
        "citizens": citizens,
        "hostiles": units.get("hostiles") or [],
        "wildlife": units.get("wildlife") or [],
        "visitors": units.get("visitors") or [],
        "livestock": units.get("livestock") or [],
    }
    if kind:
        if kind not in by_kind:
            _error(handler, 400, "BAD_REQUEST",
                   "kind must be citizens, hostiles, wildlife, "
                   "visitors, or livestock")
            return
        out = list(by_kind[kind])
    elif query.get("citizens_only", [""])[0].lower() in (
            "1", "true"):
        out = citizens
    else:
        out = citizens + (units.get("hostiles") or [])
    # region filter: region=x0,y0,z0,x1,y1,z1 (inclusive box).
    region = (query.get("region") or [""])[0]
    if region:
        try:
            rx0, ry0, rz0, rx1, ry1, rz1 = (
                int(v) for v in region.split(","))
        except ValueError:
            _error(handler, 400, "BAD_REQUEST",
                   "region must be x0,y0,z0,x1,y1,z1 integers")
            return
        out = [rec for rec in out
               if len(rec.get("pos") or []) == 3
               and rx0 <= rec["pos"][0] <= rx1
               and ry0 <= rec["pos"][1] <= ry1
               and rz0 <= rec["pos"][2] <= rz1]
    try:
        limit = int(query.get("limit", ["100"])[0])
    except ValueError:
        limit = 100
    limit = max(1, min(limit, 1000))
    # Plain-words description per unit (standing directive):
    # the record stays compact, the description says what
    # the unit is, where it is, and what it is doing.
    from .. import attention as attention_mod
    cached_areas = ctx.spatial_cache.get("areas")
    surface_z = (cached_areas or {}).get("surface_z")
    described = [
        dict(rec, description=attention_mod.describe_unit(
            rec, surface_z=surface_z))
        for rec in out[:limit]]
    _json(handler, 200, {
        "units": described,
        "count": len(out),
        "citizen_count": len(citizens),
        "total_active_units": units.get("total_active_units"),
        "reconciled": units.get("reconciled"),
    })

def unit(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    try:
        unit_id = int(path[len("/v1/unit/"):])
    except ValueError:
        _error(handler, 400, "BAD_REQUEST",
               f"bad unit id: {path!r}")
        return
    # The full record for one unit of any class (design §4.2):
    # a single-unit probe, cheap, through the read-safety
    # gate. Citizens get the full record (profession, needs,
    # skills); other classes get the compact record plus
    # wounds, job and owner where applicable.
    if ctx.client is None:
        _error(handler, 503, "GAME_NOT_RUNNING",
               "no DFHack client")
        return
    try:
        from ..actions import _run_helper
        from ..read_safety import paused_read
        with ctx.rpc_lock:
            out = paused_read(
                ctx.client,
                lambda: _run_helper(
                    ctx.client, "probe_unit.lua",
                    {"id": unit_id}, timeout=30.0))
    except ReadRefused as exc:
        _error(handler, 503, "READ_REFUSED", str(exc),
               {"error": str(exc)})
        return
    except Exception as exc:  # noqa: BLE001
        _error(handler, 503, "GAME_NOT_RUNNING",
               "DFHack RPC is not reachable",
               {"error": str(exc)})
        return
    if not out.get("ok", False):
        if out.get("kind") == "not_found":
            _error(handler, 404, "NOT_FOUND",
                   f"no unit with id {unit_id}")
            return
        _error(handler, 503, "GAME_NOT_RUNNING",
               f"unit probe failed: {out.get('error')}")
        return
    from .. import attention as attention_mod
    cached_areas = ctx.spatial_cache.get("areas")
    surface_z = (cached_areas or {}).get("surface_z")
    unit = dict(out["unit"])
    unit["description"] = attention_mod.describe_unit(
        unit, surface_z=surface_z)
    _json(handler, 200, unit)

def section(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    section = path.rsplit("/", 1)[-1]
    try:
        state = ctx.collect_section(section)
    except ReadRefused as exc:
        _error(handler, 503, "READ_REFUSED", str(exc),
               {"error": str(exc)})
        return
    except Exception as exc:  # noqa: BLE001
        _error(handler, 503, "GAME_NOT_RUNNING",
               f"section {section!r} unavailable",
               {"error": str(exc)})
        return
    _json(handler, 200, state.get(section, state))

def animals(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # GET /v1/animals (R2-21, docs/ANIMAL_HUSBANDRY.md §17.2):
    # the fort's tame animals + pen/pasture zones, read fresh
    # through the read-safety gate, with the derived summary
    # (grazers without pasture, milk/shear-ready, marked for
    # slaughter, pasture capacity) and guidance lines.
    unknown = sorted(set(query))
    if unknown:
        _error(handler, 400, "BAD_REQUEST",
               f"unknown animals filters {unknown}")
        return
    if ctx.client is None:
        _error(handler, 503, "GAME_NOT_RUNNING",
               "no DFHack client")
        return
    try:
        from ..actions import _run_helper
        from ..read_safety import paused_read
        with ctx.rpc_lock:
            out = paused_read(
                ctx.client,
                lambda: _run_helper(
                    ctx.client, "probe_animals.lua", {},
                    timeout=30.0))
    except ReadRefused as exc:
        _error(handler, 503, "READ_REFUSED", str(exc),
               {"error": str(exc)})
        return
    except Exception as exc:  # noqa: BLE001
        _error(handler, 503, "GAME_NOT_RUNNING",
               "DFHack RPC is not reachable",
               {"error": str(exc)})
        return
    from .. import animals as animals_mod
    try:
        normalized = animals_mod.normalize_probe(out)
    except ValueError as exc:
        _error(handler, 503, "GAME_NOT_RUNNING",
               f"animals probe malformed: {exc}")
        return
    _json(handler, 200, {
        "animals": normalized["animals"],
        "pastures": normalized["pastures"],
        "nest_boxes": normalized["nest_boxes"],
        "training_zones": normalized["training_zones"],
        "cages": normalized["cages"],
        "restraints": normalized["restraints"],
        "wild_caged": normalized["wild_caged"],
        "summary": animals_mod.summarize(normalized),
    })


def animals_history(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # GET /v1/animals/history?unit_id=<id>&limit=<n> (R2-21):
    # per-animal history from the Store's daily samples —
    # samples plus derived life events (animals.history_events).
    # No unit_id lists every sampled animal with its first/last
    # tick and sample count. No game read.
    unknown = sorted(set(query) - {"unit_id", "limit"})
    if unknown:
        _error(handler, 400, "BAD_REQUEST",
               f"unknown animals/history filters {unknown}")
        return
    store = ctx.daemon.store if ctx.daemon is not None \
        else ctx.default_store()
    raw_id = (query.get("unit_id") or [None])[0]
    if raw_id is None:
        latest = store.latest_animal_tick()
        rows = []
        for row in store.animal_history_index():
            last = row.get("last_tick")
            rows.append({
                **row,
                "gone": latest is not None
                and isinstance(last, int)
                and latest - last > 1200,
            })
        _json(handler, 200, {"animals": rows,
                             "latest_tick": latest})
        return
    try:
        unit_id = int(raw_id)
    except (TypeError, ValueError):
        _error(handler, 400, "BAD_REQUEST",
               f"unit_id must be an integer, got {raw_id!r}")
        return
    try:
        limit = int(query.get("limit", ["365"])[0])
    except ValueError:
        _error(handler, 400, "BAD_REQUEST",
               "limit must be an integer")
        return
    limit = max(1, min(limit, 5000))
    samples = store.animal_history(unit_id, limit=limit)
    if not samples:
        _error(handler, 404, "NOT_FOUND",
               f"no animal history sampled for unit {unit_id} "
               f"(the daemon samples the herd daily; a new or "
               f"never-tame animal has no record yet)")
        return
    from .. import animals as animals_mod
    latest = store.latest_animal_tick()
    gone = latest is not None \
        and latest - samples[-1]["tick"] > 1200
    _json(handler, 200, {
        "unit_id": unit_id,
        "race": samples[-1].get("race"),
        "samples": samples,
        "events": animals_mod.history_events(samples),
        "gone": gone,
        "latest_tick": latest,
    })


def fishing(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # GET /v1/fishing (fishery-route track): fishing viability
    # near the fort — revealed surface water by kind, dry shore
    # tiles, and the local VERMIN_FISH populations matching the
    # water kind (probe_fishing.lua). Water alone is not
    # viability: the embark pools hold no pool fish ("nothing to
    # catch in the central swamps", live 2026-12-12), and the
    # viability verdict names the missing piece. Optional
    # ?cx=&cy=&cz=&radius= scan centre; the default centre is
    # the first citizen's position from the cached state.
    unknown = sorted(set(query) - {"cx", "cy", "cz", "radius"})
    if unknown:
        _error(handler, 400, "BAD_REQUEST",
               f"unknown fishing filters {unknown}")
        return
    params: dict[str, int] = {}
    for key in ("cx", "cy", "cz", "radius"):
        raw = (query.get(key) or [None])[0]
        if raw is None:
            continue
        try:
            value = int(raw)
        except (TypeError, ValueError):
            _error(handler, 400, "BAD_REQUEST",
                   f"{key} must be an integer, got {raw!r}")
            return
        if key == "radius" and not 1 <= value <= 95:
            _error(handler, 400, "BAD_REQUEST",
                   f"radius must be 1..95, got {value}")
            return
        params[key] = value
    if ctx.client is None:
        _error(handler, 503, "GAME_NOT_RUNNING",
               "no DFHack client")
        return
    if not all(k in params for k in ("cx", "cy", "cz")):
        try:
            state = ctx.get_state()
        except Exception as exc:  # noqa: BLE001
            _error(handler, 503, "GAME_NOT_RUNNING",
                   "DFHack RPC is not reachable",
                   {"error": str(exc)})
            return
        citizens = (state.get("units") or {}).get(
            "citizens") or []
        pos = None
        for citizen in citizens:
            if isinstance(citizen, dict) \
                    and isinstance(citizen.get("pos"), list) \
                    and len(citizen["pos"]) == 3:
                pos = citizen["pos"]
                break
        if pos is None:
            _error(handler, 503, "GAME_NOT_RUNNING",
                   "no citizen position to centre the fishing "
                   "scan on; pass cx, cy, cz")
            return
        params.setdefault("cx", pos[0])
        params.setdefault("cy", pos[1])
        params.setdefault("cz", pos[2])
    params.setdefault("radius", 60)
    try:
        from ..actions import _run_helper
        from ..read_safety import paused_read
        with ctx.rpc_lock:
            out = paused_read(
                ctx.client,
                lambda: _run_helper(
                    ctx.client, "probe_fishing.lua", params,
                    timeout=90.0))
    except ReadRefused as exc:
        _error(handler, 503, "READ_REFUSED", str(exc),
               {"error": str(exc)})
        return
    except Exception as exc:  # noqa: BLE001
        _error(handler, 503, "GAME_NOT_RUNNING",
               "DFHack RPC is not reachable",
               {"error": str(exc)})
        return
    from .. import fishing as fishing_mod
    try:
        normalized = fishing_mod.normalize_probe(out)
    except ValueError as exc:
        _error(handler, 503, "GAME_NOT_RUNNING",
               f"fishing probe malformed: {exc}")
        return
    viable, why = fishing_mod.viability(normalized)
    _json(handler, 200, {
        **normalized,
        "viable": viable,
        "viability": why,
        "centre": [params["cx"], params["cy"], params["cz"]],
        "radius": params["radius"],
    })
