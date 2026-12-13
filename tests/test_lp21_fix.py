"""LP-21 fix tests: the harness sees (and saves) an insane dwarf.

The diagnosis (tests/test_lp21_diagnosis.py, flipped by this fix)
proved the planner went silent when the sole citizen went insane:
dfhack.units.isCitizen(u) excludes insane dwarves unless passed
true, so the collect listed 0 citizens while Logem lived, and every
survival rule reads the citizen list. These tests pin the fix:

(a) the collect counts insane citizens (Lua call shape, pinned
    statically — no Lua interpreter exists offline) with the mood
    labelled, and non-citizens still excluded;
(b) the no-able-worker survival rule (1d) fires gather/brew/cook
    with zero able workers — never dig, never a labor toggle.
    VG-14 supersedes 1d for the SOLE-INSANE-citizen state: rule
    1d2 (last dwarf insane) fires instead, and no gather/brew/
    cook is queued for a dwarf who will not eat or drink. The
    1d behaviour itself is unchanged for two or more citizens
    and for a breaking-but-sane sole citizen;
(c) the dig-held log fires with dig_site=None;
(d) areas-warm failures are journaled, not swallowed, and the
    start-time warm populates the cache;
(e) the gather box anchors on the fort centre with an empty
    citizen list.

Plus the malformed-input table for the new rule (a citizen with
missing/non-dict stress, a non-int category, a non-dict citizen
record must not raise) and the empty-fort invariant (a genuinely
dead fort still decides nothing).
"""

import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_lp21_diagnosis import (  # noqa: E402
    DEEP_SITE,
    GATHER_BOX,
    LOGEM_BREAKING,
    LOGEM_INSANE,
    LOGEM_SANE,
    SITES,
    TRENDS_0422,
    TRENDS_0703,
    _logem,
    _state,
    _workshop,
)

from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402


def _shrub_field(shrubs):
    """probe_shrubs.lua compact field string for shrub dicts."""
    tokens = []
    for s in shrubs:
        pos = s["pos"]
        flags = ((1 if s["marked"] else 0)
                 + (2 if s.get("brewable") is True else 0)
                 + (4 if s.get("edible") is True else 0)
                 + (8 if s.get("dead") is True else 0))
        tokens.append(f"{pos[0]},{pos[1]},{pos[2]},{flags};")
    return "".join(tokens)
from dfagent_harness.planner import (  # noqa: E402
    _able_workers,
    _is_mood_insane,
    decide,
)

LUA_DIR = Path(__file__).resolve().parent.parent / "src" / "dfagent_harness" / "lua"

#: Trends that abstain everywhere (no falling stock): isolates the
#: survival rule from the trend rules.
TRENDS_QUIET = {"food": {"level": 19, "burn_rate": 0.0,
                         "days_left": None},
                "drink": {"level": 25, "burn_rate": 0.0,
                          "days_left": None}}


