#!/usr/bin/env python3
"""Reload a fort save from disk.

Kills DF (SIGTERM is ignored, so pkill -9), relaunches ./dfhack,
skips the intro movie, runs DFHack `load-save <region>` via RPC, and
verifies the fort loaded (dwarfmode/Default, paused, citizens, drink).

Load method (reliable, per the coordinator log): DFHack `load-save`
via RPC dismisses the gui/load-screen wrapper and selects by folder
name. The manual 3-step UI load is flaky (the wrapper has its own
selection, so setting sel_idx on the native loadgamest does not take
effect — it loaded region1/Athelunol twice).

Save resolution (2026-11-26 fix): a bare region name (e.g. region2)
resolves to the NEWEST dated backup (region2-00125-07-01 beats
region2-00125-04-01) by the in-game date in the folder suffix, NOT
by filesystem mtime — mtime is unreliable after a copy (copying an
old backup into the base folder makes the base folder's world.sav
mtime newest while its content is the older state; that is how the
fort silently landed on 125-04-01 / 7 citizens instead of 125-07-01
/ 10 citizens on 2026-11-26). Use --exact to load the named folder
as-is (e.g. deliberately loading an older backup for drink headroom).
Use --list to see all candidates before choosing.

Usage:
    .venv/bin/python scripts/reload_fort.py [region] [--exact] [--list]
    .venv/bin/python scripts/reload_fort.py region2
    .venv/bin/python scripts/reload_fort.py region2-00125-04-01 --exact
    # Scratch stack (its DF copy's remote-server.json must already
    # carry the same port; defaults are the live install / :99 / 5000):
    .venv/bin/python scripts/reload_fort.py region2-00125-04-01 --exact \
        --df-dir scratch/<track>/df --display :125 --df-port 5024
"""
import argparse
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HARNESS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HARNESS / "src"))

from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.read_safety import paused_read  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402
from dfhack_rpc.proto import RemoteFortressReader_pb2 as rfr  # noqa: E402
from dfhack_rpc.proto import CoreProtocol_pb2 as core  # noqa: E402

DF_DIR = HARNESS / "third_party" / "df_47_05"
SAVE_DIR = DF_DIR / "data" / "save"

#: Live-stack defaults. A scratch reload overrides all three
#: (--df-dir / --display / --df-port): pointing only the RPC port
#: at a scratch stack while still killing/launching DF_DIR on
#: :99 would reload the LIVE install and then wait on a port it
#: never opens (the scratch trap, audit #11 finding 2).
DEFAULT_DF_PORT = 5000
DEFAULT_DISPLAY = ":99"

# H3: exit code for a missing save. Reserved — no other reload path
# uses 2 (GUARD 2 is 3, GUARD 1 is 4) — so systemd's
# RestartPreventExitStatus=2 on the DF units means exactly this.
EXIT_MISSING_SAVE = 2

#: Exit code when the DF dir has no ./dfhack to launch. Checked
#: before killing anything, like the missing-save pre-flight:
#: killing the running fort and only then discovering there is
#: nothing to relaunch is the failure this prevents. Distinct
#: from 2 so systemd's RestartPreventExitStatus=2 keeps meaning
#: exactly "missing save".
EXIT_MISSING_DF = 5

# Deblibs: the SDL/GTK/GL .debs extracted under scratch/deblibs
# (apt is locked by the system replay; see scripts/recover.sh).
# DF dies on missing libSDL without them. The package list and the
# path assembly live in src/dfagent_harness/deblibs.py — the single
# source of truth (a hand-listed path once omitted libglu1-mesa and
# broke a relaunch, and a second hand-written ldpath file went stale
# the same way, 2026-12-04). This module re-exports both names so
# existing callers and tests keep working unchanged.
from dfagent_harness import deblibs as _deblibs  # noqa: E402

_DEBLIB_PKGS = _deblibs.DEBLIB_PACKAGES


