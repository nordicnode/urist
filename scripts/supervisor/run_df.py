#!/usr/bin/env python3
"""run_df.py — systemd wrapper that keeps one DF instance in its fort.

systemd cannot supervise DF directly: DF must be (re)launched, then a
save loaded through DFHack RPC, then the pause verified (GUARD 1) —
and a bare DF process at the title screen is not a recovered fort.
This wrapper owns the whole sequence:

  1. Kill any stale DF in the target dir (PID + cwd, never bare pkill).
  2. Run the reload command (reload_fort.py --exact for main,
     reload_scratch.py for scratch), which launches ./dfhack, loads
     the save, and verifies the pause. A nonzero reload exits this
     wrapper with the reload's own exit code, so systemd restarts
     it (Restart=on-failure) — except exit 2 (missing save), which
     RestartPreventExitStatus=2 keeps from restarting (H3).
  3. Find the DF pid by scanning /proc for a Dwarf_Fortress process
     whose cwd is the target dir, then notify systemd ready
     (Type=notify: units ordered After= this one only start once the
     fort is loaded and paused).
  4. Watch the pid. If DF dies, classify the death from the log
     tails (classify_df_death): a signal death exits 1 -> systemd
     relaunches and reloads the fort from the last save; a clean
     exit (the fort fell / DF quit: onMapUnload in stderr.log, no
     shell signal notice) exits 4, which RestartPreventExitStatus
     in the DF units keeps systemd from restarting — reloading a
     fallen fort's save just replays the fall forever (2026-12-12:
     Withered game-over, clean exit, 15 s systemd restart beating
     fort_watch's 60 s resurrection guard every cycle). Resurrecting
     a fallen fort is fort_watch's guarded job, not the
     supervisor's. On SIGTERM/SIGINT (systemctl stop), SIGKILL the
     DF pid (DF ignores SIGTERM) and exit 0 — a clean stop, not a
     crash. Every watched death is also recorded in
     logs/df-crashes.jsonl (see record_df_crash), so the crash
     count is durable instead of reconstructed from coredumpctl
     by hand.

Live-save pointer (2026-12-11): the main unit no longer pins a
save folder in its reload command — the pin went stale when the
fort was played from a dated backup (live 341 vs pinned 332
base, a ~9-year rollback on install). With --save-pointer /
--save-dir, the reload command carries a
{save} placeholder and dfagent_harness.save_pointer resolves
it from <state-dir>/live-save.json (written by the daemon's
verified quicksave, fort_watch restores, and
install-supervisor.sh --save), advancing a missing/lagging
pointer to the newest intact dated backup the journal proves
the fort reached, and REFUSING (exit 2, RestartPreventExitStatus)
when the pointer save is missing/torn — never falling back to
the stale pin. Without those flags (scratch unit) the reload
command runs verbatim, as before.

Requested reloads (eval suite): the suite runner may ask this
wrapper to load a different save for ONE restart (e.g. the S0
anchor for a benchmark tier) instead of the pinned save. The
request is one line in ~/.config/df-agent-harness/reload-request
holding the full reload command (argv, no shell). It is consumed
once (deleted on read) and ignored when stale (>30 min), so a
later crash recovery always falls back to the pinned save. The
requester writes it atomically (temp file + rename). Never kill
DF behind this wrapper to load another save: the wrapper
relaunches the pinned save and the daemon stops while it does
(observed 2026-11-28: both eval baselines failed that way).

The wrapper never guesses a pid: the DF it watches is identified by
(process name, cwd), the same identification kill_df uses.
"""

import datetime
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path


#: Repo root (this file is scripts/supervisor/run_df.py).
REPO_ROOT = Path(__file__).resolve().parent.parent.parent


# Requested reloads (see the module docstring). One line holding
# the full reload command (argv, no shell). Consumed once, ignored
# when stale, so crash recovery always falls back to the pinned save.
DEFAULT_REQUEST_FILE = (
    Path.home() / ".config" / "df-agent-harness" / "reload-request")
REQUEST_MAX_AGE_SECONDS = 1800
_REQUEST_FORBIDDEN = set(";&|$`><\n\r")


