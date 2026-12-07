#!/usr/bin/env python3
"""scratch_daemon — run the second (scratch-fort) daemon instance.

LP-26 proof vehicle: Udibendok (region5) runs on the scratch DF
(Xvfb :98, DFHack RPC 5001) beside the live fort. The LP-26 bars
are planner-loop decisions, so the proof runs need the daemon's
planner loop pointed at the scratch DF — a second daemon instance
with its own state dir (config, token, journal.db, pid, log), its
own HTTP port, and ``df_dir`` pointed at the scratch DF tree.
Nothing here touches the live state dir, the live ports, or the
live DF.

Usage (from the repo root, on the machine that runs the forts):

    .venv/bin/python scripts/scratch_daemon.py init
    .venv/bin/python scripts/scratch_daemon.py start
    .venv/bin/python scripts/scratch_daemon.py status
    .venv/bin/python scripts/scratch_daemon.py stop

``init`` writes the scratch config.json (HTTP 8770, DFHack 5001,
display :98, df_dir scratch/m2-embark/df, diary off, loop paused
so the first start does not decide before the coordinator has
verified the fort). ``start`` refuses when the scratch DF's RPC
does not answer, when DFH_AGENT_TOKEN is set in the environment
(the env token would shadow the scratch token file — the scratch
daemon would then accept the live token), or when any guard in
:func:`validate_setup` fails. All paths derive from this file's
location and $HOME — no hardcoded machine paths, so it works on
the VM and on Mikey's machine wherever the repo is checked out;
``--df-dir`` / ``--state-dir`` override the defaults.

The scratch daemon is NOT supervised: there is no systemd unit
for it (urist-df-scratch.service supervises the scratch DF only,
not a daemon). The coordinator starts/stops it by hand per proof
run, and must stop it before any live-daemon maintenance that
assumes a single daemon (e.g. a full-stack restart). Its
journal lives at ``<state-dir>/journal.db`` — that file, not the
live journal, is where LP-26 proof is read from.

Exit codes: 0 ok, 1 a guard / preflight / daemon failure, 2 bad
flags or a refused config overwrite.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

#: The scratch daemon's ports. 8770 is the first port of the
#: 877x scratch range (8771 was already taken by an explicit
#: R2-11 proof run); the live daemon is on 8766/5000, so the
#: scratch default must stay off 8766. The scratch DF already
#: listens on RPC 5001 (urist-df-scratch.service) and Xvfb :98.
DEFAULT_HTTP_PORT = 8770
DEFAULT_DF_PORT = 5001
DEFAULT_DISPLAY = ":98"
LIVE_HTTP_PORT = 8766
LIVE_DF_PORT = 5000

#: State-dir leaf name. The live dir is the daemon default
#: (daemon.default_state_dir); the scratch dir is a sibling so a
#: typo can never resolve to the live one.
STATE_DIR_NAME = "df-agent-harness-scratch"

#: The config keys init owns. A present config.json whose six
#: keys all match is "already configured"; a mismatch refuses
#: without --force (the scratch dir is cheap to rebuild, a
#: silently-rewritten config is not). Owning six keys means
#: init may only SET those six: every other key already in
#: the file (decider, intervals, thresholds, ...) is
#: preserved by the merge in write_scratch_config — init
#: must never be the thing that flips decider back to rule.
SCRATCH_CONFIG_KEYS = ("http_port", "df_port", "display", "df_dir",
                       "diary_enabled", "loop_paused")


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def default_state_dir() -> Path:
    """``~/.config/df-agent-harness-scratch`` (or
    ``$XDG_CONFIG_HOME/df-agent-harness-scratch``)."""
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / STATE_DIR_NAME
    return Path.home() / ".config" / STATE_DIR_NAME


def default_df_dir() -> Path:
    return repo_root() / "scratch" / "m2-embark" / "df"


def _git_common_dir(checkout: Path) -> Path | None:
    """The git common dir for ``checkout``, or None when git
    cannot answer (no git binary, not a repo, timeout, a
    common dir that is not a ``.git`` dir). A linked
    worktree's common dir is the MAIN checkout's ``.git`` —
    that is the property the live-tree lookup relies on.
    Returns the resolved absolute path."""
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


def main_df_dir() -> Path:
    """The LIVE DF tree: ``<main checkout>/third_party/df_47_05``.

    The main checkout is the parent of the git common dir, so
    the live tree resolves to the main checkout even when this
    script runs from a linked worktree — a worktree's own
    ``third_party/df_47_05`` copy is a different directory
    from the live tree and must NOT be refused, and the real
    live tree must be refused from ANY checkout. Resolving it
    from this file's own repo_root instead (the old code)
    got both directions wrong in a worktree: it refused the
    worktree's own DF copy as "the main DF tree", and it let
    a worktree invocation point at the real live tree without
    the identity guard firing (the only thing then standing
    between a scratch daemon and the live fort was the
    incidental region5 absence). When git cannot answer (no
    git, not a repo), fall back to this checkout's own tree:
    the script's own tree is still refused, which is the
    fail-closed direction for a non-git copy.
    """
    common = _git_common_dir(repo_root())
    if common is not None:
        return common.parent / "third_party" / "df_47_05"
    return repo_root() / "third_party" / "df_47_05"


def scratch_config(df_dir: Path | str,
                   http_port: int = DEFAULT_HTTP_PORT,
                   df_port: int = DEFAULT_DF_PORT,
                   display: str = DEFAULT_DISPLAY) -> dict:
    """The scratch config.json contents.

    ``diary_enabled`` False: proof runs are instrument runs, not
    story runs — a diary would spend model calls narrating a
    scratch fort into a scratch diary.md nobody reads (the file
    would live in the scratch state dir, so the live diary is
    never polluted either way). ``loop_paused`` True: the first
    start must not decide before the coordinator has verified
    the fort (GUARD 1 + stocks + workshop list) and resumed the
    loop deliberately. Both are one-line config flips back.
    """
    return {
        "http_port": http_port,
        "df_port": df_port,
        "display": display,
        "df_dir": str(df_dir),
        "diary_enabled": False,
        "loop_paused": True,
    }


def _is_port(value) -> bool:
    return (isinstance(value, int) and not isinstance(value, bool)
            and 1 <= value <= 65535)


def validate_setup(state_dir: Path | str, df_dir: Path | str,
                   http_port: int, df_port: int,
                   dfh=None) -> list[str]:
    """Guard list for a scratch-daemon setup; [] means go.

    Every guard names the live thing it protects: the state dir
    must not be the live state dir, the ports must not be the
    live ports, df_dir must not be the main DF tree (the MAIN
    checkout's tree, resolved via the git common dir — see
    :func:`main_df_dir` — so a worktree's own DF copy passes
    and the live tree is refused from any checkout), and the
    proof fort (region5) must actually be present under df_dir.
    ``dfh`` is the loaded scripts/dfh.py module (for the live
    default state dir) — None resolves it lazily so pure
    callers/tests can pass a stub.
    """
    errors: list[str] = []
    try:
        state = Path(state_dir).expanduser().resolve()
    except (TypeError, ValueError):
        return [f"state dir is not a usable path: {state_dir!r}"]
    try:
        df = Path(df_dir).expanduser().resolve()
    except (TypeError, ValueError):
        return [f"df dir is not a usable path: {df_dir!r}"]
    if dfh is None:
        dfh = load_dfh()
    live_state = Path(dfh.default_state_dir()).resolve()
    if state == live_state:
        errors.append(
            f"state dir {state} IS the live daemon's state dir "
            f"({live_state}) — refusing: a scratch start would "
            f"overwrite the live config.json and journal")
    if not _is_port(http_port):
        errors.append(f"http port is not a valid port: {http_port!r}")
    elif http_port == LIVE_HTTP_PORT:
        errors.append(
            f"http port {http_port} IS the live daemon's port — "
            f"refusing: two daemons cannot share it")
    if not _is_port(df_port):
        errors.append(f"df port is not a valid port: {df_port!r}")
    elif df_port == LIVE_DF_PORT:
        errors.append(
            f"df port {df_port} IS the live DF's RPC port — "
            f"refusing: the scratch daemon would drive the live fort")
    main_df = main_df_dir().resolve()
    if df == main_df:
        errors.append(
            f"df dir {df} IS the main DF tree — refusing: the "
            f"scratch daemon's quicksave/backup guardrails would "
            f"read and write the live fort's saves")
    if not df.is_dir():
        errors.append(f"df dir does not exist: {df}")
    elif not (df / "data" / "save" / "region5").is_dir():
        errors.append(
            f"no region5 save under {df / 'data' / 'save'} — the "
            f"proof fort is not restored; load it first "
            f"(scratch/reload_scratch.py) and re-run init")
    return errors


def config_mismatches(state_dir: Path | str,
                      wanted: dict) -> list[str]:
    """Differences between an existing config.json and the
    wanted scratch config (subset: the six owned keys only).
    [] means the file already matches (or is absent — the
    caller treats absence as "write it"). A malformed or
    non-dict file is reported as one mismatch, never read as
    matching.
    """
    path = Path(state_dir) / "config.json"
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        return [f"config.json is unreadable ({exc}); refusing to "
                f"overwrite it blindly — inspect or delete it first"]
    if not isinstance(data, dict):
        return ["config.json is not a JSON object; refusing to "
                "overwrite it blindly"]
    out = []
    for key in SCRATCH_CONFIG_KEYS:
        if data.get(key) != wanted[key]:
            out.append(f"{key}: {data.get(key)!r} != {wanted[key]!r}")
    return out


def _read_config_dict(path: Path) -> dict | None:
    """The existing config.json as a dict, or None when it is
    absent, unreadable, or not a JSON object. The caller has
    already refused the malformed cases without --force via
    :func:`config_mismatches`, so None here only means
    "nothing to merge" (absent file, or a malformed file
    being replaced under --force)."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_scratch_config(state_dir: Path | str, wanted: dict,
                         force: bool = False) -> tuple[bool, str]:
    """Write the scratch config.json. Returns (ok, message).

    Merges, never clobbers: the six owned keys are set to
    ``wanted`` and every other key already in the file is kept
    as-is — decider, intervals, thresholds, anything else the
    helper does not own. ``--force`` overrides only the
    owned-key mismatch refusal, never the merge: even a forced
    overwrite preserves the non-owned keys. A missing file is
    written fresh with the six owned keys. A malformed or
    non-dict file still refuses without --force; with --force
    it is replaced by the six owned keys, since there is
    nothing parseable to preserve. A config whose owned keys
    already match is left byte-for-byte alone — there is
    nothing to change, and rewriting it is how the old code
    silently wiped decider (G7, 2026-12-02). Never touches
    any other file in the state dir (in particular never the
    token: a re-init must not rotate the bearer token the
    coordinator already uses).
    """
    state = Path(state_dir)
    mismatches = config_mismatches(state, wanted)
    if mismatches and not force:
        return False, ("config.json already exists with different "
                       "scratch values: " + "; ".join(mismatches)
                       + " — re-run with --force to overwrite")
    path = state / "config.json"
    if not mismatches and path.exists():
        # Already configured: nothing to change. Do not
        # rewrite the file — a rewrite is what used to wipe
        # the non-owned keys.
        return True, f"config.json already configured: {path}"
    existing = _read_config_dict(path)
    merged = {**existing, **wanted} if existing is not None \
        else dict(wanted)
    try:
        state.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(merged, indent=2) + "\n")
    except OSError as exc:
        return False, f"cannot write {path}: {exc}"
    if mismatches:
        return True, (f"config.json overwritten (--force): "
                      f"{path}")
    return True, f"config.json written: {path}"


