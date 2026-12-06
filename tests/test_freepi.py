"""Offline tests for the Free Pi client retry policy (freepi.py).

Table 6 row 3 (2026-11-27): a single transient 429/5xx used to
raise immediately, and urllib URLError was not caught at all. The
client now retries 429/5xx and network failures with exponential
backoff, honouring Retry-After. No network is touched: the
http.client connection is faked.

Transport (2026-12-03): the client goes through http.client,
not urllib — urllib adds "Connection: close" to every request
and Cloudflare honours it by closing the connection after the
response, which races the chunked body read into IncompleteRead
(27% of live FreeInference calls, 57% in the last hour; urllib
failed all 5 long-body probes while http.client went 9/9).
These tests pin that: no Connection header is sent, the env
proxy is honoured (tunnel + auth), and no_proxy bypasses it.
"""

import base64
import http.client
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import freepi  # noqa: E402


class _FakeHTTPResponse:
    """Minimal http.client response returning canned JSON."""

    def __init__(self, payload, status=200, headers=None,
                 read_error=None):
        if isinstance(payload, dict):
            payload = json.dumps(payload).encode()
        self._payload = payload
        self.status = status
        # Plain dict: _retry_wait only needs .get("Retry-After").
        self.msg = dict(headers or {})
        self._read_error = read_error

    def read(self):
        if self._read_error is not None:
            raise self._read_error
        return self._payload


class _FakeHTTPSConnection:
    """Stand-in for http.client.HTTPSConnection: records the
    request the way http.client builds it (putrequest adds Host
    + Accept-Encoding: identity) and returns canned responses
    in order. Class-level ``next_responses`` / ``next_error``
    configure the next connection(s); ``created`` holds every
    instance."""

    created: list = []
    next_responses: list = []
    next_error: Exception | None = None

    @classmethod
    def reset(cls):
        cls.created = []
        cls.next_responses = []
        cls.next_error = None

    def __init__(self, host, port=None, timeout=None,
                 context=None):
        if type(self).next_error is not None:
            raise type(self).next_error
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
        if not type(self).next_responses:
            raise AssertionError("no canned response left")
        item = type(self).next_responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        pass


def _ok(content="hello"):
    return _FakeHTTPResponse(
        {"choices": [{"message": {"content": content}}]})


def _err(status, headers=None):
    return _FakeHTTPResponse(b"detail", status=status,
                             headers=headers)


