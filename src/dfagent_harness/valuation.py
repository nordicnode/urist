"""Per-item trade value for the trading sell list (TRADING.md §5.2).

The sell list (``trading.build_sell_list``) ranks goods by value
density — live value per unit weight — but the daemon never feeds
it: ``daemon._compute_trading`` leaves ``sell`` None because no
per-item value read existed. This module is the read, in two parts:

1.  **Live value (authoritative).** DFHack exposes a direct
    per-item value: ``dfhack.items.getValue(item)`` — "Calculates
    the Basic Value of an item, as seen in the View Item screen"
    (DFHack Lua API, 0.47.05-r6). ``lua/probe_item_values.lua``
    calls it once per in-play item (plus ``getItemBaseValue``,
    quality, weight, and the trade flags) and :func:`parse_item_values_probe`
    turns the probe JSON into normalised per-stack records.
    :func:`to_sell_list_goods` groups those records into the goods
    :func:`trading.build_sell_list` consumes. The live value is
    what the sell list prices on; nothing here guesses a value.

2.  **Formula estimate (cross-check / offline fallback).**
    :func:`compute_unit_value` implements the DF value formula
    from the wiki's "Item value" page (DF2014, local DF wiki
    export): ``floor(base x material x quality_mult) +
    quality_bonus + sum(decorations)``, all in integer math,
    rounded down at each step. :func:`estimate_value` applies it
    to a probe record when the record carries the inputs it
    needs (probe ``base_value`` — material-inclusive, VG-2 —
    ``quality``, ``decorations``, ``stack_size``;
    ``material_value`` only for table-base/decoration/meal
    pricing); when a needed input is missing it returns None — an unestimable item is never priced on a
    guess, it is flagged ``value_match: None`` and the live value
    still stands. A mismatch between live and estimate is a
    signal (bad formula input, or a formula the live game
    disagrees with), never a reason to overwrite the live read.

Formula inputs and where each comes from (all per item):

* ``base_value`` — the form's base value (mug 10, statue 25,
  block/bar 5, ...; weapons ``SIZE/50 + 1``, doubled with EDGE
  attacks; ammo ``SIZE/200 + 1`` per unit). Source: the probe's
  ``dfhack.items.getItemBaseValue`` call, or the
  :data:`BASE_VALUES` table when the probe did not emit one.
  SETTLED live 2026-11-29 (VG-2): ``getItemBaseValue`` returns
  base ALREADY multiplied by the material value (copper pick
  44 = 22 form x 2 copper; iron pick 220 = 22 x 10).
  :func:`estimate_value` therefore does NOT multiply a probe
  ``base_value`` by ``material_value`` again; only a
  :data:`BASE_VALUES` table base (pure form) is multiplied.
* ``material_value`` — the ``MATERIAL_VALUE`` of what the item
  is made of (wood 1, copper 2, iron/silver 10, steel/gold 30,
  adamantine 300, ...). Source: the probe's matinfo decode
  (``decoded.material.material_value`` — VG-3: the field is
  ``material_value``, not ``value``; reading ``.value`` yielded
  None for all 3,132 live records), else None. With a probe
  ``base_value`` the estimate no longer needs it (VG-2); it is
  still required for table-base, decoration and meal pricing.
* ``quality`` — 0 none, 1 well-crafted, 2 finely-crafted,
  3 superior, 4 exceptional, 5 masterful; artifacts carry
  ``artifact: True`` and use the artifact row (x20, +300)
  instead of the masterful row. Source: the probe's
  ``item:getQuality()`` + ``flags.artifact``.
* ``decorations`` — each ``{"base": 10 | 20, "material_value": int,
  "quality": int}`` (gem decorations use base 20). Source: the
  probe's ``item.improvements`` walk. Ammo/bolt decorations are
  divided by 30 before multiplying by stack size (wiki).
* ``stack_size`` — units in the stack. Source: the probe's
  ``item:getStackSize()``. The stack total is the unit value
  times the stack size.

Quality table (wiki "Item value", DF2014 — confirmed against
disassembly per the page's edit history). NOTE the older 23a/40d
wiki pages give a different table (x2/x3/x4/x5/x12, artifact
x120); the DF2014 table below is the one the live game uses
according to the current page, and the live-vs-estimate check
in :func:`normalise_item_record` is the arbiter — if quality
items mismatch live, the table (not the live read) is wrong.

Non-tradable / zero-value edge cases: base value 0 (corpse,
remains, body part, small rock) estimates 0 at quality 0 (such
items carry no quality levels); items with no material value
(``material_value`` None) cannot be estimated (None, not 0); a
live value of 0 is kept as 0, never replaced by the estimate.

Weight is NOT part of the value formula; it is the other half
of value density and comes from the probe (``calculateWeight``
vmethod, falling back to the ``weight`` field — there is no
``dfhack.items.getWeight`` in 0.47.05, verified against the
0.47.05-r6 Lua API and the libdfhack.so symbols). A record with
no weight still parses; :func:`trading.build_sell_list` refuses
it with "no weight", as it should.

This module is pure (no RPC, no daemon, no game) so the whole
of it is offline-testable. It does NOT wire itself into the
daemon, the planner, or the sell list — see docs/integrations/INTEGRATION.md.
"""

from __future__ import annotations

