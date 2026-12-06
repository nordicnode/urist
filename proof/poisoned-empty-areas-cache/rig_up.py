"""Bring up the poisoned-empty-areas-cache scratch rig.

Own rig only — never the live fort/daemon:
  display :107, DFHack RPC 5007, daemon HTTP 8779,
  DF copy /home/mikey/urist/scratch/poisoned-empty-areas-cache/df,
  pristine save gen2-region7-00332-0-00337-04-08 (337-04-08).

Usage:
  .venv/bin/python proof/poisoned-empty-areas-cache/rig_up.py \
      <code-dir> <state-dir> [--load-first]

<code-dir> is the code under test: the base-code copy (BEFORE) or
this worktree (AFTER / control). <state-dir> is per arm, created
fresh here. Steps: copy DF install (once) -> reset pristine save
-> Xvfb :107 -> launch ./dfhack -> wait RPC -> pre-seed
config.json with loop_paused=true -> start daemon from <code-dir>
-> load pristine save -> verify -> confirm loop paused.

The poisoning shape is the default order: the daemon starts
BEFORE the fort loads (its start-time warm runs against a title
screen). --load-first inverts it for the control arm: the fort
loads first, then the daemon starts against a loaded fort.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

CODE_DIR = Path(sys.argv[1])
STATE_DIR = Path(sys.argv[2])
LOAD_FIRST = "--load-first" in sys.argv[1:]
DF_DIR = Path("/home/mikey/urist/scratch/poisoned-empty-areas-cache/df")
SRC_DF = Path("/home/mikey/urist/scratch/snapshot-affordance-layer/df")
PRISTINE = Path("/home/mikey/urist/scratch/snapshot-affordance-layer/"
                "pristine-save/gen2-region7-00332-0-00337-04-08")
SAVE = "gen2-region7-00332-0-00337-04-08"
DISPLAY = ":107"
RPC_PORT = 5007
HTTP_PORT = 8779
PROOF = Path("/home/mikey/urist-worktrees/poisoned-empty-areas-cache/"
             "proof/poisoned-empty-areas-cache")

sys.path.insert(0, str(CODE_DIR / "src"))


def log(msg):
    print(f"rig_up: {msg}", flush=True)


def df_pids():
    """PIDs of Dwarf_Fortress processes whose cwd is our DF dir."""
    out = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            if Path(f"/proc/{pid}/cwd").resolve() != DF_DIR:
                continue
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
            if b"Dwarf_Fortress" in cmd:
                out.append(int(pid))
        except OSError:
            continue
    return out


def xvfb_running():
    return Path("/tmp/.X11-unix/X107").exists()


def http_get(path, timeout=10):
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{HTTP_PORT}{path}",
                timeout=timeout) as resp:
            return resp.status, resp.read()
    except Exception as exc:  # noqa: BLE001 - not up yet
        return None, str(exc).encode()


def run_py(script, *args):
    subprocess.run(
        [str(CODE_DIR / ".venv/bin/python"), str(script), *args],
        check=True)


def load_and_verify():
    run_py(PROOF / "load_pristine.py", str(CODE_DIR / "src"),
           str(RPC_PORT))
    run_py(PROOF / "verify_pristine.py", str(CODE_DIR / "src"),
           str(RPC_PORT))


def main():
    # 1. DF install copy (once) + pristine save reset (every arm).
    if not DF_DIR.is_dir():
        DF_DIR.parent.mkdir(parents=True, exist_ok=True)
        log(f"copying DF install {SRC_DF} -> {DF_DIR} (1.1G, a few min)")
        subprocess.run(["cp", "-r", str(SRC_DF), str(DF_DIR)],
                       check=True)
        log("copy done")
        rs = DF_DIR / "dfhack-config/remote-server.json"
        data = json.loads(rs.read_text())
        data["port"] = RPC_PORT
        rs.write_text(json.dumps(data, indent=2))
        log(f"remote-server.json port -> {RPC_PORT}")
    else:
        log("DF dir already present, skipping copy")
    save_dir = DF_DIR / "data/save"
    for child in save_dir.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()
    subprocess.run(["cp", "-r", str(PRISTINE),
                    str(save_dir / SAVE)], check=True)
    log(f"pristine save {SAVE} (re)installed")

    # 2. Xvfb :107.
    if not xvfb_running():
        log("starting Xvfb :107")
        subprocess.Popen(["Xvfb", ":107", "-screen", "0", "1024x768x24"],
                         stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL,
                         start_new_session=True)
        for _ in range(20):
            if xvfb_running():
                break
            time.sleep(0.5)
        log("Xvfb up" if xvfb_running() else "Xvfb FAILED to appear")
        if not xvfb_running():
            return 1
    else:
        log("Xvfb :107 already running")

    # 3. DF.
    pids = df_pids()
    if not pids:
        log("launching ./dfhack")
        from dfagent_harness import deblibs as _deblibs
        env = dict(os.environ)
        env["DISPLAY"] = DISPLAY
        env["TERM"] = "xterm"
        ld = _deblibs.deblibs_ld_library_path(CODE_DIR)
        if ld:
            env["LD_LIBRARY_PATH"] = ld
        (CODE_DIR / "logs").mkdir(parents=True, exist_ok=True)
        logf = open(CODE_DIR / "logs/dfhack-scratch-peac.log", "ab")

        def _detach():
            signal.signal(signal.SIGHUP, signal.SIG_IGN)

        subprocess.Popen(["./dfhack"], cwd=DF_DIR, env=env,
                         stdin=subprocess.DEVNULL,
                         stdout=logf, stderr=subprocess.STDOUT,
                         start_new_session=True, preexec_fn=_detach)
        log("DF launched, waiting for RPC 5007")
    else:
        log(f"DF already running in {DF_DIR}: pids {pids}")

    from dfhack_rpc import DFHackClient
    deadline = time.time() + 180
    while time.time() < deadline:
        try:
            client = DFHackClient("127.0.0.1", RPC_PORT, timeout=10.0)
            out = client.run_command(
                "lua", 'print("PROBE-OK df="..dfhack.getDFVersion()'
                '.." dfhack="..dfhack.getDFHackVersion())')
            log(f"RPC up: {str(out).strip()[:120]}")
            break
        except Exception:  # noqa: BLE001 - DF still starting
            time.sleep(5)
    else:
        log("RPC 5007 did not come up in 180s")
        return 1

    if LOAD_FIRST:
        log("control arm: loading pristine BEFORE daemon start")
        load_and_verify()

    # 4. Daemon (from the code dir). Pre-seed loop_paused=true so
    # no planner tick can warm anything before we resume.
    status, _ = http_get("/v1/health")
    if status != 200:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        cfg_path = STATE_DIR / "config.json"
        cfg = {}
        if cfg_path.is_file():
            try:
                cfg = json.loads(cfg_path.read_text())
            except ValueError:
                cfg = {}
        cfg.update({
            "http_port": HTTP_PORT,
            "df_port": RPC_PORT,
            "display": DISPLAY,
            "df_dir": str(DF_DIR),
            "loop_paused": True,
        })
        cfg_path.write_text(json.dumps(cfg, indent=2))
        log("pre-seeded config.json with loop_paused=true")
        log(f"starting daemon from {CODE_DIR}")
        subprocess.run(
            [str(CODE_DIR / ".venv/bin/python"), "scripts/dfh.py",
             "start", "--port", str(HTTP_PORT), "--df-port",
             str(RPC_PORT), "--display", DISPLAY,
             "--state-dir", str(STATE_DIR)],
            cwd=CODE_DIR, check=True)
        deadline = time.time() + 120
        while time.time() < deadline:
            status, _ = http_get("/v1/health")
            if status == 200:
                break
            time.sleep(5)
        log(f"daemon health: {status}")
        if status != 200:
            return 1
    else:
        log("daemon already up on 8779")

    if not LOAD_FIRST:
        log("poisoning shape: loading pristine AFTER daemon start")
        load_and_verify()

    # 5. Confirm loop paused.
    token = (STATE_DIR / "token").read_text().strip()
    req = urllib.request.Request(
        f"http://127.0.0.1:{HTTP_PORT}/v1/control/daemon/pause",
        method="POST", data=b"",
        headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        log(f"POST pause -> {resp.status} {resp.read().decode()[:200]}")
    status, body = http_get("/v1/control/daemon")
    log(f"daemon control: {body[:300].decode(errors='replace')}")
    log(f"RIG UP: display :107 rpc 5007 http 8779 code {CODE_DIR} "
        f"state {STATE_DIR} save {SAVE} load_first={LOAD_FIRST}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