class TestFreePiRetry(unittest.TestCase):
    def setUp(self):
        # The client reads the JWT at construction; point it at a
        # temp file so no real credential is needed.
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        token_path = Path(self.tmp.name) / "jwt.txt"
        token_path.write_text("test-token")
        self._patcher = mock.patch.object(freepi, "JWT_PATH", token_path)
        self._patcher.start()
        self.addCleanup(self._patcher.stop)
        # No real sleeping in tests.
        self.sleep_patcher = mock.patch.object(freepi.time, "sleep")
        self.sleep = self.sleep_patcher.start()
        self.addCleanup(self.sleep_patcher.stop)
        self.client = freepi.FreePiClient(model="deepseek-v4.1-flash")

    def _chat(self, responses, env=None):
        """Run chat() against the fake connection with a
        controlled proxy env (clear=True: the real env's proxy
        never leaks in). Returns (last connection, result)."""
        _FakeHTTPSConnection.reset()
        _FakeHTTPSConnection.next_responses = list(responses)
        with mock.patch.dict(
                os.environ, env if env is not None else {},
                clear=True), mock.patch.object(
                    http.client, "HTTPSConnection",
                    _FakeHTTPSConnection):
            result = self.client.chat(
                [{"role": "user", "content": "hi"}])
        return _FakeHTTPSConnection.created[-1], result

    def test_429_then_success(self):
        _conn, result = self._chat([_err(429), _ok()])
        self.assertEqual(result, "hello")
        self.assertEqual(len(_FakeHTTPSConnection.created), 2)
        self.assertEqual(self.sleep.call_count, 1)

    def test_429_retry_after_is_honoured(self):
        _conn, result = self._chat(
            [_err(429, {"Retry-After": "7"}), _ok()])
        self.assertEqual(result, "hello")
        self.sleep.assert_called_once_with(7.0)

    def test_429_retry_after_is_capped(self):
        _conn, result = self._chat(
            [_err(429, {"Retry-After": "3600"}), _ok()])
        self.assertEqual(result, "hello")
        self.sleep.assert_called_once_with(60.0)

    def test_500_retries_with_backoff(self):
        _conn, result = self._chat(
            [_err(500), _err(503), _ok()])
        self.assertEqual(result, "hello")
        # Exponential backoff: 1s after the first failure, 2s after
        # the second.
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list],
                         [1.0, 2.0])

    def test_network_error_retries(self):
        # Connect/DNS/TLS failure: http.client raises OSError
        # bare (urllib used to wrap it in URLError).
        _conn, result = self._chat(
            [OSError("connection reset"), _ok()])
        self.assertEqual(result, "hello")

    def test_connect_failure_retries(self):
        # The failure can also come from the constructor itself
        # (DNS/connect), before any request is sent.
        _FakeHTTPSConnection.reset()

        class _OnceFailing(_FakeHTTPSConnection):
            calls = 0

            def __init__(self, *a, **kw):
                type(self).calls += 1
                if type(self).calls == 1:
                    raise OSError("dns fail")
                super().__init__(*a, **kw)

        _OnceFailing.next_responses = [_ok()]
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(http.client, "HTTPSConnection",
                                  _OnceFailing):
            self.assertEqual(
                self.client.chat([{"role": "user",
                                   "content": "hi"}]),
                "hello")
        self.assertEqual(_OnceFailing.calls, 2)

    def test_incomplete_read_retries(self):
        # IncompleteRead comes from resp.read() — it used to
        # escape with no retry at all (the 04-02 diary rewrite
        # failed 8 straight times on it). A response whose
        # first read() raises and whose second read succeeds
        # must be retried.
        flaky = _FakeHTTPResponse(
            {}, read_error=http.client.IncompleteRead(b"", 100))
        _conn, result = self._chat([flaky, _ok()])
        self.assertEqual(result, "hello")
        self.assertEqual(len(_FakeHTTPSConnection.created), 2)

    def test_remote_disconnected_retries(self):
        dropped = _FakeHTTPResponse(
            {}, read_error=http.client.RemoteDisconnected(
                "Remote end closed connection without response"))
        _conn, result = self._chat([dropped, _ok()])
        self.assertEqual(result, "hello")

    def test_persistent_incomplete_read_gives_up(self):
        with self.assertRaises(RuntimeError):
            self._chat([http.client.IncompleteRead(b"", 100)] * 4)
        self.assertEqual(len(_FakeHTTPSConnection.created),
                         freepi.MAX_ATTEMPTS)

    def test_401_raises_at_once_without_retry(self):
        with self.assertRaises(RuntimeError):
            self._chat([_err(401)])
        self.assertEqual(len(_FakeHTTPSConnection.created), 1)
        self.assertEqual(self.sleep.call_count, 0)

    def test_persistent_429_gives_up_after_max_attempts(self):
        with self.assertRaises(RuntimeError):
            self._chat([_err(429)] * 4)
        self.assertEqual(len(_FakeHTTPSConnection.created),
                         freepi.MAX_ATTEMPTS)
        self.assertEqual(self.sleep.call_count,
                         freepi.MAX_ATTEMPTS - 1)

    def test_retry_wait_table(self):
        self.assertEqual(freepi._retry_wait(None, 1), 1.0)
        self.assertEqual(freepi._retry_wait(None, 2), 2.0)
        self.assertEqual(freepi._retry_wait(None, 3), 4.0)
        self.assertEqual(freepi._retry_wait(None, 99), 30.0)
        # A bare headers mapping (what _post_json passes) works
        # the same as an exception carrying .headers.
        self.assertEqual(
            freepi._retry_wait({"Retry-After": "7"}, 1), 7.0)
        self.assertEqual(
            freepi._retry_wait({"Retry-After": "not-a-number"}, 1),
            1.0)
        # A negative Retry-After must not reach time.sleep (it
        # raises ValueError there) — it clamps to an immediate retry.
        self.assertEqual(
            freepi._retry_wait({"Retry-After": "-5"}, 1), 0.0)


