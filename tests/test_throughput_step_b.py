"""Unit tests for throughput step B: per-domain budgets + aging +
a correct tiebreak (action-throughput-design.md §3 Option B).

- Survival (threat P1/P2 + needs P1/P2) gets 2 slots/tick; production
  + nobles + expansion share 1 slot — effective cap 3/tick, but
  the third slot can only be spent outside survival.
- Aging: a decision deferred N game ticks runs N // 5 priority
  steps hotter, floored at 1 — reusing step E's
  ``_deferred_first_seen`` map, so no second tracking mechanism.
- Tiebreak: sort by (effective priority, domain rank) with threat
  first, replacing the alphabetical tiebreak that ranked expansion
  above threat at equal priority.

All offline: decide/act are mocked where the exact Decision stream
is controlled, real where the sort itself is under test; the
fixture state stands in for the live fort — no game, no daemon,
no RPC. The batch-verification composition (step A) is pinned
per-budget: a batch failure does not free its slot, a failed
action does.
"""

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.clock import absolute_tick_from_state  # noqa: E402
from dfagent_harness.daemon import DaemonConfig  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    STARVED_AGE_TICKS,
    Decision,
    Journal,
    Planner,
    _coerce_budget,
    _decision_sort_key,
    _is_survival_decision,
    decide,
    domain_rank,
    effective_priority,
)
from dfagent_harness.postcondition import Verdict  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "observe-athelunol.json"


def load_state() -> dict:
    return json.loads(FIXTURE.read_text())


def _sites():
    return {
        "workshop_sites": [(97, 96, 175), (96, 96, 175),
                           (98, 96, 175)],
        "bed_origin": (90, 90, 175),
        "bed_sites": [(92, 90, 175), (93, 90, 175)],
        "farm_site": (90, 95, 175),
        "food_stockpile_box": (93, 87, 176, 97, 91, 176),
    }


def _dig_site():
    return {"stairs": (97, 97, 175),
            "room": (94, 94, 174, 100, 100, 174),
            "stage": "upstairs"}


def _complete_shelter(state):
    """Door in the shelter doorway + Shelter burrow, so the
    sealable-shelter route is done and §5's dig is the dig
    under test (route owns the dig until the seal exists)."""
    state["buildings"]["list"].append({
        "id": 41, "type": "Door", "type_id": 8,
        "x1": 98, "y1": 97, "x2": 98, "y2": 97, "z": 174,
        "center": [98, 97, 174], "construction_stage": 3,
        "jobs": 0, "contained_items": 1, "forbidden": False})
    state["burrows"]["burrows"] = [
        {"id": 0, "name": "Shelter", "tiles": 9, "units": []}]
    return state


def _ok_act():
    result = mock.Mock()
    result.ok = True
    result.reason = "done"
    result.fix = None
    result.error_kind = None
    return result


def _fail_act(reason="cannot"):
    result = mock.Mock()
    result.ok = False
    result.reason = reason
    result.fix = None
    result.error_kind = "precondition"
    return result


def _brew(building_id=8, goal_key="drink:brew"):
    return Decision(priority=1, domain="needs",
                    decision="brew drink", reason="drink 2 < 20",
                    action="queue_job",
                    kwargs={"job": "brew", "building_id": building_id},
                    goal_key=goal_key)


def _gather(box=(10, 10, 175, 12, 12, 175), goal_key="needs:gather"):
    return Decision(priority=2, domain="needs",
                    decision="gather plants", reason="no brewable",
                    action="designate_gather",
                    kwargs={"box": list(box)},
                    goal_key=goal_key)


def _dig(box=(20, 20, 175, 22, 22, 175), goal_key="expansion:dig"):
    return Decision(priority=5, domain="expansion",
                    decision="dig room", reason="need space",
                    action="designate_dig",
                    kwargs={"box": list(box), "mode": "dig"},
                    goal_key=goal_key)


def _planner(tmp, survival=2, other=1, lock=None):
    journal = Journal(Path(tmp) / "j.db")
    planner = Planner(client=object(), journal=journal,
                      backoff_s=60.0,
                      max_actions_per_tick=survival,
                      max_other_actions_per_tick=other,
                      lock=lock)
    return planner


def _tick(planner, state, decisions, act_result=None):
    """Run one tick with decide/act mocked; returns records."""
    if act_result is None:
        act_result = _ok_act()
    with mock.patch("dfagent_harness.planner.decide",
                    return_value=list(decisions)), \
            mock.patch("dfagent_harness.planner.act",
                       return_value=act_result):
        return planner.tick(state, manager=True, sites=_sites())


