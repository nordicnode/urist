"""Unit tests for throughput step A: batch verification (Option A).

Planner.tick executes the tick's actions, then runs ONE paused full
collect and verifies every independent action's postcondition against
the (tick-start state, batch-end state) pair. Actions that touch the
same target in one batch fall back to per-action verification. All
offline: decide/act/collect are mocked, the fixture state stands in
for the live fort — no game, no daemon, no RPC.
"""

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.planner import (  # noqa: E402
    Decision,
    Journal,
    Planner,
    _action_targets,
    _interfering_indices,
)
from dfagent_harness.postcondition import Verdict  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "observe-athelunol.json"


def load_state() -> dict:
    return json.loads(FIXTURE.read_text())


def _sites():
    return None


def _planner(tmp, max_actions=2):
    journal = Journal(Path(tmp) / "j.db")
    return Planner(client=object(), journal=journal,
                   backoff_s=60.0, max_actions_per_tick=max_actions,
                   lock=threading.RLock())


def _ok_act():
    result = mock.Mock()
    result.ok = True
    result.reason = "done"
    result.fix = None
    result.error_kind = None
    return result


def _fail_act(reason="cannot", error_kind="precondition"):
    result = mock.Mock()
    result.ok = False
    result.reason = reason
    result.fix = None
    result.error_kind = error_kind
    return result


def _brew(building_id=8, goal_key="drink:brew"):
    return Decision(priority=1, domain="needs",
                    decision="brew drink", reason="drink 2 < 20",
                    action="queue_job",
                    kwargs={"job": "brew", "building_id": building_id},
                    goal_key=goal_key)


def _cook(building_id=9, goal_key="food:cook"):
    return Decision(priority=3, domain="needs",
                    decision="cook meal", reason="food low",
                    action="queue_job",
                    kwargs={"job": "cook", "building_id": building_id},
                    goal_key=goal_key)


def _gather(box=(10, 10, 175, 12, 12, 175), goal_key="needs:gather"):
    return Decision(priority=2, domain="needs",
                    decision="gather plants", reason="no brewable",
                    action="designate_gather",
                    kwargs={"box": list(box)},
                    goal_key=goal_key)


def _dig(box=(20, 20, 175, 22, 22, 175), mode="dig",
         goal_key="expansion:dig"):
    return Decision(priority=5, domain="expansion",
                    decision="dig room", reason="need space",
                    action="designate_dig",
                    kwargs={"box": list(box), "mode": mode},
                    goal_key=goal_key)


def _tick(planner, state, decisions, act_result=None):
    """Run one tick with decide/act mocked; returns (records, mocks)."""
    if act_result is None:
        act_result = _ok_act()
    patches = [
        mock.patch("dfagent_harness.planner.decide",
                   return_value=list(decisions)),
        mock.patch("dfagent_harness.planner.act",
                   return_value=act_result),
    ]
    for p in patches:
        p.start()
    try:
        records = planner.tick(state, manager=True, sites=_sites())
    finally:
        for p in reversed(patches):
            p.stop()
    return records


