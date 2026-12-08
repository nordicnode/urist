"""Offline tests for the digging gap (digging.py): the hazard +
reachability checks, completion verification, and area-derived dig
sites. No game needed: the column reads are stubbed.

The live shape (verified 2026-11-26 on Erushtathtat): a dwarf
stands on the FLOOR at the surface (z175 at the fort centre); the
solid earth below is soil (z174) then stone. A down-stair / channel
is designated on the FLOOR; a regular dig / up-stair on a WALL.
"""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import digging  # noqa: E402


def _col(x, y, strata):
    """A fake column.read_column return: {x, y, strata} where each
    stratum is {z0, z1, class}."""
    return {"x": x, "y": y, "strata": strata, "z_count": 197}


def _surface_col(x=97, y=97, below="soil"):
    """The fort-centre column: open sky above z175, floor at z175,
    soil at z174, stone below (or the given class at z174)."""
    return _col(x, y, [
        {"z0": 176, "z1": 196, "class": "air"},
        {"z0": 175, "z1": 175, "class": "floor"},
        {"z0": 174, "z1": 174, "class": below},
        {"z0": 0, "z1": 173, "class": "stone"},
    ])


def _tree_col(x=97, y=97):
    """The Udibendok surface tree trunk (live 2026-12-05): open
    sky above, a tree trunk at the surface level (z175-176),
    stone below. The trunk's WALL shape is what the column used
    to read as stone."""
    return _col(x, y, [
        {"z0": 177, "z1": 196, "class": "air"},
        {"z0": 175, "z1": 176, "class": "tree"},
        {"z0": 174, "z1": 174, "class": "stone"},
        {"z0": 0, "z1": 173, "class": "stone"},
    ])


def _areas():
    """Synthetic areas: a Surface of 2 blocks near the fort centre."""
    return {
        "areas": [
            {"id": "area_0001", "name": "Surface", "kind": "surface",
             "bbox": {"x0": 80, "y0": 80, "z0": 167,
                      "x1": 111, "y1": 111, "z1": 181},
             "blocks": 585},
            {"id": "area_0002", "name": "Cavern", "kind": "cavern",
             "bbox": {"x0": 0, "y0": 0, "z0": 19,
                      "x1": 31, "y1": 31, "z1": 113},
             "blocks": 1972},
        ],
        "surface_z": 175,
        "graph": {"area_0001": ["area_0002"],
                  "area_0002": ["area_0001"]},
    }


def _s1_wagon():
    """The S1 embark wagon, live 2026-12-02 (probe g3_probe2):
    Wagon #0, x94..96, y94..96, z55 — exactly over the derived
    dig site (95, 95, 55)."""
    return {"id": 0, "type": "Wagon", "type_id": 32,
            "x1": 94, "y1": 94, "x2": 96, "y2": 96, "z": 55,
            "center": [95, 95, 55]}


def _s1_col():
    """The S1 dig column, live 2026-12-02: GrassDarkFloor4 at z55,
    SoilWall at z54, OpenSpace at z56."""
    return _col(95, 95, [
        {"z0": 56, "z1": 196, "class": "air"},
        {"z0": 55, "z1": 55, "class": "floor"},
        {"z0": 54, "z1": 54, "class": "soil"},
        {"z0": 0, "z1": 53, "class": "stone"},
    ])


def _s1_areas():
    """S1-shaped areas: Surface bbox around the fort centre at z55."""
    return {
        "areas": [
            {"id": "area_0001", "name": "Surface", "kind": "surface",
             "bbox": {"x0": 80, "y0": 80, "z0": 50,
                      "x1": 111, "y1": 111, "z1": 60},
             "blocks": 585},
        ],
        "surface_z": 55,
        "graph": {"area_0001": []},
    }


