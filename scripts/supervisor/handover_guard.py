#!/usr/bin/env python3
"""Handover guard decision for scripts/install-supervisor.sh.

The install script's handover (step 4) must not start
urist-stack.target while a MANUAL main-stack process is still
alive — the supervised units would fight it for Xvfb :99, DFHack
RPC 5000, and daemon HTTP 8766. But the old guard refused on ANY
``Dwarf_Fortress`` process, so after the 2026-12-03 20:00 UTC
recovery it blocked the handover on two tracks' SCRATCH DFs
(:97/:98, RPC 5001/5002, daemons 8767/8768) while nothing was on
:99 / 5000 / 8766 at all.

The decision rule (``decide`` — pure, unit-testable, takes a
process listing, returns allow/refuse + the reason):

* A process is a CONFLICT — refuse, naming it — when it is a
  manual (not supervised) process holding a main-stack marker:
  listening on TCP 5000 or 8766, an Xvfb on :99, a
  ``Dwarf_Fortress`` whose cwd is the main DF dir or whose
  DISPLAY is :99, or a ``dfh.py daemon`` whose --port is 8766,
  whose --df-port is 5000 (the default when the flag is absent),
  or whose --state-dir is the main state dir.
* A process is SCRATCH — ignored — when it is a known
  non-main instance: another display, another RPC/daemon port,
  another DF dir / state dir.
* A process whose identity cannot be determined (unreadable
  cmdline/cwd/environ, unparseable flags) FAILS CLOSED: refuse,
  never guessed as scratch.
* A process running under a ``urist-*.service`` cgroup is the
  supervisor's own — the target's own processes, not manual
  leftovers — and is ignored. (The guard only runs in the
  install script when the target is inactive, so in practice
  there are no supervised processes to ignore; the exclusion
  is what makes a standalone ``--check`` report allow while
  the live stack is up and scratch DFs are running.)

``--check`` gathers the live process table (/proc + ``ss``) and
prints ALLOW / REFUSE, exiting 0 / 4. It never starts or stops
anything. Collection failure (``ss`` missing/unusable) also
refuses: without the listener map the decision cannot be made.
"""
import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

MAIN_DISPLAY = ":99"
MAIN_RPC_PORT = 5000
MAIN_DAEMON_PORT = 8766
MAIN_STATE_DIR_NAME = "df-agent-harness-scratch-s2"
DEFAULT_DAEMON_PORT = 8765
DEFAULT_DAEMON_DF_PORT = 5000
DEFAULT_DAEMON_STATE_DIR = "~/.config/df-agent-harness"

EXIT_ALLOW = 0
EXIT_REFUSE = 4

_UNIT_CGROUP_RE = re.compile(r"(?:^|/)urist-[^/]*\.service(?:/|$)")
_PID_RE = re.compile(r"pid=(\d+)")
_DISPLAY_RE = re.compile(r"^:(\d+)(?:\.\d+)?$")


class GuardError(Exception):
    """The live process table cannot be collected: fail closed."""


@dataclass(frozen=True)
class MainStack:
    """The supervised stack's footprint: what a manual process
    must not hold."""

    display: str = MAIN_DISPLAY
    rpc_port: int = MAIN_RPC_PORT
    daemon_port: int = MAIN_DAEMON_PORT
    df_dir: str = ""
    state_dir: str = ""


@dataclass
class ProcessInfo:
    """One process, as seen live. ``None`` fields are unreadable
    (vanished mid-scan, unreadable /proc entry) — not "absent".
    ``ports`` is the set of TCP ports the process listens on
    (empty when it listens on none); the listener map is always
    known by the time ``decide`` runs, or collection refused
    first."""

    pid: int
    comm: str
    cmdline: list | None = None
    cwd: str | None = None
    display: str | None = None
    supervised: bool | None = None
    ports: frozenset = frozenset()

    def label(self) -> str:
        cmd = " ".join(self.cmdline) if self.cmdline else self.comm
        return f"pid {self.pid} {self.comm} [{cmd}]"


@dataclass
class Decision:
    allowed: bool
    conflicts: list = field(default_factory=list)
    ignored: list = field(default_factory=list)


def _norm_display(value):
    """':99.0' -> ':99'; anything else passes through unchanged."""
    match = _DISPLAY_RE.match(value or "")
    return f":{match.group(1)}" if match else value


def _norm_path(value, cwd=None):
    """Expand ~, resolve relative paths against the process's cwd
    when known, collapse .. — for comparing dirs across sources."""
    path = Path(os.path.expanduser(value or ""))
    if not path.is_absolute() and cwd:
        path = Path(cwd) / path
    return str(path.resolve())


