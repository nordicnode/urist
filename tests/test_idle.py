"""Offline tests for idle hands + breaking-dwarf meeting area
(idle.py) and the breaking-dwarf interventions.

No game needed. Live grounding: S2 Mörulethad, 2026-12-03
~18:36 PT — 22 of 25 dwarves idle on 334-05-24/25, 21 on
05-26, drink 105, food 80s, citizens 25; Fikod Mistêmseng
raving at breaking point since the 9th of Hematite. Labor
tokens verified against
tests/fixtures/runtime-enums-0.47.05-r8.json (HERBALIST,
PLANT, MINE, COOK, STONE_CRAFT, FISH, HUNT, BREWER).
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import idle  # noqa: E402
from dfagent_harness.stress import (  # noqa: E402
    breaking_dwarf_item,
    has_meeting_area,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _citizen(cid, idle=True, category=3, labors=(),
             profession="Peasant", needs=None, mood=None,
             mood_name="none"):
    c = {"id": cid, "name": f"Dwarf {cid}",
         "profession": profession, "idle": idle,
         "pos": [90 + cid, 90, 175],
         "stress": {"level": 0, "category": category},
         "labors": list(labors)}
    if needs is not None:
        c["needs"] = needs
    if mood is not None:
        c["mood"] = mood
    c["mood_name"] = mood_name
    return c


def _summary(citizens, jobs=None, buildings=None, stone=0,
             wood=0, food_stacks=0, brewable_stacks=None,
             ghosts=None):
    s = {"citizen_list": citizens,
         "jobs": jobs if jobs is not None else [],
         "buildings": buildings if buildings is not None else [],
         "stone": stone, "wood": wood,
         "food_stacks": food_stacks,
         "ghosts": ghosts if ghosts is not None else []}
    if brewable_stacks is not None:
        s["brewable_stacks"] = brewable_stacks
    return s


def _workshop(bid, subtype, stage=3, x1=90, y1=90):
    return {"id": bid, "type": "Workshop", "subtype": subtype,
            "x1": x1, "y1": y1, "x2": x1 + 2, "y2": y1 + 2,
            "z": 174, "construction_stage": stage}


class TestPinnedEnums(unittest.TestCase):
    def test_job_labors_are_real_tokens(self):
        enums = json.loads(
            (FIXTURES / "runtime-enums-0.47.05-r8.json").read_text())
        labors = enums["unit_labors"]
        job_types = enums["job_types"]
        for labor in idle.JOB_LABORS.values():
            self.assertIn(labor, labors, labor)
        for jtype in idle.JOB_LABORS:
            self.assertIn(jtype, job_types, jtype)
        self.assertIn("BREWER", labors)
        self.assertIn("CustomReaction", job_types)


class TestMassIdleness(unittest.TestCase):
    def test_fires_at_s2_shape(self):
        citizens = [_citizen(i, idle=True) for i in range(22)]
        citizens += [_citizen(100 + i, idle=False)
                     for i in range(3)]
        got = idle.mass_idleness(citizens)
        self.assertEqual(got, {"idle": 22, "adults": 25})

    def test_below_count_stays_silent(self):
        citizens = [_citizen(i, idle=True) for i in range(4)]
        citizens += [_citizen(100 + i, idle=False)
                     for i in range(3)]
        self.assertIsNone(idle.mass_idleness(citizens))

    def test_below_fraction_stays_silent(self):
        citizens = [_citizen(i, idle=True) for i in range(5)]
        citizens += [_citizen(100 + i, idle=False)
                     for i in range(6)]
        self.assertIsNone(idle.mass_idleness(citizens))

    def test_children_babies_breaking_insane_not_counted(self):
        # 5 idle workable adults + 4 idle children + 1 idle
        # breaking + 1 idle raving = 5 idle adults of 6
        # workable adults (one more working) — fires on the 5,
        # and the unworkable never inflate either number.
        citizens = [_citizen(i, idle=True) for i in range(5)]
        citizens.append(_citizen(100, idle=False))
        citizens.append(_citizen(200, idle=True,
                                 profession="Dwarven Child"))
        citizens.append(_citizen(201, idle=True,
                                 profession="Dwarven Baby"))
        citizens.append(_citizen(202, idle=True, category=0))
        citizens.append(_citizen(203, idle=True, mood=6,
                                 mood_name="Raving"))
        self.assertEqual(idle.mass_idleness(citizens),
                         {"idle": 5, "adults": 6})

    def test_malformed_never_raises(self):
        for bad in (None, "x", 5, {}, [None, "x", {}],
                    [_citizen(1, idle=True)] * 4 + [None]):
            with self.subTest(bad=repr(bad)[:40]):
                self.assertIsNone(idle.mass_idleness(bad))

    def test_unknown_stress_reads_as_breaking(self):
        # A citizen with no stress dict is not workable (fail
        # closed) — 5 idle with known stress + 1 idle without
        # still fires, on the 5 alone.
        citizens = [_citizen(i, idle=True) for i in range(5)]
        citizens.append(_citizen(100, idle=False))
        no_stress = _citizen(200, idle=True)
        del no_stress["stress"]
        citizens.append(no_stress)
        self.assertEqual(idle.mass_idleness(citizens),
                         {"idle": 5, "adults": 6})


class TestWaitingWork(unittest.TestCase):
    def test_queued_by_type_excludes_personal_jobs(self):
        jobs = [{"type": "GatherPlants", "id": 1},
                {"type": "GatherPlants", "id": 2},
                {"type": "Sleep", "id": 3},
                {"type": "Eat", "id": 4},
                {"type": "Drink2", "id": 5},
                {"type": "PrepareMeal", "id": 6}]
        work = idle.waiting_work(_summary([], jobs=jobs))
        self.assertEqual(work["queued"],
                         {"GatherPlants": 2, "PrepareMeal": 1})
        self.assertEqual(work["brew_at_still"], 0)

    def test_brew_counts_only_inside_still_rect(self):
        still = _workshop(8, "Still")
        jobs = [{"type": "CustomReaction", "id": 1,
                 "pos": [91, 91, 174]},
                {"type": "CustomReaction", "id": 2,
                 "pos": [50, 50, 174]}]
        work = idle.waiting_work(
            _summary([], jobs=jobs, buildings=[still]))
        self.assertEqual(work["brew_at_still"], 1)
        # The out-of-still CustomReaction is still queued work,
        # just not a brew.
        self.assertEqual(work["queued"], {"CustomReaction": 2})

    def test_idle_workshops_and_fallow_plots(self):
        buildings = [
            _workshop(8, "Still"),
            _workshop(9, "Kitchen", stage=0),
            {"id": 10, "type": "FarmPlot", "x1": 80, "y1": 80,
             "x2": 82, "y2": 82, "z": 174},
            {"id": 11, "type": "FarmPlot", "x1": 84, "y1": 80,
             "x2": 86, "y2": 82, "z": 174, "crop": "PLUMP_HELMET"},
        ]
        jobs = [{"type": "CustomReaction", "id": 1,
                 "pos": [91, 91, 174]}]
        work = idle.waiting_work(
            _summary([], jobs=jobs, buildings=buildings))
        # The Still has a brew queued, so it is not idle; the
        # stage-0 Kitchen is under construction, not built.
        self.assertEqual(work["idle_workshops"], [])
        self.assertEqual(work["fallow_plots"], 1)

    def test_idle_workshop_listed_when_nothing_queued(self):
        buildings = [_workshop(12, "Craftsdwarfs")]
        work = idle.waiting_work(_summary([], buildings=buildings))
        self.assertEqual(work["idle_workshops"],
                         [{"id": 12, "subtype": "Craftsdwarfs"}])

    def test_malformed_never_raises(self):
        for bad in (None, "x", {}, {"jobs": "x"},
                    {"jobs": [None, {"type": 5}]},
                    {"buildings": "x"},
                    {"buildings": [{"type": "Workshop"}]}):
            with self.subTest(bad=repr(bad)[:40]):
                work = idle.waiting_work(bad)
                self.assertEqual(work["queued"], {})
                self.assertEqual(work["idle_workshops"], [])


class TestDescribeMassIdleness(unittest.TestCase):
    def _idle_summary(self, **kw):
        citizens = [_citizen(i, idle=True) for i in range(6)]
        citizens.append(_citizen(100, idle=False))
        return _summary(citizens, **kw)

    def test_names_idle_count_and_waiting_jobs(self):
        jobs = [{"type": "GatherPlants", "id": i}
                for i in range(3)]
        text = idle.describe_mass_idleness(
            self._idle_summary(jobs=jobs))
        self.assertIn("6 of 7 adult dwarves are idle", text)
        self.assertIn("3 GatherPlants job(s) queued", text)
        self.assertIn("labor_toggle", text)

    def test_no_waiting_work_says_so_plainly(self):
        text = idle.describe_mass_idleness(self._idle_summary())
        self.assertIn("6 of 7 adult dwarves are idle", text)
        self.assertIn("no work is queued", text)
        self.assertIn("needs new work designated", text)

    def test_silent_without_mass_idleness(self):
        citizens = [_citizen(i, idle=True) for i in range(2)]
        citizens += [_citizen(100 + i, idle=False)
                     for i in range(5)]
        self.assertIsNone(
            idle.describe_mass_idleness(_summary(citizens)))


class TestHolders(unittest.TestCase):
    """LP-21: _holders counts sane holders only — an insane
    holder takes no orders, so a want reading met on him
    alone leaves queued work with no hands."""

    def _logem(self, labors=("COOK",), **over):
        # Live 129-07-03: Logem Uzolònul, id 5073, mood 6,
        # mood_name "Raving", stress 100000/category 0.
        c = _citizen(5073, idle=True, category=0,
                     labors=list(labors), mood=6,
                     mood_name="Raving")
        c["name"] = "Logem Uzolònul"
        c.update(over)
        return c

    def test_insane_only_holder_does_not_count(self):
        self.assertEqual(
            idle._holders([self._logem()], "COOK"), 0)

    def test_insane_by_mood_name_only_does_not_count(self):
        logem = self._logem()
        del logem["mood"]
        self.assertEqual(idle._holders([logem], "COOK"), 0)

    def test_insane_moods_five_and_seven_do_not_count(self):
        for mood, name in ((5, "Melancholy"), (7, "Berserk")):
            with self.subTest(mood=mood):
                self.assertEqual(
                    idle._holders(
                        [self._logem(mood=mood, mood_name=name)],
                        "COOK"),
                    0)

    def test_insane_plus_sane_counts_one(self):
        sane = _citizen(5407, idle=False, labors=["COOK"])
        self.assertEqual(
            idle._holders([self._logem(), sane], "COOK"), 1)

    def test_sane_only_holder_counts(self):
        sane = _citizen(5407, idle=False, labors=["COOK"])
        self.assertEqual(idle._holders([sane], "COOK"), 1)

    def test_malformed_mood_reads_sane(self):
        # Fail open, the _is_insane convention: an unreadable
        # mood must never silently exclude a dwarf who might
        # work.
        c = _citizen(5407, idle=False, labors=["COOK"],
                     mood="x", mood_name="none")
        self.assertEqual(idle._holders([c], "COOK"), 1)

    def test_malformed_never_raises(self):
        for bad in (None, "x", 5, {}, [None, "x", {}],
                    [{"id": 1}, {"id": 1, "labors": "COOK"}]):
            with self.subTest(bad=repr(bad)[:40]):
                self.assertEqual(idle._holders(bad, "COOK"), 0)

    def test_insane_check_is_the_canonical_helper(self):
        """lp21-shared-helper: idle._is_insane IS
        moods.is_insane — the local copy is deleted, so there
        is nothing left to drift (replaces the VG-49 drift
        test). A drift here counts an insane holder
        toward the want again."""
        from dfagent_harness import moods

        self.assertIs(idle._is_insane, moods.is_insane)


class TestIdleHandsStep(unittest.TestCase):
    def _idle_citizens(self, n_idle=6, n_busy=1):
        citizens = [_citizen(i, idle=True) for i in range(n_idle)]
        citizens += [_citizen(100 + i, idle=False)
                     for i in range(n_busy)]
        return citizens

    def test_toggles_herbalist_for_queued_gather(self):
        citizens = self._idle_citizens()
        jobs = [{"type": "GatherPlants", "id": i}
                for i in range(3)]
        step = idle.idle_hands_step(
            _summary(citizens, jobs=jobs))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["labor"], "HERBALIST")
        self.assertEqual(step["kwargs"]["unit"], 0)
        self.assertEqual(step["priority"], 2)
        self.assertEqual(step["domain"], "needs")
        self.assertEqual(step["goal_key"], "idle:labor:HERBALIST:0")

    def test_largest_waiting_type_wins(self):
        citizens = self._idle_citizens()
        jobs = ([{"type": "GatherPlants", "id": i}
                 for i in range(2)]
                + [{"type": "Dig", "id": 100 + i}
                   for i in range(5)])
        step = idle.idle_hands_step(
            _summary(citizens, jobs=jobs))
        self.assertEqual(step["kwargs"]["labor"], "MINE")

    def test_skips_type_whose_labor_want_is_met(self):
        # 2 herbalists already hold HERBALIST (want 2) — the
        # rule moves to the next waiting type instead.
        citizens = self._idle_citizens()
        citizens[0]["labors"] = ["HERBALIST"]
        citizens[1]["labors"] = ["HERBALIST"]
        jobs = ([{"type": "GatherPlants", "id": i}
                 for i in range(3)]
                + [{"type": "PrepareMeal", "id": 100}])
        step = idle.idle_hands_step(
            _summary(citizens, jobs=jobs))
        self.assertEqual(step["kwargs"]["labor"], "COOK")

    def test_herbalist_want_rises_with_backlog(self):
        # 15+ GatherPlants queued: want 4, not 2 — with 2
        # holders the rule still toggles a third herbalist.
        citizens = self._idle_citizens()
        citizens[0]["labors"] = ["HERBALIST"]
        citizens[1]["labors"] = ["HERBALIST"]
        jobs = [{"type": "GatherPlants", "id": i}
                for i in range(16)]
        step = idle.idle_hands_step(
            _summary(citizens, jobs=jobs))
        self.assertIsNotNone(step)
        self.assertEqual(step["kwargs"]["labor"], "HERBALIST")
        self.assertEqual(step["kwargs"]["unit"], 2)

    def test_brew_at_still_toggles_brewer(self):
        citizens = self._idle_citizens()
        still = _workshop(8, "Still")
        jobs = [{"type": "CustomReaction", "id": 1,
                 "pos": [91, 91, 174]}]
        step = idle.idle_hands_step(
            _summary(citizens, jobs=jobs, buildings=[still]))
        self.assertIsNotNone(step)
        self.assertEqual(step["kwargs"]["labor"], "BREWER")

    def test_silent_without_mass_idleness(self):
        citizens = [_citizen(i, idle=True) for i in range(2)]
        citizens += [_citizen(100 + i, idle=False)
                     for i in range(5)]
        jobs = [{"type": "GatherPlants", "id": 1}]
        self.assertIsNone(idle.idle_hands_step(
            _summary(citizens, jobs=jobs)))

    def test_silent_when_no_waiting_work(self):
        citizens = self._idle_citizens()
        self.assertIsNone(idle.idle_hands_step(_summary(citizens)))

    def test_silent_when_no_labor_shortfall(self):
        citizens = self._idle_citizens()
        citizens[0]["labors"] = ["HERBALIST"]
        citizens[1]["labors"] = ["HERBALIST"]
        jobs = [{"type": "GatherPlants", "id": i}
                for i in range(3)]
        self.assertIsNone(idle.idle_hands_step(
            _summary(citizens, jobs=jobs)))

    def test_never_picks_breaking_dwarf(self):
        # The lowest-id idle dwarf is category 0; the toggle
        # must go to the lowest-id WORKABLE idle dwarf instead.
        citizens = [_citizen(0, idle=True, category=0)]
        citizens += [_citizen(1 + i, idle=True) for i in range(5)]
        citizens.append(_citizen(100, idle=False))
        jobs = [{"type": "GatherPlants", "id": 1}]
        step = idle.idle_hands_step(_summary(citizens, jobs=jobs))
        self.assertIsNotNone(step)
        self.assertEqual(step["kwargs"]["unit"], 1)

    def test_silent_when_only_candidate_labors_unknown(self):
        # Every idle dwarf's labors list is malformed (unknown,
        # never read as "lacks it" — the 1b fail-closed rule):
        # no toggle fires on unknown labors.
        citizens = []
        for i in range(6):
            c = _citizen(i, idle=True)
            c["labors"] = None
            citizens.append(c)
        citizens.append(_citizen(100, idle=False))
        jobs = [{"type": "GatherPlants", "id": 1}]
        self.assertIsNone(idle.idle_hands_step(
            _summary(citizens, jobs=jobs)))

    def test_insane_only_cook_holder_still_toggles(self):
        # LP-21: the only COOK holder is insane (live 129:
        # Logem, mood 6 Raving) and COOK's want is 1 — the
        # want must read unmet, so an idle sane dwarf gets
        # the toggle instead of the rule staying silent.
        citizens = self._idle_citizens()
        logem = _citizen(5073, idle=True, category=0,
                         labors=["COOK"], mood=6,
                         mood_name="Raving")
        logem["name"] = "Logem Uzolònul"
        citizens.append(logem)
        jobs = [{"type": "PrepareMeal", "id": 1}]
        step = idle.idle_hands_step(
            _summary(citizens, jobs=jobs))
        self.assertIsNotNone(step)
        self.assertEqual(step["kwargs"]["labor"], "COOK")
        self.assertEqual(step["kwargs"]["unit"], 0)
        self.assertIn("only 0 holder(s)", step["reason"])

    def test_insane_only_mine_holders_still_toggle(self):
        # MINE's want is 2 and both holders are insane
        # (Logem 5073, Fikod 4070 — both live Raving) — the
        # want must read 0 of 2, not met.
        citizens = self._idle_citizens()
        for cid, name in ((5073, "Logem Uzolònul"),
                          (4070, "Fikod Mistêmseng")):
            insane = _citizen(cid, idle=True, category=0,
                              labors=["MINE"], mood=6,
                              mood_name="Raving")
            insane["name"] = name
            citizens.append(insane)
        jobs = [{"type": "Dig", "id": i} for i in range(3)]
        step = idle.idle_hands_step(
            _summary(citizens, jobs=jobs))
        self.assertIsNotNone(step)
        self.assertEqual(step["kwargs"]["labor"], "MINE")
        self.assertEqual(step["kwargs"]["unit"], 0)
        self.assertIn("only 0 holder(s)", step["reason"])

    def test_insane_plus_sane_holder_meets_want(self):
        # One sane COOK holder meets the want even with an
        # insane one beside him — the rule stays silent.
        citizens = self._idle_citizens()
        citizens[0]["labors"] = ["COOK"]
        logem = _citizen(5073, idle=True, category=0,
                         labors=["COOK"], mood=6,
                         mood_name="Raving")
        citizens.append(logem)
        jobs = [{"type": "PrepareMeal", "id": 1}]
        self.assertIsNone(idle.idle_hands_step(
            _summary(citizens, jobs=jobs)))

    def test_malformed_never_raises(self):
        for bad in (None, "x", {}, {"citizen_list": "x"},
                    {"citizen_list": [None, "x"]},
                    {"citizen_list": [_citizen(0)],
                     "jobs": "x"}):
            with self.subTest(bad=repr(bad)[:40]):
                self.assertIsNone(idle.idle_hands_step(bad))


class TestMeetingAreaStep(unittest.TestCase):
    def _breaking(self, focus=-30000, category=0, **over):
        needs = [{"need": "Socialize", "level": 5,
                  "focus": focus}]
        c = _citizen(5073, idle=True, category=category,
                     needs=needs)
        c.update(over)
        return c

    def _state(self, citizens, site=(90, 90, 175)):
        return _summary(citizens), site

    def test_fires_for_breaking_dwarf_deep_socialize(self):
        citizens = [self._breaking()] + \
            [_citizen(i, idle=False) for i in range(1, 7)]
        summary, site = self._state(citizens)
        step = idle.meeting_area_step(summary, site)
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "create_zone")
        self.assertEqual(step["kwargs"]["zone_type"],
                         "meeting_area")
        self.assertEqual(step["kwargs"]["pos"], [90, 90, 175])
        self.assertEqual(step["kwargs"]["width"], 3)
        self.assertEqual(step["goal_key"], "needs:meeting-area")
        self.assertIn("Dwarf 5073", step["reason"])

    def test_fires_for_highly_stressed_dwarf(self):
        # The early band (breaking-dwarf-early-response): Fikod
        # was highly stressed for a week before he tipped into
        # raving; by category 0 he was already unreachable.
        citizens = [self._breaking(category=1)] + \
            [_citizen(i, idle=False) for i in range(1, 7)]
        summary, site = self._state(citizens)
        step = idle.meeting_area_step(summary, site)
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "create_zone")
        self.assertEqual(step["goal_key"], "needs:meeting-area")
        self.assertIn("highly stressed", step["reason"])

    def test_silent_for_insane_highly_stressed_dwarf(self):
        citizens = [self._breaking(category=1, mood=6,
                                   mood_name="Raving")] + \
            [_citizen(i, idle=False) for i in range(1, 7)]
        summary, site = self._state(citizens)
        self.assertIsNone(idle.meeting_area_step(summary, site))

    def test_silent_when_meeting_area_exists(self):
        citizens = [self._breaking()] + \
            [_citizen(i, idle=False) for i in range(1, 7)]
        buildings = [{"id": 9, "type": "Civzone",
                      "zone_kind": "meeting_area",
                      "x1": 90, "y1": 90, "x2": 92, "y2": 92,
                      "z": 175}]
        summary, site = self._state(citizens)
        summary["buildings"] = buildings
        self.assertIsNone(idle.meeting_area_step(summary, site))

    def test_silent_when_need_not_deep(self):
        citizens = [self._breaking(focus=-5000)] + \
            [_citizen(i, idle=False) for i in range(1, 7)]
        summary, site = self._state(citizens)
        self.assertIsNone(idle.meeting_area_step(summary, site))

    def test_silent_for_insane_dwarf(self):
        citizens = [self._breaking(mood=6, mood_name="Raving")] + \
            [_citizen(i, idle=False) for i in range(1, 7)]
        summary, site = self._state(citizens)
        self.assertIsNone(idle.meeting_area_step(summary, site))

    def test_silent_without_site(self):
        citizens = [self._breaking()] + \
            [_citizen(i, idle=False) for i in range(1, 7)]
        summary, _ = self._state(citizens)
        self.assertIsNone(idle.meeting_area_step(summary, None))

    def test_malformed_never_raises(self):
        for bad_summary, bad_site in (
                (None, (90, 90, 175)), ("x", (90, 90, 175)),
                ({}, (90, 90, 175)),
                (_summary([self._breaking()]), "x"),
                (_summary([self._breaking()]), (90, 90)),
                (_summary([self._breaking()]), (90, True, 175))):
            with self.subTest(bad=repr(bad_site)[:30]):
                self.assertIsNone(
                    idle.meeting_area_step(bad_summary, bad_site))


class TestLaborStripStep(unittest.TestCase):
    # Live grounding (VG-49, 2026-12-01): Logem, sole
    # citizen, stress 100000 category 0, held CARPENTER,
    # STONE_CRAFT, COOK, HERBALIST, BREWER, PLANT and claimed
    # zero work jobs in 68k+ ticks; need jobs still fired.
    def _breaking(self, labors=("BREWER", "HERBALIST", "PLANT"),
                  category=0, **over):
        c = _citizen(5073, idle=True, category=category,
                     labors=labors)
        c.update(over)
        return c

    def _able(self):
        return _citizen(6000, idle=True, category=3)

    def test_strips_first_non_relief_labor(self):
        step = idle.labor_strip_step(
            _summary([self._breaking(), self._able()]))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 5073, "labor": "BREWER",
                          "on": False})
        self.assertEqual(step["goal_key"],
                         "needs:labor-strip:5073:BREWER")
        self.assertEqual(step["priority"], 2)
        self.assertIn("at breaking point", step["reason"])

    def test_relief_labors_exempt(self):
        c = self._breaking(labors=("STONE_CRAFT", "COOK",
                                   "CARPENTER", "MASON",
                                   "DETAIL", "WOOD_CRAFT"))
        self.assertIsNone(
            idle.labor_strip_step(_summary([c])))

    def test_silent_for_highly_stressed_dwarf(self):
        # Category 1 still works — early-band relief, not
        # stripping.
        c = self._breaking(category=1)
        self.assertIsNone(
            idle.labor_strip_step(_summary([c])))

    def test_silent_for_calm_dwarf(self):
        c = self._breaking(category=3)
        self.assertIsNone(
            idle.labor_strip_step(_summary([c])))

    def test_silent_for_insane_dwarf(self):
        c = self._breaking(mood=6, mood_name="Raving")
        self.assertIsNone(
            idle.labor_strip_step(_summary([c])))

    def test_silent_without_labors(self):
        c = self._breaking(labors=())
        self.assertIsNone(
            idle.labor_strip_step(_summary([c])))

    def test_silent_when_no_able_adult(self):
        # Sole-citizen fort: his labors are the survival
        # route (LP-21 gather); nobody to free work to.
        self.assertIsNone(idle.labor_strip_step(
            _summary([self._breaking()])))

    def test_lowest_citizen_then_labor_name(self):
        other = self._breaking(labors=("PLANT",))
        other["id"] = 4000
        step = idle.labor_strip_step(
            _summary([self._breaking(), other, self._able()]))
        self.assertEqual(step["kwargs"]["unit"], 4000)
        self.assertEqual(step["kwargs"]["labor"], "PLANT")

    def test_malformed_never_raises(self):
        bad_labors = self._breaking()
        bad_labors["labors"] = "BREWER"
        bad_id = self._breaking()
        bad_id["id"] = "5073"
        for bad in (None, "x", {}, {"citizen_list": "x"},
                    {"citizen_list": [None, "x"]},
                    _summary([bad_labors]),
                    _summary([self._breaking(
                        labors=(None, 3, ""))]),
                    _summary([bad_id])):
            with self.subTest(bad=repr(bad)[:40]):
                self.assertIsNone(idle.labor_strip_step(bad))


class TestHoldersExcludeBreaking(unittest.TestCase):
    # VG-49: a category-0 holder is no hands. Mass idleness
    # + a waiting brew whose only BREWER holder is breaking
    # must toggle an able idle dwarf, not read want met.
    def test_breaking_holder_does_not_meet_want(self):
        citizens = [_citizen(i, idle=True) for i in range(1, 7)]
        breaking = _citizen(5073, idle=True, category=0,
                            labors=["BREWER"])
        citizens.append(breaking)
        still = _workshop(8, "Still")
        jobs = [{"type": "CustomReaction", "id": 1,
                 "pos": [91, 91, 174]}]
        summary = _summary(citizens, jobs=jobs,
                           buildings=[still])
        step = idle.idle_hands_step(summary)
        self.assertIsNotNone(step)
        self.assertEqual(step["kwargs"]["labor"], "BREWER")
        self.assertNotEqual(step["kwargs"]["unit"], 5073)


class TestHasMeetingArea(unittest.TestCase):
    def test_meeting_area_kind_counts(self):
        self.assertTrue(has_meeting_area(
            [{"type": "Civzone", "zone_kind": "meeting_area"}]))

    def test_other_kind_does_not_count(self):
        self.assertFalse(has_meeting_area(
            [{"type": "Civzone", "zone_kind": "pen_pasture"}]))

    def test_kind_unknown_does_not_count(self):
        self.assertFalse(has_meeting_area(
            [{"type": "Civzone"}]))
        self.assertFalse(has_meeting_area(None))
        self.assertFalse(has_meeting_area("x"))


class TestBreakingInterventions(unittest.TestCase):
    def _breaking(self, needs, mood=None, mood_name="none"):
        return _citizen(5073, idle=True, category=0, needs=needs,
                        mood=mood, mood_name=mood_name)

    def test_craft_route_names_workshop_build(self):
        c = self._breaking([{"need": "CraftObject", "level": 5,
                             "focus": -70330}])
        text = idle.breaking_interventions(
            _summary([c], stone=3, wood=0), c)
        self.assertIn("CraftObject deeply unmet (focus -70330)",
                      text)
        self.assertIn("build a craftsdwarf's workshop", text)
        self.assertIn("STONE_CRAFT", text)

    def test_craft_route_names_labor_when_no_holder(self):
        c = self._breaking([{"need": "CraftObject", "level": 5,
                             "focus": -70330}])
        buildings = [_workshop(12, "Craftsdwarfs")]
        text = idle.breaking_interventions(
            _summary([c], buildings=buildings), c)
        self.assertIn("nobody holds STONE_CRAFT", text)
        self.assertIn("craftsdwarf's workshop #12", text)

    def test_craft_route_insane_only_holder_names_labor(self):
        # Audit of the second _holders use (idle.py:619): the
        # only STONE_CRAFT holder is insane (Logem's live
        # record shape, different id) — the line must read
        # "nobody holds STONE_CRAFT", not send the breaking
        # dwarf to queue a craft nobody can work.
        c = self._breaking([{"need": "CraftObject", "level": 5,
                             "focus": -70330}])
        insane = _citizen(5074, idle=True, category=0,
                          labors=["STONE_CRAFT"], mood=6,
                          mood_name="Raving")
        buildings = [_workshop(12, "Craftsdwarfs")]
        text = idle.breaking_interventions(
            _summary([c, insane], buildings=buildings), c)
        self.assertIn("nobody holds STONE_CRAFT", text)
        self.assertNotIn("(idle, no craft queued)", text)

    def test_craft_route_names_queue_when_ready(self):
        c = self._breaking([{"need": "CraftObject", "level": 5,
                             "focus": -70330},
                            {"need": "PrayOrMeditate",
                             "level": 10, "focus": -140660}])
        c["labors"] = ["STONE_CRAFT"]
        buildings = [_workshop(12, "Craftsdwarfs")]
        text = idle.breaking_interventions(
            _summary([c], buildings=buildings), c)
        self.assertIn("queue a stone craft", text)
        # Prayer has no working route — named honestly.
        self.assertIn("PrayOrMeditate unmet", text)
        self.assertIn("no harness route", text)

    def test_pray_route_names_deity_and_no_route(self):
        # Live shape: need carries deity_id (Zulban, deity
        # 96, focus -13810 live / staged deeper on scratch).
        c = self._breaking([{"need": "PrayOrMeditate",
                             "level": 10, "focus": -100000,
                             "deity_id": 96}])
        text = idle.breaking_interventions(_summary([c]), c)
        self.assertIn("PrayOrMeditate unmet", text)
        self.assertIn("deity 96", text)
        self.assertIn("no harness route", text)

    def test_pray_route_names_existing_temple(self):
        c = self._breaking([{"need": "PrayOrMeditate",
                             "level": 10, "focus": -100000,
                             "deity_id": 96}])
        buildings = [{"id": 8, "type": "Civzone",
                      "zone_kind": "meeting_area",
                      "location_id": 0,
                      "location_type": "temple",
                      "location_deity": 96}]
        text = idle.breaking_interventions(
            _summary([c], buildings=buildings), c)
        self.assertIn("a temple to his deity", text)

    def test_meal_route_names_kitchen_and_stacks(self):
        c = self._breaking([{"need": "EatGoodMeal", "level": 5,
                             "focus": -28132}])
        text = idle.breaking_interventions(
            _summary([c], food_stacks=1), c)
        self.assertIn("no kitchen exists", text)
        buildings = [_workshop(13, "Kitchen")]
        text = idle.breaking_interventions(
            _summary([c], buildings=buildings, food_stacks=1), c)
        self.assertIn("nobody holds COOK", text)

    def test_meal_route_value_gate_lines(self):
        # Live clean-base reads 2026-12-14: 7 cookable stacks,
        # best predicted meal value 17☼/unit, no good meal.
        c = self._breaking([{"need": "EatGoodMeal", "level": 5,
                             "focus": -28132}])
        summary = _summary(
            [c], buildings=[_workshop(13, "Kitchen")],
            food_stacks=7)
        summary.update({
            "cookable_stacks": 7, "good_meal_units": 0,
            "valuable_cookable_stacks": 0,
            "best_cookable_meal_value": 17,
            "cookable_value_unknown_stacks": 0})
        text = idle.breaking_interventions(summary, c)
        self.assertIn("no cookable stack can plausibly make",
                      text)
        self.assertIn("best predicted meal value 17☼/unit",
                      text)
        self.assertIn("does not re-order cheap meals", text)
        summary["good_meal_units"] = 5
        text = idle.breaking_interventions(summary, c)
        self.assertIn("already in stock", text)
        self.assertIn("orders nothing", text)

    def test_meal_route_insane_only_holder_names_labor(self):
        # Audit of the third _holders use (idle.py:653): the
        # only COOK holder is insane — "nobody holds COOK",
        # not "order a meal" nobody can cook.
        c = self._breaking([{"need": "EatGoodMeal", "level": 5,
                             "focus": -28132}])
        insane = _citizen(5074, idle=True, category=0,
                          labors=["COOK"], mood=6,
                          mood_name="Raving")
        buildings = [_workshop(13, "Kitchen")]
        text = idle.breaking_interventions(
            _summary([c, insane], buildings=buildings,
                     food_stacks=1), c)
        self.assertIn("nobody holds COOK", text)
        self.assertNotIn("(idle, no meal queued)", text)

    def test_socialize_route_names_meeting_area(self):
        c = self._breaking([{"need": "Socialize", "level": 1,
                             "focus": -30000}])
        text = idle.breaking_interventions(_summary([c]), c)
        self.assertIn("no meeting area exists", text)
        self.assertIn("create_zone meeting_area", text)
        buildings = [{"id": 9, "type": "Civzone",
                      "zone_kind": "meeting_area"}]
        text = idle.breaking_interventions(
            _summary([c], buildings=buildings), c)
        self.assertIn("a meeting area exists", text)

    def test_insane_dwarf_gets_no_assignable_route(self):
        c = self._breaking(
            [{"need": "CraftObject", "level": 5,
              "focus": -70330}],
            mood=6, mood_name="Raving")
        text = idle.breaking_interventions(_summary([c]), c)
        self.assertIn("raving", text)
        self.assertIn("take no orders", text)
        self.assertNotIn("STONE_CRAFT", text)

    def test_insane_dwarf_with_ghosts_names_slab_route(self):
        c = self._breaking(
            [{"need": "CraftObject", "level": 5,
              "focus": -70330}],
            mood=6, mood_name="Raving")
        ghosts = [{"name": "Litast"}]
        text = idle.breaking_interventions(
            _summary([c], ghosts=ghosts), c)
        self.assertIn("slab route", text)

    def test_no_unmet_needs_says_so(self):
        c = self._breaking([{"need": "CraftObject", "level": 5,
                             "focus": 100}])
        text = idle.breaking_interventions(_summary([c]), c)
        self.assertIn("no unmet need recorded", text)

    def test_shallow_need_names_threshold(self):
        c = self._breaking([{"need": "CraftObject", "level": 5,
                             "focus": -5000}])
        text = idle.breaking_interventions(_summary([c]), c)
        self.assertIn("not deeply so", text)
        self.assertIn("focus <= -20000", text)

    def test_malformed_never_raises(self):
        c = self._breaking([{"need": "CraftObject", "level": 5,
                             "focus": -70330}])
        for bad_summary, bad_citizen in (
                (None, c), ("x", c), (_summary([c]), None),
                (_summary([c]), "x"),
                (_summary([c]), {"id": 1}),
                (_summary([c]), {"id": 1, "needs": "x"})):
            with self.subTest(bad=repr(bad_citizen)[:30]):
                self.assertIsNone(idle.breaking_interventions(
                    bad_summary, bad_citizen))
        # A malformed needs ENTRY is skipped, not fatal: with
        # no valid unmet need left, the honest line is "no
        # unmet need recorded".
        text = idle.breaking_interventions(
            _summary([c]), {"id": 1, "needs": [{"need": 5}]})
        self.assertIn("no unmet need recorded", text)


class TestBreakingDwarfItemCarriesInterventions(unittest.TestCase):
    def test_interventions_appended(self):
        c = {"id": 5073, "name": "Logem Uzolònul",
             "pos": [95, 97, 175],
             "stress": {"level": 99994, "category": 0}}
        item = breaking_dwarf_item(
            c, "Interventions: craft relief — queue a stone craft.")
        self.assertIn("breaking point", item["text"])
        self.assertIn("Interventions: craft relief", item["text"])

    def test_no_interventions_keeps_old_text(self):
        c = {"id": 5073, "name": "Logem Uzolònul",
             "pos": [95, 97, 175],
             "stress": {"level": 99994, "category": 0}}
        item = breaking_dwarf_item(c)
        self.assertEqual(
            item["text"],
            "Logem Uzolònul is at breaking point — no production "
            "is proposed for them; what would unblock it is "
            "stress recovery, a calmer dwarf, or migrants.")


if __name__ == "__main__":
    unittest.main()
