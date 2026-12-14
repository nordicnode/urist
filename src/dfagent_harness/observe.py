"""Read-only observation layer for the DF Agent Harness (phase 1).

Collects game state from a live Dwarf Fortress 0.47.05 + DFHack 0.47.05-r8
game over the existing :mod:`dfhack_rpc` transport and assembles one
structured state document (JSON-serialisable dict), plus a compact
human-readable text rendering of the same state — the text form is what
an LLM agent reads first.

Lua helpers live in :mod:`dfagent_harness.lua` (``*.lua`` files next to
this module). Each helper prints exactly one JSON object via
``RunCommand("lua", ...)``; the Python side loads the shared JSON
prelude (``lua/json.lua``) + the helper and parses the printed text.
Helpers are defensive: on any Lua error they print
``{"ok": false, "error": ...}`` and the section is recorded under
``errors`` instead of failing the whole observation.

Sections (``--section`` filter values; ``all`` is the default):
``status``, ``units``, ``stocks``, ``items``, ``buildings``, ``jobs``,
``reports``, ``map``, ``designations``. ``stocks`` and ``items`` come
from one Lua call (``stocks.lua`` returns both). ``designations`` does
a full map-block scan (~4 s) and is only collected when requested.
``justice`` (R2-16) is a fast section: bounded crimes/incidents/
punishments + officers + guard + explicit totals/truncation
counts, from probe_justice.lua (the unbounded history vectors
timed the probe out at 30 s on the year-341 fort; the probe
now full-records only open/recent crimes, their linked
incidents, and the head of the active punishments queue).
``water`` is the bounded fort-bbox water scan (R2-14, flood wiring):
it runs the embedded ``FORT_WATER_SCAN_LUA`` probe over a caller
supplied bbox and is only collected when requested WITH that bbox —
never per tick and never full-map (a full-map per-tile read wedged DF
for 180 s+, survey.lua).

Read-only: nothing here designates, orders, builds, or otherwise
changes game state. The only RPC calls are GetVersionInfo, GetPauseState
and RunCommand("lua", ...) reads.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Optional

from dfhack_rpc import DFHackClient

from .lua_source import load_lua_text

__all__ = [
    "SECTIONS",
    "FAST_SECTIONS",
    "collect",
    "render_text",
    "measure_fps",
    "run_fort_water_scan",
]

#: All section names, in the order they are collected / rendered.
SECTIONS = (
    "status",
    "units",
    "stocks",
    "items",
    # VG-52: kitchen exclusions (cook/brew bans) — the planner's
    # kitchen rules read them every tick, so this is a fast section
    # (a ~110-row vector walk, no per-item work).
    "kitchen",
    "buildings",
    "jobs",
    "reports",
    "map",
    "designations",
    "wealth",
    "caravans",
    "burrows",
    # R2-16 (justice): bounded crimes/incidents/punishments +
    # officers + guard + counts — fast. Mandates stay on the
    # poller's slow cadence (collect_mandates), not here.
    "justice",
    # R2-14 (flood wiring): the bounded fort-bbox water scan. An
    # embedded probe (flood.FORT_WATER_SCAN_LUA), not a file-backed
    # section — run it and parse it in run_fort_water_scan, like
    # the caravan dump below. Never in FAST_SECTIONS.
    "water",
)

#: Sections collected by default (``all`` minus the slow block scan and
#: the on-demand-only sections). ``wealth`` is on-demand only: it is a
#: per-run measurement (run start / run end), not a per-tick signal,
#: and the item-value pass is too slow to run every tick. ``water``
#: is on-demand only too: the bbox scan is slow-cadence work (the
#: daemon runs it every WATER_SCAN_EVERY_TICKS planner ticks), never
#: a per-tick signal, and it needs a bbox the collect call must be
#: given — without one the section refuses rather than scanning
#: full-map.
FAST_SECTIONS = tuple(s for s in SECTIONS
                      if s not in ("designations", "wealth", "water"))

#: Lua file that backs each section. ``stocks`` and ``items`` share one.
_SECTION_LUA: dict[str, str] = {
    "status": "status.lua",
    "units": "units.lua",
    "stocks": "stocks.lua",
    "items": "stocks.lua",
    "kitchen": "kitchen.lua",
    "buildings": "buildings.lua",
    "jobs": "jobs.lua",
    "reports": "reports.lua",
    "map": "map.lua",
    "designations": "designations.lua",
    "wealth": "wealth.lua",
    "burrows": "probe_burrows.lua",
    "justice": "probe_justice.lua",
}

#: Which top-level keys each Lua file's JSON provides.
_LUA_PROVIDES: dict[str, tuple[str, ...]] = {
    "status.lua": ("status",),
    "units.lua": ("units",),
    "units_lite.lua": ("units",),
    "stocks.lua": ("stocks", "items"),
    "kitchen.lua": ("kitchen",),
    "buildings.lua": ("buildings",),
    "jobs.lua": ("jobs",),
    "reports.lua": ("reports",),
    "map.lua": ("map",),
    "designations.lua": ("designations",),
    "wealth.lua": ("wealth",),
    "probe_burrows.lua": ("burrows",),
    "probe_justice.lua": ("justice",),
}

_LUA_DIR = Path(__file__).resolve().parent / "lua"

SCHEMA_VERSION = 1

#: Lua helpers backing the survival sections (stocks/items and
#: units — planner.SURVIVAL_SECTIONS). Under CPU contention
#: these measured ~30 s each on the live fort (food-chain
#: audit 2026-12-12: stocks.lua 29.6 s, units.lua 27.5 s), so
#: the flat 30 s section timeout is a cliff exactly where
#: blindness hurts most. A failed survival helper on a
#: full-budget collect retries ONCE at this budget (the gather
#: probe's 90 s precedent); the retry cost is only paid when
#: the first attempt already failed, and the game is paused
#: for tick collects, so it costs wall time, never game time.
#: The planner's blindness gate is the backstop when even the
#: retry fails.
SURVIVAL_LUA = ("stocks.lua", "units.lua")
SURVIVAL_RETRY_TIMEOUT = 90.0


def _load_lua(name: str) -> str:
    """Shared JSON prelude + one helper, as a single Lua chunk.
    Source text is cached (lua_source, mtime-checked): the chunk
    is byte-identical to a fresh read, an edited helper is still
    picked up on the next call."""
    prelude = load_lua_text(_LUA_DIR / "json.lua")
    helper = load_lua_text(_LUA_DIR / name)
    return prelude + "\n" + helper


def _require_int(value: Any, field: str) -> int:
    """An int field that is not a bool (JSON bools are ints in
    Python — a ``true`` where a count belongs is malformed, not
    1). Raises TypeError."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(f"{field} must be an int, got "
                        f"{type(value).__name__}")
    return value


