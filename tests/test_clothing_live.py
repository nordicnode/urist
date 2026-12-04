"""Live integration tests for the clothing chain (R2-19).

Runs against a real Dwarf Fortress 0.47.05 game on 127.0.0.1:5002
(the r2-19 scratch fort) and skips itself (does not fail) when no
game is reachable — the suite must stay green on machines without
DF running. Set DFH_TEST_LIVE=0 to force the skip even when a game
is up. Set DFH_TEST_PORT to point at another fort (default 5002).

Every test cleans up after itself: the weave test suspends the job
it queues (the fort's reachable thread is spent — a weave queued
here cancels with "Needs 1 unused thread", the cavern-thread gap),
and the make-shoes test waits for the shoes it makes (a real
product, left in the fort like any other job's output). The game
is left paused.

Verified live 2026-12-04 on the region2 scratch fort: the
coverage read (7 citizens, all covered, wear 0), the six garment
jobs (shoes qty 1 -> SHOES +2, armor/pants/gloves/helm qty 1 ->
+1/+1/+2/+1), the weave (spawned pig-tail thread -> cloth +1),
the recipe (make_shoes_from_thread via the daemon), the quern /
millstone / mechanisms jobs (QUERN / MILLSTONE / TRAPPARTS +1
each, counted), and the quern / millstone workshop builds
(stage 1 = complete for furniture workshops).

Run from the repo root:

    DFH_TEST_PORT=5002 .venv/bin/python -m pytest tests/test_clothing_live.py -q
"""

import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import actions, clothing as cl  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfhack_rpc import DFHackClient, DFHackError  # noqa: E402

HOST = os.environ.get("DFH_TEST_HOST", "127.0.0.1")
PORT = int(os.environ.get("DFH_TEST_PORT", "5002"))
LIVE_DISABLED = os.environ.get("DFH_TEST_LIVE", "1") == "0"


def _game_is_up():
    if LIVE_DISABLED:
        return False
    try:
        with DFHackClient(HOST, PORT, timeout=3.0) as client:
            client.get_version()
    except DFHackError:
        return False
    return True


@unittest.skipUnless(_game_is_up(), "no live game on %s:%d" % (HOST, PORT))
class TestLiveClothing(unittest.TestCase):
    """Verified live against the r2-19 scratch fort (region2)."""

    @classmethod
    def setUpClass(cls):
        cls.client = DFHackClient(HOST, PORT, timeout=30.0)
        cls.client.connect()
        actions.set_paused(cls.client, True)

    @classmethod
    def tearDownClass(cls):
        actions.set_paused(cls.client, True)
        cls.client.close()

    def _workshop(self, subtype):
        st = collect(self.client)
        for b in st["buildings"]["list"]:
            if b.get("subtype") == subtype:
                return b
        return None

    def test_coverage_read_live(self):
        st = collect(self.client)
        got = cl.compute_clothing(st)
        self.assertTrue(got["available"])
        self.assertGreaterEqual(got["citizens"], 7)
        self.assertEqual(len(got["coverage"]), got["citizens"])
        for row in got["coverage"]:
            self.assertIn("upper", row)
            self.assertIn("footwear", row)
            self.assertIn("max_wear", row)
        # The stocks headlines the chain added.
        self.assertIn("leather_units", st["stocks"])
        self.assertIn("dye_units", st["stocks"])
        self.assertIn("quern_units", st["stocks"])
        self.assertIn("millstone_units", st["stocks"])
        self.assertIn("garments", st["stocks"])

    def test_weave_job_queues_with_thread_item(self):
        loom = self._workshop("Loom")
        if loom is None:
            self.skipTest("no Loom on this fort")
        out = actions.queue_job(self.client, loom["id"],
                                "weave_cloth")
        self.assertTrue(out.ok)
        job_id = out.detail["job_ids"][0]
        try:
            st = collect(self.client)
            mine = [j for j in st["jobs"]["list"]
                    if j.get("id") == job_id]
            self.assertEqual(len(mine), 1)
            self.assertEqual(mine[0]["type"], "WeaveCloth")
            self.assertGreaterEqual(
                mine[0].get("job_item_count") or 0, 1)
        finally:
            # The fort's reachable thread is spent; a weave left
            # queued cancels with "Needs 1 unused thread". Suspend
            # it so the test leaves no doomed job behind.
            actions._run_helper(
                self.client, "act_job_suspend.lua",
                {"job_id": job_id, "suspend": True}, timeout=30.0)

    def test_make_shoes_makes_a_pair_live(self):
        clothier = self._workshop("Clothiers")
        if clothier is None:
            self.skipTest("no Clothiers on this fort")
        st = collect(self.client)
        shoes_before = next(
            (e["units"] for e in st["items"]["by_type"]
             if e["type"] == "SHOES"), None)
        self.assertIsNotNone(shoes_before)
        out = actions.queue_job(self.client, clothier["id"],
                                "make_shoes")
        self.assertTrue(out.ok)
        job_id = out.detail["job_ids"][0]
        # The game runs under the daemon loop on this fort, so the
        # job is worked without this test unpausing anything. Wait
        # for OUR job to leave the list (completed) and for shoes
        # to rise by a pair; the loop also queues make_shoes, so
        # the count alone would not attribute the pair to us.
        deadline = time.monotonic() + 180
        shoes_after = shoes_before
        mine_gone = False
        while time.monotonic() < deadline:
            time.sleep(10)
            st = collect(self.client)
            shoes_after = next(
                (e["units"] for e in st["items"]["by_type"]
                 if e["type"] == "SHOES"), shoes_before)
            mine_gone = not any(
                j.get("id") == job_id for j in st["jobs"]["list"])
            if mine_gone and shoes_after >= shoes_before + 2:
                break
        self.assertTrue(mine_gone,
                        f"our make_shoes job {job_id} never left "
                        "the list in 180s")
        self.assertGreaterEqual(shoes_after, shoes_before + 2,
                                "make_shoes did not produce a pair "
                                f"in 180s ({shoes_before} -> "
                                f"{shoes_after})")

    def test_construct_jobs_live(self):
        # The milling-furniture jobs, queued only: the products
        # take ~160s each to make and the millstone/quern
        # workshops already stand on this fort. The counted
        # deltas (QUERN / MILLSTONE / TRAPPARTS +1) are in the
        # track log; here the specs queue cleanly with their
        # wood job_items, then the jobs are suspended.
        carpenter = self._workshop("Carpenters")
        mechanic = self._workshop("Mechanics")
        if carpenter is None or mechanic is None:
            self.skipTest("no Carpenters/Mechanics on this fort")
        queued = []
        try:
            for bid, job in ((carpenter["id"], "construct_quern"),
                             (carpenter["id"],
                              "construct_millstone"),
                             (mechanic["id"],
                              "construct_mechanisms")):
                out = actions.queue_job(self.client, bid, job)
                self.assertTrue(out.ok, job)
                queued.extend(out.detail["job_ids"])
            st = collect(self.client)
            by_id = {j["id"]: j for j in st["jobs"]["list"]}
            for jid in queued:
                self.assertIn(jid, by_id)
                self.assertGreaterEqual(
                    by_id[jid].get("job_item_count") or 0, 1)
        finally:
            for jid in queued:
                actions._run_helper(
                    self.client, "act_job_suspend.lua",
                    {"job_id": jid, "suspend": True}, timeout=30.0)


if __name__ == "__main__":
    unittest.main()