class TestCheckDigSite(unittest.TestCase):
    def setUp(self):
        self.client = mock.Mock()

    def _check(self, col, x=97, y=97, z=175, mode="down-stair",
               areas=None, surface_z=None, entrance=None,
               allow_new_entrance=False, allow_cavern=False,
               buildings=None):
        with mock.patch.object(digging.column_mod, "read_column",
                               return_value=col):
            return digging.check_dig_site(
                self.client, x, y, z, mode, areas=areas,
                surface_z=surface_z, entrance=entrance,
                allow_new_entrance=allow_new_entrance,
                allow_cavern=allow_cavern, buildings=buildings)

    def test_down_stair_on_surface_is_ok(self):
        # The dig IS the planned entrance, so the §7.2 new-surface
        # gate does not apply.
        out = self._check(_surface_col(), entrance=(97, 97))
        self.assertTrue(out["ok"], out["reason"])
        self.assertTrue(out["reachable"])
        self.assertEqual(out["hazards"], [])

    def test_down_stair_over_magma_is_refused(self):
        col = _surface_col(below="soil")
        # Magma 2 levels below the floor (z173).
        col["strata"] = [
            {"z0": 176, "z1": 196, "class": "air"},
            {"z0": 175, "z1": 175, "class": "floor"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 173, "z1": 173, "class": "magma"},
            {"z0": 0, "z1": 172, "class": "stone"},
        ]
        out = self._check(col, entrance=(97, 97))
        self.assertFalse(out["ok"])
        self.assertIn("magma", out["reason"])
        self.assertTrue(any("magma" in h for h in out["hazards"]))

    def test_down_stair_over_aquifer_is_refused(self):
        col = _surface_col(below="aquifer")
        out = self._check(col, entrance=(97, 97))
        self.assertFalse(out["ok"])
        self.assertIn("aquifer", out["reason"])

    def test_down_stair_on_buried_soil_is_unreachable(self):
        # No open sky above: the floor is underground (a dug room
        # with no areas data to prove it is reachable).
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "floor"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        out = self._check(col)
        self.assertIsNone(out["reachable"])
        self.assertIn("unknown", out["reason"])

    def test_down_stair_buried_floor_under_floor_is_unknown(self):
        # A floor with another floor above it (a dug room under
        # the surface floor, a second story) is NOT on the surface:
        # the old _open_above counted 'floor' as open, so the tile
        # was declared reachable with no verification (found live
        # 2026-11-27 on the scratch fort's farm-room floor at
        # (82,82,49)). Without areas it is unknown, not reachable.
        col = _col(97, 97, [
            {"z0": 176, "z1": 176, "class": "floor"},
            {"z0": 175, "z1": 175, "class": "floor"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        out = self._check(col)
        self.assertIsNone(out["reachable"])
        self.assertIn("unknown", out["reason"])

    def test_reachable_area_without_a_surface_area(self):
        # S2 (area-label-lottery): no kind=="surface" area — the
        # fort's main region stands in, so a tile inside it is
        # reachable and a tile in a disconnected cavern is not.
        areas = {
            "areas": [
                {"id": "area_0001", "name": "Stockpile",
                 "kind": "stockpile",
                 "bbox": {"x0": 80, "y0": 80, "z0": 50,
                          "x1": 111, "y1": 111, "z1": 60},
                 "blocks": 585},
                {"id": "area_0002", "name": "Cavern", "kind": "cavern",
                 "bbox": {"x0": 0, "y0": 0, "z0": 19,
                          "x1": 31, "y1": 31, "z1": 113},
                 "blocks": 1972},
            ],
            "graph": {"area_0001": [], "area_0002": []},
        }
        self.assertTrue(
            digging._in_reachable_area(areas, 97, 97, 55))
        self.assertFalse(
            digging._in_reachable_area(areas, 10, 10, 55))

    def test_reachable_area_uses_the_last_surface_area(self):
        # Multi-surface fort (region5 has seven): the graph target
        # is the last surface area, as before — the area-label-lottery
        # fallback must not silently switch it to the first.
        areas = {
            "areas": [
                {"id": "area_0001", "name": "Surface A",
                 "kind": "surface",
                 "bbox": {"x0": 0, "y0": 0, "z0": 50,
                          "x1": 31, "y1": 31, "z1": 50},
                 "blocks": 10},
                {"id": "area_0002", "name": "Surface B",
                 "kind": "surface",
                 "bbox": {"x0": 160, "y0": 160, "z0": 50,
                          "x1": 191, "y1": 191, "z1": 50},
                 "blocks": 10},
                {"id": "area_0003", "name": "Room", "kind": "room",
                 "bbox": {"x0": 80, "y0": 80, "z0": 50,
                          "x1": 111, "y1": 111, "z1": 50},
                 "blocks": 100},
            ],
            "graph": {"area_0001": [], "area_0002": ["area_0003"],
                      "area_0003": ["area_0002"]},
        }
        # The room connects only to the last surface area.
        self.assertTrue(
            digging._in_reachable_area(areas, 97, 97, 50))
        # ...and to no other: drop the link and it is unreachable.
        areas["graph"] = {"area_0001": [], "area_0002": [],
                          "area_0003": []}
        self.assertFalse(
            digging._in_reachable_area(areas, 97, 97, 50))

    def test_down_stair_in_reachable_area_is_ok(self):
        # Underground floor, but the block is in the Surface area
        # (a dug room connected to the fort).
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "floor"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        # Block (6, 6) is in the Surface area; (97, 97) is in it.
        out = self._check(col, areas=_areas())
        self.assertTrue(out["ok"], out["reason"])
        self.assertTrue(out["reachable"])

    def test_down_stair_on_passage_in_reachable_area_is_ok(self):
        # LP-13, found live 2026-11-29 (decision 1005): the deep
        # down-stair stands on the up-stair landing at z174, which
        # reads "passage", not "floor" — a stair IS a surface a
        # dwarf can stand on, and refusing it strands the fort at
        # stone 0. Column: the surface down-stair above (z175,
        # passage), the landing itself (z174, passage), soil below.
        col = _col(95, 95, [
            {"z0": 175, "z1": 175, "class": "passage"},
            {"z0": 174, "z1": 174, "class": "passage"},
            {"z0": 173, "z1": 173, "class": "soil"},
            {"z0": 0, "z1": 172, "class": "stone"},
        ])
        out = self._check(col, x=95, y=95, z=174, areas=_areas(),
                          surface_z=175, entrance=(95, 95))
        self.assertTrue(out["ok"], out["reason"])
        self.assertTrue(out["reachable"])

    def test_down_stair_on_passage_without_areas_is_unknown(self):
        # Same landing, no areas data: standable (not refused as
        # "not a floor") but unproven — unknown, not reachable.
        col = _col(95, 95, [
            {"z0": 175, "z1": 175, "class": "passage"},
            {"z0": 174, "z1": 174, "class": "passage"},
            {"z0": 173, "z1": 173, "class": "soil"},
            {"z0": 0, "z1": 172, "class": "stone"},
        ])
        out = self._check(col, x=95, y=95, z=174, surface_z=175,
                          entrance=(95, 95))
        self.assertIsNone(out["reachable"])
        self.assertIn("unknown", out["reason"])
        self.assertNotIn("not a floor", out["reason"])

    def test_up_stair_under_water_is_refused(self):
        col = _col(97, 97, [
            {"z0": 176, "z1": 176, "class": "water"},
            {"z0": 175, "z1": 175, "class": "stone"},
            {"z0": 0, "z1": 174, "class": "stone"},
        ])
        out = self._check(col, z=175, mode="up-stair")
        self.assertFalse(out["ok"])
        self.assertIn("water", out["reason"])
    def test_up_stair_from_stair_above_is_ok(self):
        # Stairwell extension (clothing-weave-reachability, proved
        # live 2026-12-05): an up-stair at (85,85,48) whose tile
        # below is solid stone and whose tile above is the
        # down-stair at (85,85,49) -- the miner carves it standing
        # on the stair above, not from below. The old stands-below
        # model refused this and the extension rule could never
        # fire through dig_to_completion.
        col = _col(85, 85, [
            {"z0": 51, "z1": 196, "class": "air"},
            {"z0": 50, "z1": 50, "class": "floor"},
            {"z0": 49, "z1": 49, "class": "passage"},
            {"z0": 0, "z1": 48, "class": "stone"},
        ])
        out = self._check(col, x=85, y=85, z=48,
                          mode="up-stair", surface_z=50,
                          entrance=(85, 85))
        self.assertTrue(out["ok"], out["reason"])
        self.assertIn("stair above", out["reason"])

    def test_up_stair_without_access_is_refused(self):
        # Same column with no stair above and solid rock below:
        # no dwarf can stand anywhere to carve the up-stair.
        # Areas are passed so the check can determine (not merely
        # guess) the below-tile is unreachable -- without areas
        # the check returns unknown, never a refusal.
        col = _col(85, 85, [
            {"z0": 51, "z1": 196, "class": "air"},
            {"z0": 50, "z1": 50, "class": "floor"},
            {"z0": 0, "z1": 49, "class": "stone"},
        ])
        out = self._check(col, x=85, y=85, z=48,
                          mode="up-stair", surface_z=50,
                          entrance=(85, 85), areas=_areas())
        self.assertFalse(out["ok"])
        self.assertIn("no dwarf can reach", out["reason"])


    def test_dig_on_tree_trunk_is_refused(self):
        # Horizontal-surface-dig-vanishing (2026-12-05, live on
        # Udibendok): a tree trunk reads as WALL shape, so the
        # column used to call it stone and the gate passed a dig
        # on it — and the game dropped the designation within a
        # tick, queuing a FellTree job instead of a Dig job.
        out = self._check(_tree_col(), z=175, mode="dig",
                          surface_z=175, entrance=(97, 97))
        self.assertFalse(out["ok"])
        self.assertIn("tree trunk", out["reason"])
        self.assertIn("FellTree", out["reason"])

    def test_down_stair_on_tree_trunk_is_refused(self):
        # Same tile, any mode: the tile is a tree, not a floor.
        out = self._check(_tree_col(), z=175, mode="down-stair",
                          surface_z=175, entrance=(97, 97))
        self.assertFalse(out["ok"])
        self.assertIn("tree trunk", out["reason"])

    def test_ramp_on_tree_trunk_is_refused(self):
        out = self._check(_tree_col(), z=175, mode="ramp",
                          surface_z=175, entrance=(97, 97))
        self.assertFalse(out["ok"])
        self.assertIn("tree trunk", out["reason"])

    def test_column_failure_is_not_ok(self):
        with mock.patch.object(digging.column_mod, "read_column",
                               side_effect=ValueError("boom")):
            out = digging.check_dig_site(self.client, 97, 97, 175,
                                         "down-stair")
        self.assertFalse(out["ok"])
        self.assertIn("column read failed", out["reason"])

    def test_open_above_below_surface_z_is_not_surface(self):
        # Table 5 row 6: the surface_z parameter was never used —
        # open space above a tile far below the embark level (a
        # cavern floor, a dug room) was called "surface /
        # reachable" with no verification. With surface_z given,
        # such a tile falls through to the areas check; with no
        # areas it is unknown, not reachable.
        col = _col(97, 97, [
            {"z0": 151, "z1": 196, "class": "cavern space"},
            {"z0": 150, "z1": 150, "class": "floor"},
            {"z0": 149, "z1": 149, "class": "soil"},
            {"z0": 0, "z1": 148, "class": "stone"},
        ])
        out = self._check(col, z=150, surface_z=175)
        self.assertIsNone(out["reachable"])
        self.assertIn("unknown", out["reason"])
        # Without surface_z the old heuristic stands (open above
        # counts as surface) — backward compatible for callers
        # that cannot supply it.
        out = self._check(col, z=150)
        self.assertTrue(out["reachable"])

    def test_open_above_at_or_above_surface_z_is_surface(self):
        # A hilltop tile above the embark level is genuinely on
        # the surface, and so is the embark-level floor itself.
        col = _col(97, 97, [
            {"z0": 181, "z1": 196, "class": "air"},
            {"z0": 180, "z1": 180, "class": "floor"},
            {"z0": 179, "z1": 179, "class": "soil"},
            {"z0": 0, "z1": 178, "class": "stone"},
        ])
        out = self._check(col, z=180, surface_z=175,
                          entrance=(97, 97))
        self.assertTrue(out["ok"], out["reason"])
        self.assertTrue(out["reachable"])
        out = self._check(_surface_col(), z=175, surface_z=175)
        self.assertTrue(out["reachable"])

    def test_down_stair_on_wagon_tile_is_refused(self):
        # G3 (S1, live 2026-12-02): the derived stair tile
        # (95, 95, 55) is a clean floor with solid soil below and
        # open sky above — every column check passes — but the
        # embark wagon stands on it, and the game cancels the dig
        # ("Inappropriate dig square"). The site check refuses it
        # naming the wagon, before anything is designated.
        out = self._check(_s1_col(), x=95, y=95, z=55,
                          surface_z=55, entrance=(95, 95),
                          buildings=[_s1_wagon()])
        self.assertFalse(out["ok"])
        self.assertFalse(out["reachable"])
        self.assertIn("Wagon #0", out["reason"])
        self.assertIn("occupied", out["reason"])
        self.assertEqual(out["detail"]["building"],
                         {"type": "Wagon", "id": 0})

    def test_down_stair_on_wagon_tile_ok_without_buildings(self):
        # The gate only fires on buildings it can see: with no
        # buildings list the same tile passes (the pre-G3
        # behaviour), and the claim watch is the backstop.
        out = self._check(_s1_col(), x=95, y=95, z=55,
                          surface_z=55, entrance=(95, 95))
        self.assertTrue(out["ok"], out["reason"])
        self.assertTrue(out["reachable"])

    def test_malformed_building_entries_are_skipped(self):
        # A building entry without a rect, a non-dict entry, and a
        # rect with a non-int z never count as a cover — a bad
        # collect must not refuse every dig.
        bad = [{"id": 0, "type": "Wagon"},
               "junk",
               {"id": 1, "type": "Wagon", "x1": 94, "y1": 94,
                "x2": 96, "y2": 96, "z": "55"}]
        out = self._check(_s1_col(), x=95, y=95, z=55,
                          surface_z=55, entrance=(95, 95),
                          buildings=bad)
        self.assertTrue(out["ok"], out["reason"])
        # A building on another level does not cover the tile.
        other_z = [dict(_s1_wagon(), z=54)]
        out = self._check(_s1_col(), x=95, y=95, z=55,
                          surface_z=55, entrance=(95, 95),
                          buildings=other_z)
        self.assertTrue(out["ok"], out["reason"])
        # A stockpile beside the tile does not cover it either.
        beside = [{"id": 1, "type": "Stockpile",
                   "x1": 93, "y1": 82, "x2": 97, "y2": 86, "z": 55}]
        out = self._check(_s1_col(), x=95, y=95, z=55,
                          surface_z=55, entrance=(95, 95),
                          buildings=beside)
        self.assertTrue(out["ok"], out["reason"])


class TestNewSurfaceGate(unittest.TestCase):
    """§7.2: a dig that would open a new hole to open sky away
    from the planned entrance is refused."""

    def setUp(self):
        self.client = mock.Mock()

    def _check(self, col, x=97, y=97, z=175, mode="down-stair",
               entrance=None, allow_new_entrance=False):
        with mock.patch.object(digging.column_mod, "read_column",
                               return_value=col):
            return digging.check_dig_site(
                self.client, x, y, z, mode, entrance=entrance,
                allow_new_entrance=allow_new_entrance)

    def test_surface_down_stair_away_from_entrance_is_refused(self):
        # The §8.2 live case: (110, 111, 175) passed before the
        # gate existed; with an entrance known elsewhere it must
        # now refuse.
        out = self._check(_surface_col(), entrance=(50, 50))
        self.assertFalse(out["ok"])
        self.assertIn("new entrance", out["reason"])
        self.assertIn("50", out["reason"])

    def test_surface_down_stair_without_entrance_is_refused(self):
        # No entrance known: fail closed, every surface dig is
        # refused until the daemon derives one.
        out = self._check(_surface_col())
        self.assertFalse(out["ok"])
        self.assertIn("no planned entrance is known", out["reason"])

    def test_surface_down_stair_at_entrance_is_ok(self):
        out = self._check(_surface_col(), entrance=(97, 97))
        self.assertTrue(out["ok"], out["reason"])

    def test_entrance_as_three_tuple_is_ok(self):
        # The derived dig site stairs are (x, y, z); only x, y
        # matter for the gate.
        out = self._check(_surface_col(), entrance=(97, 97, 175))
        self.assertTrue(out["ok"], out["reason"])

    def test_malformed_entrance_is_no_entrance(self):
        # A malformed entrance is treated as none (fail closed),
        # never as a bypass.
        out = self._check(_surface_col(), entrance="bogus")
        self.assertFalse(out["ok"])
        out = self._check(_surface_col(), entrance=(97,))
        self.assertFalse(out["ok"])

    def test_surface_down_stair_deliberate_is_ok(self):
        # A deliberate new entrance / skylight, flagged per dig,
        # lifts the gate.
        out = self._check(_surface_col(), entrance=(50, 50),
                          allow_new_entrance=True)
        self.assertTrue(out["ok"], out["reason"])

    def test_surface_channel_away_from_entrance_is_refused(self):
        out = self._check(_surface_col(), mode="channel",
                          entrance=(50, 50))
        self.assertFalse(out["ok"])
        self.assertIn("new entrance", out["reason"])

    def test_surface_up_stair_away_from_entrance_is_refused(self):
        out = self._check(_surface_col(), mode="up-stair",
                          entrance=(50, 50))
        self.assertFalse(out["ok"])
        self.assertIn("new entrance", out["reason"])

    def test_surface_dig_into_wall_away_is_refused(self):
        # A horizontal dig into a surface wall opens a new
        # entrance in the hillside, same gate.
        col = _col(97, 97, [
            {"z0": 176, "z1": 196, "class": "air"},
            {"z0": 175, "z1": 175, "class": "stone"},
            {"z0": 0, "z1": 174, "class": "stone"},
        ])
        out = self._check(col, mode="dig", entrance=(50, 50))
        self.assertFalse(out["ok"])
        self.assertIn("new entrance", out["reason"])

    def test_below_surface_dig_is_not_a_new_entrance(self):
        # A dug-room floor one level below the surface, with real
        # open sky above the surface floor: the raw stratum above
        # the dig (z175) is the surface FLOOR, a solid cap, not
        # sky — so the §7.2 gate must not fire. (A merged-only
        # check would false-positive here: the surface floor
        # merges into the open-sky run.)
        col = _col(97, 97, [
            {"z0": 176, "z1": 196, "class": "air"},
            {"z0": 175, "z1": 175, "class": "floor"},
            {"z0": 174, "z1": 174, "class": "floor"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        with mock.patch.object(digging.column_mod, "read_column",
                               return_value=col):
            out = digging.check_dig_site(
                self.client, 97, 97, 174, "down-stair",
                areas=_areas(), surface_z=175, entrance=(50, 50))
        self.assertTrue(out["ok"], out["reason"])
        self.assertNotIn("new entrance", out["reason"])


class TestCavernGate(unittest.TestCase):
    """§7.3: a dig whose path hits a cavern-space tile is refused,
    unless deliberate guarded access."""

    def setUp(self):
        self.client = mock.Mock()

    def _cavern_col(self):
        # A 10-level open run (air z164-173) below the surface
        # floor: merged, it is "cavern space" (CAVERN_SPAN_LEVELS
        # is 10, surface_z is 175).
        return _col(97, 97, [
            {"z0": 176, "z1": 196, "class": "air"},
            {"z0": 175, "z1": 175, "class": "floor"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 164, "z1": 173, "class": "air"},
            {"z0": 0, "z1": 163, "class": "stone"},
        ])

    def _check(self, col, x=97, y=97, z=175, mode="down-stair",
               entrance=(97, 97), allow_cavern=False):
        with mock.patch.object(digging.column_mod, "read_column",
                               return_value=col):
            return digging.check_dig_site(
                self.client, x, y, z, mode, surface_z=175,
                entrance=entrance, allow_cavern=allow_cavern)

    def test_down_stair_over_cavern_is_refused(self):
        # The cavern top (z173) is 2 levels below the floor: in
        # the HAZARD_LOOKAHEAD path of a down-stair.
        out = self._check(self._cavern_col())
        self.assertFalse(out["ok"])
        self.assertIn("cavern", out["reason"])
        self.assertTrue(any("cavern" in h for h in out["hazards"]))

    def test_down_stair_over_cavern_with_allow_is_ok(self):
        out = self._check(self._cavern_col(), allow_cavern=True)
        self.assertTrue(out["ok"], out["reason"])

    def test_up_stair_into_cavern_is_refused(self):
        # Digging up from the stone at z163 into the cavern run
        # above (z164+).
        out = self._check(self._cavern_col(), z=163,
                          mode="up-stair")
        self.assertFalse(out["ok"])
        self.assertIn("cavern", out["reason"])

    def test_dig_into_cavern_space_is_refused(self):
        # A horizontal dig at a tile that IS cavern space.
        out = self._check(self._cavern_col(), z=168, mode="dig")
        self.assertFalse(out["ok"])
        self.assertIn("cavern", out["reason"])

    def test_short_open_run_is_not_a_cavern(self):
        # A 9-level open run is a dug room, not a cavern
        # (CAVERN_SPAN_LEVELS is 10) — the gate must not fire.
        col = _col(97, 97, [
            {"z0": 176, "z1": 196, "class": "air"},
            {"z0": 175, "z1": 175, "class": "floor"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 165, "z1": 173, "class": "air"},
            {"z0": 0, "z1": 164, "class": "stone"},
        ])
        out = self._check(col)
        self.assertTrue(out["ok"], out["reason"])


class TestCheckDigBox(unittest.TestCase):
    def setUp(self):
        self.client = mock.Mock()

    def test_dig_box_needs_an_open_neighbour(self):
        # A wall tile with open space beside it at the same z.
        wall = _col(97, 97, [
            {"z0": 174, "z1": 174, "class": "stone"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        open_col = _col(98, 97, [
            {"z0": 174, "z1": 174, "class": "open space"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])

        def _read(client, x, y):
            return open_col if (x, y) == (98, 97) else wall

        with mock.patch.object(digging.column_mod, "read_column",
                               side_effect=_read):
            out = digging.check_dig_box(
                self.client, (97, 97, 174, 97, 97, 174), "dig")
        self.assertTrue(out["ok"], out["reason"])

    def test_dig_box_buried_wall_is_refused(self):
        # A wall tile with solid rock on all four sides: no dwarf
        # can stand beside it to dig it.
        wall = _col(97, 97, [
            {"z0": 174, "z1": 174, "class": "stone"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        with mock.patch.object(digging.column_mod, "read_column",
                               return_value=wall):
            out = digging.check_dig_box(
                self.client, (97, 97, 174, 97, 97, 174), "dig")
        self.assertFalse(out["ok"])
        self.assertFalse(out["reachable"])

    def test_dig_box_on_tree_trunk_is_refused(self):
        # The gate refuses the box naming the tree tile; a
        # legitimate down-stair beside it still passes (the
        # existing surface tests).
        with mock.patch.object(digging.column_mod, "read_column",
                               return_value=_tree_col()):
            out = digging.check_dig_box(
                self.client, (97, 97, 175, 97, 97, 175), "dig",
                surface_z=175, entrance=(97, 97))
        self.assertFalse(out["ok"])
        self.assertIn("tree trunk", out["reason"])
        self.assertEqual(out["detail"]["tile"], [97, 97, 175])

    def test_dig_box_tree_neighbour_is_not_open(self):
        # A stone wall whose only same-z neighbour is a tree trunk
        # has no dwarf-standable tile beside it: a trunk is not
        # open space (and not a standable shape).
        wall = _col(97, 97, [
            {"z0": 174, "z1": 174, "class": "stone"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        tree = _tree_col(98, 97)

        def _read(client, x, y):
            return tree if (x, y) == (98, 97) else wall

        with mock.patch.object(digging.column_mod, "read_column",
                               side_effect=_read):
            out = digging.check_dig_box(
                self.client, (97, 97, 174, 97, 97, 174), "dig")
        self.assertFalse(out["ok"])
        self.assertFalse(out["reachable"])
        self.assertIn("no open tile beside it", out["reason"])

    def test_dig_box_on_wagon_tile_is_refused(self):
        # G3: the box check threads the buildings list through to
        # the per-tile check — the S1 wagon tile is refused naming
        # the wagon, while the tile beside the wagon passes.
        with mock.patch.object(digging.column_mod, "read_column",
                               return_value=_s1_col()):
            out = digging.check_dig_box(
                self.client, (95, 95, 55, 95, 95, 55), "down-stair",
                surface_z=55, entrance=(95, 95),
                buildings=[_s1_wagon()])
        self.assertFalse(out["ok"])
        self.assertIn("Wagon #0", out["reason"])
        self.assertEqual(out["detail"]["tile"], [95, 95, 55])
        with mock.patch.object(digging.column_mod, "read_column",
                               return_value=_s1_col()):
            out = digging.check_dig_box(
                self.client, (93, 95, 55, 93, 95, 55), "down-stair",
                surface_z=55, entrance=(93, 95),
                buildings=[_s1_wagon()])
        self.assertTrue(out["ok"], out["reason"])


class TestVerifyDig(unittest.TestCase):
    def setUp(self):
        self.client = mock.Mock()

    def _verify(self, dig_total, col, mode="down-stair",
                accept_water=False, before=None, after_shape=None):
        def _helper(client, name, params, timeout=30.0):
            if name == "probe_dig.lua":
                return {"ok": True, "dig_total": dig_total}
            raise AssertionError(name)

        def _shapes(client, tiles):
            if after_shape is None:
                return {}
            return {(97, 97, 175): (after_shape, 0)}

        with mock.patch.object(digging, "_run_helper",
                               side_effect=_helper), \
                mock.patch.object(digging.column_mod, "read_column",
                                  return_value=col), \
                mock.patch.object(digging, "tile_shapes",
                                  side_effect=_shapes):
            return digging.verify_dig(
                self.client, (97, 97, 175, 97, 97, 175), mode,
                accept_water=accept_water, before=before)

    def test_complete_when_designation_gone_and_terrain_changed(self):
        # The floor at z175 is now a stair (not a solid floor).
        # NOTE: the class is 'passage', not 'stair' — column.lua
        # classifies every STAIR_* / RAMP shape as 'passage', and
        # 'stair' is a class the game never emits; the old fixture
        # passed only because the negative check accepted anything
        # not in the bad set (2026-11-27, C4).
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "passage"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        out = self._verify(0, col)
        self.assertTrue(out["complete"], out["reason"])

    def test_stair_shapes_are_json_serializable(self):
        # Regression (dig-ok1-stone, live 2026-12-07/08): the
        # stair-mode "shapes" dict was keyed by (x, y, z) tuples;
        # dig_to_completion embeds this verify dict in its result
        # detail and the HTTP route json.dumps it verbatim, so
        # every stair dig over HTTP returned RPC_ERROR
        # (TypeError: keys must be str... not tuple) instead of
        # the result. Keys are "x,y,z" strings now; the whole
        # verify dict must round-trip through json.
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "passage"},
            {"z0": 0, "z1": 174, "class": "stone"},
        ])
        out = self._verify(0, col, before={(97, 97, 175): "FLOOR"},
                           after_shape="STAIR_DOWN")
        self.assertTrue(out["complete"], out["reason"])
        self.assertEqual(out["shapes"], {"97,97,175": "STAIR_DOWN"})
        self.assertEqual(json.loads(json.dumps(out)), out)

    def test_incomplete_when_designation_remains(self):
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "passage"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        out = self._verify(1, col)
        self.assertFalse(out["complete"])
        self.assertEqual(out["designations_left"], 1)

    def test_channel_air_is_dug_and_floor_is_not(self):
        # A channelled tile reads 'air'; a tile still reading
        # 'floor' is unchanged for channel mode.
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "air"},
            {"z0": 0, "z1": 174, "class": "stone"},
        ])
        out = self._verify(0, col, mode="channel")
        self.assertTrue(out["complete"], out["reason"])
        col = _surface_col()
        out = self._verify(0, col, mode="channel")
        self.assertFalse(out["complete"])
        self.assertIn("still floor", out["reason"])
        self.assertIn("want air", out["reason"])

    def test_ramp_passage_is_dug(self):
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "passage"},
            {"z0": 0, "z1": 174, "class": "stone"},
        ])
        out = self._verify(0, col, mode="ramp")
        self.assertTrue(out["complete"], out["reason"])

    def test_hidden_tile_is_not_dug(self):
        # C4: the old bad set listed the display label
        # 'hidden (unrevealed)', which column.lua never emits —
        # the raw class is 'hidden' (tile block nil) — so an
        # unrevealed tile passed as dug. It must fail in every
        # mode, as must a column with no stratum at z (None).
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "hidden"},
            {"z0": 0, "z1": 174, "class": "stone"},
        ])
        for mode in ("dig", "down-stair", "channel", "ramp"):
            out = self._verify(0, col, mode=mode)
            self.assertFalse(out["complete"], mode)
            self.assertIn("still hidden", out["reason"], mode)
        col = _col(97, 97, [
            {"z0": 0, "z1": 174, "class": "stone"},
        ])
        out = self._verify(0, col, mode="dig")
        self.assertFalse(out["complete"])
        self.assertIn("no column", out["reason"])

    def test_water_is_not_dug(self):
        # The old negative check accepted water and magma as dug
        # (neither was in the bad set) — a dug tile that hit water
        # is a flood, not a completed dig.
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "water"},
            {"z0": 0, "z1": 174, "class": "stone"},
        ])
        out = self._verify(0, col, mode="dig")
        self.assertFalse(out["complete"])
        self.assertIn("still water", out["reason"])

    def test_dig_mode_water_is_dug_when_accepted(self):
        # The drain tunnel fills as it is dug: a dug tile reading
        # "water" is the drain working, not a breach (live
        # 2026-12-04: the strict check timed out at 120 s on a
        # fully dug 81-tile tunnel). Only a caller that passes
        # accept_water gets this — the default stays strict (see
        # test_water_is_not_dug).
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "water"},
            {"z0": 0, "z1": 174, "class": "stone"},
        ])
        out = self._verify(0, col, mode="dig", accept_water=True)
        self.assertTrue(out["complete"], out["reason"])
        # Magma is never accepted: water only, never magma.
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "magma"},
            {"z0": 0, "z1": 174, "class": "stone"},
        ])
        out = self._verify(0, col, mode="dig", accept_water=True)
        self.assertFalse(out["complete"])
        self.assertIn("still magma", out["reason"])

    def test_unknown_mode_raises(self):
        # A mode with no expected class must fail loudly, never
        # silently pass. ('clear' has no job type and is rejected
        # by dig_to_completion before verify_dig is reached.)
        with self.assertRaises(ValueError):
            self._verify(0, _surface_col(), mode="clear")

    def test_incomplete_when_terrain_unchanged(self):
        col = _surface_col()
        out = self._verify(0, col)
        self.assertFalse(out["complete"])
        self.assertIn("still floor", out["reason"])

    def test_dig_mode_floor_is_dug(self):
        # A plain dig mines a wall out and leaves a FLOOR tile — the
        # room dig on the region5 fort (2026-11-27) "failed" for
        # 600 s with its designations gone and its tiles reading
        # 'floor', because the old code listed 'floor' as undug for
        # every mode. For mode "dig", floor IS the dug state.
        col = _surface_col()
        out = self._verify(0, col, mode="dig")
        self.assertTrue(out["complete"], out["reason"])

    def test_dig_mode_soil_is_not_dug(self):
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "soil"},
            {"z0": 0, "z1": 174, "class": "stone"},
        ])
        out = self._verify(0, col, mode="dig")
        self.assertFalse(out["complete"])
        self.assertIn("still soil", out["reason"])

    def test_already_stair_down_before_is_not_a_carve(self):
        # 2026-12-05 false positive: a down-stair designated on an
        # existing stair tile verified complete with no carve — the
        # tile already read 'passage' and zero designations were
        # left. With the before-state supplied, a tile already in
        # its post-dig shape fails: nothing was carved there. The
        # SHAPE is the before-state, not the column class: STAIR_UP
        # and STAIR_DOWN both read "passage".
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "passage"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        out = self._verify(0, col,
                           before={(97, 97, 175): "STAIR_DOWN"},
                           after_shape="STAIR_DOWN")
        self.assertFalse(out["complete"])
        self.assertIn("already STAIR_DOWN before the dig", out["reason"])
        self.assertIn("no carve observed", out["reason"])

    def test_fresh_tile_with_before_is_complete(self):
        # The same shape with a genuine carve: before the dig the
        # tile was a floor, now it is a down-stair.
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "passage"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        out = self._verify(0, col, before={(97, 97, 175): "FLOOR"},
                           after_shape="STAIR_DOWN")
        self.assertTrue(out["complete"], out["reason"])

    def test_extension_carve_verifies_and_cancel_does_not(self):
        # The stairwell extension: DownStair on a STAIR_UP tile is
        # a legitimate carve (LP-13) — its shape becomes
        # STAIR_UPDOWN, which the column class never shows (both
        # read "passage"). A cancelled extension leaves the tile
        # STAIR_UP: the class still reads "passage", so only the
        # after-shape tells the two apart.
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "passage"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        out = self._verify(0, col, before={(97, 97, 175): "STAIR_UP"},
                           after_shape="STAIR_UPDOWN")
        self.assertTrue(out["complete"], out["reason"])
        out = self._verify(0, col, before={(97, 97, 175): "STAIR_UP"},
                           after_shape="STAIR_UP")
        self.assertFalse(out["complete"])
        self.assertIn("still STAIR_UP", out["reason"])
        # The mirror: UpStair on a STAIR_DOWN tile extends upward.
        out = self._verify(0, col, mode="up-stair",
                           before={(97, 97, 175): "STAIR_DOWN"},
                           after_shape="STAIR_UPDOWN")
        self.assertTrue(out["complete"], out["reason"])

    def test_before_rule_covers_every_shape(self):
        # The flaw is in the shared path, not the mode: a tile
        # already in its post-dig shape before the designation
        # verifies complete with no carve. Each now fails with the
        # tile named.
        cases = [
            ("dig", "floor", "FLOOR", "FLOOR"),
            ("channel", "air", "RAMP_TOP", "RAMP_TOP"),
            ("up-stair", "passage", "STAIR_UP", "STAIR_UP"),
            ("up-down-stair", "passage", "STAIR_UPDOWN", "STAIR_UPDOWN"),
            ("ramp", "passage", "RAMP", "RAMP"),
        ]
        for mode, cls, prev, after in cases:
            col = _col(97, 97, [
                {"z0": 175, "z1": 175, "class": cls},
                {"z0": 0, "z1": 174, "class": "stone"},
            ])
            out = self._verify(0, col, mode=mode,
                               before={(97, 97, 175): prev},
                               after_shape=after)
            self.assertFalse(out["complete"], mode)
            self.assertIn(f"already {prev} before the dig",
                          out["reason"], mode)

    def test_before_unknown_is_not_a_failure(self):
        # A before-shape of None (the tile could not be read
        # before designation) is unknown, never a failure: the
        # check falls back to current shape.
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "passage"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        out = self._verify(0, col, before={(97, 97, 175): None},
                           after_shape="STAIR_DOWN")
        self.assertTrue(out["complete"], out["reason"])

    def test_unreadable_after_shape_fails_closed(self):
        # The shape probe failed (no shapes read): a stair carve
        # cannot be confirmed, so the check fails rather than
        # assuming the carve.
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "passage"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        out = self._verify(0, col, before={(97, 97, 175): "FLOOR"})
        self.assertFalse(out["complete"])
        self.assertIn("shape unreadable", out["reason"])

    def test_before_water_accepted_only_after_the_carve(self):
        # Drain case: a tile already open (a floor under water)
        # before the designation was already dug, so it fails even
        # with accept_water; a genuinely dug tunnel tile was a
        # wall before the carve, so it still verifies.
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "water"},
            {"z0": 0, "z1": 174, "class": "stone"},
        ])
        out = self._verify(0, col, mode="dig", accept_water=True,
                           before={(97, 97, 175): "FLOOR"})
        self.assertFalse(out["complete"])
        self.assertIn("already FLOOR before the dig", out["reason"])
        out = self._verify(0, col, mode="dig", accept_water=True,
                           before={(97, 97, 175): "WALL"})
        self.assertTrue(out["complete"], out["reason"])


