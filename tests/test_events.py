"""Unit tests for the phase-3 event system (offline, fixture-based).

Fixtures: ``tests/fixtures/events-base.json`` is a real Athelunol
snapshot (tick 93135, 7 citizens, drink 39 / food 38, 168 combat
reports) trimmed to the sections the detector reads; variants are
built by mutating deep copies in the tests. ``watch-log.jsonl`` holds
sample raw watcher records, including a duplicate and a malformed
line.
"""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import cancel_names  # noqa: E402
from dfagent_harness import events as ev  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def load_base() -> dict:
    return json.loads((FIXTURES / "events-base.json").read_text())


def types(found):
    return [e["type"] for e in found]


def by_type(found, type_):
    return [e for e in found if e["type"] == type_]


class TestMakeEvent(unittest.TestCase):
    def test_envelope_and_urgency(self):
        event = ev.make_event("threat", "critical",
                              {"unit_id": 88}, tick=100, year=306)
        self.assertEqual(event["urgency"], "immediate")
        self.assertEqual(event["severity"], "critical")
        self.assertEqual(event["source"], "poll")
        self.assertIsNone(event["seq"])
        self.assertNotIn("dedup_key", event)

    def test_urgency_mapping(self):
        self.assertEqual(ev.make_event("x", "warning")["urgency"], "soon")
        self.assertEqual(ev.make_event("x", "notice")["urgency"], "routine")
        self.assertEqual(ev.make_event("x", "info")["urgency"], "low")

    def test_bad_severity(self):
        with self.assertRaises(ValueError):
            ev.make_event("x", "dire")


class TestDiffDetectorStatus(unittest.TestCase):
    def setUp(self):
        self.det = ev.DiffDetector()
        self.base = load_base()

    def test_first_snapshot_is_baseline(self):
        self.assertEqual(self.det.detect(self.base), [])

    def test_pause_toggle_fires_twice(self):
        # Regression: the bus used to swallow the second toggle because
        # the dedup key was the same; the detector must not key pause
        # events at all (it is edge-triggered, single source).
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["status"]["paused"] = False
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["pause"])
        self.assertEqual(found[0]["data"], {"paused": False})
        s3 = copy.deepcopy(s2)
        s3["status"]["paused"] = True
        found = self.det.detect(s3)
        self.assertEqual(types(found), ["pause"])
        self.assertEqual(found[0]["data"], {"paused": True})

    def test_no_event_without_change(self):
        self.det.detect(self.base)
        self.assertEqual(self.det.detect(copy.deepcopy(self.base)), [])

    def test_season_and_year(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["status"]["season_index"] = 1
        s2["status"]["season"] = "Summer"
        s2["status"]["year_tick"] = 100800
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["season_change"])
        self.assertEqual(found[0]["data"]["season"], "Summer")
        s3 = copy.deepcopy(s2)
        s3["status"]["year"] = 307
        found = self.det.detect(s3)
        self.assertEqual(types(found), ["year"])

    def test_mode_change(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["status"]["focus"] = "dwarfmode/ViewUnits"
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["mode"])


class TestDiffDetectorCitizens(unittest.TestCase):
    def setUp(self):
        self.det = ev.DiffDetector()
        self.base = load_base()

    def test_citizen_new_and_gone(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        new_citizen = copy.deepcopy(s2["units"]["citizens"][0])
        new_citizen["id"] = 9999
        new_citizen["name"] = "Bim Kereshtân"
        s2["units"]["citizens"].append(new_citizen)
        s2["units"]["citizen_count"] = 8
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["citizen_new"])
        self.assertEqual(found[0]["data"]["unit_id"], 9999)
        s3 = copy.deepcopy(s2)
        s3["units"]["citizens"] = [
            c for c in s3["units"]["citizens"] if c["id"] != 9999]
        found = self.det.detect(s3)
        self.assertEqual(types(found), ["citizen_gone"])
        self.assertEqual(found[0]["data"]["unit_id"], 9999)

    def test_threat(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["units"]["hostiles"].append(
            {"id": 88, "name": "Goblin thief", "race": "Goblin",
             "pos": [98, 102, 42]})
        s2["units"]["hostile_count"] = 1
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["threat"])
        self.assertEqual(found[0]["severity"], "critical")
        self.assertEqual(found[0]["data"]["unit_id"], 88)
        # Persists: no re-fire.
        self.assertEqual(self.det.detect(copy.deepcopy(s2)), [])


