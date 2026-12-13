#!/usr/bin/env python3
"""Start the event-replay-contamination scratch stack (VM only).

Own scratch DF tree (copied from scratch/m2-embark/df), own
display :107, own RPC port 5010, own daemon HTTP 8795, own
state dir. Never the live stack (:99 / 5000 / 8766) and never
Mikey's machine (asleep). Restores the pristine clean base
region2-00125-04-01, loads it, verifies GUARD 1 (paused after
load), then starts the scratch daemon (loop paused, diary off)
and records the stack for teardown_scratch.py.

Usage (from the worktree):
  ~/workspace/df-agent-harness/.venv/bin/python \
    ~/workspace/df-agent-harness/scratch/event-replay-contamination/start_scratch.py
Code is imported from the WORKTREE (the fix under test); the
main repo .venv supplies pytest/protobuf.
"""

from __future__ import annotations

import json
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

SCRATCH = Path(
    "/home/hatch/workspace/urist-event-replay/scratch/event-replay-contamination")
SCRATCH_DF = SCRATCH / "df"
MAIN = Path("/home/hatch/workspace/df-agent-harness")
WORKTREE = Path(
    "/home/hatch/workspace/urist-event-replay")
PRISTINE = MAIN / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "region2-00125-04-01"
DISPLAY = ":127"
RPC_PORT = 5026
HTTP_PORT = 8810
STATE_DIR = SCRATCH / "state"
XVFB_LOG = SCRATCH / "xvfb.log"
DF_LOG = SCRATCH / "dfhack.log"

sys.path.insert(0, str(WORKTREE / "scripts"))
sys.path.insert(0, str(WORKTREE / "src"))

import reload_fort as rf  # noqa: E402
from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402


def _port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def _xvfb_pid() -> int | None:
    out = subprocess.run(["pgrep", "-f", f"Xvfb {DISPLAY}"],
                         capture_output=True, text=True)
    if out.returncode != 0:
        return None
    return int(out.stdout.split()[0])


def _df_pid() -> int | None:
    out = subprocess.run(["pgrep", "-x", "Dwarf_Fortress"],
                         capture_output=True, text=True)
    if out.returncode != 0:
        return None
    for pid in out.stdout.split():
        try:
            if Path(f"/proc/{pid}/cwd").resolve() == SCRATCH_DF.resolve():
                return int(pid)
        except OSError:
            continue
    return None


