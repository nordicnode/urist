#!/usr/bin/env python
"""Live proof driver: action wait + fresh-announcement-while-paused.

One arm per invocation. Recreates the real state:

  1. restart ONLY the scratch DF (cwd under scratch/snapshot-affordance-layer)
     and load the 05-02 save on RPC 5002 / Xvfb :102;
  2. confirm the loaded save really refuses SetPauseState(False) (the
     force-pause that used to fail a task's wait);
  3. fire a real announcement at the paused tick (age 0 in game ticks,
     frozen while paused) and assert space_recovery_guard reports
     blocked=fresh-announcement;
  4. start a daemon on the arm's code with its planner/poller parked,
     POST /v1/tasks/gather through the real HTTP surface, and archive
     the response + journal rows.

Never touches the live fort: every DF killed here is selected by
/proc/<pid>/cwd == the scratch game dir.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path("/home/mikey/urist")
WT = Path("/home/mikey/urist-worktrees/action-wait-fresh-announcement")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH_DF = REPO / "scratch" / "snapshot-affordance-layer" / "df"
SAVE = "gen2-region7-00332-0-00336-05-02"
DF_PORT = 5002
DISPLAY = ":102"
FORCE_PAUSE_WAIT_S = 1.0

sys.path.insert(0, str(REPO / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfhack_rpc.proto import CoreProtocol_pb2 as core  # noqa: E402
from dfhack_rpc.proto import RemoteFortressReader_pb2 as rfr  # noqa: E402
from dfagent_harness import actions, announcement_popup as ap, dialogs  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402

ARMS = {
    "pre": {"repo": REPO, "src": REPO / "src", "port": 8791,
            "label": "pre-fix (main, no action-wait resolver)"},
    "post": {"repo": WT, "src": WT / "src", "port": 8792,
             "label": "post-fix (worktree, LP-17 resolver routed in)"},
}


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def scratch_df_pids() -> list[int]:
    """Dwarf_Fortress PIDs whose cwd is the scratch game dir."""
    out: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if (entry / "comm").read_text().strip() != "Dwarf_Fortress":
                continue
            if os.readlink(entry / "cwd") != str(SCRATCH_DF):
                continue
        except OSError:
            continue
        out.append(int(entry.name))
    return out


def stop_scratch_df() -> None:
    for pid in scratch_df_pids():
        log(f"stopping scratch DF pid {pid} (cwd {SCRATCH_DF})")
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    for _ in range(40):
        if not scratch_df_pids():
            return
        time.sleep(0.25)
    raise SystemExit("scratch DF did not die")


def start_scratch_df(log_path: Path) -> subprocess.Popen:
    env = dict(os.environ)
    env["DISPLAY"] = DISPLAY
    env["LD_LIBRARY_PATH"] = "/tmp/.mount_freebuRerket/usr/lib:"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(log_path, "ab")
    proc = subprocess.Popen(["./dfhack"], cwd=str(SCRATCH_DF), env=env,
                            stdout=fh, stderr=subprocess.STDOUT,
                            start_new_session=True)
    log(f"scratch DF wrapper pid {proc.pid}, log {log_path}")
    return proc


def connect_rpc(timeout_s: float = 150.0) -> DFHackClient:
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


def wait_for_fort(c: DFHackClient, timeout_s: float = 180.0) -> dict:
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


def daemon_pids_on(port: int) -> list[int]:
    out = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().decode(errors="replace")
        except OSError:
            continue
        if "dfh.py" in cmd and "daemon" in cmd and f"--port\x00{port}\x00" in cmd:
            out.append(int(entry.name))
    return out


def stop_daemons(port: int) -> None:
    for pid in daemon_pids_on(port):
        log(f"stopping leftover daemon pid {pid} on port {port}")
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    for _ in range(40):
        if not daemon_pids_on(port):
            return
        time.sleep(0.25)


def http_json(url: str, payload: dict | None = None, timeout: float = 300.0):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode())


def wait_health(port: int, timeout_s: float = 90.0) -> dict:
    deadline = time.monotonic() + timeout_s
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            status, body = http_json(
                f"http://127.0.0.1:{port}/v1/health", timeout=5.0)
            if status == 200 and body.get("ok"):
                return body
        except Exception as exc:  # noqa: BLE001 - daemon starting
            last = exc
        time.sleep(1.0)
    raise SystemExit(f"daemon on {port} never became healthy: {last}")


def read_journal(state_dir: Path, kinds: tuple[str, ...]) -> list[dict]:
    import sqlite3
    db = state_dir / "journal.db"
    if not db.exists():
        return []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        q = ("select id, at, tick, year, kind, detail from daemon_events "
             "order by id")
        rows = con.execute(q).fetchall()
    finally:
        con.close()
    return [{"id": r[0], "at": r[1], "tick": r[2], "year": r[3],
             "kind": r[4], "detail": r[5]}
            for r in rows if r[4] in kinds]


def main() -> int:
    ap_ = argparse.ArgumentParser()
    ap_.add_argument("--arm", choices=sorted(ARMS), required=True)
    args = ap_.parse_args()
    arm = ARMS[args.arm]
    out = HERE / args.arm
    out.mkdir(parents=True, exist_ok=True)
    state_dir = Path(f"/tmp/action-wait-fresh/{args.arm}-state")
    if state_dir.exists():
        shutil.rmtree(state_dir)
    state_dir.mkdir(parents=True)
    (state_dir / "config.json").write_text(json.dumps({
        "http_host": "127.0.0.1", "http_port": arm["port"],
        "df_host": "127.0.0.1", "df_port": DF_PORT,
        "display": DISPLAY, "df_dir": "", "loop_paused": True,
        "fast_interval": 86400.0, "paused_interval": 86400.0,
        "slow_interval": 86400.0, "planner_interval": 86400.0,
        "planner_max_actions": 0, "planner_other_actions": 0,
    }, indent=2))

    stop_daemons(arm["port"])
    stop_scratch_df()
    df_log = out / "scratch-df.log"
    start_scratch_df(df_log)
    c = connect_rpc()
    try:
        log(f"loading {SAVE}")
        c.run_command("load-save", SAVE)
        st = wait_for_fort(c)
        paused = actions.get_paused(c)
        tick0 = c.run_lua("print(df.global.cur_year_tick)").strip()
        log(f"loaded: focus={st.get('focus')} date={st.get('date')} "
            f"paused={paused} tick={tick0}")

        # 2. The real refusal: the loaded state force-pauses.
        c.call("SetPauseState", rfr.SingleBool(Value=False), core.EmptyMessage)
        time.sleep(FORCE_PAUSE_WAIT_S)
        refused = actions.get_paused(c)
        tick_refused = c.run_lua("print(df.global.cur_year_tick)").strip()
        log(f"raw unpause -> paused={refused} tick={tick_refused}")
        if not refused:
            raise SystemExit(
                "the loaded save did NOT refuse the unpause; the force-pause "
                "state this proof targets is absent")

        # 3. Fresh announcement while paused (game's own announcement path).
        text = (f"PROOF action-wait fresh announcement while paused "
                f"[{args.arm}] - capture-then-dismiss must clear this.")
        c.run_lua(f"dfhack.gui.showAnnouncement({json.dumps(text)}, 4)")
        rep = ap.read_reports(c)
        rec = ap.extract_newest_announcement(rep).get("record") or {}
        now = ap.read_game_date(c)
        age = ap.newest_announcement_age(rep, *now) if now else None
        guard = ap.space_recovery_guard(c)
        log(f"announcement captured: {rec.get('text')!r} age={age}")
        log(f"guard before task: {guard}")
        before = {
            "arm": args.arm, "label": arm["label"], "save": SAVE,
            "focus": st.get("focus"), "date": st.get("date"),
            "paused_at_load": paused, "raw_unpause_refused": refused,
            "tick_before": tick0, "tick_after_refused_unpause": tick_refused,
            "announcement_text": text, "announcement_age": age,
            "newest_announcement": rec, "guard": guard,
        }
        (out / "state-before.json").write_text(json.dumps(before, indent=2))
        if guard.get("blocked") != "fresh-announcement":
            raise SystemExit(
                f"guard did not block fresh-announcement: {guard}")

        # 4. The real surface: daemon + POST /v1/tasks/gather.
        daemon_log = out / "daemon.log"
        env = dict(os.environ)
        env["PYTHONPATH"] = str(arm["src"])
        env["PYTHONUNBUFFERED"] = "1"
        fh = open(daemon_log, "wb")
        dproc = subprocess.Popen(
            [str(VENV), str(arm["repo"] / "scripts" / "dfh.py"), "daemon",
             "--port", str(arm["port"]), "--df-port", str(DF_PORT),
             "--display", DISPLAY, "--state-dir", str(state_dir),
             "--no-auth", "--allow-raw"],
            cwd=str(arm["repo"]), env=env,
            stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
        log(f"daemon pid {dproc.pid} on port {arm['port']} ({arm['label']})")
        try:
            health = wait_health(arm["port"])
            log(f"health: {health}")
            t0 = time.monotonic()
            status, body = http_json(
                f"http://127.0.0.1:{arm['port']}/v1/tasks/gather",
                {"wait": 60}, timeout=300.0)
            took = round(time.monotonic() - t0, 1)
            log(f"POST gather -> HTTP {status} in {took}s")
            log(json.dumps(body)[:1200])
        finally:
            dproc.terminate()
            try:
                dproc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                dproc.kill()
            fh.close()
            stop_daemons(arm["port"])

        events = read_journal(state_dir, (
            "world_announcement", "dialog_dismissed", "dialog_blocked",
            "dialog_text_captured"))
        (out / "journal.json").write_text(json.dumps(events, indent=2))
        (out / "response.json").write_text(
            json.dumps({"http_status": status, "took_s": took,
                        "body": body}, indent=2))
        summary = {
            "arm": args.arm, "http_status": status, "took_s": took,
            "ok": body.get("ok"), "reason": body.get("reason"),
            "evidence": body.get("evidence"),
            "journal_kinds": [e["kind"] for e in events],
            "world_announcement": [
                e["detail"] for e in events
                if e["kind"] == "world_announcement"],
            "dialog_dismissed": [
                e["detail"] for e in events
                if e["kind"] == "dialog_dismissed"],
            "guard_after_task": ap.space_recovery_guard(c),
            "paused_after_task": actions.get_paused(c),
            "focus_after_task": dialogs.current_focus(c),
        }
        (out / "summary.json").write_text(json.dumps(summary, indent=2))
        log("summary: " + json.dumps(summary)[:1200])
        return 0
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
        stop_scratch_df()


if __name__ == "__main__":
    raise SystemExit(main())