import json
import math
from fractions import Fraction
from typing import Any

#: The Lua probe that emits per-item records (in ``lua/`` next to
#: this module). The coordinator deploys it; this module only
#: parses what it emits.
PROBE_LUA = "probe_item_values.lua"

#: Probe section name, as the Lua file prints it.
PROBE_SECTION = "item_values"

# -- the value formula (wiki "Item value", DF2014) --------------------------

#: Quality multiplier and flat bonus per quality level, as exact
#: fractions (the wiki's 4/3 for superior is exact, not 1.33).
#: Key: 0 none, 1 well-crafted, 2 finely-crafted, 3 superior,
#: 4 exceptional, 5 masterful.
QUALITY_MULTIPLIERS: dict[int, Fraction] = {
    0: Fraction(1, 1),
    1: Fraction(11, 10),
    2: Fraction(6, 5),
    3: Fraction(4, 3),
    4: Fraction(3, 2),
    5: Fraction(2, 1),
}

#: Flat quality bonus added after the multiplier, per level.
QUALITY_BONUSES: dict[int, int] = {
    0: 0,
    1: 3,
    2: 6,
    3: 10,
    4: 15,
    5: 30,
}

#: Artifact row: replaces the masterful row when ``artifact`` is
#: true (an artifact is masterful quality with a unique name).
ARTIFACT_MULTIPLIER = Fraction(20, 1)
ARTIFACT_BONUS = 300

#: Base value of one decoration (20 when the decoration is a gem).
DECORATION_BASE_VALUE = 10
GEM_DECORATION_BASE_VALUE = 20

#: Ammo/bolt decoration totals are divided by this before
#: multiplying by stack size (wiki "Item value" note 3).
AMMO_DECORATION_DIVISOR = 30

#: Item types whose decorations take the ammo divisor. The probe
#: emits the DF type name (``df.item_type``); the estimator
#: checks membership here.
AMMO_TYPES = frozenset({"AMMO"})

#: Base values for the forms the wiki tables (no quality levels /
#: misc. items with quality). Used by :func:`estimate_value`
#: when the probe record carries no ``base_value`` (and by the
#: offline tests). SIZE-dependent forms — weapons (``SIZE/50 +
#: 1``, doubled with EDGE attacks), armor (5 paired / 10),
#: ammo (``SIZE/200 + 1`` per unit) — are NOT in this table:
#: their base comes from the probe's ``getItemBaseValue`` call.
BASE_VALUES: dict[str, int] = {
    # No quality levels.
    "CORPSE": 0, "REMAINS": 0, "CORPSEPIECE": 0,
    "GLOB": 1, "SEEDS": 1, "DRINK": 1, "POWDER": 1, "EXTRACT": 1,
    "FISH": 2, "FISH_RAW": 2, "MEAT": 2, "EGG": 2, "PLANT": 2,
    "LEAVES": 2,
    "WOOD": 3, "BOULDER": 3, "ROUGH": 3,
    "BAR": 5, "BLOCKS": 5, "LEATHER": 5,
    "THREAD": 6, "GEM": 6,
    "CHEESE": 10,
    # With quality levels.
    "DIE": 1, "ORTHOPEDIC_CAST": 1, "AMMO": 1,
    "CLOTH": 7,
    "ANIMALTRAP": 10, "AMULET": 10, "ANVIL": 10, "ARMORSTAND": 10,
    "BACKPACK": 10, "BARREL": 10, "BED": 10, "BIN": 10, "BOOK": 10,
    "BOOKCASE": 10, "BOWL": 10, "BOX": 10, "BRACELET": 10,
    "BUCKET": 10, "CABINET": 10, "CAGE": 10, "CHAIN": 10,
    "CHAIR": 10, "CLEAVER": 10, "COFFIN": 10, "CROWN": 10,
    "CRUTCH": 10, "EARRING": 10, "FIGURINE": 10, "FLASK": 10,
    "FLOODGATE": 10, "GOBLET": 10, "GRATE": 10, "HATCH_COVER": 10,
    "HIVE": 10, "JUG": 10, "KNIFE": 10, "LADLE": 10, "POT": 10,
    "MILLSTONE": 10, "MORTAR": 10, "NEST_BOX": 10, "PEDESTAL": 10,
    "PESTLE": 10, "PIPE_SECTION": 10, "POUCH": 10, "QUIVER": 10,
    "QUERN": 10, "RING": 10, "SCEPTER": 10, "SHIELD": 10,
    "SLAB": 10, "SPLINT": 10, "TABLE": 10, "TOTEM": 10, "TOY": 10,
    "TRAPCOMP": 10,
    "STATUE": 25, "WINDOW": 25,
    "BALLISTAARROWHEAD": 10,
    "MECHANISM": 30, "BALLISTAPART": 30, "CATAPULTPART": 30,
    "CAULDRON": 50, "MINECART": 50, "WHEELBARROW": 50,
}

#: Coins (base 1/50 per coin; a stack of 500 is 10☼), weapons
#: (``SIZE/50 + 1``, doubled with EDGE attacks), armor (5 paired
#: / 10) and cut gems (base 20 vs rough 6) are SIZE- or
#: subtype-dependent, so they are deliberately NOT in
#: :data:`BASE_VALUES`: their base must come from the probe's
#: ``getItemBaseValue`` call, never from a guessed table row.

