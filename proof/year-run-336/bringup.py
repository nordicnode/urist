#!/usr/bin/env python
"""Bring up / tear down the year-run-336 scratch stack.

Own stack only, never the live S2 fort/daemon (RPC 5000, port 8766),
never any other track's stack. Check `ss -tlnp` before starting
yours. Triple :105 / RPC 5005 / daemon 8790 reuses the
year-tier-scoping pilot's triple — that stack was torn down
2026-12-06 (no X105 socket, no listeners on 5005/8790 at bringup);
the crash-cluster soak (:107 / 5012 / 8795) and the
year-run-save-strategy stack (:111 / 5011 / 8797) are still running
and are NOT touched.

  DF copy   ~/urist/scratch/year-run-336/df (copy of main
            DF, remote-server.json port 5005, Xvfb :105)
  Save      region2-00125-04-01, restored pristine from
            ~/urist/saves-clean/region2-00125-04-01-clean. The DF
            copy inherits the main DF's whole save dir, so the
            restore PRUNES the base's old dated backups first —
            a stale backup would confuse the quicksave
            verification (a "new" backup that predates the run).
  Daemon    this worktree's scripts/dfh.py, port 8790, --df-port
            5005, --display :105, state dir
            ~/urist/scratch/year-run-336/state, token
            auth ON (the driver resolves the token from
            --state-dir). Poller parked (all intervals 86400) —
            the m1-day proof showed the default 10 s paused
            poller starves the driver's /v1/pause preflight read
            behind a ~37 s collect holding rpc_lock.
            loop_paused: true in config.json. df_dir is set to
            the SCRATCH DF copy (not ""): with "" the daemon
            defaults df_dir to the worktree's
            third_party/df_47_05 (nonexistent in a worktree), the
            save-dir validation in _vg36c_resolve_save_dir fails,
            and every quicksave is silently skipped ("QUICKSAVE
            FAILED: save dir unknown", journal.db only; the status
            endpoint still reports done) — found live by the
            year-tier-scoping pilot 2026-12-06.
  State dir is NOT /tmp: /tmp is wiped by VM service restarts.

Usage: <main venv python> bringup.py [--stop]
  default = bring up (idempotent-ish: reuses the DF copy, restores
            the pristine save, restarts Xvfb/DF/daemon for this stack)
  --stop  = stop only this stack's processes (DF by cwd, Xvfb :105,
            daemon by --port 8790), leave the DF copy + save in place.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

REPO = Path("/home/mikey/urist")
WT = Path("/home/mikey/urist-worktrees/year-run-336")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH_DF = REPO / "scratch" / "year-run-336" / "df"
MAIN_DF = REPO / "third_party" / "df_47_05"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "region2-00125-04-01"
DISPLAY = ":105"
DF_PORT = 5005
PORT = 8790
STATE_DIR = REPO / "scratch" / "year-run-336" / "state"
STACK_JSON = WT / "proof" / "year-run-336" / "stack.json"

sys.path.insert(0, str(WT / "src"))


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def port_free(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def pids_by_cwd(target: Path, comm: str | None = None) -> list[int]:
    out: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if comm is not None and (entry / "comm").read_text().strip() != comm:
                continue
            if os.readlink(entry / "cwd") != str(target):
                continue
        except OSError:
            continue
        out.append(int(entry.name))
    return out


def pids_by_cmdline(*needles: str) -> list[int]:
    out: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().decode(errors="replace")
        except OSError:
            continue
        if all(n in cmd for n in needles):
            out.append(int(entry.name))
    return out


def kill_pids(pids: list[int], sig: int, label: str) -> None:
    for pid in pids:
        log(f"stopping {label} pid {pid}")
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass


def stop_stack() -> None:
    kill_pids(pids_by_cmdline("dfh.py", "daemon", f"--port\x00{PORT}\x00"),
              signal.SIGTERM, "daemon")
    for _ in range(40):
        if not pids_by_cmdline("dfh.py", "daemon", f"--port\x00{PORT}\x00"):
            break
        time.sleep(0.25)
    kill_pids(pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress"), signal.SIGKILL,
              "scratch DF")
    for _ in range(40):
        if not pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress"):
            break
        time.sleep(0.25)
    kill_pids(pids_by_cmdline("Xvfb", f"{DISPLAY}\x00"), signal.SIGTERM,
              f"Xvfb {DISPLAY}")
    log("stack stopped")


def start_xvfb() -> subprocess.Popen:
    if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
        raise SystemExit(f"X socket {DISPLAY} already exists — "
                         "another stack owns it, pick another display")
    fh = open(WT / "proof" / "year-run-336" / "xvfb.log", "ab")
    proc = subprocess.Popen(
        ["/usr/bin/Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(20):
        if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
            return proc
        time.sleep(0.25)
    raise SystemExit(f"Xvfb {DISPLAY} never came up")


def ensure_df_copy() -> None:
    if SCRATCH_DF.exists():
        log(f"reusing DF copy {SCRATCH_DF}")
    else:
        log(f"copying {MAIN_DF} -> {SCRATCH_DF} (7 GB, a few minutes)")
        SCRATCH_DF.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(MAIN_DF, SCRATCH_DF, symlinks=True)
    cfg = SCRATCH_DF / "dfhack-config" / "remote-server.json"
    cfg.write_text(json.dumps({"allow_remote": False, "port": DF_PORT},
                              indent="\t") + "\n")
    log(f"remote-server.json port -> {DF_PORT}")
    save_root = SCRATCH_DF / "data" / "save"
    # Prune the base's old dated backups (inherited from the main
    # DF copy): a stale backup would confuse the quicksave
    # verification, which reads "new backup appeared" off the dir
    # listing. The base dir itself is replaced below.
    pruned = []
    if save_root.exists():
        for entry in save_root.iterdir():
            if entry.is_dir() and entry.name.startswith(SAVE):
                shutil.rmtree(entry)
                pruned.append(entry.name)
    log(f"pruned {len(pruned)} inherited save dirs for {SAVE}: "
        f"{sorted(pruned)[:5]}"
        f"{'...' if len(pruned) > 5 else ''}")
    save_dir = save_root / SAVE
    shutil.copytree(CLEAN, save_dir, symlinks=True)
    log(f"pristine save restored: {SAVE} from saves-clean")


def start_df() -> subprocess.Popen:
    from dfagent_harness import deblibs  # noqa: E402

    env = dict(os.environ)
    env["DISPLAY"] = DISPLAY
    ld = deblibs.deblibs_ld_library_path(REPO)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    fh = open(WT / "proof" / "year-run-336" / "scratch-df.log",
              "ab")
    proc = subprocess.Popen(["./dfhack"], cwd=str(SCRATCH_DF), env=env,
                            stdout=fh, stderr=subprocess.STDOUT,
                            start_new_session=True)
    log(f"scratch DF wrapper pid {proc.pid}")
    return proc


def connect_rpc(timeout_s: float = 180.0):
    from dfhack_rpc import DFHackClient  # noqa: E402
    from dfagent_harness import actions  # noqa: E402

    deadline = time.monotonic() + timeout_s
    last: Exception | None = None
    while time.monotonic() < deadline:
        c = DFHackClient("127.0.0.1", DF_PORT, timeout=10.0)
        try:
            actions.get_paused(c)
            return c
        except Exception as exc:  # noqa: BLE001 - retry until DFHack is up
            last = exc
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(2.0)
    raise SystemExit(f"RPC {DF_PORT} never came up: {last}")


def wait_for_fort(c, timeout_s: float = 300.0) -> dict:
    from dfagent_harness.observe import collect  # noqa: E402

    deadline = time.monotonic() + timeout_s
    st: dict = {}
    while time.monotonic() < deadline:
        try:
            st = (collect(c, sections=("status",)) or {}).get("status") or {}
        except Exception:  # noqa: BLE001 - load in progress
            st = {}
        if str(st.get("focus") or "").startswith("dwarfmode"):
            return st
        time.sleep(1.5)
    raise SystemExit(f"fort never reached dwarfmode (focus={st.get('focus')!r})")


def start_daemon() -> subprocess.Popen:
    if STATE_DIR.exists():
        shutil.rmtree(STATE_DIR)
    STATE_DIR.mkdir(parents=True)
    (STATE_DIR / "config.json").write_text(json.dumps({
        "http_host": "127.0.0.1", "http_port": PORT,
        "df_host": "127.0.0.1", "df_port": DF_PORT,
        "display": DISPLAY, "df_dir": str(SCRATCH_DF), "loop_paused": True,
        "fast_interval": 86400.0, "paused_interval": 86400.0,
        "slow_interval": 86400.0, "planner_interval": 86400.0,
    }, indent=2))
    env = dict(os.environ)
    env["PYTHONPATH"] = str(WT / "src")
    env["PYTHONUNBUFFERED"] = "1"
    fh = open(WT / "proof" / "year-run-336" / "daemon.log", "wb")
    dproc = subprocess.Popen(
        [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
         "--port", str(PORT), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
        cwd=str(WT), env=env,
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    log(f"daemon pid {dproc.pid} on port {PORT}")
    return dproc


def wait_health(timeout_s: float = 120.0) -> dict:
    import urllib.request  # noqa: E402

    deadline = time.monotonic() + timeout_s
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{PORT}/v1/health",
                    timeout=5.0) as resp:
                body = json.loads(resp.read().decode())
            if resp.status == 200 and body.get("ok"):
                return body
        except Exception as exc:  # noqa: BLE001 - daemon starting
            last = exc
        time.sleep(1.0)
    raise SystemExit(f"daemon on {PORT} never became healthy: {last}")


def main() -> int:
    (WT / "proof" / "year-run-336").mkdir(parents=True, exist_ok=True)
    if "--stop" in sys.argv:
        stop_stack()
        return 0
    if not port_free(PORT):
        raise SystemExit(f"port {PORT} busy — another stack owns it")
    if not port_free(DF_PORT):
        raise SystemExit(f"port {DF_PORT} busy — another stack owns it")
    stop_stack()
    ensure_df_copy()
    xvfb = start_xvfb()
    df_proc = start_df()
    from dfagent_harness import actions  # noqa: E402
    from dfagent_harness.observe import collect  # noqa: E402

    c = connect_rpc()
    log(f"loading {SAVE}")
    c.run_command("load-save", SAVE)
    st = wait_for_fort(c)
    paused = actions.get_paused(c)
    tick0 = c.run_lua("print(df.global.cur_year_tick)").strip()
    full = collect(c, sections=("status",))
    status = (full or {}).get("status") or {}
    log(f"loaded: focus={st.get('focus')} date={status.get('date')} "
        f"paused={paused} tick={tick0} "
        f"citizens={status.get('citizens')} drink={status.get('drink')}")
    if paused is not True:
        raise SystemExit("game not paused after load — refusing to continue")
    dproc = start_daemon()
    health = wait_health()
    log(f"daemon healthy: {health}")
    STACK_JSON.write_text(json.dumps({
        "xvfb_pid": xvfb.pid, "df_wrapper_pid": df_proc.pid,
        "daemon_pid": dproc.pid, "display": DISPLAY,
        "df_port": DF_PORT, "daemon_port": PORT,
        "state_dir": str(STATE_DIR), "save": SAVE,
        "date_at_load": status.get("date"),
        "citizens_at_load": status.get("citizens"),
        "drink_at_load": status.get("drink"),
        "tick_at_load": tick0,
    }, indent=2))
    print("BRINGUP-OK display=:105 rpc=5005 daemon=8790 "
          f"save={SAVE} date={status.get('date')} "
          f"citizens={status.get('citizens')} drink={status.get('drink')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
