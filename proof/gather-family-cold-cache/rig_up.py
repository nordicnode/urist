"""Bring up the gather-family-cold-cache scratch rig (idempotent).

Own rig only — never the live fort/daemon:
  display :104, DFHack RPC 5004, daemon HTTP 8776,
  state dir ~/.config/df-agent-harness-scratch-gfcc,
  DF copy /home/mikey/urist/scratch/gather-family-cold-cache/df,
  pristine save gen2-region7-00332-0-00337-04-08 (337-04-08).

Steps: copy DF install (once) -> set RPC port 5004 -> pristine save
-> Xvfb :104 -> launch ./dfhack -> wait RPC -> pre-seed config.json
with loop_paused=true (so no planner tick ever warms the gather
cache) -> start daemon from this worktree -> load pristine save ->
verify -> confirm loop paused. The snapshot check is separate
(snap_check.py) so BEFORE/AFTER runs share this bring-up.

Usage: .venv/bin/python proof/gather-family-cold-cache/rig_up.py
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

WORKTREE = Path("/home/mikey/urist-worktrees/gather-family-cold-cache")
DF_DIR = Path("/home/mikey/urist/scratch/gather-family-cold-cache/df")
SRC_DF = Path("/home/mikey/urist/scratch/snapshot-affordance-layer/df")
PRISTINE = Path("/home/mikey/urist/scratch/snapshot-affordance-layer/"
                "pristine-save/gen2-region7-00332-0-00337-04-08")
SAVE = "gen2-region7-00332-0-00337-04-08"
DISPLAY = ":104"
RPC_PORT = 5004
HTTP_PORT = 8776
STATE_DIR = Path.home() / ".config/df-agent-harness-scratch-gfcc"

sys.path.insert(0, str(WORKTREE / "src"))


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
    return Path("/tmp/.X11-unix/X104").exists()


def http_get(path, timeout=10):
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{HTTP_PORT}{path}",
                timeout=timeout) as resp:
            return resp.status, resp.read()
    except Exception as exc:  # noqa: BLE001 - not up yet
        return None, str(exc).encode()


def main():
    # 1. DF install copy (once).
    if not DF_DIR.is_dir():
        DF_DIR.parent.mkdir(parents=True, exist_ok=True)
        log(f"copying DF install {SRC_DF} -> {DF_DIR} (1.1G, a few min)")
        subprocess.run(["cp", "-r", str(SRC_DF), str(DF_DIR)],
                       check=True)
        log("copy done")
        # RPC port for this rig.
        rs = DF_DIR / "dfhack-config/remote-server.json"
        data = json.loads(rs.read_text())
        data["port"] = RPC_PORT
        rs.write_text(json.dumps(data, indent=2))
        log(f"remote-server.json port -> {RPC_PORT}")
        # Saves: drop the copied working saves, pristine only.
        save_dir = DF_DIR / "data/save"
        for child in save_dir.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
        subprocess.run(["cp", "-r", str(PRISTINE),
                        str(save_dir / SAVE)], check=True)
        log(f"pristine save {SAVE} installed")
    else:
        log("DF dir already present, skipping copy")

    # 2. Xvfb :104.
    if not xvfb_running():
        log("starting Xvfb :104")
        subprocess.Popen(["Xvfb", ":104", "-screen", "0", "1024x768x24"],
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
        log("Xvfb :104 already running")

    # 3. DF.
    pids = df_pids()
    if not pids:
        log("launching ./dfhack")
        from dfagent_harness import deblibs as _deblibs
        env = dict(os.environ)
        env["DISPLAY"] = DISPLAY
        env["TERM"] = "xterm"
        ld = _deblibs.deblibs_ld_library_path(WORKTREE)
        if ld:
            env["LD_LIBRARY_PATH"] = ld
        (WORKTREE / "logs").mkdir(parents=True, exist_ok=True)
        logf = open(WORKTREE / "logs/dfhack-scratch-gfcc.log", "ab")

        def _detach():
            signal.signal(signal.SIGHUP, signal.SIG_IGN)

        subprocess.Popen(["./dfhack"], cwd=DF_DIR, env=env,
                         stdin=subprocess.DEVNULL,
                         stdout=logf, stderr=subprocess.STDOUT,
                         start_new_session=True, preexec_fn=_detach)
        log("DF launched, waiting for RPC 5004")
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
        except Exception as exc:  # noqa: BLE001 - DF still starting
            time.sleep(5)
    else:
        log("RPC 5004 did not come up in 180s")
        return 1

    # 4. Daemon (from this worktree). Pre-seed loop_paused=true so
    # no planner tick can warm the gather cache before we pause.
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
        log("starting daemon from worktree")
        subprocess.run(
            [str(WORKTREE / ".venv/bin/python"), "scripts/dfh.py",
             "start", "--port", str(HTTP_PORT), "--df-port",
             str(RPC_PORT), "--display", DISPLAY,
             "--state-dir", str(STATE_DIR)],
            cwd=WORKTREE, check=True)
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
        log("daemon already up on 8776")

    # 5. Load + verify pristine save.
    proof = WORKTREE / "proof/gather-family-cold-cache"
    subprocess.run(
        [str(WORKTREE / ".venv/bin/python"),
         str(proof / "load_pristine.py"), str(WORKTREE / "src"),
         str(RPC_PORT)], check=True)
    subprocess.run(
        [str(WORKTREE / ".venv/bin/python"),
         str(proof / "verify_pristine.py"), str(WORKTREE / "src"),
         str(RPC_PORT)], check=True)

    # 6. Confirm loop paused (pre-seeded; the pause endpoint is
    # the belt-and-braces re-assert).
    token = (STATE_DIR / "token").read_text().strip()
    req = urllib.request.Request(
        f"http://127.0.0.1:{HTTP_PORT}/v1/control/daemon/pause",
        method="POST", data=b"",
        headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        log(f"POST pause -> {resp.status} {resp.read().decode()[:200]}")
    status, body = http_get("/v1/control/daemon")
    log(f"daemon control: {body[:300].decode(errors='replace')}")
    log("RIG UP: display :104 rpc 5004 http 8776 "
        f"state {STATE_DIR} save {SAVE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
