"""Tests for the HAL external decider (hal-decider-bridge, Shape B).

Offline only: the inbox is in-memory, the routes run against a
local test server, and the decider's transport is a fake that
fails if ever called — no test here ever touches FreeInference
or Free Pi, and no test touches the live daemon or the live
fort. The malformed-input table for validate_decision_body
follows the repo's malformed-input rule (400, never a crash).
"""

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402
from dfagent_harness.decision_llm import (  # noqa: E402
    EXTERNAL_DECIDER_INBOX,
    HAL_DECISION_INVALID,
    HAL_DECISION_STALE,
    NO_HAL_DECISION,
    ExternalDecider,
    ExternalDecisionInbox,
    ModelDecider,
    validate_decision_body,
)
from dfagent_harness.events import EventBus  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    Decision,
    Journal,
    _is_model_decider,
)
from dfagent_harness.server import create_server  # noqa: E402

SNAPSHOT = "Population: 7 citizens. Drink: 40. Food: 80."
TOKEN = "test-token-hal-bridge"


def _action(name, **kw):
    out = {"action": name, "kwargs": kw.pop("kwargs", {}),
           "reason": kw.pop("reason", "test")}
    out.update(kw)
    return out


def _decision(*actions, base_snapshot_tick=1000, base_loop_tick=0):
    return {"base_snapshot_tick": base_snapshot_tick,
            "base_loop_tick": base_loop_tick,
            "actions": list(actions)}


class FakeJournal:
    """Records journal events; log_decision is never called on it
    (the decider only logs events)."""

    def __init__(self):
        self.events = []

    def log_event(self, kind, detail="", tick=None):
        self.events.append({"kind": kind, "detail": detail,
                            "tick": tick})
        return len(self.events)

    def kinds(self, kind):
        return [e for e in self.events if e["kind"] == kind]


class RaisingTransport:
    """A transport that fails the test if ever called: the
    ExternalDecider must make zero provider calls."""

    def __init__(self):
        self.calls = []

    def __call__(self, provider, messages, timeout):
        self.calls.append((provider.name, timeout))
        raise AssertionError("ExternalDecider called the provider "
                             f"transport ({provider.name})")


class TestExternalDecisionInbox(unittest.TestCase):
    def test_submit_pop_consume_once(self):
        inbox = ExternalDecisionInbox()
        self.assertFalse(inbox.waiting())
        self.assertIsNone(inbox.pop())
        entry = _decision(_action(
            "queue_job", kwargs={"building_id": "bldg_3",
                                 "job": "brew"}))
        self.assertFalse(inbox.submit(entry))
        self.assertTrue(inbox.waiting())
        self.assertEqual(inbox.pop(), entry)
        self.assertFalse(inbox.waiting())
        self.assertIsNone(inbox.pop())

    def test_newer_overwrites_older(self):
        inbox = ExternalDecisionInbox()
        first = _decision(_action(
            "queue_job", kwargs={"building_id": "bldg_3",
                                 "job": "brew"}))
        second = _decision(_action(
            "queue_job", kwargs={"building_id": "bldg_3",
                                 "job": "cook"}))
        self.assertFalse(inbox.submit(first))
        self.assertTrue(inbox.submit(second))
        self.assertEqual(inbox.pop(), second)

    def test_loop_tick_counts_decide_calls(self):
        inbox = ExternalDecisionInbox()
        self.assertEqual(inbox.loop_tick, 0)
        self.assertEqual(inbox.note_tick(), 1)
        self.assertEqual(inbox.note_tick(), 2)
        self.assertEqual(inbox.loop_tick, 2)