def _xvfb_display(proc):
    """Display an Xvfb serves, from its cmdline (':99'), or None
    when the cmdline is unreadable or carries no display."""
    if not proc.cmdline:
        return None
    for arg in proc.cmdline:
        if _DISPLAY_RE.match(arg):
            return _norm_display(arg)
    return None


def _daemon_flags(proc):
    """(port, df_port, state_dir) for a dfh.py daemon, applying
    dfh.py's defaults for absent flags. Returns None when the
    cmdline is unreadable or a present flag has no usable value
    — both fail closed, never guessed."""
    if not proc.cmdline:
        return None
    port, df_port, state_dir = (DEFAULT_DAEMON_PORT,
                                DEFAULT_DAEMON_DF_PORT,
                                DEFAULT_DAEMON_STATE_DIR)
    args = proc.cmdline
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


def _is_daemon(proc):
    """A dfh.py daemon: a cmdline token naming dfh.py followed by
    the 'daemon' verb. (``dfh.py start`` is the launcher that
    spawns the daemon and exits; it is not one.)"""
    if not proc.cmdline:
        return False
    for i, arg in enumerate(proc.cmdline[:-1]):
        if Path(arg).name == "dfh.py" and proc.cmdline[i + 1] == "daemon":
            return True
    return False


def decide(processes, main):
    """Allow or refuse the handover for a process listing.

    Refuse (with every conflicting process named) on any manual
    process holding a main-stack marker; allow when every
    relevant process is scratch, supervised, or irrelevant.
    An undeterminable relevant process fails closed (refuse).
    """
    conflicts = []
    ignored = []
    main_df_dir = _norm_path(main.df_dir) if main.df_dir else ""
    main_state_dir = _norm_path(main.state_dir) if main.state_dir else ""
    main_ports = {main.rpc_port, main.daemon_port}

    for proc in processes:
        if proc.supervised:
            ignored.append(f"{proc.label()}: supervised (urist unit)")
            continue
        held = sorted(set(proc.ports) & main_ports)
        if held:
            held_str = ", ".join(f"TCP {port}" for port in held)
            conflicts.append(
                f"{proc.label()}: listening on {held_str} "
                f"(main stack)")
            continue
        if proc.comm == "Xvfb":
            display = _xvfb_display(proc)
            if display is None:
                conflicts.append(
                    f"{proc.label()}: Xvfb display cannot be "
                    f"determined (fail closed)")
            elif display == _norm_display(main.display):
                conflicts.append(
                    f"{proc.label()}: Xvfb on {main.display} "
                    f"(main stack)")
            else:
                ignored.append(
                    f"{proc.label()}: Xvfb on {display} (scratch)")
            continue
        if proc.comm == "Dwarf_Fortress":
            df_dir = (_norm_path(proc.cwd)
                      if proc.cwd is not None else None)
            display = _norm_display(proc.display)
            if main_df_dir and df_dir == main_df_dir:
                conflicts.append(
                    f"{proc.label()}: DF cwd is the main DF dir "
                    f"{main.df_dir}")
            elif display == _norm_display(main.display):
                conflicts.append(
                    f"{proc.label()}: DF on display {main.display} "
                    f"(main stack)")
            elif (df_dir is not None and df_dir != main_df_dir
                    and display is not None
                    and display != _norm_display(main.display)):
                ignored.append(
                    f"{proc.label()}: scratch DF "
                    f"(cwd {proc.cwd}, display {display})")
            else:
                conflicts.append(
                    f"{proc.label()}: DF identity cannot be "
                    f"determined (cwd={proc.cwd!r}, "
                    f"display={proc.display!r}) — fail closed")
            continue
        if _is_daemon(proc):
            flags = _daemon_flags(proc)
            if flags is None:
                conflicts.append(
                    f"{proc.label()}: daemon flags cannot be "
                    f"determined (fail closed)")
                continue
            port, df_port, state_dir = flags
            state_dir = _norm_path(state_dir, cwd=proc.cwd)
            if port == main.daemon_port:
                conflicts.append(
                    f"{proc.label()}: daemon on port "
                    f"{main.daemon_port} (main stack)")
            elif df_port == main.rpc_port:
                conflicts.append(
                    f"{proc.label()}: daemon on RPC "
                    f"{main.rpc_port} (main stack)")
            elif main_state_dir and state_dir == main_state_dir:
                conflicts.append(
                    f"{proc.label()}: daemon state dir is the "
                    f"main state dir {main.state_dir}")
            else:
                ignored.append(
                    f"{proc.label()}: scratch daemon "
                    f"(port {port}, df-port {df_port})")
            continue
        # Anything else holds no main-stack marker: irrelevant.
    return Decision(allowed=not conflicts,
                    conflicts=conflicts, ignored=ignored)


