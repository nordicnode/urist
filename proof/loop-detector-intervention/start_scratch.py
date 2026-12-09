#!/usr/bin/env python3
"""Start the scratch stack for loop-detector-intervention.

Own DF copy under scratch/loop-detector-intervention/df (rsync of the
main checkout's DF tree minus saves, clean base
region2-00125-04-01 copied in, remote-server.json port 5034),
Xvfb :135, DFHack RPC 5034, daemon HTTP 8810 with its own state
dir (loop running, diary off, decider external,
planner_interval 5s, backoff_s 1s (proof-only compression of
the 180s production backoff so six failures fit the run)). Records the stack with
teardown_scratch.py. Never touches live S2 or Mikey's machine.

Run from the worktree with the main checkout venv python.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent.parent
MAIN = WORKTREE.parent.parent / "df-agent-harness"
SCRATCH = WORKTREE / "scratch" / "loop-detector-intervention"
DF_DIR = SCRATCH / "df"
STATE = SCRATCH / os.environ.get("SCRATCH_STATE", "state")
DISPLAY = ":135"
RPC_PORT = 5034
HTTP_PORT = 8810
SAVE = os.environ.get("SCRATCH_SAVE", "region2-00125-04-01")
PY = MAIN / ".venv" / "bin" / "python"

sys.path.insert(0, str(WORKTREE / "scripts"))
sys.path.insert(0, str(WORKTREE / "src"))


def sh(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run(cmd, check=True, **kw)


def main() -> int:
    import reload_fort as rf
    from dfagent_harness import actions
    from dfagent_harness.observe import DFHackClient

    SCRATCH.mkdir(parents=True, exist_ok=True)
    STATE.mkdir(parents=True, exist_ok=True)
    if not DF_DIR.exists():
        src = MAIN / "third_party" / "df_47_05"
        sh(["rsync", "-a", "--exclude", "data/save/*",
            "--exclude", "dfh-events.jsonl*",
            f"{src}/", f"{DF_DIR}/"])
        clean = MAIN / "saves-clean" / "region2-00125-04-01-clean"
        dest = DF_DIR / "data" / "save" / SAVE
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(clean, dest)
        (DF_DIR / "dfhack-config" / "remote-server.json").write_text(
            json.dumps({"allow_remote": False, "port": RPC_PORT}))
    print(f"df tree ready: {DF_DIR}", flush=True)

    # Xvfb :135
    xvfb_pid = None
    if not Path("/tmp/.X11-unix/X135").exists():
        log = open(SCRATCH / "xvfb.log", "ab")
        proc = subprocess.Popen(
            ["Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
            stdin=subprocess.DEVNULL, stdout=log,
            stderr=subprocess.STDOUT, start_new_session=True)
        xvfb_pid = proc.pid
        for _ in range(30):
            if Path("/tmp/.X11-unix/X135").exists():
                break
            time.sleep(0.5)
    print(f"xvfb pid={xvfb_pid}", flush=True)

    # DF
    env = rf.launch_env()
    env["DISPLAY"] = DISPLAY
    if not env.get("LD_LIBRARY_PATH"):
        from dfagent_harness import deblibs as _dl
        ld = _dl.deblibs_ld_library_path(MAIN)
        if ld:
            env["LD_LIBRARY_PATH"] = ld
    log = open(SCRATCH / "df.log", "ab")

    def _detach() -> None:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    df_proc = subprocess.Popen(
        ["./dfhack"], cwd=DF_DIR, env=env,
        stdin=subprocess.DEVNULL, stdout=log,
        stderr=subprocess.STDOUT, start_new_session=True,
        preexec_fn=_detach)
    print(f"df launcher pid={df_proc.pid}", flush=True)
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
    print("scratch RPC up; skipping intro", flush=True)
    time.sleep(5)
    rf.send_space(client)
    time.sleep(2)
    print(f"loading save {SAVE}", flush=True)
    client.run_command("load-save", SAVE)
    state = rf.wait_fort(client)
    st = state.get("status") or {}
    pop = st.get("population") or {}
    sk = state.get("stocks") or {}
    if not st.get("paused"):
        actions.set_paused(client, True)
    paused_now = actions.get_paused(client)
    # Real DF pid by cwd (launcher may exec/wrap).
    df_pid = None
    for pid in rf._df_pids():
        if rf._pid_cwd(pid) == DF_DIR.resolve():
            df_pid = pid
    print(f"loaded: focus={st.get('focus')} date={st.get('date')} "
          f"tick={st.get('tick')} paused={paused_now} "
          f"citizens={pop.get('citizens')} "
          f"drink={sk.get('drink_units')} df_pid={df_pid}",
          flush=True)
    if not paused_now or df_pid is None:
        return 4

    # Daemon config: own state dir, loop running, diary off,
    # decider external, compressed planner/backoff intervals.
    config = {
        "http_host": "127.0.0.1", "http_port": HTTP_PORT,
        "df_host": "127.0.0.1", "df_port": RPC_PORT,
        "display": DISPLAY, "df_dir": str(DF_DIR),
        "allow_raw_actions": False, "no_auth": False,
        "loop_paused": False, "fast_interval": 6.0,
        "paused_interval": 10.0, "slow_interval": 60.0,
        "planner_interval": 5.0, "planner_max_actions": 2,
        "planner_other_actions": 1, "dialog_advance": True,
        "diary_enabled": False, "diary_writer": "llm",
        "decider": "external", "backoff_s": 1.0,
        "quicksave_interval": 1800.0,
    }
    (STATE / "config.json").write_text(json.dumps(config, indent=2))

    # Record stack (daemon pid added by re-record once healthy).
    record = [str(PY), str(WORKTREE / "scripts"
                           / "teardown_scratch.py"), "record",
              "--track", "loop-detector-intervention",
              "--df-dir", str(DF_DIR), "--state-dir", str(STATE),
              "--display", DISPLAY, "--http-port", str(HTTP_PORT),
              "--df-port", str(RPC_PORT),
              "--df-pid", str(df_pid),
              "--out", str(SCRATCH / "stack.json")]
    if xvfb_pid:
        record += ["--xvfb-pid", str(xvfb_pid)]
    sh(record)

    sh([str(PY), str(WORKTREE / "scripts" / "dfh.py"), "start",
        "--port", str(HTTP_PORT), "--df-port", str(RPC_PORT),
        "--display", DISPLAY, "--state-dir", str(STATE)])
    daemon_pid = int((STATE / "daemon.pid").read_text().strip())
    print(f"daemon pid={daemon_pid}", flush=True)
    sh(record + ["--daemon-pid", str(daemon_pid)])
    print((SCRATCH / "stack.json").read_text(), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