class DomainRankTests(unittest.TestCase):
    def test_known_domains_in_design_order(self):
        self.assertEqual(
            [domain_rank(d) for d in
             ("threat", "needs", "production", "nobles",
              "expansion")],
            [0, 1, 2, 3, 4])

    def test_unknown_or_malformed_domain_sorts_last(self):
        for bad in ("bogus", "", None, 42, True, ["threat"]):
            with self.subTest(bad=bad):
                self.assertEqual(domain_rank(bad), 5)


class EffectivePriorityTests(unittest.TestCase):
    def test_no_deferral_is_static_priority(self):
        self.assertEqual(effective_priority(5, 0), 5)
        self.assertEqual(effective_priority(1, 0), 1)

    def test_one_step_per_five_ticks(self):
        self.assertEqual(effective_priority(5, 4), 5)
        self.assertEqual(effective_priority(5, 5), 4)
        self.assertEqual(effective_priority(5, 10), 3)
        self.assertEqual(effective_priority(5, 15), 2)
        self.assertEqual(effective_priority(5, 20), 1)

    def test_floors_at_one(self):
        # A P5 item deferred 25 ticks runs at effective P1 —
        # and a P1 item deferred forever never goes below 1.
        self.assertEqual(effective_priority(5, 25), 1)
        self.assertEqual(effective_priority(5, 1000), 1)
        self.assertEqual(effective_priority(1, 1000), 1)

    def test_negative_deferral_reads_as_zero(self):
        self.assertEqual(effective_priority(5, -3), 5)

    def test_malformed_input(self):
        cases = [
            ("string priority", "5", 0),
            ("bool priority", True, 0),
            ("None priority", None, 0),
            ("float priority", 5.0, 0),
            ("string deferral", 5, "old"),
            ("bool deferral", 5, True),
            ("None deferral", 5, None),
            ("float deferral", 5, 2.5),
        ]
        for name, priority, ticks in cases:
            with self.subTest(name=name):
                with self.assertRaises(TypeError):
                    effective_priority(priority, ticks)


class BudgetCoercionTests(unittest.TestCase):
    def test_valid_budgets(self):
        self.assertEqual(_coerce_budget(2, "b"), 2)
        self.assertEqual(_coerce_budget(0, "b"), 0)
        self.assertEqual(_coerce_budget(2.0, "b"), 2)

    def test_negative_clamps_to_zero(self):
        self.assertEqual(_coerce_budget(-1, "b"), 0)
        self.assertEqual(_coerce_budget(-3.0, "b"), 0)

    def test_malformed_input(self):
        cases = [
            ("string", "2"),
            ("bool", True),
            ("fractional float", 2.5),
            ("None", None),
            ("list", [2]),
        ]
        for name, value in cases:
            with self.subTest(name=name):
                with self.assertRaises(TypeError):
                    _coerce_budget(value, "b")


class SurvivalBucketTests(unittest.TestCase):
    def _dec(self, priority, domain):
        return Decision(priority=priority, domain=domain,
                        decision="d", reason="r", action="queue_job",
                        kwargs={}, goal_key="k")

    def test_survival_set_is_threat_p1_p2_and_needs_p1_p2(self):
        # Threat P2 joined in safety-net-threat: the sealable-
        # shelter route is P2 threat and deferred behind aged
        # craft relief in the non-survival budget.
        self.assertTrue(_is_survival_decision(
            self._dec(1, "threat")))
        self.assertTrue(_is_survival_decision(
            self._dec(2, "threat")))
        self.assertTrue(_is_survival_decision(
            self._dec(1, "needs")))
        self.assertTrue(_is_survival_decision(
            self._dec(2, "needs")))

    def test_everything_else_is_non_survival(self):
        cases = [
            (3, "threat"),
            (3, "needs"), (5, "needs"),
            (1, "production"), (1, "nobles"), (1, "expansion"),
            (5, "bogus"),
        ]
        for priority, domain in cases:
            with self.subTest(priority=priority, domain=domain):
                self.assertFalse(_is_survival_decision(
                    self._dec(priority, domain)))


