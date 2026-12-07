#!/usr/bin/env python
"""Live demo for teardown-kill-by-port: the snapshot-endpoint
repro with a REAL daemon.

Own stack only, never the live S2 fort/daemon (on Mikey's
machine, RPC 5000 / port 8766) and never any other track's
stack — the other tracks' scratch DFs are on :116/:118 right
now; this demo uses :121 / RPC 5014 / HTTP 8795, all checked
free before starting.

  DF copy   ~/workspace/df-agent-harness/scratch/
            snapshot-endpoint-live-proof/df (reused as-is:
            remote-server.json already says 5014; the save
            region2-00125-04-01 already in it is loaded, NOT
            restored pristine — the demo plays nothing, the
            loop is paused)
  Daemon    this worktree's scripts/dfh.py, port 8795,
            --df-port 5014, --display :121, state dir
            <worktree>/scratch/teardown-kill-by-port/state,
            loop_paused TRUE, diary off.
  Stack     recorded with this worktree's
            scripts/teardown_scratch.py record at startup
            (stack.json in the scratch dir).

Usage: <worktree venv python> demo_bringup.py <up|restart-daemon|stop>
  up             = Xvfb + DF + load fort + daemon + record stack
  restart-daemon = SIGTERM the recorded daemon, wait for the
                   port to free, relaunch identical argv (the
                   new pid is the stale-pid survivor)
  stop           = stop only this stack's processes by hand
                   (safety net; the demo ends with the new
                   teardown_scratch.py teardown instead)
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/teardown-kill-by-port")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH_DF = (REPO / "scratch" / "snapshot-endpoint-live-proof"
              / "df")
SCRATCH = WT / "scratch" / "teardown-kill-by-port"
STATE_DIR = SCRATCH / "state"
PROOF_DIR = WT / "proof" / "teardown-kill-by-port"
STACK_JSON = SCRATCH / "stack.json"
SAVE = "region2-00125-04-01"
DISPLAY = ":121"
DF_PORT = 5014
PORT = 8795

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
    kill_pids(pids_by_cmdline("dfh.py", "daemon",
                              f"--port\x00{PORT}\x00"),
              signal.SIGTERM, "daemon")
    for _ in range(40):
        if not pids_by_cmdline("dfh.py", "daemon",
                               f"--port\x00{PORT}\x00"):
            break
        time.sleep(0.25)
    kill_pids(pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress"),
              signal.SIGKILL, "scratch DF")
    for _ in range(40):
        if not pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress"):
            break
        time.sleep(0.25)
    kill_pids(pids_by_cmdline("Xvfb", f"{DISPLAY}\x00"),
              signal.SIGTERM, f"Xvfb {DISPLAY}")
    log("stack stopped")


def start_xvfb() -> subprocess.Popen:
    if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
        raise SystemExit(f"X socket {DISPLAY} already exists — "
                         "another stack owns it, pick another display")
    fh = open(PROOF_DIR / "xvfb.log", "ab")
    proc = subprocess.Popen(
        ["/usr/bin/Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(20):
        if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
            return proc
        time.sleep(0.25)
    raise SystemExit(f"Xvfb {DISPLAY} never came up")


def start_df() -> subprocess.Popen:
    from dfagent_harness import deblibs  # noqa: E402

    env = dict(os.environ)
    env["DISPLAY"] = DISPLAY
    ld = deblibs.deblibs_ld_library_path(REPO)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    fh = open(PROOF_DIR / "scratch-df.log", "ab")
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


def daemon_argv() -> list[str]:
    return [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
            "--port", str(PORT), "--df-port", str(DF_PORT),
            "--display", DISPLAY, "--state-dir", str(STATE_DIR)]


def start_daemon() -> subprocess.Popen:
    if STATE_DIR.exists():
        import shutil
        shutil.rmtree(STATE_DIR)
    STATE_DIR.mkdir(parents=True)
    (STATE_DIR / "config.json").write_text(json.dumps({
        "http_host": "127.0.0.1", "http_port": PORT,
        "df_host": "127.0.0.1", "df_port": DF_PORT,
        "display": DISPLAY, "df_dir": str(SCRATCH_DF),
        "loop_paused": True, "diary_enabled": False,
    }, indent=2))
    env = dict(os.environ)
    env.pop("DFH_AGENT_TOKEN", None)
    env["PYTHONPATH"] = str(WT / "src")
    env["PYTHONUNBUFFERED"] = "1"
    fh = open(PROOF_DIR / "daemon.log", "wb")
    dproc = subprocess.Popen(
        daemon_argv(), cwd=str(WT), env=env,
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    log(f"daemon pid {dproc.pid} on port {PORT}")
    return dproc


def wait_health(timeout_s: float = 120.0) -> dict:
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


def record_stack(xvfb_pid: int, df_pid: int, daemon_pid: int) -> None:
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "teardown-kill-by-port",
         "--df-dir", str(SCRATCH_DF),
         "--state-dir", str(STATE_DIR),
         "--display", DISPLAY, "--http-port", str(PORT),
         "--df-port", str(DF_PORT),
         "--daemon-pid", str(daemon_pid),
         "--df-pid", str(df_pid),
         "--xvfb-pid", str(xvfb_pid),
         "--out", str(STACK_JSON)],
        cwd=str(WT), capture_output=True, text=True, timeout=60)
    log(f"teardown record rc={proc.returncode}: "
        f"{(proc.stdout + proc.stderr).strip()}")
    if proc.returncode != 0:
        raise SystemExit("teardown_scratch record failed — refusing "
                         "to run an unrecorded stack")


def cmd_up() -> int:
    PROOF_DIR.mkdir(parents=True, exist_ok=True)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    if not port_free(PORT):
        raise SystemExit(f"port {PORT} busy — another stack owns it")
    if not port_free(DF_PORT):
        raise SystemExit(f"port {DF_PORT} busy — another stack owns it")
    stop_stack()
    xvfb = start_xvfb()
    start_df()
    c = connect_rpc()
    log(f"loading {SAVE}")
    c.run_command("load-save", SAVE)
    st = wait_for_fort(c)
    from dfagent_harness import actions  # noqa: E402
    from dfagent_harness.observe import collect  # noqa: E402
    paused = actions.get_paused(c)
    tick0 = c.run_lua("print(df.global.cur_year_tick)").strip()
    full = collect(c, sections=("status",))
    status = (full or {}).get("status") or {}
    log(f"loaded: focus={st.get('focus')} date={status.get('date')} "
        f"paused={paused} tick={tick0} "
        f"citizens={status.get('citizens')} drink={status.get('drink')}")
    dproc = start_daemon()
    health = wait_health()
    log(f"daemon healthy: {health}")
    df_pids = pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress")
    if len(df_pids) != 1:
        raise SystemExit(f"expected 1 scratch DF pid, found {df_pids}")
    record_stack(xvfb.pid, df_pids[0], dproc.pid)
    print(f"BRINGUP-OK display={DISPLAY} rpc={DF_PORT} daemon={PORT} "
          f"save={SAVE} date={status.get('date')} "
          f"citizens={status.get('citizens')} drink={status.get('drink')} "
          f"df_pid={df_pids[0]} daemon_pid={dproc.pid} "
          f"xvfb_pid={xvfb.pid}")
    return 0


def cmd_restart_daemon() -> int:
    stack = json.loads(STACK_JSON.read_text())
    old_pid = stack["pids"]["daemon"]
    kill_pids([old_pid], signal.SIGTERM, "daemon (restart)")
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if port_free(PORT) and not pids_by_cmdline(
                "dfh.py", "daemon", f"--port\x00{PORT}\x00"):
            break
        time.sleep(1.0)
    else:
        raise SystemExit(f"old daemon {old_pid} never freed "
                         f"port {PORT}")
    log(f"old daemon {old_pid} stopped, port {PORT} free")
    env = dict(os.environ)
    env.pop("DFH_AGENT_TOKEN", None)
    env["PYTHONPATH"] = str(WT / "src")
    env["PYTHONUNBUFFERED"] = "1"
    fh = open(PROOF_DIR / "daemon.log", "ab")
    dproc = subprocess.Popen(
        daemon_argv(), cwd=str(WT), env=env,
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    log(f"daemon restarted pid {dproc.pid} on port {PORT}")
    health = wait_health()
    log(f"daemon healthy: {health}")
    print(f"RESTART-OK old_daemon_pid={old_pid} "
          f"new_daemon_pid={dproc.pid} (stack still records "
          f"{old_pid})")
    return 0


def main() -> int:
    if len(sys.argv) < 2:
        raise SystemExit("usage: demo_bringup.py "
                         "<up|restart-daemon|stop>")
    cmd = sys.argv[1]
    if cmd == "up":
        return cmd_up()
    if cmd == "restart-daemon":
        return cmd_restart_daemon()
    if cmd == "stop":
        stop_stack()
        return 0
    raise SystemExit(f"unknown command {cmd!r}")


if __name__ == "__main__":
    raise SystemExit(main())
