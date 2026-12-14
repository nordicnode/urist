"""Clothing chain state (docs/CLOTHING.md).

Pure functions over one observation collect: per-dwarf coverage
from the units.lua worn-clothing read, cloth/thread/leather/dye
and garment counts from the stocks.lua headlines, the §7 floor
and per-slot need, and the chain bottleneck in one line.

Nothing here touches the game or the network. Every input is
defensive: a missing section reads as unknown (``available`` is
False), a malformed value reads as absent, never as zero — a
failed collect must not make the planner build a second loom or
queue a garment against stock it cannot see.

Live grounding (2026-12-04, region2 clean base, scratch):
``it.wear`` reads 0 on every embark garment; inventory mode 2 is
Worn; ARMOR subtype splits by ``armorlevel`` (breastplate 3,
mail shirt 2, leather armor 1, the nine soft items 0); the fort
holds cloth 5, thread 275 (163 cave spider silk + 107 giant
cave spider silk + 5 pig tail), garments ARMOR 14 / PANTS 7 /
SHOES 28 / GLOVES 14 / HELM 7.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "SLOT_BY_TYPE",
    "WEAR_TATTERED",
    "THREAD_RESERVE",
    "CLOTH_RESERVE",
    "citizen_coverage",
    "compute_clothing",
    "clothing_snapshot_lines",
]

#: Worn-item type -> coverage slot (CLOTHING.md §5.1/§8.1).
#: Headwear and handwear are warmth/protection, not coverage,
#: but they ride the same read so the snapshot can count them.
SLOT_BY_TYPE: dict[str, str] = {
    "ARMOR": "upper",
    "PANTS": "lower",
    "SHOES": "footwear",
    "GLOVES": "hand",
    "HELM": "head",
}

#: Wear level at which a garment is tattered (X). Wear reads
#: 0 new, 1 x, 2 X, 3 XX (CLOTHING.md §5.2).
WEAR_TATTERED = 2

#: Healthcare reserves (CLOTHING.md §13): thread held back from
#: weaving for sutures, cloth held back from the clothier for
#: bandages. Starting values, to be tuned live from hospital use.
THREAD_RESERVE = 10
CLOTH_RESERVE = 5

#: Clothing-workshop subtypes (df.workshop_type names) the chain
#: status reports on.
CHAIN_WORKSHOPS = (
    "Loom",
    "Clothiers",
    "Tanners",
    "Dyers",
    "Leatherworks",
    "Farmers",
    "Quern",
    "Millstone",
)

#: Coverage slots the floor covers (CLOTHING.md §7.1). Handwear
#: and headwear have a floor of 1 per citizen with no spare, and
#: only after the three coverings are met — the planner does not
#: queue them, so they are counted, not floored, here.
FLOOR_SLOTS = ("upper", "lower", "footwear")


def _int(value: Any) -> int | None:
    """An int that is not a bool, else None (never a silent 0)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _is_baby(citizen: dict[str, Any]) -> bool:
    """Babies wear nothing and that is correct (CLOTHING.md §5.1).

    Children claim and wear clothing like adults, so only babies
    are excluded — by profession, which units.lua already emits.
    """
    prof = citizen.get("profession")
    return isinstance(prof, str) and "Baby" in prof


