"""VG-15 dead-not-risen exclusion in the collect (P0) — follow-up
to VG-14 / LP-23.

Live grounding (coordinator probe, dfhack-run, named ids,
2026-11-30 02:20-02:23 UTC, main fort, year 129 tick 126939,
active_total 69): VG-14 excluded ghosts (isGhost) from the
citizen count, but ``dfhack.units.isCitizen(u, true)`` ALSO counts
DEAD units that have not risen as ghosts. Of the 21 units passing
isCitizen(u, true), only Logem Uzolònul (unit 5073) is actually
alive (ghost=false, killed=false, dead=false). 8 are ghosts
(ghost=true, killed=false, dead=true). 12 are KILLED non-ghosts
(ghost=false, killed=true, dead=true) — the dead-not-risen below.
The snapshot therefore still reported "13 living citizens" (13x
inflated), /v1/status population read 13, gate 2 passed on a
wrong count, the P0 "Only 1 living citizen left" attention item
did not fire, and planner rule 1d2 did not fire. The arithmetic
that closes the proof: 8 ghosts + 12 killed-not-yet-risen at
04-22 = 20 ghosts at 07-03 (LP-23).

The snapshot's exception needs for Rakust ("hungry, very
thirsty") and Ral ("very hungry") are frozen counters on dead
records and do NOT prove life — needs are never a liveness
signal, and these tests pin that the dead never appear as
distressed exceptions.

These tests pin the fix, in the same fail-without-the-fix style
as the VG-14 tests (a collect fixture with killed non-ghost units
must list 0 living citizens for them; a snapshot fixture with 1
living + 12 dead + 11 ghosts must report them separately; the
gate-2 check must fail on a dead-not-risen-only fort):

(a) the collect partitions the dead-not-risen out of the citizen
    list (Lua call shape, pinned statically — no Lua interpreter
    exists offline): ``dfhack.units.isDead`` between the ghost
    and citizen branches in all four collect files, the
    ``dead``/``dead_count`` lists emitted, the reconciliation
    including the dead, the citizen branch requiring
    ``not isDead``;
(b) the snapshot reports living citizens separately from ghosts
    AND dead (Population line, Units dead names, compact form),
    and ``state_summary`` counts living only — so /v1/status
    population and gate 2 (``is_fort_loaded``) read the LIVING
    count, and the jobless/idle count is living-only too;
(c) the planner's rule 1d fires its gather for the breaking sole
    citizen with the dead present (no 1d2), rule 1d2 fires once
    he goes insane (no gather/brew/cook), and a dead-only fort
    decides nothing;
(d) the "1 living citizen" P0 attention item fires first on the
    1-living-with-dead state, ahead of the per-ghost items, and
    never names a dead dwarf as living.

Plus the malformed-input tables for the new code paths.
"""

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_lp21_diagnosis import (  # noqa: E402
    DEEP_SITE,
    GATHER_BOX,
    LOGEM_BREAKING,
    LOGEM_INSANE,
    SITES,
    TRENDS_0422,
    TRENDS_0703,
    _logem,
    _state,
)
from test_vg14_ghost_exclusion import _ghost  # noqa: E402

from dfagent_harness.assembler import (  # noqa: E402
    _dead_line,
    _status,
    _units,
    _units_compact,
)
from dfagent_harness.fort_reload import is_fort_loaded  # noqa: E402
from dfagent_harness.planner import decide, state_summary  # noqa: E402
from dfagent_harness.slab import find_ghosts  # noqa: E402
from dfagent_harness.survival import survival_attention_items  # noqa: E402

LUA_DIR = Path(__file__).resolve().parent.parent / "src" / "dfagent_harness" / "lua"