class TestDeriveDigSite(unittest.TestCase):
    def test_derives_stairs_near_fort_centre(self):
        out = digging.derive_dig_site(_areas(), (97, 97), 175)
        x, y, z = out["stairs"]
        self.assertEqual(z, 175)
        # Inside the Surface bbox (x80..111, y80..111), at the fort
        # centre (it is already inside the bbox).
        self.assertEqual((x, y), (97, 97))
        x0, y0, z0, x1, y1, z1 = out["room"]
        self.assertEqual((z0, z1), (174, 174))
        self.assertEqual((x1 - x0, y1 - y0), (6, 6))
        # Table 5 row 6: the embark level rides with the site so
        # the dig action's site check can use it.
        self.assertEqual(out["surface_z"], 175)

    def test_no_surface_raises(self):
        with self.assertRaises(ValueError):
            digging.derive_dig_site({"areas": []}, (97, 97), 175)

    def test_derives_site_without_a_surface_area(self):
        # S2 (area-label-lottery): the fort's surface and fort are
        # one region labelled stockpile — no kind=="surface" area.
        # The dig site derives from the fort's main region instead
        # of raising; the stairs land on the fort centre as before.
        areas = {
            "areas": [
                {"id": "area_0001", "name": "Stockpile",
                 "kind": "stockpile",
                 "bbox": {"x0": 80, "y0": 80, "z0": 50,
                          "x1": 111, "y1": 111, "z1": 60},
                 "blocks": 585},
            ],
            "surface_z": 55,
            "graph": {"area_0001": []},
        }
        out = digging.derive_dig_site(areas, (95, 95), 55)
        self.assertEqual(out["stairs"], (95, 95, 55))
        self.assertEqual(out["room"], (92, 92, 54, 98, 98, 54))
        self.assertEqual(out["surface_z"], 55)

    def test_derives_off_the_wagon_tile(self):
        # G3 (S1, live 2026-12-02): the fort centre (95, 95) is
        # the wagon tile — deriving it retries a doomed dig
        # forever. With the buildings list the stair goes on the
        # nearest building-free tile: ring 2, (93, 95, 55) (the
        # live probe shows it FLOOR, no plant, no building, no
        # items), with the 7x7 room one level below it.
        out = digging.derive_dig_site(_s1_areas(), (95, 95), 55,
                                      buildings=[_s1_wagon()])
        self.assertEqual(out["stairs"], (93, 95, 55))
        self.assertEqual(out["room"], (90, 92, 54, 96, 98, 54))
        self.assertEqual(out["surface_z"], 55)
        self.assertIn("moved off", out["reason"])

    def test_derives_centre_without_buildings(self):
        # No buildings data: the old centre stands (the pre-G3
        # behaviour — the claim watch is the backstop).
        out = digging.derive_dig_site(_s1_areas(), (95, 95), 55)
        self.assertEqual(out["stairs"], (95, 95, 55))
        self.assertEqual(out["room"], (92, 92, 54, 98, 98, 54))

    def test_no_free_tile_raises(self):
        # Every tile in the Surface bbox is covered: no site to
        # derive (the daemon reads this as "no dig", never a
        # blind designation on a covered tile).
        areas = {"areas": [
            {"id": "area_0001", "name": "Surface", "kind": "surface",
             "bbox": {"x0": 94, "y0": 94, "z0": 55,
                      "x1": 96, "y1": 96, "z1": 55},
             "blocks": 9}],
            "surface_z": 55, "graph": {"area_0001": []}}
        with self.assertRaises(ValueError):
            digging.derive_dig_site(areas, (95, 95), 55,
                                    buildings=[_s1_wagon()])


