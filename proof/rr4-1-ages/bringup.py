#!/usr/bin/env python
"""Bring up the rr4-1-ages scratch stack (VM only).

Own stack only: Xvfb :176 / DFHack RPC 5076 / daemon HTTP 8876,
DF dir = own copy under scratch/rr4-1/df (saves excluded,
remote-server.json port 5076), save = copy of the
barrel-throughput scratch brew-warn-base (live-save copy, the
thr-b-live-obs fort: Craftsdwarfs #10, Carpenters #3). The
daemon itself is started by live_proof.py (it owns the restart
legs); this script loads the fort paused, writes the daemon
config + seeded journal, and records the stack (daemon pid
re-recorded by live_proof.py once the daemon is up). Main fort
(:99/5000/8766) never touched.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "rr4-1"
SCRATCH_DF = SCRATCH / "df"
CLEAN = (REPO / "scratch" / "barrel-throughput" / "df"
         / "data" / "save" / "brew-warn-base")
SAVE = "brew-warn-base"
DISPLAY = ":176"
DF_PORT = 5076
PORT = 8876
STATE_DIR = SCRATCH / "state"
STACK_JSON = SCRATCH / "stack.json"

sys.path.insert(0, str(REPO / "src"))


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


def main() -> int:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    for port in (PORT, DF_PORT):
        if not port_free(port):
            raise SystemExit(f"port {port} busy — another stack")
    if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
        raise SystemExit(f"X socket {DISPLAY} exists")
    if pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress"):
        raise SystemExit("scratch DF already running")
    if not SCRATCH_DF.exists():
        src = REPO / "scratch" / "m2-embark" / "df"
        shutil.copytree(
            src, SCRATCH_DF, symlinks=True,
            ignore=shutil.ignore_patterns("save", "*.bmp"))
        (SCRATCH_DF / "data" / "save").mkdir(parents=True)
        cfg_path = (SCRATCH_DF / "dfhack-config"
                    / "remote-server.json")
        cfg0 = json.loads(cfg_path.read_text())
        cfg0["port"] = DF_PORT
        cfg_path.write_text(json.dumps(cfg0))
        log(f"scratch DF copied to {SCRATCH_DF}")
    cfg = json.loads((SCRATCH_DF / "dfhack-config"
                      / "remote-server.json").read_text())
    if cfg.get("port") != DF_PORT:
        raise SystemExit("remote-server.json port mismatch")
    save_root = SCRATCH_DF / "data" / "save"
    dest = save_root / SAVE
    if dest.exists():
        shutil.rmtree(dest)
    for entry in save_root.iterdir():
        if entry.is_dir() and entry.name.startswith(SAVE + "-"):
            shutil.rmtree(entry)
    shutil.copytree(CLEAN, dest, symlinks=True)
    log(f"pristine save restored: {SAVE}")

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
    env.setdefault("SDL_VIDEODRIVER", "x11")
    ld = deblibs.deblibs_ld_library_path(REPO)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    df_fh = open(SCRATCH / "scratch-df.log", "ab")
    dfwrap = subprocess.Popen(
        ["./dfhack"], cwd=str(SCRATCH_DF), env=env,
        stdout=df_fh, stderr=subprocess.STDOUT,
        start_new_session=True)
    log(f"scratch DF wrapper pid {dfwrap.pid}")

    from dfhack_rpc import DFHackClient
    from dfagent_harness import actions
    from dfagent_harness.clock import absolute_tick_from_state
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
        raise SystemExit("fort never reached dwarfmode")
    paused = actions.get_paused(c)
    now = absolute_tick_from_state({"status": st})
    log(f"loaded focus={st.get('focus')} date={st.get('date')} "
        f"year={st.get('year')} year_tick={st.get('year_tick')} "
        f"abs={now} paused={paused}")
    if paused is not True:
        raise SystemExit("game not paused after load")
    c.close()
    (SCRATCH / "fort-clock.json").write_text(json.dumps(
        {"year": st.get("year"), "year_tick": st.get("year_tick"),
         "abs_tick": now, "date": st.get("date")}))

    # Daemon config: external decider (proof submits decisions),
    # loop paused until the proof resumes it, slow pollers and
    # no diary/quicksave/checkpoint churn (CPU discipline).
    (STATE_DIR / "config.json").write_text(json.dumps({
        "http_port": PORT, "df_port": DF_PORT,
        "display": DISPLAY, "df_dir": str(SCRATCH_DF),
        "decider": "external", "diary_enabled": False,
        "diary_writer": "external", "loop_paused": True,
        "planner_interval": 60.0, "advance_target_ticks": 0,
        "advance_max_seconds": 5.0, "fast_interval": 30.0,
        "slow_interval": 300.0, "paused_interval": 30.0,
        "quicksave_interval": 86400.0,
        "reflection_interval_s": 86400.0, "backoff_s": 0.0,
        "live_checkpoint_keep": 0}, indent=1))
    log("daemon config written")

    df_pids = pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress")
    if len(df_pids) != 1:
        raise SystemExit(f"expected 1 scratch DF pid, {df_pids}")
    proc = subprocess.run(
        [str(VENV), str(REPO / "scripts" / "teardown_scratch.py"),
         "record", "--track", "rr4-1-ages",
         "--df-dir", str(SCRATCH_DF), "--state-dir", str(STATE_DIR),
         "--display", DISPLAY, "--http-port", str(PORT),
         "--df-port", str(DF_PORT),
         "--df-pid", str(df_pids[0]), "--xvfb-pid", str(xvfb.pid),
         "--out", str(STACK_JSON)],
        cwd=str(REPO), capture_output=True, text=True, timeout=60)
    log(f"record rc={proc.returncode}: "
        f"{(proc.stdout + proc.stderr).strip()}")
    if proc.returncode != 0:
        raise SystemExit("record failed — unrecorded stack, abort")
    print(f"BRINGUP-OK display={DISPLAY} rpc={DF_PORT} "
          f"http={PORT} save={SAVE} date={st.get('date')} "
          f"df_pid={df_pids[0]} xvfb_pid={xvfb.pid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
