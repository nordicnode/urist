"""Well route (R2-12): water security before drink runs out.

Pure functions only — no RPC, no live game. Audit on main
f7f2dcc: no build_well action, no well planner rule, no well
site derivation; Well buildings only read back for flood
legitimate-water rects. An unmerged pure-logic module
(track/r2-12-wells 4d1bf8d, wells/pumps/reservoirs) was never
wired to an action or the planner. This module is the lean
wired route: one well, its four components, one verified site.

Grounded facts:
* Wiki (export, Well): components are 1 block + 1 bucket
  (lye/milk-free) + 1 chain or rope + 1 mechanism; the tile is
  open space or a downward slope with adjacent floor; a clear
  vertical path straight down to water at least 3/7 deep
  somewhere below (any distance; stairs/hatches/grates/bars
  block it); no water is needed to BUILD, only to be active;
  badly wounded dwarves drink only water and must be brought
  it in a bucket; a well is the emergency drink source when
  alcohol runs out. Rope is NOT promised here (chain only):
  which item type the game accepts for rope is UNVERIFIED.
* Runtime-enums fixture (live-derived 2026-12-04):
  building_types[18] = Well, item_types BLOCKS/CHAIN/BUCKET,
  job_types ConstructBlocks 81 / MakeChain 121 /
  MakeBucket 128 / ConstructMechanisms 141. TRAPPARTS is the
  mechanism item type (proven live, build_trap).

Live-verified 2026-12-12 (scratch, proof/wells-water-
security/PROOF.md): constructBuilding Well with the block's
material filter; the ConstructBuilding job demands exactly
TRAPPARTS+CHAIN+BUCKET+BLOCKS (block material bound) and
completes; ConstructBlocks direct queue (1 boulder -> 4
blocks); MakeChain dispatch ONLY material-named (bare order
completes vacuously "unknown material Chain"); RAMP_TOP /
EMPTY site shapes, column obstruction, loose counts incl.
empty-bucket and forbidden exclusion; a dwarf Drink job
with BUILDING_WELL_TAG at the well. Still UNVERIFIED:
active/dry read-back (route claims only "built over
verified water"), rope as chain substitute, GiveWater to a
wounded dwarf, pumps/reservoirs breadth (open).
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = [
    "COMPONENTS",
    "WELL_MIN_DEPTH",
    "well_counts",
    "next_well_step",
    "well_attention_item",
    "well_snapshot_line",
]

#: Wiki Well: source at least 3/7 deep somewhere below.
WELL_MIN_DEPTH = 3
#: Drink at/below this (scaled by citizens in well_counts) is
#: the urgent trigger; mirrors planner DRINK_WARN's base.
DRINK_WARN_BASE = 20

#: Component -> (summary stock key, production job type name
#: for queued/ordered dedup). Production routing lives in
#: next_well_step; order is cheapest/most-certain first, the
#: chain (forge + metal) last so a fort without metal still
#: makes the other three before the route waits on it.
COMPONENTS: dict[str, dict[str, str]] = {
    "block": {"stock": "blocks_units", "job": "ConstructBlocks"},
    "bucket": {"stock": "bucket_units", "job": "MakeBucket"},
    "mechanism": {"stock": "mechanism_units",
                  "job": "ConstructMechanisms"},
    "chain": {"stock": "chain_units", "job": "MakeChain"},
}


def _count(value: Any) -> Optional[int]:
    """A non-negative int count, or None when unknown/malformed.
    Bool is not an int; negative is unknown, never a negative
    stock that could suppress or inflate the route."""
    if isinstance(value, int) and not isinstance(value, bool) \
            and value >= 0:
        return value
    return None


def _jobs_of(jobs: Any, name: str) -> int:
    if not isinstance(jobs, list):
        return 0
    return sum(1 for j in jobs if isinstance(j, dict)
               and j.get("type") == name)


def _orders_left(orders: Any, name: str) -> int:
    if not isinstance(orders, list):
        return 0
    total = 0
    for o in orders:
        if not isinstance(o, dict) \
                or o.get("job_type_name") != name:
            continue
        left = _count(o.get("amount_left"))
        if left is None:
            left = _count(o.get("amount_total"))
        total += left if left is not None else 1
    return total


def _wounded(summary: dict[str, Any]) -> int:
    citizens = summary.get("citizen_list")
    if not isinstance(citizens, (list, tuple)):
        return 0
    n = 0
    for c in citizens:
        if isinstance(c, dict):
            w = _count(c.get("wound_count"))
            if w:
                n += 1
    return n


def well_counts(summary: Any) -> dict[str, Any]:
    """The well ledger from a planner summary. Malformed-safe;
    unknown component counts stay None (unknown is never 0 —
    the route holds named instead of producing blind)."""
    s = summary if isinstance(summary, dict) else {}
    buildings = s.get("buildings")
    wells = [b for b in buildings if isinstance(b, dict)
             and b.get("type") == "Well"] \
        if isinstance(buildings, list) else []
    components: dict[str, Optional[int]] = {}
    queued: dict[str, int] = {}
    for name, spec in COMPONENTS.items():
        components[name] = _count(s.get(spec["stock"]))
        queued[name] = _jobs_of(s.get("jobs"), spec["job"]) \
            + _orders_left(s.get("manager_orders"), spec["job"])
    drink = _count(s.get("drink"))
    citizens = _count(s.get("citizens")) or 0
    wounded = _wounded(s)
    warn = max(DRINK_WARN_BASE, citizens)
    urgent = bool(wounded) or (drink is not None
                               and drink <= warn)
    return {
        "wells": len(wells),
        "components": components,
        "queued": queued,
        "missing": [n for n in COMPONENTS
                    if components[n] == 0 and queued[n] == 0],
        "in_flight": [n for n in COMPONENTS
                      if components[n] == 0 and queued[n] > 0],
        "unknown": [n for n in COMPONENTS
                    if components[n] is None],
        "drink": drink, "citizens": citizens,
        "wounded": wounded, "drink_warn": warn,
        "urgent": urgent,
        # Water security is proactive once the fort can staff
        # it, but only a verified site (planner-supplied) lets
        # the proactive half spend components.
        "needed": not wells and citizens > 0,
    }


def _valid_site(site: Any) -> Optional[list[int]]:
    if isinstance(site, (list, tuple)) and len(site) == 3 \
            and all(isinstance(v, int)
                    and not isinstance(v, bool) for v in site):
        return [site[0], site[1], site[2]]
    return None


def _metal_bar_token(summary: dict[str, Any]) -> Optional[str]:
    """The most numerous inorganic BAR material token (e.g.
    "IRON") from the summary's by_material rows, or None.

    Live shape (2026-12-12): {"material": "INORGANIC:IRON",
    "units": 2, "type": "BAR"}; fuel reads "COAL:CHARCOAL"
    and is not a chain metal. Malformed rows are skipped,
    never guessed."""
    rows = summary.get("by_material")
    if not isinstance(rows, list):
        return None
    best: Optional[str] = None
    best_units = 0
    for row in rows:
        if not isinstance(row, dict) \
                or row.get("type") != "BAR":
            continue
        mat = row.get("material")
        units = _count(row.get("units"))
        if not isinstance(mat, str) \
                or not mat.startswith("INORGANIC:") \
                or units is None or units <= best_units:
            continue
        token = mat[len("INORGANIC:"):]
        if token:
            best, best_units = token, units
    return best


def _why(counts: dict[str, Any]) -> str:
    if counts["wounded"]:
        return (f"{counts['wounded']} wounded citizen(s) drink "
                f"only water while recuperating")
    if counts["drink"] is not None \
            and counts["drink"] <= counts["drink_warn"]:
        return (f"drink is {counts['drink']}u (warn "
                f"<={counts['drink_warn']}) with no well as "
                f"the emergency water source")
    return "the fort has no well (water security)"


def _step(counts: dict[str, Any], decision: str, reason: str,
          action: str, kwargs: dict[str, Any],
          goal_key: str) -> dict[str, Any]:
    return {
        "priority": 2 if counts["urgent"] else 4,
        "domain": "needs", "decision": decision,
        "reason": reason, "action": action, "kwargs": kwargs,
        "goal_key": goal_key}


def _held(counts: dict[str, Any], what: str,
          goal_key: str) -> dict[str, Any]:
    msg = f"well held: {what}"
    return _step(counts, msg,
                 f"{_why(counts)}; {what} — held named, "
                 f"never built blind",
                 "log", {"message": msg}, goal_key)


def next_well_step(summary: Any, well_site: Any = None,
                   workshops: Any = None,
                   workshop_site: Any = None,
                   manager: Any = None
                   ) -> Optional[dict[str, Any]]:
    """The single next well step, or None when a well exists,
    nobody can use one, the proactive half has no verified
    site, or production is in flight.

    Order: urgent-without-site held log -> unknown counts held
    -> first missing component (block/bucket/mechanism via
    queue_job at its workshop, building the workshop first
    when a verified workshop site is supplied; chain via
    manager order) -> build_well at the verified site.
    ``workshops`` maps kind -> building id (mason/carpenter/
    mechanic); ``manager`` is the tri-state noble read.
    """
    if not isinstance(summary, dict):
        return None
    if summary.get("has_buildings") is False \
            or summary.get("has_stocks") is False:
        return None  # unknown is never "no well / no stock"
    counts = well_counts(summary)
    if not counts["needed"]:
        return None
    site = _valid_site(well_site)
    if site is None:
        if counts["urgent"]:
            return _held(
                counts,
                "no verified well site (open space over water "
                f">={WELL_MIN_DEPTH}/7 with a clear column) "
                "was derived — channel/dig to water or wait "
                "for the site scan",
                "well:site:held")
        return None  # proactive half waits for a real site
    if counts["unknown"]:
        return _held(
            counts,
            "component counts unknown for "
            + ", ".join(counts["unknown"])
            + " (collect predates the stocks keys)",
            "well:counts:held")
    shops = workshops if isinstance(workshops, dict) else {}
    # (component, workshop kind, queue_job job, raw stock key,
    # raw label) — chain is manager-ordered, handled below.
    queue_routes = {
        "block": ("mason", "construct_blocks", "stone",
                  "1 stone (1 boulder makes 4 blocks)"),
        "bucket": ("carpenter", "make_bucket", "wood",
                   "1 wood"),
        "mechanism": ("mechanic", "construct_mechanisms",
                      "wood", "1 wood"),
    }
    for name in counts["missing"]:
        if name == "chain":
            if manager is False:
                return _held(
                    counts,
                    "no manager for the MakeChain order (a "
                    "chain is forged from a metal bar + fuel; "
                    "the appoint rule owns the manager fix)",
                    "well:chain:held")
            metal = _metal_bar_token(summary)
            if metal is None:
                return _held(
                    counts,
                    "no metal bar in stock for the chain "
                    "(MakeChain must name its metal — a bare "
                    "order completes vacuously as \"unknown "
                    "material Chain\", live 2026-12-12; smelt "
                    "or trade for a metal bar first)",
                    "well:chain:held")
            return _step(
                counts, "order a chain for the well",
                f"{_why(counts)}; components "
                f"{counts['components']} — the chain is the "
                f"missing piece, forged via manager order "
                f"MakeChain naming {metal} (1 metal bar + "
                f"fuel; bare orders complete vacuously, live "
                f"2026-12-12); rope is not promised",
                "manager_order_create",
                {"job_type": "MakeChain", "amount": 1,
                 "ore_token": metal},
                "well:chain")
        kind, job, raw_key, raw_label = queue_routes[name]
        shop_id = shops.get(kind)
        if not (isinstance(shop_id, int)
                and not isinstance(shop_id, bool)):
            wsite = _valid_site(workshop_site)
            if wsite is None:
                return _held(
                    counts,
                    f"no {kind} workshop to make the {name} "
                    f"and no verified workshop site",
                    f"well:{name}:held")
            return _step(
                counts, f"build a {kind} workshop for the well",
                f"{_why(counts)}; the well needs a {name} and "
                f"there is no {kind} workshop to make it",
                "build_workshop",
                {"kind": kind, "pos": wsite},
                f"well:workshop:{kind}")
        raw = _count(summary.get(raw_key))
        if raw == 0:
            return _held(
                counts,
                f"no raw material for the {name} (needs "
                f"{raw_label})",
                f"well:{name}:held")
        return _step(
            counts, f"make a {name} for the well",
            f"{_why(counts)}; components "
            f"{counts['components']} — queue {job} at the "
            f"{kind} workshop ({raw_label})",
            "queue_job",
            {"building_id": shop_id, "job": job, "count": 1},
            f"well:{name}")
    if counts["in_flight"]:
        return None  # game is making it; re-read next tick
    return _step(
        counts, "build the well over verified water",
        f"{_why(counts)}; all components in stock "
        f"{counts['components']} and site {site} was verified "
        f"open space over water >={WELL_MIN_DEPTH}/7 with a "
        f"clear column (build_well re-verifies at build time; "
        f"active/dry read-back is UNVERIFIED)",
        "build_well", {"pos": site}, "well:build")


def well_attention_item(summary: Any) -> Optional[dict[str, Any]]:
    """One attention item when water security is urgent and no
    well exists, else None. Counts only."""
    if not isinstance(summary, dict):
        return None
    counts = well_counts(summary)
    if not counts["needed"] or not counts["urgent"]:
        return None
    return {
        "priority": 2, "kind": "no_well",
        "text": (f"No well: {_why(counts)}; components "
                 f"{counts['components']}."),
        "unit_id": None, "pos": None, "at_baseline": False,
        "tick": None, "briefing_kind": "no_well"}


def well_snapshot_line(summary: Any) -> str:
    """The snapshot well line, or "" when a well exists or the
    need is merely proactive. One line, counts only."""
    if not isinstance(summary, dict):
        return ""
    counts = well_counts(summary)
    if not counts["needed"] or not counts["urgent"] \
            or counts["unknown"]:
        return ""
    c = counts["components"]
    return (f"Water: no well ({_why(counts)}); block "
            f"{c['block']} bucket {c['bucket']} chain "
            f"{c['chain']} mechanism {c['mechanism']}.")
