#!/usr/bin/env python
"""Live verification (scratch only) for the drain-offset tail-hash fix.

Branch track/drain-offset-tail-hash, base de9718e. Proves on a real
scratch stack (real DF + real daemon, never the live S2 fort):

  A. Fresh state dir against the copied install's watcher log
     (51k+ stale rows): the daemon-start drain journals ONLY the
     baseline (~31 rows), no replay; drain-offset.json carries
     tail_hash and the offset equals the log's size.
  B. The watch log is then REPLACED with different content and the
     daemon restarted on the SAME state dir: the offset must reset
     to 0 (hash mismatch — the CI failure mode, where the replaced
     file reused the inode) and the journal gains exactly the new
     file's 3 marker rows, nothing from the old file.
  C. One line is appended and the daemon restarted again: the offset
     must RESUME (hash still matches) and the journal gains exactly
     that 1 row — normal growth never invalidates.

Usage (on Mikey's machine):
  /home/mikey/urist/.venv/bin/python \\
    /home/mikey/urist-worktrees/drain-offset-tail-hash/proof/drain-offset-tail-hash/verify-live.py [--stop]

--stop stops only this stack's processes.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

REPO = Path("/home/mikey/urist")
WT = Path("/home/mikey/urist-worktrees/drain-offset-tail-hash")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH_DF = REPO / "scratch" / "events-journal-parked-poller" / "df"
MAIN_DF = REPO / "third_party" / "df_47_05"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "region2-00125-04-01"
DISPLAY = ":108"
DF_PORT = 5008
PORT = 8791
STATE_DIR = Path("/tmp/drain-hash-state")
LOGDIR = WT / "proof" / "drain-offset-tail-hash"

sys.path.insert(0, str(WT / "src"))

MARKER_LINES = (
    '{"kind": "REPORT", "text": "replacement-marker-alpha",'
    ' "tick": 100, "year": 999, "time": 1, "index": 1}\n'
    '{"kind": "JOB_COMPLETED", "worker_id": 99901, "job_id": 999,'
    ' "tick": 101, "year": 999, "job_type": "GatherPlants",'
    ' "pos": [92, 79, 42]}\n'
    '{"kind": "UNIT_DEATH", "unit_id": 99902, "tick": 102,'
    ' "year": 999}\n'
)
APPEND_LINE = (
    '{"kind": "REPORT", "text": "append-marker-beta",'
    ' "tick": 103, "year": 999, "time": 2, "index": 2}\n'
)


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def port_free(port: int) -> bool:
    # SO_REUSEADDR mirrors what the DFHack server does: a killed DF
    # leaves TIME_WAIT entries on the port for up to 60 s, and a plain
    # bind would report the port busy until they expire.
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def wait_port_free(port: int, timeout_s: float = 90.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if port_free(port):
            return
        time.sleep(2.0)
    raise SystemExit(f"port {port} busy — another stack owns it")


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


def stop_daemon_only() -> None:
    # The daemon ignores SIGTERM and needs ~30 s to exit; wait 40 s
    # before escalating to SIGKILL.
    kill_pids(pids_by_cmdline("dfh.py", "daemon", f"--port\x00{PORT}\x00"),
              signal.SIGTERM, "daemon")
    for _ in range(160):
        if not pids_by_cmdline("dfh.py", "daemon", f"--port\x00{PORT}\x00"):
            return
        time.sleep(0.25)
    kill_pids(pids_by_cmdline("dfh.py", "daemon", f"--port\x00{PORT}\x00"),
              signal.SIGKILL, "daemon (SIGKILL after 40 s)")
    for _ in range(40):
        if not pids_by_cmdline("dfh.py", "daemon", f"--port\x00{PORT}\x00"):
            return
        time.sleep(0.25)
    raise SystemExit("daemon did not stop")


def stop_stack() -> None:
    stop_daemon_only()
    kill_pids(pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress"), signal.SIGKILL,
              "scratch DF")
    for _ in range(40):
        if not pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress"):
            break
        time.sleep(0.25)
    kill_pids(pids_by_cmdline("Xvfb", f"{DISPLAY}\x00"), signal.SIGTERM,
              f"Xvfb {DISPLAY}")
    log("stack stopped")


def start_xvfb() -> subprocess.Popen:
    if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
        raise SystemExit(f"X socket {DISPLAY} already exists")
    fh = open(LOGDIR / "xvfb.log", "ab")
    proc = subprocess.Popen(
        ["/usr/bin/Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(20):
        if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
            return proc
        time.sleep(0.25)
    raise SystemExit(f"Xvfb {DISPLAY} never came up")


def ensure_df_copy() -> None:
    if not SCRATCH_DF.exists():
        raise SystemExit(f"scratch DF copy missing: {SCRATCH_DF}")
    cfg = SCRATCH_DF / "dfhack-config" / "remote-server.json"
    cfg.write_text(json.dumps({"allow_remote": False, "port": DF_PORT},
                              indent="\t") + "\n")
    save_dir = SCRATCH_DF / "data" / "save" / SAVE
    if save_dir.exists():
        shutil.rmtree(save_dir)
    shutil.copytree(CLEAN, save_dir, symlinks=True)
    log(f"pristine save restored: {SAVE}")


def start_df() -> subprocess.Popen:
    from dfagent_harness import deblibs  # noqa: E402

    env = dict(os.environ)
    env["DISPLAY"] = DISPLAY
    ld = deblibs.deblibs_ld_library_path(REPO)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    fh = open(LOGDIR / "scratch-df.log", "ab")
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


def start_daemon() -> subprocess.Popen:
    (STATE_DIR / "config.json").write_text(json.dumps({
        "http_host": "127.0.0.1", "http_port": PORT,
        "df_host": "127.0.0.1", "df_port": DF_PORT,
        "display": DISPLAY, "df_dir": str(SCRATCH_DF), "loop_paused": True,
        "fast_interval": 86400.0, "paused_interval": 86400.0,
        "slow_interval": 86400.0, "planner_interval": 86400.0,
    }, indent=2))
    env = dict(os.environ)
    env["PYTHONPATH"] = str(WT / "src")
    env["PYTHONUNBUFFERED"] = "1"
    fh = open(LOGDIR / "daemon.log", "wb")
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


def journal_rows() -> list[dict]:
    path = STATE_DIR / "events.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            rows.append({"_raw": line})
    return rows


def wait_journal_settled(seconds: float = 12.0) -> list[dict]:
    # The daemon-start poll drains once at start; wait until the
    # row count is stable across two reads.
    prev = -1
    for _ in range(int(seconds / 2) + 1):
        rows = journal_rows()
        if len(rows) == prev:
            return rows
        prev = len(rows)
        time.sleep(2.0)
    return journal_rows()


def read_offset() -> dict:
    return json.loads((STATE_DIR / "drain-offset.json").read_text())


def check(cond: bool, msg: str) -> None:
    log(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        raise SystemExit(f"VERIFY FAILED: {msg}")


def main() -> int:
    LOGDIR.mkdir(parents=True, exist_ok=True)
    if "--stop" in sys.argv:
        stop_stack()
        return 0
    # Stop any leftover stack from an earlier run FIRST (a failed run
    # leaves the daemon/DF up), then check the ports are free.
    stop_stack()
    wait_port_free(PORT)
    wait_port_free(DF_PORT)
    ensure_df_copy()
    start_xvfb()
    start_df()
    from dfagent_harness import actions  # noqa: E402
    from dfagent_harness.observe import collect  # noqa: E402

    c = connect_rpc()
    log(f"loading {SAVE}")
    c.run_command("load-save", SAVE)
    st = wait_for_fort(c)
    paused = actions.get_paused(c)
    tick0 = c.run_lua("print(df.global.cur_year_tick)").strip()
    full = collect(c, sections=("status",))
    status = (full or {}).get("status") or {}
    log(f"loaded: focus={st.get('focus')} date={status.get('date')} "
        f"paused={paused} tick={tick0} "
        f"citizens={status.get('citizens')} drink={status.get('drink')}")
    if paused is not True:
        raise SystemExit("game not paused after load — refusing to continue")

    watch_log = SCRATCH_DF / "dfh-events.jsonl"
    log_size_before = watch_log.stat().st_size
    log(f"watcher log size at start: {log_size_before} bytes")

    if STATE_DIR.exists():
        shutil.rmtree(STATE_DIR)
    STATE_DIR.mkdir(parents=True)
    start_daemon()
    wait_health()
    rows_a = wait_journal_settled()
    off_a = read_offset()
    log(f"check A: journal rows={len(rows_a)} offset={off_a}")
    check(len(rows_a) < 100,
          f"A1 journal is baseline-only ({len(rows_a)} rows, no replay "
          f"of the {log_size_before}-byte copied log)")
    stale_years = {r.get("year") for r in rows_a
                   if isinstance(r.get("year"), int) and r["year"] != 125}
    check(not stale_years,
          f"A2 no stale-year rows (found years {sorted(stale_years)})")
    check("tail_hash" in off_a and len(off_a["tail_hash"]) == 64,
          "A3 drain-offset.json carries tail_hash")
    check(off_a["offset"] == log_size_before,
          f"A4 offset at log EOF ({off_a['offset']} == {log_size_before})")

    # Check B: replace the watch log with different content.
    stop_daemon_only()
    log("check B: replacing watch log with marker file")
    marker_bytes = MARKER_LINES.encode()
    watch_log.unlink()
    watch_log.write_text(MARKER_LINES, encoding="utf-8")
    log(f"replaced log: size={len(marker_bytes)} inode={watch_log.stat().st_ino}")
    start_daemon()
    wait_health()
    rows_b = wait_journal_settled()
    off_b = read_offset()
    delta_b = rows_b[len(rows_a):]
    log(f"check B: journal rows={len(rows_b)} offset={off_b}")
    check(off_b["offset"] == len(marker_bytes),
          f"B1 offset reset to new file length "
          f"({off_b['offset']} == {len(marker_bytes)})")
    # The restart also journals daemon_stopped + daemon_started, so
    # the delta is 5 rows: 2 lifecycle + the 3 markers. The point is
    # that no row comes from the OLD file.
    check(len(delta_b) == 5,
          f"B2 journal gained exactly 2 lifecycle + 3 marker rows "
          f"(gained {len(delta_b)})")
    check({r.get("type") for r in delta_b} == {
        "daemon_stopped", "daemon_started", "report",
        "job_completed", "unit_death"},
        f"B3 delta types are lifecycle + markers "
        f"({sorted(r.get('type') for r in delta_b)})")
    blob_b = json.dumps(delta_b)
    check("replacement-marker-alpha" in blob_b
          and "99901" in blob_b and "99902" in blob_b,
          "B4 delta rows include the 3 marker rows")
    check(all(r.get("year") in (999, None) for r in delta_b),
          "B5 no row in the delta comes from the old file")
    check(off_b.get("tail_hash") == hashlib.sha256(
        marker_bytes).hexdigest(),
        "B6 tail_hash matches the new file")

    # Check C: append one line; the offset must resume.
    stop_daemon_only()
    with open(watch_log, "a", encoding="utf-8") as fh:
        fh.write(APPEND_LINE)
    start_daemon()
    wait_health()
    rows_c = wait_journal_settled()
    off_c = read_offset()
    delta_c = rows_c[len(rows_b):]
    log(f"check C: journal rows={len(rows_c)} offset={off_c}")
    # Again 2 lifecycle rows + the 1 appended row.
    check(len(delta_c) == 3,
          f"C1 journal gained exactly 2 lifecycle + 1 appended row "
          f"(gained {len(delta_c)})")
    check({r.get("type") for r in delta_c} == {
        "daemon_stopped", "daemon_started", "report"},
        f"C2 delta types are lifecycle + appended report "
        f"({sorted(r.get('type') for r in delta_c)})")
    check("append-marker-beta" in json.dumps(delta_c),
          "C3 appended row is the marker")
    check(off_c["offset"] == len(marker_bytes) + len(APPEND_LINE.encode()),
          f"C4 offset advanced to new EOF ({off_c['offset']})")

    print(f"VERIFY-OK A journal={len(rows_a)} rows, no replay; "
          f"B offset reset + 3 marker rows; C resume + 1 row")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
