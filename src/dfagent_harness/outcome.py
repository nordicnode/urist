"""Survival outcome verification + route escalation (2026-12-12).

The Zokunthob starvation (proof/food-chain/PROOF.md): gather /
cook / brew returned ok=1 for ~200k ticks while edible stock
never moved. ok=1 meant jobs spawned, never that food was
yielded. Repeated failure produced journal rows, not escalation.

This module is the deterministic half of the fix. Every executed
survival action records an EXPECTED outcome — a named stock
metric that must rise above its baseline within a window of game
ticks — and later collects verify it:

* metric peak rises above baseline inside the window ->
  ``verified`` (the route works; any failure mark on it clears);
* window expires with the metric never above baseline ->
  ``failed`` (the route is marked failed for a bounded ban and
  the planner escalates to the next route instead of repeating
  the same action);
* metric unknown (failed/malformed collect) -> no verdict either
  way; a bad collect must never invent a failure. An expectation
  whose metric stays unknown past twice its window is dropped as
  unverifiable, never failed;
* clock rewind (reload) -> expectations from the rewound future
  are dropped, never judged against the new timeline.

Peak, not endpoint: dwarves eat/drink what a route yields, so a
working gather can end the window at baseline. Any collect
inside the window showing the metric above baseline is proof
the route yielded.

Pure functions + one small stateful tracker; no harness imports,
so the planner (and tests) can drive it with plain dicts. The
planner owns journaling and building the escalation decision;
this module owns classification, metrics, windows and verdicts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

__all__ = [
    "Expectation",
    "OutcomeTracker",
    "ROUTE_LADDERS",
    "ROUTE_METRICS",
    "ROUTE_WINDOWS",
    "classify",
    "goal_need",
    "metric_for",
    "metric_values",
    "open_state_row_ids",
    "rebuild_outcome",
    "records_expectation",
]

#: Route ladders per need, in escalation order. Food: gather raw
#: plants, cook what is in stock, butcher livestock, fish, then
#: the underground farm (the slow staple). Drink: brew, gather
#: brewables, then farm a brewable crop. A route that is not
#: available (no kitchen, no livestock, no site, no action) is
#: skipped with its reason named — never silently, and when no
#: route is available the planner journals a blocked diagnosis
#: naming every missing route.
ROUTE_LADDERS: dict[str, tuple[str, ...]] = {
    "food": ("gather", "cook", "butcher", "fish", "farm"),
    "drink": ("brew", "barrels", "gather", "farm"),
}

#: Verification windows in game ticks (1200/day). Sized from live
#: mechanics, generous on purpose — a false failure bans a
#: working route, which is worse than a slow escalation:
#: gather ~1000 ticks to first edible rise on the food-chain
#: scratch proof; a brew takes ~1500-2800 ticks once taken plus
#: queue wait; a manager-order cook must dispatch then cook;
#: butcher/farm here are infrastructure steps (shop/plot built),
#: not the eventual yield.
ROUTE_WINDOWS: dict[str, int] = {
    "gather": 3600,
    "cook": 4800,
    "brew": 6000,
    "barrels": 4800,
    "butcher": 7200,
    "fish": 7200,
    "farm": 7200,
}

#: Which metric each (need, route) must move. Cook converts a raw
#: stack into a meal stack of about the same size, so eat_now
#: barely moves — the meal count is the honest metric. Gather
#: for food must raise eat_now (edible yield, not just any
#: plant); gather for drink must raise brewable plant units.
_ROUTE_METRIC: dict[tuple[str, str], str] = {
    ("food", "gather"): "eat_now",
    ("food", "cook"): "meals",
    ("food", "butcher"): "butcher_shops",
    ("food", "fish"): "eat_now",
    ("food", "farm"): "farm_plots",
    ("drink", "brew"): "drink",
    # Total barrels, not available empties: a made barrel is
    # claimed by the food pile / next brew between collects,
    # so available empties never rose above baseline live
    # (scratch 2026-12-12: 3 barrels made, empty peak 1) and
    # the route false-failed. Total only rises when a barrel
    # is actually made.
    ("drink", "barrels"): "total_barrels",
    ("drink", "gather"): "brewable_units",
    ("drink", "farm"): "farm_plots",
}

#: Every metric a route's expectation may honestly carry. A
#: route is a chain, not one action: its infrastructure step
#: (build the still / kitchen / carpenter / fishery / butcher
#: shop / farm plot) must move the building count, its yield
#: step (brew / cook / make barrel / prepare fish / slaughter)
#: must move the stock. Judging an infrastructure step on the
#: stock metric false-fails it and then bans the yield step
#: that would have remedied it (the carpenter build judged on
#: total_barrels, the fishery build on eat_now — audit
#: 2026-12-13); judging a yield step on the building count
#: passes it vacuously (slaughter judged on butcher_shops).
#: :func:`metric_for` picks per action; the journal rebuild
#: accepts any metric in the route's set and no other.
ROUTE_METRICS: dict[tuple[str, str], frozenset[str]] = {
    ("food", "gather"): frozenset({"eat_now"}),
    ("food", "cook"): frozenset({"meals", "kitchens"}),
    ("food", "butcher"): frozenset({"butcher_shops", "eat_now"}),
    ("food", "fish"): frozenset({"eat_now", "fishery_shops"}),
    ("food", "farm"): frozenset({"farm_plots"}),
    ("drink", "brew"): frozenset({"drink", "stills"}),
    ("drink", "barrels"): frozenset(
        {"total_barrels", "carpenter_shops"}),
    ("drink", "gather"): frozenset({"brewable_units"}),
    ("drink", "farm"): frozenset({"farm_plots"}),
}

#: Infrastructure builds and the building-count metric each
#: must move, by workshop kind (lowercase registry key).
_BUILD_METRIC = {
    "still": "stills",
    "kitchen": "kitchens",
    "carpenter": "carpenter_shops",
    "fishery": "fishery_shops",
    "butcher": "butcher_shops",
}

#: Enabling steps: they classify to their route (identity for
#: the escalation ladder's already-carried check) but record
#: no expectation and are never dropped by a route ban. A
#: labor enable / crop planting moves no stock or building
#: metric itself, so recording one false-fails the route; and
#: dropping one under a ban blocks the very remedy that
#: changes the route's preconditions (planting dropped while
#: the farm-plot build was banned, FISH labor dropped while
#: the fishery build was banned — audit 2026-12-13). Their
#: repeat loops are the backoff / loop detector's job: they
#: are state-guarded proposals, not yield claims.
_ENABLING_ACTIONS = frozenset({
    "labor_toggle", "set_farm_crop", "task:farm",
    # Marking triggers the game's own slaughter job only
    # beside a built shop with a BUTCHER holder; judged on
    # eat_now it could ban the shop build that remedies it.
    # The explicit queue_job slaughter_animal at a built shop
    # is the recordable yield step.
    "mark_slaughter",
    # Marking/flagging only designates; the yield steps are
    # the geld job / the potash haul + harvest, judged on
    # their own routes.
    "mark_gelding",
    "assign_training",
    "assign_cage",
    "unassign_cage",
    "forbid_clutch",
    "set_fertilize",
})

#: How long a failed route stays banned, as a multiple of its
#: window. Bounded: workers may have been busy, the box picked
#: out, the season turned — after the ban the route is eligible
#: again, but only after the alternatives had their chance.
FAIL_BAN_WINDOWS = 2


def _int_or_none(value: Any) -> Optional[int]:
    return value if type(value) is int else None


def metric_values(summary: Any) -> dict[str, Optional[int]]:
    """The outcome metrics from a planner summary dict.

    Unknown reads as None, never 0: a missing stocks section
    must not read as "metric at zero, route failed". Malformed
    input (non-dict summary, bool counts, junk by_material)
    degrades to None/0 per entry, never a raise — summaries are
    built from untrusted collect JSON.
    """
    s = summary if isinstance(summary, dict) else {}
    by_type = s.get("items_by_type")
    by_type = by_type if isinstance(by_type, dict) else {}
    meals = _int_or_none(by_type.get("FOOD"))
    if meals is None and s.get("has_items"):
        meals = 0
    brewable: Optional[int] = None
    by_material = s.get("by_material")
    if isinstance(by_material, list) and s.get("has_stocks"):
        brewable = 0
        for e in by_material:
            if not isinstance(e, dict):
                continue
            if e.get("type") != "PLANT" \
                    or e.get("brewable") is not True \
                    or e.get("brew_excluded") is True:
                continue
            units = _int_or_none(e.get("units"))
            if units is not None and units > 0:
                brewable += units
    buildings = s.get("buildings")
    # Workshop subtype -> infrastructure metric. Subtypes are
    # the live buildings-collect shapes the planner's _workshop
    # reads ("Still" / "Kitchen" / "Carpenters" / "Butchers",
    # fishing.py's "Fishery").
    shop_counts: dict[str, Optional[int]] = {
        "butcher_shops": None, "stills": None, "kitchens": None,
        "carpenter_shops": None, "fishery_shops": None}
    farm_plots: Optional[int] = None
    if isinstance(buildings, list) and s.get("has_buildings"):
        subtypes = {
            "Butchers": "butcher_shops", "Still": "stills",
            "Kitchen": "kitchens", "Carpenters": "carpenter_shops",
            "Fishery": "fishery_shops"}
        shop_counts = {k: 0 for k in shop_counts}
        for b in buildings:
            if not isinstance(b, dict) \
                    or b.get("type") != "Workshop":
                continue
            metric = subtypes.get(b.get("subtype"))
            if metric is not None:
                shop_counts[metric] += 1
        farm_plots = sum(
            1 for b in buildings
            if isinstance(b, dict) and b.get("type") == "FarmPlot")
    return {
        "eat_now": _int_or_none(s.get("eat_now")),
        "drink": _int_or_none(s.get("drink")),
        "meals": meals,
        "brewable_units": brewable,
        "total_barrels": _int_or_none(
            by_type.get("BARREL")) if by_type else None,
        "farm_plots": farm_plots,
        **shop_counts,
    }


def goal_need(goal_key: Any) -> Optional[str]:
    """The need a goal key names: "food" / "drink" / None.

    Goal keys are colon slugs from three emitters, and the need
    is not always the first segment: rule keys lead with it
    ("drink:gather", "food:cook:trend"), the outcome ladder's
    own escalation keys bury it second ("outcome:drink:gather"
    — reading only a "drink" prefix classified that gather as
    FOOD, live on the brew-warn proof, so its expectation
    judged eat_now, false-failed, and banned the food gather
    route while the drink gather route was never verified or
    banned), and the kitchen buffer gather names neither
    ("kitchen:buffer:gather" tops up the BREWABLE buffer).
    Model slugs are scanned segment by segment for the first
    need token ("gather-for-brew" is drink); a derived digest
    key ("designate_gather:<digest>") names no need and reads
    None, never a guessed family.
    """
    if not isinstance(goal_key, str) or not goal_key:
        return None
    if goal_key == "kitchen:buffer:gather":
        return "drink"
    segments = [seg for seg in re.split(r"[:/_-]", goal_key.lower())
                if seg]
    for seg in segments:
        if seg in ("drink", "brew", "brewable", "brewing"):
            return "drink"
        if seg in ("food", "eat", "meal", "meals"):
            return "food"
    return None


def _kind(kw: dict[str, Any]) -> str:
    """Workshop kind, normalised the way the action layer does
    (actions.build_workshop lowercases: the catalog example is
    kind="Still", planner rows carry "still" — classify must
    accept both or a model butcher/fishery/carpenter build
    silently falls out of its route)."""
    kind = kw.get("kind")
    return kind.strip().lower() if isinstance(kind, str) else ""


def classify(action: Any, kwargs: Any,
             goal_key: Any) -> Optional[tuple[str, str]]:
    """(need, route) for an executed action, or None.

    Classification is by what the action DOES, with the goal
    key naming the need when the action serves both (gather,
    farm, the carpenter build). A gather/farm with no need in
    its goal key defaults to food — edible yield is the
    stricter test, and a brewable-only yield then fails over
    to cook/butcher instead of passing silently. Deliberately
    unclassified (audit 2026-12-13, pinned by the completeness
    test's allowlist): queue_job cook (a direct PrepareMeal
    job produces nothing, live 2026-12-04 — crediting it as
    the cook route would ban the manager-order cook that
    works; survival.model_survival_families likewise credits
    it nothing), the animal routes with no ladder route
    (milk, pasture, the farmer's workshop — state-guarded by
    the animal planner), kitchen exclusions and stockpiles
    (policy/storage, no yield metric), and every non-survival
    action. Malformed action/kwargs/goal_key classify as
    None, never a raise.
    """
    if not isinstance(action, str) or not action:
        return None
    kw = kwargs if isinstance(kwargs, dict) else {}
    need = goal_need(goal_key)
    if action in ("designate_gather", "task:gather"):
        return (need or "food", "gather")
    if action == "task:cook" or (
            action == "manager_order_create"
            and kw.get("job_type") == "PrepareMeal"):
        return ("food", "cook")
    if action in ("task:brew", "task:stock_drink") or (
            action == "queue_job"
            and kw.get("job") in ("brew", "brew_fruit")):
        return ("drink", "brew")
    if action == "task:make_barrel" or (
            action == "queue_job"
            and kw.get("job") == "make_barrel") or (
            action == "manager_order_create"
            and kw.get("job_type") == "MakeBarrel"):
        return ("drink", "barrels")
    if action == "build_workshop":
        kind = _kind(kw)
        if kind == "carpenter" and need == "drink":
            # Only a drink-goal carpenter is the barrels route;
            # a production carpenter (beds, bins) is not judged
            # on barrel supply.
            return ("drink", "barrels")
        if kind == "still":
            return ("drink", "brew")
        if kind == "kitchen":
            return ("food", "cook")
        if kind == "butcher":
            return ("food", "butcher")
        if kind == "fishery":
            return ("food", "fish")
        return None
    if action == "queue_job" \
            and kw.get("job") == "prepare_raw_fish":
        return ("food", "fish")
    if action == "queue_job" \
            and kw.get("job") == "slaughter_animal":
        return ("food", "butcher")
    if action == "mark_slaughter":
        return ("food", "butcher")
    if action == "labor_toggle" and kw.get("on") is True:
        labor = kw.get("labor")
        labor = labor.strip().upper() \
            if isinstance(labor, str) else ""
        if labor in ("FISH", "CLEAN_FISH"):
            return ("food", "fish")
        if labor == "BREWER":
            return ("drink", "brew")
        if labor == "COOK":
            return ("food", "cook")
        if labor == "BUTCHER":
            return ("food", "butcher")
        if labor == "HERBALIST":
            return (need or "food", "gather")
        if labor == "PLANT":
            return (need or "food", "farm")
        return None
    if action in ("build_farm_plot", "set_farm_crop", "task:farm",
                  "set_fertilize"):
        return (need or "food", "farm")
    return None


def records_expectation(action: Any, kwargs: Any,
                        goal_key: Any) -> bool:
    """True when an executed ok action records an expectation
    (and may therefore be dropped as a repeat of a banned
    route). Enabling steps classify but never record and are
    never ban-dropped — see _ENABLING_ACTIONS."""
    return action not in _ENABLING_ACTIONS \
        and classify(action, kwargs, goal_key) is not None


def metric_for(action: Any, kwargs: Any,
               route_id: tuple[str, str]) -> str:
    """The metric an action's expectation must move: the
    building count for an infrastructure build, eat_now for
    the slaughter yield, the route's stock metric otherwise.
    Always a member of ROUTE_METRICS[route_id]."""
    kw = kwargs if isinstance(kwargs, dict) else {}
    if action == "build_workshop":
        metric = _BUILD_METRIC.get(_kind(kw))
        if metric is not None:
            return metric
    if action in ("mark_slaughter",) or (
            action == "queue_job"
            and kw.get("job") == "slaughter_animal"):
        return "eat_now"
    return _ROUTE_METRIC[route_id]


@dataclass
class Expectation:
    """One expected outcome: metric must exceed baseline by
    ``deadline`` (absolute game tick)."""

    need: str
    route: str
    metric: str
    baseline: int
    start_tick: int
    deadline: int
    goal_key: str = ""
    action: str = ""
    peak: int = field(default=0)
    #: True when restored from the journal after a restart and
    #: not yet observed since: if its window already elapsed
    #: unobserved, the peak may have risen and fallen during
    #: downtime, so it drops unverifiable instead of failing.
    rebuilt: bool = False

    def __post_init__(self) -> None:
        if not self.peak:
            self.peak = self.baseline

    def describe(self) -> str:
        return (f"{self.need}:{self.route} via {self.action} "
                f"({self.goal_key or 'no goal key'}): expect "
                f"{self.metric} > {self.baseline} by tick "
                f"{self.deadline}")


@dataclass
class Verdict:
    """A settled expectation: verified / failed / dropped."""

    outcome: str  # verified | failed | dropped
    expectation: Expectation
    tick: int
    value: Optional[int]
    reason: str


class OutcomeTracker:
    """Pending expectations + failed-route bans.

    Durable across daemon restarts via the journal: every
    expectation, verdict and clear is journaled as an
    ``outcome_*`` event, and :func:`rebuild_outcome` replays
    those rows at Planner construction (the LP-6 loop-block
    pattern). A restart therefore resumes with the bans and
    pending expectations still in force instead of re-running
    a route that already proved it does not yield. Bans expire
    on their absolute tick whether or not the daemon was up,
    and a ban engaged in a timeline the fort has since rewound
    past is pruned on the first live clock
    (:meth:`prune_rewound`, LP-25) — it must not poison the
    restored timeline.
    """

    def __init__(self) -> None:
        self._pending: dict[tuple[str, str], Expectation] = {}
        # (need, route) -> (ban_until_tick, reason, failed_tick,
        # action). failed_tick is the absolute tick the verdict
        # landed: the rewind guard compares the live clock
        # against it, exactly like a loop block's engagement
        # tick.
        self._failed: dict[tuple[str, str],
                           tuple[int, str, int, str]] = {}

    # -- recording ------------------------------------------------

    def record(self, action: Any, kwargs: Any, goal_key: Any,
               metrics: dict[str, Optional[int]],
               now_tick: Any) -> Optional[Expectation]:
        """Record the expected outcome of an executed ok action.

        Returns the expectation, or None when the action is not a
        survival route, the baseline metric is unknown (nothing
        honest to verify against), the clock is malformed, or an
        expectation for the same route is already pending — a
        repeat ok does NOT extend the deadline, or repeating the
        failing action would defer its own verdict forever (the
        exact Zokunthob loop).
        """
        if type(now_tick) is not int:
            return None
        route_id = classify(action, kwargs, goal_key)
        if route_id is None:
            return None
        if action in _ENABLING_ACTIONS:
            # Planting / labor enables move no metric themselves
            # (see _ENABLING_ACTIONS): identity only, no
            # expectation, and a route ban never drops them —
            # they are the remedy that changes the route's
            # preconditions, not a repeat of the failed yield.
            return None
        if route_id in self._pending:
            return None
        metric = metric_for(action, kwargs, route_id)
        baseline = metrics.get(metric) \
            if isinstance(metrics, dict) else None
        if type(baseline) is not int:
            return None
        need, route = route_id
        exp = Expectation(
            need=need, route=route, metric=metric,
            baseline=baseline, start_tick=now_tick,
            deadline=now_tick + ROUTE_WINDOWS[route],
            goal_key=goal_key if isinstance(goal_key, str) else "",
            action=action)
        self._pending[route_id] = exp
        return exp

    # -- verification ---------------------------------------------

    def observe(self, metrics: dict[str, Optional[int]],
                now_tick: Any) -> list[Verdict]:
        """Judge pending expectations against a later collect."""
        if type(now_tick) is not int:
            return []
        if not isinstance(metrics, dict):
            metrics = {}
        verdicts: list[Verdict] = []
        for route_id, exp in list(self._pending.items()):
            if now_tick < exp.start_tick:
                # Reload rewind: this expectation belongs to a
                # future that no longer happened.
                del self._pending[route_id]
                verdicts.append(Verdict(
                    "dropped", exp, now_tick, None,
                    f"clock rewound to {now_tick} before the "
                    f"expectation's start {exp.start_tick} "
                    f"(reload) — dropped, not judged"))
                continue
            value = metrics.get(exp.metric)
            if type(value) is int:
                exp.peak = max(exp.peak, value)
                if exp.rebuilt and now_tick >= exp.deadline \
                        and exp.peak <= exp.baseline:
                    # Restored after a restart whose downtime
                    # covered the whole window: the metric may
                    # have risen and been eaten unobserved, so
                    # this is unverifiable, never a failure.
                    # The next execution re-records live.
                    del self._pending[route_id]
                    verdicts.append(Verdict(
                        "dropped", exp, now_tick, value,
                        f"{exp.metric} window elapsed unobserved "
                        f"across a restart (deadline "
                        f"{exp.deadline}) — unverifiable, dropped "
                        f"without a verdict"))
                    continue
                exp.rebuilt = False
                if exp.peak > exp.baseline:
                    del self._pending[route_id]
                    self._failed.pop(route_id, None)
                    verdicts.append(Verdict(
                        "verified", exp, now_tick, value,
                        f"{exp.metric} {exp.baseline} -> peak "
                        f"{exp.peak} within window (deadline "
                        f"{exp.deadline})"))
                    continue
                if now_tick >= exp.deadline:
                    del self._pending[route_id]
                    ban_until = now_tick + FAIL_BAN_WINDOWS \
                        * ROUTE_WINDOWS[exp.route]
                    reason = (
                        f"{exp.metric} never rose above "
                        f"{exp.baseline} in {ROUTE_WINDOWS[exp.route]}"
                        f" ticks (peak {exp.peak}, now {value}) — "
                        f"ok meant jobs spawned, not yield")
                    self._failed[route_id] = (
                        ban_until, reason, now_tick, exp.action)
                    verdicts.append(Verdict(
                        "failed", exp, now_tick, value, reason))
                    continue
            elif now_tick > exp.deadline + ROUTE_WINDOWS[exp.route]:
                del self._pending[route_id]
                verdicts.append(Verdict(
                    "dropped", exp, now_tick, None,
                    f"{exp.metric} unknown for twice the window "
                    f"— unverifiable, dropped without a verdict"))
        # Expire bans whose time has passed.
        for route_id, rec in list(self._failed.items()):
            if now_tick >= rec[0]:
                del self._failed[route_id]
        return verdicts

    def prune_rewound(self, now_tick: Any) -> list[dict[str, Any]]:
        """Drop bans engaged in a rewound-away timeline (LP-25).

        A ban whose failure verdict landed after the live clock
        belongs to a future that no longer happened: the route
        has not failed in the restored timeline, and banning it
        there would escalate past a route that may work. Returns
        the dropped bans so the planner can journal an
        ``outcome_cleared`` row per ban — without it, the next
        restart's replay would resurrect the ban from the
        original ``outcome_failed`` row. Pending expectations
        from the void future are dropped by :meth:`observe`
        itself. A malformed clock prunes nothing (fail closed:
        the ban stands until a real clock settles it).
        """
        if type(now_tick) is not int:
            return []
        dropped = []
        for (need, route), rec in list(self._failed.items()):
            ban_until, reason, failed_tick, action = rec
            if now_tick < failed_tick:
                del self._failed[(need, route)]
                dropped.append({
                    "need": need, "route": route,
                    "action": action, "reason": reason,
                    "failed_tick": failed_tick,
                    "ban_until": ban_until})
        return dropped

    # -- queries ----------------------------------------------------

    def failed_routes(self, need: str,
                      now_tick: Any) -> dict[str, str]:
        """{route: reason} currently banned for ``need``."""
        if type(now_tick) is not int:
            return {}
        return {route: rec[1]
                for (n, route), rec in self._failed.items()
                if n == need and now_tick < rec[0]}

    def is_failed(self, need: str, route: str,
                  now_tick: Any) -> bool:
        return route in self.failed_routes(need, now_tick)

    def pending(self) -> list[Expectation]:
        return list(self._pending.values())

    def clear_need(self, need: str) -> list[tuple[str, str]]:
        """The need recovered: bans and pending expectations for
        it are moot. A later shortage starts the ladder fresh.
        Returns the (need, route) pairs actually cleared, so the
        planner journals an ``outcome_cleared`` row per pair —
        an unjournaled clear would let the next restart's replay
        resurrect a ban the recovery already lifted."""
        cleared = sorted(
            {k for k in self._pending if k[0] == need}
            | {k for k in self._failed if k[0] == need})
        self._pending = {k: v for k, v in self._pending.items()
                         if k[0] != need}
        self._failed = {k: v for k, v in self._failed.items()
                        if k[0] != need}
        return cleared


# The journal detail shapes the planner writes (live S2 rows,
# 2026-12-12): outcome_expected carries Expectation.describe(),
# the verdict rows carry "<need>:<route> via <action>: <reason>",
# and outcome_cleared (this track) carries "<need>:<route>
# cleared: <reason>". A detail that does not match its shape is
# not a record the rebuild can trust.
_EXPECTED_DETAIL = re.compile(
    r"^(?P<need>food|drink):(?P<route>[a-z_]+) via "
    r"(?P<action>\S+) \((?P<goal>.*)\): expect "
    r"(?P<metric>[a-z_]+) > (?P<baseline>-?\d+) by tick "
    r"(?P<deadline>\d+)$", re.DOTALL)
_VERDICT_DETAIL = re.compile(
    r"^(?P<need>food|drink):(?P<route>[a-z_]+) via "
    r"(?P<action>\S+): (?P<reason>.*)$", re.DOTALL)
_CLEARED_DETAIL = re.compile(
    r"^(?P<need>food|drink):(?P<route>[a-z_]+) cleared: "
    r"(?P<reason>.*)$", re.DOTALL)


def _classify_row(row: Any):
    """(kind, route_id, match) for a state-carrying journal
    row, else None. The single parse both the rebuild replay
    and the open-state relevance scan use, so the two can
    never disagree about which rows carry state: an expected
    row whose metric disagrees with its route, a verdict for
    an unknown route, and any malformed detail carry none."""
    if not isinstance(row, dict):
        return None
    kind = row.get("kind")
    detail = row.get("detail")
    if not isinstance(detail, str):
        return None
    detail = detail.strip()
    if kind == "outcome_expected":
        m = _EXPECTED_DETAIL.match(detail)
        if m is None:
            return None
        route_id = (m.group("need"), m.group("route"))
        if m.group("metric") not in ROUTE_METRICS.get(
                route_id, frozenset()):
            return None
        return kind, route_id, m
    if kind == "outcome_cleared":
        m = _CLEARED_DETAIL.match(detail)
        if m is None:
            return None
        return kind, (m.group("need"), m.group("route")), m
    if kind not in ("outcome_verified", "outcome_failed",
                    "outcome_dropped"):
        return None
    m = _VERDICT_DETAIL.match(detail)
    if m is None:
        return None
    route_id = (m.group("need"), m.group("route"))
    if route_id not in _ROUTE_METRIC:
        return None
    return kind, route_id, m


def _sorted_rows(events: Any) -> list:
    if not isinstance(events, list):
        return []
    rows = [r for r in events if isinstance(r, dict)]
    rows.sort(key=lambda r: r.get("id")
              if type(r.get("id")) is int else 0)
    return rows


def open_state_row_ids(events: Any) -> set:
    """Ids of the rows that determine the rebuilt state.

    Replays the same transitions as :func:`rebuild_outcome`
    tracking, per (need, route), the row that opened the
    still-pending expectation and the row that engaged the
    still-open ban. At most two rows per route survive, so a
    journal read can keep every still-open ban/pending row
    however old it is, instead of losing it outside a
    newest-N window (RR3-10). A failed row without an int
    ``abs_tick`` closes the pending expectation but engages
    no ban — exactly the rebuild's reading — so an earlier
    ban row stays determining. Malformed input yields the
    ids that do parse, never raises."""
    pending_id: dict = {}
    ban_id: dict = {}
    for row in _sorted_rows(events):
        parsed = _classify_row(row)
        if parsed is None:
            continue
        kind, route_id, _m = parsed
        if kind == "outcome_expected":
            if route_id not in pending_id:
                pending_id[route_id] = row.get("id")
        elif kind == "outcome_cleared":
            pending_id.pop(route_id, None)
            ban_id.pop(route_id, None)
        else:
            pending_id.pop(route_id, None)
            if kind == "outcome_verified":
                ban_id.pop(route_id, None)
            elif kind == "outcome_failed" \
                    and type(row.get("abs_tick")) is int:
                ban_id[route_id] = row.get("id")
    return {i for i in (*pending_id.values(), *ban_id.values())
            if type(i) is int}


def rebuild_outcome(events: Any) -> OutcomeTracker:
    """Rebuild bans + pending expectations from journal rows.

    Replays the ``outcome_*`` events oldest -> newest (by id),
    mirroring the live tracker transitions: ``outcome_expected``
    opens a pending expectation (a second expected for a route
    already pending is ignored — a repeat ok never extends the
    deadline, live or replayed), ``outcome_verified`` closes
    the expectation and lifts any ban, ``outcome_failed``
    closes it and bans the route until the verdict's absolute
    tick plus ``FAIL_BAN_WINDOWS`` windows, ``outcome_dropped``
    closes it with no verdict, and ``outcome_cleared`` (need
    recovered, or a rewind prune) removes both. Escalation /
    blocked rows carry no state and are ignored.

    Each row must carry ``abs_tick`` (the verdict's absolute
    game tick, computed by the journal read from its year +
    year-local tick columns): a failed row without one cannot
    date its ban or pass the rewind guard, so it is skipped —
    the route gets one fresh chance, never a guessed ban. A
    route/metric pair outside ``ROUTE_METRICS``, an
    unknown need/route, and malformed rows are likewise
    skipped, never raised over: one corrupt row must not lose
    the good records, and the Planner wraps the call so a
    journal failure rebuilds to an empty tracker.

    What replay cannot restore: a pending expectation's peak
    (it restarts at baseline; collects after the restart
    re-derive it, and a window that elapsed wholly unobserved
    drops unverifiable in :meth:`OutcomeTracker.observe`
    rather than failing on a peak nobody saw). Ban expiry
    needs no row: it is a function of the absolute tick, so a
    ban that expired during downtime reads expired on the
    first live clock.
    """
    tracker = OutcomeTracker()
    for row in _sorted_rows(events):
        parsed = _classify_row(row)
        if parsed is None:
            continue
        kind, route_id, m = parsed
        if kind == "outcome_expected":
            if route_id in tracker._pending:
                continue
            deadline = int(m.group("deadline"))
            goal = m.group("goal")
            tracker._pending[route_id] = Expectation(
                need=route_id[0], route=route_id[1],
                metric=m.group("metric"),
                baseline=int(m.group("baseline")),
                start_tick=deadline - ROUTE_WINDOWS[route_id[1]],
                deadline=deadline,
                goal_key="" if goal == "no goal key" else goal,
                action=m.group("action"), rebuilt=True)
            continue
        if kind == "outcome_cleared":
            tracker._pending.pop(route_id, None)
            tracker._failed.pop(route_id, None)
            continue
        tracker._pending.pop(route_id, None)
        if kind == "outcome_verified":
            tracker._failed.pop(route_id, None)
        elif kind == "outcome_failed":
            abs_tick = row.get("abs_tick")
            if type(abs_tick) is not int:
                continue
            tracker._failed[route_id] = (
                abs_tick + FAIL_BAN_WINDOWS
                * ROUTE_WINDOWS[route_id[1]],
                m.group("reason").strip() or "unknown cause",
                abs_tick, m.group("action"))
    return tracker