def deblibs_ld_library_path() -> str | None:
    """LD_LIBRARY_PATH for the extracted deblibs, or None when they
    are absent (then the system libs are used as-is). Only dirs that
    exist are included, so a partial extraction never breaks the
    launch with a dangling path entry."""
    return _deblibs.deblibs_ld_library_path(HARNESS)


def launch_env(display: str = DEFAULT_DISPLAY) -> dict:
    """Environment for the relaunched DF: display, terminal, and the
    deblibs LD_LIBRARY_PATH when the extracted libs are present."""
    env = dict(os.environ)
    env["DISPLAY"] = display
    env["TERM"] = "xterm"
    # Wayland (2026-12-06): DF runs on sdl12-compat (SDL 1.2 over
    # SDL2), and SDL2 picks the Wayland video driver whenever
    # WAYLAND_DISPLAY is set, ignoring DISPLAY. The systemd user
    # units inherit the KDE Plasma desktop session, so a supervised
    # DF gets WAYLAND_DISPLAY=wayland-1 and never creates a mapped
    # X window — only the 10x10 unmapped bootstrap appears, so
    # df_window_id() returns None and every X-keystroke ui action
    # (appoint_noble included) fails 36/36 on live. Verified on
    # scratch: WAYLAND_DISPLAY alone reproduces the collapse on an
    # otherwise manual launch, and SDL_VIDEODRIVER=x11 overrides it
    # (mapped 640x600 window with key masks). Same pattern as
    # generate_scenario.py (2026-11-28). setdefault, not a forced
    # set: an explicitly chosen driver is respected.
    env.setdefault("SDL_VIDEODRIVER", "x11")
    ld = deblibs_ld_library_path()
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    return env


def _df_pids() -> list[int]:
    """PIDs of running Dwarf_Fortress processes (by exact name)."""
    out = subprocess.run(["pgrep", "-x", "Dwarf_Fortress"],
                         capture_output=True, text=True)
    if out.returncode != 0:
        return []
    pids = []
    for line in out.stdout.splitlines():
        line = line.strip()
        if line.isdigit():
            pids.append(int(line))
    return pids


def _pid_cwd(pid: int) -> Path | None:
    """The working directory of a process, or None if it cannot be
    read (the process exited between the pgrep and the read)."""
    try:
        return Path(os.readlink(f"/proc/{pid}/cwd")).resolve()
    except OSError:
        return None


def kill_df(df_dir: Path, timeout: float = 10.0) -> list[int]:
    """SIGKILL only the DF processes whose cwd is df_dir.

    DF ignores SIGTERM, so SIGKILL is the only stop. NEVER kill by
    bare process name: ``pkill -x Dwarf_Fortress`` matches every DF
    on the machine, and the scratch DF (embark work) runs beside the
    main one — a bare pkill killed the main fort while targeting the
    scratch DF on 2026-11-27. A pid whose cwd cannot be read is left
    alone: an unknown process is never killed on a guess.

    Returns the killed PIDs; other DF instances are named in the
    output and left running.
    """
    target = df_dir.resolve()
    killed: list[int] = []
    skipped: list[int] = []
    for pid in _df_pids():
        if _pid_cwd(pid) == target:
            os.kill(pid, signal.SIGKILL)
            killed.append(pid)
        else:
            skipped.append(pid)
    if skipped:
        print(f"reload: leaving other DF processes alone: {skipped}",
              flush=True)
    deadline = time.time() + timeout
    for pid in list(killed):
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            except PermissionError:
                break
            # A zombie (reaped by init only when its parent waits)
            # is dead for our purposes even though the pid lingers.
            try:
                with open(f"/proc/{pid}/stat", "rb") as fh:
                    if fh.read().rsplit(b")", 1)[-1].split()[0] == b"Z":
                        break
            except OSError:
                break
            time.sleep(0.2)
        else:
            print(f"reload: WARNING — pid {pid} still alive after "
                  f"{timeout}s", flush=True)
    return killed

# Dated AUTOBACKUP folders: <base>-YYYYY-MM-DD, e.g.
# region2-00125-07-01 (in-game year 125, month 07, day 01).
_DATE_RE = re.compile(r"^(.+)-(\d{5})-(\d{2})-(\d{2})$")

