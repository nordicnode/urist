"""The self-describing action catalog (GOAL.md step 5, layer 1).

A fresh model with no DF knowledge, given only the harness protocol,
must be able to discover what it can do — the catalog is the map.
It is built by introspection from the real action functions
(``actions.ACTIONS``), so it cannot drift from the implementation:
parameter names, types, defaults and the docstring's first line come
from the code itself. A small hand-written NOTES table adds the
constraints that are not in the signature (legal values for an enum
parameter, a known blocker, an example call).

``catalog()`` returns the whole catalog (for GET /v1/catalog);
``describe(name)`` returns one action (for GET /v1/catalog/<name>).
Unknown names return None (the route answers 404 with the legal
names, so a typo is a recoverable error, not a dead end).
"""

from __future__ import annotations

import inspect
from typing import Any

from .actions import ACTIONS, JOB_SPECS

__all__ = ["catalog", "describe", "NOTES", "QUERY_ROUTES"]

# Constraints and examples that are not in the function signature.
# Legal values are the real ones (from the runtime enums / JOB_SPECS),
# not guesses — a wrong value is a precondition failure, so the catalog
# must name the right ones.
NOTES: dict[str, dict[str, Any]] = {
    "designate_dig": {
        "params": {
            "box": "A rectangle (x1, y1, z1, x2, y2, z2). The z is a "
                   "single level; use one level per call.",
            "mode": "dig (into a wall), down-stair (through a floor), "
                    "up-stair (into a ceiling), channel (through a "
                    "floor, open above), up-down-stair, ramp, or "
                    "clear (remove designations).",
        },
        "constraints": [
            "A down-stair or channel is dug through a FLOOR (the "
            "ground surface) — a dwarf stands on it. A regular dig "
            "or up-stair goes into a WALL.",
            "A buried-soil down-stair is unreachable: no dwarf can "
            "stand on it, so the game never turns it into a job. "
            "Use dig_to_completion (it checks) or "
            "digging.derive_dig_site for a valid site.",
            "Surface 'stone outcrops' may be tree trunks: a dig "
            "on one vanishes and the game queues a chop job, never "
            "a Dig job. Chop it, or dig stone underground.",
        ],
        "example": {"box": [97, 97, 175, 97, 97, 175],
                    "mode": "down-stair"},
    },
    "dig_to_completion": {
        "params": {
            "box": "A rectangle (x1, y1, z1, x2, y2, z2), one level.",
            "mode": "dig, down-stair, up-stair, channel, "
                    "up-down-stair, or ramp.",
            "allow_cavern": "Deliberate flag: allow a dig whose "
                            "path hits cavern space (§7.3, guarded "
                            "access only — forgotten beasts come "
                            "through an open cavern). Default false.",
            "allow_new_entrance": "Deliberate flag: allow a dig "
                                  "that opens a new hole to open sky "
                                  "away from the planned entrance "
                                  "(§7.2). Default false.",
        },
        "constraints": [
            "Checks the site first (reachability + hazard: magma, "
            "aquifer, water above/below) and refuses unsafe sites.",
            "A dig that would open a new hole to open sky away "
            "from the planned entrance is refused (§7.2) — dig at "
            "the derived dig site instead. A dig whose path hits "
            "cavern space is refused (§7.3). The entrance comes "
            "from the daemon's derived dig site, never from the "
            "model: do not pass an entrance.",
            "Digging works (verified live 2026-11-26, f0e8617): "
            "the designation sets the map-block flag and the wait "
            "covers the job type the mode creates.",
        ],
        "example": {"box": [97, 97, 175, 97, 97, 175],
                    "mode": "down-stair"},
    },
    "designate_smooth": {
        "params": {
            "box": "A rectangle (x1, y1, z1, x2, y2, z2). The z is a "
                   "single level; use one level per call.",
            "mode": "smooth (designate smoothing) or clear (remove "
                    "smooth/engrave designations).",
        },
        "constraints": [
            "Only natural stone floors and walls can be smoothed: "
            "soil, constructions, and already-smooth tiles are "
            "refused. Smoothing is a DetailWall/DetailFloor job "
            "done by a dwarf with the DETAIL labor.",
            "Smoothing raises room value (smooth cave floor 4x, "
            "smooth cave wall 5x; constructed floor 7x, "
            "constructed wall 9x). It is the required first step "
            "before engraving: engrave a smoothed tile with "
            "designate_engrave, never a rough one.",
            "Verified live 2026-12-04 on a scratch fort: a stone "
            "floor and a mineral wall were designated, the "
            "DetailFloor/DetailWall jobs spawned, and both tiles "
            "became SMOOTH.",
        ],
        "example": {"box": [94, 100, 175, 94, 100, 175],
                    "mode": "smooth"},
    },
    "designate_engrave": {
        "params": {
            "box": "A rectangle (x1, y1, z1, x2, y2, z2). The z is a "
                   "single level; use one level per call.",
            "mode": "engrave (designate engraving) or clear (remove "
                    "smooth/engrave designations).",
        },
        "constraints": [
            "The tile must ALREADY be smooth — designate_smooth "
            "first. The game does not enforce this itself: an "
            "engrave designation on a rough tile spawns a job that "
            "SMOOTHS the tile and never engraves it (proved live "
            "2026-12-04), so this action refuses a rough tile "
            "rather than silently smoothing it.",
            "A tile can only be engraved once; an already-engraved "
            "tile is refused. Engraving is a DetailWall/DetailFloor "
            "job done by a dwarf with the DETAIL labor.",
            "Engraving adds 10x material value x quality modifier "
            "to room/fortress value. It does NOT make dwarves "
            "happy — the wiki marks that [Verify] (unknown whether "
            "dwarves look at engravings), so never claim it.",
            "Verified live 2026-12-04 on a scratch fort: a smoothed "
            "stone floor was designated, the DetailFloor job "
            "spawned, and an Ordinary engraving appeared at the "
            "tile.",
        ],
        "example": {"box": [99, 96, 175, 99, 96, 175],
                    "mode": "engrave"},
    },
    "designate_chop": {
        "params": {
            "box": "A rectangle (x1, y1, z1, x2, y2, z2) containing "
                   "trees, one level.",
        },
        "constraints": [
            "Chopping needs a dwarf with the Wood Cutting labor "
            "and an axe. The fort has 2 picks; axes are a separate "
            "item.",
        ],
        "example": {"box": [70, 70, 175, 125, 125, 175]},
    },
    "designate_gather": {
        "params": {
            "box": "A rectangle (x1, y1, z1, x2, y2, z2) containing "
                   "gatherable plants, one level.",
        },
        "constraints": [
            "Gathering needs a dwarf with the HERBALIST labor. "
            "Gathered plants are the brewable stock.",
        ],
        "example": {"box": [70, 70, 175, 125, 125, 175]},
    },
    "manager_order_create": {
        "params": {
            "job_type": "A df.job_type name, e.g. MakeBarrel, "
                        "MakeBucket, PrepareMeal. NOT a JOB_SPECS "
                        "key — brew, make_bed, cook are queue_job "
                        "names, not manager-order job types.",
            "ore_token": "The ore to smelt, for job_type "
                         "SmeltOre only (e.g. NATIVE_GOLD, GALENA) "
                         "— resolved live to the ore's index. A "
                         "SmeltOre order MUST name its ore.",
            "mat_type": "SmeltOre only: 0 (inorganic). Prefer "
                        "ore_token.",
            "mat_index": "SmeltOre only: the ore's 0-based "
                         "raws.inorganics index. Prefer ore_token.",
            "item_type": "MakeWeapon only: a df.item_type NAME, "
                         "e.g. WEAPON.",
            "item_subtype": "MakeWeapon only: the weapon's 0-based "
                         "index in raws.itemdefs.weapons (short "
                         "sword is 3; resolve live). "
                         "A MakeWeapon order MUST name its weapon.",
        },
        "constraints": [
            "Manager orders NEVER work without a manager noble "
            "appointed (position id 10).",
            "There is no BrewDrink / MakeBed / CookMeal job_type: "
            "brewing is CustomReaction 211 "
            "(BREW_DRINK_FROM_PLANT), cooking is PrepareMeal 115, "
            "bed-making is CustomReaction 211 (MAKE WOODEN BED). "
            "Order brew / make_bed through queue_job with the "
            "JOB_SPECS key, not through a manager order. Cooking "
            "is the exception (live 2026-12-04): a direct "
            "queue_job cook produces nothing — only a "
            "manager-order PrepareMeal job cooks — so cook ONLY "
            "through manager_order_create with job_type "
            "PrepareMeal, never through queue_job.",
            "A cook order needs a Kitchen, a COOK dwarf, and "
            "1 cookable food stack per meal (meal stack = consumed "
            "stack size). Verified by amount_left dropping and "
            "FOOD meals landing — food_units do NOT rise.",
            "Smelting is the second exception (live 2026-12-04, "
            "job #1271): a direct SmeltOre job produces nothing, "
            "and a BARE SmeltOre order smelts \"unknown material\" "
            "and eats 1 fuel + 1 boulder with no bar. Smelt ONLY "
            "with job_type SmeltOre AND ore_token — 1 boulder + "
            "1 fuel yields 4 bars. The manager also needs an "
            "office (ensure_manager_office) or the order sits "
            "unvalidated on 20+ dwarf forts.",
            "An order consumes the same materials as the queue_job "
            "of the same job (1 wood per carpenter item; 1 brewable "
            "plant + 1 empty barrel per brew) — order only what "
            "the fort has, or the job is queued and then "
            "cancelled.",
        ],
        "example": {"job_type": "MakeBarrel", "amount": 1},
    },
    "ensure_manager_office": {
        "constraints": [
            "20+ dwarves: manager needs an office to validate "
            "orders. One chair suffices; manager first.",
        ],
        "example": {},
    },
    "manager_order_remove": {
        "params": {
            "order_id": "The manager order's id (from the jobs list; "
                        "order_<n>).",
        },
        "example": {"order_id": "order_3"},
    },
    "build_workshop": {
        "params": {
            "kind": "The workshop type, e.g. Still, Carpenter, "
                    "Mason, Kitchen, Craftsdwarf, Fishery, FarmPlot (use build_farm_plot "
                    "for farm plots).",
            "pos": "A 3-element (x, y, z) position on the ground — "
                   "use a VERIFIED site from the snapshot's placement "
                   "section; never guess coordinates.",
        },
        "constraints": [
            "Needs 1 unit (Carpenter: 1 wood; Mason: 1 stone; "
            "Still: 1 stone or 1 wood; Kitchen/Craftsdwarf "
            "either) and an "
            "idle dwarf. The workshop's OWN labor gates it "
            "(clothier CLOTHESMAKER, forge a forge labor) — "
            "fails fast naming the labor/material to fix.",
            "On a site-not-free failure the error names a verified "
            "alternative site — use it, do not retry the blocked "
            "one, and do not gather the blocker and retry the same "
            "site.",
        ],
        "example": {"kind": "Still", "pos": [95, 95, 175]},
    },
    "build_depot": {
        "params": {
            "pos": "A 3-element (x, y, z) position on the ground — "
                   "use a site trading.plan_depot approved (the "
                   "snapshot's Trade section); "
                   "never guess coordinates.",
            "material": "The depot material stock from the plan: "
                        "\"stone_units\", \"wood_units\", or "
                        "\"metal_bar_units\" (3 units). Defaults to "
                        "\"stone_units\".",
        },
        "constraints": [
            "Exactly one depot; site must pass the depot gates "
            "(5x5 clear, wagon path, 10 tiles from edge). Needs "
            "3 material units + matching labor; fails fast on "
            "missing material.",
            "Stone is a proxy: the stocks section does not split "
            "economic from non-economic stone, so confirm a "
            "non-economic boulder is picked for a stone depot.",
        ],
        "example": {"pos": [95, 95, 175],
                    "material": "stone_units"},
    },
    "build_trap": {
        "params": {
            "trap_type": "The trap type: \"stonefall\", \"weapon\", or "
                         "\"cage\" (placement subtype names). "
                         "\"upright_spear\" is refused — its "
                         "df.trap_type name is UNVERIFIED.",
            "pos": "A 3-element (x, y, z) position on the ground — "
                   "use a site traps.plan_trap_line approved; never "
                   "guess coordinates.",
            "weapons": "Weapon count for a weapon trap (1-10). "
                       "Defaults to 1; ignored for other types.",
        },
        "constraints": [
            "Every trap needs exactly 1 mechanism in stock "
            "(TRAPPARTS) — the action fails fast without one. The "
            "make_mechanism job spec is not wired yet (gap VG-20; "
            "the job type itself, ConstructMechanisms 141, was "
            "verified live 2026-11-30), so a mechanism "
            "must already be in stock.",
            "The payload (stone / weapons / cage) is NOT loaded by "
            "this action — whether the game loads it automatically "
            "is an open question for the live proof. The trap is "
            "verified as a Trap building at the pos, not as a "
            "loaded trap.",
            "Traps are never linked to a lever by this action — "
            "link a built trap with link_lever (the real "
            "LinkBuildingToTrigger job, proven live 2026-11-30). "
            "Use self-triggered traps (stone-fall, weapon, cage), "
            "which need no link.",
            "A trap on the entrance tile or blocking the only "
            "entrance is refused by traps.plan_trap_line; never "
            "override that refusal.",
        ],
        "example": {"trap_type": "stonefall", "pos": [95, 95, 175]},
    },
    "build_lever": {
        "params": {
            "pos": "A 3-element (x, y, z) position on the ground — "
                   "use a clear floor tile inside the fort, "
                   "reachable by a mechanic; never guess "
                   "coordinates.",
        },
        "constraints": [
            "A lever costs exactly 1 mechanism in stock "
            "(TRAPPARTS, trap_inputs[Lever]) — the action fails "
            "fast without one. The make_mechanism job spec is not "
            "wired yet (gap VG-20), so a mechanism must already be in stock.",
            "The placed building is verified as a Trap with "
            "trap_type Lever on the re-read. A lever does "
            "nothing until it is linked (link_lever) and pulled "
            "(pull_lever).",
        ],
        "example": {"pos": [95, 95, 175]},
    },
    "pull_lever": {
        "params": {
            "lever_id": "The lever building's id (from the "
                        "snapshot's Levers section; bldg_<n>).",
            "purpose": "Why the pull is wanted — required when "
                       "the lever links to nothing (an unlinked "
                       "pull moves a dwarf and does nothing else).",
            "confirmed": "Must be true to pull a lever linked to "
                         "a one-shot device (Support, Cage): the "
                         "pull destroys it and cannot be undone.",
            "priority": "True pulls at high priority "
                        "(job.flags.do_now, lever.rb). Defaults to "
                        "false.",
        },
        "constraints": [
            "The pull is refused when the lever's identity is "
            "unverified, a pull is already pending on it, or it "
            "links to a one-shot device without confirmation.",
            "A pull is never instant: a dwarf with the PULL_LEVER "
            "labor walks over and pulls it. A delayed target "
            "(floodgate, bridge: 100 steps) ignores further "
            "signals until the first takes effect.",
            "Devices follow the lever's state, they do not "
            "toggle — except a gear assembly, which toggles on "
            "either signal.",
        ],
        "example": {"lever_id": "bldg_12"},
    },
    "link_lever": {
        "params": {
            "lever_id": "The lever building's id (from the "
                        "snapshot's Levers section; bldg_<n>).",
            "target_id": "The device building's id (Door, "
                        "Floodgate, Hatch, Grate, Bars, Bridge, "
                        "Support, Cage, GearAssembly, or a trap "
                        "that needs a link; e.g. bldg_41).",
            "mechanism_ids": "Two free mechanism item ids, "
                             "[lever-end, target-end] — TRAPPARTS "
                             "items, not in a job and not in a "
                             "building. Pick them from the items "
                             "section; the observe state carries "
                             "no per-item ids (item_<n>).",
        },
        "constraints": [
            "Linking costs 2 mechanisms per device (one at each "
            "end) plus a dwarf with the MECHANIC labor doing a "
            "LinkBuildingToTrigger job — the real in-game route, "
            "proven live 2026-11-30 (job 1301). There is no "
            "other route: never construct a link by moving items "
            "or writing refs.",
            "Self-triggered traps (stone-fall, weapon, cage) need "
            "no link — they fire on their own. Only upright "
            "spear traps and flood control need a lever.",
            "A device can have any number of levers; a lever can "
            "link to any number of devices. There is no de-link "
            "without disassembling the lever or the device.",
        ],
        "example": {"lever_id": "bldg_12", "target_id": "bldg_41",
                    "mechanism_ids": ["item_101", "item_102"]},
    },
    "labor_toggle": {
        "params": {
            "unit": "A dwarf's id (unit_<n>) or their name.",
            "labor": "A labor name, e.g. MINER, CARPENTER, MASON, "
                     "BREWER, CUTWOOD, HERBALIST. (The plant-"
                     "gathering labor is HERBALIST, not "
                     "PLANT_GATHERER — the catalog wrongly listed "
                     "PLANT_GATHERER until 2026-11-26, and the "
                     "model's attempt failed with 'unknown labor'.) "
                     "(The farming labor is PLANT, not FARMING or "
                     "FARMER — the UI calls it 'Farming'; "
                     "FARMING/FARMER fail with 'unknown labor'.)",
        },
        "example": {"unit": "unit_1", "labor": "BREWER", "on": True},
    },
    "queue_job": {
        "params": {
            "building_id": "The workshop's building id (bldg_<n>).",
            "job": f"One of: {', '.join(sorted(JOB_SPECS))}.",
        },
        "constraints": [
            "cook is NOT a queue_job job: direct PrepareMeal "
            "vanishes producing nothing (live 2026-12-04) — "
            "cook ONLY via manager_order_create PrepareMeal.",
        ],
        "example": {"building_id": "bldg_12", "job": "make_barrel"},
    },
    "suspend_job": {
        "params": {
            "job_id": "The job's id (from the snapshot's jobs "
                      "list, or the dwarf's current job; e.g. job_5754).",
            "unit": "The citizen the job is suspended for "
                    "(planner bookkeeping); optional — a typed "
                    "id (unit_<n>) or a name.",
        },
        "constraints": [
            "Suspending sets job.flags.suspend AND detaches "
            "the worker (flag alone does not interrupt a dwarf "
            "mid-job): he goes idle, job stays listed for "
            "resume_job. NOT a removal (VG-21). The planner "
            "does this deterministically: hungry dwarf "
            "mid-long-job (PickupEquipment, GatherPlants, "
            "StoreItemInStockpile) suspended at hunger 30000, "
            "resumed below 10000; thirsty at thirst 30000, "
            "resumed below 5000 — Eat/Drink never preempt a "
            "long job. Immediately "
            "before writing, the action re-verifies from fresh "
            "reads that the job still exists and the dwarf is "
            "still on it (VG-26); a stale job fails cleanly with "
            "the 'stale suspend (VG-26 race)' text and writes "
            "nothing.",
        ],
        "example": {"job_id": "job_5754", "unit": "unit_15196"},
    },
    "resume_job": {
        "params": {
            "job_id": "The job's id (from the snapshot's jobs "
                      "list; job_<n>).",
            "unit": "The citizen the job was suspended for "
                    "(planner bookkeeping); optional — a typed "
                    "id (unit_<n>) or a name.",
        },
        "constraints": [
            "Resuming clears job.flags.suspend: the game "
            "re-dispatches the job at the next boundary. Only "
            "resume a job this harness suspended (the Planner's "
            "eat/drink-suspended maps) — a game-suspended construction "
            "is usually 'Could not find path', and resuming it "
            "without a path changes nothing.",
        ],
        "example": {"job_id": "job_5754", "unit": "unit_15196"},
    },
    "build_farm_plot": {
        "params": {
            "x": "The plot's left edge.",
            "y": "The plot's top edge.",
            "z": "The z-level (the ground).",
        },
        "constraints": [
            "A farm plot needs soil (or muddied stone) and a dwarf "
            "with the Farming labor (The farming labor is PLANT, "
            "not FARMING or FARMER — the UI calls it 'Farming'; "
            "FARMING/FARMER fail with 'unknown labor'.). The "
            "build result names the site's soil/light/biome "
            "summary: all-soil + all-light grows above-ground "
            "crops, all-soil + all-dark grows subterranean crops "
            "(plump helmets). A plot on a soil layer yields 75% "
            "less (poor soil); muddied stone yields full. Set the "
            "crop afterwards with set_farm_crop — a plot with no "
            "crop set grows nothing.",
        ],
        "example": {"x": 90, "y": 90, "z": 175, "width": 3,
                    "height": 3},
    },
    "set_farm_crop": {
        "params": {
            "building_id": "The farm plot's building id (bldg_<n>).",
            "plant": "The crop's plant raw id, e.g. "
                     "MUSHROOM_HELMET_PLUMP (plump helmets, "
                     "underground, any season), GRASS_WHEAT_CAVE "
                     "(cave wheat, underground, summer/autumn), "
                     "REED_ROPE (rope reed, above ground).",
            "season": "0 spring, 1 summer, 2 autumn, 3 winter; "
                      "omit for the current season.",
        },
        "constraints": [
            "The crop is verified BEFORE it is set: the plot must "
            "be all-light (above-ground crop) or all-dark "
            "(subterranean crop) — a mixed plot is refused; the "
            "crop must grow in the season; an above-ground crop "
            "must grow in the plot's biome; and seeds must be on "
            "hand (1 per tile — a partial count plants that many "
            "tiles). A refusal names the cause and the fix.",
        ],
        "example": {"building_id": "bldg_10",
                    "plant": "MUSHROOM_HELMET_PLUMP"},
    },
    "set_kitchen_exclusion": {
        "params": {
            "plant": "The plant raw id, e.g. "
                     "MUSHROOM_HELMET_PLUMP (plump helmets, "
                     "underground, any season), GRASS_WHEAT_CAVE "
                     "(cave wheat, underground, summer/autumn).",
            "exc_type": "'cook' forbids cooking the plant, 'brew' "
                        "forbids brewing it.",
            "enable": "true adds the exclusion (forbid), false "
                      "removes it (allow).",
        },
        "constraints": [
            "A kitchen exclusion forbids COOKING and BREWING an "
            "item — it does NOT stop a hungry dwarf eating the "
            "plant raw. Protecting the brew stock from raw eating "
            "needs supply (gather more, brew promptly), not this "
            "action alone.",
            "The key is read from a live PLANT item of that "
            "species in stock — with no plant in stock there is "
            "nothing to exclude and the action refuses. Forbid "
            "cooking a brewable only while drink is low and "
            "other food exists; clear the exclusion once drink "
            "recovers, or cooking stays banned.",
            "Idempotent: setting an exclusion that already exists "
            "(or clearing one already absent) succeeds without "
            "writing.",
        ],
        "example": {"plant": "MUSHROOM_HELMET_PLUMP",
                    "exc_type": "cook", "enable": True},
    },
    "set_item_forbidden": {
        "params": {
            "item_id": "Item id (item_101); not in snapshot — "
                     "probe first.",
            "enable": "true forbids the item, false unforbids it.",
        },
        "constraints": [
            "Sets flags.forbid IN PLACE; does NOT move the "
            "item (VG-35b needs it already on the site). "
            "Missing/non-IN-PLAY items refused unwritten.",
            "A forbidden item on a workshop site suspends "
            "ConstructBuilding; unforbid to resume. Forbid "
            "only that item, unforbid once observed. "
            "Idempotent.",
        ],
        "example": {"item_id": "item_101", "enable": True},
    },
    "lock_door": {
        "params": {
            "building_id": "Door id (bldg_<n>).",
        },
        "constraints": [
            "Sets door_flags.forbidden; no labor/job. Stops "
            "most, not thieves/destroyers/ghosts. Captured or "
            "propped-open doors refuse named. Idempotent.",
        ],
        "example": {"building_id": "bldg_41"},
    },
    "unlock_door": {
        "params": {
            "building_id": "Door id (bldg_<n>).",
        },
        "constraints": [
            "Clears door_flags.forbidden. Stand-down only, "
            "map clear of hostiles. Captured doors refuse. "
            "Idempotent.",
        ],
        "example": {"building_id": "bldg_41"},
    },
    "build_furniture": {
        "params": {
            "kind": "The furniture type, e.g. Bed, Table, Chair, "
                    "Door, Cabinet, Chest, Chain, TractionBench.",
        },
        "constraints": [
            "Placing a bed needs a bed ITEM in stock — wood alone "
            "does not place one. Make one first with queue_job "
            "job=make_bed at the carpenter (1 wood each), then "
            "place it. The place failure names that exact call. "
            "Dwarves sleep on the floor without one.",
            "Chain needs a chain ITEM (embark/MakeChain); Cage "
            "needs a cage ITEM (wooden make_cage carpenter; "
            "metal MakeCage order naming metal, 3 bars+fuel "
            "forge). designate_jail it (JAIL Cage must be "
            "metal, rope Chain works; all proven live).",
        ],
        "example": {"kind": "Bed", "pos": [95, 95, 175]},
    },
    "deconstruct_building": {
        "params": {
            "building_id": "The building's id (bldg_<n>).",
        },
        "constraints": [
            "Deconstructing leaves a stale occupancy record; the "
            "site is blocked until the game clears it.",
        ],
        "example": {"building_id": "bldg_12"},
    },
    "create_stockpile": {
        "params": {
            "category": "The stockpile category: food, wood, stone, "
                        "refuse, furniture, animals, armor, "
                        "bars_blocks, cloth, coins, finished_goods, "
                        "gems, leather, ore, sheet, weapons, ammo, "
                        "corpses.",
            "pos": "A 3-element (x, y, z) position — the stockpile's "
                   "top-left corner. Use a VERIFIED site from the "
                   "snapshot's placement section; "
                   "never guess coordinates.",
            "width": "The stockpile's width in tiles (1..31).",
            "height": "The stockpile's height in tiles (1..31).",
        },
        "constraints": [
            "A stockpile is abstract — it exists at once, no "
            "construction job. The site must be open floor, "
            "reachable, and not overlap another stockpile or zone. "
            "On a site-not-free failure the error names a verified "
            "alternative site — use it, do not retry the blocked "
            "one.",
        ],
        "example": {"category": "food", "pos": [93, 87, 176],
                    "width": 5, "height": 5},
    },
    "create_zone": {
        "params": {
            "zone_type": "The zone kind: meeting_area, pen_pasture, "
                         "pit_pond, hospital, animal_training, "
                         "fishing, garbage_dump, gather, clay, sand, "
                         "water_source.",
            "pos": "A 3-element (x, y, z) position — the zone's "
                   "top-left corner. Use a VERIFIED site from the "
                   "snapshot's placement section; "
                   "never guess coordinates.",
            "width": "The zone's width in tiles (1..31).",
            "height": "The zone's height in tiles (1..31).",
            "is_pond": "pit_pond only: true makes it a pond "
                       "(dwarves fill it with buckets); omit "
                       "for a pit.",
        },
        "constraints": [
            "A zone (civzone) is abstract — it exists at once, no "
            "construction job. The site must be open floor, "
            "reachable, and not overlap another zone or stockpile. "
            "On a site-not-free failure the error names a verified "
            "alternative site — use it, do not retry the blocked "
            "one. Two kinds sit elsewhere: water_source goes "
            "over the pool/river water itself (not the bank), "
            "and a pond (pit_pond + is_pond) goes over open "
            "space above the floor to be muddied — on the floor "
            "itself the fill job cancels. For muddying a whole "
            "rect use irrigate, which manages pond zones itself.",
        ],
        "example": {"zone_type": "meeting_area",
                    "pos": [112, 101, 175], "width": 5, "height": 5},
    },
    "assign_pasture": {
        "params": {
            "unit_id": "Tame animal unit id unit_<n> from "
                       "GET /v1/animals.",
            "building_id": "Pen/pasture zone id bldg_<n>.",
        },
        "constraints": [
            "Grazers starve without grass: assign each to a "
            "pen_pasture zone on grass (~20000/grazer-value "
            "tiles each; yak ~44). A dwarf leads it there. "
            "Reassigning replaces the old pasture. Check "
            "GET /v1/animals grazers_unpastured/capacity.",
        ],
        "example": {"unit_id": "unit_5418",
                    "building_id": "bldg_8"},
    },
    "unassign_pasture": {
        "params": {
            "unit_id": "Tame animal unit id unit_<n>.",
        },
        "constraints": [
            "Removes the pasture assignment; an unpastured "
            "grazer starves without reachable grass.",
        ],
        "example": {"unit_id": "unit_5418"},
    },
    "mark_slaughter": {
        "params": {
            "unit_id": "Tame animal unit id unit_<n> from "
                       "GET /v1/animals.",
            "enable": "true marks; false unmarks.",
        },
        "constraints": [
            "Then queue_job slaughter_animal at a butcher's "
            "shop (a built shop also queues it itself): "
            "meat/fat/bone/hide, fastest food from owned "
            "livestock. Pets refused. Never mark the last "
            "breeding female or a needed milk/wool animal.",
        ],
        "example": {"unit_id": "unit_5414", "enable": True},
    },
    "mark_gelding": {
        "params": {
            "unit_id": "Male tame animal unit id unit_<n> "
                       "from GET /v1/animals.",
            "enable": "true marks; false unmarks.",
        },
        "constraints": [
            "Then queue_job geld_animal at a farmer's "
            "workshop (GELD labor): gelded males are sterile "
            "and calmer. Females/already-gelded refused. "
            "Never geld the breeding male.",
        ],
        "example": {"unit_id": "unit_10235", "enable": True},
    },
    "assign_training": {
        "params": {
            "unit_id": "Animal unit id unit_<n> from "
                       "GET /v1/animals (wild_caged for tame).",
            "mode": "war, hunting, tame or none.",
            "trainer_id": "Optional citizen unit_<n>; omit "
                          "for any available trainer.",
        },
        "constraints": [
            "War/hunting: tame adult trainable animal "
            "(dogs), loose in a pasture or animal_training "
            "zone, ANIMALTRAIN labor held — otherwise the "
            "job never fires. Tame: captured wild animal, "
            "fully wild must be caged. Breeding females "
            "stay untrained.",
        ],
        "example": {"unit_id": "unit_10130", "mode": "war"},
    },
    "assign_cage": {
        "params": {
            "unit_id": "Tame animal unit id unit_<n>.",
            "building_id": "Built Cage id bldg_<n> "
                           "(GET /v1/animals cages).",
        },
        "constraints": [
            "A HAUL_ANIMALS dwarf leads it in. Pets and "
            "grazers refused (pets cannot be caged; grazers "
            "starve without grass). Caged animals do not "
            "path, breed or adopt. Make a cage: queue_job "
            "make_cage at a carpenter, build_furniture "
            "kind=Cage.",
        ],
        "example": {"unit_id": "unit_10206",
                    "building_id": "bldg_23"},
    },
    "unassign_cage": {
        "params": {
            "unit_id": "Tame animal unit id unit_<n>.",
        },
        "constraints": [
            "Removes the cage assignment; a dwarf releases "
            "the animal.",
        ],
        "example": {"unit_id": "unit_10206"},
    },
    "assign_restraint": {
        "params": {
            "unit_id": "Tame animal unit_<n>.",
            "building_id": "Built Chain bldg_<n> "
                           "(GET /v1/animals restraints).",
        },
        "constraints": [
            "Led in and chained there: a trained dog is a "
            "guard post. Pasture cleared; jail restraints "
            "and owned animals refused. Build: "
            "build_furniture kind=Chain.",
        ],
        "example": {"unit_id": "unit_10295",
                    "building_id": "bldg_22"},
    },
    "unassign_restraint": {
        "params": {"unit_id": "Tame animal unit_<n>."},
        "constraints": ["A dwarf releases it from the chain."],
        "example": {"unit_id": "unit_10295"},
    },
    "assign_work_animal": {
        "params": {
            "unit_id": "TRAINED_WAR/HUNTER animal unit_<n> "
                       "unowned.",
            "owner_id": "Citizen unit_<n> it will follow.",
        },
        "constraints": [
            "IRREVERSIBLE: no unassign; cannot be caged or "
            "slaughtered after, only pastured. Follows the "
            "owner into danger. Prefer a restraint guard "
            "post when it need not follow anyone.",
        ],
        "example": {"unit_id": "unit_10294",
                    "owner_id": "unit_10122"},
    },
    "forbid_clutch": {
        "params": {
            "building_id": "Built nest box id bldg_<n> "
                           "(GET /v1/animals nest_boxes).",
            "enable": "true forbids; false unforbids.",
        },
        "constraints": [
            "A forbidden clutch is not collected, so a "
            "fertilized clutch can hatch. Unforbid if it "
            "has not hatched in two seasons.",
        ],
        "example": {"building_id": "bldg_11",
                    "enable": True},
    },
    "set_fertilize": {
        "params": {
            "building_id": "Farm plot id bldg_<n>.",
            "enable": "true fertilizes seasonally; false off.",
        },
        "constraints": [
            "A PLANT-labor dwarf hauls potash bars each "
            "season (floor(tiles/4)+1; make_potash_from_ash "
            "at an ashery from ash). Fertilized tiles yield "
            "larger harvest stacks. No potash = no effect.",
        ],
        "example": {"building_id": "bldg_5", "enable": True},
    },
    "irrigate": {
        "params": {
            "x": "The rect's left edge (stone floor to muddy).",
            "y": "The rect's top edge.",
            "z": "The floor's z-level.",
            "width": "Rect width 1..10 (default 3).",
            "height": "Rect height 1..10 (default 3).",
            "wait": "Total seconds to wait for the brigade "
                    "(default 900).",
        },
        "constraints": [
            "Muddies stone floor by bucket brigade so a farm "
            "plot can build on it at full yield (soil needs no "
            "irrigation and is skipped). Needs, all checked "
            "before anything is written: open space above every "
            "dry stone tile (channel the level above — a pond "
            "zone on the floor cancels), a standable pour edge "
            "up there, a free bucket, and an active "
            "water_source zone over real water. One tile pours "
            "at a time; the pond zone is removed as each tile "
            "muddies and pouring aborts at 3/7 depth anywhere "
            "in or around the rect. Success is mud read back "
            "on every stone tile; then build_farm_plot.",
        ],
        "example": {"x": 87, "y": 94, "z": 53,
                    "width": 3, "height": 3},
    },
    "set_coffin_burial": {
        "params": {
            "building_id": "Built coffin id (bldg_<n>).",
            "allow_citizens": "Citizen burial (default true).",
            "allow_pets": "Pet burial (default false).",
        },
        "constraints": [
            "Built coffin buries nobody until enabled; "
            "HAUL_BODY dwarf hauls corpse in. Both flags "
            "false refused.",
        ],
        "example": {"building_id": "bldg_41",
                    "allow_citizens": True},
    },
    "designate_jail": {
        "params": {
            "building_id": "Built Chain/Cage id (bldg_<n>).",
        },
        "constraints": [
            "Sets is_room+justice; proven live. Cage must "
            "be metal.",
        ],
        "example": {"building_id": "bldg_9"},
    },
    "build_well": {
        "params": {
            "pos": "Verified well site (open space over water).",
        },
        "constraints": [
            "Needs block+empty bucket+chain+mechanism in "
            "stock; site re-verified over water >=3/7. Well "
            "rule makes parts/builds automatically.",
        ],
        "example": {"pos": [95, 95, 175]},
    },
    "build_pump": {
        "params": {
            "pos": "Input tile (operator stands there).",
            "direction": "Flow direction: north/south/east/west.",
        },
        "constraints": [
            "Block+pipe+corkscrew; intake >=2/7 below "
            "pos-dir, discharge pos+2dir.",
        ],
        "example": {"pos": [98, 109, 175],
                    "direction": "east"},
    },
    "operate_pump": {
        "params": {
            "building_id": "Built ScrewPump id (bldg_<n>).",
            "manual": "true starts manual pumping, false stops.",
        },
        "constraints": [
            "Check depths after — can flood.",
        ],
        "example": {"building_id": "bldg_41", "manual": True},
    },
    "create_burrow": {
        "params": {
            "burrow_name": "New burrow name, e.g. 'Shelter'. "
                           "Must not exist yet — no delete API.",
            "rect": "6 ints (x0, y0, z0, x1, y1, z1), one "
                    "z-level. Use a VERIFIED site from the "
                    "snapshot; never guess.",
            "assign_all_citizens": "Assign every citizen at once.",
            "citizen_ids": "Unit ids to assign, one unit_<n> "
                           "each; or assign_all_citizens, not both.",
            "limit_workshops": "Workshops inside use inside "
                               "materials only.",
        },
        "constraints": [
            "No suspended state in 0.47.05: assigned citizens "
            "are restricted at once; a burrow with no citizens "
            "restricts nobody until assignment or the civilian "
            "alert.",
        ],
        "example": {"burrow_name": "Shelter",
                    "rect": [90, 88, 175, 100, 98, 175],
                    "citizen_ids": ["unit_15196"]},
    },
    "retarget_burrow": {
        "params": {
            "burrow_name": "Existing burrow name to move.",
            "rect": "6 ints, one z-level; replaces ALL "
                    "tiles, id/alert/units stay.",
        },
        "constraints": [
            "Move a surface Shelter burrow underground.",
        ],
        "example": {"burrow_name": "Shelter",
                    "rect": [98, 95, 41, 100, 97, 41]},
    },
    "build_wall": {
        "params": {
            "pos": "3 ints [x, y, z] of the tile to wall.",
        },
        "constraints": [
            "Consumes one wood/boulder/block; waits for "
            "construction. Seals shelter doorway flanks.",
        ],
        "example": {"pos": [96, 96, 174]},
    },
    "remove_wall": {
        "params": {
            "pos": "3 ints [x, y, z] of the wall tile.",
        },
        "constraints": [
            "Designates removal and waits; lower any alert "
            "burrow excluding the tile first.",
        ],
        "example": {"pos": [97, 95, 174]},
    },
    "set_civilian_alert": {
        "params": {
            "burrow_name": "Burrow to confine all civilians to; "
                           "null lowers to Inactive.",
            "alert_name": "Alert name (default 'Shelter Alert').",
        },
        "constraints": [
            "Raising confines ALL civilians to the burrow. Lower "
            "(null) when the threat ends — while raised, nobody "
            "works outside.",
        ],
        "example": {"burrow_name": "Shelter"},
    },
    "trade_request_trader": {
        "params": {
            "broker_only": "True (default) calls the broker only; "
                           "False calls whoever is nearest.",
        },
        "constraints": [
            "Sets the depot flag at once, but a dwarf must still "
            "walk to the depot; trade_enter refuses until one "
            "arrives.",
        ],
        "example": {"broker_only": True},
    },
    "trade_move_goods": {
        "params": {
            "items": "List of {\"item_id\": int, \"count\": int "
                     "optional}. Get ids from the snapshot.",
        },
        "constraints": [
            "Creates the game's BringItemToDepot jobs: the goods "
            "are [PENDING] until haulers finish, then at the depot.",
            "Refuses forbidden, in-job, in-building, trader-owned "
            "and already-at-depot items before writing anything.",
        ],
        "example": {"items": [{"item_id": 4717}]},
    },
    "trade_enter": {
        "constraints": [
            "Needs exactly one depot, a caravan at it and a trader "
            "at it. A failed entry closes the screen again, so it "
            "never blocks the clock.",
        ],
        "example": {},
    },
    "trade_leave": {
        "constraints": [
            "Closes the trade screen (LEAVESCREEN) and verifies the "
            "focus left it. A failed confirm leaves the screen up, "
            "and it blocks later UI input — close it when done.",
        ],
        "example": {},
    },
    "trade_sell": {
        "params": {
            "items": "Fort goods to offer: {\"item_id\": int, "
                     "\"count\": int optional}.",
        },
        "constraints": [
            "The trade screen must be open (trade_enter). An id not "
            "on the fort's list is refused by name. Selection is "
            "verified from the screen; the trade is not confirmed.",
        ],
        "example": {"items": [{"item_id": 4717}]},
    },
    "trade_buy": {
        "params": {
            "items": "Caravan goods to take: {\"item_id\": int, "
                     "\"count\": int optional}.",
        },
        "constraints": [
            "The trade screen must be open (trade_enter). An id not "
            "on the merchant's list is refused by name. Selection "
            "is verified from the screen; the trade is not "
            "confirmed.",
        ],
        "example": {"items": [{"item_id": 9001}]},
    },
    "trade_confirm": {
        "params": {
            "sell": "The approved offer's fort goods (trade_sell "
                    "shape).",
            "buy": "The approved offer's caravan goods (trade_buy "
                    "shape).",
            "offer_approved": "Must be true: the agent approved "
                              "this named offer.",
        },
        "constraints": [
            "Game-committing. Refuses without offer_approved and "
            "when the screen selection does not match the offer "
            "exactly (an extra selected stack is a refusal).",
            "Success requires the game's trade_reply "
            "TradeAccepted and the sold goods gone from the depot; "
            "a counteroffer is a refusal, not a retry.",
            "A failed confirm leaves the screen open: call "
            "trade_leave before doing anything else.",
        ],
        "example": {"sell": [{"item_id": 4717}],
                    "buy": [{"item_id": 9001}],
                    "offer_approved": True},
    },
    "appoint_noble": {
        "params": {
            "noble": "Position: manager, broker, bookkeeper, "
                     "expedition_leader, militia_commander, sheriff, "
                     "hammerer or chief_medical_dwarf.",
            "unit": "The citizen's unit_<n> id.",
            "display": "X display of the game window; defaults "
                       "to DF_AGENT_DISPLAY.",
        },
        "constraints": [
            "Drives the nobles screen with keys (the only path "
            "that registers), so it needs the game window: no "
            "display is a refusal, never a guess at :99.",
            "Verified from the nobles screen read-back, including "
            "a replace; an insane candidate is refused before the "
            "screen opens.",
        ],
        "example": {"noble": "manager", "unit": "unit_5407"},
    },
    "activate_justice": {
        "params": {
            "display": "X display; defaults to DF_AGENT_DISPLAY.",
        },
        "constraints": [
            "Justice activates only when the status screen "
            "opens with a sheriff/captain seated; appointment "
            "alone never flips it. Already active: no-op. No "
            "officer: refusal. Jail cells first — a prison "
            "sentence with no cell downgrades to a beating.",
        ],
        "example": {},
    },
    "interrogate": {
        "params": {
            "unit": "The suspect's unit_<n> id.",
            "display": "X display; defaults to DF_AGENT_DISPLAY.",
        },
        "constraints": [
            "Needs an open case and a captain of the guard; "
            "can reveal a conspiracy. Never convicts.",
        ],
        "example": {"unit": "unit_5409"},
    },
}


