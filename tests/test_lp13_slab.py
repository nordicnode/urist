"""Offline tests for LP-13 memorial slab route (slab.py).

No game needed. Pinned enum facts (live values, probed
2026-12-01 on the scratch fort, DFHack 0.47.05-r8, forward
df.job_type / df.item_type lookup): ConstructSlab 212,
EngraveSlab 213, SLAB 86. The fixture's job_types list is
indexed by live value (re-derived 2026-12-04 with
scripts/derive_runtime_enums.lua — the old layout prepended
the live -1 NONE at [0], shifting every id +1, so the fixture
used to say 213/214/87 for these), with nulls at the enum's
gaps (41, 112, 124, 150). The older 209/210 came from the
fixture's pre-realignment layout, which compressed the gaps
and drifted every index from 42 on — it queued BringCrutch
jobs instead of slabs (journal rows 2412-2559). Never re-pin
these from an unprobed index.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.slab import (  # noqa: E402
    CONSTRUCT_SLAB_JOB_TYPE,
    ENGRAVE_SLAB_JOB_TYPE,
    SLAB_ITEM_TYPE,
    SLAB_JOB_SPECS,
    _first_without_labor,
    _has_labor,
    count_jobs,
    find_ghosts,
    next_slab_step,
    parse_ghost_announcement,
)

from dfagent_harness.stone_dig import next_dig_plan  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
GHOST = "Lòr Mebzuthkin"


def _summary(stone=0, mason=True, citizens=None):
    buildings = []
    if mason:
        buildings.append({"id": 8, "type": "Workshop",
                          "subtype": "Masons", "x1": 90, "y1": 90,
                          "x2": 92, "y2": 92, "z": 174})
    summary = {"stone": stone, "buildings": buildings}
    if citizens is not None:
        summary["citizen_list"] = citizens
    return summary


LOGEM = {"id": 5073, "name": "Logem Uzolònul",
         "profession": "Farmer",
         "labors": ["BREWER", "HERBALIST", "MINE", "PLANT",
                    "STONE_CRAFT", "CARPENTER"]}
# Live 129-07-03: Logem Raving (mood 6) — the same record with
# the insanity on it. SANE is a second adult with a higher id,
# so only the insane skip can pick him over Logem.
INSANE_LOGEM = dict(LOGEM, mood=6, mood_name="Raving")
SANE = {"id": 5074, "name": "Sane Dwarf", "profession": "Farmer",
        "labors": ["BREWER", "HERBALIST", "MINE", "PLANT",
                   "STONE_CRAFT", "CARPENTER"]}
CHILD = {"id": 100, "name": "Kid", "profession": "Dwarven Child",
         "labors": []}


class TestPinnedEnums(unittest.TestCase):
    def test_slab_job_spec_indices(self):
        enums = json.loads(
            (FIXTURES / "runtime-enums-0.47.05-r8.json").read_text())
        # Fixture positions are live values (re-derived 2026-12-04;
        # nulls mark the enum's gaps, live NONE is -1 and has no
        # list index).
        self.assertEqual(enums["job_types"][212], "ConstructSlab")
        self.assertEqual(enums["job_types"][213], "EngraveSlab")
        self.assertEqual(enums["item_types"][86], "SLAB")
        self.assertEqual(CONSTRUCT_SLAB_JOB_TYPE, 212)
        self.assertEqual(ENGRAVE_SLAB_JOB_TYPE, 213)
        self.assertEqual(SLAB_ITEM_TYPE, 86)
        self.assertEqual(SLAB_JOB_SPECS["make_slab"]["job_type"], 212)
        self.assertIsNone(
            SLAB_JOB_SPECS["make_slab"]["reaction_name"])
        self.assertEqual(SLAB_JOB_SPECS["engrave_slab"]["job_type"],
                         213)


class TestParseGhostAnnouncement(unittest.TestCase):
    def test_live_announcement(self):
        self.assertEqual(
            parse_ghost_announcement(
                "Lòr Mebzuthkin, Ghostly Carpenter has risen and "
                "is haunting the fortress!"),
            "Lòr Mebzuthkin")
        # The follow shape (live journal, 2026-11-29): Lòr has no
        # rise announcement in the journal, only "is following"
        # reports — the same name, the same extraction.
        self.assertEqual(
            parse_ghost_announcement(
                "Lòr Mebzuthkin, Ghostly Carpenter is following "
                "Litast Aknûnònul, Planter!"),
            "Lòr Mebzuthkin")

    # Malformed-input table: untrusted report text must return
    # None, never raise, never invent a name.
    def test_malformed_inputs(self):
        cases = [None, "", "   ", 42, True, [], {},
                 "Lòr Mebzuthkin has risen",
                 "Ghostly Carpenter has risen and is haunting",
                 "Urist, Ghostly Cheesemaker has been put to rest.",
                 "Lòr Mebzuthkin, Ghostly Carpenter has risen",
                 ", Ghostly Carpenter has risen and is haunting",
                 "Lòr, Ghostly Carpenter has risen and is "
                 "haunting the fortress! (extra)"]
        for text in cases:
            with self.subTest(text=text):
                if text == ("Lòr, Ghostly Carpenter has risen and "
                            "is haunting the fortress! (extra)"):
                    self.assertEqual(
                        parse_ghost_announcement(text), "Lòr")
                else:
                    self.assertIsNone(parse_ghost_announcement(text))


class TestFindGhosts(unittest.TestCase):
    def test_finds_ghostly_profession(self):
        state = {"units": {"visitors": [
            {"id": 99, "name": "Lòr Mebzuthkin", "race": "Dwarf",
             "profession": "Ghostly Carpenter",
             "pos": [97, 100, 174]}],
            "citizens": [], "hostiles": []}}
        ghosts = find_ghosts(state)
        self.assertEqual(len(ghosts), 1)
        self.assertEqual(ghosts[0]["name"], "Lòr Mebzuthkin")

    def test_current_observe_state_cannot_see_ghosts(self):
        # units.lua compact() emits no profession: the ghost is
        # invisible to this scan today. [] is "no data", not "no
        # ghost" — the design doc says so explicitly.
        state = {"units": {"visitors": [
            {"id": 99, "name": "Lòr Mebzuthkin", "race": "Dwarf",
             "pos": [97, 100, 174], "kind": "visitor",
             "role": "visitor"}],
            "citizens": [], "hostiles": []}}
        self.assertEqual(find_ghosts(state), [])

    def test_malformed_state(self):
        for state in (None, "x", {}, {"units": None},
                      {"units": {"visitors": "x"}},
                      {"units": {"visitors": [None, 42, {"id": 1}]}}):
            with self.subTest(state=state):
                self.assertEqual(find_ghosts(state), [])


class TestCountJobs(unittest.TestCase):
    def test_counts_by_name_and_index(self):
        jobs = [{"type": "ConstructSlab"}, {"type": 212},
                {"type": "EngraveSlab"}, {"type": "Dig"},
                None, {"type": None}]
        self.assertEqual(count_jobs(jobs, "ConstructSlab"), 2)
        self.assertEqual(count_jobs(jobs, 212), 2)
        self.assertEqual(count_jobs(jobs, "EngraveSlab"), 1)
        self.assertEqual(count_jobs(None, "ConstructSlab"), 0)

    def test_unknown_job_type_matches_nothing(self):
        # The old shape counted None-typed entries for an unknown
        # name; an unknown name/index must match nothing.
        jobs = [{"type": None}, {"type": "Dig"}, {"type": 999}]
        self.assertEqual(count_jobs(jobs, "Dig"), 0)
        # An int query is a direct index match by design: 999
        # matches the entry typed 999. An index no entry carries
        # matches nothing.
        self.assertEqual(count_jobs(jobs, 999), 1)
        self.assertEqual(count_jobs(jobs, 12345), 0)
        self.assertEqual(count_jobs(jobs, None), 0)


class TestNextSlabStep(unittest.TestCase):
    def test_full_chain(self):
        sites = [[90, 90, 174]]
        # 1. No mason, stone available -> build one.
        step = next_slab_step(_summary(stone=1, mason=False),
                              GHOST, [], {}, sites)
        self.assertEqual(step["goal_key"], "slab:mason")
        self.assertEqual(step["kwargs"]["kind"], "mason")
        # 2. Mason, stone, no slab -> make one.
        step = next_slab_step(_summary(stone=1), GHOST, [], {}, [])
        self.assertEqual(step["goal_key"], "slab:make")
        self.assertEqual(step["kwargs"]["job"], "make_slab")
        # 3. Blank slab in stock -> engrave it.
        step = next_slab_step(_summary(stone=1), GHOST, [],
                              {"SLAB": 1}, [])
        self.assertEqual(step["goal_key"], "slab:engrave")
        self.assertEqual(step["kwargs"]["job"], "engrave_slab")
        # 4. Engraved slab + site -> place it.
        step = next_slab_step(_summary(stone=1), GHOST, [],
                              {"SLAB": 1}, [], engraved_slabs=1,
                              place_site=[96, 96, 174])
        self.assertEqual(step["goal_key"], "slab:place")
        self.assertEqual(step["kwargs"]["pos"], [96, 96, 174])

    def test_blocked_cases_are_none(self):
        # No ghost known: the route does not run on a rumour.
        self.assertIsNone(next_slab_step(
            _summary(stone=1), None, [], {}, [[90, 90, 174]]))
        self.assertIsNone(next_slab_step(
            _summary(stone=1), "", [], {}, [[90, 90, 174]]))
        # No stone: no mason, no slab.
        self.assertIsNone(next_slab_step(
            _summary(stone=0, mason=False), GHOST, [], {},
            [[90, 90, 174]]))
        self.assertIsNone(next_slab_step(
            _summary(stone=0), GHOST, [], {}, []))
        # No workshop site: no mason.
        self.assertIsNone(next_slab_step(
            _summary(stone=1, mason=False), GHOST, [], {}, []))
        # A slab already queued: wait, do not double-queue.
        self.assertIsNone(next_slab_step(
            _summary(stone=1), GHOST, [{"type": "ConstructSlab"}],
            {}, []))
        # Engraved slab but no place site: no place.
        self.assertIsNone(next_slab_step(
            _summary(stone=1), GHOST, [], {"SLAB": 1}, [],
            engraved_slabs=1))
        # Malformed summary.
        self.assertIsNone(next_slab_step(
            None, GHOST, [], {}, []))
        self.assertIsNone(next_slab_step(
            {"stone": 1}, GHOST, [], {}, []))


class TestSlabLaborToggles(unittest.TestCase):
    """LP-26 stress fix: each slab work step is preceded by a
    labor toggle when nobody holds its labor — without them the
    chain stalls at its first step on a fort where nobody holds
    MASON or DETAIL (the live fort: Logem holds neither)."""

    def test_mason_toggle_before_build(self):
        step = next_slab_step(
            _summary(stone=1, mason=False, citizens=[LOGEM]),
            GHOST, [], {}, [[90, 90, 174]],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 5073, "labor": "MASON", "on": True})
        self.assertEqual(step["goal_key"], "slab:mason:labor")

    def test_mason_toggle_before_make(self):
        step = next_slab_step(
            _summary(stone=1, citizens=[LOGEM]), GHOST, [], {}, [],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["labor"], "MASON")
        self.assertEqual(step["goal_key"], "slab:make:labor")

    def test_detail_toggle_before_engrave(self):
        step = next_slab_step(
            _summary(stone=1, citizens=[LOGEM]), GHOST, [],
            {"SLAB": 1}, [],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["labor"], "DETAIL")
        self.assertEqual(step["goal_key"], "slab:engrave:labor")

    def test_mason_toggle_before_place(self):
        step = next_slab_step(
            _summary(stone=1, citizens=[LOGEM]), GHOST, [],
            {"SLAB": 1}, [], engraved_slabs=1,
            place_site=[96, 96, 174],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["labor"], "MASON")
        self.assertEqual(step["goal_key"], "slab:place:labor")

    def test_holder_present_fires_work_step(self):
        mason = dict(LOGEM, labors=LOGEM["labors"] + ["MASON"])
        step = next_slab_step(
            _summary(stone=1, mason=False, citizens=[mason]),
            GHOST, [], {}, [[90, 90, 174]],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertEqual(step["goal_key"], "slab:mason")
        detailer = dict(LOGEM, labors=LOGEM["labors"] + ["DETAIL"])
        step = next_slab_step(
            _summary(stone=1, citizens=[detailer]), GHOST, [],
            {"SLAB": 1}, [],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertEqual(step["goal_key"], "slab:engrave")

    def test_child_never_takes_the_toggle(self):
        # The only citizen is a child: no toggle fires (the work
        # step fires instead — the build places and waits for an
        # adult to work it, which is the honest outcome, not a
        # labor on a child).
        step = next_slab_step(
            _summary(stone=1, mason=False, citizens=[CHILD]),
            GHOST, [], {}, [[90, 90, 174]],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "build_workshop")
        # A child plus an adult: the adult (lowest eligible id)
        # takes the toggle, never the child.
        step = next_slab_step(
            _summary(stone=1, mason=False,
                     citizens=[CHILD, LOGEM]),
            GHOST, [], {}, [[90, 90, 174]],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["unit"], 5073)

    def test_no_citizens_fires_work_step(self):
        # No citizen list (old summaries): the toggle cannot pick
        # anyone, so the work step fires as before — the build
        # places and the wait reports the timeout when nobody
        # works it (VG-55: no labor fail-fast any more).
        step = next_slab_step(_summary(stone=1, mason=False),
                              GHOST, [], {}, [[90, 90, 174]])
        self.assertEqual(step["goal_key"], "slab:mason")

    def test_malformed_citizens_are_skipped(self):
        bad = [{"id": "not-an-int", "labors": []},
               {"id": 5, "labors": "not-a-list"},
               "not-a-dict"]
        step = next_slab_step(
            _summary(stone=1, mason=False, citizens=bad),
            GHOST, [], {}, [[90, 90, 174]],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "build_workshop")

    def test_insane_never_takes_the_toggle(self):
        # The only citizen is insane (live 129-07-03: Logem
        # Raving, sole citizen, holds neither MASON nor
        # DETAIL): no toggle fires — the work step fires
        # instead, the no-candidate behaviour, not a doomed
        # toggle that labor_toggle would refuse named.
        step = next_slab_step(
            _summary(stone=1, mason=False, citizens=[INSANE_LOGEM]),
            GHOST, [], {}, [[90, 90, 174]],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "build_workshop")
        self.assertEqual(step["goal_key"], "slab:mason")

    def test_insane_skipped_for_sane(self):
        # Insane lowest id loses to a sane higher id: the
        # toggle names the sane dwarf, never the insane one.
        step = next_slab_step(
            _summary(stone=1, mason=False,
                     citizens=[INSANE_LOGEM, SANE]),
            GHOST, [], {}, [[90, 90, 174]],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["unit"], 5074)

    def test_insane_by_mood_name_only_skipped(self):
        # Melancholy by name only (no mood int on the record).
        mel = dict(LOGEM, mood_name="Melancholy")
        step = next_slab_step(
            _summary(stone=1, mason=False, citizens=[mel]),
            GHOST, [], {}, [[90, 90, 174]],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertEqual(step["action"], "build_workshop")

    def test_malformed_mood_reads_sane(self):
        # Fail open: an unreadable mood never excludes a dwarf
        # who might work, and never raises.
        for mood in (True, 6.0, "6"):
            bad = dict(LOGEM, mood=mood)
            step = next_slab_step(
                _summary(stone=1, mason=False, citizens=[bad]),
                GHOST, [], {}, [[90, 90, 174]],
                exclude_professions=("Dwarven Child", "Dwarven Baby"))
            self.assertEqual(step["action"], "labor_toggle",
                             f"mood {mood!r}")
            self.assertEqual(step["kwargs"]["unit"], 5073)
        lower = dict(LOGEM, mood_name="raving")  # lowercase
        step = next_slab_step(
            _summary(stone=1, mason=False, citizens=[lower]),
            GHOST, [], {}, [[90, 90, 174]],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertEqual(step["action"], "labor_toggle")

    def test_insane_holder_does_not_fire_work_step(self):
        # LP-21: the only MASON holder is insane (Logem's live
        # record shape — id 5073, Raving — with the MASON token
        # added; the labor token is a plain enum value, the
        # mood/id/name are the live ones). Before the fix the
        # chain fired the build with no working mason; now the
        # toggle goes to the sane dwarf lacking MASON.
        insane_mason = dict(
            LOGEM, labors=LOGEM["labors"] + ["MASON"],
            mood=6, mood_name="Raving")
        sane = {"id": 5001, "name": "Sane", "profession": "Peasant",
                "labors": []}
        step = next_slab_step(
            _summary(stone=1, mason=False,
                     citizens=[insane_mason, sane]),
            GHOST, [], {}, [[90, 90, 174]],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertIsNotNone(step)
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"],
                         {"unit": 5001, "labor": "MASON", "on": True})
        self.assertEqual(step["goal_key"], "slab:mason:labor")

    def test_insane_only_holder_fires_work_step(self):
        # Nobody can take the toggle (the insane holder has
        # the labor, nobody else exists): the work step fires
        # as before — the fix never invents a toggle.
        insane_mason = dict(
            LOGEM, labors=LOGEM["labors"] + ["MASON"],
            mood=6, mood_name="Raving")
        step = next_slab_step(
            _summary(stone=1, mason=False, citizens=[insane_mason]),
            GHOST, [], {}, [[90, 90, 174]],
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertIsNotNone(step)
        self.assertEqual(step["goal_key"], "slab:mason")


class TestFirstWithoutLabor(unittest.TestCase):
    """Direct tests on the selector: the lowest-id sane citizen
    lacking the labor, or None."""

    def test_insane_skipped(self):
        out = _first_without_labor(
            [INSANE_LOGEM, SANE], "MASON",
            ("Dwarven Child", "Dwarven Baby"))
        self.assertIsNotNone(out)
        self.assertEqual(out["id"], 5074)

    def test_insane_only_is_none(self):
        self.assertIsNone(_first_without_labor(
            [INSANE_LOGEM], "MASON",
            ("Dwarven Child", "Dwarven Baby")))
        self.assertIsNone(_first_without_labor(
            [INSANE_LOGEM], "DETAIL",
            ("Dwarven Child", "Dwarven Baby")))

    def test_malformed_mood_reads_sane(self):
        for mood in (True, 6.0, "6"):
            out = _first_without_labor(
                [dict(LOGEM, mood=mood)], "MASON",
                ("Dwarven Child", "Dwarven Baby"))
            self.assertIsNotNone(out, f"mood {mood!r}")
            self.assertEqual(out["id"], 5073)

    def test_insane_check_is_the_canonical_helper(self):
        """lp21-shared-helper: slab._is_insane IS
        moods.is_insane — the local copy is deleted, so there
        is nothing left to drift (replaces the VG-49 drift
        test). A drift here would hand the slab toggle to a
        dwarf who takes no orders."""
        from dfagent_harness import moods
        from dfagent_harness import slab

        self.assertIs(slab._is_insane, moods.is_insane)



class TestHasLabor(unittest.TestCase):
    """LP-21: _has_labor counts sane holders only — an insane
    holder is not hands for the slab chain's work step."""

    def _insane_mason(self, **over):
        # Logem's live record shape (129-07-03: id 5073,
        # Raving, mood 6) with the MASON token added — the
        # mood/id/name are live, only the labor token is set.
        rec = dict(LOGEM, labors=LOGEM["labors"] + ["MASON"],
                   mood=6, mood_name="Raving")
        rec.update(over)
        return rec

    def test_insane_holder_does_not_count(self):
        self.assertFalse(_has_labor([self._insane_mason()], "MASON"))

    def test_insane_category_two_holder_does_not_count(self):
        # VG-49 values: Raving at stress category 2 — the
        # category cannot mask the insanity here either
        # (_has_labor reads no category at all).
        rec = self._insane_mason(
            stress={"level": 50000, "category": 2})
        self.assertFalse(_has_labor([rec], "MASON"))

    def test_insane_by_mood_name_only_does_not_count(self):
        rec = self._insane_mason()
        del rec["mood"]
        self.assertFalse(_has_labor([rec], "MASON"))

    def test_sane_holder_counts(self):
        # Able holder: äs live clean-base stress 286/cat 3.
        mason = dict(LOGEM, labors=LOGEM["labors"] + ["MASON"],
                     stress={"level": 286, "category": 3})
        self.assertTrue(_has_labor([mason], "MASON"))

    def test_breaking_holder_does_not_count(self):
        # VG-49: LOGEM is stress 100000/category 0 live; a
        # sane breaking MASON holder takes no work jobs, so
        # the slab chain must not read him as hands.
        mason = dict(LOGEM, labors=LOGEM["labors"] + ["MASON"])
        self.assertFalse(_has_labor([mason], "MASON"))

    def test_insane_plus_sane_counts(self):
        mason = dict(LOGEM, labors=LOGEM["labors"] + ["MASON"],
                     stress={"level": 286, "category": 3})
        self.assertTrue(
            _has_labor([self._insane_mason(), mason], "MASON"))

    def test_other_labor_does_not_count(self):
        mason = dict(LOGEM, labors=LOGEM["labors"] + ["MASON"])
        self.assertFalse(_has_labor([mason], "DETAIL"))

    def test_malformed_mood_reads_sane(self):
        # A mood the LP-21 rule cannot read is sane (fail
        # open, never raise): a float id, a bool id, a
        # non-str name.
        for mood_kw in ({"mood": 6.0}, {"mood": True},
                        {"mood_name": 6}):
            rec = dict(LOGEM, labors=LOGEM["labors"] + ["MASON"],
                       stress={"level": 286, "category": 3},
                       **mood_kw)
            self.assertTrue(_has_labor([rec], "MASON"),
                            f"{mood_kw!r}")

    def test_malformed_input_never_raises(self):
        for bad in (None, "not a list", [None], ["not-a-dict"],
                    [{"labors": "not-a-list"}]):
            self.assertFalse(_has_labor(bad, "MASON"), f"{bad!r}")

    def test_insane_check_is_the_canonical_helper(self):
        """lp21-shared-helper: slab._is_insane IS
        moods.is_insane — the local copy is deleted, so there
        is nothing left to drift (replaces the VG-49 drift
        test). A drift here would count an insane MASON holder
        as hands for the slab chain (or skip a sane one)."""
        from dfagent_harness import moods
        from dfagent_harness import slab

        self.assertIs(slab._is_insane, moods.is_insane)



