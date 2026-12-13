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

from dataclasses import dataclass, field
from typing import Any, Optional

__all__ = [
    "Expectation",
    "OutcomeTracker",
    "ROUTE_LADDERS",
    "ROUTE_WINDOWS",
    "classify",
    "metric_values",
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
    "drink": ("brew", "gather", "farm"),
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
    ("drink", "gather"): "brewable_units",
    ("drink", "farm"): "farm_plots",
}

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
    butcher_shops: Optional[int] = None
    farm_plots: Optional[int] = None
    if isinstance(buildings, list) and s.get("has_buildings"):
        butcher_shops = sum(
            1 for b in buildings
            if isinstance(b, dict) and b.get("type") == "Workshop"
            and b.get("subtype") == "Butchers")
        farm_plots = sum(
            1 for b in buildings
            if isinstance(b, dict) and b.get("type") == "FarmPlot")
    return {
        "eat_now": _int_or_none(s.get("eat_now")),
        "drink": _int_or_none(s.get("drink")),
        "meals": meals,
        "brewable_units": brewable,
        "butcher_shops": butcher_shops,
        "farm_plots": farm_plots,
    }


def classify(action: Any, kwargs: Any,
             goal_key: Any) -> Optional[tuple[str, str]]:
    """(need, route) for an executed action, or None.

    Classification is by what the action DOES, with the goal key
    naming the need when the action serves both (gather). A
    model gather with no goal key defaults to food — edible
    yield is the stricter test, and a brewable-only yield then
    fails over to cook/butcher instead of passing silently.
    Malformed action/kwargs/goal_key classify as None.
    """
    if not isinstance(action, str) or not action:
        return None
    kw = kwargs if isinstance(kwargs, dict) else {}
    goal = goal_key if isinstance(goal_key, str) else ""
    if action in ("designate_gather", "task:gather"):
        return ("drink", "gather") if goal.startswith("drink") \
            else ("food", "gather")
    if action == "task:cook" or (
            action == "manager_order_create"
            and kw.get("job_type") == "PrepareMeal"):
        return ("food", "cook")
    if action == "task:brew" or (
            action == "queue_job"
            and kw.get("job") in ("brew", "brew_fruit")):
        return ("drink", "brew")
    if action == "build_workshop" and kw.get("kind") == "butcher":
        return ("food", "butcher")
    if action == "build_workshop" and kw.get("kind") == "fishery":
        return ("food", "fish")
    if action == "queue_job" \
            and kw.get("job") == "prepare_raw_fish":
        return ("food", "fish")
    if action == "labor_toggle" and kw.get("on") is True \
            and kw.get("labor") in ("FISH", "CLEAN_FISH"):
        return ("food", "fish")
    if action in ("build_farm_plot", "set_farm_crop"):
        # A crop set is the farm route's second half; its metric
        # (plot count) will not rise, so only the plot build
        # records an expectation — see record().
        return ("drink", "farm") if goal.startswith("drink") \
            else ("food", "farm")
    return None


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
    """Pending expectations + failed-route bans, per Planner run.

    Not persisted: a restart forgets pending expectations (the
    next survival action re-records one) and bans (a route gets
    one fresh chance after a restart, then fails again on
    evidence). Persisting bans across restarts is deliberately
    not done here — the journal carries the outcome_failed rows
    for a future rebuild, like the loop blocks.
    """

    def __init__(self) -> None:
        self._pending: dict[tuple[str, str], Expectation] = {}
        # (need, route) -> (ban_until_tick, reason)
        self._failed: dict[tuple[str, str], tuple[int, str]] = {}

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
        if action == "set_farm_crop":
            return None
        if route_id in self._pending:
            return None
        metric = _ROUTE_METRIC[route_id]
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
                    self._failed[route_id] = (ban_until, reason)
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
        for route_id, (ban_until, _reason) in list(
                self._failed.items()):
            if now_tick >= ban_until:
                del self._failed[route_id]
        return verdicts

    # -- queries ----------------------------------------------------

    def failed_routes(self, need: str,
                      now_tick: Any) -> dict[str, str]:
        """{route: reason} currently banned for ``need``."""
        if type(now_tick) is not int:
            return {}
        return {route: reason
                for (n, route), (ban_until, reason)
                in self._failed.items()
                if n == need and now_tick < ban_until}

    def is_failed(self, need: str, route: str,
                  now_tick: Any) -> bool:
        return route in self.failed_routes(need, now_tick)

    def pending(self) -> list[Expectation]:
        return list(self._pending.values())

    def clear_need(self, need: str) -> None:
        """The need recovered: bans and pending expectations for
        it are moot. A later shortage starts the ladder fresh."""
        self._pending = {k: v for k, v in self._pending.items()
                         if k[0] != need}
        self._failed = {k: v for k, v in self._failed.items()
                        if k[0] != need}