#: Flux stones (by inorganic id, as it appears in the matinfo
#: token ``INORGANIC:<id>``). A good made of one is never sold
#: (§5.1: flux is kept for steel) — :func:`to_sell_list_goods`
#: sets its material to ``"flux stone"`` so the existing
#: ``"flux" in material`` refusal in ``build_sell_list`` fires.
FLUX_STONE_IDS = frozenset({
    "CALCITE", "CHALK", "DOLOMITE", "LIMESTONE", "MARBLE",
})

#: Metal inorganic ids: ``material_kind`` maps these to
#: ``"metal"`` (VG-3: INORGANIC:IRON fell through to the
#: ``"stone"`` default, so the iron pick was labelled stone).
METAL_IDS = frozenset({
    "IRON", "COPPER", "STEEL", "SILVER", "GOLD", "BRONZE",
    "BRASS", "TIN", "LEAD", "ZINC", "NICKEL", "PLATINUM",
    "ALUMINUM", "ADAMANTINE", "BISMUTH_BRONZE", "PIG_IRON",
    "STERLING_SILVER", "ROSE_GOLD", "ELECTRUM", "BLACK_BRONZE",
    "BILLON", "PEWTER", "LAY_PEWTER", "TRIFLE_PEWTER",
    "FINE_PEWTER", "BISMUTH",
})

#: Container item types: a good of one of these is sold only
#: when empty (``build_sell_list`` §5.1).
CONTAINER_TYPES = frozenset({"BARREL", "BIN", "BOX", "BAG", "CAGE"})

#: DF item type -> sell-list category (the names
#: ``trading._reserve_for`` and ``build_sell_list`` read:
#: ``food``/``drink``/``wood``/``cloth``/``leather`` carry
#: reserves; ``bars`` is refused outright, "sell as finished
#: goods, not as bars"). Anything unmapped lands in ``other``
#: (no reserve, no special refusal).
TYPE_CATEGORIES: dict[str, str] = {
    "DRINK": "drink",
    "FOOD": "food", "MEAT": "food", "FISH": "food",
    "FISH_RAW": "food", "CHEESE": "food", "EGG": "food",
    "PLANT": "food", "LEAVES": "food", "GLOB": "food",
    "POWDER": "food", "EXTRACT": "food",
    "WOOD": "wood",
    "CLOTH": "cloth", "THREAD": "thread",
    "LEATHER": "leather",
    "BAR": "bars",
    "BOULDER": "stone", "ROUGH": "stone", "BLOCKS": "stone",
    "GEM": "gems", "GEM_CUT": "gems",
    "COIN": "coins",
    "SEEDS": "seeds",
    "CORPSE": "refuse", "REMAINS": "refuse",
    "CORPSEPIECE": "refuse",
    "AMMO": "ammo", "BOLT": "ammo",
    "WEAPON": "weapons",
    "ARMOR": "armor", "SHOES": "armor", "HELM": "armor",
    "GLOVES": "armor", "PANTS": "armor", "SHIELD": "armor",
}

# -- strict input checks (repo malformed-input rule) ------------------------

#: Anything that is not an int (bools included) is a type error,
#: never a silent 0/1 — mirrors trading.py's ``_require_*``.
_BOOL = bool


def _quality_or_default(value: Any) -> int:
    """Quality 0-5, or 0 when the probe could not read it.

    An unreadable quality defaults to 0 (no multiplier): the
    live value is unaffected and the estimate may mismatch
    (``value_match: False``), which is the correct signal, not
    a reason to drop the record.
    """
    if value is None:
        return 0
    return _require_int(value, "item quality")


def _mandated_or_default(value: Any) -> bool:
    """Mandated flag, or True when the probe could not read it.

    Fail closed, in the opposite direction from quality: an
    unreadable mandate check must refuse the item from sale
    (selling a mandated item is a game penalty), never assume
    it is free. A systematic ``checkMandates`` failure empties
    the sell list loudly instead of selling mandated goods.
    """
    if value is None:
        return True
    return _require_bool(value, "item mandated")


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
    if isinstance(value, _BOOL) or not isinstance(value, int):
        raise TypeError(f"{field} must be an int, got "
                        f"{type(value).__name__}")
    return value


def _require_number(value: Any, field: str) -> int | float:
    if isinstance(value, _BOOL) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number, got "
                        f"{type(value).__name__}")
    if not math.isfinite(value):
        raise ValueError(f"{field} must be finite, got {value!r}")
    return value


def _require_str(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a str, got "
                        f"{type(value).__name__}")
    return value


def _require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, _BOOL):
        raise TypeError(f"{field} must be a bool, got "
                        f"{type(value).__name__}")
    return value


def _optional_int(value: Any, field: str) -> int | None:
    if value is None:
        return None
    return _require_int(value, field)


def _optional_number(value: Any, field: str) -> int | float | None:
    if value is None:
        return None
    return _require_number(value, field)


def _optional_str(value: Any, field: str) -> str | None:
    if value is None:
        return None
    return _require_str(value, field)


def _optional_bool(value: Any, field: str) -> bool | None:
    if value is None:
        return None
    return _require_bool(value, field)


# -- the formula ------------------------------------------------------------