def _type_name(annotation: Any) -> str:
    """A readable name for a parameter annotation."""
    if annotation is inspect.Parameter.empty:
        return "any"
    # tuple[int, ...] -> "tuple[int, ...]"; str | int -> "str | int".
    return str(annotation).replace("typing.", "")


def _job_materials_line() -> str:
    """The queue_job materials constraint, built from the same
    JOB_MATERIALS table the fail-fast check reads — so the catalog
    can never disagree with the implementation about what a job
    needs (general material awareness, 2026-11-27)."""
    from . import materials as _materials_mod
    parts = []
    for job in sorted(_materials_mod.JOB_MATERIALS):
        labels = " + ".join(
            r["label"] for r in _materials_mod.JOB_MATERIALS[job])
        parts.append(f"{job}: {labels}")
    return ("Materials per copy — the job fails fast when short, "
            "naming the gathering fix: " + "; ".join(parts) + ".")


# Query routes: read-only detail the snapshot only indexes (the
# model asks for them with the "query" pseudo-action, not POST
# /v1/actions). The wiki is the one the model needs most — it is
# how a model that knows nothing about DF learns how something
# works — and it was missing from the catalog entirely (2026-11-27:
# zero wiki uses in any M1 run), so the model never knew it was
# there. A query route is a GET with a query string, not an action
# call: {"action": "query", "kwargs": {"route": "/v1/wiki?q=..."}}.
QUERY_ROUTES: dict[str, dict[str, Any]] = {
    "wiki": {
        "route": "/v1/wiki?q=<question>",
        "about": ("Look up how Dwarf Fortress works in the local "
                  "wiki export (4,485 pages). Use it when you do "
                  "not know how something works or what to do "
                  "about an event — the briefing in the observation "
                  "already names the wiki pages for the event you "
                  "are facing."),
        "params": {
            "q": "The question, in plain words, e.g. "
                 "'how does brewing work'.",
            "mode": "search (fast keyword, default for a named "
                    "thing) or hybrid (best for vague questions).",
            "limit": "Max results (default 5).",
        },
        "constraints": [
            "A query does not count toward the 2-action limit, "
            "but do not query when the observation already "
            "answers the question.",
            "The search returns slugs + snippets; read the full "
            "page with GET /v1/wiki/<slug> when the snippet is "
            "not enough.",
        ],
        "example": {"route": "/v1/wiki?q=how does brewing work"},
    },
}


