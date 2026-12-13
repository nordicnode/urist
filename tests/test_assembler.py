"""Offline tests for the Context Assembler + token accountant
(design §6, §7). No game needed: the assembler works from a state
dict, a Store, and a detector stub.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import assembler  # noqa: E402
from dfagent_harness.assembler import (TokenAccountant, _attention_items,  # noqa: E402
                                       _buildings, _gather,
                                       _jobs_cut_text,
                                       _opportunities_compact,
                                       _stocks, assemble,
                                       sample_daily, sample_daily_days,
                                       suggest)
from dfagent_harness.clock import absolute_tick  # noqa: E402
from dfagent_harness.store import Store, TICKS_PER_DAY  # noqa: E402
from dfagent_harness.survey import SEASON_TICKS  # noqa: E402
from wiki_fixture import WikiFixtureMixin  # noqa: E402


def _citizen(i, **over):
    c = {"id": 100 + i, "name": f"Dwarf {i}",
         "profession": "Miner", "sex": "male", "age": 40,
         "pos": [97, 97, 175], "idle": False,
         # The live collect emits job as a dict {id, type, pos}
         # (or None when idle).
         "job": {"id": 140 + i, "type": "Mine",
                 "pos": [97, 97, 175]},
         "mood": None,
         "stress": {"level": 0, "category": 3},
         "counters": {"hunger": 1000, "thirst": 1000,
                      "sleepiness": 1000},
         "needs": [], "skills": [], "labors": [], "wounds": []}
    c.update(over)
    return c


def _state(n_citizens=10, **over):
    citizens = [_citizen(i) for i in range(n_citizens)]
    s = {
        "meta": {"schema_version": 1, "fps": 50.0},
        "errors": [],
        "status": {"date": "125-06-02", "year": 125,
                   "year_tick": 72000, "paused": True,
                   "focus": "dwarfmode/Default",
                   "population": {"citizens": n_citizens,
                                  "animals": 6},
                   "fort_name": "Erushtathtat"},
        "stocks": {"drink_units": 9, "food_units": 25,
                   "wood_units": 211, "stone_units": 500,
                   "seeds_units": 10, "barrels": 5,
                   "by_material": [
                       {"material": "wood", "units": 211},
                       {"material": "stone", "units": 500}]},
        "units": {"citizens": citizens, "hostiles": [],
                  "wildlife": [], "visitors": [], "livestock": [],
                  "total_active_units": n_citizens + 6,
                  # The live collect emits per-race counts as a list
                  # of {race, count} records, not a dict.
                  "wildlife_by_race": [{"race": "CRUNDLE", "count": 3}],
                  "livestock_by_race": [{"race": "CAT", "count": 2}],
                  "reconciled": True},
        "buildings": {"summary": [
            {"type": "Workshop", "count": 2},
            {"type": "Bed", "count": 10}],
            "list": [{"id": 1, "type": "Workshop"},
                     {"id": 2, "type": "Stockpile",
                      "stockpile_categories": ["food"]}]},
        "jobs": {"list": [
            {"type": "Mine", "id": 1},
            {"type": "FellTree", "id": 2}],
            "manager_orders": []},
        "reports": {"announcements": [
            "Udil has begun a mysterious construction!",
            "A migrant has arrived.",
            "It is now Summer."],
            "combat": []},
        "items": {"by_type": []},
    }
    s.update(over)
    return s


def _decision_771_result():
    """Decision 771's failure text, rebuilt to its live shape:
    555 chars, "Verified alternative site: (99,105,65)" at
    char 463 (finding #3, observation-layer audit). Producer
    order (actions.py): site problems, fix hint, verified
    alternative. The problems clauses are live-grounded shapes
    (stale tile occupancy / unit / building overlap, cf.
    test_loop_detector); the why-clause wording is the only
    invented part, and the coords are the live ones."""
    problems = ("tile 99,105 has stale building occupancy; "
                "tile 100,105 has stale building occupancy; "
                "tile 99,106 has stale building occupancy; "
                "tile 100,106 has stale building occupancy; "
                "tile 101,105 has stale building occupancy; "
                "tile 101,106 has stale building occupancy; "
                "tile 100,107 has stale building occupancy; "
                "unit at 100,105; "
                "building Still #8 overlaps site; "
                "building Bed #15 overlaps site")
    return ("site not free: " + problems + ". "
            "Fix: wait for the unit to move, or pick a different "
            "free 3x3 site. "
            "Verified alternative site: (99,105,65) — open ground, "
            "far from any hostile, quite reachable.")


class _Detector:
    """Stub for the poll diff's arrival record."""

    def __init__(self, arrivals=None):
        self.arrivals = arrivals or []


class TestAssemble(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_snapshot_has_all_sections(self):
        snap = assemble(_state(), store=self.store,
                        detector=_Detector())
        for name in ("header", "attention", "goals", "status",
                     "stocks", "units", "entities", "buildings",
                     "jobs", "stuck", "reports", "areas", "events",
                     "history", "placement", "trade", "military",
                     "levers", "opportunities"):
            self.assertIn(name, snap["sections"], name)
        self.assertEqual(snap["tick"], 72000)
        self.assertGreater(snap["tokens"], 0)
        self.assertIn("Erushtathtat", snap["text"])
        self.assertIn("125-06-02", snap["text"])

    def test_survival_block_is_first_after_header(self):
        # Drink critical: the SURVIVAL block renders ahead of
        # Attention, never cut, never diffed away.
        state = _state()
        state["stocks"] = dict(state["stocks"])
        state["stocks"]["drink_units"] = 4
        snap = assemble(state, store=self.store,
                        detector=_Detector())
        self.assertIn("survival", snap["sections"])
        text = snap["text"]
        self.assertLess(text.index("SURVIVAL — ACT FIRST"),
                        text.index("Attention"))
        self.assertIn("Drink is CRITICAL: 4u left.",
                      snap["sections"]["survival"])
        self.assertIn("DO THIS FIRST:",
                      snap["sections"]["survival"])

    def test_healthy_state_has_no_survival_section(self):
        # The default fixture (drink 9, no dying dwarf, no
        # trend data in a fresh Store) is not survival-critical:
        # the block renders as nothing and drops out.
        snap = assemble(_state(), store=self.store,
                        detector=_Detector())
        self.assertNotIn("survival", snap["sections"])

    def test_survival_block_names_dying_dwarf(self):
        state = _state()
        state["units"]["citizens"][0]["counters"]["thirst"] = 40000
        snap = assemble(state, store=self.store,
                        detector=_Detector())
        self.assertIn("survival", snap["sections"])
        self.assertIn("Dwarf 0 is dying of thirst (thirst 40000)",
                      snap["sections"]["survival"])

    def test_assemble_malformed_distress_stock_table(self):
        # Per-value coercion (events per-value track): the
        # snapshot assembles against every malformed distress /
        # stock value the events readers coerce — one bad value
        # degrades only its own reading, never the snapshot.
        # Bool is not an int.
        def _mutate(state, shape):
            c0 = state["units"]["citizens"][0]
            kind, value = shape
            if kind == "counters":
                c0["counters"] = value
            elif kind in ("hunger", "thirst", "sleepiness"):
                c0["counters"][kind] = value
            elif kind == "stress":
                c0["stress"] = value
            elif kind in ("category", "level"):
                c0["stress"][kind] = value
            elif kind == "wound_count":
                c0["wound_count"] = value
            elif kind == "mood_name":
                c0["mood_name"] = value
            elif kind == "drink_units":
                state["stocks"]["drink_units"] = value
            elif kind == "food_keys":
                state["stocks"]["edible_raw_units"] = value[0]
                state["stocks"]["food_units"] = value[1]
            else:  # pragma: no cover - table typo guard
                raise AssertionError(kind)

        shapes = [
            ("counters str", ("counters", "x")),
            ("counters None", ("counters", None)),
            ("hunger str", ("hunger", "60000")),
            ("hunger bool", ("hunger", True)),
            ("hunger float", ("hunger", 60000.5)),
            ("stress str", ("stress", "x")),
            ("stress None", ("stress", None)),
            ("category str", ("category", "0")),
            ("category bool", ("category", True)),
            ("category float", ("category", 0.0)),
            ("level str", ("level", "high")),
            ("level bool", ("level", True)),
            ("wound str", ("wound_count", "2")),
            ("wound bool", ("wound_count", True)),
            ("wound float", ("wound_count", 2.5)),
            ("mood int", ("mood_name", 5)),
            ("drink str", ("drink_units", "4")),
            ("drink bool", ("drink_units", True)),
            ("drink None", ("drink_units", None)),
            ("food keys str", ("food_keys", ("2", "300"))),
        ]
        sections = ("header", "attention", "goals", "status",
                    "stocks", "units", "entities", "buildings",
                    "jobs", "stuck", "reports", "areas", "events",
                    "history", "placement", "trade", "military",
                    "levers")
        for label, shape in shapes:
            with self.subTest(label=label):
                state = _state()
                _mutate(state, shape)
                snap = assemble(state, store=self.store,
                                detector=_Detector())
                for name in sections:
                    self.assertIn(name, snap["sections"], name)
                self.assertGreater(snap["tokens"], 0)

    def test_assemble_all_malformed_at_once_genuine_still_reads(self):
        # Every malformed value at once, plus genuine distress
        # on good citizens: the snapshot still assembles, and
        # the genuine readings still land — the starving dwarf
        # in the Units exceptions list, the breaking dwarf in
        # attention.
        state = _state()
        citizens = state["units"]["citizens"]
        citizens[0]["counters"] = "x"
        citizens[1]["counters"]["hunger"] = "60000"
        citizens[2]["stress"] = "x"
        citizens[3]["stress"]["category"] = True
        citizens[4]["wound_count"] = "2"
        citizens[5]["mood_name"] = 5
        citizens[6]["counters"]["hunger"] = 51000
        citizens[7]["stress"] = {"level": 99994, "category": 0}
        state["stocks"]["drink_units"] = "4"
        state["stocks"]["edible_raw_units"] = "2"
        state["stocks"]["food_units"] = "300"
        snap = assemble(state, store=self.store,
                        detector=_Detector())
        self.assertIn("Exceptions (distressed / wounded / needy)",
                      snap["sections"]["units"])
        self.assertIn("breaking point",
                      snap["sections"]["attention"])

    def test_military_section_renders_quiet_fort(self):
        # R2-10 wiring: the Military section is in the snapshot.
        # The seal half of readiness is derived from the
        # buildings collect, so the first line names the squad
        # state as unknown (squads still need the phase-2
        # observation) — never zero, and never a false claim
        # about stocks. A quiet fort has no threat.
        snap = assemble(_state(), store=self.store,
                        detector=_Detector())
        self.assertIn("military", snap["sections"])
        military = snap["sections"]["military"]
        self.assertIn("Military: Squad state unknown.", military)
        self.assertNotIn("No armor", military)
        self.assertIn("Threat: none in range", military)

    def test_military_section_names_hostile(self):
        # R2-10 wiring: with a hostile on the map the section
        # names it with its kind and distance.
        state = _state()
        citizen = state["units"]["citizens"][0]
        pos = list(citizen["pos"])
        state["units"]["hostiles"] = [
            {"id": 9001, "name": "goblin", "race": "GOBLIN",
             "pos": [pos[0] + 2, pos[1], pos[2]]}]
        snap = assemble(state, store=self.store,
                        detector=_Detector())
        military = snap["sections"]["military"]
        self.assertIn("Threat: 1 goblin (ambush)", military)
        self.assertIn("nearest 2 tiles", military)

    def test_levers_section_renders_one_lever(self):
        # Lever-wiring: one lever in the buildings list renders
        # as one line naming its id, its state, and its link.
        state = _state()
        state["buildings"] = {
            "summary": [{"type": "Trap", "count": 1}],
            "list": [{"id": 12, "type": "Trap",
                      "trap_type": "Lever", "state": 0,
                      "name": "", "center": [95, 95, 175],
                      "jobs": [],
                      "linked_mechanisms": [
                          {"item_id": 101, "target_id": 41,
                           "target_type": "Door",
                           "target_state": "closed"}]}]}
        snap = assemble(state, store=self.store,
                        detector=_Detector())
        self.assertIn("levers", snap["sections"])
        levers = snap["sections"]["levers"]
        self.assertIn("Lever bldg_12", levers)
        self.assertIn("Door bldg_41", levers)

    def test_levers_section_renders_no_levers(self):
        # Lever-wiring: a fort with no levers renders as none
        # built yet, never a guessed state.
        snap = assemble(_state(), store=self.store,
                        detector=_Detector())
        self.assertIn("levers", snap["sections"])
        self.assertIn("Levers: none built yet.",
                      snap["sections"]["levers"])

    def test_trade_section_renders_buy_list(self):
        trading = {
            "buy": {"buy": [
                {"item": "flux stone", "want": 20, "have": 0},
                {"item": "clay", "want": 15, "have": 0}],
                "deferred": [], "summary": "buy list"},
            "sell": None,
            "caravan": None,
            "broker": None,
        }
        snap = assemble(_state(), store=self.store,
                        detector=_Detector(), trading=trading)
        self.assertIn("trade", snap["sections"])
        trade = snap["sections"]["trade"]
        self.assertIn("Trade: no depot.", trade)
        self.assertIn("flux stone 20 (0 in stock)", trade)
        self.assertIn("Sell: uncomputed.", trade)

    def test_trade_section_uncomputed_without_cache(self):
        snap = assemble(_state(), store=self.store,
                        detector=_Detector())
        self.assertIn("trade", snap["sections"])
        self.assertIn("uncomputed",
                      snap["sections"]["trade"])

    def test_trade_section_names_depot_and_caravan(self):
        state = _state()
        state["buildings"] = {
            "summary": [{"type": "TradeDepot", "count": 1}],
            "list": [{"id": 12, "type": "TradeDepot"}]}
        trading = {
            "buy": {"buy": [], "deferred": [], "summary": ""},
            "sell": [],
            "caravan": {"id": 2, "race": "Dwarven",
                        "civ_name": "Test", "state": "at_depot",
                        "summary": "dwarven caravan at the depot, "
                                   "25 days left"},
            "broker": "Urist Broker",
        }
        snap = assemble(state, store=self.store,
                        detector=_Detector(), trading=trading)
        trade = snap["sections"]["trade"]
        self.assertIn("depot #12", trade)
        self.assertIn("dwarven caravan at the depot", trade)
        self.assertIn("broker: Urist Broker", trade)
        self.assertIn("Sell: 0 trade goods ready.", trade)

    def test_attention_states_level_gap_when_surface_z_given(self):
        # Fix 6 wired (2026-11-27): the level-gap text exists in
        # describe_arrival but the server's _snapshot never passed
        # surface_z to assemble(), so live snapshots flagged demons
        # at z1 as [P2] with no gap stated. With surface_z the
        # attention names the gap; without it the text is just the
        # coordinates (the old live behaviour).
        demon = {"tick": 72000, "year": 125, "at_baseline": True,
                 "data": {"unit_id": 7002, "name": "Demon",
                          "race": "DEMON", "kind": "wildlife",
                          "role": "wild", "pos": [50, 50, 1],
                          "at_baseline": True,
                          "dist_nearest_citizen": 10}}
        snap = assemble(_state(), store=self.store,
                        detector=_Detector(arrivals=[demon]),
                        surface_z=175)
        self.assertIn("174 levels below the fort", snap["text"])
        tmp = tempfile.TemporaryDirectory()
        store = Store(Path(tmp.name) / "world.db")
        try:
            snap2 = assemble(_state(), store=store,
                             detector=_Detector(arrivals=[demon]))
            self.assertNotIn("levels below the fort", snap2["text"])
        finally:
            store.close()
            tmp.cleanup()

    def test_attention_renders_briefing_with_wiki_refs(self):
        # The briefing field was built by attention.build_attention
        # and then dropped by _attention_items — the model never saw
        # the wiki slugs for the event it was facing (2026-11-27:
        # zero wiki uses in any M1 run). A briefed item renders its
        # briefing + wiki slugs inline; an unbriefed item renders
        # nothing extra.
        briefed = {"priority": 2, "kind": "low_drink",
                   "text": "Drink is low: 9 units left.",
                   "briefing": {
                       "what": "Drink is running out.",
                       "matters": "Dwarves die of thirst.",
                       "options": "Build a Still, then brew.",
                       "cost": "Ignoring it kills dwarves.",
                       "wiki": [{"slug": "still", "title": "Still"},
                                {"slug": "alcohol",
                                 "title": "Alcohol"}]}}
        plain = {"priority": 3, "kind": "new_arrival",
                 "text": "a turkey (wild animal) is on the surface."}
        text, _short = _attention_items([briefed, plain])
        self.assertIn("Drink is low: 9 units left.", text)
        self.assertIn("Briefing: Drink is running out.", text)
        self.assertIn("Why it matters: Dwarves die of thirst.", text)
        self.assertIn("Wiki: still, alcohol", text)
        self.assertIn("/v1/wiki/still", text)
        # The unbriefed item carries no briefing lines.
        tail = text.split("a turkey")[1]
        self.assertNotIn("Briefing:", tail)
        # Regression (2026-11-26): the server's spatial cache holds
        # the full derivation dict (areas + graph + surface_blocks +
        # ...), and _snapshot passed that dict to assemble(), whose
        # _areas sliced it as a list — KeyError slice(None, 15,
        # None). The assembler now unwraps the dict, and the call
        # sites pass the list; either shape must work.
        area = {"id": "area_0001", "name": "Surface",
                "kind": "surface", "blocks": 586,
                "bbox": {"x0": 0, "y0": 0, "z0": 175,
                         "x1": 191, "y1": 191, "z1": 175}}
        cache_dict = {"areas": [area], "graph": {},
                      "surface_blocks": [1, 2],
                      "surface_z": 175, "summary": "49 areas"}
        # A fresh store per shape: the second assemble with the
        # same state would diff the areas section to "unchanged"
        # (identical text), hiding the area name.
        for areas_arg in ([area], cache_dict):
            tmp = tempfile.TemporaryDirectory()
            store = Store(Path(tmp.name) / "world.db")
            try:
                snap = assemble(_state(), store=store,
                                detector=_Detector(), areas=areas_arg)
                self.assertIn("Surface", snap["text"])
                self.assertIn("areas", snap["sections"])
            finally:
                store.close()
                tmp.cleanup()

    def test_snapshot_under_target(self):
        snap = assemble(_state(), store=self.store,
                        detector=_Detector())
        self.assertLessEqual(snap["tokens"],
                             assembler.TARGET_TOKENS)
        self.assertEqual(snap["cuts"], [])

    def test_scaling_100_citizens_still_under_target(self):
        # The scaling invariant: no section grows linearly with
        # population. 100 healthy citizens must still fit.
        snap = assemble(_state(n_citizens=100), store=self.store,
                        detector=_Detector())
        self.assertLessEqual(snap["tokens"],
                             assembler.TARGET_TOKENS)
        self.assertIn("100 citizens", snap["text"])

    def test_diffing_unchanged_sections(self):
        state = _state()
        first = assemble(state, store=self.store,
                         detector=_Detector())
        self.assertNotIn("unchanged", first["text"])
        second = assemble(state, store=self.store,
                          detector=_Detector())
        # Every section except attention renders as a one-liner.
        for name in ("header", "status", "stocks", "units",
                     "entities", "buildings", "jobs", "reports",
                     "areas", "events", "history", "goals"):
            self.assertIn(f"{name}: unchanged",
                          second["sections"].get(name, ""), name)
        # Attention is never diffed away.
        self.assertNotIn("unchanged",
                         second["sections"]["attention"])
        # The diffed snapshot is smaller (the one-liners cost
        # less than the full sections).
        self.assertLess(second["tokens"], first["tokens"])

    def test_peek_assemble_renders_full_without_baselines(self):
        # Snapshot-endpoint-intermittent-failure (2026-12-05):
        # the daemon assembles the tick state a second time in
        # the live=False wording for GET /v1/snapshot. That peek
        # must render the full sections without reading or
        # writing the Store baselines: a peek that recorded them
        # would render every section "unchanged" on the next
        # tick's decider snapshot, and a peek that diffed
        # without recording would render the peek itself as
        # one-liners.
        state = _state()
        first = assemble(state, store=self.store,
                         detector=_Detector(),
                         record_baselines=False)
        self.assertNotIn("unchanged", first["text"])
        second = assemble(state, store=self.store,
                          detector=_Detector(),
                          record_baselines=False)
        self.assertNotIn("unchanged", second["text"])
        # The peeks left no baselines: the first recording
        # assemble still renders everything in full.
        third = assemble(state, store=self.store,
                         detector=_Detector())
        self.assertNotIn("unchanged", third["text"])
        # ...and the recording assemble still diffs afterwards.
        fourth = assemble(state, store=self.store,
                          detector=_Detector())
        self.assertIn("stocks: unchanged",
                      fourth["sections"].get("stocks", ""))

    def test_diffing_changed_section_renders_in_full(self):
        state = _state()
        assemble(state, store=self.store, detector=_Detector())
        state2 = _state()
        state2["stocks"] = dict(state2["stocks"])
        state2["stocks"]["drink_units"] = 7
        second = assemble(state2, store=self.store,
                          detector=_Detector())
        # Stocks changed: rendered in full, not a one-liner.
        self.assertIn("drink 7", second["sections"]["stocks"])
        self.assertNotIn("unchanged",
                         second["sections"]["stocks"])
        # Everything else is unchanged.
        self.assertIn("unchanged",
                      second["sections"]["units"])

    def test_unavailable_section_is_marked_not_dropped(self):
        state = _state()
        del state["buildings"]
        snap = assemble(state, store=self.store,
                        detector=_Detector())
        self.assertIn("Buildings: unavailable",
                      snap["sections"]["buildings"])
        # A missing section is never read as zero.
        self.assertNotIn("0 buildings", snap["text"])

    def test_stocks_burn_rate_from_trends(self):
        # Drink falls 2/day for 7 days in the Store. LP-14: the
        # Store holds absolute ticks, so the seeds are absolute.
        for i, v in enumerate([23, 21, 19, 17, 15, 13, 11, 9]):
            self.store.sample_trend(
                absolute_tick(125, i * TICKS_PER_DAY), "drink", v)
        state = _state()
        state["status"] = dict(state["status"])
        state["status"]["year_tick"] = 7 * TICKS_PER_DAY
        snap = assemble(state, store=self.store,
                        detector=_Detector())
        stocks = snap["sections"]["stocks"]
        self.assertIn("drink is falling 2.0/day", stocks)
        self.assertIn("4.5 days left", stocks)

    def test_suspended_job_lists_as_blocked(self):
        # R2-3: jobs.lua emits "suspend" (job.flags.suspend), not
        # "suspended". The blocked-jobs section must read the real
        # field, or a suspended job is never surfaced. (Before the
        # fix this test failed: the section rendered no blocked
        # line for a job with suspend=True.)
        state = _state()
        state["jobs"] = {"list": [
            {"type": "Mine", "id": 1},
            {"type": "ConstructBuilding", "id": 3, "suspend": True}],
            "manager_orders": []}
        text, _short = assembler._jobs(state)
        self.assertIn("Blocked/cancelled: 1.", text)
        self.assertIn("ConstructBuilding", text)


class TestSurveyAge(unittest.TestCase):
    """Gap R3-P2-4: the survey section carries its age in game
    time, computed at assemble time against the snapshot's
    current tick — never stored at survey time, never made up."""

    def _area(self):
        return {"id": "area_0001", "name": "Surface",
                "kind": "surface", "blocks": 586,
                "bbox": {"x0": 0, "y0": 0, "z0": 175,
                         "x1": 191, "y1": 191, "z1": 175}}

    def _survey(self, **over):
        s = {"summary": ["Nearest water: none found on the map."],
             "derived_at_tick": 72000}
        s.update(over)
        return s

    def _areas_text(self, survey):
        # _state() carries year_tick 72000: the snapshot's
        # current tick. No store: diffing would collapse a
        # repeat section to "unchanged" and hide the line.
        snap = assemble(_state(), detector=_Detector(),
                        areas=[self._area()], survey=survey)
        return snap["sections"]["areas"]

    def test_survey_derived_now_renders_age_zero(self):
        text = self._areas_text(self._survey())
        self.assertIn("Survey (surveyed 0 ticks ago):", text)

    def test_survey_derived_earlier_renders_age(self):
        text = self._areas_text(
            self._survey(derived_at_tick=71000))
        self.assertIn("Survey (surveyed 1000 ticks ago):", text)

    def test_survey_without_derived_tick_renders_no_age_claim(self):
        survey = self._survey()
        del survey["derived_at_tick"]
        text = self._areas_text(survey)
        self.assertIn("Survey: Nearest water", text)
        self.assertNotIn("ticks ago", text)

    def test_survey_from_the_future_renders_no_age_claim(self):
        # A survey derived after the current tick (stale clock
        # after a reload to an older save) is not a negative age.
        text = self._areas_text(
            self._survey(derived_at_tick=73000))
        self.assertIn("Survey: Nearest water", text)
        self.assertNotIn("ticks ago", text)

    def test_malformed_derived_tick_renders_no_age_claim(self):
        for bad in ("72000", 72000.5, True, None, {"tick": 72000}):
            text = self._areas_text(
                self._survey(derived_at_tick=bad))
            self.assertIn("Survey: Nearest water", text)
            self.assertNotIn("ticks ago", text)

    def test_survey_older_than_a_season_is_marked_stale(self):
        # The codebase's own staleness bar (survey.SEASON_TICKS,
        # the same bar the server's cached-survey staleness check
        # uses): age > SEASON_TICKS.
        text = self._areas_text(
            self._survey(derived_at_tick=72000 - 33601))
        self.assertIn("Survey (surveyed 33601 ticks ago, stale):",
                      text)
        # Exactly one season old is not stale yet (strict >).
        text = self._areas_text(
            self._survey(derived_at_tick=72000 - 33600))
        self.assertIn("Survey (surveyed 33600 ticks ago):", text)
        self.assertNotIn("stale", text)

    def test_missing_survey_renders_missing_state(self):
        text = self._areas_text(None)
        self.assertIn("Survey: not surveyed yet.", text)
        self.assertNotIn("ticks ago", text)

    def test_malformed_survey_renders_missing_state(self):
        text = self._areas_text("not-a-dict")
        self.assertIn("Survey: not surveyed yet.", text)

    def test_compact_form_carries_age(self):
        out = assembler._areas_compact(
            [self._area()],
            self._survey(derived_at_tick=71000), tick=72000)
        self.assertIn("Survey (surveyed 1000 ticks ago):", out)
        out = assembler._areas_compact([self._area()], None,
                                       tick=72000)
        self.assertIn("Survey: not surveyed yet.", out)


class TestAccountant(WikiFixtureMixin, unittest.TestCase):
    # The wiki path runs against the repo-local fixture (see
    # wiki_fixture.py), not the external DF wiki export: the
    # attention section carries the low-drink briefing's wiki
    # refs, so the uncut total below depends on the wiki backend.
    # CI has no export — without the fixture the refs vanish and
    # the total comes out 32 lower (1066), failing only in CI.
    def test_count_is_conservative(self):
        # The accountant over-counts vs the 4-char wire estimate.
        text = "x" * 120
        self.assertGreater(TokenAccountant.count(text),
                           TokenAccountant.wire_count(text))

    def test_fit_applies_cut_order(self):
        acct = TokenAccountant(target=100)
        snap = assemble(_state(), store=None,
                        detector=_Detector(), accountant=acct)
        # Over the tiny budget: cuts were applied, and the
        # never-cut sections (attention, header, status) survive.
        self.assertTrue(snap["cuts"])
        self.assertIn("attention", snap["sections"])
        self.assertIn("header", snap["sections"])
        self.assertIn("status", snap["sections"])
        # History (lowest priority) is cut first — but M9
        # (error surfacing) keeps a one-line short form
        # (ok/failed counts + the latest failure's outcome)
        # instead of dropping the section entirely, so the
        # failure memory survives under pressure.
        self.assertIn("history", snap["sections"])
        self.assertTrue(
            snap["sections"]["history"].startswith(
                "Recent decisions:"))
        # The cuts brought the total down from the uncut total,
        # but the never-cut floor (header + attention + status +
        # compacted sections + the suggestion, which names the
        # still build when no still exists) cannot go below the
        # measured floor for this state. The floor grew since the
        # test was written: the attention now carries the low-drink
        # briefing (~200 tokens of briefing text, never cut — the
        # model needs the teaching on the item it is facing) plus
        # its wiki-refs line (32 tokens, measured: attention is
        # 300 with refs, 268 without), the materials section
        # exists at all, the Flood section is a single line
        # (R2-14) whose cut form is the line itself (~21 tokens),
        # and the Clothing section's first line (15 tokens, cut
        # from 63) is now part of the floor too.
        # The bound is the measured uncut total for this fixture
        # state — every new section moves it, and the pin below
        # is the tripwire for silent catalog drift (R2-18/R2-19
        # precedent). It is measured against the repo-local
        # fixture wiki (this class uses WikiFixtureMixin), so the
        # same total holds with and without the external wiki
        # export present.
        uncut = assemble(_state(), store=None,
                         detector=_Detector(),
                         accountant=TokenAccountant(target=100000))
        self.assertLess(snap["tokens"], uncut["tokens"])
        # 1098 measured on the merged tree (2026-12-04 gate:
        # 1034 flood-only + 64 from the Clothing section);
        # 1100 after audit #13 (2026-12-05): the Stocks head now
        # glosses food as "food N total (edible raw M)", +2 tokens
        # ("total" + the parenthesis) — a deliberate snapshot
        # wording change, not catalog drift.
        # 1465 after the snapshot-affordance-layer track
        # (2026-12-05): the new Affordances section, +365 tokens
        # on this fixture state — the fixture's buildings list
        # holds one workshop with no subtype, so every
        # workshop-gated family renders BLOCKED with its full
        # unblock step (a real fort with workshops built renders
        # a short ready line instead). A deliberate snapshot
        # addition, not catalog drift: the section diffs to a
        # one-liner when unchanged, and its cut form is one line.
        # 1490 after the affordance-farm-light track (2026-12-05):
        # +25 for the farm line the fixture's fallow plot now
        # yields from the building list (the surface z comes from
        # ground_building_z, so no areas cache is needed) — the
        # same deliberate-addition class, not catalog drift.
        # 1569 after the affordance-own-labor-gate track
        # (2026-12-06): +79 for the two own-labor gate clauses
        # in the Affordances build line — this fixture's citizens
        # hold no labors at all, so both mapped kinds are
        # labor-blocked (clothier: no CLOTHESMAKER holder; forge:
        # no forge-labor holder) and each clause names the gate
        # plus the labor_toggle unblock step. Deliberate
        # snapshot addition, not catalog drift: the catalog pins
        # are untouched (the text lands in the snapshot, not
        # the catalog).
        # 1712 after the workshop-construction-labors-map track
        # (2026-12-06): +143 for the five new own-labor gate
        # clauses in the Affordances build line on this fixture
        # state (kitchen, carpenter, mason, craftsdwarf, loom —
        # the fixture's citizens hold no labors, so each mapped
        # kind that is material-ready here is labor-blocked and
        # its clause names the gate plus the labor_toggle
        # unblock step). Same deliberate-addition class as the
        # 1569 note, not catalog drift.
        # 1872 after wells-water-security (R2-12): +160 for
        # the no-well attention item + briefing + snapshot
        # line on this low-drink fixture (prose tightened
        # first: 2005 -> 1872). Deliberate addition.
        # 1883 after food-buffer-rot (2026-12-12): +11 for the
        # food stockpile entry the fixture state now carries
        # (buildings line). Deliberate fixture addition.
        self.assertEqual(uncut["tokens"], 1883)

    def test_no_affordances_env_omits_the_section(self):
        # DFH_NO_AFFORDANCES=1 (affordance A/B re-run,
        # 2026-12-05): the control arm runs the same code with
        # the section off, so the only rendered difference
        # between arms is the section itself. The env var is
        # read in assemble(), so every call site (tick path,
        # HTTP peek, routes) honors it the same way.
        with mock.patch.dict(os.environ,
                             {"DFH_NO_AFFORDANCES": "1"}):
            snap = assemble(_state(), store=None,
                            detector=_Detector(),
                            accountant=TokenAccountant(target=100000))
        self.assertNotIn("affordances", snap["sections"])
        self.assertNotIn("Affordances", snap["text"])
        snap_on = assemble(_state(), store=None,
                           detector=_Detector(),
                           accountant=TokenAccountant(target=100000))
        self.assertIn("affordances", snap_on["sections"])

    def test_fit_no_cuts_under_target(self):
        acct = TokenAccountant()
        sections = [{"name": "header", "text": "hi",
                     "priority": 99, "cut": lambda: ""}]
        kept, cuts = acct.fit(sections)
        self.assertEqual(cuts, [])
        self.assertEqual(len(kept), 1)

    def _ladder_sections(self, tokens):
        # One never-cut header plus one cuttable section of the
        # given size (count is len // 3); the cut compacts to a
        # one-liner, so the normal path would keep a compacted
        # form — the ladder stages are what change the outcome.
        return [
            {"name": "header", "text": "Header",
             "priority": 99, "cut": None},
            {"name": "units", "text": "x" * (tokens * 3),
             "priority": 10, "cut": lambda: "Units: compacted."},
        ]

    def test_fit_warning_stage_records_warning(self):
        # GLM Tier 2: the ladder was unenforced — a 70K-token
        # snapshot sailed through with only the target cut order.
        # Now the pre-cut total over WARNING_TOKENS records a
        # WARNING in cuts (the daemon journals the cuts list), and
        # the normal cut order still runs.
        acct = TokenAccountant()
        kept, cuts = acct.fit(self._ladder_sections(70000))
        self.assertTrue(any(c.startswith("WARNING:") for c in cuts))
        self.assertIn("units", [s["name"] for s in kept])
        self.assertEqual(kept[1]["text"], "Units: compacted.")

    def test_fit_compaction_stage_drops_cuttable_sections(self):
        # Over COMPACTION_TOKENS the compacted forms go too: only
        # the never-cut core is sent.
        acct = TokenAccountant()
        kept, cuts = acct.fit(self._ladder_sections(110000))
        self.assertTrue(any(c.startswith("COMPACTION:") for c in cuts))
        self.assertEqual([s["name"] for s in kept], ["header"])

    def test_fit_never_stage_sends_core_only(self):
        # Over NEVER_TOKENS no snapshot that size ever leaves
        # fit(): the core only, marked NEVER, and the post-fit
        # total is bounded by the core.
        acct = TokenAccountant()
        kept, cuts = acct.fit(self._ladder_sections(150000))
        self.assertTrue(any(c.startswith("NEVER:") for c in cuts))
        self.assertEqual([s["name"] for s in kept], ["header"])
        total = sum(acct.count(s["text"]) for s in kept)
        self.assertLess(total, 140000)

    def test_fit_second_pass_drops_when_compaction_still_over_target(self):
        # A compacted form that still leaves the snapshot over
        # target is not a fit: the section is dropped entirely.
        acct = TokenAccountant(target=30000)
        sections = [
            {"name": "header", "text": "Header",
             "priority": 99, "cut": None},
            {"name": "units", "text": "x" * (40000 * 3),
             "priority": 10,
             "cut": lambda: "y" * (35000 * 3)},
        ]
        kept, cuts = acct.fit(sections)
        self.assertEqual([s["name"] for s in kept], ["header"])
        self.assertTrue(any(c.startswith("dropped units")
                            for c in cuts))

    def test_jobs_cut_keeps_blocked_cancelled(self):
        # GLM Tier 2: the Jobs cut kept the first line only and
        # dropped the Blocked/cancelled block — the failure
        # feedback the section calls never-dropped. Under
        # pressure the cut form must still carry it.
        state = _state(jobs={
            "list": [{"type": "ConstructBuilding", "id": 7,
                      "suspend": True,
                      "reason": "Needs building material"}],
            "manager_orders": []})
        snap = assemble(state, store=None, detector=_Detector(),
                        accountant=TokenAccountant(target=100))
        jobs = snap["sections"]["jobs"]
        self.assertIn("Blocked/cancelled: 1.", jobs)
        self.assertIn("ConstructBuilding", jobs)
        self.assertIn("Needs building material", jobs)

    def test_jobs_cut_text_without_blocked_is_first_line(self):
        text = ("Jobs: 2 active.\n"
                "  By type: Mine 1, FellTree 1.")
        self.assertEqual(_jobs_cut_text(text), "Jobs: 2 active.")

    def test_assemble_diff_only_does_not_move_baselines(self):
        # GLM Tier 2: GET /v1/snapshot assembled with the Store,
        # so a read moved the live decider's diff baseline — and
        # two concurrent GETs interleaved baseline read/writes.
        # diff_only diffs against the baseline without writing it.
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "world.db")
            assemble(_state(), store=store, detector=_Detector())
            base = store.get_snapshot("stocks")
            self.assertIsNotNone(base)
            changed = _state()
            changed["stocks"]["drink_units"] = 8
            snap2 = assemble(changed, store=store,
                             detector=_Detector(), diff_only=True)
            # The changed section renders in full (it diffed),
            # but the baseline still holds the first state's text.
            self.assertNotIn("unchanged",
                             snap2["sections"]["stocks"])
            self.assertEqual(store.get_snapshot("stocks"), base)
            # A normal assemble moves the baseline to the new text.
            snap3 = assemble(changed, store=store,
                             detector=_Detector())
            self.assertEqual(
                store.get_snapshot("stocks")["text"],
                snap3["sections"]["stocks"])
            # And a diff_only repeat now reads "unchanged" against
            # the moved baseline.
            snap4 = assemble(changed, store=store,
                             detector=_Detector(), diff_only=True)
            self.assertIn("unchanged",
                          snap4["sections"]["stocks"])


class TestSuggest(unittest.TestCase):
    def test_flood_suggests_drain_task(self):
        # The driver CAN run composed tasks, so its flood
        # suggestion still names the drain_flood task route.
        items = [{"priority": 1, "kind": "flood",
                  "text": "FLOOD (danger): water cluster 0: "
                          "29 tiles.",
                  "unit_id": None, "pos": None,
                  "at_baseline": False}]
        out = suggest(_state(), items)
        self.assertIn("drain_flood task", out)
        self.assertIn("POST /v1/tasks/drain_flood", out)

    def test_threat_suggests_query(self):
        items = [{"priority": 1, "kind": "threat",
                  "text": "HOSTILE: a troll is at (38, 176, z124).",
                  "unit_id": 5490, "pos": [38, 176, 124],
                  "at_baseline": False}]
        out = suggest(_state(), items)
        self.assertIn("query unit 5490", out)

    def test_low_drink_suggests_brew(self):
        items = [{"priority": 2, "kind": "low_drink",
                  "text": "Drink is low: 9 units left.",
                  "unit_id": None, "pos": None,
                  "at_baseline": False}]
        out = suggest(_state(), items)
        self.assertIn("brew", out)

    def test_low_drink_no_still_suggests_building_still(self):
        # M1 run #4: the model enabled brewers and gathered plants
        # but never built the still, because the suggestion only ever
        # said "run the brew task" — and the brew task fails without
        # a still. With no still in state, the suggestion must name
        # the still build first.
        items = [{"priority": 2, "kind": "low_drink",
                  "text": "Drink is low: 9 units left.",
                  "unit_id": None, "pos": None,
                  "at_baseline": False}]
        out = suggest(_state(), items)
        self.assertIn("NO STILL EXISTS", out)
        self.assertIn("build_workshop kind=still", out)

    def test_low_drink_with_still_suggests_brew_task(self):
        # With a still present, the brew task is the right call.
        items = [{"priority": 2, "kind": "low_drink",
                  "text": "Drink is low: 9 units left.",
                  "unit_id": None, "pos": None,
                  "at_baseline": False}]
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 2}],
            "list": [{"id": 1, "type": "Workshop",
                      "subtype": "Still"},
                     {"id": 50, "type": "Stockpile",
                      "stockpile_categories": ["food"]}]})
        out = suggest(st, items)
        self.assertIn("run the brew task", out)
        self.assertNotIn("NO STILL EXISTS", out)

    def test_low_drink_no_still_names_free_site(self):
        # M1 run #6: the model stalled because the observation
        # gave it no free ground coordinates. When the daemon's
        # derived sites are passed in, the still-build suggestion
        # names the concrete coordinate.
        items = [{"priority": 2, "kind": "low_drink",
                  "text": "Drink is low: 9 units left.",
                  "unit_id": None, "pos": None,
                  "at_baseline": False}]
        sites = {"workshop_sites": [(96, 105, 175), (89, 105, 175)]}
        out = suggest(_state(), items, sites=sites)
        self.assertIn("build_workshop kind=still at 96, 105, 175", out)

    def test_distress_item_is_not_a_drink_or_food_shortage(self):
        # Live 2026-12-05 (affordance Arm B tick 2): the P2 distress
        # item's text says "check drink/food stocks first (the usual
        # cause)". The old substring match made the snapshot say the
        # fort was short on drink while its own Stocks line read drink
        # 828, and the suggestion proposed a brew every tick. The
        # item's kind is "distress" — a supply case only when a
        # companion low_drink / low_food item exists.
        items = [{"priority": 2, "kind": "distress",
                  "text": ("4 citizen(s) past a distress line: Kib "
                           "Rakustzim (stressed), Catten Titthalnil "
                           "(stressed) — check drink/food stocks first "
                           "(the usual cause)."),
                  "unit_id": None, "pos": None,
                  "at_baseline": False}]
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 1, "type": "Workshop",
                      "subtype": "Still"},
                     {"id": 50, "type": "Stockpile",
                      "stockpile_categories": ["food"]}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 828
        st["stocks"]["food_units"] = 59
        st["stocks"]["edible_raw_units"] = 17
        out = suggest(st, items)
        self.assertIsNone(out)
        self.assertNotIn("brew", (out or "").lower())
        self.assertNotIn("cook", (out or "").lower())

    def test_dying_dwarf_drink_ample_suggests_nothing_for_drink(self):
        # Fikod: a dwarf dying of thirst with drink in stock is
        # breaking, not thirsty for want of a brew — the
        # suggestion must not point at brewing.
        items = [{"priority": 0, "kind": "dying_dwarf",
                  "text": "SURVIVAL: Fikod is dying of thirst "
                          "(thirst 65190) — insane: he will not "
                          "drink reliably even with drink in "
                          "stock, so brewing will not save him.",
                  "unit_id": 1, "pos": None,
                  "at_baseline": False}]
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 1, "type": "Workshop",
                      "subtype": "Still"},
                     {"id": 50, "type": "Stockpile",
                      "stockpile_categories": ["food"]}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 85
        self.assertIsNone(suggest(st, items))

    def test_dying_dwarf_drink_low_suggests_brew(self):
        items = [{"priority": 0, "kind": "dying_dwarf",
                  "text": "SURVIVAL: Fikod is dying of thirst "
                          "(thirst 40000) — he will drink if drink "
                          "is in stock.",
                  "unit_id": 1, "pos": None,
                  "at_baseline": False}]
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 1, "type": "Workshop",
                      "subtype": "Still"},
                     {"id": 50, "type": "Stockpile",
                      "stockpile_categories": ["food"]}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 4
        out = suggest(st, items)
        self.assertIn("brew", out)

    def test_dying_dwarf_food_ample_suggests_nothing_for_food(self):
        items = [{"priority": 0, "kind": "dying_dwarf",
                  "text": "SURVIVAL: Fikod is starving "
                          "(hunger 60000) — insane: he will not "
                          "eat, so cooking will not save him.",
                  "unit_id": 1, "pos": None,
                  "at_baseline": False}]
        st = _state()
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 120
        st["stocks"]["food_units"] = 300
        st["stocks"]["edible_raw_units"] = 300
        self.assertIsNone(suggest(st, items))
        # No attention items, a still present, drink plentiful:
        # nothing urgent, so no suggestion. (A no-still state
        # with finite drink DOES get the proactive still-build
        # suggestion even with no attention items.)
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 1, "type": "Workshop",
                      "subtype": "Still"},
                     {"id": 50, "type": "Stockpile",
                      "stockpile_categories": ["food"]}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 120
        self.assertIsNone(suggest(st, []))

    def test_dying_dwarf_food_no_cookable_suggests_gather(self):
        # Live S2 336-03-07: a starving dwarf, eat-now 2, kitchen
        # present — but the only raw food is process-only plants
        # (red spinach, root hide) the cook refuses, and the cook
        # cancels daily with "Needs unrotten cookable solid
        # item". Suggesting cook points at a job the fort cannot
        # run; the suggestion must name gather instead.
        items = [{"priority": 0, "kind": "dying_dwarf",
                  "text": "SURVIVAL: Edem is starving "
                          "(hunger 60000) — he will eat if food "
                          "is in stock.",
                  "unit_id": 1, "pos": None,
                  "at_baseline": False}]
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 2}],
            "list": [{"id": 1, "type": "Workshop",
                      "subtype": "Still"},
                     {"id": 2, "type": "Workshop",
                      "subtype": "Kitchen"}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 120
        st["stocks"]["food_units"] = 7
        st["stocks"]["edible_raw_units"] = 0
        st["stocks"]["edible_raw_stacks"] = 0
        st["stocks"]["raw_food_stacks"] = 2
        st["items"] = {"by_type": []}
        out = suggest(st, items)
        self.assertIn("designate_gather", out)
        self.assertTrue(
            out.startswith("Suggested action: gather food first"),
            out)

    def test_dying_dwarf_food_no_cookable_suggests_gather_live(self):
        # Same case, live loop: the gather route names the
        # catalog action, never queue_job cook.
        items = [{"priority": 0, "kind": "dying_dwarf",
                  "text": "SURVIVAL: Edem is starving "
                          "(hunger 60000) — he will eat if food "
                          "is in stock.",
                  "unit_id": 1, "pos": None,
                  "at_baseline": False}]
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 2}],
            "list": [{"id": 1, "type": "Workshop",
                      "subtype": "Still"},
                     {"id": 2, "type": "Workshop",
                      "subtype": "Kitchen"}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 120
        st["stocks"]["food_units"] = 7
        st["stocks"]["edible_raw_units"] = 0
        st["stocks"]["edible_raw_stacks"] = 0
        st["stocks"]["raw_food_stacks"] = 2
        st["items"] = {"by_type": []}
        out = suggest(st, items, live=True)
        self.assertIn("designate_gather", out)
        self.assertTrue(
            out.startswith("Suggested action: gather food first"),
            out)

    def test_dying_dwarf_food_cookable_suggests_cook(self):
        # Control: edible raw on hand, the cook suggestion stands.
        items = [{"priority": 0, "kind": "dying_dwarf",
                  "text": "SURVIVAL: Edem is starving "
                          "(hunger 60000) — he will eat if food "
                          "is in stock.",
                  "unit_id": 1, "pos": None,
                  "at_baseline": False}]
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 2}],
            "list": [{"id": 1, "type": "Workshop",
                      "subtype": "Still"},
                     {"id": 2, "type": "Workshop",
                      "subtype": "Kitchen"}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 120
        st["stocks"]["food_units"] = 25
        st["stocks"]["edible_raw_units"] = 5
        st["stocks"]["edible_raw_stacks"] = 2
        st["items"] = {"by_type": []}
        out = suggest(st, items)
        self.assertIn("run the cook task", out)
        self.assertNotIn("designate_gather", out)

    def test_dying_dwarf_drink_insane_with_ghost_suggests_slab(self):
        # Live S2: a dwarf dying insane of thirst with drink in
        # stock, a named ghost haunting, stone on hand — the
        # suggestion must surface the slab route (the lever the
        # snapshot already briefs), not the proactive brew.
        items = [{"priority": 0, "kind": "dying_dwarf",
                  "text": "SURVIVAL: Stukos is dying of thirst "
                          "(thirst 70301) — insane: he will not "
                          "drink reliably even with drink in "
                          "stock, so brewing will not save him.",
                  "unit_id": 1, "pos": None,
                  "at_baseline": False}]
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 25, "type": "Workshop",
                      "subtype": "Still"}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 33
        st["stocks"]["stone_units"] = 500
        st["units"] = dict(st["units"])
        st["units"]["ghosts"] = [
            {"id": 900, "name": "Goden Zonurvad",
             "profession": "Herbalist", "race": "DWARF",
             "pos": [75, 105, 66], "kind": "ghost", "role": None}]
        sites = {"workshop_sites": [(96, 105, 175)]}
        out = suggest(st, items, sites=sites, live=True)
        self.assertIn("memorial", out)
        self.assertIn("Goden Zonurvad", out)
        self.assertNotIn("queue_job brew", out)
        self.assertNotIn("run the brew task", out)

    def test_dying_dwarf_drink_insane_no_stone_no_slab(self):
        # Same case with no stone (live S2: stone 0) AND no able
        # miner (this fixture's citizens hold no MINE): the dig
        # gates fail, so the slab route is blocked and the
        # fall-through applies as before. Stone 0 alone no longer
        # blocks it — see the dig tests below.
        items = [{"priority": 0, "kind": "dying_dwarf",
                  "text": "SURVIVAL: Stukos is dying of thirst "
                          "(thirst 70301) — insane: he will not "
                          "drink reliably even with drink in "
                          "stock, so brewing will not save him.",
                  "unit_id": 1, "pos": None,
                  "at_baseline": False}]
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 25, "type": "Workshop",
                      "subtype": "Still"}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 33
        st["stocks"]["stone_units"] = 0
        st["units"] = dict(st["units"])
        st["units"]["ghosts"] = [
            {"id": 900, "name": "Goden Zonurvad",
             "profession": "Herbalist", "race": "DWARF",
             "pos": [75, 105, 66], "kind": "ghost", "role": None}]
        sites = {"workshop_sites": [(96, 105, 175)]}
        out = suggest(st, items, sites=sites, live=True)
        self.assertNotIn("memorial", out or "")
        self.assertNotIn("slab", (out or "").lower())

    def _slab_stone_zero_state(self, mason=True, miner=True):
        # Dying-insane-of-thirst state, drink in stock, ghost
        # named, stone 0 — the ghost-slab-chain-stone-zero leg.
        # ``miner`` gives citizen 0 the MINE labor (stress
        # category 3, the live Athelunol shape) so the dig gates
        # pass; without it the gates fail.
        items = [{"priority": 0, "kind": "dying_dwarf",
                  "text": "SURVIVAL: Stukos is dying of thirst "
                          "(thirst 70301) — insane: he will not "
                          "drink reliably even with drink in "
                          "stock, so brewing will not save him.",
                  "unit_id": 1, "pos": None,
                  "at_baseline": False}]
        workshops = [{"id": 25, "type": "Workshop",
                      "subtype": "Still"},
                     {"id": 50, "type": "Stockpile",
                      "stockpile_categories": ["food"]}]
        if mason:
            workshops.append({"id": 26, "type": "Workshop",
                              "subtype": "Masons"})
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": workshops})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 33
        st["stocks"]["stone_units"] = 0
        st["units"] = dict(st["units"])
        st["units"]["ghosts"] = [
            {"id": 900, "name": "Goden Zonurvad",
             "profession": "Herbalist", "race": "DWARF",
             "pos": [75, 105, 66], "kind": "ghost", "role": None}]
        if miner:
            st["units"]["citizens"][0]["labors"] = ["MINE"]
        sites = {"workshop_sites": [(96, 105, 175)]}
        return st, items, sites

    def _dig_site(self):
        # The §5 site shape (planner slab tests): stairs
        # (97, 97, 175), room z174.
        return {"stairs": (97, 97, 175),
                "room": (94, 94, 174, 100, 100, 174),
                "surface_z": 175}

    def test_dying_dwarf_drink_insane_stone_zero_digs(self):
        # Workshop present + stone 0, gates passing, site on
        # hand: the suggestion is the concrete dig for stone
        # (the same §5 plan rule 4a queues), not the proactive
        # brew — the S2 decisions 1435-1441 failure, fixed.
        st, items, sites = self._slab_stone_zero_state(mason=True)
        out = suggest(st, items, sites=sites, live=True,
                      dig_site=self._dig_site())
        self.assertIn("dig_to_completion", out)
        self.assertIn("dig down for stone", out)
        self.assertIn("Goden Zonurvad", out)
        self.assertIn("mode=down-stair", out)
        self.assertNotIn("queue_job brew", out)
        self.assertNotIn("build_farm_plot", out)

    def test_dying_dwarf_drink_insane_stone_zero_no_site(self):
        # Gates pass but no dig site on hand: the suggestion is
        # the held diagnosis naming the dig, never a brew/farm.
        st, items, sites = self._slab_stone_zero_state(mason=True)
        out = suggest(st, items, sites=sites, live=True)
        self.assertIn("slab blocked on stone", out)
        self.assertIn("dig down for stone", out)
        self.assertIn("Goden Zonurvad", out)
        self.assertNotIn("queue_job brew", out)
        self.assertNotIn("build_farm_plot", out)

    def test_dying_dwarf_drink_insane_stone_zero_mason_missing(self):
        # The earlier leg through the same suggestion: no
        # mason's yet, stone 0 — the dig is still suggested.
        st, items, sites = self._slab_stone_zero_state(mason=False)
        out = suggest(st, items, sites=sites, live=True,
                      dig_site=self._dig_site())
        self.assertIn("dig_to_completion", out)
        self.assertIn("dig down for stone", out)
        self.assertNotIn("queue_job brew", out)

    def _slab_food_stone_zero_state(self, mason=True, miner=True):
        # Food half of _slab_stone_zero_state: dying-insane of
        # hunger, food in stock (edible_raw 25, above the
        # _dying_food_low warn line of 15), ghost named, stone
        # 0. Drink 120 keeps the proactive brew fallback quiet
        # so the fall-through reads clean.
        items = [{"priority": 0, "kind": "dying_dwarf",
                  "text": "SURVIVAL: Edem is starving "
                          "(hunger 60000) — insane: he will not "
                          "eat reliably even with food in "
                          "stock, so cooking will not save him.",
                  "unit_id": 1, "pos": None,
                  "at_baseline": False}]
        workshops = [{"id": 25, "type": "Workshop",
                      "subtype": "Still"},
                     {"id": 50, "type": "Stockpile",
                      "stockpile_categories": ["food"]}]
        if mason:
            workshops.append({"id": 26, "type": "Workshop",
                              "subtype": "Masons"})
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": workshops})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 120
        st["stocks"]["food_units"] = 25
        st["stocks"]["edible_raw_units"] = 25
        st["stocks"]["edible_raw_stacks"] = 2
        st["stocks"]["stone_units"] = 0
        st["units"] = dict(st["units"])
        st["units"]["ghosts"] = [
            {"id": 900, "name": "Goden Zonurvad",
             "profession": "Herbalist", "race": "DWARF",
             "pos": [75, 105, 66], "kind": "ghost", "role": None}]
        st["items"] = {"by_type": []}
        if miner:
            st["units"]["citizens"][0]["labors"] = ["MINE"]
        sites = {"workshop_sites": [(96, 105, 175)]}
        return st, items, sites

    def test_dying_dwarf_food_insane_with_ghost_suggests_slab(self):
        # Food half of the drink-branch slab route (ghost-slab):
        # a dwarf dying insane of hunger with food in stock, a
        # named ghost haunting, stone on hand — the suggestion
        # must surface the slab route, not the proactive cook.
        # Fixture values are the live S2 drink-branch ones
        # (Stukos thirst 70301, drink 33, ghost Goden Zonurvad,
        # stone 500, site (96, 105, 175)) with the hunger half
        # substituted: food in stock reads edible_raw 25, above
        # the _dying_food_low warn line (15).
        items = [{"priority": 0, "kind": "dying_dwarf",
                  "text": "SURVIVAL: Edem is starving "
                          "(hunger 60000) — insane: he will not "
                          "eat reliably even with food in "
                          "stock, so cooking will not save him.",
                  "unit_id": 1, "pos": None,
                  "at_baseline": False}]
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 25, "type": "Workshop",
                      "subtype": "Still"}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 120
        st["stocks"]["food_units"] = 25
        st["stocks"]["edible_raw_units"] = 25
        st["stocks"]["edible_raw_stacks"] = 2
        st["stocks"]["stone_units"] = 500
        st["units"] = dict(st["units"])
        st["units"]["ghosts"] = [
            {"id": 900, "name": "Goden Zonurvad",
             "profession": "Herbalist", "race": "DWARF",
             "pos": [75, 105, 66], "kind": "ghost", "role": None}]
        st["items"] = {"by_type": []}
        sites = {"workshop_sites": [(96, 105, 175)]}
        out = suggest(st, items, sites=sites, live=True)
        self.assertIn("memorial", out)
        self.assertIn("Goden Zonurvad", out)
        self.assertNotIn("queue_job cook", out)
        self.assertNotIn("run the cook task", out)

    def test_dying_dwarf_food_insane_with_ghost_suggests_slab_offline(self):
        # Same case, M1-driver text (live=False): the slab route
        # names the ghost and the reason cooking will not save
        # the dwarf.
        items = [{"priority": 0, "kind": "dying_dwarf",
                  "text": "SURVIVAL: Edem is starving "
                          "(hunger 60000) — insane: he will not "
                          "eat reliably even with food in "
                          "stock, so cooking will not save him.",
                  "unit_id": 1, "pos": None,
                  "at_baseline": False}]
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 25, "type": "Workshop",
                      "subtype": "Still"}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 120
        st["stocks"]["food_units"] = 25
        st["stocks"]["edible_raw_units"] = 25
        st["stocks"]["edible_raw_stacks"] = 2
        st["stocks"]["stone_units"] = 500
        st["units"] = dict(st["units"])
        st["units"]["ghosts"] = [
            {"id": 900, "name": "Goden Zonurvad",
             "profession": "Herbalist", "race": "DWARF",
             "pos": [75, 105, 66], "kind": "ghost", "role": None}]
        st["items"] = {"by_type": []}
        sites = {"workshop_sites": [(96, 105, 175)]}
        out = suggest(st, items, sites=sites, live=False)
        self.assertIn("Goden Zonurvad", out)
        self.assertIn("slab route lays the ghost to rest", out)
        self.assertNotIn("run the cook task", out)

    def test_dying_dwarf_food_insane_stone_zero_digs(self):
        # Food half of the drink stone-zero dig test: workshop
        # present + stone 0, gates passing, site on hand — the
        # suggestion is the concrete dig for stone, not the
        # proactive cook.
        st, items, sites = self._slab_food_stone_zero_state(
            mason=True)
        out = suggest(st, items, sites=sites, live=True,
                      dig_site=self._dig_site())
        self.assertIn("dig_to_completion", out)
        self.assertIn("dig down for stone", out)
        self.assertIn("Goden Zonurvad", out)
        self.assertIn("mode=down-stair", out)
        self.assertNotIn("queue_job cook", out)
        self.assertNotIn("run the cook task", out)

    def test_dying_dwarf_food_insane_stone_zero_no_site(self):
        # Gates pass but no dig site on hand: the suggestion is
        # the held diagnosis naming the dig, never a cook.
        st, items, sites = self._slab_food_stone_zero_state(
            mason=True)
        out = suggest(st, items, sites=sites, live=True)
        self.assertIn("slab blocked on stone", out)
        self.assertIn("dig down for stone", out)
        self.assertIn("Goden Zonurvad", out)
        self.assertNotIn("queue_job cook", out)
        self.assertNotIn("run the cook task", out)

    def test_dying_dwarf_food_insane_stone_zero_mason_missing(self):
        # The earlier leg through the same suggestion: no
        # mason's yet, stone 0 — the dig is still suggested.
        st, items, sites = self._slab_food_stone_zero_state(
            mason=False)
        out = suggest(st, items, sites=sites, live=True,
                      dig_site=self._dig_site())
        self.assertIn("dig_to_completion", out)
        self.assertIn("dig down for stone", out)
        self.assertNotIn("queue_job cook", out)

    def test_dying_dwarf_food_insane_stone_zero_gates_fail_no_slab(self):
        # Stone 0 AND the dig gates failing (no able miner):
        # the slab route is blocked, so no slab is suggested
        # and the fall-through applies as before — the live S1
        # shape (Logem Raving, 1 citizen, no able miner).
        st, items, sites = self._slab_food_stone_zero_state(
            mason=True, miner=False)
        out = suggest(st, items, sites=sites, live=True)
        self.assertNotIn("memorial", out or "")
        self.assertNotIn("slab", (out or "").lower())
        self.assertNotIn("cook", (out or "").lower())

    def test_proactive_still_suggestion_without_drink_item(self):
        # M1 run #7 tick 1: drink 32 is above the attention warn
        # threshold (20), so no drink item fired and the model got
        # no suggestion and no site coordinate. The fallback fires
        # the still build proactively when there is no still and
        # drink is finite (< 50).
        st = _state()
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 32
        out = suggest(st, [])
        self.assertIn("NO STILL EXISTS", out)
        self.assertIn("build_workshop kind=still", out)

    def test_proactive_brew_suggestion_with_still(self):
        # M1 runs #15 and #16b: the model built the still, queued
        # barrels and beds, and never brewed — drink fell 38 -> 34
        # with no suggestion, because no low-drink attention item
        # fired (drink above the warn threshold of 20) and the
        # proactive fallback only fires when no still exists. With
        # a still present, drink finite (< 50), and a brew
        # possible, suggest the brew task. (The plant count is a
        # by_material PLANT entry flagged brewable by stocks.lua —
        # a DRINK entry is brewed drink and does not count;
        # 2026-11-27, external review C3.)
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 2}],
            "list": [{"id": 1, "type": "Workshop",
                      "subtype": "Carpenters"},
                     {"id": 2, "type": "Workshop",
                      "subtype": "Still"}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 34
        st["stocks"]["empty_barrels"] = 2
        st["stocks"]["by_material"] = list(st["stocks"]["by_material"])
        st["stocks"]["by_material"].append(
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 35})
        out = suggest(st, [])
        self.assertTrue(
            out.startswith("Suggested action: run the brew task"),
            out)
        self.assertNotIn("NO STILL EXISTS", out)

    def test_proactive_brew_blocked_suggests_gather(self):
        # Same setup, but no empty barrel: the suggestion must
        # name the gathering fix as the immediate action, not a
        # brew the fort cannot run. ("Only then run the brew
        # task" is the deferred follow-up, so the check is on
        # what the suggestion starts with.)
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 2}],
            "list": [{"id": 1, "type": "Workshop",
                      "subtype": "Carpenters"},
                     {"id": 2, "type": "Workshop",
                      "subtype": "Still"}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 34
        st["stocks"]["empty_barrels"] = 0
        st["stocks"]["by_material"] = list(st["stocks"]["by_material"])
        st["stocks"]["by_material"].append(
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 35})
        out = suggest(st, [])
        self.assertTrue(
            out.startswith(
                "Suggested action: gather the brewing materials"),
            out)

    def _farm_state(self, with_plot=False, seeds=6):
        # A still exists and drink is plentiful, so neither the
        # still-build nor the brew branch fires; only the farm
        # branch can. category_stacks.SEEDS is the raw
        # game-category count (it includes seeds still in the
        # wagon, unlike seeds_stacks).
        buildings = [{"id": 1, "type": "Workshop",
                      "subtype": "Still"},
                     {"id": 50, "type": "Stockpile",
                      "stockpile_categories": ["food"]}]
        if with_plot:
            buildings.append({"id": 2, "type": "FarmPlot",
                              "x1": 82, "y1": 82, "x2": 84, "y2": 84,
                              "z": 49, "construction_stage": 3})
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": buildings})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 120
        st["stocks"]["category_stacks"] = {"SEEDS": seeds}
        return st

    def test_proactive_farm_suggestion_no_plot_with_seeds(self):
        st = self._farm_state()
        sites = {"farm_site": (82, 82, 175)}
        out = suggest(st, [], sites=sites)
        self.assertIn("NO FARM PLOT EXISTS", out)
        self.assertIn("build_farm_plot at 82, 82, 175", out)
        self.assertIn("POST /v1/tasks/farm", out)

    def test_no_farm_suggestion_when_plot_exists(self):
        st = self._farm_state(with_plot=True)
        self.assertIsNone(suggest(st, []))

    def test_no_farm_suggestion_without_seeds(self):
        st = self._farm_state(seeds=0)
        self.assertIsNone(suggest(st, []))