class BatchVerificationTests(unittest.TestCase):
    """The batch path: one collect, every independent action
    verified against the same (before, after) pair."""

    def test_two_independent_actions_one_collect(self):
        state = load_state()
        after = {"stocks": {"drink": 5, "food": 9}}
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            with mock.patch.object(
                    Planner, "_collect_batch_state",
                    return_value=after) as mock_collect, \
                    mock.patch.object(
                        Planner, "_verify_against",
                        side_effect=[Verdict("pass", "brew landed"),
                                     Verdict("pass", "cook landed")]
                    ) as mock_verify:
                records = _tick(planner, state,
                                [_brew(8), _cook(9)])
            mock_collect.assert_called_once()
            self.assertEqual(mock_verify.call_count, 2)
            for call in mock_verify.call_args_list:
                d, before, after_arg = call[0]
                self.assertIs(before, state)
                self.assertIs(after_arg, after)
            self.assertEqual(
                [r["goal_key"] for r in records],
                ["drink:brew", "food:cook"])
            self.assertEqual(
                [(r["status"], r["ok"]) for r in records],
                [("executed", True), ("executed", True)])
            self.assertEqual(planner.actions_ok, 2)
            planner.journal.close()

    def test_batch_collect_failure_leaves_ok(self):
        # A refused/failed batch collect leaves every verdict None
        # (unverifiable, never a failure) — the actions' own ok
        # stands, exactly as a refused per-action read did.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            with mock.patch.object(
                    Planner, "_collect_batch_state",
                    return_value=None) as mock_collect, \
                    mock.patch.object(
                        Planner, "_verify_against") as mock_verify:
                records = _tick(planner, state,
                                [_brew(8), _cook(9)])
            mock_collect.assert_called_once()
            mock_verify.assert_not_called()
            self.assertEqual(
                [(r["status"], r["ok"]) for r in records],
                [("executed", True), ("executed", True)])
            self.assertEqual(
                [e for e in planner.journal.recent_events()
                 if e["kind"] == "postcondition_failed"], [])
            planner.journal.close()

    def test_batch_failure_keeps_slot_consumed(self):
        # The one behavioural delta of batching, pinned: the slot
        # is consumed provisionally on the action's own ok, so a
        # batch-verification failure does NOT free it for the next
        # decision the way the old per-action path did. With cap 2
        # and 3 decisions, the third stays deferred even though the
        # first action's verification failed.
        # Throughput step B: the pin is per-budget, so all three
        # decisions are survival here (brew P1, gather P2, brew
        # P1) — the other budget never comes into it, and the
        # third still defers on the survival budget alone.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            decisions = [_brew(8, "drink:brew"),
                         _gather(goal_key="needs:gather"),
                         _brew(9, "drink:brew-2")]
            with mock.patch.object(
                    Planner, "_collect_batch_state",
                    return_value={"stocks": {}}), \
                    mock.patch.object(
                        Planner, "_verify_against",
                        side_effect=[
                            Verdict("fail", "no new brew jobs"),
                            Verdict("pass", "gather landed")]):
                records = _tick(planner, state, decisions)
            self.assertEqual(
                [(r["goal_key"], r["status"], r["ok"])
                 for r in records],
                [("drink:brew", "failed", False),
                 ("needs:gather", "executed", True),
                 ("drink:brew-2", "deferred", None)])
            self.assertIn("drink:brew", planner._last_failure)
            planner.journal.close()

    def test_failed_action_frees_slot_and_skips_batch(self):
        # A failed action claims nothing (VG-47): it never joins
        # the batch, and its slot goes to the next decision — the
        # freed-tick behaviour is unchanged by batching.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            decisions = [_brew(8, "drink:brew"),
                         _gather(goal_key="needs:gather"),
                         _cook(9, "food:cook")]
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=list(decisions)), \
                    mock.patch("dfagent_harness.planner.act",
                               side_effect=[_fail_act("shortage"),
                                            _ok_act(), _ok_act()]), \
                    mock.patch.object(
                        Planner, "_collect_batch_state",
                        return_value={"stocks": {}}) as mock_collect, \
                    mock.patch.object(
                        Planner, "_verify_against",
                        side_effect=[Verdict("pass", "gather landed"),
                                     Verdict("pass", "cook landed")]
                    ) as mock_verify:
                records = planner.tick(state, manager=True,
                                       sites=_sites())
            mock_collect.assert_called_once()
            self.assertEqual(mock_verify.call_count, 2)
            self.assertEqual(
                [(r["goal_key"], r["status"], r["ok"])
                 for r in records],
                [("drink:brew", "failed", False),
                 ("needs:gather", "executed", True),
                 ("food:cook", "executed", True)])
            planner.journal.close()

    def test_batch_records_stay_in_decide_order(self):
        # A batch-verified action's record lands at its decide()
        # position, not at the end of the tick — a log decision
        # recorded inline between two batch actions stays between
        # them.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            log = Decision(priority=2, domain="threat",
                           decision="watch hostile",
                           reason="hostile near",
                           action="log",
                           kwargs={"message": "watching"},
                           goal_key="threat:watch")
            with mock.patch.object(
                    Planner, "_collect_batch_state",
                    return_value={"stocks": {}}), \
                    mock.patch.object(
                        Planner, "_verify_against",
                        side_effect=[Verdict("pass", "brew landed"),
                                     Verdict("pass", "gather landed")]):
                records = _tick(planner, state,
                                [_brew(8), log, _gather()])
            self.assertEqual(
                [r["goal_key"] for r in records],
                ["drink:brew", "threat:watch", "needs:gather"])
            self.assertEqual(
                [r["status"] for r in records],
                ["executed", "logged", "executed"])
            planner.journal.close()


