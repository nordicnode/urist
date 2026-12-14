"""Offline tests for throughput step D (action-throughput design
§3 Option D): the M1 driver cap 2 -> 6, drop logging, matching
outcome feedback, and bulk-form steering.

Tested by loading scripts/m1_driver.py directly, the same
pattern as test_m1_driver_helpers.py. No game, no daemon, no
network. The live proof — actions/minute, tokens/action, failure
rate at cap 6 vs cap 2, and whether the model still proposes
coherent batches at 6 — is owed on a live M1 run (blocked while
diary writing is off); see docs/integrations/INTEGRATION-
throughput-D.md.
"""

import importlib.util
import json
import re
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


def _cap_from_prompt(prompt: str) -> int:
    """The number in the prompt's "At most N actions per turn"
    line — the test pins it to MAX_ACTIONS_PER_TICK."""
    m = re.search(r"At most (\d+) actions per turn", prompt)
    assert m is not None, "prompt has no cap line"
    return int(m.group(1))


class TestCapAndPromptAgree(unittest.TestCase):
    def test_constant_is_six(self):
        self.assertEqual(m1_driver.MAX_ACTIONS_PER_TICK, 6)

    def test_prompt_cap_line_matches_constant(self):
        # The prompt and the constant must agree — today they do;
        # a drift means the model is told one cap and enforced
        # another. Checked on both prompt variants: the knowledge
        # variant is built from SYSTEM_PROMPT by replacing only
        # the opening paragraph, so the cap line must survive it.
        for group in (None, "a", "b", "c", "d"):
            prompt = m1_driver.system_prompt_for(group)
            self.assertEqual(
                _cap_from_prompt(prompt),
                m1_driver.MAX_ACTIONS_PER_TICK,
                f"group {group!r}: prompt cap disagrees with "
                "MAX_ACTIONS_PER_TICK")

    def test_query_limit_line_matches_constant(self):
        # The "query does not count toward the N-action limit"
        # line names the same cap, on both prompt variants.
        for group in (None, "c"):
            prompt = m1_driver.system_prompt_for(group)
            m = re.search(r"does not count toward the (\d+)-action "
                          r"limit", prompt)
            self.assertIsNotNone(m, f"group {group!r}: no query "
                                     "limit line")
            self.assertEqual(int(m.group(1)),
                             m1_driver.MAX_ACTIONS_PER_TICK)

    def test_bulk_steering_line_present(self):
        # The model is steered to the bulk forms that already
        # exist in the action layer — one queue_job with count=N,
        # one large designate_dig box — instead of N small calls.
        # Present on both prompt variants (the knowledge variant
        # must not lose it in the paragraph replacement).
        for group in (None, "c"):
            prompt = m1_driver.system_prompt_for(group)
            self.assertIn("count=N", prompt)
            self.assertIn("queue_job", prompt)
            self.assertIn("designate_dig", prompt)
            self.assertIn("one large", prompt)


class TestDroppedActionsNote(unittest.TestCase):
    def test_singular(self):
        note = m1_driver.dropped_actions_note(1)
        self.assertIn("1 action was not executed", note)
        self.assertIn("(limit 6 per turn)", note)
        self.assertIn("re-propose the most important one", note)

    def test_plural_names_count_and_cap(self):
        note = m1_driver.dropped_actions_note(4)
        self.assertIn("4 actions were not executed", note)
        self.assertIn("(limit 6 per turn)", note)
        self.assertIn("re-propose the most important ones", note)

    def test_note_cap_tracks_constant(self):
        # The note formats the cap from MAX_ACTIONS_PER_TICK, so
        # it can never disagree with the enforced limit.
        note = m1_driver.dropped_actions_note(2)
        self.assertIn(f"(limit {m1_driver.MAX_ACTIONS_PER_TICK} "
                      "per turn)", note)


_SECTIONS = {
    "header": "HEADER", "attention": "ATTENTION",
    "suggestion": "SUGGESTION", "goals": "GOALS",
    "status": "STATUS", "stocks": "STOCKS",
    "placement": "PLACEMENT", "events": "EVENTS"}


def _snap():
    return {"text": "FULL TEXT", "tick": 100000,
            "sections": dict(_SECTIONS),
            "suggestion": "brew at the Still"}


