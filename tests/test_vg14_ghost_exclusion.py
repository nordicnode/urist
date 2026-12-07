"""VG-14 ghost exclusion in the collect (P0) — follow-up to LP-23.

Live grounding (LP-23 diagnosis, docs/integrations/INTEGRATION-LP23-diagnosis.md):
the 129-07-03 fort's "21 citizens" were 19 ghosts + Logem
(unit 5073, the sole LIVING citizen, insane) + Atîs (ghost
baby). The LP-21 fix's ``isCitizen(u, true)`` counts ghosts, so
every population count, distress list, bed target and "citizens"
claim was ghost-inflated, and the planner queued gather jobs for
a fort of ghosts while the one living dwarf starved, insane.

These tests pin the fix, in the same fail-without-the-fix style
as the LP-21 tests (a collect fixture with ghost units must list
0 living citizens for them; a snapshot fixture with 1 living +
20 ghosts must report them separately; the gate-2 check must
fail on ghosts-only):

(a) the collect partitions ghosts out of the citizen list (Lua
    call shape, pinned statically — no Lua interpreter exists
    offline): ``dfhack.units.isGhost`` before ``isCitizen`` in
    all four collect files, the ``ghosts``/``ghost_count`` lists
    emitted, the reconciliation including ghosts, the refuted
    "isCitizen is false for the dead" comment gone;
(b) ``find_ghosts`` reads the structural ``units.ghosts`` list
    first (the profession scan stays as the fallback for older
    states — and is still the documented cannot-work path on
    them);
(c) the snapshot reports living citizens separately from ghosts
    (Population line, Units ghost names), and ``state_summary``
    counts living only — so /v1/status population and gate 2
    (``is_fort_loaded``) read the LIVING count;
(d) the planner's rule 1d2 (last dwarf insane) fires the
    slab-or-accept-lost path instead of ghost-aimed gather jobs,
    and no survival rule queues food/drink for him;
(e) the "1 living citizen" P0 attention item fires first, ahead
    of the per-ghost items, so it survives the 8-item cap;
(f) the ``advance`` path reads the textviewer content BEFORE
    dismissing it, and journals it without ever claiming a cause
    of death (the fall page is static stock text).

Plus the malformed-input tables for the new code paths.
"""

import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_lp21_diagnosis import (  # noqa: E402
    DEEP_SITE,
    GATHER_BOX,
    LOGEM_INSANE,
    LOGEM_SANE,
    SITES,
    TRENDS_0703,
    _logem,
    _state,
)

from dfagent_harness import dialogs  # noqa: E402
from dfagent_harness.assembler import _ghost_line, _status, _units  # noqa: E402
from dfagent_harness.briefings import brief_for  # noqa: E402
from dfagent_harness.fort_reload import is_fort_loaded  # noqa: E402
from dfagent_harness.planner import decide, state_summary  # noqa: E402
from dfagent_harness.slab import find_ghosts  # noqa: E402
from dfagent_harness.survival import survival_attention_items  # noqa: E402

LUA_DIR = Path(__file__).resolve().parent.parent / "src" / "dfagent_harness" / "lua"

#: The 20 ghosts of the 129-07-03 fort (LP-23 diagnosis §2):
#: the 21-id citizen_new burst at tick 217193 minus Logem (5073,
#: living). Names as recorded there; Atîs (6241) is the ghost baby.
GHOST_IDS_NAMES = [
    (5408, "Rakust"), (5409, "Olon Medtobalod"), (5410, "Lòr"),
    (5411, "Zulban"), (5412, "Mestthos"), (5413, "Ral"),
    (1778, "Cog"), (2704, "Moldath"), (5678, "Amost"),
    (2232, "Bomrek"), (2672, "Kogan"), (5680, "Dastot"),
    (2485, "Solon"), (5082, "Catten"), (5068, "Olon Melbillûrit"),
    (5067, "Avuz"), (5065, "Mûthkat"), (5064, "Shorast"),
    (6241, "Atîs"), (6557, "Kikrost"),
]


