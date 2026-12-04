"""Prerequisite chains: a multi-step plan that actually completes.

Live S2, 2026-12-03: decisions 767 and 772 both failed with "no
accessible material for a mason workshop (needs 1 stone
(boulder)) — dig stone first". Stone is 0. The model still has
not dug. It wants the workshop for the ghost's memorial slab and
keeps retrying the build instead of doing the prerequisite — the
Fix guidance in the failure text is NOT sticking, so more prose
does not change its behaviour.

This module is the harness-side machinery instead: before a
build or queue decision executes, the Planner checks whether its
material is on hand (the action layer's own tables in
:mod:`dfagent_harness.materials` — the same check the fail-fast
would run). When the missing material is stone, and stone is
known 0, the decision is REPLACED with the dig that produces
the stone (:func:`stone_dig.next_dig_plan` — the §5 dig plan,
shallow or deep), and the build retries once stone is in stock.
When the dig itself cannot run (no derived site, no able miner,
no pick), the build is HELD with the hold reason named instead
of executing a doomed build.

Scope: the mason-workshop-for-memorial-slab chain end to end
(dig stone -> build mason workshop -> make slab). The mechanism
is general over the materials tables — any build_workshop or
queue_job whose listed material includes stone gets the same
treatment — but the only prerequisite it knows how to satisfy
is stone (dig). Wood, plants, barrels and the rest return
"none": their prerequisites are other chains, and the action's
own fail-fast stays the backstop for them.

Pure functions only — no harness imports beyond the materials /
stone_dig / stress tables, no RPC, no live game. Nothing here
raises on malformed input: an unparseable decision, unknown
action/kind/job, or unknown stocks reads as "no substitution"
and the decision executes exactly as before.
"""

from __future__ import annotations

from typing import Any, Optional

from . import materials as _materials
from . import stone_dig as _stone_dig

__all__ = [
    "STONE_STOCK",
    "NO_PICK_REASON",
    "missing_stone",
    "dig_hold_reason",
    "substitute",
]

#: The stocks key the dig produces.
STONE_STOCK = "stone_units"

#: The no-pick hold, word for word the planner §5 rule's
#: (planner.py: the same reason must name the same fix in both
#: places — a drift here would send the model to a different
#: remedy than the rule engine's).
NO_PICK_REASON = (
    "no pick in the fort — no miner can dig until the fort "
    "has one: forge a pick at a metalsmith's forge (needs "
    "metal bars and an anvil) or trade for one at the depot"
)


def _stocks_of(state_or_stocks: Any) -> Optional[dict[str, Any]]:
    """The stocks section of a state, or a bare stocks dict.

    The caller passes either the raw observe state (which has a
    "stocks" key) or the stocks section itself; anything else
    reads as unknown (None), never as an empty stock that would
    invent a shortage."""
    if isinstance(state_or_stocks, dict):
        inner = state_or_stocks.get("stocks")
        if isinstance(inner, dict):
            return inner
        # A bare stocks section carries stock keys at the top
        # level; a state without a stocks section carries none
        # of them, so it reads as unknown (None) rather than as
        # an empty stock that would invent a shortage.
        if any(
            k in state_or_stocks
            for k in ("stone_units", "drink_units", "wood_units", "food_units")
        ):
            return state_or_stocks
    return None


def _stone_have(stocks: Any) -> Optional[int]:
    """Known stone on hand, or None when the stocks section does
    not say (missing section / malformed value — unknown, never
    0)."""
    if not isinstance(stocks, dict):
        return None
    return _materials.stock_count(stocks, STONE_STOCK)


def _listed_materials(
    action: str, kwargs: dict[str, Any]
) -> Optional[list[list[dict[str, Any]]]]:
    """The material alternatives for one decision, or None when
    the decision is not a material-checked shape.

    build_workshop: WORKSHOP_MATERIALS[kind] (one alternative
    list, each entry a row). queue_job: JOB_MATERIAL_ALTERNATIVES
    when listed (already a list of alternative sets), else
    JOB_MATERIALS[job] wrapped as a single set. A non-str kind /
    job, an unknown kind / job, or a malformed kwargs reads as
    None — the decision is not this module's business and
    executes as before."""
    if action == "build_workshop":
        kind = kwargs.get("kind")
        if not isinstance(kind, str):
            return None
        alts = _materials.WORKSHOP_MATERIALS.get(kind.strip().lower())
        if not alts:
            return None
        return [alts]
    if action == "queue_job":
        job = kwargs.get("job")
        if not isinstance(job, str):
            return None
        alts = _materials.JOB_MATERIAL_ALTERNATIVES.get(job)
        if alts is not None:
            return alts
        reqs = _materials.JOB_MATERIALS.get(job)
        if not reqs:
            return None
        return [reqs]
    return None


def _shortage(action: str, kwargs: dict[str, Any], stocks: dict[str, Any]) -> bool:
    """True when the action layer's own material check reports a
    shortage for this decision (no alternative fully covered).

    The count rides on the kwargs (queue_job count, default 1);
    a non-int count reads as 1 — with stone 0 any count is short
    either way, and a malformed count fails downstream, never
    here. An unknown stock key never covers (the check's own
    rule), and a missing stocks section reports no shortage —
    unknown is fail-open here, so a failed collect never
    substitutes a dig for a build that might have succeeded."""
    count = kwargs.get("count", 1)
    if not isinstance(count, int) or isinstance(count, bool):
        count = 1
    if action == "build_workshop":
        kind = kwargs.get("kind")
        if not isinstance(kind, str):
            return False
        return bool(_materials.check_workshop(kind, stocks))
    job = kwargs.get("job")
    if not isinstance(job, str):
        return False
    return bool(_materials.check_job(job, stocks, count=count))


