"""Material requirements for jobs and builds — used by the
actions (fail fast), the snapshot (shortage flags) and the
suggestion (name the gathering fix instead of the blocked
action). Two tables: JOB_MATERIALS is AND over rows (a brew
needs a plant AND a barrel); JOB_MATERIAL_ALTERNATIVES is OR
over sets (a craft needs stone OR wood) and check_job consults
it first. WORKSHOP_MATERIALS is OR over alternatives the same
way (a still builds from stone OR wood).

Every quantity here is verified against the live game, never guessed:

* ``df.reaction.find`` (449 reactions, probed live 2026-11-27): every
  MAKE WOODEN * job (bed/table/chair/door/barrel/bucket/bin/chest/
  cabinet) takes exactly 1 WOOD (log). The reaction lists a second
  NONE "tool" reagent — it consumes no stock item (there is no item
  of type NONE), so the check is 1 log. BREW_DRINK_FROM_PLANT (index
  44): 1 PLANT with DRINK_MAT + 1 EMPTY barrel/pot -> 5 DRINK +
  1 SEEDS. BREW_DRINK_FROM_PLANT_GROWTH (45) is the same shape with
  PLANT_GROWTH. Cross-checked against the game raws
  (raw/objects/reaction_other.txt:265-294).
* Cook (PrepareMeal, job_type 115, no reaction): live 2026-12-04
  (scratch fort, six manager-order meals) — one meal needs 1
  cookable food stack, not the wiki recipe's 2 distinct stacks;
  the manager-order job carries one placeholder item and takes
  one stack. The fail-fast floor is 1 cookable stack per meal
  (``cookable_stacks`` in the stocks section — NOT
  ``raw_food_stacks``, which counts process-only/rotten plants
  a meal cannot take, and NOT ``food_stacks``, which counts
  prepared meals too; live Zokunthob 2026-12-12).
* Workshops: WORKSHOP_CATALOG in actions.py (materials list) — a
  build needs 1 accessible unit of one of its materials (the build
  action already probes this live via probe_material.lua).
* Empty barrels: stocks.lua counts them (BARREL items with no
  contained items, trader-held excluded). Total barrels is NOT the
  check for brewing — the fort had 15 barrels with only 3 empty
  (2026-11-27), so a brew x5 against the total would queue 2 jobs
  that can never run.
* Brewable stacks: stocks.lua counts them (brewable PLANT items in
  play — one brew job consumes one whole plant STACK, DF wiki
  Still page, 2026-12-03). The brewable UNIT count is NOT the
  check for brewing either: one stack can hold many units, so
  units overstate the brews the plants support. A brew needs 1
  brewable plant stack + 1 empty barrel.

Stock keys resolve against the stocks section dict. ``brewable_plants``
is computed from ``by_material`` by the same rule as the assembler's
and the planner's ``_brewable_plants`` (PLANT items whose material
has a DRINK product); the rule is duplicated here so this module
stays importable without the assembler. ``brewable_stacks`` is a
plain stocks-section key (stocks.lua counts it); it has no
by_material fallback — a stack count cannot be derived from a
unit total, so an old collect without the key reads as unknown,
never as a guess.
"""

from __future__ import annotations

from typing import Any, Optional

# ----------------------------------------------------------------------
# Requirement table
# ----------------------------------------------------------------------
#
# One entry per JOB_SPECS job: the materials the game consumes per
# copy of the job. ``stock`` is a key of the stocks section (or the
# computed ``brewable_plants`` / ``empty_barrels`` keys). ``gather``
# is the exact fix when the fort is short — the action that gets the
# material, in the form the model can run. ``{carpenter}`` in a gather
# string is replaced with the carpenter's building id (``#7``) when
# the buildings list is available, else the words "the carpenter".

#: 1 wood (log) — every carpenter item job (verified live).
_WOOD_1 = {
    "stock": "wood_units",
    "per_job": 1,
    "label": "1 wood (log)",
    "gather": "chop trees first (designate_chop — needs a dwarf "
              "with the CUTWOOD labor)",
}

#: 1 thread — one weave job (verified live 2026-12-04: a
#: WeaveCloth job with a THREAD job_item of quantity 15000
#: consumed 1 thread unit and produced 1 cloth).
_THREAD_1 = {
    "stock": "thread_units",
    "per_job": 1,
    "label": "1 thread",
    "gather": "process fiber plants at the farmer's workshop "
              "(process_plants), shear sheep, or collect webs — "
              "thread in the caverns does not count: it must be "
              "in the fort for a weaver to reach it",
}

#: 1 cloth — one garment at the clothier's (verified live
#: 2026-12-04: a MakeShoes job with a CLOTH job_item of
#: quantity 1 consumed 1 cloth and produced a pair of shoes;
#: a MakeArmor job the same way produced 1 armor piece).
_CLOTH_1 = {
    "stock": "cloth_units",
    "per_job": 1,
    "label": "1 cloth",
    "gather": "weave thread into cloth first (weave_cloth at "
              "the loom — 1 thread per cloth)",
}

#: 1 brewable plant — one brew job (verified live).
_PLANT_1 = {
    "stock": "brewable_plants",
    "per_job": 1,
    "label": "1 brewable plant",
    "gather": "gather plants first (designate_gather on a "
              "shrub-rich box — needs a dwarf with the HERBALIST "
              "labor)",
}

#: 1 brewable plant STACK — one brew job (verified live, DF wiki
#: Still page: "A single stack of plants will be brewed for each
#: task"). The unit row above is NOT the binding check: a stack
#: of 50 plump helmets is 50 units but 1 brew. The fix is the
#: same gather as the unit row — more plants means more stacks
#: only when they arrive as separate stacks, which gathered
#: shrubs do.
_STACK_1 = {
    "stock": "brewable_stacks",
    "per_job": 1,
    "label": "1 brewable plant stack",
    "gather": "gather plants first (designate_gather on a "
              "shrub-rich box — needs a dwarf with the HERBALIST "
              "labor)",
}

#: 1 empty barrel — one brew job (verified live). The fix names the
#: carpenter explicitly: a barrel is made there, 1 wood each.
_BARREL_1 = {
    "stock": "empty_barrels",
    "per_job": 1,
    "label": "1 empty barrel",
    "gather": "queue make_barrel at {carpenter} "
              "(queue_job job=make_barrel — 1 wood each)",
}