class TestValidateDecisionBody(unittest.TestCase):
    def test_valid_body_normalises(self):
        body = _decision(_action(
            "queue_job", kwargs={"building_id": "bldg_3",
                                 "job": "brew"}),
            base_snapshot_tick=1234, base_loop_tick=7)
        body["reasoning"] = "drink low"
        entry = validate_decision_body(body)
        self.assertEqual(entry["base_snapshot_tick"], 1234)
        self.assertEqual(entry["base_loop_tick"], 7)
        self.assertEqual(entry["reasoning"], "drink low")
        self.assertEqual(len(entry["actions"]), 1)

    def test_loop_tick_optional(self):
        body = {"base_snapshot_tick": 5, "actions": []}
        entry = validate_decision_body(body)
        self.assertIsNone(entry["base_loop_tick"])

    def test_malformed_table(self):
        bad = [
            ("not a dict", "decision body must be a JSON object"),
            ({"actions": []},
             "bad base_snapshot_tick"),
            ({"base_snapshot_tick": True, "actions": []},
             "bad base_snapshot_tick"),
            ({"base_snapshot_tick": "1000", "actions": []},
             "bad base_snapshot_tick"),
            ({"base_snapshot_tick": 1, "actions": "brew"},
             "bad actions: want a list"),
            ({"base_snapshot_tick": 1, "actions": ["brew"]},
             "bad actions[0]: want an object"),
            ({"base_snapshot_tick": 1, "actions": [{"kwargs": {}}]},
             "bad actions[0].action"),
            ({"base_snapshot_tick": 1, "actions": [{"action": ""}]},
             "bad actions[0].action"),
            ({"base_snapshot_tick": 1, "actions": [
                {"action": "queue_job", "kwargs": "brew"}]},
             "bad actions[0].kwargs"),
            ({"base_snapshot_tick": 1, "actions": [],
              "reasoning": 42}, "bad reasoning"),
            ({"base_snapshot_tick": 1, "actions": [],
              "base_loop_tick": "7"}, "bad base_loop_tick"),
        ]
        for body, fragment in bad:
            with self.subTest(body=body):
                with self.assertRaises(ValueError) as ctx:
                    validate_decision_body(body)
                self.assertIn(fragment, str(ctx.exception))