def _opt_int(value: Any, field: str) -> Optional[int]:
    if value is None:
        return None
    return _require_int(value, field)


def _opt_str(value: Any, field: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string, got "
                        f"{type(value).__name__}")
    return value


def _opt_bool(value: Any, field: str) -> Optional[bool]:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise TypeError(f"{field} must be a bool, got "
                        f"{type(value).__name__}")
    return value


def _require_str(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string, got "
                        f"{type(value).__name__}")
    return value


def _require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{field} must be a bool, got "
                        f"{type(value).__name__}")
    return value


def _require_pos(value: Any, field: str) -> list[int]:
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or not all(isinstance(v, int) and not isinstance(v, bool)
                       for v in value)):
        raise TypeError(f"{field} must be a 3-int position, got "
                        f"{value!r:.80}")
    return [int(v) for v in value]


def parse_job_claim_probe(data: Any) -> dict[str, Any]:
    """Parse the job-claim probe's JSON output into a normalised
    dict (``{"tick", "year", "by_type", "gather", "citizens"}``).

    ``data`` is the decoded JSON object the probe prints
    (``{"ok": True, "probe": "job_claim", ...}``) or a JSON
    string holding one. An empty ``gather`` list is valid (no
    GatherPlants jobs queued); an empty ``by_type`` list is valid
    (no jobs at all). ``ok: False`` or any malformed shape raises
    ValueError/TypeError loudly — a half-read claim census is
    never presented as whole. (Pattern mirrors
    ``valuation.parse_item_values_probe``.)

    Normalisation: a missing ``worker`` on a gather job reads as
    None (unclaimed — the Lua encoder omits nil fields, so an
    unclaimed job carries no ``worker`` key at all); ``claimed``
    never exceeds ``total`` per type; a citizen's missing
    ``job`` reads as None (idle).
    """
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ValueError(f"job-claim probe is not valid JSON: "
                             f"{exc}") from exc
    if not isinstance(data, dict):
        raise TypeError("job-claim probe must be a JSON object, got "
                        f"{type(data).__name__}")
    if data.get("ok") is not True:
        raise ValueError("job-claim probe failed: "
                         f"{data.get('error', 'ok is not true')!r}")
    if data.get("probe") not in (None, "job_claim"):
        raise ValueError("job-claim probe has the wrong probe tag: "
                         f"{data.get('probe')!r}")
    by_type_raw = data.get("by_type")
    if not isinstance(by_type_raw, list):
        raise TypeError("job-claim probe by_type must be a list, got "
                        f"{type(by_type_raw).__name__}")
    by_type: list[dict[str, Any]] = []
    for i, raw in enumerate(by_type_raw):
        if not isinstance(raw, dict):
            raise TypeError(f"job-claim by_type record {i} must be "
                            f"an object, got {type(raw).__name__}")
        total = _require_int(raw.get("total"), f"by_type[{i}].total")
        claimed = _require_int(raw.get("claimed"),
                               f"by_type[{i}].claimed")
        if total < 0 or claimed < 0 or claimed > total:
            raise ValueError(
                f"by_type[{i}] has impossible counts: total={total} "
                f"claimed={claimed}")
        workers = raw.get("worker_ids")
        if not isinstance(workers, list):
            raise TypeError(f"by_type[{i}].worker_ids must be a "
                            f"list, got {type(workers).__name__}")
        by_type.append({
            "type": _require_str(raw.get("type"),
                                 f"by_type[{i}].type"),
            "total": total, "claimed": claimed,
            "worker_ids": [_require_int(w, f"by_type[{i}].worker_ids")
                           for w in workers],
        })
    gather_raw = data.get("gather")
    if not isinstance(gather_raw, list):
        raise TypeError("job-claim probe gather must be a list, got "
                        f"{type(gather_raw).__name__}")
    gather: list[dict[str, Any]] = []
    for i, raw in enumerate(gather_raw):
        if not isinstance(raw, dict):
            raise TypeError(f"job-claim gather record {i} must be "
                            f"an object, got {type(raw).__name__}")
        gather.append({
            "id": _require_int(raw.get("id"), f"gather[{i}].id"),
            "pos": _require_pos(raw.get("pos"), f"gather[{i}].pos"),
            "suspend": _opt_bool(raw.get("suspend"),
                                 f"gather[{i}].suspend"),
            "worker": _opt_int(raw.get("worker"),
                               f"gather[{i}].worker"),
            "plant_present": _opt_bool(raw.get("plant_present"),
                                       f"gather[{i}].plant_present"),
            "species": _opt_str(raw.get("species"),
                                f"gather[{i}].species"),
            "brewable": _opt_bool(raw.get("brewable"),
                                  f"gather[{i}].brewable"),
            "designated": _opt_bool(raw.get("designated"),
                                    f"gather[{i}].designated"),
        })
    citizens_raw = data.get("citizens")
    if not isinstance(citizens_raw, list):
        raise TypeError("job-claim probe citizens must be a list, "
                        f"got {type(citizens_raw).__name__}")
    citizens: list[dict[str, Any]] = []
    for i, raw in enumerate(citizens_raw):
        if not isinstance(raw, dict):
            raise TypeError(f"job-claim citizen record {i} must be "
                            f"an object, got {type(raw).__name__}")
        labors = raw.get("labors")
        if not isinstance(labors, list) or not all(
                isinstance(l, str) for l in labors):
            raise TypeError(f"citizens[{i}].labors must be a list "
                            f"of strings, got {labors!r:.80}")
        citizens.append({
            "id": _require_int(raw.get("id"), f"citizens[{i}].id"),
            "name": _require_str(raw.get("name"),
                                 f"citizens[{i}].name"),
            "job": _opt_str(raw.get("job"), f"citizens[{i}].job"),
            "job_id": _opt_int(raw.get("job_id"),
                               f"citizens[{i}].job_id"),
            "idle": _require_bool(raw.get("idle"),
                                  f"citizens[{i}].idle"),
            "stress_category": _opt_int(raw.get("stress_category"),
                                        f"citizens[{i}]."
                                        "stress_category"),
            "labors": list(labors),
        })
    return {"tick": _require_int(data.get("tick"), "tick"),
            "year": _require_int(data.get("year"), "year"),
            "by_type": by_type, "gather": gather,
            "citizens": citizens}