#: 1 raw food stack — one meal (live 2026-12-04, scratch fort:
#: six manager-order meals, one raw stack each — the wiki
#: easy-meal recipe's "2 distinct food stacks" does not describe
#: what the game accepts: the manager-order job carries one
#: placeholder item and takes one stack). The stock key is
#: raw_food_stacks, NOT food_stacks: food_stacks counts
#: prepared meals too (stocks.lua sums FOOD in), so a fort
#: sitting on 6 meals and 1 raw stack would read as 7 cookable
#: and over-order — the second meal would have no raw stack.
#: raw_food_stacks is stocks.lua's food_stacks sum minus FOOD
#: (prepared meals) — the raw MEAT/FISH/PLANT/CHEESE/EGG stacks
#: on hand.
_RAW_FOOD_STACKS_1 = {
    # Cookable, not raw: raw_food_stacks counts process-only and
    # rotten plants a meal cannot take (live Zokunthob
    # 1051-11-20: raw 1 = RYE, cook cancelled daily with "Needs
    # unrotten cookable solid item" while the opportunity line
    # invited the cook). stock_count falls back cookable ->
    # raw -> food for collects predating cookable_stacks.
    "stock": "cookable_stacks",
    "per_job": 1,
    "label": "1 cookable food stack",
    "gather": "gather edible plants (designate_gather), fish, "
              "or hunt — a meal needs 1 cookable food stack",
}

#: 1 stone (boulder) — one memorial slab at the mason's (LP-13).
_STONE_1 = {
    "stock": "stone_units",
    "per_job": 1,
    "label": "1 stone",
    "gather": "dig for stone first (the deep-stone dig — stone "
              "comes from below the surface)",
}

#: 1 slab in stock — one engraving at the mason's (LP-13). "SLAB"
#: is NOT a stocks-section key (slabs live in items_by_type), so
#: stock_count returns None and the check skips it as unknown —
#: the engrave step is gated on items_by_type SLAB > 0 by the
#: planner instead. The row still documents the need, and the
#: drift test requires the two material tables to agree on it.
_SLAB_1 = {
    "stock": "SLAB",
    "per_job": 1,
    "label": "1 slab in stock",
    "gather": "make a slab first (queue make_slab at the mason's "
              "— 1 stone each)",
}

#: 1 ore boulder — one smelt at the smelter. The ore is
#: token-specific (GALENA, NATIVE_GOLD, ...), so no single
#: stocks headline can count it: "ore_boulders" is NOT a
#: stocks-section key, and stock_count returns None for it, so
#: the generic check skips this row as unknown (the SLAB
#: precedent above) and checks the fuel exactly. The per-token
#: ore check lives in the smelt task (industries.ore_on_hand),
#: not here — and the direct queue_job path is disproved anyway,
#: so this row documents the need for the drift test and the
#: catalog, never gates a real queue.
_ORE_BOULDER_1 = {
    "stock": "ore_boulders",
    "per_job": 1,
    "label": "1 ore boulder",
    "gather": "mine ore (a BOULDER row for the named ore in "
              "stocks) — the smelt names its ore, never a bare "
              "smelt",
}

#: 1 metal bar — one weapon at the forge. The bar is
#: metal-specific (GOLD, IRON, ...), so no single stocks headline
#: can count it: "metal_bars" is NOT a stocks-section key, and
#: stock_count returns None for it, so the generic check skips
#: this row as unknown (the _ORE_BOULDER_1 precedent) and checks
#: the fuel exactly. The per-metal bar check lives in the
#: make_weapon task (daemon._bar_units), not here — and the
#: direct queue_job path is unproven anyway, so this row
#: documents the need for the drift test and the catalog, never
#: gates a real queue.
_BAR_METAL_1 = {
    "stock": "metal_bars",
    "per_job": 1,
    "label": "1 metal bar",
    "gather": "smelt ore (a BAR row for the named metal in "
              "stocks) — the forge names its metal, never a bare "
              "forge",
}

#: 1 fuel bar (charcoal or coke) — one smelt at the smelter.
_FUEL_1 = {
    "stock": "fuel_units",
    "per_job": 1,
    "label": "1 fuel",
    "gather": "make charcoal at the wood furnace first "
              "(1 wood each)",
}

