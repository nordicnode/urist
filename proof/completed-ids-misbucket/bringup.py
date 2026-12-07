#!/usr/bin/env python
"""Bring up / tear down the completed-ids-misbucket scratch stack.

Own stack only, never the live S2 fort/daemon (on Mikey's machine,
RPC 5000 / port 8766) and never any other track's stack.

  DF copy   ~/workspace/df-agent-harness/scratch/
            completed-ids-misbucket/df (copy of the main DF,
            remote-server.json port 5015, Xvfb :115)
  Save      region2-00125-04-01, restored pristine from
            saves-clean/region2-00125-04-01-clean
  Daemon    this worktree's scripts/dfh.py, port 8800, --df-port
            5015, --display :115, state dir
            ~/workspace/df-agent-harness/scratch/
            completed-ids-misbucket/state. loop_paused TRUE (the
            proof drives every job itself; the planner must not
            queue anything), diary off, production intervals.
  Stack     recorded with scripts/teardown_scratch.py record
            at startup (stack.json in the scratch dir); torn
            down with teardown at the end.

Usage: <main venv python> bringup.py [--stop] [--no-restore]
  default = bring up (reuses the DF copy, restores the pristine
            save, restarts Xvfb/DF/daemon for this stack)
  --stop  = stop only this stack's processes (daemon by pid file,
            DF by cwd, Xvfb :115), leave the DF copy + save.
  --no-restore = bring up without restoring the pristine save
            (reuse whatever save is in the DF copy — used for the
            post-fix re-run only when the save is already pristine;
            default restores).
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
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/completed-ids-misbucket")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "completed-ids-misbucket"
SCRATCH_DF = SCRATCH / "df"
MAIN_DF = REPO / "third_party" / "df_47_05"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "region2-00125-04-01"
DISPLAY = ":116"
DF_PORT = 5016
PORT = 8801
STATE_DIR = SCRATCH / "state"
PROOF_DIR = WT / "proof" / "completed-ids-misbucket"
STACK_JSON = SCRATCH / "stack.json"

sys.path.insert(0, str(WT / "src"))


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def port_free(port: int) -> bool:
    # Connect-based, not bind-based: a just-killed daemon leaves
    # its port in TIME_WAIT for 60 s, and a bind() without
    # SO_REUSEADDR reports that as busy (2026-12-07: the daemon
    # died 09:02:53, bringup at 09:03:13 still saw 8801 "busy"
    # though nothing listened). A refused connect means free.
    with socket.socket() as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", port)) != 0


def wait_ports_free(timeout_s: float = 30.0) -> None:
    """Wait until both stack ports answer nothing (connect-refused).

    The stop above kills the processes, but a just-killed DF can
    still answer a connect for a moment — an instant check
    false-positives as "another stack owns it" (2026-12-07: 5016
    busy at 09:10:49, free by 09:10:55 with nothing killed in
    between). Poll instead of failing on the first answer.
    """
    deadline = time.monotonic() + timeout_s
    while True:
        busy = [p for p in (PORT, DF_PORT) if not port_free(p)]
        if not busy:
            return
        if time.monotonic() >= deadline:
            raise SystemExit(
                f"port(s) {busy} still busy after {timeout_s}s — "
                "another stack owns them")
        log(f"waiting for port(s) {busy} to clear ...")
        time.sleep(1.0)


def pids_by_cwd(target: Path, comm: str | None = None) -> list[int]:
    out: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if comm is not None and (entry / "comm").read_text().strip() != comm:
                continue
            if os.readlink(entry / "cwd") != str(target):
                continue
        except OSError:
            continue
        out.append(int(entry.name))
    return out


def pids_by_cmdline(*needles: str) -> list[int]:
    out: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().decode(errors="replace")
        except OSError:
            continue
        if all(n in cmd for n in needles):
            out.append(int(entry.name))
    return out


def kill_pids(pids: list[int], sig: int, label: str) -> None:
    for pid in pids:
        log(f"stopping {label} pid {pid}")
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass


def stop_stack() -> None:
    # The daemon's graceful stop (drain + flush + pause game) takes
    # 20-30 s; killing DF first strands it mid-shutdown with its
    # HTTP port held but unresponsive (2026-12-07: SIGTERM at
    # 08:56:59, DF killed at 08:57:10, daemon still alive holding
    # 8801). Wait a full 60 s for the daemon, SIGKILL it if it is
    # still there, and only then kill DF.
    kill_pids(pids_by_cmdline("dfh.py", "daemon", f"--port\x00{PORT}\x00"),
              signal.SIGTERM, "daemon")
    for _ in range(240):
        if not pids_by_cmdline("dfh.py", "daemon", f"--port\x00{PORT}\x00"):
            break
        time.sleep(0.25)
    kill_pids(pids_by_cmdline("dfh.py", "daemon", f"--port\x00{PORT}\x00"),
              signal.SIGKILL, "daemon (SIGKILL after 60s)")
    for _ in range(40):
        if not pids_by_cmdline("dfh.py", "daemon", f"--port\x00{PORT}\x00"):
            break
        time.sleep(0.25)
    # Kill by DF-dir cwd, ANY comm: the ./dfhack wrapper (comm
    # "dfhack") starts the Dwarf_Fortress binary ~20 s later, so a
    # stop that only matches comm "Dwarf_Fortress" can run while
    # the wrapper is still starting it — the binary then binds RPC
    # after the kill loop and holds the port (2026-12-07: wrapper
    # 60419 launched 09:05:27, binary bound 5016 after the
    # 09:05:37 stop). cwd-matching covers wrapper + binary + any
    # dfhack-run helper in the dir.
    kill_pids(pids_by_cwd(SCRATCH_DF), signal.SIGKILL, "scratch DF dir")
    for _ in range(40):
        if not pids_by_cwd(SCRATCH_DF):
            break
        time.sleep(0.25)
    kill_pids(pids_by_cmdline("Xvfb", f"{DISPLAY}\x00"), signal.SIGTERM,
              f"Xvfb {DISPLAY}")
    log("stack stopped")


def start_xvfb() -> subprocess.Popen:
    if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
        raise SystemExit(f"X socket {DISPLAY} already exists — "
                         "another stack owns it, pick another display")
    fh = open(PROOF_DIR / "xvfb.log", "ab")
    proc = subprocess.Popen(
        ["/usr/bin/Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(20):
        if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
            return proc
        time.sleep(0.25)
    raise SystemExit(f"Xvfb {DISPLAY} never came up")


def restore_save() -> None:
    """Re-copy the pristine clean-base save over the save dir.

    The daemon quicksaves on stop, and a quicksave rewrites
    world.sav INSIDE the base folder (the dated folder it creates
    alongside is the backup of the pre-save state, not the new
    one) — so after any daemon stop the on-disk base is the
    post-run state, not the pristine one, and a load-save of it
    does NOT re-base the job-id counter (2026-12-07: base loaded
    at tick 102373 with job A's tile already dug). Call this while
    DF is down, before relaunching for a reload.
    """
    save_root = SCRATCH_DF / "data" / "save"
    pruned = []
    if save_root.exists():
        for entry in save_root.iterdir():
            if entry.is_dir() and entry.name.startswith(SAVE):
                shutil.rmtree(entry)
                pruned.append(entry.name)
    shutil.copytree(CLEAN, save_root / SAVE, symlinks=True)
    log(f"pristine save re-restored (pruned {len(pruned)} dirs): {SAVE}")


def ensure_df_copy(restore: bool) -> None:
    if SCRATCH_DF.exists():
        log(f"reusing DF copy {SCRATCH_DF}")
    else:
        log(f"copying {MAIN_DF} -> {SCRATCH_DF} (4.5 GB, a few minutes)")
        SCRATCH_DF.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(MAIN_DF, SCRATCH_DF, symlinks=True)
    cfg = SCRATCH_DF / "dfhack-config" / "remote-server.json"
    cfg.write_text(json.dumps({"allow_remote": False, "port": DF_PORT},
                              indent="\t") + "\n")
    log(f"remote-server.json port -> {DF_PORT}")
    # The DF copy inherits the main tree's watcher log (36k rows of
    # another fort's history). A scratch stack must start with an
    # empty log: the proof joins the log against this fort's jobs,
    # and a full-log replay on a fresh state dir would otherwise
    # corroborate ids this fort never saw.
    watch_log = SCRATCH_DF / "dfh-events.jsonl"
    if watch_log.exists():
        rows = sum(1 for _ in watch_log.open())
        watch_log.unlink()
        log(f"removed inherited watcher log ({rows} rows)")
    if restore:
        save_root = SCRATCH_DF / "data" / "save"
        pruned = []
        if save_root.exists():
            for entry in save_root.iterdir():
                if entry.is_dir() and entry.name.startswith(SAVE):
                    shutil.rmtree(entry)
                    pruned.append(entry.name)
        log(f"pruned {len(pruned)} inherited save dirs for {SAVE}")
        shutil.copytree(CLEAN, save_root / SAVE, symlinks=True)
        log(f"pristine save restored: {SAVE} from saves-clean")


def start_df() -> subprocess.Popen:
    from dfagent_harness import deblibs  # noqa: E402

    env = dict(os.environ)
    env["DISPLAY"] = DISPLAY
    ld = deblibs.deblibs_ld_library_path(REPO)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    fh = open(PROOF_DIR / "scratch-df.log", "ab")
    proc = subprocess.Popen(["./dfhack"], cwd=str(SCRATCH_DF), env=env,
                            stdout=fh, stderr=subprocess.STDOUT,
                            start_new_session=True)
    log(f"scratch DF wrapper pid {proc.pid}")
    return proc


def connect_rpc(timeout_s: float = 180.0):
    from dfhack_rpc import DFHackClient  # noqa: E402
    from dfagent_harness import actions  # noqa: E402

    deadline = time.monotonic() + timeout_s
    last: Exception | None = None
    while time.monotonic() < deadline:
        c = DFHackClient("127.0.0.1", DF_PORT, timeout=10.0)
        try:
            actions.get_paused(c)
            return c
        except Exception as exc:  # noqa: BLE001 - retry until DFHack is up
            last = exc
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(2.0)
    raise SystemExit(f"RPC {DF_PORT} never came up: {last}")


def wait_for_fort(c, timeout_s: float = 300.0) -> dict:
    from dfagent_harness.observe import collect  # noqa: E402

    deadline = time.monotonic() + timeout_s
    st: dict = {}
    while time.monotonic() < deadline:
        try:
            st = (collect(c, sections=("status",)) or {}).get("status") or {}
        except Exception:  # noqa: BLE001 - load in progress
            st = {}
        if str(st.get("focus") or "").startswith("dwarfmode"):
            return st
        time.sleep(1.5)
    raise SystemExit(f"fort never reached dwarfmode (focus={st.get('focus')!r})")


def start_daemon(fresh: bool = True) -> subprocess.Popen:
    """Start the daemon on STATE_DIR.

    fresh=True (default): wipe the state dir and start clean — the
      first drain starts at the log's end and the detector is
      seeded-empty, so pre-start completions are never seen.
    fresh=False: reuse the existing state dir (journal + Store
      intact) but delete drain-offset.json, so the first drain
      replays the whole watcher log from byte 0 and the detector
      is unseeded (corroborate-only for every pre-baseline
      completion) — the offset-lost replay path
      (drain_replay_expected / drain_start_offset). This is the
      only way a restarted daemon ever sees pre-baseline
      completions; a fresh dir never replays. The config is
      rewritten either way so loop_paused / diary stay as the
      track wants them.
    """
    if fresh:
        if STATE_DIR.exists():
            shutil.rmtree(STATE_DIR)
        STATE_DIR.mkdir(parents=True)
    else:
        if not STATE_DIR.exists():
            raise SystemExit("replay start needs an existing state "
                             "dir (the old daemon's), none found")
        off = STATE_DIR / "drain-offset.json"
        if off.exists():
            off.unlink()
            log("replay start: deleted drain-offset.json (full-log "
                "replay on first drain)")
        else:
            log("replay start: no drain-offset.json to delete")
    (STATE_DIR / "config.json").write_text(json.dumps({
        "http_host": "127.0.0.1", "http_port": PORT,
        "df_host": "127.0.0.1", "df_port": DF_PORT,
        "display": DISPLAY, "df_dir": str(SCRATCH_DF),
        "loop_paused": True, "diary_enabled": False,
    }, indent=2))
    env = dict(os.environ)
    env.pop("DFH_AGENT_TOKEN", None)
    env["PYTHONPATH"] = str(WT / "src")
    env["PYTHONUNBUFFERED"] = "1"
    fh = open(PROOF_DIR / "daemon.log", "wb")
    dproc = subprocess.Popen(
        [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
         "--port", str(PORT), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
        cwd=str(WT), env=env,
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    log(f"daemon pid {dproc.pid} on port {PORT}")
    return dproc


def wait_health(timeout_s: float = 120.0) -> dict:
    import urllib.request  # noqa: E402

    deadline = time.monotonic() + timeout_s
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{PORT}/v1/health",
                    timeout=5.0) as resp:
                body = json.loads(resp.read().decode())
            if resp.status == 200 and body.get("ok"):
                return body
        except Exception as exc:  # noqa: BLE001 - daemon starting
            last = exc
        time.sleep(1.0)
    raise SystemExit(f"daemon on {PORT} never became healthy: {last}")


def record_stack(xvfb_pid: int, df_pid: int, daemon_pid: int) -> None:
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "completed-ids-misbucket",
         "--df-dir", str(SCRATCH_DF),
         "--state-dir", str(STATE_DIR),
         "--display", DISPLAY, "--http-port", str(PORT),
         "--df-port", str(DF_PORT),
         "--daemon-pid", str(daemon_pid),
         "--df-pid", str(df_pid),
         "--xvfb-pid", str(xvfb_pid),
         "--out", str(STACK_JSON)],
        cwd=str(WT), capture_output=True, text=True, timeout=60)
    log(f"teardown record rc={proc.returncode}: "
        f"{(proc.stdout + proc.stderr).strip()}")
    if proc.returncode != 0:
        raise SystemExit("teardown_scratch record failed — refusing "
                         "to run an unrecorded stack")


def main() -> int:
    PROOF_DIR.mkdir(parents=True, exist_ok=True)
    if "--stop" in sys.argv:
        stop_stack()
        return 0
    # Stop MY stack first (matched on my exact markers only), THEN
    # check the ports are free: the old order checked the ports
    # before stopping, so a re-bringup always died with "port busy"
    # on its own live daemon (2026-12-07).
    stop_stack()
    wait_ports_free()
    ensure_df_copy(restore="--no-restore" not in sys.argv)
    xvfb = start_xvfb()
    start_df()
    c = connect_rpc()
    log(f"loading {SAVE}")
    c.run_command("load-save", SAVE)
    st = wait_for_fort(c)
    from dfagent_harness import actions  # noqa: E402
    from dfagent_harness.observe import collect  # noqa: E402
    paused = actions.get_paused(c)
    tick0 = c.run_lua("print(df.global.cur_year_tick)").strip()
    full = collect(c, sections=("status",))
    status = (full or {}).get("status") or {}
    log(f"loaded: focus={st.get('focus')} date={status.get('date')} "
        f"paused={paused} tick={tick0} "
        f"citizens={status.get('citizens')} drink={status.get('drink')}")
    if paused is not True:
        raise SystemExit("game not paused after load — refusing to continue")
    dproc = start_daemon()
    health = wait_health()
    log(f"daemon healthy: {health}")
    df_pids = pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress")
    if len(df_pids) != 1:
        raise SystemExit(f"expected 1 scratch DF pid, found {df_pids}")
    record_stack(xvfb.pid, df_pids[0], dproc.pid)
    print(f"BRINGUP-OK display={DISPLAY} rpc={DF_PORT} daemon={PORT} "
          f"save={SAVE} date={status.get('date')} "
          f"citizens={status.get('citizens')} drink={status.get('drink')} "
          f"df_pid={df_pids[0]} daemon_pid={dproc.pid} "
          f"xvfb_pid={xvfb.pid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
