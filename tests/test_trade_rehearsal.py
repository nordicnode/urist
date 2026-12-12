"""Offline tests for the live trade rehearsal (trade_rehearsal.py).

Most tests drive a fake game: one that answers every step, ones that
refuse each gate, and ones that die mid-run (once, and twice). The step
logic — what counts as a pass, which read-back proves it, what happens
after a crash — is proven there, and the live script only supplies the
processes. ``TestRealActionContract`` also drives the real
``actions.trade_*`` functions with a scripted DFHack client, so the
result shapes and refusal exceptions the script relies on are pinned
against the code, not only against the fake. No game, no display, no
RPC.
"""

import json
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import actions as real_actions  # noqa: E402
from dfagent_harness import trade_rehearsal as tr  # noqa: E402


class Res:
    """A fake ActionResult."""

    def __init__(self, ok=True, reason="", detail=None, after=None):
        self.ok = ok
        self.reason = reason
        self.detail = detail or {}
        self.after = after or {}


class FakeState:
    """The game facts the steps read, changed by the actions."""

    def __init__(self, arrives=True):
        self.flags = {}
        self.traders = []
        self.arrives = arrives
        self.screen_open = False
        self.broker_selected = []
        self.trader_selected = []
        self.depot_items = []


class FakeActions:
    """Programmable actions; every call is recorded."""

    def __init__(self, state):
        self.state = state
        self.calls = []
        self.overrides = {}

    def _do(self, name, *a, **kw):
        # a[0] is the client; the goods list is the next positional
        # argument (or the ``items`` keyword).
        self.calls.append(name)
        if name in self.overrides:
            value = self.overrides[name]
            return value(*a, **kw) if callable(value) else value
        if name == "trade_enter":
            if not self.state.traders:
                return Res(False, "no trader is at depot — run "
                                  "trade_request_trader")
            self.state.screen_open = True
            return Res(detail={"has_traders": True})
        if name == "trade_request_trader":
            self.state.flags = {"trader_requested": True}
            if self.state.arrives:
                self.state.traders = ["merchant"]
            return Res(detail={"trader_requested": True})
        if name == "trade_move_goods":
            items = a[1] if len(a) > 1 else kw.get("items") or []
            self.state.depot_items = [i["item_id"] for i in items]
            return Res(after={"jobs": [11, 12]}, detail={
                "jobs": [{"item_id": i["item_id"], "job_id": jid}
                         for i, jid in zip(items, (11, 12))]})
        if name in ("trade_sell", "trade_buy"):
            items = a[1] if len(a) > 1 else kw.get("items")
            selected = [{"item_id": i["item_id"]} for i in items]
            if name == "trade_sell":
                self.state.broker_selected = selected
            else:
                self.state.trader_selected = selected
            return Res(detail={"selected": len(selected)})
        if name == "trade_confirm":
            sell = kw.get("sell") or []
            buy = kw.get("buy") or []
            if not sell and buy:
                return Res(False, "the merchant refused the offer",
                           {"trade_reply": "RefusedLoss"})
            self.state.screen_open = False
            effect = {
                "ok": True, "mismatches": [],
                "sold": [{"item_id": s["item_id"],
                          "wanted": s.get("count", 1),
                          "before": 1, "after": 1,
                          "trader_before": False,
                          "trader_after": True,
                          "ok": True} for s in sell],
                "bought": [{"item_id": b["item_id"],
                            "wanted": b.get("count", 1),
                            "before": b.get("count", 1),
                            "after": b.get("count", 1),
                            "trader_before": True,
                            "trader_after": False,
                            "ok": True} for b in buy]}
            return Res(after={"reply": "TradeAccepted"},
                       detail={"trade_reply": "TradeAccepted",
                               "reply": "TradeAccepted",
                               "effect": effect})
        if name == "trade_leave":
            self.state.screen_open = False
            return Res(reason="nothing to close")
        raise AssertionError(f"unexpected action {name}")

    def __getattr__(self, name):
        return lambda *a, **kw: self._do(name, *a, **kw)


class FakeProbe:
    def __init__(self, state):
        self.state = state

    def depot(self):
        return {"depot": {
            "id": 12, "pos": [97, 108, 175],
            "trade_flags": dict(self.state.flags),
            "items": [{"id": i} for i in self.state.depot_items],
            "traders_at_depot": list(self.state.traders),
        }}

    def screen(self):
        return {"open": bool(self.state.screen_open),
                "has_traders": bool(self.state.traders),
                "broker_selected": self.state.broker_selected,
                "trader_selected": self.state.trader_selected}


