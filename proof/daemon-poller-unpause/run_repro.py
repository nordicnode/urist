#!/usr/bin/env python
"""Live repro driver: pause-state race between a task and a concurrent
paused_read restore / planner tick-end unpause.

Scratch only. Own stack: DF dir
~/urist/scratch/daemon-poller-unpause/df (RPC 5004, Xvfb :104),
daemon on 8795, state dir /tmp/poller-unpause/<arm>-state.
Save: gen2-region7-00332-0-00336-05-02 (mature fort, full collect ~30 s).
Never touches the live S2 fort/daemon (RPC 5000, port 8766) or any other
track's stack: every DF killed here is selected by /proc/<pid>/cwd.

Two phases per arm:

  Phase N (natural race, real daemon surface): loop LIVE with
  planner_interval=20 (the periodic full-collect + tick-end-unpause
  actor), three consecutive POST /v1/tasks/farm (building 8, wait 120)
  while a second client GETs /v1/snapshot every 20 s and a monitor
  polls get_paused every 0.2 s through a direct RPC client. The
  farm task's _wait_for_paused burst cycles re-pause ~once a second;
  a concurrent unpause landing between its SetPauseState(True) write
  and its verify read fails as "pause flag did not stick: wanted
  True, got False". Hits are counted in the daemon log.

  Phase D (deterministic mechanism, direct RPC, no daemon): one
  thread runs paused_read with a slow read (full observe.collect)
  whose entry state is RUNNING; mid-read a second thread (the "task")
  pauses and then tight-loops set_paused(True, send_space=False).
  The restore must write False (its entry was False) and so undoes
  the task's pause -- recorded as a paused->running flip the task
  never caused -- and may land inside a set_paused write->verify
  window, producing the same _Fail the farm task hit.

Usage: <venv python> run_repro.py --arm pre|post
  pre  = main repo ~/urist (unfixed code)
  post = this worktree (fixed code)
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import nullcontext
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path("/home/mikey/urist")
WT = Path("/home/mikey/urist-worktrees/daemon-poller-unpause")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH_DF = REPO / "scratch" / "daemon-poller-unpause" / "df"
SAVE = "gen2-region7-00332-0-00336-05-02"
DF_PORT = 5004
DISPLAY = ":104"

_ARMS = {
    "pre": {"repo": REPO, "src": REPO / "src", "port": 8795,
            "label": "pre-fix (main 69657e1)"},
    "post": {"repo": WT, "src": WT / "src", "port": 8795,
             "label": "post-fix (worktree)"},
}

# Parse --arm BEFORE importing dfagent_harness: phase D must exercise
# the arm's own paused_read/collect, not main's.
_ap = argparse.ArgumentParser()
_ap.add_argument("--arm", choices=sorted(_ARMS), required=True)
_early = _ap.parse_args()
ARMS = _ARMS
ARM = ARMS[_early.arm]

sys.path.insert(0, str(ARM["src"]))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, deblibs  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.read_safety import paused_read  # noqa: E402


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def scratch_df_pids() -> list[int]:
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


def xvfb_pids() -> list[int]:
    out: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().decode(
                errors="replace")
            if "Xvfb" in cmd and f"{DISPLAY}\x00" in cmd:
                out.append(int(entry.name))
        except OSError:
            continue
    return out


def start_xvfb(log_path: Path) -> subprocess.Popen:
    fh = open(log_path, "ab")
    proc = subprocess.Popen(
        ["/usr/bin/Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(20):
        if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
            return proc
        time.sleep(0.25)
    raise SystemExit(f"Xvfb {DISPLAY} never came up")


def start_scratch_df(log_path: Path) -> subprocess.Popen:
    env = dict(os.environ)
    env["DISPLAY"] = DISPLAY
    ld = deblibs.deblibs_ld_library_path(REPO)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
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


def http_json(url: str, payload: dict | None = None,
              timeout: float = 300.0):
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


class PauseTrace(threading.Thread):
    """Poll get_paused every 0.2 s; record every transition."""

    def __init__(self, client: DFHackClient) -> None:
        super().__init__(daemon=True)
        self.client = client
        self.events: list[dict] = []
        self.stop_flag = threading.Event()
        self._last: bool | None = None

    def run(self) -> None:
        while not self.stop_flag.is_set():
            try:
                cur = actions.get_paused(self.client)
            except Exception:  # noqa: BLE001 - DF busy; skip a sample
                time.sleep(0.2)
                continue
            if self._last is None or cur != self._last:
                self.events.append(
                    {"t": round(time.time(), 2), "paused": cur})
                self._last = cur
            time.sleep(0.2)


def phase_natural(arm: dict, out: Path, c: DFHackClient) -> dict:
    """Loop-live farm tasks + snapshot polling + pause trace."""
    port = arm["port"]
    state_dir = Path(f"/tmp/poller-unpause/{out.name}-state")
    if state_dir.exists():
        shutil.rmtree(state_dir)
    state_dir.mkdir(parents=True)
    (state_dir / "config.json").write_text(json.dumps({
        "http_host": "127.0.0.1", "http_port": port,
        "df_host": "127.0.0.1", "df_port": DF_PORT,
        "display": DISPLAY, "df_dir": "", "loop_paused": False,
        "fast_interval": 6.0, "paused_interval": 10.0,
        "slow_interval": 60.0, "planner_interval": 20.0,
    }, indent=2))
    stop_daemons(port)
    daemon_log = out / "daemon.log"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(arm["src"])
    env["PYTHONUNBUFFERED"] = "1"
    fh = open(daemon_log, "wb")
    dproc = subprocess.Popen(
        [str(VENV), str(arm["repo"] / "scripts" / "dfh.py"), "daemon",
         "--port", str(port), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(state_dir),
         "--no-auth", "--allow-raw"],
        cwd=str(arm["repo"]), env=env,
        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    log(f"daemon pid {dproc.pid} on port {port} ({arm['label']})")
    trace = PauseTrace(c)
    stop_snap = threading.Event()
    snap_calls: list[dict] = []

    def snapshot_loop() -> None:
        while not stop_snap.is_set():
            t0 = time.time()
            try:
                _st, body = http_json(
                    f"http://127.0.0.1:{port}/v1/snapshot", timeout=120.0)
                snap_calls.append({"t0": round(t0, 2),
                                   "t1": round(time.time(), 2),
                                   "ok": True})
            except Exception as exc:  # noqa: BLE001 - record, keep going
                snap_calls.append({"t0": round(t0, 2),
                                   "t1": round(time.time(), 2),
                                   "ok": False, "error": str(exc)[:200]})
            stop_snap.wait(20.0)

    results: list[dict] = []
    try:
        wait_health(port)
        log("daemon healthy; loop live, planner_interval=20")
        trace.start()
        snap_thread = threading.Thread(target=snapshot_loop, daemon=True)
        snap_thread.start()
        for i in range(3):
            t0 = time.monotonic()
            try:
                status, body = http_json(
                    f"http://127.0.0.1:{port}/v1/tasks/farm",
                    {"building_id": 8, "wait": 120}, timeout=300.0)
                results.append({"run": i, "http_status": status,
                                "took_s": round(time.monotonic() - t0, 1),
                                "body": body})
            except Exception as exc:  # noqa: BLE001 - record the failure
                results.append({"run": i, "http_status": None,
                                "took_s": round(time.monotonic() - t0, 1),
                                "error": f"{type(exc).__name__}: {exc}"})
            log(f"farm run {i}: {json.dumps(results[-1])[:400]}")
    finally:
        stop_snap.set()
        trace.stop_flag.set()
        trace.join(timeout=5)
        dproc.terminate()
        try:
            dproc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            dproc.kill()
        fh.close()
        stop_daemons(port)
    log_text = daemon_log.read_text(errors="replace")
    # Count distinct _Fail incidents, not grep matches: the
    # suppression print ("Space fallback suppressed ... wanted True,
    # got False") and the traceback line of one incident share the
    # "wanted True, got False" substring, so a bare grep double-
    # counts. The _Fail line carries "pause flag did not stick:".
    fails = [ln for ln in log_text.splitlines()
             if "pause flag did not stick: wanted True, got False" in ln]
    (out / "phase-n.json").write_text(json.dumps({
        "farm_runs": results, "snapshot_calls": snap_calls,
        "pause_transitions": trace.events,
        "daemon_log_wanted_true_got_false": fails,
        "daemon_log_fail_count": len(fails),
    }, indent=2))
    log(f"phase N: {len(fails)} x 'wanted True, got False' in daemon log; "
        f"{len(trace.events)} pause transitions; "
        f"{len(snap_calls)} snapshot calls")
    return {"farm_runs": results, "snapshot_calls": snap_calls,
            "pause_transitions": trace.events,
            "daemon_log_fail_count": len(fails), "fails": fails}


def phase_deterministic(c: DFHackClient) -> dict:
    """paused_read restore vs a task-style pauser, direct RPC.

    Reader thread: paused_read with a slow full collect, entry
    RUNNING. Task thread: once the reader has paused the game,
    tight-loops set_paused(True, send_space=False) -- the exact
    shape of _wait_for_paused's re-pause -- and records every
    verification failure plus every paused->running flip it never
    caused.

    Both threads install the arm's pause owners when the arm
    provides them (post arm: the reader is a "snapshot" owner,
    the task a "task" owner, sharing one RPC lock, exactly as the
    daemon installs them). The pre arm has no pause_owner /
    pause_rpc_lock, so both install nullcontext and the demo runs
    ownerless -- the old behaviour, where the reader's restore
    writes False (its entry was False) and undoes the task's
    pause. Post arm the restore must be skipped and the game must
    stay paused.
    """
    result: dict = {"restore_undid_pause": False,
                    "set_paused_failures": [], "flips": []}
    task_stop = threading.Event()
    reader_done = threading.Event()
    reader_state: dict = {}
    # The daemon's RPC lock, shared by both threads (post arm).
    lock = threading.RLock()
    owner = getattr(actions, "pause_owner", None)
    rpc_lock = getattr(actions, "pause_rpc_lock", None)

    def reader() -> None:
        t0 = time.time()
        try:
            with (owner("snapshot") if owner else nullcontext()), \
                    (rpc_lock(lock) if rpc_lock else nullcontext()):
                st = paused_read(c, lambda: collect(c))
            reader_state["ok"] = True
            reader_state["tick"] = (st.get("status") or {}).get("tick")
        except Exception as exc:  # noqa: BLE001
            reader_state["ok"] = False
            reader_state["error"] = str(exc)[:300]
        reader_state["t0"] = round(t0, 2)
        reader_state["t1"] = round(time.time(), 2)
        reader_done.set()

    def task() -> None:
        # Wait until the reader has paused the game, then own the pause.
        # The whole body runs inside the task owner scope, so the
        # scope is still active when the reader's finally runs.
        with (owner("task") if owner else nullcontext()), \
                (rpc_lock(lock) if rpc_lock else nullcontext()):
            for _ in range(100):
                if actions.get_paused(c):
                    break
                time.sleep(0.1)
            t_paused = time.time()
            result["task_paused_at"] = round(t_paused, 2)
            last = True
            while not reader_done.is_set():
                try:
                    actions.set_paused(c, True, send_space=False)
                except Exception as exc:  # noqa: BLE001 - the farm symptom
                    result["set_paused_failures"].append(
                        {"t": round(time.time(), 2), "error": str(exc)[:300]})
                try:
                    cur = actions.get_paused(c)
                except Exception:  # noqa: BLE001
                    continue
                if cur != last:
                    result["flips"].append(
                        {"t": round(time.time(), 2), "paused": cur,
                         "note": "task never unpaused"})
                    last = cur
                time.sleep(0.05)
            # After the reader's restore: what did the task's pause come to?
            time.sleep(0.2)
            try:
                result["paused_after_restore"] = actions.get_paused(c)
            except Exception as exc:  # noqa: BLE001
                result["paused_after_restore"] = f"read failed: {exc}"
            result["restore_undid_pause"] = (
                result.get("paused_after_restore") is False)

    # Start from RUNNING so the reader's entry state is False.
    try:
        actions.set_paused(c, False, send_space=False)
    except Exception:  # noqa: BLE001 - fall back to Space path
        actions.set_paused(c, False, send_space=True)
    time.sleep(2.0)
    tick_a = c.run_lua("print(df.global.cur_year_tick)").strip()
    time.sleep(1.0)
    entry_paused = actions.get_paused(c)
    tick_b = c.run_lua("print(df.global.cur_year_tick)").strip()
    result["entry_check"] = {"paused": entry_paused,
                             "tick_a": tick_a, "tick_b": tick_b}
    log(f"phase D entry check: paused={entry_paused} "
        f"tick {tick_a}->{tick_b} (need False + advancing)")
    if entry_paused:
        # The loaded save force-pauses (known 05-02 load state): the
        # reader's entry would be paused and its restore a no-op,
        # so the demo is VOID, not a pass. Report it as such.
        result["void"] = ("game would not stay running at entry "
                          "(force-pause); restore demo not applicable")
        log("phase D VOID: " + result["void"])
        return result
    rt = threading.Thread(target=reader, daemon=True)
    tt = threading.Thread(target=task, daemon=True)
    rt.start()
    tt.start()
    rt.join(timeout=180)
    tt.join(timeout=10)
    result["reader"] = reader_state
    log(f"phase D: restore_undid_pause={result['restore_undid_pause']}, "
        f"set_paused failures={len(result['set_paused_failures'])}, "
        f"flips={result['flips']}")
    return result


def main() -> int:
    args = _early
    arm = ARMS[args.arm]
    out = HERE / args.arm
    out.mkdir(parents=True, exist_ok=True)

    stop_scratch_df()
    xvfb_log = out / "xvfb.log"
    start_xvfb(xvfb_log)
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
        t0 = time.monotonic()
        full = collect(c)
        collect_s = round(time.monotonic() - t0, 1)
        log(f"full collect took {collect_s}s "
            f"(status tick={(full.get('status') or {}).get('tick')})")
        before = {"arm": args.arm, "label": arm["label"], "save": SAVE,
                  "focus": st.get("focus"), "date": st.get("date"),
                  "paused_at_load": paused, "tick_at_load": tick0,
                  "full_collect_s": collect_s}
        (out / "state-before.json").write_text(json.dumps(before, indent=2))

        phase_n = phase_natural(arm, out, c)
        # Re-pause + settle before the deterministic phase.
        try:
            actions.set_paused(c, True, send_space=False)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1.0)
        phase_d = phase_deterministic(c)
        (out / "phase-d.json").write_text(json.dumps(phase_d, indent=2))
        summary = {"arm": args.arm, "label": arm["label"],
                   "full_collect_s": collect_s,
                   "phase_n_fail_count": phase_n["daemon_log_fail_count"],
                   "phase_n_farm_ok": [r.get("body", {}).get("ok")
                                       for r in phase_n["farm_runs"]],
                   "phase_d_restore_undid_pause":
                       phase_d["restore_undid_pause"],
                   "phase_d_set_paused_failures":
                       len(phase_d["set_paused_failures"]),
                   "phase_d_flips": phase_d["flips"]}
        (out / "summary.json").write_text(json.dumps(summary, indent=2))
        log("SUMMARY: " + json.dumps(summary))
        return 0
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
        stop_scratch_df()
        for pid in xvfb_pids():
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
