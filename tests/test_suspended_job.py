"""Offline tests for suspended_job.py (R2-3).

Pure logic over fabricated observe states: no game, no daemon, no
RPC. The state builders below mirror the shapes jobs.lua,
units.lua, buildings.lua and stocks.lua emit (see the module
docstring for the field contract).
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import suspended_job
from dfagent_harness.suspended_job import (
    STUCK_AFTER_TICKS,
    SuspendedJobDiagnoser,
    diagnose_job,
    eligible_for_suppression,
)


def _job(**over):
    job = {"id": 1, "type": "Dig", "reaction": None,
           "pos": [97, 97, 175], "suspend": False, "repeat_": False}
    job.update(over)
    return job


def _citizen(**over):
    citizen = {"id": 1, "name": "Test Dwarf", "idle": True,
               "job": None, "labors": [], "skills": []}
    citizen.update(over)
    return citizen


def _building(**over):
    building = {"id": 1, "type": "Workshop", "subtype": "Still",
                "x1": 95, "y1": 95, "x2": 99, "y2": 108, "z": 175,
                "center": [97, 101, 175], "jobs": 0}
    building.update(over)
    return building


def _state(tick=100, jobs=None, citizens=None, buildings=None,
           stocks=None):
    return {
        "status": {"year_tick": tick, "date": "125-04-01"},
        "jobs": {"list": jobs if jobs is not None else [],
                 "count": len(jobs or []),
                 "counts_by_type": [], "manager_orders": []},
        "units": {"citizens": citizens if citizens is not None else []},
        "buildings": {"list": buildings if buildings is not None else []},
        "stocks": stocks if stocks is not None else {},
    }


def _old():
    """A pending time past the stuck threshold."""
    return STUCK_AFTER_TICKS + 600


class TestDiagnoseSuspended(unittest.TestCase):
    def test_suspended_flag_fires_at_any_age(self):
        out = diagnose_job(_job(suspend=True), _state(), 0)
        self.assertEqual(out["cause"], "suspended")
        self.assertIn("suspended", out["detail"])
        self.assertIn("unsuspend", out["suggestion"])

    def test_suspended_field_name_honoured(self):
        # The assembler reads "suspended", which jobs.lua never
        # emits — honour it when present anyway.
        job = _job()
        del job["suspend"]
        job["suspended"] = True
        out = diagnose_job(job, _state(), 0)
        self.assertEqual(out["cause"], "suspended")

    def test_suspended_construction_names_the_path(self):
        out = diagnose_job(
            _job(type="ConstructBuilding", suspend=True), _state(), 0)
        self.assertEqual(out["cause"], "suspended")
        self.assertIn("path", out["detail"])

    def test_young_job_is_not_stuck(self):
        self.assertIsNone(diagnose_job(_job(), _state(), 100))

    def test_young_job_with_no_worker_is_not_stuck(self):
        # Even with no miner in the fort, a fresh dig is just
        # waiting its turn.
        self.assertIsNone(diagnose_job(_job(), _state(), 100))


def _logem(**over):
    """Live-observed VG-49 values (gap register VG-49, LP-26 run
    2026-12-01): sole citizen, stress 100000 category 0, sane
    (mood none), idle, holding these labors."""
    citizen = _citizen(
        id=5073, name="Logem Uzolònul",
        labors=["CARPENTER", "STONE_CRAFT", "COOK", "HERBALIST",
                "BREWER", "PLANT"],
        stress={"level": 100000, "category": 0},
        mood=-1, mood_name="none")
    citizen.update(over)
    return citizen


class TestDiagnoseSuspendedBreaking(unittest.TestCase):
    """VG-49 residual: a suspended job on an all-blocked fort
    keeps cause ``suspended`` (the flag is real) but must name
    the dwarf-side block, and a construction must not get the
    usual 'Could not find path' assertion on that evidence."""

    def test_suspended_gather_names_breaking_holder(self):
        # The archived-journal dominant shape: suspended
        # GatherPlants (3,048 of 4,168 job_stuck rows).
        state = _state(citizens=[_logem()])
        out = diagnose_job(
            _job(id=6002, type="GatherPlants", suspend=True),
            state, 14132)
        self.assertEqual(out["cause"], "suspended")
        self.assertIn("Logem Uzolònul", out["detail"])
        self.assertIn("breaking point (stress category 0)",
                      out["detail"])
        self.assertIn("resuming alone will not", out["detail"])
        self.assertIn("still sit unworked", out["suggestion"])

    def test_suspended_construction_no_path_claim_when_blocked(self):
        # Live shape: construction jobs sat unclaimed while
        # canWalkBetween to the workshop returned TRUE.
        state = _state(
            citizens=[_logem()],
            buildings=[_building(id=25, subtype="Kitchen",
                                 x1=93, y1=80, x2=95, y2=82,
                                 z=176)])
        out = diagnose_job(
            _job(id=5983, type="ConstructBuilding", suspend=True,
                 pos=[94, 81, 176]),
            state, 14132)
        self.assertEqual(out["cause"], "suspended")
        self.assertIn("breaking point", out["detail"])
        self.assertNotIn("Could not find path", out["detail"])
        self.assertNotIn("no dwarf can reach", out["detail"])
        self.assertEqual(out["building_id"], 25)

    def test_suspended_construction_reachable_and_blocked(self):
        state = _state(citizens=[_logem()])
        out = diagnose_job(
            _job(id=5983, type="ConstructBuilding", suspend=True),
            state, 14132, reachable={5983})
        self.assertEqual(out["cause"], "suspended")
        self.assertIn("probed reachable", out["detail"])
        self.assertIn("breaking point", out["detail"])
        self.assertIn("still sit unworked", out["suggestion"])

    def test_able_holder_keeps_plain_suspended_wording(self):
        # One able HERBALIST holder: resume is a real fix, no
        # dwarf-side note.
        able = _citizen(id=2, name="Able Dwarf",
                        labors=["HERBALIST"],
                        stress={"level": 0, "category": 3},
                        mood=-1, mood_name="none")
        state = _state(citizens=[_logem(), able])
        out = diagnose_job(
            _job(id=6002, type="GatherPlants", suspend=True),
            state, 14132)
        self.assertEqual(out["cause"], "suspended")
        self.assertNotIn("breaking point", out["detail"])
        self.assertNotIn("still sit unworked", out["suggestion"])

    def test_unknown_holder_keeps_plain_suspended_wording(self):
        # Positive evidence only: a holder with no stress
        # record is unknown, never blocked.
        unknown = _citizen(id=2, name="Unknown Dwarf",
                           labors=["HERBALIST"])
        state = _state(citizens=[unknown])
        out = diagnose_job(
            _job(id=6002, type="GatherPlants", suspend=True),
            state, 14132)
        self.assertEqual(out["cause"], "suspended")
        self.assertNotIn("unable to work", out["detail"])

    def test_no_citizens_keeps_plain_suspended_wording(self):
        out = diagnose_job(
            _job(id=6002, type="GatherPlants", suspend=True),
            _state(), 14132)
        self.assertEqual(out["cause"], "suspended")
        self.assertNotIn("unable to work", out["detail"])

    def test_busy_breaking_holder_is_not_blocked_evidence(self):
        # VG-34 shape: breaking but busy on a work job — his
        # queue is the explanation, not a dwarf-side block.
        busy = _logem(idle=False,
                      job={"type": "GatherPlants", "id": 9,
                           "pos": [80, 40, 178]})
        state = _state(citizens=[busy])
        out = diagnose_job(
            _job(id=6002, type="GatherPlants", suspend=True),
            state, 14132)
        self.assertEqual(out["cause"], "suspended")
        self.assertNotIn("unable to work", out["detail"])


class TestDiagnoseNoWorker(unittest.TestCase):
    def test_no_miner(self):
        out = diagnose_job(_job(), _state(), _old())
        self.assertEqual(out["cause"], "no_worker")
        self.assertIn("MINE", out["detail"])
        self.assertIn("labor_toggle", out["suggestion"])

    def test_idle_miner_not_taken(self):
        # Probed, no path: the true not_taken verdict (an
        # unprobed idle holder reads unknown instead — see
        # TestDiagnoseProbed).
        state = _state(citizens=[_citizen(labors=["MINE"])])
        out = diagnose_job(_job(), state, _old(), probed={1})
        self.assertEqual(out["cause"], "not_taken")
        self.assertIn("idle", out["detail"])
        self.assertIn("unreachable", out["detail"])
        self.assertIn("probed from every idle holder", out["detail"])

    def test_busy_miner_is_queued_not_stuck(self):
        # The only miner is working another job: the dig waits in
        # the queue, it is not stuck.
        miner = _citizen(labors=["MINE"], idle=False,
                         job={"type": "FellTree", "id": 9,
                              "pos": [90, 90, 175]})
        out = diagnose_job(_job(), _state(citizens=[miner]), _old())
        self.assertIsNone(out)

    def test_worker_on_this_job_is_in_progress(self):
        miner = _citizen(labors=["MINE"], idle=False,
                         job={"type": "Dig", "id": 1,
                              "pos": [97, 97, 175]})
        out = diagnose_job(_job(), _state(citizens=[miner]), _old())
        self.assertIsNone(out)

    def test_brew_no_brewer(self):
        state = _state(
            buildings=[_building(subtype="Still")],
            stocks={"brewable_plants": 5, "empty_barrels": 3})
        job = _job(type="CustomReaction",
                   reaction="BREW_DRINK_FROM_PLANT")
        out = diagnose_job(job, state, _old())
        self.assertEqual(out["cause"], "no_worker")
        self.assertIn("BREWER", out["detail"])

    def test_gather_no_herbalist(self):
        out = diagnose_job(_job(type="GatherPlants"), _state(), _old())
        self.assertEqual(out["cause"], "no_worker")
        self.assertIn("HERBALIST", out["detail"])

    def test_construct_has_no_labor_gate(self):
        # ConstructBuilding is not diagnosed no_worker: any dwarf
        # builds. With nothing else wrong it is unknown.
        out = diagnose_job(_job(type="ConstructBuilding"), _state(),
                           _old())
        self.assertEqual(out["cause"], "unknown")


class TestDiagnoseWorkshop(unittest.TestCase):
    def _brew_state(self, buildings, stocks):
        return _state(buildings=buildings, stocks=stocks)

    def _brew_job(self):
        return _job(type="CustomReaction",
                    reaction="BREW_DRINK_FROM_PLANT",
                    pos=[96, 107, 175])

    def test_no_still_anywhere(self):
        state = self._brew_state(
            [_building(subtype="Carpenters")],
            {"brewable_plants": 5, "empty_barrels": 3})
        out = diagnose_job(self._brew_job(), state, _old())
        self.assertEqual(out["cause"], "workshop_missing")
        self.assertIn("Still", out["detail"])

    def test_workshop_at_pos_is_wrong_subtype(self):
        # A Still exists somewhere, but the building at the job's
        # position is a Carpenters: the Still it belonged to is gone.
        state = self._brew_state(
            [_building(subtype="Still", id=1, x1=10, y1=10, x2=12,
                       y2=12, center=[11, 11, 175]),
             _building(subtype="Carpenters", id=2, x1=95, y1=106,
                       x2=97, y2=108, center=[96, 107, 175])],
            {"brewable_plants": 5, "empty_barrels": 3})
        out = diagnose_job(self._brew_job(), state, _old())
        self.assertEqual(out["cause"], "workshop_missing")

    def test_no_building_at_pos(self):
        state = self._brew_state(
            [_building(subtype="Still", id=1, x1=10, y1=10, x2=12,
                       y2=12, center=[11, 11, 175])],
            {"brewable_plants": 5, "empty_barrels": 3})
        out = diagnose_job(self._brew_job(), state, _old())
        self.assertEqual(out["cause"], "workshop_missing")

    def test_workshop_present_passes_to_materials(self):
        # Still at the job's pos: the workshop check passes, so the
        # missing plants are the diagnosis.
        state = self._brew_state(
            [_building(subtype="Still")],
            {"brewable_plants": 0, "empty_barrels": 3})
        out = diagnose_job(self._brew_job(), state, _old())
        self.assertEqual(out["cause"], "no_material")
        self.assertIn("brewable plant", out["detail"])


class TestDiagnoseMaterial(unittest.TestCase):
    def test_brew_no_plants(self):
        state = _state(
            buildings=[_building(subtype="Still")],
            stocks={"brewable_plants": 0, "empty_barrels": 3})
        job = _job(type="CustomReaction",
                   reaction="BREW_DRINK_FROM_PLANT")
        out = diagnose_job(job, state, _old())
        self.assertEqual(out["cause"], "no_material")
        self.assertIn("brewable plant", out["detail"])
        self.assertIn("designate_gather", out["suggestion"])

    def test_brew_no_barrels(self):
        state = _state(
            buildings=[_building(subtype="Still")],
            stocks={"brewable_plants": 5, "empty_barrels": 0})
        job = _job(type="CustomReaction",
                   reaction="BREW_DRINK_FROM_PLANT")
        out = diagnose_job(job, state, _old())
        self.assertEqual(out["cause"], "no_material")
        self.assertIn("barrel", out["detail"])
        self.assertIn("make_barrel", out["suggestion"])

    def test_brew_no_stacks_names_stack(self):
        # 57 units in 0 stacks, barrels on hand: the plants row
        # reads "not in stocks" (brewable_plants is computed, not
        # a stocks key — the old diagnosis could never name it),
        # but the stacks row is a real key and short, so the
        # diagnosis names the stack and its gather fix.
        state = _state(
            buildings=[_building(subtype="Still")],
            stocks={"brewable_stacks": 0, "empty_barrels": 3,
                    "by_material": [
                        {"type": "PLANT", "brewable": True,
                         "units": 57}]})
        job = _job(type="CustomReaction",
                   reaction="BREW_DRINK_FROM_PLANT")
        out = diagnose_job(job, state, _old())
        self.assertEqual(out["cause"], "no_material")
        self.assertIn("1 brewable plant stack", out["detail"])
        self.assertIn("designate_gather", out["suggestion"])

    def test_brew_old_collect_without_stacks_keeps_old_diagnosis(self):
        # No stacks key: the row reads "not in stocks", exactly
        # as the plants row does — the diagnosis falls back to
        # the plants row, never to a guessed shortage.
        state = _state(
            buildings=[_building(subtype="Still")],
            stocks={"brewable_plants": 0, "empty_barrels": 3})
        job = _job(type="CustomReaction",
                   reaction="BREW_DRINK_FROM_PLANT")
        out = diagnose_job(job, state, _old())
        self.assertEqual(out["cause"], "no_material")
        self.assertIn("brewable plant", out["detail"])
        self.assertIn("designate_gather", out["suggestion"])

    def test_make_bed_no_wood(self):
        state = _state(
            buildings=[_building(subtype="Carpenters")],
            stocks={"wood_units": 0})
        job = _job(type="CustomReaction",
                   reaction="MAKE WOODEN BED")
        out = diagnose_job(job, state, _old())
        self.assertEqual(out["cause"], "no_material")
        self.assertIn("wood", out["detail"])

    def test_cook_no_edible_raw_stack(self):
        state = _state(
            buildings=[_building(subtype="Kitchen")],
            stocks={"raw_food_stacks": 0})
        out = diagnose_job(_job(type="PrepareMeal"), state, _old())
        self.assertEqual(out["cause"], "no_material")

    def test_cook_one_edible_raw_stack_is_covered(self):
        # Live 2026-12-04: 1 raw food stack covers a meal, so
        # the diagnosis is no longer "no material" — here it is
        # no_worker (no citizen in the fixture holds COOK).
        state = _state(
            buildings=[_building(subtype="Kitchen")],
            stocks={"raw_food_stacks": 1})
        out = diagnose_job(_job(type="PrepareMeal"), state, _old())
        self.assertNotEqual(out["cause"], "no_material")

    def test_cook_meals_do_not_count(self):
        # food_stacks counts prepared meals: 7 food stacks with
        # 0 raw food stacks is still no material.
        state = _state(
            buildings=[_building(subtype="Kitchen")],
            stocks={"food_stacks": 7, "raw_food_stacks": 0})
        out = diagnose_job(_job(type="PrepareMeal"), state, _old())
        self.assertEqual(out["cause"], "no_material")


class TestDiagnoseMaterialAlternatives(unittest.TestCase):
    """LP-26: a MakeCrafts is stone OR wood — the diagnosis must
    never name a single missing material for it."""

    def _craft_state(self, stocks, citizens=None):
        return _state(
            buildings=[_building(subtype="Craftsdwarfs")],
            stocks=stocks,
            citizens=citizens if citizens is not None else [])

    def test_wood_only_fort_is_not_no_material(self):
        # The live fort's shape (stone 0 / wood 85): the craft
        # can run on wood, so "no_material" must not fire — with
        # an idle STONE_CRAFT holder the diagnosis is "not_taken"
        # (the job sits unassigned for another reason), not a
        # material shortage. Probed: the no-path verdict needs
        # the probe behind it.
        state = self._craft_state(
            {"stone_units": 0, "wood_units": 85},
            [_citizen(labors=["STONE_CRAFT"])])
        out = diagnose_job(_job(type="MakeCrafts"), state, _old(),
                           probed={1})
        self.assertIsNotNone(out)
        self.assertEqual(out["cause"], "not_taken")

    def test_stone_only_fort_is_not_no_material(self):
        state = self._craft_state(
            {"stone_units": 1, "wood_units": 0},
            [_citizen(labors=["STONE_CRAFT"])])
        out = diagnose_job(_job(type="MakeCrafts"), state, _old(),
                           probed={1})
        self.assertEqual(out["cause"], "not_taken")

    def test_neither_material_names_both(self):
        state = self._craft_state({"stone_units": 0, "wood_units": 0})
        out = diagnose_job(_job(type="MakeCrafts"), state, _old())
        self.assertEqual(out["cause"], "no_material")
        self.assertIn("1 stone", out["detail"])
        self.assertIn("1 wood (log)", out["detail"])
        self.assertIn("dig", out["suggestion"])
        self.assertIn("designate_chop", out["suggestion"])

    def test_unknown_stocks_prove_no_shortage(self):
        # A failed stocks collect (no keys at all): the job is
        # not covered, but no shortage is proven either — the
        # diagnosis falls through to the worker check.
        state = self._craft_state({})
        out = diagnose_job(_job(type="MakeCrafts"), state, _old())
        self.assertEqual(out["cause"], "no_worker")

    def test_missing_stock_key_is_skipped_not_zero(self):
        # No brewable_plants key at all: the check is skipped (not
        # treated as 0), so the diagnosis falls through to labor.
        state = _state(
            buildings=[_building(subtype="Still")],
            stocks={"empty_barrels": 3})
        job = _job(type="CustomReaction",
                   reaction="BREW_DRINK_FROM_PLANT")
        out = diagnose_job(job, state, _old())
        self.assertEqual(out["cause"], "no_worker")
        self.assertTrue(any("not in stocks" in c for c in out["checks"]))


class TestDiagnoseBreakingPoint(unittest.TestCase):
    """VG-49: a breaking/insane holder is a dwarf-side stall, not
    a no-path one — the diagnoser must not blame the site."""

    def _logem_state(self, **citizen_over):
        # The live fort's shape (journal 15751): sole citizen
        # Logem, idle, holding STONE_CRAFT, stress 100000 /
        # category 0, wood 85 / stone 0, craftsdwarf's #22 built.
        citizen = _citizen(id=5073, name="Logem Uzolònul",
                           labors=["STONE_CRAFT"],
                           stress={"level": 100000, "category": 0})
        citizen.update(citizen_over)
        return _state(
            buildings=[_building(id=22, subtype="Craftsdwarfs")],
            stocks={"stone_units": 0, "wood_units": 85},
            citizens=[citizen])

    def test_live_row_15751_is_breaking_point(self):
        # Journal 15751 verbatim: job #5982 MakeCrafts sat
        # unassigned 12,541 ticks, Logem idle holding STONE_CRAFT
        # — diagnosed "most likely unreachable (no path)" while
        # canWalkBetween to the workshop returned TRUE.
        out = diagnose_job(_job(id=5982, type="MakeCrafts"),
                           self._logem_state(), 12541)
        self.assertEqual(out["cause"], "breaking_point")
        self.assertIn("breaking point", out["detail"])
        self.assertIn("Logem Uzolònul", out["detail"])
        self.assertNotIn("no path", out["detail"])
        self.assertNotIn("unreachable", out["detail"])
        self.assertIn("Leave the job where it is", out["suggestion"])

    def test_insane_mood_is_breaking_point(self):
        # Raving (mood 6) on the 12-20 save; mood alone decides,
        # even when the stress record reads calmer.
        state = self._logem_state(
            mood=6, mood_name="Raving",
            stress={"level": 50000, "category": 2})
        out = diagnose_job(_job(id=5982, type="MakeCrafts"),
                           state, _old())
        self.assertEqual(out["cause"], "breaking_point")
        self.assertIn("insane (Raving)", out["detail"])

    def test_insane_only_brewer_is_breaking_point_not_no_worker(self):
        # Audit of diagnose_job's _labor_holders use (:1255,
        # the "no worker" verdict): Logem Raving is the ONLY
        # BREWER holder and idle, so the holder count is 1 —
        # no_worker cannot fire — and the VG-49 dwarf-side
        # check names the stall breaking_point instead. The
        # verdict was already right; this test pins it so a
        # later change to _labor_holders cannot silently flip
        # it to no_worker.
        citizen = _citizen(id=5073, name="Logem Uzolònul",
                           labors=["BREWER"], mood=6,
                           mood_name="Raving",
                           stress={"level": 100000, "category": 0})
        job = _job(id=14107, type="CustomReaction",
                   reaction="BREW_DRINK_FROM_PLANT",
                   pos=[111, 95, 65])
        # The Still + brewables, so the workshop/material checks
        # pass and the labor branch is what decides.
        state = _state(
            buildings=[_building(id=25, subtype="Still",
                                 x1=110, y1=94, x2=112, y2=96, z=65,
                                 center=[111, 95, 65])],
            stocks={"brewable_stacks": 9, "brewable_plants": 9,
                    "empty_barrels": 36},
            citizens=[citizen])
        out = diagnose_job(job, state, _old())
        self.assertEqual(out["cause"], "breaking_point")
        self.assertIn("insane (Raving)", out["detail"])
        self.assertNotIn("no citizen has it enabled",
                         out["detail"])

    def test_insane_only_busy_holder_is_no_diagnosis(self):
        # Same holder, busy (not idle): every holder is busy,
        # so the job waits in the queue — no diagnosis, not a
        # wrong verdict. The insane holder's busyness is read
        # exactly as a sane holder's is.
        citizen = _citizen(id=5073, name="Logem Uzolònul",
                           labors=["BREWER"], idle=False, mood=6,
                           mood_name="Raving",
                           stress={"level": 100000, "category": 0})
        citizen["job"] = {"type": "FellTree", "id": 9,
                          "pos": [90, 90, 65]}
        job = _job(id=14107, type="CustomReaction",
                   reaction="BREW_DRINK_FROM_PLANT",
                   pos=[111, 95, 65])
        state = _state(
            buildings=[_building(id=25, subtype="Still",
                                 x1=110, y1=94, x2=112, y2=96, z=65,
                                 center=[111, 95, 65])],
            stocks={"brewable_stacks": 9, "brewable_plants": 9,
                    "empty_barrels": 36},
            citizens=[citizen])
        out = diagnose_job(job, state, _old())
        self.assertIsNone(out)

    def test_melancholy_name_without_int_is_breaking_point(self):
        # The mood name alone names it (no mood int on the record).
        state = self._logem_state(mood_name="Melancholy")
        out = diagnose_job(_job(id=5982, type="MakeCrafts"),
                           state, _old())
        self.assertEqual(out["cause"], "breaking_point")
        self.assertIn("insane (Melancholy)", out["detail"])

    def test_able_holder_still_not_taken(self):
        # Category 3, sane, idle: the old verdict stands — the
        # dwarf could take it and has not, so the site is the
        # prime suspect. Probed, no path: the true verdict.
        state = self._logem_state(
            stress={"level": 0, "category": 3})
        out = diagnose_job(_job(id=5982, type="MakeCrafts"),
                           state, _old(), probed={5982})
        self.assertEqual(out["cause"], "not_taken")
        self.assertIn("unreachable", out["detail"])

    def test_mixed_holders_able_one_rules(self):
        # One breaking holder and one able idle holder: the able
        # one should have taken it, so breaking-point does not
        # explain the stall.
        breaking = _citizen(id=5073, name="Logem Uzolònul",
                            labors=["MINE"],
                            stress={"level": 100000, "category": 0})
        able = _citizen(id=5074, name="Able Dwarf", labors=["MINE"],
                        stress={"level": 0, "category": 3})
        out = diagnose_job(_job(), _state(citizens=[breaking, able]),
                           _old(), probed={1})
        self.assertEqual(out["cause"], "not_taken")

    def test_unknown_stress_holder_stays_not_taken(self):
        # No stress record at all: the diagnoser cannot attribute
        # the stall to the dwarf — it must not invent a
        # breaking-point verdict (this is the pre-VG-49 test shape).
        state = _state(citizens=[_citizen(labors=["MINE"])])
        out = diagnose_job(_job(), state, _old(), probed={1})
        self.assertEqual(out["cause"], "not_taken")

    def test_highly_stressed_holder_is_named_not_blamed(self):
        # Category 1 can still work, so the verdict stays
        # not_taken — but the stress is named as a competing
        # hypothesis instead of being silently folded into the
        # path claim. Probed: the path claim now rests on the
        # probe, not on the guess.
        citizen = _citizen(labors=["MINE"],
                           stress={"level": 50000, "category": 1})
        out = diagnose_job(_job(), _state(citizens=[citizen]), _old(),
                           probed={1})
        self.assertEqual(out["cause"], "not_taken")
        self.assertIn("highly stressed", out["detail"])
        self.assertIn("category 1", out["detail"])
        self.assertIn("probed from every idle holder", out["detail"])

    def test_reachable_blocks_no_path(self):
        # An able idle holder and a probed path: the cause is not
        # in the state, so unknown — never not_taken.
        citizen = _citizen(labors=["MINE"],
                           stress={"level": 0, "category": 3})
        out = diagnose_job(_job(), _state(citizens=[citizen]), _old(),
                           reachable={1})
        self.assertEqual(out["cause"], "unknown")
        self.assertNotIn("unreachable", out["detail"])
        self.assertTrue(any("probed reachable" in c
                            for c in out["checks"]))

    def test_reachable_breaking_holder_still_breaking_point(self):
        # A probed path plus a breaking holder: the dwarf-side
        # cause is still determined — the probe rules out the
        # site, it does not rule out the dwarf.
        out = diagnose_job(_job(id=5982, type="MakeCrafts"),
                           self._logem_state(), _old(),
                           reachable={5982})
        self.assertEqual(out["cause"], "breaking_point")

    def test_reachable_suspended_construction_notes_path(self):
        job = _job(id=5953, type="ConstructBuilding",
                   pos=[97, 101, 175], suspend=True)
        state = _state(jobs=[job], buildings=[_building(
            subtype="Craftsdwarfs", center=[97, 101, 175])])
        out = diagnose_job(job, state, 0, reachable={5953})
        self.assertEqual(out["cause"], "suspended")
        self.assertIn("probed reachable", out["detail"])
        self.assertIn("resume_job", out["suggestion"])

    def test_construction_all_breaking_is_breaking_point(self):
        # The #5953/#5977/#5983 shape: a labor-less construction
        # on the 1-dwarf breaking fort was "unknown" — the sole
        # citizen's state explains it.
        job = _job(id=5953, type="ConstructBuilding",
                   pos=[97, 101, 175])
        citizen = _citizen(id=5073, name="Logem Uzolònul",
                           labors=["CARPENTER"],
                           stress={"level": 100000, "category": 0})
        out = diagnose_job(job, _state(citizens=[citizen]), _old())
        self.assertEqual(out["cause"], "breaking_point")
        self.assertNotIn("unreachable", out["detail"])

    def test_construction_busy_breaking_holder_stays_unknown(self):
        # The VG-34 shape, breaking variant: the holder is BUSY
        # on another job, so his queue is the explanation, not
        # his stress.
        job = _job(id=6001, type="ConstructBuilding",
                   pos=[106, 106, 175])
        citizen = _citizen(id=5073, name="Logem Uzolònul",
                           idle=False,
                           job={"type": "PickupEquipment",
                                "id": 5754, "pos": [29, 22, 180]},
                           labors=["CARPENTER"],
                           stress={"level": 100000, "category": 0})
        out = diagnose_job(job, _state(citizens=[citizen]), _old())
        self.assertEqual(out["cause"], "unknown")

    def test_cause_change_to_breaking_point_re_reports(self):
        d = SuspendedJobDiagnoser()
        miner = _citizen(labors=["MINE"])  # no stress: not_taken
        d.observe(_state(tick=100, jobs=[_job()], citizens=[miner]))
        first = d.observe(_state(tick=100 + _old(), jobs=[_job()],
                                 citizens=[miner]),
                          probed={1})
        self.assertEqual(first[0]["cause"], "not_taken")
        # The same dwarf's stress record arrives (category 0):
        # same job, new cause — re-reported.
        breaking = _citizen(labors=["MINE"],
                            stress={"level": 100000, "category": 0})
        second = d.observe(_state(tick=100 + _old() + 10,
                                  jobs=[_job()],
                                  citizens=[breaking]))
        self.assertEqual(len(second), 1)
        self.assertEqual(second[0]["cause"], "breaking_point")

    def test_observe_passes_reachable_through(self):
        d = SuspendedJobDiagnoser()
        citizen = _citizen(labors=["MINE"],
                           stress={"level": 0, "category": 3})
        d.observe(_state(tick=100, jobs=[_job()], citizens=[citizen]))
        found = d.observe(_state(tick=100 + _old(), jobs=[_job()],
                                 citizens=[citizen]),
                          reachable={1})
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["cause"], "unknown")


class TestDiagnoseQueueWait(unittest.TestCase):
    """stuck-brew-jobs: a brew waiting behind a sibling brew at
    the same still is a queue wait, not a no-path stuck job.
    The shape is the live S2 one (STATE.md §1): still #25,
    centre [111, 95, 65], rect 110–112 / 94–96 / z65; brewers
    Aban Godensat (12520) and Ustuth Olonrosat (9322)."""

    def _still25(self):
        return _building(id=25, subtype="Still",
                         x1=110, y1=94, x2=112, y2=96, z=65,
                         center=[111, 95, 65])

    def _brew(self, job_id, pos=(111, 95, 65)):
        return _job(id=job_id, type="CustomReaction",
                    reaction="BREW_DRINK_FROM_PLANT",
                    pos=list(pos))

    def _brewer(self, uid, name, idle=True, job=None, **over):
        citizen = _citizen(id=uid, name=name, idle=idle, job=job,
                           labors=["BREWER"], pos=[111, 95, 65],
                           stress={"level": 0, "category": 3})
        citizen.update(over)
        return citizen

    def _brew_state(self, jobs, citizens, stocks=None):
        return _state(
            buildings=[self._still25()],
            stocks=stocks if stocks is not None else {
                "brewable_stacks": 9, "brewable_plants": 9,
                "empty_barrels": 36},
            jobs=jobs, citizens=citizens)

    def test_live_batch_shape_is_queue_wait(self):
        # Job 14107 unassigned past the gate, Ustuth idle, Aban
        # working sibling 14106 at the same still: the live
        # diagnosis was "most likely unreachable (no path)".
        aban = self._brewer(
            12520, "Aban Godensat", idle=False,
            job={"type": "CustomReaction", "id": 14106,
                 "pos": [111, 95, 65]})
        ustuth = self._brewer(9322, "Ustuth Olonrosat")
        state = self._brew_state(
            [self._brew(14106), self._brew(14107)],
            [aban, ustuth])
        out = diagnose_job(self._brew(14107), state, _old())
        self.assertEqual(out["cause"], "queue_wait")
        self.assertIn("14106", out["detail"])
        self.assertIn("Aban Godensat", out["detail"])
        self.assertIn("Still #25", out["detail"])
        self.assertIn("next in line", out["detail"])
        self.assertIn("Leave the job where it is", out["suggestion"])
        self.assertTrue(any("sibling job 14106" in c
                            for c in out["checks"]))
        self.assertFalse(eligible_for_suppression(out))

    def test_queue_wait_fires_when_all_holders_busy(self):
        # Both brewers busy — Aban on the sibling brew, Ustuth
        # on other work: the tail job is still a queue wait, not
        # silent (the old busy-queue return) and not stuck.
        aban = self._brewer(
            12520, "Aban Godensat", idle=False,
            job={"type": "CustomReaction", "id": 14106,
                 "pos": [111, 95, 65]})
        ustuth = self._brewer(
            9322, "Ustuth Olonrosat", idle=False,
            job={"type": "FellTree", "id": 9, "pos": [90, 90, 65]})
        state = self._brew_state(
            [self._brew(14106), self._brew(14107)],
            [aban, ustuth])
        out = diagnose_job(self._brew(14107), state, _old())
        self.assertEqual(out["cause"], "queue_wait")

    def test_sibling_at_other_still_is_not_queue_wait(self):
        # The sibling brews at still #40, not #25: the target's
        # workshop is not being worked, so no queue wait — and
        # with no probe the verdict is unknown, never not_taken.
        still40 = _building(id=40, subtype="Still",
                            x1=119, y1=94, x2=121, y2=96, z=65,
                            center=[120, 95, 65])
        aban = self._brewer(
            12520, "Aban Godensat", idle=False,
            job={"type": "CustomReaction", "id": 14106,
                 "pos": [120, 95, 65]})
        ustuth = self._brewer(9322, "Ustuth Olonrosat")
        state = _state(
            buildings=[self._still25(), still40],
            stocks={"brewable_stacks": 9, "brewable_plants": 9,
                    "empty_barrels": 36},
            jobs=[self._brew(14106, pos=(120, 95, 65)),
                  self._brew(14107)],
            citizens=[aban, ustuth])
        out = diagnose_job(self._brew(14107), state, _old())
        self.assertEqual(out["cause"], "unknown")
        self.assertTrue(any("pathing was not probed" in c
                            for c in out["checks"]))

    def test_sibling_other_reaction_is_not_queue_wait(self):
        # The sibling at the same still brews fruit, not plants:
        # a different reaction is a different queue.
        aban = self._brewer(
            12520, "Aban Godensat", idle=False,
            job={"type": "CustomReaction", "id": 14106,
                 "pos": [111, 95, 65]})
        ustuth = self._brewer(9322, "Ustuth Olonrosat")
        fruit = _job(id=14106, type="CustomReaction",
                     reaction="BREW_DRINK_FROM_PLANT_GROWTH",
                     pos=[111, 95, 65])
        state = self._brew_state([fruit, self._brew(14107)],
                                 [aban, ustuth])
        out = diagnose_job(self._brew(14107), state, _old())
        self.assertEqual(out["cause"], "unknown")

    def test_sibling_not_worked_is_not_queue_wait(self):
        # The sibling sits unassigned too: nobody is working the
        # still, so the queue is not draining — unknown, not a
        # queue wait.
        aban = self._brewer(12520, "Aban Godensat")
        ustuth = self._brewer(9322, "Ustuth Olonrosat")
        state = self._brew_state(
            [self._brew(14106), self._brew(14107)],
            [aban, ustuth])
        out = diagnose_job(self._brew(14107), state, _old())
        self.assertEqual(out["cause"], "unknown")

    def test_queue_wait_needs_a_workshop(self):
        # A Dig waiting behind a sibling Dig at the same tile is
        # not a queue wait: field jobs have no workshop, so the
        # sibling proves nothing about a site.
        miner_a = _citizen(id=1, name="Miner A", idle=False,
                           job={"type": "Dig", "id": 2,
                                "pos": [97, 97, 175]},
                           labors=["MINE"])
        miner_b = _citizen(id=2, name="Miner B", labors=["MINE"])
        state = _state(jobs=[_job(id=2), _job(id=1)],
                       citizens=[miner_a, miner_b])
        out = diagnose_job(_job(id=1), state, _old())
        self.assertEqual(out["cause"], "unknown")

    def test_material_short_beats_queue_wait(self):
        # The sibling brews, but the plants are gone: the job
        # cannot run even at the front of the queue, so the
        # material verdict fires first.
        aban = self._brewer(
            12520, "Aban Godensat", idle=False,
            job={"type": "CustomReaction", "id": 14106,
                 "pos": [111, 95, 65]})
        ustuth = self._brewer(9322, "Ustuth Olonrosat")
        state = self._brew_state(
            [self._brew(14106), self._brew(14107)],
            [aban, ustuth],
            stocks={"brewable_stacks": 0, "brewable_plants": 0,
                    "empty_barrels": 36})
        out = diagnose_job(self._brew(14107), state, _old())
        self.assertEqual(out["cause"], "no_material")


class TestDiagnoseProbed(unittest.TestCase):
    """stuck-brew-jobs: not_taken is a PROBED verdict — without
    a probe the idle-holder stall is unknown, not a no-path
    guess."""

    def test_unprobed_idle_holder_is_unknown(self):
        state = _state(citizens=[_citizen(labors=["MINE"])])
        out = diagnose_job(_job(), state, _old())
        self.assertEqual(out["cause"], "unknown")
        self.assertNotIn("unreachable", out["detail"])
        self.assertIn("Pathing was not probed", out["detail"])
        self.assertTrue(any("pathing was not probed" in c
                            for c in out["checks"]))

    def test_probed_unreachable_is_not_taken(self):
        state = _state(citizens=[_citizen(labors=["MINE"])])
        out = diagnose_job(_job(), state, _old(), probed={1})
        self.assertEqual(out["cause"], "not_taken")
        self.assertIn("probed from every idle holder", out["detail"])
        self.assertIn("no path was found", out["detail"])
        self.assertTrue(any(
            "probed from every idle holder, no path" in c
            for c in out["checks"]))

    def test_reachable_and_probed_reachable_wins(self):
        # Both sets name the job: reachable excludes not_taken,
        # so the verdict is unknown.
        citizen = _citizen(labors=["MINE"],
                           stress={"level": 0, "category": 3})
        out = diagnose_job(_job(), _state(citizens=[citizen]), _old(),
                           reachable={1}, probed={1})
        self.assertEqual(out["cause"], "unknown")

    def test_probed_does_not_rescue_breaking_point(self):
        # A probed path plus a breaking holder: the dwarf-side
        # cause is still determined — the probe rules out the
        # site, it does not rule out the dwarf.
        citizen = _citizen(labors=["MINE"],
                           stress={"level": 100000, "category": 0})
        out = diagnose_job(_job(), _state(citizens=[citizen]), _old(),
                           probed={1})
        self.assertEqual(out["cause"], "breaking_point")

    def test_non_collection_probed(self):
        with self.assertRaises(TypeError):
            diagnose_job(_job(), _state(), 0, probed="1")
        with self.assertRaises(TypeError):
            diagnose_job(_job(), _state(), 0, probed={1: True})

    def test_probed_non_int_entries_skipped(self):
        citizen = _citizen(labors=["MINE"],
                           stress={"level": 0, "category": 3})
        out = diagnose_job(_job(), _state(citizens=[citizen]), _old(),
                           probed=[1, "x", None])
        self.assertEqual(out["cause"], "not_taken")

    def test_observe_passes_probed_through(self):
        d = SuspendedJobDiagnoser()
        citizen = _citizen(labors=["MINE"],
                           stress={"level": 0, "category": 3})
        d.observe(_state(tick=100, jobs=[_job()], citizens=[citizen]))
        found = d.observe(_state(tick=100 + _old(), jobs=[_job()],
                                 citizens=[citizen]),
                          probed={1})
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["cause"], "not_taken")


class TestProbeCandidates(unittest.TestCase):
    """stuck-brew-jobs: probe_candidates names the jobs whose
    path the daemon should probe — old, unassigned, attributable
    labor, at least one idle holder — with the footprint and the
    idle holders' positions."""

    def _brewer(self, uid=9322, name="Ustuth Olonrosat",
                idle=True, pos=(111, 95, 65)):
        return _citizen(id=uid, name=name, idle=idle,
                        labors=["BREWER"], pos=list(pos),
                        stress={"level": 0, "category": 3})

    def _brew_job(self, job_id=14107):
        return _job(id=job_id, type="CustomReaction",
                    reaction="BREW_DRINK_FROM_PLANT",
                    pos=[111, 95, 65])

    def _brew_state(self, tick, jobs, citizens, buildings=None):
        return _state(
            tick=tick,
            buildings=buildings if buildings is not None else [
                _building(id=25, subtype="Still",
                          x1=110, y1=94, x2=112, y2=96, z=65,
                          center=[111, 95, 65])],
            stocks={"brewable_stacks": 9, "brewable_plants": 9,
                    "empty_barrels": 36},
            jobs=jobs, citizens=citizens)

    def test_candidate_carries_footprint_and_holders(self):
        d = SuspendedJobDiagnoser()
        state = self._brew_state(100, [self._brew_job()],
                                 [self._brewer()])
        self.assertEqual(d.probe_candidates(state), [])
        found = d.probe_candidates(
            self._brew_state(100 + _old(), [self._brew_job()],
                             [self._brewer()]))
        self.assertEqual(len(found), 1)
        cand = found[0]
        self.assertEqual(cand["job_id"], 14107)
        self.assertEqual(cand["job_type"], "CustomReaction")
        self.assertEqual(cand["reaction"], "BREW_DRINK_FROM_PLANT")
        self.assertEqual(cand["footprint"],
                         {"x": 110, "y": 94, "z": 65,
                          "width": 3, "height": 3})
        self.assertEqual(cand["holders"], [
            {"id": 9322, "name": "Ustuth Olonrosat",
             "pos": [111, 95, 65]}])

    def test_candidates_exclude_young_worked_suspended(self):
        d = SuspendedJobDiagnoser()
        # Young: first seen this tick.
        self.assertEqual(d.probe_candidates(
            self._brew_state(100, [self._brew_job()],
                             [self._brewer()])), [])
        # Worked: a citizen's current job is the brew.
        worked = self._brewer(
            uid=12520, name="Aban Godensat", idle=False)
        worked["job"] = {"type": "CustomReaction", "id": 14107,
                         "pos": [111, 95, 65]}
        d2 = SuspendedJobDiagnoser()
        d2.probe_candidates(
            self._brew_state(100, [self._brew_job()], [worked]))
        self.assertEqual(d2.probe_candidates(
            self._brew_state(100 + _old(), [self._brew_job()],
                             [worked])), [])
        # Suspended: the flag is the verdict, not the path.
        d3 = SuspendedJobDiagnoser()
        job = self._brew_job()
        job["suspend"] = True
        d3.probe_candidates(self._brew_state(100, [job],
                                            [self._brewer()]))
        self.assertEqual(d3.probe_candidates(
            self._brew_state(100 + _old(), [job],
                             [self._brewer()])), [])

    def test_candidates_exclude_busy_holders_and_laborless(self):
        d = SuspendedJobDiagnoser()
        busy = self._brewer(idle=False)
        busy["job"] = {"type": "FellTree", "id": 9,
                       "pos": [90, 90, 65]}
        d.probe_candidates(
            self._brew_state(100, [self._brew_job()], [busy]))
        self.assertEqual(d.probe_candidates(
            self._brew_state(100 + _old(), [self._brew_job()],
                             [busy])), [])
        # A labor-less job (ConstructBuilding) is never a
        # candidate: no labor means no idle holder to probe from.
        d2 = SuspendedJobDiagnoser()
        job = _job(id=5953, type="ConstructBuilding",
                   pos=[97, 101, 175])
        d2.probe_candidates(_state(tick=100, jobs=[job],
                                   citizens=[self._brewer()]))
        self.assertEqual(d2.probe_candidates(
            _state(tick=100 + _old(), jobs=[job],
                   citizens=[self._brewer()])), [])

    def test_candidates_exclude_holder_without_pos(self):
        d = SuspendedJobDiagnoser()
        holder = self._brewer()
        del holder["pos"]
        d.probe_candidates(
            self._brew_state(100, [self._brew_job()], [holder]))
        self.assertEqual(d.probe_candidates(
            self._brew_state(100 + _old(), [self._brew_job()],
                             [holder])), [])

    def test_candidate_footprint_falls_back_to_1x1(self):
        # No building at the job's pos: the probe rect is 1x1 at
        # the job pos, not a skipped candidate.
        d = SuspendedJobDiagnoser()
        job = _job(id=1, type="Dig", pos=[97, 97, 175])
        miner = _citizen(labors=["MINE"], pos=[90, 90, 175])
        d.probe_candidates(_state(tick=100, jobs=[job],
                                  citizens=[miner]))
        found = d.probe_candidates(_state(tick=100 + _old(),
                                          jobs=[job],
                                          citizens=[miner]))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["footprint"],
                         {"x": 97, "y": 97, "z": 175,
                          "width": 1, "height": 1})

    def test_candidates_share_aging_with_observe(self):
        # probe_candidates at tick 100 records first-seen; an
        # observe at tick 100 + old must then see the job as old
        # (pending = old), not as just-seen.
        d = SuspendedJobDiagnoser()
        d.probe_candidates(_state(tick=100, jobs=[_job()]))
        found = d.observe(_state(tick=100 + _old(), jobs=[_job()]))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["cause"], "no_worker")
        self.assertEqual(found[0]["pending_ticks"], _old())

    def test_candidates_rebase_on_tick_backwards(self):
        d = SuspendedJobDiagnoser()
        d.probe_candidates(
            self._brew_state(5000, [self._brew_job()],
                             [self._brewer()]))
        # A reload drops the tick: the job must not suddenly read
        # as 4900 ticks pending.
        self.assertEqual(d.probe_candidates(
            self._brew_state(100, [self._brew_job()],
                             [self._brewer()])), [])

    def _logem_brewer(self):
        # Logem Uzolònul's LIVE record (129 fort,
        # region2-00125-04-12-00129-07-03): id 5073, mood 6,
        # mood_name "Raving", stress 100000 / category 0,
        # labors [BREWER, HERBALIST, MINE, PLANT], idle, sole
        # living citizen. The pos is the fixture still's pos,
        # not Logem's live pos (live pos in PROOF.md) — the
        # filter under test reads mood, not pos.
        return _citizen(id=5073, name="Logem Uzolònul", idle=True,
                        labors=["BREWER", "HERBALIST", "MINE",
                                "PLANT"],
                        pos=[111, 95, 65], mood=6, mood_name="Raving",
                        stress={"level": 100000, "category": 0})

    def _fikod_brewer(self):
        # Fikod Mistêmseng's LIVE record (gen2 fort,
        # gen2-region7-00332-0-00334-05-23): id 4070, mood 6,
        # mood_name "Raving", stress 54111 / category 0,
        # profession Miller, idle. He holds NO counted labor
        # live (MILLER + hauling only), so the BREWER token is
        # the one staged field — the same staging the
        # holder-counts track used when it added MASON to
        # Logem's record. Pos as _logem_brewer.
        return _citizen(id=4070, name="Fikod Mistêmseng",
                        idle=True, labors=["BREWER"],
                        pos=[111, 95, 65], mood=6, mood_name="Raving",
                        profession="Miller",
                        stress={"level": 54111, "category": 0})

    def test_candidates_exclude_insane_only_idle_holder_logem(self):
        # LP-21: Logem is the ONLY idle BREWER holder and he is
        # Raving — the brew job must not become a probe
        # candidate (a probe from his pos would waste the probe
        # and misattribute his stall to pathing).
        d = SuspendedJobDiagnoser()
        state = self._brew_state(100, [self._brew_job()],
                                 [self._logem_brewer()])
        self.assertEqual(d.probe_candidates(state), [])
        found = d.probe_candidates(
            self._brew_state(100 + _old(), [self._brew_job()],
                             [self._logem_brewer()]))
        self.assertEqual(found, [])

    def test_candidates_exclude_insane_only_idle_holder_fikod(self):
        # Same shape on the second fort lineage: Fikod Raving,
        # sole idle BREWER holder (token staged, see helper).
        d = SuspendedJobDiagnoser()
        d.probe_candidates(
            self._brew_state(100, [self._brew_job()],
                             [self._fikod_brewer()]))
        found = d.probe_candidates(
            self._brew_state(100 + _old(), [self._brew_job()],
                             [self._fikod_brewer()]))
        self.assertEqual(found, [])

    def test_candidates_exclude_insane_by_mood_name_only(self):
        # The mood name alone excludes (no mood int on the
        # record) — the same rule as _is_mood_insane.
        d = SuspendedJobDiagnoser()
        holder = self._logem_brewer()
        del holder["mood"]
        holder["mood_name"] = "Melancholy"
        d.probe_candidates(
            self._brew_state(100, [self._brew_job()], [holder]))
        found = d.probe_candidates(
            self._brew_state(100 + _old(), [self._brew_job()],
                             [holder]))
        self.assertEqual(found, [])

    def test_candidates_keep_only_sane_origin_when_mixed(self):
        # An insane idle holder beside a sane idle holder: the
        # job IS a candidate, but only from the sane holder's
        # pos — Logem's pos must not appear as an origin. The
        # sane holder stands at a different pos so the origin
        # is distinguishable.
        d = SuspendedJobDiagnoser()
        holders = [self._logem_brewer(),
                   self._brewer(uid=9322, name="Ustuth Olonrosat",
                                pos=(109, 93, 65))]
        d.probe_candidates(
            self._brew_state(100, [self._brew_job()], holders))
        found = d.probe_candidates(
            self._brew_state(100 + _old(), [self._brew_job()],
                             holders))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["holders"], [
            {"id": 9322, "name": "Ustuth Olonrosat",
             "pos": [109, 93, 65]}])

    def test_candidates_malformed_state_raises(self):
        d = SuspendedJobDiagnoser()
        with self.assertRaises(ValueError):
            d.probe_candidates({"jobs": {"list": []}})
        with self.assertRaises(ValueError):
            d.probe_candidates({"status": {"year_tick": 100}})