#: The 12 killed-not-yet-risen citizens of the 129-04-22 fort
#: (coordinator probe, named ids, 2026-11-30): ghost=false,
#: killed=true, dead=true. All 12 are ghosts by 07-03 (LP-23's
#: 20 ghosts are these 12 + the 8 already risen at 04-22).
DEAD_IDS_NAMES = [
    (5408, "Rakust Cattenaval"), (5413, "Ral Dalzatolin"),
    (1778, "Cog Letmossazir"), (2704, "Moldath Talinnomal"),
    (5678, "Amost Kùsushat"), (2672, "Kogan Tekkudrigòth"),
    (2485, "Solon Bimlegon"), (5068, "Olon Melbillùbrit"),
    (5067, "Avuz Nishzuntûr"), (5064, "Shorast Bomrekishen"),
    (6241, "Atîs Ginettun"), (6557, "Kikrost Ingishkonad"),
]

#: The 8 already-risen ghosts at 04-22: LP-23's 20 ghosts minus
#: the 12 dead-not-risen above. These are the ghosts the probe
#: found among the 21 isCitizen-passing units.
GHOSTS_0422_IDS_NAMES = [
    (5409, "Olon Medtobalod"), (5410, "Lòr"), (5411, "Zulban"),
    (5412, "Mestthos"), (2232, "Bomrek"), (5680, "Dastot"),
    (5082, "Catten Tiristkol"), (5065, "Mûthkat"),
]


def _dead(uid, name, profession="Carpenter"):
    """One dead-not-risen record in the VG-15 collect shape: the
    compact record (id/name/race/profession/pos) plus kind/role."""
    return {"id": uid, "name": name, "race": "Dwarf",
            "profession": profession, "pos": [100, 100, 175],
            "kind": "dead", "role": "dead"}


def _dead12():
    return [_dead(uid, name) for uid, name in DEAD_IDS_NAMES]


def _ghosts_0422():
    """The 11 ghosts the live snapshot is expected to report at
    04-22: the 8 named above, plus the 3 ghosts in active that do
    NOT pass isCitizen(u, true) — the isGhost-first branch already
    catches those, which is why VG-14 reported them. Their live
    identities are now confirmed (coordinator probe, dfhack-run,
    2026-11-30 02:38 UTC, main fort, tick 126939): Äs (5407),
    Litast (1700), Sazir (5679) — all isCit=false, so the earlier
    stand-ins (ids 9001-9003) are replaced by the real records."""
    ghosts = [_ghost(uid, name)
              for uid, name in GHOSTS_0422_IDS_NAMES]
    ghosts.extend([
        _ghost(5407, "Äs Oslanlumash Vathezoddom"),
        _ghost(1700, "Litast Aknùbònul"),
        _ghost(5679, "Sazir Zozstukos Ralûthtûrdug"),
    ])
    return ghosts


def _state_0422_with_dead(logem=LOGEM_BREAKING):
    """The 129-04-22 state as the VG-15 collect reports it: 1
    living citizen (Logem) + 11 ghosts + 12 dead-not-risen.
    Population and total are the 126939 snapshot's numbers (37
    animals, 69 active units); the 8 units in no listed class
    are wildlife/livestock/visitors/hostiles the probe did not
    enumerate."""
    state = _state([logem], 126939, 26, 19)
    state["units"]["ghosts"] = _ghosts_0422()
    state["units"]["ghost_count"] = 11
    state["units"]["dead"] = _dead12()
    state["units"]["dead_count"] = 12
    state["units"]["total_active_units"] = 69
    state["status"]["population"] = {
        "citizens": 1, "ghosts": 11, "dead": 12, "jobless": 1,
        "animals": 37, "total_active_units": 69, "threats": 0}
    return state


def _code_lines(name):
    """Non-comment lines of a Lua file (a `--` line is a comment,
    never code — the VG-15 comments name isDead in prose)."""
    out = []
    for line in (LUA_DIR / name).read_text().splitlines():
        if line.strip().startswith("--"):
            continue
        out.append(line)
    return "\n".join(out)


