"""Tests for the runaway guard (2026-12-02): the max_tokens cap,
the 90/75/15 budget, and response-id capture.

A live S1 decider call streamed 251,400 output tokens over
1501 s because nothing bounded the generation: the timeout
is per-read, so steady streaming defeats it, and the budget is
only consulted between calls. These tests pin the guard that
fixes it. Offline only — the transport is faked; the
server-side enforcement (a provider honouring
max_tokens) is verified live by the probe, not by a stub (see
the module docstring in freepi.py).

The file also pins _chat_once's transport (no
"Connection: close", env proxy handling): urllib adds that
header to every request and Cloudflare honours it by closing
the connection after the response, which races the chunked
body read into IncompleteRead (2026-12-03).
"""

import base64
import http.client
import inspect
import io
import json
import os
import sys
import tempfile
import unittest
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


class _FakeHTTPResponse:
    """Minimal http.client response returning canned JSON."""

    def __init__(self, payload, status=200, read_error=None):
        if isinstance(payload, dict):
            payload = json.dumps(payload).encode()
        self._payload = payload
        self.status = status
        self._read_error = read_error

    def read(self):
        if self._read_error is not None:
            raise self._read_error
        return self._payload


class _FakeHTTPSConnection:
    """Stand-in for http.client.HTTPSConnection: records the
    request the way http.client builds it (putrequest adds Host
    + Accept-Encoding: identity) and returns a canned response.
    Class-level ``next_*`` configures the next connection the
    test creates; ``created`` holds every instance."""

    created: list = []
    next_payload: dict = {}
    next_status: int = 200
    next_read_error: Exception | None = None
    next_getresponse_error: Exception | None = None

    @classmethod
    def reset(cls):
        cls.created = []
        cls.next_payload = {}
        cls.next_status = 200
        cls.next_read_error = None
        cls.next_getresponse_error = None

    def __init__(self, host, port=None, timeout=None,
                 context=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.context = context
        self.tunnel = None
        self.method = None
        self.url = None
        self.headers: dict = {}
        self.body = None
        type(self).created.append(self)

    def set_tunnel(self, host, port, headers=None):
        self.tunnel = (host, port, headers or {})

    def putrequest(self, method, url, **kw):
        self.method = method
        self.url = url
        # http.client adds these itself in putrequest:
        self.headers.setdefault("Host", self.host)
        self.headers.setdefault("Accept-Encoding", "identity")

    def putheader(self, name, value):
        self.headers[name] = value

    def endheaders(self, body=None):
        self.body = body

    def getresponse(self):
        if type(self).next_getresponse_error is not None:
            raise type(self).next_getresponse_error
        return _FakeHTTPResponse(
            type(self).next_payload, type(self).next_status,
            type(self).next_read_error)

    def close(self):
        pass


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
                _FakeHTTPSConnection.reset()
                _FakeHTTPSConnection.next_payload = payload
                with mock.patch.dict(os.environ, {}, clear=True), \
                        mock.patch.object(
                            http.client, "HTTPSConnection",
                            _FakeHTTPSConnection):
                    # No max_tokens passed: the default must
                    # still be the cap — a cap the driver can
                    # bypass by forgetting a parameter is not
                    # a guard.
                    res = client.chat_full(
                        [{"role": "user", "content": "hi"}])
                conn = _FakeHTTPSConnection.created[-1]
                self.assertEqual(
                    json.loads(conn.body.decode())["max_tokens"],
                    8192)
                self.assertEqual(res["id"], "chatcmpl-client-cap")
                self.assertEqual(res["content"], "hello")
            with mock.patch.object(freeinference, "API_KEY_PATH",
                                   token):
                client = freeinference.FreeInferenceClient()
                _FakeHTTPSConnection.reset()
                _FakeHTTPSConnection.next_payload = payload
                with mock.patch.dict(os.environ, {}, clear=True), \
                        mock.patch.object(
                            http.client, "HTTPSConnection",
                            _FakeHTTPSConnection):
                    res = client.chat_full(
                        [{"role": "user", "content": "hi"}])
                conn = _FakeHTTPSConnection.created[-1]
                self.assertEqual(
                    json.loads(conn.body.decode())["max_tokens"],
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
                _FakeHTTPSConnection.reset()
                _FakeHTTPSConnection.next_payload = payload
                with mock.patch.dict(os.environ, {}, clear=True), \
                        mock.patch.object(
                            http.client, "HTTPSConnection",
                            _FakeHTTPSConnection):
                    client.chat_full(
                        [{"role": "user", "content": "hi"}],
                        max_tokens=10)
                conn = _FakeHTTPSConnection.created[-1]
                self.assertEqual(
                    json.loads(conn.body.decode())["max_tokens"], 10)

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
                _FakeHTTPSConnection.reset()
                _FakeHTTPSConnection.next_payload = payload
                with mock.patch.object(
                        http.client, "HTTPSConnection",
                        _FakeHTTPSConnection):
                    content, response_id = _chat_once(
                        leg, [{"role": "user", "content": "hi"}],
                        75.0)
                conn = _FakeHTTPSConnection.created[-1]
                body = json.loads(conn.body.decode())
                self.assertEqual(body["max_tokens"], 8192)
                self.assertEqual(body["model"], provider.model)
                self.assertEqual(conn.timeout, 75.0)
                self.assertEqual(content, '{"reasoning": "x')
                self.assertEqual(response_id, "chatcmpl-cap-test")


class TestChatOnceTransport(unittest.TestCase):
    """_chat_once goes through http.client, not urllib: urllib
    adds "Connection: close" to every request and Cloudflare
    honours it by closing the TCP connection after the
    response — the close races the chunked body read and lands
    mid-body as IncompleteRead (2026-12-03: 27% of live
    FreeInference calls). These tests pin the transport: no
    Connection header is sent, the env proxy is honoured
    (tunnel + auth), no_proxy bypasses it, and the error
    classification is unchanged."""

    def _leg(self, tmp, provider=FREEINFERENCE_PROVIDER):
        token = Path(tmp) / "token.txt"
        token.write_text("test-token")
        return _Provider(provider.name, provider.model,
                         provider.base, token,
                         provider.user_agent, provider.decider)

    def _run(self, payload, status=200, env=None,
             provider=None, read_error=None,
             getresponse_error=None):
        """Run _chat_once against the fake connection with a
        controlled proxy env (clear=True: the real env's proxy
        never leaks in). Returns (conn, (content, response_id));
        a ModelCallError propagates to the caller."""
        _FakeHTTPSConnection.reset()
        _FakeHTTPSConnection.next_payload = payload
        _FakeHTTPSConnection.next_status = status
        _FakeHTTPSConnection.next_read_error = read_error
        _FakeHTTPSConnection.next_getresponse_error = \
            getresponse_error
        with tempfile.TemporaryDirectory() as tmp:
            leg = self._leg(tmp, provider or
                            FREEINFERENCE_PROVIDER)
            with mock.patch.dict(
                    os.environ, env if env is not None else {},
                    clear=True), mock.patch.object(
                        http.client, "HTTPSConnection",
                        _FakeHTTPSConnection):
                result = _chat_once(
                    leg, [{"role": "user", "content": "hi"}],
                    75.0)
        return _FakeHTTPSConnection.created[-1], result

    def _ok_payload(self, content="hi"):
        return {"id": "chatcmpl-test",
                "choices": [{"message": {"content": content},
                             "finish_reason": "stop"}]}

    def test_no_connection_close_header_sent(self):
        conn, (content, response_id) = self._run(
            self._ok_payload())
        self.assertEqual(content, "hi")
        self.assertEqual(response_id, "chatcmpl-test")
        # The whole point: no Connection header at all.
        # http.client sends keep-alive by default when none is
        # given; urllib forced "Connection: close".
        self.assertFalse(
            any(k.lower() == "connection"
                for k in conn.headers),
            f"Connection header sent: {conn.headers}")
        self.assertEqual(conn.method, "POST")
        self.assertEqual(conn.url, "/v1/chat/completions")
        self.assertEqual(conn.headers["content-type"],
                         "application/json")
        self.assertEqual(conn.headers["authorization"],
                         "Bearer test-token")
        self.assertEqual(conn.headers["user-agent"],
                         "Urist/1.0 (Dwarf Fortress harness)")
        body = json.loads(conn.body.decode())
        self.assertEqual(body["model"], "deepseek-v4-flash")
        self.assertEqual(body["max_tokens"], 8192)
        self.assertEqual(
            conn.headers["content-length"],
            str(len(conn.body)))
        self.assertEqual(conn.timeout, 75.0)

    def test_large_body_reads_whole(self):
        # The live failure truncated ~10 KB bodies after the
        # first chunk; with keep-alive the read must return the
        # whole body.
        big = "x" * 20000
        _conn, (content, _rid) = self._run(
            self._ok_payload(big))
        self.assertEqual(content, big)

    def test_proxy_tunnel_from_env(self):
        env = {"https_proxy":
               "http://user:pass@proxy.example:3128",
               "no_proxy": ""}
        conn, _res = self._run(self._ok_payload(), env=env)
        self.assertEqual(conn.host, "proxy.example")
        self.assertEqual(conn.port, 3128)
        expected_auth = "Basic " + base64.b64encode(
            b"user:pass").decode()
        self.assertEqual(
            conn.tunnel,
            ("freeinference.org", 443,
             {"Proxy-Authorization": expected_auth}))

    def test_no_proxy_bypasses_proxy(self):
        env = {"https_proxy":
               "http://user:pass@proxy.example:3128",
               "no_proxy": "freeinference.org"}
        conn, _res = self._run(self._ok_payload(), env=env)
        self.assertEqual(conn.host, "freeinference.org")
        self.assertEqual(conn.port, 443)
        self.assertIsNone(conn.tunnel)

    def test_no_proxy_env_is_direct(self):
        conn, _res = self._run(self._ok_payload(), env={})
        self.assertEqual(conn.host, "freeinference.org")
        self.assertEqual(conn.port, 443)
        self.assertIsNone(conn.tunnel)

    def test_unsupported_proxy_scheme_is_network_error(self):
        env = {"https_proxy": "https://proxy.example:3128"}
        with self.assertRaises(ModelCallError) as ctx:
            self._run(self._ok_payload(), env=env)
        self.assertEqual(ctx.exception.error_class, "network")
        self.assertEqual(ctx.exception.breaker, "transport")
        self.assertEqual(_FakeHTTPSConnection.created, [])

    def test_malformed_proxy_port_is_network_error(self):
        env = {"https_proxy": "http://proxy.example:99999/"}
        with self.assertRaises(ModelCallError) as ctx:
            self._run(self._ok_payload(), env=env)
        self.assertEqual(ctx.exception.error_class, "network")

    def test_http_error_classification(self):
        cases = [
            # (status, detail, provider, error_class, breaker)
            (401, "bad key", FREEINFERENCE_PROVIDER,
             "http_401", "auth"),
            (401, "bad key", FREEPI_PROVIDER,
             "http_401", "auth"),
            (429, "rate limit", FREEINFERENCE_PROVIDER,
             "http_429", "rate_limited"),
            (429, "rate limit", FREEPI_PROVIDER,
             "http_429", "transport"),
            (429, "too many concurrent requests",
             FREEINFERENCE_PROVIDER, "http_429_concurrent",
             "transport"),
            (500, "boom", FREEINFERENCE_PROVIDER,
             "http_500", "transport"),
            (502, "boom", FREEPI_PROVIDER,
             "http_502", "transport"),
            (418, "teapot", FREEINFERENCE_PROVIDER,
             "http_418", "model"),
        ]
        for status, detail, provider, want_class, want_breaker \
                in cases:
            with self.subTest(status=status,
                              provider=provider.name,
                              detail=detail):
                payload = {"error": detail}
                with self.assertRaises(ModelCallError) as ctx:
                    self._run(payload, status=status,
                              provider=provider)
                self.assertEqual(ctx.exception.error_class,
                                 want_class)
                self.assertEqual(ctx.exception.breaker,
                                 want_breaker)
                self.assertIn(detail, ctx.exception.detail)

    def test_incomplete_read_is_network(self):
        with self.assertRaises(ModelCallError) as ctx:
            self._run(
                self._ok_payload(),
                read_error=http.client.IncompleteRead(
                    b"partial-bytes"))
        self.assertEqual(ctx.exception.error_class, "network")
        self.assertEqual(ctx.exception.breaker, "transport")

    def test_timeout_is_timeout(self):
        with self.assertRaises(ModelCallError) as ctx:
            self._run(
                self._ok_payload(),
                getresponse_error=TimeoutError("timed out"))
        self.assertEqual(ctx.exception.error_class, "timeout")
        self.assertEqual(ctx.exception.breaker, "transport")

    def test_connection_refused_is_network(self):
        with self.assertRaises(ModelCallError) as ctx:
            self._run(
                self._ok_payload(),
                getresponse_error=ConnectionRefusedError(
                    "refused"))
        self.assertEqual(ctx.exception.error_class, "network")
        self.assertEqual(ctx.exception.breaker, "transport")

    def test_non_json_reply_is_no_content(self):
        with self.assertRaises(ModelCallError) as ctx:
            self._run(b"not json")
        self.assertEqual(ctx.exception.error_class, "no_content")
        self.assertEqual(ctx.exception.breaker, "model")

    def test_empty_choices_is_no_content(self):
        with self.assertRaises(ModelCallError) as ctx:
            self._run({"id": "x", "choices": []})
        self.assertEqual(ctx.exception.error_class, "no_content")

    def test_missing_credential_file_is_auth_error(self):
        leg = _Provider("freeinference", "deepseek-v4-flash",
                        "https://freeinference.org",
                        Path("/nonexistent/token.txt"),
                        "Urist/1.0 (Dwarf Fortress harness)",
                        "llm:deepseek-v4-flash")
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(http.client,
                                  "HTTPSConnection",
                                  _FakeHTTPSConnection):
            with self.assertRaises(ModelCallError) as ctx:
                _chat_once(leg, [{"role": "user",
                                  "content": "hi"}], 75.0)
        self.assertEqual(ctx.exception.error_class, "http_401")
        self.assertEqual(ctx.exception.breaker, "auth")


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
                kwargs={"building_id": "bldg_3", "job": "brew"},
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
                kwargs={"building_id": "bldg_3", "job": "brew"},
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