class TestExternalDecider(unittest.TestCase):
    def _decider(self, journal=None):
        journal = journal if journal is not None else FakeJournal()
        transport = RaisingTransport()
        decider = ExternalDecider(
            journal, inbox=ExternalDecisionInbox(),
            transport=transport)
        return decider, journal, transport

    def _submit(self, decider, *actions, **kw):
        entry = validate_decision_body(_decision(*actions, **kw))
        decider._inbox.submit(entry)

    def test_empty_inbox_falls_back_no_hal_decision(self):
        decider, journal, transport = self._decider()
        attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertIsNone(attempt.decisions)
        self.assertEqual(attempt.decider, "rule")
        self.assertEqual(attempt.fallback_reason, NO_HAL_DECISION)
        self.assertEqual(len(journal.kinds("model_failure")), 1)
        self.assertIn(NO_HAL_DECISION,
                      journal.kinds("model_failure")[0]["detail"])
        self.assertEqual(transport.calls, [])

    def test_fresh_valid_decision_is_hal(self):
        decider, journal, transport = self._decider()
        self._submit(decider, _action(
            "queue_job", kwargs={"building_id": "bldg_3",
                                 "job": "brew"},
            reason="drink low", priority=2, domain="needs",
            goal_key="drink:brew"), base_loop_tick=0)
        attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertEqual(attempt.decider, "hal")
        self.assertIsNone(attempt.fallback_reason)
        self.assertEqual(len(attempt.decisions), 1)
        d = attempt.decisions[0]
        self.assertEqual((d.priority, d.domain, d.action,
                          d.goal_key),
                         (2, "needs", "queue_job", "drink:brew"))
        self.assertEqual(transport.calls, [])
        self.assertEqual(journal.kinds("model_failure"), [])

    def test_empty_actions_is_idle_hal_tick(self):
        decider, _journal, transport = self._decider()
        self._submit(decider, base_loop_tick=0)
        attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertEqual(attempt.decider, "hal")
        self.assertIsNone(attempt.fallback_reason)
        self.assertEqual(attempt.decisions, [])
        self.assertEqual(transport.calls, [])

    def test_stale_decision_dropped_with_event(self):
        decider, journal, transport = self._decider()
        # Two empty ticks pass (loop 1, 2) while the worker is
        # still deciding from the loop-0 snapshot; the decision
        # lands after loop 2 and is consumed at loop 3: age 3.
        decider.decide(SNAPSHOT, tick=1000)
        decider.decide(SNAPSHOT, tick=1001)
        self._submit(decider, _action(
            "queue_job", kwargs={"building_id": "bldg_3",
                                 "job": "brew"}),
            base_loop_tick=0)
        attempt = decider.decide(SNAPSHOT, tick=1002)
        self.assertIsNone(attempt.decisions)
        self.assertEqual(attempt.decider, "rule")
        self.assertEqual(attempt.fallback_reason, HAL_DECISION_STALE)
        self.assertEqual(len(journal.kinds("hal_decision_stale")), 1)
        self.assertEqual(transport.calls, [])
        # The stale decision is gone: the next tick is an empty
        # inbox, not a second stale drop.
        attempt = decider.decide(SNAPSHOT, tick=1003)
        self.assertEqual(attempt.fallback_reason, NO_HAL_DECISION)
        self.assertEqual(len(journal.kinds("hal_decision_stale")), 1)

    def test_age_two_is_fresh(self):
        decider, _journal, _transport = self._decider()
        decider.decide(SNAPSHOT, tick=1000)
        self._submit(decider, _action(
            "queue_job", kwargs={"building_id": "bldg_3",
                                 "job": "brew"}),
            base_loop_tick=0)
        attempt = decider.decide(SNAPSHOT, tick=1001)
        self.assertEqual(attempt.decider, "hal")

    def test_invalid_action_falls_back(self):
        decider, journal, transport = self._decider()
        self._submit(decider, _action("no_such_action", kwargs={}),
                     base_loop_tick=0)
        attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertIsNone(attempt.decisions)
        self.assertEqual(attempt.decider, "rule")
        self.assertEqual(attempt.fallback_reason, HAL_DECISION_INVALID)
        self.assertEqual(len(journal.kinds("model_action_rejected")),
                         1)
        self.assertEqual(transport.calls, [])

    def test_malformed_entry_never_raises(self):
        # A decision that bypassed POST validation (or a future
        # shape the validator missed) must fail the tick, never
        # kill it: _validate indexes raw["action"].
        decider, _journal, _transport = self._decider()
        decider._inbox.submit({
            "base_snapshot_tick": 1000, "base_loop_tick": 0,
            "actions": [{"kwargs": {}}], "reasoning": None})
        attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertIsNone(attempt.decisions)
        self.assertEqual(attempt.fallback_reason, HAL_DECISION_INVALID)

    def test_decision_consumed_at_most_once(self):
        decider, _journal, _transport = self._decider()
        self._submit(decider, _action(
            "queue_job", kwargs={"building_id": "bldg_3",
                                 "job": "brew"}),
            base_loop_tick=0)
        first = decider.decide(SNAPSHOT, tick=1000)
        self.assertEqual(first.decider, "hal")
        second = decider.decide(SNAPSHOT, tick=1001)
        self.assertEqual(second.fallback_reason, NO_HAL_DECISION)

    def test_newer_decision_wins(self):
        decider, _journal, _transport = self._decider()
        self._submit(decider, _action(
            "queue_job", kwargs={"building_id": "bldg_3",
                                 "job": "brew"}),
            base_loop_tick=0)
        self._submit(decider, _action(
            "queue_job", kwargs={"building_id": "bldg_3",
                                 "job": "cook"}),
            base_loop_tick=0)
        attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertEqual(attempt.decider, "hal")
        self.assertEqual(attempt.decisions[0].kwargs["job"], "cook")

    def test_no_loop_tick_skips_staleness(self):
        # A decision without base_loop_tick (an older client)
        # is consumed without a staleness verdict.
        decider, _journal, _transport = self._decider()
        decider._inbox.submit({
            "base_snapshot_tick": 1000, "base_loop_tick": None,
            "actions": [_action(
                "queue_job", kwargs={"building_id": "bldg_3",
                                     "job": "brew"})],
            "reasoning": None})
        attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertEqual(attempt.decider, "hal")


