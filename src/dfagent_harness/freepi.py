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

import base64
import http.client
import json
import ssl
import time
import urllib.parse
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
#: the generation: the timeout is per-read, so steady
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

#: Resolved model ids, verified live via chat completions
#: 2026-11-26 (the response 'model' field is authoritative;
#: mirrors evaluation.FREEPI_RESOLVED_IDS, the manifest's
#: copy): the route name a caller asks for, and the backend id
#: Free Pi serves for it. A served id is acceptable when it is
#: the requested id itself or the requested id's resolved form
#: (either direction: the alias may be served back for a dated
#: request) — anything else is a wrong-model serve.
FREEPI_RESOLVED_IDS = {
    "deepseek-v4.1-flash": "deepseek-v4.1-flash-1017",
    "deepseek-v4-flash": "deepseek-v4-flash-0731",
}


def normalize_served_model(model: object) -> str | None:
    """The served model id without its routing prefix, or None
    when the response carries no usable id. Free Pi serves the
    same backend id with and without a ``vendor/`` prefix
    (``deepseek/deepseek-v4-flash-0731`` on the driver's big
    prompts, ``deepseek-v4-flash-0731`` on small ones, both
    live 2026-12-06); the prefix is routing, not a different
    model, so it is stripped for comparison. Anything that is
    not a non-empty string is unverifiable, never a mismatch."""
    if not isinstance(model, str) or not model:
        return None
    if "/" in model:
        model = model.rsplit("/", 1)[-1]
    return model or None


def _acceptable_served_ids(requested: str) -> set[str]:
    """Every served id naming the requested model: the id
    itself, plus either side of its resolved pair when the
    requested id is a known route name or a known backend id
    (``deepseek-v4.1-flash`` <-> ``deepseek-v4.1-flash-1017``).
    An unknown requested id accepts only itself, exactly."""
    requested_id = normalize_served_model(requested)
    ids = {requested_id} if requested_id else set()
    resolved = FREEPI_RESOLVED_IDS.get(requested_id or "")
    if resolved:
        ids.add(resolved)
    for alias, resolved_id in FREEPI_RESOLVED_IDS.items():
        if resolved_id == requested_id:
            ids.add(alias)
    return ids


def served_model_acceptable(requested: str,
                            served: object) -> bool:
    """True when the served model id names the requested model
    (see :func:`_acceptable_served_ids`). A response that omits
    the model field is unverifiable, never a mismatch: the call
    cannot be failed on evidence the provider did not send."""
    served_id = normalize_served_model(served)
    if served_id is None:
        return True
    return served_id in _acceptable_served_ids(requested)


class ModelMismatchError(RuntimeError):
    """Free Pi served a different model than the one requested
    (2026-12-06: ``deepseek-v4.1-flash-1017`` asked,
    ``deepseek/deepseek-v4-flash-0731`` served — 4 of 8 driver
    calls in the m1-driver track, 17 of 17 probe calls later
    the same day). Raised AFTER the retry loop, never retried:
    a wrong-model serve is not transient, and retrying it would
    hammer the provider for another full-budget burn. The
    caller fails the tick with this as a distinct
    ``model_mismatch`` error, never a generic ``model_failure``.
    """

    def __init__(self, requested: str, served: str | None,
                 response_id: str | None = None,
                 completion_tokens: int | None = None) -> None:
        self.requested = requested
        self.served = served
        self.response_id = response_id
        self.completion_tokens = completion_tokens
        super().__init__(
            f"model_mismatch: requested {requested}, "
            f"served {served} (response {response_id}, "
            f"completion_tokens {completion_tokens})")


def check_served_model(requested: str, served: object,
                       response_id: str | None = None,
                       completion_tokens: int | None = None
                       ) -> None:
    """Raise :class:`ModelMismatchError` unless the served id
    names the requested model (see
    :func:`served_model_acceptable`)."""
    if not served_model_acceptable(requested, served):
        raise ModelMismatchError(
            requested, normalize_served_model(served),
            response_id=response_id,
            completion_tokens=completion_tokens)


