"""LP-25 rewind residue: Store + bus journal voiding.

LP-24 voided the diary/season future and R2-23 dropped the
caches, but the Store (world.db) samples and the bus journal
(events.jsonl) events of the abandoned run stayed: a
re-reached day's diary feed is built from exactly those rows,
so the voided future re-entered through the back door. The
Store timeline was cleared only by sample_daily on a planner
tick (all-or-nothing, pre-rewind history included, and never
while the loop was paused); the bus journal was never voided.

Fixtures are live-grounded on the R2-23 scratch proof
(2026-12-12): clean base year 125 tick 101323, run A advanced
to tick 113546 (absolute 50501323 -> 50513546), spurious
arrival units 5488/5489/5492 present in the rewound save.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.clock import absolute_tick
from dfagent_harness.daemon import Daemon, DaemonConfig
from dfagent_harness.day_events import read_day_events
from dfagent_harness.events import (
    DiffDetector,
    EventBus,
    event_absolute_tick,
    known_arrival_ids_from_journal,
    known_completed_jobs_from_journal,
    make_event,
    void_bus_journal,
)
from dfagent_harness.store import Store

YEAR = 125
REWOUND_TICK = 101323
RUN_A_TICK = 113546
REWOUND_ABS = absolute_tick(YEAR, REWOUND_TICK)   # 50501323
RUN_A_ABS = absolute_tick(YEAR, RUN_A_TICK)       # 50513546
# A day inside run A: 125-04-03 starts at 3*33600 + 2*1200.
DAY_04_03 = 103200


def _bus_row(seq, type_, tick, year=YEAR, data=None, **kw):
    event = make_event(type_, kw.pop("severity", "info"),
                       data or {}, tick=tick, year=year, **kw)
    event["seq"] = seq
    event["id"] = f"evt-{seq}"
    return event


def _write_bus(path, rows):
    Path(path).write_text(
        "".join(json.dumps(r) + "\n" for r in rows))


class TestEventAbsoluteTick(unittest.TestCase):
    def test_live_halves(self):
        self.assertEqual(
            event_absolute_tick(
                {"tick": REWOUND_TICK, "year": YEAR}), REWOUND_ABS)
        self.assertEqual(
            event_absolute_tick(
                {"tick": RUN_A_TICK, "year": YEAR}), RUN_A_ABS)

    def test_malformed_table_proves_no_future(self):
        for bad in (None, [], "x", {}, {"tick": 1},
                    {"year": YEAR},
                    {"tick": True, "year": YEAR},
                    {"tick": 1, "year": True},
                    {"tick": -1, "year": YEAR},
                    {"tick": 403200, "year": YEAR},
                    {"tick": 1, "year": 0},
                    {"tick": 1.5, "year": YEAR},
                    {"tick": "1", "year": YEAR}):
            self.assertIsNone(event_absolute_tick(bad), bad)


class TestStoreVoidAfter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _seed(self):
        s = self.store
        # Ancestor timeline (at/before the rewind tick).
        s.sample_trend(REWOUND_ABS - 1200, "drink", 38)
        s.sample_trend(REWOUND_ABS, "drink", 37)
        s.record_unit_history(REWOUND_ABS - 1200, 5488,
                              pos=[1, 2, 3], name="Ancestor")
        s.record_death(REWOUND_ABS - 2400, 5400, "died of thirst")
        # Run-A future.
        s.sample_trend(RUN_A_ABS, "drink", 3)
        s.record_unit_history(RUN_A_ABS, 5488, pos=[9, 9, 9],
                              name="Run A")
        s.record_death(RUN_A_ABS, 5489, "died of hunger")
        # Buildings: ancestor-only, spanning, run-A-only.
        s.record_buildings(REWOUND_ABS - 1200, [
            {"id": 10, "type": "Workshop", "subtype": "Still",
             "center": [1, 1, 1]},
            {"id": 11, "type": "Workshop", "subtype": "Kitchen",
             "center": [2, 2, 2]}])
        s.record_buildings(RUN_A_ABS, [
            {"id": 11, "type": "Workshop", "subtype": "Kitchen",
             "center": [2, 2, 2]},
            {"id": 12, "type": "Workshop", "subtype": "Forge",
             "center": [3, 3, 3]}])
        # Job first-seen: ancestor + run-A.
        s.job_ages(REWOUND_ABS - 100, [700])
        s.job_ages(RUN_A_ABS, [700, 701])
        # Single-row caches + cumulative accounting.
        s.record_snapshot(RUN_A_TICK, "stocks", "run A stocks")
        s.record_areas(RUN_A_TICK, [{
            "id": "a1", "name": "run A", "kind": "room",
            "bbox": {"x0": 0, "y0": 0, "z0": 0,
                     "x1": 1, "y1": 1, "z1": 1}}])
        s.record_survey(RUN_A_TICK, "water", {"run": "A"})
        s.record_job_queued("BrewDrink", 4)
        s.record_job_outcome("BrewDrink", "completed")

    def test_residue_probe(self):
        self.assertFalse(self.store.has_future_residue(REWOUND_ABS))
        self._seed()
        self.assertTrue(self.store.has_future_residue(REWOUND_ABS))
        self.assertFalse(self.store.has_future_residue(RUN_A_ABS))

    def test_void_is_scoped_to_the_future(self):
        self._seed()
        counts = self.store.void_after(REWOUND_ABS)
        self.assertEqual(counts["trends"], 1)
        self.assertEqual(counts["unit_history"], 1)
        self.assertEqual(counts["deaths"], 1)
        self.assertEqual(counts["death_unit_ids"], [5489])
        self.assertEqual(counts["building_history"], 1)
        self.assertEqual(counts["building_history_clamped"], 1)
        self.assertEqual(counts["job_first_seen"], 1)
        self.assertEqual(counts["snapshots"], 1)
        self.assertEqual(counts["areas"], 1)
        self.assertEqual(counts["survey"], 1)
        self.assertEqual(counts["job_accounting"], 1)
        # Ancestor rows survive, run-A rows are gone.
        self.assertEqual(
            self.store.trend_samples("drink"),
            [(REWOUND_ABS - 1200, 38.0), (REWOUND_ABS, 37.0)])
        history = self.store.unit_history(5488)
        self.assertEqual([r["tick"] for r in history],
                         [REWOUND_ABS - 1200])
        self.assertEqual(
            [d["unit_id"] for d in self.store.deaths()], [5400])
        buildings = {b["id"]: b for b in
                     self.store.buildings_in_range(
                         REWOUND_ABS - 2400, RUN_A_ABS)}
        self.assertEqual(sorted(buildings), [10, 11])
        self.assertEqual(buildings[11]["last_seen_tick"],
                         REWOUND_ABS)
        self.assertIsNone(self.store.get_snapshot("stocks"))
        self.assertEqual(self.store.get_areas(), [])
        self.assertIsNone(self.store.get_survey("water"))
        self.assertEqual(self.store.take_job_accounting([]), {})
        self.assertEqual(self.store.known_live_job_ids(), {700})
        self.assertFalse(self.store.has_future_residue(REWOUND_ABS))
        # Tick-scoped deletes are idempotent.
        again = self.store.void_after(REWOUND_ABS)
        self.assertEqual(again["trends"], 0)
        self.assertEqual(again["deaths"], 0)
        self.assertEqual(again["death_unit_ids"], [])

    def test_malformed_tick_voids_nothing(self):
        self._seed()
        for bad in (None, True, -1, 1.5, "50501323"):
            with self.assertRaises((TypeError, ValueError)):
                self.store.void_after(bad)
            with self.assertRaises((TypeError, ValueError)):
                self.store.has_future_residue(bad)
        self.assertTrue(self.store.has_future_residue(REWOUND_ABS))


class TestBusVoidAfter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "events.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_rows(self):
        return [
            _bus_row(1, "daemon_started", None, year=None),
            _bus_row(2, "new_arrival", REWOUND_TICK - 100,
                     data={"unit_id": 5488}),
            _bus_row(3, "job_completed", REWOUND_TICK,
                     data={"job_id": 700, "job_type": "BrewDrink"}),
            _bus_row(4, "unit_death", RUN_A_TICK,
                     data={"unit_id": 5489},
                     dedup_key="unit_death:5489"),
            _bus_row(5, "new_arrival", RUN_A_TICK,
                     data={"unit_id": 5492}),
            _bus_row(6, "job_completed", RUN_A_TICK,
                     data={"job_id": 701, "job_type": "BrewDrink"}),
        ]

    def test_void_bus_journal_scoped_and_marker(self):
        _write_bus(self.path, self._seed_rows())
        with open(self.path, "a") as fh:
            fh.write("not json at all\n")
        removed, marker = void_bus_journal(
            self.path, REWOUND_ABS,
            marker_tick=REWOUND_TICK, marker_year=YEAR)
        self.assertEqual(removed, 3)
        self.assertIsNotNone(marker)
        self.assertEqual(marker["type"], "timeline_void")
        self.assertEqual(marker["seq"], 7)
        self.assertEqual(marker["data"]["removed"], 3)
        lines = self.path.read_text().splitlines()
        self.assertIn("not json at all", lines)
        events = [json.loads(line) for line in lines
                  if line.startswith("{")]
        self.assertEqual([e["seq"] for e in events], [1, 2, 3, 7])
        # Restart seeds read only the surviving timeline.
        self.assertEqual(
            known_arrival_ids_from_journal(self.path), {5488})
        self.assertEqual(
            known_completed_jobs_from_journal(self.path),
            {(700, "BrewDrink")})
        # Idempotent: nothing left past the tick, no new marker.
        removed2, marker2 = void_bus_journal(
            self.path, REWOUND_ABS,
            marker_tick=REWOUND_TICK, marker_year=YEAR)
        self.assertEqual((removed2, marker2), (0, None))

    def test_missing_journal_and_malformed_tick(self):
        self.assertEqual(
            void_bus_journal(self.path, REWOUND_ABS), (0, None))
        _write_bus(self.path, self._seed_rows())
        for bad in (None, True, -1, 1.5, "x"):
            with self.assertRaises((TypeError, ValueError)):
                void_bus_journal(self.path, bad)
        self.assertEqual(len(self.path.read_text().splitlines()), 6)

    def test_bus_ring_prune_dedup_and_seq(self):
        _write_bus(self.path, self._seed_rows())
        bus = EventBus(journal_path=self.path)
        seen = []
        bus.subscribe(seen.append)
        self.assertTrue(bus.has_future_in_ring(REWOUND_ABS))
        removed = bus.void_after(
            REWOUND_ABS, marker_tick=REWOUND_TICK, marker_year=YEAR)
        self.assertEqual(removed, 3)
        self.assertFalse(bus.has_future_in_ring(REWOUND_ABS))
        self.assertEqual([e["seq"] for e in bus.replay()],
                         [1, 2, 3, 7])
        self.assertEqual([e["type"] for e in seen],
                         ["timeline_void"])
        self.assertEqual(bus.latest_seq, 7)
        # The voided death's dedup key is free: a genuine death
        # for the same unit in the rewound timeline publishes.
        stamped = bus.publish(make_event(
            "unit_death", "warning", {"unit_id": 5489},
            tick=REWOUND_TICK + 10, year=YEAR,
            dedup_key="unit_death:5489"))
        self.assertIsNotNone(stamped)
        self.assertEqual(stamped["seq"], 8)
        # A fresh bus over the voided journal never reuses seq.
        bus2 = EventBus(journal_path=self.path)
        self.assertEqual(bus2.latest_seq, 8)
        stamped2 = bus2.publish(make_event(
            "daemon_started", "info", {}, source="daemon"))
        self.assertEqual(stamped2["seq"], 9)


class TestDaemonRewindVoidsResidue(unittest.TestCase):
    def _daemon(self, tmp):
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _seed_residue(self, daemon):
        daemon.store.sample_trend(REWOUND_ABS - 1200, "drink", 38)
        daemon.store.sample_trend(RUN_A_ABS, "drink", 3)
        daemon.store.record_death(RUN_A_ABS, 5489, "died of hunger")
        _write_bus(Path(daemon.state_dir) / "events.jsonl", [
            _bus_row(1, "new_arrival", REWOUND_TICK - 100,
                     data={"unit_id": 5488}),
            _bus_row(2, "unit_death", RUN_A_TICK,
                     data={"unit_id": 5489}),
            _bus_row(3, "new_arrival", RUN_A_TICK,
                     data={"unit_id": 5492}),
        ])

    def test_residue_alone_proves_the_rewind(self):
        # No diary, no season records, no backward-clock memory
        # (a restart): Store/bus residue past the fort clock is
        # the only proof, and it must still void.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._seed_residue(daemon)
            daemon._deaths_recorded = {5489, 5400}
            daemon._deaths_refuted = {(5489, RUN_A_ABS),
                                      (5400, REWOUND_ABS - 10)}
            daemon._recent_events = [
                _bus_row(2, "unit_death", RUN_A_TICK,
                         data={"unit_id": 5489}),
                _bus_row(1, "new_arrival", REWOUND_TICK - 100,
                         data={"unit_id": 5488}),
            ]
            report = daemon._check_rewind_from_status(
                {"year": YEAR, "year_tick": REWOUND_TICK})
            self.assertTrue(report["rewound"])
            self.assertEqual(report["voided_bus"], 2)
            self.assertEqual(report["voided_store"]["trends"], 1)
            self.assertEqual(report["voided_store"]["deaths"], 1)
            self.assertEqual(
                daemon.store.trend_samples("drink"),
                [(REWOUND_ABS - 1200, 38.0)])
            self.assertEqual(daemon.store.deaths(), [])
            events = [json.loads(line) for line in
                      Path(tmp, "events.jsonl")
                      .read_text().splitlines()]
            self.assertEqual([e["seq"] for e in events], [1, 4])
            self.assertEqual(events[-1]["type"], "timeline_void")
            # Derived memory pruned with the files.
            self.assertEqual(
                [e["seq"] for e in daemon._recent_events], [1])
            self.assertEqual(daemon._deaths_recorded, {5400})
            self.assertEqual(daemon._deaths_refuted,
                             {(5400, REWOUND_ABS - 10)})
            kinds = [(e["kind"], e["detail"]) for e in
                     daemon.journal.recent_events(limit=50)]
            rows = [d for k, d in kinds if k == "rewind_void"]
            self.assertEqual(len(rows), 1)
            self.assertIn("voided bus journal rows 2", rows[0])
            self.assertIn("trends=1", rows[0])
            # Idempotent: the same clock again voids nothing and
            # keeps the caches.
            daemon._placement_cache = {"depot": []}
            again = daemon._check_rewind_from_status(
                {"year": YEAR, "year_tick": REWOUND_TICK})
            self.assertFalse(again["rewound"])
            self.assertEqual(again["voided_bus"], 0)
            self.assertEqual(daemon._placement_cache, {"depot": []})
            self._close(daemon)

    def test_forward_run_keeps_store_and_bus(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._seed_residue(daemon)
            report = daemon._check_rewind_from_status(
                {"year": YEAR, "year_tick": RUN_A_TICK})
            self.assertFalse(report["rewound"])
            self.assertEqual(report["voided_bus"], 0)
            self.assertEqual(report["voided_store"], {})
            self.assertEqual(
                len(daemon.store.trend_samples("drink")), 2)
            self.assertEqual(
                len(Path(tmp, "events.jsonl")
                    .read_text().splitlines()), 3)
            self._close(daemon)

    def test_reached_day_feed_has_no_run_a_fact(self):
        # The register's leak: run-A rows for 125-04-03 sit in
        # the bus journal; after the rewind void the day's feed
        # (built when the rewound fort re-reaches 04-03) must
        # not contain them.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            _write_bus(Path(tmp) / "events.jsonl", [
                _bus_row(1, "report", DAY_04_03 + 100,
                         data={"text": "A caravan from run A "
                                       "has arrived."}),
                _bus_row(2, "job_completed", DAY_04_03 + 200,
                         data={"job_id": 701,
                               "job_type": "BrewDrink",
                               "worker_id": 5488}),
                _bus_row(3, "unit_death", DAY_04_03 + 300,
                         data={"unit_id": 5489}),
            ])
            before = read_day_events(
                Path(tmp) / "events.jsonl", YEAR, DAY_04_03,
                names={5489: "Run A Dwarf"})
            self.assertTrue(before["has_events"])
            report = daemon._check_rewind_from_status(
                {"year": YEAR, "year_tick": REWOUND_TICK})
            self.assertTrue(report["rewound"])
            self.assertEqual(report["voided_bus"], 3)
            after = read_day_events(
                Path(tmp) / "events.jsonl", YEAR, DAY_04_03,
                names={5489: "Run A Dwarf"})
            self.assertEqual(after["reports"], [])
            self.assertEqual(after["completions"], [])
            self.assertEqual(after["deaths"], [])
            self.assertFalse(after["has_events"])
            self._close(daemon)


class TestDetectorRewindSeeds(unittest.TestCase):
    def test_seeds_rebased_on_rewound_state(self):
        detector = DiffDetector(
            known_arrival_ids={5488, 5492},
            known_live_job_ids={700, 701},
            known_completed_jobs={(701, "BrewDrink")})
        state = {
            "status": {"year": YEAR, "year_tick": REWOUND_TICK},
            "units": {"citizens": [], "hostiles": [],
                      "wildlife": [{"id": 5488, "name": "cat",
                                    "race": "CAT",
                                    "kind": "wildlife",
                                    "role": None,
                                    "pos": [1, 2, 3]}],
                      "visitors": [], "livestock": []},
            "jobs": {"list": [{"id": 700, "type": "BrewDrink"}],
                     "count": 1},
            "reports": {"announcements": [], "combat": []},
        }
        detector.reset_for_rewind(state)
        # Present wildlife stays known (no spurious re-announce);
        # the run-A-only arrival 5492 is forgotten, so its
        # genuine arrival in this timeline announces.
        self.assertEqual(detector.known_arrival_ids, {5488})
        self.assertEqual(detector.known_live_job_ids, {700})
        self.assertEqual(detector.known_completed_jobs, set())
        published = detector.detect(state)
        self.assertEqual(
            [e for e in published if e["type"] == "new_arrival"],
            [])


if __name__ == "__main__":
    unittest.main()
