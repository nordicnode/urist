#!/usr/bin/env python3
"""hal_decider — the HAL-side decider worker's thin CLI.

The decider worker is a Muse agent (spawned by the decider cron,
every 5 min to start); this script is its hands, not its brain.
It fetches the context HAL decides from and posts the decision
HAL makes — it decides NOTHING itself, and it NEVER calls
FreeInference or Free Pi (it imports neither provider module,
and no code path here makes an outbound call except to the
daemon's own HTTP API).

Usage (from the repo root, on the machine that runs the forts):

    .venv/bin/python scripts/hal_decider.py fetch
        [--daemon-url http://100.73.234.47:8766]
        [--state-dir ~/.config/df-agent-harness-scratch-s2]
    .venv/bin/python scripts/hal_decider.py post --file decision.json
        [--daemon-url ...] [--state-dir ...]
    .venv/bin/python scripts/hal_decider.py post --file -   # stdin

``fetch`` prints one JSON object: the snapshot tick + age, the
exact model prompt (system + user), and the recent journal
decisions, so the worker agent can decide up to the tick's
action budget (at most 6 actions, the model's own cap; the
planner's per-tick execution cap still applies) in the same
action JSON the model returns. ``post`` validates the decision
locally with the same validator the daemon route uses, then
POSTs it with ``base_snapshot_tick`` (and ``base_loop_tick``)
from the snapshot it was decided from. The token is read from
``DFH_AGENT_TOKEN`` or ``<state-dir>/token`` and is never
printed or logged.

Exit codes: 0 ok, 1 a daemon/HTTP/token failure, 2 bad flags
or a decision that fails local validation.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.decision_llm import (  # noqa: E402
    validate_decision_body,
)

#: The live S2 daemon (2026-12-04): HTTP 8766 on the Tailscale
#: address 100.73.234.47, token in the S2 state dir. The daemon
#: binds the Tailscale IP ONLY — http://127.0.0.1:8766 returns
#: nothing (verified live 2026-12-06) — so the default must be
#: the Tailscale address, not localhost. Scratch runs pass
#: --daemon-url / --state-dir explicitly; the default must never
#: silently point at a scratch daemon, or a HAL decision would
#: land on the wrong fort.
DAEMON_URL = "http://100.73.234.47:8766"
DEFAULT_STATE_DIR_NAME = "df-agent-harness-scratch-s2"

#: How many recent journal decisions fetch carries: enough to
#: see what the last ticks did, small enough to stay cheap.
RECENT_DECISIONS = 20


def default_state_dir() -> Path:
    """``~/.config/df-agent-harness-scratch-s2`` (or
    ``$XDG_CONFIG_HOME/df-agent-harness-scratch-s2``)."""
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / DEFAULT_STATE_DIR_NAME
    return Path.home() / ".config" / DEFAULT_STATE_DIR_NAME


def read_token(state_dir: Path) -> str:
    """The daemon bearer token: ``DFH_AGENT_TOKEN`` wins, else
    the ``token`` file in the state dir. The value is returned
    for the Authorization header only — never printed."""
    env = os.environ.get("DFH_AGENT_TOKEN")
    if env:
        return env.strip()
    path = state_dir / "token"
    try:
        token = path.read_text().strip()
    except OSError as exc:
        raise SystemExit(
            f"hal_decider: cannot read token file {path}: {exc}") from exc
    if not token:
        raise SystemExit(
            f"hal_decider: token file {path} is empty")
    return token


def _request(method: str, url: str, token: str,
             body: dict | None = None, timeout: float = 30.0) -> dict:
    headers = {"Authorization": f"Bearer {token}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8"))
        except Exception:  # noqa: BLE001 - raw status is the report
            detail = {"error": {"message": exc.reason}}
        raise SystemExit(
            f"hal_decider: {method} {url} -> HTTP {exc.code}: "
            f"{json.dumps(detail)}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(
            f"hal_decider: {method} {url} failed: {exc}") from exc


def cmd_fetch(args: argparse.Namespace) -> int:
    token = read_token(args.state_dir)
    base = args.daemon_url.rstrip("/")
    snapshot = _request("GET", f"{base}/v1/snapshot", token)
    prompt = _request("GET", f"{base}/v1/decider/prompt", token)
    journal = _request(
        "GET", f"{base}/v1/journal?limit={RECENT_DECISIONS}", token)
    out = {
        "snapshot_tick": snapshot.get("snapshot_tick"),
        "snapshot_age_s": snapshot.get("snapshot_age_s"),
        "loop_tick": snapshot.get("loop_tick"),
        "prompt": prompt,
        "recent_decisions": journal.get("decisions", []),
    }
    print(json.dumps(out, indent=2))
    return 0


def cmd_post(args: argparse.Namespace) -> int:
    if args.file == "-":
        raw = sys.stdin.read()
    else:
        try:
            raw = Path(args.file).read_text()
        except OSError as exc:
            print(f"hal_decider: cannot read {args.file}: {exc}",
                  file=sys.stderr)
            return 2
    try:
        body = json.loads(raw)
    except ValueError as exc:
        print(f"hal_decider: decision file is not valid JSON: {exc}",
              file=sys.stderr)
        return 2
    try:
        entry = validate_decision_body(body)
    except ValueError as exc:
        print(f"hal_decider: invalid decision: {exc}", file=sys.stderr)
        return 2
    token = read_token(args.state_dir)
    base = args.daemon_url.rstrip("/")
    result = _request("POST", f"{base}/v1/decider/decision",
                      token, body=entry)
    print(json.dumps(result, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    # The daemon/state-dir flags live on a shared parent parser
    # so they work before AND after the subcommand
    # (``hal_decider.py fetch --daemon-url ...`` reads naturally
    # in a cron line, and so does the global form).
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--daemon-url", default=DAEMON_URL,
        help="daemon base URL (default: the live S2 daemon)")
    common.add_argument(
        "--state-dir", type=Path, default=default_state_dir(),
        help="state dir holding the bearer token file")
    parser = argparse.ArgumentParser(
        description="HAL decider worker CLI (fetch context / post "
                    "a decision). Decides nothing itself.",
        parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("fetch", parents=[common],
                   help="print snapshot + prompt + "
                        "recent decisions as JSON")
    post = sub.add_parser("post", parents=[common],
                          help="POST a decision JSON file")
    post.add_argument("--file", required=True,
                      help="decision JSON file ('-' for stdin)")
    args = parser.parse_args(argv)
    if args.command == "fetch":
        return cmd_fetch(args)
    return cmd_post(args)


if __name__ == "__main__":
    raise SystemExit(main())