def _ghost(uid, name, profession="Carpenter"):
    """One ghost record in the VG-14 collect shape: the compact
    record (id/name/race/profession/pos) plus kind/role."""
    return {"id": uid, "name": name, "race": "Dwarf",
            "profession": profession, "pos": [100, 100, 175],
            "kind": "ghost", "role": "haunting"}


def _ghosts20():
    return [_ghost(uid, name) for uid, name in GHOST_IDS_NAMES]


def _state_0703_with_ghosts():
    """The 129-07-03 state as the VG-14 collect reports it: 1
    living citizen (Logem, insane) + the 20 ghosts. Population
    and total are the 217193 snapshot's numbers (49 animals, 86
    active units)."""
    state = _state([LOGEM_INSANE], 204216, 25, 0)
    state["units"]["ghosts"] = _ghosts20()
    state["units"]["ghost_count"] = 20
    state["units"]["total_active_units"] = 86
    state["status"]["population"] = {
        "citizens": 1, "ghosts": 20, "jobless": 1, "animals": 49,
        "total_active_units": 86, "threats": 0}
    return state


def _code_lines(name):
    """Non-comment lines of a Lua file (a `--` line is a comment,
    never code — the VG-14 comments name isGhost in prose)."""
    out = []
    for line in (LUA_DIR / name).read_text().splitlines():
        if line.strip().startswith("--"):
            continue
        out.append(line)
    return "\n".join(out)