class TestPlannerUsesDerivedSite(unittest.TestCase):
    def test_no_site_no_dig(self):
        from dfagent_harness.planner import decide
        state = {
            "status": {"date": "125-06-02", "year_tick": 169650,
                       "paused": True, "population": {"citizens": 10}},
            "stocks": {"drink_units": 9, "food_units": 25,
                       "wood_units": 211, "stone_units": 0},
            "units": {"citizens": [], "hostiles": []},
            "buildings": {"summary": [], "list": []},
            "jobs": {"list": []},
            "reports": {"announcements": []},
        }
        decisions = decide(state, dig_site=None)
        self.assertFalse(any(d.goal_key == "expansion:dig"
                             for d in decisions))

    def test_derived_site_digs_with_dig_to_completion(self):
        from dfagent_harness.planner import decide
        state = {
            "status": {"date": "125-06-02", "year_tick": 169650,
                       "paused": True, "population": {"citizens": 10}},
            "stocks": {"drink_units": 9, "food_units": 25,
                       "wood_units": 211, "stone_units": 0},
            # LP-stress: the dig gate needs a miner able to dig —
            # with no citizens at all the dig is held, not
            # proposed, so this site test carries one able miner.
            "units": {"citizens": [
                {"id": 1, "name": "Miner", "profession": "Miner",
                 "idle": True, "labors": ["MINE"],
                 "stress": {"level": 0, "category": 3}}],
                      "hostiles": []},
            "buildings": {"summary": [], "list": []},
            "jobs": {"list": []},
            "reports": {"announcements": []},
        }
        site = {"stairs": (97, 97, 175),
                "room": (94, 94, 174, 100, 100, 174)}
        decisions = decide(state, dig_site=site)
        digs = [d for d in decisions
                if d.goal_key == "expansion:dig"]
        self.assertEqual(len(digs), 1)
        self.assertEqual(digs[0].action, "dig_to_completion")
        self.assertEqual(digs[0].kwargs["box"],
                         [97, 97, 175, 97, 97, 175])
        self.assertEqual(digs[0].kwargs["mode"], "down-stair")


