#!/usr/bin/env python3
"""hal_diary — the HAL-side diary worker's thin CLI.

The diary worker is a Muse agent (spawned by the diary cron,
every 15 min to start); this script is its hands, not its
brain. It fetches the day the worker owes and the prompt the
worker writes from, and posts the entry (or a GAP) the worker
composes — it writes NO prose itself, decides NO game action,
and it NEVER calls FreeInference or Free Pi (it imports
neither provider module, and no code path here makes an
outbound call except to the daemon's own HTTP API).

Usage (from the repo root, on the machine that runs the forts):

    .venv/bin/python scripts/hal_diary.py pending
        [--daemon-url http://100.73.234.47:8766]
        [--state-dir ~/.config/df-agent-harness-scratch-s2]
    .venv/bin/python scripts/hal_diary.py feed [--date YYYY-MM-DD]
        [--daemon-url ...] [--state-dir ...]
    .venv/bin/python scripts/hal_diary.py post --file entry.json
        [--daemon-url ...] [--state-dir ...]
    .venv/bin/python scripts/hal_diary.py gap --date YYYY-MM-DD
        --reason "..." [--daemon-url ...] [--state-dir ...]

``pending`` prints the days owed, oldest first. ``feed``
prints one JSON object: the date, whether the feed is
writable (and why not), and the exact prompt messages
(system + user) the DeepSeek writer would have written from
— the worker composes the entry from those facts and
nothing else. ``post`` takes ``{"date": ..., "body": ...}``
and shape-checks it locally (the daemon's validator is
authoritative: a rejected entry returns 422 and the daemon
has already written the GAP marker). ``gap`` posts an
explicit GAP marker for a day the worker cannot write
honestly. The token is read from ``DFH_AGENT_TOKEN`` or
``<state-dir>/token`` and is never printed or logged.

Exit codes: 0 ok, 1 a daemon/HTTP/token failure, 2 bad flags
or an entry that fails local shape validation.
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

from dfagent_harness.diary import (  # noqa: E402
    validate_hal_entry_body,
    validate_hal_gap_body,
)

#: The live S2 daemon (2026-12-04): HTTP 8766 on the Tailscale
#: address 100.73.234.47, token in the S2 state dir. The daemon
#: binds the Tailscale IP ONLY — http://127.0.0.1:8766 returns
#: nothing (verified live 2026-12-06) — so the default must be
#: the Tailscale address, not localhost. Scratch runs pass
#: --daemon-url / --state-dir explicitly; the default must never
#: silently point at a scratch daemon, or a HAL entry would land
#: on the wrong fort's diary.
DAEMON_URL = "http://100.73.234.47:8766"
DEFAULT_STATE_DIR_NAME = "df-agent-harness-scratch-s2"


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
            f"hal_diary: cannot read token file {path}: {exc}") from exc
    if not token:
        raise SystemExit(
            f"hal_diary: token file {path} is empty")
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
            f"hal_diary: {method} {url} -> HTTP {exc.code}: "
            f"{json.dumps(detail)}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(
            f"hal_diary: {method} {url} failed: {exc}") from exc


def cmd_pending(args: argparse.Namespace) -> int:
    token = read_token(args.state_dir)
    base = args.daemon_url.rstrip("/")
    out = _request("GET", f"{base}/v1/diary/pending", token)
    print(json.dumps(out, indent=2))
    return 0


def cmd_feed(args: argparse.Namespace) -> int:
    token = read_token(args.state_dir)
    base = args.daemon_url.rstrip("/")
    url = f"{base}/v1/diary/feed"
    if args.date:
        url += f"?date={args.date}"
    out = _request("GET", url, token)
    print(json.dumps(out, indent=2))
    return 0


def cmd_post(args: argparse.Namespace) -> int:
    if args.file == "-":
        raw = sys.stdin.read()
    else:
        try:
            raw = Path(args.file).read_text()
        except OSError as exc:
            print(f"hal_diary: cannot read {args.file}: {exc}",
                  file=sys.stderr)
            return 2
    try:
        body = json.loads(raw)
    except ValueError as exc:
        print(f"hal_diary: entry file is not valid JSON: {exc}",
              file=sys.stderr)
        return 2
    try:
        date, text = validate_hal_entry_body(body)
    except ValueError as exc:
        print(f"hal_diary: invalid entry: {exc}", file=sys.stderr)
        return 2
    token = read_token(args.state_dir)
    base = args.daemon_url.rstrip("/")
    result = _request("POST", f"{base}/v1/diary/entry",
                      token, body={"date": date, "body": text})
    print(json.dumps(result, indent=2))
    return 0


def cmd_gap(args: argparse.Namespace) -> int:
    try:
        date, reason = validate_hal_gap_body(
            {"date": args.date, "reason": args.reason})
    except ValueError as exc:
        print(f"hal_diary: invalid gap: {exc}", file=sys.stderr)
        return 2
    token = read_token(args.state_dir)
    base = args.daemon_url.rstrip("/")
    result = _request("POST", f"{base}/v1/diary/gap",
                      token, body={"date": date, "reason": reason})
    print(json.dumps(result, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    # The daemon/state-dir flags live on a shared parent parser
    # so they work before AND after the subcommand
    # (``hal_diary.py pending --daemon-url ...`` reads naturally
    # in a cron line, and so does the global form).
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--daemon-url", default=DAEMON_URL,
        help="daemon base URL (default: the live S2 daemon)")
    common.add_argument(
        "--state-dir", type=Path, default=default_state_dir(),
        help="state dir holding the bearer token file")
    parser = argparse.ArgumentParser(
        description="HAL diary worker CLI (pending days / feed / "
                    "post an entry / gap a day). Writes no prose "
                    "itself.",
        parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pending", parents=[common],
                   help="print the diary days owed, oldest first")
    feed = sub.add_parser("feed", parents=[common],
                          help="print one day's prompt messages")
    feed.add_argument("--date", default=None,
                      help="diary date YYYY-MM-DD (default: "
                           "oldest pending day)")
    post = sub.add_parser("post", parents=[common],
                          help="POST an entry JSON file")
    post.add_argument("--file", required=True,
                      help="entry JSON file ('-' for stdin)")
    gap = sub.add_parser("gap", parents=[common],
                         help="POST a GAP marker for a day")
    gap.add_argument("--date", required=True,
                     help="diary date YYYY-MM-DD")
    gap.add_argument("--reason", required=True,
                     help="why the day cannot be written honestly")
    args = parser.parse_args(argv)
    if args.command == "pending":
        return cmd_pending(args)
    if args.command == "feed":
        return cmd_feed(args)
    if args.command == "post":
        return cmd_post(args)
    return cmd_gap(args)


if __name__ == "__main__":
    raise SystemExit(main())
