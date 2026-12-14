"""Offline tests for decision-log window step 4 (design §4.2):
M1 recording of the model's overall reasoning per turn, and the
model_call / tick join in parse_run_log.

Proof bar, tested here offline against synthetic run logs (the
coordinator does the live M1 proof after merge — no daemon, no
game, no network in this file):

- an M1 run's log has a reasoning value on every model turn (or
  an explicit empty string where the model gave none);
- parse_run_log joins each call's tokens to its tick
  (model_calls_by_tick) and each turn's reasoning to its actions
  (model_turn_by_tick), so the window's M1 view can show the
  overall reasoning beside the actions.

The driver half drives run() with a scripted daemon and model,
the same pattern as test_m1_driver_helpers.py. The parse half
writes synthetic JSONL logs to a temp dir.
"""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.scoring import parse_run_log  # noqa: E402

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
    records. status() raises: pre-flight must never read the
    /v1/status lite cache."""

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

    def status(self):
        raise AssertionError(
            "/v1/status must not be called by pre-flight (stale cache)")

    def units_citizens(self):
        return self.fresh


class _ScriptDaemon(_StubDaemon):
    """_StubDaemon plus a scripted snapshot() sequence (the last
    entry repeats), pause_daemon_loop, run_task, and do_action."""

    def __init__(self, script, **kw):
        super().__init__(**kw)
        self._script = list(script)
        self._calls = 0
        self.tasks_run = []
        self.actions_run = []

    def snapshot(self, fresh=False):
        entry = self._script[min(self._calls, len(self._script) - 1)]
        self._calls += 1
        if isinstance(entry, Exception):
            raise entry
        return entry

    def pause_daemon_loop(self):
        return {"ok": True}

    def run_task(self, name, kwargs=None):
        self.tasks_run.append(name)
        return {"ok": True, "reason": f"task {name} ok"}

    def do_action(self, name, kwargs):
        self.actions_run.append((name, kwargs))
        return {"ok": True, "reason": f"{name} ok",
                "detail": {"building_kind": "Still"}}


class _ScriptedModel:
    """A fake model: chat_full() returns the scripted replies in
    order, then repeats the last one. Each reply carries usage so
    the model_call records have real token counts to join."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat_full(self, messages, **kwargs):
        self.calls.append(messages)
        idx = min(len(self.calls) - 1, len(self.replies) - 1)
        return {"content": self.replies[idx], "model": "x",
                "usage": {"prompt_tokens": 100 + len(self.calls),
                          "completion_tokens": 20,
                          "cached_tokens": 40},
                "temperature": 0.2}

    def chat(self, messages):
        return self.chat_full(messages)["content"]


def _reply(reasoning, actions):
    obj = {"actions": actions}
    if reasoning is not None:
        obj["reasoning"] = reasoning
    return json.dumps(obj)