class LuaCollectTests(unittest.TestCase):
    """(a) The collect counts insane citizens (LP-21).

    No Lua interpreter exists offline, so the call shape is pinned
    statically: every citizen-classification call in the four
    collect files passes ``true``. The runtime half — that
    ``true`` drops ONLY the sanity check (visitors, animals,
    hostiles still excluded) — is the r8 Lua API doc, verified
    from the vendored tarball
    (third_party/downloads/dfhack-0.47.05-r8-Linux-64bit-gcc-7.tar.bz2,
    ``hack/docs/docs/dev/Lua API.txt``: "You can identify citizens,
    regardless of their sanity, by passing "true" as the optional
    second parameter"), and the live proof is the coordinator's
    (reload 04-22: tick 1 shows citizens=1).
    """

    #: file -> expected isCitizen(u, true) call count.
    #: VG-15: units.lua / units_lite.lua rose 2 -> 3 and
    #: status.lua / probe_fort_loaded.lua 1 -> 2 — the new dead
    #: branch also calls isCitizen(u, true) (the bucket is
    #: citizen-scoped).
    COLLECT_FILES = {"units.lua": 3, "units_lite.lua": 3,
                     "status.lua": 2, "probe_fort_loaded.lua": 2}

    def test_no_bare_iscitizen_call_remains(self):
        for name in self.COLLECT_FILES:
            text = (LUA_DIR / name).read_text()
            bare = re.findall(r"dfhack\.units\.isCitizen\(u\)", text)
            self.assertEqual(bare, [], f"{name} still calls "
                             "isCitizen(u) bare")
            counted = re.findall(
                r"dfhack\.units\.isCitizen\(u, true\)", text)
            self.assertEqual(len(counted), self.COLLECT_FILES[name],
                             f"{name}: expected "
                             f"{self.COLLECT_FILES[name]} "
                             "isCitizen(u, true) calls")

    def test_mood_label_still_emitted(self):
        # The planner tells an insane citizen from a sane one by
        # the mood field — the collect must keep emitting it.
        for name in ("units.lua", "units_lite.lua"):
            text = (LUA_DIR / name).read_text()
            self.assertIn("mood_name", text, name)

    def test_non_citizen_branch_uses_true(self):
        # The neither-citizen-nor-hostile re-check passes true too,
        # so an insane citizen is not misclassified as a visitor
        # or wildlife.
        for name in ("units.lua", "units_lite.lua"):
            text = (LUA_DIR / name).read_text()
            self.assertIn(
                "not dfhack.units.isCitizen(u, true)", text, name)