def _quality_row(quality: int, artifact: bool
                 ) -> tuple[Fraction, int]:
    """(multiplier, bonus) for a quality level (artifact overrides)."""
    if not isinstance(quality, int) or isinstance(quality, _BOOL):
        raise TypeError(f"quality must be an int, got "
                        f"{type(quality).__name__}")
    if quality < 0 or quality > 5:
        raise ValueError(f"quality must be 0-5, got {quality}")
    if artifact:
        return (ARTIFACT_MULTIPLIER, ARTIFACT_BONUS)
    return (QUALITY_MULTIPLIERS[quality], QUALITY_BONUSES[quality])


def _decoration_value(deco: Any) -> int:
    """One decoration's value (wiki: base 10, 20 for gems).

    ``deco`` is ``{"base": int, "material_value": int,
    "quality": int}`` (``"gem": True`` selects the 20 base
    instead of passing ``"base": 20``). The quality multiplier
    and bonus of the decoration itself apply, exactly as for
    the item. Integer math throughout: the product is floored
    before the bonus is added, per the wiki's meal worked
    example.
    """
    d = _require_dict(deco, "decoration")
    gem = d.get("gem", False)
    gem = _require_bool(gem, "decoration gem")
    base = d.get("base")
    if base is None:
        base = GEM_DECORATION_BASE_VALUE if gem \
            else DECORATION_BASE_VALUE
    base = _require_int(base, "decoration base")
    if base < 0:
        raise ValueError(f"decoration base must be >= 0, got {base}")
    mat = _require_int(d.get("material_value"),
                       "decoration material_value")
    if mat < 0:
        raise ValueError("decoration material_value must be >= 0, "
                         f"got {mat}")
    quality = d.get("quality", 0)
    quality = _require_int(quality, "decoration quality")
    if quality < 0 or quality > 5:
        raise ValueError("decoration quality must be 0-5, got "
                         f"{quality}")
    mult, bonus = QUALITY_MULTIPLIERS[quality], QUALITY_BONUSES[quality]
    return int(base * mat * mult) + bonus


def compute_unit_value(base_value: Any, material_value: Any,
                       quality: Any = 0, decorations: Any = None,
                       *, artifact: Any = False,
                       item_type: Any = None) -> int:
    """One unit's value in ☼ from the wiki formula.

    ``floor(base x material x quality_mult) + quality_bonus +
    sum(decorations)``. ``decorations`` is a list of
    :func:`_decoration_value` dicts; for ammo/bolt types the
    decoration total is divided by 30 (rounded down) before
    being added (wiki note 3). ``base_value`` 0 (corpse,
    remains) is 0 at quality 0 — such items have no quality
    levels, so a nonzero quality on a 0 base is unreachable
    in practice and the bonus would still apply per the
    formula. Negative inputs raise ValueError; wrong types
    raise TypeError.
    """
    base = _require_int(base_value, "base_value")
    if base < 0:
        raise ValueError(f"base_value must be >= 0, got {base}")
    mat = _require_int(material_value, "material_value")
    if mat < 0:
        raise ValueError(f"material_value must be >= 0, got {mat}")
    quality = _require_int(quality, "quality")
    artifact = _require_bool(artifact, "artifact")
    if item_type is not None:
        item_type = _require_str(item_type, "item_type")
    decos = []
    if decorations is not None:
        decos = _require_list(decorations, "decorations")
    mult, bonus = _quality_row(quality, artifact)
    value = int(base * mat * mult) + bonus
    if decos:
        deco_total = sum(_decoration_value(d) for d in decos)
        if item_type in AMMO_TYPES:
            deco_total //= AMMO_DECORATION_DIVISOR
        value += deco_total
    return value


def compute_stack_value(base_value: Any, material_value: Any,
                        stack_size: Any, quality: Any = 0,
                        decorations: Any = None, *,
                        artifact: Any = False,
                        item_type: Any = None) -> int:
    """A whole stack's value: unit value x stack size."""
    size = _require_int(stack_size, "stack_size")
    if size < 0:
        raise ValueError(f"stack_size must be >= 0, got {size}")
    return compute_unit_value(
        base_value, material_value, quality, decorations,
        artifact=artifact, item_type=item_type) * size


