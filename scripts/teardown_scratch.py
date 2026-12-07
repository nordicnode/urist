#!/usr/bin/env python3
"""teardown_scratch — stop one track's scratch DF / daemon / Xvfb stack.

Tracks keep leaving scratch stacks running after they finish (a
designate-dig DF sat 4 hours after its track merged; the
coordinator tore down 3 scratch DFs, a scratch daemon, and 4 Xvfbs
by hand on 2026-12-06). This helper is the mechanism that replaces
the manual cleanup. It is the ONLY sanctioned way to stop a scratch
stack: kill by PID, after verifying each PID still belongs to the
named stack — never bare ``pkill -x Dwarf_Fortress`` / ``pkill -x
Xvfb`` (a bare pkill killed the main fort while targeting the
scratch DF on 2026-11-27).

The stack file (JSON) is the contract. A track records it at
startup — see ``record`` — and tears the stack down at the end of
its run, success or failure:

    .venv/bin/python scripts/teardown_scratch.py record \\
        --track my-track --df-dir <scratch df dir> \\
        --state-dir <scratch daemon state dir> --display :112 \\
        --http-port 8798 --df-port 5013 \\
        --daemon-pid 123 --df-pid 124 --xvfb-pid 125 \\
        --out /home/mikey/urist/scratch/my-track/stack.json
    .venv/bin/python scripts/teardown_scratch.py teardown \\
        --stack /home/mikey/urist/scratch/my-track/stack.json
    .venv/bin/python scripts/teardown_scratch.py check \\
        --stack /home/mikey/urist/scratch/my-track/stack.json

``teardown`` stops, in order, the scratch daemon, the scratch DF,
and its Xvfb, then verifies every PID is gone and the ports /
display socket are free. It kills by PID — and, when a recorded
PID is already gone but a process still listens on one of the
stack's recorded ports, by that port's listener too, after the
same cwd / cmdline verification (a daemon restart leaves the
recorded pid stale; the snapshot-endpoint-live-proof track hit
exactly that on 2026-12-06 and had to SIGTERM the survivor by
hand). ``check`` is the coordinator gate: it kills nothing and
exits 0 only when the whole stack is down.

Safety rules (non-negotiable, all enforced before any signal):

* Kill by PID only, after verifying the PID's cwd / command line
  still belongs to the named stack. The identity is re-verified
  immediately before each signal — a recycled PID is never killed
  on a guess. The one exception to "by PID" is the port-listener
  step: when a recorded PID is already gone but a process still
  listens on a recorded port, that listener is resolved to a PID
  and put through the same verification (``verify_pid``, same
  role) before it is signalled. A listener that does not belong to the stack is
  refused — named with its PID and cmdline — and the whole run
  refuses, killing nothing.
* The live stack is refused, resolved live every run (never
  hardcoded PIDs): the live DF (cwd ``third_party/df_47_05``),
  the live daemon (HTTP 8766 / RPC 5000 / state dir
  ``df-agent-harness-scratch-s2``), Xvfb :99. Any recorded PID
  that resolves to a live component refuses the WHOLE run and
  exits non-zero naming the PID — nothing is killed.
* A PID that is running but does not match the named stack
  (wrong cwd, wrong cmdline, wrong display/ports) also refuses
  the whole run. A PID that is already gone (or a zombie) is
  "already down", not an error.
* A process under a ``urist-*.service`` cgroup is supervised and
  is never touched: killing it would fight systemd, which would
  just relaunch it.

Stop timing: the daemon traps SIGTERM and does a graceful stop
(forced quicksave + lock drain). ``dfh.py`` waits 180 s for that
(``STOP_WAIT_TIMEOUT_S``) and the daemon unit's TimeoutStopSec is
180 s; observed graceful stops run 53-130 s. The daemon grace
here defaults to the same 180 s (``--daemon-grace-seconds`` to
override) — SIGKILL before the quicksave lands would cut the
stop short. DF ignores SIGTERM, so it is SIGKILLed by PID.
Xvfb gets SIGTERM, then SIGKILL after a short wait.

Exit codes: 0 ok (teardown done / check: stack down), 1 teardown
incomplete (something survived) or check: stack still up, 2 bad
input / malformed stack file, 3 refused (a recorded PID is live,
supervised, or does not belong to the stack — nothing killed).

This script is stdlib-only and import-independent (like
``scripts/supervisor/run_df.py``'s pid discovery): the offline
tests exercise it against a fake /proc tree.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

# Live-stack markers. PIDs are NEVER hardcoded: the live daemon
# and DF restart (the live daemon was pid 2943352 in the brief
# and 2998898 an hour later, after a crash recovery), so the
# refusal is by cwd / cmdline / ports / display, resolved live.
MAIN_DISPLAY = ":99"
MAIN_RPC_PORT = 5000
MAIN_DAEMON_PORT = 8766
MAIN_STATE_DIR_NAME = "df-agent-harness-scratch-s2"
DEFAULT_DAEMON_PORT = 8765
DEFAULT_DAEMON_DF_PORT = 5000
DEFAULT_DAEMON_STATE_DIR = "~/.config/df-agent-harness"

#: Daemon SIGTERM grace: same 180 s ``dfh.py`` waits
#: (STOP_WAIT_TIMEOUT_S) and the daemon unit's TimeoutStopSec.
#: Observed graceful stops run 53-130 s (forced quicksave +
#: lock drain), so a shorter grace would SIGKILL a healthy
#: daemon mid-quicksave.
DEFAULT_DAEMON_GRACE_S = 180.0
#: Grace after SIGKILL / for Xvfb SIGTERM before escalating.
KILL_WAIT_S = 10.0

#: Roles, in stop order: daemon first (its stop-time quicksave
#: needs DF still up), then DF, then Xvfb.
ROLES = ("daemon", "df", "xvfb")

_UNIT_CGROUP_RE = re.compile(r"(?:^|/)urist-[^/]*\.service(?:/|$)")
_PID_RE = re.compile(r"pid=(\d+)")
_DISPLAY_RE = re.compile(r"^:(\d+)(?:\.\d+)?$")


class StackError(Exception):
    """The stack file is malformed or unusable (exit 2)."""


@dataclass(frozen=True)
class LiveStack:
    """The live stack's footprint: what a recorded PID must not be."""

    display: str = MAIN_DISPLAY
    rpc_port: int = MAIN_RPC_PORT
    daemon_port: int = MAIN_DAEMON_PORT
    df_dir: str = ""
    state_dir: str = ""