class FakeGame:
    def __init__(self, *, start_error=None, arrives=True):
        self.state = FakeState(arrives=arrives)
        self.probe = FakeProbe(self.state)
        self.actions = FakeActions(self.state)
        self.client = object()
        self.start_error = start_error
        self.started = 0
        self.stopped = 0
        self.restarts = 0
        self.loads = 0
        self._sleeps = []
        self.clock_calls = []

    def start(self):
        self.started += 1
        if self.start_error is not None:
            raise self.start_error

    def load_save(self):
        self.loads += 1

    def set_paused(self, paused):
        self.clock_calls.append(paused)

    def restart(self):
        # A restart reloads the save: every step's state is gone.
        self.restarts += 1
        self.stopped += 1
        arrives = self.state.arrives
        self.state = FakeState(arrives=arrives)
        self.probe.state = self.state
        self.actions.state = self.state
        self.started += 1

    def stop(self):
        self.stopped += 1


def _config(wait=3.0, poll=1.0):
    return {"sell_items": [{"item_id": 4717}],
            "buy_items": [{"item_id": 9001, "count": 2}],
            "trader_wait_s": wait, "trader_poll_s": poll,
            "goods_wait_s": wait}


def _rows(path):
    return [json.loads(line) for line in
            Path(path).read_text().splitlines() if line.strip()]


def _run(game, *, steps=None, config=None, dry_run=False,
         max_restarts=1, env_checks=None, tmp=None):
    tmp = tmp or tempfile.mkdtemp()
    out = Path(tmp) / "live.jsonl"
    result = tr.run_rehearsal(game, out_path=out, steps=steps,
                              config=config or _config(),
                              dry_run=dry_run,
                              max_restarts=max_restarts,
                              env_checks=env_checks,
                              echo=lambda _m: None)
    return result, _rows(out)


class TestHappyPath(unittest.TestCase):
    def test_all_ten_steps_pass_with_read_backs(self):
        game = FakeGame()
        result, rows = _run(game)
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.restarts, 0)
        steps = [r for r in rows if r["kind"] == "step"]
        self.assertEqual([r["number"] for r in steps],
                         list(range(1, 11)))
        for row in steps:
            self.assertEqual(row["status"], "pass")
            self.assertTrue(row["action"])
            self.assertIsInstance(row["evidence"], dict)
            self.assertTrue(row["ts"].endswith("+00:00"))
        by_key = {r["step"]: r for r in steps}
        self.assertTrue(by_key["request_trader"]["evidence"]
                        ["trade_flags"]["trader_requested"])
        self.assertEqual(by_key["move_goods"]["evidence"]["job_ids"],
                         [11, 12])
        self.assertTrue(by_key["enter"]["evidence"]["screen"]["open"])
        self.assertEqual(by_key["refused_offer"]["evidence"]["reply"],
                         "RefusedLoss")
        self.assertEqual(by_key["accepted_offer"]["evidence"]["reply"],
                         "TradeAccepted")
        self.assertTrue(by_key["accepted_offer"]["evidence"]
                        ["effect"]["ok"])
        summary = [r for r in rows if r["kind"] == "summary"][-1]
        self.assertEqual(summary["status"], "pass")
        self.assertEqual(summary["steps_run"], 10)
        self.assertEqual(game.started, 1)
        self.assertEqual(game.stopped, 1)
        self.assertEqual(game.loads, 1)  # the fort is loaded once, first
        # The trader and goods waits ran with the clock running,
        # re-paused after each. Each wait also re-unpauses per
        # poll (announcement auto-pauses stall a wait that only
        # unpaused once, live-verified 2026-12-12).
        self.assertEqual(game.clock_calls,
                         [False, False, True, False, False, True])
        self.assertEqual(
            [r["step"] for r in steps],
            ["no_trader_refusal", "request_trader",
             "wait_for_trader", "move_goods", "enter",
             "select_buy", "refused_offer", "select_sell",
             "leave", "accepted_offer"])

    def test_the_run_loads_the_fort_and_binds_after_start(self):
        # The real game fills client/actions/probe in start() and loads
        # the save itself. Found live 2026-12-09: Ctx kept the Nones and
        # the run never called load_save, so the steps ran against the
        # title screen and step 1 raised AttributeError.
        game = FakeGame()
        game.client = None
        game.actions = None
        game.probe = None
        real_start = game.start

        def start():
            real_start()
            game.client = object()
            game.actions = FakeActions(game.state)
            game.probe = FakeProbe(game.state)
        game.start = start
        result, rows = _run(game)
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(game.loads, 1)
        self.assertEqual([r["kind"] for r in rows].count("step"), 10)

    def test_the_step_list_is_ten_named_steps(self):
        keys = [s.key for s in tr.STEPS]
        self.assertEqual(len(keys), 10)
        self.assertEqual(len(set(keys)), 10)
        self.assertEqual(tr.step_index("enter", tr.STEPS), 4)
        for step in tr.STEPS:
            self.assertTrue(step.action)
            self.assertTrue(step.title)

    def test_rows_carry_the_schema_and_time(self):
        game = FakeGame()
        _result, rows = _run(game)
        for row in rows:
            self.assertEqual(row["schema"], tr.RESULT_SCHEMA)
            self.assertIn(row["kind"], {"gate", "step", "crash_restart",
                                        "summary", "cleanup"})


