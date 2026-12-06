"""Offline tests for the Free Pi wrong-model serve (freepi-model-id-flake).

Live grounding (2026-12-06, all from this track's proof dir):
- The m1-driver track's run logs: 4 of 8 tick calls asked for
  ``deepseek-v4.1-flash-1017`` and were served
  ``deepseek/deepseek-v4-flash-0731`` (run 2 tick 1: 8192 completion
  tokens, no text content, response id
  ``gen-1796548983-fLLXqwiXVx04ee6nIs0n``; run 2 tick 2 served the
  correct ``deepseek-v4.1-flash-1017``, 1400 tokens, id
  ``chatcmpl_5de0add32ac6b768637dd56db16034c4``). The run logs do not
  record ``finish_reason``, so the fixtures omit it where it was
  not observed — the check must not need it.
- This track's probe-1 (``proof/freepi-model-id-flake/probe-1.jsonl``):
  17 of 17 completed calls asking for ``deepseek-v4.1-flash-1017``
  were served ``deepseek-v4-flash-0731`` (no vendor prefix on small
  prompts); the alias ``deepseek-v4.1-flash`` resolved to
  ``deepseek-v4.1-flash-1017`` 5 of 5; the streamed first chunk
  carries the served model id; the wrong model spends ~90% of its
  completion tokens on reasoning (18 of 20, 19 of 21, 32 of 32 —
  the last with no text at all).

No network is touched: the http.client connection is faked, same
pattern as tests/test_freepi.py.
"""

import http.client
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import freepi  # noqa: E402
from dfagent_harness.decision_llm import (  # noqa: E402
    ModelCallError, _Provider, _chat_once)
from dfagent_harness.freepi import ModelMismatchError  # noqa: E402

#: Live-observed non-streaming wrong-model response (m1-driver
#: run 2 tick 1, before-run-2.jsonl): asked
#: deepseek-v4.1-flash-1017, served deepseek/deepseek-v4-flash-0731,
#: 8192/8192 completion tokens, no text content.
MISMATCH_PAYLOAD = {
    "model": "deepseek/deepseek-v4-flash-0731",
    "id": "gen-1796548983-fLLXqwiXVx04ee6nIs0n",
    "choices": [{"message": {"content": None}}],
    "usage": {"prompt_tokens": 26517, "completion_tokens": 8192,
              "total_tokens": 34709},
}

#: Live-observed correct response (m1-driver run 2 tick 2). The
#: reply text is the standard valid driver JSON (the run log
#: records tokens, not text); the load-bearing values are
#: model / id / usage. finish_reason omitted (not recorded).
CORRECT_PAYLOAD = {
    "model": "deepseek-v4.1-flash-1017",
    "id": "chatcmpl_5de0add32ac6b768637dd56db16034c4",
    "choices": [{"message": {"content":
                             '{"reasoning": "brew", "actions": []}'}}],
    "usage": {"prompt_tokens": 26369, "completion_tokens": 1400,
              "total_tokens": 27769,
              "prompt_tokens_details": {"cached_tokens": 12800}},
}


def _sse_chunk(model, content=None, finish=None, usage=None,
               response_id="chatcmpl-d6ab9670-cfed-9ec4-8f93-6bbc09b6686e"):
    """One SSE data line in the standard OpenAI chunk shape. The
    model id and usage numbers are the probe-1 live values (rate
    call 1 / stream-full); the chunk framing is the standard
    shape, not a verbatim capture (the probe recorded the parsed
    first-chunk model, not raw lines)."""
    choices = [{"index": 0, "delta": {}, "finish_reason": finish}]
    if content is not None:
        choices[0]["delta"] = {"content": content}
    event = {"id": response_id, "object": "chat.completion.chunk",
             "created": 1796556000, "model": model,
             "choices": choices}
    if usage is not None:
        event["usage"] = usage
        event["choices"] = []
    return ("data: " + json.dumps(event) + "\n").encode()


#: Correct streamed call, assembled from probe-1's alias-call
#: values (prompt 41, completion 17, reasoning 14) in SSE form.
CORRECT_STREAM_LINES = [
    _sse_chunk("deepseek-v4.1-flash-1017",
               response_id="chatcmpl_c3347377d75d09720c50729c6d0f01f3"),
    _sse_chunk("deepseek-v4.1-flash-1017", content="OK",
               finish="stop",
               response_id="chatcmpl_c3347377d75d09720c50729c6d0f01f3"),
    _sse_chunk("deepseek-v4.1-flash-1017",
               usage={"prompt_tokens": 41, "completion_tokens": 17,
                      "total_tokens": 58,
                      "completion_tokens_details":
                          {"reasoning_tokens": 14}},
               response_id="chatcmpl_c3347377d75d09720c50729c6d0f01f3"),
    b"data: [DONE]\n",
]