class InterferingPairTests(unittest.TestCase):
    """The fallback: two actions on one target verify per-action,
    immediately after each runs — never against the batch-end
    state."""

    def test_interfering_pair_falls_back_to_per_action(self):
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            pair = [_brew(8, "drink:brew"),
                    _cook(8, "food:cook")]
            with mock.patch.object(
                    Planner, "_verify_postcondition",
                    return_value=Verdict("pass", "landed")
                    ) as mock_per_action, \
                    mock.patch.object(
                        Planner, "_collect_batch_state",
                        return_value={"stocks": {}}) as mock_collect, \
                    mock.patch.object(
                        Planner, "_verify_against") as mock_batch:
                records = _tick(planner, state, pair)
            self.assertEqual(mock_per_action.call_count, 2)
            mock_collect.assert_not_called()
            mock_batch.assert_not_called()
            self.assertEqual(
                [(r["status"], r["ok"]) for r in records],
                [("executed", True), ("executed", True)])
            planner.journal.close()

    def test_interfering_pair_per_action_verdict_applies(self):
        # The fallback is the old path, verdict for verdict: a
        # per-action fail marks the action failed, journals the
        # postcondition_failed event, and backs the goal off —
        # while its twin still executes and passes.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            pair = [_brew(8, "drink:brew"),
                    _cook(8, "food:cook")]
            with mock.patch.object(
                    Planner, "_verify_postcondition",
                    side_effect=[Verdict("fail", "no new brew jobs"),
                                 Verdict("pass", "cook landed")]), \
                    mock.patch.object(
                        Planner, "_collect_batch_state",
                        return_value={"stocks": {}}):
                records = _tick(planner, state, pair)
            self.assertEqual(
                [(r["goal_key"], r["status"], r["ok"])
                 for r in records],
                [("drink:brew", "failed", False),
                 ("food:cook", "executed", True)])
            self.assertIn("postcondition failed",
                          records[0]["result"])
            events = [e for e in planner.journal.recent_events()
                      if e["kind"] == "postcondition_failed"]
            self.assertEqual(len(events), 1)
            self.assertIn("drink:brew", planner._last_failure)
            planner.journal.close()

    def test_mixed_batch_and_pair(self):
        # One interfering pair plus one independent action: the
        # pair verifies per-action (2 collects) and the loner
        # verifies in the single batch collect.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=3)
            decisions = [_brew(8, "drink:brew"),
                         _cook(8, "food:cook"),
                         _gather(goal_key="needs:gather")]
            with mock.patch.object(
                    Planner, "_verify_postcondition",
                    return_value=Verdict("pass", "landed")
                    ) as mock_per_action, \
                    mock.patch.object(
                        Planner, "_collect_batch_state",
                        return_value={"stocks": {}}) as mock_collect, \
                    mock.patch.object(
                        Planner, "_verify_against",
                        return_value=Verdict("pass", "gather landed")
                    ) as mock_batch:
                records = _tick(planner, state, decisions)
            self.assertEqual(mock_per_action.call_count, 2)
            mock_collect.assert_called_once()
            mock_batch.assert_called_once()
            self.assertEqual(
                [r["goal_key"] for r in records],
                ["drink:brew", "food:cook", "needs:gather"])
            self.assertTrue(all(r["ok"] for r in records))
            planner.journal.close()