class TestDiffDetectorArrivals(unittest.TestCase):
    """New-arrival alerts (troll gap, 2026-11-26): a visitor in the
    caverns fired nothing — the watcher drops non-hostile
    UNIT_NEW_ACTIVE and the diff only covered citizens and hostiles.
    The diff now covers wildlife / visitors / livestock, and the
    baseline surfaces what is already here instead of silencing it.
    """

    def setUp(self):
        self.det = ev.DiffDetector()
        self.base = load_base()

    @staticmethod
    def _add_unit(state, key, **rec):
        state["units"].setdefault(key, []).append(rec)
        return state

    def _troll(self):
        return {"id": 5490, "name": "Troll", "race": "TROLL",
                "pos": [148, 65, 123], "kind": "visitor",
                "role": "visitor"}

    def test_visitor_arrival_fires_warning(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        self._add_unit(s2, "visitors", **self._troll())
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["new_arrival"])
        e = found[0]
        self.assertEqual(e["severity"], "warning")
        self.assertEqual(e["data"]["unit_id"], 5490)
        self.assertEqual(e["data"]["race"], "TROLL")
        self.assertEqual(e["data"]["kind"], "visitor")
        self.assertEqual(e["data"]["pos"], [148, 65, 123])
        self.assertFalse(e["data"]["at_baseline"])
        self.assertEqual(len(self.det.arrivals), 1)

    def test_wildlife_severity_by_distance(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        self._add_unit(s2, "wildlife", id=7001, name="Crundle",
                       race="CRUNDLE", pos=[120, 88, 174],
                       kind="wildlife", role="wild",
                       dist_nearest_citizen=50)
        found = self.det.detect(s2)
        self.assertEqual(found[0]["severity"], "info")
        s3 = copy.deepcopy(s2)
        self._add_unit(s3, "wildlife", id=7002, name="Crundle",
                       race="CRUNDLE", pos=[100, 97, 175],
                       kind="wildlife", role="wild",
                       dist_nearest_citizen=5)
        found = self.det.detect(s3)
        self.assertEqual(types(found), ["new_arrival"])
        self.assertEqual(found[0]["severity"], "warning")
        self.assertEqual(found[0]["data"]["dist_nearest_citizen"], 5)

    def test_livestock_arrival_is_info(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        self._add_unit(s2, "livestock", id=8001, name="Dog",
                       race="DOG", pos=[97, 97, 175],
                       kind="livestock", role="pet")
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["new_arrival"])
        self.assertEqual(found[0]["severity"], "info")

    def test_baseline_surfaces_present_units(self):
        # Units already here when monitoring starts are surfaced,
        # not silently baselined away — the agent has not seen them.
        s0 = copy.deepcopy(self.base)
        self._add_unit(s0, "visitors", **self._troll())
        self._add_unit(s0, "wildlife", id=7001, name="Crundle",
                       race="CRUNDLE", pos=[120, 88, 174],
                       kind="wildlife", role="wild",
                       dist_nearest_citizen=50)
        self._add_unit(s0, "livestock", id=8001, name="Dog",
                       race="DOG", pos=[97, 97, 175],
                       kind="livestock", role="pet")
        found = self.det.detect(s0)
        self.assertEqual(types(found), ["new_arrival"] * 3)
        self.assertTrue(all(e["data"]["at_baseline"] for e in found))
        self.assertEqual({e["data"]["kind"] for e in found},
                         {"visitor", "wildlife", "livestock"})
        self.assertNotIn("citizen_new", types(found))
        self.assertEqual(len(self.det.arrivals), 3)
        # No re-fire on a no-change second snapshot.
        self.assertEqual(self.det.detect(copy.deepcopy(s0)), [])

    def test_arrival_re_fires_after_leaving(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        self._add_unit(s2, "visitors", **self._troll())
        found = self.det.detect(s2)
        self.assertEqual(len(found), 1)
        key1 = found[0].get("dedup_key")
        # The troll leaves: no event (departures are silent; the
        # attention window expires instead).
        self.assertEqual(self.det.detect(copy.deepcopy(self.base)), [])
        # The troll returns: a fresh arrival with a fresh dedup key
        # (the bus drops keys it has seen, so a re-fire must re-key).
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["new_arrival"])
        self.assertNotEqual(found[0].get("dedup_key"), key1)


class TestDiffDetectorArrivalSeeding(unittest.TestCase):
    """LP-12: a daemon restart re-published all 13 present
    non-citizen units as new arrivals (events.jsonl seq 7827–7839,
    tick 156387, at_baseline True), each 5–7 times across history —
    the fresh detector's baseline knew nothing, and the bus dedup
    could not catch it (activation counter restarted at 1, fresh
    dedup keys). Seeding the detector with the ids a previous run
    already announced must suppress exactly those, and nothing else.
    The seed ids below are the real re-fired units.
    """

    # (unit id, kind) from the 2026-11-29 restart re-fire.
    KNOWN = [(5559, "wildlife"), (5619, "wildlife"),
             (5410, "visitor"), (5678, "visitor"),
             (2485, "visitor"),
             (5414, "livestock"), (5415, "livestock"),
             (5416, "livestock"), (5417, "livestock"),
             (5418, "livestock"), (5419, "livestock"),
             (5681, "livestock"), (5682, "livestock")]

    def setUp(self):
        self.base = load_base()

    @staticmethod
    def _add_unit(state, key, **rec):
        state["units"].setdefault(key, []).append(rec)
        return state

    _SECTION = {"wildlife": "wildlife", "visitor": "visitors",
                "livestock": "livestock"}

    def _state_with_known(self):
        s = copy.deepcopy(self.base)
        for uid, kind in self.KNOWN:
            self._add_unit(s, self._SECTION[kind],
                           id=uid, name="Known", race="KNOWN",
                           pos=[100, 100, 175], kind=kind,
                           role=kind)
        return s

    def test_seeded_ids_do_not_fire_on_first_poll(self):
        seed = {uid for uid, _ in self.KNOWN}
        det = ev.DiffDetector(known_arrival_ids=seed)
        self.assertEqual(det.known_arrival_ids, seed)
        found = det.detect(self._state_with_known())
        self.assertEqual(by_type(found, "new_arrival"), [])
        self.assertEqual(det.arrivals, [])

    def test_seeded_baseline_still_surfaces_genuinely_new_units(self):
        seed = {uid for uid, _ in self.KNOWN}
        det = ev.DiffDetector(known_arrival_ids=seed)
        s = self._state_with_known()
        self._add_unit(s, "visitors", id=9999, name="Stranger",
                       race="HUMAN", pos=[99, 99, 175],
                       kind="visitor", role="visitor")
        found = det.detect(s)
        self.assertEqual(types(found), ["new_arrival"])
        self.assertEqual(found[0]["data"]["unit_id"], 9999)
        self.assertTrue(found[0]["data"]["at_baseline"])

    def test_genuinely_new_unit_fires_after_baseline(self):
        det = ev.DiffDetector()
        det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        self._add_unit(s2, "visitors", id=9999, name="Stranger",
                       race="HUMAN", pos=[99, 99, 175],
                       kind="visitor", role="visitor")
        found = det.detect(s2)
        self.assertEqual(types(found), ["new_arrival"])
        self.assertEqual(found[0]["data"]["unit_id"], 9999)
        self.assertFalse(found[0]["data"]["at_baseline"])

    def test_baseline_reset_with_same_seed_emits_nothing(self):
        # Restart: a fresh detector, the same seed, the same state.
        seed = {uid for uid, _ in self.KNOWN}
        state = self._state_with_known()
        first = ev.DiffDetector(known_arrival_ids=seed)
        self.assertEqual(first.detect(copy.deepcopy(state)), [])
        restarted = ev.DiffDetector(known_arrival_ids=seed)
        self.assertEqual(restarted.detect(copy.deepcopy(state)), [])
        # And a second restart, from a frozenset seed: same result.
        restarted2 = ev.DiffDetector(
            known_arrival_ids=frozenset(seed))
        self.assertEqual(restarted2.detect(copy.deepcopy(state)), [])

    def test_seeded_id_absent_at_baseline_still_never_fires(self):
        # A known unit off-map at restart, back on a later poll:
        # already announced by a previous run, so not new.
        seed = {uid for uid, _ in self.KNOWN}
        det = ev.DiffDetector(known_arrival_ids=seed)
        self.assertEqual(det.detect(self.base), [])
        s2 = self._state_with_known()
        found = det.detect(s2)
        self.assertEqual(by_type(found, "new_arrival"), [])

    def test_malformed_seed_fails_loudly(self):
        # A seed that is not a set of ints is a bug, not a default:
        # every bad shape must raise, never silently behave as
        # unseeded (which would re-fire everything on restart).
        with self.assertRaises(TypeError):
            ev.DiffDetector(known_arrival_ids=[5559, 5410])
        with self.assertRaises(TypeError):
            ev.DiffDetector(known_arrival_ids=5559)
        with self.assertRaises(TypeError):
            ev.DiffDetector(known_arrival_ids="5559")
        with self.assertRaises(TypeError):
            ev.DiffDetector(known_arrival_ids={5559: True})
        with self.assertRaises(TypeError):
            ev.DiffDetector(known_arrival_ids={5559, "5410"})
        with self.assertRaises(TypeError):
            ev.DiffDetector(known_arrival_ids={5559, None})
        with self.assertRaises(TypeError):
            ev.DiffDetector(known_arrival_ids={5559, True})
        with self.assertRaises(TypeError):
            ev.DiffDetector(known_arrival_ids={5559, 5410.0})
        # None is the only non-set allowed: explicitly unseeded.
        ev.DiffDetector(known_arrival_ids=None)
        ev.DiffDetector()


class TestKnownArrivalIdsFromJournal(unittest.TestCase):
    """The daemon's seed source: the bus journal (events.jsonl) is
    the only durable record of announced arrivals — the Store's
    unit_history is per-citizen, and arrivals are non-citizens."""

    def _write_journal(self, directory, lines):
        path = Path(directory) / "events.jsonl"
        path.write_text("\n".join(lines) + "\n")
        return path

    def test_collects_new_arrival_ids(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._write_journal(d, [
                json.dumps({"seq": 1, "type": "daemon_started",
                            "data": {}}),
                json.dumps({"seq": 2, "type": "new_arrival",
                            "data": {"unit_id": 5559}}),
                json.dumps({"seq": 3, "type": "new_arrival",
                            "data": {"unit_id": 5559}}),
                json.dumps({"seq": 4, "type": "new_arrival",
                            "data": {"unit_id": 5410}}),
                json.dumps({"seq": 5, "type": "citizen_new",
                            "data": {"unit_id": 9999}}),
                json.dumps({"seq": 6, "type": "new_arrival",
                            "data": {"unit_id": "5414"}}),
                json.dumps({"seq": 7, "type": "new_arrival",
                            "data": {}}),
                json.dumps({"seq": 8, "type": "new_arrival"}),
                "{not json",
                "[1, 2, 3]",
            ])
            self.assertEqual(
                ev.known_arrival_ids_from_journal(path),
                {5559, 5410})

    def test_missing_journal_is_empty_seed(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(
                ev.known_arrival_ids_from_journal(
                    Path(d) / "events.jsonl"),
                set())


class TestDiffDetectorCaravans(unittest.TestCase):
    """R2-5 wiring: a caravan reaching the depot fires a ``caravan``
    event (the caravan briefing attaches to it); leaving fires a
    ``caravan_departed`` note. Edge-triggered — a caravan that
    stays at the depot does not re-fire."""

    def setUp(self):
        self.det = ev.DiffDetector()
        self.base = load_base()

    def _caravan(self, cid=1, state="at_depot"):
        return {"id": cid, "race": "Human",
                "civ_name": "The Kingdom of Men", "state": state,
                "state_raw": "TradeStateAtDepot",
                "time_remaining_ticks": 24000, "days_remaining": 20,
                "casualty": False, "hardship": False,
                "seized": False, "offended": False,
                "summary": "Human caravan from The Kingdom of Men "
                           "at the depot, 20 day(s) remaining"}

    def _with_caravans(self, state, cars):
        state["caravans"] = {"list": cars}
        return state

    def test_arrival_at_depot_fires_caravan(self):
        self.det.detect(self.base)
        s2 = self._with_caravans(copy.deepcopy(self.base),
                                 [self._caravan()])
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["caravan"])
        e = found[0]
        self.assertEqual(e["severity"], "notice")
        self.assertEqual(e["data"]["caravan"]["race"], "Human")
        self.assertEqual(e["data"]["caravan"]["id"], 1)
        self.assertIn("at the depot", e["data"]["summary"])

    def test_staying_at_depot_does_not_refire(self):
        self.det.detect(self.base)
        s2 = self._with_caravans(copy.deepcopy(self.base),
                                 [self._caravan()])
        self.assertEqual(types(self.det.detect(s2)), ["caravan"])
        # Same caravan, same state, next snapshot: nothing.
        self.assertEqual(self.det.detect(copy.deepcopy(s2)), [])

    def test_leaving_fires_departed(self):
        self.det.detect(self.base)
        s2 = self._with_caravans(copy.deepcopy(self.base),
                                 [self._caravan()])
        self.assertEqual(types(self.det.detect(s2)), ["caravan"])
        s3 = self._with_caravans(copy.deepcopy(self.base),
                                 [self._caravan(state="leaving")])
        found = self.det.detect(s3)
        self.assertEqual(types(found), ["caravan_departed"])
        self.assertEqual(found[0]["data"]["caravan"]["id"], 1)

    def test_no_caravans_section_fires_nothing(self):
        self.det.detect(self.base)
        self.assertEqual(self.det.detect(copy.deepcopy(self.base)), [])

    def test_approaching_does_not_fire(self):
        # A caravan still approaching is not an arrival yet.
        self.det.detect(self.base)
        s2 = self._with_caravans(copy.deepcopy(self.base),
                                 [self._caravan(state="approaching")])
        self.assertEqual(self.det.detect(s2), [])


class TestDiffDetectorDistress(unittest.TestCase):
    def setUp(self):
        self.det = ev.DiffDetector()
        self.base = load_base()

    def _with_citizen(self, **overrides):
        s2 = copy.deepcopy(self.base)
        c = s2["units"]["citizens"][0]
        for key, value in overrides.items():
            if key in ("hunger", "thirst", "sleepiness"):
                c["counters"][key] = value
            elif key == "stress_category":
                c["stress"]["category"] = value
            elif key == "stress_level":
                c["stress"]["level"] = value
            elif key == "wound_count":
                c["wound_count"] = value
                c["wounds"] = [{"id": i, "parts": 1}
                               for i in range(value)]
            else:
                c[key] = value
        return s2

    def test_below_thresholds_no_event(self):
        # Fixture hunger is 34,651-35,670: below the 50,000 starving
        # line, so the baseline emits nothing.
        self.det.detect(self.base)
        s2 = self._with_citizen(hunger=49_999, thirst=29_999,
                                sleepiness=59_999)
        self.assertEqual(self.det.detect(s2), [])

    def test_starving_warning_then_critical_then_rearm(self):
        self.det.detect(self.base)
        found = self.det.detect(self._with_citizen(hunger=51_000))
        distress = by_type(found, "dwarf_distress")
        self.assertEqual(len(distress), 1)
        self.assertEqual(distress[0]["data"]["kind"], "starving")
        self.assertEqual(distress[0]["severity"], "warning")
        # Severity rise re-fires.
        found = self.det.detect(self._with_citizen(hunger=71_000))
        distress = by_type(found, "dwarf_distress")
        self.assertEqual(len(distress), 1)
        self.assertEqual(distress[0]["severity"], "critical")
        # Clears below the line, then re-arms and fires again: the
        # bus must not swallow the second firing (activation counter).
        self.assertEqual(
            self.det.detect(self._with_citizen(hunger=40_000)), [])
        found = self.det.detect(self._with_citizen(hunger=51_000))
        distress = by_type(found, "dwarf_distress")
        self.assertEqual(len(distress), 1)
        self.assertEqual(distress[0]["severity"], "warning")

    def test_thirsty_and_exhausted(self):
        self.det.detect(self.base)
        found = self.det.detect(self._with_citizen(
            thirst=31_000, sleepiness=61_000))
        kinds = sorted(e["data"]["kind"] for e in
                       by_type(found, "dwarf_distress"))
        self.assertEqual(kinds, ["exhausted", "thirsty"])

    def test_stress_kinds(self):
        self.det.detect(self.base)
        found = self.det.detect(self._with_citizen(
            stress_category=1, stress_level=30_000))
        distress = by_type(found, "dwarf_distress")
        self.assertEqual([e["data"]["kind"] for e in distress],
                         ["unhappy"])
        found = self.det.detect(self._with_citizen(
            stress_category=0, stress_level=60_000))
        distress = by_type(found, "dwarf_distress")
        self.assertEqual([e["data"]["kind"] for e in distress],
                         ["tantrum_risk"])

    def test_wounded_and_count_change(self):
        self.det.detect(self.base)
        found = self.det.detect(self._with_citizen(wound_count=2))
        distress = by_type(found, "dwarf_distress")
        self.assertEqual(len(distress), 1)
        self.assertEqual(distress[0]["data"]["kind"], "wounded")
        # More wounds re-fire (same kind, new count).
        found = self.det.detect(self._with_citizen(wound_count=3))
        distress = by_type(found, "dwarf_distress")
        self.assertEqual(len(distress), 1)
        # Healed: clears, no event.
        self.assertEqual(
            self.det.detect(self._with_citizen(wound_count=0)), [])


class TestDiffDetectorJobsReportsStocks(unittest.TestCase):
    def setUp(self):
        self.det = ev.DiffDetector()
        self.base = load_base()

    def test_job_disappearance_is_vanishing(self):
        # M7: a unit job that vanishes with no cancels report in
        # the batch and no watcher completion for it is a silent
        # vanishing, NOT a completion — the old test encoded the
        # bug (every vanishing labelled job_completed, which
        # inflated the "completed" bucket and hid the 2026-12-02
        # 23:50–23:54 UTC brew vanishing: 31 brews + 1 barrel → 0
        # jobs, drink 32 → 52, no cancel text).
        s1 = copy.deepcopy(self.base)
        s1["jobs"]["list"] = [{"id": 7, "type": "FellTree",
                               "pos": [110, 98, 32]}]
        s1["jobs"]["count"] = 1
        s1["jobs"]["counts_by_type"] = [{"type": "FellTree", "count": 1}]
        self.det.detect(s1)
        found = self.det.detect(copy.deepcopy(self.base))
        self.assertEqual(by_type(found, "job_completed"), [])
        vanished = by_type(found, "job_vanished")
        self.assertEqual(len(vanished), 1)
        self.assertEqual(vanished[0]["data"]["job_type"], "FellTree")
        self.assertEqual(vanished[0]["data"]["count"], 1)

    def test_job_disappearance_with_cancels_is_not_completion(self):
        s1 = copy.deepcopy(self.base)
        s1["jobs"]["list"] = [{"id": 7, "type": "ConstructBuilding",
                               "pos": [100, 85, 42]}]
        s1["jobs"]["count"] = 1
        self.det.detect(s1)
        s2 = copy.deepcopy(self.base)
        s2["reports"]["announcements"] = list(
            self.base["reports"]["announcements"]) + [{
                "text": "Udil cancels Construct Building: "
                        "Needs building material",
                "year": 306, "time": 94000, "pos": [100, 85, 42]}]
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["job_cancelled"])
        self.assertEqual(found[0]["severity"], "warning")

    def test_manager_order_disappearance(self):
        # A vanished order with nothing left was fulfilled.
        s1 = copy.deepcopy(self.base)
        s1["jobs"]["manager_orders"] = [{
            "id": 1, "job_type": 123, "job_type_name": "MakeBarrel",
            "amount_left": 0, "amount_total": 5}]
        s1["jobs"]["manager_order_count"] = 1
        self.det.detect(s1)
        found = self.det.detect(copy.deepcopy(self.base))
        completed = by_type(found, "job_completed")
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0]["data"]["manager_order_id"], 1)
        self.assertEqual(completed[0]["data"]["job_type"], "MakeBarrel")

    def test_manager_order_removed_with_work_left(self):
        # Table 6 row 2: an order that vanishes with work remaining
        # was removed, not completed — it must not be reported as a
        # completion. (The old test encoded the bug: amount_left 5
        # expected job_completed.)
        s1 = copy.deepcopy(self.base)
        s1["jobs"]["manager_orders"] = [{
            "id": 1, "job_type": 123, "job_type_name": "MakeBarrel",
            "amount_left": 5, "amount_total": 5}]
        s1["jobs"]["manager_order_count"] = 1
        self.det.detect(s1)
        found = self.det.detect(copy.deepcopy(self.base))
        self.assertEqual(by_type(found, "job_completed"), [])
        removed = by_type(found, "order_removed")
        self.assertEqual(len(removed), 1)
        self.assertEqual(removed[0]["data"]["manager_order_id"], 1)
        self.assertEqual(removed[0]["data"]["amount_left"], 5)

    def test_lingering_cancel_leaves_vanishing_visible(self):
        # H9, M7: a 'cancels' report lingering in the last-20 tail
        # used to suppress every job_completed each poll until it
        # scrolled out. Only cancels that arrived in THIS batch
        # count — and since M7 the disappearance is a vanishing
        # either way (the old test encoded the bug: the
        # disappearance was labelled a completion).
        s1 = copy.deepcopy(self.base)
        s1["jobs"]["list"] = [{"id": 7, "type": "FellTree",
                               "pos": [110, 98, 32]}]
        s1["jobs"]["count"] = 1
        s1["reports"]["announcements"] = list(
            self.base["reports"]["announcements"]) + [{
                "text": "Udil cancels Fell Tree: Needs logs",
                "year": 306, "time": 94000, "pos": [110, 98, 32]}]
        self.det.detect(s1)
        # Same cancel still in the tail, but the job is now gone:
        # the cancel is old, so the disappearance is a vanishing,
        # not a completion and not a cancellation.
        s2 = copy.deepcopy(s1)
        s2["jobs"]["list"] = []
        s2["jobs"]["count"] = 0
        found = self.det.detect(s2)
        self.assertEqual(by_type(found, "job_completed"), [])
        self.assertEqual(by_type(found, "job_cancelled"), [])
        vanished = by_type(found, "job_vanished")
        self.assertEqual(len(vanished), 1)
        self.assertEqual(vanished[0]["data"]["job_type"], "FellTree")

    def test_new_report_and_no_refire(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["reports"]["announcements"] = list(
            self.base["reports"]["announcements"]) + [{
                "text": "Some migrants have arrived.",
                "year": 306, "time": 123590, "pos": None}]
        s2["reports"]["announcement_count"] = 7
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["report"])
        self.assertIn("migrants", found[0]["data"]["text"])
        # Same snapshot again: no re-fire.
        self.assertEqual(self.det.detect(copy.deepcopy(s2)), [])

    def test_new_report_carries_announcement_type(self):
        # The game's type rides the bus event with the text; the
        # text itself is unchanged.
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["reports"]["announcements"] = list(
            self.base["reports"]["announcements"]) + [{
                "text": "Some migrants have arrived.",
                "year": 306, "time": 123590, "pos": None,
                "announcement_type": "MIGRANT_ARRIVAL"}]
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["report"])
        self.assertEqual(found[0]["data"]["text"],
                         "Some migrants have arrived.")
        self.assertEqual(found[0]["data"]["announcement_type"],
                         "MIGRANT_ARRIVAL")

    def test_malformed_announcement_type_not_carried(self):
        # A number (the raw ``type`` field), a blank, a bool — none
        # of these is a type name, so nothing is carried and the
        # event still fires on the text alone.
        for bad in (270, "", "   ", True):
            det = ev.DiffDetector()
            det.detect(self.base)
            s2 = copy.deepcopy(self.base)
            s2["reports"]["announcements"] = list(
                self.base["reports"]["announcements"]) + [{
                    "text": "Some migrants have arrived.",
                    "year": 306, "time": 123590, "pos": None,
                    "announcement_type": bad}]
            found = det.detect(s2)
            self.assertEqual(types(found), ["report"])
            self.assertNotIn("announcement_type", found[0]["data"])

    def test_cancel_job_type_is_job_cancelled_without_cancels_text(self):
        # The game's CANCEL_JOB type classifies the cancellation
        # even when the text never says "cancels" — the old code
        # would have emitted a plain report for this row.
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["reports"]["announcements"] = list(
            self.base["reports"]["announcements"]) + [{
                "text": "Udil Construct Building: Needs logs",
                "year": 306, "time": 94000, "pos": [100, 85, 42],
                "announcement_type": "CANCEL_JOB"}]
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["job_cancelled"])
        self.assertEqual(found[0]["severity"], "warning")
        self.assertEqual(found[0]["data"]["announcement_type"],
                         "CANCEL_JOB")
        # Same text, no type: the substring fallback still says
        # report — the old behaviour is the floor.
        det2 = ev.DiffDetector()
        det2.detect(self.base)
        s3 = copy.deepcopy(self.base)
        s3["reports"]["announcements"] = list(
            self.base["reports"]["announcements"]) + [{
                "text": "Udil Construct Building: Needs logs",
                "year": 306, "time": 94000, "pos": [100, 85, 42]}]
        found2 = det2.detect(s3)
        self.assertEqual(types(found2), ["report"])
        self.assertNotIn("announcement_type", found2[0]["data"])

    def test_stock_low_warning_critical_rearm(self):
        self.det.detect(self.base)  # drink 39 / food 38: ok
        s2 = copy.deepcopy(self.base)
        s2["stocks"]["drink_units"] = 19
        found = self.det.detect(s2)
        low = by_type(found, "stock_low")
        self.assertEqual(len(low), 1)
        self.assertEqual(low[0]["data"], {
            "kind": "drink", "units": 19, "threshold": 20})
        self.assertEqual(low[0]["severity"], "warning")
        s3 = copy.deepcopy(s2)
        s3["stocks"]["drink_units"] = 4
        found = self.det.detect(s3)
        low = by_type(found, "stock_low")
        self.assertEqual(len(low), 1)
        self.assertEqual(low[0]["severity"], "critical")
        # Recovered, then low again: fires again.
        s4 = copy.deepcopy(s3)
        s4["stocks"]["drink_units"] = 30
        self.assertEqual(self.det.detect(s4), [])
        s5 = copy.deepcopy(s4)
        s5["stocks"]["drink_units"] = 12
        s5["stocks"]["food_units"] = 10
        found = self.det.detect(s5)
        low = by_type(found, "stock_low")
        self.assertEqual(sorted(e["data"]["kind"] for e in low),
                         ["drink", "food"])

    def test_mandate(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["mandates"] = [{"id": 3, "type": "MakeItem",
                           "amount": 2}]
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["mandate"])
        self.assertEqual(found[0]["severity"], "warning")
        self.assertEqual(self.det.detect(copy.deepcopy(s2)), [])


