"""Fishing food route tests (fishery-route track, 2026-12-12).

Live-grounded values (scratch copy of the embark save
gen2-region6-01050-01-15, :126/RPC 5025):

* probe_fishing at centre (96, 96, 55) radius 60 returned
  water_tiles 52, shore_tiles 66, kinds ["pool"],
  nearest_shore [84, 70, 54], species [] — murky-pool water
  with a dry shore and NO local pool fish population. The game
  agrees: the FISH-labor citizen Zulban Esmuluzol (10128) at
  (67, 112, 54) held a Fish job and the announcement log reads
  "There is nothing to catch in the central swamps.", FISH_RAW
  stayed 0. Water alone is not viability; that payload must
  read not-viable with the missing population named.
* Local surface VERMIN_FISH populations on that embark are
  river/lake species (FISH_PERCH quantity 7680 in one embark
  region, FISH_SHAD 7482, MUSSEL 6920) — viable only where the
  water kind matches, which pool water does not.
* PrepareRawFish is job_types[106] and Fishery is
  workshop_types[14] in the live-enumerated runtime fixture;
  PROCESSFISH is the fixture job skill, FISH / CLEAN_FISH the
  unit labors (Zulban held FISH, Tulon Berkat 10126 held
  CLEAN_FISH on the embark collect).
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import fishing, outcome, survival  # noqa: E402
from dfagent_harness.actions import JOB_SPECS, WORKSHOP_CATALOG  # noqa: E402

# The exact live probe payload shape from the embark scratch.
EMBARK_PROBE = {
    "ok": True, "probe": "fishing", "water_tiles": 52,
    "shore_tiles": 66, "nearest_shore": [84, 70, 54],
    "kinds": ["pool"], "species": [],
}
# A viable river payload: species/quantities are the live local
# populations read on the same embark (river water would match
# them; the embark's pool water does not).
RIVER_PROBE = {
    "ok": True, "probe": "fishing", "water_tiles": 210,
    "shore_tiles": 88, "nearest_shore": [70, 80, 54],
    "kinds": ["river"],
    "species": [
        {"race": "FISH_PERCH", "quantity": 7680,
         "kinds": ["river"]},
        {"race": "MUSSEL", "quantity": 6920, "kinds": ["river"]},
    ],
}


def _citizen(cid, labors=(), **kw):
    row = {"id": cid, "name": f"Dwarf {cid}",
           "profession": "Peasant", "labors": list(labors),
           "mood": -1, "mood_name": "none", "idle": True,
           "stress": {"level": 0, "category": 3}}
    row.update(kw)
    return row


def _summary(**kw):
    summary = {
        "buildings": [], "jobs": [], "items_by_type": {},
        "citizen_list": [_citizen(10122), _citizen(10123),
                         _citizen(10124)],
        "eat_now": 0, "citizens": 3,
    }
    summary.update(kw)
    return summary


def _fishery(stage=3, bid=31):
    return {"id": bid, "type": "Workshop", "subtype": "Fishery",
            "construction_stage": stage}


SITES = [(90, 90, 55), (84, 90, 55)]


class TestNormalizeProbe(unittest.TestCase):
    def test_embark_payload_normalises(self):
        out = fishing.normalize_probe(EMBARK_PROBE)
        self.assertEqual(out["water_tiles"], 52)
        self.assertEqual(out["kinds"], ["pool"])
        self.assertEqual(out["species"], [])

    def test_malformed_payloads_raise(self):
        bad = [
            None, [], "x", {},
            {**EMBARK_PROBE, "ok": False, "error": "boom"},
            {**EMBARK_PROBE, "water_tiles": True},
            {**EMBARK_PROBE, "water_tiles": -1},
            {**EMBARK_PROBE, "shore_tiles": "66"},
            {**EMBARK_PROBE, "kinds": ["lava"]},
            {**EMBARK_PROBE, "kinds": "pool"},
            {**EMBARK_PROBE, "nearest_shore": [84, 70]},
            {**EMBARK_PROBE, "nearest_shore": [84, 70, True]},
            {**EMBARK_PROBE, "species": {}},
            {**EMBARK_PROBE, "species": [{"race": "",
                                          "quantity": 5,
                                          "kinds": ["pool"]}]},
            {**EMBARK_PROBE, "species": [{"race": "FISH_PERCH",
                                          "quantity": 0,
                                          "kinds": ["river"]}]},
            {**EMBARK_PROBE, "species": [{"race": "FISH_PERCH",
                                          "quantity": 7680,
                                          "kinds": []}]},
        ]
        for payload in bad:
            with self.assertRaises(ValueError, msg=repr(payload)):
                fishing.normalize_probe(payload)


class TestViability(unittest.TestCase):
    def test_embark_pool_is_not_viable(self):
        viable, why = fishing.viability(
            fishing.normalize_probe(EMBARK_PROBE))
        self.assertFalse(viable)
        self.assertIn("no local fish population", why)
        self.assertIn("pool", why)

    def test_river_with_species_is_viable(self):
        viable, why = fishing.viability(
            fishing.normalize_probe(RIVER_PROBE))
        self.assertTrue(viable)
        self.assertIn("FISH_PERCH", why)

    def test_missing_pieces_named(self):
        cases = [
            (None, "unknown"),
            ({"water_tiles": 0, "shore_tiles": 0, "kinds": [],
              "species": []}, "no revealed surface water"),
            ({"water_tiles": 40, "shore_tiles": 0,
              "kinds": ["river"],
              "species": [{"race": "FISH_PERCH",
                           "quantity": 7680,
                           "kinds": ["river"]}]},
             "no dry standable shore"),
            ({"water_tiles": "x"}, "malformed"),
        ]
        for payload, needle in cases:
            viable, why = fishing.viability(payload)
            self.assertFalse(viable)
            self.assertIn(needle, why)


class TestFishDecisions(unittest.TestCase):
    def decide(self, summary, probe=RIVER_PROBE, crit=True,
               warn=True, sites=SITES, claimed=frozenset()):
        payload = fishing.normalize_probe(probe) \
            if isinstance(probe, dict) else probe
        return fishing.fish_decisions(
            summary, payload, sites, set(claimed), crit, warn,
            "0u")

    def test_peacetime_silence(self):
        self.assertEqual(
            self.decide(_summary(), crit=False, warn=False), [])

    def test_embark_pool_held_log_at_critical_only(self):
        rows = self.decide(_summary(), probe=EMBARK_PROBE)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action"], "log")
        self.assertEqual(rows[0]["goal_key"], "food:fish:held")
        self.assertIn("no local fish population",
                      rows[0]["reason"])
        # At warn the fishless pool is silence, not a log row.
        self.assertEqual(
            self.decide(_summary(), probe=EMBARK_PROBE,
                        crit=False), [])

    def test_no_probe_is_silence(self):
        self.assertEqual(self.decide(_summary(), probe=None), [])

    def test_build_fishery_first(self):
        rows = self.decide(_summary())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action"], "build_workshop")
        self.assertEqual(rows[0]["kwargs"],
                         {"kind": "fishery", "pos": [90, 90, 55]})
        self.assertEqual(rows[0]["goal_key"], "food:fishery")

    def test_build_skips_claimed_site(self):
        rows = self.decide(_summary(),
                           claimed={(90, 90, 55)})
        self.assertEqual(rows[0]["kwargs"]["pos"], [84, 90, 55])

    def test_no_site_held_at_critical(self):
        rows = self.decide(_summary(), sites=[])
        self.assertEqual(rows[0]["action"], "log")
        self.assertEqual(rows[0]["goal_key"],
                         "food:fishery:held")

    def test_pending_fishery_moves_to_labors(self):
        rows = self.decide(_summary(buildings=[_fishery(1)]))
        self.assertEqual(rows[0]["action"], "labor_toggle")
        self.assertEqual(rows[0]["kwargs"]["labor"], "FISH")
        self.assertTrue(rows[0]["kwargs"]["on"])

    def test_cleaner_is_not_the_fisher(self):
        summary = _summary(
            buildings=[_fishery()],
            citizen_list=[_citizen(10128, ["FISH"]),
                          _citizen(10126), _citizen(10122)])
        rows = self.decide(summary)
        self.assertEqual(rows[0]["kwargs"]["labor"],
                         "CLEAN_FISH")
        self.assertNotEqual(rows[0]["kwargs"]["unit"], 10128)

    def test_chain_complete_is_silence(self):
        summary = _summary(
            buildings=[_fishery()],
            citizen_list=[_citizen(10128, ["FISH"]),
                          _citizen(10126, ["CLEAN_FISH"])])
        self.assertEqual(self.decide(summary), [])

    def test_raw_fish_queued_for_cleaning(self):
        summary = _summary(
            buildings=[_fishery()],
            items_by_type={"FISH_RAW": 7},
            citizen_list=[_citizen(10128, ["FISH"]),
                          _citizen(10126, ["CLEAN_FISH"])])
        rows = self.decide(summary)
        self.assertEqual(rows[0]["action"], "queue_job")
        self.assertEqual(rows[0]["kwargs"],
                         {"building_id": 31,
                          "job": "prepare_raw_fish", "count": 5})
        self.assertEqual(rows[0]["goal_key"],
                         "food:fish-prepare")

    def test_raw_fish_already_queued_is_silence(self):
        summary = _summary(
            buildings=[_fishery()],
            items_by_type={"FISH_RAW": 3},
            jobs=[{"type": "PrepareRawFish"}])
        self.assertEqual(self.decide(summary), [])

    def test_raw_fish_without_fishery_builds_even_if_fishless(
            self):
        # Cleaning the catch needs no viable water.
        summary = _summary(items_by_type={"FISH_RAW": 2})
        rows = self.decide(summary, probe=EMBARK_PROBE)
        self.assertEqual(rows[0]["action"], "build_workshop")
        self.assertEqual(rows[0]["kwargs"]["kind"], "fishery")

    def test_insane_holder_counts_as_no_holder(self):
        summary = _summary(
            buildings=[_fishery()],
            citizen_list=[
                _citizen(10128, ["FISH"], mood=5,
                         mood_name="Melancholy"),
                _citizen(10126), _citizen(10122)])
        rows = self.decide(summary)
        self.assertEqual(rows[0]["kwargs"]["labor"], "FISH")
        self.assertNotEqual(rows[0]["kwargs"]["unit"], 10128)

    def test_malformed_summary_never_raises(self):
        for summary in (None, [], {"buildings": "x",
                                   "citizen_list": [None, 7],
                                   "items_by_type": []}):
            rows = fishing.fish_decisions(
                summary, fishing.normalize_probe(RIVER_PROBE),
                SITES, set(), True, True, "0u")
            self.assertIsInstance(rows, list)


class TestCatalogAndOutcome(unittest.TestCase):
    def test_job_and_workshop_match_live_fixture(self):
        fixture = json.loads(
            (Path(__file__).parent / "fixtures"
             / "runtime-enums-0.47.05-r8.json").read_text())
        self.assertEqual(fixture["job_types"][106],
                         "PrepareRawFish")
        self.assertEqual(JOB_SPECS["prepare_raw_fish"]
                         ["job_type"], 106)
        self.assertEqual(JOB_SPECS["prepare_raw_fish"]["skill"],
                         "PROCESSFISH")
        self.assertIn("PROCESSFISH", fixture["job_skills"])
        self.assertEqual(fixture["workshop_types"][14],
                         "Fishery")
        self.assertEqual(WORKSHOP_CATALOG["fishery"]["subtype"],
                         "Fishery")

    def test_outcome_classify_fish_actions(self):
        self.assertEqual(outcome.classify(
            "build_workshop", {"kind": "fishery"}, ""),
            ("food", "fish"))
        self.assertEqual(outcome.classify(
            "queue_job", {"job": "prepare_raw_fish"}, ""),
            ("food", "fish"))
        self.assertEqual(outcome.classify(
            "labor_toggle", {"labor": "FISH", "on": True}, ""),
            ("food", "fish"))
        self.assertEqual(outcome.classify(
            "labor_toggle", {"labor": "CLEAN_FISH", "on": True},
            ""), ("food", "fish"))
        # Stripping the labor is not the route.
        self.assertIsNone(outcome.classify(
            "labor_toggle", {"labor": "FISH", "on": False}, ""))

    def test_survival_escalation_keys_and_families(self):
        for key in ("food:fishery", "food:fish-prepare",
                    "food:fish-labor:10128",
                    "food:fish-clean-labor:10126"):
            self.assertTrue(survival.is_escalation_candidate(
                {"action": "log", "kwargs": {},
                 "goal_key": key}), key)
            self.assertEqual(
                survival.rule_survival_family(key), "food")
        for key in ("food:fish:held", "food:fishery:held"):
            self.assertFalse(survival.is_escalation_candidate(
                {"action": "log", "kwargs": {},
                 "goal_key": key}), key)
        families = survival.model_survival_families([
            {"action": "queue_job",
             "kwargs": {"job": "prepare_raw_fish"},
             "goal_key": ""},
            {"action": "build_workshop",
             "kwargs": {"kind": "fishery"}, "goal_key": ""},
            {"action": "labor_toggle",
             "kwargs": {"labor": "FISH", "on": True},
             "goal_key": ""},
        ])
        self.assertEqual(families, {"food"})


if __name__ == "__main__":
    unittest.main()


class _FakeHandler:
    def __init__(self):
        self.status = None
        self.headers = {}
        import io
        self.wfile = io.BytesIO()

    def send_response(self, status):
        self.status = status

    def send_header(self, key, value):
        self.headers[key] = value

    def end_headers(self):
        pass


class TestFishingRoute(unittest.TestCase):
    """Offline GET /v1/fishing handler test (uniform bar: a new
    public endpoint gets an offline test, not only a live one)."""

    def _call(self, query, probe=EMBARK_PROBE):
        import threading
        from unittest import mock
        from dfagent_harness.server import routes_units

        class Ctx:
            client = object()
            rpc_lock = threading.Lock()

            @staticmethod
            def get_state():
                return {"units": {"citizens": [
                    {"id": 10122, "pos": [96, 96, 55]}]}}

        handler = _FakeHandler()
        with mock.patch(
                "dfagent_harness.actions._run_helper",
                return_value=probe) as run_helper, \
                mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=lambda client, fn: fn()):
            routes_units.fishing(Ctx(), handler, query,
                                 "/v1/fishing", None)
        body = json.loads(handler.wfile.getvalue() or b"{}")
        return handler.status, body, run_helper

    def test_embark_payload_not_viable(self):
        status, body, run_helper = self._call({})
        self.assertEqual(status, 200)
        self.assertFalse(body["viable"])
        self.assertIn("no local fish population",
                      body["viability"])
        self.assertEqual(body["centre"], [96, 96, 55])
        # Default centre = first citizen, radius 60.
        self.assertEqual(run_helper.call_args.args[2],
                         {"cx": 96, "cy": 96, "cz": 55,
                          "radius": 60})

    def test_explicit_centre_and_viable(self):
        status, body, run_helper = self._call(
            {"cx": ["95"], "cy": ["97"], "cz": ["65"],
             "radius": ["70"]}, probe=RIVER_PROBE)
        self.assertEqual(status, 200)
        self.assertTrue(body["viable"])
        self.assertEqual(body["species"][0]["race"],
                         "FISH_PERCH")

    def test_bad_query_is_400(self):
        for query in ({"bogus": ["1"]}, {"cx": ["x"]},
                      {"radius": ["0"]}, {"radius": ["999"]}):
            status, body, _ = self._call(query)
            self.assertEqual(status, 400, query)


class TestDeriveFishing(unittest.TestCase):
    """Daemon derivation gate/cache (offline, fake client)."""

    def _daemon(self):
        from dfagent_harness.daemon import Daemon
        daemon = Daemon.__new__(Daemon)
        daemon.client = object()
        daemon.server = None
        daemon._fishing = None
        daemon._fishing_at = float("-inf")
        events = []

        class Journal:
            @staticmethod
            def log_event(kind, detail, **kw):
                events.append((kind, detail))

        daemon.journal = Journal()
        return daemon, events

    def _summary(self, eat_now=0, raw=0):
        return {"eat_now": eat_now, "citizens": 7,
                "items_by_type": {"FISH_RAW": raw},
                "citizen_list": [
                    {"id": 13521, "pos": [92, 98, 65]}]}

    def test_peacetime_no_probe(self):
        from unittest import mock
        daemon, _ = self._daemon()
        with mock.patch(
                "dfagent_harness.actions._run_helper") as helper:
            out = daemon._derive_fishing(
                {}, self._summary(eat_now=100))
        self.assertIsNone(out)
        helper.assert_not_called()

    def test_low_food_probes_then_caches(self):
        from unittest import mock
        daemon, _ = self._daemon()
        probe = {**RIVER_PROBE}
        with mock.patch(
                "dfagent_harness.actions._run_helper",
                return_value=probe) as helper:
            out = daemon._derive_fishing({}, self._summary())
            again = daemon._derive_fishing({}, self._summary())
        self.assertTrue(fishing.viability(out)[0])
        self.assertIs(out, again)
        self.assertEqual(helper.call_count, 1)
        self.assertEqual(helper.call_args.args[1],
                         "probe_fishing.lua")

    def test_probe_failure_clears_and_journals(self):
        from unittest import mock
        daemon, events = self._daemon()
        daemon._fishing = {"stale": True}
        with mock.patch(
                "dfagent_harness.actions._run_helper",
                side_effect=RuntimeError("rpc down")):
            out = daemon._derive_fishing({}, self._summary())
        self.assertIsNone(out)
        self.assertEqual([k for k, _ in events],
                         ["fishing_error"])


class TestRawFishPeacetime(unittest.TestCase):
    def test_raw_fish_cleaned_even_when_food_plentiful(self):
        # Live 2026-12-12: eat_now 45 after wagon deconstruction
        # with 2 raw turtles caught; the warn-gated rule left
        # them to rot. Cleaning fires at any food level.
        summary = _summary(buildings=[_fishery()],
                           items_by_type={"FISH_RAW": 2})
        rows = fishing.fish_decisions(
            summary, fishing.normalize_probe(EMBARK_PROBE),
            SITES, set(), False, False, "45u")
        self.assertEqual(rows[0]["action"], "queue_job")
        self.assertEqual(rows[0]["kwargs"]["count"], 2)
        self.assertEqual(rows[0]["priority"], 3)
