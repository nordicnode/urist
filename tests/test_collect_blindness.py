"""Collect-blindness gate + survival-section retry.

Food-chain audit #2 (2026-12-12): under CPU contention
stocks.lua/units.lua take ~30 s each, sections time out, the
planner abstains on survival (unknown levels) while expansion
still fires. The gate: a collect that failed/degraded on
stocks or units emits survival-only decisions (threat P1,
needs P1/P2) plus an honest hold log — never expansion /
production / nobles. The retry: a failed survival helper on a
full-budget collect retries once at 90 s.

States are the real observe fixture with targeted mutations
(the test_planner.py discipline); the collect tests use a fake
client (no game).
"""

import copy
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.decision_llm import ModelAttempt  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    COLLECT_BLIND_GOAL,
    Decision,
    Journal,
    Planner,
    _blind_gate,
    _is_survival_decision,
    decide,
    survival_blind_sections,
)

FIXTURE = (Path(__file__).resolve().parent
           / "fixtures" / "observe-athelunol.json")

SITES = {"workshop_sites": [(88, 85, 42), (92, 85, 42),
                            (96, 85, 42)],
         "bed_sites": [(80, 80, 42)],
         "farm_site": (70, 70, 42),
         "food_stockpile_box": (60, 60, 42, 65, 65, 42)}


def _state():
    """Fixture fort, drink critical: decide() emits a survival
    still build, a nobles appoint, and an expansion stockpile."""
    state = json.loads(FIXTURE.read_text())
    state["stocks"]["drink_units"] = 0
    return state


def _blind(state, *sections):
    for section in sections:
        state.pop(section, None)
    state["errors"] = [{"section": s, "error": "timeout"}
                       for s in sections]
    return state


class BlindDetectionTests(unittest.TestCase):
    def test_clean_collect_not_blind(self):
        self.assertEqual(survival_blind_sections(_state()), [])

    def test_failed_sections_named(self):
        self.assertEqual(
            survival_blind_sections(_blind(_state(), "stocks")),
            ["stocks"])
        self.assertEqual(
            survival_blind_sections(_blind(_state(), "units")),
            ["units"])
        # items is stocks.lua's sibling: its failure is a
        # stocks blindness even if a stocks dict rode along.
        state = _state()
        state["errors"] = [{"section": "items",
                            "error": "timeout"}]
        self.assertEqual(survival_blind_sections(state),
                         ["stocks"])

    def test_missing_section_in_collect_document_is_blind(self):
        state = _state()
        del state["stocks"]  # meta/errors still present
        self.assertEqual(survival_blind_sections(state),
                         ["stocks"])

    def test_malformed_survival_fields_are_blind(self):
        for mutate in (
                lambda s: s["stocks"].update(drink_units="0"),
                lambda s: s["stocks"].update(food_units=True),
                lambda s: s["units"].update(citizens=None),
                lambda s: s["units"].update(hostiles="none"),
                lambda s: s.update(stocks=[]),
                lambda s: s.update(units="gone")):
            state = _state()
            mutate(state)
            self.assertTrue(survival_blind_sections(state),
                            mutate)

    def test_partial_hand_state_is_not_blind(self):
        # No collect markers, no error entry: absence means
        # "not part of this state" (the decide() contract).
        self.assertEqual(survival_blind_sections({}), [])
        self.assertEqual(
            survival_blind_sections({"buildings": {}}), [])

    def test_malformed_state_never_raises(self):
        for bad in (None, [], "x", 3,
                    {"errors": "junk", "meta": 1},
                    {"errors": [None, {"section": 4}]}):
            self.assertIsInstance(
                survival_blind_sections(bad), list)


class DecideGateTests(unittest.TestCase):
    def test_baseline_emits_non_survival(self):
        decisions = decide(_state(), sites=SITES, manager=False)
        domains = {d.domain for d in decisions}
        # Food storage is survival now (food-buffer-rot), not
        # the expansion decision it used to be; nobles is the
        # non-survival domain this baseline still emits.
        self.assertIn("nobles", domains)
        self.assertIn("expansion:food-stockpile",
                      [d.goal_key for d in decisions])
        self.assertTrue(any(_is_survival_decision(d)
                            for d in decisions))

    def test_units_blind_survival_fires_expansion_held(self):
        state = _blind(_state(), "units")
        decisions = decide(state, sites=SITES, manager=False)
        for d in decisions:
            self.assertTrue(
                _is_survival_decision(d) or d.action == "log",
                f"non-survival emitted while blind: {d}")
        # The drink survival build still fires on stocks data.
        self.assertIn("drink:still",
                      [d.goal_key for d in decisions])
        hold = [d for d in decisions
                if d.goal_key == COLLECT_BLIND_GOAL]
        self.assertEqual(len(hold), 1)
        self.assertIn("units", hold[0].reason)
        # Food storage fires as survival (buildings + site are
        # known; units-blind is unknown citizens, not a dead
        # fort) instead of being held as expansion.
        self.assertIn("expansion:food-stockpile",
                      [d.goal_key for d in decisions])

    def test_stocks_blind_holds_everything_but_log(self):
        state = _blind(_state(), "stocks", "items")
        decisions = decide(state, sites=SITES, manager=False)
        # Only the hold log plus the food-storage survival step
        # (its guards read buildings/site/citizens, all known
        # while stocks are blind).
        self.assertEqual([d.goal_key for d in decisions],
                         [COLLECT_BLIND_GOAL,
                          "expansion:food-stockpile"])

    def test_both_blind_holds(self):
        state = _blind(_state(), "stocks", "units")
        decisions = decide(state, sites=SITES, manager=False)
        # Everything held but the hold log and the food-storage
        # survival step (buildings + site known).
        self.assertTrue(all(
            d.action == "log"
            or d.goal_key == "expansion:food-stockpile"
            for d in decisions))
        self.assertIn("stocks, units", decisions[0].reason)

    def test_gate_idempotent(self):
        state = _blind(_state(), "units")
        once = decide(copy.deepcopy(state), sites=SITES,
                      manager=False)
        kept, held = _blind_gate(once, state)
        self.assertEqual(held, [])
        self.assertEqual(kept, once)


