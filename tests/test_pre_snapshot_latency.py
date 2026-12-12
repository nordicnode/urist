"""Pre-snapshot latency: per-probe tick_timing, failure/refusal
caching, thread-reach cache, dig-site memo, gather warm-up gate.

Offline only: fake probes, no game. Live A/B is the
coordinator's, per proof/pre-snapshot-latency/PROOF.md.
"""

import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402


class _Base(unittest.TestCase):
    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
        daemon.planner = mock.Mock()
        daemon.planner.ticks = 7
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()


class TestProbeTimingJournal(_Base):
    def test_probe_ms_journaled_additively(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon._journal_tick_timing(
                    {"collect_ms": 60000, "pre_snapshot_ms": 158000,
                     "probe_ms": {"trading": 90000,
                                  "trading_calls": 1,
                                  "dig_site": 4000,
                                  "dig_site_calls": 1,
                                  "bad": "nope", "neg": -5,
                                  "bool": True}},
                    309000)
                con = sqlite3.connect(Path(tmp) / "journal.db")
                detail = con.execute(
                    "SELECT detail FROM daemon_events WHERE "
                    "kind='tick_timing'").fetchone()[0]
                con.close()
                parsed = json.loads(detail)
                self.assertEqual(parsed["pre_snapshot_ms"], 158000)
                self.assertEqual(parsed["total_ms"], 309000)
                self.assertEqual(parsed["probe_ms"],
                                 {"trading": 90000,
                                  "trading_calls": 1,
                                  "dig_site": 4000,
                                  "dig_site_calls": 1})
            finally:
                self._close(daemon)

    def test_record_probe_ms_accumulates_and_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                # No sink outside a tick: records nothing, no raise.
                daemon._record_probe_ms("flood", time.monotonic())
                sink = {}
                daemon._probe_timing_sink = sink
                daemon._probe_timed("flood", lambda: None)
                daemon._probe_timed("flood", lambda: None)
                self.assertEqual(sink["flood_calls"], 2)
                self.assertGreaterEqual(sink["flood"], 0)
            finally:
                self._close(daemon)


class TestNoblesFailureCache(_Base):
    def test_failed_probe_once_per_tick_retries_next(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon.client = mock.Mock()
                calls = {"n": 0}

                def failing(client, timeout=30.0):
                    calls["n"] += 1
                    return {"ok": False, "error": "boom"}

                with mock.patch("dfagent_harness.actions.nobles",
                                side_effect=failing):
                    # The four readers of one tick: one probe.
                    self.assertIsNone(daemon._broker_name())
                    self.assertFalse(daemon._leader_available())
                    self.assertIsNone(daemon._manager_present())
                    self.assertIsNone(daemon._broker_present())
                    self.assertEqual(calls["n"], 1)
                    # Next tick retries.
                    daemon.planner.ticks = 8
                    self.assertIsNone(daemon._manager_present())
                    self.assertEqual(calls["n"], 2)
            finally:
                self._close(daemon)

    def test_raising_probe_cached_as_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon.client = mock.Mock()
                with mock.patch(
                        "dfagent_harness.actions.nobles",
                        side_effect=RuntimeError("rpc down")) as m:
                    self.assertIsNone(daemon._nobles())
                    self.assertIsNone(daemon._nobles())
                    self.assertEqual(m.call_count, 1)
            finally:
                self._close(daemon)


class TestDepotRefusalCache(_Base):
    def _ctx(self, stockpiles=None, entrance=(95, 95, 175)):
        from dfagent_harness.placement import ScoreContext
        return ScoreContext(
            centre=(95, 95), surface_z=175,
            stockpiles=stockpiles if stockpiles is not None else [
                {"categories": ["finished_goods"],
                 "pos": [100, 100, 175], "size": 25}],
            entrance=entrance)

    def test_refusal_cached_until_signature_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon._score_ctx = self._ctx()
                with mock.patch(
                        "dfagent_harness.placement.find_sites",
                        side_effect=RuntimeError("slice failed")) as m:
                    plan, status = daemon._derive_depot_plan({}, False)
                    plan2, status2 = daemon._derive_depot_plan(
                        {}, False)
                    self.assertIsNone(plan)
                    self.assertEqual((plan2, status2), (plan, status))
                    self.assertEqual(m.call_count, 1)
                    # Entrance MOVE is not a new signature
                    # (trading-probe-latency coarse key: the dig
                    # stairs move as digging progresses and used
                    # to bust the cache every tick).
                    daemon._score_ctx = self._ctx(
                        entrance=(96, 95, 175))
                    daemon._derive_depot_plan({}, False)
                    self.assertEqual(m.call_count, 1)
                    # Entrance appearing/disappearing is.
                    daemon._score_ctx = self._ctx(entrance=None)
                    daemon._derive_depot_plan({}, False)
                    self.assertEqual(m.call_count, 1)  # cheap refusal
                    daemon._score_ctx = self._ctx()
                    daemon._derive_depot_plan({}, False)
                    self.assertEqual(m.call_count, 2)
            finally:
                self._close(daemon)

    def test_cheap_checks_before_find_sites(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon._score_ctx = self._ctx(stockpiles=[
                    {"categories": ["food"], "pos": [90, 90, 175],
                     "size": 25},
                    {"categories": ["wood"], "pos": [95, 95, 175],
                     "size": 25}])
                with mock.patch(
                        "dfagent_harness.placement.find_sites",
                        side_effect=AssertionError("must not probe")):
                    plan, status = daemon._derive_depot_plan(
                        {}, False)
                self.assertIsNone(plan)
                self.assertIn("no trade stockpile", status)
            finally:
                self._close(daemon)

    def test_no_context_never_refusal_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                plan, status = daemon._derive_depot_plan({}, False)
                self.assertIn("no placement context", status)
                daemon._score_ctx = self._ctx(stockpiles=[])
                plan, status = daemon._derive_depot_plan({}, False)
                self.assertIn("no trade stockpile", status)
            finally:
                self._close(daemon)


class TestItemValuesBackoff(_Base):
    def test_failure_backoff_no_reprobe(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon.client = mock.Mock()
                with mock.patch(
                        "dfagent_harness.observe."
                        "run_item_values_dump",
                        side_effect=RuntimeError("walk failed")) as m:
                    sell, status = daemon._derive_sell_list({}, None)
                    sell2, status2 = daemon._derive_sell_list({}, None)
                    self.assertIsNone(sell)
                    self.assertIsNone(sell2)
                    self.assertIn('retry in', status2)
                    self.assertEqual(m.call_count, 1)
            finally:
                self._close(daemon)

    def test_stale_goods_served_on_reprobe_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon.client = mock.Mock()
                daemon._item_values_goods = [{"can_trade": True}]
                daemon._item_values_at = 0.0  # reprobe due
                with mock.patch(
                        "dfagent_harness.observe."
                        "run_item_values_dump",
                        return_value={"ok": False,
                                      "error": "boom"}), \
                        mock.patch(
                            "dfagent_harness.trading."
                            "build_sell_list",
                            return_value={"items": []}) as build:
                    sell, _status = daemon._derive_sell_list({}, None)
                    # Second call inside backoff: still builds
                    # from stale goods, no second probe.
                    sell2, _ = daemon._derive_sell_list({}, None)
                self.assertEqual(sell, {"items": []})
                self.assertEqual(sell2, {"items": []})
                self.assertEqual(build.call_count, 2)
            finally:
                self._close(daemon)

    def test_malformed_dump_is_failure_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon.client = mock.Mock()
                with mock.patch(
                        "dfagent_harness.observe."
                        "run_item_values_dump",
                        return_value="garbage"):
                    sell, status = daemon._derive_sell_list({}, None)
                self.assertIsNone(sell)
                self.assertIn("malformed", status)
            finally:
                self._close(daemon)


class TestThreadReachCache(_Base):
    def _state(self, thread_units=100):
        return {"stocks": {"thread_units": thread_units},
                "buildings": {"list": [
                    {"id": 1, "type": "Workshop", "subtype": "Loom",
                     "center": [95, 95, 175]}]}}

    def test_zero_thread_skips_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                with mock.patch(
                        "dfagent_harness.thread_reach."
                        "measure_thread_reach",
                        side_effect=AssertionError("must not probe")):
                    probe = daemon._measure_thread_reach_cached(
                        self._state(0), (95, 95, 175))
                self.assertEqual(probe["reachable_units"], 0)
                self.assertEqual(probe["levels"], [])
            finally:
                self._close(daemon)

    def test_cache_hit_miss_and_ttl(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                fresh = {"ok": True, "reachable_units": 40,
                         "total_units": 100,
                         "levels": [{"z": 175, "units": 40,
                                     "tested": 2,
                                     "reachable": True}]}
                with mock.patch(
                        "dfagent_harness.thread_reach."
                        "measure_thread_reach",
                        return_value=dict(fresh)) as m:
                    first = daemon._measure_thread_reach_cached(
                        self._state(), (95, 95, 175))
                    daemon.planner.ticks = 8
                    second = daemon._measure_thread_reach_cached(
                        self._state(), (95, 95, 175))
                    # Snapshot equivalence: hit == fresh result.
                    self.assertEqual(first, fresh)
                    self.assertEqual(second, fresh)
                    self.assertEqual(m.call_count, 1)
                    # Thread stock change misses at once.
                    daemon._measure_thread_reach_cached(
                        self._state(90), (95, 95, 175))
                    self.assertEqual(m.call_count, 2)
                    # Tick TTL expiry misses (derived at tick 8,
                    # TTL 3: tick 11 is out).
                    daemon.planner.ticks = 11
                    daemon._measure_thread_reach_cached(
                        self._state(90), (95, 95, 175))
                    self.assertEqual(m.call_count, 3)
            finally:
                self._close(daemon)

    def test_failure_not_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                with mock.patch(
                        "dfagent_harness.thread_reach."
                        "measure_thread_reach",
                        return_value=None) as m:
                    self.assertIsNone(
                        daemon._measure_thread_reach_cached(
                            self._state(), (95, 95, 175)))
                    self.assertIsNone(
                        daemon._measure_thread_reach_cached(
                            self._state(), (95, 95, 175)))
                    self.assertEqual(m.call_count, 2)
            finally:
                self._close(daemon)


class TestDigSiteMemo(_Base):
    def _state(self):
        return {"buildings": {"list": []},
                "units": {"citizens": [{"pos": [95, 95, 175]}]}}

    def _wire_areas(self, daemon):
        daemon.server = mock.Mock()
        daemon.server.spatial_cache.get.return_value = {
            "surface_z": 175,
            "areas": [{"kind": "surface",
                       "bbox": {"x0": 0, "y0": 0,
                                "x1": 192, "y1": 192}}]}

    def test_same_collect_derives_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                self._wire_areas(daemon)
                site = {"stairs": [95, 95, 175], "stage": "stairs"}
                with mock.patch.object(
                        daemon, "_derive_dig_site_uncached",
                        return_value=dict(site)) as m:
                    state = self._state()
                    first = daemon._derive_dig_site(state)
                    first["stage"] = "mutated"
                    second = daemon._derive_dig_site(state)
                    third = daemon._derive_dig_site(state)
                    self.assertEqual(m.call_count, 1)
                    # Mutation of a returned copy does not poison
                    # the memo or self._dig_site.
                    self.assertEqual(second, site)
                    self.assertEqual(third, site)
                    self.assertEqual(daemon._dig_site, site)
                    # A fresh collect object re-derives.
                    daemon._derive_dig_site(self._state())
                    self.assertEqual(m.call_count, 2)
                    # In-place input mutation also misses.
                    state["buildings"] = {"list": [
                        {"id": 1, "type": "Wagon",
                         "center": [95, 95, 175]}]}
                    daemon._derive_dig_site(state)
                    self.assertEqual(m.call_count, 3)
            finally:
                self._close(daemon)

    def test_none_result_memoised(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                self._wire_areas(daemon)
                with mock.patch.object(
                        daemon, "_derive_dig_site_uncached",
                        return_value=None) as m:
                    state = self._state()
                    self.assertIsNone(daemon._derive_dig_site(state))
                    self.assertIsNone(daemon._derive_dig_site(state))
                    self.assertEqual(m.call_count, 1)
            finally:
                self._close(daemon)


class TestGatherWarmupGate(_Base):
    def test_first_derivation_marks_warm(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                self.assertFalse(daemon._gather_derived_once)
                with mock.patch.object(
                        daemon, "_derive_gather_box_uncached",
                        return_value=None):
                    self.assertIsNone(daemon._derive_gather_box({}))
                # A legitimately-None box no longer reads as a
                # cold cache for the pre-snapshot warm-up.
                self.assertTrue(daemon._gather_derived_once)
            finally:
                self._close(daemon)


if __name__ == "__main__":
    unittest.main()
