#!/usr/bin/env python3
"""fort_watch — the LP-19 fort-fall watcher service entrypoint.

Polls ``journal.db`` for new ``game_over`` events (the daemon's
LP-16 fall signal) and resurrects the fort through the supervisor
— ``systemctl restart urist-df-main.service`` — with the
resurrection-count guard from ``dfagent_harness.fort_reload``.
After a restart it verifies the reload (``GET /v1/status`` shows
citizens > 0) and resumes the planner loop (``POST
/v1/control/daemon/resume``), because the daemon restarts fresh
with ``loop_paused`` persisted True by the LP-16 stop and a
resurrected fort would otherwise sit paused forever.

This script owns no game state and touches no game: it reads the
journal, runs systemctl, and talks to the daemon's HTTP API.
It never kills DF itself and never fights the supervisor — the
restart goes through the supervisor's own unit, and run_df.py
owns the reload sequence (stale-DF kill, pinned-save load, pause
verification, pid watch).

Usage (as root, like the rest of the supervised stack)::

    fort_watch.py run [--state-dir DIR] [--save SAVE]
                      [--poll-interval S] [--once]
    fort_watch.py reset --save SAVE [--state-dir DIR]
    fort_watch.py status [--save SAVE] [--state-dir DIR]

``run`` is the systemd service (``urist-fort-watch.service``).
``reset`` is the deliberate coordinator reset of the guard/count
(the only way a guard-tripped save resurrects again). ``status``
prints the state plus unhandled falls as JSON.

First-run baseline: when no state file exists yet (or the
existing one is unreadable), the watcher records the newest
existing ``game_over`` id as handled and resurrects nothing —
falls that predate the watcher were already handled by hand,
and installing the watcher must not immediately restart a fort
that is already back up.

Eval runs: stop the watcher unit first (``systemctl stop
urist-fort-watch.service``). An eval anchor fall must not be
resurrected or counted against the pinned save. The watcher also
skips any poll while a reload-request file exists (backstop).
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
import time
import urllib.error
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Optional

# Allow running from the repo root without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import fort_reload as fr  # noqa: E402

DEFAULT_BASE_URL = "http://127.0.0.1:8765"
DEFAULT_RELOAD_REQUEST = (
    Path.home() / ".config" / "df-agent-harness" / "reload-request")


def default_state_dir() -> Path:
    """``~/.config/df-agent-harness`` (or ``$XDG_CONFIG_HOME/...``).

    Same rule as ``dfagent_harness.daemon.default_state_dir``,
    reimplemented here so the watcher stays importable (and
    runnable) even if the daemon module itself is broken — a
    watchdog must not share its watched process's import chain.
    """
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / "df-agent-harness"
    return Path.home() / ".config" / "df-agent-harness"


def _log(msg: str) -> None:
    print(f"fort_watch: {msg}", flush=True)


@dataclass
class WatchContext:
    """Everything one poll / one event handling needs. Plain
    fields (not globals) so tests can inject fakes for the
    systemctl call, the HTTP calls, the clock, and sleep."""
    state_dir: Path
    save: str
    df_unit: str = fr.DEFAULT_DF_UNIT
    base_url: str = DEFAULT_BASE_URL
    poll_interval: float = fr.POLL_INTERVAL_S
    reload_request: Path = DEFAULT_RELOAD_REQUEST
    journal_db: Optional[Path] = None
    token: Optional[str] = None
    now: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    restarter: Callable[..., bool] = None  # type: ignore[assignment]
    http_get: Callable[..., Any] = fr.http_get_json
    http_post: Callable[..., Any] = fr.http_post_json

    def __post_init__(self) -> None:
        if self.journal_db is None:
            self.journal_db = self.state_dir / "journal.db"
        if self.restarter is None:
            self.restarter = restart_df_unit


def _read_token(state_dir: Path) -> Optional[str]:
    """Bearer token for the daemon API (0600, same dir). None
    when absent/unreadable — the watcher then tries unauthenticated
    and the daemon refuses, which the recovery step reports."""
    try:
        token = (Path(state_dir) / "token").read_text(
            encoding="utf-8").strip()
    except (OSError, ValueError):
        return None
    return token or None


def restart_df_unit(unit: str,
                    timeout: float = fr.RESTART_TIMEOUT_S) -> bool:
    """``systemctl restart <unit>`` (argv, never a shell). True
    on exit 0; any failure (nonzero exit, timeout, missing
    systemctl) is False, never an exception."""
    try:
        proc = subprocess.run(["systemctl", "restart", unit],
                              timeout=timeout, capture_output=True,
                              text=True)
    except (subprocess.TimeoutExpired, OSError) as exc:
        _log(f"systemctl restart {unit} failed: {exc}")
        return False
    if proc.returncode != 0:
        _log(f"systemctl restart {unit} exited {proc.returncode}: "
             f"{(proc.stderr or '').strip()}")
        return False
    return True


def _wait_for(ctx: WatchContext, label: str, check: Callable[[], bool],
              deadline: float) -> bool:
    """Poll ``check`` until True or the deadline. Any exception
    from a check is a failed poll, not a crash — the wait keeps
    going until the deadline."""
    while ctx.now() < deadline:
        try:
            if check():
                return True
        except Exception as exc:  # noqa: BLE001 - keep waiting
            _log(f"recovery {label}: check failed ({exc}); retrying")
        ctx.sleep(5)
    _log(f"recovery {label}: timed out")
    return False


def recover_after_restart(ctx: WatchContext) -> tuple[bool, str]:
    """Verify a restart actually brought the fort back, then
    resume the loop. Three gates, in order:

    1. ``GET /v1/health`` reports DF reachable (the daemon is up
       and bound to a live DF — note this alone does NOT prove a
       fort is loaded, only that DF answers RPC).
    2. ``GET /v1/status`` shows citizens > 0 (a fort is loaded
       with living citizens — the live read, not the stale
       ``/v1/status`` cache rule's exception: this IS the live
       endpoint, and it is the check AGENTS.md prescribes).
    3. ``POST /v1/control/daemon/resume`` + ``GET
       /v1/control/daemon`` shows ``loop_paused`` false.

    Returns ``(ok, stage)`` where stage names the gate that
    failed ("" when all passed)."""
    deadline = ctx.now() + fr.RECOVERY_TIMEOUT_S

    def _healthy() -> bool:
        status, body = ctx.http_get(
            f"{ctx.base_url}/v1/health", ctx.token, timeout=10)
        return status == 200 and bool(
            isinstance(body, dict) and body.get("df_reachable"))

    if not _wait_for(ctx, "daemon healthy + DF reachable", _healthy,
                     deadline):
        return False, "health"
    _log("recovery: daemon healthy, DF reachable")

    def _loaded() -> bool:
        status, body = ctx.http_get(
            f"{ctx.base_url}/v1/status", ctx.token, timeout=30)
        return status == 200 and fr.is_fort_loaded(body)

    if not _wait_for(ctx, "fort loaded (citizens > 0)", _loaded,
                     deadline):
        return False, "fort_loaded"
    _log("recovery: fort loaded (citizens > 0)")

    try:
        status, _ = ctx.http_post(
            f"{ctx.base_url}/v1/control/daemon/resume", ctx.token,
            timeout=10)
    except urllib.error.URLError as exc:
        _log(f"recovery resume: request failed: {exc}")
        return False, "resume"
    if status != 200:
        _log(f"recovery resume: daemon returned {status}")
        return False, "resume"

    def _resumed() -> bool:
        status, body = ctx.http_get(
            f"{ctx.base_url}/v1/control/daemon", ctx.token, timeout=10)
        return status == 200 and fr.daemon_resumed(body)

    if not _wait_for(ctx, "loop resumed", _resumed, deadline):
        return False, "resume"
    _log("recovery: planner loop resumed")
    return True, ""


def handle_event(ctx: WatchContext, state: fr.ResurrectionState,
                 event: dict[str, Any]) -> fr.ResurrectionState:
    """Handle one unhandled ``game_over`` event. Returns the new
    state (the caller saves it)."""
    now = ctx.now()
    action, kind, detail, new_state = fr.decide(state, event["id"], now)
    if action == "skip_guarded":
        _log(f"game_over {event['id']}: guard already tripped for "
             f"{state.save}; no restart")
        return new_state
    if action == "guard_trip":
        _log(f"game_over {event['id']}: GUARD TRIPPED for {state.save} "
             f"— no restart")
        if fr.append_journal_event(ctx.journal_db, kind, detail) is None:
            _log("WARNING: could not write guard event to journal.db; "
                 "the guard still holds in the state file")
        return new_state
    # action == "restart": record the intent in the journal first
    # (the daemon is about to be stopped by the restart, so this
    # write must happen before systemctl runs), then restart.
    _log(f"game_over {event['id']}: {detail}")
    if fr.append_journal_event(ctx.journal_db, kind, detail) is None:
        _log("WARNING: could not write resurrection event to "
             "journal.db; continuing with the restart")
    if not ctx.restarter(ctx.df_unit):
        _log(f"restart of {ctx.df_unit} failed; will retry after "
             f"the {fr.RETRY_BACKOFF_S:.0f}s backoff")
        fr.append_journal_event(
            ctx.journal_db, fr.JOURNAL_FAILED,
            f"resurrection of save {state.save} after game_over "
            f"event {event['id']}: systemctl restart "
            f"{ctx.df_unit} failed; retrying after backoff, "
            f"count stays {new_state.resurrections}/"
            f"{fr.MAX_RESURRECTIONS}")
        return new_state
    ok, stage = recover_after_restart(ctx)
    if not ok:
        _log(f"recovery failed at stage {stage!r} after restarting "
             f"{ctx.df_unit}; will retry after the backoff")
        fr.append_journal_event(
            ctx.journal_db, fr.JOURNAL_FAILED,
            f"resurrection of save {state.save} after game_over "
            f"event {event['id']}: restart issued but recovery "
            f"failed at stage {stage}; retrying after backoff, "
            f"count stays {new_state.resurrections}/"
            f"{fr.MAX_RESURRECTIONS}")
        return new_state
    _log(f"RESURRECTED-OK save={state.save} "
         f"count={new_state.resurrections}/{fr.MAX_RESURRECTIONS} "
         f"event={event['id']}")
    return replace(new_state, last_handled_event_id=event["id"],
                   pending_event_id=None,
                   last_resurrected_at=ctx.now())


def poll_once(ctx: WatchContext) -> fr.ResurrectionState:
    """One poll cycle. Returns the (saved) state."""
    path = fr.state_path(ctx.state_dir, ctx.save)
    existed = path.exists()
    state, error = fr.ResurrectionState.load(path, ctx.save)
    if not existed or error is not None:
        # First run, or an unreadable state file: baseline past
        # falls as handled. Installing the watcher must not
        # resurrect a fort that was already brought back by hand
        # — and a corrupt state file must not resurrect the whole
        # past either (that would spend up to 3 resurrections on
        # falls that predate the watcher, then trip the guard).
        if error is not None:
            _log(f"state file {path}: {error}; baselining past falls")
        baseline = fr.max_game_over_id(ctx.journal_db)
        state = fr.ResurrectionState(
            save=ctx.save, last_handled_event_id=baseline)
        state.save_to(path)
        _log(f"baselined last_handled_event_id={baseline} (past "
             f"game_over events ignored)")
        return state
    if fr.should_skip_poll(ctx.reload_request):
        _log("reload-request file present (eval-directed restart in "
             "flight); skipping this poll")
        return state
    try:
        events = fr.find_unhandled_game_over_events(
            ctx.journal_db, state.last_handled_event_id or 0)
    except Exception as exc:  # noqa: BLE001 - retry next poll
        _log(f"cannot read journal.db ({exc}); retrying next poll")
        return state
    for event in events:
        if (state.pending_event_id == event["id"]
                and state.last_restart_attempt_at is not None
                and ctx.now() - state.last_restart_attempt_at
                < fr.RETRY_BACKOFF_S):
            _log(f"game_over {event['id']}: restart failed recently; "
                 f"backing off")
            continue
        state = handle_event(ctx, state, event)
        state.save_to(path)
    return state


def run_loop(ctx: WatchContext, once: bool = False) -> int:
    """Poll forever (or once with --once). Takes an exclusive
    flock on the state-dir lock file so two watchers can never
    double-restart the same fall."""
    ctx.state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = ctx.state_dir / "fort-resurrection.lock"
    try:
        lock_fh = open(lock_path, "w", encoding="utf-8")
    except OSError as exc:
        _log(f"cannot open lock file {lock_path}: {exc}")
        return 2
    try:
        fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _log("another fort_watch is already running; exiting")
        return 2
    _log(f"watching save={ctx.save} journal={ctx.journal_db} "
         f"unit={ctx.df_unit} interval={ctx.poll_interval:.0f}s")
    try:
        while True:
            try:
                poll_once(ctx)
            except Exception as exc:  # noqa: BLE001 - never die on a poll
                _log(f"poll failed: {exc}")
            if once:
                return 0
            ctx.sleep(ctx.poll_interval)
    finally:
        try:
            fcntl.flock(lock_fh, fcntl.LOCK_UN)
        except OSError:
            pass
        lock_fh.close()
    return 0


def cmd_reset(ctx: WatchContext) -> int:
    """Deliberate coordinator reset of the count/guard."""
    path = fr.state_path(ctx.state_dir, ctx.save)
    state, error = fr.ResurrectionState.load(path, ctx.save)
    if error is not None:
        _log(f"state file {path}: {error}; resetting from fresh")
    new_state = fr.reset_state(state)
    new_state.save_to(path)
    detail = (f"fort_resurrection_reset: save {ctx.save} resurrection "
              f"count reset from {state.resurrections}/"
              f"{fr.MAX_RESURRECTIONS} (guard was "
              f"{'tripped' if state.guard_tripped else 'clear'}); "
              f"the fort may be resurrected again")
    if fr.append_journal_event(ctx.journal_db, fr.JOURNAL_RESET,
                               detail) is None:
        _log("WARNING: could not write reset event to journal.db")
    _log(detail)
    return 0


def cmd_status(ctx: WatchContext) -> int:
    """Print state + unhandled falls as JSON."""
    path = fr.state_path(ctx.state_dir, ctx.save)
    state, error = fr.ResurrectionState.load(path, ctx.save)
    try:
        unhandled = fr.find_unhandled_game_over_events(
            ctx.journal_db, state.last_handled_event_id or 0)
    except Exception as exc:  # noqa: BLE001 - status is read-only
        unhandled = []
        journal_error = f"cannot read journal.db: {exc}"
        error = f"{error}; {journal_error}" if error else journal_error
    out = {"state": state.to_dict(),
           "state_error": error,
           "unhandled_game_over": unhandled,
           "max_resurrections": fr.MAX_RESURRECTIONS}
    print(json.dumps(out, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    """The fort_watch CLI parser (extracted so tests can prove
    the systemd unit's ExecStart line parses — the LP-19 unit
    shipped `run --save ...`, which argparse rejects because
    --save is a global option that must precede the subcommand,
    and the watcher crash-looped until a coordinator caught it
    live on 2026-11-29)."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--state-dir", default=None,
                    help="daemon state dir (default: "
                         "~/.config/df-agent-harness)")
    ap.add_argument("--save", default=fr.DEFAULT_SAVE,
                    help="save the resurrection count is keyed by "
                         "(default: the pinned main save)")
    ap.add_argument("--df-unit", default=fr.DEFAULT_DF_UNIT,
                    help="supervisor unit to restart")
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL,
                    help="daemon HTTP base URL")
    ap.add_argument("--journal-db", default=None,
                    help="journal.db path (default: <state-dir>/"
                         "journal.db)")
    ap.add_argument("--reload-request", default=None,
                    help="requested-reload file (default: "
                         "~/.config/df-agent-harness/reload-request)")
    sub = ap.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run", help="poll for falls and resurrect")
    run_p.add_argument("--poll-interval", type=float,
                       default=fr.POLL_INTERVAL_S)
    run_p.add_argument("--once", action="store_true",
                       help="one poll cycle, then exit")
    sub.add_parser("reset", help="deliberately reset the count/guard")
    sub.add_parser("status", help="print state + unhandled falls")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        fr.validate_save_name(args.save)
    except ValueError as exc:
        ap.error(str(exc))
    state_dir = Path(args.state_dir) if args.state_dir \
        else default_state_dir()
    ctx = WatchContext(
        state_dir=state_dir,
        save=args.save,
        df_unit=args.df_unit,
        base_url=args.base_url,
        poll_interval=getattr(args, "poll_interval", fr.POLL_INTERVAL_S),
        reload_request=(Path(args.reload_request)
                        if args.reload_request else DEFAULT_RELOAD_REQUEST),
        journal_db=(Path(args.journal_db) if args.journal_db else None),
        token=_read_token(state_dir),
    )
    if args.command == "run":
        return run_loop(ctx, once=args.once)
    if args.command == "reset":
        return cmd_reset(ctx)
    return cmd_status(ctx)


if __name__ == "__main__":
    raise SystemExit(main())
