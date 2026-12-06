#!/usr/bin/env python3
"""Leg proof for freepi-fallback-alias: the flipped Free Pi fallback
leg, through decision_llm._chat_once, against the real Free Pi
endpoint.

Calls _chat_once(FREEPI_PROVIDER, tiny prompt, timeout) N times.
FREEPI_PROVIDER.model is the alias after the flip, so each call
asks for `deepseek-v4.1-flash`. The served id is captured by a
recording wrapper around decision_llm.served_model_acceptable
(probe-only instrumentation: it delegates to the real function,
it changes no behaviour). A call that returns content proves the
leg accepted the serve; a model_mismatch raise proves the check
caught a wrong serve — either way the served id is recorded.

Read-only on credentials (the JWT is read fresh by _chat_once,
never written or rotated); the live FreeInference key is never
touched.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \
    proof/freepi-fallback-alias/probe_leg.py --out <jsonl> [--n 5]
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

from dfagent_harness import decision_llm  # noqa: E402
from dfagent_harness.decision_llm import (  # noqa: E402
    FREEPI_PROVIDER,
    ModelCallError,
    _chat_once,
)

TINY_PROMPT = [
    {"role": "user",
     "content": "Reply with exactly the single word OK and nothing else."},
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--n", type=int, default=5)
    args = ap.parse_args()

    seen: list[dict] = []
    real_check = decision_llm.served_model_acceptable

    def recording(requested, served):
        seen.append({"requested": requested, "served": served})
        return real_check(requested, served)

    decision_llm.served_model_acceptable = recording
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"FREEPI_PROVIDER.model={FREEPI_PROVIDER.model} "
          f"decider={FREEPI_PROVIDER.decider}", flush=True)
    with open(out_path, "a") as out:
        for i in range(1, args.n + 1):
            seen.clear()
            started = time.monotonic()
            try:
                content, response_id = _chat_once(
                    FREEPI_PROVIDER, TINY_PROMPT, timeout=120)
                check = seen[-1] if seen else {}
                rec = {"probe": "leg", "i": i,
                       "requested": FREEPI_PROVIDER.model,
                       "served": check.get("served"),
                       "acceptable": check.get("served") is not None
                       and real_check(FREEPI_PROVIDER.model,
                                      check.get("served")),
                       "content": content,
                       "has_text": isinstance(content, str)
                       and bool(content),
                       "id": response_id,
                       "latency_s": round(time.monotonic() - started, 3)}
            except ModelCallError as exc:
                check = seen[-1] if seen else {}
                rec = {"probe": "leg", "i": i,
                       "requested": FREEPI_PROVIDER.model,
                       "served": check.get("served"),
                       "error": exc.reason, "detail": exc.detail,
                       "latency_s": round(time.monotonic() - started, 3)}
            except Exception as exc:  # noqa: BLE001 - record, continue
                rec = {"probe": "leg", "i": i,
                       "requested": FREEPI_PROVIDER.model,
                       "error": f"{type(exc).__name__}: {exc}"[:300],
                       "latency_s": round(time.monotonic() - started, 3)}
            out.write(json.dumps(rec) + "\n")
            out.flush()
            print(f"leg {i}/{args.n}: served={rec.get('served')} "
                  f"text={rec.get('has_text')} "
                  f"err={rec.get('error', '')[:80]}", flush=True)
            time.sleep(2)
    decision_llm.served_model_acceptable = real_check
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