def run_job_claim_probe(client: DFHackClient,
                        timeout: float = 30.0) -> dict[str, Any]:
    """Run the job-claim probe (probe_job_claim.lua) and parse it.

    Returns ``{"ok": True, "claim": <parsed>}`` or
    ``{"ok": False, "error": ...}`` (never raises) when the probe
    fails or its output is malformed. A probe failure is a collect
    error, not a silent empty census. Mirrors
    :func:`run_caravan_dump`; an on-demand read (diagnosis), never
    a FAST_SECTION — the per-tick claim state comes from the
    ``worker`` field jobs.lua already carries.
    """
    try:
        code = _load_lua("probe_job_claim.lua")
        raw = client.run_lua_json(code, timeout=timeout)
        return {"ok": True, "claim": parse_job_claim_probe(raw)}
    except Exception as exc:  # noqa: BLE001 - surfaced as section error
        return {"ok": False, "error": str(exc)}


def run_caravan_dump(client: DFHackClient,
                     timeout: float = 30.0) -> dict[str, Any]:
    """Run the caravan dump probe (R2-5) and parse it.

    Returns ``{"ok": True, "caravans": {"list": [...]}}`` (an
    empty list is a valid result — no caravans on the map) or
    ``{"ok": False, "error": ...}`` (never raises) when the
    probe fails or its output is malformed. A dump failure is a
    collect error, not a silent empty list.
    """
    from .trade_screen import CARAVAN_DUMP_LUA, parse_caravan_dump
    try:
        code = _load_lua_text(CARAVAN_DUMP_LUA)
        raw = client.run_lua_json(code, timeout=timeout)
        return {"ok": True,
                "caravans": {"list": parse_caravan_dump(raw)}}
    except Exception as exc:  # noqa: BLE001 - surfaced as section error
        return {"ok": False, "error": str(exc)}


def run_item_values_dump(client: DFHackClient,
                         timeout: float = 120.0) -> dict[str, Any]:
    """Run the per-item value probe (trading value-read) and parse it.

    Returns ``{"ok": True, "records": [...]}`` (an empty list is a
    valid result — a fort with nothing in play is empty, not
    broken) or ``{"ok": False, "error": ...}`` (never raises)
    when the probe fails or its output is malformed. Mirrors
    :func:`run_caravan_dump`; like wealth.lua, this is an
    on-demand read (per-run / per-caravan), never a FAST_SECTION.
    The timeout is 120 s, not the usual 30 s: measured live
    2026-11-29 at 35.5 s for 3,132 IN_PLAY items on Erushtathtat
    (the walk is O(items) with a dozen DFHack calls per item),
    so 30 s fails a fort of this size. The probe runs at most
    once per 600 s (daemon ITEM_VALUES_REPROBE_S), on the tick
    thread while the game is paused, so a slow probe costs wall
    time, never game time.
    """
    from .valuation import parse_item_values_probe
    try:
        code = _load_lua("probe_item_values.lua")
        raw = client.run_lua_json(code, timeout=timeout)
        return {"ok": True,
                "records": parse_item_values_probe(raw)}
    except Exception as exc:  # noqa: BLE001 - surfaced as section error
        return {"ok": False, "error": str(exc)}


def run_mood_probe(client: DFHackClient, unit_id: int | None = None,
                   timeout: float = 30.0) -> dict[str, Any]:
    """Run the strange-mood probe (R2-17, lua/mood.lua) and parse it.

    Returns ``{"ok": True, "moods": <parse_mood_probe dict>}`` or
    ``{"ok": False, "error": ...}`` (never raises) when the probe
    fails or its output is malformed. An inactive result
    (``moods["active"]`` False) is a valid result — no mood is on,
    not a probe failure. Only run when a mood is active (the daemon
    checks detect_moods first); the probe is one Lua call, not a
    per-tick section.
    """
    from .moods import parse_mood_probe
    try:
        # PARAMS via the shared encoder (actions._load_lua): an
        # empty table when no unit_id is given — mood.lua reads
        # PARAMS.unit_id, so PARAMS must always be defined.
        from .actions import _load_lua as _actions_load_lua
        params = {"unit_id": int(unit_id)} if unit_id is not None \
            else {}
        code = _actions_load_lua("mood.lua", params)
        raw = client.run_lua_json(code, timeout=timeout)
        return {"ok": True, "moods": parse_mood_probe(raw)}
    except Exception as exc:  # noqa: BLE001 - surfaced as section error
        return {"ok": False, "error": str(exc)}