def compute_meal_value(meal_quality: Any,
                       main_material_value: Any,
                       ingredients: Any, stack_size: Any) -> int:
    """A stack of prepared meals (wiki "Item value", worked example).

    ``meal_quality`` is the meal's own quality (0-5);
    ``main_material_value`` is the main ingredient's material
    multiplier; ``ingredients`` is a list of ``{"base": int,
    "material_value": int, "quality": int}`` — one per
    ingredient kind (the wiki divides the ingredient sum by the
    NUMBER OF INGREDIENT KINDS, not by units). Per meal:
    ``floor(1 x main_mat x meal_mult) + meal_bonus`` plus
    ``floor(sum(floor(base x mat x ing_mult)) / kinds)``; the
    per-meal value times ``stack_size``. The wiki's example —
    a well-prepared stack of 11 mussel roasts from 5 finely-
    minced cow cheese (10), 3 finely-minced llama tripe (2),
    1 finely-minced llama sweetbread (2) and 2 superiorly
    minced mussels (2) — is 88☼; it is a test, not a comment.
    """
    mq = _require_int(meal_quality, "meal_quality")
    if mq < 0 or mq > 5:
        raise ValueError(f"meal_quality must be 0-5, got {mq}")
    main_mat = _require_int(main_material_value,
                            "main_material_value")
    if main_mat < 0:
        raise ValueError("main_material_value must be >= 0, got "
                         f"{main_mat}")
    ings = _require_list(ingredients, "ingredients")
    if not ings:
        raise ValueError("ingredients must not be empty")
    size = _require_int(stack_size, "stack_size")
    if size < 0:
        raise ValueError(f"stack_size must be >= 0, got {size}")
    mult, bonus = QUALITY_MULTIPLIERS[mq], QUALITY_BONUSES[mq]
    meal_part = int(1 * main_mat * mult) + bonus
    ing_sum = 0
    for raw in ings:
        ing = _require_dict(raw, "meal ingredient")
        base = _require_int(ing.get("base"), "ingredient base")
        if base < 0:
            raise ValueError(f"ingredient base must be >= 0, got {base}")
        mat = _require_int(ing.get("material_value"),
                           "ingredient material_value")
        if mat < 0:
            raise ValueError("ingredient material_value must be "
                             f">= 0, got {mat}")
        q = _require_int(ing.get("quality", 0),
                         "ingredient quality")
        if q < 0 or q > 5:
            raise ValueError("ingredient quality must be 0-5, got "
                             f"{q}")
        ing_sum += int(base * mat * QUALITY_MULTIPLIERS[q])
    per_meal = meal_part + ing_sum // len(ings)
    return per_meal * size


def estimate_value(record: Any) -> int | None:
    """Formula value of one probe record, or None if unestimable.

    Needs ``base_value`` (probe ``getItemBaseValue`` — already
    material-inclusive, VG-2 — or the :data:`BASE_VALUES` table
    by ``type``, which additionally needs ``material_value``),
    ``quality`` and ``stack_size``. A missing required input
    returns None — never a guessed number. A record whose
    ``type`` is a prepared meal (``FOOD`` with
    ``meal_ingredients``) is estimated by
    :func:`compute_meal_value` instead.
    """
    rec = _require_dict(record, "item record")
    if rec.get("decorations_incomplete"):
        return None
    stack = rec.get("stack_size")
    if stack is None:
        return None
    stack = _require_int(stack, "stack_size")
    if stack < 0:
        raise ValueError(f"stack_size must be >= 0, got {stack}")
    quality = rec.get("quality", 0)
    quality = _require_int(quality, "quality")
    artifact = rec.get("artifact", False)
    artifact = _require_bool(artifact, "artifact")
    item_type = rec.get("type")
    if item_type is not None:
        item_type = _require_str(item_type, "type")
    if rec.get("meal_ingredients") is not None:
        ings = _require_list(rec.get("meal_ingredients"),
                             "meal_ingredients")
        main_mat = rec.get("material_value")
        if main_mat is None:
            return None
        return compute_meal_value(quality, main_mat, ings, stack)
    mat = rec.get("material_value")
    if mat is not None:
        mat = _require_int(mat, "material_value")
        if mat < 0:
            raise ValueError(
                f"material_value must be >= 0, got {mat}")
    base = rec.get("base_value")
    if base is not None:
        # VG-2: a probe base_value already includes the material
        # multiplier (copper pick 44 = 22 x 2). Multiplying by
        # material_value again double-counts it. The material
        # value is not needed on this path at all.
        base = _require_int(base, "base_value")
        return compute_stack_value(
            base, 1, stack, quality, rec.get("decorations"),
            artifact=artifact, item_type=item_type)
    if item_type is not None:
        base = BASE_VALUES.get(item_type)
    if base is None or mat is None:
        return None
    return compute_stack_value(
        base, mat, stack, quality, rec.get("decorations"),
        artifact=artifact, item_type=item_type)


# -- probe records ----------------------------------------------------------