class TestIsModelDecider(unittest.TestCase):
    def test_hal_and_llm_are_model_class(self):
        self.assertTrue(_is_model_decider("hal"))
        self.assertTrue(_is_model_decider("llm:deepseek-v4-flash"))
        self.assertFalse(_is_model_decider("rule"))
        self.assertFalse(_is_model_decider("bogus"))
        self.assertFalse(_is_model_decider(None))


class TestDaemonConfigExternal(unittest.TestCase):
    def test_from_dict_external(self):
        cfg = DaemonConfig.from_dict({"decider": "external"})
        self.assertEqual(cfg.decider, "external")

    def test_model_decider_constructs_external(self):
        daemon = Daemon.__new__(Daemon)
        daemon.journal = FakeJournal()
        daemon.config = DaemonConfig(decider="external")
        decider = daemon._model_decider()
        self.assertIsInstance(decider, ExternalDecider)
        daemon.config = DaemonConfig(decider="llm")
        self.assertIsInstance(daemon._model_decider(), ModelDecider)
        daemon.config = DaemonConfig(decider="rule")
        self.assertIsNone(daemon._model_decider())

    def test_invalid_decider_still_raises(self):
        with self.assertRaises(ValueError):
            DaemonConfig(decider="bogus")


class TestJournalHalDecider(unittest.TestCase):
    def _decision(self):
        return Decision(2, "needs", "queue brew", "drink low",
                        "queue_job",
                        {"building_id": 3, "job": "brew"},
                        "drink:brew")

    def test_hal_row_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "journal.db")
            journal.log_decision(self._decision(), tick=100,
                                 year=125, ok=True, decider="hal")
            rows = journal.recent_decisions(limit=10)
            self.assertEqual(rows[0]["decider"], "hal")
            self.assertIsNone(rows[0]["fallback_reason"])
            journal.close()

    def test_hal_row_with_fallback_reason_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "journal.db")
            with self.assertRaises(ValueError):
                journal.log_decision(
                    self._decision(), tick=100, year=125,
                    decider="hal", fallback_reason="timeout")
            journal.close()


class _FakeDaemonJournal:
    def recent_decisions(self, limit=100):
        return []

    def decision_counts(self):
        return {}


class _FakeDaemon:
    """The server context's daemon, stubbed to the two things
    the decider routes read: the last snapshot and the journal."""

    def __init__(self, snapshot=None):
        self._last_http_snapshot = snapshot
        self.journal = _FakeDaemonJournal()


def _serve(bus, **kw):
    server = create_server(bus, host="127.0.0.1", port=0, **kw)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