class TestGateRefusals(unittest.TestCase):
    def test_environment_failure_stops_before_the_game(self):
        game = FakeGame()
        checks = [tr.EnvCheck("display", False, "no display", ":99")]
        result, rows = _run(game, env_checks=checks)
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "display")
        self.assertEqual(game.started, 0)
        gate = [r for r in rows if r["kind"] == "gate"][0]
        self.assertEqual(gate["status"], "fail")
        self.assertIn(":99", gate["hint"])
        self.assertEqual([r for r in rows if r["kind"] == "summary"][-1]
                         ["status"], "fail")

    def test_rpc_gate_is_loud_and_still_stops_the_game(self):
        err = tr.RehearsalError("rpc", "RPC did not answer",
                                "game log tail: boom")
        game = FakeGame(start_error=err)
        tmp = tempfile.mkdtemp()
        out = Path(tmp) / "live.jsonl"
        with self.assertRaises(tr.RehearsalError) as ctx:
            tr.run_rehearsal(game, out_path=out, config=_config(),
                             echo=lambda _m: None)
        self.assertEqual(ctx.exception.stage, "rpc")
        self.assertIn("game log tail: boom", str(ctx.exception))
        self.assertGreaterEqual(game.stopped, 1)
        summary = [r for r in _rows(out) if r["kind"] == "summary"][-1]
        self.assertEqual(summary["status"], "fail")
        self.assertIn("RPC", summary["detail"])

    def test_a_stage_refusal_writes_its_own_gate_row(self):
        # docs/LIVE_TRADE_REHEARSAL.md: "a gate row is in the result
        # file" for every stage that stops the run. The depot gate
        # refusal is a live fact, so it must be a row, not only the
        # summary's detail (found live 2026-12-09).
        err = tr.RehearsalError(
            "depot gate",
            "no usable trade depot: no trade depot on the map",
            "build the depot on this save and retry")
        game = FakeGame(start_error=err)
        tmp = tempfile.mkdtemp()
        out = Path(tmp) / "live.jsonl"
        with self.assertRaises(tr.RehearsalError):
            tr.run_rehearsal(game, out_path=out, config=_config(),
                             echo=lambda _m: None)
        rows = _rows(out)
        gate = [r for r in rows if r["kind"] == "gate"][-1]
        self.assertEqual(gate["name"], "depot gate")
        self.assertEqual(gate["status"], "fail")
        self.assertIn("no trade depot on the map", gate["detail"])
        self.assertIn("build the depot", gate["hint"])
        self.assertEqual(rows[-1]["kind"], "summary")
        self.assertEqual(rows[-1]["status"], "fail")

    def test_no_trader_at_start_passes_the_refusal_step(self):
        # No trader at the depot yet is the normal start: step 1 records
        # the refusal (a fact) and the run goes on.
        game = FakeGame()
        result, rows = _run(game)
        self.assertTrue(result.ok)
        first = [r for r in rows if r["kind"] == "step"][0]
        self.assertIn("trade_request_trader", first["evidence"]["reason"])

    def test_a_trader_that_never_arrives_fails_step_three(self):
        game = FakeGame(arrives=False)
        result, rows = _run(game, config=_config(wait=2.0, poll=1.0))
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "wait_for_trader")
        step = [r for r in rows if r["kind"] == "step"][-1]
        self.assertIn("no trader reached the depot", step["detail"])

    def test_screen_opening_with_no_trader_is_a_failure(self):
        game = FakeGame()
        game.actions.overrides["trade_enter"] = Res(detail={})
        result, rows = _run(game, steps=[tr.STEPS[0]])
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "no_trader_refusal")
        self.assertIn("no-trader gate", rows[-2]["detail"])


