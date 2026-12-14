"""Offline tests for the M1 stall counter (gap R2-25).

The stall counter counts consecutive turns in which nothing was
executed and resets only when something actually executed — or
when the suggestion fallback genuinely ran. The reset after the
fallback attempt sat outside the try/except, so a fallback that
RAISED — or that returned ok: False / a malformed result —
reset the counter even though nothing was achieved: the stall was
hidden, the escalation prompt vanished for three turns, and the
fallback was not retried for six more idle ticks.

Tested by driving run() with a scripted model and daemon, the
pattern from test_m1_driver_throughput_d.py. No game, no daemon,
no network.
"""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "m1_driver",
    Path(__file__).resolve().parent.parent / "scripts" / "m1_driver.py")
m1_driver = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(m1_driver)


def _good_snap(tick=100000, suggestion=None):
    """A snapshot the tick loop accepts: tick below end_tick, 7
    citizens alive, optional suggestion text."""
    snap = {"tick": tick, "date": "125-04-01", "text": "",
            "sections": {
                "status": "Population: 7 citizens (0 idle, "
                          "0 wounded), 25 animals, 0 hostiles",
                "stocks": "Stocks: drink 38, food 32, wood 124, "
                          "stone 0, brewable plants 1, empty "
                          "barrels 7, food stacks 7."}}
    if suggestion is not None:
        snap["suggestion"] = suggestion
    return snap


def _fresh_citizen(uid, name):
    return {"id": uid, "name": name, "profession": "Brewer",
            "job": {"type": "CustomReaction"},
            "counters": {"hunger": 100, "thirst": 50,
                         "sleepiness": 0},
            "stress": {"level": 0, "category": 6},
            "wound_count": 0, "wounds": [],
            "needs": [{"name": "Drink", "strength": 10}],
            "relations": [{"type": "deity", "name": "Rakas"}],
            "mood": -1, "mood_name": "none"}


class _StubDaemon:
    """Stands in for DaemonClient: get() answers the pause read,
    stocks_fresh() returns canned fresh stocks, daemon_control()
    answers the loop state, units_citizens() returns canned fresh
    records."""

    def __init__(self, fresh=None, *, paused=True, drink=38,
                 loop_paused=True):
        self.fresh = fresh or []
        self.paused = paused
        self.drink = drink
        self.loop_paused = loop_paused

    def get(self, path, timeout=120):
        if path == "/v1/pause":
            return {"paused": self.paused}
        raise AssertionError(f"unexpected GET {path}")

    def stocks_fresh(self):
        return {"drink_units": self.drink}

    def daemon_control(self):
        return {"loop_paused": self.loop_paused}

    def units_citizens(self):
        return self.fresh


class _ScriptDaemon(_StubDaemon):
    """_StubDaemon plus a scripted snapshot() sequence (the last
    entry repeats), pause_daemon_loop, run_task, and do_action.
    run_task can be made to raise, to model a fallback that
    errors instead of running."""

    def __init__(self, script, *, run_task_error=None,
                 run_task_result=None, query_result=None, **kw):
        super().__init__(**kw)
        self._script = list(script)
        self._calls = 0
        self.tasks_run = []
        self.task_attempts = []
        self.actions_run = []
        self.run_task_error = run_task_error
        self.run_task_result = run_task_result
        self.query_result = query_result
        self.queries_run = []

    def snapshot(self, fresh=False):
        entry = self._script[min(self._calls, len(self._script) - 1)]
        self._calls += 1
        if isinstance(entry, Exception):
            raise entry
        return entry

    def pause_daemon_loop(self):
        return {"ok": True}

    def run_task(self, name, kwargs=None):
        self.task_attempts.append(name)
        if self.run_task_error is not None:
            raise self.run_task_error
        self.tasks_run.append(name)
        if self.run_task_result is not None:
            return self.run_task_result
        return {"ok": True, "reason": f"task {name} ok"}

    def query(self, route):
        self.queries_run.append(route)
        if self.query_result is not None:
            return self.query_result
        return {"id": 7, "name": "Urist"}

    def do_action(self, name, kwargs):
        self.actions_run.append((name, kwargs))
        return {"ok": True, "reason": f"{name} ok",
                "detail": {"building_kind": "Still"}}