def read_reload_request(path: Path | str,
                        max_age_seconds: int = REQUEST_MAX_AGE_SECONDS
                        ) -> str | None:
    """Consume a pending requested-reload command, or None.

    One-shot: the file is deleted on read (valid or not), so a
    request can only ever fire once. Stale (> max_age) and
    malformed requests are dropped with a warning, never executed.
    A request is well-formed when it is one line, splits into at
    least two argv tokens starting with a python binary, and
    contains no shell metacharacters (it is run as an argv list,
    never through a shell).
    """
    p = Path(path)
    try:
        mtime = p.stat().st_mtime
    except FileNotFoundError:
        return None
    except OSError as exc:
        print(f"run_df: cannot stat request file {p}: {exc}",
              flush=True)
        return None
    if time.time() - mtime > max_age_seconds:
        print(f"run_df: ignoring stale reload request {p} "
              f"(older than {max_age_seconds}s)", flush=True)
        try:
            p.unlink()
        except OSError:
            pass
        return None
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"run_df: cannot read request file {p}: {exc}",
              flush=True)
        return None
    cmd = raw.strip()
    ok = bool(cmd) and "\n" not in cmd
    argv: list[str] = []
    if ok:
        try:
            argv = shlex.split(cmd)
        except ValueError:
            argv = []
        ok = (len(argv) >= 2
              and Path(argv[0]).name in ("python", "python3")
              and not any(c in cmd for c in _REQUEST_FORBIDDEN))
    try:
        p.unlink()
    except OSError as exc:
        print(f"run_df: cannot consume request file {p}: {exc}; "
              "ignoring the request", flush=True)
        return None
    if not ok:
        print(f"run_df: ignoring malformed reload request: {cmd!r}",
              flush=True)
        return None
    return cmd


def find_df_pid(df_dir: Path, proc_root: str = "/proc") -> int | None:
    """PID of the Dwarf_Fortress process whose cwd is df_dir.

    Scans proc_root for numeric dirs, matching /proc/<pid>/comm ==
    "Dwarf_Fortress" and readlink(/proc/<pid>/cwd) == df_dir. A pid
    whose cwd cannot be read is skipped, never assumed. Returns None
    when no such process exists.
    """
    target = df_dir.resolve()
    try:
        entries = os.listdir(proc_root)
    except OSError:
        return None
    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            comm = Path(proc_root, name, "comm").read_text(
                encoding="utf-8").strip()
            if comm != "Dwarf_Fortress":
                continue
            cwd = Path(os.readlink(Path(proc_root, name, "cwd"))).resolve()
        except (OSError, ValueError):
            continue
        if cwd == target:
            return pid
    return None