def _prompt_driver(tmp, **over):
    """A real M1Driver (so __init__ runs) with the daemon mocked
    out — the pattern from test_m1_driver_emission.py."""
    args = SimpleNamespace(mock=True, model="x",
                           out=str(Path(tmp) / "m1.jsonl"),
                           days=1.0, window=150, max_ticks=0,
                           noop=False, guidance_off=None)
    args.__dict__.update(over)
    with mock.patch.object(m1_driver, "DaemonClient") as cls:
        daemon = mock.Mock()
        daemon.catalog.return_value = {"actions": []}
        cls.return_value = daemon
        driver = m1_driver.M1Driver(args)
    driver.daemon = daemon
    driver.catalog_text = '{"actions": []}'
    return driver


def _outcomes_section(user_content: str) -> str:
    """The LAST TURN'S ACTION OUTCOMES block of a prompt, or ""
    when the prompt has none."""
    m = re.search(r"--- LAST TURN'S ACTION OUTCOMES ---\n(.*?)(?:\n\n|\Z)",
                  user_content, re.DOTALL)
    return m.group(1) if m else ""


class TestPromptOutcomes(unittest.TestCase):
    def test_six_outcomes_all_present(self):
        # The outcome feedback matches the cap: all 6 results
        # reach the model, not just the last 4 (the old slice).
        with tempfile.TemporaryDirectory() as tmp:
            driver = _prompt_driver(tmp)
            driver.tick_no = 1
            driver.last_action_results = [
                f"action{i} -> OK: done" for i in range(6)]
            user = driver._prompt(_snap())[1]["content"]
            section = _outcomes_section(user)
            for i in range(6):
                self.assertIn(f"action{i} -> OK: done", section)

    def test_seven_outcomes_keep_last_six(self):
        # Seven results (six actions plus a fallback, or a stale
        # line) still feed back exactly the last six — the slice
        # width is the cap, not the list length.
        with tempfile.TemporaryDirectory() as tmp:
            driver = _prompt_driver(tmp)
            driver.tick_no = 1
            driver.last_action_results = [
                f"action{i} -> OK: done" for i in range(7)]
            user = driver._prompt(_snap())[1]["content"]
            section = _outcomes_section(user)
            self.assertNotIn("action0 -> OK: done", section)
            for i in range(1, 7):
                self.assertIn(f"action{i} -> OK: done", section)

    def test_dropped_note_appended_after_outcomes(self):
        # The dropped-actions note rides along as an extra line
        # after the outcomes — the model hears about the drop it
        # cannot see in the outcomes.
        with tempfile.TemporaryDirectory() as tmp:
            driver = _prompt_driver(tmp)
            driver.tick_no = 1
            driver.last_action_results = [
                f"action{i} -> OK: done" for i in range(6)]
            driver.dropped_action_note = (
                m1_driver.dropped_actions_note(2))
            user = driver._prompt(_snap())[1]["content"]
            section = _outcomes_section(user)
            lines = section.split("\n")
            self.assertEqual(len(lines), 7)
            self.assertEqual(
                lines[-1],
                "2 actions were not executed (limit 6 per turn); "
                "re-propose the most important ones next turn.")
            for i in range(6):
                self.assertIn(f"action{i} -> OK: done", section)

    def test_dropped_note_cleared_after_one_prompt(self):
        # The note is a one-shot: rendered once, then cleared, so
        # a later prompt never repeats a stale drop.
        with tempfile.TemporaryDirectory() as tmp:
            driver = _prompt_driver(tmp)
            driver.tick_no = 1
            driver.dropped_action_note = (
                m1_driver.dropped_actions_note(2))
            first = driver._prompt(_snap())[1]["content"]
            self.assertIn("2 actions were not executed", first)
            self.assertEqual(driver.dropped_action_note, "")
            second = driver._prompt(_snap())[1]["content"]
            self.assertNotIn("were not executed", second)
            self.assertNotIn("LAST TURN'S ACTION OUTCOMES", second)

    def test_dropped_note_alone_still_renders(self):
        # A drop with no outcomes to report (every executed
        # action failed to append — defensive path) still renders
        # the note rather than swallowing it.
        with tempfile.TemporaryDirectory() as tmp:
            driver = _prompt_driver(tmp)
            driver.tick_no = 1
            driver.dropped_action_note = (
                m1_driver.dropped_actions_note(1))
            user = driver._prompt(_snap())[1]["content"]
            self.assertIn("1 action was not executed", user)

    def test_group_d_strips_dropped_note(self):
        # Group D strips the whole outcomes section, so the note
        # never smuggles guidance into the ablated group.
        with tempfile.TemporaryDirectory() as tmp:
            driver = _prompt_driver(tmp, guidance_off="d")
            driver.tick_no = 1
            driver.last_action_results = ["brew -> OK"]
            driver.dropped_action_note = (
                m1_driver.dropped_actions_note(2))
            user = driver._prompt(_snap())[1]["content"]
            self.assertNotIn("LAST TURN'S ACTION OUTCOMES", user)
            self.assertNotIn("were not executed", user)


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