#: The brew rows are stacks-first: a brew consumes one whole
#: plant STACK, so the stacks are the binding number and the
#: shortage the model reads first must be the stacks one — the
#: units row first made the model read "have 11 plants" and ask
#: for 6 brews against 9 stacks (scratch decision 15, tick
#: 14966: "need 12 in total (1 brewable plant each), have 11"
#: led, "have 9 [stacks]" followed). The catalog constraint
#: string follows this order too.
JOB_MATERIALS: dict[str, list[dict[str, Any]]] = {
    "brew": [_STACK_1, _PLANT_1, _BARREL_1],
    # brew_fruit brews PLANT_GROWTH, whose drink stock is not split
    # out in the stocks section (by_material has no PLANT_GROWTH
    # entries) — the plant check below is the conservative proxy:
    # it uses the brewable-plant count, which never overstates the
    # fruit stock, so a pass here is honest and a fail names the
    # real fix (gather). The barrel check is exact. The stacks
    # row rides along as the same proxy (PLANT stacks stand in
    # for fruit stacks, exactly as plant units stand in for
    # fruit units).
    "brew_fruit": [_STACK_1, _PLANT_1, _BARREL_1],
    "cook": [_RAW_FOOD_STACKS_1],
    # Smelt (live 2026-12-04, job #1271): 1 native-gold boulder
    # + 1 charcoal -> 4 gold bars. One boulder + one fuel per
    # smelt; the ore row is token-specific (see _ORE_BOULDER_1).
    "smelt_ore": [_ORE_BOULDER_1, _FUEL_1],
    # MakeWeapon (live 2026-12-04, job #266): 1 gold bar + 1
    # charcoal -> 1 gold short sword. One bar + one fuel per
    # weapon; the bar row is metal-specific (see _BAR_METAL_1).
    "make_weapon": [_BAR_METAL_1, _FUEL_1],
    "make_bed": [_WOOD_1],
    "make_table": [_WOOD_1],
    "make_chair": [_WOOD_1],
    "make_door": [_WOOD_1],
    "make_barrel": [_WOOD_1],
    "make_bucket": [_WOOD_1],
    "make_bin": [_WOOD_1],
    "make_chest": [_WOOD_1],
    "make_cabinet": [_WOOD_1],
    # LP-13: memorial slabs at the mason's.
    "make_slab": [_STONE_1],
    "engrave_slab": [_SLAB_1],
    # G1/VG-37: stone coffin 1 stone at the mason, wood
    # casket 1 wood at the carpenter — two specs, because the
    # workshop decides the material (manager orders for
    # ConstructCoffin complete vacuously, live 2026-12-12).
    "make_coffin": [_STONE_1],
    "make_casket": [_WOOD_1],
    # Stone door at the mason (seal-limits): 1 stone.
    "make_stone_door": [_STONE_1],
    # R2-16: wooden cage, 1 wood at the carpenter (live 2026-12-12).
    "make_cage": [_WOOD_1],
    # LP-26: a stone craft at the craftsdwarf's workshop — 1
    # stone, same shape as a slab. The craft can ALSO be wood
    # (the UI's "Make wood crafts" shares job_type MakeCrafts;
    # DF wiki Workshop page: the craftsdwarf's workshop's
    # "Materials Used" are Rock, Wood, Bone, Shell, Silk, Plant
    # fiber) — the OR lives in JOB_MATERIAL_ALTERNATIVES below,
    # which check_job consults first, because check_requirements
    # is AND over rows and a stone-or-wood row cannot be
    # expressed in this table. This row stays the primary
    # (stone) material so the drift test in
    # tests/test_suspended_job.py keeps a single row to agree
    # on; the planner's queue gate (stone >= 1 or wood >= 1)
    # and the fail-fast agree through the alternatives table.
    # Whether a bare MakeCrafts job lets the dwarf choose wood
    # is UNVERIFIED live (the #1 check, INTEGRATION-LP26.md) —
    # the widening makes it testable with wood on hand instead
    # of blocked on stone.
    "make_craft": [_STONE_1],
    # LEVER-1 wiring: a lever pull needs no items — the dwarf
    # walks over and pulls. The empty list keeps queue_job's
    # material fail-fast a pass (and the drift test requires
    # every JOB_SPECS key to have a materials entry).
    "pull_lever": [],
    # Clothing (R2-19): one thread per weave, one cloth per
    # garment. The 10-thread / 5-cloth healthcare reserves are
    # NOT in these rows — the planner's weaveable/makeable
    # counts hold them back before a job is ever decided, and
    # the fail-fast counts only the raw need. A fort whose
    # thread sits in the caverns (the clean base's 270 silk at
    # z=125) passes this check and still cancels with "Needs 1
    # unused thread": stocks cannot see reachability, and the
    # cancel names the real fix (get thread into the fort).
    "weave_cloth": [_THREAD_1],
    "make_shoes": [_CLOTH_1],
    "make_shirt": [_CLOTH_1],
    "make_trousers": [_CLOTH_1],
    "make_gloves": [_CLOTH_1],
    "make_helm": [_CLOTH_1],
    # Milling furniture (2026-12-04, this track, live): one
    # wood log per job at the carpenter's / mechanic's.
    "construct_quern": [_WOOD_1],
    "construct_millstone": [_WOOD_1],
    "construct_mechanisms": [_WOOD_1],
    # R2-12 wells: blocks from 1 stone at the mason; a chain
    # from 1 metal bar + fuel at the forge (bar row is the
    # token-specific unknown, _BAR_METAL_1 precedent;
    # manager-order only, actions.JOB_SPECS make_chain).
    "construct_blocks": [_STONE_1],
    "construct_blocks_wood": [_WOOD_1],
    "make_chain": [_BAR_METAL_1, _FUEL_1],
    # RR4-2 metal cage: 3 bars of the named metal + 1 fuel at
    # the forge (manager-order only, make_metal_cage). The bar
    # row is the token-specific unknown (_BAR_METAL_1 shape,
    # per_job 3); the planner's per-metal check
    # (industries.metal_bars_on_hand) is the real gate.
    "make_metal_cage": [dict(_BAR_METAL_1, per_job=3,
                             label="3 metal bars"), _FUEL_1],
    # R2-12 pumps: pipe section + corkscrew, 1 wood each at
    # the carpenter (actions.JOB_SPECS).
    "make_pipe_section": [_WOOD_1],
    "make_corkscrew": [_WOOD_1],
    # R2-20 industries: one wood log per job at the wood furnace.
    "make_charcoal": [_WOOD_1],
    "make_ash": [_WOOD_1],
    # R2-21 animal handling: no stock material is consumed
    # (milk needs a bucket the dwarf fetches and returns; the
    # game cancels naming it when none is free — stocks has no
    # bucket key to fail fast on).
    "milk_creature": [],
    # MakeCheese is a manager order, not a queue_job (the
    # direct job cancels live) — no materials row, like
    # MakePotashFromLye.
    "shear_creature": [],
    "slaughter_animal": [],
    # R2-21 remainder: nest box from 1 wood at the
    # craftsdwarf's; gelding consumes nothing; potash from
    # 1 ash bar (ash_units is the stocks headline).
    "make_nest_box": [_WOOD_1],
    "geld_animal": [],
    "make_potash_from_ash": [{
        "stock": "ash_units", "per_job": 1,
        "label": "1 ash bar",
        "gather": "make ash first (queue_job make_ash at a "
                  "wood furnace — 1 wood each)",
    }],
    # R2-21 remainder3 lye chain: make_lye eats 1 ash bar
    # and fills 1 empty bucket (bucket_units is the empty-
    # bucket headline). Potash from lye is a manager order,
    # not a queue_job (direct job disproved live), so it
    # has no materials row.
    "make_lye": [{
        "stock": "ash_units", "per_job": 1,
        "label": "1 ash bar",
        "gather": "make ash first (queue_job make_ash at a "
                  "wood furnace — 1 wood each)",
    }, {
        "stock": "bucket_units", "per_job": 1,
        "label": "1 empty bucket",
        "gather": "make a bucket first (queue_job "
                  "make_bucket at a carpenter's — 1 wood)",
    }],
    # Fishery (fishery-route): consumes a raw fish, which has no
    # stocks-section key (it lives in items_by_type FISH_RAW);
    # the planner only queues it with raw fish in stock and the
    # game cancels naming the fish when none is free.
    "prepare_raw_fish": [],
}

#: Jobs whose material is an either/or, one alternative set per
#: inner list: the job is covered when ANY set is fully covered
#: (same any-of shape as WORKSHOP_MATERIALS below — the build
#: needs 1 accessible unit of any one alternative). check_job
#: consults this table FIRST; a job listed here never falls
#: through to the AND check in JOB_MATERIALS (whose row for
#: that job stays the primary material, for the drift test).
#: The only entry is LP-26 make_craft: a craft is 1 stone OR
#: 1 wood (DF wiki Workshop page, craftsdwarf's "Materials
#: Used"). The bare MakeCrafts job names no material — whether
#: the dwarf chooses the wood when stone is 0 is UNVERIFIED
#: live; the alternatives table is what makes the question
#: testable instead of refused at the fail-fast.
JOB_MATERIAL_ALTERNATIVES: dict[str, list[list[dict[str, Any]]]] = {
    "make_craft": [[_STONE_1], [_WOOD_1]],
}

