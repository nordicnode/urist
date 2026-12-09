"""Offline tests for the live trade rehearsal (trade_rehearsal.py).

Every test drives a fake game: one that answers every step, ones that
refuse each gate, and ones that die mid-run (once, and twice). The real
actions are replaced by a programmable fake, so the step logic — what
counts as a pass, which read-back proves it, what happens after a
crash — is proven here, and the live script only supplies the
processes. No game, no display, no RPC.
"""

import json
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import trade_rehearsal as tr  # noqa: E402


class Res:
    """A fake ActionResult."""

    def __init__(self, ok=True, reason="", detail=None):
        self.ok = ok
        self.reason = reason
        self.detail = detail or {}


class FakeState:
    """The game facts the steps read, changed by the actions."""

    def __init__(self, arrives=True):
        self.flags = {}
        self.traders = []
        self.arrives = arrives
        self.screen_open = False
        self.broker_selected = []
        self.trader_selected = []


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
            return Res(detail={"job_ids": [11, 12]})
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
            return Res(detail={"trade_reply": "TradeAccepted",
                               "sold_ids_still_at_depot": []})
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

    def start(self):
        self.started += 1
        if self.start_error is not None:
            raise self.start_error

    def load_save(self):
        self.loads += 1

    def restart(self):
        self.restarts += 1
        self.stopped += 1
        self.state.screen_open = False
        self.state.broker_selected = []
        self.state.trader_selected = []
        self.started += 1

    def stop(self):
        self.stopped += 1


def _config(wait=3.0, poll=1.0):
    return {"sell_items": [{"item_id": 4717}],
            "buy_items": [{"item_id": 9001, "count": 2}],
            "trader_wait_s": wait, "trader_poll_s": poll}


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
        summary = [r for r in rows if r["kind"] == "summary"][-1]
        self.assertEqual(summary["status"], "pass")
        self.assertEqual(summary["steps_run"], 10)
        self.assertEqual(game.started, 1)
        self.assertEqual(game.stopped, 1)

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
        self.assertIn("broker selection does not read back",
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
            return Res(detail={"trade_reply": "TradeAccepted",
                               "sold_ids_still_at_depot": [4717]})
        game.actions.overrides["trade_confirm"] = confirm
        result, rows = _run(game)
        self.assertFalse(result.ok)
        self.assertEqual(result.failed_step, "accepted_offer")
        self.assertIn("still at the depot",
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
        self.assertEqual(game.loads, 1)
        crash = [r for r in rows if r["kind"] == "crash_restart"]
        self.assertEqual(len(crash), 1)
        self.assertEqual(crash[0]["resume_at"], "enter")
        self.assertIn("8-minute", crash[0]["detail"])
        self.assertTrue(any(r["kind"] == "step" and r["status"] == "fail"
                            and "interrupted" in r["detail"]
                            for r in rows))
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
        summary = [r for r in _rows(out) if r["kind"] == "summary"][-1]
        self.assertEqual(summary["status"], "fail")
        self.assertIn("restart", summary["detail"])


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


if __name__ == "__main__":
    unittest.main()
