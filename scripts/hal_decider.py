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
locally with the same validator the daemon route uses, drops any
suspend_job the recent journal already shows suspended ok=1
with no resume since (the stale-suspend 3171 -> 3174 guard —
fail-open: a journal fetch failure posts unguarded), then POSTs
it with ``base_snapshot_tick`` (and ``base_loop_tick``)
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


def drop_already_suspended(
        actions: list, recent_decisions: list
        ) -> tuple[list, list]:
    """Drop suspend_job actions the recent journal already shows
    suspended ok=1 with no resume since — the live 3171 -> 3174
    shape (the rule suspended GatherPlants #16426 for unit #4912
    ok=1; HAL re-posted the same suspend minutes later and it
    failed stale). Returns (kept, dropped), in the posted order.

    Only the LATEST ok outcome per job id counts (newest first
    by journal id, so a resume after a suspend keeps the action
    and a failed suspend never drops a retry). A failed suspend
    (ok False), a backoff row (ok None), or no history at all
    keeps the action — live 3202/3204/3205 had no prior row, and
    the daemon-side already-gone reclassification is the backstop
    for those. Resume actions are never dropped: re-suspending
    is a no-op, re-resuming is not the guard's business.
    Malformed rows (not a dict, no dict kwargs, a non-int job
    id) are ignored, never fatal — the guard must not lose a
    decision over a weird journal row."""
    # Live journal shapes (caught by the live guard check,
    # 2026-12-06): the journal returns ``ok`` as JSON 1/0 (int),
    # not a bool, so ``is True`` skipped every live row; and a
    # posted action carries the TYPED id (``job_144``), while the
    # journal stores the validator-normalised bare int (144).
    # Both sides are normalised here, so the guard works on the
    # shapes the wire actually carries, not just the test shapes.
    def _norm_jid(value: object) -> int | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value if value >= 0 else None
        if isinstance(value, str) and value.startswith("job_"):
            rest = value[4:]
            if rest.isdigit():
                return int(rest)
        return None

    def _row_ok(value: object) -> bool:
        # JSON 1 / Python True both mean ok; 0 / False / None do
        # not (a failed suspend never drops a retry, a backoff
        # row has ok None).
        return value is True or value == 1

    latest: dict[int, bool] = {}
    rows = [r for r in (recent_decisions or [])
            if isinstance(r, dict)]

    def _row_id(row: dict) -> int:
        rid = row.get("id")
        return (rid if isinstance(rid, int)
                and not isinstance(rid, bool) else -1)

    for row in sorted(rows, key=_row_id, reverse=True):
        if row.get("action") not in ("suspend_job", "resume_job"):
            continue
        if not _row_ok(row.get("ok")):
            continue
        kwargs = row.get("kwargs")
        if not isinstance(kwargs, dict):
            continue
        jid = _norm_jid(kwargs.get("job_id"))
        if jid is None:
            continue
        if jid not in latest:
            latest[jid] = row["action"] == "suspend_job"
    kept: list = []
    dropped: list = []
    for action in actions or []:
        if not isinstance(action, dict):
            kept.append(action)
            continue
        kwargs = action.get("kwargs")
        jid = (_norm_jid(kwargs.get("job_id"))
               if isinstance(kwargs, dict) else None)
        if (action.get("action") == "suspend_job"
                and jid is not None
                and latest.get(jid) is True):
            dropped.append(action)
        else:
            kept.append(action)
    return kept, dropped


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
    # Already-suspended guard (stale-suspend, live 3171 -> 3174):
    # drop a suspend the recent journal already shows suspended
    # ok=1 with no resume since. Fail-open: a journal fetch that
    # fails posts the decision as-is — the daemon-side already-gone
    # reclassification is the backstop, and a guard outage must
    # never lose a decision.
    try:
        journal = _request(
            "GET", f"{base}/v1/journal?limit={RECENT_DECISIONS}",
            token)
    except SystemExit as exc:
        print(f"hal_decider: journal guard unavailable ({exc}); "
              f"posting unguarded", file=sys.stderr)
        kept, dropped = entry["actions"], []
    else:
        # A non-object journal response is a guard outage too:
        # post unguarded rather than dying on the shape.
        if isinstance(journal, dict):
            kept, dropped = drop_already_suspended(
                entry["actions"], journal.get("decisions", []))
        else:
            print("hal_decider: journal guard unavailable "
                  "(journal response is not an object); posting "
                  "unguarded", file=sys.stderr)
            kept, dropped = entry["actions"], []
    if dropped:
        for action in dropped:
            kwargs = action.get("kwargs") or {}
            _jid = kwargs.get("job_id")
            _label = (f"job_{_jid}" if isinstance(_jid, int)
                      and not isinstance(_jid, bool) else _jid)
            print(f"hal_decider: dropping already-suspended "
                  f"suspend_job {_label} "
                  f"(journal shows it suspended with no resume "
                  f"since)", file=sys.stderr)
        entry = {**entry, "actions": kept}
    if not kept:
        print("hal_decider: every action was already suspended; "
              "nothing posted (the daemon falls back to the rule "
              "engine this tick)", file=sys.stderr)
        return 0
    result = _request("POST", f"{base}/v1/decider/decision",
                      token, body=entry)
    print(json.dumps(result, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    # The daemon/state-dir flags live on a shared parent parser
    # so they work before AND after the subcommand
    # (``hal_decider.py fetch --daemon-url ...`` reads naturally
    # in a cron line, and so does the global form).
    # Argparse gotcha (live 2026-12-06): a subparser that shares
    # the parent's arguments applies its own DEFAULTS when it
    # runs, clobbering values parsed before the subcommand — the
    # CLI silently used the live S2 daemon + token even when
    # --daemon-url/--state-dir named the scratch stack, and four
    # scratch decisions were posted to the live daemon (one
    # executed there as a failed suspend, live row 3279; the
    # others were replaced/stale, no game effect). The subparser
    # copies therefore use default=SUPPRESS: a flag given after
    # the subcommand sets it, an absent one contributes nothing,
    # and the pre-subcommand value survives.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--daemon-url", default=DAEMON_URL,
        help="daemon base URL (default: the live S2 daemon)")
    common.add_argument(
        "--state-dir", type=Path, default=default_state_dir(),
        help="state dir holding the bearer token file")
    common_sub = argparse.ArgumentParser(add_help=False)
    common_sub.add_argument(
        "--daemon-url", default=argparse.SUPPRESS,
        help="daemon base URL (default: the live S2 daemon)")
    common_sub.add_argument(
        "--state-dir", type=Path, default=argparse.SUPPRESS,
        help="state dir holding the bearer token file")
    parser = argparse.ArgumentParser(
        description="HAL decider worker CLI (fetch context / post "
                    "a decision). Decides nothing itself.",
        parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("fetch", parents=[common_sub],
                   help="print snapshot + prompt + "
                        "recent decisions as JSON")
    post = sub.add_parser("post", parents=[common_sub],
                          help="POST a decision JSON file")
    post.add_argument("--file", required=True,
                      help="decision JSON file ('-' for stdin)")
    args = parser.parse_args(argv)
    if args.command == "fetch":
        return cmd_fetch(args)
    return cmd_post(args)


if __name__ == "__main__":
    raise SystemExit(main())