class SurvivalRuleTests(unittest.TestCase):
    """(b) The no-able-worker survival rule (1d) (LP-21).

    VG-14 supersedes 1d for the SOLE-INSANE-citizen state: rule
    1d2 (last dwarf insane) fires instead — no gather/brew/cook,
    and the decision says plainly the fort is lost unless the
    slab route is the lever. The tests below pin the new
    behaviour; the 1d behaviour itself is unchanged for two or
    more citizens (test_two_unable_citizens_still_no_dig_or_toggle)
    and for a breaking-but-sane sole citizen
    (test_breaking_sole_citizen_gathers_above_warn).
    """

    def test_insane_sole_citizen_last_dwarf_insane(self):
        # VG-14: the sole citizen is insane, so 1d2 fires instead
        # of 1d — no gather (food cannot save a dwarf who will
        # not eat), and with no ghost name, no stone and no slab
        # route the decision says plainly the fort is lost.
        state = _state([LOGEM_INSANE], 204216, 25, 0)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        by_goal = {d.goal_key: d for d in decisions}
        self.assertIn("survival:last-dwarf-insane", by_goal)
        self.assertEqual(
            by_goal["survival:last-dwarf-insane"].action, "log")
        self.assertIn("fort is lost",
                      by_goal["survival:last-dwarf-insane"].reason)
        self.assertNotIn("food:gather", by_goal)
        self.assertFalse([d for d in decisions
                          if d.action == "designate_gather"])
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])
        self.assertFalse([d for d in decisions
                          if d.action == "labor_toggle"])

    def test_breaking_sole_citizen_gathers_above_warn(self):
        # 04-22: food 19 / drink 26 sit above the warn lines and
        # the trends are comfortable, so no level/trend rule fires
        # — the gather comes from the survival rule alone.
        state = _state([LOGEM_BREAKING], 126939, 26, 19)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0422)
        by_goal = {d.goal_key: d for d in decisions}
        self.assertEqual(by_goal["food:gather"].action,
                         "designate_gather")
        self.assertIn("(no able worker)",
                      by_goal["food:gather"].decision)
        self.assertIn("no citizen able to work",
                      by_goal["food:gather"].reason)
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])
        self.assertFalse([d for d in decisions
                          if d.action == "labor_toggle"])

    def test_survival_brew_blocked_last_dwarf_insane(self):
        # VG-14: drink 3 (critical), sole citizen insane — rule
        # 2's brew and 1d's brew are both gated by 1d2. The only
        # survival decision is the last-dwarf-insane log; no brew
        # (or gather) is queued for a dwarf who will not drink.
        state = _state([LOGEM_INSANE], 204216, 3, 19)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_QUIET)
        by_goal = {d.goal_key: d for d in decisions}
        self.assertIn("survival:last-dwarf-insane", by_goal)
        self.assertNotIn("drink:brew", by_goal)
        self.assertNotIn("drink:gather", by_goal)
        self.assertFalse([d for d in decisions
                          if d.action == "queue_job"])
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])
        self.assertFalse([d for d in decisions
                          if d.action == "labor_toggle"])

    def test_survival_cook_blocked_last_dwarf_insane(self):
        # VG-14: food 0 (critical), kitchen present, sole citizen
        # insane — rule 2b's cook and 1d's cook are both gated by
        # 1d2. The only survival decision is the last-dwarf-insane
        # log; no meal is queued for a dwarf who will not eat.
        state = _state([LOGEM_INSANE], 204216, 25, 0)
        state["buildings"]["list"].append(
            _workshop(11, "Kitchen", 104, 104))
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_QUIET)
        by_goal = {d.goal_key: d for d in decisions}
        self.assertIn("survival:last-dwarf-insane", by_goal)
        self.assertNotIn("food:cook", by_goal)
        self.assertNotIn("food:gather", by_goal)
        self.assertFalse([d for d in decisions
                          if d.action == "queue_job"])
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])
        self.assertFalse([d for d in decisions
                          if d.action == "labor_toggle"])

    def test_survival_rule_silent_with_able_worker(self):
        # The control: a sane citizen can work, so the survival
        # rule stays out — no gather from it on the 04-22 fort.
        state = _state([LOGEM_SANE], 126939, 26, 19)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0422)
        goals = {d.goal_key for d in decisions}
        self.assertNotIn("food:gather", goals)
        self.assertNotIn("needs:no-able-worker", goals)

    def test_two_unable_citizens_still_no_dig_or_toggle(self):
        # An insane dwarf plus a highly-stressed one: still no
        # able worker, still no dig and no labor toggle.
        second = _logem(80000, 1, 1000, 1000, 1000, False)
        second["id"] = 5074
        second["name"] = "Udil"
        state = _state([LOGEM_INSANE, second], 204216, 25, 0)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        self.assertIn("food:gather",
                      {d.goal_key for d in decisions})
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])
        self.assertFalse([d for d in decisions
                          if d.action == "labor_toggle"])

    def test_empty_fort_still_silent(self):
        # A genuinely dead fort decides nothing — even with a dig
        # site and sites present. (The gather box is None here, as
        # in the diagnosis fixture: the trend/level gather rules
        # do not gate on citizens, so a dead fort handed a box
        # still gets a trend gather — pre-existing behaviour,
        # unchanged by this fix; see docs/integrations/INTEGRATION-LP21-fix.md.)
        state = _state([], 204216, 25, 0)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=None,
                           trends=TRENDS_0703)
        self.assertEqual(decisions, [])

    def test_no_gather_box_last_dwarf_insane(self):
        # VG-14: no able worker and nothing to queue (no kitchen,
        # drink above critical, no gather box) — the 1d log is
        # gone; 1d2 logs instead (the fort is lost; no slab
        # route), and the dig-held log still fires beside it.
        state = _state([LOGEM_INSANE], 204216, 25, 0)
        decisions = decide(state, manager=True, dig_site=None,
                           sites=None, gather_box=None,
                           trends=TRENDS_0703)
        by_goal = {d.goal_key: d for d in decisions}
        self.assertIn("survival:last-dwarf-insane", by_goal)
        self.assertEqual(
            by_goal["survival:last-dwarf-insane"].action, "log")
        self.assertNotIn("needs:no-able-worker", by_goal)
        self.assertEqual(by_goal["expansion:dig:held"].action, "log")


