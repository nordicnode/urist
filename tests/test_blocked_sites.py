"""Unit tests for the harness-side memory of failed placement
sites and picked-out gather areas (verified-sites-and-gather).

Pure logic: no game, no RPC — the clock is injected (``now``)
so TTL expiry is deterministic.
"""

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.blocked_sites import (  # noqa: E402
    BLOCKED_SITE_TTL_S, MAX_BLOCKED_SITES, MAX_PICKED_OUT_AREAS,
    PICKED_OUT_TTL_S, BlockedSites, PickedOutAreas)


class TestBlockedSites(unittest.TestCase):
    def test_record_lookup_round_trip(self):
        mem = BlockedSites()
        rec = mem.record("workshop", 3, 3, (95, 95, 175),
                         "tile 95,95 is WALL", now=1000.0)
        self.assertEqual(rec["kind"], "workshop")
        self.assertEqual(rec["pos"], [95, 95, 175])
        self.assertEqual(rec["reason"], "tile 95,95 is WALL")
        found = mem.lookup("workshop", 3, 3, (95, 95, 175),
                           now=1001.0)
        self.assertEqual(found, rec)
        # A different kind/size/pos is not the same site.
        self.assertIsNone(mem.lookup("stockpile", 3, 3,
                                     (95, 95, 175), now=1001.0))
        self.assertIsNone(mem.lookup("workshop", 5, 5,
                                     (95, 95, 175), now=1001.0))
        self.assertIsNone(mem.lookup("workshop", 3, 3,
                                     (96, 95, 175), now=1001.0))

    def test_lookup_returns_a_copy(self):
        mem = BlockedSites()
        mem.record("workshop", 3, 3, (95, 95, 175), "WALL",
                   now=1000.0)
        found = mem.lookup("workshop", 3, 3, (95, 95, 175),
                           now=1001.0)
        found["reason"] = "tampered"
        self.assertEqual(
            mem.lookup("workshop", 3, 3, (95, 95, 175),
                       now=1001.0)["reason"], "WALL")

    def test_record_expires_after_ttl(self):
        mem = BlockedSites()
        # Anchored to the real clock: len() prunes with
        # time.monotonic(), so a fake epoch would make the
        # count depend on machine uptime.
        base = time.monotonic()
        mem.record("workshop", 3, 3, (95, 95, 175), "WALL",
                   now=base)
        # Alive just inside the TTL (not exactly at it: base is
        # a non-integer float, so base+TTL-base can land an ulp
        # past the boundary and prune).
        self.assertIsNotNone(mem.lookup(
            "workshop", 3, 3, (95, 95, 175),
            now=base + BLOCKED_SITE_TTL_S - 1.0))
        self.assertIsNone(mem.lookup(
            "workshop", 3, 3, (95, 95, 175),
            now=base + BLOCKED_SITE_TTL_S + 1.0))
        self.assertEqual(len(mem), 0)

    def test_re_record_refreshes_ttl_and_reason(self):
        mem = BlockedSites()
        base = time.monotonic()
        mem.record("workshop", 3, 3, (95, 95, 175), "WALL",
                   now=base)
        mem.record("workshop", 3, 3, (95, 95, 175),
                   "plant at 96,96", now=base + 500.0)
        # Still live 1700s after the second record (past the
        # first record's TTL), with the new reason.
        found = mem.lookup("workshop", 3, 3, (95, 95, 175),
                           now=base + 2200.0)
        self.assertEqual(found["reason"], "plant at 96,96")
        self.assertEqual(len(mem), 1)

    def test_clear_forgets(self):
        mem = BlockedSites()
        mem.record("workshop", 3, 3, (95, 95, 175), "WALL",
                   now=1000.0)
        mem.clear("workshop", 3, 3, (95, 95, 175))
        self.assertIsNone(mem.lookup("workshop", 3, 3,
                                     (95, 95, 175), now=1001.0))
        # Clearing an unknown site is a no-op, not an error.
        mem.clear("workshop", 3, 3, (95, 95, 175))

    def test_live_most_recent_first(self):
        mem = BlockedSites()
        mem.record("workshop", 3, 3, (95, 95, 175), "first",
                   now=1000.0)
        mem.record("stockpile", 5, 5, (90, 90, 175), "second",
                   now=1010.0)
        mem.record("workshop", 3, 3, (80, 80, 175), "third",
                   now=1005.0)
        live = mem.live(now=1020.0)
        self.assertEqual([r["reason"] for r in live],
                         ["second", "third", "first"])

    def test_bounded_evicts_oldest(self):
        mem = BlockedSites()
        base = time.monotonic()
        for i in range(MAX_BLOCKED_SITES + 5):
            mem.record("workshop", 3, 3, (i, 90, 175),
                       f"site {i}", now=base + i)
        self.assertEqual(len(mem), MAX_BLOCKED_SITES)
        # The five oldest are gone; the newest survive.
        self.assertIsNone(mem.lookup("workshop", 3, 3, (0, 90, 175),
                                     now=base + 1000.0))
        self.assertIsNotNone(mem.lookup(
            "workshop", 3, 3, (MAX_BLOCKED_SITES + 4, 90, 175),
            now=base + 1000.0))

    def test_malformed_input_raises(self):
        mem = BlockedSites()
        with self.assertRaises(ValueError):
            mem.record("", 3, 3, (95, 95, 175), "x")
        with self.assertRaises(ValueError):
            mem.record("workshop", 0, 3, (95, 95, 175), "x")
        with self.assertRaises(ValueError):
            mem.record("workshop", 3, 32, (95, 95, 175), "x")
        with self.assertRaises(ValueError):
            mem.record("workshop", 3, 3, (95, 95), "x")
        with self.assertRaises(ValueError):
            mem.record("workshop", 3, 3, (95, 95, True), "x")
        with self.assertRaises(ValueError):
            mem.record("workshop", 3, 3, (95, 95, 175), 42)
        with self.assertRaises(ValueError):
            mem.lookup("workshop", 3, 3, (95, 95, 175), now="soon")
        # A bool is not an int anywhere in the key.
        with self.assertRaises(ValueError):
            mem.record("workshop", True, 3, (95, 95, 175), "x")