#: Wrong-model streamed call (probe-1 stream-full: first chunk
#: model deepseek-v4-flash-0731, content "OK", usage 94/21/19).
#: The first line alone must abort the call.
MISMATCH_STREAM_LINES = [
    _sse_chunk("deepseek-v4-flash-0731"),
    _sse_chunk("deepseek-v4-flash-0731", content="OK"),
    _sse_chunk("deepseek-v4-flash-0731",
               usage={"prompt_tokens": 94, "completion_tokens": 21,
                      "total_tokens": 115,
                      "completion_tokens_details":
                          {"reasoning_tokens": 19}}),
    b"data: [DONE]\n",
]


class _FakeStreamResponse:
    """Minimal http.client response serving canned SSE lines."""

    def __init__(self, lines, status=200, body=b""):
        self._lines = list(lines)
        self.status = status
        self.msg = {}
        self._body = body
        self.lines_read = 0

    def readline(self):
        self.lines_read += 1
        if not self._lines:
            return b""
        return self._lines.pop(0)

    def read(self):
        return self._body


class _FakeStreamConnection:
    """Stand-in for http.client.HTTPSConnection for streamed
    calls: records the request and returns canned responses in
    order. Class-level ``next_responses`` / ``next_error``
    configure the next connection(s); ``created`` holds every
    instance; ``closed`` counts close() calls."""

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
        self.closed = 0
        type(self).created.append(self)

    def set_tunnel(self, host, port, headers=None):
        self.tunnel = (host, port, headers or {})

    def putrequest(self, method, url, **kw):
        self.method = method
        self.url = url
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
        self.closed += 1


class _FakeHTTPResponse:
    """Minimal http.client response returning canned JSON."""

    def __init__(self, payload, status=200, headers=None):
        if isinstance(payload, dict):
            payload = json.dumps(payload).encode()
        self._payload = payload
        self.status = status
        self.msg = dict(headers or {})

    def read(self):
        return self._payload


class _FakeHTTPSConnection:
    """Stand-in for http.client.HTTPSConnection (non-streaming),
    mirroring tests/test_freepi.py's fake."""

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