class DigHeldTests(unittest.TestCase):
    """(c) The dig-held log, decoupled from the dig site (LP-21)."""

    def test_dig_held_fires_with_dig_site_none(self):
        state = _state([LOGEM_BREAKING], 126939, 26, 19)
        decisions = decide(state, manager=True, dig_site=None,
                           sites=None, gather_box=None,
                           trends=TRENDS_0422)
        held = [d for d in decisions
                if d.goal_key == "expansion:dig:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")
        self.assertIn("at breaking point", held[0].reason)

    def test_dig_held_not_on_dead_fort(self):
        state = _state([], 204216, 25, 0)
        decisions = decide(state, manager=True, dig_site=None,
                           sites=None, gather_box=None,
                           trends=TRENDS_0703)
        self.assertEqual(decisions, [])

    def test_malformed_miner_record_holds_dig_without_raising(self):
        # A MINE holder whose stress record is unreadable: the old
        # code let dig_allowed raise TypeError out of decide().
        miner = dict(LOGEM_BREAKING)
        del miner["stress"]
        state = _state([miner], 126939, 26, 19)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0422)
        held = [d for d in decisions
                if d.goal_key == "expansion:dig:held"]
        self.assertEqual(len(held), 1)
        self.assertIn("unreadable", held[0].reason)


