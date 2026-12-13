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
    dig_gate,
    is_open,
    next_dig_plan,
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

    def test_unfinished_column_resumed_over_fresh_floor(self):
        # dig-ok1-stone, live 2026-12-08 scratch room map (z64
        # over z63): (92,96) passage/passage with the deep room
        # dug beside it, (93,95) passage/stone (down-stair dug,
        # up-stair not), (92,97) floor/stone. A daemon restart
        # re-derives deep_xy from scratch; the old nearest-floor
        # rule picked a fresh floor and carved another soil
        # down-stair (ok=1, stone 0) instead of finishing
        # (93,95). The unfinished column must win.
        classes = {(92, 96, 174): "passage",
                   (92, 96, 173): "passage",
                   (91, 96, 173): "floor",
                   (93, 95, 174): "passage",
                   (93, 95, 173): "stone",
                   (92, 97, 174): "floor",
                   (92, 97, 173): "stone"}
        room = (92, 92, 174, 98, 98, 174)
        tile = deep_column_tile(
            room, DIG_SITE["stairs"],
            lambda x, y, z: classes.get((x, y, z), "soil"))
        self.assertEqual(tile, (93, 95))

    def test_both_stairs_dug_room_unstarted_resumed(self):
        # Tier 2: passage/passage with solid neighbours below —
        # both stairs dug, deep room not started. Resumed over
        # a fresh floor; a column with open neighbours below
        # (room already dug) is complete and skipped.
        classes = {(94, 94, 174): "passage",
                   (94, 94, 173): "passage",
                   (92, 96, 174): "passage",
                   (92, 96, 173): "passage",
                   (91, 96, 173): "floor",
                   (95, 96, 174): "floor"}
        room = (92, 92, 174, 98, 98, 174)
        tile = deep_column_tile(
            room, DIG_SITE["stairs"],
            lambda x, y, z: classes.get((x, y, z), "stone"))
        self.assertEqual(tile, (94, 94))

    def test_completed_column_not_repicked(self):
        # Only a completed column (room dug beside it) and a
        # fresh floor: the floor wins, so a later stone
        # shortage digs a new column instead of deriving an
        # exhausted site forever.
        classes = {(92, 96, 174): "passage",
                   (92, 96, 173): "passage",
                   (91, 96, 173): "floor",
                   (95, 96, 174): "floor"}
        room = (92, 92, 174, 98, 98, 174)
        tile = deep_column_tile(
            room, DIG_SITE["stairs"],
            lambda x, y, z: classes.get((x, y, z), "stone"))
        self.assertEqual(tile, (95, 96))

    def test_fresh_column_prefers_solid_below(self):
        # Live scratch 2026-12-13: nearest floor sat over the
        # dug deep room; its room box overlapped dug space and
        # yielded ~1 boulder. A floor over undug stone wins
        # even when farther from the stair.
        classes = {(95, 96, 174): "floor",
                   (95, 96, 173): "floor",
                   (94, 94, 174): "floor",
                   (94, 94, 173): "stone",
                   (93, 94, 173): "stone",
                   (95, 94, 173): "stone",
                   (94, 93, 173): "stone",
                   (94, 95, 173): "stone"}
        tile = deep_column_tile(
            DIG_SITE["room"], DIG_SITE["stairs"],
            lambda x, y, z: classes.get((x, y, z), "soil"))
        self.assertEqual(tile, (94, 94))

    def test_fresh_floor_outside_room_box_selected(self):
        # Live scratch 2026-12-13: every room-floor tile was a
        # column/farm/stockpile and the site read exhausted at
        # stone 5u. Dug floor beside the room columns too.
        classes = {(99, 95, 174): "floor",
                   (99, 95, 173): "stone",
                   (98, 95, 173): "stone",
                   (100, 95, 173): "stone",
                   (99, 94, 173): "stone",
                   (99, 96, 173): "stone"}
        tile = deep_column_tile(
            DIG_SITE["room"], DIG_SITE["stairs"],
            lambda x, y, z: classes.get((x, y, z), "soil"))
        self.assertEqual(tile, (99, 95))

    def test_building_occupied_floor_never_selected(self):
        # Live scratch 2026-12-13: the underground farm plot's
        # floor reads "floor"; the nearest such tile (96,94,54)
        # under FarmPlot #17 was picked as the deep column and
        # the dig designation was refused every tick.
        classes = {(95, 96): "floor", (96, 96): "floor"}
        tile = deep_column_tile(
            DIG_SITE["room"], DIG_SITE["stairs"],
            lambda x, y, z: classes.get((x, y)),
            occupied={(95, 96), ("bad",), None})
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