def citizen_coverage(citizen: Any) -> dict[str, Any] | None:
    """Coverage for one citizen, from their worn-clothing read.

    Returns None for a malformed record (never a guessed dwarf)
    — and for a citizen with NO clothing key at all. A missing
    key is unknown, not naked: units.lua has emitted the key
    since R2-19, but older collects and fixtures predate it, and
    reading them as naked would fire naked/barefoot attention
    and garment jobs on forts whose coverage was never read
    (a 1-citizen ghost fixture did exactly that). A present but
    empty list IS naked: the read ran and found nothing worn.
    ``tattered`` names each worn item at X or XX wear with its
    wear level. Armor (ARMOR level 1+) counts as upper-body
    cover — it prevents the unhappy thoughts (CLOTHING.md §5.1)
    — but it is not a garment the clothier makes, so the
    garments-on-hand arithmetic keeps it separate.
    """
    if not isinstance(citizen, dict):
        return None
    cid = _int(citizen.get("id"))
    name = citizen.get("name")
    if cid is None or not isinstance(name, str) or not name:
        return None
    if "clothing" not in citizen:
        return None
    worn = _as_list(citizen.get("clothing"))
    slots: dict[str, bool] = {s: False for s in SLOT_BY_TYPE.values()}
    worn_items: dict[str, int] = {s: 0 for s in SLOT_BY_TYPE.values()}
    tattered: list[dict[str, Any]] = []
    max_wear = 0
    for entry in worn:
        if not isinstance(entry, dict):
            continue
        slot = SLOT_BY_TYPE.get(entry.get("type"))
        if slot is None:
            continue
        wear = _int(entry.get("wear"))
        if wear is None:
            wear = 0
        slots[slot] = True
        worn_items[slot] += 1
        if wear > max_wear:
            max_wear = wear
        if wear >= WEAR_TATTERED:
            tattered.append({
                "type": entry.get("type"),
                "subtype": _int(entry.get("subtype")),
                "wear": wear,
            })
    upper = slots["upper"]
    lower = slots["lower"]
    footwear = slots["footwear"]
    return {
        "id": cid,
        "name": name,
        "upper": upper,
        "lower": lower,
        "footwear": footwear,
        "hand": slots["hand"],
        "head": slots["head"],
        "worn_items": worn_items,
        "tattered": tattered,
        "max_wear": max_wear,
        "barefoot": not footwear,
        "uncovered": not upper or not lower,
        "naked": not upper and not lower and not footwear,
        "covered": upper and lower and footwear
                   and not tattered,
    }


def _items_by_type(state: dict[str, Any]) -> dict[str, int]:
    items = _as_dict(state.get("items"))
    out: dict[str, int] = {}
    for entry in _as_list(items.get("by_type")):
        if not isinstance(entry, dict):
            continue
        # Usable units when present: a forbidden garment on
        # the ground is not stock a dwarf can be handed
        # (stocks-forbidden-audit); old collects fall back raw.
        units = _int(entry.get("usable_units",
                               entry.get("units")))
        if isinstance(entry.get("type"), str) and units is not None:
            out[entry["type"]] = units
    return out


def _workshops_present(state: dict[str, Any]) -> dict[str, int]:
    buildings = _as_dict(state.get("buildings"))
    present: dict[str, int] = {s: 0 for s in CHAIN_WORKSHOPS}
    for entry in _as_list(buildings.get("list")):
        if not isinstance(entry, dict):
            continue
        subtype = entry.get("subtype")
        if isinstance(subtype, str) and subtype in present:
            present[subtype] += 1
    return present


