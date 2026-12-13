"""Tests for the planner prerequisite chain (mason workshop for the
memorial slab: dig stone -> build mason -> make slab).

Live S2, 2026-12-03: the model retried the mason build twice
(decisions 767/772) against stone 0 instead of digging. The chain
is harness machinery, not prose: a stone-blocked build/queue is
replaced with its dig before it reaches act(), or held with the
reason when the dig cannot run either.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import prerequisite  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    Decision,
    Journal,
    Planner,
    decide,
    state_summary,
)
from dfagent_harness.stone_dig import next_dig_plan  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "observe-athelunol.json"


def load_state() -> dict:
    return json.loads(FIXTURE.read_text())


def _stocks(**kw: int) -> dict:
    out = {
        "stone_units": 0,
        "wood_units": 0,
        "drink_units": 60,
        "food_units": 45,
        "empty_barrels": 0,
    }
    out.update(kw)
    return out


def _dig_site(**kw) -> dict:
    site = {
        "stairs": (97, 97, 175),
        "room": (94, 94, 174, 100, 100, 174),
        "surface_z": 175,
    }
    site.update(kw)
    return site

def _complete_shelter(state):
    """Door in the shelter doorway + Shelter burrow, so the
    sealable-shelter route is done and §5's dig is the dig
    under test (route owns the dig until the seal exists)."""
    state["buildings"]["list"].append({
        "id": 41, "type": "Door", "type_id": 8,
        "x1": 98, "y1": 97, "x2": 98, "y2": 97, "z": 174,
        "center": [98, 97, 174], "construction_stage": 3,
        "jobs": 0, "contained_items": 1, "forbidden": False})
    state["burrows"]["burrows"] = [
        {"id": 0, "name": "Shelter", "tiles": 9, "units": []}]
    return state



def _mason_build(pos=(97, 96, 175), goal_key="build_workshop:abc"):
    return Decision(
        4,
        "production",
        "build a mason's workshop",
        "a ghost haunts the fort and no mason's workshop exists",
        "build_workshop",
        {"kind": "mason", "pos": list(pos)},
        goal_key=goal_key,
    )


class MissingStoneTests(unittest.TestCase):
    def test_mason_stone_zero(self):
        self.assertTrue(
            prerequisite.missing_stone(
                "build_workshop", {"kind": "mason", "pos": [97, 96, 175]}, _stocks()
            )
        )

    def test_mason_stone_one(self):
        self.assertFalse(
            prerequisite.missing_stone(
                "build_workshop",
                {"kind": "mason", "pos": [97, 96, 175]},
                _stocks(stone_units=1),
            )
        )

    def test_mason_unknown_stone_is_fail_open(self):
        # No stone_units key at all: unknown, never a substitution.
        stocks = {"wood_units": 0, "drink_units": 60}
        self.assertFalse(
            prerequisite.missing_stone(
                "build_workshop", {"kind": "mason", "pos": [97, 96, 175]}, stocks
            )
        )

    def test_still_covered_by_wood(self):
        # A still builds from stone OR wood: wood on hand covers it.
        self.assertFalse(
            prerequisite.missing_stone(
                "build_workshop",
                {"kind": "still", "pos": [97, 96, 175]},
                _stocks(wood_units=3),
            )
        )

    def test_still_both_short(self):
        self.assertTrue(
            prerequisite.missing_stone(
                "build_workshop", {"kind": "still", "pos": [97, 96, 175]}, _stocks()
            )
        )

    def test_kitchen_both_short(self):
        self.assertTrue(
            prerequisite.missing_stone(
                "build_workshop", {"kind": "kitchen", "pos": [97, 96, 175]}, _stocks()
            )
        )

    def test_carpenter_is_wood_only(self):
        # Digging cannot supply wood: no substitution, ever.
        self.assertFalse(
            prerequisite.missing_stone(
                "build_workshop", {"kind": "carpenter", "pos": [97, 96, 175]}, _stocks()
            )
        )

    def test_make_slab_stone_zero(self):
        self.assertTrue(
            prerequisite.missing_stone(
                "queue_job",
                {"building_id": 42, "job": "make_slab", "count": 1},
                _stocks(),
            )
        )

    def test_make_slab_stone_one(self):
        self.assertFalse(
            prerequisite.missing_stone(
                "queue_job",
                {"building_id": 42, "job": "make_slab", "count": 1},
                _stocks(stone_units=1),
            )
        )

    def test_make_craft_wood_covers(self):
        # A craft is stone OR wood: wood on hand covers it.
        self.assertFalse(
            prerequisite.missing_stone(
                "queue_job",
                {"building_id": 42, "job": "make_craft", "count": 1},
                _stocks(wood_units=1),
            )
        )

    def test_make_craft_both_short(self):
        self.assertTrue(
            prerequisite.missing_stone(
                "queue_job",
                {"building_id": 42, "job": "make_craft", "count": 1},
                _stocks(),
            )
        )

    def test_brew_needs_no_stone(self):
        self.assertFalse(
            prerequisite.missing_stone(
                "queue_job", {"building_id": 42, "job": "brew", "count": 1}, _stocks()
            )
        )

    def test_full_state_dict_accepted(self):
        # The caller passes the raw observe state, not just the
        # stocks section.
        state = load_state()
        self.assertTrue(
            prerequisite.missing_stone(
                "build_workshop", {"kind": "mason", "pos": [97, 96, 175]}, state
            )
        )

    def test_malformed_inputs_table(self):
        # Malformed input never substitutes and never raises.
        cases = [
            (None, {"kind": "mason"}, _stocks()),
            ("build_workshop", None, _stocks()),
            ("build_workshop", {"kind": 7}, _stocks()),
            ("build_workshop", {"kind": "quarry"}, _stocks()),
            ("build_workshop", {"kind": "mason"}, None),
            ("build_workshop", {"kind": "mason"}, "stone 0"),
            ("queue_job", {"job": "make_war"}, _stocks()),
            ("queue_job", {"job": 7}, _stocks()),
            ("designate_gather", {"box": [1, 2, 3, 4, 5, 6]}, _stocks()),
            ("log", {"message": "x"}, _stocks()),
        ]
        for action, kwargs, stocks in cases:
            with self.subTest(action=action, kwargs=kwargs):
                self.assertFalse(prerequisite.missing_stone(action, kwargs, stocks))


class DigHoldTests(unittest.TestCase):
    def _summary(self, state):
        return state_summary(state)

    def test_dig_may_proceed(self):
        # Fixture: one able MINE holder, no picks section (unknown,
        # never "none"), stone 0.
        state = load_state()
        self.assertIsNone(
            prerequisite.dig_hold_reason(self._summary(state), _dig_site())
        )

    def test_no_dig_site(self):
        state = load_state()
        reason = prerequisite.dig_hold_reason(self._summary(state), None)
        self.assertIn("no derived dig site", reason)

    def test_no_miner(self):
        state = load_state()
        for c in state["units"]["citizens"]:
            labors = c.get("labors") or []
            if "MINE" in labors:
                labors.remove("MINE")
        reason = prerequisite.dig_hold_reason(self._summary(state), _dig_site())
        self.assertIn("no miner able to dig", reason)
        self.assertIn("no citizen holds MINE", reason)

    def test_breaking_miner(self):
        state = load_state()
        for c in state["units"]["citizens"]:
            if "MINE" in (c.get("labors") or []):
                c["stress"]["category"] = 0
        reason = prerequisite.dig_hold_reason(self._summary(state), _dig_site())
        self.assertIn("no miner able to dig", reason)

    def test_no_pick_in_fort(self):
        state = load_state()
        state["items"]["picks"] = {
            "in_play": 0,
            "on_ground": 1,
            "held_by_citizen": 0,
            "forbidden": 0,
        }
        reason = prerequisite.dig_hold_reason(self._summary(state), _dig_site())
        self.assertEqual(reason, prerequisite.NO_PICK_REASON)

    def test_pick_on_ground_does_not_hold(self):
        # A pick in play (held or on the ground in play) clears it;
        # only in_play == 0 holds.
        state = load_state()
        state["items"]["picks"] = {
            "in_play": 1,
            "on_ground": 0,
            "held_by_citizen": 1,
            "forbidden": 0,
        }
        self.assertIsNone(
            prerequisite.dig_hold_reason(self._summary(state), _dig_site())
        )


class SubstituteTests(unittest.TestCase):
    def test_mason_build_becomes_dig(self):
        state = load_state()
        kind, payload = prerequisite.substitute(
            _mason_build().to_dict(), state_summary(state), state, _dig_site()
        )
        self.assertEqual(kind, "dig")
        self.assertEqual(payload["action"], "dig_to_completion")
        self.assertEqual(payload["goal_key"], "expansion:dig")
        self.assertEqual(payload["domain"], "expansion")
        self.assertEqual(payload["kwargs"]["mode"], "down-stair")
        self.assertEqual(payload["kwargs"]["box"], [97, 97, 175, 97, 97, 175])
        self.assertEqual(payload["kwargs"]["entrance"], [97, 97])
        self.assertEqual(payload["kwargs"]["surface_z"], 175)
        # The buildings list rides along (G3 site check).
        self.assertEqual(payload["kwargs"]["buildings"], state["buildings"]["list"])
        self.assertIn("prerequisite chain", payload["reason"])
        self.assertIn("mason", payload["reason"])

    def test_make_slab_becomes_dig(self):
        state = load_state()
        slab = Decision(
            3,
            "production",
            "make a slab",
            "ghost haunts the fort",
            "queue_job",
            {"building_id": 42, "job": "make_slab", "count": 1},
            goal_key="slab:make",
        )
        kind, payload = prerequisite.substitute(
            slab.to_dict(), state_summary(state), state, _dig_site()
        )
        self.assertEqual(kind, "dig")
        self.assertEqual(payload["action"], "dig_to_completion")

    def test_held_when_no_dig_site(self):
        state = load_state()
        kind, payload = prerequisite.substitute(
            _mason_build().to_dict(), state_summary(state), state, None
        )
        self.assertEqual(kind, "held")
        self.assertIn("no derived dig site", payload)

    def test_held_when_no_pick(self):
        state = load_state()
        state["items"]["picks"] = {
            "in_play": 0,
            "on_ground": 0,
            "held_by_citizen": 0,
            "forbidden": 0,
        }
        kind, payload = prerequisite.substitute(
            _mason_build().to_dict(), state_summary(state), state, _dig_site()
        )
        self.assertEqual(kind, "held")
        self.assertEqual(payload, prerequisite.NO_PICK_REASON)

    def test_no_substitution_when_stone_present(self):
        state = load_state()
        state["stocks"]["stone_units"] = 2
        kind, payload = prerequisite.substitute(
            _mason_build().to_dict(), state_summary(state), state, _dig_site()
        )
        self.assertEqual((kind, payload), ("none", None))

    def test_no_substitution_for_unrelated_decision(self):
        state = load_state()
        brew = Decision(
            1,
            "needs",
            "brew drink now",
            "drink 1u",
            "queue_job",
            {"building_id": 42, "job": "brew", "count": 1},
            goal_key="drink:brew",
        )
        self.assertEqual(
            prerequisite.substitute(
                brew.to_dict(), state_summary(state), state, _dig_site()
            ),
            ("none", None),
        )

    def test_malformed_decision_table(self):
        state = load_state()
        summary = state_summary(state)
        for bad in (
            None,
            "build a mason",
            7,
            [],
            {"action": 7},
            {"action": "build_workshop"},
            {"action": "build_workshop", "kwargs": "mason"},
            {"kwargs": {"kind": "mason"}},
        ):
            with self.subTest(bad=bad):
                self.assertEqual(
                    prerequisite.substitute(bad, summary, state, _dig_site()),
                    ("none", None),
                )


class NextDigPlanAgreementTests(unittest.TestCase):
    """next_dig_plan (the chain's dig) agrees with the planner
    stone-supply rule's dig decision on box/mode, stage by
    stage — the two constructions must not drift. The reason
    carries the reserve-floor prefix (stone-supply) and the
    plan's stage text as its tail."""

    def _decide_dig(self, state, site):
        decisions = decide(_complete_shelter(state),
                           dig_site=site)
        digs = [d for d in decisions if d.goal_key == "expansion:dig"]
        self.assertEqual(len(digs), 1)
        return digs[0]

    def test_shallow_stages_agree(self):
        for stage, mode, box in (
            (None, "down-stair", [97, 97, 175, 97, 97, 175]),
            ("upstairs", "up-stair", [97, 97, 174, 97, 97, 174]),
            ("room", "dig", [94, 94, 174, 100, 100, 174]),
        ):
            with self.subTest(stage=stage):
                state = load_state()
                site = _dig_site()
                if stage is not None:
                    site["stage"] = stage
                plan = next_dig_plan(site)
                self.assertIsNotNone(plan)
                self.assertEqual(plan["mode"], mode)
                self.assertEqual(plan["box"], box)
                dig = self._decide_dig(state, site)
                self.assertEqual(dig.kwargs["mode"], plan["mode"])
                self.assertEqual(dig.kwargs["box"], plan["box"])
                self.assertTrue(
                    dig.reason.endswith(
                        plan["reason"].split(" — ", 1)[-1]),
                    dig.reason)

    def test_deep_stages_agree(self):
        deep_base = {
            "deep": True,
            "deep_xy": (96, 96),
            "deep_room": (94, 94, 173, 100, 100, 173),
        }
        for stage, mode, box in (
            ("deep_stairs", "down-stair", [96, 96, 174, 96, 96, 174]),
            ("deep_upstairs", "up-stair", [96, 96, 173, 96, 96, 173]),
            ("deep_room", "dig", [94, 94, 173, 100, 100, 173]),
        ):
            with self.subTest(stage=stage):
                state = load_state()
                site = _dig_site(
                    **deep_base, deep_stage=stage, deep_room_centre_class="soil"
                )
                plan = next_dig_plan(site)
                self.assertIsNotNone(plan)
                self.assertEqual(plan["mode"], mode)
                self.assertEqual(plan["box"], box)
                dig = self._decide_dig(state, site)
                self.assertEqual(dig.kwargs["mode"], plan["mode"])
                self.assertEqual(dig.kwargs["box"], plan["box"])
                self.assertTrue(
                    dig.reason.endswith(
                        plan["reason"].split(" — ", 1)[-1]),
                    dig.reason)

    def test_deep_room_done_is_none(self):
        site = _dig_site(
            deep=True,
            deep_xy=(96, 96),
            deep_stage="deep_room",
            deep_room=(94, 94, 173, 100, 100, 173),
            deep_room_centre_class="floor",
        )
        self.assertIsNone(next_dig_plan(site))

    def test_malformed_site_is_none(self):
        for bad in (
            None,
            {},
            {"stairs": (97, 97)},
            {
                "stairs": (97, 97, 175),
                "room": (94, 94, 174, 100, 100),
                "surface_z": 175,
            },
            {"stairs": (97, 97, 175), "room": (94, 94, 174, 100, 100, 174)},
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(next_dig_plan(bad))


class ApplyChainsTests(unittest.TestCase):
    def _planner(self, tmp):
        journal = Journal(Path(tmp) / "j.db")
        planner = Planner(
            client=object(), journal=journal, backoff_s=0.0, max_actions_per_tick=2
        )
        return planner, journal

    def test_build_replaced_by_dig(self):
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner, journal = self._planner(tmp)
            records: list[dict] = []
            out = planner._apply_prerequisite_chains(
                [_mason_build()],
                state_summary(state),
                state,
                _dig_site(),
                tick=100,
                year=125,
                records=records,
            )
            self.assertEqual(len(out), 1)
            self.assertEqual(out[0].action, "dig_to_completion")
            self.assertEqual(out[0].goal_key, "expansion:dig")
            self.assertEqual(records, [])
            events = [
                e for e in journal.recent_events() if e["kind"] == "prerequisite_chain"
            ]
            self.assertEqual(len(events), 1)
            self.assertIn("mason", events[0]["detail"])
            journal.close()

    def test_two_retries_at_different_sites_both_substitute(self):
        # The S2 shape: the model retries at a different pos, so a
        # goal_key-digest block would miss the second attempt. The
        # chain keys on action + material, never the goal_key.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner, journal = self._planner(tmp)
            records: list[dict] = []
            out = planner._apply_prerequisite_chains(
                [
                    _mason_build(pos=(97, 96, 175), goal_key="build_workshop:aaa"),
                    _mason_build(pos=(98, 96, 175), goal_key="build_workshop:bbb"),
                ],
                state_summary(state),
                state,
                _dig_site(),
                tick=100,
                year=125,
                records=records,
            )
            self.assertEqual(len(out), 2)
            self.assertTrue(all(d.action == "dig_to_completion" for d in out))
            # One announcement per (action, kind), not per retry.
            events = [
                e for e in journal.recent_events() if e["kind"] == "prerequisite_chain"
            ]
            self.assertEqual(len(events), 1)
            journal.close()

    def test_held_build_is_blocked_not_executed(self):
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner, journal = self._planner(tmp)
            records: list[dict] = []
            out = planner._apply_prerequisite_chains(
                [_mason_build()],
                state_summary(state),
                state,
                None,
                tick=100,
                year=125,
                records=records,
            )
            self.assertEqual(out, [])
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["status"], "blocked")
            self.assertEqual(records[0]["goal_key"], "build_workshop:abc")
            journal.close()

    def test_unrelated_decisions_pass_through(self):
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner, journal = self._planner(tmp)
            brew = Decision(
                1,
                "needs",
                "brew drink now",
                "drink 1u",
                "queue_job",
                {"building_id": 42, "job": "brew", "count": 1},
                goal_key="drink:brew",
            )
            records: list[dict] = []
            out = planner._apply_prerequisite_chains(
                [brew],
                state_summary(state),
                state,
                _dig_site(),
                tick=100,
                year=125,
                records=records,
            )
            self.assertEqual(out, [brew])
            self.assertEqual(records, [])
            journal.close()


class CauseStillHoldsMaterialTests(unittest.TestCase):
    REASON = (
        "no accessible material for a mason workshop "
        "(needs 1 stone (boulder)) — dig stone first "
        "(designate_dig — needs a dwarf with the MINER "
        "labor and a pick)"
    )

    def _planner(self, tmp):
        journal = Journal(Path(tmp) / "j.db")
        planner = Planner(client=object(), journal=journal, backoff_s=0.0)
        return planner, journal

    def _record(self):
        return {"reason": self.REASON, "tick": 100, "site": (97, 96, 175)}

    def test_holds_while_stone_zero(self):
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner, journal = self._planner(tmp)
            self.assertTrue(
                planner._cause_still_holds(
                    self._record(), state, None, action="build_workshop"
                )
            )
            journal.close()

    def test_clears_when_stone_arrives(self):
        state = load_state()
        state["stocks"]["stone_units"] = 1
        with tempfile.TemporaryDirectory() as tmp:
            planner, journal = self._planner(tmp)
            self.assertFalse(
                planner._cause_still_holds(
                    self._record(), state, None, action="build_workshop"
                )
            )
            journal.close()

    def test_still_clears_on_wood(self):
        # A still builds from stone OR wood: wood arriving clears
        # a still build's block even with stone 0.
        state = load_state()
        state["stocks"]["wood_units"] = 2
        record = {
            "reason": (
                "no accessible material for a still "
                "workshop (needs 1 stone (boulder) or "
                "1 wood (log)) — dig stone first"
            ),
            "tick": 100,
            "site": (97, 96, 175),
        }
        with tempfile.TemporaryDirectory() as tmp:
            planner, journal = self._planner(tmp)
            self.assertFalse(
                planner._cause_still_holds(record, state, None, action="build_workshop")
            )
            journal.close()

    def test_unknown_stocks_fail_closed(self):
        state = load_state()
        del state["stocks"]
        with tempfile.TemporaryDirectory() as tmp:
            planner, journal = self._planner(tmp)
            self.assertTrue(
                planner._cause_still_holds(
                    self._record(), state, None, action="build_workshop"
                )
            )
            journal.close()

    def test_unparseable_reason_fails_closed(self):
        state = load_state()
        state["stocks"]["stone_units"] = 5
        record = {
            "reason": "no accessible material for something",
            "tick": 100,
            "site": (),
        }
        with tempfile.TemporaryDirectory() as tmp:
            planner, journal = self._planner(tmp)
            self.assertTrue(
                planner._cause_still_holds(record, state, None, action="build_workshop")
            )
            journal.close()


if __name__ == "__main__":
    unittest.main()