class TestSuggestLive(unittest.TestCase):
    """The live-loop suggestion variant (decider information,
    2026-12-02): catalog actions with real ids, never a query
    (no query route in live play). Composed tasks run live
    since G6; the suggestion keeps the explicit catalog form.
    The driver text is pinned by TestSuggest."""

    def _drink_item(self):
        return [{"priority": 2, "kind": "low_drink",
                 "text": "Drink is low: 9 units left.",
                 "unit_id": None, "pos": None,
                 "at_baseline": False}]

    def _food_item(self):
        return [{"priority": 2, "kind": "low_food",
                 "text": "Food is low: 3 edible units.",
                 "unit_id": None, "pos": None,
                 "at_baseline": False}]

    def _brewable_state(self, buildings):
        st = _state(buildings=buildings)
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 9
        st["stocks"]["empty_barrels"] = 2
        st["stocks"]["by_material"] = list(
            st["stocks"]["by_material"])
        st["stocks"]["by_material"].append(
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 35})
        return st

    def test_live_threat_names_no_query(self):
        items = [{"priority": 1, "kind": "threat",
                  "text": "HOSTILE: a troll is at (38, 176, z124).",
                  "unit_id": 5490, "pos": [38, 176, 124],
                  "at_baseline": False}]
        out = suggest(_state(), items, live=True)
        self.assertNotIn("query unit", out)
        self.assertIn("keeps the game paused while deciding", out)
        self.assertIn("lets the game run until the next tick", out)
        self.assertIn("no attack action", out)

    def test_live_flood_names_drain_flood_action(self):
        # The live suggestion for a flood names the
        # drain_flood action the live loop can run — never a
        # composed task or a POST (the S2 2026-12-04 failure:
        # the old text pointed at POST /v1/tasks/drain_flood,
        # the model proposed drain_flood as an action, and the
        # validator rejected it as unknown).
        items = [{"priority": 1, "kind": "flood",
                  "text": "FLOOD (danger): water cluster 0: "
                          "29 tiles.",
                  "unit_id": None, "pos": None,
                  "at_baseline": False}]
        out = suggest(_state(), items, live=True)
        self.assertIn("drain_flood action", out)
        self.assertNotIn("task:", out)
        self.assertNotIn("POST /v1/tasks", out)

    def test_live_low_drink_names_queue_job_with_still_id(self):
        st = self._brewable_state({
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 9, "type": "Workshop",
                      "subtype": "Still",
                      "construction_stage": 3},
                     {"id": 50, "type": "Stockpile",
                      "stockpile_categories": ["food"]}]})
        out = suggest(st, self._drink_item(), live=True)
        self.assertIn("queue_job brew at Still bldg_9", out)
        self.assertNotIn("task:", out)
        self.assertNotIn("POST /v1/tasks", out)

    def test_live_low_drink_no_still_names_build_then_brew(self):
        st = self._brewable_state({
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 6, "type": "Workshop",
                      "subtype": "Carpenters",
                      "construction_stage": 3}]})
        sites = {"workshop_sites": [(96, 105, 175)]}
        out = suggest(st, self._drink_item(), sites=sites, live=True)
        self.assertIn("NO STILL EXISTS", out)
        self.assertIn("build_workshop kind=still at 96, 105, 175",
                      out)
        self.assertIn("queue_job brew at the new still", out)
        self.assertNotIn("run the brew task", out)

    def test_live_low_food_names_queue_job_with_kitchen_id(self):
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 9, "type": "Workshop",
                      "subtype": "Kitchen",
                      "construction_stage": 3}]})
        out = suggest(st, self._food_item(), live=True)
        self.assertIn("queue_job cook at Kitchen bldg_9", out)
        self.assertNotIn("task:", out)
        self.assertNotIn("POST /v1/tasks", out)

    def test_live_low_food_no_kitchen_names_build(self):
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 6, "type": "Workshop",
                      "subtype": "Carpenters",
                      "construction_stage": 3}]})
        sites = {"workshop_sites": [(96, 105, 175)]}
        out = suggest(st, self._food_item(), sites=sites, live=True)
        self.assertIn("NO KITCHEN EXISTS", out)
        self.assertIn("build_workshop kind=Kitchen at 96, 105, 175",
                      out)
        self.assertNotIn("run the cook task", out)

    def test_live_proactive_farm_names_set_farm_crop(self):
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 9, "type": "Workshop",
                      "subtype": "Still",
                      "construction_stage": 3},
                     {"id": 50, "type": "Stockpile",
                      "stockpile_categories": ["food"]}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 120
        st["stocks"]["category_stacks"] = {"SEEDS": 30}
        sites = {"farm_site": (82, 82, 175)}
        out = suggest(st, [], sites=sites, live=True)
        self.assertIn("NO FARM PLOT EXISTS", out)
        self.assertIn("build_farm_plot at 82, 82, 175", out)
        self.assertIn("set_farm_crop on the new plot", out)
        self.assertNotIn("POST /v1/tasks/farm", out)