class TestDiagnoseWorkerGone(unittest.TestCase):
    def test_worker_gone(self):
        state = _state(citizens=[_citizen(id=1)])
        out = diagnose_job(_job(), state, 0, worker_id=99)
        self.assertEqual(out["cause"], "worker_gone")
        self.assertIn("99", out["detail"])

    def test_worker_present_is_in_progress(self):
        # A worker is assigned and present: in progress, even old,
        # even with no plants in stock.
        state = _state(
            citizens=[_citizen(id=5)],
            buildings=[_building(subtype="Still")],
            stocks={"brewable_plants": 0, "empty_barrels": 0})
        job = _job(type="CustomReaction",
                   reaction="BREW_DRINK_FROM_PLANT")
        out = diagnose_job(job, state, _old(), worker_id=5)
        self.assertIsNone(out)


class TestDiagnoseUnknown(unittest.TestCase):
    def test_unmapped_job_is_unknown_with_checks(self):
        out = diagnose_job(_job(type="StoreItemInStockpile"),
                           _state(), _old())
        self.assertEqual(out["cause"], "unknown")
        self.assertTrue(out["checks"])
        self.assertIn("Inspect the job live", out["suggestion"])

    def test_unknown_names_what_was_checked(self):
        out = diagnose_job(_job(type="StoreItemInStockpile"),
                           _state(), _old())
        joined = " | ".join(out["checks"])
        self.assertIn("suspend flag", joined)
        self.assertIn("worker", joined)
        self.assertIn("labor", joined)

    def test_vg34_construction_starved_by_busy_holder_is_unknown(self):
        # VG-34: a pending ConstructBuilding job whose holder is
        # busy on PickupEquipment (never idle) is NOT silent —
        # the diagnoser's "busy worker is normal queueing" model
        # does not cover a self-replenishing chain, so the stall
        # surfaces here as "unknown" (no labor attributable from
        # the job, no idle holder to blame) with the audit trail,
        # and the planner's rule 1e2 is what acts on it.
        job = _job(id=6001, type="ConstructBuilding",
                   pos=[106, 106, 175])
        citizen = _citizen(id=5073, name="Logem Uzolònul",
                           idle=False,
                           job={"type": "PickupEquipment",
                                "id": 5754, "pos": [29, 22, 180]},
                           labors=["CARPENTER"])
        building = _building(id=22, subtype="Craftsdwarfs",
                             x1=105, y1=105, x2=107, y2=107, z=175,
                             center=[106, 106, 175], jobs=1)
        out = diagnose_job(job, _state(jobs=[job], citizens=[citizen],
                                       buildings=[building]), _old())
        self.assertIsNotNone(out)
        self.assertEqual(out["cause"], "unknown")
        joined = " | ".join(out["checks"])
        self.assertIn("no labor attributable from this job", joined)


