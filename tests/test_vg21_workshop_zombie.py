"""VG-21 workshop head-of-line poison (proven live 2026-12-12).

Mechanism: workshop dispatch is head-of-line; a head job
nobody present can claim (FireCatapult on a Mechanics/
Carpenters workshop, no SIEGEOPERATE dwarf) blocks every job
behind it indefinitely, and
dfhack.job.removeJob does not remove it (cancel vmethod: items
detach, listing/dispatch remain). Fix layers pinned here:
act_job.lua refuses siege-engine jobs on non-SiegeEngine
buildings, repair_workshop_jobs erases strict poison
(erase building entry + unlink world node, struct not
deleted, claimed poison untouched), and the daemon scan runs
at start/fort-change/gates without ever pausing the loop.
Live proof: proof/vg21-zombie/PROOF.md. Fixtures are
live-grounded: siege job ids 137-140 and building type
SiegeEngine 22 from the re-derived runtime-enums fixture.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402

SIEGE_JOBS = ("LoadCatapult", "LoadBallista",
              "FireCatapult", "FireBallista")


class TestRepairContract(unittest.TestCase):
    def _client_returning(self, payload):
        client = mock.Mock()
        client.run_lua_json.return_value = payload
        return client

    def _clean(self, **over):
        payload = {"ok": True, "scanned_buildings": 3,
                   "scanned_building_jobs": 5,
                   "removed": [], "unrepairable": []}
        payload.update(over)
        return payload

    def test_clean_report_passes_through(self):
        out = actions.repair_workshop_jobs(
            self._client_returning(self._clean()))
        self.assertEqual(out["scanned_buildings"], 3)
        self.assertEqual(out["removed"], [])

    def test_removed_report_passes_through(self):
        removed = [{"building_id": 7, "building_type": "Workshop",
                    "job_id": 92, "job_type": "FireCatapult",
                    "reason": "siege-engine job on a "
                              "non-siege building",
                    "was_suspended": False}]
        out = actions.repair_workshop_jobs(
            self._client_returning(self._clean(removed=removed)))
        self.assertEqual(out["removed"], removed)

    def test_malformed_reports_fail_closed(self):
        bad = [
            self._clean(removed="x"),
            self._clean(removed=[42]),
            self._clean(unrepairable=None),
            self._clean(scanned_buildings=True),
            self._clean(scanned_building_jobs=-1),
            {"ok": False, "error": "boom"},
            ["not", "a", "dict"],
        ]
        for payload in bad:
            with self.subTest(payload=payload):
                with self.assertRaises(Exception):
                    actions.repair_workshop_jobs(
                        self._client_returning(payload))


class TestLuaShape(unittest.TestCase):
    def test_repair_lua_erases_and_unlinks_never_deletes(self):
        src = (actions._LUA_DIR
               / "repair_workshop_jobs.lua").read_text()
        for name in SIEGE_JOBS:
            self.assertIn(f"df.job_type.{name}", src)
        self.assertIn("df.building_type.SiegeEngine", src)
        self.assertIn("b.jobs:erase(idx)", src)
        self.assertIn("wnode.prev.next = wnode.next", src)
        self.assertIn("wnode.next.prev = wnode.prev", src)
        # Claimed poison is reported, never erased under a dwarf.
        self.assertIn("UNIT_WORKER", src)
        self.assertIn("unrepairable", src)
        # Struct deletion crashed DF once; removeJob is the
        # no-op that caused VG-21. Neither may appear as a call.
        self.assertNotIn(":delete()", src)
        self.assertNotIn("dfhack.job.removeJob(", src)

    def test_act_job_refuses_siege_job_on_non_siege_building(self):
        src = (actions._LUA_DIR / "act_job.lua").read_text()
        for name in SIEGE_JOBS:
            self.assertIn(f"df.job_type.{name}", src)
        self.assertIn("SIEGE_JOB_TYPES", src)
        self.assertIn("df.building_type.SiegeEngine", src)
        self.assertIn("building queue (VG-21)", src)
        # Guard fires before any job is created.
        self.assertLess(src.index("SIEGE_JOB_TYPES"),
                        src.index("local made = {}"))

    def test_siege_names_match_live_fixture(self):
        fixture = json.loads(
            (Path(__file__).parent / "fixtures"
             / "runtime-enums-0.47.05-r8.json").read_text())
        live_jobs = {name: i for i, name
                     in enumerate(fixture["job_types"]) if name}
        self.assertEqual(
            {name: live_jobs[name] for name in SIEGE_JOBS},
            {"LoadCatapult": 137, "LoadBallista": 138,
             "FireCatapult": 139, "FireBallista": 140})
        live_buildings = {name: i for i, name in enumerate(
            fixture["building_types"]) if name}
        self.assertEqual(live_buildings["SiegeEngine"], 22)
        self.assertEqual(live_buildings["Workshop"], 13)


class TestDaemonGate(unittest.TestCase):
    def _daemon(self, tmp):
        daemon = Daemon(
            config=DaemonConfig(df_dir=str(Path(tmp) / "df")),
            state_dir=Path(tmp))
        daemon.client = mock.Mock()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _report(self, **over):
        report = {"ok": True, "scanned_buildings": 4,
                  "scanned_building_jobs": 2,
                  "removed": [], "unrepairable": []}
        report.update(over)
        return report

    def test_clean_scan_clears_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._workshop_repair_pending = True
            with mock.patch(
                    "dfagent_harness.daemon.repair_workshop_jobs",
                    return_value=self._report()):
                self.assertTrue(daemon._repair_workshop_jobs())
            self.assertFalse(daemon._workshop_repair_pending)
            self.assertFalse(daemon._loop_paused)
            self._close(daemon)

    def test_empty_scan_stays_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._workshop_repair_pending = True
            with mock.patch(
                    "dfagent_harness.daemon.repair_workshop_jobs",
                    return_value=self._report(
                        scanned_buildings=0,
                        scanned_building_jobs=0)):
                self.assertTrue(daemon._repair_workshop_jobs())
            self.assertTrue(daemon._workshop_repair_pending)
            self._close(daemon)

    def test_removal_journals_and_clears(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._workshop_repair_pending = True
            removed = [{"building_id": 6, "job_id": 1254,
                        "job_type": "FireCatapult"}]
            with mock.patch(
                    "dfagent_harness.daemon.repair_workshop_jobs",
                    return_value=self._report(removed=removed)):
                self.assertTrue(daemon._repair_workshop_jobs())
            self.assertFalse(daemon._workshop_repair_pending)
            self._close(daemon)

    def test_unrepairable_stays_pending_never_pauses_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._workshop_repair_pending = True
            report = self._report(unrepairable=[{
                "building_id": 6, "job_id": 1254,
                "job_type": "FireCatapult",
                "reason": "claimed"}])
            with mock.patch(
                    "dfagent_harness.daemon.repair_workshop_jobs",
                    return_value=report):
                self.assertFalse(daemon._repair_workshop_jobs())
            self.assertTrue(daemon._workshop_repair_pending)
            self.assertFalse(daemon._loop_paused)
            self._close(daemon)

    def test_scan_failure_stays_pending_never_pauses_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._workshop_repair_pending = True
            with mock.patch(
                    "dfagent_harness.daemon.repair_workshop_jobs",
                    side_effect=RuntimeError("rpc down")):
                self.assertFalse(daemon._repair_workshop_jobs())
            self.assertTrue(daemon._workshop_repair_pending)
            self.assertFalse(daemon._loop_paused)
            self._close(daemon)


if __name__ == "__main__":
    unittest.main()