def compute_clothing(state: Any) -> dict[str, Any]:
    """The clothing summary for one collect.

    ``available`` is False when the stocks or units section is
    missing — the caller renders "unavailable", never zeros.
    Garments on hand are IN_PLAY totals minus worn items (the
    stocks.lua garment counts include what dwarves are wearing);
    a fort with 20 shirts in the stockpile and 5 naked dwarves
    is a distribution problem, and this arithmetic is what says
    which (CLOTHING.md §5.4).
    """
    if not isinstance(state, dict):
        return {"available": False}
    stocks = state.get("stocks")
    units = state.get("units")
    if not isinstance(stocks, dict) or not isinstance(units, dict):
        return {"available": False}
    # A present-but-malformed headline (a bool where a count
    # belongs — JSON bools are ints in Python) reads as
    # unknown, never as zero: a false 0 would fire the
    # empty-cloth-stock attention item on a fort that has
    # cloth. An absent headline falls back to the by_material
    # table (old collects carry CLOTH/THREAD rows there even
    # without the headlines), then to items by_type; a count
    # with no source at all is unknown (0, known False), never
    # a claimed zero — the empty-stock rule and the bottleneck
    # line both refuse to assert on it.
    for _key in ("cloth_units", "thread_units",
                 "leather_units", "dye_units"):
        _v = stocks.get(_key)
        if _v is not None and _int(_v) is None:
            return {"available": False}
    by_type = _items_by_type(state)
    by_type_present = (
        isinstance(state.get("items"), dict)
        and isinstance(state["items"].get("by_type"), list))

    def _stock_total(headline: str, mat_type: str
                     ) -> tuple[int, bool]:
        value = _int(stocks.get(headline))
        if value is not None:
            return value, True
        # Fallback: a by_material (or by_type) table that never
        # mentions this material cannot prove a zero — it may be
        # a stub or a pre-clothing collect, so absence reads as
        # unknown, never as a claimed empty stock. A row of this
        # type proves the table covers it, and the sum is real.
        by_mat = stocks.get("by_material")
        if isinstance(by_mat, list):
            total = 0
            seen = False
            for entry in by_mat:
                if isinstance(entry, dict) \
                        and entry.get("type") == mat_type:
                    # Usable units when present: forbidden stock
                    # is not stock a dwarf can be handed
                    # (stocks-forbidden-audit); old collects
                    # fall back to the raw count.
                    units = _int(entry.get(
                        "usable_units", entry.get("units")))
                    if units is not None:
                        total += units
                        seen = True
            if seen:
                return total, True
        if by_type_present and mat_type in by_type:
            return by_type[mat_type], True
        return 0, False

    cloth, cloth_known = _stock_total("cloth_units", "CLOTH")
    thread, thread_known = _stock_total("thread_units", "THREAD")
    # Reachable thread (clothing-weave-reachability): the
    # thread_reach probe's count, from the loom — never the
    # stocks headline (which counts cavern thread the weaver
    # cannot walk to). Unknown (no loom, probe failed, old
    # collect) reads as unknown, never as zero: a false 0
    # would strand the weave rule on a fort whose thread is
    # fine. The per-level evidence rides along so the
    # bottleneck can name where the thread actually sits.
    _reach = _int(stocks.get("thread_reachable_units"))
    reach_known = (stocks.get("thread_reachable_known") is True
                   and _reach is not None and _reach >= 0)
    # Clamp to the headline: probe and collect are two reads,
    # and a weave landing between them must not read as more
    # reachable thread than the fort holds (RR3-1).
    reach = min(_reach, thread) if reach_known else 0
    thread_unreachable = (thread - reach) if reach_known else None
    # Reachable cloth, same probe (RR3-1): cloth stranded in
    # the caverns is not garment stock either. Unknown reads
    # as unknown; makeable falls back to the headline only
    # then, the weaveable convention.
    _cloth_reach = _int(stocks.get("cloth_reachable_units"))
    cloth_reach_known = (
        stocks.get("cloth_reachable_known") is True
        and _cloth_reach is not None and _cloth_reach >= 0)
    cloth_reach = min(_cloth_reach, cloth) \
        if cloth_reach_known else 0
    cloth_unreachable = (cloth - cloth_reach) \
        if cloth_reach_known else None
    reach_levels = stocks.get("thread_reach_levels")
    if not isinstance(reach_levels, list):
        reach_levels = []
    _reach_zs = [e.get("z") for e in reach_levels
                 if isinstance(e, dict) and isinstance(e.get("z"), int)]
    reach_z_range = ((min(_reach_zs), max(_reach_zs))
                     if _reach_zs else None)
    _loom_z = None
    _bldgs = state.get("buildings")
    _entries = _bldgs.get("list") if isinstance(_bldgs, dict) else None
    if isinstance(_entries, list):
        for _entry in _entries:
            if not isinstance(_entry, dict):
                continue
            if _entry.get("type") != "Workshop":
                continue
            if _entry.get("subtype") != "Loom":
                continue
            _centre = _entry.get("center")
            if (isinstance(_centre, list) and len(_centre) >= 3
                    and isinstance(_centre[2], int)
                    and not isinstance(_centre[2], bool)):
                _loom_z = _centre[2]
            break
    leather, leather_known = _stock_total("leather_units",
                                         "SKIN_TANNED")
    dye, dye_known = _stock_total("dye_units", "POWDER_MISC")
    # Thread by material, top 2 (CLOTHING.md §14.1): the snapshot
    # names the top 2, the route carries the rest.
    thread_top: list[dict[str, Any]] = []
    for entry in _as_list(stocks.get("by_material")):
        if not isinstance(entry, dict):
            continue
        if entry.get("type") != "THREAD":
            continue
        entry_units = _int(entry.get("units"))
        if isinstance(entry.get("material"), str) \
                and entry_units is not None:
            thread_top.append({"material": entry["material"],
                               "units": entry_units})
    thread_top.sort(key=lambda e: e["units"], reverse=True)
    thread_top = thread_top[:2]
    # Garment totals by slot. stocks.lua emits the split
    # garments table; an older collect falls back to by_type,
    # which cannot split ARMOR into clothes vs armor — the
    # fallback counts all ARMOR as upper clothes (documented
    # overcount, old collects only).
    garments = _as_dict(stocks.get("garments"))
    totals = {
        "upper": _int(garments.get("upper_clothes")),
        "lower": _int(garments.get("lower")),
        "footwear": _int(garments.get("footwear")),
        "hand": _int(garments.get("hand")),
        "head": _int(garments.get("head")),
    }
    if totals["upper"] is None:
        totals["upper"] = by_type.get("ARMOR", 0)
    if totals["lower"] is None:
        totals["lower"] = by_type.get("PANTS", 0)
    if totals["footwear"] is None:
        totals["footwear"] = by_type.get("SHOES", 0)
    if totals["hand"] is None:
        totals["hand"] = by_type.get("GLOVES", 0)
    if totals["head"] is None:
        totals["head"] = by_type.get("HELM", 0)
    upper_armor = _int(garments.get("upper_armor"))
    if upper_armor is None:
        upper_armor = 0
    coverage: list[dict[str, Any]] = []
    for citizen in _as_list(units.get("citizens")):
        if not isinstance(citizen, dict) or _is_baby(citizen):
            continue
        row = citizen_coverage(citizen)
        if row is not None:
            coverage.append(row)
    population = len(coverage)
    worn_items = {s: 0 for s in SLOT_BY_TYPE.values()}
    for row in coverage:
        for slot, count in row["worn_items"].items():
            worn_items[slot] += count
    on_hand = {slot: max(0, (totals[slot] or 0) - worn_items[slot])
               for slot in SLOT_BY_TYPE.values()}
    # RR4-4: garments on hand are REACHABLE LOOSE garments
    # when the probe has run — a shirt stranded in the
    # caverns is not clothing a naked dwarf can take, and
    # headline-minus-worn read it as on hand. The probe
    # buckets loose stock only (worn excluded), so reachable
    # loose replaces the subtraction outright; unknown reach
    # keeps headline-minus-worn (transient).
    _g_reach = stocks.get("garments_reachable")
    _g_loose = stocks.get("garments_loose_total")
    _g_known = (
        stocks.get("garments_reachable_known") is True
        and isinstance(_g_reach, dict)
        and isinstance(_g_loose, dict)
        and all(isinstance(_g_reach.get(s), int)
                and not isinstance(_g_reach.get(s), bool)
                and _g_reach[s] >= 0
                and isinstance(_g_loose.get(s), int)
                and not isinstance(_g_loose.get(s), bool)
                and _g_loose[s] >= 0
                for s in ("upper_clothes", "upper_armor",
                          "lower", "footwear", "hand", "head")))
    garments_unreachable: dict[str, int] = {}
    if _g_known:
        _slot_map = {"upper": "upper_clothes",
                     "lower": "lower",
                     "footwear": "footwear",
                     "hand": "hand", "head": "head"}
        for _slot, _probe_slot in _slot_map.items():
            on_hand[_slot] = min(_g_reach[_probe_slot],
                                 _g_loose[_probe_slot])
            garments_unreachable[_slot] = max(
                0, _g_loose[_probe_slot]
                - _g_reach[_probe_slot])
        upper_armor = min(_g_reach["upper_armor"],
                          _g_loose["upper_armor"])
        garments_unreachable["upper_armor"] = max(
            0, _g_loose["upper_armor"]
            - _g_reach["upper_armor"])
    covered_count = sum(1 for r in coverage if r["covered"])
    slot_covered = {slot: sum(1 for r in coverage if r[slot])
                    for slot in FLOOR_SLOTS}
    # Floor (CLOTHING.md §7.1): 1 per citizen per slot, plus 1
    # spare per 5 citizens. A spare is a whole garment, so the
    # spare count is floor division.
    spare = population // 5
    floor = {slot: population + spare for slot in FLOOR_SLOTS}
    # Replacement need: one garment per worn item at X or XX,
    # by slot. Shortfall: the floor minus garments on hand and
    # garments in use (covered dwarves). Need is the sum — the
    # fort makes what is missing plus what is falling apart.
    replacement: dict[str, int] = {s: 0 for s in FLOOR_SLOTS}
    for row in coverage:
        for item in row["tattered"]:
            slot = SLOT_BY_TYPE.get(item.get("type"))
            if slot in replacement:
                replacement[slot] += 1
    need = {}
    for slot in FLOOR_SLOTS:
        shortfall = max(0, floor[slot] - on_hand[slot]
                        - slot_covered[slot])
        need[slot] = shortfall + replacement[slot]
    workshops = _workshops_present(state)
    # Chain bottleneck, in one line (CLOTHING.md §8.3): the
    # first stuck step names the fix. An unread stock is never
    # a claimed empty chain.
    # Reachability-aware bottleneck (clothing-weave-reachability):
    # the old fall-through said "chain clear" on a fort whose
    # thread sat in the caverns and whose weave cancelled for
    # lack of reachable material — the stocks headline cannot
    # see reachability, so the bottleneck must not trust it.
    # Order: a stranded thread is the first stuck step even
    # when cloth on hand covers today's need (the weave that
    # replenishes it is impossible); an unknown reach with a
    # loom standing is unknown, never a claimed clear chain.
    _total_need = sum(need.values())
    # Makeable counts REACHABLE cloth when known (RR3-1), the
    # weaveable convention: a garment gated on the headline
    # cancels when the cloth sits in the caverns.
    _cloth_usable = cloth_reach if cloth_reach_known else cloth
    _makeable = max(0, _cloth_usable - CLOTH_RESERVE)
    if not cloth_known or not thread_known:
        bottleneck = "cloth/thread stock unknown (no cloth read)"
    elif _cloth_usable == 0 and reach_known and reach == 0 \
            and (cloth > 0 or thread > 0):
        # Headline stock exists but none of it is reachable:
        # the chain has nothing to make clothes from, and the
        # line must say the stock is stranded, not absent.
        bottleneck = (
            f"no reachable cloth or thread — {thread} thread / "
            f"{cloth} cloth stranded out of reach")
    elif cloth == 0 and thread == 0:
        bottleneck = "no cloth, no thread — nothing to make clothes from"
    elif thread > 0 and reach_known and reach == 0:
        if (reach_z_range is not None and _loom_z is not None
                and reach_z_range[1] < _loom_z):
            bottleneck = (
                f"{thread} thread stranded below the fort "
                f"(z={reach_z_range[0]}-{reach_z_range[1]}), "
                f"0 reachable from the loom — dig stairs down "
                f"to the thread")
        else:
            bottleneck = (
                f"{thread} thread, 0 reachable from the loom — "
                f"the weaver cannot reach the thread")
    elif workshops["Loom"] == 0 and thread > 0:
        _unwoven = reach if reach_known else thread
        bottleneck = (f"{_unwoven} thread un-woven, "
                      f"{_cloth_usable} cloth, no loom")
    elif workshops["Clothiers"] == 0 and _cloth_usable > 0:
        bottleneck = f"{_cloth_usable} cloth, no clothier"
    elif _cloth_usable == 0 and thread > 0 and reach_known:
        bottleneck = (f"{reach} thread reachable, 0 cloth — "
                      f"weave first")
    elif _cloth_usable > 0 and _makeable < _total_need \
            and (thread == 0 or (reach_known and reach == 0)):
        bottleneck = (f"cloth {_cloth_usable} covers {_makeable} of "
                      f"{_total_need} needed, no thread to weave more")
    elif workshops["Loom"] > 0 and not reach_known:
        bottleneck = "thread reachability unknown (loom read failed)"
    else:
        bottleneck = "chain clear"
    barefoot = [r["name"] for r in coverage if r["barefoot"]]
    uncovered = [r["name"] for r in coverage if r["uncovered"]]
    naked = [r["name"] for r in coverage if r["naked"]]
    tattered = [{"name": r["name"], "item": t["type"],
                 "wear": t["wear"]}
                for r in coverage for t in r["tattered"]]
    return {
        "available": True,
        "cloth": cloth,
        "thread": thread,
        "cloth_known": cloth_known,
        "thread_known": thread_known,
        "thread_top": thread_top,
        "leather": leather,
        "dye": dye,
        "leather_known": leather_known,
        "dye_known": dye_known,
        "citizens": population,
        "covered": covered_count,
        "barefoot": barefoot,
        "uncovered": uncovered,
        "naked": naked,
        "tattered": tattered,
        "coverage": coverage,
        "on_hand": on_hand,
        "upper_armor": upper_armor,
        "floor": floor,
        "replacement": replacement,
        "need": need,
        "workshops": workshops,
        "bottleneck": bottleneck,
        # Reachable thread (clothing-weave-reachability): the
        # probe's count from the loom, and whether it is known.
        # The planner gates the weave rule and the loom build
        # on these, never on the stocks headline.
        "thread_reachable": reach,
        "thread_reachable_known": reach_known,
        "thread_unreachable": thread_unreachable,
        "thread_reach_z_range": reach_z_range,
        # Reachable cloth (RR3-1), same probe: the planner
        # gates the clothier build, garment jobs and the
        # clothesmaker want on these, never on the headline.
        "cloth_reachable": cloth_reach,
        "cloth_reachable_known": cloth_reach_known,
        "cloth_unreachable": cloth_unreachable,
        # RR4-4 reachable loose garments (on_hand above).
        "garments_reachable_known": _g_known,
        "garments_unreachable": garments_unreachable,
        "thread_reserve": THREAD_RESERVE,
        "cloth_reserve": CLOTH_RESERVE,
        # What the chain can make right now without touching
        # the healthcare reserves (CLOTHING.md §13).
        # weaveable counts REACHABLE thread only when the
        # reach is known: a weave gated on the stocks headline
        # cancels with "Needs 1 unused thread" when the thread
        # sits in the caverns, and a KNOWN zero never falls back
        # to the headline. Unknown reach (no probe yet, old
        # collect) falls back to the headline — the pre-probe
        # behaviour — because the probe runs every planner tick
        # when a loom stands, so unknown is transient, never the
        # steady state the stranded fort sits in.
        "weaveable": (max(0, reach - THREAD_RESERVE)
                      if reach_known
                      else max(0, thread - THREAD_RESERVE)),
        "makeable": _makeable,
    }