class TestDiagnoseMalformed(unittest.TestCase):
    def test_non_dict_job(self):
        with self.assertRaises(TypeError):
            diagnose_job("Dig", _state(), 0)

    def test_missing_id(self):
        with self.assertRaises(ValueError):
            diagnose_job({"type": "Dig"}, _state(), 0)

    def test_non_int_id(self):
        with self.assertRaises(ValueError):
            diagnose_job(_job(id="1"), _state(), 0)

    def test_missing_type(self):
        with self.assertRaises(ValueError):
            diagnose_job({"id": 1}, _state(), 0)

    def test_non_dict_state(self):
        with self.assertRaises(TypeError):
            diagnose_job(_job(), "state", 0)

    def test_negative_pending(self):
        with self.assertRaises(ValueError):
            diagnose_job(_job(), _state(), -1)

    def test_non_int_worker(self):
        with self.assertRaises(ValueError):
            diagnose_job(_job(), _state(), 0, worker_id="x")

    def test_non_str_reaction(self):
        with self.assertRaises(ValueError):
            diagnose_job(_job(reaction=7), _state(), 0)

    def test_non_collection_reachable(self):
        # A string is iterable but not a job-id collection; a
        # dict is a mapping, not a set of ids — both raise.
        with self.assertRaises(TypeError):
            diagnose_job(_job(), _state(), 0, reachable="1")
        with self.assertRaises(TypeError):
            diagnose_job(_job(), _state(), 0, reachable={1: True})

    def test_reachable_non_int_entries_skipped(self):
        # "x" and None inside the set are not job ids — dropped,
        # never counted (same coercion as survival's reachable).
        citizen = _citizen(labors=["MINE"],
                           stress={"level": 0, "category": 3})
        out = diagnose_job(_job(), _state(citizens=[citizen]), _old(),
                           reachable=[1, "x", None])
        self.assertEqual(out["cause"], "unknown")


