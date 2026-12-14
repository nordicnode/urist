"""Verified action layer for the DF Agent Harness (phase 2).

Every action follows the same contract: read the world state **before**,
execute the mutation, then read the world state **after** through the
observation layer and check the postcondition. A success means "verified
in the game", never "command sent". On any failure the action stops at
the first failure with an honest blocking reason; there are no retries
anywhere in this module — a caller that wants to retry must re-read state
first and call :func:`act` again with fresh eyes.

Transport
---------
Mutations and targeted read-backs run as Lua helpers (``lua/act_*.lua``,
``lua/probe_*.lua``) over the existing :mod:`dfhack_rpc` transport via
``RunCommand("lua", ...)`` — the proven path from phase 1 — with one
exception: pause/unpause uses RFR ``GetPauseState``/``SetPauseState``,
because phase 1 verified that those stick (PROTOCOL.md §8). No other RFR
method offered a better call for the actions below: RFR has no
designation, order, labor or building API, and its ``SendDigCommand``
only covers the dig modes the Lua path already handles with a precise
read-back. The Lua helpers are written from scratch; their mechanisms
are documented per action in ``docs/ACTIONS.md`` and in each helper's
header comment.

Read-back
--------
Targeted probes (``probe_dig``, ``probe_plants``, ``probe_jobs_at``,
``probe_material``, ``probe_site``) read the same structs the game uses,
so a probe count is the state as the game sees it. Where a full observe
section is cheap and is the natural read-back (manager orders, buildings,
labors), the action uses :func:`dfagent_harness.observe.collect` for
that section instead of a new probe. See :func:`_read_section`.

Error model
-----------
``ActionResult.error_kind`` is one of:

* ``None`` — the action succeeded and its effect was observed.
* ``"precondition"`` — the action refused to run: the world was not in
  a state where the action could work (no trees in the area, no
  accessible material, site occupied, unknown name). Nothing was written.
* ``"transport"`` — the RPC call failed or the read-back was unavailable,
  so the outcome is *unknown*. The caller must re-read state before
  deciding anything; it must never assume the mutation did or did not
  happen.
* ``"verification"`` — the mutation ran but the effect was not observed
  on re-read (or the game rejected it, e.g. a construction job cancelled).
* ``"timeout"`` — an async effect (workshop construction, job spawn) did
  not appear within its bounded wait. The mutation itself may have taken
  effect; the caller must re-read state.
* ``"mark_consumed"`` — the game consumed a plant designation (the mark
  is gone) without creating a job and without gathering/felling
  anything: the plants are still standing unmarked, or dead shrubs
  rotted away. The work is undone; re-marking the same box would
  repeat it.

The daemon (phase 4) will call :func:`act`; see ``docs/ACTIONS.md``.
"""

from __future__ import annotations

import contextvars
import difflib
import math
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from dfhack_rpc import DFHackClient, DFHackError, TransportError
from dfhack_rpc.proto import CoreProtocol_pb2 as core
from dfhack_rpc.proto import RemoteFortressReader_pb2 as rfr

from . import farm_plan, observe
from .lua_source import load_lua_text
from . import trade_caravan
from .moods import (INSANE_MOOD_ID_TO_NAME, INSANE_MOOD_NAMES,
                    insane_mood_name)

__all__ = [
    "ActionResult",
    "ACTIONS",
    "DIG_MODES",
    "UNIT_LABORS",
    "WORKSHOP_CATALOG",
    "CONSTRUCTION_LABOR_BY_ITEM_TYPE",
    "WORKSHOP_CONSTRUCTION_LABORS",
    "JOB_SPECS",
    "FURNITURE_ITEMS",
    "NOBLE_POSITIONS",
    "act",
    "designate_dig",
    "designate_smooth",
    "designate_engrave",
    "designate_chop",
    "designate_gather",
    "manager_order_create",
    "manager_order_remove",
    "repair_itemdef_jobs",
    "repair_workshop_jobs",
    "build_workshop",
    "labor_toggle",
    "queue_job",
    "suspend_job",
    "resume_job",
    "build_farm_plot",
    "set_farm_crop",
    "set_kitchen_exclusion",
    "build_furniture",
    "deconstruct_building",
    "create_stockpile",
    "create_zone",
    "assign_pasture",
    "unassign_pasture",
    "mark_slaughter",
    "mark_gelding",
    "assign_training",
    "assign_cage",
    "unassign_cage",
    "assign_restraint",
    "unassign_restraint",
    "assign_work_animal",
    "forbid_clutch",
    "set_fertilize",
    "irrigate",
    "set_coffin_burial",
    "designate_jail",
    "build_well",
    "build_pump",
    "operate_pump",
    "trade_request_trader",
    "trade_move_goods",
    "trade_enter",
    "trade_leave",
    "appoint_noble",
    "activate_justice",
    "interrogate",
    "trade_sell",
    "trade_buy",
    "trade_confirm",
    "STOCKPILE_CATEGORIES",
    "ZONE_KINDS",
    "nobles",
    "get_paused",
    "set_paused",
]

_LUA_DIR = Path(__file__).resolve().parent / "lua"

#: CLI dig mode -> df.tile_dig_designation enum name ('clear' is special).
DIG_MODES: dict[str, str] = {
    "dig": "Default",
    "channel": "Channel",
    "ramp": "Ramp",
    "up-stair": "UpStair",
    "down-stair": "DownStair",
    "up-down-stair": "UpDownStair",
    "clear": "clear",
}

#: CLI dig mode -> df.job_type name of the job the game creates for
#: it (verified live 2026-11-26: a down-stair designation creates a
#: CarveDownwardStaircase job, NOT a Dig job — dig_to_completion used
#: to wait only for Dig/DigChannel, so it timed out on stairs/ramps
#: even though the dwarf dug the tile). The job types are the real
#: runtime enums (tests/fixtures/runtime-enums-0.47.05-r8.json).
DIG_JOB_TYPES: dict[str, str] = {
    "dig": "Dig",
    "channel": "DigChannel",
    "ramp": "CarveRamp",
    "up-stair": "CarveUpwardStaircase",
    "down-stair": "CarveDownwardStaircase",
    "up-down-stair": "CarveUpDownStaircase",
}

#: Workshop kind -> building definition. ``material`` is the df.item_type
#: whose accessible stock the precondition checks (see probe_material).
#: NOTE (phase 4, verified live 2026-11-26): the still accepts WOOD —
#: still #10 was built from a log with no stone in stock. The catalog
#: keeps the stone option too; the check passes when ANY listed
#: material is accessible.
WORKSHOP_CATALOG: dict[str, dict[str, Any]] = {
    "carpenter": {"type": "Workshop", "subtype": "Carpenters",
                  "width": 3, "height": 3, "material": "WOOD",
                  "materials": ["WOOD"]},
    "mason": {"type": "Workshop", "subtype": "Masons",
              "width": 3, "height": 3, "material": "BOULDER",
              "materials": ["BOULDER"]},
    "still": {"type": "Workshop", "subtype": "Still",
              "width": 3, "height": 3, "material": "BOULDER",
              "materials": ["BOULDER", "WOOD"]},
    # LP-26: a kitchen builds from stone OR wood (DF wiki 23a
    # Kitchen infobox: construction "Materials: 1 of Block
    # Stone Wood"; the still, the same class of food workshop,
    # was proven wood-buildable live 2026-11-26). The wood
    # build itself is UNVERIFIED live for the kitchen
    # specifically — the live-proof bar names it. The
    # materials.py WORKSHOP_MATERIALS row changes with this one.
    "kitchen": {"type": "Workshop", "subtype": "Kitchen",
                "width": 3, "height": 3, "material": "BOULDER",
                "materials": ["BOULDER", "WOOD"]},
    # LP-26: craft relief — a CraftObject need is satisfied by
    # making a craft, which needs this workshop. Stone or wood
    # (same shape as the still, proven live 2026-11-26 for
    # wood); the workshop subtype is "Craftsdwarfs"
    # (tostring(df.workshop_type[...]), runtime enums).
    "craftsdwarf": {"type": "Workshop", "subtype": "Craftsdwarfs",
                    "width": 3, "height": 3, "material": "BOULDER",
                    "materials": ["BOULDER", "WOOD"]},
    # R2-17 mood workshops: the workshops a strange mood can claim
    # (moods.WORKSHOP_SUBTYPE_TO_KIND). Stone first, wood second —
    # the game accepts both for these except the magma forge, which
    # must be magma-safe (stone only; a wooden magma forge would
    # burn). Furnace note: glassfurnace is a Furnace, not a
    # Workshop — act_build.lua does a type-aware subtype lookup.
    # FIRE-SAFE RULE (R2-20, live 2026-12-04, this track): every
    # Furnace — and the forge, a Workshop — must be built from a
    # FIRE-SAFE material (wiki Furnace / Fire-safe pages: "Every
    # furnace-type workshop must be built from fire-safe
    # materials"; only nether-cap wood is fire-safe and the game
    # does not recognise it as a building material). The old
    # comment here blamed the R2-17 glass-furnace cancels on the
    # probed wood species having "no reachable log left" — WRONG:
    # the loom builds from pecan at the same site while a wood
    # furnace with byte-identical job_items cancels "Needs pecan
    # wood item", and a no-filter furnace cancels too. The game's
    # ConstructBuilding item lookup rejects non-fire-safe material
    # for furnaces at construction time (placement never refuses).
    # So NO furnace or forge row may offer WOOD: stone only until
    # a metal-bar/block route is proven. The mason's stone build
    # is done: the wood furnace #13 built from a limestone
    # boulder live 2026-12-04.
    "jeweler": {"type": "Workshop", "subtype": "Jewelers",
                "width": 3, "height": 3, "material": "BOULDER",
                "materials": ["BOULDER", "WOOD"]},
    "forge": {"type": "Workshop", "subtype": "MetalsmithsForge",
              "width": 3, "height": 3, "material": "BOULDER",
              "materials": ["BOULDER"]},
    "magmaforge": {"type": "Workshop", "subtype": "MagmaForge",
                   "width": 3, "height": 3, "material": "BOULDER",
                   "materials": ["BOULDER"]},
    "loom": {"type": "Workshop", "subtype": "Loom",
             "width": 3, "height": 3, "material": "BOULDER",
             "materials": ["BOULDER", "WOOD"]},
    # r2-21 (farming Phase 1): the farmer's workshop is the
    # industrial-crop gate (pig tail thread, sweet pod syrup,
    # quarry bush leaves) — the season plan only plants those
    # crops when this workshop exists, so the fort needs a build
    # route for it. Stone or wood, like the still (same class of
    # food workshop); the build itself is proven live on the
    # r2-21 scratch fort.
    "farmers": {"type": "Workshop", "subtype": "Farmers",
                "width": 3, "height": 3, "material": "BOULDER",
                "materials": ["BOULDER", "WOOD"]},
    "glassfurnace": {"type": "Furnace", "subtype": "GlassFurnace",
                     "width": 3, "height": 3, "material": "BOULDER",
                     "materials": ["BOULDER"]},
    # R2-20 industries: smelter + kiln — Furnaces, so the
    # fire-safe rule applies (stone only, never wood; proven by
    # the wood-furnace cancels + the stone build, 2026-12-04).
    # The design doc's "fire-safe stone" is the build material;
    # WHICH stones count (non-economic) is settled live per
    # build — limestone (a flux stone) built the wood furnace,
    # so the lookup does not exclude flux.
    "smelter": {"type": "Furnace", "subtype": "Smelter",
                "width": 3, "height": 3, "material": "BOULDER",
                "materials": ["BOULDER"]},
    "kiln": {"type": "Furnace", "subtype": "Kiln",
             "width": 3, "height": 3, "material": "BOULDER",
             "materials": ["BOULDER"]},
    # R2-20 industries: ashery — a Workshop, but its build
    # material is BLOCKS, not logs or boulders (proven live by
    # the design track: "Needs oaken blocks"). Blocks come from
    # the mason's workshop (1 boulder -> 4 blocks); until blocks
    # exist the build fails fast naming them.
    "ashery": {"type": "Workshop", "subtype": "Ashery",
               "width": 3, "height": 3, "material": "BLOCKS",
               "materials": ["BLOCKS"]},
    # R2-20 industries (docs/integrations/INTEGRATION-R2-20.md): the wood furnace
    # is the fuel bootstrap — 1 unit of FIRE-SAFE material (stone;
    # see the fire-safe rule above). WOOD is NOT an alternative:
    # a wood furnace built from ordinary wood cancels live
    # ("Needs pecan wood item", 2026-12-04, this track) because
    # the game's furnace construction lookup rejects non-fire-safe
    # material. The design doc's "WOOD (log)" build material was
    # wrong; the wiki infobox says "Fire-safe building material
    # (non-economic)".
    "woodfurnace": {"type": "Furnace", "subtype": "WoodFurnace",
                    "width": 3, "height": 3, "material": "BOULDER",
                    "materials": ["BOULDER"]},
    "butcher": {"type": "Workshop", "subtype": "Butchers",
                "width": 3, "height": 3, "material": "BOULDER",
                "materials": ["BOULDER", "WOOD"]},
    # Fishery (fishery-route track, 2026-12-12): subtype is the
    # live df.workshop_type name (fixture workshop_types[14] ==
    # "Fishery"). Stone first, wood second, same shape as the
    # butcher/tanner entries; the build is proven live in
    # proof/fishery-route/PROOF.md.
    "fishery": {"type": "Workshop", "subtype": "Fishery",
                "width": 3, "height": 3, "material": "BOULDER",
                "materials": ["BOULDER", "WOOD"]},
    "tanner": {"type": "Workshop", "subtype": "Tanners",
               "width": 3, "height": 3, "material": "BOULDER",
               "materials": ["BOULDER", "WOOD"]},
    "bowyer": {"type": "Workshop", "subtype": "Bowyers",
               "width": 3, "height": 3, "material": "BOULDER",
               "materials": ["BOULDER", "WOOD"]},
    "mechanic": {"type": "Workshop", "subtype": "Mechanics",
                 "width": 3, "height": 3, "material": "BOULDER",
                 "materials": ["BOULDER", "WOOD"]},
    "clothier": {"type": "Workshop", "subtype": "Clothiers",
                 "width": 3, "height": 3, "material": "BOULDER",
                 "materials": ["BOULDER", "WOOD"]},
    # R2-19 clothing chain (docs/CLOTHING.md §2.3/§9): the
    # remaining chain workshops. Subtypes are the live
    # df.workshop_type names (runtime enums). Stone first, wood
    # second, same shape as the loom/clothier/tanner entries
    # above; a kind that rejects a material live fails loud
    # with the game's error and the list is corrected, never
    # silently narrowed (R2-17 precedent). The dyer's shop
    # also needs a barrel and a bucket to build (wiki Dyer's
    # shop page) — the game takes those from stock at build
    # time — but the dyer does NOT build via the harness on
    # this fort (2026-12-04: mat-NONE placement, the job sits
    # unclaimed with 8 empty barrels and 3 empty buckets in
    # stock; see CLOTHING.md §6.2). Do not claim it does.
    "leatherworks": {"type": "Workshop", "subtype": "Leatherworks",
                     "width": 3, "height": 3, "material": "BOULDER",
                     "materials": ["BOULDER", "WOOD"]},
    "dyer": {"type": "Workshop", "subtype": "Dyers",
             "width": 3, "height": 3, "material": "BOULDER",
             "materials": ["BOULDER", "WOOD"]},
    # Quern/millstone (2026-12-04, this track, live on the
    # scratch fort): these do NOT build from raw stone/wood.
    # The construction consumes a FURNITURE item — a quern
    # (item_type QUERN) or a millstone (MILLSTONE) — and the
    # job demands one of the SAME material the placement
    # passed. Passing wood (the old BOULDER/WOOD list) made
    # the game cancel with "Needs pecan wood quern" even
    # though a quern was in stock, because the quern on hand
    # was made of a different wood (mat_index 197, not pecan
    # 167). So the material list names the furniture item
    # itself: build_workshop probes it with probe_material.lua
    # (which returns the most numerous accessible item's
    # material) and passes THAT as the filter, so the job's
    # demand matches the item in stock. The millstone build also
    # needs a mechanism in stock (game cancel "Needs
    # mechanisms", pre-crash fort) — the mechanism is a second
    # job item the game takes itself, not the placement
    # material, so it is a precondition in materials.py, not
    # in this list.
    "quern": {"type": "Workshop", "subtype": "Quern",
              "width": 3, "height": 3, "material": "QUERN",
              "materials": ["QUERN"]},
    "millstone": {"type": "Workshop", "subtype": "Millstone",
                  "width": 3, "height": 3, "material": "MILLSTONE",
                  "materials": ["MILLSTONE"]},
}

#: Build material (df.item_type, as probe_material.lua returns it)
#: -> the df.unit_labor a dwarf needs to work the workshop's
#: ConstructBuilding job. The labor is MATERIAL-determined, not
#: workshop-type-determined. Grounding (VG-33, SUPERSEDED by
#: VG-55 — the wiki claims below are what the game was assumed
#: to do; live 2026-12-02 on Udibendok a labor-less dwarf built
#: workshops #21-#24, so no labor gates ConstructBuilding
#: uptake and this map no longer guards any build):
#:
#: * DF wiki, Building designer (v0.34, the mechanic is unchanged
#:   in 0.47.05): a building is built in two stages — the first by
#:   the architect when one is required, the second "by a mason
#:   (if the building built from stone, stone blocks, or glass
#:   blocks), a carpenter (if it is built from logs or wood
#:   blocks), or a metalsmith (if it is built from metal bars,
#:   blocks, or metal ores)".
#: * DF wiki, Workshop: "you must have a dwarf with the
#:   appropriate labor enabled to build the workshop... For
#:   instance, to build a carpenter's workshop, you must have a
#:   dwarf with the 'Carpentry' labor enabled."
#: * In-repo: docs/CERAMICS.md §6.1 — "Construction labor is
#:   Masonry for stone, or Blacksmithing, Weaponsmithing,
#:   Armoring, or Metalcrafting for metal (Kiln page)"; the
#:   catalog already claimed "a dwarf with the matching labor"
#:   for build_workshop / build_depot without enforcing it.
#: * Live (VG-33, 2026-11-30 ~13:20 UTC): a wood craftsdwarf's
#:   workshop (#22) sat at construction_stage 0 with its
#:   ConstructBuilding job pending for the full 120 s timeout
#:   while the sole citizen held neither CARPENTRY nor MASON —
#:   read then as a labor gate; VG-55 re-reads it as an idle
#:   boundary (the sole citizen never went idle, VG-34).
#: * Both tokens are in the fixture unit_labors
#:   (tests/fixtures/runtime-enums-0.47.05-r8.json).
#:
#: The map covers only the materials WORKSHOP_CATALOG offers
#: (BOULDER, WOOD) — no workshop builds from metal, so there is
#: no BAR row; build_depot's metal case is the same shape but a
#: separate action and is NOT covered here (see INTEGRATION.md).
#: An unmapped material reads as no step (fail open, old
#: behaviour) rather than blocking a build the map cannot judge.
#: The suspended_job.py claim that ConstructBuilding "has no
#: labor gate" was corrected by VG-33 and corrected BACK by
#: VG-55 (2026-12-02, live Udibendok: a labor-less dwarf built
#: workshops #21-#24) — it has no labor gate after all, and
#: build_workshop no longer fails fast on a missing labor. The
#: map survives only for the stress-relief labor-enable steps,
#: which enable the construction labor as a sequencing step
#: before a relief build (the build would proceed without it);
#: survival.CONSTRUCTION_LABORS, the planner-side set, is gone.
#:
#: Correction (forge-anvil track, live 2026-12-04, fresh scratch
#: fort): the "no labor gate" conclusion above is too broad.
#: VG-55 checked only CARPENTER / MASON / BUILD_CONSTRUCTION
#: (the MATERIAL labors). The forge's ConstructBuilding job sat
#: unclaimed 15+ min with MASON only and was claimed 20 s after
#: FORGE_WEAPON was enabled, so a workshop's OWN construction
#: labor (the forge's forge labor) DOES gate the build. The material-labor part of VG-55 stands;
#: the blanket "no labor gate" does not.
#: Correction (build-workshop-timeout track, live 2026-12-06,
#: fresh scratch fort, pristine 337-04-08 state, 3 reproductions):
#: the clothier's shop is the same shape — its ConstructBuilding
#: job is claimable only by a CLOTHESMAKER holder; the sole holder
#: claimed it 3/3, after ~9.5k game ticks idle, then ~4k ticks to
#: walk over and build (~13.7k ticks total), while the
#: craftsdwarf's workshop on the same fort built in <15 s with
#: 20+ eligible dwarves. The grounded own-labor map is
#: WORKSHOP_CONSTRUCTION_LABORS below; VG-55 holds for the
#: craftsdwarf's workshop, not for the clothier's shop or the forge.
CONSTRUCTION_LABOR_BY_ITEM_TYPE: dict[str, str] = {
    "BOULDER": "MASON",
    "WOOD": "CARPENTER",
}

#: Workshop kind -> the df.unit_labor(s) a dwarf needs to claim that
#: workshop's ConstructBuilding job (the workshop's OWN construction
#: labor — NOT the material labor, which VG-55 proved does not gate:
#: a labor-less dwarf built craftsdwarf's workshops #21-#24 on
#: Udibendok). Live-grounded only; an unmapped kind reads as no
#: gate (fail open, old behaviour) until a live run grounds it —
#: never assume a mapping from the wiki or the workshop's name.
#:
#: * clothier -> CLOTHESMAKER (build-workshop-timeout track, live
#:   2026-12-06, fresh scratch fort, pristine 337-04-08 state,
#:   3 reproductions): the sole CLOTHESMAKER holder claimed the
#:   job 3/3 after ~9.5k game ticks idle, then ~4k ticks to walk
#:   over and build (~13.7k ticks total); the craftsdwarf control
#:   on the same fort built in <15 s with 20+ eligible dwarves.
#: * forge -> FORGE_WEAPON / FORGE_ARMOR / FORGE_FURNITURE /
#:   METAL_CRAFT (forge-anvil track, live 2026-12-04, fresh
#:   scratch fort): the forge's job sat unclaimed 15+ min with
#:   MASON only, claimed 20 s after FORGE_WEAPON was enabled
#:   (METALWORKING.md §6.2, wiki Metalsmith's forge infobox).
#:   FORGE_WEAPON is the labor the planner enables first: it is
#:   the one proven live to unstick the job.
#: * workshop-construction-labors-map track, live 2026-12-06, fresh
#:   scratch fort, pristine 337-04-08 state (proof/workshop-
#:   construction-labors-map/PROOF.md): each entry grounded the same
#:   way — phase A with the labor off on every sane holder expired
#:   unclaimed (~3.2k ticks), then phase B with the labor enabled on
#:   one idle citizen claimed the job and the workshop built to
#:   stage 3. Claim tick offsets (phase B): carpenter CARPENTER
#:   (Bembul #13525, +500), kitchen COOK (Kib #13524, +3381),
#:   craftsdwarf WOOD_CRAFT (Bembul #13525, +477 — placement used
#:   stone, yet WOOD_CRAFT gated it: the labor is the workshop's
#:   own, not the material's), loom WEAVER (Kib #13524, +505),
#:   bowyer BOWYER (Kib #13524, +501), tanner TANNER (Kib #13524,
#:   +1390), leatherworks LEATHER (Kib #13524, +419), jeweler
#:   CUT_GEM (Kib #13524, +437; ENCRUST_GEM untested), mason MASON
#:   (Bembul #13525, +418), mechanic MECHANIC (Kib #13524, +329;
#:   phase-B wait was interrupted by an outpost-liaison meeting
#:   textviewer freezing the game, resolved programmatically via
#:   dialogs.resolve_topicmeeting; build finished stage 3 after).
#:   Deliberately unmapped (VG-55, a labor-less dwarf built it):
#:   still (Cog #5075), farmers (Iden #685), butcher (Tekkud
#:   #12518), ashery (Lor #8586). Ungroundable on this fort:
#:   dyer (mat NONE with stone and wood both — the building never
#:   takes a material, pre-existing Dec-04 issue), magmaforge
#:   (placed with diorite, job cancelled "Needs diorite item" —
#:   no magma on this fort, so it cannot complete here).
WORKSHOP_CONSTRUCTION_LABORS: dict[str, tuple[str, ...]] = {
    "clothier": ("CLOTHESMAKER",),
    "forge": ("FORGE_WEAPON", "FORGE_ARMOR", "FORGE_FURNITURE",
              "METAL_CRAFT"),
    "carpenter": ("CARPENTER",),
    "kitchen": ("COOK",),
    "craftsdwarf": ("WOOD_CRAFT",),
    "loom": ("WEAVER",),
    "bowyer": ("BOWYER",),
    "tanner": ("TANNER",),
    "leatherworks": ("LEATHER",),
    "jeweler": ("CUT_GEM",),
    "mason": ("MASON",),
    "mechanic": ("MECHANIC",),
}

#: Queueable workshop jobs (phase 4). Workshop item jobs are REACTIONS
#: in 0.47.05 (see the reaction catalog probed live 2026-11-26:
#: df.reaction.find(44) == BREW_DRINK_FROM_PLANT; MAKE WOODEN BED == 2).
#: ``job_type`` 211 is CustomReaction; ``reaction_name`` selects the
#: reaction. Plain jobs (PrepareMeal, MakeBarrel) need no reaction.
#: ``skill`` is the labor-relevant skill (informational).
JOB_SPECS: dict[str, dict[str, Any]] = {
    # Still (needs a brewable plant + an empty barrel per job).
    "brew": {"job_type": 211, "reaction_name": "BREW_DRINK_FROM_PLANT",
             "skill": "BREWING"},
    "brew_fruit": {"job_type": 211,
                   "reaction_name": "BREW_DRINK_FROM_PLANT_GROWTH",
                   "skill": "BREWING"},
    # Kitchen. Plain job PrepareMeal (115). NO job_items on
    # purpose — direct PrepareMeal jobs do NOT cook, whatever
    # job_items they carry (live 2026-12-04, this track, scratch
    # fort): bare, 1 placeholder, 2 placeholders, specific
    # ingredients, +by_manager, +order_id all ran their timer and
    # vanished with zero item-level change, while manager-order
    # jobs cooked in the same windows (a raw stack became a FOOD
    # stack each time). The manager job's shape — one placeholder
    # job_item, item_type -1, mat -1/-1, quantity 1 — is NOT the
    # working direct-job shape: the structs are identical except
    # order_id/by_manager, and copying those onto a direct job
    # does not make it cook. Do NOT re-add a placeholder here;
    # it would pass the postcondition's items check while the
    # game produces nothing. Cook routes through manager orders
    # instead (task:cook + the planner cook step, 2026-12-04):
    # one raw food stack per meal, needs an appointed manager, a
    # kitchen, and the COOK labor. The spec stays so queue_job
    # keeps rejecting unknown jobs the same way and the disproof
    # stays recorded — the catalog steers the model away from
    # queue_job cook, and the task/planner never emit it.
    "cook": {"job_type": 115, "reaction_name": None, "skill": "COOK",
             "manager_order_only": "PrepareMeal"},
    # Smelter (plain SmeltOre job 90). Ground truth (live 2026-12-04,
    # smelt-ore track, scratch fort, job #1271 dumped — see
    # docs/ADVANCED_MECHANICS.md §9): the WORKING job is
    # manager-created (by_manager, order_id set) with mat_type 0 /
    # mat_index the ore's 0-based raws.inorganics index, and two
    # job_items — [BOULDER, mat 0/<ore>, qty 1] + [BAR, mat 7
    # (COAL), mat_index -1, qty 1] — metal_ore -1 and
    # reaction_id/reagent_index -1 on both. (The live job's
    # reaction_name reads "" — the game's empty marker for "no
    # reaction" — which the harness records as None, the plain-job
    # marker, like cook.) One boulder + one fuel smelts to FOUR
    # bars (gold: 1 native-gold boulder + 1 charcoal -> 4 gold
    # bars, "Smelt native gold Ore (1) has been completed"). NO
    # job_items here on purpose: the direct queue_job path is
    # DISPROVED for SmeltOre — four direct shapes (ore+fuel,
    # reversed, metal_ore=1, ore-only) all consumed the inputs
    # and produced no bar (r2-20), and a BARE manager order is no
    # better: it dispatches as "Smelt unknown material Ore",
    # completes vacuously, and eats 1 fuel + 1 arbitrary boulder
    # (a hornblende) with no bar. Smelt routes through a
    # MATERIAL-SPECIFIC manager order instead (task:smelt_ore +
    # the planner smelt rule): manager_order_create with ore_token
    # (resolved live to the ore's index), needs an appointed
    # manager WITH an office (orders sit unvalidated without one
    # on forts with 20+ dwarves), a smelter, ore on hand, and fuel.
    # The spec stays so queue_job keeps rejecting unknown jobs the
    # same way and the disproof stays recorded — the catalog steers
    # the model away from queue_job smelt_ore, and the task/planner
    # never emit it.
    "smelt_ore": {"job_type": 90, "reaction_name": None, "skill": "SMELT",
                  "manager_order_only": "SmeltOre"},
    # MakeWeapon (97) is a MATERIAL-DERIVED product like SmeltOre:
    # the direct queue_job path is UNPROVEN (never attempted — the
    # manager order worked first try, live 2026-12-04, and the
    # smelt precedent says material-derived products fail direct),
    # so the spec carries NO job_items and the task routes through
    # a NAMED manager order (task:make_weapon). The ground truth
    # is job #266 dumped live (docs/ADVANCED_MECHANICS.md §9):
    # a named order (MakeWeapon, mat_type 0, mat_index 1 GOLD,
    # item_type WEAPON, item_subtype 3 short sword) dispatched a
    # job carrying exactly two items — [BAR GOLD 150] + [BAR COAL
    # 1 fuel] — claimed by a FORGE_WEAPON dwarf and finished in
    # ~25 s as a gold short sword (id 1703, quality 1). A BARE
    # order (item_subtype -1) is refused by manager_order_create:
    # two identical SIGABRTs (rb_bug + viewscreen_overlay) hit
    # ~60 s after unpausing with one pending, while an idle
    # control survived 211 s — correlation, causation unproven.
    "make_weapon": {"job_type": 97, "reaction_name": None,
                    "skill": "FORGE_WEAPON",
                    "manager_order_only": "MakeWeapon"},
    # Carpenter (one log per job).
    "make_bed": {"job_type": 211, "reaction_name": "MAKE WOODEN BED",
                 "skill": "CARPENTRY"},
    "make_table": {"job_type": 211, "reaction_name": "MAKE WOODEN TABLE",
                   "skill": "CARPENTRY"},
    "make_chair": {"job_type": 211, "reaction_name": "MAKE WOODEN CHAIR",
                   "skill": "CARPENTRY"},
    "make_door": {"job_type": 211, "reaction_name": "MAKE WOODEN DOOR",
                  "skill": "CARPENTRY"},
    "make_barrel": {"job_type": 211, "reaction_name": "MAKE WOODEN BARREL",
                    "skill": "CARPENTRY"},
    "make_bucket": {"job_type": 211, "reaction_name": "MAKE WOODEN BUCKET",
                    "skill": "CARPENTRY"},
    # Mason (LP-13, 2026-11-29): memorial slabs for ghosts. Plain
    # job types (slab.SLAB_JOB_SPECS), NOT CustomReaction — same
    # shape as cook (job_type 115). ConstructSlab 212, EngraveSlab
    # 213: LIVE values, probed 2026-12-01 (df.job_type forward
    # lookup); the runtime-enums fixture said 209/210 and trusting
    # it queued BringCrutch jobs instead of slabs for days.
    # job_items (2026-12-03, this track): a plain job gets NO
    # job_items from act_job.lua unless the spec carries them, and
    # a bare ConstructSlab runs its timer and vanishes producing
    # nothing — 8 queued on the scratch fort, 0 slabs, stone
    # untouched. One BOULDER, any stone (mat -1), is what the
    # q-menu job carries; without it the slab step of the
    # prerequisite chain can never complete.
    "make_slab": {"job_type": 212, "reaction_name": None,
                  "skill": "MASONRY",
                  "job_items": [{"item_type": "BOULDER",
                                 "quantity": 1,
                                 "mat_type": -1, "mat_index": -1}]},
    # EngraveSlab 213: the same bare-plain defect as make_slab
    # (2026-12-04, this track, live on the scratch fort): a bare
    # job vanishes in under 20 s and the slab stays blank
    # (engraving_type -1, description empty). The game's own job
    # — caught from a manager order, before any worker claimed
    # it — carries exactly ONE job_item, item_type SLAB (86), mat
    # -1/-1, quantity 1, and that job engraved the slab
    # (engraving_type -1 -> 0, description 'In memory of...').
    "engrave_slab": {"job_type": 213, "reaction_name": None,
                     "skill": "DETAILSTONE",
                     "job_items": [{"item_type": "SLAB",
                                    "quantity": 1,
                                    "mat_type": -1, "mat_index": -1}]},
    # Coffin/casket (G1/VG-37 burial route): ConstructCoffin
    # 73 (live re-probed 2026-12-12). The manager-order route
    # is DISPROVED live (2026-12-12, burial live proof): a bare
    # ConstructCoffin order dispatched, completed as "Construct
    # unknown material Coffin", and produced NO coffin item;
    # an order naming the material (oak 420:197) also vanished
    # with no coffin — the SmeltOre unknown-material trap.
    # Direct queue_job with the material as job_item is the
    # make_slab shape: stone coffin at the mason (BOULDER,
    # MASONRY), wood casket at the carpenter (WOOD, CARPENTRY).
    # Two specs because the workshop decides the material —
    # job_items_alternatives picks by stock, not by workshop.
    "make_coffin": {"job_type": 73, "reaction_name": None,
                    "skill": "MASONRY",
                    "job_items": [{"item_type": "BOULDER",
                                   "quantity": 1,
                                   "mat_type": -1, "mat_index": -1}]},
    "make_casket": {"job_type": 73, "reaction_name": None,
                    "skill": "CARPENTRY",
                    "job_items": [{"item_type": "WOOD",
                                   "quantity": 1,
                                   "mat_type": -1, "mat_index": -1}]},
    # Stone door at the mason (seal-limits): ConstructDoor 69
    # (live df.job_type, probed 2026-12-13), the make_coffin
    # direct-queue shape. The shelter route's door rebuild
    # waited on carpenter recovery when a destroyer smashed
    # both the shelter door and the carpenter's workshop
    # (seal-hardening honest limit); a mason + 1 stone makes
    # the same seal. Wooden make_door stays first choice.
    "make_stone_door": {"job_type": 69, "reaction_name": None,
                        "skill": "MASONRY",
                        "job_items": [{"item_type": "BOULDER",
                                       "quantity": 1,
                                       "mat_type": -1,
                                       "mat_index": -1}]},
    # R2-16 Cage: MakeCage 120 (live df.job_type, re-probed
    # 2026-12-12). Wooden cage at the carpenter from 1 log, the
    # make_casket direct-queue shape (job_items carry the
    # material; a bare plain job produces nothing). This is the
    # missing half of the Cage restraint route: FURNITURE_ITEMS
    # listed Cage since the Chain proof, but no job spec could
    # produce a cage item, so build_furniture Cage could only
    # ever fail its precondition.
    "make_cage": {"job_type": 120, "reaction_name": None,
                  "skill": "CARPENTRY",
                  "job_items": [{"item_type": "WOOD",
                                 "quantity": 1,
                                 "mat_type": -1, "mat_index": -1}]},
    # RR4-2 metal cage: same MakeCage 120 at the forge. A jail
    # cage must be metal (wooden ineligible, r2-16-dungeon), but
    # make_cage only ever makes the wooden one — this is the
    # production route. Manager-order ONLY, the make_chain
    # shape: the order names its metal (ore_token, e.g. "IRON")
    # and dispatches at the forge consuming 3 bars of that
    # metal + 1 fuel (wiki Cage: three bars; live-proved
    # proof/rr4-2-metal-cage). Skill BLACKSMITH (labor
    # FORGE_FURNITURE). A bare MakeCage order is refused by
    # manager_order_create: unnamed it cannot name a metal, so
    # it can never be the jail cage this route exists for —
    # wooden cages go through queue_job make_cage instead.
    "make_metal_cage": {"job_type": 120, "reaction_name": None,
                        "skill": "BLACKSMITH",
                        "manager_order_only": "MakeCage"},
    # LP-26: a stone craft at the craftsdwarf's workshop (plain
    # job MakeCrafts, fixture job_types[83] == live 83 — the
    # fixture is indexed by live value since the 2026-12-04
    # re-derivation; before that it drifted (PrepareMeal fixture
    # 114 vs live 115, PullLever fixture 147 vs live 149), so the
    # live-proof bar reads the queued job's TYPE NAME back from
    # the jobs list (jobs.lua emits the live name);
    # postcondition matches plain jobs by name for exactly this
    # reason. Skill STONECRAFT
    # (enums job_skills); labor STONE_CRAFT. A bare MakeCrafts
    # job carries no material and never produces a craft
    # (2026-12-04, this track, live on the scratch fort: the
    # harness-bare job vanished in ~40 s with 0 crafts, and the
    # game's own manager-created job — which is ALSO bare, the
    # order carrying no material — sat "working" 5000+ ticks with
    # 0 crafts). The material is one item, chosen at queue time
    # from what is actually on hand: job_items_alternatives, in
    # preference order, resolved by queue_job against the same
    # stocks the fail-fast just read (stone first, else wood —
    # the same order as materials.JOB_MATERIAL_ALTERNATIVES, and
    # the drift test in test_actions.py keeps the two in step).
    # Live-proved 2026-12-04: a WOOD job_item makes 2 oak crafts
    # per job (SCEPTER + BRACELET from one clean job, CROWN +
    # RING from the first); a BOULDER job_item makes 3 stone
    # crafts per job (RING x2 + AMULET, stone 8 -> 7).
    "make_craft": {"job_type": 83, "reaction_name": None,
                   "skill": "STONECRAFT",
                   "job_items_alternatives": [
                       {"stock": "stone_units", "per_job": 1,
                        "items": [{"item_type": "BOULDER",
                                   "quantity": 1,
                                   "mat_type": -1, "mat_index": -1}]},
                       {"stock": "wood_units", "per_job": 1,
                        "items": [{"item_type": "WOOD",
                                   "quantity": 1,
                                   "mat_type": -1, "mat_index": -1}]},
                   ]},
    "make_bin": {"job_type": 211, "reaction_name": "MAKE WOODEN BIN",
                 "skill": "CARPENTRY"},
    "make_chest": {"job_type": 211, "reaction_name": "MAKE WOODEN CHEST",
                   "skill": "CARPENTRY"},
    "make_cabinet": {"job_type": 211,
                     "reaction_name": "MAKE WOODEN CABINET",
                     "skill": "CARPENTRY"},
    # Lever pull (LEVER-1 wiring): NOT a workshop job — a PullLever
    # job on a lever building, queued by queue_job through
    # act_job.lua, which attaches the GeneralRefBuildingHolderst
    # ref the job needs (lever.rb lever_pull_job shape; the
    # holder ref is the one act_job.lua proved a job needs or
    # the game segfaults when a dwarf claims it). job_type 149
    # is the LIVE df.job_type.PullLever id, verified by the
    # coordinator 2026-11-30 on the scratch fort — and the
    # runtime fixture agrees since its 2026-12-04 re-derivation
    # (it used to say 147; gap VG-19's fixture half, closed by
    # the re-derivation). skill is None: PullLever
    # has no df.job_skill; the dwarf needs the PULL_LEVER labor
    # (a real unit_labor in the fixture). No materials: a pull
    # needs no items (materials.JOB_MATERIALS["pull_lever"] is
    # []); the suspended-job tables name the labor the same way.
    "pull_lever": {"job_type": 149, "reaction_name": None,
                   "skill": None},
    # Clothing (R2-19, CLOTHING.md §7/§8). Job-type ids are LIVE
    # values from df.job_type forward lookup on the scratch fort
    # (2026-12-04) — the runtime-enums fixture agrees since its
    # 2026-12-04 re-derivation (it used to be +1 on every one
    # of these: WeaveCloth fixture 117, live 116). WeaveCloth
    # 116: the game's
    # own auto-job carries ONE job_item, THREAD quantity 15000
    # (one thread's length), min_dimension 15000; the harness
    # shape below is identical except act_job.lua leaves
    # min_dimension at its default — live-proved 2026-12-04:
    # with 3 spawned pig-tail thread on the fort floor the job
    # was claimed by the weaver and cloth rose 7 -> 8. The eight
    # earlier harness weave jobs all vanished with "Needs 1
    # unused thread" because the fort's 270 silk thread sits on
    # cavern floors at z=125 with no stairs down from the fort
    # at z=175 — counted by stocks.lua, unreachable by any
    # dwarf — and the 5 pig-tail thread had already been woven
    # by the game's own jobs. The shape was never the problem.
    # Make* (shoes 118, armor 101, pants 103, gloves 117,
    # helm 102): one CLOTH, quantity 1, mat -1/-1 — live-proved
    # 2026-12-04: shoes qty 1 -> SHOES +2 (one pair), armor
    # qty 10000 -> ARMOR +1, and qty 1 for armor/pants/gloves/
    # helm in the same session. A bare Make* job (no job_item)
    # runs its timer and vanishes producing nothing, like the
    # slab lesson.
    # The PRODUCT fields are not optional (2026-12-08): the earlier
    # note here said "no subtype choice is observed: the game picks
    # the garment from the job type" — WRONG, and it is what kept the
    # live fort dying. A garment job left with job.item_type /
    # job.item_subtype at -1 makes DF read raws.itemdefs.<type>[-1]
    # while rendering the job name (one pointer BEFORE the table),
    # append that object's name and abort: 40 SIGABRTs, stack
    # rb_bug (libruby) <- std::string::append <- dwarfmode render,
    # ~8 s after every unpause. q-menu jobs carry the pair (ARMOR +
    # "shirt" = the shirt garment), so every garment spec declares
    # product_item and the queue resolves the subtype index live from
    # the world raws (raws differ per world; names do not).
    "weave_cloth": {"job_type": 116, "reaction_name": None,
                    "skill": "WEAVING",
                    "job_items": [{"item_type": "THREAD",
                                   "quantity": 15000,
                                   "mat_type": -1,
                                   "mat_index": -1}]},
    # SHOEMAKING is not a 0.47.05 skill or labor (neither is in
    # the runtime-enums fixture): the clothier's jobs — shoes
    # included — run under CLOTHESMAKING / the CLOTHESMAKER
    # labor, verified against the fixture's job_skills and
    # unit_labors lists.
    "make_shoes": {"job_type_name": "MakeShoes", "job_type": 118, "reaction_name": None,
                   "skill": "CLOTHESMAKING",
                   "resolve_material": "CLOTH",
                   "product_item": {"item_type": "SHOES",
                                    "subtype": "shoe"},
                   "job_items": [{"item_type": "CLOTH",
                                  "quantity": 1,
                                  "mat_type": -1,
                                  "mat_index": -1}]},
    "make_shirt": {"job_type_name": "MakeArmor", "job_type": 101, "reaction_name": None,
                   "skill": "CLOTHESMAKING",
                   "resolve_material": "CLOTH",
                   "product_item": {"item_type": "ARMOR",
                                    "subtype": "shirt"},
                   "job_items": [{"item_type": "CLOTH",
                                  "quantity": 1,
                                  "mat_type": -1,
                                  "mat_index": -1}]},
    "make_trousers": {"job_type_name": "MakePants", "job_type": 103, "reaction_name": None,
                      "skill": "CLOTHESMAKING",
                      "resolve_material": "CLOTH",
                      "product_item": {"item_type": "PANTS",
                                       "subtype": "trousers"},
                      "job_items": [{"item_type": "CLOTH",
                                     "quantity": 1,
                                     "mat_type": -1,
                                     "mat_index": -1}]},
    "make_gloves": {"job_type_name": "MakeGloves", "job_type": 117, "reaction_name": None,
                    "skill": "CLOTHESMAKING",
                    "resolve_material": "CLOTH",
                    "product_item": {"item_type": "GLOVES",
                                     "subtype": "glove"},
                    "job_items": [{"item_type": "CLOTH",
                                   "quantity": 1,
                                   "mat_type": -1,
                                   "mat_index": -1}]},
    "make_helm": {"job_type_name": "MakeHelm", "job_type": 102, "reaction_name": None,
                  "skill": "CLOTHESMAKING",
                  "resolve_material": "CLOTH",
                  "product_item": {"item_type": "HELM",
                                   "subtype": "helm"},
                  "job_items": [{"item_type": "CLOTH",
                                 "quantity": 1,
                                 "mat_type": -1,
                                 "mat_index": -1}]},
    # Milling furniture (2026-12-04, this track, live on the
    # scratch fort): ConstructQuern 203, ConstructMillstone
    # 204, ConstructMechanisms 141 — LIVE job-type ids from
    # df.job_type (the runtime-enums fixture agrees since its
    # 2026-12-04 re-derivation; it used to say 204/205/142).
    # One WOOD, mat -1/-1, is what the q-menu job carries: the
    # quern job was claimed by the carpenter and produced 1 QUERN
    # item in ~160 s. The wood
    # the dwarf picks decides the furniture's material — and
    # the quern/millstone workshop placement demands a
    # furniture item of the SAME material it was placed with,
    # so a quern made of one wood will not satisfy a placement
    # that passed another (live: "Needs pecan wood quern"
    # with a non-pecan quern in stock). build_workshop now
    # probes the furniture item's own material, so the
    # placement and the item always agree.
    "construct_quern": {"job_type": 203, "reaction_name": None,
                        "skill": "CARPENTRY",
                        "job_items": [{"item_type": "WOOD",
                                       "quantity": 1,
                                       "mat_type": -1,
                                       "mat_index": -1}]},
    "construct_millstone": {"job_type": 204, "reaction_name": None,
                            "skill": "CARPENTRY",
                            "job_items": [{"item_type": "WOOD",
                                           "quantity": 1,
                                           "mat_type": -1,
                                           "mat_index": -1}]},
    "construct_mechanisms": {"job_type": 141, "reaction_name": None,
                             "skill": "MECHANICS",
                             "job_items": [{"item_type": "WOOD",
                                            "quantity": 1,
                                            "mat_type": -1,
                                            "mat_index": -1}]},
    # R2-12 wells: ConstructBlocks 81 (re-probed live
    # 2026-12-12). 1 BOULDER -> 4 blocks at the mason,
    # direct queue_job shape live-proved same run (job 100,
    # blocks_units 0 -> 4); the BOULDER job_item rides along,
    # same shape as make_slab.
    "construct_blocks": {"job_type": 81, "reaction_name": None,
                         "skill": "MASONRY",
                         "job_items": [{"item_type": "BOULDER",
                                        "quantity": 1,
                                        "mat_type": -1,
                                        "mat_index": -1}]},
    # Wooden blocks at the carpenter (R2-21 remainder): same
    # ConstructBlocks job, WOOD job_item — the ashery build
    # needs blocks and a wood-only embark has no stone for
    # the mason route. Live-proved proof/r2-21-remainder.
    "construct_blocks_wood": {
        "job_type": 81, "reaction_name": None,
        "skill": "CARPENTRY",
        "job_items": [{"item_type": "WOOD", "quantity": 1,
                       "mat_type": -1, "mat_index": -1}]},
    # R2-12 wells: MakeChain 121 (re-probed live 2026-12-12).
    # Manager-order ONLY: a bare order completes vacuously
    # ("unknown material Chain", live 2026-12-12), so
    # manager_order_create refuses it unnamed; the
    # iron-named order dispatched at the forge and forged a
    # real chain from 1 iron bar + 1 charcoal.
    "make_chain": {"job_type": 121, "reaction_name": None,
                   "skill": "METALCRAFT",
                   "manager_order_only": "MakeChain"},
    # R2-12 pumps: MakePipeSection 195 / MakeTrapComponent
    # 142 (live df.job_type 2026-12-12, fixture agrees). Both
    # at the carpenter from 1 wood (wiki Pipe section /
    # trap component). The corkscrew spec carries product_item
    # TRAPCOMP/'corkscrew' (the subtype DEF name; adjective
    # 'enormous', id ITEM_TRAPCOMP_ENORMOUSCORKSCREW — live
    # 2026-12-12): a MakeTrapComponent job without the product
    # pair renders from itemdefs[-1] and aborts DF (the
    # garment shape), so the pair is not optional and
    # act_job.lua resolves the name to this world's index.
    "make_pipe_section": {"job_type": 195, "reaction_name": None,
                          "skill": "CARPENTRY",
                          "job_items": [{"item_type": "WOOD",
                                         "quantity": 1,
                                         "mat_type": -1,
                                         "mat_index": -1}]},
    "make_corkscrew": {"job_type_name": "MakeTrapComponent",
                       "job_type": 142, "reaction_name": None,
                       "skill": "CARPENTRY",
                       "product_item": {"item_type": "TRAPCOMP",
                                        "subtype": "corkscrew"},
                       "job_items": [{"item_type": "WOOD",
                                      "quantity": 1,
                                      "mat_type": -1,
                                      "mat_index": -1}]},
    # R2-20 industries (docs/integrations/INTEGRATION-R2-20.md): wood-furnace
    # jobs. Job-type ids are LIVE df.job_type values
    # (MakeCharcoal 186, MakeAsh 187 — design doc chain table).
    # One WOOD log per job, mat -1/-1 (the dwarf picks the log),
    # skill WOOD_BURNING / labor BURN_WOOD (fixture
    # runtime-enums-0.47.05-r8.json). Live-proved 2026-12-04 on
    # the scratch fort: make_charcoal (job 145, worker 5412) and
    # make_ash (job 146) in wood furnace #13 (stone build) both
    # completed in ~37 s; wood 122 -> 120, bars 0 -> 2, tokens
    # read live: charcoal COAL:CHARCOAL, ash ASH. A bare job (no
    # job_item) is NOT shippable — the slab precedent.
    "make_charcoal": {"job_type": 186, "reaction_name": None,
                      "skill": "WOOD_BURNING",
                      "job_items": [{"item_type": "WOOD",
                                     "quantity": 1,
                                     "mat_type": -1,
                                     "mat_index": -1}]},
    "make_ash": {"job_type": 187, "reaction_name": None,
                 "skill": "WOOD_BURNING",
                 "job_items": [{"item_type": "WOOD",
                                "quantity": 1,
                                "mat_type": -1,
                                "mat_index": -1}]},
    # R2-21 animal handling: MilkCreature 109 / ShearCreature
    # 214 (live df.job_type 2026-12-12, fixture agrees), at a
    # farmer's workshop. No job_items: the dwarf brings a
    # bucket (milk) and picks a milk/shear-ready animal; the
    # readiness read is probe_animals.lua (MilkCounter trait /
    # shearable tissue length). Skills MILK / SHEARING are the
    # fixture job_skills names.
    "milk_creature": {"job_type": 109, "reaction_name": None,
                      "skill": "MILK"},
    # MakeCheese 110 has NO spec: the direct bare job
    # cancels within seconds producing nothing (live
    # 2026-12-14 scratch :191, jobs 3650/3688/3726 vanished,
    # milk untouched in its barrel) — the exploration
    # conversion was the manager order dispatching. The
    # planner orders MakeCheese via manager_order_create
    # (order x1: milk 2 -> 0, cheese 2, twice), the
    # MakePotashFromLye precedent. No butter job exists in
    # 0.47.05 — cheese is the milk conversion.
    "shear_creature": {"job_type": 214, "reaction_name": None,
                       "skill": "SHEARING"},
    # SlaughterAnimal 185: the butcher's shop q-menu job.
    # Marking a tame animal with a built butcher's shop makes
    # the game generate this job itself (live 2026-12-12: dog
    # marked, slaughtered ~2000 ticks later, PET_DEATH
    # announcement); queueing it directly also works while a
    # marked animal lives, and cancels 'No creature' when
    # none does (same run).
    "slaughter_animal": {"job_type": 185, "reaction_name": None,
                         "skill": "BUTCHER"},
    # R2-21 remainder (eggs): MakeTool 218 with the nest-box
    # product pair (TOOL / 'nest box', ITEM_TOOL_NEST_BOX live
    # 2026-12-13) at a craftsdwarf's workshop from 1 wood.
    # There is no MakeNestBox job type; the nest box is a tool
    # item first, then build_furniture kind=NestBox places it.
    "make_nest_box": {"job_type_name": "MakeTool",
                      "job_type": 218, "reaction_name": None,
                      "skill": "WOODCRAFT",
                      "product_item": {"item_type": "TOOL",
                                       "subtype": "nest box"},
                      "job_items": [{"item_type": "WOOD",
                                     "quantity": 1,
                                     "mat_type": -1,
                                     "mat_index": -1}]},
    # GeldAnimal 231 at a farmer's workshop (skill GELD, labor
    # GELD): works on an animal marked with mark_gelding.
    "geld_animal": {"job_type": 231, "reaction_name": None,
                    "skill": "GELD"},
    # Fertilizer chain (R2-21 remainder): MakePotashFromAsh
    # 191 at an ashery, 1 ash bar -> 1 potash bar. The BAR
    # job_item must carry the ASH material explicitly — mat
    # -1/-1 would let the dwarf fetch a metal bar — so the
    # spec resolves the ASH token live (resolve_material.lua).
    # Skill POTASH_MAKING is the fixture job_skills name.
    "make_potash_from_ash": {
        "job_type": 191, "reaction_name": None,
        "skill": "POTASH_MAKING",
        "resolve_material_token": "ASH",
        "job_items": [{"item_type": "BAR", "quantity": 1,
                       "mat_type": -1, "mat_index": -1}]},
    # Lye chain (R2-21 remainder3): MakeLye 188 at an ashery,
    # 1 ash bar + 1 empty bucket -> a bucket of lye
    # (LIQUID_MISC, token LYE, stack 1 dimension 150). The
    # ash BAR carries the ASH token per-item (resolve_token
    # on the job_item: the bucket must stay any-material, so
    # the spec-level stamp-every-item form cannot express
    # this job). Skill LYE_MAKING is the fixture job_skills
    # name. MakePotashFromLye 189 has NO spec: the direct
    # job is DISPROVED live (every job_item shape — LIQUID
    # q1/q150 mat 11/-1 and 11/0, lye_bearing, BUCKET —
    # cancelled "Needs lye" or vanished producing nothing,
    # lye untouched; proof/r2-21-remainder3). The manager
    # order route works (order x1: lye 3->2, potash 0->1),
    # so the planner orders it, never queue_job — the
    # SmeltOre precedent.
    "make_lye": {
        "job_type": 188, "reaction_name": None,
        "skill": "LYE_MAKING",
        "job_items": [
            {"item_type": "BAR", "quantity": 1,
             "mat_type": -1, "mat_index": -1,
             "resolve_token": "ASH"},
            {"item_type": "BUCKET", "quantity": 1,
             "mat_type": -1, "mat_index": -1}]},
    # PrepareRawFish 106 (fixture job_types[106], live enum
    # 2026-12-04): the fishery's "Prepare a raw fish" job, worked
    # by a CLEAN_FISH holder (skill PROCESSFISH, fixture
    # job_skills). The game auto-queues it when raw fish and a
    # fishery both exist; queueing it directly is the planner's
    # lever when the auto-queue has not fired (fishery built
    # after the catch, or the job cancelled). No job_items: the
    # dwarf fetches a raw fish, the slaughter_animal shape; with
    # no raw fish in stock the game cancels naming it. Proven
    # live in proof/fishery-route/PROOF.md.
    "prepare_raw_fish": {"job_type": 106, "reaction_name": None,
                         "skill": "PROCESSFISH"},
}

#: df.job_type name -> df.item_type name for every caller-chosen
#: -product Make* type whose manager order must name its item:
#: the garment specs are derived from their product_item (a new
#: garment spec is covered automatically) plus the types below,
#: which have no product_item.
#:
#: Evidence per type (live scratch check 2026-12-12,
#: proof/small-fixes-live/PROOF.md; bare order created via
#: act_order.lua bypassing this guard, fresh save copy per type):
#: MakeWeapon + garments LIVE-PROVEN abort (2026-12-04/08).
#: MakeShield/MakeAmmo/MakeTrapComponent LIVE-PROVEN abort:
#: the bare order dispatched a job with item_type/item_subtype
#: -1 and 0 job_items, and DF died ~10 s after dispatch.
#: MakeToy/MakeTool LIVE-PROVEN vacuous, NOT abort: the bare
#: order dispatched the same -1/-1 shape and completed as
#: "Make unknown material Toy/Tool (1) has been completed"
#: producing no item (the MakeChain/SmeltOre shape). The guard
#: stays for all six — a bare order is either an abort or a
#: vacuous completion — but only the abort types need the
#: repair scan below; a pre-existing bare Toy/Tool order
#: completes harmlessly and is left alone.
_ITEMDEF_ORDER_TYPES_EXTRA = {
    "MakeWeapon": "WEAPON",
    "MakeShield": "SHIELD",
    "MakeAmmo": "AMMO",
    "MakeTrapComponent": "TRAPCOMP",
    "MakeToy": "TOY",
    "MakeTool": "TOOL",
}

#: The abort subset of _ITEMDEF_ORDER_TYPES_EXTRA (live
#: 2026-12-12, see above): a bare job/order of one of these
#: types kills DF, so repair_itemdef_jobs removes a bare ORDER
#: (which product it meant is unknowable) and reports a bare
#: JOB unrepairable. Job-type ids are live df.job_type values
#: (fixture-checked in tests/test_garment_job_crash.py).
#: MakeToy/MakeTool are deliberately absent: bare orders of
#: those types complete vacuously, they do not abort.
_ITEMDEF_REPAIR_TYPES = {
    "MakeWeapon": (97, "WEAPON"),
    "MakeShield": (119, "SHIELD"),
    "MakeAmmo": (131, "AMMO"),
    "MakeTrapComponent": (142, "TRAPCOMP"),
}


def _itemdef_order_types() -> dict[str, str]:
    types = dict(_ITEMDEF_ORDER_TYPES_EXTRA)
    for spec in JOB_SPECS.values():
        product = spec.get("product_item")
        if product is not None:
            types[spec["job_type_name"]] = product["item_type"]
    return types


def repair_itemdef_jobs(client: DFHackClient,
                        timeout: float = 30.0) -> dict[str, Any]:
    """Heal itemdef-rendered jobs/orders already in the loaded save.

    The queue/order guards stop NEW bare garment/weapon jobs, but
    a save written before them still carries jobs with
    item_type/item_subtype -1, and DF aborts ~8 s after unpause
    rendering one. This scan (repair_itemdef_jobs.lua) rewrites a
    garment job/order's product pair from its JOB_SPECS product
    (subtype name resolved in this world's raws), removes a bare
    caller-chosen-product ORDER of an abort type
    (_ITEMDEF_REPAIR_TYPES: MakeWeapon/MakeShield/MakeAmmo/
    MakeTrapComponent — which product it meant is unknowable),
    and reports a bare JOB of one of those types — or a garment
    whose subtype name is absent from the raws — as
    unrepairable, untouched:
    removeJob does not remove an unclaimed workshop job (VG-21,
    proven 2026-12-12: it only detaches attached items) and
    suspending does not stop the render, so the caller must keep
    the game paused rather than unpause into the abort.

    Returns the helper's report dict (``repaired``,
    ``removed_orders``, ``unrepairable``, scan counts). A helper
    failure or a malformed report raises :class:`_Fail` — the
    caller treats "could not verify" exactly like "unrepairable":
    do not unpause.
    """
    # Only specs whose job type uniquely determines the
    # product (garments) are repair-rewritten. A caller-chosen
    # -product type (MakeTrapComponent via make_corkscrew,
    # R2-12 pumps) must NOT be rewritten to the one product
    # this harness queues: a bare trap-component job meant an
    # unknown product, and silently turning it into a
    # corkscrew invents intent — those stay on the
    # remove-order / report-unrepairable path below.
    products = [
        {"job_type": spec["job_type"],
         "item_type": spec["product_item"]["item_type"],
         "subtype": spec["product_item"]["subtype"]}
        for spec in JOB_SPECS.values()
        if spec.get("product_item") is not None
        and spec.get("job_type_name")
        not in _ITEMDEF_REPAIR_TYPES
        # Caller-chosen-product types (MakeTool nest box,
        # R2-21 remainder) are not garment-unique either: a
        # bare MakeTool completes vacuously (live 2026-12-12)
        # and rewriting it to nest box would invent intent.
        and spec.get("job_type_name")
        not in _ITEMDEF_ORDER_TYPES_EXTRA]
    remove_types = [
        {"job_type": job_type_id, "item_type": item_type,
         "job_type_name": name}
        for name, (job_type_id, item_type)
        in _ITEMDEF_REPAIR_TYPES.items()]
    out = _helper_or_fail(
        client, "repair_itemdef_jobs.lua",
        {"products": products,
         "remove_order_types": remove_types},
        timeout=timeout)
    for key in ("repaired", "removed_orders", "unrepairable"):
        value = out.get(key)
        if not isinstance(value, list) or not all(
                isinstance(entry, dict) for entry in value):
            raise _Fail(
                "verification",
                f"repair_itemdef_jobs returned a malformed "
                f"{key!r} list: {value!r:.200}")
    for key in ("scanned_jobs", "scanned_orders"):
        value = out.get(key)
        if not isinstance(value, int) or isinstance(value, bool) \
                or value < 0:
            raise _Fail(
                "verification",
                f"repair_itemdef_jobs returned a malformed "
                f"{key!r} count: {value!r:.200}")
    return out


def repair_workshop_jobs(client: DFHackClient,
                         timeout: float = 30.0) -> dict[str, Any]:
    """Heal buildings poisoned by an unclaimable head job (VG-21).

    Workshop dispatch is head-of-line (proven live 2026-12-12,
    proof/vg21-zombie/PROOF.md): a FireCatapult job heading a
    Carpenters workshop's jobs list blocked the make_bed behind
    it for 9,124 ticks with the carpenter idle, before AND after
    ``dfhack.job.removeJob`` — removeJob is the cancel vmethod,
    it detaches attached items but leaves an unclaimed job in
    both ``building.jobs`` and ``world.jobs.list``. The original
    VG-21 workshop (Mechanics #6, three FireCatapult jobs from
    the fixture-drift queue, then valid mechanism jobs behind
    them never claimed) was this shape, not a deleted-struct
    zombie. A suspended head does not block, and a mismatched
    but claimable head clears itself, so the scan
    (repair_workshop_jobs.lua) erases only strict poison: a
    siege-engine job (Load/Fire Catapult/Ballista) on a
    non-SiegeEngine building, or a building.jobs entry absent
    from the world list — and only when unclaimed (no worker,
    no attached items; claimed poison is reported
    unrepairable, untouched). Erase + world-node unlink, struct
    deliberately not deleted (unlink+delete crashed DF once).
    Dispatch resuming after the erase is live-proven.

    Returns the helper's report dict (``removed``,
    ``unrepairable``, scan counts). A helper failure or a
    malformed report raises :class:`_Fail` — the caller treats
    "could not verify" as not-clean, never as healed.
    """
    out = _helper_or_fail(
        client, "repair_workshop_jobs.lua", {}, timeout=timeout)
    for key in ("removed", "unrepairable"):
        value = out.get(key)
        if not isinstance(value, list) or not all(
                isinstance(entry, dict) for entry in value):
            raise _Fail(
                "verification",
                f"repair_workshop_jobs returned a malformed "
                f"{key!r} list: {value!r:.200}")
    for key in ("scanned_buildings", "scanned_building_jobs"):
        value = out.get(key)
        if not isinstance(value, int) or isinstance(value, bool) \
                or value < 0:
            raise _Fail(
                "verification",
                f"repair_workshop_jobs returned a malformed "
                f"{key!r} count: {value!r:.200}")
    return out


#: Furniture kind -> item type that must exist in stock to place it
#: (the Construct<kind> job consumes the item).
FURNITURE_ITEMS: dict[str, str] = {
    "Bed": "BED", "Table": "TABLE", "Chair": "CHAIR", "Door": "DOOR",
    "Coffin": "COFFIN",
    # Chest: the building_type is Box and the item type is
    # BOX in 0.47.05 (live 2026-12-14: building_type.Box,
    # item_type.BOX, 11 BOX items in stock; there is no
    # CHEST item type and no Chest building type, so the old
    # mapping could never place one). act_furniture.lua maps
    # the kind name Chest -> Box.
    "Chest": "BOX", "Cabinet": "CABINET",
    # TractionBench: hospital furniture (building_type 45,
    # item_type TRACTION_BENCH 83, live 2026-12-14).
    "TractionBench": "TRACTION_BENCH",
    "ArmorStand": "ARMORSTAND", "WeaponRack": "WEAPONRACK",
    "Statue": "STATUE", "Floodgate": "FLOODGATE", "Hatch": "HATCH",
    "Grate": "GRATE", "Slab": "SLAB",
    # R2-16 RESTRAINT_PROBE: a Chain/Cage building is placed the
    # same way (constructBuilding + Construct job consuming the
    # matching item). Proven live 2026-12-04 on the scratch fort:
    # Chain #10 built at (95, 104, 175) from a stock chain item
    # via build_furniture, construction job cleared, buildings
    # section reads it back (type_id 27). Cage proven live
    # 2026-12-12 (r2-16-rest): make_cage at the carpenter made
    # the cage item, Cage #8 built at (96, 104, 175), buildings
    # section reads it back (type_id 28).
    "Chain": "CHAIN", "Cage": "CAGE",
    # R2-21 remainder (eggs): a nest box building consumes a
    # TOOL item of the 'nest box' subtype (make_nest_box);
    # FURNITURE_SUBTYPES keeps the precondition count honest
    # (counting every TOOL would pass on cauldrons).
    "NestBox": "TOOL",
}

#: Furniture kind -> itemdef subtype NAME the placed item must
#: carry (probe_material subtype_name; resolved live by name).
FURNITURE_SUBTYPES: dict[str, str] = {"NestBox": "nest box"}

#: Noble responsibility -> raw position id (probed live 2026-11-26
#: from entity_raw.positions; used only for display — appointment
#: itself is UI-only, see ui.py).
NOBLE_POSITIONS: dict[str, int] = {
    "manager": 10, "broker": 12, "bookkeeper": 13,
}

#: Job types the game spawns from a plant designation.
_PLANT_JOBS = {"tree": "FellTree", "shrub": "GatherPlants"}

#: Default bounded waits (seconds) for async effects.
DEFAULT_BUILD_TIMEOUT = 120.0
#: Game ticks a workshop construction wait is allowed to span
#: (build_workshop only — the bound is the game's actual build
#: pace, not wall clock). Live 2026-12-06, pristine 337-04-08
#: state. The build-workshop-timeout track set this at 15,000
#: from one clothier: ~9.5k ticks for its sole CLOTHESMAKER
#: holder to claim the job plus ~4k ticks to walk over and build
#: (~13.7k ticks total). The build-workshop-tick-budget track
#: re-measured across holder positions (same fort, holder
#: gather-pinned, holder-first suspends live): claim 4.2-9.7k
#: ticks, walk only ~1.2-1.5k even from the far map corner
#: (distance does NOT drive the total), and the build phase
#: 5.0-25.5k — the holder drops the same construction job to
#: Drink/Eat, wanders idle, and re-claims it, each interruption
#: costing ~2-8k ticks. Finished totals: 10,688 / 13,767 /
#: 14,945 / 17,862 / 23,420 / 34,405; one run was still at stage
#: 0 past 40,000 ticks (the residual tail — no flat bound that
#: stays inside the wall backstop covers it; see PROOF.md).
#: 38,000 ticks covers the worst finished build (34,405) with
#: ~10% margin, the same shape as the original 15,000 over
#: 13,767. A 120 s wall wait advances the game only ~10k ticks
#: at best on this fort (M1: 9,973) — so a wall bound times out
#: on a build that is proceeding normally. The wall backstop
#: below is only a dead-game guard; the tick budget is the bound.
#: At the measured live pace (~77 ticks/s wall, daemon route)
#: 38,000 ticks is ~490 s wall, inside the 600 s backstop — the
#: backstop and the M1 driver timeout (660 s) do not move.
DEFAULT_BUILD_TICK_BUDGET = 38000.0
#: Wall-clock backstop (seconds) for a workshop construction
#: wait: the wait ends at whichever comes first, the tick budget
#: or this wall time. 600 s is a dead-game guard, not a timeout
#: extension — on a healthy fort the tick budget fires first
#: (~8 min wall at the measured daemon pace).
DEFAULT_BUILD_WALL_BACKSTOP_S = 600.0
#: Mark tier-2 (job spawn) and gather-unmark (job removal): the game's
#: designation sweep is slow and variable (a FellTree job took ~2s once,
#: ~6s once, >30s once), so the bound is generous — the wait ends as
#: soon as the job appears/vanishes.
DEFAULT_JOB_TIMEOUT = 60.0
#: Claim watch for dig_to_completion: the game claims a posted job
#: within a tick or two when a worker is available (claim precedes
#: the fetch — a miner who will fetch a pick claims first), so 30 s
#: of wall clock (~1000+ game ticks in bursts) is a generous bound
#: for "a miner took this job" WHEN no miner holds a pick: past it
#: the job is unclaimable, not slow — the live Udibendok case is a
#: fort whose only working miner holds no pick, and the job sat
#: unclaimed for 90k+ ticks. When a citizen DOES hold a pick the
#: claim can be much slower (live 2026-12-02: a pick-holding miner
#: took ~15-25k ticks to claim a posted down-stair while busy
#: farming) — the watch still fires at 30 s, but the failure
#: reason then says a pick is held (digging's
#: PICK_HELD_UNCLAIMED_REASON) instead of claiming no pick is
#: held, so the planner retries next tick instead of blocking.
#: The watch fails fast instead of burning the full 180 s
#: completion wait on a job nobody will ever work.
CLAIM_TIMEOUT = 30.0
#: Game-tick budget per wall second for a bounded wait
#: (game-tick-waits, R2-1 cadence finding). A wait's ``timeout``
#: used to be a pure wall bound, so how much GAME time one
#: decision burned depended on fort speed and predicate cost:
#: measured live on scratch 2026-12-14 (17-citizen Zokunthob,
#: ~100 ticks/s unpaused) a never-completing brew-shape wait
#: (jobs collect per burst) advanced 4,194 ticks in 45 s wall
#: (~93 ticks/wall-second — a 120 s task wait is ~11k ticks,
#: ~9 game days, per decision), and a cook-shape wait (jobs+items
#: collect, ~9 s paused per predicate) advanced 832 ticks in
#: 54 s wall. A 1200-tick day held 2-6 decision ticks (R2-1
#: proof), too few for the loop detector to ever establish.
#: Every ``_wait_for_paused`` wait is now bounded by game ticks
#: first — ``timeout * WAIT_TICKS_PER_WALL_SECOND`` — with the
#: wall ``timeout`` kept as the safety cap for a slow or frozen
#: fort (where the effective pace is under 5 ticks/wall-second
#: and the wall cap binds first, exactly as before). At 5 the
#: default 120 s task wait spans at most 600 game ticks (half a
#: day): a legitimate cook on the same scratch fort completed
#: in 416 ticks, so completion verification still lands inside
#: the budget when the job is actually worked promptly; a job
#: that needs longer keeps running in the background and the
#: timeout reads "not finished within 600 game ticks", not
#: "cancelled". Waits with a grounded larger game-time need
#: pass an explicit ``tick_budget`` (workshop construction:
#: DEFAULT_BUILD_TICK_BUDGET, via its own predicate bound).
WAIT_TICKS_PER_WALL_SECOND = 5.0


class _Fail(Exception):
    """An action failure with a stable kind and a human reason.

    ``evidence`` is the game read-back that made the refusal (the
    trade reply, the failed quantity check); it is empty when the
    action stopped before reading anything. Callers that report a
    refusal (the live rehearsal) put these fields in their result row
    instead of parsing the reason text.
    """

    def __init__(self, kind: str, reason: str,
                 evidence: Optional[dict[str, Any]] = None) -> None:
        super().__init__(reason)
        self.kind = kind
        self.reason = reason
        self.evidence = dict(evidence or {})


@dataclass
class ActionResult:
    """The result of one verified action (JSON-serialisable via to_dict)."""

    ok: bool
    action: str
    before: Any = None
    after: Any = None
    reason: str = ""
    error_kind: Optional[str] = None
    detail: dict[str, Any] = field(default_factory=dict)
    took_ms: int = 0
    mechanism: str = "lua"
    # Failure diagnosis (GOAL.md step 5, layer 4): the fix for a
    # failed action, in plain words (the corrective catalog action
    # + what it needs). None when the action succeeded or the cause
    # is not recognised.
    fix: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "action": self.action,
            "before": self.before,
            "after": self.after,
            "reason": self.reason,
            "error_kind": self.error_kind,
            "detail": self.detail,
            "took_ms": self.took_ms,
            "mechanism": self.mechanism,
            "fix": self.fix,
        }


# -- Lua plumbing ---------------------------------------------------------

def _lua_str(value: str) -> str:
    """Encode a Python str as a Lua string literal.

    DF strings are CP437 bytes (dwarf names carry e.g. 0x84 = 'ä'), so
    encode as CP437 when possible and emit decimal byte escapes; fall
    back to UTF-8 escapes for characters outside CP437.
    """
    try:
        raw = value.encode("cp437")
    except UnicodeEncodeError:
        raw = value.encode("utf-8")
    return '"' + "".join(f"\\{b}" for b in raw) + '"'


def _lua_literal(value: Any) -> str:
    """Encode a small Python value (None/bool/int/float/str/list/dict)."""
    if value is None:
        return "nil"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return _lua_str(value)
    if isinstance(value, (list, tuple)):
        return "{" + ", ".join(_lua_literal(v) for v in value) + "}"
    if isinstance(value, dict):
        parts = []
        for k, v in value.items():
            if not isinstance(k, str) or not k.isidentifier():
                raise ValueError(f"bad PARAMS key: {k!r}")
            parts.append(f"{k} = {_lua_literal(v)}")
        return "{" + ", ".join(parts) + "}"
    raise ValueError(f"cannot encode PARAMS value: {value!r}")


def _load_lua(name: str, params: dict[str, Any]) -> str:
    """Shared JSON prelude + PARAMS block + one helper, as one Lua chunk."""
    prelude = load_lua_text(_LUA_DIR / "json.lua")
    helper = load_lua_text(_LUA_DIR / name)
    return prelude + "\nPARAMS = " + _lua_literal(params) + "\n" + helper


def _run_helper(client: DFHackClient, name: str,
                params: dict[str, Any],
                timeout: float = 30.0) -> dict[str, Any]:
    """Run one Lua helper; return its parsed JSON object.

    Transport/parse failures raise DFHackError / ValueError — the caller
    maps those to error_kind "transport" (outcome unknown). A helper that
    ran and reports ``ok: false`` returns its dict unchanged.
    """
    code = _load_lua(name, params)
    out = client.run_lua_json(code, timeout=timeout)
    if not isinstance(out, dict):
        raise ValueError(
            f"helper {name} returned non-object JSON: {out!r:.200}")
    return out


def _helper_or_fail(client: DFHackClient, name: str,
                    params: dict[str, Any],
                    timeout: float = 30.0) -> dict[str, Any]:
    """Run a helper; a helper-side ``ok: false`` becomes an :class:`_Fail`.

    The helper's ``kind`` field (when present) is ``"precondition"`` for
    refusals that wrote nothing; anything else is a verification failure.
    """
    out = _run_helper(client, name, params, timeout=timeout)
    if not out.get("ok", False):
        kind = out.get("kind") or "verification"
        if kind not in ("precondition", "verification"):
            kind = "verification"
        error = out.get("error") or f"{name} failed: {out!r:.200}"
        if not isinstance(error, str):
            error = f"{name} failed: {error!r:.200}"
        # The helpers refuse unknown input names before writing anything;
        # those are preconditions, not failed effects.
        if kind == "verification" and error.startswith("unknown "):
            kind = "precondition"
        raise _Fail(kind, error)
    return out


# -- pause (RFR — the one non-Lua mechanism) -------------------------------

# VG-36d: how many times the set_paused Space fallback has fired this
# process. The fallback is the only keypress the harness ever sends
# into the game, and the dialog advance must never inject one
# silently (§1.3 of the VG-36 investigation) — so every firing is
# logged (a print in set_paused, below) AND counted, and the daemon
# reports the per-advance count on the dialog_advance_failed path.
_SPACE_FALLBACK_COUNT = 0


def space_fallback_count() -> int:
    """Space-fallback firings so far this process (VG-36d)."""
    return _SPACE_FALLBACK_COUNT


#: Pause-state ownership (daemon-poller-unpause, 2026-12-06).
#:
#: The pause flag has several writers in the daemon process — a task's
#: ``_wait_for_paused`` bursts, the planner tick-end unpause, and every
#: ``paused_read`` restore — and a task's action runs outside the daemon
#: lock, so a writer can land between another writer's SetPauseState
#: write and its verify read ("wanted True, got False", live
#: 2026-12-06, farm task), or a stale-entry restore can unpause the
#: game under a task that paused mid-read (same run, deterministic
#: phase-D proof). The poller itself never writes the flag (verified
#: in code on main and on the farm branch); the writers are the tick
#: and the restores.
#:
#: Two mechanisms, both scoped by ContextVar (same shape as the
#: ``popup_resolver`` below) and both inert when nothing is installed
#: (plain CLI, scripts, tests behave exactly as before):
#:
#: * ``pause_rpc_lock`` installs the daemon's RPC lock. Every
#:   ``set_paused`` write+verify runs under it, and
#:   ``_wait_for_paused`` holds it across each pause+verify+read
#:   triple — so no writer can land inside a write->verify window,
#:   or between the verify and the read. The lock is the daemon's own
#:   RLock (re-entrant: callers that already hold it re-enter), and
#:   it is never held across a sleep (bursts sleep outside it).
#: * ``pause_owner`` names the pause-needing scope (``"task"`` around
#:   ``run_task``, ``"tick"`` around the planner tick, ``"action"``
#:   around the direct-action route, ``"snapshot"`` around the
#:   HTTP snapshot/state reads). Each scope gets a unique token in
#:   the process-wide active set; a restore is skipped while a
#:   foreign owner is active — the state is theirs now, not a stale
#:   entry state to restore. Same-scope nested writes (an ``act()``
#:   inside a ``paused_read``) do not block the restore, and the
#:   last scope out performs its restore, so nothing is left
#:   paused by a skip.
#: Game-side flag flips (a popup force-pause) are not ``set_paused``
#: writes and are not tracked here; that case stays with the
#: LP-17/guard paths.
_PAUSE_ACTIVE_LOCK = threading.Lock()
_PAUSE_ACTIVE: set[str] = set()
_PAUSE_TOKEN_SEQ = 0

_PAUSE_OWNER_STACK: contextvars.ContextVar[tuple[str, ...]] = (
    contextvars.ContextVar("dfagent_pause_owner_stack", default=()))

_PAUSE_RPC_LOCK: contextvars.ContextVar[Optional[threading.RLock]] = (
    contextvars.ContextVar("dfagent_pause_rpc_lock", default=None))


@contextmanager
def pause_owner(name: Optional[str]) -> Iterator[None]:
    """Install ``name`` as the pause-state owner here.

    The daemon wraps task execution (``"task"``), the live planner
    tick (``"tick"``), the direct-action route (``"action"``) and
    the HTTP snapshot/state reads (``"snapshot"``) in this scope,
    mirroring :func:`popup_resolver`. Each entry mints a unique
    token, active until the scope exits; a ``paused_read`` /
    ``_wait_for_paused`` restore then knows whether another owner
    is using the pause flag right now. Outside a scope the active
    set is empty for this thread and restores behave exactly as
    before.
    """
    global _PAUSE_TOKEN_SEQ
    with _PAUSE_ACTIVE_LOCK:
        _PAUSE_TOKEN_SEQ += 1
        token = f"{name or 'owner'}#{_PAUSE_TOKEN_SEQ}"
        _PAUSE_ACTIVE.add(token)
    stack_token = _PAUSE_OWNER_STACK.set(
        (*_PAUSE_OWNER_STACK.get(), token))
    try:
        yield
    finally:
        _PAUSE_OWNER_STACK.reset(stack_token)
        with _PAUSE_ACTIVE_LOCK:
            _PAUSE_ACTIVE.discard(token)


@contextmanager
def pause_rpc_lock(lock: Optional[threading.RLock]) -> Iterator[None]:
    """Install ``lock`` as the RPC lock pause writes serialize on.

    The daemon installs its own RLock around task execution, the
    live planner tick and the direct-action route. ``set_paused``
    acquires it for every write+verify, and ``_wait_for_paused``
    holds it across each pause+verify+read triple. Callers that
    already hold the lock (the tick collect, the snapshot route)
    re-enter it; with nothing installed this is a no-op.
    """
    token = _PAUSE_RPC_LOCK.set(lock)
    try:
        yield
    finally:
        _PAUSE_RPC_LOCK.reset(token)


@contextmanager
def _pause_rpc_lock() -> Iterator[None]:
    """Hold the installed RPC lock for a pause-critical section.

    No-op when no lock is installed (plain CLI, scripts, tests).
    Never held across a sleep: bursts sleep outside it, and the
    triple it guards is pause + verify + read only.
    """
    lock = _PAUSE_RPC_LOCK.get()
    if lock is None:
        yield
    else:
        with lock:
            yield


def _foreign_pause_owner_active() -> bool:
    """True if a pause owner other than this scope's own is active.

    "Foreign" means any token in the process-wide active set that
    is not on this thread's owner stack — including a named owner
    seen from an ownerless scope (a snapshot read with no owner
    installed sees every task/tick token as foreign and defers its
    restore to them). Tokens on this thread's own stack (a nested
    sub-task, an act inside a paused_read) never count.
    """
    mine = set(_PAUSE_OWNER_STACK.get())
    with _PAUSE_ACTIVE_LOCK:
        return any(token not in mine for token in _PAUSE_ACTIVE)


def get_paused(client: DFHackClient) -> bool:
    """Read the pause flag via RFR GetPauseState."""
    state, _text = client.call("GetPauseState", core.EmptyMessage(),
                               rfr.SingleBool)
    return bool(state.Value)


def set_paused(client: DFHackClient, paused: bool, *,
               send_space: bool = True) -> bool:
    """Set the pause flag via RFR SetPauseState; verify by re-reading.

    Returns the verified state. Raises _Fail('verification') when the
    flag does not stick. Known flake (ACTIONS.md): after a world
    reload, SetPauseState(False) sometimes fails to stick twice in a
    row; a Space keypress restores it. So on a failed set we send one
    Space keypress via PassKeyboardEvent and retry once — that is the
    observed recovery, not a blind retry loop.

    ``send_space`` (VG-42): the dialog path passes False — the
    advance must never inject a keypress into a modal (a force-pause
    textviewer is exactly where SetPauseState(False) is known not
    to stick), so a flag that does not stick fails loudly here
    (_Fail, or the original exception when the first attempt itself
    raised) instead of sending Space. Every other caller keeps the
    default True: the Space fallback is the proven post-reload
    recovery and must keep working there.

    The write + verify run under the installed RPC lock, when one
    is (daemon-poller-unpause): the daemon installs its RPC lock
    around task / tick / direct-action execution, so no two pause
    writers can interleave inside one write -> verify window.
    With no lock installed (plain CLI, scripts, tests) this is a
    bare write exactly as before. ``send_space=False`` callers
    still fail loudly by themselves (VG-42, unchanged).
    """
    with _pause_rpc_lock():
        return _set_paused_inner(client, paused,
                                 send_space=send_space)


def _set_paused_inner(client: DFHackClient, paused: bool, *,
                      send_space: bool = True) -> bool:
    """The set_paused write; see :func:`set_paused`."""
    try:
        client.call("SetPauseState", rfr.SingleBool(Value=paused),
                    core.EmptyMessage)
        actual = get_paused(client)
        if actual == paused:
            return actual
    except Exception:
        if not send_space:
            # A dead connection (or any first-attempt failure) on a
            # no-keypress path is the caller's loud failure, not a
            # verification failure: re-raise it unmasked, and never
            # reach the Space fallback below.
            raise
        pass
    if not send_space:
        # VG-42: the flag did not stick and this path may not send
        # Space. Fail loudly (the caller — the dialog advance —
        # fails the tick) and log the suppression so the live log
        # shows the hole stayed closed instead of silently firing.
        print(f"dfh actions: set_paused Space fallback suppressed "
              f"(send_space=False; wanted {paused}, got {actual})",
              flush=True)
        raise _Fail("verification",
                    f"pause flag did not stick: wanted {paused}, got "
                    f"{actual} (Space fallback disabled on this path)")
    # VG-36d: the Space fallback is firing — log it (one line in the
    # daemon log, with the running count) and count it. The daemon
    # journals the per-advance count on the dialog_advance_failed
    # path, so a keypress injected into a textviewer is visible
    # instead of silent. This is logging only; the recovery itself
    # is unchanged. (VG-42: the dialog path now passes
    # send_space=False and never reaches this block.)
    global _SPACE_FALLBACK_COUNT
    _SPACE_FALLBACK_COUNT += 1
    print(f"dfh actions: set_paused Space fallback fired "
          f"(wanted {paused}; count {_SPACE_FALLBACK_COUNT})",
          flush=True)
    _send_space_key(client)
    client.call("SetPauseState", rfr.SingleBool(Value=paused),
                core.EmptyMessage)
    actual = get_paused(client)
    if actual != paused:
        raise _Fail("verification",
                    f"pause flag did not stick: wanted {paused}, got {actual}")
    return actual


#: A callable that captures and dismisses a fresh announcement popup,
#: returning True only when the popup is gone and the unpause now
#: sticks. The daemon supplies its existing LP-17 resolver
#: (``Daemon._resolve_announcement_popup``) for the duration of task,
#: planner-tick and direct-action execution; the action layer never
#: sends the dismiss key itself — capture-then-dismiss lives in that
#: one resolver, not in a second mechanism here.
PopupResolver = Callable[[], bool]

# Fresh-announcement resolution is scoped to the execution that has a
# daemon resolver. A ContextVar (not a module flag) keeps concurrent
# HTTP task/action threads from stealing each other's resolver, and
# nested task/recipe calls inherit the same one.
_POPUP_RESOLVER: contextvars.ContextVar[Optional[PopupResolver]] = (
    contextvars.ContextVar("dfagent_popup_resolver", default=None))


@contextmanager
def popup_resolver(resolver: Optional[PopupResolver]) -> Iterator[None]:
    """Install ``resolver`` as the fresh-announcement resolver here.

    The daemon wraps task execution, the live planner tick and the
    direct-action route in this scope. A wait that hits a
    ``fresh-announcement`` guard block then delegates to the daemon's
    existing LP-17 capture-then-dismiss resolver (the same one the
    daemon's tick-end unpause already uses) instead of re-raising —
    the announcement text is recorded BEFORE Enter, and the wait
    retries the plain unpause after the popup clears. Outside the
    scope (plain action calls, tests, CLI), the resolver is None and
    the wait keeps its old loud failure.
    """
    token = _POPUP_RESOLVER.set(resolver)
    try:
        yield
    finally:
        _POPUP_RESOLVER.reset(token)


def unpause_with_guard(client: DFHackClient) -> None:
    """Unpause, recovering the post-load flake only behind the guard.

    ``set_paused(False, send_space=False)`` is the read-safety shape
    every wait uses, but a pristine load (``PAUSE_ON_LOAD:YES``)
    leaves SetPauseState(False) not sticking, and the wait then died
    as ``_Fail`` — which reached the HTTP net as "502 handler failed
    at the transport" while the game and RPC were healthy (affordance
    Arm B tick 1, 2026-12-05; the same flake failed build_workshop in
    Arm A). Space is the proven recovery (ACTIONS.md), but it must
    never go into a modal — and an in-dwarfmode announcement POPUP
    keeps the focus on the map, so focus alone is not proof. The
    decision is the SAME guard the daemon's tick-end retry uses
    (:func:`announcement_popup.space_recovery_guard`).

    A blocked guard re-raises the original ``_Fail`` with one
    exception: when the guard names ``fresh-announcement`` and a
    resolver is installed (:func:`popup_resolver` — task, planner and
    direct-action execution set the daemon's LP-17 resolver), the
    wait delegates to that resolver, then retries the plain unpause
    once. The resolver records the announcement text before it sends
    Enter; the action layer itself still sends no key. A failed or
    refused resolve re-raises the original failure, so a genuinely
    stuck popup ends the step loudly exactly as before.
    """
    try:
        set_paused(client, False, send_space=False)
    except _Fail:
        from .announcement_popup import space_recovery_guard

        guard = space_recovery_guard(client)
        if not guard.get("allowed"):
            if guard.get("blocked") == "fresh-announcement":
                resolver = _POPUP_RESOLVER.get()
                if resolver is not None:
                    try:
                        cleared = bool(resolver())
                    except Exception as exc:  # noqa: BLE001 - the
                        # resolver owns the journal/bus; its failure
                        # is a failed recovery, never a crash.
                        print("dfh actions: fresh-announcement "
                              f"resolver failed: {exc}", flush=True)
                        cleared = False
                    if cleared:
                        print("dfh actions: fresh announcement "
                              "captured and cleared by the daemon "
                              "resolver; retrying the unpause",
                              flush=True)
                        set_paused(client, False, send_space=False)
                        return
            raise
        print("dfh actions: unpause did not stick; Space recovery "
              f"allowed (focus {guard.get('focus')}, reports "
              f"{'empty' if guard.get('reports_empty') else 'stale'})",
              flush=True)
        set_paused(client, False, send_space=True)


def _send_space_key(client: DFHackClient) -> None:
    """Send one Space keypress (down + up) via RFR PassKeyboardEvent.

    Space is the game's pause toggle; used only as the recovery for
    a SetPauseState that did not stick after a reload.
    """
    for ev_type, state in ((2, 1), (3, 0)):
        client.call("PassKeyboardEvent",
                    rfr.KeyboardEvent(type=ev_type, sym=32, state=state,
                                      unicode=32, scancode=0, mod=0),
                    core.EmptyMessage)
        time.sleep(0.05)


#: Sentinel for ``_wait_for_paused(tick_budget=...)``: derive the
#: budget from the wall timeout. An explicit ``None`` opts out
#: (wall bound only — the caller owns a tick bound of its own,
#: e.g. _wait_construction_ticks); an explicit number is the
#: budget in game ticks.
_DERIVE_TICK_BUDGET = object()


def wait_tick_budget(timeout: float) -> Optional[float]:
    """Game-tick budget derived from a wall ``timeout``.

    ``timeout * WAIT_TICKS_PER_WALL_SECOND`` for a finite positive
    timeout; None (no tick bound, wall cap only) for anything
    else — a malformed timeout keeps the old wall-only behaviour
    instead of inventing a bound."""
    if isinstance(timeout, bool) \
            or not isinstance(timeout, (int, float)) \
            or not math.isfinite(timeout) or timeout <= 0:
        return None
    return float(timeout) * WAIT_TICKS_PER_WALL_SECOND


def wait_bound_text(timeout: float,
                    tick_budget: Any = _DERIVE_TICK_BUDGET) -> str:
    """Truthful bound text for a timed-out wait's reason.

    Names both bounds — the game-tick budget that normally fires
    on a fast fort and the wall safety cap — so a failure reason
    never claims "within 120s" when the wait actually ended on
    ticks after 7 s wall (or the reverse)."""
    budget = (wait_tick_budget(timeout)
              if tick_budget is _DERIVE_TICK_BUDGET else tick_budget)
    if budget is None:
        return f"{timeout:g}s"
    return (f"{budget:.0f} game ticks "
            f"({timeout:g}s wall cap)")


def _wait_abs_tick(client: DFHackClient) -> Optional[int]:
    """Absolute game tick (year * 403200 + year_tick), or None.

    One cheap Lua clock read (the advance window's shape); never
    raises — an unreadable clock degrades the wait to its wall
    cap instead of killing it. Tests patch this seam with
    scripted clocks grounded in live-observed ticks."""
    from .announcement_popup import read_game_date

    date = read_game_date(client)
    if date is None:
        return None
    return date[0] * 403200 + date[1]


def _resolve_tick_budget(timeout: float, tick_budget: Any
                         ) -> Optional[float]:
    """Validate/resolve a ``tick_budget`` argument.

    The sentinel derives from ``timeout``; None opts out; a
    finite non-negative number is the budget. Anything else is a
    caller bug and raises ValueError before the game is touched
    — a silently ignored malformed budget would restore the
    wall-only cadence collapse this bound exists to fix."""
    if tick_budget is _DERIVE_TICK_BUDGET:
        return wait_tick_budget(timeout)
    if tick_budget is None:
        return None
    if isinstance(tick_budget, bool) \
            or not isinstance(tick_budget, (int, float)) \
            or not math.isfinite(tick_budget) or tick_budget < 0:
        raise ValueError(
            f"bad tick_budget: {tick_budget!r} "
            f"(want a finite non-negative number of game ticks, "
            f"or None for wall-only)")
    return float(tick_budget)


def _wait_for_paused(client: DFHackClient, predicate: Callable[[], Any],
                     timeout: float, burst: float = 1.0,
                     tick_budget: Any = _DERIVE_TICK_BUDGET) -> Any:
    """Poll ``predicate`` until it returns a truthy value, or None.

    Pause-before-read (the read-safety rule, world-model design §8):
    game state is NEVER read while the game is running. The loop runs
    in bursts: unpause briefly so the game ticks, re-pause (verified),
    then read the predicate while paused. Repeat until the predicate
    holds or a bound expires. The entry pause state
    is restored on exit, even on failure; a restore failure is raised
    as a verification failure (the game is left in a known-reported
    state, never silently running).

    Bounds (game-tick-waits): the wait ends at whichever comes
    first — the game-tick budget (derived from ``timeout`` at
    WAIT_TICKS_PER_WALL_SECOND unless ``tick_budget`` overrides
    it; None = wall only) or the wall ``timeout`` safety cap.
    The clock is read once per iteration while paused, after the
    predicate, so overshoot past the budget is at most one burst
    (~100 ticks on a fast fort, measured 2026-12-14). An
    unreadable clock at entry degrades to the wall cap alone; a
    clock that goes unreadable mid-wait keeps the wall cap; a
    rewind (tick before the entry anchor) never expires the tick
    bound — the wall cap still ends the wait.

    ``burst`` is the unpaused window per iteration in wall seconds
    (~46 game ticks at the measured ~46 ticks/s). One second is enough
    for a job to spawn after a designation is processed, and short
    enough that a read never happens far from a pause. The old pattern
    (unpause for the whole wait, polling probes every 0.25s while the
    game ticked) is what killed DF three times in the live suite on
    2026-11-25 — RPC reads of the jobs list while the game ticks can
    catch a freed struct (one run ended "free(): double free detected
    in tcache 2"). No retries of the underlying mutation — only
    re-reads.

    A transient RPC transport failure (one slow handshake, one
    dropped socket) must not kill a minutes-long wait: the RPC
    server recovers on its own (verified live 2026-11-27 — a farm
    task's finish wait died on a single 5 s handshake timeout after
    ~350 s of healthy bursts, and the game + RPC answered fine
    immediately after). Up to 3 consecutive TransportErrors are
    tolerated with a 1 s backoff; the client reconnects lazily on
    the next call, and the next iteration re-verifies the pause
    before reading. Past 3, or past the deadline, the error
    propagates — a dead game must still fail the wait, never hang
    it. Only transport errors are tolerated: a RemoteError (the
    server answered and refused) is a real answer, not a hiccup.

    VG-46: every ``set_paused`` call here passes
    ``send_space=False`` (VG-42 shape). A modal can arrive
    mid-wait — a force-pause textviewer is exactly where
    SetPauseState(False) is known not to stick — so the default
    would send Space into the modal: into the burst unpause, or
    into the finally restore when the entry state was running.
    The pause (True) calls pass False too, for uniformity with
    ``paused_read`` (VG-42): a modal force-pauses the game, so
    True sticks there and the fallback cannot fire into one —
    and a held report textviewer (which does NOT force-pause,
    VG-51) is up while the game runs, so a True call that failed
    to stick would otherwise inject Space into it.

    The BURST unpause is the one exception (2026-12-05): it goes
    through :func:`unpause_with_guard`, which retries the unstick
    with Space only when the shared VG-46 guard proves no modal
    can be up (map focus + empty-or-stale reports against a fresh
    clock) — the post-load flake the guard already covers on the
    daemon's tick-end path. A fresh-announcement block is resolved in
    place through the daemon's existing LP-17 resolver when one is
    installed (task/planner/direct-action execution); any other
    blocked guard still re-raises, so a modal ends the wait loudly
    with no keypress and is then the dialog advance / LP-17 path's
    problem on the next planner tick.
    """
    budget = _resolve_tick_budget(timeout, tick_budget)
    was_paused = get_paused(client)
    started = time.monotonic()
    deadline = started + timeout
    start_tick = _wait_abs_tick(client) if budget is not None else None
    transport_failures = 0
    try:
        while True:
            try:
                # Read while paused (pause first if the game was running).
                # The pause + verify + read run under the daemon RPC
                # lock (when one is installed): no other pause writer
                # can land between the verify and the read, or
                # between a SetPauseState write and its verify
                # inside set_paused (daemon-poller-unpause).
                with _pause_rpc_lock():
                    if not get_paused(client):
                        set_paused(client, True, send_space=False)
                    value = predicate()
                    # Clock read inside the same lock, while
                    # paused — the tick bound's read obeys the
                    # same read-safety shape as the predicate.
                    now_tick = (_wait_abs_tick(client)
                                if not value and budget is not None
                                and start_tick is not None else None)
                if value:
                    return value
                if now_tick is not None \
                        and now_tick - start_tick >= budget:
                    print(
                        "dfh actions: wait tick budget "
                        f"{budget:.0f} reached "
                        f"({now_tick - start_tick} ticks, "
                        f"{time.monotonic() - started:.1f}s wall; "
                        f"cap {timeout:g}s)", flush=True)
                    return None
                if time.monotonic() >= deadline:
                    return None
                # Burst: let the game tick, then loop back to the paused read.
                # The unpause goes through the shared Space guard so a
                # post-load flake recovers instead of failing the wait
                # (and the task) as a transport error — and a modal
                # still refuses loudly with no keypress.
                unpause_with_guard(client)
                time.sleep(min(burst, max(0.0, deadline - time.monotonic())))
                set_paused(client, True, send_space=False)
            except TransportError:
                transport_failures += 1
                if (transport_failures >= 3
                        or time.monotonic() >= deadline):
                    raise
                time.sleep(1.0)
                continue
            transport_failures = 0
    finally:
        # The check + restore run under the RPC lock (when one is
        # installed) so no writer can slip between the read and
        # the write; a foreign pause owner active now means the
        # state is theirs, not a stale entry state to restore
        # (daemon-poller-unpause).
        with _pause_rpc_lock():
            if get_paused(client) != was_paused:
                if _foreign_pause_owner_active():
                    print("dfh actions: _wait_for_paused restore "
                          "skipped (another pause owner is "
                          "active)", flush=True)
                elif was_paused:
                    set_paused(client, True, send_space=False)
                else:
                    # Restoring "running" is the same flake as the burst
                    # unpause: recover it behind the same guard.
                    unpause_with_guard(client)


def _flag_process_dig(client: DFHackClient) -> None:
    """Tell the game to process dig designations on the next tick.

    Setting dig bits directly (Lua) does not set the game's
    ``process_dig`` flag — only the UI does that — so without this the
    game may not create FellTree/Dig jobs from a designation for a long
    time. Verified live 2026-11-25: a marked tree spawned no FellTree
    job in 65s of ticks, then the job appeared within 2s of calling
    ``dfhack.job.checkDesignationsNow()`` (which just sets that flag).
    The flag is only a hint; it is safe to set while paused.
    """
    client.run_lua("dfhack.job.checkDesignationsNow()")


# -- observation read-backs -------------------------------------------------

def _read_section(client: DFHackClient, section: str,
                  timeout: float = 30.0) -> dict[str, Any]:
    """Read one observe section; a failed section is a transport failure.

    The action cannot be verified without its read-back, so a section
    error means "outcome unknown", not "action failed".
    """
    state = observe.collect(client, sections=(section,), timeout=timeout)
    for err in state.get("errors") or []:
        if err.get("section") == section:
            raise _Fail("transport",
                        f"read-back section {section!r} failed: "
                        f"{err.get('error')}")
    return state[section]


def _map_size(client: DFHackClient) -> tuple[int, int, int]:
    """Map size in tiles (x, y) and z-level count, from the map section."""
    m = _read_section(client, "map")
    x_count, y_count = m["size_tiles"]
    return int(x_count), int(y_count), int(m["z_levels"])


def _check_box(client: DFHackClient, box: tuple[int, ...],
               timeout: float = 30.0) -> None:
    """Validate a (x0,y0,z0,x1,y1,z1) box against the map bounds."""
    if len(box) != 6 or not all(isinstance(v, int) for v in box):
        raise _Fail("precondition", f"bad box: {box!r} (want 6 ints)")
    x0, y0, z0, x1, y1, z1 = box
    if not (x0 <= x1 and y0 <= y1 and z0 <= z1):
        raise _Fail("precondition", f"box corners out of order: {box!r}")
    if z0 != z1:
        # A dig/plant box is one layer: the Lua helpers only touch
        # z0 (act_dig, probe_dig, act_plants, probe_plants), so a
        # multi-z box designated one layer while the Python side
        # verified and reported the whole box (2026-11-27, external
        # review H8). Multi-z work is one box per layer.
        raise _Fail("precondition",
                    f"box {box!r} spans z{z0}..z{z1}: dig boxes are "
                    f"one layer (z0 must equal z1)")
    mx, my, mz = _map_size(client)
    if not (0 <= x0 and x1 < mx and 0 <= y0 and y1 < my
            and 0 <= z0 and z1 < mz):
        raise _Fail("precondition",
                    f"box {box!r} outside map 0..{mx - 1}, 0..{my - 1}, "
                    f"0..{mz - 1}")


# -- actions ----------------------------------------------------------------

def _name_dig_readback_error(error: object) -> str:
    """Name the cause of a dig read-back failure.

    Inside probe_dig.lua the only nil-index is the map block itself,
    so a Lua nil-index error there means the box covers map blocks
    the game never allocated (deep, unrevealed tiles have no tile
    block to read — the live S1 failure, decisions 755/756). Say
    that instead of leaking the Lua line number as the whole story.
    """
    text = str(error or "")
    if "attempt to index a nil value" in text:
        return ("dig read-back failed: the box covers map blocks "
                "the game never allocated (deep, unrevealed tiles "
                "have no tile block to read) — narrow the box to "
                "allocated ground")
    return f"dig read-back failed: {text}"


def _name_dig_act_error(out: dict[str, Any]) -> str:
    """Name the cause of a failed dig write.

    act_dig.lua refuses a box with unallocated tiles as a shape
    precondition, listing them as bad tiles with shape
    'unallocated' — but _helper_or_fail drops bad_tiles, so the
    model would only see "not all tiles are a valid shape" and
    retry the same box forever (the S1 loop). Name the
    unallocated tiles here. Tiles refused for their shape are
    named the same way, grouped by shape: a FLOOR tile in a box
    verified WALL is a tile mined between verification and
    designation (the designate-dig-bad-tile flake, live
    2026-12-06) — the caller can tell that raced box from a
    genuinely bad one only when the shape is named. Malformed
    bad_tiles (not a list, or entries that are not [x, y, shape])
    is ignored, never a crash: the raw error still reads.
    """
    error = out.get("error") or f"act_dig.lua failed: {out!r:.200}"
    bad = out.get("bad_tiles")
    if not isinstance(bad, list):
        return error
    reasons: dict[str, list[str]] = {}
    for t in bad:
        if isinstance(t, (list, tuple)) and len(t) >= 3:
            reasons.setdefault(str(t[2]), []).append(f"{t[0]},{t[1]}")
    if not reasons:
        return error
    parts = []
    for reason, tiles in reasons.items():
        if reason == "unallocated":
            # bad_tiles is capped at 10 by the helper;
            # unallocated_count (when present) is the true total
            # — never under-report it.
            total = out.get("unallocated_count")
            if type(total) is not int or total < len(tiles):
                total = len(tiles)
            parts.append(
                f"{total} tile(s) in the box are unallocated map "
                f"blocks (no tile exists there to designate), e.g. "
                f"{', '.join(tiles[:3])}")
        else:
            parts.append(f"{reason}: {', '.join(tiles[:3])}"
                         + ("..." if len(tiles) > 3 else ""))
    return f"{error} — " + "; ".join(parts)


def designate_dig(client: DFHackClient, box: tuple[int, ...],
                  mode: str = "dig",
                  timeout: float = 30.0) -> ActionResult:
    """Designate a rectangle for digging (or clear it with mode 'clear').

    Verification: a targeted probe counts dig designations in the rect
    before and after. For a set, every tile must end up designated in the
    requested mode; for a clear, none may remain. The game is left paused
    throughout — no Dig job spawns, so no terrain changes (see ACTIONS.md
    for why the job-spawn check lives on chop/gather instead).

    The dig gates (GLM Tier 1) live at the HTTP route, NOT on this
    signature: designate_dig takes only box + mode. The gate inputs
    (surface_z / entrance / allow_*) on this signature grew the
    model catalog past its pin (the catalog renders the real
    parameter names) and made the decider's dig rewrite stuff
    them onto designate_dig decisions — the rewrite sniffs the
    signature for the actions that accept them. The route runs
    digging.check_dig_box with daemon-owned inputs before calling
    this, and strips any model-supplied gate values.
    """
    started = time.monotonic()
    mode_lua = DIG_MODES.get(mode)
    if mode_lua is None:
        raise _Fail("precondition",
                    f"unknown dig mode {mode!r} (choose from "
                    f"{', '.join(sorted(DIG_MODES))})")
    _check_box(client, box, timeout=timeout)
    params = {"x0": box[0], "y0": box[1], "z0": box[2],
              "x1": box[3], "y1": box[4], "z1": box[5], "mode": mode_lua}
    before = _run_helper(client, "probe_dig.lua", params, timeout=timeout)
    if not before.get("ok", False):
        raise _Fail("transport",
                    _name_dig_readback_error(before.get("error")))
    area = (box[3] - box[0] + 1) * (box[4] - box[1] + 1)
    # Not _helper_or_fail: the act's bad_tiles must reach the
    # reason (see _name_dig_act_error), and _helper_or_fail drops
    # them. Kind handling mirrors it (precondition vs verification).
    out = _run_helper(client, "act_dig.lua", params, timeout=timeout)
    if not out.get("ok", False):
        kind = out.get("kind") or "verification"
        if kind not in ("precondition", "verification"):
            kind = "verification"
        # Mirror _helper_or_fail: a refusal over an unknown input
        # name is a precondition, not a failed effect.
        error = out.get("error") or ""
        if kind == "verification" and isinstance(error, str) \
                and error.startswith("unknown "):
            kind = "precondition"
        raise _Fail(kind, _name_dig_act_error(out))
    if mode != "clear":
        # The game only acts on the designation once its process_dig
        # flag is set (see _flag_process_dig); set it now so the Dig
        # jobs appear on later ticks. The game stays paused, so nothing
        # spawns during this action.
        _flag_process_dig(client)
    after = _run_helper(client, "probe_dig.lua", params, timeout=timeout)
    if not after.get("ok", False):
        raise _Fail("transport",
                    _name_dig_readback_error(after.get("error")))
    took_ms = round((time.monotonic() - started) * 1000)
    if mode == "clear":
        good = after["dig_total"] == 0
        want = "0 designated tiles"
    else:
        by_type = {e["type"]: e["count"]
                   for e in after.get("dig_by_type") or []}
        good = (after["dig_total"] == area
                and by_type.get(mode_lua, 0) == area)
        want = f"{area} tiles designated {mode_lua}"
    if not good:
        unallocated = after.get("unallocated") or 0
        return ActionResult(
            ok=False, action="designate_dig",
            before={"dig_total": before["dig_total"]},
            after={"dig_total": after["dig_total"],
                   "dig_by_type": after.get("dig_by_type")},
            reason=(f"dig designation not verified: wanted {want}, "
                    f"observed {after['dig_total']} designated tiles "
                    f"in the rect"),
            error_kind="verification", took_ms=took_ms,
            detail={"box": list(box), "mode": mode,
                    "set": out.get("set"), "cleared": out.get("cleared"),
                    "unallocated": unallocated,
                    "skipped_unallocated":
                        out.get("skipped_unallocated", 0)})
    return ActionResult(
        ok=True, action="designate_dig",
        before={"dig_total": before["dig_total"]},
        after={"dig_total": after["dig_total"],
               "dig_by_type": after.get("dig_by_type")},
        reason=(f"{after['dig_total']} tiles designated {mode_lua}"
                if mode != "clear"
                else "designations cleared")
        + f" in rect {list(box)}",
        took_ms=took_ms,
        detail={"box": list(box), "mode": mode,
                "set": out.get("set"), "cleared": out.get("cleared"),
                "unallocated": after.get("unallocated") or 0,
                "skipped_unallocated":
                    out.get("skipped_unallocated", 0)})


#: CLI smooth kind -> designation.smooth integer. The field is a
#: plain int, not an enum — there is no df.tile_smooth_designation
#: (probed live 2026-12-04: the global is nil). Values are DFHack's
#: own quickfort dig module (hack/scripts/internal/quickfort/dig.lua,
#: values_run): 0 = none, 1 = smooth, 2 = engrave.
SMOOTH_VALUES: dict[str, int] = {
    "smooth": 1,
    "engrave": 2,
    "clear": 0,
}


def _name_smooth_readback_error(error: object) -> str:
    """Name the cause of a smooth read-back failure.

    Inside probe_smooth.lua the only nil-index is the map block
    itself, so a Lua nil-index error there means the box covers map
    blocks the game never allocated (deep, unrevealed tiles have no
    tile block to read — the live S1 failure, decisions 755/756).
    Say that instead of leaking the Lua line number as the whole
    story.
    """
    text = str(error or "")
    if "attempt to index a nil value" in text:
        return ("smooth read-back failed: the box covers map blocks "
                "the game never allocated (deep, unrevealed tiles "
                "have no tile block to read) — narrow the box to "
                "allocated ground")
    return f"smooth read-back failed: {text}"


def _name_smooth_act_error(out: dict[str, Any]) -> str:
    """Name the cause of a failed smooth/engrave write.

    act_smooth.lua refuses a box with invalid tiles as a shape
    precondition, listing them as bad tiles with [x, y, reason] —
    but _helper_or_fail drops bad_tiles, so the model would only
    see "not all tiles are valid" and retry the same box forever
    (the S1 dig loop). Name the reasons here, and the unallocated
    tiles (bad_tiles is capped at 10; unallocated_count is the
    true total — never under-report it). Malformed bad_tiles is
    ignored, never a crash: the raw error still reads.
    """
    error = out.get("error") or f"act_smooth.lua failed: {out!r:.200}"
    bad = out.get("bad_tiles")
    if not isinstance(bad, list):
        return error
    reasons: dict[str, list[str]] = {}
    for t in bad:
        if isinstance(t, (list, tuple)) and len(t) >= 3:
            reasons.setdefault(str(t[2]), []).append(f"{t[0]},{t[1]}")
    if not reasons:
        return error
    parts = []
    for reason, tiles in sorted(reasons.items()):
        if reason == "unallocated":
            total = out.get("unallocated_count")
            if type(total) is not int or total < len(tiles):
                total = len(tiles)
            parts.append(
                f"{total} tile(s) are unallocated map blocks (no "
                f"tile exists there to designate), e.g. "
                f"{', '.join(tiles[:3])}")
        else:
            parts.append(f"{reason}: {', '.join(tiles[:3])}"
                         + ("..." if len(tiles) > 3 else ""))
    return f"{error} — " + "; ".join(parts)


def _designate_smooth_impl(client: DFHackClient, box: tuple[int, ...],
                           action: str, kind: str,
                           timeout: float = 30.0) -> ActionResult:
    """Shared core of designate_smooth / designate_engrave.

    Verification: a targeted probe counts smooth designations in the
    rect before and after, split by value (1 = smooth, 2 = engrave).
    For a set, every tile must end up designated with the requested
    value; for a clear, none may remain. The game is left paused
    throughout — no DetailWall/DetailFloor job spawns, so no terrain
    changes (the designation is consumed when the game creates the
    job, so the bits are only readable while paused).
    """
    started = time.monotonic()
    if kind not in SMOOTH_VALUES:
        raise _Fail("precondition",
                    f"unknown smooth kind {kind!r} (choose from "
                    f"{', '.join(sorted(SMOOTH_VALUES))})")
    _check_box(client, box, timeout=timeout)
    params = {"x0": box[0], "y0": box[1], "z0": box[2],
              "x1": box[3], "y1": box[4], "z1": box[5], "kind": kind}
    before = _run_helper(client, "probe_smooth.lua", params,
                         timeout=timeout)
    if not before.get("ok", False):
        raise _Fail("transport",
                    _name_smooth_readback_error(before.get("error")))
    area = (box[3] - box[0] + 1) * (box[4] - box[1] + 1)
    # Not _helper_or_fail: the act's bad_tiles must reach the
    # reason (see _name_smooth_act_error), and _helper_or_fail drops
    # them. Kind handling mirrors it (precondition vs verification).
    out = _run_helper(client, "act_smooth.lua", params, timeout=timeout)
    if not out.get("ok", False):
        kind_out = out.get("kind") or "verification"
        if kind_out not in ("precondition", "verification"):
            kind_out = "verification"
        # Mirror _helper_or_fail: a refusal over an unknown input
        # name is a precondition, not a failed effect.
        error = out.get("error") or ""
        if kind_out == "verification" and isinstance(error, str) \
                and error.startswith("unknown "):
            kind_out = "precondition"
        raise _Fail(kind_out, _name_smooth_act_error(out))
    if kind != "clear":
        # The game only acts on the designation once its process_dig
        # flag is set (see _flag_process_dig); set it now so the
        # DetailWall/DetailFloor jobs appear on later ticks. The
        # game stays paused, so nothing spawns during this action.
        _flag_process_dig(client)
    after = _run_helper(client, "probe_smooth.lua", params,
                        timeout=timeout)
    if not after.get("ok", False):
        raise _Fail("transport",
                    _name_smooth_readback_error(after.get("error")))
    took_ms = round((time.monotonic() - started) * 1000)
    before_counts = {"smooth_total": before["smooth_total"],
                     "smooth_count": before["smooth_count"],
                     "engrave_count": before["engrave_count"]}
    after_counts = {"smooth_total": after["smooth_total"],
                    "smooth_count": after["smooth_count"],
                    "engrave_count": after["engrave_count"]}
    if kind == "clear":
        good = after["smooth_total"] == 0
        want = "0 designated tiles"
    else:
        key = "smooth_count" if kind == "smooth" else "engrave_count"
        good = (after["smooth_total"] == area
                and after[key] == area)
        want = f"{area} tiles designated {kind}"
    if not good:
        unallocated = after.get("unallocated") or 0
        return ActionResult(
            ok=False, action=action,
            before=before_counts, after=after_counts,
            reason=(f"{kind} designation not verified: wanted {want}, "
                    f"observed {after['smooth_total']} designated tiles "
                    f"in the rect"),
            error_kind="verification", took_ms=took_ms,
            detail={"box": list(box), "kind": kind,
                    "set": out.get("set"), "cleared": out.get("cleared"),
                    "unallocated": unallocated,
                    "skipped_unallocated":
                        out.get("skipped_unallocated", 0)})
    return ActionResult(
        ok=True, action=action,
        before=before_counts, after=after_counts,
        reason=(f"{after['smooth_total']} tiles designated {kind}"
                if kind != "clear"
                else "designations cleared")
        + f" in rect {list(box)}",
        took_ms=took_ms,
        detail={"box": list(box), "kind": kind,
                "set": out.get("set"), "cleared": out.get("cleared"),
                "unallocated": after.get("unallocated") or 0,
                "skipped_unallocated":
                    out.get("skipped_unallocated", 0)})


def designate_smooth(client: DFHackClient, box: tuple[int, ...],
                     mode: str = "smooth",
                     timeout: float = 30.0) -> ActionResult:
    """Designate a rectangle for smoothing (or clear it with mode 'clear').

    Only natural stone floors/walls can be smoothed (soil and
    constructions are refused, as is an already-smooth tile). The
    smoothing itself is a DetailWall/DetailFloor job done by a dwarf
    with the DETAIL labor — the action only designates, while paused,
    and verifies the designation bits on re-read.
    """
    if mode not in ("smooth", "clear"):
        raise _Fail("precondition",
                    f"unknown smooth mode {mode!r} (choose from "
                    f"smooth, clear)")
    return _designate_smooth_impl(client, box, "designate_smooth",
                                  mode, timeout=timeout)


def designate_engrave(client: DFHackClient, box: tuple[int, ...],
                      mode: str = "engrave",
                      timeout: float = 30.0) -> ActionResult:
    """Designate a rectangle for engraving (or clear it with mode 'clear').

    The tile must already be SMOOTH: the game does not enforce
    smooth-first itself — smooth=2 on a rough tile spawns a
    DetailWall/DetailFloor job that SMOOTHS the tile and never
    engraves it (proved live 2026-12-04, scratch job 94) — so the
    action refuses a rough tile outright rather than silently
    producing a smooth instead of an engrave. An already-engraved
    tile is refused the same way (a wall can only be engraved once).
    The engraving itself is a DetailWall/DetailFloor job done by a
    dwarf with the DETAIL labor — the action only designates, while
    paused, and verifies the designation bits on re-read.
    """
    if mode not in ("engrave", "clear"):
        raise _Fail("precondition",
                    f"unknown engrave mode {mode!r} (choose from "
                    f"engrave, clear)")
    return _designate_smooth_impl(client, box, "designate_engrave",
                                  mode, timeout=timeout)


def _pick_census(client: DFHackClient,
                 timeout: float) -> Optional[dict[str, int]]:
    """The live pick census, or None when the probe fails — a
    failed census is "unknown", never zeros (the reason must not
    claim "picks in play: 0" when the probe errored). Shared by
    the claim watch's two failure branches (cancelled / unclaimed)
    so the two cannot drift apart."""
    from . import digging
    try:
        probe = _run_helper(client, "probe_picks.lua",
                            {"pick_subtype": digging.PICK_SUBTYPE},
                            timeout=timeout)
        return digging.pick_census(probe.get("weapons"))
    except Exception:  # noqa: BLE001 - a failed census is
        # "unknown", never a reason to keep waiting
        return None


def _census_text(census: Optional[dict[str, int]]) -> str:
    """The pick census as a reason suffix, or "(pick census
    unavailable)" — a failed census is "unknown", never zeros."""
    if census is None:
        return "(pick census unavailable)"
    return (f"(picks in play: {census['in_play']}, on the "
            f"ground: {census['on_ground']}, held by a "
            f"citizen: {census['held_by_citizen']}, "
            f"forbidden: {census['forbidden']})")


def _drop_already_dug_before(
    before_shapes: dict[tuple[int, int, int], Optional[str]],
    post: Optional[frozenset[str]],
    shapes: Optional[dict[tuple[int, int, int], Optional[str]]] = None,
) -> None:
    """Drop tiles already in post-dig shape from a before-state.

    verify_dig fails any tile whose before-shape is already one
    of the mode's post-dig shapes ("already FLOOR before the dig
    — no carve observed"), which is exactly the state of a tile
    dug by an earlier call. A tile this call did not dig must
    not fail the completion watch — but only tiles ALREADY dug
    are dropped: ``shapes`` is the evidence (the before-shapes
    themselves on the dedupe path, the re-read current shapes on
    the retry path), and a tile in any other shape stays, so the
    watch still fails it honestly. The narrowed tiles keep their
    before-shapes, so the 2026-12-05 false-positive guard still
    stands for them — a cancelled job leaves its tiles WALL, and
    the terrain check fails the box.
    """
    if post is None:
        return
    source = before_shapes if shapes is None else shapes
    for tile, shape in list(source.items()):
        if shape is not None and shape in post:
            before_shapes.pop(tile, None)


def _designate_with_race_retry(
    client: DFHackClient, box: tuple[int, ...], mode: str,
    timeout: float,
    before_shapes: dict[tuple[int, int, int], Optional[str]],
    original: _Fail,
) -> Optional[tuple[ActionResult,
                     list[tuple[tuple[int, int, int], Optional[str]]]]]:
    """Retry a refused dig designation once, after re-verifying the box.

    designate-dig-bad-tile-flake (live 2026-12-06): act_dig.lua is
    the first shape gate on the dig path — digging.check_dig_box
    does not gate on tile shape — so a tile a miner finishes
    digging between this call's verification and the designation
    is refused as a bad tile ("not all tiles are a valid shape
    for Default"), even though the box was verified WALL moments
    earlier. The same refusal fires on a re-run over a box that
    entered the call already partly dug: the tiles dug by the
    earlier call are FLOOR at verification time, so nothing
    "changed" during this call — the first version of this helper
    narrowed only tiles unchanged since verification and kept
    re-designating the already-dug ones, failing the same way
    again (and verify_dig then failed the whole box on the
    pre-dug tiles even after the narrowed dig completed: live
    2026-12-06, scratch fort, job 13416). The shape that decides
    designatability is the CURRENT shape against act_dig.lua's
    allowed table (digging.ALLOWED_DIG_SHAPES), not the shape at
    verification time: a tile is kept only while its current
    shape is allowed for the mode, and dropped otherwise —
    whether it raced out from under the call or was dug before
    the call started.

    Returns (result, dropped_tiles), or None when every tile is
    already in the mode's expected post-dig shape (the dig is
    already done — the caller returns ok with that verdict).
    Re-raises ``original`` when no tile can be dropped (nothing
    to narrow — the box is uniformly valid for the mode, so the
    refusal is not a shape race), when a tile cannot be re-read,
    when every tile is undesignatable but not in its post-dig
    shape, or when the retry itself fails. One retry only, never
    a loop. The dropped tiles are returned so the caller can
    drop the already-dug ones from the before-state the
    completion watch verifies against — see the call site.
    """
    from . import digging

    tiles = [(x, y, z)
             for x in range(box[0], box[3] + 1)
             for y in range(box[1], box[4] + 1)
             for z in range(box[2], box[5] + 1)]
    current = digging.tile_shapes(client, tiles)
    allowed = digging.ALLOWED_DIG_SHAPES.get(mode)
    if allowed is None:
        raise original
    keep: list[tuple[int, int, int]] = []
    dropped: list[tuple[int, int, int]] = []
    for tile in tiles:
        before = before_shapes.get(tile)
        cur = current.get(tile)
        if before is None or cur is None:
            # Unreadable then or now: cannot prove a race.
            raise original
        if cur[0] in allowed:
            keep.append(tile)
        else:
            dropped.append(tile)
    if not dropped:
        # Nothing to narrow: every tile is still valid for the
        # mode, so the refusal is not a shape race.
        raise original
    if not keep:
        # Every tile is undesignatable: already dug only when
        # each landed in the mode's expected post-dig shape.
        post = digging.EXPECTED_DIG_SHAPE.get(mode)
        if post is None:
            raise original
        if all(current[t][0] in post for t in dropped):
            return None
        raise original
    # Narrow to the designatable tiles, grouped into row runs
    # (designate_dig takes rectangles).
    runs: list[tuple[int, ...]] = []
    by_row: dict[tuple[int, int], list[int]] = {}
    for (x, y, z) in keep:
        by_row.setdefault((y, z), []).append(x)
    for (y, z), xs in sorted(by_row.items()):
        xs.sort()
        start = prev = xs[0]
        for x in xs[1:]:
            if x == prev + 1:
                prev = x
            else:
                runs.append((start, y, z, prev, y, z))
                start = prev = x
        runs.append((start, y, z, prev, y, z))
    before_total = 0
    after_total = 0
    try:
        for run in runs:
            res = designate_dig(client, run, mode=mode, timeout=timeout)
            if not res.ok:
                raise original
            before_total += (res.before or {}).get("dig_total") or 0
            after_total += (res.after or {}).get("dig_total") or 0
    except _Fail:
        raise original
    dropped_detail = [[x, y, z, before_shapes[(x, y, z)],
                       current[(x, y, z)][0]] for (x, y, z) in dropped]
    dropped_shapes = [(tile, current[tile][0]) for tile in dropped]
    return (ActionResult(
        ok=True, action="designate_dig",
        before={"dig_total": before_total},
        after={"dig_total": after_total},
        reason=(f"{after_total} tiles designated {DIG_MODES[mode]} "
                f"after dropping {len(dropped)} tile(s) not valid "
                f"for {DIG_MODES[mode]}"),
        detail={"box": list(box), "mode": mode,
                "narrowed_to": [list(r) for r in runs],
                "dropped_tiles": dropped_detail}), dropped_shapes)


def dig_to_completion(client: DFHackClient, box: tuple[int, ...],
                      mode: str = "dig",
                      job_timeout: float = DEFAULT_JOB_TIMEOUT,
                      complete_timeout: float = 180.0,
                      claim_timeout: float = CLAIM_TIMEOUT,
                      timeout: float = 30.0,
                      surface_z: Optional[int] = None,
                      entrance: Optional[Any] = None,
                      allow_new_entrance: bool = False,
                      allow_cavern: bool = False,
                      buildings: Optional[Any] = None,
                      accept_water: bool = False) -> ActionResult:
    """The end-to-end dig loop (the digging gap): check the site,
    designate, wait for a Dig job to spawn, wait for the dig to
    complete (designation gone AND terrain changed).

    The site check (digging.check_dig_box) runs first and refuses
    unreachable / hazardous sites before anything is designated — a
    down-stair on buried soil sets the bits but the game never turns
    it into a job, and a down-stair over magma floods the fort. It
    also refuses a dig that would open a new hole to open sky away
    from the planned ``entrance`` (§7.2) and a dig whose path hits
    cavern space (§7.3), unless the deliberate per-dig flags
    ``allow_new_entrance`` / ``allow_cavern`` are set. ``entrance``
    is the daemon's derived dig site, injected by the daemon —
    never by the model (a model-supplied entrance would bypass
    the §7.2 gate). With no entrance known the gate fails closed.
    The job wait uses the burst pattern (_wait_for_paused: short
    unpaused bursts, reads only while paused) and only a NEW job id
    counts as spawn evidence (a stale Dig job from an earlier dig
    must not) — unless a non-suspended job of the right type already
    covers the tiles, in which case the action does NOT re-designate
    and waits on that job instead (LP-13 dedupe, 2026-11-29: four
    duplicate CarveDownwardStaircase jobs at one tile, one per timed
    out tick). Completion is verified by digging.verify_dig, not by
    the job disappearing (Dig jobs can linger in the list after the
    terrain changes). verify_dig also gets each tile's tiletype
    SHAPE as observed before designation, so a tile already in its
    post-dig shape cannot verify — a designation that merely
    vanished on an already-dug tile is not a completed dig
    (2026-12-05 false positive). The shape, not the column class,
    is the before-state: the class cannot tell STAIR_UP from
    STAIR_DOWN, and DownStair on STAIR_UP is the legitimate
    stairwell extension. ``accept_water`` (default False) is passed
    through to that check: only the flood drain's tunnel passes
    it, because a drain tunnel fills with water as it is dug and
    a dug tile reading "water" is the drain working, not a breach.
    Every other dig keeps the strict rule. Between spawn and
    completion runs the claim
    watch (2026-12-02, Udibendok): a posted job no miner claims
    within ``claim_timeout`` is unclaimable, not slow — the live
    case is a fort whose only working miner holds no pick — so the
    action fails fast with a RECOGNIZED reason (the pick census
    rides in the detail) instead of burning the full completion
    wait. The planner's _cause_still_holds recognises that reason
    and unblocks the dig when a miner holds a pick again. A job the
    game CANCELS after the claim is a different failure (G3,
    2026-12-02, S1): the job and its designation are both gone
    while the terrain is unchanged — a never-claimed job keeps
    both, so that triple is the cancel signature, not a slow claim.
    The reason then says so (digging.DIG_CANCELLED_REASON) instead
    of blaming a slow claim, and the planner blocks the site while
    a building overlaps it instead of retrying it forever. The
    triple is checked on the JOB'S OWN TILE, not the whole box:
    in a multi-tile box one tile's job can be cancelled while its
    siblings still hold designations (the flood drain's outlet
    box, 2026-12-04: the edge tile's job cancelled as
    inappropriate, the box still reporting designations left, so
    the watch timed out as "was not claimed" for a job the game
    had cancelled) — the whole-box check alone misses it.
    """
    from . import digging
    started = time.monotonic()
    if mode not in DIG_JOB_TYPES:
        # 'clear' (and any unknown mode) has no job type: there is
        # nothing to wait for, and the bare DIG_JOB_TYPES index
        # below used to raise KeyError — which act() does not catch
        # — killing the caller instead of failing the action
        # (2026-11-27, external review H7). Clearing designations
        # is designate_dig's job, not this loop's.
        raise _Fail("precondition",
                    f"dig_to_completion has no job for mode {mode!r} "
                    f"(choose from {', '.join(sorted(DIG_JOB_TYPES))}); "
                    f"use designate_dig to clear designations")
    # 1. Site check (paused read): reachable + no hazard.
    check = digging.check_dig_box(client, box, mode,
                                  surface_z=surface_z,
                                  entrance=entrance,
                                  allow_new_entrance=allow_new_entrance,
                                  allow_cavern=allow_cavern,
                                  buildings=buildings)
    if not check["ok"]:
        raise _Fail("precondition",
                    f"dig site refused: {check['reason']}")
    # 2. Capture the Dig jobs already at these tiles (a stale job
    # from an earlier dig must not count as spawn evidence).
    tiles = [[x, y, z] for x in range(box[0], box[3] + 1)
             for y in range(box[1], box[4] + 1)
             for z in range(box[2], box[5] + 1)]
    # The job type depends on the mode (a down-stair is a
    # CarveDownwardStaircase job, not a Dig job — see DIG_JOB_TYPES).
    job_types = [DIG_JOB_TYPES[mode]]
    before = _run_helper(client, "probe_jobs_at.lua",
                         {"tiles": tiles, "types": job_types},
                         timeout=timeout)
    before_jobs = before.get("jobs") or []
    before_ids = {j["id"] for j in before_jobs}
    # 2a. Capture each tile's tiletype SHAPE before designation:
    # the verify_dig false positive (2026-12-05) — a tile that
    # already reads the mode's expected post-dig class verifies
    # "complete" with no carve ever happening, so a cancelled job
    # on an already-dug tile looked like a completed dig. verify_dig
    # gets this before-state and refuses a tile already in its
    # post-dig shape. One batch probe for the box; a tile the probe
    # could not read is absent (unknown, never a failure). In the
    # dedupe branch this is still pre-carve: a live job means its
    # tile is not yet dug. The shape, not the column class, is
    # captured: the class cannot tell STAIR_UP from STAIR_DOWN,
    # and DownStair on STAIR_UP is the legitimate stairwell
    # extension.
    before_shapes: dict[tuple[int, int, int], Optional[str]] = {}
    for _tile, (_shape, _depth) in digging.tile_shapes(
            client, [tuple(t) for t in tiles]).items():
        before_shapes[_tile] = _shape
    # 2b. Dedupe (LP-13, 2026-11-29, live): four CarveDownwardStaircase
    # jobs (5430/5459/5476/5505) piled up at the deep down-stair
    # tile [95, 96] (room level) because every timed-out
    # dig_to_completion re-designated the same tile. If a
    # non-suspended job of the right type already covers the tiles,
    # do NOT designate again — wait on that job instead. A suspended
    # job (suspend True) does not count: the game will not work it,
    # so the designation must be re-laid. A missing suspend key
    # (old Lua, or the offline mock) reads as not suspended.
    des = None
    job = None
    existing = [j for j in before_jobs
                if j.get("suspend") is not True]
    if existing:
        job = existing[0]
        # The live job bypasses the designate retry below, so the
        # pre-dug tiles must be dropped from the before-state
        # HERE, or the completion watch fails the whole box on
        # them: live 2026-12-06, scratch fort — phase E always
        # designated the box before calling dig_to_completion, so
        # the call deduped onto the rig's own job and verify
        # timed out on the pre-dug tile (job 14310, box x=109)
        # even though the narrowed designate + pop below were
        # never reached. Same evidence as the retry path, from
        # the before-shapes captured at step 2a.
        _drop_already_dug_before(
            before_shapes, digging.EXPECTED_DIG_SHAPE.get(mode))
    else:
        # 3. Designate — with one re-verify-and-narrow retry on a
        # shape refusal (see _designate_with_race_retry): a tile
        # mined between this call's verification and the
        # designation is refused by act_dig.lua as a bad tile.
        try:
            des = designate_dig(client, box, mode=mode, timeout=timeout)
        except _Fail as exc:
            if exc.kind != "precondition":
                raise
            retried = _designate_with_race_retry(
                client, box, mode, timeout, before_shapes, exc)
            if retried is None:
                # Every tile is already in its post-dig shape: the
                # dig is already done; no designation was laid.
                took_ms = round((time.monotonic() - started) * 1000)
                return ActionResult(
                    ok=True, action="dig_to_completion",
                    before={"dig_total": None},
                    after={"dig_total": None},
                    reason=(f"box {list(box)} {mode}: already dug — "
                            f"terrain already in post-dig shape "
                            f"(tiles were dug before the designation "
                            f"landed), nothing designated"),
                    took_ms=took_ms,
                    detail={"box": list(box), "mode": mode,
                            "already_dug": True})
            des, dropped_tiles = retried
            # The dropped tiles this call did not dig must not fail
            # the completion watch (live 2026-12-06: job 13416 dug
            # the narrowed tiles, but the watch timed out on the
            # two pre-dug ones).
            _drop_already_dug_before(
                before_shapes, digging.EXPECTED_DIG_SHAPE.get(mode),
                dict(dropped_tiles))
        if not des.ok:
            return des
        # 4. Wait for a NEW Dig job at one of the tiles.
        def _job() -> Any:
            cur = _run_helper(client, "probe_jobs_at.lua",
                              {"tiles": tiles, "types": job_types},
                              timeout=timeout)
            fresh = [j for j in cur.get("jobs") or []
                     if j["id"] not in before_ids]
            return fresh[0] if fresh else None

        job = _wait_for_paused(client, _job, job_timeout)
        took_ms = round((time.monotonic() - started) * 1000)
        if not job:
            return ActionResult(
                ok=False, action="dig_to_completion",
                before={"dig_total": des.before.get("dig_total")},
                after={"dig_total": des.after.get("dig_total")},
                reason=(f"designation set ({des.after.get('dig_total')} "
                        f"tiles) but no Dig job appeared at their tiles "
                        f"within {wait_bound_text(job_timeout)} of unpausing — the site "
                        f"may be unreachable (see digging.check_dig_site)"),
                error_kind="timeout", took_ms=took_ms,
                detail={"box": list(box), "mode": mode,
                        "site_check": check["reason"]})
    # 4b. Claim watch (2026-12-02, Udibendok): a posted dig job no
    # miner claims within the watch is unclaimable WHEN no miner
    # holds a pick — the live case is a fort whose only working
    # miner holds no pick (the pick sits on the ground 194 steps
    # away and no miner fetches it in 90k+ ticks; the other MINE
    # holder is insane and the third is dead). When a citizen DOES
    # hold a pick the claim is slow, not impossible (live: a
    # pick-holding miner took ~15-25k ticks to claim a posted
    # down-stair while busy farming, and the watch fired first) —
    # so the failure reason depends on the census (see below):
    # the no-pick reason blocks the dig until a pick is held,
    # the pick-held reason does not block and the dig is retried
    # next tick. Waiting the full completion timeout on an
    # unclaimed job burns the tick and re-arms the loop detector,
    # so fail fast with a RECOGNIZED reason either way. Claim
    # precedes the fetch, so a miner who will fetch a pick claims
    # first — the watch does not cut off a fetch.
    # In the dedupe branch nothing was designated this call, so
    # the designation counts are None rather than a fresh read.
    _dig_before = des.before.get("dig_total") if des else None
    _dig_after = des.after.get("dig_total") if des else None

    def _dig_flip_pending(verify: dict[str, Any]) -> bool:
        """True when a stair tile verified not-complete may still
        flip: its current shape is a stair shape the mode's carve
        turns into its post-dig shape. The stair flip lags the job
        disappearing (proven live 2026-12-05, twice: an extension
        returned ok in 1.5 s with the shape still STAIR_UP, and the
        flip to STAIR_UPDOWN landed within 10 s of unpaused time)
        — so a job-gone + designation-gone + not-yet-flipped stair
        is a carve in flight, not a cancel. A verify without shapes
        (offline mocks, or a mode that never probes them) never
        pends: the old immediate cancel verdict stands."""
        shapes = verify.get("shapes")
        if not isinstance(shapes, dict):
            return False
        post = digging.EXPECTED_DIG_SHAPE.get(mode)
        if post is None:
            return False
        for shape in shapes.values():
            if (isinstance(shape, str) and shape.startswith("STAIR_")
                    and shape not in post):
                return True
        return False

    def _claimed() -> Any:
        cur = _run_helper(client, "probe_jobs_at.lua",
                          {"tiles": tiles, "types": job_types},
                          timeout=timeout)
        for j in cur.get("jobs") or []:
            if j.get("id") == job.get("id"):
                return j if j.get("worker") is not None else None
        # The job is gone: it may have completed between polls —
        # or the game may have cancelled it (G3: a claimed dig the
        # game cancels takes the job AND its designation with it
        # while the terrain stays unchanged; a job nobody claimed
        # keeps both). The triple — job gone, designation gone,
        # terrain unchanged — is the cancel signature. It is
        # checked on the JOB'S OWN TILE, not the whole box: in a
        # multi-tile box one tile's job can be cancelled (the
        # flood drain's outlet box: the edge tile's job cancelled
        # as inappropriate while its siblings still hold
        # designations) and the whole-box check then still reports
        # designations left, so the watch timed out as "was not
        # claimed" for a job the game had cancelled (2026-12-04).
        pos = job.get("pos") if isinstance(job, dict) else None
        if isinstance(pos, (list, tuple)) and len(pos) == 3 \
                and all(isinstance(v, int)
                        and not isinstance(v, bool) for v in pos):
            tile_box = (pos[0], pos[1], pos[2],
                        pos[0], pos[1], pos[2])
            tv = digging.verify_dig(client, tile_box, mode,
                                    accept_water=accept_water,
                                    before=before_shapes)
            if tv["designations_left"] == 0 and not tv["complete"]:
                if _dig_flip_pending(tv):
                    # The carve may still be in flight: keep
                    # polling instead of declaring a cancel (the
                    # claim timeout bounds the grace, and the
                    # completion wait below is the backstop).
                    return None
                return {"cancelled": tv}
            if tv["complete"]:
                # The job's tile is dug, so the job WAS claimed
                # (only a claimed job digs its tile). If the whole
                # box is done too, the dig is complete; otherwise
                # the claim is proven and the completion wait below
                # is the backstop — return the job so the watch
                # succeeds instead of timing out on a dead id.
                v = digging.verify_dig(client, box, mode,
                                       accept_water=accept_water,
                                       before=before_shapes)
                if v["complete"]:
                    return {"completed": v}
                return job
        v = digging.verify_dig(client, box, mode,
                               accept_water=accept_water,
                               before=before_shapes)
        if v["complete"]:
            return {"completed": v}
        if v["designations_left"] == 0:
            if _dig_flip_pending(v):
                return None
            return {"cancelled": v}
        return None

    claimed = _wait_for_paused(client, _claimed, claim_timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    if claimed is None:
        # The watch timed out. If the job vanished while the tile
        # never flipped, that is the G3 cancel (delayed by the
        # stair-flip grace in _claimed), not a slow claim — say so,
        # with the same verdict the watch itself returns. A job
        # still listed is a slow claim, as before; a failed probe
        # leaves the verdict unknown (also as before).
        _vanished = False
        _cur0: Optional[dict[str, Any]] = None
        try:
            _gone = _run_helper(client, "probe_jobs_at.lua",
                                {"tiles": tiles, "types": job_types},
                                timeout=timeout)
            _cur0 = digging.verify_dig(
                client, box, mode, accept_water=accept_water,
                before=before_shapes)
            _vanished = not any(
                j.get("id") == job.get("id")
                for j in _gone.get("jobs") or [])
        except Exception:  # noqa: BLE001 - unknown stays unclaimed
            _vanished = False
            _cur0 = None
        if (_vanished and _cur0 is not None
                and _cur0["designations_left"] == 0
                and not _cur0["complete"]):
            claimed = {"cancelled": _cur0}
    if isinstance(claimed, dict) and claimed.get("cancelled") is not None:
        # G3 (S1, 2026-12-02): the game cancelled the claimed dig
        # — this is NOT a slow claim, so the reason must not carry
        # either claim-watch phrase (the planner blocks a cancelled
        # site while a building overlaps it, and never blocks a
        # slow claim). The pick census still rides along: a cancel
        # with no pick held is a different fort state than a cancel
        # with one held, and the detail says which.
        cancelled = claimed["cancelled"]
        census = _pick_census(client, timeout)
        return ActionResult(
            ok=False, action="dig_to_completion",
            before={"dig_total": _dig_before},
            after={"dig_total": _dig_after},
            reason=(f"Dig job {job.get('id')} was "
                    f"{digging.DIG_CANCELLED_REASON}: job and "
                    f"designation both gone, terrain unchanged — "
                    f"{cancelled['reason']} "
                    f"{_census_text(census)}"),
            error_kind="timeout", took_ms=took_ms,
            detail={"box": list(box), "mode": mode,
                    "job": job, "verify": cancelled, "picks": census,
                    "cancelled": True})
    if claimed is None:
        # A failed census is "unknown", never zeros: the reason
        # must not claim "picks in play: 0" when the probe errored.
        census = _pick_census(client, timeout)
        census_txt = _census_text(census)
        cur = digging.verify_dig(client, box, mode,
                                 accept_water=accept_water,
                                 before=before_shapes)
        # Which reason the failure carries depends on the census:
        # "no miner holds a pick" is only true when no citizen
        # holds one. When a citizen DOES hold a pick, the job is
        # unclaimed-but-claimable — the claim is slow (live
        # 2026-12-02, Udibendok: a pick-holding miner took
        # ~15-25k ticks to claim a posted down-stair while busy
        # farming) — so the reason says so, and the planner
        # retries next tick instead of blocking on a false
        # no-pick. A failed census is "unknown": it reads as the
        # no-pick reason (the planner then fails closed on the
        # missing picks), never as a held pick.
        if census is not None and census.get("held_by_citizen", 0) > 0:
            claim_reason = digging.PICK_HELD_UNCLAIMED_REASON
        else:
            claim_reason = digging.NO_PICK_CLAIM_REASON
        return ActionResult(
            ok=False, action="dig_to_completion",
            before={"dig_total": _dig_before},
            after={"dig_total": _dig_after},
            reason=(f"Dig job {job.get('id')} was not claimed by "
                    f"any miner within {wait_bound_text(claim_timeout)}: "
                    f"{claim_reason} "
                    f"{census_txt}: "
                    f"{cur['reason']}"),
            error_kind="timeout", took_ms=took_ms,
            detail={"box": list(box), "mode": mode,
                    "job": job, "verify": cur, "picks": census})
    if isinstance(claimed, dict) and claimed.get("completed") is not None:
        done = claimed["completed"]
        return ActionResult(
            ok=True, action="dig_to_completion",
            before={"dig_total": _dig_before},
            after={"dig_total": _dig_after},
            reason=(f"dug {mode} in {list(box)}: Dig job "
                    f"{job.get('id')} spawned, {done['reason']}"),
            took_ms=took_ms,
            detail={"box": list(box), "mode": mode, "job": job,
                    "verify": done})
    # 5. Wait for completion (designation gone + terrain changed).
    def _done() -> Any:
        v = digging.verify_dig(client, box, mode,
                               accept_water=accept_water,
                               before=before_shapes)
        return v if v["complete"] else None

    done = _wait_for_paused(client, _done, complete_timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    if not done:
        cur = digging.verify_dig(client, box, mode,
                                 accept_water=accept_water,
                                 before=before_shapes)
        return ActionResult(
            ok=False, action="dig_to_completion",
            before={"dig_total": _dig_before},
            after={"dig_total": _dig_after},
            reason=(f"Dig job {job.get('id')} spawned but the dig "
                    f"did not complete within {wait_bound_text(complete_timeout)}: "
                    f"{cur['reason']}"),
            error_kind="timeout", took_ms=took_ms,
            detail={"box": list(box), "mode": mode,
                    "job": job, "verify": cur})
    return ActionResult(
        ok=True, action="dig_to_completion",
        before={"dig_total": _dig_before},
        after={"dig_total": _dig_after},
        reason=(f"dug {mode} in {list(box)}: Dig job "
                f"{job.get('id')} spawned, {done['reason']}"),
        took_ms=took_ms,
        detail={"box": list(box), "mode": mode, "job": job,
                "verify": done})


def _summarize_seen(seen: Any, job_type: str) -> str:
    """One short clause for what the game did with a new plant
    marking — a count, never the payload. The mark-path ``seen``
    value is the full spawn evidence (decision 640 live: 232
    GatherPlants job dicts, 7,978 chars, ~2,687 accountant
    tokens in one history line); embedding it in the reason
    drowns the model's failure memory. The full payload stays
    in detail["job_evidence"], which the planner persists to
    the journal's detail column and /v1/journal serves — this
    only shapes the human/model-facing reason. Handles the success
    shapes _job_or_gone returns (jobs, harvested). The mark_consumed
    shape is a failure and never reaches the success reason — a plant
    that merely lost its mark while still standing was NOT gathered
    or felled, so it must never render as such here. Anything
    unrecognised gets a generic clause, never a dump of the payload."""
    if not isinstance(seen, dict):
        return "game saw the designation"
    jobs = seen.get("jobs")
    if isinstance(jobs, list):
        return f"{len(jobs)} {job_type} job(s) spawned"
    if seen.get("harvested") is True:
        total_now = seen.get("total_now")
        # bool is an int subclass: a True total_now is not a
        # count, so exclude it explicitly.
        if isinstance(total_now, int) and not isinstance(total_now, bool):
            return f"plants harvested (total now {total_now})"
        return "plants harvested"
    return "game saw the designation"


def _short_plant_list(plants: list[dict[str, Any]],
                       limit: int = 25) -> list[dict[str, Any]]:
    """Pos/species only, capped — the reason carries the count, and
    the full plant dicts would bloat the journal detail on a big box."""
    return [{"pos": list(p["pos"]), "species": p.get("species")}
            for p in plants[:limit]
            if isinstance(p, dict) and isinstance(p.get("pos"), list)]


def _plants_action(client: DFHackClient, kind: str,
                   box: tuple[int, ...], mark: bool,
                   job_timeout: float = DEFAULT_JOB_TIMEOUT,
                   timeout: float = 30.0) -> ActionResult:
    """Shared body for designate_chop / designate_gather (mark/unmark)."""
    started = time.monotonic()
    job_type = _PLANT_JOBS[kind]
    _check_box(client, box, timeout=timeout)
    params = {"x0": box[0], "y0": box[1], "z0": box[2],
              "x1": box[3], "y1": box[4], "z1": box[5],
              "kind": kind, "mark": mark}
    before = _run_helper(client, "probe_plants.lua", params, timeout=timeout)
    if not before.get("ok", False):
        raise _Fail("transport",
                    f"plant read-back failed: {before.get('error')}")
    if before["total"] == 0:
        raise _Fail("precondition", f"no {kind}s in area {list(box)}")
    if mark and kind == "shrub":
        # Sterile-shrub gather, 2026-12-05: a DEAD shrub (tiletype
        # ShrubDead) can be designated but the game never creates a
        # GatherPlants job for it — there is nothing to gather from
        # a dead plant — so marking an all-dead box burns the whole
        # job_timeout (live: shrub 98,109,65, two 60s timeouts) and
        # leaves a stale mark behind (the live fort carries 104).
        # Scratch-proved on an S2 backup: 665/665 dead shrubs never
        # jobbed, 0/1387 fertile shrubs dead. Refuse BEFORE marking:
        # a precondition, nothing written. A box with at least one
        # live shrub proceeds (the live one spawns the job). The
        # probe's `dead` flag is bool-or-absent; absent reads as
        # live (fail open — an old probe never blocks a gather).
        # Trees are not refused: no evidence a dead tree cannot be
        # chopped.
        dead = [q for q in before.get("plants") or []
                if isinstance(q, dict) and q.get("dead") is True]
        if dead and len(dead) == before["total"]:
            species = sorted({q.get("species") for q in dead
                              if isinstance(q.get("species"), str)})
            names = ", ".join(species) if species else "unknown species"
            raise _Fail(
                "precondition",
                f"all {len(dead)} shrub(s) in {list(box)} are dead "
                f"({names}) — dead shrubs never yield a GatherPlants "
                f"job; gather live shrubs instead (the snapshot's "
                f"gather box) or pick a different site")
    # Jobs already at these tiles before the marking (e.g. a stale
    # FellTree job left by an earlier unmark — the game never removes
    # those) must not count as spawn evidence later: only a job with a
    # NEW id proves this marking was seen. Captured before the mutation
    # (in the fake the job spawns synchronously with the marking, so a
    # probe taken after it would already include the new job).
    before_ids: set[int] = set()
    if mark:
        tiles_before = [p["des"] for p in before["plants"]]
        bj = _run_helper(client, "probe_jobs_at.lua",
                         {"tiles": tiles_before, "types": [job_type]},
                         timeout=timeout)
        before_ids = {j["id"] for j in bj.get("jobs") or []}
    out = _helper_or_fail(client, "act_plants.lua", params, timeout=timeout)
    after = _run_helper(client, "probe_plants.lua", params, timeout=timeout)
    if not after.get("ok", False):
        raise _Fail("transport",
                    f"plant read-back failed: {after.get('error')}")
    took_ms = round((time.monotonic() - started) * 1000)
    want_marked = after["total"] if mark else 0
    if after["marked"] != want_marked:
        return ActionResult(
            ok=False, action=f"designate_{'chop' if kind == 'tree' else 'gather'}",
            before={"total": before["total"], "marked": before["marked"]},
            after={"total": after["total"], "marked": after["marked"]},
            reason=(f"plant marking not verified: wanted {want_marked} of "
                    f"{after['total']} {kind}s marked, observed "
                    f"{after['marked']}"),
            error_kind="verification", took_ms=took_ms,
            detail={"box": list(box), "kind": kind, "mark": mark,
                    "changed": len(out.get("changed") or []),
                    "already": len(out.get("already") or [])})
    if not mark:
        # Unmark path: the action's own effect is clearing the
        # designation, which is verified above (marked == 0). The
        # FellTree/GatherPlants jobs are the game's cleanup, and the two
        # behave differently — verified live 2026-11-25/26:
        #
        # * GatherPlants jobs leave the list within seconds of ticks
        #   after the designation is cleared (whether by removeJob or
        #   by the game itself), so the wait below normally ends clean.
        # * FellTree jobs (and Dig jobs) NEVER leave the list: not via
        #   dfhack.job.removeJob (returns true, job stays listed through
        #   thousands of ticks), not via the game's own designation
        #   processing (process_dig set + ticks with the designation
        #   cleared), and not via the game's cleanup on its own. The
        #   designation being cleared means the game will not create a
        #   NEW job, but the stale job stays listed — and a dwarf can
        #   still take it if the tree is reachable. So the unmark
        #   succeeds on the verified designation, and any jobs that
        #   remain after the bounded wait are REPORTED in
        #   detail["remaining_jobs"] rather than failing the action:
        #   failing would make chop-unmark unusable while hiding
        #   nothing. Manual unlink+delete of a job struct is NOT used:
        #   it removed one Dig job cleanly, then crashed the game when
        #   applied to three FellTree jobs (probable double-free of a
        #   struct already freed). See docs/ACTIONS.md.
        tiles = [p["des"] for p in after["plants"]]
        jobs = _run_helper(client, "probe_jobs_at.lua",
                           {"tiles": tiles, "types": [job_type]},
                           timeout=timeout)
        waited = False
        remaining: list[dict[str, Any]] = list(jobs.get("jobs") or [])
        # Only wait for job types the game is known to remove.
        # GatherPlants jobs leave the list within seconds of ticks after
        # the designation is cleared (latency varies with the game's
        # designation sweep, so the full job_timeout bound applies).
        # FellTree jobs NEVER leave it (see the comment above), so
        # waiting would only burn the whole bound on every chop unmark:
        # they are reported immediately instead.
        if jobs.get("count") and job_type != "FellTree":
            waited = True

            def _jobs_gone() -> bool:
                cur = _run_helper(client, "probe_jobs_at.lua",
                                  {"tiles": tiles, "types": [job_type]},
                                  timeout=timeout)
                return not cur.get("count")

            gone = _wait_for_paused(client, _jobs_gone, job_timeout)
            if gone:
                remaining = []
            else:
                cur = _run_helper(client, "probe_jobs_at.lua",
                                  {"tiles": tiles, "types": [job_type]},
                                  timeout=timeout)
                remaining = list(cur.get("jobs") or [])
        took_ms = round((time.monotonic() - started) * 1000)
        reason = (f"unmarked {after['total']} {kind}(s) in "
                  f"{list(box)}; no {job_type} jobs remain")
        if remaining:
            reason = (f"unmarked {after['total']} {kind}(s) in "
                      f"{list(box)}; designation verified clear but "
                      f"{len(remaining)} {job_type} job(s) remain at "
                      f"their tiles (game does not remove them — see "
                      f"docs/ACTIONS.md)")
        return ActionResult(
            ok=True, action="designate_chop" if kind == "tree"
            else "designate_gather",
            before={"total": before["total"], "marked": before["marked"]},
            after={"total": after["total"], "marked": after["marked"]},
            reason=reason,
            took_ms=took_ms,
            detail={"box": list(box), "kind": kind, "mark": mark,
                    "changed": len(out.get("changed") or []),
                    "waited_for_job_removal": waited,
                    "remaining_jobs": remaining})
    # Mark path, tier 2: the game must act on the designation — but only
    # when something was newly marked. When everything was already marked
    # there is no new work to wait for (a stale mark with no job would
    # otherwise time out a no-op).
    changed_n = len(out.get("changed") or [])
    if changed_n == 0:
        return ActionResult(
            ok=True, action="designate_chop" if kind == "tree"
            else "designate_gather",
            before={"total": before["total"], "marked": before["marked"]},
            after={"total": after["total"], "marked": after["marked"]},
            reason=(f"{after['marked']} {kind}(s) already marked in "
                    f"{list(box)}; nothing new to wait for"),
            took_ms=took_ms,
            detail={"box": list(box), "kind": kind, "mark": mark,
                    "changed": 0,
                    "already": len(out.get("already") or [])})
    # Wait (burst pattern: short unpaused bursts, reads only while
    # paused) for a FellTree/GatherPlants job at one of the designation
    # tiles — or for a marked plant to disappear (gathered / felled
    # faster than the poll interval). Either proves the game saw it.
    # A plant that merely loses its mark while still standing proves
    # the opposite — the designation was consumed with no job and
    # nothing gathered — and reports as a mark_consumed failure, never
    # as "already gathered/felled" (see _job_or_gone below).
    # First flag the designation for processing: without process_dig the
    # game may not scan the new designation at all (see _flag_process_dig).
    _flag_process_dig(client)
    tiles = [p["des"] for p in after["plants"]]

    # Tiles this action newly marked: only their fate is this
    # action's evidence. A plant marked by an earlier action (a stale
    # mark the live fort carries) must not hold the wait open or stand
    # in for this marking's outcome.
    changed_pos = {tuple(c["pos"]) for c in out.get("changed") or []
                   if isinstance(c, dict)
                   and isinstance(c.get("pos"), list)}
    if not changed_pos:
        # Shape surprise (changed entries without a pos list): fall
        # back to every plant in the rect, so the wait never settles
        # early on missing data.
        changed_pos = {tuple(q["pos"]) for q in after["plants"]}

    def _job_or_gone() -> Any:
        jobs = _run_helper(client, "probe_jobs_at.lua",
                           {"tiles": tiles, "types": [job_type]},
                           timeout=timeout)
        fresh = [j for j in jobs.get("jobs") or []
                 if j["id"] not in before_ids]
        if fresh:
            return {"jobs": fresh}
        now = _run_helper(client, "probe_plants.lua", params,
                          timeout=timeout)
        now_plants = now.get("plants") or []
        now_pos = {tuple(p["pos"]) for p in now_plants}
        after_pos = {tuple(q["pos"]) for q in after["plants"]}
        # A plant still standing at its tile but no longer marked had
        # its designation consumed without a job: the game cleared the
        # mark (live: dead STRING_BEAN (41,44,65) had its mark
        # consumed at ~59s with no job, 2026-12-05) or a job spawned
        # and was cancelled before the poll saw it. Either way the
        # plant was NOT gathered or felled — it is still there.
        gone = [p for p in now_plants
                if tuple(p["pos"]) in after_pos
                and not p["marked"]]
        # Plants that vanished from the rect since the marking.
        vanished = [q for q in after["plants"]
                    if tuple(q["pos"]) not in now_pos]
        # A vanished LIVE plant was gathered/felled. A vanished DEAD
        # shrub rotted away instead (dead shrubs never yield a job,
        # and the same (41,44) shrub despawned after its mark was
        # consumed) — rot is not a harvest, so an all-dead vanishing
        # proves nothing was gathered. Trees keep the old reading:
        # no evidence a dead tree cannot be felled, so a vanished
        # tree counts as felled either way.
        rotted: list[dict[str, Any]] = []
        harvested = False
        if now.get("total", after["total"]) < after["total"]:
            if kind == "shrub":
                rotted = [q for q in vanished
                         if isinstance(q, dict)
                         and q.get("dead") is True]
                harvested = len(vanished) > len(rotted)
            else:
                harvested = True
        if harvested:
            return {"harvested": True,
                    "total_now": now.get("total")}
        if gone or rotted:
            # Marks were consumed / plants rotted, but plants this
            # action marked are still marked: the game may still act
            # on them (a job may yet spawn), so keep waiting — unless
            # every plant still marked is a dead shrub, which can
            # never yield a job (shrubs only; no evidence a dead tree
            # cannot be felled, so trees keep the strict rule). Only
            # when the outcome is settled — nothing marked remains,
            # or only never-jobbing dead shrubs — report it: the
            # designation was consumed and nothing was gathered or
            # felled. A missing `dead` flag reads as live (fail open),
            # so an old probe never settles the wait early.
            still_marked = [p for p in now_plants
                            if p.get("marked")
                            and tuple(p["pos"]) in changed_pos]
            dead_left = [p for p in still_marked
                         if p.get("dead") is True]
            settled = (not still_marked
                       or (kind == "shrub"
                           and len(dead_left) == len(still_marked)))
            if settled:
                return {"mark_consumed": True,
                        "unmarked": _short_plant_list(gone),
                        "unmarked_count": len(gone),
                        "rotted": _short_plant_list(rotted),
                        "rotted_count": len(rotted),
                        "dead_still_marked": len(dead_left)}
        return None

    seen = _wait_for_paused(client, _job_or_gone, job_timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    if not seen:
        # Name the dead shrubs in a timed-out gather: a mixed box
        # (live + dead) reaches this branch when the live ones also
        # yield nothing, and the model should know how much of the
        # box was dead on arrival instead of re-marking it whole.
        dead_clause = ""
        if kind == "shrub":
            dead_marked = [
                q for q in after.get("plants") or []
                if isinstance(q, dict) and q.get("marked") is True
                and q.get("dead") is True]
            if dead_marked:
                species = sorted({q.get("species")
                                  for q in dead_marked
                                  if isinstance(q.get("species"), str)})
                names = (", ".join(species)
                         if species else "unknown species")
                dead_clause = (f"; {len(dead_marked)} of them are dead "
                               f"({names}) and can never yield a job")
        return ActionResult(
            ok=False, action="designate_chop" if kind == "tree"
            else "designate_gather",
            before={"total": before["total"], "marked": before["marked"]},
            after={"total": after["total"], "marked": after["marked"]},
            reason=(f"designation set ({after['marked']} {kind}s marked) "
                    f"but no {job_type} job appeared at their tiles "
                    f"within {wait_bound_text(job_timeout)} of unpausing{dead_clause}"),
            error_kind="timeout", took_ms=took_ms,
            detail={"box": list(box), "kind": kind, "mark": mark,
                    "changed": len(out.get("changed") or [])})
    if seen.get("mark_consumed") is True:
        # The game consumed the designation without creating a job and
        # without gathering/felling anything. This used to report
        # ok=True "already gathered/felled" — a lie the planner and the
        # model then acted on (the work reads done when the plants are
        # still standing). Report the failure honestly: the plants are
        # still there (or rotted, for dead shrubs), and re-marking the
        # same box would repeat it.
        unmarked_n = seen.get("unmarked_count") or 0
        rotted_n = seen.get("rotted_count") or 0
        dead_left_n = seen.get("dead_still_marked") or 0
        parts = []
        if unmarked_n:
            parts.append(f"{unmarked_n} {kind}(s) still standing "
                         f"but unmarked")
        if rotted_n:
            parts.append(f"{rotted_n} dead shrub(s) rotted away")
        if dead_left_n:
            parts.append(f"{dead_left_n} dead shrub(s) still marked "
                         f"(never yield a job)")
        detail_bits = "; ".join(parts) if parts else "no plant left"
        return ActionResult(
            ok=False, action="designate_chop" if kind == "tree"
            else "designate_gather",
            before={"total": before["total"], "marked": before["marked"]},
            after={"total": after["total"], "marked": after["marked"]},
            reason=(f"designation consumed without a {job_type} job "
                    f"appearing in {list(box)}: {detail_bits} — "
                    f"nothing was gathered/felled"),
            error_kind="mark_consumed", took_ms=took_ms,
            detail={"box": list(box), "kind": kind, "mark": mark,
                    "changed": len(out.get("changed") or []),
                    "job_evidence": seen})
    return ActionResult(
        ok=True, action="designate_chop" if kind == "tree"
        else "designate_gather",
        before={"total": before["total"], "marked": before["marked"]},
        after={"total": after["total"], "marked": after["marked"]},
        reason=(f"marked {after['marked']} {kind}(s) in {list(box)}; "
                f"{_summarize_seen(seen, job_type)}"),
        took_ms=took_ms,
        detail={"box": list(box), "kind": kind, "mark": mark,
                "changed": len(out.get("changed") or []),
                "job_evidence": seen})


def designate_chop(client: DFHackClient, box: tuple[int, ...],
                   mark: bool = True,
                   job_timeout: float = DEFAULT_JOB_TIMEOUT,
                   timeout: float = 30.0) -> ActionResult:
    """Mark trees for chopping in a rect (mark=False undoes it)."""
    return _plants_action(client, "tree", box, mark,
                          job_timeout=job_timeout, timeout=timeout)


def designate_gather(client: DFHackClient, box: tuple[int, ...],
                     mark: bool = True,
                     job_timeout: float = DEFAULT_JOB_TIMEOUT,
                     timeout: float = 30.0) -> ActionResult:
    """Mark shrubs for gathering in a rect (mark=False undoes it)."""
    return _plants_action(client, "shrub", box, mark,
                          job_timeout=job_timeout, timeout=timeout)


def manager_order_create(client: DFHackClient, job_type: str,
                         amount: int = 1,
                         timeout: float = 30.0,
                         mat_type: Optional[int] = None,
                         mat_index: Optional[int] = None,
                         ore_token: Optional[str] = None,
                         item_type: Optional[str] = None,
                         item_subtype: Optional[int] = None
                         ) -> ActionResult:
    """Create a manager order; verify it appears in the jobs section.

    ``mat_type`` / ``mat_index`` name the order's material (the
    vanilla manager screen's per-ore choice): a SmeltOre order MUST
    carry them — a bare SmeltOre order (both -1) dispatches as
    "Smelt unknown material Ore", completes vacuously, and consumes
    1 fuel + 1 arbitrary boulder while producing NO bar (live
    2026-12-04, scratch fort: hornblende + charcoal gone, no bar).
    ``ore_token`` is the caller-friendly form: an inorganic token
    (e.g. ``"NATIVE_GOLD"``) resolved live to its 0-based
    raws.inorganics index (mat_type 0) by ``ore_index.lua`` — the
    index is world-specific and must never be guessed or cached
    across forts (an ipairs scan reads one too low: 188 is
    GARNIERITE, the gold boulder's own mat_index is 189). An
    explicit mat_type/mat_index pair wins over ore_token when both
    are given; a SmeltOre order with neither is refused (it would
    be the unknown-material trap, not an order).

    ``item_type`` / ``item_subtype`` name the order's item (the
    vanilla manager screen's per-item choice): a MakeWeapon order
    MUST carry them — a bare MakeWeapon order (item_subtype -1)
    names no weapon, so the game cannot dispatch a specific weapon
    job for it. ``item_type`` is a df.item_type NAME (e.g.
    ``"WEAPON"``), resolved by act_order.lua; ``item_subtype`` is
    the item's 0-based index in its raws table (a short sword is
    3 in raws.itemdefs.weapons — resolve live, never guess: the
    same ipairs off-by-one applies, a naive scan reads 2). A
    MakeWeapon order with neither is refused. (Live 2026-12-04,
    scratch fort: two bare MakeWeapon orders were each followed
    by a DF abort — SIGABRT, identical rb_bug /
    viewscreen_overlay stack — within ~1 min of unpausing with
    the order pending, and no MakeWeapon job ever dispatched;
    causation is NOT proven — the abort may be DFHack-Ruby
    flakiness — but the bare order is unactionable as written,
    so it is refused rather than created.)
    """
    started = time.monotonic()
    # Malformed-input gate (2026-12-12 live-proofs-prep audit):
    # amount="2" crashed on the comparison, amount=True/1.5 and
    # mat_index="x"/True reached Lua, job_type=["MakeShield"]
    # crashed unhashable on the itemdef lookup, and
    # SmeltOre mat_index=-1 slipped past the bare-order guard
    # below (it checked `is None`; -1 IS the bare shape).
    if not isinstance(job_type, str) or not job_type:
        raise _Fail("precondition",
                    f"job_type must be a df.job_type name, "
                    f"got {job_type!r}")
    if not isinstance(amount, int) or isinstance(amount, bool) \
            or amount < 1:
        raise _Fail("precondition",
                    f"amount must be an int >= 1, got {amount!r}")
    for _name, _v in (("mat_type", mat_type),
                      ("mat_index", mat_index)):
        if _v is not None and (not isinstance(_v, int)
                               or isinstance(_v, bool) or _v < -1):
            raise _Fail("precondition",
                        f"{_name} must be an int >= -1, got {_v!r}")
    if job_type == "ConstructCoffin":
        raise _Fail(
            "precondition",
            "a ConstructCoffin manager order completes "
            "vacuously (\"unknown material Coffin\", no coffin "
            "item — live 2026-12-12, bare and material-named "
            "orders both); queue make_coffin at a mason or "
            "make_casket at a carpenter via queue_job instead")
    if job_type == "SmeltOre" and (mat_index is None
                                   or mat_index < 0) \
            and ore_token is None:
        raise _Fail(
            "precondition",
            "a SmeltOre manager order needs its ore named "
            "(ore_token or mat_index): a bare order smelts "
            "\"unknown material\" and produces no bar "
            "(live 2026-12-04)")
    if job_type in ("MakeChain", "MakeCage") \
            and (mat_index is None or mat_index < 0) \
            and ore_token is None:
        if job_type == "MakeCage":
            raise _Fail(
                "precondition",
                "a MakeCage manager order needs its metal named "
                "(ore_token, e.g. \"IRON\", or mat_index): the "
                "named order forges a metal cage at the forge "
                "(3 bars + 1 fuel, live proof/rr4-2-metal-cage) "
                "— the only cage a jail accepts (wooden is "
                "ineligible, r2-16-dungeon). For a wooden cage "
                "queue_job make_cage at a carpenter instead")
        raise _Fail(
            "precondition",
            "a MakeChain manager order needs its metal named "
            "(ore_token, e.g. \"IRON\", or mat_index): a bare "
            "order completes vacuously as \"Make unknown "
            "material Chain\" and produces no chain (live "
            "2026-12-12, wells proof; the iron-named order "
            "forged a real iron chain from 1 bar + 1 fuel)")
    # Caller-chosen-product job types: every such order must
    # name its item — garment orders included, not only
    # MakeWeapon. The expected item_type per job type is derived
    # from JOB_SPECS product_item (plus the extra types), so a
    # new garment spec is covered without a second list. A bare
    # order's dispatched job carries item_type/item_subtype -1:
    # for the abort types (garments, MakeWeapon, MakeShield,
    # MakeAmmo, MakeTrapComponent — live 2026-12-08/12) DF dies
    # rendering it; for MakeToy/MakeTool it completes vacuously
    # as "Make unknown material Toy/Tool" producing nothing
    # (live 2026-12-12). Either way the bare order is refused.
    itemdef_orders = _itemdef_order_types()
    if job_type in itemdef_orders:
        want_type = itemdef_orders[job_type]
        if item_type != want_type or item_subtype is None:
            if job_type in ("MakeToy", "MakeTool"):
                why = ("the dispatched job would complete "
                       "vacuously as \"Make unknown material "
                       f"{job_type[4:]}\" producing no item "
                       "(live 2026-12-12)")
            else:
                why = ("the dispatched job would render from "
                       "itemdefs index -1 and abort the game "
                       "(live 2026-12-08/12)")
            raise _Fail(
                "precondition",
                f"a {job_type} manager order needs its item named "
                f"(item_type {want_type!r} + item_subtype): a bare "
                f"order names no {want_type.lower()} item, and "
                f"{why}")
    if (item_type is None) != (item_subtype is None):
        raise _Fail(
            "precondition",
            "item_type and item_subtype must be given together: "
            "a half-named item is the -1 shape that aborts DF "
            "while rendering the order/job name")
    if item_type is not None and (not isinstance(item_type, str)
                                  or not item_type):
        raise _Fail("precondition",
                    "item_type must be a df.item_type name")
    if item_subtype is not None and (
            not isinstance(item_subtype, int)
            or isinstance(item_subtype, bool) or item_subtype < 0):
        raise _Fail(
            "precondition",
            f"item_subtype must be a 0-based raws index, got "
            f"{item_subtype!r}: a negative index reads before the "
            f"itemdefs table and aborts DF")
    resolved_type = mat_type
    resolved_index = mat_index
    if ore_token is not None and resolved_index is None:
        if not isinstance(ore_token, str) or not ore_token:
            raise _Fail("precondition",
                        "ore_token must be a non-empty string")
        resolved = _run_helper(client, "ore_index.lua",
                               {"token": ore_token}, timeout=timeout)
        if not resolved.get("ok", False):
            raise _Fail("precondition",
                        f"cannot resolve ore token {ore_token!r}: "
                        f"{resolved.get('error')}")
        resolved_type = 0
        resolved_index = resolved.get("index")
        if not isinstance(resolved_index, int) \
                or isinstance(resolved_index, bool) \
                or resolved_index < 0:
            raise _Fail("precondition",
                        f"ore_index.lua returned a malformed "
                        f"index for {ore_token!r}: "
                        f"{resolved_index!r}")
    before = _read_section(client, "jobs", timeout=timeout)
    params: dict[str, Any] = {"mode": "create", "job_type": job_type,
                              "amount": amount}
    if resolved_type is not None:
        params["mat_type"] = resolved_type
    if resolved_index is not None:
        params["mat_index"] = resolved_index
    if item_type is not None:
        params["item_type"] = item_type
    if item_subtype is not None:
        params["item_subtype"] = item_subtype
    out = _helper_or_fail(client, "act_order.lua", params,
                          timeout=timeout)
    after = _read_section(client, "jobs", timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    if not isinstance(out.get("id"), int) \
            or isinstance(out.get("id"), bool):
        raise _Fail("verification",
                    f"act_order.lua returned a malformed id: "
                    f"{out.get('id')!r}")
    _orders = after.get("manager_orders")
    order = next((o for o in _orders if isinstance(o, dict)
                  and o.get("id") == out["id"]), None) \
        if isinstance(_orders, list) else None
    base = {"job_type": job_type, "amount": amount,
            "order_id": out["id"]}
    if resolved_index is not None:
        base["mat_type"] = resolved_type
        base["mat_index"] = resolved_index
    if item_type is not None:
        base["item_type"] = item_type
    if item_subtype is not None:
        base["item_subtype"] = item_subtype
    if ore_token is not None:
        base["ore_token"] = ore_token
    if order is None:
        return ActionResult(
            ok=False, action="manager_order_create",
            before={"manager_order_count":
                    before.get("manager_order_count")},
            after={"manager_order_count":
                   after.get("manager_order_count")},
            reason=(f"manager order #{out['id']} ({job_type} x{amount}) "
                    f"created but not found on re-read"),
            error_kind="verification", took_ms=took_ms, detail=base)
    return ActionResult(
        ok=True, action="manager_order_create",
        before={"manager_order_count": before.get("manager_order_count")},
        after={"manager_order_count": after.get("manager_order_count"),
               "order": order},
        reason=(f"manager order #{out['id']}: {job_type} x{amount} "
                f"(left {order.get('amount_left')}/"
                f"{order.get('amount_total')})"),
        took_ms=took_ms, detail=base)


def manager_order_remove(client: DFHackClient, order_id: int,
                         timeout: float = 30.0) -> ActionResult:
    """Remove a manager order by id; verify it is gone on re-read."""
    started = time.monotonic()
    before = _read_section(client, "jobs", timeout=timeout)
    if not any(o.get("id") == order_id
               for o in before.get("manager_orders") or []):
        raise _Fail("precondition",
                    f"no manager order with id {order_id}")
    out = _helper_or_fail(client, "act_order.lua",
                          {"mode": "remove", "order_id": order_id},
                          timeout=timeout)
    after = _read_section(client, "jobs", timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    if any(o.get("id") == order_id
           for o in after.get("manager_orders") or []):
        return ActionResult(
            ok=False, action="manager_order_remove",
            before={"manager_order_count":
                    before.get("manager_order_count")},
            after={"manager_order_count":
                   after.get("manager_order_count")},
            reason=(f"manager order #{order_id} still present after "
                    f"removal"),
            error_kind="verification", took_ms=took_ms,
            detail={"order_id": order_id})
    return ActionResult(
        ok=True, action="manager_order_remove",
        before={"manager_order_count": before.get("manager_order_count")},
        after={"manager_order_count": after.get("manager_order_count")},
        reason=f"manager order #{order_id} ({out.get('job_type')}) removed",
        took_ms=took_ms, detail={"order_id": order_id,
                                 "job_type": out.get("job_type")})


def _verified_alternative(
        client: DFHackClient, kind: str,
        width: int, height: int,
        failed_pos: tuple[int, int, int],
        placement: Optional[dict[str, Any]],
        from_pos: Optional[tuple[int, int, int]],
        blocked: Any = None,
        timeout: float = 30.0) -> Optional[dict[str, Any]]:
    """The VERIFIED alternative site for a failed placement.

    Placement system (2026-11-26): a blocked site must never be
    the only site the model knows about. The alternative comes
    from the daemon's placement cache (verified free +
    reachable) if one of the right kind/size is on hand, else
    from a fresh placement search centred on the failed site.
    Returns {"pos": (x, y, z), "why": str} or None when no
    verified alternative exists — never an unverified site.
    A cache candidate the blocked-sites memory already records
    is skipped (the cache is a tick stale; a site recorded
    blocked since derivation must not be offered again). The
    fresh search re-verifies live (probe + reachability), so
    its sites are not filtered — the probe is ground truth.
    """
    # Deferred import: placement imports _run_helper from here.
    from .placement import find_sites
    failed = tuple(failed_pos)
    if placement:
        cands = [s for s in (placement.get(kind) or [])
                 if s.get("width") == width
                 and s.get("height") == height
                 and tuple(s.get("pos") or []) != failed
                 and s.get("reachable") is True]
        if blocked is not None:
            kept = []
            for s in cands:
                pos = s.get("pos") or []
                try:
                    if blocked.lookup(kind, width, height,
                                      tuple(pos)) is not None:
                        continue
                except (TypeError, ValueError, AttributeError):
                    # A malformed candidate never counts as
                    # blocked — the action's own probe is the
                    # backstop for it, not the memory.
                    pass
                kept.append(s)
            cands = kept
        if cands:
            # Nearest the failed site first (the model was already
            # trying there), so it does not have to travel far.
            cands.sort(key=lambda s: (
                (s["pos"][0] - failed[0]) ** 2
                + (s["pos"][1] - failed[1]) ** 2))
            site = cands[0]
            return {"pos": tuple(site["pos"]),
                    "why": site.get("why") or ""}
    if from_pos is None:
        return None
    try:
        found = find_sites(client, kind, width, height,
                           (failed[0], failed[1]), failed[2],
                           from_pos, limit=1, timeout=timeout)
    except Exception:  # noqa: BLE001 - a failed search is no site
        found = {"sites": []}
    sites = found.get("sites") or []
    if sites:
        site = sites[0]
        return {"pos": tuple(site["pos"]),
                "why": site.get("why") or ""}
    return None


def _alternative_site(client: DFHackClient, kind: str,
                      width: int, height: int,
                      failed_pos: tuple[int, int, int],
                      placement: Optional[dict[str, Any]],
                      from_pos: Optional[tuple[int, int, int]],
                      timeout: float = 30.0) -> str:
    """Name a VERIFIED alternative site for a failed placement.

    The text form of :func:`_verified_alternative`: the
    alternative is only named when it is verified (free AND
    reachable); if no verified alternative exists, the message
    says so explicitly and points at the snapshot's Placement
    section — never silently hand the model an unverified site.
    """
    failed = tuple(failed_pos)
    alt = _verified_alternative(client, kind, width, height,
                                failed, placement, from_pos,
                                timeout=timeout)

    def _describe(site: dict[str, Any]) -> str:
        p = site["pos"]
        why = site.get("why") or ""
        return (f"Verified alternative site: ({p[0]},{p[1]},{p[2]})"
                f" — {why}." if why else
                f"Verified alternative site: ({p[0]},{p[1]},{p[2]}).")

    if alt is not None:
        return _describe(alt)
    if from_pos is None:
        # The cache had no candidate and reachability cannot be
        # checked without a from-point, so the search could not
        # run — say so, never name an unverified site.
        return ("No verified alternative site on hand (reachability "
                "cannot be checked without a from-point) — use a "
                "verified site from the snapshot's Placement section.")
    return (f"No verified alternative {kind} site found near "
            f"({failed[0]},{failed[1]},{failed[2]}) — use a "
            "verified site from the snapshot's Placement section.")


def _site_fix_hint(problems: list[str]) -> str:
    """Actionable fix for a 'site not free' failure.

    M1 run #5: the model tried the same shrub-blocked still site
    twice and never cleared it or moved, because the error named
    the blocker but not what to DO about it. The hint names the
    fix — including the blocked tile, so the model can gather it
    or move — instead of retrying the same site.

    The fix depends on the KIND of blocking plant (probe_site
    names it since 2026-12-04): gather a shrub, chop a tree, and
    a sapling cannot be cleared at all — pick a different site.
    A site blocked by a sapling stays unbuildable whatever the
    model gathers or chops, so the sapling case names a different
    site even when a shrub or tree blocks the same rect. Decision
    777 followed the old kind-blind "gather the blocking plant"
    hint at a tree/sapling and failed "no shrubs in area". A
    kind-less "plant" problem (old probe output, old journal
    records) keeps the gather wording as the fallback.
    """
    import re
    text = " ".join(problems or [])
    lower = text.lower()
    tiles = re.findall(r"tile (\d+,\d+)", text)
    shrub_tiles = re.findall(r"shrub at (\d+,\d+)", lower)
    tree_tiles = re.findall(r"tree at (\d+,\d+)", lower)
    sapling_tiles = re.findall(r"sapling at (\d+,\d+)", lower)
    # "dead shrub at" contains "shrub at", so the dead regex must
    # be matched (and branched on) before the live-shrub branches
    # below, or a dead shrub reads as a gatherable one.
    dead_tiles = re.findall(r"dead shrub at (\d+,\d+)", lower)

    def _at(kind_tiles: list[str]) -> str:
        if kind_tiles:
            return f" ({kind_tiles[0]})"
        if tiles:
            return f" ({tiles[0]})"
        return ""

    if sapling_tiles or "sapling" in lower:
        return ("Fix: the blocking plant(s)" + _at(sapling_tiles) +
                " include a sapling — saplings cannot be gathered "
                "or chopped, so this site cannot be cleared. Pick a "
                "different free 3x3 site on open ground.")
    if dead_tiles or "dead shrub" in lower:
        # Sterile-shrub gather, 2026-12-05: a dead shrub has
        # nothing to gather — the game never creates a GatherPlants
        # job for it (scratch-proved: 665/665 dead shrubs never
        # jobbed) — so gathering cannot clear this site, whatever
        # else blocks it alongside. The old kind-blind hint sent
        # the model to gather shrub 98,109,65 twice, burning two
        # 60s timeouts. Like a sapling, a dead shrub means: pick a
        # different site.
        return ("Fix: the blocking plant(s)" + _at(dead_tiles) +
                " include a dead shrub — dead shrubs have nothing "
                "to gather, so this site cannot be cleared. Pick a "
                "different free 3x3 site on open ground.")
    if shrub_tiles and tree_tiles:
        return ("Fix: gather the blocking shrub(s) first "
                "(designate_gather on a small box covering"
                + _at(shrub_tiles) + "), chop the blocking tree(s) "
                "(designate_chop on a small box covering"
                + _at(tree_tiles) + "), wait for both to finish "
                "(advance the clock), then retry the build — or pick "
                "a different free 3x3 site.")
    if shrub_tiles:
        return ("Fix: gather the blocking shrub(s) first "
                "(designate_gather on a small box covering"
                + _at(shrub_tiles) + "), wait for the gather to "
                "finish (advance the clock), then retry the build — "
                "or pick a different free 3x3 site.")
    if tree_tiles:
        return ("Fix: chop the blocking tree(s) first "
                "(designate_chop on a small box covering"
                + _at(tree_tiles) + "), wait for the chop to finish "
                "(advance the clock), then retry the build — or pick "
                "a different free 3x3 site.")
    if "shrub" in lower or "plant" in lower:
        return ("Fix: gather the blocking plant(s) first "
                f"(designate_gather on a small box covering{_at(tiles)}), "
                "wait for the gather to finish (advance the clock), "
                "then retry the build — or pick a different free "
                "3x3 site.")
    if "unit" in lower:
        return ("Fix: wait for the unit to move, or pick a "
                "different free 3x3 site.")
    return "Fix: pick a different free 3x3 site on open ground."


def _pending_workshop_construction(buildings_section: Any,
                                   jobs_section: Any,
                                   subtype: str
                                   ) -> Optional[dict[str, Any]]:
    """The standing workshop of ``subtype`` still under
    construction, or None (VG-34).

    A workshop is "still under construction" when an unsuspended
    ConstructBuilding job sits at its center — the same match
    build_workshop's own completion check uses (the job
    disappearing while the building remains is completion). The
    job's ``suspend`` flag and the building's
    ``construction_stage`` are read as evidence, not the gate:
    a suspended construction never runs until resumed, so it is
    not a build this guard should wait on. Malformed input fails
    open (None): a non-dict section, a non-list entry list, a
    non-dict entry, a non-int building id, or a non-3-int
    center/pos never reads as "pending" — the guard only fires
    on a positively identified pending construction, so a bad
    read places (the old behaviour) instead of waiting on a
    ghost.
    """
    if not isinstance(buildings_section, dict):
        return None
    buildings = buildings_section.get("list")
    if not isinstance(buildings, list):
        return None
    jobs = (jobs_section.get("list")
            if isinstance(jobs_section, dict) else None)
    if not isinstance(jobs, list):
        return None
    pending_centers: set[tuple[int, int, int]] = set()
    for job in jobs:
        if not isinstance(job, dict):
            continue
        if job.get("type") != "ConstructBuilding":
            continue
        if job.get("suspend") is True:
            continue
        pos = job.get("pos")
        if (isinstance(pos, (list, tuple)) and len(pos) == 3
                and all(isinstance(v, int)
                        and not isinstance(v, bool) for v in pos)):
            pending_centers.add((pos[0], pos[1], pos[2]))
    for building in buildings:
        if not isinstance(building, dict):
            continue
        if building.get("type") != "Workshop":
            continue
        if building.get("subtype") != subtype:
            continue
        bid = building.get("id")
        if not isinstance(bid, int) or isinstance(bid, bool):
            continue
        center = building.get("center")
        if (isinstance(center, (list, tuple)) and len(center) == 3
                and all(isinstance(v, int)
                        and not isinstance(v, bool) for v in center)
                and (center[0], center[1], center[2])
                in pending_centers):
            return building
    return None


def build_workshop(client: DFHackClient, kind: str,
                   pos: tuple[int, int, int],
                   build_timeout: float = DEFAULT_BUILD_WALL_BACKSTOP_S,
                   timeout: float = 30.0,
                   placement: Optional[dict[str, Any]] = None,
                   from_pos: Optional[tuple[int, int, int]] = None,
                   build_tick_budget: float = DEFAULT_BUILD_TICK_BUDGET
                   ) -> ActionResult:
    """Place a workshop and wait for its construction to complete.

    Preconditions: the kind is known, the site is free, at least one
    accessible unit of the required material exists (an item inside a
    building — e.g. the embark wagon — does not count: jobs cannot use
    it). NO construction-labor precondition for the build MATERIAL
    (VG-55, 2026-12-02): the VG-33 premise that a
    ConstructBuilding job needs the labor for its material is false
    live — a labor-less dwarf built craftsdwarf's workshops
    #21-#24 on Udibendok, #24 with no citizen holding CARPENTER,
    MASON or BUILD_CONSTRUCTION — so a missing MATERIAL labor never
    refuses a build. A workshop's OWN construction labor is a
    different gate and DOES apply (forge-anvil track, live
    2026-12-04, fresh scratch fort): the forge's ConstructBuilding
    job sat unclaimed 15+ min with MASON only, and was claimed
    20 s after FORGE_WEAPON was enabled — the forge needs a forge
    labor (FORGE_WEAPON / FORGE_ARMOR / FORGE_FURNITURE /
    METAL_CRAFT). The clothier's shop is the same shape
    (build-workshop-timeout track, live 2026-12-06, fresh scratch
    fort, 3 reproductions): only a CLOTHESMAKER holder can claim
    it, and the sole holder took ~9.5k game ticks to claim it
    while idle, then ~4k ticks to walk over and build. VG-55
    checked only the material labors, not the workshop's own
    labor; the grounded own-labor map is
    WORKSHOP_CONSTRUCTION_LABORS, and the action fails fast
    below when no sane citizen holds the kind's own labor (the
    job could never be claimed). What can still strand a build
    is no dwarf ever going idle (VG-34/35: a dwarf chained on
    long jobs never hits the boundary at which the game assigns
    the job); rule 1e2 addresses that by suspending. The wait
    below is bounded by GAME TICKS (DEFAULT_BUILD_TICK_BUDGET),
    not wall clock: a 120 s wall wait advances the game only
    ~10k ticks at best on a mature fort (M1: 9,973) while a
    clothier's claim+build costs 10.7-34.4k ticks across holder
    positions (worst finished 34,405; see
    DEFAULT_BUILD_TICK_BUDGET), so the wall bound timed out on
    builds proceeding normally. The building
    appears in the buildings list immediately with a ConstructBuilding
    job; the game is then unpaused (if it was paused) and the action
    waits, bounded, for that job to finish. Completion is judged by
    the job disappearing while the building remains — the
    construction_stage value is recorded as evidence, not assumed.
    If the building vanishes instead, the game cancelled the job;
    the reason is taken from the newest announcement when one
    matches.

    VG-34: when a workshop of this kind is ALREADY under
    construction (an unsuspended ConstructBuilding job at a
    standing workshop's center), no second workshop is placed:
    the action waits on the pending one instead and returns its
    outcome (ok with the finished stage, timeout, or the
    cancellation), with ``already_under_construction`` in the
    detail. The planner keys its build rules on workshop
    existence, so it never re-orders a build for a workshop that
    stands — but a build can still be re-ordered on a tick whose
    buildings collect failed (the state reads as "no workshop"),
    and the model can retry the build after an ok=0 timeout
    (live: decision 1686 placed #22, still unbuilt ~16,000 ticks
    later). A retry that places a second workshop burns a site
    and a second construction job the fort cannot work yet.
    """
    started = time.monotonic()
    # Normalize the kind: the model reads "Still" from the catalog's
    # subtype and passes it capitalised; the registry keys are
    # lowercase. Accept any case (M1, 2026-11-26: the model failed
    # the still build twice on 'Still' vs 'still').
    kind = str(kind).strip().lower()
    spec = WORKSHOP_CATALOG.get(kind)
    if spec is None:
        raise _Fail("precondition",
                    f"unknown workshop kind {kind!r} (choose from "
                    f"{', '.join(sorted(WORKSHOP_CATALOG))})")
    if len(pos) != 3 or not all(isinstance(v, int) for v in pos):
        raise _Fail("precondition", f"bad pos: {pos!r} (want 3 ints)")
    width, height = spec["width"], spec["height"]
    # VG-34: wait on a pending workshop of this kind instead of
    # placing a second one (see the docstring). A suspended pending
    # job does NOT trigger the guard: a suspended construction
    # never runs until resumed, so waiting on it would burn the
    # timeout — the caller places (the old behaviour) and the R2-3
    # diagnosis names the resume. A failed buildings/jobs read is
    # a transport failure, like every other section read here.
    before = _read_section(client, "buildings", timeout=timeout)
    jobs_now = _read_section(client, "jobs", timeout=timeout)
    pending_building = _pending_workshop_construction(
        before, jobs_now, spec["subtype"])
    if pending_building is not None:
        building_id = pending_building.get("id")
        stage_at_guard = pending_building.get("construction_stage")
        _fail_fast_no_construction_labor(client, kind,
                                         timeout=timeout)
        done = _wait_construction_ticks(
            client, building_id, build_tick_budget, build_timeout,
            timeout=timeout)
        took_ms = round((time.monotonic() - started) * 1000)
        after_guard = _read_section(client, "buildings",
                                    timeout=timeout)
        base = {"kind": kind, "pos": list(pos),
                "building_id": building_id,
                "already_under_construction": True,
                "stage_at_guard": stage_at_guard,
                "tick_budget": build_tick_budget,
                "ticks_elapsed": done.get("ticks_elapsed")}
        if done.get("expired"):
            return ActionResult(
                ok=False, action="build_workshop",
                before={"building_count": before.get("count")},
                after={"building_count": after_guard.get("count"),
                       "building": pending_building},
                reason=(f"{kind} workshop #{building_id} already "
                        f"under construction (construction_stage "
                        f"{stage_at_guard}) but did not finish "
                        f"{_expired_text(done, build_tick_budget, build_timeout)} "
                        f"— no second workshop placed"),
                error_kind="timeout", took_ms=took_ms, detail=base)
        if done.get("cancelled"):
            return ActionResult(
                ok=False, action="build_workshop",
                before={"building_count": before.get("count")},
                after={"building_count": after_guard.get("count"),
                       "building": pending_building},
                reason=(f"{kind} workshop #{building_id} already "
                        f"under construction (construction_stage "
                        f"{stage_at_guard}) but the game cancelled "
                        f"its construction"
                        f"{_cancel_reason(client, timeout)} — no "
                        f"second workshop placed"),
                error_kind="verification", took_ms=took_ms,
                detail=base)
        final = done["building"]
        return ActionResult(
            ok=True, action="build_workshop",
            before={"building_count": before.get("count")},
            after={"building_count": after_guard.get("count"),
                   "building": final},
            reason=(f"{kind} workshop #{building_id} already under "
                    f"construction (construction_stage "
                    f"{stage_at_guard}); construction finished "
                    f"(construction_stage "
                    f"{final.get('construction_stage')}) — no "
                    f"second workshop placed"),
            took_ms=took_ms,
            detail={**base,
                    "stage_final": final.get("construction_stage")})
    site = _run_helper(client, "probe_site.lua",
                       {"x": pos[0], "y": pos[1], "z": pos[2],
                        "width": width, "height": height,
                        "from_x": from_pos[0] if from_pos else None,
                        "from_y": from_pos[1] if from_pos else None,
                        "from_z": from_pos[2] if from_pos else None},
                       timeout=timeout)
    if not site.get("ok", False):
        raise _Fail("transport",
                    f"site read-back failed: {site.get('error')}")
    if not site.get("free", False):
        problems = site.get("problems") or []
        raise _Fail("precondition",
                    "site not free: " + "; ".join(problems) + ". "
                    + _site_fix_hint(problems) + " "
                    + _alternative_site(client, "workshop", width,
                                        height, tuple(pos), placement,
                                        from_pos, timeout=timeout))
    mat = None
    for mat_type in spec.get("materials") or [spec["material"]]:
        probe = _run_helper(client, "probe_material.lua",
                            {"item_type": mat_type}, timeout=timeout)
        if not probe.get("ok", False):
            raise _Fail("transport",
                        f"material read-back failed: {probe.get('error')}")
        if probe.get("accessible", 0) >= 1:
            mat = probe
            break
    if mat is None:
        # Name the exact fix, not a generic hint: each kind's
        # alternatives come from materials.WORKSHOP_MATERIALS (the
        # same table the snapshot's Materials section reads), so the
        # error and the snapshot can never disagree about what a
        # build needs.
        from . import materials as _materials
        alts = _materials.WORKSHOP_MATERIALS.get(kind) or []
        labels = " or ".join(a["label"] for a in alts) or \
            ", ".join(spec.get("materials") or [spec["material"]])
        fixes = "; ".join(a["gather"] for a in alts)
        raise _Fail(
            "precondition",
            f"no accessible material for a {kind} workshop "
            f"(needs {labels}) — {fixes}")
    # VG-55, scoped: NO fail-fast on the MATERIAL labor any more.
    # The VG-33 check (refuse the build when no citizen holds the
    # labor for the material) was removed 2026-12-02: live on
    # Udibendok a labor-less dwarf built workshops #21-#24, so a
    # missing material labor never gates ConstructBuilding uptake
    # and the check refused builds the game would complete. The
    # workshop's OWN construction labor is a different gate and
    # DOES apply (clothier->CLOTHESMAKER, forge->a forge labor:
    # WORKSHOP_CONSTRUCTION_LABORS) — with no sane holder the
    # job can never be claimed, so refuse fast below instead of
    # burning the whole wait. What can still strand a build is
    # no idle dwarf (VG-34/35), which rule 1e2 addresses.
    _fail_fast_no_construction_labor(client, kind, timeout=timeout)
    before = _read_section(client, "buildings", timeout=timeout)
    out = _helper_or_fail(client, "act_build.lua",
                          {"type": spec["type"], "subtype": spec["subtype"],
                           "x": pos[0], "y": pos[1], "z": pos[2],
                           "width": width, "height": height,
                           "mat_type": mat.get("mat_type"),
                           "mat_index": mat.get("mat_index")},
                          timeout=timeout)
    building_id = out["id"]
    after_place = _read_section(client, "buildings", timeout=timeout)
    placed = next((b for b in after_place.get("list") or []
                   if b.get("id") == building_id), None)
    if placed is None:
        raise _Fail("verification",
                    f"workshop #{building_id} placed but not found in "
                    f"buildings on re-read")
    # Fail fast on a mat-NONE building: without an assigned material
    # the ConstructBuilding job can never be worked (carpenter #22,
    # 2026-11-26) and the wait below would burn the whole timeout.
    # The building's material is read back through the material probe
    # helper (buildings.lua does not expose mat_type).
    # EXCEPT furniture-item workshops (quern, millstone): their
    # material IS the furniture item, and the building's mat field
    # reads -1 until a dwarf installs it — the mat-NONE verdict
    # would be a false positive (2026-12-04, this track: the quern
    # placement read mat NONE here and then the game cancelled it
    # for a material mismatch, not for a missing material). For
    # those kinds the wait below (stage 3, or the building
    # vanishing on a game cancel) is the verification.
    placed_mat = _run_helper(client, "probe_bldg_mat.lua",
                             {"building_id": building_id}, timeout=timeout)
    if not placed_mat.get("ok", False):
        # The probe itself failed — the read never happened. That
        # is a transport failure (outcome unknown), not a mat-NONE
        # building (2026-11-27, external review Table 5 row 2):
        # the old code read mat_type off the failed probe, got -1,
        # and reported "placed with no material" as verification.
        raise _Fail("transport",
                    f"material read-back failed: "
                    f"{placed_mat.get('error')}")
    if (placed_mat.get("mat_type", -1) in (None, -1)
            and kind not in ("quern", "millstone")):
        return ActionResult(
            ok=False, action="build_workshop",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count"),
                   "building": placed},
            reason=(f"workshop #{building_id} placed with no material "
                    f"(mat NONE) — the game assigned no construction "
                    f"item; deconstruct it and retry"),
            error_kind="verification",
            took_ms=round((time.monotonic() - started) * 1000),
            detail={"kind": kind, "pos": list(pos),
                    "building_id": building_id})

    done = _wait_construction_ticks(
        client, building_id, build_tick_budget, build_timeout,
        timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    base = {"kind": kind, "pos": list(pos), "building_id": building_id,
            "stage_at_placement": out.get("construction_stage"),
            "tick_budget": build_tick_budget,
            "ticks_elapsed": done.get("ticks_elapsed")}
    if done.get("expired"):
        return ActionResult(
            ok=False, action="build_workshop",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count"),
                   "building": placed},
            reason=(f"workshop #{building_id} placed but construction did "
                    f"not finish "
                    f"{_expired_text(done, build_tick_budget, build_timeout)}"),
            error_kind="timeout", took_ms=took_ms, detail=base)
    if done.get("cancelled"):
        reason = (f"workshop #{building_id} placed but the game "
                  f"cancelled its construction")
        try:
            reps = _read_section(client, "reports", timeout=timeout)
            texts = [a.get("text", "")
                     for a in reps.get("announcements") or []]
            cancel = next((t for t in reversed(texts)
                           if "cancels" in t or "unable to complete" in t),
                          None)
            if cancel:
                reason += f": {cancel!r}"
        except _Fail:
            pass
        return ActionResult(
            ok=False, action="build_workshop",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count")},
            reason=reason, error_kind="verification", took_ms=took_ms,
            detail=base)
    final = done["building"]
    return ActionResult(
        ok=True, action="build_workshop",
        before={"building_count": before.get("count")},
        after={"building_count": after_place.get("count"),
               "building": final},
        reason=(f"{kind} workshop #{building_id} built at "
                f"{final.get('center')} "
                f"(construction_stage {final.get('construction_stage')})"),
        took_ms=took_ms, detail={**base,
                                 "stage_final":
                                     final.get("construction_stage")})


#: Depot material stock -> the item type probe_material.lua reads.
#: Mirrors trading.DEPOT_MATERIALS (stone, wood, metal, in that
#: order); the trading plan picks the stock, this action probes it.
_DEPOT_MATERIAL_ITEM_TYPES: dict[str, str] = {
    "stone_units": "BOULDER",
    "wood_units": "WOOD",
    "metal_bar_units": "BAR",
}


def build_depot(client: DFHackClient, pos: tuple[int, int, int],
                material: str = "stone_units",
                build_timeout: float = DEFAULT_BUILD_TIMEOUT,
                timeout: float = 30.0,
                placement: Optional[dict[str, Any]] = None,
                from_pos: Optional[tuple[int, int, int]] = None
                ) -> ActionResult:
    """Place a trade depot (5x5) and wait for its construction.

    The depot build (TRADING.md §2.2, §8.1): exactly one depot is
    ever built, on a site trading.plan_depot approved, with 3 units
    of one material (``material`` is the stock name from the plan:
    ``stone_units`` / ``wood_units`` / ``metal_bar_units``).
    Mirrors build_workshop: probe the 5x5 site, probe the material,
    place via act_build.lua (type TradeDepot, no subtype), verify
    the placement and the material, then wait for the
    ConstructBuilding job to finish. Caveat (TRADING.md, flagged in
    the plan, not hidden): the stone check is a proxy — the stocks
    section does not split economic from non-economic stone, so
    this build uses the first accessible boulder the probe finds
    and the live build must confirm it is non-economic.
    """
    started = time.monotonic()
    material = str(material).strip()
    item_type = _DEPOT_MATERIAL_ITEM_TYPES.get(material)
    if item_type is None:
        raise _Fail(
            "precondition",
            f"unknown depot material {material!r} (choose from "
            f"{', '.join(sorted(_DEPOT_MATERIAL_ITEM_TYPES))})")
    if len(pos) != 3 or not all(isinstance(v, int) for v in pos):
        raise _Fail("precondition", f"bad pos: {pos!r} (want 3 ints)")
    width, height = 5, 5
    site = _run_helper(client, "probe_site.lua",
                       {"x": pos[0], "y": pos[1], "z": pos[2],
                        "width": width, "height": height,
                        "from_x": from_pos[0] if from_pos else None,
                        "from_y": from_pos[1] if from_pos else None,
                        "from_z": from_pos[2] if from_pos else None},
                       timeout=timeout)
    if not site.get("ok", False):
        raise _Fail("transport",
                    f"site read-back failed: {site.get('error')}")
    if not site.get("free", False):
        problems = site.get("problems") or []
        raise _Fail("precondition",
                    "site not free: " + "; ".join(problems) + ". "
                    + _site_fix_hint(problems) + " "
                    + _alternative_site(client, "depot", width,
                                        height, tuple(pos), placement,
                                        from_pos, timeout=timeout))
    probe = _run_helper(client, "probe_material.lua",
                        {"item_type": item_type}, timeout=timeout)
    if not probe.get("ok", False):
        raise _Fail("transport",
                    f"material read-back failed: {probe.get('error')}")
    if probe.get("accessible", 0) < 3:
        raise _Fail(
            "precondition",
            f"no accessible material for a depot (needs 3 {material}, "
            f"only {probe.get('accessible', 0)} accessible)")
    mat = probe
    before = _read_section(client, "buildings", timeout=timeout)
    out = _helper_or_fail(client, "act_build.lua",
                          {"type": "TradeDepot", "subtype": None,
                           "x": pos[0], "y": pos[1], "z": pos[2],
                           "width": width, "height": height,
                           "mat_type": mat.get("mat_type"),
                           "mat_index": mat.get("mat_index")},
                          timeout=timeout)
    building_id = out["id"]
    after_place = _read_section(client, "buildings", timeout=timeout)
    placed = next((b for b in after_place.get("list") or []
                   if b.get("id") == building_id), None)
    if placed is None:
        raise _Fail("verification",
                    f"depot #{building_id} placed but not found in "
                    f"buildings on re-read")
    placed_mat = _run_helper(client, "probe_bldg_mat.lua",
                             {"building_id": building_id}, timeout=timeout)
    if not placed_mat.get("ok", False):
        raise _Fail("transport",
                    f"material read-back failed: "
                    f"{placed_mat.get('error')}")
    if placed_mat.get("mat_type", -1) in (None, -1):
        return ActionResult(
            ok=False, action="build_depot",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count"),
                   "building": placed},
            reason=(f"depot #{building_id} placed with no material "
                    f"(mat NONE) — the game assigned no construction "
                    f"item; deconstruct it and retry"),
            error_kind="verification",
            took_ms=round((time.monotonic() - started) * 1000),
            detail={"pos": list(pos), "material": material,
                    "building_id": building_id})

    def _construction_done() -> Any:
        cur = _read_section(client, "buildings", timeout=timeout)
        b = next((x for x in cur.get("list") or []
                  if x.get("id") == building_id), None)
        if b is None:
            return {"cancelled": True}
        jobs = _read_section(client, "jobs", timeout=timeout)
        mine = [j for j in jobs.get("list") or []
                if j.get("type") == "ConstructBuilding"
                and j.get("pos") == b.get("center")]
        if not mine:
            return {"building": b}
        return None

    done = _wait_for_paused(client, _construction_done, build_timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    base = {"pos": list(pos), "material": material,
            "building_id": building_id,
            "stage_at_placement": out.get("construction_stage")}
    if done is None:
        return ActionResult(
            ok=False, action="build_depot",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count"),
                   "building": placed},
            reason=(f"depot #{building_id} placed but construction did "
                    f"not finish within {wait_bound_text(build_timeout)}"),
            error_kind="timeout", took_ms=took_ms, detail=base)
    if done.get("cancelled"):
        reason = (f"depot #{building_id} placed but the game "
                  f"cancelled its construction")
        try:
            reps = _read_section(client, "reports", timeout=timeout)
            texts = [a.get("text", "")
                     for a in reps.get("announcements") or []]
            cancel = next((t for t in reversed(texts)
                           if "cancels" in t or "unable to complete" in t),
                          None)
            if cancel:
                reason += f": {cancel!r}"
        except _Fail:
            pass
        return ActionResult(
            ok=False, action="build_depot",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count")},
            reason=reason, error_kind="verification", took_ms=took_ms,
            detail=base)
    final = done["building"]
    return ActionResult(
        ok=True, action="build_depot",
        before={"building_count": before.get("count")},
        after={"building_count": after_place.get("count"),
               "building": final},
        reason=(f"depot #{building_id} built at "
                f"{final.get('center')} "
                f"(construction_stage {final.get('construction_stage')})"),
        took_ms=took_ms, detail={**base,
                                 "stage_final":
                                     final.get("construction_stage")})


# -- caravan-leg trade (TRADING.md §2.3, §8.4, §10.1) -------------------
#
# The trade screen is game-committing, so every step below has a
# gate and a read-back. The gates, in order: the depot exists, a
# caravan is at it, a trader is at it, and (for the confirm) the
# agent approved the named offer AND the screen's own selection
# matches that offer exactly. A step that cannot be verified fails
# with the game's own state named; nothing here reports success on
# "the key was sent". The viewscreen fields are df-structures
# v0.47.05 (proof/trade-caravan-leg/PROOF.md has the live steps that
# are still owed).


def _trade_op(client: DFHackClient, op: str,
              timeout: float = 30.0, **params: Any) -> dict[str, Any]:
    """Run one ``act_trade.lua`` op; transport failures propagate."""
    return _run_helper(client, "act_trade.lua",
                       {"op": op, **params}, timeout=timeout)


def _trade_depot_state(client: DFHackClient,
                       timeout: float = 30.0) -> dict[str, Any]:
    """Read every depot, caravan and trader (strict parse).

    A failed probe is a transport failure (the action cannot see the
    game), never an empty result that reads as "no depot".
    """
    out = _trade_op(client, "probe_depot", timeout=timeout)
    if not out.get("ok", False):
        raise _Fail("transport",
                    f"trade depot probe failed: {out.get('error')!r}")
    try:
        return trade_caravan.parse_depot_dump(out)
    except (TypeError, ValueError) as exc:
        raise _Fail("transport",
                    f"trade depot probe returned malformed data: "
                    f"{exc}") from exc


def _trade_screen_state(client: DFHackClient,
                        timeout: float = 30.0) -> dict[str, Any]:
    """Read the open trade screen (strict parse)."""
    out = _trade_op(client, "probe_screen", timeout=timeout)
    if not out.get("ok", False):
        raise _Fail("transport",
                    f"trade screen probe failed: {out.get('error')!r}")
    try:
        return trade_caravan.parse_screen_dump(out)
    except (TypeError, ValueError) as exc:
        raise _Fail("transport",
                    f"trade screen probe returned malformed data: "
                    f"{exc}") from exc


def _trade_settle(client: DFHackClient, timeout: float,
                  want: Callable[[dict[str, Any]], bool],
                  settle_s: float = 5.0) -> dict[str, Any]:
    """Let a fed screen transition process, then read the screen.

    Tradelist -> tradegoods and LEAVESCREEN out of tradegoods
    process on the next game tick, not while paused
    (live-verified 2026-12-12). Unpause, poll probe_screen
    until ``want`` holds or the budget runs out, and restore
    the prior pause state either way. Returns the last screen
    read; the caller judges it.
    """
    was_paused = get_paused(client)
    screen = _trade_screen_state(client, timeout=timeout)
    if want(screen):
        return screen
    deadline = time.monotonic() + settle_s
    try:
        if was_paused:
            set_paused(client, False)
        while time.monotonic() < deadline:
            time.sleep(0.25)
            screen = _trade_screen_state(client, timeout=timeout)
            if want(screen):
                break
            # Announcement auto-pauses stall the transition.
            if was_paused and get_paused(client):
                set_paused(client, False)
    finally:
        if was_paused:
            set_paused(client, True)
    return screen


def _trade_items(items: Any) -> list[dict[str, Any]]:
    try:
        return trade_caravan.normalise_items(items)
    except (TypeError, ValueError) as exc:
        raise _Fail("precondition", f"bad items list: {exc}") from exc


def _trade_raise(out: dict[str, Any], default_kind: str,
                 default_error: str) -> None:
    """Raise a helper refusal with a sanitised kind (one copy).

    The Lua ``kind`` is untrusted input like any other helper JSON:
    only ``precondition``/``verification`` pass through, anything
    else (a typo, a ``transport`` that would make the rehearsal
    restart the game over a refusal) becomes ``verification`` —
    the same rule ``_helper_or_fail`` applies. The error text is
    kept verbatim when it is a non-empty string.
    """
    kind = out.get("kind")
    if kind not in ("precondition", "verification"):
        kind = default_kind if default_kind in (
            "precondition", "verification") else "verification"
    error = out.get("error")
    raise _Fail(kind, error if isinstance(error, str) and error
                else default_error)


def _trade_close_best_effort(client: DFHackClient,
                             timeout: float) -> str:
    """Close a trade screen a failed entry may have left up.

    Returns a note for the failure reason. Never raises: the
    original refusal is the result, and a cleanup that also fails
    must say so in that result instead of masking it. A screen
    that is not up needs no feed; a probe that cannot read the
    screen is reported, not assumed closed.
    """
    try:
        screen = _trade_screen_state(client, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - note, never mask
        return (f"; cleanup could not read the screen ({exc}), so "
                "a trade screen may still be up — call trade_leave")
    def _closed(sc: dict[str, Any]) -> bool:
        focus = str(sc.get("focus"))
        return (not sc.get("is_trade_screen")
                and "tradelist" not in focus
                and "QueryBuilding" not in focus)
    if _closed(screen):
        return "; no trade screen was left up"
    try:
        for _ in range(4):
            out = _trade_op(client, "leave", timeout=timeout)
            if out.get("ok") is not True:
                break
            screen = _trade_settle(client, timeout, _closed,
                                   settle_s=min(5.0, timeout))
            if _closed(screen):
                return "; the screen it opened was closed again"
    except Exception as exc:  # noqa: BLE001 - note, never mask
        return (f"; cleanup leave failed ({exc}) \u2014 the trade "
                f"screen may still be up; call trade_leave")
    return ("; cleanup leave did not verify the screen closed "
            f"(focus {screen.get('focus')!r}) \u2014 call trade_leave")


def trade_request_trader(client: DFHackClient,
                         broker_only: bool = True,
                         timeout: float = 30.0) -> ActionResult:
    """Request a trader at the depot (the depot's 'request trader' option).

    Drives the depot menu's own toggles (request trader, and
    broker-only when ``broker_only`` is False). Writing
    ``trade_flags`` directly does NOT post the TradeAtDepot job
    (live-verified 2026-12-12 on forced and natural caravans:
    flags read back set, no job for minutes; the menu toggle
    posted it in under 10s). The dwarf must still walk there,
    so this action verifies the flags, not an arrival. Call
    trade_enter after a trader reaches the depot; it refuses
    until one does.

    Verification: the flags read back from the depot after the
    menu toggles.
    """
    if not isinstance(broker_only, bool):
        raise _Fail("precondition",
                    f"broker_only must be a bool, got {broker_only!r}")
    started = time.monotonic()
    dump = _trade_depot_state(client, timeout=timeout)
    depot, why = trade_caravan.the_depot(dump)
    if depot is None:
        raise _Fail("precondition", why)
    out = _trade_op(client, "request_trader", timeout=timeout,
                    depot_id=depot["id"],
                    broker_only=broker_only)
    if out.get("ok") is not True:
        _trade_raise(out, "verification", "the request failed")
    if out.get("depot_id") != depot["id"] \
            or out.get("trader_requested") is not True \
            or out.get("anyone_can_trade") is not (not broker_only):
        raise _Fail(
            "verification",
            f"the trader request on depot #{depot['id']} did not "
            f"read back as set (depot_id {out.get('depot_id')!r}, "
            f"trader_requested {out.get('trader_requested')!r}, "
            f"anyone_can_trade {out.get('anyone_can_trade')!r})")
    return ActionResult(
        ok=True, action="trade_request_trader",
        before={"depot": trade_caravan.describe_depot(depot)},
        after={"depot_id": depot["id"],
               "trader_requested": True,
               "anyone_can_trade": out.get("anyone_can_trade")},
        reason=(f"trader requested at depot #{depot['id']} "
                f"({'anyone may trade' if not broker_only else 'broker only'}); "
                "a dwarf must still walk there — trade_enter refuses "
                "until one arrives"),
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"depot_id": depot["id"],
                "broker_only": broker_only})


def trade_move_goods(client: DFHackClient, items: Any,
                     timeout: float = 30.0) -> ActionResult:
    """Mark goods for hauling to the trade depot.

    Creates the game's own ``BringItemToDepot`` jobs — the same job,
    item ref and building-holder ref recipe DFHack's 0.47 autotrade
    plugin uses — so the hauling is real game work, not a fake move.
    ``items`` is a list of ``{"item_id": int, "count": int?}``; ids
    come from the snapshot or the stocks/items read. The action
    refuses, before writing anything, an untradeable or forbidden
    item, an item already in a job, in a building or held by a
    trader, and an item already at the depot.

    Verification: the jobs read back from the game carry the created
    ids and type BringItemToDepot. Success means "marked for hauling",
    not "at the depot" — check the depot section after the haulers
    finish.
    """
    started = time.monotonic()
    specs = _trade_items(items)
    dump = _trade_depot_state(client, timeout=timeout)
    plan = trade_caravan.plan_move_goods(dump, specs)
    if not plan.get("ok"):
        raise _Fail("precondition",
                    "; ".join(plan.get("refusals") or [])
                    or "cannot move goods to the depot")
    out = _trade_op(client, "move_goods", timeout=timeout,
                    depot_id=plan["depot_id"], items=specs)
    if out.get("ok") is not True:
        _trade_raise(out, "precondition", "the move failed")
    jobs = out.get("jobs")
    if not isinstance(jobs, list) or len(jobs) != len(specs) \
            or any(not isinstance(j, dict) for j in jobs):
        raise _Fail(
            "verification",
            f"the move read-back is malformed: jobs {jobs!r} for "
            f"{len(specs)} item(s)")
    job_ids = [j.get("job_id") for j in jobs]
    job_items = [j.get("item_id") for j in jobs]
    if any(isinstance(j, bool) or not isinstance(j, int) or j < 0
           for j in job_ids) \
            or len(set(job_ids)) != len(job_ids) \
            or sorted(job_items) != sorted(
                s["item_id"] for s in specs):
        raise _Fail(
            "verification",
            "the move read-back does not name one distinct job per "
            f"item (jobs {jobs!r})")
    read_back = _read_section(client, "jobs", timeout=timeout)
    live = {j.get("id"): j for j in read_back.get("list") or []
            if isinstance(j, dict)}
    created = [jid for jid in job_ids
               if live.get(jid, {}).get("type") == "BringItemToDepot"]
    if len(created) != len(specs):
        raise _Fail(
            "verification",
            f"the game read-back shows {len(created)} of "
            f"{len(specs)} BringItemToDepot job(s) at the depot "
            f"(jobs {job_ids})")
    return ActionResult(
        ok=True, action="trade_move_goods",
        before={"depot": trade_caravan.describe_depot(
            _trade_depot_of(dump))},
        after={"depot_id": plan["depot_id"], "jobs": created,
               "items": [i["item_id"] for i in specs]},
        reason=(f"marked {len(specs)} item(s) for hauling to depot "
                f"#{plan['depot_id']} (jobs {created}); they are not "
                "at the depot until the haulers finish"),
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"jobs": jobs, "depot_id": plan["depot_id"]})


def _trade_depot_of(dump: dict[str, Any]) -> dict[str, Any]:
    """The one depot of a parsed dump (a precondition if absent)."""
    depot, why = trade_caravan.the_depot(dump)
    if depot is None:
        raise _Fail("precondition", why)
    return depot


def trade_enter(client: DFHackClient,
                depot_id: Optional[int] = None,
                timeout: float = 30.0) -> ActionResult:
    """Open the trade screen at the depot and verify it is up.

    Gates, in order: one depot exists, a caravan is at the depot, a
    trader is at the depot. Then the depot menu is opened through the
    game's own input feed (the cursor moves to the depot, the depot
    menu opens, the trade key is fed) and the resulting focus is
    read. A screen that opens without traders, or a screen that does
    not open at all, is closed again and reported as a failure, so a
    refused entry never blocks the clock. ``depot_id`` is optional;
    when given it must name the one depot.
    """
    if depot_id is not None and (isinstance(depot_id, bool)
                                 or not isinstance(depot_id, int)
                                 or depot_id < 0):
        raise _Fail("precondition",
                    f"depot_id must be a non-negative int, got "
                    f"{depot_id!r}")
    started = time.monotonic()
    dump = _trade_depot_state(client, timeout=timeout)
    depot, why = trade_caravan.the_depot(dump)
    if depot is None:
        raise _Fail("precondition", why)
    if depot_id is not None and depot_id != depot["id"]:
        raise _Fail("precondition",
                    f"depot_id {depot_id} is not the depot "
                    f"(#{depot['id']})")
    caravan, why = trade_caravan.the_caravan(dump)
    if caravan is None:
        raise _Fail("precondition", why)
    if not dump.get("traders_at_depot"):
        raise _Fail(
            "precondition",
            f"no trader is at depot #{depot['id']} "
            f"({caravan.get('civ_name')} caravan waiting); request "
            "one with trade_request_trader and wait for it to arrive")
    out = _trade_op(client, "enter", timeout=timeout,
                    depot_id=depot["id"])
    if out.get("ok") is True and out.get("pending"):
        # Tradelist is up; tradegoods replaces it on the next
        # game tick. Unpause, poll, re-pause. The settled screen
        # is already strictly parsed.
        screen = _trade_settle(
            client, timeout,
            lambda sc: bool(sc.get("is_trade_screen")),
            settle_s=min(5.0, timeout))
        out = {"ok": True, "screen": screen, "settled": True,
               "menu_focus": out.get("menu_focus")}
    if out.get("ok") is not True:
        # The Lua cleanup is best-effort too; verify from here that
        # no modal was left blocking the clock, whatever it said.
        note = _trade_close_best_effort(client, timeout)
        kind = out.get("kind")
        if kind not in ("precondition", "verification"):
            kind = "verification"
        error = out.get("error")
        raise _Fail(kind, (error if isinstance(error, str) and error
                           else "the trade screen did not open")
                    + note)
    if out.get("settled"):
        screen = out["screen"]
    else:
        try:
            screen = trade_caravan.parse_screen_dump(
                out.get("screen"))
        except (TypeError, ValueError) as exc:
            note = _trade_close_best_effort(client, timeout)
            raise _Fail("transport",
                        f"the trade screen read-back is malformed: "
                        f"{exc}{note}") from exc
    problems = []
    if not screen.get("is_trade_screen"):
        problems.append("the read-back is not a trade screen")
    elif not screen.get("has_traders"):
        problems.append("the read-back shows no traders")
    if screen.get("is_trade_screen"):
        # Identity: the screen must be THIS depot's screen for THIS
        # caravan. An already-open screen for another depot (or an
        # unreadable identity) is a refusal, never a silent trade
        # with whoever happened to be up.
        if screen.get("depot_id") != depot["id"]:
            problems.append(
                f"the screen is for depot "
                f"#{screen.get('depot_id')!r}, not depot "
                f"#{depot['id']}")
        if screen.get("caravan_entity") != caravan.get("entity"):
            problems.append(
                f"the screen's caravan entity is "
                f"{screen.get('caravan_entity')!r}, not the "
                f"{caravan.get('civ_name')} caravan "
                f"(entity {caravan.get('entity')})")
        if screen.get("trade_state") not in (None, "AtDepot"):
            problems.append(
                f"the screen's caravan is "
                f"{screen.get('trade_state')!r}, not AtDepot")
    if problems:
        note = _trade_close_best_effort(client, timeout)
        raise _Fail(
            "verification",
            "the trade screen opened but "
            + "; ".join(problems)
            + f" ({trade_caravan.screen_summary(screen)}){note}")
    return ActionResult(
        ok=True, action="trade_enter",
        before={"depot": trade_caravan.describe_depot(depot),
                "caravan": caravan.get("civ_name")},
        after={"screen": trade_caravan.screen_summary(screen),
               "focus": screen.get("focus")},
        reason=(f"trade screen open at depot #{depot['id']} with the "
                f"{caravan.get('civ_name')} caravan "
                f"({trade_caravan.screen_summary(screen)})"),
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"depot_id": depot["id"],
                "already_open": bool(out.get("already_open"))})


def _trade_select(client: DFHackClient, action: str, side: str,
                  items: Any, timeout: float) -> ActionResult:
    """Shared body of trade_sell / trade_buy (one side each)."""
    started = time.monotonic()
    specs = _trade_items(items)
    before = _trade_screen_state(client, timeout=timeout)
    try:
        plan = trade_caravan.plan_selection(before, side, specs)
    except (TypeError, ValueError) as exc:
        raise _Fail("precondition", f"bad selection: {exc}") from exc
    if not plan.get("ok"):
        raise _Fail("precondition",
                    "; ".join(plan.get("refusals") or [])
                    or "the selection is not valid")
    out = _trade_op(client, "select", timeout=timeout,
                    side=side, items=specs, mode="select")
    if out.get("ok") is not True:
        _trade_raise(out, "precondition", "the selection failed")
    try:
        after = trade_caravan.parse_screen_dump(out.get("screen"))
    except (TypeError, ValueError) as exc:
        raise _Fail("transport",
                    f"the selection read-back is malformed: "
                    f"{exc}") from exc
    list_name = trade_caravan.SIDE_LISTS[side]
    rows = {r["id"]: r for r in after.get(list_name) or []}
    problems: list[str] = []
    for spec in specs:
        row = rows.get(spec["item_id"])
        if row is None:
            problems.append(f"item #{spec['item_id']} is gone from "
                            f"the {side} list")
            continue
        if not row.get("selected"):
            problems.append(f"item #{spec['item_id']} did not take "
                            "the selection")
            continue
        count = row.get("count")
        want = spec.get("count")
        if not isinstance(count, int) or count < 1:
            problems.append(
                f"item #{spec['item_id']} is selected but the game "
                f"shows count {count!r}")
        elif want is not None and count != want:
            problems.append(
                f"item #{spec['item_id']} took count {count}, not "
                f"the requested {want}")
    if problems:
        raise _Fail("verification",
                    "the selection did not take: "
                    + "; ".join(problems))
    return ActionResult(
        ok=True, action=action,
        before={"screen": trade_caravan.screen_summary(before)},
        after={"screen": trade_caravan.screen_summary(after),
               "selected": [s["item_id"] for s in specs]},
        reason=(f"selected {len(specs)} item(s) to {side} on the "
                f"trade screen "
                f"({trade_caravan.screen_summary(after)})"),
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"side": side, "list": list_name,
                "items": specs})


def trade_sell(client: DFHackClient, items: Any,
               timeout: float = 30.0) -> ActionResult:
    """Select fort goods to OFFER for sale (the broker side).

    ``items`` is a list of ``{"item_id": int, "count": int?}``. The
    trade screen must already be open (trade_enter); an id that is not
    on the fort's list is refused by name, before anything is
    written. The helper sets the screen's own selection flag (and the
    count when given) — the same fields the game's select key writes,
    no UI keystroke. Verification: those fields and counts read back
    for every item. The screen is not confirmed here.
    """
    return _trade_select(client, "trade_sell", "sell", items,
                         timeout)


def trade_buy(client: DFHackClient, items: Any,
              timeout: float = 30.0) -> ActionResult:
    """Select caravan goods to TAKE (the merchant/trader side).

    ``items`` is a list of ``{"item_id": int, "count": int?}``. The
    trade screen must already be open (trade_enter); an id that is not
    on the merchant's list is refused by name. The helper sets the
    screen's own selection flag (and the count when given), no UI
    keystroke. Verification: those fields and counts read back for
    every item. The screen is not confirmed here.
    """
    return _trade_select(client, "trade_buy", "buy", items, timeout)


def trade_leave(client: DFHackClient,
                timeout: float = 30.0) -> ActionResult:
    """Close the trade screen if it is open (LEAVESCREEN).

    A failed confirm leaves the screen up, and the game's screens take
    the input feed: leaving it open would block every later UI action.
    LEAVESCREEN out of tradegoods processes on the next game tick,
    not while paused (live-verified 2026-12-12), and the layers are
    tradegoods -> depot menu -> Default, so this feeds one key,
    unpauses to let it process, re-pauses, and repeats until the
    focus read-back is clean. Any selection is cleared first:
    Esc does not leave with one up, and leaving discards it.
    If no trade screen was open this succeeds and says so
    (nothing to close).
    """
    started = time.monotonic()

    def _closed(sc: dict[str, Any]) -> bool:
        focus = str(sc.get("focus"))
        return (not sc.get("is_trade_screen")
                and "tradelist" not in focus
                and "QueryBuilding" not in focus)

    screen = _trade_screen_state(client, timeout=timeout)
    if _closed(screen):
        return ActionResult(
            ok=True, action="trade_leave",
            after={"focus": screen.get("focus")},
            reason=(f"no trade screen was open (focus "
                    f"{screen.get('focus')!r}); nothing to close"),
            took_ms=round((time.monotonic() - started) * 1000))
    if screen.get("is_trade_screen"):
        # Esc does not leave tradegoods with a selection up
        # (live-verified 2026-12-12: four feeds, focus unmoved;
        # clearing both sides first, leave closed in two).
        # Leaving discards the selection, as it does in the game.
        for side in ("sell", "buy"):
            out = _trade_op(client, "select", timeout=timeout,
                            side=side, items=[], mode="clear")
            if out.get("ok") is not True:
                _trade_raise(out, "verification",
                             "clearing the selection before "
                             "leaving failed")
    feeds = 0
    for _ in range(4):
        out = _trade_op(client, "leave", timeout=timeout)
        if out.get("ok") is not True:
            _trade_raise(out, "verification", "the leave failed")
        feeds += 1
        screen = _trade_settle(client, timeout, _closed,
                                   settle_s=min(5.0, timeout))
        if _closed(screen):
            break
    if not _closed(screen):
        raise _Fail(
            "verification",
            f"the trade screen is still open after {feeds} "
            f"LEAVESCREEN feed(s) (focus {screen.get('focus')!r})")
    return ActionResult(
        ok=True, action="trade_leave",
        after={"focus": screen.get("focus"), "feeds": feeds},
        reason=(f"trade screen closed after {feeds} LEAVESCREEN "
                f"feed(s); focus {screen.get('focus')!r}"),
        took_ms=round((time.monotonic() - started) * 1000))


def trade_confirm(client: DFHackClient, sell: Any = None,
                  buy: Any = None, offer_approved: bool = False,
                  timeout: float = 30.0) -> ActionResult:
    """Confirm the approved offer on the trade screen (game-committing).

    ``sell`` and ``buy`` are the approved offer's item lists (the
    same shape trade_sell / trade_buy take). The agent must set
    ``offer_approved`` True: without it the action refuses — the
    screen is never chosen for the player. Before the confirm key is
    fed, the screen's own selection must match the approved offer
    exactly (every approved item selected with exactly its count, no
    extra selected stack; an empty offer is refused).

    Verification: the game's own ``trade_reply`` must be
    TradeAccepted; a counteroffer, a refusal or an unattested reply is
    a named failure. Then the depot read-back must show ownership
    actually moved: both sides' goods stay in the depot and
    ``flags.trader`` flips (live-verified 2026-12-12), so every sold
    item must read trader=true after and every bought item
    trader=false, stack counts unchanged. A partial-stack trade is
    not proven by this read-back and fails by name.
    The harness never seizes and never gifts. A failed confirm leaves
    the screen up (the agent may change the offer); close it with
    trade_leave when the agent is done.
    """
    started = time.monotonic()
    sell_specs = _trade_items(sell or [])
    buy_specs = _trade_items(buy or [])
    if not isinstance(offer_approved, bool):
        raise _Fail("precondition", "offer_approved must be a bool")
    if not offer_approved:
        raise _Fail(
            "precondition",
            "refusing to confirm: the agent has not approved a named "
            "offer (the trade screen is never chosen for the player)")
    screen = _trade_screen_state(client, timeout=timeout)
    try:
        match = trade_caravan.selection_matches(screen, sell_specs,
                                                buy_specs)
    except (TypeError, ValueError) as exc:
        raise _Fail("precondition",
                    f"bad approved offer: {exc}") from exc
    if not match.get("ok"):
        raise _Fail(
            "precondition",
            "the screen selection does not match the approved offer: "
            + "; ".join(match.get("mismatches") or []))
    dump_before = _trade_depot_state(client, timeout=timeout)
    depot_before = _trade_depot_of(dump_before)
    caravan_before, why = trade_caravan.the_caravan(dump_before)
    if caravan_before is None:
        raise _Fail("precondition", why)
    if screen.get("depot_id") != depot_before["id"] \
            or screen.get("caravan_entity") != \
            caravan_before.get("entity"):
        raise _Fail(
            "precondition",
            "the open screen is not this depot/caravan's screen "
            f"(screen depot #{screen.get('depot_id')!r} entity "
            f"{screen.get('caravan_entity')!r}; depot "
            f"#{depot_before['id']} entity "
            f"{caravan_before.get('entity')}); refusing to confirm "
            "against an unidentified screen")
    # Fill each count-less spec with the screen's exact selected
    # quantity, so the post-trade check is exact end to end: the
    # approved amount is what the screen showed, no more.
    def _exact(specs: list[dict[str, Any]],
               selected: list[dict[str, Any]]
               ) -> list[dict[str, Any]]:
        counts = {r["id"]: r.get("count") for r in selected}
        return [{"item_id": s["item_id"],
                 "count": s.get("count", counts.get(s["item_id"]))}
                for s in specs]
    sell_exact = _exact(sell_specs, match["sell_selected"])
    buy_exact = _exact(buy_specs, match["buy_selected"])
    before_items = list(depot_before.get("items") or [])
    out = _trade_op(client, "confirm", timeout=timeout)
    if out.get("ok") is not True:
        _trade_raise(out, "verification", "the confirm failed")
    try:
        after_screen = trade_caravan.parse_screen_dump(
            out.get("screen"))
    except (TypeError, ValueError) as exc:
        raise _Fail("verification",
                    "the game's reply is unreadable: "
                    f"{exc}") from exc
    if after_screen.get("trade_reply") in (
            None, "None", "Unknown", "Welcome") \
            and not after_screen.get("has_offer"):
        # TRADE_TRADE processes on the next game tick like the
        # other trade-screen keys (live-verified 2026-12-12:
        # reply still Welcome immediately after the feed);
        # settle before judging the reply.
        after_screen = _trade_settle(
            client, timeout,
            lambda sc: sc.get("trade_reply") not in
            (None, "None", "Unknown", "Welcome")
            or bool(sc.get("has_offer")),
            settle_s=min(5.0, timeout))
    if after_screen.get("trade_reply") == "Welcome" \
            and not after_screen.get("has_offer"):
        # Still Welcome after a settle: DFHack's confirm plugin
        # is holding a "Confirm trade" dialog over the screen
        # (live-verified 2026-12-12; the dialog is not a
        # viewscreen). SELECT is its Ok key. With the plugin
        # disabled the reply moves on the settle above and this
        # feed never happens.
        out = _trade_op(client, "dialog_ok", timeout=timeout)
        if out.get("ok") is not True:
            _trade_raise(out, "verification",
                         "the confirm dialog feed failed")
        after_screen = _trade_settle(
            client, timeout,
            lambda sc: sc.get("trade_reply") not in
            (None, "None", "Unknown", "Welcome")
            or bool(sc.get("has_offer")),
            settle_s=min(5.0, timeout))
    verdict = trade_caravan.reply_verdict(
        after_screen.get("trade_reply", "Unknown"))
    if not verdict.get("accepted"):
        raise _Fail(
            "verification",
            f"the game refused the offer ({verdict['reply']}): "
            f"{verdict['reason']}",
            evidence={"trade_reply": verdict["reply"],
                      "reason": verdict["reason"]})
    dump_after = _trade_depot_state(client, timeout=timeout)
    depot_after = _trade_depot_of(dump_after)
    after_items = list(depot_after.get("items") or [])
    try:
        effect = trade_caravan.effect_verdict(
            before_items, after_items, sell_exact, buy_exact)
    except (TypeError, ValueError) as exc:
        raise _Fail("verification",
                    "the post-trade depot read-back is malformed: "
                    f"{exc}") from exc
    if not effect.get("ok"):
        raise _Fail("verification", str(effect.get("reason")),
                    evidence={"trade_reply": verdict["reply"],
                              "effect": effect})
    return ActionResult(
        ok=True, action="trade_confirm",
        before={"reply": screen.get("trade_reply"),
                "depot_items": len(before_items)},
        after={"reply": verdict["reply"],
               "depot_items": len(after_items),
               "sold": effect["sold"], "bought": effect["bought"],
               "mismatches": effect["mismatches"]},
        reason=(f"trade accepted by the game ({verdict['reply']}); "
                f"the depot read-back shows ownership moved for "
                f"{len(effect['sold'])} sold and "
                f"{len(effect['bought'])} bought item(s)"),
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"sell": sell_specs, "buy": buy_specs,
                "reply": verdict["reply"],
                "trade_reply": verdict["reply"],
                "effect": effect})


#: Noble positions ``appoint_noble`` can seat. The names are
#: ui.appoint_noble's own keys (the nobles screen's rows, found by
#: position code, never by index).
APPOINTABLE_NOBLES: frozenset[str] = frozenset({
    "expedition_leader", "militia_commander", "sheriff", "hammerer",
    "manager", "chief_medical_dwarf", "broker", "bookkeeper",
})


def appoint_noble(client: DFHackClient, noble: str, unit: Any,
                  display: Optional[str] = None,
                  timeout: float = 30.0) -> ActionResult:
    """Seat a citizen in a noble position through the nobles screen.

    ``noble`` is a position name from :data:`APPOINTABLE_NOBLES`
    (``manager``, ``broker``, ``bookkeeper``, ...). ``unit`` is the
    citizen's unit id (the typed ``unit_<n>`` form is coerced by the
    route). ``display`` is the X display the game window lives on;
    when it is omitted the ``DF_AGENT_DISPLAY`` environment variable
    is used. There is no fallback display: an action that guessed
    ``:99`` would send keystrokes to whatever window is there.

    The mechanism is ``ui.appoint_noble``: the nobles screen is
    opened with keys, the position row is found by its code, and the
    chooser is navigated closed-loop until the target unit is
    selected (verified live 2026-11-26 and 2026-12-04; the Lua-write
    path does NOT register). This action adds the catalog route and
    maps every refusal to a named failure; it does not re-open the
    screen or retry.

    Verification: ``ui.appoint_noble``'s own read-back of the
    nobles screen (the seat's holder is the target unit; on a
    replace, the old holder is out). A failed appointment is a
    failure here too — the action never reports ok on a key feed
    alone. A refusal before the screen opens sends no keys.
    """
    if not isinstance(noble, str) or not noble:
        raise _Fail("precondition", "noble must be a position name")
    if noble not in APPOINTABLE_NOBLES:
        raise _Fail(
            "precondition",
            f"unknown noble position {noble!r} "
            f"(choose from {sorted(APPOINTABLE_NOBLES)})")
    # No int() coercion: int(15196.9) silently seats unit 15196,
    # and int(-1) names nobody. An int, or a digit string (the
    # route's typed-id form already coerced), nothing else.
    if isinstance(unit, bool):
        raise _Fail("precondition", f"bad unit {unit!r}")
    if isinstance(unit, int):
        unit_id = unit
    elif isinstance(unit, str) and unit.strip().isdigit():
        unit_id = int(unit.strip())
    else:
        raise _Fail("precondition", f"bad unit {unit!r}")
    if unit_id < 0:
        raise _Fail("precondition", f"bad unit {unit!r}")
    disp = display if display is not None \
        else os.environ.get("DF_AGENT_DISPLAY")
    if not isinstance(disp, str) or not disp:
        raise _Fail(
            "precondition",
            "no display configured: pass display or set "
            "DF_AGENT_DISPLAY (the nobles screen needs the game "
            "window; no UI action falls back to :99)")
    started = time.monotonic()
    # Imported here: ui imports this module for _run_helper/nobles,
    # so a module-level import would be circular.
    from . import ui as ui_mod
    try:
        out = ui_mod.appoint_noble(client, noble, unit_id, disp,
                                   timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - a UI run is a result
        raise _Fail("transport",
                    f"the nobles screen run failed: {exc}") from exc
    if not isinstance(out, dict):
        raise _Fail("transport",
                    f"the nobles screen returned no result ({out!r})")
    reason = str(out.get("reason") or "the appointment failed")
    if not out.get("ok"):
        raise _Fail("verification", reason)
    appointed = out.get("appointed")
    return ActionResult(
        ok=True, action="appoint_noble",
        before={"noble": noble, "unit": unit_id, "display": disp},
        after={"appointed": appointed},
        reason=reason,
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"noble": noble, "unit": unit_id, "display": disp})


def _display_or_fail(display: Optional[str], screen: str) -> str:
    disp = display if display is not None \
        else os.environ.get("DF_AGENT_DISPLAY")
    if not isinstance(disp, str) or not disp:
        raise _Fail(
            "precondition",
            f"no display configured: pass display or set "
            f"DF_AGENT_DISPLAY (the {screen} needs the game "
            f"window; no UI action falls back to :99)")
    return disp


def activate_justice(client: DFHackClient,
                     display: Optional[str] = None,
                     timeout: float = 30.0) -> ActionResult:
    """Activate the justice system (status-screen open).

    justice_active flips when the z status screen opens with a
    sheriff or captain of the guard seated — appointment alone
    never flips it (live 2026-12-14, proof/r2-16-remainder4),
    which is why harness forts sat with justice inactive and
    mandate violations produced no crime. Already active is a
    no-op success; no officer seated is a named refusal.
    """
    disp = _display_or_fail(display, "status screen")
    started = time.monotonic()
    from . import ui as ui_mod
    try:
        out = ui_mod.activate_justice(client, disp, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - a UI run is a result
        raise _Fail("transport",
                    f"the status screen run failed: {exc}") from exc
    if not isinstance(out, dict):
        raise _Fail("transport",
                    f"the status screen returned no result ({out!r})")
    reason = str(out.get("reason") or "justice activation failed")
    if not out.get("ok"):
        raise _Fail("verification", reason)
    return ActionResult(
        ok=True, action="activate_justice",
        before={"display": disp},
        after={"justice_active": out.get("justice_active")},
        reason=reason,
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"display": disp})


def interrogate(client: DFHackClient, unit: Any,
                display: Optional[str] = None,
                timeout: float = 30.0) -> ActionResult:
    """Order an interrogation of a unit via the justice screen.

    Needs an open case and (on the proven route) a captain of
    the guard, who carries out the InterrogateSubject job on
    game time. The order's acceptance is verified on the
    screen; the outcome is read afterwards from the justice
    section / counterintelligence screen, never claimed here.
    Interrogating an innocent dwarf has no negative effect
    besides lost work time (wiki); conviction stays a player
    decision — this action never convicts.
    """
    if isinstance(unit, bool):
        raise _Fail("precondition", f"bad unit {unit!r}")
    if isinstance(unit, int):
        unit_id = unit
    elif isinstance(unit, str) and unit.strip().isdigit():
        unit_id = int(unit.strip())
    else:
        raise _Fail("precondition", f"bad unit {unit!r}")
    if unit_id < 0:
        raise _Fail("precondition", f"bad unit {unit!r}")
    disp = _display_or_fail(display, "justice screen")
    started = time.monotonic()
    from . import ui as ui_mod
    try:
        out = ui_mod.interrogate(client, unit_id, disp,
                                 timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - a UI run is a result
        raise _Fail("transport",
                    f"the justice screen run failed: {exc}") from exc
    if not isinstance(out, dict):
        raise _Fail("transport",
                    f"the justice screen returned no result ({out!r})")
    reason = str(out.get("reason") or "the interrogation failed")
    if not out.get("ok"):
        raise _Fail("verification", reason)
    return ActionResult(
        ok=True, action="interrogate",
        before={"unit": unit_id, "display": disp},
        after={"target": out.get("target"),
               "cases": out.get("cases")},
        reason=reason,
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"unit": unit_id, "display": disp})


#: Every df.unit_labor name (the farming labor is PLANT,
#: not FARMING/FARMER). Generated from the grounded source,
#: tests/fixtures/runtime-enums-0.47.05-r8.json
#: (unit_labors, 83 names probed live on DF 0.47.05 +
#: DFHack 0.47.05-r8, verified 2026-12-04) — never
#: hand-edit this set: regenerate it from the fixture
#: and keep test_actions.TestLabor
#: .test_unit_labors_matches_runtime_fixture green.
#: The brief for this guard said 84; the fixture
#: carries 83 — the fixture is the authority.
UNIT_LABORS: frozenset[str] = frozenset({
    "ALCHEMIST",
    "ANIMALCARE",
    "ANIMALTRAIN",
    "ARCHITECT",
    "BEEKEEPING",
    "BONE_CARVE",
    "BONE_SETTING",
    "BOOKBINDING",
    "BOWYER",
    "BREWER",
    "BUILD_CONSTRUCTION",
    "BUILD_ROAD",
    "BURN_WOOD",
    "BUTCHER",
    "CARPENTER",
    "CLEAN",
    "CLEAN_FISH",
    "CLOTHESMAKER",
    "COOK",
    "CUTWOOD",
    "CUT_GEM",
    "DETAIL",
    "DIAGNOSE",
    "DISSECT_FISH",
    "DISSECT_VERMIN",
    "DRESSING_WOUNDS",
    "DYER",
    "ENCRUST_GEM",
    "EXTRACT_STRAND",
    "FEED_WATER_CIVILIANS",
    "FISH",
    "FORGE_ARMOR",
    "FORGE_FURNITURE",
    "FORGE_WEAPON",
    "GELD",
    "GLASSMAKER",
    "GLAZING",
    "HANDLE_VEHICLES",
    "HAUL_ANIMALS",
    "HAUL_BODY",
    "HAUL_FOOD",
    "HAUL_FURNITURE",
    "HAUL_ITEM",
    "HAUL_REFUSE",
    "HAUL_STONE",
    "HAUL_TRADE",
    "HAUL_WATER",
    "HAUL_WOOD",
    "HERBALIST",
    "HUNT",
    "LEATHER",
    "LYE_MAKING",
    "MAKE_CHEESE",
    "MASON",
    "MECHANIC",
    "METAL_CRAFT",
    "MILK",
    "MILLER",
    "MINE",
    "OPERATE_PUMP",
    "PAPERMAKING",
    "PLANT",
    "POTASH_MAKING",
    "POTTERY",
    "PRESSING",
    "PROCESS_PLANT",
    "PULL_LEVER",
    "RECOVER_WOUNDED",
    "REMOVE_CONSTRUCTION",
    "SHEARER",
    "SIEGECRAFT",
    "SIEGEOPERATE",
    "SMELT",
    "SOAP_MAKER",
    "SPINNER",
    "STONE_CRAFT",
    "SURGERY",
    "SUTURING",
    "TANNER",
    "TRAPPER",
    "WAX_WORKING",
    "WEAVER",
    "WOOD_CRAFT",
})

#: Tokens the model keeps guessing that are NOT df.unit_labor
#: names, and the legal labor each one means. Grounded in the
#: catalog (labor_toggle params) and in live failures: FARMING /
#: FARMER failed with "unknown labor" in the affordance A/B arms,
#: PLANT_GATHERER failed the same way until 2026-11-26, and the
#: planner notes the labor token is MINE, not MINER. The alias
#: wins over difflib below: difflib alone suggests PAPERMAKING
#: for FARMING and SHEARER for FARMER, which would mislead.
_LABOR_ALIASES: dict[str, str] = {
    "FARMING": "PLANT",
    "FARMER": "PLANT",
    "PLANT_GATHERER": "HERBALIST",
    "MINER": "MINE",
}


#: Sample of legal labors named in the guard's reason when no
#: closer suggestion exists, so the model can always
#: self-correct from the error text.
_LABOR_SAMPLE = ("Valid labors include MINE, CARPENTER, BREWER, "
                 "PLANT, HERBALIST.")


def _labor_suggestions(labor: str) -> list[str]:
    """Closest legal labors for an unknown token, best first.

    A case-insensitive exact match (``plant`` -> ``PLANT``) or a
    known alias (``FARMING`` -> ``PLANT``) wins outright; only
    when neither fires does difflib offer edit-distance
    neighbours. At most 3, all members of :data:`UNIT_LABORS`.
    """
    upper = labor.upper()
    if upper in UNIT_LABORS and upper != labor:
        return [upper]
    if upper in _LABOR_ALIASES:
        return [_LABOR_ALIASES[upper]]
    return difflib.get_close_matches(
        labor, sorted(UNIT_LABORS), n=3, cutoff=0.6)


def _validate_labor_token(labor: Any) -> None:
    """Fail fast on a labor token that is not a df.unit_labor name.

    Raises :class:`_Fail` (precondition) naming the token and the
    closest legal values, BEFORE any read or Lua call — an unknown
    token used to reach act_labor.lua and die there as
    ``(lua command):426: unknown labor: ...``. A non-string token
    is a precondition too, never a TypeError out of act().
    """
    if not isinstance(labor, str):
        raise _Fail("precondition",
                    f"labor must be a string naming a df.unit_labor, "
                    f"got {type(labor).__name__}: {labor!r:.80} — "
                    + _LABOR_SAMPLE)
    if labor in UNIT_LABORS:
        return
    suggestions = _labor_suggestions(labor)
    reason = (f"unknown labor {labor!r:.80}: not a df.unit_labor name")
    if suggestions:
        reason += f" — did you mean {', '.join(suggestions)}?"
    else:
        reason += " — " + _LABOR_SAMPLE
    raise _Fail("precondition", reason)


def labor_toggle(client: DFHackClient, unit: str | int, labor: str,
                 on: bool, timeout: float = 30.0) -> ActionResult:
    """Enable/disable a labor on one citizen, by name or unit id.

    An insane citizen is refused here, before any Lua call: the
    snapshot lists him (LP-21 — the citizen list is
    sanity-ignoring, so the survival rules can see him) but the
    helper can only match sane citizens, so without this gate
    the pre-check passes and the helper fails with the
    misleading 'no such citizen'. The refusal names the mood —
    the snapshot's mood_name already says why he is unusable.
    """
    started = time.monotonic()
    # Labor-token guard: an unknown token fails here, before the
    # units read and before any Lua call, with a named reason
    # (the token + the closest legal values) instead of dying
    # inside act_labor.lua as "unknown labor: ...".
    _validate_labor_token(labor)
    if isinstance(unit, str) and not unit:
        raise _Fail("precondition", "empty unit name")
    params: dict[str, Any] = {"unit_id": -1, "name": "", "labor": labor,
                              "on": on}
    if isinstance(unit, int):
        params["unit_id"] = unit
    else:
        params["name"] = unit
    before = _read_section(client, "units", timeout=timeout)
    target_before = _find_citizen(before, unit)
    if target_before is None:
        raise _Fail("precondition", f"no citizen matching {unit!r}")
    insane = _insane_mood_name(target_before)
    if insane is not None:
        name = target_before.get("name") or repr(unit)
        raise _Fail("precondition",
                    f"{name} is {insane} - insane dwarves cannot "
                    f"take labors")
    out = _helper_or_fail(client, "act_labor.lua", params, timeout=timeout)
    after = _read_section(client, "units", timeout=timeout)
    target_after = _find_citizen(after, out["id"])
    took_ms = round((time.monotonic() - started) * 1000)
    base = {"unit": unit, "unit_id": out["id"], "name": out.get("name"),
            "labor": labor, "on": on}
    if target_after is None:
        raise _Fail("verification",
                    f"citizen #{out['id']} vanished on re-read")
    has_labor = labor in (target_after.get("labors") or [])
    if has_labor != on:
        return ActionResult(
            ok=False, action="labor_toggle",
            before={"labors": target_before.get("labors")},
            after={"labors": target_after.get("labors")},
            reason=(f"labor {labor} on {out.get('name')} not verified: "
                    f"wanted {'on' if on else 'off'}, observed "
                    f"{'on' if has_labor else 'off'}"),
            error_kind="verification", took_ms=took_ms, detail=base)
    return ActionResult(
        ok=True, action="labor_toggle",
        before={"labors": target_before.get("labors")},
        after={"labors": target_after.get("labors")},
        reason=(f"labor {labor} {'enabled' if on else 'disabled'} on "
                f"{out.get('name')}"),
        took_ms=took_ms, detail=base)


def _find_citizen(units_section: dict[str, Any],
                  unit: str | int) -> Optional[dict[str, Any]]:
    """Find a citizen in a units section by id or by exact name."""
    for c in units_section.get("citizens") or []:
        if isinstance(unit, int) and c.get("id") == unit:
            return c
        if isinstance(unit, str) and c.get("name") == unit:
            return c
    return None


def _year_tick(client: DFHackClient, timeout: float = 30.0
               ) -> int | None:
    """Current game tick (status.year_tick), or None when the tick
    cannot be read. A failed tick read is NOT a transport failure
    for the caller: the tick is only the wait bound's clock, so a
    missing tick degrades the wait to its wall backstop instead of
    killing it."""
    try:
        status = _read_section(client, "status", timeout=timeout)
    except (_Fail, TransportError):
        return None
    tick = status.get("year_tick")
    if isinstance(tick, int) and not isinstance(tick, bool):
        return tick
    return None


#: df.mood_type names for the insane moods (planner LP-21):
#: 5 Melancholy, 6 Raving, 7 Berserk. An insane dwarf will not
#: construct (VG-14), so a sole labor holder in one of these
#: moods is no holder at all for the fail-fast below. The dict
#: is the canonical moods.INSANE_MOOD_ID_TO_NAME (aliased here
#: so the existing names keep working); _INSANE_MOODS is its
#: keys and _insane_mood_name is the reader labor_toggle's
#: fail-fast uses so the refusal can say which insanity it is.
#: moods.is_insane is the same rule (mood id or mood_name) in
#: boolean form.
_INSANE_MOOD_ID_TO_NAME = INSANE_MOOD_ID_TO_NAME
_INSANE_MOODS = tuple(_INSANE_MOOD_ID_TO_NAME)
_INSANE_MOOD_NAMES = INSANE_MOOD_NAMES


#: The canonical moods.insane_mood_name (lp21-shared-helper),
#: aliased under this module's old name so labor_toggle's
#: fail-fast and the tests keep reading it. A missing or
#: malformed mood (bool, non-int id, non-str name) reads as
#: sane — fail open, the same convention as
#: _construction_labor_holders — and never raises: this reads
#: untrusted Lua JSON.
_insane_mood_name = insane_mood_name


def _construction_labor_holders(
        client: DFHackClient, kind: str, timeout: float = 30.0
        ) -> tuple[tuple[str, ...] | None, list[str] | None]:
    """(own labors, sane holder names) for a workshop kind.

    The first element is None when the kind has no live-grounded
    own-construction-labor mapping (WORKSHOP_CONSTRUCTION_LABORS):
    fail open, old behaviour. The second element is None when the
    pool is unknown (the units read failed) — fail open too, never
    refuse a build on a read that never happened. Otherwise it is
    the sane citizens holding one of those labors: the only dwarves
    who can ever claim the workshop's ConstructBuilding job. A
    holder whose mood field is missing reads as sane (fail open);
    a holder in an insane mood (VG-14) does not count.
    """
    labors = WORKSHOP_CONSTRUCTION_LABORS.get(kind)
    if not labors:
        return None, None
    try:
        units = _read_section(client, "units", timeout=timeout)
    except (_Fail, TransportError):
        return labors, None
    holders: list[str] = []
    for c in units.get("citizens") or []:
        if not isinstance(c, dict):
            continue
        if not any(lab in (c.get("labors") or [])
                   for lab in labors):
            continue
        mood = c.get("mood")
        if (isinstance(mood, int) and not isinstance(mood, bool)
                and mood in _INSANE_MOODS):
            continue
        holders.append(c.get("name") or f"#{c.get('id')}")
    return labors, holders


def _fail_fast_no_construction_labor(
        client: DFHackClient, kind: str, timeout: float = 30.0
        ) -> None:
    """Refuse a build whose construction job can never be claimed.

    Raises _Fail("precondition") when the kind has a live-grounded
    own-construction-labor mapping and no sane citizen holds any of
    those labors. Unmapped kinds and unknown pools fail open (the
    build proceeds as before).
    """
    labors, holders = _construction_labor_holders(client, kind,
                                                  timeout=timeout)
    if labors is None or holders is None or holders:
        return
    names = " / ".join(labors)
    raise _Fail(
        "precondition",
        f"no citizen holds {names} — a {kind} workshop's "
        f"construction job can only be claimed by a dwarf with "
        f"one of those labors; enable {labors[0]} on a dwarf "
        f"first (labor_toggle) and retry")


def _expired_text(done: dict[str, Any], tick_budget: float,
                  wall_backstop: float) -> str:
    """Truthful bound text for a timed-out construction wait."""
    elapsed = done.get("ticks_elapsed")
    ticks = (f" (game advanced {elapsed} ticks)"
             if isinstance(elapsed, int)
             and not isinstance(elapsed, bool)
             else " (game tick unreadable)")
    if done.get("expired") == "ticks":
        return f"within {tick_budget:.0f} game ticks{ticks}"
    return f"within the {wall_backstop:.0f}s wall backstop{ticks}"


def _wait_construction_ticks(
        client: DFHackClient, building_id: int,
        tick_budget: float, wall_backstop: float,
        timeout: float = 30.0) -> dict[str, Any]:
    """Wait for a building's ConstructBuilding job to clear, bounded
    by GAME TICKS.

    The bound is the game's actual build pace: the wait ends when
    the clock has advanced ``tick_budget`` ticks from entry, or
    when ``wall_backstop`` wall seconds have passed (a dead-game
    guard), whichever comes first — or as soon as the job clears.
    Returns the same shapes as :func:`_wait_construction`
    (``{"building": ...}`` / ``{"cancelled": True}``), or
    ``{"expired": "ticks" | "wall", "ticks_elapsed": int | None}``
    when a bound fired. When the tick cannot be read at all the
    wait degrades to the wall backstop (see :func:`_year_tick`).

    The tick is checked inside the predicate (once per burst, while
    paused), so the wait notices the budget the moment the game
    crosses it instead of running a whole extra wall slice past it.
    """
    start_tick = _year_tick(client, timeout)

    def _done() -> Any:
        cur = _read_section(client, "buildings", timeout=timeout)
        b = next((x for x in cur.get("list") or []
                  if x.get("id") == building_id), None)
        if b is None:
            return {"cancelled": True}
        jobs = _read_section(client, "jobs", timeout=timeout)
        mine = [j for j in jobs.get("list") or []
                if j.get("type") == "ConstructBuilding"
                and j.get("pos") == b.get("center")]
        if not mine:
            return {"building": b}
        if start_tick is not None:
            now = _year_tick(client, timeout)
            if now is not None and now - start_tick >= tick_budget:
                return {"expired": "ticks",
                        "ticks_elapsed": now - start_tick}
        return None

    # tick_budget=None: this wait owns its tick bound (the
    # predicate expires at tick_budget game ticks); the derived
    # cadence budget must not cap a workshop build at 3000 ticks.
    done = _wait_for_paused(client, _done, wall_backstop,
                            tick_budget=None)
    if done is not None:
        return done
    elapsed = None
    if start_tick is not None:
        now = _year_tick(client, timeout)
        if now is not None:
            elapsed = now - start_tick
    return {"expired": "wall", "ticks_elapsed": elapsed}


def _wait_construction(client: DFHackClient, building_id: int,
                       build_timeout: float,
                       timeout: float = 30.0) -> dict[str, Any] | None:
    """Wait for a building's ConstructBuilding job to clear.

    Burst pattern: the game ticks in short unpaused bursts and every
    read happens while paused (see _wait_for_paused).

    Returns ``{"building": <buildings entry>}`` when the building stands
    with no construction job left, ``{"cancelled": True}`` when the
    building vanished (game cancelled it), or None on timeout.
    """
    def _done() -> Any:
        cur = _read_section(client, "buildings", timeout=timeout)
        b = next((x for x in cur.get("list") or []
                  if x.get("id") == building_id), None)
        if b is None:
            return {"cancelled": True}
        jobs = _read_section(client, "jobs", timeout=timeout)
        mine = [j for j in jobs.get("list") or []
                if j.get("type") == "ConstructBuilding"
                and j.get("pos") == b.get("center")]
        if not mine:
            return {"building": b}
        return None

    return _wait_for_paused(client, _done, build_timeout)


def _cancel_reason(client: DFHackClient, timeout: float = 30.0) -> str:
    """Newest matching cancellation announcement, if any."""
    try:
        reps = _read_section(client, "reports", timeout=timeout)
        texts = [a.get("text", "")
                 for a in reps.get("announcements") or []]
        cancel = next((t for t in reversed(texts)
                       if "cancels" in t or "unable to complete" in t),
                      None)
        return f": {cancel!r}" if cancel else ""
    except _Fail:
        return ""


def _resolve_job_items(spec: dict[str, Any], stocks: dict[str, Any],
                       count: int, already_queued: int
                       ) -> list[dict[str, Any]] | None:
    """job_items for a queue_job call: the spec's fixed list, or —
    for a spec with ``job_items_alternatives`` (make_craft) — the
    first alternative whose stock covers ``count`` copies plus the
    copies already queued. The preference order is the spec's
    (stone first, else wood), the same order as
    materials.JOB_MATERIAL_ALTERNATIVES. An alternative whose stock
    key is unknown never covers. When nothing covers — reachable
    only when the covering stock key is unknown, since the
    fail-fast already refused a real shortage — the first
    alternative is the honest attempt (the fail-fast passed on
    unknown, so queueing with the primary material is the best
    effort, never an invented shortage)."""
    fixed = spec.get("job_items")
    if fixed is not None:
        return fixed
    alternatives = spec.get("job_items_alternatives")
    if not alternatives:
        return None
    from . import materials as _materials
    for alt in alternatives:
        have = _materials.stock_count(stocks, alt["stock"])
        need = int(alt["per_job"]) * (max(1, count)
                                      + max(0, already_queued))
        if have is not None and have >= need:
            return alt["items"]
    return alternatives[0]["items"]


def _resolve_job_material(client: DFHackClient, stocks: dict[str, Any],
                          item_type: str, timeout: float = 30.0
                          ) -> tuple[int, int]:
    """(mat_type, mat_index) for the most-stocked material of one
    stocks item type (e.g. "CLOTH").

    A garment job carrying a job_item with mat_type/mat_index -1
    ("any material") crashes the game: dfhack.job.getName segfaults
    on it, and the game's own viewscreen segfaults on it shortly
    after unpausing (proof/live-df-crash-cluster/PROOF.md sections
    4k, 4n). The queue path therefore resolves a specific material
    before calling act_job. The token is the by_material entry of
    that type with the most units (the fort's main cloth); the
    (type, index) pair comes from the live game via
    resolve_material.lua (dfhack.matinfo.find), never a fixture —
    material indices vary by world. A failure is a precondition:
    queueing with mat -1 would crash the game, so the action
    refuses instead of falling back to it.
    """
    best = None
    for entry in stocks.get("by_material") or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("type") != item_type:
            continue
        units = entry.get("units")
        if not isinstance(units, int) or isinstance(units, bool):
            continue
        if units <= 0:
            continue
        if best is None or units > best.get("units", 0):
            best = entry
    if best is None:
        raise _Fail("precondition",
                    f"cannot resolve a {item_type} material: "
                    "no stocked material of that type")
    token = best.get("material")
    if not isinstance(token, str) or not token:
        raise _Fail("precondition",
                    f"cannot resolve a {item_type} material: "
                    "stocked entry has no material token")
    out = _helper_or_fail(client, "resolve_material.lua",
                          {"token": token}, timeout=timeout)
    mat_type = out.get("mat_type")
    mat_index = out.get("mat_index")
    if (not isinstance(mat_type, int) or isinstance(mat_type, bool)
            or not isinstance(mat_index, int)
            or isinstance(mat_index, bool)):
        raise _Fail("precondition",
                    f"cannot resolve material {token!r}: "
                    "helper returned no (mat_type, mat_index)")
    return mat_type, mat_index


def queue_job(client: DFHackClient, building_id: int, job: str,
              count: int = 1, timeout: float = 30.0,
              do_now: bool = False) -> ActionResult:
    """Queue ``count`` copies of a job on a building.

    ``job`` is a :data:`JOB_SPECS` name (``brew``, ``cook``,
    ``make_bed``, ...). Verification: the returned job ids appear in
    the world jobs list. The job being *worked* is not part of this
    action — the planner watches job_completed events for that.
    ``do_now`` sets ``job.flags.do_now`` (lever.rb: a pull at high
    priority); it is False for ordinary workshop jobs.
    """
    started = time.monotonic()
    spec = JOB_SPECS.get(job)
    if spec is None:
        raise _Fail("precondition",
                    f"unknown job {job!r} (choose from "
                    f"{', '.join(sorted(JOB_SPECS))})")
    if count < 1:
        raise _Fail("precondition", f"count must be >= 1, got {count}")
    order_only = spec.get("manager_order_only")
    if order_only is not None:
        # cook/smelt_ore/make_weapon are manager-order routes, not
        # direct jobs (live-disproved / unproven direct shapes —
        # see the spec comments). Refuse here, at the action layer,
        # not only in the catalog: a direct MakeWeapon job would
        # carry item_type/item_subtype -1, the exact shape whose
        # name render reads raws.itemdefs.weapons[-1] and aborts
        # (the garment crash, 2026-12-08), and a direct cook/smelt
        # silently produces nothing. The spec stays so the job
        # name keeps resolving for materials/diagnose/postcondition.
        raise _Fail(
            "precondition",
            f"{job} is not a direct queue_job job: create a "
            f"manager order instead (manager_order_create with "
            f"job_type {order_only!r})")
    before = _read_section(client, "buildings", timeout=timeout)
    target = next((b for b in before.get("list") or []
                   if b.get("id") == building_id), None)
    if target is None:
        raise _Fail("precondition", f"no building #{building_id}")
    # Material fail-fast (general material awareness, 2026-11-27):
    # a job whose materials are short is never queued — it would sit
    # unworked (or be cancelled) while the model thinks the work is
    # underway. The failure names the exact gathering fix. A failed
    # stocks read is a transport failure, never a false shortage.
    from . import materials as _materials
    stocks = _read_section(client, "stocks", timeout=timeout)
    # Already-queued copies hold the same stock (run #12: 4 brews
    # queued against 2 empty barrels — each queue passed because
    # the check only ever saw the fresh stock). Read the jobs list
    # first and count them, so the fail-fast names the real limit.
    # This read also supplies the before job count for the result:
    # the old code took it from the buildings section, comparing
    # buildings to jobs under one label.
    jobs_before = _read_section(client, "jobs", timeout=timeout)
    units_before = _read_section(client, "units", timeout=timeout)
    # Already-held copies hold the same materials: queued in the
    # world job list OR in progress on a citizen (2026-12-05: 6
    # brews queued against 6 stacks with 6 already in progress).
    # A claimed job stays in the world job list until it starts,
    # so the plain sum of the two counts double-counts it — the
    # deduped held_count (one per job id) is the number every
    # brew-availability check uses.
    already_queued = _materials.held_count(
        jobs_before, units_before, spec["job_type"],
        spec["reaction_name"])
    shortages = _materials.check_job(
        job, stocks, count=count,
        buildings=before, already_queued=already_queued)
    if shortages:
        detail = "; ".join(_materials.format_shortage(s)
                           for s in shortages)
        raise _Fail("precondition",
                    f"cannot queue {job} x{count} on building "
                    f"#{building_id}: material shortage — {detail}")
    job_items = _resolve_job_items(
        spec, stocks, count, already_queued)
    # Garment jobs (make_shoes et al.) must not carry a CLOTH item
    # with mat -1/-1: the game segfaults rendering such a job
    # (getName AND the viewscreen — PROOF.md sections 4k, 4n).
    # Resolve a specific cloth material from the stocks just read
    # (the same stocks the fail-fast used). The items list is
    # COPIED: _resolve_job_items returns the spec's fixed list
    # object for a fixed spec, and mutating it would poison every
    # later queue of that job.
    resolve_token = spec.get("resolve_material_token")
    if resolve_token is not None:
        # Token-specific material (make_potash_from_ash: the
        # BAR must be ASH, never any bar): resolve the token
        # live and stamp it on every job_item.
        out_tok = _helper_or_fail(
            client, "resolve_material.lua",
            {"token": resolve_token}, timeout=timeout)
        mt, mi = out_tok.get("mat_type"), out_tok.get("mat_index")
        if (not isinstance(mt, int) or isinstance(mt, bool)
                or not isinstance(mi, int)
                or isinstance(mi, bool)):
            raise _Fail(
                "precondition",
                f"cannot resolve material {resolve_token!r} "
                f"for {job}: helper returned no "
                f"(mat_type, mat_index)")
        if job_items is None:
            raise _Fail("precondition",
                        f"cannot queue {job} x{count} on "
                        f"building #{building_id}: spec "
                        f"resolves a material token but "
                        f"carries no job_items")
        job_items = [dict(it, mat_type=mt, mat_index=mi)
                     for it in job_items]
    # Per-item material tokens (make_lye: ASH bar + any
    # bucket): resolve each
    # job_item's own token live and stamp only that item.
    # The resolve_token key is stripped before act_job — it
    # is harness metadata, not a job_item field.
    if job_items and any(isinstance(it, dict)
                         and it.get("resolve_token")
                         for it in job_items):
        stamped = []
        for it in job_items:
            it = dict(it)
            token = it.pop("resolve_token", None)
            if token is not None:
                out_tok = _helper_or_fail(
                    client, "resolve_material.lua",
                    {"token": token}, timeout=timeout)
                mt, mi = (out_tok.get("mat_type"),
                          out_tok.get("mat_index"))
                if (not isinstance(mt, int)
                        or isinstance(mt, bool)
                        or not isinstance(mi, int)
                        or isinstance(mi, bool)):
                    raise _Fail(
                        "precondition",
                        f"cannot resolve material {token!r} "
                        f"for {job}: helper returned no "
                        f"(mat_type, mat_index)")
                it["mat_type"], it["mat_index"] = mt, mi
            stamped.append(it)
        job_items = stamped
    resolve_type = spec.get("resolve_material")
    if resolve_type is not None:
        mat_type, mat_index = _resolve_job_material(
            client, stocks, resolve_type, timeout=timeout)
        job_items = ([dict(it) for it in job_items]
                     if job_items is not None else None)
        if job_items is None:
            raise _Fail("precondition",
                        f"cannot queue {job} x{count} on building "
                        f"#{building_id}: spec resolves a material "
                        "but carries no job_items")
        resolved = False
        for item in job_items:
            if item.get("item_type") == resolve_type:
                item["mat_type"] = mat_type
                item["mat_index"] = mat_index
                resolved = True
        if not resolved:
            raise _Fail("precondition",
                        f"cannot queue {job} x{count} on building "
                        f"#{building_id}: spec resolves a material "
                        f"but carries no {resolve_type} item")
    out = _helper_or_fail(client, "act_job.lua",
                          {"building_id": building_id,
                           "job_type": spec["job_type"],
                           "reaction_name": spec["reaction_name"],
                           "count": count,
                           "do_now": do_now,
                           # The product a plain Make* job makes
                           # (garment jobs): DF renders the job
                           # name from raws.itemdefs.<type>[
                           # job.item_subtype] and reads index -1
                           # when the field is unset, then aborts
                           # (2026-12-08). act_job.lua resolves the
                           # subtype NAME to this world's index.
                           "product_item_type":
                               (spec.get("product_item") or {}).get(
                                   "item_type"),
                           "product_subtype":
                               (spec.get("product_item") or {}).get(
                                   "subtype"),
                           # Plain jobs that consume a material
                           # (make_slab: 1 stone) carry their
                           # job_items here; without them the game
                           # runs the bare job's timer and it
                           # vanishes producing nothing. A spec
                           # with job_items_alternatives (make_craft:
                           # stone or wood) resolves the material
                           # at queue time from the stocks just
                           # read — the same stocks the fail-fast
                           # used, so the choice and the gate agree.
                           "job_items": job_items},
                          timeout=timeout)
    after = _read_section(client, "jobs", timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    listed = {j.get("id") for j in after.get("list") or []}
    # The workshop kind (subtype, e.g. "Carpenters"/"Still" — the
    # buildings list carries it; "Workshop" alone says nothing).
    # The diary feed groups queued jobs by workshop, so the kind
    # rides in the result detail where the driver can read it.
    kind = (target.get("subtype") or target.get("type")
            or "workshop")
    base = {"building_id": building_id, "job": job, "count": count,
            "job_ids": out.get("job_ids"),
            "reaction_name": spec["reaction_name"],
            "building_kind": kind}
    # A job id < 0 is corrupt, not a real job: it means the job was
    # never linked into the world job list (2026-11-27: linkIntoWorld
    # with one arg is a no-op, so every queued job came back -1 and
    # the game crashed a few ticks later processing it). The id being
    # present in the re-read list is NOT enough — a -1 can appear
    # there via the building's list. Reject it loudly instead of
    # reporting ok and letting the game die.
    ids = out.get("job_ids") or []
    bad = [jid for jid in ids
           if not isinstance(jid, int) or jid < 0]
    if bad:
        return ActionResult(
            ok=False, action="queue_job",
            before={"job_count": jobs_before.get("count")},
            after={"job_count": after.get("count")},
            reason=(f"queued {job} x{count} on building #{building_id} "
                    f"but the game returned invalid job ids {bad} — "
                    f"a job id < 0 means it was never linked into "
                    f"the world job list"),
            error_kind="verification", took_ms=took_ms, detail=base)
    missing = [jid for jid in ids
               if jid not in listed]
    if missing:
        return ActionResult(
            ok=False, action="queue_job",
            before={"job_count": jobs_before.get("count")},
            after={"job_count": after.get("count")},
            reason=(f"queued {job} x{count} on building #{building_id} "
                    f"but job ids {missing} not found in the world job "
                    f"list on re-read"),
            error_kind="verification", took_ms=took_ms, detail=base)
    return ActionResult(
        ok=True, action="queue_job",
        before={"job_count": jobs_before.get("count")},
        after={"job_count": after.get("count")},
        reason=(f"queued {job} x{count} on building #{building_id} "
                f"(jobs {out.get('job_ids')})"),
        took_ms=took_ms, detail=base)


def _tick_start_job_ids(state: Any) -> Optional[frozenset]:
    """The job ids in a tick-start observe state, or None when
    the state carries no usable jobs list. The evidence for the
    stale-suspend reclassification (live S2 decisions 3174/3202/
    3204/3205): a suspend whose job id is in this set existed
    when the tick began, so a fresh read that cannot find it
    means the job finished or was cancelled since — its purpose
    is already achieved. A missing / malformed jobs section
    degrades to None (no evidence), never to an empty set: an
    empty set would read as "no job ever existed" and fail a
    suspend the tick-start collect simply never recorded. Only
    int ids count; a bool / string / missing id is skipped, so
    one malformed entry never poisons the whole set."""
    if not isinstance(state, dict):
        return None
    jobs = state.get("jobs")
    if not isinstance(jobs, dict):
        return None
    lst = jobs.get("list")
    if not isinstance(lst, list):
        return None
    ids = {j.get("id") for j in lst
           if isinstance(j, dict)
           and isinstance(j.get("id"), int)
           and not isinstance(j.get("id"), bool)}
    # An empty list degrades to None, not to an empty set: the
    # reclassification fires only on POSITIVE evidence (the id
    # was seen), and a failed or partial collect can surface as
    # an empty list — the harness's unknown-means-abstain rule.
    # Either way a job id in no set fails closed; the None only
    # keeps "no evidence" unambiguous for the caller.
    return frozenset(ids) if ids else None


def _was_seen_job(job_id: int,
                  known_jobs: Optional[frozenset]) -> bool:
    """Positive-evidence check for the already-gone
    reclassification: True only when ``known_jobs`` is a real
    set of tick-start job ids and ``job_id`` is in it. Any other
    shape (None, a non-set a caller smuggled in) reads as no
    evidence — fail closed, never reclassify on unreadable
    state."""
    return (isinstance(known_jobs, (set, frozenset))
            and job_id in known_jobs)


def _tick_start_unit_jobs(state: Any) -> Optional[frozenset]:
    """The (unit_id, job_id) pairs in a tick-start observe state:
    every citizen the collect showed ON a job (units.citizens[]
    .job.id — the same field the eat/construction suspend rules
    derive their decision from). The evidence for the VG-32
    stale-race exemption: a suspend naming a pair in this set was
    aimed at a dwarf who really was on that job when the tick
    began, so a fresh read showing him idle or on a different
    job means the job ended in the decision->action gap — a
    race, not a goal failure. A missing / malformed units
    section degrades to None (no evidence), never to an empty
    set, mirroring _tick_start_job_ids. Only int ids count; a
    malformed citizen/job entry is skipped, never poisons."""
    if not isinstance(state, dict):
        return None
    units = state.get("units")
    if not isinstance(units, dict):
        return None
    citizens = units.get("citizens")
    if not isinstance(citizens, list):
        return None
    pairs = set()
    for c in citizens:
        if not isinstance(c, dict):
            continue
        uid = c.get("id")
        job = c.get("job")
        if not isinstance(job, dict):
            continue
        jid = job.get("id")
        if (isinstance(uid, int) and not isinstance(uid, bool)
                and isinstance(jid, int)
                and not isinstance(jid, bool)):
            pairs.add((uid, jid))
    return frozenset(pairs) if pairs else None


def _was_on_job(unit: int, job_id: int,
                known_unit_jobs: Optional[frozenset]) -> bool:
    """Positive-evidence check for the VG-32 stale-race
    exemption: True only when ``known_unit_jobs`` is a real set
    of tick-start (unit, job) pairs containing this pair. Any
    other shape reads as no evidence — fail closed."""
    return (isinstance(known_unit_jobs, (set, frozenset))
            and (unit, job_id) in known_unit_jobs)


def _verify_unit_still_on_job(client: DFHackClient, job_id: int,
                              unit: int,
                              timeout: float = 30.0,
                              known_unit_jobs: Optional[frozenset]
                              = None) -> None:
    """VG-26 re-verification, run immediately before a suspend
    writes the flag: one fresh read of the units section (never
    the decision's snapshot) must show the citizen still on this
    job. Raises :class:`_Fail` (precondition) with the distinct
    "stale suspend (VG-26 race)" text when it does not — the
    citizen is gone from the section, is idle, is on a different
    job, or the section is too malformed to tell. Failing closed
    here is the whole point: the flag must not be written for a
    job the dwarf has already left, and a failure with this text
    is never mistaken for a fired suspend.
    """
    units = _read_section(client, "units", timeout=timeout)
    citizens = units.get("citizens") if isinstance(units, dict) else None
    detail: Optional[str] = None
    # VG-32: the moved-on shapes (citizen present, idle or on a
    # different int job) are a proven race ONLY with tick-start
    # evidence the dwarf was on this job at collect. The gone /
    # malformed shapes never carry the flag: unreadable state is
    # not a race, it fails closed as a plain precondition.
    current_job_id: Optional[int] = None
    moved_on = False
    if not isinstance(citizens, list):
        detail = "the units section has no citizen list to check"
    else:
        citizen = next(
            (c for c in citizens
             if isinstance(c, dict)
             and isinstance(c.get("id"), int)
             and not isinstance(c.get("id"), bool)
             and c.get("id") == unit), None)
        if citizen is None:
            detail = (f"unit #{unit} is no longer in the units "
                      f"section (gone or dead)")
        else:
            current = citizen.get("job")
            if not isinstance(current, dict):
                moved_on = True
                detail = (f"unit #{unit} is idle (no current job)")
            else:
                current_id = current.get("id")
                if (not isinstance(current_id, int)
                        or isinstance(current_id, bool)):
                    detail = (f"unit #{unit} has a malformed "
                              f"current job (no int id)")
                elif current_id != job_id:
                    moved_on = True
                    current_job_id = current_id
                    current_type = current.get("type")
                    current_type = (current_type
                                    if isinstance(current_type, str)
                                    else "job")
                    detail = (f"unit #{unit} is now on "
                              f"{current_type} job #{current_id}, "
                              f"not job #{job_id}")
    if detail is not None:
        evidence: dict[str, Any] = {}
        if moved_on and _was_on_job(unit, job_id, known_unit_jobs):
            # VG-32: proven decision->action race. The suspend
            # still fails (nothing was suspended; the dwarf may
            # be on a new long job), but the planner must not
            # poison the goal with backoff / a loop-detector
            # failure for it — the rule re-fires next tick on
            # the dwarf's current job. act() carries this
            # evidence into result.detail["stale_race"].
            evidence = {"stale_race": True, "job_id": job_id,
                        "unit": unit,
                        "current_job_id": current_job_id}
        raise _Fail(
            "precondition",
            f"stale suspend (VG-26 race): {detail} — the job "
            f"finished, was cancelled, or the dwarf moved on "
            f"between the decision and the action; flag NOT "
            f"written for job #{job_id}; decide again next tick "
            f"from a fresh state",
            evidence=evidence)


def _set_job_suspended(client: DFHackClient, job_id: int,
                       suspend: bool,
                       unit: Optional[int | str] = None,
                       timeout: float = 30.0,
                       known_jobs: Optional[frozenset] = None,
                       known_unit_jobs: Optional[frozenset] = None
                       ) -> ActionResult:
    """Set a job's suspend flag (``job.flags.suspend``) and verify
    it on re-read — the shared body of :func:`suspend_job` and
    :func:`resume_job` (VG-23).

    Suspending stops a job: the flag is set AND the worker is
    detached, because the flag alone does not interrupt a dwarf
    already on the job — VG-35 attempt 5 live 2026-12-12: rule
    1e2 flag-suspended Rakust's haul jobs #88/#114/#135/#140
    (decisions 20/53/66/77 ok=1), he worked each to completion
    and took the next haul, and the pending mechanic
    construction never claimed. The detach is general, not
    dfhack.job.removeWorker alone: that call only removes a
    workshop job's worker (its second argument is a cooldown)
    and returns false, changing nothing, for GatherPlants and
    kin — live decisions 698/699 (hunger ~39k mid-GatherPlants,
    suspend ok=0, worker still attached) and scratch-proven
    paused on GatherPlants #89. The Lua helper tries
    removeWorker first, then unlinks the UNIT_WORKER
    general_ref and the worker's current_job, and reports the
    route (detail ``detach``) and any worker still attached
    (``worker_after``); the re-read verification below fails
    the suspend when a worker remains. The job itself stays
    listed suspended, so it can be resumed later.
    It is NOT a removal:
    ``dfhack.job.removeJob`` does not remove an unclaimed job
    at all (VG-21, proven live 2026-12-12: it only detaches
    attached items; the job stays listed and dispatchable —
    and an unclaimable head job blocks its workshop queue),
    and a manual unlink+delete of a job struct crashed the
    game once — neither is ever used here.

    VG-26 stale race: the decision fires from the planner's
    collect snapshot, but the job can finish or be cancelled in
    the gap before this action runs — decision 1512 fired on job
    #5864 and the suspend failed because the job was already
    gone. So immediately before writing the flag this action
    re-verifies, from FRESH reads taken here (never the
    decision's snapshot), that (a) the job still exists in the
    world jobs list, and (b) — on suspend only, and only when
    ``unit`` is given — the dwarf is still on that job (one fresh
    read of the units section: the citizen's current job id must
    equal ``job_id``; see :func:`_verify_unit_still_on_job`).
    Either check failing is a clean precondition failure with the
    distinct "stale suspend (VG-26 race)" text, and the flag is
    NOT written — a failed suspend must never be mistaken for a
    fired one, and the decision retries next tick from fresh
    state. Resume has no dwarf check: a suspended dwarf is idle
    by design, so only the job's existence is re-verified — plus
    its flag: a resume whose flag is already clear fails closed
    as a precondition ("not suspended"), because clearing an
    already-clear flag is a no-op that used to verify ok=1 (live
    decision 221, tick 181185: a resume fired through the journal
    rebuild on a job id from the pre-restore journal — the job
    existed in the rewound game but was never suspended there).
    The flag is read under both spellings — jobs.lua emits
    "suspend", "suspended" is the legacy alternate the planner
    honours — so the precondition and the before/after reporting
    agree.
    Stale-suspend reclassification (live S2 decisions 3174/3202/
    3204/3205): when ``known_jobs`` — the tick-start jobs
    list act() derived from the tick's observe state — contains
    this job id, the job EXISTED when the tick began, so a fresh
    read that cannot find it means it finished or was cancelled
    since (a suspended gather is cancelled by the game once the
    dwarf abandons it), and the suspend's purpose is already
    achieved: the dwarf is no longer on that job. That shape
    returns ok=True "already gone" (detail ``already_gone``)
    instead of the precondition failure, so it neither reads as
    a failure nor poisons the goal with backoff. The test is the
    positive evidence, not the reason text: a job id in no list
    the harness saw (a hallucinated id, or a caller with no
    state — ``known_jobs`` None) still fails closed exactly
    as before. Resume never reclassifies: a vanished job cannot
    be resumed, so its purpose is NOT achieved.
    ``unit`` is the citizen the job was suspended for (planner
    bookkeeping — the resume map keys on it); it is validated and
    carried in the result detail, and on suspend it is also the
    re-verification subject. Without a unit there is no dwarf to
    check, so only the job's existence is verified. A name is
    resolved to its int id here, from a fresh units read via
    :func:`_find_citizen` (the catalog and the validator invite a
    name, and the model passes one — decisions 1005/1368/1369
    failed on the bare "unit must be an int" refusal before this
    resolution existed). An unknown name fails closed as a
    precondition naming the unit_<id> form, and writes nothing.
    """
    started = time.monotonic()
    if not isinstance(job_id, int) or isinstance(job_id, bool) \
            or job_id < 0:
        raise _Fail("precondition",
                    f"job_id must be a non-negative int, got {job_id!r}")
    unit_name: Optional[str] = None
    if isinstance(unit, str):
        # A dwarf NAME (the catalog invites one, and the model
        # passes one): resolve it to its int id from a fresh
        # units read, like labor_toggle does — the VG-26 check
        # below still re-verifies from its own fresh read, so
        # the resolution read and the check read never share
        # stale state.
        units = _read_section(client, "units", timeout=timeout)
        citizen = _find_citizen(units, unit)
        if citizen is None or not isinstance(citizen.get("id"), int) \
                or isinstance(citizen.get("id"), bool):
            raise _Fail(
                "precondition",
                f"no citizen matching {unit!r} — use the "
                f"citizen's unit_<id> from the snapshot's "
                f"Citizens section")
        unit_name = unit
        unit = citizen["id"]
    elif unit is not None and (not isinstance(unit, int)
                               or isinstance(unit, bool)):
        raise _Fail("precondition",
                    f"unit must be an int or None, got {unit!r}")
    verb = "suspend" if suspend else "resume"
    jobs_before = _read_section(client, "jobs", timeout=timeout)
    target_before = next(
        (j for j in jobs_before.get("list") or []
         if j.get("id") == job_id), None)
    if target_before is None:
        if suspend and _was_seen_job(job_id, known_jobs):
            # The job was in this tick's jobs list at collect and
            # is gone now: finished or cancelled since, purpose
            # already achieved — ok, not a failure (see the
            # docstring). No flag was written; none is needed.
            took_ms = round((time.monotonic() - started) * 1000)
            _detail: dict[str, Any] = {
                "job_id": job_id, "job_type": None,
                "suspend": True, "unit": unit,
                "already_gone": True}
            if unit_name is not None:
                _detail["unit_name"] = unit_name
            return ActionResult(
                ok=True, action="suspend_job",
                before={"suspend": None}, after={"suspend": None},
                reason=(f"job #{job_id} already gone — it was in "
                        f"this tick's jobs list at collect but is "
                        f"no longer in the world jobs list (it "
                        f"finished or was cancelled between the "
                        f"decision and the action); nothing left "
                        f"to suspend"),
                took_ms=took_ms, detail=_detail)
        raise _Fail(
            "precondition",
            f"stale {verb} (VG-26 race): no job #{job_id} in the "
            f"world jobs list (it finished or was cancelled "
            f"between the decision and the action) — flag NOT "
            f"written; decide again next tick from a fresh state")
    if suspend and unit is not None:
        _verify_unit_still_on_job(
            client, job_id, unit, timeout=timeout,
            known_unit_jobs=known_unit_jobs)
    before = (target_before.get("suspend") is True
              or target_before.get("suspended") is True)
    if not suspend and not before:
        # A resume of a job that was never suspended (or was
        # already resumed) is a no-op: the flag-clear writes
        # nothing and the re-read below would verify ok=1 for
        # doing nothing. Fail closed as a precondition instead —
        # the flag is NOT written. The planner's prune drops
        # the stale map entry on the next tick (the job is not
        # suspended in this game state), so a failed resume
        # backs the goal off at most once and never chases a
        # ghost; a genuinely suspended job is untouched by this
        # (its flag is set, so the precondition passes).
        raise _Fail(
            "precondition",
            f"job #{job_id} is not suspended (its suspend flag "
            f"is already clear — it was never suspended in this "
            f"game state, or it was already resumed) — flag NOT "
            f"written; decide again next tick from a fresh state")
    out = _helper_or_fail(client, "act_job_suspend.lua",
                          {"job_id": job_id, "suspend": suspend},
                          timeout=timeout)
    after = _read_section(client, "jobs", timeout=timeout)
    target_after = next(
        (j for j in after.get("list") or [] if j.get("id") == job_id),
        None)
    took_ms = round((time.monotonic() - started) * 1000)
    base = {"job_id": job_id,
            "job_type": out.get("job_type")
            or target_before.get("type"),
            "suspend": suspend, "unit": unit,
            "worker_removed": out.get("worker_removed"),
            "detach": out.get("detach"),
            "worker_after": out.get("worker_after")}
    if unit_name is not None:
        base["unit_name"] = unit_name
    if target_after is None:
        if suspend and _was_seen_job(job_id, known_jobs):
            # The flag was written and then the game cancelled
            # the job (the suspended-gather vanish): the job is
            # gone either way, purpose already achieved — ok,
            # not a verification failure.
            return ActionResult(
                ok=True, action="suspend_job",
                before={"suspend": before},
                after={"suspend": None},
                reason=(f"job #{job_id} already gone — it was in "
                        f"this tick's jobs list at collect and "
                        f"vanished from the world jobs list on "
                        f"re-read after suspend (the game "
                        f"cancelled it); nothing left to suspend"),
                took_ms=took_ms,
                detail={**base, "already_gone": True})
        return ActionResult(
            ok=False, action=("suspend_job" if suspend
                              else "resume_job"),
            before={"suspend": before}, after={"suspend": None},
            reason=(f"job #{job_id} vanished from the world jobs "
                    f"list on re-read after {verb}"),
            error_kind="verification", took_ms=took_ms, detail=base)
    after_flag = target_after.get("suspend") is True
    if suspend and target_before.get("worker") is not None \
            and target_after.get("worker") is not None:
        return ActionResult(
            ok=False, action="suspend_job",
            before={"suspend": before},
            after={"suspend": after_flag},
            reason=(f"job #{job_id} flag set but worker "
                    f"#{target_after.get('worker')} is still on "
                    f"it — the detach did not take (the flag "
                    f"alone does not interrupt the dwarf; "
                    f"VG-35 attempt 5 / hunger-preemption)"),
            error_kind="verification", took_ms=took_ms, detail=base)
    if after_flag != suspend:
        return ActionResult(
            ok=False, action=("suspend_job" if suspend
                              else "resume_job"),
            before={"suspend": before},
            after={"suspend": after_flag},
            reason=(f"job #{job_id} not verified: wanted suspend "
                    f"{'set' if suspend else 'clear'}, observed "
                    f"{'set' if after_flag else 'clear'}"),
            error_kind="verification", took_ms=took_ms, detail=base)
    unit_txt = ""
    if unit is not None:
        unit_txt = f" for unit #{unit}"
        if unit_name is not None:
            unit_txt += f" ({unit_name})"
    return ActionResult(
        ok=True, action=("suspend_job" if suspend else "resume_job"),
        before={"suspend": before}, after={"suspend": after_flag},
        reason=(f"job #{job_id} ({base['job_type']}) "
                f"{'suspended' if suspend else 'resumed'}"
                + unit_txt),
        took_ms=took_ms, detail=base)


def suspend_job(client: DFHackClient, job_id: int,
                unit: Optional[int | str] = None,
                timeout: float = 30.0,
                known_jobs: Optional[frozenset] = None,
                known_unit_jobs: Optional[frozenset] = None
                ) -> ActionResult:
    """Suspend a job by id (set ``job.flags.suspend``).

    ``unit`` is the citizen's int id or a name (a name resolves
    to its id from a fresh units read; an unknown name fails
    closed). ``known_jobs`` is daemon-owned evidence — the
    tick-start job ids act() derived from the tick's observe
    state — and is never supplied by a decision: when the job
    is in it but gone from the fresh jobs read, the suspend
    reports ok "already gone" (detail ``already_gone``) instead
    of the VG-26 precondition failure; without it a missing job
    fails closed as before.

    Verification: the flag reads set on the jobs-section re-read
    and, when a worker was on the job, no worker remains on it
    (the flag alone does not interrupt the dwarf — VG-35
    attempt 5). The job stays listed and can be resumed with
    :func:`resume_job`.
    Immediately before writing, the action re-verifies from fresh
    reads that the job still exists and — when ``unit`` is given —
    that the dwarf is still on it (VG-26); a stale job or a dwarf
    who moved on fails cleanly as a precondition with the
    "stale suspend (VG-26 race)" text and writes nothing.
    """
    return _set_job_suspended(client, job_id, True, unit=unit,
                              timeout=timeout,
                              known_jobs=known_jobs,
                              known_unit_jobs=known_unit_jobs)


def resume_job(client: DFHackClient, job_id: int,
               unit: Optional[int | str] = None,
               timeout: float = 30.0) -> ActionResult:
    """Resume a suspended job by id (clear ``job.flags.suspend``).

    ``unit`` is the citizen's int id or a name (a name resolves
    to its id from a fresh units read; an unknown name fails
    closed).

    Verification: the flag reads clear on the jobs-section
    re-read. The game re-dispatches the job at the next boundary.
    Immediately before writing, the action re-verifies from a
    fresh read that the job still exists (VG-26) and that its
    suspend flag is set — a resume of a job that was never
    suspended (or was already resumed), e.g. a stale id from a
    pre-restore journal, fails closed as a precondition instead
    of reporting ok=1 for clearing an already-clear flag (live
    decision 221, tick 181185). There is no dwarf-on-it check
    on resume — a suspended dwarf is idle by design.
    """
    return _set_job_suspended(client, job_id, False, unit=unit,
                              timeout=timeout)


def build_farm_plot(client: DFHackClient, x: int, y: int, z: int,
                    width: int = 3, height: int = 3,
                    build_timeout: float = DEFAULT_BUILD_TIMEOUT,
                    timeout: float = 30.0,
                    placement: Optional[dict[str, Any]] = None,
                    from_pos: Optional[tuple[int, int, int]] = None
                    ) -> ActionResult:
    """Place a farm plot and wait for its construction to finish.

    Verification: the plot appears in the buildings list, then its
    ConstructBuilding job clears while it remains. A plot on unsuitable
    ground (no soil) is cancelled by the game — reported as a
    verification failure with the cancellation text.
    """
    started = time.monotonic()
    if width < 1 or height < 1:
        raise _Fail("precondition",
                    f"bad farm size {width}x{height} (want >= 1)")
    site = _run_helper(client, "probe_site.lua",
                       {"x": x, "y": y, "z": z,
                        "width": width, "height": height,
                        "farm": True,
                        "from_x": from_pos[0] if from_pos else None,
                        "from_y": from_pos[1] if from_pos else None,
                        "from_z": from_pos[2] if from_pos else None},
                       timeout=timeout)
    if not site.get("ok", False):
        raise _Fail("transport",
                    f"site read-back failed: {site.get('error')}")
    if not site.get("free", False):
        problems = site.get("problems") or []
        raise _Fail("precondition",
                    "site not free: " + "; ".join(problems) + ". "
                    + _site_fix_hint(problems) + " "
                    + _alternative_site(client, "farm_plot", width,
                                        height, (x, y, z), placement,
                                        from_pos, timeout=timeout))
    before = _read_section(client, "buildings", timeout=timeout)
    out = _helper_or_fail(client, "act_farm.lua",
                          {"x": x, "y": y, "z": z,
                           "width": width, "height": height},
                          timeout=timeout)
    building_id = out["id"]
    after_place = _read_section(client, "buildings", timeout=timeout)
    placed = next((b for b in after_place.get("list") or []
                   if b.get("id") == building_id), None)
    if placed is None:
        raise _Fail("verification",
                    f"farm plot #{building_id} placed but not found in "
                    f"buildings on re-read")
    done = _wait_construction(client, building_id, build_timeout,
                              timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    base = {"pos": [x, y, z], "size": [width, height],
            "building_id": building_id,
            # The farm summary (soil/light/biome) from the site
            # probe, so the caller knows what this ground can grow
            # before choosing a crop.
            "farm": site.get("farm")}
    if done is None:
        return ActionResult(
            ok=False, action="build_farm_plot",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count"),
                   "building": placed},
            reason=(f"farm plot #{building_id} placed but construction "
                    f"did not finish within {wait_bound_text(build_timeout)}"),
            error_kind="timeout", took_ms=took_ms, detail=base)
    if done.get("cancelled"):
        return ActionResult(
            ok=False, action="build_farm_plot",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count")},
            reason=(f"farm plot #{building_id} placed but the game "
                    f"cancelled its construction"
                    f"{_cancel_reason(client, timeout=timeout)}"),
            error_kind="verification", took_ms=took_ms, detail=base)
    return ActionResult(
        ok=True, action="build_farm_plot",
        before={"building_count": before.get("count")},
        after={"building_count": after_place.get("count"),
               "building": done["building"]},
        reason=(f"farm plot #{building_id} built at "
                f"{done['building'].get('center')} ({width}x{height})"),
        took_ms=took_ms, detail=base)


_SEASON_NAMES = ("spring", "summer", "autumn", "winter")


def set_farm_crop(client: DFHackClient, building_id: int, plant: str,
                  season: Optional[int] = None,
                  timeout: float = 30.0) -> ActionResult:
    """Set a farm plot's crop for one season — after verifying the
    planting is appropriate, before anything is written.

    Checks, in order (each a fail-fast refusal naming the cause and
    the fix — a wrong-location planting is a failure the harness
    must prevent, not just report):
      1. the plot exists, is a FarmPlot, and is built;
      2. the crop is a known plant raw;
      3. the crop grows in the season (plump helmets: any season;
         cave wheat: summer/autumn only);
      4. the crop can ripen in the days left: a 42-day crop with
         fewer than 42 days left in the season is refused, with
         the days named (FARMING_PLAN.md section 2.1 — the game
         shows such crops in red; the harness does the arithmetic
         itself from the live clock). A crop set for a season
         other than the current one has the whole 84 days ahead
         of it, so the check only bites on the current season;
      5. the plot is all-light for an above-ground crop, all-dark
         for a subterranean crop — a mixed plot never fully plants
         (wiki "Farming") and an underground plot exposed to
         sunlight never grows underground plants again;
      6. for above-ground crops, at least one tile's biome is one
         the crop grows in (tile biome from the map-block
         designation, matched against the raw's BIOME_* flags —
         verified live: tile biome 4 =
         SWAMP_TEMPERATE_SALTWATER, rope reed carries
         BIOME_SWAMP_TEMPERATE_SALTWATER; and 2026-12-13 on
         Zokunthob plot #5, 7 swamp + 2 glacier tiles, RYE
         planted and grew on all 9 — DF does not require every
         tile's biome, and no crop grows in GLACIER, so an
         all-biomes gate kills any plot touching one).
         Subterranean crops skip this: their biome is the
         underground, not the tile's surface biome;
      7. seeds on hand (have/need: 1 seed per tile; a partial
         count plants that many tiles and says so — it does not
         refuse, planting 5 of 9 tiles is still progress).

    The clock read is fail-closed: when the live clock cannot be
    read the crop is refused (transport) instead of planted on a
    guess about the days left.

    The write is verified by read-back (plant_id[season] must equal
    the crop's index). Planting itself is verified by the caller:
    PlantSeeds jobs appear once the crop is set and seeds are
    reachable — if no job appears, the crop cannot grow here
    (biome the harness cannot see, seeds locked away, no planter).
    """
    started = time.monotonic()
    if season is not None and season not in (0, 1, 2, 3):
        raise _Fail("precondition",
                    f"bad season {season!r} (want 0-3: spring, "
                    f"summer, autumn, winter)")
    buildings = _read_section(client, "buildings", timeout=timeout)
    plot = next((b for b in buildings.get("list") or []
                 if b.get("id") == building_id), None)
    if plot is None:
        raise _Fail("precondition",
                    f"no building #{building_id}")
    if plot.get("type") != "FarmPlot":
        raise _Fail("precondition",
                    f"building #{building_id} is a "
                    f"{plot.get('type')}, not a farm plot")
    if plot.get("construction_stage") not in (None, 3):
        raise _Fail("precondition",
                    f"farm plot #{building_id} is still under "
                    f"construction (stage "
                    f"{plot.get('construction_stage')}) — set the "
                    f"crop once it is built")
    crop = _run_helper(client, "probe_crop.lua", {"crop": plant},
                       timeout=timeout)
    if not crop.get("ok", False):
        raise _Fail("precondition",
                    f"unknown crop {plant!r}: {crop.get('error')}")
    cur_season = crop["cur_season"]
    if season is None:
        season = cur_season
    season_name = _SEASON_NAMES[season]
    seasons = [str(s) for s in crop.get("seasons") or []]
    if season_name.upper() not in seasons:
        raise _Fail(
            "precondition",
            f"{plant} does not grow in {season_name} (grows in "
            f"{', '.join(s.lower() for s in seasons) or 'no season'})")
    # Days left (FARMING_PLAN.md section 2.1): the crop must ripen
    # before the season ends. Read the live clock — never guess.
    # _read_section returns the section flat (year_tick at top
    # level, as observe.collect does); the nested shape is only a
    # defensive fallback, never the shape to rely on.
    status = _read_section(client, "status", timeout=timeout)
    year_tick = status.get("year_tick")
    if year_tick is None and isinstance(status.get("status"), dict):
        year_tick = status["status"].get("year_tick")
    days_left = farm_plan.days_left_for_season(year_tick, season)
    if days_left is None:
        raise _Fail(
            "transport",
            "cannot read the game clock (year_tick "
            f"{year_tick!r}) — refusing to set {plant} without "
            "the days-left check")
    need_days = farm_plan.days_to_grow(crop.get("growdur"))
    if need_days is None:
        raise _Fail(
            "transport",
            f"{plant} has no readable growdur "
            f"({crop.get('growdur')!r}) — refusing to set it "
            "without the days-left check")
    if need_days > days_left:
        raise _Fail(
            "precondition",
            f"{plant} needs {need_days} days to ripen but only "
            f"{days_left} days are left in {season_name} "
            f"(season {season}) — plant a crop that ripens in "
            f"{days_left} days, or leave the plot fallow until "
            f"{farm_plan.SEASON_NAMES[(season + 1) % 4]}")
    x1, y1, z = plot["x1"], plot["y1"], plot["z"]
    width = plot["x2"] - x1 + 1
    height = plot["y2"] - y1 + 1
    tiles = width * height
    site = _run_helper(
        client, "probe_site.lua",
        {"x": x1, "y": y1, "z": z, "width": width, "height": height,
         "farm": True}, timeout=timeout)
    if not site.get("ok", False):
        raise _Fail("transport",
                    f"farm site read-back failed: {site.get('error')}")
    farm = site.get("farm") or {}
    light = farm.get("light")
    depth_min = crop.get("depth_min", 0)
    underground = depth_min is not None and depth_min >= 1
    if light == "mixed":
        raise _Fail(
            "precondition",
            f"farm plot #{building_id} has mixed Light and Dark "
            f"tiles — it will never be fully planted (wiki "
            f"\"Farming\"). Fix: deconstruct it and rebuild the "
            f"plot wholly above ground (for {plant} this plot is "
            f"{'underground' if underground else 'above ground'} "
            f"only) or wholly underground.")
    if underground and light != "dark":
        raise _Fail(
            "precondition",
            f"{plant} grows underground, but farm plot "
            f"#{building_id} is sunlit (light: {light}). Fix: build "
            f"an underground plot (dig a room below the surface, "
            f"on soil) and plant {plant} there.")
    if not underground and light != "all":
        raise _Fail(
            "precondition",
            f"{plant} grows above ground, but farm plot "
            f"#{building_id} is dark (light: {light}). Fix: build "
            f"an above-ground plot on sunlit soil and plant "
            f"{plant} there.")
    if not underground:
        # Tile biome (designation.biome) matched against the raw's
        # BIOME_* flags, name for name. ANY tile biome suffices
        # (see check 6 above): refuse only when the crop grows
        # in none of the plot's biomes.
        wanted = {f"BIOME_{b}" for b in farm.get("biomes") or []}
        have = set(crop.get("biome_flags") or [])
        if wanted and not (wanted & have):
            raise _Fail(
                "precondition",
                f"{plant} does not grow in any of this plot's "
                f"biomes ({', '.join(sorted(wanted))}). It grows "
                f"in: {', '.join(sorted(have)) or 'no biome'}. "
                f"Fix: plant a crop for this biome, or build the "
                f"plot in a biome {plant} grows in.")
    seeds = _run_helper(client, "probe_seeds.lua", {},
                        timeout=timeout)
    if not seeds.get("ok", False):
        raise _Fail("transport",
                    f"seed read-back failed: {seeds.get('error')}")
    have_seeds = (seeds.get("by_plant") or {}).get(plant) or {}
    seed_units = int(have_seeds.get("units") or 0)
    seed_wagon = int(have_seeds.get("in_wagon_units") or 0)
    if seed_units < 1:
        raise _Fail(
            "precondition",
            f"no {plant} seeds on hand (have 0, need 1 per tile, "
            f"{tiles} tiles). Fix: gather {plant} (designate_gather "
            f"on the surface) or buy seeds from a caravan — "
            f"brewing/eating the plant produces its seeds.")
    plantable = min(seed_units, tiles)
    out = _helper_or_fail(
        client, "act_farm_crop.lua",
        {"building_id": building_id, "season": season,
         "plant_index": crop["index"]}, timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    poor_soil = (farm.get("soil_tiles") or 0) == tiles
    reason = (f"farm plot #{building_id} set to {plant} for "
              f"{season_name} (season {season}); {plantable} of "
              f"{tiles} tiles will be planted "
              f"({seed_units} seeds on hand")
    if seed_wagon == seed_units and seed_units > 0:
        reason += ", all still in the wagon — deconstruct the wagon "
        reason += "so planters can reach them"
    reason += ")"
    if plantable < tiles:
        reason += (f"; {tiles - plantable} tiles stay empty until "
                   f"more {plant} seeds arrive")
    if poor_soil:
        reason += ("; note: this is a soil-layer plot, yields are "
                   "reduced 75% (poor soil) — a muddied-stone plot "
                   "yields full")
    return ActionResult(
        ok=True, action="set_farm_crop",
        before={"plant_id": None},
        after={"plant_id": out.get("plant_id")},
        reason=reason, took_ms=took_ms,
        detail={"building_id": building_id, "plant": plant,
                "plant_index": crop["index"], "season": season,
                "season_name": season_name,
                "seeds_have": seed_units,
                "seeds_in_wagon": seed_wagon,
                "tiles": tiles, "tiles_plantable": plantable,
                "light": light, "underground": underground,
                "biomes": farm.get("biomes"),
                "soil_tiles": farm.get("soil_tiles"),
                "poor_soil": poor_soil})


def set_kitchen_exclusion(client: DFHackClient, plant: str,
                          exc_type: str = "cook",
                          enable: bool = True,
                          timeout: float = 30.0) -> ActionResult:
    """Forbid (or allow) cooking or brewing one plant species.

    A kitchen exclusion forbids COOKING or BREWING an item — it
    does NOT stop a hungry dwarf eating the plant raw. The lever
    protects the brew stock from the kitchen (and the food stock
    from the still); the raw-eating loss is a supply/buffer
    problem the planner pairs it with (gather more, brew promptly),
    not something this action can fix on its own.

    The exclusion key is the ITEM's own fields, read off a live
    PLANT item of that species in stock by the Lua helper — never
    hardcoded, and never guessed when no such item exists: with no
    live plant in stock the action refuses (precondition) instead
    of writing a key the game would not match. The write is
    verified by read-back (findExclusion after the mutation must
    agree with the requested state) and the action is idempotent:
    setting an exclusion that already exists (or clearing one
    that is already absent) succeeds without writing.
    """
    started = time.monotonic()
    if not isinstance(plant, str) or not plant:
        raise _Fail("precondition",
                    f"bad plant {plant!r} (want a plant raw id, "
                    f"e.g. 'MUSHROOM_HELMET_PLUMP')")
    if exc_type not in ("cook", "brew"):
        raise _Fail("precondition",
                    f"bad exc_type {exc_type!r} (want 'cook' or "
                    f"'brew')")
    if type(enable) is not bool:
        raise _Fail("precondition",
                    f"bad enable {enable!r} (want true to forbid, "
                    f"false to allow)")
    crop = _run_helper(client, "probe_crop.lua", {"crop": plant},
                       timeout=timeout)
    if not crop.get("ok", False):
        raise _Fail("precondition",
                    f"unknown plant {plant!r}: {crop.get('error')}")
    out = _helper_or_fail(
        client, "act_kitchen.lua",
        {"plant": plant, "plant_index": crop["index"],
         "exc_type": exc_type, "enable": enable},
        timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    already = bool(out.get("already", False))
    before = out.get("before")
    after = out.get("after")
    verb = "forbidden" if enable else "allowed"
    reason = (f"{plant} {exc_type}-{verb} in the kitchen"
              f"{' (already so — no write needed)' if already else ''}"
              f"; exclusion row {before} -> {after}")
    return ActionResult(
        ok=True, action="set_kitchen_exclusion",
        before={"excluded": isinstance(before, int) and before >= 0,
                "row": before},
        after={"excluded": isinstance(after, int) and after >= 0,
               "row": after},
        reason=reason, took_ms=took_ms,
        detail={"plant": plant, "plant_index": crop["index"],
                "exc_type": exc_type, "enable": enable,
                "already": already, "key": out.get("key"),
                "before_row": before, "after_row": after})


def set_item_forbidden(client: DFHackClient, item_id: int,
                       enable: bool = True,
                       timeout: float = 30.0) -> ActionResult:
    """Forbid (or unforbid) one item in play by id.

    Sets (or clears) ``item.flags.forbid`` on the item, IN PLACE —
    wherever it currently is (on the ground, in a stockpile, held,
    in a building). There is no move: this action cannot put an
    item on a site, and the VG-35b trigger needs a loose item
    already lying on the chosen 3x3 workshop site first (see
    INTEGRATION-VG35b-trigger-design.md §4.1). Forbidding is what
    makes a builder suspend a ConstructBuilding job when the item
    lies on the site — a dwarf cannot pick up a forbidden item to
    clear the tile — and unforbidding is the reversal that lets
    the job resume.

    Verification is the helper's own read-back (the flag must read
    as requested after the write); the observe ``items`` section
    is aggregate by-type counts and cannot name one item, so there
    is no Python-side re-read. The action is idempotent: setting
    a flag already in the wanted state succeeds without writing.
    """
    started = time.monotonic()
    if not isinstance(item_id, int) or isinstance(item_id, bool) \
            or item_id < 0:
        raise _Fail("precondition",
                    f"item_id must be a non-negative int, "
                    f"got {item_id!r}")
    if type(enable) is not bool:
        raise _Fail("precondition",
                    f"bad enable {enable!r} (want true to forbid, "
                    f"false to unforbid)")
    out = _helper_or_fail(
        client, "act_item_forbid.lua",
        {"item_id": item_id, "enable": enable},
        timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    after_flag = out.get("forbid")
    was = out.get("was")
    already = bool(out.get("already", False))
    item_type = out.get("item_type")
    pos = out.get("pos")
    base = {"item_id": item_id, "enable": enable, "was": was,
            "already": already, "item_type": item_type, "pos": pos}
    if after_flag is not enable:
        return ActionResult(
            ok=False, action="set_item_forbidden",
            before={"forbidden": was}, after={"forbidden": after_flag},
            reason=(f"item #{item_id} not verified: wanted forbid "
                    f"{'set' if enable else 'clear'}, helper "
                    f"reported {after_flag!r}"),
            error_kind="verification", took_ms=took_ms, detail=base)
    verb = "forbidden" if enable else "unforbidden"
    where = (f" at [{pos[0]}, {pos[1]}, {pos[2]}]"
             if isinstance(pos, list) and len(pos) == 3 else "")
    kind = f" ({item_type})" if isinstance(item_type, str) else ""
    reason = (f"item #{item_id}{kind}{where} {verb}"
              f"{' (already so — no write needed)' if already else ''}")
    return ActionResult(
        ok=True, action="set_item_forbidden",
        before={"forbidden": was}, after={"forbidden": after_flag},
        reason=reason, took_ms=took_ms, detail=base)


def lock_door(client: DFHackClient, building_id: int,
              timeout: float = 30.0) -> ActionResult:
    """Lock one built door against passage, atomically.

    One Lua call sets ``door_flags.forbidden`` on the door
    (the game's own "Forbid Passage" bit — wiki Door page:
    Forbidden "locks or unlocks the door to (most) all
    creatures"). No dwarf labor, no job, no designation: the
    write lands the moment the Lua runs, so locking a door
    mid-siege is a single action, not a chain the model can
    botch halfway. The helper refuses a non-door building and
    a door captured by invaders before writing anything, and
    verifies by read-back (forbidden true AND the door shut —
    a door propped open by an item on its tile takes the bit
    but stays passable, so forbidden alone is not proof).
    Idempotent: locking an already-locked door succeeds
    without writing. What the lock does NOT stop: thieves can
    pick it, building destroyers smash it, ghosts pass through
    it (wiki Door page) — a locked door buys time, not safety.
    There is no unlock here by design: ``unlock_door`` is the
    follow-up macro, not this one.
    """
    started = time.monotonic()
    if (not isinstance(building_id, int)
            or isinstance(building_id, bool)
            or building_id < 0):
        raise _Fail("precondition",
                    f"building_id must be a non-negative int, "
                    f"got {building_id!r}")
    out = _helper_or_fail(
        client, "act_door_lock.lua",
        {"building_id": building_id},
        timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    after_flag = out.get("forbidden")
    was_forbidden = out.get("was_forbidden")
    already = bool(out.get("already", False))
    linked = bool(out.get("operated_by_mechanisms", False))
    pos = out.get("pos")
    base = {"building_id": building_id,
            "was_forbidden": was_forbidden,
            "already": already,
            "operated_by_mechanisms": linked, "pos": pos}
    if after_flag is not True:
        # The helper claimed ok but its own reported flag reads
        # unmoved — the same lying-helper guard as
        # set_item_forbidden: a lock that did not happen must
        # never report locked.
        return ActionResult(
            ok=False, action="lock_door",
            before={"forbidden": was_forbidden},
            after={"forbidden": after_flag},
            reason=(f"door bldg_{building_id} not verified: "
                    f"helper reported forbidden {after_flag!r}"),
            error_kind="verification", took_ms=took_ms,
            detail=base)
    where = (f" at [{pos[0]}, {pos[1]}, {pos[2]}]"
             if isinstance(pos, list) and len(pos) == 3 else "")
    link_note = (" (lever-linked — the lever still moves it)"
                 if linked else "")
    reason = (f"door bldg_{building_id}{where} locked"
              f"{' (already locked — no write needed)' if already else ''}"
              f"{link_note}")
    return ActionResult(
        ok=True, action="lock_door",
        before={"forbidden": was_forbidden},
        after={"forbidden": True},
        reason=reason, took_ms=took_ms, detail=base)


def unlock_door(client: DFHackClient, building_id: int,
                timeout: float = 30.0) -> ActionResult:
    """Unlock one built door, clearing its passage ban.

    The mirror of :func:`lock_door`: one Lua call clears
    ``door_flags.forbidden`` (the game's own "Forbid Passage"
    bit — wiki Door page). No dwarf labor, no job, no
    designation: the write lands the moment the Lua runs. The
    helper refuses a non-door building and a door captured by
    invaders before writing anything, and verifies by read-back
    (forbidden false). Unlike the lock, the door need not read
    closed — unlocking an open door is fine, it just becomes
    passable. Idempotent: unlocking an already-unlocked door
    succeeds without writing. This is the stand-down half of
    the invasion seal (military-invasion-response): the planner
    locks doors when a hostile closes in and unlocks the doors
    it locked once the map is clear, so a seal never strands
    the fort behind locked doors. It must never fire while a
    threat is on the map — the planner only issues it when the
    hostile count is zero.
    """
    started = time.monotonic()
    if (not isinstance(building_id, int)
            or isinstance(building_id, bool)
            or building_id < 0):
        raise _Fail("precondition",
                    f"building_id must be a non-negative int, "
                    f"got {building_id!r}")
    out = _helper_or_fail(
        client, "act_door_unlock.lua",
        {"building_id": building_id},
        timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    after_flag = out.get("forbidden")
    was_forbidden = out.get("was_forbidden")
    already = bool(out.get("already", False))
    linked = bool(out.get("operated_by_mechanisms", False))
    pos = out.get("pos")
    base = {"building_id": building_id,
            "was_forbidden": was_forbidden,
            "already": already,
            "operated_by_mechanisms": linked, "pos": pos}
    if after_flag is not False:
        # The helper claimed ok but its own reported flag reads
        # unmoved — the same lying-helper guard as lock_door:
        # an unlock that did not happen must never report
        # unlocked.
        return ActionResult(
            ok=False, action="unlock_door",
            before={"forbidden": was_forbidden},
            after={"forbidden": after_flag},
            reason=(f"door bldg_{building_id} not verified: "
                    f"helper reported forbidden {after_flag!r}"),
            error_kind="verification", took_ms=took_ms,
            detail=base)
    where = (f" at [{pos[0]}, {pos[1]}, {pos[2]}]"
             if isinstance(pos, list) and len(pos) == 3 else "")
    link_note = ((" (lever-linked — the lever still moves it)")
                 if linked else "")
    reason = (f"door bldg_{building_id}{where} unlocked"
              f"{' (already unlocked — no write needed)' if already else ''}"
              f"{link_note}")
    return ActionResult(
        ok=True, action="unlock_door",
        before={"forbidden": was_forbidden},
        after={"forbidden": False},
        reason=reason, took_ms=took_ms, detail=base)


def build_furniture(client: DFHackClient, kind: str,
                    pos: tuple[int, int, int],
                    build_timeout: float = DEFAULT_BUILD_TIMEOUT,
                    timeout: float = 30.0,
                    placement: Optional[dict[str, Any]] = None,
                    from_pos: Optional[tuple[int, int, int]] = None
                    ) -> ActionResult:
    """Place one furniture building (bed, table, chair, ...) and wait
    for its construction to finish.

    Precondition: a matching item exists in stock (the Construct job
    consumes it — e.g. a bed item from the carpenter). Verification:
    the building appears in the buildings list, then its construction
    job clears while it remains.
    """
    started = time.monotonic()
    item_type = FURNITURE_ITEMS.get(kind)
    if item_type is None:
        raise _Fail("precondition",
                    f"unknown furniture kind {kind!r} (choose from "
                    f"{', '.join(sorted(FURNITURE_ITEMS))})")
    if len(pos) != 3 or not all(isinstance(v, int) for v in pos):
        raise _Fail("precondition", f"bad pos: {pos!r} (want 3 ints)")
    site = _run_helper(client, "probe_site.lua",
                       {"x": pos[0], "y": pos[1], "z": pos[2],
                        "width": 1, "height": 1,
                        "from_x": from_pos[0] if from_pos else None,
                        "from_y": from_pos[1] if from_pos else None,
                        "from_z": from_pos[2] if from_pos else None},
                       timeout=timeout)
    if not site.get("ok", False):
        raise _Fail("transport",
                    f"site read-back failed: {site.get('error')}")
    if not site.get("free", False):
        problems = site.get("problems") or []
        raise _Fail("precondition",
                    "site not free: " + "; ".join(problems) + ". "
                    + _site_fix_hint(problems) + " "
                    + _alternative_site(client, "furniture", 1, 1,
                                        tuple(pos), placement, from_pos,
                                        timeout=timeout))
    # Availability is the ACCESSIBLE count, not the items section's
    # by_type total (2026-11-27, external review Table 5 row 1):
    # stocks.lua counts every in-play item, including placed
    # (in_building) furniture, so a placed bed satisfied this check
    # with zero loose items and the Construct job suspended until
    # the action burned its full timeout. probe_material counts
    # only items a job can actually use (not in a building, not
    # reserved) — the same probe build_workshop uses.
    probe = _run_helper(client, "probe_material.lua",
                        {"item_type": item_type,
                         "subtype_name":
                             FURNITURE_SUBTYPES.get(kind)},
                        timeout=timeout)
    if not probe.get("ok", False):
        raise _Fail("transport",
                    f"material probe failed: {probe.get('error')}")
    have = probe.get("accessible", 0)
    if have < 1:
        # Name the exact fix, not just "make one first": the model
        # retried build_furniture Bed 4 times across M1 run #10
        # ticks 1 and 4 because the error never said HOW to make
        # one. The fix must name THIS kind's make-job (the old
        # text said make_bed for every kind, so a Cage failure
        # told the model to make a bed — R2-16).
        make_job = {
            "Bed": "make_bed", "Table": "make_table",
            "Chair": "make_chair", "Door": "make_door",
            "Coffin": "make_casket", "Chest": "make_chest",
            "Cabinet": "make_cabinet", "Cage": "make_cage",
            "NestBox": "make_nest_box",
        }.get(kind)
        carpenter_id = None
        if make_job is not None:
            try:
                bldgs = _read_section(client, "buildings",
                                      timeout=timeout)
                want_subtype = ("Craftsdwarfs"
                                if kind == "NestBox"
                                else "Carpenters")
                carpenter = next(
                    (b for b in bldgs.get("list") or []
                     if b.get("type") == "Workshop"
                     and b.get("subtype") == want_subtype),
                    None)
                carpenter_id = (carpenter or {}).get("id")
            except Exception:  # noqa: BLE001 - id is best-effort
                carpenter_id = None
        if make_job is not None and isinstance(carpenter_id, int):
            shop_name = ("Craftsdwarf's"
                         if kind == "NestBox" else "Carpenter's")
            fix = (f"make one first: queue_job job={make_job} at "
                   f"building #{carpenter_id} (the {shop_name} "
                   f"workshop), then place the {kind} once the "
                   f"{item_type} item is in stock")
            if kind == "Cage":
                # A wooden cage cannot jail (r2-16-dungeon);
                # name the metal route in the same breath.
                fix += ("; for a JAIL cage it must be metal: "
                        "manager order MakeCage naming the metal "
                        "(make_metal_cage, 3 bars + 1 fuel at a "
                        "forge)")
        elif make_job is not None:
            shop_name = ("Craftsdwarf's"
                         if kind == "NestBox" else "Carpenter's")
            fix = (f"make one first: build a {shop_name} "
                   f"workshop, then queue_job job={make_job} "
                   f"at it")
        elif kind == "TractionBench":
            fix = ("make one first: a traction bench is built "
                   "at a mechanic's workshop from a table, a "
                   "mechanism and a rope/chain "
                   "(ConstructTractionBench); the harness has "
                   "no queue_job spec for it yet, so place it "
                   "once a TRACTION_BENCH item is in stock")
        elif kind == "Chain":
            fix = ("make one first: manager order MakeChain at a "
                   "forge naming the metal (make_chain), then "
                   "place the Chain once the CHAIN item is in stock")
        else:
            fix = (f"make or obtain a {item_type} item first, "
                   f"then place the {kind}")
        raise _Fail("precondition",
                    f"no {item_type} item in stock to place a {kind} "
                    f"({fix})")
    before = _read_section(client, "buildings", timeout=timeout)
    out = _helper_or_fail(client, "act_furniture.lua",
                          {"kind": kind, "x": pos[0], "y": pos[1],
                           "z": pos[2]},
                          timeout=timeout)
    building_id = out["id"]
    after_place = _read_section(client, "buildings", timeout=timeout)
    placed = next((b for b in after_place.get("list") or []
                   if b.get("id") == building_id), None)
    if placed is None:
        raise _Fail("verification",
                    f"{kind} #{building_id} placed but not found in "
                    f"buildings on re-read")
    done = _wait_construction(client, building_id, build_timeout,
                              timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    base = {"kind": kind, "pos": list(pos), "building_id": building_id}
    if done is None:
        return ActionResult(
            ok=False, action="build_furniture",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count"),
                   "building": placed},
            reason=(f"{kind} #{building_id} placed but construction did "
                    f"not finish within {wait_bound_text(build_timeout)}"),
            error_kind="timeout", took_ms=took_ms, detail=base)
    if done.get("cancelled"):
        return ActionResult(
            ok=False, action="build_furniture",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count")},
            reason=(f"{kind} #{building_id} placed but the game "
                    f"cancelled its construction"
                    f"{_cancel_reason(client, timeout=timeout)}"),
            error_kind="verification", took_ms=took_ms, detail=base)
    return ActionResult(
        ok=True, action="build_furniture",
        before={"building_count": before.get("count")},
        after={"building_count": after_place.get("count"),
               "building": done["building"]},
        reason=(f"{kind} #{building_id} built at "
                f"{done['building'].get('center')}"),
        took_ms=took_ms, detail=base)


#: Construction-material item type probed by build_trap, per
#: trap type (DFHack buildings.lua trap_inputs table,
#: MECHANISMS_AND_SIEGE §10.2): StoneFallTrap, WeaponTrap,
#: CageTrap and Lever each take exactly 1 mechanism as a
#: construction input, and a mechanism is df.item_type.TRAPPARTS
#: — NOT TRAPCOMP (the trap-component type). VG-25: the probe
#: used TRAPCOMP, so every build failed precondition while
#: mechanisms sat in stock (live 2026-11-30: TRAPCOMP total 0 /
#: accessible 0, TRAPPARTS total 6 / accessible 3). WeaponTrap
#: takes a weapon as a second construction input, and the
#: stone / cage of the other types are loaded after
#: construction (LoadStoneTrap / LoadCageTrap) — none of that
#: is probed here: the probe covers the mechanism, the single
#: material filter act_build.lua passes to constructBuilding,
#: and the payload is NOT loaded by this action (see the
#: build_trap docstring). Upright spear traps are not Trap
#: buildings (building_type.Weapon) and never reach the probe.
_TRAP_MECHANISM_ITEM_TYPE: dict[str, str] = {
    "stonefall": "TRAPPARTS",
    "weapon": "TRAPPARTS",
    "cage": "TRAPPARTS",
    "lever": "TRAPPARTS",
}


def ensure_manager_office(client: DFHackClient,
                          build_timeout: float = DEFAULT_BUILD_TIMEOUT,
                          timeout: float = 30.0) -> ActionResult:
    """Make sure the appointed manager has an office.

    With 20+ dwarves the manager must go to his office to
    "validate" each work order before it is acted on (DF wiki,
    Manager page); without an office the orders sit unvalidated
    indefinitely — live 2026-12-04, scratch fort: a SmeltOre and
    a MakeCharcoal order sat for 150 s+ and 13+ game days with a
    manager appointed but no office, and dispatched within ~30 s
    of the office being assigned. The office need only be meager
    (one chair suffices).

    Steps: read the manager's unit id from the nobles probe
    (fails when no manager is appointed — appoint one first with
    ui:appoint_noble); read the rooms (rooms.lua); return ok at
    once when an office is already owned by the manager; else
    assign an unassigned chair (assign_office.lua — the Lua write
    route, is_room + owner_id, verified live 2026-12-04: chair
    #17 reads back "Meager Office"); else make a chair at the
    Carpenter's workshop (queue_job make_chair, wait for the
    CHAIR item), place it on a free tile beside the carpenter's,
    and assign it. Every step is verified by a rooms re-read —
    the action never claims an office the game does not show.
    """
    started = time.monotonic()

    def _fail(msg: str, fix: Optional[str] = None,
              kind: str = "precondition") -> ActionResult:
        return ActionResult(
            ok=False, action="ensure_manager_office", reason=msg,
            error_kind=kind, took_ms=round(
                (time.monotonic() - started) * 1000),
            detail={"manager_id": manager_id}, fix=fix)

    probe = nobles(client, timeout=timeout)
    if not probe.get("ok", False):
        return ActionResult(
            ok=False, action="ensure_manager_office",
            reason=(f"cannot ensure the manager's office: nobles "
                    f"probe failed ({probe.get('error')})"),
            error_kind="transport",
            took_ms=round((time.monotonic() - started) * 1000),
            detail={})
    manager_id: Optional[int] = None
    for entry in (probe.get("nobles") or {}).get(
            "MANAGE_PRODUCTION") or []:
        if isinstance(entry, dict) and entry.get("unit_id") is not None:
            manager_id = int(entry["unit_id"])
            break
    if manager_id is None:
        return ActionResult(
            ok=False, action="ensure_manager_office",
            reason=("cannot ensure the manager's office: no manager "
                    "appointed — manager orders are never worked "
                    "without one"),
            error_kind="precondition",
            took_ms=round((time.monotonic() - started) * 1000),
            detail={},
            fix=("Fix: appoint a manager (ui:appoint_noble), then "
                 "retry."))
    # Below population 20 the manager validates work orders
    # without an office (wiki Position token: MANAGE_PRODUCTION
    # office validation starts at population 20; live scratch
    # 2026-12-14, 7 citizens: PrepareMeal order validated and
    # dispatched with no office, while this action queued a
    # chair, waited 600 ticks, and failed — twice — keeping the
    # planner's office chain armed and burning a decision slot
    # on every fresh fort). An unreadable count (probe predating
    # the field) falls through to ensuring, never to skipping.
    citizens = probe.get("citizens")
    if isinstance(citizens, int) and not isinstance(citizens, bool) \
            and 0 <= citizens < 20:
        return ActionResult(
            ok=True, action="ensure_manager_office",
            before={"manager_id": manager_id},
            after={"manager_id": manager_id,
                   "citizens": citizens,
                   "office_required": False},
            reason=(f"manager #{manager_id} needs no office yet: "
                    f"{citizens} citizens (< 20) — work orders "
                    f"validate without one until population 20"),
            took_ms=round((time.monotonic() - started) * 1000),
            detail={"manager_id": manager_id,
                    "citizens": citizens,
                    "office_required": False})
    rooms = _run_helper(client, "rooms.lua", {}, timeout=timeout)
    if not rooms.get("ok", False):
        return ActionResult(
            ok=False, action="ensure_manager_office",
            reason=(f"cannot ensure the manager's office: rooms "
                    f"probe failed ({rooms.get('error')})"),
            error_kind="transport",
            took_ms=round((time.monotonic() - started) * 1000),
            detail={"manager_id": manager_id})
    room_list = rooms.get("rooms") or []
    for room in room_list:
        if not isinstance(room, dict):
            continue
        if (room.get("is_room") and room.get("owner_id") == manager_id
                and "Office" in str(room.get("description") or "")):
            return ActionResult(
                ok=True, action="ensure_manager_office",
                before={"manager_id": manager_id},
                after={"manager_id": manager_id,
                       "building_id": room.get("building_id"),
                       "description": room.get("description")},
                reason=(f"manager #{manager_id} already has an "
                        f"office (chair #{room.get('building_id')}, "
                        f"{room.get('description')})"),
                took_ms=round((time.monotonic() - started) * 1000),
                detail={"manager_id": manager_id,
                        "building_id": room.get("building_id")})
    # An unassigned chair is the cheap path: assign it.
    for room in room_list:
        if not isinstance(room, dict):
            continue
        if room.get("type") != "Chair":
            continue
        if room.get("is_room"):
            continue
        assigned = _run_helper(
            client, "assign_office.lua",
            {"building_id": room.get("building_id"),
             "unit_id": manager_id}, timeout=timeout)
        if not assigned.get("ok", False):
            continue
        verify = _run_helper(client, "rooms.lua", {}, timeout=timeout)
        for v in verify.get("rooms") or []:
            if (isinstance(v, dict)
                    and v.get("building_id") == room.get("building_id")
                    and v.get("owner_id") == manager_id
                    and "Office" in str(v.get("description") or "")):
                return ActionResult(
                    ok=True, action="ensure_manager_office",
                    before={"manager_id": manager_id},
                    after={"manager_id": manager_id,
                           "building_id": room.get("building_id"),
                           "description": v.get("description")},
                    reason=(f"assigned chair "
                            f"#{room.get('building_id')} as manager "
                            f"#{manager_id}'s office "
                            f"({v.get('description')})"),
                    took_ms=round((time.monotonic() - started) * 1000),
                    detail={"manager_id": manager_id,
                            "building_id": room.get("building_id")})
    # No chair at all: make one at the Carpenter's, place it beside
    # the workshop, and assign it.
    buildings = _read_section(client, "buildings", timeout=timeout)
    carpenter = next(
        (b for b in buildings.get("list") or []
         if isinstance(b, dict) and b.get("type") == "Workshop"
         and b.get("subtype") == "Carpenters"),
        None)
    if carpenter is None:
        return _fail("cannot ensure the manager's office: no chair "
                     "on the fort and no Carpenter's workshop to "
                     "make one at",
                     fix=("Fix: build a Carpenter's workshop, then "
                          "retry."))
    made = queue_job(client, int(carpenter["id"]), "make_chair",
                     count=1)
    if not made.ok:
        return ActionResult(
            ok=False, action="ensure_manager_office",
            reason=(f"cannot ensure the manager's office: making a "
                    f"chair failed — {made.reason}"),
            error_kind=made.error_kind or "precondition",
            took_ms=round((time.monotonic() - started) * 1000),
            detail={"manager_id": manager_id},
            fix=made.fix)
    chair_here = _wait_for_paused(
        client,
        lambda: _chair_accessible(client, timeout),
        build_timeout)
    if not chair_here:
        return _fail("cannot ensure the manager's office: the chair "
                     "was queued but no CHAIR item became available "
                     f"within {wait_bound_text(build_timeout)}",
                     kind="timeout")
    z = carpenter.get("z")
    x1 = carpenter.get("x1")
    y1 = carpenter.get("y1")
    x2 = carpenter.get("x2")
    y2 = carpenter.get("y2")
    if any(v is None for v in (z, x1, y1, x2, y2)):
        return _fail("cannot ensure the manager's office: the "
                     "Carpenter's workshop has no footprint in the "
                     "buildings read, so no tile beside it can be "
                     "chosen for the chair",
                     kind="verification")
    z, x1, y1, x2, y2 = (int(z), int(x1), int(y1), int(x2), int(y2))
    candidates = [(x, y, z)
                  for y in (y1 - 1, y2 + 1)
                  for x in range(x1 - 1, x2 + 2)]
    candidates += [(x, y, z)
                   for x in (x1 - 1, x2 + 1)
                   for y in range(y1, y2 + 1)]
    placed = None
    last_error: Optional[str] = None
    for pos in candidates:
        try:
            placed = build_furniture(client, "Chair", pos,
                                     build_timeout=build_timeout,
                                     timeout=timeout)
            break
        except Exception as exc:  # noqa: BLE001 - try next tile
            last_error = str(exc)
            continue
    if placed is None:
        return _fail("cannot ensure the manager's office: no free "
                     "tile beside the Carpenter's workshop took the "
                     f"chair ({last_error})")
    if not placed.ok:
        return _fail("cannot ensure the manager's office: placing "
                     f"the chair failed — {placed.reason}")
    chair_id = (placed.after or {}).get("building", {}).get("id")
    if not isinstance(chair_id, int):
        chair_id = (placed.detail or {}).get("building_id")
    if not isinstance(chair_id, int):
        return _fail("cannot ensure the manager's office: the chair "
                     "was placed but its building id did not read "
                     "back")
    assigned = _run_helper(
        client, "assign_office.lua",
        {"building_id": chair_id, "unit_id": manager_id},
        timeout=timeout)
    if not assigned.get("ok", False):
        return _fail("cannot ensure the manager's office: assigning "
                     f"chair #{chair_id} failed "
                     f"({assigned.get('error')})",
                     kind="verification")
    verify = _run_helper(client, "rooms.lua", {}, timeout=timeout)
    for v in verify.get("rooms") or []:
        if (isinstance(v, dict) and v.get("building_id") == chair_id
                and v.get("owner_id") == manager_id
                and "Office" in str(v.get("description") or "")):
            return ActionResult(
                ok=True, action="ensure_manager_office",
                before={"manager_id": manager_id},
                after={"manager_id": manager_id,
                       "building_id": chair_id,
                       "description": v.get("description")},
                reason=(f"made and placed chair #{chair_id} and "
                        f"assigned it as manager #{manager_id}'s "
                        f"office ({v.get('description')})"),
                took_ms=round((time.monotonic() - started) * 1000),
                detail={"manager_id": manager_id,
                        "building_id": chair_id})
    return _fail("cannot ensure the manager's office: chair "
                 f"#{chair_id} was assigned but the office did not "
                 "read back on re-read",
                 kind="verification")


def _chair_accessible(client: DFHackClient, timeout: float) -> bool:
    """True when a CHAIR item is accessible (placeable) right now."""
    try:
        probe = _run_helper(client, "probe_material.lua",
                            {"item_type": "CHAIR"}, timeout=timeout)
    except Exception:  # noqa: BLE001 - a failed probe is "not yet"
        return False
    if not probe.get("ok", False):
        return False
    have = probe.get("accessible", 0)
    return isinstance(have, int) and not isinstance(have, bool) \
        and have >= 1


def build_trap(client: DFHackClient, trap_type: str,
               pos: tuple[int, int, int],
               weapons: int = 1,
               build_timeout: float = DEFAULT_BUILD_TIMEOUT,
               timeout: float = 30.0,
               placement: Optional[dict[str, Any]] = None,
               from_pos: Optional[tuple[int, int, int]] = None
               ) -> ActionResult:
    """Place one trap (1x1) and wait for its construction to finish.

    The trap build (TRAPS.md / docs/integrations/INTEGRATION-R2-13.md §2): the design
    comes from traps.design_trap (type, df.trap_type, components),
    the placement from traps.build_params (kind "Trap", the
    df.trap_type name, x/y/z). Mirrors build_furniture: probe the
    1x1 site, probe the construction material, place via
    act_build.lua (type Trap — the subtype lookup is type-aware
    since the R2-13 wiring, df.trap_type for Trap), verify the
    placement, then wait for the ConstructBuilding job to finish,
    then verify the material. The material is assigned DURING
    construction, not at placement (VG-30, live 2026-11-30:
    trap #10 read stage 0 / mat NONE right after placement and
    stage 1 with INORGANIC:SILTSTONE once the construction job
    completed, mechanism #6915 consumed) — so a mat-NONE reading
    at placement is expected and must not fail the build; only a
    build whose construction finishes and STILL has no material
    fails, with that true reason.

    The construction material is a MECHANISM (item type
    TRAPPARTS): every trap needs exactly one. A mechanism is
    df.item_type.TRAPPARTS, NOT TRAPCOMP (the trap-component
    type: weapon-trap parts) — VG-25, proven live 2026-11-30:
    probe_material TRAPCOMP returned total 0 / accessible 0
    while TRAPPARTS returned total 6 / accessible 3, and the
    build had failed precondition with mechanisms in stock.
    The per-type input is _TRAP_MECHANISM_ITEM_TYPE, read off
    DFHack's buildings.lua trap_inputs table
    (MECHANISMS_AND_SIEGE §10.2): every buildable trap type
    takes exactly 1 mechanism as a construction input.
    When none is accessible the action fails precondition —
    a mechanism must be made at a Mechanic's workshop first.
    The make_mechanism JOB TYPE is settled (ConstructMechanisms,
    job type 141, verified live 2026-11-30: the coordinator's
    probe made 3 mechanisms with it); what is NOT wired yet is
    the harness job spec for making one (gap VG-20), so the
    failure names that instead of a queue_job that does not
    exist.

    The payload (stone for a stonefall trap, weapons for a weapon
    trap, a cage for a cage trap) is NOT loaded by this action:
    whether constructBuilding loads it automatically is an open
    question for the live proof (docs/integrations/INTEGRATION-R2-13.md). The trap is
    verified as a Trap building at the pos, not as a loaded trap.
    """
    started = time.monotonic()
    from . import traps
    if trap_type == "lever":
        # A lever is a Trap, not a placement trap type: no
        # design_trap entry exists for it (it is not a defensive
        # trap-line item), so there is no design to build params
        # from. Its df.trap_type name is "Lever" (live-verified
        # 2026-11-30: lever building 8 read Trap/Lever) and it
        # costs 1 mechanism (trap_inputs[Lever]).
        params = {"subtype": "Lever"}
    else:
        try:
            design = traps.design_trap(trap_type, pos, weapons=weapons)
            params = traps.build_params(design)
        except ValueError as exc:
            raise _Fail("precondition", str(exc))
    if len(pos) != 3 or not all(isinstance(v, int) for v in pos):
        raise _Fail("precondition", f"bad pos: {pos!r} (want 3 ints)")
    site = _run_helper(client, "probe_site.lua",
                       {"x": pos[0], "y": pos[1], "z": pos[2],
                        "width": 1, "height": 1,
                        "from_x": from_pos[0] if from_pos else None,
                        "from_y": from_pos[1] if from_pos else None,
                        "from_z": from_pos[2] if from_pos else None},
                       timeout=timeout)
    if not site.get("ok", False):
        raise _Fail("transport",
                    f"site read-back failed: {site.get('error')}")
    if not site.get("free", False):
        problems = site.get("problems") or []
        raise _Fail("precondition",
                    "site not free: " + "; ".join(problems) + ". "
                    + _site_fix_hint(problems) + " "
                    + _alternative_site(client, "trap", 1, 1,
                                        tuple(pos), placement,
                                        from_pos, timeout=timeout))
    # The construction material is a mechanism (TRAPPARTS,
    # _TRAP_MECHANISM_ITEM_TYPE: the trap type's real input
    # from DFHack's trap_inputs table, VG-25). The
    # availability is the ACCESSIBLE count, not the items
    # section's by_type total — the same probe build_workshop
    # uses (see build_furniture).
    mechanism_item_type = _TRAP_MECHANISM_ITEM_TYPE.get(trap_type)
    if mechanism_item_type is None:
        raise _Fail(
            "precondition",
            f"no mechanism input known for trap type "
            f"{trap_type!r} — read it from DFHack's "
            f"buildings.lua trap_inputs table before building")
    probe = _run_helper(client, "probe_material.lua",
                        {"item_type": mechanism_item_type},
                        timeout=timeout)
    if not probe.get("ok", False):
        raise _Fail("transport",
                    f"material probe failed: {probe.get('error')}")
    if probe.get("accessible", 0) < 1:
        raise _Fail(
            "precondition",
            "no mechanism in stock to build a trap — make one first "
            "at a Mechanic's workshop (ConstructMechanisms, job "
            "type 141, verified live 2026-11-30; the harness "
            "make_mechanism job spec is still unwired, gap VG-20)")
    mat = probe
    before = _read_section(client, "buildings", timeout=timeout)
    out = _helper_or_fail(client, "act_build.lua",
                          {"type": "Trap",
                           "subtype": params["subtype"],
                           "x": pos[0], "y": pos[1], "z": pos[2],
                           "width": 1, "height": 1,
                           "mat_type": mat.get("mat_type"),
                           "mat_index": mat.get("mat_index")},
                          timeout=timeout)
    building_id = out["id"]
    after_place = _read_section(client, "buildings", timeout=timeout)
    placed = next((b for b in after_place.get("list") or []
                   if b.get("id") == building_id), None)
    if placed is None:
        raise _Fail("verification",
                    f"trap #{building_id} placed but not found in "
                    f"buildings on re-read")
    if placed.get("type") != "Trap":
        raise _Fail("verification",
                    f"trap #{building_id} placed as "
                    f"{placed.get('type')!r}, not a Trap")
    if trap_type == "lever" and placed.get("trap_type") is not None \
            and placed.get("trap_type") != "Lever":
        raise _Fail("verification",
                    f"lever #{building_id} placed as trap_type "
                    f"{placed.get('trap_type')!r}, not Lever")
    # VG-30: the material is NOT assigned at placement for a trap
    # — constructBuilding places it with mat NONE and the material
    # arrives during construction (live 2026-11-30, trap #10:
    # stage 0 mat NONE at placement, stage 1 with
    # INORGANIC:SILTSTONE after one construction window, mechanism
    # #6915 consumed). So the placement-time probe is recorded,
    # never failed on: mat NONE here is expected, not a broken
    # build. The material is verified AFTER _wait_construction.
    placed_mat = _run_helper(client, "probe_bldg_mat.lua",
                             {"building_id": building_id}, timeout=timeout)
    if not placed_mat.get("ok", False):
        raise _Fail("transport",
                    f"material read-back failed: "
                    f"{placed_mat.get('error')}")
    mat_at_placement = {"mat_type": placed_mat.get("mat_type"),
                        "mat_index": placed_mat.get("mat_index"),
                        "mat_name": placed_mat.get("mat_name")}
    done = _wait_construction(client, building_id, build_timeout,
                              timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    base = {"trap_type": trap_type, "pos": list(pos),
            "building_id": building_id,
            "stage_at_placement": out.get("construction_stage"),
            "mat_at_placement": mat_at_placement}
    if done is None:
        return ActionResult(
            ok=False, action="build_trap",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count"),
                   "building": placed},
            reason=(f"trap #{building_id} placed but construction did "
                    f"not finish within {wait_bound_text(build_timeout)}"),
            error_kind="timeout", took_ms=took_ms, detail=base)
    if done.get("cancelled"):
        return ActionResult(
            ok=False, action="build_trap",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count")},
            reason=(f"trap #{building_id} placed but the game "
                    f"cancelled its construction"
                    f"{_cancel_reason(client, timeout=timeout)}"),
            error_kind="verification", took_ms=took_ms, detail=base)
    # VG-30: verify the material NOW, once construction has run.
    # A build whose construction genuinely brought no material
    # still fails — but with the true reason (construction
    # finished and still no material), not the placement-time
    # "placed with no material" that condemned good builds.
    final_mat = _run_helper(client, "probe_bldg_mat.lua",
                            {"building_id": building_id}, timeout=timeout)
    if not final_mat.get("ok", False):
        raise _Fail("transport",
                    f"material read-back failed: "
                    f"{final_mat.get('error')}")
    final_mat_detail = {"mat_type": final_mat.get("mat_type"),
                        "mat_index": final_mat.get("mat_index"),
                        "mat_name": final_mat.get("mat_name")}
    if final_mat.get("mat_type", -1) in (None, -1):
        return ActionResult(
            ok=False, action="build_trap",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count"),
                   "building": done["building"]},
            reason=(f"trap #{building_id} finished construction with "
                    f"no material (mat NONE) — construction completed "
                    f"without assigning a mechanism; the trap is "
                    f"unusable, remove it and build a fresh one"),
            error_kind="verification",
            took_ms=took_ms,
            detail={**base, **final_mat_detail})
    return ActionResult(
        ok=True, action="build_trap",
        before={"building_count": before.get("count")},
        after={"building_count": after_place.get("count"),
               "building": done["building"]},
        reason=(f"{trap_type} trap #{building_id} built at "
                f"{done['building'].get('center')}"
                + ("" if trap_type == "lever" else
                   " (payload not loaded by this action — see the "
                   "live proof)")),
        took_ms=took_ms, detail={**base, **final_mat_detail})


def build_lever(client: DFHackClient, pos: tuple[int, int, int],
                build_timeout: float = DEFAULT_BUILD_TIMEOUT,
                timeout: float = 30.0,
                placement: Optional[dict[str, Any]] = None,
                from_pos: Optional[tuple[int, int, int]] = None
                ) -> ActionResult:
    """Place one lever (1x1 Trap, subtype Lever) and wait for its
    construction to finish.

    The lever build (LEVER-1 §6.2): trap_inputs[Lever] = 1
    mechanism, via act_build.lua (type Trap — the subtype lookup
    is type-aware since the R2-13 wiring, df.trap_type for Trap,
    not df.workshop_type). A thin wrapper over build_trap's
    "lever" case, so the placement, material probe, verification
    and construction wait are the one trap-build path, not a
    copy: the placed building is verified as a Trap with
    trap_type Lever on the re-read. The result carries
    action "build_lever" (the build_trap result re-wrapped).
    """
    result = build_trap(client, "lever", pos,
                        build_timeout=build_timeout, timeout=timeout,
                        placement=placement, from_pos=from_pos)
    return ActionResult(
        ok=result.ok, action="build_lever",
        before=result.before, after=result.after,
        reason=result.reason, error_kind=result.error_kind,
        detail=result.detail, took_ms=result.took_ms,
        mechanism=result.mechanism, fix=result.fix)


def pull_lever(client: DFHackClient, lever_id: int,
               purpose: Optional[str] = None,
               confirmed: bool = False,
               priority: bool = False,
               timeout: float = 30.0) -> ActionResult:
    """Pull one lever: queue a PullLever job on it.

    The gate is levers.plan_pull, run against the live lever
    record: the pull is refused when the plan is not ok (lever
    identity unverified, a pull already pending, a one-shot
    target without confirmation, no purpose for an unlinked
    pull). The buildings record carries a job COUNT, not job
    types, so a pending pull it cannot see is checked directly
    against the jobs section (a PullLever job at the lever's
    center). The job itself goes through queue_job's
    "pull_lever" JOB_SPECS entry (PullLever, live job_type 149)
    and act_job.lua, which attaches the
    GeneralRefBuildingHolderst ref (lever.rb lever_pull_job)
    — queue_job already supports that ref type, verified by
    reading act_job.lua: it adds the holder ref to every job
    it creates. ``priority`` sets flags.do_now (lever.rb: a
    pull at high priority). ``purpose`` names why an unlinked
    pull is wanted; ``confirmed`` must be True to pull a lever
    linked to a one-shot device (Support, Cage).
    """
    started = time.monotonic()
    from . import levers
    if isinstance(lever_id, bool) or not isinstance(lever_id, int):
        raise _Fail("precondition",
                    f"bad lever_id: {lever_id!r} (want an int)")
    buildings = _read_section(client, "buildings", timeout=timeout)
    lever = next((b for b in buildings.get("list") or []
                  if b.get("id") == lever_id), None)
    if lever is None:
        raise _Fail("precondition", f"no building #{lever_id}")
    try:
        plan = levers.plan_pull(
            lever, purpose=purpose, confirmed=confirmed,
            state={"buildings": buildings})
    except ValueError as exc:
        raise _Fail("precondition", str(exc))
    if not plan["ok"]:
        reason = plan.get("reason") or "pull refused"
        decision = plan.get("decision")
        if decision:
            reason = f"{reason} — {decision}"
        raise _Fail("precondition", reason)
    center = lever.get("center")
    if isinstance(center, (list, tuple)) and len(center) == 3:
        jobs = _read_section(client, "jobs", timeout=timeout)
        for job in jobs.get("list") or []:
            if isinstance(job, dict) \
                    and job.get("type") == "PullLever" \
                    and list(job.get("pos") or []) == list(center):
                raise _Fail(
                    "precondition",
                    "a PullLever job is already queued on this "
                    "lever; wait for it to complete before "
                    "ordering another")
    result = queue_job(client, lever_id, "pull_lever", count=1,
                       timeout=timeout, do_now=priority)
    return ActionResult(
        ok=result.ok, action="pull_lever",
        before=result.before, after=result.after,
        reason=result.reason, error_kind=result.error_kind,
        detail={**result.detail, "lever_id": lever_id,
                "priority": priority,
                "warnings": plan.get("warnings") or []},
        took_ms=round((time.monotonic() - started) * 1000),
        mechanism=result.mechanism, fix=result.fix)


def link_lever(client: DFHackClient, lever_id: int, target_id: int,
               mechanism_ids: Any,
               timeout: float = 30.0) -> ActionResult:
    """Link a lever to one target with the real link job.

    The gate is levers.plan_link, run against the live lever and
    target records with the caller's mechanism ids: the link is
    refused when the plan is not ok (lever identity unverified,
    an unlinkable target, or no mechanism ids supplied — the
    probe block is gone; the route is proven live 2026-11-30,
    job 1301). The job itself is created by act_link_lever.lua
    from levers.link_job_spec (LinkBuildingToTrigger, live
    job_type 148, two TRAPPARTS items with roles LinkToTarget /
    LinkToTrigger, holder + triggertarget refs); a mechanic
    works it. Verification: the returned job id appears in the
    world jobs list. ``mechanism_ids`` is [lever-end,
    target-end]: two free TRAPPARTS item ids, not in a job and
    not in a building (the caller picks them from the items
    section, as the live probe did, #6624/#6632).
    """
    started = time.monotonic()
    from . import levers
    buildings = _read_section(client, "buildings", timeout=timeout)
    blist = buildings.get("list") or []
    lever = next((b for b in blist
                  if b.get("id") == lever_id), None)
    if lever is None:
        raise _Fail("precondition", f"no building #{lever_id}")
    target = next((b for b in blist
                   if b.get("id") == target_id), None)
    if target is None:
        raise _Fail("precondition", f"no building #{target_id}")
    try:
        plan = levers.plan_link(lever, [target],
                                mechanism_ids=mechanism_ids)
    except ValueError as exc:
        raise _Fail("precondition", str(exc))
    if not plan["ok"]:
        reason = plan.get("reason") or "link refused"
        fix = plan.get("fix")
        if fix:
            reason = f"{reason} — {fix}"
        raise _Fail("precondition", reason)
    jobs_before = _read_section(client, "jobs", timeout=timeout)
    out = _helper_or_fail(
        client, "act_link_lever.lua",
        {"lever_id": lever_id, "target_id": target_id,
         "mechanism_ids": list(plan["steps"][0]["kwargs"]
                               ["mechanism_ids"])},
        timeout=timeout)
    job_id = out.get("job_id")
    after = _read_section(client, "jobs", timeout=timeout)
    listed = {j.get("id") for j in after.get("list") or []}
    took_ms = round((time.monotonic() - started) * 1000)
    base = {"lever_id": lever_id, "target_id": target_id,
            "mechanism_ids": list(plan["steps"][0]["kwargs"]
                                  ["mechanism_ids"]),
            "job_id": job_id,
            "spec": plan["steps"][0].get("spec")}
    if not isinstance(job_id, int) or job_id < 0 \
            or job_id not in listed:
        return ActionResult(
            ok=False, action="link_lever",
            before={"job_count": jobs_before.get("count")},
            after={"job_count": after.get("count")},
            reason=(f"link job #{job_id} for lever #{lever_id} "
                    f"-> building #{target_id} not found in the "
                    f"world job list on re-read"),
            error_kind="verification", took_ms=took_ms, detail=base)
    return ActionResult(
        ok=True, action="link_lever",
        before={"job_count": jobs_before.get("count")},
        after={"job_count": after.get("count")},
        reason=(f"linked lever #{lever_id} to building "
                f"#{target_id} (LinkBuildingToTrigger job "
                f"#{job_id}; a mechanic works it)"),
        took_ms=took_ms, detail=base)


#: Stockpile categories (settings.flags names, verified live on a
#: fresh stockpile 2026-11-26; 'ore' shares the stone flag and
#: 'corpses' has no sub-struct of its own — live struct dump
#: 2026-12-12). The action sets the category flag AND populates
#: the category's sub-vectors: flag-only stockpiles accept nothing
#: and spawn no haul jobs (VG-35 attempt 5, live 2026-12-12; see
#: act_stockpile.lua).
STOCKPILE_CATEGORIES: frozenset[str] = frozenset({
    "food", "wood", "stone", "refuse", "furniture", "animals",
    "armor", "bars_blocks", "cloth", "coins", "finished_goods",
    "gems", "leather", "ore", "sheet", "weapons", "ammo", "corpses",
})

#: Activity-zone kinds (zone_flags names, verified live on civzone
#: #9 2026-11-26). The kind flag + zone_flags.active + type
#: ActivityZone is what the action sets.
ZONE_KINDS: frozenset[str] = frozenset({
    "meeting_area", "pen_pasture", "pit_pond", "hospital",
    "animal_training", "fishing", "garbage_dump", "gather",
    "clay", "sand", "water_source",
})


def create_stockpile(client: DFHackClient, category: str,
                     pos: tuple[int, int, int],
                     width: int = 5, height: int = 5,
                     timeout: float = 30.0,
                     placement: Optional[dict[str, Any]] = None,
                     from_pos: Optional[tuple[int, int, int]] = None
                     ) -> ActionResult:
    """Create a stockpile programmatically at a verified site.

    The route (verified live 2026-11-26): dfhack.buildings.
    constructBuilding with type=Stockpile and abstract=true, the
    category flag set on the stockpile's settings and the
    category's sub-vectors populated (flag alone accepts nothing:
    zero haul jobs in 2000+ ticks, VG-35 attempt 5 live
    2026-12-12), then dfhack.job.checkBuildingsNow(). A stockpile
    is abstract — it exists at once, no construction job. The site is verified
    first (probe + reachability); on a site-not-free failure the
    error names a verified alternative site.
    """
    started = time.monotonic()
    category = str(category).strip().lower()
    if category not in STOCKPILE_CATEGORIES:
        raise _Fail("precondition",
                    f"unknown stockpile category {category!r} (choose "
                    f"from {', '.join(sorted(STOCKPILE_CATEGORIES))})")
    if len(pos) != 3 or not all(isinstance(v, int) for v in pos):
        raise _Fail("precondition", f"bad pos: {pos!r} (want 3 ints)")
    if width < 1 or height < 1 or width > 31 or height > 31:
        raise _Fail("precondition",
                    f"bad stockpile size {width}x{height} (want 1..31)")
    site = _run_helper(client, "probe_site.lua",
                       {"x": pos[0], "y": pos[1], "z": pos[2],
                        "width": width, "height": height,
                        "from_x": from_pos[0] if from_pos else None,
                        "from_y": from_pos[1] if from_pos else None,
                        "from_z": from_pos[2] if from_pos else None},
                       timeout=timeout)
    if not site.get("ok", False):
        raise _Fail("transport",
                    f"site read-back failed: {site.get('error')}")
    if not site.get("free", False):
        problems = site.get("problems") or []
        raise _Fail("precondition",
                    "site not free: " + "; ".join(problems) + ". "
                    + _site_fix_hint(problems) + " "
                    + _alternative_site(client, "stockpile", width,
                                        height, tuple(pos), placement,
                                        from_pos, timeout=timeout))
    before = _read_section(client, "buildings", timeout=timeout)
    out = _helper_or_fail(client, "act_stockpile.lua",
                          {"x": pos[0], "y": pos[1], "z": pos[2],
                           "width": width, "height": height,
                           "category": category},
                          timeout=timeout)
    building_id = out["building_id"]
    if out.get("flag_set") is not True \
            or not out.get("settings_populated"):
        raise _Fail("verification",
                    f"stockpile #{building_id} placed but its "
                    f"{category} settings were not populated "
                    f"(flag_set={out.get('flag_set')!r}, "
                    f"settings_populated="
                    f"{out.get('settings_populated')!r}); a "
                    f"flag-only stockpile accepts nothing")
    after_place = _read_section(client, "buildings", timeout=timeout)
    placed = next((b for b in after_place.get("list") or []
                   if b.get("id") == building_id), None)
    if placed is None:
        raise _Fail("verification",
                    f"stockpile #{building_id} placed but not found "
                    f"in buildings on re-read")
    return ActionResult(
        ok=True, action="create_stockpile",
        before={"building_count": before.get("count")},
        after={"building_count": after_place.get("count"),
               "building": placed},
        reason=(f"{category} stockpile #{building_id} created at "
                f"({pos[0]},{pos[1]},{pos[2]}) ({width}x{height})"),
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"category": category, "pos": list(pos),
                "size": [width, height], "building_id": building_id,
                "settings_populated":
                    list(out.get("settings_populated") or []),
                "vector_size": out.get("vector_size")})


def create_zone(client: DFHackClient, zone_type: str,
                pos: tuple[int, int, int],
                width: int = 5, height: int = 5,
                is_pond: bool = False,
                timeout: float = 30.0,
                placement: Optional[dict[str, Any]] = None,
                from_pos: Optional[tuple[int, int, int]] = None
                ) -> ActionResult:
    """Create an activity zone (civzone) programmatically at a
    verified site.

    The route (verified live 2026-11-26): dfhack.buildings.
    constructBuilding with type=Civzone and abstract=true, the
    building's type set to ActivityZone, the kind flag set in
    zone_flags (+ active), then dfhack.job.checkBuildingsNow().
    A civzone is abstract — it exists at once, no construction
    job. The site is verified first; on a site-not-free failure
    the error names a verified alternative site.

    Registration (root-caused live 2026-12-14): constructBuilding
    categorizes by the initial Home type, so the zone must also
    be inserted into world.buildings.other[ACTIVITY_ZONE] — the
    vector the game's zone logic iterates — or it is inert (a
    lua hospital zone hauled no supplies and treated nobody).
    act_zone.lua inserts it and sets the UI defaults (is_room,
    gather_flags, hospital supplies_needed); the read-back
    verifies zone_registered on the buildings section.

    water_source and pit_pond zones do NOT sit on open floor:
    a water source sits on the water itself (ramp/floor tiles
    under a murky pool — the floor site probe refused every
    tile, live 2026-12-14) and a pond (is_pond=true, the
    FillPond bucket route) sits over open space above the
    floor to be muddied. Those two kinds get their own site
    check from probe_irrigation.lua: water_source needs a wet
    water tile in the rect (magma refused), a pond needs every
    tile open space. is_pond on any other kind is refused.
    """
    started = time.monotonic()
    zone_type = str(zone_type).strip().lower()
    if zone_type not in ZONE_KINDS:
        raise _Fail("precondition",
                    f"unknown zone kind {zone_type!r} (choose from "
                    f"{', '.join(sorted(ZONE_KINDS))})")
    if not isinstance(is_pond, bool):
        raise _Fail("precondition",
                    f"is_pond must be true/false, got {is_pond!r}")
    if is_pond and zone_type != "pit_pond":
        raise _Fail("precondition",
                    f"is_pond needs zone_type pit_pond, got "
                    f"{zone_type!r}")
    if len(pos) != 3 or not all(isinstance(v, int) for v in pos):
        raise _Fail("precondition", f"bad pos: {pos!r} (want 3 ints)")
    if width < 1 or height < 1 or width > 31 or height > 31:
        raise _Fail("precondition",
                    f"bad zone size {width}x{height} (want 1..31)")
    if zone_type in ("water_source", "pit_pond"):
        probe = _run_helper(
            client, "probe_irrigation.lua",
            {"x": pos[0], "y": pos[1], "z": pos[2],
             "width": width, "height": height}, timeout=timeout)
        tiles = _irrigation_tiles(probe, width, height)
        if zone_type == "water_source":
            wet = [t for t in tiles
                   if t["flow"] > 0 and not t["liquid"]]
            magma = [t for t in tiles
                     if t["flow"] > 0 and t["liquid"]]
            if magma and not wet:
                raise _Fail(
                    "precondition",
                    "water_source rect holds magma, not water — "
                    "never irrigate or drink from magma; pick a "
                    "water tile")
            if not wet:
                raise _Fail(
                    "precondition",
                    f"water_source rect at {list(pos)} "
                    f"({width}x{height}) holds no water tile — "
                    f"designate it over the pool/river water "
                    f"itself, not the bank")
        elif is_pond:
            solid = [t for t in tiles if t["shape"] != "EMPTY"]
            if solid:
                t = solid[0]
                raise _Fail(
                    "precondition",
                    f"pond tile ({t['x']},{t['y']},{pos[2]}) is "
                    f"{t['shape']}, not open space — a pond zone "
                    f"on a floor cancels FillPond "
                    f"('Inappropriate building'); channel the "
                    f"tile above the floor to be muddied and "
                    f"designate the pond over the hole")
        before = _read_section(client, "buildings",
                               timeout=timeout)
        out = _helper_or_fail(
            client, "act_zone.lua",
            {"x": pos[0], "y": pos[1], "z": pos[2],
             "width": width, "height": height,
             "zone_type": zone_type, "is_pond": is_pond},
            timeout=timeout)
        building_id = out["building_id"]
        if is_pond and out.get("is_pond") is not True:
            raise _Fail(
                "verification",
                f"pond zone #{building_id} placed but is_pond "
                f"did not stick — it would be a pit, and no "
                f"dwarf would fill it")
        after_place = _read_section(client, "buildings",
                                    timeout=timeout)
        placed = next((b for b in after_place.get("list") or []
                       if b.get("id") == building_id), None)
        if placed is None:
            raise _Fail("verification",
                        f"zone #{building_id} placed but not "
                        f"found in buildings on re-read")
        if placed.get("zone_registered") is not True:
            raise _Fail("verification",
                        f"zone #{building_id} placed but not in "
                        f"ACTIVITY_ZONE on re-read "
                        f"(zone_registered="
                        f"{placed.get('zone_registered')!r}) — an "
                        f"unregistered zone is inert")
        return ActionResult(
            ok=True, action="create_zone",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count"),
                   "building": placed},
            reason=(f"{'pond' if is_pond else zone_type} zone "
                    f"#{building_id} created at "
                    f"({pos[0]},{pos[1]},{pos[2]}) "
                    f"({width}x{height})"),
            took_ms=round((time.monotonic() - started) * 1000),
            detail={"zone_type": zone_type, "is_pond": is_pond,
                    "pos": list(pos), "size": [width, height],
                    "building_id": building_id})
    site = _run_helper(client, "probe_site.lua",
                       {"x": pos[0], "y": pos[1], "z": pos[2],
                        "width": width, "height": height,
                        "from_x": from_pos[0] if from_pos else None,
                        "from_y": from_pos[1] if from_pos else None,
                        "from_z": from_pos[2] if from_pos else None},
                       timeout=timeout)
    if not site.get("ok", False):
        raise _Fail("transport",
                    f"site read-back failed: {site.get('error')}")
    if not site.get("free", False):
        problems = site.get("problems") or []
        raise _Fail("precondition",
                    "site not free: " + "; ".join(problems) + ". "
                    + _site_fix_hint(problems) + " "
                    + _alternative_site(client, "zone", width, height,
                                        tuple(pos), placement, from_pos,
                                        timeout=timeout))
    before = _read_section(client, "buildings", timeout=timeout)
    out = _helper_or_fail(client, "act_zone.lua",
                          {"x": pos[0], "y": pos[1], "z": pos[2],
                           "width": width, "height": height,
                           "zone_type": zone_type},
                          timeout=timeout)
    building_id = out["building_id"]
    after_place = _read_section(client, "buildings", timeout=timeout)
    placed = next((b for b in after_place.get("list") or []
                   if b.get("id") == building_id), None)
    if placed is None:
        raise _Fail("verification",
                    f"zone #{building_id} placed but not found in "
                    f"buildings on re-read")
    if placed.get("zone_registered") is not True:
        raise _Fail("verification",
                    f"zone #{building_id} placed but not in "
                    f"ACTIVITY_ZONE on re-read (zone_registered="
                    f"{placed.get('zone_registered')!r}) — an "
                    f"unregistered zone is inert")
    return ActionResult(
        ok=True, action="create_zone",
        before={"building_count": before.get("count")},
        after={"building_count": after_place.get("count"),
               "building": placed},
        reason=(f"{zone_type} zone #{building_id} created at "
                f"({pos[0]},{pos[1]},{pos[2]}) ({width}x{height})"),
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"zone_type": zone_type, "pos": list(pos),
                "size": [width, height], "building_id": building_id})


def _animal_op(client: DFHackClient, action: str, op: str,
               unit_id: int, building_id: Any = None,
               enable: Any = None, mode: Any = None,
               trainer_id: Any = None, owner_id: Any = None,
               timeout: float = 30.0) -> ActionResult:
    """Shared body for the R2-21 animal actions: validate ids,
    run act_animal.lua (which validates in-game state before
    writing and reads back after), shape the result."""
    started = time.monotonic()
    if (not isinstance(unit_id, int)
            or isinstance(unit_id, bool) or unit_id < 0):
        raise _Fail("precondition",
                    f"bad unit_id: {unit_id!r} "
                    f"(want a non-negative int)")
    params: dict[str, Any] = {"op": op, "unit_id": unit_id}
    if op in ("assign_pasture", "assign_cage",
              "assign_restraint") and building_id is None:
        raise _Fail("precondition",
                    f"{op} needs a building_id, got None")
    if building_id is not None:
        if (not isinstance(building_id, int)
                or isinstance(building_id, bool)
                or building_id < 0):
            raise _Fail("precondition",
                        f"bad building_id: {building_id!r} "
                        f"(want a non-negative int)")
        params["building_id"] = building_id
    if enable is not None:
        if not isinstance(enable, bool):
            raise _Fail("precondition",
                        f"enable must be true/false, "
                        f"got {enable!r}")
        params["enable"] = enable
    if mode is not None:
        if mode not in ("war", "hunting", "tame", "none"):
            raise _Fail("precondition",
                        f"mode must be war, hunting, tame or "
                        f"none, got {mode!r}")
        params["mode"] = mode
    if trainer_id is not None:
        if (not isinstance(trainer_id, int)
                or isinstance(trainer_id, bool)
                or trainer_id < -1):
            raise _Fail("precondition",
                        f"bad trainer_id: {trainer_id!r} "
                        f"(want a citizen unit id, or -1/omit "
                        f"for any available trainer)")
        params["trainer_id"] = trainer_id
    if op == "assign_work_animal" and owner_id is None:
        raise _Fail("precondition",
                    "assign_work_animal needs an owner_id "
                    "(the citizen the animal will follow)")
    if owner_id is not None:
        if (not isinstance(owner_id, int)
                or isinstance(owner_id, bool) or owner_id < 0):
            raise _Fail("precondition",
                        f"bad owner_id: {owner_id!r} "
                        f"(want a citizen unit id)")
        params["owner_id"] = owner_id
    out = _helper_or_fail(client, "act_animal.lua", params,
                          timeout=timeout)
    race = str(out.get("race") or "animal").lower()
    if op == "assign_pasture":
        reason = (f"{race} unit_{unit_id} assigned to pasture "
                  f"zone #{out.get('building_id')} "
                  f"({out.get('zone_tiles')} tiles at "
                  f"{out.get('zone_pos')}); a dwarf with the "
                  f"animal-hauling labor leads it there, then "
                  f"it grazes inside the zone")
        before = {"pasture": out.get("before_pasture")}
        after = {"pasture": out.get("building_id")}
    elif op == "unassign_pasture":
        reason = (f"{race} unit_{unit_id} unassigned from "
                  f"pasture (was {out.get('before_pasture')})")
        before = {"pasture": out.get("before_pasture")}
        after = {"pasture": None}
    elif op == "mark_gelding":
        if out.get("marked"):
            reason = (f"{race} unit_{unit_id} marked for "
                      f"gelding; queue_job geld_animal at a "
                      f"farmer's workshop (GELD labor) — gelded "
                      f"males are sterile and calmer")
        else:
            reason = (f"{race} unit_{unit_id} unmarked for "
                      f"gelding")
        before = {"marked_gelding": out.get("before")}
        after = {"marked_gelding": out.get("marked")}
    elif op == "assign_training":
        mode_out = out.get("mode")
        if mode_out == "none":
            reason = (f"{race} unit_{unit_id} training "
                      f"assignment removed (was "
                      f"{out.get('before_mode')})")
        elif mode_out == "tame":
            reason = (f"{race} unit_{unit_id} assigned for "
                      f"taming; an ANIMALTRAIN dwarf brings "
                      f"food to its cage (needs an "
                      f"animal_training zone) and its "
                      f"training_level rises toward tame")
        else:
            reason = (f"{race} unit_{unit_id} assigned for "
                      f"{mode_out} training; an ANIMALTRAIN "
                      f"dwarf trains it in its pasture or an "
                      f"animal_training zone — unpastured and "
                      f"zoneless it stays untrained")
        before = {"training_mode": out.get("before_mode")}
        after = {"training_mode": (
            None if mode_out == "none" else mode_out)}
    elif op == "assign_cage":
        reason = (f"{race} unit_{unit_id} assigned to cage "
                  f"#{out.get('building_id')} at "
                  f"{out.get('cage_pos')}; a HAUL_ANIMALS "
                  f"dwarf leads it in — caged animals do not "
                  f"path, breed or adopt")
        before = {"cage": out.get("before_cage")}
        after = {"cage": out.get("building_id")}
    elif op == "assign_restraint":
        reason = (f"{race} unit_{unit_id} assigned to "
                  f"restraint #{out.get('building_id')} at "
                  f"{out.get('restraint_pos')}; a HAUL_ANIMALS "
                  f"dwarf leads it in and it stays chained "
                  f"there (guard post: it spots ambushers and "
                  f"thieves); pasture cleared"
                  + ("; it is a grazer, so the chain needs "
                     "grass in reach or it starves"
                     if out.get("grazer") else ""))
        before = {"restraint": out.get("before_restraint"),
                  "pasture": out.get("before_pasture")}
        after = {"restraint": out.get("building_id"),
                 "pasture": None}
    elif op == "unassign_restraint":
        reason = (f"{race} unit_{unit_id} unassigned from "
                  f"restraint (was "
                  f"#{out.get('before_restraint')}); a dwarf "
                  f"releases it")
        before = {"restraint": out.get("before_restraint")}
        after = {"restraint": None}
    elif op == "assign_work_animal":
        reason = (f"{race} unit_{unit_id} assigned as work "
                  f"animal to citizen unit_"
                  f"{out.get('owner_id')}; it follows that "
                  f"dwarf (hunting dogs target what the owner "
                  f"targets). IRREVERSIBLE: it cannot be "
                  f"unassigned or caged, only pastured")
        before = {"owner": None,
                  "pasture": out.get("before_pasture")}
        after = {"owner": out.get("owner_id"),
                 "pasture": None}
    elif op == "unassign_cage":
        reason = (f"{race} unit_{unit_id} unassigned from "
                  f"cage (was #{out.get('before_cage')}); a "
                  f"dwarf releases it")
        before = {"cage": out.get("before_cage")}
        after = {"cage": None}
    else:  # mark_slaughter
        if out.get("marked"):
            reason = (f"{race} unit_{unit_id} marked for "
                      f"slaughter; queue_job slaughter_animal "
                      f"at a butcher's shop (BUTCHER labor) to "
                      f"slaughter it (meat, fat, bone, hide); "
                      f"with a built shop the game also queues "
                      f"it itself")
        else:
            reason = (f"{race} unit_{unit_id} unmarked for "
                      f"slaughter")
        before = {"marked_slaughter": out.get("before")}
        after = {"marked_slaughter": out.get("marked")}
    return ActionResult(
        ok=True, action=action, before=before, after=after,
        reason=reason,
        took_ms=round((time.monotonic() - started) * 1000),
        detail={k: out.get(k) for k in
                ("op", "unit_id", "race", "building_id",
                 "before_pasture", "zone_tiles", "zone_pos",
                 "pos", "marked", "mode", "before_mode",
                 "trainer_id", "profession",
                 "training_level", "caged", "before_cage",
                 "cage_pos", "before_restraint", "chained",
                 "grazer", "restraint_pos", "owner_id",
                 "histfig_link_added") if k in out})


def assign_pasture(client: DFHackClient, unit_id: int,
                   building_id: int,
                   timeout: float = 30.0) -> ActionResult:
    """Assign a tame animal to a pen/pasture zone (R2-21).

    Grazers starve without grass (docs/ANIMAL_HUSBANDRY.md
    §2.2); the assignment is the zone's assigned_units entry
    plus the unit's BuildingCivzoneAssigned ref, both written
    and read back by act_animal.lua. A previous pasture is
    replaced. Refuses non-tame units and non-pasture zones.
    """
    return _animal_op(client, "assign_pasture",
                      "assign_pasture", unit_id,
                      building_id=building_id, timeout=timeout)


def unassign_pasture(client: DFHackClient, unit_id: int,
                     timeout: float = 30.0) -> ActionResult:
    """Remove a tame animal's pasture assignment (R2-21)."""
    return _animal_op(client, "unassign_pasture",
                      "unassign_pasture", unit_id,
                      timeout=timeout)


def mark_slaughter(client: DFHackClient, unit_id: int,
                   enable: bool = True,
                   timeout: float = 30.0) -> ActionResult:
    """Mark/unmark a tame animal for slaughter (R2-21).

    Sets flags2.slaughter; the slaughter itself is a
    SlaughterAnimal job at a butcher's shop. Pets are refused
    (the game does not slaughter owned animals).
    """
    return _animal_op(client, "mark_slaughter",
                      "mark_slaughter", unit_id, enable=enable,
                      timeout=timeout)


def mark_gelding(client: DFHackClient, unit_id: int,
                 enable: bool = True,
                 timeout: float = 30.0) -> ActionResult:
    """Mark/unmark a male tame animal for gelding (R2-21).

    Sets flags3.marked_for_gelding; the gelding itself is a
    GeldAnimal job at a farmer's workshop. Females and
    already-gelded animals are refused in-game.
    """
    return _animal_op(client, "mark_gelding",
                      "mark_gelding", unit_id, enable=enable,
                      timeout=timeout)


def assign_training(client: DFHackClient, unit_id: int,
                    mode: str = "war",
                    trainer_id: int | None = None,
                    timeout: float = 30.0) -> ActionResult:
    """Assign an animal for war/hunting training or taming.

    Writes the training_assignments record the Pets/Livestock
    screen writes (R2-21 remainder2, live-proved: a pastured
    dog assigned mode=war became TRAINED_WAR). War/hunting
    need a tame adult of a trainable caste, loose in a
    pasture or animal_training zone, and an ANIMALTRAIN
    holder; tame mode targets a captured wild/partly-trained
    animal (fully wild must be caged). mode=none removes the
    assignment. trainer_id omitted/-1 = any available
    trainer; a named trainer must hold ANIMALTRAIN and is
    then the only dwarf who will train it.
    """
    return _animal_op(client, "assign_training",
                      "assign_training", unit_id, mode=mode,
                      trainer_id=trainer_id, timeout=timeout)


def assign_cage(client: DFHackClient, unit_id: int,
                building_id: int,
                timeout: float = 30.0) -> ActionResult:
    """Assign a tame animal to a built Cage building.

    The cage's assigned_units entry is the assignment the
    game acts on (live 2026-12-13: a HAUL_ANIMALS dwarf
    caged the assigned cat; unassigning released it). Pets
    and grazers are refused (pets cannot be caged; grazers
    starve without grass). Make a cage with queue_job
    make_cage at a carpenter, place it with build_furniture
    kind=Cage.
    """
    return _animal_op(client, "assign_cage", "assign_cage",
                      unit_id, building_id=building_id,
                      timeout=timeout)


def unassign_cage(client: DFHackClient, unit_id: int,
                  timeout: float = 30.0) -> ActionResult:
    """Remove a tame animal's cage assignment (R2-21
    remainder2); a dwarf releases it from the cage."""
    return _animal_op(client, "unassign_cage",
                      "unassign_cage", unit_id,
                      timeout=timeout)


def assign_restraint(client: DFHackClient, unit_id: int,
                     building_id: int,
                     timeout: float = 30.0) -> ActionResult:
    """Assign a tame animal to a built Chain restraint.

    The Chain's assigned unit pointer is the assignment the
    game acts on (live 2026-12-14: a HAUL_ANIMALS dwarf led
    the dog in, chained + flags1.chained set by the game).
    Pasture is cleared first (a pastured dog was led back to
    its pasture and released). Jail restraints and owned
    (pet/work) animals are refused. A trained dog on a
    restraint is a guard post. Build one with build_furniture
    kind=Chain from a chain/rope item.
    """
    return _animal_op(client, "assign_restraint",
                      "assign_restraint", unit_id,
                      building_id=building_id, timeout=timeout)


def unassign_restraint(client: DFHackClient, unit_id: int,
                       timeout: float = 30.0) -> ActionResult:
    """Remove a tame animal's restraint assignment; a dwarf
    releases it from the chain."""
    return _animal_op(client, "unassign_restraint",
                      "unassign_restraint", unit_id,
                      timeout=timeout)


def assign_work_animal(client: DFHackClient, unit_id: int,
                       owner_id: int,
                       timeout: float = 30.0) -> ActionResult:
    """Assign a trained animal to a dwarf as a work animal.

    IRREVERSIBLE, matching the game: there is no unassign.
    The animal must be TRAINED_WAR/TRAINED_HUNTER with no
    owner; the write is its relationship_ids.Pet slot plus
    the histfig pet_owner link (live 2026-12-14: the dog
    followed its owner once pasture was cleared — a pastured
    work dog never follows). Afterwards it cannot be caged
    or slaughtered, only pastured.
    """
    return _animal_op(client, "assign_work_animal",
                      "assign_work_animal", unit_id,
                      owner_id=owner_id, timeout=timeout)


def forbid_clutch(client: DFHackClient, building_id: int,
                  enable: bool = True,
                  timeout: float = 30.0) -> ActionResult:
    """Forbid/unforbid the eggs in a built nest box.

    A forbidden clutch is not collected for food, so a
    fertilized clutch left undisturbed can hatch
    (ANIMAL_HUSBANDRY §6.3). Refuses a non-nest-box building
    and forbidding an empty box; the forbidden count is read
    back after the write.
    """
    started = time.monotonic()
    if (not isinstance(building_id, int)
            or isinstance(building_id, bool)
            or building_id < 0):
        raise _Fail("precondition",
                    f"bad building_id: {building_id!r} "
                    f"(want a non-negative int)")
    if not isinstance(enable, bool):
        raise _Fail("precondition",
                    f"enable must be true/false, got {enable!r}")
    out = _helper_or_fail(
        client, "act_animal.lua",
        {"op": "forbid_clutch", "building_id": building_id,
         "enable": enable},
        timeout=timeout)
    eggs = out.get("eggs")
    if enable:
        reason = (f"clutch in nest box #{building_id} "
                  f"forbidden ({eggs} egg(s)); haulers will "
                  f"not collect it, so a fertilized clutch "
                  f"can hatch — unforbid it if it has not "
                  f"hatched in two seasons")
    else:
        reason = (f"clutch in nest box #{building_id} "
                  f"unforbidden ({eggs} egg(s)); a food "
                  f"hauler can collect it again")
    return ActionResult(
        ok=True, action="forbid_clutch",
        before={"eggs_forbidden": out.get("before_forbidden")},
        after={"eggs_forbidden": out.get("eggs_forbidden")},
        reason=reason,
        took_ms=round((time.monotonic() - started) * 1000),
        detail={k: out.get(k) for k in
                ("building_id", "eggs", "before_forbidden",
                 "eggs_forbidden", "enabled") if k in out})


def set_fertilize(client: DFHackClient, building_id: int,
                  enable: bool = True,
                  timeout: float = 30.0) -> ActionResult:
    """Set/clear a farm plot's seasonal fertilize flag.

    With the flag set, a PLANT-labor dwarf hauls potash bars
    to the plot each season (floor(tiles/4)+1 bars; potash
    from make_potash_from_ash at an ashery) and fertilized
    tiles yield larger harvest stacks. Refuses non-farm-plot
    buildings; the flag is read back after the write.
    """
    started = time.monotonic()
    if (not isinstance(building_id, int)
            or isinstance(building_id, bool)
            or building_id < 0):
        raise _Fail("precondition",
                    f"bad building_id: {building_id!r} "
                    f"(want a non-negative int)")
    if not isinstance(enable, bool):
        raise _Fail("precondition",
                    f"enable must be true/false, got {enable!r}")
    out = _helper_or_fail(
        client, "act_fertilize.lua",
        {"building_id": building_id, "enable": enable},
        timeout=timeout)
    tiles = out.get("tiles")
    cost = (tiles // 4 + 1
            if isinstance(tiles, int)
            and not isinstance(tiles, bool) else None)
    if enable:
        reason = (f"farm plot #{building_id} set to fertilize "
                  f"seasonally ({tiles} tiles, {cost} potash "
                  f"bar(s) per season, current fertilization "
                  f"{out.get('current_fertilization')}/"
                  f"{out.get('max_fertilization')}); a "
                  f"PLANT-labor dwarf hauls the potash "
                  f"(make_potash_from_ash at an ashery)")
    else:
        reason = (f"farm plot #{building_id} seasonal "
                  f"fertilizing off")
    return ActionResult(
        ok=True, action="set_fertilize",
        before={"seasonal_fertilize": out.get("before")},
        after={"seasonal_fertilize": out.get("enabled")},
        reason=reason,
        took_ms=round((time.monotonic() - started) * 1000),
        detail={k: out.get(k) for k in
                ("building_id", "enabled",
                 "current_fertilization",
                 "max_fertilization", "tiles", "pos")
                if k in out})


def _irrigation_tiles(probe: Any, width: int,
                      height: int) -> list[dict[str, Any]]:
    """The validated tile rows of a probe_irrigation payload.

    The probe JSON is untrusted input (Lua over RPC): every row
    must carry the exact fields with the exact types, or the
    caller fails transport — a malformed tile read as dry stone
    could start a pour on a guess. Raises _Fail.
    """
    if not isinstance(probe, dict) or probe.get("ok") is not True:
        err = probe.get("error") if isinstance(probe, dict) \
            else probe
        kind = probe.get("kind") if isinstance(probe, dict) \
            else None
        raise _Fail(kind if kind in ("precondition",)
                    else "transport",
                    f"irrigation probe failed: {err}")
    tiles = probe.get("tiles")
    if not isinstance(tiles, list) \
            or len(tiles) != width * height:
        raise _Fail("transport",
                    f"irrigation probe returned "
                    f"{len(tiles) if isinstance(tiles, list) else tiles!r} "
                    f"tiles for a {width}x{height} rect")
    for t in tiles:
        if not isinstance(t, dict) \
                or not _is_int(t.get("x")) \
                or not _is_int(t.get("y")) \
                or not isinstance(t.get("shape"), str) \
                or not isinstance(t.get("material"), str) \
                or not isinstance(t.get("above_shape"), str) \
                or not _is_int(t.get("flow")) \
                or not 0 <= t["flow"] <= 7 \
                or not _is_int(t.get("mud")) or t["mud"] < 0 \
                or not isinstance(t.get("light"), bool) \
                or not isinstance(t.get("liquid"), bool) \
                or not isinstance(t.get("building"), bool):
            raise _Fail("transport",
                        f"irrigation probe tile malformed: "
                        f"{t!r:.200}")
    return tiles


#: Flood safeguard: pouring stops (pond zone removed at once)
#: when any tile in the rect or its ring reaches this depth.
#: Bucket pours land at 1/7 and spread; 2/7 was the deepest
#: observed under a live brigade (2026-12-14). 3/7 means water
#: is accumulating faster than it spreads/evaporates — that is
#: a flood starting, not irrigation.
IRRIGATION_FLOOD_DEPTH = 3


def irrigate(client: DFHackClient, x: int, y: int, z: int,
             width: int = 3, height: int = 3,
             wait: float = 900.0,
             timeout: float = 30.0) -> ActionResult:
    """Muddy a stone floor rect by bucket brigade (R2-21).

    The route (live 2026-12-14, scratch copy of Zokunthob):
    a 1x1 pond zone (pit_pond + pit_flags.is_pond) over the
    open tile above ONE target tile at a time; dwarves claim
    FillPond, fetch a bucket from the water_source zone, and
    pour. The pour lands at 1/7, spreads, and evaporates,
    leaving mud (material spatter mat_type 12, read directly
    by probe_irrigation.lua). Soil tiles in the rect are
    already farmable and skipped; the action succeeds when
    every stone tile carries mud, so build_farm_plot can then
    build on it at full (non-poor) yield.

    Preconditions, all refused before anything is written,
    each naming the fix: every tile FLOOR of STONE or SOIL
    with no building on it; open space above every stone tile
    still needing mud (channel it first — a pond on the floor
    cancels FillPond "Inappropriate building"); a standable
    pour edge one level up; no magma and no depth >= 2
    already standing; at least one free bucket; an active
    water_source zone holding water (without one FillPond is
    never claimed — 4500 ticks unclaimed live). Already-muddy
    rects succeed idempotently.

    Flood safeguards: one tile pours at a time, the pond zone
    is removed the moment its tile is muddy (and on timeout,
    flood, or error — verified gone, never left pouring
    unattended), and pouring aborts at depth
    IRRIGATION_FLOOD_DEPTH anywhere in the rect or its ring,
    naming the tile and depth. The wait is wall-bounded
    (``wait`` seconds total, burst pattern, reads only while
    paused); a timeout reports mud progress honestly.
    """
    started = time.monotonic()
    for name, v in (("x", x), ("y", y), ("z", z),
                    ("width", width), ("height", height)):
        if not _is_int(v):
            raise _Fail("precondition",
                        f"bad {name}: {v!r} (want an int)")
    if not 1 <= width <= 10 or not 1 <= height <= 10:
        raise _Fail("precondition",
                    f"bad irrigation size {width}x{height} "
                    f"(want 1..10 each — a farm plot is at "
                    f"most 10x10)")
    if not isinstance(wait, (int, float)) \
            or isinstance(wait, bool) or not 10 <= wait <= 3600:
        raise _Fail("precondition",
                    f"bad wait: {wait!r} (want 10..3600 "
                    f"seconds)")
    params = {"x": x, "y": y, "z": z,
              "width": width, "height": height}

    def probe() -> dict[str, Any]:
        return _run_helper(client, "probe_irrigation.lua",
                           params, timeout=timeout)

    first = probe()
    tiles = _irrigation_tiles(first, width, height)
    problems: list[str] = []
    stone = [t for t in tiles
             if t["material"] in ("STONE", "MINERAL")]
    soil = [t for t in tiles if t["material"] == "SOIL"]
    for t in tiles:
        if t["shape"] != "FLOOR":
            problems.append(
                f"tile ({t['x']},{t['y']},{z}) is "
                f"{t['shape']}, not a floor")
        elif t["material"] not in ("STONE", "MINERAL",
                                     "SOIL"):
            problems.append(
                f"tile ({t['x']},{t['y']},{z}) is "
                f"{t['material']} floor — irrigation muddies "
                f"stone; soil needs none")
        if t["building"]:
            problems.append(
                f"tile ({t['x']},{t['y']},{z}) has a building "
                f"on it")
        if t["liquid"] and t["flow"] > 0:
            problems.append(
                f"tile ({t['x']},{t['y']},{z}) holds magma — "
                f"never irrigate with magma, it leaves no mud")
        elif t["flow"] >= 2:
            problems.append(
                f"tile ({t['x']},{t['y']},{z}) already stands "
                f"{t['flow']}/7 deep — let it evaporate or "
                f"drain before pouring more")
    if not stone and not problems:
        problems.append(
            "every tile is soil — soil farms with no "
            "irrigation; build_farm_plot directly")
    dry = [t for t in stone if t["mud"] <= 0]
    for t in dry:
        if t["above_shape"] != "EMPTY":
            problems.append(
                f"tile ({t['x']},{t['y']},{z}) has "
                f"{t['above_shape']} above it, not open space "
                f"— channel the tile above "
                f"({t['x']},{t['y']},{z + 1}) so the pond "
                f"zone can sit over the hole")
    if problems:
        raise _Fail("precondition",
                    "irrigation refused: "
                    + "; ".join(problems[:6]))
    mud_before = len(stone) - len(dry)
    base_detail: dict[str, Any] = {
        "pos": [x, y, z], "size": [width, height],
        "stone_tiles": len(stone), "soil_tiles": len(soil),
        "mud_tiles_before": mud_before}
    if not dry:
        return ActionResult(
            ok=True, action="irrigate",
            before={"mud_tiles": mud_before},
            after={"mud_tiles": len(stone)},
            reason=(f"rect at ({x},{y},{z}) already muddy "
                    f"({len(stone)}/{len(stone)} stone tiles) "
                    f"— build_farm_plot can build on it"),
            took_ms=round((time.monotonic() - started) * 1000),
            detail={**base_detail, "mud_tiles": len(stone),
                    "pours": 0, "zone_ids": []})
    edge = first.get("edge_standable")
    if not _is_int(edge) or edge < 1:
        raise _Fail(
            "precondition",
            f"no standable pour edge one level up around "
            f"({x},{y},{z + 1}) — dwarves need floor beside "
            f"the holes to pour from; dig the room above the "
            f"rect first")
    buckets = first.get("buckets")
    if not _is_int(buckets) or buckets < 1:
        raise _Fail(
            "precondition",
            "no free bucket — the brigade carries water in "
            "buckets; make_bucket at a carpenter's workshop "
            "first")
    sources = first.get("water_sources")
    wet_sources = [s for s in sources
                   if isinstance(s, dict)
                   and _is_int(s.get("wet_tiles"))
                   and s["wet_tiles"] > 0] \
        if isinstance(sources, list) else []
    if not wet_sources:
        raise _Fail(
            "precondition",
            "no active water_source zone holding water — "
            "FillPond is never claimed without one; "
            "create_zone water_source over the pool/river "
            "water itself first")
    deadline = started + wait
    zone_ids: list[int] = []
    pour_jobs: set[int] = set()
    max_flow = max((t["flow"] for t in tiles), default=0)
    mud_now = mud_before
    for target in dry:
        remaining = deadline - time.monotonic()
        if remaining <= 5:
            return ActionResult(
                ok=False, action="irrigate",
                before={"mud_tiles": mud_before},
                after={"mud_tiles": mud_now},
                reason=(f"irrigation timed out after "
                        f"{wait_bound_text(wait)}: "
                        f"{mud_now}/{len(stone)} stone tiles "
                        f"muddy; pond zone removed, nothing "
                        f"left pouring — re-run to continue"),
                error_kind="timeout",
                took_ms=round((time.monotonic() - started)
                              * 1000),
                detail={**base_detail, "mud_tiles": mud_now,
                        "pours": len(pour_jobs),
                        "zone_ids": zone_ids,
                        "max_flow": max_flow})
        out = _helper_or_fail(
            client, "act_irrigation.lua",
            {"op": "create_pond", "x": target["x"],
             "y": target["y"], "z": z + 1}, timeout=timeout)
        zone_id = out.get("building_id")
        if not _is_int(zone_id):
            raise _Fail("transport",
                        f"pond zone create returned no id: "
                        f"{out!r:.200}")
        zone_ids.append(zone_id)
        state: dict[str, Any] = {}

        def predicate(target: dict[str, Any] = target,
                      state: dict[str, Any] = state) -> Any:
            p = probe()
            rows = _irrigation_tiles(p, width, height)
            for jid in p.get("fillpond_jobs") or []:
                if _is_int(jid):
                    pour_jobs.add(jid)
            state["rows"] = rows
            state["ring_max"] = p.get("ring_max_flow") \
                if _is_int(p.get("ring_max_flow")) else 0
            state["ring_wet"] = p.get("ring_wet") or []
            deep = [t for t in rows
                    if t["flow"] >= IRRIGATION_FLOOD_DEPTH]
            if deep or state["ring_max"] \
                    >= IRRIGATION_FLOOD_DEPTH:
                state["flood"] = deep
                return state
            mine = next((t for t in rows
                         if t["x"] == target["x"]
                         and t["y"] == target["y"]), None)
            if mine is not None and mine["mud"] > 0:
                state["muddy"] = mine
                return state
            return None

        try:
            got = _wait_for_paused(
                client, predicate, timeout=remaining,
                burst=1.0, tick_budget=None)
        finally:
            removed = _helper_or_fail(
                client, "act_irrigation.lua",
                {"op": "remove_zone", "building_id": zone_id},
                timeout=timeout)
            if removed.get("ok") is not True:
                raise _Fail(
                    "verification",
                    f"pond zone #{zone_id} could not be "
                    f"removed after pouring at "
                    f"({target['x']},{target['y']},{z}) — "
                    f"it may still be pouring; remove it "
                    f"before anything else")
        rows = state.get("rows") or []
        if rows:
            max_flow = max(max_flow,
                           max(t["flow"] for t in rows),
                           state.get("ring_max") or 0)
            mud_now = sum(1 for t in rows
                          if t["material"] in ("STONE",
                                               "MINERAL")
                          and t["mud"] > 0)
        if state.get("flood") is not None \
                or (state.get("ring_max") or 0) \
                >= IRRIGATION_FLOOD_DEPTH:
            deep = state.get("flood") or []
            where = (f"({deep[0]['x']},{deep[0]['y']},{z}) "
                     f"at {deep[0]['flow']}/7" if deep else
                     f"the ring around the rect at "
                     f"{state.get('ring_max')}/7")
            return ActionResult(
                ok=False, action="irrigate",
                before={"mud_tiles": mud_before},
                after={"mud_tiles": mud_now},
                reason=(f"irrigation aborted: water reached "
                        f"{where} (flood safeguard depth "
                        f"{IRRIGATION_FLOOD_DEPTH}/7); pond "
                        f"zone #{zone_id} removed, "
                        f"{mud_now}/{len(stone)} stone tiles "
                        f"muddy — let it evaporate/drain "
                        f"before re-running"),
                error_kind="verification",
                took_ms=round((time.monotonic() - started)
                              * 1000),
                detail={**base_detail, "mud_tiles": mud_now,
                        "pours": len(pour_jobs),
                        "zone_ids": zone_ids,
                        "max_flow": max_flow})
        if got is None:
            return ActionResult(
                ok=False, action="irrigate",
                before={"mud_tiles": mud_before},
                after={"mud_tiles": mud_now},
                reason=(f"irrigation timed out after "
                        f"{wait_bound_text(wait)}: "
                        f"{mud_now}/{len(stone)} stone tiles "
                        f"muddy (tile ({target['x']},"
                        f"{target['y']},{z}) never muddied — "
                        f"check buckets, the water source, and "
                        f"the pour edge); pond zone removed, "
                        f"nothing left pouring"),
                error_kind="timeout",
                took_ms=round((time.monotonic() - started)
                              * 1000),
                detail={**base_detail, "mud_tiles": mud_now,
                        "pours": len(pour_jobs),
                        "zone_ids": zone_ids,
                        "max_flow": max_flow})
    final = probe()
    rows = _irrigation_tiles(final, width, height)
    mud_now = sum(1 for t in rows
                  if t["material"] in ("STONE", "MINERAL")
                  and t["mud"] > 0)
    max_flow = max(max_flow,
                   max((t["flow"] for t in rows), default=0))
    if mud_now < len(stone):
        raise _Fail(
            "verification",
            f"irrigation poured every dry tile but the final "
            f"read shows {mud_now}/{len(stone)} stone tiles "
            f"muddy — mud read-back disagrees with the pour "
            f"waits")
    return ActionResult(
        ok=True, action="irrigate",
        before={"mud_tiles": mud_before},
        after={"mud_tiles": mud_now},
        reason=(f"irrigated ({x},{y},{z}) {width}x{height}: "
                f"{mud_now}/{len(stone)} stone tiles muddy "
                f"({len(pour_jobs)} FillPond job(s), deepest "
                f"water {max_flow}/7, pond zones removed) — "
                f"build_farm_plot can build on the mud at "
                f"full yield once standing water is <= 1/7"),
        took_ms=round((time.monotonic() - started) * 1000),
        detail={**base_detail, "mud_tiles": mud_now,
                "pours": len(pour_jobs), "zone_ids": zone_ids,
                "max_flow": max_flow,
                "buckets": buckets,
                "water_source_ids": [s.get("id")
                                     for s in wet_sources]})


def set_coffin_burial(client: DFHackClient, building_id: int,
                      allow_citizens: bool = True,
                      allow_pets: bool = False,
                      timeout: float = 30.0) -> ActionResult:
    """Enable one built coffin for burial (G1/VG-37).

    Wiki (Coffin): a built coffin buries nobody until burial
    is enabled for citizens (default) and/or pets; enabling
    auto-assigns it to the next creature in the burial queue,
    and a HAUL_BODY dwarf then hauls the corpse in. In
    0.47.05 this is the tomb room designated from the coffin
    (q-menu), NOT the 50.x tomb zone — create_zone has no
    tomb kind and must not gain one for this.

    UNVERIFIED live: act_coffin.lua writes
    burial_mode.allow_citizens/allow_pets + is_room and
    verifies by read-back inside the helper; this action
    then re-reads the buildings section and requires
    burial_citizens to match. Absent fields fail named
    (precondition, nothing written) — never silent success.
    Idempotent when already enabled as requested.
    """
    started = time.monotonic()
    if (not isinstance(building_id, int)
            or isinstance(building_id, bool)
            or building_id < 0):
        raise _Fail("precondition",
                    f"bad building_id: {building_id!r} "
                    f"(want a non-negative int)")
    for _name, _v in (("allow_citizens", allow_citizens),
                      ("allow_pets", allow_pets)):
        if not isinstance(_v, bool):
            raise _Fail("precondition",
                        f"{_name} must be a bool, got {_v!r}")
    if not allow_citizens and not allow_pets:
        raise _Fail("precondition",
                    "allow_citizens and allow_pets are both "
                    "false: that disables burial entirely, "
                    "which this action refuses to do silently")
    out = _helper_or_fail(
        client, "act_coffin.lua",
        {"building_id": building_id,
         "allow_citizens": allow_citizens,
         "allow_pets": allow_pets},
        timeout=timeout)
    after = _read_section(client, "buildings", timeout=timeout)
    placed = next((b for b in after.get("list") or []
                   if isinstance(b, dict)
                   and b.get("id") == building_id), None)
    took_ms = round((time.monotonic() - started) * 1000)
    if placed is None or placed.get("type") != "Coffin" \
            or placed.get("burial_citizens") is not allow_citizens:
        return ActionResult(
            ok=False, action="set_coffin_burial",
            before={}, after={"building": placed},
            reason=(f"coffin #{building_id} burial not "
                    f"verified on re-read: "
                    f"burial_citizens="
                    f"{(placed or {}).get('burial_citizens')!r} "
                    f"(want {allow_citizens!r}) — the 47.x "
                    f"tomb fields are UNVERIFIED; dump the "
                    f"coffin struct live before retrying"),
            error_kind="verification", took_ms=took_ms,
            detail={"building_id": building_id,
                    "helper": out})
    return ActionResult(
        ok=True, action="set_coffin_burial",
        before={}, after={"building": placed},
        reason=(f"coffin #{building_id} enabled for "
                f"{'citizen' if allow_citizens else 'pet'} "
                f"burial; the burial queue assigns it and a "
                f"HAUL_BODY dwarf hauls the corpse in"),
        took_ms=took_ms,
        detail={"building_id": building_id,
                "allow_citizens": allow_citizens,
                "allow_pets": allow_pets})


def designate_jail(client: DFHackClient, building_id: int,
                   timeout: float = 30.0) -> ActionResult:
    """Designate a built Chain/Cage as a jail cell (R2-16).

    In 0.47.05 a jail cell is a restraint with BOTH is_room
    (room designated from the building) AND flags.justice (the
    q-menu justice toggle), NOT a civzone — the dungeon zone
    is the 50.x form. Room alone downgraded every staged
    prison sentence across ten variants (r2-16-remainder);
    both bits jailed live (r2-16-dungeon: rope Chain, iron
    Cage; a wooden cage with both bits still downgraded —
    cages must be metal). The write is via designate_jail.lua,
    verified by re-reading the buildings section: is_room and
    justice must both read true. Idempotent when already
    designated. A non-restraint building is refused by the
    helper before any write.
    """
    started = time.monotonic()
    if (not isinstance(building_id, int)
            or isinstance(building_id, bool)
            or building_id < 0):
        raise _Fail("precondition",
                    f"bad building_id: {building_id!r} "
                    f"(want a non-negative int)")
    out = _helper_or_fail(
        client, "designate_jail.lua",
        {"building_id": building_id}, timeout=timeout)
    after = _read_section(client, "buildings", timeout=timeout)
    placed = next((b for b in after.get("list") or []
                   if isinstance(b, dict)
                   and b.get("id") == building_id), None)
    took_ms = round((time.monotonic() - started) * 1000)
    if placed is None or placed.get("type") not in ("Chain", "Cage") \
            or placed.get("is_room") is not True \
            or placed.get("justice") is not True:
        return ActionResult(
            ok=False, action="designate_jail",
            before={}, after={"building": placed},
            reason=(f"restraint #{building_id} jail designation "
                    f"not verified on re-read: is_room="
                    f"{(placed or {}).get('is_room')!r} justice="
                    f"{(placed or {}).get('justice')!r} "
                    f"(want both True)"),
            error_kind="verification", took_ms=took_ms,
            detail={"building_id": building_id, "helper": out})
    desc = placed.get("room_desc") or out.get("room_desc") or ""
    return ActionResult(
        ok=True, action="designate_jail",
        before={"is_room": out.get("was_room"),
                "justice": out.get("was_justice")},
        after={"building": placed},
        reason=(f"{placed.get('type')} #{building_id} designated "
                f"as a jail cell"
                + (f" ({desc})" if desc else "")
                + "; sentencing assigns designated restraints "
                  "(live-proven r2-16-dungeon; a Cage must be "
                  "metal — a wooden cage still downgrades)"),
        took_ms=took_ms,
        detail={"building_id": building_id,
                "type": placed.get("type"),
                "room_desc": desc or None,
                "was_room": out.get("was_room"),
            "was_justice": out.get("was_justice")})


#: Well components: item type -> how to make one (named in
#: the precondition failure so the model/planner can act).
WELL_COMPONENTS: dict[str, str] = {
    "BLOCKS": "construct_blocks at the mason (1 stone -> 4)",
    "BUCKET": "make_bucket at the carpenter (1 wood, empty)",
    "CHAIN": "manager order MakeChain (forge: metal bar + fuel)",
    "TRAPPARTS": "construct_mechanisms at the mechanic (1 wood)",
}


def build_well(client: DFHackClient, pos: tuple[int, int, int],
               build_timeout: float = DEFAULT_BUILD_TIMEOUT,
               timeout: float = 30.0) -> ActionResult:
    """Build one well over verified water (R2-12).

    Preconditions, all re-verified here (never trusted from
    the caller): the site is open space / downward slope
    with adjacent floor and a clear column to water >=3/7
    (probe_well_site.lua), and one accessible block, empty
    bucket, chain and mechanism exist (probe_material.lua;
    accessible = not in a building, not reserved, not
    forbidden, bucket empty — live 2026-12-12: forbidden
    chains and a lye bucket both counted before the
    probe_material fix and placed an unbuildable well).
    Placement is constructBuilding type Well with the
    block's material filter (act_well.lua; live job dump:
    TRAPPARTS+CHAIN+BUCKET+BLOCKS, block material bound,
    construction completes). Verification:
    the Well appears in buildings, then its construction job
    clears while it remains. Active/dry is NOT claimed — no
    read-back for it exists yet.
    """
    started = time.monotonic()
    if not (isinstance(pos, (list, tuple)) and len(pos) == 3
            and all(isinstance(v, int)
                    and not isinstance(v, bool) for v in pos)):
        raise _Fail("precondition",
                    f"bad pos: {pos!r} (want 3 ints)")
    site = _run_helper(client, "probe_well_site.lua",
                       {"x": pos[0], "y": pos[1], "z": pos[2]},
                       timeout=timeout)
    if not site.get("ok", False):
        raise _Fail("transport",
                    f"well site read-back failed: "
                    f"{site.get('error')}")
    if not site.get("free", False):
        problems = site.get("problems") or []
        raise _Fail("precondition",
                    "well site not verified: "
                    + "; ".join(str(x) for x in problems))
    block_mat = None
    for item_type, fix in WELL_COMPONENTS.items():
        probe = _run_helper(client, "probe_material.lua",
                            {"item_type": item_type},
                            timeout=timeout)
        if not probe.get("ok", False):
            raise _Fail("transport",
                        f"material probe failed: "
                        f"{probe.get('error')}")
        have = probe.get("accessible", 0)
        if not isinstance(have, int) or isinstance(have, bool):
            raise _Fail("transport",
                        f"material probe malformed for "
                        f"{item_type}: accessible={have!r}")
        if have < 1:
            raise _Fail("precondition",
                        f"no accessible {item_type} for the "
                        f"well — make one first: {fix}")
        if item_type == "BLOCKS":
            block_mat = (probe.get("mat_type"),
                         probe.get("mat_index"))
    before = _read_section(client, "buildings", timeout=timeout)
    out = _helper_or_fail(
        client, "act_well.lua",
        {"x": pos[0], "y": pos[1], "z": pos[2],
         "mat_type": block_mat[0] if block_mat else None,
         "mat_index": block_mat[1] if block_mat else None},
        timeout=timeout)
    building_id = out.get("id")
    if not isinstance(building_id, int) \
            or isinstance(building_id, bool):
        raise _Fail("verification",
                    f"act_well returned malformed id: "
                    f"{building_id!r}")
    after_place = _read_section(client, "buildings",
                                timeout=timeout)
    placed = next((b for b in after_place.get("list") or []
                   if isinstance(b, dict)
                   and b.get("id") == building_id), None)
    if placed is None or placed.get("type") != "Well":
        raise _Fail("verification",
                    f"Well #{building_id} placed but not "
                    f"found as a Well in buildings on re-read")
    done = _wait_construction(client, building_id,
                              build_timeout, timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    base = {"pos": list(pos), "building_id": building_id,
            "water_z": site.get("water_z"),
            "water_depth": site.get("water_depth")}
    if done is None:
        return ActionResult(
            ok=False, action="build_well",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count"),
                   "building": placed},
            reason=(f"Well #{building_id} placed but "
                    f"construction did not finish within "
                    f"{wait_bound_text(build_timeout)}"),
            error_kind="timeout", took_ms=took_ms, detail=base)
    if done.get("cancelled"):
        return ActionResult(
            ok=False, action="build_well",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count")},
            reason=(f"Well #{building_id} placed but the "
                    f"game cancelled its construction"
                    f"{_cancel_reason(client, timeout=timeout)}"),
            error_kind="verification", took_ms=took_ms,
            detail=base)
    return ActionResult(
        ok=True, action="build_well",
        before={"building_count": before.get("count")},
        after={"building_count": after_place.get("count"),
               "building": done["building"]},
        reason=(f"Well #{building_id} built at {list(pos)} "
                f"over water {site.get('water_depth')}/7 at "
                f"z={site.get('water_z')} (active/dry "
                f"read-back UNVERIFIED)"),
        took_ms=took_ms, detail=base)


#: Pump components: (item type, subtype def name or None) ->
#: how to make one (named in the precondition failure).
PUMP_COMPONENTS: dict[tuple[str, Optional[str]], str] = {
    ("BLOCKS", None): "construct_blocks at the mason (1 stone -> 4)",
    ("PIPE_SECTION", None):
        "make_pipe_section at the carpenter (1 wood)",
    ("TRAPCOMP", "corkscrew"):
        "make_corkscrew at the carpenter (1 wood; enormous "
        "corkscrew subtype only — other trap components do "
        "not build a pump)",
}


def build_pump(client: DFHackClient, pos: tuple[int, int, int],
               direction: str,
               build_timeout: float = DEFAULT_BUILD_TIMEOUT,
               timeout: float = 30.0) -> ActionResult:
    """Build one screw pump (R2-12 pumps/reservoirs).

    ``pos`` is the INPUT tile (fluid enters, operator
    stands); ``direction`` is the flow direction. Intake is
    one z below pos-direction, output tile pos+direction,
    discharge pos+2*direction (pumps.py geometry). All
    re-verified here, never trusted from the caller: site
    shape/intake >=2/7/not magma/discharge not wall
    (probe_pump_site.lua), and one accessible block, pipe
    section and enormous corkscrew (probe_material.lua,
    subtype-filtered — a spiked ball is not a corkscrew).
    Placement is constructBuilding type ScrewPump with the
    block's material filter and the From* direction
    (act_pump.lua). Verification: the ScrewPump appears in
    buildings covering input+output tiles, then its
    construction job clears while it remains. Pumping is
    NOT claimed — operate_pump + a depth re-read prove
    water movement, never this return value.
    """
    started = time.monotonic()
    if not (isinstance(pos, (list, tuple)) and len(pos) == 3
            and all(isinstance(v, int)
                    and not isinstance(v, bool) for v in pos)):
        raise _Fail("precondition",
                    f"bad pos: {pos!r} (want 3 ints)")
    if direction not in ("north", "south", "east", "west"):
        raise _Fail("precondition",
                    f"bad direction: {direction!r} (want "
                    f"north/south/east/west, the flow "
                    f"direction from the input tile)")
    site = _run_helper(client, "probe_pump_site.lua",
                       {"x": pos[0], "y": pos[1], "z": pos[2],
                        "direction": direction},
                       timeout=timeout)
    if not site.get("ok", False):
        raise _Fail("transport",
                    f"pump site read-back failed: "
                    f"{site.get('error')}")
    if not site.get("free", False):
        problems = site.get("problems") or []
        raise _Fail("precondition",
                    "pump site not verified: "
                    + "; ".join(str(x) for x in problems))
    block_mat = None
    for (item_type, subtype_name), fix in \
            PUMP_COMPONENTS.items():
        params: dict[str, Any] = {"item_type": item_type}
        if subtype_name is not None:
            params["subtype_name"] = subtype_name
        probe = _run_helper(client, "probe_material.lua",
                            params, timeout=timeout)
        if not probe.get("ok", False):
            raise _Fail("transport",
                        f"material probe failed: "
                        f"{probe.get('error')}")
        have = probe.get("accessible", 0)
        if not isinstance(have, int) or isinstance(have, bool):
            raise _Fail("transport",
                        f"material probe malformed for "
                        f"{item_type}: accessible={have!r}")
        if have < 1:
            label = (f"{item_type} ({subtype_name})"
                     if subtype_name else item_type)
            raise _Fail("precondition",
                        f"no accessible {label} for the "
                        f"pump — make one first: {fix}")
        if item_type == "BLOCKS":
            block_mat = (probe.get("mat_type"),
                         probe.get("mat_index"))
    before = _read_section(client, "buildings", timeout=timeout)
    out = _helper_or_fail(
        client, "act_pump.lua",
        {"mode": "build", "x": pos[0], "y": pos[1],
         "z": pos[2], "direction": direction,
         "mat_type": block_mat[0] if block_mat else None,
         "mat_index": block_mat[1] if block_mat else None},
        timeout=timeout)
    building_id = out.get("id")
    if not isinstance(building_id, int) \
            or isinstance(building_id, bool):
        raise _Fail("verification",
                    f"act_pump returned malformed id: "
                    f"{building_id!r}")
    after_place = _read_section(client, "buildings",
                                timeout=timeout)
    placed = next((b for b in after_place.get("list") or []
                   if isinstance(b, dict)
                   and b.get("id") == building_id), None)
    if placed is None or placed.get("type") != "ScrewPump":
        raise _Fail("verification",
                    f"ScrewPump #{building_id} placed but not "
                    f"found as a ScrewPump in buildings on "
                    f"re-read")
    done = _wait_construction(client, building_id,
                              build_timeout, timeout=timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    base = {"pos": list(pos), "direction": direction,
            "building_id": building_id,
            "intake": site.get("intake"),
            "intake_depth": site.get("intake_depth"),
            "discharge": site.get("discharge"),
            "reservoir_depth": site.get("reservoir_depth"),
            "pump_direction": out.get("direction")}
    if done is None:
        return ActionResult(
            ok=False, action="build_pump",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count"),
                   "building": placed},
            reason=(f"ScrewPump #{building_id} placed but "
                    f"construction did not finish within "
                    f"{wait_bound_text(build_timeout)}"),
            error_kind="timeout", took_ms=took_ms, detail=base)
    if done.get("cancelled"):
        return ActionResult(
            ok=False, action="build_pump",
            before={"building_count": before.get("count")},
            after={"building_count": after_place.get("count")},
            reason=(f"ScrewPump #{building_id} placed but the "
                    f"game cancelled its construction"
                    f"{_cancel_reason(client, timeout=timeout)}"),
            error_kind="verification", took_ms=took_ms,
            detail=base)
    return ActionResult(
        ok=True, action="build_pump",
        before={"building_count": before.get("count")},
        after={"building_count": after_place.get("count"),
               "building": done["building"]},
        reason=(f"ScrewPump #{building_id} built at input "
                f"{list(pos)} pumping {direction} (intake "
                f"{site.get('intake_depth')}/7 below "
                f"{site.get('intake')}, discharge "
                f"{site.get('discharge')}); not pumping yet — "
                f"operate_pump starts manual operation"),
        took_ms=took_ms, detail=base)


def operate_pump(client: DFHackClient, building_id: int,
                 manual: bool = True,
                 timeout: float = 30.0) -> ActionResult:
    """Set a screw pump to manual operation (or stop it).

    Sets building_screw_pumpst.pump_manually (act_pump.lua);
    the game then posts OperatePump jobs for dwarves with
    the OPERATE_PUMP labor. Verification is the flag
    read-back only — water movement is proven by re-reading
    intake/reservoir depths after ticks pass, never claimed
    here. Manual operation generates no power and does not
    run a pump stack.
    """
    started = time.monotonic()
    if not isinstance(building_id, int) \
            or isinstance(building_id, bool):
        raise _Fail("precondition",
                    f"bad building_id: {building_id!r}")
    if not isinstance(manual, bool):
        raise _Fail("precondition",
                    f"manual must be a bool, got {manual!r}")
    out = _helper_or_fail(
        client, "act_pump.lua",
        {"mode": "operate", "building_id": building_id,
         "manual": manual},
        timeout=timeout)
    if out.get("pump_manually") is not manual:
        raise _Fail("verification",
                    f"ScrewPump #{building_id} pump_manually "
                    f"read back {out.get('pump_manually')!r}, "
                    f"want {manual!r}")
    took_ms = round((time.monotonic() - started) * 1000)
    return ActionResult(
        ok=True, action="operate_pump",
        before={}, after={"pump_manually": manual},
        reason=(f"ScrewPump #{building_id} manual operation "
                + ("on — OperatePump jobs post for "
                   "OPERATE_PUMP dwarves" if manual else "off")
                + f" (direction {out.get('direction')}); water "
                f"movement is proven by depth re-reads, not "
                f"by this flag"),
        took_ms=took_ms,
        detail={"building_id": building_id, "manual": manual,
                "pump_direction": out.get("direction")})


def create_burrow(client: DFHackClient, burrow_name: str,
                  rect: tuple[int, int, int, int, int, int],
                  *, assign_all_citizens: bool = False,
                  citizen_ids: Optional[list[int]] = None,
                  limit_workshops: bool = False,
                  timeout: float = 30.0) -> ActionResult:
    """Create a burrow over one rect, optionally assigning
    citizens to it.

    The route (verified live 2026-12-04, scratch fort):
    ``df.burrow:new()`` with the UI-copied defaults (fg 11,
    bg 3, tile 43 '+', limit_workshops as an int), id from
    ``ui.burrows.next_id``, inserted into
    ``df.global.ui.burrows.list``; tiles via
    ``dfhack.burrows.setAssignedTile``, units via
    ``dfhack.burrows.setAssignedUnit``. There is NO suspended
    state in 0.47.05 — a burrow restricts its assigned
    citizens from the moment they are assigned, so a burrow
    created without citizens restricts nobody until citizens
    are assigned or the civilian alert is raised on it. The
    burrow is verified by re-reading the burrows section:
    the named burrow must exist with the expected tile count
    and the expected unit ids. No delete API exists — a
    created burrow stays, empty or not; do not call this to
    "try" a burrow.
    """
    started = time.monotonic()
    burrow_name = str(burrow_name).strip()
    if not burrow_name:
        raise _Fail("precondition", "bad burrow name: want a "
                    "non-empty string")
    if len(rect) != 6 or not all(isinstance(v, int)
                                 and not isinstance(v, bool)
                                 for v in rect):
        raise _Fail("precondition",
                    f"bad rect: {rect!r} (want 6 ints)")
    x0, y0, z0, x1, y1, z1 = rect
    if not (x0 <= x1 and y0 <= y1 and z0 == z1):
        raise _Fail("precondition",
                    f"bad rect: {rect!r} (want x0<=x1, y0<=y1, "
                    f"z0==z1 — one z-level per call)")
    if not isinstance(limit_workshops, bool):
        raise _Fail("precondition",
                    "limit_workshops: want a bool, got "
                    f"{type(limit_workshops).__name__}")
    if not isinstance(assign_all_citizens, bool):
        raise _Fail("precondition",
                    "assign_all_citizens: want a bool, got "
                    f"{type(assign_all_citizens).__name__}")
    if citizen_ids is not None and assign_all_citizens:
        raise _Fail("precondition",
                    "pass citizen_ids or assign_all_citizens, "
                    "not both")
    ids: list[int] = []
    if assign_all_citizens:
        units = _read_section(client, "units", timeout=timeout)
        for citizen in units.get("citizens") or []:
            if isinstance(citizen, dict) and _is_int(
                    citizen.get("id")):
                ids.append(citizen["id"])
    elif citizen_ids is not None:
        if not isinstance(citizen_ids, list) or not all(
                isinstance(v, int) and not isinstance(v, bool)
                for v in citizen_ids):
            raise _Fail("precondition",
                        "citizen_ids: want a list of unit ids")
        ids = list(citizen_ids)
    expected_tiles = (x1 - x0 + 1) * (y1 - y0 + 1)
    before = _read_section(client, "burrows", timeout=timeout)
    out = _helper_or_fail(client, "act_burrow.lua",
                          {"name": burrow_name, "x0": x0, "y0": y0,
                           "z0": z0, "x1": x1, "y1": y1, "z1": z1,
                           "limit_workshops": limit_workshops,
                           "citizen_ids": ids},
                          timeout=timeout)
    burrow_id = out["burrow_id"]
    after = _read_section(client, "burrows", timeout=timeout)
    placed = next((b for b in after.get("burrows") or []
                   if b.get("name") == burrow_name), None)
    if placed is None:
        raise _Fail("verification",
                    f"burrow {burrow_name!r} created (id {burrow_id}) "
                    f"but not found in burrows on re-read")
    if placed.get("tiles") != expected_tiles:
        raise _Fail("verification",
                    f"burrow {burrow_name!r} has "
                    f"{placed.get('tiles')} tiles on re-read, "
                    f"want {expected_tiles}")
    got_units = sorted(placed.get("units") or [])
    if got_units != sorted(ids):
        raise _Fail("verification",
                    f"burrow {burrow_name!r} has units {got_units} on "
                    f"re-read, want {sorted(ids)}")
    return ActionResult(
        ok=True, action="create_burrow",
        before={"burrow_count": len(before.get("burrows") or [])},
        after={"burrow_count": len(after.get("burrows") or []),
               "burrow": placed},
        reason=(f"burrow {burrow_name!r} (id {burrow_id}) created over "
                f"({x0},{y0},{z0})-({x1},{y1},{z1}) "
                f"({expected_tiles} tiles, {len(ids)} citizen(s) "
                f"assigned)"),
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"burrow_name": burrow_name, "burrow_id": burrow_id,
                "rect": list(rect), "tiles": expected_tiles,
                "citizen_ids": ids,
                "limit_workshops": limit_workshops})


def build_wall(client: DFHackClient,
               pos: tuple[int, int, int],
               build_timeout: float = DEFAULT_BUILD_TIMEOUT,
               timeout: float = 30.0) -> ActionResult:
    """Build a constructed wall on one tile and wait for it.

    Material is the nearest accessible wood/boulder/block
    (act_wall.lua); the ConstructBuilding job is worked by a
    citizen with the matching construction labor. Verified
    by the tile ending as a constructed wall/pillar — the
    construction building struct vanishes on completion, so
    the buildings list cannot verify it. An already-walled
    tile is a verified no-op.
    """
    started = time.monotonic()
    if len(pos) != 3 or not all(isinstance(v, int)
                                and not isinstance(v, bool)
                                for v in pos):
        raise _Fail("precondition", f"bad pos: {pos!r} "
                    f"(want 3 ints)")
    x, y, z = pos
    out = _helper_or_fail(client, "act_wall.lua",
                          {"x": x, "y": y, "z": z},
                          timeout=timeout)
    if out.get("already") and out.get("building_id") is None:
        return ActionResult(
            ok=True, action="build_wall",
            before={"shape": out.get("shape")},
            after={"shape": out.get("shape")},
            reason=(f"wall already stands at ({x},{y},{z}) "
                    f"({out.get('shape')})"),
            took_ms=round((time.monotonic() - started) * 1000),
            detail={"pos": [x, y, z], "already": True})

    def _done() -> Any:
        chk = _run_helper(client, "act_wall.lua",
                          {"x": x, "y": y, "z": z,
                           "mode": "check"}, timeout=timeout)
        if chk.get("ok") and chk.get("constructed"):
            return chk
        return None

    done = _wait_for_paused(client, _done, build_timeout)
    if done is None:
        raise _Fail(
            "timeout",
            f"wall at ({x},{y},{z}) placed (building "
            f"#{out.get('building_id')}) but not constructed "
            f"within {wait_bound_text(build_timeout)} — no citizen worked "
            f"the ConstructBuilding job (construction labor / "
            f"material haul)")
    return ActionResult(
        ok=True, action="build_wall",
        before={"shape": out.get("shape")},
        after={"shape": done.get("shape")},
        reason=(f"wall built at ({x},{y},{z}) from "
                f"{out.get('material_type')} "
                f"#{out.get('material_item')} "
                f"({done.get('shape')})"),
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"pos": [x, y, z],
                "building_id": out.get("building_id"),
                "material_type": out.get("material_type"),
                "material_item": out.get("material_item")})


def remove_wall(client: DFHackClient,
                pos: tuple[int, int, int],
                build_timeout: float = DEFAULT_BUILD_TIMEOUT,
                timeout: float = 30.0) -> ActionResult:
    """Designate a constructed wall for removal and wait.

    dfhack.constructions.designateRemove spawns the
    RemoveConstruction job (labor REMOVE_CONSTRUCTION);
    verified by the tile no longer reading as a constructed
    wall/pillar. A tile with no constructed wall is a
    verified no-op. NOTE: a civilian alert burrow that
    excludes the tile blocks the job — lower the alert
    first (stand-down order).
    """
    started = time.monotonic()
    if len(pos) != 3 or not all(isinstance(v, int)
                                and not isinstance(v, bool)
                                for v in pos):
        raise _Fail("precondition", f"bad pos: {pos!r} "
                    f"(want 3 ints)")
    x, y, z = pos
    out = _helper_or_fail(client, "act_wall.lua",
                          {"x": x, "y": y, "z": z,
                           "mode": "remove"}, timeout=timeout)
    if out.get("already"):
        return ActionResult(
            ok=True, action="remove_wall",
            before={"shape": out.get("shape")},
            after={"shape": out.get("shape")},
            reason=(f"no constructed wall at ({x},{y},{z}) "
                    f"({out.get('shape')})"),
            took_ms=round((time.monotonic() - started) * 1000),
            detail={"pos": [x, y, z], "already": True})

    def _done() -> Any:
        chk = _run_helper(client, "act_wall.lua",
                          {"x": x, "y": y, "z": z,
                           "mode": "check"}, timeout=timeout)
        if chk.get("ok") and not chk.get("constructed"):
            return chk
        return None

    done = _wait_for_paused(client, _done, build_timeout)
    if done is None:
        raise _Fail(
            "timeout",
            f"wall at ({x},{y},{z}) designated for removal "
            f"but still standing after {wait_bound_text(build_timeout)} "
            f"(alert burrow excluding the tile, or no "
            f"REMOVE_CONSTRUCTION labor)")
    return ActionResult(
        ok=True, action="remove_wall",
        before={"shape": out.get("shape")},
        after={"shape": done.get("shape")},
        reason=(f"wall removed at ({x},{y},{z}) "
                f"({done.get('shape')})"),
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"pos": [x, y, z]})


def retarget_burrow(client: DFHackClient, burrow_name: str,
                    rect: tuple[int, int, int, int, int, int],
                    *, timeout: float = 30.0) -> ActionResult:
    """Move an existing burrow's tiles to a new rect in place.

    Same burrow id, alert references, and assigned units —
    only the tiles change (act_burrow_retarget.lua clears
    every assigned tile, then assigns the rect). This is
    the route out of a surface Shelter burrow: create_burrow
    refuses duplicate names and there is no delete, so
    without retarget the underground shelter burrow could
    never replace the camp burrow a siege forced first.
    Verified by re-reading the burrows section: the named
    burrow must carry the rect's tile count and bbox.
    """
    started = time.monotonic()
    burrow_name = str(burrow_name).strip()
    if not burrow_name:
        raise _Fail("precondition", "bad burrow name: want a "
                    "non-empty string")
    if len(rect) != 6 or not all(isinstance(v, int)
                                 and not isinstance(v, bool)
                                 for v in rect):
        raise _Fail("precondition",
                    f"bad rect: {rect!r} (want 6 ints)")
    x0, y0, z0, x1, y1, z1 = rect
    if not (x0 <= x1 and y0 <= y1 and z0 == z1):
        raise _Fail("precondition",
                    f"bad rect: {rect!r} (want x0<=x1, y0<=y1, "
                    f"z0==z1 — one z-level per call)")
    expected_tiles = (x1 - x0 + 1) * (y1 - y0 + 1)
    before = _read_section(client, "burrows", timeout=timeout)
    existed = next((b for b in before.get("burrows") or []
                    if isinstance(b, dict)
                    and b.get("name") == burrow_name), None)
    if existed is None:
        raise _Fail("precondition",
                    f"no burrow named {burrow_name!r} to "
                    f"retarget (create_burrow makes one)")
    out = _helper_or_fail(client, "act_burrow_retarget.lua",
                          {"name": burrow_name, "x0": x0,
                           "y0": y0, "z0": z0, "x1": x1,
                           "y1": y1, "z1": z1},
                          timeout=timeout)
    after = _read_section(client, "burrows", timeout=timeout)
    placed = next((b for b in after.get("burrows") or []
                   if isinstance(b, dict)
                   and b.get("name") == burrow_name), None)
    if placed is None:
        raise _Fail("verification",
                    f"burrow {burrow_name!r} retargeted but "
                    f"not found in burrows on re-read")
    if placed.get("tiles") != expected_tiles:
        raise _Fail("verification",
                    f"burrow {burrow_name!r} has "
                    f"{placed.get('tiles')} tiles on re-read, "
                    f"want {expected_tiles}")
    if list(placed.get("bbox") or []) != list(rect):
        raise _Fail("verification",
                    f"burrow {burrow_name!r} bbox "
                    f"{placed.get('bbox')} on re-read, want "
                    f"{list(rect)}")
    return ActionResult(
        ok=True, action="retarget_burrow",
        before={"burrow": existed},
        after={"burrow": placed},
        reason=(f"burrow {burrow_name!r} retargeted to "
                f"({x0},{y0},{z0})-({x1},{y1},{z1}) "
                f"({expected_tiles} tiles, "
                f"{out.get('cleared')} old tiles cleared)"),
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"burrow_name": burrow_name,
                "burrow_id": out.get("burrow_id"),
                "rect": list(rect), "tiles": expected_tiles,
                "cleared": out.get("cleared")})


def set_civilian_alert(client: DFHackClient,
                       burrow_name: Optional[str] = None, *,
                       alert_name: str = "Shelter Alert",
                       timeout: float = 30.0) -> ActionResult:
    """Raise or lower the civilian alert.

    ``burrow_name`` raises the alert on that burrow (all
    civilians are restricted to it, regardless of their
    individual burrow assignments — proven live 2026-12-04:
    with the alert raised an outside dig went unworked for
    1009 ticks while an inside dig completed; with it lowered
    the same tile was dug within 999 ticks). ``None`` lowers
    it back to "Inactive". The alert entry is created on
    first raise by copying the "Inactive" template and is
    reused across raises under ``alert_name``. Verified by
    re-reading the burrows section: the active alert index
    must point at the named entry (raise) or at "Inactive"
    (lower), and the raised entry's burrows must be exactly
    the named burrow.
    """
    started = time.monotonic()
    if burrow_name is not None:
        burrow_name = str(burrow_name).strip()
        if not burrow_name:
            raise _Fail("precondition",
                        "burrow_name: want a non-empty string "
                        "or None to lower the alert")
    alert_name = str(alert_name).strip()
    if not alert_name:
        raise _Fail("precondition", "alert_name: want a "
                    "non-empty string")
    mode = "raise" if burrow_name is not None else "lower"
    out = _helper_or_fail(client, "act_alert.lua",
                          {"mode": mode,
                           "burrow_name": burrow_name,
                           "alert_name": alert_name},
                          timeout=timeout)
    after = _read_section(client, "burrows", timeout=timeout)
    alerts = after.get("alerts") or []
    idx = after.get("civ_alert_idx")
    if not isinstance(idx, int) or not 0 <= idx < len(alerts):
        raise _Fail("verification",
                    f"civilian alert index {idx!r} on re-read is "
                    f"not a valid alert entry")
    entry = alerts[idx]
    if mode == "lower":
        if entry.get("name") != "Inactive" or idx != 0:
            raise _Fail("verification",
                        f"alert not lowered on re-read: index "
                        f"{idx}, entry {entry.get('name')!r}")
        return ActionResult(
            ok=True, action="set_civilian_alert",
            before={}, after={"civ_alert_idx": idx,
                             "alert": entry.get("name")},
            reason="civilian alert lowered (Inactive)",
            took_ms=round((time.monotonic() - started) * 1000),
            detail={"mode": "lower", "civ_alert_idx": idx})
    if entry.get("name") != alert_name:
        raise _Fail("verification",
                    f"alert not raised on re-read: index {idx}, "
                    f"entry {entry.get('name')!r}, want "
                    f"{alert_name!r}")
    burrow_id = out["burrow_id"]
    if list(entry.get("burrows") or []) != [burrow_id]:
        raise _Fail("verification",
                    f"raised alert covers burrows "
                    f"{entry.get('burrows')}, want [{burrow_id}]")
    return ActionResult(
        ok=True, action="set_civilian_alert",
        before={}, after={"civ_alert_idx": idx,
                         "alert": entry.get("name"),
                         "burrow_id": burrow_id},
        reason=(f"civilian alert raised: {alert_name!r} on "
                f"burrow {burrow_name!r} (id {burrow_id}) — all "
                f"civilians restricted to it"),
        took_ms=round((time.monotonic() - started) * 1000),
        detail={"mode": "raise", "alert_name": alert_name,
                "alert_id": out["alert_id"],
                "alert_idx": idx, "civ_alert_idx": idx,
                "burrow_name": burrow_name,
                "burrow_id": burrow_id})


def deconstruct_building(client: DFHackClient, building_id: int,
                         timeout: float = 30.0,
                         wait_timeout: float = 60.0) -> ActionResult:
    """Mark a building for deconstruction and wait until it is gone.

    Verification: the building disappears from the buildings list.
    The footprint's stale occupancy flag is cleared by the helper, so
    the site is reusable immediately (phase-2 finding).
    """
    started = time.monotonic()
    before = _read_section(client, "buildings", timeout=timeout)
    target = next((b for b in before.get("list") or []
                   if b.get("id") == building_id), None)
    if target is None:
        raise _Fail("precondition", f"no building #{building_id}")
    _helper_or_fail(client, "act_deconstruct.lua",
                    {"building_id": building_id}, timeout=timeout)

    def _gone() -> bool:
        cur = _read_section(client, "buildings", timeout=timeout)
        return not any(b.get("id") == building_id
                       for b in cur.get("list") or [])

    gone = _wait_for_paused(client, _gone, wait_timeout)
    took_ms = round((time.monotonic() - started) * 1000)
    after = _read_section(client, "buildings", timeout=timeout)
    if not gone:
        return ActionResult(
            ok=False, action="deconstruct_building",
            before={"building_count": before.get("count")},
            after={"building_count": after.get("count")},
            reason=(f"building #{building_id} marked for deconstruction "
                    f"but still present after {wait_bound_text(wait_timeout)}"),
            error_kind="timeout", took_ms=took_ms,
            detail={"building_id": building_id,
                    "type": target.get("type")})
    return ActionResult(
        ok=True, action="deconstruct_building",
        before={"building_count": before.get("count")},
        after={"building_count": after.get("count")},
        reason=(f"building #{building_id} ({target.get('type')}) "
                f"deconstructed"),
        took_ms=took_ms,
        detail={"building_id": building_id, "type": target.get("type")})


def nobles(client: DFHackClient,
           timeout: float = 30.0) -> dict[str, Any]:
    """Read noble appointments (read-only probe). Returns the raw
    probe result: ``{"ok": true, "nobles": {responsibility: [...]}}``.

    The probe returns each responsibility as a dict keyed by
    assignment id (``{"1": {...}}``, see ui.appoint_noble) — this
    normalizes each to a list of the appointment dicts, sorted by
    assignment id, so callers can iterate appointments directly:
    iterating the raw dict yields its keys ("1", ...), not the
    appointments, and every consumer that iterated it read no
    manager at all (live 2026-12-04: ensure_manager_office
    failed "no manager appointed" with Olon appointed). A list
    value passes through unchanged.
    """
    raw = _run_helper(client, "probe_nobles.lua", {}, timeout=timeout)
    if not isinstance(raw, dict) or not raw.get("ok", False):
        return raw
    inner = raw.get("nobles")
    if not isinstance(inner, dict):
        return raw
    norm: dict[str, Any] = {}
    for key, val in inner.items():
        if isinstance(val, dict):
            def _ikey(k: Any) -> int:
                try:
                    return int(k)
                except (TypeError, ValueError):
                    return 0
            norm[key] = [val[k] for k in sorted(val, key=_ikey)]
        elif isinstance(val, list):
            norm[key] = val
        else:
            norm[key] = []
    out = dict(raw)
    out["nobles"] = norm
    return out


# -- entry point ------------------------------------------------------------

ACTIONS: dict[str, Callable[..., ActionResult]] = {
    "designate_dig": designate_dig,
    "designate_smooth": designate_smooth,
    "designate_engrave": designate_engrave,
    "dig_to_completion": dig_to_completion,
    "designate_chop": designate_chop,
    "designate_gather": designate_gather,
    "manager_order_create": manager_order_create,
    "manager_order_remove": manager_order_remove,
    "build_workshop": build_workshop,
    "build_depot": build_depot,
    "build_trap": build_trap,
    "build_lever": build_lever,
    "pull_lever": pull_lever,
    "link_lever": link_lever,
    "labor_toggle": labor_toggle,
    "queue_job": queue_job,
    "suspend_job": suspend_job,
    "resume_job": resume_job,
    "build_farm_plot": build_farm_plot,
    "set_farm_crop": set_farm_crop,
    "set_kitchen_exclusion": set_kitchen_exclusion,
    "set_item_forbidden": set_item_forbidden,
    "lock_door": lock_door,
    "unlock_door": unlock_door,
    "build_furniture": build_furniture,
    "ensure_manager_office": ensure_manager_office,
    "deconstruct_building": deconstruct_building,
    "create_stockpile": create_stockpile,
    "create_zone": create_zone,
    "assign_pasture": assign_pasture,
    "unassign_pasture": unassign_pasture,
    "mark_slaughter": mark_slaughter,
    "mark_gelding": mark_gelding,
    "assign_training": assign_training,
    "assign_cage": assign_cage,
    "unassign_cage": unassign_cage,
    "assign_restraint": assign_restraint,
    "unassign_restraint": unassign_restraint,
    "assign_work_animal": assign_work_animal,
    "forbid_clutch": forbid_clutch,
    "set_fertilize": set_fertilize,
    "irrigate": irrigate,
    "set_coffin_burial": set_coffin_burial,
    "designate_jail": designate_jail,
    "build_well": build_well,
    "build_pump": build_pump,
    "operate_pump": operate_pump,
    "trade_request_trader": trade_request_trader,
    "trade_move_goods": trade_move_goods,
    "trade_enter": trade_enter,
    "trade_leave": trade_leave,
    "trade_sell": trade_sell,
    "trade_buy": trade_buy,
    "trade_confirm": trade_confirm,
    "appoint_noble": appoint_noble,
    "activate_justice": activate_justice,
    "interrogate": interrogate,
    "create_burrow": create_burrow,
    "retarget_burrow": retarget_burrow,
    "build_wall": build_wall,
    "remove_wall": remove_wall,
    "set_civilian_alert": set_civilian_alert,
}


# -- harness-side memory (verified-sites-and-gather) -----------------------

#: Placement build actions act() substitutes for: a repeat build at
#: a recorded blocked site lands on a verified alternative instead
#: of re-probing the blocked site and failing again.
_PLACEMENT_ACTIONS = frozenset({
    "build_workshop", "build_furniture", "create_stockpile",
    "create_zone", "build_farm_plot",
})


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _pos_tuple(value: Any) -> Optional[tuple[int, int, int]]:
    """A [x, y, z] list/tuple as a 3-tuple of ints, else None.
    Malformed positions fail open (None): the action itself
    raises its precondition — the memory must never crash the
    call on a bad coordinate."""
    if isinstance(value, (list, tuple)) and len(value) == 3 \
            and all(_is_int(v) for v in value):
        return (value[0], value[1], value[2])
    return None


def _box_tuple(value: Any) -> Optional[tuple[int, ...]]:
    """A 6-int box list/tuple, else None (fail open, as above)."""
    if isinstance(value, (list, tuple)) and len(value) == 6 \
            and all(_is_int(v) for v in value):
        return tuple(value)
    return None


def _size_or(value: Any, default: int) -> Optional[int]:
    """A 1..31 size int, the default when absent (None), else
    None."""
    if value is None:
        return default
    return value if _is_int(value) and 1 <= value <= 31 else None


def _placement_target(
        name: str, kwargs: dict[str, Any]
        ) -> Optional[tuple[str, int, int, tuple[int, int, int]]]:
    """(kind, width, height, pos) for a placement build action's
    kwargs, or None when the kwargs do not describe one. The
    workshop kind's footprint comes from WORKSHOP_CATALOG (the
    same table the action reads); furniture is 1x1; stockpile /
    zone default 5x5, farm plots 3x3 — the same defaults the
    actions and the HTTP route use. None is fail-open: the action
    runs as before and raises its own precondition."""
    if name == "build_workshop":
        kind = kwargs.get("kind")
        if not isinstance(kind, str):
            return None
        spec = WORKSHOP_CATALOG.get(kind.strip().lower())
        if spec is None:
            return None
        pos = _pos_tuple(kwargs.get("pos"))
        if pos is None:
            return None
        return ("workshop", spec["width"], spec["height"], pos)
    if name == "build_furniture":
        pos = _pos_tuple(kwargs.get("pos"))
        if pos is None:
            return None
        return ("furniture", 1, 1, pos)
    if name in ("create_stockpile", "create_zone"):
        pos = _pos_tuple(kwargs.get("pos"))
        width = _size_or(kwargs.get("width"), 5)
        height = _size_or(kwargs.get("height"), 5)
        if pos is None or width is None or height is None:
            return None
        return ("stockpile" if name == "create_stockpile" else "zone",
                width, height, pos)
    if name == "build_farm_plot":
        x, y, z = (kwargs.get("x"), kwargs.get("y"), kwargs.get("z"))
        if not all(_is_int(v) for v in (x, y, z)):
            return None
        width = _size_or(kwargs.get("width"), 3)
        height = _size_or(kwargs.get("height"), 3)
        if width is None or height is None:
            return None
        return ("farm_plot", width, height, (x, y, z))
    return None


def _short_block_reason(reason: str) -> str:
    """The problems part of a "site not free: ..." failure, for
    the blocked-sites record — the "Fix:" advice tail and the
    alternative-site text are derived from the problems, not
    part of the block's identity."""
    body = reason
    if body.startswith("site not free: "):
        body = body[len("site not free: "):]
    body = body.split(". Fix:", 1)[0]
    return body.strip()


def act(client: DFHackClient, name: str, **kwargs: Any) -> ActionResult:
    """Run one verified action by name; the daemon's entry point.

    Returns an :class:`ActionResult` — never raises for a failed action.
    Unknown action names raise ValueError (a caller bug, not a game
    state). Transport failures are reported as ``error_kind="transport"``
    with ``ok=False``; the outcome is unknown and the caller must re-read
    state before retrying.

    ``state`` (an observe state, popped from kwargs and NOT forwarded
    to the action) lets a failed action carry its fix (GOAL.md step 5,
    layer 4): the corrective catalog action + what it needs, with the
    current numbers. Without it the result has no fix. The one
    exception is suspend_job's ``known_jobs``: the tick-start job
    ids derived from ``state`` (see :func:`_tick_start_job_ids`),
    forwarded only to that action so a job that existed at collect
    but is gone by execution reports ok "already gone" instead of
    the VG-26 precondition failure. A model-supplied
    ``known_jobs`` kwarg is dropped, never forwarded.
    """
    fn = ACTIONS.get(name)
    if fn is None:
        raise ValueError(
            f"unknown action {name!r} (choose from "
            f"{', '.join(sorted(ACTIONS))})")
    # The observe state, for failure diagnosis only — never forwarded
    # to the action function (it takes only its own parameters).
    # One exception: suspend_job's tick-start job evidence
    # (stale-suspend reclassification) is derived from it below
    # and forwarded as known_jobs, never taken from kwargs.
    state = kwargs.pop("state", None)
    # Daemon-owned evidence (never model-supplied): a decision
    # that smuggles known_jobs in would forge the already-gone
    # evidence, so any caller value is dropped here — the
    # validator strips it too (_DAEMON_KWARGS) — and only the
    # state-derived set ever reaches the action.
    kwargs.pop("known_jobs", None)
    kwargs.pop("known_unit_jobs", None)
    # Placement context (the daemon's verified-site cache + the
    # walkable origin): forwarded only to the actions that accept
    # them (the placement-aware builds). The build actions name a
    # verified alternative site on a site-not-free failure instead
    # of leaving the model to guess.
    placement = kwargs.pop("placement", None)
    from_pos = kwargs.pop("from_pos", None)
    # The planned entrance (the daemon's derived dig site): the
    # §7.2 new-surface gate needs it, and it must come from the
    # daemon, never the model — a model-supplied entrance would
    # bypass the gate. Forwarded only to the actions that accept
    # it (dig_to_completion). The HTTP route sets it from the
    # daemon's cached dig site, overriding any model value.
    entrance = kwargs.pop("entrance", None)
    # The state's buildings list (G3): the dig site check refuses
    # a tile a building stands on, and the planner supplies it
    # from the tick state. Forwarded only to the actions that
    # accept it (dig_to_completion) — a stray value on any other
    # action would raise TypeError instead of running. The HTTP
    # route does NOT set it (the poller's last_state is lite, no
    # buildings) — a model-driven dig runs the check without
    # building data, and the claim watch still reports a game
    # cancel as one (the backstop, not the pre-check).
    buildings = kwargs.pop("buildings", None)
    import inspect
    _extra: dict[str, Any] = {}
    _sig = inspect.signature(fn)
    if "placement" in _sig.parameters:
        _extra["placement"] = placement
    if "from_pos" in _sig.parameters:
        _extra["from_pos"] = from_pos
    if "entrance" in _sig.parameters:
        _extra["entrance"] = entrance
    if "buildings" in _sig.parameters:
        _extra["buildings"] = buildings
    if "known_jobs" in _sig.parameters:
        # Only suspend_job takes it (resume never reclassifies):
        # the tick-start job ids, or None when the state carries
        # no usable jobs list — no evidence, fail closed.
        _extra["known_jobs"] = _tick_start_job_ids(state)
    if "known_unit_jobs" in _sig.parameters:
        # Only suspend_job takes it: the tick-start (unit, job)
        # pairs for the VG-32 stale-race exemption, or None when
        # the state carries no usable units section.
        _extra["known_unit_jobs"] = _tick_start_unit_jobs(state)
    started = time.monotonic()
    # Harness-side memory (verified-sites-and-gather): the
    # daemon's BlockedSites / PickedOutAreas, popped like
    # placement/from_pos and consumed here, never forwarded to
    # the action functions. None (direct callers, offline tests)
    # means the old behaviour: no memory, no substitution, no
    # fail-fast.
    blocked = kwargs.pop("blocked", None)
    picked_out = kwargs.pop("picked_out", None)
    # Picked-out gather fail-fast: a designate_gather on a box
    # the memory says has no shrubs left never touches the game
    # — no probe, no re-mark, not even the pause gate. The
    # snapshot's History section lists the box as picked out, so
    # the model can see it without re-issuing the action.
    # mark=False (unmark) is not fail-fasted: unmarking a
    # picked-out box is a no-op the action itself refuses with
    # its own "no shrubs" precondition.
    _gather_box = (_box_tuple(kwargs.get("box"))
                   if name == "designate_gather" else None)
    _picked_out_hit = False
    if (picked_out is not None and _gather_box is not None
            and kwargs.get("mark", True)):
        try:
            _picked_out_hit = picked_out.lookup(
                _gather_box) is not None
        except (TypeError, ValueError, AttributeError):
            # A broken memory fails open: the action runs as
            # before and its own probe is the ground truth.
            _picked_out_hit = False
    # Read safety (world-model design §8): the whole action runs
    # under the pause-before-read gate. The action's read-backs
    # (_read_section) and probe helpers (_run_helper: probe_site,
    # probe_plants, probe_material, ...) all read game structures,
    # so they must happen while the game is verified paused. The
    # gate pauses first (if running) and restores the entry pause
    # state afterwards; the action's own _wait_for_paused bursts nest
    # inside it (they restore to paused, which is what the gate
    # established). A refused read fails the action as "transport"
    # (outcome unknown), never reads while running.
    # Deferred import: read_safety imports from this module.
    from .read_safety import ReadRefused, paused_read
    # Blocked-site substitution, run inside the pause gate (the
    # fresh-search fallback reads the game): a repeat build at
    # a recorded blocked site is rebuilt at a verified
    # alternative instead of re-probing the blocked site and
    # failing again — the first attempt already failed and named
    # the alternative, and the model retried the blocked site
    # anyway (S2 decisions 768/771/775). The action still
    # probes the alternative before building, so a stale
    # alternative fails the same way and is recorded in turn.
    # ``substitution`` carries the rewrite for the bookkeeping
    # below (the executed site is the substituted one).
    substitution: dict[str, Any] = {}

    def _run() -> ActionResult:
        run_kwargs = kwargs
        if blocked is not None and name in _PLACEMENT_ACTIONS:
            target = _placement_target(name, kwargs)
            if target is not None:
                kind, width, height, pos = target
                try:
                    rec = blocked.lookup(kind, width, height, pos)
                except (TypeError, ValueError, AttributeError):
                    rec = None
                if rec is not None:
                    alt = _verified_alternative(
                        client, kind, width, height, pos,
                        placement, from_pos, blocked=blocked)
                    if alt is not None:
                        alt_pos = tuple(alt["pos"])
                        run_kwargs = dict(kwargs)
                        if name == "build_farm_plot":
                            run_kwargs["x"], run_kwargs["y"], \
                                run_kwargs["z"] = alt_pos
                        else:
                            run_kwargs["pos"] = alt_pos
                        substitution.update({
                            "requested": list(pos),
                            "actual": list(alt_pos),
                            "blocked_reason": _short_block_reason(
                                rec.get("reason") or ""),
                            "why": alt.get("why") or "",
                        })
        return fn(client, **run_kwargs, **_extra)

    if _picked_out_hit:
        result = ActionResult(
            ok=False, action=name,
            reason=(f"gather area {list(_gather_box)} is picked "
                    "out — no shrubs were left there when it was "
                    "last designated. Do not re-designate it; use "
                    "the snapshot's gather box (the richest "
                    "unmarked shrubs) or wait for shrubs to "
                    "regrow."),
            error_kind="precondition",
            took_ms=round((time.monotonic() - started) * 1000),
            detail={"box": list(_gather_box), "picked_out": True})
    else:
        try:
            # Typed ids (typed_ids): the boundary normalises every
            # id kwarg to its bare int — a typed string ("bldg_12")
            # becomes 12, an int passes through unchanged (the
            # planner, the rule engine and the validator-normalised
            # model path all pass ints). A wrong-domain prefix
            # ("job_7" where a building belongs) is a precondition,
            # not a transport failure: it wrote nothing, and the
            # outcome is known. Inside this try so a bad id becomes
            # a precondition ActionResult like any other _Fail,
            # never a raise out of act().
            from .typed_ids import coerce_kwargs
            try:
                kwargs = coerce_kwargs(name, kwargs)
            except ValueError as exc:
                raise _Fail("precondition", str(exc)) from exc
            result = paused_read(client, _run)
        except ReadRefused as exc:
            result = ActionResult(
                ok=False, action=name,
                reason=f"read refused: {exc}",
                error_kind="transport",
                took_ms=round((time.monotonic() - started) * 1000))
        except _Fail as exc:
            # The failure's evidence (the game read-back that
            # made the refusal — VG-32's stale_race flag, the
            # trade reply) rides in detail, where the planner
            # and journal already read structured outcomes.
            result = ActionResult(
                ok=False, action=name, reason=exc.reason,
                error_kind=exc.kind,
                detail=dict(exc.evidence),
                took_ms=round((time.monotonic() - started) * 1000))
        except (DFHackError, ValueError, OSError,
                KeyError, TypeError, IndexError) as exc:
            # Transport failure or a bad read-back: outcome unknown.
            # KeyError / TypeError / IndexError belong here too
            # (2026-11-27, external review Table 5 row 5): a helper
            # that returns ok without an expected key (out["id"],
            # out["building"]) raised KeyError, which escaped act()'s
            # never-raise contract and killed the caller instead of
            # failing the action.
            result = ActionResult(
                ok=False, action=name,
                reason=f"transport failure: {exc}",
                error_kind="transport",
                took_ms=round((time.monotonic() - started) * 1000))
    # Harness-memory bookkeeping (not for the fail-fast above —
    # it never executed, so there is nothing to record). The
    # EXECUTED site is what gets recorded or cleared: a success
    # clears the executed site's record (whatever blocked it is
    # gone), a site-not-free failure records it; a "no shrubs"
    # gather failure records the box as picked out. A broken
    # memory never fails the action (fail open — the result
    # already stands on its own).
    if not _picked_out_hit:
        if blocked is not None and name in _PLACEMENT_ACTIONS:
            _target = _placement_target(name, kwargs)
            if _target is not None:
                _kind, _w, _h, _pos = _target
                if substitution:
                    _pos = tuple(substitution["actual"])
                try:
                    if result.ok:
                        blocked.clear(_kind, _w, _h, _pos)
                    elif result.reason.startswith("site not free:"):
                        blocked.record(
                            _kind, _w, _h, _pos,
                            _short_block_reason(result.reason))
                except (TypeError, ValueError, AttributeError):
                    pass
        if (picked_out is not None and name == "designate_gather"
                and _gather_box is not None
                and kwargs.get("mark", True)):
            # Only the failure records: a success cannot reach
            # here with a live record (the fail-fast above would
            # have fired first). A stale record is cleared by
            # the derivation, not the action — _derive_gather_box
            # and the gather task clear a box their live probe
            # just proved has shrubs.
            try:
                if result.reason.startswith("no shrubs in area"):
                    picked_out.record(_gather_box)
            except (TypeError, ValueError, AttributeError):
                pass
    # Failure diagnosis (GOAL.md step 5, layer 4): a failed action
    # carries its fix (the corrective action + what it needs), so the
    # agent never repeats it with the same approach. No state, no
    # fix — the result stands on its reason alone.
    if not result.ok and state is not None:
        from .diagnose import diagnose_failure
        # The queued job's name (kwargs["job"]) rides along: the
        # action name alone is always "queue_job", so without it
        # diagnose cannot tell a smelt_ore shortage (ore + fuel)
        # from a make_bed one (wood). Other actions carry no
        # "job" kwarg, and diagnose only reads it for queue_job.
        result.fix = diagnose_failure(
            name, result.reason, result.error_kind, state,
            job=kwargs.get("job"))
    # Substitution note: the result says what was asked for and
    # what actually happened, so the decision log shows the
    # redirect instead of a build the model did not order. "used"
    # (not "built") — a substituted workshop build can also land
    # on the VG-34 guard and wait on a pending workshop instead
    # of placing. Runs after the diagnosis so the fix is keyed
    # on the action's own reason.
    if substitution:
        if not isinstance(result.detail, dict):
            result.detail = {}
        result.detail["substituted_from"] = substitution["requested"]
        result.detail["substituted_to"] = substitution["actual"]
        result.detail["blocked_reason"] = \
            substitution["blocked_reason"]
        _req = substitution["requested"]
        _act = substitution["actual"]
        _verb = "used" if result.ok else "tried"
        result.reason = (
            f"Requested site ({_req[0]},{_req[1]},{_req[2]}) was "
            f"blocked ({substitution['blocked_reason']}); "
            f"{_verb} verified alternative "
            f"({_act[0]},{_act[1]},{_act[2]}) instead. "
            f"{result.reason}")
    return result