#: DF truncates the autobackup stem to this many characters: a
#: save folder longer than this backs up under its first 20
#: chars, not its full name. Live evidence (2026-12-03): S2's
#: folder gen2-region7-00332-01-15 (24 chars) backs up as
#: gen2-region7-00332-0-YYYYY-MM-DD — the first 20 chars, cut
#: mid-token ("01" -> "0"). Shorter folders back up under
#: their full name (region2-00125-04-12, region2, region1).
#: The same constant lives in fort_watch.py; keep the two in
#: sync (the watcher is import-independent of this file).
BACKUP_STEM_MAX_LEN = 20


def _backup_stems(save: str) -> tuple[str, ...]:
    """Stems DF may use for ``save``'s autobackups: the full
    folder name, plus its first ``BACKUP_STEM_MAX_LEN`` chars
    when it is longer (DF truncates the stem — see the
    constant). A short name has exactly one stem."""
    if len(save) > BACKUP_STEM_MAX_LEN:
        return (save, save[:BACKUP_STEM_MAX_LEN])
    return (save,)


def _usable_backup_stems(save: str, folders: list[str]
                         ) -> frozenset[str]:
    """Candidate stems for ``save`` that no other save in the
    dir claims. A stem is contested when another save claims it
    (named it, or a longer folder truncating to it) — two saves
    sharing a truncated stem would write indistinguishable
    backups, so the contested stem is dropped and the caller
    falls back (no match -> refuse loudly, never a wrong
    restore). When ``save`` names a folder in the dir, that
    folder is the owner and ANY other claimant contests; when
    it does not (a bare stem argument), one claimant is the
    owner and two contest. Claimants that are part of this
    save's own lineage do not count: its dated backups (same
    stem, later date) and folders derived from the save or
    from a claimant — ``<save>-dead-...`` asides from a
    restore, ``<save>-<date>`` full-stem backups, crash
    copies. (A restore's aside folder truncates to the same
    20 chars, so without this the first restore would break
    the next one.) A renamed copy of the save (``<save>-fix``)
    shares the lineage by name, so its backups are
    indistinguishable from this save's — do not play one in
    the same dir. All directories count as potential
    competitors, world.sav or not: a save whose world.sav DF
    destroyed still owns its backups. Residual limit: if a
    same-stem sibling's base folder is gone, only its backups
    remain under the shared stem and names alone cannot
    separate them — do not delete a long-named save's base
    while a same-stem sibling lives in the dir."""
    stems = _backup_stems(save)
    is_folder = save in folders
    usable = set()
    for stem in stems:
        raw = []
        for folder in folders:
            if folder == save:
                continue
            m = _DATE_RE.match(folder)
            if m and m.group(1) in stems:
                continue  # own dated backup, not a competing save
            if folder == stem or (
                    len(folder) > BACKUP_STEM_MAX_LEN
                    and folder[:BACKUP_STEM_MAX_LEN] == stem):
                raw.append(folder)
        owners = [
            folder for folder in raw
            if not folder.startswith(save + "-")
            and not any(other != folder
                        and folder.startswith(other + "-")
                        for other in raw)]
        if not owners or (not is_folder and len(owners) == 1):
            usable.add(stem)
    return frozenset(usable)


def list_saves(save_dir: Path | None = None) -> list[dict]:
    """All save folders with their in-game date (from the suffix, if
    any) and world.sav mtime/size. Sorted newest-first by in-game
    date, then mtime."""
    save_dir = SAVE_DIR if save_dir is None else save_dir
    out = []
    if not save_dir.is_dir():
        return out
    for d in sorted(save_dir.iterdir()):
        if not d.is_dir():
            continue
        ws = d / "world.sav"
        if not ws.is_file():
            continue
        m = _DATE_RE.match(d.name)
        date = None
        base = d.name
        if m:
            base = m.group(1)
            date = (int(m.group(2)), int(m.group(3)), int(m.group(4)))
        st = ws.stat()
        out.append({"folder": d.name, "base": base, "date": date,
                    "mtime": st.st_mtime, "size": st.st_size})
    # Dated backups sort by in-game date; the undated base folder
    # sorts by mtime only (its content date is unknown without
    # reading the save).
    out.sort(key=lambda r: (r["date"] or (0, 0, 0), r["mtime"]),
             reverse=True)
    return out


