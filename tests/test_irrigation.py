"""R2-21 irrigation remainder: bucket-brigade muddying.

Fixture values are live-grounded (scratch copy of Zokunthob
1051-02-19, 2026-12-14): stone room z53, channelled holes
z54, pond zone #16, water_source zone #15 over the west pool
(66,86,53), 3 buckets, FillPond jobs 1677+, mud spatter
amounts 25/50/75/125, deepest water 2/7, pond-on-floor
cancels FillPond "Inappropriate building", no water_source
= FillPond unclaimed 4500 ticks. Live proof:
proof/r2-21-irrigation/.
"""
import json
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "src"))

from dfagent_harness import actions, catalog, outcome  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    _safety_net_decisions, _site_needs_irrigation)

FIXTURE = (Path(__file__).resolve().parent
           / "fixtures" / "observe-athelunol.json")


def _tile(x, y, **over):
    base = {"x": x, "y": y, "shape": "FLOOR",
            "material": "STONE", "light": False, "flow": 0,
            "liquid": False, "building": False, "mud": 0,
            "above_shape": "EMPTY", "above_flow": 0}
    base.update(over)
    return base


def _probe(tiles=None, **over):
    if tiles is None:
        tiles = [_tile(x, y) for y in (94, 95, 96)
                 for x in (87, 88, 89)]
    base = {"ok": True, "probe": "irrigation", "tick": 89150,
            "tiles": tiles, "ring_wet": [],
            "ring_max_flow": 0, "edge_standable": 12,
            "buckets": 3,
            "water_sources": [{"id": 15, "wet_tiles": 6,
                               "magma_tiles": 0,
                               "pos": [66, 86, 53]}],
            "pond_zones": [], "fillpond_jobs": []}
    base.update(over)
    return base


class _Fake:
    """Scripted helper layer: probes pop from a queue (last
    repeats), pond create/remove recorded."""

    def __init__(self, probes):
        self.probes = list(probes)
        self.created = []
        self.removed = []
        self.next_zone = 16

    def run_helper(self, client, name, params, timeout=30.0):
        assert name == "probe_irrigation.lua", name
        if len(self.probes) > 1:
            return self.probes.pop(0)
        return self.probes[0]

    def helper_or_fail(self, client, name, params,
                       timeout=30.0):
        assert name in ("act_irrigation.lua", "act_zone.lua")
        if params.get("op") == "create_pond":
            zid = self.next_zone
            self.next_zone += 1
            self.created.append((zid, params))
            return {"ok": True, "building_id": zid,
                    "pos": [params["x"], params["y"],
                            params["z"]]}
        if params.get("op") == "remove_zone":
            self.removed.append(params["building_id"])
            return {"ok": True,
                    "building_id": params["building_id"],
                    "already_gone": False}
        # act_zone.lua
        zid = self.next_zone
        self.next_zone += 1
        self.created.append((zid, params))
        return {"ok": True, "building_id": zid,
                "zone_type": params["zone_type"],
                "is_pond": params.get("is_pond") is True,
                "is_room": True,
                "activity_zone_registered": True,
                "pos": [params["x"], params["y"], params["z"]],
                "width": params["width"],
                "height": params["height"]}

    def wait(self, client, predicate, timeout, burst=1.0,
             tick_budget=None):
        # One predicate poll: the scripted probe sequence
        # carries the outcome (mud / flood / neither).
        return predicate()

    def patch(self):
        return mock.patch.multiple(
            actions, _run_helper=self.run_helper,
            _helper_or_fail=self.helper_or_fail,
            _wait_for_paused=self.wait,
            _read_section=lambda c, s, timeout=30.0:
                {"count": 14, "list": [
                    {"id": 16, "zone_registered": True},
                    {"id": 17, "zone_registered": True},
                    {"id": 18, "zone_registered": True}]})