class TestBuildingsAndStocksVisibility(unittest.TestCase):
    # Mikey, 2026-11-26: M1 ticks 1 and 4 burned idle ticks asking
    # what the single existing building is, and by tick 6 three
    # brewers were enabled without ever checking whether a Still
    # existed. The snapshot must surface the workshops (subtype +
    # state) and the brewable plant count directly.
    def test_buildings_names_workshop_subtype_and_still_none(self):
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1},
                        {"type": "Bed", "count": 10}],
            "list": [{"id": 7, "type": "Workshop",
                      "subtype": "Carpenters",
                      "construction_stage": 3}]})
        text, short = _buildings(st)
        self.assertIn("Carpenters bldg_7 (built)", text)
        self.assertIn("Still: none", text)
        self.assertIn("Bed x10", text)
        self.assertNotIn("Workshop x", text)
        # The short form is the diffed one-liner ("buildings:
        # unchanged (SHORT)"). It must carry the subtypes too:
        # M1 run #7 tick 6 re-asked what the building was because
        # the one-liner said only "1 buildings".
        self.assertIn("Carpenters bldg_7 (built)", short)
        self.assertIn("Still: none", short)

    def test_buildings_names_still_when_present(self):
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 2}],
            "list": [{"id": 7, "type": "Workshop",
                      "subtype": "Carpenters",
                      "construction_stage": 3},
                     {"id": 8, "type": "Workshop",
                      "subtype": "Still",
                      "construction_stage": 1}]})
        text, _short = _buildings(st)
        self.assertIn("Carpenters bldg_7 (built)", text)
        self.assertIn("Still bldg_8 (under construction)", text)
        self.assertNotIn("Still: none", text)

    def test_stocks_head_line_has_brewable_plants(self):
        st = _state()
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["brewable_stacks"] = 2
        st["stocks"]["by_material"] = [
            {"type": "DRINK",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:DRINK",
             "units": 12},
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 5},
            {"material": "wood", "units": 211}]
        text, _short = _stocks(st, None, 0)
        # Only the flagged PLANT entry counts; brewed drink does
        # not (the old rule had this exactly backwards: it counted
        # the 12 drink and ignored the 5 plants — 2026-11-27 C3).
        # The stacks LEAD: 5 units in 2 stacks brew 2 drinks,
        # not 5 — the old units-first form ("brewable plants 5
        # (2 stacks)") made the model read 5 plants as 5 brews.
        self.assertIn("brewable plants 2 stacks "
                      "(5 plants; 1 stack = 1 brew)",
                      text.split("\n")[0])
        # No barrels key in this fixture, no brews queued: both
        # stacks are still brewable, fort-wide.
        self.assertIn("2 more brews possible (fort-wide)",
                      text.split("\n")[0])

    def test_stocks_head_line_old_collect_without_stacks(self):
        # No stacks key: the units print alone, exactly as before.
        st = _state()
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["by_material"] = [
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 5}]
        text, _short = _stocks(st, None, 0)
        head = text.split("\n")[0]
        self.assertIn("brewable plants 5", head)
        self.assertNotIn("brewable plants 5 (", head)

    def test_stocks_head_line_names_rotten_brewable_stacks(self):
        # 2026-12-05: a scratch fort's 6 brewable stacks were all
        # rotten plump helmets and every brew cancelled. The
        # corrected collect reads 0 brewable stacks — but the
        # model still needs to see the rotten stock, or 0 reads
        # as "nothing to brew from, ever" instead of "rotten
        # stock — gather fresh plants".
        st = _state()
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["brewable_stacks"] = 0
        st["stocks"]["brewable_rotten_stacks"] = 6
        st["stocks"]["by_material"] = []
        text, _short = _stocks(st, None, 0)
        head = text.split("\n")[0]
        self.assertIn("brewable plants 0 stacks "
                      "(0 plants; 1 stack = 1 brew)", head)
        self.assertIn("unusable brewable stacks: 6 rotten "
                      "— gather fresh plants", head)
        self.assertIn("0 more brews possible (fort-wide)", head)

    def test_stocks_head_line_names_forbidden_brewable_stacks(self):
        st = _state()
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["brewable_stacks"] = 1
        st["stocks"]["brewable_forbidden_stacks"] = 2
        st["stocks"]["by_material"] = [
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 3}]
        text, _short = _stocks(st, None, 0)
        head = text.split("\n")[0]
        self.assertIn("brewable plants 1 stacks "
                      "(3 plants; 1 stack = 1 brew)", head)
        self.assertIn("unusable brewable stacks: 2 forbidden "
                      "— gather fresh plants", head)

    def test_stocks_head_line_old_collect_without_rotten_keys(self):
        # No rotten/forbidden keys: no unusable clause, exactly
        # as before — an old collect must not invent one.
        st = _state()
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["brewable_stacks"] = 2
        st["stocks"]["by_material"] = [
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 5}]
        text, _short = _stocks(st, None, 0)
        head = text.split("\n")[0]
        self.assertNotIn("unusable brewable stacks", head)

    def test_stocks_head_line_names_queued_brews_and_remaining(self):
        # Scratch decision 15 (tick 14966): 11 plants in 9 stacks
        # with 6 brews already queued — the model asked for 6 more
        # at the second still. The head must say how many brews
        # are already holding stock and how many are still
        # possible, fort-wide, so that ask reads as wrong.
        st = _state()
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["brewable_stacks"] = 9
        st["stocks"]["empty_barrels"] = 12
        st["stocks"]["by_material"] = [
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 11}]
        st["jobs"] = {"list": [
            {"job_type": 211, "reaction": "BREW_DRINK_FROM_PLANT",
             "id": 100 + i} for i in range(6)]}
        text, _short = _stocks(st, None, 0)
        head = text.split("\n")[0]
        self.assertIn("brewable plants 9 stacks "
                      "(11 plants; 1 stack = 1 brew)", head)
        self.assertIn("6 brews already queued or in progress — "
                      "3 more brews possible (fort-wide)", head)

    def test_stocks_head_line_counts_brews_in_progress(self):
        # 2026-12-05 live: the model queued 6 more brews against 6
        # stacks while 6 brews were already in flight. A claimed
        # brew stays in the world job list until it starts, so the
        # queued count alone missed it — the head must count
        # citizens currently brewing too, once per job id.
        st = _state()
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["brewable_stacks"] = 9
        st["stocks"]["empty_barrels"] = 12
        st["stocks"]["by_material"] = [
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 11}]
        st["jobs"] = {"list": [
            {"job_type": 211, "reaction": "BREW_DRINK_FROM_PLANT",
             "id": 100}]}
        st["units"] = {"citizens": [
            {"id": 1, "name": "Udil Testdwarf", "idle": False,
             "job": {"type": "CustomReaction", "id": 101,
                     "pos": [0, 0, 0], "job_type": 211,
                     "reaction": "BREW_DRINK_FROM_PLANT"}},
            {"id": 2, "name": "Deduk Stakudunib", "idle": True,
             "job": None}]}
        text, _short = _stocks(st, None, 0)
        head = text.split("\n")[0]
        self.assertIn("2 brews already queued or in progress — "
                      "7 more brews possible (fort-wide)", head)

    def test_stocks_head_line_names_ungathered_field_count(self):
        # The ~1,029 brewable shrubs in the field lived only in
        # the daemon's gather_box_diag rows — the model never saw
        # them. The head prints the live probe count beside the
        # in-stock stacks, with the gather box to act on.
        st = _state()
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["brewable_stacks"] = 9
        st["stocks"]["by_material"] = [
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 11}]
        text, _short = _stocks(
            st, None, 0, gather_brewable_unmarked=1029,
            gather_box=[134, 42, 50, 144, 52, 50])
        head = text.split("\n")[0]
        self.assertIn("brewable ungathered in the field: "
                      "1029 shrubs across the map (gather box "
                      "[134, 42, 50, 144, 52, 50] is one "
                      "11x11 patch of it, scored for "
                      "edible+brewable shrubs)", head)

    def test_stocks_head_line_ungathered_zero_and_unknown(self):
        # 0 is a real probe read (nothing left to gather); None
        # (no probe yet) omits the clause, never a guessed count.
        st = _state()
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["brewable_stacks"] = 9
        st["stocks"]["by_material"] = [
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 11}]
        text, _short = _stocks(
            st, None, 0, gather_brewable_unmarked=0,
            gather_box=[134, 42, 50, 144, 52, 50])
        self.assertIn("brewable ungathered in the field: 0 "
                      "shrubs — the gather box holds edible "
                      "shrubs instead (gather for food)",
                      text.split("\n")[0])
        text, _short = _stocks(st, None, 0)
        self.assertNotIn("ungathered", text.split("\n")[0])
        # A malformed count (a bool, a string) is unknown too.
        text, _short = _stocks(
            st, None, 0, gather_brewable_unmarked=True)
        self.assertNotIn("ungathered", text.split("\n")[0])

    def test_stocks_head_line_has_empty_barrels_and_food_stacks(self):
        # Reinforced 2026-11-27: the barrel count is the brew
        # bottleneck and the stack count is what cooking needs —
        # both are exact stock in the head line, not a flag.
        st = _state()
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["empty_barrels"] = 2
        st["stocks"]["food_stacks"] = 12
        text, _short = _stocks(st, None, 0)
        head = text.split("\n")[0]
        self.assertIn("empty barrels 2", head)
        self.assertIn("food stacks 12", head)

    def test_buildings_names_civzone_kind(self):
        # Idle-and-breaking-dwarf: the buildings collect now
        # carries a Civzone's kind (buildings.lua zone_kind),
        # and the map prints it — the model must tell a meeting
        # area from a pen without guessing.
        st = _state(buildings={
            "summary": [{"type": "Civzone", "count": 2}],
            "list": [{"id": 9, "type": "Civzone",
                      "zone_kind": "meeting_area",
                      "x1": 90, "y1": 90, "x2": 92, "y2": 92,
                      "z": 175, "center": [91, 91, 175]},
                     {"id": 10, "type": "Civzone",
                      "x1": 95, "y1": 90, "x2": 97, "y2": 92,
                      "z": 175, "center": [96, 91, 175]}]})
        text, _short = _buildings(st)
        self.assertIn("Civzone (meeting_area) bldg_9", text)
        # A Civzone with no kind reads as a bare Civzone, never
        # a guessed kind.
        self.assertIn("Civzone bldg_10", text)
        self.assertNotIn("Civzone (meeting_area) bldg_10", text)

    def test_assemble_carries_calendar_date(self):
        # The M1 driver's start_tick log took "date" from the
        # status section text ("Population: ...") — the wrong line.
        # The snapshot carries the calendar date as a field.
        snap = assemble(_state(), store=None, detector=_Detector())
        self.assertEqual(snap["date"], "125-06-02")
        self.assertNotIn("Population", snap["date"])


class TestGatherSection(unittest.TestCase):
    """Audit finding #8: the snapshot names the daemon's cached
    derived gather box every tick it exists."""

    BOX = [134, 42, 50, 144, 52, 50]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_gather_line_names_box_and_count(self):
        text, short = _gather(self.BOX, 1029)
        self.assertEqual(
            text, "Gather: gather plants at "
            "[134, 42, 50, 144, 52, 50] (designate_gather) — "
            "1029 unmarked brewable shrubs there.")
        self.assertNotIn("Gather:", short)
        self.assertIn("[134, 42, 50, 144, 52, 50]", short)

    def test_gather_line_names_box_without_count_when_unknown(self):
        # Partial probe: the box is derived but the field count
        # is unknown — the box is still named, never a guessed
        # count.
        for count in (None, True, "1029"):
            text, _short = _gather(self.BOX, count)
            self.assertIn("[134, 42, 50, 144, 52, 50]", text)
            self.assertNotIn("1029", text)
            self.assertIn("field count unknown", text)

    def test_gather_line_zero_count_is_unknown_with_a_box(self):
        # Zero with a box is the partial-probe edge (the rich
        # level's probe failed, so its shrubs never entered the
        # count): the box is named, the count is not claimed.
        text, _short = _gather(self.BOX, 0)
        self.assertIn("[134, 42, 50, 144, 52, 50]", text)
        self.assertIn("field count unknown", text)

    def test_gather_line_no_box_renders_nothing(self):
        for box in (None, [], [1, 2, 3], "134, 42, 50",
                    [134, 42, 50, 144, 52, True]):
            self.assertEqual(_gather(box, 1029), ("", ""))

    def test_assemble_names_box_without_stacks_key(self):
        # The residual hole: an old collect without the
        # brewable_stacks key silences the Stocks head's box
        # clause entirely, while the planner still gathers
        # from the derived box. The Gather section names it.
        snap = assemble(_state(), store=self.store,
                        detector=_Detector(),
                        gather_box=self.BOX,
                        gather_brewable_unmarked=1029)
        self.assertIn("gather", snap["sections"])
        self.assertIn("[134, 42, 50, 144, 52, 50]",
                      snap["sections"]["gather"])
        self.assertIn("[134, 42, 50, 144, 52, 50]", snap["text"])
        self.assertNotIn("gather box", snap["sections"]["stocks"])

    def test_assemble_names_box_when_count_unknown(self):
        # Partial probe: count None, box derived. The Stocks
        # head omits the clause; the Gather section still
        # names the box.
        snap = assemble(_state(), store=self.store,
                        detector=_Detector(),
                        gather_box=self.BOX,
                        gather_brewable_unmarked=None)
        self.assertIn("[134, 42, 50, 144, 52, 50]",
                      snap["sections"]["gather"])
        self.assertIn("field count unknown",
                      snap["sections"]["gather"])

    def test_assemble_no_box_no_gather_section(self):
        snap = assemble(_state(), store=self.store,
                        detector=_Detector(),
                        gather_box=None,
                        gather_brewable_unmarked=1029)
        self.assertNotIn("gather", snap["sections"])
        self.assertNotIn("Gather:", snap["text"])

    def test_assemble_gather_survives_diffing(self):
        # The box is named on the second tick too: the section
        # is unchanged, so it renders as its one-liner — and
        # the one-liner carries the box (the short form).
        kwargs = dict(detector=_Detector(), gather_box=self.BOX,
                      gather_brewable_unmarked=1029)
        first = assemble(_state(), store=self.store, **kwargs)
        self.assertIn("[134, 42, 50, 144, 52, 50]",
                      first["sections"]["gather"])
        second = assemble(_state(), store=self.store, **kwargs)
        self.assertIn("gather: unchanged (gather plants at "
                      "[134, 42, 50, 144, 52, 50]",
                      second["text"])