def run_fort_water_scan(client: DFHackClient,
                        bbox: tuple[int, ...],
                        timeout: float = 30.0) -> dict[str, Any]:
    """Run the bounded fort-bbox water scan (R2-14 flood wiring).

    ``bbox`` is (x1, y1, z1, x2, y2, z2), tile coords, inclusive —
    the daemon derives it from the fort-area rects. Returns
    ``{"ok": True, "tiles": [...], "scan_seconds": ...}`` (an empty
    tile list is a valid result — no water in the bbox) or
    ``{"ok": False, "error": ...}`` (never raises) when the probe
    fails or its output is malformed. A failed scan is a collect
    error, not a silent empty list. Mirrors :func:`run_caravan_dump`;
    an on-demand read (slow cadence), never a FAST_SECTION. The
    bbox is validated here, never trusted: a missing or malformed
    bbox refuses instead of scanning full-map (a full-map per-tile
    read wedged DF for 180 s+, survey.lua).
    """
    from .flood import FORT_WATER_SCAN_LUA, parse_fort_water_scan
    try:
        if (not isinstance(bbox, (list, tuple)) or len(bbox) != 6
                or not all(isinstance(v, int)
                           and not isinstance(v, bool) for v in bbox)):
            raise ValueError(
                f"water scan bbox must be 6 ints, got {bbox!r}")
        x1, y1, z1, x2, y2, z2 = (int(v) for v in bbox)
        if x1 > x2 or y1 > y2 or z1 > z2:
            raise ValueError(
                f"water scan bbox must have x1<=x2, y1<=y2, z1<=z2, "
                f"got {list(bbox)!r}")
        # PARAMS injection mirrors actions._load_lua (prelude +
        # PARAMS block + chunk); observe must not import actions
        # at module level (actions imports observe), so the
        # encoder is imported lazily, like the other probes here.
        from .actions import _lua_literal
        prelude = load_lua_text(_LUA_DIR / "json.lua")
        params = {"x1": x1, "y1": y1, "z1": z1,
                  "x2": x2, "y2": y2, "z2": z2}
        code = (prelude + "\nPARAMS = " + _lua_literal(params)
                + "\n" + FORT_WATER_SCAN_LUA)
        raw = client.run_lua_json(code, timeout=timeout)
        if not isinstance(raw, dict):
            raise ValueError(
                "fort water scan returned non-object JSON: "
                f"{raw!r:.200}")
        tiles = parse_fort_water_scan(raw)
        water = raw.get("water")
        seconds = None
        if isinstance(water, dict):
            seconds = water.get("scan_seconds")
            if not isinstance(seconds, (int, float)) \
                    or isinstance(seconds, bool):
                seconds = None
        return {"ok": True, "tiles": tiles,
                "scan_seconds": seconds}
    except Exception as exc:  # noqa: BLE001 - surfaced as section error
        return {"ok": False, "error": str(exc)}


def run_flood_connectivity(client: DFHackClient,
                           starts: Any,
                           rects: Any,
                           citizens: Any,
                           max_visited: int = 100000,
                           timeout: float = 30.0) -> dict[str, Any]:
    """Run the tile-level flood-connectivity probe (2026-12-04,
    the lived-block fix).

    ``starts`` is the cluster's water tiles ([x, y, z] each),
    ``rects`` the building rects (``{x1, y1, x2, y2, z}`` each),
    ``citizens`` the citizen positions ([x, y, z] each). Returns
    ``{"ok": True, "connected": bool|None, "reached": ...,
    "visited": int, "capped": bool}`` (see
    :func:`flood.parse_flood_connectivity`) or ``{"ok": False,
    "error": ...}`` (never raises) when the probe fails or its
    output is malformed. A failed probe is a collect error, never
    a silent "not connected" — the detector fail-safes an
    unknown verdict to a flood. The inputs are validated here,
    never trusted: a malformed rect or position refuses without
    probing. Mirrors :func:`run_fort_water_scan`; an on-demand
    read (only for a cluster whose lived verdict rests on the
    lived-block clause alone), never a FAST_SECTION.
    """
    from .flood import (FLOOD_CONNECTIVITY_LUA,
                        parse_flood_connectivity)
    try:
        if (not isinstance(max_visited, int)
                or isinstance(max_visited, bool)
                or max_visited < 1):
            raise ValueError(
                "max_visited must be a positive int, got "
                f"{max_visited!r}")

        def _pos(value: Any, what: str) -> list[int]:
            if (not isinstance(value, (list, tuple))
                    or len(value) != 3
                    or not all(isinstance(v, int)
                               and not isinstance(v, bool)
                               for v in value)):
                raise ValueError(
                    f"{what} must be a 3-element [x, y, z] of "
                    f"ints, got {value!r}")
            return [int(v) for v in value]

        if not isinstance(starts, (list, tuple)) or not starts:
            raise ValueError(
                f"starts must be a non-empty list of [x, y, z], "
                f"got {starts!r}")
        starts = [_pos(s, "connectivity start") for s in starts]
        if not isinstance(rects, (list, tuple)):
            raise ValueError(
                f"rects must be a list of building rects, got "
                f"{rects!r}")
        clean_rects = []
        for r in rects:
            if not isinstance(r, dict):
                raise ValueError(
                    f"connectivity rect must be a mapping, got "
                    f"{r!r}")
            clean = {}
            for key in ("x1", "y1", "x2", "y2", "z"):
                if key not in r:
                    raise ValueError(
                        f"connectivity rect must have {key}, got "
                        f"{r!r}")
                if (not isinstance(r[key], int)
                        or isinstance(r[key], bool)):
                    raise ValueError(
                        f"connectivity rect.{key} must be an int, "
                        f"got {r[key]!r}")
                clean[key] = int(r[key])
            if clean["x1"] > clean["x2"] \
                    or clean["y1"] > clean["y2"]:
                raise ValueError(
                    "connectivity rect must have x1<=x2 and "
                    f"y1<=y2, got {r!r}")
            clean_rects.append(clean)
        if not isinstance(citizens, (list, tuple)):
            raise ValueError(
                f"citizens must be a list of [x, y, z], got "
                f"{citizens!r}")
        citizens = [_pos(c, "citizen pos") for c in citizens]
        # PARAMS injection mirrors run_fort_water_scan (prelude +
        # PARAMS block + chunk); observe must not import actions
        # at module level (actions imports observe), so the
        # encoder is imported lazily, like the other probes here.
        from .actions import _lua_literal
        prelude = load_lua_text(_LUA_DIR / "json.lua")
        params = {"starts": starts, "rects": clean_rects,
                  "citizens": citizens, "max_visited": max_visited}
        code = (prelude + "\nPARAMS = " + _lua_literal(params)
                + "\n" + FLOOD_CONNECTIVITY_LUA)
        raw = client.run_lua_json(code, timeout=timeout)
        if not isinstance(raw, dict):
            raise ValueError(
                "flood connectivity probe returned non-object "
                f"JSON: {raw!r:.200}")
        parsed = parse_flood_connectivity(raw)
        return {"ok": True, **parsed}
    except Exception as exc:  # noqa: BLE001 - surfaced as section error
        return {"ok": False, "error": str(exc)}


