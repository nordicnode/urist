"""Offline tests for the spatial model (world-model design §3).

The flood-fill, connectivity graph, labelling and path finding are
pure Python over a block scan, so they are tested here with synthetic
scans — no game required. Live behaviour (real slice rendering, the
real scan, area derivation on Erushtathtat) is covered by
tests/test_spatial_live.py.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import spatial  # noqa: E402


def _scan(xb, yb, zc, open_blocks, up_blocks=(), down_blocks=()):
    """Build a synthetic scan dict from block (bx, by, bz) tuples."""
    def idx(bx, by, bz):
        return (bz * yb + by) * xb + bx
    return {
        "x_blocks": xb, "y_blocks": yb, "z_count": zc,
        "x_count": xb * 16, "y_count": yb * 16,
        "total_blocks": xb * yb * zc,
        "open_blocks": len(open_blocks),
        "open": {idx(*b) for b in open_blocks},
        "up": {idx(*b) for b in up_blocks},
        "down": {idx(*b) for b in down_blocks},
        "scan_seconds": 0.0,
    }


def _state(buildings=(), citizens=(), tick=1000):
    return {
        "status": {"year_tick": tick},
        "buildings": {"list": list(buildings)},
        "units": {"citizens": list(citizens)},
        "map": {"size_tiles": [48, 48], "z_levels": 3},
    }


class TestFloodRegions(unittest.TestCase):
    def test_horizontal_neighbours_merge(self):
        scan = _scan(3, 3, 1, [(0, 0, 0), (1, 0, 0), (0, 1, 0)])
        regions = spatial._flood_regions(scan)
        self.assertEqual(len(regions), 1)
        self.assertEqual(len(regions[0]), 3)

    def test_separate_blocks_stay_separate(self):
        scan = _scan(3, 3, 1, [(0, 0, 0), (2, 2, 0)])
        regions = spatial._flood_regions(scan)
        self.assertEqual(len(regions), 2)

    def test_vertical_step_needs_a_stair(self):
        # Two open blocks stacked, no stair: NOT connected (a floor
        # above a floor is a ceiling, not a passage).
        scan = _scan(3, 3, 2, [(1, 1, 0), (1, 1, 1)])
        regions = spatial._flood_regions(scan)
        self.assertEqual(len(regions), 2)

    def test_vertical_step_with_up_stair_connects(self):
        scan = _scan(3, 3, 2, [(1, 1, 0), (1, 1, 1)],
                     up_blocks=[(1, 1, 0)])
        regions = spatial._flood_regions(scan)
        self.assertEqual(len(regions), 1)

    def test_vertical_step_with_down_stair_connects(self):
        scan = _scan(3, 3, 2, [(1, 1, 0), (1, 1, 1)],
                     down_blocks=[(1, 1, 1)])
        regions = spatial._flood_regions(scan)
        self.assertEqual(len(regions), 1)


class TestDeriveAreas(unittest.TestCase):
    def test_stockpile_is_authoritative(self):
        # A stockpile building in an open region labels it stockpile.
        scan = _scan(3, 3, 1, [(0, 0, 0), (1, 0, 0)])
        buildings = [{"id": 1, "type": "Stockpile", "type_id": 0,
                      "x1": 0, "y1": 0, "x2": 5, "y2": 5, "z": 0,
                      "center": [2, 2, 0]}]
        out = spatial.derive_areas(_state(buildings), scan)
        self.assertEqual(len(out["areas"]), 1)
        a = out["areas"][0]
        self.assertEqual(a["kind"], "stockpile")
        self.assertEqual(a["confidence"], 1.0)
        self.assertIn("stockpile x1", a["contents"]["buildings"])

    def test_bed_and_door_is_a_bedroom(self):
        scan = _scan(3, 3, 1, [(0, 0, 0), (1, 0, 0)])
        buildings = [
            {"id": 1, "type": "Bed", "type_id": 0,
             "x1": 0, "y1": 0, "x2": 0, "y2": 0, "z": 0,
             "center": [0, 0, 0]},
            {"id": 2, "type": "Door", "type_id": 0,
             "x1": 1, "y1": 0, "x2": 1, "y2": 0, "z": 0,
             "center": [1, 0, 0]},
        ]
        out = spatial.derive_areas(_state(buildings), scan)
        a = out["areas"][0]
        self.assertEqual(a["kind"], "room")
        self.assertEqual(a["name"], "Bedroom")

    def test_tables_and_chairs_is_a_dining_hall(self):
        scan = _scan(3, 3, 1, [(0, 0, 0)])
        buildings = [
            {"id": 1, "type": "Table", "type_id": 0,
             "x1": 0, "y1": 0, "x2": 0, "y2": 0, "z": 0,
             "center": [0, 0, 0]},
            {"id": 2, "type": "Chair", "type_id": 0,
             "x1": 1, "y1": 0, "x2": 1, "y2": 0, "z": 0,
             "center": [1, 0, 0]},
        ]
        out = spatial.derive_areas(_state(buildings), scan)
        self.assertEqual(out["areas"][0]["name"], "Dining Hall")

    def test_large_underground_region_is_a_cavern(self):
        # 10 open blocks below the surface, no buildings: cavern.
        blocks = [(x, y, 0) for x in range(5) for y in range(2)]
        scan = _scan(5, 5, 3, blocks)
        citizens = [{"pos": [40, 40, 2]}]
        out = spatial.derive_areas(_state(citizens=citizens), scan)
        kinds = {a["kind"] for a in out["areas"]}
        self.assertIn("cavern", kinds)
        cavern = [a for a in out["areas"]
                  if a["kind"] == "cavern"][0]
        self.assertEqual(cavern["blocks"], 10)

    def test_surface_region_holds_the_fort_centre(self):
        # The region holding a citizen is the surface, even when its
        # z-range dips below the citizens' lowest z (hills).
        scan = _scan(3, 3, 3, [(0, 0, 1), (1, 0, 1), (1, 0, 2)])
        citizens = [{"pos": [5, 5, 1]}]
        out = spatial.derive_areas(_state(citizens=citizens), scan)
        self.assertEqual(len(out["areas"]), 1)
        self.assertEqual(out["areas"][0]["kind"], "surface")

    def test_graph_links_adjacent_regions(self):
        # Two regions side by side, connected by a shared edge, but
        # separated into two regions by a closed block between them
        # that is open on one z only — instead, build two regions
        # that touch diagonally (no edge) vs side by side (edge).
        # Side by side regions ARE one region when both open, so the
        # graph edge arises between regions on different z-levels
        # linked by a stair: region A (z=0) and region B (z=1) touch
        # through the stair block.
        scan = _scan(3, 3, 2,
                     [(0, 0, 0), (1, 0, 0), (1, 0, 1), (2, 0, 1)],
                     up_blocks=[(1, 0, 0)])
        out = spatial.derive_areas(_state(), scan)
        # (1,0,0) has the up-stair, so all four blocks are ONE region.
        self.assertEqual(len(out["areas"]), 1)
        # Now without the stair the two z-levels are separate regions
        # with no edge between them (no passage).
        scan2 = _scan(3, 3, 2,
                      [(0, 0, 0), (1, 0, 0), (1, 0, 1), (2, 0, 1)])
        out2 = spatial.derive_areas(_state(), scan2)
        self.assertEqual(len(out2["areas"]), 2)
        graph = out2["graph"]
        self.assertEqual(graph[out2["areas"][0]["id"]], [])
        self.assertEqual(graph[out2["areas"][1]["id"]], [])

    def test_single_block_pockets_are_dropped(self):
        scan = _scan(4, 4, 1, [(0, 0, 0), (3, 3, 0)])
        out = spatial.derive_areas(_state(), scan)
        self.assertEqual(out["areas"], [])

    def test_surface_blocks_union_across_regions(self):
        # Table 5 row 7: with two surface regions (hilltop plus
        # fort-centre) the old assignment let whichever was
        # processed last win, and the survey's reachability proxy
        # ran against the wrong blocks. The set is the UNION.
        scan = _scan(5, 5, 3,
                     [(0, 0, 2), (1, 0, 2), (3, 3, 2), (4, 3, 2)])
        citizens = [{"pos": [5, 5, 2]}]
        out = spatial.derive_areas(_state(citizens=citizens), scan)
        self.assertEqual(len(out["areas"]), 2)
        self.assertTrue(all(a["kind"] == "surface"
                            for a in out["areas"]))
        # Block indices: (bz*yb + by)*xb + bx, xb = yb = 5.
        self.assertEqual(out["surface_blocks"], [50, 51, 68, 69])

    def test_surface_z_embark_pin_beats_miner_drift(self):
        # Table 5 row 8: the minimum citizen z drifts down as soon
        # as any miner works below the surface, but the embark
        # level never moves. With embark_z given it wins; without
        # it the old heuristic (minimum citizen z) stands.
        scan = _scan(3, 3, 3, [(0, 0, 1), (1, 0, 1)])
        citizens = [{"pos": [5, 5, 1]}, {"pos": [6, 6, 0]}]
        state = _state(citizens=citizens)
        self.assertEqual(spatial._surface_z(state, scan), 0)
        self.assertEqual(spatial._surface_z(state, scan, embark_z=1), 1)
        # derive_areas carries the pin through to surface_z.
        out = spatial.derive_areas(state, scan, embark_z=1)
        self.assertEqual(out["surface_z"], 1)


class TestLivedBlocks(unittest.TestCase):
    """derive_areas reports the lived blocks (flood detection,
    2026-12-04): the block indices of the non-surface areas
    holding buildings or citizens, plus the block dimensions so
    a tile maps to an index."""

    def test_stockpile_region_is_lived(self):
        scan = _scan(3, 3, 1, [(0, 0, 0), (1, 0, 0)])
        buildings = [{"id": 1, "type": "Stockpile", "type_id": 0,
                      "x1": 0, "y1": 0, "x2": 5, "y2": 5, "z": 0,
                      "center": [2, 2, 0]}]
        out = spatial.derive_areas(_state(buildings), scan)
        # Block indices: (bz*yb + by)*xb + bx, xb = yb = 3.
        self.assertEqual(out["lived_blocks"], [0, 1])
        self.assertEqual(out["x_blocks"], 3)
        self.assertEqual(out["y_blocks"], 3)

    def test_dug_region_with_a_citizen_is_lived(self):
        # Two regions: the surface (first citizen anchors it) and
        # a dug room below it holding the second citizen. Only
        # the dug room's blocks are lived — the surface is
        # excluded, like _fort_area_rects excludes it.
        scan = _scan(3, 3, 3,
                     [(0, 0, 2), (1, 0, 2), (0, 0, 0), (1, 0, 0)])
        citizens = [{"pos": [5, 5, 2]}, {"pos": [5, 5, 0]}]
        out = spatial.derive_areas(
            _state(citizens=citizens), scan, embark_z=2)
        kinds = {a["kind"] for a in out["areas"]}
        self.assertIn("surface", kinds)
        self.assertIn("dug", kinds)
        self.assertEqual(out["lived_blocks"], [0, 1])

    def test_cavern_and_surface_are_not_lived(self):
        # A cavern with no buildings and no citizen in its bbox:
        # open space, nobody lives there.
        blocks = [(x, y, 0) for x in range(5) for y in range(2)]
        scan = _scan(5, 5, 3, blocks)
        citizens = [{"pos": [40, 40, 2]}]
        out = spatial.derive_areas(_state(citizens=citizens), scan)
        self.assertEqual(out["lived_blocks"], [])
        # And a surface region holding a citizen is still not
        # lived blocks — the surface holds the brook, not rooms.
        scan2 = _scan(3, 3, 3, [(0, 0, 1), (1, 0, 1), (1, 0, 2)])
        out2 = spatial.derive_areas(
            _state(citizens=[{"pos": [5, 5, 1]}]), scan2)
        self.assertEqual(out2["areas"][0]["kind"], "surface")
        self.assertEqual(out2["lived_blocks"], [])

    def test_dropped_pockets_are_not_lived(self):
        scan = _scan(4, 4, 1, [(0, 0, 0), (3, 3, 0)])
        out = spatial.derive_areas(_state(), scan)
        self.assertEqual(out["areas"], [])
        self.assertEqual(out["lived_blocks"], [])


class TestFortCentreLottery(unittest.TestCase):
    """The warm-time label lottery (2026-12-04): _fort_centre was
    the first citizen's position, so area_0001 flipped stockpile
    (lived_blocks 565) vs surface (lived_blocks empty) depending
    on where that dwarf stood at daemon warm — and the flood scan
    + classification followed the label, not the fort. The centre
    is the buildings' centroid now, and the centre-to-surface
    override never fires on a region holding buildings.
    """

    def _b(self, bid, btype, center, subtype=None):
        b = {"id": bid, "type": btype, "type_id": 0,
             "x1": 0, "y1": 0, "x2": 5, "y2": 5, "z": center[2],
             "center": center}
        if subtype is not None:
            b["subtype"] = subtype
        return b

    def test_fort_centre_is_the_buildings_centroid(self):
        # Citizens scattered far from the fort must not move it.
        buildings = [self._b(1, "Bed", [10, 20, 5]),
                     self._b(2, "Bed", [30, 20, 5]),
                     self._b(3, "Bed", [20, 40, 5]),
                     # Malformed centres never anchor anything.
                     {"id": 4, "type": "Bed", "type_id": 0,
                      "x1": 0, "y1": 0, "x2": 0, "y2": 0, "z": 5,
                      "center": [1, 1]},
                     {"id": 5, "type": "Bed", "type_id": 0,
                      "x1": 0, "y1": 0, "x2": 0, "y2": 0, "z": 5,
                      "center": [1, 1, True]}]
        citizens = [{"pos": [100, 100, 9]}, {"pos": [0, 0, 0]}]
        state = _state(buildings, citizens)
        self.assertEqual(spatial._fort_centre(state), (20, 26, 5))

    def test_fort_centre_falls_back_to_first_citizen(self):
        # No buildings: the old derivation stands — a fort with
        # no buildings has no lived rooms to mislabel.
        citizens = [{"pos": [7, 8, 9]}, {"pos": [1, 1, 1]}]
        self.assertEqual(
            spatial._fort_centre(_state(citizens=citizens)), (7, 8, 9))

    def test_fort_centre_is_none_without_buildings_or_citizens(self):
        self.assertIsNone(spatial._fort_centre(_state()))

    def test_derive_areas_reports_the_fort_centre(self):
        # The survey measures from the centre the areas carry —
        # the buildings' centroid — not the embark-point default.
        buildings = [self._b(1, "Bed", [10, 20, 5]),
                     self._b(2, "Bed", [30, 20, 5]),
                     self._b(3, "Bed", [20, 40, 5])]
        scan = _scan(3, 3, 6, [(0, 1, 5), (1, 1, 5), (1, 2, 5),
                               (0, 0, 5)])
        out = spatial.derive_areas(_state(buildings), scan)
        self.assertEqual(out["fort_centre"], [20, 26, 5])

    def test_derive_areas_fort_centre_is_none_without_anchor(self):
        scan = _scan(3, 3, 1, [(0, 0, 0), (1, 0, 0)])
        out = spatial.derive_areas(_state(), scan)
        self.assertIsNone(out["fort_centre"])

    def test_stockpile_label_does_not_follow_the_first_citizen(self):
        # The S2 shape, synthetic: one region holding a stockpile
        # and the citizens. Whether the first citizen stands
        # inside the region or outside it, the label is stockpile
        # and the region's blocks are lived — the pre-fix code
        # labelled it surface when the first citizen stood inside.
        scan = _scan(3, 3, 1, [(0, 0, 0), (1, 0, 0)])
        buildings = [self._b(1, "Stockpile", [2, 2, 0])]
        inside = _state(buildings, [{"pos": [2, 2, 0]},
                                    {"pos": [5, 5, 0]}])
        outside = _state(buildings, [{"pos": [40, 40, 0]},
                                     {"pos": [2, 2, 0]}])
        for state in (inside, outside):
            out = spatial.derive_areas(state, scan)
            self.assertEqual(len(out["areas"]), 1)
            self.assertEqual(out["areas"][0]["kind"], "stockpile")
            self.assertEqual(out["lived_blocks"], [0, 1])

    def test_workshop_region_is_a_room_not_surface(self):
        # The gate is not stockpile-only: any region holding
        # buildings is labelled by its contents, never overridden
        # to surface by the centre.
        scan = _scan(3, 3, 1, [(0, 0, 0), (1, 0, 0)])
        buildings = [self._b(1, "Workshop", [2, 2, 0],
                             subtype="Carpenters")]
        state = _state(buildings, [{"pos": [2, 2, 0]}])
        out = spatial.derive_areas(state, scan)
        self.assertEqual(out["areas"][0]["kind"], "room")
        self.assertEqual(out["lived_blocks"], [0, 1])

    def test_surface_area_prefers_a_real_surface(self):
        areas = {"areas": [
            {"id": "area_0001", "kind": "stockpile",
             "bbox": {"x0": 0, "y0": 0, "z0": 63,
                      "x1": 191, "y1": 191, "z1": 69}},
            {"id": "area_0002", "kind": "surface",
             "bbox": {"x0": 0, "y0": 0, "z0": 70,
                      "x1": 191, "y1": 191, "z1": 70}},
        ]}
        self.assertEqual(
            spatial.surface_area(areas)["id"], "area_0002")

    def test_surface_area_falls_back_to_the_main_region(self):
        # S2: no surface area at all — the first (most relevant)
        # area stands in for the dig path. A malformed entry is
        # skipped, never picked.
        areas = {"areas": [
            "not-an-area",
            {"id": "area_0001", "kind": "stockpile",
             "bbox": {"x0": 0, "y0": 0, "z0": 63,
                      "x1": 191, "y1": 191, "z1": 69}},
            {"id": "area_0002", "kind": "cavern",
             "bbox": {"x0": 0, "y0": 0, "z0": 45,
                      "x1": 191, "y1": 191, "z1": 50}},
        ]}
        self.assertEqual(
            spatial.surface_area(areas)["id"], "area_0001")

    def test_surface_area_is_none_without_areas(self):
        self.assertIsNone(spatial.surface_area({"areas": []}))
        self.assertIsNone(spatial.surface_area({}))

    def test_building_free_region_below_surface_is_still_surface(self):
        # The override keeps its original job (hills): a region
        # holding no buildings, entirely below the surface pin,
        # is the surface when the centre falls in it. Without the
        # override it would read as a stairwell here.
        scan = _scan(3, 3, 3, [(0, 0, 0), (1, 0, 0)])
        citizens = [{"pos": [5, 5, 0]}]
        out = spatial.derive_areas(
            _state(citizens=citizens), scan, embark_z=2)
        self.assertEqual(out["areas"][0]["kind"], "surface")
        self.assertEqual(out["lived_blocks"], [])


class TestNoSurfaceFort(unittest.TestCase):
    """A fort with no surface area (S2): one connected region
    labelled stockpile by its contents. The main region stands
    in for the surface — for the survey proxy and the words.
    """

    def _no_surface_out(self):
        # Two z-levels joined by a stair, holding a stockpile:
        # labelled by its contents, so no area is a surface.
        # Block indices (xb = yb = 3): (0,0,0)=0, (1,0,0)=1,
        # (0,0,1)=9, (1,0,1)=10.
        scan = _scan(3, 3, 2,
                     [(0, 0, 0), (1, 0, 0), (0, 0, 1), (1, 0, 1)],
                     up_blocks=[(0, 0, 0)])
        buildings = [{"id": 1, "type": "Stockpile", "type_id": 0,
                      "x1": 0, "y1": 0, "x2": 5, "y2": 5, "z": 1,
                      "center": [2, 2, 1]}]
        return spatial.derive_areas(_state(buildings), scan)

    def test_surface_blocks_fall_back_to_main_region(self):
        out = self._no_surface_out()
        self.assertEqual(len(out["areas"]), 1)
        self.assertEqual(out["areas"][0]["kind"], "stockpile")
        self.assertEqual(out["surface_blocks"], [0, 1, 9, 10])
        # Only the proxy changes: the region keeps its label
        # and stays lived (it is not kind==surface).
        self.assertEqual(out["lived_blocks"], [0, 1, 9, 10])

    def test_derived_description_names_the_fort_start(self):
        out = self._no_surface_out()
        text = out["areas"][0]["description"]
        self.assertIn("This is where the fort starts.", text)
        self.assertIn("Above it is open sky.", text)
        self.assertNotIn("From the Surface: no path", text)

    def test_surface_blocks_empty_without_areas(self):
        out = spatial.derive_areas(_state(), _scan(3, 3, 1, []))
        self.assertEqual(out["areas"], [])
        self.assertEqual(out["surface_blocks"], [])


class TestSurfaceZPin(unittest.TestCase):
    """LP-10: the surface pin must survive a clear_timeline wipe.

    Live 2026-11-29 on Erushtathtat: the fort lives at z175 (all
    10 buildings, 389 shrubs), but areas.surface_z pinned 170 —
    Store.earliest_unit_z after the wipe returned whatever level
    a citizen (a miner) happened to stand on. The ground building
    z comes from the live observe state, so it is the pin now;
    the store value is only a fallback.
    """

    def _fort_buildings(self, n=10, z=175):
        return [{"id": i, "type": "Workshop", "type_id": 0,
                 "x1": 0, "y1": 0, "x2": 2, "y2": 2, "z": z,
                 "center": [40 + i, 40, z]} for i in range(n)]

    def _dug_in_buildings(self):
        # Udibendok (VG-53, live 2026-12-01): 7 buildings dug in
        # at z49 (FarmPlots 2/3/5, Carpenters, Beds) and 5 on the
        # surface at z50 (FarmPlot 1, Stills, Craftsdwarfs,
        # Kitchen). The modal is 49; the surface is 50.
        buildings = []
        for i in range(7):
            buildings.append({"id": i, "type": "Bed", "type_id": 0,
                              "x1": 0, "y1": 0, "x2": 0, "y2": 0,
                              "z": 49, "center": [40 + i, 40, 49]})
        for i in range(5):
            buildings.append({"id": 10 + i, "type": "Workshop",
                              "type_id": 0, "x1": 0, "y1": 0,
                              "x2": 2, "y2": 2, "z": 50,
                              "center": [40 + i, 50, 50]})
        return buildings

    def test_ground_building_z_beats_stale_embark_z(self):
        # The wipe case: earliest_unit_z is a mid-game miner level.
        scan = _scan(3, 3, 181, [(0, 0, 175)])
        citizens = [{"pos": [40, 40, 175]}, {"pos": [41, 41, 170]},
                    {"pos": [42, 42, 180]}]
        state = _state(self._fort_buildings(), citizens)
        self.assertEqual(spatial._surface_z(state, scan, embark_z=170),
                         175)

    def test_dug_in_fort_pins_surface_from_highest_corroborated(
            self):
        # VG-53: the modal is the dug-in level (49) while the
        # surface is 50 — the pin must be the highest level with
        # at least two buildings, not the most common one. The
        # stale embark_z (49, a mid-game underground citizen)
        # must not win either.
        scan = _scan(3, 3, 51, [(0, 0, 50)])
        citizens = [{"pos": [40, 40, 49]}, {"pos": [41, 41, 49]}]
        state = _state(self._dug_in_buildings(), citizens)
        self.assertEqual(spatial._surface_z(state, scan, embark_z=49),
                         50)
        out = spatial.derive_areas(state, scan, embark_z=49)
        self.assertEqual(out["surface_z"], 50)

    def test_lone_building_above_surface_is_ignored(self):
        # VG-53: one building a level above the fort (a tower, a
        # wall, one hill-slope workshop at surface_z + 1) is not
        # a ground floor — the surface stays where the buildings
        # corroborate it.
        scan = _scan(3, 3, 181, [(0, 0, 175)])
        citizens = [{"pos": [40, 40, 175]}]
        buildings = self._fort_buildings(n=5, z=175) + \
            self._fort_buildings(n=1, z=178)
        state = _state(buildings, citizens)
        self.assertEqual(spatial._surface_z(state, scan), 175)

    def test_single_surface_building_falls_back_to_modal(self):
        # Known limitation, pinned not fixed: with only ONE
        # building on the surface and the rest dug in, the
        # corroboration bar is not met and the modal (the dug-in
        # level) stands as the surface. The gather box still
        # probes the lone surface level — daemon._ground_levels
        # adds the max building z as a later candidate — but the
        # dig site and the farm rule read the modal until a
        # second surface building corroborates the level.
        scan = _scan(3, 3, 51, [(0, 0, 49)])
        citizens = [{"pos": [40, 40, 49]}]
        buildings = self._fort_buildings(n=7, z=49) + \
            self._fort_buildings(n=1, z=50)
        state = _state(buildings, citizens)
        self.assertEqual(spatial._surface_z(state, scan), 49)

    def test_fresh_embark_no_buildings_uses_embark_z(self):
        # Fresh embark: no buildings yet, the store pin is right.
        scan = _scan(3, 3, 181, [(0, 0, 175)])
        citizens = [{"pos": [40, 40, 175]}, {"pos": [41, 41, 175]}]
        state = _state(citizens=citizens)
        self.assertEqual(spatial._surface_z(state, scan, embark_z=175),
                         175)

    def test_fresh_embark_buildings_agree_with_embark_z(self):
        scan = _scan(3, 3, 181, [(0, 0, 175)])
        citizens = [{"pos": [40, 40, 175]}]
        state = _state(self._fort_buildings(), citizens)
        self.assertEqual(spatial._surface_z(state, scan, embark_z=175),
                         175)

    def test_no_buildings_no_embark_falls_back_to_citizen_min(self):
        # The old heuristic still stands when neither pin exists.
        scan = _scan(3, 3, 181, [(0, 0, 175)])
        citizens = [{"pos": [40, 40, 175]}, {"pos": [41, 41, 170]}]
        state = _state(citizens=citizens)
        self.assertEqual(spatial._surface_z(state, scan), 170)

    def test_wiped_store_still_pins_from_buildings(self):
        # clear_timeline emptied unit_history: embark_z is None.
        scan = _scan(3, 3, 181, [(0, 0, 175)])
        citizens = [{"pos": [40, 40, 170]}, {"pos": [41, 41, 180]}]
        state = _state(self._fort_buildings(), citizens)
        self.assertEqual(spatial._surface_z(state, scan, embark_z=None),
                         175)
        self.assertEqual(spatial._surface_z(state, scan), 175)

    def test_derive_areas_pins_surface_from_buildings(self):
        # End to end: stale embark_z=170, buildings at 175. The
        # region one level below the fort must label cavern, not
        # surface — with the stale pin it labelled surface. The
        # fort region itself holds 10 workshops, so since the
        # area-label-lottery fix it is labelled by its contents
        # (a workshop room), not overridden to surface by the
        # centre — the pin is what this test guards, and the dig
        # path reads the fort region via spatial.surface_area.
        fort_blocks = [(2, 2, 175), (2, 3, 175),
                       (3, 2, 175), (3, 3, 175)]
        dug_blocks = [(x, y, 174) for x in range(5)
                      for y in range(2)]
        scan = _scan(5, 5, 181, fort_blocks + dug_blocks)
        citizens = [{"pos": [40, 40, 175]}, {"pos": [41, 41, 170]}]
        out = spatial.derive_areas(
            _state(self._fort_buildings(), citizens), scan,
            embark_z=170)
        self.assertEqual(out["surface_z"], 175)
        by_z0 = {a["bbox"]["z0"]: a for a in out["areas"]}
        self.assertEqual(by_z0[174]["kind"], "cavern")
        self.assertEqual(by_z0[175]["kind"], "room")

    def test_malformed_scan_raises_not_silent_default(self):
        # No buildings, no citizens, no embark_z: the scan
        # heuristic is the only path left, and a scan without its
        # keys must raise, never silently default a level.
        with self.assertRaises(KeyError):
            spatial._surface_z(_state(), {})

    def test_malformed_building_centres_never_become_a_level(self):
        # Centres that are not 3-int lists are skipped, not
        # trusted: with nothing else to pin from, the malformed
        # scan still raises instead of returning a bogus level.
        buildings = [
            {"id": 1, "type": "Workshop", "center": [40, 40]},
            {"id": 2, "type": "Workshop",
             "center": ["a", "b", "c"]},
            {"id": 3, "type": "Workshop",
             "center": [40, 40, True]},
        ]
        with self.assertRaises(KeyError):
            spatial._surface_z(_state(buildings), {})

    def test_bool_embark_z_is_not_a_level(self):
        # True is an int in Python; it must not pin the surface
        # to z1. It falls through to the citizen minimum.
        scan = _scan(3, 3, 181, [(0, 0, 175)])
        citizens = [{"pos": [40, 40, 170]}]
        state = _state(citizens=citizens)
        self.assertEqual(spatial._surface_z(state, scan, embark_z=True),
                         170)


class TestGroundBuildingZ(unittest.TestCase):
    """ground_building_z / modal_building_z over untrusted input.

    The building list comes from the observe state (Lua JSON), so
    every malformed shape must be skipped, never trusted as a
    level and never a crash.
    """

    def test_malformed_entries_never_become_a_level(self):
        cases = [
            ("empty list", [], None),
            ("non-dict entries", ["nope", 42, None], None),
            ("short centre", [{"center": [40, 40]}], None),
            ("string coordinates",
             [{"center": ["a", "b", "c"]}], None),
            ("bool z", [{"center": [40, 40, True]}], None),
            ("bool x with valid z",
             [{"center": [True, 40, 50]},
              {"center": [40, 40, 50]}], 50),
            ("missing centre key", [{"type": "Bed"}], None),
            ("none centre", [{"center": None}], None),
            ("float z", [{"center": [40, 40, 50.5]}], None),
            ("mixed valid and malformed",
             [{"center": [40, 40]}, {"center": [40, 40, 49]},
              {"center": [41, 40, 49]}, {"center": ["x", 40, 50]}],
             49),
        ]
        for name, buildings, expected in cases:
            with self.subTest(name=name):
                self.assertEqual(
                    spatial.ground_building_z(buildings), expected)
                self.assertEqual(
                    spatial.modal_building_z(buildings), expected)
                self.assertEqual(
                    spatial.max_building_z(buildings), expected)

    def test_highest_corroborated_beats_modal(self):
        buildings = ([{"center": [40 + i, 40, 49]} for i in range(7)]
                     + [{"center": [40 + i, 50, 50]} for i in range(5)])
        self.assertEqual(spatial.ground_building_z(buildings), 50)
        self.assertEqual(spatial.modal_building_z(buildings), 49)

    def test_no_corroboration_falls_back_to_modal(self):
        # One building per level: nothing corroborates, so the
        # modal (first-inserted max on the tie) stands.
        buildings = [{"center": [40, 40, 49]},
                     {"center": [41, 40, 50]}]
        self.assertEqual(spatial.modal_building_z(buildings), 49)
        self.assertEqual(spatial.ground_building_z(buildings), 49)
        self.assertEqual(spatial.max_building_z(buildings), 50)


class TestFindPath(unittest.TestCase):
    def test_path_through_the_graph(self):
        graph = {"a": ["b"], "b": ["a", "c"], "c": ["b"]}
        self.assertEqual(spatial.find_path(graph, "a", "c"),
                         ["a", "b", "c"])

    def test_no_path_returns_none(self):
        graph = {"a": [], "b": []}
        self.assertIsNone(spatial.find_path(graph, "a", "b"))

    def test_same_area(self):
        graph = {"a": ["b"]}
        self.assertEqual(spatial.find_path(graph, "a", "a"), ["a"])

    def test_unknown_area(self):
        graph = {"a": ["b"]}
        self.assertIsNone(spatial.find_path(graph, "a", "zzz"))


class TestLabeledGrid(unittest.TestCase):
    def test_rulers_label_every_column_and_row(self):
        labeled = spatial._labeled_grid([".#T", "..*", "T.."], 77, 175)
        # Two header lines (tens, then ones of x) + one row per y.
        self.assertEqual(len(labeled), 5)
        self.assertEqual(labeled[0], "    777")
        self.assertEqual(labeled[1], "    789")
        self.assertEqual(labeled[2], "175 .#T")
        self.assertEqual(labeled[4], "177 T..")

    def test_rulers_cross_a_hundred(self):
        labeled = spatial._labeled_grid([".."], 99, 175)
        self.assertEqual(labeled[0], "    90")
        self.assertEqual(labeled[1], "    90")


class TestAdjacentText(unittest.TestCase):
    def test_below_with_water_warns(self):
        text = spatial._adjacent_text(
            "Below", {"z": 174, "open": 60, "solid": 1520,
                      "water": 42, "magma": 0, "hidden": 18})
        self.assertIn("Below (z174):", text)
        self.assertIn("1520 solid rock", text)
        self.assertIn("42 water tiles", text)
        self.assertIn("Water sits directly below", text)
        self.assertIn("will let water in", text)

    def test_below_with_magma_warns(self):
        text = spatial._adjacent_text(
            "Below", {"z": 13, "open": 0, "solid": 0,
                      "water": 0, "magma": 400, "hidden": 0})
        self.assertIn("Magma sits directly below", text)
        self.assertIn("will breach lava", text)

    def test_open_below_notes_the_drop(self):
        text = spatial._adjacent_text(
            "Below", {"z": 100, "open": 500, "solid": 0,
                      "water": 0, "magma": 0, "hidden": 0})
        self.assertIn("Open space directly below", text)

    def test_out_of_range_is_honest(self):
        self.assertIn("the map ends here",
                      spatial._adjacent_text("Above", None))


def _area(aid="area_0001", name="Surface", kind="surface",
          bbox=None, purpose="the embark surface, open ground",
          contents=None, connections=(), blocks=586, conf=0.9):
    return {
        "id": aid, "name": name, "kind": kind,
        "bbox": bbox or {"x0": 80, "y0": 80, "z0": 175,
                         "x1": 111, "y1": 111, "z1": 181},
        "purpose": purpose, "contents": contents or {},
        "connections": list(connections), "blocks": blocks,
        "confidence": conf, "derived_at_tick": 1000, "stale": False,
    }


def _survey():
    return {
        "vertical": {"fort_z": 175,
                     "depth_to_magma_levels": 161,
                     "magma_top_z": 14,
                     "depth_to_first_cavern_levels": 62,
                     "first_cavern_top_z": 113},
        "aquifer": {"levels": [{"z": 164, "blocks_showing": 7}],
                    "total_blocks": 7},
    }


class TestDescribeArea(unittest.TestCase):
    def test_surface_description(self):
        areas = [_area()]
        text = spatial.describe_area(
            areas[0], areas, {"area_0001": []},
            survey=_survey(), fort_centre=(97, 97, 175))
        self.assertIn("The Surface (surface):", text)
        self.assertIn("x80..x111, y80..y111, z175..z181", text)
        self.assertIn("586 blocks", text)
        self.assertIn("It holds the fort centre.", text)
        self.assertIn("This is where the fort starts.", text)
        self.assertIn("Above it is open sky.", text)
        self.assertIn("first cavern starts 62 levels below", text)
        self.assertIn("aquifer layer sits at z164, 11 levels below",
                      text)
        self.assertIn("magma sea (top at z14)", text)

    def test_cavern_description_with_no_path(self):
        surface = _area()
        cavern = _area("area_0002", "Cavern", "cavern",
                       {"x0": 0, "y0": 0, "z0": 19,
                        "x1": 191, "y1": 191, "z1": 113},
                       "open underground space, unclaimed",
                       blocks=1972, conf=0.6)
        areas = [surface, cavern]
        text = spatial.describe_area(
            cavern, areas, {"area_0001": [], "area_0002": []},
            survey=_survey(), fort_centre=(97, 97, 175))
        self.assertIn("The Cavern (cavern):", text)
        self.assertIn("From the Surface: no path", text)
        self.assertIn("sealed off by solid rock", text)
        self.assertIn("Below it is solid rock for 5 levels, then "
                      "the magma sea", text)
        self.assertIn("derived from the buildings and shape "
                      "(confidence 0.6)", text)

    def test_path_from_surface_is_named(self):
        surface = _area()
        stair = _area("area_0002", "Stairwell", "stairwell",
                      {"x0": 96, "y0": 96, "z0": 170,
                       "x1": 97, "y1": 97, "z1": 175},
                      "vertical passage between levels",
                      blocks=4, conf=0.6)
        cavern = _area("area_0003", "Cavern", "cavern",
                       {"x0": 0, "y0": 0, "z0": 19,
                        "x1": 191, "y1": 191, "z1": 113},
                       "open underground space, unclaimed",
                       blocks=1972, conf=0.6)
        areas = [surface, stair, cavern]
        graph = {"area_0001": ["area_0002"],
                 "area_0002": ["area_0001", "area_0003"],
                 "area_0003": ["area_0002"]}
        text = spatial.describe_area(cavern, areas, graph)
        self.assertIn("From the Surface: Surface → Stairwell → "
                      "Cavern.", text)

    def test_area_with_buildings_and_units(self):
        hall = _area("area_0002", "Dining Hall", "room",
                     {"x0": 96, "y0": 90, "z0": 174,
                      "x1": 100, "y1": 94, "z1": 174},
                     "eating and socialising; tables and chairs",
                     {"buildings": ["table x4", "chair x4"],
                      "units_present": 3},
                     connections=["area_0001"], blocks=2, conf=0.7)
        text = spatial.describe_area(hall, [_area(), hall],
                                     {"area_0001": ["area_0002"],
                                      "area_0002": ["area_0001"]},
                                     fort_centre=(97, 97, 175))
        self.assertIn("buildings: table x4, chair x4", text)
        self.assertIn("3 dwarfs inside", text)

    def _no_surface_areas(self):
        # S2 shape, as plain area dicts: the main region is a
        # stockpile whose top reaches the surface (z175), and
        # a disconnected cavern below it.
        stockpile = _area(
            "area_0001", "Stockpile", "stockpile",
            {"x0": 80, "y0": 80, "z0": 170,
             "x1": 111, "y1": 111, "z1": 175},
            "storage", {"buildings": ["stockpile x1"]},
            blocks=586, conf=1.0)
        cavern = _area(
            "area_0002", "Cavern", "cavern",
            {"x0": 0, "y0": 0, "z0": 19,
             "x1": 191, "y1": 191, "z1": 113},
            "open underground space, unclaimed",
            blocks=1972, conf=0.6)
        return stockpile, cavern

    def test_no_surface_main_region_is_the_fort_start(self):
        stockpile, cavern = self._no_surface_areas()
        text = spatial.describe_area(
            stockpile, [stockpile, cavern],
            {"area_0001": [], "area_0002": []},
            fort_centre=(97, 97, 175), surface_z=175)
        self.assertIn("This is where the fort starts.", text)
        self.assertIn("Above it is open sky.", text)

    def test_no_surface_disconnected_area_names_the_fort(self):
        stockpile, cavern = self._no_surface_areas()
        text = spatial.describe_area(
            cavern, [stockpile, cavern],
            {"area_0001": [], "area_0002": []},
            fort_centre=(97, 97, 175), surface_z=175)
        self.assertIn("From the Stockpile: no path", text)
        self.assertIn("sealed off by solid rock", text)
        self.assertNotIn("From the Surface:", text)

    def test_no_surface_path_from_fort_region_is_named(self):
        stockpile, cavern = self._no_surface_areas()
        text = spatial.describe_area(
            cavern, [stockpile, cavern],
            {"area_0001": ["area_0002"],
             "area_0002": ["area_0001"]},
            fort_centre=(97, 97, 175), surface_z=175)
        self.assertIn("From the Stockpile: Stockpile → Cavern.",
                      text)

    def test_no_surface_open_sky_needs_the_surface_level(self):
        # The main region's top below the surface level: no
        # open-sky claim, even though it is the fallback.
        stockpile, cavern = self._no_surface_areas()
        stockpile["bbox"] = {"x0": 80, "y0": 80, "z0": 165,
                             "x1": 111, "y1": 111, "z1": 170}
        text = spatial.describe_area(
            stockpile, [stockpile, cavern],
            {"area_0001": [], "area_0002": []},
            fort_centre=(97, 97, 175), surface_z=175)
        self.assertIn("This is where the fort starts.", text)
        self.assertNotIn("Above it is open sky.", text)
        self.assertIn("Above it is solid rock", text)

    def test_no_surface_open_sky_needs_surface_z(self):
        # Without the surface level the claim cannot be
        # checked, so it is not made.
        stockpile, cavern = self._no_surface_areas()
        text = spatial.describe_area(
            stockpile, [stockpile, cavern],
            {"area_0001": [], "area_0002": []},
            fort_centre=(97, 97, 175))
        self.assertNotIn("Above it is open sky.", text)


class TestRenderOverview(unittest.TestCase):
    def _scan(self):
        # 2x2 blocks, 48 z-levels: open at (0,0,32) and (1,0,32)
        # (the surface, tile z 32) and open at (0,0,0) (a cavern
        # block, tile z 0), the rest solid. A DF map block is
        # 16x16x1, so bz here is a TILE z, not a 16-level band:
        # z_count 48 -> 3 band rows (z32..z47, z16..z31, z0..z15).
        def idx(bx, by, bz):
            return (bz * 2 + by) * 2 + bx
        return {
            "x_blocks": 2, "y_blocks": 2, "z_count": 48,
            "x_count": 32, "y_count": 32, "total_blocks": 192,
            "open_blocks": 3,
            "open": {idx(0, 0, 32), idx(1, 0, 32), idx(0, 0, 0)},
            "up": set(), "down": set(), "scan_seconds": 0.0,
        }

    def test_cross_section_and_top_down(self):
        out = spatial.render_overview(self._scan(), survey=None,
                                      fort=(8, 8, 32))
        # Cross-section: 3 band rows (z32..z47, z16..z31, z0..z15),
        # top first. The fort is at (8, 8, 32): band 2, x-block 0.
        # Band 2 is the surface (open at both x-blocks) -> 'F.';
        # band 0 is the cavern (open at x-block 0 only) -> '.#'.
        self.assertEqual(len(out["cross_section"]), 3)
        self.assertTrue(out["cross_section"][0].startswith("z32..z47"))
        self.assertTrue(out["cross_section"][0].endswith("F."))
        self.assertTrue(out["cross_section"][2].startswith("z0..z15"))
        self.assertTrue(out["cross_section"][2].endswith(".#"))
        self.assertEqual(len(out["top_down"]), 2)
        self.assertIn("F", out["top_down"][0])
        self.assertIn("fort's level (z32)", out["summary"])
        self.assertGreater(out["cost"]["tokens"], 0)

    def test_water_and_magma_blocks_marked(self):
        scan = self._scan()
        survey = {"water_block_indices": [0],  # (0,0,0)
                  "magma_block_indices": [1]}  # (1,0,0)
        out = spatial.render_overview(scan, survey=survey,
                                      fort=(8, 8, 32))
        # Bottom cross-section row (z0..z15): water at (0,0,0),
        # magma at (1,0,0).
        self.assertIn("~!", out["cross_section"][2])


class TestRleDecode(unittest.TestCase):
    def test_round_trip(self):
        # bits: 0,0,1,1,1,0,1 (runs: 2 zeros, 3 ones, 1 zero, 1 one)
        runs = [2, 3, 1, 1]
        self.assertEqual(spatial._rle_decode(runs, 7), {2, 3, 4, 6})

    def test_leading_ones(self):
        # bits start with 1: the first run (zeros) is 0.
        runs = [0, 2, 1]
        self.assertEqual(spatial._rle_decode(runs, 3), {0, 1})

    def test_bad_length_raises(self):
        with self.assertRaises(ValueError):
            spatial._rle_decode([2, 2], 7)


if __name__ == "__main__":
    unittest.main()