class TestStepRefusals(unittest.TestCase):
    def test_request_trader_without_a_flag_fails(self):
        game = FakeGame()
        game.actions.overrides["trade_request_trader"] = Res(detail={})
        result, rows = _run(game)
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "request_trader")
        self.assertIn("do not read back",
                      [r for r in rows if r["kind"] == "step"][-1]["detail"])

    def test_move_goods_without_job_ids_fails(self):
        game = FakeGame()
        game.actions.overrides["trade_move_goods"] = Res(detail={})
        result, rows = _run(game)
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "move_goods")
        self.assertIn("no hauling job ids",
                      [r for r in rows if r["kind"] == "step"][-1]["detail"])

    def test_enter_without_a_screen_fails(self):
        game = FakeGame()

        def enter_ok_but_closed(*_a, **_kw):
            return Res(detail={"has_traders": True})
        game.actions.overrides["trade_enter"] = enter_ok_but_closed
        result, rows = _run(game, steps=[tr.STEPS[0], tr.STEPS[1],
                                         tr.STEPS[2], tr.STEPS[3],
                                         tr.STEPS[4]])
        # Step 1 also uses trade_enter: it now "opens" the screen, so
        # that refusal is the first failure and the run stops there.
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "no_trader_refusal")

    def test_enter_ok_with_no_traders_on_screen_fails(self):
        game = FakeGame()
        game.state.traders = ["merchant"]

        def open_ok(*_a, **_kw):
            game.state.screen_open = True
            return Res(detail={})
        game.actions.overrides["trade_enter"] = open_ok

        def screen_without_traders():
            return {"open": True, "has_traders": False}
        game.probe.screen = screen_without_traders
        result, rows = _run(game, steps=[tr.STEPS[4]])
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "enter")
        self.assertIn("no traders",
                      [r for r in rows if r["kind"] == "step"][-1]["detail"])

    def test_sell_selection_that_does_not_read_back_fails(self):
        game = FakeGame()
        game.actions.overrides["trade_sell"] = Res(detail={})
        result, rows = _run(game)
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "select_sell")
        self.assertIn("sell selection [] does not read back",
                      [r for r in rows if r["kind"] == "step"][-1]["detail"])

    def test_buy_selection_that_does_not_read_back_fails(self):
        game = FakeGame()
        game.actions.overrides["trade_buy"] = Res(detail={})
        result, rows = _run(game)
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "select_buy")

    def test_bad_offer_accepted_is_a_failure(self):
        game = FakeGame()
        game.actions.overrides["trade_confirm"] = Res(
            detail={"trade_reply": "TradeAccepted"})
        result, rows = _run(game)
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "refused_offer")
        self.assertIn("accepted an offer of nothing",
                      [r for r in rows if r["kind"] == "step"][-1]["detail"])

    def test_refusal_with_no_reply_string_fails(self):
        game = FakeGame()
        game.actions.overrides["trade_confirm"] = Res(False, "refused")
        result, rows = _run(game)
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "refused_offer")
        self.assertIn("no trade_reply string",
                      [r for r in rows if r["kind"] == "step"][-1]["detail"])

    def test_leave_that_leaves_the_screen_up_fails(self):
        game = FakeGame()
        game.state.screen_open = True

        def leave_but_stay(*_a, **_kw):
            return Res()
        game.actions.overrides["trade_leave"] = leave_but_stay
        result, rows = _run(game, steps=[tr.STEPS[8]])
        # The screen is left up by the fake action; the read-back is
        # what catches it.
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "leave")
        self.assertIn("still up",
                      [r for r in rows if r["kind"] == "step"][-1]["detail"])

    def test_accepted_offer_with_goods_still_at_depot_fails(self):
        game = FakeGame()

        def confirm(*_a, **_kw):
            sell = _kw.get("sell") or []
            if not sell:
                return Res(False, "refused",
                           {"trade_reply": "RefusedLoss"})
            effect = {"ok": False,
                      "mismatches": ["sold item #4717 still reads "
                                     "trader=False after the trade; "
                                     "ownership did not move"],
                      "sold": [{"item_id": 4717, "wanted": 1,
                                "before": 1, "after": 1,
                                "trader_before": False,
                                "trader_after": False,
                                "ok": False}],
                      "bought": [{"item_id": 9001, "wanted": 2,
                                  "before": 2, "after": 2,
                                  "trader_before": True,
                                  "trader_after": False,
                                  "ok": True}]}
            return Res(detail={"trade_reply": "TradeAccepted",
                               "effect": effect})
        game.actions.overrides["trade_confirm"] = confirm
        result, rows = _run(game)
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "accepted_offer")
        self.assertIn("ownership did not move",
                      [r for r in rows if r["kind"] == "step"][-1]["detail"])

    def test_accepted_offer_refused_is_a_failure(self):
        game = FakeGame()

        def confirm(*_a, **_kw):
            sell = _kw.get("sell") or []
            if not sell:
                return Res(False, "refused",
                           {"trade_reply": "RefusedLoss"})
            return Res(False, "the merchant refused the good offer",
                       {"trade_reply": "RefusedLoss"})
        game.actions.overrides["trade_confirm"] = confirm
        result, _rows_ = _run(game)
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "accepted_offer")



class TestSequenceRepairs(unittest.TestCase):
    """Critic round: arrival wait, cleanup honesty, select-all."""

    def test_goods_that_never_arrive_fail_step_four(self):
        game = FakeGame()
        game.actions.overrides["trade_move_goods"] = Res(
            after={"jobs": [11]})
        result, rows = _run(game, config=_config(wait=1.0, poll=0.5))
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "move_goods")
        step = [r for r in rows if r["kind"] == "step"][-1]
        self.assertIn("did not reach the depot", step["detail"])
        # The clock was re-paused even though the wait failed.
        self.assertEqual(game.clock_calls[-1], True)

    def test_cleanup_failure_fails_the_summary(self):
        game = FakeGame()

        def stop_fails():
            raise RuntimeError("DF would not die")
        game.stop = stop_fails
        result, rows = _run(game)
        self.assertFalse(result.ok)
        self.assertEqual(rows[-1]["kind"], "summary")
        self.assertEqual(rows[-1]["status"], "fail")
        self.assertIn("cleanup", rows[-1]["detail"])
        self.assertTrue(any(r["kind"] == "cleanup"
                            and r["status"] == "fail" for r in rows))

    def test_select_steps_select_every_named_item(self):
        game = FakeGame()
        game.state.traders = ["merchant"]
        game.state.screen_open = True
        ctx = tr.Ctx(client=object(), actions=game.actions,
                     probe=game.probe,
                     config={"sell_items": [{"item_id": 4717},
                                            {"item_id": 4718}],
                             "buy_items": [{"item_id": 9001},
                                           {"item_id": 9002}]})
        tr._step_select_sell(ctx)  # noqa: SLF001
        tr._step_select_buy(ctx)  # noqa: SLF001
        self.assertEqual(
            [r["item_id"] for r in game.state.broker_selected],
            [4717, 4718])
        self.assertEqual(
            [r["item_id"] for r in game.state.trader_selected],
            [9001, 9002])