class _StreamRetryable(Exception):
    """Internal: one streaming attempt got a retryable HTTP
    status (429/5xx). Carries the status, the response headers
    (for Retry-After) and the error detail, so the caller's
    retry loop treats it exactly like the non-streaming
    retryable status."""

    def __init__(self, status: int, headers: object,
                 detail: str) -> None:
        super().__init__(f"Free Pi chat -> HTTP {status}")
        self.status = status
        self.headers = headers
        self.detail = detail


def _retry_wait(exc: object, attempt: int) -> float:
    """Seconds to wait before the next attempt: the server's
    Retry-After when present (a plain integer number of seconds,
    capped), else exponential backoff 1s, 2s, 4s, ... capped.
    ``attempt`` is 1-based (the attempt that just failed)."""
    if exc is not None:
        headers = getattr(exc, "headers", None)
        if headers is None and hasattr(exc, "get"):
            # A bare response-headers mapping (http.client's
            # HTTPMessage, passed straight from _post_json).
            headers = exc
        headers = headers or {}
        raw = headers.get("Retry-After")
        if raw is not None:
            try:
                # Clamp both ways: a negative value would make
                # time.sleep raise ValueError and break the retry.
                return max(0.0, min(float(raw), RETRY_AFTER_MAX_S))
            except (TypeError, ValueError):
                pass
    return min(BACKOFF_BASE_S * (2 ** (attempt - 1)), BACKOFF_MAX_S)


def _proxy_for(host: str) -> tuple[str, int, str | None] | None:
    """The env proxy for one origin host, or None for a direct
    connection. Mirrors urllib's proxy handling
    (``getproxies_environment`` + ``proxy_bypass_environment``),
    so the harness keeps honouring ``https_proxy`` / ``no_proxy``
    exactly as before — only the request itself moves off
    urllib (see :func:`_post_json`). Returns (proxy host, proxy
    port, ``Proxy-Authorization`` value or None). Only
    ``http://`` proxies are supported: that is what the VM's
    egress is, and an ``https://`` CONNECT proxy cannot be
    spoken by http.client — a different scheme is a ValueError,
    never a silent direct connection. (decision_llm carries its
    own copy raising ModelCallError; this one raises ValueError
    so both standalone clients share it without importing the
    decider.)"""
    proxies = urllib.request.getproxies_environment()
    proxy_url = proxies.get("https")
    if not proxy_url:
        return None
    if urllib.request.proxy_bypass_environment(host):
        return None
    try:
        parsed = urllib.parse.urlsplit(proxy_url)
        proxy_host = parsed.hostname
        proxy_port = parsed.port or 80
    except ValueError as exc:
        raise ValueError(f"malformed proxy URL: {exc}") from exc
    if parsed.scheme != "http":
        raise ValueError(
            f"unsupported proxy scheme {parsed.scheme!r} for {host}")
    if not proxy_host:
        raise ValueError(f"proxy URL has no host: {proxy_url!r}")
    auth: str | None = None
    if parsed.username is not None:
        user = urllib.parse.unquote(parsed.username)
        password = urllib.parse.unquote(parsed.password or "")
        auth = "Basic " + base64.b64encode(
            f"{user}:{password}".encode()).decode()
    return proxy_host, proxy_port, auth


