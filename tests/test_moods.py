"""Offline tests for moods.py (R2-17 strange moods/artifacts).

Pure logic over fabricated observe states: no game, no daemon, no
RPC. The state builders below mirror the shapes units.lua,
buildings.lua and stocks.lua emit today plus the demand/artifact
shapes MOOD_DEMAND_SPEC / ARTIFACT_READBACK_SPEC ask the coordinator
to add (see the module docstring for the field contract).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.moods import (
    INSANE_MOOD_ID_TO_NAME,
    INSANE_MOOD_IDS,
    INSANE_MOOD_NAMES,
    MOOD_JOB_TYPES,
    MOOD_JOB_TO_WORKSHOP,
    MOODABLE_SKILL_TO_WORKSHOP,
    WORKSHOP_SUBTYPE_TO_KIND,
    assess_mood_outcome,
    demand_have_need,
    demand_label,
    detect_moods,
    detect_new_artifacts,
    first_demand_hint,
    insane_mood_name,
    is_insane,
    is_mood_job,
    mood_event,
    mood_readiness,
    mood_snapshot_lines,
    normalize_mood_type,
    parse_mood_probe,
    plan_mood_response,
    resolve_claimed_workshop,
    summarize_artifacts,
    workshop_for_skills,
)


def _citizen(**over):
    rec = {
        "id": 1,
        "name": "Urist McTest",
        "profession": "Mason",
        "age": 45,
        "mood": -1,
        "mood_name": "none",
        "job": None,
        "skills": [],
    }
    rec.update(over)
    return rec


def _moody(**over):
    rec = _citizen(
        mood=0,
        mood_name="Fey",
        job={"type": "StrangeMoodMason", "id": 77,
             "pos": [10, 20, 130]},
    )
    rec.update(over)
    return rec


def _building(**over):
    rec = {
        "id": 5,
        "type": "Workshop",
        "type_id": 14,
        "center": [10, 20, 130],
        "jobs": 1,
        "contained_items": [],
        "subtype": "Masons",
    }
    rec.update(over)
    return rec


def _stocks(**over):
    rec = {
        "wood_units": 40,
        "metal_bar_units": 12,
        "cloth_units": 8,
        "thread_units": 3,
        "stone_units": 120,
        "by_material": [
            {"type": "BAR", "material": "IRON", "units": 9},
            {"type": "BAR", "material": "COPPER", "units": 3},
            {"type": "ROUGH", "material": "GLASS_GREEN", "units": 4},
        ],
    }
    rec.update(over)
    return rec


def _items(**over):
    rec = {
        "total_stacks": 10,
        "total_units": 200,
        "by_type": [
            {"type": "SKIN_TANNED", "stacks": 2, "units": 6},
            {"type": "BONE", "stacks": 1, "units": 2},
        ],
    }
    rec.update(over)
    return rec


class TestNormalizeMoodType(unittest.TestCase):
    def test_known_types_case_insensitive(self):
        for name in ("Fey", "fey", "FEY", "Secretive", "Possessed",
                     "Fell", "Macabre"):
            self.assertIn(normalize_mood_type(name),
                          ("Fey", "Secretive", "Possessed", "Fell",
                           "Macabre"))

    def test_none_variants(self):
        self.assertEqual(normalize_mood_type(None), "none")
        self.assertEqual(normalize_mood_type("none"), "none")
        self.assertEqual(normalize_mood_type(""), "none")
        self.assertEqual(normalize_mood_type("  "), "none")

    def test_unknown_never_guessed(self):
        self.assertEqual(normalize_mood_type("Berserk"), "unknown")
        self.assertEqual(normalize_mood_type("Weird"), "unknown")

    def test_non_str_raises(self):
        with self.assertRaises(ValueError):
            normalize_mood_type(3)


class TestIsMoodJob(unittest.TestCase):
    def test_fixture_jobs(self):
        for job in ("SeekArtifact", "StrangeMoodCrafter",
                    "StrangeMoodJeweller", "StrangeMoodForge",
                    "StrangeMoodMagmaForge", "StrangeMoodBrooding",
                    "StrangeMoodFell", "StrangeMoodCarpenter",
                    "StrangeMoodMason", "StrangeMoodBowyer",
                    "StrangeMoodTanner", "StrangeMoodWeaver",
                    "StrangeMoodGlassmaker", "StrangeMoodMechanics"):
            self.assertTrue(is_mood_job(job), job)
            self.assertIn(job, MOOD_JOB_TYPES)

    def test_ordinary_jobs_not_mood(self):
        for job in ("Build", "Drink", "Eat", "CarveFortification",
                    "MakeCrafts"):
            self.assertFalse(is_mood_job(job))
        self.assertFalse(is_mood_job(None))
        self.assertFalse(is_mood_job(7))


class TestDetectMoods(unittest.TestCase):
    def test_no_mood_no_record(self):
        self.assertEqual(detect_moods([_citizen()]), [])

    def test_mood_field_only(self):
        recs = detect_moods([_citizen(mood=1, mood_name="Secretive")])
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["mood_type"], "Secretive")
        self.assertEqual(recs[0]["stage"], "announced")
        self.assertIsNone(recs[0]["job_type"])

    def test_mood_job_only_trusted(self):
        # Job is the stronger signal; the mood field may lag.
        recs = detect_moods([_citizen(
            job={"type": "StrangeMoodCarpenter", "id": 9,
                 "pos": [1, 2, 3]})])
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["stage"], "at_workshop")
        self.assertEqual(recs[0]["workshop"],
                         {"building_type": "Workshop",
                          "subtype": "Carpenters"})

    def test_mood_job_without_pos_is_announced(self):
        # Live 2026-12-04: a forced mason mood arrived as
        # StrangeMoodMason with job_pos [-30000, -30000, -30000]
        # and no workshop — the dwarf is waiting for one, not
        # working in one. The plan must build it (announced),
        # not wait for materials (at_workshop).
        for pos in ([-30000, -30000, -30000], None):
            recs = detect_moods([_citizen(
                mood=0, mood_name="Fey",
                job={"type": "StrangeMoodMason", "id": 87,
                     "pos": pos})])
            self.assertEqual(len(recs), 1)
            self.assertEqual(recs[0]["stage"], "announced", pos)

    def test_gathering_stage(self):
        recs = detect_moods([_moody(
            job={"type": "SeekArtifact", "id": 80, "pos": [10, 20, 130]})])
        self.assertEqual(recs[0]["stage"], "gathering")

    def test_insane_mood_by_id_excluded(self):
        # Live S2: Stukos, mood 5 Melancholy, was briefed as an
        # "unknown mood (announced), no workshop claimed yet" with
        # advice to provide demanded materials — but the mood
        # already failed and he will never claim a workshop. An
        # insane dwarf is not in a strange mood.
        self.assertEqual(
            detect_moods([_citizen(mood=5,
                                   mood_name="Melancholy")]), [])

    def test_insane_mood_by_name_excluded(self):
        # The name alone excludes, even when the raw mood int
        # lags at -1.
        for name in ("Melancholy", "Raving", "Berserk"):
            self.assertEqual(
                detect_moods([_citizen(mood=-1, mood_name=name)]),
                [], name)

    def test_insane_mood_no_snapshot_line(self):
        # ... and no snapshot line briefs him as an announced mood.
        from dfagent_harness.moods import mood_snapshot_lines
        state = {"units": {"citizens": [
            _citizen(mood=5, mood_name="Melancholy")]},
            "stocks": _stocks(),
            "buildings": {"list": [_building()]}}
        self.assertEqual(mood_snapshot_lines(state), [])

    def test_unknown_mood_type_kept(self):
        recs = detect_moods([_citizen(mood=9, mood_name="Weird")])
        self.assertEqual(recs[0]["mood_type"], "unknown")

    def test_mood_int_without_name_is_unknown_not_none(self):
        recs = detect_moods([_citizen(mood=2, mood_name="none")])
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["mood_type"], "unknown")

    def test_fell_workshop_options(self):
        recs = detect_moods([_moody(
            mood_name="Fell",
            job={"type": "StrangeMoodFell", "id": 81,
                 "pos": [5, 5, 130]})])
        self.assertIn("options", recs[0]["workshop"])

    def test_brooding_workshop_unknown(self):
        recs = detect_moods([_moody(
            job={"type": "StrangeMoodBrooding", "id": 82,
                 "pos": [5, 5, 130]})])
        self.assertIsNone(recs[0]["workshop"])
        self.assertIn("UNVERIFIED", recs[0]["workshop_unknown_reason"])

    def test_glassmaker_claims_furnace(self):
        recs = detect_moods([_moody(
            job={"type": "StrangeMoodGlassmaker", "id": 83,
                 "pos": [5, 5, 130]})])
        self.assertEqual(recs[0]["workshop"],
                         {"building_type": "Furnace",
                          "subtype": "GlassFurnace"})

    def test_multiple_moods_listed(self):
        recs = detect_moods([_moody(), _moody(id=2, name="Dori")])
        self.assertEqual(len(recs), 2)


class TestResolveClaimedWorkshop(unittest.TestCase):
    def test_found_by_center(self):
        mood = detect_moods([_moody()])[0]
        res = resolve_claimed_workshop(mood, [_building()])
        self.assertTrue(res["found"])
        self.assertEqual(res["workshop"]["id"], 5)

    def test_no_claim_yet(self):
        mood = detect_moods([_citizen(mood=0, mood_name="Fey")])[0]
        res = resolve_claimed_workshop(mood, [_building()])
        self.assertFalse(res["found"])
        self.assertIn("no workshop claimed yet", res["reason"])

    def test_null_pos_is_unclaimed_not_destroyed(self):
        # The -30000 sentinel is "no position yet", not a workshop
        # at (-30000, -30000, -30000) that was deconstructed.
        mood = detect_moods([_citizen(
            mood=0, mood_name="Fey",
            job={"type": "StrangeMoodMason", "id": 87,
                 "pos": [-30000, -30000, -30000]})])[0]
        res = resolve_claimed_workshop(mood, [_building()])
        self.assertFalse(res["found"])
        self.assertIn("no workshop claimed yet", res["reason"])
        self.assertNotIn("deconstructed", res["reason"])

    def test_no_buildings_unknown(self):
        mood = detect_moods([_moody()])[0]
        res = resolve_claimed_workshop(mood, None)
        self.assertFalse(res["found"])
        self.assertIn("no buildings list", res["reason"])

    def test_workshop_gone(self):
        mood = detect_moods([_moody()])[0]
        res = resolve_claimed_workshop(
            mood, [_building(center=[99, 99, 99])])
        self.assertFalse(res["found"])
        self.assertIn("deconstructed", res["reason"])


class TestWorkshopForSkills(unittest.TestCase):
    def _skills(self, *pairs):
        return [{"skill": name, "rating": "Adequate",
                 "rating_num": rating, "experience": 0}
                for name, rating in pairs]

    def test_highest_moodable_skill_wins(self):
        res = workshop_for_skills(self._skills(
            ("MINING", 10), ("MASONRY", 5), ("CARPENTRY", 3)))
        self.assertEqual(res["subtype"], "Masons")
        self.assertEqual(res["skill"], "MASONRY")
        self.assertEqual(res["rating_num"], 5)

    def test_non_moodable_skills_ignored(self):
        self.assertIsNone(workshop_for_skills(self._skills(
            ("MINING", 10), ("WOODCUTTING", 8))))

    def test_empty_is_none(self):
        self.assertIsNone(workshop_for_skills([]))

    def test_tie_lists_both(self):
        res = workshop_for_skills(self._skills(
            ("MASONRY", 5), ("CARPENTRY", 5)))
        self.assertEqual(res["skill"], "MASONRY")
        self.assertEqual(res["tied"], ["MASONRY", "CARPENTRY"])

    def test_smith_skills_map_to_forge(self):
        res = workshop_for_skills(self._skills(("FORGE_WEAPON", 4)))
        self.assertEqual(res["subtype"], "MetalsmithsForge")

    def test_craft_skills_map_to_craftsdwarfs(self):
        res = workshop_for_skills(self._skills(("BONECARVE", 4)))
        self.assertEqual(res["subtype"], "Craftsdwarfs")

    def test_glassmaker_maps_to_furnace(self):
        res = workshop_for_skills(self._skills(("GLASSMAKER", 4)))
        self.assertEqual(res,
                         {"building_type": "Furnace",
                          "subtype": "GlassFurnace",
                          "skill": "GLASSMAKER", "rating_num": 4,
                          "tied": ["GLASSMAKER"]})

    def test_malformed(self):
        with self.assertRaises(ValueError):
            workshop_for_skills(None)
        with self.assertRaises(ValueError):
            workshop_for_skills([{"skill": "MASONRY"}])
        with self.assertRaises(ValueError):
            workshop_for_skills([{"skill": 7, "rating_num": 1}])


class TestFirstDemandHint(unittest.TestCase):
    def test_mason_wants_boulders(self):
        mood = detect_moods([_moody()])[0]
        self.assertEqual(first_demand_hint(mood),
                         {"category": "boulder",
                          "item_type": "BOULDER"})

    def test_crafter_has_no_hint(self):
        mood = detect_moods([_moody(
            job={"type": "StrangeMoodCrafter", "id": 84,
                 "pos": [1, 1, 1]})])[0]
        self.assertIsNone(first_demand_hint(mood))

    def test_fell_bone_hint_has_no_item_type(self):
        mood = detect_moods([_moody(
            mood_name="Fell",
            job={"type": "StrangeMoodFell", "id": 85,
                 "pos": [1, 1, 1]})])[0]
        hint = first_demand_hint(mood)
        self.assertEqual(hint["category"], "bone")
        self.assertIsNone(hint["item_type"])


class TestDemandHaveNeed(unittest.TestCase):
    def test_all_satisfied(self):
        res = demand_have_need(
            [{"item_type": "WOOD", "quantity": 3},
             {"item_type": "BAR", "material": "IRON", "quantity": 5}],
            _stocks(), _items())
        self.assertTrue(res["all_satisfied"])
        self.assertIsNone(res["blocking_index"])
        self.assertEqual(res["demands"][1]["have"], 9)

    def test_blocking_is_first_unsatisfied(self):
        res = demand_have_need(
            [{"item_type": "WOOD", "quantity": 3},
             {"item_type": "BAR", "quantity": 50},
             {"item_type": "CLOTH", "quantity": 99}],
            _stocks())
        self.assertFalse(res["all_satisfied"])
        self.assertEqual(res["blocking_index"], 1)
        self.assertEqual(res["demands"][1]["shortfall"], 38)

    def test_material_specific_match(self):
        res = demand_have_need(
            [{"item_type": "BAR", "material": "COPPER", "quantity": 2}],
            _stocks())
        self.assertEqual(res["demands"][0]["have"], 3)

    def test_material_not_in_stock_falls_back_to_type(self):
        res = demand_have_need(
            [{"item_type": "BAR", "material": "ADAMANTINE",
              "quantity": 1}],
            _stocks())
        # No adamantine in by_material; BAR falls back to the type key.
        self.assertEqual(res["demands"][0]["have"], 12)

    def test_unmapped_item_type_is_unknown_not_zero(self):
        res = demand_have_need(
            [{"item_type": "SKIN_TANNED", "quantity": 2}],
            _stocks(), None)
        self.assertIsNone(res["demands"][0]["have"])
        self.assertIsNone(res["all_satisfied"])
        self.assertTrue(res["blocking_unknown"])

    def test_items_by_type_fallback(self):
        res = demand_have_need(
            [{"item_type": "SKIN_TANNED", "quantity": 2}],
            _stocks(), _items())
        self.assertEqual(res["demands"][0]["have"], 6)

    def test_stone_units_is_an_upper_bound(self):
        res = demand_have_need(
            [{"item_type": "BOULDER", "quantity": 5}], _stocks())
        self.assertEqual(res["demands"][0]["have"], 120)
        self.assertIn("upper bound",
                      res["demands"][0]["unknown_reason"])

    def test_empty_demands(self):
        res = demand_have_need([], _stocks())
        self.assertTrue(res["all_satisfied"])
        self.assertIsNone(res["blocking_index"])


class TestPlanMoodResponse(unittest.TestCase):
    def _mood(self, **over):
        return detect_moods([_moody(**over)])[0]

    def test_announced_builds_workshop(self):
        mood = detect_moods([_citizen(
            mood=0, mood_name="Fey",
            skills=[{"skill": "MASONRY", "rating": "Adequate",
                     "rating_num": 2, "experience": 100}])])[0]
        plan = plan_mood_response(mood)
        self.assertEqual(plan["steps"][0]["action"], "build_workshop")
        self.assertTrue(plan["steps"][0]["executable"])
        self.assertIn("Masons", plan["steps"][0]["detail"])
        self.assertIn("cannot build it", plan["steps"][0]["detail"])

    def test_announced_job_workshop_beats_skills(self):
        # Live 2026-12-04: a forced mason mood on a dwarf whose
        # highest moodable skills are carpentry/bowyer. The mood
        # job already names the workshop — the game decided — so
        # the plan builds the mason's, not the carpenter's.
        mood = detect_moods([_citizen(
            mood=0, mood_name="Fey",
            job={"type": "StrangeMoodMason", "id": 87,
                 "pos": [-30000, -30000, -30000]},
            skills=[{"skill": "CARPENTRY", "rating": "Adequate",
                     "rating_num": 2, "experience": 0},
                    {"skill": "BOWYER", "rating": "Adequate",
                     "rating_num": 2, "experience": 0}])])[0]
        plan = plan_mood_response(mood)
        self.assertEqual(plan["steps"][0]["action"], "build_workshop")
        self.assertIn("Masons", plan["steps"][0]["detail"])
        self.assertIn("StrangeMoodMason", plan["steps"][0]["detail"])
        self.assertNotIn("Carpenters", plan["steps"][0]["detail"])

    def test_claimed_workshop_skips_the_build(self):
        # Live 2026-12-04: the dwarf stood in the Masons workshop
        # with job_pos still null — the probe's claim (building job
        # list) is the only signal. A claimed dwarf gets the
        # demands path, never a second build_workshop step.
        mood = self._mood(job={"type": "StrangeMoodMason", "id": 87,
                               "pos": [-30000, -30000, -30000]})
        plan = plan_mood_response(
            mood, stocks=_stocks(stone_units=0),
            demands=[{"item_type": "BOULDER", "quantity": 2}],
            claimed_workshop={"id": 14, "type": "Workshop",
                              "subtype": "Masons",
                              "center": [100, 96, 175]})
        actions = [s["action"] for s in plan["steps"]]
        self.assertNotIn("build_workshop", actions)
        self.assertIn("provide_material", actions)

    def test_claimed_without_demands_waits_for_probe(self):
        mood = self._mood(job={"type": "StrangeMoodMason", "id": 87,
                               "pos": [-30000, -30000, -30000]})
        plan = plan_mood_response(
            mood, claimed_workshop={"id": 14, "type": "Workshop",
                                    "subtype": "Masons",
                                    "center": [100, 96, 175]})
        self.assertIn("await_demand_probe",
                      [s["action"] for s in plan["steps"]])

    def test_malformed_claimed_workshop_raises(self):
        with self.assertRaises(ValueError):
            plan_mood_response(self._mood(),
                               claimed_workshop={"subtype": 5})
        with self.assertRaises(ValueError):
            plan_mood_response(self._mood(),
                               claimed_workshop={"subtype": "Masons"})

    def test_announced_existing_workshop_waits_for_claim(self):
        mood = detect_moods([_citizen(
            mood=0, mood_name="Fey",
            skills=[{"skill": "MASONRY", "rating": "Adequate",
                     "rating_num": 2, "experience": 100}])])[0]
        plan = plan_mood_response(mood, buildings=[_building()])
        self.assertEqual(plan["steps"][0]["action"], "await_claim")
        self.assertIn("already exists", plan["steps"][0]["detail"])

    def test_announced_unknown_workshop_waits(self):
        # No moodable skill: which workshop they claim is unknown.
        mood = detect_moods([_citizen(
            mood=0, mood_name="Fey",
            skills=[{"skill": "MINING", "rating": "Adequate",
                     "rating_num": 5, "experience": 100}])])[0]
        plan = plan_mood_response(mood)
        self.assertEqual(plan["steps"][0]["action"], "await_claim")
        self.assertTrue(plan["steps"][0]["decision_owed"])

    def test_announced_tied_skills_named(self):
        mood = detect_moods([_citizen(
            mood=0, mood_name="Fey",
            skills=[{"skill": "MASONRY", "rating": "Adequate",
                     "rating_num": 3, "experience": 0},
                    {"skill": "CARPENTRY", "rating": "Adequate",
                     "rating_num": 3, "experience": 0}])])[0]
        plan = plan_mood_response(mood)
        self.assertIn("Tied highest skills",
                      plan["steps"][0]["detail"])

    def test_fell_names_the_murder(self):
        mood = self._mood(mood_name="Fell",
                          job={"type": "StrangeMoodFell", "id": 86,
                               "pos": [1, 1, 1]})
        plan = plan_mood_response(mood)
        self.assertEqual(plan["steps"][0]["action"], "expect_murder")
        self.assertFalse(plan["steps"][0]["executable"])

    def test_macabre_names_remains(self):
        mood = self._mood(mood_name="Macabre",
                          job={"type": "StrangeMoodCrafter", "id": 87,
                               "pos": [1, 1, 1]})
        plan = plan_mood_response(mood)
        self.assertEqual(plan["steps"][0]["action"], "expect_remains")

    def test_demands_unknown_without_probe(self):
        plan = plan_mood_response(self._mood())
        actions = [s["action"] for s in plan["steps"]]
        self.assertIn("await_demand_probe", actions)
        self.assertFalse(plan["decision_owed"])

    def test_demands_satisfied_awaits_construction(self):
        plan = plan_mood_response(
            self._mood(),
            stocks=_stocks(),
            demands=[{"item_type": "WOOD", "quantity": 2}])
        actions = [s["action"] for s in plan["steps"]]
        self.assertIn("await_construction", actions)

    def test_blocking_demand_is_the_step(self):
        plan = plan_mood_response(
            self._mood(),
            stocks=_stocks(),
            demands=[{"item_type": "BAR", "quantity": 50}])
        step = plan["steps"][-1]
        self.assertEqual(step["action"], "provide_material")
        self.assertIn("shortfall 38", step["detail"])
        self.assertEqual(plan["blocking_demand"]["shortfall"], 38)

    def test_reserve_turns_provision_into_a_decision(self):
        # Have 12 bars, demand 10, reserve 5: the demand is met, but
        # taking it leaves 2, below the reserve -- a decision.
        plan = plan_mood_response(
            self._mood(),
            stocks=_stocks(),
            demands=[{"item_type": "BAR", "quantity": 10}],
            reserved={"BAR": 5})
        step = plan["steps"][-1]
        self.assertEqual(step["action"], "decide_reserve_use")
        self.assertTrue(step["decision_owed"])
        self.assertFalse(step["executable"])
        self.assertIn("reserve", step["detail"])
        self.assertTrue(plan["decision_owed"])

    def test_reserve_not_breached_stays_executable(self):
        # Have 12 bars, demand 2, reserve 5: taking it leaves 10,
        # above the reserve -- no decision step at all.
        plan = plan_mood_response(
            self._mood(),
            stocks=_stocks(),
            demands=[{"item_type": "BAR", "quantity": 2}],
            reserved={"BAR": 5})
        actions = [s["action"] for s in plan["steps"]]
        self.assertNotIn("decide_reserve_use", actions)
        self.assertFalse(plan["decision_owed"])

    def test_reserve_breach_on_blocking_demand(self):
        # A shortfall whose provision would eat into the reserve:
        # the provide step itself carries the decision.
        plan = plan_mood_response(
            self._mood(),
            stocks=_stocks(),
            demands=[{"item_type": "BAR", "quantity": 20}],
            reserved={"BAR": 5})
        provide = [s for s in plan["steps"]
                   if s["action"] == "provide_material"]
        self.assertEqual(len(provide), 1)
        self.assertTrue(provide[0]["decision_owed"])
        self.assertFalse(provide[0]["executable"])
        self.assertIn("reserve", provide[0]["reason"])
        # No duplicate decide step for the same demand.
        self.assertNotIn("decide_reserve_use",
                         [s["action"] for s in plan["steps"]])

    def test_insanity_clock_warn(self):
        plan = plan_mood_response(self._mood(), ticks_idle=45000)
        self.assertEqual(plan["insanity"]["ticks_left"], 5000)
        self.assertTrue(plan["insanity"]["warn"])

    def test_insanity_clock_unknown(self):
        plan = plan_mood_response(self._mood())
        self.assertIsNone(plan["insanity"]["ticks_left"])
        self.assertIn("not tracked",
                      plan["insanity"]["unknown_reason"])

    def test_insanity_overdue_noted(self):
        plan = plan_mood_response(self._mood(), ticks_idle=60000)
        self.assertTrue(plan["insanity"]["overdue"])
        self.assertTrue(any("should have fired" in n
                            for n in plan["notes"]))

    def test_workshop_resolved_in_plan(self):
        plan = plan_mood_response(self._mood(),
                                  buildings=[_building()])
        self.assertTrue(plan["workshop"]["found"])


class TestMoodReadiness(unittest.TestCase):
    def _many(self, n):
        return [_citizen(id=i, name=f"Dwarf {i}") for i in range(1, n + 1)]

    def test_population_below_minimum(self):
        res = mood_readiness(self._many(7))
        self.assertFalse(res["can_mood"])
        self.assertEqual(res["population"], 7)
        self.assertTrue(any("below the mood minimum" in n
                            for n in res["notes"]))

    def test_population_ok_no_mood(self):
        res = mood_readiness(self._many(25))
        self.assertTrue(res["can_mood"])
        self.assertEqual(len(res["eligible"]), 25)

    def test_active_mood_blocks(self):
        citizens = self._many(25)
        citizens[0] = _moody(id=1)
        res = mood_readiness(citizens)
        self.assertFalse(res["can_mood"])
        self.assertIsNotNone(res["active_mood"])

    def test_baby_ineligible(self):
        citizens = self._many(25)
        citizens[0] = _citizen(id=1, age=0)
        res = mood_readiness(citizens)
        self.assertEqual(len(res["ineligible"]), 1)
        self.assertIn("baby", res["ineligible"][0]["reason"])

    def test_artifact_maker_ineligible(self):
        citizens = self._many(25)
        artifacts = [{"name": "Testartifact", "creator_id": 3,
                      "creator_name": "Dwarf 3", "item_type": "SWORD",
                      "material": None, "value": 1200}]
        res = mood_readiness(citizens, artifacts=artifacts)
        self.assertEqual(res["ineligible"][0]["dwarf_id"], 3)
        self.assertIn("one mood per dwarf", res["ineligible"][0]["reason"])

    def test_artifact_cap(self):
        res = mood_readiness(self._many(25), artifacts=[],
                             items_created=150, revealed_tiles=4608)
        self.assertEqual(res["artifact_cap"], 1)
        res = mood_readiness(self._many(25), artifacts=[],
                             items_created=50, revealed_tiles=4608)
        self.assertEqual(res["artifact_cap"], 0)
        self.assertTrue(res["cap_reached"])
        self.assertFalse(res["can_mood"])

    def test_cap_unknown_without_both_inputs(self):
        res = mood_readiness(self._many(25), items_created=150)
        self.assertIsNone(res["artifact_cap"])
        self.assertTrue(any("cap unknown" in n for n in res["notes"]))


class TestSummarizeArtifacts(unittest.TestCase):
    def _art(self, **over):
        rec = {"name": "Testartifact", "creator_id": 3,
               "creator_name": "Dwarf 3", "item_type": "SWORD",
               "material": "IRON", "value": 1200}
        rec.update(over)
        return rec

    def test_summary(self):
        res = summarize_artifacts([
            self._art(),
            self._art(name="Second", item_type="CROWN", value=800),
            self._art(name="Third", creator_id=5, creator_name="D 5",
                      item_type="SWORD", value=400),
        ])
        self.assertEqual(res["count"], 3)
        self.assertEqual(res["total_value"], 2400)
        self.assertEqual(res["by_item_type"], {"SWORD": 2, "CROWN": 1})
        self.assertEqual(res["creators"][0]["creator_id"], 3)
        self.assertEqual(res["creators"][0]["count"], 2)

    def test_unknown_value_means_no_total(self):
        res = summarize_artifacts([self._art(), self._art(name="X",
                                                          value=None)])
        self.assertIsNone(res["total_value"])
        self.assertIsNotNone(res["value_unknown_reason"])

    def test_empty(self):
        res = summarize_artifacts([])
        self.assertEqual(res["count"], 0)
        self.assertEqual(res["total_value"], 0)


class TestDetectNewArtifacts(unittest.TestCase):
    def test_new_found(self):
        prev = [{"name": "A", "creator_id": 1}]
        curr = [{"name": "A", "creator_id": 1},
                {"name": "B", "creator_id": 2}]
        new = detect_new_artifacts(prev, curr)
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0]["name"], "B")

    def test_same_name_different_creator_is_new(self):
        prev = [{"name": "A", "creator_id": 1}]
        curr = [{"name": "A", "creator_id": 2}]
        self.assertEqual(len(detect_new_artifacts(prev, curr)), 1)


class TestAssessMoodOutcome(unittest.TestCase):
    def _mood(self, **over):
        return detect_moods([_moody(**over)])[0]

    def test_in_progress(self):
        res = assess_mood_outcome(self._mood(), citizens=[_moody()])
        self.assertEqual(res["status"], "in_progress")

    def test_succeeded(self):
        res = assess_mood_outcome(
            self._mood(), citizens=[_citizen()],
            artifacts=[{"name": "Testartifact", "creator_id": 1,
                        "creator_name": "Urist McTest",
                        "item_type": "SWORD", "material": None,
                        "value": 100}])
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(res["artifact"]["name"], "Testartifact")

    def test_dwarf_gone(self):
        res = assess_mood_outcome(self._mood(), citizens=[_citizen(id=2)])
        self.assertEqual(res["status"], "dwarf_gone")
        self.assertIn("cannot tell death", res["reason"])

    def test_workshop_lost(self):
        res = assess_mood_outcome(
            self._mood(), citizens=[_citizen()],
            buildings=[_building(center=[99, 99, 99])])
        self.assertEqual(res["status"], "failed_workshop_lost")

    def test_failed_insane_from_reports(self):
        res = assess_mood_outcome(
            self._mood(), citizens=[_citizen()],
            notes_text=["Urist McTest has gone stark raving mad!"])
        self.assertEqual(res["status"], "failed_insane")

    def test_insanity_phrase_for_another_dwarf_ignored(self):
        res = assess_mood_outcome(
            self._mood(), citizens=[_citizen()],
            notes_text=["Dori has gone stark raving mad!"])
        self.assertEqual(res["status"], "unknown")

    def test_failed_insane_typed_melancholy(self):
        res = assess_mood_outcome(
            self._mood(), citizens=[_citizen()],
            reports=[{"text": "Urist McTest is stricken by "
                              "melancholy!",
                      "announcement_type": "CITIZEN_LOST_TO_STRESS"}])
        self.assertEqual(res["status"], "failed_insane")
        self.assertIn("CITIZEN_LOST_TO_STRESS", res["reason"])
        self.assertIn("typed", res["reason"])

    def test_failed_insane_typed_reworded_text(self):
        # The type decides, not the text: no insanity phrase here,
        # but the type is an insanity type (live: melancholy and
        # raving both carry CITIZEN_LOST_TO_STRESS).
        res = assess_mood_outcome(
            self._mood(), citizens=[_citizen()],
            reports=[{"text": "Urist McTest has lost his mind!",
                      "announcement_type": "CITIZEN_LOST_TO_STRESS"}])
        self.assertEqual(res["status"], "failed_insane")
        self.assertIn("typed", res["reason"])

    def test_failed_insane_typed_berserk(self):
        res = assess_mood_outcome(
            self._mood(), citizens=[_citizen()],
            reports=[{"text": "Urist McTest has gone berserk!",
                      "announcement_type": "BERSERK_CITIZEN"}])
        self.assertEqual(res["status"], "failed_insane")
        self.assertIn("BERSERK_CITIZEN", res["reason"])

    def test_typed_insanity_for_another_dwarf_ignored(self):
        res = assess_mood_outcome(
            self._mood(), citizens=[_citizen()],
            reports=[{"text": "Dori has gone stark raving mad!",
                      "announcement_type": "CITIZEN_LOST_TO_STRESS"}])
        self.assertEqual(res["status"], "unknown")

    def test_typed_non_insanity_type_falls_back_to_text(self):
        # CANCEL_JOB is generic ("cancels Strange Mood: Went
        # insane." carries it live) so it is not an insanity type;
        # the insanity phrase still matches by fallback.
        res = assess_mood_outcome(
            self._mood(), citizens=[_citizen()],
            reports=[{"text": "Urist McTest has gone stark raving "
                              "mad!",
                      "announcement_type": "CANCEL_JOB"}])
        self.assertEqual(res["status"], "failed_insane")
        self.assertIn("heuristic", res["reason"])

    def test_typed_non_insanity_type_reworded_is_unknown(self):
        res = assess_mood_outcome(
            self._mood(), citizens=[_citizen()],
            reports=[{"text": "Urist McTest has lost his mind!",
                      "announcement_type": "CANCEL_JOB"}])
        self.assertEqual(res["status"], "unknown")

    def test_stressed_and_tantrum_types_are_not_insane(self):
        # STRESSED_CITIZEN ("has slipped into depression...") and
        # CITIZEN_TANTRUM ("is throwing a tantrum!") are stressed
        # dwarves, not insane ones; neither type may mark a mood
        # failed_insane, and neither text is an insanity phrase.
        for atype, text in (
                ("STRESSED_CITIZEN",
                 "Urist McTest has slipped into depression..."),
                ("CITIZEN_TANTRUM",
                 "Urist McTest is throwing a tantrum!")):
            res = assess_mood_outcome(
                self._mood(), citizens=[_citizen()],
                reports=[{"text": text, "announcement_type": atype}])
            self.assertEqual(res["status"], "unknown")

    def test_malformed_reports_never_raise(self):
        # Malformed entries are skipped, never a raise; a numeric
        # type, a missing type, and an unknown type all fall back
        # to the text, exactly as old collects behave.
        res = assess_mood_outcome(
            self._mood(), citizens=[_citizen()],
            reports=[42, {"text": 42},
                     {"text": "Urist McTest has gone stark raving "
                              "mad!", "announcement_type": 180},
                     {"text": "Urist McTest has gone stark raving "
                              "mad!", "announcement_type": None},
                     {"text": "Urist McTest has gone stark raving "
                              "mad!",
                      "announcement_type": "SOMETHING_NEW"}])
        self.assertEqual(res["status"], "failed_insane")
        self.assertIn("heuristic", res["reason"])
        res = assess_mood_outcome(
            self._mood(), citizens=[_citizen()],
            reports=[42, {"text": 42},
                     {"text": "Urist McTest has lost his mind!",
                      "announcement_type": 180}])
        self.assertEqual(res["status"], "unknown")

    def test_unknown_when_nothing_passed(self):
        res = assess_mood_outcome(self._mood())
        self.assertEqual(res["status"], "unknown")
        self.assertIn("missing", res["reason"])


class TestMoodSnapshotLines(unittest.TestCase):
    def _state(self, citizens, **over):
        state = {"units": {"citizens": citizens},
                 "stocks": _stocks(),
                 "buildings": {"list": [_building()]}}
        state.update(over)
        return state

    def test_no_mood_no_lines(self):
        self.assertEqual(mood_snapshot_lines(self._state([_citizen()])),
                         [])

    def test_one_line_per_mood(self):
        lines = mood_snapshot_lines(self._state([_moody()]))
        self.assertEqual(len(lines), 1)
        self.assertIn("Fey mood", lines[0])
        self.assertIn("Masons", lines[0])

    def test_cap_applies(self):
        citizens = [_moody(id=i, name=f"D {i}") for i in range(1, 5)]
        lines = mood_snapshot_lines(self._state(citizens), limit=2)
        self.assertEqual(len(lines), 2)

    def test_insanity_warning_line(self):
        lines = mood_snapshot_lines(
            self._state([_moody()]), ticks_idle={1: 45000})
        self.assertIn("insanity in 5000 ticks", lines[0])

    def test_missing_sections_degrade(self):
        lines = mood_snapshot_lines({"units": {"citizens": [_moody()]}})
        self.assertEqual(len(lines), 1)
        self.assertIn("unknown", lines[0])

    def test_announced_says_no_claim(self):
        lines = mood_snapshot_lines(
            self._state([_citizen(mood=0, mood_name="Fey")]))
        self.assertIn("no workshop claimed yet", lines[0])

    def test_probe_claim_beats_null_pos(self):
        # Live 2026-12-04: the dwarf stood in the Masons workshop
        # with job_pos still null. The probe's claim names it; the
        # line must not say "no workshop claimed yet".
        state = self._state(
            [_moody(job={"type": "StrangeMoodMason", "id": 77,
                         "pos": [-30000, -30000, -30000]})],
            moods={"active": True, "dwarf_id": 1,
                   "claimed_workshop": {"id": 14, "type": "Workshop",
                                        "subtype": "Masons",
                                        "center": [100, 96, 175]},
                   "demands": []})
        lines = mood_snapshot_lines(state)
        self.assertEqual(len(lines), 1)
        self.assertIn("claimed a Masons", lines[0])
        self.assertNotIn("no workshop claimed yet", lines[0])


class TestMoodEvent(unittest.TestCase):
    def test_new_mood_fires(self):
        prev: list = []
        curr = detect_moods([_moody()])
        event = mood_event(prev, curr, tick=1000)
        self.assertEqual(event["kind"], "strange_mood")
        self.assertEqual(event["dwarf_id"], 1)
        self.assertEqual(event["tick"], 1000)

    def test_same_mood_no_event(self):
        moods = detect_moods([_moody()])
        self.assertIsNone(mood_event(moods, moods))

    def test_mood_ended_no_event(self):
        curr = detect_moods([_moody()])
        self.assertIsNone(mood_event(curr, []))

    def test_multiple_new_flagged(self):
        curr = detect_moods([_moody(id=1), _moody(id=2, name="D 2")])
        event = mood_event([], curr)
        self.assertIn("note", event)


class TestMalformedInput(unittest.TestCase):
    """Every public function fails loudly on malformed input."""

    def test_detect_moods(self):
        for bad in (None, {}, "x", [None], ["x"], [[]]):
            with self.assertRaises(ValueError, msg=repr(bad)):
                detect_moods(bad)
        with self.assertRaises(ValueError):
            detect_moods([_citizen(mood="Fey")])
        with self.assertRaises(ValueError):
            detect_moods([_citizen(mood_name=3)])
        with self.assertRaises(ValueError):
            detect_moods([_citizen(job="SeekArtifact")])
        with self.assertRaises(ValueError):
            detect_moods([_citizen(job={"type": "Build", "pos": [1, 2]})])

    def test_resolve_claimed_workshop(self):
        mood = detect_moods([_moody()])[0]
        with self.assertRaises(ValueError):
            resolve_claimed_workshop(None, [])
        with self.assertRaises(ValueError):
            resolve_claimed_workshop(mood, {})
        with self.assertRaises(ValueError):
            resolve_claimed_workshop(mood, [{"center": [1, 2]}])
        with self.assertRaises(ValueError):
            resolve_claimed_workshop({"job_pos": "x"}, [])

    def test_first_demand_hint(self):
        with self.assertRaises(ValueError):
            first_demand_hint(None)
        with self.assertRaises(ValueError):
            first_demand_hint([])

    def test_demand_have_need(self):
        with self.assertRaises(ValueError):
            demand_have_need(None, _stocks())
        with self.assertRaises(ValueError):
            demand_have_need([], None)
        with self.assertRaises(ValueError):
            demand_have_need([{"item_type": "WOOD"}], _stocks())
        with self.assertRaises(ValueError):
            demand_have_need([{"item_type": "WOOD", "quantity": 0}],
                             _stocks())
        with self.assertRaises(ValueError):
            demand_have_need([{"item_type": "WOOD", "quantity": -1}],
                             _stocks())
        with self.assertRaises(ValueError):
            demand_have_need([{"item_type": "", "quantity": 1}],
                             _stocks())
        with self.assertRaises(ValueError):
            demand_have_need([{"item_type": "WOOD", "quantity": 1,
                               "material": 7}], _stocks())
        with self.assertRaises(ValueError):
            demand_have_need([{"quantity": 1}], _stocks())

    def test_plan_mood_response(self):
        mood = detect_moods([_moody()])[0]
        with self.assertRaises(ValueError):
            plan_mood_response(None)
        with self.assertRaises(ValueError):
            plan_mood_response(dict(mood, stage="done"))
        with self.assertRaises(ValueError):
            plan_mood_response(mood, ticks_idle=-1)
        with self.assertRaises(ValueError):
            plan_mood_response(mood, ticks_idle="soon")
        with self.assertRaises(ValueError):
            plan_mood_response(mood, reserved={"BAR": -1})
        with self.assertRaises(ValueError):
            plan_mood_response(mood, reserved={"BAR": "five"})
        with self.assertRaises(ValueError):
            plan_mood_response(mood, stocks=[])
        with self.assertRaises(ValueError):
            plan_mood_response(mood, demands={})

    def test_mood_readiness(self):
        with self.assertRaises(ValueError):
            mood_readiness(None)
        with self.assertRaises(ValueError):
            mood_readiness([None])
        with self.assertRaises(ValueError):
            mood_readiness([_citizen()], items_created=-1)
        with self.assertRaises(ValueError):
            mood_readiness([_citizen()], revealed_tiles="many")
        with self.assertRaises(ValueError):
            mood_readiness([_citizen()], artifacts={})

    def test_summarize_artifacts(self):
        with self.assertRaises(ValueError):
            summarize_artifacts(None)
        with self.assertRaises(ValueError):
            summarize_artifacts([{"creator_id": 1}])
        with self.assertRaises(ValueError):
            summarize_artifacts([{"name": "", "creator_id": 1}])
        with self.assertRaises(ValueError):
            summarize_artifacts([{"name": "A", "value": "rich"}])

    def test_detect_new_artifacts(self):
        with self.assertRaises(ValueError):
            detect_new_artifacts(None, [])
        with self.assertRaises(ValueError):
            detect_new_artifacts([], [{}])

    def test_assess_mood_outcome(self):
        with self.assertRaises(ValueError):
            assess_mood_outcome(None)
        with self.assertRaises(ValueError):
            assess_mood_outcome({"name": "Urist"})
        with self.assertRaises(ValueError):
            assess_mood_outcome(detect_moods([_moody()])[0],
                                notes_text=[42])
        with self.assertRaises(ValueError):
            assess_mood_outcome(detect_moods([_moody()])[0],
                                reports="not a list")
        # Malformed report ENTRIES never raise (skipped); only a
        # non-list reports argument raises.
        res = assess_mood_outcome(detect_moods([_moody()])[0],
                                  citizens=[_citizen()], reports=[42])
        self.assertEqual(res["status"], "unknown")

    def test_mood_snapshot_lines(self):
        with self.assertRaises(ValueError):
            mood_snapshot_lines(None)
        with self.assertRaises(ValueError):
            mood_snapshot_lines({"units": {}}, limit=0)
        with self.assertRaises(ValueError):
            mood_snapshot_lines({"units": {}}, ticks_idle=[])

    def test_mood_event(self):
        with self.assertRaises(ValueError):
            mood_event(None, [])
        with self.assertRaises(ValueError):
            mood_event([], [None])
        with self.assertRaises(ValueError):
            mood_event([], [], tick="soon")

    def test_parse_mood_probe(self):
        for bad in (None, {}, "x", [], {"probe": "unit", "ok": True,
                                        "active": False},
                    {"probe": "mood", "ok": False, "active": False,
                     "error": "boom"},
                    {"probe": "mood", "ok": True, "active": "yes"},
                    {"probe": "mood", "ok": True, "active": True},
                    {"probe": "mood", "ok": True, "active": True,
                     "dwarf_id": 1, "mood": 0, "mood_name": "",
                     "demands": []},
                    {"probe": "mood", "ok": True, "active": True,
                     "dwarf_id": 1, "mood": 0, "mood_name": "Fey",
                     "demands": None},
                    {"probe": "mood", "ok": True, "active": True,
                     "dwarf_id": 1, "mood": 0, "mood_name": "Fey",
                     "demands": [{"item_type": "BAR"}]},
                    {"probe": "mood", "ok": True, "active": True,
                     "dwarf_id": 1, "mood": 0, "mood_name": "Fey",
                     "demands": [{"item_type": "BAR", "quantity": 0}]},
                    {"probe": "mood", "ok": True, "active": True,
                     "dwarf_id": 1, "mood": 0, "mood_name": "Fey",
                     "demands": [{"item_type": "BAR", "quantity": 1,
                                  "flags1": "x"}]},
                    {"probe": "mood", "ok": True, "active": True,
                     "dwarf_id": 1, "mood": 0, "mood_name": "Fey",
                     "demands": [{"item_type": "BAR", "quantity": 1}],
                     "claimed_workshop": {"type": "Workshop"}},
                    ):
            with self.assertRaises(ValueError, msg=repr(bad)):
                parse_mood_probe(bad)

    def test_demand_label(self):
        for bad in (None, {}, {"item_type": ""},
                    {"item_type": "BAR"},
                    {"item_type": "BAR", "quantity": 0},
                    {"item_type": "BAR", "quantity": 1,
                     "material": 7}):
            with self.assertRaises(ValueError, msg=repr(bad)):
                demand_label(bad)


def _probe(**over):
    rec = {
        "ok": True, "probe": "mood", "active": True,
        "dwarf_id": 1, "name": "Urist McTest", "mood": 0,
        "mood_name": "Fey",
        "job_type": "StrangeMoodMason", "job_id": 77,
        "job_pos": [10, 20, 130],
        "claimed_workshop": {"id": 5, "type": "Workshop",
                             "subtype": "Masons",
                             "center": [10, 20, 130]},
        "demands": [
            {"item_type": "BOULDER", "item_subtype": -1,
             "material": None, "quantity": 3,
             "flags1": 0, "flags2": 0, "flags3": 0},
            {"item_type": "BAR", "item_subtype": -1,
             "material": "INORGANIC:IRON", "quantity": 1,
             "flags1": 0, "flags2": 0, "flags3": 0},
        ],
    }
    rec.update(over)
    return rec


class TestDemandLabel(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(
            demand_label({"item_type": "BAR",
                          "material": "INORGANIC:IRON", "quantity": 3}),
            "3 iron bars")
        self.assertEqual(
            demand_label({"item_type": "BAR",
                          "material": "INORGANIC:IRON", "quantity": 1}),
            "1 iron bar")
        self.assertEqual(
            demand_label({"item_type": "WOOD",
                          "material": "WOOD:OAK", "quantity": 2}),
            "2 oak logs")
        self.assertEqual(
            demand_label({"item_type": "ROUGH", "material": None,
                          "quantity": 1}),
            "1 rough gem")
        self.assertEqual(
            demand_label({"item_type": "SKIN_TANNED", "material": None,
                          "quantity": 4}),
            "4 leather")
        # Unknown item type: lowercased name, never a guessed noun.
        self.assertEqual(
            demand_label({"item_type": "WHATEVER", "material": None,
                          "quantity": 2}),
            "2 whatever")
        # Plant material names the plant, not the DRINK material.
        self.assertEqual(
            demand_label({"item_type": "PLANT",
                          "material": "PLANT_MAT:MUSHROOM_HELMET_PLUMP"
                                      ":DRINK",
                          "quantity": 1}),
            "1 mushroom helmet plump plant")


class TestParseMoodProbe(unittest.TestCase):
    def test_active_probe(self):
        out = parse_mood_probe(_probe())
        self.assertTrue(out["active"])
        self.assertEqual(out["dwarf_id"], 1)
        self.assertEqual(out["mood_name"], "Fey")
        self.assertEqual(out["job_type"], "StrangeMoodMason")
        self.assertEqual(out["job_pos"], [10, 20, 130])
        self.assertEqual(out["claimed_workshop"]["subtype"], "Masons")
        self.assertEqual(len(out["demands"]), 2)
        self.assertEqual(out["demands"][0]["label"], "3 boulders")
        self.assertEqual(out["demands"][1]["label"], "1 iron bar")
        self.assertEqual(out["demands"][1]["material"],
                         "INORGANIC:IRON")

    def test_inactive_probe(self):
        out = parse_mood_probe({"ok": True, "probe": "mood",
                                "active": False})
        self.assertEqual(out, {"active": False, "dwarf_id": None,
                               "name": "", "mood_name": "none"})

    def test_inactive_probe_names_the_dwarf(self):
        out = parse_mood_probe({"ok": True, "probe": "mood",
                                "active": False, "dwarf_id": 1,
                                "name": "Urist", "mood_name": "none"})
        self.assertEqual(out["dwarf_id"], 1)
        self.assertEqual(out["name"], "Urist")

    def test_no_claimed_workshop_is_none_not_a_guess(self):
        out = parse_mood_probe(_probe(claimed_workshop=None))
        self.assertIsNone(out["claimed_workshop"])

    def test_no_job_yet_is_announced(self):
        out = parse_mood_probe(_probe(job_type=None, job_id=None,
                                      job_pos=None, demands=[]))
        self.assertIsNone(out["job_type"])
        self.assertEqual(out["demands"], [])


class TestWorkshopSubtypeToKind(unittest.TestCase):
    def test_every_moodable_skill_subtype_has_a_kind(self):
        for skill, target in MOODABLE_SKILL_TO_WORKSHOP.items():
            self.assertIn(target["subtype"],
                          WORKSHOP_SUBTYPE_TO_KIND,
                          msg=skill)

    def test_every_mood_job_subtype_has_a_kind(self):
        for job, target in MOOD_JOB_TO_WORKSHOP.items():
            if target is None:
                continue
            if "options" in target:
                for opt in target["options"]:
                    self.assertIn(opt["subtype"],
                                  WORKSHOP_SUBTYPE_TO_KIND, msg=job)
            else:
                self.assertIn(target["subtype"],
                              WORKSHOP_SUBTYPE_TO_KIND, msg=job)

    def test_every_kind_exists_in_the_workshop_catalog(self):
        # The planner builds through build_workshop: a kind with no
        # catalog entry would fail at execution time, not at plan
        # time. The catalog's type/subtype must match the mood
        # module's (a Furnace kind must stay a Furnace).
        from dfagent_harness.actions import WORKSHOP_CATALOG
        for subtype, kind in WORKSHOP_SUBTYPE_TO_KIND.items():
            self.assertIn(kind, WORKSHOP_CATALOG, msg=subtype)
            spec = WORKSHOP_CATALOG[kind]
            self.assertEqual(spec["subtype"], subtype, msg=kind)

    def test_plan_build_step_carries_the_kind(self):
        mood = detect_moods([_citizen(
            mood=0, mood_name="Fey", job=None,
            skills=[{"skill": "MASONRY", "rating_num": 5}])])[0]
        plan = plan_mood_response(mood, buildings=[])
        build = [s for s in plan["steps"]
                 if s["action"] == "build_workshop"]
        self.assertEqual(len(build), 1)
        self.assertEqual(build[0]["kind"], "mason")
        self.assertEqual(build[0]["subtype"], "Masons")


class TestIsInsane(unittest.TestCase):
    """LP-21 shared helper (lp21-shared-helper): moods.is_insane
    is the ONE canonical insane check — the seven per-module
    copies are deleted, and every module's local name IS this
    function (see TestCanonicalIdentity). The semantics are the
    ones all seven copies shared: mood int 5/6/7 OR mood_name
    in the exact title-case insane names, fail-open on an
    unreadable mood."""

    def test_mood_ids(self):
        for mood in (5, 6, 7):
            self.assertTrue(is_insane({"mood": mood}), f"{mood}")
        for mood in (-1, 0, 1, 2, 3, 4, 8, 100):
            self.assertFalse(is_insane({"mood": mood}), f"{mood}")

    def test_mood_names(self):
        for name in ("Melancholy", "Raving", "Berserk"):
            self.assertTrue(is_insane({"mood_name": name}), name)
        for name in ("Fey", "Secretive", "none", "", "Raving "):
            self.assertFalse(is_insane({"mood_name": name}), name)

    def test_name_match_is_exact_title_case(self):
        # Deliberately NOT case-insensitive: detect_moods matches
        # mood_name case-insensitively (the collect's spelling
        # varies there), but the LP-21 rule the seven copies
        # shared matched the exact title-case names — and the
        # collect emits title-case. A lowercase "raving" reads
        # sane here, exactly as it did in every copy.
        self.assertFalse(is_insane({"mood_name": "raving"}))
        self.assertFalse(is_insane({"mood_name": "BERSERK"}))
        self.assertFalse(is_insane({"mood_name": " Raving"}))

    def test_malformed_mood_reads_sane(self):
        for bad in ({"mood": "Berserk"}, {"mood": True},
                    {"mood": 6.0}, {"mood_name": 6},
                    {"mood_name": None}, {}):
            self.assertFalse(is_insane(bad), f"{bad!r}")

    def test_non_dict_reads_sane_never_raises(self):
        for bad in (None, "Logem", 6, ["Raving"], True):
            self.assertFalse(is_insane(bad), f"{bad!r}")

    def test_id_and_name_disagree_still_insane(self):
        # Either labelling counts, even when they disagree (the
        # collect never produces this — both come from one
        # df.mood_type — but a half-labelled record must not
        # slip through).
        self.assertTrue(is_insane({"mood": 5, "mood_name": "Fey"}))
        self.assertTrue(is_insane({"mood": 0, "mood_name": "Raving"}))


class TestInsaneMoodName(unittest.TestCase):
    """moods.insane_mood_name: the label form of is_insane."""

    def test_id_names_the_mood(self):
        self.assertEqual(insane_mood_name({"mood": 5}), "Melancholy")
        self.assertEqual(insane_mood_name({"mood": 6}), "Raving")
        self.assertEqual(insane_mood_name({"mood": 7}), "Berserk")

    def test_name_only(self):
        self.assertEqual(insane_mood_name({"mood_name": "Raving"}),
                         "Raving")

    def test_id_wins_over_name(self):
        # Id-first, matching actions._insane_mood_name (the
        # reader this canonicalises). planner._insane_mood_label
        # and ui._insane_label stay name-first on purpose — the
        # two orders differ only on inconsistent records, which
        # the collect never produces.
        self.assertEqual(
            insane_mood_name({"mood": 5, "mood_name": "Raving"}),
            "Melancholy")

    def test_sane_and_unreadable_are_none(self):
        for rec in ({"mood": 0}, {"mood_name": "Fey"}, {},
                    {"mood": True}, None, "Logem"):
            self.assertIsNone(insane_mood_name(rec), f"{rec!r}")


class TestCanonicalIdentity(unittest.TestCase):
    """lp21-shared-helper: the local insane names ARE the
    canonical helper — there is no copy left to drift, so the
    VG-49 drift tests are replaced by identity tests."""

    def test_constants(self):
        self.assertEqual(INSANE_MOOD_IDS, frozenset({5, 6, 7}))
        self.assertEqual(INSANE_MOOD_NAMES,
                         frozenset({"Melancholy", "Raving", "Berserk"}))
        self.assertEqual(INSANE_MOOD_ID_TO_NAME,
                         {5: "Melancholy", 6: "Raving", 7: "Berserk"})
        from dfagent_harness.moods import _INSANE_MOOD_IDS
        self.assertIs(_INSANE_MOOD_IDS, INSANE_MOOD_IDS)

    def test_all_seven_aliases_are_the_canonical_helper(self):
        from dfagent_harness import idle, planner, slab, stress
        from dfagent_harness import (stress_relief, suspended_job,
                                     ui)
        self.assertIs(idle._is_insane, is_insane)
        self.assertIs(planner._is_mood_insane, is_insane)
        self.assertIs(slab._is_insane, is_insane)
        self.assertIs(stress._is_insane, is_insane)
        self.assertIs(stress_relief._is_insane, is_insane)
        self.assertIs(suspended_job._is_mood_insane, is_insane)
        self.assertIs(ui._is_insane, is_insane)

    def test_survival_uses_the_canonical_helper(self):
        from dfagent_harness import survival
        self.assertIs(survival._is_mood_insane, is_insane)

    def test_actions_label_reader_is_canonical(self):
        from dfagent_harness import actions
        self.assertIs(actions._insane_mood_name, insane_mood_name)
        self.assertIs(actions._INSANE_MOOD_ID_TO_NAME,
                      INSANE_MOOD_ID_TO_NAME)
        self.assertIs(actions._INSANE_MOOD_NAMES, INSANE_MOOD_NAMES)


if __name__ == "__main__":
    unittest.main()