class TestProbeDigStateJobWalk(unittest.TestCase):
    # Source-level regression guard for the probe_dig_state job
    # count (2026-11-27): probe_dig_state.lua once read the jobs
    # with `ipairs(df.global.world.jobs.list)`. world.jobs.list is
    # a LINKED list, not a vector — ipairs over it yields nothing,
    # so n_jobs was always 0 and dig_jobs always empty, and
    # verify_dig's job read was blind. The same ipairs pattern in
    # the scratch farm watch scripts read 0 PlantSeeds jobs that
    # were in fact present, which briefly misled the farm-mystery
    # investigation into a "building-jobs-list" theory that was
    # wrong (jobs.lua's while-walk sees them). The helper itself
    # is exercised by test_digging_live.py; this pins the walk so
    # the mistake cannot silently return.
    def test_jobs_are_walked_as_a_linked_list(self):
        src = (Path(__file__).resolve().parent.parent / "src"
               / "dfagent_harness" / "lua"
               / "probe_dig_state.lua").read_text()
        self.assertIn("local node = df.global.world.jobs.list", src)
        self.assertIn("while node ~= nil", src)
        self.assertIn("node = node.next", src)
        self.assertNotIn("ipairs(df.global.world.jobs.list)", src)
        # The worker comes from dfhack.job.getWorker (the pattern
        # probe_postings.lua / watch.lua use): the job struct has no
        # usable .worker field, so `j.worker` always read nil.
        self.assertIn("dfhack.job.getWorker", src)
        self.assertNotIn("j.worker", src)


