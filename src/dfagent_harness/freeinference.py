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
this key does not have it: GET /v1/models on 2026-11-28 lists
only qwen3.6-35b, deepseek-v4-flash and bge-m3, and a
glm-5.3-flash chat call answers 404 "Model 'glm-5.3-flash' not
found". The docs say a key limited to certain models lists only
those — this key is limited. If glm-5.3-flash ever appears in the
list, it can be reconsidered; until then qwen is the working pick
and deepseek-v4-flash stays available via an explicit --model.)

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
import urllib.error
import urllib.request
from pathlib import Path

from .freepi import MAX_ATTEMPTS, RETRYABLE_STATUS, _retry_wait

API_KEY_PATH = Path.home() / ".freeinference" / "api_key.txt"
FREEINFERENCE_BASE = "https://freeinference.org"
#: qwen3.6-35b: the working default (Mikey, 2026-11-28: one-day
#: comparison run scored v1 92.8 vs deepseek-v4-flash's day-tier
#: mean 89.9, and qwen is ~5x cheaper per token). glm-5.3-flash is
#: documented Free but this key does not have it (verified live
#: 2026-11-28: GET /v1/models lists only qwen3.6-35b,
#: deepseek-v4-flash, bge-m3; glm chat answers 404). If glm ever
#: appears in the list it can be reconsidered.
DEFAULT_MODEL = "qwen3.6-35b"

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

    def chat(self, messages: list[dict], timeout: int = 180) -> str:
        """The reply text only. Use chat_full when the caller
        needs the usage counts (the driver logs them per call)."""
        return self.chat_full(messages, timeout=timeout)["content"]

    def chat_full(self, messages: list[dict],
                  timeout: int = 180) -> dict:
        """The full completion: reply text plus the response
        metadata the driver logs per model call. Returns
        {"content": str, "model": str | None, "usage": dict | None,
        "temperature": float}. ``usage`` is the API's token counts;
        it is None when the API omits it, never invented. ``model``
        is the response's model field (authoritative) or None."""
        body = {"model": self.model, "messages": messages,
                "temperature": self.TEMPERATURE}
        req = urllib.request.Request(
            self.base + "/v1/chat/completions",
            data=json.dumps(body).encode(),
            headers={"content-type": "application/json",
                     "user-agent": USER_AGENT,
                     "authorization": f"Bearer {self.token}"},
            method="POST")
        data = self._post_with_retry(req, timeout)
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(
                f"FreeInference chat: no choices in {data}")
        usage = data.get("usage")
        return {"content": choices[0]["message"]["content"],
                "model": data.get("model"),
                "usage": usage if isinstance(usage, dict) else None,
                "temperature": self.TEMPERATURE}

    def list_models(self, timeout: int = 60) -> list[str]:
        """The model ids this key can use, from GET /v1/models.
        A model missing from the list is not available to the key
        (the docs: an unusable model answers 404 the same as a
        nonexistent one, so check here before calling chat)."""
        req = urllib.request.Request(
            self.base + "/v1/models",
            headers={"user-agent": USER_AGENT,
                     "authorization": f"Bearer {self.token}"},
            method="GET")
        data = self._post_with_retry(req, timeout)
        models = data.get("data")
        if not isinstance(models, list):
            raise RuntimeError(
                f"FreeInference models: bad response {data}")
        ids = [m.get("id") for m in models
               if isinstance(m, dict) and isinstance(m.get("id"), str)]
        return ids

    def _post_with_retry(self, req: urllib.request.Request,
                         timeout: int) -> dict:
        """One request with the freepi retry policy: 429/5xx and
        network failures retried with backoff, honouring
        Retry-After; other 4xx (bad key, bad request) raise at
        once. Returns the decoded JSON body."""
        last_exc: Exception | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode())
            except urllib.error.HTTPError as e:
                if e.code not in RETRYABLE_STATUS \
                        or attempt == MAX_ATTEMPTS:
                    detail = e.read().decode()[:500]
                    raise RuntimeError(
                        f"FreeInference chat -> HTTP {e.code}: "
                        f"{detail}")
                last_exc = e
                wait = _retry_wait(e, attempt)
            except urllib.error.URLError as e:
                # Network failure (DNS, connect, reset): transient.
                if attempt == MAX_ATTEMPTS:
                    raise RuntimeError(
                        f"FreeInference chat -> network error: {e}") from e
                last_exc = e
                wait = _retry_wait(None, attempt)
            except http.client.HTTPException as e:
                # Dropped connection mid-response (IncompleteRead,
                # RemoteDisconnected): resp.read() raises these
                # OUTSIDE urlopen, so they are not wrapped in
                # URLError — same retry policy as URLError.
                if attempt == MAX_ATTEMPTS:
                    raise RuntimeError(
                        f"FreeInference chat -> network error: {e}") from e
                last_exc = e
                wait = _retry_wait(None, attempt)
            time.sleep(wait)
        else:  # pragma: no cover - the loop always returns or raises
            raise RuntimeError(f"FreeInference chat failed: {last_exc}")
