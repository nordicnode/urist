"""Offline tests for flood.py (R2-14).

Pure logic over fabricated observe states and water-tile scans:
no game, no daemon, no RPC. The state builders below mirror the
shapes units.lua and buildings.lua emit (see the module docstring
for the field contract).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.flood import (
    FLOOD_CONNECTIVITY_LUA,
    FORT_WATER_SCAN_LUA,
    assess_recovery,
    cluster_water_tiles,
    detect_flood,
    diff_scans,
    drain_check,
    flood_event,
    flood_snapshot_lines,
    identify_source,
    parse_flood_connectivity,
    parse_fort_water_scan,
    plan_drain_channel,
    plan_prevention,
    plan_response,
)


def tile(x, y, z, depth=7, liquid="water"):
    return {"x": x, "y": y, "z": z, "depth": depth, "liquid": liquid}


def _raising_resolver(cluster):
    raise RuntimeError("probe transport failed")


def rect(x1, y1, x2, y2, z, kind=None):
    r = {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "z": z}
    if kind is not None:
        r["kind"] = kind
    return r


FORT = [rect(90, 90, 110, 110, 175)]
WELL = [rect(95, 95, 95, 95, 175, "well")]

#: The live scratch map (region5 flooded save): 192x192, 66 z-levels.
MAP_SIZE = (192, 192, 66)


def state_with(citizens=(), buildings=()):
    return {
        "units": {"citizens": [
            {"id": c[0], "name": c[1], "pos": [c[2], c[3], c[4]]}
            for c in citizens]},
        "buildings": {"list": [
            {"id": b[0], "type": b[1],
             "x1": b[2], "y1": b[3], "x2": b[4], "y2": b[5], "z": b[6],
             "center": [b[2], b[3], b[6]]}
            for b in buildings]},
    }


class TestParseFortWaterScan(unittest.TestCase):
    def test_empty_scan_is_valid(self):
        self.assertEqual(
            parse_fort_water_scan({"ok": True,
                                   "water": {"tiles": []}}), [])

    def test_tiles_parsed(self):
        raw = {"ok": True, "water": {"tiles": [
            {"x": 1, "y": 2, "z": 3, "depth": 7, "liquid": "water"},
            {"x": 4, "y": 5, "z": 3, "depth": 2, "liquid": "magma"}]}}
        tiles = parse_fort_water_scan(raw)
        self.assertEqual(len(tiles), 2)
        self.assertEqual(tiles[1]["liquid"], "magma")

    def test_failed_scan_raises(self):
        with self.assertRaises(ValueError):
            parse_fort_water_scan({"ok": False, "error": "boom"})

    def test_lua_probe_is_bounded(self):
        # The probe takes a bbox and never scans full-map: the
        # survey lesson (a full-map per-tile read wedged DF).
        self.assertIn("PARAMS.x1", FORT_WATER_SCAN_LUA)
        self.assertIn("PARAMS.x2", FORT_WATER_SCAN_LUA)
        self.assertIn("flow_size", FORT_WATER_SCAN_LUA)
        self.assertIn("liquid_type", FORT_WATER_SCAN_LUA)
        self.assertIn("tile_info", FORT_WATER_SCAN_LUA)


class TestParseFloodConnectivity(unittest.TestCase):
    def _raw(self, **over):
        conn = {"connected": False, "reached": None,
                "visited": 12, "capped": False}
        conn.update(over)
        return {"ok": True, "connectivity": conn}

    def test_sealed_pocket_parses(self):
        out = parse_flood_connectivity(self._raw())
        self.assertEqual(out, {"connected": False, "reached": None,
                               "visited": 12, "capped": False})

    def test_connected_via_building_parses(self):
        out = parse_flood_connectivity(
            self._raw(connected=True, reached="building",
                      visited=431))
        self.assertTrue(out["connected"])
        self.assertEqual(out["reached"], "building")

    def test_unknown_verdict_parses(self):
        # Capped fill: connected null, capped true — unknown,
        # never a guess.
        out = parse_flood_connectivity(
            self._raw(connected=None, reached=None,
                      visited=100000, capped=True))
        self.assertIsNone(out["connected"])
        self.assertTrue(out["capped"])

    def test_failed_probe_raises(self):
        with self.assertRaises(ValueError):
            parse_flood_connectivity(
                {"ok": False, "error": "boom"})

    def test_malformed_results_raise(self):
        for bad in ({"ok": True},
                    self._raw(connected="yes"),
                    self._raw(reached="stair"),
                    self._raw(visited=-1),
                    self._raw(capped="no")):
            with self.assertRaises(ValueError, msg=repr(bad)):
                parse_flood_connectivity(bad)
        # visited must be present, not defaulted.
        raw = self._raw()
        del raw["connectivity"]["visited"]
        with self.assertRaises(ValueError):
            parse_flood_connectivity(raw)

    def test_lua_probe_shape(self):
        # The probe flood-fills from PARAMS.starts through
        # non-solid tiles, targets PARAMS.rects / citizens, and
        # caps the fill at PARAMS.max_visited (unknown, never a
        # guess) — with the same WALL/FORTIFICATION solidity the
        # water scan uses. The fill moves level and downhill
        # only: it steps to z-1, never to z+1 (unpressurized
        # water never climbs — the S2 pocket's RAMP_TOP tiles sit
        # directly above the water with the level above dry).
        self.assertIn("PARAMS.starts", FLOOD_CONNECTIVITY_LUA)
        self.assertIn("PARAMS.rects", FLOOD_CONNECTIVITY_LUA)
        self.assertIn("PARAMS.citizens", FLOOD_CONNECTIVITY_LUA)
        self.assertIn("PARAMS.max_visited",
                      FLOOD_CONNECTIVITY_LUA)
        self.assertIn("FORTIFICATION", FLOOD_CONNECTIVITY_LUA)
        self.assertIn("connected", FLOOD_CONNECTIVITY_LUA)
        self.assertIn("capped", FLOOD_CONNECTIVITY_LUA)
        self.assertIn("z - 1", FLOOD_CONNECTIVITY_LUA)
        self.assertNotIn("z + 1", FLOOD_CONNECTIVITY_LUA)


class TestClusterWaterTiles(unittest.TestCase):
    def test_connected_tiles_are_one_cluster(self):
        tiles = [tile(10, 10, 5), tile(11, 10, 5), tile(10, 11, 5)]
        clusters = cluster_water_tiles(tiles)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0]["tile_count"], 3)
        self.assertEqual(clusters[0]["max_depth"], 7)

    def test_diagonal_tiles_are_not_connected(self):
        tiles = [tile(10, 10, 5), tile(11, 11, 5)]
        self.assertEqual(len(cluster_water_tiles(tiles)), 2)

    def test_vertical_tiles_connect(self):
        tiles = [tile(10, 10, 5), tile(10, 10, 4)]
        clusters = cluster_water_tiles(tiles)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0]["min_z"], 4)

    def test_water_and_magma_never_cluster(self):
        tiles = [tile(10, 10, 5, liquid="water"),
                 tile(11, 10, 5, liquid="magma")]
        self.assertEqual(len(cluster_water_tiles(tiles)), 2)

    def test_depth_zero_tiles_dropped(self):
        tiles = [tile(10, 10, 5, depth=0), tile(11, 10, 5, depth=3)]
        clusters = cluster_water_tiles(tiles)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0]["tile_count"], 1)

    def test_empty_input(self):
        self.assertEqual(cluster_water_tiles([]), [])


class TestDetectFlood(unittest.TestCase):
    def test_no_water_no_flood(self):
        det = detect_flood([], fort_areas=FORT)
        self.assertTrue(det["ok"])
        self.assertFalse(det["flood"])
        self.assertEqual(det["severity"], "none")

    def test_scanned_water_with_no_lived_room_is_isolated(self):
        # The scan is already bounded to the fort bbox, so every
        # scanned cluster is a candidate — there is no rect test
        # to drop it. A cluster that touches no lived room (no
        # building rect, no citizen near, no lived block) is
        # ISOLATED, not a flood, however deep.
        det = detect_flood([tile(100, 100, 175)],
                           fort_areas=FORT, state=state_with(),
                           lived_blocks=[], map_blocks=(12, 12))
        self.assertTrue(det["lived_evidence"])
        self.assertFalse(det["flood"])
        self.assertEqual(det["severity"], "none")
        self.assertEqual(det["clusters"], [])
        self.assertEqual(len(det["isolated_clusters"]), 1)
        self.assertIn("isolated water pocket", det["summary"])

    def test_water_in_well_is_not_a_flood(self):
        det = detect_flood([tile(95, 95, 175)], fort_areas=FORT,
                           normal_water=WELL)
        self.assertFalse(det["flood"])

    def test_water_in_brook_or_reservoir_is_not_a_flood(self):
        # The brief names well/brook/reservoir: normal water is
        # excluded by rect, whatever its kind label.
        brook = [rect(90, 90, 92, 110, 175, "brook")]
        reservoir = [rect(105, 105, 108, 108, 175, "reservoir")]
        det = detect_flood(
            [tile(91, 100, 175), tile(106, 106, 175)],
            fort_areas=FORT, normal_water=brook + reservoir)
        self.assertFalse(det["flood"])
        self.assertEqual(det["normal_water_tiles"], 2)

    def test_water_in_fort_is_a_flood(self):
        det = detect_flood([tile(100, 100, 175, depth=2)],
                           fort_areas=FORT)
        self.assertTrue(det["flood"])
        self.assertEqual(det["severity"], "watch")
        self.assertEqual(len(det["clusters"]), 1)

    def test_deep_water_is_danger(self):
        det = detect_flood([tile(100, 100, 175, depth=7)],
                           fort_areas=FORT)
        self.assertEqual(det["severity"], "danger")

    def test_dwarf_in_deep_water_is_critical(self):
        state = state_with(citizens=[(1, "Urist", 100, 100, 175)])
        det = detect_flood([tile(100, 100, 175, depth=7)],
                           fort_areas=FORT, state=state)
        self.assertEqual(det["severity"], "critical")
        self.assertEqual(len(det["at_risk"]["dwarves"]), 1)
        self.assertEqual(det["at_risk"]["dwarves"][0]["status"],
                         "in_flood")

    def test_dwarf_adjacent_is_at_risk(self):
        state = state_with(citizens=[(1, "Urist", 101, 100, 175)])
        det = detect_flood([tile(100, 100, 175, depth=2)],
                           fort_areas=FORT, state=state)
        self.assertEqual(det["severity"], "danger")
        self.assertEqual(det["at_risk"]["dwarves"][0]["status"],
                         "adjacent")

    def test_dwarf_on_another_level_is_safe(self):
        state = state_with(citizens=[(1, "Urist", 100, 100, 174)])
        det = detect_flood([tile(100, 100, 175, depth=2)],
                           fort_areas=FORT, state=state)
        self.assertEqual(det["at_risk"]["dwarves"], [])

    def test_workshop_and_stockpile_flooded(self):
        state = state_with(buildings=[
            (7, "Carpenters", 99, 99, 101, 101, 175),
            (8, "Stockpile", 105, 105, 108, 108, 175)])
        det = detect_flood([tile(100, 100, 175, depth=3),
                            tile(106, 106, 175, depth=3)],
                           fort_areas=FORT, state=state)
        self.assertEqual(len(det["at_risk"]["workshops"]), 1)
        self.assertEqual(len(det["at_risk"]["stockpiles"]), 1)

    def test_magma_in_fort_is_critical(self):
        det = detect_flood([tile(100, 100, 175, depth=1,
                                 liquid="magma")], fort_areas=FORT)
        self.assertEqual(det["severity"], "critical")

    def test_no_state_means_unknown_not_zero(self):
        det = detect_flood([tile(100, 100, 175, depth=7)],
                           fort_areas=FORT)
        self.assertIsNone(det["at_risk"]["dwarves"])
        self.assertIsNone(det["at_risk"]["workshops"])
        self.assertIsNone(det["at_risk"]["stockpiles"])

    def test_no_fort_areas_refuses(self):
        det = detect_flood([tile(100, 100, 175)], fort_areas=[])
        self.assertFalse(det["ok"])
        self.assertIn("fix", det)

    def test_tick_recorded(self):
        det = detect_flood([], fort_areas=FORT, tick=12345)
        self.assertEqual(det["tick"], 12345)

    def test_rising_lifts_watch_to_danger(self):
        det = detect_flood([tile(100, 100, 175, depth=2)],
                           fort_areas=FORT)
        self.assertEqual(det["severity"], "watch")
        det = detect_flood([tile(100, 100, 175, depth=2)],
                           fort_areas=FORT, rising=True)
        self.assertEqual(det["severity"], "danger")

    def test_normal_water_counted_separately(self):
        # The well tile is normal water; the other tile touches
        # no lived room, so it is isolated, not a flood.
        det = detect_flood([tile(95, 95, 175), tile(100, 100, 175)],
                           fort_areas=FORT, normal_water=WELL,
                           state=state_with(), lived_blocks=[],
                           map_blocks=(12, 12))
        self.assertFalse(det["flood"])
        self.assertEqual(det["normal_water_tiles"], 1)
        self.assertEqual(len(det["isolated_clusters"]), 1)


class TestDetectFloodLived(unittest.TestCase):
    """The lived-room test (2026-12-04): a wet cluster counts as
    a flood only when it touches a lived room — a building rect,
    a citizen in or next to the water, or a lived spatial block
    whose tile-level fill reaches a lived room (the connectivity
    verdict; block membership alone is NOT connectivity, S2
    block 9448). An isolated pocket is reported, never a flood."""

    def _s2_pocket(self):
        # The S2 shape, live-observed 2026-12-04 (coordinator
        # probe): 12 RAMP tiles, depth 5-6, at (67,124,z65) +
        # (70,124,z65), in a dug pocket completely surrounded by
        # solid WALL. The tile count, the depths and the location
        # are the observed values; the 3x4 layout is a
        # reconstruction of the 12-tile footprint.
        tiles = [tile(x, y, 65, depth=6)
                 for x in range(67, 70) for y in range(124, 128)]
        tiles[10]["depth"] = 5
        tiles[11]["depth"] = 5
        return tiles

    def _s2_state(self):
        # The fort's rooms, far from the pocket: a workshop at
        # (90,90,z65) and a dwarf beside it. Nothing lived is
        # anywhere near (67,124,z65).
        return state_with(
            citizens=[(1, "Urist", 92, 92, 65)],
            buildings=[(1, "Workshop", 90, 90, 95, 95, 65)])

    def _s2_areas(self):
        # area_0001 as observed on S2: the whole map, z63..z69.
        # One rect per lived z; z65 is the pocket's level.
        return [rect(0, 0, 191, 191, 65)]

    def test_s2_pocket_is_isolated_not_a_flood(self):
        # The workshop's block is lived; the pocket's is not.
        # Map 192x192 -> 12x12 blocks: workshop (90,90,65) is
        # block (5,5,65) = 9425; pocket (67,124,65) is (4,7,65).
        lived = [(65 * 12 + 5) * 12 + 5]
        det = detect_flood(self._s2_pocket(),
                           fort_areas=self._s2_areas(),
                           state=self._s2_state(),
                           lived_blocks=lived, map_blocks=(12, 12))
        self.assertTrue(det["ok"])
        self.assertTrue(det["lived_evidence"])
        self.assertFalse(det["flood"])
        self.assertEqual(det["severity"], "none")
        self.assertEqual(det["clusters"], [])
        self.assertEqual(len(det["isolated_clusters"]), 1)
        pocket = det["isolated_clusters"][0]
        self.assertEqual(pocket["tile_count"], 12)
        self.assertEqual(pocket["max_depth"], 6)
        self.assertIn("isolated water pocket", det["summary"])
        self.assertIn("no lived room touched", det["summary"])

    def test_s2_pocket_isolated_without_lived_blocks(self):
        # The spatial cache can be cold: building rects +
        # citizens alone still classify the pocket isolated.
        det = detect_flood(self._s2_pocket(),
                           fort_areas=self._s2_areas(),
                           state=self._s2_state())
        self.assertFalse(det["flood"])
        self.assertEqual(len(det["isolated_clusters"]), 1)

    def test_pocket_without_any_lived_evidence_stays_a_flood(self):
        # No state, no lived_blocks: the test cannot run, so the
        # cluster is reported as a flood — and the result says
        # the evidence was missing, never silently claiming it
        # isolated.
        det = detect_flood(self._s2_pocket(),
                           fort_areas=self._s2_areas())
        self.assertTrue(det["flood"])
        self.assertFalse(det["lived_evidence"])

    def test_corridor_water_in_lived_block_is_a_flood(self):
        # Water in a corridor: no building rect, no dwarf near —
        # but its block is a lived region's block. With no
        # connectivity resolver the detector cannot prove the
        # water is sealed off, so it fail-safes to a flood (the
        # S2 pocket proves block membership alone is not
        # connectivity — see the disconnected test below).
        # Map 192x192 -> 12x12 blocks: (100,100,175) is block
        # (6,6,175) = 25278.
        lived = [(175 * 12 + 6) * 12 + 6]
        state = state_with(buildings=[
            (1, "Workshop", 90, 90, 92, 92, 175)])
        det = detect_flood([tile(100, 100, 175, depth=2)],
                           fort_areas=FORT, state=state,
                           lived_blocks=lived, map_blocks=(12, 12))
        self.assertTrue(det["flood"])
        self.assertEqual(det["severity"], "watch")
        self.assertEqual(det["isolated_clusters"], [])

    def test_s2_pocket_in_lived_block_is_isolated_when_disconnected(
            self):
        # THE S2 case, live-observed 2026-12-04: the pocket's own
        # block 9448 ((65*12+7)*12+4) IS in lived_blocks (n=565,
        # exactly area_0001's blocks) — block membership alone
        # fires P1 on the deployed code. With the tile-level
        # verdict False (the fill exhausted without reaching a
        # lived tile — the pocket is sealed by WALL) the same
        # inputs classify isolated.
        lived = [9448]
        det = detect_flood(self._s2_pocket(),
                           fort_areas=self._s2_areas(),
                           state=self._s2_state(),
                           lived_blocks=lived, map_blocks=(12, 12),
                           connectivity=lambda cluster: False)
        self.assertTrue(det["ok"])
        self.assertTrue(det["lived_evidence"])
        self.assertFalse(det["flood"])
        self.assertEqual(det["severity"], "none")
        self.assertEqual(det["clusters"], [])
        self.assertEqual(len(det["isolated_clusters"]), 1)
        pocket = det["isolated_clusters"][0]
        self.assertEqual(pocket["tile_count"], 12)
        self.assertEqual(pocket["max_depth"], 6)
        self.assertIn("isolated water pocket", det["summary"])

    def test_s2_pocket_in_lived_block_is_a_flood_when_connected(
            self):
        # Same live inputs, fill reaching a lived tile: a flood.
        det = detect_flood(self._s2_pocket(),
                           fort_areas=self._s2_areas(),
                           state=self._s2_state(),
                           lived_blocks=[9448], map_blocks=(12, 12),
                           connectivity=lambda cluster: True)
        self.assertTrue(det["flood"])
        self.assertEqual(det["severity"], "danger")
        self.assertEqual(det["isolated_clusters"], [])

    def test_s2_pocket_in_lived_block_is_a_flood_when_unknown(
            self):
        # No verdict (None — the fill capped or the probe
        # failed) and a raising resolver both fail-safe to a
        # flood: an unknown is never silently reported isolated.
        for resolver in (lambda cluster: None,
                         _raising_resolver):
            det = detect_flood(
                self._s2_pocket(),
                fort_areas=self._s2_areas(),
                state=self._s2_state(),
                lived_blocks=[9448], map_blocks=(12, 12),
                connectivity=resolver)
            self.assertTrue(det["flood"], resolver)
            self.assertEqual(det["isolated_clusters"], [])

    def test_corridor_water_isolated_when_disconnected(self):
        # Corridor water in a lived block, fill exhausted: the
        # corridor is a dead end that reaches no room — isolated,
        # not a flood.
        lived = [(175 * 12 + 6) * 12 + 6]
        state = state_with(buildings=[
            (1, "Workshop", 90, 90, 92, 92, 175)])
        det = detect_flood([tile(100, 100, 175, depth=2)],
                           fort_areas=FORT, state=state,
                           lived_blocks=lived, map_blocks=(12, 12),
                           connectivity=lambda cluster: False)
        self.assertFalse(det["flood"])
        self.assertEqual(len(det["isolated_clusters"]), 1)

    def test_corridor_water_is_a_flood_when_connected(self):
        # Same corridor water, fill reaching the workshop: a flood.
        lived = [(175 * 12 + 6) * 12 + 6]
        state = state_with(buildings=[
            (1, "Workshop", 90, 90, 92, 92, 175)])
        det = detect_flood([tile(100, 100, 175, depth=2)],
                           fort_areas=FORT, state=state,
                           lived_blocks=lived, map_blocks=(12, 12),
                           connectivity=lambda cluster: True)
        self.assertTrue(det["flood"])
        self.assertEqual(det["severity"], "watch")

    def test_resolver_asked_once_per_lived_block_cluster(self):
        # Two lived-block-only clusters: one verdict call each,
        # never one per tile.
        lived = [(175 * 12 + 6) * 12 + 6,
                 (65 * 12 + 7) * 12 + 4]
        state = state_with(buildings=[
            (1, "Workshop", 90, 90, 92, 92, 175)])
        seen: list[int] = []

        def _resolver(cluster):
            seen.append(cluster["id"])
            return False

        det = detect_flood(
            [tile(100, 100, 175, depth=2),
             tile(67, 124, 65, depth=6)],
            fort_areas=FORT + [rect(0, 0, 191, 191, 65)],
            state=state, lived_blocks=lived, map_blocks=(12, 12),
            connectivity=_resolver)
        self.assertEqual(sorted(seen), [0, 1])
        self.assertFalse(det["flood"])
        self.assertEqual(len(det["isolated_clusters"]), 2)

    def test_resolver_not_called_without_a_lived_block_tile(self):
        # A cluster in no lived block never consults the resolver:
        # the building/citizen clauses decide alone.
        seen: list[int] = []

        def _resolver(cluster):
            seen.append(cluster["id"])
            return False

        det = detect_flood(self._s2_pocket(),
                           fort_areas=self._s2_areas(),
                           state=self._s2_state(),
                           connectivity=_resolver)
        self.assertFalse(det["flood"])
        self.assertEqual(seen, [])

    def test_disconnected_tile_does_not_hide_a_building_tile(
            self):
        # One cluster, two tiles: the first (sorted) tile sits in
        # a lived block with a False verdict, the second sits in
        # a workshop rect — the cluster is still a flood. The
        # False verdict only clears the block clause for its own
        # tiles; it never vetoes a building touch elsewhere.
        lived = [(175 * 12 + 6) * 12 + 6]
        state = state_with(buildings=[
            (1, "Workshop", 99, 99, 101, 101, 175)])
        det = detect_flood(
            [tile(98, 100, 175, depth=2),
             tile(99, 100, 175, depth=2)],
            fort_areas=FORT, state=state,
            lived_blocks=lived, map_blocks=(12, 12),
            connectivity=lambda cluster: False)
        self.assertTrue(det["flood"])
        self.assertEqual(det["isolated_clusters"], [])

    def test_malformed_connectivity_raises(self):
        tiles = [tile(100, 100, 175, depth=2)]
        with self.assertRaises(ValueError):
            detect_flood(tiles, fort_areas=FORT,
                         connectivity="not a callable")
        with self.assertRaises(ValueError):
            detect_flood(
                tiles, fort_areas=FORT,
                lived_blocks=[(175 * 12 + 6) * 12 + 6],
                map_blocks=(12, 12),
                connectivity=lambda cluster: "yes")

    def test_room_flood_still_fires(self):
        state = state_with(buildings=[
            (1, "Workshop", 99, 99, 101, 101, 175)])
        det = detect_flood([tile(100, 100, 175, depth=7)],
                           fort_areas=FORT, state=state)
        self.assertTrue(det["flood"])
        self.assertEqual(det["severity"], "danger")
        self.assertEqual(det["isolated_clusters"], [])

    def test_mixed_lived_and_isolated_clusters_split(self):
        state = state_with(buildings=[
            (1, "Workshop", 99, 99, 101, 101, 175)])
        det = detect_flood(
            [tile(100, 100, 175, depth=7),
             tile(67, 124, 65, depth=6)],
            fort_areas=FORT + [rect(0, 0, 191, 191, 65)],
            state=state)
        self.assertTrue(det["flood"])
        self.assertEqual(len(det["clusters"]), 1)
        self.assertEqual(len(det["isolated_clusters"]), 1)
        self.assertEqual(det["clusters"][0]["max_depth"], 7)
        self.assertEqual(
            det["isolated_clusters"][0]["max_depth"], 6)

    def test_isolated_magma_is_not_a_flood(self):
        # Magma in a walled-off pocket threatens nothing either:
        # same rule as water, no critical.
        det = detect_flood(
            [tile(67, 124, 65, depth=6, liquid="magma")],
            fort_areas=self._s2_areas(), state=self._s2_state())
        self.assertFalse(det["flood"])
        self.assertEqual(det["severity"], "none")
        self.assertEqual(len(det["isolated_clusters"]), 1)

    def test_dwarf_next_to_pocket_makes_it_a_flood(self):
        # A citizen standing next to the pocket water is the
        # lived anchor: the pocket is a flood after all.
        state = state_with(
            citizens=[(1, "Urist", 66, 124, 65)],
            buildings=[(1, "Workshop", 90, 90, 95, 95, 65)])
        det = detect_flood(self._s2_pocket(),
                           fort_areas=self._s2_areas(), state=state)
        self.assertTrue(det["flood"])
        self.assertEqual(det["severity"], "danger")

    def test_lived_blocks_accept_a_set(self):
        # The daemon passes a set; the module takes it.
        lived = {(175 * 12 + 6) * 12 + 6}
        state = state_with(buildings=[
            (1, "Workshop", 90, 90, 92, 92, 175)])
        det = detect_flood([tile(100, 100, 175, depth=2)],
                           fort_areas=FORT, state=state,
                           lived_blocks=lived, map_blocks=(12, 12))
        self.assertTrue(det["flood"])

    def test_malformed_lived_blocks_raise(self):
        tiles = [tile(100, 100, 175, depth=2)]
        with self.assertRaises(ValueError):
            detect_flood(tiles, fort_areas=FORT,
                         lived_blocks=[1, 2])
        with self.assertRaises(ValueError):
            detect_flood(tiles, fort_areas=FORT,
                         lived_blocks=[1, "x"], map_blocks=(12, 12))
        with self.assertRaises(ValueError):
            detect_flood(tiles, fort_areas=FORT,
                         lived_blocks=[-1], map_blocks=(12, 12))
        with self.assertRaises(ValueError):
            detect_flood(tiles, fort_areas=FORT,
                         lived_blocks=[1], map_blocks=(0, 12))
        with self.assertRaises(ValueError):
            detect_flood(tiles, fort_areas=FORT,
                         lived_blocks=[1], map_blocks=(12,))

    def test_isolated_pocket_snapshot_names_it_and_no_event(self):
        det = detect_flood(self._s2_pocket(),
                           fort_areas=self._s2_areas(),
                           state=self._s2_state())
        lines = flood_snapshot_lines(det)
        self.assertEqual(len(lines), 1)
        self.assertIn("Isolated water (not a flood)", lines[0])
        self.assertIn("no lived room threatened", lines[0])
        self.assertIsNone(flood_event(det))


class TestDiffScans(unittest.TestCase):
    def test_new_tiles_are_rising(self):
        diff = diff_scans([tile(10, 10, 5)],
                          [tile(10, 10, 5), tile(11, 10, 5),
                           tile(12, 10, 5)], ticks=100)
        self.assertEqual(diff["new_tiles"], 2)
        self.assertTrue(diff["rising"])
        self.assertAlmostEqual(diff["tiles_per_tick"], 0.02)

    def test_depth_increase_is_rising(self):
        diff = diff_scans([tile(10, 10, 5, depth=2)],
                          [tile(10, 10, 5, depth=5)])
        self.assertEqual(diff["max_depth_delta"], 3)
        self.assertTrue(diff["rising"])

    def test_shrinking_is_not_rising(self):
        diff = diff_scans([tile(10, 10, 5), tile(11, 10, 5)],
                          [tile(10, 10, 5)])
        self.assertEqual(diff["gone_tiles"], 1)
        self.assertFalse(diff["rising"])

    def test_no_tick_span_means_no_rate(self):
        diff = diff_scans([], [tile(10, 10, 5)])
        self.assertIsNone(diff["tiles_per_tick"])


class TestIdentifySource(unittest.TestCase):
    def _cluster(self):
        return {"id": 0, "tiles": [tile(50, 50, 170, depth=5)]}

    def test_map_edge_candidate(self):
        src = identify_source(self._cluster(), map_size=(192, 192, 200))
        # (50,50) is not on the edge: lowest_entry fallback.
        self.assertEqual(src["source"], "unknown")
        self.assertEqual(src["candidates"][0]["kind"], "lowest_entry")

    def test_tile_on_map_edge(self):
        cluster = {"id": 0, "tiles": [tile(0, 50, 170, depth=5)]}
        src = identify_source(cluster, map_size=(192, 192, 200))
        self.assertEqual(src["source"], "known")
        self.assertEqual(src["candidates"][0]["kind"], "map_edge")

    def test_survey_water_candidate(self):
        src = identify_source(
            self._cluster(),
            survey_water=[tile(51, 50, 170, depth=7)])
        self.assertEqual(src["source"], "known")
        self.assertEqual(src["candidates"][0]["kind"], "survey_water")

    def test_aquifer_candidate(self):
        src = identify_source(self._cluster(),
                              aquifer_tiles=[[51, 50, 170]])
        self.assertEqual(src["source"], "known")
        self.assertEqual(src["candidates"][0]["kind"], "aquifer")

    def test_empty_cluster(self):
        src = identify_source({"id": 0, "tiles": []})
        self.assertEqual(src["source"], "unknown")
        self.assertEqual(src["candidates"], [])


class TestDrainCheck(unittest.TestCase):
    def test_clean_path_passes(self):
        # Channel leaves the flooded room (the start rect) and
        # runs outside the fort to a clear outlet.
        path = [[100, 100, 175], [110, 100, 175], [115, 100, 175],
                [120, 100, 175], [120, 100, 174]]
        check = drain_check(path, fort_areas=FORT,
                            outlets=[[120, 100, 174]])
        self.assertTrue(check["ok"])

    def test_outlet_clearance_uses_building_rects_not_area_bbox(self):
        # S2 2026-12-04: the drain clearance is measured from the
        # fort areas, and area_0001 spans the whole map — so EVERY
        # outlet is "less than 3 tiles from a fort area" and no
        # drain can ever be executable. The same path and outlet
        # pass when the input is the precise building rects.
        # (drain_check itself is unchanged: the fix is the input
        # the daemon passes it.) The drain ends at a sump one
        # tile inside the edge — an edge-ending path is refused
        # by the edge rule before clearance is ever reached
        # (flood-edge-outlet, merged 4aacb65), so the test uses
        # the sump form.
        path = [[100, 100, 175]] + [[x, 100, 175]
                                    for x in range(99, 0, -1)]
        whole_map = [rect(0, 0, 191, 191, 175)]
        refused = drain_check(path, fort_areas=whole_map,
                              outlets=[[1, 100, 175]])
        self.assertFalse(refused["ok"])
        self.assertIn("less than 3 tiles", refused["reason"])
        building = [rect(95, 95, 105, 105, 175)]
        check = drain_check(path, fort_areas=building,
                            outlets=[[1, 100, 175]])
        self.assertTrue(check["ok"])

    def test_path_must_end_at_outlet(self):
        path = [[100, 100, 175], [101, 100, 175]]
        check = drain_check(path, fort_areas=FORT,
                            outlets=[[200, 200, 175]])
        self.assertFalse(check["ok"])

    def test_path_through_another_fort_area_refused(self):
        areas = FORT + [rect(115, 95, 125, 105, 175)]
        path = [[100, 100, 175], [110, 100, 175], [118, 100, 175],
                [125, 100, 175], [130, 100, 174]]
        check = drain_check(path, fort_areas=areas,
                            outlets=[[130, 100, 174]])
        self.assertFalse(check["ok"])
        self.assertIn("fort area", check["reason"])

    def test_outlet_too_close_to_fort_refused(self):
        path = [[100, 100, 175], [110, 100, 175], [111, 100, 175]]
        check = drain_check(path, fort_areas=FORT,
                            outlets=[[111, 100, 175]])
        self.assertFalse(check["ok"])

    def test_path_through_aquifer_refused(self):
        path = [[100, 100, 175], [101, 100, 175], [115, 100, 175],
                [115, 100, 174]]
        check = drain_check(path, fort_areas=FORT,
                            outlets=[[115, 100, 174]],
                            aquifer_tiles=[[101, 100, 175]])
        self.assertFalse(check["ok"])

    def test_uphill_path_refused(self):
        path = [[100, 100, 175], [101, 100, 176], [115, 100, 176]]
        check = drain_check(path, fort_areas=FORT,
                            outlets=[[115, 100, 176]])
        self.assertFalse(check["ok"])

    def test_empty_path_refused(self):
        check = drain_check([], fort_areas=FORT,
                            outlets=[[102, 100, 175]])
        self.assertFalse(check["ok"])

    def test_no_outlet_refused(self):
        check = drain_check([[100, 100, 175]], fort_areas=FORT,
                            outlets=[])
        self.assertFalse(check["ok"])

    def test_path_ending_at_west_edge_refused(self):
        # Proven live 2026-12-04: no Dig job is ever created at
        # x=0, so a drain ending there is refused — and x==0 is
        # an edge on every map, so no map_size is needed.
        path = [[100, 100, 175], [50, 100, 175], [0, 100, 175]]
        check = drain_check(path, fort_areas=FORT,
                            outlets=[[0, 100, 175]])
        self.assertFalse(check["ok"])
        self.assertIn("map-edge", check["reason"])
        self.assertIn("sump", check["fix"])

    def test_path_ending_at_north_edge_refused(self):
        # y==0 is likewise an edge on every map (proven live:
        # the job is claimed then cancelled as "Inappropriate
        # dig square").
        path = [[100, 100, 175], [100, 50, 175], [100, 0, 175]]
        check = drain_check(path, fort_areas=FORT,
                            outlets=[[100, 0, 175]])
        self.assertFalse(check["ok"])
        self.assertIn("map-edge", check["reason"])

    def test_path_ending_at_far_edge_refused_with_map_size(self):
        path = [[100, 100, 175], [150, 100, 175], [191, 100, 175]]
        check = drain_check(path, fort_areas=FORT,
                            outlets=[[191, 100, 175]],
                            map_size=MAP_SIZE)
        self.assertFalse(check["ok"])
        self.assertIn("map-edge", check["reason"])

    def test_far_edge_unchecked_without_map_size(self):
        # Without the size the far edges cannot be tested — the
        # check passes, so callers that know the map size must
        # pass it (the daemon always does).
        path = [[100, 100, 175], [150, 100, 175], [191, 100, 175]]
        check = drain_check(path, fort_areas=FORT,
                            outlets=[[191, 100, 175]])
        self.assertTrue(check["ok"])

    def test_interior_outlet_passes_with_map_size(self):
        path = [[100, 100, 175], [110, 100, 175], [115, 100, 175],
                [120, 100, 175], [120, 100, 174]]
        check = drain_check(path, fort_areas=FORT,
                            outlets=[[120, 100, 174]],
                            map_size=MAP_SIZE)
        self.assertTrue(check["ok"])


class TestPlanDrainChannel(unittest.TestCase):
    def test_channel_to_lower_outlet(self):
        cluster = {"id": 0, "tiles": [tile(100, 100, 175, depth=5)]}
        plan = plan_drain_channel(cluster, outlets=[[120, 100, 174]],
                                  fort_areas=FORT)
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["path"][0], [100, 100, 175])
        self.assertEqual(plan["outlet"], [120, 100, 174])

    def test_outlet_above_flood_refused(self):
        cluster = {"id": 0, "tiles": [tile(100, 100, 175, depth=5)]}
        plan = plan_drain_channel(cluster, outlets=[[120, 100, 176]],
                                  fort_areas=FORT)
        self.assertFalse(plan["ok"])

    def test_no_outlet_refused(self):
        cluster = {"id": 0, "tiles": [tile(100, 100, 175, depth=5)]}
        plan = plan_drain_channel(cluster, outlets=[],
                                  fort_areas=FORT)
        self.assertFalse(plan["ok"])

    def test_empty_cluster_refused(self):
        plan = plan_drain_channel({"id": 0, "tiles": []},
                                  outlets=[[120, 100, 174]],
                                  fort_areas=FORT)
        self.assertFalse(plan["ok"])

    def test_west_edge_outlet_truncates_to_sump(self):
        # The nearest outlet is a map-edge tile: the plan ends
        # one tile inside the edge (the sump) and says so.
        cluster = {"id": 0, "tiles": [tile(100, 100, 175, depth=5)]}
        plan = plan_drain_channel(cluster, outlets=[[0, 100, 174]],
                                  fort_areas=FORT,
                                  map_size=MAP_SIZE)
        self.assertTrue(plan["ok"])
        self.assertTrue(plan["sump"])
        self.assertEqual(plan["intended_outlet"], [0, 100, 174])
        self.assertEqual(plan["outlet"], [1, 100, 175])
        self.assertEqual(plan["path"][-1], [1, 100, 175])
        self.assertNotIn([0, 100, 175], plan["path"])
        self.assertNotIn([0, 100, 174], plan["path"])

    def test_far_edge_outlet_truncates_to_sump_with_map_size(self):
        cluster = {"id": 0, "tiles": [tile(100, 100, 175, depth=5)]}
        plan = plan_drain_channel(cluster, outlets=[[191, 100, 174]],
                                  fort_areas=FORT,
                                  map_size=MAP_SIZE)
        self.assertTrue(plan["ok"])
        self.assertTrue(plan["sump"])
        self.assertEqual(plan["intended_outlet"], [191, 100, 174])
        self.assertEqual(plan["outlet"], [190, 100, 175])
        self.assertEqual(plan["path"][-1], [190, 100, 175])

    def test_interior_outlet_is_not_a_sump(self):
        cluster = {"id": 0, "tiles": [tile(100, 100, 175, depth=5)]}
        plan = plan_drain_channel(cluster, outlets=[[120, 100, 174]],
                                  fort_areas=FORT,
                                  map_size=MAP_SIZE)
        self.assertTrue(plan["ok"])
        self.assertFalse(plan["sump"])
        self.assertEqual(plan["outlet"], [120, 100, 174])

    def test_flood_on_the_edge_has_nowhere_to_truncate(self):
        # The flood itself sits on the edge: the whole path is
        # edge tiles, so there is no diggable tile to end on.
        cluster = {"id": 0, "tiles": [tile(0, 100, 175, depth=5)]}
        plan = plan_drain_channel(cluster, outlets=[[0, 100, 174]],
                                  fort_areas=FORT,
                                  map_size=MAP_SIZE)
        self.assertFalse(plan["ok"])
        self.assertIn("no diggable tile", plan["reason"])


class TestPlanResponse(unittest.TestCase):
    def _detection(self, depth=5, liquid="water", dwarves=()):
        # The flood is IN a workshop room (a 1x1 workshop at the
        # water tile): the lived-room test needs a lived anchor,
        # and a state with no buildings and no citizens anywhere
        # is evidence nothing is lived there, not a flood.
        state = state_with(
            citizens=dwarves,
            buildings=[(1, "Workshop", 100, 100, 100, 100, 175)])
        return detect_flood([tile(100, 100, 175, depth=depth,
                                  liquid=liquid)],
                            fort_areas=FORT, state=state)

    def test_no_flood_is_no_op(self):
        det = detect_flood([], fort_areas=FORT)
        plan = plan_response(det)
        self.assertTrue(plan["ok"])
        self.assertFalse(plan["flood"])
        self.assertEqual(plan["steps"][0]["task"], "no flood")

    def test_response_follows_doc_order(self):
        det = self._detection()
        plan = plan_response(det, outlets=[[120, 100, 174]])
        tasks = [s["task"] for s in plan["steps"]]
        self.assertEqual(tasks[0], "identify the flood source")
        self.assertEqual(tasks[1],
                         "close the floodgate or wall off the source")
        self.assertEqual(tasks[2], "drain the flood")
        self.assertEqual(plan["steps"][2]["executable"], True)

    def test_isolate_is_decision_owed(self):
        det = self._detection()
        plan = plan_response(det, outlets=[[120, 100, 174]])
        isolate = plan["steps"][1]
        self.assertFalse(isolate["executable"])
        self.assertIn("decision_owed", isolate)
        self.assertIn("no DFHack link-lever API",
                      isolate["decision_owed"]["reason"])

    def test_magma_drain_refused(self):
        det = self._detection(liquid="magma")
        plan = plan_response(det, outlets=[[120, 100, 174]])
        drain = [s for s in plan["steps"]
                 if s["task"] == "drain the flood"][0]
        self.assertFalse(drain["executable"])
        self.assertEqual(drain["action"]["kind"], "refuse")

    def test_no_outlet_means_drain_decision_owed(self):
        det = self._detection()
        plan = plan_response(det)
        drain = [s for s in plan["steps"]
                 if s["task"] == "drain the flood"][0]
        self.assertFalse(drain["executable"])

    def test_edge_outlet_drain_step_is_a_sump(self):
        # The drain step must say it ends in a sump, not off the
        # map — the edge outlet is undiggable by game rule.
        det = self._detection()
        plan = plan_response(det, outlets=[[0, 100, 174]],
                             map_size=MAP_SIZE)
        drain = [s for s in plan["steps"]
                 if s["task"] == "drain the flood"][0]
        self.assertTrue(drain["executable"])
        self.assertTrue(drain["action"]["sump"])
        self.assertEqual(drain["action"]["intended_outlet"],
                         [0, 100, 174])
        self.assertEqual(drain["action"]["outlet"], [1, 100, 175])
        self.assertIn("sump", drain["verify"])
        self.assertIn("cannot empty off the map", drain["verify"])

    def test_drowning_dwarf_gets_rescue_step(self):
        det = self._detection(dwarves=[(1, "Urist", 100, 100, 175)])
        plan = plan_response(det, outlets=[[120, 100, 174]])
        rescue = [s for s in plan["steps"]
                  if s["task"] == "rescue drowning dwarves"]
        self.assertEqual(len(rescue), 1)
        self.assertFalse(rescue[0]["executable"])
        self.assertEqual(rescue[0]["action"]["unit_ids"], [1])

    def test_failed_detection_refuses(self):
        plan = plan_response({"ok": False, "error": "no fort areas"})
        self.assertFalse(plan["ok"])


class TestPlanPrevention(unittest.TestCase):
    def test_entrance_next_to_water_gets_a_gate(self):
        plan = plan_prevention(
            survey_water=[tile(100, 90, 175, depth=7)],
            aquifer_levels=[],
            fort_areas=FORT,
            entrances=[[100, 91, 175], [105, 105, 175]])
        self.assertTrue(plan["ok"])
        self.assertEqual(len(plan["placements"]), 1)
        self.assertEqual(plan["placements"][0]["kind"], "Floodgate")
        self.assertEqual(plan["have_need"]["floodgate_items"]["need"], 1)
        self.assertIsNone(
            plan["have_need"]["floodgate_items"]["have"])

    def test_entrance_on_aquifer_level_gets_a_gate(self):
        plan = plan_prevention(
            survey_water=[], aquifer_levels=[175],
            fort_areas=FORT, entrances=[[100, 100, 175]])
        self.assertEqual(len(plan["placements"]), 1)

    def test_safe_entrance_gets_no_gate(self):
        plan = plan_prevention(
            survey_water=[], aquifer_levels=[],
            fort_areas=FORT, entrances=[[100, 100, 175]])
        self.assertEqual(plan["placements"], [])

    def test_only_entrance_refused(self):
        plan = plan_prevention(
            survey_water=[tile(100, 90, 175, depth=7)],
            aquifer_levels=[],
            fort_areas=FORT,
            entrances=[[100, 91, 175]])
        # Two entrances would be fine; one entrance alone is
        # refused because a closed gate seals the fort in.
        self.assertFalse(plan["ok"])
        self.assertIn("fix", plan)

    def test_no_fort_areas_refuses(self):
        plan = plan_prevention([], [], fort_areas=[],
                               entrances=[[100, 100, 175]])
        self.assertFalse(plan["ok"])

    def test_no_entrances_refuses(self):
        plan = plan_prevention([], [], fort_areas=FORT, entrances=[])
        self.assertFalse(plan["ok"])


class TestAssessRecovery(unittest.TestCase):
    def _cluster(self):
        return {"id": 0, "tiles": [tile(100, 100, 175, depth=5),
                                   tile(101, 100, 175, depth=5)]}

    def test_drained_and_no_losses(self):
        before = state_with(citizens=[(1, "Urist", 100, 100, 175)])
        after = state_with(citizens=[(1, "Urist", 90, 90, 175)])
        rec = assess_recovery(before, after, self._cluster(),
                              after_water_tiles=[])
        self.assertEqual(rec["water_remaining"], 0)
        self.assertEqual(rec["dwarves_unaccounted"], [])
        self.assertEqual(rec["buildings_affected"], [])

    def test_water_remaining_counted(self):
        rec = assess_recovery(None, None, self._cluster(),
                              after_water_tiles=[
                                  tile(100, 100, 175, depth=3)])
        self.assertEqual(rec["water_remaining"], 1)

    def test_no_rescan_means_unknown_not_zero(self):
        rec = assess_recovery(None, None, self._cluster())
        self.assertIsNone(rec["water_remaining"])

    def test_missing_dwarf_reported(self):
        before = state_with(citizens=[(1, "Urist", 100, 100, 175),
                                      (2, "Doren", 90, 90, 175)])
        after = state_with(citizens=[(2, "Doren", 90, 90, 175)])
        rec = assess_recovery(before, after, self._cluster(),
                              after_water_tiles=[])
        self.assertEqual(rec["dwarves_unaccounted"], [1])

    def test_flooded_building_reported(self):
        after = state_with(buildings=[
            (7, "Carpenters", 99, 99, 101, 101, 175)])
        rec = assess_recovery(None, after, self._cluster(),
                              after_water_tiles=[])
        self.assertEqual(len(rec["buildings_affected"]), 1)


class TestSnapshotAndEvent(unittest.TestCase):
    def test_quiet_snapshot(self):
        det = detect_flood([], fort_areas=FORT)
        lines = flood_snapshot_lines(det)
        self.assertEqual(lines, ["No flood: no water in the "
                                 "scanned fort volume."])

    def test_flood_snapshot_capped(self):
        state = state_with(
            citizens=[(i, f"Dwarf{i}", 100, 100, 175)
                      for i in range(1, 6)],
            buildings=[(7, "Carpenters", 99, 99, 101, 101, 175)])
        det = detect_flood([tile(100, 100, 175, depth=7)],
                           fort_areas=FORT, state=state)
        lines = flood_snapshot_lines(det)
        self.assertLessEqual(len(lines), 3)
        self.assertIn("critical", lines[0])

    def test_failed_detection_snapshot(self):
        lines = flood_snapshot_lines({"ok": False, "error": "bad"})
        self.assertEqual(len(lines), 1)
        self.assertIn("failed", lines[0])

    def test_event_only_when_flooding(self):
        det = detect_flood([], fort_areas=FORT)
        self.assertIsNone(flood_event(det))
        det = detect_flood([tile(100, 100, 175, depth=5)],
                           fort_areas=FORT)
        event = flood_event(det)
        self.assertEqual(event["kind"], "flood")
        self.assertEqual(event["severity"], "danger")


class TestMalformedInput(unittest.TestCase):
    def test_bad_inputs_raise(self):
        bad = [
            (lambda: cluster_water_tiles("nope")),
            (lambda: cluster_water_tiles([{"x": "a", "y": 1, "z": 1,
                                           "depth": 1}])),
            (lambda: cluster_water_tiles(
                [{"x": 1, "y": 1, "z": 1, "depth": 9}])),
            (lambda: cluster_water_tiles(
                [{"x": 1, "y": 1, "z": 1, "depth": 1,
                  "liquid": "lava"}])),
            (lambda: detect_flood([], fort_areas="nope")),
            (lambda: detect_flood([], fort_areas=[
                {"x1": 5, "y1": 5, "x2": 1, "y2": 5, "z": 1}])),
            (lambda: detect_flood([], fort_areas=FORT, tick=-1)),
            (lambda: detect_flood([], fort_areas=FORT, tick="soon")),
            (lambda: diff_scans([], "nope")),
            (lambda: drain_check([[1, 2]], fort_areas=FORT,
                                 outlets=[[1, 2, 3]])),
            (lambda: drain_check([[100, 100, 175]], fort_areas=FORT,
                                 outlets=[[120, 100, 174]],
                                 map_size="nope")),
            (lambda: drain_check([[100, 100, 175]], fort_areas=FORT,
                                 outlets=[[120, 100, 174]],
                                 map_size=[1, 2])),
            (lambda: plan_drain_channel({"tiles": "nope"},
                                        outlets=[], fort_areas=FORT)),
            (lambda: plan_drain_channel(
                {"id": 0, "tiles": [tile(100, 100, 175)]},
                outlets=[[120, 100, 174]], fort_areas=FORT,
                map_size="nope")),
            (lambda: plan_response("nope")),
            (lambda: plan_prevention([], [], fort_areas=FORT,
                                     entrances="nope")),
            (lambda: assess_recovery(None, None, {"tiles": "nope"})),
            (lambda: flood_snapshot_lines("nope")),
            (lambda: flood_event("nope")),
            (lambda: parse_fort_water_scan({"ok": True})),
            (lambda: parse_fort_water_scan(
                {"ok": True, "water": {"tiles": "nope"}})),
            (lambda: identify_source({"tiles": "nope"})),
        ]
        for fn in bad:
            with self.assertRaises(ValueError, msg=repr(fn)):
                fn()

    def test_drain_refusals_are_dicts_not_raises(self):
        # Refusal semantics: an undiggable drain is returned as
        # {"ok": False, ...}, never raised — the caller decides.
        check = drain_check([], fort_areas=FORT, outlets=[])
        self.assertFalse(check["ok"])
        self.assertIn("fix", check)

    def test_conflicting_liquids_at_one_tile_raise(self):
        with self.assertRaises(ValueError):
            cluster_water_tiles([
                tile(10, 10, 5, liquid="water"),
                tile(10, 10, 5, liquid="magma")])


if __name__ == "__main__":
    unittest.main()