class TestPickedOutAreas(unittest.TestCase):
    def test_record_lookup_round_trip(self):
        mem = PickedOutAreas()
        box = (70, 70, 175, 80, 80, 175)
        mem.record(box, now=1000.0)
        found = mem.lookup(box, now=1001.0)
        self.assertEqual(found["box"], list(box))
        self.assertIsNone(
            mem.lookup((70, 70, 175, 80, 80, 174), now=1001.0))

    def test_contained_box_matches(self):
        mem = PickedOutAreas()
        mem.record((70, 70, 175, 80, 80, 175), now=1000.0)
        # A sub-box of an area with no shrubs has no shrubs.
        self.assertIsNotNone(mem.lookup(
            (72, 72, 175, 78, 78, 175), now=1001.0))
        # The recorded box itself matches.
        self.assertIsNotNone(mem.lookup(
            (70, 70, 175, 80, 80, 175), now=1001.0))

    def test_overlapping_box_does_not_match(self):
        mem = PickedOutAreas()
        mem.record((70, 70, 175, 80, 80, 175), now=1000.0)
        # Overlaps the recorded area but extends past it — it
        # may still hold shrubs outside the recorded area.
        self.assertIsNone(mem.lookup(
            (75, 75, 175, 85, 85, 175), now=1001.0))
        # A bigger box containing the recorded one is not
        # picked out either.
        self.assertIsNone(mem.lookup(
            (60, 60, 175, 90, 90, 175), now=1001.0))

    def test_different_z_does_not_match(self):
        mem = PickedOutAreas()
        mem.record((70, 70, 175, 80, 80, 175), now=1000.0)
        self.assertIsNone(mem.lookup(
            (70, 70, 174, 80, 80, 174), now=1001.0))

    def test_record_expires_after_ttl(self):
        mem = PickedOutAreas()
        # Anchored to the real clock: len() prunes with
        # time.monotonic(), so a fake epoch would make the
        # count depend on machine uptime.
        base = time.monotonic()
        box = (70, 70, 175, 80, 80, 175)
        mem.record(box, now=base)
        # Alive just inside the TTL (not exactly at it: base is
        # a non-integer float, so base+TTL-base can land an ulp
        # past the boundary and prune).
        self.assertIsNotNone(mem.lookup(
            box, now=base + PICKED_OUT_TTL_S - 1.0))
        self.assertIsNone(mem.lookup(
            box, now=base + PICKED_OUT_TTL_S + 1.0))
        self.assertEqual(len(mem), 0)

    def test_clear_only_exact_box(self):
        mem = PickedOutAreas()
        mem.record((70, 70, 175, 80, 80, 175), now=1000.0)
        # Clearing a sub-box does not clear its container: other
        # parts of the container may still be picked out.
        mem.clear((72, 72, 175, 78, 78, 175))
        self.assertIsNotNone(mem.lookup(
            (70, 70, 175, 80, 80, 175), now=1001.0))
        mem.clear((70, 70, 175, 80, 80, 175))
        self.assertIsNone(mem.lookup(
            (70, 70, 175, 80, 80, 175), now=1001.0))

    def test_clear_containing_removes_covering_records(self):
        mem = PickedOutAreas()
        # A recorded larger box covering the proved box is
        # stale: the probe proved shrubs inside it.
        mem.record((70, 70, 175, 80, 80, 175), now=1000.0)
        # An unrelated record on the same z is untouched.
        mem.record((90, 90, 175, 100, 100, 175), now=1000.0)
        # A record on a different z covering the same xy is
        # untouched (different level, different shrubs).
        mem.record((70, 70, 174, 80, 80, 174), now=1000.0)
        cleared = mem.clear_containing(
            (72, 72, 175, 78, 78, 175), now=1001.0)
        self.assertEqual(cleared, 1)
        self.assertIsNone(mem.lookup(
            (72, 72, 175, 78, 78, 175), now=1001.0))
        self.assertIsNotNone(mem.lookup(
            (90, 90, 175, 100, 100, 175), now=1001.0))
        self.assertIsNotNone(mem.lookup(
            (70, 70, 174, 80, 80, 174), now=1001.0))

    def test_clear_containing_keeps_contained_records(self):
        mem = PickedOutAreas()
        # A record contained IN the proved box is not stale:
        # its sub-area may still be picked out (the shrubs the
        # probe found may be elsewhere in the proved box).
        mem.record((72, 72, 175, 78, 78, 175), now=1000.0)
        cleared = mem.clear_containing(
            (70, 70, 175, 80, 80, 175), now=1001.0)
        self.assertEqual(cleared, 0)
        self.assertIsNotNone(mem.lookup(
            (72, 72, 175, 78, 78, 175), now=1001.0))

    def test_live_most_recent_first(self):
        mem = PickedOutAreas()
        mem.record((70, 70, 175, 80, 80, 175), now=1000.0)
        mem.record((90, 90, 175, 100, 100, 175), now=1010.0)
        live = mem.live(now=1020.0)
        self.assertEqual(
            [tuple(r["box"]) for r in live],
            [(90, 90, 175, 100, 100, 175),
             (70, 70, 175, 80, 80, 175)])

    def test_bounded_evicts_oldest(self):
        mem = PickedOutAreas()
        base = time.monotonic()
        for i in range(MAX_PICKED_OUT_AREAS + 3):
            mem.record((i, 0, 175, i + 5, 5, 175),
                       now=base + i)
        self.assertEqual(len(mem), MAX_PICKED_OUT_AREAS)
        self.assertIsNone(mem.lookup((0, 0, 175, 5, 5, 175),
                                     now=base + 1000.0))

    def test_malformed_input_raises(self):
        mem = PickedOutAreas()
        with self.assertRaises(ValueError):
            mem.record((70, 70, 175, 80, 80))
        with self.assertRaises(ValueError):
            mem.record((70, 70, 175, 80, 80, True))
        with self.assertRaises(ValueError):
            mem.lookup("not a box")
        with self.assertRaises(ValueError):
            mem.record((70, 70, 175, 80, 80, 175), now="soon")


if __name__ == "__main__":
    unittest.main()
