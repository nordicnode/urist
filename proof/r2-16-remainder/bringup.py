#!/usr/bin/env python3
"""Bring up the r2-16-remainder scratch stack (VM only).

Own stack only: Xvfb :98 / DFHack RPC 5001 / daemon HTTP 8770,
DF dir = own copy scratch/r2-16-remainder/df, save = fresh copy of saves-clean clean base
as r216rem-clean, daemon = this worktree, loop paused, diary off,
planner/poller intervals parked. Main fort Zokunthob
(:99/5000/8766) is never touched: every process here is selected
by cwd/cmdline for THIS stack. Stack recorded with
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
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/r2-16-remainder")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "r2-16-remainder"
SCRATCH_DF = SCRATCH / "df"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "r216rem-clean"
DISPLAY = ":171"
DF_PORT = 5071
PORT = 8861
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


def http_get(path: str, token: str | None = None):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode())
        except Exception:
            return exc.code, {}


def main() -> int:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    for port in (PORT, DF_PORT):
        if not port_free(port):
            raise SystemExit(f"port {port} busy — another stack owns it")
    if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
        raise SystemExit(f"X socket {DISPLAY} exists — pick another")
    if pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress"):
        raise SystemExit("scratch DF already running in own df dir")
    if not (SCRATCH_DF / "dfhack").exists():
        src_df = REPO / "scratch" / "m2-embark" / "df"
        subprocess.run(["rsync", "-a", "--exclude", "data/save/*",
                        "--exclude", "dfh-events.jsonl",
                        "--exclude", "*.log",
                        str(src_df) + "/", str(SCRATCH_DF) + "/"],
                       check=True, timeout=600)
        log(f"scratch DF copied from {src_df}")
    cfg_path = SCRATCH_DF / "dfhack-config" / "remote-server.json"
    cfg0 = json.loads(cfg_path.read_text())
    if cfg0.get("port") != DF_PORT:
        cfg0["port"] = DF_PORT
        cfg_path.write_text(json.dumps(cfg0, indent=2))
        log(f"remote-server.json port set to {DF_PORT} (own copy)")
    cfg = json.loads((SCRATCH_DF / "dfhack-config"
                      / "remote-server.json").read_text())
    if cfg.get("port") != DF_PORT:
        raise SystemExit(f"remote-server.json port {cfg.get('port')} "
                         f"!= {DF_PORT}; refusing to rewrite shared cfg")
    save_root = SCRATCH_DF / "data" / "save"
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
        "fast_interval": 86400.0, "paused_interval": 86400.0,
        "slow_interval": 86400.0, "planner_interval": 86400.0,
        "planner_max_actions": 0, "planner_other_actions": 0,
    }, indent=2))
    env = dict(os.environ)
    env.pop("DFH_AGENT_TOKEN", None)
    env["PYTHONPATH"] = str(WT / "src")
    env["PYTHONUNBUFFERED"] = "1"
    daemon_fh = open(SCRATCH / "daemon.log", "wb")
    t_spawn = time.monotonic()
    dproc = subprocess.Popen(
        [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
         "--port", str(PORT), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
        cwd=str(WT), env=env, stdout=daemon_fh,
        stderr=subprocess.STDOUT, start_new_session=True)
    log(f"daemon pid {dproc.pid} on {PORT} (startup timing)")

    # Poll health fast; record first answer, phases,
    # one non-health answer while starting, and ready time.
    timeline: dict = {"daemon_pid": dproc.pid, "phases": []}
    first_health = None
    ready_at = None
    starting_status = None
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            code, body = http_get("/v1/health")
        except Exception:
            code, body = None, {}
        now = time.monotonic() - t_spawn
        if code == 200 and body.get("ok"):
            if first_health is None:
                first_health = now
                timeline["first_health_s"] = round(now, 2)
                timeline["first_health_body"] = {
                    k: body.get(k) for k in (
                        "ok", "ready", "starting", "startup_phase",
                        "startup_elapsed_s")}
                log(f"first health at {now:.2f}s: "
                    f"{timeline['first_health_body']}")
            phase = body.get("startup_phase")
            if phase and (not timeline["phases"]
                          or timeline["phases"][-1][1] != phase):
                timeline["phases"].append([round(now, 2), phase])
                log(f"phase {phase} at {now:.2f}s "
                    f"ready={body.get('ready')}")
            if body.get("starting") and starting_status is None:
                token = None
                tok_file = STATE_DIR / "token"
                if tok_file.exists():
                    token = tok_file.read_text().strip()
                scode, sbody = http_get("/v1/status", token)
                starting_status = {
                    "at_s": round(now, 2), "code": scode,
                    "body": {k: sbody.get(k) for k in (
                        "error", "code", "startup_phase",
                        "starting", "ready") if k in sbody},
                    "raw_keys": sorted(sbody)[:12]}
                log(f"non-health /v1/status while starting: "
                    f"{starting_status}")
            if body.get("ready") is True:
                ready_at = now
                timeline["ready_s"] = round(now, 2)
                timeline["ready_body"] = {
                    k: body.get(k) for k in (
                        "ok", "ready", "starting", "startup_phase",
                        "startup_elapsed_s")}
                break
        time.sleep(0.05)
    if ready_at is None:
        raise SystemExit("daemon never became ready")
    timeline["starting_status"] = starting_status
    log(f"daemon ready at {ready_at:.2f}s "
        f"(first health {first_health:.2f}s)")
    (SCRATCH / "bringup-timeline.json").write_text(
        json.dumps(timeline, indent=2))

    df_pids = pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress")
    if len(df_pids) != 1:
        raise SystemExit(f"expected 1 scratch DF pid, found {df_pids}")
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "r2-16-remainder",
         "--df-dir", str(SCRATCH_DF), "--state-dir", str(STATE_DIR),
         "--display", DISPLAY, "--http-port", str(PORT),
         "--df-port", str(DF_PORT), "--daemon-pid", str(dproc.pid),
         "--df-pid", str(df_pids[0]), "--xvfb-pid", str(xvfb.pid),
         "--out", str(STACK_JSON)],
        cwd=str(WT), capture_output=True, text=True, timeout=60)
    log(f"record rc={proc.returncode}: "
        f"{(proc.stdout + proc.stderr).strip()}")
    if proc.returncode != 0:
        raise SystemExit("record failed — unrecorded stack, abort")
    print(f"BRINGUP-OK display={DISPLAY} rpc={DF_PORT} daemon={PORT} "
          f"save={SAVE} date={st.get('date')} df_pid={df_pids[0]} "
          f"daemon_pid={dproc.pid} xvfb_pid={xvfb.pid} "
          f"first_health_s={timeline['first_health_s']} "
          f"ready_s={timeline['ready_s']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
