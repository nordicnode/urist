"""Depot site derivation: run the wagon-path probe and rank candidates.

The gap this closes (daemon.py ~line 2860): ``trading.plan_depot``
needs candidate site dicts, and no code produced them. This module
runs ``probe_depot.lua`` once against a list of candidate 5x5 rects
(the caller gets the rects from ``placement.find_sites(kind="depot")``
— free rects near the fort centre — via :func:`rects_from_placement_sites`),
assembles the candidate dicts in the exact shape
``trading.depot_site_ok`` expects, ranks them, and feeds them to
``trading.plan_depot``.

Fail closed throughout: a gate the probe cannot establish is
``None`` (unknown) in the candidate, and ``depot_site_ok`` refuses
any site with an unknown gate — a depot is never planned on a guess.
A probe result that is malformed (wrong types, bad coordinates)
raises :class:`DepotProbeError` instead of producing candidates.

This module does NOT wire anything into the daemon or the planner:
the coordinator does that (see docs/integrations/INTEGRATION.md).
It also does NOT change ``depot_site_ok`` / ``plan_depot`` semantics.
"""

from __future__ import annotations

import math
from typing import Any, Optional

from dfhack_rpc import DFHackClient

from . import trading
from .actions import _run_helper

PROBE_NAME = "probe_depot.lua"

#: The depot footprint (TRADING.md §2.2: 5x5).
DEPOT_SIZE = 5

#: "Near the trade stockpile": Chebyshev distance from the rect
#: centre, in tiles. A judgement call, not a doc number — TRADING.md
#: says "near" without a distance. The Lua probe uses the same
#: value; keep the two in sync. Flagged as tunable in docs/integrations/INTEGRATION.md.
NEAR_STOCKPILE_TILES = 20

#: Parking sides the probe reports, in the order it tries them.
PARKING_SIDES = ("north", "south", "east", "west")

#: Gates ``depot_site_ok`` requires, in the order it checks them.
#: A candidate carries every one of these keys; an unestablished
#: gate is None (unknown), never omitted, so the refusal names it.
DEPOT_GATES = ("free", "inside", "wagon_accessible", "parking_free",
               "edge_distance", "near_stockpile", "blocks_corridor")


class DepotProbeError(ValueError):
    """The depot probe failed or returned malformed output.

    A subclass of ValueError so callers can catch it as a value
    problem; distinct so a probe failure is never confused with a
    transport failure (DFHackError) or a refused site (which is a
    normal, returned outcome, not an exception).
    """


# -- strict validation (same style as trading._require_*) ---------------

def _require_dict(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{field} must be a dict, got "
                        f"{type(value).__name__}")
    return value


def _require_list(value: Any, field: str) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError(f"{field} must be a list, got "
                        f"{type(value).__name__}")
    return value


def _require_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an int, got "
                        f"{type(value).__name__}")
    return value


def _require_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number, got "
                        f"{type(value).__name__}")
    if not math.isfinite(value):
        raise ValueError(f"{field} must be finite, got {value!r}")
    return float(value)


def _pos3(value: Any, field: str) -> tuple[int, int, int]:
    """A [x, y, z] position: 3 non-negative ints, bools rejected.

    A negative coordinate is malformed (map coordinates start at 0);
    a bool is malformed (True is an int in Python, but never a tile).
    """
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or not all(isinstance(v, int)
                       and not isinstance(v, bool) for v in value)):
        raise TypeError(f"{field} must be 3 ints, got {value!r}")
    if any(v < 0 for v in value):
        raise ValueError(f"{field} must be non-negative, "
                         f"got {value!r}")
    return (value[0], value[1], value[2])


def _bool_or_none(value: Any, field: str) -> Optional[bool]:
    """A probe gate: True/False, or None when the probe could not
    establish it. Anything else is a corrupt probe, not an unknown."""
    if value is None:
        return None
    if not isinstance(value, bool):
        raise TypeError(f"{field} must be a bool or null, got "
                        f"{type(value).__name__}")
    return value


def _int_or_none(value: Any, field: str,
                 *, minimum: Optional[int] = None) -> Optional[int]:
    if value is None:
        return None
    value = _require_int(value, field)
    if minimum is not None and value < minimum:
        raise ValueError(f"{field} must be >= {minimum}, "
                         f"got {value}")
    return value


def _number_or_none(value: Any, field: str,
                    *, minimum: Optional[float] = None
                    ) -> Optional[float]:
    if value is None:
        return None
    value = _require_number(value, field)
    if minimum is not None and value < minimum:
        raise ValueError(f"{field} must be >= {minimum}, "
                         f"got {value}")
    return value


