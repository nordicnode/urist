"""Offline tests for the FreeInference client (freeinference.py).

Mirrors test_freepi.py: same chat/chat_full interface and the same
retry policy (imported from freepi), plus the one thing Free Pi
cannot do — a real GET /v1/models. No network is touched: the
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

from dfagent_harness import freeinference  # noqa: E402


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
    in order. Class-level ``next_responses`` configures the
    next connection(s); ``created`` holds every instance."""

    created: list = []
    next_responses: list = []

    @classmethod
    def reset(cls):
        cls.created = []
        cls.next_responses = []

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


class TestFreeInferenceChat(unittest.TestCase):
    def setUp(self):
        # The client reads the API key at construction; point it
        # at a temp file so no real credential is needed.
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        key_path = Path(self.tmp.name) / "api_key.txt"
        key_path.write_text("test-key")
        self._patcher = mock.patch.object(
            freeinference, "API_KEY_PATH", key_path)
        self._patcher.start()
        self.addCleanup(self._patcher.stop)
        # No real sleeping in tests.
        self.sleep_patcher = mock.patch.object(
            freeinference.time, "sleep")
        self.sleep = self.sleep_patcher.start()
        self.addCleanup(self.sleep_patcher.stop)
        self.client = freeinference.FreeInferenceClient()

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

    def test_default_model_is_qwen(self):
        self.assertEqual(self.client.model, "qwen3.6-35b")
        self.assertEqual(self.client.base,
                         "https://freeinference.org")

    def test_posts_to_freeinference_with_bearer_key(self):
        conn, result = self._chat([_ok()])
        self.assertEqual(result, "hello")
        self.assertEqual(conn.method, "POST")
        self.assertEqual(conn.url, "/v1/chat/completions")
        self.assertEqual(conn.host, "freeinference.org")
        self.assertEqual(conn.port, 443)
        self.assertIsNone(conn.tunnel)
        self.assertEqual(conn.headers["authorization"],
                         "Bearer test-key")
        # Cloudflare 1010 blocks urllib's default UA (verified
        # live 2026-11-28): the client must send its own UA.
        self.assertEqual(conn.headers["user-agent"],
                         freeinference.USER_AGENT)
        self.assertNotIn("Python-urllib",
                         conn.headers["user-agent"])
        # The urllib flaw (2026-12-03): no Connection header.
        self.assertFalse(
            any(k.lower() == "connection"
                for k in conn.headers),
            f"Connection header sent: {conn.headers}")
        self.assertEqual(
            conn.headers["content-length"], str(len(conn.body)))
        self.assertEqual(conn.timeout, 180)
        body = json.loads(conn.body.decode())
        self.assertEqual(body["model"], "qwen3.6-35b")
        self.assertEqual(body["temperature"], 0.2)
        self.assertEqual(body["max_tokens"], 8192)

    def test_large_body_reads_whole(self):
        # The live failure truncated ~10 KB bodies after the
        # first chunk; with keep-alive the read must return the
        # whole body.
        big = "x" * 20000
        _conn, result = self._chat([_FakeHTTPResponse(
            {"choices": [{"message": {"content": big}}]})])
        self.assertEqual(result, big)

    def test_proxy_tunnel_is_used(self):
        conn, _result = self._chat(
            [_ok()], env={"https_proxy": "http://proxy:3128"})
        self.assertEqual(conn.host, "proxy")
        self.assertEqual(conn.port, 3128)
        self.assertEqual(conn.tunnel,
                         ("freeinference.org", 443, {}))

    def test_proxy_auth_is_sent(self):
        conn, _result = self._chat(
            [_ok()],
            env={"https_proxy": "http://user:pass@proxy:3128"})
        self.assertEqual(conn.tunnel[2], {
            "Proxy-Authorization":
                "Basic " + base64.b64encode(
                    b"user:pass").decode()})

    def test_no_proxy_bypasses(self):
        conn, _result = self._chat(
            [_ok()],
            env={"https_proxy": "http://proxy:3128",
                 "no_proxy": "freeinference.org"})
        self.assertEqual(conn.host, "freeinference.org")
        self.assertIsNone(conn.tunnel)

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

    def test_incomplete_read_retries(self):
        # IncompleteRead comes from resp.read() — transient,
        # same retry policy as a network failure.
        flaky = _FakeHTTPResponse(
            {}, read_error=http.client.IncompleteRead(b"", 100))
        _conn, result = self._chat([flaky, _ok()])
        self.assertEqual(result, "hello")
        self.assertEqual(len(_FakeHTTPSConnection.created), 2)

    def test_network_error_retries(self):
        # http.client raises OSError bare (urllib used to wrap
        # it in URLError).
        _conn, result = self._chat(
            [OSError("connection reset"), _ok()])
        self.assertEqual(result, "hello")

    def test_401_raises_at_once_without_retry(self):
        with self.assertRaises(RuntimeError):
            self._chat([_err(401)])
        self.assertEqual(len(_FakeHTTPSConnection.created), 1)
        self.assertEqual(self.sleep.call_count, 0)

    def test_persistent_429_gives_up_after_max_attempts(self):
        with self.assertRaises(RuntimeError):
            self._chat([_err(429)] * 4)
        self.assertEqual(len(_FakeHTTPSConnection.created),
                         freeinference.MAX_ATTEMPTS)

    def test_chat_full_keeps_usage_and_model(self):
        payload = {
            "model": "glm-5.3-flash",
            "choices": [{"message": {"content": "hello"}}],
            "usage": {"prompt_tokens": 37, "completion_tokens": 13,
                      "total_tokens": 50}}
        _FakeHTTPSConnection.reset()
        _FakeHTTPSConnection.next_responses = [
            _FakeHTTPResponse(payload)]
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(http.client, "HTTPSConnection",
                                  _FakeHTTPSConnection):
            res = self.client.chat_full(
                [{"role": "user", "content": "hi"}])
        self.assertEqual(res["content"], "hello")
        self.assertEqual(res["model"], "glm-5.3-flash")
        self.assertEqual(res["usage"]["prompt_tokens"], 37)
        self.assertEqual(res["temperature"], 0.2)

    def test_missing_usage_is_none(self):
        payload = {"model": "glm-5.3-flash",
                   "choices": [{"message": {"content": "hello"}}]}
        _FakeHTTPSConnection.reset()
        _FakeHTTPSConnection.next_responses = [
            _FakeHTTPResponse(payload)]
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(http.client, "HTTPSConnection",
                                  _FakeHTTPSConnection):
            res = self.client.chat_full(
                [{"role": "user", "content": "hi"}])
        self.assertIsNone(res["usage"])

    def test_non_dict_usage_is_none(self):
        payload = {"model": "glm-5.3-flash",
                   "choices": [{"message": {"content": "hello"}}],
                   "usage": "not-a-dict"}
        _FakeHTTPSConnection.reset()
        _FakeHTTPSConnection.next_responses = [
            _FakeHTTPResponse(payload)]
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(http.client, "HTTPSConnection",
                                  _FakeHTTPSConnection):
            res = self.client.chat_full(
                [{"role": "user", "content": "hi"}])
        self.assertIsNone(res["usage"])

    def test_no_choices_raises(self):
        payload = {"model": "glm-5.3-flash", "choices": []}
        with self.assertRaises(RuntimeError):
            self._chat([_FakeHTTPResponse(payload)])


