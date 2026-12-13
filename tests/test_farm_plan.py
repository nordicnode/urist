"""Offline tests for the farming season plan (farm_plan.py).

The plan is pure decision logic over fresh collects: crop per plot
per season under FARMING_PLAN.md section 4.1's rules (staple
first, industrial second when the workshop exists, variety third,
dye last; never without seeds or days left to ripen). Crop facts
(seasons, growdur, depth, biome flags) are shaped like the live
probe_crop.lua replies (verified 2026-12-04 on the scratch fort:
plump helmet 172 / growdur 300 / all seasons; cave wheat 174 /
growdur 500 / summer+autumn; rope reed 186 / growdur 300).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import farm_plan  # noqa: E402


def _fact(seasons=("SPRING", "SUMMER", "AUTUMN", "WINTER"),
          growdur=300, depth_min=1, biomes=()):
    return {"ok": True, "seasons": list(seasons), "growdur": growdur,
            "depth_min": depth_min, "depth_max": 3,
            "biome_flags": list(biomes), "cur_season": 1}


#: Live facts for every candidate (seasons/growdur/depth from the
#: 2026-12-04 scratch probe; surface biome flags broad so the
#: ranking tests pin the ranking, not the biome gate — the biome
#: gate has its own test below, which narrows one crop's flags).
_UNDER = {
    "MUSHROOM_HELMET_PLUMP": _fact(growdur=300),
    "GRASS_TAIL_PIG": _fact(seasons=("SUMMER", "AUTUMN"),
                            growdur=300),
    "GRASS_WHEAT_CAVE": _fact(seasons=("SUMMER", "AUTUMN"),
                              growdur=500),
    "POD_SWEET": _fact(seasons=("SPRING", "SUMMER"), growdur=500),
    "BUSH_QUARRY": _fact(seasons=("SPRING", "SUMMER", "AUTUMN"),
                         growdur=500),
    "MUSHROOM_CUP_DIMPLE": _fact(growdur=500),
}
_BROAD = ("BIOME_SWAMP_TEMPERATE_SALTWATER",
          "BIOME_FOREST_TEMPERATE_DECIDUOUS",
          "BIOME_GRASSLAND_TEMPERATE")
_SURF = {
    "REED_ROPE": _fact(growdur=300, depth_min=0, biomes=_BROAD),
    "GRASS_LONGLAND": _fact(growdur=300, depth_min=0, biomes=_BROAD),
    "BILBERRY": _fact(growdur=300, depth_min=0, biomes=_BROAD),
    "RASPBERRY": _fact(growdur=300, depth_min=0, biomes=_BROAD),
    "TURNIP": _fact(growdur=300, depth_min=0, biomes=_BROAD),
    "FINGER_MILLET": _fact(growdur=300, depth_min=0, biomes=_BROAD),
    "KANIWA": _fact(growdur=300, depth_min=0, biomes=_BROAD),
}
_ALL = dict(_UNDER, **_SURF)


def _seeds(**units):
    return {raw: {"units": n, "in_wagon_units": 0, "stacks": 1}
            for raw, n in units.items()}


class TestDaysLeft(unittest.TestCase):
    def test_season_boundaries(self):
        # year_tick 0 = spring day 1; 100800 = summer day 1
        # (84 days * 1200 ticks); 403199 = last tick of winter.
        self.assertEqual(farm_plan.season_of_year_tick(0), 0)
        self.assertEqual(farm_plan.season_of_year_tick(100799), 0)
        self.assertEqual(farm_plan.season_of_year_tick(100800), 1)
        self.assertEqual(farm_plan.season_of_year_tick(403199), 3)

    def test_days_left_in_season(self):
        self.assertEqual(farm_plan.days_left_in_season(0), 84)
        # Summer day 1: the whole season ahead.
        self.assertEqual(farm_plan.days_left_in_season(100800), 84)
        # Summer day 43 (0-indexed day 42): 42 days left — a
        # 42-day crop planted today ripens on the last day.
        self.assertEqual(
            farm_plan.days_left_in_season(100800 + 42 * 1200), 42)
        # Last day of the season: 1 day left.
        self.assertEqual(
            farm_plan.days_left_in_season(100800 + 83 * 1200), 1)

    def test_days_left_for_season(self):
        # Current season: whatever is left of it.
        self.assertEqual(
            farm_plan.days_left_for_season(100800 + 42 * 1200, 1),
            42)
        # Any other season: the whole 84 days are ahead of it.
        self.assertEqual(
            farm_plan.days_left_for_season(100800 + 42 * 1200, 2),
            84)
        self.assertEqual(
            farm_plan.days_left_for_season(100800 + 42 * 1200, 0),
            84)

    def test_days_to_grow(self):
        self.assertEqual(farm_plan.days_to_grow(300), 25)
        self.assertEqual(farm_plan.days_to_grow(500), 42)
        self.assertEqual(farm_plan.days_to_grow(0), 0)

    def test_malformed_clock_fails_closed(self):
        # Bools are not ints; out-of-range ticks are not a season;
        # a bad season is not a season. None everywhere, never a
        # guessed number (a guessed 84 would plant a crop that
        # cannot ripen).
        for bad in (None, "100800", True, -1, 403200, 999999):
            self.assertIsNone(farm_plan.season_of_year_tick(bad),
                              bad)
            self.assertIsNone(farm_plan.days_left_in_season(bad),
                              bad)
            self.assertIsNone(
                farm_plan.days_left_for_season(bad, 1), bad)
        for bad_season in (None, "1", True, -1, 4):
            self.assertIsNone(
                farm_plan.days_left_for_season(100800, bad_season),
                bad_season)

    def test_malformed_growdur_fails_closed(self):
        for bad in (None, "500", True, -1, 12.5):
            self.assertIsNone(farm_plan.days_to_grow(bad), bad)


class TestSeasonPlan(unittest.TestCase):
    def _plan(self, plots, seeds, season=1, days_left=84,
              workshops=frozenset(), biomes=None):
        return farm_plan.compute_season_plan(
            plots, _ALL, seeds, season, days_left, workshops,
            plot_biomes=biomes)

    def test_first_dark_plot_is_the_staple(self):
        plan = self._plan(
            [{"id": 1, "light": "dark"}],
            _seeds(MUSHROOM_HELMET_PLUMP=5, GRASS_TAIL_PIG=5,
                   GRASS_WHEAT_CAVE=5))
        self.assertEqual(plan[1]["plant"], "MUSHROOM_HELMET_PLUMP")
        self.assertIn("staple", plan[1]["why"])

    def test_second_dark_plot_is_industrial_when_workshop_exists(
            self):
        plan = self._plan(
            [{"id": 1, "light": "dark"}, {"id": 2, "light": "dark"}],
            _seeds(MUSHROOM_HELMET_PLUMP=5, GRASS_TAIL_PIG=5,
                   GRASS_WHEAT_CAVE=5),
            workshops=frozenset({"Farmers"}))
        self.assertEqual(plan[1]["plant"], "MUSHROOM_HELMET_PLUMP")
        self.assertEqual(plan[2]["plant"], "GRASS_TAIL_PIG")
        self.assertIn("industrial", plan[2]["why"])

    def test_industrial_crop_needs_its_workshop(self):
        # No workshops at all: the second dark plot has nothing
        # plantable (pig tail needs Farmers, cave wheat needs a
        # mill) and goes fallow with the reason named — the plan
        # never plants an industrial crop the fort cannot process.
        plan = self._plan(
            [{"id": 1, "light": "dark"}, {"id": 2, "light": "dark"}],
            _seeds(MUSHROOM_HELMET_PLUMP=5, GRASS_TAIL_PIG=5,
                   GRASS_WHEAT_CAVE=5))
        self.assertEqual(plan[1]["plant"], "MUSHROOM_HELMET_PLUMP")
        self.assertIsNone(plan[2]["plant"])
        self.assertIn("no crop", plan[2]["why"])

    def test_quern_unlocks_cave_wheat(self):
        plan = self._plan(
            [{"id": 1, "light": "dark"}, {"id": 2, "light": "dark"}],
            _seeds(MUSHROOM_HELMET_PLUMP=5, GRASS_WHEAT_CAVE=5),
            workshops=frozenset({"Quern"}))
        self.assertEqual(plan[2]["plant"], "GRASS_WHEAT_CAVE")

    def test_dye_is_last_but_not_never(self):
        # Only a loom and a dyer: the second plot grows dimple
        # cups (dye tier), because it is the only crop left.
        plan = self._plan(
            [{"id": 1, "light": "dark"}, {"id": 2, "light": "dark"}],
            _seeds(MUSHROOM_HELMET_PLUMP=5,
                   MUSHROOM_CUP_DIMPLE=5),
            workshops=frozenset({"Loom", "Dyer"}))
        self.assertEqual(plan[2]["plant"], "MUSHROOM_CUP_DIMPLE")
        self.assertIn("dye", plan[2]["why"])

    def test_dye_needs_both_loom_and_dyer(self):
        plan = self._plan(
            [{"id": 1, "light": "dark"}, {"id": 2, "light": "dark"}],
            _seeds(MUSHROOM_HELMET_PLUMP=5,
                   MUSHROOM_CUP_DIMPLE=5),
            workshops=frozenset({"Loom"}))
        self.assertIsNone(plan[2]["plant"])

    def test_forty_two_day_crop_refused_late_in_season(self):
        # 30 days left in summer: cave wheat (42 days) cannot
        # ripen, pig tail (25 days) still can.
        plan = self._plan(
            [{"id": 1, "light": "dark"}, {"id": 2, "light": "dark"}],
            _seeds(MUSHROOM_HELMET_PLUMP=5, GRASS_TAIL_PIG=5,
                   GRASS_WHEAT_CAVE=5),
            days_left=30,
            workshops=frozenset({"Farmers", "Quern"}))
        self.assertEqual(plan[2]["plant"], "GRASS_TAIL_PIG")

    def test_forty_two_day_crop_allowed_with_exactly_42_days(self):
        plan = self._plan(
            [{"id": 1, "light": "dark"}, {"id": 2, "light": "dark"}],
            _seeds(MUSHROOM_HELMET_PLUMP=5, GRASS_WHEAT_CAVE=5),
            days_left=42,
            workshops=frozenset({"Quern"}))
        self.assertEqual(plan[2]["plant"], "GRASS_WHEAT_CAVE")

    def test_season_rules_the_crop(self):
        # Spring: pig tail and cave wheat do not grow; sweet pod
        # (spring/summer, 42 days) is the industrial crop.
        plan = self._plan(
            [{"id": 1, "light": "dark"}, {"id": 2, "light": "dark"}],
            _seeds(MUSHROOM_HELMET_PLUMP=5, GRASS_TAIL_PIG=5,
                   GRASS_WHEAT_CAVE=5, POD_SWEET=5),
            season=0,
            workshops=frozenset({"Farmers", "Quern", "Millstone"}))
        self.assertEqual(plan[2]["plant"], "POD_SWEET")

    def test_light_plot_prefers_industrial_over_variety(self):
        # Rope reed (thread, Farmers present) beats bilberry
        # (drink variety) even with fewer seeds — need first,
        # seed count second.
        plan = self._plan(
            [{"id": 1, "light": "all"}],
            _seeds(REED_ROPE=2, BILBERRY=9),
            workshops=frozenset({"Farmers"}),
            biomes={1: ["SWAMP_TEMPERATE_SALTWATER",
                        "FOREST_TEMPERATE_DECIDUOUS"]})
        self.assertEqual(plan[1]["plant"], "REED_ROPE")

    def test_light_plot_falls_back_to_variety_without_workshop(self):
        plan = self._plan(
            [{"id": 1, "light": "all"}],
            _seeds(REED_ROPE=5, BILBERRY=5),
            biomes={1: ["SWAMP_TEMPERATE_SALTWATER",
                        "FOREST_TEMPERATE_DECIDUOUS"]})
        self.assertEqual(plan[1]["plant"], "BILBERRY")

    def test_light_plot_biome_gate(self):
        # The plot's biome is one rope reed does not grow in, so
        # rope reed is excluded even with seeds and a workshop.
        crops = dict(_ALL)
        crops["REED_ROPE"] = _fact(
            growdur=300, depth_min=0,
            biomes=("BIOME_SWAMP_TEMPERATE_SALTWATER",))
        plan = farm_plan.compute_season_plan(
            [{"id": 1, "light": "all"}], crops,
            _seeds(REED_ROPE=5, BILBERRY=5), 1, 84,
            frozenset({"Farmers"}),
            plot_biomes={1: ["FOREST_TEMPERATE_DECIDUOUS"]})
        self.assertEqual(plan[1]["plant"], "BILBERRY")

    def test_mixed_biome_plot_plants_in_any_tile_biome(self):
        # Live shape (Zokunthob plot #5, 2026-12-13): 7 tiles
        # SWAMP_TEMPERATE_SALTWATER + 2 GLACIER. No crop grows in
        # GLACIER, so an all-biomes gate declared the plot
        # biome-dead forever (34 failed task:farm). DF plants
        # per tile: RYE set on the plot spawned PlantSeeds on
        # all 9 tiles and every grow_counter advanced. A crop
        # growing in ANY of the plot's biomes is plantable.
        crops = dict(_ALL)
        crops["RYE"] = _fact(
            growdur=300, depth_min=0,
            biomes=("BIOME_SWAMP_TEMPERATE_SALTWATER",))
        plan = farm_plan.compute_season_plan(
            [{"id": 5, "light": "all", "tiles": 9}], crops,
            _seeds(RYE=29), 0, 84, frozenset(),
            plot_biomes={5: ["SWAMP_TEMPERATE_SALTWATER",
                              "GLACIER"]})
        self.assertEqual(plan[5]["plant"], "RYE")

    def test_seeded_unlisted_crop_is_a_candidate(self):
        # Live seed stock (Zokunthob 1051-02-19): RYE 29,
        # WHITE_MILLET 25, QUINOA 21 — none in
        # SURFACE_CANDIDATES. The daemon probes every seeded
        # raw; the plan must consider them (variety tier), or
        # the plot lies fallow beside 75 plantable seeds. Most
        # seeds wins inside the tier.
        crops = dict(_ALL)
        for raw in ("RYE", "WHITE_MILLET", "QUINOA"):
            crops[raw] = _fact(
                growdur=300, depth_min=0,
                biomes=("BIOME_SWAMP_TEMPERATE_SALTWATER",))
        plan = farm_plan.compute_season_plan(
            [{"id": 5, "light": "all", "tiles": 9}], crops,
            _seeds(RYE=29, WHITE_MILLET=25, QUINOA=21,
                   REED_ROPE=8, RASPBERRY=1),
            0, 84, frozenset(),
            plot_biomes={5: ["SWAMP_TEMPERATE_SALTWATER",
                              "GLACIER"]})
        self.assertEqual(plan[5]["plant"], "RYE")
        self.assertIn("variety", plan[5]["why"])

    def test_seeded_tree_is_not_a_candidate(self):
        # APPLE/PEACH seeds exist in stock but trees carry no
        # season flags (live probe 2026-12-13: seasons []), so
        # the season check excludes them — never planted.
        crops = dict(_ALL)
        crops["APPLE"] = _fact(seasons=(), growdur=300,
                               depth_min=0, biomes=_BROAD)
        plan = farm_plan.compute_season_plan(
            [{"id": 5, "light": "all", "tiles": 9}], crops,
            _seeds(APPLE=9), 0, 84, frozenset(),
            plot_biomes={5: ["SWAMP_TEMPERATE_SALTWATER"]})
        self.assertIsNone(plan[5]["plant"])

    def test_no_seeds_is_fallow_with_a_reason(self):
        plan = self._plan([{"id": 1, "light": "dark"}], _seeds())
        self.assertIsNone(plan[1]["plant"])
        self.assertIn("no crop", plan[1]["why"])

    def test_fallow_why_names_biome_when_biome_blocks_seeded_crops(
            self):
        # The A/B re-run finding (2026-12-05): plot #3 is
        # BIOME_MOUNTAIN and no held seed grows there, but the
        # fallow why never said so. Both seeded crops grow only
        # in swamp, so the plot is fallow AND the why names its
        # biome.
        crops = dict(_ALL)
        for raw in ("REED_ROPE", "BILBERRY"):
            crops[raw] = _fact(
                growdur=300, depth_min=0,
                biomes=("BIOME_SWAMP_TEMPERATE_SALTWATER",))
        plan = farm_plan.compute_season_plan(
            [{"id": 1, "light": "all"}], crops,
            _seeds(REED_ROPE=5, BILBERRY=5), 1, 84,
            frozenset({"Farmers"}),
            plot_biomes={1: ["FOREST_TEMPERATE_DECIDUOUS"]})
        self.assertIsNone(plan[1]["plant"])
        self.assertIn("no crop", plan[1]["why"])
        self.assertIn("BIOME_FOREST_TEMPERATE_DECIDUOUS",
                      plan[1]["why"])
        self.assertEqual(plan[1]["biome_biomes"],
                         ("BIOME_FOREST_TEMPERATE_DECIDUOUS",))

    def test_fallow_why_omits_biome_when_no_seeds_on_hand(self):
        # No seeds at all: the reason is seeds, not the biome —
        # naming the biome would blame the wrong cause.
        plan = self._plan(
            [{"id": 1, "light": "all"}], _seeds(),
            biomes={1: ["FOREST_TEMPERATE_DECIDUOUS"]})
        self.assertIsNone(plan[1]["plant"])
        self.assertIn("no crop", plan[1]["why"])
        self.assertNotIn("BIOME_", plan[1]["why"])
        self.assertEqual(plan[1]["biome_biomes"], ())

    def test_fallow_why_omits_biome_when_seeded_crop_passes_it(
            self):
        # Rope reed grows in the plot's biome but has no workshop
        # (no Farmers): the fallow is the workshop's fault, not
        # the biome's — the why must not claim a biome exclusion
        # the plan did not apply.
        plan = self._plan(
            [{"id": 1, "light": "all"}],
            _seeds(REED_ROPE=5),
            biomes={1: ["SWAMP_TEMPERATE_SALTWATER"]})
        self.assertIsNone(plan[1]["plant"])
        self.assertIn("no crop", plan[1]["why"])
        self.assertNotIn("BIOME_", plan[1]["why"])
        self.assertEqual(plan[1]["biome_biomes"], ())

    def test_fallow_why_omits_biome_underground(self):
        # Underground crops skip the biome check entirely, so a
        # fallow dark plot never names a biome.
        plan = self._plan(
            [{"id": 1, "light": "dark"}], _seeds(),
            biomes={1: ["FOREST_TEMPERATE_DECIDUOUS"]})
        self.assertIsNone(plan[1]["plant"])
        self.assertNotIn("BIOME_", plan[1]["why"])
        self.assertEqual(plan[1]["biome_biomes"], ())

    def test_mixed_plot_is_never_planned(self):
        plan = self._plan([{"id": 1, "light": "mixed"}],
                          _seeds(MUSHROOM_HELMET_PLUMP=5))
        self.assertIsNone(plan[1]["plant"])
        self.assertIn("mixed", plan[1]["why"])

    def test_unknown_light_is_fallow(self):
        plan = self._plan([{"id": 1, "light": "dim"}],
                          _seeds(MUSHROOM_HELMET_PLUMP=5))
        self.assertIsNone(plan[1]["plant"])
        self.assertIn("dim", plan[1]["why"])

    def test_staple_repeats_when_nothing_else_fits(self):
        # Three dark plots, only plump helmet seeds — 27 of them,
        # enough for all three 3x3 plots: every plot grows the
        # staple rather than lying fallow — more drink is never
        # wrong. (9 seeds would plant one plot; the plan deducts
        # each plot's tiles, so it never promises seeds the fort
        # does not have.)
        plan = self._plan(
            [{"id": i, "light": "dark"} for i in (1, 2, 3)],
            _seeds(MUSHROOM_HELMET_PLUMP=27))
        self.assertEqual([plan[i]["plant"] for i in (1, 2, 3)],
                         ["MUSHROOM_HELMET_PLUMP"] * 3)
        self.assertIn("extra plot", plan[2]["why"])

    def test_crops_are_not_doubled_while_alternatives_exist(self):
        plan = self._plan(
            [{"id": 1, "light": "dark"}, {"id": 2, "light": "dark"},
             {"id": 3, "light": "dark"}],
            _seeds(MUSHROOM_HELMET_PLUMP=5, GRASS_TAIL_PIG=5,
                   GRASS_WHEAT_CAVE=5),
            workshops=frozenset({"Farmers", "Quern"}))
        self.assertEqual([plan[i]["plant"] for i in (1, 2, 3)],
                         ["MUSHROOM_HELMET_PLUMP", "GRASS_TAIL_PIG",
                          "GRASS_WHEAT_CAVE"])

    def test_seeds_are_not_promised_twice(self):
        # 9 plump helmet seeds, two 3x3 dark plots: the first
        # plot takes all 9 and the second goes fallow — the plan
        # deducts each plot's tiles, so it never promises seeds
        # the fort does not have.
        plan = self._plan(
            [{"id": 1, "light": "dark"}, {"id": 2, "light": "dark"}],
            _seeds(MUSHROOM_HELMET_PLUMP=9))
        self.assertEqual(plan[1]["plant"], "MUSHROOM_HELMET_PLUMP")
        self.assertIsNone(plan[2]["plant"])

    def test_malformed_plan_inputs_fail_closed(self):
        # A bad season or a bad plots value plans nothing, never
        # a guessed crop; a crop fact with no growdur is skipped,
        # never assumed to ripen in time.
        self.assertEqual(
            farm_plan.compute_season_plan(
                [{"id": 1, "light": "dark"}], _ALL,
                _seeds(MUSHROOM_HELMET_PLUMP=5), 4, 84, set()), {})
        self.assertEqual(
            farm_plan.compute_season_plan(
                "not a list", _ALL,
                _seeds(MUSHROOM_HELMET_PLUMP=5), 1, 84, set()), {})
        crops = dict(_ALL)
        crops["MUSHROOM_HELMET_PLUMP"] = dict(
            _ALL["MUSHROOM_HELMET_PLUMP"])
        del crops["MUSHROOM_HELMET_PLUMP"]["growdur"]
        plan = farm_plan.compute_season_plan(
            [{"id": 1, "light": "dark"}], crops,
            _seeds(MUSHROOM_HELMET_PLUMP=5, GRASS_TAIL_PIG=5),
            1, 84, frozenset({"Farmers"}))
        self.assertEqual(plan[1]["plant"], "GRASS_TAIL_PIG")


if __name__ == "__main__":
    unittest.main()
