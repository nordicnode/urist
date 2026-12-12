"""FreeInference chat completions (OpenAI-compatible).

The second model route for Urist (2026-11-28): the Free Pi lane
kept hitting its hourly ceiling through the morning of 2026-11-28
(the day tier ground across ~6 windows), and Mikey's FreeInference
account was approved the same day. FreeInference is a free,
OpenAI-compatible API run by Harvard SEAS MadSys Lab for
research/education; no credit card required. Docs:
https://doc.freeinference.org/models

The API key lives at ~/.freeinference/api_key.txt (mode 0600) —
the same pattern as the Free Pi JWT at ~/.free-pi/agent/jwt.txt.
The default model is qwen3.6-35b (since 2026-11-28, by Mikey's
call). Evidence: a one-day comparison run on qwen scored v1 92.8
(valid, 2 actions, 0 idle ticks) against deepseek-v4-flash's
day-tier mean of 89.9 (9 valid runs); qwen is also ~5x cheaper
per token at Mikey's FreeInference rates and answered in ~1-2 s.
n=1 vs n=9, so the comparison is suggestive, not conclusive.
(glm-5.3-flash is documented Free and was the first pick, but
this key did not have it on 2026-11-28: GET /v1/models then
listed only qwen3.6-35b, deepseek-v4-flash and bge-m3, and a
glm-5.3-flash chat call answered 404 "Model 'glm-5.3-flash' not
found". That limitation is gone: GET /v1/models on 2026-12-03
lists glm-5.3-flash, and Mikey switched the live decider to it
the same day for its 1.0M-token context window — then switched
back to deepseek-v4-flash the same day (~15:31 PT) because GLM
was consistently ~20x slower (9 first-call samples 22.8–64.3 s,
median ~42 s, vs DeepSeek 1.3–2.9 s).)

Terms cautions (docs, 2026-11-28): do not submit sensitive,
confidential or secret data — prompts/responses may be logged for
research. That matches the standing rule: no secrets into cheap
third-party inference. Quota is daily and unpublished ("generous",
varies per account); requests get 429 when it runs out, renewing
at 00:00 UTC.

This mirrors freepi.py on purpose: same chat/chat_full interface,
same retry policy (imported from freepi so the two cannot drift),
so the M1 driver can swap providers with one flag. Unlike Free Pi,
FreeInference exposes a real GET /v1/models, so list_models hits
the API instead of returning a hardcoded list.
"""

from __future__ import annotations

import http.client
import json
import time
from pathlib import Path

from .freepi import (MAX_ATTEMPTS, MAX_COMPLETION_TOKENS,
                     RETRYABLE_STATUS, _post_json, _retry_wait)

API_KEY_PATH = Path.home() / ".freeinference" / "api_key.txt"
FREEINFERENCE_BASE = "https://freeinference.org"
#: qwen3.6-35b: the working default (Mikey, 2026-11-28: one-day
#: comparison run scored v1 92.8 vs deepseek-v4-flash's day-tier
#: mean 89.9, and qwen is ~5x cheaper per token). glm-5.3-flash
#: is on this key since 2026-12-03 (verified live: GET
#: /v1/models lists glm-5.3-flash, qwen3.6-35b,
#: deepseek-v4-flash, bge-m3); it was the live decider for ~35
#: minutes that day (as decision_llm's primary leg) until
#: Mikey switched back to deepseek-v4-flash for GLM's latency
#: (median ~42 s per call vs DeepSeek ~2 s). The client default
#: stays qwen — the decider and the diary both pass their model
#: explicitly.
DEFAULT_MODEL = "qwen3.6-35b"

#: Per-model rates in $ per million tokens, from GET /v1/models
#: ``pricing`` (qwen/deepseek verified live 2026-11-28; glm
#: verified live 2026-12-03: input $0.30, output $1.00, cache
#: hit $0.06, cache write $0.30; qwen4-35b-a3b verified
#: 2026-12-11: input $0.08, output $0.28, cache hit $0.02,
#: cache write $0.02, context 1,048,576). Cache writes are $0
#: on qwen3.6-35b and deepseek (input_cache_writes "0"): a
#: cached prompt token costs the read rate, an uncached prompt
#: token the prompt rate. Mikey's qwen3.6 numbers (input $0.08,
#: output $0.28, cache hit $0.01) match the API; his
#: cache-write $0.08 does not — the API says $0, and the
#: dashboard's per-request costs confirm it: the
#: comparison-day call with 8,159 prompt tokens, 5,400 cached,
#: 107 out priced $0.0003, which is the read-rate formula, not a
#: write charge.
#:
#: glm ($0.30) and qwen4 ($0.02) DO charge cache writes, and no
#: usage field carrying a cache-write count has been verified
#: live (the recorded usage carries ``cached_tokens`` only), so
#: :func:`cost_usd` models the write term conservatively: with
#: no verified write count it assumes every uncached prompt
#: token was written — an upper bound, never a silent
#: understatement. A caller that later verifies a write count
#: passes it explicitly and the term becomes exact.
RATES = {
    "qwen3.6-35b": {"prompt": 0.08, "cache_read": 0.01,
                    "cache_write": 0.0, "completion": 0.28},
    "deepseek-v4-flash": {"prompt": 0.44, "cache_read": 0.014,
                          "cache_write": 0.0,
                          "completion": 1.32},
    "glm-5.3-flash": {"prompt": 0.30, "cache_read": 0.06,
                      "cache_write": 0.30, "completion": 1.00},
    "qwen4-35b-a3b": {"prompt": 0.08, "cache_read": 0.02,
                      "cache_write": 0.02, "completion": 0.28},
}

