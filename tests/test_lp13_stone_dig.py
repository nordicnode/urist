"""Offline tests for LP-13 deeper-stone dig (stone_dig.py).

No game needed. The live geometry: surface z175, down-stair at
(95, 95, 175) (example column — the daemon derives the real one),
room at z174, stone 0, room dug out. The deep dig carries the
stair column one level down on a ROOM-FLOOR tile beside the stair
(deep_xy) — never the stair column itself, which reads "passage"
and refuses a down-stair designation (live, decision 1034).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.stone_dig import (  # noqa: E402
    deep_column_tile,
    deep_dig_plan,
    deep_room_box,
    is_open,
)

DIG_SITE = {"stairs": (95, 95, 175),
            "room": (92, 92, 174, 98, 98, 174),
            "stage": "room", "surface_z": 175,
            "deep_xy": (95, 96)}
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


class TestDeepColumnTile(unittest.TestCase):
    def test_nearest_floor_tile_wins(self):
        # Live room (95, 96) and (96, 96) read "floor" at z174;
        # (95, 95) is the stair (passage). Nearest to the stair
        # wins; ties break by x then y.
        classes = {(95, 96): "floor", (96, 96): "floor",
                   (95, 95): "passage", (94, 96): "soil"}
        tile = deep_column_tile(
            DIG_SITE["room"], DIG_SITE["stairs"],
            lambda x, y, z: classes.get((x, y)))
        self.assertEqual(tile, (95, 96))

    def test_stair_tile_never_selected(self):
        # Even if the stair tile read "floor", it is excluded:
        # it is the up-stair landing, not a diggable floor.
        classes = {(95, 95): "floor"}
        tile = deep_column_tile(
            DIG_SITE["room"], DIG_SITE["stairs"],
            lambda x, y, z: classes.get((x, y)))
        self.assertIsNone(tile)

    def test_no_floor_tile_is_none(self):
        tile = deep_column_tile(
            DIG_SITE["room"], DIG_SITE["stairs"],
            lambda x, y, z: "soil")
        self.assertIsNone(tile)

    def test_unreadable_tiles_skipped(self):
        def _class_at(x, y, z):
            if (x, y) == (95, 96):
                raise ValueError("column read failed")
            return "floor" if (x, y) == (96, 96) else "soil"
        tile = deep_column_tile(
            DIG_SITE["room"], DIG_SITE["stairs"], _class_at)
        self.assertEqual(tile, (96, 96))

    def test_malformed_inputs(self):
        for room, stairs, fn in [
                (None, DIG_SITE["stairs"], lambda x, y, z: "floor"),
                (DIG_SITE["room"], None, lambda x, y, z: "floor"),
                (DIG_SITE["room"], DIG_SITE["stairs"], None),
                ((92, 92, 174, 98, 98), DIG_SITE["stairs"],
                 lambda x, y, z: "floor"),
                ("room", DIG_SITE["stairs"], lambda x, y, z: "floor"),
        ]:
            with self.subTest(room=room):
                self.assertIsNone(
                    deep_column_tile(room, stairs, fn))


class TestDeepDigPlan(unittest.TestCase):
    def test_starts_with_deep_stairs(self):
        plan = deep_dig_plan(DIG_SITE, None)
        self.assertEqual(plan["stage"], "deep_stairs")
        self.assertEqual(plan["mode"], "down-stair")
        # The room-floor tile (95, 96), NOT the stair column
        # (95, 95) — the column reads "passage" and a down-stair
        # designation refuses it (live, decision 1034).
        self.assertEqual(plan["box"], [95, 96, 174, 95, 96, 174])
        self.assertEqual(plan["surface_z"], 175)
        self.assertEqual(plan["entrance"], [95, 95])

    def test_upstairs_one_level_below(self):
        plan = deep_dig_plan(DIG_SITE, "deep_upstairs")
        self.assertEqual(plan["stage"], "deep_upstairs")
        self.assertEqual(plan["mode"], "up-stair")
        self.assertEqual(plan["box"], [95, 96, 173, 95, 96, 173])

    def test_missing_deep_xy_is_none(self):
        # No deep column tile: fail closed, never fall back to
        # the stair column (known-wrong).
        site = {k: v for k, v in DIG_SITE.items() if k != "deep_xy"}
        self.assertIsNone(deep_dig_plan(site, None))
        self.assertIsNone(deep_dig_plan(site, "deep_upstairs"))
        self.assertIsNone(deep_dig_plan(site, "deep_room",
                                        deep_room=DEEP_ROOM))

    def test_room_needs_the_z173_box(self):
        plan = deep_dig_plan(DIG_SITE, "deep_room",
                             deep_room=DEEP_ROOM)
        self.assertEqual(plan["stage"], "deep_room")
        self.assertEqual(plan["mode"], "dig")
        self.assertEqual(plan["box"], list(DEEP_ROOM))

    def test_room_done_when_centre_open(self):
        self.assertIsNone(deep_dig_plan(
            DIG_SITE, "deep_room", deep_room=DEEP_ROOM,
            deep_room_centre_class="passage"))
        self.assertIsNone(deep_dig_plan(
            DIG_SITE, "deep_room", deep_room=DEEP_ROOM,
            deep_room_centre_class="open space"))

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
                                  deep_room_centre_class=cls))

    def test_reason_names_actual_room_z(self):
        # G4 (S1, live 2026-12-02, decisions 147/150): the room
        # is at z54, the deep column at (92, 95, 54), surface_z
        # 55, entrance (93, 95). The reason must name z54, never
        # the Udibendok-era "z174" — the journal carried the stale
        # label while the fort dug at z54.
        s1_site = {"stairs": (93, 95, 55),
                   "room": (90, 92, 54, 92, 98, 54),
                   "stage": "room", "surface_z": 55,
                   "deep_xy": (92, 95)}
        plan = deep_dig_plan(s1_site, None)
        self.assertEqual(plan["box"], [92, 95, 54, 92, 95, 54])
        self.assertIn("z54 room", plan["reason"])
        self.assertIn("(92, 95, 54)", plan["reason"])
        self.assertNotIn("z174", plan["reason"])

    def test_deep_room_reason_names_level_below(self):
        # Same S1 site: the deep room is at z53, one level below
        # the z54 room — the reason names z53, never "z173".
        s1_site = {"stairs": (93, 95, 55),
                   "room": (90, 92, 54, 92, 98, 54),
                   "stage": "room", "surface_z": 55,
                   "deep_xy": (92, 95)}
        plan = deep_dig_plan(s1_site, "deep_room",
                             deep_room=(90, 92, 53, 92, 98, 53))
        self.assertEqual(plan["box"], [90, 92, 53, 92, 98, 53])
        self.assertIn("z53", plan["reason"])
        self.assertNotIn("z173", plan["reason"])


if __name__ == "__main__":
    unittest.main()