class AbleWorkerMalformedTests(unittest.TestCase):
    """Malformed-input table for the new rule (LP-21).

    Every shape a snapshot citizen can arrive in without being
    well-formed: the able check never raises, and an unreadable
    citizen never counts as hands (fail closed, as
    stress.classify).
    """

    def test_is_mood_insane_table(self):
        self.assertTrue(_is_mood_insane({"mood": 5}))
        self.assertTrue(_is_mood_insane({"mood": 6}))
        self.assertTrue(_is_mood_insane({"mood": 7}))
        self.assertTrue(_is_mood_insane({"mood_name": "Melancholy"}))
        self.assertTrue(_is_mood_insane({"mood_name": "Raving"}))
        self.assertTrue(_is_mood_insane({"mood_name": "Berserk"}))
        self.assertFalse(_is_mood_insane({"mood": -1,
                                          "mood_name": "none"}))
        self.assertFalse(_is_mood_insane({"mood": 0,
                                          "mood_name": "Fey"}))
        self.assertFalse(_is_mood_insane({"mood": "Berserk"}))
        self.assertFalse(_is_mood_insane({"mood": True}))
        # Either label alone is enough: a Berserk name with a
        # -1 mood int still counts as insane.
        self.assertTrue(_is_mood_insane({"mood_name": "Berserk",
                                         "mood": -1}))
        self.assertFalse(_is_mood_insane({}))
        self.assertFalse(_is_mood_insane(None))
        self.assertFalse(_is_mood_insane("Logem"))

    def test_able_workers_table(self):
        sane = {"id": 1, "stress": {"level": 0, "category": 3}}
        self.assertEqual(_able_workers([sane]), [sane])
        # Category <= 1, mood-insane, and every malformed shape:
        # none of them counts as hands.
        for bad in (
                {"id": 2, "stress": {"level": 0, "category": 1}},
                {"id": 3, "stress": {"level": 0, "category": 0}},
                {"id": 4, "mood": 7, "mood_name": "Berserk",
                 "stress": {"level": 0, "category": 3}},
                {"id": 5},
                {"id": 6, "stress": "high"},
                {"id": 7, "stress": {"category": "high"}},
                {"id": 8, "stress": {"category": True}},
                {"id": 9, "stress": {"category": 7}},
                {"id": 10, "stress": {"category": None}},
                "not a dict",
                None,
        ):
            with self.subTest(bad=bad):
                self.assertEqual(_able_workers([bad]), [])
        self.assertEqual(_able_workers(None), [])
        self.assertEqual(_able_workers("Logem"), [])
        # One able worker among the malformed still counts.
        self.assertEqual(_able_workers([{"id": 11}, sane]), [sane])

    def test_malformed_citizens_do_not_raise_decide(self):
        # Dict citizens with malformed stress records: decide()
        # never raises. (A NON-dict citizen entry used to raise
        # out of decide() too — assess_threat requires dict
        # citizens — but the military fail-loud track closed
        # that hole at the decide() boundary: the threat block
        # skips, the rest of the tick still decides. See
        # test_malformed_units_never_raise_decide below.)
        citizens = [{"id": 1, "stress": "high"},
                    {"id": 2, "stress": {"category": "high"}},
                    {"id": 3},
                    {"id": 4, "stress": {"category": True}},
                    {"id": 5, "mood": "Berserk"},
                    {"id": 6, "counters": "high"}]
        state = _state(citizens, 204216, 25, 0)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        # No able worker (nothing readable counts as hands), so
        # the survival gather fires — and decide() never raised.
        self.assertIn("food:gather",
                      {d.goal_key for d in decisions})

    # Malformed units shapes for the military fail-loud hole:
    # decide() calls assess_threat(state) every tick, and
    # assess_threat fails loudly (_require_list/_require_dict/
    # _pos3) on a non-list citizens/hostiles section, a non-dict
    # citizen/hostile entry, or a bad/missing hostile pos. The
    # fix is at the decide() boundary — the threat block skips
    # and the rest of the tick still decides — so military.py
    # keeps its deliberate fail-loud contract for direct
    # callers (tests/test_military.py TestMalformedInput still
    # pins the raises). Each shape below must decide without
    # raising, emit no threat decision, and still produce the
    # tick's other decisions (pre-fix, the raise escaped
    # decide() and Planner.tick() caught it as planner_error
    # with ZERO decisions for the tick).
    MALFORMED_UNITS_SHAPES = [
        # (label, units patch)
        ("citizens non-list int", {"citizens": 5}),
        ("citizens str", {"citizens": "ab"}),
        ("citizens non-dict entry", {"citizens": ["goblin"]}),
        ("citizens None entry", {"citizens": [None]}),
        ("citizen pos short", {"citizens": [
            {"id": 1, "pos": [97, 100]}]}),
        ("citizen pos str coord", {"citizens": [
            {"id": 1, "pos": ["x", 100, 175]}]}),
        ("citizen pos bool coord", {"citizens": [
            {"id": 1, "pos": [97, 100, True]}]}),
        ("hostiles non-list int", {"hostiles": 5}),
        ("hostiles str", {"hostiles": "goblin"}),
        ("hostile non-dict entry", {"hostiles": ["goblin"]}),
        ("hostile pos short", {"hostiles": [
            {"id": 9, "name": "Goblin", "race": "GOBLIN",
             "pos": [97, 100]}]}),
        ("hostile pos missing", {"hostiles": [
            {"id": 9, "name": "Goblin", "race": "GOBLIN"}]}),
        ("hostile pos None", {"hostiles": [
            {"id": 9, "name": "Goblin", "race": "GOBLIN",
             "pos": None}]}),
        ("hostile pos str coord", {"hostiles": [
            {"id": 9, "name": "Goblin", "race": "GOBLIN",
             "pos": ["x", 100, 175]}]}),
    ]

    def test_malformed_units_never_raise_decide(self):
        sane = LOGEM_SANE
        for label, patch in self.MALFORMED_UNITS_SHAPES:
            with self.subTest(label=label):
                state = _state([sane], 204216, 25, 0)
                state["units"].update(patch)
                decisions = decide(state, manager=True,
                                   dig_site=DEEP_SITE, sites=SITES,
                                   gather_box=GATHER_BOX,
                                   trends=TRENDS_0703)
                self.assertIsInstance(decisions, list)
                # No threat decision: the threat block skipped.
                self.assertNotIn(
                    "threat",
                    {d.domain for d in decisions})
                # The tick was not nuked: the rest of decide()
                # still ran (food 0 gathers — "food:gather" from
                # rule 1d with no able workers, "food:gather:trend"
                # from the trend rule with an able worker).
                self.assertTrue(
                    any(k.startswith("food:gather")
                        for k in {d.goal_key for d in decisions}),
                    {d.goal_key for d in decisions})

    def test_malformed_units_controls(self):
        # Boundary controls: these shapes already decided
        # pre-fix, and must keep deciding exactly as before.
        # units None reads as empty; units missing skips the
        # threat block (has_units False); a citizen with no pos
        # is the documented "distance unknown" shape.
        for label, patch in [
                ("citizen pos missing", {"citizens": [
                    {"id": 1, "pos": None}]}),
                ("citizen pos None hostile far", {"hostiles": [
                    {"id": 9, "name": "Eagle", "race": "BIRD_EAGLE",
                     "pos": [100, 100, 175]}]})]:
            with self.subTest(label=label):
                state = _state([LOGEM_SANE], 204216, 25, 0)
                state["units"].update(patch)
                decisions = decide(state, manager=True,
                                   dig_site=DEEP_SITE, sites=SITES,
                                   gather_box=GATHER_BOX,
                                   trends=TRENDS_0703)
                self.assertIsInstance(decisions, list)
        # units None reads as empty (no raise, no threat block
        # input to assess).
        state = _state([LOGEM_SANE], 204216, 25, 0)
        state["units"] = None
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        self.assertIsInstance(decisions, list)

    def test_wellformed_hostile_still_decides_threat(self):
        # Positive controls: the boundary guard must not neuter
        # the threat path on well-formed values. A near hostile
        # watches, a critical hostile holds paused. (Logem stands
        # at [143, 59, 175], so near is 7 tiles, critical 2.)
        near = {"id": 9, "name": "Goblin", "race": "GOBLIN",
                "pos": [150, 65, 175]}
        state = _state([LOGEM_SANE], 204216, 25, 0)
        state["units"]["hostiles"] = [near]
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        self.assertIn("threat:watch",
                      {d.goal_key for d in decisions})
        crit = {"id": 9, "name": "Goblin", "race": "GOBLIN",
                "pos": [145, 60, 175]}
        state = _state([LOGEM_SANE], 204216, 25, 0)
        state["units"]["hostiles"] = [crit]
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        self.assertIn("threat:hold",
                      {d.goal_key for d in decisions})