class TestDriverModelTurn(unittest.TestCase):
    """run() logs one model_turn record per model turn, with the
    turn's reasoning and the actions it attempted, and every
    model_call record carries the turn's tick_no."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _driver(self, replies, daemon=None, max_ticks=2):
        drv = m1_driver.M1Driver.__new__(m1_driver.M1Driver)
        drv.args = SimpleNamespace(mock=False, days=1, window=150,
                                   max_ticks=max_ticks, model="x",
                                   guidance_off=None,
                                   out=str(Path(self._tmp.name)
                                           / "log.jsonl"))
        drv.out = Path(drv.args.out)
        drv.daemon = daemon if daemon is not None else _ScriptDaemon(
            [_good_snap()],
            fresh=[_fresh_citizen(i, f"D{i}") for i in range(7)])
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

    def _run_two_turns(self, replies):
        daemon = _ScriptDaemon(
            [_good_snap()],
            fresh=[_fresh_citizen(i, f"D{i}") for i in range(7)])
        drv = self._driver(replies, daemon=daemon, max_ticks=2)
        drv._advance_clock = lambda target, current: target
        self.assertEqual(self._run(drv), 0)
        return drv, daemon, self._log_records(drv)

    def test_action_and_idle_turns_both_log_reasoning(self):
        # Turn 1 acts (a task and a raw action), turn 2 idles:
        # both turns get a model_turn record with the model's own
        # reasoning, and the action turn names what it attempted.
        drv, daemon, recs = self._run_two_turns([
            _reply("Brew now: drink is low and dwarves thirsty.",
                   [{"action": "task:brew", "kwargs": {}},
                    {"action": "build_workshop",
                     "kwargs": {"kind": "Still",
                                "pos": [94, 107, 175]},
                     "reason": "need a still"}]),
            _reply("Nothing urgent; wait for the brew.",
                   [])])
        self.assertEqual(daemon.tasks_run, ["brew"])
        self.assertEqual(daemon.actions_run,
                         [("build_workshop",
                           {"kind": "Still", "pos": [94, 107, 175]})])
        turns = [r for r in recs if r["kind"] == "model_turn"]
        self.assertEqual([t["tick_no"] for t in turns], [1, 2])
        self.assertEqual(
            turns[0]["reasoning"],
            "Brew now: drink is low and dwarves thirsty.")
        self.assertEqual(turns[0]["actions"],
                         ["task:brew", "build_workshop"])
        self.assertEqual(turns[1]["reasoning"],
                         "Nothing urgent; wait for the brew.")
        self.assertEqual(turns[1]["actions"], [])
        # The idle tick's own record still carries the reasoning
        # too (pre-existing behaviour, unchanged).
        idle = [r for r in recs if r["kind"] == "idle_tick"]
        self.assertEqual(len(idle), 1)
        self.assertEqual(idle[0]["reasoning"],
                         "Nothing urgent; wait for the brew.")

    def test_model_call_records_carry_the_turn_tick_no(self):
        # _log stamps every record with the turn counter; the
        # model_call records join to their turn on that key.
        _drv, _daemon, recs = self._run_two_turns([
            _reply("Brew.", [{"action": "task:brew",
                              "kwargs": {}}]),
            _reply("Wait.", [])])
        calls = [r for r in recs if r["kind"] == "model_call"]
        self.assertEqual(len(calls), 2)
        self.assertEqual([c["tick_no"] for c in calls], [1, 2])
        self.assertEqual(calls[0]["prompt_tokens"], 101)
        self.assertEqual(calls[1]["prompt_tokens"], 102)
        self.assertEqual(calls[0]["completion_tokens"], 20)

    def test_empty_reasoning_is_an_explicit_empty_string(self):
        # A model that gives no reasoning must not get one
        # invented for it: the turn logs "".
        _drv, _daemon, recs = self._run_two_turns([
            _reply(None, [{"action": "task:brew", "kwargs": {}}]),
            _reply("Wait.", [])])
        turns = [r for r in recs if r["kind"] == "model_turn"]
        self.assertEqual(turns[0]["reasoning"], "")

    def test_reasoning_truncated_to_200_chars(self):
        # Same 200-char cap as the idle_tick record: the log
        # carries one or two sentences, not the whole reply.
        long_reasoning = "x" * 500
        _drv, _daemon, recs = self._run_two_turns([
            _reply(long_reasoning,
                   [{"action": "task:brew", "kwargs": {}}]),
            _reply("Wait.", [])])
        turns = [r for r in recs if r["kind"] == "model_turn"]
        self.assertEqual(turns[0]["reasoning"], "x" * 200)

    def test_parse_retry_calls_share_the_turn_tick_no(self):
        # A malformed first reply retries in the same tick: two
        # model_call records on one tick_no, one model_turn.
        _drv, _daemon, recs = self._run_two_turns([
            "not json at all",
            _reply("Brew after retry.",
                   [{"action": "task:brew", "kwargs": {}}]),
            _reply("Wait.", [])])
        calls = [r for r in recs if r["kind"] == "model_call"]
        self.assertEqual([c["tick_no"] for c in calls], [1, 1, 2])
        turns = [r for r in recs if r["kind"] == "model_turn"]
        self.assertEqual([t["tick_no"] for t in turns], [1, 2])
        self.assertEqual(turns[0]["reasoning"], "Brew after retry.")

    def test_parse_run_log_joins_the_produced_log(self):
        # End to end on the driver's own output: the window's join
        # reads the turn's reasoning beside its actions, and each
        # call's tokens beside its tick.
        drv, _daemon, _recs = self._run_two_turns([
            _reply("Brew now.",
                   [{"action": "task:brew", "kwargs": {}}]),
            _reply("Wait.", [])])
        run = parse_run_log(drv.args.out)
        self.assertEqual(run["model_turn_by_tick"][1]["reasoning"],
                         "Brew now.")
        self.assertEqual(run["model_turn_by_tick"][1]["actions"],
                         ["task:brew"])
        self.assertEqual(run["model_turn_by_tick"][2]["reasoning"],
                         "Wait.")
        self.assertEqual(
            run["model_calls_by_tick"][1][0]["prompt_tokens"], 101)
        self.assertEqual(
            run["model_calls_by_tick"][2][0]["prompt_tokens"], 102)
        # The window's per-action view: each action's tick joins
        # to the turn that decided it.
        for a in run["actions"]:
            turn = run["model_turn_by_tick"][a["tick_no"]]
            self.assertEqual(turn["reasoning"], "Brew now.")
        self.assertEqual(run["model_turn_by_tick"][2]["actions"], [])


def _write_log(tmp: Path, recs) -> Path:
    p = tmp / "run.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    return p


class TestParseRunLogDecisionJoin(unittest.TestCase):
    """parse_run_log joins model calls and model turns to their
    tick, and reads old logs (no model_turn records) as
    "not recorded", never invented."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def _new_format_log(self):
        return _write_log(self.tmp, [
            {"kind": "run_start", "model": "x", "days": 1.0,
             "window": 150},
            {"kind": "snapshot", "tick_no": 1, "text": "Stocks: "
             "drink 23, food 30", "suggestion": "brew"},
            {"kind": "model_call", "tick_no": 1, "model": "x",
             "prompt_tokens": 9263, "completion_tokens": 147,
             "cached_tokens": 0, "latency_s": 4.0},
            {"kind": "model_turn", "tick_no": 1,
             "reasoning": "Brew: drink is low.",
             "actions": ["build_workshop"]},
            {"kind": "action", "tick_no": 1, "name": "build_workshop",
             "ok": True, "model_reason": "Need a still.",
             "params": {"kind": "Still", "pos": [94, 107, 175]},
             "phrase": "build a Still at (94, 107, 175)"},
            {"kind": "snapshot", "tick_no": 2, "text": "Stocks: "
             "drink 28, food 30", "suggestion": ""},
            {"kind": "model_call", "tick_no": 2, "model": "x",
             "prompt_tokens": 8159, "completion_tokens": 107,
             "cached_tokens": 10, "latency_s": 3.1},
            {"kind": "model_turn", "tick_no": 2,
             "reasoning": "Wait for the brew.", "actions": []},
            {"kind": "idle_tick", "tick_no": 2,
             "reasoning": "Wait for the brew."},
            {"kind": "run_end", "reason": "max_ticks reached",
             "tick": 2, "actions_taken": 1, "idle_ticks": 1},
        ])

    def test_joins_calls_and_turns_to_ticks(self):
        run = parse_run_log(self._new_format_log())
        self.assertEqual(len(run["model_calls"]), 2)
        self.assertEqual(len(run["model_turns"]), 2)
        calls = run["model_calls_by_tick"]
        self.assertEqual(set(calls), {1, 2})
        self.assertEqual(calls[1][0]["prompt_tokens"], 9263)
        self.assertEqual(calls[1][0]["completion_tokens"], 147)
        self.assertEqual(calls[1][0]["latency_s"], 4.0)
        self.assertEqual(calls[2][0]["prompt_tokens"], 8159)
        turns = run["model_turn_by_tick"]
        self.assertEqual(turns[1], {"tick_no": 1,
                                    "reasoning": "Brew: drink is low.",
                                    "actions": ["build_workshop"]})
        self.assertEqual(turns[2], {"tick_no": 2,
                                    "reasoning": "Wait for the brew.",
                                    "actions": []})
        # The action records themselves are untouched by the join.
        self.assertEqual(len(run["actions"]), 1)
        self.assertEqual(run["actions"][0]["name"], "build_workshop")
        self.assertEqual(run["actions"][0]["model_reason"],
                         "Need a still.")

    def test_old_log_has_calls_but_no_turns(self):
        # A real pre-step-4 log: model_call records carry tick_no
        # (stamped by _log since the emission spec landed), but
        # there are no model_turn records — the overall reasoning
        # is "not recorded" for those turns, never invented.
        # Preserved as a fixture (moved from logs/ by the logs
        # cleanup — the eval logs are untracked, the test still
        # needs a real old log).
        real = (Path(__file__).resolve().parent / "fixtures"
                / "m1-qwen-day1-20261128-172301.jsonl")
        run = parse_run_log(real)
        self.assertGreater(len(run["model_calls"]), 0)
        self.assertEqual(run["model_turns"], [])
        self.assertEqual(run["model_turn_by_tick"], {})
        for tick_no, calls in run["model_calls_by_tick"].items():
            self.assertIsInstance(tick_no, int)
            for c in calls:
                self.assertEqual(c["tick_no"], tick_no)
                self.assertIn("prompt_tokens", c)

    def test_old_log_calls_without_tick_no_are_unjoined(self):
        # A log whose model_call records predate _log stamping (or
        # a hand-written one): the calls are still listed, but no
        # tick join is invented for them.
        p = _write_log(self.tmp, [
            {"kind": "model_call", "model": "x",
             "prompt_tokens": 10, "completion_tokens": 5},
            {"kind": "model_call", "model": "x",
             "prompt_tokens": 11, "completion_tokens": 6},
        ])
        run = parse_run_log(p)
        self.assertEqual(len(run["model_calls"]), 2)
        self.assertEqual(run["model_calls_by_tick"], {})
        self.assertEqual(run["model_turn_by_tick"], {})

    def test_malformed_tick_no_is_unjoined_not_coerced(self):
        # Malformed-input table: tick_no must be a real int. A
        # string, float, boolean, null, object, or list is not a
        # tick — the record stays in the flat list, out of the
        # join. (JSON true parses to Python True, an int subclass:
        # it must not become tick 1.)
        bad_ticks = ["1", 1.5, True, None, {"tick": 1}, [1]]
        recs = [{"kind": "model_call", "tick_no": t,
                 "prompt_tokens": 1} for t in bad_ticks]
        recs += [{"kind": "model_turn", "tick_no": t,
                  "reasoning": "r", "actions": []} for t in bad_ticks]
        run = parse_run_log(_write_log(self.tmp, recs))
        self.assertEqual(len(run["model_calls"]), len(bad_ticks))
        self.assertEqual(len(run["model_turns"]), len(bad_ticks))
        self.assertEqual(run["model_calls_by_tick"], {})
        self.assertEqual(run["model_turn_by_tick"], {})

    def test_malformed_turn_fields_are_normalised(self):
        # Malformed-input table: a turn's reasoning / actions with
        # the wrong JSON types normalise to "" / [], never crash
        # the parse and never invent a reason.
        cases = [
            ({"reasoning": 42, "actions": ["brew"]}, "42", ["brew"]),
            ({"reasoning": None, "actions": ["brew"]}, "", ["brew"]),
            ({"reasoning": ["x"], "actions": ["brew"]}, "['x']",
             ["brew"]),
            ({"actions": "brew"}, "", []),
            ({"reasoning": "ok", "actions": [1, "brew", None]},
             "ok", ["brew"]),
            ({}, "", []),
        ]
        for i, (fields, want_reasoning, want_actions) in \
                enumerate(cases):
            with self.subTest(case=i, fields=fields):
                rec = {"kind": "model_turn", "tick_no": i + 1}
                rec.update(fields)
                run = parse_run_log(_write_log(self.tmp, [rec]))
                turn = run["model_turn_by_tick"][i + 1]
                self.assertEqual(turn["reasoning"], want_reasoning)
                self.assertEqual(turn["actions"], want_actions)

    def test_malformed_lines_are_skipped(self):
        # Malformed-input table: a log file is untrusted input —
        # garbage lines, non-object JSON, and blank lines are
        # skipped; the good records still parse.
        p = self.tmp / "bad.jsonl"
        p.write_text(
            "not json at all\n"
            "[1, 2, 3]\n"
            "42\n"
            "\n"
            '{"kind": "model_turn", "tick_no": 1, '
            '"reasoning": "ok", "actions": []}\n'
            '{"kind": "model_call", "tick_no": 1, '
            '"prompt_tokens": 5}\n')
        run = parse_run_log(p)
        self.assertEqual(len(run["model_turns"]), 1)
        self.assertEqual(len(run["model_calls"]), 1)
        self.assertEqual(run["model_turn_by_tick"][1]["reasoning"],
                         "ok")

    def test_duplicate_turn_for_one_tick_keeps_last(self):
        # A corrupt log with two turns on one tick: the join holds
        # one reasoning per turn (the last), and both raw records
        # stay in model_turns for audit.
        p = _write_log(self.tmp, [
            {"kind": "model_turn", "tick_no": 1,
             "reasoning": "first", "actions": []},
            {"kind": "model_turn", "tick_no": 1,
             "reasoning": "second", "actions": ["brew"]},
        ])
        run = parse_run_log(p)
        self.assertEqual(len(run["model_turns"]), 2)
        self.assertEqual(run["model_turn_by_tick"][1]["reasoning"],
                         "second")
        self.assertEqual(run["model_turn_by_tick"][1]["actions"],
                         ["brew"])

    def test_empty_reasoning_survives_the_join(self):
        # The explicit empty string (model gave no reason) must
        # reach the window as "", not None and not a generated
        # fallback.
        p = _write_log(self.tmp, [
            {"kind": "model_turn", "tick_no": 3, "reasoning": "",
             "actions": ["task:brew"]},
        ])
        run = parse_run_log(p)
        self.assertEqual(run["model_turn_by_tick"][3]["reasoning"],
                         "")


if __name__ == "__main__":
    unittest.main()
