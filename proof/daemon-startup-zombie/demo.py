#!/usr/bin/env python
"""Live proof for daemon-startup-zombie (residual holes).

Own scratch stack only: Xvfb :124, DFHack RPC 5023, HTTP 8799.
Never live S2 (Mikey's machine, RPC 5000 / HTTP 8766 / :99).

  up        copy DF (no saves but the clean base), Xvfb, DF,
            load region2-00125-04-01, record stack (no daemon yet)
  squatter  non-daemon HTTP server on 8799 answering
            {"ok": true} to /v1/health, then `dfh start`:
            pre-fix it reports "healthy" from the squatter and
            leaves daemon.pid naming a child that dies at bind;
            post-fix start fails when the child exits and
            removes its pid file. Then kill squatter.
  start     `dfh start` (retry after the failed start)
  wrongstate write the healthy daemon's pid into a SECOND
            state dir's daemon.pid, then `dfh stop` on that
            dir: pre-fix it SIGTERMs the healthy daemon;
            post-fix it reports no daemon running and the
            healthy daemon is untouched.
  health    print /v1/health + pid file state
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
          "/daemon-startup-zombie")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = WT / "scratch" / "daemon-startup-zombie"
DF_DIR = SCRATCH / "df"
STATE = SCRATCH / "state"
OTHER = SCRATCH / "other-state"
STACK = SCRATCH / "stack.json"
DISPLAY, DF_PORT, PORT = ":124", 5023, 8799
SAVE = "region2-00125-04-01"
sys.path.insert(0, str(WT / "src"))


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def port_free(p):
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", p))
            return True
        except OSError:
            return False


def dfh(*args, timeout=700):
    env = dict(os.environ)
    env.pop("DFH_AGENT_TOKEN", None)
    env["PYTHONPATH"] = str(WT / "src")
    t0 = time.monotonic()
    r = subprocess.run(
        [str(VENV), str(WT / "scripts" / "dfh.py"), *args],
        cwd=str(WT), env=env, capture_output=True, text=True,
        timeout=timeout)
    log(f"dfh {' '.join(args)} -> rc={r.returncode} "
        f"({time.monotonic()-t0:.1f}s)\n{r.stdout}{r.stderr}".rstrip())
    return r


def health():
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{PORT}/v1/health", timeout=5) as r:
            return json.loads(r.read())
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


def pid_state(pid):
    try:
        raw = Path(f"/proc/{pid}/stat").read_bytes()
        return raw.rsplit(b")", 1)[1].split()[0].decode()
    except OSError:
        return "gone"


def show_pidfile(state=STATE, label="state"):
    pf = state / "daemon.pid"
    if pf.exists():
        pid = pf.read_text().strip()
        log(f"{label} daemon.pid={pid} proc_state="
            f"{pid_state(int(pid)) if pid.isdigit() else '?'}")
        return pid
    log(f"{label} daemon.pid absent")
    return None


def prepare_df():
    if (DF_DIR / "dfhack").exists():
        log("scratch DF copy exists, reusing")
        return
    SCRATCH.mkdir(parents=True, exist_ok=True)
    src = REPO / "third_party" / "df_47_05"
    log(f"copying DF from {src} (excluding saves/logs)")
    subprocess.run(
        ["rsync", "-a", "--exclude", "data/save/*",
         "--exclude", "*.log", "--exclude", "dfh-events.jsonl*",
         f"{src}/", f"{DF_DIR}/"], check=True, timeout=600)
    save_dst = DF_DIR / "data" / "save" / SAVE
    shutil.copytree(REPO / "saves-clean" / f"{SAVE}-clean", save_dst)
    cfg = DF_DIR / "dfhack-config" / "remote-server.json"
    cfg.write_text(json.dumps(
        {"allow_remote": False, "port": DF_PORT}, indent=2))
    log(f"DF copy ready, RPC port {DF_PORT}, save {SAVE}")


def write_config(state):
    state.mkdir(parents=True, exist_ok=True)
    (state / "config.json").write_text(json.dumps({
        "http_host": "127.0.0.1", "http_port": PORT,
        "df_host": "127.0.0.1", "df_port": DF_PORT,
        "display": DISPLAY, "df_dir": str(DF_DIR),
        "loop_paused": True, "diary_enabled": False}, indent=2))


def cmd_up():
    if not port_free(PORT) or not port_free(DF_PORT):
        raise SystemExit("8799/5023 busy")
    if Path("/tmp/.X11-unix/X124").exists():
        raise SystemExit(":124 busy")
    prepare_df()
    write_config(STATE)
    write_config(OTHER)
    fh = open(SCRATCH / "xvfb.log", "ab")
    xvfb = subprocess.Popen(
        ["/usr/bin/Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(40):
        if Path("/tmp/.X11-unix/X124").exists():
            break
        time.sleep(0.25)
    from dfagent_harness import deblibs
    env = dict(os.environ, DISPLAY=DISPLAY)
    ld = deblibs.deblibs_ld_library_path(REPO)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    fh = open(SCRATCH / "df.log", "ab")
    subprocess.Popen(["./dfhack"], cwd=str(DF_DIR), env=env,
                     stdout=fh, stderr=subprocess.STDOUT,
                     start_new_session=True)
    from dfhack_rpc import DFHackClient
    from dfagent_harness import actions
    from dfagent_harness.observe import collect
    deadline = time.monotonic() + 240
    client = None
    while time.monotonic() < deadline:
        c = DFHackClient("127.0.0.1", DF_PORT, timeout=10.0)
        try:
            actions.get_paused(c)
            client = c
            break
        except Exception:  # noqa: BLE001
            c.close()
            time.sleep(2)
    if client is None:
        raise SystemExit("RPC 5023 never came up")
    log(f"loading {SAVE}")
    client.run_command("load-save", SAVE)
    deadline = time.monotonic() + 300
    st = {}
    while time.monotonic() < deadline:
        try:
            st = (collect(client, sections=("status",)) or {}
                  ).get("status") or {}
        except Exception:  # noqa: BLE001
            st = {}
        if str(st.get("focus") or "").startswith("dwarfmode"):
            break
        time.sleep(1.5)
    paused = actions.get_paused(client)
    tick = client.run_lua("print(df.global.cur_year_tick)").strip()
    log(f"loaded focus={st.get('focus')} date={st.get('date')} "
        f"paused={paused} tick={tick} citizens={st.get('citizens')} "
        f"drink={st.get('drink')}")
    df_pid = None
    for e in Path("/proc").iterdir():
        if not e.name.isdigit():
            continue
        try:
            if ((e / "comm").read_text().strip() == "Dwarf_Fortress"
                    and os.readlink(e / "cwd") == str(DF_DIR)):
                df_pid = int(e.name)
        except OSError:
            continue
    r = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "daemon-startup-zombie",
         "--df-dir", str(DF_DIR), "--state-dir", str(STATE),
         "--display", DISPLAY, "--http-port", str(PORT),
         "--df-port", str(DF_PORT), "--df-pid", str(df_pid),
         "--xvfb-pid", str(xvfb.pid), "--out", str(STACK)],
        cwd=str(WT), capture_output=True, text=True, timeout=60)
    log(f"record rc={r.returncode}: {(r.stdout + r.stderr).strip()}")
    if r.returncode != 0:
        raise SystemExit("record failed")
    print(f"BRINGUP-OK df_pid={df_pid} xvfb_pid={xvfb.pid} "
          f"display={DISPLAY} rpc={DF_PORT} http={PORT}")


SQUATTER = """
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
HTTPServer(("127.0.0.1", 8799), H).serve_forever()
"""


def cmd_squatter():
    sq = subprocess.Popen([str(VENV), "-c", SQUATTER],
                          start_new_session=True)
    for _ in range(40):
        if not port_free(PORT):
            break
        time.sleep(0.25)
    log(f"squatter pid {sq.pid} on {PORT}, health={health()}")
    try:
        r = dfh("start", "--port", str(PORT), "--df-port",
                str(DF_PORT), "--display", DISPLAY,
                "--state-dir", str(STATE))
        pid = show_pidfile()
        log(f"squatter-leg dfh start rc={r.returncode}")
        if pid and pid.isdigit():
            # Give the spawned child time to die at bind.
            for _ in range(60):
                if pid_state(int(pid)) in ("gone", "Z"):
                    break
                time.sleep(2)
            log(f"spawned child {pid} proc_state="
                f"{pid_state(int(pid))} after wait")
            show_pidfile()
    finally:
        os.kill(sq.pid, signal.SIGTERM)
        sq.wait()
        log(f"squatter {sq.pid} killed, port_free={port_free(PORT)}")


def cmd_start():
    r = dfh("start", "--port", str(PORT), "--df-port",
            str(DF_PORT), "--display", DISPLAY,
            "--state-dir", str(STATE))
    show_pidfile()
    log(f"health={health()}")
    return r.returncode


def cmd_wrongstate():
    pid = show_pidfile()
    if not pid:
        raise SystemExit("no healthy daemon pid file")
    (OTHER / "daemon.pid").write_text(pid)
    log(f"wrote healthy pid {pid} into other-state/daemon.pid; "
        f"health before={health()}")
    r = dfh("stop", "--state-dir", str(OTHER), timeout=300)
    log(f"wrong-state stop rc={r.returncode}")
    show_pidfile(OTHER, "other-state")
    show_pidfile()
    log(f"healthy pid {pid} proc_state={pid_state(int(pid))} "
        f"health after={health()}")


def cmd_health():
    show_pidfile()
    log(f"health={health()}")


if __name__ == "__main__":
    cmd = sys.argv[1]
    {"up": cmd_up, "squatter": cmd_squatter, "start": cmd_start,
     "wrongstate": cmd_wrongstate,
     "health": cmd_health}[cmd]()