def missing_stone(action: Any, kwargs: Any, state_or_stocks: Any) -> bool:
    """True when a decision cannot run for want of stone.

    All three must hold: the action is a material-checked build
    or queue whose listed materials include stone (the dig can
    supply it — a wood-only carpenter never qualifies); the
    stocks section KNOWS stone is 0 (an unknown stone count is
    fail-open, never a substitution); and the action layer's own
    check reports a shortage (some other alternative — wood for
    a still — does not already cover it). Anything malformed
    reads as False: the decision executes as before.
    """
    if not isinstance(action, str):
        return False
    if action not in ("build_workshop", "queue_job"):
        return False
    if not isinstance(kwargs, dict):
        return False
    stocks = _stocks_of(state_or_stocks)
    if stocks is None:
        return False
    alts = _listed_materials(action, kwargs)
    if alts is None:
        return False
    stone_listed = any(
        isinstance(req, dict) and req.get("stock") == STONE_STOCK
        for alt in alts
        for req in alt
    )
    if not stone_listed:
        return False
    if _stone_have(stocks) != 0:
        return False
    return _shortage(action, kwargs, stocks)


def _mine_holders(summary: Any) -> list[dict[str, Any]]:
    """Citizens holding MINE, from a planner summary. A
    malformed citizens list reads as no holders — the dig then
    holds with the no-miner reason, never a raise."""
    if not isinstance(summary, dict):
        return []
    citizens = summary.get("citizen_list")
    if not isinstance(citizens, list):
        return []
    return [
        c
        for c in citizens
        if isinstance(c, dict)
        and isinstance(c.get("labors"), list)
        and "MINE" in c["labors"]
    ]


def dig_hold_reason(summary: Any, dig_site: Any) -> Optional[str]:
    """Why the stone dig cannot run, or None when it may proceed.

    The §5 gates, in the §5 order: no derived dig site; no miner
    able to dig (stress.dig_allowed on the MINE holders — a
    breaking miner cancels every dig, so proposing it wastes
    the tick); no pick in the fort at all (a posted dig job no
    miner claims burns its claim timeout every tick). A pick
    lying on the ground does NOT clear the no-pick hold — only
    a pick in play counts. A missing picks section is unknown,
    never a hold (§5: an old collect must not hold the dig);
    only an explicit in_play of 0 holds. A malformed miner
    record holds with the unreadable reason (the §5 shape),
    never a raise.
    """
    if not isinstance(dig_site, dict):
        return (
            "no derived dig site — the fort cannot dig for "
            "stone until the daemon derives one from the "
            "areas"
        )
    holders = _mine_holders(summary)
    try:
        from .stress import dig_allowed, dig_block_reason

        allowed = dig_allowed(holders)
        if not allowed:
            return dig_block_reason(holders)
    except TypeError:
        return (
            "no miner able to dig — a MINE holder's stress "
            "record is unreadable; waiting on stress recovery "
            "or migrants"
        )
    picks = summary.get("picks") if isinstance(summary, dict) else None
    if isinstance(picks, dict) and picks.get("in_play") == 0:
        return NO_PICK_REASON
    return None


def substitute(
    decision: Any, summary: Any, state_or_stocks: Any, dig_site: Any
) -> tuple[str, Any]:
    """The prerequisite-chain verdict for one decision.

    Returns ("none", None) — the decision runs as before;
    ("dig", decision-dict) — replace it with the dig that
    produces its missing stone (the dict carries the Decision
    fields: priority, domain, decision, reason, action, kwargs,
    goal_key; the caller builds the Decision, so this module
    never imports the planner); or ("held", reason) — the dig
    cannot run either, so hold the build with the reason named
    instead of executing a build that cannot succeed.

    The substituted dig is the §5 plan (stone_dig.next_dig_plan
    — shallow stages or the deep machine, whichever the site
    calls for), with the buildings list riding along so the
    dig action's site check can refuse a tile a building
    stands on (G3). Its goal_key is "expansion:dig", the §5
    key, so the existing backoff / loop-detector identity
    covers it. The reason names the chain and the replaced
    decision, so the journal row says who substituted what —
    the decider column stays the tick's decider, and the row
    text is the honest attribution.
    """
    if not isinstance(decision, dict):
        return ("none", None)
    action = decision.get("action")
    kwargs = decision.get("kwargs")
    if not isinstance(action, str) or not isinstance(kwargs, dict):
        return ("none", None)
    if not missing_stone(action, kwargs, state_or_stocks):
        return ("none", None)
    hold = dig_hold_reason(summary, dig_site)
    if hold is not None:
        return ("held", hold)
    plan = _stone_dig.next_dig_plan(dig_site)
    if plan is None:
        return (
            "held",
            "no dig plan for the derived site — the site is "
            "exhausted or malformed, so the stone the build "
            "needs cannot be dug from it",
        )
    buildings: list[dict[str, Any]] = []
    if isinstance(summary, dict):
        raw = summary.get("buildings")
        if isinstance(raw, list):
            buildings = raw
    what = decision.get("decision") or action
    kind = kwargs.get("kind") or kwargs.get("job") or action
    return (
        "dig",
        {
            "priority": 5,
            "domain": "expansion",
            "decision": (f"dig for stone first (prerequisite chain: {what})"),
            "reason": (
                f"prerequisite chain (harness): the {kind} "
                f"cannot run with stone 0 — {plan['reason']}; "
                f"the harness digs the stone first and the "
                f"build retries once stone is in stock"
            ),
            "action": "dig_to_completion",
            "kwargs": {
                "box": plan["box"],
                "mode": plan["mode"],
                "surface_z": plan["surface_z"],
                "buildings": buildings,
                "entrance": plan["entrance"],
            },
            "goal_key": "expansion:dig",
        },
    )