class TestDiagnoser(unittest.TestCase):
    def test_ages_into_diagnosis_once(self):
        d = SuspendedJobDiagnoser()
        state = _state(tick=100, jobs=[_job()])
        self.assertEqual(d.observe(state), [])
        state = _state(tick=100 + _old(), jobs=[_job()])
        found = d.observe(state)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["cause"], "no_worker")
        # Same state again: no re-report.
        self.assertEqual(d.observe(state), [])
        self.assertEqual(len(d.stuck_now()), 1)
        self.assertEqual(len(d), 1)

    def test_suspended_diagnosed_on_first_observe(self):
        d = SuspendedJobDiagnoser()
        state = _state(tick=100, jobs=[_job(suspend=True)])
        found = d.observe(state)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["cause"], "suspended")

    def test_completed_job_is_pruned(self):
        d = SuspendedJobDiagnoser()
        state = _state(tick=100, jobs=[_job()])
        d.observe(state)
        state = _state(tick=100 + _old(), jobs=[_job()])
        d.observe(state)
        self.assertEqual(len(d.stuck_now()), 1)
        # The job is gone: pruned, no longer stuck.
        d.observe(_state(tick=100 + _old() + 100, jobs=[]))
        self.assertEqual(d.stuck_now(), [])
        self.assertEqual(len(d), 0)

    def test_cause_change_re_reports(self):
        d = SuspendedJobDiagnoser()
        state = _state(tick=100, jobs=[_job()])
        d.observe(state)
        old = _state(tick=100 + _old(), jobs=[_job()])
        first = d.observe(old)
        self.assertEqual(first[0]["cause"], "no_worker")
        # A miner appears and is idle: same job, new cause.
        # Probed, no path: the not_taken verdict needs the probe.
        miner = _citizen(labors=["MINE"])
        changed = _state(tick=100 + _old() + 10, jobs=[_job()],
                         citizens=[miner])
        second = d.observe(changed, probed={1})
        self.assertEqual(len(second), 1)
        self.assertEqual(second[0]["cause"], "not_taken")

    def test_tick_backwards_rebases(self):
        d = SuspendedJobDiagnoser()
        d.observe(_state(tick=5000, jobs=[_job()]))
        # A reload drops the tick: the job must not suddenly read
        # as 4900 ticks pending.
        found = d.observe(_state(tick=100, jobs=[_job()]))
        self.assertEqual(found, [])

    def test_missing_year_tick_raises(self):
        d = SuspendedJobDiagnoser()
        state = _state()
        del state["status"]["year_tick"]
        with self.assertRaises(ValueError):
            d.observe(state)

    def test_missing_jobs_section_raises(self):
        d = SuspendedJobDiagnoser()
        state = _state()
        del state["jobs"]
        with self.assertRaises(ValueError):
            d.observe(state)

    def test_non_dict_state_raises(self):
        d = SuspendedJobDiagnoser()
        with self.assertRaises(TypeError):
            d.observe("nope")

    def test_str_keyed_workers_map(self):
        d = SuspendedJobDiagnoser()
        # Worker 99 (string key) is gone: worker_gone.
        state = _state(tick=100, jobs=[_job()],
                       citizens=[_citizen(id=1)])
        found = d.observe(state, workers={"1": 99})
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["cause"], "worker_gone")

    def test_duplicate_job_id_first_wins(self):
        d = SuspendedJobDiagnoser()
        state = _state(tick=100,
                       jobs=[_job(id=1, suspend=True),
                             _job(id=1, suspend=False)])
        found = d.observe(state)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["cause"], "suspended")

    def test_reset(self):
        d = SuspendedJobDiagnoser()
        d.observe(_state(tick=100, jobs=[_job(suspend=True)]))
        self.assertEqual(len(d), 1)
        d.reset()
        self.assertEqual(len(d), 0)
        self.assertEqual(d.stuck_now(), [])