class _ScriptedModel:
    """A fake model: chat_full() returns the scripted replies in
    order, then repeats the last one. Records every messages list
    it was called with, so the test can read the next turn's
    prompt."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat_full(self, messages, **kwargs):
        self.calls.append(messages)
        idx = min(len(self.calls) - 1, len(self.replies) - 1)
        return {"content": self.replies[idx], "model": "x",
                "usage": {"prompt_tokens": 100, "completion_tokens": 20,
                          "cached_tokens": 40},
                "temperature": 0.2}

    def chat(self, messages):
        return self.chat_full(messages)["content"]


def _reply(reasoning, actions):
    return json.dumps({"reasoning": reasoning, "actions": actions})


_IDLE = _reply("nothing to do", [])
_BREW = {"action": "queue_job",
         "kwargs": {"job": "brew", "count": 1, "building_id": 1},
         "reason": "brew"}
_RUNNABLE = "Suggested action: run the brew task"
_UNRUNNABLE = ("Suggested action: Build a Still at (95, 108, 175). "
               "Only then run the brew task.")


class TestStallCounterReset(unittest.TestCase):
    """run() with a scripted idle model and a stub daemon."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._run_no = 0

    def _driver(self, replies, daemon, max_ticks):
        # One log file per driver: subTests drive several runs in
        # one test, and a shared log would accumulate records.
        self._run_no += 1
        drv = m1_driver.M1Driver.__new__(m1_driver.M1Driver)
        drv.args = SimpleNamespace(mock=False, days=1, window=150,
                                   max_ticks=max_ticks, model="x",
                                   guidance_off=None,
                                   out=str(Path(self._tmp.name)
                                           / f"log{self._run_no}.jsonl"))
        drv.out = Path(drv.args.out)
        drv.daemon = daemon
        drv.model = _ScriptedModel(replies)
        drv._catalog = lambda: "{}"
        drv.regrounding_text = None
        drv.tick_no = 0
        drv.stall_ticks = 0
        drv.consecutive_model_failures = 0
        drv.consecutive_snapshot_failures = 0
        drv.query_results = []
        drv.last_action_results = []
        drv.actions_taken = 0
        drv.idle_ticks = 0
        drv.diary_decisions = []
        drv.snap0 = None
        drv.citizens_start_fresh = None
        drv._advance_clock = lambda target, current: target
        return drv

    def _run(self, drv):
        # run() clears snapshot baselines via the real Store and
        # sleeps 5 s per snapshot failure — both stubbed out.
        store = mock.Mock()
        store.return_value.clear_snapshots.return_value = 0
        with mock.patch("dfagent_harness.store.Store", store), \
                mock.patch("dfagent_harness.store."
                           "default_world_db_path",
                           return_value="/tmp/nope.db"), \
                mock.patch.object(m1_driver.time, "sleep"):
            return drv.run()

    def _log_records(self, drv):
        out = Path(drv.args.out)
        if not out.exists():
            return []
        return [json.loads(line)
                for line in out.read_text().splitlines() if line]

    def _idle_run(self, suggestion, max_ticks=8, **daemon_kw):
        daemon = _ScriptDaemon(
            [_good_snap(suggestion=suggestion)],
            fresh=[_fresh_citizen(i, f"D{i}") for i in range(7)],
            **daemon_kw)
        drv = self._driver([_IDLE] * max_ticks, daemon, max_ticks)
        self.assertEqual(self._run(drv), 0)
        return drv, daemon, self._log_records(drv)

    def test_errored_fallback_does_not_reset(self):
        # R2-25: the model idles for 8 turns; the suggestion is
        # runnable ("run the brew task") but every fallback
        # attempt raises. The fallback never genuinely ran, so
        # the counter must keep counting past the threshold —
        # the fallback retried every idle turn from 6 on, and
        # the escalation prompt stayed on.
        drv, daemon, recs = self._idle_run(
            _RUNNABLE, run_task_error=RuntimeError("task boom"))
        idle = [r for r in recs if r.get("kind") == "idle_tick"]
        self.assertEqual([r["stall_ticks"] for r in idle],
                         [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(drv.stall_ticks, 8)
        self.assertEqual(daemon.task_attempts, ["brew"] * 3)
        errors = [r for r in recs
                  if r.get("kind") == "action_error"
                  and r.get("name") == "task:brew"]
        self.assertEqual(len(errors), 3)
        # The 8th turn's prompt still carries the escalation:
        # the stall was never hidden.
        last_user = drv.model.calls[-1][1]["content"]
        self.assertIn("--- ESCALATION ---", last_user)
        self.assertIn("7 turns in a row", last_user)

    def test_successful_fallback_still_resets(self):
        # A fallback that genuinely ran (daemon call completed)
        # still resets the counter: 6 idle turns, fallback runs
        # at 6, then 2 more idle turns count from 0.
        drv, daemon, recs = self._idle_run(_RUNNABLE)
        idle = [r for r in recs if r.get("kind") == "idle_tick"]
        self.assertEqual([r["stall_ticks"] for r in idle],
                         [1, 2, 3, 4, 5, 6, 1, 2])
        self.assertEqual(drv.stall_ticks, 2)
        self.assertEqual(daemon.tasks_run, ["brew"])
        fallback = [r for r in recs if r.get("kind") == "fallback"]
        self.assertEqual(len(fallback), 1)
        self.assertEqual(fallback[0]["task_kind"], "task")
        self.assertEqual(fallback[0]["name"], "brew")

    def test_unparseable_suggestion_never_resets(self):
        # A suggestion naming no runnable task/query (build a
        # still) is not a fallback that ran: the counter keeps
        # counting and the escalation stays on.
        drv, daemon, recs = self._idle_run(_UNRUNNABLE)
        idle = [r for r in recs if r.get("kind") == "idle_tick"]
        self.assertEqual([r["stall_ticks"] for r in idle],
                         [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(drv.stall_ticks, 8)
        self.assertEqual(daemon.task_attempts, [])
        last_user = drv.model.calls[-1][1]["content"]
        self.assertIn("--- ESCALATION ---", last_user)

    def test_failed_fallback_does_not_reset(self):
        # R2-25 remainder: the fallback task completes but its
        # verification fails (ok: False). Nothing was achieved, so
        # the counter must keep counting and the fallback must be
        # retried on the next idle turn — resetting here hid the
        # stall exactly as an errored fallback did.
        drv, daemon, recs = self._idle_run(
            _RUNNABLE,
            run_task_result={"ok": False,
                             "reason": "no brewable plants"})
        idle = [r for r in recs if r.get("kind") == "idle_tick"]
        self.assertEqual([r["stall_ticks"] for r in idle],
                         [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(drv.stall_ticks, 8)
        self.assertEqual(daemon.task_attempts, ["brew"] * 3)
        self.assertEqual(drv.actions_taken, 0)
        last_user = drv.model.calls[-1][1]["content"]
        self.assertIn("--- ESCALATION ---", last_user)
        self.assertIn("7 turns in a row", last_user)

    def test_malformed_fallback_result_does_not_reset(self):
        # A malformed daemon result is not evidence of progress:
        # missing ok, a non-boolean ok, and a non-dict result all
        # keep the counter counting (and must not crash the tick).
        for result in ({"reason": "no ok field"},
                       {"ok": 1, "reason": "truthy is not True"},
                       {"ok": "true"},
                       ["ok"],
                       "ok"):
            with self.subTest(result=result):
                drv, daemon, recs = self._idle_run(
                    _RUNNABLE, run_task_result=result)
                idle = [r for r in recs
                        if r.get("kind") == "idle_tick"]
                self.assertEqual(
                    [r["stall_ticks"] for r in idle],
                    [1, 2, 3, 4, 5, 6, 7, 8])
                self.assertEqual(drv.actions_taken, 0)
                self.assertEqual(daemon.task_attempts,
                                 ["brew"] * 3)

    def test_query_fallback_success_still_resets(self):
        # A query fallback's result is the queried record and
        # carries no ok field: a completed dict result is success.
        drv, daemon, recs = self._idle_run(
            "Suggested action: query unit 7")
        idle = [r for r in recs if r.get("kind") == "idle_tick"]
        self.assertEqual([r["stall_ticks"] for r in idle],
                         [1, 2, 3, 4, 5, 6, 1, 2])
        self.assertEqual(daemon.queries_run, ["/v1/unit/7"])
        self.assertEqual(drv.actions_taken, 1)

    def test_query_fallback_malformed_does_not_reset(self):
        drv, daemon, recs = self._idle_run(
            "Suggested action: query unit 7",
            query_result="not a record")
        idle = [r for r in recs if r.get("kind") == "idle_tick"]
        self.assertEqual([r["stall_ticks"] for r in idle],
                         [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(drv.actions_taken, 0)
        self.assertEqual(len(daemon.queries_run), 3)

    def test_fallback_succeeded_table(self):
        cases = [
            ("task", {"ok": True}, True),
            ("task", {"ok": False}, False),
            ("task", {"ok": 1}, False),
            ("task", {"ok": "true"}, False),
            ("task", {}, False),
            ("task", None, False),
            ("task", [], False),
            ("query", {"id": 7}, True),
            ("query", {}, True),
            ("query", None, False),
            ("query", "x", False),
            ("bogus", {"ok": True}, False),
        ]
        for kind, res, expected in cases:
            with self.subTest(kind=kind, res=res):
                self.assertIs(
                    m1_driver.fallback_succeeded(kind, res),
                    expected)

    def test_returned_actions_still_reset(self):
        # The model returning real actions resets the counter:
        # actions were dispatched, so the turn was not a stall.
        # (Pins the else-branch reset as correct — the R2-25
        # defect was the fallback reset, not this one.)
        daemon = _ScriptDaemon(
            [_good_snap(suggestion=_RUNNABLE)],
            fresh=[_fresh_citizen(i, f"D{i}") for i in range(7)])
        drv = self._driver([_reply("brew", [_BREW])] * 2,
                           daemon, max_ticks=2)
        self.assertEqual(self._run(drv), 0)
        self.assertEqual(drv.stall_ticks, 0)
        self.assertEqual(len(daemon.actions_run), 2)


if __name__ == "__main__":
    unittest.main()