def _post_json(base: str, path: str, headers: dict[str, str],
               data: bytes | None, method: str, timeout: float,
               label: str) -> tuple[int, object, bytes]:
    """One HTTP attempt against ``base + path`` via
    :mod:`http.client`, returning (status, response headers,
    raw body). No ``Connection`` header is sent — see below.
    ``label`` names the caller in proxy errors (``"Free Pi
    chat"`` / ``"FreeInference chat"``). Raises
    :class:`http.client.HTTPException`, :class:`TimeoutError`
    and :class:`OSError` bare (the caller's retry loop
    classifies them); a malformed/unsupported proxy URL raises
    RuntimeError at once, never retried.

    The request goes through :mod:`http.client` directly, NOT
    :mod:`urllib.request`: urllib unconditionally adds
    ``Connection: close`` to every request (stdlib, "we don't
    support persistent connections yet"), and Cloudflare
    honours it by closing the TCP connection after the
    response — the close races the chunked body read and lands
    mid-body as ``IncompleteRead`` (2026-12-03: 27% of live
    FreeInference calls failed this way, 57% in the last hour;
    direct probes the same day: urllib failed all 5 long-body
    attempts with a known outcome, while curl and raw
    http.client succeeded 9 of 9 over the same egress proxy,
    same endpoint, same prompt). http.client sends no
    ``Connection`` header, the server answers keep-alive, and
    the chunked terminator ends the read. The proxy handling
    is urllib's own env logic (see :func:`_proxy_for`), so
    ``https_proxy`` / ``no_proxy`` keep working; only the
    request construction changed. Shared by both standalone
    clients (freeinference imports it); the decider has its
    own equivalent in decision_llm._chat_once."""
    parts = urllib.parse.urlsplit(base)
    host = parts.hostname or ""
    port = parts.port or 443
    if not host:
        raise RuntimeError(
            f"{label} -> network error: "
            f"provider base has no host: {base!r}")
    try:
        proxy = _proxy_for(host)
    except ValueError as exc:
        raise RuntimeError(
            f"{label} -> network error: {exc}") from exc
    context = ssl.create_default_context()
    if proxy is None:
        conn = http.client.HTTPSConnection(
            host, port, timeout=timeout, context=context)
    else:
        proxy_host, proxy_port, proxy_auth = proxy
        conn = http.client.HTTPSConnection(
            proxy_host, proxy_port, timeout=timeout,
            context=context)
        tunnel_headers: dict[str, str] = {}
        if proxy_auth is not None:
            tunnel_headers["Proxy-Authorization"] = proxy_auth
        conn.set_tunnel(host, port, headers=tunnel_headers)
    try:
        # putrequest adds Host + Accept-Encoding: identity;
        # no Connection header is sent (see the docstring).
        conn.putrequest(method, path)
        for name, value in headers.items():
            conn.putheader(name, value)
        if data is not None:
            conn.putheader("content-length", str(len(data)))
        conn.endheaders(data)
        resp = conn.getresponse()
        raw = resp.read()
        # .msg is the response-headers message; a minimal fake
        # without one behaves as no headers.
        return resp.status, getattr(resp, "msg", None) or {}, raw
    finally:
        conn.close()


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
                  max_tokens: int = MAX_COMPLETION_TOKENS,
                  stream: bool = False) -> dict:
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
        omits it, never invented. ``finish_reason`` is the
        completion's finish reason (``"length"`` when the
        completion cap truncated it) or None.

        A served model that is not the requested one (or its
        documented resolved form — see
        :data:`FREEPI_RESOLVED_IDS`) raises
        :class:`ModelMismatchError` after the retry loop,
        never retried. With ``stream=True`` the reply is read
        as SSE and the served model is checked on the first
        chunk carrying one, so a mismatch aborts the call at
        once instead of burning the full completion budget; a
        correct streamed call returns the same shape as a
        non-streamed one."""
        if stream:
            return self._chat_full_streaming(
                messages, timeout=timeout, max_tokens=max_tokens)
        body = {"model": self.model, "messages": messages,
                "temperature": self.TEMPERATURE,
                "max_tokens": max_tokens}
        data = json.dumps(body).encode()
        headers = {"content-type": "application/json",
                   "authorization": f"Bearer {self.token}"}
        last_exc: Exception | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                # NOTE: the timeout is per-read, not a total
                # deadline — steady token streaming defeats it
                # (a live call streamed 251,400 tokens over
                # 1501 s under a 20 s timeout, 2026-12-02).
                # max_tokens in the body above is the bound
                # that makes a streaming runaway impossible;
                # the timeout only bounds a stalled read. Do
                # not rely on the timeout alone. The request
                # itself goes via http.client, not urllib
                # (see freepi._post_json): urllib adds
                # "Connection: close" and Cloudflare's close
                # races the chunked body read into
                # IncompleteRead.
                status, resp_headers, raw = _post_json(
                    self.base, "/v1/chat/completions", headers,
                    data, "POST", timeout, "Free Pi chat")
            except (http.client.HTTPException, TimeoutError,
                    OSError) as e:
                # Dropped connection mid-response
                # (IncompleteRead, RemoteDisconnected) or a
                # connect/DNS/TLS failure: transient, same
                # retry policy as before. (http.client raises
                # these bare; urllib used to wrap the network
                # ones in URLError.)
                if attempt == MAX_ATTEMPTS:
                    raise RuntimeError(
                        f"Free Pi chat -> network error: {e}") from e
                last_exc = e
                wait = _retry_wait(None, attempt)
                time.sleep(wait)
                continue
            if status in RETRYABLE_STATUS:
                if attempt == MAX_ATTEMPTS:
                    detail = raw.decode(errors="replace")[:500]
                    raise RuntimeError(
                        f"Free Pi chat -> HTTP {status}: {detail}")
                last_exc = RuntimeError(
                    f"Free Pi chat -> HTTP {status}")
                wait = _retry_wait(resp_headers, attempt)
                time.sleep(wait)
                continue
            if status != 200:
                detail = raw.decode(errors="replace")[:500]
                raise RuntimeError(
                    f"Free Pi chat -> HTTP {status}: {detail}")
            break
        else:  # pragma: no cover - the loop always breaks or raises
            raise RuntimeError(f"Free Pi chat failed: {last_exc}")
        data = json.loads(raw.decode())
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"Free Pi chat: no choices in {data}")
        usage = data.get("usage")
        response_id = data.get("id")
        served = data.get("model")
        completion_tokens = None
        if isinstance(usage, dict):
            try:
                completion_tokens = int(usage["completion_tokens"])
            except (KeyError, TypeError, ValueError):
                completion_tokens = None
        check_served_model(
            self.model, served,
            response_id=(response_id
                         if isinstance(response_id, str) else None),
            completion_tokens=completion_tokens)
        first = choices[0] if isinstance(choices[0], dict) else {}
        return {"content": choices[0]["message"]["content"],
                "model": served,
                "id": response_id if isinstance(response_id, str)
                else None,
                "usage": usage if isinstance(usage, dict) else None,
                "temperature": self.TEMPERATURE,
                "finish_reason": first.get("finish_reason")}

    def _stream_once(self, headers: dict[str, str], data: bytes,
                     timeout: float) -> dict:
        """One streaming attempt: POST, then read SSE lines until
        ``[DONE]``. The connection setup mirrors
        :func:`_post_json` (same proxy handling, same no
        ``Connection`` header) because the response object itself
        is needed — ``_post_json`` reads the whole body, which
        would wait out the full generation and defeat the
        fast-fail. The served model is checked on the first
        chunk carrying one: a mismatch closes the connection at
        once (raising :class:`ModelMismatchError`) instead of
        reading the rest of the stream. A retryable HTTP status
        raises :class:`_StreamRetryable`; any other non-200
        raises RuntimeError at once, like the non-streaming
        path. Network errors mid-stream raise bare, for the
        caller's retry loop."""
        parts = urllib.parse.urlsplit(self.base)
        host = parts.hostname or ""
        port = parts.port or 443
        if not host:
            raise RuntimeError(
                "Free Pi chat -> network error: "
                f"provider base has no host: {self.base!r}")
        try:
            proxy = _proxy_for(host)
        except ValueError as exc:
            raise RuntimeError(
                f"Free Pi chat -> network error: {exc}") from exc
        context = ssl.create_default_context()
        if proxy is None:
            conn = http.client.HTTPSConnection(
                host, port, timeout=timeout, context=context)
        else:
            proxy_host, proxy_port, proxy_auth = proxy
            conn = http.client.HTTPSConnection(
                proxy_host, proxy_port, timeout=timeout,
                context=context)
            tunnel_headers: dict[str, str] = {}
            if proxy_auth is not None:
                tunnel_headers["Proxy-Authorization"] = proxy_auth
            conn.set_tunnel(host, port, headers=tunnel_headers)
        try:
            conn.putrequest("POST", "/v1/chat/completions")
            for name, value in headers.items():
                conn.putheader(name, value)
            conn.putheader("content-length", str(len(data)))
            conn.endheaders(data)
            resp = conn.getresponse()
            status = resp.status
            if status in RETRYABLE_STATUS:
                detail = resp.read().decode(errors="replace")[:500]
                raise _StreamRetryable(
                    status, getattr(resp, "msg", None) or {},
                    detail)
            if status != 200:
                detail = resp.read().decode(errors="replace")[:500]
                raise RuntimeError(
                    f"Free Pi chat -> HTTP {status}: {detail}")
            content_parts: list[str] = []
            usage = None
            response_id = None
            served = None
            finish_reason = None
            saw_content = False
            while True:
                line = resp.readline()
                if not line:
                    break
                line = line.strip()
                if not line.startswith(b"data:"):
                    continue
                payload = line[5:].strip()
                if payload == b"[DONE]":
                    break
                try:
                    event = json.loads(payload.decode())
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if (response_id is None
                        and isinstance(event.get("id"), str)):
                    response_id = event["id"]
                if "model" in event:
                    # First chunk carrying a model: fail fast.
                    check_served_model(
                        self.model, event.get("model"),
                        response_id=response_id)
                if served is None:
                    served = event.get("model")
                event_usage = event.get("usage")
                if isinstance(event_usage, dict):
                    usage = event_usage
                for choice in event.get("choices") or []:
                    if not isinstance(choice, dict):
                        continue
                    if choice.get("finish_reason") is not None:
                        finish_reason = choice["finish_reason"]
                    delta = choice.get("delta") or {}
                    if not isinstance(delta, dict):
                        continue
                    piece = delta.get("content")
                    if isinstance(piece, str):
                        saw_content = True
                        content_parts.append(piece)
            return {"content": ("".join(content_parts)
                                if saw_content else None),
                    "model": served,
                    "id": response_id,
                    "usage": usage,
                    "temperature": self.TEMPERATURE,
                    "finish_reason": finish_reason}
        finally:
            conn.close()

    def _chat_full_streaming(
            self, messages: list[dict], timeout: int,
            max_tokens: int) -> dict:
        """The streamed ``chat_full``: same request (plus
        ``stream`` + ``stream_options.include_usage``), same
        retry policy for transient failures (429/5xx, network)
        as the non-streaming path, same return shape. A
        mismatch aborts inside :meth:`_stream_once` and is
        never retried — it propagates straight out."""
        body = {"model": self.model, "messages": messages,
                "temperature": self.TEMPERATURE,
                "max_tokens": max_tokens, "stream": True,
                "stream_options": {"include_usage": True}}
        data = json.dumps(body).encode()
        headers = {"content-type": "application/json",
                   "authorization": f"Bearer {self.token}"}
        last_exc: Exception | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                return self._stream_once(headers, data, timeout)
            except _StreamRetryable as exc:
                if attempt == MAX_ATTEMPTS:
                    raise RuntimeError(
                        f"Free Pi chat -> HTTP {exc.status}: "
                        f"{exc.detail}") from exc
                last_exc = exc
                wait = _retry_wait(exc.headers, attempt)
                time.sleep(wait)
                continue
            except (http.client.HTTPException, TimeoutError,
                    OSError) as exc:
                if attempt == MAX_ATTEMPTS:
                    raise RuntimeError(
                        f"Free Pi chat -> network error: {exc}"
                        ) from exc
                last_exc = exc
                wait = _retry_wait(None, attempt)
                time.sleep(wait)
                continue
        else:  # pragma: no cover - the loop always returns/raises
            raise RuntimeError(f"Free Pi chat failed: {last_exc}")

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
