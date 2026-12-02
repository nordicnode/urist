"""Tests for the runaway guard (2026-12-02): the max_tokens cap,
the 90/75/15 budget, and response-id capture.

A live S1 decider call streamed 251,400 output tokens over
1501 s because nothing bounded the generation: urlopen's timeout
is per-read, so steady streaming defeats it, and the budget is
only consulted between calls. These tests pin the guard that
fixes it. Offline only — urlopen is stubbed, the transport is
faked; the server-side enforcement (a provider honouring
max_tokens) is verified live by the probe, not by a stub (see
the module docstring in freepi.py).
"""

import inspect
import io
import json
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import decision_llm, freeinference, freepi  # noqa: E402
from dfagent_harness.decision_llm import (  # noqa: E402
    FREEINFERENCE_PROVIDER,
    FREEPI_PROVIDER,
    MAX_COMPLETION_TOKENS,
    ModelCallError,
    ModelDecider,
    _Provider,
    _chat_once,
)

SNAPSHOT = "Population: 7 citizens. Drink: 40. Food: 80."


def _reply(*actions):
    return json.dumps({"reasoning": "test", "actions": list(actions)})


def _action(name, **kw):
    out = {"action": name, "kwargs": kw.pop("kwargs", {}),
           "reason": kw.pop("reason", "test")}
    out.update(kw)
    return out


class FakeJournal:
    def __init__(self):
        self.events = []

    def log_event(self, kind, detail="", tick=None):
        self.events.append({"kind": kind, "detail": detail,
                            "tick": tick})
        return len(self.events)

    def kinds(self, kind):
        return [e for e in self.events if e["kind"] == kind]


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeTransport:
    """A scripted transport returning (reply, response id)."""

    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.calls = []

    def __call__(self, provider, messages, timeout):
        self.calls.append((provider.name, timeout))
        behaviour = self.behaviour
        if callable(behaviour):
            behaviour = behaviour(provider, messages, timeout)
        if isinstance(behaviour, ModelCallError):
            raise behaviour
        if isinstance(behaviour, tuple):
            return behaviour
        return behaviour, None


class _Resp:
    """Minimal urlopen context manager returning canned JSON."""

    def __init__(self, payload):
        self._payload = json.dumps(payload).encode()

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TestGuardNumbersLiveInOnePlace(unittest.TestCase):
    """The guard numbers are defined once and shared: the cap
    is one constant (freepi defines it, decision_llm imports
    it, both clients default to it), and the budget lives on
    the decider. A second literal anywhere would drift."""

    def test_cap_is_one_constant_everywhere(self):
        self.assertEqual(MAX_COMPLETION_TOKENS, 8192)
        self.assertIs(decision_llm.MAX_COMPLETION_TOKENS,
                      freepi.MAX_COMPLETION_TOKENS)
        for client in (freepi.FreePiClient,
                       freeinference.FreeInferenceClient):
            default = inspect.signature(
                client.chat_full).parameters["max_tokens"].default
            self.assertEqual(default, 8192)
            default_chat = inspect.signature(
                client.chat).parameters["max_tokens"].default
            self.assertEqual(default_chat, 8192)

    def test_budget_is_90_75_15(self):
        self.assertEqual(ModelDecider.TOTAL_BUDGET_S, 90.0)
        self.assertEqual(ModelDecider.FIRST_CALL_TIMEOUT_S, 75.0)
        self.assertEqual(ModelDecider.PARSE_RETRY_TIMEOUT_S, 15.0)
        # The first call must cover a full-cap generation:
        # ~71 s at the conservative 115 tok/s.
        self.assertGreaterEqual(
            ModelDecider.FIRST_CALL_TIMEOUT_S,
            MAX_COMPLETION_TOKENS / 115.0)
        self.assertLessEqual(
            ModelDecider.FIRST_CALL_TIMEOUT_S
            + ModelDecider.PARSE_RETRY_TIMEOUT_S,
            ModelDecider.TOTAL_BUDGET_S)


