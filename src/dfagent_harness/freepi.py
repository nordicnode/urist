"""Free Pi chat completions (OpenAI-compatible).

The M1 driver model route (2026-11-26): DeepSeek V4.1 Flash via
Free Pi (free, unlimited). The JWT lives at ~/.free-pi/agent/jwt.txt
(mode 0600), verified via GET /me (handle "nordicnode", tier
"established"). The model id is deepseek-v4.1-flash-1017.

This client used to live in scripts/m1_driver.py; it moved here so
the daemon (diary AI writer) and the rebuild script can use the
same model without importing the driver. The driver imports it back
from this module.
"""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

JWT_PATH = Path.home() / ".free-pi" / "agent" / "jwt.txt"
FREEPI_BASE = "https://api.freepi.ai"
DEFAULT_MODEL = "deepseek-v4.1-flash"

#: Retry policy for transient failures (2026-11-27, external
#: review Table 6 row 3): a single 429 or 5xx used to raise
#: immediately, and the daemon logged diary_error and permanently
#: skipped that in-game day's entry. Retry 429/5xx (and network
#: URLError) with exponential backoff, honouring Retry-After when
#: the server sends one. 4xx other than 429 (bad key, bad request)
#: is not transient and raises at once. Sleeps are capped so a
#: pathological Retry-After cannot stall the daemon for minutes.
MAX_ATTEMPTS = 4
BACKOFF_BASE_S = 1.0
BACKOFF_MAX_S = 30.0
RETRY_AFTER_MAX_S = 60.0
RETRYABLE_STATUS = (429, 500, 502, 503, 504)

#: Max completion tokens sent on every chat completion — the
#: runaway guard (2026-12-02). A live S1 decider call streamed
#: 251,400 output tokens over 1501 s because nothing bounded
#: the generation: urlopen's timeout is per-read, so steady
#: token streaming defeats it, and the 90 s / 75 s budget is
#: only consulted between calls. max_tokens is the bound that
#: makes a streaming runaway impossible, not the timeout.
#: Sized for a reasoning model with thinking ON (thinking
#: stays on — Mikey, 2026-12-02): a reasoning trace of ~7000
#: tokens plus a reply reserve of ~1000. Measured non-thinking
#: replies are 100-300 tokens out at 115-167 tok/s, so a
#: healthy call is nowhere near the cap; a trace longer than
#: ~7000 eats the reply (finish_reason "length", truncated
#: JSON) and the call fails safe to parse_failure -> rule
#: fallback for one tick. One definition, shared by both
#: clients and the live decider (decision_llm imports it), so
#: the cap cannot be missed on one leg. Verified live
#: 2026-12-02: a max_tokens=10 probe truncates on both
#: providers (Free Pi: completion_tokens 10, finish "length";
#: FreeInference: same).
MAX_COMPLETION_TOKENS = 8192


def _retry_wait(exc: object, attempt: int) -> float:
    """Seconds to wait before the next attempt: the server's
    Retry-After when present (a plain integer number of seconds,
    capped), else exponential backoff 1s, 2s, 4s, ... capped.
    ``attempt`` is 1-based (the attempt that just failed)."""
    if exc is not None:
        headers = getattr(exc, "headers", None) or {}
        raw = headers.get("Retry-After")
        if raw is not None:
            try:
                # Clamp both ways: a negative value would make
                # time.sleep raise ValueError and break the retry.
                return max(0.0, min(float(raw), RETRY_AFTER_MAX_S))
            except (TypeError, ValueError):
                pass
    return min(BACKOFF_BASE_S * (2 ** (attempt - 1)), BACKOFF_MAX_S)