class TestSuspendedConstructionClearance(unittest.TestCase):
    """VG-35b: a suspended ConstructBuilding job is tracked until
    it ends — the diagnoser reports the clearance (flag cleared
    vs. job gone), not just the appearance."""

    def _cb_job(self, job_id=5953, suspend=True):
        return _job(id=job_id, type="ConstructBuilding",
                    pos=[97, 101, 175], suspend=suspend)

    def _cb_state(self, tick, jobs, buildings=None):
        if buildings is None:
            buildings = [_building(subtype="Craftsdwarfs",
                                   center=[97, 101, 175])]
        return _state(tick=tick, jobs=jobs, buildings=buildings)

    def test_verdict_carries_building_id_and_pos(self):
        out = diagnose_job(
            self._cb_job(),
            self._cb_state(tick=100, jobs=[self._cb_job()]), 0)
        self.assertEqual(out["cause"], "suspended")
        self.assertEqual(out["building_id"], 1)
        self.assertEqual(out["pos"], [97, 101, 175])
        self.assertIn("workshop building 1", out["detail"])

    def test_verdict_building_unknown_without_workshop(self):
        out = diagnose_job(
            self._cb_job(),
            self._cb_state(tick=100, jobs=[self._cb_job()],
                           buildings=[]), 0)
        self.assertIsNone(out["building_id"])
        self.assertIn("workshop building unknown", out["detail"])

    def test_flag_clear_is_a_resumed_clearance(self):
        d = SuspendedJobDiagnoser()
        d.observe(self._cb_state(tick=100,
                                 jobs=[self._cb_job()]))
        self.assertEqual(d.suspended_construction_clearances(), [])
        # Same job, flag now clear, still listed: resumed.
        d.observe(self._cb_state(
            tick=200, jobs=[self._cb_job(suspend=False)]))
        cleared = d.suspended_construction_clearances()
        self.assertEqual(len(cleared), 1)
        self.assertEqual(cleared[0]["outcome"], "resumed")
        self.assertEqual(cleared[0]["job_id"], 5953)
        self.assertEqual(cleared[0]["building_id"], 1)
        self.assertEqual(cleared[0]["pos"], [97, 101, 175])
        self.assertEqual(cleared[0]["first_tick"], 100)
        self.assertEqual(cleared[0]["tick"], 200)
        # The drain empties: a second drain reports nothing.
        self.assertEqual(d.suspended_construction_clearances(), [])
        # And a later observe does not re-report it.
        d.observe(self._cb_state(
            tick=300, jobs=[self._cb_job(suspend=False)]))
        self.assertEqual(d.suspended_construction_clearances(), [])

    def test_job_gone_is_a_gone_clearance(self):
        d = SuspendedJobDiagnoser()
        d.observe(self._cb_state(tick=100,
                                 jobs=[self._cb_job()]))
        # The job leaves the jobs list: gone (cancelled or
        # completed — the daemon disambiguates).
        d.observe(self._cb_state(tick=200, jobs=[]))
        cleared = d.suspended_construction_clearances()
        self.assertEqual(len(cleared), 1)
        self.assertEqual(cleared[0]["outcome"], "gone")
        self.assertEqual(cleared[0]["job_id"], 5953)
        self.assertEqual(cleared[0]["first_tick"], 100)
        self.assertEqual(cleared[0]["tick"], 200)
        self.assertIsNone(cleared[0]["worker_id"])

    def test_still_suspended_reports_no_clearance(self):
        d = SuspendedJobDiagnoser()
        d.observe(self._cb_state(tick=100,
                                 jobs=[self._cb_job()]))
        # Still suspended a tick later: no clearance, and the
        # diagnosis is not re-reported either.
        found = d.observe(self._cb_state(
            tick=200, jobs=[self._cb_job()]))
        self.assertEqual(found, [])
        self.assertEqual(d.suspended_construction_clearances(), [])

    def test_non_construction_suspension_has_no_clearance(self):
        # A suspended Dig clears the same way, but only
        # ConstructBuilding jobs are tracked for clearance —
        # the daemon's construction kinds are workshop-only.
        d = SuspendedJobDiagnoser()
        d.observe(_state(tick=100, jobs=[_job(suspend=True)]))
        d.observe(_state(tick=200, jobs=[_job(suspend=False)]))
        self.assertEqual(d.suspended_construction_clearances(), [])
        d.observe(_state(tick=300, jobs=[]))
        self.assertEqual(d.suspended_construction_clearances(), [])

    def test_never_suspended_job_gone_has_no_clearance(self):
        d = SuspendedJobDiagnoser()
        d.observe(self._cb_state(
            tick=100, jobs=[self._cb_job(suspend=False)]))
        d.observe(self._cb_state(tick=200, jobs=[]))
        self.assertEqual(d.suspended_construction_clearances(), [])

    def test_resumed_then_suspended_again_tracks_again(self):
        d = SuspendedJobDiagnoser()
        d.observe(self._cb_state(tick=100,
                                 jobs=[self._cb_job()]))
        d.observe(self._cb_state(
            tick=200, jobs=[self._cb_job(suspend=False)]))
        self.assertEqual(
            len(d.suspended_construction_clearances()), 1)
        # A NEW suspension of the same job id tracks from the
        # new first tick (a re-suspension, not a continuation).
        found = d.observe(self._cb_state(
            tick=300, jobs=[self._cb_job()]))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["cause"], "suspended")
        d.observe(self._cb_state(
            tick=400, jobs=[self._cb_job(suspend=False)]))
        cleared = d.suspended_construction_clearances()
        self.assertEqual(len(cleared), 1)
        self.assertEqual(cleared[0]["first_tick"], 300)

    def test_reset_clears_tracking(self):
        d = SuspendedJobDiagnoser()
        d.observe(self._cb_state(tick=100,
                                 jobs=[self._cb_job()]))
        d.reset()
        # No clearance can follow a reset: the record is gone.
        d.observe(self._cb_state(
            tick=200, jobs=[self._cb_job(suspend=False)]))
        self.assertEqual(d.suspended_construction_clearances(), [])