#: Workshop build materials, by WORKSHOP_CATALOG kind. Each entry is
#: a list of ALTERNATIVES: the build needs 1 accessible unit of any
#: one of them (the build action probes them in order). The labels
#: are what the snapshot and the catalog print.
WORKSHOP_MATERIALS: dict[str, list[dict[str, Any]]] = {
    "carpenter": [_WOOD_1],
    "mason": [{
        "stock": "stone_units",
        "per_job": 1,
        "label": "1 stone (boulder)",
        "gather": "dig stone first (designate_dig — needs a dwarf "
                  "with the MINER labor and a pick)",
    }],
    "still": [
        {
            "stock": "stone_units",
            "per_job": 1,
            "label": "1 stone (boulder)",
            "gather": "dig stone first (designate_dig — needs a "
                      "dwarf with the MINER labor and a pick)",
        },
        _WOOD_1,
    ],
    # LP-26: a kitchen builds from stone OR wood (DF wiki 23a
    # Kitchen infobox: construction "Materials: 1 of Block
    # Stone Wood"; the still, the same class of food workshop,
    # was proven wood-buildable live 2026-11-26). Stone-only
    # here was an unexamined default — with stone 0 it made the
    # cooked-meal lever unbuildable on a fort holding 85 wood.
    # The wood build itself is UNVERIFIED live for the kitchen
    # specifically (the live-proof bar names it); the catalog
    # entry (actions.WORKSHOP_CATALOG) changes with this one.
    "kitchen": [{
        "stock": "stone_units",
        "per_job": 1,
        "label": "1 stone (boulder)",
        "gather": "dig stone first (designate_dig — needs a dwarf "
                  "with the MINER labor and a pick)",
    }, _WOOD_1],
    # LP-26: craftsdwarf's workshop — stone or wood, same shape
    # as the still (either alternative covers the build).
    "craftsdwarf": [
        {
            "stock": "stone_units",
            "per_job": 1,
            "label": "1 stone (boulder)",
            "gather": "dig stone first (designate_dig — needs a "
                      "dwarf with the MINER labor and a pick)",
        },
        _WOOD_1,
    ],
    # R2-17 mood workshops (WORKSHOP_CATALOG kinds): stone first,
    # wood second, except the magma forge and the forge (stone
    # only — magma-safe / fire-safe rule, R2-20).
    # The craftsdwarf entry above (LP-26) already covers that kind.
    "jeweler": [_STONE_1, _WOOD_1],
    # R2-20 fire-safe rule (live 2026-12-04): the forge is a
    # Workshop but still needs fire-safe material (wiki Fire-safe:
    # "all conventional furnaces and the metalsmith's forge"), so
    # no WOOD alternative — stone only. Same for every furnace.
    "forge": [_STONE_1],
    "magmaforge": [_STONE_1],
    "loom": [_STONE_1, _WOOD_1],
    "glassfurnace": [_STONE_1],
    # R2-20 industries: smelter + kiln — fire-safe stone only
    # (see actions.WORKSHOP_CATALOG).
    "smelter": [_STONE_1],
    "kiln": [_STONE_1],
    # R2-20 industries: ashery builds from BLOCKS, not logs or
    # boulders (design track, live: "Needs oaken blocks").
    "ashery": [{
        "stock": "blocks_units",
        "per_job": 1,
        "label": "1 block",
        "gather": "make blocks at the mason's first "
                  "(construct_blocks — 1 boulder makes 4 blocks)",
    }],
    # R2-20 industries: the wood furnace builds from 1 unit of
    # fire-safe material (stone — see actions.WORKSHOP_CATALOG).
    "woodfurnace": [_STONE_1],
    "butcher": [_STONE_1, _WOOD_1],
    "tanner": [_STONE_1, _WOOD_1],
    "bowyer": [_STONE_1, _WOOD_1],
    "mechanic": [_STONE_1, _WOOD_1],
    "clothier": [_STONE_1, _WOOD_1],
    # R2-19 clothing chain (WORKSHOP_CATALOG kinds): stone
    # first, wood second, same shape as loom/clothier/tanner.
    "leatherworks": [_STONE_1, _WOOD_1],
    "dyer": [_STONE_1, _WOOD_1],
    "farmers": [_STONE_1, _WOOD_1],
    # Quern/millstone (2026-12-04, this track, live on the
    # scratch fort): the build consumes a FURNITURE item, not
    # raw stone/wood — the old rows were wrong and the game
    # cancelled both builds ("Needs pecan wood quern",
    # "Needs mechanisms"). A quern workshop needs 1 quern
    # item; a millstone workshop needs 1 millstone item AND
    # 1 mechanism in stock (the mechanism is a second job item
    # the game takes itself). The gather text names the job
    # that makes the item at the carpenter's / mechanic's.
    "quern": [{
        "stock": "quern_units",
        "per_job": 1,
        "label": "1 quern",
        "gather": "make one at the carpenter's first "
                  "(construct_quern — 1 wood)",
    }],
    "millstone": [{
        "stock": "millstone_units",
        "per_job": 1,
        "label": "1 millstone",
        "gather": "make one at the carpenter's first "
                  "(construct_millstone — 1 wood); also needs "
                  "1 mechanism in stock (construct_mechanisms "
                  "at the mechanic's — 1 wood)",
    }],
}


# ----------------------------------------------------------------------
# Stock counts
# ----------------------------------------------------------------------

def is_brewable_entry(entry: dict[str, Any]) -> bool:
    """True when one by_material entry counts as a brewable plant.

    stocks.lua marks PLANT entries with ``brewable`` (true iff the
    plant raw defines a DRINK material). Entries from an older
    collect carry no flag: fall back to the item type, counting
    PLANT items. The fallback overcounts non-brewable plants
    (dimple cup, quarry bush) — it is best-effort for old data
    only; the flag is the exact rule. Brewed drink is NEVER
    counted: a DRINK entry's material token ends :DRINK, which is
    what the old rule matched — it returned the fort's drink
    count, not its plants (2026-11-27, external review C3).
    """
    if not isinstance(entry, dict):
        return False
    flag = entry.get("brewable")
    if flag is not None:
        return flag is True
    return entry.get("type") == "PLANT"


def brewable_plants(stocks: dict[str, Any],
                    include_excluded: bool = False) -> int:
    """Brewable plant units in stock: PLANT items whose plant has
    a DRINK product. The planner's and the assembler's
    ``_brewable_plants`` both delegate here, so the rule lives in
    exactly one place (the old rule was copied in three modules
    and all three were wrong together). Rotten/forbidden plants
    never count: stocks.lua excludes them from the by_material
    units (2026-12-05) — the game cancels their brew with
    "Needs unrotten DRINK_MAT-producing plants".
    """
    # Kitchen brew-excluded species never count either
    # (2026-12-12): stocks.lua flags them brew_excluded; the
    # game cancels their brew with the same "Needs unrotten
    # DRINK_MAT-producing plants" (live Zokunthob: the only
    # brewable stack was brew-forbidden RYE, counted as "1 more
    # brews possible"). include_excluded is for the Kitchen
    # section's in-stock annotation, which must still see the
    # excluded units it names.
    total = 0
    for e in stocks.get("by_material") or []:
        if is_brewable_entry(e) and (
                include_excluded
                or not (isinstance(e, dict)
                        and e.get("brew_excluded") is True)):
            units = e.get("units") if isinstance(e, dict) else None
            if isinstance(units, int) \
                    and not isinstance(units, bool):
                total += units
    return total


