#!/usr/bin/env python
"""Live proof for appoint-incidentals on VM scratch only.

Stack: Xvfb :126, DF RPC 5025, daemon HTTP 8801. Never live S2
(Mikey's machine, RPC 5000 / HTTP 8766 / :99).

Phases:
  A. remote-server.json = {"port": 5025} (allow_remote missing)
     -> DF must abort at startup (Json::throwLogicError/asBool),
        RPC never listens.
  B. remote-server.json absent + DFHACK_PORT=5025
     -> settles whether "defaults" apply to a missing file and
        whether the env var moves the port. DF killed by cwd
        PID as soon as the outcome is known.
  C. remote-server.json = {"allow_remote": false, "port": 5025}
     -> DF up, pristine save loaded paused, daemon healthy on
        8801, ui._screenshot exercised three ways on the real
        display: normal PATH (xwd+convert), import-only PATH
        (Mikey's machine shape: no xwd), empty PATH (must log a
        warning and return False, not silently no-op).
     Stack recorded via teardown_scratch.py record; the caller
     tears it down with teardown_scratch.py teardown.

Usage: <main venv python> prove_live.py
"""
from __future__ import annotations

import json
import logging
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
          "/appoint-incidentals")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "appoint-incidentals"
SCRATCH_DF = SCRATCH / "df"
MAIN_DF = REPO / "third_party" / "df_47_05"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "region2-00125-04-01"
DISPLAY = ":126"
DF_PORT = 5025
PORT = 8801
STATE_DIR = SCRATCH / "state"
PROOF_DIR = WT / "proof" / "appoint-incidentals"
STACK_JSON = SCRATCH / "stack.json"
CFG = SCRATCH_DF / "dfhack-config" / "remote-server.json"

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


def kill_df() -> None:
    for pid in df_pids():
        log(f"killing scratch DF pid {pid} (cwd-verified)")
        os.kill(pid, signal.SIGKILL)
    for _ in range(40):
        if not df_pids():
            return
        time.sleep(0.25)
    raise SystemExit(f"scratch DF still alive: {df_pids()}")


def start_df(extra_env: dict | None = None) -> subprocess.Popen:
    from dfagent_harness import deblibs

    env = dict(os.environ)
    env["DISPLAY"] = DISPLAY
    env.pop("DFHACK_PORT", None)
    ld = deblibs.deblibs_ld_library_path(REPO)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    if extra_env:
        env.update(extra_env)
    (SCRATCH_DF / "stderr.log").unlink(missing_ok=True)
    fh = open(PROOF_DIR / "scratch-df.log", "ab")
    proc = subprocess.Popen(["./dfhack"], cwd=str(SCRATCH_DF), env=env,
                            stdout=fh, stderr=subprocess.STDOUT,
                            start_new_session=True)
    log(f"scratch DF wrapper pid {proc.pid}")
    return proc


def stderr_tail() -> str:
    p = SCRATCH_DF / "stderr.log"
    if not p.exists():
        return ""
    return p.read_text(errors="replace")[-4000:]


def ensure_df_copy() -> None:
    if SCRATCH_DF.exists():
        log(f"reusing DF copy {SCRATCH_DF}")
    else:
        log(f"copying {MAIN_DF} -> {SCRATCH_DF}")
        SCRATCH_DF.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(MAIN_DF, SCRATCH_DF, symlinks=True)
    save_root = SCRATCH_DF / "data" / "save"
    for entry in list(save_root.iterdir()):
        if entry.is_dir() and entry.name.startswith(SAVE):
            shutil.rmtree(entry)
    shutil.copytree(CLEAN, save_root / SAVE, symlinks=True)
    log(f"pristine save restored: {SAVE}")