class TestCrashRestart(unittest.TestCase):
    def _die_once(self, game, action="trade_buy"):
        fired = {"done": False}
        original = getattr(game.actions, "_do")

        def wrapper(name, *a, **kw):
            if name == action and not fired["done"]:
                fired["done"] = True
                raise tr.GameDead("DF aborted (SIGABRT)")
            return original(name, *a, **kw)
        game.actions._do = wrapper
        return fired

    def test_one_crash_is_survived_and_recorded(self):
        game = FakeGame()
        fired = self._die_once(game)
        result, rows = _run(game)
        self.assertTrue(fired["done"])
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.restarts, 1)
        self.assertEqual(game.restarts, 1)
        # Two loads: the run loads the fort before step 1, and the
        # restart loads it again. (The old expectation of one load was
        # the bug that ran the steps against the title screen.)
        self.assertEqual(game.loads, 2)
        crash = [r for r in rows if r["kind"] == "crash_restart"]
        self.assertEqual(len(crash), 1)
        self.assertEqual(crash[0]["resume_at"], "no_trader_refusal")
        self.assertIn("8-minute", crash[0]["detail"])
        self.assertTrue(any(
            r["kind"] == "step" and r["status"] == "interrupted"
            for r in rows))
        # No fail row hides under the passing summary.
        self.assertFalse(any(r["status"] == "fail" for r in rows))
        summary = [r for r in rows if r["kind"] == "summary"][-1]
        self.assertEqual(summary["status"], "pass")
        self.assertEqual(summary["restarts"], 1)
        self.assertIn("restart survived", summary["detail"])

    def test_two_crashes_fail_loudly(self):
        game = FakeGame()

        def always_dead(*_a, **_kw):
            raise tr.GameDead("DF aborted twice")
        game.actions.overrides["trade_buy"] = always_dead
        result, rows = _run(game)
        self.assertFalse(result.ok)
        self.assertEqual(result.restarts, 1)
        self.assertEqual(game.restarts, 1)
        summary = [r for r in rows if r["kind"] == "summary"][-1]
        self.assertEqual(summary["status"], "fail")
        self.assertIn("restart budget is spent", summary["detail"])
        self.assertGreaterEqual(game.stopped, 1)

    def test_crash_with_no_budget_fails_at_once(self):
        game = FakeGame()

        def dead_probe():
            raise tr.GameDead("dead")
        game.probe.depot = dead_probe
        result, _rows_ = _run(game, max_restarts=0)
        self.assertFalse(result.ok)
        self.assertEqual(game.restarts, 0)
        self.assertIn("restart budget", result.detail)

    def test_restart_that_fails_is_reported(self):
        game = FakeGame()

        def die(*_a, **_kw):
            raise tr.GameDead("DF aborted")

        def restart_fails():
            raise tr.RehearsalError("rpc", "restart: no RPC",
                                    "game log tail: dead")
        game.actions.overrides["trade_buy"] = die
        game.restart = restart_fails
        tmp = tempfile.mkdtemp()
        out = Path(tmp) / "live.jsonl"
        with self.assertRaises(tr.RehearsalError):
            tr.run_rehearsal(game, out_path=out, config=_config(),
                             echo=lambda _m: None)
        rows = _rows(out)
        summary = [r for r in rows if r["kind"] == "summary"][-1]
        self.assertEqual(summary["status"], "fail")
        self.assertIn("restart", summary["detail"])
        # The crash row is a fail, written after the restart
        # attempt — never a pass recorded before it.
        crash = [r for r in rows if r["kind"] == "crash_restart"]
        self.assertEqual([r["status"] for r in crash], ["fail"])
        self.assertEqual(rows[-1]["kind"], "summary")