class InterferenceTests(unittest.TestCase):
    """_action_targets / _interfering_indices: same target means
    fallback, different targets mean batch."""

    def _dec(self, action, kwargs, goal_key="k"):
        return Decision(priority=1, domain="needs", decision="d",
                        reason="r", action=action, kwargs=kwargs,
                        goal_key=goal_key)

    def test_same_building_interferes(self):
        pair = [self._dec("queue_job", {"job": "brew",
                                        "building_id": 8}),
                self._dec("queue_job", {"job": "cook",
                                        "building_id": 8})]
        self.assertEqual(_interfering_indices(pair), {0, 1})

    def test_different_buildings_do_not(self):
        pair = [self._dec("queue_job", {"job": "brew",
                                        "building_id": 8}),
                self._dec("queue_job", {"job": "cook",
                                        "building_id": 9})]
        self.assertEqual(_interfering_indices(pair), frozenset())

    def test_same_box_interferes(self):
        box = [10, 10, 175, 12, 12, 175]
        pair = [self._dec("designate_gather", {"box": list(box)}),
                self._dec("designate_dig",
                          {"box": list(box), "mode": "dig"})]
        self.assertEqual(_interfering_indices(pair), {0, 1})

    def test_different_boxes_do_not(self):
        pair = [self._dec("designate_gather",
                          {"box": [10, 10, 175, 12, 12, 175]}),
                self._dec("designate_dig",
                          {"box": [20, 20, 175, 22, 22, 175],
                           "mode": "dig"})]
        self.assertEqual(_interfering_indices(pair), frozenset())

    def test_same_pos_interferes(self):
        pair = [self._dec("build_workshop",
                          {"kind": "still", "pos": [95, 106, 175]}),
                self._dec("build_workshop",
                          {"kind": "kitchen", "pos": [95, 106, 175]})]
        self.assertEqual(_interfering_indices(pair), {0, 1})

    def test_same_unit_interferes(self):
        pair = [self._dec("labor_toggle",
                          {"unit": 42, "labor": "BREWER",
                           "on": True}),
                self._dec("suspend_job",
                          {"unit": 42, "job_id": 7})]
        self.assertEqual(_interfering_indices(pair), {0, 1})

    def test_same_unit_name_interferes(self):
        pair = [self._dec("labor_toggle",
                          {"unit": "Logem", "labor": "BREWER",
                           "on": True}),
                self._dec("labor_toggle",
                          {"unit": "Logem", "labor": "COOK",
                           "on": True})]
        self.assertEqual(_interfering_indices(pair), {0, 1})

    def test_same_job_interferes(self):
        pair = [self._dec("suspend_job",
                          {"unit": 42, "job_id": 7}),
                self._dec("resume_job",
                          {"unit": 43, "job_id": 7})]
        self.assertEqual(_interfering_indices(pair), {0, 1})

    def test_same_lever_interferes(self):
        pair = [self._dec("pull_lever", {"lever_id": 5}),
                self._dec("link_lever",
                          {"lever_id": 5, "target_id": 9})]
        self.assertEqual(_interfering_indices(pair), {0, 1})

    def test_log_pause_ui_never_interfere(self):
        # log / pause / ui: never reach the verifier, so they
        # cannot interfere with an act() action — even one that
        # names the same pos.
        trio = [self._dec("build_workshop",
                          {"kind": "still", "pos": [95, 106, 175]}),
                self._dec("log", {"message": "watching"}),
                self._dec("pause", {"paused": True}),
                self._dec("ui:appoint_noble",
                          {"position": [95, 106, 175],
                           "unit_id": 42})]
        self.assertEqual(_interfering_indices(trio), frozenset())

    def test_dig_clear_interferes_with_dig(self):
        # A clear pulls the global dig_total down while a
        # designate pushes it up — batched, they can net to ~0
        # and false-fail both. decide() emits no clear today;
        # this is a guard for a future rule.
        pair = [self._dec("designate_dig",
                          {"box": [10, 10, 175, 12, 12, 175],
                           "mode": "dig"}),
                self._dec("designate_dig",
                          {"box": [20, 20, 175, 22, 22, 175],
                           "mode": "clear"})]
        self.assertEqual(_interfering_indices(pair), {0, 1})

    def test_two_digs_do_not_interfere(self):
        pair = [self._dec("designate_dig",
                          {"box": [10, 10, 175, 12, 12, 175],
                           "mode": "dig"}),
                self._dec("designate_dig",
                          {"box": [20, 20, 175, 22, 22, 175],
                           "mode": "down-stair"})]
        self.assertEqual(_interfering_indices(pair), frozenset())

    def test_deferred_twin_still_forces_fallback(self):
        # The check runs over the whole tick's list: the third
        # decision shares building 8 with the first, so both are
        # flagged even though the third would be deferred at cap 2
        # and never execute. Conservative, by design — the executed
        # set is only known once failures free slots.
        trio = [_brew(8, "drink:brew"), _cook(9, "food:cook"),
                _brew(8, "drink:brew-2")]
        self.assertEqual(_interfering_indices(trio), {0, 2})

    def test_action_targets_malformed_input(self):
        # Malformed kwargs never raise and never invent a key.
        # (kwargs come from decide(), internal — this table pins
        # the defensive shape so a future caller passing model
        # input cannot crash the tick or force a bogus fallback.)
        cases = [
            ("non-dict kwargs", "not a dict", frozenset()),
            ("string building_id",
             {"building_id": "8"}, frozenset()),
            ("bool building_id",
             {"building_id": True}, frozenset()),
            ("float building_id",
             {"building_id": 8.0}, frozenset()),
            ("None building_id",
             {"building_id": None}, frozenset()),
            ("pos as string",
             {"pos": "95,106,175"}, frozenset()),
            ("pos wrong length",
             {"pos": [95, 106]}, frozenset()),
            ("pos with bool",
             {"pos": [95, True, 175]}, frozenset()),
            ("pos with string",
             {"pos": [95, "106", 175]}, frozenset()),
            ("box wrong length",
             {"box": [10, 10, 175, 12, 12]}, frozenset()),
            ("box with string",
             {"box": [10, 10, 175, 12, 12, "175"]}, frozenset()),
            ("unit empty string",
             {"unit": ""}, frozenset()),
            ("unit bool",
             {"unit": True}, frozenset()),
            ("unit None",
             {"unit": None}, frozenset()),
            ("job_id bool",
             {"job_id": False}, frozenset()),
            ("valid int survives alongside junk",
             {"building_id": 8, "pos": "bad"},
             frozenset({("building", 8)})),
            ("valid pos survives alongside junk",
             {"pos": [95, 106, 175], "building_id": "8"},
             frozenset({("pos", (95, 106, 175))})),
        ]
        for name, kwargs, expected in cases:
            with self.subTest(name=name):
                d = self._dec("queue_job", kwargs)
                self.assertEqual(_action_targets(d), expected)


