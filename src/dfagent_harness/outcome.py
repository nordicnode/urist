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
    "ROUTE_WINDOWS",
    "classify",
    "metric_values",
    "rebuild_outcome",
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
        "total_barrels": _int_or_none(
            by_type.get("BARREL")) if by_type else None,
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
    if action == "queue_job" and kw.get("job") == "make_barrel":
        return ("drink", "barrels")
    if action == "build_workshop" \
            and kw.get("kind") == "carpenter" \
            and goal.startswith("drink"):
        return ("drink", "barrels")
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
    if action in ("build_farm_plot", "set_farm_crop", "task:farm"):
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
        if action in ("set_farm_crop", "task:farm"):
            # Planting does not raise the plot-count metric; only
            # the plot build records an expectation. Classify
            # still maps task:farm to the farm route so a banned
            # farm route drops repeat task:farm proposals instead
            # of looping (34 failed proposals, Zokunthob).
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
    route/metric pair that disagrees with ``_ROUTE_METRIC``, an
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
    if not isinstance(events, list):
        return tracker
    rows = [r for r in events if isinstance(r, dict)]
    rows.sort(key=lambda r: r.get("id")
              if type(r.get("id")) is int else 0)
    for row in rows:
        kind = row.get("kind")
        detail = row.get("detail")
        if not isinstance(detail, str):
            continue
        detail = detail.strip()
        if kind == "outcome_expected":
            m = _EXPECTED_DETAIL.match(detail)
            if m is None:
                continue
            route_id = (m.group("need"), m.group("route"))
            if _ROUTE_METRIC.get(route_id) != m.group("metric"):
                continue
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
            m = _CLEARED_DETAIL.match(detail)
            if m is None:
                continue
            route_id = (m.group("need"), m.group("route"))
            tracker._pending.pop(route_id, None)
            tracker._failed.pop(route_id, None)
            continue
        if kind not in ("outcome_verified", "outcome_failed",
                        "outcome_dropped"):
            continue
        m = _VERDICT_DETAIL.match(detail)
        if m is None:
            continue
        route_id = (m.group("need"), m.group("route"))
        if route_id not in _ROUTE_METRIC:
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
