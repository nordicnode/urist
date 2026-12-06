#!/usr/bin/env python3
"""Free Pi model-id flake probe (read-only on credentials).

Three probes, all against the real Free Pi endpoint with the real
JWT from ~/.free-pi/agent/jwt.txt (never written, never rotated):
  A. non-streaming rate: N calls asking for deepseek-v4.1-flash-1017
     with a tiny prompt and max_tokens=32 (a wrong-model serve can
     burn at most 32 tokens here, not 8192). Per call: requested /
     served / completion tokens / text? / response id / latency.
  B. alias check: N calls asking for deepseek-v4.1-flash (the
     client's DEFAULT_MODEL) — what served id does the alias
     resolve to? (Grounds the alias map in the fix.)
  C. streaming: stream=true calls — is the model field present on
     the FIRST chunk (fast-fail feasibility), does usage arrive
     (stream_options include_usage), and does an early close abort
     the generation?
Plus a read-only GET /me (handle/tier) and one raw call dumping
response headers (is the served id visible anywhere but the body?).

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \\
    proof/freepi-model-id-flake/probe_rate.py --out <jsonl>
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness.freepi import (  # noqa: E402
    FREEPI_BASE,
    JWT_PATH,
    FreePiClient,
    _post_json,
)

TINY_PROMPT = [
    {"role": "user",
     "content": "Reply with exactly the single word OK and nothing else."},
]


def _dump_headers(out) -> None:
    """One raw non-streaming call, dumping response headers."""
    token = JWT_PATH.read_text().strip()
    body = {"model": "deepseek-v4.1-flash-1017",
            "messages": TINY_PROMPT,
            "temperature": 0.2, "max_tokens": 32}
    data = json.dumps(body).encode()
    headers = {"content-type": "application/json",
               "authorization": f"Bearer {token}"}
    status, resp_headers, raw = _post_json(
        FREEPI_BASE, "/v1/chat/completions", headers, data,
        "POST", 60, "Free Pi probe")
    payload = json.loads(raw.decode())
    rec = {"probe": "headers", "status": status,
           "headers": dict(resp_headers),
           "body_keys": sorted(payload.keys()),
           "model": payload.get("model"),
           "id": payload.get("id"),
           "usage": payload.get("usage"),
           "content": ((payload.get("choices") or [{}])[0]
                       .get("message", {}).get("content"))}
    out.write(json.dumps(rec) + "\n")
    out.flush()
    print(f"headers probe: status={status} model={rec['model']} "
          f"keys={rec['body_keys']}", flush=True)


def _me(out) -> None:
    token = JWT_PATH.read_text().strip()
    headers = {"authorization": f"Bearer {token}"}
    try:
        status, _h, raw = _post_json(
            FREEPI_BASE, "/me", headers, None, "GET", 30,
            "Free Pi /me")
        body = json.loads(raw.decode())
        rec = {"probe": "me", "status": status, "body": body}
    except Exception as exc:  # noqa: BLE001 - probe must not die here
        rec = {"probe": "me", "error": str(exc)[:200]}
    out.write(json.dumps(rec) + "\n")
    out.flush()
    print(f"/me: {rec}", flush=True)


def _rate(out, model: str, n: int, label: str) -> None:
    client = FreePiClient(model)
    for i in range(1, n + 1):
        started = time.monotonic()
        try:
            res = client.chat_full(TINY_PROMPT, timeout=120,
                                   max_tokens=32)
            rec = {"probe": label, "i": i, "requested": model,
                   "served": res.get("model"),
                   "content": res.get("content"),
                   "has_text": isinstance(res.get("content"), str)
                   and bool(res.get("content")),
                   "usage": res.get("usage"),
                   "id": res.get("id"),
                   "latency_s": round(time.monotonic() - started, 3)}
        except Exception as exc:  # noqa: BLE001 - record, continue
            rec = {"probe": label, "i": i, "requested": model,
                   "error": str(exc)[:300],
                   "latency_s": round(time.monotonic() - started, 3)}
        out.write(json.dumps(rec) + "\n")
        out.flush()
        print(f"{label} {i}/{n}: served={rec.get('served')} "
              f"ctok={(rec.get('usage') or {}).get('completion_tokens')} "
              f"text={rec.get('has_text')} "
              f"err={rec.get('error', '')[:60]}", flush=True)
        time.sleep(2)


def _stream_probe(out) -> None:
    """Streaming feasibility: first-chunk model, usage, early abort.

    Uses _post_json? No — streaming needs the raw response object,
    so this probe builds its own http.client call mirroring
    freepi._post_json's proxy handling, reading SSE chunks.
    """
    import http.client
    import ssl
    import urllib.parse
    import urllib.request

    from dfagent_harness.freepi import _proxy_for

    token = JWT_PATH.read_text().strip()
    body = {"model": "deepseek-v4.1-flash-1017",
            "messages": TINY_PROMPT,
            "temperature": 0.2, "max_tokens": 32, "stream": True,
            "stream_options": {"include_usage": True}}
    data = json.dumps(body).encode()
    base = urllib.parse.urlsplit(FREEPI_BASE)
    host = base.hostname or ""
    proxy = _proxy_for(host)
    context = ssl.create_default_context()

    def _conn():
        if proxy is None:
            return http.client.HTTPSConnection(
                host, 443, timeout=60, context=context)
        proxy_host, proxy_port, proxy_auth = proxy
        conn = http.client.HTTPSConnection(
            proxy_host, proxy_port, timeout=60, context=context)
        tunnel: dict[str, str] = {}
        if proxy_auth is not None:
            tunnel["Proxy-Authorization"] = proxy_auth
        conn.set_tunnel(host, 443, headers=tunnel)
        return conn

    # C1: full stream, record first-chunk model + final usage.
    for label, early_abort in (("stream-full", False),
                               ("stream-abort", True)):
        started = time.monotonic()
        conn = _conn()
        try:
            conn.putrequest("POST", "/v1/chat/completions")
            conn.putheader("content-type", "application/json")
            conn.putheader("authorization", f"Bearer {token}")
            conn.putheader("content-length", str(len(data)))
            conn.endheaders(data)
            resp = conn.getresponse()
            first_model = None
            chunks = 0
            content_parts: list[str] = []
            usage = None
            buf = b""
            while True:
                piece = resp.read1(4096) if hasattr(resp, "read1") \
                    else resp.read(4096)
                if not piece:
                    break
                buf += piece
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line = line.strip()
                    if not line.startswith(b"data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == b"[DONE]":
                        continue
                    try:
                        evt = json.loads(payload.decode())
                    except ValueError:
                        continue
                    chunks += 1
                    if first_model is None:
                        first_model = evt.get("model")
                    for ch in evt.get("choices") or []:
                        delta = ch.get("delta") or {}
                        if delta.get("content"):
                            content_parts.append(delta["content"])
                    if evt.get("usage"):
                        usage = evt["usage"]
                if early_abort and first_model is not None:
                    break
            rec = {"probe": label, "status": resp.status,
                   "first_chunk_model": first_model,
                   "chunks_seen": chunks,
                   "content": "".join(content_parts),
                   "usage": usage,
                   "aborted_early": early_abort,
                   "latency_s": round(time.monotonic() - started, 3)}
        except Exception as exc:  # noqa: BLE001 - record, continue
            rec = {"probe": label, "error": str(exc)[:300],
                   "latency_s": round(time.monotonic() - started, 3)}
        finally:
            conn.close()
        out.write(json.dumps(rec) + "\n")
        out.flush()
        print(f"{label}: {rec}", flush=True)
        time.sleep(2)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--rate-n", type=int, default=20)
    ap.add_argument("--alias-n", type=int, default=5)
    ap.add_argument("--skip-stream", action="store_true")
    args = ap.parse_args()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "a") as out:
        _me(out)
        _dump_headers(out)
        _rate(out, "deepseek-v4.1-flash-1017", args.rate_n, "rate")
        _rate(out, "deepseek-v4.1-flash", args.alias_n, "alias")
        if not args.skip_stream:
            _stream_probe(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
