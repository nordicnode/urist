"""Automatic capture / synthesis / briefing fold-in (R2-28).

Fixtures are the live journal shapes from the deviation proof
(proof/r2-28-remainder): suggestion build_still in force,
model deviates task:gather {count: 3} (hal rows, hashed
goal_key), outcome tracker verifies eat_now 32 -> peak 33.
Rows are written through the real Journal; the suggestion
record carries fort identity + absolute tick as the planner
now journals them. The live proof is
proof/r2-28-capture/PROOF.md.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import (attention, briefings, capture,  # noqa: E402
                             deviation, reflection, skills)
from dfagent_harness.assembler import _briefing_lines  # noqa: E402
from dfagent_harness.clock import absolute_tick  # noqa: E402
from dfagent_harness.planner import Decision, Journal  # noqa: E402

SUGGESTION = ("Suggested action: NO STILL EXISTS, so brewing "
              "is impossible until you build one. Build a still "
              "FIRST: build_workshop kind=still (a probe-verified "
              "free 3x3 site). Only then queue_job brew at the "
              "new still.")
YEAR = 125


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.journal = Journal(self.dir / "journal.db")

    def tearDown(self):
        self.journal.close()
        self.tmp.cleanup()

    def _deviate(self, tick, before, peak, verdict_tick,
                 fort="Udibendok", save_dir="r228c-clean",
                 kwargs=None, reason="gather first, still later",
                 verdict=True):
        self.journal.log_event(
            "suggestion_offered",
            json.dumps({
                "suggestion": SUGGESTION,
                "job": deviation.suggestion_job(SUGGESTION),
                "fort": fort, "save_dir": save_dir,
                "abs_tick": absolute_tick(YEAR, tick)}),
            tick=tick, year=YEAR)
        self.journal.log_decision(
            Decision(priority=2, domain="needs", decision="act",
                     reason=reason, action="task:gather",
                     kwargs=kwargs if kwargs is not None
                     else {"count": 3},
                     goal_key="task:gather:f40fc3c5"),
            tick, YEAR, ok=True, decider="hal")
        self.journal.log_event(
            "outcome_expected",
            "food:gather via task:gather "
            "(task:gather:f40fc3c5): expect eat_now > "
            f"{before} by tick {absolute_tick(YEAR, tick) + 3600}",
            tick=tick, year=YEAR)
        if verdict:
            self.journal.log_event(
                "outcome_verified",
                f"food:gather via task:gather: eat_now {before} "
                f"-> peak {peak} within window (deadline "
                f"{absolute_tick(YEAR, tick) + 3600})",
                tick=verdict_tick, year=YEAR)


class TestCaptureChain(_Case):
    def test_mint_then_promote_then_briefing(self):
        self._deviate(101323, 32, 33, 102000)
        out = reflection.reflect(self.dir, force=True)
        self.assertEqual(len(out["capture"]["minted"]), 1)
        name = out["capture"]["minted"][0]
        library = skills.list_skills(self.dir)
        self.assertEqual(len(library), 1)
        record = library[0]
        self.assertEqual(record["status"], "candidate")
        self.assertEqual(record["sequence"],
                         [{"action": "task:gather",
                           "params": {"count": 3}}])
        self.assertEqual(record["events"], ["low_food"])
        self.assertEqual(record["reason"],
                         "gather first, still later")
        evidence = record["successes"][0]
        self.assertEqual(evidence["fort"],
                         "Udibendok (r228c-clean)")
        self.assertEqual(evidence["tick_start"],
                         absolute_tick(YEAR, 101323))
        self.assertEqual(evidence["tick_end"],
                         absolute_tick(YEAR, 102000))
        self.assertEqual((evidence["before"], evidence["after"]),
                         (32, 33))
        # Lesson names the mint; synthesis carries the pattern.
        lesson = next(x for x in out["lessons"]
                      if x["kind"] == "deviation_worked")
        self.assertIn(f"candidate minted as {name}",
                      lesson["evidence"]["capture"])
        self.assertEqual(lesson["evidence"]["candidate"], name)
        self.assertEqual(lesson["evidence"]["events"],
                         ["low_food"])
        synthesis = out["synthesis"]
        self.assertEqual(synthesis["method"], "deterministic")
        self.assertEqual(synthesis["counts"]["candidates"], 1)
        self.assertTrue(synthesis["by_event"]["low_food"])
        # Candidate is NOT offered in briefings yet (one
        # success is a story); lesson + synthesis are.
        offerings = reflection.briefing_offerings(self.dir)
        self.assertEqual(offerings["low_food"]["skills"], [])
        self.assertTrue(offerings["low_food"]["lessons"])
        self.assertTrue(offerings["low_food"]["synthesis"])

        # Idempotent: same journal, no second mint/promotion.
        again = reflection.reflect(self.dir, force=True)
        self.assertEqual(again["capture"]["minted"], [])
        self.assertEqual(again["capture"]["promoted"], [])
        self.assertEqual(
            skills.list_skills(self.dir)[0]["status"],
            "candidate")

        # Second distinct verdict promotes.
        self._deviate(103000, 33, 36, 104000)
        out = reflection.reflect(self.dir, force=True)
        self.assertEqual(out["capture"]["promoted"], [name])
        record = skills.get_skill(self.dir, name)
        self.assertEqual(record["status"], "skill")
        self.assertEqual(len(record["successes"]), 2)
        self.assertEqual(out["synthesis"]["counts"]["skills"], 1)

        # Briefing fold-in: low_food attention item carries
        # the promoted skill, lesson, and synthesis, rendered
        # as an option with evidence.
        offerings = reflection.briefing_offerings(self.dir)
        self.assertEqual(
            [x["name"] for x in offerings["low_food"]["skills"]],
            [name])
        state = {"status": {"year": YEAR, "year_tick": 105000},
                 "stocks": {"drink_units": 90,
                            "edible_raw_units": 3},
                 "units": {"citizens": [], "hostiles": []}}
        items = attention.build_attention(
            state, None, offerings=offerings)
        low = next(x for x in items if x["kind"] == "low_food")
        offering = low["briefing"]["offering"]
        self.assertEqual(offering["skills"][0]["name"], name)
        lines = "\n".join(_briefing_lines(low["briefing"],
                                          live=True))
        self.assertIn("Verified skill (option, not an "
                      "instruction)", lines)
        self.assertIn("task:gather", lines)
        self.assertIn("eat_now 33 -> 36", lines)
        self.assertIn("Lesson:", lines)
        self.assertIn("Synthesis:", lines)

    def test_same_verdict_credits_one_success_only(self):
        # Two deviation ticks, ONE outcome verdict (the tracker
        # judges the route): candidate, never promoted.
        self._deviate(101323, 32, 33, 102000, verdict=False)
        # Second tick before the verdict, no verdict of its own
        # (verdict written last, as live: after both rows).
        self.journal.log_event(
            "suggestion_offered",
            json.dumps({
                "suggestion": SUGGESTION, "job": "build_still",
                "fort": "Udibendok", "save_dir": "r228c-clean",
                "abs_tick": absolute_tick(YEAR, 101500)}),
            tick=101500, year=YEAR)
        self.journal.log_decision(
            Decision(priority=2, domain="needs", decision="act",
                     reason="gather first, still later",
                     action="task:gather", kwargs={"count": 3},
                     goal_key="task:gather:f40fc3c5"),
            101500, YEAR, ok=True, decider="hal")
        self.journal.log_event(
            "outcome_verified",
            "food:gather via task:gather: eat_now 32 -> peak 33 "
            "within window (deadline 50504923)",
            tick=102000, year=YEAR)
        out = reflection.reflect(self.dir, force=True)
        self.assertEqual(len(out["capture"]["minted"]), 1)
        self.assertEqual(out["capture"]["promoted"], [])
        record = skills.list_skills(self.dir)[0]
        self.assertEqual(record["status"], "candidate")
        self.assertEqual(len(record["successes"]), 1)
        self.assertTrue(any(
            "same outcome verdict" in x["reason"]
            for x in out["capture"]["skipped"]))

    def test_dropped_candidate_stays_dropped(self):
        self._deviate(101323, 32, 33, 102000)
        out = reflection.reflect(self.dir, force=True)
        name = out["capture"]["minted"][0]
        dropped = skills.record_failure(self.dir, name, {
            "fort": "Erushtathtat (r228c-clean)",
            "tick_start": absolute_tick(YEAR, 110000),
            "tick_end": absolute_tick(YEAR, 111000),
            "before": 33, "after": 33,
            "note": "re-test: eat_now never rose"})
        self.assertEqual(dropped["status"], "dropped")
        # Next pass must not re-mint from the old verdict.
        again = reflection.reflect(self.dir, force=True)
        self.assertEqual(again["capture"]["minted"], [])
        self.assertEqual(skills.list_skills(self.dir), [])
        lesson = next(x for x in again["lessons"]
                      if x["kind"] == "deviation_worked")
        self.assertIn("not in the library",
                      lesson["evidence"]["capture"])

    def test_pre_capture_record_refused_by_name(self):
        # Old-shape suggestion record: no fort, no abs_tick.
        self.journal.log_event(
            "suggestion_offered",
            json.dumps({"suggestion": SUGGESTION,
                        "job": "build_still"}),
            tick=101323, year=YEAR)
        self.journal.log_decision(
            Decision(priority=2, domain="needs", decision="act",
                     reason="gather first", action="task:gather",
                     kwargs={"count": 3},
                     goal_key="task:gather:f40fc3c5"),
            101323, YEAR, ok=True, decider="hal")
        self.journal.log_event(
            "outcome_expected",
            "food:gather via task:gather "
            "(task:gather:f40fc3c5): expect eat_now > 32 by "
            "tick 50504923", tick=101323, year=YEAR)
        self.journal.log_event(
            "outcome_verified",
            "food:gather via task:gather: eat_now 32 -> peak 33 "
            "within window (deadline 50506694)",
            tick=102000, year=YEAR)
        out = reflection.reflect(self.dir, force=True)
        self.assertEqual(out["capture"]["minted"], [])
        self.assertEqual(skills.list_skills(self.dir), [])
        lesson = next(x for x in out["lessons"]
                      if x["kind"] == "deviation_worked")
        self.assertIn("not captured: journal records no fort "
                      "identity", lesson["evidence"]["capture"])


class TestCandidatePayloadRefusals(unittest.TestCase):
    def _record(self, **over):
        record = {
            "verdict": "worked", "fort": "Udibendok",
            "save_dir": "r228c-clean", "abs_tick": 1000,
            "suggestion_job": "build_still",
            "outcome": {"detail": "food:gather via task:gather: "
                                  "eat_now 32 -> peak 33",
                        "metric": {"metric": "eat_now",
                                   "before": 32, "peak": 33},
                        "event_id": 7, "abs_tick": 2000}}
        record.update(over)
        return record

    def _action(self, **over):
        action = {"action": "task:gather", "ok": 1,
                  "goal_key": "task:gather:f40fc3c5",
                  "kwargs": '{"count": 3}',
                  "reason": "gather first"}
        action.update(over)
        return action

    def test_refusal_table(self):
        cases = [
            (self._record(verdict="pending"), self._action(),
             "did not work"),
            (self._record(), self._action(ok=0),
             "did not succeed"),
            (self._record(fort=None, save_dir=None),
             self._action(), "no fort identity"),
            (self._record(abs_tick=None), self._action(),
             "no absolute tick"),
            (self._record(abs_tick=True), self._action(),
             "no absolute tick"),
            (self._record(outcome=None), self._action(),
             "no outcome verdict"),
            (self._record(outcome={
                "metric": {"metric": "eat_now", "before": 33,
                           "peak": 33},
                "abs_tick": 2000}), self._action(),
             "not a strict improvement"),
            (self._record(outcome={
                "metric": {"metric": "eat_now", "before": 32,
                           "peak": 33},
                "abs_tick": None}), self._action(),
             "no absolute tick"),
            (self._record(), self._action(reason=""),
             "no reason"),
            (self._record(),
             self._action(action="not_a_catalog_action"),
             "not a catalog action"),
            (self._record(),
             self._action(kwargs='{"count": 3, "bogus": 1}'),
             "refusing to drop"),
            (self._record(), self._action(kwargs="not json"),
             "not JSON"),
            (None, self._action(), "did not work"),
            (self._record(), None, "did not succeed"),
        ]
        for record, action, fragment in cases:
            payload, refusal = capture.candidate_payload(
                record, action)
            self.assertIsNone(payload, (record, action))
            self.assertIn(fragment, refusal)

    def test_event_kinds_from_route_not_reason(self):
        self.assertEqual(
            capture.event_kinds_for("food:gather", "eat_now"),
            ["low_food"])
        self.assertEqual(
            capture.event_kinds_for("drink:brew", "drink"),
            ["low_drink"])
        self.assertEqual(
            capture.event_kinds_for("task:gather:abc", "eat_now"),
            ["low_food"])
        self.assertEqual(
            capture.event_kinds_for("sleep:bed", "beds"), [])


class TestOfferingBounds(unittest.TestCase):
    def test_attach_offering_validates_and_bounds(self):
        briefing = {"kind": "low_food", "what": "x"}
        offering = {
            "skills": [{"name": f"s{i}",
                        "sequence": [{"action": "task:gather",
                                      "params": {"count": 3}}],
                        "verification": {"metric": "eat_now"},
                        "successes": 2,
                        "evidence": {"before": 1, "after": 2}}
                       for i in range(5)]
                      + [{"name": 7}, "junk"],
            "lessons": [{"summary": "l" * 400}] * 5,
            "synthesis": ["line"] * 5}
        out = briefings.attach_offering(briefing, offering)
        self.assertEqual(len(out["offering"]["skills"]), 2)
        self.assertEqual(len(out["offering"]["lessons"]), 2)
        self.assertEqual(
            len(out["offering"]["lessons"][0]["summary"]), 300)
        self.assertEqual(len(out["offering"]["synthesis"]), 2)
        # Nothing honest to attach: briefing unchanged.
        self.assertEqual(
            briefings.attach_offering(briefing, {"skills": []}),
            briefing)
        self.assertEqual(
            briefings.attach_offering(briefing, None), briefing)
        self.assertIsNone(
            briefings.attach_offering(None, offering))


if __name__ == "__main__":
    unittest.main()


class TestProductionCapture(_Case):
    """RR4-3: capture beyond food/drink. Journal shapes are
    the live outcome detail strings with a production route
    (production:coffins via queue_job: coffin_units 0 -> peak
    1 ...); the deviation is from the same build_still
    suggestion as the food fixture."""

    def _deviate_coffin(self, tick, before, peak, verdict_tick):
        self.journal.log_event(
            "suggestion_offered",
            json.dumps({
                "suggestion": SUGGESTION,
                "job": deviation.suggestion_job(SUGGESTION),
                "fort": "Udibendok", "save_dir": "r228c-clean",
                "abs_tick": absolute_tick(YEAR, tick)}),
            tick=tick, year=YEAR)
        self.journal.log_decision(
            Decision(priority=2, domain="needs", decision="act",
                     reason="coffins before the still: the dead "
                            "are unburied",
                     action="queue_job",
                     kwargs={"job": "make_coffin", "count": 1,
                            "building_id": "bldg_3"},
                     goal_key="production:make_coffin"),
            tick, YEAR, ok=True, decider="hal")
        self.journal.log_event(
            "outcome_expected",
            "production:coffins via queue_job "
            "(production:make_coffin): expect coffin_units > "
            f"{before} by tick {absolute_tick(YEAR, tick) + 4800}",
            tick=tick, year=YEAR)
        self.journal.log_event(
            "outcome_verified",
            f"production:coffins via queue_job: coffin_units "
            f"{before} -> peak {peak} within window (deadline "
            f"{absolute_tick(YEAR, tick) + 4800})",
            tick=verdict_tick, year=YEAR)

    def test_production_deviation_mints_and_promotes(self):
        self._deviate_coffin(101323, 0, 1, 102000)
        out = reflection.reflect(self.dir, force=True)
        self.assertEqual(len(out["capture"]["minted"]), 1,
                         out["capture"])
        record = skills.list_skills(self.dir)[0]
        self.assertEqual(record["status"], "candidate")
        self.assertEqual(record["sequence"], [{
            "action": "queue_job",
            "params": {"job": "make_coffin", "count": 1,
                           "building_id": "bldg_3"}}])
        self.assertEqual(record["events"], ["unburied_dead"])
        self.assertEqual(
            record["verification"]["metric"], "coffin_units")
        self._deviate_coffin(103000, 1, 2, 104000)
        out = reflection.reflect(self.dir, force=True)
        self.assertEqual(len(out["capture"]["promoted"]), 1,
                         out["capture"])
        record = skills.list_skills(self.dir)[0]
        self.assertEqual(record["status"], "skill")
        offerings = reflection.briefing_offerings(self.dir)
        self.assertEqual(
            [x["name"] for x in
             offerings["unburied_dead"]["skills"]],
            [record["name"]])

    def test_event_kinds_production(self):
        self.assertEqual(
            capture.event_kinds_for("production:coffins",
                                    "coffin_units"),
            ["unburied_dead"])
        self.assertEqual(
            capture.event_kinds_for("production:make_coffin",
                                    "coffin_units"),
            ["unburied_dead"])
        self.assertEqual(
            capture.event_kinds_for("production:beds",
                                    "bed_items"), [])
