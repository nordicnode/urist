"""Offline tests for the FreeInference client (freeinference.py).

Mirrors test_freepi.py: same chat/chat_full interface and the same
retry policy (imported from freepi), plus the one thing Free Pi
cannot do — a real GET /v1/models. No network is touched: urlopen
is mocked, and the client reads its key from a temp file.
"""

import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import freeinference  # noqa: E402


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


def _http_error(code, url="https://freeinference.org/v1/chat/completions",
                headers=None):
    return urllib.error.HTTPError(
        url, code, "error", headers or {}, io.BytesIO(b"detail"))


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

    def _chat(self):
        return self.client.chat([{"role": "user", "content": "hi"}])

    def test_default_model_is_qwen(self):
        self.assertEqual(self.client.model, "qwen3.6-35b")
        self.assertEqual(self.client.base,
                         "https://freeinference.org")

    def test_posts_to_freeinference_with_bearer_key(self):
        ok = _Resp({"choices": [{"message": {"content": "hello"}}]})
        with mock.patch.object(
                freeinference.urllib.request, "urlopen",
                return_value=ok) as urlopen:
            self.assertEqual(self._chat(), "hello")
        req = urlopen.call_args.args[0]
        self.assertEqual(
            req.full_url,
            "https://freeinference.org/v1/chat/completions")
        self.assertEqual(req.get_header("Authorization"),
                         "Bearer test-key")
        # Cloudflare 1010 blocks urllib's default UA (verified
        # live 2026-11-28): the client must send its own UA.
        self.assertEqual(req.get_header("User-agent"),
                         freeinference.USER_AGENT)
        self.assertNotIn("Python-urllib",
                         req.get_header("User-agent"))
        body = json.loads(req.data.decode())
        self.assertEqual(body["model"], "qwen3.6-35b")
        self.assertEqual(body["temperature"], 0.2)

    def test_429_then_success(self):
        ok = _Resp({"choices": [{"message": {"content": "hello"}}]})
        with mock.patch.object(
                freeinference.urllib.request, "urlopen",
                side_effect=[_http_error(429), ok]) as urlopen:
            self.assertEqual(self._chat(), "hello")
        self.assertEqual(urlopen.call_count, 2)
        self.assertEqual(self.sleep.call_count, 1)

    def test_401_raises_at_once_without_retry(self):
        with mock.patch.object(
                freeinference.urllib.request, "urlopen",
                side_effect=_http_error(401)) as urlopen:
            with self.assertRaises(RuntimeError):
                self._chat()
        self.assertEqual(urlopen.call_count, 1)
        self.assertEqual(self.sleep.call_count, 0)

    def test_persistent_429_gives_up_after_max_attempts(self):
        with mock.patch.object(
                freeinference.urllib.request, "urlopen",
                side_effect=_http_error(429)) as urlopen:
            with self.assertRaises(RuntimeError):
                self._chat()
        self.assertEqual(urlopen.call_count,
                         freeinference.MAX_ATTEMPTS)

    def test_chat_full_keeps_usage_and_model(self):
        payload = {
            "model": "glm-5.3-flash",
            "choices": [{"message": {"content": "hello"}}],
            "usage": {"prompt_tokens": 37, "completion_tokens": 13,
                      "total_tokens": 50}}
        with mock.patch.object(
                freeinference.urllib.request, "urlopen",
                return_value=_Resp(payload)):
            res = self.client.chat_full(
                [{"role": "user", "content": "hi"}])
        self.assertEqual(res["content"], "hello")
        self.assertEqual(res["model"], "glm-5.3-flash")
        self.assertEqual(res["usage"]["prompt_tokens"], 37)
        self.assertEqual(res["temperature"], 0.2)

    def test_missing_usage_is_none(self):
        payload = {"model": "glm-5.3-flash",
                   "choices": [{"message": {"content": "hello"}}]}
        with mock.patch.object(
                freeinference.urllib.request, "urlopen",
                return_value=_Resp(payload)):
            res = self.client.chat_full(
                [{"role": "user", "content": "hi"}])
        self.assertIsNone(res["usage"])

    def test_non_dict_usage_is_none(self):
        payload = {"model": "glm-5.3-flash",
                   "choices": [{"message": {"content": "hello"}}],
                   "usage": "not-a-dict"}
        with mock.patch.object(
                freeinference.urllib.request, "urlopen",
                return_value=_Resp(payload)):
            res = self.client.chat_full(
                [{"role": "user", "content": "hi"}])
        self.assertIsNone(res["usage"])

    def test_no_choices_raises(self):
        payload = {"model": "glm-5.3-flash", "choices": []}
        with mock.patch.object(
                freeinference.urllib.request, "urlopen",
                return_value=_Resp(payload)):
            with self.assertRaises(RuntimeError):
                self._chat()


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

    def test_parses_model_ids(self):
        payload = {"object": "list", "data": [
            {"id": "glm-5.3-flash", "object": "model"},
            {"id": "deepseek-v4-flash", "object": "model"},
            {"id": "qwen3.6-35b", "object": "model"}]}
        with mock.patch.object(
                freeinference.urllib.request, "urlopen",
                return_value=_Resp(payload)) as urlopen:
            self.assertEqual(
                self.client.list_models(),
                ["glm-5.3-flash", "deepseek-v4-flash",
                 "qwen3.6-35b"])
        req = urlopen.call_args.args[0]
        self.assertEqual(req.full_url,
                         "https://freeinference.org/v1/models")
        self.assertEqual(req.get_method(), "GET")

    def test_non_list_data_raises(self):
        payload = {"object": "list", "data": "not-a-list"}
        with mock.patch.object(
                freeinference.urllib.request, "urlopen",
                return_value=_Resp(payload)):
            with self.assertRaises(RuntimeError):
                self.client.list_models()

    def test_404_raises_at_once_without_retry(self):
        err = _http_error(404, url="https://freeinference.org/v1/models")
        with mock.patch.object(
                freeinference.urllib.request, "urlopen",
                side_effect=err) as urlopen:
            with self.assertRaises(RuntimeError):
                self.client.list_models()
        self.assertEqual(urlopen.call_count, 1)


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

    def test_unknown_model_is_none(self):
        self.assertIsNone(
            freeinference.cost_usd("glm-5.3-flash", 100, 10))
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
        recs = [{"model": "glm-5.3-flash", "prompt_tokens": 100,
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