def _listening_ports_by_pid():
    """pid -> set of listening TCP ports, from ``ss``. Raises
    GuardError when ss is missing or fails: without the listener
    map the decision cannot be made, so the check refuses."""
    try:
        proc = subprocess.run(
            ["ss", "-ltnp"], capture_output=True, text=True,
            timeout=30, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GuardError(f"cannot list listening ports (ss): {exc}")
    by_pid = {}
    for line in proc.stdout.splitlines():
        if "LISTEN" not in line:
            continue
        fields = line.split()
        if len(fields) < 4:
            continue
        local = fields[3]
        try:
            port = int(local.rsplit(":", 1)[1].rstrip("]"))
        except ValueError:
            continue
        for pid in _PID_RE.findall(line):
            by_pid.setdefault(int(pid), set()).add(port)
    return by_pid


def _read_text(path):
    try:
        return Path(path).read_text(errors="replace")
    except OSError:
        return None


def _read_cwd(pid):
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return None


def _read_display(pid):
    raw = _read_text(f"/proc/{pid}/environ")
    if raw is None:
        return None
    for item in raw.split("\0"):
        if item.startswith("DISPLAY="):
            return item[len("DISPLAY="):]
    return None


def _read_supervised(pid):
    raw = _read_text(f"/proc/{pid}/cgroup")
    if raw is None:
        return None
    return any(_UNIT_CGROUP_RE.search(line) for line in raw.splitlines())


def _is_zombie(pid):
    """A zombie holds no resources (no fds, no ports, no cwd):
    it cannot fight the stack, so it is skipped rather than
    failing closed on its unreadable fields."""
    raw = _read_text(f"/proc/{pid}/stat")
    if raw is None:
        return False
    try:
        return raw.rsplit(") ", 1)[1].split()[0] == "Z"
    except (IndexError, ValueError):
        return False


def collect():
    """The live process table as ProcessInfo records. Processes
    that vanish mid-scan are skipped (they hold nothing);
    processes whose fields cannot be read are kept with None
    fields so decide() fails closed on them."""
    by_pid = _listening_ports_by_pid()
    processes = []
    try:
        entries = os.listdir("/proc")
    except OSError as exc:
        raise GuardError(f"cannot list /proc: {exc}")
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        comm = _read_text(f"/proc/{pid}/comm")
        if comm is None:
            continue  # vanished; holds nothing
        if _is_zombie(pid):
            continue  # dead; holds nothing
        raw_cmdline = _read_text(f"/proc/{pid}/cmdline")
        cmdline = (raw_cmdline.rstrip("\0").split("\0")
                   if raw_cmdline else None)
        processes.append(ProcessInfo(
            pid=pid,
            comm=comm.strip(),
            cmdline=cmdline,
            cwd=_read_cwd(pid),
            display=_read_display(pid),
            supervised=_read_supervised(pid),
            ports=frozenset(by_pid.get(pid, ()))))
    return processes


def _default_main():
    repo = Path(__file__).resolve().parents[2]
    return MainStack(
        df_dir=str(repo / "third_party" / "df_47_05"),
        state_dir=str(Path.home() / ".config" / MAIN_STATE_DIR_NAME))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Handover guard: refuse only on a manual "
                    "main-stack process.")
    parser.add_argument("--check", action="store_true",
                        help="decide on the live process table")
    parser.add_argument("--display", default=MAIN_DISPLAY)
    parser.add_argument("--rpc-port", type=int, default=MAIN_RPC_PORT)
    parser.add_argument("--daemon-port", type=int,
                        default=MAIN_DAEMON_PORT)
    parser.add_argument("--df-dir", default=None)
    parser.add_argument("--state-dir", default=None)
    args = parser.parse_args(argv)
    if not args.check:
        parser.error("--check is the only mode")
    main_stack = _default_main()
    main_stack = MainStack(
        display=args.display,
        rpc_port=args.rpc_port,
        daemon_port=args.daemon_port,
        df_dir=args.df_dir or main_stack.df_dir,
        state_dir=args.state_dir or main_stack.state_dir)
    try:
        processes = collect()
    except GuardError as exc:
        print(f"handover-guard: REFUSE — {exc}", file=sys.stderr)
        return EXIT_REFUSE
    decision = decide(processes, main_stack)
    if decision.allowed:
        print("handover-guard: ALLOW — no manual main-stack "
              "process")
        for line in decision.ignored:
            print(f"handover-guard: ignored: {line}")
        return EXIT_ALLOW
    print("handover-guard: REFUSE — manual main-stack process(es) "
          "still alive:", file=sys.stderr)
    for line in decision.conflicts:
        print(f"handover-guard: conflict: {line}", file=sys.stderr)
    return EXIT_REFUSE


if __name__ == "__main__":
    sys.exit(main())