# -- probe output -> candidate dicts --------------------------------------

def assemble_candidates(probe: Any) -> list[dict[str, Any]]:
    """Assemble ``depot_site_ok`` candidate dicts from probe output.

    ``probe`` is the parsed JSON object ``probe_depot.lua`` printed.
    Every site becomes one candidate with exactly the keys
    ``depot_site_ok`` reads (``pos``, ``free``, ``inside``,
    ``wagon_accessible``, ``parking_free``, ``edge_distance``,
    ``near_stockpile``, ``blocks_corridor``) plus informational
    extras (``problems``, ``parking_side``, ``wagon_path_length``,
    ``wagon_capped``, ``stockpile_distance``, ``corridor_distance``,
    ``outside_tiles``). A gate key missing from a site is unknown
    (None) — the site is refused, not guessed. A gate with the wrong
    type, a bad position, or a malformed envelope raises
    :class:`DepotProbeError`: absence is unknown, corruption is an
    error.
    """
    p = _require_dict(probe, "depot probe output")
    if p.get("ok") is not True:
        raise DepotProbeError(
            "depot probe failed: "
            f"{p.get('error') or p!r:.200}")
    if p.get("probe") is not None and p.get("probe") != "depot":
        raise DepotProbeError(
            "depot probe output is for a different probe: "
            f"{p.get('probe')!r}")
    sites = _require_list(p.get("sites"), "depot probe sites")
    candidates: list[dict[str, Any]] = []
    for i, raw in enumerate(sites):
        site = _require_dict(raw, f"depot probe site {i}")
        pos = _pos3(site.get("pos"), f"depot probe site {i} pos")
        problems = site.get("problems")
        if problems is None:
            problems = []
        problems = _require_list(problems,
                                 f"depot probe site {i} problems")
        for problem in problems:
            if not isinstance(problem, str):
                raise DepotProbeError(
                    f"depot probe site {i} problem must be a str, "
                    f"got {problem!r}")
        parking_side = site.get("parking_side")
        if parking_side is not None and parking_side not in PARKING_SIDES:
            raise DepotProbeError(
                f"depot probe site {i} parking_side must be one of "
                f"{PARKING_SIDES} or null, got {parking_side!r}")
        try:
            candidate: dict[str, Any] = {
                "pos": [pos[0], pos[1], pos[2]],
                "free": _bool_or_none(site.get("free"),
                                      f"site {i} free"),
                "inside": _bool_or_none(site.get("inside"),
                                        f"site {i} inside"),
                "wagon_accessible": _bool_or_none(
                    site.get("wagon_accessible"),
                    f"site {i} wagon_accessible"),
                "parking_free": _bool_or_none(
                    site.get("parking_free"), f"site {i} parking_free"),
                # edge_distance may be negative for a rect hanging
                # off the map: depot_site_ok refuses it (< 10), so
                # no minimum is enforced here.
                "edge_distance": _int_or_none(
                    site.get("edge_distance"),
                    f"site {i} edge_distance"),
                "near_stockpile": _bool_or_none(
                    site.get("near_stockpile"),
                    f"site {i} near_stockpile"),
                "blocks_corridor": _bool_or_none(
                    site.get("blocks_corridor"),
                    f"site {i} blocks_corridor"),
                "problems": list(problems),
                "parking_side": parking_side,
                "wagon_path_length": _int_or_none(
                    site.get("wagon_path_length"),
                    f"site {i} wagon_path_length", minimum=0),
                "wagon_capped": _bool_or_none(
                    site.get("wagon_capped"),
                    f"site {i} wagon_capped"),
                "stockpile_distance": _int_or_none(
                    site.get("stockpile_distance"),
                    f"site {i} stockpile_distance", minimum=0),
                "corridor_distance": _number_or_none(
                    site.get("corridor_distance"),
                    f"site {i} corridor_distance", minimum=0.0),
                "outside_tiles": _int_or_none(
                    site.get("outside_tiles"),
                    f"site {i} outside_tiles", minimum=0),
            }
        except (TypeError, ValueError) as exc:
            raise DepotProbeError(
                f"depot probe site {i} is malformed: {exc}") from exc
        candidates.append(candidate)
    return candidates


# -- ranking ---------------------------------------------------------------