def brewable_plant_units(
        stocks: dict[str, Any],
        include_excluded: bool = False) -> dict[str, int]:
    """Brewable plant units in stock, per plant raw id.

    The per-species split of :func:`brewable_plants` — the
    Kitchen section annotates each exclusion name with its
    in-stock units from here, so a name whose stock is gone
    reads "(0u — none in stock)" instead of looking live
    (live scratch fort, 2026-12-07: the Kitchen list kept
    naming MUSHROOM_HELMET_PLUMP after all 12u were forbidden,
    and exclusion rows outlive the stock that justified them).
    Same population as :func:`brewable_plants` (same
    is_brewable_entry rule, same rotten/forbidden exclusion),
    so the per-species figures sum to the total on well-formed
    input. A malformed entry is skipped, never a raise; a
    non-int units value (or a bool) counts as 0 for that entry. The raw id is
    the middle token of ``PLANT:<RAW>:...`` — the same id
    set_kitchen_exclusion takes.
    """
    out: dict[str, int] = {}
    if not isinstance(stocks, dict):
        return out
    for e in stocks.get("by_material") or []:
        if not isinstance(e, dict):
            continue
        if not is_brewable_entry(e):
            continue
        if not include_excluded \
                and e.get("brew_excluded") is True:
            continue
        parts = str(e.get("material") or "").split(":")
        if len(parts) != 3 or parts[0] != "PLANT":
            continue
        units = e.get("units")
        if isinstance(units, int) and not isinstance(units, bool):
            out[parts[1]] = out.get(parts[1], 0) + units
    return out


def edible_brewable_plant_units(
        stocks: dict[str, Any]) -> dict[str, int]:
    """Brewable plant units per species that are also FOOD.

    The kitchen K2 rule (forbid brewing to protect the food
    stock) must only ban species a dwarf can actually eat:
    RYE/QUINOA/millets are brewable but their structural
    material is inedible, so banning their brew protects no
    food and only kills the drink supply (live Zokunthob
    1051-11: K2 brew-forbade RYE + WEED_RAT at food-critical;
    the remaining brewable stack was RYE, every later brew
    cancelled). stocks.lua flags PLANT entries ``edible``
    (a stack in ANY_EDIBLE_RAW). An entry with no flag (old
    collect) reads as edible — the pre-flag behaviour — so
    only an explicit ``edible: False`` removes a species.
    Brew-excluded units are included: K2 decides what to ban,
    it must see the stock before the ban."""
    out: dict[str, int] = {}
    if not isinstance(stocks, dict):
        return out
    for e in stocks.get("by_material") or []:
        if not isinstance(e, dict) or not is_brewable_entry(e):
            continue
        if e.get("edible") is False:
            continue
        parts = str(e.get("material") or "").split(":")
        if len(parts) != 3 or parts[0] != "PLANT":
            continue
        units = e.get("units")
        if isinstance(units, int) and not isinstance(units, bool):
            out[parts[1]] = out.get(parts[1], 0) + units
    return out


def brewable_plant_stacks(stocks: dict[str, Any]) -> Optional[int]:
    """Brewable plant STACKS in stock — the brews the plants
    support (one brew job consumes one whole stack, DF wiki Still
    page, 2026-12-03). A plain stocks-section key, counted by
    stocks.lua; no by_material fallback exists (a stack count
    cannot be derived from a unit total), so an old collect
    without the key returns None (unknown, never zero — a failed
    collect must not invent a shortage). A malformed value
    degrades the same way. Bools are never ints here. Rotten/
    forbidden stacks never count (2026-12-05): stocks.lua
    reports them separately as ``brewable_rotten_stacks`` /
    ``brewable_forbidden_stacks``.
    """
    if not isinstance(stocks, dict):
        return None
    value = stocks.get("brewable_stacks")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def stock_count(stocks: dict[str, Any], key: str) -> Optional[int]:
    """Units on hand for a requirement's ``stock`` key, or None when
    the stocks section does not carry it (missing section means
    "unknown", never zero — a failed collect must not invent a
    shortage)."""
    if not isinstance(stocks, dict):
        return None
    from .thread_reach import REACH_KEYS, reachable_stock
    if key in REACH_KEYS:
        # Usable stock is REACHABLE stock when the probe has
        # run (RR3-1 textiles, RR4-4 wood/stone/blocks/
        # boulder/rough-gem/corpse): a precondition gated on
        # the headline queues a job that cancels when the
        # stock sits in the caverns. Unknown reach falls back
        # to the headline (transient — probe runs every tick).
        return reachable_stock(stocks, key)
    if key == "brewable_plants":
        return brewable_plants(stocks)
    if key == "brewable_stacks":
        return brewable_plant_stacks(stocks)
    if key == "empty_barrels":
        # stocks.lua counts these since 2026-11-27; an older collect
        # has no key — fall back to total barrels so the check still
        # runs (a barrel count of 0 is exact either way).
        if "empty_barrels" in stocks:
            return stocks.get("empty_barrels")
        return stocks.get("barrels")
    if key == "cookable_stacks":
        # stocks.lua counts these since 2026-12-12 (edible-raw
        # stacks minus cook-excluded species, plus unrotten
        # meat/fish/cheese/egg). Older collects fall back to
        # raw_food_stacks, then food_stacks — each step
        # over-approves, but an old collect cannot do better.
        for fallback in ("cookable_stacks", "raw_food_stacks",
                         "food_stacks"):
            val = stocks.get(fallback)
            if isinstance(val, int) \
                    and not isinstance(val, bool):
                return val
        return None
    if key == "raw_food_stacks":
        # stocks.lua counts these since 2026-12-04; an older collect
        # has no key — fall back to food_stacks (the old number: it
        # counts prepared meals too, so it over-approves on a
        # meal-rich fort, but an old collect cannot do better).
        val = stocks.get("raw_food_stacks")
        if isinstance(val, int) and not isinstance(val, bool):
            return val
        val = stocks.get("food_stacks")
        return val if isinstance(val, int) \
            and not isinstance(val, bool) else None
    val = stocks.get(key)
    return val if isinstance(val, int) else None


def item_count(items: dict[str, Any], item_type: str) -> Optional[int]:
    """Usable units of one item type from the items section's
    by_type table, or None when the section is missing.

    Usable, not raw inventory (stocks-forbidden-audit):
    stocks.lua emits usable_units per type (not forbidden/
    rotten/built-in/container-forbidden); the raw units count
    placed beds and forbidden meals as stock. An old collect
    without usable_units falls back to the raw count. Both
    callers gate on availability (eat-now meals, placeable
    beds), never on inventory deltas."""
    if not isinstance(items, dict):
        return None
    for e in items.get("by_type") or []:
        if isinstance(e, dict) and e.get("type") == item_type:
            value = e.get("usable_units", e.get("units"))
            if isinstance(value, bool):
                return 0
            try:
                return int(value or 0)
            except (TypeError, ValueError):
                return 0
    return 0