def exact_save_ok(region: str,
                  save_dir: Path | None = None) -> bool:
    """True when the named save folder has a non-empty world.sav.

    The H3 pre-flight check for --exact loads. Reuses list_saves()'s
    existence test — a folder only appears there when world.sav is
    a file — and adds the non-zero size test on top, because
    list_saves() records size but does not filter on it. A zero-byte
    world.sav is a destroyed save (2026-11-30: DF died twice and
    destroyed world.sav both times), not a loadable one.
    """
    for s in list_saves(save_dir):
        if s["folder"] == region:
            return s["size"] > 0
    return False


def resolve_save(region: str, exact: bool = False,
                 save_dir: Path | None = None) -> str:
    """Resolve a region argument to the save folder to load.

    Exact mode (--exact) or an exact dated folder name: use it as-is.
    Otherwise, if dated backups exist for the base, return the newest
    by in-game date suffix. A dated backup's stem is the base's full
    name, or its first 20 chars when the base is longer (DF truncates
    the stem — see BACKUP_STEM_MAX_LEN); a stem another save claims
    is ignored, never guessed. If none exist, return the base folder.
    Prints the resolution so the operator always sees what loaded.
    """
    save_dir = SAVE_DIR if save_dir is None else save_dir
    saves = list_saves(save_dir)
    if exact:
        print(f"reload: --exact, loading {region} as given", flush=True)
        return region
    m = _DATE_RE.match(region)
    if m:
        # An exact dated folder was named; use it as-is.
        print(f"reload: loading dated backup {region} as given",
              flush=True)
        return region
    try:
        folders = [d.name for d in save_dir.iterdir() if d.is_dir()]
    except OSError:
        folders = []
    stems = _usable_backup_stems(region, folders)
    dated = [s for s in saves if s["base"] in stems and s["date"]]
    if dated:
        newest = dated[0]
        base_row = next((s for s in saves if s["folder"] == region),
                        None)
        print(f"reload: {region} resolves to newest backup "
              f"{newest['folder']} (in-game "
              f"{newest['date'][0]:05d}-{newest['date'][1]:02d}-"
              f"{newest['date'][2]:02d})", flush=True)
        if base_row is not None:
            print(f"reload: note: base folder {region}/world.sav "
                  f"mtime is {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(base_row['mtime']))} "
                  f"— mtime is NOT used (unreliable after a copy); "
                  f"the dated backup is the newest game state",
                  flush=True)
        return newest["folder"]
    print(f"reload: no dated backups for {region}; loading base folder",
          flush=True)
    return region


def preserve_crash_evidence(df_dir: Path | None = None) -> None:
    """Copy DF's log streams aside BEFORE killing/relaunching DF.

    The DF-dir stderr.log is DFHack's console stream (it carries a
    glibc abort message such as the double free) and is TRUNCATED
    on every launch; logs/dfhack.log is the process's inherited
    stderr (DF's own output + the shell's Killed/Aborted notice)
    and is append-mode. A relaunch destroys the first and buries
    the second — runs #12 attempts 4/5 lost their crash evidence
    exactly this way. Copy both (when non-empty) into
    logs/df-crashes/ with a UTC timestamp so the next crash can be
    diagnosed after the fact. Never fatal to the reload.
    """
    df_dir = DF_DIR if df_dir is None else df_dir
    try:
        crash_dir = HARNESS / "logs" / "df-crashes"
        crash_dir.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        for name in ("stderr.log", "stdout.log"):
            src = df_dir / name
            if src.is_file() and src.stat().st_size > 0:
                shutil.copy2(src, crash_dir / f"{name[:-4]}-{ts}.log")
        dfhack_log = HARNESS / "logs" / "dfhack.log"
        if dfhack_log.is_file() and dfhack_log.stat().st_size > 0:
            shutil.copy2(dfhack_log,
                         crash_dir / f"dfhack-{ts}.log")
        print(f"reload: crash evidence preserved to "
              f"logs/df-crashes/ (*-{ts}.log)", flush=True)
    except Exception as exc:  # noqa: BLE001 - never block a reload
        print(f"reload: evidence preservation failed (continuing): "
              f"{exc}", flush=True)