def normalise_item_record(raw: Any) -> dict[str, Any]:
    """Validate one probe record; attach the estimate + match flag.

    ``raw`` is one item of the shape ``probe_item_values.lua``
    emits: ``id`` (int), ``type`` (str, DF type name),
    ``subtype`` (int or None), ``name`` (str),
    ``material`` (str token), ``mat_type`` (int or None, the
    builtin material type), ``mat_index`` (int or None),
    ``material_value`` (int or None), ``quality`` (int 0-5),
    ``stack_size`` (int),
    ``value`` (int or None — the live ``getValue`` read),
    ``base_value`` (int or None), ``weight`` (int or None, the
    stack's weight as the probe read it),
    ``weight_source`` (str or None: ``"calculateWeight"`` /
    ``"weight_field"`` / None), ``artifact`` / ``foreign`` /
    ``on_ground`` / ``in_container`` / ``empty`` /
    ``can_trade`` (bool or None) / ``mandated`` (bool; None or
    absent means True — an unreadable mandate check refuses
    the item, it never assumes it free),
    ``container_material`` (str token or None),
    ``decorations`` (list or None — each
    ``{"material_value": int, "quality": int}``; a decoration
    with no readable material value marks the record
    ``decorations_incomplete`` and withholds the estimate),
    ``meal_ingredients`` (list or None).

    Returns the record with ``estimated_value`` (int or None)
    and ``value_match`` (True/False/None — None when the item
    cannot be estimated). The live ``value`` is REQUIRED to be
    present-or-None, never missing: a record with no ``value``
    key at all is malformed (the probe always emits the key,
    None when ``getValue`` failed). A record with
    ``value: None`` is kept — :func:`trading.build_sell_list`
    refuses it with "no live value read", it is never priced
    on the estimate. Malformed input raises TypeError /
    ValueError loudly (repo malformed-input rule).
    """
    rec = _require_dict(raw, "item record")
    if "value" not in rec:
        raise ValueError("item record is missing 'value'")
    out: dict[str, Any] = {
        "id": _require_int(rec.get("id"), "item id"),
        "type": _require_str(rec.get("type"), "item type"),
        "subtype": _optional_int(rec.get("subtype"), "item subtype"),
        "name": _require_str(rec.get("name"), "item name"),
        "material": _require_str(rec.get("material"),
                                 "item material"),
        "mat_type": _optional_int(rec.get("mat_type"),
                                  "item mat_type"),
        "mat_index": _optional_int(rec.get("mat_index"),
                                   "item mat_index"),
        "material_value": _optional_int(
            rec.get("material_value"), "item material_value"),
        "quality": _quality_or_default(rec.get("quality")),
        "stack_size": _require_int(rec.get("stack_size"),
                                   "item stack_size"),
        "value": _optional_number(rec.get("value"), "item value"),
        "base_value": _optional_int(rec.get("base_value"),
                                    "item base_value"),
        "weight": _optional_number(rec.get("weight"),
                                   "item weight"),
        "weight_source": _optional_str(rec.get("weight_source"),
                                       "item weight_source"),
        "artifact": _require_bool(rec.get("artifact", False),
                                  "item artifact"),
        "foreign": _require_bool(rec.get("foreign", False),
                                 "item foreign"),
        "on_ground": _require_bool(rec.get("on_ground", False),
                                   "item on_ground"),
        "in_container": _require_bool(
            rec.get("in_container", False), "item in_container"),
        "empty": _optional_bool(rec.get("empty"), "item empty"),
        "can_trade": _optional_bool(rec.get("can_trade"),
                                    "item can_trade"),
        "mandated": _mandated_or_default(rec.get("mandated")),
        "container_material": _optional_str(
            rec.get("container_material"), "item container_material"),
        "decorations": None,
        "meal_ingredients": None,
    }
    if out["quality"] < 0 or out["quality"] > 5:
        raise ValueError("item quality must be 0-5, got "
                         f"{out['quality']}")
    if out["stack_size"] < 0:
        raise ValueError("item stack_size must be >= 0, got "
                         f"{out['stack_size']}")
    if out["material_value"] is not None and out["material_value"] < 0:
        raise ValueError("item material_value must be >= 0, got "
                         f"{out['material_value']}")
    if out["base_value"] is not None and out["base_value"] < 0:
        raise ValueError("item base_value must be >= 0, got "
                         f"{out['base_value']}")
    if out["value"] is not None and out["value"] < 0:
        raise ValueError(f"item value must be >= 0, got {out['value']}")
    if out["weight"] is not None and out["weight"] < 0:
        raise ValueError(f"item weight must be >= 0, got {out['weight']}")
    decos = rec.get("decorations")
    if decos is not None:
        decos = _require_list(decos, "item decorations")
        kept: list[dict[str, Any]] = []
        incomplete = False
        for i, d in enumerate(decos):
            dd = _require_dict(d, f"decoration {i}")
            # A decoration whose material value could not be read
            # cannot be priced: the whole estimate is withheld
            # (None), never silently undercounted.
            if dd.get("material_value") is None:
                incomplete = True
            else:
                kept.append(_normalise_decoration(dd, i))
        out["decorations"] = kept
        out["decorations_incomplete"] = incomplete
    else:
        out["decorations"] = None
        out["decorations_incomplete"] = False
    ings = rec.get("meal_ingredients")
    if ings is not None:
        ings = _require_list(ings, "item meal_ingredients")
        out["meal_ingredients"] = [
            _normalise_ingredient(g, i) for i, g in enumerate(ings)]
    estimate = estimate_value(out)
    out["estimated_value"] = estimate
    if estimate is None or out["value"] is None:
        out["value_match"] = None
    else:
        out["value_match"] = (estimate == out["value"])
    return out


def _normalise_decoration(raw: Any, i: int) -> dict[str, Any]:
    d = _require_dict(raw, f"decoration {i}")
    gem = _require_bool(d.get("gem", False), f"decoration {i} gem")
    base = d.get("base")
    if base is None:
        base = GEM_DECORATION_BASE_VALUE if gem \
            else DECORATION_BASE_VALUE
    base = _require_int(base, f"decoration {i} base")
    if base < 0:
        raise ValueError(f"decoration {i} base must be >= 0, got {base}")
    mat = _require_int(d.get("material_value"),
                       f"decoration {i} material_value")
    if mat < 0:
        raise ValueError(f"decoration {i} material_value must be "
                         f">= 0, got {mat}")
    quality = _require_int(d.get("quality", 0),
                           f"decoration {i} quality")
    if quality < 0 or quality > 5:
        raise ValueError(f"decoration {i} quality must be 0-5, got "
                         f"{quality}")
    return {"base": base, "material_value": mat,
            "quality": quality, "gem": gem}