class TiebreakTests(unittest.TestCase):
    """Real decide(): a P1 threat hold and a P1 still build fire
    on the same tick. The alphabetical tiebreak ranked needs
    above threat, so the still sorted first; the explicit rank
    puts the hold first — the ordering bug the design names."""

    def test_p1_threat_beats_p1_needs(self):
        state = load_state()
        citizen = state["units"]["citizens"][0]
        pos = citizen["pos"]
        state["units"]["hostiles"] = [
            {"id": 9001, "name": "eagle", "race": "BIRD_EAGLE",
             "pos": [pos[0] + 2, pos[1], pos[2]]}]
        state["units"]["hostile_count"] = 1
        state["stocks"]["drink_units"] = 1
        decisions = decide(state, sites=_sites())
        by_goal = {d.goal_key: d for d in decisions}
        self.assertIn("threat:hold", by_goal)
        self.assertIn("drink:still", by_goal)
        hold = decisions.index(by_goal["threat:hold"])
        still = decisions.index(by_goal["drink:still"])
        self.assertLess(hold, still)
        # The sort key is effective priority — the stored
        # priority field is untouched audit truth.
        self.assertEqual(by_goal["threat:hold"].priority, 1)
        self.assertEqual(by_goal["drink:still"].priority, 1)


class AgingSortTests(unittest.TestCase):
    """Real decide() on the fixture fort: a P2 labor toggle, a
    P4 carpenter build, a P2 stone-supply dig and a P5 stockpile
    fire. Aging is step E's first-seen map, passed in — no
    second mechanism."""

    def _decisions(self, **kw):
        state = _complete_shelter(load_state())
        return decide(state, sites=_sites(),
                      dig_site=_dig_site(), **kw)

    def _index(self, decisions, goal_key):
        return [d.goal_key for d in decisions].index(goal_key)

    def test_no_aging_is_static_order(self):
        # Stone-supply: the dig is needs P2, ahead of the P4
        # carpenter build at static priority.
        decisions = self._decisions()
        self.assertLess(self._index(decisions, "expansion:dig"),
                        self._index(decisions,
                                    "production:carpenter"))

    def test_aged_ten_ticks_outranks_p4(self):
        state = load_state()
        now = absolute_tick_from_state(state)
        decisions = self._decisions(
            deferred_first_seen={"expansion:dig": now - 10},
            now_tick=now)
        # Aged: ahead of the P4 carpenter and of the P2 labor
        # toggle (the dig itself is P2 since stone-supply, so
        # aging lifts it clear of both).
        self.assertLess(self._index(decisions, "expansion:dig"),
                        self._index(decisions,
                                    "production:carpenter"))
        self.assertLess(self._index(decisions, "expansion:dig"),
                        self._index(decisions, "labor:MINE:15197"))

    def test_aged_twenty_five_ticks_runs_at_effective_p1(self):
        state = load_state()
        now = absolute_tick_from_state(state)
        decisions = self._decisions(
            deferred_first_seen={"expansion:dig": now - 25},
            now_tick=now)
        self.assertEqual(decisions[0].goal_key, "expansion:dig")
        # The stored priority is still 2 (stone-supply needs
        # P2) — only the sort key aged, never the journaled
        # priority.
        self.assertEqual(decisions[0].priority, 2)

    def test_aged_appoints_beat_aged_production(self):
        # R2-5 live scratch: aging floors every once-deferred
        # decision at effective P1 (one planner tick advances
        # thousands of game ticks), so with domain rank as the
        # only tiebreak aged P4 production preempted the P2
        # manager / P3 broker appoints every tick. Static
        # priority breaks the effective tie first.
        state = load_state()
        state["buildings"]["list"].append(
            {"id": 99, "type": "TradeDepot", "subtype": None,
             "center": [112, 101, 175]})
        now = absolute_tick_from_state(state)
        aged = {k: now - 10000 for k in (
            "production:carpenter", "nobles:manager",
            "nobles:broker")}
        decisions = decide(state, sites=_sites(),
                           dig_site=_dig_site(), manager=False,
                           broker=False,
                           deferred_first_seen=aged, now_tick=now)
        self.assertLess(self._index(decisions, "nobles:manager"),
                        self._index(decisions,
                                    "production:carpenter"))
        self.assertLess(self._index(decisions, "nobles:broker"),
                        self._index(decisions,
                                    "production:carpenter"))

    def test_malformed_aging_input_degrades_to_no_aging(self):
        state = load_state()
        now = absolute_tick_from_state(state)
        base = [d.goal_key for d in self._decisions()]
        cases = [
            ("non-dict map",
             {"deferred_first_seen": "junk", "now_tick": now}),
            ("non-int clock",
             {"deferred_first_seen": {"expansion:dig": now - 25},
              "now_tick": "soon"}),
            ("non-int first-seen",
             {"deferred_first_seen": {"expansion:dig": "old"},
              "now_tick": now}),
            ("bool first-seen",
             {"deferred_first_seen": {"expansion:dig": True},
              "now_tick": now}),
            ("first-seen in the future",
             {"deferred_first_seen": {"expansion:dig": now + 100},
              "now_tick": now}),
        ]
        for name, kw in cases:
            with self.subTest(name=name):
                aged = [d.goal_key for d in self._decisions(**kw)]
                self.assertEqual(aged, base)