class LuaCollectTests(unittest.TestCase):
    """(a) The collect partitions the dead-not-risen out.

    No Lua interpreter exists offline, so the call shape is pinned
    statically. The runtime half — that ``dfhack.units.isDead``
    is the dead predicate — is the r8 Lua API doc in the vendored
    install (third_party/df_47_05/hack/docs/docs/dev/Lua API.txt:
    "The unit is completely dead and passive, or a ghost.
    Equivalent to dfhack.units.isKilled(unit) or
    dfhack.units.isGhost(unit)"; isKilled is "The unit has been
    killed"). Why ``not isDead`` and not ``not isKilled and not
    isGhost``: isDead is exactly that disjunction in one
    doc-grounded predicate, so one check covers both dead
    classes and a future caller cannot forget half of it.
    """

    #: file -> expected isDead(u) CODE calls (comments excluded):
    #: the dead branch plus the belt-and-braces ``not isDead``
    #: on the citizen branch.
    # shelter-sealing 2026-12-13: +1 each in units/units_lite/
    # status — dead invaders excluded from hostiles/threats.
    DEAD_FILES = {"units.lua": 3, "units_lite.lua": 3,
                  "status.lua": 3, "probe_fort_loaded.lua": 2}
    #: file -> expected isGhost(u) CODE calls (VG-14 pin,
    #: unchanged by VG-15).
    GHOST_FILES = {"units.lua": 2, "units_lite.lua": 2,
                   "status.lua": 1, "probe_fort_loaded.lua": 1}
    #: file -> expected isCitizen(u, true) calls (LP-21 pin):
    #: 3 in the units files (citizen branch + dead branch +
    #: neither-branch re-check), 2 in the status/probe files
    #: (citizen branch + dead branch).
    CITIZEN_FILES = {"units.lua": 3, "units_lite.lua": 3,
                     "status.lua": 2, "probe_fort_loaded.lua": 2}

    def test_isdead_call_shape(self):
        for name, want in self.DEAD_FILES.items():
            code = _code_lines(name)
            got = len(re.findall(r"dfhack\.units\.isDead\(u\)", code))
            self.assertEqual(got, want,
                             f"{name}: expected {want} isDead(u) "
                             f"code calls, got {got}")
            bare = re.findall(r"dfhack\.units\.isCitizen\(u\)", code)
            self.assertEqual(bare, [], f"{name} still calls "
                             "isCitizen(u) bare")
            counted = len(re.findall(
                r"dfhack\.units\.isCitizen\(u, true\)", code))
            self.assertEqual(counted, self.CITIZEN_FILES[name],
                             f"{name}: expected "
                             f"{self.CITIZEN_FILES[name]} "
                             "isCitizen(u, true) calls")
            ghosts = len(re.findall(r"dfhack\.units\.isGhost\(u\)",
                                    code))
            self.assertEqual(ghosts, self.GHOST_FILES[name],
                             f"{name}: expected "
                             f"{self.GHOST_FILES[name]} "
                             "isGhost(u) calls")

    def test_dead_branch_between_ghost_and_citizen(self):
        # Ghost first (risen), dead second (killed-not-risen),
        # citizen last — and the citizen branch itself requires
        # not isDead, so it is living-only even if the branches
        # are ever reordered.
        for name in ("units.lua", "units_lite.lua"):
            code = _code_lines(name)
            ghost_at = code.find(
                "if dfhack.units.isGhost(u) and not is_host then")
            dead_at = code.find(
                "elseif not is_host and dfhack.units.isDead(u)")
            citizen_at = code.find(
                "elseif not is_host and dfhack.units.isCitizen(u, "
                "true)")
            self.assertGreater(ghost_at, -1, name)
            self.assertGreater(dead_at, -1, name)
            self.assertGreater(citizen_at, -1, name)
            self.assertLess(ghost_at, dead_at, name)
            self.assertLess(dead_at, citizen_at, name)
            # The citizen branch's "not isDead" sits on its
            # continuation line.
            self.assertIn("not dfhack.units.isDead(u)",
                          code[citizen_at:citizen_at + 120], name)
        for name in ("status.lua", "probe_fort_loaded.lua"):
            code = _code_lines(name)
            ghost_at = code.find("if dfhack.units.isGhost(u) then")
            dead_at = code.find("elseif dfhack.units.isDead(u)")
            citizen_at = code.find(
                "elseif dfhack.units.isCitizen(u, true)")
            self.assertGreater(ghost_at, -1, name)
            self.assertGreater(dead_at, -1, name)
            self.assertGreater(citizen_at, -1, name)
            self.assertLess(ghost_at, dead_at, name)
            self.assertLess(dead_at, citizen_at, name)
            self.assertIn("and not dfhack.units.isDead(u)", code,
                          name)

    def test_dead_list_emitted_and_reconciled(self):
        for name in ("units.lua", "units_lite.lua"):
            text = (LUA_DIR / name).read_text()
            self.assertIn("dead = dead", text, name)
            self.assertIn("dead_count = #dead", text, name)
            self.assertIn("#dead", text.split("reconciled")[1],
                          name)

    def test_status_population_has_dead(self):
        text = (LUA_DIR / "status.lua").read_text()
        self.assertIn("dead = dead", text)

    def test_probe_reports_dead(self):
        text = (LUA_DIR / "probe_fort_loaded.lua").read_text()
        self.assertIn("dead = n_dead", text)
        # Gate 2 still gates on the living count only.
        self.assertIn("ok = n_cit > 0 and wagon >= 1", text)