def describe(name: str) -> dict[str, Any] | None:
    """One action's description (None when the name is unknown).
    A 'task:<name>' name describes the composed task."""
    if name.startswith("task:"):
        return describe_task(name[len("task:"):])
    fn = ACTIONS.get(name)
    if fn is None:
        return None
    sig = inspect.signature(fn)
    params: dict[str, Any] = {}
    for pname, param in sig.parameters.items():
        if pname == "client":
            continue
        # Daemon-owned evidence, never model-supplied (like
        # "client"): suspend_job's known_jobs is the tick-start
        # job ids act() derives from the tick's observe state for
        # the stale-suspend already-gone reclassification. Listing
        # it would invite the model to forge the evidence — and
        # the compact catalog sits 30 chars under its cap at
        # baseline, so even the ~90-char entry drops an action
        # (live: unlock_door, 2026-12-06).
        if pname in ("known_jobs", "known_unit_jobs"):
            continue
        notes = NOTES.get(name, {}).get("params", {})
        params[pname] = {
            "type": _type_name(param.annotation),
            "required": param.default is inspect.Parameter.empty,
            **({"default": param.default}
               if param.default is not inspect.Parameter.empty else {}),
            **({"about": notes[pname]} if pname in notes else {}),
        }
    doc = inspect.getdoc(fn) or ""
    first_line = doc.splitlines()[0] if doc else ""
    notes = NOTES.get(name, {})
    constraints = list(notes.get("constraints", []))
    if name == "queue_job":
        constraints.append(_job_materials_line())
    return {
        "name": name,
        "about": first_line,
        "detail": doc,
        "params": params,
        "constraints": constraints,
        **({"example": notes["example"]} if "example" in notes else {}),
    }


