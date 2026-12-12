#!/usr/bin/env python3
"""dfh — the DF Agent Harness daemon CLI (phase 4).

    dfh start [--port N] [--df-port N] [--display D] [--state-dir DIR] [--no-auth] [--allow-raw]
    dfh stop [--state-dir DIR]
    dfh status [--state-dir DIR]
    dfh daemon [--port N] [--df-port N] [--display D] [--state-dir DIR] [--no-auth] [--allow-raw]
        (foreground; for debugging, tmux, or systemd --user)

``dfh start`` launches the daemon in the background (logs to
``<state-dir>/daemon.log``), writes a PID file, and waits for
``/v1/health`` to answer. ``dfh stop`` sends SIGTERM; the
daemon shuts down gracefully (drain + flush journal first)
and pauses the game before exiting, so a stopped daemon
never leaves the fort running unsupervised. A pid file naming
a dead, zombie, unrelated, or other-state-dir process is
stale: start/status/stop ignore it (start removes it and
proceeds; stop never SIGTERMs a daemon whose cmdline
--state-dir is not this state dir), and a start whose daemon
exits during the health wait removes its own pid file
instead of leaving it behind. The health wait only accepts
the real daemon health shape (``daemon: dfh/phase4``) and
checks the spawned child first, so a non-daemon HTTP server
squatting the port can never make a dying child look
healthy. Start also
refuses before spawning when the HTTP port already answers
``/v1/health`` as a dfh daemon — without that, the spawn
died at bind after start had already reported "healthy"
from the other daemon's endpoint. ``dfh status`` likewise
only reports ``health.ok`` when the answering daemon is
this state dir's daemon (real health shape plus the
pid/state_dir identity the health route carries, cross-
checked against the pid file); a foreign daemon or a
non-daemon squatter on the port is reported as such, with
``ok: false``, never as this daemon's health. The
daemon binds 127.0.0.1 only and requires the bearer token from
``<state-dir>/token`` (or ``DFH_AGENT_TOKEN``) unless
``--no-auth`` was given at start.

``--state-dir`` selects the state dir (config.json, token,
journal.db, pid file, log). Default is
``~/.config/df-agent-harness`` (or ``$XDG_CONFIG_HOME/...``).
A second daemon instance — e.g. the scratch fort's daemon for
the LP-26 Udibendok proof (see scripts/scratch_daemon.py) —
runs with its own state dir, its own HTTP/DFHack ports, and
``df_dir`` pointed at the scratch DF tree. ``dfh start`` passes
its state dir to the daemon it spawns, so the child never falls
back to the default dir (and never overwrites the live
config.json with the scratch ports).

Exit 0 on success, 1 on failure (daemon not running, port in use,
health check timeout), 2 for bad flags.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

# Allow running from the repo root without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.daemon import (  # noqa: E402
    Daemon,
    DaemonConfig,
    default_state_dir,
    load_config,
    load_or_create_token,
    save_config,
)

DEFAULT_DF_DIR = Path(__file__).resolve().parent.parent / "third_party" / "df_47_05"

# How long `dfh start` waits for /v1/health before reporting
# failure (H11 raised 60 s -> 240 s; H11-further-raise 240 s ->
# 600 s): the wait's clock starts at daemon spawn, so the
# relevant interval is spawn -> healthy, NOT restart-issued ->
# healthy (the latter includes the old daemon's stop-time
# quicksave, up to 120 s of TimeoutStopSec). Measured
# spawn -> healthy, 2026-12-03 (live S2 journal
# daemon_started/deaths_backfilled/areas_warmed rows +
# coordinator-log restart times; first-healthy is ~areas_warmed
# — HTTP serves only after _warm_areas returns — plus up to
# ~30 s of observer poll lag; daemon_started -> areas_warmed
# was 19-63 s on the cold starts below):
# warm starts (backfill ~0): 27-56 s. Cold starts (Store
# startup write storm 800-938 MB + LP-9 backfill): 214 s (H11
# scratch, 1500 deaths), 224 s (11:56, unloaded, 2820 deaths),
# ~239-270 s (15:09, 3053 deaths; spawn ~ SIGKILL 15:05:26),
# ~262-270 s (17:47, 3137 deaths; spawn ~ restart 17:41 +
# 120 s SIGKILL), ~325-330 s (18:53, 3224 deaths; spawn
# 18:49:00), 458 s (20:18 H9 deploy, 3264 deaths, 3 DFs
# loaded). 4 of 6 cold starts exceed 240 s on observed
# first-healthy (15:09 is marginal: 239 s to areas_warmed,
# ~270 s observed), so 240 s still false-fails most cold
# starts. 600 s covers the observed max (458 s) with 142 s /
# 31% margin; the storm grows with journal/world.db size, so
# the margin is for growth too.
# A genuinely-failing daemon now just takes longer to report
# (600 s instead of 240 s); the systemd unit has no health
# gate and is unaffected, and the operator can Ctrl-C.
HEALTH_WAIT_TIMEOUT_S = 600.0


# How long `dfh stop` waits for the daemon to exit after SIGTERM
# before reporting failure (stop-wait raise): the graceful stop
# runs a forced quicksave first (landings 35-60 s after the flag
# is set, up to ~45 s for the region1 mtime check) plus a lock
# wait behind an in-flight planner tick (34-58 s observed) and
# drain/flush. Observed graceful stops: ~85 s on scratch (H11,
# past the old 75 s wait — false failure), 53-77 s on the live
# supervised stops after the probe-guard fix, ~130 s before it
# (unverified save burning the full 90 s poll). 180 s covers the
# observed worst case (~130 s) with margin, and matches the
# systemd TimeoutStopSec=180 that bounds the daemon's graceful
# stop, so `dfh stop` never reports failure while the daemon is
# still inside its allowed stop window. A genuinely-failing
# daemon now just takes longer to report (180 s instead of 75 s);
# the supervisor stops the daemon with SIGTERM directly (never
# via `dfh stop`) and is unaffected.
STOP_WAIT_TIMEOUT_S = 180.0


def _resolve_state_dir(raw) -> Path:
    """Resolve a ``--state-dir`` value to an absolute path.

    Raises ValueError on a non-str or empty value: a state dir
    built from garbage would silently read/write the wrong
    config, token, and journal. ``~`` is expanded; a relative
    path resolves against the cwd.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(
            f"state dir must be a non-empty str, got {raw!r}")
    return Path(raw).expanduser().resolve()