class SnapshotTests(unittest.TestCase):
    """(b) The snapshot reports living, ghosts, and dead
    separately — and the dead never read as distressed."""

    def test_status_living_plus_ghosts_plus_dead(self):
        text, short = _status(_state_0422_with_dead())
        self.assertIn("1 living citizens", text)
        self.assertIn("11 ghosts", text)
        self.assertIn("12 dead", text)
        self.assertIn("37 animals", text)
        self.assertIn("69 active units", text)
        self.assertNotIn("13 citizens", text)
        self.assertNotIn("21 citizens", text)
        self.assertEqual(short, "1 living citizens, 11 ghosts, "
                         "12 dead, 0 hostiles")

    def test_status_dead_only_no_ghosts(self):
        # Dead alone (no ghosts) still earns the "living"
        # qualifier — the count is disambiguated whenever any
        # dead class exists.
        state = _state_0422_with_dead()
        state["units"]["ghosts"] = []
        state["units"]["ghost_count"] = 0
        text, short = _status(state)
        self.assertIn("1 living citizens", text)
        self.assertIn("12 dead", text)
        self.assertNotIn("ghosts", text)
        self.assertEqual(short, "1 living citizens, 12 dead, "
                         "0 hostiles")

    def test_status_empty_dead_list_unchanged(self):
        # An explicit empty dead list renders exactly as before
        # (the VG-14 ghosts-only and no-ghost fixtures keep
        # passing byte-identically).
        state = _state([LOGEM_INSANE], 204216, 25, 0)
        state["units"]["dead"] = []
        state["units"]["dead_count"] = 0
        text, short = _status(state)
        self.assertEqual(
            text,
            "Population: 1 citizens (1 idle, 1 wounded), "
            "37 animals, 0 hostiles, 69 active units (reconciled).")
        self.assertEqual(short, "1 citizens, 0 hostiles")

    def test_status_jobless_is_living_only(self):
        # status.lua's jobless count sits inside the citizen
        # branch: the 12 dead (jobless corpses, no current job)
        # must not inflate it. The Population line's idle count
        # is computed from the citizens list only, so it reads
        # 1 (Logem, idle) — never 13.
        text, _short = _status(_state_0422_with_dead())
        self.assertIn("(1 idle, 1 wounded)", text)

    def test_units_names_dead_and_no_dead_exceptions(self):
        # The dead are named in their own line, and their frozen
        # need counters never surface as distress: the dead
        # records here carry Rakust's and Ral's frozen counters
        # (hunger/thirst far past the exception thresholds), and
        # still no Exceptions section appears for a healthy sole
        # citizen — needs are not a liveness signal.
        healthy = _logem(5000, 3, 1000, 1000, 1000, False)
        state = _state_0422_with_dead(logem=healthy)
        for d in state["units"]["dead"]:
            d["counters"] = {"hunger": 99999, "thirst": 99999,
                             "sleepiness": 99999}
            d["stress"] = {"level": 99999, "category": 0}
        text, _short = _units(state)
        self.assertIn("Units: 1 citizens.", text)
        self.assertIn("Ghosts (11):", text)
        self.assertIn("Dead — not yet risen (12):", text)
        self.assertIn("Rakust Cattenaval", text)
        self.assertIn("Ral Dalzatolin", text)
        self.assertIn("No citizen is distressed, wounded, or "
                      "dangerously needy.", text)
        self.assertNotIn("Exceptions", text)
        # Each dead name appears exactly once (in the dead line).
        self.assertEqual(text.count("Rakust Cattenaval"), 1)
        self.assertEqual(text.count("Ral Dalzatolin"), 1)

    def test_units_no_citizens_dead_only(self):
        state = _state_0422_with_dead()
        state["units"]["citizens"] = []
        state["units"]["ghosts"] = []
        state["units"]["ghost_count"] = 0
        text, short = _units(state)
        self.assertIn("Units: no living citizens.", text)
        self.assertIn("Dead — not yet risen (12):", text)
        self.assertIn("Rakust Cattenaval", text)
        self.assertEqual(short, "0 citizens, 12 dead")

    def test_units_no_citizens_ghosts_and_dead(self):
        state = _state_0422_with_dead()
        state["units"]["citizens"] = []
        text, short = _units(state)
        self.assertIn("Units: no living citizens.", text)
        self.assertIn("Ghosts (11):", text)
        self.assertIn("Dead — not yet risen (12):", text)
        self.assertEqual(short, "0 citizens, 11 ghosts, 12 dead")

    def test_dead_line_malformed(self):
        self.assertEqual(_dead_line("not a list"), "")
        self.assertEqual(_dead_line([]), "")
        self.assertEqual(_dead_line(None), "")
        self.assertEqual(_dead_line([{"name": 5}]),
                         "Dead — not yet risen (1).")
        many = [_dead(6000 + i, f"Dead{i}") for i in range(25)]
        line = _dead_line(many)
        self.assertIn("Dead — not yet risen (25):", line)
        self.assertIn("and 5 more", line)

    def test_units_compact_with_dead(self):
        self.assertEqual(
            _units_compact(_state_0422_with_dead()),
            "Units: 1 living citizens, 11 ghosts, 12 dead "
            "(compacted to counts).")

    def test_state_summary_partition(self):
        summary = state_summary(_state_0422_with_dead())
        self.assertEqual(summary["citizens"], 1)
        self.assertEqual(summary["ghost_count"], 11)
        self.assertEqual(summary["dead_count"], 12)
        self.assertEqual([c["id"] for c in summary["citizen_list"]],
                         [5073])
        self.assertEqual([d["id"] for d in summary["dead"]],
                         [uid for uid, _ in DEAD_IDS_NAMES])
        self.assertEqual(len(summary["ghosts"]), 11)

    def test_state_summary_malformed_dead(self):
        state = _state_0422_with_dead()
        state["units"]["dead"] = "not a list"
        summary = state_summary(state)
        self.assertEqual(summary["dead"], [])
        self.assertEqual(summary["dead_count"], 0)
        self.assertEqual(summary["citizens"], 1)

    def test_find_ghosts_ignores_dead(self):
        # The dead-not-risen are not ghosts yet: find_ghosts
        # returns exactly the 11 ghosts, never the 12 dead (their
        # professions carry no "Ghostly " prefix, and the
        # structural list is the answer).
        ghosts = find_ghosts(_state_0422_with_dead())
        self.assertEqual(len(ghosts), 11)
        self.assertNotIn(5408, [g["id"] for g in ghosts])
        self.assertNotIn(6241, [g["id"] for g in ghosts])

    def test_status_malformed_dead_no_raise(self):
        state = _state_0422_with_dead()
        state["units"]["dead"] = "not a list"
        text, short = _status(state)
        self.assertIn("1 living citizens", text)
        self.assertIn("11 ghosts", text)
        self.assertNotIn("dead", text)
        self.assertEqual(short, "1 living citizens, 11 ghosts, "
                         "0 hostiles")
        state = _state_0422_with_dead()
        state["units"]["dead"] = [
            {"name": 5}, "junk",
            {"name": "Rakust Cattenaval", "pos": "not a list"}]
        text, _short = _units(state)
        self.assertIn("Dead — not yet risen (3):", text)
        self.assertIn("Rakust Cattenaval", text)


