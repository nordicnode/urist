"""Tests for failure diagnosis (GOAL.md step 5, layer 4).

Every failed action carries its cause AND the fix — the corrective
catalog action, what it needs, and the current stock of what it
needs — so the agent never repeats a failed action with the same
approach.
"""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import actions, diagnose, materials  # noqa: E402
from dfhack_rpc import DFHackClient, DFHackError  # noqa: E402

HOST = os.environ.get("DFH_TEST_HOST", "127.0.0.1")
PORT = int(os.environ.get("DFH_TEST_PORT", "5000"))
LIVE_DISABLED = os.environ.get("DFH_TEST_LIVE", "1") == "0"


def _game_is_up():
    if LIVE_DISABLED:
        return False
    try:
        with DFHackClient(HOST, PORT, timeout=3.0) as client:
            client.get_version()
    except DFHackError:
        return False
    return True


STATE = {"stocks": {"drink_units": 9, "food_units": 25,
                    "wood_units": 211, "stone_units": 0}}


class TestDiagnoseOffline(unittest.TestCase):
    def test_stale_suspend_race_names_the_fix(self):
        # VG-26: the dwarf-moved-on race text (no "no job" in it)
        # still gets the layer-4 fix — decide again next tick
        # from a fresh state, never retry the same id blindly.
        fix = diagnose.diagnose_failure(
            "suspend_job",
            "stale suspend (VG-26 race): unit #1 is now on "
            "GatherPlants job #5756, not job #5754 — the job "
            "finished, was cancelled, or the dwarf moved on "
            "between the decision and the action; flag NOT "
            "written for job #5754; decide again next tick from "
            "a fresh state",
            "precondition", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("decide again next tick", fix)
        self.assertIn("do not retry the same job id", fix)

    def test_brew_no_barrels_names_the_fix(self):
        # queue_job takes a JOB_SPECS key (make_barrel), not the
        # df.job_type name (MakeBarrel is a manager-order name).
        fix = diagnose.diagnose_failure(
            "brew", "no empty barrels", "precondition", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("make_barrel", fix)
        self.assertIn("1 wood", fix)
        self.assertIn("Wood: 211", fix)

    def test_brew_no_plants_names_gather(self):
        fix = diagnose.diagnose_failure(
            "brew", "no brewable plants", "precondition", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("designate_gather", fix)

    def test_brew_no_still_names_build(self):
        fix = diagnose.diagnose_failure(
            "brew", "no still", "precondition", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("Still", fix)
        self.assertIn("Wood: 211", fix)

    def test_queue_job_brew_shortage_names_gather_with_field_count(self):
        # Scratch decision 15 (tick 14966), verbatim reason: the
        # brew arrived as action "queue_job", so the old code fell
        # into the build/make/queue branch and answered "chop a
        # tree / dig for stone" to a plants shortage. The fix
        # names the gather and the real field count, never wood.
        state = {"stocks": {"drink_units": 26, "food_units": 281,
                            "wood_units": 431, "stone_units": 0,
                            "brewable_stacks": 9},
                 "gather_brewable_unmarked": 1029}
        fix = diagnose.diagnose_failure(
            "queue_job",
            "cannot queue brew x6 on building #13: material "
            "shortage — need 12 in total (1 brewable plant "
            "stack each), have 9 — gather plants first "
            "(designate_gather on a shrub-rich box — needs a "
            "dwarf with the HERBALIST labor); need 12 in total "
            "(1 brewable plant each), have 11 — gather plants "
            "first (designate_gather on a shrub-rich box — needs "
            "a dwarf with the HERBALIST labor)",
            "precondition", state)
        self.assertIsNotNone(fix)
        self.assertIn("designate_gather", fix)
        self.assertIn("1029", fix)
        self.assertIn("9 brewable plant stacks", fix)
        self.assertIn("1 brewable plant stack per batch", fix)
        self.assertNotIn("chop a tree", fix)
        self.assertNotIn("dig for stone", fix)

    def test_queue_job_brew_shortage_without_field_count(self):
        # No probe yet: the fix still names the gather (with no
        # invented count), never wood/stone.
        fix = diagnose.diagnose_failure(
            "queue_job",
            "cannot queue brew x6 on building #13: material "
            "shortage — need 12 in total (1 brewable plant "
            "stack each), have 9 — gather plants first",
            "precondition", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("designate_gather", fix)
        self.assertNotIn("chop a tree", fix)
        self.assertNotIn("dig for stone", fix)

    def test_queue_job_brew_barrel_shortage_names_make_barrel(self):
        # A brew short on barrels is a make_barrel fix, not a
        # gather and not wood/stone.
        fix = diagnose.diagnose_failure(
            "queue_job",
            "cannot queue brew x1 on building #12: material "
            "shortage — need 1 in total (1 empty barrel each), "
            "have 0",
            "precondition", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("make_barrel", fix)
        self.assertNotIn("chop a tree", fix)
        self.assertNotIn("dig for stone", fix)

    def test_queue_job_cook_shortage_names_gather_not_wood(self):
        # A cook short on ingredients is gather/butcher, never
        # the wood/stone tail.
        fix = diagnose.diagnose_failure(
            "queue_job",
            "cannot queue cook x1 on building #18: material "
            "shortage — need 1 in total (1 cookable food stack each), "
            "have 0",
            "precondition", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("gather plants or butcher", fix)
        self.assertNotIn("chop a tree", fix)
        self.assertNotIn("dig for stone", fix)

    def test_queue_job_wood_shortage_still_names_chop_or_dig(self):
        # The wood/stone tail still fires where it belongs: a
        # genuine wood shortage on a make job.
        fix = diagnose.diagnose_failure(
            "queue_job",
            "cannot queue make_bed x1 on building #7: material "
            "shortage — need 1 wood (log), have 0",
            "precondition", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("chop a tree", fix)
        self.assertIn("dig for stone", fix)

    def test_queue_job_smelt_ore_shortage_names_ore_and_fuel(self):
        # The live fail-fast shape for smelt_ore names only the
        # fuel (the ore row has no stocks headline, so the check
        # skips it as unknown) — but the fix still names the
        # job's true inputs, ore + fuel, never the wood/stone
        # tail. "Dig for stone" would be nonsense here; the
        # charcoal chain is wood -> wood furnace -> fuel.
        state = {"stocks": {"drink_units": 9, "food_units": 25,
                            "wood_units": 211, "stone_units": 0,
                            "fuel_units": 0}}
        fix = diagnose.diagnose_failure(
            "queue_job",
            "cannot queue smelt_ore x1 on building #9: material "
            "shortage — need 1 fuel, have 0 — make charcoal at "
            "the wood furnace first (1 wood each)",
            "precondition", state, job="smelt_ore")
        self.assertIsNotNone(fix)
        self.assertIn("smelt_ore", fix)
        self.assertIn("ore boulder", fix)
        self.assertIn("charcoal", fix)
        self.assertIn("Fuel: 0", fix)
        self.assertNotIn("chop a tree", fix)
        self.assertNotIn("dig for stone", fix)

    def test_queue_job_make_weapon_shortage_names_bars_and_fuel(self):
        # Same shape as smelt_ore: the fail-fast can only name
        # the fuel (the bar row is token-specific, no headline),
        # but the fix names bars + fuel — the forge step's true
        # inputs — never wood/stone.
        state = {"stocks": {"drink_units": 9, "food_units": 25,
                            "wood_units": 211, "stone_units": 0,
                            "fuel_units": 0}}
        fix = diagnose.diagnose_failure(
            "queue_job",
            "cannot queue make_weapon x1 on building #11: "
            "material shortage — need 1 fuel, have 0 — make "
            "charcoal at the wood furnace first (1 wood each)",
            "precondition", state, job="make_weapon")
        self.assertIsNotNone(fix)
        self.assertIn("make_weapon", fix)
        self.assertIn("metal bar", fix)
        self.assertIn("charcoal", fix)
        self.assertIn("Fuel: 0", fix)
        self.assertNotIn("chop a tree", fix)
        self.assertNotIn("dig for stone", fix)

    def test_queue_job_make_craft_shortage_names_stone_or_wood(self):
        # The fail-fast shape for make_craft names BOTH
        # alternatives short (check_job returns every set's
        # shortages when none covers); the fix names the stone-or-
        # wood choice with the live stocks, so the model sees
        # wood is on hand and stone is not.
        state = {"stocks": {"drink_units": 9, "food_units": 25,
                            "wood_units": 211, "stone_units": 0}}
        fix = diagnose.diagnose_failure(
            "queue_job",
            "cannot queue make_craft x1 on building #8: material "
            "shortage — need 1 stone, have 0 — dig for stone "
            "first (the deep-stone dig — stone comes from below "
            "the surface); need 1 wood (log), have 0 — chop "
            "trees first (designate_chop — needs a dwarf with "
            "the CUTWOOD labor)",
            "precondition", state, job="make_craft")
        self.assertIsNotNone(fix)
        self.assertIn("make_craft", fix)
        self.assertIn("1 stone or 1 wood", fix)
        self.assertIn("Stone: 0", fix)
        self.assertIn("Wood: 211", fix)
        self.assertIn("designate_chop", fix)

    def test_queue_job_weave_cloth_shortage_names_thread(self):
        state = {"stocks": {"drink_units": 9, "food_units": 25,
                            "wood_units": 211, "stone_units": 0,
                            "thread_units": 0}}
        fix = diagnose.diagnose_failure(
            "queue_job",
            "cannot queue weave_cloth x1 on building #6: "
            "material shortage — need 1 thread, have 0 — process "
            "fiber plants at the farmer's workshop "
            "(process_plants), shear sheep, or collect webs — "
            "thread in the caverns does not count: it must be in "
            "the fort for a weaver to reach it",
            "precondition", state, job="weave_cloth")
        self.assertIsNotNone(fix)
        self.assertIn("weave_cloth", fix)
        self.assertIn("1 thread", fix)
        self.assertIn("process_plants", fix)
        self.assertIn("Thread: 0", fix)
        self.assertNotIn("chop a tree", fix)
        self.assertNotIn("dig for stone", fix)

    def test_queue_job_make_shoes_shortage_names_cloth(self):
        state = {"stocks": {"drink_units": 9, "food_units": 25,
                            "wood_units": 211, "stone_units": 0,
                            "cloth_units": 0}}
        fix = diagnose.diagnose_failure(
            "queue_job",
            "cannot queue make_shoes x1 on building #10: "
            "material shortage — need 1 cloth, have 0 — weave "
            "thread into cloth first (weave_cloth at the loom — "
            "1 thread per cloth)",
            "precondition", state, job="make_shoes")
        self.assertIsNotNone(fix)
        self.assertIn("make_shoes", fix)
        self.assertIn("1 cloth", fix)
        self.assertIn("weave_cloth", fix)
        self.assertIn("Cloth: 0", fix)
        self.assertNotIn("chop a tree", fix)
        self.assertNotIn("dig for stone", fix)

    def test_queue_job_brew_shortage_with_job_still_names_gather(self):
        # The job now rides along, but the brew reason-text
        # routing still answers first — the field count and the
        # gather fix are unchanged.
        state = {"stocks": {"drink_units": 26, "food_units": 281,
                            "wood_units": 431, "stone_units": 0,
                            "brewable_stacks": 9},
                 "gather_brewable_unmarked": 1029}
        fix = diagnose.diagnose_failure(
            "queue_job",
            "cannot queue brew x6 on building #13: material "
            "shortage — need 12 in total (1 brewable plant "
            "stack each), have 9 — gather plants first "
            "(designate_gather on a shrub-rich box — needs a "
            "dwarf with the HERBALIST labor); need 12 in total "
            "(1 brewable plant each), have 11 — gather plants "
            "first (designate_gather on a shrub-rich box — needs "
            "a dwarf with the HERBALIST labor)",
            "precondition", state, job="brew")
        self.assertIsNotNone(fix)
        self.assertIn("designate_gather", fix)
        self.assertIn("1029", fix)
        self.assertIn("9 brewable plant stacks", fix)
        self.assertNotIn("chop a tree", fix)
        self.assertNotIn("dig for stone", fix)

    def test_queue_job_cook_shortage_with_job_still_names_gather(self):
        fix = diagnose.diagnose_failure(
            "queue_job",
            "cannot queue cook x1 on building #18: material "
            "shortage — need 1 in total (1 cookable food stack each), "
            "have 0",
            "precondition", STATE, job="cook")
        self.assertIsNotNone(fix)
        self.assertIn("gather plants or butcher", fix)
        self.assertNotIn("chop a tree", fix)
        self.assertNotIn("dig for stone", fix)

    def test_queue_job_unknown_job_falls_back_to_generic_tail(self):
        # A job diagnose does not know is not routed — the
        # generic tail still answers, never an invented fix.
        fix = diagnose.diagnose_failure(
            "queue_job",
            "cannot queue make_bed x1 on building #7: material "
            "shortage — need 1 wood (log), have 0",
            "precondition", STATE, job="not_a_job")
        self.assertIsNotNone(fix)
        self.assertIn("chop a tree", fix)
        self.assertIn("dig for stone", fix)

    def test_queue_job_verification_failure_has_no_material_fix(self):
        # A queue_job failure that is NOT a shortage (the ids
        # never landed in the world job list) must not get a
        # material fix — the outcome is unknown, re-read first.
        fix = diagnose.diagnose_failure(
            "queue_job",
            "queued smelt_ore x1 on building #9 but job ids "
            "[123] not found in the world job list on re-read",
            "verification", STATE, job="smelt_ore")
        self.assertIsNotNone(fix)
        self.assertIn("re-read", fix)
        self.assertNotIn("charcoal", fix)

    def test_job_routing_gate_checked_against_job_specs(self):
        # Every job diagnose can route on (JOB_MATERIALS keys,
        # plus the alternatives table) is a real JOB_SPECS job:
        # a planner rule that queues a job with no JOB_SPEC fails
        # every tick, and the same discipline applies to
        # diagnosis routing.
        self.assertTrue(set(materials.JOB_MATERIALS)
                        <= set(actions.JOB_SPECS))
        self.assertTrue(set(materials.JOB_MATERIAL_ALTERNATIVES)
                        <= set(actions.JOB_SPECS))

    def test_dig_unreachable_names_a_new_site(self):
        fix = diagnose.diagnose_failure(
            "dig_to_completion",
            "no dwarf can reach (97, 97, z174) to dig a down-stair",
            "precondition", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("different site", fix)
        self.assertIn("derive_dig_site", fix)

    def test_dig_job_never_spawns_names_the_retry(self):
        # The stale "KNOWN BLOCKER / do NOT retry" text was removed
        # by fix 2 (2026-11-27): digging works since f0e8617, so a
        # job that never spawns means the site or the miner is
        # wrong — check both, then retry with a verified site.
        fix = diagnose.diagnose_failure(
            "dig_to_completion",
            "no Dig job spawned within 60.0s",
            "timeout", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("MINER", fix)
        self.assertIn("derive_dig_site", fix)
        self.assertNotIn("known blocker", fix.lower())

    def test_dig_wrong_shape_names_the_shape(self):
        fix = diagnose.diagnose_failure(
            "dig", "not all tiles are a valid shape for DownStair",
            "precondition", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("FLOOR", fix)
        self.assertIn("WALL", fix)

    def test_dig_hazard_names_a_new_site(self):
        fix = diagnose.diagnose_failure(
            "dig_to_completion",
            "digging down here would hit magma",
            "precondition", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("different site", fix)

    def test_dig_cancelled_names_a_new_site(self):
        # G3 (S1, live 2026-12-02): the game cancelled the claimed
        # dig (job 107, wagon on the tile) — the site is wrong, not
        # the miner, so the fix is a different site, never a retry
        # of the same tile.
        fix = diagnose.diagnose_failure(
            "dig_to_completion",
            "Dig job 107 was cancelled by the game: job and "
            "designation both gone, terrain unchanged — box "
            "[95, 95, 55, 95, 95, 55] down-stair: designation gone "
            "but terrain unchanged",
            "timeout", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("different site", fix)
        self.assertIn("derive_dig_site", fix)
        self.assertIn("Do not re-designate", fix)

    def test_unknown_cause_is_none(self):
        self.assertIsNone(diagnose.diagnose_failure(
            "brew", "something completely unexpected happened",
            "precondition", STATE))

    def test_timeout_without_a_cause_says_reread(self):
        fix = diagnose.diagnose_failure(
            "chop", "job did not appear", "timeout", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("re-read", fix)

    def test_chop_marked_but_no_job_names_labor_and_axe(self):
        # Live, info-track scratch proof on Udibendok
        # region5-00239-06-10: the trees were marked and the
        # verification failed, and the old fix answered "there
        # is no tree here". The action's own timeout reason
        # (actions.py _plants_action, DEFAULT_JOB_TIMEOUT 60.0)
        # says the designation set — the trees are there, the
        # job never appeared.
        fix = diagnose.diagnose_failure(
            "designate_chop",
            "designation set (5 trees marked) but no FellTree "
            "job appeared at their tiles within 60.0s of "
            "unpausing",
            "timeout", STATE)
        self.assertIsNotNone(fix)
        self.assertNotIn("no tree here", fix)
        self.assertIn("marked for felling", fix)
        self.assertIn("Wood Cutting", fix)
        self.assertIn("axe", fix)

    def test_chop_no_trees_still_names_a_different_area(self):
        # The genuine no-tree case: the action's precondition
        # ("no trees in area", actions.py _plants_action) fired
        # because the probe found nothing to mark.
        fix = diagnose.diagnose_failure(
            "designate_chop",
            "no trees in area [90, 90, 175, 100, 100, 175]",
            "precondition", STATE)
        self.assertIsNotNone(fix)
        self.assertIn("different area", fix)
        self.assertIn("no tree here", fix)

    def test_chop_marking_not_verified_names_retry_same_area(self):
        # The probe found 5 trees but only 3 took the marking —
        # the trees exist, the designation did not stick, so a
        # different area is the wrong fix.
        fix = diagnose.diagnose_failure(
            "designate_chop",
            "plant marking not verified: wanted 5 of 5 trees "
            "marked, observed 3",
            "verification", STATE)
        self.assertIsNotNone(fix)
        self.assertNotIn("no tree here", fix)
        self.assertIn("retry the same area", fix)

    def test_chop_unmarking_not_verified_names_retry_same_area(self):
        # The unmark path: the clear did not verify (3 still
        # marked) — same wrong-fix trap, different wording: the
        # designation did not clear.
        fix = diagnose.diagnose_failure(
            "designate_chop",
            "plant marking not verified: wanted 0 of 5 trees "
            "marked, observed 3",
            "verification", STATE)
        self.assertIsNotNone(fix)
        self.assertNotIn("no tree here", fix)
        self.assertIn("unmarking did not take", fix)
        self.assertIn("retry the same area", fix)

    def test_chop_postcondition_fail_does_not_claim_no_trees(self):
        # The postcondition's "expected FellTree jobs to appear"
        # does not say whether trees are present, so the fix
        # must not claim there are none — it falls through to
        # the generic verification fix.
        fix = diagnose.diagnose_failure(
            "designate_chop",
            "expected FellTree jobs to appear, but the count "
            "went 0 -> 0",
            "verification", STATE)
        self.assertIsNotNone(fix)
        self.assertNotIn("no tree here", fix)
        self.assertIn("re-read", fix)


@unittest.skipUnless(_game_is_up(), "no live game on %s:%d" % (HOST, PORT))
class TestDiagnoseLive(unittest.TestCase):
    """A real failed action carries its fix, live (paused reads
    only — the site check refuses before designating, so nothing
    is written to the game and no game time advances)."""

    @classmethod
    def setUpClass(cls):
        cls.client = DFHackClient(HOST, PORT, timeout=180.0)
        cls.client.connect()
        cls.was_paused = actions.get_paused(cls.client)
        if not cls.was_paused:
            actions.set_paused(cls.client, True)

    @classmethod
    def tearDownClass(cls):
        if not cls.was_paused:
            actions.set_paused(cls.client, False)
        cls.client.close()

    def test_unreachable_dig_carries_its_fix(self):
        # A down-stair on buried soil (97, 97, z174) — the site
        # check refuses it before any designation is set.
        result = actions.act(
            self.client, "dig_to_completion",
            box=(97, 97, 174, 97, 97, 174), mode="down-stair",
            state={"stocks": {"drink_units": 9, "food_units": 25,
                              "wood_units": 211, "stone_units": 0}})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_kind, "precondition")
        self.assertIsNotNone(result.fix)
        self.assertIn("different site", result.fix)
        # And the result serialises with the fix (the agent reads
        # the JSON, not the Python object).
        self.assertIn("different site", result.to_dict()["fix"])


if __name__ == "__main__":
    unittest.main()
