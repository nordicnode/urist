"""Tests for the R2-14 flood wiring (pure flood module -> live loop).

Offline only: a fake DFHack client, a Daemon with mocked RPC, and
synthetic states. No DF install needed.

Covers the wiring points, not the module itself (tests/test_flood.py
owns that): the slow-cadence scan, the per-tick detection + event,
the snapshot Flood section, the briefing, the drain composition
(drain_check, never check_dig_box), and the buildings.lua
gate_flags read-back.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import daemon as daemon_mod  # noqa: E402
from dfagent_harness.assembler import assemble  # noqa: E402
from dfagent_harness.briefings import brief_for  # noqa: E402
from dfagent_harness.catalog import _TASK_NOTES, describe_task  # noqa: E402
from dfagent_harness.daemon import (  # noqa: E402
    WATER_SCAN_EVERY_TICKS,
    _building_rects,
    _drain_boxes,
    _flood_cluster_signature,
    _flood_outlets,
    _fort_area_rects,
    _fort_water_bbox,
)
from dfagent_harness.events import EVENT_TYPES  # noqa: E402
from dfagent_harness.flood import (  # noqa: E402
    detect_flood,
    plan_response,
)
from dfagent_harness.observe import (  # noqa: E402
    FAST_SECTIONS,
    SECTIONS,
    collect,
    run_flood_connectivity,
    run_fort_water_scan,
)
from dfagent_harness.store import Store  # noqa: E402
from dfagent_harness.wiki import prefetch_for_event  # noqa: E402
from test_assembler import _state as _assembler_state  # noqa: E402
from wiki_fixture import WikiFixtureMixin  # noqa: E402

# -- shared synthetic fixtures --------------------------------------
# A workshop rect at z=1, and a 3x3 flood of depth-7 water inside it.
# The map is 60x60, 3 z-levels, so the map-edge outlets sit far from
# the fort rect (drain_check wants the outlet >= 3 tiles away).
WORKSHOP = {"id": 1, "type": "Workshop", "subtype": "Masons",
            "x1": 20, "y1": 20, "x2": 22, "y2": 22, "z": 1}
MAP = {"size_tiles": [60, 60], "z_levels": 3}


def _flood_tiles(x1=20, y1=20, x2=22, y2=22, z=1, depth=7):
    return [{"x": x, "y": y, "z": z, "depth": depth, "liquid": "water"}
            for x in range(x1, x2 + 1) for y in range(y1, y2 + 1)]


def _daemon_state(tiles=None):
    """A minimal state with one workshop, a status clock, and a map."""
    return {
        "status": {"year": 125, "year_tick": 72000, "paused": True,
                   "population": {"citizens": 7, "animals": 0}},
        "buildings": {"list": [dict(WORKSHOP)], "summary": []},
        "units": {"citizens": [], "hostiles": []},
        "stocks": {},
        "jobs": {"list": []},
        "map": dict(MAP),
        "water": {"tiles": tiles or [], "bbox": [20, 20, 1, 22, 22, 1],
                  "scan_seconds": 0.5},
    }


def _spatial_cache(lived_blocks, xb=4, yb=4):
    """A fake server spatial cache: one whole-map non-surface
    area (the S2 shape — area_0001 spans the map, so the
    coarse fort-area rect is whole-map) + the lived blocks
    (the workshop's block only, 21 = block (1,1,1) on a 60x60
    map with 4x4 blocks)."""
    return {"areas": {
        "areas": [{
            "id": "area_0001", "name": "Room", "kind": "room",
            "bbox": {"x0": 0, "y0": 0, "x1": 59, "y1": 59,
                     "z0": 1, "z1": 1},
            "contents": {"buildings": ["workshop x1"]},
            "connections": [], "blocks": 600,
        }],
        "lived_blocks": lived_blocks,
        "x_blocks": xb, "y_blocks": yb,
        "surface_z": 1,
    }}


class FakeWaterClient:
    """Serves a canned fort-water-scan payload; records the codes."""

    def __init__(self, tiles, scan_seconds=0.5):
        self.tiles = tiles
        self.scan_seconds = scan_seconds
        self.lua_calls: list[str] = []

    def get_version(self):
        return {"version": "0.47.05-r8"}

    def run_lua_json(self, code, timeout=None):
        self.lua_calls.append(code)
        if "FORT_WATER_SCAN_LUA" not in code:
            raise AssertionError("fake client got a non-water probe")
        return {"ok": True, "section": "water",
                "water": {"tiles": [dict(t) for t in self.tiles],
                          "scan_seconds": self.scan_seconds}}


def _make_daemon(tmp):
    """A Daemon with a real journal (tmp state dir), no client/bus."""
    daemon = daemon_mod.Daemon(state_dir=Path(tmp))
    daemon.journal = mock.Mock()
    daemon.bus = mock.Mock()
    daemon.planner = SimpleNamespace(ticks=0)
    return daemon


# -- observe: the water probe ----------------------------------------
class TestRunFortWaterScan(unittest.TestCase):
    def test_valid_bbox_returns_tiles(self):
        tiles = _flood_tiles()
        out = run_fort_water_scan(FakeWaterClient(tiles),
                                  (20, 20, 1, 22, 22, 1))
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["tiles"]), 9)
        self.assertEqual(out["scan_seconds"], 0.5)
        # The tiles are the parsed scan rows, not the raw payload.
        self.assertEqual(out["tiles"][0]["liquid"], "water")

    def test_malformed_bboxes_refuse(self):
        client = FakeWaterClient([])
        for bad in (None, (1, 2, 3, 4, 5), (1, 2, 3, 4, 5, 6, 7),
                    ("20", 20, 1, 22, 22, 1), (True, 20, 1, 22, 22, 1),
                    (22, 20, 1, 20, 22, 1), (20, 22, 1, 22, 20, 1),
                    (20, 20, 2, 22, 22, 1)):
            out = run_fort_water_scan(client, bad)
            self.assertFalse(out["ok"], f"bbox {bad!r} must refuse")
            self.assertIn("error", out)
        # Nothing was sent to the game for any of them.
        self.assertEqual(client.lua_calls, [])

    def test_non_object_json_refuses(self):
        class BadClient(FakeWaterClient):
            def run_lua_json(self, code, timeout=None):
                self.lua_calls.append(code)
                return [1, 2, 3]

        out = run_fort_water_scan(BadClient([]), (20, 20, 1, 22, 22, 1))
        self.assertFalse(out["ok"])
        self.assertIn("error", out)

    def test_water_is_a_section_but_not_fast(self):
        self.assertIn("water", SECTIONS)
        self.assertNotIn("water", FAST_SECTIONS)

    def test_collect_water_without_bbox_refuses_without_probing(self):
        client = FakeWaterClient(_flood_tiles())
        state = collect(client, sections=("water",))
        self.assertNotIn("water", state)
        self.assertEqual(len(state["errors"]), 1)
        self.assertEqual(state["errors"][0]["section"], "water")
        self.assertIn("bbox", state["errors"][0]["error"])
        self.assertEqual(client.lua_calls, [])

    def test_collect_water_with_bbox_stores_scan(self):
        tiles = _flood_tiles()
        client = FakeWaterClient(tiles)
        state = collect(client, sections=("water",),
                        water_bbox=(20, 20, 1, 22, 22, 1))
        self.assertEqual(state["errors"], [])
        self.assertEqual(len(state["water"]["tiles"]), 9)
        self.assertEqual(state["water"]["bbox"], [20, 20, 1, 22, 22, 1])
        self.assertEqual(len(client.lua_calls), 1)


# -- events / briefing / wiki / catalog ------------------------------
class TestFloodKindWiring(WikiFixtureMixin, unittest.TestCase):
    # The wiki path runs against the repo-local fixture (see
    # wiki_fixture.py), not the external DF wiki export — CI has
    # no export, so an unpatched prefetch_for_event("flood")
    # returns [] there and this test fails only in CI.
    def test_flood_is_an_event_kind(self):
        self.assertIn("flood", EVENT_TYPES)

    def test_flood_briefing_exists_and_promises_nothing_fake(self):
        brief = brief_for("flood")
        self.assertIsNotNone(brief)
        for key in ("what", "matters", "options", "cost"):
            self.assertIn(key, brief)
            self.assertTrue(brief[key], f"briefing {key} is empty")
        text = " ".join(v for v in brief.values()
                        if isinstance(v, str)).lower()
        # The briefing must not promise a wall-build action, a
        # burrow route, or lever linking — none of those exist, and
        # the briefing says so outright.
        self.assertIn("drain_flood", text)
        self.assertIn("no lever-link route, wall-build action, or "
                      "burrow route exists yet", text)

    def test_flood_wiki_prefetch(self):
        queries = prefetch_for_event("flood")
        self.assertTrue(queries)
        self.assertTrue(all(isinstance(q, dict)
                            and "slug" in q and "title" in q
                            for q in queries))
        self.assertTrue(any(q["slug"] == "flood" for q in queries))

    def test_drain_flood_task_described(self):
        desc = describe_task("drain_flood")
        self.assertIsNotNone(desc)
        self.assertEqual(desc["name"], "task:drain_flood")
        self.assertIn("drain", desc["about"].lower())
        self.assertIn("flood", _TASK_NOTES["drain_flood"]["needs"])


# -- assembler: the Flood section ------------------------------------
class TestAssembleFloodSection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "store.db")

    def tearDown(self):
        self.tmp.cleanup()

    def _flood_lines(self, state):
        snap = assemble(state, store=self.store)
        text = snap["sections"].get("flood")
        return text.splitlines() if text is not None else None

    def test_no_scan_yet(self):
        state = _assembler_state()
        state.pop("flood", None)
        lines = self._flood_lines(state)
        self.assertIsNotNone(lines)
        self.assertTrue(any("no water scan yet" in line
                            for line in lines))

    def test_live_flood_capped_at_three_lines(self):
        state = _assembler_state()
        tiles = _flood_tiles()
        detection = detect_flood(
            tiles, fort_areas=_fort_area_rects(_daemon_state()),
            state=_daemon_state(tiles))
        self.assertTrue(detection["flood"])
        state["flood"] = detection
        lines = self._flood_lines(state)
        self.assertIsNotNone(lines)
        self.assertLessEqual(len(lines), 3)
        self.assertTrue(any("Flood" in line for line in lines))

    def test_detection_refusal_shows_the_failure(self):
        state = _assembler_state()
        state["flood"] = {"ok": False,
                          "error": "fort_areas is empty"}
        lines = self._flood_lines(state)
        self.assertIsNotNone(lines)
        self.assertTrue(any("fort_areas is empty" in line
                            for line in lines))

    def test_drainable_flood_item_names_the_action(self):
        # A flood with an executable drain step: the attention
        # item must point the model at the drain_flood action
        # it can propose — never at a POST the live loop cannot
        # make.
        from dfagent_harness.attention import build_attention
        tiles = _flood_tiles()
        state = _daemon_state(tiles)
        detection = detect_flood(
            tiles, fort_areas=_fort_area_rects(state), state=state)
        plan = plan_response(
            detection, outlets=[[59, 20, 1]],
            fort_areas=_fort_area_rects(state),
            map_size=(60, 60, 3))
        self.assertTrue(any(
            s.get("task") == "drain the flood"
            and s.get("executable") is True
            for s in plan.get("steps") or []))
        state["flood"] = detection
        state["flood_plan"] = plan
        items = build_attention(state, None)
        flood = [i for i in items if i["kind"] == "flood"]
        self.assertEqual(len(flood), 1)
        self.assertIn("run drain_flood", flood[0]["text"])
        self.assertNotIn("POST /v1/tasks", flood[0]["text"])

    def test_dry_scan_says_no_flood(self):
        state = _assembler_state()
        detection = detect_flood(
            [], fort_areas=_fort_area_rects(_daemon_state()),
            state=_daemon_state())
        self.assertFalse(detection["flood"])
        state["flood"] = detection
        lines = self._flood_lines(state)
        self.assertIsNotNone(lines)
        self.assertTrue(any("no water in the scanned fort volume"
                            in line.lower()
                            for line in lines))


# -- daemon pure helpers ---------------------------------------------
class TestDaemonFloodHelpers(unittest.TestCase):
    def test_fort_area_rects_from_buildings(self):
        rects = _fort_area_rects(_daemon_state())
        self.assertEqual(rects, [{"x1": 20, "y1": 20, "x2": 22,
                                  "y2": 22, "z": 1}])

    def test_building_rects_are_precise_not_bboxes(self):
        # The drain clearance + the lived-room test measure from
        # building rects: a whole-map area bbox must never leak
        # into them, even when _fort_area_rects still emits it
        # for the (coarse) scan bbox.
        state = _daemon_state()
        self.assertEqual(_building_rects(state),
                         [{"x1": 20, "y1": 20, "x2": 22,
                           "y2": 22, "z": 1}])
        areas = [{"kind": "room",
                  "bbox": {"x0": 0, "y0": 0, "x1": 59, "y1": 59,
                           "z0": 1, "z1": 1},
                  "contents": {"buildings": ["workshop x1"]}}]
        rects = _fort_area_rects(state, areas)
        self.assertIn({"x1": 0, "y1": 0, "x2": 59, "y2": 59,
                       "z": 1}, rects)
        self.assertEqual(_building_rects(state),
                         [{"x1": 20, "y1": 20, "x2": 22,
                           "y2": 22, "z": 1}])

    def test_fort_water_bbox_wraps_rects(self):
        rects = _fort_area_rects(_daemon_state())
        bbox = _fort_water_bbox(rects)
        self.assertEqual(bbox, (20, 20, 1, 22, 22, 1))

    def test_cluster_signature_stable_and_distinct(self):
        tiles = _flood_tiles()
        detection = detect_flood(
            tiles, fort_areas=_fort_area_rects(_daemon_state()),
            state=_daemon_state(tiles))
        sig = _flood_cluster_signature(detection["clusters"][0])
        self.assertIsNotNone(sig)
        self.assertEqual(
            sig, _flood_cluster_signature(detection["clusters"][0]))
        moved = _flood_tiles(x1=30, y1=30, x2=32, y2=32)
        # The moved cluster needs its own lived anchor (a
        # workshop at the new tiles), or the lived-room test
        # correctly reports it isolated instead of a flood.
        moved_state = _daemon_state(moved)
        moved_state["buildings"]["list"] = [
            {"id": 2, "type": "Workshop",
             "x1": 30, "y1": 30, "x2": 32, "y2": 32, "z": 1}]
        other = detect_flood(
            moved, fort_areas=[{"x1": 30, "y1": 30, "x2": 32,
                                "y2": 32, "z": 1}],
            state=moved_state)
        self.assertNotEqual(
            sig, _flood_cluster_signature(other["clusters"][0]))

    def test_flood_outlets_are_map_edges(self):
        tiles = _flood_tiles()
        detection = detect_flood(
            tiles, fort_areas=_fort_area_rects(_daemon_state()),
            state=_daemon_state(tiles))
        outlets = _flood_outlets(_daemon_state(tiles), detection)
        self.assertTrue(outlets)
        for outlet in outlets:
            self.assertTrue(outlet[0] in (0, 59)
                            or outlet[1] in (0, 59))
            self.assertEqual(outlet[2], 1)

    def test_drain_boxes_group_dry_runs_and_skip_wet(self):
        # An L-path: east along y=20 from x=20 to x=10, then north
        # to y=30. The first three tiles (x=20..22) are wet.
        path = [(x, 20, 1) for x in range(20, 9, -1)]
        path += [(10, y, 1) for y in range(21, 31)]
        wet = {(20, 20, 1), (21, 20, 1), (22, 20, 1)}
        boxes = _drain_boxes(path, wet)
        self.assertEqual(len(boxes), 2)
        # The east run starts after the wet tiles; the turn closes
        # it, and the north run is its own box.
        self.assertEqual(boxes[0], (10, 20, 1, 19, 20, 1))
        self.assertEqual(boxes[1], (10, 21, 1, 10, 30, 1))
        # A path that is entirely wet yields no boxes.
        self.assertEqual(
            _drain_boxes([(20, 20, 1), (21, 20, 1), (22, 20, 1)],
                         wet), [])

    def test_drain_boxes_split_on_z_change(self):
        path = [(10, 20, 1), (11, 20, 1), (11, 20, 2), (12, 20, 2)]
        boxes = _drain_boxes(path, set())
        self.assertEqual(boxes, [(10, 20, 1, 11, 20, 1),
                                 (11, 20, 2, 12, 20, 2)])


# -- daemon: scan cadence + detection + event ------------------------
class TestDaemonWaterScanCadence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.daemon = _make_daemon(self.tmp.name)
        self.paused = mock.patch(
            "dfagent_harness.read_safety.paused_read",
            lambda client, fn, **kw: fn())
        self.paused.start()

    def tearDown(self):
        self.paused.stop()
        self.tmp.cleanup()

    def _scan_state(self, ticks):
        self.daemon.planner.ticks = ticks
        self.daemon.client = FakeWaterClient(_flood_tiles())
        return _daemon_state()

    def test_no_scan_off_cadence(self):
        state = self._scan_state(1)
        self.assertFalse(self.daemon._maybe_water_scan(state))
        self.assertEqual(self.daemon.client.lua_calls, [])
        self.assertIsNone(self.daemon._flood_scan)

    def test_scan_on_cadence_tick(self):
        state = self._scan_state(WATER_SCAN_EVERY_TICKS)
        self.assertTrue(self.daemon._maybe_water_scan(state))
        self.assertEqual(len(self.daemon.client.lua_calls), 1)
        self.assertEqual(len(self.daemon._flood_scan), 9)

    def test_scan_forced_by_dig_warning_flag(self):
        state = self._scan_state(3)
        self.daemon._flood_scan_due = True
        self.assertTrue(self.daemon._maybe_water_scan(state))
        self.assertEqual(len(self.daemon.client.lua_calls), 1)
        # The flag is consumed: the next off-cadence tick scans
        # nothing.
        self.assertFalse(self.daemon._maybe_water_scan(state))

    def test_no_fort_areas_refuses_and_journals_once(self):
        state = self._scan_state(WATER_SCAN_EVERY_TICKS)
        state["buildings"] = {"list": []}
        self.assertFalse(self.daemon._maybe_water_scan(state))
        self.assertEqual(self.daemon.client.lua_calls, [])
        self.daemon.journal.log_event.assert_called()
        calls = self.daemon.journal.log_event.call_count
        self.assertFalse(self.daemon._maybe_water_scan(state))
        self.assertEqual(self.daemon.journal.log_event.call_count,
                         calls)

    def test_oversize_bbox_refuses(self):
        state = self._scan_state(WATER_SCAN_EVERY_TICKS)
        state["buildings"] = {"list": [
            {"id": 1, "type": "Workshop",
             "x1": 0, "y1": 0, "x2": 500, "y2": 500, "z": 1}]}
        self.assertFalse(self.daemon._maybe_water_scan(state))
        self.assertEqual(self.daemon.client.lua_calls, [])


class TestDaemonDetectFlood(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.daemon = _make_daemon(self.tmp.name)
        self.paused = mock.patch(
            "dfagent_harness.read_safety.paused_read",
            lambda client, fn, **kw: fn())
        self.paused.start()

    def tearDown(self):
        self.paused.stop()
        self.tmp.cleanup()

    def _detect(self, tiles, ticks=10):
        self.daemon.planner.ticks = ticks
        self.daemon.client = FakeWaterClient(tiles)
        state = _daemon_state(tiles)
        self.daemon._detect_flood(state)
        return state

    def test_flood_fires_event_once_per_new_cluster(self):
        state = self._detect(tiles=_flood_tiles())
        self.assertTrue(state["flood"]["flood"])
        self.assertEqual(state["flood"]["severity"], "danger")
        self.assertIn("flood_plan", state)
        self.assertEqual(self.daemon.bus.publish.call_count, 1)
        event = self.daemon.bus.publish.call_args[0][0]
        self.assertEqual(event["type"], "flood")
        self.assertEqual(event["severity"], "warning")
        self.assertIn("clusters", event["data"])
        # The same flood on the next tick (same cached scan) fires
        # nothing new.
        self._detect(tiles=_flood_tiles(), ticks=11)
        self.assertEqual(self.daemon.bus.publish.call_count, 1)

    def test_new_cluster_fires_again(self):
        self._detect(tiles=_flood_tiles())
        self.assertEqual(self.daemon.bus.publish.call_count, 1)
        # A second cluster elsewhere is a new signature.
        moved = _flood_tiles(x1=40, y1=40, x2=42, y2=42)
        state = _daemon_state(moved)
        state["buildings"]["list"].append(
            {"id": 2, "type": "Workshop",
             "x1": 40, "y1": 40, "x2": 42, "y2": 42, "z": 1})
        self.daemon._flood_scan = moved
        self.daemon._flood_scan_tick = 125 * 403200 + 72000
        self.daemon.planner.ticks = 11
        self.daemon._detect_flood(state)
        self.assertEqual(self.daemon.bus.publish.call_count, 2)

    def test_dry_scan_fires_nothing_and_clears(self):
        self._detect(tiles=_flood_tiles())
        self.assertEqual(self.daemon.bus.publish.call_count, 1)
        # Game-tick cadence: a dry rescan is due only once the
        # clock has advanced WATER_SCAN_EVERY_GAME_TICKS.
        self.daemon.planner.ticks = 20
        self.daemon.client = FakeWaterClient([])
        state = _daemon_state([])
        state["status"]["year_tick"] += 12000
        self.daemon._detect_flood(state)
        self.assertFalse(state["flood"]["flood"])
        self.assertNotIn("flood_plan", state)
        self.assertEqual(self.daemon.bus.publish.call_count, 1)
        self.assertEqual(self.daemon._flood_known_clusters, set())

    def test_spatial_lived_blocks_cold_cache_is_none(self):
        self.assertEqual(self.daemon._spatial_lived_blocks(),
                         (None, None))

    def test_spatial_lived_blocks_reads_cache(self):
        self.daemon.server = SimpleNamespace(
            spatial_cache=_spatial_cache([21]))
        blocks, dims = self.daemon._spatial_lived_blocks()
        self.assertEqual(blocks, {21})
        self.assertEqual(dims, (4, 4))

    def test_spatial_lived_blocks_malformed_degrades(self):
        self.daemon.server = SimpleNamespace(
            spatial_cache={"areas": {"lived_blocks": ["x"],
                                     "x_blocks": 4, "y_blocks": 4}})
        self.assertEqual(self.daemon._spatial_lived_blocks(),
                         (None, None))

    def test_isolated_pocket_fires_no_event_and_watches_once(self):
        # Water in the whole-map area rect but in no lived block,
        # no building, near no dwarf: the S2 shape. No flood, no
        # event, no plan — one flood_watch journal row, once.
        self.daemon.server = SimpleNamespace(
            spatial_cache=_spatial_cache([21]))
        pocket = _flood_tiles(x1=40, y1=40, x2=42, y2=42)
        state = self._detect(tiles=pocket)
        self.assertFalse(state["flood"]["flood"])
        self.assertEqual(len(state["flood"]["isolated_clusters"]), 1)
        self.assertIn("isolated water pocket",
                      state["flood"]["summary"])
        self.assertEqual(self.daemon.bus.publish.call_count, 0)
        self.assertNotIn("flood_plan", state)
        watch = [c for c in
                 self.daemon.journal.log_event.call_args_list
                 if c[0][0] == "flood_watch"]
        self.assertEqual(len(watch), 1)
        # The watch line names the pocket itself (9 tiles, depth
        # 7, at its centroid) — never the flood summary.
        self.assertIn("isolated water pocket: 9 tiles, max depth 7",
                      watch[0][0][1])
        self.assertIn("(41, 41, z1)", watch[0][0][1])
        # The same pocket on the next tick journals nothing new.
        self._detect(tiles=pocket, ticks=11)
        watch = [c for c in
                 self.daemon.journal.log_event.call_args_list
                 if c[0][0] == "flood_watch"]
        self.assertEqual(len(watch), 1)

    def test_pocket_watched_even_while_a_flood_rages(self):
        # A pocket that appears while the rooms are flooded still
        # gets its one flood_watch line — the watch is not gated
        # on the flood being clear. The flood still fires its own
        # event, and the pocket is still isolated, never a second
        # flood.
        self.daemon.server = SimpleNamespace(
            spatial_cache=_spatial_cache([21]))
        tiles = _flood_tiles() + _flood_tiles(x1=40, y1=40,
                                              x2=42, y2=42)
        state = self._detect(tiles=tiles)
        self.assertTrue(state["flood"]["flood"])
        self.assertEqual(self.daemon.bus.publish.call_count, 1)
        self.assertEqual(len(state["flood"]["isolated_clusters"]), 1)
        watch = [c for c in
                 self.daemon.journal.log_event.call_args_list
                 if c[0][0] == "flood_watch"]
        self.assertEqual(len(watch), 1)
        # The watch line names the pocket, not the flood summary.
        self.assertIn("isolated water pocket: 9 tiles, max depth 7",
                      watch[0][0][1])
        self.assertIn("(41, 41, z1)", watch[0][0][1])
        # Next tick: same pocket, no new watch line.
        self._detect(tiles=tiles, ticks=11)
        watch = [c for c in
                 self.daemon.journal.log_event.call_args_list
                 if c[0][0] == "flood_watch"]
        self.assertEqual(len(watch), 1)

    def test_room_flood_with_whole_map_area_still_drains(self):
        # The clearance fix at daemon level: with a whole-map
        # area rect in the cache, the OLD code measured the drain
        # from it and refused every outlet; the plan now measures
        # from the building rects, so the drain step is executable.
        self.daemon.server = SimpleNamespace(
            spatial_cache=_spatial_cache([21]))
        state = self._detect(tiles=_flood_tiles())
        self.assertTrue(state["flood"]["flood"])
        self.assertEqual(state["flood"]["severity"], "danger")
        self.assertEqual(self.daemon.bus.publish.call_count, 1)
        drain = [s for s in state["flood_plan"]["steps"]
                 if s["task"] == "drain the flood"]
        self.assertEqual(len(drain), 1)
        self.assertTrue(drain[0]["executable"])
        self.assertEqual(drain[0]["action"]["kind"], "channel")


# -- daemon: the drain composition -----------------------------------
class TestDaemonDrainFloodTask(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.daemon = _make_daemon(self.tmp.name)
        self.paused = mock.patch(
            "dfagent_harness.read_safety.paused_read",
            lambda client, fn, **kw: fn())
        self.paused.start()
        # A real detection + plan on the synthetic flood, so the
        # drain step is the module's own (never hand-built).
        tiles = _flood_tiles()
        state = _daemon_state(tiles)
        rects = _fort_area_rects(state)
        detection = detect_flood(tiles, fort_areas=rects, state=state)
        assert detection["flood"]
        outlets = _flood_outlets(state, detection)
        plan = plan_response(detection, state=state, outlets=outlets,
                             fort_areas=rects, map_size=(60, 60, 3))
        self.tiles = tiles
        self.state = state
        self.detection = detection
        self.plan = plan
        self.daemon._flood_detection = detection
        self.daemon._flood_plan = plan
        self.daemon._flood_scan = tiles
        self.daemon._flood_scan_bbox = (20, 20, 1, 22, 22, 1)
        self.daemon.client = mock.Mock()

    def tearDown(self):
        self.paused.stop()
        self.tmp.cleanup()

    def _run(self, after_tiles, fail_claim_first=False,
             stair_shape="floor"):
        """Run the drain task with the dig fakes + a verification
        re-scan returning ``after_tiles``. With
        ``fail_claim_first``, the first dig_to_completion call
        fails with the unclaimed-job reason (a busy pick-holder)
        and the second succeeds — the composition must retry
        onto the existing job instead of failing at once.
        ``stair_shape`` is the tile_shapes mock's behaviour:
        "floor" (every path tile reads WALL, every tile above
        reads FLOOR except the picked tile's roof, which reads
        WALL — a new UpDownStair is dug into that rock), "open"
        (the picked stair tile reads FLOOR at its own level, the
        space below already open — a DownStair is dug), "above"
        (the picked tile reads FLOOR below and STAIR_DOWN
        above — a stair from a previous attempt, reused),
        "reuse" (the picked tile already reads STAIR_UPDOWN —
        the stair is reused, none is dug), or "no-stair" (every
        tile above reads FLOOR and every path tile reads WALL —
        no diggable stair site exists, so the tunnel is dug
        without one when the flooded room floor is standable)."""
        designate_calls = []
        dig_calls = []
        dig_attempts = {"n": 0}
        self.dig_kwargs = []

        def fake_designate(client, box, mode=None, **kw):
            designate_calls.append((box, mode))
            return SimpleNamespace(ok=True, reason="ok")

        def fake_dig(client, box, mode=None, **kw):
            dig_calls.append((box, mode))
            self.dig_kwargs.append(kw)
            dig_attempts["n"] += 1
            if fail_claim_first and dig_attempts["n"] == 1:
                return SimpleNamespace(
                    ok=False,
                    reason=("Dig job 1562 was not claimed by any "
                            "miner within 30.0s"))
            return SimpleNamespace(ok=True, reason="ok")

        self.daemon._run_water_scan = \
            lambda state, bbox: after_tiles
        drain_check_calls = []
        real_drain_check = __import__(
            "dfagent_harness.flood", fromlist=["drain_check"]
        ).drain_check

        def recording_drain_check(*args, **kwargs):
            drain_check_calls.append((args, kwargs))
            return real_drain_check(*args, **kwargs)

        patches = [
            mock.patch("dfagent_harness.actions.designate_dig",
                       fake_designate),
            mock.patch("dfagent_harness.actions.dig_to_completion",
                       fake_dig),
            mock.patch("dfagent_harness.flood.drain_check",
                       recording_drain_check),
            mock.patch("dfagent_harness.digging.check_dig_box",
                       side_effect=AssertionError(
                           "drain must never call check_dig_box")),
        ]
        # The stair site probe (tile_shapes): path tiles read
        # WALL, the tiles above them FLOOR — except in "reuse"
        # mode, where the interior path tile the search would
        # pick for a new stair already reads STAIR_UPDOWN (a
        # stair from a previous attempt), and in "open" mode,
        # where that tile reads FLOOR at its own level (the
        # space below is already open — a DownStair, not an
        # UpDownStair, carves its roof). The outlet-end tile
        # itself is a map-edge tile, which the search skips
        # outright, so the picked tile is the last path tile
        # that is neither an edge tile nor wet.
        def _fake_shapes(client, tiles):
            out = {}
            wet = {(t["x"], t["y"], t["z"]) for t in self.tiles}
            for (x, y, z) in tiles:
                if (x, y, z) in wet:
                    # The flooded room floor: standable and
                    # wadeable (depth 2, the live scratch flood's
                    # shape — a depth-7 flood would correctly fail
                    # the no-stair reachability gate).
                    out[(x, y, z)] = ("FLOOR", 2)
                else:
                    out[(x, y, z)] = (
                        ("FLOOR", 0) if z == 2 else ("WALL", 0))
            if stair_shape in ("floor", "reuse", "open", "above") \
                    and tiles:
                size = (self.state.get("map") or {}).get(
                    "size_tiles") or [60, 60]
                path_tiles = tiles[0::2]
                for (x, y, z) in reversed(path_tiles):
                    if (x == 0 or y == 0 or x >= size[0] - 1
                            or y >= size[1] - 1):
                        continue
                    if (x, y, z) in wet:
                        continue
                    if stair_shape == "floor":
                        # The picked tile's roof is rock: an
                        # UpDownStair carved there is diggable (an
                        # UpDownStair on open floor is removed by
                        # the game — live, job 2588).
                        out[(x, y, z + 1)] = ("WALL", 0)
                    elif stair_shape == "reuse":
                        out[(x, y, z)] = ("STAIR_UPDOWN", 0)
                    elif stair_shape == "open":
                        out[(x, y, z)] = ("FLOOR", 0)
                    else:  # "above": stair already dug overhead
                        out[(x, y, z)] = ("FLOOR", 0)
                        out[(x, y, z + 1)] = ("STAIR_DOWN", 0)
                    break
            return out

        patches.append(
            mock.patch("dfagent_harness.digging.tile_shapes",
                       side_effect=_fake_shapes))
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        import time
        result = self.daemon._run_drain_flood_task(
            self.state, time.monotonic(), 120.0, {})
        return result, designate_calls, dig_calls, drain_check_calls

    def test_drain_digs_dry_boxes_and_verifies(self):
        drain_step = next(
            s for s in self.plan["steps"]
            if s.get("task") == "drain the flood")
        self.assertTrue(drain_step["executable"])
        # The re-scan shows only 2 of the 9 tiles left.
        after = self.tiles[:2]
        result, designate_calls, dig_calls, drain_check_calls = \
            self._run(after)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["evidence"]["water_before"], 9)
        self.assertEqual(result["evidence"]["water_after"], 2)
        # drain_check ran (the composition's gate); check_dig_box
        # never did (the AssertionError patch would have fired).
        self.assertEqual(len(drain_check_calls), 1)
        # Every tunnel box was designated as a Default dig, then
        # dug as one — plus one UpDownStair (the tunnel's dry
        # access, dug first at the path tile nearest the outlet).
        # The mode is "dig", not "channel": a Channel needs FLOOR
        # tiles one level above the path, and this path's surface
        # has 17 non-FLOOR tiles with no clearing route (probed
        # live 2026-12-04) — so the composition digs the path
        # rock itself (see _run_drain_flood_task). The stair is
        # an UpDownStair here because the picked tile reads WALL
        # at its own level (solid rock below — it must carve
        # both levels); see test_stair_over_open_space_is_a_
        # down_stair for the open-below case.
        self.assertTrue(designate_calls)
        stair_calls = [c for c in dig_calls
                       if c[1] == "up-down-stair"]
        self.assertEqual(len(stair_calls), 1)
        self.assertEqual(len(dig_calls),
                         len(designate_calls) + 1)
        for _box, mode in designate_calls:
            self.assertEqual(mode, "dig")
        for _box, mode in dig_calls:
            self.assertIn(mode, ("dig", "up-down-stair"))
        # The stair is a 1x1 box one level above the path, and
        # never on the map edge (a down-stair at x=0 never
        # spawns a job — proven live 2026-12-04).
        stair_box = stair_calls[0][0]
        self.assertEqual(stair_box[2], stair_box[5])
        self.assertEqual(stair_box[2], 2)
        self.assertGreater(stair_box[0], 0)
        self.assertGreater(stair_box[1], 0)
        # No box covers a wet tile: the path's flooded start is
        # skipped, never designated.
        wet = {(t["x"], t["y"], t["z"]) for t in self.tiles}
        for (box, _mode) in designate_calls:
            x1, y1, z1, x2, y2, z2 = box
            for x in range(x1, x2 + 1):
                for y in range(y1, y2 + 1):
                    self.assertNotIn((x, y, z1), wet)

    def test_drain_reports_equalization_not_success(self):
        # The re-scan shows no drop: the source is still open.
        result, _d, _g, _c = self._run(self.tiles)
        self.assertFalse(result["ok"])
        self.assertIn("source is still open", result["reason"])

    def test_no_flood_refuses_without_digging(self):
        self.daemon._flood_detection = {"ok": True, "flood": False}
        self.daemon._flood_plan = None
        result, designate_calls, dig_calls, _c = self._run([])
        self.assertFalse(result["ok"])
        self.assertIn("no current flood", result["reason"])
        self.assertEqual(designate_calls, [])
        self.assertEqual(dig_calls, [])

    def test_malformed_drain_path_refuses_without_digging(self):
        # A drain step whose path carries a short entry (or a
        # non-int coordinate) must refuse, never crash the task
        # in the stair search (which indexes tile[2]).
        for bad_path in ([[1, 2], [3, 4, 5]], [[1, 2, "x"]]):
            step = next(s for s in self.plan["steps"]
                        if s.get("task") == "drain the flood")
            step["action"]["path"] = bad_path
            result, designate_calls, dig_calls, _c = self._run([])
            self.assertFalse(result["ok"])
            self.assertIn("drain step is malformed",
                          result["reason"])
            self.assertEqual(designate_calls, [])
            self.assertEqual(dig_calls, [])

    def test_unclaimed_job_retries_onto_the_existing_job(self):
        # The first dig fails because no miner claimed the job
        # (a busy pick-holder — live 2026-12-02); the
        # composition retries instead of failing at once, and
        # the retry succeeds.
        result, _d, dig_calls, _c = self._run(
            self.tiles[:2], fail_claim_first=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["evidence"]["water_after"], 2)
        # The stair dig was attempted twice (claim fail + retry);
        # the tunnel boxes once each.
        stair_calls = [c for c in dig_calls
                       if c[1] == "up-down-stair"]
        self.assertEqual(len(stair_calls), 2)

    def test_existing_stair_is_reused_not_redug(self):
        # A previous drain attempt already dug the stair (the
        # outlet-end path tile reads STAIR_UPDOWN): the
        # composition reuses it instead of digging a second
        # stair one tile over.
        result, _d, dig_calls, _c = self._run(
            self.tiles[:2], stair_shape="reuse")
        self.assertTrue(result["ok"], result)
        stair_calls = [c for c in dig_calls
                       if c[1] == "up-down-stair"]
        self.assertEqual(stair_calls, [])

    def test_stair_over_open_space_is_a_down_stair(self):
        # The picked stair tile reads FLOOR at its own level —
        # the space below is already open (a corridor, a
        # cavern, a previous drain's work). An UpDownStair
        # there is purged by the game (jobs 1681/1691, live
        # 2026-12-04); a DownStair carves just the roof and
        # opens into the space (job 1694, claimed in 15 s).
        result, _d, dig_calls, _c = self._run(
            self.tiles[:2], stair_shape="open")
        self.assertTrue(result["ok"], result)
        stair_calls = [c for c in dig_calls
                       if c[1] == "down-stair"]
        self.assertEqual(len(stair_calls), 1)
        self.assertEqual([c for c in dig_calls
                          if c[1] == "up-down-stair"], [])

    def test_open_floor_over_rock_is_no_stair_not_a_cancelled_one(self):
        # Live 2026-12-04 (scratch fort): every outlet-end path
        # tile read FLOOR above and WALL below, so the old search
        # designated an UpDownStair on the open floor — and the
        # game cancelled it (job 2588 at (1,85,50)); a second
        # designation at (40,85,50) drew no job in 60 s. The
        # search now skips those tiles instead of designating a
        # stair the game will remove, and the tunnel is dug
        # without a stair because the flooded room floor is
        # standable (the R2-14 fallback).
        result, _d, dig_calls, _c = self._run(
            self.tiles[:2], stair_shape="no-stair")
        self.assertTrue(result["ok"], result)
        self.assertEqual([c for c in dig_calls
                          if c[1] in ("down-stair",
                                      "up-down-stair")], [])
        self.assertTrue([c for c in dig_calls if c[1] == "dig"])
        self.assertEqual(result["evidence"]["water_before"], 9)
        self.assertEqual(result["evidence"]["water_after"], 2)

    def test_no_stair_two_box_flood_digs_flood_first(self):
        # The single-box fixture pins the no-stair fallback but
        # not the ORDER across boxes: with no stair the tunnel
        # is dug from the flood end outward -- the flood-adjacent
        # box first (each box dug opens the next), the outlet
        # box last. A dry-ground outlet off the flood's row
        # makes the planner emit an L-shaped path, so
        # _drain_boxes splits it into two boxes: the west run
        # along y=20, then the south run down x=5. The plan is
        # the module's own (real detection + plan_response with
        # a dry-ground outlet), never hand-built.
        rects = _fort_area_rects(self.state)
        plan = plan_response(
            self.detection, state=self.state,
            outlets=[[5, 35, 1]], fort_areas=rects,
            map_size=(60, 60, 3))
        drain_step = next(
            s for s in plan["steps"]
            if s.get("task") == "drain the flood")
        self.assertTrue(drain_step["executable"])
        self.daemon._flood_plan = plan
        result, designate_calls, dig_calls, _c = self._run(
            self.tiles[:2], stair_shape="no-stair")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["evidence"]["water_before"], 9)
        self.assertEqual(result["evidence"]["water_after"], 2)
        # No stair: every tile above reads FLOOR over WALL, so
        # no diggable stair site exists.
        self.assertEqual([c for c in dig_calls
                          if c[1] in ("down-stair",
                                      "up-down-stair")], [])
        # Two tunnel boxes, designated and dug flood-first:
        # the flood-adjacent west run before the outlet south
        # run. The reverse order would dig the outlet box with
        # no open neighbour -- it is only reachable once the
        # flood-adjacent box is open.
        flood_box = (5, 20, 1, 19, 20, 1)
        outlet_box = (5, 21, 1, 5, 35, 1)
        self.assertEqual([b for (b, _m) in designate_calls],
                         [flood_box, outlet_box])
        self.assertEqual([b for (b, _m) in dig_calls],
                         [flood_box, outlet_box])
        for _box, mode in designate_calls:
            self.assertEqual(mode, "dig")

    def test_tunnel_dig_accepts_water_stair_does_not(self):
        # The tunnel fills as it is dug, so its dig passes
        # accept_water (a dug tile reading "water" is the drain
        # working, not a breach); the stair is dug in dry rock
        # and keeps the strict check.
        result, _d, dig_calls, _c = self._run(self.tiles[:2])
        self.assertTrue(result["ok"], result)
        tunnel = [kw for (box, mode), kw
                  in zip(dig_calls, self.dig_kwargs)
                  if mode == "dig"]
        stair = [kw for (box, mode), kw
                 in zip(dig_calls, self.dig_kwargs)
                 if mode == "up-down-stair"]
        self.assertTrue(tunnel)
        self.assertTrue(
            all(kw.get("accept_water") is True for kw in tunnel))
        self.assertEqual(len(stair), 1)
        self.assertTrue(
            all(kw.get("accept_water") is not True
                for kw in stair))

    def test_no_stair_and_unreachable_tunnel_fails_loud(self):
        # No diggable stair AND the tunnel is not reachable at
        # its own level: the drain refuses with the reason — it
        # does not designate a stair the game would cancel, and
        # does not dig a tunnel no dwarf can reach.
        with mock.patch(
                "dfagent_harness.digging."
                "_box_has_standable_neighbour",
                return_value=False):
            result, designate_calls, dig_calls, _c = self._run(
                self.tiles[:2], stair_shape="no-stair")
        self.assertFalse(result["ok"])
        self.assertIn("no stair site", result["reason"])
        self.assertEqual(designate_calls, [])
        self.assertEqual(dig_calls, [])

    def test_stair_dug_overhead_is_reused(self):
        # The picked tile reads FLOOR below and STAIR_DOWN
        # above — a previous attempt already dug the stair
        # overhead, and the space below is open, so it already
        # gives access. No second stair one tile over.
        result, _d, dig_calls, _c = self._run(
            self.tiles[:2], stair_shape="above")
        self.assertTrue(result["ok"], result)
        self.assertEqual([c for c in dig_calls
                          if c[1] in ("down-stair",
                                      "up-down-stair")], [])


# -- postcondition: the drain check --------------------------------
class TestDrainPostcondition(unittest.TestCase):
    def _verify(self, after_tiles):
        from dfagent_harness.postcondition import verify
        tiles = _flood_tiles()
        before = _daemon_state(tiles)
        before["flood"] = detect_flood(
            tiles, fort_areas=_fort_area_rects(before), state=before)
        after = _daemon_state(after_tiles)
        return verify("task:drain_flood", {}, before, after)

    def test_waterless_states_are_unverifiable_not_undefined(self):
        # The postcondition collect carries no water section, so
        # the check cannot re-verify — but a check EXISTS (the
        # coverage test requires one), and it says so honestly
        # instead of "no postcondition defined".
        from dfagent_harness.postcondition import verify
        out = verify("task:drain_flood", {}, {}, {})
        self.assertEqual(out.outcome, "unverifiable")
        self.assertNotIn("no postcondition defined", out.reason)
        self.assertIn("re-scan", out.reason)

    def test_water_drop_passes(self):
        out = self._verify(_flood_tiles()[:2])
        self.assertEqual(out.outcome, "pass")
        self.assertIn("9 -> 2", out.reason)

    def test_no_drop_fails_with_the_equalization_reason(self):
        out = self._verify(_flood_tiles())
        self.assertEqual(out.outcome, "fail")

    def test_live_action_name_shares_the_task_check(self):
        # The live loop proposes "drain_flood", not
        # "task:drain_flood" — the planner routes it to the
        # task, so its postcondition is the same water-drop
        # check, not "no postcondition defined".
        from dfagent_harness.postcondition import verify
        tiles = _flood_tiles()
        before = _daemon_state(tiles)
        before["flood"] = detect_flood(
            tiles, fort_areas=_fort_area_rects(before), state=before)
        after = _daemon_state(tiles[:2])
        out = verify("drain_flood", {}, before, after)
        self.assertEqual(out.outcome, "pass")
        self.assertIn("9 -> 2", out.reason)
        out = verify("drain_flood", {}, {}, {})
        self.assertEqual(out.outcome, "unverifiable")
        self.assertNotIn("no postcondition defined", out.reason)
        self.assertIn("re-scan", out.reason)


# -- buildings.lua: gate_flags read-back -----------------------------
class TestBuildingsLuaGateFlags(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent.parent
        self.lua = (root / "src" / "dfagent_harness" / "lua"
                    / "buildings.lua").read_text()

    def test_gate_flags_block_present(self):
        self.assertIn("gate_flags", self.lua)
        for field in ("closed", "closing", "opening", "collapsing",
                      "has_support", "timer"):
            self.assertIn(field, self.lua)

    def test_all_six_gate_buildings_covered(self):
        for name in ("Floodgate", "Hatch", "GrateWall", "GrateFloor",
                     "BarsVertical", "BarsFloor"):
            self.assertIn(f"'{name}'", self.lua)

    def test_door_excluded(self):
        # A Door has no gate_flags — its state lives in
        # door_flags.closed (VG-24), so it must not appear in the
        # gate_flags type list.
        block = self.lua.split("gate_flags")[1]
        self.assertNotIn("'Door'", block.split("local g =")[0])


class TestPauseGuardStandsDownForTasks(unittest.TestCase):
    """R2-14: the pause guard raced the drain's dig bursts — the
    guard re-paused the game in the same second the drain's burst
    unpause verified, killing the tunnel dig with "pause flag did
    not stick" (live 2026-12-04, twice). While a task runs the
    guard stands down: a running task IS the driver."""

    def _daemon(self, tmp):
        daemon = daemon_mod.Daemon(
            config=daemon_mod.DaemonConfig(), state_dir=Path(tmp))
        daemon._loop_paused = True
        daemon.client = mock.Mock()
        return daemon

    def test_guard_repauses_when_no_task_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            with mock.patch.object(daemon_mod, "get_paused",
                                   return_value=False) as gp, \
                    mock.patch.object(daemon_mod, "set_paused") as sp:
                daemon._pause_guard()
            gp.assert_called_once_with(daemon.client)
            sp.assert_called_once_with(daemon.client, True)

    def test_guard_stands_down_while_a_task_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._task_depth = 1
            with mock.patch.object(daemon_mod, "get_paused") as gp, \
                    mock.patch.object(daemon_mod, "set_paused") as sp:
                daemon._pause_guard()
            gp.assert_not_called()
            sp.assert_not_called()

    def test_run_task_sets_and_clears_depth(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            seen = []

            def _fake(*args, **kwargs):
                seen.append(daemon._task_depth)
                return {"ok": True, "action": "task:drain_flood",
                        "reason": "ok", "detail": "ok",
                        "evidence": None, "took_ms": 0}

            with mock.patch.object(daemon, "_run_single_task",
                                   side_effect=_fake):
                out = daemon.run_task("drain_flood", wait=1.0)
            self.assertTrue(out["ok"])
            self.assertEqual(seen, [1])
            self.assertEqual(daemon._task_depth, 0)

    def test_run_task_clears_depth_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            with mock.patch.object(
                    daemon, "_run_single_task",
                    side_effect=RuntimeError("boom")):
                with self.assertRaises(RuntimeError):
                    daemon.run_task("drain_flood", wait=1.0)
            self.assertEqual(daemon._task_depth, 0)


class TestProbeTileShapesLua(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent.parent
        self.lua = (root / "src" / "dfagent_harness" / "lua"
                    / "probe_tile_shapes.lua").read_text()

    def test_tiles_array_uses_dfh_arr(self):
        # The harness JSON encoder serializes a plain Lua table
        # as an OBJECT (string keys "1", "2", ...), not a list —
        # tile_shapes then iterates a dict and returns {} (proven
        # live 2026-12-04: the drain refused for "no stair site"
        # with a 0-tile probe). Arrays must be built with
        # dfh_arr(), like every other helper.
        self.assertIn("dfh_arr()", self.lua)


# -- observe: the connectivity probe ---------------------------------
class FakeConnectivityClient:
    """Serves a canned flood-connectivity payload; records codes."""

    def __init__(self, connected=False, reached=None, visited=12,
                 capped=False):
        self.payload = {
            "ok": True,
            "connectivity": {"connected": connected,
                             "reached": reached,
                             "visited": visited,
                             "capped": capped}}
        self.lua_calls: list[str] = []

    def get_version(self):
        return {"version": "0.47.05-r8"}

    def run_lua_json(self, code, timeout=None):
        self.lua_calls.append(code)
        if "FLOOD_CONNECTIVITY_LUA" not in code:
            raise AssertionError(
                "fake client got a non-connectivity probe")
        return {"ok": True,
                "connectivity": dict(self.payload["connectivity"])}


class TestRunFloodConnectivity(unittest.TestCase):
    def test_valid_probe_returns_verdict(self):
        client = FakeConnectivityClient()
        out = run_flood_connectivity(
            client, [[25, 25, 1]], [dict(WORKSHOP)], [])
        self.assertTrue(out["ok"])
        self.assertIs(out["connected"], False)
        self.assertIsNone(out["reached"])
        self.assertEqual(out["visited"], 12)
        self.assertIs(out["capped"], False)
        self.assertEqual(len(client.lua_calls), 1)
        code = client.lua_calls[0]
        self.assertIn("FLOOD_CONNECTIVITY_LUA", code)
        # The starts + rects + citizens ride as PARAMS.
        self.assertIn("{25, 25, 1}", code)
        self.assertIn("x1 = 20", code)
        self.assertIn("max_visited", code)

    def test_connected_verdict_parses(self):
        client = FakeConnectivityClient(connected=True,
                                        reached="building",
                                        visited=431)
        out = run_flood_connectivity(
            client, [[25, 25, 1]], [dict(WORKSHOP)], [])
        self.assertTrue(out["ok"])
        self.assertIs(out["connected"], True)
        self.assertEqual(out["reached"], "building")

    def test_malformed_inputs_refuse_without_probing(self):
        client = FakeConnectivityClient()
        rect = dict(WORKSHOP)
        good_starts = [[25, 25, 1]]
        for bad in (
                dict(starts=[], rects=[rect], citizens=[]),
                dict(starts=[[25, 25]], rects=[rect], citizens=[]),
                dict(starts=[["x", 25, 1]], rects=[rect],
                     citizens=[]),
                dict(starts=good_starts, rects=[{"x1": 20}],
                     citizens=[]),
                dict(starts=good_starts,
                     rects=[{**rect, "x1": 23}], citizens=[]),
                dict(starts=good_starts, rects=[rect],
                     citizens=[[25, 25]]),
                dict(starts=good_starts, rects=[rect], citizens=[],
                     max_visited=0),
                dict(starts=good_starts, rects=[rect], citizens=[],
                     max_visited="many")):
            out = run_flood_connectivity(client, **bad)
            self.assertFalse(out["ok"], f"{bad!r} must refuse")
            self.assertIn("error", out)
        # Nothing was sent to the game for any of them.
        self.assertEqual(client.lua_calls, [])

    def test_non_object_json_refuses(self):
        class BadClient(FakeConnectivityClient):
            def run_lua_json(self, code, timeout=None):
                self.lua_calls.append(code)
                return "nope"

        out = run_flood_connectivity(BadClient(), [[25, 25, 1]],
                                     [dict(WORKSHOP)], [])
        self.assertFalse(out["ok"])
        self.assertIn("error", out)

    def test_failed_probe_refuses(self):
        class FailingClient(FakeConnectivityClient):
            def run_lua_json(self, code, timeout=None):
                self.lua_calls.append(code)
                return {"ok": False, "error": "boom"}

        out = run_flood_connectivity(FailingClient(), [[25, 25, 1]],
                                     [dict(WORKSHOP)], [])
        self.assertFalse(out["ok"])
        self.assertIn("boom", out["error"])


# -- daemon: the connectivity resolver -------------------------------
class TestDaemonConnectivity(unittest.TestCase):
    """The daemon's resolver: a lived-block-only cluster is
    isolated only when the probe says sealed, a flood when it
    says connected or fails, and the probe runs once per cluster
    per scan — never once per tick."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.daemon = _make_daemon(self.tmp.name)
        self.paused = mock.patch(
            "dfagent_harness.read_safety.paused_read",
            lambda client, fn, **kw: fn())
        self.paused.start()
        # The S2 shape on the 60x60 synthetic map: the pocket
        # sits in lived block 21 (block (1,1,1)) with no building
        # rect and no citizen near it — without the probe its
        # block membership alone would fire P1.
        self.daemon.server = SimpleNamespace(
            spatial_cache=_spatial_cache([21]))

    def tearDown(self):
        self.paused.stop()
        self.tmp.cleanup()

    def _pocket(self):
        return _flood_tiles(x1=25, y1=25, x2=27, y2=27)

    def _detect_with_probe(self, tiles, connected, ticks=10,
                           ok=True):
        """Run _detect_flood with the connectivity probe stubbed
        to one canned verdict; return (state, probe_calls)."""
        self.daemon.planner.ticks = ticks
        self.daemon.client = FakeWaterClient(tiles)
        state = _daemon_state(tiles)
        calls: list[tuple] = []

        def _probe(client, starts, rects, citizens,
                   max_visited=100000, timeout=30.0):
            calls.append((starts, rects, citizens))
            if not ok:
                return {"ok": False, "error": "boom"}
            return {"ok": True, "connected": connected,
                    "reached": "building" if connected else None,
                    "visited": 9 if not connected else 431,
                    "capped": False}

        with mock.patch(
                "dfagent_harness.observe.run_flood_connectivity",
                side_effect=_probe):
            self.daemon._detect_flood(state)
        return state, calls

    def test_sealed_pocket_is_isolated_and_watched_once(self):
        state, calls = self._detect_with_probe(
            self._pocket(), connected=False)
        self.assertFalse(state["flood"]["flood"])
        self.assertEqual(len(state["flood"]["isolated_clusters"]), 1)
        self.assertEqual(self.daemon.bus.publish.call_count, 0)
        self.assertNotIn("flood_plan", state)
        watch = [c for c in
                 self.daemon.journal.log_event.call_args_list
                 if c[0][0] == "flood_watch"]
        self.assertEqual(len(watch), 1)
        # The probe ran once, with the pocket tiles as starts,
        # the precise building rects as targets, no citizens.
        self.assertEqual(len(calls), 1)
        starts, rects, citizens = calls[0]
        self.assertEqual(len(starts), 9)
        self.assertIn([25, 25, 1], starts)
        self.assertEqual(rects, [{"x1": 20, "y1": 20, "x2": 22,
                                  "y2": 22, "z": 1}])
        self.assertEqual(citizens, [])

    def test_connected_pocket_is_a_flood(self):
        state, calls = self._detect_with_probe(
            self._pocket(), connected=True)
        self.assertTrue(state["flood"]["flood"])
        self.assertEqual(state["flood"]["severity"], "danger")
        self.assertEqual(self.daemon.bus.publish.call_count, 1)
        self.assertIn("flood_plan", state)
        self.assertEqual(len(calls), 1)

    def test_failed_probe_fail_safes_to_flood(self):
        state, calls = self._detect_with_probe(
            self._pocket(), connected=False, ok=False)
        self.assertTrue(state["flood"]["flood"])
        self.assertEqual(self.daemon.bus.publish.call_count, 1)
        failed = [c for c in
                  self.daemon.journal.log_event.call_args_list
                  if c[0][0] == "flood_scan_failed"]
        self.assertTrue(failed)
        self.assertEqual(len(calls), 1)

    def test_probe_verdict_cached_across_ticks(self):
        self._detect_with_probe(self._pocket(), connected=False,
                                ticks=10)
        _state, calls = self._detect_with_probe(
            self._pocket(), connected=False, ticks=11)
        # The second tick re-runs detection on the same cached
        # scan: no second probe call.
        self.assertEqual(len(calls), 0)


if __name__ == "__main__":
    unittest.main()