def clothing_snapshot_lines(summary: dict[str, Any]) -> list[str]:
    """The snapshot's Clothing section (CLOTHING.md §14.1).

    Four lines at full render, capped by construction: at most
    3 named exceptions, thread by material top 2, garments by
    slot as counts. The per-dwarf table lives behind
    GET /v1/clothing, never here.
    """
    if not summary.get("available"):
        return ["Clothing: unavailable (stocks or units failed "
                "to collect)."]
    cloth = (summary["cloth"] if summary.get("cloth_known", True)
             else "?")
    # Unreachable stock named separately (RR3-1): "thread
    # 1164, 0 reachable, 1164 unreachable" — the headline
    # alone read as weaveable stock.
    cloth_txt = f"cloth {cloth}"
    if summary.get("cloth_reachable_known") \
            and summary.get("cloth_unreachable"):
        cloth_txt += (f" ({summary.get('cloth_reachable')} "
                      f"reachable, "
                      f"{summary.get('cloth_unreachable')} "
                      f"unreachable)")
    thread = (summary["thread"]
              if summary.get("thread_known", True) else "?")
    thread_txt = f"thread {thread}"
    if summary.get("thread_reachable_known"):
        thread_txt += (f", {summary.get('thread_reachable')} "
                       f"reachable")
        if summary.get("thread_unreachable"):
            thread_txt += (f", {summary.get('thread_unreachable')} "
                           f"unreachable")
    top = summary.get("thread_top") or []
    if top:
        def _mat_label(token: str) -> str:
            # CREATURE:SPIDER_CAVE:SILK -> "spider cave";
            # PLANT:GRASS_TAIL_PIG:THREAD -> "grass tail pig".
            parts = token.split(":")
            if len(parts) >= 2:
                return parts[1].lower().replace("_", " ")
            return token.lower()
        thread_txt += " (" + ", ".join(
            f"{_mat_label(e['material'])} {e['units']}"
            for e in top) + ")"
    leather = (summary["leather"]
               if summary.get("leather_known", True) else "?")
    dye = (summary["dye"] if summary.get("dye_known", True)
           else "?")
    lines = [f"Clothing: {cloth_txt}, {thread_txt}, "
             f"leather {leather}, dye {dye}."]
    _g_unreach = summary.get("garments_unreachable") or {}
    _g_stranded = sum(v for v in _g_unreach.values()
                      if isinstance(v, int)
                      and not isinstance(v, bool))
    if summary.get("garments_reachable_known") and _g_stranded:
        lines[0] = lines[0][:-1] + (
            f"; {_g_stranded} garment(s) stranded out of "
            f"reach (not on hand).")
    citizens = summary["citizens"]
    covered = summary["covered"]
    exceptions: list[str] = []
    for name in summary["naked"][:3]:
        exceptions.append(f"{name} naked")
    for name in summary["barefoot"][:3]:
        if name not in summary["naked"]:
            exceptions.append(f"{name} barefoot")
    for entry in summary["tattered"][:3]:
        exceptions.append(
            f"{entry['name']} tattered {entry['item']} "
            f"({'X' if entry['wear'] == 2 else 'XX'})")
    cover_txt = (f"Cover: {citizens} citizens, {covered} covered")
    if exceptions:
        cover_txt += ", " + ", ".join(exceptions[:3])
        if len(summary["naked"]) + len(summary["barefoot"]) \
                + len(summary["tattered"]) > 3:
            cover_txt += " (+more)"
    cover_txt += "."
    lines.append(f"  {cover_txt}")
    need = summary["need"]
    need_parts = []
    if need["footwear"]:
        need_parts.append(f"{need['footwear']} shoes")
    if need["upper"]:
        need_parts.append(f"{need['upper']} upper")
    if need["lower"]:
        need_parts.append(f"{need['lower']} lower")
    need_txt = ("Need: " + ", ".join(need_parts)
                if need_parts else "Need: none")
    lines.append(f"  {need_txt}. Chain: {summary['bottleneck']}.")
    shops = summary["workshops"]
    lines.append("  Shops: " + ", ".join(
        f"{label} {shops[key]}" for key, label in
        (("Loom", "loom"), ("Clothiers", "clothier"),
         ("Tanners", "tanner"), ("Dyers", "dyer"))) + ".")
    return lines