def wait_title(client: DFHackClient, timeout: float = 120.0,
               interval: float = 2.0) -> bool:
    """Wait until the game shows the title screen, or False on timeout.

    The intro movie reports focus ``"movieplayer"`` and the title
    screen reports ``"title"``. Waiting for the title before
    skipping is sequencing hygiene only — it is NOT the window
    fix. The 2026-12-02 theory (skipping during the movie
    collapses the SDL window to 10x10 unmapped) is disproven:
    supervised reloads that wait for the title still collapse,
    and manual launches with WAYLAND_DISPLAY set collapse with an
    identical focus timeline (movie -> title -> loadgame), while
    manual launches without it map (verified live on scratch
    2026-12-06). The real cause is SDL2 picking the Wayland video
    driver when WAYLAND_DISPLAY is set — see :func:`launch_env`,
    which pins SDL_VIDEODRIVER=x11. DF runs on sdl12-compat here,
    not real SDL 1.2.

    Any probe failure (RPC hiccup, ``ok`` False) is treated as "not
    yet" and retried — a transient probe error must not fail a
    reload. On timeout returns False and the caller proceeds with
    the old behaviour (skip / load anyway): a slow movie must not
    wedge a reload, and the supervisor's start timeout still
    bounds the whole sequence.
    """
    from dfagent_harness.ui import get_focus
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            probe = get_focus(client, timeout=10.0)
            if probe.get("ok") and probe.get("focus") == "title":
                return True
        except Exception:  # noqa: BLE001 - probe hiccup, keep waiting
            pass
        time.sleep(interval)
    print(f"reload: title screen did not appear within {timeout}s; "
          f"proceeding anyway", flush=True)
    return False


def send_space(client: DFHackClient) -> None:
    """Skip the intro movie — but only once the title screen is up.

    Waits for the title screen first (see wait_title): skipping
    or loading before the title is up races the load screen. The
    window collapse is not caused here — see wait_title / launch_env.
    """
    wait_title(client)
    for ev_type, state in ((2, 1), (3, 0)):
        client.call("PassKeyboardEvent",
                    rfr.KeyboardEvent(type=ev_type, sym=32, state=state,
                                      unicode=32, scancode=0, mod=0),
                    core.EmptyMessage)
        time.sleep(0.05)


def wait_rpc(timeout: int = 120,
             df_port: int = DEFAULT_DF_PORT) -> DFHackClient:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            c = DFHackClient("127.0.0.1", df_port, timeout=10.0)
            c.connect()
            return c
        except Exception:
            time.sleep(2)
    raise RuntimeError(f"RPC {df_port} did not come up")


def wait_fort(client: DFHackClient, timeout: int = 300) -> dict:
    """Poll until the focus is dwarfmode/Default and a full collect
    works; returns the collected state."""
    from dfagent_harness.ui import get_focus
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        try:
            probe = get_focus(client, timeout=10.0)
            focus = probe.get("focus") if probe.get("ok") else None
            if focus == "dwarfmode/Default":
                return paused_read(client, lambda: collect(client))
        except Exception as exc:  # still loading
            last_err = exc
        time.sleep(10)
    raise RuntimeError(f"fort did not load in {timeout}s: {last_err}")


def _port_type(value: str) -> int:
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"port must be an integer, got {value!r}") from None
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(
            f"port must be 1-65535, got {port}")
    return port