def _craft():
    # Live shape (THR-B bar 2): craft relief is needs P4,
    # queue_job on the craftsdwarf's workshop (stress_relief).
    return Decision(priority=4, domain="needs",
                    decision="make a wood craft (craft relief)",
                    reason="a citizen's CraftObject need is "
                           "deeply unmet",
                    action="queue_job",
                    kwargs={"building_id": 12,
                            "job": "make_craft", "count": 1},
                    goal_key="needs:craft")


def _fresh_production(goal_key="production:fresh"):
    return Decision(priority=1, domain="production",
                    decision="queue production", reason="want",
                    action="queue_job",
                    kwargs={"building_id": 8, "job": "make_barrel",
                            "count": 1},
                    goal_key=goal_key)


def _threat_hold():
    return Decision(priority=1, domain="threat",
                    decision="shelter: hold inside",
                    reason="hostile near the doorway",
                    action="queue_job",
                    kwargs={"building_id": 8, "job": "brew"},
                    goal_key="threat:shelter")


class StarvedPromotionTests(unittest.TestCase):
    """THR-B bar 2: an aged row promoted INTO execution.

    Live 2026-12-13: needs:craft P4 (effective P1) deferred at
    ages 3215 -> 13712 -> 26544 behind each tick's fresh P1
    production — aging saturates at the effective floor, the
    R2-5 static tiebreak then always favours the fresh P1, and
    the non-survival budget is one slot. Past
    STARVED_AGE_TICKS the aged row queues oldest-first ahead of
    fresh non-survival work, still behind survival."""

    def _order(self, decisions, ages):
        return [d.goal_key for d in sorted(
            decisions,
            key=lambda d: _decision_sort_key(d, ages))]

    def test_below_threshold_fresh_p1_still_wins(self):
        # Age 3215 (first live deferral): aged to effective P1,
        # but not starved — normal order, fresh P1 first.
        self.assertLess(3215, STARVED_AGE_TICKS)
        self.assertEqual(
            self._order([_craft(), _fresh_production()],
                        {"needs:craft": 3215}),
            ["production:fresh", "needs:craft"])

    def test_starved_craft_beats_fresh_p1_production(self):
        # Age 13712 (second live deferral): starved — the aged
        # P4 takes the slot ahead of fresh P1 production.
        self.assertGreaterEqual(13712, STARVED_AGE_TICKS)
        self.assertEqual(
            self._order([_fresh_production(), _craft()],
                        {"needs:craft": 13712}),
            ["needs:craft", "production:fresh"])

    def test_threat_p1_still_first_over_starved(self):
        self.assertEqual(
            self._order(
                [_craft(), _fresh_production(), _threat_hold()],
                {"needs:craft": 26544}),
            ["threat:shelter", "needs:craft",
             "production:fresh"])

    def test_survival_p2_still_ahead_of_starved(self):
        # The seal route (threat P2) and needs P2 never queue
        # behind a starved craft.
        seal = Decision(priority=2, domain="threat",
                        decision="build shelter door", reason="seal",
                        action="queue_job",
                        kwargs={"building_id": 8, "job": "brew"},
                        goal_key="threat:seal-door")
        self.assertEqual(
            self._order([_craft(), seal, _gather()],
                        {"needs:craft": 26544}),
            ["threat:seal-door", "needs:gather", "needs:craft"])

    def test_starved_queue_is_oldest_first(self):
        # A newly-starved P2 cannot jump an older starved P4:
        # oldest-first is what bounds every wait.
        appoint = Decision(priority=2, domain="nobles",
                           decision="appoint a manager",
                           reason="no manager",
                           action="queue_job",
                           kwargs={"building_id": 8, "job": "brew"},
                           goal_key="nobles:manager")
        ages = {"needs:craft": 26544,
                "nobles:manager": STARVED_AGE_TICKS}
        self.assertEqual(
            self._order([appoint, _craft()], ages),
            ["needs:craft", "nobles:manager"])
        # Equal starved ages: static priority decides (the
        # R2-5 appoints-over-production order, preserved).
        ages["needs:craft"] = STARVED_AGE_TICKS
        self.assertEqual(
            self._order([_craft(), appoint], ages),
            ["nobles:manager", "needs:craft"])

    def test_starved_executes_in_tick_under_fresh_pressure(self):
        # Sort composed with the budgets through Planner.tick
        # (act mocked, as in BudgetTickTests): threat P1
        # executes first on the survival budget, the starved
        # craft takes the one non-survival slot, fresh P1
        # production defers with its age journaled.
        state = load_state()
        now = absolute_tick_from_state(state)
        decisions = [_fresh_production(), _craft(),
                     _threat_hold()]
        decisions.sort(key=lambda d: _decision_sort_key(
            d, {"needs:craft": 13712}))
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, survival=2, other=1)
            planner._deferred_first_seen["needs:craft"] = \
                now - 13712
            records = _tick(planner, state, decisions)
            self.assertEqual(
                [(r["goal_key"], r["status"]) for r in records],
                [("threat:shelter", "executed"),
                 ("needs:craft", "executed"),
                 ("production:fresh", "deferred")])
            planner.journal.close()

    def test_fresh_stream_cannot_starve_past_threshold(self):
        # Tick after tick of fresh P1 production: the craft
        # defers while young, executes once starved — the wait
        # is bounded by the threshold, not by the stream.
        state = load_state()
        now = absolute_tick_from_state(state)
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, survival=2, other=1)
            planner._deferred_first_seen["needs:craft"] = \
                now - 3215
            for age in (3215, 13712):
                decisions = [_craft(),
                             _fresh_production(
                                 f"production:fresh-{age}")]
                decisions.sort(key=lambda d: _decision_sort_key(
                    d, {"needs:craft": age}))
                records = _tick(planner, state, decisions)
                by_goal = {r["goal_key"]: r["status"]
                           for r in records}
                if age < STARVED_AGE_TICKS:
                    self.assertEqual(by_goal["needs:craft"],
                                     "deferred")
                else:
                    self.assertEqual(by_goal["needs:craft"],
                                     "executed")
            planner.journal.close()