#: Model ids with known rates (the models this key can use for
#: chat). glm-5.3-flash joined the list 2026-12-03, when it
#: appeared on the key; it was the live decider for ~35 minutes
#: that day before the switch back to deepseek-v4-flash.
#: qwen4-35b-a3b joined 2026-12-11 as the live decider's
#: fallback leg, replacing the Free Pi leg on Mikey's call,
#: and was promoted to the PRIMARY leg later the same day
#: (2026-12-11 18:13 PT; decision_llm.PRIMARY_PROVIDER,
#: deepseek-v4-flash now FALLBACK_PROVIDER): at ~330
#: calls/day and ~13k prompt tokens/call qwen4 runs
#: ~$0.44/day uncached (~$0.23 cached prefix) vs deepseek's
#: ~$2.32/day against the shared $2/day quota.
FREEINFERENCE_MODEL_IDS = frozenset(RATES)


def _token_count(value: object) -> int | None:
    """An int token count from a record, or None. Strict: a bool,
    a float, or a non-numeric string is not a count (a log with
    one is malformed, never silently coerced)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def cost_usd(model: object, prompt_tokens: object,
             completion_tokens: object,
             cached_tokens: object = 0,
             cache_write_tokens: object = None) -> float | None:
    """$ cost of one chat call, or None when it cannot be known.
    ``cached_tokens`` is the API's usage count (top-level
    ``cached_tokens`` or ``prompt_tokens_details.cached_tokens``);
    None means the log did not record it, so it is treated as 0
    and the result is an upper bound — the caller says so. A
    cached count larger than the prompt is clamped to the prompt.
    ``cache_write_tokens`` is a verified cache-write count when
    the caller has one; None (or malformed) means unverified, so
    for a model with a nonzero write rate every uncached prompt
    token is assumed written — again an upper bound, never a
    silent understatement (see :data:`RATES`). A supplied write
    count larger than the prompt is clamped to the prompt.
    Unknown model or missing/negative tokens -> None, never an
    invented number."""
    if not isinstance(model, str) or model not in RATES:
        return None
    prompt = _token_count(prompt_tokens)
    completion = _token_count(completion_tokens)
    if prompt is None or completion is None:
        return None
    cached = _token_count(cached_tokens)
    cached = 0 if cached is None else min(cached, prompt)
    rates = RATES[model]
    writes = _token_count(cache_write_tokens)
    if writes is None:
        writes = prompt - cached
    else:
        writes = min(writes, prompt)
    return (((prompt - cached) * rates["prompt"]
             + cached * rates["cache_read"]
             + writes * rates["cache_write"]
             + completion * rates["completion"]) / 1_000_000)


def total_cost_usd(call_records: list[dict]) -> tuple[float | None,
                                                     bool]:
    """(cost, exact) for a run's model_call records. Exact is
    False when any record lacks cached_tokens, or lacks
    cache_write_tokens for a model with a nonzero write rate
    (the cost is then an upper bound). None when there are no
    records, a record lacks tokens, or a record's model has no
    known rate."""
    if not call_records:
        return None, True
    total = 0.0
    exact = True
    for rec in call_records:
        if not isinstance(rec, dict):
            return None, True
        cost = cost_usd(rec.get("model"), rec.get("prompt_tokens"),
                        rec.get("completion_tokens"),
                        rec.get("cached_tokens"),
                        rec.get("cache_write_tokens"))
        if cost is None:
            return None, True
        total += cost
        cached = rec.get("cached_tokens")
        if (not isinstance(cached, int)
                or isinstance(cached, bool) or cached < 0):
            exact = False
        rates = RATES.get(rec.get("model")) or {}
        if rates.get("cache_write"):
            writes = rec.get("cache_write_tokens")
            if (not isinstance(writes, int)
                    or isinstance(writes, bool) or writes < 0):
                exact = False
    return total, exact

#: FreeInference sits behind Cloudflare, which answers 403
#: (error code 1010, "bad browser") to urllib's default
#: "Python-urllib/3.12" User-Agent — verified live 2026-11-28:
#: the default UA 403s, any other UA 200s. Send an honest
#: client UA on every request, never a browser impersonation.
USER_AGENT = "Urist/1.0 (Dwarf Fortress harness)"


class FreeInferenceClient:
    """OpenAI-compatible chat completions via FreeInference."""

    #: The sampling temperature sent on every chat call, same as
    #: FreePiClient so runs are comparable across providers.
    TEMPERATURE = 0.2

    def __init__(self, model: str = DEFAULT_MODEL):
        self.model = model
        self.base = FREEINFERENCE_BASE
        self.token = API_KEY_PATH.read_text().strip()

    def chat(self, messages: list[dict], timeout: int = 180,
             max_tokens: int = MAX_COMPLETION_TOKENS) -> str:
        """The reply text only. Use chat_full when the caller
        needs the usage counts (the driver logs them per call).
        ``max_tokens`` defaults to the runaway-guard cap
        (:data:`freepi.MAX_COMPLETION_TOKENS`) — pass it
        explicitly only to tighten it, never to remove it."""
        return self.chat_full(messages, timeout=timeout,
                              max_tokens=max_tokens)["content"]

    def chat_full(self, messages: list[dict],
                  timeout: int = 180,
                  max_tokens: int = MAX_COMPLETION_TOKENS) -> dict:
        """The full completion: reply text plus the response
        metadata the driver logs per model call. Returns
        {"content": str, "model": str | None, "id": str | None,
        "usage": dict | None, "temperature": float}. ``usage``
        is the API's token counts; it is None when the API
        omits it, never invented. ``model`` is the response's
        model field (authoritative) or None. ``id`` is the
        response id (the provider-log key: a later
        provider-log anomaly matches an exact local call by
        this id instead of by duration) or None when the API
        omits it, never invented."""
        body = {"model": self.model, "messages": messages,
                "temperature": self.TEMPERATURE,
                "max_tokens": max_tokens}
        headers = {"content-type": "application/json",
                   "user-agent": USER_AGENT,
                   "authorization": f"Bearer {self.token}"}
        data = self._post_with_retry(
            "POST", "/v1/chat/completions", headers,
            json.dumps(body).encode(), timeout)
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(
                f"FreeInference chat: no choices in {data}")
        usage = data.get("usage")
        response_id = data.get("id")
        return {"content": choices[0]["message"]["content"],
                "model": data.get("model"),
                "id": response_id if isinstance(response_id, str)
                else None,
                "usage": usage if isinstance(usage, dict) else None,
                "temperature": self.TEMPERATURE}

    def list_models(self, timeout: int = 60) -> list[str]:
        """The model ids this key can use, from GET /v1/models.
        A model missing from the list is not available to the key
        (the docs: an unusable model answers 404 the same as a
        nonexistent one, so check here before calling chat)."""
        headers = {"user-agent": USER_AGENT,
                   "authorization": f"Bearer {self.token}"}
        data = self._post_with_retry(
            "GET", "/v1/models", headers, None, timeout)
        models = data.get("data")
        if not isinstance(models, list):
            raise RuntimeError(
                f"FreeInference models: bad response {data}")
        ids = [m.get("id") for m in models
               if isinstance(m, dict) and isinstance(m.get("id"), str)]
        return ids

    def _post_with_retry(self, method: str, path: str,
                         headers: dict[str, str],
                         data: bytes | None,
                         timeout: int) -> dict:
        """One request with the freepi retry policy: 429/5xx and
        network failures retried with backoff, honouring
        Retry-After; other 4xx (bad key, bad request) raise at
        once. Returns the decoded JSON body. ``data`` is None
        for GET. The request itself goes via http.client, not
        urllib (see freepi._post_json): urllib adds
        "Connection: close" and Cloudflare's close races the
        chunked body read into IncompleteRead."""
        last_exc: Exception | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                # NOTE: the timeout is per-read, not a total
                # deadline — steady token streaming defeats it
                # (a live call streamed 251,400 tokens over
                # 1501 s under a 20 s timeout, 2026-12-02).
                # max_tokens in the request body is the bound
                # that makes a streaming runaway impossible;
                # the timeout only bounds a stalled read. Do
                # not rely on the timeout alone.
                status, resp_headers, raw = _post_json(
                    self.base, path, headers, data, method,
                    timeout, "FreeInference chat")
            except (http.client.HTTPException, TimeoutError,
                    OSError) as e:
                # Network failure (DNS, connect, reset, dropped
                # connection mid-response): transient. (http.client
                # raises these bare; urllib used to wrap the
                # network ones in URLError, and IncompleteRead
                # used to escape with no retry at all.)
                if attempt == MAX_ATTEMPTS:
                    raise RuntimeError(
                        f"FreeInference chat -> network error: {e}"
                        ) from e
                last_exc = e
                wait = _retry_wait(None, attempt)
                time.sleep(wait)
                continue
            if status in RETRYABLE_STATUS:
                if attempt == MAX_ATTEMPTS:
                    detail = raw.decode(errors="replace")[:500]
                    raise RuntimeError(
                        f"FreeInference chat -> HTTP {status}: "
                        f"{detail}")
                last_exc = RuntimeError(
                    f"FreeInference chat -> HTTP {status}")
                wait = _retry_wait(resp_headers, attempt)
                time.sleep(wait)
                continue
            if status != 200:
                detail = raw.decode(errors="replace")[:500]
                raise RuntimeError(
                    f"FreeInference chat -> HTTP {status}: {detail}")
            return json.loads(raw.decode())
        else:  # pragma: no cover - the loop always returns or raises
            raise RuntimeError(f"FreeInference chat failed: {last_exc}")