class TestChatFull(unittest.TestCase):
    """chat_full returns the reply plus the usage counts the
    driver logs per model call (EVALUATION.md driver emission
    spec). The API returns usage (verified live 2026-11-27);
    when it does not, usage is None, never invented. The served
    ``model`` must name the requested model (or its resolved form):
    a wrong-model serve raises ModelMismatchError
    (freepi-model-id-flake, 2026-12-06), so the fixtures below use
    the requested id, never an arbitrary string."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        token_path = Path(self.tmp.name) / "jwt.txt"
        token_path.write_text("test-token")
        self._patcher = mock.patch.object(freepi, "JWT_PATH", token_path)
        self._patcher.start()
        self.addCleanup(self._patcher.stop)
        self.client = freepi.FreePiClient(model="deepseek-v4.1-flash")

    def _chat_full(self, payload, env=None):
        _FakeHTTPSConnection.reset()
        _FakeHTTPSConnection.next_responses = [
            _FakeHTTPResponse(payload)]
        with mock.patch.dict(
                os.environ, env if env is not None else {},
                clear=True), mock.patch.object(
                    http.client, "HTTPSConnection",
                    _FakeHTTPSConnection):
            res = self.client.chat_full(
                [{"role": "user", "content": "hi"}])
            return (_FakeHTTPSConnection.created[-1], res)

    def test_usage_and_model_kept(self):
        payload = {
            "model": "deepseek-v4.1-flash-1017",
            "choices": [{"message": {"content": "hello"}}],
            "usage": {"prompt_tokens": 37, "completion_tokens": 13,
                      "total_tokens": 50}}
        _conn, res = self._chat_full(payload)
        self.assertEqual(res["content"], "hello")
        self.assertEqual(res["model"], "deepseek-v4.1-flash-1017")
        self.assertEqual(res["usage"]["prompt_tokens"], 37)
        self.assertEqual(res["usage"]["completion_tokens"], 13)
        self.assertEqual(res["temperature"], 0.2)

    def test_missing_usage_is_none(self):
        payload = {"model": "deepseek-v4.1-flash-1017",
                   "choices": [{"message": {"content": "hello"}}]}
        _conn, res = self._chat_full(payload)
        self.assertEqual(res["content"], "hello")
        self.assertIsNone(res["usage"])

    def test_non_dict_usage_is_none(self):
        payload = {"model": "deepseek-v4.1-flash",
                   "choices": [{"message": {"content": "hello"}}],
                   "usage": "not-a-dict"}
        _conn, res = self._chat_full(payload)
        self.assertIsNone(res["usage"])

    def test_chat_still_returns_text_only(self):
        payload = {"model": "deepseek-v4.1-flash",
                   "choices": [{"message": {"content": "hello"}}],
                   "usage": {"prompt_tokens": 1,
                             "completion_tokens": 1}}
        _conn, res = self._chat_full(payload)
        self.assertEqual(res["content"], "hello")


class TestTransport(unittest.TestCase):
    """chat_full goes through http.client, not urllib: no
    ``Connection`` header is sent, and the env proxy is
    honoured exactly as urllib's was."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        token_path = Path(self.tmp.name) / "jwt.txt"
        token_path.write_text("test-token")
        self._patcher = mock.patch.object(freepi, "JWT_PATH", token_path)
        self._patcher.start()
        self.addCleanup(self._patcher.stop)
        self.client = freepi.FreePiClient(model="deepseek-v4.1-flash")

    def _run(self, payload=None, env=None, status=200):
        _FakeHTTPSConnection.reset()
        _FakeHTTPSConnection.next_responses = [
            _FakeHTTPResponse(
                payload or {"choices": [{"message": {
                    "content": "hello"}}]},
                status=status)]
        with mock.patch.dict(
                os.environ, env if env is not None else {},
                clear=True), mock.patch.object(
                    http.client, "HTTPSConnection",
                    _FakeHTTPSConnection):
            result = self.client.chat(
                [{"role": "user", "content": "hi"}])
        return _FakeHTTPSConnection.created[-1], result

    def test_no_connection_close_header_sent(self):
        conn, result = self._run()
        self.assertEqual(result, "hello")
        # The whole point: no Connection header at all.
        # http.client sends keep-alive by default when none is
        # given; urllib forced "Connection: close".
        self.assertFalse(
            any(k.lower() == "connection"
                for k in conn.headers),
            f"Connection header sent: {conn.headers}")
        self.assertEqual(conn.method, "POST")
        self.assertEqual(conn.url, "/v1/chat/completions")
        self.assertEqual(conn.host, "api.freepi.ai")
        self.assertEqual(conn.port, 443)
        self.assertIsNone(conn.tunnel)
        self.assertEqual(conn.headers["content-type"],
                         "application/json")
        self.assertEqual(conn.headers["authorization"],
                         "Bearer test-token")
        self.assertEqual(
            conn.headers["content-length"], str(len(conn.body)))
        self.assertEqual(conn.timeout, 180)
        body = json.loads(conn.body.decode())
        self.assertEqual(body["model"], "deepseek-v4.1-flash")
        self.assertEqual(body["temperature"], 0.2)
        self.assertEqual(body["max_tokens"], 8192)

    def test_large_body_reads_whole(self):
        # The live failure truncated ~10 KB bodies after the
        # first chunk; with keep-alive the read must return the
        # whole body.
        big = "x" * 20000
        _conn, result = self._run(
            {"choices": [{"message": {"content": big}}]})
        self.assertEqual(result, big)

    def test_proxy_tunnel_is_used(self):
        conn, _result = self._run(
            env={"https_proxy": "http://proxy:3128"})
        self.assertEqual(conn.host, "proxy")
        self.assertEqual(conn.port, 3128)
        self.assertEqual(conn.tunnel,
                         ("api.freepi.ai", 443, {}))

    def test_proxy_auth_is_sent(self):
        conn, _result = self._run(
            env={"https_proxy": "http://user:pass@proxy:3128"})
        self.assertEqual(conn.tunnel[2], {
            "Proxy-Authorization":
                "Basic " + base64.b64encode(
                    b"user:pass").decode()})

    def test_no_proxy_bypasses(self):
        conn, _result = self._run(
            env={"https_proxy": "http://proxy:3128",
                 "no_proxy": "api.freepi.ai"})
        self.assertEqual(conn.host, "api.freepi.ai")
        self.assertIsNone(conn.tunnel)

    def test_unsupported_proxy_scheme_raises_at_once(self):
        # An https:// CONNECT proxy cannot be spoken by
        # http.client: a network error, never a silent direct
        # connection, and never retried.
        with self.assertRaisesRegex(RuntimeError, "network error"):
            self._run(env={"https_proxy":
                           "https://proxy:3128"})
        self.assertEqual(len(_FakeHTTPSConnection.created), 0)

    def test_malformed_proxy_port_raises_at_once(self):
        # urlsplit raises ValueError on a non-numeric port:
        # a network error, never retried, never a raw
        # ValueError escaping to the caller.
        with self.assertRaisesRegex(RuntimeError, "network error"):
            self._run(env={"https_proxy":
                           "http://proxy:notaport"})
        self.assertEqual(len(_FakeHTTPSConnection.created), 0)


if __name__ == "__main__":
    unittest.main()