def _queue_job(i):
    return {"action": "queue_job",
            "kwargs": {"job": "brew", "count": 1, "building_id": i},
            "reason": f"brew batch {i}"}


class TestRunLoopDropLogging(unittest.TestCase):
    """run() with a scripted model and daemon: the drop path at
    the real call site, not just the helpers. The driver is built
    with __new__ (the pattern from test_m1_decision_log.py) and
    deliberately does NOT set dropped_action_note — _prompt reads
    it via getattr, so a driver that skipped __init__ must still
    work."""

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

    def _run_one_turn(self, actions, max_ticks=2):
        daemon = _ScriptDaemon(
            [_good_snap()],
            fresh=[_fresh_citizen(i, f"D{i}") for i in range(7)])
        drv = self._driver(
            [_reply("do the work", actions),
             _reply("wait", [])],
            daemon=daemon, max_ticks=max_ticks)
        drv._advance_clock = lambda target, current: target
        self.assertEqual(self._run(drv), 0)
        return drv, daemon, self._log_records(drv)

    def test_over_cap_logs_drops_and_executes_cap(self):
        # 8 proposed, cap 6: the first 6 run, the last 2 are
        # logged as dropped (never silently vanished), and the
        # model_turn record names only what was executed.
        actions = [_queue_job(i) for i in range(8)]
        drv, daemon, recs = self._run_one_turn(actions)
        self.assertEqual(len(daemon.actions_run), 6)
        self.assertEqual([kw["building_id"]
                          for _n, kw in daemon.actions_run],
                         list(range(6)))
        dropped = [r for r in recs if r["kind"] == "action_dropped"]
        self.assertEqual(len(dropped), 2)
        self.assertEqual([d["params"]["building_id"]
                          for d in dropped], [6, 7])
        self.assertEqual([d["name"] for d in dropped],
                         ["queue_job", "queue_job"])
        turns = [r for r in recs if r["kind"] == "model_turn"]
        self.assertEqual(len(turns[0]["actions"]), 6)
        self.assertEqual(drv.actions_taken, 6)

    def test_at_cap_no_drop_logged(self):
        actions = [_queue_job(i) for i in range(6)]
        _drv, daemon, recs = self._run_one_turn(actions)
        self.assertEqual(len(daemon.actions_run), 6)
        self.assertEqual([r for r in recs
                          if r["kind"] == "action_dropped"], [])

    def test_below_cap_no_drop_logged(self):
        actions = [_queue_job(i) for i in range(2)]
        _drv, daemon, recs = self._run_one_turn(actions)
        self.assertEqual(len(daemon.actions_run), 2)
        self.assertEqual([r for r in recs
                          if r["kind"] == "action_dropped"], [])

    def test_queries_do_not_consume_cap_slots(self):
        # Queries are split out before the cap: 6 real actions
        # plus 2 queries run with no drop, and both queries run.
        actions = ([_queue_job(i) for i in range(6)]
                   + [{"action": "query",
                       "kwargs": {"route": "/v1/stocks"},
                       "reason": "check"},
                      {"action": "query",
                       "kwargs": {"route": "/v1/units"},
                       "reason": "check"}])
        _drv, daemon, recs = self._run_one_turn(actions)
        self.assertEqual(len(daemon.actions_run), 6)
        self.assertEqual([r for r in recs
                          if r["kind"] == "action_dropped"], [])

    def test_next_prompt_carries_drop_note(self):
        # The turn after a drop, the model's prompt names the
        # dropped count in the outcomes section — the feedback
        # loop the silent drop used to break.
        actions = [_queue_job(i) for i in range(8)]
        drv, _daemon, _recs = self._run_one_turn(actions)
        self.assertEqual(len(drv.model.calls), 2)
        second = drv.model.calls[1]
        user = [m["content"] for m in second
                if m["role"] == "user"][0]
        self.assertIn("LAST TURN'S ACTION OUTCOMES", user)
        self.assertIn("2 actions were not executed (limit 6 per "
                      "turn)", user)
        # And all six executed outcomes are there too.
        section = _outcomes_section(user)
        for i in range(6):
            self.assertIn("queue_job -> OK", section)


if __name__ == "__main__":
    unittest.main()