class Gate2Tests(unittest.TestCase):
    """(b, gate 2) A fort of only dead-not-risen must NOT pass
    ``is_fort_loaded``: /v1/status population is the LIVING
    count, so it reports population 0."""

    def test_dead_only_fails_gate(self):
        state = _state_0422_with_dead()
        state["units"]["citizens"] = []
        summary = state_summary(state)
        self.assertEqual(summary["citizens"], 0)
        self.assertFalse(
            is_fort_loaded({"population": summary["citizens"]}))

    def test_one_living_with_dead_passes_gate(self):
        summary = state_summary(_state_0422_with_dead())
        self.assertEqual(summary["citizens"], 1)
        self.assertTrue(
            is_fort_loaded({"population": summary["citizens"]}))

    def test_status_route_reads_living_count(self):
        # The /v1/status seam: routes_health returns
        # ``"population": s["citizens"]`` from state_summary, so
        # the state_summary living count IS the /v1/status
        # population — no code change was needed there, and this
        # pins the seam against a future rewire.
        routes = (Path(__file__).resolve().parent.parent / "src"
                  / "dfagent_harness" / "server" / "routes_health.py")
        self.assertIn('"population": s["citizens"]',
                      routes.read_text())
        self.assertEqual(
            state_summary(_state_0422_with_dead())["citizens"], 1)