def _load_lua_text(text: str) -> str:
    """Shared JSON prelude + an embedded Lua chunk (the caravan
    dump is owned by trade_screen.py, not a file in lua/)."""
    prelude = load_lua_text(_LUA_DIR / "json.lua")
    return prelude + "\n" + text


def run_section(client: DFHackClient, section: str,
                timeout: float = 30.0, lite_units: bool = False
                ) -> dict[str, Any]:
    """Run one section's Lua helper; return its parsed JSON dict.

    Returns ``{"ok": False, "section": ..., "error": ...}`` (never raises)
    when the helper fails or its output is not JSON — the caller records
    it under ``errors``.

    ``lite_units`` swaps the full ``units.lua`` helper for the cheap
    ``units_lite.lua`` one (same ``units`` shape, only the fields the
    event diff detector reads). Used by the event poller's fast tick.
    """
    lua_file = _SECTION_LUA[section]
    if lite_units and section == "units":
        lua_file = "units_lite.lua"
    try:
        code = _load_lua(lua_file)
        out = client.run_lua_json(code, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - surfaced as section error
        return {"ok": False, "section": section, "error": str(exc)}
    if not isinstance(out, dict):
        return {"ok": False, "section": section,
                "error": f"helper returned non-object JSON: {out!r:.200}"}
    # A helper tags its output with its section name. A reply tagged
    # with a DIFFERENT section is the previous call's leftover (the
    # stream went stale after a timeout) — valid JSON, wrong data.
    # Drop the connection so the next call starts clean.
    tag = out.get("section")
    if isinstance(tag, str) and tag not in _LUA_PROVIDES.get(lua_file, ()):
        client.reset()
        return {"ok": False, "section": section,
                "error": (f"stale reply: helper reported section "
                          f"{tag!r}, expected one of "
                          f"{_LUA_PROVIDES.get(lua_file, ())}")}
    return out


def measure_fps(client: DFHackClient, sample_seconds: float = 1.0) -> Optional[float]:
    """Estimate game FPS from the tick counter over a wall-clock window.

    DF advances ``cur_year_tick`` once per frame while unpaused, so
    ticks/second ~= FPS. Returns None when the game is paused (ticks do
    not advance) or the reads fail. Costs ``sample_seconds`` of wall time;
    only call when the caller explicitly wants FPS.
    """
    code = "print(df.global.cur_year_tick)"
    try:
        t0 = int(client.run_lua(code).strip())
    except Exception:
        return None
    time.sleep(sample_seconds)
    try:
        t1 = int(client.run_lua(code).strip())
    except Exception:
        return None
    if t1 <= t0:
        return None  # paused (or stalled) during the sample
    return (t1 - t0) / sample_seconds


def collect(client: DFHackClient, sections: tuple[str, ...] = FAST_SECTIONS,
            timeout: float = 30.0, fps: bool = False,
            lite_units: bool = False,
            water_bbox: Optional[tuple[int, ...]] = None
            ) -> dict[str, Any]:
    """Collect the requested sections into one state document.

    ``sections`` may contain ``"all"``. Unknown names raise ValueError.
    Always includes ``meta`` (versions, timing) and ``errors`` (possibly
    empty). Sections that fail still appear in ``errors``; the rest of
    the document is unaffected. ``lite_units`` (see :func:`run_section`)
    uses the cheap units helper for the ``units`` section.
    ``water_bbox`` is the (x1, y1, z1, x2, y2, z2) fort bbox for the
    ``"water"`` section (R2-14): without it the section refuses with
    a collect error — the scan is never run without a bbox, and
    never full-map.
    """
    if "all" in sections:
        # "all" = fast sections; designations only when named explicitly.
        wanted = list(FAST_SECTIONS)
        extra = [s for s in sections if s != "all"]
    else:
        wanted = []
        extra = list(sections)
    for s in extra:
        if s not in SECTIONS:
            raise ValueError(f"unknown section: {s!r} "
                             f"(choose from {', '.join(SECTIONS)})")
        if s not in wanted:
            wanted.append(s)

    started = time.time()
    meta: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "collected_at": int(time.time()),
        "fps": None,
        "fps_measured": False,
        # Which sections this collect attempted: a partial
        # collect (jobs-only poll) must not read as blind on
        # sections it never asked for (planner
        # .survival_blind_sections scopes to this list; older
        # collects without it are full-collect documents).
        "sections": list(wanted),
    }
    try:
        meta["version"] = client.get_version()
    except Exception as exc:  # noqa: BLE001 - version is best-effort
        meta["version"] = {"error": str(exc)}

    state: dict[str, Any] = {"meta": meta, "errors": []}
    ran: dict[str, dict[str, Any]] = {}
    # Per-helper wall time (tick-collect-latency): meta.took_ms
    # alone could not say WHICH section ate a 300 s tick, and the
    # journal carried model_call_timing but no collect split.
    # Keyed by Lua file (stocks.lua serves stocks+items in one
    # call — one entry, counted once) plus the embedded
    # caravans/water probes by section name. Additive meta only:
    # no section content changes.
    section_ms: dict[str, int] = {}
    meta["section_ms"] = section_ms
    for section in wanted:
        if section == "caravans":
            # R2-5: the caravan dump is an embedded Lua probe
            # (trade_screen.CARAVAN_DUMP_LUA), not a file-backed
            # section — run it and parse it here. A dump failure
            # is a collect error, not a silent empty list.
            _t0 = time.monotonic()
            out = run_caravan_dump(client, timeout=timeout)
            section_ms[section] = round(
                (time.monotonic() - _t0) * 1000)
            if not out.get("ok", False):
                state["errors"].append(
                    {"section": section,
                     "error": out.get("error", "unknown helper failure")})
                continue
            state["caravans"] = out["caravans"]
            continue
        if section == "water":
            # R2-14: the bounded fort-bbox water scan (embedded
            # probe, flood.FORT_WATER_SCAN_LUA), not a file-backed
            # section — run it and parse it here. Without a bbox
            # the scan refuses (never full-map); a scan failure
            # is a collect error, not a silent empty list.
            if water_bbox is None:
                state["errors"].append(
                    {"section": section,
                     "error": "water scan needs a bbox "
                              "(x1, y1, z1, x2, y2, z2) — refusing "
                              "rather than scanning full-map"})
                continue
            _t0 = time.monotonic()
            out = run_fort_water_scan(client, water_bbox,
                                      timeout=timeout)
            section_ms[section] = round(
                (time.monotonic() - _t0) * 1000)
            if not out.get("ok", False):
                state["errors"].append(
                    {"section": section,
                     "error": out.get("error", "unknown helper failure")})
                continue
            state["water"] = {"tiles": out["tiles"],
                              "bbox": [int(v) for v in water_bbox],
                              "scan_seconds": out.get("scan_seconds")}
            continue
        lua_file = _SECTION_LUA[section]
        if lite_units and section == "units":
            lua_file = "units_lite.lua"
        if lua_file in ran:
            out = ran[lua_file]
        else:
            _t0 = time.monotonic()
            out = run_section(client, section, timeout=timeout,
                              lite_units=lite_units)
            if (not out.get("ok", False)
                    and lua_file in SURVIVAL_LUA
                    and timeout >= 30.0):
                # Survival-section retry (see SURVIVAL_LUA):
                # one longer attempt after a reset, so a stale
                # stream from the timed-out call cannot poison
                # it (run_section's stale-reply guard is the
                # second line). Fast polls (timeout < 30) never
                # pay this. section_ms covers both attempts;
                # meta.section_retries names the retry.
                try:
                    client.reset()
                except Exception:  # noqa: BLE001 - retry anyway
                    pass
                meta.setdefault("section_retries", {})[
                    lua_file] = 1
                _retry = run_section(
                    client, section,
                    timeout=SURVIVAL_RETRY_TIMEOUT,
                    lite_units=lite_units)
                if _retry.get("ok", False):
                    out = _retry
                else:
                    out = {"ok": False, "section": section,
                           "error": (
                               f"{out.get('error', 'failed')} "
                               f"(survival retry at "
                               f"{SURVIVAL_RETRY_TIMEOUT:.0f}s "
                               f"also failed: "
                               f"{_retry.get('error', 'failed')})")}
            section_ms[lua_file] = round(
                (time.monotonic() - _t0) * 1000)
            ran[lua_file] = out
        if not out.get("ok", False):
            state["errors"].append(
                {"section": section,
                 "error": out.get("error", "unknown helper failure")})
            continue
        for key in _LUA_PROVIDES[lua_file]:
            # A shared file (stocks.lua) may provide a section that was
            # not requested; only expose requested keys.
            if key in wanted and key in out:
                state[key] = out[key]

    if fps:
        # Only meaningful unpaused; measure after the (fast) sections.
        paused = None
        try:
            status = state.get("status") or {}
            paused = status.get("paused")
        except Exception:
            paused = None
        if paused is False:
            value = measure_fps(client)
            if value is not None:
                meta["fps"] = round(value, 1)
                meta["fps_measured"] = True

    meta["took_ms"] = round((time.time() - started) * 1000)
    return state


