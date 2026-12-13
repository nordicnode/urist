"""Hunger/thirst preemption of long jobs (hunger-preemption).

Live evidence pinned here:
* Decisions 698/699 (live fort): Kûbuk hunger 39041 mid-
  GatherPlants #586 and Doren hunger 38735 mid-GatherPlants
  #585; the model's improvised suspends failed ok=0 "flag set
  but worker still on it" — dfhack.job.removeWorker(job, 0)
  only detaches a WORKSHOP job's worker (second arg is a
  cooldown) and returns false for GatherPlants. Scratch-proven
  paused on GatherPlants #89 (Mestthos, hunger staged 39041):
  removeWorker false, UNIT_WORKER ref + current_job unchanged;
  erasing the ref + clearing current_job detached cleanly, the
  job stayed listed suspended, he chained gathers, ate at
  hunger ~41k (41299 -> 144), and resume_job re-dispatched
  #89 ok.
* Thirst scratch: thirst staged 26000 on GatherPlants #101,
  worked to completion (thirst 26001 -> 26935), Drink2 only
  at the boundary, drank to 162. Drink does not preempt.
* Decisions 700/701: after the failed suspends the model
  cooked/gathered; each landed food step credited the ladder's
  "food" family and reset its counter, so the deterministic
  eat-suspend never took over.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness.actions import ActionResult  # noqa: E402
from dfagent_harness.decision_llm import ModelAttempt  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    Decision, Journal, Planner, decide)
from dfagent_harness.survival import (  # noqa: E402
    drink_boundary_actions, eat_boundary_actions,
    family_addressed, is_escalation_candidate,
    model_survival_families, rebuild_drink_suspended,
    rule_survival_family)
from test_planner import _sites, load_state  # noqa: E402


def _citizen(uid=10122, hunger=39041, thirst=286,
             job_type="GatherPlants", job_id=586):
    return {"id": uid, "name": "Kubuk",
            "counters": {"hunger": hunger, "thirst": thirst,
                         "sleepiness": 1000},
            "job": ({"type": job_type, "id": job_id}
                    if job_type else None),
            "mood": -1, "mood_name": "none"}


def _job(job_id=586, job_type="GatherPlants", worker=10122,
         suspend=False):
    return {"id": job_id, "type": job_type, "worker": worker,
            "suspend": suspend}


class TestDrinkBoundary(unittest.TestCase):
    def test_thirsty_on_gather_suspends(self):
        # Live scratch values: thirst past the 30000 line on a
        # claimed GatherPlants job, drink in stock.
        out = drink_boundary_actions(
            [_citizen(thirst=31000)], [_job()], 38)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["action"], "suspend_job")
        self.assertEqual(out[0]["kwargs"],
                         {"job_id": 586, "unit": 10122})
        self.assertEqual(out[0]["goal_key"],
                         "needs:drink-suspend:10122")
        self.assertEqual(out[0]["priority"], 1)
        self.assertIn("thirst 31000", out[0]["reason"])

    def test_below_line_and_no_drink_stay_silent(self):
        # Thirst 26935 was the live boundary-drink value: below
        # the suspend line the game handles it at the boundary.
        self.assertEqual(drink_boundary_actions(
            [_citizen(thirst=26935)], [_job()], 38), [])
        self.assertEqual(drink_boundary_actions(
            [_citizen(thirst=31000)], [_job()], 0), [])
        self.assertEqual(drink_boundary_actions(
            [_citizen(thirst=31000)], [_job()], None), [])

    def test_need_and_hospital_jobs_never_suspended(self):
        for job_type in ("Drink2", "Eat", "Sleep", "GiveWater",
                         "RecoverWounded", "Dig"):
            out = drink_boundary_actions(
                [_citizen(thirst=40000, job_type=job_type)],
                [_job(job_type=job_type)], 38)
            self.assertEqual(out, [], job_type)

    def test_resume_after_drinking_all_jobs(self):
        # After drinking thirst was 162 live; resume every
        # suspended job, one decision each.
        cit = _citizen(thirst=162, job_type=None)
        jobs = [_job(586, suspend=True), _job(585, suspend=True)]
        out = drink_boundary_actions(
            [cit], jobs, 38, drink_suspended={10122: {586, 585}})
        self.assertEqual(
            sorted(d["kwargs"]["job_id"] for d in out), [585, 586])
        self.assertTrue(all(
            d["goal_key"] == "needs:drink-resume:10122"
            for d in out))

    def test_chain_link_resuspended_while_thirsty(self):
        # Already in the map, took a NEW gather job: suspend
        # that too (the eat chain-gap shape).
        out = drink_boundary_actions(
            [_citizen(thirst=32000, job_id=591)],
            [_job(586, suspend=True), _job(591)], 38,
            drink_suspended={10122: {586}})
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["kwargs"]["job_id"], 591)

    def test_other_rule_unit_skipped(self):
        out = drink_boundary_actions(
            [_citizen(thirst=31000)], [_job()], 38,
            other_suspended={10122: {586}})
        self.assertEqual(out, [])

    def test_malformed_abstains(self):
        for cit in ({"id": "x"}, {"id": 1},
                    {"id": 1, "counters": {"thirst": "high"},
                     "job": {"type": "GatherPlants", "id": 1}},
                    "junk"):
            self.assertEqual(
                drink_boundary_actions([cit], [_job()], 38), [])
        self.assertEqual(
            drink_boundary_actions("junk", [_job()], 38), [])

    def test_rebuild_drink_suspended(self):
        rows = [
            {"id": 1, "ok": 1, "action": "suspend_job",
             "goal_key": "needs:drink-suspend:10122",
             "kwargs": {"unit": 10122, "job_id": 586}},
            {"id": 2, "ok": 1, "action": "suspend_job",
             "goal_key": "needs:eat-suspend:10122",
             "kwargs": {"unit": 10122, "job_id": 585}},
            {"id": 3, "ok": 0, "action": "suspend_job",
             "goal_key": "needs:drink-suspend:10122",
             "kwargs": {"unit": 10122, "job_id": 591}},
            {"id": 4, "ok": 1, "action": "resume_job",
             "goal_key": "needs:drink-resume:10122",
             "kwargs": {"unit": 10122, "job_id": 586}},
            "junk",
        ]
        self.assertEqual(rebuild_drink_suspended(rows), {})
        self.assertEqual(
            rebuild_drink_suspended(rows[:1]), {10122: {586}})


class TestBoundaryFamilies(unittest.TestCase):
    def test_rule_families_distinct_from_supply(self):
        self.assertEqual(
            rule_survival_family("needs:eat-suspend:10122"), "eat")
        self.assertEqual(
            rule_survival_family("needs:drink-resume:10122"),
            "thirst")
        self.assertEqual(rule_survival_family("food:cook"), "food")
        self.assertEqual(rule_survival_family("drink:brew"), "drink")

    def test_supply_work_does_not_address_boundary(self):
        # Decisions 700/701: cook/gather landed, ladder reset.
        cook = {"action": "task:cook", "kwargs": {},
                "goal_key": "food:cook"}
        gather = {"action": "designate_gather", "kwargs": {},
                  "goal_key": "food:gather"}
        fams = model_survival_families([cook, gather])
        self.assertFalse(family_addressed("eat", fams))
        self.assertFalse(family_addressed("thirst", fams))
        self.assertTrue(family_addressed("food", fams))

    def test_boundary_step_credits_only_its_family(self):
        susp = {"action": "suspend_job",
                "kwargs": {"job_id": 586, "unit": 10122},
                "goal_key": "needs:eat-kubuk"}
        self.assertEqual(model_survival_families([susp]), {"eat"})
        susp2 = dict(susp, goal_key="needs:drink-suspend:10122")
        self.assertEqual(model_survival_families([susp2]),
                         {"thirst"})

    def test_drink_keys_are_escalation_candidates(self):
        for key in ("needs:drink-suspend:10122",
                    "needs:drink-resume:10122"):
            self.assertTrue(is_escalation_candidate(
                {"action": "suspend_job", "kwargs": {},
                 "goal_key": key}))


class TestDecideDrinkBoundary(unittest.TestCase):
    def test_decide_emits_drink_suspend(self):
        state = load_state()
        cit = state["units"]["citizens"][0]
        cit["counters"]["thirst"] = 31000
        cit["counters"]["hunger"] = 1000
        cit["job"] = {"type": "GatherPlants", "id": 586}
        state["jobs"]["list"] = [
            {"id": 586, "type": "GatherPlants",
             "worker": cit["id"], "suspend": False}]
        got = decide(state, manager=True, sites=_sites())
        keys = [d.goal_key for d in got]
        self.assertIn(f"needs:drink-suspend:{cit['id']}", keys)


class TestLadderBoundaryFirstTick(unittest.TestCase):
    """Model cooks instead of freeing the stuck dwarf: the
    eat-suspend fires on the FIRST tick. Since
    safety-net-drink it is the safety net's row (the shared
    boundary block rides model ticks), and the ladder must
    not inject a duplicate copy."""

    def test_cook_does_not_hold_eat_suspend(self):
        state = load_state()
        cit = state["units"]["citizens"][0]
        cit["counters"]["hunger"] = 39041
        cit["job"] = {"type": "GatherPlants", "id": 586}
        state["jobs"]["list"] = [
            {"id": 586, "type": "GatherPlants",
             "worker": cit["id"], "suspend": False}]
        cook = Decision(1, "needs", "cook a meal",
                        "the model cooks instead", "task:cook",
                        {}, "food:cook")

        class _CookDecider:
            def decide(self, snapshot_text, *, tick=None,
                       dig_site=None, buildings=None, jobs=None):
                return ModelAttempt(
                    decisions=[cook], decider="llm:fake-test",
                    fallback_reason=None)

        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(
                client=object(), journal=journal, backoff_s=0.0,
                max_actions_per_tick=2,
                model_decider=_CookDecider())
            ok = ActionResult(ok=True, action="suspend_job",
                              reason="suspended",
                              detail={"job_id": 586,
                                      "unit": cit["id"],
                                      "detach": "unlink",
                                      "worker_after": None})
            with mock.patch("dfagent_harness.planner.act",
                            return_value=ok):
                records = planner.tick(
                    state, manager=True, sites=_sites(),
                    snapshot_text="snapshot")
            suspends = [r for r in records
                        if r["goal_key"]
                        == f"needs:eat-suspend:{cit['id']}"]
            self.assertEqual(len(suspends), 1)
            self.assertNotIn("SURVIVAL ESCALATION",
                             suspends[0]["reason"])
            # The landed suspend records in the eat resume map.
            self.assertEqual(
                planner._eat_suspended.get(cit["id"]), {586})
            journal.close()


class TestEatBoundaryUnchanged(unittest.TestCase):
    def test_live_698_shape(self):
        out = eat_boundary_actions([_citizen()], [_job()], 20)
        self.assertEqual(out[0]["goal_key"],
                         "needs:eat-suspend:10122")
        self.assertIn("hunger 39041", out[0]["reason"])
        self.assertIn("(20 edible units in stock)",
                      out[0]["reason"])


if __name__ == "__main__":
    unittest.main()