class TestListModels(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        key_path = Path(self.tmp.name) / "api_key.txt"
        key_path.write_text("test-key")
        self._patcher = mock.patch.object(
            freeinference, "API_KEY_PATH", key_path)
        self._patcher.start()
        self.addCleanup(self._patcher.stop)
        self.client = freeinference.FreeInferenceClient()

    def _list_models(self, responses, env=None):
        _FakeHTTPSConnection.reset()
        _FakeHTTPSConnection.next_responses = list(responses)
        with mock.patch.dict(
                os.environ, env if env is not None else {},
                clear=True), mock.patch.object(
                    http.client, "HTTPSConnection",
                    _FakeHTTPSConnection):
            result = self.client.list_models()
        return _FakeHTTPSConnection.created[-1], result

    def test_parses_model_ids(self):
        payload = {"object": "list", "data": [
            {"id": "glm-5.3-flash", "object": "model"},
            {"id": "deepseek-v4-flash", "object": "model"},
            {"id": "qwen3.6-35b", "object": "model"}]}
        conn, result = self._list_models([_FakeHTTPResponse(payload)])
        self.assertEqual(
            result,
            ["glm-5.3-flash", "deepseek-v4-flash",
             "qwen3.6-35b"])
        self.assertEqual(conn.method, "GET")
        self.assertEqual(conn.url, "/v1/models")
        self.assertIsNone(conn.body)
        self.assertEqual(conn.headers["authorization"],
                         "Bearer test-key")
        self.assertEqual(conn.headers["user-agent"],
                         freeinference.USER_AGENT)
        self.assertFalse(
            any(k.lower() == "connection"
                for k in conn.headers))

    def test_non_list_data_raises(self):
        payload = {"object": "list", "data": "not-a-list"}
        with self.assertRaises(RuntimeError):
            self._list_models([_FakeHTTPResponse(payload)])

    def test_404_raises_at_once_without_retry(self):
        with self.assertRaises(RuntimeError):
            self._list_models([_err(404)])
        self.assertEqual(len(_FakeHTTPSConnection.created), 1)

    def test_429_retries(self):
        payload = {"object": "list", "data": [
            {"id": "qwen3.6-35b", "object": "model"}]}
        with mock.patch.object(
                freeinference.time, "sleep"):
            _conn, result = self._list_models(
                [_err(429), _FakeHTTPResponse(payload)])
        self.assertEqual(result, ["qwen3.6-35b"])
        self.assertEqual(len(_FakeHTTPSConnection.created), 2)


class TestCost(unittest.TestCase):
    def test_qwen_no_cache(self):
        # 10,000 in + 500 out, nothing cached.
        self.assertAlmostEqual(
            freeinference.cost_usd("qwen3.6-35b", 10000, 500),
            (10000 * 0.08 + 500 * 0.28) / 1_000_000, places=7)

    def test_qwen_with_cache_matches_dashboard(self):
        # The comparison-day call (2026-11-28): 8,159 prompt,
        # 5,400 cached, 107 out — the dashboard priced it $0.0003.
        self.assertAlmostEqual(
            freeinference.cost_usd("qwen3.6-35b", 8159, 107, 5400),
            0.0003, places=4)

    def test_deepseek_with_cache(self):
        self.assertAlmostEqual(
            freeinference.cost_usd("deepseek-v4-flash", 10000, 500,
                                   4000),
            (6000 * 0.44 + 4000 * 0.014 + 500 * 1.32) / 1_000_000,
            places=7)

    def test_glm_with_cache(self):
        # glm-5.3-flash joined the key 2026-12-03 (rates: input
        # $0.30, output $1.00, cache hit $0.06, cache write
        # $0.30): 10,000 in, 4,000 cached, 500 out. No verified
        # write count, so every uncached prompt token is
        # assumed written — an upper bound, never understated.
        self.assertAlmostEqual(
            freeinference.cost_usd("glm-5.3-flash", 10000, 500,
                                   4000),
            (6000 * 0.30 + 4000 * 0.06 + 6000 * 0.30
             + 500 * 1.00) / 1_000_000,
            places=7)

    def test_qwen4_registered_with_rates(self):
        # qwen4-35b-a3b (joined 2026-12-11 as the decider fallback
        # leg, promoted to primary later that day):
        # input $0.08, output $0.28, cache hit $0.02, cache
        # write $0.02 per million tokens.
        self.assertIn("qwen4-35b-a3b",
                      freeinference.FREEINFERENCE_MODEL_IDS)
        self.assertEqual(
            freeinference.RATES["qwen4-35b-a3b"],
            {"prompt": 0.08, "cache_read": 0.02,
             "cache_write": 0.02, "completion": 0.28})

    def test_qwen4_unknown_write_count_is_upper_bound(self):
        # 10,000 in, 4,000 cached, 500 out, write count
        # unverified: the 6,000 uncached tokens are assumed
        # written at $0.02/M on top of the prompt rate.
        self.assertAlmostEqual(
            freeinference.cost_usd("qwen4-35b-a3b", 10000, 500,
                                   4000),
            (6000 * 0.08 + 4000 * 0.02 + 6000 * 0.02
             + 500 * 0.28) / 1_000_000,
            places=7)

    def test_qwen4_explicit_write_count_is_exact_term(self):
        self.assertAlmostEqual(
            freeinference.cost_usd("qwen4-35b-a3b", 10000, 500,
                                   4000, cache_write_tokens=1000),
            (6000 * 0.08 + 4000 * 0.02 + 1000 * 0.02
             + 500 * 0.28) / 1_000_000,
            places=7)
        # A verified zero writes nothing.
        self.assertAlmostEqual(
            freeinference.cost_usd("qwen4-35b-a3b", 10000, 500,
                                   4000, cache_write_tokens=0),
            (6000 * 0.08 + 4000 * 0.02
             + 500 * 0.28) / 1_000_000,
            places=7)

    def test_malformed_write_count_falls_back_to_upper_bound(self):
        # Malformed-input table for the write count: bool,
        # float, string, negative — none is a count, so the
        # conservative assumption applies, never a coerced 0/1.
        upper = freeinference.cost_usd("qwen4-35b-a3b", 10000,
                                       500, 4000)
        for bad in (True, 1.5, "1000", -1):
            with self.subTest(bad=bad):
                self.assertAlmostEqual(
                    freeinference.cost_usd(
                        "qwen4-35b-a3b", 10000, 500, 4000,
                        cache_write_tokens=bad),
                    upper, places=7)

    def test_write_count_over_prompt_clamps(self):
        self.assertAlmostEqual(
            freeinference.cost_usd("qwen4-35b-a3b", 100, 10, 0,
                                   cache_write_tokens=500),
            freeinference.cost_usd("qwen4-35b-a3b", 100, 10, 0,
                                   cache_write_tokens=100),
            places=7)

    def test_total_qwen4_without_write_count_not_exact(self):
        recs = [{"model": "qwen4-35b-a3b", "prompt_tokens": 1000,
                 "completion_tokens": 100, "cached_tokens": 400}]
        total, exact = freeinference.total_cost_usd(recs)
        self.assertFalse(exact)
        self.assertAlmostEqual(
            total,
            freeinference.cost_usd("qwen4-35b-a3b", 1000, 100,
                                   400),
            places=7)
        recs[0]["cache_write_tokens"] = 600
        total, exact = freeinference.total_cost_usd(recs)
        self.assertTrue(exact)

    def test_unknown_model_is_none(self):
        self.assertIsNone(
            freeinference.cost_usd("not-a-model", 100, 10))
        self.assertIsNone(freeinference.cost_usd(None, 100, 10))

    def test_missing_or_bad_tokens_is_none(self):
        self.assertIsNone(
            freeinference.cost_usd("qwen3.6-35b", None, 10))
        self.assertIsNone(
            freeinference.cost_usd("qwen3.6-35b", 100, None))
        self.assertIsNone(
            freeinference.cost_usd("qwen3.6-35b", "100", 10))
        self.assertIsNone(
            freeinference.cost_usd("qwen3.6-35b", 100, 10.5))
        self.assertIsNone(
            freeinference.cost_usd("qwen3.6-35b", -1, 10))

    def test_cached_over_prompt_clamps(self):
        # Cached cannot exceed the prompt: clamp, never a
        # negative uncached term.
        self.assertAlmostEqual(
            freeinference.cost_usd("qwen3.6-35b", 100, 10, 200),
            freeinference.cost_usd("qwen3.6-35b", 100, 10, 100))

    def test_total_sums_and_exact_flag(self):
        recs = [{"model": "qwen3.6-35b", "prompt_tokens": 1000,
                 "completion_tokens": 100, "cached_tokens": 400},
                {"model": "qwen3.6-35b", "prompt_tokens": 2000,
                 "completion_tokens": 200, "cached_tokens": 0}]
        total, exact = freeinference.total_cost_usd(recs)
        # (600*0.08 + 400*0.01 + 100*0.28) + (2000*0.08 + 200*0.28)
        # = 80 + 216 micro-dollars.
        self.assertAlmostEqual(total, 0.000296, places=7)
        self.assertTrue(exact)

    def test_total_without_cached_tokens_is_upper_bound(self):
        recs = [{"model": "qwen3.6-35b", "prompt_tokens": 1000,
                 "completion_tokens": 100}]
        total, exact = freeinference.total_cost_usd(recs)
        self.assertAlmostEqual(
            total, freeinference.cost_usd("qwen3.6-35b", 1000, 100))
        self.assertFalse(exact)

    def test_total_unknown_model_or_no_records_is_none(self):
        self.assertEqual(freeinference.total_cost_usd([]),
                         (None, True))
        recs = [{"model": "not-a-model", "prompt_tokens": 100,
                 "completion_tokens": 10, "cached_tokens": 0}]
        self.assertEqual(freeinference.total_cost_usd(recs),
                         (None, True))
        recs = [{"model": "qwen3.6-35b", "prompt_tokens": None,
                 "completion_tokens": 10, "cached_tokens": 0}]
        self.assertEqual(freeinference.total_cost_usd(recs),
                         (None, True))


class TestMissingKey(unittest.TestCase):
    def test_no_key_file_raises_at_construction(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "no-such-key.txt"
            with mock.patch.object(freeinference, "API_KEY_PATH",
                                  missing):
                with self.assertRaises(FileNotFoundError):
                    freeinference.FreeInferenceClient()


if __name__ == "__main__":
    unittest.main()