def _state_dir(args: argparse.Namespace | None = None) -> Path:
    """The state dir for this invocation: ``--state-dir`` when
    given, else the default (``~/.config/df-agent-harness`` or
    ``$XDG_CONFIG_HOME/df-agent-harness``)."""
    if args is not None and getattr(args, "state_dir", None):
        return _resolve_state_dir(args.state_dir)
    return default_state_dir()


def _pid_file(state_dir: Path) -> Path:
    return state_dir / "daemon.pid"


def _proc_stat_state(pid: int) -> str | None:
    """The state char from ``/proc/<pid>/stat`` (``Z`` for a
    zombie), or None when the entry cannot be read (process
    gone, or no /proc on this platform). The comm field may
    hold spaces and parens, so the state is read after the
    last ``)``."""
    try:
        raw = Path(f"/proc/{pid}/stat").read_bytes()
    except OSError:
        return None
    try:
        return raw.rsplit(b")", 1)[1].split()[0].decode("ascii")
    except (IndexError, UnicodeDecodeError):
        return None


def _pid_alive(pid: int) -> bool:
    """True only if ``pid`` is a live, non-zombie process.

    ``os.kill(pid, 0)`` alone succeeds for a zombie (it stays
    in the process table until its parent reaps it), so a
    daemon child that crashed at startup looked alive to
    every dfh command for as long as ``dfh start`` sat in its
    health wait (up to 600 s): a second start refused, status
    reported running, and stop SIGTERMed the zombie and burned
    its whole wait. An unreadable /proc entry cannot prove
    zombie-hood, so it falls back to the kill() answer."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return _proc_stat_state(pid) != "Z"


def _cmdline_state_dir(pid: int, args: list[str]) -> Path:
    """The state dir a ``dfh daemon`` cmdline runs with: its
    ``--state-dir`` value (``--state-dir V`` or
    ``--state-dir=V``, last wins as in argparse; a relative
    value resolves against the process's cwd), or the default
    state dir when the flag is absent."""
    value = None
    for i, arg in enumerate(args):
        if arg == "--state-dir" and i + 1 < len(args):
            value = args[i + 1]
        elif arg.startswith("--state-dir="):
            value = arg.split("=", 1)[1]
    if value is None:
        return default_state_dir().resolve()
    path = Path(value).expanduser()
    if not path.is_absolute():
        try:
            cwd = Path(os.readlink(f"/proc/{pid}/cwd"))
        except OSError:
            cwd = Path.cwd()
        path = cwd / path
    return path.resolve()


def _pid_is_dfh_daemon(pid: int,
                       state_dir: Path | None = None) -> bool:
    """True only if ``pid`` is a live ``dfh daemon`` process
    for ``state_dir`` (any state dir when None).

    Guards against pid reuse: a dead pid recycled by an
    unrelated process must not block ``dfh start``. The pid
    file is only ever written by ``_cmd_start`` for a
    ``dfh.py daemon`` child (systemd runs the same
    ``dfh.py daemon`` command), so the cmdline must name
    dfh.py immediately followed by the daemon subcommand,
    and — when ``state_dir`` is given — its ``--state-dir``
    must resolve to that dir: a pid file copied from (or
    recycled into) another daemon's pid is stale for this
    state dir, and ``dfh stop`` must never SIGTERM that
    other, healthy daemon. A zombie's cmdline is empty, so
    this also rejects zombies. An unreadable cmdline
    (another user's process, or no /proc) falls back to
    ``_pid_alive`` — conservative, never refuse a possibly-live
    daemon that cannot be inspected."""
    if not _pid_alive(pid):
        return False
    try:
        parts = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return True
    args = [part.decode("utf-8", "replace") for part in parts if part]
    if not args:
        return False
    is_daemon = any(
        (Path(a).name == "dfh.py" or a == "dfh")
        and i + 1 < len(args) and args[i + 1] == "daemon"
        for i, a in enumerate(args))
    if not is_daemon:
        return False
    if state_dir is None:
        return True
    return _cmdline_state_dir(pid, args) == state_dir.resolve()


def _remove_pid_file(pid_file: Path) -> None:
    """Best-effort removal of a stale pid file; never raises."""
    try:
        pid_file.unlink(missing_ok=True)
    except OSError:
        pass


def _remove_own_pid_file(state_dir: Path) -> None:
    """Remove ``daemon.pid`` only when it names THIS process.

    The foreground daemon calls this on startup failure and
    on exit: a daemon that dies at bind (or after the
    ``dfh start`` parent gave up waiting / was Ctrl-C'd) must
    not leave its pid file behind, and must never remove a
    successor daemon's pid file."""
    pid_file = _pid_file(state_dir)
    try:
        pid = int(pid_file.read_text().strip())
    except (OSError, ValueError):
        return
    if pid == os.getpid():
        _remove_pid_file(pid_file)


def _read_pid(state_dir: Path) -> int | None:
    """The live daemon's pid from the pid file, or None.

    A pid file naming a dead process, a zombie, an unrelated
    (pid-reused) process, or a daemon for a different state
    dir is stale: it is removed so it can never block a later
    start (or make stop kill the wrong daemon), and None is
    returned. Only a live dfh daemon for this state dir
    counts."""
    pid_file = _pid_file(state_dir)
    try:
        text = pid_file.read_text().strip()
    except OSError:
        return None
    try:
        pid = int(text)
    except ValueError:
        _remove_pid_file(pid_file)
        return None
    if _pid_is_dfh_daemon(pid, state_dir):
        return pid
    _remove_pid_file(pid_file)
    return None


def _health_url(config: DaemonConfig) -> str:
    return f"http://{config.http_host}:{config.http_port}/v1/health"


def _http_get(url: str, token: str | None,
              timeout: float = 5.0) -> dict | None:
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, ValueError, OSError):
        return None


def _is_daemon_health(resp) -> bool:
    """True only for the real daemon's /v1/health shape
    (``{"ok": true, "daemon": "dfh/phase4", ...}``). Any
    other JSON answering on the port is a squatter, not
    health."""
    return (isinstance(resp, dict) and resp.get("ok") is True
            and resp.get("daemon") == "dfh/phase4")


def _classify_status_health(resp, pid: int | None,
                            state_dir: Path):
    """Classify a ``/v1/health`` answer for ``dfh status``.

    Returns ``(health, is_own)``. ``health`` is None when
    nothing answered. Only this state dir's own daemon
    reports ``ok: true``: the real health shape
    (``_is_daemon_health``) plus identity — the answering
    daemon's ``state_dir`` must resolve to this state dir,
    and when the pid file names a live daemon its pid must
    match too (a stale config port can point at another
    daemon while this state dir's daemon runs elsewhere).
    A daemon-shaped answer failing identity is a foreign
    daemon (another state dir's, or a pre-identity daemon
    whose ownership cannot be proven): reported with
    ``ok: false`` and ``foreign_daemon: true``, its fields
    kept for diagnosis. Any other JSON is a non-daemon
    squatter, reported the same honest way. Before this,
    status relayed whatever answered the configured port:
    a second state dir on the same port showed
    ``running: false`` beside the first daemon's
    ``health.ok: true``."""
    if resp is None:
        return None, False
    if not _is_daemon_health(resp):
        return {"ok": False, "foreign_daemon": False,
                "error": "port answered /v1/health but not "
                         "as a dfh daemon (no daemon health "
                         "shape); not this state dir's daemon",
                "response": resp}, False
    resp_pid = resp.get("pid")
    resp_state_dir = resp.get("state_dir")
    try:
        resp_resolved = Path(resp_state_dir).expanduser().resolve() \
            if isinstance(resp_state_dir, str) \
            and resp_state_dir.strip() else None
    except (OSError, ValueError, RuntimeError):
        # Untrusted JSON: an embedded null byte (ValueError)
        # or a symlink loop (RuntimeError) in the claimed
        # state dir is a failed identity, never a crash.
        resp_resolved = None
    identity_ok = (
        isinstance(resp_pid, int)
        and not isinstance(resp_pid, bool)
        and resp_resolved is not None
        and resp_resolved == state_dir.resolve()
        and (pid is None or resp_pid == pid))
    if identity_ok:
        return resp, True
    return {**resp, "ok": False, "foreign_daemon": True,
            "error": "health answered by a daemon for a "
                     f"different state dir (pid {resp_pid!r}, "
                     f"state_dir {resp_state_dir!r}), not this "
                     f"state dir ({state_dir})"}, False


def _wait_healthy(config: DaemonConfig, token: str | None,
                  timeout: float = HEALTH_WAIT_TIMEOUT_S,
                  proc=None) -> bool:
    """Wait for /v1/health, or False on timeout.

    When ``proc`` (the spawned daemon's Popen) is given, a
    child that exits during the wait ends it at once instead
    of burning the whole timeout: ``poll()`` also reaps the
    child, so a crashed daemon leaves no zombie behind. The
    child is polled BEFORE the health check (and again after
    a healthy answer): a non-daemon HTTP server squatting the
    port answering ``{"ok": true}`` used to make ``dfh start``
    report "healthy" in under a second while its own child
    died at bind, leaving a stale daemon.pid behind."""
    poll = getattr(proc, "poll", None)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if poll is not None and poll() is not None:
            return False
        resp = _http_get(_health_url(config), token)
        # VG-1: health answers from the early bind while the
        # daemon is still starting (ready: false). "Healthy"
        # for dfh start means ready to serve, so keep waiting
        # through the starting phase; a pre-VG-1 daemon has no
        # ready field and counts as ready, as before.
        if _is_daemon_health(resp) and resp.get("ready") is not False:
            return poll is None or poll() is None
        time.sleep(2)
    return False


def _apply_persisted_flags(args: argparse.Namespace,
                           config: DaemonConfig) -> DaemonConfig:
    """Apply the CLI flags that ARE persisted to config.json:
    the ports. Called before save_config."""
    if args.port is not None:
        config.http_port = args.port
    if args.df_port is not None:
        config.df_port = args.df_port
    if args.display is not None:
        config.display = args.display
    return config


def _reload_and_save_config(args: argparse.Namespace,
                            state_dir: Path) -> DaemonConfig:
    """Re-read config.json, apply the persisted CLI flags, save.

    VG-28: startup used to save the config object loaded at
    entry, so an operator edit landing between that load and
    the save (the pid/port checks in _cmd_start take a network
    round-trip) was overwritten by the stale copy — an explicit
    ``loop_paused: true`` set while the daemon was down read
    back False after the start and the loop ran. Reloading at
    save time makes the file on disk the source of truth; only
    the persisted CLI flags (ports/display) override it.
    """
    config = _apply_persisted_flags(args, load_config(state_dir))
    save_config(state_dir, config)
    return config


def _apply_runtime_flags(args: argparse.Namespace,
                         config: DaemonConfig) -> DaemonConfig:
    """Apply the CLI flags that are runtime-only and must NEVER be
    persisted (H11): --no-auth and --allow-raw weaken the daemon's
    security, and saving them turned one debug start into a
    permanently unauthenticated daemon. Called AFTER save_config,
    so a debug flag can never leak into config.json. Prints a loud
    warning when either is used."""
    if args.no_auth:
        config.no_auth = True
        print("WARNING: dfh started with --no-auth: the HTTP API "
              "accepts unauthenticated requests for this run only "
              "(not saved to config.json)", file=sys.stderr)
    if args.allow_raw:
        config.allow_raw_actions = True
        print("WARNING: dfh started with --allow-raw: the raw "
              "Lua/DFHack command actions are enabled for this run "
              "only (not saved to config.json)", file=sys.stderr)
    return config


def _port_has_live_daemon(config: DaemonConfig) -> bool:
    """True when a dfh daemon already answers /v1/health on
    the configured HTTP port.

    /v1/health is unauthenticated by design, so this needs no
    token and works across state dirs (a second state dir's
    token differs from the running daemon's). The ``daemon``:
    ``dfh/phase4`` shape check means a non-daemon HTTP server
    on the port does not trigger it. Without this, ``dfh
    start`` on an owned port spawned a child that died at
    bind — after start had already reported "healthy" from the
    OTHER daemon's endpoint — and left a stale pid file
    behind (the parent had already exited, so nothing removed
    it)."""
    resp = _http_get(_health_url(config), None)
    return isinstance(resp, dict) and resp.get("daemon") == "dfh/phase4"


def _cmd_start(args: argparse.Namespace) -> int:
    state_dir = _state_dir(args)
    config = _apply_persisted_flags(args, load_config(state_dir))
    pid = _read_pid(state_dir)
    if pid is not None:
        print(f"dfh: daemon already running (pid {pid})")
        return 1
    if _port_has_live_daemon(config):
        print(f"dfh: http://{config.http_host}:{config.http_port} "
              f"already answers /v1/health — another daemon owns "
              f"this port; refusing to start", file=sys.stderr)
        return 1
    config = _reload_and_save_config(args, state_dir)
    config = _apply_runtime_flags(args, config)
    token = load_or_create_token(state_dir, config.no_auth)
    log_path = state_dir / "daemon.log"
    log_fh = open(log_path, "ab")
    cmd = [sys.executable, str(Path(__file__).resolve()), "daemon",
           "--port", str(config.http_port),
           "--df-port", str(config.df_port),
           "--state-dir", str(state_dir)]
    if config.display is not None:
        cmd += ["--display", config.display]
    if config.no_auth:
        cmd.append("--no-auth")
    if config.allow_raw_actions:
        cmd.append("--allow-raw")
    proc = subprocess.Popen(
        cmd, stdout=log_fh, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, start_new_session=True,
        cwd=str(Path(__file__).resolve().parent.parent))
    log_fh.close()
    try:
        _pid_file(state_dir).write_text(str(proc.pid))
    except OSError as exc:
        # No pid file means no dfh command can ever find this
        # child: do not leave an untracked daemon behind.
        proc.terminate()
        print(f"dfh: could not write {_pid_file(state_dir)}: "
              f"{exc} — daemon (pid {proc.pid}) terminated",
              file=sys.stderr)
        return 1
    print(f"dfh: daemon starting (pid {proc.pid}, "
          f"http://{config.http_host}:{config.http_port}, "
          f"auth={'off' if token is None else 'token'}, "
          f"log {log_path})")
    try:
        healthy = _wait_healthy(config, token, proc=proc)
    except KeyboardInterrupt:
        # Ctrl-C ends the WAIT, not the daemon (it is in its
        # own session): say so instead of a traceback, and
        # leave the valid pid file for status/stop.
        print(f"dfh: interrupted while waiting — daemon "
              f"(pid {proc.pid}) still starting; "
              f"see {log_path}", file=sys.stderr)
        return 1
    if healthy:
        print("dfh: healthy")
        return 0
    poll = getattr(proc, "poll", None)
    exit_code = poll() if poll is not None else None
    if exit_code is not None:
        # The daemon died during startup: poll() reaped it, and
        # the pid file must not outlive it — a stale pid blocked
        # the next start and misreported status/stop until the
        # zombie was reaped.
        _remove_pid_file(_pid_file(state_dir))
        print(f"dfh: daemon exited during startup (exit code "
              f"{exit_code}) — see {log_path}", file=sys.stderr)
        return 1
    # Still alive, just not healthy yet (a cold start can
    # exceed the wait): it is NOT killed and its pid file
    # stays valid, so status/stop keep working on it.
    print(f"dfh: daemon did not become healthy in "
          f"{HEALTH_WAIT_TIMEOUT_S:.0f}s — daemon (pid "
          f"{proc.pid}) still running, see {log_path}",
          file=sys.stderr)
    return 1


def _cmd_stop(args: argparse.Namespace,
              timeout: float = STOP_WAIT_TIMEOUT_S) -> int:
    state_dir = _state_dir(args)
    pid_file = _pid_file(state_dir)
    had_pid_file = pid_file.exists()
    pid = _read_pid(state_dir)
    if pid is None:
        # _read_pid already removed a stale file, if there was
        # one: a stop on a daemon that never ran reports "no
        # daemon running" (exit 1), never success.
        if had_pid_file:
            print("dfh: no daemon running (stale pid file removed)")
        else:
            print("dfh: no daemon running")
        return 1
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        print(f"dfh: daemon (pid {pid}) already gone")
        _remove_pid_file(pid_file)
        return 0
    except PermissionError:
        # Verified as this state dir's daemon by cmdline, but
        # owned by another user: report, never traceback, and
        # keep the pid file (the daemon is still running).
        print(f"dfh: daemon (pid {pid}) is not ours to stop "
              f"(permission denied)", file=sys.stderr)
        return 1
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _pid_alive(pid):
            # _pid_alive (not raw kill(pid, 0)): a daemon that
            # died and went zombie while its parent still lives
            # is stopped — SIGTERMing the zombie and waiting out
            # the timeout was the old false failure.
            print(f"dfh: daemon (pid {pid}) stopped")
            _remove_pid_file(pid_file)
            return 0
        time.sleep(1)
    print(f"dfh: daemon (pid {pid}) did not stop in "
          f"{STOP_WAIT_TIMEOUT_S:.0f}s",
          file=sys.stderr)
    return 1


def _cmd_status(args: argparse.Namespace) -> int:
    state_dir = _state_dir(args)
    config = load_config(state_dir)
    pid = _read_pid(state_dir)
    token = None
    if not config.no_auth:
        token_path = state_dir / "token"
        try:
            token = token_path.read_text().strip() or None
        except OSError:
            token = os.environ.get("DFH_AGENT_TOKEN")
    health, is_own = _classify_status_health(
        _http_get(_health_url(config), token), pid, state_dir)
    # Control counters belong to whichever daemon answered;
    # only fetch them once that daemon is proven to be this
    # state dir's own, else they would dress a foreign
    # daemon's state up as this one's.
    control = _http_get(
        f"http://{config.http_host}:{config.http_port}/v1/control/daemon",
        token) if is_own else None
    print(json.dumps({
        "daemon_pid": pid,
        "running": pid is not None,
        "health": health,
        "control": control,
        "auth": "off" if config.no_auth else "token",
        "token_file": str(state_dir / "token"),
    }, indent=2))
    return 0 if pid is not None and is_own else 1


class _TimestampedWriter:
    """Wrap a text stream so every line gets a UTC timestamp prefix.

    The daemon log had no timestamps (plain print), so a DF death
    could never be correlated with the daemon's last RPC call
    (run #12: the daemon log showed pause-guard failures with no
    time attached). Line-buffered: a partial line is held until
    its newline arrives. Installed at daemon startup, before any
    print below.
    """

    def __init__(self, wrapped):
        self._wrapped = wrapped
        self._buf = ""

    def write(self, s):
        if not isinstance(s, str):
            s = str(s)
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            ts = datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%S")
            self._wrapped.write(f"{ts} {line}\n")
        return len(s)

    def flush(self):
        if self._buf:
            ts = datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%S")
            self._wrapped.write(f"{ts} {self._buf}")
            self._buf = ""
        self._wrapped.flush()

    def __getattr__(self, name):
        return getattr(self._wrapped, name)


def _cmd_daemon(args: argparse.Namespace) -> int:
    state_dir = _state_dir(args)
    config = _reload_and_save_config(args, state_dir)
    config = _apply_runtime_flags(args, config)
    sys.stdout = _TimestampedWriter(sys.stdout)
    sys.stderr = _TimestampedWriter(sys.stderr)
    try:
        daemon = Daemon(config=config, state_dir=state_dir)
    except Exception as exc:  # noqa: BLE001 - startup failure
        _remove_own_pid_file(state_dir)
        print(f"dfh daemon: failed to start: {exc}", file=sys.stderr)
        return 1

    def _handle(signum, frame):
        # Do NOT call daemon.stop() here: stop() calls
        # server.shutdown(), which blocks until serve_forever()
        # returns — but serve_forever() runs on this very thread
        # (suspended inside this handler), so that deadlocks and
        # the daemon never exits on SIGTERM. Instead just flag the
        # stop and kick serve_forever from a helper thread; the
        # graceful stop() runs after serve_forever() returns below.
        daemon._stop.set()
        if daemon.server is not None:
            threading.Thread(target=daemon.server.shutdown,
                             daemon=True).start()

    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)
    print(f"dfh daemon: starting on "
          f"http://{config.http_host}:{config.http_port} "
          f"(DFHack {config.df_host}:{config.df_port}, "
          f"auth={'off' if daemon.token is None else 'token'})",
          flush=True)
    try:
        daemon.start()
    except Exception as exc:  # noqa: BLE001 - startup failure
        # Clean up after ourselves: if dfh start already gave
        # up waiting, nobody else removes our pid file.
        _remove_own_pid_file(state_dir)
        print(f"dfh daemon: failed to start: {exc}", file=sys.stderr)
        return 1
    print("dfh daemon: running (Ctrl-C / SIGTERM to stop)", flush=True)
    try:
        daemon.serve_forever()
        daemon.stop()
    finally:
        _remove_own_pid_file(state_dir)
    print("dfh daemon: stopped", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="DF Agent Harness daemon (dfh).")
    sub = parser.add_subparsers(dest="command", required=True)

    def _add_state_dir(p: argparse.ArgumentParser) -> None:
        p.add_argument("--state-dir", type=str, default=None,
                       help="state dir: config.json, token, "
                            "journal.db, pid file, log "
                            "(default ~/.config/df-agent-harness)")

    def _add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--port", type=int, default=None,
                       help="agent HTTP port (default 8765)")
        p.add_argument("--df-port", type=int, default=None,
                       help="DFHack RPC port (default 5000)")
        p.add_argument("--display", type=str, default=None,
                       help="Xvfb display for UI actions (live :99, "
                            "scratch :98/:97) — persisted to "
                            "config.json; a daemon started without one "
                            "fails at startup instead of guessing")
        _add_state_dir(p)
        p.add_argument("--no-auth", action="store_true",
                       help="disable the bearer token (localhost "
                            "only; this run only, never saved)")
        p.add_argument("--allow-raw", action="store_true",
                       help="enable the guarded /lua and /command "
                            "endpoints (this run only, never saved)")

    p_start = sub.add_parser("start", help="start the daemon")
    _add_common(p_start)
    p_start.set_defaults(fn=_cmd_start)

    p_stop = sub.add_parser("stop", help="stop the daemon")
    _add_state_dir(p_stop)
    p_stop.set_defaults(fn=_cmd_stop)

    p_status = sub.add_parser("status", help="daemon status as JSON")
    _add_state_dir(p_status)
    p_status.set_defaults(fn=_cmd_status)

    p_daemon = sub.add_parser("daemon", help="run in the foreground")
    _add_common(p_daemon)
    p_daemon.set_defaults(fn=_cmd_daemon)

    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
