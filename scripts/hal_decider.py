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
action JSON the model returns. ``fetch`` waits out a cold
snapshot cache instead of dying on it: it polls the lock-free
``/v1/decider/prompt`` (which 503s NO_SNAPSHOT while the cache
is empty and never takes the RPC lock, so the poll can never
barge ahead of the planner's first cold collect the way a
snapshot fetch can) and only then fetches the snapshot — the
whole fetch phase is bounded by FETCH_BUDGET_S, and a daemon
that is down (connection refused) still fails fast at once.
``post`` validates the decision locally with the same validator
the daemon route uses, drops any suspend_job the recent journal
already shows suspended ok=1 with no resume since (the
stale-suspend 3171 -> 3174 guard — fail-open: a journal fetch
failure posts unguarded), then POSTs it with
``base_snapshot_tick`` (and ``base_loop_tick``) from the
snapshot it was decided from. The post keeps the short 30 s
timeout: only the fetch waits. The token is read from
``DFH_AGENT_TOKEN`` or ``<state-dir>/token`` and is never
printed or logged.

Exit codes: 0 ok, 1 a daemon/HTTP/token failure, 2 bad flags
or a decision that fails local validation.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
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

#: Snapshot fetch timeout (120 s): a fresh collect takes 30-40 s
#: on a mature fort (scratch 2026-12-05, routes_observe.py) — the
#: old 30 s timed out on 18 of 20 attempts there — so 120 s is
#: 3x headroom. It deliberately does NOT cover a cold collect
#: (minutes live): the prompt probe waits the cold window out
#: instead of sitting in a collect, so a snapshot fetch only
#: ever pays for a warm collect or the cached path (~2 ms).
#: The prompt, journal, and post calls keep the 30 s timeout:
#: they are cheap cache reads / a single inbox write, and a
#: slow one is a wedged daemon, not a cold cache.
SNAPSHOT_TIMEOUT_S = 120.0
REQUEST_TIMEOUT_S = 30.0

#: Total fetch-phase budget (240 s): the live cold window
#: (daemon resume -> warm snapshot cache) ran ~4 min (deploy
#: 2026-12-06 ~10:45 PT: resume 18:42:14 UTC, first decisions
#: ~18:46) to ~7 min (crash recovery ~11:18 PT: resume
#: 19:03:28 UTC, cache warm ~19:10:30). 240 s covers a visit
#: landing in the last 4 min of the window; a longer window
#: costs at most one missed visit (the next 5-min visit
#: retries) instead of a visit that spans the cadence. 240 s
#: fetch + the 30 s post + seconds for prompt/journal stays
#: inside the 300 s cron cadence, so the CLI's own blocking
#: never pushes a visit past the next tick; the cron's own
#: timeout is 900 s. The per-attempt timeouts are capped by
#: the remaining budget, so the phase can never overshoot it
#: by more than one attempt's timeout.
FETCH_BUDGET_S = 240.0

#: Poll interval while the cache is cold: the first tick lands
#: one planner interval (30 s) after daemon start and the cold
#: window is minutes, so 10 s polling is ~24 cheap probes max.
FETCH_POLL_INTERVAL_S = 10.0

#: The retryable cold-cache codes, one per endpoint: the prompt
#: route 503s NO_SNAPSHOT while _last_http_snapshot is empty,
#: the snapshot route 503s COLLECT_IN_PROGRESS while the
#: snapshot cache is still warming (loop running, no tick has
#: recorded one yet — including the pre-first-tick window,
#: snapshot-pre-tick-guard, 2026-12-07) or a collect holds
#: rpc_lock (planner-first-tick-deadlock, 2026-12-06). Any
#: other HTTP error fails the visit at once — retrying a 401
#: or a CATALOG_INCOMPLETE for 240 s would only burn the
#: visit. A timeout is retryable on either endpoint: it means
#: the server is busy collecting, not down.
RETRYABLE_PROMPT_CODES = frozenset({"NO_SNAPSHOT"})
RETRYABLE_SNAPSHOT_CODES = frozenset({"COLLECT_IN_PROGRESS"})


class FetchError(Exception):
    """A failed daemon request, raised by :func:`_request`.

    ``str(exc)`` is the legacy ``hal_decider: ...`` message the
    CLI has always printed (exit 1) — callers that fail fast
    raise ``SystemExit(str(exc))`` and the observable output is
    unchanged. ``kind``/``code`` let the fetch retry loop tell
    "daemon down" (connection refused — fail fast) from "daemon
    busy collecting" (a retryable 503 or a timeout — wait)."""

    def __init__(self, kind: str, message: str,
                 code: str | None = None,
                 status: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.code = code
        self.status = status


def _error_code(detail: object) -> str | None:
    """The daemon error code (``COLLECT_IN_PROGRESS``,
    ``NO_SNAPSHOT``, ...) out of a parsed error body, or None
    when the body is not the daemon's ``{"error": {"code":
    ...}}`` shape."""
    if not isinstance(detail, dict):
        return None
    error = detail.get("error")
    if not isinstance(error, dict):
        return None
    code = error.get("code")
    return code if isinstance(code, str) else None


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
             body: dict | None = None,
             timeout: float = REQUEST_TIMEOUT_S) -> dict:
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
        raise FetchError(
            "http",
            f"hal_decider: {method} {url} -> HTTP {exc.code}: "
            f"{json.dumps(detail)}",
            code=_error_code(detail), status=exc.code) from exc
    except (TimeoutError, socket.timeout) as exc:
        raise FetchError(
            "timeout",
            f"hal_decider: {method} {url} timed out after "
            f"{timeout:.0f}s") from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise FetchError(
                "timeout",
                f"hal_decider: {method} {url} timed out after "
                f"{timeout:.0f}s") from exc
        if isinstance(reason, ConnectionRefusedError):
            raise FetchError(
                "connection_refused",
                f"hal_decider: {method} {url} failed: {exc} "
                f"(daemon down — failing fast, no retry)") from exc
        raise FetchError(
            "unreachable",
            f"hal_decider: {method} {url} failed: {exc}") from exc


