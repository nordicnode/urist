"""Safety-net threat/seal/shelter steps (safety-net-threat).

The threat block (seal locks, Shelter burrow/alert, shelter
door lock + wall-seal, stand-down, sealable-shelter route)
lived in decide() only, so on model ticks (qwen4 primary) no
threat step fired deterministically: the daemon siege window
only shortened the advance to ~150 ticks (more model ticks,
not deterministic steps) and the survival-escalation ladder's
candidates are food/drink only. Zokunthob fell to a siege
once already. The net now carries the actionable half of the
shared _threat_decisions rule, first in net order, at
survival priority (threat P1/P2 budget).

Fixtures are the live observe dump (7 citizens at ~(92-95,
92-99, 42), wagon only, no burrows, alerts Inactive/
Active-Training, civ_alert_idx 0) with targeted mutations in
the live shapes the shelter tests pin (hostile {id, race,
pos}; Door building with forbidden; Shelter burrow {id, name,
tiles, units, bbox}; shelter room [98,95,41,100,97,41] behind
doorway (97,96,41) for stairs (96,96,42)).
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.planner import (  # noqa: E402
    Decision,
    _is_survival_decision,
    _merge_safety_net,
    _safety_net_decisions,
    decide,
)

FIXTURE = (Path(__file__).resolve().parent
           / "fixtures" / "observe-athelunol.json")

SITES = {
    "workshop_sites": [(97, 96, 175), (96, 96, 175)],
    "bed_sites": [(92, 90, 175)],
    "farm_site": (90, 95, 175),
    "surface_z": 175,
    "food_stockpile_box": (93, 87, 176, 97, 91, 176),
    "wood_stockpile_box": (93, 92, 176, 97, 96, 176),
}

ROOM = [98, 95, 41, 100, 97, 41]
DOORWAY = [97, 96, 41]


def load_state():
    state = json.loads(FIXTURE.read_text())
    # Isolate threat steps from wood/food-pile net steps.
    state["stocks"]["wood_units"] = 20
    state["buildings"]["list"].append({
        "id": 98, "type": "Stockpile", "x1": 93, "y1": 87,
        "x2": 97, "y2": 91, "z": 176, "center": [95, 89, 176],
        "construction_stage": 3, "jobs": 0, "contained_items": 0,
        "stockpile_categories": ["food", "wood"]})
    state["buildings"]["summary"].append(
        {"type": "Stockpile", "count": 1})
    return state


def add_hostiles(state, positions, race="HUMAN"):
    state["units"]["hostiles"] = [
        {"id": 9001 + i, "race": race, "pos": list(p)}
        for i, p in enumerate(positions)]
    state["units"]["hostile_count"] = len(positions)


def add_siege(state, count=28):
    pos = list(state["units"]["citizens"][0]["pos"])
    add_hostiles(state, [[pos[0] - 60 + i, 0, pos[2] - 1]
                         for i in range(count)])


def add_door(state, bid=41, forbidden=False, pos=None):
    pos = pos or [89, 86, 42]
    state["buildings"]["list"].append({
        "id": bid, "type": "Door", "type_id": 0,
        "x1": pos[0], "y1": pos[1], "x2": pos[0], "y2": pos[1],
        "z": pos[2], "center": list(pos),
        "construction_stage": 3, "jobs": 0,
        "contained_items": 0, "forbidden": forbidden})
    state["buildings"]["summary"].append(
        {"type": "Door", "count": 1})


def add_shelter(state, bbox=None, alert_up=False):
    entry = {"id": 0, "name": "Shelter", "tiles": 9, "units": []}
    if bbox is not None:
        entry["bbox"] = list(bbox)
    state["burrows"]["burrows"] = [entry]
    if alert_up:
        state["burrows"]["alerts"].append(
            {"id": 2, "name": "Shelter Alert", "burrows": [0]})
        state["burrows"]["civ_alert_idx"] = 2


def shelter_site(stage="stairs", shelter_stage=None):
    site = {"stairs": (96, 96, 42),
            "room": (93, 93, 41, 99, 99, 41),
            "surface_z": 42, "stage": stage}
    if shelter_stage is not None:
        site["shelter_stage"] = shelter_stage
    return site


def net(state, model=None, **kw):
    return _safety_net_decisions(
        state, None, SITES, model or [], **kw)


def threat(rows):
    return [d for d in rows if d.domain == "threat"]


class SafetyNetThreatTests(unittest.TestCase):
    def test_far_siege_net_creates_burrow_and_raises_alert(self):
        state = load_state()
        add_siege(state)
        rows = net(state)
        steps = threat(rows)
        self.assertEqual([d.action for d in steps],
                         ["create_burrow", "set_civilian_alert"])
        # First in net order, ahead of craft relief et al.
        self.assertEqual(rows[:2], steps)
        for d in steps:
            self.assertEqual(d.priority, 1)
            self.assertTrue(_is_survival_decision(d))
            self.assertEqual(d.decider, "rule")
            self.assertEqual(d.fallback_reason, "safety_net")
        self.assertFalse(steps[0].kwargs["assign_all_citizens"])

    def test_existing_shelter_net_only_raises_alert(self):
        state = load_state()
        add_siege(state, count=5)
        add_shelter(state)
        steps = threat(net(state))
        self.assertEqual([d.action for d in steps],
                         ["set_civilian_alert"])

    def test_alert_up_citizens_inside_net_locks_and_walls(self):
        state = load_state()
        add_siege(state, count=5)
        add_shelter(state, bbox=ROOM, alert_up=True)
        add_door(state, pos=DOORWAY)
        for c in state["units"]["citizens"]:
            c["pos"] = [99, 96, 41]
        steps = threat(net(state))
        # Wall + lock (P1). The route's reserve stockpile is
        # held while the alert is up (work outside the burrow
        # is never claimed); it resumes at stand-down.
        self.assertEqual([d.action for d in steps],
                         ["build_wall", "lock_door"])
        self.assertEqual(steps[0].kwargs["pos"], [98, 96, 41])
        self.assertEqual(steps[1].kwargs, {"building_id": 41})
        self.assertEqual([d.priority for d in steps], [1, 1])

    def test_stand_down_net_lowers_alert_and_unlocks(self):
        state = load_state()
        add_shelter(state, bbox=ROOM, alert_up=True)
        add_door(state, forbidden=True, pos=DOORWAY)
        steps = threat(net(state, threat_sealed_doors={41}))
        actions = [d.action for d in steps]
        self.assertIn("set_civilian_alert", actions)
        self.assertIn("unlock_door", actions)
        down = next(d for d in steps
                    if d.action == "set_civilian_alert")
        self.assertIsNone(down.kwargs["burrow_name"])

    def test_seal_and_wait_net_locks_without_log_or_pause(self):
        state = load_state()
        pos = list(state["units"]["citizens"][0]["pos"])
        add_hostiles(state, [[pos[0] + 2, pos[1], pos[2]]],
                     race="GOBLIN")
        add_door(state)
        readiness = {"squads": [], "forge": False,
                     "sealable": True}
        steps = threat(net(state, readiness=readiness))
        self.assertEqual([d.action for d in steps], ["lock_door"])
        # decide() parity: the same state locks there too.
        self.assertTrue([d for d in decide(
            state, readiness=readiness)
            if d.action == "lock_door"])

    def test_critical_hold_pause_stays_out_of_net(self):
        # One hostile 2 tiles out, no readiness: decide()
        # holds paused; the net carries no pause/log row (the
        # daemon journals threat_hold and unpauses at tick
        # end — a pause row would spend a survival slot).
        state = load_state()
        pos = list(state["units"]["citizens"][0]["pos"])
        add_hostiles(state, [[pos[0] + 2, pos[1], pos[2]]],
                     race="GOBLIN")
        self.assertTrue([d for d in decide(state)
                         if d.action == "pause"])
        self.assertFalse([d for d in net(state)
                          if d.action in ("pause", "log")
                          and d.domain == "threat"])

    def test_shelter_route_net_digs_at_survival_priority(self):
        state = load_state()
        steps = threat(net(state, dig_site=shelter_site()))
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0].action, "dig_to_completion")
        self.assertEqual(steps[0].priority, 2)
        # Threat P2 is survival budget now: an aged craft
        # relief step cannot take its slot.
        self.assertTrue(_is_survival_decision(steps[0]))

    def test_route_work_held_while_alert_up(self):
        # Live scratch 2026-12-13: route dig_room under a
        # raised alert failed "not claimed by any miner" —
        # the job sits outside the burrow citizens are
        # restricted to. Work steps wait for stand-down, in
        # the net and in decide() alike.
        state = load_state()
        add_shelter(state, alert_up=True)
        self.assertFalse([d for d in threat(net(
            state, dig_site=shelter_site()))
            if d.action == "dig_to_completion"])
        self.assertFalse([d for d in decide(
            state, dig_site=shelter_site())
            if d.goal_key.startswith("threat:shelter_route:")])

    def test_route_and_siege_burrow_create_deduped(self):
        # Siege + door built + no burrow: the siege create
        # (P1) and route create (P2) name the same burrow;
        # only the P1 copy rides.
        state = load_state()
        add_siege(state, count=5)
        add_door(state, pos=DOORWAY)
        steps = threat(net(
            state, dig_site=shelter_site("room", "dug")))
        creates = [d for d in steps
                   if d.action == "create_burrow"]
        self.assertEqual(len(creates), 1)
        self.assertEqual(creates[0].goal_key,
                         "threat:shelter_burrow")

    def test_blocked_goal_key_skips_net_step(self):
        state = load_state()
        add_siege(state)
        steps = threat(net(
            state, blocked=frozenset({"threat:shelter_alert"})))
        self.assertEqual([d.action for d in steps],
                         ["create_burrow"])

    def test_model_copy_suppresses_net_copy(self):
        state = load_state()
        add_siege(state)
        model = [Decision(
            1, "threat", "raise alert", "model choice",
            "set_civilian_alert", {"burrow_name": "Shelter"},
            goal_key="model:alert")]
        steps = threat(net(state, model=model))
        self.assertEqual([d.action for d in steps],
                         ["create_burrow"])

    def test_model_lowering_alert_does_not_suppress_raise(self):
        state = load_state()
        add_siege(state)
        add_shelter(state)
        model = [Decision(
            3, "threat", "lower alert", "model choice",
            "set_civilian_alert", {"burrow_name": None},
            goal_key="model:lower")]
        steps = threat(net(state, model=model))
        self.assertEqual([d.action for d in steps],
                         ["set_civilian_alert"])
        self.assertEqual(steps[0].kwargs["burrow_name"],
                         "Shelter")

    def test_malformed_burrows_net_abstains(self):
        for bad in (None, "x", {}, {"burrows": "x"},
                    {"burrows": [], "alerts": [],
                     "civ_alert_idx": "0"}):
            state = load_state()
            add_siege(state, count=5)
            state["burrows"] = bad
            self.assertFalse(
                [d for d in threat(net(state))
                 if d.goal_key.startswith("threat:shelter")],
                f"burrows={bad!r}")

    def test_malformed_state_net_never_raises(self):
        for bad in (None, "x", {}, {"units": "x"},
                    {"units": {"citizens": "x",
                               "hostiles": [1, None, {"pos": "x"}]},
                     "burrows": {"burrows": [1],
                                 "alerts": "x",
                                 "civ_alert_idx": True}}):
            try:
                rows = _safety_net_decisions(
                    bad, None, None, [], dig_site="x",
                    readiness="x", threat_sealed_doors="x")
            except Exception as exc:  # noqa: BLE001
                self.fail(f"state={bad!r} raised {exc!r}")
            self.assertIsInstance(rows, list)

    def test_merge_threat_beats_aged_craft_relief(self):
        # Budget discipline: guard-boosted craft relief is P1
        # needs and aged; siege steps are P1 threat (domain
        # rank 0) and sort first, so burrow+alert spend the
        # two survival slots, not craft relief.
        state = load_state()
        add_siege(state)
        craft = Decision(
            1, "needs", "craft relief", "breaking dwarf",
            "queue_job", {"job": "make_crafts"},
            goal_key="needs:craft")
        craft.decider = "rule"
        craft.fallback_reason = "safety_net"
        merged = _merge_safety_net(
            [], threat(net(state)) + [craft],
            {"needs:craft": 0}, 100000)
        self.assertEqual(
            [d.action for d in merged[:2]],
            ["create_burrow", "set_civilian_alert"])
        self.assertEqual(merged[2].goal_key, "needs:craft")

    def test_decide_threat_unchanged_shape(self):
        # Shared rule: decide() still emits hold/watch/shelter
        # exactly as before the extraction.
        state = load_state()
        add_siege(state)
        shelter = [d for d in decide(state)
                   if d.goal_key.startswith("threat:shelter")]
        self.assertEqual([d.action for d in shelter],
                         ["create_burrow", "set_civilian_alert"])


if __name__ == "__main__":
    unittest.main()