class TestDiffDetectorMoods(unittest.TestCase):
    """R2-17: a strange mood starting fires a strange_mood event."""

    def setUp(self):
        self.det = ev.DiffDetector()
        self.base = load_base()

    def _moody(self, state, uid=None):
        citizen = copy.deepcopy(state["units"]["citizens"][0])
        if uid is not None:
            citizen["id"] = uid
        citizen["mood"] = 0
        citizen["mood_name"] = "Fey"
        citizen["job"] = {"type": "StrangeMoodMason", "id": 77,
                          "pos": [10, 20, 130]}
        return citizen

    def test_mood_start_fires_once(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        moody = self._moody(s2)
        s2["units"]["citizens"][0] = moody
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["strange_mood"])
        event = found[0]
        self.assertEqual(event["severity"], "warning")
        self.assertEqual(event["data"]["dwarf_id"],
                         moody["id"])
        self.assertEqual(event["data"]["dwarf_name"],
                         moody["name"])
        self.assertEqual(event["data"]["mood_type"], "Fey")
        self.assertEqual(event["data"]["stage"], "at_workshop")
        self.assertEqual(event["dedup_key"],
                         f"strange_mood:{moody['id']}:1")
        # Persists: no re-fire. The start tick is recorded.
        self.assertEqual(self.det.detect(copy.deepcopy(s2)), [])
        self.assertEqual(
            self.det.mood_started[moody["id"]],
            s2["status"]["year_tick"])

    def test_mood_already_active_at_baseline_fires_nothing(self):
        s1 = copy.deepcopy(self.base)
        moody = self._moody(s1)
        s1["units"]["citizens"][0] = moody
        self.assertEqual(self.det.detect(s1), [])
        # Start tick unknown (None), never guessed from the
        # baseline tick.
        self.assertIsNone(self.det.mood_started[moody["id"]])
        # And a persisting mood still fires nothing.
        self.assertEqual(self.det.detect(copy.deepcopy(s1)), [])

    def test_mood_ending_clears_the_record(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        moody = self._moody(s2)
        s2["units"]["citizens"][0] = moody
        self.det.detect(s2)
        self.assertIn(moody["id"], self.det.mood_started)
        found = self.det.detect(copy.deepcopy(self.base))
        self.assertEqual(found, [])
        self.assertNotIn(moody["id"], self.det.mood_started)

    def test_second_mood_after_the_first_gets_a_fresh_key(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        first = self._moody(s2)
        s2["units"]["citizens"][0] = first
        self.det.detect(s2)
        s3 = copy.deepcopy(self.base)
        second = self._moody(s3, uid=first["id"] + 1)
        s3["units"]["citizens"][0] = second
        found = self.det.detect(s3)
        # The id swap also fires citizen_new / citizen_gone; the
        # mood event is what this test checks.
        moods = by_type(found, "strange_mood")
        self.assertEqual(len(moods), 1)
        self.assertEqual(moods[0]["data"]["dwarf_id"],
                         second["id"])
        self.assertEqual(moods[0]["dedup_key"],
                         f"strange_mood:{second['id']}:1")

    def test_announced_mood_fires_too(self):
        # Stage "announced" (mood set, no job yet) is still a mood
        # start: the workshop may not exist yet, which is exactly
        # when the planner must hear about it.
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        moody = self._moody(s2)
        moody["job"] = None
        s2["units"]["citizens"][0] = moody
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["strange_mood"])
        self.assertEqual(found[0]["data"]["stage"], "announced")


class TestDiffDetectorJustice(unittest.TestCase):
    """R2-16: a new crime / punishment / expiring mandate fires a
    justice event — edge-triggered, baseline fires nothing."""

    def setUp(self):
        self.det = ev.DiffDetector()
        self.base = load_base()

    def _crime(self, **over):
        crime = {"id": 1, "mode": 99, "criminal": 100, "victim": 101,
                 "flags": {"needs_trial": True, "sentenced": False},
                 "incident_id": 5, "witnesses": [{"witness_id": 102}]}
        crime.update(over)
        return crime

    def _punishment(self, **over):
        punishment = {"criminal": 100, "officer": 103, "beating": False,
                      "hammer_strikes": 0, "prison_counter": 1200,
                      "time_to_assign": 0, "chain": None,
                      "victims": [101]}
        punishment.update(over)
        return punishment

    def _justice(self, crimes=(), punishments=()):
        return {"justice_active": False, "crimes": list(crimes),
                "incidents": [], "punishments": list(punishments),
                "officers": {}, "guard": {"squad_count": 0}}

    def test_crime_fires_once(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["justice"] = self._justice(crimes=[self._crime()])
        found = self.det.detect(s2)
        crimes = by_type(found, "crime")
        self.assertEqual(len(crimes), 1)
        self.assertEqual(crimes[0]["severity"], "warning")
        self.assertEqual(crimes[0]["data"]["id"], 1)
        self.assertEqual(crimes[0]["data"]["mode"], 99)
        self.assertEqual(crimes[0]["dedup_key"], "crime:1")
        # Persists: no re-fire.
        self.assertEqual(self.det.detect(copy.deepcopy(s2)), [])

    def test_crime_at_baseline_fires_nothing(self):
        s1 = copy.deepcopy(self.base)
        s1["justice"] = self._justice(crimes=[self._crime()])
        self.assertEqual(self.det.detect(s1), [])

    def test_punishment_fires_once(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["justice"] = self._justice(
            punishments=[self._punishment()])
        found = self.det.detect(s2)
        punishments = by_type(found, "punishment")
        self.assertEqual(len(punishments), 1)
        self.assertEqual(punishments[0]["data"]["criminal"], 100)
        self.assertEqual(
            punishments[0]["dedup_key"],
            "punishment:100:103:0:1200")
        self.assertEqual(self.det.detect(copy.deepcopy(s2)), [])

    def test_mandate_crossing_into_expiry(self):
        mandate = {"id": 3, "mode": "Make", "item_type": "CHAIR",
                   "amount_total": 2, "amount_remaining": 1,
                   "timeout_counter": 100, "timeout_limit": 1000}
        s1 = copy.deepcopy(self.base)
        s1["mandates"] = [mandate]
        self.det.detect(s1)
        s2 = copy.deepcopy(s1)
        s2["mandates"] = [dict(mandate, timeout_counter=800)]
        found = self.det.detect(s2)
        expiring = by_type(found, "mandate_expiring")
        self.assertEqual(len(expiring), 1)
        self.assertEqual(expiring[0]["data"]["id"], 3)
        self.assertEqual(expiring[0]["dedup_key"],
                         "mandate_expiring:mandate:3")
        self.assertEqual(self.det.detect(copy.deepcopy(s2)), [])

    def test_crime_witness_announcement_is_early_warning(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        reports = s2.setdefault("reports", {})
        reports["announcements"] = [{
            "text": "Urist McTest has witnessed a theft.",
            "announcement_type": "CRIME_WITNESS_STOLEN",
            "year": 125, "time": 1000}]
        found = self.det.detect(s2)
        crimes = by_type(found, "crime")
        self.assertEqual(len(crimes), 1)
        self.assertTrue(crimes[0]["data"]["early_warning"])
        self.assertEqual(crimes[0]["data"]["announcement_type"],
                         "CRIME_WITNESS_STOLEN")
        # And a non-witness announcement fires no crime event.
        s3 = copy.deepcopy(self.base)
        s3.setdefault("reports", {})["announcements"] = [{
            "text": "A migrant wave has arrived.",
            "announcement_type": "NEW_MIGRANT_WAVE",
            "year": 125, "time": 1001}]
        found = self.det.detect(s3)
        self.assertEqual(by_type(found, "crime"), [])

    def test_malformed_justice_section_fires_nothing(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["justice"] = {"crimes": "nope"}
        self.assertEqual(self.det.detect(s2), [])

    def test_new_event_types_registered(self):
        for kind in ("crime", "punishment", "mandate_expiring"):
            self.assertIn(kind, ev.EVENT_TYPES)


class TestEventReadersMalformed(unittest.TestCase):
    """events.py section readers: a malformed section degrades to
    empty, never a raise. The detector runs every tick, so a crash
    here kills the tick, not just a section — the same
    defence-in-depth as the assembler _jobs hardening (the live
    collect never produces these shapes; jobs come from jobs.lua).
    """

    # (label, jobs value) — every shape _jobs/_orders must survive.
    JOBS_SHAPES = [
        ("non-dict str", "nope"),
        ("non-dict list", [1]),
        ("non-dict int", 5),
        ("non-dict None", None),
        ("list int", {"list": 5}),
        ("list str", {"list": "abc"}),
        ("list dict", {"list": {"a": 1}}),
        ("list None", {"list": None}),
        ("orders int", {"manager_orders": 5}),
        ("orders str", {"manager_orders": "x"}),
        ("orders dict", {"manager_orders": {"a": 1}}),
        ("orders None", {"manager_orders": None}),
        ("non-dict entries", {"list": ["x", None, 7],
                              "manager_orders": ["y", 3]}),
        ("unhashable ids", {"list": [{"id": [1], "type": "X"},
                                     {"id": {"a": 1}, "type": "Y"}],
                            "manager_orders": [{"id": [2]}]}),
    ]

    def test_jobs_and_orders_malformed_table(self):
        for label, jobs in self.JOBS_SHAPES:
            with self.subTest(label=label):
                self.assertEqual(ev._jobs({"jobs": jobs}), {})
                self.assertEqual(ev._orders({"jobs": jobs}), {})
        self.assertEqual(ev._jobs({}), {})
        self.assertEqual(ev._orders({}), {})

    def test_jobs_and_orders_happy_path_exact(self):
        # The guards must not change well-formed input: the
        # existing diff tests pin the events, this pins the
        # mappings themselves.
        state = {"jobs": {
            "list": [{"id": 7, "type": "FellTree"},
                     {"id": 8, "type": "BrewDrink"},
                     {"id": "x", "type": "FellTree"}],
            "manager_orders": [{"id": 1, "job_type_name": "MakeBarrel"},
                               {"id": 2, "job_type_name": "MakeBed"}]}}
        self.assertEqual(ev._jobs(state), {
            7: {"id": 7, "type": "FellTree"},
            8: {"id": 8, "type": "BrewDrink"},
            "x": {"id": "x", "type": "FellTree"}})
        self.assertEqual(ev._orders(state), {
            1: {"id": 1, "job_type_name": "MakeBarrel"},
            2: {"id": 2, "job_type_name": "MakeBed"}})

    # (label, patch) — every section the detector reads every tick.
    SECTION_PATCHES = [
        ("units non-dict", {"units": "x"}),
        ("citizens non-list", {"units": {"citizens": 5}}),
        ("citizens str", {"units": {"citizens": "ab"}}),
        ("hostiles non-list", {"units": {"hostiles": 5}}),
        ("wildlife non-list", {"units": {"wildlife": 5}}),
        ("status non-dict", {"status": "x"}),
        ("status list", {"status": [1]}),
        ("reports non-dict", {"reports": "x"}),
        ("announcements non-list", {"reports": {"announcements": 5}}),
        ("reports list str", {"reports": {"reports": "ab"}}),
        ("mandates non-list", {"mandates": 5}),
        ("mandates dict", {"mandates": {"a": 1}}),
        ("caravans non-dict", {"caravans": "x"}),
        ("caravans list non-list", {"caravans": {"list": 5}}),
        ("stocks non-dict", {"stocks": "x"}),
        ("stocks list", {"stocks": [1]}),
        ("jobs non-dict", {"jobs": "x"}),
        ("jobs list non-list", {"jobs": {"list": 5}}),
        ("orders non-list", {"jobs": {"manager_orders": 5}}),
    ]

    def _patched(self, patch):
        state = copy.deepcopy(load_base())
        state.update(copy.deepcopy(patch))
        return state

    def test_malformed_sections_never_raise_through_detect(self):
        for label, patch in self.SECTION_PATCHES:
            with self.subTest(label=label):
                # Malformed baseline: nothing fires.
                det = ev.DiffDetector()
                self.assertEqual(det.detect(self._patched(patch)), [])
                # Same malformed state again: still nothing, no
                # crash on any diff path.
                self.assertEqual(det.detect(self._patched(patch)), [])
                # Malformed state after a good baseline: degrades,
                # never raises (a jobs section that degrades to
                # empty reads as its jobs vanishing — that is the
                # degrade-to-empty discipline, not a crash).
                det2 = ev.DiffDetector()
                det2.detect(load_base())
                found = det2.detect(self._patched(patch))
                self.assertIsInstance(found, list)
                # And a good state after a malformed baseline:
                # the detector recovers.
                det3 = ev.DiffDetector()
                det3.detect(self._patched(patch))
                self.assertIsInstance(det3.detect(load_base()), list)

    def test_malformed_order_amount_left_never_raises(self):
        # A non-int amount_left cannot be compared with > 0: the
        # vanishing falls through to the completion branch rather
        # than killing the tick. A bool is not an amount either.
        for left in ("5", True):
            with self.subTest(left=left):
                det = ev.DiffDetector()
                s1 = copy.deepcopy(load_base())
                s1["jobs"]["manager_orders"] = [{
                    "id": 1, "job_type_name": "MakeBarrel",
                    "amount_left": left, "amount_total": 5}]
                det.detect(s1)
                found = det.detect(copy.deepcopy(load_base()))
                self.assertEqual(types(found), ["job_completed"])
                self.assertEqual(
                    found[0]["data"]["manager_order_id"], 1)

    def test_malformed_order_id_never_raises(self):
        # An order with an unhashable id is skipped by _orders,
        # so its vanishing fires nothing and raises nothing.
        det = ev.DiffDetector()
        s1 = copy.deepcopy(load_base())
        s1["jobs"]["manager_orders"] = [{
            "id": [1], "job_type_name": "MakeBarrel",
            "amount_left": 0, "amount_total": 5}]
        det.detect(s1)
        self.assertEqual(det.detect(copy.deepcopy(load_base())), [])

    def test_note_pause_with_malformed_prev_status(self):
        det = ev.DiffDetector()
        det._prev = {"status": "x"}
        found = det.note_pause(False)
        self.assertIsNotNone(found)
        self.assertEqual(found["data"], {"paused": False})
        self.assertEqual(det._prev, {"status": {"paused": False}})


class TestDistressPerValueCoercion(unittest.TestCase):
    """_distress_for per-value coercion: each bad value degrades
    only its own kind, never the citizen and never the tick.
    Bool is not an int; a str / float / None counter is not a
    counter; a non-dict counters / stress reads as empty."""

    def _citizen(self, **overrides):
        c = {"id": 1, "name": "Udil",
             "counters": {"hunger": 0, "thirst": 0, "sleepiness": 0},
             "stress": {"category": 3, "level": 0},
             "wound_count": 0, "mood_name": "none"}
        for key, value in overrides.items():
            if key in ("hunger", "thirst", "sleepiness"):
                c["counters"][key] = value
            elif key == "stress_category":
                c["stress"]["category"] = value
            elif key == "stress_level":
                c["stress"]["level"] = value
            else:
                c[key] = value
        return c

    # (label, citizen overrides, expected distress kinds)
    DISTRESS_SHAPES = [
        ("counters str", {"counters": "x"}, set()),
        ("counters list", {"counters": [1]}, set()),
        ("counters int", {"counters": 5}, set()),
        ("counters None", {"counters": None}, set()),
        ("hunger str", {"hunger": "60000"}, set()),
        ("hunger bool", {"hunger": True}, set()),
        ("hunger float", {"hunger": 60000.5}, set()),
        ("hunger NaN", {"hunger": float("nan")}, set()),
        ("hunger None", {"hunger": None}, set()),
        ("thirst str", {"thirst": "40000"}, set()),
        ("thirst bool", {"thirst": True}, set()),
        ("sleepiness str", {"sleepiness": "70000"}, set()),
        ("sleepiness bool", {"sleepiness": True}, set()),
        ("stress str", {"stress": "x"}, set()),
        ("stress list", {"stress": [0]}, set()),
        ("stress None", {"stress": None}, set()),
        ("category str 0", {"stress_category": "0"}, set()),
        ("category bool True", {"stress_category": True}, set()),
        ("category bool False", {"stress_category": False}, set()),
        ("category float 0", {"stress_category": 0.0}, set()),
        ("category 2", {"stress_category": 2}, set()),
        ("wound str", {"wound_count": "2"}, set()),
        ("wound bool", {"wound_count": True}, set()),
        ("wound float", {"wound_count": 2.5}, set()),
        ("wound None", {"wound_count": None}, set()),
        ("mood int", {"mood_name": 5}, set()),
        # Mixed: one bad value among good ones — the good ones
        # still read.
        ("bad hunger, good thirst",
         {"hunger": "60000", "thirst": 40000}, {"thirsty"}),
        ("bad thirst, good hunger + wounds",
         {"thirst": True, "hunger": 51000, "wound_count": 2},
         {"starving", "wounded"}),
        ("bad category, good hunger",
         {"stress_category": "0", "hunger": 71000}, {"starving"}),
        ("bad counters, good wounds",
         {"counters": "x", "wound_count": 1}, {"wounded"}),
        ("bad stress, good hunger",
         {"stress": "x", "hunger": 51000}, {"starving"}),
    ]

    def test_distress_malformed_table(self):
        for label, overrides, expected in self.DISTRESS_SHAPES:
            with self.subTest(label=label):
                self.assertEqual(
                    set(ev._distress_for(self._citizen(**overrides))),
                    expected)

    def test_distress_happy_path_exact(self):
        # The coercion must not change well-formed input: pin the
        # kinds, severities, and the wound detail.
        kinds = ev._distress_for(self._citizen(
            hunger=51000, thirst=31000, sleepiness=61000,
            stress_category=0, stress_level=60000, wound_count=2))
        self.assertEqual(sorted(kinds),
                         ["exhausted", "starving", "tantrum_risk",
                          "thirsty", "wounded"])
        self.assertEqual(kinds["starving"]["severity"], "warning")
        self.assertEqual(kinds["wounded"]["detail"], "2 wound(s)")
        self.assertEqual(kinds["tantrum_risk"]["detail"],
                         "stress level 60000 "
                         "(category 0, most stressed)")

    def test_malformed_distress_never_raises_through_detect(self):
        # One bad value among good citizens: the good citizen's
        # distress still fires, the bad one degrades silently.
        det = ev.DiffDetector()
        det.detect(load_base())
        s2 = copy.deepcopy(load_base())
        s2["units"]["citizens"][0]["counters"]["hunger"] = "60000"
        s2["units"]["citizens"][1]["counters"]["hunger"] = 51000
        found = det.detect(s2)
        distress = by_type(found, "dwarf_distress")
        self.assertEqual(len(distress), 1)
        self.assertEqual(distress[0]["data"]["unit_id"], 15197)
        self.assertEqual(distress[0]["data"]["kind"], "starving")

    def test_malformed_wound_count_no_flip_flop(self):
        # A malformed wound count reads as 0 at baseline AND at
        # diff time, so the stored count cannot flip-flop when the
        # shape alternates between ticks.
        det = ev.DiffDetector()
        s1 = copy.deepcopy(load_base())
        s1["units"]["citizens"][0]["wound_count"] = "3"
        det.detect(s1)
        s2 = copy.deepcopy(s1)
        s2["units"]["citizens"][0]["wound_count"] = 3
        found = det.detect(s2)
        distress = by_type(found, "dwarf_distress")
        self.assertEqual(len(distress), 1)
        self.assertEqual(distress[0]["data"]["kind"], "wounded")
        # Back to the malformed shape: reads as 0 again, clears
        # without an event.
        self.assertEqual(det.detect(copy.deepcopy(s1)), [])


class TestStockLevelsPerValueCoercion(unittest.TestCase):
    """_stock_levels / _diff_stocks per-value coercion: a malformed
    stock reads as "unknown" — never an invented shortage, never a
    false all-clear — and the diff skips that kind only, keeping
    the last known-good level."""

    # (label, stocks, items, expected levels)
    STOCK_SHAPES = [
        ("drink str", {"drink_units": "19", "food_units": 30,
                       "edible_raw_units": 30}, None,
         {"drink": "unknown", "food": "ok"}),
        ("drink bool", {"drink_units": True, "food_units": 30,
                        "edible_raw_units": 30}, None,
         {"drink": "unknown", "food": "ok"}),
        ("drink float", {"drink_units": 19.5, "food_units": 30,
                         "edible_raw_units": 30}, None,
         {"drink": "unknown", "food": "ok"}),
        ("drink None", {"drink_units": None, "food_units": 30,
                        "edible_raw_units": 30}, None,
         {"drink": "unknown", "food": "ok"}),
        ("drink missing", {"food_units": 30,
                           "edible_raw_units": 30}, None,
         {"drink": "unknown", "food": "ok"}),
        ("drink warning", {"drink_units": 19, "food_units": 30,
                           "edible_raw_units": 30}, None,
         {"drink": "warning", "food": "ok"}),
        ("drink critical", {"drink_units": 4, "food_units": 30,
                            "edible_raw_units": 30}, None,
         {"drink": "critical", "food": "ok"}),
        ("drink ok", {"drink_units": 30, "food_units": 30,
                      "edible_raw_units": 30}, None,
         {"drink": "ok", "food": "ok"}),
        ("food raw str + legacy str",
         {"drink_units": 30, "edible_raw_units": "2",
          "food_units": "300"}, None,
         {"drink": "ok", "food": "unknown"}),
        ("food raw bool + legacy bool",
         {"drink_units": 30, "edible_raw_units": True,
          "food_units": True}, None,
         {"drink": "ok", "food": "unknown"}),
        ("food raw float + legacy float",
         {"drink_units": 30, "edible_raw_units": 2.5,
          "food_units": 300.5}, None,
         {"drink": "ok", "food": "unknown"}),
        ("food keys missing",
         {"drink_units": 30}, None,
         {"drink": "ok", "food": "unknown"}),
        ("food raw critical",
         {"drink_units": 30, "edible_raw_units": 2,
          "food_units": 300}, None,
         {"drink": "ok", "food": "critical"}),
        # A malformed NEW key falls back to the legacy total (the
        # documented eat_now_units behaviour): the fallback is a
        # value, not a coercion failure.
        ("food raw str + legacy valid",
         {"drink_units": 30, "edible_raw_units": "2",
          "food_units": 300}, None,
         {"drink": "ok", "food": "ok"}),
        ("food raw bool + legacy warning",
         {"drink_units": 30, "edible_raw_units": True,
          "food_units": 10}, None,
         {"drink": "ok", "food": "warning"}),
        # Mixed: one bad kind, the other still levels.
        ("bad drink, critical food",
         {"drink_units": "4", "edible_raw_units": 2,
          "food_units": 300}, None,
         {"drink": "unknown", "food": "critical"}),
        ("bad food, warning drink",
         {"drink_units": 19, "edible_raw_units": "2",
          "food_units": "300"}, None,
         {"drink": "warning", "food": "unknown"}),
    ]

    def test_stock_levels_malformed_table(self):
        for label, stocks, items, expected in self.STOCK_SHAPES:
            with self.subTest(label=label):
                self.assertEqual(
                    ev.DiffDetector._stock_levels(stocks, items),
                    expected)

    def test_malformed_drink_no_false_alarm_state_survives(self):
        det = ev.DiffDetector()
        det.detect(load_base())  # drink 39 / food 38: ok
        s2 = copy.deepcopy(load_base())
        s2["stocks"]["drink_units"] = "4"
        self.assertEqual(det.detect(s2), [])
        # The last known-good level survived the malformed tick:
        # a good critical reading still fires, with the coerced
        # units (never the raw malformed value) in the event.
        s3 = copy.deepcopy(s2)
        s3["stocks"]["drink_units"] = 4
        found = det.detect(s3)
        low = by_type(found, "stock_low")
        self.assertEqual(len(low), 1)
        self.assertEqual(low[0]["data"],
                         {"kind": "drink", "units": 4, "threshold": 20})
        self.assertEqual(low[0]["severity"], "critical")

    def test_malformed_food_no_false_critical(self):
        # The old code turned an uncoercible food reading into 0
        # — an invented critical shortage. Now it is unknown.
        det = ev.DiffDetector()
        det.detect(load_base())
        s2 = copy.deepcopy(load_base())
        s2["stocks"]["edible_raw_units"] = "2"
        s2["stocks"]["food_units"] = "300"
        self.assertEqual(det.detect(s2), [])
        s3 = copy.deepcopy(s2)
        s3["stocks"]["edible_raw_units"] = 2
        s3["stocks"]["food_units"] = 300
        found = det.detect(s3)
        low = by_type(found, "stock_low")
        self.assertEqual(len(low), 1)
        self.assertEqual(low[0]["data"]["kind"], "food")
        self.assertEqual(low[0]["data"]["units"], 2)
        self.assertEqual(low[0]["severity"], "critical")

    def test_malformed_drink_does_not_block_food(self):
        det = ev.DiffDetector()
        det.detect(load_base())
        s2 = copy.deepcopy(load_base())
        s2["stocks"]["drink_units"] = "4"
        s2["stocks"]["edible_raw_units"] = 2
        found = det.detect(s2)
        low = by_type(found, "stock_low")
        self.assertEqual([e["data"]["kind"] for e in low], ["food"])

    def test_unknown_baseline_still_fires_on_good_reading(self):
        det = ev.DiffDetector()
        s1 = copy.deepcopy(load_base())
        s1["stocks"]["drink_units"] = "39"
        self.assertEqual(det.detect(s1), [])
        self.assertEqual(det._stock_state["drink"], "unknown")
        s2 = copy.deepcopy(s1)
        s2["stocks"]["drink_units"] = 4
        found = det.detect(s2)
        low = by_type(found, "stock_low")
        self.assertEqual(len(low), 1)
        self.assertEqual(low[0]["severity"], "critical")


class TestNeighbourValueCoercion(unittest.TestCase):
    """Neighbouring readers, same pattern: a bool is not an int
    wherever a value is trusted as one after its section passed
    the guard."""

    def test_wildlife_dist_bool_is_not_close(self):
        det = ev.DiffDetector()
        state = copy.deepcopy(load_base())
        state["units"]["wildlife"] = [{
            "id": 9001, "name": "Wolf", "race": "WOLF",
            "kind": "wildlife", "role": None, "pos": [1, 2, 3],
            "dist_nearest_citizen": True}]
        found = det.detect(state)
        arrival = by_type(found, "new_arrival")
        self.assertEqual(len(arrival), 1)
        self.assertEqual(arrival[0]["severity"], "info")
        self.assertNotIn("dist_nearest_citizen", arrival[0]["data"])

    def test_wildlife_dist_int_and_str(self):
        for dist, severity, carried in (
                (10, "warning", True), ("5", "info", False),
                (None, "info", False)):
            with self.subTest(dist=dist):
                det = ev.DiffDetector()
                state = copy.deepcopy(load_base())
                state["units"]["wildlife"] = [{
                    "id": 9001, "name": "Wolf", "race": "WOLF",
                    "kind": "wildlife", "role": None, "pos": [1, 2, 3],
                    "dist_nearest_citizen": dist}]
                found = det.detect(state)
                arrival = by_type(found, "new_arrival")
                self.assertEqual(len(arrival), 1)
                self.assertEqual(arrival[0]["severity"], severity)
                self.assertEqual(
                    "dist_nearest_citizen" in arrival[0]["data"],
                    carried)

    def test_caravan_bool_id_skipped_int_id_fires(self):
        for cid, expected in ((True, []), (5, ["caravan"])):
            with self.subTest(caravan_id=cid):
                det = ev.DiffDetector()
                s1 = copy.deepcopy(load_base())
                s1["caravans"] = {"list": []}
                det.detect(s1)
                s2 = copy.deepcopy(s1)
                s2["caravans"] = {"list": [{
                    "id": cid, "state": "at_depot",
                    "summary": "Traders at the depot"}]}
                self.assertEqual(types(det.detect(s2)), expected)

    def test_watcher_death_bool_uid_not_resolved(self):
        # A True uid is not unit 1: the resolver must not run.
        resolved = ev.watcher_record_to_event(
            {"kind": "UNIT_DEATH", "unit_id": True,
             "tick": 1, "year": 306},
            resolve_unit=lambda uid: {"name": "Udil", "citizen": True,
                                      "race": "DWARF", "pos": [1, 2, 3]})
        self.assertNotIn("name", resolved["data"])
        self.assertEqual(resolved["data"]["unit_id"], True)


class TestJobCancelNames(unittest.TestCase):
    """_job_cancel_names: the names one job record can cancel
    under — live display name first, reaction / type code as
    fallback, never a guess. Malformed records degrade to an
    empty set, never a raise."""

    def test_name_table(self):
        cases = [
            ({"id": 1, "type": "ConstructBuilding"},
             {"construct building"}),
            ({"id": 1, "type": "CustomReaction",
              "reaction": "BREW_DRINK_FROM_PLANT"},
             {"brew drink from plant"}),
            ({"id": 1, "type": "CustomReaction",
              "reaction": "BREW_DRINK_FROM_PLANT",
              "name": "Brew drink from plant"},
             {"brew drink from plant"}),
            ({"id": 1, "type": "CustomReaction"}, set()),
            ({"id": 1, "type": "CustomReaction",
              "name": "  Make wooden bed  "},
             {"make wooden bed"}),
            ({"id": 1}, set()),
            ({"id": 1, "type": 123}, set()),
            ({"id": 1, "type": "  "}, set()),
            (None, set()),
            ("not a job", set()),
            (7, set()),
        ]
        for job, expected in cases:
            with self.subTest(job=job):
                self.assertEqual(
                    cancel_names._job_cancel_names(job), expected)

    def test_cancel_names_job_equality_not_substring(self):
        self.assertFalse(cancel_names._cancel_names_job(
            "Udil cancels Brew drink from plant growth: x",
            {"brew drink from plant"}))
        self.assertTrue(cancel_names._cancel_names_job(
            "Udil cancels Brew drink from plant: x",
            {"brew drink from plant"}))
        self.assertFalse(cancel_names._cancel_names_job(
            "Udil cancels Drink: x", set()))


class TestDiffDetectorJobAccounting(unittest.TestCase):
    """M7: the detector tallies job appearances / disappearances
    at diff time, and a vanishing is a vanishing — never a
    completion unless the watcher corroborated it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        from dfagent_harness.store import Store
        self.store = Store(Path(self.tmp.name) / "world.db")
        self.det = ev.DiffDetector(accounting=self.store)
        self.base = load_base()

    def tearDown(self):
        self.tmp.cleanup()

    def _jobs_state(self, jobs):
        s = copy.deepcopy(self.base)
        s["jobs"]["list"] = jobs
        s["jobs"]["count"] = len(jobs)
        return s

    def _cancel_state(self, jobs, text, year=306, time=94000,
                      atype=None, state_year=None, state_tick=None):
        # The jobs have vanished and one cancellation report
        # arrived in the same batch. ``state_year`` / ``state_tick``
        # move the poll itself (year-boundary cases); the cancel
        # keeps its own (year, time).
        s = self._jobs_state(jobs)
        entry = {"text": text, "year": year, "time": time,
                 "pos": [100, 85, 42]}
        if atype is not None:
            entry["announcement_type"] = atype
        s["reports"]["announcements"] = list(
            self.base["reports"]["announcements"]) + [entry]
        if state_year is not None:
            s["status"]["year"] = state_year
        if state_tick is not None:
            s["status"]["year_tick"] = state_tick
        return s

    def test_vanishing_window_grounded_live(self):
        # Live observation, 2026-12-02 23:50–23:54 UTC (S1): Still
        # #5 brew x31 + Carpenters make_barrel x1 → 0 jobs, drink
        # 32 → 52 (~4–6 brews completed at 5 drink each), NO
        # cancel-text events in the journal after 23:50. The old
        # code called all 32 disappearances completions; M7 must
        # count them as vanished, and the window must reconcile
        # (queued = completed + cancelled + vanished).
        live = ([{"id": 1000 + i, "type": "BrewDrink"}
                 for i in range(31)]
                + [{"id": 2000, "type": "MakeBarrel"}])
        self.det.detect(self._jobs_state(live))
        found = self.det.detect(self._jobs_state([]))
        self.assertEqual(by_type(found, "job_completed"), [])
        vanished = by_type(found, "job_vanished")
        self.assertEqual(
            sorted((e["data"]["job_type"], e["data"]["count"])
                   for e in vanished),
            [("BrewDrink", 31), ("MakeBarrel", 1)])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["BrewDrink"],
                         {"queued": 31, "completed": 0,
                          "cancelled": 0, "vanished": 31})
        self.assertEqual(deltas["MakeBarrel"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 0, "vanished": 1})
        for key, d in deltas.items():
            self.assertEqual(
                d["queued"],
                d["completed"] + d["cancelled"] + d["vanished"],
                key)

    def test_watcher_completion_counts_as_completed(self):
        # The eventful drain runs before the diff in the same poll,
        # so note_completed (fed by the poller) corroborates the
        # vanishing: it counts as completed, with no job_vanished
        # event for that id.
        live = [{"id": 7, "type": "FellTree", "pos": [110, 98, 32]},
                {"id": 8, "type": "FellTree", "pos": [111, 98, 32]}]
        self.det.detect(self._jobs_state(live))
        self.det.note_completed([7])
        found = self.det.detect(self._jobs_state([]))
        vanished = by_type(found, "job_vanished")
        self.assertEqual(len(vanished), 1)
        self.assertEqual(vanished[0]["data"]["count"], 1)
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["FellTree"],
                         {"queued": 2, "completed": 1,
                          "cancelled": 0, "vanished": 1})

    def test_typed_completion_does_not_corroborate_other_type(self):
        # The mis-bucket (2026-12-07 live repro): a watcher
        # completion for id 7 as PlantSeeds, then a FellTree job
        # reuses id 7 and vanishes. The typed corroboration must
        # NOT count the FellTree vanishing as completed — it is a
        # different job that reused the id (a reload re-bases the
        # counter). The stale entry is dropped, so a later reuse
        # of the id also counts vanished.
        self.det.note_watcher_completions([{
            "type": "job_completed",
            "data": {"job_id": 7, "job_type": "PlantSeeds"}}])
        live = [{"id": 7, "type": "FellTree", "pos": [110, 98, 32]}]
        self.det.detect(self._jobs_state(live))
        found = self.det.detect(self._jobs_state([]))
        self.assertEqual(by_type(found, "job_completed"), [])
        vanished = by_type(found, "job_vanished")
        self.assertEqual(
            sorted((e["data"]["job_type"], e["data"]["count"])
                   for e in vanished),
            [("FellTree", 1)])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["FellTree"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 0, "vanished": 1})
        # No PlantSeeds row: the corroboration counted nothing
        # event-side (pre-baseline, unseeded).
        self.assertNotIn("PlantSeeds", deltas)
        for key, d in deltas.items():
            self.assertEqual(
                d["queued"],
                d["completed"] + d["cancelled"] + d["vanished"],
                key)
        # The stale entry was dropped on the mismatch: a second
        # FellTree job reusing id 7 also counts vanished.
        live2 = [{"id": 7, "type": "FellTree", "pos": [110, 98, 32]}]
        self.det.detect(self._jobs_state(live2))
        self.det.detect(self._jobs_state([]))
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["FellTree"],
                         {"queued": 2, "completed": 0,
                          "cancelled": 0, "vanished": 2})

    def test_typed_completion_corroborates_same_type(self):
        # The same-type case still corroborates: a watcher
        # completion for id 7 as FellTree, then a FellTree job 7
        # vanishes, counts completed. (The untyped form is pinned
        # by test_watcher_completion_counts_as_completed.)
        self.det.note_watcher_completions([{
            "type": "job_completed",
            "data": {"job_id": 7, "job_type": "FellTree"}}])
        live = [{"id": 7, "type": "FellTree", "pos": [110, 98, 32]}]
        self.det.detect(self._jobs_state(live))
        found = self.det.detect(self._jobs_state([]))
        self.assertEqual(by_type(found, "job_vanished"), [])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["FellTree"],
                         {"queued": 1, "completed": 1,
                          "cancelled": 0, "vanished": 0})

    def test_malformed_job_type_against_typed_and_untyped(self):
        # A vanishing job whose record carries a missing, blank,
        # or non-string type keys as "?" (or its str) — it must
        # never match a typed corroboration, but the untyped
        # (wildcard) note still corroborates it.
        cases = [
            ("missing type", {}, "?"),
            ("blank type", {"type": ""}, "?"),
            ("whitespace type", {"type": "   "}, "?"),
            ("null type", {"type": None}, "?"),
            ("non-string type", {"type": 5}, "5"),
        ]
        tmps = []

        def _state(jobs):
            s = copy.deepcopy(self.base)
            s["jobs"]["list"] = jobs
            s["jobs"]["count"] = len(jobs)
            return s

        try:
            for label, extra, key in cases:
                for note_kind, want in (("typed", "vanished"),
                                        ("untyped", "completed")):
                    with self.subTest(label=label, note=note_kind):
                        tmp = tempfile.TemporaryDirectory()
                        tmps.append(tmp)
                        from dfagent_harness.store import Store
                        store = Store(Path(tmp.name) / "world.db")
                        det = ev.DiffDetector(accounting=store)
                        job = {"id": 7, "pos": [110, 98, 32]}
                        job.update(extra)

                        if note_kind == "typed":
                            det.note_watcher_completions([{
                                "type": "job_completed",
                                "data": {"job_id": 7,
                                         "job_type": "PlantSeeds"}}])
                        det.detect(_state([job]))
                        if note_kind == "untyped":
                            det.note_completed([7])
                        det.detect(_state([]))
                        deltas = store.take_job_accounting(
                            [], consume=False)
                        done = {"completed": 1, "cancelled": 0,
                                "vanished": 0} if want == "completed" \
                            else {"completed": 0, "cancelled": 0,
                                  "vanished": 1}
                        self.assertEqual(
                            deltas[key],
                            {"queued": 1, **done})
        finally:
            for tmp in tmps:
                tmp.cleanup()

    def test_vanishing_with_cancels_counts_as_cancelled(self):
        live = [{"id": 7, "type": "ConstructBuilding",
                 "pos": [100, 85, 42]}]
        self.det.detect(self._jobs_state(live))
        s2 = self._jobs_state([])
        s2["reports"]["announcements"] = list(
            self.base["reports"]["announcements"]) + [{
                "text": "Udil cancels Construct Building: "
                        "Needs building material",
                "year": 306, "time": 94000, "pos": [100, 85, 42]}]
        found = self.det.detect(s2)
        self.assertEqual(by_type(found, "job_vanished"), [])
        self.assertEqual(len(by_type(found, "job_cancelled")), 1)
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["ConstructBuilding"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 1, "vanished": 0})

    def test_unrelated_vanishing_with_cancels_counts_as_vanished(self):
        # GLM Tier 1: one cancel attributes ONLY the job it names.
        # A FellTree vanishing in the same batch as a Construct
        # Building cancel is a vanishing, not a cancellation — the
        # old batch-wide bool counted it cancelled.
        live = [{"id": 7, "type": "FellTree",
                 "pos": [110, 98, 32]},
                {"id": 8, "type": "ConstructBuilding",
                 "pos": [100, 85, 42]}]
        self.det.detect(self._jobs_state(live))
        s2 = self._jobs_state([])
        s2["reports"]["announcements"] = list(
            self.base["reports"]["announcements"]) + [{
                "text": "Udil cancels Construct Building: "
                        "Needs building material",
                "year": 306, "time": 94000, "pos": [100, 85, 42]}]
        found = self.det.detect(s2)
        vanished = by_type(found, "job_vanished")
        self.assertEqual(len(vanished), 1)
        self.assertEqual(vanished[0]["data"]["job_type"], "FellTree")
        self.assertEqual(len(by_type(found, "job_cancelled")), 1)
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["FellTree"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 0, "vanished": 1})
        self.assertEqual(deltas["ConstructBuilding"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 1, "vanished": 0})

    def test_cancel_names_reaction_job_by_display_name(self):
        # A CustomReaction cancels under the reaction's display
        # name, not "CustomReaction": the announcement prints the
        # full live name ("Brew drink from plant", verified live
        # 2026-12-05), which matches BREW_DRINK_FROM_PLANT by the
        # merged equality rule (d10f437) — GLM's prefix match is
        # dropped with its attribution, so the fixture uses the
        # full name, not the "Brew Drink" prefix.
        live = [{"id": 9, "type": "CustomReaction",
                 "reaction": "BREW_DRINK_FROM_PLANT",
                 "pos": [100, 85, 42]}]
        self.det.detect(self._jobs_state(live))
        s2 = self._jobs_state([])
        s2["reports"]["announcements"] = list(
            self.base["reports"]["announcements"]) + [{
                "text": "Urist cancels Brew drink from plant: No empty barrel",
                "year": 306, "time": 94000, "pos": [100, 85, 42]}]
        found = self.det.detect(s2)
        self.assertEqual(by_type(found, "job_vanished"), [])
        self.assertEqual(len(by_type(found, "job_cancelled")), 1)
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["CustomReaction"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 1, "vanished": 0})

    def test_nameless_cancel_attributes_nothing(self):
        # A CANCEL_JOB-typed report whose text never says "cancels"
        # names no job: the vanishing is a vanishing (the
        # job_cancelled event still fires from _diff_reports).
        live = [{"id": 7, "type": "FellTree",
                 "pos": [110, 98, 32]}]
        self.det.detect(self._jobs_state(live))
        s2 = self._jobs_state([])
        s2["reports"]["announcements"] = list(
            self.base["reports"]["announcements"]) + [{
                "text": "Something went wrong at the workshop",
                "year": 306, "time": 94000, "pos": [110, 98, 32],
                "announcement_type": "CANCEL_JOB"}]
        found = self.det.detect(s2)
        vanished = by_type(found, "job_vanished")
        self.assertEqual(len(vanished), 1)
        self.assertEqual(vanished[0]["data"]["job_type"], "FellTree")
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["FellTree"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 0, "vanished": 1})

    def test_corroborated_completion_beats_unrelated_cancel(self):
        # Cancels-reorder: a watcher-corroborated completion
        # counts completed even when an unrelated cancel report
        # arrives in the same batch. The old batch-wide
        # cancels-first order mislabelled it
        # cancelled (PrepareMeal windows, 2026-12-04: watcher
        # completions 99/145 vs accounting completed +63/+100,
        # ZERO "Prepare Meal" cancel reports). The unrelated
        # ConstructBuilding vanishing still counts cancelled,
        # and the cancel report still fires its own event.
        live = [{"id": 540, "type": "PrepareMeal"},
                {"id": 7, "type": "ConstructBuilding",
                 "pos": [100, 85, 42]}]
        self.det.detect(self._jobs_state(live))
        self.det.note_completed([540])
        s2 = self._jobs_state([])
        s2["reports"]["announcements"] = list(
            self.base["reports"]["announcements"]) + [{
                "text": "Udil cancels Construct Building: "
                        "Needs building material",
                "year": 306, "time": 94000, "pos": [100, 85, 42]}]
        found = self.det.detect(s2)
        self.assertEqual(by_type(found, "job_vanished"), [])
        self.assertEqual(len(by_type(found, "job_cancelled")), 1)
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["PrepareMeal"],
                         {"queued": 1, "completed": 1,
                          "cancelled": 0, "vanished": 0})
        self.assertEqual(deltas["ConstructBuilding"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 1, "vanished": 0})

    def test_unrelated_cancel_does_not_cancel_brew(self):
        # The misattribution this track fixes: the old batch-wide
        # heuristic counted EVERY uncorroborated vanishing
        # cancelled whenever ANY cancel arrived in the batch. A
        # brew vanishing beside an unrelated Drink cancel is a
        # vanishing — the cancel still fires its own job_cancelled
        # event (the feed is unchanged), but the accounting must
        # not relabel the brew.
        brew = [{"id": 7, "type": "CustomReaction",
                 "reaction": "BREW_DRINK_FROM_PLANT",
                 "name": "Brew drink from plant"}]
        self.det.detect(self._jobs_state(brew))
        found = self.det.detect(self._cancel_state(
            [], "Minkot cancels Drink: No drink available"))
        self.assertEqual(len(by_type(found, "job_cancelled")), 1)
        vanished = by_type(found, "job_vanished")
        self.assertEqual(len(vanished), 1)
        self.assertEqual(vanished[0]["data"]["job_type"],
                         "CustomReaction")
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["CustomReaction"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 0, "vanished": 1})

    def test_cancel_after_year_boundary_only_names_its_job(self):
        # Year-boundary wrap: the cancel is year 243, time 400000;
        # the poll is year 244, year_tick 5000. Time alone would
        # rank the cancel "after" the poll; the (year, time) pair
        # puts it before — and either way it attributes only to
        # the job it names (Construct Building), never to the
        # brew vanishing in the same batch.
        brew = [{"id": 7, "type": "CustomReaction",
                 "reaction": "BREW_DRINK_FROM_PLANT",
                 "name": "Brew drink from plant"}]
        self.det.detect(self._jobs_state(brew))
        found = self.det.detect(self._cancel_state(
            [], "Udil cancels Construct Building: "
                "Needs building material",
            year=243, time=400000, state_year=244, state_tick=5000))
        self.assertEqual(len(by_type(found, "job_cancelled")), 1)
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["CustomReaction"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 0, "vanished": 1})

    def test_cancel_naming_brew_live_name_counts_cancelled(self):
        brew = [{"id": 7, "type": "CustomReaction",
                 "reaction": "BREW_DRINK_FROM_PLANT",
                 "name": "Brew drink from plant"}]
        self.det.detect(self._jobs_state(brew))
        found = self.det.detect(self._cancel_state(
            [], "Udil cancels Brew drink from plant: "
                "Needs unrotten DRINK_MAT-producing plants"))
        self.assertEqual(by_type(found, "job_vanished"), [])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["CustomReaction"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 1, "vanished": 0})

    def test_cancel_naming_brew_reaction_fallback_counts_cancelled(
            self):
        # No live name on the record: the reaction code derives
        # "brew drink from plant", which the cancel names.
        brew = [{"id": 7, "type": "CustomReaction",
                 "reaction": "BREW_DRINK_FROM_PLANT"}]
        self.det.detect(self._jobs_state(brew))
        found = self.det.detect(self._cancel_state(
            [], "Udil cancels Brew drink from plant: "
                "Needs unrotten DRINK_MAT-producing plants"))
        self.assertEqual(by_type(found, "job_vanished"), [])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["CustomReaction"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 1, "vanished": 0})

    def test_growth_brew_cancel_is_not_brew_cancel(self):
        # Substring is a non-match: "brew drink from plant" is a
        # substring of "brew drink from plant growth", and a
        # growth brew's cancellation is not this brew's failure.
        brew = [{"id": 7, "type": "CustomReaction",
                 "reaction": "BREW_DRINK_FROM_PLANT",
                 "name": "Brew drink from plant"}]
        self.det.detect(self._jobs_state(brew))
        self.det.detect(self._cancel_state(
            [], "Udil cancels Brew drink from plant growth: "
                "Needs unrotten DRINK_MAT-producing plants"))
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["CustomReaction"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 0, "vanished": 1})

    def test_two_vanished_jobs_only_named_one_cancelled(self):
        live = [{"id": 7, "type": "CustomReaction",
                 "reaction": "BREW_DRINK_FROM_PLANT",
                 "name": "Brew drink from plant"},
                {"id": 8, "type": "ConstructBuilding",
                 "pos": [100, 85, 42]}]
        self.det.detect(self._jobs_state(live))
        found = self.det.detect(self._cancel_state(
            [], "Udil cancels Construct Building: "
                "Needs building material"))
        vanished = by_type(found, "job_vanished")
        self.assertEqual(
            [(e["data"]["job_type"], e["data"]["count"])
             for e in vanished],
            [("CustomReaction", 1)])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["CustomReaction"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 0, "vanished": 1})
        self.assertEqual(deltas["ConstructBuilding"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 1, "vanished": 0})

    def test_malformed_cancel_falls_back_to_substring(self):
        # A CANCEL_JOB report with no parseable "cancels <Name>:"
        # segment names no job — the fallback is a substring
        # match on the whole text, the way the brew-cancel track
        # did it: a malformed same-job cancel still counts as a
        # cancellation instead of a silent vanishing, and a
        # malformed cancel naming no vanishing job counts as
        # nothing (the other job still vanishes).
        live = [{"id": 7, "type": "CustomReaction",
                 "reaction": "BREW_DRINK_FROM_PLANT",
                 "name": "Brew drink from plant"},
                {"id": 8, "type": "ConstructBuilding",
                 "pos": [100, 85, 42]}]
        self.det.detect(self._jobs_state(live))
        found = self.det.detect(self._cancel_state(
            [], "Brew drink from plant - no unrotten plants",
            atype="CANCEL_JOB"))
        self.assertEqual(len(by_type(found, "job_cancelled")), 1)
        vanished = by_type(found, "job_vanished")
        self.assertEqual(
            [(e["data"]["job_type"], e["data"]["count"])
             for e in vanished],
            [("ConstructBuilding", 1)])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["CustomReaction"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 1, "vanished": 0})
        self.assertEqual(deltas["ConstructBuilding"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 0, "vanished": 1})

    def test_malformed_cancel_naming_no_job_counts_vanished(self):
        brew = [{"id": 7, "type": "CustomReaction",
                 "reaction": "BREW_DRINK_FROM_PLANT",
                 "name": "Brew drink from plant"}]
        self.det.detect(self._jobs_state(brew))
        self.det.detect(self._cancel_state(
            [], "Something went wrong at the workshop",
            atype="CANCEL_JOB"))
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["CustomReaction"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 0, "vanished": 1})

    def test_baseline_seeds_once_across_restart(self):
        # A daemon restart mid-window must not double-count the
        # jobs still live: the seed inserts only types with no row
        # yet. A fresh detector on the same Store is a restart.
        live = [{"id": 7, "type": "FellTree"},
                {"id": 8, "type": "FellTree"}]
        self.det.detect(self._jobs_state(live))
        restarted = ev.DiffDetector(accounting=self.store)
        restarted.detect(self._jobs_state(live))
        deltas = self.store.take_job_accounting(["FellTree"],
                                                consume=False)
        # Live queue non-empty: nothing renders, but the queued
        # count must be 2, not 4.
        self.assertEqual(deltas, {})
        rows = self.store.conn.execute(
            "SELECT queued FROM job_accounting "
            "WHERE job_type='FellTree'").fetchone()
        self.assertEqual(rows[0], 2)

    def test_malformed_job_records_never_raise(self):
        weird = [{"id": 7}, {"id": 8, "type": None},
                 {"id": 9, "type": 123},
                 {"id": 10, "type": "  "},
                 {"id": "x", "type": "FellTree"},
                 "not a job", None]
        self.det.detect(self._jobs_state(weird))
        found = self.det.detect(self._jobs_state([]))
        # The non-dict rows never enter _jobs, so five rows
        # vanish: three "?" (no type / None / blank), one "123"
        # (an int type coerced), one FellTree (a string id is
        # still a job id to the diff — only the tally key cares
        # about the type).
        vanished = by_type(found, "job_vanished")
        self.assertEqual(
            sorted((e["data"]["job_type"], e["data"]["count"])
                   for e in vanished),
            [("123", 1), ("?", 3), ("FellTree", 1)])
        self.assertEqual(by_type(found, "job_completed"), [])
        # note_completed with junk never raises.
        self.det.note_completed([None, "x", True, 7.5])
        self.det.note_completed(None)
        self.det.note_completed(7)

    def test_preparemeal_540_window_reconciles(self):
        # Live gap, S3 2026-12-03: PrepareMeal job 540 was queued
        # by decision 22 at tick 59496 and completed per the
        # watcher at tick 62234, but accounting never saw it — the
        # only detector samples were the tick-59496 collect (jobs
        # 354, 355 live; 540 not yet created) and the tick-63010
        # collect (all three gone). A post-tick sample of the
        # batch-end state — 355 and 540 live, 354 already
        # completed mid-tick (its completion drained first, so it
        # corroborates) — must count 540 queued and 354 completed,
        # and the window must reconcile once all three leave.
        live = [{"id": 354, "type": "PrepareMeal"},
                {"id": 355, "type": "PrepareMeal"}]
        self.det.detect(self._jobs_state(live))
        self.det.note_completed([354])
        batch = [{"id": 355, "type": "PrepareMeal"},
                 {"id": 540, "type": "PrepareMeal"}]
        found = self.det.detect(self._jobs_state(batch))
        self.assertEqual(by_type(found, "job_completed"), [])
        self.assertEqual(by_type(found, "job_vanished"), [])
        self.det.note_completed([355, 540])
        found = self.det.detect(self._jobs_state([]))
        self.assertEqual(by_type(found, "job_completed"), [])
        self.assertEqual(by_type(found, "job_vanished"), [])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["PrepareMeal"],
                         {"queued": 3, "completed": 3,
                          "cancelled": 0, "vanished": 0})
        for key, d in deltas.items():
            self.assertEqual(
                d["queued"],
                d["completed"] + d["cancelled"] + d["vanished"],
                key)

    def test_no_accounting_sink_changes_nothing(self):
        # Without a sink the detector still emits job_vanished for
        # an uncorroborated vanishing (the event shape is the fix),
        # it just records no tallies.
        det = ev.DiffDetector()
        det.detect(self._jobs_state(
            [{"id": 7, "type": "FellTree"}]))
        found = det.detect(self._jobs_state([]))
        self.assertEqual(by_type(found, "job_completed"), [])
        self.assertEqual(len(by_type(found, "job_vanished")), 1)

    # -- event-driven accounting: jobs that live and die between
    # samples (M7 residual) --------------------------------------
    def _completion(self, job_id, job_type):
        return ev.make_event(
            "job_completed", "info",
            {"job_id": job_id, "job_type": job_type},
            source="eventful")

    def test_drink2_eat_sleep_between_samples(self):
        # Live gap, S3 year 332 (finding §Q3): Drink2 225 watcher
        # completions vs 55 counted (~76% dropped), Eat 98 vs 30
        # (~69%), Sleep 81 vs 52 (~36%). These jobs live a few
        # hundred ticks — created and completed entirely between
        # planner ticks — so no sample ever sees them. A watcher
        # completion for an id in no sample must count queued +
        # completed together, and the window must reconcile.
        self.det.detect(self._jobs_state([]))
        completions = (
            [self._completion(9000 + i, "Drink2") for i in range(5)]
            + [self._completion(9100 + i, "Eat") for i in range(3)]
            + [self._completion(9200 + i, "Sleep") for i in range(2)])
        self.det.note_watcher_completions(completions)
        found = self.det.detect(self._jobs_state([]))
        self.assertEqual(by_type(found, "job_vanished"), [])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["Drink2"],
                         {"queued": 5, "completed": 5,
                          "cancelled": 0, "vanished": 0})
        self.assertEqual(deltas["Eat"],
                         {"queued": 3, "completed": 3,
                          "cancelled": 0, "vanished": 0})
        self.assertEqual(deltas["Sleep"],
                         {"queued": 2, "completed": 2,
                          "cancelled": 0, "vanished": 0})
        for key, d in deltas.items():
            self.assertEqual(
                d["queued"],
                d["completed"] + d["cancelled"] + d["vanished"],
                key)

    def test_event_counted_job_not_double_counted_by_diff(self):
        # Dedup, both directions. A duplicate drain counts once.
        # And if the completed job is still listed when the next
        # collect walks it (completion fired before the list
        # dropped it), the diff must not count queued again on
        # appearance, nor an outcome again on vanishing.
        self.det.detect(self._jobs_state([]))
        evt = self._completion(42, "Drink2")
        self.det.note_watcher_completions([evt])
        self.det.note_watcher_completions([evt])
        self.det.detect(self._jobs_state(
            [{"id": 42, "type": "Drink2"}]))
        found = self.det.detect(self._jobs_state([]))
        self.assertEqual(by_type(found, "job_vanished"), [])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["Drink2"],
                         {"queued": 1, "completed": 1,
                          "cancelled": 0, "vanished": 0})

    def test_preparemeal_540_via_event_path(self):
        # The 540 shape with NO post-tick sample: baseline
        # {354, 355}, 540 created and completed between samples,
        # 354/355 completed too. The event path alone must close
        # the window at 3 queued / 3 completed.
        live = [{"id": 354, "type": "PrepareMeal"},
                {"id": 355, "type": "PrepareMeal"}]
        self.det.detect(self._jobs_state(live))
        self.det.note_watcher_completions([
            self._completion(354, "PrepareMeal"),
            self._completion(355, "PrepareMeal"),
            self._completion(540, "PrepareMeal")])
        found = self.det.detect(self._jobs_state([]))
        self.assertEqual(by_type(found, "job_vanished"), [])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["PrepareMeal"],
                         {"queued": 3, "completed": 3,
                          "cancelled": 0, "vanished": 0})

    def test_watcher_completions_flush_in_one_batch(self):
        # The stall fix (2026-12-04 scratch retry): N completions
        # must cost the sink ONE batch call, not N per-event pairs
        # (a 9,102-completion replay cost ~18,000 commits and
        # stalled the daemon for 12+ minutes). A counting sink
        # records every call it receives.
        calls = []

        class BatchSink:
            def __init__(self, store):
                self.store = store

            def record_job_completions(self, counts):
                calls.append(dict(counts))
                return self.store.record_job_completions(counts)

            def record_job_queued(self, *args, **kwargs):
                calls.append(("queued",) + args)
                return self.store.record_job_queued(*args, **kwargs)

            def record_job_outcome(self, *args, **kwargs):
                calls.append(("outcome",) + args)
                return self.store.record_job_outcome(*args, **kwargs)

        det = ev.DiffDetector(accounting=BatchSink(self.store))
        det.detect(self._jobs_state([]))
        det.note_watcher_completions(
            [self._completion(9000 + i, "Drink2") for i in range(5)]
            + [self._completion(9100 + i, "Eat") for i in range(3)]
            # A duplicate inside the same batch counts once.
            + [self._completion(9000, "Drink2")])
        self.assertEqual(calls, [{"Drink2": 5, "Eat": 3}])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["Drink2"],
                         {"queued": 5, "completed": 5,
                          "cancelled": 0, "vanished": 0})
        self.assertEqual(deltas["Eat"],
                         {"queued": 3, "completed": 3,
                          "cancelled": 0, "vanished": 0})

    def test_watcher_completions_fall_back_without_batch(self):
        # A sink with only the per-event pair still counts exactly
        # as before (old sinks, test doubles).
        calls = []

        class PairSink:
            def __init__(self, store):
                self.store = store

            def record_job_queued(self, job_type, n=1):
                calls.append(("queued", job_type, n))
                return self.store.record_job_queued(job_type, n)

            def record_job_outcome(self, job_type, kind):
                calls.append(("outcome", job_type, kind))
                return self.store.record_job_outcome(job_type, kind)

        det = ev.DiffDetector(accounting=PairSink(self.store))
        det.detect(self._jobs_state([]))
        det.note_watcher_completions([self._completion(42, "Drink2")])
        self.assertEqual(calls, [("queued", "Drink2", 1),
                                 ("outcome", "Drink2", "completed")])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["Drink2"],
                         {"queued": 1, "completed": 1,
                          "cancelled": 0, "vanished": 0})

    def test_watcher_completions_batch_failure_remembers_nothing(self):
        # A failed flush must not raise and must not remember any
        # id — the diff path may still see the job (it vanishes,
        # uncorroborated, instead of being silently consumed as
        # already-counted).
        class FailingSink:
            def record_job_completions(self, counts):
                raise RuntimeError("boom")

        det = ev.DiffDetector(accounting=FailingSink())
        det.detect(self._jobs_state([]))
        det.note_watcher_completions([self._completion(42, "Drink2")])
        det.detect(self._jobs_state([{"id": 42, "type": "Drink2"}]))
        found = det.detect(self._jobs_state([]))
        self.assertEqual(len(by_type(found, "job_vanished")), 1)

    def test_event_count_before_baseline_counts_nothing(self):
        # A completion drained before the first sample may belong
        # to a job the previous daemon run already counted as
        # queued (restart downtime) — counting queued again would
        # double-count it. Corroborate only; the count is lost,
        # never doubled.
        self.det.note_watcher_completions(
            [self._completion(7, "Drink2")])
        self.det.detect(self._jobs_state([]))
        self.det.detect(self._jobs_state([]))
        self.assertEqual(
            self.store.take_job_accounting([], consume=False), {})

    def test_unseeded_full_replay_counts_nothing_then_own_count(self):
        # The stale-replay fix at the detector level: an unseeded
        # detector — what the daemon builds when there is no saved
        # drain offset, so the first drain replays the whole
        # watcher log — treats that replay as corroboration only.
        # Foreign completions, even a whole log's worth, leave the
        # fresh fort's tallies clean, malformed replay rows
        # degrade silently, and the fort's own completions still
        # count once its baseline exists.
        foreign = ([self._completion(1000 + i, "GatherPlants")
                    for i in range(50)]
                   + [self._completion(2000 + i, "Drink2")
                      for i in range(20)])
        malformed = [
            None, "x", {"type": "job_completed"},
            {"type": "job_completed", "data": {"job_id": "x"}},
            {"type": "job_completed", "data": {"job_id": True}},
            {"type": "job_completed",
             "data": {"job_id": 9, "job_type": "  "}},
            {"type": "report", "data": {"job_id": 10}},
        ]
        self.det.note_watcher_completions(foreign + malformed)
        self.det.detect(self._jobs_state([]))
        self.det.detect(self._jobs_state([]))
        self.assertEqual(
            self.store.take_job_accounting([], consume=False), {})
        # The fort's own short-lived jobs, completed after the
        # baseline, still count.
        self.det.note_watcher_completions(
            [self._completion(42, "Drink2")])
        self.det.detect(self._jobs_state([]))
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["Drink2"],
                         {"queued": 1, "completed": 1,
                          "cancelled": 0, "vanished": 0})

    def test_same_id_different_type_counts_separately(self):
        # The finding's latent hazard, made concrete: id 540 was
        # an Eat job on S1 and a PrepareMeal job on S3. Dedup is
        # (id, type), not bare id — the second job counts on its
        # own side, and the first job's tallies are untouched.
        self.det.detect(self._jobs_state([]))
        self.det.note_watcher_completions(
            [self._completion(540, "Eat")])
        self.det.detect(self._jobs_state(
            [{"id": 540, "type": "PrepareMeal"}]))
        self.det.note_watcher_completions(
            [self._completion(540, "PrepareMeal")])
        found = self.det.detect(self._jobs_state([]))
        self.assertEqual(by_type(found, "job_vanished"), [])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["Eat"],
                         {"queued": 1, "completed": 1,
                          "cancelled": 0, "vanished": 0})
        self.assertEqual(deltas["PrepareMeal"],
                         {"queued": 1, "completed": 1,
                          "cancelled": 0, "vanished": 0})

    def test_reused_id_same_type_counts_new_job_after_memory_ages(
            self):
        # 2026-12-05 finding 1 (events-cancels): job id 13529 was
        # a PlantSeeds job, then a CustomReaction barrel — the
        # watcher log holds a JOB_COMPLETED for the reused id.
        # _event_counted_ids had no age bound, so a SAME-TYPE
        # reuse was swallowed outright: the new job's appearance
        # suppressed (no queued) and its vanishing consumed with
        # no outcome. A completed job leaves the list within a
        # poll or two of its completion (the drain runs before the
        # collect in the same poll), so an entry older than
        # _COMPLETED_MAX_AGE polls can only be a reused id.
        self.det.detect(self._jobs_state([]))
        self.det.note_watcher_completions(
            [self._completion(42, "CustomReaction")])
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["CustomReaction"],
                         {"queued": 1, "completed": 1,
                          "cancelled": 0, "vanished": 0})
        # 21 quiet polls: the counted memory ages out (20-poll
        # bound, same as the corroboration memory).
        for _ in range(21):
            self.det.detect(self._jobs_state([]))
        # A LATER, different job reuses id 42 (same type — the
        # cross-type case is already distinguished by the type
        # key). It must count queued on appearance and record
        # its vanishing.
        self.det.detect(self._jobs_state(
            [{"id": 42, "type": "CustomReaction"}]))
        found = self.det.detect(self._jobs_state([]))
        self.assertEqual(len(by_type(found, "job_vanished")), 1)
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["CustomReaction"],
                         {"queued": 2, "completed": 1,
                          "cancelled": 0, "vanished": 1})

    def test_malformed_watcher_completions_never_raise(self):
        self.det.detect(self._jobs_state([]))
        self.det.note_watcher_completions(None)
        self.det.note_watcher_completions(7)
        self.det.note_watcher_completions([
            None, "x", {"type": "job_completed"},
            {"type": "job_completed", "data": {"job_id": "x"}},
            {"type": "job_completed", "data": {"job_id": True}},
            # A completion with no usable type is corroborated
            # only, never event-counted under a guessed key.
            {"type": "job_completed",
             "data": {"job_id": 9, "job_type": "  "}},
            {"type": "report", "data": {"job_id": 10}},
        ])
        self.det.detect(self._jobs_state([]))
        self.assertEqual(
            self.store.take_job_accounting([], consume=False), {})


class TestSameFortSave(unittest.TestCase):
    """The fort-change predicate: a same-fort reload (base <->
    dated backup, restore aside) is one fort; a different base
    or world is not. Names grounded in the live save dirs
    (2026-12-03): S2's base gen2-region7-00332-01-15 with its
    truncated-stem backups gen2-region7-00332-0-00332-04-27,
    region2's region2-00125-04-01 base with full-stem backups
    region2-00125-04-01-00125-04-02, and the second region2 fort
    region2-00125-04-12."""

    def test_identical_names(self):
        self.assertTrue(ev.same_fort_save(
            "region2-00125-04-01", "region2-00125-04-01"))

    def test_base_to_dated_backup_full_stem(self):
        self.assertTrue(ev.same_fort_save(
            "region2-00125-04-01",
            "region2-00125-04-01-00125-04-02"))

    def test_dated_backup_to_base(self):
        self.assertTrue(ev.same_fort_save(
            "region2-00125-04-01-00125-04-02",
            "region2-00125-04-01"))

    def test_base_to_dated_backup_truncated_stem(self):
        # S2 live: the 24-char base backs up under its first 20
        # chars, cut mid-token ("01" -> "0").
        self.assertTrue(ev.same_fort_save(
            "gen2-region7-00332-01-15",
            "gen2-region7-00332-0-00332-04-27"))

    def test_dated_backup_to_base_truncated_stem(self):
        self.assertTrue(ev.same_fort_save(
            "gen2-region7-00332-0-00332-04-27",
            "gen2-region7-00332-01-15"))

    def test_restore_asides_are_the_same_fort(self):
        self.assertTrue(ev.same_fort_save(
            "region2-00125-04-12",
            "region2-00125-04-12-dup"))
        self.assertTrue(ev.same_fort_save(
            "region2-00125-04-12",
            "region2-00125-04-12-dead-20261203-164342"))
        self.assertTrue(ev.same_fort_save(
            "region2-00125-04-12-crash-00129-05-24",
            "region2-00125-04-12"))

    def test_different_bases_are_different_forts(self):
        self.assertFalse(ev.same_fort_save(
            "region2-00125-04-01", "region2-00125-04-12"))
        self.assertFalse(ev.same_fort_save(
            "region2-00125-04-01-00125-04-02",
            "region2-00125-04-12-00125-07-11"))

    def test_different_worlds_are_different_forts(self):
        self.assertFalse(ev.same_fort_save(
            "region2-00125-04-01", "gen2-region7-00332-01-15"))
        self.assertFalse(ev.same_fort_save(
            "region5-00238-04-01", "region2-00125-04-01"))

    def test_unknown_names_are_never_the_same(self):
        self.assertFalse(ev.same_fort_save(None, "region2"))
        self.assertFalse(ev.same_fort_save("region2", None))
        self.assertFalse(ev.same_fort_save("", "region2"))
        self.assertFalse(ev.same_fort_save("region2", ""))
        self.assertFalse(ev.same_fort_save(7, "region2"))
        self.assertFalse(ev.same_fort_save(None, None))


class TestKnownCompletedJobsFromJournal(unittest.TestCase):
    def _journal(self, tmp, lines):
        path = Path(tmp) / "events.jsonl"
        path.write_text("".join(
            (json.dumps(line) if not isinstance(line, str) else line)
            + "\n" for line in lines), encoding="utf-8")
        return path

    def test_missing_journal_is_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                ev.known_completed_jobs_from_journal(
                    Path(tmp) / "events.jsonl"), set())

    def test_completed_pairs_collected_malformed_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._journal(tmp, [
                {"type": "job_completed", "data": {
                    "job_id": 540, "job_type": "PrepareMeal"}},
                {"type": "job_completed", "data": {
                    "job_id": 540, "job_type": "Eat"}},
                {"type": "report", "data": {"job_id": 1}},
                {"type": "job_completed", "data": {
                    "job_id": "x", "job_type": "Drink2"}},
                {"type": "job_completed", "data": {
                    "job_id": 7, "job_type": "  "}},
                {"type": "job_completed", "data": {"job_id": 8}},
                {"type": "job_completed"},
                "this line is not json",
                ["not", "a", "dict"],
            ])
            self.assertEqual(
                ev.known_completed_jobs_from_journal(path),
                {(540, "PrepareMeal"), (540, "Eat")})


class TestRestartBaselineSeeding(unittest.TestCase):
    """Residual 1: the detector starts from what the previous
    run knew. A pre-baseline completion for a job the previous
    run saw live (seeded live ids) or already published as
    completed (seeded pairs) corroborates only; a completion
    for a genuinely new job counts queued + completed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        from dfagent_harness.store import Store
        self.store = Store(Path(self.tmp.name) / "world.db")
        self.base = load_base()

    def tearDown(self):
        self.tmp.cleanup()

    def _jobs_state(self, jobs):
        s = copy.deepcopy(self.base)
        s["jobs"]["list"] = jobs
        s["jobs"]["count"] = len(jobs)
        return s

    def _completion(self, job_id, job_type):
        return ev.make_event(
            "job_completed", "info",
            {"job_id": job_id, "job_type": job_type},
            source="eventful")

    def test_previously_live_job_corroborates_only(self):
        # Job 7 was live at the previous run's last sample (in
        # the seed) and is still live at the new baseline: its
        # downtime completion must NOT count queued again — the
        # diff counts the outcome when it vanishes, and the
        # window must reconcile at 1 queued / 1 completed.
        det = ev.DiffDetector(accounting=self.store,
                              known_live_job_ids={7})
        det.note_watcher_completions([self._completion(7, "Drink2")])
        det.detect(self._jobs_state([{"id": 7, "type": "Drink2"}]))
        det.note_completed([7])
        det.detect(self._jobs_state([]))
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["Drink2"],
                         {"queued": 1, "completed": 1,
                          "cancelled": 0, "vanished": 0})

    def test_genuinely_new_job_counts_pre_baseline(self):
        # Live shape: a Drink2 job created and completed while
        # the daemon was down — in neither seed, in no sample.
        det = ev.DiffDetector(accounting=self.store,
                              known_live_job_ids={7},
                              known_completed_jobs={(9, "Eat")})
        det.note_watcher_completions([
            self._completion(9001, "Drink2"),
            self._completion(9001, "Drink2")])
        det.detect(self._jobs_state([]))
        det.detect(self._jobs_state([]))
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["Drink2"],
                         {"queued": 1, "completed": 1,
                          "cancelled": 0, "vanished": 0})

    def test_already_published_pair_corroborates_only(self):
        # Offset-loss replay guard: the pair was already
        # published by a previous run, so the re-drained
        # completion counts nothing — but the same id under a
        # different type is a different job (id 540: Eat on S1,
        # PrepareMeal on S3) and counts.
        det = ev.DiffDetector(
            accounting=self.store,
            known_live_job_ids=set(),
            known_completed_jobs={(540, "Eat")})
        det.note_watcher_completions([
            self._completion(540, "Eat"),
            self._completion(540, "PrepareMeal")])
        det.detect(self._jobs_state([]))
        det.detect(self._jobs_state([]))
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertNotIn("Eat", deltas)
        self.assertEqual(deltas["PrepareMeal"],
                         {"queued": 1, "completed": 1,
                          "cancelled": 0, "vanished": 0})

    def test_malformed_seeds_rejected(self):
        with self.assertRaises(TypeError):
            ev.DiffDetector(known_live_job_ids=[7])
        with self.assertRaises(TypeError):
            ev.DiffDetector(known_live_job_ids={7, "x"})
        with self.assertRaises(TypeError):
            ev.DiffDetector(known_completed_jobs=[(7, "Drink2")])
        with self.assertRaises(TypeError):
            ev.DiffDetector(
                known_completed_jobs={(7, "Drink2"), (8, "  ")})
        with self.assertRaises(TypeError):
            ev.DiffDetector(known_completed_jobs={(7, 8)})
        with self.assertRaises(TypeError):
            ev.DiffDetector(fort_name=7)

    def test_detect_records_live_job_ids_for_next_restart(self):
        # Every sample records its live ids in the Store, so the
        # next run's seed is exactly "what the diff saw live".
        det = ev.DiffDetector(accounting=self.store)
        det.detect(self._jobs_state(
            [{"id": 7, "type": "FellTree"},
             {"id": 8, "type": "FellTree"}]))
        self.assertEqual(self.store.known_live_job_ids(), {7, 8})
        det.detect(self._jobs_state([{"id": 8, "type": "FellTree"}]))
        self.assertEqual(self.store.known_live_job_ids(), {8})
        # A state with no jobs section at all (failed section)
        # must not prune the seed away.
        no_jobs = copy.deepcopy(self.base)
        del no_jobs["jobs"]
        det.detect(no_jobs)
        self.assertEqual(self.store.known_live_job_ids(), {8})

    def test_detect_without_accounting_records_nothing(self):
        det = ev.DiffDetector()
        det.detect(self._jobs_state([{"id": 7, "type": "FellTree"}]))
        # No sink, no raise, no state to check — the call above
        # is the assertion (it used to be a plain diff).


class TestFortChangeReset(unittest.TestCase):
    """Residual 2: when the loaded save changes to a DIFFERENT
    fort, the detector's per-fort state resets; a same-fort
    reload (base <-> dated backup) must NOT reset."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        from dfagent_harness.store import Store
        self.store = Store(Path(self.tmp.name) / "world.db")
        self.base = load_base()

    def tearDown(self):
        self.tmp.cleanup()

    def _jobs_state(self, jobs, save_dir="region2-00125-04-01"):
        s = copy.deepcopy(self.base)
        s["jobs"]["list"] = jobs
        s["jobs"]["count"] = len(jobs)
        s["status"]["save_dir"] = save_dir
        return s

    def _detector_with_state(self):
        det = ev.DiffDetector(accounting=self.store,
                              fort_name="region2-00125-04-01")
        det.detect(self._jobs_state([{"id": 7, "type": "FellTree"}]))
        det.note_completed([7])
        return det

    def test_same_fort_reload_does_not_reset(self):
        det = self._detector_with_state()
        self.assertIsNone(det.note_fort(
            "region2-00125-04-01-00125-04-02"))
        self.assertEqual(det.fort_name, "region2-00125-04-01")
        # The corroboration survived: the vanishing counts as
        # a completion, not a vanishing.
        det.detect(self._jobs_state([]))
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["FellTree"],
                         {"queued": 1, "completed": 1,
                          "cancelled": 0, "vanished": 0})

    def test_different_fort_resets(self):
        det = self._detector_with_state()
        changed = det.note_fort("gen2-region7-00332-01-15")
        self.assertEqual(changed, ("region2-00125-04-01",
                                   "gen2-region7-00332-01-15"))
        self.assertEqual(det.fort_name, "gen2-region7-00332-01-15")
        # The old fort's corroboration is gone: the new fort's
        # first state is a clean baseline (no spurious
        # job_vanished for the old fort's jobs), and a job id the
        # new fort reuses vanishes uncorroborated — completed
        # stays 0, vanished 1. (The daemon's Store wipe erases
        # the old queued count too; at detector level the row
        # survives, so queued stays 1.)
        found = det.detect(self._jobs_state(
            [{"id": 7, "type": "FellTree"}],
            save_dir="gen2-region7-00332-01-15"))
        self.assertEqual(by_type(found, "job_vanished"), [])
        det.detect(self._jobs_state(
            [], save_dir="gen2-region7-00332-01-15"))
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["FellTree"],
                         {"queued": 1, "completed": 0,
                          "cancelled": 0, "vanished": 1})

    def test_reset_clears_seeds_and_counted_ids(self):
        det = ev.DiffDetector(
            accounting=self.store,
            known_live_job_ids={7},
            known_completed_jobs={(9, "Eat")},
            fort_name="region2-00125-04-01")
        det.detect(self._jobs_state([{"id": 7, "type": "FellTree"}]))
        det.reset_for_fort()
        self.assertEqual(det.known_live_job_ids, set())
        self.assertEqual(det.known_completed_jobs, set())
        # After the reset the detector has no baseline, so a
        # completion for the old fort's id counts as a genuinely
        # new job of the new fort (seeds were the old fort's).
        det.note_watcher_completions([ev.make_event(
            "job_completed", "info",
            {"job_id": 7, "job_type": "Drink2"},
            source="eventful")])
        det.detect(self._jobs_state([]))
        deltas = self.store.take_job_accounting([], consume=False)
        self.assertEqual(deltas["Drink2"],
                         {"queued": 1, "completed": 1,
                          "cancelled": 0, "vanished": 0})

    def test_note_fort_ignores_missing_names(self):
        det = self._detector_with_state()
        for bad in (None, "", 7):
            self.assertIsNone(det.note_fort(bad))
        self.assertEqual(det.fort_name, "region2-00125-04-01")

    def test_note_fort_first_sighting_sets_without_reset(self):
        det = ev.DiffDetector(accounting=self.store)
        self.assertIsNone(det.note_fort("region2-00125-04-01"))
        self.assertEqual(det.fort_name, "region2-00125-04-01")
        # Nothing was reset: the detector still has no baseline,
        # so the next state baselines normally.
        det.detect(self._jobs_state([{"id": 7, "type": "FellTree"}]))
        deltas = self.store.take_job_accounting(["FellTree"],
                                                consume=False)
        self.assertEqual(deltas, {})


class TestPollerFortChange(unittest.TestCase):
    """The poller is the single gate for detector input: a
    collect showing a different fort resets the detector (and
    calls the daemon's callback) BEFORE the state is diffed —
    the drain above already judged the old-fort tail against
    the old state."""

    class _FakeDrainer:
        def __init__(self):
            self.offset = 0

        def drain(self, resolve_unit=None):
            return []

    def _poller(self, store, changes):
        from unittest import mock
        from dfagent_harness.events import EventBus, EventPoller
        return EventPoller(
            client=mock.Mock(), bus=EventBus(),
            drainer=self._FakeDrainer(), accounting=store,
            fort_name="region2-00125-04-01",
            on_fort_change=lambda o, n: changes.append((o, n)))

    def _state(self, jobs, save_dir):
        s = copy.deepcopy(load_base())
        s["jobs"]["list"] = jobs
        s["jobs"]["count"] = len(jobs)
        s["status"]["save_dir"] = save_dir
        s["status"]["paused"] = True
        return s

    def _poll(self, poller, state):
        from unittest import mock
        observe = mock.Mock()
        observe.collect.return_value = state
        with mock.patch("dfagent_harness.ui.get_focus",
                        return_value={"ok": True,
                                      "focus": "dwarfmode/Default"}), \
                mock.patch("dfagent_harness.actions.get_paused",
                           return_value=True):
            return poller._poll_once_locked(observe=observe)

    def test_fort_change_resets_before_diff_and_wipes_first(self):
        # A real on_fort_change (the Store wipe) must land
        # before the new baseline seeds, or the old fort's
        # tallies would survive into the new fort's window.
        import tempfile
        from pathlib import Path as _Path
        from dfagent_harness.store import Store
        tmp = tempfile.TemporaryDirectory()
        try:
            store = Store(_Path(tmp.name) / "world.db")
            changes = []
            poller = self._poller(store, changes)
            poller.on_fort_change = lambda o, n: (
                changes.append((o, n)),
                store.reset_job_accounting())
            self._poll(poller, self._state(
                [{"id": 500, "type": "FellTree"}],
                "region2-00125-04-01"))
            self._poll(poller, self._state(
                [{"id": 600, "type": "FellTree"}],
                "gen2-region7-00332-01-15"))
            self.assertEqual(
                changes,
                [("region2-00125-04-01",
                  "gen2-region7-00332-01-15")])
            rows = store.conn.execute(
                "SELECT queued FROM job_accounting "
                "WHERE job_type='FellTree'").fetchone()
            # One queued (the new fort's baseline seed), not two.
            self.assertEqual(rows[0], 1)
        finally:
            tmp.cleanup()

    def test_same_fort_backup_reload_does_not_reset(self):
        import tempfile
        from pathlib import Path as _Path
        from dfagent_harness.store import Store
        tmp = tempfile.TemporaryDirectory()
        try:
            store = Store(_Path(tmp.name) / "world.db")
            changes = []
            poller = self._poller(store, changes)
            self._poll(poller, self._state(
                [{"id": 500, "type": "FellTree"}],
                "region2-00125-04-01"))
            published = self._poll(poller, self._state(
                [{"id": 500, "type": "FellTree"}],
                "region2-00125-04-01-00125-04-02"))
            self.assertEqual(changes, [])
            self.assertEqual(by_type(published, "job_vanished"), [])
        finally:
            tmp.cleanup()

    def test_failing_callback_does_not_kill_poll(self):
        import tempfile
        from pathlib import Path as _Path
        from dfagent_harness.store import Store
        tmp = tempfile.TemporaryDirectory()
        try:
            store = Store(_Path(tmp.name) / "world.db")
            poller = self._poller(store, [])
            poller.on_fort_change = lambda o, n: 1 / 0
            self._poll(poller, self._state(
                [], "region2-00125-04-01"))
            self._poll(poller, self._state(
                [], "gen2-region7-00332-01-15"))
            self.assertEqual(poller.detector.fort_name,
                             "gen2-region7-00332-01-15")
        finally:
            tmp.cleanup()

    def test_malformed_status_does_not_kill_poll(self):
        # A non-dict status (a bad Lua read) degrades to
        # "unknown fort", never raises: _run has no per-cycle
        # guard, so an exception in the checkpoint would kill
        # the poller thread outright.
        import tempfile
        from pathlib import Path as _Path
        from dfagent_harness.store import Store
        tmp = tempfile.TemporaryDirectory()
        try:
            store = Store(_Path(tmp.name) / "world.db")
            changes = []
            poller = self._poller(store, changes)
            state = self._state(
                [{"id": 500, "type": "FellTree"}],
                "region2-00125-04-01")
            state["status"] = "bogus"
            published = self._poll(poller, state)
            self.assertEqual(changes, [])
            self.assertIsInstance(published, list)
            self.assertIsNotNone(poller.detector._prev)
        finally:
            tmp.cleanup()


class TestPollerFreshness(unittest.TestCase):
    """GLM Tier 2: /v1/status must surface how old the poller's
    state is, per section — a caller cannot tell a fresh null
    from a 60s-stale missing stocks section otherwise."""

    class _FakeDrainer:
        def __init__(self):
            self.offset = 0

        def drain(self, resolve_unit=None):
            return []

    def _poller(self):
        from unittest import mock
        from dfagent_harness.events import EventBus, EventPoller
        return EventPoller(client=mock.Mock(), bus=EventBus(),
                           drainer=self._FakeDrainer())

    def _poll(self, poller, state):
        from unittest import mock
        observe = mock.Mock()
        observe.collect.return_value = state
        with mock.patch("dfagent_harness.ui.get_focus",
                        return_value={"ok": True,
                                      "focus": "dwarfmode/Default"}), \
                mock.patch("dfagent_harness.actions.get_paused",
                           return_value=True):
            return poller._poll_once_locked(observe=observe)

    def _state(self):
        s = copy.deepcopy(load_base())
        s["status"]["paused"] = True
        return s

    def test_freshness_before_any_poll(self):
        poller = self._poller()
        fresh = poller.freshness()
        self.assertIsNone(fresh["polled_at"])
        self.assertIsNone(fresh["age_s"])
        self.assertTrue(all(v is None
                            for v in fresh["sections"].values()))
        self.assertEqual(fresh["stocks"], "missing")

    def test_poll_stamps_sections_and_slow_sections_age(self):
        import time
        poller = self._poller()
        # First poll: _last_slow_at starts at 0, so the slow
        # sections (stocks, mandates) are due and stamped too.
        self._poll(poller, self._state())
        fresh = poller.freshness()
        self.assertIsNotNone(fresh["polled_at"])
        self.assertLessEqual(fresh["age_s"], 2.0)
        self.assertLessEqual(fresh["sections"]["status"], 2.0)
        self.assertEqual(fresh["stocks"], "fresh")
        # A fast-only poll does not refresh stocks: age it past
        # one slow interval and confirm it reads stale while the
        # fast sections stay fresh.
        poller._section_collected_at["stocks"] = time.time() - 120.0
        poller._last_slow_at = time.time()
        self._poll(poller, self._state())
        fresh = poller.freshness()
        self.assertEqual(fresh["stocks"], "stale")
        self.assertGreaterEqual(fresh["sections"]["stocks"], 120.0)
        self.assertLessEqual(fresh["sections"]["status"], 2.0)

    def test_stocks_fresh_at_one_slow_interval_stale_after(self):
        import time
        poller = self._poller()
        poller._section_collected_at["stocks"] = (
            time.time() - poller.slow_interval)
        self.assertEqual(poller.freshness()["stocks"], "fresh")
        poller._section_collected_at["stocks"] = (
            time.time() - poller.slow_interval - 1.0)
        self.assertEqual(poller.freshness()["stocks"], "stale")


class TestEventBus(unittest.TestCase):
    def test_order_seq_and_subscribers(self):
        bus = ev.EventBus()
        seen = []
        bus.subscribe(seen.append)
        for i in range(3):
            stamped = bus.publish(ev.make_event("report", "notice",
                                                {"n": i}))
            self.assertEqual(stamped["seq"], i + 1)
            self.assertEqual(stamped["id"], f"evt-{i + 1}")
        self.assertEqual([e["seq"] for e in seen], [1, 2, 3])

    def test_hostile_threat_and_spawn_share_dedup_key(self):
        # Table 6 row 1: the same hostile emitted 'threat' (poll)
        # and 'hostile_spawn' (eventful) under different keys, so
        # the bus never collapsed them and the agent saw two
        # critical events for one creature. Both now use threat:{uid}.
        bus = ev.EventBus()
        threat = ev.make_event("threat", "critical",
                               {"unit_id": 42, "name": "Troll",
                                "race": "TROLL", "pos": [1, 2, 3]},
                               dedup_key="threat:42")
        self.assertIsNotNone(bus.publish(threat))
        spawn = ev.watcher_record_to_event({
            "kind": "UNIT_NEW_ACTIVE", "hostile": True,
            "unit_id": 42, "name": "Troll", "race": "TROLL",
            "pos": [1, 2, 3]})
        self.assertEqual(spawn["dedup_key"], "threat:42")
        self.assertIsNone(bus.publish(spawn))

    def test_dedup_and_ring_eviction(self):
        bus = ev.EventBus(maxlen=3)
        e1 = bus.publish(ev.make_event("job_completed", "info",
                                       {"job_id": 7},
                                       dedup_key="job_completed:7"))
        self.assertIsNotNone(e1)
        self.assertIsNone(bus.publish(ev.make_event(
            "job_completed", "info", {"job_id": 7},
            dedup_key="job_completed:7")))
        # Fill the ring past the first event; its key leaves the seen
        # set, so the same underlying change may fire again.
        for i in range(3):
            bus.publish(ev.make_event("report", "notice", {"n": i}))
        self.assertIsNotNone(bus.publish(ev.make_event(
            "job_completed", "info", {"job_id": 7},
            dedup_key="job_completed:7")))

    def test_reused_job_id_second_completion_publishes(self):
        # 2026-12-05 finding 1 (events-cancels): the watcher log
        # holds JOB_COMPLETED for id 13529 twice — PlantSeeds at
        # tick 10354, then the CustomReaction barrel at tick 24995
        # (same fort, id reused after a reload). The old id-only
        # dedup key (job_completed:13529) dropped the barrel's
        # completion from the feed: the daemon's journal holds the
        # PlantSeeds event only, although the drain offset passed
        # the barrel's row. The key must distinguish the two jobs.
        bus = ev.EventBus()
        first = ev.watcher_record_to_event(
            {"kind": "JOB_COMPLETED", "tick": 10354, "year": 244,
             "job_id": 13529, "job_type": "PlantSeeds",
             "worker_id": 4931, "pos": [86, 83, 49]})
        second = ev.watcher_record_to_event(
            {"kind": "JOB_COMPLETED", "tick": 24995, "year": 244,
             "job_id": 13529, "job_type": "CustomReaction",
             "worker_id": 8171, "pos": [87, 86, 49]})
        self.assertIsNotNone(bus.publish(first))
        self.assertIsNotNone(bus.publish(second))

    def test_same_completion_replay_still_deduped(self):
        # The same record replayed (lost drain offset) still
        # publishes once: same id, type, year and tick.
        bus = ev.EventBus()
        record = {"kind": "JOB_COMPLETED", "tick": 24995, "year": 244,
                  "job_id": 13529, "job_type": "CustomReaction",
                  "worker_id": 8171, "pos": [87, 86, 49]}
        self.assertIsNotNone(
            bus.publish(ev.watcher_record_to_event(record)))
        self.assertIsNone(
            bus.publish(ev.watcher_record_to_event(record)))

    def test_replay(self):
        bus = ev.EventBus()
        for i in range(5):
            bus.publish(ev.make_event("report", "notice", {"n": i}))
        self.assertEqual([e["seq"] for e in bus.replay(since_seq=3)],
                         [4, 5])
        self.assertEqual([e["seq"] for e in bus.replay(limit=2)],
                         [4, 5])
        self.assertEqual([e["seq"] for e in
                          bus.replay(since_seq=2, limit=2)], [3, 4])
        self.assertEqual(bus.latest_seq, 5)

    def test_subscriber_failure_isolated(self):
        bus = ev.EventBus()
        good = []
        bus.subscribe(lambda e: 1 / 0)  # noqa: B018 - deliberate
        bus.subscribe(good.append)
        stamped = bus.publish(ev.make_event("report", "notice"))
        self.assertEqual(good, [stamped])

    def test_journal_survives_restart(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            journal = Path(tmp) / "events.jsonl"
            bus = ev.EventBus(journal_path=journal)
            bus.publish(ev.make_event("report", "notice", {"n": 1}))
            bus.publish(ev.make_event("report", "notice", {"n": 2}))
            bus2 = ev.EventBus(journal_path=journal)
            self.assertEqual(bus2.latest_seq, 2)
            self.assertEqual([e["seq"] for e in bus2.replay()], [1, 2])
            stamped = bus2.publish(ev.make_event("report", "notice",
                                                 {"n": 3}))
            self.assertEqual(stamped["seq"], 3)


class TestWatcherDrain(unittest.TestCase):
    def test_record_conversion(self):
        death = ev.watcher_record_to_event(
            {"kind": "UNIT_DEATH", "tick": 101290, "year": 306,
             "unit_id": 15284},
            resolve_unit=lambda uid: {"name": "Stray Dog",
                                      "citizen": False,
                                      "race": "Dog",
                                      "pos": [90, 90, 42]})
        self.assertEqual(death["type"], "unit_death")
        self.assertEqual(death["data"]["name"], "Stray Dog")
        self.assertFalse(death["data"]["citizen"])
        hostile = ev.watcher_record_to_event(
            {"kind": "UNIT_NEW_ACTIVE", "tick": 1, "year": 306,
             "unit_id": 15321, "hostile": True, "name": "Goblin thief",
             "race": "Goblin", "pos": [98, 102, 42]})
        self.assertEqual(hostile["type"], "hostile_spawn")
        self.assertEqual(hostile["severity"], "critical")
        self.assertIsNone(ev.watcher_record_to_event(
            {"kind": "UNIT_NEW_ACTIVE", "tick": 1, "year": 306,
             "unit_id": 15320, "hostile": False}))
        self.assertIsNone(ev.watcher_record_to_event(
            {"kind": "TICK", "tick": 1, "year": 306}))
        invasion = ev.watcher_record_to_event(
            {"kind": "INVASION", "tick": 1, "year": 306,
             "args": ["GOBLIN"]})
        self.assertEqual(invasion["type"], "invasion")
        report = ev.watcher_record_to_event(
            {"kind": "REPORT", "tick": 1, "year": 306, "index": 170,
             "time": 101350})
        self.assertEqual(report["type"], "report")
        self.assertEqual(report["data"]["report_index"], 170)
        # The watcher's REPORT record carries the game's type
        # (watch.lua) into the bus event; a malformed one is
        # dropped, never carried.
        typed = ev.watcher_record_to_event(
            {"kind": "REPORT", "tick": 1, "year": 306, "index": 171,
             "time": 101351, "text": "It has started raining.",
             "announcement_type": "WEATHER_BECOMES_RAIN"})
        self.assertEqual(typed["data"]["announcement_type"],
                         "WEATHER_BECOMES_RAIN")
        self.assertEqual(typed["data"]["text"],
                         "It has started raining.")
        untyped = ev.watcher_record_to_event(
            {"kind": "REPORT", "tick": 1, "year": 306, "index": 172,
             "time": 101352, "text": "x", "announcement_type": 292})
        self.assertNotIn("announcement_type", untyped["data"])

    def test_drain_fixture(self):
        drainer = ev.WatcherDrainer(FIXTURES / "watch-log.jsonl")
        found = drainer.drain()
        # 11 lines: 2 job completions + 1 duplicate completion line
        # (the drainer does not dedup — the bus does), 1 death,
        # 1 report, 1 non-hostile new-active (dropped), 1 hostile
        # spawn, 1 invasion, 1 TICK (dropped), 1 malformed (skipped),
        # 1 report without text.
        self.assertEqual(types(found), [
            "job_completed", "job_completed", "unit_death", "report",
            "hostile_spawn", "invasion", "job_completed", "report"])
        # Second drain: nothing new.
        self.assertEqual(drainer.drain(), [])

    def test_partial_line_held(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "w.jsonl"
            path.write_text(
                '{"kind": "REPORT", "tick": 1, "year": 306, '
                '"index": 1, "text": "x", "time": 1}\n'
                '{"kind": "REPORT", "tick": 2, "year": 306, "index": 2, '
                '"text": "y", "time": 2')  # no closing brace, no newline
            events, offset = ev.drain_watch_log(path, 0)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["data"]["report_index"], 1)
            # Complete the partial line; the next drain picks it up.
            with open(path, "a") as fh:
                fh.write("}\n")
            events, _ = ev.drain_watch_log(path, offset)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["data"]["report_index"], 2)

    def test_missing_file_is_empty(self):
        events, offset = ev.drain_watch_log("/nonexistent/x.jsonl", 0)
        self.assertEqual((events, offset), ([], 0))

    def test_truncated_log_restarts_from_zero(self):
        # Table 4 row 5: when the log shrank (rotation), the stored
        # offset is past EOF and the drain restarts from byte 0.
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "w.jsonl"
            line = ('{"kind": "REPORT", "tick": 1, "year": 306, '
                    '"index": 1, "text": "x", "time": 1}\n')
            path.write_text(line * 3)
            events, offset = ev.drain_watch_log(path, 0)
            self.assertEqual(len(events), 3)
            self.assertGreater(offset, 0)
            path.write_text(line)  # rotated: one fresh line only
            events, offset2 = ev.drain_watch_log(path, offset)
            self.assertEqual(len(events), 1)
            self.assertEqual(offset2, len(line))


class TestPollerStop(unittest.TestCase):
    def test_stop_keeps_thread_until_it_exits(self):
        # Table 4 row 6: stop() with a timed-out join must NOT
        # drop the thread reference while the thread is still
        # alive — a later start() would otherwise spawn a second
        # poller (duplicate drains and publishes).
        import threading
        import time
        from unittest import mock
        from dfagent_harness.events import EventBus, EventPoller
        bus = EventBus()
        poller = EventPoller(client=mock.Mock(), bus=bus,
                             fast_interval=0.05, paused_interval=0.05)
        release = threading.Event()
        calls = []

        def blocked_poll():
            calls.append(1)
            release.wait(timeout=5.0)
            return []

        poller.poll_once = blocked_poll  # type: ignore[method-assign]
        poller.start()
        # Wait until the poller thread is inside poll_once.
        deadline = time.monotonic() + 2.0
        while not calls and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(calls)
        first_thread = poller._thread
        self.assertIsNotNone(first_thread)
        poller.stop(timeout=0.1)
        # Join timed out: the thread is still blocked, so the
        # reference is kept — and start() refuses a second poller.
        self.assertIs(poller._thread, first_thread)
        self.assertTrue(first_thread.is_alive())
        poller.start()
        self.assertIs(poller._thread, first_thread)
        release.set()
        first_thread.join(timeout=2.0)
        self.assertFalse(first_thread.is_alive())
        # Now stop() drops the reference, and start() spawns fresh.
        poller.stop(timeout=2.0)
        self.assertIsNone(poller._thread)
        poller.start()
        self.assertIsNot(poller._thread, first_thread)
        self.assertIsNotNone(poller._thread)
        poller.stop(timeout=2.0)


class TestPollerContinuity(unittest.TestCase):
    """R2-4 wiring: the poller runs the continuity check on every
    drain and hands the report to the daemon's callback; the drained
    events still publish."""

    class _FakeDrainer:
        def __init__(self, events):
            self.offset = 0
            self._events = list(events)

        def drain(self, resolve_unit=None):
            evs = self._events
            self._events = []
            self.offset = 100
            return evs

    def _event(self, key, tick=100):
        return {"type": "UNIT_DEATH", "tick": tick,
                "data": {"unit_id": 1}, "dedup_key": key}

    def _poller(self, drainer, continuity, reports):
        from unittest import mock
        from dfagent_harness.events import EventBus, EventPoller
        bus = EventBus()
        return EventPoller(client=mock.Mock(), bus=bus,
                           drainer=drainer, continuity=continuity,
                           on_continuity=reports.append)

    def test_drain_calls_continuity_and_publishes(self):
        from unittest import mock
        from dfagent_harness.watcher import WatcherContinuity
        drainer = self._FakeDrainer([self._event("death-1"),
                                     self._event("death-2")])
        continuity = WatcherContinuity()
        reports = []
        poller = self._poller(drainer, continuity, reports)
        with mock.patch("dfagent_harness.ui.get_focus",
                        return_value={"ok": False}):
            published = poller._poll_once_locked(observe=mock.Mock())
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]["status"], "ok")
        self.assertEqual(reports[0]["events_new"], 2)
        self.assertEqual(len(published), 2)
        self.assertEqual(drainer.offset, 100)

    def test_drain_without_continuity_publishes(self):
        # No continuity tracker: the poller drains exactly as before.
        from unittest import mock
        drainer = self._FakeDrainer([self._event("death-1")])
        poller = self._poller(drainer, None, [])
        with mock.patch("dfagent_harness.ui.get_focus",
                        return_value={"ok": False}):
            published = poller._poll_once_locked(observe=mock.Mock())
        self.assertEqual(len(published), 1)

    def test_continuity_failure_does_not_drop_events(self):
        # A tracker that raises: the drain still publishes and the
        # callback is not called with a report.
        from unittest import mock
        drainer = self._FakeDrainer([self._event("death-1")])
        continuity = mock.Mock()
        continuity.note_drain.side_effect = RuntimeError("bad state")
        reports = []
        poller = self._poller(drainer, continuity, reports)
        with mock.patch("dfagent_harness.ui.get_focus",
                        return_value={"ok": False}):
            published = poller._poll_once_locked(observe=mock.Mock())
        self.assertEqual(len(published), 1)
        self.assertEqual(reports, [])

    def test_poller_passes_absolute_game_tick(self):
        # VG-48: the continuity tracker orders on absolute ticks;
        # the poller converts the last state's (year, year_tick)
        # instead of passing the raw year_tick (which wraps at
        # every New Year).
        from unittest import mock
        from dfagent_harness.watcher import TICKS_PER_YEAR
        drainer = self._FakeDrainer([])
        continuity = mock.Mock()
        continuity.note_drain.return_value = {"status": "ok"}
        reports = []
        poller = self._poller(drainer, continuity, reports)
        poller._last_state = {"status": {"year": 130,
                                         "year_tick": 215}}
        with mock.patch("dfagent_harness.ui.get_focus",
                        return_value={"ok": False}):
            poller._poll_once_locked(observe=mock.Mock())
        self.assertEqual(continuity.note_drain.call_count, 1)
        self.assertEqual(
            continuity.note_drain.call_args.kwargs["game_tick"],
            130 * TICKS_PER_YEAR + 215)


class TestPollerEventAccounting(unittest.TestCase):
    """The poller feeds the drain to the detector's event path:
    a Drink2 completion drained while the game is running (no
    collect in that poll) still counts queued + completed."""

    class _FakeDrainer:
        def __init__(self, events):
            self.offset = 0
            self._events = list(events)

        def drain(self, resolve_unit=None):
            evs = self._events
            self._events = []
            self.offset = 100
            return evs

    def test_drain_counts_between_sample_completion(self):
        from unittest import mock
        from dfagent_harness.events import EventBus, EventPoller
        from dfagent_harness.store import Store
        tmp = tempfile.TemporaryDirectory()
        try:
            store = Store(Path(tmp.name) / "world.db")
            bus = EventBus()
            completion = ev.make_event(
                "job_completed", "info",
                {"job_id": 4242, "job_type": "Drink2"},
                source="eventful")
            drainer = self._FakeDrainer([completion])
            poller = EventPoller(client=mock.Mock(), bus=bus,
                                 drainer=drainer,
                                 accounting=store)
            # Baseline first: the detector has a sample to judge
            # "in no sample" against.
            base = load_base()
            base["jobs"]["list"] = []
            base["jobs"]["count"] = 0
            poller.detector.detect(base)
            # Fort not loaded: the poll drains only, no collect —
            # exactly the running-game poll between planner ticks.
            with mock.patch("dfagent_harness.ui.get_focus",
                            return_value={"ok": False}):
                published = poller._poll_once_locked(
                    observe=mock.Mock())
            self.assertEqual(len(published), 1)
            self.assertEqual(published[0]["type"], "job_completed")
            deltas = store.take_job_accounting([], consume=False)
            self.assertEqual(deltas["Drink2"],
                             {"queued": 1, "completed": 1,
                              "cancelled": 0, "vanished": 0})
        finally:
            tmp.cleanup()


class TestDiffDetectorIndustryShortage(unittest.TestCase):
    """R2-20: a running chain's input hitting zero fires an
    industry_shortage event, edge-triggered."""

    def setUp(self):
        self.det = ev.DiffDetector()
        self.base = load_base()
        # Give the base a running fuel chain: a wood furnace and
        # wood on hand (the fixture has wood 3 but no furnace).
        self.base["buildings"] = {"list": [
            {"id": 13, "type": "Furnace", "subtype": "WoodFurnace",
             "construction_stage": 3}]}
        self.base["stocks"]["fuel_units"] = 2
        self.base["stocks"]["fuel_by_kind"] = {"charcoal": 2,
                                               "coke": 0}

    def test_wood_hitting_zero_fires_once(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["stocks"]["wood_units"] = 0
        found = self.det.detect(s2)
        self.assertEqual(types(found), ["industry_shortage"])
        event = found[0]
        self.assertEqual(event["severity"], "warning")
        self.assertEqual(event["data"]["chain"], "fuel")
        self.assertEqual(event["data"]["input"], "wood")
        self.assertEqual(event["dedup_key"],
                         "industry_shortage:fuel:wood:1")
        # Persists: no re-fire.
        self.assertEqual(self.det.detect(copy.deepcopy(s2)), [])

    def test_baseline_short_fires_nothing(self):
        s1 = copy.deepcopy(self.base)
        s1["stocks"]["wood_units"] = 0
        self.assertEqual(self.det.detect(s1), [])

    def test_recover_then_short_again_refires(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["stocks"]["wood_units"] = 0
        self.det.detect(s2)
        s3 = copy.deepcopy(self.base)
        self.det.detect(s3)
        s4 = copy.deepcopy(s2)
        found = self.det.detect(s4)
        self.assertEqual(types(found), ["industry_shortage"])
        self.assertEqual(found[0]["dedup_key"],
                         "industry_shortage:fuel:wood:2")


if __name__ == "__main__":
    unittest.main()
