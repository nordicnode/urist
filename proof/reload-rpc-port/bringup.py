#!/usr/bin/env python
"""Live proof for reload-rpc-port: reload a scratch fort through
the real CLI, twice, on its own stack.

  Stack     Xvfb :125, DF RPC 5024, daemon HTTP 8800
  DF copy   ~/workspace/df-agent-harness/scratch/reload-rpc-port/df
            (install copied from the main checkout excluding its
            saves; remote-server.json port 5024; pristine
            region2-00125-04-01 restored from saves-clean)
  Reload    this worktree's scripts/reload_fort.py --exact
            --df-dir <scratch df> --display :125 --df-port 5024
            run TWICE: the second run must kill the first run's
            scratch DF by cwd and relaunch it. Both runs must
            land paused on 125-04-01 (GUARD 1/2 inside the CLI).
  Daemon    this worktree's scripts/dfh.py, port 8800,
            --df-port 5024, loop paused, diary off.
  Record    teardown_scratch.py record -> scratch stack.json;
            teardown is run separately at the end of the track.

Never touches live S2 (RPC 5000 / :99 / HTTP 8766) or Mikey's
machine. Ports/display are verified free before anything starts.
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
import urllib.request
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/reload-rpc-port")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "reload-rpc-port"
SCRATCH_DF = SCRATCH / "df"
MAIN_DF = REPO / "third_party" / "df_47_05"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "region2-00125-04-01"
DISPLAY = ":125"
DF_PORT = 5024
PORT = 8800
STATE_DIR = SCRATCH / "state"
PROOF_DIR = WT / "proof" / "reload-rpc-port"
STACK_JSON = SCRATCH / "stack.json"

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


def df_pids() -> list[int]:
    out = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if (entry / "comm").read_text().strip() != "Dwarf_Fortress":
                continue
            if os.readlink(entry / "cwd") != str(SCRATCH_DF):
                continue
        except OSError:
            continue
        out.append(int(entry.name))
    return out


def ensure_df_copy() -> None:
    if not (SCRATCH_DF / "dfhack").is_file():
        log(f"copying install {MAIN_DF} -> {SCRATCH_DF} "
            "(excluding saves)")
        SCRATCH_DF.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["rsync", "-a", "--exclude", "data/save/",
             f"{MAIN_DF}/", f"{SCRATCH_DF}/"],
            check=True, timeout=600)
    cfg = SCRATCH_DF / "dfhack-config" / "remote-server.json"
    cfg.write_text(json.dumps(
        {"allow_remote": False, "port": DF_PORT}, indent="\t") + "\n")
    save_root = SCRATCH_DF / "data" / "save"
    save_root.mkdir(parents=True, exist_ok=True)
    for entry in save_root.iterdir():
        if entry.is_dir() and entry.name.startswith(SAVE):
            shutil.rmtree(entry)
    shutil.copytree(CLEAN, save_root / SAVE, symlinks=True)
    log(f"pristine save restored: {SAVE}; remote-server port "
        f"{DF_PORT}")
    # reload_fort.launch_env looks for deblibs under its own
    # checkout (the worktree); point that at the main checkout's
    # extracted libs (scratch/ is gitignored in both).
    link = WT / "scratch" / "deblibs"
    if not link.exists():
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(REPO / "scratch" / "deblibs")
        log(f"deblibs symlink {link} -> {REPO / 'scratch/deblibs'}")


def start_xvfb() -> subprocess.Popen:
    if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
        raise SystemExit(f"X socket {DISPLAY} already exists")
    fh = open(PROOF_DIR / "xvfb.log", "ab")
    proc = subprocess.Popen(
        ["/usr/bin/Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(40):
        if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
            return proc
        time.sleep(0.25)
    raise SystemExit(f"Xvfb {DISPLAY} never came up")


def run_reload(label: str) -> dict:
    cmd = [str(VENV), str(WT / "scripts" / "reload_fort.py"),
           SAVE, "--exact", "--df-dir", str(SCRATCH_DF),
           "--display", DISPLAY, "--df-port", str(DF_PORT)]
    log(f"{label}: {' '.join(cmd)}")
    proc = subprocess.run(cmd, cwd=str(WT), capture_output=True,
                          text=True, timeout=900)
    print(proc.stdout, flush=True)
    if proc.stderr.strip():
        print(proc.stderr, flush=True)
    if proc.returncode != 0:
        raise SystemExit(
            f"{label} reload exited {proc.returncode}")
    pids = df_pids()
    if len(pids) != 1:
        raise SystemExit(f"{label}: expected 1 scratch DF, {pids}")
    return {"label": label, "rc": proc.returncode,
            "df_pid": pids[0], "stdout": proc.stdout}


def verify_rpc() -> dict:
    from dfhack_rpc import DFHackClient
    from dfagent_harness import actions
    from dfagent_harness.observe import collect

    c = DFHackClient("127.0.0.1", DF_PORT, timeout=10.0)
    c.connect()
    version = c.run_lua(
        'print(dfhack.getDFVersion().." "..'
        'dfhack.getDFHackVersion())').strip()
    state = collect(c)
    st = state.get("status") or {}
    pop = st.get("population") or {}
    sk = state.get("stocks") or {}
    tick1 = c.run_lua("print(df.global.cur_year_tick)").strip()
    time.sleep(5)
    tick2 = c.run_lua("print(df.global.cur_year_tick)").strip()
    paused = actions.get_paused(c)
    c.close()
    out = {"version": version, "focus": st.get("focus"),
           "date": st.get("date"), "paused": paused,
           "citizens": pop.get("citizens"),
           "drink": sk.get("drink_units"),
           "food": sk.get("food_units"),
           "tick1": tick1, "tick2": tick2}
    log(f"RPC {DF_PORT} verify: {out}")
    if paused is not True or tick1 != tick2:
        raise SystemExit("fort not paused/stable after reload")
    if "125" not in str(st.get("date")):
        raise SystemExit(f"unexpected date {st.get('date')!r}")
    return out


def start_daemon() -> subprocess.Popen:
    if STATE_DIR.exists():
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
    proc = subprocess.Popen(
        [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
         "--port", str(PORT), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
        cwd=str(WT), env=env, stdout=fh,
        stderr=subprocess.STDOUT, start_new_session=True)
    log(f"daemon pid {proc.pid} on {PORT}")
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{PORT}/v1/health",
                    timeout=5.0) as resp:
                body = json.loads(resp.read().decode())
            if resp.status == 200 and body.get("ok"):
                log(f"daemon healthy: {body}")
                return proc
        except Exception:  # noqa: BLE001 - daemon starting
            pass
        time.sleep(1.0)
    raise SystemExit(f"daemon on {PORT} never became healthy")


def record_stack(xvfb_pid: int, df_pid: int,
                 daemon_pid: int) -> None:
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "reload-rpc-port",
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
        raise SystemExit("teardown_scratch record failed")


def main() -> int:
    PROOF_DIR.mkdir(parents=True, exist_ok=True)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    for port in (DF_PORT, PORT):
        if not port_free(port):
            raise SystemExit(f"port {port} busy — another stack "
                             "owns it")
    if df_pids():
        raise SystemExit(f"scratch DF already running: {df_pids()}")
    ensure_df_copy()
    xvfb = start_xvfb()
    log(f"Xvfb {DISPLAY} pid {xvfb.pid}")
    results = {"display": DISPLAY, "df_port": DF_PORT,
               "http_port": PORT, "xvfb_pid": xvfb.pid,
               "reloads": []}
    try:
        first = run_reload("reload-1 (cold)")
        results["reloads"].append(first)
        results["verify_after_1"] = verify_rpc()
        second = run_reload("reload-2 (kill+relaunch scratch)")
        results["reloads"].append(second)
        if second["df_pid"] == first["df_pid"]:
            raise SystemExit("second reload did not replace the "
                             "scratch DF pid")
        results["verify_after_2"] = verify_rpc()
        daemon = start_daemon()
        results["daemon_pid"] = daemon.pid
        results["df_pid"] = df_pids()[0]
        record_stack(xvfb.pid, results["df_pid"], daemon.pid)
    except BaseException:
        # Failure path: stop only this stack's processes so a
        # failed proof never leaves a scratch stack running.
        for pid in df_pids():
            os.kill(pid, signal.SIGKILL)
        xvfb.terminate()
        raise
    (PROOF_DIR / "probe-results.json").write_text(
        json.dumps(results, indent=2) + "\n")
    print(f"BRINGUP-OK display={DISPLAY} rpc={DF_PORT} "
          f"daemon={PORT} df_pid={results['df_pid']} "
          f"daemon_pid={results['daemon_pid']} "
          f"xvfb_pid={xvfb.pid} "
          f"date={results['verify_after_2']['date']} "
          f"paused={results['verify_after_2']['paused']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
