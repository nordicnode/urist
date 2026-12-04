#!/usr/bin/env python3
"""lp26_focus_watch — watch a need's focus on the scratch fort until
it crosses the relief threshold.

The LP-26 relief rules (stress_relief.craft_step / cook_step)
fire only when the worst focus for their need is at or below
NEED_FOCUS_DEEP (-20000). On Udibendok at 238-07-23 the deepest
CraftObject focus is -15150 — the rules are silent until the
fort plays forward and the need deepens. This script polls the
scratch daemon's ``GET /v1/units?kind=citizens&fresh=1`` (the
full collect, which carries each citizen's needs list), prints
one timestamped reading per poll, and exits 0 the moment the
deepest focus for the watched need crosses the threshold.

Usage (defaults target the scratch daemon):

    .venv/bin/python scripts/lp26_focus_watch.py --once
        # one reading: deepest CraftObject focus right now
    .venv/bin/python scripts/lp26_focus_watch.py
        # poll every 60 s until CraftObject <= -20000
    .venv/bin/python scripts/lp26_focus_watch.py --need EatGoodMeal
    .venv/bin/python scripts/lp26_focus_watch.py --timeout 3600
        # give up after 1 h (exit 2)

The bearer token resolves as: --token, then DFH_AGENT_TOKEN,
then ``<state-dir>/token`` (the scratch daemon's own token
file). A reading is one line on stdout, so the output can be
tailed or tee'd to a log; failures go to stderr. Exit codes:
0 crossed, 1 fetch/parse failure (3 in a row), 2 timeout
without crossing (or bad --interval/--timeout), 3 --once and
not crossed.

A fresh collect every poll is a paused read — safe while the
game runs — but it is a full units collect, so do not poll
faster than ~30 s: the daemon's poller already saturates the
RPC server at ~40%, and this watch is not the thing that
should tip it over.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.stress_relief import (  # noqa: E402
    NEED_FOCUS_DEEP,
    worst_need_focus,
)

#: Default scratch daemon URL and state dir. Must match
#: scripts/scratch_daemon.py (DEFAULT_HTTP_PORT,
#: default_state_dir) — the watch is the read side of that
#: setup, and a drifted default here would poll the wrong
#: daemon or read the wrong token file.
DEFAULT_URL = "http://127.0.0.1:8770"
DEFAULT_STATE_DIR = Path.home() / ".config" / "df-agent-harness-scratch"

DEFAULT_NEED = "CraftObject"
DEFAULT_INTERVAL_S = 60.0
MAX_CONSECUTIVE_FAILURES = 3


def parse_units_payload(payload) -> list[dict]:
    """Citizen records from a ``/v1/units`` payload.

    Returns [{id, name, needs: [{need, focus}, ...]}, ...] in
    payload order. A non-dict payload or a non-list ``units``
    raises ValueError — the shape changed or the response is
    not a units payload, and silently reporting "no crossing"
    would be a false negative. Individual records are
    fail-soft like stress_relief.worst_need_focus: a non-dict
    unit is skipped, a unit without a needs list keeps an
    empty one, and a need entry without a str name or a
    non-bool int focus is skipped (a bool focus is not an int
    focus — same rule as stress_relief._is_int).
    """
    if not isinstance(payload, dict):
        raise ValueError(f"units payload must be a dict, "
                         f"got {type(payload).__name__}")
    units = payload.get("units")
    if not isinstance(units, list):
        raise ValueError(f"units payload['units'] must be a list, "
                         f"got {type(units).__name__}")
    out = []
    for rec in units:
        if not isinstance(rec, dict):
            continue
        needs = rec.get("needs")
        kept = []
        if isinstance(needs, list):
            for entry in needs:
                if not isinstance(entry, dict):
                    continue
                name = entry.get("need")
                focus = entry.get("focus")
                if not isinstance(name, str):
                    continue
                if not isinstance(focus, int) \
                        or isinstance(focus, bool):
                    continue
                kept.append({"need": name, "focus": focus})
        out.append({
            "id": rec.get("id"),
            "name": rec.get("name"),
            "needs": kept,
        })
    return out


def resolve_token(state_dir: Path | str,
                  explicit: str | None = None) -> str | None:
    """Bearer token: --token, then DFH_AGENT_TOKEN, then the
    state dir's token file. None when no token exists anywhere
    (the daemon may run --no-auth). An empty/whitespace token
    file reads as None, never as an empty bearer value.
    """
    if explicit:
        return explicit
    env = os.environ.get("DFH_AGENT_TOKEN")
    if env:
        return env
    try:
        token = (Path(state_dir) / "token").read_text(
            encoding="utf-8").strip()
    except OSError:
        return None
    return token or None


def fetch_units(base_url: str, token: str | None,
                timeout: float = 30.0) -> dict:
    """GET /v1/units?kind=citizens&fresh=1. Returns the parsed
    JSON dict. Raises RuntimeError on an HTTP error, a
    non-JSON body, or a JSON body that is not an object — the
    caller counts consecutive failures and gives up after
    MAX_CONSECUTIVE_FAILURES.
    """
    url = base_url.rstrip("/") + "/v1/units?kind=citizens&fresh=1"
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            f"GET {url} -> HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError(f"GET {url} failed: {exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError(
            f"GET {url} returned non-JSON") from exc
    if not isinstance(data, dict):
        raise RuntimeError(
            f"GET {url} returned a non-object JSON value")
    return data


def sample_line(citizens: list[dict], need: str) -> str:
    """One reading line: UTC time, deepest focus for the need
    with its citizen, then every citizen's focus for the need
    (``id:focus``, ``-`` when the citizen has no such need).
    Citizens are sorted by id for stable output; a citizen
    without an int id sorts last.
    """
    focus, citizen = worst_need_focus(citizens, need)
    per = []
    for rec in sorted(
            citizens,
            key=lambda r: (0, r["id"])
            if isinstance(r.get("id"), int)
            and not isinstance(r.get("id"), bool)
            else (1, 0)):
        found = None
        for entry in rec.get("needs") or []:
            if entry.get("need") == need:
                found = entry.get("focus")
                break
        per.append(f"{rec.get('id')}:{found if found is not None else '-'}")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if focus is None:
        return (f"{now} {need}: no citizen carries this need "
                f"| {' '.join(per)}")
    who = (citizen.get("name") or f"#{citizen.get('id')}"
           if isinstance(citizen, dict) else "?")
    return (f"{now} {need} deepest {focus} ({who}) "
            f"| {' '.join(per)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Watch a need's focus on the scratch fort "
                    "until it crosses the LP-26 relief threshold.")
    parser.add_argument("--url", default=DEFAULT_URL,
                        help="daemon base URL "
                             f"(default {DEFAULT_URL})")
    parser.add_argument("--state-dir", default=None,
                        help="state dir holding the token file "
                             "(default ~/.config/df-agent-harness-scratch)")
    parser.add_argument("--token", default=None,
                        help="bearer token (default: DFH_AGENT_TOKEN, "
                             "then <state-dir>/token)")
    parser.add_argument("--need", default=DEFAULT_NEED,
                        help=f"need to watch (default {DEFAULT_NEED})")
    parser.add_argument("--threshold", type=int,
                        default=NEED_FOCUS_DEEP,
                        help="cross when deepest focus <= this "
                             f"(default {NEED_FOCUS_DEEP})")
    parser.add_argument("--interval", type=float,
                        default=DEFAULT_INTERVAL_S,
                        help="seconds between polls "
                             f"(default {DEFAULT_INTERVAL_S:g})")
    parser.add_argument("--timeout", type=float, default=0,
                        help="give up after N seconds (default 0: "
                             "no timeout)")
    parser.add_argument("--once", action="store_true",
                        help="one reading, then exit (0 crossed, "
                             "3 not crossed)")
    args = parser.parse_args(argv)
    if args.interval <= 0:
        print("lp26_focus_watch: --interval must be > 0 "
              f"(got {args.interval})", file=sys.stderr)
        return 2
    if args.timeout < 0:
        print("lp26_focus_watch: --timeout must be >= 0 "
              f"(got {args.timeout})", file=sys.stderr)
        return 2
    state_dir = Path(args.state_dir).expanduser() \
        if args.state_dir else DEFAULT_STATE_DIR
    token = resolve_token(state_dir, args.token)
    start = time.monotonic()
    failures = 0
    while True:
        try:
            citizens = parse_units_payload(
                fetch_units(args.url, token))
            failures = 0
        except (RuntimeError, ValueError) as exc:
            failures += 1
            print(f"lp26_focus_watch: {exc} "
                  f"({failures}/{MAX_CONSECUTIVE_FAILURES})",
                  file=sys.stderr)
            if failures >= MAX_CONSECUTIVE_FAILURES:
                return 1
            time.sleep(min(args.interval, 10.0))
            continue
        focus, citizen = worst_need_focus(citizens, args.need)
        print(sample_line(citizens, args.need), flush=True)
        if focus is not None and focus <= args.threshold:
            who = (citizen.get("name") or f"#{citizen.get('id')}"
                   if isinstance(citizen, dict) else "?")
            print(f"lp26_focus_watch: CROSSED — {args.need} "
                  f"deepest {focus} ({who}) <= {args.threshold}",
                  flush=True)
            return 0
        if args.once:
            return 3
        if args.timeout > 0 and \
                time.monotonic() - start >= args.timeout:
            print(f"lp26_focus_watch: TIMEOUT after "
                  f"{args.timeout:g}s without crossing "
                  f"{args.threshold}", file=sys.stderr)
            return 2
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