class TestDigGate(unittest.TestCase):
    """dig_gate (ghost-slab-chain-stone-zero): the single
    definition of the stone-0 dig gates for planner.decide
    (rules 1d2/4a, §5) and the assembler slab suggestion. The
    summary shape is the planner _summary's (stone, has_stocks,
    citizen_list, picks); the site is the §5 shape from the
    planner slab tests (stairs (97, 97, 175), room z174)."""

    def _summary(self, stone=0, miner=True, category=3,
                 picks=None):
        citizens = []
        if miner:
            citizens.append({"id": 15196, "labors": ["MINE"],
                             "stress": {"level": 0,
                                        "category": category}})
        summary = {"has_stocks": True, "stone": stone,
                   "citizen_list": citizens,
                   "picks": picks if picks is not None else {}}
        return summary

    def _site(self):
        return {"stairs": (97, 97, 175),
                "room": (94, 94, 174, 100, 100, 174),
                "surface_z": 175}

    def test_gates_passing_returns_plan(self):
        gate = dig_gate(self._summary(), self._site())
        self.assertTrue(gate["ready"])
        self.assertTrue(gate["allowed"])
        self.assertFalse(gate["no_pick"])
        self.assertIsNone(gate["hold_reason"])
        self.assertEqual(gate["plan"], next_dig_plan(self._site()))

    def test_stone_present_does_not_bind(self):
        # Stone on hand: the gates do not bind (allowed stays
        # True, as §5 reads it) and no plan is offered.
        gate = dig_gate(self._summary(stone=5), self._site())
        self.assertFalse(gate["ready"])
        self.assertIsNone(gate["plan"])
        self.assertTrue(gate["allowed"])

    def test_no_stocks_does_not_bind(self):
        summary = self._summary()
        summary["has_stocks"] = False
        summary["stone"] = None
        gate = dig_gate(summary, self._site())
        self.assertFalse(gate["ready"])
        self.assertIsNone(gate["plan"])
        self.assertTrue(gate["allowed"])

    def test_no_able_miner_holds(self):
        gate = dig_gate(self._summary(miner=False), self._site())
        self.assertFalse(gate["ready"])
        self.assertIsNone(gate["plan"])
        self.assertFalse(gate["allowed"])
        self.assertIn("no miner able to dig", gate["hold_reason"])

    def test_breaking_miner_holds(self):
        gate = dig_gate(self._summary(category=0), self._site())
        self.assertFalse(gate["allowed"])
        self.assertIn("breaking point", gate["hold_reason"])

    def test_no_pick_holds(self):
        gate = dig_gate(
            self._summary(picks={"in_play": 0, "on_ground": 0,
                                 "held_by_citizen": 0,
                                 "forbidden": 0}),
            self._site())
        self.assertTrue(gate["allowed"])
        self.assertTrue(gate["no_pick"])
        self.assertFalse(gate["ready"])
        self.assertIsNone(gate["plan"])

    def test_unknown_picks_never_hold(self):
        # No picks section at all: unknown, never a hold.
        gate = dig_gate(self._summary(picks={}), self._site())
        self.assertFalse(gate["no_pick"])
        self.assertTrue(gate["ready"])

    def test_no_site_is_held_diagnosis(self):
        # Gates pass but no site can be named: ready stays True
        # with plan None — the slab chain reads that pair as the
        # held diagnosis ("slab:dig:held"), not silence (the
        # merged ghost-slab-stone-zero shape).
        gate = dig_gate(self._summary(), None)
        self.assertTrue(gate["allowed"])
        self.assertTrue(gate["ready"])
        self.assertIsNone(gate["plan"])

    def test_malformed_summary_never_raises(self):
        for bad in (None, "x", 42, []):
            gate = dig_gate(bad, self._site())
            self.assertFalse(gate["ready"])
            self.assertFalse(gate["allowed"])
            self.assertIsNotNone(gate["hold_reason"])

    def test_malformed_miner_record_is_held_not_crash(self):
        # GLM T3b-2 shape: a MINE holder whose stress record is
        # unreadable — the TypeError guard holds the dig and
        # names it, never raises out of the gate.
        summary = self._summary()
        summary["citizen_list"][0]["stress"] = "unreadable"
        gate = dig_gate(summary, self._site())
        self.assertFalse(gate["allowed"])
        self.assertFalse(gate["ready"])
        self.assertIn("unreadable", gate["hold_reason"])


if __name__ == "__main__":
    unittest.main()