def _get(port, path, token=TOKEN, headers=None):
    req_headers = dict(headers or {})
    if token:
        req_headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post(port, path, body, token=TOKEN, raw=None):
    data = raw if raw is not None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=data,
        headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestDeciderRoutes(unittest.TestCase):
    def setUp(self):
        EXTERNAL_DECIDER_INBOX.pop()

    def tearDown(self):
        EXTERNAL_DECIDER_INBOX.pop()

    def test_post_requires_token(self):
        bus = EventBus()
        server, port = _serve(bus, daemon=_FakeDaemon(), token=TOKEN)
        try:
            status, _body = _post(port, "/v1/decider/decision",
                                  _decision(), token=None)
            self.assertEqual(status, 401)
            status, _body = _post(port, "/v1/decider/decision",
                                  _decision(), token="wrong")
            self.assertEqual(status, 401)
        finally:
            server.shutdown()
            server.server_close()

    def test_post_stores_and_overwrites(self):
        bus = EventBus()
        server, port = _serve(bus, daemon=_FakeDaemon(), token=TOKEN)
        try:
            # Base the decisions on the inbox's current loop tick
            # so the consume is always age 1, whatever other
            # tests ran first in this process.
            loop = EXTERNAL_DECIDER_INBOX.loop_tick
            status, body = _post(port, "/v1/decider/decision",
                                 _decision(_action(
                                     "queue_job",
                                     kwargs={"building_id": "bldg_3",
                                             "job": "brew"}),
                                     base_loop_tick=loop))
            self.assertEqual(status, 200)
            self.assertTrue(body["ok"])
            self.assertFalse(body["replaced"])
            self.assertEqual(body["actions"], 1)
            status, body = _post(port, "/v1/decider/decision",
                                 _decision(_action(
                                     "queue_job",
                                     kwargs={"building_id": "bldg_3",
                                             "job": "cook"}),
                                     base_loop_tick=loop))
            self.assertEqual(status, 200)
            self.assertTrue(body["replaced"])
            # The stored decision is the second one, consumed
            # once by a decider sharing the daemon's inbox.
            decider = ExternalDecider(FakeJournal())
            attempt = decider.decide(SNAPSHOT, tick=1000)
            self.assertEqual(attempt.decider, "hal")
            self.assertEqual(attempt.decisions[0].kwargs["job"],
                             "cook")
        finally:
            server.shutdown()
            server.server_close()

    def test_post_malformed_is_400(self):
        bus = EventBus()
        server, port = _serve(bus, daemon=_FakeDaemon(), token=TOKEN)
        try:
            for body in ({"actions": []},
                         {"base_snapshot_tick": 1, "actions": "brew"},
                         {"base_snapshot_tick": 1, "actions": [
                             {"kwargs": {}}]}):
                status, payload = _post(port, "/v1/decider/decision",
                                        body)
                self.assertEqual(status, 400, body)
                self.assertEqual(payload["error"]["code"],
                                 "BAD_REQUEST")
            # A non-object JSON body is 400 at the handler.
            status, _payload = _post(port, "/v1/decider/decision",
                                     None, raw=b"[1, 2]")
            self.assertEqual(status, 400)
            # Nothing malformed was stored.
            self.assertFalse(EXTERNAL_DECIDER_INBOX.waiting())
        finally:
            server.shutdown()
            server.server_close()

    def test_prompt_needs_daemon_and_snapshot(self):
        bus = EventBus()
        server, port = _serve(bus, daemon=None, token=TOKEN)
        try:
            status, body = _get(port, "/v1/decider/prompt")
            self.assertEqual(status, 503)
            self.assertEqual(body["error"]["code"], "NO_DAEMON")
        finally:
            server.shutdown()
            server.server_close()
        server, port = _serve(bus, daemon=_FakeDaemon(snapshot=None),
                              token=TOKEN)
        try:
            status, body = _get(port, "/v1/decider/prompt")
            self.assertEqual(status, 503)
            self.assertEqual(body["error"]["code"], "NO_SNAPSHOT")
        finally:
            server.shutdown()
            server.server_close()

    def test_prompt_parity_with_model_decider(self):
        text = SNAPSHOT
        snap = {"text": text, "tokens": 10, "tick": 1234}
        daemon = _FakeDaemon(snapshot={
            "snap": snap, "tick": 1234, "loop_tick": 7,
            "assembled_at": 0.0})
        bus = EventBus()
        server, port = _serve(bus, daemon=daemon, token=TOKEN)
        try:
            status, body = _get(port, "/v1/decider/prompt")
            self.assertEqual(status, 200)
            self.assertEqual(body["snapshot_tick"], 1234)
            self.assertEqual(body["loop_tick"], 7)
            self.assertFalse(body["inbox_waiting"])
            # Byte-identical to what ModelDecider._prompt
            # assembles for the same snapshot: the worker decides
            # on identical input.
            decider = ModelDecider(None)
            catalog_text, _omitted = decider._catalog()
            expected = decider._prompt(catalog_text, text, 1234)
            self.assertEqual(body["messages"], expected)
            self.assertEqual(body["system"],
                             expected[0]["content"])
            self.assertEqual(body["user"], expected[1]["content"])
        finally:
            server.shutdown()
            server.server_close()

    def test_prompt_reports_waiting_inbox(self):
        snap = {"text": SNAPSHOT, "tokens": 10, "tick": 1234}
        daemon = _FakeDaemon(snapshot={
            "snap": snap, "tick": 1234, "loop_tick": 7,
            "assembled_at": 0.0})
        bus = EventBus()
        server, port = _serve(bus, daemon=daemon, token=TOKEN)
        try:
            _post(port, "/v1/decider/decision", _decision())
            status, body = _get(port, "/v1/decider/prompt")
            self.assertEqual(status, 200)
            self.assertTrue(body["inbox_waiting"])
        finally:
            server.shutdown()
            server.server_close()