class _ClientBase(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        token_path = Path(self.tmp.name) / "jwt.txt"
        token_path.write_text("test-token")
        self._patcher = mock.patch.object(freepi, "JWT_PATH",
                                          token_path)
        self._patcher.start()
        self.addCleanup(self._patcher.stop)
        # No real sleeping in tests.
        self.sleep_patcher = mock.patch.object(freepi.time, "sleep")
        self.sleep = self.sleep_patcher.start()
        self.addCleanup(self.sleep_patcher.stop)

    def _client(self, model="deepseek-v4.1-flash-1017"):
        return freepi.FreePiClient(model=model)


class TestServedModelAcceptance(_ClientBase):
    def test_exact_match_accepted(self):
        self.assertTrue(freepi.served_model_acceptable(
            "deepseek-v4.1-flash-1017", "deepseek-v4.1-flash-1017"))

    def test_vendor_prefix_is_routing_not_a_different_model(self):
        # Live 2026-12-06: the same backend id arrives with and
        # without the deepseek/ prefix.
        self.assertTrue(freepi.served_model_acceptable(
            "deepseek-v4-flash-0731",
            "deepseek/deepseek-v4-flash-0731"))
        self.assertEqual(
            freepi.normalize_served_model(
                "deepseek/deepseek-v4-flash-0731"),
            "deepseek-v4-flash-0731")

    def test_wrong_model_rejected(self):
        self.assertFalse(freepi.served_model_acceptable(
            "deepseek-v4.1-flash-1017",
            "deepseek/deepseek-v4-flash-0731"))
        self.assertFalse(freepi.served_model_acceptable(
            "deepseek-v4.1-flash-1017", "deepseek-v4-flash-0731"))

    def test_alias_resolves_to_dated_id(self):
        # Verified live 2026-11-26 and again 5/5 in probe-1.
        self.assertTrue(freepi.served_model_acceptable(
            "deepseek-v4.1-flash", "deepseek-v4.1-flash-1017"))
        self.assertTrue(freepi.served_model_acceptable(
            "deepseek-v4.1-flash", "deepseek-v4.1-flash"))
        # Either direction: the dated id asked, the alias served
        # back names the same model.
        self.assertTrue(freepi.served_model_acceptable(
            "deepseek-v4.1-flash-1017", "deepseek-v4.1-flash"))

    def test_second_known_pair_resolves(self):
        self.assertTrue(freepi.served_model_acceptable(
            "deepseek-v4-flash", "deepseek-v4-flash-0731"))

    def test_unknown_id_accepts_only_itself(self):
        self.assertTrue(freepi.served_model_acceptable(
            "particle", "particle"))
        self.assertFalse(freepi.served_model_acceptable(
            "particle", "deepseek-v4-flash-0731"))

    def test_missing_model_field_is_unverifiable_not_a_mismatch(self):
        self.assertTrue(freepi.served_model_acceptable(
            "deepseek-v4.1-flash-1017", None))
        self.assertTrue(freepi.served_model_acceptable(
            "deepseek-v4.1-flash-1017", ""))
        self.assertIsNone(freepi.normalize_served_model(None))
        self.assertIsNone(freepi.normalize_served_model(123))


class TestChatFullMismatch(_ClientBase):
    def _chat_full(self, payload, model="deepseek-v4.1-flash-1017"):
        client = self._client(model)
        _FakeHTTPSConnection.reset()
        _FakeHTTPSConnection.next_responses = [
            _FakeHTTPResponse(payload)]
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(http.client, "HTTPSConnection",
                                  _FakeHTTPSConnection):
            return client.chat_full(
                [{"role": "user", "content": "hi"}])

    def test_mismatch_raises_distinct_error_with_live_values(self):
        with self.assertRaises(ModelMismatchError) as ctx:
            self._chat_full(MISMATCH_PAYLOAD)
        exc = ctx.exception
        self.assertEqual(exc.requested, "deepseek-v4.1-flash-1017")
        self.assertEqual(exc.served, "deepseek-v4-flash-0731")
        self.assertEqual(exc.response_id,
                         "gen-1796548983-fLLXqwiXVx04ee6nIs0n")
        self.assertEqual(exc.completion_tokens, 8192)
        self.assertTrue(str(exc).startswith("model_mismatch:"))

    def test_mismatch_is_not_retried(self):
        # A wrong-model serve is not transient: exactly one
        # connection, no sleep, no second attempt that would burn
        # another full completion budget.
        with self.assertRaises(ModelMismatchError):
            self._chat_full(MISMATCH_PAYLOAD)
        self.assertEqual(len(_FakeHTTPSConnection.created), 1)
        self.assertEqual(self.sleep.call_count, 0)

    def test_correct_call_returns_live_values(self):
        res = self._chat_full(CORRECT_PAYLOAD)
        self.assertEqual(res["model"], "deepseek-v4.1-flash-1017")
        self.assertEqual(
            res["id"], "chatcmpl_5de0add32ac6b768637dd56db16034c4")
        self.assertEqual(res["usage"]["completion_tokens"], 1400)
        self.assertIsNone(res["finish_reason"])

    def test_finish_reason_is_captured_when_present(self):
        payload = dict(CORRECT_PAYLOAD)
        payload["choices"] = [{
            "message": {"content": "hello"},
            "finish_reason": "length"}]
        res = self._chat_full(payload)
        self.assertEqual(res["finish_reason"], "length")

    def test_alias_request_accepts_dated_serve(self):
        res = self._chat_full(CORRECT_PAYLOAD,
                              model="deepseek-v4.1-flash")
        self.assertEqual(res["model"], "deepseek-v4.1-flash-1017")

    def test_missing_model_field_passes_through(self):
        payload = {"choices": [{"message": {"content": "hello"}}]}
        res = self._chat_full(payload)
        self.assertEqual(res["content"], "hello")
        self.assertIsNone(res["model"])


class TestChatFullStreaming(_ClientBase):
    def _chat_stream(self, responses, model="deepseek-v4.1-flash-1017"):
        client = self._client(model)
        _FakeStreamConnection.reset()
        _FakeStreamConnection.next_responses = list(responses)
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(http.client, "HTTPSConnection",
                                  _FakeStreamConnection):
            return client.chat_full(
                [{"role": "user", "content": "hi"}], stream=True)

    def test_correct_stream_assembles_live_values(self):
        res = self._chat_stream(
            [_FakeStreamResponse(list(CORRECT_STREAM_LINES))])
        self.assertEqual(res["content"], "OK")
        self.assertEqual(res["model"], "deepseek-v4.1-flash-1017")
        self.assertEqual(
            res["id"], "chatcmpl_c3347377d75d09720c50729c6d0f01f3")
        self.assertEqual(res["usage"]["completion_tokens"], 17)
        self.assertEqual(res["finish_reason"], "stop")
        conn = _FakeStreamConnection.created[-1]
        body = json.loads(conn.body.decode())
        self.assertTrue(body["stream"])
        self.assertEqual(body["stream_options"],
                         {"include_usage": True})
        self.assertFalse(any(k.lower() == "connection"
                             for k in conn.headers))

    def test_mismatch_aborts_on_first_chunk(self):
        resp = _FakeStreamResponse(list(MISMATCH_STREAM_LINES))
        with self.assertRaises(ModelMismatchError) as ctx:
            self._chat_stream([resp])
        exc = ctx.exception
        self.assertEqual(exc.served, "deepseek-v4-flash-0731")
        self.assertEqual(exc.requested, "deepseek-v4.1-flash-1017")
        # Fast fail: only the first chunk was read, and the
        # connection was closed at once.
        self.assertEqual(resp.lines_read, 1)
        conn = _FakeStreamConnection.created[-1]
        self.assertEqual(conn.closed, 1)
        # Never retried: one connection, no sleep.
        self.assertEqual(len(_FakeStreamConnection.created), 1)
        self.assertEqual(self.sleep.call_count, 0)

    def test_stream_retryable_status_then_success(self):
        err = _FakeStreamResponse([], status=429,
                                  body=b"rate limited")
        ok = _FakeStreamResponse(list(CORRECT_STREAM_LINES))
        res = self._chat_stream([err, ok])
        self.assertEqual(res["content"], "OK")
        self.assertEqual(len(_FakeStreamConnection.created), 2)
        self.assertEqual(self.sleep.call_count, 1)

    def test_stream_network_error_retries_then_gives_up(self):
        with self.assertRaises(RuntimeError):
            self._chat_stream(
                [http.client.IncompleteRead(b"", 100)] * 4)
        self.assertEqual(len(_FakeStreamConnection.created),
                         freepi.MAX_ATTEMPTS)

    def test_stream_no_content_deltas_returns_none(self):
        lines = [_sse_chunk("deepseek-v4.1-flash-1017",
                            finish="stop"),
                 b"data: [DONE]\n"]
        res = self._chat_stream([_FakeStreamResponse(lines)])
        self.assertIsNone(res["content"])
        self.assertEqual(res["finish_reason"], "stop")


class TestChatOnceMismatch(unittest.TestCase):
    """decision_llm._chat_once: the live decider's Free Pi leg."""

    def _chat_once(self, provider, payload, status=200):
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(http.client, "HTTPSConnection",
                                  _FakeHTTPSConnection):
            _FakeHTTPSConnection.reset()
            _FakeHTTPSConnection.next_responses = [
                _FakeHTTPResponse(payload, status=status)]
            return _chat_once(
                provider, [{"role": "user", "content": "hi"}], 60)

    def _provider(self, name, model):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        key = Path(tmp.name) / "key.txt"
        key.write_text("test-key")
        return _Provider(name, model, "https://api.freepi.ai", key,
                         None, f"llm:{model}")

    def test_freepi_mismatch_raises_model_mismatch(self):
        provider = self._provider("freepi",
                                  "deepseek-v4.1-flash-1017")
        with self.assertRaises(ModelCallError) as ctx:
            self._chat_once(provider, MISMATCH_PAYLOAD)
        exc = ctx.exception
        self.assertEqual(exc.error_class, "model_mismatch")
        self.assertEqual(exc.breaker, "model")
        self.assertIn("deepseek-v4.1-flash-1017", exc.detail)
        self.assertIn("deepseek/deepseek-v4-flash-0731",
                      exc.detail)
        self.assertIn("gen-1796548983-fLLXqwiXVx04ee6nIs0n",
                      exc.detail)

    def test_freepi_correct_call_returns_text_and_id(self):
        provider = self._provider("freepi",
                                  "deepseek-v4.1-flash-1017")
        text, response_id = self._chat_once(provider,
                                            CORRECT_PAYLOAD)
        self.assertEqual(
            text, '{"reasoning": "brew", "actions": []}')
        self.assertEqual(
            response_id,
            "chatcmpl_5de0add32ac6b768637dd56db16034c4")

    def test_freepi_missing_model_field_does_not_raise(self):
        provider = self._provider("freepi",
                                  "deepseek-v4.1-flash-1017")
        payload = {"choices": [{"message": {"content": "hello"}}]}
        text, _ = self._chat_once(provider, payload)
        self.assertEqual(text, "hello")

    def test_freeinference_leg_never_fails_on_mismatch(self):
        # The FreeInference leg's served-id shape is unverified
        # (scratch must not use the live key), so a different
        # served id there is logged by the caller, never failed
        # here. Pin that scope: only the freepi leg raises.
        provider = self._provider("freeinference",
                                  "deepseek-v4-flash")
        payload = {"model": "some-other-model",
                   "id": "resp-1",
                   "choices": [{"message": {"content": "hello"}}]}
        text, _ = self._chat_once(provider, payload)
        self.assertEqual(text, "hello")


if __name__ == "__main__":
    unittest.main()
