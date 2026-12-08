"""R3-P2-11: suggestion/proposal rejection-reason audit trail.

The validator already journaled most rejections as
``model_action_rejected`` daemon_events and the snapshot renders
the previous tick's as REJECTED lines. The audit found four
places the reason still vanished or was unreachable:

* daemon_events had no HTTP/MCP read path — ``/v1/journal``
  returned decisions only, so a rejection reason was queryable
  only by opening journal.db by hand;
* ``parse_model_reply`` silently skipped junk entries;
* ``_validate`` silently deduped identical proposals;
* an overwritten external-decider inbox entry vanished with
  only a ``replaced: true`` flag.

These tests pin the fixes. Rejection strings are the live ones
from the scratch proof (proof/suggestion-rejection-audit/).
"""

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.decision_llm import (  # noqa: E402
    EXTERNAL_DECIDER_INBOX,
    ExternalDecisionInbox,
    ModelDecider,
    parse_model_reply,
)
from dfagent_harness.events import EventBus  # noqa: E402
from dfagent_harness.planner import Journal  # noqa: E402
from dfagent_harness.server import create_server  # noqa: E402

TOKEN = "audit-test-token"


class FakeJournal:
    def __init__(self):
        self.events = []

    def log_event(self, kind, detail="", tick=None):
        self.events.append({"kind": kind, "detail": detail,
                            "tick": tick})
        return len(self.events)

    def kinds(self, kind):
        return [e for e in self.events if e["kind"] == kind]


class TestRecentEventsKindFilter(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.journal = Journal(Path(self._tmp.name) / "journal.db")

    def tearDown(self):
        self._tmp.cleanup()

    def test_kind_filter_reaches_past_the_recent_window(self):
        # The rejection is older than 150 tick-rate events: a
        # Python-side filter over recent_events(100) would miss
        # it; the SQL filter must not.
        self.journal.log_event(
            "model_action_rejected",
            "frobnicate_widget: unknown action", tick=1000)
        for i in range(150):
            self.journal.log_event("model_call_timing", "{}",
                                   tick=1000 + i)
        rows = self.journal.recent_events(
            limit=5, kind="model_action_rejected")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["detail"],
                         "frobnicate_widget: unknown action")
        self.assertEqual(rows[0]["tick"], 1000)
        self.assertIn("id", rows[0])

    def test_unfiltered_still_newest_first(self):
        self.journal.log_event("a_kind", "first", tick=1)
        self.journal.log_event("b_kind", "second", tick=2)
        rows = self.journal.recent_events(limit=10)
        self.assertEqual([r["kind"] for r in rows],
                         ["b_kind", "a_kind"])

    def test_wide_internal_limit_not_clamped(self):
        # The diary feed reads recent_events(limit=10000); the
        # Journal must not clamp it to the HTTP cap.
        for i in range(5):
            self.journal.log_event("x_kind", str(i), tick=i)
        self.assertEqual(
            len(self.journal.recent_events(limit=10000)), 5)

    def test_malformed_kind_and_limit_raise(self):
        for bad in ("", "  ", 42, ["x"]):
            with self.assertRaises(ValueError):
                self.journal.recent_events(kind=bad)
        for bad in (0, -1, "5", True, None):
            with self.assertRaises(ValueError):
                self.journal.recent_events(limit=bad)


class TestParseDropVisibility(unittest.TestCase):
    def test_junk_entries_reported_via_on_drop(self):
        drops = []
        _reasoning, actions = parse_model_reply(
            '{"actions": [42, {"nope": true}, '
            '{"action": "query", "kwargs": {}}]}',
            on_drop=drops.append)
        self.assertEqual(len(actions), 1)
        self.assertEqual(len(drops), 2)
        self.assertIn("not an object", drops[0])
        self.assertIn("no 'action' key", drops[1])

    def test_no_callback_keeps_old_behaviour(self):
        _reasoning, actions = parse_model_reply(
            '{"actions": [42, {"action": "query", "kwargs": {}}]}')
        self.assertEqual(len(actions), 1)