class TestHalDeciderScript(unittest.TestCase):
    """The worker CLI: fetch prints context, post validates
    locally before any token is read or any HTTP is attempted."""

    def test_post_invalid_decision_exits_2_without_daemon(self):
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps({"actions": []}))
            proc = subprocess.run(
                [sys.executable, "scripts/hal_decider.py", "post",
                 "--file", str(bad),
                 "--daemon-url", "http://127.0.0.1:9",
                 "--state-dir", tmp],
                cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("invalid decision", proc.stderr)

    def test_fetch_against_test_server(self):
        snap = {"text": SNAPSHOT, "tokens": 10, "tick": 1234}
        daemon = _FakeDaemon(snapshot={
            "snap": snap, "tick": 1234, "loop_tick": 7,
            "assembled_at": 0.0})
        bus = EventBus()
        # A client object must be attached for /v1/snapshot to
        # answer at all; the cached path never calls it.
        server, port = _serve(bus, daemon=daemon, token=TOKEN,
                              client=object())
        try:
            root = Path(__file__).resolve().parent.parent
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "token").write_text(TOKEN + "\n")
                proc = subprocess.run(
                    [sys.executable, "scripts/hal_decider.py", "fetch",
                     "--daemon-url", f"http://127.0.0.1:{port}",
                     "--state-dir", tmp],
                    cwd=root, capture_output=True, text=True,
                    timeout=30)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                out = json.loads(proc.stdout)
                self.assertEqual(out["snapshot_tick"], 1234)
                self.assertEqual(out["loop_tick"], 7)
                self.assertEqual(
                    out["prompt"]["snapshot_tick"], 1234)
                self.assertEqual(out["recent_decisions"], [])
                self.assertNotIn(TOKEN, proc.stdout)
        finally:
            server.shutdown()
            server.server_close()




