"""Offline tests for the R2-11 hospital wiring (daemon -> planner).

The pure hospital logic lives in tests/test_hospital.py. These
tests cover the wiring on top of it: the daemon's
_resolve_hospital_step (labor kwargs resolved to a unit id) and
the planner's rule 2e (the hospital step becomes an executable
decision, or a held log when a piece is missing — never a blind
build or a toggle on nobody).
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.daemon import (  # noqa: E402
    Daemon,
    DaemonConfig,
    _resolve_hospital_step,
)
from dfagent_harness.planner import decide  # noqa: E402
from test_planner import load_state  # noqa: E402


def _zone_step():
    return {
        "priority": 2, "domain": "needs",
        "decision": "plan a hospital zone (wounded dwarves, "
                    "no hospital)",
        "reason": "1 wounded citizen(s) and no hospital zone "
                  "exists (R2-11 triage: needs_hospital) — zone "
                  "first, then staffing, then supplies",
        "action": "create_zone",
        "kwargs": {"zone_type": "hospital"},
        "goal_key": "needs:hospital:zone"}


def _labor_step():
    return {
        "priority": 2, "domain": "needs",
        "decision": "staff the hospital (diagnostician: "
                    "enable DIAGNOSE)",
        "reason": "1 wounded citizen(s); hospital staffing gap: "
                  "diagnostician — enable DIAGNOSE (R2-11 staffing)",
        "action": "labor_toggle",
        "kwargs": {"labor": "DIAGNOSE"},
        "goal_key": "needs:hospital:staffing"}


def _supplies_step():
    return {
        "priority": 3, "domain": "needs",
        "decision": "make hospital supplies (shortfall)",
        "reason": "1 wounded citizen(s); hospital supplies short "
                  "(R2-11 supply_status)",
        "action": "log",
        "kwargs": {"message": "hospital supplies short"},
        "goal_key": "needs:hospital:supplies"}


def _hospital_decisions(state, step, site=None, blocked=frozenset()):
    decisions = decide(state, hospital_step=step,
                       hospital_zone_site=site, blocked=blocked)
    return [d for d in decisions
            if d.goal_key.startswith("needs:hospital")]


class TestResolveHospitalStep(unittest.TestCase):
    def test_resolves_best_candidate_to_unit_id(self):
        summary = {"staffing": {
            "gaps": ["diagnostician"],
            "roles": {"diagnostician": {
                "labor": "DIAGNOSE",
                "best": {"name": "Mestthos", "rating_num": 3}}}}}
        state = {"units": {"citizens": [
            {"id": 7, "name": "Mestthos"},
            {"id": 8, "name": "Urist"}]}}
        step = _labor_step()
        out = _resolve_hospital_step(step, summary, state)
        self.assertEqual(out["kwargs"]["unit"], 7)
        self.assertIs(out["kwargs"]["on"], True)
        # The input is never mutated.
        self.assertNotIn("unit", step["kwargs"])

    def test_unskilled_fallback_toggles_a_sane_citizen(self):
        # Live 2026-12-14 r2212-zok: no DIAGNOSE skill in the
        # fort held the staffing step forever. An unskilled
        # diagnostician still diagnoses, so the resolver
        # falls back to a sane unwounded citizen.
        summary = {"staffing": {
            "gaps": ["diagnostician"],
            "roles": {"diagnostician": {
                "labor": "DIAGNOSE", "best": None}}}}
        state = {"units": {"citizens": [
            {"id": 7, "name": "Mestthos"}]}}
        out = _resolve_hospital_step(_labor_step(), summary, state)
        self.assertEqual(out["kwargs"]["unit"], 7)
        self.assertIs(out["kwargs"]["on"], True)

    def test_name_with_no_matching_citizen_falls_back(self):
        summary = {"staffing": {
            "gaps": ["diagnostician"],
            "roles": {"diagnostician": {
                "labor": "DIAGNOSE",
                "best": {"name": "Gone", "rating_num": 1}}}}}
        state = {"units": {"citizens": [
            {"id": 7, "name": "Mestthos"}]}}
        out = _resolve_hospital_step(_labor_step(), summary, state)
        self.assertEqual(out["kwargs"]["unit"], 7)

    def test_no_eligible_citizen_leaves_kwargs(self):
        summary = {"staffing": {
            "gaps": ["diagnostician"],
            "roles": {"diagnostician": {
                "labor": "DIAGNOSE", "best": None}}}}
        state = {"units": {"citizens": [
            {"id": 7, "name": "Mestthos", "wound_count": 2,
             "mood_name": "none"},
            {"id": 8, "name": "Urist", "wound_count": 0,
             "mood_name": "Berserk"}]}}
        out = _resolve_hospital_step(_labor_step(), summary, state)
        self.assertNotIn("unit", out["kwargs"])

    def test_zone_and_log_steps_pass_through(self):
        self.assertEqual(
            _resolve_hospital_step(_zone_step(), {}, {})["kwargs"],
            {"zone_type": "hospital"})
        self.assertEqual(
            _resolve_hospital_step(_supplies_step(), {}, {})
            ["kwargs"], {"message": "hospital supplies short"})

    def test_malformed_summary_or_state_is_not_a_raise(self):
        self.assertNotIn(
            "unit",
            _resolve_hospital_step(_labor_step(), {}, {})["kwargs"])
        self.assertNotIn(
            "unit",
            _resolve_hospital_step(_labor_step(), {"staffing": "x"},
                                   {"units": "x"})["kwargs"])


class TestHospitalRule(unittest.TestCase):
    def test_zone_step_with_site_builds_the_zone(self):
        decisions = _hospital_decisions(
            load_state(), _zone_step(), site=(90, 90, 175))
        self.assertEqual(len(decisions), 1)
        d = decisions[0]
        self.assertEqual(d.action, "create_zone")
        self.assertEqual(d.goal_key, "needs:hospital:zone")
        self.assertEqual(d.kwargs["zone_type"], "hospital")
        self.assertEqual(d.kwargs["pos"], [90, 90, 175])
        self.assertEqual(d.kwargs["width"], 5)
        self.assertEqual(d.kwargs["height"], 5)
        self.assertEqual(d.priority, 2)
        self.assertEqual(d.domain, "needs")

    def test_zone_step_with_small_site_builds_it_small(self):
        # The daemon's underground search falls back to 3x3 when
        # no 5x5 fits the dug rooms; the size rides the site.
        decisions = _hospital_decisions(
            load_state(), _zone_step(), site=(82, 82, 49, 3, 3))
        self.assertEqual(len(decisions), 1)
        d = decisions[0]
        self.assertEqual(d.action, "create_zone")
        self.assertEqual(d.kwargs["pos"], [82, 82, 49])
        self.assertEqual(d.kwargs["width"], 3)
        self.assertEqual(d.kwargs["height"], 3)

    def test_zone_step_without_site_is_a_held_log(self):
        decisions = _hospital_decisions(load_state(), _zone_step())
        self.assertEqual(len(decisions), 1)
        d = decisions[0]
        self.assertEqual(d.action, "log")
        self.assertEqual(d.goal_key, "needs:hospital:zone:held")
        self.assertIn("no verified zone site", d.reason)

    def test_labor_step_with_unit_toggles_the_labor(self):
        step = _labor_step()
        step["kwargs"] = {"labor": "DIAGNOSE", "unit": 7, "on": True}
        decisions = _hospital_decisions(load_state(), step)
        self.assertEqual(len(decisions), 1)
        d = decisions[0]
        self.assertEqual(d.action, "labor_toggle")
        self.assertEqual(d.goal_key, "needs:hospital:staffing")
        self.assertEqual(d.kwargs, {"unit": 7, "labor": "DIAGNOSE",
                                    "on": True})

    def test_labor_step_without_unit_is_a_held_log(self):
        decisions = _hospital_decisions(load_state(), _labor_step())
        self.assertEqual(len(decisions), 1)
        d = decisions[0]
        self.assertEqual(d.action, "log")
        self.assertEqual(d.goal_key,
                         "needs:hospital:staffing:held")
        self.assertIn("no dwarf could be resolved", d.reason)

    def test_supplies_step_is_a_log(self):
        decisions = _hospital_decisions(load_state(), _supplies_step())
        self.assertEqual(len(decisions), 1)
        d = decisions[0]
        self.assertEqual(d.action, "log")
        self.assertEqual(d.goal_key, "needs:hospital:supplies")
        self.assertEqual(d.kwargs,
                         {"message": "hospital supplies short"})

    def test_no_step_is_no_hospital_decision(self):
        self.assertEqual(
            _hospital_decisions(load_state(), None), [])

    def test_blocked_goal_is_dropped(self):
        self.assertEqual(
            _hospital_decisions(
                load_state(), _zone_step(), site=(90, 90, 175),
                blocked=frozenset({"needs:hospital:zone"})), [])

    def test_malformed_steps_are_dropped(self):
        bad_steps = [
            "x", 42, [],
            {},
            dict(_zone_step(), priority="2"),
            dict(_zone_step(), priority=True),
            dict(_zone_step(), domain=""),
            dict(_zone_step(), decision=""),
            dict(_zone_step(), reason=""),
            dict(_zone_step(), kwargs="x"),
            dict(_zone_step(), goal_key=""),
            dict(_zone_step(), action="explode"),
            dict(_zone_step(), action="create_zone",
                 kwargs={"zone_type": "hospital", "pos": "x"}),
        ]
        for bad in bad_steps:
            with self.subTest(bad=bad):
                # The create_zone kwargs are replaced by the rule
                # (pos comes from hospital_zone_site), so a step
                # that is valid except for a bogus pos in kwargs
                # still fires as a zone build; the rest must
                # produce no hospital decision.
                decisions = _hospital_decisions(
                    load_state(), bad, site=(90, 90, 175))
                if (isinstance(bad, dict)
                        and isinstance(bad.get("kwargs"), dict)
                        and "pos" in bad["kwargs"]):
                    self.assertEqual(len(decisions), 1)
                    self.assertEqual(decisions[0].action,
                                     "create_zone")
                else:
                    self.assertEqual(decisions, [])

    def test_malformed_site_is_a_held_log(self):
        for bad_site in [None, (90, 90), (90, 90, "175"),
                         (90.5, 90, 175), [90, 90, 175], "x",
                         (90, 90, 175, 0, 3), (90, 90, 175, 32, 3),
                         (90, 90, 175, 5), (90, 90, 175, 5, 5, 5),
                         (90, 90, 175, "3", 3)]:
            with self.subTest(site=bad_site):
                decisions = _hospital_decisions(
                    load_state(), _zone_step(), site=bad_site)
                self.assertEqual(len(decisions), 1)
                self.assertEqual(decisions[0].action, "log")
                self.assertEqual(decisions[0].goal_key,
                                 "needs:hospital:zone:held")


class TestFindHospitalZoneSite(unittest.TestCase):
    def _daemon(self, tmp):
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def test_no_placement_cache_is_no_site(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            self.assertIsNone(daemon._find_hospital_zone_site())

    def test_no_client_is_no_site(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._placement_cache = {
                "centre": [86, 86, 50], "from": [65, 95, 50]}
            self.assertIsNone(daemon._find_hospital_zone_site())

    def test_malformed_centre_or_from_is_no_site(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            for cache in ({"centre": [86, 86], "from": [65, 95, 50]},
                          {"centre": [86, "86", 50],
                           "from": [65, 95, 50]},
                          {"centre": [86, 86, 50], "from": None},
                          {"centre": [86, 86, 50],
                           "from": [65, 95, True]}):
                with self.subTest(cache=cache):
                    daemon._placement_cache = cache
                    self.assertIsNone(
                        daemon._find_hospital_zone_site())

    def test_searches_one_level_down_with_hospital_subtype(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            daemon._placement_cache = {
                "centre": [86, 86, 50], "from": [65, 95, 50]}
            with mock.patch(
                    "dfagent_harness.placement.find_sites",
                    return_value={"sites": [
                        {"pos": [80, 80, 49], "score": 90}]}) \
                    as find:
                site = daemon._find_hospital_zone_site()
            self.assertEqual(site, (80, 80, 49, 5, 5))
            args, kwargs = find.call_args
            self.assertEqual(args[1:4], ("zone", 5, 5))
            self.assertEqual(kwargs["z_levels"], (49,))
            self.assertEqual(kwargs["subtype"], "hospital")

    def test_falls_back_to_3x3_when_no_5x5_fits(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            daemon._placement_cache = {
                "centre": [86, 86, 50], "from": [65, 95, 50]}
            with mock.patch(
                    "dfagent_harness.placement.find_sites",
                    side_effect=[{"sites": []},
                                 {"sites": [
                                     {"pos": [82, 82, 49],
                                      "score": 67}]}]) as find:
                site = daemon._find_hospital_zone_site()
            self.assertEqual(site, (82, 82, 49, 3, 3))
            self.assertEqual(find.call_count, 2)
            self.assertEqual(find.call_args_list[0][0][1:4],
                             ("zone", 5, 5))
            self.assertEqual(find.call_args_list[1][0][1:4],
                             ("zone", 3, 3))

    def test_search_failure_or_malformed_site_is_no_site(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            daemon._placement_cache = {
                "centre": [86, 86, 50], "from": [65, 95, 50]}
            with mock.patch(
                    "dfagent_harness.placement.find_sites",
                    side_effect=RuntimeError("boom")):
                self.assertIsNone(daemon._find_hospital_zone_site())
            for bad in ({"sites": []},
                        {"sites": [{"pos": [80, 80]}]},
                        {"sites": [{"pos": [80, 80, "49"]}]},
                        {"sites": ["x"]}):
                with mock.patch(
                        "dfagent_harness.placement.find_sites",
                        return_value=bad):
                    self.assertIsNone(
                        daemon._find_hospital_zone_site())


if __name__ == "__main__":
    unittest.main()