def _normalise_ingredient(raw: Any, i: int) -> dict[str, Any]:
    g = _require_dict(raw, f"meal ingredient {i}")
    base = _require_int(g.get("base"), f"meal ingredient {i} base")
    if base < 0:
        raise ValueError(f"meal ingredient {i} base must be >= 0, "
                         f"got {base}")
    mat = _require_int(g.get("material_value"),
                       f"meal ingredient {i} material_value")
    if mat < 0:
        raise ValueError(f"meal ingredient {i} material_value "
                         f"must be >= 0, got {mat}")
    quality = _require_int(g.get("quality", 0),
                           f"meal ingredient {i} quality")
    if quality < 0 or quality > 5:
        raise ValueError(f"meal ingredient {i} quality must be "
                         f"0-5, got {quality}")
    return {"base": base, "material_value": mat, "quality": quality}


def parse_item_values_probe(data: Any) -> list[dict[str, Any]]:
    """Parse the probe's JSON output into normalised records.

    ``data`` is the decoded JSON object the probe prints
    (``{"ok": True, "section": "item_values", "items": [...],
    ...}``) or a JSON string holding one. Returns the list of
    :func:`normalise_item_record` results, in probe order. An
    empty ``items`` list is valid (a fort with nothing in play
    is empty, not broken). ``ok: False`` or any malformed
    shape raises ValueError/TypeError loudly — a half-read
    valuation is never presented as whole. (Pattern mirrors
    ``trade_screen.parse_caravan_dump``.)
    """
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ValueError(f"item-values probe is not valid JSON: "
                             f"{exc}") from exc
    top = _require_dict(data, "item-values probe")
    if top.get("ok") is not True:
        raise ValueError("item-values probe failed: "
                         f"{top.get('error', 'ok is not true')!r}")
    if top.get("section") not in (None, PROBE_SECTION):
        raise ValueError("item-values probe has the wrong section: "
                         f"{top.get('section')!r}")
    items = _require_list(top.get("items"), "probe items")
    out = []
    for i, raw in enumerate(items):
        try:
            out.append(normalise_item_record(raw))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"probe item {i} is malformed: "
                             f"{exc}") from exc
    return out


# -- grouping into sell-list goods -------------------------------------------

def material_kind(material_token: Any) -> str:
    """Coarse material kind for the sell list's ``material`` field.

    The elf filter (``trade_screen.elf_offer_allowed``) and the
    flux refusal (``"flux" in material``) read coarse kinds
    (``"wood"``, ``"stone"``, ``"metal"``, ``"bone"``, ...),
    not matinfo tokens (``"INORGANIC:GRANITE"``). The kind is
    derived from the token's substrings, so an unknown token
    falls through to ``"stone"`` for inorganics (elf-safe and
    non-flux — the benign default) and to the raw token
    lowercased otherwise, never to a guessed banned/allowed
    verdict. Flux stone ids map to ``"flux stone"`` so the
    existing refusal fires.
    """
    token = _require_str(material_token, "material token")
    upper = token.upper()
    if "WOOD" in upper:
        return "wood"
    if "LEATHER" in upper:
        return "leather"
    if "SILK" in upper:
        return "silk"
    if "WOOL" in upper:
        return "wool"
    if "BONE" in upper:
        return "bone"
    if "SHELL" in upper:
        return "shell"
    if "HORN" in upper:
        return "horn"
    if "IVORY" in upper:
        return "ivory"
    if "HAIR" in upper:
        return "hair"
    if "CHITIN" in upper:
        return "chitin"
    if "SCALE" in upper:
        return "scales"
    if "GLASS_GREEN" in upper:
        return "green_glass"
    if "GLASS_CLEAR" in upper:
        return "clear_glass"
    if "GLASS_CRYSTAL" in upper:
        return "crystal_glass"
    if "CLAY" in upper or "EARTHENWARE" in upper:
        return "ceramic"
    if "MEAT" in upper:
        return "meat"
    if "FISH" in upper:
        return "fish"
    if "FAT" in upper or "TALLOW" in upper:
        return "tallow"
    if "EGG" in upper:
        return "eggs"
    if "HONEY" in upper:
        return "honey"
    if "WAX" in upper:
        return "wax"
    if "CHEESE" in upper:
        return "cheese"
    if "MILK" in upper:
        return "milk"
    if "PLANT" in upper:
        return "plant"
    if "INORGANIC" in upper:
        for part in upper.split(":"):
            if part in FLUX_STONE_IDS:
                return "flux stone"
            if part in METAL_IDS:
                return "metal"
        return "stone"
    return token.lower()


def category_for_type(item_type: Any) -> str:
    """Sell-list category for a DF item type name (``"other"`` default)."""
    item_type = _require_str(item_type, "item type")
    return TYPE_CATEGORIES.get(item_type, "other")