def _muddy_probe(mud_tiles, flow=1):
    tiles = []
    for y in (94, 95, 96):
        for x in (87, 88, 89):
            tiles.append(_tile(
                x, y, mud=25 if (x, y) in mud_tiles else 0,
                flow=flow if (x, y) in mud_tiles else 0))
    return _probe(tiles, fillpond_jobs=[1677])


class TestIrrigate:
    def test_success_one_tile_at_a_time_zones_removed(self):
        dry = _probe()
        # Each tile's wait sees its own mud; the final read
        # sees all nine. Script: first, then per-tile waits
        # in order, then final.
        probes = [dry]
        mud = set()
        for y in (94, 95, 96):
            for x in (87, 88, 89):
                mud.add((x, y))
                probes.append(_muddy_probe(set(mud)))
        probes.append(_muddy_probe(mud, flow=0))
        fake = _Fake(probes)
        with fake.patch():
            res = actions.irrigate(object(), 87, 94, 53)
        assert res.ok, res.reason
        assert res.detail["mud_tiles"] == 9
        assert res.detail["stone_tiles"] == 9
        assert res.detail["pours"] == 1  # job 1677 deduped
        assert len(fake.created) == 9
        assert fake.removed == [c[0] for c in fake.created]
        # Pond zones sit one level above each target tile.
        assert [(c[1]["x"], c[1]["y"], c[1]["z"])
                for c in fake.created[:2]] == [(87, 94, 54),
                                               (88, 94, 54)]

    def test_already_muddy_idempotent_no_zone(self):
        mud = {(x, y) for y in (94, 95, 96)
               for x in (87, 88, 89)}
        fake = _Fake([_muddy_probe(mud, flow=0)])
        with fake.patch():
            res = actions.irrigate(object(), 87, 94, 53)
        assert res.ok and "already muddy" in res.reason
        assert fake.created == [] and fake.removed == []

    def test_mixed_soil_skipped(self):
        tiles = [_tile(x, y,
                       material="SOIL" if y == 96 else "STONE",
                       mud=50 if y != 96 else 0)
                 for y in (94, 95, 96) for x in (87, 88, 89)]
        fake = _Fake([_probe(tiles)])
        with fake.patch():
            res = actions.irrigate(object(), 87, 94, 53)
        assert res.ok, res.reason
        assert res.detail["soil_tiles"] == 3
        assert fake.created == []

    @pytest.mark.parametrize("probe,needle", [
        (_probe([_tile(x, y, material="SOIL")
                 for y in (94, 95, 96) for x in (87, 88, 89)]),
         "every tile is soil"),
        (_probe([_tile(x, y, above_shape="FLOOR")
                 for y in (94, 95, 96) for x in (87, 88, 89)]),
         "channel the tile above"),
        (_probe(buckets=0), "no free bucket"),
        (_probe(water_sources=[]), "water_source"),
        (_probe(water_sources=[{"id": 15, "wet_tiles": 0,
                                "magma_tiles": 2,
                                "pos": [66, 86, 53]}]),
         "water_source"),
        (_probe(edge_standable=0), "pour edge"),
        (_probe([_tile(x, y, flow=2)
                 for y in (94, 95, 96) for x in (87, 88, 89)]),
         "already stands 2/7"),
        (_probe([_tile(x, y, flow=3, liquid=True)
                 for y in (94, 95, 96) for x in (87, 88, 89)]),
         "magma"),
        (_probe([_tile(x, y, shape="WALL")
                 for y in (94, 95, 96) for x in (87, 88, 89)]),
         "not a floor"),
        (_probe([_tile(x, y, building=True)
                 for y in (94, 95, 96) for x in (87, 88, 89)]),
         "has a building"),
    ])
    def test_refusals_write_nothing(self, probe, needle):
        fake = _Fake([probe])
        with fake.patch(), pytest.raises(actions._Fail) as ei:
            actions.irrigate(object(), 87, 94, 53)
        assert needle in str(ei.value)
        assert fake.created == []

    @pytest.mark.parametrize("kwargs", [
        {"x": True}, {"width": 0}, {"width": 11},
        {"height": "3"}, {"wait": 5}, {"wait": "900"},
        {"wait": True},
    ])
    def test_bad_params(self, kwargs):
        call = {"x": 87, "y": 94, "z": 53}
        call.update(kwargs)
        with pytest.raises(actions._Fail):
            actions.irrigate(object(), **call)

    def test_flood_abort_removes_zone(self):
        tiles = [_tile(x, y, flow=3 if (x, y) == (87, 94)
                       else 0)
                 for y in (94, 95, 96) for x in (87, 88, 89)]
        fake = _Fake([_probe(), _probe(tiles)])
        with fake.patch():
            res = actions.irrigate(object(), 87, 94, 53)
        assert not res.ok
        assert "flood safeguard" in res.reason
        assert "(87,94,53) at 3/7" in res.reason
        assert fake.removed == [16]

    def test_ring_flood_abort(self):
        fake = _Fake([_probe(),
                      _probe(ring_max_flow=3,
                             ring_wet=[{"x": 86, "y": 95,
                                        "flow": 3,
                                        "liquid": False}])])
        with fake.patch():
            res = actions.irrigate(object(), 87, 94, 53)
        assert not res.ok and "ring" in res.reason
        assert fake.removed == [16]

    def test_timeout_removes_zone_honest_progress(self):
        fake = _Fake([_probe(), _probe()])
        with fake.patch():
            res = actions.irrigate(object(), 87, 94, 53,
                                   wait=60)
        assert not res.ok and res.error_kind == "timeout"
        assert "0/9 stone tiles muddy" in res.reason
        assert fake.removed == [16]

    @pytest.mark.parametrize("probe", [
        {"ok": False, "error": "boom"},
        {"ok": True, "tiles": []},
        {"ok": True, "tiles": [{"x": 87}] * 9},
        _probe([_tile(x, y, flow=9)
                for y in (94, 95, 96) for x in (87, 88, 89)]),
        _probe([_tile(x, y, mud="25")
                for y in (94, 95, 96) for x in (87, 88, 89)]),
        _probe([_tile(x, y, liquid=1)
                for y in (94, 95, 96) for x in (87, 88, 89)]),
        "not-a-dict",
    ])
    def test_malformed_probe_refused(self, probe):
        fake = _Fake([probe])
        with fake.patch(), pytest.raises(actions._Fail):
            actions.irrigate(object(), 87, 94, 53)
        assert fake.created == []


