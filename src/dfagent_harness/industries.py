"""Industries: production chains that turn raw map, farm, and animal
inputs into finished goods (R2-20).

Pure logic over the observe state dicts; no DFHack/RPC calls, no clock,
no harness imports. The daemon calls it and acts on the verdicts.

Grounded in the live scratch-fort probe (2026-12-04, region2 clean
base, RPC 5006) and in the raws
(``third_party/df_47_05/raw/objects/reaction_smelter.txt``):

* The wood furnace builds from fire-safe stone only (ordinary wood
  cancels with "Needs fire-safe building material item"); a
  limestone boulder builds it (furnace #13, stage 3, 56.5s). The
  smelter builds the same way (#14, stage 3). The loom builds from
  pecan (#11, stage 3, 20.6s). The forge places (MetalsmithsForge
  #16, stage 0) but its construction never finished on the r2-20
  scratch fort — the mason never claimed the ConstructBuilding job
  while the fort sat at drink 0 / food 0 — so FORGE_ANVIL_STEP was
  UNPROVEN there. It is PROVEN on a fresh scratch fort
  (forge-anvil track, live 2026-12-04): forge #8 reached stage 3
  and the anvil (iron, id 631) was consumed into the building
  (in_building, moved to the forge centre). The r2-20 stall was a
  missing construction labor, not drink/food: the job sat
  unclaimed 15+ min with MASON only and was claimed 20 s after
  FORGE_WEAPON was enabled — the forge needs a forge labor.
  make_weapon is PROVEN on the same fresh scratch fort
  (full-industry-chain track, live 2026-12-04): a NAMED
  MakeWeapon manager order (mat_type 0, mat_index 1 GOLD,
  item_type WEAPON, item_subtype 3 short sword) forged 1 gold
  bar + 1 charcoal into 1 gold short sword (id 1703, quality 1)
  in ~25 s, job #266 dumped — docs/ADVANCED_MECHANICS.md §9.
  The direct queue_job path stays UNPROVEN (never attempted).
  A BARE order (item_subtype -1) is refused: two bare orders
  were each followed by an identical DF SIGABRT (rb_bug +
  viewscreen_overlay) ~60 s after unpausing with the order
  pending; an idle control survived 211 s — correlation,
  causation unproven. The miner-claim failure does NOT
  reproduce on this fort: the pick-holding miner claims
  promptly (a 30 s claim watch is just short when he is
  drinking), and a down-stair does NOT auto-carve the up-stair
  below it.
* ``make_charcoal`` (186) and ``make_ash`` (187) complete in the
  wood furnace (jobs 145/146, ~37s, wood 122 -> 120, bars 0 -> 2).
  Fuel tokens read live: charcoal ``COAL:CHARCOAL``, ash ``ASH``.
  Coke ``COAL:COKE`` is a pattern guess, UNVERIFIED live.
* ``smelt_ore`` (90) does NOT complete via the direct ``act_job``
  path: four smelt shapes consumed ore + fuel and produced no bar;
  ``cut_gems`` (85) likewise (two cut shapes consumed rough jade,
  no cut gem). Plain jobs with FIXED products work (make_charcoal,
  make_ash); plain jobs with MATERIAL-DERIVED products fail via the
  direct path. Smelt DOES complete via a MATERIAL-SPECIFIC manager
  order (live 2026-12-04, smelt-ore track, scratch fort, job #1271
  dumped — docs/ADVANCED_MECHANICS.md §9): mat_type 0, mat_index
  the ore's 0-based raws.inorganics index, job_items [BOULDER
  0/<ore> x1] + [BAR 7 (COAL) x1], metal_ore -1; 1 native-gold
  boulder + 1 charcoal -> 4 gold bars. A BARE order (mat_index -1)
  is NOT a working route: it dispatches as "Smelt unknown material
  Ore", completes vacuously, and eats 1 fuel + 1 arbitrary boulder
  with no bar. The manager must also HAVE an office on forts with
  20+ dwarves, or the order sits unvalidated. One ore boulder
  smelts to FOUR bars of its metal (DF wiki, Smelting page; gold
  proven live) — the old "one boulder, one bar" line was wrong;
  galena / tetrahedrite add a variable 0-4 silver on top of their
  4 primary bars. This module never assumes a smelt or a cut will
  run without the manager-order route and its preconditions.
* Stocks headlines the module reads (stocks.lua, live): fuel_units,
  fuel_by_kind {charcoal, coke}, ash_units, anvil_units,
  blocks_units, metal_bar_units, wood_units, stone_units,
  leather_units, quern_units, millstone_units, by_material
  (the emitted list of {type, material, units} rows). Headlines that do NOT exist
  yet — ore_by_kind, sand, clay, soap/lye/tallow/potash/pearlash,
  bone, rough/cut gems, hides — read as unknown (None with a
  reason), never 0. The module reads ore / flux / gems from
  by_material when the caller names the token; it never invents
  an ore list.
* Alloy reagent lists are pinned from
  ``raw/objects/reaction_smelter.txt`` with their source, never
  guessed. The ``_2`` reactions are the bar-from-bars variants
  (150 bar-units = 1 bar item); the plain ones are the ore
  variants (1 ore boulder each). Pig iron and steel also take a
  flux boulder (REACTION_CLASS:FLUX) and a coal bar (150 units).
* The bone / gem mood reserves are numbers the caller passes in
  (from the moods module), never constants invented here. A step
  that would breach the reserve returns ``decision_owed: True``
  (the R2-17 ``reserved`` shape).
"""
from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# Input hygiene (the clothing.py pattern: malformed reads as unknown,
# never as a guessed zero).
# ---------------------------------------------------------------------------


