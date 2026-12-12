#!/usr/bin/env python3
"""Bring up the r2-23-rewind scratch stack (VM only).

Own stack only: Xvfb :134 / DFHack RPC 5034 / daemon HTTP 8834,
DF dir = own copy under main checkout scratch/r2-23-rewind/df
(rsync of scratch/m2-embark/df excluding data/save/, remote-server
port rewritten in the copy only), save = fresh copy of saves-clean
clean base as r223-clean, daemon = this worktree, loop paused,
diary off, poller active (3 s paused interval so /v1/status is a
live surface), planner interval 1.0 s. Main fort Zokunthob
(:99/5000/8766) is never touched. Stack recorded with
teardown_scratch.py record; teardown at the end of the track.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/r2-23-rewind")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "r2-23-rewind"
SCRATCH_DF = SCRATCH / "df"
SRC_DF = REPO / "scratch" / "m2-embark" / "df"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "r223-clean"
DISPLAY = ":134"
DF_PORT = 5034
PORT = 8834
STATE_DIR = SCRATCH / "state"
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


def pids_by_cwd(target: Path, comm: str) -> list[int]:
    out: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if (entry / "comm").read_text().strip() != comm:
                continue
            if os.readlink(entry / "cwd") != str(target):
                continue
        except OSError:
            continue
        out.append(int(entry.name))
    return out


def http_get(path: str):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}")
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode())
        except Exception:
            return exc.code, {}


def start_daemon() -> int:
    env = dict(os.environ)
    env.pop("DFH_AGENT_TOKEN", None)
    env["PYTHONPATH"] = str(WT / "src")
    env["PYTHONUNBUFFERED"] = "1"
    daemon_fh = open(SCRATCH / "daemon.log", "ab")
    dproc = subprocess.Popen(
        [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
         "--port", str(PORT), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
        cwd=str(WT), env=env, stdout=daemon_fh,
        stderr=subprocess.STDOUT, start_new_session=True)
    log(f"daemon pid {dproc.pid} on {PORT}")
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            code, body = http_get("/v1/health")
        except Exception:
            code, body = None, {}
        if code == 200 and body.get("ready") is True:
            break
        time.sleep(0.5)
    else:
        raise SystemExit("daemon never became ready")
    log("daemon ready")
    return dproc.pid


def record(daemon_pid: int) -> None:
    df_pids = pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress")
    if len(df_pids) != 1:
        raise SystemExit(f"expected 1 scratch DF pid, found {df_pids}")
    xvfb_pids = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if cmd[:2] == [b"/usr/bin/Xvfb", DISPLAY.encode()]:
            xvfb_pids.append(int(entry.name))
    if len(xvfb_pids) != 1:
        raise SystemExit(f"expected 1 Xvfb {DISPLAY}, found {xvfb_pids}")
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "r2-23-rewind",
         "--df-dir", str(SCRATCH_DF), "--state-dir", str(STATE_DIR),
         "--display", DISPLAY, "--http-port", str(PORT),
         "--df-port", str(DF_PORT), "--daemon-pid", str(daemon_pid),
         "--df-pid", str(df_pids[0]), "--xvfb-pid", str(xvfb_pids[0]),
         "--out", str(STACK_JSON)],
        capture_output=True, text=True)
    log(proc.stdout.strip())
    if proc.returncode != 0:
        raise SystemExit(f"record failed: {proc.stderr.strip()}")


def main() -> int:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    for port in (PORT, DF_PORT):
        if not port_free(port):
            raise SystemExit(f"port {port} busy — another stack owns it")
    if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
        raise SystemExit(f"X socket {DISPLAY} exists — pick another")
    if SCRATCH_DF.exists() and pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress"):
        raise SystemExit("scratch DF already running in r2-23-rewind/df")
    if not (SCRATCH_DF / "dfhack").exists():
        log("rsync scratch DF copy (excluding data/save)")
        subprocess.run(
            ["rsync", "-a", "--exclude", "data/save/",
             f"{SRC_DF}/", f"{SCRATCH_DF}/"], check=True)
    cfg_path = SCRATCH_DF / "dfhack-config" / "remote-server.json"
    cfg = json.loads(cfg_path.read_text())
    cfg["port"] = DF_PORT
    cfg_path.write_text(json.dumps(cfg, indent=2))
    save_root = SCRATCH_DF / "data" / "save"
    save_root.mkdir(parents=True, exist_ok=True)
    dest = save_root / SAVE
    if dest.exists():
        shutil.rmtree(dest)
    for entry in save_root.iterdir():
        if entry.is_dir() and entry.name.startswith(SAVE + "-"):
            shutil.rmtree(entry)
    shutil.copytree(CLEAN, dest, symlinks=True)
    log(f"pristine save restored: {SAVE} from saves-clean")

    xvfb_fh = open(SCRATCH / "xvfb.log", "ab")
    xvfb = subprocess.Popen(
        ["/usr/bin/Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
        stdout=xvfb_fh, stderr=subprocess.STDOUT,
        start_new_session=True)
    for _ in range(40):
        if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
            break
        time.sleep(0.25)
    else:
        raise SystemExit("Xvfb never came up")
    log(f"Xvfb {DISPLAY} pid {xvfb.pid}")

    from dfagent_harness import deblibs
    env = dict(os.environ)
    env["DISPLAY"] = DISPLAY
    env["SDL_VIDEODRIVER"] = "x11"
    ld = deblibs.deblibs_ld_library_path(REPO)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    df_fh = open(SCRATCH / "scratch-df.log", "ab")
    dfwrap = subprocess.Popen(["./dfhack"], cwd=str(SCRATCH_DF), env=env,
                              stdout=df_fh, stderr=subprocess.STDOUT,
                              start_new_session=True)
    log(f"scratch DF wrapper pid {dfwrap.pid}")

    from dfhack_rpc import DFHackClient
    from dfagent_harness import actions
    from dfagent_harness.observe import collect
    c = None
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        cand = DFHackClient("127.0.0.1", DF_PORT, timeout=10.0)
        try:
            actions.get_paused(cand)
            c = cand
            break
        except Exception:
            cand.close()
            time.sleep(2.0)
    if c is None:
        raise SystemExit(f"RPC {DF_PORT} never came up")
    log(f"loading {SAVE}")
    c.run_command("load-save", SAVE)
    st: dict = {}
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            st = (collect(c, sections=("status",)) or {}).get(
                "status") or {}
        except Exception:
            st = {}
        if str(st.get("focus") or "").startswith("dwarfmode"):
            break
        time.sleep(1.5)
    else:
        raise SystemExit(f"fort never reached dwarfmode {st.get('focus')!r}")
    paused = actions.get_paused(c)
    tick = c.run_lua("print(df.global.cur_year, df.global.cur_year_tick)")
    log(f"loaded focus={st.get('focus')} date={st.get('date')} "
        f"paused={paused} clock={tick.strip()} "
        f"citizens={st.get('citizens')} drink={st.get('drink')}")
    if paused is not True:
        raise SystemExit("game not paused after load")
    c.close()

    if STATE_DIR.exists():
        shutil.rmtree(STATE_DIR)
    STATE_DIR.mkdir(parents=True)
    (STATE_DIR / "config.json").write_text(json.dumps({
        "http_host": "127.0.0.1", "http_port": PORT,
        "df_host": "127.0.0.1", "df_port": DF_PORT,
        "display": DISPLAY, "df_dir": str(SCRATCH_DF),
        "loop_paused": True, "diary_enabled": False,
        "fast_interval": 3.0, "paused_interval": 3.0,
        "slow_interval": 15.0, "planner_interval": 1.0,
        "planner_max_actions": 2, "planner_other_actions": 0,
        "decider": "rule",
    }, indent=2))
    daemon_pid = start_daemon()
    record(daemon_pid)
    log("stack up and recorded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