def catalog() -> dict[str, Any]:
    """The whole catalog: every action, its parameters, its
    constraints, and an example call. Built from the code, so it
    cannot drift from what the harness actually does."""
    actions = [describe(name) for name in sorted(ACTIONS)]
    return {
        "actions": [a for a in actions if a is not None],
        "count": len(actions),
        "tasks": describe_tasks(),
        "query_routes": [QUERY_ROUTES[name]
                         for name in sorted(QUERY_ROUTES)],
        "how_to_call": (
            "POST /v1/actions/<name> with a JSON body of the "
            "parameters (the 'client' parameter is not yours). "
            "Every action returns "
            "{ok, reason, error_kind, fix, before, after, "
            "took_ms}. A failed action carries 'fix': the "
            "corrective action + what it needs. A composed task "
            "is called the same way, with the action name "
            "'task:<name>': the harness runs "
            "the whole chain and reports the outcome."),
        "note": (
            "This catalog is built from the harness code itself. "
            "If a parameter's legal values are listed in "
            "'constraints', use exactly those. Prefer a composed "
            "task over the raw action when one exists for the "
            "goal: 'task:brew' does the whole brew where 'queue_job brew' "
            "only queues it."),
    }


# The composed tasks (daemon.TASK_DEFS), as the model sees them.
# A task is one action name, 'task:<name>' (params: count, plus
# TASK_PARAMS where a task consumes more):
# the harness picks the workshop or plot and runs the whole chain.
# The 'about' line and the precondition come from the task's own
# implementation (daemon.run_task), not from the game's wiki — a
# task whose precondition is unmet fails fast and names it.
# The import is lazy (as in server.py): daemon.py is heavy and
# imports server.py at module level.
_TASK_NOTES: dict[str, dict[str, str]] = {
    "brew": {
        "about": ("Brew drink at a Still."),
        "needs": ("a Still workshop; 1 brewable plant + 1 empty "
                  "barrel or pot per brew (5 drink + 1 seed back)"),
    },
    "cook": {
        "about": "Cook meals via PrepareMeal manager order.",
        "needs": ("a Kitchen workshop; an appointed manager "
                  "(manager orders are never worked without "
                  "one); 1 cookable food stack per meal"),
    },
    "smelt_ore": {
        "about": "Smelt ore via SmeltOre manager order (4 bars).",
        "needs": ("a Smelter furnace; an appointed manager WITH "
                  "an office (orders sit unvalidated without one "
                  "on 20+ dwarf forts); 1 ore boulder + 1 fuel "
                  "per smelt"),
    },
    "make_weapon": {
        "about": "Forge a weapon via named MakeWeapon order.",
        "needs": ("a forge (anvil consumed); a manager WITH an "
                  "office; 1 bar + 1 fuel; a forge labor "
                  "(FORGE_WEAPON) on some dwarf"),
    },
    "make_bed": {
        "about": ("Make a bed at a Carpenter's workshop."),
        "needs": ("a Carpenter's workshop; 1 wood"),
    },
    "make_barrel": {
        "about": ("Make a barrel at a Carpenter's workshop."),
        "needs": ("a Carpenter's workshop; 1 wood"),
    },
    "make_slab": {
        "about": ("Make a memorial slab at a Mason's workshop."),
        "needs": ("a Masons workshop; 1 stone"),
    },
    "engrave_slab": {
        "about": ("Engrave a memorial slab at a Mason's workshop."),
        "needs": ("a Masons workshop; 1 slab in stock"),
    },
    "make_coffin": {
        "about": ("Make a stone coffin at a Mason's workshop. "
                  "Burial rule queues/places/enables "
                  "automatically. (A ConstructCoffin manager "
                  "order completes vacuously — never order it.)"),
        "needs": ("a Masons workshop; 1 stone; then "
                  "build_furniture Coffin + set_coffin_burial "
                  "+ HAUL_BODY labor"),
    },
    "make_stone_door": {
        "about": ("Make a stone door at a Mason's workshop. "
                  "Shelter route queues it automatically when "
                  "no carpenter/wood is available for the "
                  "shelter door."),
        "needs": "a Masons workshop; 1 stone",
    },
    "make_casket": {
        "about": ("Make a wooden casket at a Carpenter's "
                  "workshop (burial, same as make_coffin)."),
        "needs": ("a Carpenters workshop; 1 wood; then "
                  "build_furniture Coffin + set_coffin_burial "
                  "+ HAUL_BODY labor"),
    },
    "gather": {
        "about": "Gather surface plants (shrubs found for you).",
        "needs": "shrubs on the surface (the harness finds them)",
    },
    "farm": {
        "about": "Plant a farm plot (crop picked for light/season).",
        "needs": ("a built farm plot; seeds on hand for a crop "
                  "that grows there"),
    },
    "stock_drink": {
        "about": "Make a barrel, then brew (verified steps).",
        "needs": ("a Carpenters workshop; 1 wood; a Still "
                  "workshop; 1 brewable plant + 1 empty barrel"),
    },
    "drain_flood": {
        "about": "Drain the current flood via planned tunnel.",
        "needs": ("a flood the daemon has detected (slow-cadence "
                  "water scan); an executable drain step in the "
                  "flood response plan"),
    },
    "weave_cloth": {
        "about": ("Weave thread into cloth at a Loom."),
        "needs": "a Loom workshop; 1 thread in the fort",
    },
    "make_shoes": {
        "about": ("Make shoes at a Clothier's shop. One cloth "
                  "makes one pair."),
        "needs": "a Clothiers workshop; 1 cloth",
    },
    "make_shirt": {
        "about": ("Make a shirt at a Clothier's shop."),
        "needs": "a Clothiers workshop; 1 cloth",
    },
    "make_trousers": {
        "about": ("Make trousers at a Clothier's shop."),
        "needs": "a Clothiers workshop; 1 cloth",
    },
    "make_gloves": {
        "about": ("Make gloves at a Clothier's shop. One cloth "
                  "makes one pair."),
        "needs": "a Clothiers workshop; 1 cloth",
    },
    "make_helm": {
        "about": ("Make a cap at a Clothier's shop."),
        "needs": "a Clothiers workshop; 1 cloth",
    },
    "make_charcoal": {
        "about": ("Make charcoal at a wood furnace: 1 log makes "
                  "1 charcoal bar (smelter/forge fuel)."),
        "needs": "a WoodFurnace furnace; 1 wood",
    },
    "make_ash": {
        "about": ("Make ash at a wood furnace: 1 log makes 1 "
                  "ash bar (soap chain)."),
        "needs": "a WoodFurnace furnace; 1 wood",
    },
    "milk_creature": {
        "about": ("Milk a milk-ready animal at a farmer's "
                  "workshop: a bucket of milk. One job per "
                  "animal; a MakeCheese manager order "
                  "converts it to cheese. "
                  "ready again after ~20000 ticks."),
        "needs": ("a Farmers workshop; a bucket; a milk-ready "
                  "animal (GET /v1/animals milk_ready)"),
    },
    "shear_creature": {
        "about": ("Shear a shear-ready animal (sheep, llama, "
                  "alpaca) at a farmer's workshop for wool "
                  "thread."),
        "needs": ("a Farmers workshop; a shear-ready animal "
                  "(GET /v1/animals shear_ready)"),
    },
    "slaughter_animal": {
        "about": ("Slaughter a marked animal at a butcher's "
                  "shop: meat, fat, bone, hide. Mark first "
                  "with mark_slaughter; with a built shop "
                  "the game also queues this itself."),
        "needs": ("a Butchers workshop; an animal marked "
                  "with mark_slaughter"),
    },
    "construct_blocks_wood": {
        "about": ("Make wooden blocks at a Carpenter's "
                  "workshop: 1 log makes 4 blocks (ashery "
                  "build material without stone)."),
        "needs": "a Carpenters workshop; 1 wood",
    },
    "make_nest_box": {
        "about": ("Make a wooden nest box at a craftsdwarf's "
                  "workshop; place it with build_furniture "
                  "kind=NestBox so egg-layers can lay."),
        "needs": "a Craftsdwarfs workshop; 1 wood",
    },
    "geld_animal": {
        "about": ("Geld a marked male animal at a farmer's "
                  "workshop (mark_gelding first)."),
        "needs": ("a Farmers workshop; GELD labor; an animal "
                  "marked with mark_gelding"),
    },
    "make_potash_from_ash": {
        "about": ("Make potash at an ashery: 1 ash bar makes "
                  "1 potash bar (farm fertilizer; set_fertilize "
                  "on a plot)."),
        "needs": "an Ashery workshop; 1 ash bar",
    },
    "make_lye": {
        "about": ("Make lye at an ashery: 1 ash bar + 1 empty "
                  "bucket makes a bucket of lye (soap input; "
                  "surplus lye makes potash)."),
        "needs": ("an Ashery workshop; 1 ash bar; 1 empty "
                  "bucket. Potash from lye is a manager "
                  "order (MakePotashFromLye), not queue_job"),
    },
    "make_shoes_from_thread": {
        "about": "Weave cloth, then make shoes (verified steps).",
        "needs": ("a Loom workshop; 1 thread; a Clothiers "
                  "workshop; 1 cloth"),
    },
    "construct_quern": {
        "about": "Make a quern at a Carpenter's.",
        "needs": "a Carpenters workshop; 1 wood",
    },
    "construct_millstone": {
        "about": "Make a millstone at a Carpenter's.",
        "needs": "a Carpenters workshop; 1 wood",
    },
    "construct_mechanisms": {
        "about": "Make a mechanism at a Mechanic's.",
        "needs": "a Mechanics workshop; 1 wood",
    },
}