class TestBuildingMap(unittest.TestCase):
    """Decider information (2026-12-02): the Buildings section
    is the building MAP — every building with its verified id,
    type, and location. The old rendering listed workshops with
    ids but every other type as a bare count, so a farm plot's
    id never appeared and the model guessed bldg_1-bldg_4 for
    set_farm_crop. Fixture values are the live S1 fort's:
    Stockpile bldg_1, Carpenters bldg_6, Kitchen bldg_9, FarmPlot bldg_10."""

    S1_BUILDINGS = {
        "summary": [{"type": "Workshop", "count": 2},
                    {"type": "Stockpile", "count": 1},
                    {"type": "FarmPlot", "count": 1}],
        "list": [
            {"id": 1, "type": "Stockpile",
             "center": [90, 90, 175]},
            {"id": 6, "type": "Workshop", "subtype": "Carpenters",
             "construction_stage": 3, "center": [95, 100, 175]},
            {"id": 9, "type": "Workshop", "subtype": "Kitchen",
             "construction_stage": 3, "center": [96, 101, 175]},
            {"id": 10, "type": "FarmPlot",
             "construction_stage": 3,
             "x1": 82, "y1": 82, "x2": 84, "y2": 84, "z": 49,
             "crop": "MUSHROOM_HELMET_PLUMP"},
        ],
    }

    def test_s1_buildings_map(self):
        text, short = _buildings(
            _state(buildings=self.S1_BUILDINGS))
        self.assertIn("Carpenters bldg_6 (built) at (95,100,175)", text)
        self.assertIn("Kitchen bldg_9 (built) at (96,101,175)", text)
        self.assertIn("Stockpile bldg_1 at (90,90,175)", text)
        self.assertIn(
            "FarmPlot bldg_10 (built) at (82,82,49)-(84,84,49), "
            "crop: MUSHROOM_HELMET_PLUMP", text)
        # The Still is named as absent (no Still in the list).
        self.assertIn("Still: none", text)
        # The short form (the diffed one-liner) carries the
        # workshop ids AND the farm plot id + crop — the model
        # needs both on unchanged ticks, not just on the first.
        self.assertIn("Carpenters bldg_6 (built)", short)
        self.assertIn("FarmPlot bldg_10 (MUSHROOM_HELMET_PLUMP)", short)

    def test_fallow_plot_says_fallow(self):
        buildings = {
            "summary": [{"type": "FarmPlot", "count": 1}],
            "list": [{"id": 10, "type": "FarmPlot",
                      "construction_stage": 3,
                      "x1": 82, "y1": 82, "x2": 84, "y2": 84,
                      "z": 49, "crop_index": -1}],
        }
        text, short = _buildings(_state(buildings=buildings))
        self.assertIn("FarmPlot bldg_10 (built)", text)
        self.assertIn("crop: fallow", text)
        self.assertIn("FarmPlot bldg_10 (fallow)", short)

    def test_kitchen_none_when_absent(self):
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 7, "type": "Workshop",
                      "subtype": "Carpenters",
                      "construction_stage": 3}]})
        text, short = _buildings(st)
        self.assertIn("Kitchen: none", text)
        self.assertIn("Kitchen: none", short)

    def test_other_types_capped_with_more_line(self):
        others = [{"id": 100 + i, "type": "Door",
                   "center": [90 + i, 90, 175]}
                  for i in range(12)]
        st = _state(buildings={
            "summary": [{"type": "Door", "count": 12}],
            "list": others})
        text, _short = _buildings(st)
        self.assertIn("Door bldg_100 at (90,90,175)", text)
        self.assertIn("Door bldg_109 at (99,90,175)", text)
        self.assertNotIn("Door bldg_110", text)
        self.assertIn("... and 2 more", text)

    def test_locked_door_renders_locked_marker(self):
        others = [{"id": 41, "type": "Door",
                   "center": [90, 90, 175], "forbidden": True},
                  {"id": 42, "type": "Door",
                   "center": [91, 90, 175], "forbidden": False}]
        st = _state(buildings={
            "summary": [{"type": "Door", "count": 2}],
            "list": others})
        text, _short = _buildings(st)
        self.assertIn("Door bldg_41 (locked) at (90,90,175)", text)
        self.assertNotIn("Door bldg_42 (locked)", text)

    def test_unreadable_position_is_never_guessed(self):
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 7, "type": "Workshop",
                      "subtype": "Carpenters",
                      "construction_stage": 3}]})
        text, _short = _buildings(st)
        self.assertIn("Carpenters bldg_7 (built) at (?)", text)


class TestDigSection(unittest.TestCase):
    """Decider information (2026-12-02): the Dig section names
    the derived dig site — stage, stair, room, deep stage — so
    the model judges whether to dig from what the harness will
    actually dig, not from a guess. Decision 416's reason
    ("Clear a 3x3 area to prepare for a farm plot") described
    work the harness never did: the rewrite dug one down-stair
    at (92,94,54)."""

    def test_no_site_says_do_not_dig(self):
        from dfagent_harness.assembler import _dig
        text, short = _dig(None)
        self.assertIn("no derived dig site", text)
        self.assertIn("Do not propose a dig", text)
        self.assertEqual(short, "no site")

    def test_stairs_stage(self):
        from dfagent_harness.assembler import _dig
        text, short = _dig({
            "stairs": [92, 94, 54],
            "room": [89, 91, 53, 95, 97, 53],
            "surface_z": 54, "stage": "stairs",
            "reason": "down-stair at (x92, y94, z54) on the "
                      "Surface near the fort centre, room 7x7 "
                      "one level below"})
        self.assertIn("down-stair at (92,94,54)", text)
        self.assertIn("propose designate_dig with no box or mode",
                      text)
        self.assertEqual(short, "down-stair")

    def test_room_stage(self):
        from dfagent_harness.assembler import _dig
        text, short = _dig({
            "stairs": [92, 94, 54],
            "room": [89, 91, 53, 95, 97, 53],
            "surface_z": 54, "stage": "room"})
        self.assertIn("dig the room (89..95, 91..97, z53)", text)
        self.assertEqual(short, "room")

    def test_upstairs_stage(self):
        from dfagent_harness.assembler import _dig
        text, short = _dig({
            "stairs": [92, 94, 54],
            "room": [89, 91, 53, 95, 97, 53],
            "surface_z": 54, "stage": "upstairs"})
        self.assertIn("up-stair at (92,94,53)", text)
        self.assertEqual(short, "up-stair")

    def test_deep_stage(self):
        from dfagent_harness.assembler import _dig
        text, short = _dig({
            "stairs": [92, 94, 54],
            "room": [89, 91, 53, 95, 97, 53],
            "surface_z": 54, "stage": "room", "deep": True,
            "deep_stage": "deep_stairs", "deep_xy": [93, 95],
            "deep_room": [89, 91, 52, 95, 97, 52]})
        self.assertIn("deep", text)
        self.assertIn("down-stair at (93,95)", text)
        self.assertEqual(short, "deep down-stair")

    def test_malformed_site_degrades_to_reason(self):
        from dfagent_harness.assembler import _dig
        text, _short = _dig({"reason": "down-stair somewhere",
                             "stairs": "not a triple"})
        self.assertIn("down-stair somewhere", text)


class TestQueuedAtWorkshops(unittest.TestCase):
    """Decider-queued-backoff (2026-12-02): the Jobs section
    names the queued workshop jobs per building, so the model
    can do the arithmetic — S1 queued brew x20/x10/x18 and
    cook x3/x3/x3 in quick succession because the By-type line
    lumps every CustomReaction together and names no building.
    Fixture values are the live ones: a brew is job_type 211 +
    BREW_DRINK_FROM_PLANT, a cook is job_type 115, and a
    workshop job's pos is its building's centre (act_job.lua
    sets it so)."""

    BUILDINGS = {
        "summary": [{"type": "Workshop", "count": 3}],
        "list": [
            {"id": 10, "type": "Workshop", "subtype": "Still",
             "construction_stage": 3, "center": [90, 90, 50]},
            {"id": 9, "type": "Workshop", "subtype": "Kitchen",
             "construction_stage": 3, "center": [92, 90, 50]},
            {"id": 7, "type": "Workshop", "subtype": "Carpenters",
             "construction_stage": 3, "center": [88, 92, 50]},
        ],
    }

    @staticmethod
    def _job(i, job_type, reaction, pos):
        return {"id": i, "type": "CustomReaction",
                "job_type": job_type, "reaction": reaction,
                "pos": list(pos)}

    def _jobs_state(self, jobs):
        return _state(buildings=self.BUILDINGS,
                      jobs={"list": jobs, "manager_orders": []})

    def test_brew_cook_barrel_counts_per_building(self):
        from dfagent_harness.assembler import _queued_at_workshops
        jobs = ([self._job(i, 211, "BREW_DRINK_FROM_PLANT",
                           (90, 90, 50)) for i in range(1, 16)]
                + [self._job(i, 115, None, (92, 90, 50))
                   for i in range(16, 25)]
                + [self._job(25, 211, "MAKE WOODEN BARREL",
                             (88, 92, 50))])
        line, short = _queued_at_workshops(
            self._jobs_state(jobs))
        self.assertEqual(
            line,
            "  Queued at workshops: Still bldg_10: brew x15; "
            "Kitchen bldg_9: cook x9; Carpenters bldg_7: make_barrel x1.")
        self.assertEqual(
            short,
            "Still bldg_10: brew x15; Kitchen bldg_9: cook x9; "
            "Carpenters bldg_7: make_barrel x1")

    def test_non_workshop_jobs_not_attributed(self):
        from dfagent_harness.assembler import (
            _jobs, _queued_at_workshops)
        jobs = ([self._job(1, 211, "BREW_DRINK_FROM_PLANT",
                           (90, 90, 50))]
                # A brew whose pos matches no building centre.
                + [self._job(2, 211, "BREW_DRINK_FROM_PLANT",
                             (10, 10, 50))]
                # A CustomReaction no JOB_SPECS job names.
                + [self._job(3, 211, "MAKE UNKNOWN THING",
                             (90, 90, 50))]
                # Not a workshop job at all.
                + [{"id": 4, "type": "GatherPlants",
                    "job_type": 42, "reaction": None,
                    "pos": [10, 10, 50]}])
        line, _short = _queued_at_workshops(
            self._jobs_state(jobs))
        self.assertEqual(line,
                         "  Queued at workshops: "
                         "Still bldg_10: brew x1.")
        # The By-type line still counts everything.
        text, _s = _jobs(self._jobs_state(jobs))
        self.assertIn("CustomReaction 3", text)
        self.assertIn("GatherPlants 1", text)

    def test_malformed_jobs_never_raise(self):
        from dfagent_harness.assembler import _queued_at_workshops
        jobs = [
            {"id": 1, "type": "CustomReaction", "job_type": 211,
             "reaction": "BREW_DRINK_FROM_PLANT"},
            {"id": 2, "type": "CustomReaction", "job_type": 211,
             "reaction": "BREW_DRINK_FROM_PLANT",
             "pos": [90, 90]},
            {"id": 3, "type": "CustomReaction", "job_type": True,
             "reaction": "BREW_DRINK_FROM_PLANT",
             "pos": [90, 90, 50]},
            {"id": 4, "type": "CustomReaction", "job_type": 211,
             "reaction": 7, "pos": [90, 90, 50]},
            "not a job",
            {"id": 5, "type": "CustomReaction", "job_type": 211,
             "reaction": "BREW_DRINK_FROM_PLANT",
             "pos": [90, 90, 50]},
        ]
        line, short = _queued_at_workshops(
            self._jobs_state(jobs))
        self.assertEqual(line,
                         "  Queued at workshops: "
                         "Still bldg_10: brew x1.")
        self.assertEqual(short, "Still bldg_10: brew x1")
        # No buildings at all: no join, no crash.
        line, short = _queued_at_workshops(
            _state(jobs={"list": jobs, "manager_orders": []}))
        self.assertEqual((line, short), ("", ""))

    def test_buildings_capped_with_more_line(self):
        from dfagent_harness.assembler import _queued_at_workshops
        subtypes = ["Still", "Kitchen", "Carpenters", "Masons",
                    "Craftsdwarfs", "Bowyers", "Metalsmiths"]
        buildings = {
            "summary": [{"type": "Workshop", "count": 7}],
            "list": [{"id": 10 + i, "type": "Workshop",
                      "subtype": sub,
                      "construction_stage": 3,
                      "center": [90 + i, 90, 50]}
                     for i, sub in enumerate(subtypes)],
        }
        jobs = [self._job(100 + i, 211, "BREW_DRINK_FROM_PLANT",
                          (90 + i, 90, 50))
                for i in range(7)]
        line, _short = _queued_at_workshops(
            _state(buildings=buildings,
                   jobs={"list": jobs, "manager_orders": []}))
        self.assertIn("1 more workshops with queued jobs", line)
        # All seven queues are equal, so the alphabetical tail
        # (Still #10) is the one the cap drops.
        self.assertNotIn("Still bldg_10", line)

    def test_jobs_section_carries_queued_line_and_short(self):
        from dfagent_harness.assembler import _jobs
        jobs = ([self._job(i, 211, "BREW_DRINK_FROM_PLANT",
                           (90, 90, 50)) for i in range(1, 16)]
                + [self._job(i, 115, None, (92, 90, 50))
                   for i in range(16, 25)])
        text, short = _jobs(self._jobs_state(jobs))
        self.assertIn(
            "  Queued at workshops: Still bldg_10: brew x15; "
            "Kitchen bldg_9: cook x9.", text)
        # The short form (the diffed one-liner) carries the
        # counts — an unchanged tick must not hide them.
        self.assertIn("Still bldg_10: brew x15", short)
        self.assertIn("Kitchen bldg_9: cook x9", short)


class TestJobAccountingSection(unittest.TestCase):
    """M7: the Jobs section renders the per-type accounting line
    once a queue empties, with reconciling numbers."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _tally(self, key, queued, completed, cancelled, vanished):
        for _ in range(queued):
            self.store.record_job_queued(key)
        for _ in range(completed):
            self.store.record_job_outcome(key, "completed")
        for _ in range(cancelled):
            self.store.record_job_outcome(key, "cancelled")
        for _ in range(vanished):
            self.store.record_job_outcome(key, "vanished")

    def test_line_renders_when_queue_emptied(self):
        from dfagent_harness.assembler import _jobs
        # Live grounding (S1, 2026-12-02 23:50–23:54 UTC): 31
        # brews + 1 barrel vanished, drink 32 → 52, no cancel
        # text. Here 5 of the 31 are corroborated completions.
        self._tally("BrewDrink", 31, 5, 0, 26)
        self._tally("MakeBarrel", 1, 0, 0, 1)
        state = _state(jobs={"list": [], "manager_orders": []})
        text, _short = _jobs(state, store=self.store)
        self.assertIn(
            "  Job accounting (since the queue last emptied): "
            "BrewDrink: 31 queued, 5 completed, "
            "0 cancelled with text, 26 left the queue with no "
            "cancel announcement — do not assume queued work "
            "completes; re-queue or verify.",
            text)
        self.assertIn(
            "MakeBarrel: 1 queued, 0 completed, "
            "0 cancelled with text, 1 left the queue with no "
            "cancel announcement",
            text)

    def test_no_line_while_queue_live(self):
        from dfagent_harness.assembler import _jobs
        self._tally("BrewDrink", 3, 0, 0, 1)
        jobs = [{"id": 1, "type": "BrewDrink", "pos": [90, 90, 50]},
                {"id": 2, "type": "BrewDrink", "pos": [90, 90, 50]}]
        text, _short = _jobs(_state(
            jobs={"list": jobs, "manager_orders": []}),
            store=self.store)
        self.assertNotIn("Job accounting", text)

    def test_line_fires_once_then_peek_keeps_it(self):
        from dfagent_harness.assembler import _jobs
        self._tally("BrewDrink", 2, 2, 0, 0)
        state = _state(jobs={"list": [], "manager_orders": []})
        text, _short = _jobs(state, store=self.store)
        self.assertIn("BrewDrink: 2 queued, 2 completed", text)
        # Consumed: the next render has no line (and no guidance
        # tail — nothing vanished).
        text, _short = _jobs(state, store=self.store)
        self.assertNotIn("Job accounting", text)
        self._tally("BrewDrink", 1, 0, 0, 1)
        # A peek (the HTTP snapshot route) renders without
        # consuming, so the live decider still sees it.
        text, _short = _jobs(state, store=self.store,
                             accounting_consume=False)
        self.assertIn("BrewDrink: 1 queued, 0 completed", text)
        text, _short = _jobs(state, store=self.store,
                             accounting_consume=False)
        self.assertIn("BrewDrink: 1 queued, 0 completed", text)

    def test_no_store_or_broken_store_means_no_line(self):
        from dfagent_harness.assembler import _jobs
        state = _state(jobs={"list": [], "manager_orders": []})
        text, _short = _jobs(state)
        self.assertNotIn("Job accounting", text)

        class BrokenStore:
            def take_job_accounting(self, *args, **kwargs):
                raise RuntimeError("boom")

        text, _short = _jobs(state, store=BrokenStore())
        self.assertNotIn("Job accounting", text)

    def test_assemble_carries_the_line(self):
        # The daemon's tick snapshot (consume=True) renders the
        # line; a second assemble has consumed it.
        self._tally("BrewDrink", 4, 4, 0, 0)
        state = _state(jobs={"list": [], "manager_orders": []})
        snap = assemble(state, store=self.store)
        self.assertIn("BrewDrink: 4 queued, 4 completed",
                      snap["text"])
        snap = assemble(state, store=self.store)
        self.assertNotIn("Job accounting", snap["text"])


class TestBlockedSection(unittest.TestCase):
    """Decider-queued-backoff (2026-12-02): the Blocked section
    lists the goals in backoff — S1 decision 544 (queue_job
    cook) came back "backoff" because the same goal failed
    179s earlier, and the model could not see it. Fixture
    values are the live ones: Kitchen #9, Still #10."""

    BUILDINGS = TestQueuedAtWorkshops.BUILDINGS

    def _blocked_state(self):
        return _state(buildings=self.BUILDINGS)

    def test_none_is_unavailable(self):
        from dfagent_harness.assembler import _blocked
        text, short = _blocked(None, self._blocked_state())
        self.assertIn("unavailable", text)
        self.assertEqual(short, "unavailable")

    def test_empty_is_nothing(self):
        from dfagent_harness.assembler import _blocked
        text, short = _blocked([], self._blocked_state())
        self.assertEqual(text, "Blocked: nothing in backoff.")
        self.assertEqual(short, "0 blocked")

    def test_queue_job_entry_names_workshop_and_retry(self):
        from dfagent_harness.assembler import _blocked
        text, short = _blocked(
            [{"goal_key": "queue_job:ab12cd34",
              "action": "queue_job",
              "kwargs": {"building_id": 9, "job": "cook",
                         "count": 3},
              "retry_in_s": 42}],
            self._blocked_state())
        self.assertEqual(
            text,
            "Blocked: queue_job cook x3 at Kitchen bldg_9 "
            "— retry in 42s.")
        self.assertEqual(short, "1 blocked")

    def test_unknown_building_id_renders_bare(self):
        from dfagent_harness.assembler import _blocked
        text, _short = _blocked(
            [{"goal_key": "queue_job:ab12cd34",
              "action": "queue_job",
              "kwargs": {"building_id": 99, "job": "brew",
                         "count": 20},
              "retry_in_s": 118}],
            self._blocked_state())
        self.assertIn("queue_job brew x20 at building bldg_99", text)

    def test_generic_action_compacts_kwargs(self):
        from dfagent_harness.assembler import _blocked
        text, _short = _blocked(
            [{"goal_key": "dig:x", "action": "designate_dig",
              "kwargs": {}, "retry_in_s": 5},
             {"goal_key": "chop:x", "action": "designate_chop",
              "kwargs": {"box": [1, 2, 3, 4, 5, 6]},
              "retry_in_s": 9}],
            self._blocked_state())
        self.assertIn("designate_dig — retry in 5s", text)
        self.assertIn("designate_chop (box=[1, 2, 3, 4, 5, 6])",
                      text)

    def test_malformed_entries_skipped(self):
        from dfagent_harness.assembler import _blocked
        text, _short = _blocked(
            ["not a dict",
             {"goal_key": "x"},
             {"goal_key": "queue_job:ab12cd34",
              "action": "queue_job",
              "kwargs": {"building_id": 9, "job": "cook",
                         "count": 3},
              "retry_in_s": 42}],
            self._blocked_state())
        self.assertEqual(
            text,
            "Blocked: queue_job cook x3 at Kitchen bldg_9 "
            "— retry in 42s.")
        # All-malformed rows still say how many are blocked.
        text, short = _blocked([{"goal_key": "x"}],
                               self._blocked_state())
        self.assertEqual(text, "Blocked: 1 in backoff.")
        self.assertEqual(short, "1 blocked")

    def test_entries_capped_with_more_line(self):
        from dfagent_harness.assembler import _blocked
        entries = [{"goal_key": f"g{i}", "action": f"act{i}",
                    "kwargs": {}, "retry_in_s": 10 + i}
                   for i in range(6)]
        text, short = _blocked(entries, self._blocked_state())
        self.assertIn("act0", text)
        self.assertIn("act4", text)
        self.assertNotIn("act5", text)
        self.assertIn("1 more", text)
        self.assertEqual(short, "6 blocked")

    def test_blocked_reason_promotes_verified_alternative(self):
        # Finding #3: the Blocked reason has the same 300-char
        # cut as History, so the same failure text hid the
        # alternative here too. The coords lead after promotion.
        from dfagent_harness.assembler import _blocked
        text, _short = _blocked(
            [{"goal_key": "build_workshop:x",
              "action": "build_workshop",
              "kwargs": {"kind": "Masonry", "x": 99, "y": 105,
                         "z": 65},
              "reason": _decision_771_result(),
              "retry_in_s": 42}],
            self._blocked_state())
        self.assertIn("Verified alternative site: (99,105,65)",
                      text)
        self.assertIn("site not free: tile 99,105", text)

    def test_assemble_includes_blocked_section(self):
        blocked = [{"goal_key": "queue_job:ab12cd34",
                    "action": "queue_job",
                    "kwargs": {"building_id": 9, "job": "cook",
                               "count": 3},
                    "retry_in_s": 42}]
        snap = assemble(self._blocked_state(), blocked=blocked)
        self.assertIn("queue_job cook x3 at Kitchen bldg_9",
                      snap["sections"]["blocked"])
        snap = assemble(self._blocked_state())
        self.assertIn("unavailable",
                      snap["sections"]["blocked"])

    def test_entry_with_reason_renders_what_why_when(self):
        # M5+M6: a blocked brew carries its causal reason — the
        # verdict reason with the limiting factor — after the
        # retry time. The design's example shape.
        from dfagent_harness.assembler import _blocked
        reason = (
            "expected 10 new brew job(s) on building #5 "
            "(job_type 211, reaction BREW_DRINK_FROM_PLANT), but "
            "matching jobs went 0 -> 8 (delta 8); 2 short — only "
            "8 empty barrels in stock")
        text, short = _blocked(
            [{"goal_key": "queue_job:ab12cd34",
              "action": "queue_job",
              "kwargs": {"building_id": 10, "job": "brew",
                         "count": 10},
              "retry_in_s": 107,
              "reason": reason}],
            self._blocked_state())
        self.assertEqual(
            text,
            "Blocked: queue_job brew x10 at Still bldg_10 "
            "— retry in 107s "
            f"({reason}).")
        self.assertEqual(short, "1 blocked")

    def test_entry_reason_on_generic_action(self):
        from dfagent_harness.assembler import _blocked
        text, _short = _blocked(
            [{"goal_key": "dig:x", "action": "designate_dig",
              "kwargs": {"box": [1, 2, 3, 4, 5, 6]},
              "retry_in_s": 9,
              "reason": "65 shrub(s) already marked"}],
            self._blocked_state())
        self.assertIn(
            "designate_dig (box=[1, 2, 3, 4, 5, 6]) — retry in 9s "
            "(65 shrub(s) already marked)", text)

    def test_entry_without_reason_renders_as_before(self):
        # No reason key, a blank reason, or a non-string reason:
        # exactly the old text, no empty parens.
        from dfagent_harness.assembler import _blocked_entry_text
        by_id = {9: "Kitchen bldg_9"}
        base = {"action": "queue_job",
                "kwargs": {"building_id": 9, "job": "cook",
                           "count": 3},
                "retry_in_s": 42}
        self.assertEqual(
            _blocked_entry_text(dict(base), by_id),
            "queue_job cook x3 at Kitchen bldg_9 — retry in 42s")
        for bad in ("   ", "", 7, None):
            entry = dict(base, reason=bad)
            self.assertEqual(
                _blocked_entry_text(entry, by_id),
                "queue_job cook x3 at Kitchen bldg_9 — retry in 42s")

    def test_long_reason_truncates_with_ellipsis(self):
        from dfagent_harness.assembler import (
            _blocked_entry_text, MAX_BLOCKED_REASON_CHARS)
        by_id = {9: "Kitchen bldg_9"}
        reason = "x" * (MAX_BLOCKED_REASON_CHARS + 50)
        text = _blocked_entry_text(
            {"action": "queue_job",
             "kwargs": {"building_id": 9, "job": "cook", "count": 3},
             "retry_in_s": 42, "reason": reason}, by_id)
        self.assertTrue(text.endswith("...)"))
        self.assertIn("x" * (MAX_BLOCKED_REASON_CHARS - 3), text)
        self.assertNotIn("x" * (MAX_BLOCKED_REASON_CHARS + 1), text)
        # A verdict reason with its limiting-factor clause (~200
        # chars) survives whole.
        verdict = (
            "expected 10 new brew job(s) on building #5 "
            "(job_type 211, reaction BREW_DRINK_FROM_PLANT), but "
            "matching jobs went 0 -> 8 (delta 8); 2 short — only "
            "8 empty barrels in stock")
        self.assertLess(len(verdict), MAX_BLOCKED_REASON_CHARS)
        text = _blocked_entry_text(
            {"action": "queue_job",
             "kwargs": {"building_id": 9, "job": "brew",
                        "count": 10},
             "retry_in_s": 107, "reason": verdict}, by_id)
        self.assertIn(verdict, text)
        self.assertNotIn("...", text)