def eat_now_units(stocks: Any, items: Any = None) -> Optional[int]:
    """Units a dwarf can eat right now, or None when the stocks
    section is missing (unknown, never zero).

    VG-17: the legacy ``food_units`` total counts inedible stock
    as food (live 2026-11-30: 19u read, only 2 edible raw — 5
    rotten, 4 forbidden, 8 process-only — while 327 units of
    fruit sat uncounted), so no "will the dwarves go hungry"
    decision may key on it. The eat-now number is
    ``edible_raw_units`` — IN_PLAY items in the game's own
    ANY_EDIBLE_RAW category minus prepared meals (the category
    DOES contain FOOD, live 2026-12-13; stocks.lua filters it
    so meals are added here exactly once), trader-filtered —
    PLUS usable prepared meals (FOOD usable_units from the
    items section — a forbidden/rotten meal is not eat-now):
    a dwarf with a usable meal in stock can eat now.
    A collect predating ``edible_raw_units`` falls back to the
    legacy ``food_units`` total (the best old data has — it
    overcounts inedibles, but inventing a shortage from a
    missing key would be worse); a malformed new key falls
    back the same way. Bools are never ints here."""
    if not isinstance(stocks, dict):
        return None
    raw = stocks.get("edible_raw_units")
    if isinstance(raw, int) and not isinstance(raw, bool):
        try:
            meals = item_count(items, "FOOD") \
                if isinstance(items, dict) else 0
        except Exception:  # noqa: BLE001 - malformed items = no meals
            meals = 0
        return raw + (meals or 0)
    food = stocks.get("food_units")
    if isinstance(food, int) and not isinstance(food, bool):
        return food
    return None


def workshop_id(buildings: dict[str, Any], subtype: str) -> Optional[int]:
    """Building id of a workshop subtype (e.g. "Carpenters"), or None
    when there is none / the section is missing."""
    if not isinstance(buildings, dict):
        return None
    for b in buildings.get("list") or []:
        if (b.get("type") == "Workshop"
                and b.get("subtype") == subtype):
            return b.get("id")
    return None


def _fill_carpenter(text: str, buildings: Optional[dict[str, Any]]
                    ) -> str:
    """Replace the ``{carpenter}`` placeholder with the carpenter's
    building id (``#7``) when known, else the words "the carpenter"."""
    cid = workshop_id(buildings or {}, "Carpenters")
    name = f"the carpenter #{cid}" if cid is not None else "the carpenter"
    return text.replace("{carpenter}", name)


# ----------------------------------------------------------------------
# Shortage checks
# ----------------------------------------------------------------------

def queued_count(jobs_section: Any, job_type: int,
                 reaction_name: Optional[str] = None) -> int:
    """Jobs of one kind already in the world job list (from the jobs
    section's list): same numeric job_type, and — for reaction jobs
    — the same reaction_name. A brew is CustomReaction (211) +
    BREW_DRINK_FROM_PLANT; the type name alone cannot tell it from
    a MAKE WOODEN BED. A claimed job stays in the list until it
    starts, so this count includes claimed-but-not-started jobs —
    see :func:`held_count` for the deduped total. A
    missing/unreadable jobs section returns 0 (the fail-fast then
    behaves as before — a missing section must not invent a
    shortage or block queueing); a present list that holds none
    also returns 0."""
    if not isinstance(jobs_section, dict):
        return 0
    lst = jobs_section.get("list")
    if not isinstance(lst, list):
        return 0
    n = 0
    for j in lst:
        if _job_matches(j, job_type, reaction_name):
            n += 1
    return n


def in_flight_count(units_section: Any, job_type: int,
                    reaction_name: Optional[str] = None) -> int:
    """Citizens currently WORKING a job of this kind. A claimed job
    is carried on the unit (unit.job.current_job) AND stays in the
    world job list until it starts (live 2026-12-05: a brew claimed
    and walking to the still is in both lists for ~1200 ticks), so
    ``queued_count`` alone misses brews already in progress — and
    they hold the same stock: live 2026-12-05 the model queued 6
    more brews against 6 stacks while 6 brews were already in
    flight, because the snapshot's remaining-brews number only ever
    saw the unassigned list. The plain sum of this and
    ``queued_count`` double-counts the claimed ones — see
    :func:`held_count` for the deduped total. A missing/unreadable
    units section returns 0 (same fail-open convention as
    queued_count); a citizen whose job carries no numeric job_type
    (old collect) is simply not counted, never an invented
    shortage."""
    if not isinstance(units_section, dict):
        return 0
    citizens = units_section.get("citizens")
    if not isinstance(citizens, list):
        return 0
    n = 0
    for c in citizens:
        if not isinstance(c, dict):
            continue
        if _job_matches(c.get("job"), job_type, reaction_name):
            n += 1
    return n


def _job_matches(job: Any, job_type: int,
                 reaction_name: Optional[str]) -> bool:
    """One job entry (world-list entry or citizen current_job) of
    the wanted kind: same numeric job_type, and — for reaction
    jobs — the same reaction_name. The shared predicate behind
    queued_count, in_flight_count and held_count, so the three
    can never drift apart on what counts as the same job."""
    if not isinstance(job, dict):
        return False
    if job.get("job_type") != job_type:
        return False
    if reaction_name is not None and \
            job.get("reaction") != reaction_name:
        return False
    return True


def _job_id(job: dict[str, Any]) -> Optional[int]:
    """The job's df.job id when it carries a numeric one, else
    None (an old collect). Bool is not an id."""
    jid = job.get("id")
    if isinstance(jid, int) and not isinstance(jid, bool):
        return jid
    return None


def held_count(jobs_section: Any, units_section: Any, job_type: int,
               reaction_name: Optional[str] = None) -> int:
    """Jobs of one kind already HELD — queued in the world job list
    OR in progress on a citizen — a job in both lists counted once,
    by job id. A claimed job stays in the world job list until it
    starts (live 2026-12-05: a brew claimed and walking to the
    still is in BOTH lists for ~1200 ticks), so the plain sum of
    queued_count + in_flight_count double-counts it — observed
    queued=7, in-flight=1, held=8 with 7 real brews. The
    discriminator is the job id: jobs.lua reports the world-list
    entry's id and units.lua reports the citizen's current_job id,
    and both are the same df.job id for the same job. The worker
    field does NOT discriminate: jobs.lua reports worker=None even
    for a claimed PlantSeeds job, and excluding worker != None
    from the queued side would UNDER-count a claimed brew whose
    citizen read has not landed yet — reopening the duplicate-brew
    hole. The dedupe is cross-side only: within one list a job
    appears once by construction (one list node per job, one
    current_job per citizen and one worker per job), so an
    in-flight job is skipped only when its id is already in the
    queued list. A job with no id (an old collect) cannot be
    deduped and is always counted, so the count never
    under-counts a real brew. A missing/unreadable section reads
    as 0, the fail-open convention of the two counters this
    replaces."""
    n = 0
    queued_ids: set[int] = set()
    lst = jobs_section.get("list") \
        if isinstance(jobs_section, dict) else None
    if isinstance(lst, list):
        for j in lst:
            if not _job_matches(j, job_type, reaction_name):
                continue
            jid = _job_id(j)
            if jid is not None:
                queued_ids.add(jid)
            n += 1
    citizens = units_section.get("citizens") \
        if isinstance(units_section, dict) else None
    if isinstance(citizens, list):
        for c in citizens:
            if not isinstance(c, dict):
                continue
            job = c.get("job")
            if not _job_matches(job, job_type, reaction_name):
                continue
            jid = _job_id(job)
            if jid is not None and jid in queued_ids:
                continue
            n += 1
    return n