class PlannerTests(unittest.TestCase):
    """(c) Rules 1d / 1d2 on the 1-living-with-dead state."""

    def test_breaking_sole_citizen_with_dead_fires_1d(self):
        # 04-22 as restored: Logem breaking (category 0, mood
        # none) — rule 1d fires its food gather, exactly as the
        # LP-21 test expects for this state, and the 12 dead + 11
        # ghosts change nothing: no 1d2, still no dig, no labor
        # toggle.
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0422)
        by_goal = {d.goal_key: d for d in decisions}
        # + expansion:food-stockpile since food-buffer-rot
        # (no food pile in this state, verified box in SITES).
        self.assertEqual(set(by_goal),
                         {"food:gather", "needs:distress",
                          "expansion:dig:held",
                          "burial:order", "well:site:held",
                          "pump:site:held",
                          "expansion:food-stockpile"})  # G1+R2-12
        self.assertEqual(by_goal["food:gather"].action,
                         "designate_gather")
        self.assertNotIn("survival:last-dwarf-insane", by_goal)
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])
        self.assertFalse([d for d in decisions
                          if d.action == "labor_toggle"])

    def test_insane_sole_citizen_with_dead_fires_1d2(self):
        # The same fort once Logem goes insane (t163527 on the
        # deterministic replay): 1d2 replaces 1d, no
        # gather/brew/cook is queued, and the reason names the
        # 11 ghosts — never a dead dwarf.
        state = _state_0422_with_dead(logem=LOGEM_INSANE)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        by_goal = {d.goal_key: d for d in decisions}
        self.assertIn("survival:last-dwarf-insane", by_goal)
        log = by_goal["survival:last-dwarf-insane"]
        self.assertEqual(log.action, "log")
        self.assertIn("11 ghost(s)", log.reason)
        self.assertNotIn("Rakust", log.reason)
        self.assertNotIn("Ral", log.reason)
        self.assertFalse([d for d in decisions
                          if d.action == "designate_gather"])
        self.assertFalse([d for d in decisions
                          if d.action == "queue_job"])

    def test_slab_route_names_ghost_not_dead(self):
        # Stone 1 + the state's own ghost list: the slab route
        # is the lever, and the mason reason names a ghost from
        # the list (the first: Olon Medtobalod) — never a dead
        # dwarf, who is not a ghost yet. The step is the mason
        # build, not the MASON toggle: the sole citizen is
        # insane, so no toggle names him.
        state = _state_0422_with_dead(logem=LOGEM_INSANE)
        state["stocks"]["stone_units"] = 1
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        by_goal = {d.goal_key: d for d in decisions}
        self.assertNotIn("slab:mason:labor", by_goal)
        self.assertIn("slab:mason", by_goal)
        self.assertIn("Olon Medtobalod",
                      by_goal["slab:mason"].reason)
        self.assertNotIn("Rakust",
                         by_goal["slab:mason"].reason)

    def test_dead_only_fort_decides_nothing(self):
        # A genuinely dead fort decides nothing — the 12 dead
        # and 11 ghosts must not revive any rule. Inputs mirror
        # the LP-21 zero-citizen test: no dig site, no sites, no
        # gather box (the daemon derives none with no citizens).
        # NOTE (pre-existing, not VG-15): if a caller hands
        # decide() a gather box for a citizen-less fort, the
        # trend rule still fires food:gather:trend — verified on
        # the no-dead shape too. The trend rules never check
        # citizens; that is out of this fix's scope.
        state = _state_0422_with_dead()
        state["units"]["citizens"] = []
        decisions = decide(state, manager=True, dig_site=None,
                           sites=None, gather_box=None,
                           trends=TRENDS_0703)
        self.assertEqual(decisions, [])