def to_sell_list_goods(records: Any, *,
                       banned_tokens: Any = None
                       ) -> list[dict[str, Any]]:
    """Group normalised per-stack records into sell-list goods.

    ``records`` is a list of :func:`normalise_item_record`
    results (or raw probe records — each is normalised here).
    Stacks group by (name, type, material token, quality,
    artifact): same good, different quality, is a different
    good, because quality changes value. Each good is the
    shape :func:`trading.build_sell_list` consumes: ``name``,
    ``category``, ``material`` (coarse kind — see
    :func:`material_kind`), ``value`` (sum of the live stack
    values, or None when any stack in the group has no live
    value — the group is then refused, never priced on the
    estimate), ``weight`` (sum of the stack weights, or None
    when any stack lacks one), ``count`` (total units),
    plus the refusal flags ``build_sell_list`` /
    ``trade_screen.sellable`` read: ``artifact`` (any stack),
    ``mandated`` (any stack under a mandate),
    ``type`` (DF item type — ``build_sell_list``'s essential
    guard reads it, VG-6), ``last_tool`` / ``last_seeds``
    (False — the essential/reserve guards in
    ``build_sell_list`` compute from totals instead),
    ``stolen`` (False
    — same), ``contains_banned`` (True when the good or its
    container holds a banned token; needs ``banned_tokens``,
    else False), ``container_material`` (coarse kind of the
    holding container, or None), ``is_container`` / ``empty``
    (containers sell only when empty), ``renewable`` (False —
    the planner decides), and ``can_trade`` (passed through:
    a False here means DFHack itself says the item cannot be
    traded — the coordinator must filter such goods before
    ``build_sell_list`` until ``sellable`` reads it; see
    docs/integrations/INTEGRATION.md).

    The ``value``/``weight`` contract: both are GROUP TOTALS
    (the density ``build_sell_list`` computes is total value /
    total weight), and ``count`` is total units. A good with
    ``value`` None or ``weight`` None is still emitted — the
    sell list refuses it with its reason instead of silently
    dropping it.
    """
    recs = _require_list(records, "valued records")
    if banned_tokens is not None:
        banned_tokens = frozenset(
            _require_str(t, "banned token") for t in banned_tokens)
    groups: dict[tuple, dict[str, Any]] = {}
    order: list[tuple] = []
    for i, raw in enumerate(recs):
        try:
            rec = normalise_item_record(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"valued record {i} is malformed: "
                             f"{exc}") from exc
        key = (rec["name"], rec["type"], rec["material"],
               rec["quality"], rec["artifact"])
        group = groups.get(key)
        if group is None:
            group = {
                "name": rec["name"],
                "type": rec["type"],
                "category": category_for_type(rec["type"]),
                "material": material_kind(rec["material"]),
                "material_token": rec["material"],
                "value": 0, "value_missing": False,
                "weight": 0, "weight_missing": False,
                "count": 0,
                "artifact": rec["artifact"],
                "mandated": rec["mandated"],
                "last_tool": False, "last_seeds": False,
                "stolen": False, "contains_banned": False,
                "container_material": None,
                "is_container": rec["type"] in CONTAINER_TYPES,
                "empty": rec["empty"],
                "renewable": False,
                "can_trade": True,
                "_container_tokens": set(),
                "_stacks": 0,
            }
            groups[key] = group
            order.append(key)
        if rec["value"] is None:
            group["value_missing"] = True
        else:
            group["value"] += rec["value"]
        if rec["weight"] is None:
            group["weight_missing"] = True
        elif rec["weight"] == 0:
            # VG-4: the weight field is whole DF weight units;
            # light goods (gloves, thread, seeds...) read 0,
            # i.e. true stack weight is under 1 unit. Count 1
            # per such stack: an upper-bound weight, so the
            # density build_sell_list derives is a lower bound,
            # never an overstatement — and the good is no
            # longer refused outright (114 live goods were).
            group["weight"] += 1
        else:
            group["weight"] += rec["weight"]
        group["count"] += rec["stack_size"]
        group["_stacks"] += 1
        group["artifact"] = group["artifact"] or rec["artifact"]
        group["mandated"] = group["mandated"] or rec["mandated"]
        if rec["can_trade"] is False:
            group["can_trade"] = False
        if rec["container_material"] is not None:
            group["_container_tokens"].add(rec["container_material"])
        if banned_tokens is not None:
            if material_kind(rec["material"]) in banned_tokens:
                group["contains_banned"] = True
            for tok in group["_container_tokens"]:
                if material_kind(tok) in banned_tokens:
                    group["contains_banned"] = True
        if group["is_container"] and rec["empty"] is not True:
            # Fail closed: an unreadable emptiness is not empty.
            group["empty"] = False
    goods = []
    for key in order:
        group = groups[key]
        container_kind = None
        if group["_container_tokens"]:
            container_kind = material_kind(
                sorted(group["_container_tokens"])[0])
        goods.append({
            "name": group["name"],
            "type": group["type"],
            "category": group["category"],
            "material": group["material"],
            "value": None if group["value_missing"]
                     else group["value"],
            "weight": None if group["weight_missing"]
                      else group["weight"],
            "count": group["count"],
            "artifact": group["artifact"],
            "mandated": group["mandated"],
            "last_tool": group["last_tool"],
            "last_seeds": group["last_seeds"],
            "stolen": group["stolen"],
            "contains_banned": group["contains_banned"],
            "container_material": container_kind,
            "is_container": group["is_container"],
            "empty": group["empty"],
            "renewable": group["renewable"],
            "can_trade": group["can_trade"],
        })
    return goods