def rank_depot_candidates(candidates: Any) -> list[dict[str, Any]]:
    """Rank candidates for ``plan_depot`` (first legal site wins).

    Legal sites first (per ``depot_site_ok``); among legal sites the
    closest to the map edge first (shortest wagon haul, least
    exposure — still >= 10 tiles by the gate), then the closest to
    the trade stockpile, then position for stability. Illegal sites
    follow, fewest refusals first, so the plan's refusal text names
    the most promising site first. Returns a new list; the input
    order is preserved for equal keys. A malformed candidate raises
    from ``depot_site_ok`` (TypeError) — fail closed, never ranked.
    """
    cands = _require_list(candidates, "depot candidates")
    scored: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for cand in cands:
        site = _require_dict(cand, "depot candidate")
        verdict = trading.depot_site_ok(site)
        pos = site["pos"]
        pos_key = (pos[0], pos[1], pos[2])
        edge = site.get("edge_distance")
        edge_key = edge if isinstance(edge, int) \
            and not isinstance(edge, bool) else 10 ** 9
        stock = site.get("stockpile_distance")
        stock_key = stock if isinstance(stock, (int, float)) \
            and not isinstance(stock, bool) else 10 ** 9
        if verdict["ok"]:
            key = (0, edge_key, stock_key, pos_key)
        else:
            key = (1, len(verdict["refusals"]), edge_key, pos_key)
        scored.append((key, site))
    scored.sort(key=lambda item: item[0])
    return [site for _, site in scored]


# -- rects in ---------------------------------------------------------------

def rects_from_placement_sites(sites: Any) -> list[list[int]]:
    """Rect top-left corners from ``placement.find_sites`` output.

    ``find_sites(kind="depot")`` returns verified free 5x5 rects
    near the fort centre; this extracts their positions for the
    probe. A site with the wrong footprint is malformed — a depot
    rect is always 5x5, and probing any other size would answer a
    question nobody asked.
    """
    site_list = _require_list(sites, "placement sites")
    rects: list[list[int]] = []
    for i, raw in enumerate(site_list):
        site = _require_dict(raw, f"placement site {i}")
        width = site.get("width")
        height = site.get("height")
        if width is not None and width != DEPOT_SIZE:
            raise ValueError(
                f"placement site {i} width must be {DEPOT_SIZE}, "
                f"got {width!r}")
        if height is not None and height != DEPOT_SIZE:
            raise ValueError(
                f"placement site {i} height must be {DEPOT_SIZE}, "
                f"got {height!r}")
        pos = _pos3(site.get("pos"), f"placement site {i} pos")
        rects.append([pos[0], pos[1], pos[2]])
    return rects


#: Stockpile categories that hold trade goods (the sell list's
#: finished goods live here — TRADING.md §8). A stockpile carrying
#: one of these is the trade stockpile the depot should sit near.
TRADE_STOCKPILE_CATEGORIES = ("finished_goods", "furniture")


def trade_stockpile_pos(stockpiles: Any) -> Optional[list[int]]:
    """The trade stockpile's centre, or None when none is named.

    ``stockpiles`` is the ``ScoreContext.stockpiles`` list
    (``{"categories": [...], "pos": [x, y, z], "size": n}`` entries
    from ``placement.build_score_context``). The depot's
    near-stockpile gate needs ONE stockpile to be near — the one
    holding trade goods. Preference order: a stockpile carrying a
    trade-goods category (finished goods first, then furniture);
    else the fort's only stockpile, when there is exactly one
    (naming the only storage is not a guess); else None — the
    depot plan is then refused (fail closed) until a trade
    stockpile is named. Malformed entries are skipped, never
    trusted; a stockpile without a readable 3-pos cannot anchor
    the gate.
    """
    if not isinstance(stockpiles, list):
        return None
    usable: list[tuple[list[str], list[int]]] = []
    for raw in stockpiles:
        if not isinstance(raw, dict):
            continue
        pos = raw.get("pos")
        if (not isinstance(pos, list) or len(pos) != 3
                or not all(isinstance(v, int)
                           and not isinstance(v, bool) for v in pos)):
            continue
        cats = raw.get("categories") or []
        if not isinstance(cats, list):
            cats = []
        usable.append(([str(c) for c in cats], list(pos)))
    for wanted in TRADE_STOCKPILE_CATEGORIES:
        for cats, pos in usable:
            if wanted in cats:
                return pos
    if len(usable) == 1:
        return usable[0][1]
    return None