class BlockedGoalsTests(unittest.TestCase):
    """Decider-queued-backoff (2026-12-02): Planner.blocked_goals()
    names the goals in backoff with the action + kwargs that
    failed, so the snapshot's Blocked section can tell the model
    what not to repeat — the goal_key alone is opaque for model
    decisions (``queue_job:<digest>``)."""

    def test_failed_tick_records_action_and_kwargs(self):
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            records = _tick(planner, state, [_brew(8)],
                            act_result=_fail_act("shortage"))
            self.assertEqual(records[0]["status"], "failed")
            rec = planner._last_failure["drink:brew"]
            self.assertEqual(rec["action"], "queue_job")
            self.assertEqual(rec["kwargs"],
                             {"job": "brew", "building_id": 8})
            blocked = planner.blocked_goals()
            self.assertEqual(len(blocked), 1)
            self.assertEqual(blocked[0]["goal_key"], "drink:brew")
            self.assertEqual(blocked[0]["action"], "queue_job")
            self.assertEqual(blocked[0]["kwargs"],
                             {"job": "brew", "building_id": 8})
            self.assertTrue(1 <= blocked[0]["retry_in_s"] <= 60)
            planner.journal.close()

    def test_blocked_goals_sorted_soonest_first_and_expired_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            now = 1000000.0
            planner._record_failure("a", now - 50, "queue_job",
                                    {"job": "brew"})
            planner._record_failure("b", now - 10, "queue_job",
                                    {"job": "cook"})
            # Expired (backoff_s is 60): skipped, not listed.
            planner._record_failure("c", now - 61, "queue_job",
                                    {"job": "brew"})
            blocked = planner.blocked_goals(now=now)
            self.assertEqual(
                [e["goal_key"] for e in blocked], ["a", "b"])
            self.assertEqual(blocked[0]["retry_in_s"], 10)
            self.assertEqual(blocked[1]["retry_in_s"], 50)
            planner.journal.close()

    def test_blocked_goals_returns_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            planner._record_failure("a", 1000000.0, "queue_job",
                                    {"job": "brew"})
            blocked = planner.blocked_goals(now=1000000.0)
            blocked[0]["kwargs"]["job"] = "cook"
            blocked[0]["retry_in_s"] = 999
            again = planner.blocked_goals(now=1000000.0)
            self.assertEqual(again[0]["kwargs"], {"job": "brew"})
            self.assertNotEqual(again[0]["retry_in_s"], 999)
            planner.journal.close()

    def test_failure_time_tolerates_bare_float_and_junk(self):
        self.assertEqual(Planner._failure_time(123.0), 123.0)
        self.assertEqual(Planner._failure_time({"t": 45.0}), 45.0)
        self.assertEqual(Planner._failure_time({"t": "soon"}), 0.0)
        self.assertEqual(Planner._failure_time(None), 0.0)
        self.assertEqual(Planner._failure_time(True), 0.0)

    def test_record_failure_degrades_malformed_action_kwargs(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            planner._record_failure("a", 1000000.0, 7, ["x"])
            rec = planner._last_failure["a"]
            self.assertEqual(rec["action"], "")
            self.assertEqual(rec["kwargs"], {})
            planner.journal.close()

    def test_record_failure_stores_reason(self):
        # M5: the cause rides the record, and blocked_goals()
        # carries it — as a copy, like the kwargs.
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            planner._record_failure("a", 1000000.0, "queue_job",
                                    {"job": "brew"},
                                    fail_reason="only 8 barrels")
            rec = planner._last_failure["a"]
            self.assertEqual(rec["reason"], "only 8 barrels")
            blocked = planner.blocked_goals(now=1000000.0)
            self.assertEqual(blocked[0]["reason"], "only 8 barrels")
            blocked[0]["reason"] = "changed"
            again = planner.blocked_goals(now=1000000.0)
            self.assertEqual(again[0]["reason"], "only 8 barrels")
            planner.journal.close()

    def test_record_failure_without_reason_leaves_no_reason_key(self):
        # Old callers that pass no reason leave the record
        # exactly as before — no empty reason key to render.
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            planner._record_failure("a", 1000000.0, "queue_job",
                                    {"job": "brew"})
            self.assertNotIn("reason", planner._last_failure["a"])
            blocked = planner.blocked_goals(now=1000000.0)
            self.assertNotIn("reason", blocked[0])
            planner.journal.close()

    def test_record_failure_degrades_malformed_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            for bad in (7, "   ", ""):
                planner._record_failure("a", 1000000.0, "queue_job",
                                        {"job": "brew"},
                                        fail_reason=bad)
                self.assertNotIn("reason",
                                 planner._last_failure["a"])
            planner.journal.close()

    def test_postcondition_failure_records_verdict_reason(self):
        # M5+M6 end to end: a brew whose postcondition fails
        # with a limiting-factor reason lands that reason — the
        # verdict's reason alone, not the action's reason with
        # the "[postcondition failed: ...]" suffix — in the
        # backoff record and the Blocked entry.
        state = load_state()
        verdict_reason = (
            "expected 10 new brew job(s) on building #5 "
            "(job_type 211, reaction BREW_DRINK_FROM_PLANT), but "
            "matching jobs went 0 -> 8 (delta 8); 2 short — only "
            "8 empty barrels in stock")
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            with mock.patch.object(
                    Planner, "_collect_batch_state",
                    return_value={"stocks": {}}), \
                    mock.patch.object(
                        Planner, "_verify_against",
                        return_value=Verdict("fail", verdict_reason)):
                records = _tick(planner, state, [_brew(5)])
            self.assertEqual(records[0]["status"], "failed")
            self.assertEqual(
                planner._last_failure["drink:brew"]["reason"],
                verdict_reason)
            blocked = planner.blocked_goals()
            self.assertEqual(len(blocked), 1)
            self.assertEqual(blocked[0]["reason"], verdict_reason)
            planner.journal.close()

    def test_plain_failure_records_action_reason(self):
        # A plain action failure (no postcondition — VG-47)
        # records the action's own reason.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp, max_actions=2)
            records = _tick(planner, state, [_brew(8)],
                            act_result=_fail_act("shortage"))
            self.assertEqual(records[0]["status"], "failed")
            self.assertEqual(
                planner._last_failure["drink:brew"]["reason"],
                "shortage")
            planner.journal.close()


if __name__ == "__main__":
    unittest.main()