class TestDryRun(unittest.TestCase):
    def test_lists_the_steps_and_touches_nothing(self):
        game = FakeGame()
        checks = [tr.EnvCheck("display", True, "display :0 has a socket")]
        result, rows = _run(game, dry_run=True, env_checks=checks)
        self.assertTrue(result.ok)
        self.assertEqual(game.started, 0)
        planned = [r for r in rows if r["kind"] == "step"]
        self.assertEqual(len(planned), 10)
        self.assertTrue(all(r["status"] == "planned" for r in planned))
        self.assertEqual(planned[0]["step"], "no_trader_refusal")
        self.assertEqual(planned[-1]["step"], "accepted_offer")
        summary = [r for r in rows if r["kind"] == "summary"][-1]
        self.assertIn("no game was touched", summary["detail"])

    def test_dry_run_still_fails_a_bad_environment(self):
        # The steps are listed even when a gate fails: the mode shows
        # both what would run and what is missing.
        game = FakeGame()
        checks = [tr.EnvCheck("game binary", False, "no ./dfhack",
                              "pass --df-dir")]
        result, rows = _run(game, dry_run=True, env_checks=checks)
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "game binary")
        self.assertEqual(game.started, 0)
        self.assertEqual(len([r for r in rows if r["kind"] == "step"]), 10)
        summary = [r for r in rows if r["kind"] == "summary"][-1]
        self.assertEqual(summary["status"], "fail")
        self.assertIn("no game was touched", summary["detail"])