def phase_a() -> None:
    CFG.write_text(json.dumps({"port": DF_PORT}) + "\n")
    log(f"A: remote-server.json = {CFG.read_text().strip()}")
    proc = start_df()
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if not df_pids() and proc.poll() is not None:
            break
        if not port_free(DF_PORT):
            kill_df()
            raise SystemExit("A FAILED: RPC listened despite "
                             "missing allow_remote")
        time.sleep(1.0)
    else:
        kill_df()
        raise SystemExit("A FAILED: DF neither aborted nor listened")
    tail = stderr_tail()
    log(f"A: DF exited rc={proc.poll()}; stderr tail:\n{tail[-1500:]}")
    if port_free(DF_PORT) is False:
        raise SystemExit("A FAILED: port 5025 still bound")
    print("PHASE-A-OK missing allow_remote aborts DF, RPC never up")


def phase_b() -> None:
    CFG.unlink()
    log("B: remote-server.json absent, DFHACK_PORT=5025")
    proc = start_df({"DFHACK_PORT": str(DF_PORT)})
    deadline = time.monotonic() + 120
    outcome = None
    while time.monotonic() < deadline:
        if not port_free(DF_PORT):
            outcome = "rpc-on-5025"
            break
        if not df_pids() and proc.poll() is not None:
            outcome = f"exited rc={proc.poll()}"
            break
        time.sleep(1.0)
    tail = stderr_tail()
    listening = [ln for ln in tail.splitlines() if "istening" in ln]
    log(f"B: outcome={outcome} listening={listening}")
    log(f"B: stderr tail:\n{tail[-1000:]}")
    kill_df()
    print(f"PHASE-B-DONE outcome={outcome} listening={listening}")


def connect_rpc(timeout_s: float = 180.0):
    from dfhack_rpc import DFHackClient
    from dfagent_harness import actions

    deadline = time.monotonic() + timeout_s
    last: Exception | None = None
    while time.monotonic() < deadline:
        c = DFHackClient("127.0.0.1", DF_PORT, timeout=10.0)
        try:
            actions.get_paused(c)
            return c
        except Exception as exc:  # noqa: BLE001 - DFHack coming up
            last = exc
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(2.0)
    raise SystemExit(f"RPC {DF_PORT} never came up: {last}")


