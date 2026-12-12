"""Offline tests for depot_probe.py.

Pure logic over canned probe_depot.lua output: no game, no daemon,
no RPC. The canned output mirrors the Lua probe's JSON shape (see
probe_depot.lua); the state shapes mirror test_trading.py's
(_state / _site). The Lua file itself is not executed here — it runs
only against a live fort (coordinator step, docs/integrations/INTEGRATION.md).
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfhack_rpc import DFHackError
from dfagent_harness.depot_probe import (
    DepotProbeError,
    assemble_candidates,
    plan_depot_from_probe,
    probe_depot_sites,
    rank_depot_candidates,
    rects_from_placement_sites,
    trade_stockpile_pos,
)
from dfagent_harness.trading import depot_site_ok


def _state(**over):
    state = {
        "stocks": {
            "stone_units": 50, "wood_units": 80,
            "food_units": 100, "food_stacks": 40,
            "cloth_units": 50, "metal_bar_units": 10,
            "drink_units": 50, "seeds_units": 20,
            "barrels": 10, "bins": 10,
        },
        "status": {"population": {"citizens": 9}},
        "buildings": [],
    }
    state.update(over)
    return state


def _probe_site(**over):
    """One canned probe_depot.lua site: legal by default."""
    site = {
        "pos": [40, 40, 100], "free": True, "problems": [],
        "inside": True, "outside_tiles": 0, "edge_distance": 20,
        "parking_free": True, "parking_side": "north",
        "near_stockpile": True, "stockpile_distance": 8,
        "blocks_corridor": False, "corridor_distance": 5.0,
        "wagon_accessible": True, "wagon_path_length": 42,
        "wagon_capped": False,
    }
    site.update(over)
    return site


def _probe(*sites, **over):
    out = {"ok": True, "probe": "depot",
           "map": {"x_count": 192, "y_count": 192, "z_count": 150},
           "sites": list(sites), "count": len(sites)}
    out.update(over)
    return out


class FakeClient:
    """Pretends to be DFHackClient: returns a canned probe result."""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def run_lua_json(self, code, timeout=None):
        self.calls.append(code)
        if self.error is not None:
            raise self.error
        assert "-- probe_depot.lua" in code
        return self.result


# -- assembly ---------------------------------------------------------------

def test_assemble_all_gates_present_is_legal():
    cands = assemble_candidates(_probe(_probe_site()))
    assert len(cands) == 1
    cand = cands[0]
    assert cand["pos"] == [40, 40, 100]
    for gate in ("free", "inside", "wagon_accessible", "parking_free",
                 "edge_distance", "near_stockpile", "blocks_corridor"):
        assert gate in cand
    assert cand["parking_side"] == "north"
    assert cand["wagon_path_length"] == 42
    assert cand["stockpile_distance"] == 8
    assert cand["corridor_distance"] == 5.0
    verdict = depot_site_ok(cand)
    assert verdict["ok"] is True
    assert verdict["refusals"] == []


def test_assemble_missing_gate_is_unknown_and_refused():
    # A gate key absent from the probe output is unknown, never
    # assumed: the candidate carries None and depot_site_ok refuses
    # naming the gate.
    site = _probe_site()
    del site["wagon_accessible"]
    cand = assemble_candidates(_probe(site))[0]
    assert cand["wagon_accessible"] is None
    verdict = depot_site_ok(cand)
    assert verdict["ok"] is False
    assert any("wagon_accessible unknown" in r
               for r in verdict["refusals"])


def test_assemble_missing_edge_distance_is_unknown_and_refused():
    site = _probe_site()
    del site["edge_distance"]
    cand = assemble_candidates(_probe(site))[0]
    assert cand["edge_distance"] is None
    verdict = depot_site_ok(cand)
    assert verdict["ok"] is False
    assert any("edge_distance unknown" in r
               for r in verdict["refusals"])


def test_assemble_wagon_absent_is_a_refusal_not_unknown():
    site = _probe_site(wagon_accessible=False, wagon_path_length=None)
    cand = assemble_candidates(_probe(site))[0]
    assert cand["wagon_accessible"] is False
    assert cand["wagon_path_length"] is None
    verdict = depot_site_ok(cand)
    assert verdict["ok"] is False
    assert any("no wagon path" in r for r in verdict["refusals"])


def test_assemble_wagon_capped_is_unknown_not_absent():
    # The BFS hit its step cap: the probe could not establish the
    # gate, so it is unknown (refused) — not "no path".
    site = _probe_site(wagon_accessible=None, wagon_path_length=None,
                       wagon_capped=True)
    cand = assemble_candidates(_probe(site))[0]
    assert cand["wagon_accessible"] is None
    assert cand["wagon_capped"] is True
    verdict = depot_site_ok(cand)
    assert verdict["ok"] is False
    assert any("wagon_accessible unknown" in r
               for r in verdict["refusals"])


def test_assemble_keeps_every_refusal_visible():
    site = _probe_site(free=False, inside=False,
                       problems=["tile 40,40 is WALL"])
    cand = assemble_candidates(_probe(site))[0]
    assert cand["problems"] == ["tile 40,40 is WALL"]
    verdict = depot_site_ok(cand)
    assert verdict["ok"] is False
    # `inside` is not a gate (a depot may stand outdoors), so the only
    # refusal left here is the blocked 5x5 rect.
    assert len(verdict["refusals"]) == 1
    assert "not clear" in verdict["refusals"][0]


# -- ranking -----------------------------------------------------------------

def _candidate(**over):
    cand = {"pos": [40, 40, 100], "free": True, "inside": True,
            "wagon_accessible": True, "parking_free": True,
            "edge_distance": 20, "near_stockpile": True,
            "blocks_corridor": False}
    cand.update(over)
    return cand


def test_rank_legal_first_then_closest_edge():
    far = _candidate(pos=[60, 60, 100], edge_distance=40)
    near = _candidate(pos=[40, 40, 100], edge_distance=12)
    illegal = _candidate(pos=[30, 30, 100], free=False,
                         edge_distance=11)
    ranked = rank_depot_candidates([far, illegal, near])
    assert [c["pos"] for c in ranked] == [
        [40, 40, 100], [60, 60, 100], [30, 30, 100]]


def test_rank_illegal_fewest_refusals_first():
    one_refusal = _candidate(pos=[30, 30, 100], free=False)
    three_refusals = _candidate(pos=[35, 35, 100], free=False,
                                inside=False, parking_free=False)
    ranked = rank_depot_candidates([three_refusals, one_refusal])
    assert ranked[0]["pos"] == [30, 30, 100]
    assert ranked[1]["pos"] == [35, 35, 100]


def test_rank_ties_break_by_stockpile_distance_then_pos():
    nearer_stock = _candidate(pos=[50, 50, 100], edge_distance=20,
                              stockpile_distance=5)
    farther_stock = _candidate(pos=[40, 40, 100], edge_distance=20,
                               stockpile_distance=30)
    ranked = rank_depot_candidates([farther_stock, nearer_stock])
    assert ranked[0]["pos"] == [50, 50, 100]


def test_rank_malformed_candidate_raises():
    with pytest.raises(TypeError):
        rank_depot_candidates([{"pos": "not a pos"}])


# -- probe run + plan_depot ---------------------------------------------------

def test_plan_depot_from_probe_buildable():
    client = FakeClient(result=_probe(
        _probe_site(pos=[60, 60, 100], edge_distance=40),
        _probe_site(pos=[40, 40, 100], edge_distance=12)))
    out = plan_depot_from_probe(
        client, _state(), [[60, 60, 100], [40, 40, 100]],
        stockpile_pos=[44, 44, 100],
        corridor=[[10, 100, 100], [90, 100, 100]])
    assert out["sites_checked"] == 2
    assert out["legal"] == 2
    plan = out["plan"]
    assert plan["buildable"] is True
    # First legal site wins: the nearer edge (12, not 40).
    assert plan["site"]["pos"] == [40, 40, 100]
    assert plan["material"]["stock"] == "stone_units"
    # The ranked candidates are the ones plan_depot saw.
    assert out["candidates"][0]["pos"] == [40, 40, 100]
    # The probe got the rects, stockpile and corridor.
    assert "{40, 40, 100}" in client.calls[0]
    assert "stockpile = {44, 44, 100}" in client.calls[0]
    assert "corridor = {{10, 100, 100}, {90, 100, 100}}" \
        in client.calls[0]


def test_plan_depot_from_probe_no_legal_site():
    client = FakeClient(result=_probe(
        _probe_site(wagon_accessible=False, wagon_path_length=None)))
    out = plan_depot_from_probe(client, _state(), [[40, 40, 100]])
    assert out["legal"] == 0
    assert out["plan"]["buildable"] is False
    assert out["plan"]["site"] is None
    assert any("no legal depot site" in r
               for r in out["plan"]["refusals"])


def test_probe_sites_returns_ranked_candidates_and_map():
    client = FakeClient(result=_probe(
        _probe_site(pos=[60, 60, 100], edge_distance=40),
        _probe_site(pos=[40, 40, 100], edge_distance=12)))
    out = probe_depot_sites(client, [[60, 60, 100], [40, 40, 100]])
    assert out["sites_checked"] == 2
    assert out["legal"] == 2
    assert out["map"] == {"x_count": 192, "y_count": 192,
                          "z_count": 150}
    assert out["candidates"][0]["pos"] == [40, 40, 100]


def test_probe_sites_probe_failure_raises():
    client = FakeClient(result={"ok": False, "probe": "depot",
                               "error": "boom"})
    with pytest.raises(DepotProbeError, match="boom"):
        probe_depot_sites(client, [[40, 40, 100]])


def test_probe_sites_transport_error_propagates():
    client = FakeClient(error=DFHackError("simulated transport"))
    with pytest.raises(DFHackError):
        probe_depot_sites(client, [[40, 40, 100]])


def test_probe_sites_validates_inputs():
    client = FakeClient(result=_probe(_probe_site()))
    with pytest.raises(ValueError, match="no depot rects"):
        probe_depot_sites(client, [])
    with pytest.raises(TypeError):
        probe_depot_sites(client, [[40, 40]])
    with pytest.raises(ValueError):
        probe_depot_sites(client, [[-1, 40, 100]])
    with pytest.raises(TypeError):
        probe_depot_sites(client, [[40, 40, 100]],
                          stockpile_pos=[44, 44])
    with pytest.raises(TypeError):
        probe_depot_sites(client, [[40, 40, 100]],
                          corridor=[[10, 10, 100]])
    with pytest.raises(ValueError):
        probe_depot_sites(client, [[40, 40, 100]], max_steps=0)
    assert client.calls == []


# -- rects from placement ------------------------------------------------------

def test_rects_from_placement_sites():
    rects = rects_from_placement_sites([
        {"pos": [40, 40, 100], "kind": "depot",
         "width": 5, "height": 5},
        {"pos": [60, 60, 100], "kind": "depot",
         "width": 5, "height": 5},
    ])
    assert rects == [[40, 40, 100], [60, 60, 100]]


def test_rects_from_placement_sites_rejects_wrong_size():
    with pytest.raises(ValueError, match="width must be 5"):
        rects_from_placement_sites([
            {"pos": [40, 40, 100], "width": 3, "height": 3}])
    with pytest.raises(ValueError, match="height must be 5"):
        rects_from_placement_sites([
            {"pos": [40, 40, 100], "width": 5, "height": 3}])


def test_rects_from_placement_sites_rejects_malformed():
    with pytest.raises(TypeError):
        rects_from_placement_sites([{"pos": [40, 40]}])
    with pytest.raises(TypeError):
        rects_from_placement_sites(["not a site"])


# -- malformed probe output (AGENTS.md malformed-input rule) ------------------

@pytest.mark.parametrize("bad,match", [
    # Non-dict envelope.
    (["not", "a", "dict"], "must be a dict"),
    ("a string", "must be a dict"),
    (None, "must be a dict"),
    # Probe reported failure.
    ({"ok": False, "probe": "depot", "error": "lua blew up"},
     "lua blew up"),
    ({"ok": True, "probe": "site", "sites": []},
     "different probe"),
    # Sites list malformed.
    ({"ok": True, "probe": "depot"}, "must be a list"),
    ({"ok": True, "probe": "depot", "sites": "nope"},
     "must be a list"),
    ({"ok": True, "probe": "depot", "sites": ["not a dict"]},
     "must be a dict"),
    # Site pos malformed.
    ({"ok": True, "probe": "depot", "sites": [{"free": True}]},
     "must be 3 ints"),
    ({"ok": True, "probe": "depot",
      "sites": [{"pos": [40, 40]}]}, "must be 3 ints"),
    ({"ok": True, "probe": "depot",
      "sites": [{"pos": [40, True, 100]}]}, "must be 3 ints"),
    ({"ok": True, "probe": "depot",
      "sites": [{"pos": [40, 40.5, 100]}]}, "must be 3 ints"),
    ({"ok": True, "probe": "depot",
      "sites": [{"pos": [-1, 40, 100]}]}, "non-negative"),
    # Gate wrong types (absence is unknown; wrong type is corrupt).
    ({"ok": True, "probe": "depot", "sites": [
        _probe_site(free="yes")]}, "must be a bool or null"),
    ({"ok": True, "probe": "depot", "sites": [
        _probe_site(wagon_accessible=1)]}, "must be a bool or null"),
    ({"ok": True, "probe": "depot", "sites": [
        _probe_site(edge_distance="20")]}, "must be an int"),
    ({"ok": True, "probe": "depot", "sites": [
        _probe_site(edge_distance=True)]}, "must be an int"),
    ({"ok": True, "probe": "depot", "sites": [
        _probe_site(parking_side="up")]}, "parking_side"),
    ({"ok": True, "probe": "depot", "sites": [
        _probe_site(wagon_path_length=-1)]}, "must be >= 0"),
    ({"ok": True, "probe": "depot", "sites": [
        _probe_site(stockpile_distance="near")]},
     "must be an int"),
    ({"ok": True, "probe": "depot", "sites": [
        _probe_site(corridor_distance="far")]}, "must be a number"),
    ({"ok": True, "probe": "depot", "sites": [
        _probe_site(problems=["ok", 7])]}, "must be a str"),
    ({"ok": True, "probe": "depot", "sites": [
        _probe_site(problems="not a list")]}, "must be a list"),
])
def test_assemble_malformed_probe_output(bad, match):
    with pytest.raises((DepotProbeError, TypeError, ValueError),
                       match=match):
        assemble_candidates(bad)

class TestTradeStockpilePos:
    """trade_stockpile_pos: which stockpile anchors the depot's
    near-stockpile gate — the trade stockpile, or None."""

    def _sp(self, cats, pos):
        return {"categories": list(cats), "pos": list(pos), "size": 25}

    def test_finished_goods_preferred(self):
        stockpiles = [
            self._sp(["food"], [90, 90, 175]),
            self._sp(["finished_goods"], [100, 100, 175]),
            self._sp(["wood"], [95, 95, 175]),
        ]
        assert trade_stockpile_pos(stockpiles) == [100, 100, 175]

    def test_finished_goods_beats_furniture(self):
        stockpiles = [
            self._sp(["furniture"], [90, 90, 175]),
            self._sp(["finished_goods"], [100, 100, 175]),
        ]
        assert trade_stockpile_pos(stockpiles) == [100, 100, 175]

    def test_furniture_when_no_finished_goods(self):
        stockpiles = [
            self._sp(["food"], [90, 90, 175]),
            self._sp(["furniture"], [100, 100, 175]),
        ]
        assert trade_stockpile_pos(stockpiles) == [100, 100, 175]

    def test_single_stockpile_named(self):
        stockpiles = [self._sp(["food"], [90, 90, 175])]
        assert trade_stockpile_pos(stockpiles) == [90, 90, 175]

    def test_several_without_trade_categories_is_none(self):
        # Several stockpiles, none holding trade goods: naming one
        # would be a guess, so the plan is refused instead.
        stockpiles = [
            self._sp(["food"], [90, 90, 175]),
            self._sp(["wood"], [95, 95, 175]),
            self._sp(["stone"], [100, 100, 175]),
        ]
        assert trade_stockpile_pos(stockpiles) is None

    def test_empty_and_non_list_are_none(self):
        assert trade_stockpile_pos([]) is None
        assert trade_stockpile_pos(None) is None
        assert trade_stockpile_pos("food") is None

    def test_malformed_entries_skipped(self):
        stockpiles = [
            {"categories": ["finished_goods"]},  # no pos
            {"categories": ["finished_goods"],
             "pos": [100, 100]},  # short pos
            {"categories": ["finished_goods"],
             "pos": [100, 100, True]},  # bool z
            "not a dict",
            self._sp(["food"], [90, 90, 175]),
        ]
        # Only the food stockpile is usable, and it is the only
        # one — so it is named.
        assert trade_stockpile_pos(stockpiles) == [90, 90, 175]

    def test_malformed_entries_do_not_mask_a_trade_stockpile(self):
        stockpiles = [
            {"categories": ["finished_goods"]},
            self._sp(["finished_goods"], [100, 100, 175]),
        ]
        assert trade_stockpile_pos(stockpiles) == [100, 100, 175]


# -- radius pass-through (depot-plan radius refusal) ---------------------


def test_plan_depot_from_probe_passes_the_radius_through():
    client = FakeClient(result=_probe(
        _probe_site(pos=[40, 40, 100], edge_distance=12)))
    out = plan_depot_from_probe(
        client, _state(), [[40, 40, 100]],
        stockpile_pos=[44, 44, 100],
        corridor=[[10, 100, 100], [90, 100, 100]],
        radius=20, radius_honored=False,
        radius_clipped={"west": 15})
    plan = out["plan"]
    assert plan["buildable"] is False
    assert plan["radius"] == 20
    assert plan["radius_honored"] is False
    assert any("cannot be honoured" in r for r in plan["refusals"])


def test_plan_depot_from_probe_honoured_radius_stays_buildable():
    client = FakeClient(result=_probe(
        _probe_site(pos=[40, 40, 100], edge_distance=12)))
    out = plan_depot_from_probe(
        client, _state(), [[40, 40, 100]],
        stockpile_pos=[44, 44, 100],
        corridor=[[10, 100, 100], [90, 100, 100]],
        radius=20, radius_honored=True, radius_clipped={})
    plan = out["plan"]
    assert plan["buildable"] is True
    assert plan["radius_used"] == 20