class TestStuckSection(unittest.TestCase):
    """Stuck-job visibility (2026-12-02): the Stuck jobs
    section groups the diagnoser's stuck jobs by type with
    count, oldest age, cause, and the idle labor that could
    work them. Fixture values are the live S1 ones: GatherPlants
    jobs 3300-3305 sat unassigned 9914 ticks (first seen tick
    138205, flagged tick 148119) while Fikod Bâsenlorbam, Domas
    Sarveshvucar, and Rigòth Etesdeduk stood idle with
    HERBALIST — and the model re-designated the same gather box
    four times (decisions 596/599/604/606) because the snapshot
    showed none of it."""

    HERBALISTS = ("Fikod Bâsenlorbam", "Domas Sarveshvucar",
                  "Rigòth Etesdeduk")

    def _herbalist(self, name, i):
        return _citizen(i, name=name, profession="Herbalist",
                        idle=True, job=None, labors=["HERBALIST"])

    def _stuck_state(self):
        st = _state(n_citizens=3)
        st["units"]["citizens"] = [
            self._herbalist(name, i)
            for i, name in enumerate(self.HERBALISTS)]
        return st

    def _gather_diagnosis(self, job_id, pending=9914):
        # The verdict shape diagnose_job returns for a
        # not_taken GatherPlants job (see suspended_job.py):
        # job id, type, cause, detail, pending ticks.
        return {
            "job_id": job_id, "job_type": "GatherPlants",
            "reaction": None, "cause": "not_taken",
            "detail": (
                f"Job {job_id} (GatherPlants) has sat unassigned "
                f"for {pending} ticks, but "
                f"{', '.join(self.HERBALISTS)} have the HERBALIST "
                "labor and is idle — the job is most likely "
                "unreachable (no path), or the dwarf cannot "
                "reach it."),
            "suggestion": "Check the site is reachable.",
            "pending_ticks": pending, "checks": []}

    def test_none_is_unavailable(self):
        from dfagent_harness.assembler import _stuck_jobs
        text, short = _stuck_jobs(None, self._stuck_state())
        self.assertIn("unavailable", text)
        self.assertEqual(short, "unavailable")

    def test_empty_is_nothing(self):
        from dfagent_harness.assembler import _stuck_jobs
        text, short = _stuck_jobs([], self._stuck_state())
        self.assertEqual(
            text,
            "Stuck jobs: none — no job has sat unassigned past "
            "the stuck threshold.")
        self.assertEqual(short, "0 stuck")

    def test_gather_not_taken_names_idle_herbalists(self):
        from dfagent_harness.assembler import _stuck_jobs
        stuck = [self._gather_diagnosis(job_id)
                 for job_id in range(3300, 3306)]
        text, short = _stuck_jobs(stuck, self._stuck_state())
        self.assertIn("Stuck jobs: 6 stuck across 1 type(s) "
                      "(oldest 9914 ticks).", text)
        self.assertIn(
            "GatherPlants: 6 stuck, oldest 9914 ticks "
            "(not_taken) — Fikod Bâsenlorbam, Domas Sarveshvucar, "
            "Rigòth Etesdeduk idle with HERBALIST.", text)
        self.assertIn("These jobs are not running", text)
        self.assertEqual(short, "6 stuck")

    def test_no_worker_names_missing_labor(self):
        from dfagent_harness.assembler import _stuck_jobs
        stuck = [{"job_id": 41, "job_type": "FellTree",
                  "reaction": None, "cause": "no_worker",
                  "detail": "Job 41 (FellTree) needs a dwarf with "
                            "the CUTWOOD labor, but no citizen has "
                            "it enabled.",
                  "suggestion": "Enable CUTWOOD.",
                  "pending_ticks": 3303, "checks": []}]
        text, _short = _stuck_jobs(stuck, self._stuck_state())
        self.assertIn(
            "FellTree: 1 stuck, oldest 3303 ticks (no_worker) — "
            "no citizen has the CUTWOOD labor enabled.", text)

    def test_laborless_type_renders_without_idle_clause(self):
        from dfagent_harness.assembler import _stuck_jobs
        stuck = [{"job_id": 5953, "job_type": "ConstructBuilding",
                  "reaction": None, "cause": "suspended",
                  "detail": "Construction job 5953 is suspended.",
                  "suggestion": "Resume it.",
                  "pending_ticks": 3065, "checks": []}]
        text, _short = _stuck_jobs(stuck, self._stuck_state())
        self.assertIn(
            "ConstructBuilding: 1 stuck, oldest 3065 ticks "
            "(suspended).", text)

    def test_malformed_entries_skipped(self):
        from dfagent_harness.assembler import _stuck_jobs
        text, short = _stuck_jobs(
            ["not a dict",
             {"job_type": "GatherPlants"},
             {"job_id": 3300, "job_type": "GatherPlants",
              "cause": "not_taken", "pending_ticks": "9914"},
             self._gather_diagnosis(3300)],
            self._stuck_state())
        # Three dict rows (one bare, one with a string age, one
        # full): the string age degrades to 0, the full row
        # carries 9914, the bare row counts with no age.
        self.assertIn("3 stuck", text)
        self.assertIn("oldest 9914 ticks", text)
        self.assertEqual(short, "3 stuck")
        # All-malformed rows still say how many are stuck.
        text, short = _stuck_jobs([{"job_type": "GatherPlants"}],
                                  self._stuck_state())
        self.assertIn("Stuck jobs: 1 stuck", text)
        self.assertEqual(short, "1 stuck")

    def test_types_capped_with_more_line(self):
        from dfagent_harness.assembler import _stuck_jobs
        stuck = [{"job_id": 100 + i, "job_type": f"Job{i}",
                  "reaction": None, "cause": "unknown",
                  "detail": "?", "suggestion": "?",
                  "pending_ticks": 3000 + i, "checks": []}
                 for i in range(6)]
        text, short = _stuck_jobs(stuck, self._stuck_state())
        self.assertIn("Job0: 1 stuck", text)
        self.assertIn("Job4: 1 stuck", text)
        self.assertNotIn("Job5: 1 stuck", text)
        self.assertIn("1 more stuck type(s) (1 jobs)", text)
        self.assertEqual(short, "6 stuck")

    def test_assemble_includes_stuck_section(self):
        stuck = [self._gather_diagnosis(job_id)
                 for job_id in range(3300, 3306)]
        snap = assemble(self._stuck_state(), stuck=stuck)
        self.assertIn("GatherPlants: 6 stuck, oldest 9914 ticks",
                      snap["sections"]["stuck"])
        self.assertIn("Fikod Bâsenlorbam", snap["sections"]["stuck"])
        snap = assemble(self._stuck_state())
        self.assertIn("unavailable", snap["sections"]["stuck"])

    def test_live_gather_flood_through_real_diagnoser(self):
        # End to end, no hand-built diagnoses: the real
        # SuspendedJobDiagnoser observes the live-grounded
        # state (jobs 3300-3305, first seen tick 138205, three
        # idle herbalists) and, at tick 148119, diagnoses
        # unknown at 9914 ticks pending — the live journal rows
        # 1299-1304 carried not_taken for the same shape, but
        # that was the old guess: no probe ran, so no no-path
        # verdict can be given (stuck-brew-jobs). The renderer
        # then shows the model what it could not see.
        from dfagent_harness.suspended_job import (
            SuspendedJobDiagnoser)
        from dfagent_harness.assembler import _stuck_jobs
        diagnoser = SuspendedJobDiagnoser()
        state = self._stuck_state()
        state["jobs"] = {
            "list": [{"type": "GatherPlants", "id": job_id,
                      "pos": [70, 70, 55]}
                     for job_id in range(3300, 3306)],
            "manager_orders": []}
        state["status"] = dict(state["status"], year_tick=138205)
        self.assertEqual(diagnoser.observe(state), [])
        state["status"] = dict(state["status"], year_tick=148119)
        new = diagnoser.observe(state)
        self.assertEqual(len(new), 6)
        self.assertTrue(all(d["cause"] == "unknown"
                            for d in new))
        self.assertTrue(all(d["pending_ticks"] == 9914
                            for d in new))
        text, short = _stuck_jobs(diagnoser.stuck_now(), state)
        self.assertIn("Stuck jobs: 6 stuck across 1 type(s) "
                      "(oldest 9914 ticks).", text)
        self.assertIn(
            "GatherPlants: 6 stuck, oldest 9914 ticks "
            "(unknown) — Fikod Bâsenlorbam, Domas Sarveshvucar, "
            "Rigòth Etesdeduk idle with HERBALIST.", text)
        self.assertEqual(short, "6 stuck")


class TestAssembleDigAndLive(unittest.TestCase):
    """assemble() threads the dig site and the live flag: the
    snapshot carries a Dig section, and the live suggestion
    names catalog actions."""

    DIG_SITE = {"stairs": [92, 94, 54],
                "room": [89, 91, 53, 95, 97, 53],
                "surface_z": 54, "stage": "stairs",
                "reason": "down-stair at (x92, y94, z54)"}

    def test_dig_section_in_snapshot(self):
        snap = assemble(_state(), store=None,
                        dig_site=self.DIG_SITE)
        self.assertIn("down-stair at (92,94,54)",
                      snap["sections"]["dig"])
        snap = assemble(_state(), store=None)
        self.assertIn("no derived dig site",
                      snap["sections"]["dig"])

    def test_live_snapshot_suggestion_names_catalog_action(self):
        st = _state(buildings={
            "summary": [{"type": "Workshop", "count": 1}],
            "list": [{"id": 9, "type": "Workshop",
                      "subtype": "Still",
                      "construction_stage": 3},
                     {"id": 50, "type": "Stockpile",
                      "stockpile_categories": ["food"]}]})
        st["stocks"] = dict(st["stocks"])
        st["stocks"]["drink_units"] = 9
        st["stocks"]["empty_barrels"] = 2
        st["stocks"]["by_material"] = list(
            st["stocks"]["by_material"])
        st["stocks"]["by_material"].append(
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 35})
        snap = assemble(st, store=None, live=True)
        suggestion = snap["suggestion"]
        self.assertIn("queue_job brew at Still bldg_9", suggestion)
        self.assertNotIn("task:", suggestion)
        self.assertNotIn("POST /v1/tasks", suggestion)
        self.assertNotIn("query", suggestion)
        # The driver variant (live=False) keeps the task text.
        snap = assemble(st, store=None, live=False)
        self.assertIn("run the brew task",
                      snap["suggestion"])


class TestLiveSnapshotForbiddenRoutes(WikiFixtureMixin,
                                      unittest.TestCase):
    """Audit finding #9: the live snapshot must carry no
    query-route pointer — the live loop rejects query actions,
    so a pointer is a mislead. Every pointer's fact must still
    reach the model inlined: the death cause (which IS the full
    diagnosis), the briefing prose (which IS the wiki page's
    teaching), the Placement section (which IS the site list).
    """

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()
        super().tearDown()

    def _state_with_death_and_arrival(self):
        state = _state()
        self.store.record_death(
            absolute_tick(125, 71900), 100,
            "died of thirst (thirst counter 21000, drinks at "
            "20,000; no drink available)")
        detector = _Detector(arrivals=[{
            "tick": 71900, "year": 125,
            "data": {"unit_id": 5490, "name": "Troll",
                     "race": "TROLL", "kind": "visitor",
                     "role": "visitor", "pos": [148, 65, 175],
                     "dist_nearest_citizen": 120},
            "at_baseline": False}])
        return state, detector

    def test_live_snapshot_has_no_route_pointer(self):
        state, detector = self._state_with_death_and_arrival()
        snap = assemble(state, store=self.store, detector=detector,
                        placement={}, live=True)
        text = snap["text"]
        self.assertNotIn("/v1/", text)
        self.assertNotIn("query", text)
        self.assertNotIn("Full diagnosis", text)
        self.assertNotIn("POST /v1/tasks", snap["suggestion"])
        self.assertNotIn("task:", snap["suggestion"])
        # The facts the pointers carried still reach the model.
        self.assertIn("died of thirst (thirst counter 21000",
                      text)
        self.assertIn("Briefing:", text)
        self.assertIn("Placement: no verified sites on hand yet.",
                      snap["sections"]["placement"])

    def test_driver_snapshot_keeps_the_pointers(self):
        # The M1 driver CAN query: its snapshot keeps every
        # pointer the live one strips.
        state, detector = self._state_with_death_and_arrival()
        snap = assemble(state, store=self.store, detector=detector,
                        placement={}, live=False)
        text = snap["text"]
        self.assertIn("/v1/memory/why/100", text)
        self.assertIn("/v1/wiki/", text)
        self.assertIn("/v1/sites?kind=", text)