def _validate_probe_inputs(rects: Any, stockpile_pos: Any,
                           corridor: Any, max_steps: Any
                           ) -> tuple[list[list[int]],
                                      Optional[tuple[int, int, int]],
                                      Optional[tuple[tuple[int, int,
                                                           int],
                                                     tuple[int, int,
                                                           int]]],
                                      Optional[int]]:
    rect_list = _require_list(rects, "depot rects")
    if not rect_list:
        raise ValueError("no depot rects to probe: pass candidate "
                         "rects from placement.find_sites(kind="
                         "\"depot\"); an empty probe answers nothing")
    parsed_rects = [_pos3(r, f"depot rect {i}")
                    for i, r in enumerate(rect_list)]
    stockpile = None
    if stockpile_pos is not None:
        stockpile = _pos3(stockpile_pos, "stockpile_pos")
    corridor_pair = None
    if corridor is not None:
        if (not isinstance(corridor, (list, tuple))
                or len(corridor) != 2):
            raise TypeError("corridor must be a pair of [x, y, z] "
                            f"points, got {corridor!r}")
        corridor_pair = (_pos3(corridor[0], "corridor start"),
                         _pos3(corridor[1], "corridor end"))
    steps = None
    if max_steps is not None:
        steps = _require_int(max_steps, "max_steps")
        if steps <= 0:
            raise ValueError(f"max_steps must be positive, "
                             f"got {steps}")
    return ([list(r) for r in parsed_rects], stockpile,
            corridor_pair, steps)


# -- run the probe ----------------------------------------------------------

def probe_depot_sites(client: DFHackClient,
                      rects: Any,
                      *,
                      stockpile_pos: Any = None,
                      corridor: Any = None,
                      max_steps: Any = None,
                      timeout: float = 30.0) -> dict[str, Any]:
    """Probe candidate rects and return ranked depot candidates.

    ``rects`` is a list of [x, y, z] top-left corners of 5x5 rects
    (from :func:`rects_from_placement_sites`). ``stockpile_pos`` is
    the trade stockpile position, or None (then ``near_stockpile``
    is unknown and every site is refused — pass the stockpile when
    one exists). ``corridor`` is the main-corridor centreline as a
    pair of [x, y, z] points, or None (then ``blocks_corridor`` is
    unknown and every site is refused). ``max_steps`` caps the Lua
    wagon flood-fill; None takes the probe default (120000).

    Returns ``{"candidates": [...], "sites_checked": n,
    "legal": n, "map": {...}|None}``. Transport failures
    (DFHackError) and non-object JSON (ValueError) propagate from
    the helper — the caller maps those to "outcome unknown". A
    probe that ran and reported ``ok: false``, or malformed probe
    output, raises :class:`DepotProbeError`.
    """
    parsed_rects, stockpile, corridor_pair, steps = \
        _validate_probe_inputs(rects, stockpile_pos, corridor,
                               max_steps)
    params: dict[str, Any] = {
        "rects": parsed_rects,
        "stockpile": list(stockpile) if stockpile else None,
        "corridor": ([list(corridor_pair[0]),
                      list(corridor_pair[1])]
                     if corridor_pair else None),
    }
    if steps is not None:
        params["max_steps"] = steps
    out = _run_helper(client, PROBE_NAME, params, timeout=timeout)
    candidates = assemble_candidates(out)
    ranked = rank_depot_candidates(candidates)
    probe_map = out.get("map") if isinstance(out.get("map"), dict) \
        else None
    legal = 0
    for cand in ranked:
        if trading.depot_site_ok(cand)["ok"]:
            legal += 1
    return {"candidates": ranked,
            "sites_checked": len(ranked),
            "legal": legal,
            "map": probe_map}


def plan_depot_from_probe(client: DFHackClient,
                          state: Any,
                          rects: Any,
                          *,
                          stockpile_pos: Any = None,
                          corridor: Any = None,
                          max_steps: Any = None,
                          radius: Any = None,
                          radius_honored: Any = True,
                          radius_clipped: Any = None,
                          timeout: float = 30.0) -> dict[str, Any]:
    """Probe, rank, and feed the candidates to ``plan_depot``.

    The same arguments as :func:`probe_depot_sites`, plus the
    observe ``state`` for ``trading.plan_depot``. Returns
    ``{"plan": plan, "candidates": [...], "sites_checked": n,
    "legal": n}`` where ``plan`` is the ``plan_depot`` result
    (``buildable`` only when a legal site exists, no depot exists
    yet, and a material is available). The coordinator then calls
    ``actions.build_depot(client, tuple(plan["site"]["pos"]),
    material=plan["material"]["stock"])`` when ``buildable``.
    """
    probed = probe_depot_sites(
        client, rects, stockpile_pos=stockpile_pos,
        corridor=corridor, max_steps=max_steps, timeout=timeout)
    plan = trading.plan_depot(
        state, probed["candidates"], radius=radius,
        radius_honored=radius_honored, radius_clipped=radius_clipped)
    return {"plan": plan,
            "candidates": probed["candidates"],
            "sites_checked": probed["sites_checked"],
            "legal": probed["legal"]}