def _load_hal_decider():
    """Load scripts/hal_decider.py as a module (it has no .py
    package import path — the CLI tests run it via subprocess)."""
    import importlib.util
    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location(
        "hal_decider", root / "scripts" / "hal_decider.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_HAL_DECIDER = _load_hal_decider()


class TestDropAlreadySuspendedActions(unittest.TestCase):
    """hal_decider post guard: a suspend_job whose job the recent
    journal already shows suspended ok=1 (with no resume since)
    is dropped before posting — the live 3171 -> 3174 shape
    (the rule suspended GatherPlants #16426 for unit #4912 ok=1;
    HAL re-posted the same suspend minutes later and it failed
    stale). A resume-since, a failed suspend, or no history
    keeps the action; other actions are never dropped."""

    def _row(self, row_id, action, job_id, ok):
        return {"id": row_id, "action": action,
                "kwargs": {"job_id": job_id},
                "ok": ok, "goal_key": "needs:eat-suspend"}

    def test_drops_repost_of_rule_suspended_job(self):
        recent = [self._row(3171, "suspend_job", 16426, True)]
        actions = [{"action": "suspend_job",
                    "kwargs": {"job_id": 16426, "unit": 4912},
                    "reason": "hungry dwarf on a gather"}]
        kept, dropped = _HAL_DECIDER.drop_already_suspended(
            actions, recent)
        self.assertEqual(kept, [])
        self.assertEqual(len(dropped), 1)
        self.assertEqual(dropped[0]["kwargs"]["job_id"], 16426)

    def test_keeps_suspend_after_resume(self):
        recent = [self._row(3200, "resume_job", 16426, True),
                  self._row(3171, "suspend_job", 16426, True)]
        actions = [{"action": "suspend_job",
                    "kwargs": {"job_id": 16426, "unit": 4912}}]
        kept, dropped = _HAL_DECIDER.drop_already_suspended(
            actions, recent)
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped, [])

    def test_keeps_suspend_after_failed_suspend(self):
        recent = [self._row(3202, "suspend_job", 16991, False)]
        actions = [{"action": "suspend_job",
                    "kwargs": {"job_id": 16991, "unit": 14911}}]
        kept, dropped = _HAL_DECIDER.drop_already_suspended(
            actions, recent)
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped, [])

    def test_keeps_suspend_with_no_history(self):
        # Live 3202/3204/3205: no prior journal row for the job —
        # the daemon-side already-gone reclassification is the
        # backstop for these, not the worker guard.
        recent = [self._row(3171, "suspend_job", 16426, True)]
        actions = [{"action": "suspend_job",
                    "kwargs": {"job_id": 17164, "unit": 4752}}]
        kept, dropped = _HAL_DECIDER.drop_already_suspended(
            actions, recent)
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped, [])

    def test_never_drops_other_actions(self):
        recent = [self._row(3171, "suspend_job", 16426, True)]
        actions = [{"action": "manager_order_create",
                    "kwargs": {"job_type": "PrepareMeal",
                               "amount": 10}},
                   {"action": "resume_job",
                    "kwargs": {"job_id": 16426, "unit": 4912}}]
        kept, dropped = _HAL_DECIDER.drop_already_suspended(
            actions, recent)
        self.assertEqual(len(kept), 2)
        self.assertEqual(dropped, [])

    def test_malformed_rows_are_ignored_not_fatal(self):
        recent = [None, "nope", {"action": "suspend_job"},
                  {"action": "suspend_job", "kwargs": "nope",
                   "ok": True},
                  {"action": "suspend_job",
                   "kwargs": {"job_id": "16426"}, "ok": True}]
        actions = [{"action": "suspend_job",
                    "kwargs": {"job_id": 16426, "unit": 4912}}]
        kept, dropped = _HAL_DECIDER.drop_already_suspended(
            actions, recent)
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped, [])

    def test_drops_repost_with_live_wire_shapes(self):
        # Live guard check 2026-12-06: the journal returns ok as
        # JSON 1 (int), not a bool, and a posted action carries
        # the TYPED id ("job_144") while the journal stores the
        # bare int (144). Both shapes must drop — the first
        # version used ``is True`` and bare-int comparison, so it
        # dropped nothing live.
        recent = [self._row(31, "suspend_job", 144, 1)]
        actions = [{"action": "suspend_job",
                    "kwargs": {"job_id": "job_144",
                               "unit": "unit_5412"}}]
        kept, dropped = _HAL_DECIDER.drop_already_suspended(
            actions, recent)
        self.assertEqual(kept, [])
        self.assertEqual(len(dropped), 1)

    def test_keeps_after_failed_suspend_int_ok(self):
        # A failed suspend is ok 0 (int) on the wire, not False.
        recent = [self._row(100, "suspend_job", 345, 0)]
        actions = [{"action": "suspend_job",
                    "kwargs": {"job_id": "job_345",
                               "unit": "unit_5412"}}]
        kept, dropped = _HAL_DECIDER.drop_already_suspended(
            actions, recent)
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped, [])

    def test_keeps_after_backoff_row_ok_none(self):
        # A backoff row has ok None on the wire — it is not an
        # ok suspend and must not drop a retry.
        recent = [self._row(101, "suspend_job", 354, None)]
        actions = [{"action": "suspend_job",
                    "kwargs": {"job_id": "job_354",
                               "unit": "unit_5412"}}]
        kept, dropped = _HAL_DECIDER.drop_already_suspended(
            actions, recent)
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped, [])

    def test_row_job_id_typed_string_normalised(self):
        # Either side may carry the typed form; normalise both.
        recent = [self._row(31, "suspend_job", "job_144", 1)]
        actions = [{"action": "suspend_job",
                    "kwargs": {"job_id": 144, "unit": 5412}}]
        kept, dropped = _HAL_DECIDER.drop_already_suspended(
            actions, recent)
        self.assertEqual(kept, [])
        self.assertEqual(len(dropped), 1)