class TestEnvironmentChecks(unittest.TestCase):
    def test_no_display_fails_with_the_fix(self):
        checks = tr.check_environment(display=None, df_dir=None,
                                      dfhack_port=5000,
                                      which=lambda _n: "/usr/bin/xdotool")
        bad = tr.first_failure(checks)
        self.assertEqual(bad.name, "display")
        self.assertIn("--own-display", bad.hint)

    def test_display_without_a_socket_fails(self):
        checks = tr.check_environment(display=":987", df_dir=None,
                                      dfhack_port=5000,
                                      which=lambda _n: "/usr/bin/xdotool")
        bad = tr.first_failure(checks)
        self.assertEqual(bad.name, "display")
        self.assertIn("no socket", bad.detail)

    def test_own_display_gate_checks_xvfb_not_the_socket(self):
        # --own-display :N starts Xvfb in this run, so the socket cannot
        # exist at gate time (found live 2026-12-09: the documented
        # command refused at the display gate every time).
        checks = tr.check_environment(
            display=":987", df_dir=None, dfhack_port=5000,
            own_display=True,
            which=lambda n: "/usr/bin/Xvfb" if n == "Xvfb"
            else "/usr/bin/xdotool")
        disp = [c for c in checks if c.name == "display"][0]
        self.assertTrue(disp.ok)
        self.assertIn("started by this run", disp.detail)
        self.assertIn(":987", disp.detail)

    def test_own_display_without_xvfb_fails(self):
        checks = tr.check_environment(
            display=":987", df_dir=None, dfhack_port=5000,
            own_display=True, which=lambda _n: None)
        disp = [c for c in checks if c.name == "display"][0]
        self.assertFalse(disp.ok)
        self.assertIn("Xvfb is not on PATH", disp.detail)

    def test_missing_game_binary_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            checks = tr.check_environment(display=":987", df_dir=Path(tmp),
                                          dfhack_port=5000,
                                          which=lambda _n: "x")
            binary = [c for c in checks if c.name == "game binary"][0]
            self.assertFalse(binary.ok)
            self.assertIn("does not exist", binary.detail)

    def test_missing_xdotool_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            df = Path(tmp)
            dfhack = df / "dfhack"
            dfhack.write_text("#!/bin/sh\n")
            dfhack.chmod(0o755)
            checks = tr.check_environment(display=":987", df_dir=df,
                                          dfhack_port=5000,
                                          which=lambda _n: None)
            xd = [c for c in checks if c.name == "xdotool"][0]
            self.assertFalse(xd.ok)
            self.assertIn("install xdotool", xd.hint)

    def test_non_executable_dfhack_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            df = Path(tmp)
            dfhack = df / "dfhack"
            dfhack.write_text("#!/bin/sh\n")
            dfhack.chmod(0o644)
            checks = tr.check_environment(display=":987", df_dir=df,
                                          dfhack_port=5000,
                                          which=lambda _n: "x")
            binary = [c for c in checks if c.name == "game binary"][0]
            self.assertFalse(binary.ok)
            self.assertIn("chmod", binary.hint)

    def test_busy_port_fails(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen(1)
            port = sock.getsockname()[1]
            checks = tr.check_environment(display=None, df_dir=None,
                                          dfhack_port=port,
                                          which=lambda _n: "x")
            busy = [c for c in checks if c.name == "dfhack rpc port"][0]
            self.assertFalse(busy.ok)
            self.assertIn("already listening", busy.detail)


class TestLockFile(unittest.TestCase):
    def test_acquire_and_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.lock"
            lock = tr.LockFile(path, pid=1234)
            self.assertIsNone(lock.acquire())
            self.assertEqual(path.read_text(), "1234")
            lock.release()
            self.assertFalse(path.exists())
            lock.release()
            self.assertFalse(path.exists())

    def test_live_holder_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.lock"
            path.write_text(str(os.getpid()))
            lock = tr.LockFile(path, pid=999)
            with self.assertRaises(tr.RehearsalError) as ctx:
                lock.acquire()
            self.assertEqual(ctx.exception.stage, "lock")
            self.assertIn("another rehearsal", ctx.exception.detail)

    def test_stale_lock_is_removed_with_a_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.lock"
            path.write_text("999999")
            lock = tr.LockFile(path, pid=42)
            self.assertIn("stale lock", lock.acquire() or "")
            self.assertEqual(path.read_text(), "42")
            lock.release()

    def test_garbage_lock_is_treated_as_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.lock"
            path.write_text("not a pid")
            lock = tr.LockFile(path, pid=42)
            self.assertIn("stale lock", lock.acquire() or "")
            lock.release()


class TestParseItems(unittest.TestCase):
    def test_ids_and_counts(self):
        self.assertEqual(tr.parse_items("4717, 9001:2"),
                         [{"item_id": 4717},
                          {"item_id": 9001, "count": 2}])

    def test_refusals(self):
        for bad in ("", "abc", "12:x", "12:0"):
            with self.assertRaises(tr.RehearsalError):
                tr.parse_items(bad)


# -- steps against the real actions ---------------------------------------

class ScriptedClient:
    """A DFHack client that returns scripted helper responses, in order."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = 0

    def run_lua_json(self, code, timeout=None):
        self.calls += 1
        if not self.responses:
            raise AssertionError("unexpected helper call")
        return self.responses.pop(0)


def _depot_dump(*, items=None, traders=(5407,), caravans=True,
                requested=False):
    depot = {"id": 10, "x": 112, "y": 101, "z": 175,
             "center": [114, 103, 175], "accessible": 3,
             "trader_requested": requested,
             "anyone_can_trade": False, "times_used": None,
             "items": list(items or [])}
    car = {"id": 0, "entity": 12, "race": "Dwarven",
           "civ_name": "The Mountainhomes", "trade_state": "AtDepot",
           "time_remaining": 3600,
           "merchants": [{"unit_id": 5407, "name": "As",
                          "at_depot": True}]}
    return {"ok": True, "depots": [depot],
            "caravans": [car] if caravans else [],
            "traders_at_depot": list(traders)}


def _screen(**over):
    s = {"ok": True, "is_trade_screen": True,
         "focus": "tradegoods/Trading", "has_traders": True,
         "is_unloading": False, "depot_id": 10, "caravan_entity": 12,
         "trade_state": "AtDepot", "trader_name": "Urist",
         "broker_name": "As", "trade_reply": "Welcome",
         "has_offer": False, "in_right_pane": True,
         "broker": [{"id": 4717, "count": 3, "selected": True}],
         "trader": [{"id": 9001, "count": 5, "selected": True}],
         "counteroffer": []}
    s.update(over)
    return s


class StaticProbe:
    """The real probe's parsed shapes, held still for one step."""

    def __init__(self, dump, *, open_=False):
        self.dump = dump
        self.open = open_

    def depot(self):
        return self.dump

    def screen(self):
        if not self.open:
            return {"is_trade_screen": False, "has_traders": False}
        return _screen()


class TestRealActionContract(unittest.TestCase):
    """The one command drives the real actions, not a friendly fake.

    These tests call ``actions.trade_*`` (the real code, with a
    scripted DFHack client) through the rehearsal steps. They pin the
    contract the live script relies on: a refusal arrives as a
    ``_Fail`` and the step reads it, the probe is the parsed depot
    dump (not the fake's ``{"depot": ...}``), ``trade_move_goods``
    reports jobs in ``after``/``detail``, and the accepted trade
    passes only on the depot count read-back.
    """

    def _ctx(self, client, dump, *, open_=False, config=None):
        return tr.Ctx(client=client, actions=real_actions,
                      probe=StaticProbe(dump, open_=open_),
                      config=config or {})

    def test_step_one_reads_a_real_no_trader_refusal(self):
        dump = _depot_dump(traders=())
        client = ScriptedClient(dump)
        ev = tr._step_no_trader(self._ctx(client, dump))  # noqa: SLF001
        self.assertIn("trade_request_trader", ev["reason"])
        self.assertEqual(ev["kind"], "precondition")
        self.assertFalse(ev["screen_open"])

    def test_step_two_accepts_the_real_depot_dump_shape(self):
        client = ScriptedClient(
            _depot_dump(traders=()),
            {"ok": True, "depot_id": 10,
             "trader_requested": True,
             "anyone_can_trade": False},
        )
        dump = _depot_dump(traders=(), requested=True)
        ev = tr._step_request_trader(self._ctx(client, dump))  # noqa: SLF001
        self.assertTrue(ev["trade_flags"]["trader_requested"])

    def test_step_three_reads_traders_from_the_real_dump(self):
        ev = tr._step_wait_for_trader(  # noqa: SLF001
            self._ctx(ScriptedClient(), _depot_dump()))
        self.assertEqual(ev["traders_at_depot"], [5407])

    def test_step_four_reads_the_real_job_shape(self):
        client = ScriptedClient(
            _depot_dump(),
            {"ok": True, "depot_id": 10,
             "jobs": [{"item_id": 4717, "job_id": 11},
                      {"item_id": 4718, "job_id": 12}]},
        )
        jobs = {"list": [{"id": 11, "type": "BringItemToDepot"},
                         {"id": 12, "type": "BringItemToDepot"}]}
        with mock.patch.object(real_actions, "_read_section",
                               return_value=jobs):
            ctx = self._ctx(
                client,
                _depot_dump(items=[{"id": 4717, "count": 1},
                                   {"id": 4718, "count": 1}]),
                config={"sell_items": [{"item_id": 4717},
                                       {"item_id": 4718}]})
            ev = tr._step_move_goods(ctx)  # noqa: SLF001
        self.assertEqual(ev["job_ids"], [11, 12])

    def test_step_seven_reads_the_game_refusal_reply(self):
        screen = _screen(broker=[{"id": 4717, "count": 3,
                                  "selected": False}])
        client = ScriptedClient(
            screen,
            _depot_dump(items=[{"id": 4717, "count": 3}]),
            {"ok": True, "screen": _screen(
                trade_reply="RefusedLoss",
                broker=[{"id": 4717, "count": 3,
                         "selected": False}])},
        )
        ctx = self._ctx(
            client, _depot_dump(), open_=True,
            config={"buy_items": [{"item_id": 9001, "count": 5}]})
        ev = tr._step_refused_offer(ctx)  # noqa: SLF001
        self.assertEqual(ev["reply"], "RefusedLoss")
        self.assertTrue(ev["screen_open"])

    def test_step_ten_requires_the_moved_quantities(self):
        # Re-enter, re-select both sides, then confirm.
        client = ScriptedClient(
            _depot_dump(), {"ok": True, "screen": _screen()},
            _screen(), {"ok": True, "screen": _screen()},
            _screen(), {"ok": True, "screen": _screen()},
            _screen(),
            _depot_dump(items=[{"id": 4717, "count": 3,
                                "trader": False},
                               {"id": 9001, "count": 5,
                                "trader": True}]),
            {"ok": True, "screen": _screen(trade_reply="TradeAccepted")},
            _depot_dump(items=[{"id": 4717, "count": 3,
                                "trader": True},
                               {"id": 9001, "count": 5,
                                "trader": False}]),
        )
        ctx = self._ctx(
            client, _depot_dump(), open_=True,
            config={"sell_items": [{"item_id": 4717}],
                    "buy_items": [{"item_id": 9001, "count": 5}]})
        ev = tr._step_accepted_offer(ctx)  # noqa: SLF001
        self.assertEqual(ev["reply"], "TradeAccepted")
        self.assertEqual(ev["effect"]["sold"][0]["trader_after"], True)
        self.assertEqual(ev["effect"]["bought"][0]["trader_after"], False)

    def test_step_ten_fails_when_the_bought_count_is_short(self):
        client = ScriptedClient(
            _depot_dump(), {"ok": True, "screen": _screen()},
            _screen(), {"ok": True, "screen": _screen()},
            _screen(), {"ok": True, "screen": _screen()},
            _screen(),
            _depot_dump(items=[{"id": 4717, "count": 3,
                                "trader": False},
                               {"id": 9001, "count": 5,
                                "trader": True}]),
            {"ok": True, "screen": _screen(trade_reply="TradeAccepted")},
            _depot_dump(items=[{"id": 4717, "count": 3,
                                "trader": True},
                               {"id": 9001, "count": 5,
                                "trader": True}]),
        )
        ctx = self._ctx(
            client, _depot_dump(), open_=True,
            config={"sell_items": [{"item_id": 4717}],
                    "buy_items": [{"item_id": 9001, "count": 5}]})
        with self.assertRaises(tr.StepFail) as caught:
            tr._step_accepted_offer(ctx)  # noqa: SLF001
        self.assertIn("ownership did not move",
                      caught.exception.detail)


if __name__ == "__main__":
    unittest.main()


class TestBridgeClientContract(unittest.TestCase):
    """The script's Bridge must not prepend the client twice.

    Live-found 2026-12-12: steps pass ctx.client (the pinned
    Ctx.actions contract) and Bridge prepended its own, so
    trade_enter read the client object as depot_id and step 1
    failed before touching the game.
    """

    def test_bridge_passes_the_steps_client_once(self):
        import importlib.util
        path = (Path(__file__).resolve().parent.parent
                / "scripts" / "rehearse_trade.py")
        sys.path.insert(0, str(path.parent))
        spec = importlib.util.spec_from_file_location(
            "rehearse_trade", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        client = object()
        bridge = mod.Bridge(client)
        with mock.patch.object(mod.actions, "trade_enter",
                               return_value="ok") as enter:
            assert bridge.trade_enter(client) == "ok"
        enter.assert_called_once_with(client)