def _int(value: Any) -> int | None:
    """An int that is not a bool, else None (never a silent 0)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _stock_int(stocks: dict[str, Any], key: str) -> int | None:
    """A stocks headline as an int, or None when absent/malformed.

    A present-but-malformed headline (a bool where a count belongs)
    reads as unknown, never as zero: a false 0 would fire the
    fuel-out attention item on a fort that has fuel.
    """
    value = stocks.get(key)
    if value is None:
        return None
    return _int(value)


def _by_material_units(stocks: dict[str, Any], key: str) -> int | None:
    """Units for one ``TYPE|TOKEN`` row of stocks.by_material.

    by_material is the emitted list of ``{type, material, units}``
    rows (stocks.lua builds it from mat_breakdown, sorted by
    units). Returns None when the row is absent (unknown, not
    zero) or malformed. The caller names the token; this function
    never invents one. A dict-shaped by_material (an old collect)
    is accepted as a fallback. Live rows carry the material with
    its prefix (``COAL:CHARCOAL`` for bars) or bare
    (``NATIVE_GOLD`` for BOULDER/ROUGH — stocks.lua strips the
    ``INORGANIC:`` prefix for those types since 2026-12-04), so
    a bare token also matches a row whose material ends with
    ``":" + token`` — an exact match wins first, so a caller that
    already names the full material is unaffected. (Live
    2026-12-04: flux_have, ore_have_need, and the alloy ore
    reagents all read None with bare tokens against prefixed
    rows — the same blind read the smelt task hit.)
    """
    by_material = stocks.get("by_material")
    if isinstance(by_material, dict):
        row = by_material.get(key)
        if row is None:
            return None
        if isinstance(row, dict):
            return _int(row.get("units"))
        return _int(row)
    if "|" not in key:
        return None
    want_type, want_mat = key.split("|", 1)
    suffix = None
    for row in _as_list(by_material):
        if not isinstance(row, dict):
            continue
        if row.get("type") != want_type:
            continue
        material = row.get("material")
        if not isinstance(material, str):
            continue
        if material == want_mat:
            return _int(row.get("units"))
        if suffix is None and material.endswith(":" + want_mat):
            suffix = _int(row.get("units"))
    return suffix


def _by_material_prefix_units(stocks: dict[str, Any],
                              prefix: str) -> dict[str, int]:
    """Units per material for every by_material row of one type
    (``prefix`` is ``"TYPE|"``, e.g. ``"ROUGH|"``). Malformed rows
    are skipped, never zeroed.
    """
    by_material = stocks.get("by_material")
    out: dict[str, int] = {}
    if isinstance(by_material, dict):
        for key, row in by_material.items():
            if not isinstance(key, str) or not key.startswith(prefix):
                continue
            units = _int(row.get("units")) if isinstance(row, dict) else None
            if units is not None:
                out[key[len(prefix):]] = units
        return out
    want_type = prefix[:-1] if prefix.endswith("|") else prefix
    for row in _as_list(by_material):
        if not isinstance(row, dict):
            continue
        if row.get("type") != want_type:
            continue
        material = row.get("material")
        units = _int(row.get("units"))
        if isinstance(material, str) and units is not None:
            out[material] = units
    return out


# ---------------------------------------------------------------------------
# Alloy reactions (pinned from raw/objects/reaction_smelter.txt).
#
# Reagent amounts are the raw amounts. Bar reagents are in bar-units
# (150 = 1 bar item); ore / flux reagents are in boulders (1 = 1
# boulder item); coal is a bar (150 = 1 coal bar item, i.e. 1 fuel);
# adamantine thread is in thread units. ``alloy_have_need`` converts
# to item counts; the conversion is documented there, not hidden.
# Reaction indices are the 449-reaction enumeration (df.reaction.find
# 0..448, live 2026-12-04).
# ---------------------------------------------------------------------------

# Each entry: reaction name -> {index, variant, product, reagents}.
# A reagent is (kind, name, amount) where kind is "ore" (a METAL_ORE
# boulder), "bar" (a metal bar, amount in bar-units), "flux" (a
# FLUX-class boulder), "coal" (a COAL bar, amount in bar-units), or
# "thread" (adamantine thread, amount in thread units).
ALLOY_REACTIONS: dict[str, dict[str, Any]] = {
    "BRASS_MAKING": {
        "index": 70, "variant": "ore", "product": "BRASS",
        "reagents": [("ore", "ZINC", 1), ("ore", "COPPER", 1)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "BRASS_MAKING2": {
        "index": 71, "variant": "bars", "product": "BRASS",
        "reagents": [("bar", "ZINC", 150), ("bar", "COPPER", 150)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "BRONZE_MAKING": {
        "index": 72, "variant": "ore", "product": "BRONZE",
        "reagents": [("ore", "TIN", 1), ("ore", "COPPER", 1)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "BRONZE_MAKING2": {
        "index": 73, "variant": "bars", "product": "BRONZE",
        "reagents": [("bar", "TIN", 150), ("bar", "COPPER", 150)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "ELECTRUM_MAKING": {
        "index": 74, "variant": "ore", "product": "ELECTRUM",
        "reagents": [("ore", "SILVER", 1), ("ore", "GOLD", 1)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "ELECTRUM_MAKING2": {
        "index": 75, "variant": "bars", "product": "ELECTRUM",
        "reagents": [("bar", "SILVER", 150), ("bar", "GOLD", 150)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "BILLON_MAKING": {
        "index": 76, "variant": "ore", "product": "BILLON",
        "reagents": [("ore", "SILVER", 1), ("ore", "COPPER", 1)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "BILLON_MAKING2": {
        "index": 77, "variant": "bars", "product": "BILLON",
        "reagents": [("bar", "SILVER", 150), ("bar", "COPPER", 150)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "PEWTER_FINE_MAKING": {
        "index": 78, "variant": "ore", "product": "PEWTER_FINE",
        "reagents": [("ore", "TIN", 3), ("ore", "COPPER", 1)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "PEWTER_FINE_MAKING2": {
        "index": 79, "variant": "bars", "product": "PEWTER_FINE",
        "reagents": [("bar", "TIN", 450), ("bar", "COPPER", 150)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "PEWTER_TRIFLE_MAKING": {
        "index": 80, "variant": "ore", "product": "PEWTER_TRIFLE",
        "reagents": [("ore", "TIN", 2), ("ore", "COPPER", 1)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "PEWTER_TRIFLE_MAKING2": {
        "index": 81, "variant": "bars", "product": "PEWTER_TRIFLE",
        "reagents": [("bar", "TIN", 300), ("bar", "COPPER", 150)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "PIG_IRON_MAKING": {
        "index": 83, "variant": "bars", "product": "PIG_IRON",
        "reagents": [("bar", "IRON", 150), ("flux", "FLUX", 1),
                     ("coal", "COAL", 150)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "STEEL_MAKING": {
        "index": 84, "variant": "bars", "product": "STEEL",
        "reagents": [("bar", "IRON", 150), ("bar", "PIG_IRON", 150),
                     ("flux", "FLUX", 1), ("coal", "COAL", 150)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "NICKEL_SILVER_MAKING": {
        "index": 85, "variant": "bars", "product": "NICKEL_SILVER",
        "reagents": [("bar", "NICKEL", 300), ("bar", "COPPER", 150),
                     ("bar", "ZINC", 150)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "BLACK_BRONZE_MAKING": {
        "index": 86, "variant": "bars", "product": "BLACK_BRONZE",
        "reagents": [("bar", "COPPER", 300), ("bar", "SILVER", 150),
                     ("bar", "GOLD", 150)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "STERLING_SILVER_MAKING": {
        "index": 87, "variant": "bars", "product": "STERLING_SILVER",
        "reagents": [("bar", "SILVER", 450), ("bar", "COPPER", 150)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "ROSE_GOLD_MAKING": {
        "index": 88, "variant": "bars", "product": "ROSE_GOLD",
        "reagents": [("bar", "GOLD", 450), ("bar", "COPPER", 150)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "BISMUTH_BRONZE_MAKING": {
        "index": 89, "variant": "bars", "product": "BISMUTH_BRONZE",
        "reagents": [("bar", "TIN", 150), ("bar", "COPPER", 300),
                     ("bar", "BISMUTH", 150)],
        "source": "raw/objects/reaction_smelter.txt",
    },
    "ADAMANTINE_WAFERS": {
        "index": 90, "variant": "bars", "product": "ADAMANTINE",
        "reagents": [("thread", "ADAMANTINE", 15000)],
        "source": "raw/objects/reaction_smelter.txt",
    },
}

# Flux stones observed on the scratch fort (limestone at z=173,
# marble at z=167 — the only two flux stones mined there). The flux
# count is those two boulder tokens from by_material, never a
# universal flux list: chalk / calcite / dolomite are flux too, but
# were not observed on this fort, so they are not counted.
FLUX_BOULDER_TOKENS = ("LIMESTONE", "MARBLE")

# Job types that consume 1 fuel per job (wiki: 1 fuel per
# smelt/forge/glass/kiln job). The job "type" here is the
# df.job_type name as the jobs section emits it.
# Live df.job_type names only (tests/test_job_type_names.py):
# kiln clay/glaze jobs are CustomReactions (MAKE_CLAY_JUG,
# GLAZE_JUG, ... in docs/CERAMICS.md), not job types — the
# MakeClay*/Glaze* names formerly listed here never matched a
# jobs-section type, so kiln fuel need is NOT counted here
# (pre-existing gap; counting it needs the reaction name).
FUEL_JOB_TYPES = frozenset({
    "SmeltOre", "MeltMetalObject", "MakeWeapon", "MakeArmor",
    "ForgeAnvil", "MakeTrapComponent", "MakeRawGlass", "CutGlass",
    "EncrustWithGlass",
})

# Workshops each chain needs, by the buildings section subtype.
# The Custom-subtype workshops (soap maker, screw press) have no
# proven build route (CUSTOM_WORKSHOP_ROUTE is UNVERIFIED), so the
# soap chain can never report can_run=True from a workshop read.
CHAIN_WORKSHOPS: dict[str, dict[str, Any]] = {
    "metal": {"workshop": "Smelter", "forge": "MetalsmithsForge"},
    "fuel": {"workshop": "WoodFurnace"},
    "glass": {"workshop": "GlassFurnace"},
    "ceramics": {"workshop": "Kiln"},
    "soap": {"workshop": "Ashery", "maker": "SOAP_MAKER"},
    "wood": {"workshop": "Carpenters"},
    "bone": {"workshop": "Craftsdwarfs"},
    "leather": {"workshop": "Tanners"},
    "gems": {"workshop": "Jewelers"},
    "milling": {"workshop": "Millstone", "quern": "Quern"},
}


def _workshops_present(state: dict[str, Any]) -> dict[str, int]:
    """Count buildings by subtype (the clothing.py pattern)."""
    buildings = _as_dict(state.get("buildings"))
    present: dict[str, int] = {}
    for entry in _as_list(buildings.get("list")):
        if not isinstance(entry, dict):
            continue
        subtype = entry.get("subtype")
        if isinstance(subtype, str):
            present[subtype] = present.get(subtype, 0) + 1
    return present


def _fuel_have(stocks: dict[str, Any]) -> int | None:
    """Charcoal + coke on hand, or None when the headline is absent
    (unknown, not zero). Prefers fuel_units; falls back to the
    fuel_by_kind split (an old collect may carry one and not the
    other)."""
    total = _stock_int(stocks, "fuel_units")
    if total is not None:
        return total
    by_kind = _as_dict(stocks.get("fuel_by_kind"))
    charcoal = _int(by_kind.get("charcoal"))
    coke = _int(by_kind.get("coke"))
    if charcoal is None and coke is None:
        return None
    return (charcoal or 0) + (coke or 0)


def flux_have(stocks: dict[str, Any]) -> int | None:
    """Flux boulders on hand (limestone + marble, the two flux
    stones observed on the scratch fort), or None when neither
    token is in by_material (unknown, not zero)."""
    total: int | None = None
    for token in FLUX_BOULDER_TOKENS:
        units = _by_material_units(stocks, "BOULDER|" + token)
        if units is not None:
            total = (total or 0) + units
    return total


# ---------------------------------------------------------------------------
# chain_status
# ---------------------------------------------------------------------------


def chain_status(state: Any) -> dict[str, Any]:
    """Per-chain status for one collect.

    Each chain reports ``workshop`` (the subtype it needs),
    ``present`` (whether that subtype reads back), ``inputs`` (the
    on-hand counts it reads, None when the headline does not exist),
    ``missing`` (the first missing piece, named), ``can_run`` (the
    chain can run at all — workshop present AND every input known
    and > 0), and ``reason`` (why it cannot run, or None).

    Unknown is None with a reason, never 0. A chain whose workshop
    is absent is not "0 inputs" — it is a missing workshop.
    """
    if not isinstance(state, dict):
        return {"available": False}
    stocks = state.get("stocks")
    if not isinstance(stocks, dict):
        return {"available": False}
    # A present-but-malformed headline reads as unknown, never as
    # zero (the clothing.py rule: a false 0 would fire the
    # empty-stock attention item on a fort that has the input).
    for key in ("fuel_units", "ash_units", "anvil_units",
                "blocks_units", "wood_units", "metal_bar_units",
                "leather_units"):
        value = stocks.get(key)
        if value is not None and _int(value) is None:
            return {"available": False}
    present = _workshops_present(state)
    fuel = _fuel_have(stocks)
    # RR4-4: chain inputs are REACHABLE stock when known —
    # cavern logs/blocks cannot feed a workshop.
    from .thread_reach import reachable_stock as _reach
    wood = _reach(stocks, "wood_units")
    ash = _stock_int(stocks, "ash_units")
    blocks = _reach(stocks, "blocks_units")
    bars = _stock_int(stocks, "metal_bar_units")
    leather = _stock_int(stocks, "leather_units")
    anvil = _stock_int(stocks, "anvil_units")

    def _chain(workshop: str, inputs: dict[str, Any],
               missing: str | None) -> dict[str, Any]:
        has_shop = present.get(workshop, 0) > 0
        known = all(v is not None for v in inputs.values())
        stocked = all(isinstance(v, int) and v > 0
                      for v in inputs.values())
        can_run = has_shop and known and stocked
        if not has_shop:
            reason = f"no {workshop} workshop"
        elif not known:
            reason = missing or "input unknown"
        elif not stocked:
            reason = missing or "input at zero"
        else:
            reason = None
        return {"workshop": workshop, "present": has_shop,
                "inputs": inputs, "missing": missing,
                "can_run": can_run, "reason": reason}

    chains: dict[str, Any] = {}
    # Metal: smelter + ore + fuel; the forge is a second step (bars
    # + fuel + anvil). Ore reads from ore_on_hand (the by_material
    # BOULDER rows, live since the stocks.lua gate fix 2026-12-04):
    # a total above zero is on hand; no ore rows is unknown, not
    # zero (ore_on_hand's contract), so the chain keeps saying
    # unknown on a fort with no ore boulders. A named token still
    # goes through ore_have_need.
    _ore_total = ore_on_hand(stocks).get("total")
    # RR4-4: cap ore at reachable boulders — cavern ore
    # cannot feed the smelter (by_material has no reach).
    _boulder_cap = _reach(stocks, "boulder_units")
    if isinstance(_ore_total, int) and _boulder_cap is not None:
        _ore_total = min(_ore_total, _boulder_cap)
    _ore = _ore_total if isinstance(_ore_total, int) and _ore_total > 0 else None
    chains["metal"] = _chain(
        "Smelter",
        {"fuel": fuel, "ore": _ore, "bars": bars},
        "ore: no ore headline; name the ore token",
    )
    chains["metal"]["forge_present"] = present.get(
        "MetalsmithsForge", 0) > 0
    chains["metal"]["anvil"] = anvil
    # Fuel: wood furnace + logs. Charcoal is the product, not the
    # input — the input is wood.
    chains["fuel"] = _chain("WoodFurnace", {"wood": wood},
                            "wood at zero" if wood == 0 else None)
    # Glass: glass furnace + sand + fuel. Sand has no headline
    # (SAND_READ is UNVERIFIED), so the sand input is unknown.
    chains["glass"] = _chain(
        "GlassFurnace", {"sand": None, "fuel": fuel},
        "sand: no sand headline; SAND_READ is unverified",
    )
    # Ceramics: kiln + clay + fuel. Clay has no headline
    # (CLAY_READ is UNVERIFIED; prospect shows no clay layer on
    # the scratch fort), so the clay input is unknown.
    chains["ceramics"] = _chain(
        "Kiln", {"clay": None, "fuel": fuel},
        "clay: no clay headline; CLAY_READ is unverified",
    )
    # Soap: ashery (ash -> lye) + soap maker (lye + tallow). The
    # soap maker is a Custom workshop with no proven build route,
    # so the chain can never run from a workshop read alone.
    chains["soap"] = _chain(
        "Ashery", {"ash": ash, "blocks": blocks},
        "ash at zero" if ash == 0 else None,
    )
    chains["soap"]["maker_present"] = False
    chains["soap"]["maker_reason"] = (
        "soap maker is a Custom workshop; CUSTOM_WORKSHOP_ROUTE "
        "is unverified, so the maker never reads back")
    # The chain can never run from a workshop read alone (the
    # maker is Custom). The reason names the first missing piece:
    # the ashery workshop when it is absent, the maker otherwise.
    chains["soap"]["can_run"] = False
    if not chains["soap"]["present"]:
        chains["soap"]["reason"] = "no Ashery workshop"
    else:
        chains["soap"]["reason"] = chains["soap"]["maker_reason"]
    # Wood: carpenter's workshop + logs.
    chains["wood"] = _chain("Carpenters", {"wood": wood},
                            "wood at zero" if wood == 0 else None)
    # Bone: craftsdwarf's workshop + bone. Bone has no headline
    # (the CORPSEPIECE hide-vs-bone split is UNVERIFIED), so the
    # bone input is unknown.
    chains["bone"] = _chain(
        "Craftsdwarfs", {"bone": None},
        "bone: no bone headline; CORPSEPIECE split unverified",
    )
    # Leather: tanner's shop + hide. Hide counting belongs to
    # this track (CORPSEPIECE split UNVERIFIED), so unknown.
    chains["leather"] = _chain(
        "Tanners", {"hide": None, "leather": leather},
        "hide: no hide headline; CORPSEPIECE split unverified",
    )
    # Gems: jeweler's workshop + rough gems. Rough gems have no
    # stocks headline; read them from by_material (see
    # gem_floor), capped at REACHABLE rough gems when the
    # probe has run (RR4-4: cavern gems are not jeweller
    # stock; a known reachable 0 reads 0, not unknown).
    rough = _by_material_prefix_units(stocks, "ROUGH|")
    _gem_reach = _reach(stocks, "rough_gem_units")
    if _gem_reach is not None:
        _rough_gems = _gem_reach
    else:
        _rough_gems = sum(rough.values()) if rough else None
    chains["gems"] = _chain(
        "Jewelers",
        {"rough_gems": _rough_gems},
        "rough gems: no ROUGH rows in by_material"
        if not rough else None,
    )
    # Milling: quern or millstone + plants. The plant input is the
    # edible-raw stock; a quern/millstone furniture item is the
    # workshop's build material, not its input.
    chains["milling"] = _chain(
        "Millstone",
        {"quern": _stock_int(stocks, "quern_units"),
         "millstone": _stock_int(stocks, "millstone_units")},
        None,
    )
    chains["milling"]["quern_present"] = present.get("Quern", 0) > 0
    return {"available": True, "chains": chains}


# ---------------------------------------------------------------------------
# fuel_have_need / ore_have_need / alloy_have_need
# ---------------------------------------------------------------------------


#: Metals a jail cage may be forged from, cheapest/most common
#: first (RR4-2): the planner spends iron/copper before steel,
#: precious metals, or adamantine on a cage. Any other
#: INORGANIC bar token reads as a metal too (ash/potash/soap
#: bars carry non-INORGANIC tokens) and sorts after these.
CAGE_METAL_PREFERENCE = (
    "IRON", "COPPER", "BRONZE", "BISMUTH_BRONZE", "NICKEL",
    "ZINC", "TIN", "LEAD", "PIG_IRON", "SILVER", "GOLD",
    "ELECTRUM", "ROSE_GOLD", "BLACK_BRONZE", "STEEL",
    "PLATINUM", "ALUMINUM", "ADAMANTINE",
)

#: Bars one metal cage consumes at the forge (+ 1 fuel).
METAL_CAGE_BARS = 3


def metal_bars_on_hand(stocks: Any) -> dict[str, int]:
    """Metal bars on hand by metal token, from stocks.by_material.

    Bar rows decode ``BAR|INORGANIC:<METAL>`` (live 2026-12-04,
    BAR|INORGANIC:GOLD); fuel/ash/soap bars carry other token
    prefixes and are excluded. Malformed rows are skipped, never
    zeroed; no by_material reads as {} (unknown, not none)."""
    if not isinstance(stocks, dict):
        return {}
    rows = _by_material_prefix_units(stocks, "BAR|")
    out: dict[str, int] = {}
    for material, units in rows.items():
        if material.startswith("INORGANIC:") and units > 0:
            out[material[len("INORGANIC:"):]] = units
    return out


def pick_cage_metal(stocks: Any,
                    bars_needed: int = METAL_CAGE_BARS
                    ) -> str | None:
    """The metal to forge a jail cage from: the most-preferred
    metal holding at least ``bars_needed`` bars, or None."""
    bars = metal_bars_on_hand(stocks)
    for metal in CAGE_METAL_PREFERENCE:
        if bars.get(metal, 0) >= bars_needed:
            return metal
    for metal in sorted(bars):
        if bars[metal] >= bars_needed:
            return metal
    return None


def fuel_have_need(stocks: Any, jobs: Any) -> dict[str, Any]:
    """Charcoal + coke on hand against the fuel the queued
    smelt/forge/glass/kiln jobs need (1 per job, wiki).

    ``jobs`` is the jobs-section list (each with a ``type``). A
    fuel-needing job queued with 0 fuel is a refusal with the
    reason, never a silent queue. When the fuel headline is
    absent the have is None (unknown) and no refusal is issued
    — a refusal must name a measured zero, not an absent read.
    """
    if not isinstance(stocks, dict):
        return {"available": False}
    have = _fuel_have(stocks)
    need = 0
    for job in _as_list(jobs):
        if isinstance(job, dict) and job.get("type") in FUEL_JOB_TYPES:
            need += 1
    shortfall = None if have is None else max(0, need - have)
    refusal = None
    if have == 0 and need > 0:
        refusal = (f"{need} fuel-needing job(s) queued with 0 fuel "
                   "(charcoal + coke); queue charcoal first")
    return {"available": True, "have": have, "need": need,
            "shortfall": shortfall, "refusal": refusal}


def ore_have_need(stocks: Any, ore_token: Any,
                  bars_wanted: Any) -> dict[str, Any]:
    """Ore by kind against the next bar goal.

    ``ore_token`` is the boulder material token the caller names
    (e.g. ``"GALENA"`` — the module never invents an ore list).
    One ore boulder smelts to FOUR bars of its metal (DF wiki,
    Smelting page; native gold proven live 2026-12-04: 1 boulder
    -> 4 gold bars), so the need is ``ceil(bars_wanted / 4)``
    boulders — the old 1:1 line was wrong. Galena / tetrahedrite
    add a variable 0-4 silver on top of their 4 primary bars;
    the need counts primary bars only. Flux stone is counted
    separately (steel needs it; the steel rule refuses without
    flux named, it does not substitute).

    When the ore row is absent from by_material the have is None
    (unknown, not zero) — the fort may hold the ore under a token
    this call did not name.
    """
    if not isinstance(stocks, dict):
        return {"available": False}
    if not isinstance(ore_token, str) or not ore_token:
        return {"available": False,
                "reason": "ore_token must be a non-empty string"}
    bars = _int(bars_wanted)
    if bars is None or bars < 0:
        return {"available": False,
                "reason": "bars_wanted must be a non-negative int"}
    # Prefer the ore_by_kind headline when it exists; else the
    # by_material BOULDER row for the named token.
    have: int | None = None
    by_kind = _as_dict(stocks.get("ore_by_kind"))
    if by_kind:
        have = _int(by_kind.get(ore_token))
    if have is None:
        have = _by_material_units(stocks, "BOULDER|" + ore_token)
    need = -(-bars // ORE_BARS_PER_BOULDER)
    shortfall = None if have is None else max(0, need - have)
    return {"available": True, "ore": ore_token, "have": have,
            "need": need, "shortfall": shortfall,
            "flux_have": flux_have(stocks),
            "reason": None if have is not None else
            f"no BOULDER|{ore_token} row in by_material"}


#: The ore material tokens (DF raws inorganic_metal.txt +
#: inorganic_stone_mineral.txt, DF wiki "Ore"). A BOULDER row
#: whose material is in this set is an ore boulder — the
#: planner's "ore before smelter" rule (rule 2) keys on it.
ORE_TOKENS: frozenset[str] = frozenset({
    "GALENA", "NATIVE_GOLD", "NATIVE_COPPER", "NATIVE_SILVER",
    "NATIVE_PLATINUM", "NATIVE_ALUMINUM", "HORN_SILVER",
    "CASSITERITE", "HEMATITE", "LIMONITE", "MAGNETITE",
    "MALACHITE", "TETRAHEDRITE", "SPHALERITE", "BISMUTHINITE",
    "GARNIERITE", "PYROLUSITE", "RUTILE", "CHROMITE",
    "COBALTITE", "ILMENITE",
})

#: Primary bars per ore boulder on the plain SmeltOre job (DF
#: wiki, Smelting page: "Smelting an ore gives 4 bars of metal";
#: native gold proven live 2026-12-04: 1 boulder -> 4 gold bars).
#: Galena / tetrahedrite add a variable 0-4 silver on top of
#: their 4 primary bars — the count here is primary bars only,
#: the number a postcondition can assert.
ORE_BARS_PER_BOULDER = 4

#: Ore token -> product metal token on the plain SmeltOre job
#: (DF wiki, Ore page, "Metal created" column). Only ores with a
#: known product are listed: PYROLUSITE / RUTILE / CHROMITE /
#: COBALTITE / ILMENITE are in ORE_TOKENS but the Ore page lists
#: no metal for them (they do not smelt), so no smelt rule fires
#: for them — an ore with no product here is held, never guessed.
ORE_PRODUCT: dict[str, str] = {
    "NATIVE_ALUMINUM": "ALUMINUM",
    "BISMUTHINITE": "BISMUTH",
    "CASSITERITE": "TIN",
    "NATIVE_COPPER": "COPPER",
    "GALENA": "LEAD",
    "GARNIERITE": "NICKEL",
    "NATIVE_GOLD": "GOLD",
    "HEMATITE": "IRON",
    "HORN_SILVER": "SILVER",
    "LIMONITE": "IRON",
    "MAGNETITE": "IRON",
    "MALACHITE": "COPPER",
    "NATIVE_PLATINUM": "PLATINUM",
    "NATIVE_SILVER": "SILVER",
    "SPHALERITE": "ZINC",
    "TETRAHEDRITE": "COPPER",
}


def smelt_product(ore_token: Any) -> dict[str, Any] | None:
    """The plain-smelt product of one ore token, or None when the
    ore has no known product (not smeltable, or not in the table
    — never guessed). Returns ``{"ore", "product", "bars"}`` with
    ``bars`` the primary bars per boulder (4)."""
    if not isinstance(ore_token, str):
        return None
    product = ORE_PRODUCT.get(ore_token)
    if product is None:
        return None
    return {"ore": ore_token, "product": product,
            "bars": ORE_BARS_PER_BOULDER}


def ore_on_hand(stocks: Any) -> dict[str, Any]:
    """Ore boulders on hand, by token.

    Reads the by_material BOULDER rows (and the ore_by_kind
    headline when it exists) and returns only the rows whose
    material is in ORE_TOKENS. A token with no row is absent
    from the result (unknown, not zero) — the caller must not
    treat a missing token as zero. Live by_material rows carry
    the material prefixed (``INORGANIC:NATIVE_GOLD`` on this
    track's base) or bare (``NATIVE_GOLD`` — stocks.lua strips
    the ``INORGANIC:`` prefix for BOULDER/ROUGH since
    2026-12-04), so the prefix is stripped before the
    ORE_TOKENS check — a bare-token comparison reads no ore at
    all against prefixed rows (live 2026-12-04: the smelt task
    failed "no BOULDER row" with 6 gold boulders on the fort,
    because the rows read ``INORGANIC:NATIVE_GOLD``).
    """
    if not isinstance(stocks, dict):
        return {"available": False}
    found: dict[str, int] = {}
    by_kind = _as_dict(stocks.get("ore_by_kind"))
    if by_kind:
        for token, units in by_kind.items():
            bare = str(token).split(":")[-1]
            if bare in ORE_TOKENS:
                n = _int(units)
                if n is not None and n > 0:
                    found[bare] = n
    if not found:
        for token, n in _by_material_prefix_units(
                stocks, "BOULDER|").items():
            bare = str(token).split(":")[-1]
            if bare in ORE_TOKENS and n > 0:
                found[bare] = found.get(bare, 0) + n
    return {"available": True, "ore": found,
            "total": sum(found.values())}


def alloy_have_need(stocks: Any, alloy: Any) -> dict[str, Any]:
    """Have/need per reagent for one alloy reaction.

    ``alloy`` is a reaction name from ALLOY_REACTIONS (e.g.
    ``"BRONZE_MAKING"`` for the ore variant, ``"BRONZE_MAKING2"``
    for the bar-from-bars variant). Bar reagents convert from
    bar-units to bar items (150 units = 1 bar); ore and flux
    reagents are boulders (1 = 1 item); coal is a fuel bar
    (150 units = 1 bar). A reagent whose stock row is absent
    reads as unknown (None), never zero — the fort may hold it
    under a token this read did not cover.

    Steel refuses without flux named: a steel call with no flux
    on hand returns ``can_run: False`` with the flux reason, it
    does not substitute another stone.
    """
    if not isinstance(stocks, dict):
        return {"available": False}
    if not isinstance(alloy, str) or alloy not in ALLOY_REACTIONS:
        return {"available": False,
                "reason": f"unknown alloy reaction {alloy!r}"}
    spec = ALLOY_REACTIONS[alloy]
    reagents: list[dict[str, Any]] = []
    missing: list[str] = []
    unknown: list[str] = []
    for kind, name, amount in spec["reagents"]:
        if kind == "ore":
            have = _by_material_units(stocks, "BOULDER|" + name)
            need = amount
            label = f"ore {name}"
        elif kind == "bar":
            # Bars decode to INORGANIC:<metal> (live 2026-12-04:
            # BAR|INORGANIC:GOLD 4 on the region2 scratch fort).
            # METAL: is not a material class: the live matinfo
            # probe finds no METAL:GOLD / METAL:COPPER.
            have = _by_material_units(stocks, "BAR|INORGANIC:" + name)
            # 150 bar-units = 1 bar item; a non-multiple rounds
            # up (a partial bar cannot satisfy a reagent).
            need = -(-amount // 150)
            label = f"bar {name}"
        elif kind == "flux":
            have = flux_have(stocks)
            need = amount
            label = "flux boulder"
        elif kind == "coal":
            have = _fuel_have(stocks)
            need = -(-amount // 150)
            label = "coal bar (fuel)"
        elif kind == "thread":
            # Same prefix: thread rows keep the full token, and the
            # adamantine material token is INORGANIC:ADAMANTINE
            # (live matinfo probe 2026-12-04). No adamantine
            # thread row has been observed on any fort yet.
            have = _by_material_units(stocks, "THREAD|INORGANIC:" + name)
            if have is not None:
                # Cap at reachable thread (RR3-1): adamantine
                # thread out of reach cannot feed the reaction.
                from .thread_reach import reachable_stock
                _cap = reachable_stock(stocks, "thread_units")
                if _cap is not None:
                    have = min(have, _cap)
            need = amount
            label = f"thread {name}"
        else:  # pragma: no cover - the table is fixed above
            have, need, label = None, amount, name
        shortfall = None
        if have is None:
            unknown.append(label)
        else:
            shortfall = max(0, need - have)
            if shortfall > 0:
                missing.append(label)
        reagents.append({"kind": kind, "name": name, "label": label,
                         "have": have, "need": need,
                         "shortfall": shortfall})
    can_run = not missing and not unknown
    reason = None
    if missing:
        reason = "missing: " + ", ".join(missing)
    elif unknown:
        # The refusal names the missing piece: steel without flux
        # observed refuses with flux named, it does not substitute.
        reason = "unknown: " + ", ".join(unknown)
    return {"available": True, "alloy": alloy,
            "reaction": alloy, "index": spec["index"],
            "variant": spec["variant"], "product": spec["product"],
            "reagents": reagents, "can_run": can_run,
            "missing": missing, "unknown": unknown, "reason": reason}


# ---------------------------------------------------------------------------
# Ledgers: soap, wood, bone, gems
# ---------------------------------------------------------------------------


def soap_ledger(stocks: Any) -> dict[str, Any]:
    """The SOAP_MAKING.md section 6 ledger: lye on hand, tallow/oil
    on hand, ash on hand, and the bars each supports.

    The lye-vs-potash allocation rule (section 7): potash takes
    lye only when soap is covered — the planner keeps 1 lye
    bucket back for soap and spends only the surplus on
    potash (animal_planner.fertilizer_decisions). Lye reads
    the stocks lye_units headline (R2-21 remainder3); tallow
    has no headline yet and reads unknown unless by_material
    carries it. Ash is the known start: 1 ash bar -> 1 lye
    (MakeLye 188).
    """
    if not isinstance(stocks, dict):
        return {"available": False}
    ash = _stock_int(stocks, "ash_units")
    # stocks.lua lye_units headline (R2-21 remainder3,
    # LIQUID_MISC token LYE live-verified); by_material rows
    # are the old-collect fallback.
    lye = _stock_int(stocks, "lye_units")
    if lye is None:
        lye = _by_material_units(stocks, "LIQUID_MISC|LYE")
    if lye is None:
        lye = _by_material_units(stocks, "LIQUID_MISC|LYE_MISC")
    tallow = _by_material_units(stocks, "LIQUID_MISC|TALLOW")
    if tallow is None:
        tallow = _stock_int(stocks, "tallow_units")
    # Bars supported: 1 lye + 1 tallow -> 1 soap bar; 1 lye ->
    # 1 potash (MakePotashFromLye 189) or 1 ash -> 1 potash
    # (MakePotashFromAsh 191). Unknown inputs give unknown bars.
    soap_bars: int | None = None
    if lye is not None and tallow is not None:
        soap_bars = min(lye, tallow)
    potash_from_lye: int | None = None
    if lye is not None:
        potash_from_lye = lye
    potash_from_ash: int | None = None
    if ash is not None:
        potash_from_ash = ash
    return {"available": True, "ash": ash, "lye": lye,
            "tallow": tallow, "soap_bars": soap_bars,
            "potash_from_lye": potash_from_lye,
            "potash_from_ash": potash_from_ash,
            "reason": None if lye is not None else
            "lye: LYE_COUNT unknown (no lye_units headline or "
                    "LIQUID_MISC|LYE row)"}


def wood_ledger(stocks: Any, jobs: Any = None,
                burn_per_day: Any = None) -> dict[str, Any]:
    """The WOODWORKING.md section 6 ledger: logs on hand, the
    charcoal / bed / barrel / craft claims on them, and
    days-remaining at the observed burn rate.

    Claims come from the queued jobs list (make_charcoal takes 1
    log each; the bed / barrel claims are the queued ConstructBed
    / MakeBarrel jobs, 1 log each). ``burn_per_day`` is the
    observed log burn per day (the caller measures it); without
    it, days-remaining is unknown, never a guessed number.
    """
    if not isinstance(stocks, dict):
        return {"available": False}
    from .thread_reach import reachable_stock as _reach
    wood = _reach(stocks, "wood_units")
    charcoal_jobs = 0
    bed_jobs = 0
    barrel_jobs = 0
    for job in _as_list(jobs):
        if not isinstance(job, dict):
            continue
        job_type = job.get("type")
        if job_type == "MakeCharcoal":
            charcoal_jobs += 1
        elif job_type == "ConstructBed":
            bed_jobs += 1
        elif job_type == "MakeBarrel":
            barrel_jobs += 1
    claims = charcoal_jobs + bed_jobs + barrel_jobs
    burn = _int(burn_per_day) if burn_per_day is not None else None
    days_remaining: int | float | None = None
    if wood is not None and burn is not None and burn > 0:
        days_remaining = wood // burn
    return {"available": True, "wood": wood,
            "claims": {"charcoal": charcoal_jobs, "bed": bed_jobs,
                       "barrel": barrel_jobs, "total": claims},
            "unclaimed": None if wood is None else max(0, wood - claims),
            "burn_per_day": burn, "days_remaining": days_remaining}


def bone_reserve(stocks: Any, reserved: Any,
                 use: Any = 0) -> dict[str, Any]:
    """The bone ledger with the mood reserve held back
    (BONE_CARVING.md section 5.1).

    ``reserved`` is the mood reserve, a number from the moods
    module, never a constant invented here. Bone has no headline
    yet (the CORPSEPIECE hide-vs-bone split is UNVERIFIED), so
    the bone count reads from a ``bone_units`` headline when
    present, else None (unknown). A use that would breach the
    reserve returns ``decision_owed: True`` (the R2-17 reserved
    shape) — the caller surfaces it, the module never spends the
    reserve silently.
    """
    if not isinstance(stocks, dict):
        return {"available": False}
    reserve = _int(reserved)
    if reserve is None or reserve < 0:
        return {"available": False,
                "reason": "reserved must be a non-negative int"}
    want = _int(use)
    if want is None or want < 0:
        return {"available": False,
                "reason": "use must be a non-negative int"}
    bone = _stock_int(stocks, "bone_units")
    if bone is None:
        bone = _by_material_units(stocks, "CORPSEPIECE|BONE")
    usable: int | None = None
    if bone is not None:
        usable = max(0, bone - reserve)
    decision_owed = usable is not None and want > usable
    return {"available": True, "bone": bone, "reserved": reserve,
            "usable": usable, "use": want,
            "decision_owed": decision_owed,
            "reason": None if bone is not None else
            "bone: no bone headline; CORPSEPIECE split unverified"}


def gem_floor(stocks: Any, reserved: Any,
              use: Any = 0) -> dict[str, Any]:
    """Rough gems by type with the mood reserve held back
    (GEMCUTTING.md section 2.8).

    Rough gems read from the ``ROUGH|`` rows of by_material
    (e.g. ``ROUGH|WHITE JADE``). Cut gems are not re-cut and set
    gems are not re-set — this ledger counts rough only.
    ``reserved`` is the mood reserve from the moods module. A use
    that would breach the reserve returns ``decision_owed: True``.
    """
    if not isinstance(stocks, dict):
        return {"available": False}
    reserve = _int(reserved)
    if reserve is None or reserve < 0:
        return {"available": False,
                "reason": "reserved must be a non-negative int"}
    want = _int(use)
    if want is None or want < 0:
        return {"available": False,
                "reason": "use must be a non-negative int"}
    rough = _by_material_prefix_units(stocks, "ROUGH|")
    total: int | None = sum(rough.values()) if rough else None
    # RR4-4: the floor ledger counts REACHABLE rough gems —
    # a mood reserve held in the caverns reserves nothing.
    from .thread_reach import reachable_stock as _reach
    _gem_reach = _reach(stocks, "rough_gem_units")
    if _gem_reach is not None:
        total = _gem_reach
    usable: int | None = None
    if total is not None:
        usable = max(0, total - reserve)
    decision_owed = usable is not None and want > usable
    return {"available": True, "rough": rough, "total": total,
            "reserved": reserve, "usable": usable, "use": want,
            "decision_owed": decision_owed,
            "reason": None if rough else
            "rough gems: no ROUGH rows in by_material"}


# ---------------------------------------------------------------------------
# Snapshot lines + events
# ---------------------------------------------------------------------------


def industries_snapshot_lines(state: Any, *, limit: int = 3) -> list[str]:
    """Capped lines, exceptions only, 0 lines when every chain that
    can run is running and nothing is short.

    One line per short chain (a chain whose workshop is present
    but whose input is at zero or unknown in a way that blocks
    it), capped at ``limit``. A chain with no workshop is not an
    exception — it is a build the planner has not emitted yet.
    """
    if not isinstance(state, dict):
        return []
    status = chain_status(state)
    if not status.get("available"):
        return []
    stocks = _as_dict(state.get("stocks"))
    lines: list[str] = []
    chains = _as_dict(status.get("chains"))
    for name, chain in chains.items():
        if not isinstance(chain, dict):
            continue
        if not chain.get("present"):
            continue
        if chain.get("can_run"):
            continue
        reason = chain.get("reason")
        if reason:
            lines.append(f"{name}: {reason}")
        if len(lines) >= limit:
            break
    # Fuel is the P1 exception: a running chain with 0 fuel.
    fuel = _fuel_have(stocks)
    if fuel == 0:
        jobs = _as_list(_as_dict(state.get("jobs")).get("list"))
        need = sum(1 for j in jobs
                   if isinstance(j, dict)
                   and j.get("type") in FUEL_JOB_TYPES)
        if need > 0:
            lines.insert(0, f"fuel out: {need} fuel-needing job(s) "
                            "queued with 0 fuel")
    return lines[:limit]


def industry_event(prev: Any, curr: Any,
                   *, tick: int | None = None) -> dict[str, Any] | None:
    """An ``industry_shortage`` record when a running chain's input
    hits zero (fuel out, ore out, lye out), edge-triggered.

    ``prev`` / ``curr`` are chain_status outputs (the
    ``{"available": True, "chains": {...}}`` shape). The event
    fires on the transition — the chain could run before and
    cannot now because an input hit zero — not on every tick the
    chain stays short. A chain that was already short in ``prev``
    fires nothing. Returns None when nothing transitioned.
    """
    if not isinstance(prev, dict) or not isinstance(curr, dict):
        return None
    if not prev.get("available") or not curr.get("available"):
        return None
    prev_chains = _as_dict(prev.get("chains"))
    curr_chains = _as_dict(curr.get("chains"))
    for name, curr_chain in curr_chains.items():
        if not isinstance(curr_chain, dict):
            continue
        prev_chain = _as_dict(prev_chains.get(name))
        if not prev_chain.get("can_run"):
            continue
        if curr_chain.get("can_run"):
            continue
        # It could run before and cannot now: find the input that
        # hit zero (an input that was > 0 and is now 0).
        prev_inputs = _as_dict(prev_chain.get("inputs"))
        curr_inputs = _as_dict(curr_chain.get("inputs"))
        for key, curr_val in curr_inputs.items():
            prev_val = prev_inputs.get(key)
            if (isinstance(prev_val, int) and prev_val > 0
                    and curr_val == 0):
                event: dict[str, Any] = {
                    "kind": "industry_shortage",
                    "chain": name, "input": key,
                    "severity": "warning",
                }
                if tick is not None:
                    event["tick"] = tick
                return event
    return None