def brews_held(state: Any) -> int:
    """Brews already queued (world job list) or in progress
    (claimed onto a citizen) — both hold one brewable plant
    stack and one empty barrel each. The single count every
    brew-availability number must use, so the snapshot, the
    Materials line, the Opportunities line and the queue_job
    fail-fast all agree. A claimed-but-not-started brew is in
    BOTH lists until it starts (the walk to the still, ~1200
    ticks): it counts once, by job id — see :func:`held_count`.
    A genuinely queued brew still counts, and a job with no id
    (an old collect) is counted on each side it appears on, so
    the count never under-counts a real brew."""
    if not isinstance(state, dict):
        return 0
    jobs = state.get("jobs")
    units = state.get("units")
    return (held_count(jobs, units, 211, "BREW_DRINK_FROM_PLANT")
            + held_count(jobs, units, 211,
                         "BREW_DRINK_FROM_PLANT_GROWTH"))


def check_requirements(
        stocks: dict[str, Any],
        requirements: list[dict[str, Any]],
        count: int = 1,
        buildings: Optional[dict[str, Any]] = None,
        already_queued: int = 0,
        ) -> list[dict[str, Any]]:
    """Shortages for one action: each requirement whose stock is
    short of ``per_job * count``. Returns a list of
    {need, have, label, fix}; empty when everything is covered or
    when the stocks section is missing a key (unknown, not short).
    ``count`` is how many copies of the job/build are wanted;
    ``already_queued`` is how many copies are already held —
    queued in the world job list or in progress on a citizen —
    they hold the same stock (a brew already queued holds one
    empty barrel), so the need is per_job *
    (count + already_queued). Without it the model queued 4 brews
    against 2 empty barrels (run #12): each queue passed the
    check because it only ever saw the fresh stock."""
    shortages: list[dict[str, Any]] = []
    for req in requirements:
        have = stock_count(stocks, req["stock"])
        if have is None:
            continue
        need = int(req["per_job"]) * (max(1, count) + max(0, already_queued))
        if have < need:
            shortages.append({
                "need": need,
                "per_job": int(req["per_job"]),
                "have": have,
                "label": req["label"],
                "fix": _fill_carpenter(req["gather"], buildings),
            })
    return shortages


def _alternative_covered(stocks: dict[str, Any],
                         reqs: list[dict[str, Any]],
                         count: int = 1, already_queued: int = 0
                         ) -> bool:
    """True when one alternative set is fully covered: every row's
    stock is known and sufficient for ``count`` copies plus the
    copies already queued. An unknown key (missing from the
    stocks section) never covers — a failed collect must not
    invent material, the same rule as check_workshop."""
    for req in reqs:
        have = stock_count(stocks, req["stock"])
        need = int(req["per_job"]) * (max(1, count)
                                      + max(0, already_queued))
        if have is None or have < need:
            return False
    return True


def check_job(job: str, stocks: dict[str, Any], count: int = 1,
              buildings: Optional[dict[str, Any]] = None,
              already_queued: int = 0,
              ) -> list[dict[str, Any]]:
    """Shortages for queueing ``count`` copies of a JOB_SPECS job.
    Unknown job -> [] (the caller validates the name itself).
    ``already_queued`` counts copies already held (queued in the
    world job list or in progress on a citizen — see
    :func:`brews_held`) — they hold the same materials.
    A job in JOB_MATERIAL_ALTERNATIVES is covered when ANY
    alternative set is fully covered (stone OR wood for a craft):
    short only when EVERY set is short, in which case the
    shortages of all sets are returned (same shape as
    check_workshop's worst list — each names its own fix). An
    unknown stock key covers nothing (see
    :func:`_alternative_covered`)."""
    alternatives = JOB_MATERIAL_ALTERNATIVES.get(job)
    if alternatives is not None:
        for alt in alternatives:
            if _alternative_covered(stocks, alt, count=count,
                                    already_queued=already_queued):
                return []
        worst: list[dict[str, Any]] = []
        for alt in alternatives:
            worst.extend(check_requirements(
                stocks, alt, count=count, buildings=buildings,
                already_queued=already_queued))
        return worst
    reqs = JOB_MATERIALS.get(job)
    if reqs is None:
        return []
    return check_requirements(stocks, reqs, count=count,
                              buildings=buildings,
                              already_queued=already_queued)


def check_workshop(kind: str, stocks: dict[str, Any],
                   buildings: Optional[dict[str, Any]] = None
                   ) -> list[dict[str, Any]]:
    """Shortages for building one workshop of ``kind``. The material
    is any-of: short only when EVERY alternative is short (a still
    builds from stone OR wood). Returns [] when any alternative is
    covered, or when the kind is unknown."""
    alternatives = WORKSHOP_MATERIALS.get(str(kind).strip().lower())
    if not alternatives:
        return []
    covered = False
    worst: list[dict[str, Any]] = []
    for req in alternatives:
        have = stock_count(stocks, req["stock"])
        if have is None:
            continue
        if have >= int(req["per_job"]):
            covered = True
            break
        worst.append({
            "need": int(req["per_job"]),
            "per_job": int(req["per_job"]),
            "have": have,
            "label": req["label"],
            "fix": _fill_carpenter(req["gather"], buildings),
        })
    if covered:
        return []
    return worst


def format_shortage(shortage: dict[str, Any]) -> str:
    """One shortage as the model sees it: need / have / exact fix.
    The label already carries its own count ("1 empty barrel"), so
    a single-copy shortage reads "need 1 empty barrel", not the
    doubled "need 1 1 empty barrel" the old text produced; a
    multi-copy shortage reads "need 5 in total (1 empty barrel
    each)".
    """
    need = shortage["need"]
    if need == shortage.get("per_job", need):
        need_txt = f"need {shortage['label']}"
    else:
        need_txt = (f"need {need} in total "
                    f"({shortage['label']} each)")
    return (f"{need_txt}, have {shortage['have']} — "
            f"{shortage['fix']}")


# ----------------------------------------------------------------------
# Snapshot requirements: exact have/need for the jobs the fort
# needs next (reinforced 2026-11-27 — the stock side is explicit)
# ----------------------------------------------------------------------

def _n(val: Optional[int]) -> str:
    """A stock count as the model sees it: the number, or "unknown"
    when the collect did not carry it — never a guessed zero."""
    return str(val) if isinstance(val, int) else "unknown"


