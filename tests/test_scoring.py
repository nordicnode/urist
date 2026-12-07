"""Offline tests for the model benchmarking score (GOAL.md item 15).

The score is computed by the harness from live game state, the run
log, and the store — never self-reported by the model. These tests
use synthetic run logs and a fake Store (no game, no daemon). Live
verification (a real run's score, read against the real game) is
separate — tests/test_scoring_live.py — and is what decides whether
the score reads sensibly.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import scoring  # noqa: E402
from dfagent_harness.scoring import (  # noqa: E402
    Leaderboard, classify_death, classify_model_failure,
    competence_score, composite,
    growth_score, lives_score, milestone_bonus, milestones_from_log,
    needs_score, parse_run_log, repeated_failures, suggestion_job,
    suggestion_matches, survival_score, threats_score, wealth_score,
    action_job)


def _synthetic_log(tmp: Path) -> Path:
    """A one-day run log in the m1_driver format: 7 actions, 1 failed
    brew, 1 model failure, 0 idle ticks, suggestions followed 3/5."""
    recs = [
        {"kind": "run_start", "days": 1.0, "window": 150,
         "model": "deepseek-v4.1-flash", "mock": False},
        {"kind": "diary_citizens", "when": "start", "count": 7},
        {"kind": "start_tick", "start_tick": 101323,
         "end_tick": 102523, "date": "125-04-01"},
        {"kind": "snapshot", "tick_no": 1,
         "text": "Stocks: drink 38, food 32, wood 124, stone 0.",
         "suggestion": "Suggested action: build a still FIRST: "
                       "build_workshop kind=still at 94, 107, 175."},
        {"kind": "action", "tick_no": 1, "name": "build_workshop",
         "ok": True, "params": {"kind": "Still", "pos": [94, 107, 175]},
         "phrase": "build a Still at (94, 107, 175)"},
        {"kind": "action", "tick_no": 1, "name": "queue_job",
         "ok": True, "params": {"building_id": 7, "job": "make_bed",
                                "count": 1},
         "phrase": "queue make_bed x1 at the Carpenters workshop #7"},
        {"kind": "snapshot", "tick_no": 2,
         "text": "Stocks: drink 35, food 32, wood 124, stone 0.",
         "suggestion": "Suggested action: run the brew task "
                       "(POST /v1/tasks/brew)."},
        {"kind": "action", "tick_no": 2, "name": "queue_job",
         "ok": True, "params": {"building_id": 8, "job": "brew",
                                "count": 2},
         "phrase": "queue brew x2 at the Still workshop #8"},
        {"kind": "action", "tick_no": 2, "name": "queue_job",
         "ok": True, "params": {"building_id": 7, "job": "make_barrel",
                                "count": 3},
         "phrase": "queue make_barrel x3 at the Carpenters workshop #7"},
        {"kind": "snapshot", "tick_no": 3,
         "text": "Stocks: drink 35, food 32, wood 124, stone 0.",
         "suggestion": "Suggested action: queue make_barrel at the "
                       "carpenter #7 (queue_job job=make_barrel)."},
        {"kind": "action", "tick_no": 3, "name": "queue_job",
         "ok": True, "params": {"building_id": 7, "job": "make_bed",
                                "count": 2},
         "phrase": "queue make_bed x2 at the Carpenters workshop #7"},
        {"kind": "snapshot", "tick_no": 4,
         "text": "Stocks: drink 35, food 32, wood 124, stone 0.",
         "suggestion": "Suggested action: queue make_barrel at the "
                       "carpenter #7 (queue_job job=make_barrel)."},
        {"kind": "action", "tick_no": 4, "name": "queue_job",
         "ok": True, "params": {"building_id": 7, "job": "make_barrel",
                                "count": 1},
         "phrase": "queue make_barrel x1 at the Carpenters workshop #7"},
        {"kind": "action", "tick_no": 4, "name": "queue_job",
         "ok": False, "params": {"building_id": 8, "job": "brew",
                                 "count": 1},
         "phrase": "queue brew x1 at building #8",
         "reason": "material shortage"},
        {"kind": "model_failure", "tick_no": 5,
         "error": "IncompleteRead(0 bytes read)", "consecutive": 1},
        {"kind": "snapshot", "tick_no": 6,
         "text": "Stocks: drink 34, food 32, wood 124, stone 0.",
         "suggestion": "Suggested action: queue make_barrel at the "
                       "carpenter #7 (queue_job job=make_barrel)."},
        {"kind": "diary_citizens", "when": "end", "count": 7},
        {"kind": "wealth", "when": "start", "fortress_value": 5418,
         "created_value": 5, "item_count": 183},
        {"kind": "wealth", "when": "end", "fortress_value": 5410,
         "created_value": 5, "item_count": 183},
        {"kind": "run_end", "reason": "day complete", "tick": 102647,
         "end_tick": 102523, "actions_taken": 7, "idle_ticks": 0},
    ]
    p = tmp / "m1-test.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    return p


class FakeStore:
    """Minimal Store stand-in: deaths + unit history."""

    def __init__(self, deaths=None, history=None):
        self._deaths = deaths or []
        self._history = history or {}

    def deaths(self):
        return list(self._deaths)

    def unit_ids(self):
        return list(self._history.keys())

    def unit_history(self, unit_id):
        return list(self._history.get(unit_id, []))


class TestDimensions(unittest.TestCase):
    def test_survival_full_day(self):
        self.assertEqual(survival_score(1.0, 1.0), 100.0)

    def test_survival_early_death(self):
        self.assertEqual(survival_score(0.5, 1.0), 50.0)

    def test_survival_zero_planned(self):
        self.assertEqual(survival_score(1.0, 0.0), 100.0)

    def test_lives_no_deaths(self):
        self.assertEqual(lives_score([]), 100.0)

    def test_lives_preventable_heaviest(self):
        deaths = [{"kind": "preventable"}, {"kind": "combat"},
                  {"kind": "mood"}, {"kind": "other"}]
        self.assertEqual(lives_score(deaths), 100 - 40 - 20 - 15 - 10)

    def test_lives_floors_at_zero(self):
        deaths = [{"kind": "preventable"}] * 3
        self.assertEqual(lives_score(deaths), 0.0)

    def test_classify_death(self):
        self.assertEqual(classify_death("died of thirst"), "preventable")
        self.assertEqual(classify_death("starved to death"),
                         "preventable")
        self.assertEqual(classify_death("slain by a goblin"), "combat")
        self.assertEqual(classify_death("died of its wounds"), "combat")
        self.assertEqual(classify_death("went insane"), "mood")
        self.assertEqual(classify_death("fell from a height"), "other")
        # Environmental deaths are not hostile kills.
        self.assertEqual(classify_death("drowned"), "other")
        self.assertEqual(classify_death("died in magma"), "other")
        # Mixed cause: insanity wins over thirst/hunger (audit #1+#10
        # — an insane dwarf will not drink however much is in stock).
        # The first two are verbatim store.diagnose_death strings.
        self.assertEqual(classify_death(
            "died of thirst while insane (melancholy; thirst 73909, "
            "drinks at 20,000 — would not drink; not a supply "
            "failure; lay a slab)"), "mood")
        self.assertEqual(classify_death(
            "died of hunger while insane (raving; hunger 54214, "
            "eats at 40,000 — would not eat; not a supply failure; "
            "lay a slab)"), "mood")
        self.assertEqual(classify_death("died of thirst while insane"),
                         "mood")
        self.assertEqual(classify_death("starved to death while "
                                        "berserk"), "mood")
        # Combat still wins over mood: a hostile kill is combat.
        self.assertEqual(classify_death("slain by a goblin while "
                                        "berserk"), "combat")

    def test_wealth_neutral_without_readings(self):
        self.assertEqual(wealth_score(None, 5410), 50.0)
        self.assertEqual(wealth_score(5418, None), 50.0)

    def test_wealth_no_change_is_fifty(self):
        self.assertEqual(wealth_score(5418, 5418), 50.0)

    def test_wealth_growth(self):
        self.assertEqual(wealth_score(5000, 7500), 100.0)
        self.assertAlmostEqual(wealth_score(5418, 5410), 49.85, places=1)

    def test_wealth_collapse_is_zero(self):
        self.assertEqual(wealth_score(5000, 1000), 0.0)

    def test_needs_clean(self):
        self.assertEqual(needs_score(False, 0.0), 100.0)

    def test_needs_zero_stock(self):
        self.assertEqual(needs_score(True, 0.0), 50.0)

    def test_needs_dangerous_time(self):
        self.assertEqual(needs_score(False, 0.5), 75.0)
        self.assertEqual(needs_score(True, 1.0), 0.0)

    def test_growth_base(self):
        self.assertEqual(growth_score(7, 7, 0, 0), 50.0)

    def test_growth_workshop_and_bed(self):
        self.assertEqual(growth_score(7, 7, 1, 0), 60.0)
        self.assertEqual(growth_score(7, 8, 1, 1), 70.0)

    def test_growth_caps(self):
        # 50 base + 20 workshops + 15 beds = 85 without a population
        # gain; a population gain of 3 or more takes it to 100.
        self.assertEqual(growth_score(7, 7, 10, 10), 85.0)
        self.assertEqual(growth_score(7, 10, 10, 10), 100.0)

    def test_competence_clean(self):
        self.assertEqual(
            competence_score(0, 0, 0, 0, 0, 0), 100.0)

    def test_competence_penalties(self):
        # 1 failed action, 1 model failure, 3/5 suggestions followed.
        self.assertEqual(
            competence_score(0, 1, 0, 1, 3, 5), 88.0)

    def test_competence_idle_and_repeats(self):
        self.assertEqual(
            competence_score(2, 0, 1, 0, 0, 0), 100 - 20 - 10)

    def test_competence_no_suggestions_no_penalty(self):
        self.assertEqual(
            competence_score(0, 0, 0, 0, 0, 0), 100.0)

    def test_threats(self):
        self.assertEqual(threats_score(0), 100.0)
        self.assertEqual(threats_score(2), 60.0)
        self.assertEqual(threats_score(10), 0.0)

    def test_milestone_bonus(self):
        self.assertEqual(milestone_bonus(set()), 0.0)
        self.assertEqual(milestone_bonus({"first brew"}), 2.0)
        self.assertEqual(
            milestone_bonus({"a", "b", "c", "d", "e", "f"}), 10.0)

    def test_composite_weights(self):
        dims = {"survival": 100.0, "lives": 100.0, "wealth": 50.0,
                "needs": 100.0, "growth": 60.0, "competence": 88.0,
                "threats": 100.0}
        self.assertAlmostEqual(composite(dims, set()), 91.8, places=1)
        self.assertAlmostEqual(
            composite(dims, {"first brew"}), 93.8, places=1)


class TestSuggestionMatching(unittest.TestCase):
    def test_suggestion_job(self):
        self.assertEqual(
            suggestion_job("Suggested action: build a still FIRST: "
                           "build_workshop kind=still at 94, 107."),
            "build_still")
        self.assertEqual(
            suggestion_job("Suggested action: run the brew task "
                           "(POST /v1/tasks/brew)."),
            "brew")
        self.assertEqual(
            suggestion_job("Suggested action: queue make_barrel at "
                           "the carpenter #7."),
            "make_barrel")
        self.assertIsNone(suggestion_job("Suggested action: watch it."))

    def test_action_job(self):
        self.assertEqual(
            action_job({"name": "build_workshop",
                        "params": {"kind": "Still"}}),
            "build_still")
        self.assertEqual(
            action_job({"name": "queue_job",
                        "params": {"job": "make_barrel"}}),
            "make_barrel")
        self.assertEqual(
            action_job({"name": "run_task",
                        "params": {"name": "brew"}}),
            "brew")
        self.assertIsNone(action_job({"name": "query", "params": {}}))

    def test_suggestion_matches(self):
        snaps = [
            {"tick_no": 1, "suggestion": "build a still FIRST: "
             "build_workshop kind=still"},
            {"tick_no": 2, "suggestion": "run the brew task"},
            {"tick_no": 3, "suggestion": "queue make_barrel"},
            {"tick_no": 4, "suggestion": "queue make_barrel"},
            {"tick_no": 5, "suggestion": "watch it"},
        ]
        actions = [
            {"tick_no": 1, "name": "build_workshop",
             "params": {"kind": "Still"}},
            {"tick_no": 2, "name": "queue_job",
             "params": {"job": "brew"}},
            {"tick_no": 3, "name": "queue_job",
             "params": {"job": "make_bed"}},
            {"tick_no": 4, "name": "queue_job",
             "params": {"job": "make_barrel"}},
        ]
        # Tick 5 has no extractable job: skipped, not penalised.
        self.assertEqual(suggestion_matches(snaps, actions), (3, 4))

    def test_suggestion_matches_excludes_final_snapshot(self):
        # The run's final snapshot (the driver ends the run on it
        # before calling the model) is never acted on, so it must
        # not count as an ignored suggestion.
        snaps = [
            {"tick_no": 1, "suggestion": "queue make_barrel"},
            {"tick_no": 2, "suggestion": "queue make_barrel"},
        ]
        actions = [{"tick_no": 1, "name": "queue_job",
                    "params": {"job": "make_barrel"}}]
        self.assertEqual(suggestion_matches(snaps, actions), (1, 2))
        self.assertEqual(
            suggestion_matches(snaps, actions, exclude_tick_no=2),
            (1, 1))


class TestRepeatedFailures(unittest.TestCase):
    def test_single_failure_not_repeated(self):
        actions = [{"name": "queue_job", "ok": False,
                    "params": {"job": "brew"}}]
        self.assertEqual(repeated_failures(actions), 0)

    def test_same_action_failing_twice(self):
        actions = [{"name": "queue_job", "ok": False,
                    "params": {"job": "brew"}},
                   {"name": "queue_job", "ok": False,
                    "params": {"job": "brew"}},
                   {"name": "queue_job", "ok": False,
                    "params": {"job": "make_bed"}}]
        self.assertEqual(repeated_failures(actions), 1)


class TestParseRunLog(unittest.TestCase):
    def test_parse_synthetic_log(self):
        with tempfile.TemporaryDirectory() as d:
            p = _synthetic_log(Path(d))
            run = parse_run_log(p)
            self.assertEqual(run["model"], "deepseek-v4.1-flash")
            self.assertEqual(run["days_planned"], 1.0)
            self.assertEqual(run["start_tick"], 101323)
            self.assertEqual(run["end_tick"], 102523)
            self.assertEqual(len(run["actions"]), 7)
            self.assertEqual(run["model_failures"], 1)
            self.assertEqual(run["idle_ticks"], 0)
            self.assertEqual(run["citizens_start"], 7)
            self.assertEqual(run["citizens_end"], 7)
            self.assertEqual(run["wealth_start"], 5418)
            self.assertEqual(run["wealth_end"], 5410)
            self.assertEqual(run["run_end"]["reason"], "day complete")

    def test_milestones_none_achieved(self):
        # Drink fell (38 -> 34), beds stayed at 0: no milestone.
        with tempfile.TemporaryDirectory() as d:
            run = parse_run_log(_synthetic_log(Path(d)))
            self.assertEqual(milestones_from_log(run), set())

    def test_milestones_brew_on_drink_rise(self):
        with tempfile.TemporaryDirectory() as d:
            p = _synthetic_log(Path(d))
            recs = [json.loads(x) for x in p.read_text().splitlines()]
            # Last snapshot: drink rose to 43 (a brew completed).
            for r in reversed(recs):
                if r.get("kind") == "snapshot":
                    r["text"] = ("Stocks: drink 43, food 32, wood 124, "
                                 "stone 0.")
                    break
            p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
            run = parse_run_log(p)
            self.assertEqual(milestones_from_log(run), {"first brew"})


class TestObservedTickScoring(unittest.TestCase):
    """A model-failure run_end must score played time, not the
    planned end_tick. Before this, a 100-day year run scored as
    336 days / survival 100 / composite 83 because the failure
    run_end carried no tick."""

    def _write(self, tmp: Path, recs: list[dict]) -> Path:
        p = tmp / "m1-observed.jsonl"
        p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
        return p

    def _base(self) -> list[dict]:
        return [
            {"kind": "run_start", "days": 336.0, "window": 150,
             "model": "deepseek-v4-flash-0731", "mock": False},
            {"kind": "start_tick", "start_tick": 101323,
             "end_tick": 504523, "date": "125-04-01"},
            {"kind": "snapshot", "tick_no": 122,
             "text": "Stocks: drink 235, food 111.",
             "suggestion": ""},
            {"kind": "clock_advance", "tick_no": 122,
             "tick_before": 220000, "tick_after": 221372,
             "advanced": 1372},
        ]

    def test_tickless_failure_scores_last_observed_tick(self):
        recs = self._base() + [
            {"kind": "run_end", "reason": "model failed 5 ticks in a row"}]
        with tempfile.TemporaryDirectory() as d:
            p = self._write(Path(d), recs)
            run = parse_run_log(p)
            self.assertEqual(run["last_observed_tick"], 221372)
            self.assertEqual(run["run_end"]["tick"], 221372)
            self.assertEqual(run["final_snapshot_tick_no"], 122)
            score = scoring.compute_score(p)
            self.assertAlmostEqual(score.evidence["days_lasted"], 100.04)
            self.assertAlmostEqual(score.dimensions["survival"], 29.77,
                                   places=2)

    def test_active_segment_uses_observation_not_prior_run_end(self):
        recs = self._base() + [
            {"kind": "run_end", "reason": "model failed 5 ticks in a row",
             "tick": 175910},
            {"kind": "clock_advance", "tick_no": 122,
             "tick_before": 176000, "tick_after": 221372,
             "advanced": 45372},
        ]
        with tempfile.TemporaryDirectory() as d:
            p = self._write(Path(d), recs)
            run = parse_run_log(p)
            self.assertTrue(run["observed_after_end"])
            self.assertEqual(run["run_end"]["tick"], 221372)
            score = scoring.compute_score(p)
            self.assertAlmostEqual(score.evidence["days_lasted"], 100.04)

    def test_completed_run_still_uses_its_end_tick(self):
        recs = [
            {"kind": "run_start", "days": 1.0, "model": "m",
             "mock": False},
            {"kind": "start_tick", "start_tick": 101323,
             "end_tick": 102523, "date": "125-04-01"},
            {"kind": "snapshot", "tick_no": 1,
             "text": "Stocks: drink 38, food 32.", "suggestion": ""},
            {"kind": "clock_advance", "tick_no": 1,
             "tick_before": 101323, "tick_after": 102523},
            {"kind": "run_end", "reason": "day complete",
             "tick": 102523, "end_tick": 102523},
        ]
        with tempfile.TemporaryDirectory() as d:
            p = self._write(Path(d), recs)
            score = scoring.compute_score(p)
            self.assertEqual(score.evidence["days_lasted"], 1.0)
            self.assertEqual(score.dimensions["survival"], 100.0)


class TestSegmentIdentity(unittest.TestCase):
    """The scorer must not read an earlier segment's end or model as
    the current verdict. A run_resume after the last run_end starts a
    current segment; its calls identify the model, and the old
    run_end is history."""

    def _write(self, tmp: Path, recs: list[dict]) -> Path:
        p = tmp / "m1-segments.jsonl"
        p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
        return p

    def _recs(self, *, with_latest_call: bool = True,
              finished: bool = False,
              latest_population: int | None = 11) -> list[dict]:
        latest_snapshot = "Stocks: drink 60, food 40."
        if latest_population is not None:
            latest_snapshot += (
                f" Population: {latest_population} citizens.")
        recs = [
            {"kind": "run_start", "days": 336.0, "window": 150,
             "model": "deepseek-v4.1-flash-1017", "mock": False},
            {"kind": "start_tick", "start_tick": 101323,
             "end_tick": 504523, "date": "125-04-01"},
            {"kind": "diary_citizens", "when": "start", "count": 7},
            {"kind": "snapshot", "tick_no": 1,
             "text": "Stocks: drink 38, food 32. Population: 7 citizens.",
             "suggestion": ""},
            {"kind": "model_call", "tick_no": 1,
             "model": "deepseek-v4.1-flash-1017"},
            {"kind": "idle_tick", "tick_no": 1},
            {"kind": "idle_tick", "tick_no": 1},
            {"kind": "diary_citizens", "when": "end", "count": 9},
            {"kind": "wealth", "when": "start", "fortress_value": 5418},
            {"kind": "wealth", "when": "end", "fortress_value": 9999},
            {"kind": "clock_advance", "tick_no": 1,
             "tick_before": 101323, "tick_after": 200000},
            {"kind": "run_end", "reason": "model failed 5 ticks in a row",
             "tick": 200000, "tick_no": 1, "idle_ticks": 2},
            {"kind": "run_resume", "resumed_from": "m1-segments.jsonl",
             "prev_last_tick": 200000, "resume_tick": 200000,
             "tick_gap": 0, "days_planned": 336.0,
             "start_tick": 101323, "end_tick": 504523,
             "model": "deepseek-v4.1-flash-1017"},
            {"kind": "snapshot", "tick_no": 2,
             "text": latest_snapshot,
             "suggestion": ""},
            {"kind": "idle_tick", "tick_no": 2},
        ]
        if with_latest_call:
            recs.append({"kind": "model_call", "tick_no": 2,
                         "model": "deepseek-v4-flash-0731"})
        recs.append({"kind": "clock_advance", "tick_no": 2,
                     "tick_before": 200000, "tick_after": 221372})
        if finished:
            recs += [
                {"kind": "diary_citizens", "when": "end", "count": 11},
                {"kind": "wealth", "when": "end",
                 "fortress_value": 10000},
                {"kind": "run_end", "reason": "max_ticks reached",
                 "tick": 221372, "tick_no": 2, "idle_ticks": 3},
            ]
        return recs

    def test_active_segment_uses_latest_call_model_and_in_progress(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(Path(d), self._recs())
            run = parse_run_log(p)
            self.assertTrue(run["in_progress"])
            self.assertEqual(run["segment_model"],
                             "deepseek-v4-flash-0731")
            self.assertEqual(len(run["run_end_history"]), 1)
            # The old row is history as written; the current run_end's
            # tick is filled from the active segment's observation.
            self.assertEqual(run["run_end_history"][0]["tick"], 200000)
            self.assertEqual(run["run_end"]["tick"], 221372)
            # Current-segment observations, not the prior end records
            # (2 idle ticks, 9 citizens, wealth 9999).
            self.assertEqual(run["idle_ticks"], 1)
            self.assertEqual(run["idle_ticks_observed"], 3)
            self.assertNotIn("idle_ticks_total_observed", run)
            self.assertEqual(
                run["idle_ticks_basis"],
                "current segment idle_tick/noop_tick records")
            self.assertEqual(run["citizens_end"], 11)
            self.assertEqual(
                run["citizens_end_source"],
                "latest snapshot population in current segment")
            self.assertIsNone(run["wealth_end"])
            self.assertIn("no end-of-segment",
                          run["wealth_end_source"])
            score = scoring.compute_score(p)
            self.assertEqual(score.model, "deepseek-v4-flash-0731")
            self.assertEqual(score.evidence["end_reason"], "in progress")
            self.assertTrue(score.evidence["in_progress"])
            self.assertEqual(
                score.evidence["previous_run_ends"][0]["reason"],
                "model failed 5 ticks in a row")
            self.assertAlmostEqual(score.evidence["days_lasted"], 100.04)
            self.assertEqual(score.evidence["idle_ticks"], 1)
            self.assertNotIn("idle_ticks_total_observed",
                             score.evidence)
            self.assertEqual(score.dimensions["competence"], 90.0)
            self.assertEqual(score.evidence["pop_start"], 7)
            self.assertEqual(score.evidence["pop_end"], 11)
            self.assertEqual(
                score.evidence["citizens_end_source"],
                "latest snapshot population in current segment")
            self.assertIsNone(score.evidence["wealth_end"])
            self.assertFalse(score.evidence["wealth_known"])
            self.assertIn("no end-of-segment",
                          score.evidence["wealth_end_source"])
            summary = scoring.run_summary(p)
            self.assertEqual(summary["model"], "deepseek-v4-flash-0731")
            self.assertEqual(summary["end_reason"], "in progress")
            self.assertEqual(summary["decisions"]["idle_ticks"], 1)
            self.assertEqual(summary["dwarves"]["end"], 11)
            self.assertIsNone(summary["wealth"]["end"])

    def test_active_segment_without_call_falls_back_to_run_start(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(Path(d), self._recs(with_latest_call=False))
            score = scoring.compute_score(p)
            self.assertEqual(score.model, "deepseek-v4.1-flash-1017")
            self.assertEqual(score.evidence["end_reason"], "in progress")

    def test_active_segment_without_current_citizens_does_not_inherit(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(Path(d), self._recs(latest_population=None))
            run = parse_run_log(p)
            self.assertIsNone(run["citizens_end"])
            self.assertEqual(
                run["citizens_end_source"],
                "no citizen observation in current segment")
            score = scoring.compute_score(p)
            self.assertEqual(score.evidence["pop_end"], 7)
            self.assertEqual(
                score.evidence["citizens_end_source"],
                "no citizen observation in current segment")

    def test_finished_multisegment_keeps_last_end_and_history(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(Path(d), self._recs(finished=True))
            run = parse_run_log(p)
            self.assertFalse(run["in_progress"])
            self.assertEqual(len(run["run_end_history"]), 1)
            score = scoring.compute_score(p)
            self.assertEqual(score.model, "deepseek-v4-flash-0731")
            self.assertEqual(score.evidence["end_reason"],
                             "max_ticks reached")
            self.assertNotIn("in_progress", score.evidence)
            # A finished multi-segment run uses the final segment's
            # end values, not the previous segment's 9 citizens /
            # wealth 9999.
            self.assertEqual(run["citizens_end"], 11)
            self.assertEqual(run["wealth_end"], 10000)
            self.assertEqual(run["idle_ticks"], 3)
            self.assertEqual(score.evidence["pop_end"], 11)
            self.assertEqual(score.evidence["wealth_end"], 10000)
            self.assertEqual(score.evidence["idle_ticks"], 3)
            self.assertNotIn("idle_ticks_basis", score.evidence)
            self.assertNotIn("citizens_end_source", score.evidence)

    def test_finished_run_attaches_end_records_after_run_end(self):
        """The driver logs run_end before the end wealth and diary
        records. Those records belong to the segment that just ended,
        not to a new one."""
        recs = [
            {"kind": "run_start", "days": 1.0, "window": 150,
             "model": "deepseek-v4.1-flash", "mock": False},
            {"kind": "diary_citizens", "when": "start", "count": 7},
            {"kind": "start_tick", "start_tick": 101323,
             "end_tick": 102523, "date": "125-04-01"},
            {"kind": "snapshot", "tick_no": 1,
             "text": "Stocks: drink 38, food 32. Population: 7 citizens.",
             "suggestion": ""},
            {"kind": "clock_advance", "tick_no": 1,
             "tick_before": 101323, "tick_after": 102523},
            {"kind": "run_end", "reason": "day complete",
             "tick": 102523, "end_tick": 102523, "idle_ticks": 0},
            {"kind": "wealth", "when": "end", "fortress_value": 6000},
            {"kind": "diary_citizens", "when": "end", "count": 10},
        ]
        with tempfile.TemporaryDirectory() as d:
            p = self._write(Path(d), recs)
            run = parse_run_log(p)
            self.assertFalse(run["in_progress"])
            self.assertEqual(run["citizens_end"], 10)
            self.assertEqual(run["wealth_end"], 6000)
            score = scoring.compute_score(p)
            self.assertEqual(score.evidence["pop_start"], 7)
            self.assertEqual(score.evidence["pop_end"], 10)
            self.assertEqual(score.evidence["wealth_end"], 6000)
            self.assertIn("first migrant wave", score.milestones)
            summary = scoring.run_summary(p)
            self.assertEqual(summary["dwarves"]["end"], 10)
            self.assertEqual(summary["wealth"]["end"], 6000)

    def test_real_fixture_keeps_end_records_after_run_end(self):
        p = (Path(__file__).resolve().parent / "fixtures" /
             "m1-qwen-day1-20261128-172301.jsonl")
        run = parse_run_log(p)
        self.assertEqual(run["citizens_end"], 7)
        self.assertEqual(run["wealth_end"], 5422)

    def test_single_segment_run_is_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            score = scoring.compute_score(_synthetic_log(Path(d)))
            self.assertEqual(score.model, "deepseek-v4.1-flash")
            self.assertEqual(score.evidence["end_reason"], "day complete")
            self.assertEqual(score.evidence["idle_ticks"], 0)
            self.assertEqual(score.evidence["pop_start"], 7)
            self.assertEqual(score.evidence["pop_end"], 7)
            self.assertEqual(score.evidence["wealth_end"], 5410)
            self.assertNotIn("in_progress", score.evidence)
            self.assertNotIn("previous_run_ends", score.evidence)
            self.assertNotIn("idle_ticks_basis", score.evidence)
            self.assertNotIn("citizens_end_source", score.evidence)
            self.assertNotIn("wealth_end_source", score.evidence)


class TestYearMilestoneFold(unittest.TestCase):
    """R2-6 year-tier fold (wired 2026-11-29): the four detectable
    year milestones count in milestones_from_log at +2 each
    (total milestone bonus capped at +10 by milestone_bonus)."""

    def test_migrant_wave_from_citizen_counts(self):
        run = {"actions": [], "snapshots": [],
               "citizens_start": 7, "citizens_end": 10}
        self.assertEqual(milestones_from_log(run),
                         {"first migrant wave"})

    def test_single_arrival_is_not_a_wave(self):
        run = {"actions": [], "snapshots": [],
               "citizens_start": 7, "citizens_end": 8}
        self.assertEqual(milestones_from_log(run), set())

    def test_winter_survived_from_log(self):
        run = {"actions": [], "snapshots": [],
               "date": "125-04-01", "start_tick": 0,
               "run_end": {"tick": 403200, "reason": "day complete"},
               "citizens_end": 7}
        self.assertEqual(milestones_from_log(run),
                         {"first winter survived"})

    def test_short_run_survives_no_winter(self):
        run = {"actions": [], "snapshots": [],
               "date": "125-04-01", "start_tick": 0,
               "run_end": {"tick": 1200, "reason": "day complete"},
               "citizens_end": 7}
        self.assertEqual(milestones_from_log(run), set())

    def test_mood_resolved_from_snapshots(self):
        line = ("  Urist McDwarf (Miner, 42y, F) Idle @ (94, 107, 175)"
                " | stress 0/6 (lvl 0) | hunger 100 thirst 100 sleep 0"
                " | mood {mood} | wounds 0 | needs: none")
        run = {"actions": [], "snapshots": [
            {"tick_no": 1,
             "text": "Stocks: drink 38, food 32.\n"
                     + line.format(mood="Fey")},
            {"tick_no": 2,
             "text": "Stocks: drink 38, food 32.\n"
                     + line.format(mood="none")},
        ]}
        self.assertEqual(milestones_from_log(run),
                         {"first mood resolved"})

    def test_mood_vanished_is_not_resolved(self):
        line = ("  Urist McDwarf (Miner, 42y, F) Idle @ (94, 107, 175)"
                " | stress 0/6 (lvl 0) | hunger 100 thirst 100 sleep 0"
                " | mood {mood} | wounds 0 | needs: none")
        run = {"actions": [], "snapshots": [
            {"tick_no": 1,
             "text": "Stocks: drink 38, food 32.\n"
                     + line.format(mood="Fey")},
        ]}
        self.assertEqual(milestones_from_log(run), set())

    def test_siege_needs_events_journal(self):
        # No journal: a siege is not detectable from the log alone.
        run = {"actions": [], "snapshots": []}
        self.assertEqual(milestones_from_log(run), set())
        # With an invasion event inside the run window: detected.
        with tempfile.TemporaryDirectory() as d:
            events = Path(d) / "events.jsonl"
            events.write_text(json.dumps(
                {"type": "invasion", "tick": 200000}) + "\n")
            run = {"actions": [], "snapshots": [], "start_tick": 0,
                   "run_end": {"tick": 403200}}
            self.assertEqual(
                milestones_from_log(run, events_path=events),
                {"first siege/ambush"})


class TestComputeScore(unittest.TestCase):
    def test_synthetic_run(self):
        with tempfile.TemporaryDirectory() as d:
            p = _synthetic_log(Path(d))
            store = FakeStore()
            score = scoring.compute_score(p, store=store)
            self.assertEqual(score.model, "deepseek-v4.1-flash")
            self.assertEqual(score.dimensions["survival"], 100.0)
            self.assertEqual(score.dimensions["lives"], 100.0)
            self.assertAlmostEqual(score.dimensions["wealth"], 49.85,
                                   places=1)
            # Needs is 75, not 100: the empty FakeStore has no
            # unit_history coverage, so the dangerous-counters half
            # is unmeasured (neutral 0.5 assumed) while the
            # zero-stock half is measured clean from the log
            # (GLM P4: the old 100 was structural, not measured).
            self.assertEqual(score.dimensions["needs"], 75.0)
            self.assertEqual(score.dimensions["growth"], 60.0)
            # 1 failed action, 1 model failure, 3/4 suggestions
            # followed (the tick-6 snapshot is the run's final one:
            # the driver ends the run on it before the model acts,
            # so it is excluded from suggestion matching).
            self.assertEqual(score.dimensions["competence"], 88.75)
            self.assertEqual(score.dimensions["threats"], 100.0)
            self.assertEqual(score.milestones, set())
            self.assertAlmostEqual(score.composite, 89.36, places=2)
            self.assertEqual(score.evidence["wealth_start"], 5418)
            self.assertEqual(score.evidence["wealth_end"], 5410)
            self.assertEqual(score.evidence["drink_start"], 38)
            self.assertEqual(score.evidence["drink_end"], 34)
            self.assertEqual(score.evidence["suggestions_matched"], 3)
            self.assertEqual(score.evidence["suggestions_total"], 4)
            # The empty store did not observe the run: deaths come
            # from the log's population trace (7 -> 7, no deaths).
            self.assertEqual(score.evidence["deaths_source"], "log")
            self.assertEqual(score.evidence["store_supplied"], True)
            self.assertEqual(score.evidence["store_covered"], False)
            self.assertIsNone(
                score.evidence["dangerous_fraction"])
            self.assertEqual(
                score.evidence["dangerous_fraction_assumed"], 0.5)

    def test_score_with_death(self):
        with tempfile.TemporaryDirectory() as d:
            p = _synthetic_log(Path(d))
            store = FakeStore(deaths=[{
                "unit_id": 5407, "tick": 102000,
                "cause": "died of thirst", "history_ref": ""}])
            score = scoring.compute_score(p, store=store)
            self.assertEqual(score.dimensions["lives"], 60.0)
            self.assertEqual(score.dimensions["threats"], 100.0)
            self.assertEqual(score.evidence["deaths"][0]["kind"],
                             "preventable")

    def test_score_without_store(self):
        # GLM P4: with no store, lives must come from the log's
        # population trace (7 -> 7 here, so 100 — measured, not
        # structural), and needs must NOT claim 100: the
        # zero-stock half is measured clean from the log, but the
        # dangerous-counters half is unmeasured (neutral 0.5),
        # so needs is 75 and the evidence says why.
        with tempfile.TemporaryDirectory() as d:
            p = _synthetic_log(Path(d))
            score = scoring.compute_score(p, store=None)
            self.assertEqual(score.dimensions["lives"], 100.0)
            self.assertEqual(score.dimensions["needs"], 75.0)
            self.assertEqual(score.evidence["deaths_source"], "log")
            self.assertEqual(score.evidence["store_supplied"], False)
            self.assertIsNone(
                score.evidence["dangerous_fraction"])
            self.assertEqual(
                score.evidence["dangerous_fraction_assumed"], 0.5)
            self.assertIn("population trace",
                          score.evidence["deaths_basis"])


def _log_with_pops(tmp: Path, pops: list[int],
                    date: str = "125-04-01",
                    start_tick: int = 101323,
                    end_tick: int = 102523,
                    run_end_tick: int | None = None) -> Path:
    """A minimal one-day log whose snapshots carry the given
    citizen counts in order (plus diary start/end counts)."""
    recs: list[dict] = [
        {"kind": "run_start", "days": 1.0, "window": 150,
         "model": "deepseek-v4.1-flash", "mock": False},
        {"kind": "diary_citizens", "when": "start",
         "count": pops[0]},
        {"kind": "start_tick", "start_tick": start_tick,
         "end_tick": end_tick, "date": date},
    ]
    for i, pop in enumerate(pops, start=1):
        recs.append({
            "kind": "snapshot", "tick_no": i,
            "text": (f"Population: {pop} citizens.\n"
                     "Stocks: drink 38, food 32, wood 124."),
            "suggestion": ""})
    recs.append({"kind": "diary_citizens", "when": "end",
                 "count": pops[-1]})
    recs.append({"kind": "run_end", "reason": "day complete",
                 "tick": (run_end_tick if run_end_tick is not None
                          else end_tick + 124),
                 "end_tick": end_tick,
                 "actions_taken": 0, "idle_ticks": 0})
    p = tmp / "m1-pops.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    return p


def _boundary_log(tmp: Path) -> Path:
    """A one-day run crossing the year boundary: starts at
    year_tick 402900 (125-12-28), ends at unwrapped 404100;
    the run_end tick wraps to 300 (year 126)."""
    return _log_with_pops(tmp, [7, 7, 7], date="125-12-28",
                          start_tick=402900, end_tick=404100,
                          run_end_tick=300)


class TestTickConversion(unittest.TestCase):
    def test_run_local_tick(self):
        # Absolute -> year-local; bare year_ticks pass through.
        self.assertEqual(scoring.run_local_tick(125 * 403200
                                                + 102000), 102000)
        self.assertEqual(scoring.run_local_tick(102000), 102000)
        self.assertEqual(scoring.run_local_tick(403200), 0)
        with self.assertRaises(TypeError):
            scoring.run_local_tick("102000")
        with self.assertRaises(TypeError):
            scoring.run_local_tick(True)

    def test_run_year_from_date(self):
        self.assertEqual(scoring.run_year_from_date("125-04-01"),
                         125)
        self.assertIsNone(scoring.run_year_from_date("yesterday"))
        self.assertIsNone(scoring.run_year_from_date(""))
        self.assertIsNone(scoring.run_year_from_date(None))
        self.assertIsNone(scoring.run_year_from_date(125))
        self.assertIsNone(scoring.run_year_from_date("0-04-01"))

    def test_store_tick_in_window_absolute_path(self):
        # The GLM P4 regression, at unit level: an ABSOLUTE store
        # tick lands in the year-local window when the run year
        # is known.
        self.assertTrue(scoring.store_tick_in_window(
            125 * 403200 + 102000, 101323, 102523, 125))
        self.assertFalse(scoring.store_tick_in_window(
            125 * 403200 + 101000, 101323, 102523, 125))
        self.assertFalse(scoring.store_tick_in_window(
            125 * 403200 + 103000, 101323, 102523, 125))
        # Same year_tick, PREVIOUS year: must NOT match (the
        # naive modulo comparison would count it).
        self.assertFalse(scoring.store_tick_in_window(
            124 * 403200 + 102000, 101323, 102523, 125))
        # Legacy bare year_tick: read as the run year's tick.
        self.assertTrue(scoring.store_tick_in_window(
            102000, 101323, 102523, 125))
        self.assertFalse(scoring.store_tick_in_window(
            101000, 101323, 102523, 125))
        # Non-int ticks never match, never raise.
        self.assertFalse(scoring.store_tick_in_window(
            "102000", 101323, 102523, 125))
        self.assertFalse(scoring.store_tick_in_window(
            None, 101323, 102523, 125))

    def test_store_tick_in_window_modulo_fallback(self):
        # No parseable date: the year-local fallback still
        # counts an absolute tick in-window.
        self.assertTrue(scoring.store_tick_in_window(
            125 * 403200 + 102000, 101323, 102523, None))
        self.assertFalse(scoring.store_tick_in_window(
            125 * 403200 + 101000, 101323, 102523, None))

    def test_year_boundary_run(self):
        # A run crossing New Year: the store death just past the
        # boundary (year 126, year_tick 300) counts; the death
        # just before the window does not; and days_lasted uses
        # the unwrapped end tick (0.5 days, not 0).
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _boundary_log(tmp)
            death_tick = 126 * 403200 + 300
            store = FakeStore(deaths=[{
                "unit_id": 5407, "tick": death_tick,
                "cause": "died of thirst", "history_ref": ""}])
            score = scoring.compute_score(log, store=store)
            self.assertEqual(len(score.evidence["deaths"]), 1)
            self.assertEqual(score.dimensions["lives"], 60.0)
            self.assertEqual(score.evidence["days_lasted"], 0.5)
            self.assertEqual(score.dimensions["survival"], 50.0)
            # Same log, death just before the window: not counted.
            before = FakeStore(deaths=[{
                "unit_id": 5407, "tick": 125 * 403200 + 402800,
                "cause": "died of thirst", "history_ref": ""}])
            score2 = scoring.compute_score(log, store=before)
            self.assertEqual(score2.evidence["deaths"], [])
            self.assertEqual(score2.dimensions["lives"], 100.0)

    def test_absolute_death_counts_in_normal_run(self):
        # The headline regression: a death recorded at an
        # ABSOLUTE store tick in an ordinary 1-day run must land
        # in the window (the old code compared it raw against
        # the year-local window and never saw it).
        with tempfile.TemporaryDirectory() as d:
            p = _synthetic_log(Path(d))
            store = FakeStore(deaths=[{
                "unit_id": 5407, "tick": 125 * 403200 + 102000,
                "cause": "died of thirst", "history_ref": ""}])
            score = scoring.compute_score(p, store=store)
            self.assertEqual(len(score.evidence["deaths"]), 1)
            self.assertEqual(score.dimensions["lives"], 60.0)
            self.assertEqual(score.evidence["deaths_source"],
                             "store")


class TestLogDeathFallback(unittest.TestCase):
    def test_population_drop_is_a_death(self):
        # 7 -> 6 across the snapshots: one inferred death, kind
        # other (-10), source log.
        with tempfile.TemporaryDirectory() as d:
            p = _log_with_pops(Path(d), [7, 7, 6, 6])
            score = scoring.compute_score(p, store=None)
            self.assertEqual(len(score.evidence["deaths"]), 1)
            self.assertEqual(score.evidence["deaths"][0]["kind"],
                             "other")
            self.assertEqual(score.dimensions["lives"], 90.0)
            self.assertEqual(score.evidence["deaths_source"], "log")

    def test_two_deaths_in_trace(self):
        with tempfile.TemporaryDirectory() as d:
            p = _log_with_pops(Path(d), [7, 5])
            score = scoring.compute_score(p, store=None)
            self.assertEqual(len(score.evidence["deaths"]), 2)
            self.assertEqual(score.dimensions["lives"], 80.0)

    def test_no_trace_means_unknown_not_zero(self):
        # A log with no population information at all: lives is
        # neutral 50, not a silent 100.
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            recs = [
                {"kind": "run_start", "days": 1.0, "window": 150,
                 "model": "deepseek-v4.1-flash"},
                {"kind": "start_tick", "start_tick": 101323,
                 "end_tick": 102523, "date": "125-04-01"},
                {"kind": "snapshot", "tick_no": 1,
                 "text": "Stocks: drink 38, food 32.",
                 "suggestion": ""},
                {"kind": "run_end", "reason": "day complete",
                 "tick": 102523, "end_tick": 102523,
                 "actions_taken": 0, "idle_ticks": 0},
            ]
            p = tmp / "m1-notrace.jsonl"
            p.write_text("\n".join(json.dumps(r) for r in recs)
                         + "\n")
            score = scoring.compute_score(p, store=None)
            self.assertEqual(score.evidence["deaths_source"],
                             "unknown")
            self.assertEqual(score.dimensions["lives"], 50.0)

    def test_needs_measured_with_store_coverage(self):
        # With unit_history in-window below the dangerous
        # thresholds, needs IS 100 — measured, not assumed.
        with tempfile.TemporaryDirectory() as d:
            p = _synthetic_log(Path(d))
            store = FakeStore(history={
                5407: [{"tick": 101500, "hunger": 1000,
                        "thirst": 5000},
                       {"tick": 102000, "hunger": 2000,
                        "thirst": 9000}]})
            score = scoring.compute_score(p, store=store)
            self.assertEqual(score.dimensions["needs"], 100.0)
            self.assertEqual(
                score.evidence["dangerous_fraction"], 0.0)
            self.assertIsNone(
                score.evidence["dangerous_fraction_assumed"])
            self.assertEqual(score.evidence["store_covered"], True)

    def test_needs_dangerous_fraction_measured(self):
        # All sampled citizen-time dangerously thirsty: the
        # dangerous half costs its full 50.
        with tempfile.TemporaryDirectory() as d:
            p = _synthetic_log(Path(d))
            store = FakeStore(history={
                5407: [{"tick": 101500, "hunger": 1000,
                        "thirst": 35000}]})
            score = scoring.compute_score(p, store=store)
            self.assertEqual(score.dimensions["needs"], 50.0)
            self.assertEqual(
                score.evidence["dangerous_fraction"], 1.0)


class TestThreatsFacedDistinct(unittest.TestCase):
    def test_same_creature_twice_counts_once(self):
        # Table 6 row 1: one hostile emitted both a 'threat' (poll)
        # and a 'hostile_spawn' (eventful) event; threats_faced
        # counted the creature twice. It counts distinct unit_ids.
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _synthetic_log(tmp)
            events = tmp / "events.jsonl"
            events.write_text("\n".join([
                json.dumps({"type": "threat", "tick": 101500,
                            "data": {"unit_id": 42}}),
                json.dumps({"type": "hostile_spawn", "tick": 101600,
                            "data": {"unit_id": 42}}),
                json.dumps({"type": "threat", "tick": 101700,
                            "data": {"unit_id": 43}}),
            ]) + "\n")
            score = scoring.compute_score(log, store=None,
                                          events_path=events)
            self.assertEqual(score.evidence["threats_faced"], 2)

    def test_non_object_json_lines_are_skipped(self):
        # Queued self-review finding (2026-11-27): a line that
        # parses as valid JSON but is not an object (e.g. a bare
        # list) used to raise AttributeError on .get and kill the
        # whole scoring run. The journal is harness-written so
        # this is latent only — but the loop must skip such lines.
        # A threat event with a non-dict data payload is likewise
        # counted individually, not crashed on.
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _synthetic_log(tmp)
            events = tmp / "events.jsonl"
            events.write_text("\n".join([
                json.dumps({"type": "threat", "tick": 101500,
                            "data": {"unit_id": 42}}),
                json.dumps([1, 2, 3]),
                json.dumps({"type": "threat", "tick": 101600,
                            "data": "not-a-dict"}),
            ]) + "\n")
            score = scoring.compute_score(log, store=None,
                                          events_path=events)
            self.assertEqual(score.evidence["threats_faced"], 2)

    def test_foreign_year_events_do_not_count(self):
        # The journal mixes years: a year-126 threat at the
        # run's year_ticks is not the run's threat. Same-year
        # events count; other-year and malformed ones do not.
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _synthetic_log(tmp)
            events = tmp / "events.jsonl"
            events.write_text("\n".join([
                json.dumps({"type": "threat", "tick": 101500,
                            "year": 126,
                            "data": {"unit_id": 42}}),
                json.dumps({"type": "threat", "tick": 101600,
                            "year": 125,
                            "data": {"unit_id": 43}}),
                json.dumps({"type": "threat", "tick": 101700,
                            "year": "125",
                            "data": {"unit_id": 44}}),
                json.dumps({"type": "threat", "tick": 101900,
                            "year": 0,
                            "data": {"unit_id": 46}}),
            ]) + "\n")
            score = scoring.compute_score(log, store=None,
                                          events_path=events)
            # 43 (year 125) + 44 (year "125" is malformed, so the
            # year filter cannot exclude it — tick filter keeps
            # it) + 46 (year 0 is unknown — tick filter keeps it);
            # 42 (year 126) is out.
            self.assertEqual(score.evidence["threats_faced"], 3)

    def test_other_repeat_events_do_not_count(self):
        # The anchor is reloaded between repeats, so the SAME
        # game ticks recur: a threat from another repeat at the
        # run's ticks is excluded by the log's wall-clock span
        # (first to last record ts, +60 s grace for daemon poll
        # lag). An event with no usable `at` still counts on
        # its tick window alone.
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _synthetic_log(tmp)
            recs = [json.loads(line)
                    for line in log.read_text().splitlines()]
            start = datetime(2026, 11, 28, 11, 16, 45,
                             tzinfo=timezone.utc)
            end = datetime(2026, 11, 28, 11, 36, 19,
                           tzinfo=timezone.utc)
            step = (end - start) / max(1, len(recs) - 1)
            for i, r in enumerate(recs):
                r["ts"] = (start + i * step).isoformat()
            log.write_text("\n".join(json.dumps(r) for r in recs)
                           + "\n")
            base = int(start.timestamp())
            last = int(end.timestamp())
            events = tmp / "events.jsonl"
            events.write_text("\n".join([
                # In the run's span: counts.
                json.dumps({"type": "threat", "tick": 101500,
                            "year": 125, "at": base + 300,
                            "data": {"unit_id": 42}}),
                # 25 s after the last log line: poll lag, counts.
                json.dumps({"type": "threat", "tick": 101600,
                            "year": 125, "at": last + 25,
                            "data": {"unit_id": 43}}),
                # 101 s after: the next repeat's event, excluded.
                json.dumps({"type": "threat", "tick": 101700,
                            "year": 125, "at": last + 101,
                            "data": {"unit_id": 44}}),
                # Before the run started: the previous repeat's.
                json.dumps({"type": "threat", "tick": 101800,
                            "year": 125, "at": base - 60,
                            "data": {"unit_id": 45}}),
                # No `at` at all: tick window alone keeps it.
                json.dumps({"type": "threat", "tick": 101900,
                            "year": 125,
                            "data": {"unit_id": 46}}),
            ]) + "\n")
            score = scoring.compute_score(log, store=None,
                                          events_path=events)
            self.assertEqual(score.evidence["threats_faced"], 3)


class TestLeaderboard(unittest.TestCase):
    def test_record_and_list(self):
        with tempfile.TemporaryDirectory() as d:
            p = _synthetic_log(Path(d))
            db = Path(d) / "scores.db"
            lb = Leaderboard(db)
            score = scoring.compute_score(p, store=FakeStore())
            lb.record(score)
            rows = lb.list_scores()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["model"], "deepseek-v4.1-flash")
            # 89.36, not 91.86: the empty FakeStore has no
            # unit_history coverage, so needs is 75 (see
            # test_synthetic_run).
            self.assertAlmostEqual(rows[0]["composite"], 89.36,
                                   places=2)
            # Re-recording the same log replaces the row, not a dup.
            lb.record(score)
            self.assertEqual(len(lb.list_scores()), 1)
            lb.close()

    def test_list_by_model(self):
        with tempfile.TemporaryDirectory() as d:
            p = _synthetic_log(Path(d))
            db = Path(d) / "scores.db"
            lb = Leaderboard(db)
            score = scoring.compute_score(p, store=FakeStore())
            lb.record(score)
            self.assertEqual(len(lb.list_scores(model="other")), 0)
            self.assertEqual(
                len(lb.list_scores(model="deepseek-v4.1-flash")), 1)
            lb.close()


class TestModelCallsAttempted(unittest.TestCase):
    def test_counts_model_call_records_directly(self):
        # The flagged case: a max_ticks run with 2 real model_call
        # records but only 1 snapshot-based attempt.
        run = {
            "records": [
                {"kind": "model_call", "tick_no": 1},
                {"kind": "model_call", "tick_no": 2},
                {"kind": "model_retry", "tick_no": 2},
            ],
            "snapshots": [{"tick_no": 1}],
            "final_snapshot_tick_no": 1,
        }
        self.assertEqual(scoring.model_calls_attempted(run), 2)

    def test_retries_have_their_own_record(self):
        # A parse retry is a second model_call, not an extra count
        # on top of the model_retry record.
        run = {
            "records": [
                {"kind": "model_call", "tick_no": 1},
                {"kind": "model_retry", "tick_no": 1},
                {"kind": "model_call", "tick_no": 1},
            ],
            "snapshots": [{"tick_no": 1}],
            "final_snapshot_tick_no": 1,
        }
        self.assertEqual(scoring.model_calls_attempted(run), 2)

    def test_old_logs_fall_back_to_snapshot_estimate(self):
        # Pre-emission-spec logs carry no model_call records: one
        # per decision tick (final snapshot excluded) plus retries.
        run = {
            "records": [{"kind": "model_retry", "tick_no": 2}],
            "snapshots": [{"tick_no": 1}, {"tick_no": 2},
                          {"tick_no": 3}],
            "final_snapshot_tick_no": 3,
        }
        self.assertEqual(scoring.model_calls_attempted(run), 3)

    def test_empty_run_is_zero(self):
        self.assertEqual(
            scoring.model_calls_attempted(
                {"records": [], "snapshots": [],
                 "final_snapshot_tick_no": None}), 0)


class TestWealthSectionRegistered(unittest.TestCase):
    def test_wealth_section(self):
        from dfagent_harness.observe import (
            FAST_SECTIONS, SECTIONS, _LUA_PROVIDES, _SECTION_LUA)
        self.assertIn("wealth", SECTIONS)
        self.assertEqual(_SECTION_LUA["wealth"], "wealth.lua")
        self.assertEqual(_LUA_PROVIDES["wealth.lua"], ("wealth",))
        # On-demand only: not in the per-tick fast sections.
        self.assertNotIn("wealth", FAST_SECTIONS)
        lua = (Path(__file__).resolve().parent.parent / "src"
               / "dfagent_harness" / "lua" / "wealth.lua")
        self.assertTrue(lua.exists())


class TestClassifyModelFailure(unittest.TestCase):
    """classify_model_failure: a wrong-model serve is its own
    class (freepi-model-id-flake, 2026-12-06), never
    'unclassified' and never mistaken for another class."""

    def test_model_mismatch_class(self):
        self.assertEqual(
            classify_model_failure(
                "model_mismatch: requested deepseek-v4.1-flash-1017, "
                "served deepseek-v4-flash-0731 (response "
                "gen-1796548983-fLLXqwiXVx04ee6nIs0n, "
                "completion_tokens 8192)"),
            "model_mismatch")

    def test_existing_classes_unchanged(self):
        self.assertEqual(
            classify_model_failure("action timed out"), "timeout")
        self.assertEqual(
            classify_model_failure("Free Pi chat -> HTTP 429"),
            "provider")
        self.assertEqual(
            classify_model_failure("model reply is not JSON"),
            "parse")

    def test_unmatched_stays_unclassified(self):
        self.assertEqual(
            classify_model_failure("something else entirely"),
            "unclassified")


if __name__ == "__main__":
    unittest.main()
