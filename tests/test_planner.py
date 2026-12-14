"""Unit tests for the phase-4 planner (decide rules, journal, goals).

Decisions are tested against fixture states built from the real
phase-1 observe dump (tests/fixtures/observe-athelunol.json) with
targeted mutations — no game needed.
"""

import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.planner import (  # noqa: E402
    Decision,
    Journal,
    Planner,
    SAFETY_NET_REASON,
    _bed_sites,
    _brew_affordable,
    _brew_short_on_plants,
    _cook_affordable,
    _distressed,
    _first_free_site,
    _safety_net_decisions,
    decide,
    rebuild_craft_futility,
    rebuild_loop_blocks,
    recent_death_needs,
    state_summary,
)
from dfagent_harness import actions, digging  # noqa: E402
from dfagent_harness.stone_dig import next_dig_plan  # noqa: E402
from dfagent_harness.actions import ActionResult  # noqa: E402
from dfagent_harness.assembler import _history  # noqa: E402
from dfagent_harness.daemon import evaluate_goal  # noqa: E402
from dfagent_harness.decision_llm import ModelAttempt  # noqa: E402
from dfagent_harness.death_backfill import (  # noqa: E402
    RefutedDeath,
    journal_refuted_deaths,
    refuted_death_detail,
)
from dfagent_harness.store import Store, diagnose_death  # noqa: E402
from test_actions import FakeGame as _ActionsFakeGame  # noqa: E402
from test_actions import _run_with_fake as _run_with_fake_game  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "observe-athelunol.json"


def load_state() -> dict:
    return json.loads(FIXTURE.read_text())


def _set_stock(state: dict, **kw: int) -> None:
    for key, value in kw.items():
        state["stocks"][key] = value


def _add_building(state: dict, type_: str, subtype=None, bid=99):
    entry = {"id": bid, "type": type_, "type_id": 0,
             "x1": 88, "y1": 85, "x2": 90, "y2": 87, "z": 42,
             "center": [89, 86, 42], "construction_stage": 3,
             "jobs": 0, "contained_items": 0}
    if subtype is not None:
        entry["subtype"] = subtype
    state["buildings"]["list"].append(entry)
    summary = state["buildings"]["summary"]
    for e in summary:
        if e["type"] == type_:
            e["count"] += 1
            break
    else:
        summary.append({"type": type_, "count": 1})
    state["buildings"]["count"] = len(state["buildings"]["list"])


def _add_food_stockpile(state: dict, bid=98):
    """A food stockpile in the live buildings.lua shape
    (stockpile_categories from settings.flags) — isolates tests
    whose subject is not food storage (food-buffer-rot: without
    one, decide() now emits the survival storage step)."""
    _add_building(state, "Stockpile", bid=bid)
    state["buildings"]["list"][-1]["stockpile_categories"] = ["food"]


def _add_bed(state: dict, pos, bid=99):
    """A Bed building at pos, counted in the building summary.
    The bed rule reads the count (the beds < citizens gate) and
    the list for occupancy, so both must agree."""
    entry = {"id": bid, "type": "Bed", "type_id": 0,
             "x1": pos[0], "y1": pos[1], "x2": pos[0], "y2": pos[1],
             "z": pos[2], "center": list(pos),
             "construction_stage": 3, "jobs": 0,
             "contained_items": 0}
    state["buildings"]["list"].append(entry)
    summary = state["buildings"]["summary"]
    for e in summary:
        if e["type"] == "Bed":
            e["count"] += 1
            break
    else:
        summary.append({"type": "Bed", "count": 1})
    state["buildings"]["count"] = len(state["buildings"]["list"])


def _add_hostile(state: dict, pos, race="BIRD_EAGLE", uid=9001):
    state["units"]["hostiles"] = [
        {"id": uid, "name": "eagle", "race": race, "pos": list(pos)}]
    state["units"]["hostile_count"] = 1


def _add_door(state: dict, bid=41, forbidden=False):
    """An unlocked (or locked) Door building, for the seal tests."""
    _add_building(state, "Door", bid=bid)
    state["buildings"]["list"][-1]["forbidden"] = forbidden


def _sites():
    """Area-derived sites (the only source since 2026-11-26: the
    stale Athelunol WORKSHOP_SITES fallback is gone, so a build
    decision needs explicit sites). Three workshop sites (still
    takes [0], carpenter [1], kitchen [2]; origins 3 apart so
    the 3x3 footprints do not overlap — overlapping origins
    cannot all be built, live 2026-12-14), verified bed sites
    (1x1 furniture, subtype "bed" — the bed rule proposes only
    these, never a blind grid tile), a farm site, and a food
    stockpile box."""
    return {
        "workshop_sites": [(97, 96, 175), (94, 96, 175),
                           (100, 96, 175)],
        "bed_origin": (90, 90, 175),
        "bed_sites": [(92, 90, 175), (93, 90, 175)],
        "farm_site": (90, 95, 175),
        "food_stockpile_box": (93, 87, 176, 97, 91, 176),
    }


class DecideDrinkTests(unittest.TestCase):
    def test_drink_critical_no_still_builds_still_first(self):
        state = load_state()
        _set_stock(state, drink_units=2)
        decisions = decide(state, sites=_sites())
        self.assertTrue(decisions)
        first = decisions[0]
        self.assertEqual(first.domain, "needs")
        self.assertEqual(first.action, "build_workshop")
        self.assertEqual(first.kwargs["kind"], "still")

    def test_drink_critical_still_avoids_relief_build_site(self):
        # LP-26 stress fix: the relief rules run first and claim
        # the first free workshop site — the drink rule's still
        # build must take the NEXT free site, not order a second
        # build on the same tile (the old fixed [0] would collide
        # with the relief build and fail at the action).
        state = DecideStressReliefTests()._relief_state(
            craft_focus=100,
            labors=["BREWER", "HERBALIST", "MINE", "PLANT",
                    "CARPENTER"])
        _set_stock(state, drink_units=2)
        decisions = decide(state, manager=True, sites=_sites())
        kitchen = [d for d in decisions
                   if d.goal_key == "needs:meal:kitchen"]
        self.assertEqual(len(kitchen), 1)
        self.assertEqual(kitchen[0].kwargs["pos"], [97, 96, 175])
        stills = [d for d in decisions
                  if d.goal_key == "drink:still"]
        self.assertEqual(len(stills), 1)
        self.assertEqual(stills[0].kwargs["pos"], [94, 96, 175])

    def test_drink_critical_still_and_brewable_brews(self):
        state = load_state()
        _set_stock(state, drink_units=2)
        _add_building(state, "Workshop", "Still", bid=10)
        # Fixture by_material already has a brewable PLANT entry
        # (15u plump helmet, STRUCTURAL) — the DRINK entries are
        # brewed drink and do not count (2026-11-27, C3).
        decisions = decide(state)
        brews = [d for d in decisions if d.goal_key == "drink:brew"]
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].action, "queue_job")
        self.assertEqual(brews[0].kwargs["job"], "brew")
        self.assertEqual(brews[0].kwargs["building_id"], 10)

    def test_critical_brew_reason_is_stacks_led(self):
        # One brew consumes one whole STACK, so the reason cites
        # stacks first: live 2026-12-07 the units-led wording
        # ("12 brewable plant units") read as 12 brews when 3
        # stacks supported 3. Fixture: 15u plump helmet, 3
        # stacks, 15 barrels (empty_barrels falls back to the
        # total when the key is None).
        state = load_state()
        _set_stock(state, drink_units=2, brewable_stacks=3)
        _add_building(state, "Workshop", "Still", bid=10)
        decisions = decide(state)
        brews = [d for d in decisions if d.goal_key == "drink:brew"]
        self.assertEqual(len(brews), 1)
        self.assertEqual(
            brews[0].reason,
            "drink 2u (critical <= 5) with 3 brewable plant stacks "
            "(15 units) and 15 empty barrels; still #10 idle")

    def test_critical_brew_reason_units_only_without_stacks(self):
        # An old collect without the stacks key keeps the units
        # wording — the numbers it cites are still true, just
        # less precise. Fixture brewable_stacks is None.
        state = load_state()
        _set_stock(state, drink_units=2)
        _add_building(state, "Workshop", "Still", bid=10)
        decisions = decide(state)
        brews = [d for d in decisions if d.goal_key == "drink:brew"]
        self.assertEqual(len(brews), 1)
        self.assertEqual(
            brews[0].reason,
            "drink 2u (critical <= 5) with 15 brewable plant units "
            "and 15 empty barrels; still #10 idle")

    def test_drink_critical_no_brewable_gathers(self):
        state = load_state()
        _set_stock(state, drink_units=0)
        _add_building(state, "Workshop", "Still", bid=10)
        # Strip every brewable plant: PLANT-type entries (flagged
        # or, in this old fixture, unflagged and counted by the
        # type fallback). The DRINK entries stay — brewed drink
        # does not count as plants (2026-11-27, C3).
        state["stocks"]["by_material"] = [
            e for e in state["stocks"]["by_material"]
            if e.get("type") != "PLANT"]
        # An explicit gather box: without one the planner does not
        # gather at all (LP-4 — no stale-box fallback).
        decisions = decide(state, gather_box=(70, 87, 175, 92, 98, 175))
        gathers = [d for d in decisions if d.goal_key == "drink:gather"]
        self.assertEqual(len(gathers), 1)
        self.assertEqual(gathers[0].action, "designate_gather")

    def test_drink_healthy_no_drink_decision(self):
        state = load_state()  # drink 60, 7 citizens
        decisions = decide(state)
        self.assertFalse([d for d in decisions
                          if d.domain == "needs"
                          and "drink" in d.decision.lower()])


class DecideBrewShortGatherTests(unittest.TestCase):
    """Brew-short step rule (2026-12-05): when no brew can land
    for lack of brewable plants, the drink step is the gather
    for the actual blocker — not another brew, and not a
    second-still build while the fort has nothing to brew with.

    The staged shape mirrors live S2 (decisions 1497/1514):
    brewable plants in stock, but every stack held by queued
    brews, so the fail-fast refuses the next brew ("need N in
    total, have M").
    """

    BOX = (70, 87, 175, 92, 98, 175)

    def _brew_job(self):
        return {"job_type": 211,
                "reaction": "BREW_DRINK_FROM_PLANT",
                "type": "CustomReaction", "pos": [89, 86, 42]}

    def _short_state(self, drink=2, units=18, stacks=6, queued=6,
                     barrels=9):
        state = load_state()
        _set_stock(state, drink_units=drink,
                   brewable_stacks=stacks, empty_barrels=barrels)
        state["stocks"]["by_material"] = [
            {"type": "PLANT", "units": units,
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL"}]
        _add_building(state, "Workshop", "Still", bid=10)
        state["jobs"]["list"] = [self._brew_job()
                                 for _ in range(queued)]
        return state

    def _summary(self, units, stacks, queued, barrels, in_flight=0,
                 in_flight_growth=0):
        jobs = [{"job_type": 211,
                 "reaction": "BREW_DRINK_FROM_PLANT"}
                for _ in range(queued)]
        s = {"by_material": [
            {"type": "PLANT", "units": units,
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL"}],
            "jobs": jobs, "barrels": barrels}
        if stacks is not None:
            s["brewable_stacks"] = stacks
        # In-flight brews ride on citizens in the units.lua shape
        # (job_type 211 + reaction, nil when idle) — the shape a
        # live collect emits since 2026-12-05.
        if in_flight or in_flight_growth:
            s["citizen_list"] = (
                [{"job": {"type": "CustomReaction",
                          "job_type": 211,
                          "reaction": "BREW_DRINK_FROM_PLANT"}}
                 for _ in range(in_flight)]
                + [{"job": {"type": "CustomReaction",
                            "job_type": 211,
                            "reaction":
                                "BREW_DRINK_FROM_PLANT_GROWTH"}}
                   for _ in range(in_flight_growth)])
        return s

    def test_stacks_bind(self):
        self.assertTrue(_brew_short_on_plants(
            self._summary(18, 6, 6, 9)))

    def test_units_bind(self):
        self.assertTrue(_brew_short_on_plants(
            self._summary(2, None, 2, 9)))

    def test_units_bind_with_stacks_known(self):
        self.assertTrue(_brew_short_on_plants(
            self._summary(2, 6, 2, 9)))

    def test_zero_units_short(self):
        self.assertTrue(_brew_short_on_plants(
            self._summary(0, 0, 0, 9)))

    def test_barrels_bind_not_plants(self):
        self.assertFalse(_brew_short_on_plants(
            self._summary(18, 6, 0, 0)))

    def test_barrels_held_by_queued_not_plants(self):
        self.assertFalse(_brew_short_on_plants(
            self._summary(18, 6, 9, 9)))

    def test_affordable_not_short(self):
        self.assertFalse(_brew_short_on_plants(
            self._summary(18, 6, 0, 9)))

    def test_stacks_unknown_units_suffice(self):
        self.assertFalse(_brew_short_on_plants(
            self._summary(18, None, 0, 9)))

    def test_stacks_malformed_reads_unknown(self):
        self.assertFalse(_brew_short_on_plants(
            self._summary(18, "6", 0, 9)))
        self.assertTrue(_brew_short_on_plants(
            self._summary(1, "6", 1, 9)))

    def test_critical_short_plants_gathers_not_brews(self):
        decisions = decide(self._short_state(), sites=_sites(),
                           gather_box=self.BOX)
        self.assertEqual(decisions[0].goal_key, "drink:gather")
        self.assertEqual(decisions[0].action, "designate_gather")
        self.assertEqual(decisions[0].kwargs["box"], list(self.BOX))
        self.assertEqual(decisions[0].priority, 1)
        self.assertFalse([d for d in decisions
                          if d.action == "queue_job"
                          and d.kwargs.get("job") == "brew"])

    def test_critical_brew_short_reason_names_stacks_and_held(self):
        # "0 brews affordable (18u in stock)" is true but
        # explains nothing — the stock is there, the brews cannot
        # land. The reason names the binding constraint: 6
        # stacks, all 6 held by queued brews.
        decisions = decide(self._short_state(), sites=_sites(),
                           gather_box=self.BOX)
        gathers = [d for d in decisions
                   if d.goal_key == "drink:gather"]
        self.assertEqual(len(gathers), 1)
        self.assertEqual(
            gathers[0].reason,
            "drink 2u (critical <= 5) — brewable plants short: "
            "0 brews affordable (6 stacks, 6 held by "
            "queued/in-progress brews; 18u in stock); gather "
            "surface shrubs for more")

    def test_warn_brew_short_reason_names_stacks_and_held(self):
        decisions = decide(self._short_state(drink=20),
                           sites=_sites(), gather_box=self.BOX)
        gathers = [d for d in decisions
                   if d.goal_key == "drink:gather"]
        self.assertEqual(len(gathers), 1)
        # P2 since brew-warn-priority (warn chain on the
        # survival budget, was P3 non-survival).
        self.assertEqual(gathers[0].priority, 2)
        self.assertEqual(
            gathers[0].reason,
            "drink 20u (warn <= 20) — brewable plants short: "
            "0 brews affordable (6 stacks, 6 held by "
            "queued/in-progress brews; 18u in stock); gather "
            "surface shrubs for more")

    def test_brew_short_reason_units_only_without_stacks(self):
        # An old collect without the stacks key keeps the units
        # wording: 2u, both held, so 0 affordable.
        state = self._short_state(drink=2, units=2, stacks=None,
                                  queued=2)
        decisions = decide(state, sites=_sites(),
                           gather_box=self.BOX)
        gathers = [d for d in decisions
                   if d.goal_key == "drink:gather"]
        self.assertEqual(len(gathers), 1)
        self.assertEqual(
            gathers[0].reason,
            "drink 2u (critical <= 5) — brewable plants short: "
            "0 brews affordable (2u in stock); gather surface "
            "shrubs for more")

    # HELD brews (2026-12-05): the planner's brew arithmetic
    # counted only queued brews, so with brews already in flight
    # it asked for brews the fail-fast refused — live, 6 more
    # brews against 6 stacks with 6 already in progress. The
    # bar case in each test below is that shape: 6 stacks, 6
    # brews in flight, 0 queued — the old code said 6
    # affordable / not short on plants.

    def test_affordable_counts_in_flight_brews(self):
        self.assertEqual(_brew_affordable(
            self._summary(18, 6, 0, 9, in_flight=6)), 0)

    def test_affordable_counts_claimed_brew_once(self):
        # The double-count shape through the planner: one real
        # brew, queued (id 7) AND in flight (id 7) while walking
        # to the still, against 2 stacks / 2 barrels. Before the
        # fix the planner counted 2 held and said 0 affordable;
        # after, it counts 1 held and 1 more brew is affordable.
        s = self._summary(18, 2, 0, 2)
        s["jobs"] = [{"id": 7, "job_type": 211,
                      "reaction": "BREW_DRINK_FROM_PLANT"}]
        s["citizen_list"] = [{"job": {"id": 7,
                                      "type": "CustomReaction",
                                      "job_type": 211,
                                      "reaction":
                                      "BREW_DRINK_FROM_PLANT"}}]
        self.assertEqual(_brew_affordable(s), 1)

    def test_affordable_mixed_queued_and_in_flight(self):
        self.assertEqual(_brew_affordable(
            self._summary(18, 6, 3, 9, in_flight=3)), 0)

    def test_affordable_partial_in_flight(self):
        self.assertEqual(_brew_affordable(
            self._summary(18, 6, 0, 9, in_flight=2)), 4)

    def test_affordable_no_citizen_list_counts_queued_only(self):
        # Fail-open: a summary without a citizen list (an old
        # collect, or a hand-built summary) reads 0 in flight,
        # exactly as the old code did.
        self.assertEqual(_brew_affordable(
            self._summary(18, 6, 0, 9)), 6)

    def test_affordable_counts_in_flight_fruit_brews(self):
        # brews_held parity: a fruit brew holds a barrel the
        # same way a plant brew does.
        self.assertEqual(_brew_affordable(
            self._summary(18, 6, 0, 9, in_flight_growth=6)), 0)

    def test_affordable_ignores_malformed_in_flight_job(self):
        # A citizen job with no numeric job_type (an old
        # collect) is simply not counted, never an invented
        # shortage.
        s = self._summary(18, 6, 0, 9)
        s["citizen_list"] = [{"job": {"type": "CustomReaction"}}]
        self.assertEqual(_brew_affordable(s), 6)

    # Held-brew cap (stuck-brew-jobs, 2026-12-06): total held
    # brews (queued + in flight) at most 2 per sane BREWER
    # holder — the queue must not run ahead of the dwarves who
    # work it. Live: 4–6 deep batches sat past the diagnoser's
    # gate and rotted plants while waiting.

    def test_affordable_capped_at_two_per_brewer(self):
        # 2 brewers, 9 stacks / 9 barrels: 4 affordable, not 9.
        s = self._summary(18, 9, 0, 9)
        s["citizen_list"] = [
            {"labors": ["BREWER"], "mood": -1},
            {"labors": ["BREWER"], "mood": -1}]
        self.assertEqual(_brew_affordable(s), 4)

    def test_affordable_cap_counts_held(self):
        # 2 brewers, 3 brews already held: 1 more affordable.
        s = self._summary(18, 9, 3, 9)
        s["citizen_list"] = [
            {"labors": ["BREWER"], "mood": -1},
            {"labors": ["BREWER"], "mood": -1}]
        self.assertEqual(_brew_affordable(s), 1)

    def test_affordable_cap_zero_without_brewer(self):
        # Labor info present, no BREWER holder: nobody can brew,
        # so no brew is affordable — the labor rule (1b) enables
        # BREWER instead, and the brew queues once it lands.
        s = self._summary(18, 9, 0, 9)
        s["citizen_list"] = [{"labors": ["MINE"], "mood": -1}]
        self.assertEqual(_brew_affordable(s), 0)

    def test_affordable_cap_ignores_insane_brewer(self):
        # An insane brewer takes no jobs: 2 brewers, 1 Raving —
        # the cap counts the sane one only.
        s = self._summary(18, 9, 0, 9)
        s["citizen_list"] = [
            {"labors": ["BREWER"], "mood": -1},
            {"labors": ["BREWER"], "mood": 6,
             "mood_name": "Raving"}]
        self.assertEqual(_brew_affordable(s), 2)

    def test_affordable_fail_open_without_labor_info(self):
        # Citizens with no labors list at all (an old collect):
        # the cap cannot be computed, so no cap — 6 affordable.
        s = self._summary(18, 6, 0, 9)
        s["citizen_list"] = [{"job": None}, {"job": None}]
        self.assertEqual(_brew_affordable(s), 6)

    def test_in_flight_short_on_plants(self):
        self.assertTrue(_brew_short_on_plants(
            self._summary(18, 6, 0, 9, in_flight=6)))

    def test_mixed_queued_and_in_flight_short_on_plants(self):
        self.assertTrue(_brew_short_on_plants(
            self._summary(18, 6, 3, 9, in_flight=3)))

    def test_in_flight_short_needs_barrels_left(self):
        # In flight exhausts the plants, but the barrels are
        # gone too — the blocker is barrels, not plants, so no
        # gather signal.
        self.assertFalse(_brew_short_on_plants(
            self._summary(18, 6, 0, 6, in_flight=6)))

    def test_critical_in_flight_brews_gather_not_brew(self):
        # Same staged shape as the queued test above, but the
        # 6 brews are in flight on citizens, not in the world
        # job list.
        state = self._short_state(queued=0)
        # Six DISTINCT brews: distinct df.job ids, as the live
        # game issues them (one id per job — shared ids would be
        # one job, not six).
        for i, c in enumerate(state["units"]["citizens"][:6]):
            c["job"] = {"type": "CustomReaction", "job_type": 211,
                        "reaction": "BREW_DRINK_FROM_PLANT",
                        "id": i + 1, "pos": [89, 86, 42]}
        decisions = decide(state, sites=_sites(),
                           gather_box=self.BOX)
        self.assertEqual(decisions[0].goal_key, "drink:gather")
        self.assertEqual(decisions[0].action, "designate_gather")
        self.assertEqual(decisions[0].kwargs["box"], list(self.BOX))
        self.assertEqual(decisions[0].priority, 1)
        self.assertFalse([d for d in decisions
                          if d.action == "queue_job"
                          and d.kwargs.get("job") == "brew"])

    def test_critical_short_plants_no_box_holds(self):
        decisions = decide(self._short_state(), sites=_sites(),
                           gather_box=None)
        held = [d for d in decisions
                if d.goal_key == "drink:gather:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")
        self.assertIn("no brew can land", held[0].reason)
        self.assertFalse([d for d in decisions
                          if d.action == "queue_job"
                          and d.kwargs.get("job") == "brew"])

    def test_warn_short_plants_gathers(self):
        decisions = decide(self._short_state(drink=15),
                           sites=_sites(), gather_box=self.BOX)
        gathers = [d for d in decisions
                   if d.goal_key == "drink:gather"]
        self.assertEqual(len(gathers), 1)
        self.assertEqual(gathers[0].action, "designate_gather")
        self.assertEqual(gathers[0].priority, 2)
        self.assertFalse([d for d in decisions
                          if d.action == "queue_job"
                          and d.kwargs.get("job") == "brew"])

    def test_short_plants_gather_respects_backlog_cap(self):
        # LP-26 Run B: 20 GatherPlants already queued — the
        # gather the short rule wants is stripped, never
        # designated into a full backlog.
        state = self._short_state()
        state["jobs"]["list"] += [
            {"id": 9000 + i, "type": "GatherPlants",
             "pos": [40 + i, 113, 50]} for i in range(20)]
        decisions = decide(state, sites=_sites(),
                           gather_box=self.BOX)
        self.assertFalse([d for d in decisions
                          if d.action == "designate_gather"])

    def test_stock_suffices_brews_not_gathers(self):
        # 18u / 6 stacks / 9 barrels, 0 queued — and 1 brewer in
        # the fixture, so the held-brew cap (stuck-brew-jobs:
        # 2 per brewer) binds at 2, not the old x5.
        decisions = decide(self._short_state(queued=0),
                           sites=_sites(), gather_box=self.BOX)
        self.assertEqual(decisions[0].goal_key, "drink:brew")
        self.assertEqual(decisions[0].action, "queue_job")
        self.assertEqual(decisions[0].kwargs["job"], "brew")
        self.assertEqual(decisions[0].kwargs["count"], 2)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "drink:gather"])

    def test_barrels_short_makes_barrels_not_gathers(self):
        # Plants suffice but 0 empty barrels: the barrel step
        # keeps its precedence — the gather must not displace it.
        decisions = decide(
            self._short_state(queued=0, barrels=0),
            sites=_sites(), gather_box=self.BOX)
        self.assertTrue([d for d in decisions
                         if d.goal_key == "drink:barrels"])
        self.assertFalse([d for d in decisions
                          if d.goal_key == "drink:gather"])


_MISSING = object()  # sentinel: build a job dict with no "pos" key


class DecideBrewScaleTests(unittest.TestCase):
    """LP-11: brew scale — a second Still plus per-Still brew
    queueing. One Still brews ~2.5 drink/day against ~3/day at
    13 citizens, so the rate, not the chain, is the bottleneck."""

    def _add_still(self, state, bid, x1, y1, x2, y2, z):
        entry = {"id": bid, "type": "Workshop", "type_id": 0,
                 "subtype": "Still",
                 "x1": x1, "y1": y1, "x2": x2, "y2": y2, "z": z,
                 "center": [(x1 + x2) // 2, (y1 + y2) // 2, z],
                 "construction_stage": 3, "jobs": 0,
                 "contained_items": 0}
        state["buildings"]["list"].append(entry)
        summary = state["buildings"]["summary"]
        for e in summary:
            if e["type"] == "Workshop":
                e["count"] += 1
                break
        else:
            summary.append({"type": "Workshop", "count": 1})
        state["buildings"]["count"] = len(state["buildings"]["list"])

    def _add_job(self, state, job_type, pos=_MISSING, jid=500):
        job = {"id": jid, "type": job_type}
        if pos is not _MISSING:
            job["pos"] = pos
        state["jobs"]["list"].append(job)

    def _set_citizens(self, state, specs):
        """specs: (id, name, profession, idle, labors)."""
        # Wood above the reserve floor (wood-supply): these
        # tests isolate the brew/labor rules; the wood rule's
        # CUTWOOD/HAUL_WOOD toggles have their own tests.
        _set_stock(state, wood_units=20)
        state["units"]["citizens"] = [
            {"id": i, "name": n, "profession": p, "idle": idle,
             "labors": labors,
             # LP-stress: the real snapshot always carries a
             # stress dict (units.lua) — baseline content (3).
             "stress": {"level": 0, "category": 3}}
            for i, n, p, idle, labors in specs]

    def test_second_still_builds_when_one_still_and_drink_at_warn(self):
        state = load_state()
        _set_stock(state, drink_units=20)  # warn line for 7 citizens
        self._add_still(state, 10, 88, 85, 90, 87, 175)
        decisions = decide(state, sites=_sites())
        builds = [d for d in decisions if d.goal_key == "drink:still2"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].action, "build_workshop")
        self.assertEqual(builds[0].kwargs["kind"], "still")
        self.assertEqual(builds[0].kwargs["pos"],
                         list(_sites()["workshop_sites"][0]))
        self.assertEqual(builds[0].priority, 2)
        self.assertIn("20u", builds[0].reason)
        self.assertIn("#10", builds[0].reason)
        # The first-Still branch does not fire alongside it.
        self.assertFalse([d for d in decisions
                          if d.goal_key == "drink:still"])

    def test_no_second_still_when_two_stills_exist(self):
        state = load_state()
        _set_stock(state, drink_units=20)
        self._add_still(state, 10, 88, 85, 90, 87, 175)
        self._add_still(state, 11, 95, 100, 97, 102, 175)
        decisions = decide(state, sites=_sites())
        self.assertFalse([d for d in decisions
                          if d.goal_key == "drink:still2"])

    def test_no_second_still_when_no_workshop_site(self):
        state = load_state()
        _set_stock(state, drink_units=20)
        self._add_still(state, 10, 88, 85, 90, 87, 175)
        sites = _sites()
        sites["workshop_sites"] = []
        decisions = decide(state, sites=sites)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "drink:still2"])

    def test_brew_queued_only_on_idle_still(self):
        state = load_state()
        _set_stock(state, drink_units=2)
        self._add_still(state, 10, 88, 85, 90, 87, 175)
        self._add_still(state, 11, 95, 100, 97, 102, 175)
        # A brew already queued at Still #10 (pos inside its rect).
        self._add_job(state, "CustomReaction", [89, 86, 175])
        decisions = decide(state)
        brews = [d for d in decisions if d.goal_key == "drink:brew"]
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].kwargs["building_id"], 11)
        # 1 brewer in the fixture: the held-brew cap
        # (stuck-brew-jobs, 2 per brewer) binds at 2, not the
        # old x5. (The queued job above carries no job_type, so
        # it does not count as held — the idle-still shape only.)
        self.assertEqual(brews[0].kwargs["count"], 2)

    def test_brew_queued_on_both_idle_stills(self):
        state = load_state()
        _set_stock(state, drink_units=2)
        self._add_still(state, 10, 88, 85, 90, 87, 175)
        self._add_still(state, 11, 95, 100, 97, 102, 175)
        decisions = decide(state)
        brews = [d for d in decisions if d.goal_key == "drink:brew"]
        # 1 brewer in the fixture: the held-brew cap
        # (stuck-brew-jobs, 2 per brewer) allows 2 total, so the
        # first idle still takes both and the second gets nothing
        # this tick — the queue tops up as brews complete.
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].kwargs["building_id"], 10)
        self.assertEqual(brews[0].kwargs["count"], 2)

    def _set_plants(self, state, units):
        # The fixture's by_material counts PLANT entries by the
        # type fallback (no brewable flag on this old collect).
        state["stocks"]["by_material"] = [
            {"type": "PLANT", "units": units,
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL"}]

    def test_warn_brew_capped_at_one_plant_live_vg47(self):
        # VG-47 live repro: drink 16, 1 brewable plant, 38 empty
        # barrels, Still #8 idle. The old hard x3 failed fast
        # every tick (need 3 plants, have 1) and never landed a
        # brew — the count is now capped at what the fail-fast
        # will accept, so this tick queues the one brew the fort
        # can actually make.
        state = load_state()
        _set_stock(state, drink_units=16, empty_barrels=38)
        self._set_plants(state, 1)
        self._add_still(state, 8, 88, 85, 90, 87, 175)
        decisions = decide(state)
        brews = [d for d in decisions if d.goal_key == "drink:brew"]
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].kwargs["building_id"], 8)
        self.assertEqual(brews[0].kwargs["count"], 1)

    def test_critical_brew_split_capped_across_stills(self):
        # Two idle stills, 7 plants: the x5-per-Still ask is
        # capped at the affordable total — and the affordable
        # total is now the held-brew cap (stuck-brew-jobs: 1
        # brewer in the fixture, 2 per brewer), so the first
        # still takes 2 and the second gets nothing this tick.
        state = load_state()
        _set_stock(state, drink_units=2, empty_barrels=38)
        self._set_plants(state, 7)
        self._add_still(state, 10, 88, 85, 90, 87, 175)
        self._add_still(state, 11, 95, 100, 97, 102, 175)
        decisions = decide(state)
        brews = [d for d in decisions if d.goal_key == "drink:brew"]
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].kwargs["building_id"], 10)
        self.assertEqual(brews[0].kwargs["count"], 2)
        self.assertEqual(
            sum(b.kwargs["count"] for b in brews), 2)

    def test_warn_brew_capped_by_already_queued(self):
        # One brew already queued holds one plant + one barrel,
        # so 3 plants afford 2 more — not the hard x3. And the
        # held-brew cap (stuck-brew-jobs: 1 brewer, 2 per brewer)
        # allows only 1 more on top of the 1 held.
        state = load_state()
        _set_stock(state, drink_units=16, empty_barrels=38)
        self._set_plants(state, 3)
        self._add_still(state, 8, 88, 85, 90, 87, 175)
        # Pos outside the Still's rect, so the Still still
        # counts as idle — but the queued copy holds its stock.
        state["jobs"]["list"].append(
            {"id": 600, "type": "CustomReaction", "job_type": 211,
             "reaction": "BREW_DRINK_FROM_PLANT",
             "pos": [50, 50, 175]})
        decisions = decide(state)
        brews = [d for d in decisions if d.goal_key == "drink:brew"]
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].kwargs["count"], 1)

    def test_warn_brew_capped_by_empty_barrels(self):
        # 10 plants but 2 empty barrels: the barrels bind.
        state = load_state()
        _set_stock(state, drink_units=16, empty_barrels=2)
        self._set_plants(state, 10)
        self._add_still(state, 8, 88, 85, 90, 87, 175)
        decisions = decide(state)
        brews = [d for d in decisions if d.goal_key == "drink:brew"]
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].kwargs["count"], 2)

    def test_trend_brew_capped_at_one_plant(self):
        # 2b2: drink 25 is above the warn line, so only the trend
        # rule fires (10 days left, warn <= 20) — and its x3 is
        # capped at the 1 affordable brew.
        state = load_state()
        _set_stock(state, drink_units=25, empty_barrels=38)
        self._set_plants(state, 1)
        self._add_still(state, 8, 88, 85, 90, 87, 175)
        trends = {"drink": {"level": 25, "burn_rate": 0.3,
                            "days_left": 10.0}}
        decisions = decide(state, trends=trends)
        brews = [d for d in decisions
                 if d.goal_key == "drink:brew:trend"]
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].kwargs["count"], 1)

    def test_level_and_trend_brew_dedup_to_one_capped(self):
        # Live shape: drink 16 (level warn fires) AND falling
        # (trend warn fires) — both rules cap to the same 1 brew
        # at Still #8, so the sort-then-dedup leaves exactly one
        # decision, not two competing x1s.
        state = load_state()
        _set_stock(state, drink_units=16, empty_barrels=38)
        self._set_plants(state, 1)
        self._add_still(state, 8, 88, 85, 90, 87, 175)
        trends = {"drink": {"level": 16, "burn_rate": 0.3,
                            "days_left": 10.0}}
        decisions = decide(state, trends=trends)
        brews = [d for d in decisions
                 if d.action == "queue_job"
                 and d.kwargs.get("job") == "brew"]
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].kwargs["count"], 1)

    def test_wellformed_job_pos_inside_rect_blocks_brew(self):
        # Positive control for the malformed-pos table below: a
        # well-formed pos inside the Still's rect DOES count.
        state = load_state()
        _set_stock(state, drink_units=2)
        self._add_still(state, 10, 88, 85, 90, 87, 175)
        self._add_job(state, "CustomReaction", [89, 86, 175])
        decisions = decide(state)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "drink:brew"])

    def test_malformed_job_pos_ignored(self):
        # Malformed-input table (LP-11): a CustomReaction job
        # whose pos is missing, not a list, or has bool/non-int
        # coords must never count as queued at the Still — and
        # never raise. The last two rows are well-formed but
        # outside the rect (wrong tile / wrong z): also ignored.
        cases = [
            ("missing pos", _MISSING),
            ("pos None", None),
            ("pos string", "89,86,175"),
            ("pos short", [89, 86]),
            ("pos long", [89, 86, 175, 0]),
            ("pos bool coord", [89, True, 175]),
            ("pos str coord", [89, "86", 175]),
            ("pos float coord", [89, 86.0, 175]),
            ("pos outside rect", [200, 200, 175]),
            ("pos wrong z", [89, 86, 174]),
        ]
        for label, pos in cases:
            with self.subTest(label=label):
                state = load_state()
                _set_stock(state, drink_units=2)
                self._add_still(state, 10, 88, 85, 90, 87, 175)
                self._add_job(state, "CustomReaction", pos)
                decisions = decide(state)
                brews = [d for d in decisions
                         if d.goal_key == "drink:brew"]
                self.assertEqual(len(brews), 1, label)
                self.assertEqual(brews[0].kwargs["building_id"], 10)

    def test_brewer_want_two_with_two_stills(self):
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._add_still(state, 10, 88, 85, 90, 87, 175)
        self._add_still(state, 11, 95, 100, 97, 102, 175)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Bomrek", "Peasant", True, ["HERBALIST", "PLANT"]),
            (3, "Catten", "Peasant", True, []),
        ])
        # HERBALIST (2/2) and PLANT (2/2) are met, so the rule
        # reaches BREWER: 1 holder < want 2 with two Stills.
        # Bomrek (id 2) sorts first: idle peasant lacking BREWER.
        toggles = [d for d in decide(state)
                   if d.action == "labor_toggle"]
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["labor"], "BREWER")
        self.assertEqual(toggles[0].kwargs["unit"], 2)

    def test_brewer_want_one_with_one_still(self):
        # Control: the same fort with one Still wants one brewer,
        # and the one holder already meets it — no toggle.
        # Stone above its floor isolates the brewer want from
        # the stone-supply HAUL_STONE toggle (stone-supply).
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0,
                   stone_units=20)
        self._add_still(state, 10, 88, 85, 90, 87, 175)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Bomrek", "Peasant", True, ["HERBALIST", "PLANT"]),
            (3, "Catten", "Peasant", True, []),
        ])
        toggles = [d for d in decide(state)
                   if d.action == "labor_toggle"]
        self.assertEqual(toggles, [])


class DecideFoodTests(unittest.TestCase):
    def test_food_critical_kitchen_cooks(self):
        state = load_state()
        _set_stock(state, food_units=3)
        _add_building(state, "Workshop", "Kitchen", bid=11)
        decisions = decide(state)
        cooks = [d for d in decisions if d.goal_key == "food:cook"]
        self.assertEqual(len(cooks), 1)
        self.assertEqual(cooks[0].action, "manager_order_create")
        self.assertEqual(cooks[0].kwargs,
                         {"job_type": "PrepareMeal", "amount": 4})

    def test_food_critical_cook_held_without_manager(self):
        # No manager appointed: the cook is held (never a doomed
        # order), the appoint decision is the surfaced
        # prerequisite, and the gather branch feeds the fort raw
        # meanwhile when a box exists.
        state = load_state()
        _set_stock(state, food_units=3)
        _add_building(state, "Workshop", "Kitchen", bid=11)
        got = decide(state, manager=False,
                     gather_box=(70, 87, 175, 92, 98, 175))
        self.assertFalse([d for d in got
                          if d.goal_key == "food:cook"])
        appoint = [d for d in got
                   if d.goal_key == "nobles:manager"]
        self.assertEqual(len(appoint), 1)
        self.assertEqual(appoint[0].action, "ui:appoint_noble")
        self.assertEqual(len([d for d in got
                              if d.goal_key == "food:gather"]), 1)

    def test_food_critical_cook_held_names_the_block(self):
        # No manager, no gather box: the hold itself is logged
        # by name instead of leaving the tick silent.
        state = load_state()
        _set_stock(state, food_units=3)
        _add_building(state, "Workshop", "Kitchen", bid=11)
        got = decide(state, manager=False)
        self.assertFalse([d for d in got
                          if d.goal_key == "food:cook"])
        held = [d for d in got if d.goal_key == "food:cook:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")
        self.assertIn("no manager appointed", held[0].reason)

    def test_food_critical_no_second_cook_while_order_pending(self):
        # A pending PrepareMeal order is a meal already in
        # flight: no second order on the same tick.
        state = load_state()
        _set_stock(state, food_units=3)
        _add_building(state, "Workshop", "Kitchen", bid=11)
        state["jobs"]["manager_orders"] = [
            {"job_type_name": "PrepareMeal", "amount_left": 1,
             "amount_total": 1, "id": 3}]
        decisions = decide(state)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "food:cook"])

    def test_food_critical_no_kitchen_gathers(self):
        state = load_state()
        _set_stock(state, food_units=3)
        # An explicit gather box: without one the planner does not
        # gather at all (LP-4 — no stale-box fallback).
        decisions = decide(state, gather_box=(70, 87, 175, 92, 98, 175))
        gathers = [d for d in decisions if d.goal_key == "food:gather"]
        self.assertEqual(len(gathers), 1)


class DecideFoodGatherFallbackTests(unittest.TestCase):
    """VG-53: rule 2b's gather fallback when the kitchen exists
    but has nothing to cook — cook-or-gather, not
    cook-instead-of-gather. The live deadlock (Udibendok
    239-11-03): Kitchen #15 built, cook x2 failing "need 4 in
    total (2 distinct food stacks each), have 0" every tick,
    zero gather jobs, food 0."""

    _BOX = (70, 87, 175, 92, 98, 175)

    def _state(self, food_units, food_stacks, kitchen=True):
        state = load_state()
        _set_stock(state, food_units=food_units,
                   food_stacks=food_stacks)
        if kitchen:
            _add_building(state, "Workshop", "Kitchen", bid=11)
        return state

    def _decide(self, state, box=True):
        return decide(state,
                      gather_box=self._BOX if box else None)

    def test_deadlock_kitchen_built_no_stacks_gathers(self):
        # The VG-53 repro: food 0, kitchen built, 0 stacks, box
        # present — the old code cooked (and failed fast) and never
        # gathered; the fix gathers instead.
        state = self._state(0, 0)
        got = self._decide(state)
        gathers = [d for d in got if d.goal_key == "food:gather"]
        self.assertEqual(len(gathers), 1)
        self.assertEqual(gathers[0].action, "designate_gather")
        self.assertEqual(gathers[0].kwargs["box"], list(self._BOX))
        self.assertEqual(gathers[0].priority, 2)
        self.assertFalse([d for d in got
                          if d.goal_key == "food:cook"])

    def test_deadlock_no_box_names_the_block(self):
        # Same state, no gather box: the failure is named, not
        # silent — a log decision (never executed, never a slot)
        # carrying the numbers.
        state = self._state(0, 0)
        got = self._decide(state, box=False)
        held = [d for d in got
                if d.goal_key == "food:gather:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")
        self.assertIn("0 food stacks", held[0].reason)
        self.assertIn("no gather box", held[0].reason)
        self.assertEqual(held[0].kwargs["message"], held[0].reason)
        self.assertFalse([d for d in got
                          if d.goal_key == "food:cook"])
        self.assertFalse([d for d in got
                          if d.goal_key == "food:gather"])

    def test_cook_still_fires_first_when_stacks_exist(self):
        state = self._state(0, 9)
        got = self._decide(state)
        cooks = [d for d in got if d.goal_key == "food:cook"]
        self.assertEqual(len(cooks), 1)
        self.assertEqual(cooks[0].kwargs["amount"], 4)
        self.assertFalse([d for d in got
                          if d.goal_key == "food:gather"])

    def test_cook_count_capped_at_affordable(self):
        # Live 2026-12-04: a manager-order meal consumes ONE
        # food stack, so the count is capped at the stacks on
        # hand (and at 4 per order since food-buffer-rot: 17
        # citizens, eat-now 13-15, x2 could not rebuild the
        # buffer), not at stacks // 2.
        for stacks, expected in ((1, 1), (2, 2), (3, 3),
                                 (4, 4), (9, 4)):
            with self.subTest(stacks=stacks):
                state = self._state(0, stacks)
                got = self._decide(state)
                cooks = [d for d in got
                         if d.goal_key == "food:cook"]
                self.assertEqual(len(cooks), 1)
                self.assertEqual(cooks[0].kwargs["amount"], expected)

    def test_meal_already_queued_stays_silent(self):
        # A meal in flight: no second cook, no gather for the
        # next meal yet, no held-log — the tick is the meal's.
        state = self._state(0, 0)
        state["jobs"]["list"] = [
            {"id": 1, "type": "PrepareMeal", "pos": [89, 86, 42]}]
        state["jobs"]["count"] = 1
        got = self._decide(state)
        self.assertFalse([d for d in got
                          if d.goal_key == "food:cook"])
        self.assertFalse([d for d in got
                          if d.goal_key == "food:gather"])
        self.assertFalse([d for d in got
                          if d.goal_key == "food:gather:held"])

    def test_warn_level_gathers_when_nothing_to_cook(self):
        # eat_now 10 (warn <= 15, above critical 5), 0 stacks:
        # gathering starts now instead of sliding to critical.
        state = self._state(10, 0)
        got = self._decide(state)
        gathers = [d for d in got if d.goal_key == "food:gather"]
        self.assertEqual(len(gathers), 1)
        # Survival P2 since food-buffer-rot (warn = ~1 meal per
        # citizen; P3 was deferred behind aged production).
        self.assertEqual(gathers[0].priority, 2)
        self.assertFalse([d for d in got
                          if d.goal_key == "food:cook"])

    def test_warn_level_cooks_when_stacks_exist(self):
        state = self._state(10, 9)
        got = self._decide(state)
        cooks = [d for d in got if d.goal_key == "food:cook"]
        self.assertEqual(len(cooks), 1)
        self.assertEqual(cooks[0].priority, 2)
        self.assertEqual(cooks[0].kwargs["amount"], 4)
        # Parallel gather since food-buffer-rot: supply no
        # longer waits for the cook to finish (gathered plants
        # land in the food stockpile instead of rotting).
        gathers = [d for d in got if d.goal_key == "food:gather"]
        self.assertEqual(len(gathers), 1)
        self.assertEqual(gathers[0].priority, 2)

    def test_drink_critical_no_box_names_the_block(self):
        # Rule 2's gather branch is structurally sound — it fires
        # when brewable is 0 and a box exists — but with no box it
        # went silently dead on Udibendok (drink 0, brewable 0).
        # The block is now named the same way as the food one.
        state = load_state()
        _set_stock(state, drink_units=0)
        _add_building(state, "Workshop", "Still", bid=10)
        state["stocks"]["by_material"] = [
            e for e in state["stocks"]["by_material"]
            if e.get("type") != "PLANT"]
        got = decide(state)
        held = [d for d in got
                if d.goal_key == "drink:gather:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")
        self.assertIn("no brewable plants", held[0].reason)
        self.assertIn("no gather box", held[0].reason)
        self.assertFalse([d for d in got
                          if d.goal_key == "drink:gather"])

    def test_drink_critical_with_box_still_gathers(self):
        state = load_state()
        _set_stock(state, drink_units=0)
        _add_building(state, "Workshop", "Still", bid=10)
        state["stocks"]["by_material"] = [
            e for e in state["stocks"]["by_material"]
            if e.get("type") != "PLANT"]
        got = decide(state, gather_box=self._BOX)
        gathers = [d for d in got if d.goal_key == "drink:gather"]
        self.assertEqual(len(gathers), 1)
        self.assertFalse([d for d in got
                          if d.goal_key == "drink:gather:held"])

    def test_no_able_worker_gathers_when_nothing_to_cook(self):
        # Rule 1d2 has the same deadlock shape: its standing cook
        # (for a recovery) gates on stacks now and falls through
        # to the gather branch when there is nothing to cook with.
        state = _eat_state(food=0, sole=True)
        citizen = state["units"]["citizens"][0]
        citizen["stress"] = {"level": 100000, "category": 0}
        _add_building(state, "Workshop", "Kitchen", bid=11)
        _set_stock(state, food_stacks=0)
        got = decide(state, gather_box=self._BOX)
        gathers = [d for d in got if d.goal_key == "food:gather"]
        self.assertEqual(len(gathers), 1)
        self.assertFalse([d for d in got
                          if d.goal_key == "food:cook"])
        # Control: stacks on hand and the standing cook fires.
        _set_stock(state, food_stacks=9)
        got = decide(state, gather_box=self._BOX)
        cooks = [d for d in got if d.goal_key == "food:cook"]
        self.assertEqual(len(cooks), 1)
        self.assertEqual(cooks[0].kwargs["amount"], 4)

    def test_cook_affordable_malformed_input(self):
        # Malformed food_stacks never invents a meal; a missing
        # jobs list reads as 0 queued; queued meals and pending
        # orders hold their stacks (1 each, live 2026-12-04).
        cases = [
            ({"food_stacks": "9", "jobs": []}, 0),
            ({"food_stacks": True, "jobs": []}, 0),
            ({"food_stacks": None, "jobs": []}, 0),
            ({"food_stacks": 2.5, "jobs": []}, 0),
            ({"food_stacks": -4, "jobs": []}, 0),
            ({"food_stacks": 9}, 9),
            ({"food_stacks": 9, "jobs": [
                {"type": "PrepareMeal"},
                {"type": "PrepareMeal"}]}, 7),
            ({"food_stacks": 9, "jobs": [
                {"type": "GatherPlants"}]}, 9),
            ({"food_stacks": 9, "jobs": "not-a-list"}, 9),
            ({"food_stacks": 9, "jobs": [],
              "manager_orders": [
                  {"job_type_name": "PrepareMeal",
                   "amount_left": 3}]}, 6),
            ({"food_stacks": 9, "jobs": [],
              "manager_orders": [
                  {"job_type_name": "MakeBarrel",
                   "amount_left": 3}]}, 9),
            # Meals do not count: food_stacks counts prepared
            # meals, raw_food_stacks is the cookable number
            # (live 2026-12-04: 6 meals + 1 raw reads as 7/1).
            ({"food_stacks": 9, "raw_food_stacks": 1,
              "jobs": []}, 1),
            ({"food_stacks": 9, "raw_food_stacks": 0,
              "jobs": []}, 0),
            ({"raw_food_stacks": 5, "jobs": []}, 5),
            # A malformed raw_food_stacks falls back to
            # food_stacks, the old number (eat_now's rule).
            ({"food_stacks": 9, "raw_food_stacks": "1",
              "jobs": []}, 9),
        ]
        for summary, expected in cases:
            with self.subTest(summary=summary):
                self.assertEqual(_cook_affordable(summary), expected)


class DecideGatherBoxTests(unittest.TestCase):
    """No gather box, no gather (LP-4): the stale GATHER_BOX
    fallback is gone, so a None gather_box must skip the gather
    rules instead of designating the wrong fort at z42."""

    def test_no_gather_box_no_drink_gather(self):
        state = load_state()
        _set_stock(state, drink_units=0)
        _add_building(state, "Workshop", "Still", bid=10)
        state["stocks"]["by_material"] = [
            e for e in state["stocks"]["by_material"]
            if e.get("type") != "PLANT"]
        decisions = decide(state)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "drink:gather"])

    def test_no_gather_box_no_food_gather(self):
        state = load_state()
        _set_stock(state, food_units=3)
        decisions = decide(state)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "food:gather"])

    def test_no_gather_box_no_barrels_when_no_brewable(self):
        # The barrels branch must not fire on the fall-through when
        # there is nothing to brew: with no brewable plants and no
        # gather box, making barrels is a wasted tick.
        state = load_state()
        _set_stock(state, drink_units=0, barrels=0)
        _add_building(state, "Workshop", "Still", bid=10)
        _add_building(state, "Workshop", "Carpenters", bid=12)
        state["stocks"]["by_material"] = [
            e for e in state["stocks"]["by_material"]
            if e.get("type") != "PLANT"]
        decisions = decide(state)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "drink:barrels"])
        self.assertFalse([d for d in decisions
                          if d.goal_key == "drink:gather"])


class DecideThreatTests(unittest.TestCase):
    def test_hostile_adjacent_holds_paused(self):
        state = load_state()
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        _add_hostile(state, [pos[0] + 2, pos[1], pos[2]])
        decisions = decide(state)
        holds = [d for d in decisions if d.goal_key == "threat:hold"]
        self.assertEqual(len(holds), 1)
        self.assertEqual(holds[0].priority, 1)
        self.assertEqual(holds[0].action, "pause")
        self.assertTrue(holds[0].kwargs["paused"])

    def test_hostile_near_watches(self):
        state = load_state()
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        _add_hostile(state, [pos[0] + 12, pos[1], pos[2]])
        decisions = decide(state)
        self.assertTrue([d for d in decisions
                         if d.goal_key == "threat:watch"])
        self.assertFalse([d for d in decisions
                          if d.goal_key == "threat:hold"])

    def test_hostile_far_no_threat_decision(self):
        state = load_state()
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        _add_hostile(state, [pos[0] + 40, pos[1], pos[2]])
        decisions = decide(state)
        self.assertFalse([d for d in decisions if d.domain == "threat"])

    def test_winnable_critical_proposes_muster(self):
        # R2-10 wiring: with readiness (a squad that can win), a
        # critical goblin is a muster proposal, never an executed
        # fight — a log Decision carrying the proposal, priority 1.
        state = load_state()
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        _add_hostile(state, [pos[0] + 2, pos[1], pos[2]],
                     race="GOBLIN")
        readiness = {"squads": [{"id": 1, "name": "Test Squad",
                                 "size": 3, "equipped": 3,
                                 "state": "active", "wounded": 0}],
                     "forge": True, "sealable": False}
        decisions = decide(state, readiness=readiness)
        proposed = [d for d in decisions
                    if d.goal_key == "threat:propose"]
        self.assertEqual(len(proposed), 1)
        self.assertEqual(proposed[0].priority, 1)
        self.assertEqual(proposed[0].action, "log")
        self.assertIn("muster", proposed[0].decision)
        self.assertIn("muster", proposed[0].reason.lower())
        self.assertIn("Kill order is winnable", proposed[0].reason)
        self.assertIn("Proposed alert: Invasion", proposed[0].reason)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "threat:hold"])

    def test_sealable_critical_proposes_seal(self):
        # R2-10 wiring: no squads but a sealable entrance is a
        # seal proposal, not a hold — the model decides.
        state = load_state()
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        _add_hostile(state, [pos[0] + 2, pos[1], pos[2]],
                     race="GOBLIN")
        readiness = {"squads": [], "forge": False, "sealable": True}
        decisions = decide(state, readiness=readiness)
        proposed = [d for d in decisions
                    if d.goal_key == "threat:propose"]
        self.assertEqual(len(proposed), 1)
        self.assertEqual(proposed[0].action, "log")
        self.assertIn("seal", proposed[0].decision)
        self.assertIn("kill refused", proposed[0].reason)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "threat:hold"])

    def test_no_readiness_never_proposes(self):
        # R2-10 wiring: readiness None (the live state until phase
        # 2) can only ever hold or watch — no propose decision.
        state = load_state()
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        _add_hostile(state, [pos[0] + 2, pos[1], pos[2]],
                     race="GOBLIN")
        decisions = decide(state)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "threat:propose"])
        self.assertTrue([d for d in decisions
                         if d.goal_key == "threat:hold"])

    def test_sealable_critical_with_door_locks_it(self):
        # The seal is real now: a critical unwinnable threat
        # with an unlocked door is a lock_door Decision, not a
        # log proposal and not a hold.
        state = load_state()
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        _add_hostile(state, [pos[0] + 2, pos[1], pos[2]],
                     race="GOBLIN")
        _add_door(state, bid=41, forbidden=False)
        readiness = {"squads": [], "forge": False, "sealable": True}
        decisions = decide(state, readiness=readiness)
        locks = [d for d in decisions
                 if d.goal_key == "threat:seal:bldg_41"]
        self.assertEqual(len(locks), 1)
        self.assertEqual(locks[0].priority, 1)
        self.assertEqual(locks[0].action, "lock_door")
        self.assertEqual(locks[0].kwargs, {"building_id": 41})
        self.assertIn("kill refused", locks[0].reason)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "threat:propose"])
        self.assertFalse([d for d in decisions
                          if d.goal_key == "threat:hold"])

    def test_seal_locks_every_unlocked_door(self):
        state = load_state()
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        _add_hostile(state, [pos[0] + 2, pos[1], pos[2]],
                     race="GOBLIN")
        _add_door(state, bid=41, forbidden=False)
        _add_door(state, bid=42, forbidden=False)
        readiness = {"squads": [], "forge": False, "sealable": True}
        decisions = decide(state, readiness=readiness)
        locks = sorted(d.kwargs["building_id"] for d in decisions
                       if d.action == "lock_door")
        self.assertEqual(locks, [41, 42])

    def test_seal_with_no_unlocked_door_falls_back_to_proposal(self):
        # The door is already locked: nothing to lock, so the
        # proposal is logged for the model, as before.
        state = load_state()
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        _add_hostile(state, [pos[0] + 2, pos[1], pos[2]],
                     race="GOBLIN")
        _add_door(state, bid=41, forbidden=True)
        readiness = {"squads": [], "forge": False, "sealable": True}
        decisions = decide(state, readiness=readiness)
        self.assertFalse([d for d in decisions
                          if d.action == "lock_door"])
        proposed = [d for d in decisions
                    if d.goal_key == "threat:propose"]
        self.assertEqual(len(proposed), 1)

    def test_clear_map_reopens_sealed_doors(self):
        # Stand-down, seal half: no hostiles, and the door the
        # seal locked still reads locked — re-open it.
        state = load_state()
        _add_door(state, bid=41, forbidden=True)
        decisions = decide(state,
                           threat_sealed_doors=frozenset({41}))
        unlocks = [d for d in decisions
                   if d.goal_key == "threat:unseal:bldg_41"]
        self.assertEqual(len(unlocks), 1)
        self.assertEqual(unlocks[0].action, "unlock_door")
        self.assertEqual(unlocks[0].kwargs, {"building_id": 41})

    def test_clear_map_does_not_reopen_unsealed_doors(self):
        # A locked door the seal did NOT lock (the model locked
        # it, or a human did) is never silently re-opened.
        state = load_state()
        _add_door(state, bid=41, forbidden=True)
        decisions = decide(state)
        self.assertFalse([d for d in decisions
                          if d.action == "unlock_door"])

    def test_clear_map_skips_already_unlocked_sealed_door(self):
        state = load_state()
        _add_door(state, bid=41, forbidden=False)
        decisions = decide(state,
                           threat_sealed_doors=frozenset({41}))
        self.assertFalse([d for d in decisions
                          if d.action == "unlock_door"])

    def test_far_hostile_keeps_seal_shut(self):
        # A hostile still on the map (even beyond the near tier)
        # keeps the seal shut.
        state = load_state()
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        _add_hostile(state, [pos[0] + 40, pos[1], pos[2]],
                     race="GOBLIN")
        _add_door(state, bid=41, forbidden=True)
        decisions = decide(state,
                           threat_sealed_doors=frozenset({41}))
        self.assertFalse([d for d in decisions
                          if d.action == "unlock_door"])

    def test_malformed_buildings_never_raise_decide(self):
        # A buildings section that will not parse degrades the
        # seal to the logged proposal — never a dead tick.
        state = load_state()
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        _add_hostile(state, [pos[0] + 2, pos[1], pos[2]],
                     race="GOBLIN")
        state["buildings"]["list"] = "not a list"
        readiness = {"squads": [], "forge": False, "sealable": True}
        decisions = decide(state, readiness=readiness)
        self.assertFalse([d for d in decisions
                          if d.action == "lock_door"])
        self.assertTrue([d for d in decisions
                         if d.goal_key == "threat:propose"])


def _add_hostiles(state: dict, positions, race="HUMAN"):
    state["units"]["hostiles"] = [
        {"id": 9001 + i, "race": race, "pos": list(p)}
        for i, p in enumerate(positions)]
    state["units"]["hostile_count"] = len(positions)


class DecideShelterTests(unittest.TestCase):
    """Siege defense (Zokunthob fell 2026-12-12): 28 undead at
    the map edge read "far" and proposed nothing; the shelter
    rule fires on siege-scale hostiles at any distance."""

    def test_far_siege_creates_burrow_and_raises_alert(self):
        state = load_state()
        pos = list(state["units"]["citizens"][0]["pos"])
        _add_hostiles(state, [[pos[0] - 60 + i, 0, pos[2] - 1]
                              for i in range(28)])
        decisions = decide(state)
        shelter = [d for d in decisions
                   if d.goal_key.startswith("threat:shelter")]
        self.assertEqual([d.action for d in shelter],
                         ["create_burrow", "set_civilian_alert"])
        self.assertTrue(all(d.priority == 1 for d in shelter))
        # Unassigned: the alert restricts everyone, and a
        # per-citizen assignment would outlive stand-down.
        self.assertFalse(shelter[0].kwargs["assign_all_citizens"])
        rect = shelter[0].kwargs["rect"]
        self.assertEqual(len(rect), 6)
        self.assertEqual(rect[2], rect[5])

    def test_existing_shelter_only_raises_alert(self):
        state = load_state()
        pos = list(state["units"]["citizens"][0]["pos"])
        _add_hostiles(state, [[pos[0] - 60 + i, 0, pos[2]]
                              for i in range(5)])
        state["burrows"]["burrows"] = [
            {"id": 0, "name": "Shelter", "tiles": 100,
             "units": []}]
        decisions = decide(state)
        shelter = [d for d in decisions
                   if d.goal_key.startswith("threat:shelter")]
        self.assertEqual([d.action for d in shelter],
                         ["set_civilian_alert"])

    def test_alert_already_up_is_silent(self):
        state = load_state()
        pos = list(state["units"]["citizens"][0]["pos"])
        _add_hostiles(state, [[pos[0] - 60 + i, 0, pos[2]]
                              for i in range(5)])
        state["burrows"]["burrows"] = [
            {"id": 0, "name": "Shelter", "tiles": 100,
             "units": []}]
        state["burrows"]["alerts"].append(
            {"id": 2, "name": "Shelter Alert", "burrows": [0]})
        state["burrows"]["civ_alert_idx"] = 2
        decisions = decide(state)
        self.assertFalse([d for d in decisions
                          if d.goal_key.startswith(
                              "threat:shelter")])

    def test_clear_map_lowers_alert(self):
        state = load_state()
        state["burrows"]["burrows"] = [
            {"id": 0, "name": "Shelter", "tiles": 100,
             "units": []}]
        state["burrows"]["alerts"].append(
            {"id": 2, "name": "Shelter Alert", "burrows": [0]})
        state["burrows"]["civ_alert_idx"] = 2
        decisions = decide(state)
        down = [d for d in decisions
                if d.goal_key == "threat:shelter_stand_down"]
        self.assertEqual(len(down), 1)
        self.assertIsNone(down[0].kwargs["burrow_name"])

    def test_lone_far_hostile_no_shelter(self):
        state = load_state()
        pos = list(state["units"]["citizens"][0]["pos"])
        _add_hostiles(state, [[pos[0] + 40, pos[1], pos[2]]],
                      race="BIRD_EAGLE")
        decisions = decide(state)
        self.assertFalse([d for d in decisions
                          if d.goal_key.startswith(
                              "threat:shelter")])

    def test_lone_destroyer_shelters_at_any_distance(self):
        # Seal-limits: one forgotten beast (caste destroyer
        # level 2, live-probed) is a siege a door cannot
        # stop; the count tiers alone never fired for it.
        state = load_state()
        pos = list(state["units"]["citizens"][0]["pos"])
        _add_hostiles(state, [[pos[0] + 40, pos[1], pos[2]]],
                      race="FORGOTTEN_BEAST_1")
        state["units"]["hostiles"][0]["building_destroyer"] = 2
        decisions = decide(state)
        self.assertTrue([d for d in decisions
                         if d.goal_key.startswith(
                             "threat:shelter")])
        # A lone goblin with level 0 still does not.
        state = load_state()
        _add_hostiles(state, [[pos[0] + 40, pos[1], pos[2]]],
                      race="GOBLIN")
        state["units"]["hostiles"][0]["building_destroyer"] = 0
        decisions = decide(state)
        self.assertFalse([d for d in decisions
                          if d.goal_key.startswith(
                              "threat:shelter")])

    def test_two_near_hostiles_shelter(self):
        state = load_state()
        pos = list(state["units"]["citizens"][0]["pos"])
        _add_hostiles(state, [[pos[0] + 10, pos[1], pos[2]],
                              [pos[0] + 11, pos[1], pos[2]]],
                      race="GOBLIN")
        decisions = decide(state)
        self.assertTrue([d for d in decisions
                         if d.goal_key == "threat:shelter_alert"])

    def test_malformed_burrows_never_raise_or_create(self):
        for bad in (None, "x", {}, {"burrows": "x"},
                    {"burrows": [], "alerts": [],
                     "civ_alert_idx": "0"}):
            state = load_state()
            pos = list(state["units"]["citizens"][0]["pos"])
            _add_hostiles(state, [[pos[0] - 60 + i, 0, pos[2]]
                                  for i in range(5)])
            state["burrows"] = bad
            decisions = decide(state)
            self.assertFalse(
                [d for d in decisions
                 if d.goal_key.startswith("threat:shelter")],
                f"burrows={bad!r}")


def _shelter_site(stage="stairs", shelter_stage=None, deep=False):
    site = {"stairs": (96, 96, 42),
            "room": (93, 93, 41, 99, 99, 41),
            "surface_z": 42, "stage": stage}
    if shelter_stage is not None:
        site["shelter_stage"] = shelter_stage
    if deep:
        site["deep"] = True
    return site


def _route(decisions):
    return [d for d in decisions
            if d.goal_key.startswith("threat:shelter_route:")]


class DecideSealableShelterTests(unittest.TestCase):
    """Sealable shelter route: build the seal before a siege.

    Fixture fort is a surface camp (wagon only, no door);
    stairs at (96,96,42), doorway (97,96,41), room
    [98,94,41,101,98,41]."""

    def test_stairs_dig_regardless_of_stone(self):
        state = load_state()
        _set_stock(state, stone_units=50)
        decisions = decide(state, dig_site=_shelter_site())
        route = _route(decisions)
        self.assertEqual(len(route), 1)
        self.assertEqual(route[0].action, "dig_to_completion")
        self.assertEqual(route[0].kwargs["mode"], "down-stair")
        self.assertEqual(route[0].kwargs["box"],
                         [96, 96, 42, 96, 96, 42])
        self.assertEqual(route[0].priority, 2)
        # The §5 stone dig stands down while the route digs.
        self.assertFalse([d for d in decisions
                          if d.goal_key == "expansion:dig"])

    def test_upstairs_then_doorway_then_room(self):
        cases = [
            (_shelter_site("upstairs"), "up-stair",
             [96, 96, 41, 96, 96, 41]),
            (_shelter_site("room", "doorway"), "dig",
             [97, 96, 41, 97, 96, 41]),
            (_shelter_site("room", "room"), "dig",
             [98, 95, 41, 100, 97, 41]),
        ]
        for site, mode, box in cases:
            route = _route(decide(load_state(), dig_site=site))
            self.assertEqual(len(route), 1, site)
            self.assertEqual(route[0].kwargs["mode"], mode, site)
            self.assertEqual(route[0].kwargs["box"], box, site)

    def test_room_stage_without_clean_direction_abstains(self):
        # Daemon probed every direction and none passed the
        # dig gate: no blind doorway dig.
        self.assertFalse(_route(decide(
            load_state(), dig_site=_shelter_site("room"))))

    def test_no_miner_no_dig(self):
        state = load_state()
        for c in state["units"]["citizens"]:
            c["labors"] = [lab for lab in c["labors"]
                           if lab != "MINE"]
        self.assertFalse(_route(decide(
            state, dig_site=_shelter_site())))

    def test_dug_room_makes_then_places_door(self):
        state = load_state()
        site = _shelter_site("room", "dug")
        # No carpenter yet: abstain, workshop rules close it.
        self.assertFalse(_route(decide(state, dig_site=site)))
        _add_building(state, "Workshop", subtype="Carpenters",
                      bid=77)
        route = _route(decide(state, dig_site=site))
        self.assertEqual(len(route), 1)
        self.assertEqual(route[0].action, "queue_job")
        self.assertEqual(route[0].kwargs,
                         {"building_id": 77, "job": "make_door",
                          "count": 1})
        state["items"]["by_type"].append(
            {"type": "DOOR", "units": 1, "stacks": 1})
        route = _route(decide(state, dig_site=site))
        self.assertEqual(route[0].action, "build_furniture")
        self.assertEqual(route[0].kwargs,
                         {"kind": "Door", "pos": [97, 96, 41]})

    def test_door_built_creates_underground_burrow_then_done(self):
        state = load_state()
        _add_building(state, "Door", bid=41)
        door = state["buildings"]["list"][-1]
        door.update({"x1": 97, "y1": 96, "x2": 97, "y2": 96,
                     "z": 41, "center": [97, 96, 41],
                     "forbidden": False})
        site = _shelter_site("room", "dug")
        route = _route(decide(state, dig_site=site))
        self.assertEqual(len(route), 1)
        self.assertEqual(route[0].action, "create_burrow")
        self.assertEqual(route[0].kwargs["rect"],
                         [98, 95, 41, 100, 97, 41])
        self.assertFalse(route[0].kwargs["assign_all_citizens"])
        state["burrows"]["burrows"] = [
            {"id": 0, "name": "Shelter", "tiles": 9, "units": [],
             "bbox": [98, 95, 41, 100, 97, 41]}]
        route = _route(decide(state, dig_site=site))
        self.assertEqual(len(route), 1)
        self.assertEqual(route[0].action, "create_stockpile")
        self.assertEqual(route[0].kwargs["category"], "food")
        self.assertEqual(route[0].goal_key,
                         "threat:shelter_route:stockpile")
        _add_building(state, "Stockpile", bid=55)
        pile = state["buildings"]["list"][-1]
        pile.update({"x1": 99, "y1": 95, "x2": 100, "y2": 96,
                     "z": 41, "center": [99, 95, 41],
                     "stockpile_categories": ["food"]})
        route = _route(decide(state, dig_site=site))
        self.assertEqual(len(route), 1)
        self.assertEqual(route[0].kwargs["category"], "wood")
        self.assertEqual(route[0].goal_key,
                         "threat:shelter_route:woodpile")
        _add_building(state, "Stockpile", bid=56)
        pile = state["buildings"]["list"][-1]
        pile.update({"x1": 98, "y1": 95, "x2": 98, "y2": 95,
                     "z": 41, "center": [98, 95, 41],
                     "stockpile_categories": ["wood"]})
        self.assertFalse(_route(decide(state, dig_site=site)))

    def test_surface_shelter_burrow_is_retargeted(self):
        # Live shape: siege forced a surface Shelter burrow
        # before the room existed; existence is not completion.
        state = load_state()
        _add_building(state, "Door", bid=41)
        door = state["buildings"]["list"][-1]
        door.update({"x1": 97, "y1": 96, "x2": 97, "y2": 96,
                     "z": 41, "center": [97, 96, 41],
                     "forbidden": False})
        state["burrows"]["burrows"] = [
            {"id": 0, "name": "Shelter", "tiles": 625,
             "units": [], "bbox": [80, 80, 42, 104, 104, 42]}]
        route = _route(decide(
            state, dig_site=_shelter_site("room", "dug")))
        self.assertEqual(len(route), 1)
        self.assertEqual(route[0].action, "retarget_burrow")
        self.assertEqual(route[0].kwargs["rect"],
                         [98, 95, 41, 100, 97, 41])
        # No bbox read: abstain, never assume completion.
        state["burrows"]["burrows"][0].pop("bbox")
        self.assertFalse(_route(decide(
            state, dig_site=_shelter_site("room", "dug"))))

    def test_deep_site_still_digs_shelter_doorway(self):
        # Live Zokunthob shape (decision 548): §5 room dug
        # (deep) but shelter doorway is WALL. deep must not
        # read as shelter-dug; the route digs the doorway.
        site = _shelter_site("room", "doorway", deep=True)
        route = _route(decide(load_state(), dig_site=site))
        self.assertEqual(len(route), 1)
        self.assertEqual(route[0].action, "dig_to_completion")
        self.assertEqual(route[0].kwargs["box"],
                         [97, 96, 41, 97, 96, 41])
        # deep with no shelter stage read: abstain, never
        # build a door into an unread doorway.
        site = _shelter_site("room", deep=True)
        self.assertFalse(_route(decide(load_state(),
                                       dig_site=site)))

    def test_open_flank_walls_before_doorway_dig(self):
        # Deep live shape: §5 room dug around the doorway,
        # south flank open. Wall it before digging on.
        site = _shelter_site("room", "doorway", deep=True)
        site["shelter_flank_open"] = [[97, 97, 41]]
        state = load_state()
        _set_stock(state, wood_units=5)
        route = _route(decide(state, dig_site=site))
        self.assertEqual(len(route), 1)
        self.assertEqual(route[0].action, "build_wall")
        self.assertEqual(route[0].kwargs, {"pos": [97, 97, 41]})
        self.assertEqual(route[0].goal_key,
                         "threat:shelter_route:wall")
        # Malformed flank read: no guessed wall tile.
        site["shelter_flank_open"] = [["x"]]
        route = _route(decide(state, dig_site=site))
        self.assertFalse([d for d in route
                          if d.action == "build_wall"])

    def test_complete_shelter_ignores_moved_dig_site(self):
        # Live scratch: after completion the derived stairs
        # moved a level down; the route dug below the
        # finished shelter instead of reading it complete.
        state = load_state()
        _add_building(state, "Door", bid=41)
        door = state["buildings"]["list"][-1]
        door.update({"x1": 97, "y1": 96, "x2": 97, "y2": 96,
                     "z": 41, "center": [97, 96, 41],
                     "forbidden": False})
        state["burrows"]["burrows"] = [
            {"id": 0, "name": "Shelter", "tiles": 9, "units": [],
             "bbox": [98, 95, 41, 100, 97, 41]}]
        _add_building(state, "Stockpile", bid=55)
        pile = state["buildings"]["list"][-1]
        pile.update({"x1": 99, "y1": 95, "x2": 100, "y2": 96,
                     "z": 41, "center": [99, 95, 41],
                     "stockpile_categories": ["food"]})
        _add_building(state, "Stockpile", bid=56)
        pile = state["buildings"]["list"][-1]
        pile.update({"x1": 98, "y1": 95, "x2": 98, "y2": 95,
                     "z": 41, "center": [98, 95, 41],
                     "stockpile_categories": ["wood"]})
        moved = {"stairs": (96, 96, 41),
                 "room": (93, 93, 40, 99, 99, 40),
                 "surface_z": 41, "stage": "upstairs"}
        self.assertFalse(_route(decide(state, dig_site=moved)))
        self.assertFalse(_route(decide(state, dig_site=None)))

    def test_destroyed_door_is_rebuilt_in_doorway(self):
        # RR3-7 live: troll smashed the locked shelter door;
        # burrow bbox + stockpiles remain, dig-site stairs
        # moved below. Route must rebuild the door in the
        # doorway (derived from the room), not dig under it.
        state = load_state()
        state["burrows"]["burrows"] = [
            {"id": 0, "name": "Shelter", "tiles": 9, "units": [],
             "bbox": [98, 95, 41, 100, 97, 41]}]
        _add_building(state, "Workshop", subtype="Carpenters",
                      bid=77)
        _add_building(state, "Stockpile", bid=55)
        pile = state["buildings"]["list"][-1]
        pile.update({"x1": 99, "y1": 95, "x2": 100, "y2": 96,
                     "z": 41, "center": [99, 95, 41],
                     "stockpile_categories": ["food"]})
        _add_building(state, "Stockpile", bid=56)
        pile = state["buildings"]["list"][-1]
        pile.update({"x1": 98, "y1": 95, "x2": 98, "y2": 95,
                     "z": 41, "center": [98, 95, 41],
                     "stockpile_categories": ["wood"]})
        moved = {"stairs": (96, 96, 41),
                 "room": (93, 93, 40, 99, 99, 40),
                 "surface_z": 41, "stage": "upstairs"}
        route = _route(decide(state, dig_site=moved))
        self.assertEqual(len(route), 1)
        self.assertIn(route[0].goal_key, (
            "threat:shelter_route:build_door",
            "threat:shelter_route:make_door"))
        if route[0].action == "build_furniture":
            self.assertEqual(route[0].kwargs["pos"],
                             [97, 96, 41])

    def test_destroyed_door_stone_fallback_without_carpenter(
            self):
        # Seal-limits: destroyer smashed door + carpenter;
        # mason + stone queues a stone door instead of
        # waiting on carpenter recovery.
        state = load_state()
        state["burrows"]["burrows"] = [
            {"id": 0, "name": "Shelter", "tiles": 9, "units": [],
             "bbox": [98, 95, 41, 100, 97, 41]}]
        _add_building(state, "Workshop", subtype="Masons",
                      bid=78)
        _add_building(state, "Stockpile", bid=55)
        pile = state["buildings"]["list"][-1]
        pile.update({"x1": 99, "y1": 95, "x2": 100, "y2": 96,
                     "z": 41, "center": [99, 95, 41],
                     "stockpile_categories": ["food"]})
        _set_stock(state, wood_units=0, stone_units=4)
        route = _route(decide(state, dig_site=None))
        self.assertEqual(len(route), 1)
        self.assertEqual(route[0].action, "queue_job")
        self.assertEqual(route[0].kwargs["job"],
                         "make_stone_door")
        self.assertEqual(route[0].kwargs["building_id"], 78)
        # No stone either: abstain, never guess.
        _set_stock(state, stone_units=0)
        self.assertFalse(_route(decide(state, dig_site=None)))

    def test_malformed_inputs_abstain_never_raise(self):
        for site in (None, {}, {"stairs": "x"},
                     {"stairs": (96, 1, 42), "stage": "stairs"},
                     {"stairs": (96, 96, 42), "stage": "bogus"}):
            self.assertFalse(_route(decide(
                load_state(), dig_site=site)), site)
        state = load_state()
        state["buildings"] = "not a dict"
        self.assertFalse(_route(decide(
            state, dig_site=_shelter_site())))

    def _siege_state(self, citizens_inside, hostile_pos):
        state = load_state()
        _add_building(state, "Door", bid=41)
        door = state["buildings"]["list"][-1]
        door.update({"x1": 97, "y1": 96, "x2": 97, "y2": 96,
                     "z": 41, "center": [97, 96, 41],
                     "forbidden": False})
        state["burrows"]["burrows"] = [
            {"id": 0, "name": "Shelter", "tiles": 20, "units": []}]
        state["burrows"]["alerts"].append(
            {"id": 2, "name": "Shelter Alert", "burrows": [0]})
        state["burrows"]["civ_alert_idx"] = 2
        if citizens_inside:
            for i, c in enumerate(state["units"]["citizens"]):
                c["pos"] = [98 + i % 3, 95 + i % 3, 41]
        _add_hostiles(state, [hostile_pos] * 5)
        return state

    def test_far_siege_locks_once_citizens_inside(self):
        # Alert already up; the lock is the remaining step.
        state = self._siege_state(True, [40, 0, 41])
        locks = [d for d in decide(state)
                 if d.action == "lock_door"]
        self.assertEqual(len(locks), 1)
        self.assertEqual(locks[0].kwargs, {"building_id": 41})
        self.assertEqual(locks[0].goal_key, "threat:seal:bldg_41")

    def test_all_inside_walls_doorway_beside_door(self):
        # Live scratch: forbidden door alone leaked (citizen
        # cleared bit, goblin entered). All inside + material
        # => wall room tile beside door, plus lock.
        state = self._siege_state(True, [40, 0, 41])
        _set_stock(state, wood_units=3)
        walls = [d for d in decide(state)
                 if d.action == "build_wall"
                 and d.goal_key == "threat:seal_wall:bldg_41"]
        self.assertEqual(len(walls), 1)
        self.assertEqual(walls[0].kwargs, {"pos": [98, 96, 41]})
        # Stragglers out: no wall (would cut them off).
        state = self._siege_state(False, [40, 0, 41])
        _set_stock(state, wood_units=3)
        self.assertFalse([d for d in decide(state)
                          if d.goal_key
                          == "threat:seal_wall:bldg_41"])

    def test_captured_or_locked_door_still_walls(self):
        # Live 2026-12-13: goblin on the door tile captured
        # it; lock cannot land, wall-seal is the seal. A
        # locked door likewise must not stop the wall step.
        for patch in ({"captured": True}, {"forbidden": True}):
            state = self._siege_state(True, [40, 0, 41])
            _set_stock(state, wood_units=3)
            door = [b for b in state["buildings"]["list"]
                    if b.get("type") == "Door"][0]
            door.update(patch)
            decisions = decide(state)
            self.assertFalse([d for d in decisions
                              if d.action == "lock_door"], patch)
            self.assertTrue([d for d in decisions
                             if d.goal_key
                             == "threat:seal_wall:bldg_41"], patch)

    def test_stand_down_removes_wall_seal(self):
        state = self._siege_state(True, [40, 0, 41])
        state["units"]["hostiles"] = []
        state["burrows"]["burrows"][0]["bbox"] = \
            [98, 95, 41, 100, 97, 41]
        decisions = decide(state)
        actions = [d.action for d in decisions]
        self.assertIn("set_civilian_alert", actions)
        rem = [d for d in decisions if d.action == "remove_wall"]
        self.assertEqual(len(rem), 1)
        self.assertEqual(rem[0].kwargs, {"pos": [98, 96, 41]})
        self.assertLess(actions.index("set_civilian_alert"),
                        actions.index("remove_wall"))

    def test_far_siege_waits_for_stragglers(self):
        state = self._siege_state(False, [40, 0, 41])
        self.assertFalse([d for d in decide(state)
                          if d.action == "lock_door"])

    def test_near_siege_locks_at_once(self):
        # Hostiles 8 tiles from the doorway itself: seal
        # whoever is inside.
        state = self._siege_state(False, [105, 96, 42])
        locks = [d for d in decide(state)
                 if d.action == "lock_door"]
        self.assertEqual(len(locks), 1)

    def test_gatherer_near_hostiles_does_not_seal_empty_room(
            self):
        # Hostiles near a far-out citizen but 60 tiles from
        # the doorway, nobody inside yet: the old near-tier
        # rule locked the empty room with everyone outside.
        state = self._siege_state(False, [40, 96, 42])
        for c in state["units"]["citizens"]:
            c["pos"] = [50, 96, 42]
        self.assertFalse([d for d in decide(state)
                          if d.action == "lock_door"])

    def test_half_inside_locks_when_hostiles_close_on_door(
            self):
        state = self._siege_state(True, [117, 96, 42])
        citizens = state["units"]["citizens"]
        for c in citizens[(len(citizens) + 1) // 2:]:
            c["pos"] = [60, 60, 42]  # stragglers still out
        locks = [d for d in decide(state)
                 if d.action == "lock_door"]
        self.assertEqual(len(locks), 1)
        self.assertIn("stragglers are cut off", locks[0].reason)

    def test_minority_inside_waits_despite_closing_hostiles(
            self):
        state = self._siege_state(True, [117, 96, 42])
        citizens = state["units"]["citizens"]
        for c in citizens[1:]:
            c["pos"] = [60, 60, 42]
        self.assertFalse([d for d in decide(state)
                          if d.action == "lock_door"])

    def test_critical_doorway_walls_with_straggler_out(self):
        # RR3-6: hostiles 8 tiles from the doorway, one
        # straggler still out — wall whoever is inside; the
        # forbidden door alone leaks (citizen clears its bit,
        # hostile follows), so waiting loses the room.
        state = self._siege_state(True, [105, 96, 42])
        _set_stock(state, wood_units=3)
        state["units"]["citizens"][-1]["pos"] = [60, 60, 42]
        walls = [d for d in decide(state)
                 if d.goal_key == "threat:seal_wall:bldg_41"]
        self.assertEqual(len(walls), 1)
        self.assertEqual(walls[0].kwargs, {"pos": [98, 96, 41]})
        # Nobody inside: no wall for an empty room.
        state = self._siege_state(False, [105, 96, 42])
        _set_stock(state, wood_units=3)
        for c in state["units"]["citizens"]:
            c["pos"] = [60, 60, 42]
        self.assertFalse([d for d in decide(state)
                          if d.goal_key
                          == "threat:seal_wall:bldg_41"])

    def test_destroyer_walls_at_lock_tier(self):
        # RR3-7: a troll (building destroyer) 20 tiles from
        # the doorway, half inside — wall now, do not wait
        # for the stragglers while it smashes the door. The
        # same shape with goblins locks but does not wall.
        for race, want_wall in (("TROLL", True),
                                ("GOBLIN", False)):
            state = self._siege_state(True, [117, 96, 42])
            _set_stock(state, wood_units=3)
            citizens = state["units"]["citizens"]
            for c in citizens[(len(citizens) + 1) // 2:]:
                c["pos"] = [60, 60, 42]
            _add_hostiles(state, [[117, 96, 42]] * 5, race=race)
            walls = [d for d in decide(state)
                     if d.goal_key == "threat:seal_wall:bldg_41"]
            self.assertEqual(bool(walls), want_wall, race)

    def test_admission_opens_seal_for_outsider(self):
        # RR3-6/9: sealed room, one citizen outside near the
        # doorway (straggler or mid-siege migrant), hostiles
        # far — remove the wall-seal and unlock; re-wall is
        # the all-inside rule's job once he is in.
        state = self._siege_state(True, [40, 0, 41])
        _set_stock(state, wood_units=3)
        door = [b for b in state["buildings"]["list"]
                if b.get("type") == "Door"][0]
        door["forbidden"] = True
        state["units"]["citizens"][-1]["pos"] = [95, 96, 42]
        decisions = decide(state)
        admit = [d for d in decisions
                 if d.goal_key.startswith("threat:admit")]
        self.assertEqual(
            [(d.action, d.goal_key) for d in admit],
            [("remove_wall", "threat:admit_wall:bldg_41"),
             ("unlock_door", "threat:admit_unlock:bldg_41")])
        self.assertEqual(admit[0].kwargs, {"pos": [98, 96, 41]})
        self.assertFalse([d for d in decisions
                          if d.action == "lock_door"])
        # Hostiles closing on the doorway: seal stays shut.
        _add_hostiles(state, [[117, 96, 42]] * 5)
        self.assertFalse([d for d in decide(state)
                          if d.goal_key.startswith(
                              "threat:admit")])
        # Outsider still far away: no opening yet.
        state = self._siege_state(True, [40, 0, 41])
        door = [b for b in state["buildings"]["list"]
                if b.get("type") == "Door"][0]
        door["forbidden"] = True
        state["units"]["citizens"][-1]["pos"] = [60, 60, 42]
        self.assertFalse([d for d in decide(state)
                          if d.goal_key.startswith(
                              "threat:admit")])
        # Gathering phase (door never locked, outsider not
        # at the door): no no-op removal spam.
        door["forbidden"] = False
        state["units"]["citizens"][-1]["pos"] = [93, 96, 42]
        self.assertFalse([d for d in decide(state)
                          if d.goal_key.startswith(
                              "threat:admit")])
        # Outsider AT the door (touching it cleared the
        # forbidden bit) beside a standing wall: admit.
        state["units"]["citizens"][-1]["pos"] = [96, 96, 41]
        self.assertTrue([d for d in decide(state)
                         if d.goal_key
                         == "threat:admit_wall:bldg_41"])


class DecideNoblesTests(unittest.TestCase):
    def test_no_manager_appoints_leader(self):
        state = load_state()
        decisions = decide(state, manager=False)
        appts = [d for d in decisions if d.goal_key == "nobles:manager"]
        self.assertEqual(len(appts), 1)
        self.assertEqual(appts[0].action, "ui:appoint_noble")
        self.assertEqual(appts[0].kwargs["position"], "manager")
        self.assertEqual(appts[0].kwargs["unit_id"],
                         state["units"]["citizens"][0]["id"])

    def test_no_manager_skips_insane_first_citizen(self):
        # Live 2026-12-05: Udib Kinrigoth (Melancholy) was first
        # in observe order, so the old pick named him — and the
        # appoint chooser never shows insane dwarves, so the call
        # failed after 21 advances and left the Appoint screen
        # open. The pick now falls to the next sane citizen and
        # the reason names the skip.
        state = load_state()
        first = state["units"]["citizens"][0]
        first["mood"] = 5
        first["mood_name"] = "Melancholy"
        decisions = decide(state, manager=False)
        appts = [d for d in decisions if d.goal_key == "nobles:manager"]
        self.assertEqual(len(appts), 1)
        self.assertEqual(appts[0].action, "ui:appoint_noble")
        self.assertEqual(appts[0].kwargs["unit_id"],
                         state["units"]["citizens"][1]["id"])
        self.assertIn(first["name"], appts[0].reason)
        self.assertIn("Melancholy", appts[0].reason)
        self.assertIn("skipped", appts[0].reason)

    def test_no_manager_all_insane_fails_fast_without_chooser(self):
        # No sane candidate exists: the appointment must NOT open
        # the chooser at all — a log decision names the reason
        # instead of a ui:appoint_noble that would advance 21
        # times and leave the Appoint screen open.
        state = load_state()
        for c in state["units"]["citizens"]:
            c["mood"] = 6
            c["mood_name"] = "Raving"
        decisions = decide(state, manager=False)
        self.assertFalse([d for d in decisions
                          if d.action == "ui:appoint_noble"])
        appts = [d for d in decisions if d.goal_key == "nobles:manager"]
        self.assertEqual(len(appts), 1)
        self.assertEqual(appts[0].action, "log")
        self.assertIn("no sane candidate", appts[0].reason)
        self.assertIn("Raving", appts[0].reason)

    def test_no_manager_malformed_mood_reads_sane(self):
        # Fail open, like _is_mood_insane: a mood that cannot be
        # read (a string where the int belongs, no name) never
        # drops a dwarf from the pick.
        state = load_state()
        first = state["units"]["citizens"][0]
        first["mood"] = "5"
        first["mood_name"] = None
        decisions = decide(state, manager=False)
        appts = [d for d in decisions if d.goal_key == "nobles:manager"]
        self.assertEqual(len(appts), 1)
        self.assertEqual(appts[0].action, "ui:appoint_noble")
        self.assertEqual(appts[0].kwargs["unit_id"], first["id"])

    def test_manager_unknown_no_noble_decision(self):
        state = load_state()
        decisions = decide(state, manager=None)
        self.assertFalse([d for d in decisions if d.domain == "nobles"])

    def test_manager_present_no_noble_decision(self):
        state = load_state()
        decisions = decide(state, manager=True)
        self.assertFalse([d for d in decisions if d.domain == "nobles"])


class DecideProductionTests(unittest.TestCase):
    def test_no_carpenter_builds_one_when_wood(self):
        state = load_state()
        decisions = decide(state, sites=_sites())
        builds = [d for d in decisions
                  if d.goal_key == "production:carpenter"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].kwargs["kind"], "carpenter")

    def test_beds_made_when_carpenter_and_wood(self):
        state = load_state()
        _add_building(state, "Workshop", "Carpenters", bid=12)
        decisions = decide(state)
        makes = [d for d in decisions
                 if d.goal_key == "production:make_bed"]
        self.assertEqual(len(makes), 1)
        self.assertEqual(makes[0].kwargs["job"], "make_bed")

    def test_bed_placed_when_bed_item_in_stock(self):
        state = load_state()
        _add_building(state, "Workshop", "Carpenters", bid=12)
        state["items"]["by_type"].append(
            {"type": "BED", "units": 2, "stacks": 2})
        decisions = decide(state, sites=_sites())
        places = [d for d in decisions if d.goal_key == "production:bed"]
        self.assertEqual(len(places), 1)
        self.assertEqual(places[0].action, "build_furniture")

    def test_bed_rule_skips_occupied_verified_site(self):
        # LP bed loop (2026-11-29): a site a building already
        # overlaps is never proposed — the rule moves to the next
        # VERIFIED site in the list. (The old grid version of this
        # test proposed the next grid cell; the grid is gone, so
        # the verified list is the only source.)
        state = load_state()
        _add_building(state, "Workshop", "Carpenters", bid=12)
        state["items"]["by_type"].append(
            {"type": "BED", "units": 2, "stacks": 2})
        # One bed, on the first verified site.
        _add_bed(state, (92, 90, 175), bid=11)
        decisions = decide(state, sites=_sites())
        places = [d for d in decisions if d.goal_key == "production:bed"]
        self.assertEqual(len(places), 1)
        self.assertEqual(places[0].kwargs["pos"], [93, 90, 175])

    def test_bed_rule_skips_the_live_97_100_tile(self):
        # The live shape: bed_origin (94, 99, 175), 8 beds, and
        # Bed #15 already at the idx-8 tile (97, 100, 175). The
        # rule must never propose the occupied tile — and, since
        # 2026-11-29, it proposes only VERIFIED sites: the old
        # expectation here was [98, 100, 175] (the next grid cell),
        # but live decision 938 (tick 345028) proved that tile is
        # WALL, so asserting it would pin the bug. The verified
        # list is the only source; the proposal is its first free
        # entry, and neither the occupied tile nor the WALL tile
        # next to it is ever proposed.
        state = load_state()
        _add_building(state, "Workshop", "Carpenters", bid=12)
        state["items"]["by_type"].append(
            {"type": "BED", "units": 2, "stacks": 2})
        origin = (94, 99, 175)
        for i in range(7):  # idx 0..6
            _add_bed(state, (origin[0] + (i % 5),
                             origin[1] + (i // 5), origin[2]),
                     bid=10 + i)
        _add_bed(state, (97, 100, 175), bid=20)  # idx 8, Bed #15
        # 8 beds need 9 citizens for the rule to run (fixture: 7).
        state["units"]["citizens"].extend([{}, {}])
        sites = dict(_sites())
        sites["bed_sites"] = [(96, 100, 175), (99, 99, 175)]
        decisions = decide(state, sites=sites)
        places = [d for d in decisions if d.goal_key == "production:bed"]
        self.assertEqual(len(places), 1)
        self.assertEqual(places[0].kwargs["pos"], [96, 100, 175])
        self.assertNotIn(places[0].kwargs["pos"],
                         [[97, 100, 175], [98, 100, 175]])

    def test_bed_rule_proposes_nothing_without_verified_sites(self):
        # No verified bed site means "no build", not a doomed
        # build: the old grid proposed the next cell whatever it
        # was (a WALL tile, live 2026-11-29), so an empty verified
        # list proposes nothing this tick. (The old test pinned a
        # whole 5x5 block occupied; that shape is subsumed — the
        # search returns no sites when no floor is free.)
        state = load_state()
        _add_building(state, "Workshop", "Carpenters", bid=12)
        state["items"]["by_type"].append(
            {"type": "BED", "units": 2, "stacks": 2})
        sites = dict(_sites())
        sites["bed_sites"] = []
        decisions = decide(state, sites=sites)
        places = [d for d in decisions if d.goal_key == "production:bed"]
        self.assertEqual(places, [])

    def test_malformed_bed_sites_raise(self):
        # decide() is pure over the sites it is given: a malformed
        # bed_sites entry fails loudly (ValueError), never a silent
        # pass or a doomed build at a bad tile.
        state = load_state()
        for bad in ([(92, 90)],                      # too short
                    [("x", 90, 175)],                # non-int
                    [(92, 90, True)],                # bool is not int
                    ["92,90,175"],                   # not a triple
                    [[92, 90, 175, 1]]):             # too long
            sites = dict(_sites())
            sites["bed_sites"] = bad
            with self.assertRaises(ValueError, msg=f"bed_sites={bad!r}"):
                decide(state, sites=sites)

    def test_bed_sites_validation_table(self):
        # _bed_sites itself: well-formed entries (list or tuple)
        # normalise to int triples; anything else raises.
        self.assertEqual(_bed_sites([(92, 90, 175), [93, 90, 175]]),
                         [(92, 90, 175), (93, 90, 175)])
        self.assertEqual(_bed_sites(None), [])
        self.assertEqual(_bed_sites([]), [])
        for bad in ([(92, 90)], [("x", 90, 175)], [(92, 90, True)],
                    ["92,90,175"], [[92, 90, 175, 1]], [None]):
            with self.assertRaises(ValueError, msg=f"entry={bad!r}"):
                _bed_sites(bad)

    def test_stone_zero_digs_down(self):
        state = load_state()  # stone 0 in the fixture
        # The dig site is area-derived (never hardcoded): without
        # one the planner does not dig.
        self.assertFalse(any(d.goal_key == "expansion:dig"
                             for d in decide(state)))
        site = {"stairs": (97, 97, 175),
                "room": (94, 94, 174, 100, 100, 174)}
        decisions = decide(state, dig_site=site)
        digs = [d for d in decisions if d.goal_key == "expansion:dig"]
        self.assertEqual(len(digs), 1)
        self.assertEqual(digs[0].kwargs["mode"], "down-stair")
        self.assertEqual(digs[0].action, "dig_to_completion")
        self.assertEqual(digs[0].kwargs["box"],
                         [97, 97, 175, 97, 97, 175])
        # LP-1: the planned entrance rides with the dig, or the
        # §7.2 gate fails closed every tick.
        self.assertEqual(digs[0].kwargs["entrance"], [97, 97])

    def test_room_stage_digs_room(self):
        # LP-10: once the stair is dug the site's stage is "room"
        # and the rule digs the 7x7 room out (stone source +
        # underground farm room) instead of re-digging the stair.
        state = load_state()  # stone 0 in the fixture
        site = {"stairs": (97, 97, 175),
                "room": (94, 94, 174, 100, 100, 174),
                "stage": "room"}
        decisions = decide(state, dig_site=site)
        digs = [d for d in decisions if d.goal_key == "expansion:dig"]
        self.assertEqual(len(digs), 1)
        self.assertEqual(digs[0].action, "dig_to_completion")
        self.assertEqual(digs[0].kwargs["mode"], "dig")
        self.assertEqual(digs[0].kwargs["box"],
                         [94, 94, 174, 100, 100, 174])
        # The entrance is still the stair (x, y): the room is dug
        # space reached through it, never a new hole to open sky.
        self.assertEqual(digs[0].kwargs["entrance"], [97, 97])

    def test_upstairs_stage_carves_up_stair(self):
        # LP-10: a down-stair does not open the tile below, so the
        # next step carves the up-stair on the tile directly below
        # the down-stair (FARMING.md sequence).
        state = load_state()  # stone 0 in the fixture
        # Sealable shelter complete, so §5 owns this dig (the
        # route digs the up-stair itself until the seal exists).
        _add_building(state, "Door", bid=41)
        door = state["buildings"]["list"][-1]
        door.update({"x1": 98, "y1": 97, "x2": 98, "y2": 97,
                     "z": 174, "center": [98, 97, 174],
                     "forbidden": False})
        state["burrows"]["burrows"] = [
            {"id": 0, "name": "Shelter", "tiles": 9, "units": []}]
        site = {"stairs": (97, 97, 175),
                "room": (94, 94, 174, 100, 100, 174),
                "stage": "upstairs"}
        decisions = decide(state, dig_site=site)
        digs = [d for d in decisions if d.goal_key == "expansion:dig"]
        self.assertEqual(len(digs), 1)
        self.assertEqual(digs[0].action, "dig_to_completion")
        self.assertEqual(digs[0].kwargs["mode"], "up-stair")
        self.assertEqual(digs[0].kwargs["box"],
                         [97, 97, 174, 97, 97, 174])
        self.assertEqual(digs[0].kwargs["entrance"], [97, 97])

    def test_priority_order_survival_first(self):
        state = load_state()
        _set_stock(state, drink_units=1, food_units=2)
        decisions = decide(state)
        self.assertLess(decisions[0].priority, 4)
        self.assertIn(decisions[0].domain, ("needs", "threat"))


class DecideFarmTests(unittest.TestCase):
    """LP-2: the planner sets the crop on a built farm plot.

    The plot's current crop rides in the buildings section
    (buildings.lua crop_index/crop); a missing crop_index means
    "unknown", never "fallow"."""

    def _add_farm_plot(self, state, bid=21, z=175, crop_index=-1,
                       crop=None):
        _add_building(state, "FarmPlot", bid=bid)
        plot = state["buildings"]["list"][-1]
        plot["z"] = z
        plot["center"] = [89, 86, z]
        if crop_index is not None:
            plot["crop_index"] = crop_index
        if crop is not None:
            plot["crop"] = crop
        return plot

    def _add_seeds(self, state, plant, units):
        state["stocks"]["by_material"].append(
            {"type": "SEEDS", "units": units,
             "material": f"PLANT:{plant}:SEED"})

    def _dig_site(self):
        return {"stairs": (97, 97, 175), "surface_z": 175}

    def test_no_farm_plot_sets_no_crop(self):
        state = load_state()
        decisions = decide(state, dig_site=self._dig_site())
        self.assertFalse(any(d.action == "set_farm_crop"
                             for d in decisions))

    def test_fallow_surface_plot_plants_plan_crop_not_most_seeds(
            self):
        # planner-farm-rule-alignment (2026-12-04): the crop
        # comes from the season plan, never from a seed-count
        # ranking here — the old most-seeds pick (BILBERRY, 8
        # seeds) disagreed with the farm task, which plants the
        # plan's crop (RASPBERRY, 5 seeds). The plan's why rides
        # in the reason, so the model sees why this crop.
        state = load_state()
        self._add_farm_plot(state, bid=21, z=175, crop_index=-1)
        self._add_seeds(state, "BILBERRY", 8)
        self._add_seeds(state, "RASPBERRY", 5)
        plan = {21: {"plant": "RASPBERRY",
                     "why": "variety, drink variety"}}
        decisions = decide(state, dig_site=self._dig_site(),
                           farm_plan=plan)
        crops = [d for d in decisions
                 if d.goal_key == "needs:farm-crop"]
        self.assertEqual(len(crops), 1)
        self.assertEqual(crops[0].action, "set_farm_crop")
        self.assertEqual(crops[0].kwargs["building_id"], 21)
        self.assertEqual(crops[0].kwargs["plant"], "RASPBERRY")
        self.assertIn("variety, drink variety", crops[0].reason)

    def test_plot_with_brewable_crop_sets_nothing(self):
        state = load_state()
        self._add_farm_plot(state, bid=21, z=175, crop_index=100,
                            crop="BILBERRY")
        self._add_seeds(state, "BILBERRY", 8)
        decisions = decide(state, dig_site=self._dig_site())
        self.assertFalse(any(d.action == "set_farm_crop"
                             for d in decisions))

    def test_underground_plot_plants_plump_helmet(self):
        state = load_state()
        self._add_farm_plot(state, bid=21, z=174, crop_index=-1)
        self._add_seeds(state, "MUSHROOM_HELMET_PLUMP", 21)
        self._add_seeds(state, "BILBERRY", 8)
        plan = {21: {"plant": "MUSHROOM_HELMET_PLUMP",
                     "why": "staple, food and drink"}}
        decisions = decide(state, dig_site=self._dig_site(),
                           farm_plan=plan)
        crops = [d for d in decisions
                 if d.goal_key == "needs:farm-crop"]
        self.assertEqual(len(crops), 1)
        self.assertEqual(crops[0].kwargs["plant"],
                         "MUSHROOM_HELMET_PLUMP")

    def test_dug_in_fort_plants_plump_helmet_on_fallow_plot(self):
        # VG-54 (Udibendok, live 2026-12-01): plot 5 at z49,
        # fallow, 50 plump helmet seeds in stock — and 0 farm
        # decisions in 902 journal rows, because surface_z read
        # 49 (the modal building z) and no plot was underground
        # relative to it. The planner no longer derives light
        # from surface_z at all (planner-farm-rule-alignment):
        # the plan's probe knows the light, so the fallow
        # underground plot gets the staple whatever surface_z
        # reads.
        state = load_state()
        self._add_farm_plot(state, bid=5, z=49, crop_index=-1)
        self._add_seeds(state, "MUSHROOM_HELMET_PLUMP", 50)
        plan = {5: {"plant": "MUSHROOM_HELMET_PLUMP",
                    "why": "staple, food and drink"}}
        decisions = decide(state, dig_site={
            "stairs": (97, 97, 50), "surface_z": 50},
            farm_plan=plan)
        crops = [d for d in decisions
                 if d.goal_key == "needs:farm-crop"]
        self.assertEqual(len(crops), 1)
        self.assertEqual(crops[0].action, "set_farm_crop")
        self.assertEqual(crops[0].kwargs["building_id"], 5)
        self.assertEqual(crops[0].kwargs["plant"],
                         "MUSHROOM_HELMET_PLUMP")

    def test_crop_rule_ignores_surface_z(self):
        # The VG-54 symptom, closed by construction: with the
        # old wrong surface_z=49 the z49 plot read as surface
        # and the rule stayed silent. The rule no longer reads
        # surface_z — the plan names the crop — so even the
        # wrong value plants the plan's staple.
        state = load_state()
        self._add_farm_plot(state, bid=5, z=49, crop_index=-1)
        self._add_seeds(state, "MUSHROOM_HELMET_PLUMP", 50)
        plan = {5: {"plant": "MUSHROOM_HELMET_PLUMP",
                    "why": "staple, food and drink"}}
        decisions = decide(state, dig_site={
            "stairs": (97, 97, 49), "surface_z": 49},
            farm_plan=plan)
        crops = [d for d in decisions
                 if d.goal_key == "needs:farm-crop"]
        self.assertEqual(len(crops), 1)
        self.assertEqual(crops[0].kwargs["plant"],
                         "MUSHROOM_HELMET_PLUMP")

    def test_crop_rule_works_without_dig_site(self):
        # LP-3: once the room is dug the dig site is exhausted
        # (None), but the underground staple plot still needs its
        # first crop. The plan carries the light, so no dig site
        # (and no surface_z fallback) is needed at all.
        state = load_state()
        self._add_farm_plot(state, bid=21, z=174, crop_index=-1)
        self._add_seeds(state, "MUSHROOM_HELMET_PLUMP", 21)
        plan = {21: {"plant": "MUSHROOM_HELMET_PLUMP",
                     "why": "staple, food and drink"}}
        decisions = decide(state, dig_site=None, sites=_sites(),
                           farm_plan=plan)
        crops = [d for d in decisions
                 if d.goal_key == "needs:farm-crop"]
        self.assertEqual(len(crops), 1)
        self.assertEqual(crops[0].kwargs["plant"],
                         "MUSHROOM_HELMET_PLUMP")

    def test_no_seeds_sets_nothing(self):
        # The plan names the fallow (no seeds): a log decision
        # carries the plan's reason, never a guessed crop.
        state = load_state()
        self._add_farm_plot(state, bid=21, z=175, crop_index=-1)
        plan = {21: {
            "plant": None,
            "why": ("no crop can be planted here this season: "
                    "no seeds on hand for a crop that grows in "
                    "this season and light, or no workshop to "
                    "process it, or too few days left to ripen")}}
        decisions = decide(state, dig_site=self._dig_site(),
                           farm_plan=plan)
        self.assertFalse(any(d.action == "set_farm_crop"
                             for d in decisions))
        holds = [d for d in decisions
                 if d.goal_key == "needs:farm-fallow"]
        self.assertEqual(len(holds), 1)
        self.assertEqual(holds[0].action, "log")
        self.assertIn("no crop can be planted here this season",
                      holds[0].reason)

    def test_no_plan_names_need_not_crop(self):
        # No plan on hand at all: the rule names the need and
        # defers to the farm task — it never guesses a crop by
        # seed count, even with 8 bilberry seeds in stock.
        state = load_state()
        self._add_farm_plot(state, bid=21, z=175, crop_index=-1)
        self._add_seeds(state, "BILBERRY", 8)
        decisions = decide(state, dig_site=self._dig_site())
        self.assertFalse(any(d.action == "set_farm_crop"
                             for d in decisions))
        holds = [d for d in decisions
                 if d.goal_key == "needs:farm-fallow"]
        self.assertEqual(len(holds), 1)
        self.assertEqual(holds[0].action, "log")
        self.assertEqual(holds[0].decision,
                         "farm plot #21 needs its season crop")
        self.assertNotIn("BILBERRY", holds[0].decision)
        self.assertNotIn("BILBERRY", holds[0].reason)

    def test_plan_entry_missing_fails_closed(self):
        # The plan covers another plot, not this one (built
        # after the cached plan): no decision at all — the next
        # plan refresh covers it, never a guess.
        state = load_state()
        self._add_farm_plot(state, bid=21, z=175, crop_index=-1)
        self._add_seeds(state, "BILBERRY", 8)
        plan = {99: {"plant": "BILBERRY",
                     "why": "variety, drink variety"}}
        decisions = decide(state, dig_site=self._dig_site(),
                           farm_plan=plan)
        self.assertFalse(any(d.goal_key in (
            "needs:farm-crop", "needs:farm-fallow")
            for d in decisions))

    def test_malformed_plan_entry_fails_closed(self):
        # A non-dict entry, a non-str plant, an empty plant, a
        # non-str why, an empty why: none of them plants a crop
        # or logs a hold — a malformed plan is no decision, never
        # a guessed crop.
        cases = [
            "not-a-dict",
            {"plant": 5, "why": "variety, drink variety"},
            {"plant": "", "why": "variety, drink variety"},
            {"plant": "BILBERRY", "why": 5},
            {"plant": "BILBERRY", "why": ""},
            {"plant": "BILBERRY"},
            {"why": "variety, drink variety"},
        ]
        for entry in cases:
            with self.subTest(entry=entry):
                state = load_state()
                self._add_farm_plot(state, bid=21, z=175,
                                    crop_index=-1)
                self._add_seeds(state, "BILBERRY", 8)
                decisions = decide(
                    state, dig_site=self._dig_site(),
                    farm_plan={21: entry})
                self.assertFalse(any(d.goal_key in (
                    "needs:farm-crop", "needs:farm-fallow")
                    for d in decisions))

    def test_plan_str_keys_honoured(self):
        # A plan that crossed JSON carries str keys; the rule
        # still finds the plot's entry.
        state = load_state()
        self._add_farm_plot(state, bid=21, z=175, crop_index=-1)
        self._add_seeds(state, "BILBERRY", 8)
        plan = {"21": {"plant": "BILBERRY",
                       "why": "variety, drink variety"}}
        decisions = decide(state, dig_site=self._dig_site(),
                           farm_plan=plan)
        crops = [d for d in decisions
                 if d.goal_key == "needs:farm-crop"]
        self.assertEqual(len(crops), 1)
        self.assertEqual(crops[0].kwargs["plant"], "BILBERRY")

    def test_fallow_log_deduped(self):
        # One log per (plot, reason): a second decide() with the
        # pair already logged stays silent, and a changed reason
        # re-logs.
        state = load_state()
        self._add_farm_plot(state, bid=21, z=175, crop_index=-1)
        why = ("no crop can be planted here this season: "
               "no seeds on hand")
        plan = {21: {"plant": None, "why": why}}
        decisions = decide(state, dig_site=self._dig_site(),
                           farm_plan=plan)
        holds = [d for d in decisions
                 if d.goal_key == "needs:farm-fallow"]
        self.assertEqual(len(holds), 1)
        logged = {(21, why)}
        decisions = decide(state, dig_site=self._dig_site(),
                           farm_plan=plan,
                           logged_farm_fallow=logged)
        self.assertFalse(any(d.goal_key == "needs:farm-fallow"
                             for d in decisions))
        new_why = ("no crop can be planted here this season: "
                   "too few days left to ripen")
        plan = {21: {"plant": None, "why": new_why}}
        decisions = decide(state, dig_site=self._dig_site(),
                           farm_plan=plan,
                           logged_farm_fallow=logged)
        holds = [d for d in decisions
                 if d.goal_key == "needs:farm-fallow"]
        self.assertEqual(len(holds), 1)
        self.assertIn("too few days left", holds[0].reason)

    def test_missing_crop_index_fails_closed(self):
        state = load_state()
        self._add_farm_plot(state, bid=21, z=175, crop_index=None)
        self._add_seeds(state, "BILBERRY", 8)
        decisions = decide(state, dig_site=self._dig_site())
        self.assertFalse(any(d.action == "set_farm_crop"
                             for d in decisions))

    def test_crop_rule_needs_no_surface_z(self):
        # The old test pinned "no surface_z fails closed"; the
        # rule no longer reads surface_z at all — with a plan on
        # hand it plants without one.
        state = load_state()
        self._add_farm_plot(state, bid=21, z=175, crop_index=-1)
        self._add_seeds(state, "BILBERRY", 8)
        plan = {21: {"plant": "BILBERRY",
                     "why": "variety, drink variety"}}
        decisions = decide(state, dig_site={"stairs": (97, 97, 175)},
                           farm_plan=plan)
        crops = [d for d in decisions
                 if d.goal_key == "needs:farm-crop"]
        self.assertEqual(len(crops), 1)
        self.assertEqual(crops[0].kwargs["plant"], "BILBERRY")

    def test_non_brewable_crop_overridden_only_when_drink_critical(
            self):
        state = load_state()
        self._add_farm_plot(state, bid=21, z=175, crop_index=90,
                            crop="BUSH_QUARRY")
        self._add_seeds(state, "BILBERRY", 8)
        _set_stock(state, drink_units=0)
        plan = {21: {"plant": "BILBERRY",
                     "why": "variety, drink variety"}}
        decisions = decide(state, dig_site=self._dig_site(),
                           farm_plan=plan)
        crops = [d for d in decisions
                 if d.goal_key == "needs:farm-crop"]
        self.assertEqual(len(crops), 1)
        self.assertEqual(crops[0].kwargs["plant"], "BILBERRY")
        # Drink fine: the growing food crop is left alone.
        _set_stock(state, drink_units=30)
        decisions = decide(state, dig_site=self._dig_site(),
                           farm_plan=plan)
        self.assertFalse(any(d.action == "set_farm_crop"
                             for d in decisions))

    def test_farm_crop_lists_agree(self):
        # The planner's table and the farm plan's list are twins;
        # a crop added to one and not the other is a drift bug.
        from dfagent_harness.farm_plan import SURFACE_CANDIDATES
        from dfagent_harness.planner import _FARM_CROPS
        surface = {raw for raw, (_, under) in _FARM_CROPS.items()
                   if not under}
        self.assertEqual(surface, set(SURFACE_CANDIDATES))


class DecideFarmScaleTests(unittest.TestCase):
    """LP-3: farm plots scale with the fort; the underground
    staple plot comes first (FARMING_PLAN rule 1)."""

    def _state_with_plots(self, plots, citizens=13):
        # plots: [(z, ...)] — one FarmPlot entry per z given.
        state = load_state()
        _set_stock(state, drink_units=60, food_units=30)
        _add_building(state, "Workshop", "Still", bid=10)
        for i, z in enumerate(plots):
            _add_building(state, "FarmPlot", bid=21 + i)
            plot = state["buildings"]["list"][-1]
            plot["z"] = z
            plot["center"] = [89, 86, z]
            plot["crop_index"] = 86
            plot["crop"] = "BILBERRY"
        # Citizens set the plot target (1 per 5, min 2): the
        # fixture has 7; pad with idle peasants to reach the count.
        have = len(state["units"]["citizens"])
        for i in range(have, citizens):
            state["units"]["citizens"].append(
                {"id": 20000 + i, "pos": [97, 97, 175],
                 "profession": "Peasant", "labors": [],
                 "idle": True})
        return state

    def _sites_with_underground(self):
        sites = _sites()
        sites["underground_farm_site"] = (96, 97, 174)
        return sites

    def test_underground_staple_built_first(self):
        # 13 citizens, 1 surface plot, no underground plot: the
        # staple goes in the dug room before a second surface plot.
        state = self._state_with_plots([175])
        decisions = decide(state, sites=self._sites_with_underground())
        builds = [d for d in decisions
                  if d.action == "build_farm_plot"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].goal_key, "expansion:farm-underground")
        self.assertEqual(builds[0].kwargs["x"], 96)
        self.assertEqual(builds[0].kwargs["y"], 97)
        self.assertEqual(builds[0].kwargs["z"], 174)

    def test_surface_plot_built_to_target(self):
        # 1 underground + 1 surface, 13 citizens (target 3): the
        # next build is a surface plot.
        state = self._state_with_plots([174, 175])
        decisions = decide(state, sites=self._sites_with_underground())
        builds = [d for d in decisions
                  if d.action == "build_farm_plot"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].goal_key, "expansion:farm")
        self.assertEqual(builds[0].kwargs["z"], 175)

    def test_no_build_at_target(self):
        # 1 underground + 2 surface, 13 citizens (target 3): done.
        state = self._state_with_plots([174, 175, 175])
        decisions = decide(state, sites=self._sites_with_underground())
        builds = [d for d in decisions
                  if d.action == "build_farm_plot"]
        self.assertEqual(builds, [])

    def test_no_underground_site_builds_surface(self):
        # No dug room (no underground site): the old behaviour —
        # a surface plot when below target.
        state = self._state_with_plots([])
        decisions = decide(state, sites=_sites())
        builds = [d for d in decisions
                  if d.action == "build_farm_plot"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].goal_key, "expansion:farm")
        self.assertEqual(builds[0].kwargs["z"], 175)


class DecideLaborTests(unittest.TestCase):
    """LP-3: the planner assigns survival labors when drink/food
    is critical and too few citizens hold them.

    Live: Mestthos alone held HERBALIST + PLANT + COOK + BREWER
    while 14 citizens starved; the journal holds zero
    labor_toggle decisions because no rule ever called it."""

    def _set_citizens(self, state, specs):
        """specs: (id, name, profession, idle, labors or None)."""
        # Wood/stone above their reserve floors (wood-supply,
        # stone-supply): isolate rules 1b/1c from the supply
        # rules' labor toggles.
        _set_stock(state, wood_units=20, stone_units=20)
        state["units"]["citizens"] = [
            {"id": i, "name": n, "profession": p, "idle": idle,
             # LP-stress: the real snapshot always carries a
             # stress dict (units.lua) — baseline content (3).
             "stress": {"level": 0, "category": 3},
             **({} if labors is None else {"labors": labors})}
            for i, n, p, idle, labors in specs]

    def _toggles(self, decisions):
        return [d for d in decisions if d.action == "labor_toggle"]

    def _make_insane(self, state, index):
        """Mark citizens[index] Raving at category 2 (VG-49's
        shape: mood 6, level 50000, category 2 — the case the
        category check alone misses)."""
        c = state["units"]["citizens"][index]
        c["mood"] = 6
        c["mood_name"] = "Raving"
        c["stress"] = {"level": 50000, "category": 2}

    def test_enables_herbalist_when_only_one_holder(self):
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Bomrek", "Peasant", True, []),
            (3, "Solon", "Peasant", False, []),
        ])
        toggles = self._toggles(decide(state))
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["labor"], "HERBALIST")
        self.assertEqual(toggles[0].kwargs["unit"], 2)  # idle first
        self.assertTrue(toggles[0].kwargs["on"])
        self.assertEqual(toggles[0].goal_key, "labor:HERBALIST:2")

    def test_enables_plant_when_herbalist_met(self):
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Bomrek", "Peasant", True, ["HERBALIST"]),
            (3, "Catten", "Peasant", True, []),
        ])
        toggles = self._toggles(decide(state))
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["labor"], "PLANT")
        # Bomrek (id 2) sorts first: idle peasant lacking PLANT.
        self.assertEqual(toggles[0].kwargs["unit"], 2)

    def test_silent_when_counts_met(self):
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Bomrek", "Peasant", True, ["HERBALIST"]),
            (3, "Catten", "Peasant", True, ["PLANT"]),
            (4, "Dastot", "Brewer", True, ["BREWER"]),
        ])
        self.assertEqual(self._toggles(decide(state)), [])

    def test_skips_children(self):
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (5, "Shorast", "Dwarven Child", True, []),
        ])
        self.assertEqual(self._toggles(decide(state)), [])

    def test_skips_insane_category_two_for_herbalist(self):
        # Rule 1b, VG-49's case: the idle candidate is Raving
        # at category 2 — the category check alone would rank
        # him first (idle peasant); the toggle must name the
        # sane dwarf instead.
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Bomrek", "Peasant", True, []),
            (3, "Solon", "Peasant", True, []),
        ])
        self._make_insane(state, 1)
        toggles = self._toggles(decide(state))
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["labor"], "HERBALIST")
        self.assertEqual(toggles[0].kwargs["unit"], 3)
        self.assertEqual(toggles[0].goal_key, "labor:HERBALIST:3")

    def test_insane_only_candidate_is_silent(self):
        # The only candidate is insane: no toggle at all — the
        # rule stays silent instead of emitting a doomed toggle
        # that labor_toggle would refuse named.
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Bomrek", "Peasant", True, []),
        ])
        self._make_insane(state, 1)
        self.assertEqual(self._toggles(decide(state)), [])

    def test_one_toggle_per_tick(self):
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Bomrek", "Peasant", True, []),
        ])
        # Short on HERBALIST (1/2) and PLANT (1/2): one toggle only.
        toggles = self._toggles(decide(state))
        self.assertEqual(len(toggles), 1)

    def test_citizen_without_labors_list_fails_closed(self):
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Bomrek", "Peasant", True, None),  # no labors key
        ])
        # No crash, no toggle: unknown labors are never "lacks it".
        self.assertEqual(self._toggles(decide(state)), [])

    def test_no_fire_when_drink_and_food_healthy(self):
        state = load_state()
        _set_stock(state, drink_units=60, food_units=45)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Bomrek", "Peasant", True, []),
        ])
        self.assertEqual(self._toggles(decide(state)), [])

    def test_brewer_skipped_without_still(self):
        # BREWER wants a Still; with no Still the rule never asks
        # for a brewer even when nobody holds the labor.
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT"]),
            (2, "Bomrek", "Peasant", True, ["HERBALIST", "PLANT"]),
        ])
        toggles = self._toggles(decide(state))
        self.assertEqual(toggles, [])

    # LP-13 (1c, miner): a dig with no miner is a designation
    # that never completes (live, decision 1048: Dig job 5430 sat
    # the whole 180s wait because no living citizen held MINE).
    def test_enables_mine_when_dig_planned_and_no_miner(self):
        state = load_state()
        _set_stock(state, drink_units=60, food_units=45)
        self._set_citizens(state, [
            (1, "Kogan", "Expedition Leader", False,
             ["CARPENTER", "BREWER", "HERBALIST"]),
            (2, "Logem", "Planter", True, ["HERBALIST", "PLANT"]),
            (3, "Olon", "Dwarven Child", True, ["PLANT"]),
        ])
        dig_site = {"stairs": (95, 95, 175),
                    "room": (94, 96, 174, 98, 98, 174),
                    "surface_z": 175, "deep": True,
                    "deep_xy": (95, 96)}
        toggles = self._toggles(decide(state, dig_site=dig_site))
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["labor"], "MINE")
        self.assertEqual(toggles[0].kwargs["unit"], 2)  # idle first
        self.assertTrue(toggles[0].kwargs["on"])
        self.assertEqual(toggles[0].goal_key, "labor:MINE:2")

    def test_mine_toggles_second_miner_when_only_one(self):
        # Want is 2 (redundancy: live, Kogan held MINE alone for
        # an hour without mining). One holder still fires — on the
        # idle adult lacking it.
        state = load_state()
        _set_stock(state, drink_units=60, food_units=45)
        self._set_citizens(state, [
            (1, "Kogan", "Expedition Leader", False,
             ["MINE", "CARPENTER"]),
            (2, "Logem", "Planter", True, ["HERBALIST", "PLANT"]),
        ])
        dig_site = {"stairs": (95, 95, 175),
                    "room": (94, 96, 174, 98, 98, 174),
                    "surface_z": 175, "deep": True,
                    "deep_xy": (95, 96)}
        toggles = self._toggles(decide(state, dig_site=dig_site))
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["labor"], "MINE")
        self.assertEqual(toggles[0].kwargs["unit"], 2)
        self.assertEqual(toggles[0].goal_key, "labor:MINE:2")

    def test_mine_never_picks_a_baby(self):
        # LP-13, 2026-11-29 (live, tick 277777): the miner rule
        # toggled MINE on Kikrost, a baby — the exclusion only named
        # "Dwarven Child" and babies are "Dwarven Baby". Babies are
        # always idle, so the idle-first sort picks them over working
        # adults. The idle baby must lose to the busy adult.
        state = load_state()
        _set_stock(state, drink_units=60, food_units=45)
        self._set_citizens(state, [
            (1, "Kogan", "Expedition Leader", False,
             ["MINE", "CARPENTER"]),
            (2, "Logem", "Planter", False, ["HERBALIST", "PLANT"]),
            (3, "Kikrost", "Dwarven Baby", True, []),
        ])
        dig_site = {"stairs": (95, 95, 175),
                    "room": (94, 96, 174, 98, 98, 174),
                    "surface_z": 175, "deep": True,
                    "deep_xy": (95, 96)}
        toggles = self._toggles(decide(state, dig_site=dig_site))
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["unit"], 2)
        self.assertEqual(toggles[0].goal_key, "labor:MINE:2")

    def test_mine_skips_insane_category_two(self):
        # Rule 1c, VG-49's case: the idle candidate is Raving
        # at category 2; the toggle must name the sane dwarf.
        state = load_state()
        _set_stock(state, drink_units=60, food_units=45)
        self._set_citizens(state, [
            (1, "Kogan", "Expedition Leader", False,
             ["CARPENTER", "BREWER", "HERBALIST"]),
            (2, "Logem", "Planter", True, ["HERBALIST", "PLANT"]),
            (3, "Olon", "Planter", True, ["PLANT"]),
        ])
        self._make_insane(state, 1)
        dig_site = {"stairs": (95, 95, 175),
                    "room": (94, 96, 174, 98, 98, 174),
                    "surface_z": 175, "deep": True,
                    "deep_xy": (95, 96)}
        toggles = self._toggles(decide(state, dig_site=dig_site))
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["labor"], "MINE")
        self.assertEqual(toggles[0].kwargs["unit"], 3)
        self.assertEqual(toggles[0].goal_key, "labor:MINE:3")

    def test_mine_silent_when_only_candidate_insane(self):
        # One MINE holder (want 2) and the only other adult
        # insane: no toggle — the second-miner want goes
        # unfilled this tick rather than landing on a dwarf who
        # takes no orders. (The dig itself still proceeds on
        # the able holder; only the toggle stays silent.)
        state = load_state()
        _set_stock(state, drink_units=60, food_units=45)
        self._set_citizens(state, [
            (1, "Kogan", "Expedition Leader", False,
             ["MINE", "CARPENTER"]),
            (2, "Logem", "Planter", True, ["HERBALIST", "PLANT"]),
        ])
        self._make_insane(state, 1)
        dig_site = {"stairs": (95, 95, 175),
                    "room": (94, 96, 174, 98, 98, 174),
                    "surface_z": 175, "deep": True,
                    "deep_xy": (95, 96)}
        self.assertEqual(
            self._toggles(decide(state, dig_site=dig_site)), [])

    def test_mine_silent_when_two_miners_exist(self):
        state = load_state()
        _set_stock(state, drink_units=60, food_units=45)
        self._set_citizens(state, [
            (1, "Kogan", "Expedition Leader", False,
             ["MINE", "CARPENTER"]),
            (2, "Logem", "Planter", True, ["MINE", "HERBALIST"]),
        ])
        dig_site = {"stairs": (95, 95, 175),
                    "room": (94, 96, 174, 98, 98, 174),
                    "surface_z": 175, "deep": True,
                    "deep_xy": (95, 96)}
        self.assertEqual(
            self._toggles(decide(state, dig_site=dig_site)), [])

    def test_mine_silent_without_a_dig(self):
        state = load_state()
        _set_stock(state, drink_units=60, food_units=45)
        self._set_citizens(state, [
            (1, "Kogan", "Expedition Leader", False,
             ["CARPENTER", "BREWER"]),
            (2, "Logem", "Planter", True, ["HERBALIST", "PLANT"]),
        ])
        # No dig_site: no miner needed, no toggle.
        self.assertEqual(self._toggles(decide(state)), [])

    def test_1b_insane_holders_do_not_meet_want(self):
        # LP-21: two insane HERBALIST holders (want 2) at able
        # stress (category 2, VG-49 values) — the want read
        # met on the count before the fix, so the rule stayed
        # silent while no sane dwarf held the labor.
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Mad1", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Mad2", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (3, "Bomrek", "Peasant", True, []),
        ])
        for c in state["units"]["citizens"][:2]:
            c["mood"] = 6
            c["mood_name"] = "Raving"
            c["stress"] = {"level": 50000, "category": 2}
        toggles = self._toggles(decide(state))
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["labor"], "HERBALIST")
        self.assertEqual(toggles[0].kwargs["unit"], 3)

    def test_1b_insane_cook_holder_does_not_meet_want(self):
        # LP-21: a single insane COOK holder (want 1) — the
        # want read met before the fix, so no cook was ever
        # enabled while the fort's only cook took no orders.
        # HERBALIST / PLANT / BREWER are met by sane holders
        # so the COOK want is the one under test.
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        _add_building(state, "Workshop", "Still", bid=8)
        _add_building(state, "Workshop", "Kitchen", bid=9)
        self._set_citizens(state, [
            (1, "Sane1", "Herbalist", False,
             ["HERBALIST", "PLANT"]),
            (2, "Sane2", "Herbalist", False,
             ["HERBALIST", "PLANT"]),
            (3, "Brewer", "Brewer", False, ["BREWER"]),
            (4, "Mad", "Cook", False, ["COOK"]),
            (5, "Bomrek", "Peasant", True, []),
        ])
        mad = state["units"]["citizens"][3]
        mad["mood"] = 6
        mad["mood_name"] = "Raving"
        mad["stress"] = {"level": 50000, "category": 2}
        toggles = self._toggles(decide(state))
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["labor"], "COOK")
        self.assertEqual(toggles[0].kwargs["unit"], 5)

    def test_1c_insane_holders_do_not_meet_want(self):
        # LP-21: an insane MINE holder (category 2, VG-49
        # values) plus one sane holder — the want of two read
        # met on the count before the fix, so no second miner
        # was enabled while only one sane dwarf could mine.
        state = load_state()
        _set_stock(state, drink_units=60, food_units=45)
        self._set_citizens(state, [
            (1, "Mad", "Miner", True, ["MINE"]),
            (2, "Sane", "Miner", False, ["MINE"]),
            (3, "Bomrek", "Peasant", True, []),
        ])
        mad = state["units"]["citizens"][0]
        mad["mood"] = 6
        mad["mood_name"] = "Raving"
        mad["stress"] = {"level": 50000, "category": 2}
        dig_site = {"stairs": (95, 95, 175),
                    "room": (94, 96, 174, 98, 98, 174),
                    "surface_z": 175, "deep": True,
                    "deep_xy": (95, 96)}
        toggles = [d for d in decide(state, dig_site=dig_site)
                   if d.action == "labor_toggle"
                   and d.kwargs.get("labor") == "MINE"]
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["unit"], 3)
        self.assertEqual(toggles[0].goal_key, "labor:MINE:3")

    # LP-26 Run B, 2026-12-02: the HERBALIST want scales with the
    # queued GatherPlants backlog. Live: 220 queued jobs, 2
    # herbalists (want met, rule silent), 8 idle dwarves, 1 gather
    # in progress. A box-deep backlog means more hands.
    def _gather_jobs(self, n):
        return [{"id": 9000 + i, "type": "GatherPlants",
                 "pos": [40 + i, 113, 50]} for i in range(n)]

    def test_herbalist_want_rises_to_four_with_backlog(self):
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Bomrek", "Peasant", True, ["HERBALIST"]),
            (3, "Solon", "Peasant", True, []),
        ])
        state["jobs"]["list"] = self._gather_jobs(15)
        toggles = self._toggles(decide(state))
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["labor"], "HERBALIST")
        self.assertEqual(toggles[0].kwargs["unit"], 3)
        self.assertEqual(toggles[0].goal_key, "labor:HERBALIST:3")

    def test_herbalist_silent_when_four_holders_and_backlog(self):
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Bomrek", "Peasant", True,
             ["HERBALIST", "PLANT"]),
            (3, "Catten", "Peasant", True,
             ["HERBALIST", "PLANT"]),
            (4, "Dastot", "Peasant", True, ["HERBALIST"]),
        ])
        state["jobs"]["list"] = self._gather_jobs(15)
        self.assertEqual(self._toggles(decide(state)), [])

    def test_herbalist_want_stays_two_below_backlog(self):
        # 14 queued jobs (just under one full box): the want is
        # still 2, so 2 holders stay silent.
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Mestthos", "Herbalist", False,
             ["HERBALIST", "PLANT", "BREWER", "COOK"]),
            (2, "Bomrek", "Peasant", True,
             ["HERBALIST", "PLANT"]),
            (3, "Catten", "Peasant", True, ["PLANT"]),
            (4, "Dastot", "Brewer", True, ["BREWER"]),
        ])
        state["jobs"]["list"] = self._gather_jobs(14)
        self.assertEqual(self._toggles(decide(state)), [])


class DecideMissingSectionTests(unittest.TestCase):
    """A missing section means "unknown", never "zero/absent".

    Regression for the live 2026-11-26 duplicate-carpenter bug:
    three carpenters (#15/#17/#21) were built, one per tick whose
    buildings section failed and was read as "no carpenter".
    """

    def test_missing_buildings_section_builds_nothing(self):
        state = load_state()
        del state["buildings"]
        _set_stock(state, drink_units=1, food_units=2)
        decisions = decide(state)
        actions = {d.action for d in decisions}
        self.assertNotIn("build_workshop", actions)
        self.assertNotIn("build_farm_plot", actions)
        self.assertNotIn("ui:create_stockpile", actions)
        self.assertNotIn("build_furniture", actions)
        self.assertNotIn("queue_job", actions)
        self.assertNotIn("designate_gather", actions)

    def test_missing_stocks_section_skips_needs_and_production(self):
        state = load_state()
        del state["stocks"]
        _add_building(state, "Workshop", "Still", bid=14)
        _add_building(state, "Workshop", "Carpenters", bid=15)
        _add_building(state, "Workshop", "Kitchen", bid=16)
        state["buildings"]["summary"].append({"type": "Bed", "count": 7})
        decisions = decide(state)
        actions = {d.action for d in decisions}
        self.assertNotIn("queue_job", actions)
        self.assertNotIn("designate_gather", actions)
        self.assertNotIn("build_workshop", actions)
        self.assertNotIn("designate_dig", actions)

    def test_missing_jobs_section_skips_queues(self):
        state = load_state()
        del state["jobs"]
        _add_building(state, "Workshop", "Still", bid=14)
        _add_building(state, "Workshop", "Carpenters", bid=15)
        _add_building(state, "Workshop", "Kitchen", bid=16)
        state["buildings"]["summary"].append({"type": "Bed", "count": 7})
        _set_stock(state, drink_units=1, food_units=1, barrels=5)
        state["stocks"]["by_material"].append(
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:DRINK",
             "units": 5})
        decisions = decide(state)
        actions = {d.action for d in decisions}
        self.assertNotIn("queue_job", actions)

    def test_missing_units_section_skips_threat(self):
        state = load_state()
        del state["units"]
        decisions = decide(state)
        domains = {d.domain for d in decisions}
        self.assertNotIn("threat", domains)


class DecideMalformedStocksTests(unittest.TestCase):
    """A malformed stock value means "unknown", never a raise and
    never a false shortage.

    Pre-fix control (repro /tmp/repro_coercion.py, 2026-12-03):
    drink_units="30" raised TypeError on the first '<=' in the
    survival rules, and drink_units=True read as 1 and fired a
    false-critical brew/still/gather. Malformed drink/food/wood/
    stone/seeds/barrels now read as None in the summary and the
    rules abstain; a genuine 0 still fires the critical rules.
    """

    def _decisions(self, **stocks):
        state = load_state()
        _set_stock(state, **stocks)
        return decide(state)

    def test_malformed_drink_never_fires_drink_rules(self):
        for bad in (True, "30", 5.5, None, [30], {"n": 30}):
            with self.subTest(drink_units=bad):
                decisions = self._decisions(drink_units=bad)
                self.assertIsInstance(decisions, list)
                keys = {d.goal_key for d in decisions}
                self.assertFalse(
                    {k for k in keys if k.startswith("drink:")},
                    keys)

    def test_malformed_food_never_fires_food_rules(self):
        for bad in (True, "30", 5.5, None, [30], {"n": 30}):
            with self.subTest(food_units=bad):
                decisions = self._decisions(food_units=bad)
                self.assertIsInstance(decisions, list)
                keys = {d.goal_key for d in decisions}
                self.assertFalse(
                    {k for k in keys
                     if k.startswith(("food:", "needs:meal"))},
                    keys)

    def test_malformed_wood_stone_seeds_barrels_never_raise(self):
        for key in ("wood_units", "stone_units", "seeds_units",
                    "barrels"):
            for bad in (True, "30", 5.5, None):
                with self.subTest(**{key: bad}):
                    decisions = self._decisions(**{key: bad})
                    self.assertIsInstance(decisions, list)

    def test_malformed_sections_never_raise(self):
        state = load_state()
        state["stocks"] = "x"
        self.assertIsInstance(decide(state), list)
        # NOTE: a non-list citizens section still raises out of
        # decide() via military._require_list — that is military's
        # fail-loud contract (like suspended_job.diagnose_job's
        # documented ValueError), not a _summary read, so it is
        # out of this track's scope; the summary-level coercion
        # is covered by test_summary_malformed_stocks_are_unknown.

    def test_genuine_zero_still_fires_critical(self):
        decisions = self._decisions(drink_units=0)
        self.assertTrue(decisions)

    def test_summary_malformed_stocks_are_unknown(self):
        for bad in ("30", True, 5.5, None, [30]):
            with self.subTest(drink_units=bad):
                state = load_state()
                _set_stock(state, drink_units=bad)
                self.assertIsNone(state_summary(state)["drink"])
        state = load_state()
        _set_stock(state, drink_units=30)
        self.assertEqual(state_summary(state)["drink"], 30)
        state = load_state()
        state["stocks"] = "x"
        s = state_summary(state)
        self.assertIsNone(s["drink"])
        self.assertEqual(s["citizens"], 7)
        state = load_state()
        state["units"]["citizens"] = 5
        self.assertEqual(state_summary(state)["citizens"], 0)

    def test_distressed_malformed_counters_never_raise(self):
        self.assertEqual(
            _distressed({"citizen_list": [
                {"id": 1, "counters": {"hunger": "60000"}}]}),
            [])
        self.assertEqual(
            _distressed({"citizen_list": [
                {"id": 1, "counters": {"hunger": True}}]}),
            [])
        distressed = _distressed({"citizen_list": [
            {"id": 1, "counters": {"hunger": 60000}}]})
        self.assertEqual([d["kinds"] for d in distressed],
                         [["starving"]])
        self.assertEqual(
            _distressed({"citizen_list": [
                {"id": 1, "stress": {"category": True}}]}),
            [])
        self.assertEqual(
            _distressed({"citizen_list": [
                {"id": 1, "stress": {"category": "x"}}]}),
            [])


class StateSummaryTests(unittest.TestCase):
    def test_summary_counts(self):
        s = state_summary(load_state())
        self.assertEqual(s["citizens"], 7)
        self.assertEqual(s["drink"], 60)
        self.assertEqual(s["food"], 45)
        self.assertEqual(s["wood"], 3)
        self.assertEqual(s["stone"], 0)

    def test_summary_countless_entry_is_zero_not_none(self):
        # Table 4 row 2: a buildings summary entry without a count
        # used to put None in building_summary, and .get("Bed", 0)
        # then returned None (the default only applies to a missing
        # key) — the comparison raised TypeError and killed every
        # decision that tick. decide() must not raise.
        state = load_state()
        state["buildings"]["summary"].append({"type": "Bed"})
        s = state_summary(state)
        self.assertEqual(s["building_summary"]["Bed"], 0)
        decisions = decide(state, manager=True, sites=_sites())
        self.assertIsInstance(decisions, list)


class JournalTests(unittest.TestCase):
    def test_log_and_read_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            d = Decision(1, "needs", "brew drink now", "drink 2u",
                         "queue_job", {"building_id": 10}, "drink:brew")
            journal.log_decision(d, tick=100, year=306, ok=True,
                                 result="queued", took_ms=5, fallback_reason="decider_rule")
            rows = journal.recent_decisions()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["decision"], "brew drink now")
            self.assertEqual(rows[0]["ok"], 1)
            self.assertEqual(journal.decision_counts(), {"needs": 1})
            journal.close()

    def test_decisions_in_range(self):
        # Fortress history: the season record counts jobs/buildings
        # from the decisions in the season's tick range, oldest
        # first; decisions outside the range are excluded.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            d = Decision(1, "needs", "brew drink now", "drink 2u",
                         "queue_job", {"building_id": 10}, "drink:brew")
            journal.log_decision(d, tick=100, year=306, ok=True, fallback_reason="decider_rule")
            journal.log_decision(d, tick=200, year=306, ok=False, fallback_reason="decider_rule")
            journal.log_decision(d, tick=300, year=306, ok=True, fallback_reason="decider_rule")
            rows = journal.decisions_in_range(150, 250)
            self.assertEqual([r["tick"] for r in rows], [200])
            rows = journal.decisions_in_range(100, 300)
            self.assertEqual([r["tick"] for r in rows], [100, 200, 300])
            self.assertEqual(journal.decisions_in_range(400, 500), [])
            journal.close()

    def test_goals_crud(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            gid = journal.create_goal("drink", "drink >= 40", "brew", 6)
            self.assertEqual(len(journal.list_goals()), 1)
            self.assertTrue(journal.mark_goal_done(gid))
            self.assertEqual(journal.get_goal(gid)["done"], 1)
            self.assertTrue(journal.delete_goal(gid))
            self.assertEqual(journal.list_goals(), [])
            journal.close()


def _s3_decision_25() -> tuple[list[int], dict[str, Any], str]:
    """Live-grounded designate_gather evidence (S3, decision 25,
    verified by the coordinator ~05:40 UTC Dec 3): 104
    GatherPlants jobs spawned in box [70, 70, 108, 125, 125,
    108], with the 84-char summarized result the M2 reason
    carries. Job ids and tile positions are synthetic
    stand-ins inside the live box — the count (104), job
    type, box, and result length are the live values."""
    box = [70, 70, 108, 125, 125, 108]
    jobs = [{"id": 1000 + i, "type": "GatherPlants",
             "pos": [70 + (i % 56), 70 + (i // 56), 108]}
            for i in range(104)]
    detail = {"box": box, "kind": "shrub", "mark": True,
              "changed": 104,
              "job_evidence": {"jobs": jobs}}
    result = ("marked 104 shrub(s) in [70, 70, 108, 125, 125, 108]; "
              "104 GatherPlants job(s) spawned")
    assert len(result) == 84, len(result)
    return box, detail, result


class JournalDecisionLogTests(unittest.TestCase):
    """Decision-log step 1: log_decision stores kwargs (JSON) and
    a status, and a pre-step-1 journal.db migrates in place with
    its old rows reading as "not recorded"."""

    def _decision(self) -> Decision:
        return Decision(1, "needs", "build a still",
                        "drink 2u, no still", "build_workshop",
                        {"kind": "Still", "pos": (94, 107, 175)},
                        "drink:still")

    def _index_exists(self, journal: Journal) -> bool:
        return journal._db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' "
            "AND name = 'decisions_tick'").fetchone() is not None

    def test_log_decision_stores_kwargs_and_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            self.assertTrue(self._index_exists(journal))
            journal.log_decision(self._decision(), tick=100, year=306,
                                 ok=True, result="built", took_ms=5,
                                 status="executed", fallback_reason="decider_rule")
            rows = journal.recent_decisions()
            self.assertEqual(len(rows), 1)
            # A tuple pos round-trips as a JSON array.
            self.assertEqual(rows[0]["kwargs"],
                             {"kind": "Still", "pos": [94, 107, 175]})
            self.assertEqual(rows[0]["status"], "executed")
            rows = journal.decisions_in_range(100, 100)
            self.assertEqual(rows[0]["kwargs"],
                             {"kind": "Still", "pos": [94, 107, 175]})
            self.assertEqual(rows[0]["status"], "executed")
            journal.close()

    def test_status_derived_from_ok_when_omitted(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            d = self._decision()
            journal.log_decision(d, tick=100, year=306, ok=True, fallback_reason="decider_rule")
            journal.log_decision(d, tick=200, year=306, ok=False, fallback_reason="decider_rule")
            journal.log_decision(d, tick=300, year=306, ok=None, fallback_reason="decider_rule")
            rows = journal.decisions_in_range(100, 300)
            self.assertEqual([r["status"] for r in rows],
                             ["executed", "failed", None])
            journal.close()

    def test_eat_suspend_history_returns_only_eat_rows(self):
        # The restart rebuild reads only the eat rule's own
        # suspend/resume rows (newest first): a brew queue, a
        # model suspend and a construction suspend are other
        # rules' records and stay out.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            d = self._decision()
            journal.log_decision(d, tick=100, year=306, ok=True,
                                 fallback_reason="decider_rule")
            eat = Decision(1, "needs", "suspend PickupEquipment",
                           "hungry", "suspend_job",
                           {"job_id": 15471, "unit": 947},
                           "needs:eat-suspend:947")
            journal.log_decision(eat, tick=101, year=306, ok=True,
                                 fallback_reason="decider_rule")
            model = Decision(1, "needs", "suspend brew job",
                             "stuck", "suspend_job",
                             {"job_id": 99, "unit": 1}, "model:hold")
            journal.log_decision(model, tick=102, year=306, ok=True,
                                 fallback_reason="decider_rule")
            rows = journal.eat_suspend_history()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["action"], "suspend_job")
            self.assertEqual(rows[0]["goal_key"],
                             "needs:eat-suspend:947")
            self.assertEqual(rows[0]["kwargs"],
                             {"job_id": 15471, "unit": 947})
            journal.close()

    def test_eat_suspend_history_limit_validation(self):
        # The limit is a public read parameter (it comes from
        # Planner construction, not the HTTP query string, but
        # the same never-trust-it rule applies): a non-int or
        # below-1 limit raises ValueError, and a huge limit is
        # clamped to the read cap.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            for bad in (True, "10", 0, -1):
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError):
                        journal.eat_suspend_history(limit=bad)
            self.assertEqual(journal.eat_suspend_history(limit=5000),
                             [])
            journal.close()

    def test_unserialisable_kwargs_never_fails_the_write(self):
        # json.dumps(default=str) stringifies the value instead
        # of raising; a kwargs that cannot be serialised at all
        # stores NULL rather than killing the tick.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            d = Decision(1, "needs", "weird", "reason", "queue_job",
                         {"obj": object()}, "drink:brew")
            journal.log_decision(d, tick=100, year=306, ok=True,
                                 status="executed", fallback_reason="decider_rule")
            row = journal.recent_decisions()[0]
            self.assertIsInstance(row["kwargs"]["obj"], str)
            journal.close()

    def test_legacy_db_migrates_and_old_rows_read_not_recorded(self):
        # A journal.db written before step 1 has no kwargs /
        # status columns and no tick index. Opening it with
        # Journal adds them; the old row reads with kwargs=None
        # and status=None, and new rows record normally.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.db"
            db = sqlite3.connect(str(path))
            db.executescript(
                "CREATE TABLE decisions ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                "at REAL NOT NULL, tick INTEGER, year INTEGER,"
                "priority INTEGER NOT NULL, domain TEXT NOT NULL,"
                "decision TEXT NOT NULL, reason TEXT NOT NULL,"
                "action TEXT NOT NULL, goal_key TEXT NOT NULL,"
                "ok INTEGER, result TEXT, took_ms INTEGER);"
                "CREATE TABLE daemon_events ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                "at REAL NOT NULL, tick INTEGER, kind TEXT NOT NULL,"
                "detail TEXT);"
                "CREATE TABLE goals ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                "name TEXT NOT NULL, expression TEXT NOT NULL,"
                "task TEXT NOT NULL,"
                "priority INTEGER NOT NULL DEFAULT 5,"
                "created_at REAL NOT NULL,"
                "done INTEGER NOT NULL DEFAULT 0);")
            db.execute(
                "INSERT INTO decisions (at, tick, year, priority, "
                "domain, decision, reason, action, goal_key, ok, "
                "result, took_ms) VALUES "
                "(1000.0, 100, 306, 1, 'needs', 'brew drink now', "
                "'drink 2u', 'queue_job', 'drink:brew', 1, 'queued', 5)")
            db.commit()
            db.close()
            journal = Journal(path)
            cols = {r[1] for r in journal._db.execute(
                "PRAGMA table_info(decisions)").fetchall()}
            self.assertIn("kwargs", cols)
            self.assertIn("status", cols)
            self.assertIn("detail", cols)
            self.assertTrue(self._index_exists(journal))
            old = journal.recent_decisions()[0]
            self.assertEqual(old["decision"], "brew drink now")
            self.assertIsNone(old["kwargs"])
            self.assertIsNone(old["status"])
            self.assertIsNone(old["detail"])
            # Opening twice is a no-op (migration idempotent).
            journal.close()
            journal = Journal(path)
            journal.log_decision(self._decision(), tick=200, year=306,
                                 ok=True, status="executed", fallback_reason="decider_rule")
            rows = journal.decisions_in_range(100, 200)
            self.assertEqual([r["status"] for r in rows],
                             [None, "executed"])
            self.assertEqual(rows[1]["kwargs"],
                             {"kind": "Still", "pos": [94, 107, 175]})
            self.assertIsNone(rows[1]["detail"])
            journal.close()

    def test_log_decision_stores_detail(self):
        # M2 journal-evidence: the full designate_gather
        # evidence (S3 decision 25: 104 GatherPlants jobs)
        # persists with the row while the result stays the
        # 84-char summary — the split the M2 live proof needs.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            box, detail, result = _s3_decision_25()
            d = Decision(2, "needs", "gather plants",
                         "food 5 < 15", "designate_gather",
                         {"box": box}, "food:gather")
            journal.log_decision(d, tick=72843, year=677, ok=True,
                                 result=result, took_ms=1200,
                                 status="executed",
                                 fallback_reason="decider_rule",
                                 detail=detail)
            row = journal.recent_decisions()[0]
            self.assertEqual(len(row["result"]), 84)
            self.assertEqual(row["detail"], detail)
            evidence = row["detail"]["job_evidence"]
            self.assertEqual(len(evidence["jobs"]), 104)
            self.assertTrue(all(
                j["type"] == "GatherPlants"
                for j in evidence["jobs"]))
            self.assertEqual(row["detail"]["box"], box)
            # The filtered read API serves the same row.
            row = journal.decisions_query(domain="needs")[0]
            self.assertEqual(len(
                row["detail"]["job_evidence"]["jobs"]), 104)
            journal.close()

    def test_empty_detail_stores_null(self):
        # No detail (a deferred / blocked / log row, or an
        # action that recorded none) and an empty dict both
        # read as None — "not recorded", never {}.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            d = self._decision()
            journal.log_decision(d, tick=100, year=306, ok=True,
                                 status="executed",
                                 fallback_reason="decider_rule")
            journal.log_decision(d, tick=200, year=306, ok=True,
                                 status="executed",
                                 fallback_reason="decider_rule",
                                 detail={})
            rows = journal.decisions_in_range(100, 200)
            self.assertEqual([r["detail"] for r in rows],
                             [None, None])
            journal.close()

    def test_malformed_detail_reads_as_none(self):
        # Untrusted stored values: a detail cell holding
        # non-JSON text, or valid JSON that is not a dict, reads
        # as None — never a raise, never a guessed dict.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            d = self._decision()
            row_id = journal.log_decision(
                d, tick=100, year=306, ok=True, status="executed",
                fallback_reason="decider_rule",
                detail={"job_evidence": {}})
            journal._db.execute(
                "UPDATE decisions SET detail = 'not json' "
                "WHERE id = ?", (row_id,))
            journal._db.commit()
            self.assertIsNone(journal.recent_decisions()[0]["detail"])
            journal._db.execute(
                "UPDATE decisions SET detail = '[1, 2]' "
                "WHERE id = ?", (row_id,))
            journal._db.commit()
            self.assertIsNone(journal.recent_decisions()[0]["detail"])
            journal.close()

    def test_malformed_kwargs_reads_as_none(self):
        # Untrusted stored values: a kwargs cell holding
        # non-JSON text, or valid JSON that is not a dict, reads
        # as None — never a raise, never a guessed dict.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            d = self._decision()
            row_id = journal.log_decision(d, tick=100, year=306,
                                          ok=True, status="executed", fallback_reason="decider_rule")
            journal._db.execute(
                "UPDATE decisions SET kwargs = 'not json' WHERE id = ?",
                (row_id,))
            journal._db.commit()
            self.assertIsNone(journal.recent_decisions()[0]["kwargs"])
            journal._db.execute(
                "UPDATE decisions SET kwargs = '[1, 2]' WHERE id = ?",
                (row_id,))
            journal._db.commit()
            self.assertIsNone(journal.recent_decisions()[0]["kwargs"])
            journal.close()


class PlannerTickDecisionLogTests(unittest.TestCase):
    """Decision-log step 1: tick() journals the deferred /
    blocked / backoff branches, with the decision's kwargs and
    a status — the rows /v1/journal returns for the pending
    view. decide() is mocked so the exact Decision stream is
    controlled; act() is mocked ok."""

    def _brew(self) -> Decision:
        return Decision(priority=1, domain="needs",
                        decision="brew drink", reason="drink 2 < 20",
                        action="queue_job",
                        kwargs={"job": "brew", "building_id": 8},
                        goal_key="drink:brew")

    def _gather(self) -> Decision:
        return Decision(priority=2, domain="needs",
                        decision="gather plants",
                        reason="food 5 < 15",
                        action="queue_job",
                        kwargs={"job": "gather"},
                        goal_key="food:gather")

    def _bed(self, pos=(94, 101, 175)) -> Decision:
        return Decision(priority=4, domain="production",
                        decision="place a bed",
                        reason="11 beds for 22 citizens",
                        action="build_furniture",
                        kwargs={"kind": "Bed", "pos": list(pos)},
                        goal_key="production:bed")

    def _ok_act(self):
        result = mock.Mock()
        result.ok = True
        result.reason = "done"
        result.fix = None
        result.error_kind = None
        return result

    def _fail_act(self, reason: str):
        result = mock.Mock()
        result.ok = False
        result.reason = reason
        result.fix = None
        result.error_kind = "precondition"
        return result

    def _journal_rows(self, journal: Journal) -> list[dict]:
        return journal.recent_decisions(limit=100)

    def test_tick_journals_action_detail(self):
        # M2 journal-evidence, end to end through tick(): the
        # executed designate_gather journals its full detail
        # (S3 decision 25: all 104 GatherPlants jobs) while the
        # result stays the 84-char summary — and the history
        # line the model reads stays short, with no job dict
        # in it.
        state = load_state()
        box, detail, result = _s3_decision_25()
        gather = Decision(priority=2, domain="needs",
                          decision="gather plants",
                          reason="food 5 < 15",
                          action="designate_gather",
                          kwargs={"box": box}, goal_key="food:gather")
        act_result = ActionResult(
            ok=True, action="designate_gather", reason=result,
            detail=detail)
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=2)
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[gather]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=act_result):
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(records[0]["status"], "executed")
            rows = self._journal_rows(journal)
            self.assertEqual(len(rows), 1)
            self.assertEqual(len(rows[0]["result"]), 84)
            self.assertEqual(rows[0]["detail"], detail)
            self.assertEqual(
                len(rows[0]["detail"]["job_evidence"]["jobs"]),
                104)
            text, _ = _history(rows)
            lines = text.split("\n")
            self.assertEqual(len(lines), 2)
            self.assertLessEqual(len(lines[1]), 350)
            self.assertNotIn("'id'", lines[1])
            self.assertNotIn("'pos'", lines[1])
            journal.close()

    def test_tick_executes_action_holding_rpc_lock(self):
        # GLM Tier 1 (read safety): the planner tick executes act()
        # holding the shared RPC lock, so the poller's
        # check-then-read cannot interleave with an action's
        # unpause bursts. Probed from another thread: while act()
        # runs, a non-blocking acquire fails; after the tick it
        # succeeds (no leak). A Planner with lock=None still ticks
        # — the existing tests cover that path.
        import threading

        state = load_state()
        gather = Decision(priority=2, domain="needs",
                          decision="gather plants",
                          reason="food 5 < 15",
                          action="designate_gather",
                          kwargs={"box": [95, 96, 42, 101, 108, 42]},
                          goal_key="food:gather")
        act_result = ActionResult(
            ok=True, action="designate_gather", reason="ok")
        lock = threading.RLock()
        held_during_act = []

        def _act(*args, **kwargs):
            probe = []

            def _try():
                probe.append(not lock.acquire(blocking=False))
                if not probe[0]:
                    lock.release()

            th = threading.Thread(target=_try)
            th.start()
            th.join()
            held_during_act.append(probe[0])
            return act_result

        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=2,
                              lock=lock)
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[gather]), \
                    mock.patch("dfagent_harness.planner.act",
                               side_effect=_act):
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(records[0]["status"], "executed")
            self.assertEqual(held_during_act, [True])
            # Lock released after the tick: this thread can take it.
            self.assertTrue(lock.acquire(blocking=False))
            lock.release()
            journal.close()

    def test_tick_journals_real_gather_action_detail(self):
        # Scratch end-to-end: a real designate_gather against
        # the fake game produces the evidence (not a hand-built
        # ActionResult), and the planner tick journals that
        # result's detail whole while the history line stays
        # short. The fake fort has 2 shrubs; 3 more are planted
        # in the box so the evidence is a real multi-job list.
        state = load_state()
        game = _ActionsFakeGame()
        for (x, y) in ((96, 97), (98, 99), (100, 101)):
            game.plants.append({"pos": [x, y, 42], "kind": "shrub",
                                "des": [x, y, 42], "marked": False})
        box = (95, 96, 42, 101, 108, 42)
        result = actions.act(_run_with_fake_game(self, game),
                             "designate_gather", box=box,
                             job_timeout=5.0)
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(
            len(result.detail["job_evidence"]["jobs"]), 5)
        gather = Decision(priority=2, domain="needs",
                          decision="gather plants",
                          reason="food 5 < 15",
                          action="designate_gather",
                          kwargs={"box": list(box)},
                          goal_key="food:gather")
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=2)
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[gather]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=result):
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(records[0]["status"], "executed")
            rows = self._journal_rows(journal)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["detail"], result.detail)
            self.assertEqual(
                len(rows[0]["detail"]["job_evidence"]["jobs"]), 5)
            self.assertLess(len(rows[0]["result"]), 300)
            text, _ = _history(rows)
            lines = text.split("\n")
            self.assertEqual(len(lines), 2)
            self.assertLessEqual(len(lines[1]), 350)
            self.assertNotIn("'id'", lines[1])
            journal.close()

    def test_tick_journals_deferred_decision_with_kwargs(self):
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[self._brew(),
                                          self._gather()]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()):
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual([r["status"] for r in records],
                             ["executed", "deferred"])
            rows = self._journal_rows(journal)
            self.assertEqual(len(rows), 2)
            deferred = [r for r in rows
                        if r["status"] == "deferred"]
            self.assertEqual(len(deferred), 1)
            self.assertEqual(deferred[0]["goal_key"], "food:gather")
            self.assertEqual(deferred[0]["kwargs"],
                             {"job": "gather"})
            self.assertIsNone(deferred[0]["ok"])
            self.assertIn("cap", deferred[0]["result"])
            journal.close()

    def test_tick_journals_blocked_decision_with_reason(self):
        # Drive a real loop block (severity 2), then tick the
        # same bed decision again: the blocked branch journals
        # the decision with the loop's reason, and act() is
        # never called.
        state = load_state()
        state["buildings"]["list"].append({
            "id": 12, "type": "Bed", "type_id": 0,
            "x1": 94, "y1": 101, "x2": 94, "y2": 101, "z": 175,
            "center": [94, 101, 175], "construction_stage": 3,
            "jobs": 0, "contained_items": 0})
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            bed = self._bed()
            streams = [[bed]] * 3 + [[self._gather()]] + [[bed]] * 3
            with mock.patch("dfagent_harness.planner.decide",
                            side_effect=streams), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._fail_act(
                                   "site not free: tile 94,101 has "
                                   "stale building occupancy")):
                for _ in range(7):
                    planner.tick(state, manager=True, sites=_sites())
            key = ("build_furniture", "production:bed",
                   (94, 101, 175))
            self.assertIn(key, planner._failed)
            before = len(self._journal_rows(journal))
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[bed]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as mock_act:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(records[0]["status"], "blocked")
            self.assertEqual(mock_act.call_count, 0)
            rows = self._journal_rows(journal)
            self.assertEqual(len(rows), before + 1)
            blocked = rows[0]
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual(blocked["goal_key"], "production:bed")
            self.assertEqual(blocked["kwargs"],
                             {"kind": "Bed", "pos": [94, 101, 175]})
            self.assertIsNone(blocked["ok"])
            self.assertIn("site not free", blocked["result"])
            journal.close()

    def test_tick_journals_backoff_decision(self):
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=2)
            planner._last_failure["drink:brew"] = time.time()
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[self._brew()]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as mock_act:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(records[0]["status"], "backoff")
            self.assertEqual(mock_act.call_count, 0)
            rows = self._journal_rows(journal)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "backoff")
            self.assertEqual(rows[0]["goal_key"], "drink:brew")
            self.assertEqual(rows[0]["kwargs"],
                             {"job": "brew", "building_id": 8})
            self.assertIsNone(rows[0]["ok"])
            self.assertIn("backoff", rows[0]["result"])
            journal.close()

    def test_tick_journals_log_action_as_logged(self):
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=2)
            watch = Decision(1, "threat", "watch the eagle",
                             "hostile nearby", "log", {},
                             "threat:watch")
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[watch]), \
                    mock.patch("dfagent_harness.planner.act") as mock_act:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(records[0]["status"], "logged")
            self.assertEqual(mock_act.call_count, 0)
            rows = self._journal_rows(journal)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "logged")
            self.assertEqual(rows[0]["ok"], 1)
            self.assertEqual(rows[0]["kwargs"], {})
            journal.close()


class EvaluateGoalTests(unittest.TestCase):
    def test_comparisons(self):
        state = load_state()
        self.assertTrue(evaluate_goal("drink >= 40", state))
        self.assertFalse(evaluate_goal("drink >= 100", state))
        self.assertTrue(evaluate_goal("food < 50", state))
        self.assertTrue(evaluate_goal("population == 7", state))
        self.assertFalse(evaluate_goal("threats > 0", state))
        self.assertIsNone(evaluate_goal("drink ~= 40", state))
        self.assertIsNone(evaluate_goal("DROP TABLE goals", state))

    def test_malformed_stock_has_no_verdict(self):
        # Pre-fix: a str drink raised TypeError on the comparison,
        # and a bool drink returned a wrong verdict (True != 40).
        # An unknown level has no verdict — never a raise, never
        # a verdict on a value the collect never measured.
        for bad in ("30", True, 5.5, None):
            with self.subTest(drink_units=bad):
                state = load_state()
                _set_stock(state, drink_units=bad)
                self.assertIsNone(
                    evaluate_goal("drink >= 40", state))
                self.assertIsNone(
                    evaluate_goal("drink != 40", state))
        state = load_state()
        _set_stock(state, drink_units=30)
        self.assertFalse(evaluate_goal("drink >= 40", state))


class PlannerTickTests(unittest.TestCase):
    def test_tick_increments_ticks_by_exactly_one(self):
        # Regression guard for the duplicated tick() preamble
        # (2026-11-27, external review C2): the preamble block
        # (self.ticks += 1, _summary, records, now, blocked) was
        # pasted twice verbatim, so ticks counted double per tick
        # — every tick-based rate, backoff and log line built on it
        # was wrong by 2x.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            self.assertEqual(planner.ticks, 0)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=mock.Mock(
                                ok=True, reason="built",
                                error_kind=None)):
                planner.tick(state, manager=True, sites=_sites())
                self.assertEqual(planner.ticks, 1)
                planner.tick(state, manager=True, sites=_sites())
                self.assertEqual(planner.ticks, 2)
            journal.close()

    def test_tick_executes_top_decisions_and_backs_off(self):
        state = load_state()
        _add_food_stockpile(state)
        _set_stock(state, drink_units=2)
        # Labor counts met, so the LP-3 labor rule stays silent
        # here (its behavior is pinned in DecideLaborTests):
        # a second citizen already holds HERBALIST + PLANT.
        state["units"]["citizens"][1]["labors"].extend(
            ["HERBALIST", "PLANT"])
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            ok_result = mock.Mock()
            ok_result.ok = True
            ok_result.reason = "built"
            ok_result.error_kind = None
            fail_result = mock.Mock()
            fail_result.ok = False
            fail_result.reason = "no accessible material"
            fail_result.error_kind = "precondition"
            with mock.patch(
                    "dfagent_harness.planner.act",
                    side_effect=[fail_result, ok_result,
                                 ok_result]) as mock_act:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
                self.assertTrue(records)
                self.assertEqual(records[0]["status"], "failed")
                # Second tick: the failed goal is filtered out of the
                # decisions entirely (blocked), and the suppression it
                # caused lifts — the carpenter runs instead. (Food
                # storage is isolated out above: a food stockpile
                # already exists, so no storage step spends a slot;
                # that step is pinned in test_food_buffer_rot.py.)
                records2 = planner.tick(state, manager=True,
                                        sites=_sites())
                self.assertFalse(any(
                    r["goal_key"] == "drink:still" for r in records2))
                self.assertEqual(mock_act.call_count, 2)
                self.assertEqual(
                    mock_act.call_args[0][1], "build_workshop")
            journal.close()

    def test_tick_transport_failure_does_not_back_off(self):
        # Table 4 row 9: a transport failure (unknown outcome)
        # does not count as a goal failure — the next tick
        # re-reads and retries. A precondition failure does back
        # off (see test_tick_executes_top_decisions_and_backs_off).
        state = load_state()
        _set_stock(state, drink_units=2)
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            fail_result = mock.Mock()
            fail_result.ok = False
            fail_result.reason = "read refused"
            fail_result.error_kind = "transport"
            ok_result = mock.Mock()
            ok_result.ok = True
            ok_result.reason = "built"
            ok_result.error_kind = None
            # Throughput step B: 3 act calls per tick now, not 2
            # — the still (other budget) + the stockpile (other
            # budget, after the failed still frees it) + the labor
            # toggle (survival budget), so 6 results for 2 ticks.
            with mock.patch(
                    "dfagent_harness.planner.act",
                    side_effect=[fail_result, ok_result,
                                 ok_result, ok_result,
                                 ok_result, ok_result]):
                records = planner.tick(state, manager=True,
                                       sites=_sites())
                self.assertTrue(records)
                self.assertEqual(records[0]["status"], "failed")
                # Second tick: the transport-failed goal is NOT
                # blocked — the still decision runs again.
                records2 = planner.tick(state, manager=True,
                                        sites=_sites())
                self.assertTrue(any(
                    r["goal_key"] == "drink:still" for r in records2))
            journal.close()

    def test_tick_logs_log_actions_without_calling_act(self):
        state = load_state()
        _add_food_stockpile(state)
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        _add_hostile(state, [pos[0] + 12, pos[1], pos[2]])
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              max_actions_per_tick=1)
            with mock.patch(
                    "dfagent_harness.planner.act") as mock_act:
                mock_act.return_value.ok = True
                mock_act.return_value.reason = "built"
                mock_act.return_value.error_kind = None
                records = planner.tick(state, manager=True,
                                       sites=_sites())
                watch = [r for r in records
                         if r["goal_key"] == "threat:watch"]
                self.assertEqual(len(watch), 1)
                self.assertEqual(watch[0]["status"], "logged")
                # The one executed action is the carpenter build, not
                # the watch — log actions never reach act().
                self.assertEqual(mock_act.call_count, 1)
                self.assertEqual(
                    mock_act.call_args[0][1], "build_workshop")
            journal.close()


class PlannerLoopDetectorTests(unittest.TestCase):
    """R2-1 wiring: Planner.tick feeds the loop detector once per
    executed action and acts on its verdicts (journal + backoff).
    decide() is mocked so the exact Decision stream is controlled;
    act() is mocked ok so a repeated decision is a planning loop,
    not an action failure."""

    def _brew(self) -> Decision:
        return Decision(priority=1, domain="needs",
                        decision="brew drink", reason="drink 2 < 20",
                        action="queue_job",
                        kwargs={"job": "brew", "building_id": 8},
                        goal_key="drink:brew")

    def _gather(self) -> Decision:
        return Decision(priority=2, domain="needs",
                        decision="gather plants",
                        reason="food 5 < 15",
                        action="queue_job",
                        kwargs={"job": "gather"},
                        goal_key="food:gather")

    def _ok_act(self):
        result = mock.Mock()
        result.ok = True
        result.reason = "done"
        result.fix = None
        result.error_kind = None
        return result

    def _loop_events(self, journal: Journal) -> list[dict]:
        return [e for e in journal.recent_events()
                if e["kind"] == "loop_detected"]

    def test_repeat_three_ticks_logs_loop_detected(self):
        # decide() returns two identical brew decisions per tick;
        # max_actions_per_tick=1 defers the second, so the detector
        # sees exactly one brew per tick. The loop must fire on
        # tick 3 (not tick 2 — deferred decisions are not fed).
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            brew = self._brew()
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[brew, brew]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()):
                planner.tick(state, manager=True, sites=_sites())
                planner.tick(state, manager=True, sites=_sites())
                self.assertEqual(self._loop_events(journal), [])
                planner.tick(state, manager=True, sites=_sites())
            events = self._loop_events(journal)
            self.assertEqual(len(events), 1)
            self.assertIn("repeat", events[0]["detail"])
            self.assertIn("drink:brew", events[0]["detail"])
            self.assertIn("severity=1", events[0]["detail"])
            # The tick still completes; a loop never ends the run.
            self.assertEqual(planner.ticks, 3)
            journal.close()

    def test_recurrence_escalates_to_backoff(self):
        # 3 brews (severity 1 logged), one different action to
        # close the episode, 3 brews again: the second detection
        # is severity 2, logs again, and puts the goal in backoff.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            brew = self._brew()
            gather = self._gather()
            streams = [[brew, brew]] * 3 + [[gather]] + [[brew, brew]] * 3
            with mock.patch("dfagent_harness.planner.decide",
                            side_effect=streams), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()):
                for _ in range(7):
                    planner.tick(state, manager=True, sites=_sites())
            events = self._loop_events(journal)
            self.assertEqual(len(events), 2)
            self.assertIn("severity=1", events[1]["detail"])
            self.assertIn("severity=2", events[0]["detail"])
            self.assertIn("drink:brew",
                          planner._last_failure)
            # Next tick the brewed goal is skipped as backoff, not
            # executed (and not fed to the detector again).
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[brew, brew]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as mock_act:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(
                [r["status"] for r in records
                 if r["goal_key"] == "drink:brew"],
                ["backoff", "backoff"])
            self.assertEqual(mock_act.call_count, 0)
            journal.close()

    def test_unbroken_repeat_escalates_to_backoff(self):
        # Audit finding #5: 6 identical brews in a row, no other
        # action in between — the episode never closes, so the old
        # code stayed severity 1 forever and never blocked the
        # goal. Now the 4th verdict (streak 6) is severity 2 and
        # puts drink:brew in backoff; the next tick's brews are
        # refused as backoff, not executed.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            brew = self._brew()
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[brew]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()):
                for _ in range(6):
                    planner.tick(state, manager=True, sites=_sites())
            events = self._loop_events(journal)
            self.assertEqual(len(events), 2)
            self.assertIn("severity=1", events[1]["detail"])
            self.assertIn("severity=2", events[0]["detail"])
            self.assertIn("count=6", events[0]["detail"])
            self.assertIn("without a break", events[0]["detail"])
            self.assertIn("drink:brew", planner._last_failure)
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[brew, brew]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as mock_act:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(
                [r["status"] for r in records
                 if r["goal_key"] == "drink:brew"],
                ["backoff", "backoff"])
            self.assertEqual(mock_act.call_count, 0)
            journal.close()

    def test_short_streak_stays_severity_one_unblocked(self):
        # The legitimate side: 3 identical brews is a retry chain
        # being worked through — severity 1, and the goal is NOT
        # put in backoff: the next tick's brew still executes.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            brew = self._brew()
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[brew]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as mock_act:
                for _ in range(3):
                    planner.tick(state, manager=True, sites=_sites())
                events = self._loop_events(journal)
                self.assertEqual(len(events), 1)
                self.assertIn("severity=1", events[0]["detail"])
                self.assertNotIn("drink:brew",
                                 planner._last_failure)
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(
                [r["status"] for r in records
                 if r["goal_key"] == "drink:brew"],
                ["executed"])
            self.assertEqual(mock_act.call_count, 4)
            journal.close()

    def test_recurrence_after_within_episode_block_logs_again(self):
        # The _loop_logged dedup is "once per episode": after a
        # within-episode block (severity 2 at streak 6) the next
        # episode's own severity-2 verdict must log and block
        # again, not be suppressed by the earlier block's level.
        # backoff_s=0.0 so the loop can re-form in the test (live
        # the 180s backoff gates the re-fire rate).
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            brew = self._brew()
            gather = self._gather()
            streams = [[brew]] * 6 + [[gather]] + [[brew]] * 3
            with mock.patch("dfagent_harness.planner.decide",
                            side_effect=streams), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()):
                for _ in range(10):
                    planner.tick(state, manager=True, sites=_sites())
            events = self._loop_events(journal)
            self.assertEqual(len(events), 3)
            self.assertIn("severity=1", events[2]["detail"])
            self.assertIn("severity=2", events[1]["detail"])
            self.assertIn("severity=2", events[0]["detail"])
            journal.close()

    def test_clean_run_no_false_positive(self):
        # Ordinary production with gaps and varied actions: no
        # 3-consecutive repeat, no cycle, no recurring failure.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            brew = self._brew()
            gather = self._gather()
            cook = Decision(priority=2, domain="needs",
                            decision="cook meal", reason="food 5 < 15",
                            action="queue_job",
                            kwargs={"job": "cook"},
                            goal_key="food:cook")
            streams = [[brew], [gather], [brew], [cook]]
            with mock.patch("dfagent_harness.planner.decide",
                            side_effect=streams), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()):
                for _ in range(4):
                    planner.tick(state, manager=True, sites=_sites())
            self.assertEqual(self._loop_events(journal), [])
            journal.close()

    def test_ui_action_also_feeds_detector(self):
        # A ui: action repeated 3 ticks is a loop too.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            seen_displays = []

            def fake_appoint(c, p, u, display=None):
                seen_displays.append(display)
                return {"ok": True, "reason": "appointed"}

            planner = Planner(
                client=object(), journal=journal, backoff_s=60.0,
                max_actions_per_tick=1, display=":99",
                ui_appoint=fake_appoint)
            noble = Decision(priority=1, domain="nobles",
                             decision="appoint mayor",
                             reason="no mayor", action="ui:appoint_noble",
                             kwargs={"position": "mayor", "unit_id": 7},
                             goal_key="nobles:mayor")
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[noble]):
                for _ in range(3):
                    planner.tick(state, manager=True, sites=_sites())
            events = self._loop_events(journal)
            self.assertEqual(len(events), 1)
            self.assertIn("ui:appoint_noble", events[0]["detail"])
            # The UI handler saw the daemon's own display every time.
            self.assertTrue(seen_displays)
            self.assertTrue(all(d == ":99" for d in seen_displays))
            journal.close()

    def test_ui_action_without_display_raises(self):
        # A Planner built without a display fails loud on a ui:
        # action instead of defaulting to :99 — the fake handler
        # is never called.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            called = []

            def fake_appoint(c, p, u, display=None):
                called.append(display)
                return {"ok": True, "reason": "appointed"}

            planner = Planner(
                client=object(), journal=journal, backoff_s=60.0,
                max_actions_per_tick=1, ui_appoint=fake_appoint)
            noble = Decision(priority=1, domain="nobles",
                             decision="appoint mayor",
                             reason="no mayor", action="ui:appoint_noble",
                             kwargs={"position": "mayor", "unit_id": 7},
                             goal_key="nobles:mayor")
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[noble]):
                with self.assertRaisesRegex(ValueError, "no display"):
                    planner.tick(state, manager=True, sites=_sites())
            self.assertEqual(called, [])
            journal.close()

    def test_ui_action_receives_configured_display(self):
        # A daemon configured for :97 never emits :99 in a UI call.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            seen_displays = []

            def fake_appoint(c, p, u, display=None):
                seen_displays.append(display)
                return {"ok": True, "reason": "appointed"}

            planner = Planner(
                client=object(), journal=journal, backoff_s=60.0,
                max_actions_per_tick=1, display=":97",
                ui_appoint=fake_appoint)
            noble = Decision(priority=1, domain="nobles",
                             decision="appoint mayor",
                             reason="no mayor", action="ui:appoint_noble",
                             kwargs={"position": "mayor", "unit_id": 7},
                             goal_key="nobles:mayor")
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[noble]):
                planner.tick(state, manager=True, sites=_sites())
            self.assertEqual(seen_displays, [":97"])
            journal.close()

    # Live 767/772 shapes (S2 journal.db): the audit finding #4
    # replay. Both decisions are build_workshop Mason at
    # [111, 91, 65], goal build_workshop:fdbb3f8a, failed with the
    # identical no-stone result — only the rationale prose differs.
    # backoff_s=0.0 (see PlannerLoopInterventionTests: a nonzero
    # backoff would keep the next ticks from executing, so the
    # detector would never see the 3 failures). Stone is set to 1
    # so the prerequisite chain lets the build reach act() — with
    # stone known 0 the chain holds it and the detector never sees
    # it; the act() failure below is still the live 767/772 text.

    def _mason(self, reason):
        return Decision(priority=1, domain="production",
                        decision="build mason workshop", reason=reason,
                        action="build_workshop",
                        kwargs={"kind": "Mason", "pos": [111, 91, 65]},
                        goal_key="build_workshop:fdbb3f8a")

    def _still(self):
        return Decision(priority=2, domain="needs",
                        decision="build still", reason="no still",
                        action="build_workshop",
                        kwargs={"kind": "Still", "pos": [90, 90, 42]},
                        goal_key="drink:still")

    def _fail_act(self, reason):
        result = mock.Mock()
        result.ok = False
        result.reason = reason
        result.fix = None
        result.error_kind = "precondition"
        return result

    def test_live_767_772_shapes_fire_recurring(self):
        # Fail, gather, fail, build, fail: the backoff shape, so
        # the verdict must be recurring (not repeat), at 3
        # failures — where the live detector stayed silent (zero
        # loop_detected rows in tick 144054-163684).
        state = load_state()
        _set_stock(state, stone_units=1)
        mason_767 = self._mason(
            "No mason's workshop exists; one is needed to make and "
            "engrave the memorial slab for the ghost.")
        mason_772 = self._mason(
            "Build a mason's workshop at a verified free site to "
            "make and engrave the memorial slab for the ghost "
            "Kivish Al\u00e5thudiz.")
        fail = ("no accessible material for a mason workshop "
                "(needs 1 stone (boulder)) \u2014 dig stone first "
                "(designate_dig \u2014 needs a dwarf with the MINER "
                "labor and a pick) Fix: chop a tree (action chop) "
                "for wood, or dig for stone. Wood: 515.")
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            streams = [[mason_767], [self._gather()], [mason_772],
                       [self._still()], [mason_767]]

            def fake_act(client, action, **kw):
                if (action == "build_workshop"
                        and kw.get("kind") == "Mason"):
                    return self._fail_act(fail)
                return self._ok_act()

            with mock.patch("dfagent_harness.planner.decide",
                            side_effect=streams), \
                    mock.patch("dfagent_harness.planner.act",
                               side_effect=fake_act):
                planner.tick(state, manager=True, sites=_sites())
                planner.tick(state, manager=True, sites=_sites())
                self.assertEqual(self._loop_events(journal), [])
                planner.tick(state, manager=True, sites=_sites())
                planner.tick(state, manager=True, sites=_sites())
                planner.tick(state, manager=True, sites=_sites())
            self.assertEqual(planner.actions_failed, 3)
            events = self._loop_events(journal)
            self.assertEqual(len(events), 1)
            self.assertIn("recurring", events[0]["detail"])
            self.assertIn("build_workshop:fdbb3f8a",
                          events[0]["detail"])
            self.assertIn("count=3", events[0]["detail"])
            self.assertIn("severity=1", events[0]["detail"])
            journal.close()

    def test_same_action_different_failure_reasons_do_not_fire(self):
        # The sharpest negative: the SAME rationale prose on all
        # three failures, but two genuinely different failure
        # causes (mason no-stone vs mason site-not-free). The old
        # keying (rationale) would have fired here; the new keying
        # (failure cause) must stay silent.
        state = load_state()
        _set_stock(state, stone_units=1)
        mason = self._mason(
            "No mason's workshop exists; one is needed to make and "
            "engrave the memorial slab for the ghost.")
        no_stone = ("no accessible material for a mason workshop "
                    "(needs 1 stone (boulder)) \u2014 dig stone "
                    "first (designate_dig \u2014 needs a dwarf with "
                    "the MINER labor and a pick) Fix: chop a tree "
                    "(action chop) for wood, or dig for stone. "
                    "Wood: 515.")
        wall = ("site not free: tile 95,95 is WALL; tile 95,96 is "
                "WALL; tile 95,97 is WALL; tile 96,95 is WALL; "
                "tile 96,96 is WALL; tile 96,97 is WALL; tile "
                "97,95 is WALL; tile 97,96 is WALL; tile 97,97 is "
                "WALL. Fix: pick a different free 3x3 site on open "
                "ground. No verified alternative site on hand "
                "(reachability cannot be checked without a "
                "from-point) \u2014 query "
                "/v1/sites?kind=workshop&w=3&h=3 for verified "
                "sites.")
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            failures = iter([no_stone, wall, no_stone])
            streams = [[mason], [self._gather()], [mason],
                       [self._still()], [mason]]

            def fake_act(client, action, **kw):
                if (action == "build_workshop"
                        and kw.get("kind") == "Mason"):
                    return self._fail_act(next(failures))
                return self._ok_act()

            with mock.patch("dfagent_harness.planner.decide",
                            side_effect=streams), \
                    mock.patch("dfagent_harness.planner.act",
                               side_effect=fake_act):
                for _ in range(5):
                    planner.tick(state, manager=True, sites=_sites())
            self.assertEqual(planner.actions_failed, 3)
            self.assertEqual(self._loop_events(journal), [])
            journal.close()

    def test_failure_without_a_cause_falls_back_to_rationale(self):
        # A failure carrying no cause must not key on "" (which
        # would collapse every unknown-cause failure into one
        # loop): it falls back to the rationale, so three identical
        # rationale failures still fire.
        state = load_state()
        _set_stock(state, stone_units=1)
        mason = self._mason(
            "No mason's workshop exists; one is needed to make and "
            "engrave the memorial slab for the ghost.")
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            streams = [[mason], [self._gather()], [mason],
                       [self._still()], [mason]]

            def fake_act(client, action, **kw):
                if (action == "build_workshop"
                        and kw.get("kind") == "Mason"):
                    return self._fail_act("")
                return self._ok_act()

            with mock.patch("dfagent_harness.planner.decide",
                            side_effect=streams), \
                    mock.patch("dfagent_harness.planner.act",
                               side_effect=fake_act):
                for _ in range(5):
                    planner.tick(state, manager=True, sites=_sites())
            self.assertEqual(planner.actions_failed, 3)
            events = self._loop_events(journal)
            self.assertEqual(len(events), 1)
            self.assertIn("recurring", events[0]["detail"])
            journal.close()


class PlannerCraftFutilityTests(unittest.TestCase):
    """Audit #12: the needs:craft queue backs off after N crafts
    that complete while the neediest dwarf's focus keeps falling.

    Live grounding (S2 journal/world copies, 2026-12-05): MakeCrafts
    236 completed / 5 cancelled / 4 vanished of 244 queued — the
    jobs did NOT vanish — while Udib's CraftObject focus fell
    -69585 -> -130735 and Cog (focus ~+350) made every craft.
    The futility signal is the need, not the job.
    """

    def _citizens(self, needy_focus, needy_id=1, holder_focus=-1000,
                  needy_labors=("BREWER",), needy_mood=None,
                  needy_mood_name=None):
        needy = {"id": needy_id, "name": "Udib Kinrigòth",
                 "profession": "Manager",
                 "labors": list(needy_labors),
                 "needs": [{"need": "CraftObject", "level": 5,
                            "focus": needy_focus}]}
        if needy_mood is not None:
            needy["mood"] = needy_mood
        if needy_mood_name is not None:
            needy["mood_name"] = needy_mood_name
        holder = {"id": 2, "name": "Cog Melbilatöl",
                  "profession": "Woodcrafter",
                  "labors": ["STONE_CRAFT"],
                  "needs": [{"need": "CraftObject", "level": 5,
                             "focus": holder_focus}]}
        return [needy, holder]

    def _queue(self):
        return Decision(priority=4, domain="needs",
                        decision="make a wood craft (craft relief)",
                        reason="a citizen's CraftObject need is "
                               "deeply unmet (focus -80000); "
                               "craftsdwarf's #19 idle, no craft "
                               "queued \u2014 wood 85u on hand",
                        action="queue_job",
                        kwargs={"building_id": 19,
                                "job": "make_craft", "count": 1},
                        goal_key="needs:craft")

    def _ok_act(self):
        result = mock.Mock()
        result.ok = True
        result.reason = "queued make_craft x1 on building #19"
        result.fix = None
        result.error_kind = None
        return result

    def _blocked_events(self, journal: Journal) -> list[dict]:
        return [e for e in journal.recent_events()
                if e["kind"] == "loop_blocked"]

    def _run_ticks(self, planner, journal, state, focuses,
                  needy_ids=None, needy_mood=None,
                  needy_mood_name=None):
        queue = self._queue()
        records = []
        with mock.patch("dfagent_harness.planner.decide",
                        return_value=[queue]), \
                mock.patch("dfagent_harness.planner.act",
                           return_value=self._ok_act()) as mock_act:
            for i, focus in enumerate(focuses):
                needy_id = (needy_ids[i] if needy_ids is not None
                            else 1)
                state["units"]["citizens"] = self._citizens(
                    focus, needy_id=needy_id, needy_mood=needy_mood,
                    needy_mood_name=needy_mood_name)
                state["status"]["year_tick"] = 100000 + 3000 * i
                records.append(planner.tick(
                    state, manager=True, sites=_sites()))
        return records, mock_act

    def test_backs_off_after_three_futile_queues(self):
        # Four executed queues, focus falling each time: the 4th
        # engages the block (count 3); the 5th tick's queue is
        # dropped as "blocked", never executed.
        state = load_state()
        _set_stock(state, stone_units=0, wood_units=85)
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            records, mock_act = self._run_ticks(
                planner, journal, state,
                [-80000, -80200, -80400, -80600, -80800])
            self.assertEqual(
                [r["status"] for r in records[0]], ["executed"])
            self.assertEqual(
                [r["status"] for r in records[3]], ["executed"])
            self.assertEqual(planner._craft_futile["count"], 3)
            blocked = self._blocked_events(journal)
            self.assertEqual(len(blocked), 1)
            self.assertIn("craft relief is futile",
                          blocked[0]["detail"])
            self.assertIn("Udib Kinrigòth", blocked[0]["detail"])
            # The reason format is the contract _cause_still_holds
            # parses: the engagement focus rides in it, and the
            # labor it names is the matched one for the queued
            # material (wood -> WOOD_CRAFT, not STONE_CRAFT).
            self.assertIn("fell from -80400 to -80600",
                          blocked[0]["detail"])
            self.assertIn("Enable WOOD_CRAFT on Udib Kinrigòth",
                          blocked[0]["detail"])
            warnings = planner.loop_warnings()
            self.assertEqual(len(warnings), 1)
            self.assertEqual(warnings[0]["goal_key"], "needs:craft")
            self.assertIn("craft relief is futile",
                          warnings[0]["reason"])
            goals = planner.blocked_goals()
            self.assertEqual(len(goals), 1)
            self.assertEqual(goals[0]["goal_key"], "needs:craft")
            self.assertIn("craft relief is futile",
                          goals[0]["reason"])
            self.assertEqual(
                [r["status"] for r in records[4]], ["blocked"])
            # The returned blocked record carries no result; the
            # journal row does — the blocker is what the model
            # reads back.
            rows = journal.recent_decisions(limit=100)
            blocked_rows = [r for r in rows
                            if r["status"] == "blocked"]
            self.assertEqual(len(blocked_rows), 1)
            self.assertIn("craft relief is futile",
                          blocked_rows[0]["result"])
            self.assertEqual(mock_act.call_count, 4)
            journal.close()

    def test_block_holds_until_named_labor_gained(self):
        # Scratch run 1 (2026-12-05): the block engaged, then
        # cleared the instant it engaged — the cause check looked
        # for STONE_CRAFT, which the needy dwarf already held,
        # while the queue was wood. The reason now names the
        # matched labor (WOOD_CRAFT): the block holds while he
        # lacks it, and clears the tick he gains it — one re-test
        # queue, which re-engages when still futile (he already
        # holds the matched labor then, so the second block can
        # only clear on the need lifting).
        state = load_state()
        _set_stock(state, stone_units=0, wood_units=85)
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            records, mock_act = self._run_ticks(
                planner, journal, state,
                [-80000, -80200, -80400, -80600, -80800])
            self.assertEqual(
                [r["status"] for r in records[4]], ["blocked"])
            self.assertEqual(mock_act.call_count, 4)
            # 6th tick, neediest gains WOOD_CRAFT: the block
            # clears and the queue executes once (re-test).
            queue = self._queue()
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[queue]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as act2:
                state["units"]["citizens"] = self._citizens(
                    -81000, needy_labors=("BREWER", "WOOD_CRAFT"))
                state["status"]["year_tick"] = 100000 + 3000 * 5
                rec6 = planner.tick(
                    state, manager=True, sites=_sites())
            self.assertEqual(
                [r["status"] for r in rec6], ["executed"])
            self.assertEqual(act2.call_count, 1)
            # Still futile (focus still falling): the re-test
            # re-engages — and the second block names no labor to
            # enable, because he already holds the matched one.
            blocked = self._blocked_events(journal)
            self.assertEqual(len(blocked), 2)
            # recent_events() is newest-first: [0] is the
            # re-engagement (tick 6), [1] the original (tick 4).
            self.assertIn("already holds WOOD_CRAFT",
                          blocked[0]["detail"])
            self.assertIn("Enable WOOD_CRAFT on Udib Kinrigòth",
                          blocked[1]["detail"])
            unblocked = [e for e in journal.recent_events()
                         if e["kind"] == "loop_unblocked"]
            self.assertEqual(len(unblocked), 1)
            journal.close()

    def test_focus_improvement_resets_the_count(self):
        # The needy dwarf crafts on the 2nd queue (focus jumps):
        # the count restarts, and four queues never engage.
        state = load_state()
        _set_stock(state, stone_units=0, wood_units=85)
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            records, mock_act = self._run_ticks(
                planner, journal, state,
                [-80000, -79000, -79200, -79400])
            self.assertEqual(
                [r["status"] for rec in records for r in rec],
                ["executed"] * 4)
            self.assertEqual(self._blocked_events(journal), [])
            self.assertEqual(planner._craft_futile["count"], 2)
            self.assertEqual(mock_act.call_count, 4)
            journal.close()

    def test_neediest_change_resets_the_count(self):
        # Udib's need lifts after 2 queues and Athel (id 3) is
        # neediest instead: a new dwarf, a new evaluation.
        state = load_state()
        _set_stock(state, stone_units=0, wood_units=85)
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            records, mock_act = self._run_ticks(
                planner, journal, state,
                [-80000, -80200, -90000, -90200],
                needy_ids=[1, 1, 3, 3])
            self.assertEqual(
                [r["status"] for rec in records for r in rec],
                ["executed"] * 4)
            self.assertEqual(self._blocked_events(journal), [])
            self.assertEqual(mock_act.call_count, 4)
            journal.close()

    def test_malformed_citizens_never_raise_or_block(self):
        # A corrupt collect must not kill the tick or wedge the
        # counter: no needs, non-int focus, citizens not a list.
        state = load_state()
        _set_stock(state, stone_units=0, wood_units=85)
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            queue = self._queue()
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[queue]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()):
                for citizens in (None, "nope",
                                 [{"needs": "not a list"}],
                                 [{"needs": [{"need": "CraftObject",
                                              "focus": "low"}]}]):
                    state["units"]["citizens"] = citizens
                    records = planner.tick(
                        state, manager=True, sites=_sites())
                    if isinstance(citizens, list):
                        self.assertEqual(records[0]["status"],
                                         "executed")
                    else:
                        # Collect-blindness gate: a collect
                        # whose citizens is not a list is blind
                        # on units — the non-survival craft
                        # queue is held blocked, never executed
                        # (and still never raises/wedges).
                        self.assertEqual(records[0]["status"],
                                         "blocked")
            self.assertEqual(self._blocked_events(journal), [])
            journal.close()

    def test_failed_queue_does_not_count(self):
        # A queue that fails at the precondition queued no craft:
        # four failed queues must not engage the backoff.
        state = load_state()
        _set_stock(state, stone_units=0, wood_units=85)
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            queue = self._queue()
            failed = mock.Mock()
            failed.ok = False
            failed.reason = "cannot queue make_craft: shortage"
            failed.fix = None
            failed.error_kind = "precondition"
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[queue]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=failed):
                for i in range(4):
                    state["units"]["citizens"] = self._citizens(
                        -80000 - 200 * i)
                    state["status"]["year_tick"] = 100000 + 3000 * i
                    records = planner.tick(
                        state, manager=True, sites=_sites())
                    self.assertEqual(records[0]["status"], "failed")
            self.assertEqual(self._blocked_events(journal), [])
            journal.close()

    def _futility_record(self):
        return {"reason": (
            "craft relief is futile: 3 crafts queued while Udib "
            "Kinrigòth's CraftObject focus fell from -80000 to "
            "-80600 — the crafts are made by another dwarf, not "
            "the needy one, so the need never lifts. Enable "
            "WOOD_CRAFT on Udib Kinrigòth and let him make the "
            "next craft instead of re-queueing."),
            "tick": 100000, "site": ()}

    def _futility_state(self, citizens):
        return {"units": {"citizens": citizens}, "status": {},
                "stocks": {}, "buildings": {}, "jobs": {},
                "items": {}}

    def test_cause_clears_when_need_lifts(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal)
            citizens = self._citizens(-100)
            self.assertFalse(planner._cause_still_holds(
                self._futility_record(),
                self._futility_state(citizens), None,
                action="queue_job"))
            journal.close()

    def test_cause_clears_when_neediest_gains_labor(self):
        # The toggle fix changed his eligibility: re-test the
        # queue instead of holding the block.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal)
            needy = {"id": 1, "name": "Udib Kinrigòth",
                     "profession": "Manager",
                     "labors": ["BREWER", "WOOD_CRAFT"],
                     "needs": [{"need": "CraftObject", "level": 5,
                                "focus": -81000}]}
            citizens = [needy, self._citizens(-90000)[1]]
            self.assertFalse(planner._cause_still_holds(
                self._futility_record(),
                self._futility_state(citizens), None,
                action="queue_job"))
            journal.close()

    def test_cause_clears_when_focus_improves(self):
        # A craft by another route relieved the need: worst focus
        # above the engagement focus (-80600) clears.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal)
            citizens = self._citizens(-80500)
            self.assertFalse(planner._cause_still_holds(
                self._futility_record(),
                self._futility_state(citizens), None,
                action="queue_job"))
            journal.close()

    def test_cause_holds_while_still_futile(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal)
            citizens = self._citizens(-80700)
            self.assertTrue(planner._cause_still_holds(
                self._futility_record(),
                self._futility_state(citizens), None,
                action="queue_job"))
            journal.close()

    def test_cause_holds_when_neediest_holds_only_stone_craft(self):
        # Scratch run 1 (2026-12-05): the block cleared the
        # instant it engaged — the cause check looked for
        # STONE_CRAFT, which the needy dwarf already held, while
        # the queue was wood. Holding the other craft labor must
        # not clear a block whose reason names WOOD_CRAFT.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal)
            needy = {"id": 1, "name": "Udib Kinrigòth",
                     "profession": "Manager",
                     "labors": ["BREWER", "STONE_CRAFT"],
                     "needs": [{"need": "CraftObject", "level": 5,
                              "focus": -80700}]}
            citizens = [needy, self._citizens(-80700)[1]]
            self.assertTrue(planner._cause_still_holds(
                self._futility_record(),
                self._futility_state(citizens), None,
                action="queue_job"))
            journal.close()

    def test_cause_fails_closed_on_malformed_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal)
            for citizens in (None, "nope", [], [{"needs": []}]):
                self.assertTrue(planner._cause_still_holds(
                    self._futility_record(),
                    self._futility_state(citizens), None,
                    action="queue_job"))
            # Unparseable reason (marker, no focus pair): hold.
            record = {"reason": "craft relief is futile",
                      "tick": 1, "site": ()}
            self.assertTrue(planner._cause_still_holds(
                record,
                self._futility_state(self._citizens(-80700)), None,
                action="queue_job"))
            journal.close()

    def test_insane_neediest_falling_focus_never_counts_futile(self):
        # Live S2 2026-12-05: Udib Melancholy held the deepest
        # CraftObject focus while it fell -69585 -> -130735.
        # His falling focus is not evidence the crafts go to
        # the wrong dwarf — he cannot craft at all — so five
        # executed queues must never engage the block.
        state = load_state()
        _set_stock(state, stone_units=0, wood_units=85)
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            records, mock_act = self._run_ticks(
                planner, journal, state,
                [-80000, -80200, -80400, -80600, -80800],
                needy_mood=5, needy_mood_name="Melancholy")
            self.assertEqual(
                [r["status"] for rec in records for r in rec],
                ["executed"] * 5)
            self.assertEqual(planner._craft_futile["count"], 0)
            self.assertEqual(self._blocked_events(journal), [])
            self.assertEqual(mock_act.call_count, 5)
            journal.close()

    def _citizens_with_insane(self, x_focus,
                              x_labors=("BREWER",)):
        # Live shape: Udib insane and neediest overall, Athel
        # the neediest dwarf who can hold a labor, Cog the
        # incumbent holder (his focus already met).
        udib = {"id": 13521, "name": "Udib Kinrigòth",
                "profession": "Herbalist", "mood": 5,
                "mood_name": "Melancholy",
                "labors": ["BREWER", "HERBALIST"],
                "needs": [{"need": "CraftObject", "level": 5,
                           "focus": -90000}]}
        x = {"id": 3, "name": "Athel Rimtar",
             "profession": "Woodcrafter",
             "labors": list(x_labors),
             "needs": [{"need": "CraftObject", "level": 5,
                        "focus": x_focus}]}
        cog = {"id": 2, "name": "Cog Melbilatöl",
               "profession": "Woodcrafter",
               "labors": ["STONE_CRAFT", "WOOD_CRAFT"],
               "needs": [{"need": "CraftObject", "level": 5,
                          "focus": -1000}]}
        return [udib, x, cog]

    def test_block_engages_on_relievable_worst(self):
        # The futility signal keys on the neediest dwarf who
        # can be relieved, not on the insane neediest overall:
        # four queues while Athel's focus falls engage the
        # block naming ATHEL (not Udib), and the block clears
        # the tick Athel gains WOOD_CRAFT — the toggle fix
        # path — even though Udib is still neediest overall.
        state = load_state()
        _set_stock(state, stone_units=0, wood_units=85)
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            queue = self._queue()
            records = []
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[queue]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as mock_act:
                for i, focus in enumerate(
                        [-80000, -80200, -80400, -80600, -80800]):
                    state["units"]["citizens"] = (
                        self._citizens_with_insane(focus))
                    state["status"]["year_tick"] = 100000 + 3000 * i
                    records.append(planner.tick(
                        state, manager=True, sites=_sites()))
                self.assertEqual(
                    [r["status"] for r in records[4]], ["blocked"])
                self.assertEqual(mock_act.call_count, 4)
                blocked = self._blocked_events(journal)
                self.assertEqual(len(blocked), 1)
                self.assertIn("Enable WOOD_CRAFT on Athel Rimtar",
                              blocked[0]["detail"])
                self.assertIn("fell from -80400 to -80600",
                              blocked[0]["detail"])
                self.assertNotIn("Udib", blocked[0]["detail"])
                # 6th tick, Athel gains WOOD_CRAFT: the block
                # clears and the queue executes once (re-test).
                with mock.patch(
                        "dfagent_harness.planner.decide",
                        return_value=[queue]), \
                        mock.patch(
                            "dfagent_harness.planner.act",
                            return_value=self._ok_act()) as act2:
                    state["units"]["citizens"] = (
                        self._citizens_with_insane(
                            -81000, ("BREWER", "WOOD_CRAFT")))
                    state["status"]["year_tick"] = 100000 + 3000 * 5
                    rec6 = planner.tick(
                        state, manager=True, sites=_sites())
                self.assertEqual(
                    [r["status"] for r in rec6], ["executed"])
                self.assertEqual(act2.call_count, 1)
            journal.close()

    def test_stale_block_clears_on_relievable_worst(self):
        # A block engaged BEFORE the fix names Udib ("Enable
        # WOOD_CRAFT on Udib Kinrigòth"): the clear check is
        # name-agnostic — it parses the labor from the reason
        # and checks the current neediest dwarf who can hold
        # labors. It clears when Athel gains WOOD_CRAFT, and
        # holds while he still lacks it.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal)
            self.assertFalse(planner._cause_still_holds(
                self._futility_record(),
                self._futility_state(
                    self._citizens_with_insane(
                        -81000, ("BREWER", "WOOD_CRAFT"))),
                None, action="queue_job"))
            self.assertTrue(planner._cause_still_holds(
                self._futility_record(),
                self._futility_state(
                    self._citizens_with_insane(-81000)),
                None, action="queue_job"))
            journal.close()

    # -- journal-memory rebuild (audit #12 follow-up) -----------

    def _engage(self, tmp):
        """Drive four futile queues so the block engages, and
        return the journal path. The first planner's journal is
        closed — the caller opens a fresh Planner over the path,
        the restart shape. Engagement tick is 109000, focus
        -80600 (see _run_ticks: year_tick 100000 + 3000 * i)."""
        state = load_state()
        _set_stock(state, stone_units=0, wood_units=85)
        journal = Journal(Path(tmp) / "j.db")
        planner = Planner(client=object(), journal=journal,
                          backoff_s=60.0, max_actions_per_tick=1)
        self._run_ticks(planner, journal, state,
                       [-80000, -80200, -80400, -80600])
        self.assertEqual(planner._craft_futile["count"], 3)
        journal.close()
        return Path(tmp) / "j.db"

    def _rebuilt_planner(self, path, backoff_s=60.0):
        journal = Journal(path)
        return Planner(client=object(), journal=journal,
                       backoff_s=backoff_s, max_actions_per_tick=1)

    def _blocked_event(self, row_id=1, tick=109000,
                       at=1700000000.0, kind="loop_blocked",
                       detail=None):
        if detail is None:
            detail = (
                "queue_job goal=needs:craft is blocked until its "
                "cause clears :: "
                + self._futility_record()["reason"])
        return {"id": row_id, "at": at, "tick": tick, "year": None,
                "kind": kind, "detail": detail}

    def test_craft_futility_history_returns_only_craft_events(self):
        # The restart rebuild reads only the craft block/unblock
        # events, oldest first: another rule's block and a
        # non-block event carrying the marker stay out.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            journal.log_event(
                "loop_blocked",
                "queue_job goal=needs:craft is blocked until its "
                "cause clears :: "
                + self._futility_record()["reason"],
                tick=109000)
            journal.log_event(
                "loop_blocked",
                "dig_to_completion goal=expansion:dig is blocked "
                "until its cause clears :: site not free",
                tick=109100)
            journal.log_event(
                "loop_unblocked",
                "queue_job goal=needs:craft is back on the table "
                "— its cause cleared :: "
                + self._futility_record()["reason"],
                tick=110000)
            journal.log_event(
                "planner_error",
                "craft relief is futile: weird row",
                tick=110100)
            rows = journal.craft_futility_history()
            self.assertEqual(len(rows), 2)
            self.assertEqual([r["kind"] for r in rows],
                             ["loop_blocked", "loop_unblocked"])
            self.assertEqual([r["tick"] for r in rows],
                             [109000, 110000])
            journal.close()

    def test_craft_futility_history_limit_validation(self):
        # Same never-trust-it rule as eat_suspend_history: a
        # non-int or below-1 limit raises, a huge limit clamps.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            for bad in (True, "10", 0, -1):
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError):
                        journal.craft_futility_history(limit=bad)
            self.assertEqual(journal.craft_futility_history(
                limit=5000), [])
            journal.close()

    def test_rebuild_from_blocked_event(self):
        # One engagement: the block, the count at the threshold,
        # the engagement focus and tick, and the backoff record
        # with the event's wall time.
        rebuilt = rebuild_craft_futility(
            [self._blocked_event()])
        self.assertEqual(rebuilt["failed"]["tick"], 109000)
        self.assertEqual(rebuilt["failed"]["site"], ())
        self.assertIn("craft relief is futile",
                      rebuilt["failed"]["reason"])
        self.assertIn("fell from -80000 to -80600",
                      rebuilt["failed"]["reason"])
        self.assertEqual(rebuilt["futile"],
                         {"count": 3, "focus": -80600,
                          "needy": None, "tick": 109000})
        self.assertEqual(rebuilt["engaged_tick"], 109000)
        self.assertEqual(rebuilt["last_failure"]["t"], 1700000000.0)
        self.assertEqual(rebuilt["last_failure"]["action"],
                         "queue_job")
        self.assertEqual(rebuilt["last_failure"]["kwargs"],
                         {"job": "make_craft"})

    def test_rebuild_clears_on_unblock_then_reengages(self):
        # Blocked -> unblocked: nothing survives. Blocked ->
        # unblocked -> blocked again: only the latest engagement
        # survives, with its own focus and tick.
        cleared = rebuild_craft_futility([
            self._blocked_event(row_id=1),
            self._blocked_event(row_id=2, kind="loop_unblocked",
                                tick=110000,
                                detail="queue_job goal=needs:craft "
                                "is back on the table — its cause "
                                "cleared :: "
                                + self._futility_record()["reason"]),
        ])
        self.assertIsNone(cleared["failed"])
        self.assertEqual(cleared["futile"]["count"], 0)
        self.assertIsNone(cleared["last_failure"])
        self.assertIsNone(cleared["engaged_tick"])
        reason2 = self._futility_record()["reason"].replace(
            "fell from -80000 to -80600",
            "fell from -80800 to -81000")
        reengaged = rebuild_craft_futility([
            self._blocked_event(row_id=1),
            self._blocked_event(row_id=2, kind="loop_unblocked",
                                tick=110000,
                                detail="queue_job goal=needs:craft "
                                "is back on the table — its cause "
                                "cleared :: "
                                + self._futility_record()["reason"]),
            self._blocked_event(
                row_id=3, tick=112000,
                detail="queue_job goal=needs:craft is blocked "
                "until its cause clears :: " + reason2),
        ])
        self.assertEqual(reengaged["futile"],
                         {"count": 3, "focus": -81000,
                          "needy": None, "tick": 112000})
        self.assertEqual(reengaged["engaged_tick"], 112000)

    def test_rebuild_skips_malformed_rows(self):
        # One corrupt row must not lose the good records, and a
        # journal failure rebuilds to the empty state, never a
        # raise (malformed-input rule).
        self.assertIsNone(rebuild_craft_futility(None)["failed"])
        self.assertIsNone(rebuild_craft_futility("nope")["failed"])
        self.assertEqual(
            rebuild_craft_futility([None, "x", 7])["futile"],
            {"count": 0, "focus": None, "needy": None, "tick": None})
        # The marker without the craft goal is another rule's
        # record (or a hand-written row) — it stays out.
        other_goal = rebuild_craft_futility([self._blocked_event(
            detail="dig_to_completion goal=expansion:dig is "
            "blocked until its cause clears :: craft relief is "
            "futile: 3 crafts queued")])
        self.assertIsNone(other_goal["failed"])
        # A non-int tick still engages the block (the cause check
        # is the backstop) but leaves no engagement tick, so the
        # rewind guard cannot compare — fail closed.
        bad_tick = rebuild_craft_futility(
            [self._blocked_event(tick="109000")])
        self.assertEqual(bad_tick["futile"]["count"], 3)
        self.assertIsNone(bad_tick["futile"]["tick"])
        self.assertIsNone(bad_tick["engaged_tick"])
        # A non-numeric wall time reads as long-ago-failed (the
        # backoff is expired), never a crash; a reason with no
        # focus pair engages with focus None (the cause check
        # then holds on the need/labor legs only).
        bad_at = rebuild_craft_futility(
            [self._blocked_event(at="soon")])
        self.assertEqual(bad_at["last_failure"]["t"], 0.0)
        no_focus = rebuild_craft_futility([self._blocked_event(
            detail="queue_job goal=needs:craft is blocked until "
            "its cause clears :: craft relief is futile")])
        self.assertEqual(no_focus["futile"]["count"], 3)
        self.assertIsNone(no_focus["futile"]["focus"])

    def test_restart_rebuilds_block_and_count_from_journal(self):
        # The defect: a fresh Planner over a journal holding the
        # engagement starts with the block + count intact — the
        # backoff record, the snapshot warning, and the rewind
        # marker with them.
        with tempfile.TemporaryDirectory() as tmp:
            path = self._engage(tmp)
            planner = self._rebuilt_planner(path)
            try:
                key = ("queue_job", "needs:craft", ())
                self.assertIn(key, planner._failed)
                self.assertEqual(planner._failed[key]["tick"],
                                 109000)
                self.assertIn("craft relief is futile",
                              planner._failed[key]["reason"])
                self.assertEqual(planner._craft_futile,
                                 {"count": 3, "focus": -80600,
                                  "needy": None, "tick": 109000})
                self.assertEqual(
                    planner._craft_futile_rebuilt_tick, 109000)
                record = planner._last_failure["needs:craft"]
                self.assertEqual(record["action"], "queue_job")
                self.assertEqual(record["kwargs"],
                                 {"job": "make_craft"})
                self.assertIn("craft relief is futile",
                              record["reason"])
                goals = planner.blocked_goals()
                self.assertEqual(len(goals), 1)
                self.assertEqual(goals[0]["goal_key"],
                                 "needs:craft")
                warnings = planner.loop_warnings()
                self.assertEqual(len(warnings), 1)
                self.assertEqual(warnings[0]["goal_key"],
                                 "needs:craft")
            finally:
                planner.journal.close()

    def test_restart_blocks_first_post_restart_attempt(self):
        # The proof bar's restart case: the first needs:craft
        # decision after the restart comes back "blocked", never
        # executed — the block engages on the first post-restart
        # attempt, not the 5th — and the live clock confirms the
        # timeline, so the marker drops.
        with tempfile.TemporaryDirectory() as tmp:
            path = self._engage(tmp)
            planner = self._rebuilt_planner(path)
            state = load_state()
            _set_stock(state, stone_units=0, wood_units=85)
            queue = self._queue()
            try:
                with mock.patch("dfagent_harness.planner.decide",
                                return_value=[queue]), \
                        mock.patch(
                            "dfagent_harness.planner.act",
                            return_value=self._ok_act()) as mock_act:
                    state["units"]["citizens"] = self._citizens(
                        -80800)
                    state["status"]["year_tick"] = 112000
                    records = planner.tick(
                        state, manager=True, sites=_sites())
                self.assertEqual(
                    [r["status"] for r in records], ["blocked"])
                self.assertEqual(mock_act.call_count, 0)
                self.assertIsNone(
                    planner._craft_futile_rebuilt_tick)
                self.assertIn(
                    ("queue_job", "needs:craft", ()),
                    planner._failed)
            finally:
                planner.journal.close()

    def test_rewind_to_engagement_tick_keeps_block(self):
        # The boundary: a tick exactly at the engagement tick
        # confirms the timeline (the engagement happened at this
        # tick) — it does not read as a rewind.
        with tempfile.TemporaryDirectory() as tmp:
            path = self._engage(tmp)
            planner = self._rebuilt_planner(path)
            state = load_state()
            _set_stock(state, stone_units=0, wood_units=85)
            queue = self._queue()
            try:
                with mock.patch("dfagent_harness.planner.decide",
                                return_value=[queue]), \
                        mock.patch(
                            "dfagent_harness.planner.act",
                            return_value=self._ok_act()) as mock_act:
                    state["units"]["citizens"] = self._citizens(
                        -80800)
                    state["status"]["year_tick"] = 109000
                    records = planner.tick(
                        state, manager=True, sites=_sites())
                self.assertEqual(
                    [r["status"] for r in records], ["blocked"])
                self.assertEqual(mock_act.call_count, 0)
                self.assertIsNone(
                    planner._craft_futile_rebuilt_tick)
            finally:
                planner.journal.close()

    def test_rewind_past_engagement_clears_rebuilt_state(self):
        # A save reload that rewinds past the failures clears
        # exactly the failures the rewind undid: the block, the
        # count, and the backoff record all go — even though the
        # focus at the rewound tick is still below the engagement
        # focus, so the cause check alone would have held the
        # block. The queue then executes and the count
        # re-derives from the next queues. The clear is
        # journalled, so a later restart does not resurrect it.
        with tempfile.TemporaryDirectory() as tmp:
            path = self._engage(tmp)
            planner = self._rebuilt_planner(path)
            state = load_state()
            _set_stock(state, stone_units=0, wood_units=85)
            queue = self._queue()
            try:
                with mock.patch("dfagent_harness.planner.decide",
                                return_value=[queue]), \
                        mock.patch(
                            "dfagent_harness.planner.act",
                            return_value=self._ok_act()) as mock_act:
                    state["units"]["citizens"] = self._citizens(
                        -80700)
                    state["status"]["year_tick"] = 103000
                    records = planner.tick(
                        state, manager=True, sites=_sites())
                self.assertEqual(
                    [r["status"] for r in records], ["executed"])
                self.assertEqual(mock_act.call_count, 1)
                self.assertEqual(planner._failed, {})
                self.assertEqual(planner._craft_futile["count"], 0)
                self.assertNotIn("needs:craft",
                                 planner._last_failure)
                self.assertIsNone(
                    planner._craft_futile_rebuilt_tick)
                unblocked = [e for e in planner.journal
                             .recent_events()
                             if e["kind"] == "loop_unblocked"]
                self.assertEqual(len(unblocked), 1)
                self.assertIn("rewound past its engagement",
                              unblocked[0]["detail"])
                self.assertIn("tick 103000 < 109000",
                              unblocked[0]["detail"])
            finally:
                planner.journal.close()
            # The clear is durable: a third Planner over the same
            # journal rebuilds nothing.
            planner2 = self._rebuilt_planner(path)
            try:
                self.assertEqual(planner2._failed, {})
                self.assertEqual(planner2._craft_futile["count"], 0)
                self.assertNotIn("needs:craft",
                                 planner2._last_failure)
            finally:
                planner2.journal.close()

    def test_rebuilt_block_retest_reengages_after_labor_gain(self):
        # The needy dwarf gains the named labor, so the rebuilt
        # block clears and the queue executes once (re-test) —
        # and still futile, it re-engages on that one queue: the
        # rebuilt count behaves like the live one (3 -> 4), it
        # does not silently restart at 0 on the unknown needy.
        with tempfile.TemporaryDirectory() as tmp:
            path = self._engage(tmp)
            # backoff_s=0.0, like test_block_holds_until_named_
            # labor_gained: the rebuilt backoff record is stamped
            # at the engagement seconds ago, so a 60s backoff
            # would refuse the re-test as "backoff" — the live
            # run waits the backoff out the same way.
            planner = self._rebuilt_planner(path, backoff_s=0.0)
            state = load_state()
            _set_stock(state, stone_units=0, wood_units=85)
            queue = self._queue()
            try:
                with mock.patch("dfagent_harness.planner.decide",
                                return_value=[queue]), \
                        mock.patch(
                            "dfagent_harness.planner.act",
                            return_value=self._ok_act()) as mock_act:
                    state["units"]["citizens"] = self._citizens(
                        -81000, needy_labors=("BREWER", "WOOD_CRAFT"))
                    state["status"]["year_tick"] = 112000
                    records = planner.tick(
                        state, manager=True, sites=_sites())
                self.assertEqual(
                    [r["status"] for r in records], ["executed"])
                self.assertEqual(mock_act.call_count, 1)
                self.assertEqual(planner._craft_futile["count"], 4)
                blocked = self._blocked_events(planner.journal)
                self.assertEqual(len(blocked), 2)
                # recent_events() is newest-first: [0] is the
                # re-engagement, [1] the original.
                self.assertIn("already holds WOOD_CRAFT",
                              blocked[0]["detail"])
                self.assertIn("Enable WOOD_CRAFT on Udib Kinrigòth",
                              blocked[1]["detail"])
            finally:
                planner.journal.close()


class PlannerLoopBlockRebuildTests(unittest.TestCase):
    """LP-6: the general R2-1 failure memory survives a restart.

    Before this, only the craft-futility block was rebuilt from
    the journal; every other loop block reset on daemon restart
    and the loop re-ran (~20 min of backoff-spread failures)
    before severity 2 re-blocked it. Details below are the live
    journal shapes _block / _prune_failures write (bed site
    [94, 101, 175] blocked 2026-11-29, events 717 + 782).
    """

    def _row(self, row_id, kind, tick, detail):
        return {"id": row_id, "at": 1700000000.0, "tick": tick,
                "year": None, "kind": kind, "detail": detail}

    _BED = ("build_workshop goal=needs:bed at [94, 101, 175] is "
            "blocked until its cause clears :: site not free: "
            "shrub at 94,101")

    def test_rebuild_open_blocks_and_clears(self):
        rebuilt = rebuild_loop_blocks([
            self._row(1, "loop_blocked", 100, self._BED),
            self._row(2, "loop_blocked", 110,
                      "queue_job goal=drink:brew is blocked until "
                      "its cause clears :: no still"),
            self._row(3, "loop_unblocked", 120,
                      "queue_job goal=drink:brew is back on the "
                      "table — its cause cleared :: no still"),
            self._row(4, "loop_blocked", 130,
                      "designate_dig goal=expansion:dig at "
                      "[1, 2, 3, 4, 5, 6] is blocked until its "
                      "cause clears :: new entrance refused"),
        ])
        self.assertEqual(
            set(rebuilt["failed"]),
            {("build_workshop", "needs:bed", (94, 101, 175)),
             ("designate_dig", "expansion:dig", (1, 2, 3, 4, 5, 6))})
        self.assertEqual(rebuilt["engaged_ticks"], {
            ("build_workshop", "needs:bed", (94, 101, 175)): 100,
            ("designate_dig", "expansion:dig",
             (1, 2, 3, 4, 5, 6)): 130})
        rec = rebuilt["failed"][
            ("build_workshop", "needs:bed", (94, 101, 175))]
        self.assertEqual(rec["site"], (94, 101, 175))
        self.assertIn("shrub at 94,101", rec["reason"])

    def test_rebuild_skips_craft_and_malformed_rows(self):
        # Craft rows belong to rebuild_craft_futility; malformed
        # rows never raise and never invent a block.
        self.assertEqual(rebuild_loop_blocks(None)["failed"], {})
        self.assertEqual(
            rebuild_loop_blocks("nope")["failed"], {})
        rebuilt = rebuild_loop_blocks([
            None, "x", 7,
            self._row(1, "loop_blocked", 100,
                      "queue_job goal=needs:craft is blocked "
                      "until its cause clears :: craft relief "
                      "is futile: 3 crafts queued"),
            self._row(2, "planner_error", 100, self._BED),
            self._row(3, "loop_blocked", 100, "garbage"),
            self._row(4, "loop_blocked", 100,
                      "build_workshop goal=needs:bed at [94, 101] "
                      "is blocked until its cause clears :: x"),
            self._row(5, "loop_blocked", "100", self._BED),
        ])
        # Only the bad-tick bed row survives: block engaged, no
        # engagement tick (rewind guard cannot compare).
        self.assertEqual(
            set(rebuilt["failed"]),
            {("build_workshop", "needs:bed", (94, 101, 175))})
        self.assertEqual(rebuilt["engaged_ticks"], {})
        self.assertIsNone(rebuilt["failed"][
            ("build_workshop", "needs:bed", (94, 101, 175))]["tick"])

    def test_history_newest_window_oldest_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            for bad in (True, "10", 0, -1):
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError):
                        journal.loop_block_history(limit=bad)
            for i in range(5):
                journal.log_event("loop_blocked", self._BED,
                                  tick=100 + i)
            rows = journal.loop_block_history(limit=3)
            self.assertEqual([r["tick"] for r in rows],
                             [102, 103, 104])
            journal.close()

    def test_restart_resumes_block_and_refuses_repeat(self):
        # The LP-6 defect: a fresh Planner over a journal holding
        # an open block starts with it — loop_warnings names it
        # and the matching decision is blocked, a different site
        # is not.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "j.db"
            journal = Journal(path)
            journal.log_event("loop_blocked", self._BED, tick=100)
            journal.close()
            journal = Journal(path)
            planner = Planner(client=object(), journal=journal)
            try:
                key = ("build_workshop", "needs:bed",
                       (94, 101, 175))
                self.assertIn(key, planner._failed)
                self.assertEqual(planner._loop_rebuilt_ticks,
                                 {key: 100})
                warnings = planner.loop_warnings()
                self.assertEqual(len(warnings), 1)
                self.assertEqual(warnings[0]["site"],
                                 [94, 101, 175])
                bed = Decision(
                    priority=2, domain="needs", decision="bed",
                    reason="beds short", action="build_workshop",
                    kwargs={"kind": "bed", "pos": [94, 101, 175]},
                    goal_key="needs:bed")
                self.assertIsNotNone(planner._is_blocked(bed))
                bed.kwargs = {"kind": "bed", "pos": [95, 101, 175]}
                self.assertIsNone(planner._is_blocked(bed))
            finally:
                journal.close()

    def test_rewind_clears_rebuilt_block_and_journals(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "j.db"
            journal = Journal(path)
            journal.log_event("loop_blocked", self._BED, tick=100)
            journal.close()
            journal = Journal(path)
            planner = Planner(client=object(), journal=journal)
            try:
                planner._prune_rebuilt_loop_blocks(100)
                self.assertEqual(len(planner._failed), 1)
                self.assertEqual(planner._loop_rebuilt_ticks, {})
            finally:
                journal.close()
            # Rewound restart: tick before engagement clears it
            # and journals loop_unblocked, so the next restart
            # does not resurrect it.
            journal = Journal(path)
            planner = Planner(client=object(), journal=journal)
            try:
                planner._prune_rebuilt_loop_blocks(90)
                self.assertEqual(planner._failed, {})
                events = journal.recent_events(
                    kind="loop_unblocked")
                self.assertEqual(len(events), 1)
                self.assertIn("rewound past its engagement",
                              events[0]["detail"])
            finally:
                journal.close()
            journal = Journal(path)
            planner = Planner(client=object(), journal=journal)
            try:
                self.assertEqual(planner._failed, {})
            finally:
                journal.close()


class PlannerLoopInterventionTests(unittest.TestCase):
    """R2-1 intervention (Mikey 2026-11-29): a severity >= 2 loop
    verdict blocks the failing action+site in the planner's
    failure memory — it is NOT re-proposed while its cause still
    holds, and the freed ticks go to the next-best goal. The
    block clears only when the cause clears (site free, entrance
    known), never by a timer. decide() is mocked so the exact
    Decision stream is controlled; act() is mocked to fail with
    the live failure reasons.

    These tests use backoff_s=0.0 on purpose: a failing action
    sets _last_failure, and a nonzero backoff would keep the next
    ticks from executing, so the detector would never see the 3
    failures it needs. The block is independent of the backoff —
    tick() checks it first — and the live proof covers the real
    backoff+block interaction.
    """

    def _bed(self, pos=(94, 101, 175)) -> Decision:
        return Decision(priority=4, domain="production",
                        decision="place a bed",
                        reason="11 beds for 22 citizens",
                        action="build_furniture",
                        kwargs={"kind": "Bed", "pos": list(pos)},
                        goal_key="production:bed")

    def _dig(self) -> Decision:
        return Decision(priority=5, domain="expansion",
                        decision="dig down for stone",
                        reason="stone 0u",
                        action="dig_to_completion",
                        kwargs={"box": [95, 106, 175, 95, 106, 175],
                                "mode": "down-stair"},
                        goal_key="expansion:dig")

    def _brew(self) -> Decision:
        return Decision(priority=1, domain="needs",
                        decision="brew drink", reason="drink 2 < 20",
                        action="queue_job",
                        kwargs={"job": "brew", "building_id": 8},
                        goal_key="drink:brew")

    def _gather(self) -> Decision:
        return Decision(priority=2, domain="needs",
                        decision="gather plants",
                        reason="food 5 < 15",
                        action="queue_job",
                        kwargs={"job": "gather"},
                        goal_key="food:gather")

    def _fail_act(self, reason: str):
        result = mock.Mock()
        result.ok = False
        result.reason = reason
        result.fix = None
        result.error_kind = "precondition"
        return result

    def _ok_act(self):
        result = mock.Mock()
        result.ok = True
        result.reason = "done"
        result.fix = None
        result.error_kind = None
        return result

    def _blocked_events(self, journal: Journal) -> list[dict]:
        return [e for e in journal.recent_events()
                if e["kind"] == "loop_blocked"]

    def _unblocked_events(self, journal: Journal) -> list[dict]:
        return [e for e in journal.recent_events()
                if e["kind"] == "loop_unblocked"]

    def _add_bed_at(self, state: dict, pos) -> None:
        state["buildings"]["list"].append({
            "id": 12, "type": "Bed", "type_id": 0,
            "x1": pos[0], "y1": pos[1], "x2": pos[0], "y2": pos[1],
            "z": pos[2], "center": list(pos),
            "construction_stage": 3, "jobs": 0,
            "contained_items": 0})

    def _drive_bed_loop(self, planner, state, bed, gather):
        # 3 failing beds (severity 1), one different action to
        # close the episode, 3 failing beds again: the second
        # detection is severity 2, and the block is recorded.
        streams = [[bed]] * 3 + [[gather]] + [[bed]] * 3
        with mock.patch("dfagent_harness.planner.decide",
                        side_effect=streams), \
                mock.patch(
                    "dfagent_harness.planner.act",
                    return_value=self._fail_act(
                        "site not free: tile 94,101 has stale "
                        "building occupancy; building Bed #12 "
                        "overlaps site.")):
            for _ in range(7):
                planner.tick(state, manager=True, sites=_sites())

    def test_severity_two_blocks_the_failing_site(self):
        state = load_state()
        self._add_bed_at(state, (94, 101, 175))
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            bed = self._bed()
            self._drive_bed_loop(planner, state, bed, self._gather())
            # The block is recorded and journalled.
            key = ("build_furniture", "production:bed",
                   (94, 101, 175))
            self.assertIn(key, planner._failed)
            self.assertEqual(len(self._blocked_events(journal)), 1)
            self.assertIn("build_furniture",
                          self._blocked_events(journal)[0]["detail"])
            self.assertIn("site not free",
                          self._blocked_events(journal)[0]["detail"])
            # The next tick does NOT execute the bed at that site:
            # it is reported "blocked", and act() is never called.
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[bed]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as mock_act:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(
                [r["status"] for r in records
                 if r["goal_key"] == "production:bed"],
                ["blocked"])
            self.assertEqual(mock_act.call_count, 0)
            journal.close()

    def test_blocked_site_unblocks_when_free(self):
        state = load_state()
        self._add_bed_at(state, (94, 101, 175))
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            bed = self._bed()
            self._drive_bed_loop(planner, state, bed, self._gather())
            key = ("build_furniture", "production:bed",
                   (94, 101, 175))
            self.assertIn(key, planner._failed)
            # The bed is demolished: the site is free now.
            state["buildings"]["list"] = [
                b for b in state["buildings"]["list"]
                if not (b.get("type") == "Bed"
                        and b.get("x1") == 94 and b.get("y1") == 101)]
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[bed]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as mock_act:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertNotIn(key, planner._failed)
            self.assertEqual(len(self._unblocked_events(journal)), 1)
            self.assertEqual(
                [r["status"] for r in records
                 if r["goal_key"] == "production:bed"],
                ["executed"])
            self.assertEqual(mock_act.call_count, 1)
            journal.close()

    def test_plant_block_holds_without_building(self):
        # LP bed loop (2026-11-29): the 95,100 plant case cycled
        # loop_blocked <-> loop_unblocked six times. The cause
        # check only looked at buildings, so a plant-blocked site
        # read as "cleared" — a plant is not a building — and the
        # planner retried it. A plant cause must fail closed: the
        # state carries no shrub positions, so the check cannot
        # verify the plant is gone.
        state = load_state()
        # No building at (95, 100, 175): the old check would
        # return False here and unblock.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            bed = self._bed(pos=(95, 100, 175))
            gather = self._gather()
            plant_reason = (
                "site not free: tile 95,100 is SHRUB; shrub at "
                "95,100. Fix: gather the blocking shrub(s) first "
                "(designate_gather on a small box covering "
                "(95,100)), wait for the gather to finish (advance "
                "the clock), then retry the build — or pick a "
                "different free 3x3 site.")
            streams = [[bed]] * 3 + [[gather]] + [[bed]] * 3
            with mock.patch("dfagent_harness.planner.decide",
                            side_effect=streams), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._fail_act(
                                   plant_reason)):
                for _ in range(7):
                    planner.tick(state, manager=True, sites=_sites())
            key = ("build_furniture", "production:bed",
                   (95, 100, 175))
            self.assertIn(key, planner._failed)
            self.assertEqual(len(self._blocked_events(journal)), 1)
            # Two more ticks with no building at the site: the
            # block holds — no loop_unblocked, still "blocked",
            # act() never called.
            for _ in range(2):
                with mock.patch("dfagent_harness.planner.decide",
                                return_value=[bed]), \
                        mock.patch("dfagent_harness.planner.act",
                                   return_value=self._ok_act()) \
                        as mock_act:
                    records = planner.tick(state, manager=True,
                                           sites=_sites())
                self.assertIn(key, planner._failed)
                self.assertEqual(
                    [r["status"] for r in records
                     if r["goal_key"] == "production:bed"],
                    ["blocked"])
                self.assertEqual(mock_act.call_count, 0)
            self.assertEqual(self._unblocked_events(journal), [])
            journal.close()

    def test_tree_and_sapling_block_reasons_hold(self):
        # probe_site names the kind since 2026-12-04: a tree- or
        # sapling-blocked site must fail closed exactly like the
        # legacy "plant at" reason — the state carries no plant
        # positions, so the check cannot verify the plant is gone.
        # (The shrub spelling is covered end-to-end by
        # test_plant_block_holds_without_building.)
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            for reason in (
                    "site not free: tile 95,100 is TREE; tree at "
                    "95,100. Fix: chop the blocking tree(s) first "
                    "(designate_chop on a small box covering "
                    "(95,100)), wait for the chop to finish "
                    "(advance the clock), then retry the build — or "
                    "pick a different free 3x3 site.",
                    "site not free: tile 95,100 is SAPLING; sapling "
                    "at 95,100. Fix: the blocking plant(s) (95,100) "
                    "include a sapling — saplings cannot be gathered "
                    "or chopped, so this site cannot be cleared. "
                    "Pick a different free 3x3 site on open ground."):
                record = {"reason": reason,
                          "site": (95, 100, 175)}
                self.assertTrue(
                    planner._cause_still_holds(record, state, None))
            journal.close()

    def test_wall_block_holds_without_building(self):
        # LP bed loop follow-up (2026-11-29): the 98,100 case
        # failed "tile 98,100 is WALL", and the old cause check
        # only fail-closed "plant at" — a WALL-only reason fell
        # through to the buildings-only check, found no building,
        # and read "cleared", so the block cycled. A wall cause
        # must fail closed: the state carries no tile-class data,
        # so the check cannot verify the wall is gone (and a wall
        # never goes away except by digging).
        state = load_state()
        # No building at (98, 100, 175): the old check would
        # return False here and unblock.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            bed = self._bed(pos=(98, 100, 175))
            gather = self._gather()
            wall_reason = (
                "site not free: tile 98,100 is WALL; no path from "
                "96,101,175 to site centre 98,100,175. Fix: pick a "
                "different free 3x3 site on open ground.")
            streams = [[bed]] * 3 + [[gather]] + [[bed]] * 3
            with mock.patch("dfagent_harness.planner.decide",
                            side_effect=streams), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._fail_act(
                                   wall_reason)):
                for _ in range(7):
                    planner.tick(state, manager=True, sites=_sites())
            key = ("build_furniture", "production:bed",
                   (98, 100, 175))
            self.assertIn(key, planner._failed)
            self.assertEqual(len(self._blocked_events(journal)), 1)
            # Two more ticks with no building at the site: the
            # block holds — no loop_unblocked, still "blocked",
            # act() never called.
            for _ in range(2):
                with mock.patch("dfagent_harness.planner.decide",
                                return_value=[bed]), \
                        mock.patch("dfagent_harness.planner.act",
                                   return_value=self._ok_act()) \
                        as mock_act:
                    records = planner.tick(state, manager=True,
                                           sites=_sites())
                self.assertIn(key, planner._failed)
                self.assertEqual(
                    [r["status"] for r in records
                     if r["goal_key"] == "production:bed"],
                    ["blocked"])
                self.assertEqual(mock_act.call_count, 0)
            self.assertEqual(self._unblocked_events(journal), [])
            journal.close()

    def test_cause_still_holds_tile_shape(self):
        # Direct pin on the branch: any "tile x,y is SHAPE"
        # problem (WALL, RAMP, STAIR, ...) fails closed — the
        # check has no tile-class data. A plain overlap reason
        # still clears when no building overlaps the site.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            for shape in ("WALL", "RAMP", "STAIR_UP"):
                record = {"reason": (
                    f"site not free: tile 98,100 is {shape}."),
                    "site": (98, 100, 175)}
                self.assertTrue(
                    planner._cause_still_holds(record, state, None),
                    f"{shape} must fail closed")
            # Control: an overlap reason with no building at the
            # site clears (the old behaviour, unchanged).
            record = {"reason": (
                "site not free: building Bed #12 overlaps site."),
                "site": (98, 100, 175)}
            self.assertFalse(
                planner._cause_still_holds(record, state, None))
            journal.close()

    def test_cause_still_holds_no_pick(self):
        # 2026-12-02 (Udibendok): job 9880 sat unclaimed for 90k+
        # ticks because no miner held a pick. The block holds while
        # no citizen holds one — a pick on the ground does NOT
        # clear it — and clears the tick a pick is in a citizen's
        # inventory. Missing/malformed picks fail closed.
        state = load_state()
        reason = (
            "Dig job 5430 was not claimed by any miner within "
            f"30.0s: {digging.NO_PICK_CLAIM_REASON} (picks in play: "
            "3, on the ground: 1, held by a citizen: 0, "
            "forbidden: 1)")
        record = {"reason": reason, "site": (95, 95, 50)}
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            # The live Udibendok census: picks exist, none held.
            state["items"]["picks"] = {
                "in_play": 3, "on_ground": 1, "held_by_citizen": 0,
                "forbidden": 1}
            self.assertTrue(
                planner._cause_still_holds(record, state, None))
            # No pick in the fort at all: still holds.
            state["items"]["picks"] = {
                "in_play": 0, "on_ground": 0, "held_by_citizen": 0,
                "forbidden": 0}
            self.assertTrue(
                planner._cause_still_holds(record, state, None))
            # A citizen now holds a pick: the block clears.
            state["items"]["picks"] = {
                "in_play": 1, "on_ground": 0, "held_by_citizen": 1,
                "forbidden": 0}
            self.assertFalse(
                planner._cause_still_holds(record, state, None))
            # Missing picks (a collect predating the key): fails
            # closed.
            del state["items"]["picks"]
            self.assertTrue(
                planner._cause_still_holds(record, state, None))
            # Malformed picks: fails closed, never clears by
            # accident.
            for bad in ("x", ["picks"], {"held_by_citizen": "1"},
                        {"held_by_citizen": True}):
                state["items"]["picks"] = bad
                self.assertTrue(
                    planner._cause_still_holds(record, state, None),
                    f"{bad!r} must fail closed")
            journal.close()

    def test_cause_still_holds_slow_claim(self):
        # 2026-12-02 (Udibendok): a dig that failed because no
        # miner claimed the job ALTHOUGH a citizen holds a pick
        # is NEVER blocked — the claim is slow, not impossible
        # (live: a pick-holding miner took ~15-25k ticks to claim
        # a posted down-stair while busy farming, and the 30 s
        # claim watch fired first). The dig is retried next tick
        # whatever the picks section says — the reason itself is
        # the census. This branch must exist: without it the
        # reason falls through to fail-closed and the dig blocks
        # forever even though a pick is held.
        state = load_state()
        reason = (
            "Dig job 5430 was not claimed by any miner within "
            f"30.0s: {digging.PICK_HELD_UNCLAIMED_REASON} (picks "
            "in play: 3, on the ground: 1, held by a citizen: 1, "
            "forbidden: 1)")
        record = {"reason": reason, "site": (95, 95, 50)}
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            # A pick is held: not blocked.
            state["items"]["picks"] = {
                "in_play": 3, "on_ground": 1, "held_by_citizen": 1,
                "forbidden": 1}
            self.assertFalse(
                planner._cause_still_holds(record, state, None))
            # Even a stale/missing picks section does not block:
            # the reason itself says a pick was held at failure.
            del state["items"]["picks"]
            self.assertFalse(
                planner._cause_still_holds(record, state, None))
            state["items"]["picks"] = "x"
            self.assertFalse(
                planner._cause_still_holds(record, state, None))
            journal.close()

    def test_cause_still_holds_cancelled_dig(self):
        # G3 (S1, live 2026-12-02): Fikod claimed job 107 at
        # (95, 95, 55) and the game cancelled it — the embark wagon
        # stands on the tile. The block holds while a building
        # overlaps the site and clears the tick the building is
        # gone (the derivation then returns the tile, or a new site
        # beside it). Missing / malformed / empty buildings fail
        # closed. The reason must never read as a slow claim: the
        # slow-claim branch would unblock it next tick and the
        # planner would retry the doomed site forever.
        state = load_state()
        reason = (
            "Dig job 107 was "
            f"{digging.DIG_CANCELLED_REASON}: job and designation "
            "both gone, terrain unchanged — box [95, 95, 55, 95, "
            "95, 55] down-stair: designation gone but terrain "
            "unchanged — (x95, y95, z55) still floor, want passage "
            "(picks in play: 2, on the ground: 0, held by a "
            "citizen: 1, forbidden: 0)")
        self.assertNotIn(digging.PICK_HELD_UNCLAIMED_REASON, reason)
        self.assertNotIn(digging.NO_PICK_CLAIM_REASON, reason)
        record = {"reason": reason,
                  "site": (95, 95, 55, 95, 95, 55)}
        wagon = {"id": 0, "type": "Wagon", "type_id": 32,
                 "x1": 94, "y1": 94, "x2": 96, "y2": 96, "z": 55,
                 "center": [95, 95, 55]}
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            # The wagon still stands on the site: holds.
            state["buildings"]["list"] = [wagon]
            self.assertTrue(
                planner._cause_still_holds(record, state, None))
            # The wagon is deconstructed: clears.
            state["buildings"]["list"] = [
                {"id": 1, "type": "Stockpile",
                 "x1": 93, "y1": 82, "x2": 97, "y2": 86, "z": 55}]
            self.assertFalse(
                planner._cause_still_holds(record, state, None))
            # Empty buildings (bad data, never a building-free
            # fort — the wagon always stands at embark): holds.
            state["buildings"]["list"] = []
            self.assertTrue(
                planner._cause_still_holds(record, state, None))
            # Missing buildings section: holds.
            del state["buildings"]
            self.assertTrue(
                planner._cause_still_holds(record, state, None))
            # Malformed buildings: holds.
            state["buildings"] = {"list": "x"}
            self.assertTrue(
                planner._cause_still_holds(record, state, None))
            # A non-spatial record: holds.
            state["buildings"] = {"list": [wagon]}
            record_nosite = {"reason": reason, "site": ()}
            self.assertTrue(
                planner._cause_still_holds(record_nosite, state,
                                           None))
            journal.close()

    def test_summary_picks_passthrough(self):
        # The fixture predates the picks key: reads as unknown
        # ({}), never as zeros. A valid census passes through;
        # a malformed value reads as unknown.
        state = load_state()
        self.assertEqual(state_summary(state)["picks"], {})
        state["items"]["picks"] = {
            "in_play": 3, "on_ground": 1, "held_by_citizen": 0,
            "forbidden": 1}
        self.assertEqual(state_summary(state)["picks"], {
            "in_play": 3, "on_ground": 1, "held_by_citizen": 0,
            "forbidden": 1})
        state["items"]["picks"] = "x"
        self.assertEqual(state_summary(state)["picks"], {})

    def test_different_site_not_blocked(self):
        state = load_state()
        self._add_bed_at(state, (94, 101, 175))
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            self._drive_bed_loop(planner, state, self._bed(),
                                 self._gather())
            # A bed at a different (free) site runs normally.
            other = self._bed(pos=(95, 101, 175))
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[other]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as mock_act:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(
                [r["status"] for r in records
                 if r["goal_key"] == "production:bed"],
                ["executed"])
            self.assertEqual(mock_act.call_count, 1)
            journal.close()

    def test_dig_blocked_until_entrance_known(self):
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            dig = self._dig()
            gather = self._gather()
            streams = [[dig]] * 3 + [[gather]] + [[dig]] * 3
            with mock.patch("dfagent_harness.planner.decide",
                            side_effect=streams), \
                    mock.patch(
                        "dfagent_harness.planner.act",
                        return_value=self._fail_act(
                            "this would open a new entrance to the "
                            "surface — no planned entrance is known; "
                            "dig at the derived dig site instead")):
                for _ in range(7):
                    planner.tick(state, manager=True, sites=_sites())
            key = ("dig_to_completion", "expansion:dig",
                   (95, 106, 175, 95, 106, 175))
            self.assertIn(key, planner._failed)
            # No entrance known: still blocked.
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[dig]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as mock_act:
                records = planner.tick(state, manager=True,
                                       sites=_sites(), dig_site=None)
            self.assertEqual(
                [r["status"] for r in records
                 if r["goal_key"] == "expansion:dig"],
                ["blocked"])
            self.assertEqual(mock_act.call_count, 0)
            # An entrance is now known (a derived dig site): the
            # block clears and the dig runs.
            dig_site = {"stairs": (95, 106, 175),
                        "room": (92, 103, 174, 98, 109, 174),
                        "surface_z": 175}
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[dig]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as mock_act:
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       dig_site=dig_site)
            self.assertNotIn(key, planner._failed)
            self.assertEqual(
                [r["status"] for r in records
                 if r["goal_key"] == "expansion:dig"],
                ["executed"])
            self.assertEqual(mock_act.call_count, 1)
            journal.close()

    def test_freed_tick_goes_to_next_goal(self):
        # The blocked bed must not consume the tick: the brew
        # (the next decision in the list) executes instead.
        state = load_state()
        self._add_bed_at(state, (94, 101, 175))
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=2)
            self._drive_bed_loop(planner, state, self._bed(),
                                 self._gather())
            bed = self._bed()
            brew = self._brew()
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[bed, brew]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as mock_act:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            by_goal = {r["goal_key"]: r["status"] for r in records}
            self.assertEqual(by_goal.get("production:bed"), "blocked")
            self.assertEqual(by_goal.get("drink:brew"), "executed")
            self.assertEqual(mock_act.call_count, 1)
            # Only the brew was executed — act() saw its kwargs.
            self.assertEqual(
                mock_act.call_args[1].get("job"), "brew")
            journal.close()

    def test_succeeding_repeat_is_not_blocked(self):
        # A succeeding action that repeats (the "repeat" kind) is
        # legitimate production, not a failure: it must NOT be
        # blocked — it stays on the backoff, and the next tick
        # reports it as "backoff", not "blocked". Blocking it
        # would stop the fort working (this regressed
        # test_recurrence_escalates_to_backoff).
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            brew = self._brew()
            gather = self._gather()
            streams = [[brew]] * 3 + [[gather]] + [[brew]] * 3
            with mock.patch("dfagent_harness.planner.decide",
                            side_effect=streams), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()):
                for _ in range(7):
                    planner.tick(state, manager=True, sites=_sites())
            self.assertEqual(planner._failed, {})
            self.assertEqual(self._blocked_events(journal), [])
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[brew]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()) as mock_act:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(
                [r["status"] for r in records
                 if r["goal_key"] == "drink:brew"],
                ["backoff"])
            self.assertEqual(mock_act.call_count, 0)
            journal.close()

    def test_loop_warnings_surface_the_block(self):
        state = load_state()
        self._add_bed_at(state, (94, 101, 175))
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=1)
            self._drive_bed_loop(planner, state, self._bed(),
                                 self._gather())
            warnings = planner.loop_warnings()
            self.assertEqual(len(warnings), 1)
            self.assertEqual(warnings[0]["action"], "build_furniture")
            self.assertEqual(warnings[0]["goal_key"], "production:bed")
            self.assertEqual(warnings[0]["site"], [94, 101, 175])
            self.assertIn("site not free", warnings[0]["reason"])
            self.assertIn("Do not retry", warnings[0]["suggestion"])
            journal.close()


class PlannerPostconditionTests(unittest.TestCase):
    """R2-2 wiring: Planner.tick verifies an executed action's
    claimed effect against a fresh paused state. A fail verdict
    turns an ok action into a failure (journal + backoff + loop
    detector); pass/unverifiable leave the action's own ok.
    VG-47: a failed action claims nothing, so verification is
    skipped — a fail-fast refusal is never reported as a
    postcondition failure."""

    def _brew(self) -> Decision:
        return Decision(priority=1, domain="needs",
                        decision="brew drink", reason="drink 2 < 20",
                        action="queue_job",
                        kwargs={"job": "brew", "building_id": 8},
                        goal_key="drink:brew")

    def _ok_act(self):
        result = mock.Mock()
        result.ok = True
        result.reason = "done"
        result.fix = None
        result.error_kind = None
        return result

    def _fail_act(self, reason, error_kind, fix=None):
        result = mock.Mock()
        result.ok = False
        result.reason = reason
        result.fix = fix
        result.error_kind = error_kind
        return result

    def _planner(self, tmp, **kw):
        import threading
        journal = Journal(Path(tmp) / "j.db")
        return Planner(client=object(), journal=journal,
                       backoff_s=60.0, max_actions_per_tick=1,
                       lock=threading.RLock(), **kw)

    def _postcondition_events(self, journal: Journal) -> list[dict]:
        return [e for e in journal.recent_events()
                if e["kind"] == "postcondition_failed"]

    def test_verify_returns_verdict(self):
        from dfagent_harness.postcondition import Verdict
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            verdict = Verdict("pass", "drink 2 -> 5")
            with mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    return_value={"stocks": {"drink_units": 5}}), \
                    mock.patch(
                        "dfagent_harness.postcondition.verify",
                        return_value=verdict) as mock_verify:
                got = planner._verify_postcondition(self._brew(), state)
            self.assertIs(got, verdict)
            mock_verify.assert_called_once()
            self.assertEqual(
                mock_verify.call_args[0][0], "queue_job")
            planner.journal.close()

    def test_verify_none_without_lock(self):
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            self.assertIsNone(
                planner._verify_postcondition(self._brew(), state))
            journal.close()

    def test_verify_none_on_read_refused(self):
        from dfagent_harness.read_safety import ReadRefused
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=ReadRefused("cannot pause")):
                self.assertIsNone(
                    planner._verify_postcondition(self._brew(), state))
            planner.journal.close()

    def test_tick_postcondition_fail_marks_action_failed(self):
        from dfagent_harness.postcondition import Verdict
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            brew = self._brew()
            fail = Verdict("fail", "expected drink to increase, "
                           "but drink went 2 -> 2")
            # Throughput step A: a single independent action takes
            # the batch path — one end-of-tick collect, verified
            # against the (tick-start, batch-end) pair — so the
            # verdict is mocked at _verify_against, not at the
            # per-action _verify_postcondition.
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[brew]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()), \
                    mock.patch.object(
                        Planner, "_collect_batch_state",
                        return_value={"stocks": {"drink": 2}}), \
                    mock.patch.object(
                        Planner, "_verify_against",
                        return_value=fail):
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(records[0]["status"], "failed")
            self.assertEqual(records[0]["ok"], False)
            self.assertIn("postcondition failed",
                          records[0]["result"])
            events = self._postcondition_events(planner.journal)
            self.assertEqual(len(events), 1)
            self.assertIn("drink:brew", planner._last_failure)
            planner.journal.close()

    def test_tick_postcondition_pass_leaves_ok(self):
        from dfagent_harness.postcondition import Verdict
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            brew = self._brew()
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[brew]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()), \
                    mock.patch.object(
                        Planner, "_collect_batch_state",
                        return_value={"stocks": {"drink": 5}}), \
                    mock.patch.object(
                        Planner, "_verify_against",
                        return_value=Verdict("pass", "drink 2 -> 5")):
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(records[0]["status"], "executed")
            self.assertEqual(records[0]["ok"], True)
            self.assertEqual(
                self._postcondition_events(planner.journal), [])
            planner.journal.close()

    def test_tick_postcondition_unverifiable_leaves_ok(self):
        from dfagent_harness.postcondition import Verdict
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            brew = self._brew()
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[brew]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()), \
                    mock.patch.object(
                        Planner, "_collect_batch_state",
                        return_value={"stocks": {}}), \
                    mock.patch.object(
                        Planner, "_verify_against",
                        return_value=Verdict(
                            "unverifiable", "no drink stock")):
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(records[0]["status"], "executed")
            self.assertEqual(records[0]["ok"], True)
            self.assertEqual(
                self._postcondition_events(planner.journal), [])
            planner.journal.close()

    def test_tick_failed_action_skips_postcondition_vg47(self):
        # VG-47 live repro: queue_job brew x3 fails fast (1
        # brewable plant against a x3 ask) — the action never
        # attempted anything, so the postcondition check must not
        # run at all, even though it WOULD fail (0 -> 0): no
        # postcondition_failed event, no "[postcondition failed
        # ...]" in the record. The failure itself stays loud:
        # the shortage reason + fix are the journaled result,
        # and the goal backs off (precondition, not transport).
        from dfagent_harness.postcondition import Verdict
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            brew = Decision(priority=1, domain="needs",
                            decision="brew drink",
                            reason="drink 16 < 20",
                            action="queue_job",
                            kwargs={"job": "brew", "building_id": 8,
                                    "count": 3},
                            goal_key="drink:brew")
            fail = self._fail_act(
                "cannot queue brew x3 on building #8: material "
                "shortage — need 3 in total (1 brewable plant "
                "each), have 1",
                "precondition",
                "Fix: gather plants (action designate_gather) or "
                "plant a farm plot and grow plump helmets. "
                "Brewing needs 1 brewable plant per batch.")
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[brew]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=fail), \
                    mock.patch.object(
                        Planner, "_verify_postcondition",
                        return_value=Verdict(
                            "fail",
                            "expected 3 new brew job(s) on building "
                            "#8 (job_type 211, reaction "
                            "BREW_DRINK_FROM_PLANT), but matching "
                            "jobs went 0 -> 0 (delta 0)")) as mock_verify, \
                    mock.patch.object(
                        Planner, "_collect_batch_state",
                        return_value={"stocks": {}}) as mock_collect:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            mock_verify.assert_not_called()
            # Throughput step A: a failed action never joins the
            # batch, so no end-of-tick collect runs either.
            mock_collect.assert_not_called()
            self.assertEqual(records[0]["status"], "failed")
            self.assertEqual(records[0]["ok"], False)
            self.assertIn("material shortage", records[0]["result"])
            self.assertIn("gather plants", records[0]["result"])
            self.assertNotIn("postcondition failed",
                             records[0]["result"])
            self.assertEqual(
                self._postcondition_events(planner.journal), [])
            self.assertIn("drink:brew", planner._last_failure)
            planner.journal.close()

    def test_tick_transport_failure_skips_postcondition(self):
        # VG-47 tradeoff, pinned: a transport failure is an
        # unknown outcome, so there is no claimed effect to
        # verify either — no postcondition event, and no backoff
        # (the next tick re-reads and retries; the loop detector
        # is the backstop for one that keeps failing).
        from dfagent_harness.postcondition import Verdict
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            brew = self._brew()
            fail = self._fail_act("read refused", "transport")
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[brew]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=fail), \
                    mock.patch.object(
                        Planner, "_verify_postcondition",
                        return_value=Verdict(
                            "fail", "no jobs")) as mock_verify, \
                    mock.patch.object(
                        Planner, "_collect_batch_state",
                        return_value={"stocks": {}}) as mock_collect:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            mock_verify.assert_not_called()
            mock_collect.assert_not_called()
            self.assertEqual(records[0]["status"], "failed")
            self.assertEqual(records[0]["ok"], False)
            self.assertEqual(
                self._postcondition_events(planner.journal), [])
            self.assertNotIn("drink:brew", planner._last_failure)
            planner.journal.close()

    def test_tick_no_lock_skips_verification(self):
        # No RPC lock (standalone/test use): verification is
        # skipped, never an unsafe read, and the action's own ok
        # stands.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            brew = self._brew()
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[brew]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()):
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            self.assertEqual(records[0]["status"], "executed")
            self.assertEqual(records[0]["ok"], True)
            journal.close()


class StressWiringTests(unittest.TestCase):
    """LP-stress wiring: the planner acts on stress (module tests
    in tests/test_stress.py cover stress.py alone; these cover
    the wiring points in planner.py)."""

    def _set_citizens(self, state, specs):
        """specs: (id, name, profession, idle, labors, category)."""
        # Wood above the reserve floor (wood-supply): isolate
        # the stress ranking from the wood rule's toggles.
        _set_stock(state, wood_units=20)
        state["units"]["citizens"] = [
            {"id": i, "name": n, "profession": p, "idle": idle,
             "labors": labors,
             "stress": {"level": 0, "category": cat}}
            for i, n, p, idle, labors, cat in specs]

    def _dig_site(self):
        return {"stairs": (97, 97, 175), "surface_z": 175}

    def _deep_site(self):
        return {"stairs": (97, 97, 175),
                "room": (93, 93, 174, 99, 99, 174),
                "deep_xy": (96, 96), "surface_z": 175,
                "deep": True, "deep_stage": None}

    def _breaking_miner_state(self):
        """Fixture state with only Udil holding MINE, at breaking
        point (the live Logem shape: stress 99994, category 0)."""
        state = load_state()
        for c in state["units"]["citizens"]:
            if "MINE" in (c.get("labors") or []):
                c["stress"] = {"level": 99994, "category": 0}
        return state

    def _planner(self, tmp):
        journal = Journal(Path(tmp) / "j.db")
        return Planner(client=object(), journal=journal,
                       backoff_s=60.0, max_actions_per_tick=1)

    # -- 1b/1c: stress-aware ranking -------------------------------
    def test_1b_breaking_idle_loses_to_busy_content(self):
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Logem", "Planter", True, [], 0),   # breaking, idle
            (2, "Calm", "Peasant", False, [], 3),   # content, busy
        ])
        toggles = [d for d in decide(state)
                   if d.action == "labor_toggle"]
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["unit"], 2)

    def test_1b_silent_when_only_a_breaking_dwarf_exists(self):
        state = load_state()
        _set_stock(state, drink_units=0, food_units=0)
        self._set_citizens(state, [
            (1, "Logem", "Planter", True, [], 0),
        ])
        toggles = [d for d in decide(state)
                   if d.action == "labor_toggle"]
        self.assertEqual(toggles, [])

    def test_1c_breaking_idle_loses_to_busy_content(self):
        state = load_state()
        self._set_citizens(state, [
            (1, "Logem", "Planter", True, [], 0),
            (2, "Calm", "Peasant", False, [], 3),
        ])
        toggles = [d for d in decide(state, dig_site=self._dig_site())
                   if d.action == "labor_toggle"
                   and d.kwargs.get("labor") == "MINE"]
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["unit"], 2)

    # -- dig gate ----------------------------------------------------
    def test_dig_held_when_only_miner_breaking(self):
        state = self._breaking_miner_state()
        decisions = decide(state, dig_site=self._dig_site())
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])
        held = [d for d in decisions
                if d.goal_key == "expansion:dig:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")
        self.assertIn("at breaking point", held[0].reason)
        self.assertIn("Udil", held[0].reason)

    def test_dig_held_when_only_miner_insane_at_category_two(self):
        # LP-21, VG-49 values: the sole MINE holder is Raving
        # at category 2 — able on stress, unable on sanity.
        # Before the fix dig_allowed() counted him and the dig
        # was proposed to a dwarf who takes no orders; the
        # hold reason names the mood, never the category.
        state = load_state()
        for c in state["units"]["citizens"]:
            if "MINE" in (c.get("labors") or []):
                c["mood"] = 6
                c["mood_name"] = "Raving"
                c["stress"] = {"level": 50000, "category": 2}
        decisions = decide(state, dig_site=self._dig_site())
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])
        held = [d for d in decisions
                if d.goal_key == "expansion:dig:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")
        self.assertIn("Raving", held[0].reason)
        self.assertIn("insane", held[0].reason)
        self.assertIn("Udil", held[0].reason)
        self.assertNotIn("stress category 2", held[0].reason)

    def test_deep_dig_held_when_only_miner_breaking(self):
        state = self._breaking_miner_state()
        decisions = decide(state, dig_site=self._deep_site())
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])
        self.assertEqual(len([d for d in decisions
                              if d.goal_key == "expansion:dig:held"]),
                         1)

    def test_dig_proceeds_when_miner_able(self):
        state = load_state()
        decisions = decide(state, dig_site=self._dig_site())
        digs = [d for d in decisions
                if d.action == "dig_to_completion"]
        self.assertEqual(len(digs), 1)
        self.assertEqual(digs[0].goal_key, "expansion:dig")
        self.assertFalse([d for d in decisions
                          if d.goal_key == "expansion:dig:held"])

    def test_dig_held_when_no_pick_in_fort(self):
        # 2026-12-02 (Udibendok): with no pick in the fort at all
        # the dig rule logs a hold instead of burning a 180 s
        # completion wait on a job no miner can ever claim.
        state = load_state()
        state["items"]["picks"] = {
            "in_play": 0, "on_ground": 0, "held_by_citizen": 0,
            "forbidden": 0}
        decisions = decide(state, dig_site=self._dig_site())
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])
        held = [d for d in decisions
                if d.goal_key == "expansion:dig:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")
        self.assertIn("no pick", held[0].reason)

    def test_dig_proceeds_when_picks_exist_but_none_held(self):
        # The rule-level hold fires only for no pick in the fort
        # at all. Picks on the ground (the live Udibendok shape)
        # still let the dig run: the action-level claim watch
        # owns that case and fails fast with the recognized
        # reason if no miner claims the job.
        state = load_state()
        state["items"]["picks"] = {
            "in_play": 3, "on_ground": 1, "held_by_citizen": 0,
            "forbidden": 1}
        decisions = decide(state, dig_site=self._dig_site())
        digs = [d for d in decisions
                if d.action == "dig_to_completion"]
        self.assertEqual(len(digs), 1)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "expansion:dig:held"])

    def test_dig_proceeds_when_picks_unknown(self):
        # A collect predating the picks key (the fixture) must not
        # hold the dig: unknown is not "no pick".
        state = load_state()
        self.assertNotIn("picks", state["items"])
        decisions = decide(state, dig_site=self._dig_site())
        digs = [d for d in decisions
                if d.action == "dig_to_completion"]
        self.assertEqual(len(digs), 1)

    # -- stress-cause failure block ----------------------------------
    def test_block_records_stress_cause_for_breaking_miner(self):
        # The live shape: one citizen, the breaking miner. (With
        # calm citizens who could take MINE the block clears by
        # design — the dig could go to them — so the hold case
        # needs the single-miner state, not the 7-citizen fixture.)
        state = load_state()
        self._set_citizens(state, [
            (5073, "Logem", "Planter", True, ["MINE"], 0),
        ])
        citizens = state["units"]["citizens"]
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._block(
                "dig_to_completion", "expansion:dig",
                {"box": [97, 97, 174, 97, 97, 174]},
                "", tick=100, citizens=citizens)
            rec = planner._failed[("dig_to_completion", "expansion:dig",
                                   (97, 97, 174, 97, 97, 174))]
            self.assertIn("at breaking point", rec["reason"])
            self.assertIn("Logem", rec["reason"])
            # Holds while the miner is breaking...
            self.assertTrue(planner._cause_still_holds(
                rec, state, None, action="dig_to_completion"))
            # ...clears when he recovers to category 2.
            citizens[0]["stress"] = {"level": 5000, "category": 2}
            self.assertFalse(planner._cause_still_holds(
                rec, state, None, action="dig_to_completion"))
            planner.journal.close()

    def test_calm_child_does_not_clear_dig_block(self):
        state = load_state()
        self._set_citizens(state, [
            (5073, "Logem", "Planter", True, ["MINE"], 0),
            (999, "Atîs", "Dwarven Child", True, [], 3),
        ])
        citizens = state["units"]["citizens"]
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._block(
                "dig_to_completion", "expansion:dig",
                {"box": [97, 97, 174, 97, 97, 174]},
                "", tick=100, citizens=citizens)
            rec = planner._failed[("dig_to_completion", "expansion:dig",
                                   (97, 97, 174, 97, 97, 174))]
            self.assertTrue(planner._cause_still_holds(
                rec, state, None, action="dig_to_completion"))
            planner.journal.close()

    def test_block_records_stress_cause_for_labor_toggle(self):
        state = load_state()
        self._set_citizens(state, [
            (5073, "Logem", "Planter", True, ["MINE"], 0),
        ])
        citizens = state["units"]["citizens"]
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._block(
                "labor_toggle", "labor:MINE:5073",
                {"unit": 5073, "labor": "MINE", "on": True},
                "", tick=100, citizens=citizens)
            rec = planner._failed[("labor_toggle", "labor:MINE:5073", ())]
            self.assertIn("Logem", rec["reason"])
            self.assertIn("at breaking point", rec["reason"])
            planner.journal.close()

    def test_block_keeps_known_reason_from_breaking_dwarf(self):
        state = self._breaking_miner_state()
        citizens = state["units"]["citizens"]
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._block(
                "dig_to_completion", "expansion:dig",
                {"box": [97, 97, 174, 97, 97, 174]},
                "site not free", tick=100, citizens=citizens)
            rec = planner._failed[("dig_to_completion", "expansion:dig",
                                   (97, 97, 174, 97, 97, 174))]
            self.assertEqual(rec["reason"], "site not free")
            planner.journal.close()

    def test_loop_warnings_name_stress_unblock(self):
        state = self._breaking_miner_state()
        citizens = state["units"]["citizens"]
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._block(
                "dig_to_completion", "expansion:dig",
                {"box": [97, 97, 174, 97, 97, 174]},
                "", tick=100, citizens=citizens)
            warnings = planner.loop_warnings()
            self.assertEqual(len(warnings), 1)
            self.assertIn("category >= 2",
                          warnings[0]["suggestion"])
            planner.journal.close()


class DecideDepotTests(unittest.TestCase):
    """Depot rule: a buildable plan from the daemon's derivation
    proposes build_depot at the plan's site, lowest priority.
    Anything else is silence — never a guessed site."""

    def _plan(self, **over):
        plan = {"buildable": True,
                "site": {"pos": [40, 40, 175],
                         "wagon_path_length": 37},
                "material": {"stock": "stone_units",
                             "job_type": "masonry"},
                "summary": "buildable at (40, 40, 175)"}
        plan.update(over)
        return plan

    def _depot_decisions(self, state, plan):
        return [d for d in decide(state, depot_plan=plan)
                if d.goal_key == "trade:depot"]

    def test_buildable_plan_proposes_build_depot(self):
        state = load_state()
        found = self._depot_decisions(state, self._plan())
        self.assertEqual(len(found), 1)
        d = found[0]
        self.assertEqual(d.action, "build_depot")
        self.assertEqual(d.kwargs["pos"], [40, 40, 175])
        self.assertEqual(d.kwargs["material"], "stone_units")
        self.assertEqual(d.priority, 5)
        self.assertIn("wagon path 37", d.reason)

    def test_refused_plan_is_silence(self):
        state = load_state()
        plan = self._plan(buildable=False, site=None, material=None,
                          summary="no legal site")
        self.assertEqual(self._depot_decisions(state, plan), [])

    def test_no_plan_is_silence(self):
        state = load_state()
        self.assertEqual(self._depot_decisions(state, None), [])

    def test_existing_depot_is_silence(self):
        state = load_state()
        _add_building(state, "TradeDepot", bid=12)
        self.assertEqual(
            self._depot_decisions(state, self._plan()), [])

    def test_malformed_plan_is_silence(self):
        state = load_state()
        # Buildable flag but no usable site/material: no decision,
        # never a guessed build.
        for bad in (self._plan(site=None),
                    self._plan(site={"pos": [40, 40]}),
                    self._plan(site={"pos": [40, 40, True]}),
                    self._plan(material=None),
                    self._plan(material={"stock": ""}),
                    self._plan(site={"pos": "40,40,175"})):
            with self.subTest(bad=bad):
                self.assertEqual(self._depot_decisions(state, bad), [])

    def test_missing_buildings_section_is_silence(self):
        # A failed collect must not make the planner build a depot
        # it cannot see the buildings of (the has_b guard).
        state = load_state()
        del state["buildings"]
        self.assertEqual(
            self._depot_decisions(state, self._plan()), [])


class DecideBrokerTests(unittest.TestCase):
    """Broker rule (R2-5): a built depot with no broker appoints
    one. ui.appoint_noble always supported "broker"; no rule
    proposed it, so the trade route dead-ended at "broker: none
    appointed". Every other shape is silence."""

    def _broker_decisions(self, state, broker):
        return [d for d in decide(state, broker=broker)
                if d.goal_key == "nobles:broker"]

    def _depot_state(self):
        state = load_state()
        _add_building(state, "TradeDepot", bid=12)
        return state

    def test_depot_no_broker_appoints_first_sane(self):
        state = self._depot_state()
        found = self._broker_decisions(state, False)
        self.assertEqual(len(found), 1)
        d = found[0]
        self.assertEqual(d.action, "ui:appoint_noble")
        self.assertEqual(d.kwargs["position"], "broker")
        self.assertEqual(d.kwargs["unit_id"],
                         state["units"]["citizens"][0]["id"])
        self.assertEqual(d.priority, 3)

    def test_no_depot_is_silence(self):
        # Nothing to trade at yet: no appoint.
        self.assertEqual(
            self._broker_decisions(load_state(), False), [])

    def test_broker_present_or_unknown_is_silence(self):
        state = self._depot_state()
        for broker in (True, None):
            with self.subTest(broker=broker):
                self.assertEqual(
                    self._broker_decisions(state, broker), [])

    def test_missing_buildings_section_is_silence(self):
        state = self._depot_state()
        del state["buildings"]
        self.assertEqual(self._broker_decisions(state, False), [])

    def test_insane_first_citizen_skipped(self):
        state = self._depot_state()
        first = state["units"]["citizens"][0]
        first["mood"] = 5
        first["mood_name"] = "Melancholy"
        found = self._broker_decisions(state, False)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].kwargs["unit_id"],
                         state["units"]["citizens"][1]["id"])

    def test_all_insane_is_silence(self):
        state = self._depot_state()
        for c in state["units"]["citizens"]:
            c["mood"] = 6
            c["mood_name"] = "Raving"
        self.assertEqual(self._broker_decisions(state, False), [])

    def test_net_appoints_broker_on_model_tick(self):
        # The safety net carries rule 3b like rule 3: a caravan
        # window does not wait for a rule tick.
        state = self._depot_state()
        net = _safety_net_decisions(state, None, None, [],
                                    broker=False)
        appts = [d for d in net if d.goal_key == "nobles:broker"]
        self.assertEqual(len(appts), 1)
        self.assertEqual(appts[0].kwargs["position"], "broker")
        self.assertEqual(appts[0].decider, "rule")
        self.assertEqual(appts[0].fallback_reason,
                         SAFETY_NET_REASON)

    def test_net_broker_gates(self):
        state = self._depot_state()
        for kw in ({"broker": True}, {"broker": None},
                   {"broker": False,
                    "blocked": frozenset({"nobles:broker"})}):
            with self.subTest(kw=kw):
                net = _safety_net_decisions(state, None, None, [],
                                            **kw)
                self.assertFalse(
                    [d for d in net
                     if d.goal_key == "nobles:broker"])
        # No depot: the net is silent too.
        net = _safety_net_decisions(load_state(), None, None, [],
                                    broker=False)
        self.assertFalse([d for d in net
                          if d.goal_key == "nobles:broker"])


def _eat_state(hunger=35000, job=None, jobs=None, food=45,
               sole=False):
    """Athelunol fixture with citizen 0 hungry mid-job (VG-23).

    The fixture's stocks predate edible_raw, so eat_now falls back
    to the legacy food total (45) — food is in stock. ``sole``
    keeps only citizen 0 (the live Logem shape)."""
    state = load_state()
    _set_stock(state, food_units=food)
    if sole:
        state["units"]["citizens"] = state["units"]["citizens"][:1]
    citizen = state["units"]["citizens"][0]
    citizen["counters"]["hunger"] = hunger
    citizen["job"] = job
    citizen["idle"] = job is None
    state["jobs"]["list"] = list(jobs or [])
    state["jobs"]["count"] = len(state["jobs"]["list"])
    return state


def _pickup_job_state(job_id=5754, suspend=False):
    return {"id": job_id, "type": "PickupEquipment",
            "pos": [29, 22, 180], "suspend": suspend}


class DecideEatBoundaryTests(unittest.TestCase):
    """VG-23 rule 1e through decide(): a hungry dwarf mid-
    PickupEquipment gets his job suspended so the Eat check can
    fire at the next boundary; a fed dwarf gets his job resumed."""

    def test_suspends_hungry_sole_citizen_mid_pickup(self):
        state = _eat_state(
            job={"type": "PickupEquipment", "id": 5754,
                 "pos": [29, 22, 180]},
            jobs=[_pickup_job_state()], sole=True)
        got = [d for d in decide(state, manager=True, sites=_sites())
               if d.action == "suspend_job"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].kwargs,
                         {"job_id": 5754, "unit": 15196})
        self.assertEqual(got[0].priority, 1)
        self.assertEqual(got[0].goal_key, "needs:eat-suspend:15196")

    def test_suspends_hungry_sole_citizen_mid_gather(self):
        # VG-29: rule 1e fires on GatherPlants too — the widened
        # allowlist reaches decide(), at the live hunger 32091
        # (Logem on GatherPlants #5816).
        state = _eat_state(
            hunger=32091,
            job={"type": "GatherPlants", "id": 5816,
                 "pos": [1, 2, 3]},
            jobs=[{"id": 5816, "type": "GatherPlants",
                   "pos": [1, 2, 3], "suspend": False}], sole=True)
        got = [d for d in decide(state, manager=True, sites=_sites())
               if d.action == "suspend_job"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].kwargs,
                         {"job_id": 5816, "unit": 15196})
        self.assertEqual(got[0].priority, 1)
        self.assertEqual(got[0].goal_key, "needs:eat-suspend:15196")

    def test_no_suspend_when_fed(self):
        state = _eat_state(
            hunger=1019,
            job={"type": "PickupEquipment", "id": 5754,
                 "pos": [29, 22, 180]},
            jobs=[_pickup_job_state()], sole=True)
        self.assertEqual(
            [d for d in decide(state, manager=True, sites=_sites())
             if d.action == "suspend_job"], [])

    def test_no_suspend_when_last_dwarf_insane(self):
        # Rule 1d2 replaces every survival rule for the last dwarf
        # insane: food cannot save a dwarf who will not eat.
        state = _eat_state(
            job={"type": "PickupEquipment", "id": 5754,
                 "pos": [29, 22, 180]},
            jobs=[_pickup_job_state()], sole=True)
        citizen = state["units"]["citizens"][0]
        citizen["mood"] = 7
        citizen["mood_name"] = "Berserk"
        self.assertEqual(
            [d for d in decide(state, manager=True, sites=_sites())
             if d.action == "suspend_job"], [])

    def test_no_suspend_without_food(self):
        state = _eat_state(
            job={"type": "PickupEquipment", "id": 5754,
                 "pos": [29, 22, 180]},
            jobs=[_pickup_job_state()], sole=True, food=0)
        self.assertEqual(
            [d for d in decide(state, manager=True, sites=_sites())
             if d.action == "suspend_job"], [])

    def test_resume_through_decide(self):
        state = _eat_state(
            hunger=1019, job=None,
            jobs=[_pickup_job_state(suspend=True)], sole=True)
        got = [d for d in decide(
            state, manager=True, sites=_sites(),
            eat_suspended={15196: 5754})
            if d.action == "resume_job"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].kwargs,
                         {"job_id": 5754, "unit": 15196})
        self.assertEqual(got[0].goal_key, "needs:eat-resume:15196")

    def test_no_resume_without_map(self):
        # Without the Planner's record, decide() cannot tell our
        # suspension from the game's — no resume decision.
        state = _eat_state(
            hunger=1019, job=None,
            jobs=[_pickup_job_state(suspend=True)], sole=True)
        self.assertEqual(
            [d for d in decide(state, manager=True, sites=_sites())
             if d.action == "resume_job"], [])

    def test_resume_all_through_decide(self):
        # Two suspended jobs for one fed dwarf: decide() emits
        # one resume decision per job (same goal key).
        state = _eat_state(
            hunger=1019, job=None,
            jobs=[_pickup_job_state(5754, suspend=True),
                  _pickup_job_state(5756, suspend=True)], sole=True)
        got = [d for d in decide(
            state, manager=True, sites=_sites(),
            eat_suspended={15196: {5754, 5756}})
            if d.action == "resume_job"]
        self.assertEqual(len(got), 2)
        self.assertEqual({d.kwargs["job_id"] for d in got},
                         {5754, 5756})
        self.assertTrue(all(d.goal_key == "needs:eat-resume:15196"
                            for d in got))


def _construction_job_state(job_id=6001, suspend=False):
    # The pending construction job for the craftsdwarf's workshop
    # _add_building places (center [89, 86, 42]).
    return {"id": job_id, "type": "ConstructBuilding",
            "pos": [89, 86, 42], "suspend": suspend}


_UNSET = object()


def _construction_state(hunger=1019, job=_UNSET, jobs=None,
                        labors=None, stage=0, subtype="Craftsdwarfs"):
    """Athelunol fixture, sole citizen fed, with a craftsdwarf's
    workshop under construction (VG-34 live shape). The citizen
    holds WOOD_CRAFT by default — the live-grounded construction
    labor for craftsdwarf (workshop-construction-labors-map,
    2026-12-06, proof/workshop-construction-labors-map/PROOF.md:
    phase A expired unclaimed 3255 ticks with all four craft
    labors off on all 9 holders; phase B Bembul #13525 claimed
    in 477 ticks, built stage 3 in 4455 ticks) — so rule 1e2's
    holder-first scoping finds him able. Hunger is fed (1019)
    so rule 1e stays silent and only rule 1e2 can suspend.
    ``subtype`` swaps the pending workshop's kind (e.g. "Still"
    for a genuinely unmapped VG-55 kind); the construction job
    pos [89, 86, 42] is the building center either way."""
    if job is _UNSET:
        job = {"type": "PickupEquipment", "id": 5754,
               "pos": [29, 22, 180]}
    if jobs is None:
        jobs = [_pickup_job_state(), _construction_job_state()]
    state = _eat_state(hunger=hunger, job=job, jobs=jobs, sole=True)
    citizen = state["units"]["citizens"][0]
    citizen["labors"] = list(labors) if labors is not None else [
        "MINE", "HAUL_STONE", "CARPENTER", "WOOD_CRAFT"]
    _add_building(state, "Workshop", subtype, bid=22)
    building = state["buildings"]["list"][-1]
    building["construction_stage"] = stage
    building["jobs"] = 1 if stage == 0 else 0
    return state


class DecideConstructionBoundaryTests(unittest.TestCase):
    """VG-34 rule 1e2 through decide(): a fed dwarf
    mid-PickupEquipment gets his job suspended so he can take a
    pending workshop construction job; the job resumes once the
    construction clears."""

    def test_suspends_fed_sole_citizen_mid_pickup(self):
        state = _construction_state()
        got = [d for d in decide(state, manager=True, sites=_sites())
               if d.action == "suspend_job"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].kwargs,
                         {"job_id": 5754, "unit": 15196})
        self.assertEqual(got[0].priority, 2)
        self.assertEqual(got[0].goal_key,
                         "needs:construction-suspend:15196")

    def test_hungry_eat_rule_wins_the_dedup(self):
        # Hunger 35000: rule 1e and rule 1e2 both want to suspend
        # the same job with the same kwargs — the sort-then-dedup
        # keeps the eat copy (priority 1, earlier), so exactly one
        # suspend fires and it records in the eat map, not the
        # construction map.
        state = _construction_state(hunger=35000)
        got = [d for d in decide(state, manager=True, sites=_sites())
               if d.action == "suspend_job"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].goal_key, "needs:eat-suspend:15196")

    def test_no_suspend_when_idle(self):
        state = _construction_state(job=None)
        self.assertEqual(
            [d for d in decide(state, manager=True, sites=_sites())
             if d.action == "suspend_job"], [])

    def test_suspends_without_construction_labor(self):
        # VG-55, genuinely unmapped kind: the still was built by
        # a labor-less dwarf live (workshop-construction-labors-
        # map, 2026-12-06, PROOF.md: Cog #5075 built still #45
        # with no BREWER, stage 3 in 2747 ticks), so a sole
        # citizen without any construction labor is suspended
        # all the same — for an unmapped kind the rule suspends
        # whoever is on the long job. (The old shape used the
        # craftsdwarf workshop here; craftsdwarf is now mapped
        # to WOOD_CRAFT, so that shape no longer fires.)
        state = _construction_state(
            labors=["MINE", "HAUL_STONE"], subtype="Still")
        got = [d for d in decide(state, manager=True, sites=_sites())
               if d.action == "suspend_job"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].kwargs,
                         {"job_id": 5754, "unit": 15196})

    def test_no_suspend_when_last_dwarf_insane(self):
        state = _construction_state()
        citizen = state["units"]["citizens"][0]
        citizen["mood"] = 7
        citizen["mood_name"] = "Berserk"
        self.assertEqual(
            [d for d in decide(state, manager=True, sites=_sites())
             if d.action == "suspend_job"], [])

    def test_no_suspend_when_workshop_built(self):
        # Stage 3: the construction finished, so no pending job
        # exists and nothing is suspended (the jobs list carries
        # no ConstructBuilding job either).
        state = _construction_state(
            jobs=[_pickup_job_state()], stage=3)
        self.assertEqual(
            [d for d in decide(state, manager=True, sites=_sites())
             if d.action == "suspend_job"], [])

    def test_resume_through_decide(self):
        state = _construction_state(
            job=None, jobs=[_pickup_job_state(suspend=True)],
            stage=3)
        got = [d for d in decide(
            state, manager=True, sites=_sites(),
            construction_suspended={15196: 5754})
            if d.action == "resume_job"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].kwargs,
                         {"job_id": 5754, "unit": 15196})
        self.assertEqual(got[0].goal_key,
                         "needs:construction-resume:15196")

    def test_no_resume_while_construction_pending(self):
        state = _construction_state(
            job=None, jobs=[_pickup_job_state(suspend=True),
                            _construction_job_state()])
        self.assertEqual(
            [d for d in decide(
                state, manager=True, sites=_sites(),
                construction_suspended={15196: 5754})
             if d.action == "resume_job"], [])

    def test_no_resume_without_map(self):
        # Without the Planner's record, decide() cannot tell our
        # suspension from the game's — no resume decision.
        state = _construction_state(
            job=None, jobs=[_pickup_job_state(suspend=True)],
            stage=3)
        self.assertEqual(
            [d for d in decide(state, manager=True, sites=_sites())
             if d.action == "resume_job"], [])

    def test_re_suspends_new_job_through_decide(self):
        # VG-35 live shape: #5754 already suspended for the
        # construction, the dwarf took NEW PickupEquipment #5756
        # at the boundary — rule 1e2 suspends #5756 too. Both
        # map shapes read (legacy int, VG-35 set).
        for cmap in ({15196: 5754}, {15196: {5754}}):
            with self.subTest(cmap=cmap):
                state = _construction_state(
                    job={"type": "PickupEquipment", "id": 5756,
                         "pos": [29, 22, 180]},
                    jobs=[_pickup_job_state(5754, suspend=True),
                          _pickup_job_state(5756),
                          _construction_job_state()])
                got = [d for d in decide(
                    state, manager=True, sites=_sites(),
                    construction_suspended=cmap)
                    if d.action == "suspend_job"]
                self.assertEqual(len(got), 1)
                self.assertEqual(got[0].kwargs,
                                 {"job_id": 5756, "unit": 15196})
                self.assertEqual(got[0].goal_key,
                                 "needs:construction-suspend:15196")

    def test_resumes_all_suspended_jobs_through_decide(self):
        # VG-35: when the construction clears, every suspended
        # job gets its resume — none lost.
        state = _construction_state(
            job=None,
            jobs=[_pickup_job_state(5754, suspend=True),
                  _pickup_job_state(5756, suspend=True)],
            stage=3)
        got = [d for d in decide(
            state, manager=True, sites=_sites(),
            construction_suspended={15196: {5754, 5756}})
            if d.action == "resume_job"]
        self.assertEqual(len(got), 2)
        self.assertEqual({d.kwargs["job_id"] for d in got},
                         {5754, 5756})
        self.assertTrue(all(
            d.goal_key == "needs:construction-resume:15196"
            for d in got))


class DecideConstructionGatherGateTests(unittest.TestCase):
    """VG-35 gather gate through decide(): while a workshop
    construction is pending and the sole sane citizen is the
    only worker, no new designate_gather decision goes out — the
    planner stops refilling the competing-job pool. A fort with
    another sane citizen or no pending construction keeps
    gathering; brew/cook queueing is never gated. VG-55: the
    "sole able" is the sole sane citizen, not a labor-holder —
    a sole citizen without the labor is the builder too, so the
    gate protects him as well."""

    def _gather_state(self, **kw):
        # Sole fed citizen, craftsdwarf's workshop
        # under construction, drink critical (0u), a Still, no
        # brewable plants — rule 2 would gather for brewing.
        state = _construction_state(**kw)
        _set_stock(state, drink_units=0)
        state["stocks"]["by_material"] = [
            e for e in state["stocks"]["by_material"]
            if e.get("type") != "PLANT"]
        _add_building(state, "Workshop", "Still", bid=10)
        return state

    def _gathers(self, state, **kw):
        return [d for d in decide(
            state, manager=True, sites=_sites(),
            gather_box=(70, 87, 175, 92, 98, 175), **kw)
            if d.action == "designate_gather"]

    def test_gate_drops_drink_gather_when_sole_able_citizen(self):
        self.assertEqual(self._gathers(self._gather_state()), [])

    def test_gather_fires_without_pending_construction(self):
        # Same stocks, but the construction job is gone (the
        # workshop is built): the gate has nothing to protect.
        state = self._gather_state(
            jobs=[_pickup_job_state()], stage=3)
        got = self._gathers(state)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].goal_key, "drink:gather")

    def test_gather_fires_with_two_sane_citizens(self):
        # A second sane citizen (no construction labor, idle)
        # means the builder is not the only worker: gathering
        # resumes — the other dwarf does it while he builds.
        state = self._gather_state()
        citizen = state["units"]["citizens"][0]
        other = dict(citizen)
        other["id"] = 15197
        other["name"] = "Second"
        other["job"] = None
        other["labors"] = ["MINE"]
        state["units"]["citizens"].append(other)
        got = self._gathers(state)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].goal_key, "drink:gather")

    def test_gate_drops_gather_when_sole_citizen_lacks_labor(self):
        # VG-55: the sole citizen can build without the labor —
        # any idle dwarf takes a ConstructBuilding job — so the
        # gate's "sole able" is the sole sane citizen, and
        # gathering stops for him too.
        state = self._gather_state(labors=["MINE", "HAUL_STONE"])
        got = self._gathers(state)
        self.assertEqual(got, [])

    def test_gate_drops_food_gather_too(self):
        # Rule 2b's food gather (no kitchen, edible food
        # critical) is gated the same way as the drink gather.
        state = _construction_state()
        _set_stock(state, food_units=0)
        got = self._gathers(state)
        self.assertEqual(got, [])

    def test_brew_is_not_gated(self):
        # Brewable plants in stock + an idle Still: the brew
        # queue_job still fires while the construction is
        # pending — the gate drops only designate_gather. The
        # sole citizen holds BREWER here: with no brewer the
        # held-brew cap (stuck-brew-jobs) affords 0 brews, so
        # the control needs a brewer to test the gate at all.
        state = _construction_state(
            labors=["MINE", "HAUL_STONE", "CARPENTER", "WOOD_CRAFT",
                    "BREWER"])
        _set_stock(state, drink_units=0)
        _add_building(state, "Workshop", "Still", bid=10)
        got = [d for d in decide(state, manager=True,
                                 sites=_sites())
               if d.goal_key == "drink:brew"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].action, "queue_job")
        self.assertEqual(got[0].kwargs["job"], "brew")


class DecideGatherBacklogGateTests(unittest.TestCase):
    """LP-26 Run B gather backlog gate through decide(): while
    GATHER_BACKLOG_CAP or more GatherPlants jobs are already
    queued, no new designate_gather goes out from any rule — the
    queue drains before more work joins it. Live 2026-12-02: 220
    queued (182 duplicates on 13 shrubs) while the planner kept
    designating the same box. queue_job brew/cook are never gated,
    and a missing jobs section leaves the gate open."""

    def _gather_jobs(self, n):
        return [{"id": 9000 + i, "type": "GatherPlants",
                 "pos": [40 + i, 113, 50]} for i in range(n)]

    def _gathers(self, state, **kw):
        return [d for d in decide(
            state, manager=True, sites=_sites(),
            gather_box=(70, 87, 175, 92, 98, 175), **kw)
            if d.action == "designate_gather"]

    def test_gate_drops_drink_gather_with_backlog(self):
        state = _construction_state(
            jobs=[_pickup_job_state()], stage=3)
        _set_stock(state, drink_units=0)
        state["stocks"]["by_material"] = [
            e for e in state["stocks"]["by_material"]
            if e.get("type") != "PLANT"]
        _add_building(state, "Workshop", "Still", bid=10)
        state["jobs"]["list"] = self._gather_jobs(20)
        self.assertEqual(self._gathers(state), [])

    def test_gather_fires_below_backlog_cap(self):
        state = _construction_state(
            jobs=[_pickup_job_state()], stage=3)
        _set_stock(state, drink_units=0)
        state["stocks"]["by_material"] = [
            e for e in state["stocks"]["by_material"]
            if e.get("type") != "PLANT"]
        _add_building(state, "Workshop", "Still", bid=10)
        state["jobs"]["list"] = self._gather_jobs(19)
        got = self._gathers(state)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].goal_key, "drink:gather")

    def test_gate_open_without_jobs_section(self):
        # No jobs section: the count reads 0 (fail open toward
        # gathering — missing data must not starve the fort).
        state = _construction_state(
            jobs=[_pickup_job_state()], stage=3)
        _set_stock(state, drink_units=0)
        state["stocks"]["by_material"] = [
            e for e in state["stocks"]["by_material"]
            if e.get("type") != "PLANT"]
        _add_building(state, "Workshop", "Still", bid=10)
        del state["jobs"]
        got = self._gathers(state)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].goal_key, "drink:gather")

    def test_brew_is_not_gated(self):
        # 20 GatherPlants queued and a construction pending: the
        # brew queue_job still fires — the gate drops only
        # designate_gather. The sole citizen holds BREWER here:
        # with no brewer the held-brew cap (stuck-brew-jobs)
        # affords 0 brews, so the control needs a brewer to test
        # the gate at all.
        state = _construction_state(
            labors=["MINE", "HAUL_STONE", "CARPENTER", "WOOD_CRAFT",
                    "BREWER"])
        _set_stock(state, drink_units=0)
        _add_building(state, "Workshop", "Still", bid=10)
        state["jobs"]["list"] = (state["jobs"]["list"]
                                 + self._gather_jobs(20))
        got = [d for d in decide(state, manager=True,
                                 sites=_sites())
               if d.goal_key == "drink:brew"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].action, "queue_job")
        self.assertEqual(got[0].kwargs["job"], "brew")


class DecideSuspendedConstructionTests(unittest.TestCase):
    """VG-35b rule 1e3 through decide(): a construction the GAME
    suspended is a visible blocked decision (once per suspension),
    never a blind resume — a resume fires only for a job the
    reachability probe says a path exists to again."""

    def _suspended_state(self, **kw):
        # The VG-34 construction state, but the game suspended
        # the construction job itself (#6001 at workshop #22).
        jobs = kw.pop("jobs", None)
        if jobs is None:
            jobs = [_pickup_job_state(),
                    _construction_job_state(suspend=True)]
        return _construction_state(jobs=jobs, **kw)

    def _blocked(self, state, **kw):
        return [d for d in decide(state, manager=True,
                                  sites=_sites(), **kw)
                if d.goal_key.startswith(
                    "needs:construction-suspended-blocked:")]

    def test_logs_blocked_once_per_suspension(self):
        state = self._suspended_state()
        got = self._blocked(state)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].action, "log")
        self.assertEqual(got[0].priority, 2)
        self.assertEqual(got[0].domain, "needs")
        self.assertEqual(got[0].goal_key,
                         "needs:construction-suspended-blocked:6001")
        self.assertEqual(got[0].kwargs["job_id"], 6001)
        self.assertEqual(got[0].kwargs["building_id"], 22)
        self.assertEqual(got[0].kwargs["pos"], [89, 86, 42])
        self.assertIn("Could not find path", got[0].reason)
        self.assertIn("construction job 6001 suspended",
                      got[0].decision)

    def test_no_log_when_already_logged(self):
        state = self._suspended_state()
        got = self._blocked(
            state, logged_suspended_constructions={6001})
        self.assertEqual(got, [])

    def test_no_log_when_construction_unsuspended(self):
        # The normal VG-34 shape: rule 1e2 suspends instead, and
        # 1e3 has nothing to say.
        state = _construction_state()
        self.assertEqual(self._blocked(state), [])
        self.assertEqual(
            len([d for d in decide(state, manager=True,
                                   sites=_sites())
                 if d.action == "suspend_job"]), 1)

    def test_no_log_for_orphan_suspended_construction(self):
        # A suspended ConstructBuilding job at no Workshop
        # center is not a workshop to build: 1e3 stays silent
        # (the daemon still journals it as
        # construction_suspended — the journal kind does not
        # require the workshop match).
        state = self._suspended_state()
        state["buildings"]["list"] = []
        self.assertEqual(self._blocked(state), [])

    def test_no_log_for_non_construction_suspension(self):
        state = self._suspended_state(
            jobs=[_pickup_job_state(suspend=True)], stage=3)
        self.assertEqual(self._blocked(state), [])

    def test_no_log_when_last_dwarf_insane(self):
        state = self._suspended_state()
        citizen = state["units"]["citizens"][0]
        citizen["mood"] = 7
        citizen["mood_name"] = "Berserk"
        self.assertEqual(self._blocked(state), [])

    def test_no_resume_without_reachability(self):
        # The flag is set and no probe has spoken: no resume
        # fires — resuming without a path changes nothing.
        state = self._suspended_state()
        got = [d for d in decide(state, manager=True,
                                 sites=_sites())
               if d.action == "resume_job"]
        self.assertEqual(got, [])

    def test_resumes_when_reachable(self):
        # The probe says a path exists again: the resume fires
        # (job id only — the game suspended it, so no unit owns
        # it for planner bookkeeping) and the blocked log does
        # not.
        state = self._suspended_state()
        got = [d for d in decide(
            state, manager=True, sites=_sites(),
            suspended_reachable={6001})
            if d.action == "resume_job"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].kwargs, {"job_id": 6001})
        self.assertEqual(got[0].goal_key,
                         "needs:construction-suspended-resume:6001")
        self.assertEqual(self._blocked(
            state, suspended_reachable={6001}), [])

    def test_resumes_when_logged_and_reachable(self):
        # Gate fix: the suspension was logged on tick N and the
        # path clears on tick N+1 — the resume still fires. The
        # already-logged skip must not swallow a job the probe
        # says is reachable again, or a logged suspension could
        # never resume. No re-log alongside the resume.
        state = self._suspended_state()
        got = [d for d in decide(
            state, manager=True, sites=_sites(),
            logged_suspended_constructions={6001},
            suspended_reachable={6001})
            if d.action == "resume_job"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].kwargs, {"job_id": 6001})
        self.assertEqual(got[0].goal_key,
                         "needs:construction-suspended-resume:6001")
        self.assertEqual(self._blocked(
            state, logged_suspended_constructions={6001},
            suspended_reachable={6001}), [])

    def test_no_decision_when_logged_and_not_reachable(self):
        # Logged and still no path: neither a resume nor a
        # re-log — rule 1e3 stays silent this tick.
        state = self._suspended_state()
        got = [d for d in decide(
            state, manager=True, sites=_sites(),
            logged_suspended_constructions={6001})
            if d.action == "resume_job"]
        self.assertEqual(got, [])
        self.assertEqual(self._blocked(
            state, logged_suspended_constructions={6001}), [])

    def test_no_resume_when_reachable_names_another_job(self):
        state = self._suspended_state()
        got = [d for d in decide(
            state, manager=True, sites=_sites(),
            suspended_reachable={9999})
            if d.action == "resume_job"]
        self.assertEqual(got, [])
        self.assertEqual(len(self._blocked(
            state, suspended_reachable={9999})), 1)

    def test_gather_gate_stays_off_for_suspended_construction(self):
        # Deliberate non-change (VG-35b): the VG-35 gather gate
        # reads the pending (unsuspended) list only. A suspended
        # construction cannot be taken at any boundary, so gather
        # jobs do not compete with it — and gating gather behind
        # a suspension only an outside actor can clear would
        # starve the fort in the rule-only loop. The gate
        # re-engages the tick the flag clears.
        state = self._suspended_state()
        _set_stock(state, drink_units=0)
        state["stocks"]["by_material"] = [
            e for e in state["stocks"]["by_material"]
            if e.get("type") != "PLANT"]
        _add_building(state, "Workshop", "Still", bid=10)
        got = [d for d in decide(
            state, manager=True, sites=_sites(),
            gather_box=(70, 87, 175, 92, 98, 175))
            if d.action == "designate_gather"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].goal_key, "drink:gather")


class PlannerSuspendedConstructionTests(unittest.TestCase):
    """VG-35b Planner state: the logged game-suspended set is
    recorded once per suspension, pruned when the flag clears,
    never pruned by a failed collect — and a 1e3 resume never
    lands in the construction map."""

    def _planner(self, tmp, max_actions=2):
        journal = Journal(Path(tmp) / "j.db")
        return Planner(client=object(), journal=journal,
                       backoff_s=60.0,
                       max_actions_per_tick=max_actions)

    def _ok_result(self):
        ok_result = mock.Mock()
        ok_result.ok = True
        ok_result.reason = "resumed"
        ok_result.error_kind = None
        ok_result.fix = None
        return ok_result

    def _suspended_state(self):
        return _construction_state(
            jobs=[_pickup_job_state(),
                  _construction_job_state(suspend=True)])

    def _blocked_rows(self, planner):
        return [d for d in planner.journal.recent_decisions()
                if d["goal_key"]
                == "needs:construction-suspended-blocked:6001"]

    def test_tick_logs_blocked_once_then_silent(self):
        state = self._suspended_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_result()):
                planner.tick(state, manager=True, sites=_sites())
                self.assertEqual(
                    planner._suspended_construction_logged, {6001})
                self.assertEqual(len(self._blocked_rows(planner)), 1)
                self.assertEqual(
                    self._blocked_rows(planner)[0]["status"],
                    "logged")
                planner.tick(state, manager=True, sites=_sites())
                self.assertEqual(
                    planner._suspended_construction_logged, {6001})
                self.assertEqual(len(self._blocked_rows(planner)), 1)
            planner.journal.close()

    def test_tick_resume_does_not_enter_construction_map(self):
        # VG-35b routing: the 1e3 resume key shares the
        # "needs:construction-" prefix but is a game-suspended
        # job, never ours — the old prefix match would have
        # claimed it for the construction map.
        state = self._suspended_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch(
                    "dfagent_harness.planner.act",
                    return_value=self._ok_result()) as mock_act:
                planner.tick(state, manager=True, sites=_sites(),
                             suspended_reachable={6001})
                self.assertEqual(planner._construction_suspended, {})
                self.assertEqual(
                    planner._suspended_construction_logged, set())
                self.assertTrue(any(
                    c.args[1] == "resume_job"
                    and c.kwargs["job_id"] == 6001
                    for c in mock_act.call_args_list))
            planner.journal.close()

    def test_tick_prunes_logged_when_flag_clears(self):
        cleared = _construction_state(
            job=None, jobs=[_pickup_job_state()], stage=3)
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._suspended_construction_logged = {6001}
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_result()):
                planner.tick(cleared, manager=True, sites=_sites())
                self.assertEqual(
                    planner._suspended_construction_logged, set())
            planner.journal.close()

    def test_missing_jobs_section_prunes_nothing(self):
        # A failed jobs collect must not read as "the
        # suspension cleared": the logged record survives a
        # tick whose jobs section is absent.
        state = self._suspended_state()
        del state["jobs"]
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._suspended_construction_logged = {6001}
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_result()):
                planner.tick(state, manager=True, sites=_sites())
                self.assertEqual(
                    planner._suspended_construction_logged, {6001})
            planner.journal.close()

    def test_status_counts_game_suspended(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._suspended_construction_logged = {6001}
            self.assertEqual(
                planner.status()["game_suspended_constructions"], 1)
            planner.journal.close()


class DecideStressReliefTests(unittest.TestCase):
    """LP-26 rules 1f/1g through decide(): a citizen whose
    CraftObject / EatGoodMeal need is deeply unmet gets the
    relief — workshop build, relief-labor toggle, one craft /
    one meal batch — at priority 4, needs domain."""

    def _relief_state(self, craft_focus=-70330, meal_focus=-28132,
                      category=0, labors=None, stone=0, jobs=None):
        state = _eat_state(hunger=1019, job=None, jobs=jobs,
                           sole=True)
        citizen = state["units"]["citizens"][0]
        citizen["stress"] = {"level": 100000, "category": category}
        citizen["labors"] = list(labors) if labors is not None \
            else ["BREWER", "HERBALIST", "MINE", "PLANT"]
        for need in citizen["needs"]:
            if need["need"] == "CraftObject":
                need["focus"] = craft_focus
            elif need["need"] == "EatGoodMeal":
                need["focus"] = meal_focus
        # Surplus wood (wood-supply): craft relief may burn
        # wood only above the reserve floor, so the wood-craft
        # shape needs wood past it (the reserve shape itself
        # is pinned in tests/test_wood_supply.py).
        _set_stock(state, stone_units=stone, wood_units=85)
        return state

    def _relief(self, state, **kw):
        return [d for d in decide(state, manager=True,
                                  sites=_sites(), **kw)
                if d.goal_key.startswith("needs:craft")
                or d.goal_key.startswith("needs:meal")
                or d.goal_key.startswith("labor:STONE_CRAFT")
                or d.goal_key.startswith("labor:WOOD_CRAFT")
                or d.goal_key.startswith("labor:COOK")
                # VG-33: the construction-labor toggle is a relief
                # decision too (goal key labor:CARPENTER:<id> /
                # labor:MASON:<id>).
                or d.goal_key.startswith("labor:CARPENTER")
                or d.goal_key.startswith("labor:MASON")
                # The relief meal shares the survival cook's key.
                or d.goal_key == "food:cook"]

    def test_enables_carpenter_before_wood_workshop_build(self):
        # VG-33, retained under VG-55: live fort shape — stone 0,
        # surplus wood, Logem holding neither CARPENTER nor
        # MASON. The craft rule's first step is the
        # construction-labor toggle, not the build (the toggle is
        # a sequencing step, not a requirement — no labor gates
        # ConstructBuilding uptake).
        state = self._relief_state()
        got = self._relief(state)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].action, "labor_toggle")
        self.assertEqual(got[0].kwargs,
                         {"unit": 15196, "labor": "CARPENTER",
                          "on": True})
        self.assertEqual(got[0].goal_key, "labor:CARPENTER:15196")
        self.assertEqual(got[0].priority, 4)
        self.assertEqual(got[0].domain, "needs")

    def test_builds_craftsdwarf_workshop_from_wood(self):
        # Once a carpenter holds the labor, the build fires. The
        # meal route fires alongside it (LP-26 stress fix: the
        # kitchen build is now a relief step too) — one step per
        # rule per tick — taking the next free site, so the two
        # builds never order the same tile.
        state = self._relief_state(
            labors=["BREWER", "HERBALIST", "MINE", "PLANT",
                    "CARPENTER"])
        got = self._relief(state)
        self.assertEqual(len(got), 2)
        builds = {d.kwargs["kind"]: d for d in got
                  if d.action == "build_workshop"}
        self.assertEqual(set(builds), {"craftsdwarf", "kitchen"})
        self.assertEqual(builds["craftsdwarf"].kwargs,
                         {"kind": "craftsdwarf",
                          "pos": [97, 96, 175]})
        self.assertEqual(builds["craftsdwarf"].priority, 4)
        self.assertEqual(builds["craftsdwarf"].domain, "needs")
        self.assertEqual(builds["craftsdwarf"].goal_key,
                         "needs:craft:workshop")
        self.assertEqual(builds["kitchen"].kwargs,
                         {"kind": "kitchen", "pos": [94, 96, 175]})
        self.assertEqual(builds["kitchen"].goal_key,
                         "needs:meal:kitchen")

    def test_enables_wood_craft_on_breaking_dwarf(self):
        state = self._relief_state()
        _add_building(state, "Workshop", "Craftsdwarfs", bid=21)
        got = self._relief(state)
        # The craft rule toggles WOOD_CRAFT (stone 0, so the queue
        # is wood); the meal rule, with no kitchen, toggles
        # CARPENTER for its kitchen build — one toggle per rule
        # per tick.
        self.assertEqual(len(got), 2)
        toggles = {d.kwargs["labor"]: d for d in got
                   if d.action == "labor_toggle"}
        self.assertEqual(set(toggles), {"WOOD_CRAFT", "CARPENTER"})
        self.assertEqual(toggles["WOOD_CRAFT"].kwargs,
                         {"unit": 15196, "labor": "WOOD_CRAFT",
                          "on": True})
        self.assertEqual(toggles["WOOD_CRAFT"].goal_key,
                         "labor:WOOD_CRAFT:15196")

    def test_queues_craft_when_workshop_and_labor(self):
        # Stone above the reserve floor (stone-supply): craft
        # relief burns only surplus stone.
        state = self._relief_state(
            stone=20, labors=["BREWER", "STONE_CRAFT"])
        _add_building(state, "Workshop", "Craftsdwarfs", bid=21)
        got = self._relief(state)
        # The craft queues; the meal rule, with no kitchen,
        # toggles CARPENTER for its kitchen build alongside it.
        self.assertEqual(len(got), 2)
        queues = [d for d in got if d.action == "queue_job"]
        self.assertEqual(len(queues), 1)
        self.assertEqual(queues[0].kwargs,
                         {"building_id": 21, "job": "make_craft",
                          "count": 1})
        self.assertEqual(queues[0].goal_key, "needs:craft")

    def test_enables_cook_on_breaking_dwarf(self):
        state = self._relief_state()
        _add_building(state, "Workshop", "Kitchen", bid=12)
        got = self._relief(state)
        # The craft build also fires (no craftsdwarf workshop) —
        # as the VG-33 construction-labor toggle, since nobody
        # holds CARPENTER — and the cook toggle is the second
        # relief decision. One toggle per rule per tick.
        toggles = [d for d in got if d.action == "labor_toggle"]
        self.assertEqual(len(toggles), 2)
        by_labor = {d.kwargs["labor"]: d for d in toggles}
        self.assertEqual(by_labor["CARPENTER"].kwargs,
                         {"unit": 15196, "labor": "CARPENTER",
                          "on": True})
        self.assertEqual(by_labor["CARPENTER"].goal_key,
                         "labor:CARPENTER:15196")
        self.assertEqual(by_labor["COOK"].kwargs,
                         {"unit": 15196, "labor": "COOK",
                          "on": True})
        self.assertEqual(by_labor["COOK"].goal_key,
                         "labor:COOK:15196")

    def test_queues_meal_when_kitchen_and_cook(self):
        state = self._relief_state(labors=["BREWER", "COOK"])
        _add_building(state, "Workshop", "Kitchen", bid=12)
        got = [d for d in self._relief(state)
               if d.action == "manager_order_create"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].kwargs,
                         {"job_type": "PrepareMeal", "amount": 2})
        self.assertEqual(got[0].goal_key, "food:cook")

    def test_silent_when_needs_not_deep(self):
        # The unmodified fixture citizen (CraftObject -320,
        # EatGoodMeal -64) gets no relief decision.
        state = _eat_state(hunger=1019, job=None, sole=True)
        self.assertEqual(self._relief(state), [])

    def test_silent_when_last_dwarf_insane(self):
        # An insane dwarf will not craft or eat — the slab route
        # (4a) remains the lever, not relief.
        state = self._relief_state()
        citizen = state["units"]["citizens"][0]
        citizen["mood"] = 7
        citizen["mood_name"] = "Berserk"
        self.assertEqual(self._relief(state), [])

    def test_builds_kitchen_from_wood_via_meal_relief(self):
        # LP-26 stress fix: the meal route owns the kitchen build
        # while the need is deeply unmet — stone 0 / wood 3
        # (fixture) builds from wood once CARPENTER is held.
        # The craft need is not deep, so the craft rule stays
        # silent and the kitchen build is the only relief step.
        state = self._relief_state(
            craft_focus=100,
            labors=["BREWER", "HERBALIST", "MINE", "PLANT",
                    "CARPENTER"])
        got = self._relief(state)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].action, "build_workshop")
        self.assertEqual(got[0].kwargs,
                         {"kind": "kitchen", "pos": [97, 96, 175]})
        self.assertEqual(got[0].goal_key, "needs:meal:kitchen")
        self.assertEqual(got[0].priority, 4)
        self.assertEqual(got[0].domain, "needs")

    def test_enables_carpenter_before_wood_kitchen_build(self):
        # VG-33, meal side, retained under VG-55: nobody holds
        # CARPENTER, so the toggle is the step (the toggle is a
        # sequencing step, not a requirement — no labor gates
        # ConstructBuilding uptake).
        state = self._relief_state(craft_focus=100)
        got = self._relief(state)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].action, "labor_toggle")
        self.assertEqual(got[0].kwargs,
                         {"unit": 15196, "labor": "CARPENTER",
                          "on": True})
        self.assertEqual(got[0].goal_key, "labor:CARPENTER:15196")

    def test_production_kitchen_skips_when_meal_deeply_unmet(self):
        # LP-26 stress fix: while the meal need is deep, the
        # relief route owns the kitchen build — the production
        # rule must not order a second kitchen on the same tick.
        state = self._relief_state(
            craft_focus=100, stone=3,
            labors=["BREWER", "HERBALIST", "MINE", "PLANT",
                    "MASON"])
        decisions = decide(state, manager=True, sites=_sites())
        self.assertEqual(
            [d for d in decisions
             if d.goal_key == "production:kitchen"], [])
        builds = [d for d in decisions
                  if d.goal_key == "needs:meal:kitchen"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].action, "build_workshop")

    def test_production_kitchen_builds_without_mason(self):
        # VG-55, production side: stone on hand, no kitchen,
        # meal need NOT deep (so the relief route does not own
        # the build), nobody holds MASON — the build fires
        # directly now; no labor gates ConstructBuilding uptake,
        # so there is no toggle-first step any more.
        state = self._relief_state(
            craft_focus=100, meal_focus=100, category=2, stone=3)
        decisions = decide(state, manager=True, sites=_sites())
        self.assertEqual(
            [d for d in decisions
             if d.goal_key == "labor:MASON:15196"], [])
        builds = [d for d in decisions
                  if d.goal_key == "production:kitchen"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].action, "build_workshop")
        self.assertEqual(builds[0].kwargs,
                         {"kind": "kitchen", "pos": [100, 96, 175]})

    def test_production_kitchen_builds_when_meal_not_deep(self):
        # The old behaviour, preserved: meal need not deep,
        # MASON held, stone on hand — the production build fires
        # at the fixed kitchen site.
        state = self._relief_state(
            craft_focus=100, meal_focus=100, stone=3,
            labors=["BREWER", "HERBALIST", "MINE", "PLANT",
                    "MASON"])
        decisions = decide(state, manager=True, sites=_sites())
        builds = [d for d in decisions
                  if d.goal_key == "production:kitchen"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].kwargs,
                         {"kind": "kitchen", "pos": [100, 96, 175]})


class DecideBreakGuardTests(unittest.TestCase):
    """LP-26 stress fix, rule 1e0 through decide(): a category-0
    citizen plus a fresh trigger event logs a priority-1 guard
    decision and boosts the relief/slab steps to priority 1."""

    def _cancel_event(self, tick=21290):
        # Fixture year_tick is 21290; the event must land inside
        # the guard's 1200-tick window.
        return {"type": "job_cancelled", "severity": "warn",
                "urgency": 1, "tick": tick, "year": 129,
                "at": "12:10", "source": "reports",
                "data": {"text": "Udil Sodelkosh cancels Gather "
                                 "Plants: No path or no plants",
                         "pos": [91, 91, 174],
                         "announcement": "cancel"}}

    def test_guard_logs_and_boosts_relief_on_cancellation(self):
        state = DecideStressReliefTests()._relief_state()
        decisions = decide(state, manager=True, sites=_sites(),
                           events=[self._cancel_event()])
        guard = [d for d in decisions
                 if d.goal_key == "needs:break-guard"]
        self.assertEqual(len(guard), 1)
        self.assertEqual(guard[0].action, "log")
        self.assertEqual(guard[0].priority, 1)
        self.assertIn("cancels Gather Plants", guard[0].reason)
        # The craft/meal rules both want the CARPENTER toggle
        # (same goal key, deduped to one) — boosted to 1.
        toggles = [d for d in decisions
                   if d.goal_key == "labor:CARPENTER:15196"]
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].priority, 1)

    def test_guard_silent_without_trigger(self):
        state = DecideStressReliefTests()._relief_state()
        decisions = decide(state, manager=True, sites=_sites())
        self.assertEqual(
            [d for d in decisions
             if d.goal_key == "needs:break-guard"], [])
        toggles = [d for d in decisions
                   if d.goal_key == "labor:CARPENTER:15196"]
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].priority, 4)

    def test_guard_silent_on_stale_event(self):
        # The cancellation is older than the 1200-tick window:
        # the rolling event window must not re-trip the guard.
        state = DecideStressReliefTests()._relief_state()
        decisions = decide(state, manager=True, sites=_sites(),
                           events=[self._cancel_event(tick=20089)])
        self.assertEqual(
            [d for d in decisions
             if d.goal_key == "needs:break-guard"], [])
        toggles = [d for d in decisions
                   if d.goal_key == "labor:CARPENTER:15196"]
        self.assertEqual(toggles[0].priority, 4)

    def test_guard_silent_when_last_dwarf_insane(self):
        # A berserk dwarf is past guarding: 1d2 owns the state,
        # the relief rules are gated, and the guard stays silent.
        state = DecideStressReliefTests()._relief_state()
        citizen = state["units"]["citizens"][0]
        citizen["mood"] = 7
        citizen["mood_name"] = "Berserk"
        decisions = decide(state, manager=True, sites=_sites(),
                           events=[self._cancel_event()])
        self.assertEqual(
            [d for d in decisions
             if d.goal_key == "needs:break-guard"], [])
        self.assertEqual(
            [d for d in decisions
             if d.goal_key.startswith("labor:")], [])


class PlannerEatSuspensionTests(unittest.TestCase):
    """VG-23 Planner state: the eat-suspended map (unit -> job)
    is recorded on a successful suspend, cleared on a successful
    resume, pruned when the job vanishes, and untouched by a
    failed suspend."""

    def _planner(self, tmp):
        journal = Journal(Path(tmp) / "j.db")
        return Planner(client=object(), journal=journal,
                       backoff_s=60.0, max_actions_per_tick=2)

    def test_tick_records_suspend_and_clears_on_resume(self):
        hungry = _eat_state(
            job={"type": "PickupEquipment", "id": 5754,
                 "pos": [29, 22, 180]},
            jobs=[_pickup_job_state()], sole=True)
        fed = _eat_state(
            hunger=1019, job=None,
            jobs=[_pickup_job_state(suspend=True)], sole=True)
        ok_result = mock.Mock()
        ok_result.ok = True
        ok_result.reason = "suspended"
        ok_result.error_kind = None
        ok_result.fix = None
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ok_result) as mock_act:
                planner.tick(hungry, manager=True, sites=_sites())
                self.assertEqual(planner._eat_suspended, {15196: {5754}})
                self.assertTrue(any(
                    c.args[1] == "suspend_job"
                    for c in mock_act.call_args_list))
                planner.tick(fed, manager=True, sites=_sites())
                self.assertEqual(planner._eat_suspended, {})
                self.assertTrue(any(
                    c.args[1] == "resume_job"
                    for c in mock_act.call_args_list))
            planner.journal.close()

    def test_tick_prunes_vanished_suspended_job(self):
        fed = _eat_state(hunger=1019, job=None, jobs=[], sole=True)
        ok_result = mock.Mock()
        ok_result.ok = True
        ok_result.reason = "ok"
        ok_result.error_kind = None
        ok_result.fix = None
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._eat_suspended = {15196: {5754}}
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ok_result) as mock_act:
                planner.tick(fed, manager=True, sites=_sites())
                self.assertEqual(planner._eat_suspended, {})
                self.assertFalse(any(
                    c.args[1] == "resume_job"
                    for c in mock_act.call_args_list))
            planner.journal.close()

    def test_missing_jobs_section_prunes_nothing(self):
        # A failed jobs collect must not read as "the job is gone":
        # the record survives a tick whose jobs section is absent.
        fed = _eat_state(hunger=1019, job=None, jobs=[], sole=True)
        del fed["jobs"]
        ok_result = mock.Mock()
        ok_result.ok = True
        ok_result.reason = "ok"
        ok_result.error_kind = None
        ok_result.fix = None
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._eat_suspended = {15196: {5754}}
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ok_result):
                planner.tick(fed, manager=True, sites=_sites())
                self.assertEqual(planner._eat_suspended, {15196: {5754}})
            planner.journal.close()

    def test_tick_prunes_present_but_unsuspended_job(self):
        # Rebuild+restore (live decision 221, tick 181185: resume
        # GatherPlants #391 ok=1 on a job that was never suspended
        # in the rewound game): after a save restore rewinds the
        # game, the rebuilt map can hold a job id that EXISTS in
        # the rewound game but was never suspended there — the
        # prune must drop it (a present-but-unsuspended job is
        # not ours in this game state, exactly like a gone job),
        # so no phantom resume fires. The drop is journalled.
        fed = _eat_state(hunger=1019, job=None,
                         jobs=[_pickup_job_state()], sole=True)
        ok_result = mock.Mock()
        ok_result.ok = True
        ok_result.reason = "ok"
        ok_result.error_kind = None
        ok_result.fix = None
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._eat_suspended = {15196: 5754}
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ok_result) as mock_act:
                planner.tick(fed, manager=True, sites=_sites())
                self.assertEqual(planner._eat_suspended, {})
                self.assertFalse(any(
                    c.args[1] == "resume_job"
                    for c in mock_act.call_args_list))
            rows = list(sqlite3.connect(
                str(Path(tmp) / "j.db")).execute(
                    "SELECT kind, detail FROM daemon_events "
                    "WHERE kind = 'eat_suspended_pruned'"))
            self.assertTrue(any(
                "not suspended" in d for _k, d in rows), rows)
            planner.journal.close()

    def test_tick_keeps_present_suspended_job(self):
        # The control for the prune above: a job that EXISTS with
        # its flag SET is genuinely ours — the prune keeps it and
        # the fed dwarf's resume fires.
        fed = _eat_state(
            hunger=1019, job=None,
            jobs=[_pickup_job_state(suspend=True)], sole=True)
        ok_result = mock.Mock()
        ok_result.ok = True
        ok_result.reason = "ok"
        ok_result.error_kind = None
        ok_result.fix = None
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._eat_suspended = {15196: 5754}
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ok_result) as mock_act:
                planner.tick(fed, manager=True, sites=_sites())
                self.assertEqual(planner._eat_suspended, {})
                self.assertTrue(any(
                    c.args[1] == "resume_job"
                    for c in mock_act.call_args_list))
            planner.journal.close()

    def test_failed_suspend_does_not_record(self):
        hungry = _eat_state(
            job={"type": "PickupEquipment", "id": 5754,
                 "pos": [29, 22, 180]},
            jobs=[_pickup_job_state()], sole=True)
        fail_result = mock.Mock()
        fail_result.ok = False
        fail_result.reason = "read refused"
        fail_result.error_kind = "transport"
        fail_result.fix = None
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=fail_result):
                planner.tick(hungry, manager=True, sites=_sites())
                self.assertEqual(planner._eat_suspended, {})
            planner.journal.close()

    def test_already_gone_suspend_records_no_map_entry(self):
        # Stale-suspend reclassification (live 3174: job #16426
        # GatherPlants, unit #4912 — here the fixture citizen
        # #15196 on the same live shape): an ok suspend whose
        # detail says already_gone (the job vanished between the
        # tick-start collect and the action) must NOT land in the
        # eat map — the job is gone, so a resume entry for it
        # would make the resume rule chase a ghost. ok=True still
        # means no backoff: blocked_goals() stays empty and the
        # journal row reads ok.
        hungry = _eat_state(
            job={"type": "GatherPlants", "id": 16426,
                 "pos": [150, 30, 175]},
            jobs=[{"id": 16426, "type": "GatherPlants",
                   "pos": [150, 30, 175], "suspend": False}],
            sole=True)

        def _act(client, name, **kwargs):
            if name == "suspend_job":
                return ActionResult(
                    ok=True, action=name,
                    reason=("job #16426 already gone (was in this "
                            "tick's jobs list at collect; it finished "
                            "or was cancelled between the decision "
                            "and the action — nothing left to "
                            "suspend)"),
                    detail={"already_gone": True, "job_id": 16426,
                            "job_type": "GatherPlants",
                            "suspend": True, "unit": 15196})
            return ActionResult(ok=True, action=name, reason="ok")

        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            side_effect=_act):
                records = planner.tick(hungry, manager=True,
                                       sites=_sites())
            self.assertEqual(planner._eat_suspended, {})
            self.assertEqual(planner.blocked_goals(), [])
            # The tick may run a second ok action alongside the
            # suspend (the fixture state's other rule rows); the
            # point is the suspend counted ok and nothing failed.
            self.assertGreaterEqual(planner.actions_ok, 1)
            self.assertEqual(planner.actions_failed, 0)
            susp = [r for r in records
                    if r["action"] == "suspend_job"]
            self.assertEqual(len(susp), 1)
            self.assertTrue(susp[0]["ok"])
            self.assertIn("already gone", susp[0]["result"])
            planner.journal.close()

    def test_stale_race_suspend_no_backoff_refires_next_tick(self):
        # VG-32 (live 1610/1863): a proven stale-race suspend
        # failure must not poison needs:eat-suspend with the
        # 180 s backoff — the rule re-fires next tick on the
        # dwarf's current job. The row stays an honest failure
        # and no map entry is recorded.
        hungry = _eat_state(
            job={"type": "GatherPlants", "id": 5776,
                 "pos": [150, 30, 175]},
            jobs=[{"id": 5776, "type": "GatherPlants",
                   "pos": [150, 30, 175], "suspend": False}],
            sole=True)
        calls = []

        def _act(client, name, **kwargs):
            calls.append(name)
            if name == "suspend_job":
                return ActionResult(
                    ok=False, action=name,
                    reason=("stale suspend (VG-26 race): unit "
                            "is now on GatherPlants job #5784, "
                            "not job #5776 — flag NOT written"),
                    error_kind="precondition",
                    detail={"stale_race": True, "job_id": 5776,
                            "current_job_id": 5784})
            return ActionResult(ok=True, action=name, reason="ok")

        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            side_effect=_act):
                records = planner.tick(hungry, manager=True,
                                       sites=_sites())
                self.assertEqual(planner.blocked_goals(), [])
                self.assertEqual(planner._eat_suspended, {})
                susp = [r for r in records
                        if r["action"] == "suspend_job"]
                self.assertEqual(len(susp), 1)
                self.assertFalse(susp[0]["ok"])
                # Next tick immediately: re-fires, not backoff.
                records2 = planner.tick(hungry, manager=True,
                                        sites=_sites())
            susp2 = [r for r in records2
                     if r["action"] == "suspend_job"]
            self.assertEqual(len(susp2), 1)
            self.assertEqual(susp2[0]["status"], "failed")
            self.assertNotIn("backoff", susp2[0]["result"]
                             if "result" in susp2[0] else "")
            self.assertEqual(calls.count("suspend_job"), 2)
            planner.journal.close()

    def test_plain_precondition_suspend_still_backs_off(self):
        # Control: same failure WITHOUT the stale_race proof
        # still records the backoff (blocked goal, next tick
        # does not re-execute the suspend).
        hungry = _eat_state(
            job={"type": "GatherPlants", "id": 5776,
                 "pos": [150, 30, 175]},
            jobs=[{"id": 5776, "type": "GatherPlants",
                   "pos": [150, 30, 175], "suspend": False}],
            sole=True)
        calls = []

        def _act(client, name, **kwargs):
            calls.append(name)
            if name == "suspend_job":
                return ActionResult(
                    ok=False, action=name,
                    reason="stale suspend (VG-26 race): no proof",
                    error_kind="precondition", detail={})
            return ActionResult(ok=True, action=name, reason="ok")

        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            side_effect=_act):
                planner.tick(hungry, manager=True, sites=_sites())
                self.assertNotEqual(planner.blocked_goals(), [])
                planner.tick(hungry, manager=True, sites=_sites())
            self.assertEqual(calls.count("suspend_job"), 1)
            planner.journal.close()

    def test_plain_ok_suspend_still_records_map_entry(self):
        # The control: a normal landed suspend (no already_gone
        # marker) still records the map entry, as before.
        hungry = _eat_state(
            job={"type": "GatherPlants", "id": 16426,
                 "pos": [150, 30, 175]},
            jobs=[{"id": 16426, "type": "GatherPlants",
                   "pos": [150, 30, 175], "suspend": False}],
            sole=True)
        ok_result = ActionResult(
            ok=True, action="suspend_job", reason="suspended",
            detail={"job_id": 16426, "job_type": "GatherPlants",
                    "suspend": True, "unit": 15196})
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ok_result):
                planner.tick(hungry, manager=True, sites=_sites())
            self.assertEqual(planner._eat_suspended, {15196: {16426}})
            planner.journal.close()

    def test_tick_re_suspends_new_job_and_resumes_both(self):
        # Chain gap, end to end through Planner.tick: tick 1
        # suspends PickupEquipment #5754; tick 2 the dwarf took
        # a NEW GatherPlants job #5816 mid-hunger — the rule
        # re-suspends it and the map holds BOTH jobs; tick 3
        # fed, both jobs resume (one decision each) and the map
        # empties. Live shape: Mestthos #5412, gathers #364 ->
        # #265, hunger 44722 (here the fixture citizen #15196
        # on the same job types).
        hungry = _eat_state(
            job={"type": "PickupEquipment", "id": 5754,
                 "pos": [29, 22, 180]},
            jobs=[_pickup_job_state()], sole=True)
        still_hungry = _eat_state(
            hunger=36000,
            job={"type": "GatherPlants", "id": 5816,
                 "pos": [1, 2, 3]},
            jobs=[_pickup_job_state(suspend=True),
                  {"id": 5816, "type": "GatherPlants",
                   "pos": [1, 2, 3], "suspend": False}],
            sole=True)
        fed = _eat_state(
            hunger=1019, job=None,
            jobs=[_pickup_job_state(suspend=True),
                  {"id": 5816, "type": "GatherPlants",
                   "pos": [1, 2, 3], "suspend": True}],
            sole=True)
        ok_result = mock.Mock()
        ok_result.ok = True
        ok_result.reason = "suspended"
        ok_result.error_kind = None
        ok_result.fix = None
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ok_result) as mock_act:
                planner.tick(hungry, manager=True, sites=_sites())
                self.assertEqual(planner._eat_suspended,
                                 {15196: {5754}})
                planner.tick(still_hungry, manager=True,
                             sites=_sites())
                self.assertEqual(planner._eat_suspended,
                                 {15196: {5754, 5816}})
                self.assertTrue(any(
                    c.args[1] == "suspend_job"
                    and c.kwargs.get("job_id") == 5816
                    for c in mock_act.call_args_list))
                planner.tick(fed, manager=True, sites=_sites())
                self.assertEqual(planner._eat_suspended, {})
                resumed = [c.kwargs.get("job_id")
                           for c in mock_act.call_args_list
                           if c.args[1] == "resume_job"]
                self.assertEqual(set(resumed), {5754, 5816})
            planner.journal.close()

    def test_already_gone_resuspend_keeps_first_job_entry(self):
        # Stale-suspend composition (the brief's guard): a
        # RE-suspend that lands already-gone (the new job
        # vanished between the tick-start collect and the
        # action) must neither add a ghost entry for it nor
        # clobber the first job's entry — the map keeps
        # exactly {15196: {5754}}. The map is preset in the
        # legacy int shape on purpose: the tick normalizes it
        # to a set, and on baseline the rule reads the int,
        # sees the unit in the map and stays silent (no
        # suspend row at all).
        still_hungry = _eat_state(
            hunger=36000,
            job={"type": "GatherPlants", "id": 16426,
                 "pos": [150, 30, 175]},
            jobs=[_pickup_job_state(suspend=True),
                  {"id": 16426, "type": "GatherPlants",
                   "pos": [150, 30, 175], "suspend": False}],
            sole=True)

        def _act(client, name, **kwargs):
            if name == "suspend_job":
                return ActionResult(
                    ok=True, action=name,
                    reason=("job #16426 already gone (was in this "
                            "tick's jobs list at collect; it finished "
                            "or was cancelled between the decision "
                            "and the action — nothing left to "
                            "suspend)"),
                    detail={"already_gone": True, "job_id": 16426,
                            "job_type": "GatherPlants",
                            "suspend": True, "unit": 15196})
            return ActionResult(ok=True, action=name, reason="ok")

        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._eat_suspended = {15196: 5754}
            with mock.patch("dfagent_harness.planner.act",
                            side_effect=_act):
                records = planner.tick(still_hungry, manager=True,
                                       sites=_sites())
            self.assertEqual(planner._eat_suspended,
                             {15196: {5754}})
            susp = [r for r in records
                    if r["action"] == "suspend_job"]
            self.assertEqual(len(susp), 1)
            self.assertTrue(susp[0]["ok"])
            self.assertIn("already gone", susp[0]["result"])
            planner.journal.close()

    def _finish_name_action(self, planner, action, kwargs, detail,
                            ok=True, goal_key=None):
        # Drive _finish_action directly: the rules emit int units,
        # so only a model-issued decision (a name in kwargs) can
        # reach the recording site this way. Fixture values are
        # the live-grounded ones this class already uses (citizen
        # #15196 Edëm Ulzesttulon, job #5754 PickupEquipment).
        # A model decision's goal_key is the derived
        # "<action>:<digest>" shape, never the rule's
        # needs:eat-suspend: key — the recording site only
        # distinguishes the construction 1e2 prefixes, so any
        # other key exercises the eat branch.
        if goal_key is None:
            goal_key = f"{action}:name-test"
        decision = Decision(
            1, "needs", f"{action} for Edëm Ulzesttulon",
            "Edëm Ulzesttulon is hungry (hunger 45840) and is "
            "mid-PickupEquipment job 5754", action, kwargs,
            goal_key=goal_key)
        result = ActionResult(
            ok=ok, action=action,
            reason="suspended" if ok else "failed", detail=detail)
        _record, effective_ok = planner._finish_action(
            decision, result, "suspended" if ok else "failed",
            None, 11780, 125, time.monotonic(), 12, None)
        return effective_ok

    def test_name_suspend_records_resolved_unit_in_eat_map(self):
        # The gap: a model suspend by NAME resolved fine in the
        # action (detail carries the resolved int id + unit_name)
        # but _finish_action read only kwargs["unit"] — a string
        # — and recorded nothing. The map must key on the
        # resolved id, so the fed resume rule can see it.
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            effective = self._finish_name_action(
                planner, "suspend_job",
                {"job_id": 5754, "unit": "Edëm Ulzesttulon"},
                {"job_id": 5754, "job_type": "PickupEquipment",
                 "suspend": True, "unit": 15196,
                 "unit_name": "Edëm Ulzesttulon"})
            self.assertTrue(effective)
            # Chain-gap shape: the eat map is unit -> SET of job
            # ids, so a landed suspend records a one-element set.
            self.assertEqual(planner._eat_suspended, {15196: {5754}})
            planner.journal.close()

    def test_name_resume_clears_resolved_unit_in_eat_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._eat_suspended = {15196: 5754}
            effective = self._finish_name_action(
                planner, "resume_job",
                {"job_id": 5754, "unit": "Edëm Ulzesttulon"},
                {"job_id": 5754, "job_type": "PickupEquipment",
                 "suspend": False, "unit": 15196,
                 "unit_name": "Edëm Ulzesttulon"})
            self.assertTrue(effective)
            self.assertEqual(planner._eat_suspended, {})
            planner.journal.close()

    def test_name_already_gone_suspend_records_nothing(self):
        # Guard rail: the stale-suspend reclassification still
        # wins — an ok suspend whose detail says already_gone
        # writes NO map entry, name or no name.
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            self._finish_name_action(
                planner, "suspend_job",
                {"job_id": 5754, "unit": "Edëm Ulzesttulon"},
                {"job_id": 5754, "job_type": "PickupEquipment",
                 "suspend": True, "unit": 15196,
                 "unit_name": "Edëm Ulzesttulon",
                 "already_gone": True})
            self.assertEqual(planner._eat_suspended, {})
            planner.journal.close()

    def test_name_failed_suspend_records_nothing(self):
        # Guard rail: a failed name-suspend (e.g. the name
        # resolved to no citizen — the action fails closed)
        # leaves the map untouched.
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            effective = self._finish_name_action(
                planner, "suspend_job",
                {"job_id": 5754, "unit": "Nobody Here"},
                {"job_id": 5754, "suspend": True, "unit": None},
                ok=False)
            self.assertFalse(effective)
            self.assertEqual(planner._eat_suspended, {})
            planner.journal.close()

    def test_name_suspend_without_resolved_unit_records_nothing(self):
        # A non-dict detail (a test double's Mock attribute) reads
        # as no resolved unit: the string kwargs value stands, and
        # the isinstance gate skips recording rather than raising
        # or guessing.
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            decision = Decision(
                1, "needs", "suspend_job for Edëm Ulzesttulon",
                "Edëm Ulzesttulon is hungry (hunger 45840) and is "
                "mid-PickupEquipment job 5754", "suspend_job",
                {"job_id": 5754, "unit": "Edëm Ulzesttulon"},
                goal_key="suspend_job:name-test")
            result = mock.Mock()
            result.ok = True
            result.reason = "suspended"
            result.error_kind = None
            result.fix = None
            _record, effective_ok = planner._finish_action(
                decision, result, "suspended", None, 11780, 125,
                time.monotonic(), 12, None)
            self.assertTrue(effective_ok)
            self.assertEqual(planner._eat_suspended, {})
            planner.journal.close()

    def _log_eat(self, journal, action, goal_key, kwargs, ok,
                 tick=11780):
        decision = Decision(
            1, "needs", f"{action} for Edëm Ulzesttulon",
            "Edëm Ulzesttulon is hungry (hunger 45840) and is "
            "mid-PickupEquipment job 15471", action, kwargs,
            goal_key=goal_key)
        journal.log_decision(decision, tick=tick, year=125, ok=ok,
                             fallback_reason="decider_rule")

    def test_restart_rebuilds_eat_suspended_from_journal(self):
        # Run-review item 6 (live S2, 2026-12-06): the daemon
        # restarted 5x in the review window and each fresh
        # Planner started with an empty map — so the resume
        # could never fire after a restart. The map is rebuilt
        # from the durable journal at construction: all landed
        # eat-suspends per unit survive the restart (unit -> SET).
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            self._log_eat(journal, "suspend_job",
                          "needs:eat-suspend:947",
                          {"job_id": 15471, "unit": 947}, ok=True)
            journal.close()
            planner = self._planner(tmp)
            try:
                self.assertEqual(planner._eat_suspended,
                                 {947: {15471}})
            finally:
                planner.journal.close()

    def test_rebuild_ignores_failed_suspend(self):
        # A suspend that did not land (ok=False) never suspended
        # anything — the rebuilt map stays empty.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            self._log_eat(journal, "suspend_job",
                          "needs:eat-suspend:947",
                          {"job_id": 15471, "unit": 947}, ok=False)
            journal.close()
            planner = self._planner(tmp)
            try:
                self.assertEqual(planner._eat_suspended, {})
            finally:
                planner.journal.close()

    def test_rebuild_clears_on_resume(self):
        # A landed resume after the suspend: the unit's record
        # is gone, so a fresh Planner does not resume a job
        # that is already resumed.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            self._log_eat(journal, "suspend_job",
                          "needs:eat-suspend:947",
                          {"job_id": 15471, "unit": 947}, ok=True,
                          tick=11780)
            self._log_eat(journal, "resume_job",
                          "needs:eat-resume:947",
                          {"job_id": 15471, "unit": 947}, ok=True,
                          tick=11800)
            journal.close()
            planner = self._planner(tmp)
            try:
                self.assertEqual(planner._eat_suspended, {})
            finally:
                planner.journal.close()

    def test_rebuild_accumulates_two_suspends(self):
        # The chain-gap map is unit -> SET: two landed suspends
        # for one unit (the first job and its chain link) both
        # survive a restart.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            self._log_eat(journal, "suspend_job",
                          "needs:eat-suspend:947",
                          {"job_id": 15471, "unit": 947}, ok=True,
                          tick=11780)
            self._log_eat(journal, "suspend_job",
                          "needs:eat-suspend:947",
                          {"job_id": 15472, "unit": 947}, ok=True,
                          tick=11790)
            journal.close()
            planner = self._planner(tmp)
            try:
                self.assertEqual(planner._eat_suspended,
                                 {947: {15471, 15472}})
            finally:
                planner.journal.close()

    def test_rebuild_resume_discards_only_that_job(self):
        # A landed resume clears just its own job from the set —
        # not the whole unit (the old pop-all would lose the
        # still-suspended link).
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            self._log_eat(journal, "suspend_job",
                          "needs:eat-suspend:947",
                          {"job_id": 15471, "unit": 947}, ok=True,
                          tick=11780)
            self._log_eat(journal, "suspend_job",
                          "needs:eat-suspend:947",
                          {"job_id": 15472, "unit": 947}, ok=True,
                          tick=11790)
            self._log_eat(journal, "resume_job",
                          "needs:eat-resume:947",
                          {"job_id": 15471, "unit": 947}, ok=True,
                          tick=11800)
            journal.close()
            planner = self._planner(tmp)
            try:
                self.assertEqual(planner._eat_suspended,
                                 {947: {15472}})
            finally:
                planner.journal.close()

    def test_rebuild_ignores_other_goal_keys(self):
        # Only the eat rule's own suspends rebuild the eat map:
        # a model suspend (its own goal key) and a construction
        # suspend (the VG-34 map's key) are other rules' records.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            self._log_eat(journal, "suspend_job", "model:hold",
                          {"job_id": 15471, "unit": 947}, ok=True)
            self._log_eat(journal, "suspend_job",
                          "needs:construction-suspend:947",
                          {"job_id": 15472, "unit": 947}, ok=True)
            journal.close()
            planner = self._planner(tmp)
            try:
                self.assertEqual(planner._eat_suspended, {})
            finally:
                planner.journal.close()

    def test_rebuild_skips_malformed_rows(self):
        # A suspend row whose kwargs are missing or unparseable
        # (a str job id, a NULL kwargs) is dropped, never raised
        # over — one corrupt row must not lose the good records.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            self._log_eat(journal, "suspend_job",
                          "needs:eat-suspend:947",
                          {"job_id": "15471", "unit": 947},
                          ok=True, tick=11780)
            self._log_eat(journal, "suspend_job",
                          "needs:eat-suspend:1292",
                          {"job_id": 15572, "unit": 1292},
                          ok=True, tick=11781)
            journal.close()
            planner = self._planner(tmp)
            try:
                self.assertEqual(planner._eat_suspended,
                                 {1292: {15572}})
            finally:
                planner.journal.close()

    def test_rebuild_survives_broken_journal(self):
        # A journal that cannot be read (a stub raising here)
        # rebuilds to an empty map, never kills construction:
        # the rule re-derives the map from the next suspend.
        class _BrokenJournal:
            def eat_suspend_history(self, limit=200):
                raise RuntimeError("journal unreadable")

        planner = Planner(client=object(),
                          journal=_BrokenJournal(),
                          backoff_s=60.0, max_actions_per_tick=2)
        self.assertEqual(planner._eat_suspended, {})


class PlannerThreatSealTests(unittest.TestCase):
    """Threat seal bookkeeping: a lock the seal issued that
    lands records the door; an unlock the stand-down issued
    that lands clears it; a failed lock records nothing; a
    door that vanishes from the buildings section is pruned
    instead of chased."""

    def _planner(self, tmp):
        journal = Journal(Path(tmp) / "j.db")
        return Planner(client=object(), journal=journal,
                       backoff_s=60.0, max_actions_per_tick=6,
                       max_other_actions_per_tick=6)

    def _threat_state(self, door_forbidden=False):
        state = load_state()
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        _add_hostile(state, [pos[0] + 2, pos[1], pos[2]],
                     race="GOBLIN")
        _add_door(state, bid=41, forbidden=door_forbidden)
        return state

    def _clear_state(self, door_forbidden=True):
        state = load_state()
        _add_door(state, bid=41, forbidden=door_forbidden)
        return state

    def _readiness(self):
        return {"squads": [], "forge": False, "sealable": True}

    def test_tick_records_seal_and_clears_on_stand_down(self):
        ok_result = mock.Mock()
        ok_result.ok = True
        ok_result.reason = "door bldg_41 locked"
        ok_result.error_kind = None
        ok_result.fix = None
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ok_result) as mock_act:
                planner.tick(self._threat_state(), manager=True,
                             sites=_sites(),
                             readiness=self._readiness())
                self.assertEqual(planner._threat_sealed_doors, {41})
                self.assertTrue(any(
                    c.args[1] == "lock_door"
                    for c in mock_act.call_args_list))
                planner.tick(self._clear_state(), manager=True,
                             sites=_sites(),
                             readiness=self._readiness())
                self.assertEqual(planner._threat_sealed_doors, set())
                self.assertTrue(any(
                    c.args[1] == "unlock_door"
                    for c in mock_act.call_args_list))
            planner.journal.close()

    def test_failed_lock_records_nothing(self):
        fail_result = mock.Mock()
        fail_result.ok = False
        fail_result.reason = "transport"
        fail_result.error_kind = "transport"
        fail_result.fix = None
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=fail_result):
                planner.tick(self._threat_state(), manager=True,
                             sites=_sites(),
                             readiness=self._readiness())
                self.assertEqual(planner._threat_sealed_doors, set())
            planner.journal.close()

    def test_vanished_door_is_pruned_not_unlocked(self):
        # The sealed door is gone from the buildings section
        # (deconstructed): the set drops it and no unlock fires.
        ok_result = mock.Mock()
        ok_result.ok = True
        ok_result.reason = "ok"
        ok_result.error_kind = None
        ok_result.fix = None
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._threat_sealed_doors = {41}
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ok_result) as mock_act:
                planner.tick(load_state(), manager=True,
                             sites=_sites(),
                             readiness=self._readiness())
                self.assertEqual(planner._threat_sealed_doors, set())
                self.assertFalse(any(
                    c.args[1] == "unlock_door"
                    for c in mock_act.call_args_list))
            planner.journal.close()

    def test_model_lock_is_not_claimed_by_the_seal(self):
        # A lock the model issued (its own goal key) never
        # lands in the sealed set, so stand-down never claims
        # it — even when it reads locked on a clear map.
        lock = Decision(priority=1, domain="threat",
                        decision="lock the door",
                        reason="model choice",
                        action="lock_door",
                        kwargs={"building_id": 41},
                        goal_key="door:lock")
        ok_result = mock.Mock()
        ok_result.ok = True
        ok_result.reason = "door bldg_41 locked"
        ok_result.error_kind = None
        ok_result.fix = None
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[lock]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=ok_result):
                planner.tick(self._clear_state(), manager=True,
                             sites=_sites())
                self.assertEqual(planner._threat_sealed_doors, set())
            planner.journal.close()


class PlannerConstructionSuspensionTests(unittest.TestCase):
    """VG-34 Planner state: the construction-suspended map (unit
    -> job) is recorded on a successful suspend, cleared on a
    successful resume, pruned when the job vanishes, untouched by
    a failed suspend — and never confused with the eat map."""

    def _planner(self, tmp, max_actions=2):
        journal = Journal(Path(tmp) / "j.db")
        return Planner(client=object(), journal=journal,
                       backoff_s=60.0,
                       max_actions_per_tick=max_actions)

    def _ok_result(self):
        ok_result = mock.Mock()
        ok_result.ok = True
        ok_result.reason = "suspended"
        ok_result.error_kind = None
        ok_result.fix = None
        return ok_result

    def test_tick_records_suspend_in_construction_map_only(self):
        state = _construction_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_result()) as mock_act:
                planner.tick(state, manager=True, sites=_sites())
                self.assertEqual(planner._construction_suspended,
                                 {15196: {5754}})
                self.assertEqual(planner._eat_suspended, {})
                self.assertTrue(any(
                    c.args[1] == "suspend_job"
                    for c in mock_act.call_args_list))
            planner.journal.close()

    def test_tick_resumes_when_construction_clears(self):
        cleared = _construction_state(
            job=None, jobs=[_pickup_job_state(suspend=True)],
            stage=3)
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._construction_suspended = {15196: 5754}
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_result()) as mock_act:
                planner.tick(cleared, manager=True, sites=_sites())
                self.assertEqual(planner._construction_suspended, {})
                self.assertTrue(any(
                    c.args[1] == "resume_job"
                    for c in mock_act.call_args_list))
            planner.journal.close()

    def test_tick_prunes_vanished_suspended_job(self):
        gone = _construction_state(job=None, jobs=[], stage=3)
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._construction_suspended = {15196: 5754}
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_result()) as mock_act:
                planner.tick(gone, manager=True, sites=_sites())
                self.assertEqual(planner._construction_suspended, {})
                self.assertFalse(any(
                    c.args[1] == "resume_job"
                    for c in mock_act.call_args_list))
            planner.journal.close()

    def test_missing_jobs_section_prunes_nothing(self):
        # A failed jobs collect must not read as "the job is
        # gone": the record survives a tick whose jobs section is
        # absent.
        gone = _construction_state(job=None, jobs=[], stage=3)
        del gone["jobs"]
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            # Legacy one-record seed (VG-34 shape): tick()
            # normalizes it to a set, and the missing jobs
            # section prunes nothing.
            planner._construction_suspended = {15196: 5754}
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_result()):
                planner.tick(gone, manager=True, sites=_sites())
                self.assertEqual(planner._construction_suspended,
                                 {15196: {5754}})
            planner.journal.close()

    def test_failed_suspend_does_not_record(self):
        state = _construction_state()
        fail_result = mock.Mock()
        fail_result.ok = False
        fail_result.reason = "read refused"
        fail_result.error_kind = "transport"
        fail_result.fix = None
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=fail_result):
                planner.tick(state, manager=True, sites=_sites())
                self.assertEqual(planner._construction_suspended, {})
            planner.journal.close()

    def _finish_name_action(self, planner, action, kwargs, detail,
                            ok=True):
        # Drive _finish_action directly (see the eat class): the
        # rules emit int units, so only a model-issued decision
        # (a name in kwargs) reaches the recording site this way.
        # The construction branch keys on the 1e2 goal keys, so
        # the fixture uses them.
        goal_key = ("needs:construction-suspend:15196"
                    if action == "suspend_job"
                    else "needs:construction-resume:15196")
        decision = Decision(
            1, "needs", f"{action} for Edëm Ulzesttulon",
            "Edëm Ulzesttulon is mid-PickupEquipment job 5754 "
            "while a workshop construction is pending", action,
            kwargs, goal_key=goal_key)
        result = ActionResult(
            ok=ok, action=action,
            reason="suspended" if ok else "failed", detail=detail)
        _record, effective_ok = planner._finish_action(
            decision, result, "suspended" if ok else "failed",
            None, 11780, 125, time.monotonic(), 12, None)
        return effective_ok

    def test_name_suspend_records_resolved_unit_in_construction_map(self):
        # Same gap as the eat map, construction branch: a
        # name-issued suspend must land in the unit -> SET map
        # under the resolved id, and nowhere else.
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            effective = self._finish_name_action(
                planner, "suspend_job",
                {"job_id": 5754, "unit": "Edëm Ulzesttulon"},
                {"job_id": 5754, "job_type": "PickupEquipment",
                 "suspend": True, "unit": 15196,
                 "unit_name": "Edëm Ulzesttulon"})
            self.assertTrue(effective)
            self.assertEqual(planner._construction_suspended,
                             {15196: {5754}})
            self.assertEqual(planner._eat_suspended, {})
            planner.journal.close()

    def test_name_resume_discards_resolved_unit_in_construction_map(self):
        # A name-issued resume discards just that job from the
        # set; the survivor stays (VG-35 shape).
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._construction_suspended = {15196: {5754, 5756}}
            effective = self._finish_name_action(
                planner, "resume_job",
                {"job_id": 5754, "unit": "Edëm Ulzesttulon"},
                {"job_id": 5754, "job_type": "PickupEquipment",
                 "suspend": False, "unit": 15196,
                 "unit_name": "Edëm Ulzesttulon"})
            self.assertTrue(effective)
            self.assertEqual(planner._construction_suspended,
                             {15196: {5756}})
            planner.journal.close()

    def test_tick_records_second_suspend_alongside_first(self):
        # VG-35: the dwarf takes a new PickupEquipment job at
        # the first suspend's boundary — the second tick's
        # suspend ADDS to the set instead of replacing it.
        first = _construction_state()
        second = _construction_state(
            job={"type": "PickupEquipment", "id": 5756,
                 "pos": [29, 22, 180]},
            jobs=[_pickup_job_state(5754, suspend=True),
                  _pickup_job_state(5756),
                  _construction_job_state()])
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_result()):
                planner.tick(first, manager=True, sites=_sites())
                self.assertEqual(planner._construction_suspended,
                                 {15196: {5754}})
                planner.tick(second, manager=True, sites=_sites())
                self.assertEqual(planner._construction_suspended,
                                 {15196: {5754, 5756}})
            planner.journal.close()

    def test_tick_resume_discards_one_job_keeps_other(self):
        # VG-35: with only one action slot this tick, the first
        # resume (lowest job id) lands and the other stays in
        # the map for the next tick — no suspended job is lost
        # to a partial resume.
        cleared = _construction_state(
            job=None,
            jobs=[_pickup_job_state(5754, suspend=True),
                  _pickup_job_state(5756, suspend=True)],
            stage=3)
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp, max_actions=1)
            planner._construction_suspended = {15196: {5754, 5756}}
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_result()) as mock_act:
                planner.tick(cleared, manager=True, sites=_sites())
                self.assertEqual(planner._construction_suspended,
                                 {15196: {5756}})
                resumed = [c.kwargs["job_id"]
                           for c in mock_act.call_args_list
                           if c.args[1] == "resume_job"]
                self.assertEqual(resumed, [5754])
            planner.journal.close()

    def test_tick_prunes_vanished_job_keeps_survivor(self):
        # VG-35: one suspended job vanished while the
        # construction is still pending — the prune drops just
        # that job id, and the survivor stays (no resume fires
        # while a construction is pending).
        pending = _construction_state(
            job=None,
            jobs=[_pickup_job_state(5756, suspend=True),
                  _construction_job_state()])
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._construction_suspended = {15196: {5754, 5756}}
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_result()) as mock_act:
                planner.tick(pending, manager=True, sites=_sites())
                self.assertEqual(planner._construction_suspended,
                                 {15196: {5756}})
                self.assertFalse(any(
                    c.args[1] == "resume_job"
                    for c in mock_act.call_args_list))
            planner.journal.close()

    def test_tick_prunes_present_but_unsuspended_job_keeps_survivor(
            self):
        # Same rebuild+restore shape as the eat map, in the
        # shared prune body: job #5754 exists in the rewound
        # game but was never suspended there, so its record
        # drops — while #5756 (flag set) survives in the set,
        # and no resume fires while a construction is pending.
        pending = _construction_state(
            job=None,
            jobs=[_pickup_job_state(5754),
                  _pickup_job_state(5756, suspend=True),
                  _construction_job_state()])
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._construction_suspended = {15196: {5754, 5756}}
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_result()) as mock_act:
                planner.tick(pending, manager=True, sites=_sites())
                self.assertEqual(planner._construction_suspended,
                                 {15196: {5756}})
                self.assertFalse(any(
                    c.args[1] == "resume_job"
                    for c in mock_act.call_args_list))
            planner.journal.close()

    def test_tick_persistent_sequence_re_suspends_then_resumes_all(
            self):
        # VG-35 REFRAMED BAR (2026-11-30 ~14:40 UTC): the VG-34
        # proof replay closed via the PRUNE path — both suspended
        # jobs (#5774, #5844) vanished from the world jobs list
        # (prune events 6673/6760), freeing the one-record map,
        # so the resume half was never exercised. This test is
        # the counterfactual the reframe names: the suspended jobs
        # PERSIST. Tick 1 suspends GatherPlants #5774; tick 2 the
        # dwarf took PickupEquipment #5844 at the boundary while
        # #5774 is still in the jobs list — re-suspension fires
        # (the map holds both); tick 3 the construction clears
        # and BOTH jobs resume. No vanishing anywhere in the
        # sequence.
        first = _construction_state(
            job={"type": "GatherPlants", "id": 5774,
                 "pos": [1, 2, 3]},
            jobs=[{"id": 5774, "type": "GatherPlants",
                   "pos": [1, 2, 3], "suspend": False},
                  _construction_job_state()])
        second = _construction_state(
            job={"type": "PickupEquipment", "id": 5844,
                 "pos": [29, 22, 180]},
            jobs=[{"id": 5774, "type": "GatherPlants",
                   "pos": [1, 2, 3], "suspend": True},
                  _pickup_job_state(5844),
                  _construction_job_state()])
        cleared = _construction_state(
            job=None,
            jobs=[{"id": 5774, "type": "GatherPlants",
                   "pos": [1, 2, 3], "suspend": True},
                  _pickup_job_state(5844, suspend=True)],
            stage=3)
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_result()) as mock_act:
                planner.tick(first, manager=True, sites=_sites())
                self.assertEqual(planner._construction_suspended,
                                 {15196: {5774}})
                planner.tick(second, manager=True, sites=_sites())
                self.assertEqual(planner._construction_suspended,
                                 {15196: {5774, 5844}})
                planner.tick(cleared, manager=True, sites=_sites())
                self.assertEqual(planner._construction_suspended, {})
                resumed = sorted(
                    c.kwargs["job_id"]
                    for c in mock_act.call_args_list
                    if c.args[1] == "resume_job")
                self.assertEqual(resumed, [5774, 5844])
            planner.journal.close()

    def test_status_counts_suspended_jobs_not_units(self):
        # VG-35: status() reports the number of suspended JOBS
        # (two for one unit with two suspensions), so the
        # live-proof can see a stuck resume.
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp)
            planner._construction_suspended = {15196: {5754, 5756}}
            self.assertEqual(
                planner.status()["construction_suspended_jobs"], 2)
            planner.journal.close()


class TestDistressDrinkClause(unittest.TestCase):
    """M8 (error surfacing): the planner's distress-log
    decision — the journalled copy of the Attention distress
    item — carries the same drink reconciliation."""

    def _distress(self, drink_units):
        state = load_state()
        _set_stock(state, drink_units=drink_units)
        state["units"]["citizens"][0]["counters"]["thirst"] = 30000
        decisions = decide(state)
        found = [d for d in decisions
                 if d.goal_key == "needs:distress"]
        self.assertEqual(len(found), 1)
        return found[0].reason

    def test_thirsty_drink_zero_says_brew(self):
        self.assertIn("1 thirsty and drink is 0 — brew",
                      self._distress(0))

    def test_thirsty_drink_in_stock_is_transient(self):
        self.assertIn(
            "1 thirsty, but drink 49 is in stock — thirst is "
            "transient, they will drink",
            self._distress(49))

    def test_no_thirsty_renders_no_clause(self):
        # A starving-only citizen fires the distress log, but
        # the clause is about thirst vs drink — so the reason
        # keeps its old shape with nothing appended.
        state = load_state()
        _set_stock(state, drink_units=0)
        state["units"]["citizens"][0]["counters"]["hunger"] = 50000
        decisions = decide(state)
        found = [d for d in decisions
                 if d.goal_key == "needs:distress"]
        self.assertEqual(len(found), 1)
        self.assertNotIn("transient", found[0].reason)
        self.assertNotIn("brew", found[0].reason)
        self.assertIn("check drink/food stocks first",
                      found[0].reason)


class DecideDeathDiagnosisTests(unittest.TestCase):
    """R3-P2-2: the planner reads death diagnoses (rule 2d).

    The fixture fort is year 306, year_tick 21290 (absolute tick
    123,400,490), 7 citizens, drink 60, food 45, no Still or
    Kitchen — so no level rule fires at those stocks, and any
    brew/cook decision below is the death rule's, not a level
    rule's.
    """

    NOW = 306 * 403200 + 21290
    BOX = (70, 87, 175, 92, 98, 175)

    #: The fort the decide() calls below are for (the current
    #: save dir); other-fort deaths must not count.
    FORT = "region5-00245-04-20"
    FORT_BACKUP = "region5-00245-04-20-00245-06-05"
    FORT_OTHER = "region2-00125-04-01"

    def _death(self, unit_id, tick, cause, fort=None):
        row = {"unit_id": unit_id, "tick": tick, "cause": cause,
               "history_ref": str(tick - 1200)}
        if fort is not None:
            row["fort"] = fort
        return row

    def _thirst(self, days_ago=1, unit_id=501, fort=None):
        return self._death(
            unit_id, self.NOW - days_ago * 1200,
            "died of thirst (thirst counter 21000, drinks at "
            "20,000; no drink available)",
            fort=fort)

    def _hunger(self, days_ago=1, unit_id=502, fort=None):
        return self._death(
            unit_id, self.NOW - days_ago * 1200,
            "died of hunger (hunger counter 41000, eats at "
            "40,000; no food available)",
            fort=fort)

    def _insane_thirst(self, days_ago=1, unit_id=501, fort=None):
        # Stukos, at the fixture level: melancholy, thirst 73909.
        cause, _ = diagnose_death(
            unit_id, [{"tick": self.NOW - days_ago * 1200 - 1200,
                       "thirst": 73909, "hunger": 1000,
                       "sleepiness": 1000, "wounds": [],
                       "mood": 5, "mood_name": "Melancholy"}])
        return self._death(unit_id, self.NOW - days_ago * 1200,
                           cause, fort=fort)

    def _insane_hunger(self, days_ago=1, unit_id=502, fort=None):
        cause, _ = diagnose_death(
            unit_id, [{"tick": self.NOW - days_ago * 1200 - 1200,
                       "thirst": 1000, "hunger": 45000,
                       "sleepiness": 1000, "wounds": [],
                       "mood": 6, "mood_name": "Raving"}])
        return self._death(unit_id, self.NOW - days_ago * 1200,
                           cause, fort=fort)

    def _add_still(self, state, bid=10):
        entry = {"id": bid, "type": "Workshop", "type_id": 0,
                 "subtype": "Still",
                 "x1": 88, "y1": 85, "x2": 90, "y2": 87, "z": 175,
                 "center": [89, 86, 175], "construction_stage": 3,
                 "jobs": 0, "contained_items": 0}
        state["buildings"]["list"].append(entry)
        summary = state["buildings"]["summary"]
        for e in summary:
            if e["type"] == "Workshop":
                e["count"] += 1
                break
        else:
            summary.append({"type": "Workshop", "count": 1})
        state["buildings"]["count"] = len(state["buildings"]["list"])

    def _set_plants(self, state, units):
        state["stocks"]["by_material"] = [
            {"type": "PLANT", "units": units,
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL"}]

    def _death_keys(self, decisions):
        return [d.goal_key for d in decisions
                if d.goal_key.endswith(":death")
                or d.goal_key in ("drink:death:held",
                                  "food:death:held")]

    def test_recent_thirst_death_brews_above_warn(self):
        # Drink 60 is above warn (20 for 7 citizens): no level
        # rule brews, but a dwarf died of thirst yesterday.
        # 1 brewer in the fixture, so the held-brew cap
        # (stuck-brew-jobs, 2 per brewer) binds the death brew
        # at 2, not the old x5.
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 10)
        decisions = decide(state, deaths=[self._thirst()])
        brews = [d for d in decisions
                 if d.goal_key == "drink:brew:death"]
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].action, "queue_job")
        self.assertEqual(brews[0].kwargs["job"], "brew")
        self.assertEqual(brews[0].kwargs["building_id"], 10)
        self.assertEqual(brews[0].kwargs["count"], 2)
        self.assertEqual(brews[0].priority, 1)
        self.assertIn("died of thirst", brews[0].reason)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "drink:brew"])

    def test_recent_hunger_death_cooks_above_warn(self):
        # Eat-now 50 is above warn (15): no level rule cooks.
        state = load_state()
        _set_stock(state, edible_raw_units=50)
        _add_building(state, "Workshop", "Kitchen", bid=11)
        decisions = decide(state, deaths=[self._hunger()])
        cooks = [d for d in decisions
                 if d.goal_key == "food:cook:death"]
        self.assertEqual(len(cooks), 1)
        self.assertEqual(cooks[0].action, "manager_order_create")
        self.assertEqual(cooks[0].kwargs,
                         {"job_type": "PrepareMeal", "amount": 2})
        self.assertEqual(cooks[0].priority, 1)
        self.assertIn("died of hunger", cooks[0].reason)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "food:cook"])

    def test_warn_brew_upgraded_to_death_priority(self):
        # Drink 20 is at warn: the level rule brews at P2
        # (brew-warn-priority; was P3). The
        # death escalates it to P1 under the :death key instead
        # of queueing a second brew.
        state = load_state()
        _set_stock(state, drink_units=20)
        self._add_still(state)
        self._set_plants(state, 10)
        plain = decide(state)
        self.assertEqual(
            [d.priority for d in plain
             if d.goal_key == "drink:brew"], [2])
        got = decide(state, deaths=[self._thirst()])
        brews = [d for d in got if "brew" in d.goal_key
                 and d.domain == "needs"]
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].goal_key, "drink:brew:death")
        self.assertEqual(brews[0].priority, 1)
        self.assertIn("died of thirst", brews[0].reason)

    def test_critical_brew_rekeyed_not_duplicated(self):
        # Drink 2 is critical: the level rule already brews at
        # P1. The death re-keys it, it does not double it.
        state = load_state()
        _set_stock(state, drink_units=2)
        self._add_still(state)
        self._set_plants(state, 10)
        got = decide(state, deaths=[self._thirst()])
        brews = [d for d in got if "brew" in d.goal_key
                 and d.domain == "needs"]
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].goal_key, "drink:brew:death")
        self.assertEqual(brews[0].priority, 1)

    def test_thirst_death_gathers_when_no_brewable(self):
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 0)
        got = decide(state, gather_box=self.BOX,
                     deaths=[self._thirst()])
        gathers = [d for d in got
                   if d.goal_key == "drink:gather:death"]
        self.assertEqual(len(gathers), 1)
        self.assertEqual(gathers[0].action, "designate_gather")
        self.assertEqual(gathers[0].kwargs["box"], list(self.BOX))
        self.assertEqual(gathers[0].priority, 1)

    def test_thirst_death_gathers_when_brew_short_on_plants(self):
        # Brew-short (2026-12-05): 18 brewable units but 0
        # stacks, so the fail-fast refuses every brew — the
        # death response is the gather, not the "no brew path"
        # held note.
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 18)
        _set_stock(state, brewable_stacks=0, empty_barrels=9)
        got = decide(state, gather_box=self.BOX,
                     deaths=[self._thirst()])
        gathers = [d for d in got
                   if d.goal_key == "drink:gather:death"]
        self.assertEqual(len(gathers), 1)
        self.assertEqual(gathers[0].action, "designate_gather")
        self.assertEqual(gathers[0].kwargs["box"], list(self.BOX))
        self.assertEqual(gathers[0].priority, 1)
        self.assertIn("died of thirst", gathers[0].reason)
        self.assertFalse([d for d in got
                          if d.goal_key == "drink:death:held"])

    def test_thirst_death_brew_short_reason_names_stacks(self):
        # Same shape as above: the death-branch brew-short
        # reason names the stacks, not just the units — 0 stacks
        # is why no brew can land, and the 18u in stock is the
        # figure that would otherwise mislead.
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 18)
        _set_stock(state, brewable_stacks=0, empty_barrels=9)
        got = decide(state, gather_box=self.BOX,
                     deaths=[self._thirst()])
        gathers = [d for d in got
                   if d.goal_key == "drink:gather:death"]
        self.assertEqual(len(gathers), 1)
        self.assertIn(
            "no brew can land for lack of brewable plants "
            "(0 stacks, 0 held by queued/in-progress brews; "
            "18u in stock)", gathers[0].reason)

    def test_thirst_death_no_still_builds_still(self):
        state = load_state()
        got = decide(state, sites=_sites(),
                     deaths=[self._thirst()])
        builds = [d for d in got
                  if d.goal_key == "drink:still:death"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].action, "build_workshop")
        self.assertEqual(builds[0].kwargs["kind"], "still")
        self.assertEqual(builds[0].priority, 1)

    def test_thirst_death_no_path_names_block(self):
        # Still standing, nothing brewable, no gather box: the
        # death is named, not silent — a log decision.
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 0)
        got = decide(state, deaths=[self._thirst()])
        held = [d for d in got
                if d.goal_key == "drink:death:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")
        self.assertIn("died of thirst", held[0].reason)
        self.assertIn("no brewable plants", held[0].reason)

    def test_hunger_death_gathers_when_nothing_to_cook(self):
        state = load_state()
        _set_stock(state, edible_raw_units=50, food_stacks=0)
        _add_building(state, "Workshop", "Kitchen", bid=11)
        got = decide(state, gather_box=self.BOX,
                     deaths=[self._hunger()])
        gathers = [d for d in got
                   if d.goal_key == "food:gather:death"]
        self.assertEqual(len(gathers), 1)
        self.assertEqual(gathers[0].action, "designate_gather")
        self.assertEqual(gathers[0].priority, 1)

    def test_old_and_other_year_deaths_ignored(self):
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 10)
        old = [self._thirst(days_ago=20),
               self._death(503, 305 * 403200 + 21290,
                           "died of thirst (thirst counter 21000, "
                           "drinks at 20,000; no drink available)"),
               self._death(504, self.NOW + 1200,
                           "died of thirst (thirst counter 21000, "
                           "drinks at 20,000; no drink available)")]
        got = decide(state, deaths=old)
        self.assertEqual(self._death_keys(got), [])

    def test_refuted_death_ignored(self):
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 10)
        death = self._thirst()
        got = decide(state, deaths=[death],
                     refuted_deaths={(death["unit_id"],
                                      death["tick"])})
        self.assertEqual(self._death_keys(got), [])
        # The same pair as a dict mapping (the Journal shape)
        # refutes too.
        got = decide(state, deaths=[death],
                     refuted_deaths={(death["unit_id"],
                                      death["tick"]): 99999999})
        self.assertEqual(self._death_keys(got), [])

    def test_other_fort_death_ignored(self):
        # Same-year thirst death from another fort: the year
        # filter cannot separate it, the fort guard must.
        # (Gate fix, 2026-12-04: the brief requires the fort
        # attribution guard "once merged" — c562f1d — and the
        # track shipped the year filter only.)
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 10)
        death = self._thirst(fort=self.FORT_OTHER)
        got = decide(state, deaths=[death],
                     fort_save_dir=self.FORT)
        self.assertEqual(self._death_keys(got), [])
        # The helper itself, same case.
        self.assertEqual(
            recent_death_needs(
                [death], None, self.NOW, 306, self.FORT),
            {"thirst": 0, "hunger": 0,
             "thirst_tick": None, "hunger_tick": None})

    def test_same_fort_death_counts(self):
        # Exact save dir, and a dated-backup reload of the same
        # fort (same_fort_save): both count.
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 10)
        for fort in (self.FORT, self.FORT_BACKUP):
            with self.subTest(fort=fort):
                death = self._thirst(fort=fort)
                got = decide(state, deaths=[death],
                             fort_save_dir=self.FORT)
                self.assertEqual(
                    len([d for d in got
                         if d.goal_key == "drink:brew:death"]), 1)

    def test_unattributed_death_fails_open(self):
        # No fort key (pre-column row) and no current dir both
        # fail open to the year filter — the row counts, never
        # dropped. A malformed (non-string) fort counts too.
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 10)
        got = decide(state, deaths=[self._thirst()],
                     fort_save_dir=self.FORT)
        self.assertEqual(len([d for d in got
                              if d.goal_key == "drink:brew:death"]),
                         1)
        got = decide(state,
                     deaths=[self._thirst(fort=self.FORT)],
                     fort_save_dir="")
        self.assertEqual(len([d for d in got
                              if d.goal_key == "drink:brew:death"]),
                         1)
        got = decide(state, deaths=[self._thirst(fort=42)],
                     fort_save_dir=self.FORT)
        self.assertEqual(len([d for d in got
                              if d.goal_key == "drink:brew:death"]),
                         1)

    def test_non_actionable_causes_ignored(self):
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 10)
        _add_building(state, "Workshop", "Kitchen", bid=11)
        causes = [
            "died of wounds (3 wounds in the last sample)",
            "died while exhausted (sleepiness 51000, sleeps at "
            "50,000)",
            "unknown cause — no need at threshold, no wounds in "
            "the last sample",
            # A report-derived unknown that MENTIONS thirst is
            # still unknown, not a diagnosis.
            "unknown cause — last report: Urist died of thirst",
        ]
        for cause in causes:
            with self.subTest(cause=cause[:30]):
                death = self._death(505, self.NOW - 1200, cause)
                got = decide(state, deaths=[death])
                self.assertEqual(self._death_keys(got), [])

    def test_malformed_deaths_never_raise(self):
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 10)
        malformed = [
            "junk", None, 42, {"unit_id": True, "tick": 1,
                               "cause": "died of thirst"},
            {"unit_id": 501, "tick": "x",
             "cause": "died of thirst"},
            {"unit_id": 501, "tick": self.NOW - 1200},
            {"tick": self.NOW - 1200,
             "cause": "died of thirst"},
            {"unit_id": 501, "tick": self.NOW - 1200,
             "cause": 42},
        ]
        for bad in (malformed, "junk", None, 42):
            with self.subTest(deaths=repr(bad)[:40]):
                got = decide(state, deaths=bad,
                             refuted_deaths="junk")
                self.assertEqual(self._death_keys(got), [])
        # A valid death carrying an extra key still counts —
        # the parser reads the fields it needs, nothing more.
        extra = dict(self._thirst())
        extra["extra"] = object()
        got = decide(state, deaths=[extra])
        self.assertEqual(len([d for d in got
                              if d.goal_key == "drink:brew:death"]),
                         1)
        # Malformed refuted pairs never refute a real death.
        got = decide(state, deaths=[self._thirst()],
                     refuted_deaths=[("x", 1), (501,), "junk"])
        self.assertEqual(len([d for d in got
                              if d.goal_key == "drink:brew:death"]),
                         1)

    def test_recent_death_needs_counts(self):
        # The helper itself: counts + latest tick, guards in one
        # place.
        self.assertEqual(
            recent_death_needs(
                [self._thirst(days_ago=1),
                 self._thirst(days_ago=3, unit_id=506),
                 self._hunger(days_ago=2)],
                None, self.NOW, 306),
            {"thirst": 2, "hunger": 1,
             "thirst_tick": self.NOW - 1200,
             "hunger_tick": self.NOW - 2400})
        # No clock, no year: abstains.
        self.assertEqual(
            recent_death_needs([self._thirst()], None, None, 306),
            {"thirst": 0, "hunger": 0,
             "thirst_tick": None, "hunger_tick": None})
        self.assertEqual(
            recent_death_needs([self._thirst()], None, self.NOW,
                               "306"),
            {"thirst": 0, "hunger": 0,
             "thirst_tick": None, "hunger_tick": None})

    def test_insane_thirst_death_brews_nothing(self):
        # Stukos, at the fixture level: drink 60, still idle,
        # plants in stock — the death rule would brew on a sane
        # death, and brews nothing on the insane one.
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 10)
        decisions = decide(state, deaths=[self._insane_thirst()])
        self.assertEqual(self._death_keys(decisions), [])
        self.assertFalse([d for d in decisions
                          if d.goal_key == "drink:brew:death"])

    def test_insane_hunger_death_cooks_nothing(self):
        state = load_state()
        _set_stock(state, edible_raw_units=50)
        _add_building(state, "Workshop", "Kitchen", bid=11)
        decisions = decide(state, deaths=[self._insane_hunger()])
        self.assertEqual(self._death_keys(decisions), [])
        self.assertFalse([d for d in decisions
                          if d.goal_key == "food:cook:death"])

    def test_recent_death_needs_excludes_insane(self):
        # One sane thirst death + one insane: only the sane one
        # counts; an insane death alone counts as nothing.
        self.assertEqual(
            recent_death_needs(
                [self._thirst(days_ago=1),
                 self._insane_thirst(days_ago=2, unit_id=506)],
                None, self.NOW, 306),
            {"thirst": 1, "hunger": 0,
             "thirst_tick": self.NOW - 1200,
             "hunger_tick": None})
        self.assertEqual(
            recent_death_needs([self._insane_thirst()], None,
                               self.NOW, 306),
            {"thirst": 0, "hunger": 0,
             "thirst_tick": None, "hunger_tick": None})
        self.assertEqual(
            recent_death_needs(
                [self._hunger(days_ago=1),
                 self._insane_hunger(days_ago=2, unit_id=507)],
                None, self.NOW, 306),
            {"thirst": 0, "hunger": 1,
             "thirst_tick": None,
             "hunger_tick": self.NOW - 1200})

    def test_decide_tick_threading_with_real_store_and_journal(self):
        # The daemon's inputs, end to end through _decide_tick:
        # a real Store row + a real journal death_refuted row.
        # The refuted death stays out; the live one brews.
        state = load_state()
        self._add_still(state)
        self._set_plants(state, 10)
        live = self._thirst(days_ago=1, unit_id=501)
        refuted = self._thirst(days_ago=1, unit_id=502)
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "world.db")
            store.record_death(live["tick"], live["unit_id"],
                               live["cause"], live["history_ref"],
                               fort=self.FORT)
            store.record_death(refuted["tick"],
                               refuted["unit_id"],
                               refuted["cause"],
                               refuted["history_ref"],
                               fort=self.FORT_OTHER)
            journal = Journal(Path(tmp) / "j.db")
            journal.log_event(
                "death_refuted",
                refuted_death_detail(RefutedDeath(
                    refuted["unit_id"], refuted["tick"],
                    refuted["tick"] + 5000)),
                tick=refuted["tick"])
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0, max_actions_per_tick=2)
            decisions, decider, _fallback = planner._decide_tick(
                state, deaths=store.deaths(),
                refuted_deaths=journal_refuted_deaths(journal),
                fort_save_dir=self.FORT,
                sites=_sites())
            brews = [d for d in decisions
                     if d.goal_key == "drink:brew:death"]
            self.assertEqual(decider, "rule")
            self.assertEqual(len(brews), 1)
            self.assertIn("1 dwarf died of thirst",
                          brews[0].reason)
            journal.close()

    def test_both_needs_fire_together(self):
        # One thirst death + one hunger death: both responses,
        # one corrective per need.
        state = load_state()
        _set_stock(state, edible_raw_units=50)
        self._add_still(state)
        self._set_plants(state, 10)
        _add_building(state, "Workshop", "Kitchen", bid=11)
        got = decide(state, deaths=[self._thirst(),
                                    self._hunger()])
        self.assertEqual(len([d for d in got
                              if d.goal_key == "drink:brew:death"]),
                         1)
        self.assertEqual(len([d for d in got
                              if d.goal_key == "food:cook:death"]),
                         1)


class DecideIdleHandsAndMeetingAreaTests(unittest.TestCase):
    """Rules 1h/1i (idle-and-breaking-dwarf): mass idleness
    assigns idle dwarves to waiting work; a breaking dwarf
    with a deeply unmet Socialize need gets a meeting area."""

    def _citizen(self, cid, idle=True, category=3, labors=(),
                 needs=None):
        c = {"id": cid, "name": f"Dwarf {cid}",
             "profession": "Peasant", "idle": idle,
             "pos": [90 + cid, 90, 175],
             "stress": {"level": 0, "category": category},
             "labors": list(labors),
             "mood_name": "none"}
        if needs is not None:
            c["needs"] = needs
        return c

    def _state(self, citizens, jobs=(), buildings=()):
        return {
            "status": {"year_tick": 200000, "year": 334,
                       "paused": True,
                       "population": {"animals": 0}},
            "stocks": {"drink_units": 100, "food_units": 100,
                       "edible_raw_units": 100, "wood_units": 50,
                       "stone_units": 10, "seeds_units": 10,
                       "food_stacks": 10},
            "units": {"citizens": citizens, "hostiles": []},
            "buildings": {"list": list(buildings), "summary": [],
                          "count": len(buildings)},
            "jobs": {"list": list(jobs), "manager_orders": []},
            "items": {"by_type": [], "picks": {}},
        }

    def _idle_citizens(self):
        citizens = [self._citizen(i, idle=True)
                    for i in range(6)]
        citizens.append(self._citizen(100, idle=False))
        return citizens

    def test_idle_hands_toggles_herbalist(self):
        state = self._state(
            self._idle_citizens(),
            jobs=[{"type": "GatherPlants", "id": i}
                  for i in range(3)])
        decisions = decide(state, sites=_sites())
        toggles = [d for d in decisions
                   if d.goal_key.startswith("idle:labor:")]
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].action, "labor_toggle")
        self.assertEqual(toggles[0].kwargs["labor"], "HERBALIST")
        self.assertEqual(toggles[0].kwargs["unit"], 0)
        self.assertIn("6 of 7 adult dwarves are idle",
                      toggles[0].reason)

    def test_idle_hands_silent_without_mass_idleness(self):
        citizens = [self._citizen(i, idle=True)
                    for i in range(2)]
        citizens += [self._citizen(100 + i, idle=False)
                     for i in range(5)]
        state = self._state(
            citizens,
            jobs=[{"type": "GatherPlants", "id": 1}])
        decisions = decide(state, sites=_sites())
        self.assertFalse([d for d in decisions
                          if d.goal_key.startswith("idle:")])

    def test_idle_hands_silent_when_no_waiting_work(self):
        state = self._state(self._idle_citizens())
        decisions = decide(state, sites=_sites())
        self.assertFalse([d for d in decisions
                          if d.goal_key.startswith("idle:")])

    def test_meeting_area_for_breaking_dwarf(self):
        needs = [{"need": "Socialize", "level": 1,
                  "focus": -30000}]
        breaking = self._citizen(5073, idle=True, category=0,
                                 needs=needs)
        citizens = [breaking] + \
            [self._citizen(i, idle=False) for i in range(1, 7)]
        state = self._state(citizens)
        decisions = decide(state, sites=_sites())
        zones = [d for d in decisions
                 if d.goal_key == "needs:meeting-area"]
        self.assertEqual(len(zones), 1)
        self.assertEqual(zones[0].action, "create_zone")
        self.assertEqual(zones[0].kwargs["zone_type"],
                         "meeting_area")
        self.assertEqual(zones[0].kwargs["pos"], [97, 96, 175])
        self.assertIn("Dwarf 5073", zones[0].reason)

    def test_meeting_area_for_highly_stressed_dwarf(self):
        # The early band (breaking-dwarf-early-response): Fikod
        # was highly stressed for a week before he tipped into
        # raving; by category 0 he was already unreachable.
        needs = [{"need": "Socialize", "level": 1,
                  "focus": -30000}]
        stressed = self._citizen(5074, idle=True, category=1,
                                 needs=needs)
        citizens = [stressed] + \
            [self._citizen(i, idle=False) for i in range(1, 7)]
        state = self._state(citizens)
        decisions = decide(state, sites=_sites())
        zones = [d for d in decisions
                 if d.goal_key == "needs:meeting-area"]
        self.assertEqual(len(zones), 1)
        self.assertEqual(zones[0].action, "create_zone")
        self.assertIn("highly stressed", zones[0].reason)

    def test_meeting_area_silent_when_area_exists(self):
        needs = [{"need": "Socialize", "level": 1,
                  "focus": -30000}]
        breaking = self._citizen(5073, idle=True, category=0,
                                 needs=needs)
        citizens = [breaking] + \
            [self._citizen(i, idle=False) for i in range(1, 7)]
        zone = {"id": 9, "type": "Civzone",
                "zone_kind": "meeting_area",
                "x1": 90, "y1": 90, "x2": 92, "y2": 92, "z": 175,
                "center": [91, 91, 175], "construction_stage": 3,
                "jobs": 0, "contained_items": 0}
        state = self._state(citizens, buildings=[zone])
        decisions = decide(state, sites=_sites())
        self.assertFalse([d for d in decisions
                          if d.goal_key == "needs:meeting-area"])

    def test_zone_claim_excludes_workshop_site(self):
        # A meeting-area zone claimed this tick is not offered
        # to a later build rule: the slab mason's build (rule
        # 4a, re-pinned through _first_free_site) takes a
        # different site. The ghost name drives 4a; the breaking
        # dwarf drives 1h; a MASON holder makes 4a's step the
        # build itself (without one the step is the labor
        # toggle, not a build). Both fire on one tick and their
        # sites differ.
        needs = [{"need": "Socialize", "level": 1,
                  "focus": -30000}]
        breaking = self._citizen(5073, idle=True, category=0,
                                 needs=needs)
        citizens = [breaking,
                    self._citizen(1, idle=False,
                                  labors=["MASON"])] + \
            [self._citizen(i, idle=False) for i in range(2, 7)]
        state = self._state(citizens)
        decisions = decide(state, sites=_sites(),
                           ghost_name="Litast")
        zone = [d for d in decisions
                if d.goal_key == "needs:meeting-area"]
        self.assertEqual(len(zone), 1)
        self.assertEqual(zone[0].kwargs["pos"], [97, 96, 175])
        builds = [d for d in decisions
                  if d.action == "build_workshop"]
        self.assertTrue(builds, "no build fired to compare")
        for b in builds:
            self.assertNotEqual(b.kwargs["pos"],
                                zone[0].kwargs["pos"])



class DecideSlabStoneZeroTests(unittest.TestCase):
    """Rule 4a at stone 0 (ghost-slab-stone-zero): the chain digs
    for stone instead of going silent, or logs the diagnosis
    when no stone-bearing site can be named. The fixture fort
    (Athelunol dump) is stone 0 with an able MINE holder
    (citizen 15196, stress category 3) and no picks section
    (unknown, never a hold) — the §5 gates pass on it."""

    def _site(self, **kw):
        site = {"stairs": (97, 97, 175),
                "room": (94, 94, 174, 100, 100, 174),
                "surface_z": 175}
        site.update(kw)
        return site

    def test_ghost_stone_zero_digs_for_slab(self):
        # Mason missing, stone 0, site on hand: exactly one dig.
        # Stone-supply: the reserve dig (needs P2) and the slab
        # dig (production P4) are identical action + kwargs, so
        # dedup keeps the P2 copy — the dig runs in the survival
        # budget and the slab chain retries on the stone.
        state = load_state()
        site = self._site()
        decisions = decide(state, dig_site=site, sites=_sites(),
                           ghost_name="Litast")
        digs = [d for d in decisions
                if d.action == "dig_to_completion"]
        self.assertEqual(len(digs), 1)
        dig = digs[0]
        self.assertEqual(dig.goal_key, "expansion:dig")
        self.assertEqual((dig.priority, dig.domain), (2, "needs"))
        self.assertIn("stone 0u", dig.reason)
        plan = next_dig_plan(site)
        self.assertEqual(dig.kwargs["box"], plan["box"])
        self.assertEqual(dig.kwargs["mode"], plan["mode"])
        self.assertEqual(dig.kwargs["surface_z"], plan["surface_z"])
        self.assertEqual(dig.kwargs["entrance"], plan["entrance"])
        self.assertFalse([d for d in decisions
                          if d.goal_key == "slab:dig"])

    def test_ghost_stone_zero_mason_present_digs(self):
        state = load_state()
        _add_building(state, "Workshop", subtype="Masons")
        decisions = decide(state, dig_site=self._site(),
                           sites=_sites(), ghost_name="Litast")
        digs = [d for d in decisions
                if d.action == "dig_to_completion"]
        self.assertEqual(len(digs), 1)
        self.assertEqual(digs[0].goal_key, "expansion:dig")

    def test_ghost_stone_zero_no_site_logs_diagnosis(self):
        state = load_state()
        decisions = decide(state, dig_site=None, sites=_sites(),
                           ghost_name="Litast")
        held = [d for d in decisions
                if d.goal_key == "slab:dig:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")
        self.assertIn("Litast", held[0].reason)
        self.assertIn("stone is 0u", held[0].reason)
        self.assertIn("dig down for stone", held[0].reason)
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])

    def test_no_able_miner_stays_silent(self):
        # The §5 hold log names the blocker; the chain queues no
        # dig nobody can claim.
        state = load_state()
        for c in state["units"]["citizens"]:
            if "MINE" in (c.get("labors") or []):
                c["stress"] = {"level": 0, "category": 0}
        decisions = decide(state, dig_site=self._site(),
                           sites=_sites(), ghost_name="Litast")
        self.assertFalse([d for d in decisions
                          if d.goal_key == "slab:dig"])
        self.assertTrue([d for d in decisions
                         if d.goal_key == "expansion:dig:held"])

    def test_no_pick_stays_silent(self):
        state = load_state()
        state["items"]["picks"] = {"in_play": 0, "on_ground": 0,
                                   "held_by_citizen": 0,
                                   "forbidden": 0}
        decisions = decide(state, dig_site=self._site(),
                           sites=_sites(), ghost_name="Litast")
        self.assertFalse([d for d in decisions
                          if d.goal_key == "slab:dig"])
        self.assertTrue([d for d in decisions
                         if d.goal_key == "expansion:dig:held"])

    def test_no_ghost_keeps_expansion_dig(self):
        # No ghost known: the route does not run, and the §5 dig
        # is untouched — the fix changes nothing there.
        state = load_state()
        decisions = decide(state, dig_site=self._site(),
                           sites=_sites())
        digs = [d for d in decisions
                if d.action == "dig_to_completion"]
        self.assertEqual(len(digs), 1)
        self.assertEqual(digs[0].goal_key, "expansion:dig")
        self.assertFalse([d for d in decisions
                          if d.goal_key.startswith("slab:")])

    def test_drink_crisis_does_not_yield_slab_dig(self):
        # Deliberately NO drink yield on the dig: stone-supply
        # runs it at needs P2 in parallel with the drink chain
        # (the wood-supply shape), so drink 0 + an idle still
        # queues drink:brew and the dig fires alongside it.
        state = load_state()
        _set_stock(state, drink_stacks=0, drink_units=0)
        _add_building(state, "Workshop", subtype="Still")
        decisions = decide(state, dig_site=self._site(),
                           sites=_sites(), ghost_name="Litast")
        self.assertTrue([d for d in decisions
                         if d.goal_key == "drink:brew"])
        digs = [d for d in decisions
                if d.action == "dig_to_completion"]
        self.assertEqual(len(digs), 1)
        self.assertEqual(digs[0].goal_key, "expansion:dig")


class DecideLastDwarfSlabStoneZeroTests(unittest.TestCase):
    """Rule 1d2 at stone 0 (ghost-slab-chain-stone-zero): the
    last-dwarf-insane diagnosis used to call next_slab_step in
    the old form (no dig plan, no gates), so with a workshop
    present and stone 0 it logged "no slab can be made and no
    mason's workshop built" — false about the workshop, naming
    no dig — in the same tick rule 4a queued the slab dig. The
    1d2 call now rides the shared dig gate, and the stone-0
    text names the dig and the gate holding it. The state is
    the live Logem shape (_eat_state sole=True: citizen 15196,
    the able MINE holder, stress category 3); the fixture fort
    is stone 0. Gate note (insane-holder-counts, coordinator
    gate): the sole citizen is insane, so dig_allowed never
    passes in the genuine 1d2 shape — the "gates pass" legs
    below pin the miner blocker, not the dig."""

    def _state(self, mason=True, **kw):
        state = _eat_state(sole=True)
        citizen = state["units"]["citizens"][0]
        citizen["mood"] = 7
        citizen["mood_name"] = "Melancholy"
        if mason:
            _add_building(state, "Workshop", subtype="Masons")
        return state

    def _site(self, **kw):
        site = {"stairs": (97, 97, 175),
                "room": (94, 94, 174, 100, 100, 174),
                "surface_z": 175}
        site.update(kw)
        return site

    def _last_dwarf_row(self, decisions):
        rows = [d for d in decisions
                if d.goal_key == "survival:last-dwarf-insane"]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_1d2_names_miner_blocker_when_only_miner_insane(self):
        # Mason present, stone 0, site on hand — but the sole
        # citizen is insane, so the dig gate never passes here:
        # dig_allowed skips insane miners (insane-holder-counts),
        # and the 1d2 row names the true blocker instead of the
        # dig. No "no mason's workshop built" claim, and no
        # slab:dig — rule 4a rides the same gate, so the two
        # agree (the §5 hold names it too, that tick).
        state = self._state(mason=True)
        decisions = decide(state, dig_site=self._site(),
                           sites=_sites(), ghost_name="Litast")
        row = self._last_dwarf_row(decisions)
        self.assertIn("stone 0u", row.reason)
        self.assertIn("no miner able to dig", row.reason)
        self.assertIn("Melancholy (insane", row.reason)
        self.assertNotIn("no mason's workshop built", row.reason)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "slab:dig"])
        self.assertTrue([d for d in decisions
                         if d.goal_key == "expansion:dig:held"])

    def test_1d2_names_miner_blocker_when_mason_missing(self):
        # The earlier leg through the same diagnosis: no
        # mason's yet, stone 0 — same shape, the only miner is
        # the insane last dwarf, so the row names the miner
        # blocker, never the false workshop claim.
        state = self._state(mason=False)
        decisions = decide(state, dig_site=self._site(),
                           sites=_sites(), ghost_name="Litast")
        row = self._last_dwarf_row(decisions)
        self.assertIn("stone 0u", row.reason)
        self.assertIn("no miner able to dig", row.reason)
        self.assertNotIn("no mason's workshop built", row.reason)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "slab:dig"])

    def test_1d2_names_gate_blocker_when_no_miner(self):
        # Gates failing: no "no mason's workshop built" claim,
        # and the dig's real blocker is named (the §5 hold log
        # names it too, that tick).
        state = self._state(mason=True)
        state["units"]["citizens"][0]["stress"] = {
            "level": 0, "category": 0}
        decisions = decide(state, dig_site=self._site(),
                           sites=_sites(), ghost_name="Litast")
        row = self._last_dwarf_row(decisions)
        self.assertIn("stone 0u", row.reason)
        self.assertIn("digs down for stone", row.reason)
        self.assertIn("no miner able to dig", row.reason)
        self.assertNotIn("no mason's workshop built", row.reason)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "slab:dig"])
        self.assertTrue([d for d in decisions
                         if d.goal_key == "expansion:dig:held"])

    def test_1d2_names_miner_blocker_before_pick(self):
        # No pick either — but the miner gate fails first, so
        # the row names the miner blocker, not the pick. The
        # pick gate is unreachable in the genuine 1d2 shape
        # (the sole citizen is the insane miner).
        state = self._state(mason=True)
        state["items"]["picks"] = {"in_play": 0, "on_ground": 0,
                                   "held_by_citizen": 0,
                                   "forbidden": 0}
        decisions = decide(state, dig_site=self._site(),
                           sites=_sites(), ghost_name="Litast")
        row = self._last_dwarf_row(decisions)
        self.assertIn("stone 0u", row.reason)
        self.assertIn("no miner able to dig", row.reason)
        self.assertNotIn("no pick in play", row.reason)
        self.assertNotIn("no mason's workshop built", row.reason)

    def test_1d2_names_miner_blocker_when_no_site(self):
        # No site can be named — and no miner either. The row
        # names the miner blocker; no slab:dig:held is emitted
        # (rule 4a rides the same gate), the §5 hold carries it.
        state = self._state(mason=True)
        decisions = decide(state, dig_site=None,
                           sites=_sites(), ghost_name="Litast")
        row = self._last_dwarf_row(decisions)
        self.assertIn("stone 0u", row.reason)
        self.assertIn("no miner able to dig", row.reason)
        self.assertNotIn("no mason's workshop built", row.reason)
        self.assertFalse([d for d in decisions
                          if d.goal_key == "slab:dig:held"])
        self.assertTrue([d for d in decisions
                         if d.goal_key == "expansion:dig:held"])

    def test_1d2_control_stone_present_names_make(self):
        # No stone-0 control: stone on hand, mason present —
        # the lever is the make step, never "no slab route".
        state = self._state(mason=True)
        _set_stock(state, stone_units=1)
        decisions = decide(state, dig_site=self._site(),
                           sites=_sites(), ghost_name="Litast")
        row = self._last_dwarf_row(decisions)
        self.assertIn("slab route is the lever", row.reason)
        self.assertNotIn("no slab route", row.reason)


class SafetyNetTests(unittest.TestCase):
    """The safety net (breaking-dwarf-early-response): rules
    1f/1g/1h/1i fire on a MODEL tick too. Before this,
    _decide_tick returned the model's decisions whenever the
    model answered, so the rule engine — and these rules —
    only ran on model-failure ticks. S2 journal proof,
    2026-12-04: zero decisions ever with an ``idle:`` or
    ``needs:meeting-area`` goal key; all 382 rule rows are
    fallbacks; decisions 785–791 are all llm:deepseek-v4-flash.
    """

    def _citizen(self, cid, idle=True, category=3, labors=(),
                 needs=None):
        c = {"id": cid, "name": f"Dwarf {cid}",
             "profession": "Peasant", "idle": idle,
             "pos": [90 + cid, 90, 175],
             "stress": {"level": 0, "category": category},
             "labors": list(labors),
             "mood_name": "none"}
        if needs is not None:
            c["needs"] = needs
        return c

    def _state(self, citizens, jobs=(), buildings=()):
        return {
            "status": {"year_tick": 200000, "year": 334,
                       "paused": True,
                       "population": {"animals": 0}},
            "stocks": {"drink_units": 100, "food_units": 100,
                       "edible_raw_units": 100, "wood_units": 50,
                       "stone_units": 10, "seeds_units": 10,
                       "food_stacks": 10},
            "units": {"citizens": citizens, "hostiles": []},
            "buildings": {"list": list(buildings), "summary": [],
                          "count": len(buildings)},
            "jobs": {"list": list(jobs), "manager_orders": []},
            "items": {"by_type": [], "picks": {}},
        }

    def _breaking_state(self):
        needs = [{"need": "Socialize", "level": 1,
                  "focus": -30000}]
        citizens = [self._citizen(5073, idle=True, category=0,
                                  needs=needs)]
        citizens += [self._citizen(i, idle=True)
                     for i in range(6)]
        citizens.append(self._citizen(100, idle=False))
        jobs = [{"type": "GatherPlants", "id": i}
                for i in range(3)]
        return self._state(citizens, jobs=jobs)

    class _StubDecider:
        """A model decider returning fixed decisions (offline
        stand-in for llm:deepseek-v4-flash)."""

        def __init__(self, decisions):
            self._decisions = decisions

        def decide(self, snapshot_text, *, tick=None,
                   dig_site=None, buildings=None, jobs=None):
            return ModelAttempt(decisions=list(self._decisions),
                                decider="llm:stub-model",
                                fallback_reason=None)

    def _model_brew(self):
        return Decision(2, "needs", "brew drink now",
                        "model brew", "queue_job",
                        {"building_id": 1, "job": "brew",
                         "count": 1},
                        goal_key="queue_job:deadbeef")

    def _planner(self, tmp, decider, max_actions=2):
        journal = Journal(Path(tmp) / "j.db")
        return Planner(client=object(), journal=journal,
                       backoff_s=0.0,
                       max_actions_per_tick=max_actions,
                       model_decider=decider)

    def test_net_merges_on_model_tick(self):
        state = self._breaking_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(
                tmp, self._StubDecider([self._model_brew()]))
            decisions, decider, fallback = planner._decide_tick(
                state, sites=_sites(), snapshot_text="SNAPSHOT")
            self.assertEqual(decider, "llm:stub-model")
            self.assertIsNone(fallback)
            keys = {d.goal_key: d for d in decisions}
            # The model's own decision, credited to the tick.
            self.assertIn("queue_job:deadbeef", keys)
            self.assertIsNone(
                keys["queue_job:deadbeef"].decider)
            self.assertIsNone(
                keys["queue_job:deadbeef"].fallback_reason)
            # Rules 1h + 1i, credited to the rule engine.
            self.assertIn("needs:meeting-area", keys)
            self.assertIn("idle:labor:HERBALIST:0", keys)
            for key in ("needs:meeting-area",
                        "idle:labor:HERBALIST:0"):
                self.assertEqual(keys[key].decider, "rule")
                self.assertEqual(keys[key].fallback_reason,
                                 "safety_net")
            journal_rows = planner.journal.recent_decisions()
            self.assertEqual(journal_rows, [])
            planner.journal.close()

    def test_net_appoints_manager(self):
        # Rule 3 in the net: a missing manager on a model tick
        # appoints the first sane citizen — the same pick
        # decide() makes (DecideNoblesTests), credited to the
        # rule engine as a safety-net row.
        state = load_state()
        net = _safety_net_decisions(state, None, None, [],
                                    manager=False)
        appts = [d for d in net
                 if d.goal_key == "nobles:manager"]
        self.assertEqual(len(appts), 1)
        self.assertEqual(appts[0].action, "ui:appoint_noble")
        self.assertEqual(appts[0].kwargs["position"], "manager")
        self.assertEqual(appts[0].kwargs["unit_id"],
                         state["units"]["citizens"][0]["id"])
        self.assertEqual(appts[0].priority, 2)
        self.assertEqual(appts[0].decider, "rule")
        self.assertEqual(appts[0].fallback_reason,
                         SAFETY_NET_REASON)

    def test_net_skips_appoint_when_manager_present_or_unknown(self):
        state = load_state()
        for manager in (True, None):
            with self.subTest(manager=manager):
                net = _safety_net_decisions(state, None, None, [],
                                            manager=manager)
                self.assertFalse([d for d in net
                                  if d.goal_key == "nobles:manager"])

    def test_net_skips_appoint_in_backoff(self):
        # A failed appointment retries after 180s, like any
        # act() failure — the net does not re-propose it while
        # nobles:manager is in the backoff set.
        state = load_state()
        net = _safety_net_decisions(
            state, None, None, [], manager=False,
            blocked=frozenset({"nobles:manager"}))
        self.assertFalse([d for d in net
                          if d.goal_key == "nobles:manager"])

    def test_net_appoint_skips_insane_first_citizen(self):
        # Same pick as decide(): the insane first citizen is
        # skipped and the next sane one is appointed.
        state = load_state()
        first = state["units"]["citizens"][0]
        first["mood"] = 5
        first["mood_name"] = "Melancholy"
        net = _safety_net_decisions(state, None, None, [],
                                    manager=False)
        appts = [d for d in net
                 if d.goal_key == "nobles:manager"]
        self.assertEqual(len(appts), 1)
        self.assertEqual(appts[0].kwargs["unit_id"],
                         state["units"]["citizens"][1]["id"])

    def test_net_appoint_none_when_all_insane(self):
        # No sane candidate: the net stays silent (no appoint,
        # no log row — decide() owns the log on rule ticks).
        state = load_state()
        for c in state["units"]["citizens"]:
            c["mood"] = 6
            c["mood_name"] = "Raving"
        net = _safety_net_decisions(state, None, None, [],
                                    manager=False)
        self.assertFalse([d for d in net
                          if d.action == "ui:appoint_noble"])
        self.assertFalse([d for d in net
                          if d.goal_key == "nobles:manager"])

    def test_failed_ui_appoint_backs_off_next_tick(self):
        # End to end: a model tick proposes the appoint via the
        # net, the ui call fails with a named reason, and the
        # next tick does NOT re-propose it (180s backoff, like
        # any act() failure). Before the fix the failure recorded
        # no backoff, so the net re-proposed it every tick.
        state = load_state()
        called = []

        def fake_appoint(c, p, u, display=None):
            called.append((p, u, display))
            return {"ok": False,
                    "reason": "nobles screen did not appoint "
                              "Minkot Seshrakust as manager "
                              "(read-back: [])"}

        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(
                client=object(), journal=journal, backoff_s=60.0,
                max_actions_per_tick=5, display=":99",
                model_decider=self._StubDecider([]),
                ui_appoint=fake_appoint)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ActionResult(
                                ok=True, action="queue_job",
                                reason="brew queued")):
                first = planner.tick(state, manager=False,
                                     sites=_sites(),
                                     snapshot_text="SNAPSHOT")
                second = planner.tick(state, manager=False,
                                      sites=_sites(),
                                      snapshot_text="SNAPSHOT")
            journal.close()
        first_appts = [r for r in first
                       if r["goal_key"] == "nobles:manager"]
        self.assertEqual(len(first_appts), 1)
        self.assertFalse(first_appts[0]["ok"])
        self.assertEqual(len(called), 1)
        self.assertEqual(called[0][0], "manager")
        self.assertFalse([r for r in second
                          if r["goal_key"] == "nobles:manager"])

    def test_exception_ui_failure_does_not_back_off(self):
        # The "ui action ... failed:" shape is an exception
        # mid-run (unknown outcome — the keys may have landed),
        # so it never backs off: the next tick re-proposes.
        state = load_state()
        called = []

        def fake_appoint(c, p, u, display=None):
            called.append(1)
            raise RuntimeError("RPC down")

        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(
                client=object(), journal=journal, backoff_s=60.0,
                max_actions_per_tick=5, display=":99",
                model_decider=self._StubDecider([]),
                ui_appoint=fake_appoint)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ActionResult(
                                ok=True, action="queue_job",
                                reason="brew queued")):
                first = planner.tick(state, manager=False,
                                     sites=_sites(),
                                     snapshot_text="SNAPSHOT")
                second = planner.tick(state, manager=False,
                                      sites=_sites(),
                                      snapshot_text="SNAPSHOT")
            journal.close()
        self.assertEqual(len([r for r in first
                              if r["goal_key"] == "nobles:manager"]),
                         1)
        self.assertEqual(len([r for r in second
                              if r["goal_key"] == "nobles:manager"]),
                         1)
        self.assertEqual(len(called), 2)

    def test_net_fires_when_model_decides_nothing(self):
        # An idle model tick (empty decisions, not a failure)
        # still gets the intervention: the model decided
        # nothing, the fort still needs the meeting area.
        state = self._breaking_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp, self._StubDecider([]))
            decisions, decider, fallback = planner._decide_tick(
                state, sites=_sites(), snapshot_text="SNAPSHOT")
            self.assertEqual(decider, "llm:stub-model")
            self.assertIsNone(fallback)
            self.assertEqual(
                [d.goal_key for d in decisions
                 if d.goal_key == "needs:meeting-area"],
                ["needs:meeting-area"])
            planner.journal.close()

    def test_net_drops_when_model_orders_same_zone(self):
        # The model already created the meeting area (at a
        # different site): one zone suffices, no net copy.
        state = self._breaking_state()
        model_zone = Decision(5, "expansion",
                              "create a meeting area",
                              "model zone", "create_zone",
                              {"zone_type": "meeting_area",
                               "pos": [50, 50, 175], "width": 3,
                               "height": 3},
                              goal_key="create_zone:zone1")
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(
                tmp, self._StubDecider([model_zone]))
            decisions, _, _ = planner._decide_tick(
                state, sites=_sites(), snapshot_text="SNAPSHOT")
            zones = [d for d in decisions
                     if d.action == "create_zone"]
            self.assertEqual(len(zones), 1)
            self.assertIsNone(zones[0].decider)
            self.assertEqual(zones[0].kwargs["pos"],
                             [50, 50, 175])
            planner.journal.close()

    def test_net_drops_when_model_reuses_goal_key(self):
        # The model supplied the rule's stable goal key for
        # its own decision: the same goal, one decision.
        state = self._breaking_state()
        model_same_goal = Decision(
            2, "needs", "create a meeting area (model)",
            "model meeting area", "create_zone",
            {"zone_type": "meeting_area", "pos": [50, 50, 175],
             "width": 3, "height": 3},
            goal_key="needs:meeting-area")
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(
                tmp, self._StubDecider([model_same_goal]))
            decisions, _, _ = planner._decide_tick(
                state, sites=_sites(), snapshot_text="SNAPSHOT")
            zones = [d for d in decisions
                     if d.goal_key == "needs:meeting-area"]
            self.assertEqual(len(zones), 1)
            self.assertIsNone(zones[0].decider)
            planner.journal.close()

    def test_rule_tick_has_no_net_duplicate(self):
        # No decider: the rule engine decides, and the net
        # must not run on top of it (one meeting area, not
        # two copies of the same rule).
        state = self._breaking_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(tmp, None)
            decisions, decider, fallback = planner._decide_tick(
                state, sites=_sites(), snapshot_text="SNAPSHOT")
            self.assertEqual(decider, "rule")
            self.assertEqual(fallback, "decider_rule")
            zones = [d for d in decisions
                     if d.goal_key == "needs:meeting-area"]
            self.assertEqual(len(zones), 1)
            planner.journal.close()

    def test_tick_journals_net_rows_as_rule(self):
        # End to end through tick(): the model brew journals
        # as llm:stub-model, the 1h/1i rows as rule/safety_net
        # — and all execute, plus the production carpenter
        # build (RR3-5 remainder4: rule 4 rides the net).
        state = self._breaking_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = self._planner(
                tmp, self._StubDecider([self._model_brew()]),
                max_actions=3)
            ok_result = mock.Mock(ok=True, reason="ok",
                                  error_kind=None, fix=None,
                                  detail=None)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ok_result):
                records = planner.tick(
                    state, sites=_sites(),
                    snapshot_text="SNAPSHOT")
            rows = {r["goal_key"]: r
                    for r in planner.journal.recent_decisions()}
            self.assertEqual(rows["queue_job:deadbeef"]["decider"],
                             "llm:stub-model")
            self.assertIsNone(
                rows["queue_job:deadbeef"]["fallback_reason"])
            self.assertEqual(
                rows["queue_job:deadbeef"]["status"], "executed")
            for key in ("needs:meeting-area",
                        "idle:labor:HERBALIST:0",
                        "production:carpenter"):
                self.assertEqual(rows[key]["decider"], "rule")
                self.assertEqual(rows[key]["fallback_reason"],
                                 "safety_net")
                self.assertEqual(rows[key]["status"], "executed")
            self.assertEqual(
                {r["goal_key"] for r in records
                 if r["status"] == "executed"},
                {"queue_job:deadbeef", "needs:meeting-area",
                 "idle:labor:HERBALIST:0",
                 "production:carpenter"})
            planner.journal.close()
class TestManagerOfficeChain(unittest.TestCase):
    """The appoint -> office -> order chain (2026-12-06, decision
    3040): the loop appointed no manager, HAL posted the office
    ensure and created orders with no manager, and the orders sat
    unvalidated while _meal_in_flight suppressed the cook rule.
    The Planner chains the office ensure onto a successful
    manager appoint (_manager_office_pending): the order of
    appoint -> office lives in the loop, not in the model. The
    fake decider stands in for the model and the ui appoint is
    stubbed: the live closed-loop navigation is proven on
    scratch (PROOF.md), not here — what is proven here is the
    CHAINING (arm -> inject -> clear), which needs no game.
    """

    def _citizen(self, cid):
        return {"id": cid, "name": f"Dwarf {cid}",
                "profession": "Peasant", "idle": False,
                "pos": [90 + cid, 90, 175],
                "stress": {"level": 0, "category": 3},
                "labors": [], "mood_name": "none"}

    def _state(self, citizens):
        return {
            "status": {"year_tick": 200000, "year": 334,
                       "paused": True,
                       "population": {"animals": 0}},
            "stocks": {"drink_units": 100, "food_units": 100,
                       "edible_raw_units": 100, "wood_units": 50,
                       "stone_units": 10, "seeds_units": 10,
                       "food_stacks": 10},
            "units": {"citizens": citizens, "hostiles": []},
            "buildings": {"list": [], "summary": [], "count": 0},
            "jobs": {"list": [], "manager_orders": []},
            "items": {"by_type": [], "picks": {}},
        }

    class _StubDecider:
        def __init__(self, decisions):
            self._decisions = decisions

        def decide(self, snapshot_text, *, tick=None,
                   dig_site=None, buildings=None, jobs=None):
            return ModelAttempt(decisions=list(self._decisions),
                                decider="llm:stub-model",
                                fallback_reason=None)

    def _ok_appoint(self, client, position, unit_id, display=None):
        return {"ok": True,
                "reason": f"appointed {unit_id} as {position}"}

    def _ok_office(self):
        return ActionResult(ok=True, action="ensure_manager_office",
                            reason="manager already has an office")

    def _planner(self, tmp, decider):
        journal = Journal(Path(tmp) / "j.db")
        planner = Planner(
            client=object(), journal=journal, backoff_s=0.0,
            max_actions_per_tick=5, max_other_actions_per_tick=5,
            display=":98", model_decider=decider,
            ui_appoint=self._ok_appoint)
        return journal, planner

    def _rows_for(self, journal, goal_key):
        return [r for r in journal.recent_decisions(limit=200)
                if r["goal_key"] == goal_key]

    def test_appoint_arms_office_and_next_tick_ensures(self):
        # Tick 1 (no manager): the safety net appoints via the
        # stubbed ui call; the arm is set and NO office ensure
        # fires yet — there is no manager to ensure one for.
        # Tick 2 (manager True): the chain injects the office
        # ensure, it executes ok, and the arm clears. Both rows
        # credit the rule engine as safety-net rows.
        state = self._state([self._citizen(5073),
                             self._citizen(5074)])
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._StubDecider([]))
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_office()):
                first = planner.tick(state, manager=False,
                                     sites=_sites(),
                                     snapshot_text="SNAPSHOT")
            appts = [r for r in first
                     if r["goal_key"] == "nobles:manager"]
            self.assertEqual(len(appts), 1)
            self.assertTrue(appts[0]["ok"])
            self.assertTrue(planner._manager_office_pending)
            self.assertFalse([r for r in first
                              if r["goal_key"]
                              == "nobles:manager-office"])
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_office()):
                second = planner.tick(state, manager=True,
                                      sites=_sites(),
                                      snapshot_text="SNAPSHOT")
            office = [r for r in second
                      if r["goal_key"] == "nobles:manager-office"]
            self.assertEqual(len(office), 1)
            self.assertTrue(office[0]["ok"])
            self.assertEqual(office[0]["action"],
                             "ensure_manager_office")
            self.assertFalse(planner._manager_office_pending)
            rows = self._rows_for(journal, "nobles:manager-office")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["decider"], "rule")
            self.assertEqual(rows[0]["fallback_reason"],
                             "safety_net")
            journal.close()

    def test_model_office_ensure_is_not_doubled(self):
        # The arm is set and the model posts its own office
        # ensure on the same tick: the injection is skipped (one
        # execution, the model's), and the landed ensure clears
        # the arm — the office exists whichever row asked for it.
        model_ensure = Decision(
            1, "needs", "ensure the manager's office",
            "the model ensures the office", "ensure_manager_office",
            {}, "food:cook")
        state = self._state([self._citizen(5073)])
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._StubDecider([model_ensure]))
            planner._manager_office_pending = True
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_office()):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="SNAPSHOT")
            ensured = [r for r in records
                       if r["action"] == "ensure_manager_office"]
            self.assertEqual(len(ensured), 1)
            self.assertEqual(ensured[0]["goal_key"], "food:cook")
            self.assertFalse([r for r in records
                              if r["goal_key"]
                              == "nobles:manager-office"])
            self.assertFalse(planner._manager_office_pending)
            journal.close()

    def test_failed_office_ensure_stays_pending(self):
        # A failed office ensure leaves the arm set, so the loop
        # retries on the next tick instead of forgetting the
        # office (the failure itself is journaled with its cause).
        def _act(client, action, **kwargs):
            if action == "ensure_manager_office":
                return ActionResult(
                    ok=False, action=action,
                    reason=("cannot ensure the manager's office: "
                            "no chair on the fort and no "
                            "Carpenter's workshop to make one at"),
                    error_kind="precondition")
            return ActionResult(ok=True, action=action, reason="ok")

        state = self._state([self._citizen(5073)])
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._StubDecider([]))
            planner._manager_office_pending = True
            with mock.patch("dfagent_harness.planner.act",
                            side_effect=_act):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="SNAPSHOT")
                office = [r for r in records
                          if r["goal_key"]
                          == "nobles:manager-office"]
                self.assertEqual(len(office), 1)
                self.assertFalse(office[0]["ok"])
                self.assertTrue(planner._manager_office_pending)
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="SNAPSHOT")
            office = [r for r in records
                      if r["goal_key"] == "nobles:manager-office"]
            self.assertEqual(len(office), 1)
            self.assertTrue(planner._manager_office_pending)
            journal.close()

    def test_no_injection_without_manager_or_without_arm(self):
        # Arm set but the manager verdict is False: no office
        # row, and the stale arm clears (there is no office to
        # ensure for a manager who is gone). Arm clear but the
        # manager present: no office row either.
        state = self._state([self._citizen(5073)])
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._StubDecider([]))
            planner._manager_office_pending = True
            # The safety net is stubbed out here: with a live net
            # the tick's own appoint would re-arm the chain (its
            # office ensure is the next tick's job), which is the
            # behaviour test_appoint_arms_office proves — this
            # test is only that a False verdict clears a stale arm
            # instead of injecting.
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_office()), \
                    mock.patch("dfagent_harness.planner"
                               "._safety_net_decisions",
                               return_value=[]):
                records = planner.tick(state, manager=False,
                                       sites=_sites(),
                                       snapshot_text="SNAPSHOT")
            self.assertFalse([r for r in records
                              if r["goal_key"]
                              == "nobles:manager-office"])
            self.assertFalse(planner._manager_office_pending)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_office()):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="SNAPSHOT")
            self.assertFalse([r for r in records
                              if r["goal_key"]
                              == "nobles:manager-office"])
            journal.close()

    def test_first_tick_with_manager_does_not_inject(self):
        # Regression: a first-tick arm from the manager verdict
        # alone injected an unasked office ensure into every
        # fresh Planner's first tick with a manager present (44
        # offline tick tests broke on the extra row). The arm is
        # earned ONLY by an appoint this run observes: a fresh
        # Planner on a fort that already has a manager fires no
        # office ensure on tick 1 or tick 2.
        state = self._state([self._citizen(5073)])
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._StubDecider([]))
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_office()):
                first = planner.tick(state, manager=True,
                                     sites=_sites(),
                                     snapshot_text="SNAPSHOT")
            self.assertFalse([r for r in first
                              if r["goal_key"]
                              == "nobles:manager-office"])
            self.assertFalse(planner._manager_office_pending)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_office()):
                second = planner.tick(state, manager=True,
                                      sites=_sites(),
                                      snapshot_text="SNAPSHOT")
            self.assertFalse([r for r in second
                              if r["goal_key"]
                              == "nobles:manager-office"])
            self.assertFalse(planner._manager_office_pending)
            journal.close()

    def test_non_manager_appoint_does_not_arm(self):
        # Only a MANAGER appoint arms the chain — another noble's
        # appointment (here a sheriff, posted by the stub
        # decider) leaves the arm clear. The safety net is
        # stubbed out so its own manager appoint cannot arm the
        # chain under test.
        sheriff = Decision(
            2, "nobles", "appoint a sheriff",
            "appoint a sheriff", "ui:appoint_noble",
            {"position": "sheriff", "unit_id": 5073},
            "justice:sheriff")
        state = self._state([self._citizen(5073)])
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._StubDecider([sheriff]))
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_office()), \
                    mock.patch("dfagent_harness.planner"
                               "._safety_net_decisions",
                               return_value=[]):
                records = planner.tick(state, manager=False,
                                       sites=_sites(),
                                       snapshot_text="SNAPSHOT")
            appts = [r for r in records
                     if r["goal_key"] == "justice:sheriff"]
            self.assertEqual(len(appts), 1)
            self.assertTrue(appts[0]["ok"])
            self.assertFalse(planner._manager_office_pending)
            journal.close()


class TestValidatorReceivesSectionDicts(unittest.TestCase):
    """Stale-suspend root cause (2026-12-06): tick() passed the
    SUMMARY's jobs/buildings (flat lists) to _decide_tick, but
    _bad_job_id / _building_by_id expect the section DICTS
    ({"list": [...]}), so both existence checks skipped silently
    live — a hallucinated job id sailed through validation to
    act(). tick() now passes the raw section dicts, so a HAL
    suspend for a job the tick-start collect never listed is
    rejected at validation instead of failing at act()."""

    def _hal_planner(self, tmp, actions):
        from dfagent_harness.decision_llm import (
            ExternalDecider, ExternalDecisionInbox)
        inbox = ExternalDecisionInbox()
        inbox.submit({"base_snapshot_tick": 200000,
                      "base_loop_tick": 1, "actions": actions,
                      "reasoning": "test"})
        journal = Journal(Path(tmp) / "j.db")
        decider = ExternalDecider(journal, inbox=inbox)
        planner = Planner(client=object(), journal=journal,
                          backoff_s=0.0, max_actions_per_tick=2,
                          model_decider=decider)
        return planner, journal

    def _suspend(self, job_id):
        return {"action": "suspend_job",
                "kwargs": {"job_id": f"job_{job_id}",
                           "unit": "unit_5412"},
                "reason": "hungry dwarf on a gather"}

    def _state(self):
        citizens = [{"id": 5412, "name": "Dwarf 5412",
                     "profession": "Peasant", "idle": False,
                     "pos": [91, 90, 175],
                     "stress": {"level": 0, "category": 3},
                     "labors": ["HERBALIST"], "mood_name": "none",
                     "job": {"type": "GatherPlants", "id": 5816}}]
        return {
            "status": {"year_tick": 200000, "year": 334,
                       "paused": True,
                       "population": {"animals": 0}},
            "stocks": {"drink_units": 100, "food_units": 100,
                       "edible_raw_units": 100, "wood_units": 50,
                       "stone_units": 10, "seeds_units": 10,
                       "food_stacks": 10},
            "units": {"citizens": citizens, "hostiles": []},
            "buildings": {"list": [], "summary": [], "count": 0},
            "jobs": {"list": [{"id": 5816, "type": "GatherPlants",
                               "pos": [1, 2, 3], "suspend": False}],
                     "manager_orders": []},
            "items": {"by_type": [], "picks": {}},
        }

    def test_hal_suspend_for_missing_job_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner, journal = self._hal_planner(
                tmp, [self._suspend(9999)])
            state = self._state()
            decisions, decider, _fb = planner._decide_tick(
                state, sites=_sites(),
                snapshot_text="SNAPSHOT",
                buildings=state["buildings"],
                jobs=state["jobs"])
            self.assertEqual(
                [d for d in decisions
                 if d.action == "suspend_job"], [])
            self.assertEqual(decider, "rule")
            rejected = [e for e in journal.recent_events()
                        if e.get("kind") == "model_action_rejected"]
            self.assertEqual(len(rejected), 1)
            self.assertIn("job_9999",
                          rejected[0].get("detail", ""))
            journal.close()

    def test_hal_suspend_for_listed_job_validated(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner, journal = self._hal_planner(
                tmp, [self._suspend(5816)])
            state = self._state()
            decisions, decider, _fb = planner._decide_tick(
                state, sites=_sites(),
                snapshot_text="SNAPSHOT",
                buildings=state["buildings"],
                jobs=state["jobs"])
            got = [d for d in decisions
                   if d.action == "suspend_job"]
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0].kwargs["job_id"], 5816)
            self.assertEqual(decider, "hal")
            journal.close()


class TestSurvivalEscalationTick(unittest.TestCase):
    """The survival escalation ladder end to end through
    Planner.tick (2026-12-04): a model that keeps ignoring a
    survival need gets the rule engine's step taken for it,
    journaled as rule/survival_escalation — never as a model
    decision. The fake decider stands in for the model: the
    mechanism under test is the harness's response to an
    ignoring decider, and the decider's identity does not
    change the harness path."""

    def _critical_drink_state(self):
        state = load_state()
        _add_food_stockpile(state)
        _set_stock(state, drink_units=2)
        _add_building(state, "Workshop", "Still", bid=10)
        return state

    def _planner(self, tmp, decider):
        journal = Journal(Path(tmp) / "j.db")
        planner = Planner(client=object(), journal=journal,
                          backoff_s=0.0, max_actions_per_tick=2,
                          model_decider=decider)
        return journal, planner

    def _ignoring_decider(self):
        ignore = Decision(5, "expansion", "dig a room",
                          "the model digs instead of brewing",
                          "log", {}, "model:dig")

        class _IgnoringDecider:
            def decide(self, snapshot_text, *, tick=None,
                       dig_site=None, buildings=None, jobs=None):
                return ModelAttempt(
                    decisions=[ignore], decider="llm:fake-test",
                    fallback_reason=None)

        return _IgnoringDecider()

    def _ok_brew(self):
        return ActionResult(ok=True, action="queue_job",
                            reason="brew queued")

    def _events(self, journal, kind):
        return [e for e in journal.recent_events()
                if e["kind"] == kind]

    def _rows_for(self, journal, goal_key):
        return [r for r in journal.recent_decisions(limit=100)
                if r["goal_key"] == goal_key]


    def test_ignores_twice_then_harness_brews(self):
        # safety-net-drink: the net brews on the FIRST model
        # tick (no 2-tick ladder patience for a level-rule
        # chain), journaled rule/safety_net, and the ladder
        # injects no duplicate.
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._ignoring_decider())
            state = self._critical_drink_state()
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="snapshot")
            brews = [r for r in records
                     if r["goal_key"] == "drink:brew"]
            self.assertEqual(len(brews), 1)
            self.assertEqual(brews[0]["status"], "executed")
            self.assertNotIn("SURVIVAL ESCALATION",
                             brews[0]["reason"])
            rows = self._rows_for(journal, "drink:brew")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["decider"], "rule")
            self.assertEqual(rows[0]["fallback_reason"],
                             "safety_net")
            self.assertEqual(self._events(journal,
                                          "survival_escalation"),
                             [])
            self.assertEqual(
                planner.status()["survival_ignored_needs"], {})
            self.assertEqual(
                planner.status()["survival_escalated_this_tick"],
                [])
            journal.close()

    def test_forged_goal_key_keeps_the_models_label(self):
        # The decider override matches the injected Decision
        # OBJECT, not its goal_key: a model decision forging
        # the same key ("drink:brew" on a log action) must
        # still be journaled under the model's label.
        forged = Decision(5, "expansion", "log: all is well",
                          "the model forges the brew key",
                          "log", {}, "drink:brew")

        class _ForgingDecider:
            def decide(self, snapshot_text, *, tick=None,
                       dig_site=None, buildings=None, jobs=None):
                return ModelAttempt(
                    decisions=[forged], decider="llm:fake-test",
                    fallback_reason=None)

        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(tmp, _ForgingDecider())
            state = self._critical_drink_state()
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                planner.tick(state, manager=True, sites=_sites(),
                             snapshot_text="snapshot")
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="snapshot")
            self.assertEqual(records[0]["goal_key"], "drink:brew")
            self.assertEqual(records[0]["status"], "executed")
            rows = self._rows_for(journal, "drink:brew")
            # Three rows: the forged log once per tick, plus the
            # injected brew — the count is the journal's, the
            # LABELS are the point.
            self.assertEqual(len(rows), 3)
            by_decider = {(r["decider"], r["fallback_reason"])
                          for r in rows}
            self.assertIn(("rule", "survival_escalation"),
                          by_decider)
            self.assertIn(("llm:fake-test", None), by_decider)
            self.assertEqual(
                sum(1 for r in rows
                    if r["decider"] == "rule"), 1)
            journal.close()

    def _failed_brew(self):
        # The live fail-fast text (S2 decision 15, 2026-12-05):
        # the model asks for more than the stock supports and
        # the precondition refuses it before anything is queued.
        return ActionResult(
            ok=False, action="queue_job",
            reason="need 12 in total, have 11 brewable plants "
            "(9 stacks) - gather plants first",
            error_kind="precondition",
            fix="gather plants first")

    def _brewing_decider(self, brew):
        class _BrewingDecider:
            def decide(self, snapshot_text, *, tick=None,
                       dig_site=None, buildings=None, jobs=None):
                return ModelAttempt(
                    decisions=[brew], decider="llm:fake-test",
                    fallback_reason=None)

        return _BrewingDecider()

    def _model_brew(self):
        return Decision(2, "needs", "brew drink now",
                        "the model brews", "queue_job",
                        {"building_id": 10, "job": "brew",
                         "count": 2},
                        "model:brew")

    def test_futile_brew_proposals_escalate(self):
        # Landed counting (2026-12-05): a model that
        # "addresses" the drink need every tick with a brew
        # that fails at the precondition does NOT reset the
        # count - the proposal alone is not an address. The
        # count rises on the confirmed failures and the ladder
        # injects on the second one, even though the model
        # brewed again that tick. The injected brew is the
        # rule's affordable step (count 5 here), not the
        # model's doomed x2 - so it lands.
        def _act(client, action, **kwargs):
            if kwargs.get("count") == 2:
                return self._failed_brew()
            return self._ok_brew()

        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._brewing_decider(self._model_brew()))
            state = self._critical_drink_state()
            # stuck-brew-jobs: the ladder's affordable step is
            # capped at 2 per brewer — with the fixture's 1
            # brewer it would be 2, the same count as the
            # model's doomed brew, and the mock below could not
            # tell them apart. Two extra brewers (3 total, cap
            # 6) keep the ladder's step at the count-5 the
            # comment below assumes.
            for _uid in (15203, 15204):
                state["units"]["citizens"].append({
                    "id": _uid, "name": f"Extra Brewer {_uid}",
                    "profession": "Brewer", "idle": True,
                    "job": None, "labors": ["BREWER"],
                    "stress": {"level": 0, "category": 3},
                    "mood": -1, "mood_name": "none"})
            with mock.patch("dfagent_harness.planner.act",
                            side_effect=_act):
                planner.tick(state, manager=True, sites=_sites(),
                             snapshot_text="snapshot")
            # Tick 1: the proposal HOLDS the count (no entry)
            # - it has not been judged yet, and it resets
            # nothing.
            self.assertEqual(
                planner.status()["survival_ignored_needs"], {})
            self.assertEqual(self._events(journal,
                                          "survival_escalation"),
                             [])
            with mock.patch("dfagent_harness.planner.act",
                            side_effect=_act):
                planner.tick(state, manager=True, sites=_sites(),
                             snapshot_text="snapshot")
            # Tick 2: tick 1's brew is confirmed failed, so
            # the count is 1 - and the fresh proposal holds it
            # there instead of resetting it.
            self.assertEqual(
                planner.status()["survival_ignored_needs"],
                {"drink:brew": 1})
            self.assertEqual(self._events(journal,
                                          "survival_escalation"),
                             [])
            with mock.patch("dfagent_harness.planner.act",
                            side_effect=_act):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="snapshot")
            # Tick 3: tick 2's brew is confirmed failed too -
            # the count reaches 2 and the ladder injects,
            # despite the model's third brew that same tick.
            self.assertEqual(records[0]["goal_key"], "drink:brew")
            self.assertEqual(records[0]["status"], "executed")
            self.assertIn("SURVIVAL ESCALATION",
                          records[0]["reason"])
            rows = self._rows_for(journal, "drink:brew")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["decider"], "rule")
            self.assertEqual(rows[0]["fallback_reason"],
                             "survival_escalation")
            events = self._events(journal, "survival_escalation")
            self.assertEqual(len(events), 1)
            self.assertIn("drink:brew", events[0]["detail"])
            self.assertIn("2 ignored tick(s)",
                          events[0]["detail"])
            self.assertEqual(
                planner.status()["survival_escalated_this_tick"],
                ["drink:brew"])
            journal.close()


    def test_model_brew_resets_the_count(self):
        # safety-net-drink: an ignoring model gets the net
        # brew tick 1; a model brew tick 2 suppresses the net
        # copy (one brew, the model's), and no ladder count
        # ever accrues for a net-covered need.
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._ignoring_decider())
            state = self._critical_drink_state()
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                planner.tick(state, manager=True, sites=_sites(),
                             snapshot_text="snapshot")
            self.assertEqual(
                planner.status()["survival_ignored_needs"], {})
            planner._model_decider = self._brewing_decider(
                self._model_brew())
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="snapshot")
            self.assertEqual(
                [r["goal_key"] for r in records
                 if r["goal_key"] in ("drink:brew",
                                      "model:brew")],
                ["model:brew"])
            self.assertEqual(
                planner.status()["survival_ignored_needs"], {})
            self.assertEqual(self._events(journal,
                                          "survival_escalation"),
                             [])
            journal.close()

    def test_unverifiable_brew_does_not_reset_the_count(self):
        # The fail-closed side: a model brew that reports ok
        # but whose effect cannot be verified (no state to
        # check against - the batch collect refused) is NOT a
        # landing. The count keeps rising exactly like a
        # failed brew, and the ladder fires on the second
        # confirmed-unaddressed tick.
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._brewing_decider(self._model_brew()))
            state = self._critical_drink_state()
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                planner.tick(state, manager=True, sites=_sites(),
                             snapshot_text="snapshot")
            self.assertEqual(
                planner.status()["survival_ignored_needs"], {})
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                planner.tick(state, manager=True, sites=_sites(),
                             snapshot_text="snapshot")
            self.assertEqual(
                planner.status()["survival_ignored_needs"],
                {"drink:brew": 1})
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="snapshot")
            self.assertEqual(records[0]["goal_key"], "drink:brew")
            self.assertIn("SURVIVAL ESCALATION",
                          records[0]["reason"])
            events = self._events(journal, "survival_escalation")
            self.assertEqual(len(events), 1)
            self.assertIn("2 ignored tick(s)",
                          events[0]["detail"])
            journal.close()

    def test_dying_dwarf_futile_brew_escalates_on_second_tick(self):
        # Immediate need, futile proposal: the model's brew
        # buys ONE tick of grace while a dwarf is dying - the
        # ladder holds on the first tick - and fires on the
        # second once the failure is confirmed, instead of
        # waiting for a second ignore.
        def _act(client, action, **kwargs):
            if kwargs.get("count") == 2:
                return self._failed_brew()
            return self._ok_brew()

        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._brewing_decider(self._model_brew()))
            state = self._critical_drink_state()
            state["units"]["citizens"][0]["counters"]["thirst"] = \
                51000
            with mock.patch("dfagent_harness.planner.act",
                            side_effect=_act):
                planner.tick(state, manager=True, sites=_sites(),
                             snapshot_text="snapshot")
            # Tick 1: immediate, but the model is trying - hold.
            self.assertEqual(
                planner.status()["survival_ignored_needs"], {})
            self.assertEqual(self._events(journal,
                                          "survival_escalation"),
                             [])
            with mock.patch("dfagent_harness.planner.act",
                            side_effect=_act):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="snapshot")
            # Tick 2: the brew is confirmed failed and the need
            # is immediate - the ladder injects now, it does
            # not wait for the model to fail a second time.
            self.assertEqual(records[0]["goal_key"], "drink:brew")
            events = self._events(journal, "survival_escalation")
            self.assertEqual(len(events), 1)
            self.assertIn("immediate=True", events[0]["detail"])
            journal.close()

    def test_safety_net_cook_is_not_the_models_pending(self):
        # The decisions list also carries the safety net's rows
        # (_merge_safety_net): a net food:cook is the harness's
        # step, not the model's proposal. It must not be
        # recorded as pending - the landing side credits only
        # "llm:" rows, so a net row recorded as pending could
        # never land and would be misread as a confirmed model
        # failure, and the ladder could inject a second cook
        # for a need the net already handled.
        net_cook = Decision(
            1, "needs", "cook a meal", "safety net cooks",
            "manager_order_create",
            {"job_type": "PrepareMeal", "count": 2},
            "food:cook")
        net_cook.decider = "rule"
        net_cook.fallback_reason = "safety_net"

        def _net(state, events, sites, model_decisions,
                 manager=None, broker=None, blocked=None,
                 chop_box=None, farm_plan=None, dig_site=None, **_kw):
            return [net_cook]

        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._ignoring_decider())
            state = self._critical_drink_state()
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()), \
                    mock.patch("dfagent_harness.planner"
                               "._safety_net_decisions",
                               side_effect=_net):
                planner.tick(state, manager=True, sites=_sites(),
                             snapshot_text="snapshot")
            # The net's food:cook is not the model's pending:
            # nothing is pending, and the drink ignore counts
            # exactly once (the net's cook does not touch it).
            self.assertEqual(
                planner.status()["survival_pending_families"], [])
            self.assertEqual(
                planner.status()["survival_ignored_needs"],
                {"drink:brew": 1})
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()), \
                    mock.patch("dfagent_harness.planner"
                               "._safety_net_decisions",
                               side_effect=_net):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="snapshot")
            # Tick 2: the drink need (ignored twice, never
            # addressed by the model) escalates - the net's
            # cook neither suppresses it nor invents a food
            # count.
            self.assertEqual(records[0]["goal_key"], "drink:brew")
            self.assertEqual(
                planner.status()["survival_ignored_needs"],
                {"drink:brew": 2})
            self.assertEqual(len(self._events(
                journal, "survival_escalation")), 1)
            journal.close()


    def test_exact_target_suspend_addresses_the_need(self):
        # safety-net-drink: the boundary block rides the net,
        # so tick 1's wrong-job model suspend no longer
        # leaves the need to the ladder — the net suspends
        # the right job itself, no escalation event. Tick 2's
        # exact-target model suspend suppresses the net copy
        # (same job), so exactly one suspend goes out.
        def _suspend(job_id):
            return Decision(2, "needs", "suspend the job",
                            "the model suspends", "suspend_job",
                            {"job_id": job_id, "unit": 15196},
                            "model:suspend")

        class _SuspendingDecider:
            def __init__(self, job_id):
                self.job_id = job_id

            def decide(self, snapshot_text, *, tick=None,
                       dig_site=None, buildings=None, jobs=None):
                return ModelAttempt(
                    decisions=[_suspend(self.job_id)],
                    decider="llm:fake-test", fallback_reason=None)

        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, _SuspendingDecider(9999))
            state = _eat_state(
                hunger=35000,
                job={"type": "GatherPlants", "id": 5816,
                     "pos": [1, 2, 3]},
                jobs=[{"id": 5816, "type": "GatherPlants",
                       "pos": [1, 2, 3], "suspend": False}],
                sole=True)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ActionResult(
                                ok=True, action="suspend_job",
                                reason="suspended")):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="snapshot")
            net_suspends = [r for r in records
                            if r["goal_key"]
                            == "needs:eat-suspend:15196"]
            self.assertEqual(len(net_suspends), 1)
            self.assertEqual(self._events(journal,
                                          "survival_escalation"),
                             [])
            planner._model_decider = _SuspendingDecider(5816)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ActionResult(
                                ok=True, action="suspend_job",
                                reason="suspended")):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="snapshot")
            self.assertEqual(
                [r for r in records
                 if r["goal_key"]
                 == "needs:eat-suspend:15196"], [])
            self.assertEqual(self._events(journal,
                                          "survival_escalation"),
                             [])
            journal.close()


    def test_dying_dwarf_escalates_on_the_first_tick(self):
        # safety-net-drink: first-tick brew is the net's row
        # now, dying dwarf or not; no ladder injection.
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._ignoring_decider())
            state = self._critical_drink_state()
            state["units"]["citizens"][0]["counters"]["thirst"] = \
                51000
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="snapshot")
            brews = [r for r in records
                     if r["goal_key"] == "drink:brew"]
            self.assertEqual(len(brews), 1)
            self.assertEqual(brews[0]["status"], "executed")
            self.assertEqual(self._events(journal,
                                          "survival_escalation"),
                             [])
            journal.close()

    def test_no_escalation_when_healthy(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._ignoring_decider())
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                planner.tick(load_state(), manager=True,
                             sites=_sites(),
                             snapshot_text="snapshot")
            self.assertEqual(
                planner.status()["survival_ignored_needs"], {})
            self.assertEqual(self._events(journal,
                                          "survival_escalation"),
                             [])
            journal.close()


    def test_rule_tick_clears_the_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._ignoring_decider())
            state = self._critical_drink_state()
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                planner.tick(state, manager=True, sites=_sites(),
                             snapshot_text="snapshot")
            # safety-net-drink: net-covered needs accrue no
            # ladder count on the model tick either.
            self.assertEqual(
                planner.status()["survival_ignored_needs"], {})
            planner._model_decider = None
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                planner.tick(state, manager=True, sites=_sites(),
                             snapshot_text="snapshot")
            self.assertEqual(
                planner.status()["survival_ignored_needs"], {})
            journal.close()

    def test_last_dwarf_insane_never_escalates(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._ignoring_decider())
            state = self._critical_drink_state()
            sole = dict(state["units"]["citizens"][0])
            sole["mood"] = 6
            sole["mood_name"] = "Raving"
            state["units"]["citizens"] = [sole]
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       snapshot_text="snapshot")
            # No brew, no labor enable, nothing injected: no
            # supply step can save a dwarf who will not eat or
            # drink (rule 1d2), and rule 1b's labor enables are
            # not gated on it — the ladder must not take one
            # over for him.
            self.assertEqual(
                planner.status()["survival_ignored_needs"], {})
            self.assertEqual(self._events(journal,
                                          "survival_escalation"),
                             [])
            self.assertEqual(
                [r for r in records
                 if r["goal_key"].startswith("labor:")], [])
            journal.close()

    def _short_drink_state(self, queued=6):
        # Drink critical, a still standing, 18 brewable units in
        # 6 stacks with `queued` brews already holding them:
        # 6 queued means 0 brews affordable for lack of plants.
        state = self._critical_drink_state()
        _set_stock(state, brewable_stacks=6, empty_barrels=9)
        state["stocks"]["by_material"] = [
            {"type": "PLANT", "units": 18,
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL"}]
        state["jobs"]["list"] = [
            {"job_type": 211, "reaction": "BREW_DRINK_FROM_PLANT",
             "type": "CustomReaction", "pos": [89, 86, 42]}
            for _ in range(queued)]
        return state


    def test_ignores_twice_then_harness_gathers_when_brew_short(
            self):
        # safety-net-drink: the brew-short gather is a net
        # row on the first model tick, not a ladder injection
        # after two ignores.
        box = (70, 87, 175, 92, 98, 175)
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._ignoring_decider())
            state = self._short_drink_state()
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       gather_box=box,
                                       snapshot_text="snapshot")
            gathers = [r for r in records
                       if r["goal_key"] == "drink:gather"]
            self.assertEqual(len(gathers), 1)
            self.assertEqual(gathers[0]["action"],
                             "designate_gather")
            self.assertEqual(gathers[0]["kwargs"]["box"],
                             list(box))
            self.assertEqual(gathers[0]["status"], "executed")
            rows = self._rows_for(journal, "drink:gather")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["decider"], "rule")
            self.assertEqual(rows[0]["fallback_reason"],
                             "safety_net")
            self.assertEqual(self._events(journal,
                                          "survival_escalation"),
                             [])
            self.assertEqual(
                planner.status()["survival_escalated_this_tick"],
                [])
            journal.close()


    def test_brew_unchanged_when_stock_suffices(self):
        # Same ignoring model, same gather box — but 0 brews
        # queued against 6 stacks, so a brew CAN land: the
        # gather must not displace it. safety-net-drink: the
        # brew is the net's first-tick row.
        box = (70, 87, 175, 92, 98, 175)
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(
                tmp, self._ignoring_decider())
            state = self._short_drink_state(queued=0)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_brew()):
                records = planner.tick(state, manager=True,
                                       sites=_sites(),
                                       gather_box=box,
                                       snapshot_text="snapshot")
            brews = [r for r in records
                     if r["goal_key"] == "drink:brew"]
            self.assertEqual(len(brews), 1)
            self.assertEqual(brews[0]["action"], "queue_job")
            self.assertEqual(brews[0]["kwargs"]["job"], "brew")
            self.assertEqual(
                planner.status()["survival_escalated_this_tick"],
                [])
            self.assertFalse([r for r in records
                              if r["goal_key"] == "drink:gather"])
            journal.close()

    def _moody_state(self, stage="announced"):
        state = load_state()
        citizen = state["units"]["citizens"][1]  # Stoneworker
        citizen["mood"] = 0
        citizen["mood_name"] = "Fey"
        citizen["skills"] = [{"skill": "MASONRY", "experience": 0,
                              "rating_num": 5, "rating": "Skilled"}]
        if stage == "announced":
            citizen["job"] = None
        else:
            citizen["job"] = {"type": "StrangeMoodMason", "id": 77,
                              "pos": [10, 20, 130]}
        return state

    def test_announced_mood_builds_the_missing_workshop(self):
        state = self._moody_state("announced")
        decisions = decide(state, sites=_sites())
        builds = [d for d in decisions
                  if d.goal_key == "mood:workshop"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].action, "build_workshop")
        self.assertEqual(builds[0].kwargs["kind"], "mason")
        self.assertEqual(builds[0].priority, 2)
        self.assertEqual(builds[0].domain, "needs")

    def test_mood_job_without_workshop_builds_it(self):
        # Live 2026-12-04: the mood job exists but the job pos is
        # the null sentinel — the dwarf has not claimed a workshop
        # yet, so the planner builds the mason's; it does not wait
        # for a claim that cannot happen without one.
        state = self._moody_state("announced")
        citizen = state["units"]["citizens"][1]
        citizen["job"] = {"type": "StrangeMoodMason", "id": 77,
                          "pos": [-30000, -30000, -30000]}
        decisions = decide(state, sites=_sites())
        builds = [d for d in decisions
                  if d.goal_key == "mood:workshop"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].kwargs["kind"], "mason")

    def test_claimed_mood_surfaces_demand_not_a_second_workshop(self):
        # Live 2026-12-04: claimed (probe) with job_pos still null.
        # The planner must not build a second Masons; it surfaces
        # the next demanded item instead.
        state = self._moody_state("announced")
        citizen = state["units"]["citizens"][1]
        citizen["job"] = {"type": "StrangeMoodMason", "id": 77,
                          "pos": [-30000, -30000, -30000]}
        state["moods"] = {
            "active": True, "dwarf_id": citizen["id"],
            "name": "Urist", "mood": 0, "mood_name": "Fey",
            "job_type": "StrangeMoodMason", "job_id": 77,
            "job_pos": [-30000, -30000, -30000],
            "claimed_workshop": {"id": 14, "type": "Workshop",
                                 "subtype": "Masons",
                                 "center": [100, 96, 175]},
            "demands": [
                {"item_type": "BOULDER", "item_subtype": -1,
                 "material": None, "quantity": 2,
                 "flags1": 0, "flags2": 0, "flags3": 0,
                 "label": "2 boulders"},
            ],
        }
        _set_stock(state, stone_units=0)
        decisions = decide(state, sites=_sites())
        self.assertEqual(
            [d for d in decisions if d.goal_key == "mood:workshop"],
            [])
        surfacing = [d for d in decisions
                     if d.goal_key == "mood:material"]
        self.assertEqual(len(surfacing), 1)
        self.assertIn("2 boulders", surfacing[0].reason)

    def test_announced_mood_does_not_rebuild_an_existing_workshop(self):
        state = self._moody_state("announced")
        _add_building(state, "Workshop", "Masons", bid=11)
        decisions = decide(state, sites=_sites())
        builds = [d for d in decisions
                  if d.goal_key == "mood:workshop"]
        self.assertEqual(builds, [])

    def test_announced_mood_builds_nothing_without_sites(self):
        state = self._moody_state("announced")
        decisions = decide(state)
        builds = [d for d in decisions
                  if d.goal_key == "mood:workshop"]
        self.assertEqual(builds, [])

    def test_at_workshop_mood_surfaces_the_next_demand(self):
        state = self._moody_state("at_workshop")
        state["moods"] = {
            "active": True, "dwarf_id": state["units"]["citizens"][1]["id"],
            "name": "Urist", "mood": 0, "mood_name": "Fey",
            "job_type": "StrangeMoodMason", "job_id": 77,
            "job_pos": [10, 20, 130], "claimed_workshop": None,
            "demands": [
                {"item_type": "BOULDER", "item_subtype": -1,
                 "material": None, "quantity": 3,
                 "flags1": 0, "flags2": 0, "flags3": 0,
                 "label": "3 boulders"},
            ],
        }
        _set_stock(state, stone_units=0)
        decisions = decide(state, sites=_sites())
        surfacing = [d for d in decisions
                     if d.goal_key == "mood:material"]
        self.assertEqual(len(surfacing), 1)
        self.assertEqual(surfacing[0].action, "log")
        self.assertIn("3 boulders", surfacing[0].reason)
        self.assertIn("have 0, need 3", surfacing[0].reason)

    def test_at_workshop_mood_without_probe_surfaces_nothing(self):
        # Demands unknown until the probe lands: the planner waits
        # instead of guessing a demand.
        state = self._moody_state("at_workshop")
        decisions = decide(state, sites=_sites())
        self.assertEqual(
            [d for d in decisions if d.goal_key == "mood:material"],
            [])
        self.assertEqual(
            [d for d in decisions if d.goal_key == "mood:workshop"],
            [])

    def test_no_mood_no_mood_decision(self):
        decisions = decide(load_state(), sites=_sites())
        self.assertEqual(
            [d for d in decisions if d.goal_key.startswith("mood:")],
            [])


class DecideJusticeTests(unittest.TestCase):
    """R2-16: the planner surfaces justice gaps — designating an
    undesignated restraint directly, log decisions otherwise —
    never an appointment, conviction, or sentence."""

    def _justice_state(self, crimes=(), punishments=(),
                       officers=None, justice_active=False,
                       mandates=None):
        state = load_state()
        state["justice"] = {
            "justice_active": justice_active,
            "crimes": list(crimes), "incidents": [],
            "punishments": list(punishments),
            "officers": officers or {},
            "guard": {"squad_count": 0}}
        if mandates is not None:
            state["mandates"] = mandates
        return state

    def _crime(self, **over):
        crime = {"id": 1, "mode": 99, "criminal": 1, "victim": 2,
                 "flags": {"needs_trial": True, "sentenced": False},
                 "incident_id": 5, "witnesses": [{"witness_id": 3}]}
        crime.update(over)
        return crime

    def test_quiet_fort_no_justice_decisions(self):
        state = self._justice_state()
        decisions = decide(state, sites=_sites())
        self.assertEqual(
            [d for d in decisions
             if d.goal_key.startswith("justice:")], [])

    def test_new_crime_alone_adds_no_planner_step(self):
        # Rule 1 + rule 6: a new crime and a needs_trial case are
        # attention-only — the planner executes nothing on them.
        state = self._justice_state(crimes=[self._crime()])
        decisions = decide(state, sites=_sites())
        self.assertEqual(
            [d for d in decisions
             if d.goal_key.startswith("justice:")],
            [d for d in decisions
             if d.goal_key == "justice:no-sheriff"])

    def test_downgrade_surfaces_the_missing_piece(self):
        state = self._justice_state()
        _add_building(state, "Chain", bid=7)
        state["justice"]["punishments"] = [{
            "criminal": 1, "officer": 4, "beating": False,
            "hammer_strikes": 0, "prison_counter": 1200,
            "time_to_assign": 0, "chain": 7, "victims": [2]}]
        decisions = decide(state, sites=_sites())
        downs = [d for d in decisions
                 if d.goal_key == "justice:downgrade"]
        self.assertEqual(len(downs), 1)
        self.assertEqual(downs[0].priority, 1)
        self.assertEqual(downs[0].action, "log")
        self.assertIn("jail cells", downs[0].reason)
        self.assertNotIn("build_furniture",
                         [d.action for d in decisions])

    def test_jail_short_surfaces_when_justice_active(self):
        state = self._justice_state(justice_active=True)
        decisions = decide(state, sites=_sites())
        short = [d for d in decisions
                 if d.goal_key == "justice:jail"]
        self.assertEqual(len(short), 1)
        self.assertEqual(short[0].priority, 2)
        self.assertEqual(short[0].action, "log")
        self.assertIn("designate_jail", short[0].reason)

    def test_undesignated_restraint_designated_directly(self):
        state = self._justice_state(justice_active=True)
        _add_building(state, "Chain", bid=7)
        state["buildings"]["list"][-1]["is_room"] = False
        state["buildings"]["list"][-1]["justice"] = False
        state["buildings"]["list"][-1]["is_metal"] = False
        decisions = decide(state, sites=_sites())
        short = [d for d in decisions
                 if d.goal_key == "justice:jail"]
        self.assertEqual(len(short), 1)
        self.assertEqual(short[0].action, "designate_jail")
        self.assertEqual(short[0].kwargs, {"building_id": 7})

    def _cage_ready_state(self, bars=6, fuel=2, forge=True):
        state = self._justice_state(justice_active=True)
        if forge:
            _add_building(state, "Workshop",
                          subtype="MetalsmithsForge", bid=77)
        state["stocks"]["by_material"] = [
            {"type": "BAR", "material": "INORGANIC:IRON",
             "units": bars},
            {"type": "BAR", "material": "COAL:CHARCOAL",
             "units": fuel}]
        state["stocks"]["fuel_units"] = fuel
        return state

    def test_jail_short_forges_metal_cage_when_route_ready(self):
        # RR4-2: forge + >=3 iron bars + fuel -> named-metal
        # MakeCage order (wooden cage cannot jail).
        state = self._cage_ready_state()
        decisions = decide(state, sites=_sites(), manager=True)
        short = [d for d in decisions
                 if d.goal_key == "justice:jail"]
        self.assertEqual(len(short), 1)
        self.assertEqual(short[0].action, "manager_order_create")
        self.assertEqual(short[0].kwargs["job_type"], "MakeCage")
        self.assertEqual(short[0].kwargs["ore_token"], "IRON")
        self.assertGreaterEqual(short[0].kwargs["amount"], 1)

    def test_jail_short_cage_route_held_names_missing_piece(self):
        for state, manager, want in (
                (self._cage_ready_state(forge=False), True,
                 "no forge"),
                (self._cage_ready_state(bars=2), True,
                 "no metal holds 3 bars"),
                (self._cage_ready_state(fuel=0), True, "no fuel"),
                (self._cage_ready_state(), False, "no manager")):
            decisions = decide(state, sites=_sites(),
                               manager=manager)
            short = [d for d in decisions
                     if d.goal_key == "justice:jail"]
            self.assertEqual(len(short), 1)
            self.assertEqual(short[0].action, "log")
            self.assertIn(want, short[0].reason)

    def test_jail_short_needs_active_justice(self):
        state = self._justice_state(justice_active=False)
        decisions = decide(state, sites=_sites())
        self.assertEqual(
            [d for d in decisions if d.goal_key == "justice:jail"],
            [])

    def test_officer_seated_inactive_justice_activates(self):
        # R2-16 remainder (live 2026-12-14): appointment alone
        # does not flip justice_active; the planner emits the
        # status-screen activation when an officer is seated
        # and justice is still inactive.
        officers = {"LAW_ENFORCEMENT": [
            {"id": 10, "unit_id": 5408, "name": "Rakust",
             "histfig_id": 10612, "position_id": 6}]}
        state = self._justice_state(officers=officers,
                                    justice_active=False)
        decisions = decide(state, sites=_sites())
        act = [d for d in decisions
               if d.goal_key == "justice:activate"]
        self.assertEqual(len(act), 1)
        self.assertEqual(act[0].action, "ui:activate_justice")
        self.assertEqual(act[0].priority, 2)

    def test_active_justice_no_activation_decision(self):
        officers = {"LAW_ENFORCEMENT": [
            {"id": 10, "unit_id": 5408, "name": "Rakust",
             "histfig_id": 10612, "position_id": 6}]}
        state = self._justice_state(officers=officers,
                                    justice_active=True)
        decisions = decide(state, sites=_sites())
        self.assertEqual(
            [d for d in decisions
             if d.goal_key == "justice:activate"], [])

    def test_no_officer_no_activation_decision(self):
        state = self._justice_state(justice_active=False)
        decisions = decide(state, sites=_sites())
        self.assertEqual(
            [d for d in decisions
             if d.goal_key == "justice:activate"], [])

    def test_expiring_mandate_surfaces_fulfilment(self):
        mandate = {"id": 3, "mode": "Make", "item_type": "CHAIR",
                   "amount_total": 2, "amount_remaining": 1,
                   "timeout_counter": 800, "timeout_limit": 1000,
                   "punishment": {"hammerstrikes": 0,
                                  "prison_time": 1}}
        state = self._justice_state(mandates=[mandate])
        decisions = decide(state, sites=_sites())
        expiring = [d for d in decisions
                    if d.goal_key == "justice:mandate-expiring"]
        self.assertEqual(len(expiring), 1)
        self.assertEqual(expiring[0].priority, 2)
        self.assertIn("CHAIR", expiring[0].reason)
        self.assertIn("never trade a banned good out",
                      expiring[0].reason)

    def test_no_sheriff_recommends_appointment_without_making_one(self):
        state = self._justice_state(crimes=[self._crime()])
        decisions = decide(state, sites=_sites())
        missing = [d for d in decisions
                   if d.goal_key == "justice:no-sheriff"]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0].priority, 3)
        self.assertEqual(missing[0].action, "log")
        self.assertNotIn("ui:appoint_noble",
                         [d.action for d in decisions
                          if d.goal_key.startswith("justice:")])

    def test_undiscovered_crime_alone_no_sheriff_demand(self):
        # Live 2026-12-12: discovered False / 0 witnesses is not
        # a case yet, so it alone must not demand a sheriff.
        crime = self._crime(
            flags={"needs_trial": True, "sentenced": False,
                   "discovered": False},
            witnesses=[])
        state = self._justice_state(crimes=[crime])
        decisions = decide(state, sites=_sites())
        self.assertEqual(
            [d for d in decisions
             if d.goal_key == "justice:no-sheriff"], [])

    def test_sheriff_appointed_no_recommendation(self):
        officers = {"LAW_ENFORCEMENT": [
            {"id": 6, "position_id": 6, "histfig_id": 100,
             "unit_id": 1, "name": "Urist McTest"}]}
        state = self._justice_state(crimes=[self._crime()],
                                    officers=officers)
        decisions = decide(state, sites=_sites())
        self.assertEqual(
            [d for d in decisions
             if d.goal_key == "justice:no-sheriff"], [])

    def test_malformed_justice_section_no_decisions(self):
        state = load_state()
        state["justice"] = {"crimes": "nope"}
        decisions = decide(state, sites=_sites())
        self.assertEqual(
            [d for d in decisions
             if d.goal_key.startswith("justice:")], [])


class TestPlannerIndustries(unittest.TestCase):
    """R2-20 planner rules 1-3, 6, 8, 9 (§4d): fuel first, ore
    before smelter, one chain at a time at bootstrap, lye only
    when the ashery reads back, never a job for a workshop
    that does not read back, and smelt via a material-specific
    manager order."""

    def _ind_state(self):
        state = load_state()
        _set_stock(state, drink_units=38, food_units=32,
                   wood_units=118, stone_units=26, fuel_units=0,
                   ash_units=1, anvil_units=1, blocks_units=0,
                   metal_bar_units=0)
        state["stocks"]["fuel_by_kind"] = {"charcoal": 0, "coke": 0}
        state["stocks"]["by_material"] = [
            {"type": "BOULDER", "material": "LIMESTONE",
             "units": 6},
            {"type": "BOULDER", "material": "MARBLE", "units": 6},
        ]
        state["jobs"] = {"list": []}
        # Carpenter + kitchen already stand, so the production
        # build rules do not claim the tick's build first. The
        # loom + clothier also stand, so the §4c clothing builds
        # do not claim it either (one build per tick).
        _add_building(state, "Workshop", "Carpenters", bid=7)
        _add_building(state, "Workshop", "Kitchen", bid=8)
        _add_building(state, "Workshop", "Loom", bid=11)
        _add_building(state, "Workshop", "Clothiers", bid=12)
        return state

    def _goals(self, state):
        return [d.goal_key for d in decide(state, sites=_sites())]

    def test_wood_furnace_first(self):
        state = self._ind_state()
        goals = self._goals(state)
        self.assertIn("production:woodfurnace", goals)

    def test_fuel_first_queues_charcoal(self):
        state = self._ind_state()
        _add_building(state, "Furnace", "WoodFurnace", bid=13)
        goals = self._goals(state)
        self.assertIn("production:make_charcoal", goals)
        # No smelter without ore (rule 2).
        self.assertNotIn("production:smelter", goals)

    def test_smelter_builds_with_ore(self):
        state = self._ind_state()
        _add_building(state, "Furnace", "WoodFurnace", bid=13)
        _set_stock(state, fuel_units=2)
        state["stocks"]["fuel_by_kind"] = {"charcoal": 2,
                                           "coke": 0}
        state["stocks"]["by_material"].append(
            {"type": "BOULDER", "material": "GALENA", "units": 3})
        goals = self._goals(state)
        self.assertIn("production:smelter", goals)

    def _forge_state(self):
        # Wood furnace + smelter stand, fuel + ore on hand,
        # anvil on hand: the shape the forge rule fires on.
        state = self._ind_state()
        _add_building(state, "Furnace", "WoodFurnace", bid=13)
        _add_building(state, "Furnace", "Smelter", bid=14)
        _set_stock(state, fuel_units=2)
        state["stocks"]["fuel_by_kind"] = {"charcoal": 2,
                                           "coke": 0}
        state["stocks"]["by_material"].append(
            {"type": "BOULDER", "material": "GALENA", "units": 3})
        return state

    def test_forge_build_held_without_forge_labor(self):
        # Rule 3 forge-labor precondition: no citizen holds a
        # forge labor, so the build must NOT fire — the planner
        # enables FORGE_WEAPON first (the proven labor) and
        # the build waits a tick.
        state = self._forge_state()
        goals = self._goals(state)
        self.assertNotIn("production:forge", goals)
        decisions = decide(state, sites=_sites())
        toggles = [d for d in decisions
                   if d.action == "labor_toggle"
                   and d.kwargs.get("labor") == "FORGE_WEAPON"]
        self.assertEqual(len(toggles), 1)
        self.assertTrue(toggles[0].goal_key.startswith(
            "labor:FORGE_WEAPON:"))

    def test_forge_builds_with_forge_labor(self):
        # A forge labor held: the build fires.
        state = self._forge_state()
        state["units"]["citizens"][0]["labors"].append(
            "FORGE_WEAPON")
        goals = self._goals(state)
        self.assertIn("production:forge", goals)
        decisions = decide(state, sites=_sites())
        builds = [d for d in decisions
                  if d.goal_key == "production:forge"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].action, "build_workshop")
        self.assertEqual(builds[0].kwargs["kind"], "forge")

    def test_forge_build_held_with_no_candidate(self):
        # No citizen can take the labor (no labors list
        # anywhere): no toggle, no build — a held log names
        # the reason instead of a doomed build.
        state = self._forge_state()
        for c in state["units"]["citizens"]:
            c.pop("labors", None)
        goals = self._goals(state)
        self.assertNotIn("production:forge", goals)
        decisions = decide(state, sites=_sites())
        self.assertEqual(
            [d for d in decisions
             if d.action == "labor_toggle"
             and d.kwargs.get("labor") == "FORGE_WEAPON"], [])
        held = [d for d in decisions
                if d.goal_key == "production:forge:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")

    def test_forge_toggle_skips_insane(self):
        # VG-49's case at the forge toggle: every citizen is
        # Raving at category 2 — no toggle, no build; the held
        # log names the reason instead of a doomed build.
        state = self._forge_state()
        for c in state["units"]["citizens"]:
            c["mood"] = 6
            c["mood_name"] = "Raving"
            c["stress"] = {"level": 50000, "category": 2}
        goals = self._goals(state)
        self.assertNotIn("production:forge", goals)
        decisions = decide(state, sites=_sites())
        self.assertEqual(
            [d for d in decisions
             if d.action == "labor_toggle"
             and d.kwargs.get("labor") == "FORGE_WEAPON"], [])
        held = [d for d in decisions
                if d.goal_key == "production:forge:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")

    def test_forge_toggle_skips_insane_lowest_id(self):
        # The lowest-id citizen (15196, the toggle's pick when
        # all are sane) is Raving at category 2: the toggle
        # names the next citizen, never him.
        state = self._forge_state()
        c = state["units"]["citizens"][0]
        self.assertEqual(c["id"], 15196)
        c["mood"] = 6
        c["mood_name"] = "Raving"
        c["stress"] = {"level": 50000, "category": 2}
        decisions = decide(state, sites=_sites())
        toggles = [d for d in decisions
                   if d.action == "labor_toggle"
                   and d.kwargs.get("labor") == "FORGE_WEAPON"]
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["unit"], 15197)
        self.assertTrue(toggles[0].goal_key.startswith(
            "labor:FORGE_WEAPON:"))

    def test_forge_build_held_when_only_forge_labor_holder_insane(self):
        # LP-21: the only forge-labor holder is Raving at
        # category 2 (VG-49 values) — before the fix the build
        # fired for a forge nobody could work; now the build
        # waits and the labor goes to a sane dwarf first.
        state = self._forge_state()
        state["units"]["citizens"][0]["labors"].append(
            "FORGE_WEAPON")
        mad = state["units"]["citizens"][0]
        mad["mood"] = 6
        mad["mood_name"] = "Raving"
        mad["stress"] = {"level": 50000, "category": 2}
        goals = self._goals(state)
        self.assertNotIn("production:forge", goals)
        decisions = decide(state, sites=_sites())
        toggles = [d for d in decisions
                   if d.action == "labor_toggle"
                   and d.kwargs.get("labor") == "FORGE_WEAPON"]
        self.assertEqual(len(toggles), 1)

        self.assertNotEqual(toggles[0].kwargs["unit"], mad["id"])

    def test_weaver_toggle_when_only_weaver_holder_insane(self):
        # LP-21 (§11): the only WEAVER holder is Raving at
        # category 2 (VG-49 values) — the want read met before
        # the fix, so the loom's thread waited with no weaver
        # to work it. Drink/food healthy, so rule 1b stays
        # out of the way.
        state = self._ind_state()
        state["units"]["citizens"] = [
            {"id": 1, "name": "Mad", "profession": "Weaver",
             "idle": False, "labors": ["WEAVER"],
             "stress": {"level": 50000, "category": 2},
             "mood": 6, "mood_name": "Raving"},
            {"id": 2, "name": "Bomrek", "profession": "Peasant",
             "idle": True, "labors": [],
             "stress": {"level": 0, "category": 3}},
        ]
        toggles = [d for d in decide(state, sites=_sites())
                   if d.action == "labor_toggle"
                   and d.kwargs.get("labor") == "WEAVER"]
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].kwargs["unit"], 2)
        self.assertEqual(toggles[0].goal_key, "labor:WEAVER:2")

    def test_forge_build_held_without_anvil(self):
        # No anvil on hand: no toggle, no build.
        state = self._forge_state()
        _set_stock(state, anvil_units=0)
        goals = self._goals(state)
        self.assertNotIn("production:forge", goals)
        decisions = decide(state, sites=_sites())
        self.assertEqual(
            [d for d in decisions
             if d.goal_key == "production:forge"
             or (d.action == "labor_toggle"
                 and d.kwargs.get("labor") == "FORGE_WEAPON")],
            [])

    def test_make_lye_fires_only_with_ashery_ash_bucket(self):
        # R2-21 remainder3: make_lye JOB_SPEC landed with live
        # proof (proof/r2-21-remainder3), un-dormanting rule 6.
        # It fires only with a built ashery, ash >= 2 (one bar
        # stays for direct potash), an empty bucket, and lye
        # known-zero — never on unknown lye stock.
        state = self._ind_state()
        _set_stock(state, ash_units=3, bucket_units=2,
                   lye_units=0)
        self.assertNotIn("production:make_lye",
                         self._goals(state))
        _add_building(state, "Workshop", "Ashery", bid=15)
        self.assertIn("production:make_lye", self._goals(state))
        _set_stock(state, lye_units=1)
        self.assertNotIn("production:make_lye",
                         self._goals(state))
        _set_stock(state, lye_units=0, ash_units=1)
        self.assertNotIn("production:make_lye",
                         self._goals(state))

    def _smelt_state(self, ore=(("GALENA", 3),), fuel=2):
        # Smelter stands, fuel on hand, ore on hand — the
        # shape the smelt rule fires on.
        state = self._ind_state()
        _add_building(state, "Furnace", "WoodFurnace", bid=13)
        _add_building(state, "Furnace", "Smelter", bid=14)
        _set_stock(state, fuel_units=fuel)
        state["stocks"]["fuel_by_kind"] = {"charcoal": fuel,
                                           "coke": 0}
        for token, units in ore:
            state["stocks"]["by_material"].append(
                {"type": "BOULDER", "material": token,
                 "units": units})
        return state

    def _smelt_decision(self, state, manager=None):
        decisions = decide(state, sites=_sites(), manager=manager)
        return [d for d in decisions
                if d.goal_key == "production:smelt_ore"]

    def test_smelt_fires_with_ore_and_fuel(self):
        state = self._smelt_state()
        found = self._smelt_decision(state)
        self.assertEqual(len(found), 1)
        d = found[0]
        self.assertEqual(d.action, "manager_order_create")
        # 3 galena boulders, 2 fuel: capped at the fuel.
        self.assertEqual(d.kwargs["job_type"], "SmeltOre")
        self.assertEqual(d.kwargs["amount"], 2)
        self.assertEqual(d.kwargs["ore_token"], "GALENA")

    def test_smelt_picks_most_plentiful_ore(self):
        state = self._smelt_state(ore=(("GALENA", 3),
                                       ("NATIVE_GOLD", 5)), fuel=2)
        found = self._smelt_decision(state)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].kwargs["ore_token"], "NATIVE_GOLD")
        self.assertEqual(found[0].kwargs["amount"], 2)

    def test_smelt_held_without_manager(self):
        state = self._smelt_state()
        self.assertEqual(self._smelt_decision(state, manager=False),
                         [])

    def test_smelt_held_without_fuel(self):
        state = self._smelt_state(fuel=0)
        self.assertEqual(self._smelt_decision(state), [])
        # Rule 1 fires instead: charcoal first.
        self.assertIn("production:make_charcoal",
                      self._goals(state))

    def test_smelt_held_without_smelter(self):
        state = self._ind_state()
        _add_building(state, "Furnace", "WoodFurnace", bid=13)
        _set_stock(state, fuel_units=2)
        state["stocks"]["fuel_by_kind"] = {"charcoal": 2, "coke": 0}
        state["stocks"]["by_material"].append(
            {"type": "BOULDER", "material": "GALENA", "units": 3})
        self.assertEqual(self._smelt_decision(state), [])
        # Rule 2 fires instead: build the smelter.
        self.assertIn("production:smelter", self._goals(state))

    def test_smelt_held_when_in_flight(self):
        # A queued SmeltOre job holds the rule.
        state = self._smelt_state()
        state["jobs"]["list"].append(
            {"id": 500, "type": "SmeltOre", "worker": None})
        self.assertEqual(self._smelt_decision(state), [])
        # So does a pending SmeltOre manager order.
        state = self._smelt_state()
        state["jobs"]["manager_orders"] = [
            {"id": 3, "job_type": "SmeltOre",
             "job_type_name": "SmeltOre", "amount_left": 1,
             "amount_total": 1}]
        self.assertEqual(self._smelt_decision(state), [])

    def test_smelt_held_for_unsmeltable_ore_only(self):
        # PYROLUSITE is an ore token but has no smeltable
        # product (Ore page) — the rule never picks it.
        state = self._smelt_state(ore=(("PYROLUSITE", 5),))
        self.assertEqual(self._smelt_decision(state), [])


class TestFirstFreeSiteOverlap(unittest.TestCase):
    """Claimed footprints, not just origins (live scratch
    2026-12-14, vg49-lp26-claim-mood): derived workshop sites
    (97,104,175) and (97,103,175) are overlapping 3x3 origins;
    craft relief took the first, meal relief the second in
    the same tick, and the kitchen build failed site-not-free
    on the craftsdwarf workshop's tiles."""

    def _build(self, pos, action="build_workshop", **kw):
        return Decision(4, "needs", "build", "why", action,
                        {"pos": list(pos), **kw},
                        goal_key="needs:test")

    def test_overlapping_origin_is_taken(self):
        sites = [(97, 104, 175), (97, 103, 175), (95, 108, 175)]
        claimed = [self._build((97, 104, 175))]
        self.assertEqual(_first_free_site(sites, claimed),
                         (95, 108, 175))

    def test_adjacent_non_overlapping_is_free(self):
        sites = [(100, 104, 175), (97, 107, 175)]
        claimed = [self._build((97, 104, 175))]
        self.assertEqual(_first_free_site(sites, claimed),
                         (100, 104, 175))

    def test_zone_footprint_claims_its_tiles(self):
        sites = [(95, 109, 175), (90, 90, 175)]
        claimed = [self._build((95, 108, 175),
                               action="create_zone",
                               width=3, height=3)]
        self.assertEqual(_first_free_site(sites, claimed),
                         (90, 90, 175))

    def test_other_z_is_free_and_malformed_skipped(self):
        sites = [("x", 1, 175), (97, 104, 176)]
        claimed = [self._build((97, 104, 175))]
        self.assertEqual(_first_free_site(sites, claimed),
                         (97, 104, 176))
        self.assertIsNone(_first_free_site("nope", claimed))


if __name__ == "__main__":
    unittest.main()
