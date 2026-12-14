"""Safety-net extremis band (RR3-5 remainder2): rules 1d2
(last-dwarf-insane), 1e0 (imminent-break guard), 1d
(no able worker), 1e2 (construction boundary), 1e3
(game-suspended construction).

These lived in decide() only: on model ticks the guard
reason boosted relief but never journaled, a
no-able-worker fort's P1 cook/brew/gather waited for the
escalation ladder, a pending workshop construction never
got its boundary suspend, a game-suspended construction
stayed silent, and a last-dwarf-insane fort died
unjournaled. The blocks are shared helpers now
(_last_dwarf_insane_decisions/_break_guard_decisions/
_no_able_worker_decisions/_construction_boundary_decisions/
_suspended_construction_decisions); decide() runs them
whole (parity pinned below and by the existing LP-21/
VG-14/VG-34/VG-35b suites), the net carries them in
decide() order after threat, before the level chains.
The diagnosis logs journal on model ticks (distress
precedent); 1e3's blocked log is rate-limited by tick()'s
logged set off the merged list.

Fixtures: the live observe dump (7 citizens, year 306,
year_tick 21290) with targeted mutations, healthy by
default (drink/eat 60) so each family fires on its own
signal, mirroring test_safety_net_remainder.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.planner import (  # noqa: E402
    Decision,
    _safety_net_decisions,
    decide,
)

FIXTURE = (Path(__file__).resolve().parent
           / "fixtures" / "observe-athelunol.json")
BOX = (70, 87, 175, 92, 98, 175)
SITES = {"workshop_sites": [(97, 96, 175), (96, 96, 175)],
         "bed_sites": [(92, 90, 175)],
         "farm_site": (90, 95, 175),
         "food_stockpile_box": (93, 87, 176, 97, 91, 176),
         "wood_stockpile_box": (93, 92, 176, 97, 96, 176),
         "stone_stockpile_box": (93, 92, 176, 97, 96, 176)}
DIG_SITE = {"stairs": (90, 90, 175),
            "room": (88, 88, 174, 94, 94, 174)}
CANCEL_EVENT = {
    "type": "job_cancelled", "severity": "warn", "urgency": 1,
    "tick": 21290, "year": 306,
    "data": {"text": "Udil Sodelkosh cancels Gather Plants: "
                     "No path or no plants"}}


def staged(drink=60, eat=60,
           shops=("Still", "Carpenters", "Kitchen")):
    state = json.loads(FIXTURE.read_text())
    state["stocks"].update(
        drink_units=drink, empty_barrels=6,
        wood_units=20, stone_units=20, food_units=eat,
        edible_raw_units=eat, prepared_meal_units=0,
        food_stacks=6, raw_food_stacks=6, cookable_stacks=6,
        brewable_stacks=9)
    state["stocks"]["by_material"] = [
        {"type": "PLANT", "units": 18,
         "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL"}]
    for i, subtype in enumerate(shops):
        state["buildings"]["list"].append({
            "id": 10 + i, "type": "Workshop", "subtype": subtype,
            "x1": 88, "y1": 85, "x2": 90, "y2": 87, "z": 175,
            "center": [89, 86, 175], "construction_stage": 3,
            "jobs": 0, "contained_items": 0})
    return state


def net(state, model=(), **kw):
    kw.setdefault("manager", True)
    kw.setdefault("gather_box", BOX)
    kw.setdefault("dig_site", DIG_SITE)
    events = kw.pop("events", None)
    return _safety_net_decisions(state, events, SITES,
                                 list(model), **kw)


def by_key(rows, key):
    return [d for d in rows if d.goal_key == key]


def no_able(state, category=1):
    for c in state["units"]["citizens"]:
        c["stress"]["category"] = category
    return state


def construction_state(suspended=False):
    """One sane citizen chained on PickupEquipment while a
    Still construction (unmapped kind: any sane citizen is
    able, VG-55) pends — the VG-34 live shape."""
    state = staged()
    state["units"]["citizens"] = state["units"]["citizens"][:1]
    citizen = state["units"]["citizens"][0]
    citizen["job"] = {"type": "PickupEquipment", "id": 5754,
                      "pos": [91, 91, 175]}
    citizen["idle"] = False
    state["buildings"]["list"].append({
        "id": 23, "type": "Workshop", "subtype": "Still",
        "x1": 105, "y1": 105, "x2": 107, "y2": 107, "z": 175,
        "center": [106, 106, 175], "construction_stage": 0,
        "jobs": 1, "contained_items": 0})
    state["jobs"]["list"] = [
        {"id": 5754, "type": "PickupEquipment",
         "pos": [91, 91, 175], "suspend": False},
        {"id": 6001, "type": "ConstructBuilding",
         "pos": [106, 106, 175], "suspend": suspended}]
    return state


class LastDwarfInsaneNetTests(unittest.TestCase):
    def _state(self):
        state = staged()
        state["units"]["citizens"] = \
            state["units"]["citizens"][:1]
        citizen = state["units"]["citizens"][0]
        citizen["mood"] = 7
        citizen["mood_name"] = "Berserk"
        return state

    def test_diagnosis_log_rides_net(self):
        rows = by_key(net(self._state()),
                      "survival:last-dwarf-insane")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action, "log")
        self.assertEqual(rows[0].priority, 1)
        self.assertEqual(rows[0].decider, "rule")
        self.assertEqual(rows[0].fallback_reason, "safety_net")
        self.assertIn("Berserk", rows[0].reason)

    def test_no_survival_chain_for_insane_dwarf(self):
        # The level chains stay gated: no brew/cook/gather
        # is queued for a dwarf who will not eat or drink.
        state = self._state()
        state["stocks"]["drink_units"] = 0
        state["stocks"]["edible_raw_units"] = 0
        keys = {d.goal_key for d in net(state)}
        self.assertIn("survival:last-dwarf-insane", keys)
        self.assertFalse(keys & {"drink:brew", "food:cook",
                                 "drink:gather", "food:gather"})

    def test_blocked_key_skips(self):
        rows = net(self._state(),
                   blocked=frozenset(
                       {"survival:last-dwarf-insane"}))
        self.assertEqual(
            by_key(rows, "survival:last-dwarf-insane"), [])

    def test_sane_last_dwarf_silent(self):
        state = staged()
        state["units"]["citizens"] = \
            state["units"]["citizens"][:1]
        self.assertEqual(
            by_key(net(state), "survival:last-dwarf-insane"),
            [])


class BreakGuardNetTests(unittest.TestCase):
    def _state(self):
        state = staged()
        state["units"]["citizens"][0]["stress"]["category"] = 0
        return state

    def test_guard_log_rides_net(self):
        rows = by_key(net(self._state(), events=[CANCEL_EVENT]),
                      "needs:break-guard")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action, "log")
        self.assertEqual(rows[0].priority, 1)
        self.assertEqual(rows[0].decider, "rule")
        self.assertIn("cancels Gather Plants", rows[0].reason)

    def test_guard_silent_without_trigger(self):
        self.assertEqual(
            by_key(net(self._state()), "needs:break-guard"), [])

    def test_guard_silent_when_last_dwarf_insane(self):
        state = self._state()
        state["units"]["citizens"] = \
            state["units"]["citizens"][:1]
        citizen = state["units"]["citizens"][0]
        citizen["mood"] = 7
        citizen["mood_name"] = "Berserk"
        rows = net(state, events=[CANCEL_EVENT])
        self.assertEqual(by_key(rows, "needs:break-guard"), [])
        self.assertEqual(
            len(by_key(rows, "survival:last-dwarf-insane")), 1)


class NoAbleWorkerNetTests(unittest.TestCase):
    def test_brew_rides_net_once(self):
        # 1d's brew suppresses the level chain's copy: one
        # brew row, the 1d one (P1, no-able-worker reason).
        rows = by_key(net(no_able(staged(drink=3))), "drink:brew")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action, "queue_job")
        self.assertEqual(rows[0].priority, 1)
        self.assertIn("no able worker", rows[0].decision)
        self.assertEqual(rows[0].decider, "rule")

    def test_cook_rides_net(self):
        rows = by_key(net(no_able(staged(eat=3), category=0)),
                      "food:cook")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].priority, 1)
        self.assertIn("no able worker", rows[0].decision)

    def test_gather_rides_net(self):
        state = no_able(staged(drink=3, eat=3, shops=()))
        rows = [d for d in net(state)
                if d.action == "designate_gather"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].priority, 1)
        self.assertIn("no able worker", rows[0].decision)

    def test_held_log_journals(self):
        state = no_able(staged(drink=3, eat=3, shops=()),
                        category=0)
        rows = by_key(net(state, gather_box=None),
                      "needs:no-able-worker")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action, "log")
        self.assertEqual(rows[0].priority, 1)

    def test_able_worker_silent(self):
        # One able citizen: 1d stands down (the level chain
        # owns the brew, without the no-able-worker reason).
        state = no_able(staged(drink=3))
        state["units"]["citizens"][0]["stress"]["category"] = 3
        rows = by_key(net(state), "drink:brew")
        self.assertEqual(len(rows), 1)
        self.assertNotIn("no able worker", rows[0].decision)

    def test_model_brew_suppresses(self):
        model = [Decision(2, "needs", "brew", "model brew",
                          "queue_job",
                          {"building_id": 10, "job": "brew",
                           "count": 1},
                          goal_key="llm:brew")]
        rows = by_key(net(no_able(staged(drink=3)), model=model),
                      "drink:brew")
        self.assertEqual(rows, [])

    def test_blocked_key_skips(self):
        rows = net(no_able(staged(drink=3)),
                   blocked=frozenset({"drink:brew"}))
        self.assertEqual(by_key(rows, "drink:brew"), [])


class ConstructionBoundaryNetTests(unittest.TestCase):
    def test_suspend_rides_net(self):
        rows = by_key(net(construction_state()),
                      "needs:construction-suspend:15196")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action, "suspend_job")
        self.assertEqual(rows[0].kwargs,
                         {"job_id": 5754, "unit": 15196})
        self.assertEqual(rows[0].priority, 2)
        self.assertEqual(rows[0].decider, "rule")

    def test_resume_rides_net(self):
        # Construction cleared; the map's suspended job
        # resumes from the net exactly as from decide().
        state = construction_state()
        state["jobs"]["list"] = [
            {"id": 5754, "type": "PickupEquipment",
             "pos": [91, 91, 175], "suspend": True}]
        rows = by_key(
            net(state, construction_suspended={15196: {5754}}),
            "needs:construction-resume:15196")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action, "resume_job")

    def test_model_suspend_same_job_suppresses(self):
        model = [Decision(2, "needs", "suspend", "model",
                          "suspend_job",
                          {"job_id": 5754, "unit": 15196},
                          goal_key="llm:suspend")]
        rows = by_key(net(construction_state(), model=model),
                      "needs:construction-suspend:15196")
        self.assertEqual(rows, [])

    def test_blocked_key_skips(self):
        rows = net(construction_state(),
                   blocked=frozenset(
                       {"needs:construction-suspend:15196"}))
        self.assertEqual(
            by_key(rows, "needs:construction-suspend:15196"),
            [])


class SuspendedConstructionNetTests(unittest.TestCase):
    def test_blocked_log_rides_net(self):
        rows = by_key(
            net(construction_state(suspended=True)),
            "needs:construction-suspended-blocked:6001")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action, "log")
        self.assertEqual(rows[0].decider, "rule")

    def test_already_logged_silent(self):
        # tick() records the log into the logged set off the
        # merged list; threaded back in, the net stays
        # silent until the suspension clears.
        rows = net(construction_state(suspended=True),
                   logged_suspended_constructions={6001})
        self.assertEqual(
            by_key(rows,
                   "needs:construction-suspended-blocked:6001"),
            [])

    def test_resume_on_reachable_verdict(self):
        rows = by_key(
            net(construction_state(suspended=True),
                suspended_reachable={6001}),
            "needs:construction-suspended-resume:6001")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action, "resume_job")

    def test_no_resume_without_verdict(self):
        rows = net(construction_state(suspended=True))
        self.assertEqual(
            by_key(rows,
                   "needs:construction-suspended-resume:6001"),
            [])


class MalformedInputTests(unittest.TestCase):
    def test_malformed_threading_fails_closed(self):
        # Garbage slab/logged/reachable inputs degrade to
        # no extremis row or the plain diagnosis — never a
        # dead tick, never a guessed resume.
        rows = net(construction_state(suspended=True),
                   ghost_name=42, engraved_slabs="many",
                   slab_site="here",
                   logged_suspended_constructions="logged",
                   suspended_reachable="reachable")
        self.assertEqual(
            by_key(rows,
                   "needs:construction-suspended-resume:6001"),
            [])
        state = staged()
        state["units"]["citizens"] = \
            state["units"]["citizens"][:1]
        citizen = state["units"]["citizens"][0]
        citizen["mood"] = 7
        citizen["mood_name"] = "Berserk"
        rows = by_key(net(state, ghost_name=42,
                          engraved_slabs=None, slab_site=object()),
                      "survival:last-dwarf-insane")
        self.assertEqual(len(rows), 1)


class DecideParityTests(unittest.TestCase):
    """decide() still emits each family whole — the
    extraction moved the blocks, it did not change them
    (full-output parity vs origin/main was verified by
    script over 8 staged states; these pin the rows)."""

    def _decide(self, state, **kw):
        kw.setdefault("manager", True)
        kw.setdefault("sites", SITES)
        kw.setdefault("gather_box", BOX)
        kw.setdefault("dig_site", DIG_SITE)
        return decide(state, **kw)

    def test_decide_rows(self):
        rows = self._decide(no_able(staged(drink=3)))
        brew = by_key(rows, "drink:brew")
        self.assertEqual(len(brew), 1)
        self.assertIn("no able worker", brew[0].decision)

        state = staged()
        state["units"]["citizens"][0]["stress"]["category"] = 0
        rows = self._decide(state, events=[CANCEL_EVENT])
        self.assertEqual(
            len(by_key(rows, "needs:break-guard")), 1)

        rows = self._decide(construction_state())
        self.assertEqual(
            len(by_key(rows,
                       "needs:construction-suspend:15196")), 1)

        rows = self._decide(construction_state(suspended=True),
                            suspended_reachable={6001})
        self.assertEqual(
            len(by_key(
                rows,
                "needs:construction-suspended-resume:6001")), 1)


if __name__ == "__main__":
    unittest.main()