def _fetch_context(base: str, token: str, *,
                   budget: float = FETCH_BUDGET_S,
                   poll_interval: float = FETCH_POLL_INTERVAL_S,
                   snapshot_timeout: float = SNAPSHOT_TIMEOUT_S,
                   request_timeout: float = REQUEST_TIMEOUT_S,
                   sleep=time.sleep,
                   now=time.monotonic) -> tuple[dict, dict]:
    """Fetch (snapshot, prompt) with a bounded cold-cache wait.

    The prompt is probed FIRST: ``GET /v1/decider/prompt`` is a
    pure cache read — no rpc_lock, no collect — that 503s
    NO_SNAPSHOT while the snapshot cache is empty, so polling
    it can never barge ahead of the planner's first cold
    collect the way a snapshot fetch can (a snapshot fetch in
    the pre-first-tick window takes the free lock and runs its
    own cold collect, minutes on a mature fort, while the
    planner starves behind it — the snapshot route's pre-tick
    guard 503s that window now, so on NO_SNAPSHOT the worker
    also probes the snapshot route once per poll: a stale
    cache with a paused/stalled loop fresh-collects there and
    restashes the cache the prompt reads, while warming /
    tick-in-flight answers the retryable COLLECT_IN_PROGRESS.
    Once the prompt answers 200 the cache is warm and the snapshot fetch takes the cached
    path (~2 ms). A snapshot 503 COLLECT_IN_PROGRESS — or a
    timeout on either call — loops back to the prompt probe
    and waits, until the budget runs out. Connection refused
    (daemon down) and any non-retryable HTTP error fail the
    visit at once. Budget exhaustion raises SystemExit: the
    visit posts nothing, the loop keeps playing rule-only,
    and the next 5-min visit retries. ``sleep``/``now`` are
    injectable so the tests can run the loop on a fake clock.
    """
    deadline = now() + budget
    last_error: FetchError | None = None
    while True:
        remaining = deadline - now()
        if remaining <= 0:
            raise SystemExit(
                f"hal_decider: snapshot cache still cold after "
                f"{budget:.0f}s ({last_error}); no decision "
                f"this visit — the loop keeps playing rule-only, "
                f"the next visit retries")
        try:
            prompt = _request(
                "GET", f"{base}/v1/decider/prompt", token,
                timeout=min(request_timeout, remaining))
        except FetchError as exc:
            if exc.kind == "timeout" or (
                    exc.kind == "http"
                    and exc.code in RETRYABLE_PROMPT_CODES):
                last_error = exc
                if exc.code == "NO_SNAPSHOT":
                    # Cold or stale cache: the snapshot route is
                    # the one that can warm it (fresh collect +
                    # restash when the loop is paused/stalled;
                    # retryable 503 while warming or a tick is
                    # in flight). Its answer is not kept — the
                    # prompt is re-probed next poll and the
                    # snapshot re-fetched on the cached path, so
                    # the pair always describes the same tick.
                    remaining = deadline - now()
                    if remaining > 0:
                        try:
                            _request(
                                "GET", f"{base}/v1/snapshot",
                                token,
                                timeout=min(snapshot_timeout,
                                            max(remaining, 5.0)))
                        except FetchError as snap_exc:
                            if snap_exc.kind == "timeout" or (
                                    snap_exc.kind == "http"
                                    and snap_exc.code
                                    in RETRYABLE_SNAPSHOT_CODES):
                                last_error = snap_exc
                            else:
                                raise SystemExit(
                                    str(snap_exc)) from snap_exc
            else:
                # Connection refused (daemon down), a 401, a
                # CATALOG_INCOMPLETE: retrying cannot fix it
                # inside this visit — fail fast.
                raise SystemExit(str(exc)) from exc
        else:
            # The cache is warm: the snapshot's cached path
            # answers in milliseconds. The timeout still gets
            # the raised value — if the daemon restarted in
            # the gap between the two calls, this fetch takes
            # the fresh path, and a warm collect needs 30-40 s.
            remaining = deadline - now()
            try:
                snapshot = _request(
                    "GET", f"{base}/v1/snapshot", token,
                    timeout=min(snapshot_timeout,
                                max(remaining, 5.0)))
            except FetchError as exc:
                if exc.kind == "timeout" or (
                        exc.kind == "http"
                        and exc.code in RETRYABLE_SNAPSHOT_CODES):
                    last_error = exc
                else:
                    raise SystemExit(str(exc)) from exc
            else:
                return snapshot, prompt
        sleep(min(poll_interval, max(deadline - now(), 0.0)))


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
    snapshot, prompt = _fetch_context(base, token)
    try:
        journal = _request(
            "GET", f"{base}/v1/journal?limit={RECENT_DECISIONS}",
            token)
    except FetchError as exc:
        raise SystemExit(str(exc)) from exc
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
    except FetchError as exc:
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
    try:
        result = _request("POST", f"{base}/v1/decider/decision",
                          token, body=entry)
    except FetchError as exc:
        raise SystemExit(str(exc)) from exc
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
