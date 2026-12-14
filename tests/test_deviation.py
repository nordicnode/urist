"""Automatic deviation detection (R2-28 remainder).

Fixtures are grounded in live journal shapes (2026-12-13, live
S2 journal.db): model rows carry decider ``llm:qwen4-35b-a3b``,
actions like ``task:cook`` / ``designate_gather`` /
``queue_job``, and outcome events read ``drink:brew via
task:brew: drink 509 -> peak 512 within window (deadline
424218347)``. Rows are written through the real Journal so the
shapes cannot drift from the writer. The live proof is
proof/r2-28-remainder/PROOF.md.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import deviation, reflection  # noqa: E402
from dfagent_harness.decision_llm import ModelAttempt  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    Decision, Journal, Planner)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / \
    "observe-athelunol.json"
BREW_SUGGESTION = ("Suggested action: queue_job brew at Still "
                   "bldg_3 — the fort is short on drink and "
                   "brewing turns plants into drink.")


class TestSuggestionJob(unittest.TestCase):
    def test_explicit_catalog_forms(self):
        cases = [
            (BREW_SUGGESTION, "brew"),
            ("Suggested action: run the brew task "
             "(POST /v1/tasks/brew)", "brew"),
            ("Suggested action: queue_job make_barrel at "
             "Carpenters bldg_7", "make_barrel"),
            ("build_workshop kind=still at [10, 20, 55]",
             "build_still"),
            ("Suggested action: build a still first", "build_still"),
            ("Suggested action: designate_gather over the shrubs",
             "gather"),
            ("Suggested action: set_farm_crop on plot bldg_9",
             "farm"),
            # Live clean-base suggestion (scratch proof run 1):
            # the job in force is the FIRST step named.
            ("Suggested action: NO STILL EXISTS, so brewing is "
             "impossible until you build one. Build a still "
             "FIRST: build_workshop kind=still (a probe-verified "
             "free 3x3 site). Only then queue_job brew at the "
             "new still.", "build_still"),
        ]
        for text, job in cases:
            self.assertEqual(deviation.suggestion_job(text), job,
                             text)

    def test_no_job_forms(self):
        for text in (None, "", "   ", 42,
                     "Suggested action: none for this — a hostile "
                     "is near"):
            self.assertIsNone(deviation.suggestion_job(text), text)

    def test_action_job_live_forms(self):
        cases = [
            (("task:cook", '{"count": 2}'), "cook"),
            (("designate_gather", "{}"), "gather"),
            (("queue_job", '{"building_id": 3, "job": '
                           '"make_barrel", "count": 5}'),
             "make_barrel"),
            (("build_workshop", '{"kind": "Still"}'),
             "build_still"),
            (("dig_to_completion", "{}"), "dig"),
            (("labor_toggle", '{"labor": "BREWER"}'),
             "labor_toggle"),
            (("queue_job", "not json"), None),
            ((None, "{}"), None),
            (("", "{}"), None),
        ]
        for (action, kwargs), job in cases:
            self.assertEqual(
                deviation.action_job(action, kwargs), job, action)


class _JournalCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.journal = Journal(self.dir / "journal.db")

    def tearDown(self):
        self.journal.close()
        self.tmp.cleanup()

    def _offer(self, tick, suggestion):
        self.journal.log_event(
            "suggestion_offered",
            json.dumps({"suggestion": suggestion,
                        "job": deviation.suggestion_job(
                            suggestion)}),
            tick=tick, year=125)

    def _model(self, tick, action, goal_key, ok, reason="model "
               "reason", kwargs=None):
        self.journal.log_decision(
            Decision(priority=2, domain="needs",
                     decision="act", reason=reason, action=action,
                     kwargs=kwargs or {}, goal_key=goal_key),
            tick, 125, ok=ok, decider="llm:qwen4-35b-a3b")

    def _detect(self):
        decisions, events = reflection._read_journal(self.dir)
        return deviation.detect(decisions, events)


class TestDetect(_JournalCase):
    def test_followed_deviated_worked_failed_pending(self):
        # Tick 100: followed (queue_job brew == brew suggestion).
        self._offer(100, BREW_SUGGESTION)
        self._model(100, "queue_job", "drink:brew", True,
                    kwargs={"building_id": 3, "job": "brew"})
        # Tick 200: deviated + worked (gather instead, outcome
        # verified with the live detail shape).
        self._offer(200, BREW_SUGGESTION)
        self._model(200, "designate_gather", "food:gather", True,
                    reason="shrubs first, still is busy")
        self.journal.log_event(
            "outcome_verified",
            "food:gather via designate_gather: eat_now 11 -> "
            "peak 13 within window (deadline 423389956)",
            tick=300, year=125)
        # Tick 400: deviated + failed (action itself failed).
        self._offer(400, BREW_SUGGESTION)
        self._model(400, "task:cook", "food:cook", False)
        # Tick 500: deviated + pending (ok, no outcome verdict).
        self._offer(500, BREW_SUGGESTION)
        self._model(500, "labor_toggle", "labors:brewer", True)
        # Tick 600: no suggestion; tick 700: suggestion, no job.
        self._offer(600, None)
        self._model(600, "task:brew", "drink:brew", True)
        self._offer(700, "Suggested action: none for this")
        self._model(700, "task:brew", "drink:brew", True)

        out = self._detect()
        counts = out["counts"]
        self.assertEqual(counts["model_ticks"], 6)
        self.assertEqual(counts["followed"], 1)
        self.assertEqual(counts["deviated"], 3)
        self.assertEqual(counts["worked"], 1)
        self.assertEqual(counts["failed"], 1)
        self.assertEqual(counts["pending"], 1)
        self.assertEqual(counts["no_suggestion"], 1)
        self.assertEqual(counts["no_job"], 1)
        self.assertEqual(counts["deviation_rate"], 0.75)
        self.assertEqual(counts["deviation_success_rate"],
                         round(1 / 3, 4))
        worked = [r for r in out["deviations"]
                  if r["verdict"] == "worked"][0]
        self.assertEqual(worked["suggestion_job"], "brew")
        self.assertEqual(worked["actions"][0]["reason"],
                         "shrubs first, still is busy")
        self.assertEqual(worked["outcome"]["metric"],
                         {"metric": "eat_now", "before": 11,
                          "peak": 13})

    def test_rule_rows_and_unassigned_never_count(self):
        # Model row with no preceding suggestion event (a
        # pre-record journal): unassigned, not a deviation.
        self._model(100, "task:cook", "food:cook", True)
        # Rule fallback tick: suggestion offered, rule acted.
        self._offer(200, BREW_SUGGESTION)
        self.journal.log_decision(
            Decision(priority=2, domain="needs", decision="act",
                     reason="rule", action="task:cook", kwargs={},
                     goal_key="food:cook"),
            200, 125, ok=True, decider="rule",
            fallback_reason="timeout")
        out = self._detect()
        self.assertEqual(out["counts"]["model_ticks"], 0)
        self.assertEqual(out["counts"]["deviated"], 0)
        self.assertEqual(
            out["counts"]["unassigned_model_rows"], 1)
        self.assertIsNone(out["counts"]["deviation_rate"])

    def test_outcome_failed_verdict_and_stale_outcome(self):
        # Outcome verdict from BEFORE the deviating row does not
        # judge it; a later outcome_failed does.
        self.journal.log_event(
            "outcome_verified",
            "food:gather via designate_gather: eat_now 0 -> "
            "peak 2 within window (deadline 423380401)",
            tick=50, year=125)
        self._offer(100, BREW_SUGGESTION)
        self._model(100, "designate_gather", "food:gather", True)
        out = self._detect()
        self.assertEqual(out["deviations"][0]["verdict"],
                         "pending")
        self.journal.log_event(
            "outcome_failed",
            "food:gather via designate_gather: eat_now never "
            "rose above 2 in 3600 ticks (peak 2, now 2)",
            tick=200, year=125)
        out = self._detect()
        self.assertEqual(out["deviations"][0]["verdict"],
                         "failed")

    def test_hashed_task_goal_key_bridged_by_expected(self):
        # Live scratch shape: external-decider task rows carry
        # goal_key task:gather:<hash>; verdicts name food:gather;
        # outcome_expected bridges them.
        self._offer(100, BREW_SUGGESTION)
        self._model(100, "task:gather", "task:gather:f40fc3c5",
                    True)
        self.journal.log_event(
            "outcome_expected",
            "food:gather via task:gather (task:gather:f40fc3c5): "
            "expect eat_now > 32 by tick 50504923",
            tick=100, year=125)
        self.journal.log_event(
            "outcome_verified",
            "food:gather via task:gather: eat_now 32 -> peak 35 "
            "within window (deadline 50506694)",
            tick=200, year=125)
        out = self._detect()
        self.assertEqual(out["deviations"][0]["verdict"],
                         "worked")
        self.assertEqual(
            out["deviations"][0]["outcome"]["metric"]["peak"], 35)

    def test_malformed_rows_skipped(self):
        out = deviation.detect(
            [None, {"decider": "llm:x", "tick": 1, "at": "soon"},
             {"decider": 7}],
            [None, {"kind": "suggestion_offered",
                    "detail": "not json", "tick": 1},
             {"kind": "suggestion_offered",
              "detail": '{"suggestion": 3, "job": null}',
              "tick": 1},
             {"kind": "outcome_verified", "detail": "garbage"}])
        self.assertEqual(out["counts"]["deviated"], 0)
        self.assertEqual(
            out["counts"]["unassigned_model_rows"], 1)


class TestReflectionLesson(_JournalCase):
    def test_deviation_worked_lesson_and_summary(self):
        self._offer(200, BREW_SUGGESTION)
        self._model(200, "designate_gather", "food:gather", True,
                    reason="shrubs first, still is busy",
                    kwargs={"box": [1, 2, 3]})
        self.journal.log_event(
            "outcome_verified",
            "food:gather via designate_gather: eat_now 11 -> "
            "peak 13 within window (deadline 423389956)",
            tick=300, year=125)
        out = reflection.reflect(self.dir, force=True)
        lessons = [x for x in out["lessons"]
                   if x["kind"] == "deviation_worked"]
        self.assertEqual(len(lessons), 1)
        lesson = lessons[0]
        self.assertEqual(lesson["count"], 1)
        self.assertEqual(lesson["evidence"]["reason"],
                         "shrubs first, still is busy")
        self.assertEqual(lesson["evidence"]["metric"]["peak"], 13)
        # Old-shape journal record (no fort/abs_tick): capture
        # refuses by name, nothing minted on invented identity.
        self.assertIn("not captured: journal records no fort "
                      "identity", lesson["evidence"]["capture"])
        self.assertFalse((self.dir / "skills.json").exists())
        read = reflection.read_reflection(self.dir)
        self.assertEqual(read["deviations"]["worked"], 1)
        self.assertEqual(read["deviations"]["deviated"], 1)
        # Idempotent re-run: same lesson, same count.
        out2 = reflection.reflect(self.dir, force=True)
        again = [x for x in out2["lessons"]
                 if x["kind"] == "deviation_worked"]
        self.assertEqual(len(again), 1)
        self.assertEqual(again[0]["count"], 1)
        self.assertEqual(again[0]["first_seen_run"],
                         lesson["first_seen_run"])


class _FakeDecider:
    def __init__(self, attempt):
        self.attempt = attempt

    def decide(self, snapshot_text, *, tick=None, dig_site=None,
               buildings=None, jobs=None):
        return self.attempt


class TestPlannerJournalsSuggestion(unittest.TestCase):
    def _state(self):
        return json.loads(FIXTURE.read_text())

    def _attempt(self):
        return ModelAttempt(
            decisions=[Decision(2, "needs", "log", "drink low",
                                "log", {}, "drink:log")],
            decider="llm:qwen4-35b-a3b", fallback_reason=None)

    def test_model_tick_journals_offered_suggestion(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "journal.db")
            planner = Planner(client=object(), journal=journal,
                              model_decider=_FakeDecider(
                                  self._attempt()))
            planner.tick(self._state(), snapshot_text="snap",
                         suggestion_text=BREW_SUGGESTION)
            _, events = reflection._read_journal(Path(tmp))
            offered = [e for e in events
                       if e["kind"] == "suggestion_offered"]
            self.assertEqual(len(offered), 1)
            # Fort identity + absolute tick ride the record
            # (fixture status: Athelunol / region1, year 306,
            # year_tick 21290) so capture can mint evidence.
            self.assertEqual(json.loads(offered[0]["detail"]),
                             {"suggestion": BREW_SUGGESTION,
                              "job": "brew",
                              "fort": "Athelunol",
                              "save_dir": "region1",
                              "abs_tick": 306 * 403200 + 21290})
            journal.close()

    def test_rule_tick_and_no_snapshot_journal_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "journal.db")
            planner = Planner(client=object(), journal=journal)
            from unittest import mock
            with mock.patch(
                    "dfagent_harness.planner.decide",
                    return_value=[Decision(
                        2, "needs", "log", "r", "log", {},
                        "drink:log")]):
                planner.tick(self._state(), snapshot_text="snap",
                             suggestion_text=BREW_SUGGESTION)
            _, events = reflection._read_journal(Path(tmp))
            self.assertEqual(
                [e for e in events
                 if e["kind"] == "suggestion_offered"], [])
            journal.close()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "journal.db")
            planner = Planner(client=object(), journal=journal,
                              model_decider=_FakeDecider(
                                  self._attempt()))
            planner.tick(self._state(), snapshot_text=None,
                         suggestion_text=BREW_SUGGESTION)
            _, events = reflection._read_journal(Path(tmp))
            self.assertEqual(
                [e for e in events
                 if e["kind"] == "suggestion_offered"], [])
            journal.close()


if __name__ == "__main__":
    unittest.main()