class _FakeDecider:
    def __init__(self, decisions):
        self._decisions = decisions

    def decide(self, snapshot_text, **kwargs):
        return ModelAttempt(decisions=self._decisions,
                            decider="llm:test",
                            fallback_reason=None)


class TickGateTests(unittest.TestCase):
    def test_model_expansion_held_and_journaled_blocked(self):
        state = _blind(_state(), "stocks", "items")
        expansion = Decision(
            5, "expansion", "dig a new hall", "model said so",
            "designate_dig", {"box": [1, 2, 3, 4, 5, 3]},
            goal_key="expansion:hall")
        survival = Decision(
            1, "needs", "brew", "drink critical",
            "log", {}, goal_key="drink:brew-log")
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "journal.db")
            planner = Planner(
                client=None, journal=journal,
                model_decider=_FakeDecider([expansion, survival]))
            records = planner.tick(state, snapshot_text="snap")
            con = sqlite3.connect(Path(tmp) / "journal.db")
            rows = con.execute(
                "SELECT goal_key, status, result FROM decisions"
            ).fetchall()
            events = con.execute(
                "SELECT kind FROM daemon_events").fetchall()
            con.close()
            journal.close()
        held = [r for r in rows
                if r[0] == "expansion:hall"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0][1], "blocked")
        self.assertIn("collect blind on stocks", held[0][2])
        self.assertIn(("collect_blind_hold",), events)
        # The survival log row still journaled; the expansion
        # never executed (no ok row, record says blocked).
        self.assertTrue(any(
            r.get("goal_key") == "expansion:hall"
            and r.get("status") == "blocked" for r in records))
        self.assertTrue(any(r[0] == COLLECT_BLIND_GOAL
                            for r in rows))


class _CollectClient:
    """Sections fail/succeed per script; records timeouts."""

    def __init__(self, fail_first=(), fail_always=()):
        self.fail_first = set(fail_first)
        self.fail_always = set(fail_always)
        self.calls = []  # (lua marker, timeout)
        self.resets = 0

    def get_version(self):
        return {"dwarf_fortress_version": "v0.47.05"}

    def reset(self):
        self.resets += 1

    def run_lua_json(self, code, timeout=30.0):
        # Identify the helper by a marker in its source.
        for marker, section, payload in (
                ("drink_units", "stocks",
                 {"stocks": {"drink_units": 5,
                             "food_units": 9},
                  "items": {"by_type": []}}),
                ("citizen_count", "units",
                 {"units": {"citizens": [], "hostiles": []}}),
                ("fort_name", "status",
                 {"status": {"year_tick": 1}})):
            if marker in code:
                self.calls.append((section, timeout))
                if section in self.fail_always or (
                        section in self.fail_first
                        and timeout < 90.0):
                    raise TimeoutError("timed out")
                return {"ok": True, "section": section,
                        **payload}
        raise AssertionError("unknown helper")


class CollectRetryTests(unittest.TestCase):
    def test_failed_survival_section_retries_at_90(self):
        client = _CollectClient(fail_first=("stocks", "units"))
        state = collect(client,
                        sections=("status", "units", "stocks",
                                  "items"))
        self.assertEqual(state["errors"], [])
        self.assertEqual(state["stocks"]["drink_units"], 5)
        self.assertIn("units", state)
        self.assertEqual(
            state["meta"]["section_retries"],
            {"units.lua": 1, "stocks.lua": 1})
        self.assertEqual(client.resets, 2)
        timeouts = [t for _s, t in client.calls]
        self.assertEqual(timeouts.count(90.0), 2)

    def test_retry_failure_keeps_honest_error(self):
        client = _CollectClient(fail_always=("stocks",))
        state = collect(client, sections=("stocks", "items"))
        self.assertNotIn("stocks", state)
        self.assertEqual(len(state["errors"]), 2)
        self.assertIn("survival retry at 90s also failed",
                      state["errors"][0]["error"])
        self.assertEqual(survival_blind_sections(state),
                         ["stocks"])

    def test_fast_poll_never_retries(self):
        client = _CollectClient(fail_always=("units",))
        state = collect(client, sections=("units",),
                        timeout=5.0)
        self.assertEqual(len(client.calls), 1)
        self.assertNotIn("section_retries", state["meta"])
        self.assertEqual(len(state["errors"]), 1)

    def test_partial_collect_not_blind_on_unasked(self):
        client = _CollectClient()
        state = collect(client, sections=("status",))
        self.assertEqual(state["meta"]["sections"], ["status"])
        self.assertEqual(survival_blind_sections(state), [])

    def test_non_survival_failure_not_retried(self):
        client = _CollectClient(fail_always=("status",))
        state = collect(client, sections=("status",))
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(state["errors"]), 1)


if __name__ == "__main__":
    unittest.main()