def rpc_reachable(host: str, port: int,
                  timeout: float = 5.0) -> bool:
    """TCP connect to the DFHack RPC port, no bytes sent.

    A connect is not a game action: nothing is read, nothing
    advances, DF never notices. False means the scratch DF is
    not up (or not on this port) — starting the daemon then
    would journal a dead game instead of a proof run.
    """
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def load_dfh():
    """Load scripts/dfh.py as a module (same pattern as
    tests/test_dfh.py — dfh.py is a script, not a package)."""
    spec = importlib.util.spec_from_file_location(
        "dfh", Path(__file__).resolve().parent / "dfh.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _delegate(argv: list[str]) -> int:
    return load_dfh().main(argv)


def _resolve_dirs(args: argparse.Namespace
                    ) -> tuple[Path, Path]:
    """(state_dir, df_dir) for this invocation: the flags when
    given, else the defaults. Both resolved absolute."""
    state_dir = Path(args.state_dir).expanduser().resolve() \
        if args.state_dir else default_state_dir()
    df_dir = Path(args.df_dir).expanduser().resolve() \
        if args.df_dir else default_df_dir()
    return state_dir, df_dir


def _cmd_init(args: argparse.Namespace) -> int:
    state_dir, df_dir = _resolve_dirs(args)
    wanted = scratch_config(df_dir, args.http_port, args.df_port,
                            args.display)
    errors = validate_setup(state_dir, df_dir, args.http_port,
                            args.df_port)
    if errors:
        for err in errors:
            print(f"scratch_daemon: {err}", file=sys.stderr)
        return 1
    ok, msg = write_scratch_config(state_dir, wanted,
                                   force=args.force)
    print(f"scratch_daemon: {msg}")
    if ok:
        print(f"scratch_daemon: state dir {state_dir}")
        print(f"scratch_daemon: df dir {df_dir} "
              f"(region5 present)")
        print("scratch_daemon: next: scratch_daemon.py start "
              "(loop starts PAUSED — resume it deliberately, "
              "POST /v1/control/daemon/resume on port "
              f"{args.http_port}, after the preflight)")
    return 0 if ok else 2


def _guard_start_env() -> list[str]:
    """Environment guards for start: DFH_AGENT_TOKEN set would
    shadow the scratch token file (load_or_create_token prefers
    the env), so the scratch daemon would accept the live token.
    Refusing is cheaper than debugging a 401 / a shared token.
    """
    if os.environ.get("DFH_AGENT_TOKEN"):
        return ["DFH_AGENT_TOKEN is set in this environment — "
                "unset it before starting the scratch daemon, "
                "or the scratch daemon will accept the live "
                "token instead of its own token file"]
    return []


def _cmd_start(args: argparse.Namespace) -> int:
    state_dir, df_dir = _resolve_dirs(args)
    errors = validate_setup(state_dir, df_dir, args.http_port,
                            args.df_port)
    errors += _guard_start_env()
    if errors:
        for err in errors:
            print(f"scratch_daemon: {err}", file=sys.stderr)
        return 1
    if not (Path(state_dir) / "config.json").exists():
        print("scratch_daemon: no config.json in the scratch "
              f"state dir {state_dir} — run init first",
              file=sys.stderr)
        return 1
    # dfh start only overrides the ports from argv — df_dir,
    # display, diary, and loop_paused come from config.json, so
    # a stale config would silently point the daemon at the
    # wrong DF. Refuse; init --force is the fix.
    wanted = scratch_config(df_dir, args.http_port, args.df_port,
                            args.display)
    mismatches = config_mismatches(state_dir, wanted)
    if mismatches:
        print("scratch_daemon: config.json does not match the "
              "requested scratch setup: " + "; ".join(mismatches)
              + " — re-run init (with --force to overwrite)",
              file=sys.stderr)
        return 1
    if not args.no_rpc_check and not rpc_reachable(
            "127.0.0.1", args.df_port):
        print(f"scratch_daemon: scratch DF RPC 127.0.0.1:"
              f"{args.df_port} does not answer — is the scratch "
              f"DF running (urist-df-scratch.service / "
              f"scratch/reload_scratch.py)? Refusing to start "
              f"a daemon against a dead game "
              f"(--no-rpc-check to skip this)",
              file=sys.stderr)
        return 1
    print(f"scratch_daemon: starting scratch daemon "
          f"(state {state_dir}, http :{args.http_port}, "
          f"DFHack :{args.df_port}, display {args.display})")
    return _delegate(["start",
                      "--state-dir", str(state_dir),
                      "--port", str(args.http_port),
                      "--df-port", str(args.df_port)])


def _cmd_stop(args: argparse.Namespace) -> int:
    state_dir, _ = _resolve_dirs(args)
    return _delegate(["stop", "--state-dir", str(state_dir)])


def _cmd_status(args: argparse.Namespace) -> int:
    state_dir, _ = _resolve_dirs(args)
    return _delegate(["status", "--state-dir", str(state_dir)])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Second daemon instance for the scratch fort "
                    "(LP-26 Udibendok proof).")
    parser.add_argument(
        "--state-dir", default=None,
        help="scratch state dir (default "
             "~/.config/df-agent-harness-scratch)")
    parser.add_argument(
        "--df-dir", default=None,
        help="scratch DF dir (default <repo>/scratch/m2-embark/df)")
    parser.add_argument("--http-port", type=int,
                        default=DEFAULT_HTTP_PORT,
                        help="scratch daemon HTTP port (default 8770)")
    parser.add_argument("--df-port", type=int,
                        default=DEFAULT_DF_PORT,
                        help="scratch DFHack RPC port (default 5001)")
    parser.add_argument("--display", default=DEFAULT_DISPLAY,
                        help="X display of the scratch DF "
                             "(default :98)")
    sub = parser.add_subparsers(dest="command", required=True)
    p_init = sub.add_parser(
        "init", help="write (or verify) the scratch config.json")
    p_init.add_argument(
        "--force", action="store_true",
        help="overwrite a mismatching config.json")
    p_init.set_defaults(fn=_cmd_init)
    p_start = sub.add_parser("start", help="start the scratch daemon")
    p_start.add_argument(
        "--no-rpc-check", action="store_true",
        help="skip the DFHack RPC preflight (the daemon will "
             "start against a dead game)")
    p_start.set_defaults(fn=_cmd_start)
    p_stop = sub.add_parser("stop", help="stop the scratch daemon")
    p_stop.set_defaults(fn=_cmd_stop)
    p_status = sub.add_parser(
        "status", help="scratch daemon status as JSON")
    p_status.set_defaults(fn=_cmd_status)
    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
