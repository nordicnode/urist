"""Cold-cache placement derivation tests (offline, fake client).

M1 run #11 tick 1 (2026-11-27): the daemon had restarted minutes
before the run, the areas cache was empty, and get_placement /
_derive_sites returned empty instead of warming the areas — the
snapshot's placement section was empty and the model burned an idle
tick asking for coordinates. Both methods must now warm the areas on
demand (via server.get_areas) when the cache is cold, instead of
returning empty. These tests pin that behaviour with a fake server
whose spatial cache starts cold.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_placement import _FakeClient  # noqa: E402

from dfagent_harness.daemon import Daemon  # noqa: E402


class _PausedStub:
    """RFR SingleBool stand-in: the fake game is always paused."""
    Value = True


class _FakeClientPausable(_FakeClient):
    """_FakeClient plus the RFR ``call`` path (GetPauseState) that
    paused_read needs before any collect."""

    def call(self, name, msg, response_type=None):
        return _PausedStub(), ""


def _areas_dict():
    return {
        "areas": [{
            "id": "area_0001", "name": "Surface", "kind": "surface",
            "blocks": 586,
            "bbox": {"x0": 0, "y0": 0, "z0": 175,
                     "x1": 191, "y1": 191, "z1": 175},
        }],
        "surface_z": 175,
        "graph": {},
    }


def _state():
    return {
        "buildings": {"list": [
            {"id": 7, "type": "Workshop", "subtype": "Carpenters",
             "pos": [93, 105, 175]}]},
        "units": {"citizens": [
            {"id": 1, "pos": [94, 106, 175]},
            {"id": 2, "pos": [95, 107, 175]}]},
    }


class _FakeServer:
    """server.get_areas warms the spatial cache on first call."""

    def __init__(self, areas):
        self.spatial_cache = {"areas": None}
        self._areas = areas
        self.warm_calls = 0

    def get_areas(self, refresh=False):
        self.warm_calls += 1
        self.spatial_cache["areas"] = self._areas
        return self._areas


def _daemon(server, client):
    d = Daemon.__new__(Daemon)
    d.server = server
    d.client = client
    d._placement_cache = None
    d._placement_cache_at = 0.0
    return d


class TestDeriveSitesColdCache(unittest.TestCase):
    def test_derive_sites_warms_areas_on_demand(self):
        server = _FakeServer(_areas_dict())
        d = _daemon(server, _FakeClientPausable())
        out = d._derive_sites(_state())
        self.assertEqual(server.warm_calls, 1,
                         "cold cache must trigger one areas warm")
        self.assertIsNotNone(out, "warmed derivation must return sites")
        self.assertTrue(out["workshop_sites"],
                        "workshop sites must be derived, not empty")
        self.assertIsNotNone(d._placement_cache)
        self.assertTrue(d._placement_cache["workshop"],
                        "placement cache must be warmed too")

    def test_derive_sites_no_server_returns_none_not_a_guess(self):
        d = _daemon(None, _FakeClientPausable())
        self.assertIsNone(d._derive_sites(_state()))


class TestUndergroundFarmSite(unittest.TestCase):
    """LP-3: _derive_sites offers a verified underground farm_plot
    rect (the plump-helmet staple site) while no underground plot
    exists, and skips that search once one does. The surface
    farm_site is likewise the first VERIFIED farm_plot site, never
    derive_sites' fixed offset (which lands on WALL on a hilly
    map)."""

    def _find(self, calls):
        def _fake(client, kind, w, h, centre, surface_z, from_pos,
                  limit=5, **kw):
            calls.append((kind, kw.get("z_levels")))
            if kind == "farm_plot" and kw.get("z_levels") == (174,):
                return {"sites": [{"pos": [96, 97, 174],
                                   "kind": kind}],
                        "blocked": []}
            if kind == "farm_plot":
                return {"sites": [{"pos": [90, 95, 175],
                                   "kind": kind}],
                        "blocked": []}
            return {"sites": [{"pos": [97, 96, 175], "kind": kind}],
                    "blocked": []}
        return _fake

    def test_underground_site_found(self):
        server = _FakeServer(_areas_dict())
        d = _daemon(server, _FakeClientPausable())
        calls = []
        with mock.patch("dfagent_harness.placement.find_sites",
                        side_effect=self._find(calls)):
            out = d._derive_sites(_state())
        self.assertIsNotNone(out)
        self.assertEqual(out["underground_farm_site"], (96, 97, 174))
        self.assertEqual(out["farm_site"], (90, 95, 175))
        self.assertIn(("farm_plot", (174,)), calls)

    def test_no_underground_search_once_underground_plot_exists(self):
        server = _FakeServer(_areas_dict())
        d = _daemon(server, _FakeClientPausable())
        state = _state()
        state["buildings"]["list"].append(
            {"id": 21, "type": "FarmPlot", "z": 174,
             "pos": [96, 97, 174]})
        calls = []
        with mock.patch("dfagent_harness.placement.find_sites",
                        side_effect=self._find(calls)):
            out = d._derive_sites(state)
        self.assertIsNotNone(out)
        self.assertIsNone(out["underground_farm_site"])
        self.assertNotIn(("farm_plot", (174,)), calls)
        # The surface search still runs (the fort still wants
        # surface plots up to its target).
        self.assertEqual(out["farm_site"], (90, 95, 175))


class TestBedSites(unittest.TestCase):
    """LP bed loop follow-up (2026-11-29): _derive_sites offers
    verified 1x1 furniture sites (subtype "bed") for the bed rule
    — the blind grid from bed_origin proposed a WALL tile live.
    The planner proposes only these; the derivation is the
    verified source."""

    def _find(self, calls):
        def _fake(client, kind, w, h, centre, surface_z, from_pos,
                  limit=5, **kw):
            calls.append((kind, w, h, kw.get("subtype")))
            if kind == "furniture":
                return {"sites": [{"pos": [97, 99, 175], "kind": kind},
                                  {"pos": [96, 100, 175], "kind": kind}],
                        "blocked": []}
            return {"sites": [{"pos": [97, 96, 175], "kind": kind}],
                    "blocked": []}
        return _fake

    def test_bed_sites_from_furniture_search(self):
        server = _FakeServer(_areas_dict())
        d = _daemon(server, _FakeClientPausable())
        calls = []
        with mock.patch("dfagent_harness.placement.find_sites",
                        side_effect=self._find(calls)):
            out = d._derive_sites(_state())
        self.assertIsNotNone(out)
        self.assertEqual(out["bed_sites"],
                         [(97, 99, 175), (96, 100, 175)])
        self.assertIn(("furniture", 1, 1, "bed"), calls)
        self.assertIsNotNone(d._placement_cache)
        self.assertEqual(
            [tuple(s["pos"])
             for s in d._placement_cache["furniture"]],
            [(97, 99, 175), (96, 100, 175)])

    def test_bed_sites_empty_when_search_fails(self):
        # A failed search is "no build", never a guessed site.
        server = _FakeServer(_areas_dict())
        d = _daemon(server, _FakeClientPausable())

        def _fake(client, kind, w, h, centre, surface_z, from_pos,
                  limit=5, **kw):
            if kind == "furniture":
                raise RuntimeError("probe exploded")
            return {"sites": [{"pos": [97, 96, 175], "kind": kind}],
                    "blocked": []}
        with mock.patch("dfagent_harness.placement.find_sites",
                        side_effect=_fake):
            out = d._derive_sites(_state())
        self.assertIsNotNone(out)
        self.assertEqual(out["bed_sites"], [])
        self.assertEqual(d._placement_cache["furniture"], [])


class TestGetPlacementColdCache(unittest.TestCase):
    def test_get_placement_warms_areas_on_demand(self):
        server = _FakeServer(_areas_dict())
        d = _daemon(server, _FakeClientPausable())
        out = d.get_placement("workshop", 3, 3)
        self.assertEqual(server.warm_calls, 1,
                         "cold cache must trigger one areas warm")
        self.assertTrue(out["sites"], "warmed search must find sites")
        self.assertNotEqual(out.get("cached"), True,
                            "a warmed result is fresh, not cached")
        for site in out["sites"]:
            self.assertTrue(site["reachable"])

    def test_get_placement_no_server_returns_empty_with_reason(self):
        d = _daemon(None, _FakeClientPausable())
        out = d.get_placement("workshop", 3, 3)
        self.assertEqual(out["sites"], [])
        self.assertIn("reason", out)


if __name__ == "__main__":
    unittest.main()


class TestGetPlacementSubtypeCache(unittest.TestCase):
    def test_refuse_result_never_serves_generic_query(self):
        # The cache is keyed by (kind, subtype): a refuse-scored
        # result must never serve a generic stockpile query, and a
        # generic result must never serve a refuse query.
        server = _FakeServer(_areas_dict())
        d = _daemon(server, _FakeClientPausable())
        refuse = d.get_placement("stockpile", 5, 5, subtype="refuse")
        # The fake probe reports no cover, so the refuse gate
        # refuses every site (it cannot prove open sky) — the
        # refuse result is empty sites + blocked reasons.
        self.assertEqual(refuse["sites"], [])
        self.assertTrue(refuse["blocked"])
        self.assertIn("stockpile:refuse", d._placement_cache,
                      "a refuse search must cache under its own key")
        generic = d.get_placement("stockpile", 5, 5)
        # The generic query must NOT return the cached refuse
        # result (empty sites) — it derives fresh and finds sites.
        self.assertTrue(generic["sites"],
                        "a generic query must not be served the "
                        "refuse result")
        self.assertNotEqual(generic.get("cached"), True,
                            "the generic result must be fresh, not "
                            "the cached refuse result")
        self.assertIn("stockpile", d._placement_cache)
        self.assertIn("stockpile:refuse", d._placement_cache)

    def test_generic_result_never_serves_refuse_query(self):
        server = _FakeServer(_areas_dict())
        d = _daemon(server, _FakeClientPausable())
        generic = d.get_placement("stockpile", 5, 5)
        self.assertTrue(generic["sites"])
        refuse = d.get_placement("stockpile", 5, 5, subtype="refuse")
        # The refuse query must derive fresh (the generic cached
        # sites are not refuse-scored) — it finds no sites because
        # the fake probe reports no cover.
        self.assertEqual(refuse["sites"], [])
        self.assertNotEqual(refuse.get("cached"), True)


class _JournalStub:
    """Journal stand-in recording log_event calls."""

    def __init__(self):
        self.events = []

    def log_event(self, kind, detail, tick=None):
        self.events.append((kind, detail))


class TestDeriveSitesSliceSharing(unittest.TestCase):
    """Region5 stall (2026-12-04): the five searches in one
    derivation share slice renders — the same z-level rect was
    rendered once per kind."""

    def test_one_derivation_renders_each_rect_once(self):
        server = _FakeServer(_areas_dict())
        client = _FakeClientPausable()
        d = _daemon(server, client)
        out = d._derive_sites(_state())
        self.assertIsNotNone(out)
        slice_calls = [c for c in client.lua_calls
                       if "slice.lua" in c]
        # One render of the surface-z rect (workshop, stockpile,
        # bed, surface farm share it) + one of the z-1 rect
        # (underground farm) — not one per kind.
        self.assertEqual(len(slice_calls), 2,
                         f"expected 2 slice renders, got "
                         f"{len(slice_calls)}")
        self.assertTrue(out["workshop_sites"],
                        "sharing must not lose workshop sites")
        self.assertTrue(out["bed_sites"],
                        "sharing must not lose bed sites")
        self.assertNotIn("derive_partial", out)


class TestDeriveSitesDeadline(unittest.TestCase):
    """Region5 stall (2026-12-04): the derivation is bounded —
    a budget already spent returns partial verified sites (here
    none) with derive_partial set and one journal row, instead
    of burning sequential RPC timeouts."""

    def test_expired_budget_returns_partial_not_a_dead_tick(self):
        import dfagent_harness.daemon as daemon_mod

        server = _FakeServer(_areas_dict())
        d = _daemon(server, _FakeClientPausable())
        d.journal = _JournalStub()
        with mock.patch.object(daemon_mod, "_DERIVE_SITES_BUDGET_S",
                               -1.0):
            out = d._derive_sites(_state())
        self.assertIsNotNone(out)
        self.assertTrue(out.get("derive_partial"),
                        "an expired budget must mark the result partial")
        self.assertEqual(out["workshop_sites"], [])
        self.assertEqual(out["bed_sites"], [])
        kinds = [k for k, _ in d.journal.events]
        self.assertIn("derive_sites_deadline", kinds)
        detail = next(detail for k, detail in d.journal.events
                      if k == "derive_sites_deadline")
        self.assertIn("workshop", detail)