@dataclass
class ProcessInfo:
    """One process, as seen live. ``None`` fields are unreadable
    (vanished mid-scan) — not "absent"."""

    pid: int
    comm: str | None = None
    cmdline: list | None = None
    cwd: str | None = None
    display: str | None = None
    supervised: bool | None = None
    ports: frozenset = frozenset()


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _git_common_dir(checkout: Path) -> Path | None:
    """The git common dir for ``checkout``, or None when git
    cannot answer (no git binary, not a repo, timeout, a
    common dir that is not a ``.git`` dir). A linked
    worktree's common dir is the MAIN checkout's ``.git`` —
    that is the property the live-tree lookup relies on.
    Returns the resolved absolute path.

    Deliberate duplicate of the same-named helper in
    ``scripts/scratch_daemon.py`` (same fix, same shape):
    both scripts are stdlib-only, import-independent CLIs
    (see the module docstring), so sharing would couple
    them through an importlib path trick; a small private
    helper duplicated beats that coupling. Keep the two in
    sync if either changes.
    """
    try:
        proc = subprocess.run(
            ["git", "-C", str(checkout), "rev-parse",
             "--git-common-dir"],
            capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    out = proc.stdout.strip()
    if not out:
        return None
    try:
        common = Path(out)
        if not common.is_absolute():
            common = checkout / common
        common = common.resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if common.name != ".git":
        return None
    return common


def default_live() -> LiveStack:
    """The live stack, resolved from the git common dir and
    $HOME — no hardcoded paths or PIDs.

    The live DF tree is ``<main checkout>/third_party/
    df_47_05``: the main checkout is the parent of the git
    common dir, so the live tree resolves to the main
    checkout even when this script runs from a linked
    worktree — a worktree's own ``third_party/df_47_05``
    copy is a different directory from the live tree and
    must NOT be refused, and the real live tree must be
    refused from ANY checkout. Resolving it from this
    file's own repo_root instead (the old code) got both
    directions wrong in a worktree: it refused the
    worktree's own DF copy as "the main DF tree", and it
    let a worktree invocation point at the real live tree
    without the identity guard firing. When git cannot
    answer (no git, not a repo), fall back to this
    checkout's own tree: the script's own tree is still
    refused, which is the fail-closed direction for a
    non-git copy.
    """
    common = _git_common_dir(repo_root())
    if common is not None:
        df_dir = common.parent / "third_party" / "df_47_05"
    else:
        df_dir = repo_root() / "third_party" / "df_47_05"
    return LiveStack(
        df_dir=str(df_dir),
        state_dir=str(Path.home() / ".config" / MAIN_STATE_DIR_NAME))


def _norm_display(value):
    """':99.0' -> ':99'; anything else passes through unchanged."""
    match = _DISPLAY_RE.match(value or "")
    return f":{match.group(1)}" if match else value


def _norm_path(value, cwd=None):
    """Expand ~, resolve relative paths against a cwd when
    known, collapse .. — for comparing dirs across sources."""
    path = Path(os.path.expanduser(value or ""))
    if not path.is_absolute() and cwd:
        path = Path(cwd) / path
    return str(path.resolve())


def _is_port(value) -> bool:
    return (isinstance(value, int) and not isinstance(value, bool)
            and 1 <= value <= 65535)


# ------------------------------------------------------------------
# /proc reading (proc_root is injectable so offline tests can use
# a fake /proc tree; production callers pass the default).
# ------------------------------------------------------------------

def _read_text(path: Path):
    try:
        return path.read_text(errors="replace")
    except OSError:
        return None


def _is_zombie(pid: int, proc_root: str = "/proc") -> bool:
    """A zombie holds no resources: it is dead for teardown
    purposes even though the pid lingers until reaped."""
    raw = _read_text(Path(proc_root) / str(pid) / "stat")
    if raw is None:
        return False
    try:
        return raw.rsplit(") ", 1)[1].split()[0] == "Z"
    except (IndexError, ValueError):
        return False


def _read_display(pid: int, proc_root: str = "/proc"):
    raw = _read_text(Path(proc_root) / str(pid) / "environ")
    if raw is None:
        return None
    for item in raw.split("\0"):
        if item.startswith("DISPLAY="):
            return item[len("DISPLAY="):]
    return None


def _read_supervised(pid: int, proc_root: str = "/proc"):
    raw = _read_text(Path(proc_root) / str(pid) / "cgroup")
    if raw is None:
        return None
    return any(_UNIT_CGROUP_RE.search(line)
               for line in raw.splitlines())


def read_proc(pid: int, proc_root: str = "/proc",
              ports: frozenset = frozenset()) -> ProcessInfo | None:
    """The process as seen live, or None when it is gone (or a
    zombie — dead, awaiting reap). A pid whose comm cannot be
    read is treated as gone: it vanished mid-scan."""
    if _is_zombie(pid, proc_root):
        return None
    comm = _read_text(Path(proc_root) / str(pid) / "comm")
    if comm is None:
        return None
    raw_cmdline = _read_text(Path(proc_root) / str(pid) / "cmdline")
    cmdline = (raw_cmdline.rstrip("\0").split("\0")
               if raw_cmdline else None)
    try:
        cwd = os.readlink(Path(proc_root) / str(pid) / "cwd")
    except OSError:
        cwd = None
    return ProcessInfo(
        pid=pid, comm=comm.strip(), cmdline=cmdline, cwd=cwd,
        display=_read_display(pid, proc_root),
        supervised=_read_supervised(pid, proc_root),
        ports=ports)


def listening_ports_by_pid() -> dict[int, set[int]]:
    """pid -> set of listening TCP ports, from ``ss``. Raises
    OSError / subprocess.SubprocessError when ss is missing or
    fails: without the listener map a live-port refusal cannot
    be made, so the caller fails closed instead of guessing."""
    proc = subprocess.run(
        ["ss", "-ltnp"], capture_output=True, text=True,
        timeout=30, check=True)
    by_pid: dict[int, set[int]] = {}
    for line in proc.stdout.splitlines():
        if "LISTEN" not in line:
            continue
        fields = line.split()
        if len(fields) < 4:
            continue
        try:
            port = int(fields[3].rsplit(":", 1)[1].rstrip("]"))
        except ValueError:
            continue
        for pid in _PID_RE.findall(line):
            by_pid.setdefault(int(pid), set()).add(port)
    return by_pid


# ------------------------------------------------------------------
# Stack file
# ------------------------------------------------------------------

def validate_stack(data, live: LiveStack) -> list[str]:
    """Shape + live-marker errors for a parsed stack file. []
    means usable. A stack that names a live marker (display
    :99, ports 5000/8766, the main DF dir, the live state dir)
    is refused here, before any PID is even looked at."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["stack file is not a JSON object"]
    for key in ("track", "df_dir", "state_dir", "display",
                "http_port", "df_port", "pids"):
        if key not in data:
            errors.append(f"missing key: {key}")
    if errors:
        return errors
    if not isinstance(data["track"], str) or not data["track"]:
        errors.append("track must be a non-empty string")
    for key in ("df_dir", "state_dir"):
        if (not isinstance(data[key], str) or not data[key]):
            errors.append(f"{key} must be a non-empty string")
    if not isinstance(data["display"], str) \
            or not _DISPLAY_RE.match(data["display"]):
        errors.append(f"display is not an X display: "
                      f"{data['display']!r}")
    for key in ("http_port", "df_port"):
        if not _is_port(data[key]):
            errors.append(f"{key} is not a valid port: "
                          f"{data[key]!r}")
    if not isinstance(data["pids"], dict):
        errors.append("pids must be an object")
        return errors
    for role in ROLES:
        pid = data["pids"].get(role)
        if pid is not None and (not isinstance(pid, int)
                                or isinstance(pid, bool) or pid <= 0):
            errors.append(f"pids.{role} is not a positive pid: "
                          f"{pid!r}")
    if not any(data["pids"].get(role) is not None for role in ROLES):
        errors.append("pids names no process (all null)")
    if errors:
        return errors
    # Live markers in the recorded values themselves.
    if _norm_display(data["display"]) == _norm_display(live.display):
        errors.append(f"display {data['display']} IS the live "
                      f"display {live.display} — refusing")
    if data["http_port"] == live.daemon_port:
        errors.append(f"http_port {data['http_port']} IS the live "
                      f"daemon port — refusing")
    if data["df_port"] == live.rpc_port:
        errors.append(f"df_port {data['df_port']} IS the live DF "
                      f"RPC port — refusing")
    if _norm_path(data["df_dir"]) == _norm_path(live.df_dir):
        errors.append(f"df_dir {data['df_dir']} IS the main DF "
                      f"tree — refusing")
    if _norm_path(data["state_dir"]) == _norm_path(live.state_dir):
        errors.append(f"state_dir {data['state_dir']} IS the live "
                      f"daemon's state dir — refusing")
    return errors


def load_stack(path: Path | str, live: LiveStack) -> dict:
    """Parse + validate a stack file, or raise StackError."""
    try:
        data = json.loads(Path(path).read_text())
    except FileNotFoundError:
        raise StackError(f"stack file not found: {path}")
    except (OSError, ValueError) as exc:
        raise StackError(f"stack file unreadable ({exc})")
    errors = validate_stack(data, live)
    if errors:
        raise StackError("; ".join(errors))
    return data


def write_stack(path: Path | str, data: dict) -> None:
    """Write a stack file (record mode). Atomic: temp + rename,
    so a half-written file is never mistaken for a stack."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


# ------------------------------------------------------------------
# Per-PID verification
# ------------------------------------------------------------------

def _daemon_flags(cmdline: list | None):
    """(port, df_port, state_dir) for a dfh.py daemon or a
    scratch_daemon.py start, applying dfh.py's defaults for
    absent flags. Returns None when the cmdline is unreadable
    or a present flag has no usable value — both fail closed,
    never guessed."""
    if not cmdline:
        return None
    port, df_port, state_dir = (DEFAULT_DAEMON_PORT,
                                DEFAULT_DAEMON_DF_PORT,
                                DEFAULT_DAEMON_STATE_DIR)
    args = cmdline
    i = 0
    while i < len(args):
        arg = args[i]
        name, sep, inline = arg.partition("=")
        if name in ("--port", "--df-port", "--state-dir"):
            if sep:
                value = inline
            elif i + 1 < len(args):
                i += 1
                value = args[i]
            else:
                return None
            if name == "--state-dir":
                state_dir = value
            else:
                try:
                    number = int(value)
                except ValueError:
                    return None
                if name == "--port":
                    port = number
                else:
                    df_port = number
        i += 1
    return port, df_port, state_dir


def _is_daemon(cmdline: list | None) -> bool:
    """A dfh.py daemon (``dfh.py daemon ...``) or a
    scratch_daemon.py start (which runs the daemon in-process:
    ``scratch_daemon.py start ...``). A bare ``dfh.py start``
    is the launcher that spawns the daemon and exits; it is
    not one."""
    if not cmdline:
        return False
    for i, arg in enumerate(cmdline[:-1]):
        base = Path(arg).name
        if base == "dfh.py" and cmdline[i + 1] == "daemon":
            return True
        if base == "scratch_daemon.py" and cmdline[i + 1] == "start":
            return True
    return False


def _xvfb_display(cmdline: list | None):
    """Display an Xvfb serves, from its cmdline, or None when
    the cmdline is unreadable or carries no display."""
    if not cmdline:
        return None
    for arg in cmdline:
        if _DISPLAY_RE.match(arg):
            return _norm_display(arg)
    return None


def verify_pid(pid: int, role: str, stack: dict, live: LiveStack,
               proc_root: str = "/proc",
               ports_map: dict | None = None
               ) -> tuple[str, str]:
    """Verify one recorded PID. Returns (status, reason) with
    status "down" (gone / zombie — nothing to kill), "ok"
    (verified as this stack's process), or "refuse" (live,
    supervised, or not this stack's process — the whole run
    must stop and kill nothing).

    Order matters: the live checks come first so a live PID is
    always named as live, never as merely "not this stack"."""
    ports = frozenset((ports_map or {}).get(pid, ()))
    proc = read_proc(pid, proc_root, ports)
    if proc is None:
        return "down", f"pid {pid} already gone"
    label = f"pid {pid} {proc.comm}"
    if proc.supervised:
        return ("refuse", f"{label} is supervised "
                f"(urist-*.service) — never touch it")
    if ports & {live.rpc_port, live.daemon_port}:
        held = ", ".join(f"TCP {p}"
                         for p in sorted(ports & {live.rpc_port,
                                                  live.daemon_port}))
        return ("refuse", f"{label} listens on {held} "
                f"(live stack) — refusing")
    if role == "daemon":
        if not _is_daemon(proc.cmdline):
            return ("refuse", f"{label} is not a dfh.py daemon "
                    f"(cmdline: {' '.join(proc.cmdline or [])})")
        flags = _daemon_flags(proc.cmdline)
        if flags is None:
            return ("refuse", f"{label}: daemon flags cannot be "
                    f"determined — fail closed")
        port, df_port, state_dir = flags
        state_dir = _norm_path(state_dir, cwd=proc.cwd)
        if port == live.daemon_port:
            return ("refuse", f"{label}: daemon on live port "
                    f"{live.daemon_port} — refusing")
        if df_port == live.rpc_port:
            return ("refuse", f"{label}: daemon on live RPC "
                    f"{live.rpc_port} — refusing")
        if state_dir == _norm_path(live.state_dir):
            return ("refuse", f"{label}: daemon state dir is the "
                    f"live state dir — refusing")
        if state_dir != _norm_path(stack["state_dir"]):
            return ("refuse", f"{label}: daemon state dir "
                    f"{state_dir} != recorded "
                    f"{stack['state_dir']}")
        if port != stack["http_port"]:
            return ("refuse", f"{label}: daemon port {port} != "
                    f"recorded {stack['http_port']}")
        if df_port != stack["df_port"]:
            return ("refuse", f"{label}: daemon df-port {df_port} "
                    f"!= recorded {stack['df_port']}")
        return "ok", f"{label} daemon (port {port}, df-port " \
                     f"{df_port}, state {state_dir})"
    if role == "df":
        if proc.comm != "Dwarf_Fortress":
            return ("refuse", f"{label} is not a Dwarf_Fortress "
                    f"process")
        df_dir = (_norm_path(proc.cwd)
                  if proc.cwd is not None else None)
        if df_dir == _norm_path(live.df_dir):
            return ("refuse", f"{label}: DF cwd is the main DF "
                    f"dir — refusing")
        display = _norm_display(proc.display)
        if display == _norm_display(live.display):
            return ("refuse", f"{label}: DF on live display "
                    f"{live.display} — refusing")
        if df_dir is None:
            return ("refuse", f"{label}: DF cwd unreadable — "
                    f"fail closed")
        if df_dir != _norm_path(stack["df_dir"]):
            return ("refuse", f"{label}: DF cwd {proc.cwd} != "
                    f"recorded {stack['df_dir']}")
        if display is not None \
                and display != _norm_display(stack["display"]):
            return ("refuse", f"{label}: DF display {display} != "
                    f"recorded {stack['display']}")
        return "ok", f"{label} DF (cwd {proc.cwd}, display " \
                     f"{display})"
    if role == "xvfb":
        if proc.comm != "Xvfb":
            return ("refuse", f"{label} is not an Xvfb process")
        display = _xvfb_display(proc.cmdline)
        if display is None:
            return ("refuse", f"{label}: Xvfb display cannot be "
                    f"determined — fail closed")
        if display == _norm_display(live.display):
            return ("refuse", f"{label}: Xvfb on live display "
                    f"{live.display} — refusing")
        if display != _norm_display(stack["display"]):
            return ("refuse", f"{label}: Xvfb on {display} != "
                    f"recorded {stack['display']}")
        return "ok", f"{label} Xvfb on {display}"
    return "refuse", f"unknown role {role!r}"


def verify_all(stack: dict, live: LiveStack,
               proc_root: str = "/proc",
               ports_map: dict | None = None
               ) -> tuple[dict, list[str]]:
    """Verify every recorded PID. Returns ({role: (status,
    reason)}, [refusal reasons])."""
    results: dict = {}
    refusals: list[str] = []
    for role in ROLES:
        pid = stack["pids"].get(role)
        if pid is None:
            continue
        status, reason = verify_pid(pid, role, stack, live,
                                    proc_root, ports_map)
        results[role] = (pid, status, reason)
        if status == "refuse":
            refusals.append(reason)
    return results, refusals


def port_listeners(stack: dict, ports_map: dict | None = None
                   ) -> dict[str, list[int]]:
    """{role: [pid, ...]} for processes listening on the
    stack's recorded ports. The recorded PIDs themselves are
    excluded — the pid path stops those — so what is left is
    exactly the stale-pid survivor: a process holding a
    recorded port that the stack file does not name (a daemon
    restarted since the stack was recorded, 2026-12-06). A
    pid listening on both recorded ports is listed under
    both roles; the verifier below resolves it once."""
    recorded = {pid for pid in stack["pids"].values()
                if pid is not None}
    listeners: dict[str, list[int]] = {}
    for port, role in ((stack["http_port"], "daemon"),
                       (stack["df_port"], "df")):
        for pid, ports in (ports_map or {}).items():
            if port in ports and pid not in recorded:
                listeners.setdefault(role, []).append(pid)
    return listeners


def verify_port_listeners(stack: dict, live: LiveStack,
                          proc_root: str = "/proc",
                          ports_map: dict | None = None
                          ) -> tuple[dict, list[str]]:
    """Verify every extra listener on the stack's recorded
    ports, with the same discipline as the recorded PIDs: the
    http-port listener must verify as this stack's daemon,
    the df-port listener as this stack's DF (cwd / cmdline /
    ports / display, live markers refused). Returns ({role:
    [pid, ...]} verified listeners to stop, [refusal
    reasons]). A listener that does not belong to the stack —
    foreign, or resolving to the live stack — is refused and
    named with its PID and cmdline, exactly like a refused
    recorded pid. A listener already gone by re-check time
    (vanished between the scan and this call) is skipped,
    not an error."""
    to_stop: dict[str, list[int]] = {}
    refusals: list[str] = []
    seen: set[int] = set()
    for role, pids in port_listeners(stack, ports_map).items():
        for pid in pids:
            if pid in seen:
                continue
            seen.add(pid)
            status, reason = verify_pid(pid, role, stack, live,
                                        proc_root, ports_map)
            if status == "down":
                continue
            if status == "refuse":
                proc = read_proc(pid, proc_root)
                cmdline = (" ".join(proc.cmdline)
                           if proc and proc.cmdline
                           else "(unreadable)")
                refusals.append(f"{reason} (cmdline: {cmdline})")
                continue
            to_stop.setdefault(role, []).append(pid)
    return to_stop, refusals


# ------------------------------------------------------------------
# Killing
# ------------------------------------------------------------------

def _pid_dead(pid: int, proc_root: str = "/proc") -> bool:
    """True when the pid is gone, or a zombie (dead, awaiting
    reap). Same rule as run_df._pid_dead."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return _is_zombie(pid, proc_root)


def _wait_dead(pid: int, timeout: float,
               proc_root: str = "/proc") -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _pid_dead(pid, proc_root):
            return True
        time.sleep(0.2)
    return _pid_dead(pid, proc_root)


def _signal(pid: int, sig: int) -> bool:
    try:
        os.kill(pid, sig)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return False


def stop_one(pid: int, role: str, stack: dict, live: LiveStack,
             daemon_grace_s: float, proc_root: str = "/proc",
             ports_map: dict | None = None) -> tuple[bool, str]:
    """Stop one verified process. The identity is re-verified
    immediately before the signal: a pid recycled between the
    scan and the kill is never signalled. Returns (gone,
    report)."""
    status, reason = verify_pid(pid, role, stack, live, proc_root,
                                ports_map)
    if status == "down":
        return True, f"{role} pid {pid}: already gone"
    if status == "refuse":
        return False, f"{role} pid {pid}: REFUSED at kill time: " \
                      f"{reason} — not signalled"
    if role == "daemon":
        _signal(pid, signal.SIGTERM)
        if _wait_dead(pid, daemon_grace_s, proc_root):
            return True, f"daemon pid {pid}: SIGTERM, exited " \
                         f"gracefully"
        _signal(pid, signal.SIGKILL)
        if _wait_dead(pid, KILL_WAIT_S, proc_root):
            return True, f"daemon pid {pid}: SIGTERM grace " \
                         f"({daemon_grace_s:.0f}s) expired, SIGKILLed"
        return False, f"daemon pid {pid}: STILL ALIVE after " \
                      f"SIGKILL"
    if role == "df":
        # DF ignores SIGTERM: SIGKILL by PID, after the cwd
        # verification above.
        _signal(pid, signal.SIGKILL)
        if _wait_dead(pid, KILL_WAIT_S, proc_root):
            return True, f"df pid {pid}: SIGKILLed"
        return False, f"df pid {pid}: STILL ALIVE after SIGKILL"
    # xvfb
    _signal(pid, signal.SIGTERM)
    if _wait_dead(pid, KILL_WAIT_S, proc_root):
        return True, f"xvfb pid {pid}: SIGTERM, exited"
    _signal(pid, signal.SIGKILL)
    if _wait_dead(pid, KILL_WAIT_S, proc_root):
        return True, f"xvfb pid {pid}: SIGTERM expired, SIGKILLed"
    return False, f"xvfb pid {pid}: STILL ALIVE after SIGKILL"


# ------------------------------------------------------------------
# Port / display verification
# ------------------------------------------------------------------

def port_free(port: int, host: str = "127.0.0.1") -> bool:
    """True when nothing answers a TCP connect on the port."""
    try:
        with socket.create_connection((host, port), timeout=2.0):
            return False
    except (OSError, ValueError):
        return True


def xvfb_socket_free(display: str) -> bool:
    """True when the X11 socket for the display is gone."""
    match = _DISPLAY_RE.match(display or "")
    if not match:
        return True
    return not Path(f"/tmp/.X11-unix/X{match.group(1)}").exists()


# ------------------------------------------------------------------
# Subcommands
# ------------------------------------------------------------------

def _cmd_record(args: argparse.Namespace) -> int:
    live = default_live()
    data = {
        "track": args.track,
        "df_dir": str(Path(args.df_dir).expanduser().resolve()),
        "state_dir": str(Path(args.state_dir).expanduser().resolve()),
        "display": args.display,
        "http_port": args.http_port,
        "df_port": args.df_port,
        "pids": {"daemon": args.daemon_pid, "df": args.df_pid,
                 "xvfb": args.xvfb_pid},
    }
    errors = validate_stack(data, live)
    if errors:
        for err in errors:
            print(f"teardown_scratch: record refused: {err}",
                  file=sys.stderr)
        return 2
    try:
        write_stack(args.out, data)
    except OSError as exc:
        print(f"teardown_scratch: cannot write {args.out}: {exc}",
              file=sys.stderr)
        return 2
    print(f"teardown_scratch: stack recorded: {args.out}")
    for role in ROLES:
        print(f"teardown_scratch:   {role}: "
              f"{data['pids'][role]}")
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    live = default_live()
    try:
        stack = load_stack(args.stack, live)
    except StackError as exc:
        print(f"teardown_scratch: check: {exc}", file=sys.stderr)
        return 2
    try:
        ports_map = listening_ports_by_pid()
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"teardown_scratch: check: cannot list listening "
              f"ports (ss): {exc} — failing closed", file=sys.stderr)
        return 3
    results, refusals = verify_all(stack, live, "/proc", ports_map)
    if refusals:
        for reason in refusals:
            print(f"teardown_scratch: check REFUSED: {reason}",
                  file=sys.stderr)
        return 3
    still_up = []
    for role in ROLES:
        if role not in results:
            continue
        pid, status, reason = results[role]
        print(f"teardown_scratch: check: {role} pid {pid}: "
              f"{status} ({reason})")
        if status != "down":
            still_up.append(f"{role} pid {pid}")
    for name, port in (("http", stack["http_port"]),
                       ("df RPC", stack["df_port"])):
        if not port_free(port):
            still_up.append(f"{name} port {port} still listening")
            print(f"teardown_scratch: check: {name} port {port}: "
                  f"still listening")
    if not xvfb_socket_free(stack["display"]):
        still_up.append(f"X11 socket {stack['display']} still "
                        f"present")
        print(f"teardown_scratch: check: X11 socket "
              f"{stack['display']}: still present")
    if still_up:
        print("teardown_scratch: check: STACK STILL UP: "
              + "; ".join(still_up), file=sys.stderr)
        return 1
    print(f"teardown_scratch: check: stack "
          f"{stack['track']!r} is DOWN")
    return 0


def _cmd_teardown(args: argparse.Namespace) -> int:
    live = default_live()
    try:
        stack = load_stack(args.stack, live)
    except StackError as exc:
        print(f"teardown_scratch: {exc}", file=sys.stderr)
        return 2
    try:
        ports_map = listening_ports_by_pid()
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"teardown_scratch: cannot list listening ports "
              f"(ss): {exc} — failing closed, nothing killed",
              file=sys.stderr)
        return 3
    results, refusals = verify_all(stack, live, "/proc", ports_map)
    if refusals:
        print("teardown_scratch: REFUSED — nothing killed:",
              file=sys.stderr)
        for reason in refusals:
            print(f"teardown_scratch:   {reason}", file=sys.stderr)
        return 3
    for role in ROLES:
        if role in results:
            _, status, reason = results[role]
            print(f"teardown_scratch: {role}: {reason}")
    # Kill-by-port: a recorded pid may be stale (the daemon
    # was restarted since the stack was recorded) while a
    # same-stack process still holds a recorded port. Resolve
    # those listeners and verify them BEFORE anything is
    # killed — a foreign or live listener refuses the whole
    # run, exactly like a refused recorded pid.
    listeners, listener_refusals = verify_port_listeners(
        stack, live, "/proc", ports_map)
    if listener_refusals:
        print("teardown_scratch: REFUSED — nothing killed:",
              file=sys.stderr)
        for reason in listener_refusals:
            print(f"teardown_scratch:   port listener: {reason}",
                  file=sys.stderr)
        return 3
    for role, pids in listeners.items():
        for pid in pids:
            print(f"teardown_scratch: {role}: pid {pid} listens "
                  f"on the recorded port — verified as this "
                  f"stack's {role}, will stop it too")
    gone: dict[str, bool] = {}
    reports: list[str] = []
    listener_survivors: list[str] = []
    for role in ROLES:
        pid = stack["pids"].get(role)
        if pid is not None:
            ok, report = stop_one(pid, role, stack, live,
                                  args.daemon_grace_seconds, "/proc",
                                  ports_map)
            gone[role] = ok
            reports.append(report)
            print(f"teardown_scratch: {report}")
        for extra in listeners.get(role, []):
            ok, report = stop_one(extra, role, stack, live,
                                  args.daemon_grace_seconds,
                                  "/proc", ports_map)
            if not ok:
                listener_survivors.append(
                    f"{role} port listener pid {extra}")
            reports.append(report)
            print(f"teardown_scratch: {report}")
    survivors = [r for r in ROLES
                 if r in gone and not gone[r]]
    survivors += listener_survivors
    # Post-verify: ports and the X11 socket must be free too.
    for name, port in (("http", stack["http_port"]),
                       ("df RPC", stack["df_port"])):
        if not port_free(port):
            survivors.append(f"{name} port {port}")
            print(f"teardown_scratch: {name} port {port} STILL "
                  f"LISTENING", file=sys.stderr)
    if not xvfb_socket_free(stack["display"]):
        survivors.append(f"X11 socket {stack['display']}")
        print(f"teardown_scratch: X11 socket {stack['display']} "
              f"STILL PRESENT", file=sys.stderr)
    if survivors:
        print("teardown_scratch: INCOMPLETE — survivors: "
              + "; ".join(survivors), file=sys.stderr)
        return 1
    print(f"teardown_scratch: stack {stack['track']!r} is DOWN "
          f"(all pids gone, ports free)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Stop one track's scratch DF / daemon / "
                    "Xvfb stack by PID, after verification.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_record = sub.add_parser(
        "record", help="write a stack file for a running stack")
    p_record.add_argument("--track", required=True)
    p_record.add_argument("--df-dir", required=True)
    p_record.add_argument("--state-dir", required=True)
    p_record.add_argument("--display", required=True)
    p_record.add_argument("--http-port", type=int, required=True)
    p_record.add_argument("--df-port", type=int, required=True)
    p_record.add_argument("--daemon-pid", type=int, default=None)
    p_record.add_argument("--df-pid", type=int, default=None)
    p_record.add_argument("--xvfb-pid", type=int, default=None)
    p_record.add_argument("--out", required=True)
    p_record.set_defaults(fn=_cmd_record)

    p_teardown = sub.add_parser(
        "teardown", help="stop the stack in a stack file")
    p_teardown.add_argument("--stack", required=True)
    p_teardown.add_argument(
        "--daemon-grace-seconds", type=float,
        default=DEFAULT_DAEMON_GRACE_S,
        help="how long to wait after the daemon's SIGTERM before "
             "SIGKILL (default 180: dfh.py's STOP_WAIT_TIMEOUT_S; "
             "observed graceful stops run 53-130 s)")
    p_teardown.set_defaults(fn=_cmd_teardown)

    p_check = sub.add_parser(
        "check", help="coordinator gate: is the stack down? "
                      "(kills nothing)")
    p_check.add_argument("--stack", required=True)
    p_check.set_defaults(fn=_cmd_check)

    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
