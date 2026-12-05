"""Failure diagnosis (GOAL.md step 5, guidance layer 4).

Every cancelled or failed job comes with its cause AND the fix,
not just the game's raw message. The agent never has to guess what
to do next, and it never repeats a failed action with the same
approach — the fix names a different action.

``diagnose_failure`` matches the failure's action + reason against
known causes and returns a fix in plain words: the corrective
catalog action (by name, with parameters), what it needs, and the
current stock of what it needs (from the state the caller already
has). When the cause is unknown, it returns None — no invented
fix, and the caller records the failure as-is so the loop detector
can still see it.

The digging blocker is a first-class diagnosis: the game will not
create Dig jobs from designations in this fort (verified live
2026-11-26), so the fix for a Dig job that never spawns is to NOT
retry the same designation — it will not work.
"""

from __future__ import annotations

from typing import Any, Optional


def _stocks(state: dict[str, Any]) -> dict[str, Any]:
    return state.get("stocks") or {}


def _n(state: dict[str, Any], key: str) -> Optional[int]:
    val = _stocks(state).get(key)
    return val if isinstance(val, int) else None


def _field_brewable(state: dict[str, Any]) -> Optional[int]:
    """Unmarked brewable shrubs in the field, as the daemon's live
    shrub probe counted them (state["gather_brewable_unmarked"],
    stamped by _planner_tick after _derive_gather_box). None when
    no probe has run — unknown, never zero."""
    val = state.get("gather_brewable_unmarked")
    return val if isinstance(val, int) and not isinstance(val, bool) \
        else None