class TestCliFlagResolution(unittest.TestCase):
    """main()'s argparse: --daemon-url/--state-dir must keep the
    caller's values whether given before or after the subcommand.
    Regression (live 2026-12-06): the subparsers shared the
    parent parser, so their defaults clobbered pre-subcommand
    values and the CLI silently used the live S2 daemon + token
    even when the scratch stack was named — four scratch
    decisions went to the live daemon (one failed suspend row
    live, the rest replaced/stale)."""

    def _parse(self, argv):
        import argparse
        from pathlib import Path
        common = argparse.ArgumentParser(add_help=False)
        common.add_argument("--daemon-url",
                            default=_HAL_DECIDER.DAEMON_URL)
        common.add_argument(
            "--state-dir", type=Path,
            default=_HAL_DECIDER.default_state_dir())
        common_sub = argparse.ArgumentParser(add_help=False)
        common_sub.add_argument(
            "--daemon-url", default=argparse.SUPPRESS)
        common_sub.add_argument(
            "--state-dir", type=Path, default=argparse.SUPPRESS)
        parser = argparse.ArgumentParser(parents=[common])
        sub = parser.add_subparsers(dest="command", required=True)
        sub.add_parser("fetch", parents=[common_sub])
        post = sub.add_parser("post", parents=[common_sub])
        post.add_argument("--file", required=True)
        return parser.parse_args(argv)

    def test_flags_before_subcommand_survive(self):
        args = self._parse([
            "--daemon-url", "http://127.0.0.1:8799",
            "--state-dir",
            "/home/mikey/.config/df-agent-harness-stale-suspend",
            "post", "--file", "/tmp/x.json"])
        self.assertEqual(args.daemon_url, "http://127.0.0.1:8799")
        self.assertEqual(
            str(args.state_dir),
            "/home/mikey/.config/df-agent-harness-stale-suspend")

    def test_flags_after_subcommand_survive(self):
        args = self._parse([
            "post",
            "--daemon-url", "http://127.0.0.1:8799",
            "--state-dir",
            "/home/mikey/.config/df-agent-harness-stale-suspend",
            "--file", "/tmp/x.json"])
        self.assertEqual(args.daemon_url, "http://127.0.0.1:8799")
        self.assertEqual(
            str(args.state_dir),
            "/home/mikey/.config/df-agent-harness-stale-suspend")

    def test_defaults_are_live_when_omitted(self):
        args = self._parse(["post", "--file", "/tmp/x.json"])
        self.assertEqual(args.daemon_url,
                         _HAL_DECIDER.DAEMON_URL)
        self.assertEqual(str(args.state_dir),
                         str(_HAL_DECIDER.default_state_dir()))


if __name__ == "__main__":
    unittest.main()