# -- text rendering ------------------------------------------------------

def _fmt_pos(pos: Optional[list]) -> str:
    if not pos:
        return "?"
    return f"[{pos[0]},{pos[1]},{pos[2]}]"


def _worst_needs(unit: dict[str, Any], n: int = 3) -> str:
    needs = unit.get("needs") or []
    if not needs:
        return "-"
    worst = sorted(needs, key=lambda x: x.get("focus", 0))[:n]
    return ", ".join(
        f"{w.get('need')} focus {w.get('focus')}" for w in worst)


# Weather / season announcements are not combat (RA-1). The
# game's reports vector carries every announcement too — live
# scratch 2026-12-08, clean base: announcements and reports were
# the identical 4 entries (ids 1-4, incl. WEATHER_BECOMES_CLEAR
# "The weather has cleared." and WEATHER_BECOMES_RAIN "It has
# started raining.") — so rendering both lists verbatim printed
# every announcement twice, the second copy labelled "Combat
# reports". assembler._reports already filters this way; the
# text rendering must too. Type decides when present
# (WEATHER_* / SEASON_*), opening words are the fallback for
# old collects — same rule as assembler._is_weather, kept local
# because observe is the low-level layer assembler builds on.
_WEATHER_PREFIXES = (
    "It has started raining", "It has stopped raining",
    "The weather has cleared",
    "It is now spring", "It is now summer",
    "It is now autumn", "It is now winter",
    "It has started snowing", "It has stopped snowing",
)


def _is_weather_entry(entry: dict[str, Any]) -> bool:
    atype = entry.get("announcement_type")
    if isinstance(atype, str) and atype.strip():
        return atype.strip().startswith(("WEATHER_", "SEASON_"))
    text = entry.get("text")
    return isinstance(text, str) and text.startswith(
        _WEATHER_PREFIXES)