def _pid_dead(pid: int) -> bool:
    """True when the pid is gone, or a zombie (dead, awaiting reap)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            if fh.read().rsplit(b")", 1)[-1].split()[0] == b"Z":
                return True
    except OSError:
        return True
    return False


def _notify_ready() -> None:
    if "NOTIFY_SOCKET" not in os.environ:
        return
    try:
        subprocess.run(["systemd-notify", "--ready"], check=False,
                       timeout=10)
    except OSError as exc:
        print(f"run_df: systemd-notify failed: {exc}", flush=True)


#: Durable crash log (live-df-crash-cluster, 2026-12-06): one JSON
#: line per watched DF death, at <repo>/logs/df-crashes.jsonl
#: (gitignored like the other run logs). The coordinator missed 10
#: Dec 6 SIGABRTs because counting was manual — the next review
#: reads the count (and the stack hash, which groups identical
#: crashes) from this file instead of reconstructing it from
#: coredumpctl. Signal and stack come from
#: `coredumpctl info <pid>`; when coredumpctl is unavailable or
#: has no signal, signal/exit_class fall back to the log-tail
#: classification (classify_df_death), so the count never depends
#: on the coredump store and signal is not silently null. A clean
#: stop (SIGTERM/SIGINT) is not a death and is never logged.
CRASH_LOG_NAME = "df-crashes.jsonl"
COREDUMPCTL_TIMEOUT_S = 30
#: Frames of the crashing thread kept for the stack hash: the top
#: of the abort chain is what distinguishes one crash shape from
#: another; the tail (libc start, thread boilerplate) is identical
#: across crashes and adds nothing.
STACK_HASH_FRAMES = 12

_FRAME_RE = re.compile(r"#\d+\s+0x[0-9a-f]+\s+(.*?)\s*\(([^)]+)\)")


def parse_coredump_info(text: str) -> tuple[int | None, list[str]]:
    """(signal, frames) from `coredumpctl info` output.

    signal is the int after "Signal:", or None. frames are the
    crashing thread's symbols — the FIRST "Stack trace of thread"
    block — as "symbol [lib + offset]" strings; an unnamed ("n/a")
    frame is rendered by its library instead (its address is ASLR
    noise; the library + offset is the stable part). [] when no
    stack block is present. Never raises.
    """
    try:
        signal: int | None = None
        m = re.search(r"Signal:\s*(\d+)", text)
        if m:
            signal = int(m.group(1))
        # The split keeps the thread ids (capturing group), so the
        # layout is [preamble, tid, body, tid, body, ...] and
        # blocks[2] is the FIRST — crashing — thread's body. (Without
        # the group, blocks[2] would be the SECOND thread's body.)
        blocks = re.split(r"Stack trace of thread (\d+):", text)
        if len(blocks) < 3:
            return signal, []
        frames = []
        for fm in _FRAME_RE.finditer(blocks[2]):
            sym = fm.group(1).strip()
            lib = fm.group(2).strip()
            frames.append(f"{sym} [{lib}]" if sym != "n/a"
                          else f"n/a [{lib}]")
        return signal, frames
    except Exception:  # noqa: BLE001 - parse failure is not a crash
        return None, []


def _normalize_frame(frame: str) -> str:
    """One frame with any install-dir prefix stripped from the
    library path inside ``[...]``.

    The same crash in two checkouts (live
    ``third_party/df_47_05`` vs a scratch copy) has identical
    symbols and offsets but different absolute paths; the hash
    must not split them. Only the first token inside the
    brackets (the path) is basenamed; the offset and the symbol
    are untouched.
    """
    m = re.match(r"^(.*\[)(\S+)( .*)$", frame)
    if not m:
        return frame
    return f"{m.group(1)}{Path(m.group(2)).name}{m.group(3)}"


def crash_stack_hash(frames: list[str]) -> str:
    """Short stable hash of a crashing-thread frame list.

    "" when the list is empty. Two crashes with the same top
    frames hash the same — across install dirs, since frames
    are path-normalized first. The live Dec 6 cluster (20
    SIGABRTs) and the scratch reproduction collapse to one hash.
    """
    if not frames:
        return ""
    digest = hashlib.sha256(
        "\n".join(_normalize_frame(f)
                  for f in frames[:STACK_HASH_FRAMES]).encode("utf-8")
    ).hexdigest()
    return digest[:16]


#: Wrapper exit code for a clean DF exit (fort fell / DF quit).
#: Both DF units carry it in RestartPreventExitStatus so systemd
#: does NOT reload the fallen fort's save; fort_watch's guarded
#: resurrection path decides what happens next. 2 is the
#: missing-save refusal, 3 is reload_fort's GUARD 2 refusal.
EXIT_CLEAN_DF = 4

#: Shell signal notices as they land in logs/dfhack.log (the
#: dfhack script's inherited stderr) when DF is killed by a
#: signal: a line holding just the notice, optionally with
#: "(core dumped)". Line-anchored so fort text mentioning e.g.
#: "Killed" mid-line never classifies as a signal death.
_SIGNAL_NOTICES = (
    (re.compile(r"^Killed(\s|$)"), 9),
    (re.compile(r"^Aborted(\s|$)"), 6),
    (re.compile(r"^Segmentation fault(\s|$)"), 11),
    (re.compile(r"^Bus error(\s|$)"), 7),
)

#: How much log tail the classifier reads. stderr.log is truncated
#: per launch and its onMapUnload block sits in the last ~15 lines
#: of a clean exit; dfhack.log is append-mode across launches, so
#: the window must stay small (and callers pass byte offsets
#: snapshotted at watch start, so a previous launch's notice is
#: never in range at all).
LOG_TAIL_BYTES = 65536
#: stderr.log window: the onMapUnload block plus whatever RPC
#: handshake noise lands after it while DF exits.
LOG_TAIL_LINES = 60
#: dfhack.log window: append-mode across launches, and a shell
#: notice is the last line a dying launch writes — a short window
#: keeps a previous launch's notice out even without offsets
#: (the preserved 2026-12-12 dfhack.logs are 25-49 lines with
#: the stale Killed at line 8; a 60-line window misclassifies
#: them, and the watch-start offsets exclude it outright on
#: the live path).
DFHACK_TAIL_LINES = 12


def classify_df_death(stderr_tail, dfhack_tail) -> dict:
    """Classify a watched DF death from its log tails.

    Returns {"exit_class": ..., "signal": ..., "evidence": ...}:
    "signal" (shell notice in either tail; signal is its number),
    "clean_exit" (onMapUnload in the stderr tail and no signal
    notice; signal 0 — the fort fell or DF quit and unloaded the
    map orderly), or "unknown" (neither; signal None). A signal
    notice wins over onMapUnload: a crash during/after unload is
    still a crash. Malformed input (None, bytes, non-str) never
    raises — it classifies "unknown" unless the other tail
    proves a class.
    """
    tails = []
    for tail in (dfhack_tail, stderr_tail):
        if isinstance(tail, bytes):
            tail = tail.decode("utf-8", errors="replace")
        tails.append(tail if isinstance(tail, str) else "")
    dfhack_tail, stderr_tail = tails
    # dfhack.log first: its notice is the shell reporting the
    # process's own death, the authoritative source. Within a
    # tail the LAST notice wins (an earlier one can only be a
    # stale line the window still holds).
    for tail, source in ((dfhack_tail, "dfhack.log"),
                         (stderr_tail, "stderr.log")):
        found = None
        for line in tail.splitlines():
            stripped = line.strip()
            for pattern, sig in _SIGNAL_NOTICES:
                if pattern.match(stripped):
                    found = (sig, stripped)
        if found is not None:
            return {"exit_class": "signal", "signal": found[0],
                    "evidence": f"{source}: {found[1]!r}"}
    if "onMapUnload" in stderr_tail:
        return {"exit_class": "clean_exit", "signal": 0,
                "evidence": "stderr.log: onMapUnload, no signal "
                            "notice"}
    return {"exit_class": "unknown", "signal": None,
            "evidence": "no signal notice, no onMapUnload"}


def read_log_tail(path: Path | str, offset: int = 0,
                  max_lines: int = LOG_TAIL_LINES) -> str:
    """Last max_lines lines of a log at/after byte offset.

    "" when the file is missing/unreadable. A file that shrank
    below offset (truncated by a relaunch) is read from the
    start. Never raises; undecodable bytes are replaced.
    """
    try:
        size = os.path.getsize(path)
        start = offset if 0 <= offset <= size else 0
        start = max(start, size - LOG_TAIL_BYTES)
        with open(path, "rb") as fh:
            fh.seek(start)
            raw = fh.read()
    except (OSError, TypeError, ValueError):
        return ""
    lines = raw.decode("utf-8", errors="replace").splitlines()
    return "\n".join(lines[-max_lines:]) if max_lines > 0 else ""


def death_log_paths(repo_root: Path | str,
                    df_dir: Path | str) -> dict:
    """The two logs a death is classified from."""
    return {"stderr": Path(df_dir) / "stderr.log",
            "dfhack": Path(repo_root) / "logs" / "dfhack.log"}


def snapshot_log_offsets(repo_root: Path | str,
                         df_dir: Path | str) -> dict:
    """Byte sizes of the death logs, taken when watching starts.

    dfhack.log is append-mode across launches: without the
    offset, a previous launch's Killed notice inside the tail
    window would misclassify a clean exit as SIGKILL (the
    2026-12-12 preserved logs carry exactly that trap).
    """
    offsets = {}
    for key, path in death_log_paths(repo_root, df_dir).items():
        try:
            offsets[key] = os.path.getsize(path)
        except OSError:
            offsets[key] = 0
    return offsets


def classify_from_logs(repo_root: Path | str, df_dir: Path | str,
                       offsets: dict | None = None) -> dict:
    """classify_df_death over the on-disk log tails. Never raises."""
    offsets = offsets if isinstance(offsets, dict) else {}
    paths = death_log_paths(repo_root, df_dir)
    return classify_df_death(
        read_log_tail(paths["stderr"], offsets.get("stderr", 0)),
        read_log_tail(paths["dfhack"], offsets.get("dfhack", 0),
                      DFHACK_TAIL_LINES))


def death_exit_code(record: dict | None,
                    classification: dict) -> int:
    """Wrapper exit code for a watched death: EXIT_CLEAN_DF for a
    clean exit (systemd must not reload), 1 otherwise (systemd
    restarts). The record's final class wins when present — a
    coredump signal overrides a clean-looking log tail; when the
    record append failed, the log classification decides."""
    exit_class = (record or {}).get("exit_class") \
        or classification.get("exit_class")
    return EXIT_CLEAN_DF if exit_class == "clean_exit" else 1


def record_df_crash(repo_root: Path | str, *, name: str,
                    df_dir: Path | str, pid: int, reason: str,
                    runner=None, now: float | None = None,
                    classification: dict | None = None
                    ) -> dict | None:
    """Append one JSON line for a watched DF death. Never raises.

    repo_root: repo root (the log is <repo_root>/logs/df-crashes.jsonl).
    reason: "died" (pid gone) or "replaced" (another DF took the dir).
    runner: a subprocess.run-compatible callable (tests inject a
    fake); defaults to subprocess.run. now: epoch seconds (tests
    inject); defaults to time.time(). classification: a
    classify_df_death result the caller computed with watch-start
    log offsets; when omitted and reason is "died" it is computed
    here from the log tails. Returns the record dict, or None
    when even the append failed (the caller still exits — a
    logging failure must never block the recovery).

    Signal source: coredumpctl first; when it is missing or has
    no signal (coredumpctl is absent on the VM since the
    2026-12-12 replacement, and clean exits dump no core), the
    log-tail classification supplies signal/exit_class, so signal
    is never silently null when the logs prove the class. A
    coredump signal overrides the log class. "replaced" deaths
    get no log fallback: the logs already belong to the new DF.
    """
    ts = time.time() if now is None else now
    record: dict = {
        "ts": datetime.datetime.fromtimestamp(
            ts, datetime.timezone.utc).isoformat().replace("+00:00",
                                                          "Z"),
        "name": name,
        "df_dir": str(df_dir),
        "pid": pid,
        "reason": reason,
        "signal": None,
        "signal_source": None,
        "exit_class": "unknown",
        "evidence": None,
        "stack_hash": None,
        "stack_top": [],
    }
    run = runner or subprocess.run
    try:
        proc = run(["coredumpctl", "info", str(pid), "--no-pager"],
                   capture_output=True, text=True,
                   timeout=COREDUMPCTL_TIMEOUT_S)
        if proc.returncode == 0:
            signal, frames = parse_coredump_info(proc.stdout)
            record["signal"] = signal
            record["stack_top"] = frames[:STACK_HASH_FRAMES]
            record["stack_hash"] = crash_stack_hash(frames) or None
    except Exception as exc:  # noqa: BLE001 - count survives coredumpctl
        record["coredump_error"] = f"{type(exc).__name__}: {exc}"
    if record["signal"] is not None:
        record["signal_source"] = "coredump"
        record["exit_class"] = "signal" if record["signal"] else \
            "clean_exit"
    elif reason == "died":
        if not isinstance(classification, dict):
            classification = classify_from_logs(repo_root, df_dir)
        record["exit_class"] = classification.get(
            "exit_class", "unknown")
        record["evidence"] = classification.get("evidence")
        if classification.get("signal") is not None:
            record["signal"] = classification["signal"]
            record["signal_source"] = "log_tail"
    try:
        log_path = Path(repo_root) / "logs" / CRASH_LOG_NAME
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
    except Exception as exc:  # noqa: BLE001 - never block the restart
        print(f"run_df[{name}]: crash log append failed: {exc}",
              flush=True)
        return None
    print(f"run_df[{name}]: DF pid {pid} died ({reason}); death "
          f"recorded (exit_class={record['exit_class']}, "
          f"signal={record['signal']}, "
          f"stack_hash={record['stack_hash']})", flush=True)
    return record



def _load_save_pointer():
    """dfagent_harness.save_pointer, loaded by file path.

    Not a package import: dfagent_harness/__init__ pulls the
    whole harness (protobuf, server, ...), and the supervisor
    wrapper must resolve/refuse even if that chain is broken.
    save_pointer itself is stdlib-only."""
    # Cached in sys.modules: main()'s except clause and
    # resolve_pointer_reload must share ONE SavePointerError
    # class, or the refusal escapes as a traceback.
    if "urist_save_pointer" in sys.modules:
        return sys.modules["urist_save_pointer"]
    import importlib.util
    path = REPO_ROOT / "src" / "dfagent_harness" / "save_pointer.py"
    spec = importlib.util.spec_from_file_location(
        "urist_save_pointer", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["urist_save_pointer"] = module
    spec.loader.exec_module(module)
    return module


def resolve_pointer_reload(reload_cmd: str, *, pointer: str,
                           fallback_save: str | None = None,
                           save_dir: str,
                           journal_db: str | None = None,
                           dead_saves: str | None = None
                           ) -> str:
    """Reload command with ``{save}`` resolved via the
    live-save pointer. Raises save_pointer.SavePointerError
    on refusal (caller exits 2). Persists an advance /
    first resolution back to the pointer so the next restart
    is deterministic; a respected manual pointer is left
    untouched. Imported lazily: this wrapper stays
    stdlib-only at import time for the pid-discovery tests.
    """
    sp = _load_save_pointer()
    if "{save}" not in reload_cmd:
        raise sp.SavePointerError(
            "--save-pointer given but --reload-cmd has no "
            "{save} placeholder; refusing to run a command "
            "that cannot follow the pointer")
    before = sp.read_pointer(pointer)
    save, log = sp.resolve_live_save(
        save_dir, pointer, fallback_save, journal_db,
        dead_saves)
    for line in log:
        print(f"run_df: {line}", flush=True)
    if before is None or before["save"] != save:
        try:
            sp.write_pointer(pointer, save,
                             source="supervisor-resolve")
            print(f"run_df: save pointer updated to {save}",
                  flush=True)
        except OSError as exc:
            print(f"run_df: WARNING could not persist save "
                  f"pointer {pointer}: {exc}", flush=True)
    return reload_cmd.replace("{save}", save)


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--df-dir", required=True,
                    help="DF install dir (DF cwd), absolute")
    ap.add_argument("--display", required=True,
                    help="X display, e.g. :99")
    ap.add_argument("--reload-cmd", required=True,
                    help="reload command, e.g. '.venv/bin/python "
                         "scripts/reload_fort.py region2-00125-04-12 "
                         "--exact'")
    ap.add_argument("--name", required=True,
                    help="instance name for logs, e.g. main")
    ap.add_argument("--request-file", default=None,
                    help="requested-reload file (default: "
                         "~/.config/df-agent-harness/reload-request)")
    ap.add_argument("--save-pointer", default=None,
                    help="live-save pointer file "
                         "(<state-dir>/live-save.json); the "
                         "reload command must carry {save}")
    ap.add_argument("--fallback-save", default=None,
                    help="explicit bootstrap anchor when no "
                         "pointer exists yet (default: derive "
                         "the lineage from the pointer; units "
                         "must not hardcode a fort here)")
    ap.add_argument("--save-dir", default=None,
                    help="DF data/save dir for pointer checks")
    ap.add_argument("--journal-db", default=None,
                    help="journal.db for the offline date check")
    ap.add_argument("--dead-saves", default=None,
                    help="dead-saves.txt denylist (H5)")
    args = ap.parse_args(argv)
    df_dir = Path(args.df_dir)
    os.environ["DISPLAY"] = args.display
    print(f"run_df[{args.name}]: df_dir={df_dir} display={args.display}",
          flush=True)

    # Import here: reload_fort pulls in the harness package, which the
    # offline pid-discovery test must not need.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import reload_fort as rf

    # 2. Reload command. A requested reload (eval suite)
    # overrides everything for this restart only and never
    # moves the live-save pointer. Otherwise, with
    # --save-pointer, resolve {save} from the pointer BEFORE
    # killing anything: a refusal (exit 2) must leave a
    # running fort alone, not kill it and then fail to load.
    request_file = (Path(args.request_file) if args.request_file
                    else DEFAULT_REQUEST_FILE)
    requested = read_reload_request(request_file)
    if requested is not None:
        print(f"run_df[{args.name}]: using requested reload: "
              f"{requested}", flush=True)
        reload_cmd = requested
    elif args.save_pointer:
        if not args.save_dir:
            print(f"run_df[{args.name}]: --save-pointer needs "
                  "--save-dir; refusing", flush=True)
            return 2
        sp = _load_save_pointer()
        try:
            reload_cmd = resolve_pointer_reload(
                args.reload_cmd, pointer=args.save_pointer,
                fallback_save=args.fallback_save,
                save_dir=args.save_dir,
                journal_db=args.journal_db,
                dead_saves=args.dead_saves)
        except sp.SavePointerError as exc:
            print(f"run_df[{args.name}]: REFUSING reload: "
                  f"{exc}", flush=True)
            return 2
    else:
        reload_cmd = args.reload_cmd

    # 1. Stale DF in this dir only (PID + cwd; other instances left
    # alone). reload_fort does this too, but the scratch reload does
    # not — do it here so both paths are safe.
    killed = rf.kill_df(df_dir)
    if killed:
        print(f"run_df[{args.name}]: killed stale DF pids {killed}",
              flush=True)
    cmd = shlex.split(reload_cmd)
    print(f"run_df[{args.name}]: running: {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd)
    if proc.returncode != 0:
        print(f"run_df[{args.name}]: reload failed "
              f"(exit {proc.returncode}); exiting for restart",
              flush=True)
        # Propagate the reload's own exit code — do not collapse it
        # to 1. systemd's RestartPreventExitStatus=2 on the DF units
        # relies on the missing-save exit 2 reaching it, so a
        # missing save fails the unit at once instead of burning
        # the restart burst (H3, 2026-11-30). A reload killed by a
        # signal has a negative returncode; that is not a reload
        # exit code, so it still exits 1.
        return proc.returncode if proc.returncode > 0 else 1

    # 3. Find the DF this reload launched, then report ready.
    pid = None
    deadline = time.time() + 30
    while time.time() < deadline:
        pid = find_df_pid(df_dir)
        if pid is not None:
            break
        time.sleep(1)
    if pid is None:
        print(f"run_df[{args.name}]: reload ok but no DF found in "
              f"{df_dir}; exiting for restart", flush=True)
        return 1
    print(f"run_df[{args.name}]: DF pid {pid} up; fort loaded",
          flush=True)
    _notify_ready()

    # 4. Watch the pid. SIGTERM/SIGINT means stop: kill DF (it
    # ignores SIGTERM) and exit 0. DF dying on its own is
    # classified from the log tails: signal/unknown exits 1 so
    # systemd restarts the whole reload sequence; a clean exit
    # (fort fell / DF quit) exits EXIT_CLEAN_DF, which the units'
    # RestartPreventExitStatus keeps from reloading the fallen
    # fort — fort_watch owns resurrection. Log offsets are
    # snapshotted now so a previous launch's lines in the
    # append-mode dfhack.log never classify this death.
    log_offsets = snapshot_log_offsets(REPO_ROOT, df_dir)
    stop = {"flag": False}

    def _handle(signum, frame):
        stop["flag"] = True

    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)
    while True:
        if stop["flag"]:
            # Re-verify the pid is still the DF in this dir before
            # killing: between polls the pid could have been
            # recycled after a DF death.
            if find_df_pid(df_dir) == pid:
                print(f"run_df[{args.name}]: stopping; killing DF "
                      f"{pid}", flush=True)
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                print(f"run_df[{args.name}]: stopping; DF {pid} "
                      f"already gone", flush=True)
            return 0
        if _pid_dead(pid):
            # Let the dfhack script's shell notice (Killed/Aborted)
            # land in dfhack.log before classifying: it is written
            # just after the DF process dies.
            time.sleep(1)
            classification = classify_from_logs(
                REPO_ROOT, df_dir, log_offsets)
            record = record_df_crash(
                REPO_ROOT, name=args.name, df_dir=df_dir, pid=pid,
                reason="died", classification=classification)
            code = death_exit_code(record, classification)
            print(f"run_df[{args.name}]: DF pid {pid} died "
                  f"({classification['exit_class']}: "
                  f"{classification['evidence']}); exiting {code}"
                  + (" (clean exit — no systemd restart; "
                     "fort_watch owns resurrection)"
                     if code == EXIT_CLEAN_DF else " for restart"),
                  flush=True)
            return code
        if find_df_pid(df_dir) != pid:
            # The pid was recycled, or another DF took over the dir.
            print(f"run_df[{args.name}]: DF pid {pid} no longer the "
                  f"DF in {df_dir}; exiting for restart", flush=True)
            record_df_crash(REPO_ROOT, name=args.name, df_dir=df_dir,
                            pid=pid, reason="replaced")
            return 1
        time.sleep(2)


if __name__ == "__main__":
    raise SystemExit(main())