def _item_make_line(need_txt: str, item_label: str, job: str,
                    stocks: dict[str, Any],
                    buildings: dict[str, Any]) -> str:
    """Have/need for an item the fort is out of (a BED item, an
    empty barrel): the item's own have/need AND the make job's
    have/need, so the model sees both numbers before it acts —
    e.g. "need 1 BED item to place — have 0; make one needs 1
    wood — have 124 (queue make_bed at the carpenter #7 ...)"."""
    wood = stock_count(stocks, "wood_units")
    cid = workshop_id(buildings, "Carpenters")
    if isinstance(wood, int) and wood >= 1:
        if cid is not None:
            fix = (f"queue {job} at the carpenter #{cid} "
                   f"(queue_job job={job} — 1 wood each)")
        else:
            fix = (f"no Carpenter's workshop — build one first "
                   f"(build_workshop kind=carpenter — 1 wood), then "
                   f"queue {job} there (queue_job job={job} — "
                   f"1 wood each)")
        return (f"{need_txt}; make one needs 1 wood — have {wood} "
                f"({fix})")
    if isinstance(wood, int):  # wood == 0
        return (f"{need_txt}; make one needs 1 wood — have 0 — "
                f"{_fill_carpenter(_WOOD_1['gather'], buildings)}")
    # Wood on hand unknown: the old form, without a wood number.
    return (f"no {item_label} in stock — "
            + _make_fix(job, buildings))


def requirements_for_state(state: dict[str, Any]) -> list[str]:
    """Have/need lines for the snapshot's Materials section — the
    jobs the fort is about to need, with EXACT counts on both
    sides, covered as well as short:

    * no Still yet: the still build itself (stone or wood);
    * Still exists: brew (plants, empty barrels, and how many
      brews the stock covers);
    * always: make_bed when no BED item is in stock, make_barrel
      when no empty barrel is in stock and there is no still (the
      brew line carries the barrel numbers once a still exists).

    A line is emitted for the action being considered whether the
    material is covered ("need X, have Y (enough)") or short
    ("need X, have Y — <fix>"), so the model sees the exact stock
    BEFORE it acts instead of learning it from a failure. The
    counts come from the same fresh collect the snapshot uses
    (``_snapshot`` does one paused full collect and passes that
    state here), never from the poller's cached state — a shortage
    built on stale zeros would be wrong. A missing
    stocks/buildings/items section means "unknown" — no line is
    emitted, never a false shortage. Empty list when there is no
    next job to consider or nothing is known.
    """
    stocks = state.get("stocks")
    if not isinstance(stocks, dict):
        return []
    buildings = state.get("buildings")
    if not isinstance(buildings, dict):
        buildings = {}
    items = state.get("items")
    lines: list[str] = []

    def _has_workshop(subtype: str) -> bool:
        return workshop_id(buildings, subtype) is not None

    has_still = _has_workshop("Still")
    if not has_still:
        stone = stock_count(stocks, "stone_units")
        wood = stock_count(stocks, "wood_units")
        still_short = check_workshop("still", stocks, buildings)
        if still_short:
            for s in still_short:
                lines.append(
                    "Still build: " + format_shortage(s))
        elif ((isinstance(stone, int) and stone >= 1) or
                (isinstance(wood, int) and wood >= 1)):
            lines.append(
                "Still build: need 1 stone or 1 wood — have stone "
                f"{_n(stone)}, wood {_n(wood)} (enough)")
        # else: both counts unknown — no honest line to emit.
    else:
        # Brews already queued or in progress hold the same stock
        # (one empty barrel + one plant each), so the "enough for
        # N" number and the fail-fast both subtract them — run #12
        # queued 4 brews against 2 empty barrels because the line
        # still said "enough for 2 brews" after 2 were already
        # queued, and 2026-12-05 queued 6 more against 6 stacks
        # with 6 brews in flight (claimed jobs leave the world
        # job list, so the queued count alone missed them).
        queued_brews = brews_held(state)
        brew_short = check_job("brew", stocks, count=1,
                               buildings=buildings,
                               already_queued=queued_brews)
        if brew_short:
            for s in brew_short:
                lines.append("Brew: " + format_shortage(s))
        else:
            plants = stock_count(stocks, "brewable_plants")
            empty = stock_count(stocks, "empty_barrels")
            stacks = stock_count(stocks, "brewable_stacks")
            if isinstance(plants, int) and isinstance(empty, int):
                # A brew consumes one whole STACK (DF wiki Still
                # page), so the brews the plants support are the
                # stacks, not the units — 57 units in 3 stacks
                # brew 3 drinks, not 57. The cap counts stacks
                # when the collect carries them; an old collect
                # without the key keeps the old units cap rather
                # than inventing a shortage.
                caps = [plants, empty]
                if isinstance(stacks, int):
                    caps.append(stacks)
                n = min(caps) - queued_brews
                plants_txt = (f"{plants} plants in {stacks} stacks"
                              if isinstance(stacks, int)
                              else f"{plants} plants")
                if n <= 0:
                    lines.append(
                        "Brew: need 1 brewable plant + 1 empty "
                        "barrel per drink — have "
                        f"{plants_txt}, {empty} empty barrels "
                        f"({queued_brews} already committed to "
                        f"queued or in-progress brews — enough for "
                        f"0 more brews "
                        f"(fort-wide — both stills share this "
                        f"stock); make more barrels or wait for "
                        f"the queued brews to finish)")
                else:
                    queued_txt = (
                        f"; {queued_brews} already queued or "
                        f"in progress"
                        if queued_brews else "")
                    lines.append(
                        "Brew: need 1 brewable plant + 1 empty "
                        "barrel per drink — have "
                        f"{plants_txt}, {empty} empty barrels "
                        f"(enough for {n} more brew"
                        f"{'s' if n != 1 else ''} (fort-wide — "
                        f"both stills share this stock)"
                        f"{queued_txt})")
            # else: a count is unknown — no honest line to emit.
    beds = item_count(items, "BED") if isinstance(items, dict) else None
    if beds is not None and beds == 0:
        lines.append("Bed: " + _item_make_line(
            "need 1 BED item to place — have 0", "BED item",
            "make_bed", stocks, buildings))
    empty = stock_count(stocks, "empty_barrels")
    if empty is not None and empty == 0 and not has_still:
        lines.append("Barrel: " + _item_make_line(
            "need 1 empty barrel per brew — have 0", "empty barrel",
            "make_barrel", stocks, buildings))
    return lines


def _make_fix(job: str, buildings: dict[str, Any]) -> str:
    """The fix line for making one item when the item itself is out
    of stock but its material is on hand: queue it at the carpenter,
    or build a carpenter first when there is none."""
    cid = workshop_id(buildings, "Carpenters")
    if cid is not None:
        return (f"queue {job} at the carpenter #{cid} "
                f"(queue_job job={job} — 1 wood each)")
    return (f"no Carpenter's workshop — build one first "
            f"(build_workshop kind=carpenter — 1 wood), then queue "
            f"{job} there (queue_job job={job} — 1 wood each)")