def _combat_entries(reports: dict[str, Any]) -> list[dict[str, Any]]:
    """The reports-vector entries that are actually combat: not
    already shown as an announcement (same year/time/text), not
    a weather/season announcement, and not a repeat of an entry
    already kept. Malformed (non-dict) entries are dropped."""
    def key_of(e: dict[str, Any]) -> tuple:
        # Unhashable field values (a malformed collect) key on
        # their repr — never a crash in the renderer.
        return tuple(
            v if isinstance(v, (str, int, float, bool, type(None)))
            else repr(v)
            for v in (e.get("year"), e.get("time"), e.get("text")))

    shown = {
        key_of(a)
        for a in reports.get("announcements") or []
        if isinstance(a, dict)}
    kept: list[dict[str, Any]] = []
    for r in reports.get("reports") or []:
        if not isinstance(r, dict):
            continue
        key = key_of(r)
        if key in shown or _is_weather_entry(r):
            continue
        shown.add(key)
        kept.append(r)
    return kept


def render_text(state: dict[str, Any]) -> str:
    """Compact human-readable rendering of a state document from collect().

    Dense but complete: counts first, short lists, no boilerplate. Used
    as the first thing an LLM agent reads; the JSON is the authority.
    """
    lines: list[str] = []
    meta = state.get("meta") or {}
    status = state.get("status") or {}
    ver = meta.get("version") or {}

    if status:
        lines.append(
            f"{status.get('fort_name') or status.get('save_dir') or 'Fort'} "
            f"— {status.get('date')} {status.get('season')}, "
            f"tick {status.get('year_tick')}, "
            f"{'PAUSED' if status.get('paused') else 'RUNNING'}, "
            f"focus {status.get('focus')}, "
            f"DF {ver.get('dwarf_fortress_version', '?')} / "
            f"DFHack {ver.get('dfhack_version', '?')}")
        pop = status.get("population") or {}
        lines.append(
            f"Pop: {pop.get('citizens')} citizens "
            f"({pop.get('jobless')} jobless), {pop.get('animals')} animals, "
            f"{pop.get('total_active_units')} units active, "
            f"{pop.get('threats')} threats")
    if meta.get("fps_measured"):
        lines.append(f"FPS: {meta.get('fps')}")
    elif meta.get("fps") is None and status.get("paused"):
        lines.append("FPS: n/a (paused)")

    stocks = state.get("stocks")
    if stocks:
        # VG-17 / audit #13: the food number is the usable
        # TOTAL (process-only plants included, rotten/
        # forbidden excluded since 2026-12-13) and edible raw is
        # its eat-now subset — the same gloss as the assembler
        # head ("food N total (edible raw M)"), so the two
        # renderings agree on what each number means. "u" is
        # units; "in N stacks" states the unit/stack relation
        # (one stack = one item pile holding several units).
        # The incl./excl. detail only rides on collects new
        # enough to carry edible_raw_units: the VG-17 Lua also
        # added fruit + prepared meals to the food sums, so the
        # detail is only asserted for those collects. An old
        # collect still reads "food N total", never a bare
        # "food N" — exactly as the assembler head does.
        edible_raw = stocks.get("edible_raw_units")
        if isinstance(edible_raw, int) and not isinstance(edible_raw, bool):
            food_txt = (
                f"food {stocks.get('food_units')}u total "
                f"in {stocks.get('food_stacks')} stacks "
                f"(usable stock: incl. process-only plants "
                f"+ prepared meals, excl. rotten/forbidden), "
                f"edible raw {edible_raw}u (eat-now subset: "
                f"raw edibles only, excl. rotten/forbidden/"
                f"meals)"
            )
        else:
            food_txt = (
                f"food {stocks.get('food_units')}u total "
                f"in {stocks.get('food_stacks')} stacks"
            )
        # Headlines name unreachable stock separately when
        # the reach probe has run (RR3-1 textiles, RR4-4
        # wood/stone/gems/corpses): "thread 1164 (0 reachable,
        # 1164 unreachable)" — the bare headline read as
        # usable stock.
        def _textile_txt(label: str, key: str) -> str:
            total = stocks.get(key)
            from .thread_reach import REACH_KEYS
            reach_key, known_key = REACH_KEYS[key]
            reach = stocks.get(reach_key)
            if stocks.get(known_key) is True \
                    and isinstance(total, int) \
                    and not isinstance(total, bool) \
                    and isinstance(reach, int) \
                    and not isinstance(reach, bool) \
                    and reach < total:
                return (f"{label} {total} ({reach} reachable, "
                        f"{total - reach} unreachable)")
            return f"{label} {total}"
        lines.append(
            f"Stocks: drink {stocks.get('drink_units')}u "
            f"in {stocks.get('drink_stacks')} stacks, "
            f"{food_txt}, "
            f"seeds {stocks.get('seeds_units')}, "
            f"{_textile_txt('wood', 'wood_units')}, "
            f"{_textile_txt('stone', 'stone_units')}, "
            f"{_textile_txt('cloth', 'cloth_units')}, "
            f"{_textile_txt('thread', 'thread_units')}, "
            f"metal bars {stocks.get('metal_bar_units')}, "
            f"barrels {stocks.get('barrels')}, bins {stocks.get('bins')}")
        # RR4-4: stranded gems/corpses/garments named when
        # known — these have no headline in the line above,
        # so unreachable stock would otherwise vanish.
        from .thread_reach import unreachable_stock as _unreach
        _stranded = []
        for _label, _key in (("rough gem(s)", "rough_gem_units"),
                             ("corpse(s)", "corpse_units")):
            _n = _unreach(stocks, _key)
            if _n:
                _stranded.append(f"{_n} {_label}")
        _g_reach = stocks.get("garments_reachable")
        _g_loose = stocks.get("garments_loose_total")
        if stocks.get("garments_reachable_known") is True \
                and isinstance(_g_reach, dict) \
                and isinstance(_g_loose, dict):
            _g_n = sum(
                max(0, _g_loose[s] - _g_reach[s])
                for s in _g_loose
                if isinstance(_g_loose.get(s), int)
                and isinstance(_g_reach.get(s), int))
            if _g_n:
                _stranded.append(f"{_g_n} garment(s)")
        if _stranded:
            lines.append(
                "  Stranded out of reach: "
                + ", ".join(_stranded)
                + " (counted in headlines, not usable).")
        mats = stocks.get("by_material") or []
        if mats:
            lines.append("  by material: " + ", ".join(
                f"{m['type']} {m['material']} x{m['units']}"
                for m in mats[:12]))

    items = state.get("items")
    if items:
        by_type = items.get("by_type") or []
        lines.append(
            f"Items: {items.get('total_stacks')} stacks / "
            f"{items.get('total_units')} units in play; "
            + ", ".join(
                f"{e['type']} {e['units']}" for e in by_type[:15]))

    units = state.get("units")
    if units:
        lines.append(f"Citizens ({units.get('citizen_count')}):")
        for u in units.get("citizens") or []:
            job = u.get("job")
            job_s = (f"{job['type']} @{_fmt_pos(job.get('pos'))}"
                     if job else "idle")
            stress = u.get("stress") or {}
            ctr = u.get("counters") or {}
            skills = u.get("skills") or []
            top_skills = ", ".join(
                f"{s['skill']} {s['rating']}" for s in skills[:4])
            lines.append(
                f"  {u.get('name')} ({u.get('profession')}, "
                f"{u.get('age'):.0f}y, "
                f"{'F' if u.get('sex') == 0 else 'M'}) "
                f"{job_s} @{_fmt_pos(u.get('pos'))} | "
                f"stress {stress.get('category')}/6 "
                f"(lvl {stress.get('level')}) | "
                f"hunger {ctr.get('hunger')} thirst {ctr.get('thirst')} "
                f"sleep {ctr.get('sleepiness')} | "
                f"mood {u.get('mood_name')} | "
                f"wounds {u.get('wound_count')} | "
                f"needs: {_worst_needs(u)}"
                + (f" | skills: {top_skills}" if top_skills else ""))
            labs = u.get("labors") or []
            if labs:
                lines.append(f"    labors: {', '.join(labs)}")
        hostiles = units.get("hostiles") or []
        if hostiles:
            lines.append("Hostiles:")
            for h in hostiles:
                lines.append(
                    f"  {h.get('name')} ({h.get('race')}) "
                    f"@{_fmt_pos(h.get('pos'))}")

    buildings = state.get("buildings")
    if buildings:
        summary = buildings.get("summary") or []
        lines.append(
            f"Buildings ({buildings.get('count')}): "
            + (", ".join(f"{s['type']} x{s['count']}" for s in summary)
               or "none"))
        for b in (buildings.get("list") or [])[:20]:
            lines.append(
                f"  {b.get('type')} #{b.get('id')} "
                f"@{_fmt_pos(b.get('center'))} "
                f"stage {b.get('construction_stage')} "
                f"jobs {b.get('jobs')} items {b.get('contained_items')}")

    jobs = state.get("jobs")
    if jobs:
        counts = jobs.get("counts_by_type") or []
        lines.append(
            f"Jobs queued: {jobs.get('count')} "
            + (f"({', '.join(f'{c['type']} x{c['count']}' for c in counts)})"
               if counts else "(none)"))
        for j in (jobs.get("list") or [])[:15]:
            lines.append(
                f"  #{j.get('id')} {j.get('type')} "
                f"@{_fmt_pos(j.get('pos'))}")
        orders = jobs.get("manager_orders") or []
        lines.append(f"Manager orders: {jobs.get('manager_order_count')}")
        for o in orders[:10]:
            lines.append(
                f"  {o.get('job_type_name') or o.get('job_type')} "
                f"left {o.get('amount_left')}/{o.get('amount_total')}")

    reports = state.get("reports")
    if reports:
        anns = reports.get("announcements") or []
        lines.append(
            f"Announcements ({reports.get('announcement_count')} total, "
            f"last {len(anns)}):")
        for a in anns:
            lines.append(f"  [{a.get('year')}-{a.get('time')}] "
                         f"{a.get('text')}")
        # RA-1: the reports vector repeats every announcement;
        # only the entries that are actually combat print here,
        # once each (see _combat_entries).
        reps = _combat_entries(reports)
        lines.append(
            f"Combat reports ({reports.get('report_count')} total, "
            f"last {len(reps)}):")
        for r in reps:
            lines.append(f"  {r.get('text')}")

    map_s = state.get("map")
    if map_s:
        lines.append(
            f"Map: {map_s.get('size_tiles')} tiles, "
            f"{map_s.get('z_levels')} z-levels, "
            f"region {map_s.get('region_x')},{map_s.get('region_y')}, "
            f"plants {map_s.get('plants_total')} "
            f"(trees {map_s.get('trees')}, shrubs {map_s.get('shrubs')})")

    des = state.get("designations")
    if des:
        by_type = des.get("dig_by_type") or []
        dig_s = ", ".join(f"{e['type']} x{e['count']}" for e in by_type)
        # smooth_by_value decodes designation.smooth (1 = smooth,
        # 2 = engrave — plain ints, proved live 2026-12-04).
        by_value = {e.get("value"): e.get("count")
                    for e in des.get("smooth_by_value") or []
                    if isinstance(e, dict)}
        smooth_s = (f"smooth x{by_value.get(1, 0)}, "
                    f"engrave x{by_value.get(2, 0)}")
        lines.append(
            f"Designations: {des.get('dig_total')} dig tiles "
            f"({dig_s or 'none'}), "
            f"{des.get('smooth_total')} smooth ({smooth_s}), "
            f"scan {des.get('scan_seconds'):.1f}s")

    # R2-14: the slow-cadence water scan — tile count + scan cost
    # only; the flood detection (if any) rides the snapshot's
    # Flood section, not this line.
    water = state.get("water")
    if isinstance(water, dict):
        tiles = water.get("tiles") or []
        secs = water.get("scan_seconds")
        secs_txt = (f"{secs:.1f}s" if isinstance(secs, (int, float))
                    and not isinstance(secs, bool) else "?s")
        lines.append(
            f"Water scan: {len(tiles)} water tiles in the fort "
            f"bbox, scan {secs_txt}")

    for err in state.get("errors") or []:
        lines.append(
            f"SECTION FAILED [{err.get('section')}]: {err.get('error')}")

    return "\n".join(lines) + "\n"
