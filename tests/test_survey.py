"""Offline tests for the resource survey (design §5).

Fabricated raw survey.lua output on a 2x2x4-block map (32x32x4
tiles), fort at (5, 25, 3). The water L-shape is the discriminating
case for block-level nearest: its bbox contains the fort, so a
bbox-clamped "nearest" would wrongly read 0 tiles away; the real
nearest water tile is 10 tiles away.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import survey  # noqa: E402

# Block idx = (bz*yb + by)*xb + bx, xb = yb = 2.
RAW = {
    "x_blocks": 2, "y_blocks": 2, "z_count": 4,
    "x_count": 32, "y_count": 32,
    # L-shaped water body: (0,0,3) + (1,0,3) + (1,1,3) = 35 tiles.
    "water_blocks": [
        {"idx": 12, "tiles": 10, "max_depth": 7, "z": 3},
        {"idx": 13, "tiles": 20, "max_depth": 5, "z": 3},
        {"idx": 15, "tiles": 5, "max_depth": 7, "z": 3},
        # Separate small pool at (0,1,2), 5 tiles.
        {"idx": 10, "tiles": 5, "max_depth": 7, "z": 2},
    ],
    "water_total": 40,
    # One magma pool at (0,0,0).
    "magma_blocks": [{"idx": 0, "tiles": 100, "max_depth": 7, "z": 0}],
    "magma_total": 100,
    # Widespread mineral at (0,0,1) + one small vein at (1,1,1).
    "mineral_blocks": [
        {"idx": 4, "tiles": 6000, "z": 1},
        {"idx": 7, "tiles": 10, "z": 1},
    ],
    "mineral_total": 6010,
    "aquifer_total": 5,
    "aquifer_by_z": [0, 0, 5, 0],
    "soil_by_z": [0, 10, 20, 30],
    "stone_by_z": [100, 200, 300, 400],
    "plants": [
        {"species": "PECAN", "name": "pecan tree", "is_shrub": False,
         "count": 10, "x0": 0, "y0": 0, "z0": 3, "x1": 31, "y1": 31,
         "z1": 3, "nearest_pos": [6, 26, 3], "nearest_dist": 1},
        {"species": "KANIWA", "name": "kaniwa", "is_shrub": True,
         "count": 5, "x0": 0, "y0": 0, "z0": 3, "x1": 31, "y1": 31,
         "z1": 3, "nearest_pos": [5, 25, 3], "nearest_dist": 0},
    ],
    "scan_seconds": 1.5,
}

FORT = (5, 25, 3)


class TestDirectionWords(unittest.TestCase):
    def test_right_here(self):
        self.assertEqual(survey.direction_words(FORT, FORT), "right here")

    def test_singular(self):
        self.assertEqual(survey.direction_words((5, 25, 3), (4, 25, 3)),
                         "1 tile west")
        self.assertEqual(survey.direction_words((5, 25, 3), (5, 25, 2)),
                         "1 level below")

    def test_compound(self):
        self.assertEqual(
            survey.direction_words((5, 25, 3), (10, 20, 5)),
            "5 tiles east, 5 tiles north and 2 levels above")

    def test_chebyshev3d(self):
        self.assertEqual(survey.chebyshev3d((0, 0, 0), (3, 4, 2)), 4)


class TestBuildSurvey(unittest.TestCase):
    def setUp(self):
        self.s = survey.build_survey(
            RAW, fort=FORT, surface_blocks={10}, cavern_top_z=1,
            tick=1000)

    def test_water_bodies_flood_filled(self):
        self.assertEqual(len(self.s["water_bodies"]), 2)
        big = max(self.s["water_bodies"], key=lambda b: b["tiles"])
        self.assertEqual(big["tiles"], 35)
        self.assertEqual(big["blocks"], 3)

    def test_nearest_is_block_level_not_bbox(self):
        # The L-body's bbox contains the fort; a bbox clamp would say
        # 0 tiles away. The real nearest water tile is (5, 15, 3),
        # 10 tiles north of the fort.
        big = max(self.s["water_bodies"], key=lambda b: b["tiles"])
        self.assertEqual(big["nearest"]["pos"], [5, 15, 3])
        self.assertEqual(big["nearest"]["distance_tiles"], 10)

    def test_nearest_water_is_the_small_pool(self):
        line = self.s["summary"][0]
        self.assertIn("Nearest water: pool of 5 water tiles", line)
        self.assertIn("(5, 25, z2)", line)
        self.assertIn("1 tile away", line)

    def test_reachability_from_surface_blocks(self):
        by_tiles = {b["tiles"]: b for b in self.s["water_bodies"]}
        # The small pool's block is in the surface region.
        self.assertIs(by_tiles[5]["reachable"], True)
        # The L-body's blocks are not.
        self.assertIs(by_tiles[35]["reachable"], False)

    def test_mineral_widespread_vs_vein(self):
        names = {v["name"] for v in self.s["mineral_veins"]}
        self.assertIn("mineral-bearing rock (widespread, ore "
                      "unidentified)", names)
        self.assertIn("mineral vein (unidentified)", names)
        line = [ln for ln in self.s["summary"]
                if ln.startswith("Mineral:")][0]
        self.assertIn("starts right under the fort", line)
        self.assertIn("z1..z1", line)
        self.assertIn("identify it by mining a boulder", line)

    def test_magma_and_vertical(self):
        self.assertEqual(len(self.s["magma_bodies"]), 1)
        self.assertEqual(self.s["magma_bodies"][0]["name"],
                         "magma pool")
        self.assertEqual(self.s["vertical"]["depth_to_magma_levels"], 3)
        self.assertEqual(
            self.s["vertical"]["depth_to_first_cavern_levels"], 2)
        line = [ln for ln in self.s["summary"]
                if ln.startswith("Magma:")][0]
        self.assertIn("3 levels below the fort", line)

    def test_aquifer_levels(self):
        aq = self.s["aquifer"]
        self.assertEqual(aq["levels"], [{"z": 2, "blocks_showing": 5}])
        self.assertIn("light (per the embark warning)", aq["kind"])
        line = [ln for ln in self.s["summary"]
                if ln.startswith("Aquifer:")][0]
        self.assertIn("at z2..z2", line)

    def test_hazards_name_the_risk(self):
        hazards = " ".join(self.s["hazards"])
        self.assertIn("Magma pool 3 levels below the fort", hazards)
        self.assertIn("will breach lava", hazards)
        self.assertIn("Light aquifer at z2..z2", hazards)
        self.assertIn("First cavern 2 levels below", hazards)

    def test_plants_nearest_is_real(self):
        pecan = [p for p in self.s["plants"]
                 if p["species"] == "PECAN"][0]
        self.assertEqual(pecan["nearest"]["pos"], [6, 26, 3])
        self.assertEqual(pecan["nearest"]["distance_tiles"], 1)
        kaniwa = [p for p in self.s["plants"]
                  if p["species"] == "KANIWA"][0]
        self.assertEqual(kaniwa["nearest"]["distance_tiles"], 0)
        line = [ln for ln in self.s["summary"]
                if "gatherable shrubs" in ln][0]
        self.assertIn("kaniwa", line)
        self.assertIn("right here", line)

    def test_summary_covers_every_kind(self):
        joined = "\n".join(self.s["summary"])
        for head in ("Nearest water:", "Mineral:", "Magma:",
                     "Aquifer:", "Nearest gatherable shrubs:",
                     "Nearest trees:", "First cavern:"):
            self.assertIn(head, joined)

    def test_descriptions_are_plain_words(self):
        big = max(self.s["water_bodies"], key=lambda b: b["tiles"])
        self.assertIn("nearest point at (5, 15, z3)", big["description"])
        self.assertIn("10 tiles away", big["description"])

    def test_block_indices_for_the_overview(self):
        # The overview needs the water/magma block sets, not just
        # the bodies: the L-body blocks 12, 13, 15 + the pool 10;
        # the magma pool block 0.
        self.assertEqual(self.s["water_block_indices"], [10, 12, 13, 15])
        self.assertEqual(self.s["magma_block_indices"], [0])


# A tall map (2x2x16 blocks) with a live-like fort at z15, so
# "deep" (z1 < fort_z - 10) is reachable: block idx =
# (bz*yb + by)*xb + bx, xb = yb = 2.
TALL_RAW = {
    "x_blocks": 2, "y_blocks": 2, "z_count": 16,
    "x_count": 32, "y_count": 32,
    # Deep body at (0,0,0), 5 tiles — its block IS surface ground.
    "water_blocks": [
        {"idx": 0, "tiles": 5, "max_depth": 7, "z": 0},
        # Deep body at (1,0,1), 5 tiles — touches no surface block.
        {"idx": 5, "tiles": 5, "max_depth": 7, "z": 1},
        # Shallow body at (0,1,14), 5 tiles — touches no surface
        # block, but is not deep.
        {"idx": 58, "tiles": 5, "max_depth": 7, "z": 14},
    ],
    "water_total": 15,
    "magma_blocks": [],
    "magma_total": 0,
    "mineral_blocks": [],
    "mineral_total": 0,
    "aquifer_total": 0,
    "aquifer_by_z": [0] * 16,
    "soil_by_z": [0] * 16,
    "stone_by_z": [0] * 16,
    "plants": [],
    "scan_seconds": 1.5,
}

TALL_FORT = (5, 25, 15)


class TestSurveyCentreAndNames(unittest.TestCase):
    """The 2026-12-04 mismatches: distances measured from the
    default embark point instead of the live fort centre, and a
    water body named "underground lake" while its note said
    "open water on the surface"."""

    def test_summary_distances_use_the_passed_fort_centre(self):
        # Same raw survey, two forts: the named point moves with
        # the fort, and the distance is the hand-measured
        # Chebyshev distance from that fort — not from the
        # (97, 97, 175) default.
        from_fixture_fort = survey.build_survey(
            RAW, fort=FORT, surface_blocks={10}, cavern_top_z=1,
            tick=1000)
        moved = survey.build_survey(
            RAW, fort=(20, 20, 0), surface_blocks={10},
            cavern_top_z=1, tick=1000)
        self.assertEqual(moved["fort_centre"], [20, 20, 0])
        # Nearest water from (20, 20, 0) is the L-body: its block
        # (1,1,3) spans x16..31, y16..31, so the nearest tile is
        # (20, 20, 3) — 3 levels above, by hand.
        line = moved["summary"][0]
        self.assertIn("(20, 20, z3)", line)
        self.assertIn("3 tiles away", line)
        self.assertEqual(
            survey.chebyshev3d((20, 20, 0), (20, 20, 3)), 3)
        # And from the original fort the same body reads 10 away.
        big = max(from_fixture_fort["water_bodies"],
                  key=lambda b: b["tiles"])
        self.assertEqual(big["nearest"]["distance_tiles"], 10)
        self.assertEqual(
            survey.chebyshev3d(FORT, tuple(big["nearest"]["pos"])),
            10)

    def test_deep_body_touching_surface_ground_is_a_pool(self):
        # The flagged S2 shape: a body deep below the fort whose
        # block is in surface_blocks (the fort-region proxy) is
        # surface water by the note's own evidence — it must not
        # be named "underground lake".
        built = survey.build_survey(
            TALL_RAW, fort=TALL_FORT, surface_blocks={0},
            cavern_top_z=1, tick=1000)
        by_idx = {b["bbox"]["z0"]: b for b in built["water_bodies"]}
        deep_touching = by_idx[0]
        self.assertEqual(deep_touching["name"], "pool")
        self.assertIs(deep_touching["reachable"], True)
        self.assertIn("open water on the surface",
                      deep_touching["reachable_note"])

    def test_deep_body_touching_nothing_is_an_underground_lake(self):
        built = survey.build_survey(
            TALL_RAW, fort=TALL_FORT, surface_blocks={0},
            cavern_top_z=1, tick=1000)
        by_idx = {b["bbox"]["z0"]: b for b in built["water_bodies"]}
        deep_untouched = by_idx[1]
        self.assertEqual(deep_untouched["name"], "underground lake")
        self.assertIs(deep_untouched["reachable"], False)
        self.assertIn("not reachable on foot",
                      deep_untouched["reachable_note"])

    def test_shallow_body_touching_nothing_is_a_pool(self):
        # Depth alone does not make a lake underground: a shallow
        # body with no surface contact is still a pool.
        built = survey.build_survey(
            TALL_RAW, fort=TALL_FORT, surface_blocks={0},
            cavern_top_z=1, tick=1000)
        by_idx = {b["bbox"]["z0"]: b for b in built["water_bodies"]}
        shallow = by_idx[14]
        self.assertEqual(shallow["name"], "pool")

    def test_name_never_contradicts_the_note(self):
        # For every water body, in both surface-evidence and
        # no-area-data builds: "underground lake" never sits next
        # to "open water on the surface", and a reachable body is
        # never named underground.
        for surface_blocks in ({0}, None):
            built = survey.build_survey(
                TALL_RAW, fort=TALL_FORT,
                surface_blocks=surface_blocks, cavern_top_z=1,
                tick=1000)
            for b in built["water_bodies"]:
                if b["name"] == "underground lake":
                    self.assertNotIn(
                        "reachable on foot — open water on the surface",
                        b["reachable_note"])
                if b["reachable"] is True:
                    self.assertNotEqual(b["name"], "underground lake")

    def test_nearest_water_line_matches_hand_measurement(self):
        # Nearest water from (5, 5, 15) is the shallow body: its
        # block (0,1,14) spans x0..15, y16..31, so the nearest
        # tile is (5, 16, 14) — 11 tiles south, 1 level below:
        # Chebyshev max(0, 11, 1) = 11, by hand.
        built = survey.build_survey(
            TALL_RAW, fort=(5, 5, 15), surface_blocks={0},
            cavern_top_z=1, tick=1000)
        line = built["summary"][0]
        self.assertIn("pool of 5 water tiles", line)
        self.assertIn("(5, 16, z14)", line)
        self.assertIn("11 tiles away", line)
        self.assertEqual(
            survey.chebyshev3d((5, 5, 15), (5, 16, 14)), 11)


if __name__ == "__main__":
    unittest.main()