def phase_c(xvfb_pid: int) -> None:
    CFG.write_text(json.dumps({"allow_remote": False, "port": DF_PORT},
                              indent="\t") + "\n")
    log(f"C: remote-server.json = {CFG.read_text().strip()}")
    start_df()
    c = connect_rpc()
    log(f"loading {SAVE}")
    c.run_command("load-save", SAVE)
    from dfagent_harness import actions
    from dfagent_harness.observe import collect

    deadline = time.monotonic() + 300
    status: dict = {}
    while time.monotonic() < deadline:
        try:
            status = (collect(c, sections=("status",)) or {}).get(
                "status") or {}
        except Exception:  # noqa: BLE001 - load in progress
            status = {}
        if str(status.get("focus") or "").startswith("dwarfmode"):
            break
        time.sleep(1.5)
    paused = actions.get_paused(c)
    tick = c.run_lua("print(df.global.cur_year_tick)").strip()
    log(f"C: focus={status.get('focus')} date={status.get('date')} "
        f"paused={paused} tick={tick} "
        f"citizens={status.get('citizens')} drink={status.get('drink')}")
    if paused is not True:
        raise SystemExit("C FAILED: game not paused after load")

    # Daemon on 8801, loop paused, diary off.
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
    fh = open(PROOF_DIR / "daemon.log", "wb")
    dproc = subprocess.Popen(
        [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
         "--port", str(PORT), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
        cwd=str(WT), env=env, stdout=fh,
        stderr=subprocess.STDOUT, start_new_session=True)
    log(f"C: daemon pid {dproc.pid} on {PORT}")
    deadline = time.monotonic() + 120
    health = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{PORT}/v1/health",
                    timeout=5.0) as resp:
                health = json.loads(resp.read().decode())
            if resp.status == 200 and health.get("ok"):
                break
        except Exception:  # noqa: BLE001 - daemon starting
            health = None
        time.sleep(1.0)
    if not health or not health.get("ok"):
        raise SystemExit(f"C FAILED: daemon unhealthy: {health}")
    log(f"C: daemon healthy: {health}")

    # Screenshots on the real display, three PATH shapes.
    from dfagent_harness.ui import _screenshot

    logging.basicConfig(level=logging.WARNING)
    shots = PROOF_DIR / "shots"
    shots.mkdir(exist_ok=True)

    def check(name: str, ok: bool, expect: bool) -> None:
        p = shots / name
        size = p.stat().st_size if p.exists() else 0
        magic = p.read_bytes()[:8] if size else b""
        log(f"C: screenshot {name}: ok={ok} size={size} magic={magic!r}")
        if ok is not expect:
            raise SystemExit(f"C FAILED: {name} ok={ok}, want {expect}")
        if expect and not (size > 0 and magic.startswith(b"\x89PNG")):
            raise SystemExit(f"C FAILED: {name} not a PNG")

    check("normal-path.png",
          _screenshot(DISPLAY, shots / "normal-path.png"), True)

    # Mikey's machine shape: xwd absent, ImageMagick import present.
    fakebin = SCRATCH / "fakebin-import-only"
    if fakebin.exists():
        shutil.rmtree(fakebin)
    fakebin.mkdir(parents=True)
    os.symlink(shutil.which("import"), fakebin / "import")
    old_path = os.environ.get("PATH", "")
    try:
        os.environ["PATH"] = str(fakebin)
        check("import-only.png",
              _screenshot(DISPLAY, shots / "import-only.png"), True)
        emptybin = SCRATCH / "fakebin-empty"
        emptybin.mkdir(exist_ok=True)
        os.environ["PATH"] = str(emptybin)
        check("no-tools.png",
              _screenshot(DISPLAY, shots / "no-tools.png"), False)
    finally:
        os.environ["PATH"] = old_path

    pids = df_pids()
    if len(pids) != 1:
        raise SystemExit(f"C FAILED: expected 1 DF pid, got {pids}")
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "appoint-incidentals",
         "--df-dir", str(SCRATCH_DF), "--state-dir", str(STATE_DIR),
         "--display", DISPLAY, "--http-port", str(PORT),
         "--df-port", str(DF_PORT), "--daemon-pid", str(dproc.pid),
         "--df-pid", str(pids[0]), "--xvfb-pid", str(xvfb_pid),
         "--out", str(STACK_JSON)],
        cwd=str(WT), capture_output=True, text=True, timeout=60)
    log(f"C: teardown record rc={proc.returncode}: "
        f"{(proc.stdout + proc.stderr).strip()}")
    if proc.returncode != 0:
        raise SystemExit("C FAILED: teardown record refused")
    print(f"PHASE-C-OK df_pid={pids[0]} daemon_pid={dproc.pid} "
          f"xvfb_pid={xvfb_pid} stack={STACK_JSON}")


def main() -> int:
    PROOF_DIR.mkdir(parents=True, exist_ok=True)
    for port in (DF_PORT, PORT):
        if not port_free(port):
            raise SystemExit(f"port {port} busy — another stack owns it")
    if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
        raise SystemExit(f"display {DISPLAY} already exists")
    if df_pids():
        raise SystemExit(f"scratch DF already running: {df_pids()}")
    ensure_df_copy()
    fh = open(PROOF_DIR / "xvfb.log", "ab")
    xvfb = subprocess.Popen(
        ["/usr/bin/Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(20):
        if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
            break
        time.sleep(0.25)
    else:
        raise SystemExit(f"Xvfb {DISPLAY} never came up")
    log(f"Xvfb {DISPLAY} pid {xvfb.pid}")
    phase_a()
    phase_b()
    phase_c(xvfb.pid)
    print("PROVE-OK (stack left up for teardown_scratch.py teardown)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
