"""Offline tests for the LP-26 stress relief (stress_relief.py).

No game needed. Live grounding: Logem Uzolònul, sole citizen,
stress 100000 category 0, CraftObject focus -70330, EatGoodMeal
focus -28132 (coordinator-verified 2026-11-30, tick 158427).
Pinned enum facts: MakeCrafts is live job_type 83 (fixture
position 83 — the fixture's job_types list is indexed by live
value since the 2026-12-04 re-derivation; nulls mark the enum's
gaps and live NONE is -1, with no list index), unit_labors has
STONE_CRAFT, workshop_types has Craftsdwarfs (verified against
tests/fixtures/runtime-enums-0.47.05-r8.json).
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import materials  # noqa: E402
from dfagent_harness.actions import (  # noqa: E402
    CONSTRUCTION_LABOR_BY_ITEM_TYPE,
    JOB_SPECS,
    WORKSHOP_CATALOG,
)
from dfagent_harness.stress_relief import (  # noqa: E402
    CONSTRUCTION_LABOR_BY_MATERIAL,
    CRAFT_JOB,
    CRAFT_NEED,
    CRAFT_WORKSHOP_SUBTYPE,
    MEAL_NEED,
    NEED_FOCUS_DEEP,
    _has_labor,
    cook_step,
    craft_step,
    meal_value_gate,
    worst_need_focus,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"

LOGEM = {
    "id": 5073, "name": "Logem Uzolònul", "profession": "Farmer",
    "stress": {"level": 100000, "category": 0},
    "labors": ["BREWER", "HERBALIST", "MINE", "PLANT"],
    "needs": [
        {"need": "CraftObject", "level": 5, "focus": -70330},
        {"need": "EatGoodMeal", "level": 5, "focus": -28132},
        {"need": "PrayOrMeditate", "level": 10, "focus": -140660},
        {"need": "Socialize", "level": 1, "focus": -6292},
    ],
}


def _citizen(**over):
    c = json.loads(json.dumps(LOGEM))
    c.update(over)
    return c


def _summary(citizens, stone=0, wood=85, buildings=None, jobs=None,
             food_stacks=9, raw_food_stacks=None):
    out = {
        "stone": stone, "wood": wood,
        "buildings": buildings if buildings is not None else [],
        "jobs": jobs if jobs is not None else [],
        "citizen_list": citizens,
        "food_stacks": food_stacks,
    }
    if raw_food_stacks is not None:
        out["raw_food_stacks"] = raw_food_stacks
    return out


def _workshop(bid, subtype):
    return {"id": bid, "type": "Workshop", "subtype": subtype,
            "x1": 90, "y1": 90, "x2": 92, "y2": 92, "z": 174}


class TestPinnedEnums(unittest.TestCase):
    def test_make_craft_indices(self):
        enums = json.loads(
            (FIXTURES / "runtime-enums-0.47.05-r8.json").read_text())
        self.assertEqual(enums["job_types"][83], "MakeCrafts")
        self.assertIn("STONE_CRAFT", enums["unit_labors"])
        self.assertIn("Craftsdwarfs", enums["workshop_types"])
        self.assertEqual(JOB_SPECS["make_craft"]["job_type"], 83)
        self.assertIsNone(JOB_SPECS["make_craft"]["reaction_name"])
        self.assertEqual(JOB_SPECS["make_craft"]["skill"], "STONECRAFT")
        self.assertEqual(WORKSHOP_CATALOG["craftsdwarf"]["subtype"],
                         "Craftsdwarfs")
        self.assertEqual(WORKSHOP_CATALOG["craftsdwarf"]["materials"],
                         ["BOULDER", "WOOD"])
        self.assertEqual(CRAFT_JOB, "make_craft")
        self.assertEqual(CRAFT_WORKSHOP_SUBTYPE, "Craftsdwarfs")

    def test_make_craft_materials(self):
        reqs = materials.JOB_MATERIALS["make_craft"]
        self.assertEqual(len(reqs), 1)
        self.assertEqual(reqs[0]["stock"], "stone_units")
        self.assertEqual(reqs[0]["per_job"], 1)
        # The craftsdwarf's workshop builds from stone OR wood
        # (same shape as the still): covered by either.
        self.assertEqual(
            materials.check_workshop(
                "craftsdwarf", {"stone_units": 1, "wood_units": 0}),
            [])
        self.assertEqual(
            materials.check_workshop(
                "craftsdwarf", {"stone_units": 0, "wood_units": 1}),
            [])
        self.assertNotEqual(
            materials.check_workshop(
                "craftsdwarf", {"stone_units": 0, "wood_units": 0}),
            [])


class TestWorstNeedFocus(unittest.TestCase):
    def test_live_logem_shape(self):
        focus, citizen = worst_need_focus([_citizen()], CRAFT_NEED)
        self.assertEqual(focus, -70330)
        self.assertEqual(citizen["id"], 5073)
        focus, _ = worst_need_focus([_citizen()], MEAL_NEED)
        self.assertEqual(focus, -28132)

    def test_deepest_across_citizens(self):
        mild = _citizen(id=1, needs=[
            {"need": "CraftObject", "level": 1, "focus": -25000}])
        deep = _citizen(id=2, needs=[
            {"need": "CraftObject", "level": 1, "focus": -80000}])
        focus, citizen = worst_need_focus([mild, deep], CRAFT_NEED)
        self.assertEqual((focus, citizen["id"]), (-80000, 2))

    def test_no_such_need_is_none(self):
        self.assertEqual(
            worst_need_focus([_citizen()], "BeWithFamily"), (None, None))
        self.assertEqual(worst_need_focus([], CRAFT_NEED), (None, None))

    def test_malformed_input_table(self):
        cases = [
            (None, CRAFT_NEED),
            ("not a list", CRAFT_NEED),
            ([None], CRAFT_NEED),
            ([{"needs": "not a list"}], CRAFT_NEED),
            ([{"needs": [{"need": "CraftObject"}]}], CRAFT_NEED),
            ([{"needs": [{"need": "CraftObject", "focus": True}]}],
             CRAFT_NEED),
            ([{"needs": [{"need": "CraftObject", "focus": "low"}]}],
             CRAFT_NEED),
            ([{"needs": [{"need": 83, "focus": -99999}]}],
             CRAFT_NEED),
            ([_citizen()], None),
            ([_citizen()], 83),
            ([_citizen()], ""),
        ]
        for citizens, need in cases:
            with self.subTest(citizens=citizens, need=need):
                self.assertEqual(worst_need_focus(citizens, need),
                                 (None, None))

    def test_skip_insane_returns_neediest_sane(self):
        # Live S2 2026-12-05: Udib Kinrigòth, Melancholy (mood
        # 5, live world.db unit_history), CraftObject focus
        # -130735 (audit #12 record) — the deepest need, on a
        # dwarf no toggle can ever land on. Default query still
        # returns him (callers that only read the need are
        # unchanged); skip_insane returns the neediest dwarf
        # who can hold a labor.
        udib = _citizen(id=13521, name="Udib Kinrigòth", mood=5,
                        mood_name="Melancholy", needs=[
                            {"need": "CraftObject", "level": 5,
                             "focus": -130735}])
        sane = _citizen(id=2, name="Cog Melbilatöl",
                        labors=["BREWER"], needs=[
                            {"need": "CraftObject", "level": 5,
                             "focus": -25000}])
        focus, citizen = worst_need_focus([udib, sane], CRAFT_NEED)
        self.assertEqual((focus, citizen["id"]), (-130735, 13521))
        focus, citizen = worst_need_focus(
            [udib, sane], CRAFT_NEED, skip_insane=True)
        self.assertEqual((focus, citizen["id"]), (-25000, 2))

    def test_skip_insane_all_insane_is_none(self):
        udib = _citizen(id=13521, name="Udib Kinrigòth", mood=5,
                        mood_name="Melancholy", needs=[
                            {"need": "CraftObject", "level": 5,
                             "focus": -130735}])
        self.assertEqual(
            worst_need_focus([udib], CRAFT_NEED, skip_insane=True),
            (None, None))

    def test_skip_insane_mood_name_only_counts(self):
        # The collect labels the mood both ways; a record with
        # only the name still counts as insane.
        raving = _citizen(id=3, mood_name="Raving", needs=[
            {"need": "CraftObject", "level": 5, "focus": -90000}])
        sane = _citizen(id=2, labors=["BREWER"], needs=[
            {"need": "CraftObject", "level": 5, "focus": -25000}])
        focus, citizen = worst_need_focus(
            [raving, sane], CRAFT_NEED, skip_insane=True)
        self.assertEqual((focus, citizen["id"]), (-25000, 2))

    def test_skip_insane_malformed_mood_reads_sane(self):
        # A missing or malformed mood never silently drops a
        # dwarf from relief (planner._is_mood_insane, same
        # fail-open).
        odd = _citizen(id=3, mood="Melancholy", needs=[
            {"need": "CraftObject", "level": 5, "focus": -90000}])
        focus, citizen = worst_need_focus(
            [odd], CRAFT_NEED, skip_insane=True)
        self.assertEqual((focus, citizen["id"]), (-90000, 3))


class TestCraftStep(unittest.TestCase):
    def test_enables_carpenter_before_wood_build(self):
        # VG-33, retained under VG-55: live fort shape — stone 0,
        # wood 85, Logem holding neither CARPENTER nor MASON.
        # The construction-labor toggle is the build step for
        # this tick, not the build (VG-55: the toggle is NOT
        # required to build — no labor gates ConstructBuilding
        # uptake — it is retained as a sequencing step so the
        # live-proved relief flow is not rewired). Only the
        # construction labor is toggled (not STONE_CRAFT, not
        # general candidacy).
        step = craft_step(_summary([_citizen()]),
                          [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 5073, "labor": "CARPENTER",
                          "on": True})
        self.assertEqual(step["goal_key"], "labor:CARPENTER:5073")

    def test_builds_workshop_from_wood_when_carpenter_held(self):
        carpenter = _citizen(labors=["BREWER", "CARPENTER"])
        step = craft_step(_summary([carpenter]),
                          [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "build_workshop")
        self.assertEqual(step["kwargs"]["kind"], "craftsdwarf")
        self.assertEqual(step["kwargs"]["pos"], [97, 96, 175])
        self.assertEqual(step["goal_key"], "needs:craft:workshop")

    def test_enables_mason_before_stone_build(self):
        # Stone-first, like the catalog: surplus stone on hand
        # (20u, above the 12u reserve floor — stone-supply)
        # means the build uses stone, so the construction
        # labor is MASON.
        step = craft_step(_summary([_citizen()], stone=20),
                          [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 5073, "labor": "MASON",
                          "on": True})
        self.assertEqual(step["goal_key"], "labor:MASON:5073")

    def test_builds_workshop_from_stone_when_mason_held(self):
        mason = _citizen(labors=["BREWER", "MASON"])
        step = craft_step(_summary([mason], stone=20),
                          [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "build_workshop")
        self.assertEqual(step["kwargs"]["kind"], "craftsdwarf")
        self.assertEqual(step["goal_key"], "needs:craft:workshop")

    def test_construction_labor_map_agrees_with_actions(self):
        # The planner-side map (keyed by the material name the
        # step picks) and the action-side map (keyed by
        # df.item_type) must say the same thing, or the relief
        # rule would enable a labor the build does not use.
        self.assertEqual(CONSTRUCTION_LABOR_BY_MATERIAL,
                         {"stone": "MASON", "wood": "CARPENTER"})
        self.assertEqual(CONSTRUCTION_LABOR_BY_ITEM_TYPE,
                         {"BOULDER": "MASON", "WOOD": "CARPENTER"})
        self.assertEqual(
            CONSTRUCTION_LABOR_BY_MATERIAL["stone"],
            CONSTRUCTION_LABOR_BY_ITEM_TYPE["BOULDER"])
        self.assertEqual(
            CONSTRUCTION_LABOR_BY_MATERIAL["wood"],
            CONSTRUCTION_LABOR_BY_ITEM_TYPE["WOOD"])
        enums = json.loads(
            (FIXTURES / "runtime-enums-0.47.05-r8.json").read_text())
        for labor in CONSTRUCTION_LABOR_BY_MATERIAL.values():
            self.assertIn(labor, enums["unit_labors"])

    def test_no_build_without_material_or_site(self):
        self.assertIsNone(craft_step(
            _summary([_citizen()], stone=0, wood=0), [(97, 96, 175)]))
        self.assertIsNone(craft_step(_summary([_citizen()]), []))
        self.assertIsNone(craft_step(_summary([_citizen()]), None))

    def test_enables_relief_labor_on_breaking_dwarf(self):
        # STRESS.md §2.5 exception: Logem is category 0 and the
        # exclusion would make the rule dead code — the labor IS
        # the relief, so he is the candidate.
        step = craft_step(
            _summary([_citizen()],
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 5073, "labor": "WOOD_CRAFT",
                          "on": True})
        self.assertEqual(step["goal_key"], "labor:WOOD_CRAFT:5073")

    def test_queues_craft_when_workshop_and_labor(self):
        crafter = _citizen(labors=["BREWER", "STONE_CRAFT"])
        step = craft_step(
            _summary([crafter], stone=20,
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "queue_job")
        self.assertEqual(step["kwargs"],
                         {"building_id": 21, "job": "make_craft",
                          "count": 1})
        self.assertEqual(step["goal_key"], "needs:craft")

    def test_no_spam_while_craft_queued(self):
        crafter = _citizen(labors=["BREWER", "STONE_CRAFT"])
        jobs = [{"id": 99, "type": "MakeCrafts",
                 "job_type": 83, "pos": [91, 91, 174]}]
        self.assertIsNone(craft_step(
            _summary([crafter], stone=20,
                     buildings=[_workshop(21, "Craftsdwarfs")],
                     jobs=jobs),
            [(97, 96, 175)]))

    def test_no_queue_without_stone_or_wood(self):
        # LP-26 stress fix: the queue gates on stone >= 1 OR
        # wood >= 1 — with neither on hand it stays silent.
        crafter = _citizen(labors=["BREWER", "STONE_CRAFT"])
        self.assertIsNone(craft_step(
            _summary([crafter], stone=0, wood=0,
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)]))

    def test_queues_craft_on_wood_without_stone(self):
        # LP-26 stress fix: the live fort has stone 0 / wood 85
        # — the queue fires on wood, and the decision names the
        # material on hand (the bare job carries none; which one
        # the dwarf takes is the live claimability check). The
        # crafter holds WOOD_CRAFT: without the matched labor
        # the toggle fires first instead (audit #12).
        crafter = _citizen(
            labors=["BREWER", "STONE_CRAFT", "WOOD_CRAFT"])
        step = craft_step(
            _summary([crafter], stone=0, wood=85,
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "queue_job")
        self.assertEqual(step["kwargs"],
                         {"building_id": 21, "job": "make_craft",
                          "count": 1})
        self.assertIn("wood", step["decision"])
        self.assertIn("wood 85u", step["reason"])

    def test_queues_craft_on_stone_names_stone(self):
        crafter = _citizen(labors=["BREWER", "STONE_CRAFT"])
        step = craft_step(
            _summary([crafter], stone=20, wood=85,
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertIn("stone", step["decision"])
        self.assertIn("stone 20u", step["reason"])

    def test_no_queue_on_unbuilt_workshop(self):
        # VG-34: the workshop stands (stage 0 — its
        # ConstructBuilding job is still pending) but is not built
        # yet. A craft queued on it would sit unworked, and its
        # queued presence would then silence this rule while the
        # workshop is still unbuilt — so the step waits instead.
        crafter = _citizen(labors=["BREWER", "STONE_CRAFT"])
        unbuilt = _workshop(22, "Craftsdwarfs")
        unbuilt["construction_stage"] = 0
        self.assertIsNone(craft_step(
            _summary([crafter], stone=20, buildings=[unbuilt]),
            [(97, 96, 175)]))

    def test_queues_craft_when_workshop_built(self):
        # Stage 1+ (the still precedent: built is stage 3) queues
        # normally; a missing stage (the old summaries) reads as
        # built, as test_queues_craft_when_workshop_and_labor
        # already pins.
        crafter = _citizen(labors=["BREWER", "STONE_CRAFT"])
        built = _workshop(21, "Craftsdwarfs")
        built["construction_stage"] = 3
        step = craft_step(
            _summary([crafter], stone=20, buildings=[built]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "queue_job")

    def test_no_build_when_buildings_section_failed(self):
        # VG-34: a failed buildings collect reads as "no
        # workshop" — ordering a build on unknown state would
        # place a second workshop while one is pending. The step
        # stays silent instead.
        summary = _summary([_citizen()])
        summary["has_buildings"] = False
        self.assertIsNone(craft_step(summary, [(97, 96, 175)]))

    def test_build_when_buildings_section_present(self):
        # The guard above fires only on an explicit False: a
        # present section (or an older summary without the key)
        # builds as before.
        summary = _summary([_citizen()])
        summary["has_buildings"] = True
        step = craft_step(summary, [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")

    def test_silent_when_need_not_deep(self):
        mild = _citizen(needs=[
            {"need": "CraftObject", "level": 1, "focus": -19999}])
        self.assertIsNone(craft_step(_summary([mild]),
                                     [(97, 96, 175)]))
        content = _citizen(needs=[
            {"need": "CraftObject", "level": 1, "focus": 100}])
        self.assertIsNone(craft_step(_summary([content]),
                                     [(97, 96, 175)]))

    def test_threshold_is_inclusive(self):
        edge = _citizen(needs=[
            {"need": "CraftObject", "level": 1,
             "focus": NEED_FOCUS_DEEP}])
        step = craft_step(_summary([edge]), [(97, 96, 175)])
        self.assertIsNotNone(step)

    def test_neediest_lacking_labor_wins_toggle(self):
        mild = _citizen(id=1, labors=["BREWER"], needs=[
            {"need": "CraftObject", "level": 1, "focus": -25000}])
        deep = _citizen(id=2, labors=["BREWER"], needs=[
            {"need": "CraftObject", "level": 1, "focus": -80000}])
        step = craft_step(
            _summary([mild, deep],
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["unit"], 2)

    def test_holder_present_skips_toggle(self):
        holder = _citizen(id=3, labors=["STONE_CRAFT"], needs=[
            {"need": "CraftObject", "level": 1, "focus": -90000}])
        step = craft_step(
            _summary([holder], stone=20,
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        # The holder exists, so no toggle: the queue step fires.
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "queue_job")

    def test_toggle_for_neediest_even_when_holder_present(self):
        # Audit #12, live S2 shape: Udib (deep, lacks the labor)
        # + Cog (holds it, need already met). The old
        # nobody-holds gate queued another craft for Cog; the
        # toggle must fire for Udib instead, so he is eligible
        # to claim the craft.
        needy = _citizen(id=1, labors=["BREWER"], needs=[
            {"need": "CraftObject", "level": 5, "focus": -80000}])
        holder = _citizen(id=2, labors=["STONE_CRAFT"], needs=[
            {"need": "CraftObject", "level": 5, "focus": -1000}])
        step = craft_step(
            _summary([needy, holder], stone=20,
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 1, "labor": "STONE_CRAFT",
                          "on": True})
        self.assertEqual(step["goal_key"], "labor:STONE_CRAFT:1")

    def test_no_toggle_when_neediest_holds_labor(self):
        # The neediest dwarf already holds STONE_CRAFT; another
        # dwarf lacking it must not divert the toggle — the queue
        # fires for the neediest, who can claim it.
        needy = _citizen(id=1, labors=["STONE_CRAFT"], needs=[
            {"need": "CraftObject", "level": 5, "focus": -80000}])
        other = _citizen(id=2, labors=["BREWER"], needs=[
            {"need": "CraftObject", "level": 5, "focus": -25000}])
        step = craft_step(
            _summary([needy, other], stone=20,
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "queue_job")
        self.assertEqual(step["goal_key"], "needs:craft")

    def test_toggle_wood_craft_when_stone_empty(self):
        # Audit #12, scratch run 1: stone 0, wood on hand — the
        # queue picks wood, so the relief labor is WOOD_CRAFT,
        # not STONE_CRAFT. The first fix toggled STONE_CRAFT
        # here while the queue picked wood, and the needy dwarf
        # stayed ineligible for the crafts actually queued.
        needy = _citizen(id=1, labors=["BREWER"], needs=[
            {"need": "CraftObject", "level": 5, "focus": -80000}])
        holder = _citizen(
            id=2, labors=["STONE_CRAFT", "WOOD_CRAFT"], needs=[
                {"need": "CraftObject", "level": 5,
                 "focus": -1000}])
        step = craft_step(
            _summary([needy, holder], stone=0,
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 1, "labor": "WOOD_CRAFT",
                          "on": True})
        self.assertEqual(step["goal_key"], "labor:WOOD_CRAFT:1")

    def test_no_toggle_when_neediest_holds_matched_labor(self):
        # Stone 0, wood queue: the neediest holds WOOD_CRAFT
        # (but lacks STONE_CRAFT) — the toggle must not divert
        # to STONE_CRAFT, a labor for crafts that will never be
        # queued; the queue fires for the neediest, who can
        # claim it.
        needy = _citizen(id=1, labors=["WOOD_CRAFT"], needs=[
            {"need": "CraftObject", "level": 5, "focus": -80000}])
        other = _citizen(id=2, labors=["BREWER"], needs=[
            {"need": "CraftObject", "level": 5, "focus": -25000}])
        step = craft_step(
            _summary([needy, other], stone=0,
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "queue_job")
        self.assertEqual(step["goal_key"], "needs:craft")

    def test_malformed_summary_is_none(self):
        for bad in (None, "state", [], {"citizen_list": "nope"}):
            with self.subTest(bad=bad):
                self.assertIsNone(craft_step(bad, [(97, 96, 175)]))

    def test_toggle_skips_insane_neediest_for_sane_dwarf(self):
        # Live S2 2026-12-05, decisions 1713-1726: the toggle
        # fired on Udib Kinrigòth (Melancholy, id 13521) and
        # failed "no such citizen" every time — act_labor.lua
        # resolves against sane-only isCitizen while the
        # citizen list names him. The toggle must land on the
        # neediest sane dwarf lacking the labor instead: the
        # toggle still fires, and the dwarf it names can make
        # the next craft. Udib fixture values are live: id,
        # name, mood 5 Melancholy (world.db unit_history),
        # CraftObject focus -130735 (audit #12 record); the
        # labors list is fixture-shaped, only the missing
        # WOOD_CRAFT is grounded (the live toggle tried to
        # enable it on him).
        udib = _citizen(id=13521, name="Udib Kinrigòth", mood=5,
                        mood_name="Melancholy",
                        labors=["BREWER", "HERBALIST", "MINE",
                                "PLANT"], needs=[
                            {"need": "CraftObject", "level": 5,
                             "focus": -130735}])
        sane = _citizen(id=2, name="Cog Melbilatöl",
                        labors=["BREWER"], needs=[
                            {"need": "CraftObject", "level": 5,
                             "focus": -25000}])
        step = craft_step(
            _summary([udib, sane], stone=0,
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 2, "labor": "WOOD_CRAFT",
                          "on": True})
        self.assertEqual(step["goal_key"], "labor:WOOD_CRAFT:2")
        self.assertIn("Cog Melbilatöl", step["decision"])
        # The reason says why the toggle went to the second
        # dwarf, so the model does not "correct" it back.
        self.assertIn("Udib Kinrigòth", step["reason"])
        self.assertIn("Melancholy", step["reason"])

    def test_toggle_skips_insane_neediest_by_mood_name_only(self):
        raving = _citizen(id=13521, name="Udib Kinrigòth",
                          mood_name="Raving", needs=[
                              {"need": "CraftObject", "level": 5,
                               "focus": -130735}])
        sane = _citizen(id=2, name="Cog Melbilatöl",
                        labors=["BREWER"], needs=[
                            {"need": "CraftObject", "level": 5,
                             "focus": -25000}])
        step = craft_step(
            _summary([raving, sane], stone=0,
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["unit"], 2)

    def test_no_toggle_on_insane_neediest_when_sane_hold_labor(self):
        # The neediest sane dwarf already holds the matched
        # labor: no toggle on anybody — the queue fires for
        # the incumbent, and no decision ever names Udib.
        udib = _citizen(id=13521, name="Udib Kinrigòth", mood=5,
                        mood_name="Melancholy", needs=[
                            {"need": "CraftObject", "level": 5,
                             "focus": -130735}])
        holder = _citizen(id=2, name="Cog Melbilatöl",
                          labors=["BREWER", "WOOD_CRAFT"], needs=[
                              {"need": "CraftObject", "level": 5,
                               "focus": -25000}])
        step = craft_step(
            _summary([udib, holder], stone=0,
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "queue_job")
        self.assertEqual(step["goal_key"], "needs:craft")

    def test_sole_insane_citizen_is_never_toggled(self):
        # LP-21 shape (sole citizen gone insane): the toggle
        # must never name him — the queue step fires instead
        # and the failing toggle never reaches the journal.
        udib = _citizen(id=13521, name="Udib Kinrigòth", mood=5,
                        mood_name="Melancholy", needs=[
                            {"need": "CraftObject", "level": 5,
                             "focus": -130735}])
        step = craft_step(
            _summary([udib], stone=0,
                     buildings=[_workshop(21, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "queue_job")

    def test_construction_toggle_skips_insane_neediest(self):
        # Same bug class on the workshop-build path: the
        # CARPENTER toggle before a wood build must go to the
        # neediest sane dwarf, not the insane neediest.
        udib = _citizen(id=13521, name="Udib Kinrigòth", mood=5,
                        mood_name="Melancholy", needs=[
                            {"need": "CraftObject", "level": 5,
                             "focus": -130735}])
        sane = _citizen(id=2, name="Cog Melbilatöl",
                        labors=["BREWER"], needs=[
                            {"need": "CraftObject", "level": 5,
                             "focus": -25000}])
        step = craft_step(
            _summary([udib, sane], stone=0, buildings=[]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 2, "labor": "CARPENTER",
                          "on": True})
        self.assertEqual(step["goal_key"], "labor:CARPENTER:2")


class TestCookStep(unittest.TestCase):
    def test_enables_cook_on_breaking_dwarf(self):
        step = cook_step(_summary(
            [_citizen()], buildings=[_workshop(12, "Kitchen")]))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 5073, "labor": "COOK", "on": True})
        self.assertEqual(step["goal_key"], "labor:COOK:5073")

    def test_queues_meal_when_kitchen_and_cook(self):
        cook = _citizen(labors=["BREWER", "COOK"])
        step = cook_step(_summary(
            [cook], buildings=[_workshop(12, "Kitchen")]))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "manager_order_create")
        self.assertEqual(step["kwargs"],
                         {"job_type": "PrepareMeal", "amount": 2})
        # Shared with the survival cook rules: same action,
        # same building, same cause on failure.
        self.assertEqual(step["goal_key"], "food:cook")

    def test_orders_meal_with_one_edible_raw_stack(self):
        # Live 2026-12-04: a manager-order meal consumes one
        # raw food stack, not two — the relief step fires on a
        # single stack, capped at what is on hand.
        cook = _citizen(labors=["BREWER", "COOK"])
        step = cook_step(_summary(
            [cook], buildings=[_workshop(12, "Kitchen")],
            food_stacks=1, raw_food_stacks=1))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "manager_order_create")
        self.assertEqual(step["kwargs"],
                         {"job_type": "PrepareMeal", "amount": 1})

    def test_meals_do_not_count(self):
        # food_stacks counts prepared meals: 7 food stacks with
        # 0 raw food stacks is nothing to cook.
        cook = _citizen(labors=["BREWER", "COOK"])
        self.assertIsNone(cook_step(_summary(
            [cook], buildings=[_workshop(12, "Kitchen")],
            food_stacks=7, raw_food_stacks=0)))

    def test_held_when_no_manager(self):
        # With no manager appointed the order would sit
        # unvalidated: the step holds (the planner appoints one
        # on the same tick) instead of ordering.
        cook = _citizen(labors=["BREWER", "COOK"])
        self.assertIsNone(cook_step(
            _summary([cook], buildings=[_workshop(12, "Kitchen")]),
            manager=False))

    def test_silent_when_order_pending(self):
        # A pending PrepareMeal order is a meal already in
        # flight: no second order on the same tick.
        cook = _citizen(labors=["BREWER", "COOK"])
        summary = _summary(
            [cook], buildings=[_workshop(12, "Kitchen")])
        summary["manager_orders"] = [
            {"job_type_name": "PrepareMeal", "amount_left": 1,
             "amount_total": 1, "id": 3}]
        self.assertIsNone(cook_step(summary))

    def test_builds_kitchen_from_wood_when_carpenter_held(self):
        # LP-26 stress fix: the meal route owns the kitchen build
        # while the need is deeply unmet — stone 0 / wood 85
        # builds from wood (the live fort's shape).
        carpenter = _citizen(labors=["BREWER", "CARPENTER"])
        step = cook_step(_summary([carpenter], stone=0, wood=85),
                         [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "build_workshop")
        self.assertEqual(step["kwargs"],
                         {"kind": "kitchen", "pos": [97, 96, 175]})
        self.assertEqual(step["goal_key"], "needs:meal:kitchen")
        self.assertIn("wood 85u", step["reason"])

    def test_builds_kitchen_from_stone_when_mason_held(self):
        mason = _citizen(labors=["BREWER", "MASON"])
        step = cook_step(_summary([mason], stone=3, wood=85),
                         [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "build_workshop")
        self.assertEqual(step["kwargs"],
                         {"kind": "kitchen", "pos": [97, 96, 175]})
        self.assertIn("stone 3u", step["reason"])

    def test_enables_carpenter_before_wood_kitchen_build(self):
        # VG-33, meal side, retained under VG-55: nobody holds
        # CARPENTER, so the toggle is the step (the toggle is a
        # sequencing step, not a requirement — no labor gates
        # ConstructBuilding uptake).
        step = cook_step(_summary([_citizen()], stone=0, wood=85),
                         [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 5073, "labor": "CARPENTER",
                          "on": True})
        self.assertEqual(step["goal_key"], "labor:CARPENTER:5073")

    def test_enables_mason_before_stone_kitchen_build(self):
        step = cook_step(_summary([_citizen()], stone=3, wood=0),
                         [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["labor"], "MASON")

    def test_no_kitchen_build_without_site(self):
        # No workshop site: the build cannot be placed, so the
        # step stays silent (it does not guess coordinates).
        self.assertIsNone(cook_step(_summary([_citizen()]), []))
        self.assertIsNone(cook_step(_summary([_citizen()])))
        self.assertIsNone(cook_step(_summary([_citizen()]), None))

    def test_no_kitchen_build_without_material(self):
        carpenter = _citizen(labors=["BREWER", "CARPENTER"])
        self.assertIsNone(cook_step(
            _summary([carpenter], stone=0, wood=0),
            [(97, 96, 175)]))

    def test_no_kitchen_build_when_buildings_section_failed(self):
        # VG-34, meal side: a failed buildings collect reads as
        # "no kitchen" — ordering a build on unknown state would
        # place a second kitchen while one is pending.
        summary = _summary([_citizen()])
        summary["has_buildings"] = False
        self.assertIsNone(cook_step(summary, [(97, 96, 175)]))

    def test_kitchen_materials(self):
        # The kitchen builds from stone OR wood (same shape as
        # the still): covered by either.
        self.assertEqual(WORKSHOP_CATALOG["kitchen"]["materials"],
                         ["BOULDER", "WOOD"])
        self.assertEqual(
            materials.check_workshop(
                "kitchen", {"stone_units": 1, "wood_units": 0}),
            [])
        self.assertEqual(
            materials.check_workshop(
                "kitchen", {"stone_units": 0, "wood_units": 1}),
            [])
        self.assertNotEqual(
            materials.check_workshop(
                "kitchen", {"stone_units": 0, "wood_units": 0}),
            [])
        cook = _citizen(labors=["BREWER", "COOK"])
        jobs = [{"id": 99, "type": "PrepareMeal",
                 "job_type": 115, "pos": [91, 91, 174]}]
        self.assertIsNone(cook_step(_summary(
            [cook], buildings=[_workshop(12, "Kitchen")],
            jobs=jobs)))

    def test_needs_one_food_stack(self):
        # Live 2026-12-04: a manager-order meal consumes one
        # food stack, not two.
        cook = _citizen(labors=["BREWER", "COOK"])
        self.assertIsNone(cook_step(_summary(
            [cook], buildings=[_workshop(12, "Kitchen")],
            food_stacks=0)))
        step = cook_step(_summary(
            [cook], buildings=[_workshop(12, "Kitchen")],
            food_stacks=1))
        self.assertIsNotNone(step)

    def test_silent_when_need_not_deep(self):
        mild = _citizen(needs=[
            {"need": "EatGoodMeal", "level": 1, "focus": -19999}])
        self.assertIsNone(cook_step(_summary(
            [mild], buildings=[_workshop(12, "Kitchen")])))

    def test_malformed_summary_is_none(self):
        for bad in (None, "state", [], {"citizen_list": "nope"}):
            with self.subTest(bad=bad):
                self.assertIsNone(cook_step(bad))

    def test_cook_toggle_skips_insane_neediest(self):
        # Same bug class as the craft toggle: the COOK toggle
        # must land on the neediest sane dwarf, never on the
        # insane neediest (act_labor.lua would refuse him).
        udib = _citizen(id=13521, name="Udib Kinrigòth", mood=5,
                        mood_name="Melancholy", needs=[
                            {"need": "EatGoodMeal", "level": 5,
                             "focus": -80000}])
        sane = _citizen(id=2, name="Cog Melbilatöl",
                        labors=["BREWER"], needs=[
                            {"need": "EatGoodMeal", "level": 5,
                             "focus": -25000}])
        step = cook_step(_summary(
            [udib, sane], buildings=[_workshop(12, "Kitchen")]))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 2, "labor": "COOK", "on": True})
        self.assertEqual(step["goal_key"], "labor:COOK:2")


class TestHasLaborInsane(unittest.TestCase):
    """_has_labor skips insane holders (LP-21): an insane COOK /
    construction holder must not count as hands for relief.

    Fixture grounding: Logem Uzolònul, id 5073, mood 6
    mood_name "Raving", stress 100000/category 0, labors
    BREWER/HERBALIST/MINE/PLANT — live on the 129 fort
    (holder-counts PROOF). The COOK / MASON / CARPENTER token
    added to his record is the only staged field (a plain enum
    value; mood/id/name/stress are the live ones). The sane
    citizen is the clean-base live record 5407 äs Oslanlumash
    (holder-counts PROOF); his need focuses are fixture-shaped,
    as in the other tests in this file.
    """

    def _raving_logem(self, labor):
        return _citizen(mood=6, mood_name="Raving",
                        labors=["BREWER", "HERBALIST", "MINE",
                                "PLANT", labor])

    def _sane(self, cid=5407, name="äs Oslanlumash", labors=None,
              need="CraftObject", focus=-25000):
        # Live clean-base record: stress level 286, category 3
        # (lp26-vg49-relief live-proof log) — an able holder.
        return _citizen(id=cid, name=name,
                        stress={"level": 286, "category": 3},
                        labors=(labors if labors is not None
                                else ["BREWER"]),
                        needs=[{"need": need, "level": 5,
                                "focus": focus}])

    def test_insane_holder_does_not_count(self):
        for labor in ("COOK", "MASON", "CARPENTER"):
            with self.subTest(labor=labor):
                self.assertFalse(_has_labor(
                    [self._raving_logem(labor)], labor))

    def test_sane_holder_counts(self):
        self.assertTrue(_has_labor(
            [self._sane(labors=["BREWER", "COOK"])], "COOK"))
        self.assertTrue(_has_labor(
            [self._sane(labors=["BREWER", "MASON"])], "MASON"))

    def test_insane_plus_sane_counts(self):
        citizens = [self._raving_logem("COOK"),
                    self._sane(labors=["BREWER", "COOK"])]
        self.assertTrue(_has_labor(citizens, "COOK"))

    def test_mood_name_only_insane_does_not_count(self):
        # No mood id, only the name — still insane.
        logem = _citizen(mood_name="Raving",
                         labors=["BREWER", "COOK"])
        self.assertFalse(_has_labor([logem], "COOK"))

    def test_malformed_mood_reads_sane(self):
        # Fail-open, like _is_insane / planner._is_mood_insane:
        # an unreadable mood must never silently drop a dwarf
        # from relief.
        for mood in (True, 6.0, "6"):
            with self.subTest(mood=mood):
                citizen = _citizen(
                    mood=mood, labors=["BREWER", "COOK"],
                    stress={"level": 286, "category": 3})
                self.assertTrue(_has_labor([citizen], "COOK"))

    def test_malformed_input_is_false(self):
        self.assertFalse(_has_labor(None, "COOK"))
        self.assertFalse(_has_labor("nope", "COOK"))
        self.assertFalse(_has_labor(["nope"], "COOK"))
        self.assertFalse(_has_labor(
            [_citizen(labors="COOK")], "COOK"))

    def test_insane_check_is_the_canonical_helper(self):
        """lp21-shared-helper: stress_relief._is_insane IS
        moods.is_insane — the local copy is deleted, so there
        is nothing left to drift (replaces the VG-49 drift
        test). A drift here would hand the relief toggle gate
        to a dwarf who takes no orders."""
        from dfagent_harness import moods
        from dfagent_harness import stress_relief

        self.assertIs(stress_relief._is_insane, moods.is_insane)

    def test_craft_construction_toggle_fires_when_only_insane_holds_mason(self):
        # The hole, stone build: Logem (Raving) is the only
        # MASON holder, so the old gate read "labor held" and
        # the workshop never got its build toggle. Fixed: the
        # toggle fires on the sane dwarf lacking MASON.
        citizens = [self._raving_logem("MASON"), self._sane()]
        step = craft_step(
            _summary(citizens, stone=20, wood=0, buildings=[]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 5407, "labor": "MASON",
                          "on": True})
        self.assertEqual(step["goal_key"], "labor:MASON:5407")

    def test_craft_construction_toggle_fires_when_only_insane_holds_carpenter(self):
        # Same hole, wood build.
        citizens = [self._raving_logem("CARPENTER"), self._sane()]
        step = craft_step(
            _summary(citizens, stone=0, wood=85, buildings=[]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 5407, "labor": "CARPENTER",
                          "on": True})
        self.assertEqual(step["goal_key"], "labor:CARPENTER:5407")

    def test_cook_toggle_fires_when_only_insane_holds_cook(self):
        # The hole, meal side: Logem (Raving) is the only COOK
        # holder, so the old gate read "labor held" and the
        # toggle never fired — the needy dwarf starves while
        # the rule thinks a cook exists. Fixed: the toggle
        # fires on the sane dwarf lacking COOK.
        citizens = [self._raving_logem("COOK"),
                    self._sane(need="EatGoodMeal")]
        step = cook_step(_summary(
            citizens, buildings=[_workshop(12, "Kitchen")]))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 5407, "labor": "COOK",
                          "on": True})
        self.assertEqual(step["goal_key"], "labor:COOK:5407")

    def test_cook_kitchen_build_toggle_fires_when_only_insane_holds_carpenter(self):
        # Same hole on the kitchen-build path: the CARPENTER
        # toggle before a wood kitchen build must fire on the
        # sane dwarf, not read as held by the raving one.
        citizens = [self._raving_logem("CARPENTER"),
                    self._sane(need="EatGoodMeal")]
        step = cook_step(_summary(citizens, stone=0, wood=85),
                         [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 5407, "labor": "CARPENTER",
                          "on": True})
        self.assertEqual(step["goal_key"], "labor:CARPENTER:5407")

    def test_insane_only_holding_cook_is_silent_not_toggled(self):
        # No sane candidate exists: the meal step stays silent
        # instead of toggling the insane holder (the toggle
        # would fail "no such citizen" at execution) — the
        # existing no-candidate behaviour, not a new path.
        step = cook_step(_summary(
            [self._raving_logem("COOK")],
            buildings=[_workshop(12, "Kitchen")]))
        self.assertIsNone(step)

    def test_insane_only_holding_mason_is_silent_not_toggled(self):
        # Same, craft-build path: no sane candidate, no build
        # toggle, no build step — the rule stays silent.
        step = craft_step(
            _summary([self._raving_logem("MASON")], stone=20,
                     wood=0, buildings=[]),
            [(97, 96, 175)])
        self.assertIsNone(step)


class TestHasLaborBreaking(unittest.TestCase):
    """VG-49: a sane category-0 holder does not count as hands
    for relief (he takes no work jobs), an able candidate wins
    the toggle over a breaking one, and the sole-citizen
    breaking holder still falls through to build/order (his
    labor is the only route there is).

    Fixture grounding: Logem 5073 stress 100000/category 0
    (live, file header); äs 5407 stress 286/category 3 (live
    clean base, lp26-vg49-relief log); Zulban 5411 stress
    207/category 3 (same log). Category 1 is the live Fikod
    band (STRESS.md §2.4); its level here is fixture-shaped,
    the category is the field the code reads.
    """

    def _breaking(self, labor):
        return _citizen(labors=["BREWER", labor])

    def _able(self, cid=5407, name="äs Oslanlumash", labors=None,
              need="EatGoodMeal", focus=-25000, category=3,
              level=286):
        return _citizen(
            id=cid, name=name,
            stress={"level": level, "category": category},
            labors=labors if labors is not None else ["BREWER"],
            needs=[{"need": need, "level": 5, "focus": focus}])

    def test_breaking_holder_does_not_count(self):
        for labor in ("COOK", "MASON", "CARPENTER"):
            with self.subTest(labor=labor):
                self.assertFalse(_has_labor(
                    [self._breaking(labor)], labor))

    def test_category_one_holder_counts(self):
        able = self._able(labors=["BREWER", "COOK"], category=1)
        self.assertTrue(_has_labor([able], "COOK"))

    def test_unreadable_stress_holder_does_not_count(self):
        for stress in (None, {}, {"category": "0"},
                       {"category": 9}, {"category": True}):
            with self.subTest(stress=stress):
                cit = self._able(labors=["BREWER", "COOK"])
                cit["stress"] = stress
                self.assertFalse(_has_labor([cit], "COOK"))

    def test_cook_toggle_fires_when_only_breaking_holds_cook(self):
        citizens = [self._breaking("COOK"), self._able()]
        step = cook_step(_summary(
            citizens, buildings=[_workshop(12, "Kitchen")]))
        self.assertIsNotNone(step)
        self.assertEqual(step["kwargs"],
                         {"unit": 5407, "labor": "COOK",
                          "on": True})

    def test_sole_breaking_cook_holder_still_orders_meal(self):
        # Sole citizen: nobody lacking COOK to toggle, his
        # labor is the only route — order, do not go silent.
        step = cook_step(_summary(
            [self._breaking("COOK")],
            buildings=[_workshop(12, "Kitchen")]))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "manager_order_create")

    def test_sole_breaking_mason_holder_still_builds(self):
        step = craft_step(
            _summary([self._breaking("MASON")], stone=20,
                     wood=0, buildings=[]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "build_workshop")

    def test_craft_toggle_redirects_from_breaking_neediest(self):
        # Neediest is Logem (CraftObject -70330, category 0,
        # lacks the craft labor); äs is able with a shallower
        # deep need. The toggle goes to äs, who can claim.
        citizens = [_citizen(),
                    self._able(need="CraftObject", focus=-25000)]
        step = craft_step(
            _summary(citizens, stone=0, wood=85,
                     buildings=[_workshop(9, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["unit"], 5407)
        self.assertIn("breaking point", step["reason"])

    def test_craft_toggle_when_breaking_holds_craft_labor(self):
        # Logem holds WOOD_CRAFT but will not claim; äs able,
        # deep need, lacks it. Toggle äs, do not just queue.
        breaking = _citizen(labors=["BREWER", "WOOD_CRAFT"])
        citizens = [breaking,
                    self._able(need="CraftObject", focus=-25000)]
        step = craft_step(
            _summary(citizens, stone=0, wood=85,
                     buildings=[_workshop(9, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 5407, "labor": "WOOD_CRAFT",
                          "on": True})

    def test_sole_breaking_craft_toggle_stays_on_him(self):
        # LP-26 relief exception: no able candidate, the
        # toggle still lands on the sole breaking dwarf.
        step = craft_step(
            _summary([_citizen()], stone=0, wood=85,
                     buildings=[_workshop(9, "Craftsdwarfs")]),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["unit"], 5073)


class TestMealValueGate(unittest.TestCase):
    """EatGoodMeal value gate (2026-12-14): a meal satisfies
    only over 20☼/unit (live proof/mood-meal-siege: 12☼/unit
    biscuits eaten, focus unmoved; >20☼/unit, -60000 -> +394).
    Fixture values are the live clean-base reads: 7 cookable
    stacks, best superior-quality prediction 17 (plump helmet
    unit 4 / mat 2), no good meal, no valuable stack. Cheese
    predicts 24, elephant meat 29 (live matinfo reads)."""

    def _gated(self, citizens, good=0, valuable=0, best=17,
               unknown=0, **kw):
        summary = _summary(citizens, **kw)
        summary.update({
            "good_meal_units": good,
            "valuable_cookable_stacks": valuable,
            "best_cookable_meal_value": best,
            "cookable_value_unknown_stacks": unknown,
            "cookable_stacks": 7})
        return summary

    def test_gate_states(self):
        self.assertEqual(
            meal_value_gate(self._gated([]))["state"],
            "unsatisfiable")
        self.assertEqual(
            meal_value_gate(
                self._gated([], valuable=2, best=29))["state"],
            "valuable")
        self.assertEqual(
            meal_value_gate(
                self._gated([], good=5, valuable=2))["state"],
            "good_meal_in_stock")
        # Unreadable values never read as valuable.
        self.assertEqual(
            meal_value_gate(
                self._gated([], unknown=7, best=0))["state"],
            "unsatisfiable")

    def test_gate_malformed_is_no_read(self):
        for bad in (None, "state", [], {},
                    {"good_meal_units": 0},
                    {"good_meal_units": True,
                     "valuable_cookable_stacks": 1,
                     "cookable_value_unknown_stacks": 0},
                    {"good_meal_units": 0,
                     "valuable_cookable_stacks": -1,
                     "cookable_value_unknown_stacks": 0},
                    {"good_meal_units": 0,
                     "valuable_cookable_stacks": 1.5,
                     "cookable_value_unknown_stacks": 0}):
            with self.subTest(bad=bad):
                self.assertIsNone(meal_value_gate(bad))
        # A malformed advisory best does not kill the gate.
        summary = self._gated([], valuable=1, best="x")
        self.assertEqual(meal_value_gate(summary)["state"],
                         "valuable")
        self.assertIsNone(
            meal_value_gate(summary)["best_predicted"])

    def test_cheap_only_is_silent_everywhere(self):
        # Kitchen + cook + cheap stacks: no order. No kitchen:
        # no relief build. No cook: no relief toggle. The
        # route does not re-order meals that cannot satisfy.
        cook = _citizen(labors=["BREWER", "COOK"])
        self.assertIsNone(cook_step(self._gated(
            [cook], buildings=[_workshop(12, "Kitchen")])))
        carpenter = _citizen(labors=["BREWER", "CARPENTER"])
        self.assertIsNone(cook_step(
            self._gated([carpenter], stone=0, wood=85),
            [(97, 96, 175)]))
        self.assertIsNone(cook_step(self._gated(
            [_citizen()], buildings=[_workshop(12, "Kitchen")])))

    def test_good_meal_in_stock_is_silent(self):
        cook = _citizen(labors=["BREWER", "COOK"])
        self.assertIsNone(cook_step(self._gated(
            [cook], good=5, valuable=3, best=29,
            buildings=[_workshop(12, "Kitchen")])))

    def test_valuable_order_capped_to_valuable_stacks(self):
        cook = _citizen(labors=["BREWER", "COOK"])
        step = cook_step(self._gated(
            [cook], valuable=1, best=24,
            buildings=[_workshop(12, "Kitchen")]))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "manager_order_create")
        self.assertEqual(step["kwargs"],
                         {"job_type": "PrepareMeal", "amount": 1})
        self.assertIn("1 valuable cookable stack(s)",
                      step["reason"])
        self.assertIn("best predicted meal value 24☼/unit",
                      step["reason"])
        step = cook_step(self._gated(
            [cook], valuable=5, best=29,
            buildings=[_workshop(12, "Kitchen")]))
        self.assertEqual(step["kwargs"]["amount"], 2)

    def test_summary_carries_value_read(self):
        from dfagent_harness.planner import state_summary
        state = {"stocks": {
            "good_meal_units": 0,
            "valuable_cookable_stacks": 2,
            "best_cookable_meal_value": 29,
            "cookable_value_unknown_stacks": 0}}
        summary = state_summary(state)
        self.assertEqual(summary["valuable_cookable_stacks"], 2)
        self.assertEqual(summary["best_cookable_meal_value"], 29)
        # Absent / malformed reads stay unknown, never zero.
        summary = state_summary({"stocks": {
            "good_meal_units": True}})
        self.assertIsNone(summary["good_meal_units"])
        self.assertIsNone(summary["valuable_cookable_stacks"])

    def test_valuable_build_and_toggle_still_fire(self):
        carpenter = _citizen(labors=["BREWER", "CARPENTER"])
        step = cook_step(
            self._gated([carpenter], valuable=2, best=29,
                        stone=0, wood=85),
            [(97, 96, 175)])
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "build_workshop")
        step = cook_step(self._gated(
            [_citizen()], valuable=2, best=29,
            buildings=[_workshop(12, "Kitchen")]))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["labor"], "COOK")


if __name__ == "__main__":
    unittest.main()