class AreasWarmTests(unittest.TestCase):
    """(d) Areas-warm failures are journaled (LP-21)."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
        daemon.server = mock.Mock()
        daemon.server.spatial_cache = {"areas": None}
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _daemon_errors(self, daemon):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == "daemon_error"]

    def test_derive_sites_warm_failure_is_journaled(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server.get_areas = mock.Mock(
                side_effect=RuntimeError("scan exploded"))
            try:
                out = daemon._derive_sites({})
                self.assertIsNone(out)
                errors = self._daemon_errors(daemon)
                self.assertEqual(len(errors), 1)
                self.assertIn("areas warm failed",
                              errors[0]["detail"])
                self.assertIn("scan exploded", errors[0]["detail"])
            finally:
                self._close(daemon)

    def test_derive_sites_warm_empty_is_journaled(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server.get_areas = mock.Mock(return_value={})
            try:
                self.assertIsNone(daemon._derive_sites({}))
                errors = self._daemon_errors(daemon)
                self.assertEqual(len(errors), 1)
                self.assertIn("areas warm returned no areas",
                              errors[0]["detail"])
            finally:
                self._close(daemon)

    def test_warm_areas_at_start_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            areas = {"surface_z": 175,
                     "areas": [{"kind": "surface", "id": 1}]}
            daemon.server.get_areas = mock.Mock(return_value=areas)
            try:
                self.assertTrue(daemon._warm_areas())
                warmed = [e for e in daemon.journal.recent_events()
                          if e["kind"] == "areas_warmed"]
                self.assertEqual(len(warmed), 1)
                self.assertIn("1 areas", warmed[0]["detail"])
            finally:
                self._close(daemon)

    def test_warm_areas_at_start_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server.get_areas = mock.Mock(
                side_effect=RuntimeError("scan exploded"))
            try:
                self.assertFalse(daemon._warm_areas())
                errors = self._daemon_errors(daemon)
                self.assertEqual(len(errors), 1)
                self.assertIn("areas warm failed at start",
                              errors[0]["detail"])
            finally:
                self._close(daemon)

    def test_warm_areas_already_warm_is_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            # Legit-empty, not poisoned: an empty list counts as
            # warm ONLY when stamped fort_loaded (2026-12-06) —
            # an unstamped empty list must re-warm, see
            # test_poisoned_empty_areas_cache.py.
            daemon.server.spatial_cache = {
                "areas": {"surface_z": 175, "areas": [],
                          "fort_loaded": True}}
            daemon.server.get_areas = mock.Mock()
            try:
                self.assertTrue(daemon._warm_areas())
                daemon.server.get_areas.assert_not_called()
                self.assertEqual(daemon.journal.recent_events(), [])
            finally:
                self._close(daemon)

    def test_warm_areas_no_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(),
                            state_dir=Path(tmp))
            try:
                self.assertFalse(daemon._warm_areas())
            finally:
                self._close(daemon)


class GatherBoxNoCitizenTests(unittest.TestCase):
    """(e) The gather box anchors on the fort centre with an empty
    citizen list (LP-21)."""

    def _daemon(self, tmp):
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _areas(self, surface_z=175):
        return {"surface_z": surface_z,
                "areas": [{"kind": "surface",
                           "bbox": {"x0": 0, "y0": 0,
                                    "x1": 192, "y1": 192}}]}

    def _shrub(self, x, y, z=175, marked=False, brewable=True):
        return {"pos": [x, y, z], "des": [x, y, z], "marked": marked,
                "species": "BILBERRY", "brewable": brewable}

    def test_empty_citizens_anchors_on_buildings(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            state = {"units": {"citizens": []},
                     "buildings": {"list": [
                         {"center": [97, 97, 175]},
                         {"center": [98, 98, 175]},
                         {"center": [96, 96, 175]}]}}
            shrubs = [self._shrub(100, 100), self._shrub(101, 100)]
            try:
                with mock.patch(
                        "dfagent_harness.actions._run_helper",
                        return_value={"ok": True,
                                      "field": _shrub_field(shrubs)}) as run:
                    box = daemon._derive_gather_box(state)
                self.assertEqual(run.call_args[0][2]["levels"], [175])
                self.assertEqual(box, (95, 95, 175, 105, 105, 175))
            finally:
                self._close(daemon)

    def test_empty_citizens_anchors_on_areas_without_buildings(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            state = {"units": {"citizens": []},
                     "buildings": {"list": []}}
            shrubs = [self._shrub(100, 100), self._shrub(101, 100)]
            try:
                with mock.patch(
                        "dfagent_harness.actions._run_helper",
                        return_value={"ok": True,
                                      "field": _shrub_field(shrubs)}) as run:
                    box = daemon._derive_gather_box(state)
                # The Surface bbox centre (96, 96) at the areas'
                # surface_z 175 — not a citizen position.
                self.assertEqual(run.call_args[0][2]["levels"], [175])
                self.assertEqual(box, (95, 95, 175, 105, 105, 175))
            finally:
                self._close(daemon)

    def test_empty_citizens_no_anchor_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            # No server, no buildings, no citizens: nothing to
            # anchor on — still None, and the probe never runs.
            state = {"units": {"citizens": []}}
            try:
                with mock.patch(
                        "dfagent_harness.actions._run_helper") as run:
                    self.assertIsNone(daemon._derive_gather_box(state))
                run.assert_not_called()
            finally:
                self._close(daemon)


if __name__ == "__main__":
    unittest.main()