class TestSampleDaily(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_samples_once_per_day(self):
        state = _state()
        self.assertTrue(sample_daily(state, self.store))
        # Same day again: no second sample.
        self.assertFalse(sample_daily(state, self.store))
        # Next day: samples again.
        state2 = _state()
        state2["status"] = dict(state2["status"])
        state2["status"]["year_tick"] = 72000 + TICKS_PER_DAY
        self.assertTrue(sample_daily(state2, self.store))
        pts = self.store.trend_samples("drink")
        self.assertEqual(len(pts), 2)
        # Unit history was recorded for each citizen each day.
        rows = self.store.unit_history(100)
        self.assertEqual(len(rows), 2)

    def test_sample_daily_needs_a_tick(self):
        state = _state()
        del state["status"]["year_tick"]
        self.assertFalse(sample_daily(state, self.store))

    def test_sample_daily_invalidates_trends_on_reload(self):
        # A reload moves the clock backwards (the fort was restored
        # from an older save). The old timeline's samples must be
        # dropped, or they corrupt every burn rate and freeze
        # sampling (the day number went backwards). Verified live
        # 2026-11-27: drink samples from the drink-0 timeline gave
        # a 0.3/day rate and "0.0 days left" while the real stock
        # was 39, and no new sample was ever taken.
        state = _state()
        state["status"] = dict(state["status"])
        state["status"]["year_tick"] = 200 * TICKS_PER_DAY
        self.assertTrue(sample_daily(state, self.store))
        self.assertEqual(len(self.store.trend_samples("drink")), 1)
        # Reload to an earlier tick: the old sample is dropped and
        # the new timeline starts fresh.
        state2 = _state()
        state2["status"] = dict(state2["status"])
        state2["status"]["year_tick"] = 85 * TICKS_PER_DAY
        self.assertTrue(sample_daily(state2, self.store))
        pts = self.store.trend_samples("drink")
        self.assertEqual(len(pts), 1)
        self.assertEqual(pts[0][0],
                         absolute_tick(125, 85 * TICKS_PER_DAY))

    def test_sample_daily_gate_uses_any_metric(self):
        # Table 4 row 1: when the stocks section fails, no drink
        # sample lands — but a food sample did. The gate must still
        # block, or unit history rewrites every tick and the diary
        # write fires every tick.
        state = _state()
        state["status"] = dict(state["status"])
        tick = state["status"]["year_tick"]
        self.store.sample_trend(
            absolute_tick(state["status"]["year"], tick), "food", 25)
        # The stocks section failed: no drink value this tick.
        state["stocks"] = dict(state["stocks"])
        del state["stocks"]["drink_units"]
        self.assertFalse(sample_daily(state, self.store))
        self.assertEqual(self.store.unit_history(100), [])

    def test_sample_daily_reload_clears_history_and_deaths(self):
        # Table 4 row 8: a reload drops the dead timeline's unit
        # history and deaths, not just the trends.
        state = _state()
        state["status"] = dict(state["status"])
        state["status"]["year_tick"] = 200 * TICKS_PER_DAY
        self.assertTrue(sample_daily(state, self.store))
        self.store.record_death(
            absolute_tick(125, 200 * TICKS_PER_DAY), 100,
            "died of thirst")
        self.assertEqual(len(self.store.unit_history(100)), 1)
        self.assertEqual(len(self.store.deaths()), 1)
        state2 = _state()
        state2["status"] = dict(state2["status"])
        state2["status"]["year_tick"] = 85 * TICKS_PER_DAY
        self.assertTrue(sample_daily(state2, self.store))
        self.assertEqual(len(self.store.unit_history(100)), 1)
        self.assertEqual(
            self.store.unit_history(100)[0]["tick"],
            absolute_tick(125, 85 * TICKS_PER_DAY))
        self.assertEqual(self.store.deaths(), [])


class TestSampleDailyCatchUp(unittest.TestCase):
    """LP-8: a planner tick spanning two day boundaries used to
    sample only the latest day, silently dropping the
    intermediate day's diary entry (entries landed ~1 in 3 game
    days). sample_daily_days catches every missed day up, so the
    daemon can write an entry for each ended day."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _at(self, year_tick):
        state = _state()
        state["status"] = dict(state["status"])
        state["status"]["year_tick"] = year_tick
        return state

    def test_catches_up_missed_days(self):
        # Day 60 sampled, then the next tick is mid-day 62: both
        # missed day 61 and current day 62 are sampled, and each
        # gets its own trend + unit-history rows.
        self.assertEqual(
            sample_daily_days(self._at(60 * TICKS_PER_DAY),
                              self.store),
            [absolute_tick(125, 60 * TICKS_PER_DAY)])
        days = sample_daily_days(
            self._at(62 * TICKS_PER_DAY + 100), self.store)
        self.assertEqual(days, [
            absolute_tick(125, 61 * TICKS_PER_DAY),
            absolute_tick(125, 62 * TICKS_PER_DAY)])
        # Day 61's stamp is its last tick; day 62's is the real
        # observation tick.
        pts = self.store.trend_samples("drink")
        self.assertEqual([p[0] for p in pts], [
            absolute_tick(125, 60 * TICKS_PER_DAY),
            absolute_tick(125, 62 * TICKS_PER_DAY - 1),
            absolute_tick(125, 62 * TICKS_PER_DAY + 100)])
        rows = self.store.unit_history(100)
        self.assertEqual([r["tick"] for r in rows],
                         [p[0] for p in pts])

    def test_same_day_returns_empty(self):
        state = self._at(60 * TICKS_PER_DAY)
        self.assertEqual(sample_daily_days(state, self.store),
                         [absolute_tick(125, 60 * TICKS_PER_DAY)])
        self.assertEqual(sample_daily_days(state, self.store), [])
        self.assertEqual(
            sample_daily_days(self._at(60 * TICKS_PER_DAY + 500),
                              self.store),
            [])

    def test_long_gap_is_capped_to_a_week(self):
        # A 10-day gap (daemon down while the game ran on): only
        # the most recent 7 days are caught up. The older days
        # have no distinct observation left — stamping this
        # tick's state back across weeks would fabricate a
        # history — so they stay unwritten, as before.
        sample_daily_days(self._at(60 * TICKS_PER_DAY), self.store)
        days = sample_daily_days(
            self._at(70 * TICKS_PER_DAY + 100), self.store)
        self.assertEqual(len(days), 7)
        self.assertEqual(days[0],
                         absolute_tick(125, 64 * TICKS_PER_DAY))
        self.assertEqual(days[-1],
                         absolute_tick(125, 70 * TICKS_PER_DAY))

    def test_reload_returns_only_the_current_day(self):
        sample_daily_days(self._at(200 * TICKS_PER_DAY), self.store)
        days = sample_daily_days(
            self._at(85 * TICKS_PER_DAY), self.store)
        self.assertEqual(days, [absolute_tick(125,
                                              85 * TICKS_PER_DAY)])
        self.assertEqual(len(self.store.trend_samples("drink")), 1)

    def test_sample_daily_stays_a_bool_wrapper(self):
        self.assertTrue(sample_daily(
            self._at(60 * TICKS_PER_DAY), self.store))
        self.assertFalse(sample_daily(
            self._at(60 * TICKS_PER_DAY + 500), self.store))
        self.assertTrue(sample_daily(
            self._at(62 * TICKS_PER_DAY + 100), self.store))

    def test_newcomer_not_backstamped_onto_missed_day(self):
        # LP-8: a citizen first seen after the gap (migrant/baby
        # arriving during it) must not be stamped onto the
        # missed day — that listed them alive before they
        # arrived, and carried today's population backwards.
        sample_daily_days(self._at(60 * TICKS_PER_DAY), self.store)
        state = self._at(62 * TICKS_PER_DAY + 100)
        state["units"] = dict(state["units"])
        state["units"]["citizens"] = (
            list(state["units"]["citizens"])
            + [_citizen(99, name="New Baby",
                        profession="Dwarven Baby")])
        state["status"] = dict(state["status"])
        state["status"]["population"] = {"citizens": 11}
        days = sample_daily_days(state, self.store)
        self.assertEqual(len(days), 2)
        missed_end = absolute_tick(125, 62 * TICKS_PER_DAY - 1)
        rows = self.store.unit_history(199)
        self.assertEqual(
            [r["tick"] for r in rows],
            [absolute_tick(125, 62 * TICKS_PER_DAY + 100)])
        pop = dict(self.store.trend_samples("population"))
        self.assertEqual(pop[missed_end], 10)
        self.assertEqual(
            pop[absolute_tick(125, 62 * TICKS_PER_DAY + 100)], 11)
        # Buildings likewise: no first-seen on the missed day.
        in_missed = self.store.buildings_in_range(
            absolute_tick(125, 61 * TICKS_PER_DAY), missed_end)
        self.assertEqual(
            [b for b in in_missed
             if b["first_seen_tick"] == missed_end], [])

    def test_missed_day_feed_is_fresh(self):
        # The point of the catch-up: the missed day's feed is
        # fresh (an in-day full sample exists), so the daemon's
        # writability guard lets its entry through instead of
        # skipping it as stale.
        from dfagent_harness import diary

        class _Journal:
            def recent_decisions(self, limit=100):
                return []

            def recent_events(self, limit=100):
                return []

        sample_daily_days(self._at(60 * TICKS_PER_DAY), self.store)
        sample_daily_days(self._at(62 * TICKS_PER_DAY + 100),
                          self.store)
        feed = diary.build_diary_feed(
            self.store, _Journal(), 61 * TICKS_PER_DAY,
            "Erushtathtat", 125)
        self.assertTrue(feed["feed_fresh"])
        self.assertEqual(len(feed["dwarves"]), 10)
        self.assertTrue(diary.feed_is_writable(feed)[0])


class TestReportsOneLine(unittest.TestCase):
    """Fix 5 (2026-11-27): reports are one line of text, never a
    raw DFHack dict. The prompt used to print the whole struct
    (unk_v40_1, zoom_type, pos, ...) — token waste and noise."""

    def test_announcement_is_one_line(self):
        state = _state()
        state["reports"] = {
            "announcements": [{
                "unk_v40_1": -1, "zoom_type": 0, "time": 100800,
                "year": 125, "text": "It is now summer.",
                "pos": [-30000, -30000, -30000],
            }],
            "reports": [],
        }
        snap = assemble(state, detector=_Detector())
        reports = snap["sections"]["reports"]
        self.assertIn("[y125 t100800] It is now summer.", reports)
        self.assertNotIn("unk_v40_1", reports)
        self.assertNotIn("zoom_type", reports)
        self.assertNotIn("-30000", reports)

    def test_combat_reports_use_the_reports_field(self):
        # The Lua helper names combat reports "reports", not
        # "combat" — the old key never fired, so combat was
        # silently dropped from the snapshot.
        state = _state()
        state["reports"] = {
            "announcements": [],
            "reports": [{"year": 125, "time": 100900,
                         "text": "The crundle bites the dwarf."}],
        }
        snap = assemble(state, detector=_Detector())
        self.assertIn("combat: [y125 t100900] The crundle bites",
                      snap["sections"]["reports"])

    def test_weather_combat_entry_skipped_by_type(self):
        # A combat-listed entry whose TYPE is weather is not
        # combat, even when its text does not match the weather
        # prefixes — and a combat-typed entry with weather-like
        # text IS combat (the type wins over the text).
        state = _state()
        state["reports"] = {
            "announcements": [],
            "reports": [{"year": 125, "time": 100900,
                         "text": "Unseasonal drizzle.",
                         "announcement_type": "WEATHER_BECOMES_RAIN"}],
        }
        snap = assemble(state, detector=_Detector())
        self.assertNotIn("combat:", snap["sections"]["reports"])
        state["reports"] = {
            "announcements": [],
            "reports": [{"year": 125, "time": 100901,
                         "text": "It has started raining.",
                         "announcement_type": "COMBAT_DODGE"}],
        }
        snap = assemble(state, detector=_Detector())
        self.assertIn("combat: [y125 t100901] It has started raining.",
                      snap["sections"]["reports"])
        # No type at all: the opening words are the fallback.
        state["reports"] = {
            "announcements": [],
            "reports": [{"year": 125, "time": 100902,
                         "text": "It has started raining."}],
        }
        snap = assemble(state, detector=_Detector())
        self.assertNotIn("combat:", snap["sections"]["reports"])



class TestBaselineWindow(unittest.TestCase):
    def test_baseline_arrival_survives_past_one_day(self):
        from dfagent_harness.attention import build_attention
        # A baseline arrival at tick 0: still in attention at
        # tick 5000 (past the 1,200-tick window) but gone by
        # tick 9000 (past the 8,400-tick baseline window).
        rec = {"tick": 0, "at_baseline": True,
               "data": {"kind": "visitor", "race": "DWARF",
                        "unit_id": 1, "pos": [90, 90, 175],
                        "dist_nearest_citizen": 5}}
        state = _state()
        state["status"] = dict(state["status"])
        state["status"]["year_tick"] = 5000
        items = build_attention(state, _Detector([rec]))
        arrivals = [it for it in items
                    if it["kind"] == "new_arrival"]
        self.assertEqual(len(arrivals), 1)
        state["status"]["year_tick"] = 9000
        items = build_attention(state, _Detector([rec]))
        arrivals = [it for it in items
                    if it["kind"] == "new_arrival"]
        self.assertEqual(len(arrivals), 0)

    def test_new_arrival_uses_the_short_window(self):
        from dfagent_harness.attention import build_attention
        rec = {"tick": 0, "at_baseline": False,
               "data": {"kind": "visitor", "race": "DWARF",
                        "unit_id": 1, "pos": [90, 90, 175],
                        "dist_nearest_citizen": 5}}
        state = _state()
        state["status"] = dict(state["status"])
        state["status"]["year_tick"] = 2000
        items = build_attention(state, _Detector([rec]))
        arrivals = [it for it in items
                    if it["kind"] == "new_arrival"]
        self.assertEqual(len(arrivals), 0)


class TestStocksAttention(unittest.TestCase):
    """Low drink/food are attention items (design §6.1: "what is
    wrong") and drive the suggestion — and they need no detector."""

    def test_low_drink_is_an_attention_item(self):
        from dfagent_harness.attention import build_attention
        # Drink 9 is below the warn threshold (20).
        items = build_attention(_state(), None)
        kinds = [it["kind"] for it in items]
        self.assertIn("low_drink", kinds)
        item = next(it for it in items if it["kind"] == "low_drink")
        self.assertEqual(item["priority"], 2)
        self.assertIn("9 units", item["text"])

    def test_critical_drink_is_priority_1(self):
        from dfagent_harness.attention import build_attention
        state = _state()
        state["stocks"] = dict(state["stocks"])
        state["stocks"]["drink_units"] = 5
        items = build_attention(state, None)
        item = next(it for it in items if it["kind"] == "low_drink")
        self.assertEqual(item["priority"], 1)
        self.assertIn("CRITICAL", item["text"])

    def test_no_detector_no_crash(self):
        from dfagent_harness.attention import build_attention
        # No detector: threats + stocks still reported, arrivals
        # skipped.
        items = build_attention(_state(), None)
        self.assertTrue(items)
        self.assertTrue(all(it["kind"] != "new_arrival"
                            for it in items))

    def test_assemble_suggests_brew_without_detector(self):
        tmp = tempfile.TemporaryDirectory()
        store = Store(Path(tmp.name) / "world.db")
        try:
            snap = assemble(_state(), store=store, detector=None)
            self.assertIsNotNone(snap["suggestion"])
            self.assertIn("brew", snap["suggestion"])
            self.assertIn("Drink is low",
                          snap["sections"]["attention"])
        finally:
            store.close()
            tmp.cleanup()


class TestHistoryAndEventsWiring(unittest.TestCase):
    """P1 (LLM live play): assemble() renders the History and
    Events sections from the shapes the producers actually emit
    — journal decision rows and bus events — not only from the
    display shape the renderers were first written for. Without
    decisions/events the sections keep their old empty text."""

    def _journal_decisions(self):
        # Journal rows, chronological (oldest first) — the call
        # sites reverse recent_decisions()' newest-first order
        # before passing them in, because _history renders the
        # LAST two.
        return [
            {"at": 1.0, "tick": 100, "year": 125, "priority": 2,
             "domain": "production", "decision": "build a Still",
             "reason": "drink low", "action": "build_workshop",
             "goal_key": "drink:still", "ok": 1,
             "result": "ok", "took_ms": 1200},
            {"at": 2.0, "tick": 200, "year": 125, "priority": 2,
             "domain": "production", "decision": "queue brew x5",
             "reason": "drink low", "action": "queue_job",
             "goal_key": "drink:brew", "ok": 1,
             "result": "ok", "took_ms": 900},
            {"at": 3.0, "tick": 300, "year": 125, "priority": 3,
             "domain": "expansion",
             "decision": "build a farm plot",
             "reason": "seeds on hand", "action": "build_farm_plot",
             "goal_key": "farm:plot", "ok": 0,
             "result": "failed: site not free", "took_ms": 400},
        ]

    def _bus_events(self):
        # Dated just before _state()'s clock (125, year_tick
        # 72000): the bus window is recent by construction, and
        # the Events section drops dated rows outside its
        # 14-day recency window (event-replay contamination).
        return [
            {"seq": 1, "id": "evt-1", "type": "report",
             "severity": "notice", "urgency": "routine",
             "tick": 71700, "year": 125, "at": 1, "source": "poll",
             "data": {"text": "It has started raining."}},
            {"seq": 2, "id": "evt-2", "type": "stock_low",
             "severity": "critical", "urgency": "immediate",
             "tick": 71800, "year": 125, "at": 2, "source": "poll",
             "data": {"kind": "drink", "units": 3,
                      "threshold": 10}},
            {"seq": 3, "id": "evt-3", "type": "job_completed",
             "severity": "info", "urgency": "low",
             "tick": 71900, "year": 125, "at": 3, "source": "poll",
             "data": {"job_id": 42, "job_type": "BrewDrink"}},
        ]

    def test_history_renders_journal_rows(self):
        snap = assemble(_state(), store=None,
                        decisions=self._journal_decisions())
        history = snap["sections"]["history"]
        # _history renders the LAST three decisions (MAX_HISTORY
        # raised 2 -> 3 on 2026-12-02: the daemon already fetches
        # three, the renderer used to drop the oldest).
        self.assertIn("build a Still: ok", history)
        self.assertIn("queue brew x5: ok", history)
        self.assertIn("build a farm plot: failed: site not free",
                      history)

    def test_history_ok_flag_without_result(self):
        # The journal stores ok as INTEGER 1/0 (log_decision
        # writes `1 if ok else 0`; sqlite3 returns int, never
        # bool), so the flag-only path must be tested in the
        # shape the producer actually emits — not the bool
        # shape the first version of this test used.
        snap = assemble(
            _state(), store=None,
            decisions=[{"decision": "queue brew x5",
                        "action": "queue_job", "ok": 1},
                       {"decision": "build a farm plot",
                        "action": "build_farm_plot", "ok": 0}])
        history = snap["sections"]["history"]
        self.assertIn("queue brew x5: ok", history)
        self.assertIn("build a farm plot: failed", history)

    def test_history_display_shape_still_works(self):
        # The shape the renderer was first written for keeps
        # working unchanged.
        snap = assemble(
            _state(), store=None,
            decisions=[{"summary": "build a Still",
                        "outcome": "ok"}])
        self.assertIn("build a Still: ok",
                      snap["sections"]["history"])

    def test_history_empty_without_decisions(self):
        snap = assemble(_state(), store=None)
        self.assertIn("no decisions recorded yet",
                      snap["sections"]["history"])
        snap = assemble(_state(), store=None, decisions=[])
        self.assertIn("no decisions recorded yet",
                      snap["sections"]["history"])

    def test_history_outcome_truncated_to_300_chars(self):
        # M2 (error surfacing): one long result must not drown
        # the history section. The cap is the same bound as the
        # model's own reason field (decision_llm.py:
        # reason[:300]).
        long_result = "x" * 500
        snap = assemble(
            _state(), store=None,
            decisions=[{"decision": "queue brew x5",
                        "action": "queue_job", "ok": 1,
                        "result": long_result}])
        history = snap["sections"]["history"]
        line = [ln for ln in history.splitlines()
                if "queue brew x5" in ln][0]
        outcome = line.split(": ", 1)[1]
        self.assertEqual(len(outcome), 300)
        self.assertEqual(outcome, "x" * 300)
        # A short outcome passes through unchanged.
        snap = assemble(
            _state(), store=None,
            decisions=[{"decision": "queue brew x5",
                        "action": "queue_job", "ok": 1,
                        "result": "ok"}])
        self.assertIn("queue brew x5: ok",
                      snap["sections"]["history"])

    def test_history_verified_alternative_promoted_before_cap(self):
        # Finding #3 (observation-layer audit): the History
        # outcome cap cut the verified-alternative tail off
        # failure text, so the model never saw the site it was
        # supposed to use. The fixture pins the live shape
        # (decision 771: 555 chars, alternative at char 463).
        result_771 = _decision_771_result()
        self.assertEqual(len(result_771), 555)
        self.assertEqual(result_771.index(
            "Verified alternative site: (99,105,65)"), 463)
        snap = assemble(
            _state(), store=None,
            decisions=[{"decision": "build a Mason's workshop",
                        "action": "build_workshop", "ok": 0,
                        "result": result_771}])
        history = snap["sections"]["history"]
        line = [ln for ln in history.splitlines()
                if "Mason" in ln][0]
        outcome = line.split(": ", 1)[1]
        self.assertLessEqual(len(outcome), 300)
        # The alternative leads, so the coords survive the cap;
        # the failure cause still follows in the same line.
        self.assertTrue(outcome.startswith(
            "Verified alternative site: (99,105,65)"))
        self.assertIn("site not free: tile 99,105", outcome)

    def test_history_alternative_already_first_is_unchanged(self):
        # A short outcome that already leads with the
        # alternative passes through as-is (promotion is a
        # no-op, not a rewrite).
        short = ("Verified alternative site: (99,105,65) — open "
                 "ground. site not free: tile 99,105 blocked.")
        snap = assemble(
            _state(), store=None,
            decisions=[{"decision": "build a Mason's workshop",
                        "action": "build_workshop", "ok": 0,
                        "result": short}])
        self.assertIn("build a Mason's workshop: " + short,
                      snap["sections"]["history"])

    def test_history_no_verified_alternative_not_promoted(self):
        # Only the positive clause is promoted: the "No
        # verified alternative" text is a pointer to /v1/sites,
        # not a site to use, so it stays where the producer
        # put it and the failure cause still leads.
        result = ("site not free: tile 99,105 blocked. "
                  "Fix: pick a different free 3x3 site on open "
                  "ground. No verified alternative workshop site "
                  "found near (99,105,65) — query "
                  "/v1/sites?kind=workshop&w=3&h=3 for verified "
                  "sites.")
        snap = assemble(
            _state(), store=None,
            decisions=[{"decision": "build a Mason's workshop",
                        "action": "build_workshop", "ok": 0,
                        "result": result}])
        history = snap["sections"]["history"]
        line = [ln for ln in history.splitlines()
                if "Mason" in ln][0]
        self.assertTrue(line.split(": ", 1)[1].startswith(
            "site not free:"))

    def test_history_designate_summary_line_is_short(self):
        # M2 (error surfacing): the designate reason the action
        # layer now produces — a count, not the job list — keeps
        # the history line short. Grounding (live, decision
        # 640): the old reason embedded all 232 spawned
        # GatherPlants job dicts (7,978 chars, ~2,687
        # accountant tokens) in one history line; the new
        # reason carries the same count in ~90 chars.
        snap = assemble(
            _state(), store=None,
            decisions=[{"decision": "designate gather",
                        "action": "designate_gather", "ok": 1,
                        "result": ("marked 232 shrub(s) in "
                                   "[70, 70, 55, 125, 125, 55]; "
                                   "232 GatherPlants job(s) spawned")}])
        history = snap["sections"]["history"]
        line = [ln for ln in history.splitlines()
                if "designate gather" in ln][0]
        self.assertLessEqual(len(line), 350)
        self.assertIn("232 GatherPlants job(s) spawned", line)

    def test_events_renders_bus_events_p0_first(self):
        snap = assemble(_state(), store=None,
                        events=self._bus_events())
        events = snap["sections"]["events"]
        self.assertIn("[P0] stock_low: kind=drink, units=3, "
                      "threshold=10", events)
        self.assertIn("[P2] report: It has started raining.",
                      events)
        self.assertIn("[P3] job_completed: job_id=42, "
                      "job_type=BrewDrink", events)
        # P0 first: the critical stock_low line precedes the
        # notice report line even though the report is older.
        self.assertLess(events.index("stock_low"),
                        events.index("report"))

    def test_events_display_shape_still_works(self):
        snap = assemble(
            _state(), store=None,
            events=[{"priority": 1, "type": "threat",
                     "text": "goblin at the gate", "tick": 50}])
        self.assertIn("[P1] threat: goblin at the gate",
                      snap["sections"]["events"])

    def test_events_empty_without_events(self):
        snap = assemble(_state(), store=None)
        self.assertIn("nothing new", snap["sections"]["events"])
        snap = assemble(_state(), store=None, events=[])
        self.assertIn("nothing new", snap["sections"]["events"])

    def test_malformed_rows_do_not_crash(self):
        # The standing malformed-input rule: a non-dict row (or a
        # dict with none of the expected keys) is skipped, never
        # a crash — and a row with only an action still renders.
        snap = assemble(
            _state(), store=None,
            decisions=[None, "junk", 42,
                       {"action": "queue_job", "ok": True}],
            events=[None, "junk",
                    {"type": "report", "severity": "notice",
                     "data": {}}])
        self.assertIn("queue_job: ok", snap["sections"]["history"])
class TestLoopPatterns(unittest.TestCase):
    """M1 (error surfacing): the loop-pattern detector + History
    line. Fixtures are live journal rows, verified against the
    S1/S2 journals on Mikey's machine 2026-12-03 — ids, ticks,
    boxes, and ok flags are the recorded values, not invented
    ones. The S1 case study: the old gather box was designated
    12 times ok=1 (the brief's "16" also counts 3 failed
    designations at other z levels, ids 399/411/412, and one
    different box, id 599 [70,70,55,130,130,55] — the detector
    correctly excludes all four). Decision 640's stated reason,
    verified in the S1 journal, was the false belief no section
    corrected: "Gather fresh brewable plants to replace the
    rotten stock that is blocking brewing." """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _abs_tick(self):
        # The _state() clock: year 125, year_tick 72000.
        return absolute_tick(125, 72000)

    def _gather_jobs(self, n=311, age=55905):
        """``n`` live GatherPlants jobs, first seen ``age``
        ticks ago — the Store's first-seen table is seeded
        directly, so assemble() reads the live-grounded age.
        Job ids are synthetic stand-ins; the count (311) and
        the oldest age (55905) are the live S2 values."""
        ids = list(range(1, n + 1))
        self.store.job_ages(self._abs_tick() - age, ids)
        return [{"type": "GatherPlants", "id": i} for i in ids]

    def _row(self, decision_id, tick, action, box, ok=1,
             mark="default", mode=None, reason=""):
        # One journal decision row, the shape
        # Journal.recent_decisions returns (kwargs already
        # parsed from JSON). mark="default" means the key is
        # absent — the catalog default (designate_gather(box,
        # mark=True)).
        kwargs = {"box": list(box)}
        if mark != "default":
            kwargs["mark"] = mark
        if mode is not None:
            kwargs["mode"] = mode
        return {"id": decision_id, "tick": tick, "action": action,
                "kwargs": kwargs, "ok": ok, "reason": reason}

    def _s1_rows(self):
        # Newest-first (journal order). The old S1 box, z=54
        # and z=55, mark true and absent — four kwargs shapes,
        # one footprint.
        return [
            self._row(662, 293328, "designate_gather",
                      [70, 70, 55, 125, 125, 55]),
            self._row(654, 282854, "designate_gather",
                      [70, 70, 55, 125, 125, 55]),
            self._row(640, 248000, "designate_gather",
                      [70, 70, 55, 125, 125, 55], mark=True,
                      reason="Gather fresh brewable plants to "
                      "replace the rotten stock that is blocking "
                      "brewing."),
            self._row(632, 222808, "designate_gather",
                      [70, 70, 54, 125, 125, 54]),
            self._row(629, 216385, "designate_gather",
                      [70, 70, 54, 125, 125, 54], mark=True),
            self._row(627, 209442, "designate_gather",
                      [70, 70, 54, 125, 125, 54], mark=True),
            self._row(626, 205850, "designate_gather",
                      [70, 70, 54, 125, 125, 54]),
            self._row(623, 202445, "designate_gather",
                      [70, 70, 54, 125, 125, 54]),
            self._row(620, 195729, "designate_gather",
                      [70, 70, 54, 125, 125, 54]),
            self._row(606, 155121, "designate_gather",
                      [70, 70, 55, 125, 125, 55], mark=True),
            self._row(604, 148119, "designate_gather",
                      [70, 70, 55, 125, 125, 55], mark=True),
            self._row(596, 124614, "designate_gather",
                      [70, 70, 55, 125, 125, 55]),
        ]

    def _s2_rows(self):
        # Live S2 (Mörulethad): the same box at z=65, 5 ok=1
        # designations, decisions 6/20/21/31/33, plus the dig
        # pair (decisions 2/5) that stays below threshold.
        return [
            self._row(33, 82454, "designate_gather",
                      [70, 70, 65, 125, 125, 65]),
            self._row(31, 79142, "designate_gather",
                      [70, 70, 65, 125, 125, 65]),
            self._row(21, 59496, "designate_gather",
                      [70, 70, 65, 125, 125, 65], mark=True,
                      reason="Gather wild plants to replenish "
                      "edible raw food and brewable stock; many "
                      "GatherPlants jobs are already active, but "
                      "this adds more supply to prevent "
                      "starvation."),
            self._row(20, 56015, "designate_gather",
                      [70, 70, 65, 125, 125, 65], mark=True),
            self._row(6, 19350, "designate_gather",
                      [70, 70, 65, 125, 125, 65], mark=True),
            self._row(5, 16809, "designate_dig",
                      [95, 95, 65, 95, 95, 65],
                      mode="down-stair"),
            self._row(2, 16801, "designate_dig",
                      [95, 95, 65, 95, 95, 65],
                      mode="down-stair"),
        ]

    def test_s1_case_study_detects_the_loop(self):
        patterns = assembler.detect_loop_patterns(self._s1_rows())
        self.assertEqual(len(patterns), 1)
        pattern = patterns[0]
        self.assertEqual(pattern["action"], "designate_gather")
        # The box is the latest designation's (decision 662,
        # z=55, no mark flag).
        self.assertEqual(pattern["box"],
                         [70, 70, 55, 125, 125, 55])
        self.assertEqual(pattern["count"], 12)
        self.assertEqual(pattern["first_tick"], 124614)
        self.assertEqual(pattern["last_tick"], 293328)
        self.assertEqual(
            pattern["decision_ids"],
            [596, 604, 606, 620, 623, 626, 627, 629, 632, 640,
             654, 662])

    def test_s2_live_loop_detected_and_dig_pair_not(self):
        patterns = assembler.detect_loop_patterns(self._s2_rows())
        self.assertEqual(len(patterns), 1)
        pattern = patterns[0]
        self.assertEqual(pattern["action"], "designate_gather")
        self.assertEqual(pattern["box"],
                         [70, 70, 65, 125, 125, 65])
        self.assertEqual(pattern["count"], 5)
        self.assertEqual(pattern["first_tick"], 19350)
        self.assertEqual(pattern["last_tick"], 82454)
        # The dig pair (decisions 2/5) is below threshold and
        # correctly produces no second pattern.

    def test_first_designation_fires_nothing(self):
        # The M1 bar: the line must NOT fire on a first
        # designation of a fresh box.
        rows = [self._row(1, 100, "designate_gather",
                          [70, 70, 65, 125, 125, 65])]
        self.assertEqual(assembler.detect_loop_patterns(rows), [])

    def test_second_designation_fires_nothing(self):
        # One re-mark is ambiguous (the first may have failed
        # to register); the line fires at the third.
        rows = [self._row(5, 16809, "designate_dig",
                          [95, 95, 65, 95, 95, 65],
                          mode="down-stair"),
                self._row(2, 16801, "designate_dig",
                          [95, 95, 65, 95, 95, 65],
                          mode="down-stair")]
        self.assertEqual(assembler.detect_loop_patterns(rows), [])

    def test_unmark_and_failed_rows_do_not_count(self):
        box = [70, 70, 65, 125, 125, 65]
        rows = [
            self._row(4, 400, "designate_gather", box),
            self._row(3, 300, "designate_gather", box,
                      mark=False),
            self._row(2, 200, "designate_gather", box, ok=0),
            self._row(1, 100, "designate_gather", box),
        ]
        # Only 2 ok markings: below threshold.
        self.assertEqual(assembler.detect_loop_patterns(rows), [])
        # One more ok marking reaches the threshold — the
        # unmark and the failure still do not count.
        rows.insert(0, self._row(5, 500, "designate_gather", box))
        patterns = assembler.detect_loop_patterns(rows)
        self.assertEqual(len(patterns), 1)
        self.assertEqual(patterns[0]["count"], 3)

    def test_non_designate_repeats_are_not_patterns(self):
        # Brewing every tick is production, not a loop:
        # queue_job repeats never produce a pattern.
        rows = [{"id": i, "tick": 100 * i, "action": "queue_job",
                 "kwargs": {"job_type": "BrewDrink", "amount": 1},
                 "ok": 1}
                for i in range(5, 0, -1)]
        self.assertEqual(assembler.detect_loop_patterns(rows), [])

    def test_self_corrected_loop_fades(self):
        # The line must fire on the NEXT recurrence, not on
        # history alone: 3 designations, then 25 other decisions
        # with no re-mark, and the pattern is gone.
        box = [70, 70, 65, 125, 125, 65]
        gather = [self._row(3, 300, "designate_gather", box),
                  self._row(2, 200, "designate_gather", box),
                  self._row(1, 100, "designate_gather", box)]
        filler = [{"id": 100 + i, "tick": 1000 + i,
                   "action": "queue_job",
                   "kwargs": {"job_type": "BrewDrink"}, "ok": 1}
                  for i in range(25)]
        self.assertEqual(
            assembler.detect_loop_patterns(filler + gather), [])

    def test_recency_boundary(self):
        # The latest designation must be within the 20 most
        # recent decisions: at index 19 it fires, at 20 it
        # does not.
        box = [70, 70, 65, 125, 125, 65]
        gather = [self._row(3, 300, "designate_gather", box),
                  self._row(2, 200, "designate_gather", box),
                  self._row(1, 100, "designate_gather", box)]
        filler = [{"id": 100 + i, "tick": 1000 + i,
                   "action": "queue_job",
                   "kwargs": {"job_type": "BrewDrink"}, "ok": 1}
                  for i in range(19)]
        self.assertEqual(
            len(assembler.detect_loop_patterns(filler + gather)), 1)
        filler.append({"id": 200, "tick": 2000, "action": "queue_job",
                       "kwargs": {"job_type": "BrewDrink"}, "ok": 1})
        self.assertEqual(
            assembler.detect_loop_patterns(filler + gather), [])

    def test_malformed_rows_skipped(self):
        box = [70, 70, 65, 125, 125, 65]
        rows = [
            self._row(3, 300, "designate_gather", box),
            {"id": 99, "tick": 250, "action": "designate_gather",
             "kwargs": None, "ok": 1},
            self._row(96, 200, "designate_gather",
                      [70, 70, 65, 125, 125]),
            {"id": 98, "tick": 150, "action": "designate_gather",
             "kwargs": {"box": [70, 70, "65", 125, 125, 65]},
             "ok": 1},
            "not a row",
            self._row(2, 200, "designate_gather", box),
            self._row(1, 100, "designate_gather", box),
            {"id": 97, "tick": 50, "action": "designate_gather",
             "kwargs": {"box": box}, "ok": "1"},
        ]
        # The three good rows still detect; nothing raises.
        patterns = assembler.detect_loop_patterns(rows)
        self.assertEqual(len(patterns), 1)
        self.assertEqual(patterns[0]["count"], 3)
        self.assertEqual(assembler.detect_loop_patterns(None), [])
        self.assertEqual(assembler.detect_loop_patterns([]), [])

    def test_cap_five_lines(self):
        rows = []
        for f in range(6):
            box = [f * 10, f * 10, 65, f * 10 + 5, f * 10 + 5, 65]
            for i in range(3):
                rows.append(self._row(
                    100 + f * 10 + i, 1000 + f * 100 + i,
                    "designate_gather", box))
        rows.sort(key=lambda r: -r["id"])
        patterns = assembler.detect_loop_patterns(rows)
        self.assertEqual(len(patterns), 5)

    def test_history_renders_pattern_line(self):
        # The pattern line appears in the per-tick snapshot's
        # History section, after the recent decisions — but
        # only when the spawned jobs are stale: the same
        # pattern with a draining queue renders nothing (the
        # futility half, tested in TestLoopPatternFutility).
        patterns = assembler.detect_loop_patterns(self._s2_rows())
        decisions = list(reversed(self._s2_rows()))[-3:]
        state = _state(jobs={"list": self._gather_jobs(),
                             "manager_orders": []})
        snap = assemble(state, store=self.store,
                        decisions=decisions, patterns=patterns)
        history = snap["sections"]["history"]
        self.assertIn(
            "LOOP: designate_gather [70, 70, 65, 125, 125, 65] "
            "has been designated 5 times since tick 19350. The "
            "shrubs there are already marked — re-designating "
            "the same area adds no new plants. Gather in a "
            "different area, or wait for the current jobs.",
            history)
        # Without patterns the section has no LOOP line.
        snap = assemble(_state(), store=self.store,
                        decisions=decisions)
        self.assertNotIn("LOOP:", snap["sections"]["history"])

    def test_malformed_pattern_renders_nothing(self):
        snap = assemble(_state(), store=None,
                        decisions=[{"decision": "queue brew x5",
                                    "action": "queue_job", "ok": 1}],
                        patterns=[{"action": "designate_gather"},
                                  {"action": "designate_gather",
                                   "box": [1, 2, 3],
                                   "count": 3},
                                  "not a pattern"])
        self.assertNotIn("LOOP:", snap["sections"]["history"])


class TestBlockedSitesSnapshot(unittest.TestCase):
    """Snapshot lines for the harness memories
    (verified-sites-and-gather): blocked sites in Placement,
    picked-out gather areas in History."""

    def test_placement_renders_blocked_site(self):
        placement = {
            "workshop": [{"pos": [90, 90, 175], "width": 3,
                          "height": 3, "reachable": True,
                          "why": "nearest the fort"}],
        }
        blocked_sites = [{"kind": "workshop", "width": 3,
                          "height": 3, "pos": [95, 95, 175],
                          "reason": "tile 95,95 is WALL",
                          "at": 1000.0}]
        snap = assemble(_state(), store=None, placement=placement,
                        blocked_sites=blocked_sites)
        text = snap["sections"]["placement"]
        self.assertIn("workshop 3x3: (90,90,175) nearest the fort.",
                      text)
        self.assertIn(
            "Blocked — do not retry: (95,95,175) workshop 3x3 — "
            "tile 95,95 is WALL. Build on a verified site above.",
            text)

    def test_placement_malformed_blocked_record_renders_nothing(self):
        placement = {
            "workshop": [{"pos": [90, 90, 175], "width": 3,
                          "height": 3, "reachable": True,
                          "why": "nearest the fort"}],
        }
        snap = assemble(
            _state(), store=None, placement=placement,
            blocked_sites=[{"kind": "workshop", "pos": [95, 95]},
                           "not a record",
                           {"kind": "workshop", "width": 3,
                            "height": 3, "pos": [95, 95, True],
                            "reason": "x"}])
        self.assertNotIn("Blocked — do not retry:",
                         snap["sections"]["placement"])

    def test_history_renders_picked_out_area(self):
        picked_out = [{"box": [70, 70, 175, 80, 80, 175],
                       "at": 1000.0}]
        snap = assemble(_state(), store=None,
                        decisions=[{"decision": "gather",
                                    "action": "designate_gather",
                                    "ok": 0,
                                    "result": "no shrubs in area"}],
                        picked_out=picked_out)
        history = snap["sections"]["history"]
        self.assertIn(
            "PICKED OUT: gather [70, 70, 175, 80, 80, 175] has no "
            "shrubs left — do not re-designate it. Gather in a "
            "different area (the LOOP line names the richest "
            "unmarked shrubs when one is known) or wait for "
            "regrowth.",
            history)

    def test_history_malformed_picked_out_renders_nothing(self):
        snap = assemble(_state(), store=None,
                        decisions=[{"decision": "gather",
                                    "action": "designate_gather",
                                    "ok": 0}],
                        picked_out=[{"box": [70, 70, 175]},
                                    "not a record",
                                    {"box": [70, 70, 175, 80, 80,
                                            True]}])
        self.assertNotIn("PICKED OUT:",
                         snap["sections"]["history"])

    def test_history_picked_out_alone_renders_section(self):
        # No decisions at all: the picked-out line is still
        # history worth showing — otherwise a picked-out area
        # with no recent decision rows would be invisible.
        snap = assemble(_state(), store=None,
                        picked_out=[{"box": [70, 70, 175, 80, 80,
                                            175], "at": 1000.0}])
        self.assertIn("PICKED OUT:",
                      snap["sections"]["history"])


class TestLoopPatternFutility(unittest.TestCase):
    """M1 follow-up: the LOOP line renders only when the
    spawned jobs are actually not draining (B's render-time
    futility half, ported onto A's detector + line format).
    Live grounding is the M1 live proof (coordinator,
    2026-12-03 ~15:30 UTC): designate_gather
    [70, 70, 65, 125, 125, 65] designated ok=1 29 times while
    the GatherPlants jobs DRAIN (683 completed in year 332) —
    the count-only line wrongly claimed futility. The 29-repeat
    fixture below is that shape: same box, 29 ok=1 rows."""

    BOX = [70, 70, 65, 125, 125, 65]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _abs_tick(self):
        # The _state() clock: year 125, year_tick 72000.
        return absolute_tick(125, 72000)

    def _jobs(self, n, age, job_type="GatherPlants"):
        """``n`` live jobs of ``job_type``, first seen ``age``
        ticks ago (Store first-seen table seeded directly)."""
        ids = list(range(1, n + 1))
        self.store.job_ages(self._abs_tick() - age, ids)
        return [{"type": job_type, "id": i} for i in ids]

    def _rows_29(self):
        # Newest-first (journal order): 29 ok=1 designations
        # of the live box.
        return [{"id": 100 + i, "tick": 1000 + i * 1000,
                 "action": "designate_gather",
                 "kwargs": {"box": list(self.BOX)}, "ok": 1}
                for i in range(28, -1, -1)]

    def _history(self, state, patterns, store="default",
                 gather_box=None):
        snap = assemble(
            state,
            store=self.store if store == "default" else store,
            decisions=[], patterns=patterns,
            gather_box=gather_box)
        return snap["sections"]["history"]

    def _patterns_29(self):
        patterns = assembler.detect_loop_patterns(self._rows_29())
        self.assertEqual(len(patterns), 1)
        self.assertEqual(patterns[0]["count"], 29)
        return patterns

    def test_live_gather_shape_draining_queue_renders_no_line(self):
        # The live shape: 29 repeats, GatherPlants jobs young
        # (100 ticks — completing, not stalled) → no LOOP line.
        state = _state(jobs={"list": self._jobs(311, 100),
                             "manager_orders": []})
        self.assertNotIn(
            "LOOP:", self._history(state, self._patterns_29()))

    def test_live_gather_shape_drained_queue_renders_no_line(self):
        # Same 29 repeats, no live GatherPlants jobs at all
        # (the queue drained — the plants arrived) → no line.
        state = _state(jobs={"list": [{"type": "Mine", "id": 1}],
                             "manager_orders": []})
        self.assertNotIn(
            "LOOP:", self._history(state, self._patterns_29()))

    def test_live_gather_shape_stale_queue_renders_same_line(self):
        # Same 29 repeats, GatherPlants jobs stale past the
        # Stuck bar → the line renders, text unchanged from A.
        state = _state(jobs={"list": self._jobs(311, 55905),
                             "manager_orders": []})
        history = self._history(state, self._patterns_29())
        self.assertIn(
            "LOOP: designate_gather [70, 70, 65, 125, 125, 65] "
            "has been designated 29 times since tick 1000. The "
            "shrubs there are already marked — re-designating "
            "the same area adds no new plants. Gather in a "
            "different area, or wait for the current jobs.",
            history)

    def test_stale_gather_loop_names_derived_box(self):
        # Gather-box guidance (live S2 shape): the same 29
        # repeats with stale jobs, and the daemon's derived
        # box available — the LOOP line names it as the
        # concrete alternative. The box is the live latest
        # derivation (journal gather_box_diag id 1002:
        # 11x11 at (171, 127), disjoint from the model's
        # 55x55 [70, 70, 65, 125, 125, 65]).
        state = _state(jobs={"list": self._jobs(311, 55905),
                             "manager_orders": []})
        history = self._history(
            state, self._patterns_29(),
            gather_box=(171, 127, 65, 181, 137, 65))
        self.assertIn(
            "LOOP: designate_gather [70, 70, 65, 125, 125, 65] "
            "has been designated 29 times since tick 1000. The "
            "shrubs there are already marked — re-designating "
            "the same area adds no new plants. Gather in a "
            "different area, or wait for the current jobs. "
            "Try [171, 127, 65, 181, 137, 65] instead — the "
            "richest unmarked brewable shrubs are there.",
            history)

    def test_no_derived_box_renders_no_alternative(self):
        # No derivation yet, or no unmarked brewable shrubs:
        # the LOOP line renders with the generic guidance and
        # no alternative box — never a guessed one.
        state = _state(jobs={"list": self._jobs(311, 55905),
                             "manager_orders": []})
        history = self._history(state, self._patterns_29(),
                                gather_box=None)
        self.assertIn("LOOP: designate_gather", history)
        self.assertNotIn("Try [", history)

    def test_derived_box_equal_to_looped_box_renders_no_alternative(
            self):
        # The derived box IS the looped box: suggesting it
        # would send the model back to the same area, so no
        # alternative renders.
        state = _state(jobs={"list": self._jobs(311, 55905),
                             "manager_orders": []})
        history = self._history(
            state, self._patterns_29(),
            gather_box=[70, 70, 65, 125, 125, 65])
        self.assertIn("LOOP: designate_gather", history)
        self.assertNotIn("Try [", history)

    def test_malformed_gather_box_renders_no_alternative(self):
        # Malformed-input rule: a bad cached box degrades to
        # the generic guidance, never a raise and never a
        # half-rendered alternative. _history renders the
        # pattern lines directly (no Store diffing — repeat
        # assemble calls on one Store render later sections
        # "unchanged", which would mask the line under test).
        patterns = self._patterns_29()
        for bad in ([1, 2, 3],
                    [70, 70, "65", 125, 125, 65],
                    [70, 70, True, 125, 125, 65],
                    [70, 70, 65, 125, 125],
                    "not a box",
                    42,
                    (171, 127, 65, 181, 137)):
            history, _ = assembler._history(
                [], patterns, gather_box=bad)
            self.assertIn("LOOP: designate_gather", history)
            self.assertNotIn("Try [", history)

    def test_chop_pattern_gets_no_gather_alternative(self):
        # The derived box is a gather box: a chop loop gets
        # the chop guidance and no gather coordinates.
        rows = [{"id": i, "tick": 100 * i,
                 "action": "designate_chop",
                 "kwargs": {"box": [70, 70, 65, 80, 80, 65]},
                 "ok": 1} for i in range(3, 0, -1)]
        patterns = assembler.detect_loop_patterns(rows)
        self.assertEqual(len(patterns), 1)
        state = _state(jobs={"list": self._jobs(10, 55905,
                                                "FellTree"),
                             "manager_orders": []})
        history = self._history(
            state, patterns,
            gather_box=(171, 127, 65, 181, 137, 65))
        self.assertIn("LOOP: designate_chop", history)
        self.assertNotIn("Try [", history)

    def test_stale_bar_boundary(self):
        # Oldest age exactly STUCK_AFTER_TICKS is not stale
        # (the Stuck section uses the same bar); one tick past
        # it renders.
        from dfagent_harness.suspended_job import STUCK_AFTER_TICKS
        patterns = self._patterns_29()
        state = _state(
            jobs={"list": self._jobs(10, STUCK_AFTER_TICKS),
                  "manager_orders": []})
        self.assertNotIn("LOOP:", self._history(state, patterns))
        state = _state(
            jobs={"list": self._jobs(10, STUCK_AFTER_TICKS + 1),
                  "manager_orders": []})
        self.assertIn("LOOP:", self._history(state, patterns))

    def test_production_repeat_with_no_mapping_renders_no_line(self):
        # A hand-built queue_job pattern (production, no
        # spawned-job mapping) renders nothing even with a
        # stale GatherPlants queue behind it — a count alone
        # cannot tell a loop from production.
        state = _state(jobs={"list": self._jobs(311, 55905),
                             "manager_orders": []})
        patterns = [{"action": "queue_job",
                     "box": [70, 70, 65, 125, 125, 65], "count": 5,
                     "first_tick": 1000, "last_tick": 5000,
                     "decision_ids": [1, 2, 3, 4, 5]}]
        self.assertNotIn("LOOP:", self._history(state, patterns))

    def test_no_jobs_list_renders_no_line(self):
        # No live jobs list in the state: no evidence, no line.
        state = _state(manager_orders=[])
        del state["jobs"]
        self.assertNotIn(
            "LOOP:", self._history(state, self._patterns_29()))

    def test_no_ages_renders_no_line(self):
        # No Store means no job ages — no futility evidence,
        # so the line stays off rather than guessing.
        state = _state(jobs={"list": self._jobs(311, 55905),
                             "manager_orders": []})
        self.assertNotIn(
            "LOOP:",
            self._history(state, self._patterns_29(), store=None))

    def test_malformed_jobs_degrade_to_no_line(self):
        # Malformed job entries (missing id, bool id, string
        # id, non-string type) degrade to no lines, never a
        # dead snapshot: the snapshot still assembles.
        # (A non-list jobs list, or a non-dict entry in it,
        # crashes the Jobs section itself — pre-existing _jobs
        # behaviour on a malformed state dict, untouched here;
        # the live collect never produces either shape.)
        patterns = self._patterns_29()
        jobs = {"list": [{"type": "GatherPlants"},
                         {"type": "GatherPlants", "id": True},
                         {"type": "GatherPlants", "id": "7"},
                         {"type": 7, "id": 9}]}
        state = _state(jobs=jobs, manager_orders=[])
        snap = assemble(state, store=self.store,
                        decisions=[], patterns=patterns)
        self.assertNotIn("LOOP:", snap["sections"]["history"])

    def test_futility_filter_never_raises(self):
        # A failure inside the futility evaluation degrades to
        # no lines: unusable ages, non-dict patterns, a
        # non-dict state jobs value — all return [], never a
        # raise.
        patterns = self._patterns_29()
        state = _state(jobs={"list": self._jobs(311, 55905),
                             "manager_orders": []})
        self.assertEqual(
            assembler._futile_loop_patterns(
                patterns, state, job_ages=["not", "a", "dict"]),
            [])
        self.assertEqual(
            assembler._futile_loop_patterns(
                patterns, state, job_ages={1: "old"}),
            [])
        self.assertEqual(
            assembler._futile_loop_patterns(
                ["not a pattern", None, {"action": 7}], state,
                job_ages={}),
            [])
        self.assertEqual(
            assembler._futile_loop_patterns(None, state), [])
        self.assertEqual(
            assembler._futile_loop_patterns(patterns, {}), [])


class TestJobsMalformed(unittest.TestCase):
    """_jobs hardening (jobs-hardening track, 2026-12-03): a
    malformed jobs section degrades to the unavailable line,
    never a raise — and the snapshot still assembles, because
    the same malformed section is also read by the attention
    path (materials.requirements_for_state) and the suggestion
    (materials.queued_count), so _jobs alone cannot carry the
    guarantee. Found by the M1 futility-port track: a non-list
    ``list`` iterated keys/chars and ``j.get("type")`` raised;
    a non-dict ``jobs`` raised on ``jobs.get("list")``; a
    non-dict entry raised on ``j.get("type")``. The live
    collect never produces these shapes (jobs come from
    jobs.lua) — defence-in-depth for a malformed state dict.
    Structural shapes (non-dict jobs, non-list list, non-dict
    entry, non-string type) degrade the whole section; id and
    age values are advisory and degrade only that job's age
    to unknown, per the futility filter's discipline and the
    pinned bool/string-id test."""

    UNAVAILABLE = ("Jobs: unavailable (section failed to "
                   "collect).", "unavailable")
    GOOD = [{"type": "Mine", "id": 1},
            {"type": "FellTree", "id": 2}]

    # Every malformed shape in the table: the Jobs section
    # renders the unavailable line, and assemble() still
    # returns a snapshot whose other sections render.
    SHAPES = [
        ("non-dict jobs str", "not a dict"),
        ("non-dict jobs int", 5),
        ("non-dict jobs list", ["Mine"]),
        ("non-dict jobs None", None),
        ("jobs empty dict", {}),
        ("non-list list dict", {"list": {"type": "Mine"}}),
        ("non-list list str", {"list": "MineFellTree"}),
        ("non-list list int", {"list": 5}),
        ("non-list list None", {"list": None}),
        ("non-dict entry str",
         {"list": ["a", {"type": "Mine", "id": 1}]}),
        ("non-dict entry int",
         {"list": [1, {"type": "Mine", "id": 1}]}),
        ("non-dict entry None",
         {"list": [None, {"type": "Mine", "id": 1}]}),
        ("non-string type dict",
         {"list": [{"type": {"x": 1}, "id": 1}]}),
        ("non-string type int",
         {"list": [{"type": 7, "id": 1}]}),
        ("empty type",
         {"list": [{"type": "", "id": 1}]}),
    ]

    def _still_state(self, jobs):
        # A Still exists and drink is low (the _state default),
        # so assemble() also runs the brew branch of the
        # attention/suggestion paths — the readers that crashed
        # on a non-iterable list even after _jobs was hardened.
        return _state(
            buildings={"summary": [{"type": "Workshop",
                                    "count": 1}],
                       "list": [{"id": 10, "type": "Workshop",
                                 "subtype": "Still",
                                 "center": [90, 90, 50]}]},
            jobs=jobs)

    def test_happy_path_byte_identical(self):
        # Well-formed input renders exactly as before the
        # hardening — the existing tests pin this, and this
        # pins the exact text too.
        self.assertEqual(assembler._jobs(_state()),
                         ("Jobs: 2 active.\n  By type: Mine 1, "
                          "FellTree 1.", "2 jobs"))
        self.assertEqual(
            assembler._jobs(_state(), job_ages={1: 100, 2: 5}),
            ("Jobs: 2 active.\n  By type: Mine 1 (oldest 100 "
             "ticks), FellTree 1 (oldest 5 ticks).", "2 jobs"))

    def test_malformed_shapes_render_unavailable(self):
        from dfagent_harness.assembler import _jobs
        for _name, jobs in self.SHAPES:
            with self.subTest(shape=_name):
                self.assertEqual(_jobs(_state(jobs=jobs)),
                                 self.UNAVAILABLE)

    def test_malformed_shapes_snapshot_still_assembles(self):
        for _name, jobs in self.SHAPES:
            with self.subTest(shape=_name):
                snap = assemble(self._still_state(jobs),
                                store=None)
                self.assertEqual(snap["sections"]["jobs"],
                                 self.UNAVAILABLE[0])
                # Everything after the Jobs section in
                # assemble() still rendered — one bad section
                # cannot kill the snapshot.
                self.assertIn("header", snap["sections"])
                self.assertIn("stuck", snap["sections"])
                self.assertIn("history", snap["sections"])
                self.assertGreater(snap["tokens"], 0)

    def test_missing_jobs_key_is_unavailable(self):
        state = _state()
        del state["jobs"]
        self.assertEqual(assembler._jobs(state), self.UNAVAILABLE)
        state = self._still_state({"list": self.GOOD,
                                   "manager_orders": []})
        del state["jobs"]
        snap = assemble(state, store=None)
        self.assertEqual(snap["sections"]["jobs"],
                         self.UNAVAILABLE[0])

    def test_non_int_ages_render_without_age(self):
        # Ages are advisory: a non-int age for a live job
        # degrades only that job's age to unknown (the
        # futility filter's discipline — it filters bad ages
        # per id), never the section, and never a raise in
        # max(). A good age for another live job still renders.
        from dfagent_harness.assembler import _jobs
        state = _state(jobs={"list": self.GOOD,
                             "manager_orders": []})
        for _name, ages in [
                ("str age", {1: "old"}),
                ("bool age", {1: True}),
                ("float age", {1: 1.5}),
                ("non-dict ages", ["not", "a", "dict"])]:
            with self.subTest(shape=_name):
                text, short = _jobs(state, job_ages=ages)
                self.assertIn("Jobs: 2 active.", text)
                self.assertNotIn("oldest", text)
                self.assertEqual(short, "2 jobs")
        text, _short = _jobs(state, job_ages={1: "old", 2: 5})
        self.assertIn("FellTree 1 (oldest 5 ticks)", text)
        self.assertNotIn("Mine 1 (oldest", text)

    def test_bool_and_string_ids_render_without_age(self):
        # Pinned by TestJobAges.test_bool_or_string_job_id_has_
        # no_age at the assemble level; pinned here at the
        # _jobs level: a bool id never aliases job 1 in the
        # ages map, and neither id renders an age.
        from dfagent_harness.assembler import _jobs
        jobs = [{"type": "Mine", "id": True, "suspend": True},
                {"type": "FellTree", "id": "x", "suspend": True}]
        text, _short = _jobs(
            _state(jobs={"list": jobs, "manager_orders": []}),
            job_ages={1: 100})
        self.assertIn("Blocked/cancelled: 2.", text)
        self.assertNotIn("ticks old", text)
        self.assertNotIn("(oldest", text)

    def test_missing_and_string_ids_still_render(self):
        # Tolerated as before (age unknown, no id suffix).
        from dfagent_harness.assembler import _jobs
        state = _state(jobs={"list": [{"type": "Mine"}],
                             "manager_orders": []})
        self.assertEqual(
            _jobs(state),
            ("Jobs: 1 active.\n  By type: Mine 1.", "1 jobs"))
        state = _state(jobs={"list": [{"type": "Mine", "id": "7"}],
                             "manager_orders": []})
        self.assertEqual(
            _jobs(state),
            ("Jobs: 1 active.\n  By type: Mine 1.", "1 jobs"))

    def test_accounting_lines_tolerate_malformed_jobs(self):
        # _job_accounting_lines reads the same state dict; its
        # own ``jobs.get("list")`` raised on a non-dict jobs
        # value. A stub store keeps the test off the real Store.
        from dfagent_harness.assembler import _job_accounting_lines

        class _StubStore:
            def take_job_accounting(self, live_types, consume=True):
                return {}

        for _name, jobs in [
                ("non-dict jobs", "not a dict"),
                ("non-list list", {"list": 5}),
                ("non-dict entry", {"list": ["a"]})]:
            with self.subTest(shape=_name):
                self.assertEqual(
                    _job_accounting_lines(_state(jobs=jobs),
                                          store=_StubStore()), [])
class TestRejectedActions(unittest.TestCase):
    """M3 (error surfacing): the previous tick's rejected model
    actions render as REJECTED lines in History — what + why +
    correct form. Fixtures are the live shapes: the S1
    set_farm_crop rejections (design §3 M3: #1 is a Stockpile,
    #2-#4 do not exist, the real plot is #10) and the
    validator's why strings (decision_llm._validate)."""

    def _row(self, tick, decider="llm:deepseek-v4-flash",
             fallback_reason=None, action="queue_job"):
        return {"decision": f"{action} tick {tick}",
                "action": action, "ok": 1, "tick": tick,
                "decider": decider,
                "fallback_reason": fallback_reason}

    def _ev(self, tick, detail, kind="model_action_rejected"):
        return {"at": 0.0, "tick": tick, "kind": kind,
                "detail": detail}

    def _history(self, decisions, model_events, buildings=None):
        state = _state()
        if buildings is not None:
            state["buildings"] = buildings
        snap = assemble(state, store=None, decisions=decisions,
                        model_events=model_events)
        return snap["sections"]["history"]

    def test_s1_wrong_building_names_correct_plot(self):
        # Live S1 shape: set_farm_crop on #1 (a Stockpile)
        # rejected; the fort has exactly one FarmPlot, #10 —
        # the line names it, so the model stops guessing #1-#4.
        buildings = {"summary": [], "list": [
            {"id": 1, "type": "Stockpile"},
            {"id": 5, "type": "Workshop", "subtype": "Still"},
            {"id": 10, "type": "FarmPlot"}]}
        history = self._history(
            [self._row(1000)], [self._ev(
                1000, "set_farm_crop: building bldg_1 is a "
                "Stockpile, not a FarmPlot")],
            buildings=buildings)
        self.assertIn(
            "REJECTED: set_farm_crop — building bldg_1 is a "
            "Stockpile, not a FarmPlot; the FarmPlot is "
            "bldg_10. Use that id.",
            history)

    def test_each_validator_why_gets_its_guidance(self):
        # (action, why, expected tail of the line). Whys that
        # already carry their correct form get nothing added;
        # the ones that only state the problem get the fix.
        cases = [
            ("query",
             "query actions are not available in live play",
             "query actions are not available in live play. "
             "Use a catalog action instead."),
            ("task:breww",
             "unknown composed task 'task:breww' — use a task "
             "from the catalog tasks list",
             "unknown composed task 'task:breww' — use a task "
             "from the catalog tasks list. Use a task name "
             "from the catalog tasks list, e.g. task:brew."),
            ("teleport", "unknown action",
             "unknown action. Use only the catalog actions "
             "listed in the prompt."),
            ("queue_job",
             "unknown parameter(s): frobnicate",
             "unknown parameter(s): frobnicate. Use only the "
             "parameters the catalog lists for this action."),
            ("queue_job",
             "missing required parameter(s): amount",
             "missing required parameter(s): amount. Include "
             "the missing parameter(s) from the catalog entry "
             "for this action."),
            ("designate_dig", "no derived dig site",
             "no derived dig site. Dig only when the Dig "
             "section shows a derived site; propose "
             "designate_dig with no box."),
            ("queue_job",
             "no building bldg_7 exists — use an id from the "
             "snapshot's Buildings section",
             "no building bldg_7 exists — use an id from the "
             "snapshot's Buildings section"),
        ]
        for action, why, tail in cases:
            with self.subTest(action=action, why=why):
                history = self._history(
                    [self._row(1000, action="queue_job")],
                    [self._ev(1000, f"{action}: {why}")])
                self.assertIn(f"REJECTED: {action} — {tail}",
                              history)

    def test_several_plots_point_at_buildings_section(self):
        # Two FarmPlots: no unique correct id, so the line
        # points at the Buildings section instead of guessing.
        buildings = {"summary": [], "list": [
            {"id": 1, "type": "Stockpile"},
            {"id": 10, "type": "FarmPlot"},
            {"id": 11, "type": "FarmPlot"}]}
        history = self._history(
            [self._row(1000)], [self._ev(
                1000, "set_farm_crop: building bldg_1 is a "
                "Stockpile, not a FarmPlot")],
            buildings=buildings)
        self.assertIn(
            "REJECTED: set_farm_crop — building bldg_1 is a "
            "Stockpile, not a FarmPlot — use a FarmPlot id "
            "from the Buildings section.",
            history)

    def test_stale_rejection_renders_no_line(self):
        # The rejection is from an older tick than the latest
        # decision row: the model already moved on, so the
        # line must not nag.
        history = self._history(
            [self._row(1000)],
            [self._ev(900, "query: query actions are not "
                           "available in live play")])
        self.assertNotIn("REJECTED:", history)

    def test_cap_two_lines(self):
        # Three rejections on the previous tick: only the last
        # two render (the design's "last 1-2").
        events = [self._ev(1000, f"act{i}: unknown action")
                  for i in (3, 2, 1)]
        history = self._history([self._row(1000)], events)
        self.assertNotIn("REJECTED: act1", history)
        self.assertIn("REJECTED: act2", history)
        self.assertIn("REJECTED: act3", history)
        self.assertEqual(history.count("REJECTED:"), 2)

    def test_no_rejection_renders_no_line(self):
        history = self._history([self._row(1000)], [])
        self.assertNotIn("REJECTED:", history)
        history = self._history([self._row(1000)], None)
        self.assertNotIn("REJECTED:", history)

    def test_malformed_events_skipped(self):
        # A bad journal row must not kill the tick's snapshot:
        # non-dict rows, a missing kind/detail, a detail with
        # no ": " separator, a non-int tick — all skipped, and
        # the one good row still renders.
        events = [
            "not an event",
            {"kind": "model_action_rejected", "tick": 1000},
            {"kind": "model_action_rejected", "tick": 1000,
             "detail": "no separator here"},
            {"kind": "model_action_rejected", "tick": "1000",
             "detail": "query: query actions are not "
             "available in live play"},
            {"kind": "model_failure", "tick": 1000,
             "detail": "network: boom"},
            self._ev(1000, "query: query actions are not "
                           "available in live play"),
        ]
        self.assertEqual(
            len(assembler.recent_rejected_actions(events, 1000)),
            1)
        history = self._history([self._row(1000)], events)
        self.assertIn("REJECTED: query", history)
        self.assertEqual(history.count("REJECTED:"), 1)
        self.assertEqual(
            assembler.recent_rejected_actions(None, 1000), [])
        self.assertEqual(
            assembler.recent_rejected_actions(events, None), [])
        self.assertEqual(
            assembler.recent_rejected_actions(events, True), [])


class TestFallbackNotice(unittest.TestCase):
    """M4 (error surfacing): when the previous tick fell back
    to the rule engine, the next snapshot's History carries a
    one-line fallback notice — what happened, why, and the
    correct form. Fixtures are the live shapes: the S2
    model_failure event id 1235 (tick 262532, network) and
    the parse-failure detail the design names."""

    def _row(self, tick, decider="rule",
             fallback_reason="network"):
        return {"decision": f"rule brew tick {tick}",
                "action": "queue_job", "ok": 1, "tick": tick,
                "decider": decider,
                "fallback_reason": fallback_reason}

    def _ev(self, tick, detail, kind="model_failure"):
        return {"at": 0.0, "tick": tick, "kind": kind,
                "detail": detail}

    def _history(self, decisions, model_events):
        snap = assemble(_state(), store=None,
                        decisions=decisions,
                        model_events=model_events)
        return snap["sections"]["history"]

    def test_parse_failure_renders_notice(self):
        # The design's example, verbatim: the parse detail is
        # the _ParseFailure message (parse_model_reply).
        history = self._history(
            [self._row(500, fallback_reason="parse_failure")],
            [self._ev(500, "parse_failure: model reply "
                           "'actions' is not a list")])
        self.assertIn(
            "Last tick fell back to the rule engine: your reply "
            "failed to parse (model reply 'actions' is not a "
            "list). Reply with {reasoning, actions} as JSON.",
            history)

    def test_all_actions_invalid_renders_notice(self):
        history = self._history(
            [self._row(500, fallback_reason="all_actions_invalid")],
            [self._ev(500, "all_actions_invalid: 2 proposed, "
                           "all rejected")])
        self.assertIn(
            "Last tick fell back to the rule engine: all of your "
            "proposed actions were rejected (2 proposed, all "
            "rejected). Reply with only catalog actions and "
            "their listed parameters.",
            history)

    def test_live_network_failure_renders_notice(self):
        # Live S2 shape (journal daemon_events id 1235, tick
        # 262532): a transport failure is not the model's
        # fault, so the line says so — the model must not try
        # to "fix" a reply that was never the problem.
        history = self._history(
            [self._row(262532, fallback_reason="network")],
            [self._ev(262532, "network: Remote end closed "
                              "connection without response")])
        self.assertIn(
            "Last tick fell back to the rule engine: the model "
            "call failed (network: Remote end closed connection "
            "without response). Nothing to fix in your reply — "
            "decide normally next tick.",
            history)

    def test_stale_event_renders_class_only(self):
        # The decision row proves the fallback; the event is
        # from an older tick, so no detail is claimed — the
        # class alone still renders.
        history = self._history(
            [self._row(500, fallback_reason="network")],
            [self._ev(400, "network: Remote end closed "
                           "connection without response")])
        self.assertIn(
            "Last tick fell back to the rule engine: the model "
            "call failed (network). Nothing to fix in your "
            "reply — decide normally next tick.",
            history)

    def test_decider_rule_renders_no_notice(self):
        # The rule engine is the configured decider and the
        # model was never attempted: not a failure, no notice.
        history = self._history(
            [self._row(500, fallback_reason="decider_rule")], [])
        self.assertNotIn("Last tick fell back", history)

    def test_safety_net_renders_no_notice(self):
        # A rule guardrail fired alongside a successful model
        # tick: not a model failure, no notice — the latest
        # row's rule decider must not read as a fallback.
        history = self._history(
            [self._row(500, fallback_reason="safety_net")], [])
        self.assertNotIn("Last tick fell back", history)

    def test_llm_row_renders_no_notice(self):
        # The model decided the previous tick: nothing fell
        # back, even with a failure event in the window.
        history = self._history(
            [self._row(500, decider="llm:deepseek-v4-flash",
                       fallback_reason=None)],
            [self._ev(500, "network: Remote end closed "
                           "connection without response")])
        self.assertNotIn("Last tick fell back", history)

    def test_no_decisions_renders_no_notice(self):
        # No decision rows, no previous-tick anchor: the
        # events alone prove nothing about the previous tick.
        history = self._history(
            None,
            [self._ev(500, "parse_failure: model reply "
                           "'actions' is not a list")])
        self.assertNotIn("Last tick fell back", history)
        self.assertNotIn("REJECTED:", history)

    def test_malformed_fallback_never_raises(self):
        self.assertIsNone(
            assembler.previous_tick_fallback(None, None))
        self.assertIsNone(
            assembler.previous_tick_fallback([], []))
        self.assertIsNone(
            assembler.previous_tick_fallback(
                ["not a row"], None))
        self.assertIsNone(
            assembler.previous_tick_fallback(
                [{"decider": "rule"}], None))
        self.assertEqual(
            assembler._fallback_notice_line({}), "")
        self.assertEqual(
            assembler._fallback_notice_line(
                {"error_class": " "}), "")
        self.assertEqual(
            assembler._fallback_notice_line("not a dict"), "")


class TestHistoryShortForm(unittest.TestCase):
    """M9 (error surfacing): when fit() cuts the History
    section, a one-line short form survives — ok/failed
    counts over the same last MAX_HISTORY rows the full
    section shows, plus the most recent failure's outcome.
    The cut order and History's priority (30, lowest) are
    unchanged: the short form IS the cut, not a reprieve."""

    def _rows(self):
        # 2 ok, 1 failed — the design's example shape
        # ("Recent decisions: 2 ok, 1 failed (brew x10 queued
        # 8 of 10)").
        return [
            {"decision": "build a Still", "action": "build_workshop",
             "ok": 1, "tick": 100, "result": "ok"},
            {"decision": "queue brew x5", "action": "queue_job",
             "ok": 1, "tick": 200, "result": "ok"},
            {"decision": "queue brew x10", "action": "queue_job",
             "ok": 0, "tick": 300,
             "result": "expected 10 new brew jobs, got 8"},
        ]

    def _cut_history(self, decisions):
        # A tiny budget forces the History cut (priority 30,
        # cut first); the short form is what survives it.
        snap = assemble(_state(), store=None, decisions=decisions,
                        accountant=TokenAccountant(target=100))
        return snap["sections"]["history"]

    def test_cut_keeps_short_form_with_counts_and_failure(self):
        history = self._cut_history(self._rows())
        self.assertEqual(
            history,
            "Recent decisions: 2 ok, 1 failed "
            "(expected 10 new brew jobs, got 8).")

    def test_cut_short_form_leads_with_verified_alternative(self):
        # Finding #3: under the cut the short form is all the
        # failure memory the model keeps, so its 100-char
        # parenthetical must carry the alternative too.
        rows = [dict(r, ok=1, result="ok") for r in self._rows()]
        rows[2] = {"decision": "build a Mason's workshop",
                   "action": "build_workshop", "ok": 0, "tick": 300,
                   "result": _decision_771_result()}
        self.assertIn("Verified alternative site: (99,105,65)",
                      self._cut_history(rows))

    def test_no_cut_keeps_full_history(self):
        # Under the normal budget the full section renders and
        # no short form appears.
        snap = assemble(_state(), store=None,
                        decisions=self._rows())
        history = snap["sections"]["history"]
        self.assertIn("build a Still: ok", history)
        self.assertIn("queue brew x10: expected 10 new brew "
                      "jobs, got 8", history)
        self.assertNotIn("Recent decisions: 2 ok", history)

    def test_all_ok_has_no_parenthetical(self):
        rows = [dict(r, ok=1, result="ok") for r in self._rows()]
        self.assertEqual(self._cut_history(rows),
                         "Recent decisions: 3 ok, 0 failed.")

    def test_no_decisions_short_form(self):
        self.assertEqual(self._cut_history([]),
                         "Recent decisions: none recorded.")
        self.assertEqual(self._cut_history(None),
                         "Recent decisions: none recorded.")

    def test_flag_only_failure_has_no_parenthetical(self):
        # A failed row with no outcome text renders just
        # "failed" — a parenthetical of "(failed)" says
        # nothing, so it is skipped.
        rows = [dict(r, ok=1, result="ok") for r in self._rows()]
        rows[2] = {"decision": "build a farm plot",
                   "action": "build_farm_plot", "ok": 0,
                   "tick": 300}
        self.assertEqual(self._cut_history(rows),
                         "Recent decisions: 2 ok, 1 failed.")

    def test_short_form_never_raises(self):
        self.assertEqual(
            assembler._history_short_form("not a list"),
            "Recent decisions: none recorded.")
        self.assertEqual(
            assembler._history_short_form(["not a row"]),
            "Recent decisions: none recorded.")


class TestDigRewriteNote(unittest.TestCase):
    """M10 (error surfacing): when the previous tick's dig
    was re-sited, the Dig section gains a one-line note
    naming the derived site — what happened, why, and the
    correct form. The note appears on a rewrite tick and not
    otherwise. Fixture site is the design's decision 416
    precedent: the derived single down-stair at (92,94,54)."""

    DIG_SITE = {"stairs": [92, 94, 54],
                "room": [89, 91, 53, 95, 97, 53],
                "surface_z": 54, "stage": "stairs"}

    def _row(self, tick):
        return {"decision": "dig", "action": "designate_dig",
                "ok": 1, "tick": tick}

    def _ev(self, tick, detail, kind="dig_rewritten"):
        return {"at": 0.0, "tick": tick, "kind": kind,
                "detail": detail}

    def _dig(self, decisions, model_events):
        snap = assemble(_state(), store=None,
                        decisions=decisions,
                        dig_site=self.DIG_SITE,
                        model_events=model_events)
        return snap["sections"]["dig"]

    def test_rewrite_tick_names_derived_site(self):
        dig = self._dig(
            [self._row(1000)],
            [self._ev(1000, "designate_dig re-sited to (92,94,54) "
                            "(down-stair)")])
        self.assertIn("down-stair at (92,94,54)", dig)
        self.assertIn(
            "Your dig was re-sited to the derived site (92,94,54) "
            "(down-stair) — the harness owns the dig plan; "
            "propose designate_dig with no box and read the Dig "
            "section.",
            dig)

    def test_room_box_site_renders_as_range(self):
        dig = self._dig(
            [self._row(1000)],
            [self._ev(1000, "designate_dig re-sited to "
                            "(94..100, 94..100, z174) (dig)")])
        self.assertIn(
            "re-sited to the derived site "
            "(94..100, 94..100, z174) (dig)",
            dig)

    def test_stale_rewrite_renders_no_note(self):
        dig = self._dig(
            [self._row(1000)],
            [self._ev(900, "designate_dig re-sited to (92,94,54) "
                           "(down-stair)")])
        self.assertNotIn("re-sited", dig)

    def test_no_rewrite_renders_no_note(self):
        dig = self._dig([self._row(1000)], [])
        self.assertNotIn("re-sited", dig)
        dig = self._dig([self._row(1000)], None)
        self.assertNotIn("re-sited", dig)

    def test_malformed_events_skipped(self):
        # A bad journal row must not kill the tick's snapshot:
        # non-dict rows, a missing kind/detail, a detail with
        # no " re-sited to " separator, a site with no mode,
        # a non-int tick — all skipped, and the one good row
        # still renders.
        events = [
            "not an event",
            {"kind": "dig_rewritten", "tick": 1000},
            {"kind": "dig_rewritten", "tick": 1000,
             "detail": "no separator here"},
            {"kind": "dig_rewritten", "tick": 1000,
             "detail": "designate_dig re-sited to (92,94,54)"},
            {"kind": "dig_rewritten", "tick": "1000",
             "detail": "designate_dig re-sited to (92,94,54) "
                       "(down-stair)"},
            {"kind": "model_action_rejected", "tick": 1000,
             "detail": "query: query actions are not available "
                       "in live play"},
            self._ev(1000, "designate_dig re-sited to (92,94,54) "
                           "(down-stair)"),
        ]
        self.assertEqual(
            assembler.previous_tick_dig_rewrite(events, 1000),
            {"action": "designate_dig", "site": "(92,94,54)",
             "mode": "down-stair", "tick": 1000})
        dig = self._dig([self._row(1000)], events)
        self.assertEqual(dig.count("re-sited"), 1)
        self.assertIsNone(
            assembler.previous_tick_dig_rewrite(None, 1000))
        self.assertIsNone(
            assembler.previous_tick_dig_rewrite(events, None))
        self.assertIsNone(
            assembler.previous_tick_dig_rewrite(events, True))
        self.assertEqual(assembler._dig_rewrite_line({}), "")
        self.assertEqual(
            assembler._dig_rewrite_line("not a dict"), "")


class TestSuppressedSection(unittest.TestCase):
    """Part (b) v1 Suppressed line (design §6.4, U-7): the
    snapshot names the suppressed (type, workshop, reaction)
    triple, the cause, the site, what NOT to do, and how to
    undo it — and a suppressed job is never counted in the
    "Stuck jobs: N" total. Fixture values are the live S1
    ones (design §2): brew jobs 4560–4564 at Still #5, 3305
    ticks, Rîsen idle with BREWER."""

    def _brew_suppressed(self, job_id, pending=3305):
        return {"job_id": job_id, "job_type": "CustomReaction",
                "reaction": "BREW_DRINK_FROM_PLANT",
                "cause": "not_taken", "workshop": "Still",
                "building_id": 5,
                "first_suppressed_tick": 302453,
                "pending_ticks_at_suppression": pending}

    def _brew_stuck(self, job_id, pending=3305):
        return {"job_id": job_id, "job_type": "CustomReaction",
                "reaction": "BREW_DRINK_FROM_PLANT",
                "cause": "not_taken",
                "detail": f"Job {job_id} (CustomReaction) has sat "
                          f"unassigned for {pending} ticks.",
                "suggestion": "Check the site is reachable.",
                "pending_ticks": pending, "checks": []}

    def test_suppressed_line_names_triple_cause_site(self):
        from dfagent_harness.assembler import _stuck_jobs
        suppressed = [self._brew_suppressed(4560 + i)
                      for i in range(3)]
        text, short = _stuck_jobs([], _state(), suppressed=suppressed)
        self.assertIn(
            "Suppressed (harness): 3 CustomReaction / "
            "BREW_DRINK_FROM_PLANT jobs at Still bldg_5 (not_taken)",
            text)
        self.assertIn("do not re-queue brews at Still bldg_5", text)
        self.assertIn("Resume with resume_job", text)
        self.assertEqual(short, "0 stuck, 3 suppressed")

    def test_job_in_both_inputs_renders_once_suppressed(self):
        # U-7: the diagnoser hands stuck_now() the suppressed
        # set, but a caller passing both unfiltered must still
        # render the job once, under Suppressed — never in the
        # stuck total.
        from dfagent_harness.assembler import _stuck_jobs
        stuck = [self._brew_stuck(4560), self._brew_stuck(4561)]
        suppressed = [self._brew_suppressed(4560)]
        text, short = _stuck_jobs(stuck, _state(),
                                  suppressed=suppressed)
        self.assertIn("Stuck jobs: 1 stuck across 1 type(s)", text)
        self.assertIn("CustomReaction / BREW_DRINK_FROM_PLANT: "
                      "1 stuck", text)
        self.assertIn(
            "Suppressed (harness): 1 CustomReaction / "
            "BREW_DRINK_FROM_PLANT jobs at Still bldg_5", text)
        self.assertEqual(short, "1 stuck, 1 suppressed")

    def test_no_suppressed_renders_no_line(self):
        from dfagent_harness.assembler import _stuck_jobs
        text, short = _stuck_jobs([], _state(), suppressed=[])
        self.assertNotIn("Suppressed", text)
        self.assertEqual(short, "0 stuck")
        text, short = _stuck_jobs([], _state(), suppressed=None)
        self.assertNotIn("Suppressed", text)
        self.assertEqual(short, "0 stuck")

    def test_unknown_site_renders_without_at_clause(self):
        from dfagent_harness.assembler import _stuck_jobs
        row = self._brew_suppressed(4560)
        del row["workshop"]
        del row["building_id"]
        text, _short = _stuck_jobs([], _state(), suppressed=[row])
        self.assertIn(
            "Suppressed (harness): 1 CustomReaction / "
            "BREW_DRINK_FROM_PLANT jobs (not_taken)", text)
        self.assertIn("do not re-queue brews until the site is "
                      "reachable", text)

    def test_malformed_suppressed_rows_degrade(self):
        from dfagent_harness.assembler import _stuck_jobs
        text, short = _stuck_jobs(
            [], _state(),
            suppressed=["not a dict",
                        {"job_id": 4560},
                        {"job_id": "4560",
                         "job_type": "CustomReaction",
                         "reaction": "BREW_DRINK_FROM_PLANT",
                         "cause": "not_taken",
                         "workshop": "Still",
                         "building_id": "five"}])
        # Two dict rows (one bare, one with a string id and a
        # string building id): both render, the bare one as "?".
        self.assertIn("Suppressed (harness): 1 ? jobs", text)
        self.assertIn(
            "Suppressed (harness): 1 CustomReaction / "
            "BREW_DRINK_FROM_PLANT jobs at Still (not_taken)",
            text)
        self.assertEqual(short, "0 stuck, 2 suppressed")

    def test_groups_capped_with_more_line(self):
        from dfagent_harness.assembler import _stuck_jobs
        suppressed = []
        for i in range(6):
            row = self._brew_suppressed(4560 + i)
            row["reaction"] = f"BREW_{i}"
            suppressed.append(row)
        text, short = _stuck_jobs([], _state(),
                                  suppressed=suppressed)
        self.assertIn("BREW_0 jobs", text)
        self.assertIn("BREW_4 jobs", text)
        self.assertNotIn("BREW_5 jobs", text)
        self.assertIn("1 more suppressed group(s) (1 jobs)", text)
        self.assertEqual(short, "0 stuck, 6 suppressed")

    def test_assemble_includes_suppressed_section(self):
        suppressed = [self._brew_suppressed(4560 + i)
                      for i in range(3)]
        snap = assemble(_state(), stuck=[], suppressed=suppressed)
        self.assertIn(
            "Suppressed (harness): 3 CustomReaction / "
            "BREW_DRINK_FROM_PLANT jobs at Still bldg_5",
            snap["sections"]["stuck"])
        snap = assemble(_state(), stuck=[])
        self.assertNotIn("Suppressed", snap["sections"]["stuck"])


class TestSectionGuard(unittest.TestCase):
    """assemble() general section guard (assemble-section-guard
    track, 2026-12-03): any section builder raising degrades
    that section to its unavailable line — named as such, never
    a silent empty section and never invented content — while
    the rest of the snapshot still assembles. The jobs-hardening
    track proved the gap: with a Still in the fort and low
    drink, assemble() crashed in build_attention →
    requirements_for_state → queued_count (TypeError) even
    after _jobs was hardened; the events-hardening track noted
    the events readers were hardened but assemble() itself was
    not. This is the backstop: one section's raise degrades to
    that section, never the tick. The failure rides the
    snapshot's section_errors (the daemon journals each entry
    as snapshot_error), and a degraded section keeps its
    priority slot and cut order."""

    # (section name, module attribute to break, display label).
    BUILDERS = [
        ("attention", "build_attention", "Attention"),
        ("header", "_header", "Header"),
        ("goals", "_goals", "Goals"),
        ("status", "_status", "Status"),
        ("stocks", "_stocks", "Stocks"),
        ("kitchen", "_kitchen", "Kitchen"),
        ("materials", "_materials", "Materials"),
        ("units", "_units", "Units"),
        ("entities", "_entities", "Entities"),
        ("buildings", "_buildings", "Buildings"),
        ("dig", "_dig", "Dig"),
        ("jobs", "_jobs", "Jobs"),
        ("stuck", "_stuck_jobs", "Stuck jobs"),
        ("blocked", "_blocked", "Blocked"),
        ("workqueue", "_work_queue", "Work queue"),
        ("reports", "_reports", "Reports"),
        ("areas", "_areas", "Areas"),
        ("placement", "_placement", "Placement"),
        ("trade", "_trade", "Trade"),
        ("military", "_military", "Military"),
        ("levers", "_levers", "Levers"),
        ("events", "_events", "Events"),
        ("history", "_history", "History"),
    ]

    def test_raising_builder_degrades_only_that_section(self):
        healthy = assemble(_state())
        self.assertEqual(healthy["section_errors"], [])
        for name, target, display in self.BUILDERS:
            with self.subTest(section=name):
                with mock.patch.object(
                        assembler, target,
                        side_effect=RuntimeError("boom")):
                    snap = assemble(_state())
                self.assertEqual(
                    snap["sections"][name],
                    f"{display}: unavailable (section failed to "
                    f"render: RuntimeError: boom).")
                self.assertEqual(
                    snap["section_errors"],
                    [{"section": name,
                      "error": "RuntimeError: boom"}])
                # Every other section is byte-identical to the
                # healthy snapshot: the guard changes nothing
                # but the degraded section. (The suggestion rides
                # the attention items, but suggest() falls back
                # to the same state-derived no-still default when
                # attention is blind, so it is identical too.)
                for other, text in healthy["sections"].items():
                    if other == name:
                        continue
                    self.assertEqual(snap["sections"][other], text)
                # The degraded section keeps its priority slot:
                # the section order is unchanged.
                self.assertEqual(list(snap["sections"]),
                                 list(healthy["sections"]))

    def test_raising_suggest_degrades_to_no_suggestion(self):
        healthy = assemble(_state())
        self.assertIn("suggestion", healthy["sections"])
        with mock.patch.object(
                assembler, "suggest",
                side_effect=RuntimeError("boom")):
            snap = assemble(_state())
        self.assertIsNone(snap["suggestion"])
        self.assertNotIn("suggestion", snap["sections"])
        self.assertEqual(
            snap["section_errors"],
            [{"section": "suggestion",
              "error": "RuntimeError: boom"}])
        for other, text in healthy["sections"].items():
            if other == "suggestion":
                continue
            self.assertEqual(snap["sections"][other], text)

    def test_malformed_collect_degrades_sections_not_snapshot(self):
        # No mocks: a buildings list the collect never produces
        # (an int, not a list) breaks every builder that reads
        # it — materials, buildings, jobs, and the suggestion
        # (which checks for a Still) — and the snapshot still
        # assembles with those four unavailable and the rest
        # intact.
        snap = assemble(_state(buildings={"list": 5}))
        self.assertEqual(
            {e["section"] for e in snap["section_errors"]},
            {"materials", "buildings", "jobs", "suggestion"})
        for name, display in (("materials", "Materials"),
                              ("buildings", "Buildings"),
                              ("jobs", "Jobs")):
            self.assertEqual(
                snap["sections"][name],
                f"{display}: unavailable (section failed to "
                f"render: TypeError: 'int' object is not "
                f"iterable).")
        self.assertIsNone(snap["suggestion"])
        self.assertIn("Stocks: drink 9",
                      snap["sections"]["stocks"])
        self.assertIn("Attention (most urgent first):",
                      snap["sections"]["attention"])

    def test_malformed_citizens_degrades_two_sections(self):
        # A citizens value that is not a list breaks the status
        # and units builders — both iterate it — and the snapshot
        # still assembles. Attention no longer degrades on this
        # shape: the events per-value coercion reads a non-list
        # citizens as empty, so it renders (with no citizens)
        # instead of raising.
        snap = assemble(_state(units={"citizens": 5,
                                      "hostiles": []}))
        self.assertEqual(
            {e["section"] for e in snap["section_errors"]},
            {"status", "units"})
        self.assertIn("Attention (most urgent first):",
                      snap["sections"]["attention"])
        self.assertIn("Stocks: drink 9",
                      snap["sections"]["stocks"])
        self.assertIn("Jobs: 2 active",
                      snap["sections"]["jobs"])

    def test_cut_falls_back_to_first_line_when_compaction_raises(self):
        # A builder that raises only under the token cap — the
        # cut re-renders the section, so the guard must cover
        # the cut too, or the snapshot dies in fit() after every
        # section built fine. A tiny accountant forces cuts.
        healthy = assemble(_state())
        reports_first = healthy["sections"]["reports"].split(
            "\n")[0]
        with mock.patch.object(
                assembler, "_reports_trimmed",
                side_effect=RuntimeError("boom")):
            snap = assemble(
                _state(),
                accountant=TokenAccountant(target=100))
        self.assertEqual(snap["sections"]["reports"], reports_first)
        self.assertEqual(snap["section_errors"], [])
        self.assertTrue(any(c.startswith("compacted reports")
                            for c in snap["cuts"]))

    def test_cut_of_degraded_section_falls_back_to_unavailable(self):
        # The degraded section's cut re-invokes its builder —
        # which raises again — so the cut must fall back to the
        # unavailable line itself, never raise out of fit().
        with mock.patch.object(
                assembler, "_stocks",
                side_effect=RuntimeError("boom")):
            snap = assemble(
                _state(),
                accountant=TokenAccountant(target=100))
        self.assertEqual(
            snap["sections"]["stocks"],
            "Stocks: unavailable (section failed to render: "
            "RuntimeError: boom).")
        self.assertEqual(
            snap["section_errors"],
            [{"section": "stocks", "error": "RuntimeError: boom"}])


class TestOpportunities(unittest.TestCase):
    """The Opportunities section (gap R3-P2-3): 2-3 unambiguous
    kinds, fail-open, every opportunity checkable from the
    snapshot's own numbers."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _brew_stocks(self, **over):
        stocks = {
            "drink_units": 9, "food_units": 25,
            "wood_units": 211, "stone_units": 500,
            "seeds_units": 10, "barrels": 5,
            "empty_barrels": 2, "brewable_stacks": 3,
            "food_stacks": 4,
            "by_material": [
                {"material": "plump helmet", "units": 57,
                 "type": "PLANT", "brewable": True},
                {"material": "wood", "units": 211},
                {"material": "stone", "units": 500}],
        }
        stocks.update(over)
        return stocks

    def _workshop(self, subtype, bid, stage=3):
        return {"id": bid, "type": "Workshop",
                "subtype": subtype, "construction_stage": stage,
                "center": [97, 97, 175],
                "x1": 96, "y1": 96, "z": 175}

    def _buildings(self, *workshops):
        return {"summary": [{"type": "Workshop",
                             "count": len(workshops)}],
                "list": list(workshops)}

    def _survey(self, **over):
        survey = {
            "mineral_veins": [
                {"name": "mineral vein (unidentified)",
                 "tiles": 120, "reachable": True,
                 "nearest": {"pos": [85, 90, 170],
                             "distance_tiles": 12,
                             "direction": "north"}}],
            # The real build_survey carries the summary lines
            # the Areas section renders; the fixture carries
            # the same lines so the vein's checkability holds.
            "summary": [
                "Nearest water: none found on the map.",
                "Nearest mineral vein (ore unidentified): 120 "
                "mineral tiles at (85, 90, z170), 12 tiles "
                "away — north. reachable — a vein block "
                "touches open ground, it can be mined from "
                "the surface.",
                "Magma: none found."],
            "derived_at_tick": 72000}
        survey.update(over)
        return survey

    def _snap(self, state, survey=None, areas=None):
        return assemble(state, store=self.store,
                        detector=_Detector(), survey=survey,
                        areas=areas)

    def test_empty_state(self):
        snap = self._snap(_state())
        self.assertEqual(
            snap["sections"]["opportunities"],
            "Opportunities: none identified.")

    def test_brew_renders_and_is_checkable(self):
        state = _state(
            stocks=self._brew_stocks(),
            buildings=self._buildings(
                self._workshop("Still", 10),
                self._workshop("Kitchen", 9)))
        snap = self._snap(state)
        opp = snap["sections"]["opportunities"]
        self.assertIn(
            "Brewable plants: 3 stack(s) (57 plants) in stock, "
            "Still bldg_10 has no brew queued.", opp)
        # The numbers the line cites are printed by the same
        # snapshot's own sections: Stocks (plants + stacks +
        # barrels), Buildings (the Still), Jobs (no brew queued).
        self.assertIn("brewable plants 3 stacks "
                      "(57 plants; 1 stack = 1 brew)",
                      snap["sections"]["stocks"])
        # 3 stacks, 2 empty barrels, none queued: 2 more brews.
        self.assertIn("2 more brews possible (fort-wide)",
                      snap["sections"]["stocks"])
        self.assertIn("empty barrels 2",
                      snap["sections"]["stocks"])
        self.assertIn("Still bldg_10",
                      snap["sections"]["buildings"])
        self.assertNotIn("brew",
                         snap["sections"]["jobs"])

    def test_brew_not_when_queued(self):
        state = _state(
            stocks=self._brew_stocks(),
            buildings=self._buildings(
                self._workshop("Still", 10)),
            jobs={"list": [
                {"type": "CustomReaction", "id": 5,
                 "job_type": 211,
                 "reaction": "BREW_DRINK_FROM_PLANT"}],
                "manager_orders": []})
        snap = self._snap(state)
        self.assertNotIn("Brewable plants",
                         snap["sections"]["opportunities"])

    def test_brew_not_without_still(self):
        state = _state(
            stocks=self._brew_stocks(),
            buildings=self._buildings(
                self._workshop("Kitchen", 9)))
        snap = self._snap(state)
        self.assertNotIn("Brewable plants",
                         snap["sections"]["opportunities"])

    def test_brew_not_when_still_under_construction(self):
        state = _state(
            stocks=self._brew_stocks(),
            buildings=self._buildings(
                self._workshop("Still", 10, stage=1)))
        snap = self._snap(state)
        self.assertNotIn("Brewable plants",
                         snap["sections"]["opportunities"])

    def test_brew_not_without_stack_count(self):
        # An old collect without brewable_stacks reads as
        # unknown, never as zero brews waiting: no line.
        stocks = self._brew_stocks()
        del stocks["brewable_stacks"]
        state = _state(
            stocks=stocks,
            buildings=self._buildings(
                self._workshop("Still", 10)))
        snap = self._snap(state)
        self.assertNotIn("Brewable plants",
                         snap["sections"]["opportunities"])

    def test_brew_not_without_empty_barrel(self):
        state = _state(
            stocks=self._brew_stocks(empty_barrels=0),
            buildings=self._buildings(
                self._workshop("Still", 10)))
        snap = self._snap(state)
        self.assertNotIn("Brewable plants",
                         snap["sections"]["opportunities"])

    def test_cook_renders(self):
        state = _state(
            stocks=self._brew_stocks(),
            buildings=self._buildings(
                self._workshop("Kitchen", 9)))
        snap = self._snap(state)
        self.assertIn(
            "Cookable food stacks: 4 in stock, Kitchen "
            "bldg_9 has no "
            "cook queued.", snap["sections"]["opportunities"])

    def test_cook_not_when_queued(self):
        state = _state(
            stocks=self._brew_stocks(),
            buildings=self._buildings(
                self._workshop("Kitchen", 9)),
            jobs={"list": [
                {"type": "PrepareMeal", "id": 6,
                 "job_type": 115}],
                "manager_orders": []})
        snap = self._snap(state)
        self.assertNotIn("Cookable food stacks",
                         snap["sections"]["opportunities"])

    def test_cook_with_one_stack(self):
        # One meal needs 1 raw food stack (live 2026-12-04),
        # so a single raw stack is a cook opportunity.
        state = _state(
            stocks=self._brew_stocks(raw_food_stacks=1),
            buildings=self._buildings(
                self._workshop("Kitchen", 9)))
        snap = self._snap(state)
        self.assertIn("Cookable food stacks",
                      snap["sections"]["opportunities"])

    def test_cook_not_when_only_meals(self):
        # food_stacks counts prepared meals: 4 food stacks with
        # 0 raw food stacks is no cook opportunity.
        state = _state(
            stocks=self._brew_stocks(raw_food_stacks=0),
            buildings=self._buildings(
                self._workshop("Kitchen", 9)))
        snap = self._snap(state)
        self.assertNotIn("Cookable food stacks",
                         snap["sections"]["opportunities"])

    def test_cook_not_without_kitchen(self):
        state = _state(
            stocks=self._brew_stocks(),
            buildings=self._buildings(
                self._workshop("Still", 10)))
        snap = self._snap(state)
        self.assertNotIn("Cookable food stacks",
                         snap["sections"]["opportunities"])

    def test_vein_renders_and_is_checkable(self):
        areas = [{"name": "Fort", "kind": "fort",
                  "bbox": {"x0": 90, "x1": 105, "y0": 90,
                           "y1": 105, "z0": 170, "z1": 175}}]
        snap = self._snap(_state(), survey=self._survey(),
                          areas=areas)
        opp = snap["sections"]["opportunities"]
        self.assertIn(
            "Mineral vein: 120 mineral tiles at (85, 90, "
            "z170), 12 tiles away, reachable from the "
            "surface.", opp)
        # The Areas section's survey summary names the same
        # vein with the same tiles, position, and distance.
        self.assertIn("120 mineral tiles",
                      snap["sections"]["areas"])
        self.assertIn("(85, 90, z170)",
                      snap["sections"]["areas"])

    def test_vein_not_when_unreachable(self):
        survey = self._survey(mineral_veins=[
            {"name": "mineral vein (unidentified)",
             "tiles": 120, "reachable": False,
             "nearest": {"pos": [85, 90, 170],
                         "distance_tiles": 12,
                         "direction": "north"}}])
        snap = self._snap(_state(), survey=survey)
        self.assertNotIn("Mineral vein",
                         snap["sections"]["opportunities"])

    def test_vein_not_when_stale(self):
        survey = self._survey(
            derived_at_tick=72000 - SEASON_TICKS - 1)
        snap = self._snap(_state(), survey=survey)
        self.assertNotIn("Mineral vein",
                         snap["sections"]["opportunities"])

    def test_all_three_kinds_cap_at_three(self):
        state = _state(
            stocks=self._brew_stocks(),
            buildings=self._buildings(
                self._workshop("Still", 10),
                self._workshop("Kitchen", 9)))
        snap = self._snap(state, survey=self._survey())
        opp = snap["sections"]["opportunities"]
        self.assertTrue(opp.startswith("Opportunities (3):"), opp)
        self.assertEqual(opp.count("\n  - "), 3)

    def test_compact_form_is_one_line(self):
        state = _state(
            stocks=self._brew_stocks(),
            buildings=self._buildings(
                self._workshop("Still", 10),
                self._workshop("Kitchen", 9)))
        compact = _opportunities_compact(
            state, self._survey(), 72000)
        self.assertNotIn("\n", compact)
        self.assertIn("brewable plants 3 stacks", compact)
        self.assertIn("cookable food stacks 4", compact)
        self.assertIn("mineral vein 120 tiles", compact)
        self.assertEqual(
            _opportunities_compact(_state(), None, 72000),
            "Opportunities: none identified.")

    def test_malformed_inputs_never_raise(self):
        # Non-dict survey, malformed survey/stocks/buildings/
        # jobs: the section renders (empty or partial), never a
        # raise out of assemble(), and never an "unavailable"
        # degradation for the section itself.
        base = _state(
            stocks=self._brew_stocks(),
            buildings=self._buildings(
                self._workshop("Still", 10),
                self._workshop("Kitchen", 9)))
        cases = [
            ("survey str", "not a dict", None),
            ("survey veins str", {"mineral_veins": "x"}, None),
            ("survey vein malformed",
             {"mineral_veins": [{"reachable": "yes",
                                 "tiles": "120",
                                 "nearest": "x"}]}, None),
            ("survey None", None, None),
            ("stocks str", None, {"stocks": "bad"}),
            ("stocks missing", None, {"stocks": None}),
            ("buildings str", None, {"buildings": "bad"}),
            ("buildings list str", None,
             {"buildings": {"list": "bad"}}),
            ("jobs entry str", None,
             {"jobs": {"list": ["not a dict"]}}),
        ]
        for name, survey, over in cases:
            with self.subTest(name=name):
                state = dict(base)
                if over:
                    state.update(over)
                    if "stocks" in over and over["stocks"] is None:
                        del state["stocks"]
                snap = self._snap(state, survey=survey)
                self.assertIn("opportunities", snap["sections"])
                self.assertNotIn(
                    "unavailable",
                    snap["sections"]["opportunities"])
                self.assertNotIn(
                    "opportunities",
                    [e["section"]
                     for e in snap["section_errors"]])

    def test_diffed_unchanged(self):
        state = _state(
            stocks=self._brew_stocks(),
            buildings=self._buildings(
                self._workshop("Still", 10),
                self._workshop("Kitchen", 9)))
        self._snap(state, survey=self._survey())
        snap = self._snap(state, survey=self._survey())
        self.assertEqual(
            snap["sections"]["opportunities"],
            "opportunities: unchanged (3 opportunities).")


if __name__ == "__main__":
    unittest.main()
