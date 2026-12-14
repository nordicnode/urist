"""Barrel refill rate (RR3-11 live leg, 2026-12-13).

Live leg: the standing floor (c0f5f08) fires on the live
fort — decisions 1124/1127/1148/1154/1184 executed top-ups,
empties 0-7, drink 567-798u, model brews x4-x7 executing,
no brew blocked for barrels since deploy. But refill is
one workshop serial: scratch (brew-warn-base, 3 CARPENTER
holders after toggles on Uvash/Tun, 6 make_barrel queued at
Carpenters #3, jobs 1349-1351) showed exactly one job
claimed at a time, ~1 barrel per ~2000 ticks. Extra
holders at one bench do not parallelize; a x5-x7 brew batch
drains the floor faster than one bench refills it, and the
top-up queued the whole want at the first carpenter.

Fix pinned here: the top-up splits across every Carpenters
workshop (per-shop goal keys), the standing step builds a
second carpenter on a deep deficit (want >= 4) on a fort
that can staff it, the CARPENTER staffing toggle rides
along, and idle-hands maps a queued barrel queue to
CARPENTER (want 2 at 3+ queued). States are the real
observe fixture with targeted mutations, mirroring the
live/scratch shapes above.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.idle import idle_hands_step, waiting_work  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    _barrel_steps,
    _safety_net_decisions,
    decide,
    state_summary,
)

FIXTURE = (Path(__file__).resolve().parent
           / "fixtures" / "observe-athelunol.json")
BOX = (70, 87, 175, 92, 98, 175)
SITES = {"workshop_sites": [(97, 96, 175), (96, 96, 175),
                            (98, 96, 175)],
         "bed_sites": [(92, 90, 175), (93, 90, 175)],
         "farm_site": (90, 95, 175),
         "food_stockpile_box": (93, 87, 176, 97, 91, 176)}


def _add_workshop(state, subtype, bid):
    state["buildings"]["list"].append(
        {"id": bid, "type": "Workshop", "type_id": 0,
         "subtype": subtype, "x1": 88, "y1": 85, "x2": 90,
         "y2": 87, "z": 175, "center": [89, 86, 175],
         "construction_stage": 3, "jobs": 0,
         "contained_items": 0})
    state["buildings"]["count"] = len(state["buildings"]["list"])


def _live_state(drink=798, barrels=0, plants=521, wood=12,
                stills=1, carpenters=1):
    """Live decision-1212 shape: drink 798u, empties low,
    plants plentiful, one Still, carpenter(s) as given."""
    state = json.loads(FIXTURE.read_text())
    state["stocks"].update(drink_units=drink,
                           empty_barrels=barrels,
                           wood_units=wood)
    state["stocks"]["by_material"] = [
        {"type": "PLANT", "units": plants,
         "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL"}]
    state["stocks"]["brewable_stacks"] = 30
    for i in range(stills):
        _add_workshop(state, "Still", 10 + i)
    for i in range(carpenters):
        _add_workshop(state, "Carpenters", 20 + i)
    return state


def _pad_citizens(state, total=17):
    """Clone fixture citizens (new ids) to the live/scratch
    fort size (17) — the fixture embark has 7, below the
    parallel-build staffing gate."""
    citizens = state["units"]["citizens"]
    base = list(citizens)
    i = 0
    while len(citizens) < total:
        clone = json.loads(json.dumps(base[i % len(base)]))
        clone["id"] = 90000 + i
        clone["name"] = f"Clone{i}"
        # Clones do not add CARPENTER holders.
        clone["labors"] = [x for x in (clone.get("labors")
                                       or [])
                           if x != "CARPENTER"]
        citizens.append(clone)
        i += 1
    return state


def _queues(decisions):
    return [d for d in decisions
            if d.action == "queue_job"
            and d.kwargs.get("job") == "make_barrel"]


class SplitRefillTests(unittest.TestCase):
    def test_want_splits_across_carpenters(self):
        # Floor 5, 0 empties, 2 benches: 3 + 2, not 5 at #20.
        decisions = decide(_live_state(carpenters=2),
                           sites=SITES, gather_box=BOX)
        queues = _queues(decisions)
        self.assertEqual(
            sorted((d.kwargs["building_id"],
                    d.kwargs["count"]) for d in queues),
            [(20, 3), (21, 2)])
        self.assertEqual(
            sorted(d.goal_key for d in queues),
            ["drink:barrels:20", "drink:barrels:21"])
        self.assertIn("split", queues[0].reason)

    def test_single_carpenter_keeps_plain_goal_key(self):
        decisions = decide(_live_state(barrels=2),
                           sites=SITES, gather_box=BOX)
        queues = _queues(decisions)
        self.assertEqual(len(queues), 1)
        self.assertEqual(queues[0].goal_key, "drink:barrels")
        self.assertEqual(queues[0].kwargs["count"], 3)

    def test_split_counts_queued_jobs(self):
        state = _live_state(carpenters=2)
        state["jobs"]["list"].extend(
            {"id": 1349 + i, "type": "CustomReaction",
             "job_type": 211, "reaction": "MAKE WOODEN BARREL",
             "pos": [106, 101, 55]} for i in range(3))
        decisions = decide(state, sites=SITES, gather_box=BOX)
        queues = _queues(decisions)
        self.assertEqual(
            sum(d.kwargs["count"] for d in queues), 2)

    def test_want_capped_by_wood_minus_queued(self):
        # Scratch decision 1 shape: floor 10 (2 Stills),
        # 2 empties, 5 queued, 7 wood — want 3 queues past
        # the material precondition (need 8, have 7) and
        # fails; cap to wood - queued = 2.
        state = _live_state(barrels=2, wood=7, stills=2)
        state["jobs"]["list"].extend(
            {"id": 1349 + i, "type": "CustomReaction",
             "job_type": 211, "reaction": "MAKE WOODEN BARREL",
             "pos": [106, 101, 55]} for i in range(5))
        decisions = decide(state, sites=SITES, gather_box=BOX)
        queues = _queues(decisions)
        self.assertEqual(
            sum(d.kwargs["count"] for d in queues), 2)

    def test_safety_net_split_and_per_shop_backoff(self):
        net = _safety_net_decisions(
            _live_state(carpenters=2), [], SITES, [],
            blocked=frozenset({"drink:barrels:20"}))
        queues = _queues(net)
        # Shop #20 in backoff; #21 still refills.
        self.assertEqual(
            [(d.kwargs["building_id"], d.kwargs["count"])
             for d in queues], [(21, 2)])


class ParallelBuildTests(unittest.TestCase):
    def test_deep_deficit_builds_second_carpenter(self):
        decisions = decide(_pad_citizens(_live_state()),
                           sites=SITES, gather_box=BOX)
        builds = [d for d in decisions
                  if d.goal_key == "drink:barrels:parallel"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].action, "build_workshop")
        self.assertEqual(builds[0].kwargs["kind"], "carpenter")
        self.assertIn("second carpenter", builds[0].reason)
        # The queue at the existing bench still goes out.
        self.assertEqual(len(_queues(decisions)), 1)

    def test_shallow_deficit_no_second_carpenter(self):
        # Want 3 (< 4): one bench refills in ~3900 ticks,
        # inside a batch spacing; no sprawl.
        decisions = decide(_live_state(barrels=2),
                           sites=SITES, gather_box=BOX)
        self.assertFalse([d for d in decisions
                          if d.goal_key
                          == "drink:barrels:parallel"])

    def test_two_carpenters_no_third(self):
        decisions = decide(_live_state(carpenters=2),
                           sites=SITES, gather_box=BOX)
        self.assertFalse([d for d in decisions
                          if d.goal_key
                          == "drink:barrels:parallel"])

    def test_no_site_no_build_but_queue(self):
        decisions = decide(_live_state(), sites={},
                           gather_box=BOX)
        self.assertFalse([d for d in decisions
                          if d.goal_key
                          == "drink:barrels:parallel"])
        self.assertEqual(len(_queues(decisions)), 1)


class StaffingTests(unittest.TestCase):
    def test_carpenter_toggle_rides_parallel_build(self):
        # Fixture citizens: strip CARPENTER from all but one
        # so holders (1) < shops after build (2).
        state = _pad_citizens(_live_state())
        citizens = state["units"]["citizens"]
        kept = False
        for c in citizens:
            labors = c.get("labors") or []
            if "CARPENTER" in labors and kept:
                c["labors"] = [x for x in labors
                               if x != "CARPENTER"]
            elif "CARPENTER" in labors:
                kept = True
        if not kept and citizens:
            citizens[0]["labors"] = (
                (citizens[0].get("labors") or []) + ["CARPENTER"])
        decisions = decide(state, sites=SITES, gather_box=BOX)
        toggles = [d for d in decisions
                   if d.action == "labor_toggle"
                   and d.kwargs.get("labor") == "CARPENTER"]
        self.assertEqual(len(toggles), 1)
        self.assertTrue(toggles[0].kwargs["on"])

    def test_malformed_summary_never_raises(self):
        summary = state_summary(_live_state())
        summary["citizen_list"] = [None, {"id": "x"}, 42]
        steps = _barrel_steps(summary, [], SITES[
            "workshop_sites"], 2, "why", parallel=True)
        self.assertTrue(steps)  # queue still emitted


class IdleHandsBarrelTests(unittest.TestCase):
    def _summary(self, barrel_jobs=5):
        citizens = []
        for i in range(10):
            citizens.append({
                "id": 100 + i, "name": f"D{i}",
                "profession": "Peasant", "idle": i >= 1,
                "labors": ["CARPENTER"] if i == 0 else [],
                "stress": {"category": 3}})
        jobs = [{"id": 1349 + i, "type": "CustomReaction",
                 "reaction": "MAKE WOODEN BARREL",
                 "pos": [106, 101, 55]}
                for i in range(barrel_jobs)]
        return {"citizen_list": citizens, "jobs": jobs,
                "buildings": []}

    def test_waiting_work_counts_barrel_jobs(self):
        work = waiting_work(self._summary())
        self.assertEqual(work["barrel_jobs"], 5)

    def test_idle_hands_staffs_barrel_queue(self):
        step = idle_hands_step(self._summary())
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["labor"], "CARPENTER")

    def test_malformed_jobs_never_raise(self):
        summary = self._summary()
        summary["jobs"] = [None, {"reaction": 5}, "x"]
        self.assertEqual(waiting_work(summary)["barrel_jobs"], 0)


if __name__ == "__main__":
    unittest.main()