class TestRunawayBounded(unittest.TestCase):
    """(a) A runaway is bounded: every request path sends
    max_tokens=8192, and a server that stops at the cap
    (finish_reason "length", completion_tokens == cap) is
    handled as a normal reply — the call stops at the cap
    instead of streaming for 25 minutes."""

    def _token_file(self, tmp):
        path = Path(tmp) / "token.txt"
        path.write_text("test-token")
        return path

    def _captured_body(self, urlopen_mock):
        req = urlopen_mock.call_args[0][0]
        return json.loads(req.data.decode())

    def test_chat_once_sends_cap_on_both_provider_legs(self):
        # The server-truncated reply: a reasoning object cut
        # off at the cap, finish_reason "length".
        payload = {
            "id": "chatcmpl-cap-test",
            "choices": [{"message": {"content": '{"reasoning": "x'},
                         "finish_reason": "length"}],
            "usage": {"prompt_tokens": 8000,
                      "completion_tokens": 8192,
                      "total_tokens": 16192}}
        with tempfile.TemporaryDirectory() as tmp:
            token = self._token_file(tmp)
            for provider in (FREEINFERENCE_PROVIDER,
                             FREEPI_PROVIDER):
                leg = _Provider(provider.name, provider.model,
                                provider.base, token,
                                provider.user_agent,
                                provider.decider)
                with mock.patch.object(
                        urllib.request, "urlopen",
                        return_value=_Resp(payload)) as urlopen:
                    content, response_id = _chat_once(
                        leg, [{"role": "user", "content": "hi"}],
                        75.0)
                body = self._captured_body(urlopen)
                self.assertEqual(body["max_tokens"], 8192)
                self.assertEqual(body["model"], provider.model)
                self.assertEqual(
                    urlopen.call_args[1]["timeout"], 75.0)
                self.assertEqual(content, '{"reasoning": "x')
                self.assertEqual(response_id, "chatcmpl-cap-test")

    def test_standalone_clients_send_cap_by_default(self):
        payload = {
            "id": "chatcmpl-client-cap",
            "model": "deepseek-v4.1-flash-1017",
            "choices": [{"message": {"content": "hello"},
                         "finish_reason": "length"}],
            "usage": {"prompt_tokens": 10,
                      "completion_tokens": 8192,
                      "total_tokens": 8202}}
        with tempfile.TemporaryDirectory() as tmp:
            token = self._token_file(tmp)
            with mock.patch.object(freepi, "JWT_PATH", token):
                client = freepi.FreePiClient(
                    model="deepseek-v4.1-flash")
                with mock.patch.object(
                        freepi.urllib.request, "urlopen",
                        return_value=_Resp(payload)) as urlopen:
                    # No max_tokens passed: the default must
                    # still be the cap — a cap the driver can
                    # bypass by forgetting a parameter is not
                    # a guard.
                    res = client.chat_full(
                        [{"role": "user", "content": "hi"}])
                self.assertEqual(
                    self._captured_body(urlopen)["max_tokens"],
                    8192)
                self.assertEqual(res["id"], "chatcmpl-client-cap")
                self.assertEqual(res["content"], "hello")
            with mock.patch.object(freeinference, "API_KEY_PATH",
                                   token):
                client = freeinference.FreeInferenceClient()
                with mock.patch.object(
                        freeinference.urllib.request, "urlopen",
                        return_value=_Resp(payload)) as urlopen:
                    res = client.chat_full(
                        [{"role": "user", "content": "hi"}])
                self.assertEqual(
                    self._captured_body(urlopen)["max_tokens"],
                    8192)
                self.assertEqual(res["id"], "chatcmpl-client-cap")

    def test_explicit_max_tokens_tightens_the_cap(self):
        payload = {"id": "x",
                   "choices": [{"message": {"content": "hi"}}]}
        with tempfile.TemporaryDirectory() as tmp:
            token = self._token_file(tmp)
            with mock.patch.object(freepi, "JWT_PATH", token):
                client = freepi.FreePiClient(
                    model="deepseek-v4.1-flash")
                with mock.patch.object(
                        freepi.urllib.request, "urlopen",
                        return_value=_Resp(payload)) as urlopen:
                    client.chat_full(
                        [{"role": "user", "content": "hi"}],
                        max_tokens=10)
                self.assertEqual(
                    self._captured_body(urlopen)["max_tokens"], 10)