class BudgetTickTests(unittest.TestCase):
    """tick() with mocked decide(): the slot accounting itself."""

    def test_non_survival_slot_fires_while_survival_full(self):
        # Two survival items fill the survival budget — the
        # expansion dig still runs on the shared other slot.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, survival=2, other=1)
            records = _tick(planner, state,
                            [_brew(), _gather(), _dig()])
            self.assertEqual(
                [(r["goal_key"], r["status"]) for r in records],
                [("drink:brew", "executed"),
                 ("needs:gather", "executed"),
                 ("expansion:dig", "executed")])
            planner.journal.close()

    def test_survival_cannot_spend_the_third_slot(self):
        # Three survival items, survival budget 2: the third
        # defers even though the other slot is free — the third
        # slot can only be spent outside survival.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, survival=2, other=1)
            records = _tick(planner, state,
                            [_brew(), _gather(),
                             _brew(9, "drink:brew-2")])
            self.assertEqual(
                [(r["goal_key"], r["status"]) for r in records],
                [("drink:brew", "executed"),
                 ("needs:gather", "executed"),
                 ("drink:brew-2", "deferred")])
            # The journal row carries the reason: the third slot
            # is the other budget's, and survival cannot spend it.
            rows = planner.journal.recent_decisions(limit=10)
            deferred = [r for r in rows
                        if r["status"] == "deferred"]
            self.assertEqual(len(deferred), 1)
            self.assertIn("survival", deferred[0]["result"])
            planner.journal.close()

    def test_other_budget_zero_is_the_old_single_cap(self):
        # The old behaviour is expressible, not lost: with the
        # other budget at 0 the dig defers exactly as it did
        # under the single cap of 2.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, survival=2, other=0)
            records = _tick(planner, state,
                            [_brew(), _gather(), _dig()])
            self.assertEqual(
                [r["status"] for r in records],
                ["executed", "executed", "deferred"])
            rows = planner.journal.recent_decisions(limit=10)
            deferred = [r for r in rows
                        if r["status"] == "deferred"]
            self.assertEqual(len(deferred), 1)
            self.assertIn("non-survival", deferred[0]["result"])
            planner.journal.close()

    def test_defaults_are_two_plus_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal)
            self.assertEqual(planner.max_actions_per_tick, 2)
            self.assertEqual(planner.max_other_actions_per_tick, 1)
            journal.close()

    def test_malformed_budget_raises_at_construction(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            with self.assertRaises(TypeError):
                Planner(client=object(), journal=journal,
                        max_actions_per_tick="2")
            with self.assertRaises(TypeError):
                Planner(client=object(), journal=journal,
                        max_other_actions_per_tick=True)
            journal.close()

    def test_batch_failure_keeps_its_own_budget_slot(self):
        # Step A, composed with step B: the slot is consumed
        # provisionally on the action's own ok, so a
        # batch-verification failure does NOT free the survival
        # slot for the next survival decision — all three
        # decisions here are survival, so the other budget
        # never comes into it.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, survival=2, other=1,
                               lock=threading.RLock())
            decisions = [_brew(8, "drink:brew"),
                         _gather(goal_key="needs:gather"),
                         _brew(9, "drink:brew-2")]
            with mock.patch.object(
                    Planner, "_collect_batch_state",
                    return_value={"stocks": {}}), \
                    mock.patch.object(
                        Planner, "_verify_against",
                        side_effect=[
                            Verdict("fail", "no new brew jobs"),
                            Verdict("pass", "gather landed")]):
                records = _tick(planner, state, decisions)
            self.assertEqual(
                [(r["goal_key"], r["status"], r["ok"])
                 for r in records],
                [("drink:brew", "failed", False),
                 ("needs:gather", "executed", True),
                 ("drink:brew-2", "deferred", None)])
            planner.journal.close()

    def test_failed_action_frees_its_own_budget_slot(self):
        # A failed action claims nothing (VG-47): the survival
        # slot goes to the next survival decision, and the other
        # slot still fires — the freed-tick behaviour is
        # unchanged by batching or by budgets.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, survival=2, other=1)
            decisions = [_brew(8, "drink:brew"),
                         _gather(goal_key="needs:gather"),
                         _dig(goal_key="expansion:dig")]
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=list(decisions)), \
                    mock.patch("dfagent_harness.planner.act",
                               side_effect=[_fail_act("shortage"),
                                            _ok_act(), _ok_act()]):
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(
                [(r["goal_key"], r["status"], r["ok"])
                 for r in records],
                [("drink:brew", "failed", False),
                 ("needs:gather", "executed", True),
                 ("expansion:dig", "executed", True)])
            planner.journal.close()