class TestZoneSiteRules:
    def test_water_source_over_water(self):
        tiles = [_tile(66, 86, shape="RAMP", flow=7),
                 _tile(67, 86, shape="WALL"),
                 _tile(66, 87, shape="RAMP", flow=7),
                 _tile(67, 87, shape="RAMP", flow=7),
                 _tile(66, 88, shape="RAMP", flow=6),
                 _tile(67, 88, shape="RAMP", flow=7)]
        fake = _Fake([_probe(tiles)])
        with fake.patch():
            res = actions.create_zone(
                object(), "water_source", (66, 86, 53),
                width=2, height=3)
        assert res.ok, res.reason
        assert res.detail["zone_type"] == "water_source"

    def test_water_source_dry_and_magma_refused(self):
        for tiles, needle in (
                ([_tile(66, 86)], "holds no water"),
                ([_tile(66, 86, flow=7, liquid=True)],
                 "magma")):
            fake = _Fake([_probe(tiles)])
            with fake.patch(), \
                    pytest.raises(actions._Fail) as ei:
                actions.create_zone(
                    object(), "water_source", (66, 86, 53),
                    width=1, height=1)
            assert needle in str(ei.value)
            assert fake.created == []

    def test_pond_over_open_space(self):
        fake = _Fake([_probe([_tile(87, 94, shape="EMPTY",
                                    material="AIR")])])
        with fake.patch():
            res = actions.create_zone(
                object(), "pit_pond", (87, 94, 54),
                width=1, height=1, is_pond=True)
        assert res.ok and res.detail["is_pond"] is True
        assert "pond zone" in res.reason

    def test_pond_on_floor_refused(self):
        fake = _Fake([_probe([_tile(87, 94)])])
        with fake.patch(), pytest.raises(actions._Fail) as ei:
            actions.create_zone(
                object(), "pit_pond", (87, 94, 53),
                width=1, height=1, is_pond=True)
        assert "Inappropriate building" in str(ei.value)
        assert fake.created == []

    def test_is_pond_wrong_kind_and_type(self):
        with pytest.raises(actions._Fail):
            actions.create_zone(object(), "meeting_area",
                                (1, 1, 1), is_pond=True)
        with pytest.raises(actions._Fail):
            actions.create_zone(object(), "pit_pond",
                                (1, 1, 1), is_pond="yes")