def main() -> int:
    for port, what in ((RPC_PORT, "RPC"), (HTTP_PORT, "HTTP")):
        if not _port_free(port):
            print(f"{what} port {port} NOT free", file=sys.stderr)
            return 1
    if not PRISTINE.is_dir():
        print(f"pristine save missing: {PRISTINE}", file=sys.stderr)
        return 1
    # Own RPC port, baked into this copy's tree only.
    cfg = SCRATCH_DF / "dfhack-config" / "remote-server.json"
    cfg.write_text(json.dumps({"allow_remote": False,
                               "port": RPC_PORT}, indent="\t") + "\n")
    save_dir = SCRATCH_DF / "data" / "save" / SAVE
    print("killing any scratch DF on this tree ...", flush=True)
    killed = rf.kill_df(SCRATCH_DF)
    print(f"scratch: killed DF pids {killed} in {SCRATCH_DF}", flush=True)
    time.sleep(2)
    print("restoring pristine save ...", flush=True)
    if save_dir.exists():
        shutil.rmtree(save_dir)
    shutil.copytree(PRISTINE, save_dir)
    if _xvfb_pid() is None:
        print(f"starting Xvfb {DISPLAY} ...", flush=True)
        log = open(XVFB_LOG, "ab")
        subprocess.Popen(["Xvfb", DISPLAY, "-screen", "0",
                          "1024x768x24"],
                         stdin=subprocess.DEVNULL, stdout=log,
                         stderr=subprocess.STDOUT, start_new_session=True)
        for _ in range(30):
            if _xvfb_pid() is not None:
                break
            time.sleep(0.5)
        else:
            print(f"Xvfb {DISPLAY} did not come up", file=sys.stderr)
            return 1
    else:
        print(f"Xvfb {DISPLAY} already running", flush=True)
    env = rf.launch_env()
    env["DISPLAY"] = DISPLAY
    env.pop("WAYLAND_DISPLAY", None)
    log = open(DF_LOG, "ab")

    def _detach() -> None:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    subprocess.Popen(["./dfhack"], cwd=SCRATCH_DF, env=env,
                     stdin=subprocess.DEVNULL, stdout=log,
                     stderr=subprocess.STDOUT, start_new_session=True,
                     preexec_fn=_detach)
    client = DFHackClient(port=RPC_PORT)
    for _ in range(60):
        try:
            client.run_lua("dfh_print('hi')")
            break
        except Exception:
            time.sleep(2)
    else:
        print("scratch RPC never came up", file=sys.stderr)
        return 1
    print("scratch RPC up; skipping intro ...", flush=True)
    time.sleep(5)
    rf.send_space(client)
    time.sleep(2)
    print(f"loading save {SAVE} ...", flush=True)
    client.run_command("load-save", SAVE)
    state = rf.wait_fort(client)
    st = state.get("status") or {}
    pop = st.get("population") or {}
    sk = state.get("stocks") or {}
    paused = st.get("paused")
    if not paused:
        print("GUARD 1 — came up UNPAUSED; pausing at once", flush=True)
        paused = actions.set_paused(client, True)
    paused_now = actions.get_paused(client)
    print(f"loaded: focus={st.get('focus')} date={st.get('date')} "
          f"paused={paused_now} citizens={pop.get('citizens')} "
          f"drink={sk.get('drink_units')} "
          f"food={sk.get('food_units')} wood={sk.get('wood_units')}",
          flush=True)
    print(f"GUARD 1 {'OK' if paused_now else 'FAILED'}", flush=True)
    if not paused_now:
        return 4
    # Scratch daemon (loop paused, diary off) against this DF.
    venv_py = str(MAIN / ".venv" / "bin" / "python")
    scratch_daemon = str(WORKTREE / "scripts" / "scratch_daemon.py")
    base = [venv_py, scratch_daemon, "--state-dir", str(STATE_DIR),
            "--df-dir", str(SCRATCH_DF), "--http-port", str(HTTP_PORT),
            "--df-port", str(RPC_PORT), "--display", DISPLAY]
    print("scratch daemon init ...", flush=True)
    r = subprocess.run(base + ["init"], capture_output=True, text=True)
    print(r.stdout, end="")
    print(r.stderr, end="", file=sys.stderr)
    if r.returncode != 0:
        return 1
    print("scratch daemon start ...", flush=True)
    r = subprocess.run(base + ["start"], capture_output=True, text=True)
    print(r.stdout, end="")
    print(r.stderr, end="", file=sys.stderr)
    if r.returncode != 0:
        return 1
    # Record the stack for teardown_scratch.py.
    daemon_pid = None
    pid_file = STATE_DIR / "daemon.pid"
    if pid_file.is_file():
        daemon_pid = int(pid_file.read_text().strip())
    df_pid = _df_pid()
    xvfb_pid = _xvfb_pid()
    if df_pid is None:
        print("no DF pid found for the scratch tree", file=sys.stderr)
        return 1
    if xvfb_pid is None:
        print(f"no Xvfb pid found for {DISPLAY}", file=sys.stderr)
        return 1
    record = [venv_py, str(WORKTREE / "scripts" / "teardown_scratch.py"),
              "record", "--track", "event-replay-contamination",
              "--df-dir", str(SCRATCH_DF), "--state-dir", str(STATE_DIR),
              "--display", DISPLAY, "--http-port", str(HTTP_PORT),
              "--df-port", str(RPC_PORT),
              "--df-pid", str(df_pid),
              "--xvfb-pid", str(xvfb_pid),
              "--out", str(SCRATCH / "stack.json")]
    if daemon_pid:
        record += ["--daemon-pid", str(daemon_pid)]
    print("recording stack ...", flush=True)
    r = subprocess.run(record, capture_output=True, text=True)
    print(r.stdout, end="")
    print(r.stderr, end="", file=sys.stderr)
    if r.returncode != 0:
        return 1
    print(f"STACK UP: display={DISPLAY} rpc={RPC_PORT} "
          f"http={HTTP_PORT} df_pid={df_pid} "
          f"xvfb_pid={xvfb_pid} daemon_pid={daemon_pid}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