class FreePiClient:
    """OpenAI-compatible chat completions via Free Pi."""

    #: The sampling temperature sent on every chat call. The
    #: driver records it on each model_call log record so a run
    #: log shows the model parameters, not just the model id.
    TEMPERATURE = 0.2

    def __init__(self, model: str = DEFAULT_MODEL):
        self.model = model
        self.base = FREEPI_BASE
        self.token = JWT_PATH.read_text().strip()

    def chat(self, messages: list[dict], timeout: int = 180,
             max_tokens: int = MAX_COMPLETION_TOKENS) -> str:
        """The reply text only. Use chat_full when the caller
        needs the usage counts (the driver logs them per call).
        ``max_tokens`` defaults to the runaway-guard cap
        (:data:`MAX_COMPLETION_TOKENS`) — pass it explicitly
        only to tighten it, never to remove it."""
        return self.chat_full(messages, timeout=timeout,
                              max_tokens=max_tokens)["content"]

    def chat_full(self, messages: list[dict],
                  timeout: int = 180,
                  max_tokens: int = MAX_COMPLETION_TOKENS) -> dict:
        """The full completion: reply text plus the response
        metadata the driver logs per model call. Returns
        {"content": str, "model": str | None, "id": str | None,
        "usage": dict | None, "temperature": float}. ``usage``
        is the API's token counts (verified live 2026-11-27:
        Free Pi returns usage with prompt_tokens /
        completion_tokens / total_tokens); it is None when the
        API omits it, never invented. ``model`` is the
        response's model field (authoritative) or None. ``id``
        is the response id (the provider-log key: a later
        provider-log anomaly matches an exact local call by
        this id instead of by duration) or None when the API
        omits it, never invented."""
        body = {"model": self.model, "messages": messages,
                "temperature": self.TEMPERATURE,
                "max_tokens": max_tokens}
        req = urllib.request.Request(
            self.base + "/v1/chat/completions",
            data=json.dumps(body).encode(),
            headers={"content-type": "application/json",
                     "authorization": f"Bearer {self.token}"},
            method="POST")
        last_exc: Exception | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                # NOTE: urlopen's timeout is per-read, not a
                # total deadline — steady token streaming
                # defeats it (a live call streamed 251,400
                # tokens over 1501 s under a 20 s timeout,
                # 2026-12-02). max_tokens in the body above
                # is the bound that makes a streaming runaway
                # impossible; the timeout only bounds a stalled
                # read. Do not rely on the timeout alone.
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode())
                break
            except urllib.error.HTTPError as e:
                if e.code not in RETRYABLE_STATUS \
                        or attempt == MAX_ATTEMPTS:
                    detail = e.read().decode()[:500]
                    raise RuntimeError(
                        f"Free Pi chat -> HTTP {e.code}: {detail}")
                last_exc = e
                wait = _retry_wait(e, attempt)
            except urllib.error.URLError as e:
                # Network failure (DNS, connect, reset): transient.
                if attempt == MAX_ATTEMPTS:
                    raise RuntimeError(
                        f"Free Pi chat -> network error: {e}") from e
                last_exc = e
                wait = _retry_wait(None, attempt)
            except http.client.HTTPException as e:
                # Dropped connection mid-response (IncompleteRead,
                # RemoteDisconnected): resp.read() raises these
                # OUTSIDE urlopen, so they are not wrapped in
                # URLError and used to escape with no retry at all
                # (the 04-02 diary rewrite failed 8 straight times
                # on IncompleteRead while direct calls with the
                # identical prompt succeeded — transient, not
                # content). Same retry policy as URLError.
                if attempt == MAX_ATTEMPTS:
                    raise RuntimeError(
                        f"Free Pi chat -> network error: {e}") from e
                last_exc = e
                wait = _retry_wait(None, attempt)
            time.sleep(wait)
        else:  # pragma: no cover - the loop always breaks or raises
            raise RuntimeError(f"Free Pi chat failed: {last_exc}")
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"Free Pi chat: no choices in {data}")
        usage = data.get("usage")
        response_id = data.get("id")
        return {"content": choices[0]["message"]["content"],
                "model": data.get("model"),
                "id": response_id if isinstance(response_id, str)
                else None,
                "usage": usage if isinstance(usage, dict) else None,
                "temperature": self.TEMPERATURE}

    def list_models(self) -> list[str]:
        # Free Pi exposes no /models endpoint (404 on /models,
        # /v1/models, /api/models — verified 2026-11-26). The known
        # model ids, verified live via chat completions (the response
        # 'model' field is authoritative; the model's self-reported
        # identity is not — DeepSeek models claim to be GPT-4.1 /
        # Claude, a known training-data artifact):
        #   deepseek-v4.1-flash -> deepseek-v4.1-flash-1017
        #   particle            -> deepseek-v4-flash-0731 (+ LoRA)
        return ["deepseek-v4.1-flash", "deepseek-v4-flash", "particle"]