class LuaCollectTests(unittest.TestCase):
    """(a) The collect partitions ghosts out (LP-23 mechanism).

    No Lua interpreter exists offline, so the call shape is pinned
    statically. The runtime half — that ``dfhack.units.isGhost``
    is the ghost predicate — is the r8 Lua API doc in the vendored
    install (third_party/df_47_05/hack/docs/docs/dev/Lua API.txt:
    "The unit is a ghost"; isDead is isKilled-or-isGhost), and
    the symbol is in the vendored libdfhack.so
    (``_ZN6DFHack5Units7isGhostEPN2df4unitE``). The live proof is
    the coordinator's (04-22 restore: citizens=1, ghosts=20).
    """

    #: file -> expected isGhost(u) CODE calls (comments excluded).
    GHOST_FILES = {"units.lua": 2, "units_lite.lua": 2,
                   "status.lua": 1, "probe_fort_loaded.lua": 1}
    #: file -> expected isCitizen(u, true) calls (LP-21 pin).
    #: VG-15: units.lua / units_lite.lua rose 2 -> 3 — the new
    #: dead branch also calls isCitizen(u, true) (the bucket is
    #: citizen-scoped); status.lua / probe_fort_loaded.lua rose
    #: 1 -> 2 the same way.
    CITIZEN_FILES = {"units.lua": 3, "units_lite.lua": 3,
                     "status.lua": 2, "probe_fort_loaded.lua": 2}

    def test_isghost_call_shape(self):
        for name, want in self.GHOST_FILES.items():
            code = _code_lines(name)
            got = len(re.findall(r"dfhack\.units\.isGhost\(u\)", code))
            self.assertEqual(got, want,
                             f"{name}: expected {want} isGhost(u) "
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

    def test_ghost_check_precedes_citizen_check(self):
        # The ghost branch must come FIRST: isCitizen(u, true)
        # counts ghosts, so a ghost reaching the citizen block is
        # the LP-23 bug. VG-15: the citizen branch also carries
        # "and not isDead(u)" on its continuation line (the
        # killed-not-risen exclusion), so the pinned string is
        # the branch head and the tail is checked separately.
        for name in ("units.lua", "units_lite.lua"):
            code = _code_lines(name)
            ghost_at = code.find(
                "if dfhack.units.isGhost(u) and not is_host then")
            citizen_at = code.find(
                "elseif not is_host and dfhack.units.isCitizen(u, "
                "true)")
            self.assertGreater(ghost_at, -1, name)
            self.assertGreater(citizen_at, -1, name)
            self.assertLess(ghost_at, citizen_at, name)
            self.assertIn("not dfhack.units.isDead(u)",
                          code[citizen_at:citizen_at + 120], name)

    def test_ghosts_list_emitted_and_reconciled(self):
        for name in ("units.lua", "units_lite.lua"):
            text = (LUA_DIR / name).read_text()
            self.assertIn("ghosts = ghosts", text, name)
            self.assertIn("ghost_count = #ghosts", text, name)
            self.assertIn("#ghosts", text.split("reconciled")[1],
                          name)

    def test_status_population_has_ghosts(self):
        text = (LUA_DIR / "status.lua").read_text()
        self.assertIn("ghosts = ghosts", text)

    def test_probe_reports_ghosts(self):
        text = (LUA_DIR / "probe_fort_loaded.lua").read_text()
        self.assertIn("ghosts = n_ghost", text)
        # Gate 2 still gates on the living count only.
        self.assertIn("ok = n_cit > 0 and wagon >= 1", text)

    def test_refuted_comment_gone(self):
        # units.lua:18-20 claimed "a ghost is not a citizen
        # (isCitizen is false for the dead)" — refuted by the LP-23
        # live data for the true call. No collect file may still
        # carry it.
        for name in self.GHOST_FILES:
            text = (LUA_DIR / name).read_text()
            self.assertNotIn("isCitizen is false for the dead",
                             text, name)


class FindGhostsTests(unittest.TestCase):
    """(b) find_ghosts reads the structural list first."""

    def test_structural_list_read_first(self):
        state = _state_0703_with_ghosts()
        ghosts = find_ghosts(state)
        self.assertEqual(len(ghosts), 20)
        self.assertEqual([g["id"] for g in ghosts],
                         [uid for uid, _ in GHOST_IDS_NAMES])
        self.assertIn("Dastot", [g["name"] for g in ghosts])

    def test_structural_wins_over_profession_scan(self):
        # A state with BOTH a ghosts list and a "Ghostly "
        # profession record elsewhere: the structural list is the
        # answer (the profession scan is the fallback, not a
        # union — unioning would double-count).
        state = _state_0703_with_ghosts()
        state["units"]["visitors"] = [
            {"id": 9999, "name": "Somebody Else", "race": "Dwarf",
             "profession": "Ghostly Miner", "pos": [1, 2, 175]}]
        ghosts = find_ghosts(state)
        self.assertEqual(len(ghosts), 20)
        self.assertNotIn(9999, [g["id"] for g in ghosts])

    def test_profession_fallback_old_state(self):
        # A pre-VG-14 state (no ghosts list): the profession scan
        # still works where the prefix exists.
        state = {"units": {"citizens": [],
                           "visitors": [
                               {"id": 5410, "name": "Lòr",
                                "race": "Dwarf",
                                "profession": "Ghostly Carpenter",
                                "pos": [100, 100, 175]}]}}
        ghosts = find_ghosts(state)
        self.assertEqual(len(ghosts), 1)
        self.assertEqual(ghosts[0]["name"], "Lòr")

    def test_no_ghosts_empty(self):
        self.assertEqual(find_ghosts({}), [])
        self.assertEqual(find_ghosts({"units": {}}), [])
        self.assertEqual(find_ghosts({"units": {"citizens": []}}), [])
        self.assertEqual(find_ghosts(None), [])
        self.assertEqual(find_ghosts("Logem"), [])

    def test_malformed_ghosts_entries(self):
        state = {"units": {"ghosts": [
            {"id": 5410, "name": "Lòr", "race": "Dwarf",
             "pos": [100, 100, 175]},
            "not a dict",
            {"id": 5411, "name": "Zulban", "race": "Dwarf",
             "pos": "not a list"},
            {"id": 5412},
        ]}}
        ghosts = find_ghosts(state)
        self.assertEqual(len(ghosts), 3)
        self.assertIsNone(ghosts[1]["pos"])
        self.assertIsNone(ghosts[2]["name"])
        # A non-list ghosts value falls back to the profession
        # scan instead of raising.
        state = {"units": {"ghosts": "not a list",
                           "visitors": [
                               {"id": 5410, "name": "Lòr",
                                "race": "Dwarf",
                                "profession": "Ghostly Carpenter",
                                "pos": [100, 100, 175]}]}}
        self.assertEqual(len(find_ghosts(state)), 1)


class SnapshotTests(unittest.TestCase):
    """(c) The snapshot reports living separately from ghosts."""

    def test_status_living_plus_ghosts(self):
        text, short = _status(_state_0703_with_ghosts())
        self.assertIn("1 living citizens", text)
        self.assertIn("20 ghosts", text)
        self.assertNotIn("21 citizens", text)
        self.assertIn("49 animals", text)
        self.assertIn("86 active units", text)
        self.assertIn("1 living citizens", short)
        self.assertIn("20 ghosts", short)

    def test_status_no_ghosts_unchanged(self):
        # With no ghosts the line is byte-identical to before
        # (existing exact-match fixtures keep passing).
        text, short = _status(_state([LOGEM_SANE], 204216, 25, 0))
        self.assertEqual(
            text,
            "Population: 1 citizens (1 idle, 0 wounded), "
            "37 animals, 0 hostiles, 69 active units (reconciled).")
        self.assertEqual(short, "1 citizens, 0 hostiles")

    def test_units_names_ghosts(self):
        text, _short = _units(_state_0703_with_ghosts())
        self.assertIn("Units: 1 citizens.", text)
        self.assertIn("Ghosts (20):", text)
        self.assertIn("Dastot", text)
        self.assertIn("Lòr", text)
        self.assertIn("Atîs", text)

    def test_units_no_citizens_ghosts_only(self):
        state = _state_0703_with_ghosts()
        state["units"]["citizens"] = []
        text, short = _units(state)
        self.assertIn("Units: no living citizens.", text)
        self.assertIn("Ghosts (20):", text)
        self.assertIn("20 ghosts", short)

    def test_ghost_line_malformed(self):
        self.assertEqual(_ghost_line("not a list"), "")
        self.assertEqual(_ghost_line([]), "")
        self.assertEqual(_ghost_line(None), "")
        self.assertEqual(_ghost_line([{"name": 5}]),
                         "Ghosts (1).")
        many = [_ghost(6000 + i, f"Ghost{i}")
                for i in range(25)]
        line = _ghost_line(many)
        self.assertIn("Ghosts (25):", line)
        self.assertIn("and 5 more", line)

    def test_state_summary_living_count(self):
        summary = state_summary(_state_0703_with_ghosts())
        self.assertEqual(summary["citizens"], 1)
        self.assertEqual(summary["ghost_count"], 20)
        self.assertEqual([c["id"] for c in summary["citizen_list"]],
                         [5073])
        self.assertEqual(len(summary["ghosts"]), 20)

    def test_state_summary_ghosts_only(self):
        state = _state_0703_with_ghosts()
        state["units"]["citizens"] = []
        summary = state_summary(state)
        self.assertEqual(summary["citizens"], 0)
        self.assertEqual(summary["ghost_count"], 20)

    def test_state_summary_malformed_ghosts(self):
        state = _state_0703_with_ghosts()
        state["units"]["ghosts"] = "not a list"
        summary = state_summary(state)
        self.assertEqual(summary["ghosts"], [])
        self.assertEqual(summary["ghost_count"], 0)


class Gate2Tests(unittest.TestCase):
    """(c, gate 2) A fort of only ghosts must NOT pass
    ``is_fort_loaded``: /v1/status population is the LIVING
    count, so a ghosts-only fort reports population 0."""

    def test_ghosts_only_fails_gate(self):
        self.assertFalse(is_fort_loaded({"population": 0}))

    def test_one_living_passes_gate(self):
        self.assertTrue(is_fort_loaded({"population": 1}))

    def test_malformed_status_fails_gate(self):
        for bad in (None, {}, {"population": "1"},
                    {"population": True}, {"population": -1},
                    {"population": None}):
            with self.subTest(bad=bad):
                self.assertFalse(is_fort_loaded(bad))


class PlannerLastDwarfTests(unittest.TestCase):
    """(d) Rule 1d2: last dwarf insane — slab or accept lost."""

    def test_accept_lost_no_slab_route(self):
        # The 07-03 state as collected: no ghost name known, stone
        # 0, no mason — the decision says plainly the fort is
        # lost, and no gather/brew/cook is queued.
        state = _state([LOGEM_INSANE], 204216, 25, 0)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        by_goal = {d.goal_key: d for d in decisions}
        self.assertIn("survival:last-dwarf-insane", by_goal)
        log = by_goal["survival:last-dwarf-insane"]
        self.assertEqual(log.action, "log")
        self.assertEqual(log.priority, 1)
        self.assertIn("fort is lost", log.reason)
        self.assertIn("no ghost is known by name", log.reason)
        self.assertIn("Logem", log.reason)
        self.assertFalse([d for d in decisions
                          if d.action == "designate_gather"])
        self.assertFalse([d for d in decisions
                          if d.action == "queue_job"])
        self.assertFalse([d for d in decisions
                          if d.action == "dig_to_completion"])
        self.assertFalse([d for d in decisions
                          if d.action == "labor_toggle"])

    def test_slab_is_the_lever(self):
        # Stone 1 + a ghost name + workshop sites: the slab route
        # is the lever, named in the 1d2 log, and rule 4a queues
        # it this same tick. The first step is the mason's
        # workshop BUILD, not the MASON toggle: the sole citizen
        # is insane (Berserk), so _first_without_labor skips him
        # — the toggle would fail named at labor_toggle and the
        # chain would loop on it every tick — and the chain falls
        # through to the work step, the no-candidate behaviour
        # (VG-55: no labor gates the build, so the build is not
        # held for a labor nobody can take).
        state = _state_0703_with_ghosts()
        state["stocks"]["stone_units"] = 1
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703,
                           ghost_name="Dastot Thimshurushat")
        by_goal = {d.goal_key: d for d in decisions}
        log = by_goal["survival:last-dwarf-insane"]
        self.assertIn("slab route is the lever", log.reason)
        self.assertIn("build a mason's workshop "
                      "(memorial for Dastot Thimshurushat)",
                      log.reason)
        self.assertNotIn("slab:mason:labor", by_goal)
        self.assertIn("slab:mason", by_goal)
        mason = by_goal["slab:mason"]
        self.assertEqual(mason.action, "build_workshop")
        self.assertEqual(mason.kwargs["kind"], "mason")
        self.assertIn("Dastot", mason.reason)
        self.assertFalse([d for d in decisions
                          if d.action == "designate_gather"])
        self.assertFalse([d for d in decisions
                          if d.action == "queue_job"])

    def test_ghost_name_from_state_list(self):
        # decide() with no ghost_name param: the effective name
        # comes from the state's own ghosts list, so the slab
        # route still fires (1d2 and 4a never disagree). The
        # step is the mason build, not the MASON toggle — the
        # sole citizen is insane, so no toggle names him.
        state = _state_0703_with_ghosts()
        state["stocks"]["stone_units"] = 1
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        by_goal = {d.goal_key: d for d in decisions}
        self.assertNotIn("slab:mason:labor", by_goal)
        self.assertIn("slab:mason", by_goal)
        self.assertIn("Rakust", by_goal["slab:mason"].reason)

    def test_slab_in_progress_not_lost(self):
        # A slab job already queued: the route is in progress, not
        # blocked — the log must not claim the fort is lost.
        state = _state([LOGEM_INSANE], 204216, 25, 0)
        state["jobs"]["list"].append(
            {"type": "ConstructSlab", "id": 5900,
             "pos": [100, 100, 175], "suspend": False})
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703,
                           ghost_name="Dastot Thimshurushat")
        by_goal = {d.goal_key: d for d in decisions}
        log = by_goal["survival:last-dwarf-insane"]
        self.assertIn("already being made", log.reason)
        self.assertNotIn("fort is lost", log.reason)
        self.assertFalse([d for d in decisions
                          if d.action == "designate_gather"])

    def test_two_living_one_insane_still_gathers(self):
        # Control: two living citizens, one insane, NEITHER able
        # to work — 1d2 needs exactly one, so rule 1d still fires
        # its gather (the LP-21 behaviour for this state).
        second = _logem(80000, 1, 1000, 1000, 1000, False)
        second["id"] = 5074
        second["name"] = "Udil"
        state = _state([LOGEM_INSANE, second], 204216, 25, 0)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        goals = {d.goal_key for d in decisions}
        self.assertNotIn("survival:last-dwarf-insane", goals)
        self.assertIn("food:gather", goals)

    def test_sane_sole_citizen_no_branch(self):
        state = _state([LOGEM_SANE], 204216, 25, 0)
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        goals = {d.goal_key for d in decisions}
        self.assertNotIn("survival:last-dwarf-insane", goals)

    def test_malformed_ghosts_do_not_raise(self):
        state = _state([LOGEM_INSANE], 204216, 25, 0)
        state["units"]["ghosts"] = "not a list"
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        self.assertIn("survival:last-dwarf-insane",
                      {d.goal_key for d in decisions})
        state = _state([LOGEM_INSANE], 204216, 25, 0)
        state["units"]["ghosts"] = [
            {"name": 5}, "junk",
            {"name": "Dastot", "pos": "not a list"}]
        decisions = decide(state, manager=True, dig_site=DEEP_SITE,
                           sites=SITES, gather_box=GATHER_BOX,
                           trends=TRENDS_0703)
        self.assertIn("survival:last-dwarf-insane",
                      {d.goal_key for d in decisions})