#: Kwargs a composed task actually consumes, beyond the optional
#: ``count`` every task takes. smelt_ore / make_weapon fail fast
#: without these (daemon._run_smelt_task /
#: _run_make_weapon_task) — the catalog used to claim params {}
#: for every task, so a model following the catalog could only
#: ever propose a smelt/weapon that refused for a missing kwarg
#: it was never told about (G6 audit). decision_llm's validator
#: allowlist must agree with this table; a test pins the two.
TASK_PARAMS: dict[str, dict[str, str]] = {
    "smelt_ore": {
        "ore_token": "req ore, e.g. GOLD",
        "product": "req bar, e.g. GOLD",
    },
    "make_weapon": {
        "mat_token": "req bar metal",
        "product": "req material",
        "item_subtype": "req int, 3=short sword",
    },
}


def describe_task(name: str) -> dict[str, Any] | None:
    """One composed task's description (None when unknown). The
    name is the task name WITHOUT the 'task:' prefix."""
    from .daemon import TASK_DEFS

    if name not in TASK_DEFS:
        return None
    notes = _TASK_NOTES.get(name, {})
    return {
        "name": f"task:{name}",
        "about": notes.get("about", f"Run the {name} task."),
        "params": {"count": "int 1-20, def 1",
                   **TASK_PARAMS.get(name, {})},
        "constraints": ([f"needs {notes['needs']}"]
                        if "needs" in notes else []),
    }


def describe_tasks() -> list[dict[str, Any]]:
    """Every composed task, in name order. Built from TASK_DEFS
    so the catalog cannot list a task the daemon cannot run."""
    from .daemon import TASK_DEFS

    return [d for d in (describe_task(n) for n in sorted(TASK_DEFS))
            if d is not None]