class ConfigTests(unittest.TestCase):
    def test_defaults_are_two_plus_one(self):
        config = DaemonConfig()
        self.assertEqual(config.planner_max_actions, 2)
        self.assertEqual(config.planner_other_actions, 1)

    def test_from_dict_reads_the_new_key(self):
        config = DaemonConfig.from_dict(
            {"planner_max_actions": 3, "planner_other_actions": 2})
        self.assertEqual(config.planner_max_actions, 3)
        self.assertEqual(config.planner_other_actions, 2)

    def test_old_config_file_still_loads(self):
        # A config.json written before step B has no
        # planner_other_actions key: the default applies, and
        # planner_max_actions still means the survival budget.
        config = DaemonConfig.from_dict(
            {"planner_max_actions": 2})
        self.assertEqual(config.planner_other_actions, 1)


class StarvationTickTests(unittest.TestCase):
    """Real decide() through Planner.tick, act() mocked: the P5
    dig behind a permanent P4 carpenter (and a P2 labor toggle)
    in the shared other budget. The clock advances 5 game ticks
    per tick, so the dig ages one step per tick."""

    def test_p2_dig_runs_within_four_ticks(self):
        state = _complete_shelter(load_state())
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, survival=2, other=1)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=_ok_act()):
                first = planner.tick(state, manager=True,
                                     sites=_sites(),
                                     dig_site=_dig_site())
                by_goal = {r["goal_key"]: r["status"] for r in first}
                # Stone-supply: the dig is needs P2 and takes a
                # survival slot on tick 1 (it was P5 expansion
                # and deferred behind the P4 carpenter).
                if by_goal.get("expansion:dig") == "executed":
                    planner.journal.close()
                    return
                executed_at = None
                for n in range(2, 5):
                    state["status"]["year_tick"] += 5
                    records = planner.tick(
                        state, manager=True, sites=_sites(),
                        dig_site=_dig_site())
                    by_goal = {r["goal_key"]: r["status"]
                               for r in records}
                    if by_goal.get("expansion:dig") == "executed":
                        executed_at = n
                        break
                self.assertIsNotNone(
                    executed_at,
                    "P2 dig never executed within 4 ticks")
            planner.journal.close()


if __name__ == "__main__":
    unittest.main()