class TestTablesGrounded(unittest.TestCase):
    """The module's tables are grounded in the live runtime fixture
    and in the harness's own JOB_SPECS / JOB_MATERIALS. If the
    fixture or the source tables change, these fail loudly instead
    of letting the diagnosis drift."""

    @classmethod
    def setUpClass(cls):
        fixture = Path(__file__).resolve().parent / "fixtures" / \
            "runtime-enums-0.47.05-r8.json"
        cls.enums = json.loads(fixture.read_text())

    def test_labors_are_real_unit_labors(self):
        labors = set(self.enums["unit_labors"])
        for labor in set(suspended_job._JOB_LABOR.values()):
            self.assertIn(labor, labors, labor)

    def test_job_types_are_real(self):
        types = set(self.enums["job_types"])
        for (job_type, _reaction) in suspended_job._JOB_LABOR:
            self.assertIn(job_type, types, job_type)
        for (job_type, _reaction) in suspended_job._JOB_MATERIALS:
            self.assertIn(job_type, types, job_type)

    def test_workshop_subtypes_are_real(self):
        subtypes = set(self.enums["workshop_types"])
        for subtype in set(suspended_job._REACTION_WORKSHOP.values()):
            self.assertIn(subtype, subtypes, subtype)
        for subtype in set(suspended_job._TYPE_WORKSHOP.values()):
            self.assertIn(subtype, subtypes, subtype)

    def test_labor_agrees_with_job_specs(self):
        from dfagent_harness.actions import JOB_SPECS

        skill_to_labor = {"BREWING": "BREWER", "CARPENTRY": "CARPENTER",
                          "COOK": "COOK", "MASONRY": "MASON",
                          "DETAILSTONE": "DETAIL",
                          "STONECRAFT": "STONE_CRAFT",
                          "WEAVING": "WEAVER",
                          "CLOTHESMAKING": "CLOTHESMAKER",
                          "MECHANICS": "MECHANIC",
                          "WOOD_BURNING": "BURN_WOOD",
                          "SMELT": "SMELT",
                          "FORGE_WEAPON": "FORGE_WEAPON",
                          "METALCRAFT": "METAL_CRAFT",
                          "BLACKSMITH": "FORGE_FURNITURE",
                          "MILK": "MILK", "SHEARING": "SHEARER",
                          "BUTCHER": "BUTCHER",
                          "PROCESSFISH": "CLEAN_FISH", "GELD": "GELD",
                          "WOODCRAFT": "WOOD_CRAFT",
                          "POTASH_MAKING": "POTASH_MAKING",
                          "LYE_MAKING": "LYE_MAKING"}
        for _name, spec in JOB_SPECS.items():
            reaction = spec.get("reaction_name")
            skill = spec.get("skill")
            if skill is None:
                # A job with no df.job_skill (PullLever,
                # live-verified: the fixture's job_skills has no
                # LEVER/PULL entry): the labor is the unit_labor
                # itself, keyed by the live job-type name.
                job_type = {149: "PullLever"}.get(spec["job_type"])
                got = suspended_job._JOB_LABOR.get((job_type, None))
                self.assertEqual(got, "PULL_LEVER",
                                 f"{spec['job_type']}: labor {got} "
                                 f"!= PULL_LEVER")
                continue
            expected = skill_to_labor[skill]
            if _name in ("construct_blocks",
                         "construct_blocks_wood"):
                # ConstructBlocks labor is workshop-determined
                # (R2-21 remainder): mason MASON, carpenter
                # CARPENTER, unattributed without state.
                subtype = ("Masons" if _name
                           == "construct_blocks"
                           else "Carpenters")
                state = {"buildings": {"list": [
                    {"type": "Workshop", "subtype": subtype,
                     "x1": 0, "y1": 0, "x2": 2, "y2": 2,
                     "z": 175}]}}
                job = {"type": "ConstructBlocks",
                       "pos": [1, 1, 175]}
                self.assertEqual(
                    suspended_job._labor_for(job, state), expected)
                self.assertIsNone(suspended_job._labor_for(job))
                continue
            if _name == "make_stone_door":
                # ConstructDoor labor is workshop-determined
                # (seal-limits): mason stone door MASON,
                # unattributed without state.
                state = {"buildings": {"list": [
                    {"type": "Workshop", "subtype": "Masons",
                     "x1": 0, "y1": 0, "x2": 2, "y2": 2,
                     "z": 175}]}}
                job = {"type": "ConstructDoor",
                       "pos": [1, 1, 175]}
                self.assertEqual(
                    suspended_job._labor_for(job, state), expected)
                self.assertIsNone(suspended_job._labor_for(job))
                continue
            if _name in ("make_cage", "make_metal_cage"):
                # MakeCage labor is workshop-determined
                # (RR4-2): carpenter CARPENTER, forge
                # FORGE_FURNITURE, unattributed without state.
                subtype = ("Carpenters" if _name == "make_cage"
                           else "MetalsmithsForge")
                state = {"buildings": {"list": [
                    {"type": "Workshop", "subtype": subtype,
                     "x1": 0, "y1": 0, "x2": 2, "y2": 2,
                     "z": 175}]}}
                job = {"type": "MakeCage", "pos": [1, 1, 175]}
                self.assertEqual(
                    suspended_job._labor_for(job, state), expected)
                self.assertIsNone(suspended_job._labor_for(job))
                continue
            if _name in ("make_coffin", "make_casket"):
                # ConstructCoffin labor is workshop-determined
                # (live 2026-12-12): resolved from the building
                # at the job pos, unattributed without state.
                subtype = ("Masons" if _name == "make_coffin"
                           else "Carpenters")
                state = {"buildings": {"list": [
                    {"type": "Workshop", "subtype": subtype,
                     "x1": 0, "y1": 0, "x2": 2, "y2": 2,
                     "z": 175}]}}
                job = {"type": "ConstructCoffin",
                       "pos": [1, 1, 175]}
                self.assertEqual(
                    suspended_job._labor_for(job, state), expected)
                self.assertIsNone(suspended_job._labor_for(job))
                continue
            if reaction is None:
                # Plain job (cook): keyed by type.
                job_type = {115: "PrepareMeal", 212: "ConstructSlab",
                            213: "EngraveSlab",
                            83: "MakeCrafts",
                            116: "WeaveCloth", 118: "MakeShoes",
                            101: "MakeArmor", 103: "MakePants",
                            117: "MakeGloves",
                            102: "MakeHelm",
                            203: "ConstructQuern",
                            204: "ConstructMillstone",
                            141: "ConstructMechanisms",
                            186: "MakeCharcoal",
                            187: "MakeAsh",
                            90: "SmeltOre",
                            97: "MakeWeapon",
                            81: "ConstructBlocks",
                            195: "MakePipeSection",
                            142: "MakeTrapComponent",
                            121: "MakeChain",
                            120: "MakeCage",
                            73: "ConstructCoffin",
                            69: "ConstructDoor",
                            109: "MilkCreature",
                            214: "ShearCreature",
                            185: "SlaughterAnimal",
                            106: "PrepareRawFish", 231: "GeldAnimal",
                            218: "MakeTool",
                            191: "MakePotashFromAsh",
                            188: "MakeLye"}.get(
                                spec["job_type"])
                got = suspended_job._JOB_LABOR.get((job_type, None))
            else:
                got = suspended_job._JOB_LABOR.get(
                    ("CustomReaction", reaction))
            self.assertEqual(got, expected,
                             f"{reaction or spec['job_type']}: "
                             f"labor {got} != {expected}")

    def test_materials_agree_with_job_materials(self):
        from dfagent_harness.actions import JOB_SPECS
        from dfagent_harness.materials import JOB_MATERIALS

        for name, spec in JOB_SPECS.items():
            reaction = spec.get("reaction_name")
            if reaction is None:
                job_type = {115: "PrepareMeal", 212: "ConstructSlab",
                            213: "EngraveSlab",
                            83: "MakeCrafts",
                            149: "PullLever",
                            73: "ConstructCoffin",
                            69: "ConstructDoor",
                            116: "WeaveCloth", 118: "MakeShoes",
                            101: "MakeArmor", 103: "MakePants",
                            117: "MakeGloves",
                            102: "MakeHelm",
                            203: "ConstructQuern",
                            204: "ConstructMillstone",
                            141: "ConstructMechanisms",
                            186: "MakeCharcoal",
                            187: "MakeAsh",
                            90: "SmeltOre",
                            81: "ConstructBlocks",
                            195: "MakePipeSection",
                            142: "MakeTrapComponent",
                            121: "MakeChain",
                            120: "MakeCage",
                            97: "MakeWeapon",
                            109: "MilkCreature",
                            214: "ShearCreature",
                            185: "SlaughterAnimal",
                            106: "PrepareRawFish", 231: "GeldAnimal",
                            218: "MakeTool",
                            191: "MakePotashFromAsh",
                            188: "MakeLye"}.get(
                                spec["job_type"])
                mine = suspended_job._JOB_MATERIALS.get((job_type, None))
            else:
                mine = suspended_job._JOB_MATERIALS.get(
                    ("CustomReaction", reaction))
            self.assertIsNotNone(mine, f"{name}: no material row")
            mine_keys = [row[0] for row in mine]
            want_keys = [row["stock"] for row in JOB_MATERIALS[name]]
            if name in ("make_coffin", "make_casket",
                        "construct_blocks",
                        "construct_blocks_wood",
                        "make_cage", "make_metal_cage"):
                # One job type, two materials: the alternatives
                # table is the diagnosis row; each spec's
                # material must be one of its sets.
                alt = suspended_job._JOB_MATERIAL_ALTERNATIVES[
                    "MakeCage" if "cage" in name else
                    "ConstructCoffin" if name.startswith("make_")
                    else "ConstructBlocks"]
                self.assertIn(want_keys,
                              [[row[0] for row in s] for s in alt])
                continue
            self.assertEqual(mine_keys, want_keys,
                             f"{name}: stocks {mine_keys} != {want_keys}")

    def test_insane_check_is_the_canonical_helper(self):
        """lp21-shared-helper: suspended_job._is_mood_insane IS
        moods.is_insane — the local copy is deleted, so there
        is nothing left to drift (replaces the VG-49 drift
        test). A drift here misdiagnoses an insane dwarf's
        stall as a path problem (or vice versa)."""
        from dfagent_harness import moods

        self.assertIs(suspended_job._is_mood_insane,
                      moods.is_insane)

    def test_material_alternatives_agree_with_job_alternatives(self):
        """LP-26: _JOB_MATERIAL_ALTERNATIVES tracks
        materials.JOB_MATERIAL_ALTERNATIVES set by set (job_type
        -> JOB_SPECS name via the fixture job_type numbers). A
        drift here misdiagnoses a stuck wood craft as "needs 1
        stone" — the exact misdiagnosis this track exists to
        remove."""
        from dfagent_harness.actions import JOB_SPECS
        from dfagent_harness.materials import JOB_MATERIAL_ALTERNATIVES

        for name, alt_sets in JOB_MATERIAL_ALTERNATIVES.items():
            spec = JOB_SPECS[name]
            job_type = {115: "PrepareMeal", 212: "ConstructSlab",
                        213: "EngraveSlab",
                        83: "MakeCrafts",
                        149: "PullLever",
                        73: "ConstructCoffin"}.get(spec["job_type"])
            mine = suspended_job._JOB_MATERIAL_ALTERNATIVES.get(job_type)
            self.assertIsNotNone(
                mine, f"{name}: no alternatives row")
            mine_keys = [[row[0] for row in s] for s in mine]
            want_keys = [[row["stock"] for row in s]
                         for s in alt_sets]
            self.assertEqual(mine_keys, want_keys,
                             f"{name}: alt stocks {mine_keys} != "
                             f"{want_keys}")
        # And the reverse: every local alternatives row maps to a
        # JOB_SPECS job the materials table knows.
        _type_by_num = {115: "PrepareMeal", 212: "ConstructSlab",
                        213: "EngraveSlab", 83: "MakeCrafts",
                        149: "PullLever",
                        73: "ConstructCoffin"}
        _known_types = {_type_by_num[JOB_SPECS[name]["job_type"]]
                        for name in JOB_MATERIAL_ALTERNATIVES}
        # ConstructCoffin: alternatives live here (stone OR
        # wood by workshop); materials splits it into
        # make_coffin/make_casket, so no alternatives row there.
        _known_types.add("ConstructCoffin")
        # ConstructBlocks: same split (construct_blocks stone /
        # construct_blocks_wood wood, R2-21 remainder).
        _known_types.add("ConstructBlocks")
        # ConstructDoor: same split (make_door wood /
        # make_stone_door stone, seal-limits).
        _known_types.add("ConstructDoor")
        # MakeCage: same split (make_cage wood /
        # make_metal_cage metal, RR4-2).
        _known_types.add("MakeCage")
        for job_type in suspended_job._JOB_MATERIAL_ALTERNATIVES:
            self.assertIn(job_type, _known_types,
                          f"{job_type}: alternatives row with no "
                          f"materials counterpart")


