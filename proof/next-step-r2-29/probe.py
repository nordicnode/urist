#!/usr/bin/env python3
"""R2-29 live proof: checkpoint outside the DF save dir, mutate
the fort (advance + quicksave), restore, reload, state returns.

Scratch only: Xvfb :98 / RPC 5001 / daemon 8770 loop-paused,
save r229-clean copied from saves-clean. Main Zokunthob
(:99/5000/8766) never touched. Stack recorded for teardown.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/next-step")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "next-step-r2-29"
SCRATCH_DF = REPO / "scratch" / "m2-embark" / "df"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "r229-clean"
DISPLAY, DF_PORT, PORT = ":98", 5001, 8770
STATE_DIR = SCRATCH / "state"
CP_ROOT = SCRATCH / "checkpoints"
sys.path.insert(0, str(WT / "src"))


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def cli(*args) -> tuple[int, str]:
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "checkpoint.py"), *args],
        capture_output=True, text=True, timeout=300,
        env={**os.environ, "PYTHONPATH": str(WT / "src")})
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def main() -> int:
    results: dict = {}
    SCRATCH.mkdir(parents=True, exist_ok=True)
    for port in (PORT, DF_PORT):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                raise SystemExit(f"port {port} busy")
    if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
        raise SystemExit("X :98 exists")
    cfg = json.loads((SCRATCH_DF / "dfhack-config"
                      / "remote-server.json").read_text())
    assert cfg.get("port") == DF_PORT, cfg
    save_root = SCRATCH_DF / "data" / "save"
    dest = save_root / SAVE
    if dest.exists():
        shutil.rmtree(dest)
    for e in save_root.iterdir():
        if e.is_dir() and e.name.startswith(SAVE + "-"):
            shutil.rmtree(e)
    shutil.copytree(CLEAN, dest, symlinks=True)
    if CP_ROOT.exists():
        shutil.rmtree(CP_ROOT)
    log("pristine save copied")

    xvfb = subprocess.Popen(
        ["/usr/bin/Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
        stdout=open(SCRATCH / "xvfb.log", "ab"),
        stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(40):
        if Path("/tmp/.X11-unix/X98").exists():
            break
        time.sleep(0.25)
    from dfagent_harness import actions, deblibs
    from dfagent_harness.observe import collect
    from dfhack_rpc import DFHackClient
    env = dict(os.environ, DISPLAY=DISPLAY)
    ld = deblibs.deblibs_ld_library_path(REPO)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    subprocess.Popen(["./dfhack"], cwd=str(SCRATCH_DF), env=env,
                     stdout=open(SCRATCH / "scratch-df.log", "ab"),
                     stderr=subprocess.STDOUT,
                     start_new_session=True)
    c = None
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        cand = DFHackClient("127.0.0.1", DF_PORT, timeout=180.0)
        try:
            actions.get_paused(cand)
            c = cand
            break
        except Exception:
            cand.close()
            time.sleep(2.0)
    assert c is not None, "RPC never came up"

    def load_and_read():
        c.run_command("load-save", SAVE, timeout=180.0)
        return read_state()

    def read_state():
        deadline = time.monotonic() + 300
        st, stocks = {}, {}
        while time.monotonic() < deadline:
            try:
                doc = collect(c, sections=("status", "stocks")) or {}
                st = doc.get("status") or {}
                stocks = doc.get("stocks") or {}
            except Exception:
                st = {}
            if str(st.get("focus") or "").startswith("dwarfmode"):
                break
            time.sleep(1.5)
        clock = c.run_lua(
            "print(df.global.cur_year, df.global.cur_year_tick)")
        year, tick = clock.split()[:2]
        return {"focus": st.get("focus"), "date": st.get("date"),
                "citizens": (st.get("population") or {}).get(
                    "citizens"),
                "drink": stocks.get("drink_units"),
                "year": int(year), "tick": int(tick),
                "paused": actions.get_paused(c)}

    state_a = load_and_read()
    results["state_a"] = state_a
    log(f"A {state_a}")
    assert state_a["paused"] is True

    # Daemon loop-paused (stack convention; checkpoint is CLI).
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
        "planner_max_actions": 0, "planner_other_actions": 0}))
    denv = {k: v for k, v in os.environ.items()
            if k != "DFH_AGENT_TOKEN"}
    denv["PYTHONPATH"] = str(WT / "src")
    daemon = subprocess.Popen(
        [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
         "--port", str(PORT), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
        cwd=str(WT), env=denv,
        stdout=open(SCRATCH / "daemon.log", "wb"),
        stderr=subprocess.STDOUT, start_new_session=True)
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{PORT}/v1/health",
                    timeout=5) as r:
                if json.loads(r.read()).get("ready"):
                    break
        except Exception:
            pass
        time.sleep(1.0)
    else:
        raise SystemExit("daemon never ready")
    df_pids = [int(e.name) for e in Path("/proc").iterdir()
               if e.name.isdigit()
               and (e / "comm").read_text().strip()
               == "Dwarf_Fortress"
               and os.readlink(e / "cwd") == str(SCRATCH_DF)]
    assert len(df_pids) == 1, df_pids
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "next-step",
         "--df-dir", str(SCRATCH_DF), "--state-dir", str(STATE_DIR),
         "--display", DISPLAY, "--http-port", str(PORT),
         "--df-port", str(DF_PORT), "--daemon-pid", str(daemon.pid),
         "--df-pid", str(df_pids[0]), "--xvfb-pid", str(xvfb.pid),
         "--out", str(SCRATCH / "stack.json")],
        capture_output=True, text=True, timeout=60)
    log(f"record rc={proc.returncode} {proc.stdout}{proc.stderr}")
    assert proc.returncode == 0

    # 1. Create checkpoint OUTSIDE the save tree; negatives first.
    rc, out = cli("create", "--save-dir", str(dest),
                  "--root", str(save_root / "checkpoints"),
                  "--name", "inside")
    results["inside_root_refused"] = {"rc": rc, "out": out}
    assert rc == 2 and "outside" in out, out
    rc, out = cli("create", "--save-dir", str(dest),
                  "--root", str(CP_ROOT), "--name", "clean-base",
                  "--note", "r2-29 live proof")
    results["create"] = {"rc": rc, "out": json.loads(out)}
    assert rc == 0, out
    rc, out = cli("verify", "--checkpoint",
                  str(CP_ROOT / "clean-base"))
    results["verify"] = {"rc": rc, "out": json.loads(out)}
    assert rc == 0
    rc, out = cli("list", "--root", str(CP_ROOT))
    results["list"] = json.loads(out)
    assert rc == 0 and results["list"][0]["ok"] is True
    world_a = sha(dest / "world.sav")
    results["world_sha_a"] = world_a
    assert sha(CP_ROOT / "clean-base" / "save" / "world.sav") \
        == world_a
    log(f"checkpoint created {results['create']['out']}")

    # 2. Mutate: advance ~600 ticks, quicksave over the save.
    actions.set_paused(c, False)
    deadline = time.monotonic() + 300
    tick = state_a["tick"]
    while time.monotonic() < deadline and tick < state_a["tick"] + 600:
        time.sleep(2.0)
        tick = int(c.run_lua(
            "print(df.global.cur_year_tick)").split()[0])
    actions.set_paused(c, True)
    c.run_command("quicksave", timeout=180.0)
    time.sleep(3.0)
    state_b = read_state()  # in-memory; disk hash below
    results["state_b_after_advance_quicksave_reload"] = state_b
    world_b = sha(dest / "world.sav")
    results["world_sha_b"] = world_b
    log(f"B {state_b} world_changed={world_b != world_a}")
    assert state_b["tick"] > state_a["tick"], state_b
    assert world_b != world_a

    # 3. Corrupt-checkpoint restore refused, dest untouched.
    rc, out = cli("create", "--save-dir", str(dest),
                  "--root", str(CP_ROOT), "--name", "mutated")
    assert rc == 0, out
    victim = CP_ROOT / "mutated" / "save" / "world.sav"
    victim.write_bytes(victim.read_bytes() + b"x")
    rc, out = cli("restore", "--checkpoint",
                  str(CP_ROOT / "mutated"), "--dest", str(dest),
                  "--overwrite")
    results["corrupt_restore_refused"] = {"rc": rc, "out": out}
    assert rc == 2 and sha(dest / "world.sav") == world_b, out

    # 4. Stop the daemon BEFORE restoring: its shutdown
    # quicksave would write the mutated in-memory fort over
    # the restored files. Then restore + reload.
    daemon.terminate()
    daemon.wait(timeout=60)
    rc, out = cli("restore", "--checkpoint",
                  str(CP_ROOT / "clean-base"), "--dest", str(dest),
                  "--overwrite")
    results["restore"] = {"rc": rc, "out": json.loads(out)}
    assert rc == 0, out
    assert sha(dest / "world.sav") == world_a
    # Reload the restored save: load-save only works from the
    # title screen, so reload_fort kills/relaunches scratch DF.
    c.close()
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "reload_fort.py"),
         SAVE, "--exact", "--df-port", str(DF_PORT),
         "--df-dir", str(SCRATCH_DF), "--display", DISPLAY],
        capture_output=True, text=True, timeout=600,
        env={**os.environ, "PYTHONPATH": str(WT / "src"),
             "LD_LIBRARY_PATH": deblibs.deblibs_ld_library_path(
                 REPO) or "",
             "SDL_VIDEODRIVER": "x11"})
    results["reload_fort"] = {"rc": proc.returncode,
                              "tail": (proc.stdout
                                       + proc.stderr)[-500:]}
    log(f"reload_fort rc={proc.returncode}")
    assert proc.returncode == 0, results["reload_fort"]
    c = DFHackClient("127.0.0.1", DF_PORT, timeout=180.0)
    state_c = read_state()
    results["state_c_after_restore_reload"] = state_c
    log(f"C {state_c}")
    for key in ("date", "citizens", "drink", "year", "tick"):
        assert state_c[key] == state_a[key], (key, state_a, state_c)
    results["verdict"] = "PASS"
    (SCRATCH / "results.json").write_text(
        json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))
    print("PROBE-PASS")
    c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
