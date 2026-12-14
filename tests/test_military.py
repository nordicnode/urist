"""Offline tests for military.py (R2-10).

Pure logic over fabricated observe states: no game, no daemon, no
RPC. The state builders below mirror the shapes units.lua emits
(see the module docstring for the field contract).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import military
from dfagent_harness.military import (
    BASIC_UNIFORM,
    STARTER_UNIFORM,
    THREAT_CRITICAL_TILES,
    THREAT_NEAR_TILES,
    assess_threat,
    check_uniform,
    classify_hostile,
    doors_in_state,
    honest_threat_briefing,
    locked_doors,
    military_snapshot_lines,
    rank_recruits,
    readiness_from_state,
    select_response,
    set_alert,
    size_squad,
    station_order,
    unlocked_doors,
)


def _hostile(**over):
    hostile = {"id": 1, "name": "Goblin", "race": "GOBLIN",
               "pos": [100, 100, 175]}
    hostile.update(over)
    return hostile


def _citizen(**over):
    citizen = {"id": 1, "name": "Test Dwarf", "profession": "Miner",
               "age": 40, "sex": 1, "pos": [97, 97, 175], "job": None,
               "skills": [], "labors": [], "wound_count": 0}
    citizen.update(over)
    return citizen


def _state(hostiles=None, citizens=None, tick=100):
    return {"status": {"year_tick": tick, "paused": True},
            "units": {"citizens": citizens if citizens is not None
                      else [_citizen()],
                      "hostiles": hostiles if hostiles is not None
                      else []}}


def _readiness(**over):
    readiness = {"squads": [], "forge": False, "sealable": None,
                 "traps": None, "weapons_stocked": None,
                 "armor_stocked": None}
    readiness.update(over)
    return readiness


def _squad(**over):
    squad = {"id": 1, "name": "Axe Squad", "size": 5, "equipped": 5,
             "state": "training", "wounded": 0}
    squad.update(over)
    return squad


class TestClassifyHostile(unittest.TestCase):
    def test_single_goblin_is_ambush(self):
        cls = classify_hostile(_hostile(), force_count=1)
        self.assertEqual(cls["kind"], "ambush")
        self.assertEqual(cls["race"], "goblin")

    def test_goblin_force_with_siege_tag_is_siege(self):
        cls = classify_hostile(_hostile(), siege_reported=True,
                               force_count=12)
        self.assertEqual(cls["kind"], "siege")

    def test_goblin_force_without_tag_is_siege(self):
        cls = classify_hostile(_hostile(), force_count=12)
        self.assertEqual(cls["kind"], "siege")

    def test_lone_kobold_is_thief(self):
        cls = classify_hostile(_hostile(race="KOBOLD"), force_count=1)
        self.assertEqual(cls["kind"], "thief")

    def test_forgotten_beast_is_megabeast(self):
        cls = classify_hostile(_hostile(race="FORGOTTEN_BEAST_1"))
        self.assertEqual(cls["kind"], "megabeast")
        self.assertEqual(cls["race"], "forgotten beast")

    def test_demon_number_stripped(self):
        cls = classify_hostile(_hostile(race="DEMON_14"))
        self.assertEqual(cls["kind"], "megabeast")
        self.assertEqual(cls["race"], "demon")

    def test_werebeast(self):
        cls = classify_hostile(_hostile(race="WEREWOLF"))
        self.assertEqual(cls["kind"], "werebeast")

    def test_troll_flags_building_destroyer(self):
        cls = classify_hostile(_hostile(race="TROLL"))
        self.assertIn("building_destroyer", cls["flags"])
        # A lone troll is not guessed into a kind.
        self.assertEqual(cls["kind"], "unknown")

    def test_destroyer_races_cover_both_levels(self):
        # RR3-7: level 2 smashes any door, level 1 wooden
        # doors; the seal rule walls early for either.
        for race in ("OGRE", "BLIND_CAVE_OGRE", "ETTIN",
                     "CYCLOPS", "MINOTAUR", "HYDRA",
                     "BRONZE_COLOSSUS", "CAVE_CROCODILE",
                     "GIANT_CAVE_SPIDER"):
            cls = classify_hostile(_hostile(race=race))
            self.assertIn("building_destroyer", cls["flags"],
                          race)
        cls = classify_hostile(_hostile(race="GOBLIN"))
        self.assertNotIn("building_destroyer", cls["flags"])

    def test_caste_level_flags_generated_destroyers(self):
        # Seal-limits live probe 2026-12-13:
        # caste.misc.buildingdestroyer is 2 for
        # FORGOTTEN_BEAST_1 / DEMON_1 / NIGHT_CREATURE_*,
        # 1 for CROCODILE_CAVE, 0 for GOBLIN. Race names
        # alone flag none of the generated three.
        for race, level in (("FORGOTTEN_BEAST_1", 2),
                            ("DEMON_14", 2),
                            ("NIGHT_CREATURE_3", 2),
                            ("CROCODILE_CAVE", 1)):
            cls = classify_hostile(
                _hostile(race=race, building_destroyer=level))
            self.assertIn("building_destroyer", cls["flags"],
                          race)
        cls = classify_hostile(
            _hostile(race="GOBLIN", building_destroyer=0))
        self.assertNotIn("building_destroyer", cls["flags"])

    def test_malformed_destroyer_level_never_guessed(self):
        for bad in (True, "2", -1, 1.5, None):
            cls = classify_hostile(
                _hostile(race="GOBLIN", building_destroyer=bad))
            self.assertNotIn("building_destroyer",
                             cls["flags"], bad)
        # Race-list fallback still flags a troll whose state
        # predates the caste-level field.
        cls = classify_hostile(
            _hostile(race="TROLL", building_destroyer="x"))
        self.assertIn("building_destroyer", cls["flags"])

    def test_dragon_flags_flying(self):
        cls = classify_hostile(_hostile(race="DRAGON"))
        self.assertIn("flying", cls["flags"])
        self.assertEqual(cls["kind"], "megabeast")

    def test_unrecognised_race_is_unknown_not_guessed(self):
        cls = classify_hostile(_hostile(race="CRUNDLE"))
        self.assertEqual(cls["kind"], "unknown")
        cls = classify_hostile(_hostile(race="BIRD_TURKEY"))
        self.assertEqual(cls["kind"], "unknown")
        self.assertEqual(cls["race"], "turkey")

    def test_missing_race_is_unknown(self):
        cls = classify_hostile({"id": 9, "pos": [1, 2, 3]})
        self.assertEqual(cls["kind"], "unknown")
        self.assertEqual(cls["race"], "unknown creature")


class TestAssessThreat(unittest.TestCase):
    def test_no_hostiles(self):
        a = assess_threat(_state())
        self.assertEqual(a["tier"], "none")
        self.assertEqual(a["hostile_count"], 0)
        self.assertEqual(a["summary"], "No hostiles on the map.")

    def test_tiers_by_distance(self):
        near = _state(hostiles=[_hostile(pos=[97, 107, 175])])
        self.assertEqual(assess_threat(near)["tier"], "near")
        crit = _state(hostiles=[_hostile(pos=[97, 101, 175])])
        self.assertEqual(assess_threat(crit)["tier"], "critical")
        far = _state(hostiles=[_hostile(pos=[97, 130, 175])])
        self.assertEqual(assess_threat(far)["tier"], "far")

    def test_z_level_penalty(self):
        # 4 tiles away on another z-level is 4 + 10 = 14: near,
        # not critical.
        state = _state(hostiles=[_hostile(pos=[97, 101, 174])])
        a = assess_threat(state)
        self.assertEqual(a["nearest_distance"], 14)
        self.assertEqual(a["tier"], "near")

    def test_hostiles_sorted_nearest_first(self):
        state = _state(hostiles=[
            _hostile(id=2, pos=[97, 120, 175]),
            _hostile(id=1, pos=[97, 100, 175])])
        a = assess_threat(state)
        self.assertEqual([h["id"] for h in a["hostiles"]], [1, 2])
        self.assertEqual(a["nearest_distance"], 3)

    def test_citizens_in_danger(self):
        citizens = [_citizen(id=1, pos=[97, 97, 175]),
                    _citizen(id=2, pos=[50, 50, 175])]
        state = _state(hostiles=[_hostile(pos=[97, 105, 175])],
                       citizens=citizens)
        self.assertEqual(assess_threat(state)["citizens_in_danger"], 1)

    def test_readiness_unknown_not_zero(self):
        a = assess_threat(_state())
        self.assertFalse(a["readiness"]["known"])
        self.assertIsNone(a["readiness"]["squads"])
        self.assertIsNone(a["readiness"]["forge"])
        self.assertIn("unknown, not zero",
                      a["readiness"]["reason"])

    def test_readiness_supplied(self):
        a = assess_threat(_state(),
                          readiness=_readiness(
                              squads=[_squad()], forge=True))
        self.assertTrue(a["readiness"]["known"])
        self.assertEqual(len(a["readiness"]["squads"]), 1)
        self.assertTrue(a["readiness"]["forge"])

    def test_siege_flag_carried(self):
        a = assess_threat(_state(hostiles=[_hostile()]),
                          siege_reported=True)
        self.assertTrue(a["siege_reported"])
        self.assertEqual(a["hostiles"][0]["kind"], "ambush")
        # A lone goblin with the siege tag is still an ambush:
        # the tag alone does not make a siege out of one dwarf.


class TestSelectResponse(unittest.TestCase):
    def _assess(self, hostiles, readiness=None, siege=False):
        return assess_threat(_state(hostiles=hostiles),
                             siege_reported=siege,
                             readiness=readiness)

    def test_no_hostiles_no_alert_is_none(self):
        r = select_response(self._assess([]))
        self.assertEqual(r["response"], "none")
        self.assertFalse(r["commits_to_fight"])
        self.assertEqual(r["alert"], None)

    def test_no_hostiles_after_alert_is_stand_down(self):
        r = select_response(self._assess([]),
                            current_alert="Invasion")
        self.assertEqual(r["response"], "stand_down")
        self.assertEqual(r["alert"], "Peacetime")
        self.assertFalse(r["commits_to_fight"])

    def test_critical_no_squads_holds_paused(self):
        r = select_response(self._assess(
            [_hostile(pos=[97, 99, 175])],
            readiness=_readiness(squads=[])))
        self.assertEqual(r["response"], "hold_paused")
        self.assertFalse(r["commits_to_fight"])
        self.assertEqual(r["refusals"][0]["action"], "kill_order")
        self.assertIn("no squads exist",
                      r["refusals"][0]["reason"])

    def test_critical_unknown_readiness_holds_paused(self):
        r = select_response(self._assess(
            [_hostile(pos=[97, 99, 175])]))
        self.assertEqual(r["response"], "hold_paused")
        self.assertIn("unknown", r["refusals"][0]["reason"])

    def test_critical_winnable_musters(self):
        r = select_response(self._assess(
            [_hostile(pos=[97, 99, 175])],
            readiness=_readiness(squads=[_squad()])))
        self.assertEqual(r["response"], "muster_at_choke")
        self.assertTrue(r["commits_to_fight"])
        self.assertEqual(r["alert"], "Invasion")
        self.assertEqual(r["refusals"], [])
        stages = [s["stage"] for s in r["steps"]]
        self.assertIn("fight", stages)
        fight = [s for s in r["steps"] if s["stage"] == "fight"][0]
        self.assertEqual(fight["status"], "propose")

    def test_critical_unwinnable_sealable_seals(self):
        many = [_hostile(id=i, pos=[97 + i, 99, 175])
                for i in range(12)]
        r = select_response(self._assess(
            many, readiness=_readiness(squads=[_squad()],
                                       sealable=True)))
        self.assertEqual(r["response"], "seal_and_wait")
        self.assertEqual(r["alert"], "Lockdown")
        self.assertFalse(r["commits_to_fight"])
        self.assertEqual(r["refusals"][0]["action"], "kill_order")
        self.assertIn("5 equipped soldier(s) against 12",
                      r["refusals"][0]["reason"])

    def test_critical_unwinnable_unsealable_holds(self):
        many = [_hostile(id=i, pos=[97 + i, 99, 175])
                for i in range(12)]
        r = select_response(self._assess(
            many, readiness=_readiness(squads=[_squad()],
                                       sealable=False)))
        self.assertEqual(r["response"], "hold_paused")
        actions = [x["action"] for x in r["refusals"]]
        self.assertIn("kill_order", actions)
        self.assertIn("seal_entrance", actions)

    def test_critical_megabeast_never_winnable(self):
        r = select_response(self._assess(
            [_hostile(race="FORGOTTEN_BEAST_1", pos=[97, 99, 175])],
            readiness=_readiness(squads=[_squad(size=10,
                                                equipped=10)],
                                 sealable=True)))
        self.assertEqual(r["response"], "seal_and_wait")
        self.assertIn("not a fight a squad wins",
                      r["refusals"][0]["reason"])

    def test_critical_flying_hostile_refused(self):
        r = select_response(self._assess(
            [_hostile(race="ROC", pos=[97, 99, 175])],
            readiness=_readiness(squads=[_squad(size=10,
                                                equipped=10)],
                                 sealable=True)))
        self.assertEqual(r["response"], "seal_and_wait")
        self.assertIn("flies", r["refusals"][0]["reason"])

    def test_near_wild_animal_is_watch(self):
        r = select_response(self._assess(
            [_hostile(race="CRUNDLE", pos=[97, 107, 175])],
            readiness=_readiness(squads=[_squad()])))
        self.assertEqual(r["response"], "watch")
        self.assertFalse(r["commits_to_fight"])

    def test_near_ambush_winnable_musters(self):
        r = select_response(self._assess(
            [_hostile(pos=[97, 107, 175])],
            readiness=_readiness(squads=[_squad()])))
        self.assertEqual(r["response"], "muster_at_choke")
        self.assertTrue(r["commits_to_fight"])

    def test_far_is_none(self):
        r = select_response(self._assess(
            [_hostile(pos=[97, 130, 175])],
            readiness=_readiness(squads=[_squad()])))
        self.assertEqual(r["response"], "none")

    def test_hospital_step_always_unavailable(self):
        r = select_response(self._assess(
            [_hostile(pos=[97, 99, 175])],
            readiness=_readiness(squads=[_squad()])))
        treat = [s for s in r["steps"] if s["stage"] == "treat"][0]
        self.assertEqual(treat["status"], "unavailable")
        self.assertIn("Hospital not built", treat["detail"])

    def test_invalid_current_alert(self):
        with self.assertRaises(ValueError):
            select_response(self._assess([]), current_alert="Panic")


class TestRankRecruits(unittest.TestCase):
    def test_combat_skill_ranks_first(self):
        citizens = [
            _citizen(id=1, name="Peasant",
                     skills=[{"skill": "AXE", "rating": "Competent",
                              "rating_num": 3}]),
            _citizen(id=2, name="Farmer",
                     skills=[{"skill": "PLANT", "rating": "Skilled",
                              "rating_num": 4}]),
        ]
        ranked = rank_recruits(citizens)
        self.assertEqual(ranked[0]["id"], 1)
        self.assertIn("combat skill", ranked[0]["reasons"][0])

    def test_only_miner_blocked(self):
        citizens = [
            _citizen(id=1, name="Miner", labors=["MINE"],
                     skills=[{"skill": "MINING", "rating": "Adequate",
                              "rating_num": 2}]),
            _citizen(id=2, name="Peasant", labors=["HAUL_STONE"]),
        ]
        ranked = rank_recruits(citizens)
        miner = [r for r in ranked if r["id"] == 1][0]
        self.assertTrue(miner["blocked"])
        self.assertIn("only dwarf with MINE", miner["block_reason"])
        self.assertEqual(ranked[0]["id"], 2)

    def test_only_miner_unblocked_under_attack(self):
        citizens = [_citizen(id=1, labors=["MINE"])]
        ranked = rank_recruits(citizens, under_attack=True)
        self.assertFalse(ranked[0]["blocked"])

    def test_two_miners_neither_blocked(self):
        citizens = [_citizen(id=1, labors=["MINE"]),
                    _citizen(id=2, labors=["MINE"])]
        ranked = rank_recruits(citizens)
        self.assertFalse(any(r["blocked"] for r in ranked))

    def test_conflict_labor_flagged_not_blocked(self):
        citizens = [_citizen(id=1, labors=["MINE", "CUTWOOD"])]
        ranked = rank_recruits(citizens, under_attack=True)
        self.assertFalse(ranked[0]["blocked"])
        self.assertIn("Bug 1451", ranked[0]["labor_action"])
        self.assertEqual(ranked[0]["score"], 0)  # +2 no skill, -2 labor

    def test_no_civilian_skill_bonus(self):
        citizens = [_citizen(id=1, skills=[]),
                    _citizen(id=2, skills=[
                        {"skill": "COOK", "rating": "Master",
                         "rating_num": 12}])]
        ranked = rank_recruits(citizens)
        self.assertEqual(ranked[0]["id"], 1)
        self.assertIn("no civilian skill to lose",
                      ranked[0]["reasons"])

    def test_married_female_prefers_ranged(self):
        citizens = [_citizen(id=1, sex=0)]
        ranked = rank_recruits(citizens, spouses={1})
        self.assertTrue(ranked[0]["prefer_ranged"])
        self.assertTrue(any("ranged squad" in r
                            for r in ranked[0]["reasons"]))
        # Without spouse data the note is skipped, never assumed.
        ranked = rank_recruits(citizens)
        self.assertFalse(ranked[0]["prefer_ranged"])

    def test_rating_word_fallback(self):
        citizens = [_citizen(id=1, skills=[
            {"skill": "AXE", "rating": "Competent"}])]
        ranked = rank_recruits(citizens)
        self.assertEqual(ranked[0]["score"], 3 + 2)


class TestSizeSquad(unittest.TestCase):
    def test_under_10_needs_forge_and_equipment(self):
        s = size_squad(7)
        self.assertEqual((s["max_squads"], s["max_size"]), (1, 5))
        self.assertIn("no forge yet", s["blocker"])
        self.assertIn("no starter equipment yet", s["blocker"])

    def test_under_10_ready(self):
        s = size_squad(7, forge=True, equipment_ready=True)
        self.assertIsNone(s["blocker"])
        self.assertEqual((s["max_squads"], s["max_size"]), (1, 5))

    def test_10_to_20_full_squad(self):
        s = size_squad(15, forge=True, equipment_ready=True)
        self.assertEqual((s["max_squads"], s["max_size"]), (1, 10))
        self.assertIsNone(s["blocker"])

    def test_20_plus_multiple(self):
        s = size_squad(25)
        self.assertEqual((s["max_squads"], s["max_size"]), (3, 10))
        self.assertIn("training rotation", s["note"])

    def test_negative_citizens(self):
        with self.assertRaises(ValueError):
            size_squad(-1)


class TestCheckUniform(unittest.TestCase):
    def test_short_names_both_numbers(self):
        result = check_uniform(STARTER_UNIFORM,
                               {"weapon": 2, "shield": 5, "helm": 5,
                                "mail shirt": 5, "leggings": 5,
                                "gauntlets": 5, "armor": 5, "boots": 5},
                               squad_size=5)
        self.assertFalse(result["ready"])
        weapon = [r for r in result["items"]
                  if r["item"] == "weapon"][0]
        self.assertEqual((weapon["have"], weapon["need"]), (2, 5))
        self.assertEqual(weapon["shortfall"], 3)
        self.assertIn("weapon (have 2, need 5)", result["summary"])

    def test_ready_when_covered(self):
        counts = {row["item"]: 5 for row in STARTER_UNIFORM}
        result = check_uniform(STARTER_UNIFORM, counts, squad_size=5)
        self.assertTrue(result["ready"])
        self.assertIn("ready", result["summary"])

    def test_unknown_stock_is_unknown_not_zero(self):
        result = check_uniform(BASIC_UNIFORM, {}, squad_size=5)
        self.assertFalse(result["ready"])
        self.assertTrue(all(r["have"] is None for r in result["items"]))
        self.assertIn("unknown stock", result["summary"])

    def test_basic_uniform_items(self):
        items = [r["item"] for r in BASIC_UNIFORM]
        self.assertIn("breastplate", items)
        self.assertIn("greaves", items)
        self.assertIn("high boots", items)

    def test_bad_uniform(self):
        with self.assertRaises(ValueError):
            check_uniform([{"item": "weapon", "per_dwarf": 0}],
                          {}, 5)
        with self.assertRaises(ValueError):
            check_uniform([{"item": "", "per_dwarf": 1}], {}, 5)


class TestAlertAndOrders(unittest.TestCase):
    def test_set_alert(self):
        squads = [{"id": 1, "name": "Axe Squad", "alert": "Peacetime"},
                  {"id": 2, "name": "Bow Squad", "alert": "Invasion"}]
        result = set_alert(squads, "Invasion")
        self.assertEqual(len(result["changes"]), 1)
        self.assertEqual(result["changes"][0]["squad_id"], 1)
        self.assertEqual(len(result["unchanged"]), 1)

    def test_set_alert_bad_name(self):
        with self.assertRaises(ValueError):
            set_alert([], "Panic")

    def test_station_order(self):
        order = station_order(1, [100, 100, 175])
        self.assertEqual(order["kind"], "station")
        self.assertEqual(order["pos"], [100, 100, 175])
        self.assertIn("proposal only", order["note"])

    def test_patrol_order_needs_route(self):
        order = station_order(1, kind="patrol",
                              route=[[100, 100, 175], [110, 100, 175]])
        self.assertEqual(order["kind"], "patrol")
        self.assertEqual(len(order["route"]), 2)
        with self.assertRaises(ValueError):
            station_order(1, kind="patrol")
        with self.assertRaises(ValueError):
            station_order(1, kind="patrol",
                          route=[[100, 100, 175]])

    def test_bad_order_kind(self):
        with self.assertRaises(ValueError):
            station_order(1, [100, 100, 175], kind="charge")

    def test_bad_pos(self):
        with self.assertRaises(ValueError):
            station_order(1, [100, 100])


class TestSnapshotAndBriefing(unittest.TestCase):
    def test_quiet_fort_lines(self):
        lines = military_snapshot_lines(_state())
        self.assertEqual(len(lines), 2)
        self.assertIn("unknown", lines[0])
        self.assertIn("none in range", lines[1])

    def test_lines_with_squads_and_threat(self):
        readiness = _readiness(
            squads=[_squad(), _squad(id=2, name="Bow Squad")],
            forge=True, weapons_stocked=3)
        lines = military_snapshot_lines(
            _state(hostiles=[_hostile(pos=[97, 107, 175])]),
            readiness=readiness)
        self.assertIn("2 squad(s)", lines[0])
        self.assertIn("3 weapons stockpiled", lines[0])
        self.assertIn("1 goblin (ambush)", lines[1])

    def test_squads_capped_at_three(self):
        squads = [_squad(id=i, name=f"Squad {i}") for i in range(5)]
        lines = military_snapshot_lines(
            _state(), readiness=_readiness(squads=squads))
        self.assertIn("and 2 more", lines[0])

    def test_wounded_exception_line(self):
        readiness = _readiness(squads=[_squad(wounded=2)])
        lines = military_snapshot_lines(_state(),
                                        readiness=readiness)
        self.assertEqual(len(lines), 3)
        self.assertIn("Wounded", lines[2])

    def test_honest_briefing_promises_nothing(self):
        a = assess_threat(_state(hostiles=[_hostile(pos=[97, 99, 175])]))
        briefing = honest_threat_briefing(a)
        self.assertNotIn("Muster the military", briefing["options"])
        self.assertNotIn("seal the entrance", briefing["options"])
        self.assertIn("Hold the game paused", briefing["options"])
        self.assertIn("no military to muster", briefing["options"])

    def test_honest_briefing_quiet(self):
        briefing = honest_threat_briefing(assess_threat(_state()))
        self.assertIn("No hostile", briefing["what"])


class TestMalformedInput(unittest.TestCase):
    def test_assess_rejects_non_dict_state(self):
        with self.assertRaises(TypeError):
            assess_threat("not a state")

    def test_assess_rejects_non_list_hostiles(self):
        with self.assertRaises(TypeError):
            assess_threat({"units": {"hostiles": "goblin"}})

    def test_assess_rejects_non_dict_hostile(self):
        with self.assertRaises(TypeError):
            assess_threat({"units": {"hostiles": ["goblin"]}})

    def test_assess_rejects_bad_pos(self):
        with self.assertRaises(ValueError):
            assess_threat({"units": {"hostiles": [
                _hostile(pos=[97, 100])]}})

    def test_assess_rejects_bad_siege_flag(self):
        with self.assertRaises(TypeError):
            assess_threat(_state(), siege_reported="yes")

    def test_rank_rejects_non_list(self):
        with self.assertRaises(TypeError):
            rank_recruits("not a list")

    def test_rank_rejects_bad_skill(self):
        with self.assertRaises(ValueError):
            rank_recruits([_citizen(skills=[{"skill": 7}])])

    def test_check_uniform_rejects_negative_count(self):
        with self.assertRaises(ValueError):
            check_uniform(STARTER_UNIFORM, {"weapon": -1}, 5)

    def test_select_response_rejects_non_dict(self):
        with self.assertRaises(TypeError):
            select_response("not an assessment")


class TestDoorsAndReadiness(unittest.TestCase):
    def _door(self, bid=41, forbidden=False, pos=None):
        entry = {"id": bid, "type": "Door",
                 "center": pos or [100, 100, 175]}
        if forbidden is not None:
            entry["forbidden"] = forbidden
        return entry

    def _state_with(self, buildings):
        state = _state()
        state["buildings"] = {"list": buildings, "summary": []}
        return state

    def test_doors_in_state(self):
        doors = doors_in_state(self._state_with(
            [self._door(41, False), self._door(42, True),
             {"id": 7, "type": "Workshop", "center": [1, 1, 1]}]))
        self.assertEqual([d["id"] for d in doors], [41, 42])
        self.assertEqual(doors[0]["pos"], [100, 100, 175])
        self.assertIs(doors[0]["forbidden"], False)
        self.assertIs(doors[1]["forbidden"], True)

    def test_doors_in_state_none_when_no_buildings(self):
        self.assertIsNone(doors_in_state(_state()))
        self.assertIsNone(doors_in_state(
            {"buildings": {"list": "not a list"}}))

    def test_malformed_entries_skipped_not_guessed(self):
        doors = doors_in_state(self._state_with(
            [self._door(41, False),
             {"id": "bldg_42", "type": "Door", "forbidden": False},
             {"type": "Door", "forbidden": False},
             {"id": 43, "type": "Door", "forbidden": "yes"},
             "a door"]))
        self.assertEqual([d["id"] for d in doors], [41, 43])
        # A non-bool forbidden reads as unknown, never as locked.
        self.assertIsNone(
            [d for d in doors if d["id"] == 43][0]["forbidden"])

    def test_hatch_is_not_a_door(self):
        doors = doors_in_state(self._state_with(
            [{"id": 9, "type": "Hatch", "center": [1, 1, 1],
              "forbidden": False}]))
        self.assertEqual(doors, [])

    def test_unlocked_and_locked_doors(self):
        state = self._state_with(
            [self._door(41, False), self._door(42, True),
             self._door(43, None)])
        self.assertEqual([d["id"] for d in unlocked_doors(state)],
                         [41])
        self.assertEqual([d["id"] for d in locked_doors(state)],
                         [42])
        # Unreadable lock state is plannable neither way.
        self.assertNotIn(43, [d["id"] for d in
                              unlocked_doors(state)
                              + locked_doors(state)])

    def test_unreadable_buildings_is_no_doors_not_raise(self):
        self.assertEqual(unlocked_doors(_state()), [])
        self.assertEqual(locked_doors(_state()), [])

    def test_readiness_from_state_sealable(self):
        r = readiness_from_state(self._state_with(
            [self._door(41, False)]))
        self.assertIs(r["sealable"], True)
        self.assertIsNone(r["squads"])
        self.assertIsNone(r["forge"])
        self.assertIsNone(r["traps"])
        # assess_threat accepts the derived shape as-is.
        a = assess_threat(_state(), readiness=r)
        self.assertTrue(a["readiness"]["known"])
        self.assertIs(a["readiness"]["sealable"], True)

    def test_readiness_from_state_all_locked_not_sealable(self):
        r = readiness_from_state(self._state_with(
            [self._door(41, True)]))
        self.assertIs(r["sealable"], False)

    def test_readiness_from_state_no_doors_not_sealable(self):
        r = readiness_from_state(self._state_with(
            [{"id": 7, "type": "Workshop", "center": [1, 1, 1]}]))
        self.assertIs(r["sealable"], False)

    def test_readiness_from_state_no_buildings_is_unknown(self):
        r = readiness_from_state(_state())
        self.assertIsNone(r["sealable"])

    def test_readiness_from_state_unreadable_bits_is_unknown(self):
        # A door whose lock bit did not survive the collect is
        # neither lockable nor unsealable: unknown, never False.
        r = readiness_from_state(self._state_with(
            [self._door(41, None)]))
        self.assertIsNone(r["sealable"])

    def test_snapshot_seal_only_readiness_claims_nothing_absent(self):
        # The seal-only readiness (squads/forge/stocks all
        # unknown) must not print "No armor, no weapons
        # stockpiled" — unknown is never zero — but it does name
        # the seal the fort can actually do: one unlocked door.
        state = self._state_with([self._door(41, False)])
        lines = military_snapshot_lines(
            state, readiness=readiness_from_state(state))
        self.assertEqual(
            lines[0],
            "Military: Squad state unknown. "
            "1 door unlocked (seal possible).")
        self.assertNotIn("No armor", lines[0])
        self.assertNotIn("no weapons", lines[0])

    def test_snapshot_no_unlocked_door_names_no_seal(self):
        # A fort whose doors are all locked (or that has no
        # doors) says so plainly instead of implying a seal.
        state = self._state_with([self._door(41, True)])
        lines = military_snapshot_lines(
            state, readiness=readiness_from_state(state))
        self.assertEqual(
            lines[0],
            "Military: Squad state unknown. "
            "No door to lock (no seal possible).")

    def test_snapshot_unknown_readiness_names_no_seal(self):
        # No buildings section: sealable is unknown, so the
        # line says nothing about doors either way.
        state = self._state_with([self._door(41, False)])
        del state["buildings"]
        lines = military_snapshot_lines(
            state, readiness=readiness_from_state(state))
        self.assertEqual(lines[0], "Military: Squad state unknown.")


class TestDriftGuards(unittest.TestCase):
    def test_threat_tiers_match_planner(self):
        from dfagent_harness import planner
        self.assertEqual(THREAT_NEAR_TILES,
                         planner.THREAT_NEAR_TILES)
        self.assertEqual(THREAT_CRITICAL_TILES,
                         planner.THREAT_CRITICAL_TILES)

    def test_pretty_race_matches_attention(self):
        from dfagent_harness.attention import prettify_race
        for race in ("GOBLIN", "CRUNDLE", "DEMON_14", "BIRD_TURKEY",
                     "FORGOTTEN_BEAST_1", "WATER_BUFFALO", None, ""):
            self.assertEqual(military._pretty_race(race),
                             prettify_race(race))


if __name__ == "__main__":
    unittest.main()