class AttentionTests(unittest.TestCase):
    """(d) "1 living citizen" is a P0 attention item on the
    1-living-with-dead state, first."""

    def test_one_living_with_dead_p0_first(self):
        state = _state_0422_with_dead(logem=LOGEM_INSANE)
        summary = state_summary(state)
        ghosts = find_ghosts(state)
        items = survival_attention_items(summary, {}, [], ghosts)
        self.assertEqual(len(items), 12)
        first = items[0]
        self.assertEqual(first["kind"], "last_living_citizen")
        self.assertEqual(first["priority"], 1)
        self.assertIn("Only 1 living citizen left", first["text"])
        self.assertIn("Logem", first["text"])
        self.assertIn("insane", first["text"])
        self.assertIn("11 ghost(s)", first["text"])
        # The dead are named nowhere in the item: they are not
        # living citizens and not ghosts yet.
        self.assertNotIn("Rakust", first["text"])
        self.assertNotIn("Ral", first["text"])
        # The eleven ghost items follow, each naming one ghost.
        self.assertEqual([it["kind"] for it in items[1:]],
                         ["ghost"] * 11)
        self.assertIn("Olon Medtobalod", items[1]["text"])
        self.assertIn("Dastot",
                      " ".join(it["text"] for it in items[1:]))

    def test_one_living_breaking_with_dead_item(self):
        state = _state_0422_with_dead(logem=LOGEM_BREAKING)
        summary = state_summary(state)
        items = survival_attention_items(summary, {}, [], [])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["kind"], "last_living_citizen")
        self.assertIn("Only 1 living citizen left", items[0]["text"])
        self.assertNotIn("insane", items[0]["text"])

    def test_dead_only_no_p0_item(self):
        state = _state_0422_with_dead()
        state["units"]["citizens"] = []
        summary = state_summary(state)
        ghosts = find_ghosts(state)
        items = survival_attention_items(summary, {}, [], ghosts)
        kinds = [it["kind"] for it in items]
        self.assertNotIn("last_living_citizen", kinds)


if __name__ == "__main__":
    unittest.main()