class TestSuppressEligibility(unittest.TestCase):
    """Part (b) v1 eligibility (design §6.2): cause not_taken
    or unknown, pending at least AUTO_SUPPRESS_AFTER_TICKS
    (4800), never a ConstructBuilding. Fixture values are the
    live S1 ones (design §2): brew jobs 4560–4564, tick
    302453, 3305 ticks unassigned, Rîsen idle with BREWER."""

    def _diagnosis(self, **over):
        diagnosis = {"job_id": 4560, "job_type": "CustomReaction",
                     "reaction": "BREW_DRINK_FROM_PLANT",
                     "cause": "not_taken", "pending_ticks": 4800}
        diagnosis.update(over)
        return diagnosis

    def test_threshold_is_twice_stuck_gate(self):
        self.assertEqual(
            suspended_job.AUTO_SUPPRESS_AFTER_TICKS,
            2 * STUCK_AFTER_TICKS)

    def test_eligible_at_threshold(self):
        self.assertTrue(suspended_job.eligible_for_suppression(
            self._diagnosis()))

    def test_not_eligible_one_tick_early(self):
        self.assertFalse(suspended_job.eligible_for_suppression(
            self._diagnosis(pending_ticks=4799)))

    def test_unknown_is_eligible(self):
        self.assertTrue(suspended_job.eligible_for_suppression(
            self._diagnosis(cause="unknown")))

    def test_eligibility_table(self):
        # Every other cause is explicitly NOT eligible.
        for cause in ("suspended", "worker_gone",
                      "workshop_missing", "no_material",
                      "no_worker", "breaking_point"):
            self.assertFalse(
                suspended_job.eligible_for_suppression(
                    self._diagnosis(cause=cause, pending_ticks=9000)),
                cause)

    def test_construction_never_eligible(self):
        self.assertFalse(suspended_job.eligible_for_suppression(
            self._diagnosis(job_type="ConstructBuilding",
                            reaction=None, pending_ticks=9000)))

    def test_malformed_rows_are_not_eligible(self):
        for bad in (None, "nope", [], {},
                    self._diagnosis(job_id="4560"),
                    self._diagnosis(job_id=None),
                    self._diagnosis(job_type=None),
                    self._diagnosis(job_type=""),
                    self._diagnosis(pending_ticks="4800"),
                    self._diagnosis(pending_ticks=-1),
                    self._diagnosis(cause=None)):
            self.assertFalse(
                suspended_job.eligible_for_suppression(bad), bad)


class TestSelectSuppressions(unittest.TestCase):
    """Part (b) v1 selection (design §6.2): at most 3 per tick,
    oldest first, deterministic on ties."""

    def _diagnosis(self, job_id, pending, **over):
        diagnosis = {"job_id": job_id, "job_type": "CustomReaction",
                     "reaction": "BREW_DRINK_FROM_PLANT",
                     "cause": "not_taken", "pending_ticks": pending}
        diagnosis.update(over)
        return diagnosis

    def test_cap_three_oldest_first(self):
        stuck = [self._diagnosis(4560 + i, 4800 + i * 100)
                 for i in range(5)]
        got = suspended_job.select_suppressions(stuck)
        self.assertEqual([d["job_id"] for d in got],
                         [4564, 4563, 4562])

    def test_cap_is_a_parameter(self):
        stuck = [self._diagnosis(4560 + i, 4800 + i)
                 for i in range(5)]
        self.assertEqual(
            len(suspended_job.select_suppressions(stuck, limit=1)),
            1)

    def test_ineligible_filtered_before_cap(self):
        # Four ineligible rows must not eat the cap: only the
        # one eligible row suppresses.
        stuck = [self._diagnosis(4600 + i, 9000, cause="no_material")
                 for i in range(4)]
        stuck.append(self._diagnosis(4560, 4800))
        got = suspended_job.select_suppressions(stuck)
        self.assertEqual([d["job_id"] for d in got], [4560])

    def test_ties_break_by_job_id(self):
        stuck = [self._diagnosis(4562, 5000),
                 self._diagnosis(4560, 5000),
                 self._diagnosis(4561, 5000)]
        got = suspended_job.select_suppressions(stuck)
        self.assertEqual([d["job_id"] for d in got],
                         [4560, 4561, 4562])

    def test_malformed_input_degrades(self):
        self.assertEqual(suspended_job.select_suppressions(None), [])
        self.assertEqual(suspended_job.select_suppressions("nope"),
                         [])
        self.assertEqual(
            suspended_job.select_suppressions([None, "x", {}]), [])
        self.assertEqual(
            suspended_job.select_suppressions(
                [self._diagnosis(4560, 4800)], limit="three"),
            [self._diagnosis(4560, 4800)])


class TestSuppressionSite(unittest.TestCase):
    """Part (b) v1 site derivation: the workshop subtype from
    the job's reaction/type, the building id from the building
    at the job's position — Still #5 for the live brew jobs
    (design §2)."""

    def _state(self, buildings):
        return _state(buildings=buildings)

    def test_brew_at_still_five(self):
        job = _job(id=4560, type="CustomReaction",
                   reaction="BREW_DRINK_FROM_PLANT",
                   pos=[97, 101, 175])
        state = self._state(
            buildings=[_building(id=5, subtype="Still",
                                 x1=95, y1=95, x2=99, y2=108,
                                 z=175, center=[97, 101, 175])])
        self.assertEqual(suspended_job.suppression_site(job, state),
                         {"workshop": "Still", "building_id": 5})

    def test_no_building_at_pos_is_unknown_site(self):
        job = _job(id=4560, type="CustomReaction",
                   reaction="BREW_DRINK_FROM_PLANT",
                   pos=[97, 101, 175])
        self.assertEqual(
            suspended_job.suppression_site(job, self._state([])),
            {"workshop": "Still", "building_id": None})

    def test_wrong_subtype_at_pos_names_no_building(self):
        # The Still is gone; a Kitchen stands at the pos — the
        # job's workshop is gone, so no building id is named.
        job = _job(id=4560, type="CustomReaction",
                   reaction="BREW_DRINK_FROM_PLANT",
                   pos=[97, 101, 175])
        state = self._state(
            buildings=[_building(id=9, subtype="Kitchen",
                                 x1=95, y1=95, x2=99, y2=108,
                                 z=175, center=[97, 101, 175])])
        self.assertEqual(suspended_job.suppression_site(job, state),
                         {"workshop": "Still", "building_id": None})

    def test_designation_job_has_no_workshop(self):
        job = _job(id=3300, type="GatherPlants", pos=[70, 70, 55])
        self.assertEqual(
            suspended_job.suppression_site(job, self._state([])),
            {"workshop": None, "building_id": None})

    def test_malformed_input_degrades(self):
        self.assertEqual(
            suspended_job.suppression_site(None, self._state([])),
            {"workshop": None, "building_id": None})
        self.assertEqual(
            suspended_job.suppression_site(_job(), None),
            {"workshop": None, "building_id": None})


class TestPruneSuppressed(unittest.TestCase):
    """Part (b) v1 registry pruning (design §6.5): a suppressed
    job that leaves the list is ``gone``; one whose flag reads
    clear is ``resumed``; a still-suspended job is kept."""

    def _record(self, job_id, **over):
        record = {"job_id": job_id, "job_type": "CustomReaction",
                  "reaction": "BREW_DRINK_FROM_PLANT",
                  "cause": "not_taken", "workshop": "Still",
                  "building_id": 5, "first_suppressed_tick": 100,
                  "pending_ticks_at_suppression": 4800}
        record.update(over)
        return record

    def test_gone_and_resumed_and_kept(self):
        registry = {4560: self._record(4560),
                    4561: self._record(4561),
                    4562: self._record(4562)}
        jobs = [_job(id=4560, suspend=True),
                _job(id=4561, suspend=False)]
        kept, clearances = suspended_job.prune_suppressed(registry,
                                                          jobs)
        self.assertEqual(list(kept), [4560])
        self.assertEqual(
            [(c["job_id"], c["outcome"]) for c in clearances],
            [(4561, "resumed"), (4562, "gone")])
        # The clearance carries the record, for the journal.
        self.assertEqual(clearances[0]["workshop"], "Still")
        self.assertEqual(clearances[1]["building_id"], 5)

    def test_suspended_field_name_honoured(self):
        job = _job(id=4560)
        del job["suspend"]
        job["suspended"] = True
        kept, clearances = suspended_job.prune_suppressed(
            {4560: self._record(4560)}, [job])
        self.assertEqual(list(kept), [4560])
        self.assertEqual(clearances, [])

    def test_non_list_jobs_list_prunes_nothing(self):
        # A failed collect must not mass-clear the registry.
        registry = {4560: self._record(4560)}
        kept, clearances = suspended_job.prune_suppressed(
            registry, None)
        self.assertEqual(kept, registry)
        self.assertEqual(clearances, [])
        kept, clearances = suspended_job.prune_suppressed(
            registry, "nope")
        self.assertEqual(kept, registry)
        self.assertEqual(clearances, [])

    def test_malformed_registry_and_jobs_degrade(self):
        kept, clearances = suspended_job.prune_suppressed(
            "nope", [])
        self.assertEqual((kept, clearances), ({}, []))
        kept, clearances = suspended_job.prune_suppressed(
            {4560: "not a dict"}, [])
        self.assertEqual(kept, {})
        self.assertEqual(
            [(c["job_id"], c["outcome"]) for c in clearances],
            [(4560, "gone")])
        kept, clearances = suspended_job.prune_suppressed(
            {4560: self._record(4560)},
            ["not a dict", _job(id="4560", suspend=True)])
        self.assertEqual(kept, {})
        self.assertEqual(
            [(c["job_id"], c["outcome"]) for c in clearances],
            [(4560, "gone")])


class TestDiagnoserSuppressedSet(unittest.TestCase):
    """Part (b) v1 diagnoser handover (design §6.5): the
    suppressed id set handed to observe() excludes those jobs
    from stuck_now() — one job, one line — while the diagnoser
    keeps ageing them."""

    def _brew_state(self, tick, job_ids=(4560, 4561)):
        # Live shape (design §2): brew jobs at a Still, Rîsen
        # idle with BREWER. Stocks carry no keys, so the
        # no-material check skips and the idle brewer yields
        # not_taken — probed, no path (the verdict needs the
        # probe behind it).
        brewer = _citizen(id=1, name="Rîsen Erithkûbuk",
                          labors=["BREWER"])
        jobs = [_job(id=job_id, type="CustomReaction",
                     reaction="BREW_DRINK_FROM_PLANT",
                     pos=[97, 101, 175])
                for job_id in job_ids]
        buildings = [_building(id=5, subtype="Still",
                               x1=95, y1=95, x2=99, y2=108, z=175,
                               center=[97, 101, 175])]
        return _state(tick=tick, jobs=jobs, citizens=[brewer],
                      buildings=buildings)

    def test_suppressed_excluded_from_stuck_now(self):
        d = SuspendedJobDiagnoser()
        d.observe(self._brew_state(tick=100))
        found = d.observe(self._brew_state(
            tick=100 + suspended_job.AUTO_SUPPRESS_AFTER_TICKS),
            probed={4560, 4561})
        self.assertEqual(len(found), 2)
        self.assertTrue(all(f["cause"] == "not_taken"
                            for f in found))
        # Suppress one: it leaves stuck_now, the other stays.
        d.observe(self._brew_state(tick=100 + 4800),
                  suppressed={4560})
        stuck = d.stuck_now()
        self.assertEqual([s["job_id"] for s in stuck], [4561])

    def test_ageing_continues_while_suppressed(self):
        d = SuspendedJobDiagnoser()
        d.observe(self._brew_state(tick=100))
        d.observe(self._brew_state(tick=100 + 4800),
                  suppressed={4560, 4561})
        self.assertEqual(d.stuck_now(), [])
        # The set is per observe call: without it the jobs are
        # stuck again, and their pending time kept growing.
        later = d.observe(self._brew_state(tick=100 + 9600))
        self.assertEqual(later, [])
        stuck = d.stuck_now()
        self.assertEqual(len(stuck), 2)
        self.assertTrue(all(s["pending_ticks"] == 9600
                            for s in stuck))

    def test_malformed_suppressed_raises(self):
        d = SuspendedJobDiagnoser()
        with self.assertRaises(TypeError):
            d.observe(self._brew_state(tick=100), suppressed=4560)
        # A non-int entry inside the set is skipped, never
        # counted.
        d.observe(self._brew_state(tick=100),
                  suppressed={4560, "nope", None})
        self.assertEqual(d._suppressed_ids, {4560})

    def test_reset_clears_suppressed_set(self):
        d = SuspendedJobDiagnoser()
        d.observe(self._brew_state(tick=100), suppressed={4560})
        d.reset()
        self.assertEqual(d._suppressed_ids, set())
        self.assertEqual(d.stuck_now(), [])