class TestCappedTraceFailsSafe(unittest.TestCase):
    """(b) A capped trace fails safe: the 2026-12-02 runaway
    replied with a {"reasoning": ...} object that never closed
    (the trace ate the reply) — an unterminated reasoning
    object must parse-fail, retry once, then fall back to the
    rule engine for one tick with fallback_reason
    "parse_failure", and no breaker (the provider is up)."""

    def _decider(self, journal, transport):
        return ModelDecider(journal, transport=transport,
                            clock=FakeClock())

    def test_unterminated_reasoning_object_falls_back(self):
        # ~7500 tokens of trace at ~4 chars/token, cut off at
        # the cap with no closing brace and no actions — the
        # live incident's shape (timing event 1033).
        trace = '{"reasoning": "' + "x" * 30000
        journal = FakeJournal()
        transport = FakeTransport(trace)
        decider = self._decider(journal, transport)
        attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertIsNone(attempt.decisions)
        self.assertEqual(attempt.decider, "rule")
        self.assertEqual(attempt.fallback_reason, "parse_failure")
        # First call + one capped parse retry, nothing more.
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(transport.calls[0][1], 75.0)
        self.assertEqual(transport.calls[1][1], 15.0)
        failures = journal.kinds("model_failure")
        self.assertEqual(len(failures), 1)
        self.assertIn("parse_failure", failures[0]["detail"])
        timings = [json.loads(e["detail"]) for e in
                   journal.kinds("model_call_timing")]
        self.assertEqual(len(timings), 2)
        self.assertTrue(all(t["outcome"] == "parse_failure"
                            for t in timings))
        # No breaker: the next tick calls the model again.
        attempt = decider.decide(SNAPSHOT, tick=1001)
        self.assertEqual(attempt.fallback_reason, "parse_failure")
        self.assertEqual(len(transport.calls), 4)

    def test_valid_reply_after_capped_trace_still_decides(self):
        trace = '{"reasoning": "' + "x" * 30000

        def behaviour(provider, messages, timeout):
            if len(transport.calls) == 1:
                return trace, "chatcmpl-trace"
            return _reply(_action(
                "queue_job",
                kwargs={"building_id": 3, "job": "brew"},
                priority=2, domain="needs",
                goal_key="drink:brew")), "chatcmpl-ok"

        journal = FakeJournal()
        transport = FakeTransport(behaviour)
        decider = self._decider(journal, transport)
        attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertEqual(attempt.decider, "llm:deepseek-v4-flash")
        self.assertEqual(len(attempt.decisions), 1)


class TestResponseIdCaptured(unittest.TestCase):
    """(c) The response id lands in the model_call_timing
    event, so the next provider-log anomaly matches an exact
    local call by id instead of by duration."""

    def _timings(self, journal):
        return [json.loads(e["detail"]) for e in
                journal.kinds("model_call_timing")]

    def test_id_recorded_in_timing_event(self):
        journal = FakeJournal()
        transport = FakeTransport(
            (_reply(_action(
                "queue_job",
                kwargs={"building_id": 3, "job": "brew"},
                priority=2, domain="needs",
                goal_key="drink:brew")), "chatcmpl-test-abc123"))
        decider = ModelDecider(journal, transport=transport,
                               clock=FakeClock())
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertEqual(attempt.decider, "llm:deepseek-v4-flash")
        timings = self._timings(journal)
        self.assertEqual(len(timings), 1)
        self.assertEqual(timings[0]["response_id"],
                         "chatcmpl-test-abc123")
        self.assertIn("chatcmpl-test-abc123", out.getvalue())

    def test_missing_id_records_null_not_absent(self):
        journal = FakeJournal()
        transport = FakeTransport(_reply())
        decider = ModelDecider(journal, transport=transport,
                               clock=FakeClock())
        attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertEqual(attempt.decider, "llm:deepseek-v4-flash")
        timings = self._timings(journal)
        self.assertEqual(len(timings), 1)
        self.assertIn("response_id", timings[0])
        self.assertIsNone(timings[0]["response_id"])

    def test_parse_failure_still_records_its_id(self):
        # The 2026-12-02 runaway WAS a parse_failure — its id
        # is exactly the one the post-mortem needed and did
        # not have.
        journal = FakeJournal()
        transport = FakeTransport(
            ("this is not json", "chatcmpl-parse-fail"))
        decider = ModelDecider(journal, transport=transport,
                               clock=FakeClock())
        attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertEqual(attempt.fallback_reason, "parse_failure")
        timings = self._timings(journal)
        self.assertEqual(len(timings), 2)
        self.assertTrue(all(
            t["response_id"] == "chatcmpl-parse-fail"
            for t in timings))


if __name__ == "__main__":
    unittest.main()