def _display_type(value: str) -> str:
    if not re.fullmatch(r":\d+(\.\d+)?", value):
        raise argparse.ArgumentTypeError(
            f"display must look like :125, got {value!r}")
    return value


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("region", nargs="?", default="region2")
    ap.add_argument("--exact", action="store_true",
                    help="load the named folder as-is, no newest-"
                         "backup resolution")
    ap.add_argument("--list", action="store_true",
                    help="list save folders (in-game date, world.sav "
                         "mtime/size) and exit")
    ap.add_argument("--force", action="store_true",
                    help="load even if the save is below the drink "
                         "floor (drink < 10); otherwise a low-drink "
                         "save is refused")
    ap.add_argument("--df-port", type=_port_type,
                    default=DEFAULT_DF_PORT,
                    help="DFHack RPC port to wait on (default "
                         f"{DEFAULT_DF_PORT}, the live stack; a "
                         "scratch DF copy's remote-server.json "
                         "must carry the same port)")
    ap.add_argument("--df-dir", type=Path, default=None,
                    help="DF install dir to kill/relaunch and "
                         "read saves from (default: "
                         "third_party/df_47_05, the live install)")
    ap.add_argument("--display", type=_display_type,
                    default=DEFAULT_DISPLAY,
                    help="X display for the relaunched DF "
                         f"(default {DEFAULT_DISPLAY})")
    args = ap.parse_args()

    # One stack, named once: every step below (save resolution,
    # pre-flight, kill, launch, RPC wait) targets the same DF.
    # With no overrides these are exactly the live defaults.
    df_dir = (args.df_dir.expanduser().resolve()
              if args.df_dir is not None else DF_DIR)
    save_dir = (df_dir / "data" / "save"
                if args.df_dir is not None else SAVE_DIR)

    if args.list:
        for s in list_saves(save_dir):
            date = (f"{s['date'][0]:05d}-{s['date'][1]:02d}-"
                    f"{s['date'][2]:02d}" if s["date"] else "  (base)")
            print(f"{s['folder']:28s} {date}  "
                  f"mtime {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(s['mtime']))}  "
                  f"{s['size']:,} bytes")
        return 0

    region = resolve_save(args.region, exact=args.exact,
                          save_dir=save_dir)

    # H3 pre-flight (--exact only): refuse to launch DF against a
    # save folder with no usable world.sav. This runs BEFORE killing
    # DF or launching anything — a missing save must fail at once,
    # not after the running fort has been killed. On 2026-11-30 the
    # reload churned 22 times in 10 minutes against a save that did
    # not exist, until the unit hit start-limit-hit; exit 2 plus
    # RestartPreventExitStatus=2 on the DF units makes the unit fail
    # fast instead.
    if args.exact and not exact_save_ok(region, save_dir):
        print(f"reload: PRE-FLIGHT FAILED — save {region} has no "
              f"world.sav: {save_dir / region / 'world.sav'} is "
              f"missing or empty. Refusing to launch DF; the save "
              f"does not exist. Check the save dir, do not restart "
              f"blindly.", flush=True)
        return EXIT_MISSING_SAVE

    # Same pre-flight shape for the install itself: refuse before
    # killing anything when there is no ./dfhack to relaunch
    # (e.g. --df-dir pointed at a worktree with no DF copy).
    if not (df_dir / "dfhack").is_file():
        print(f"reload: PRE-FLIGHT FAILED — no ./dfhack in "
              f"{df_dir}; refusing to kill the running DF with "
              f"nothing to relaunch. Check --df-dir.",
              flush=True)
        return EXIT_MISSING_DF

    # Preserve the current launch's crash evidence BEFORE the
    # pkill — the DF-dir stderr.log is truncated on relaunch.
    preserve_crash_evidence(df_dir)

    print("killing DF ...", flush=True)
    # PID-based kill only (kill_df): a bare `pkill -x Dwarf_Fortress`
    # matches every DF on the machine and killed the main fort while
    # targeting the scratch DF on 2026-11-27.
    killed = kill_df(df_dir)
    print(f"reload: killed DF pids {killed} in {df_dir}", flush=True)
    time.sleep(2)

    print("launching ./dfhack ...", flush=True)
    # launch_env sets the deblibs LD_LIBRARY_PATH itself (apt is
    # locked; without it DF dies on missing libSDL).
    env = launch_env(args.display)
    # A worktree checkout has no logs/ yet (gitignored); opening
    # the log must not be the thing that fails a scratch reload.
    (HARNESS / "logs").mkdir(parents=True, exist_ok=True)
    log = open(HARNESS / "logs" / "dfhack.log", "ab")
    # Detach fully: new session (setsid) + stdin from /dev/null +
    # SIGHUP ignored. Without this DF dies ~20 s after this script
    # exits (observed 2026-11-26 x3); a manual `setsid nohup`
    # launch survives. The Popen object is intentionally not kept.
    def _detach() -> None:
        import signal
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    subprocess.Popen(["./dfhack"], cwd=df_dir, env=env,
                     stdin=subprocess.DEVNULL,
                     stdout=log, stderr=subprocess.STDOUT,
                     start_new_session=True, preexec_fn=_detach)
    client = wait_rpc(df_port=args.df_port)
    print("RPC up; waiting for the title screen before skipping "
          "the intro ...", flush=True)
    time.sleep(5)
    send_space(client)
    time.sleep(2)
    print(f"loading save {region} ...", flush=True)
    client.run_command("load-save", region)
    state = wait_fort(client)
    st = state.get("status") or {}
    pop = st.get("population") or {}
    sk = state.get("stocks") or {}
    # GUARD 1 — pause verification after every load. A reload must
    # never leave the game running, even for a moment (2026-11-26:
    # a reload left the game unpaused and it ran free on drink 0).
    # set_paused verifies by re-reading and falls back to a Space
    # keypress if the flag does not stick; re-verify here and fail
    # loudly if it still does not stick.
    from dfagent_harness.actions import set_paused
    paused = st.get("paused")
    if not paused:
        print("reload: GUARD 1 — game came up UNPAUSED; pausing at "
              "once", flush=True)
        try:
            paused = set_paused(client, True)
        except Exception as exc:
            print(f"reload: GUARD 1 FAILED — could not pause: {exc}",
                  flush=True)
            return 4
    # Re-read the flag to verify the pause stuck (set_paused already
    # verifies, but the flag is re-checked here as the load's final
    # word, independent of the setter's return).
    from dfagent_harness.actions import get_paused
    try:
        paused_now = get_paused(client)
    except Exception as exc:
        print(f"reload: GUARD 1 FAILED — could not read pause flag: "
              f"{exc}", flush=True)
        return 4
    if not paused_now:
        print("reload: GUARD 1 FAILED — pause flag did not stick "
              "after load; leaving DF paused is not verified",
              flush=True)
        return 4
    print(f"loaded: focus={st.get('focus')} date={st.get('date')} "
          f"paused={paused_now} citizens={pop.get('citizens')} "
          f"drink={sk.get('drink_units')} food={sk.get('food_units')} "
          f"wood={sk.get('wood_units')}", flush=True)
    print(f"reload: GUARD 1 OK — post-load pause state verified: "
          f"paused={paused_now}", flush=True)
    # GUARD 2 — refuse bad saves. A save below the drink floor must
    # never be silently landed on (2026-11-26: the newest backup was
    # a drink-0 state and a bare-region reload landed the fort on it).
    # Floor is drink < 10 (~2 days at the measured M1 burn of
    # ~5/day). Refusal exits non-zero with the game left PAUSED
    # (safe); --force overrides for a deliberate low-drink load.
    drink = sk.get("drink_units")
    citizens = pop.get("citizens")
    if drink is not None and drink < 10 and not args.force:
        print(f"reload: GUARD 2 REFUSAL — {region} has drink "
              f"{drink} (< 10 floor), date {st.get('date')}, "
              f"{citizens} citizens. Refusing to hand this save to "
              f"a run; re-run with --force to override. Game left "
              f"PAUSED.", flush=True)
        return 3
    print(f"reload: GUARD 2 OK — drink {drink} >= 10 floor "
          f"(date {st.get('date')}, {citizens} citizens)",
          flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