def diagnose_failure(action: str, reason: str,
                     error_kind: Optional[str],
                     state: dict[str, Any]) -> Optional[str]:
    """The fix for a failed action, in plain words, or None when
    the cause is not recognised. ``state`` is the observe state the
    caller already has (stocks for the numbers)."""
    reason_l = (reason or "").lower()
    action_l = (action or "").lower()
    wood = _n(state, "wood_units")
    wood_txt = f"Wood: {wood}." if wood is not None else ""
    drink = _n(state, "drink_units")
    food = _n(state, "food_units")

    # queue_job brew/cook failures arrive as action "queue_job"
    # with a material-shortage reason — the build/make/queue
    # branch below would answer "chop a tree (action chop) for
    # wood, or dig for stone" to a plants shortage (scratch
    # decision 15, tick 14966: "cannot queue brew x6 ... material
    # shortage — need 12 in total (1 brewable plant each), have
    # 11 ... have 9 [stacks]" got the wood/stone tail). The
    # reason names the material, so route on it before the
    # generic branch ever sees it. A barrel shortage on a brew
    # is the make_barrel fix, not a gather; a cook shortage is
    # gather/butcher for ingredients. A genuine wood/material
    # shortage (no brewable/cook/barrel signal) still falls
    # through to the wood/stone tail below.
    if action_l in ("queue_job", "brew") and "brewable" in reason_l:
        field = _field_brewable(state)
        stacks = _n(state, "brewable_stacks")
        stock_txt = (f" You have {stacks} brewable plant stacks "
                     f"in stock." if stacks is not None else "")
        field_txt = (f" — {field} brewable shrubs are still "
                     f"ungathered in the field"
                     if field is not None else "")
        return ("Fix: gather plants first (action designate_gather "
                "on a shrub-rich box — needs a dwarf with the "
                f"HERBALIST labor){field_txt}. Brewing needs 1 "
                f"brewable plant stack per batch.{stock_txt}")
    if (action_l in ("queue_job", "brew")
            and "brew" in reason_l and "barrel" in reason_l):
        return ("Fix: queue make_barrel at the carpenter "
                "(action queue_job, job make_barrel). "
                f"Needs 1 wood. {wood_txt}")
    if (action_l == "queue_job" and "cook" in reason_l
            and ("material" in reason_l
                 or "ingredient" in reason_l)):
        return ("Fix: gather plants or butcher an animal for "
                f"ingredients. Food: {food}.")

    # Brewing (the fort's most common failure: the drink chain).
    if "brew" in action_l:
        if "barrel" in reason_l:
            return ("Fix: queue make_barrel at the carpenter "
                    "(action queue_job, job make_barrel). "
                    f"Needs 1 wood. {wood_txt}")
        if "plant" in reason_l or "brewable" in reason_l:
            return ("Fix: gather plants (action designate_gather) "
                    "or plant a farm plot and grow plump helmets. "
                    "Brewing needs 1 brewable plant per batch.")
        if "still" in reason_l:
            return ("Fix: build a still (action build, workshop "
                    f"Still). Needs 1 wood. {wood_txt}")
        if "no drink" in reason_l or "drink" in reason_l:
            return ("Fix: brew drink (action brew) — but first "
                    "check the chain: a still, an empty barrel, "
                    "and a brewable plant. "
                    f"Drink: {drink}. {wood_txt}")
    # Digging.
    if "dig" in action_l:
        if "cancelled" in reason_l:
            # G3 (S1, 2026-12-02): the game cancelled the claimed
            # dig — the site is wrong (a building stands on the
            # tile, or the tile is not diggable), not the miner.
            # Re-designating the same tile repeats the cancel.
            return ("Fix: pick a different site — the game "
                    "cancelled the dig (a building stands on the "
                    "tile, or the tile is not diggable). Do not "
                    "re-designate the same tile; derive a new site "
                    "with digging.derive_dig_site.")
        if "reach" in reason_l or "unreachable" in reason_l:
            return ("Fix: pick a different site — this one has no "
                    "dwarf able to dig it (no floor to stand on, or "
                    "no reachable area). Use digging.derive_dig_site "
                    "for a site on the Surface near the fort centre.")
        if "job" in reason_l and ("spawn" in reason_l
                                  or "did not" in reason_l
                                  or "timeout" in reason_l):
            # Digging works since f0e8617 (the designation sets the
            # map-block flag and the wait covers the job type the
            # mode creates). A job that never spawns now means the
            # site or the miner is wrong, not a game blocker.
            return ("Fix: the designation did not become a job. "
                    "Check the site (a down-stair needs a FLOOR a "
                    "dwarf can stand on; the tile must be reachable) "
                    "and that a dwarf has the MINER labor and a pick, "
                    "then retry with a verified site from "
                    "digging.derive_dig_site.")
        if "shape" in reason_l or "valid shape" in reason_l:
            return ("Fix: a down-stair/channel is dug through a "
                    "FLOOR (the ground surface), a regular dig or "
                    "up-stair into a WALL. Pick a tile of the right "
                    "shape for the mode.")
        if "hazard" in reason_l or "magma" in reason_l \
                or "aquifer" in reason_l or "water" in reason_l:
            return ("Fix: pick a different site — this one would "
                    "hit magma, an aquifer, or water. Check the "
                    "column (/v1/column) before designating.")
    # Building / furniture.
    if "build" in action_l or "make" in action_l or "queue" in action_l:
        if "wood" in reason_l or "material" in reason_l:
            return ("Fix: chop a tree (action chop) for wood, or "
                    f"dig for stone. {wood_txt}")
        if "bed" in reason_l:
            return ("Fix: make a bed at the carpenter (action "
                    f"queue_job, job make_bed). {wood_txt}")
        if "barrel" in reason_l:
            return ("Fix: queue make_barrel at the carpenter "
                    f"(action queue_job, job make_barrel). "
                    f"Needs 1 wood. {wood_txt}")
        if "bucket" in reason_l:
            return ("Fix: queue make_bucket at the carpenter "
                    f"(action queue_job, job make_bucket). "
                    f"Needs 1 wood. {wood_txt}")
    # Gathering / farming.
    if "gather" in action_l or "farm" in action_l:
        if "plant" in reason_l or "no " in reason_l:
            return ("Fix: gather in a different area (the plants "
                    "here are picked out), or plant a farm plot "
                    "(action build, workshop FarmPlot) and grow "
                    "your own.")
    # Cooking.
    if "cook" in action_l:
        if "food" in reason_l or "ingredient" in reason_l:
            return ("Fix: gather plants or butcher an animal for "
                    f"ingredients. Food: {food}.")
    # Kitchen exclusions (VG-52): the key is read from a live PLANT
    # item of the species — with no plant in stock there is nothing
    # to exclude, and an unknown plant raw id is a typo, not a game
    # state.
    if "kitchen" in action_l:
        if "no plant item" in reason_l or "in stock" in reason_l:
            return ("Fix: gather or grow the plant first — the "
                    "exclusion key is read from a live PLANT item "
                    "in stock, and there is none. Brewing/eating "
                    "the plant produces its seeds; gather it "
                    "(action designate_gather) or plant a farm "
                    "plot.")
        if "unknown plant" in reason_l:
            return ("Fix: check the plant raw id (e.g. "
                    "MUSHROOM_HELMET_PLUMP) — the kitchen action "
                    "takes the raw id, not a display name.")
    # Chopping.
    if "chop" in action_l:
        # The trees were marked but no FellTree job appeared
        # (live, info-track scratch proof on Udibendok
        # region5-00239-06-10: the marking set, the verification
        # failed, and this branch answered "there is no tree
        # here" — the trees were there, marked). Marking
        # designates trees for felling; it does not fell them,
        # and a missing FellTree job means no woodcutter with an
        # axe took the work, not that the area is treeless.
        if "designation set" in reason_l:
            return ("Fix: the trees are marked for felling but no "
                    "FellTree job appeared — check a dwarf has the "
                    "Wood Cutting labor and an axe, and that the "
                    "trees are reachable. Do not re-mark the same "
                    "area, and do not pick a different area for "
                    "lack of trees: the trees are here.")
        if "marking not verified" in reason_l:
            if "wanted 0 of" in reason_l:
                # The unmark path: the probe found the trees and
                # the clear did not verify — the designation did
                # not clear, not the trees vanished.
                return ("Fix: the unmarking did not take — re-read "
                        "the state and retry the same area; the "
                        "trees are there, the designation just did "
                        "not clear. Do not pick a different area "
                        "for lack of trees.")
            return ("Fix: the marking did not take — re-read the "
                    "state and retry the same area; the trees are "
                    "there, the designation just did not stick. "
                    "Do not pick a different area for lack of "
                    "trees.")
        if "no trees in area" in reason_l:
            return ("Fix: pick a different area — there is no tree "
                    "here. Use the slice (/v1/slice) to find one.")
        # Any other chop failure (e.g. the postcondition's
        # "expected FellTree jobs to appear") does not say
        # whether trees are present, so no claim about them is
        # made here — it falls through to the generic
        # timeout/verification fix below.
    # VG-23: suspend/resume a job by id. A job that finished or
    # was cancelled between the before-read and the write is gone:
    # decide again next tick from a fresh state, never retry the
    # same id blindly. VG-26: the same fix covers the stale race
    # (the dwarf moved on to another job, went idle, or is gone —
    # the "stale suspend (VG-26 race)" text names it).
    if action_l in ("suspend_job", "resume_job"):
        if "no job" in reason_l or "vg-26 race" in reason_l:
            return ("Fix: the job finished, was cancelled, or was "
                    "never there — decide again next tick from a "
                    "fresh state; do not retry the same job id "
                    "blindly.")
    # A timeout / verification failure with no recognised cause:
    # say what to do (re-read state, do not blindly retry).
    if error_kind in ("timeout", "verification"):
        return ("Fix: re-read the state before retrying — the "
                "outcome is unknown, and blindly repeating the "
                "same action can repeat the same failure.")
    return None