class TestNextSlabStepStoneZero(unittest.TestCase):
    """The stone-0 step (ghost-slab-stone-zero): the chain digs
    for stone instead of going silent, or logs the diagnosis
    when no stone-bearing site can be named. The plan comes
    from stone_dig.next_dig_plan on the §5 site shape — the
    same derivation the planner rule uses, not a hand-written
    box (the (97, 97, 175) stair / (94, 94, 174, 100, 100,
    174) room are the values the §5 agreement test pins)."""

    def _plan(self, **site_kw):
        site = {"stairs": (97, 97, 175),
                "room": (94, 94, 174, 100, 100, 174),
                "surface_z": 175}
        site.update(site_kw)
        plan = next_dig_plan(site)
        self.assertIsNotNone(plan)
        return plan

    def test_mason_missing_digs(self):
        summary = _summary(stone=0, mason=False)
        step = next_slab_step(
            summary, GHOST, [], {}, [[90, 90, 174]],
            dig_plan=self._plan(), dig_ready=True)
        self.assertEqual(step["goal_key"], "slab:dig")
        self.assertEqual(step["action"], "dig_to_completion")
        self.assertEqual(step["kwargs"]["box"],
                         [97, 97, 175, 97, 97, 175])
        self.assertEqual(step["kwargs"]["mode"], "down-stair")
        self.assertEqual(step["kwargs"]["surface_z"], 175)
        self.assertEqual(step["kwargs"]["entrance"], [97, 97])
        self.assertEqual(step["kwargs"]["buildings"],
                         summary["buildings"])
        self.assertIn(GHOST, step["decision"])
        self.assertIn("stone is 0u", step["reason"])

    def test_mason_present_digs(self):
        summary = _summary(stone=0)
        step = next_slab_step(
            summary, GHOST, [], {}, [],
            dig_plan=self._plan(), dig_ready=True)
        self.assertEqual(step["goal_key"], "slab:dig")
        self.assertEqual(step["action"], "dig_to_completion")
        self.assertEqual(step["kwargs"]["buildings"],
                         summary["buildings"])

    def test_deep_plan_digs(self):
        # The deep machine rides the same step: the plan, not
        # the stage, decides the box/mode.
        site = {"stairs": (97, 97, 175),
                "room": (94, 94, 174, 100, 100, 174),
                "surface_z": 175, "deep": True, "deep_xy": (96, 96),
                "deep_stage": "deep_room",
                "deep_room": (94, 94, 173, 100, 100, 173),
                "deep_room_centre_class": "soil"}
        plan = next_dig_plan(site)
        self.assertIsNotNone(plan)
        step = next_slab_step(
            _summary(stone=0), GHOST, [], {}, [],
            dig_plan=plan, dig_ready=True)
        self.assertEqual(step["goal_key"], "slab:dig")
        self.assertEqual(step["kwargs"]["mode"], "dig")
        self.assertEqual(step["kwargs"]["box"],
                         [94, 94, 173, 100, 100, 173])

    def test_no_plan_logs_diagnosis(self):
        step = next_slab_step(
            _summary(stone=0), GHOST, [], {}, [],
            dig_plan=None, dig_ready=True)
        self.assertEqual(step["goal_key"], "slab:dig:held")
        self.assertEqual(step["action"], "log")
        self.assertIn(GHOST, step["reason"])
        self.assertIn("stone is 0u", step["reason"])
        self.assertIn("dig down for stone", step["reason"])
        self.assertEqual(step["kwargs"]["message"], step["reason"])

    def test_gates_failing_stays_silent(self):
        # The §5 hold log names the blocker that tick; the chain
        # stays quiet instead of queueing a dig nobody can claim.
        self.assertIsNone(next_slab_step(
            _summary(stone=0), GHOST, [], {}, [],
            dig_plan=self._plan(), dig_ready=False))

    def test_no_ghost_stays_silent_with_plan(self):
        self.assertIsNone(next_slab_step(
            _summary(stone=0), None, [], {}, [],
            dig_plan=self._plan(), dig_ready=True))

    def test_malformed_plan_is_diagnosis_not_crash(self):
        for bad in ({"box": [97, 97, 175], "mode": "down-stair",
                     "surface_z": 175, "entrance": [97, 97]},
                    {"box": [97, 97, 175, 97, 97, 175], "mode": "",
                     "surface_z": 175, "entrance": [97, 97]},
                    {"box": [97, 97, 175, 97, 97, 175],
                     "mode": "down-stair", "surface_z": 175,
                     "entrance": [97]},
                    {"box": [97, 97, 175, 97, 97, 175],
                     "mode": "down-stair", "surface_z": True,
                     "entrance": [97, 97]},
                    "not-a-dict", None):
            with self.subTest(bad=bad):
                step = next_slab_step(
                    _summary(stone=0), GHOST, [], {}, [],
                    dig_plan=bad, dig_ready=True)
                self.assertIsNotNone(step)
                self.assertEqual(step["goal_key"], "slab:dig:held")
                self.assertEqual(step["action"], "log")

    def test_stone_present_ignores_dig_plan(self):
        step = next_slab_step(
            _summary(stone=1), GHOST, [], {}, [],
            dig_plan=self._plan(), dig_ready=True)
        self.assertEqual(step["goal_key"], "slab:make")



if __name__ == "__main__":
    unittest.main()
