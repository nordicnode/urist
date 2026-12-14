"""LP-21 diagnosis reproduction: the planner makes zero decisions
while the last dwarf starves.

Live grounding (journal.db / world.db / diary.md, read 2026-11-29,
all UTC; Erushtathtat, fort region2):

- Logem Uzolònul (unit 5073), the sole citizen, went insane at
  ~tick 162830 (129-05-24/25): the game hit the export_region
  game-over flow there (polls 20:33 and 20:47), the diary reads
  "Citizens: 1 -> 0" and then "Citizens: 0" from 129-06-01 while
  its prose still calls Logem the only citizen. DFHack's
  ``dfhack.units.isCitizen(u)`` excludes insane dwarves unless
  passed ``true`` (0.47.05-r8 Lua API), and units.lua / status.lua
  call it bare — so the collect lists 0 citizens from the insanity
  onward, while Logem lives.
- The last journaled decision on the doomed timeline is id 1290,
  21:42:47, tick 202062 ("dig held: no miner able to dig"); after
  that, zero decisions through the deterministic death at tick
  219020 (export_region polled there 22:33, 22:42, 23:09, 23:31),
  across seven short daemon runs that each restored the 129-07-03
  save (tick ~204216) and died again at 219020. No planner_error
  "decide() failed" exists, so decide() returned [] cleanly.
- The 129-04-22 restore (tick 126939 snapshot: 1 citizen, drink
  26, food 19, wood 85, stone 0, brewable 6, empty barrels 37;
  Logem stress 99998 category 0, mood none, hunger 12634, thirst
  10206, sleepiness 45130, 1 wound; Still #8, Carpenters #7, no
  kitchen; jobs RecoverWounded + GiveWater) decides again — but
  log-only: distress + dig-held, zero actions (decisions
  1291-1295, ticks 126939-126944).

These tests pinned the CURRENT behaviour against faithful fixtures
of those two states. FLIPPED by the LP-21 fix (see the per-test
notes): the 07-03 fixture with the insane citizen listed now
produces a survival decision, the 04-22 fixture now produces an
action instead of log-only output, and the 0-citizen fixture stays
[] — it is now the empty-fort invariant (a genuinely dead fort
decides nothing). The control test is unchanged: the same 07-03
state with a sane Logem visible again yields real decisions.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.planner import decide  # noqa: E402


def _logem(stress_level, stress_category, hunger, thirst, sleepiness,
           wounded, mood=-1, mood_name="none"):
    return {
        "id": 5073, "name": "Logem Uzolònul", "race": "Dwarf",
        "profession": "expedition leader", "profession_id": 0,
        "sex": 0, "age": 40, "pos": [143, 59, 175], "idle": True,
        "job": None, "mood": mood, "mood_name": mood_name,
        "stress": {"level": stress_level, "category": stress_category},
        "counters": {"hunger": hunger, "thirst": thirst,
                     "sleepiness": sleepiness},
        "needs": [], "skills": [],
        "labors": ["BREWER", "HERBALIST", "MINE", "PLANT"],
        "relations": [], "social": [], "traits": [], "emotions": [],
        "wounds": ([{"id": 47, "parts": 4}] if wounded else []),
        "wound_count": 1 if wounded else 0, "goal": None,
    }


#: Logem as the 129-04-22 snapshot records him: breaking point
#: (category 0) but not mood-insane, so the collect still lists him.
LOGEM_BREAKING = _logem(99998, 0, 12634, 10206, 45130, True)

#: Logem as the collect lists him AFTER the fix: insane
#: (Berserk, category 0) but alive — isCitizen(u, true) counts
#: him, and the mood label rides along so the planner can tell
#: he cannot work.
LOGEM_INSANE = _logem(99998, 0, 12634, 10206, 45130, True,
                      mood=7, mood_name="Berserk")

#: The same dwarf sane (control): the collect fix must make the
#: planner see him like this again once he is insane-but-alive.
LOGEM_SANE = _logem(50000, 3, 1000, 1000, 1000, False)


def _workshop(bid, subtype, x1, y1):
    return {"id": bid, "type": "Workshop", "subtype": subtype,
            "x1": x1, "y1": y1, "x2": x1 + 2, "y2": y1 + 2, "z": 175,
            "center": [x1 + 1, y1 + 1, 175], "construction_stage": 3,
            "jobs": 0, "contained_items": 0}


def _farmplot(bid):
    return {"id": bid, "type": "FarmPlot", "x1": 90, "y1": 90,
            "x2": 92, "y2": 92, "z": 175, "center": [91, 91, 175],
            "construction_stage": 3, "jobs": 0, "contained_items": 0,
            "crop_index": 0, "crop": "MUSHROOM_HELMET_PLUMP"}


def _state(citizens, tick, drink, food):
    """The live fort: Still #8, Carpenters #7, Bed x8, FarmPlot x2,
    Stockpile x1, no kitchen; jobs RecoverWounded + GiveWater and
    (07-03) the 16 GatherPlants jobs from the last gather
    designation, none ever worked."""
    jobs = [{"type": "RecoverWounded", "id": 5800,
             "pos": [100, 100, 175], "suspend": False},
            {"type": "GiveWater", "id": 5801,
             "pos": [100, 100, 175], "suspend": False}]
    for i in range(16):
        jobs.append({"type": "GatherPlants", "id": 5824 + i,
                     "pos": [107 + (i % 10), 92 + (i % 10), 175],
                     "suspend": False})
    return {
        "status": {"year": 129, "year_tick": tick, "season": "Autumn",
                   "season_index": 2, "month": 7, "day": 3,
                   "date": "129-07-03", "paused": True,
                   "gametype": "DWARF_MAIN",
                   "focus": "dwarfmode/Default",
                   "fort_name": "Erushtathtat",
                   "population": {"citizens": len(citizens),
                                  "jobless": 0, "animals": 37,
                                  "total_active_units": 69, "threats": 0}},
        "stocks": {"drink_units": drink, "food_units": food,
                   "wood_units": 85, "stone_units": 0, "seeds_units": 0,
                   "empty_barrels": 37, "barrels": 37,
                   "by_material": [
                       {"type": "DRINK",
                        "material": "PLANT:MUSHROOM_HELMET_PLUMP:DRINK",
                        "units": drink},
                       {"type": "PLANT",
                        "material": "PLANT:STRAWBERRY:DRINK",
                        "units": 6},
                       {"type": "SEEDS",
                        "material": "PLANT:PEACH:SEED", "units": 29}]},
        "units": {"citizens": citizens,
                  "citizen_count": len(citizens),
                  "hostiles": [], "hostile_count": 0, "wildlife": [],
                  "wildlife_count": 0, "visitors": [], "visitor_count": 0,
                  "livestock": [], "livestock_count": 0,
                  "total_active_units": 69, "reconciled": True},
        "buildings": {"list": [_workshop(7, "Carpenters", 96, 96),
                               _workshop(8, "Still", 100, 100),
                               _farmplot(9), _farmplot(10)],
                      "summary": [{"type": "Workshop", "count": 2},
                                  {"type": "Bed", "count": 8},
                                  {"type": "FarmPlot", "count": 2},
                                  {"type": "Stockpile", "count": 1}],
                      "count": 5},
        "jobs": {"list": jobs, "manager_orders": []},
        "items": {"by_type": [{"type": "BED", "units": 0}]},
    }


#: Area-derived sites as the daemon derives them on a healthy run
#: (workshop sites, one bed site, no surface farm site in use, no
#: underground farm site, stockpile already exists).
SITES = {"workshop_sites": [(97, 96, 175), (94, 96, 175),
                            (100, 96, 175)],
         "bed_sites": [(92, 90, 175)],
         "farm_site": (90, 95, 175),
         "food_stockpile_box": (93, 87, 175, 97, 91, 175),
         "underground_farm_site": None}

#: The deep dig site: the z174 room is dug out (live decision 1118,
#: tick 127499: "the z174 room is dug out — carry the stair column
#: one level down: down-stair on the room floor at (95, 96, 174)").
DEEP_SITE = {"stairs": (95, 95, 175),
             "room": (92, 92, 174, 98, 98, 174),
             "surface_z": 175, "deep": True, "deep_stage": None,
             "deep_xy": (95, 96),
             "reason": "deep dig fixture"}

GATHER_BOX = (107, 92, 175, 117, 102, 175)

#: Trends as the daemon threads them: food 0 and still falling
#: (0 days left), drink 25 and not falling (nobody drinks — the
#: only dwarf is insane).
TRENDS_0703 = {"food": {"level": 0, "burn_rate": 0.5,
                        "days_left": 0.0},
               "drink": {"level": 25, "burn_rate": 0.0,
                         "days_left": None}}

#: Trends on the 04-22 fort at restore: both stocks comfortable
#: for a 1-citizen fort (food 19u / 38 days, drink 26u / 260 days),
#: so no trend rule fires on tick 1 — as live (decisions 1291/1292
#: are distress + dig-held only).
TRENDS_0422 = {"food": {"level": 19, "burn_rate": 0.5,
                        "days_left": 38.0},
               "drink": {"level": 26, "burn_rate": 0.1,
                         "days_left": 260.0}}


class TestLp21Diagnosis(unittest.TestCase):
    """The 0-decision behaviour, pinned offline (LP-21)."""

    def test_0703_zero_citizens_no_site_no_decisions(self):
        """129-07-03 as the daemon saw it on the death runs: 0
        citizens in the collect (Logem insane, isCitizen excludes
        him), no dig site and no sites (fresh daemon, areas warm
        lost), no gather box (derivation returns None with no
        citizens), food 0, drink 25, no kitchen. Live: decide()
        returned [] on every tick after 21:42:47 UTC (tick 202062)
        through the death at 219020 — zero journaled decisions.
        FLIPPED (LP-21 fix): [] is now CORRECT for this fixture —
        it is a genuinely empty fort (no living citizen at all),
        and decide() must still return [] for a dead fort. The
        fix is upstream of this fixture: the collect lists the
        insane citizen (see test_lp21_fix.py), so the real 07-03
        state reaches decide() with LOGEM_INSANE, not [] — and
        that fixture is test_0703_insane_sole_citizen below.
        """
        state = _state([], 204216, 25, 0)
        decisions = decide(state, manager=True, dig_site=None,
                           sites=None, gather_box=None,
                           trends=TRENDS_0703)
        self.assertEqual(decisions, [])

    def test_0703_insane_sole_citizen_gathers(self):
        """Same 07-03 state, but the collect now lists the insane
        citizen (LP-21 fix: isCitizen(u, true)) and the daemon
        derives a gather box from the fort centre (LP-21 fix:
        _derive_gather_box no longer returns None with no
        citizens to anchor on). FLIPPED AGAIN (VG-14): the
        survival decision is no longer a food gather — rule 1d2
        (last dwarf insane) replaces rule 1d, because gathering
        food cannot save a dwarf who will not eat (Logem cancels
        Eat: "Went insane"), and with no ghost name, no stone
        and no slab route the decision says plainly the fort is
        lost. The dig-held log and the distress log remain; still
        no dig, no labor toggle, and no gather/brew/cook at all.
        """
        state = _state([LOGEM_INSANE], 204216, 25, 0)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        by_goal = {d.goal_key: d for d in decisions}
        self.assertEqual(set(by_goal),
                         {"survival:last-dwarf-insane",
                          "needs:distress",
                          "expansion:dig:held", "well:site:held",
                          "pump:site:held"})
        self.assertEqual(
            by_goal["survival:last-dwarf-insane"].action, "log")
        self.assertIn("fort is lost",
                      by_goal["survival:last-dwarf-insane"].reason)
        self.assertFalse([d for d in decisions
                          if d.action == "designate_gather"])
        self.assertFalse([d for d in decisions
                          if d.action == "queue_job"])
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])
        self.assertFalse([d for d in decisions
                          if d.action == "labor_toggle"])

    def test_0422_breaking_sole_citizen_gathers(self):
        """129-04-22 at restore (journal decisions 1291-1295): the
        collect DOES list Logem (sane, category 0, mood none), so
        distress fires — but the output was still log-only. Drink 26
        and food 19 sit above the warn lines, the trend days are
        comfortable, the labor rules find no candidate (the only
        citizen is category 0, so rank_candidates empties the
        list), and the dig is held (the only MINE holder is
        category 0). Nothing in the planner acted on the fort's real
        emergency: its sole citizen is at breaking point and will
        go insane at ~tick 162830 on the deterministic replay.
        FLIPPED (LP-21 fix): the no-able-worker survival rule
        (1d) now emits a food gather — with no able worker the
        fort's stocks only fall, so the designation goes out now
        and stands for any recovery or the next migrant. The two
        logs remain; still no dig, no labor toggle.
        """
        state = _state([LOGEM_BREAKING], 126939, 26, 19)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0422)
        by_goal = {d.goal_key: d for d in decisions}
        # + expansion:food-stockpile since food-buffer-rot:
        # this fort has no food stockpile and SITES carries a
        # verified box, so the survival storage step fires too.
        self.assertEqual(set(by_goal),
                         {"food:gather", "needs:distress",
                          "expansion:dig:held", "well:site:held",
                          "pump:site:held",
                          "expansion:food-stockpile"})
        self.assertEqual(by_goal["food:gather"].action,
                         "designate_gather")
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])
        self.assertFalse([d for d in decisions
                          if d.action == "labor_toggle"])

    def test_control_sane_citizen_restores_real_decisions(self):
        """Control: the identical 07-03 state with a sane Logem
        visible again (what the collect fix restores). The planner
        immediately decides for real — a trend-critical food gather
        and the deep dig. The blindness is the whole difference
        between 0 decisions and survival decisions: no rule is
        missing for the gather/dig themselves, they just cannot see
        a dwarf to gather with, a box to gather in, or a miner to
        dig with."""
        state = _state([LOGEM_SANE], 204216, 25, 0)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        by_goal = {d.goal_key: d for d in decisions}
        self.assertIn("food:gather:trend", by_goal)
        self.assertEqual(by_goal["food:gather:trend"].action,
                         "designate_gather")
        self.assertIn("expansion:dig", by_goal)
        self.assertEqual(by_goal["expansion:dig"].action,
                         "dig_to_completion")


if __name__ == "__main__":
    unittest.main()