class AttentionTests(unittest.TestCase):
    """(e) "1 living citizen" is a P0 attention item, first."""

    def test_one_living_citizen_p0_first(self):
        state = _state_0703_with_ghosts()
        summary = state_summary(state)
        ghosts = find_ghosts(state)
        items = survival_attention_items(summary, {}, [], ghosts)
        self.assertEqual(len(items), 21)
        first = items[0]
        self.assertEqual(first["kind"], "last_living_citizen")
        self.assertEqual(first["priority"], 1)
        self.assertIn("Only 1 living citizen left", first["text"])
        self.assertIn("Logem", first["text"])
        self.assertIn("insane", first["text"])
        self.assertIn("20 ghost(s)", first["text"])
        self.assertEqual(first["briefing_kind"],
                         "last_living_citizen")
        # The twenty ghost items follow, each naming one ghost.
        self.assertEqual([it["kind"] for it in items[1:]],
                         ["ghost"] * 20)
        self.assertIn("Rakust", items[1]["text"])
        self.assertIn("Dastot",
                      " ".join(it["text"] for it in items[1:]))

    def test_one_living_sane_citizen_item(self):
        state = _state([LOGEM_SANE], 204216, 25, 0)
        summary = state_summary(state)
        items = survival_attention_items(summary, {}, [], [])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["kind"], "last_living_citizen")
        self.assertIn("Only 1 living citizen left", items[0]["text"])
        self.assertNotIn("insane", items[0]["text"])

    def test_two_living_no_item(self):
        second = _logem(50000, 3, 1000, 1000, 1000, False)
        second["id"] = 5074
        state = _state([LOGEM_SANE, second], 204216, 25, 0)
        summary = state_summary(state)
        items = survival_attention_items(summary, {}, [], [])
        self.assertEqual(items, [])

    def test_zero_living_no_item(self):
        state = _state([], 204216, 25, 0)
        summary = state_summary(state)
        items = survival_attention_items(summary, {}, [], _ghosts20())
        kinds = [it["kind"] for it in items]
        self.assertNotIn("last_living_citizen", kinds)

    def test_malformed_summary_no_raise(self):
        self.assertEqual(
            survival_attention_items(None, {}, [], []), [])
        self.assertEqual(
            survival_attention_items("Logem", {}, [], []), [])
        self.assertEqual(
            survival_attention_items({"citizens": "1"}, {}, [], []),
            [])
        # citizens==1 but the list unreadable: the item still
        # fires, unnamed — the count is the signal.
        items = survival_attention_items(
            {"citizens": 1, "citizen_list": "not a list"},
            {}, [], [])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["kind"], "last_living_citizen")

    def test_briefing_exists(self):
        briefing = brief_for("last_living_citizen")
        self.assertIsNotNone(briefing)
        for key in ("what", "matters", "options", "cost"):
            self.assertIn(key, briefing)
            self.assertTrue(briefing[key])


