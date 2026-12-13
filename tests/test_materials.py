"""Offline tests for general material awareness (2026-11-27).

No game needed: the requirements table, the shortage checks, the
snapshot Materials section and the suggestion substitution all work
from state dicts. The quantities in the table are verified live
against the game's own reaction table (df.reaction.find, 449
reactions): every MAKE WOODEN * job takes 1 log; brew takes 1
brewable plant + 1 empty barrel and yields 5 drink + 1 seed; a
meal needs 1 food stack (live 2026-12-04, six manager-order
meals — the wiki recipe's "2 distinct food stacks" does not
describe what the game accepts).
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import catalog, materials  # noqa: E402
from dfagent_harness.actions import JOB_SPECS  # noqa: E402
from dfagent_harness.assembler import (  # noqa: E402
    _materials, assemble, suggest)
from dfagent_harness.store import Store  # noqa: E402


def _stocks(**over):
    s = {"drink_units": 35, "food_units": 32, "food_stacks": 12,
         "wood_units": 124, "stone_units": 0, "seeds_units": 35,
         "barrels": 15, "empty_barrels": 3,
         # 48 brewable units in 12 stacks (a realistic shape:
         # harvested plants arrive in multi-unit stacks).
         "brewable_stacks": 12,
         "by_material": [
             # Real plants (type PLANT, STRUCTURAL material, flagged
             # brewable by stocks.lua) — these are the 48 brewable
             # plants. The DRINK entry below is brewed drink (20u):
             # it must NOT count (the old rule matched its :DRINK
             # material and returned the fort's drink count instead
             # of its plants — 2026-11-27, external review C3).
             {"type": "PLANT",
              "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
              "brewable": True, "units": 33},
             {"type": "PLANT",
              "material": "PLANT:POD_SWEET:STRUCTURAL",
              "brewable": True, "units": 15},
             {"type": "DRINK",
              "material": "PLANT:MUSHROOM_HELMET_PLUMP:DRINK",
              "units": 20}]}
    s.update(over)
    return s


def _buildings(**over):
    b = {"list": [
        {"id": 7, "type": "Workshop", "subtype": "Carpenters"},
        {"id": 8, "type": "Workshop", "subtype": "Still"}]}
    b.update(over)
    return b


def _state(**over):
    s = {"status": {"date": "125-04-02", "year": 125,
                    "year_tick": 102635, "paused": True,
                    "focus": "dwarfmode/Default",
                    "population": {"citizens": 7, "animals": 25},
                    "fort_name": "Erushtathtat"},
         "stocks": _stocks(),
         "buildings": _buildings(),
         "items": {"by_type": [{"type": "BED", "units": 0},
                               {"type": "BARREL", "units": 15}]},
         "units": {"citizens": [], "hostiles": [], "wildlife": [],
                   "visitors": [], "livestock": []},
         "jobs": {"list": []},
         "reports": {"announcements": [], "combat": []}}
    s.update(over)
    return s


class TestRequirementsTable(unittest.TestCase):
    def test_every_job_spec_has_materials(self):
        for job in JOB_SPECS:
            self.assertIn(job, materials.JOB_MATERIALS,
                          f"{job} has no materials entry")

    def test_carpenter_jobs_need_one_log(self):
        for job in ("make_bed", "make_table", "make_chair",
                    "make_door", "make_barrel", "make_bucket",
                    "make_bin", "make_chest", "make_cabinet"):
            reqs = materials.JOB_MATERIALS[job]
            self.assertEqual(len(reqs), 1)
            self.assertEqual(reqs[0]["stock"], "wood_units")
            self.assertEqual(reqs[0]["per_job"], 1)

    def test_brew_needs_plant_stack_and_empty_barrel(self):
        # A brew needs 1 brewable plant stack (not just 1 unit —
        # one job consumes one whole stack, DF wiki Still page)
        # plus 1 empty barrel.
        reqs = materials.JOB_MATERIALS["brew"]
        self.assertEqual({r["stock"] for r in reqs},
                         {"brewable_plants", "brewable_stacks",
                          "empty_barrels"})
        for r in reqs:
            self.assertEqual(r["per_job"], 1)

    def test_cook_needs_one_edible_raw_stack(self):
        # Live 2026-12-04: one meal needs 1 raw food stack —
        # NOT food_stacks, which counts prepared meals too.
        reqs = materials.JOB_MATERIALS["cook"]
        self.assertEqual(len(reqs), 1)
        self.assertEqual(reqs[0]["stock"], "cookable_stacks")
        self.assertEqual(reqs[0]["per_job"], 1)
        self.assertEqual(reqs[0]["label"], "1 cookable food stack")


class TestStockCounts(unittest.TestCase):
    def test_brewable_plants_from_by_material(self):
        self.assertEqual(materials.brewable_plants(_stocks()), 48)

    def test_brewable_plants_counts_plants_not_drink(self):
        # C3 (2026-11-27): the old rule (material starts PLANT:
        # and ends :DRINK) matched ONLY brewed drink — it returned
        # the fort's drink count. Plants carry STRUCTURAL; drinks
        # carry DRINK. A DRINK entry must not count, a non-brewable
        # PLANT (dimple cup, brewable False) must not count, and
        # an entry without the flag falls back to its type.
        stocks = {"by_material": [
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 10},
            {"type": "DRINK",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:DRINK",
             "units": 99},
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_CUP_DIMPLE:STRUCTURAL",
             "brewable": False, "units": 7},
            {"type": "PLANT",
             "material": "PLANT:GRASS_TAIL_PIG:STRUCTURAL",
             "units": 3}]}
        self.assertEqual(materials.brewable_plants(stocks), 13)

    def test_brewable_plant_units_per_species(self):
        # Same population as brewable_plants, split per raw id:
        # the Kitchen section annotates each exclusion name with
        # its in-stock units from here, so the figures must sum
        # to the total (12 + 3 = 15 here, with the 99u brewed
        # drink and the 7u non-brewable dimple cup excluded).
        stocks = {"by_material": [
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 10},
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 2},
            {"type": "DRINK",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:DRINK",
             "units": 99},
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_CUP_DIMPLE:STRUCTURAL",
             "brewable": False, "units": 7},
            {"type": "PLANT",
             "material": "PLANT:GRASS_TAIL_PIG:STRUCTURAL",
             "units": 3}]}
        self.assertEqual(materials.brewable_plant_units(stocks),
                         {"MUSHROOM_HELMET_PLUMP": 12,
                          "GRASS_TAIL_PIG": 3})

    def test_brewable_plant_units_malformed_never_raises(self):
        self.assertEqual(materials.brewable_plant_units({}), {})
        self.assertEqual(materials.brewable_plant_units("junk"), {})
        self.assertEqual(materials.brewable_plant_units(
            {"by_material": "junk"}), {})
        self.assertEqual(materials.brewable_plant_units(
            {"by_material": [
                {"type": "PLANT", "material": "PLANT:X",
                 "units": 5},
                {"type": "PLANT",
                 "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
                 "units": "5"},
                None]}), {})

    def test_empty_barrels_falls_back_to_total(self):
        old = _stocks()
        del old["empty_barrels"]
        self.assertEqual(materials.stock_count(old, "empty_barrels"), 15)

    def test_missing_key_is_unknown_not_zero(self):
        self.assertIsNone(materials.stock_count({}, "wood_units"))


class TestCheckJob(unittest.TestCase):
    def test_brew_short_on_plants_names_gather(self):
        short = materials.check_job(
            "brew", _stocks(by_material=[]), count=1,
            buildings=_buildings())
        self.assertEqual(len(short), 1)
        self.assertIn("designate_gather", short[0]["fix"])
        self.assertEqual(short[0]["have"], 0)

    def test_brew_short_on_barrels_names_make_barrel_with_id(self):
        short = materials.check_job(
            "brew", _stocks(empty_barrels=0), count=1,
            buildings=_buildings())
        self.assertEqual(len(short), 1)
        self.assertIn("make_barrel", short[0]["fix"])
        self.assertIn("#7", short[0]["fix"])

    def test_brew_x5_with_3_empty_barrels_is_short(self):
        short = materials.check_job(
            "brew", _stocks(), count=5, buildings=_buildings())
        self.assertEqual(len(short), 1)
        self.assertEqual(short[0]["need"], 5)
        self.assertEqual(short[0]["have"], 3)

    def test_in_flight_count_counts_claimed_brews_only(self):
        # A claimed brew lives on the citizen's current job
        # (units.lua job_type + reaction) — and stays in the
        # world job list until it starts, so this count alone
        # cannot be added to the queued count (see held_count).
        # Bed-making and idle citizens must not count.
        units = {"citizens": [
            {"id": 1, "job": {"job_type": 211,
                              "reaction": "BREW_DRINK_FROM_PLANT"}},
            {"id": 2, "job": {"job_type": 211,
                              "reaction": "MAKE WOODEN BED"}},
            {"id": 3, "job": None},
            {"id": 4, "job": {"type": "CustomReaction"}},
        ]}
        self.assertEqual(
            materials.in_flight_count(
                units, 211, "BREW_DRINK_FROM_PLANT"), 1)
        self.assertEqual(
            materials.in_flight_count(
                units, 211, "MAKE WOODEN BED"), 1)
        self.assertEqual(materials.in_flight_count({}, 211), 0)
        self.assertEqual(materials.in_flight_count(None, 211), 0)

    def test_brews_held_adds_queued_and_in_flight(self):
        state = {
            "jobs": {"list": [
                {"job_type": 211,
                 "reaction": "BREW_DRINK_FROM_PLANT"}]},
            "units": {"citizens": [
                {"id": 1, "job": {"job_type": 211,
                                  "reaction":
                                  "BREW_DRINK_FROM_PLANT_GROWTH"}}]},
        }
        self.assertEqual(materials.brews_held(state), 2)
        self.assertEqual(materials.brews_held({}), 0)
        self.assertEqual(materials.brews_held(None), 0)

    def test_brews_held_counts_claimed_brew_once(self):
        # The double-count shape, live 2026-12-05: 7 brews queued
        # and one of them claimed by a dwarf walking to the still
        # — it is in BOTH lists (queued=7, in-flight=1) with 7
        # real brews. The claimed brew's job id is the same on
        # both sides, so it counts once: held=7, not 8.
        jobs = [{"id": i, "job_type": 211,
                 "reaction": "BREW_DRINK_FROM_PLANT"}
                for i in range(1, 8)]
        state = {
            "jobs": {"list": jobs},
            "units": {"citizens": [
                {"id": 100, "job": {"id": 7, "job_type": 211,
                                    "reaction":
                                    "BREW_DRINK_FROM_PLANT"}}]},
        }
        self.assertEqual(
            materials.queued_count(
                state["jobs"], 211, "BREW_DRINK_FROM_PLANT"), 7)
        self.assertEqual(
            materials.in_flight_count(
                state["units"], 211, "BREW_DRINK_FROM_PLANT"), 1)
        self.assertEqual(materials.brews_held(state), 7)

    def test_brews_held_counts_claimed_brew_once_with_worker_set(self):
        # The same double-count shape with the worker field set
        # on the claimed entry (jobs.lua reports the claiming
        # dwarf's unit id there): the count is by job id, so the
        # worker changes nothing — held=7, not 8, and not 6.
        # Excluding worker != None from the queued side would
        # drop the claimed brew from the queued count while the
        # in-flight side still counts it, so the total would
        # still read 7 here — but only while the worker ref has
        # landed; the under-count it causes elsewhere (a
        # worker-set brew with no citizen carrying it yet) is
        # pinned by test_brews_held_counts_worker_set_queued_brew.
        jobs = [{"id": i, "job_type": 211,
                 "reaction": "BREW_DRINK_FROM_PLANT"}
                for i in range(1, 8)]
        jobs[6]["worker"] = 100
        state = {
            "jobs": {"list": jobs},
            "units": {"citizens": [
                {"id": 100, "job": {"id": 7, "job_type": 211,
                                    "reaction":
                                    "BREW_DRINK_FROM_PLANT"}}]},
        }
        self.assertEqual(
            materials.queued_count(
                state["jobs"], 211, "BREW_DRINK_FROM_PLANT"), 7)
        self.assertEqual(
            materials.in_flight_count(
                state["units"], 211, "BREW_DRINK_FROM_PLANT"), 1)
        self.assertEqual(materials.brews_held(state), 7)

    def test_brews_held_counts_genuinely_queued_brew(self):
        # The same shape with a genuinely queued eighth brew (a
        # different job id, no citizen): it still counts — the
        # fix must never under-count real brews.
        jobs = [{"id": i, "job_type": 211,
                 "reaction": "BREW_DRINK_FROM_PLANT"}
                for i in range(1, 8)]
        state = {
            "jobs": {"list": jobs + [
                {"id": 8, "job_type": 211,
                 "reaction": "BREW_DRINK_FROM_PLANT"}]},
            "units": {"citizens": [
                {"id": 100, "job": {"id": 7, "job_type": 211,
                                    "reaction":
                                    "BREW_DRINK_FROM_PLANT"}}]},
        }
        self.assertEqual(materials.brews_held(state), 8)

    def test_brews_held_counts_claimed_growth_brew_once(self):
        # Same double-count shape for a fruit (GROWTH) brew.
        state = {
            "jobs": {"list": [
                {"id": 9, "job_type": 211,
                 "reaction": "BREW_DRINK_FROM_PLANT_GROWTH"}]},
            "units": {"citizens": [
                {"id": 100, "job": {"id": 9, "job_type": 211,
                                    "reaction":
                                    "BREW_DRINK_FROM_PLANT_GROWTH"}}]},
        }
        self.assertEqual(materials.brews_held(state), 1)

    def test_brews_held_counts_worker_set_queued_brew(self):
        # Why the worker field is NOT the discriminator: a queued
        # brew with a worker set but no citizen carrying it yet
        # (the citizen read has not landed, or the worker field
        # is stale) is a real brew and must count. Excluding
        # worker != None from the queued side would drop it to 0
        # and reopen the duplicate-brew hole.
        state = {
            "jobs": {"list": [
                {"id": 42, "job_type": 211, "worker": 100,
                 "reaction": "BREW_DRINK_FROM_PLANT"}]},
            "units": {"citizens": [{"id": 100, "job": None}]},
        }
        self.assertEqual(materials.brews_held(state), 1)

    def test_held_count_dedupes_by_id_not_worker(self):
        # held_count itself: the same id on both sides counts
        # once whatever the worker field says; a job with no id
        # (an old collect) cannot be deduped and counts on each
        # side it appears on — never an under-count.
        jobs = {"list": [
            {"id": 5, "job_type": 115, "worker": 7},
            {"job_type": 115}]}
        units = {"citizens": [
            {"id": 7, "job": {"id": 5, "job_type": 115,
                             "worker": 7}},
            {"id": 8, "job": {"job_type": 115}}]}
        self.assertEqual(materials.held_count(jobs, units, 115), 3)
        self.assertEqual(materials.held_count({}, None, 115), 0)
        self.assertEqual(materials.held_count(None, {}, 115), 0)
        # A bool is not a job id: it must not dedupe two entries.
        jobs = {"list": [{"id": True, "job_type": 115}]}
        units = {"citizens": [
            {"id": 7, "job": {"id": True, "job_type": 115}}]}
        self.assertEqual(materials.held_count(jobs, units, 115), 2)

    def test_brew_covered_when_stocked(self):
        self.assertEqual(
            materials.check_job("brew", _stocks(), count=3,
                                buildings=_buildings()), [])

    def test_make_bed_short_on_wood_names_chop(self):
        short = materials.check_job(
            "make_bed", _stocks(wood_units=0), count=1)
        self.assertEqual(len(short), 1)
        self.assertIn("designate_chop", short[0]["fix"])

    def test_cook_short_on_stacks(self):
        short = materials.check_job(
            "cook", _stocks(raw_food_stacks=0), count=1)
        self.assertEqual(len(short), 1)
        self.assertEqual(short[0]["need"], 1)
        short3 = materials.check_job(
            "cook", _stocks(raw_food_stacks=1), count=3)
        self.assertEqual(len(short3), 1)
        self.assertEqual(short3[0]["need"], 3)

    def test_cook_covered_by_one_stack(self):
        # Live 2026-12-04: 1 raw food stack covers one meal.
        short = materials.check_job(
            "cook", _stocks(raw_food_stacks=1), count=1)
        self.assertEqual(short, [])

    def test_cook_meals_do_not_count(self):
        # food_stacks counts prepared meals: 7 food stacks with
        # 0 raw food stacks covers no meal.
        short = materials.check_job(
            "cook", _stocks(food_stacks=7, raw_food_stacks=0),
            count=1)
        self.assertEqual(len(short), 1)

    def test_cook_falls_back_to_food_stacks(self):
        # A collect predating raw_food_stacks (2026-12-04) reads
        # the old food_stacks number instead of reading as
        # unknown — the fail-fast still runs.
        short = materials.check_job(
            "cook", {"food_stacks": 0}, count=1)
        self.assertEqual(len(short), 1)
        self.assertEqual(materials.check_job(
            "cook", {"food_stacks": 3}, count=1), [])

    def test_make_craft_covered_by_stone_or_wood(self):
        # LP-26: a craft is stone OR wood (JOB_MATERIAL_ALTERNATIVES).
        self.assertEqual(
            materials.check_job(
                "make_craft", _stocks(stone_units=1, wood_units=0)),
            [])
        self.assertEqual(
            materials.check_job(
                "make_craft", _stocks(stone_units=0, wood_units=1)),
            [])
        # The live fort's shape (stone 0 / wood 85) passes.
        self.assertEqual(
            materials.check_job(
                "make_craft", _stocks(stone_units=0, wood_units=85)),
            [])

    def test_make_craft_short_names_both_materials(self):
        short = materials.check_job(
            "make_craft", _stocks(stone_units=0, wood_units=0))
        self.assertEqual(len(short), 2)
        labels = [row["label"] for row in short]
        self.assertEqual(labels, ["1 stone", "1 wood (log)"])
        self.assertIn("dig", short[0]["fix"])
        self.assertIn("designate_chop", short[1]["fix"])

    def test_make_craft_unknown_stock_covers_nothing(self):
        # A failed collect (no stone/wood keys at all) must not
        # invent material: the job is not covered, and no
        # shortage is proven either (same rule as check_workshop).
        self.assertEqual(
            materials.check_job("make_craft", {}), [])
        # One set unknown (no stone key), the other short: the
        # known shortage is reported (the fix is true — wood
        # would run it).
        short = materials.check_job("make_craft", {"wood_units": 0})
        self.assertEqual(len(short), 1)
        self.assertEqual(short[0]["label"], "1 wood (log)")

    def test_make_craft_already_queued_counts(self):
        short = materials.check_job(
            "make_craft", _stocks(stone_units=1, wood_units=0),
            count=1, already_queued=1)
        self.assertEqual(len(short), 2)


class TestCheckWorkshop(unittest.TestCase):
    def test_still_needs_stone_or_wood(self):
        # Both short: both alternatives reported.
        short = materials.check_workshop(
            "still", _stocks(wood_units=0, stone_units=0))
        self.assertEqual(len(short), 2)
        # Either one covered: no shortage.
        self.assertEqual(
            materials.check_workshop(
                "still", _stocks(wood_units=0, stone_units=5)), [])
        self.assertEqual(
            materials.check_workshop(
                "still", _stocks(wood_units=5, stone_units=0)), [])

    def test_carpenter_needs_wood_only(self):
        short = materials.check_workshop(
            "carpenter", _stocks(wood_units=0))
        self.assertEqual(len(short), 1)
        self.assertIn("chop", short[0]["fix"])


class TestRequirementsForState(unittest.TestCase):
    def test_no_still_and_no_material_names_still_build(self):
        state = _state(
            stocks=_stocks(wood_units=0, stone_units=0),
            buildings=_buildings(list=[
                {"id": 7, "type": "Workshop",
                 "subtype": "Carpenters"}]))
        lines = materials.requirements_for_state(state)
        self.assertTrue(any(l.startswith("Still build:") for l in lines))

    def test_malformed_jobs_list_counts_zero(self):
        # jobs-hardening track, 2026-12-03: queued_count is the
        # shared jobs reader for the attention path
        # (requirements_for_state, brew branch) and the
        # suggestion — a non-list ``list`` raised TypeError
        # there ("'int' object is not iterable") and killed the
        # whole snapshot even after _jobs was hardened. A
        # missing/unreadable section returns 0, per the
        # docstring; a present list still counts.
        for jobs in ({"list": 5}, {"list": {"type": "Mine"}},
                     {"list": "Mine"}, "not a dict", None):
            self.assertEqual(
                materials.queued_count(
                    jobs, 211, "BREW_DRINK_FROM_PLANT"), 0)
        jobs = {"list": [
            {"job_type": 211, "reaction": "BREW_DRINK_FROM_PLANT"},
            {"job_type": 211, "reaction": "BREW_DRINK_FROM_PLANT"},
            "not a job",
            {"job_type": 115, "reaction": None}]}
        self.assertEqual(
            materials.queued_count(
                jobs, 211, "BREW_DRINK_FROM_PLANT"), 2)

    def test_no_still_and_wood_on_hand_states_have_need(self):
        # Reinforced 2026-11-27: the line is emitted for the action
        # being considered even when the material is COVERED, with
        # exact have/need numbers — not only when short.
        state = _state(
            buildings=_buildings(list=[
                {"id": 7, "type": "Workshop",
                 "subtype": "Carpenters"}]))
        lines = materials.requirements_for_state(state)
        still = [l for l in lines if l.startswith("Still build:")]
        self.assertEqual(len(still), 1)
        self.assertIn("need 1 stone or 1 wood", still[0])
        self.assertIn("have stone 0, wood 124", still[0])
        self.assertIn("(enough)", still[0])

    def test_still_and_no_plants_names_brew_gather(self):
        state = _state(stocks=_stocks(by_material=[]))
        lines = materials.requirements_for_state(state)
        self.assertTrue(any(l.startswith("Brew:") and
                            "designate_gather" in l for l in lines))

    def test_brew_covered_states_plants_barrels_and_brew_count(self):
        # Default state: still exists, 48 brewable plants in 12
        # stacks, 3 empty barrels — the line states the per-drink
        # need, the exact stock, and how many brews it covers.
        lines = materials.requirements_for_state(_state())
        brew = [l for l in lines if l.startswith("Brew:")]
        self.assertEqual(len(brew), 1)
        self.assertIn("need 1 brewable plant + 1 empty barrel",
                      brew[0])
        self.assertIn("have 48 plants in 12 stacks, 3 empty barrels",
                      brew[0])
        self.assertIn("enough for 3 more brews", brew[0])
        # Fort-wide: both stills share the one stock — the model
        # read this per-still and doubled it (scratch dec. 15).
        self.assertIn("fort-wide", brew[0])

    def test_brew_line_capped_by_stacks_not_units(self):
        # 48 units in 3 stacks, 8 empty barrels: the line caps at
        # the stacks (3 brews), not the units (which would claim
        # 8) — and names the stacks in the have-text.
        state = _state(stocks=_stocks(brewable_stacks=3,
                                      empty_barrels=8))
        lines = materials.requirements_for_state(state)
        brew = [l for l in lines if l.startswith("Brew:")]
        self.assertEqual(len(brew), 1)
        self.assertIn("have 48 plants in 3 stacks, 8 empty barrels",
                      brew[0])
        self.assertIn("enough for 3 more brews", brew[0])

    def test_brew_line_old_collect_without_stacks_uses_units(self):
        # No stacks key: the line keeps the old units cap rather
        # than inventing a shortage.
        stocks = _stocks(empty_barrels=8)
        del stocks["brewable_stacks"]
        lines = materials.requirements_for_state(_state(stocks=stocks))
        brew = [l for l in lines if l.startswith("Brew:")]
        self.assertEqual(len(brew), 1)
        self.assertIn("have 48 plants, 8 empty barrels", brew[0])
        self.assertIn("enough for 8 more brews", brew[0])

    def test_still_and_no_empty_barrels_brew_line_names_make_barrel(
            self):
        # With a still the brew line carries the barrel numbers, so
        # there is no separate Barrel line — the brew line names
        # the make_barrel fix.
        state = _state(stocks=_stocks(empty_barrels=0))
        lines = materials.requirements_for_state(state)
        self.assertTrue(any(l.startswith("Brew:") and
                            "make_barrel" in l and "#7" in l
                            for l in lines))
        self.assertFalse(any(l.startswith("Barrel:") for l in lines))

    def test_no_still_and_no_empty_barrels_names_barrel_line(self):
        state = _state(
            stocks=_stocks(empty_barrels=0),
            buildings=_buildings(list=[
                {"id": 7, "type": "Workshop",
                 "subtype": "Carpenters"}]))
        lines = materials.requirements_for_state(state)
        self.assertTrue(any(l.startswith("Barrel:") and
                            "make_barrel" in l and "#7" in l
                            for l in lines))

    def test_no_bed_item_names_make_bed_with_id(self):
        lines = materials.requirements_for_state(_state())
        self.assertTrue(any(l.startswith("Bed:") and
                            "make_bed" in l and "#7" in l
                            for l in lines))

    def test_bed_line_states_bed_and_wood_numbers(self):
        lines = materials.requirements_for_state(_state())
        bed = [l for l in lines if l.startswith("Bed:")]
        self.assertEqual(len(bed), 1)
        self.assertIn("need 1 BED item to place — have 0", bed[0])
        self.assertIn("make one needs 1 wood — have 124", bed[0])

    def test_bed_line_with_no_wood_names_chop(self):
        state = _state(stocks=_stocks(wood_units=0))
        lines = materials.requirements_for_state(state)
        bed = [l for l in lines if l.startswith("Bed:")]
        self.assertEqual(len(bed), 1)
        self.assertIn("have 0 — chop trees first", bed[0])

    def test_no_bed_and_no_carpenter_says_build_one_first(self):
        state = _state(buildings=_buildings(list=[
            {"id": 8, "type": "Workshop", "subtype": "Still"}]))
        lines = materials.requirements_for_state(state)
        self.assertTrue(any("build one first" in l and
                            "kind=carpenter" in l for l in lines))

    def test_covered_actions_still_state_have_need(self):
        # The old "nothing short is empty" is gone by design
        # (reinforced 2026-11-27): covered actions state their
        # have/need. BED 7 means no bed line; the brew line is
        # present with exact numbers.
        state = _state(
            stocks=_stocks(by_material=[
                {"type": "PLANT",
                 "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
                 "brewable": True, "units": 33}]),
            items={"by_type": [{"type": "BED", "units": 7},
                               {"type": "BARREL", "units": 15}]})
        lines = materials.requirements_for_state(state)
        self.assertTrue(any(
            l.startswith("Brew:") and
            "have 33 plants in 12 stacks, 3 empty barrels" in l
            for l in lines))
        self.assertFalse(any(l.startswith("Bed:") for l in lines))

    def test_unknown_stock_emits_no_lines(self):
        # No still, no wood/stone/barrel keys, BED on hand: nothing
        # is known, so nothing is claimed — never a guessed
        # shortage, and no covered line either.
        state = _state(
            stocks={"drink_units": 35, "food_units": 32},
            buildings={"list": []},
            items={"by_type": [{"type": "BED", "units": 7}]})
        self.assertEqual(materials.requirements_for_state(state), [])

    def test_missing_stocks_is_unknown_not_short(self):
        self.assertEqual(materials.requirements_for_state({}), [])


class TestFormatShortage(unittest.TestCase):
    def test_single_copy_uses_label_count_once(self):
        # The label already carries its count ("1 brewable plant"):
        # the old text doubled it ("need 1 1 brewable plant",
        # observed live in P0-1 run 3's fail-fast message).
        out = materials.format_shortage({
            "need": 1, "per_job": 1, "have": 0,
            "label": "1 brewable plant",
            "fix": "gather plants first"})
        self.assertEqual(
            out, "need 1 brewable plant, have 0 — "
                 "gather plants first")

    def test_multi_copy_names_total_and_each(self):
        out = materials.format_shortage({
            "need": 3, "per_job": 1, "have": 2,
            "label": "1 empty barrel",
            "fix": "queue make_barrel at the carpenter #7"})
        self.assertEqual(
            out, "need 3 in total (1 empty barrel each), have 2 — "
                 "queue make_barrel at the carpenter #7")

    def test_multi_copy_per_job_two(self):
        out = materials.format_shortage({
            "need": 4, "per_job": 2, "have": 0,
            "label": "2 distinct food stacks",
            "fix": "gather plants first"})
        self.assertEqual(
            out, "need 4 in total (2 distinct food stacks each), "
                 "have 0 — gather plants first")


class TestAssemblerMaterials(unittest.TestCase):
    def test_materials_section_lists_have_need(self):
        text, short = _materials(_state())
        self.assertIn("Materials (have / need", text)
        self.assertIn("Bed:", text)
        self.assertIn("make_bed", text)
        self.assertIn("Brew:", text)
        self.assertIn("2 requirement(s)", short)

    def test_materials_section_empty_when_nothing_known(self):
        # No still, no stock keys, BED on hand: nothing can be
        # stated honestly, so the section costs no tokens.
        state = _state(
            stocks={"drink_units": 35, "food_units": 32},
            buildings={"list": []},
            items={"by_type": [{"type": "BED", "units": 7}]})
        self.assertEqual(_materials(state), ("", ""))

    def test_assemble_carries_materials_section(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "world.db")
            try:
                snap = assemble(_state(), store=store)
                self.assertIn("materials", snap["sections"])
                self.assertIn("Bed:", snap["sections"]["materials"])
            finally:
                store.close()

    def test_suggest_substitutes_gather_when_brew_short_on_plants(self):
        state = _state(stocks=_stocks(by_material=[]))
        items = [{"kind": "needs", "priority": 1,
                  "text": "drink 8 — brew more drink"}]
        out = suggest(state, items)
        self.assertIsNotNone(out)
        self.assertIn("gather", out)
        self.assertNotIn("Suggested action: run the brew task", out)

    def test_suggest_substitutes_gather_when_brew_short_on_barrels(self):
        state = _state(stocks=_stocks(empty_barrels=0))
        items = [{"kind": "needs", "priority": 1,
                  "text": "drink 8 — brew more drink"}]
        out = suggest(state, items)
        self.assertIsNotNone(out)
        self.assertIn("make_barrel", out)
        self.assertNotIn("Suggested action: run the brew task", out)

    def test_suggest_brew_task_when_stocked(self):
        items = [{"kind": "needs", "priority": 1,
                  "text": "drink 8 — brew more drink"}]
        out = suggest(_state(), items)
        self.assertIn("run the brew task", out)

    def test_suggest_substitutes_material_when_no_still_and_no_wood(
            self):
        state = _state(
            stocks=_stocks(drink_units=30, wood_units=0,
                           stone_units=0),
            buildings=_buildings(list=[
                {"id": 7, "type": "Workshop",
                 "subtype": "Carpenters"}]))
        out = suggest(state, [])
        self.assertIsNotNone(out)
        self.assertIn("gather building material", out)
        self.assertNotIn("build_workshop kind=still", out)


class TestCatalogMaterials(unittest.TestCase):
    def test_queue_job_names_materials_per_job(self):
        desc = catalog.describe("queue_job")
        constraints = " ".join(desc["constraints"])
        self.assertIn("Materials per copy", constraints)
        # Stacks-first: the stacks are the binding number, so
        # the catalog lists them first (scratch decision 15).
        self.assertIn(
            "brew: 1 brewable plant stack + 1 brewable plant + "
            "1 empty barrel", constraints)
        self.assertIn("cook: 1 cookable food stack", constraints)
        self.assertIn("make_bed: 1 wood (log)", constraints)

    def test_build_workshop_names_per_kind_material(self):
        desc = catalog.describe("build_workshop")
        constraints = " ".join(desc["constraints"])
        self.assertIn("Still: 1 stone or 1 wood", constraints)
        self.assertNotIn("usually 1 wood", constraints)

    def test_build_furniture_bed_needs_item_not_wood(self):
        desc = catalog.describe("build_furniture")
        constraints = " ".join(desc["constraints"])
        self.assertIn("needs a bed ITEM in stock", constraints)


if __name__ == "__main__":
    unittest.main()