class TestCheckDigBoxShapeFallback(unittest.TestCase):
    """R2-14: the column model cannot see that a stair tile is
    standable (it reads as 'soil') nor that a shallow-flooded
    floor is standable (it reads as 'water') — both blocked a
    real drain whose miners could plainly stand there. The
    box-level shape fallback counts standable tiletype shapes
    in wadeable water; anything else still refuses."""

    def setUp(self):
        self.client = mock.Mock()
        self.wall = _col(97, 97, [
            {"z0": 174, "z1": 174, "class": "stone"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])

    def _box(self, shapes):
        with mock.patch.object(digging.column_mod, "read_column",
                               return_value=self.wall), \
                mock.patch.object(digging, "tile_shapes",
                                  return_value=shapes):
            return digging.check_dig_box(
                self.client, (97, 97, 174, 97, 97, 174), "dig")

    def test_stair_neighbour_passes(self):
        # The neighbour (98, 97) is a down-stair: its column
        # reads 'soil', but its tiletype shape is STAIR_DOWN.
        shapes = {(98, 97, 174): ("STAIR_DOWN", 0),
                  (96, 97, 174): ("WALL", 0),
                  (97, 96, 174): ("WALL", 0),
                  (97, 98, 174): ("WALL", 0)}
        out = self._box(shapes)
        self.assertTrue(out["ok"], out["reason"])
        self.assertIn("tiletype shape", out["reason"])

    def test_shallow_flooded_floor_passes(self):
        # The neighbour floor is under depth-2 water: wadeable.
        shapes = {(98, 97, 174): ("FLOOR", 2),
                  (96, 97, 174): ("WALL", 0),
                  (97, 96, 174): ("WALL", 0),
                  (97, 98, 174): ("WALL", 0)}
        out = self._box(shapes)
        self.assertTrue(out["ok"], out["reason"])

    def test_deep_flooded_floor_refuses(self):
        # The neighbour floor is under depth-5 water: drowning,
        # not standable — the fallback must not count it.
        shapes = {(98, 97, 174): ("FLOOR", 5),
                  (96, 97, 174): ("WALL", 0),
                  (97, 96, 174): ("WALL", 0),
                  (97, 98, 174): ("WALL", 0)}
        out = self._box(shapes)
        self.assertFalse(out["ok"])
        self.assertFalse(out["reachable"])

    def test_all_walls_still_refuses(self):
        shapes = {(98, 97, 174): ("WALL", 0),
                  (96, 97, 174): ("WALL", 0),
                  (97, 96, 174): ("WALL", 0),
                  (97, 98, 174): ("WALL", 0)}
        out = self._box(shapes)
        self.assertFalse(out["ok"])
        self.assertFalse(out["reachable"])

    def test_shape_probe_failure_fails_closed(self):
        out = self._box({})
        self.assertFalse(out["ok"])
        self.assertFalse(out["reachable"])


class TestCheckDigBoxReachableUnknown(unittest.TestCase):
    """H5 (2026-11-27, external review): a box whose tiles only
    said 'unknown' (reachable None) was reported reachable True.
    The per-tile verdict must propagate."""

    def setUp(self):
        self.client = mock.Mock()

    def _box(self, col, box=(97, 97, 175, 97, 97, 175),
             mode="down-stair", entrance=None):
        with mock.patch.object(digging.column_mod, "read_column",
                               return_value=col):
            return digging.check_dig_box(self.client, box, mode,
                                         entrance=entrance)

    def test_unknown_stays_unknown(self):
        # Buried floor, no open sky, no areas: the per-tile check
        # says reachable None (see
        # test_down_stair_on_buried_soil_is_unreachable).
        col = _col(97, 97, [
            {"z0": 175, "z1": 175, "class": "floor"},
            {"z0": 174, "z1": 174, "class": "soil"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        out = self._box(col)
        self.assertTrue(out["ok"], out["reason"])
        self.assertIsNone(out["reachable"])
        self.assertIn("unknown", out["reason"])

    def test_verified_stays_verified(self):
        out = self._box(_surface_col(), entrance=(97, 97))
        self.assertTrue(out["ok"], out["reason"])
        self.assertTrue(out["reachable"])


class TestMultiZBoxes(unittest.TestCase):
    """H8 (2026-11-27, external review): the Lua helpers only
    touch z0, so a multi-z box designated one layer while the
    Python side verified and reported the whole box. Boxes are
    one layer; a multi-z box is refused at the boundary."""

    def test_check_dig_box_refuses_multi_z(self):
        out = digging.check_dig_box(
            mock.Mock(), (97, 97, 175, 98, 98, 176), "dig")
        self.assertFalse(out["ok"])
        self.assertIn("one layer", out["reason"])

    def test_verify_dig_refuses_multi_z(self):
        with self.assertRaises(ValueError):
            digging.verify_dig(
                mock.Mock(), (97, 97, 175, 98, 98, 176), "dig")


class TestTileClassAt(unittest.TestCase):
    """tile_class_at / column_classes_at (LP-10): the dig staging
    read — one column read, classes per z, unknown on failure."""

    def test_classes_from_one_read(self):
        with mock.patch.object(digging.column_mod, "read_column",
                               return_value=_surface_col()) as read:
            out = digging.column_classes_at(mock.Mock(), 97, 97,
                                            [175, 174, 173])
        self.assertEqual(out, {175: "floor", 174: "soil",
                               173: "stone"})
        self.assertEqual(read.call_count, 1)

    def test_single_level(self):
        with mock.patch.object(digging.column_mod, "read_column",
                               return_value=_surface_col()):
            self.assertEqual(
                digging.tile_class_at(mock.Mock(), 97, 97, 175),
                "floor")

    def test_unreadable_is_none(self):
        with mock.patch.object(digging.column_mod, "read_column",
                               side_effect=Exception("no game")):
            self.assertIsNone(
                digging.tile_class_at(mock.Mock(), 97, 97, 175))
            self.assertEqual(
                digging.column_classes_at(mock.Mock(), 97, 97,
                                          [175, 174]),
                {175: None, 174: None})


class TestDeriveRoomBox(unittest.TestCase):
    """derive_room_box (LP-10): the largest §7.2-clean rectangle
    beside the stair (never containing it), min side 3."""

    # The live 7x7 map at z174 (probed 2026-11-29): 33 pass, 16
    # refused (§7.2 — trees on the surface above).
    _REFUSED = {
        (92, 94), (92, 95), (92, 96), (92, 98),
        (93, 94), (93, 96), (93, 97), (93, 98),
        (94, 93), (94, 94),
        (95, 92), (95, 93),
        (96, 92), (96, 93),
        (97, 93),
        (98, 92),
    }

    def _check(self, refused):
        def _fake(client, x, y, z, mode, **kw):
            return {"ok": (x, y) not in refused}
        return _fake

    def test_live_map_largest_clean_rectangle_beside_stair(self):
        with mock.patch.object(digging, "check_dig_site",
                               side_effect=self._check(self._REFUSED)):
            box = digging.derive_room_box(
                mock.Mock(), (95, 95, 175), 175, entrance=(95, 95))
        # South wins the tie (both 15 tiles; lowest x0): x94-98,
        # y96-98 — beside the stair, never containing it.
        self.assertEqual(box, (94, 96, 174, 98, 98, 174))

    def test_all_refused_returns_none(self):
        refused = {(x, y) for x in range(92, 99)
                   for y in range(92, 99)}
        with mock.patch.object(digging, "check_dig_site",
                               side_effect=self._check(refused)):
            self.assertIsNone(digging.derive_room_box(
                mock.Mock(), (95, 95, 175), 175, entrance=(95, 95)))

    def test_below_min_side_returns_none(self):
        # Only a 2x2 clean patch beside the stair: too small for a
        # farm plot (min side 3).
        refused = {(x, y) for x in range(92, 99)
                   for y in range(92, 99)
                   if (x, y) not in {(96, 95), (96, 96),
                                     (97, 95), (97, 96)}}
        with mock.patch.object(digging, "check_dig_site",
                               side_effect=self._check(refused)):
            self.assertIsNone(digging.derive_room_box(
                mock.Mock(), (95, 95, 175), 175, entrance=(95, 95)))

    def test_clean_area_not_touching_stair_returns_none(self):
        # A clean 3x3 far from the stair does not count: the room
        # must touch the stair landing (the open neighbour).
        refused = {(x, y) for x in range(92, 99)
                   for y in range(92, 99)
                   if (x, y) not in {(92, 92), (92, 93), (92, 94),
                                     (93, 92), (93, 93), (93, 94),
                                     (94, 92), (94, 93), (94, 94)}}
        with mock.patch.object(digging, "check_dig_site",
                               side_effect=self._check(refused)):
            self.assertIsNone(digging.derive_room_box(
                mock.Mock(), (95, 95, 175), 175, entrance=(95, 95)))
class TestPickSubtype(unittest.TestCase):
    """The pick is WEAPON subtype 7 (ITEM_WEAPON_PICK).

    Verified live 2026-12-02 on Udibendok: weapons[7] is PICK by
    direct raw-index read and the three subtype-7 items describe as
    copper picks, while subtype 6 is ITEM_WEAPON_CROSSBOW (all 13
    subtype-6 items describe as crossbows). The old "subtype 6 =
    PICK" came from printing (i-1) over a 0-based ipairs walk of
    the weapon raws, and it made probe_picks / equip_pick /
    spawn_pick select crossbows — the region2 "no pick" premise was
    built on the same error. These tests pin the value in both
    places so the off-by-one cannot come back silently.
    """

    def test_pick_subtype_is_seven(self):
        self.assertEqual(digging.PICK_SUBTYPE, 7)
        self.assertEqual(digging.NO_PICK_CLAIM_REASON,
                         "no miner holds a pick")
        # The slow-claim phrase must stay distinct from the
        # no-pick phrase: the planner blocks on the no-pick
        # phrase and never blocks on this one (2026-12-02,
        # Udibendok — a pick-holding miner took ~15-25k ticks
        # to claim, and the claim watch fired first with the
        # census reading held_by_citizen: 1).
        self.assertEqual(digging.PICK_HELD_UNCLAIMED_REASON,
                         "a citizen holds a pick but no miner "
                         "claimed the job")
        self.assertNotIn(digging.NO_PICK_CLAIM_REASON,
                         digging.PICK_HELD_UNCLAIMED_REASON)

    def test_lua_helpers_default_to_pick_subtype_seven(self):
        lua_dir = (Path(__file__).resolve().parent.parent
                   / "src" / "dfagent_harness" / "lua")
        for name in ("probe_picks.lua", "equip_pick.lua",
                     "spawn_pick.lua"):
            src = (lua_dir / name).read_text()
            self.assertIn("pick_subtype or 7", src,
                          f"{name} must default to subtype 7")
            self.assertNotIn("getSubtype() == 6", src,
                             f"{name} must not filter subtype 6")
            self.assertNotIn("WEAPON, 6,", src,
                             f"{name} must not create subtype 6")

    def test_act_dig_downstair_allows_stair_up(self):
        # A stairwell extends downward by designating a down-stair
        # on the up-stair below — the game converts it to an
        # up/down stair and spawns a normal CarveDownwardStaircase
        # job (proved live 2026-12-02, Udibendok job 12924). If
        # act_dig.lua only allows DownStair on FLOOR, the descent
        # stops after one level: the buried WALL below accepts the
        # designation but the game never spawns a job for it.
        lua_dir = (Path(__file__).resolve().parent.parent
                   / "src" / "dfagent_harness" / "lua")
        src = (lua_dir / "act_dig.lua").read_text()
        self.assertIn("DownStair = {FLOOR = true, STAIR_UP = true}",
                      src)


class TestPickCensus(unittest.TestCase):
    """digging.pick_census over probe_picks.lua output."""

    def _rec(self, subtype=7, in_play=True, forbid=False,
             on_ground=False, holder_citizen=False):
        return {"id": 1, "subtype": subtype, "in_play": in_play,
                "forbid": forbid, "on_ground": on_ground,
                "holder_citizen": holder_citizen}

    def test_live_udibendok_census(self):
        # The live 2026-12-02 census: three copper picks in play —
        # one forbidden on the ground, one unforbidden on the
        # ground, one held by a non-citizen — plus crossbows that
        # must not count.
        weapons = [
            self._rec(forbid=True, on_ground=True),
            self._rec(on_ground=True),
            {"id": 3, "subtype": 7, "in_play": True,
             "holder_citizen": False, "in_inventory": True},
            self._rec(subtype=6, on_ground=True),
            self._rec(subtype=6, in_play=False),
        ]
        self.assertEqual(digging.pick_census(weapons), {
            "in_play": 3, "on_ground": 1, "held_by_citizen": 0,
            "forbidden": 1})

    def test_held_pick_counts(self):
        weapons = [self._rec(holder_citizen=True),
                   self._rec(holder_citizen=True, on_ground=True)]
        # A held pick counts as held even when the flags also say
        # on_ground (the holder wins: it is in a dwarf's hands).
        self.assertEqual(digging.pick_census(weapons), {
            "in_play": 2, "on_ground": 0, "held_by_citizen": 2,
            "forbidden": 0})

    def test_off_site_picks_do_not_count(self):
        weapons = [self._rec(in_play=False, on_ground=True),
                   self._rec(in_play=False, holder_citizen=True)]
        self.assertEqual(digging.pick_census(weapons), {
            "in_play": 0, "on_ground": 0, "held_by_citizen": 0,
            "forbidden": 0})

    def test_string_keyed_dict_shape(self):
        # The Lua JSON encoder returns arrays as string-keyed dicts.
        weapons = {"1": self._rec(on_ground=True),
                   "2": self._rec(subtype=6, on_ground=True)}
        self.assertEqual(digging.pick_census(weapons), {
            "in_play": 1, "on_ground": 1, "held_by_citizen": 0,
            "forbidden": 0})

    def test_malformed_input_counts_as_no_picks(self):
        # Malformed-input table: a bad probe reads as "unknown",
        # never as "plenty" and never raises.
        for bad in (None, 7, "picks", True,
                    [None, "x", 42, {"subtype": "7"},
                     {"subtype": 7, "in_play": "yes"}]):
            with self.subTest(bad=bad):
                self.assertEqual(digging.pick_census(bad), {
                    "in_play": 0, "on_ground": 0,
                    "held_by_citizen": 0, "forbidden": 0})


class TestDesignationForSite(unittest.TestCase):
    """The one derived-site -> designation mapping shared by the
    live decider's rewrite and the HTTP action route. The route
    used to hand a no-box call to act(), which died as a
    transport TypeError while the snapshot told the model the
    harness would dig the site (live Arm A/B, 2026-12-05)."""

    def test_shallow_down_stair(self):
        box, mode, why = digging.designation_for_site({
            "stairs": [95, 96, 175]})
        self.assertEqual(box, [95, 96, 175, 95, 96, 175])
        self.assertEqual(mode, "down-stair")
        self.assertEqual(why, "")

    def test_shallow_upstairs(self):
        box, mode, _why = digging.designation_for_site({
            "stairs": [95, 96, 175], "stage": "upstairs"})
        self.assertEqual(box, [95, 96, 174, 95, 96, 174])
        self.assertEqual(mode, "up-stair")

    def test_shallow_room(self):
        room = [90, 90, 174, 92, 92, 174]
        box, mode, _why = digging.designation_for_site({
            "stairs": [95, 96, 175], "stage": "room",
            "room": room})
        self.assertEqual(box, room)
        self.assertEqual(mode, "dig")

    def test_deep_stairs(self):
        box, mode, _why = digging.designation_for_site({
            "stairs": [95, 96, 175], "deep": True,
            "deep_stage": "deep_stairs", "deep_xy": [96, 96],
            "room": [90, 90, 174, 92, 92, 174]})
        self.assertEqual(box, [96, 96, 174, 96, 96, 174])
        self.assertEqual(mode, "down-stair")

    def test_deep_upstairs(self):
        box, mode, _why = digging.designation_for_site({
            "stairs": [95, 96, 175], "deep": True,
            "deep_stage": "deep_upstairs", "deep_xy": [96, 96],
            "room": [90, 90, 174, 92, 92, 174]})
        self.assertEqual(box, [96, 96, 173, 96, 96, 173])
        self.assertEqual(mode, "up-stair")

    def test_deep_room(self):
        deep_room = [89, 89, 173, 91, 91, 173]
        box, mode, _why = digging.designation_for_site({
            "stairs": [95, 96, 175], "deep": True,
            "deep_stage": "deep_room", "deep_xy": [96, 96],
            "room": [90, 90, 174, 92, 92, 174],
            "deep_room": deep_room})
        self.assertEqual(box, deep_room)
        self.assertEqual(mode, "dig")

    def test_malformed_site_returns_the_named_why(self):
        cases = (
            (None, "no derived dig site"),
            ({}, "derived dig site has no stairs"),
            ({"stairs": [1, 2]}, "derived dig site has no stairs"),
            ({"stairs": [1, 2, True]},
             "derived dig site has no stairs"),
            ({"stairs": [1, 2, 3], "deep": True},
             "deep dig site has no known deep_stage"),
            ({"stairs": [1, 2, 3], "deep": True,
              "deep_stage": "deep_stairs"},
             "deep dig site has no deep_xy"),
            ({"stairs": [1, 2, 3], "deep": True,
              "deep_stage": "deep_stairs", "deep_xy": [1, 2]},
             "deep dig site has no room"),
            ({"stairs": [1, 2, 3], "stage": "room"},
             "derived dig site has no room"),
        )
        for site, why in cases:
            with self.subTest(site=site):
                box, mode, got = digging.designation_for_site(site)
                self.assertIsNone(box)
                self.assertIsNone(mode)
                self.assertEqual(got, why)


if __name__ == "__main__":
    unittest.main()