class TestValidateDedupJournals(unittest.TestCase):
    def test_duplicate_proposal_journaled_not_silent(self):
        journal = FakeJournal()
        decider = ModelDecider(journal)
        decisions = decider._validate(
            [{"action": "set_civilian_alert", "kwargs": {},
              "reason": "dup A"},
             {"action": "set_civilian_alert", "kwargs": {},
              "reason": "dup B"}],
            tick=1000, dig_site=None, buildings=None)
        self.assertEqual(len(decisions), 1)
        rejected = journal.kinds("model_action_rejected")
        self.assertEqual(len(rejected), 1)
        self.assertTrue(rejected[0]["detail"].startswith(
            "set_civilian_alert: duplicate proposal this tick"))


class TestInboxReplacedVisibility(unittest.TestCase):
    def test_submit_replacing_returns_dropped_entry(self):
        inbox = ExternalDecisionInbox()
        first = {"base_snapshot_tick": 1000, "actions": [
            {"action": "frobnicate_overwritten", "kwargs": {}}]}
        second = {"base_snapshot_tick": 1001, "actions": [
            {"action": "frobnicate_survivor", "kwargs": {}}]}
        self.assertIsNone(inbox.submit_replacing(first))
        self.assertEqual(inbox.submit_replacing(second), first)
        self.assertEqual(inbox.pop(), second)


class _RouteDaemon:
    def __init__(self, journal):
        self.journal = journal
        self._last_http_snapshot = None


class TestJournalEventsRoute(unittest.TestCase):
    """Offline HTTP: the events read + replaced journaling."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.journal = Journal(Path(self._tmp.name) / "journal.db")
        self.journal.log_event(
            "model_action_rejected",
            "frobnicate_widget: unknown action", tick=1000)
        self.journal.log_event("daemon_started", "scratch", tick=999)
        self.server = create_server(
            EventBus(), host="127.0.0.1", port=0,
            daemon=_RouteDaemon(self.journal), token=TOKEN)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        EXTERNAL_DECIDER_INBOX.pop()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        EXTERNAL_DECIDER_INBOX.pop()
        self._tmp.cleanup()

    def _req(self, method, path, body=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method,
            data=(json.dumps(body).encode()
                  if body is not None else None),
            headers={"Authorization": f"Bearer {TOKEN}",
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_event_kind_returns_rejections(self):
        status, body = self._req(
            "GET", "/v1/journal?event_kind=model_action_rejected")
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 1)
        self.assertEqual(body["events"][0]["detail"],
                         "frobnicate_widget: unknown action")

    def test_events_all_kinds_and_decisions_shape_unchanged(self):
        status, body = self._req("GET", "/v1/journal?events=1")
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 2)
        status, body = self._req("GET", "/v1/journal?limit=5")
        self.assertEqual(status, 200)
        self.assertIn("decisions", body)
        self.assertIn("counts", body)
        self.assertNotIn("events", body)

    def test_blank_event_kind_is_400(self):
        # %20: parse_qs drops a truly empty value (absent =
        # decisions shape), a blank one reaches the route.
        status, _body = self._req(
            "GET", "/v1/journal?event_kind=%20")
        self.assertEqual(status, 400)

    def test_overwritten_decision_journaled(self):
        for name in ("frobnicate_overwritten", "frobnicate_survivor"):
            status, body = self._req(
                "POST", "/v1/decider/decision",
                {"base_snapshot_tick": 1000, "base_loop_tick": 0,
                 "actions": [{"action": name, "kwargs": {}}],
                 "reasoning": "audit"})
            self.assertEqual(status, 200)
        self.assertTrue(body["replaced"])
        rows = self.journal.recent_events(
            kind="hal_decision_replaced")
        self.assertEqual(len(rows), 1)
        self.assertIn("frobnicate_overwritten", rows[0]["detail"])


if __name__ == "__main__":
    unittest.main()
