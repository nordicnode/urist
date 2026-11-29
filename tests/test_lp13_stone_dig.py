"""Offline tests for LP-13 deeper-stone dig (stone_dig.py).

No game needed. The live geometry: surface z175, down-stair at
(95, 95, 175) (example column — the daemon derives the real one),
room at z174, stone 0, room dug out. The deep dig carries the
same stair column to z173.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.stone_dig import (  # noqa: E402
    deep_dig_plan,
    deep_room_box,
    is_open,
)

DIG_SITE = {"stairs": (95, 95, 175),
            "room": (92, 92, 174, 98, 98, 174),
            "stage": "room", "surface_z": 175}
DEEP_ROOM = (92, 92, 173, 98, 98, 173)


class TestIsOpen(unittest.TestCase):
    def test_open_classes(self):
        for cls in ("floor", "passage", "air", "open space",
                    "open sky", "cavern space"):
            self.assertTrue(is_open(cls), cls)

    def test_closed_classes(self):
        for cls in ("stone", "soil", "wall", None, 42, True):
            self.assertFalse(is_open(cls), cls)


class TestDeepRoomBox(unittest.TestCase):
    def test_shifts_one_level_down(self):
        self.assertEqual(deep_room_box(DIG_SITE["room"]), DEEP_ROOM)

    def test_malformed(self):
        for bad in (None, "room", [92, 92, 174, 98, 98],
                    [92, 92, 174, 98, 98, 175],
                    [92, 92, 174, 98, True, 174],
                    (92, 92, 174, 98, 98, 174, 1)):
            with self.subTest(bad=bad):
                self.assertIsNone(deep_room_box(bad))


class TestDeepDigPlan(unittest.TestCase):
    def test_starts_with_deep_stairs(self):
        plan = deep_dig_plan(DIG_SITE, None)
        self.assertEqual(plan["stage"], "deep_stairs")
        self.assertEqual(plan["mode"], "down-stair")
        self.assertEqual(plan["box"], [95, 95, 174, 95, 95, 174])
        self.assertEqual(plan["surface_z"], 175)
        self.assertEqual(plan["entrance"], [95, 95])

    def test_upstairs_one_level_below(self):
        plan = deep_dig_plan(DIG_SITE, "deep_upstairs")
        self.assertEqual(plan["stage"], "deep_upstairs")
        self.assertEqual(plan["mode"], "up-stair")
        self.assertEqual(plan["box"], [95, 95, 173, 95, 95, 173])

    def test_room_needs_the_z173_box(self):
        plan = deep_dig_plan(DIG_SITE, "deep_room",
                             deep_room=DEEP_ROOM)
        self.assertEqual(plan["stage"], "deep_room")
        self.assertEqual(plan["mode"], "dig")
        self.assertEqual(plan["box"], list(DEEP_ROOM))

    def test_room_done_when_centre_open(self):
        self.assertIsNone(deep_dig_plan(
            DIG_SITE, "deep_room", deep_room=DEEP_ROOM,
            room_173_centre_class="passage"))
        self.assertIsNone(deep_dig_plan(
            DIG_SITE, "deep_room", deep_room=DEEP_ROOM,
            room_173_centre_class="open space"))

    def test_room_without_box_is_none(self):
        self.assertIsNone(deep_dig_plan(DIG_SITE, "deep_room"))
        # Wrong level: a z174 box is not a deep room.
        self.assertIsNone(deep_dig_plan(
            DIG_SITE, "deep_room",
            deep_room=DIG_SITE["room"]))

    # Malformed-input table: every row must return None, never
    # raise, never propose digging blind.
    def test_malformed_inputs(self):
        cases = [
            (None, None, None, None),
            ("site", "deep_stairs", None, None),
            ({}, "deep_stairs", None, None),
            ({"stairs": (95, 95), "room": DIG_SITE["room"],
              "surface_z": 175}, "deep_stairs", None, None),
            ({"stairs": (95, 95, True), "room": DIG_SITE["room"],
              "surface_z": 175}, "deep_stairs", None, None),
            ({"stairs": (95, 95, 175),
              "room": (92, 92, 174, 98, 98),
              "surface_z": 175}, "deep_stairs", None, None),
            ({"stairs": (95, 95, 175), "room": DIG_SITE["room"]},
             "deep_stairs", None, None),
            ({"stairs": (95, 95, 175), "room": DIG_SITE["room"],
              "surface_z": "175"}, "deep_stairs", None, None),
            (DIG_SITE, "stairs", None, None),
            (DIG_SITE, "room", None, None),
            (DIG_SITE, 42, None, None),
            (DIG_SITE, "deep_room", "not a box", None),
            (DIG_SITE, "deep_room", [92, 92, 173, 98, 98], None),
        ]
        for site, stage, room, cls in cases:
            with self.subTest(site=site, stage=stage):
                self.assertIsNone(
                    deep_dig_plan(site, stage, deep_room=room,
                                  room_173_centre_class=cls))


if __name__ == "__main__":
    unittest.main()