class TestPlannerAndCatalog:
    def test_site_needs_irrigation(self):
        dry = {"underground_farm_farm":
               {"soil_tiles": 0, "stone_tiles": 9,
                "mud_tiles": 6, "total_tiles": 9}}
        muddy = {"underground_farm_farm":
                 {"soil_tiles": 0, "stone_tiles": 9,
                  "mud_tiles": 9, "total_tiles": 9}}
        soil = {"underground_farm_farm":
                {"soil_tiles": 9, "stone_tiles": 0,
                 "mud_tiles": 0, "total_tiles": 9}}
        assert _site_needs_irrigation(dry) is True
        assert _site_needs_irrigation(muddy) is False
        assert _site_needs_irrigation(soil) is False
        assert _site_needs_irrigation({}) is False
        assert _site_needs_irrigation(None) is False
        assert _site_needs_irrigation(
            {"underground_farm_farm": {"stone_tiles": True}}
        ) is False

    def _net(self, farm):
        state = json.loads(FIXTURE.read_text())
        state["stocks"]["wood_units"] = 20
        state["buildings"]["list"].append({
            "id": 5, "type": "FarmPlot", "x1": 88, "y1": 85,
            "x2": 90, "y2": 87, "z": 175,
            "center": [89, 86, 175], "construction_stage": 3,
            "crop_index": -1, "crop": None, "jobs": 0,
            "contained_items": 0})
        for e in state["buildings"]["summary"]:
            if e["type"] == "FarmPlot":
                e["count"] += 1
        sites = {
            "workshop_sites": [(97, 96, 175)],
            "bed_sites": [(92, 90, 175)],
            "farm_site": (90, 95, 175), "surface_z": 175,
            "food_stockpile_box": (93, 87, 176, 97, 91, 176),
            "wood_stockpile_box": (93, 92, 176, 97, 96, 176),
            "underground_farm_site": (87, 94, 53),
            "underground_farm_farm": farm,
        }
        plan = {5: {"plant": None, "why": "biome",
                    "biome_biomes": ("BIOME_GLACIER",)}}
        net = _safety_net_decisions(state, None, sites, [],
                                    farm_plan=plan)
        return [d for d in net
                if d.goal_key == "expansion:farm-underground"]

    def test_stone_site_irrigates_before_build(self):
        got = self._net({"soil_tiles": 0, "stone_tiles": 9,
                         "mud_tiles": 0, "total_tiles": 9})
        assert len(got) == 1
        assert got[0].action == "irrigate"
        assert got[0].kwargs == {"x": 87, "y": 94, "z": 53,
                                 "width": 3, "height": 3}

    def test_muddy_site_builds(self):
        got = self._net({"soil_tiles": 0, "stone_tiles": 9,
                         "mud_tiles": 9, "total_tiles": 9})
        assert len(got) == 1
        assert got[0].action == "build_farm_plot"

    def test_catalog_and_outcome(self):
        entry = catalog.describe("irrigate")
        assert entry is not None
        assert entry["example"]["x"] == 87
        assert outcome.classify("irrigate", {}, None) == \
            ("food", "farm")
        assert outcome.records_expectation(
            "irrigate", {}, None) is False
