"""Offline tests for the farming action (set_farm_crop).

The action's job is to verify a planting BEFORE it writes anything:
the plot's light, the crop's depth/season/biome, and the seeds on
hand. Those checks are pure decision logic over the Lua helpers'
outputs, so they are tested here by stubbing _run_helper /
_read_section / _helper_or_fail with canned replies shaped like
the live probes (verified 2026-11-27 on the scratch fort). The Lua
helpers themselves are exercised by tests/test_farming_live.py.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import actions  # noqa: E402


def _plot(plot_id=1, x1=90, y1=90, x2=92, y2=92, z=50, stage=3,
          ptype="FarmPlot"):
    return {"id": plot_id, "type": ptype, "z": z, "x1": x1, "y1": y1,
            "x2": x2, "y2": y2, "center": [91, 91, z],
            "construction_stage": stage, "jobs": 0}


def _crop(name="MUSHROOM_HELMET_PLUMP", index=172, dmin=1, dmax=3,
          seasons=("SPRING", "SUMMER", "AUTUMN", "WINTER"),
          biomes=("BIOME_SUBTERRANEAN_WATER",), cur=0, growdur=300):
    return {"ok": True, "crop": name, "index": index,
            "depth_min": dmin, "depth_max": dmax, "growdur": growdur,
            "seasons": list(seasons), "biome_flags": list(biomes),
            "cur_season": cur, "cur_season_name": "spring"}


def _site(light="dark", soil=9, stone=0, biomes=("MOUNTAIN",)):
    return {"ok": True, "probe": "site", "free": True, "reachable": True,
            "problems": [],
            "farm": {"soil_tiles": soil, "stone_tiles": stone,
                     "other_tiles": 0, "light_tiles": 0,
                     "total_tiles": 9, "light": light,
                     "biomes": list(biomes)}}


def _seeds(units=5, wagon=5):
    return {"ok": True,
            "by_plant": {"MUSHROOM_HELMET_PLUMP": {
                "units": units, "in_wagon_units": wagon, "stacks": 1}},
            "total_stacks": 6}


class TestSetFarmCrop(unittest.TestCase):
    def _run(self, plot=None, crop=None, site=None, seeds=None,
             plant="MUSHROOM_HELMET_PLUMP", year_tick=0, season=None):
        """Run set_farm_crop with stubbed helpers; returns the result
        or the _Fail raised. ``year_tick`` is the live clock the
        days-left check reads (0 = spring day 1, 84 days left);
        ``season`` is the explicit season override, if any."""
        plot = plot if plot is not None else _plot()
        crop = crop if crop is not None else _crop()
        site = site if site is not None else _site()
        seeds = seeds if seeds is not None else _seeds()
        calls = {}

        def fake_run_helper(client, name, params, timeout=30.0):
            calls[name] = params
            if name == "probe_crop.lua":
                return crop
            if name == "probe_site.lua":
                return site
            if name == "probe_seeds.lua":
                return seeds
            raise AssertionError(f"unexpected helper {name}")

        def fake_read_section(client, section, timeout=30.0):
            if section == "buildings":
                return {"list": [plot]}
            if section == "status":
                # Live shape (verified 2026-12-04): _read_section
                # returns the section FLAT — year_tick at top level,
                # not nested under "status". The old fixture nested
                # it, which masked a bug where the days-left check
                # read None and refused every crop live.
                return {"year": 125, "year_tick": year_tick,
                        "date": "125-04-01"}
            raise AssertionError(f"unexpected section {section}")

        def fake_helper_or_fail(client, name, params, timeout=30.0):
            calls["act"] = params
            assert name == "act_farm_crop.lua"
            return {"ok": True, "plant_id": [-1, 172, -1, -1]}

        with mock.patch.object(actions, "_run_helper",
                               side_effect=fake_run_helper), \
            mock.patch.object(actions, "_read_section",
                              side_effect=fake_read_section), \
            mock.patch.object(actions, "_helper_or_fail",
                              side_effect=fake_helper_or_fail):
            try:
                return actions.set_farm_crop(
                    mock.Mock(), 1, plant, season=season), calls
            except actions._Fail as exc:
                return exc, calls

    # Days-left check (FARMING_PLAN.md section 2.1): a 42-day crop
    # with fewer than 42 days left in the season is refused, with
    # the days named. Summer starts at year_tick 100800; day N of
    # summer (0-indexed N-1) is 100800 + (N-1) * 1200.

    def _cave_wheat(self, cur=1):
        # Live facts (2026-12-04 scratch probe): index 174,
        # growdur 500 (42 days), summer/autumn only.
        return _crop(name="GRASS_WHEAT_CAVE", index=174, growdur=500,
                     seasons=("SUMMER", "AUTUMN"), cur=cur)

    def test_forty_two_day_crop_allowed_with_42_days_left(self):
        # Summer day 43: 42 days left, cave wheat needs 42.
        res, _ = self._run(
            crop=self._cave_wheat(),
            seeds={"ok": True,
                   "by_plant": {"GRASS_WHEAT_CAVE": {
                       "units": 9, "in_wagon_units": 0, "stacks": 1}},
                   "total_stacks": 1},
            plant="GRASS_WHEAT_CAVE",
            year_tick=100800 + 42 * 1200)
        self.assertTrue(res.ok, res.reason)

    def test_forty_two_day_crop_refused_with_41_days_left(self):
        # Summer day 44: 41 days left — the refusal names them.
        exc, calls = self._run(
            crop=self._cave_wheat(),
            seeds={"ok": True,
                   "by_plant": {"GRASS_WHEAT_CAVE": {
                       "units": 9, "in_wagon_units": 0, "stacks": 1}},
                   "total_stacks": 1},
            plant="GRASS_WHEAT_CAVE",
            year_tick=100800 + 43 * 1200)
        self.assertIsInstance(exc, actions._Fail)
        self.assertEqual(exc.kind, "precondition")
        self.assertIn("needs 42 days", exc.reason)
        self.assertIn("only 41 days are left in summer", exc.reason)
        # Nothing was written: the act helper never ran.
        self.assertNotIn("act", calls)

    def test_twenty_five_day_crop_refused_on_last_days(self):
        # Plump helmets need 25 days; summer day 61 leaves 24.
        exc, _ = self._run(
            crop=_crop(cur=1),
            year_tick=100800 + 60 * 1200)
        self.assertIsInstance(exc, actions._Fail)
        self.assertIn("needs 25 days", exc.reason)
        self.assertIn("only 24 days are left in summer", exc.reason)

    def test_twenty_five_day_crop_allowed_with_25_days_left(self):
        res, _ = self._run(
            crop=_crop(cur=1),
            year_tick=100800 + 59 * 1200)
        self.assertTrue(res.ok, res.reason)

    def test_future_season_has_the_whole_season_ahead(self):
        # Autumn crop set in late summer: 84 days ahead of it,
        # so cave wheat is allowed even with 41 days left in
        # summer.
        res, _ = self._run(
            crop=self._cave_wheat(),
            seeds={"ok": True,
                   "by_plant": {"GRASS_WHEAT_CAVE": {
                       "units": 9, "in_wagon_units": 0, "stacks": 1}},
                   "total_stacks": 1},
            plant="GRASS_WHEAT_CAVE",
            year_tick=100800 + 43 * 1200, season=2)
        self.assertTrue(res.ok, res.reason)

    def test_unreadable_clock_refuses_without_guessing(self):
        # The days-left check cannot run, so nothing is planted.
        # Flat live shape for the status section (see _run above).
        def fake_read_section(client, section, timeout=30.0):
            if section == "buildings":
                return {"list": [_plot()]}
            if section == "status":
                return {"year_tick": "soon"}
            raise AssertionError(section)

        with mock.patch.object(actions, "_run_helper",
                               side_effect=lambda c, n, p, timeout=30.0:  # noqa: E501
                               _crop() if n == "probe_crop.lua"
                               else _site() if n == "probe_site.lua"
                               else _seeds()), \
            mock.patch.object(actions, "_read_section",
                              side_effect=fake_read_section):
            with self.assertRaises(actions._Fail) as ctx:
                actions.set_farm_crop(mock.Mock(), 1,
                                      "MUSHROOM_HELMET_PLUMP")
        self.assertEqual(ctx.exception.kind, "transport")
        self.assertIn("cannot read the game clock",
                      ctx.exception.reason)

    def test_missing_growdur_refuses_without_guessing(self):
        crop = _crop()
        del crop["growdur"]
        exc, _ = self._run(crop=crop)
        self.assertIsInstance(exc, actions._Fail)
        self.assertEqual(exc.kind, "transport")
        self.assertIn("no readable growdur", exc.reason)

    def test_happy_path_partial_seeds(self):
        res, calls = self._run()
        self.assertTrue(res.ok, res.reason)
        self.assertEqual(res.detail["plant_index"], 172)
        self.assertEqual(res.detail["season"], 0)
        self.assertEqual(res.detail["tiles_plantable"], 5)
        self.assertIn("5 of 9 tiles", res.reason)
        self.assertIn("wagon", res.reason)
        self.assertEqual(calls["act"]["plant_index"], 172)
        self.assertEqual(calls["act"]["season"], 0)
        # The site probe carries the farm flag.
        self.assertTrue(calls["probe_site.lua"]["farm"])

    def test_full_seeds_plants_every_tile(self):
        res, _ = self._run(seeds=_seeds(units=9, wagon=0))
        self.assertTrue(res.ok, res.reason)
        self.assertEqual(res.detail["tiles_plantable"], 9)
        self.assertNotIn("stay empty", res.reason)

    def test_mixed_light_refused(self):
        exc, _ = self._run(site=_site(light="mixed"))
        self.assertIsInstance(exc, actions._Fail)
        self.assertEqual(exc.kind, "precondition")
        self.assertIn("mixed", exc.reason)

    def test_underground_crop_on_sunlit_plot_refused(self):
        exc, _ = self._run(site=_site(light="all"))
        self.assertIsInstance(exc, actions._Fail)
        self.assertIn("underground", exc.reason)
        self.assertIn("sunlit", exc.reason)

    def test_surface_crop_on_dark_plot_refused(self):
        exc, _ = self._run(
            crop=_crop(name="REED_ROPE", index=185, dmin=0, dmax=0,
                       biomes=("BIOME_SWAMP_TEMPERATE_SALTWATER",)),
            site=_site(light="dark"),
            plant="REED_ROPE")
        self.assertIsInstance(exc, actions._Fail)
        self.assertIn("above ground", exc.reason)

    def test_wrong_season_refused(self):
        exc, _ = self._run(
            crop=_crop(name="GRASS_WHEAT_CAVE", index=173,
                       seasons=("SUMMER", "AUTUMN")))
        self.assertIsInstance(exc, actions._Fail)
        self.assertIn("does not grow in spring", exc.reason)

    def test_biome_mismatch_refused(self):
        # Rope reed on a MOUNTAIN-biome plot: the crop's flags do
        # not include BIOME_MOUNTAIN.
        exc, _ = self._run(
            crop=_crop(name="REED_ROPE", index=185, dmin=0, dmax=0,
                       biomes=("BIOME_SWAMP_TEMPERATE_SALTWATER",)),
            site=_site(light="all", biomes=("MOUNTAIN",)),
            plant="REED_ROPE")
        self.assertIsInstance(exc, actions._Fail)
        self.assertIn("does not grow in any of this plot's "
                      "biomes", exc.reason)

    def test_mixed_biome_plot_accepted(self):
        # Live shape (Zokunthob plot #5): swamp + glacier tiles.
        # No crop grows in GLACIER; DF plants per tile, so a crop
        # growing in ANY tile biome is accepted (RYE planted and
        # grew on all 9 tiles, glacier included, 2026-12-13).
        res, _ = self._run(
            crop=_crop(name="RYE", index=9, dmin=0, dmax=0,
                       biomes=("BIOME_SWAMP_TEMPERATE_SALTWATER",)),
            site=_site(light="all",
                       biomes=("SWAMP_TEMPERATE_SALTWATER",
                               "GLACIER")),
            seeds={"ok": True,
                   "by_plant": {"RYE": {
                       "units": 29, "in_wagon_units": 0,
                       "stacks": 29}},
                   "total_stacks": 29},
            plant="RYE")
        self.assertTrue(res.ok, res.reason)

    def test_biome_match_accepted(self):
        res, _ = self._run(
            crop=_crop(name="REED_ROPE", index=185, dmin=0, dmax=0,
                       biomes=("BIOME_SWAMP_TEMPERATE_SALTWATER",)),
            site=_site(light="all", biomes=("SWAMP_TEMPERATE_SALTWATER",)),
            seeds={"ok": True,
                   "by_plant": {"REED_ROPE": {
                       "units": 9, "in_wagon_units": 0, "stacks": 1}},
                   "total_stacks": 1},
            plant="REED_ROPE")
        self.assertTrue(res.ok, res.reason)

    def test_no_seeds_refused(self):
        exc, _ = self._run(seeds={"ok": True, "by_plant": {},
                                  "total_stacks": 0})
        self.assertIsInstance(exc, actions._Fail)
        self.assertIn("no MUSHROOM_HELMET_PLUMP seeds", exc.reason)

    def test_unknown_crop_refused(self):
        exc, _ = self._run(crop={"ok": False, "crop": "NOPE",
                                 "error": "no plant raw NOPE"})
        self.assertIsInstance(exc, actions._Fail)
        self.assertIn("unknown crop", exc.reason)

    def test_plot_not_built_refused(self):
        exc, _ = self._run(plot=_plot(stage=2))
        self.assertIsInstance(exc, actions._Fail)
        self.assertIn("still under construction", exc.reason)

    def test_not_a_farm_plot_refused(self):
        exc, _ = self._run(plot=_plot(ptype="Workshop"))
        self.assertIsInstance(exc, actions._Fail)
        self.assertIn("not a farm plot", exc.reason)

    def test_explicit_season_used(self):
        res, calls = self._run()
        self.assertTrue(res.ok)
        # Default season is the current season (spring = 0).
        self.assertEqual(calls["act"]["season"], 0)

    def test_poor_soil_noted_not_refused(self):
        res, _ = self._run()
        self.assertTrue(res.ok, res.reason)
        self.assertTrue(res.detail["poor_soil"])
        self.assertIn("poor soil", res.reason)


class TestFarmersWorkshopCatalog(unittest.TestCase):
    # r2-21: the farmer's workshop is the industrial-crop gate
    # (pig tail, sweet pod, quarry bush) — the season plan only
    # plants those crops when this workshop exists, so the build
    # route must know the kind. Subtype "Farmers" is the
    # df.workshop_type name; stone or wood like the still.
    def test_farmers_kind_exists(self):
        from dfagent_harness.actions import WORKSHOP_CATALOG
        spec = WORKSHOP_CATALOG["farmers"]
        self.assertEqual(spec["subtype"], "Farmers")
        self.assertEqual(spec["width"], 3)
        self.assertEqual(spec["height"], 3)
        self.assertIn("BOULDER", spec["materials"])
        self.assertIn("WOOD", spec["materials"])


class TestProbeCropIndex(unittest.TestCase):
    # Source-level regression guard for the probe_crop off-by-one
    # (2026-11-27): probe_crop.lua once computed `index = i - 1`
    # on the ipairs index, on the (wrong) assumption that ipairs
    # over a DFHack vector is 1-based. It is 0-based — verified
    # live: ipairs gives 172 for MUSHROOM_HELMET_PLUMP, the same
    # as raws[172]; raws[171] is WALNUT. The -1 wrote WALNUT (a
    # tree, never farm-plantable) into every plot set through
    # set_farm_crop, which is why autumn/winter produced 0
    # PlantSeeds jobs and summer fetched the wrong seeds. The Lua
    # helper itself is exercised by test_farming_live.py; this
    # pins the line so the mistake cannot silently return.
    def test_index_is_the_ipairs_index(self):
        src = (Path(__file__).resolve().parent.parent / "src"
               / "dfagent_harness" / "lua" / "probe_crop.lua").read_text()
        # Match the indented code line (the comment above it
        # mentions the old form in backticks, so a bare
        # substring match would trip on the comment itself).
        self.assertIn("\n      index = i\n", src)
        self.assertNotIn("\n      index = i - 1", src)


if __name__ == "__main__":
    unittest.main()