class _FakeClient:
    """Records run_lua_json calls; returns canned results by code."""

    def __init__(self, capture=None, dismiss=None):
        self.calls: list[str] = []
        self.capture = capture
        self.dismiss = dismiss

    def run_lua_json(self, code, timeout=15.0):
        self.calls.append(code)
        if "page_filename" in code:
            return dict(self.capture) if self.capture is not None \
                else {"ok": False, "reason": "not a textviewer"}
        if "screen.dismiss" in code:
            return dict(self.dismiss) if self.dismiss is not None \
                else {"is_dismissed": True,
                      "vs": "viewscreen_textviewerst"}
        return {"ok": True}


FALL_CAPTURE = {
    "ok": True, "screen": "viewscreen_textviewerst",
    "focus": "textviewer", "title": "  Withered  ",
    "page_filename": "data/announcement/end3",
    "text": ("Withered\nYour settlement has crumbled to its end."),
    "line_count": 2, "static_page": True,
}


class DialogsTests(unittest.TestCase):
    """(f) The advance path reads the textviewer BEFORE dismissing."""

    def test_read_textviewer_normalizes(self):
        client = _FakeClient(capture=FALL_CAPTURE)
        out = dialogs.read_textviewer(client)
        self.assertEqual(out["title"], "  Withered  ")
        self.assertEqual(out["page_filename"],
                         "data/announcement/end3")
        self.assertTrue(out["static_page"])
        self.assertIn("crumbled to its end", out["text"])
        self.assertEqual(out["line_count"], 2)
        self.assertTrue(out["ok"])
        # The Lua sent reads the documented fields.
        sent = "\n".join(client.calls)
        self.assertIn("page_filename", sent)
        self.assertIn("src_text", sent)
        self.assertIn("vs.title", sent)

    def test_read_textviewer_malformed(self):
        # A non-dict result reads as a failed capture, never a raise.
        client = _FakeClient()
        client.run_lua_json = lambda code, timeout=15.0: "not a dict"
        out = dialogs.read_textviewer(client)
        self.assertFalse(out["ok"])
        # Wrong-typed fields read as absent, never a raise.
        bad = {"ok": True, "title": 123, "page_filename": ["end3"],
               "text": 5, "line_count": "2", "static_page": "yes"}
        client = _FakeClient(capture=bad)
        out = dialogs.read_textviewer(client)
        self.assertIsNone(out["title"])
        self.assertIsNone(out["page_filename"])
        self.assertEqual(out["text"], "")
        self.assertEqual(out["line_count"], 0)
        self.assertFalse(out["static_page"])

    def test_dismiss_current_captures_before_dismiss(self):
        calls: list[str] = []

        def _capture(client):
            calls.append("capture")
            return dict(FALL_CAPTURE)

        client = _FakeClient()

        def _dismiss(code, timeout=15.0):
            calls.append("dismiss")
            return {"is_dismissed": True,
                    "vs": "viewscreen_textviewerst"}

        client.run_lua_json = _dismiss
        with mock.patch.object(dialogs, "current_focus",
                               side_effect=["textviewer",
                                            "dwarfmode/Default"]), \
                mock.patch.object(dialogs, "read_textviewer",
                                  side_effect=_capture), \
                mock.patch("dfagent_harness.actions.get_paused",
                           return_value=True), \
                mock.patch("dfagent_harness.actions.set_paused"), \
                mock.patch("time.sleep"):
            audit = dialogs.dismiss_current(client)
        self.assertEqual(calls, ["capture", "dismiss"])
        self.assertEqual(audit["textviewer"], FALL_CAPTURE)
        self.assertTrue(audit["dismissed"])
        self.assertTrue(audit["removed"])

    def test_dismiss_current_no_capture_off_textviewer(self):
        client = _FakeClient()
        with mock.patch.object(dialogs, "current_focus",
                               side_effect=["dwarfmode/Default",
                                            "dwarfmode/Default"]), \
                mock.patch.object(dialogs, "read_textviewer") as cap, \
                mock.patch("dfagent_harness.actions.get_paused",
                           return_value=True), \
                mock.patch("dfagent_harness.actions.set_paused"), \
                mock.patch("time.sleep"):
            audit = dialogs.dismiss_current(client)
        cap.assert_not_called()
        self.assertNotIn("textviewer", audit)

    def test_dismiss_current_capture_failure_does_not_block(self):
        client = _FakeClient()
        with mock.patch.object(dialogs, "current_focus",
                               side_effect=["textviewer",
                                            "dwarfmode/Default"]), \
                mock.patch.object(dialogs, "read_textviewer",
                                  side_effect=RuntimeError("RPC down")), \
                mock.patch("dfagent_harness.actions.get_paused",
                           return_value=True), \
                mock.patch("dfagent_harness.actions.set_paused"), \
                mock.patch("time.sleep"):
            audit = dialogs.dismiss_current(client)
        self.assertFalse(audit["textviewer"]["ok"])
        self.assertTrue(audit["dismissed"])

    def test_journal_detail_carries_capture(self):
        audit = {"focus": "textviewer",
                 "focus_after": "dwarfmode/Default",
                 "dismissed": True, "removed": True,
                 "textviewer": dict(FALL_CAPTURE)}
        detail = dialogs.journal_detail(audit)
        self.assertIn("  Withered  ", detail)
        self.assertIn("data/announcement/end3", detail)
        self.assertIn("crumbled to its end", detail)
        self.assertIn("not an epitaph", detail)
        # And never claims a cause of death.
        self.assertNotIn("thirst", detail)
        self.assertNotIn("starvation", detail)

    def test_journal_detail_plain_without_capture(self):
        audit = {"focus": "textviewer",
                 "focus_after": "dwarfmode/Default",
                 "dismissed": True, "removed": True}
        detail = dialogs.journal_detail(audit)
        self.assertEqual(
            detail,
            "textviewer -> dwarfmode/Default "
            "(dismissed=True, removed=True)")
        self.assertEqual(dialogs.journal_detail("not a dict"),
                         "dialog dismissed (unreadable audit)")

    def test_journal_detail_truncates_long_text(self):
        capture = dict(FALL_CAPTURE)
        capture["text"] = "x" * 2001
        capture["static_page"] = False
        audit = {"focus": "textviewer",
                 "focus_after": "dwarfmode/Default",
                 "dismissed": True, "removed": True,
                 "textviewer": capture}
        detail = dialogs.journal_detail(audit)
        self.assertIn("… (truncated)", detail)
        self.assertNotIn("[static data/announcement page", detail)


if __name__ == "__main__":
    unittest.main()