class TestDiagnosePatientBreakingLP5(unittest.TestCase):
    """LP-5: RecoverWounded/GiveWater sat "unknown" because the
    only able dwarf was the patient (busy Resting, so not idle)
    or breaking. The cause must be named at the root."""

    def _patient(self, breaking=True, labors=("RECOVER_WOUNDED",),
                 **over):
        citizen = _citizen(
            id=5073, name="Logem Uzolònul", idle=False,
            job={"type": "Rest", "id": 9, "pos": [97, 97, 175]},
            labors=list(labors),
            stress=({"level": 100000, "category": 0} if breaking
                    else {"level": 0, "category": 3}),
            wound_count=1, wounds=[{"id": 1, "parts": 2}])
        citizen.update(over)
        return citizen

    def test_sole_breaking_patient_is_named_not_unknown(self):
        for job_type in ("RecoverWounded", "GiveWater",
                         "ConstructBuilding"):
            with self.subTest(job_type=job_type):
                out = diagnose_job(
                    _job(id=5800, type=job_type),
                    _state(citizens=[self._patient()]), _old())
                self.assertEqual(out["cause"], "breaking_point")
                self.assertIn("patient (resting", out["detail"])
                self.assertIn("breaking point", out["detail"])
                self.assertNotIn("none of the known causes",
                                 out["detail"])
                # Never auto-suppressed: the fix is recovery,
                # not suspending the hospital job.
                out["pending_ticks"] = 99999
                self.assertFalse(eligible_for_suppression(out))

    def test_sole_sane_patient_is_no_able_worker(self):
        # A sane resting patient is not at breaking point; the
        # cause name must not claim he is.
        for job_type in ("RecoverWounded", "GiveWater"):
            with self.subTest(job_type=job_type):
                out = diagnose_job(
                    _job(id=5800, type=job_type),
                    _state(citizens=[self._patient(breaking=False)]),
                    _old())
                self.assertEqual(out["cause"], "no_able_worker")
                self.assertIn("patient (resting, 1 wound(s))",
                              out["detail"])

    def test_patient_without_labor_is_not_no_worker(self):
        # Nobody holds RECOVER_WOUNDED and the only citizen is
        # the patient: "enable the labor" on him is futile, so
        # the dwarf-side cause pre-empts no_worker.
        out = diagnose_job(
            _job(id=5800, type="RecoverWounded"),
            _state(citizens=[self._patient(breaking=False,
                                           labors=())]),
            _old())
        self.assertEqual(out["cause"], "no_able_worker")
        self.assertIn("would not help", out["detail"])
        self.assertNotIn("labor_toggle", out["suggestion"])

    def test_able_citizen_without_labor_still_no_worker(self):
        able = _citizen(id=2, name="Able", labors=[],
                        stress={"level": 0, "category": 3})
        out = diagnose_job(
            _job(id=5800, type="RecoverWounded"),
            _state(citizens=[self._patient(breaking=False,
                                           labors=()), able]),
            _old())
        self.assertEqual(out["cause"], "no_worker")

    def test_able_idle_holder_rules_over_patient(self):
        # A second, able holder can recover the patient: the
        # stall is not dwarf-side.
        able = _citizen(id=2, name="Able",
                        labors=["RECOVER_WOUNDED"],
                        stress={"level": 0, "category": 3})
        out = diagnose_job(
            _job(id=5800, type="RecoverWounded"),
            _state(citizens=[self._patient(breaking=False), able]),
            _old(), probed={5800})
        self.assertEqual(out["cause"], "not_taken")

    def test_breaking_holder_on_self_care_job_is_blocked(self):
        holder = _citizen(
            id=5073, name="Logem", idle=False,
            job={"type": "Eat", "id": 9, "pos": [97, 97, 175]},
            labors=["MINE"],
            stress={"level": 100000, "category": 0})
        out = diagnose_job(_job(), _state(citizens=[holder]),
                           _old())
        self.assertEqual(out["cause"], "breaking_point")

    def test_breaking_holder_busy_on_work_is_queue(self):
        # VG-34 guard: busy on a work job, his queue explains
        # the wait — no dwarf-side verdict.
        holder = _citizen(
            id=5073, name="Logem", idle=False,
            job={"type": "FellTree", "id": 9, "pos": [97, 97, 175]},
            labors=["MINE"],
            stress={"level": 100000, "category": 0})
        self.assertIsNone(
            diagnose_job(_job(), _state(citizens=[holder]),
                         _old()))

    def test_blocked_idle_plus_able_busy_holder_is_queue(self):
        # One breaking idle holder does not explain the stall
        # while an able holder is busy working: the job waits
        # in the able holder's queue.
        breaking = _citizen(
            id=1, name="Breaking", labors=["MINE"],
            stress={"level": 100000, "category": 0})
        able_busy = _citizen(
            id=2, name="Able", idle=False,
            job={"type": "Dig", "id": 9, "pos": [90, 90, 175]},
            labors=["MINE"],
            stress={"level": 0, "category": 3})
        self.assertIsNone(diagnose_job(
            _job(), _state(citizens=[breaking, able_busy]),
            _old()))

    def test_wounded_idle_holder_is_not_a_patient(self):
        # Wounds alone do not block: a minorly wounded idle
        # dwarf still works. Only a Rest job is patient evidence.
        holder = _citizen(
            labors=["MINE"], wound_count=2,
            wounds=[{"id": 1, "parts": 1}],
            stress={"level": 0, "category": 3})
        out = diagnose_job(_job(), _state(citizens=[holder]),
                           _old(), probed={1})
        self.assertEqual(out["cause"], "not_taken")

    def test_malformed_patient_fields_never_raise(self):
        cases = [
            # (citizen overrides, expected cause)
            ({"wound_count": "one", "wounds": "x"},
             "no_able_worker"),
            ({"wound_count": True, "wounds": None},
             "no_able_worker"),
            ({"wound_count": -3, "wounds": []},
             "no_able_worker"),
            ({"job": "Rest"}, "unknown"),
            ({"job": {"type": 7}}, "unknown"),
            ({"job": None, "idle": "yes"}, "unknown"),
        ]
        for over, want in cases:
            with self.subTest(over=over):
                citizen = self._patient(breaking=False, **over)
                out = diagnose_job(
                    _job(id=5800, type="GiveWater"),
                    _state(citizens=[citizen]), _old())
                self.assertEqual(out["cause"], want)

    def test_breaking_idle_holder_is_not_probe_candidate(self):
        # LP-5/LP-21: probing a path from a breaking dwarf
        # misattributes his stall to pathing.
        d = SuspendedJobDiagnoser()
        holder = _citizen(
            labors=["MINE"], pos=[90, 90, 175],
            stress={"level": 100000, "category": 0})
        d.probe_candidates(_state(tick=100, jobs=[_job()],
                                  citizens=[holder]))
        self.assertEqual(
            d.probe_candidates(
                _state(tick=100 + _old(), jobs=[_job()],
                       citizens=[holder])), [])


if __name__ == "__main__":
    unittest.main()


class TestAncientSuspendedJanitor(unittest.TestCase):
    """suspended-job-churn (2026-12-13): live shapes from the
    S2 journal / scratch copy of the live save — GatherPlants
    #847 at [179,158,55] and #872 at [174,126,55], both
    suspend=true, live brewable shrubs at their tiles, idle
    HERBALIST Rakust Alnistun #10164 (stress category 3);
    model decisions 885-890 burned on clearing their flags at
    ages 214090-276492 ticks."""

    def _gather(self, **over):
        job = {"id": 847, "type": "GatherPlants", "reaction": "",
               "pos": [179, 158, 55], "suspend": True,
               "job_item_count": 0}
        job.update(over)
        return job

    def _rakust(self, **over):
        citizen = _citizen(
            id=10164, name="Rakust Alnistun", idle=True, job=None,
            labors=["HERBALIST"], pos=[98, 101, 55],
            stress={"level": 0, "category": 3},
            mood=-1, mood_name="none")
        citizen.update(over)
        return citizen

    def test_ancient_orphan_gather_resumes(self):
        state = _state(jobs=[self._gather()],
                       citizens=[self._rakust()])
        out = suspended_job.ancient_suspended_verdict(
            self._gather(), state, 217138, target_viable=True)
        self.assertEqual(out["verdict"], "resume")
        self.assertEqual(out["job_id"], 847)

    def test_dead_target_cancels(self):
        state = _state(citizens=[self._rakust()])
        out = suspended_job.ancient_suspended_verdict(
            self._gather(), state, 217138, target_viable=False)
        self.assertEqual(out["verdict"], "cancel")

    def test_no_holder_cancels_designation(self):
        state = _state(citizens=[self._rakust(labors=[])])
        out = suspended_job.ancient_suspended_verdict(
            self._gather(), state, 217138)
        self.assertEqual(out["verdict"], "cancel")
        self.assertIn("HERBALIST", out["reason"])

    def test_stale_workshop_job_quarantines_never_cancels(self):
        # No safe cancel route for a workshop job (VG-21):
        # quarantine, never removeJob.
        job = _job(id=719, type="CustomReaction",
                   reaction="BREW_DRINK_FROM_PLANT",
                   pos=[97, 101, 55], suspend=True)
        state = _state(citizens=[_citizen(
            id=10127, labors=[], stress={"category": 3},
            mood=-1, mood_name="none")], buildings=[])
        out = suspended_job.ancient_suspended_verdict(
            job, state, 50000)
        self.assertEqual(out["verdict"], "quarantine")

    def test_owned_construction_and_quarantined_left_alone(self):
        state = _state(citizens=[self._rakust()])
        # VG-35: an eat-map-owned job is the eat rule's to resume.
        self.assertIsNone(
            suspended_job.ancient_suspended_verdict(
                self._gather(), state, 217138, owned_ids={847}))
        # Already suppression-quarantined: one job, one line.
        self.assertIsNone(
            suspended_job.ancient_suspended_verdict(
                self._gather(), state, 217138,
                suppressed_ids={847}))
        # ConstructBuilding is rule 1e3's (VG-35b).
        self.assertIsNone(
            suspended_job.ancient_suspended_verdict(
                self._gather(type="ConstructBuilding"), state,
                217138))

    def test_young_unknown_age_and_worker_left_alone(self):
        state = _state(citizens=[self._rakust()])
        young = suspended_job.ANCIENT_SUSPENDED_AFTER_TICKS - 1
        self.assertIsNone(
            suspended_job.ancient_suspended_verdict(
                self._gather(), state, young))
        self.assertIsNone(
            suspended_job.ancient_suspended_verdict(
                self._gather(), state, None))
        busy = _state(citizens=[self._rakust(
            idle=False,
            job={"id": 847, "type": "GatherPlants",
                 "pos": [179, 158, 55]})])
        self.assertIsNone(
            suspended_job.ancient_suspended_verdict(
                self._gather(), busy, 217138))

    def test_all_holders_blocked_left_alone_vg49(self):
        # Every HERBALIST breaking: resuming cannot help and
        # cancelling viable work for a dwarf-state reason is
        # wrong — the stuck line names the block instead.
        state = _state(citizens=[self._rakust(
            stress={"level": 100000, "category": 0})])
        self.assertIsNone(
            suspended_job.ancient_suspended_verdict(
                self._gather(), state, 217138,
                target_viable=True))

    def test_select_oldest_first_capped_malformed_safe(self):
        jobs = [self._gather(),
                self._gather(id=872, pos=[174, 126, 55]),
                self._gather(id=625, pos=[170, 120, 55]),
                self._gather(id=900, pos=[171, 121, 55]),
                {"id": "bad"}, None, 42]
        state = _state(jobs=jobs, citizens=[self._rakust()])
        ages = {847: 217138, 872: 200000, 625: 276492,
                900: 150000}
        out = suspended_job.select_ancient_suspended(state, ages)
        self.assertEqual([r["job_id"] for r in out],
                         [625, 847, 872])
        self.assertEqual(
            suspended_job.select_ancient_suspended(None, ages), [])
        self.assertEqual(
            suspended_job.select_ancient_suspended(state, None), [])
        self.assertIsNone(
            suspended_job.ancient_suspended_verdict(
                None, state, 217138))
        self.assertIsNone(
            suspended_job.ancient_suspended_verdict(
                self._gather(), state, 217138,
                owned_ids="not-a-collection"))
