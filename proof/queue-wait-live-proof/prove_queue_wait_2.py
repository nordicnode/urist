#!/usr/bin/env python3
"""prove_queue_wait_2.py — attempt 2 for the queue_wait live proof.

Attempt 1 (prove_queue_wait.py) ended drained_no_row: the 3 brews
ran and completed before the daemon's pending clock passed the
2400-tick gate. Two structural causes, both fixed here:

1. The daemon's pending clock starts at ITS first sighting of a
   job, not at queue time. In attempt 1 the daemon started ~1450
   ticks after queueing, so the tail waiter was never past the
   gate while a sibling ran. Here the daemon starts (and finishes
   planner tick 1) BEFORE the brews are queued, so its first
   sighting is at queue time.
2. A 3-brew queue gives the tail only a ~400-tick window (brews
   run ~2000 ticks each here). Here 5 brews are queued: the two
   tail waiters sit past the gate for ~5600 ticks while siblings
   run — about 7 planner samples.

To get 5 brews, brewable plants are gathered first: the daemon's
gather_box_diag found 123 brewable unmarked shrubs in the box
(137,83,175)-(147,93,175). HERBALIST is enabled on two idle
non-brewer citizens so gathering does not pull the brewer off the
still. All game actions go through the harness API.

Resume mode: NO DF restart, NO save copy — the attempt-1 stack
(Xvfb :107, DF pid 7220, RPC 5010) is reused live. Fresh daemon
state dir (driver-state-2) so the proof journal is clean; the
stack record is re-written with the new state dir + daemon pid.
HTTP 8795, RPC 5010, display :107 — the live stack is never
touched.

File-only logging (prove_queue_wait_2.log next to this file).
Leaves the game paused and the daemon stopped on exit; teardown
is explicit via teardown_scratch.py + the recorded stack file.
"""

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent.parent
MAIN = Path("/home/hatch/workspace/df-agent-harness")
VENV_PY = MAIN / ".venv" / "bin" / "python"
SCRATCH = MAIN / "scratch" / "queue-wait-live-proof"
SCRATCH_DF = SCRATCH / "df"
STATE_DIR = SCRATCH / "driver-state-2"
DISPLAY = ":107"
RPC_PORT = 5010
HTTP_PORT = 8795
GATHER_BOX = (137, 83, 175, 147, 93, 175)
TARGET_STACKS = 5
N_BREWS = 5
POLL_SLEEP_S = 15
STATUS_EVERY_S = 60
GATHER_TIMEOUT_S = 20 * 60
TIMEOUT_S = 120 * 60

LOG = Path(__file__).resolve().parent / "prove_queue_wait_2.log"
RESULTS = Path(__file__).resolve().parent / "prove_queue_wait_2_results.json"
STACK_OUT = SCRATCH / "stack.json"

for p in (str(WORKTREE / "src"), str(WORKTREE / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)


def log(msg: str) -> None:
    line = f"[{datetime.now(timezone.utc):%H:%M:%S}] {msg}"
    print(line, flush=True)
    with LOG.open("a") as fh:
        fh.write(line + "\n")


def _save_results(data: dict) -> None:
    RESULTS.write_text(json.dumps(data, indent=2, default=str))


def _pid_for(pattern: str):
    out = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True)
    pids = [int(p) for p in out.stdout.split() if p.strip().isdigit()]
    return pids[0] if pids else None


def _record_stack(df_pid, xvfb_pid, daemon_pid=None):
    cmd = [
        str(VENV_PY),
        str(WORKTREE / "scripts" / "teardown_scratch.py"),
        "record",
        "--track",
        "queue-wait-live-proof",
        "--df-dir",
        str(SCRATCH_DF),
        "--state-dir",
        str(STATE_DIR),
        "--display",
        DISPLAY,
        "--http-port",
        str(HTTP_PORT),
        "--df-port",
        str(RPC_PORT),
        "--df-pid",
        str(df_pid),
        "--xvfb-pid",
        str(xvfb_pid),
        "--out",
        str(STACK_OUT),
    ]
    if daemon_pid is not None:
        cmd += ["--daemon-pid", str(daemon_pid)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    log(
        f"stack record rc={r.returncode}: "
        f"{(r.stdout or '').strip()} {(r.stderr or '').strip()}"
    )
    if r.returncode != 0:
        raise RuntimeError("teardown_scratch.py record failed")


class _Terminated(Exception):
    """SIGTERM received: unwind through finally (pause + stop)."""


def _on_term(signum, frame):  # noqa: ARG001
    raise _Terminated("SIGTERM received")


def attach_stack():
    """Verify the attempt-1 stack is live (RPC answers, pids exist)."""
    from dfhack_rpc import DFHackClient

    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            c = DFHackClient("127.0.0.1", RPC_PORT, timeout=10.0)
            c.connect()
            break
        except Exception:
            time.sleep(2)
    else:
        raise RuntimeError("RPC 5010 did not answer — stack is down")
    stack = json.loads(STACK_OUT.read_text())
    pids = stack.get("pids") or {}
    df_pid, xvfb_pid = pids.get("df"), pids.get("xvfb")
    for name, pid in (("df", df_pid), ("xvfb", xvfb_pid)):
        if not pid:
            raise RuntimeError(f"stack.json has no {name} pid")
        try:
            os.kill(pid, 0)
        except OSError:
            raise RuntimeError(f"stack {name} pid {pid} is dead — stack is down")
    log(f"attached to stack: df={df_pid} xvfb={xvfb_pid} RPC up")
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    _record_stack(df_pid, xvfb_pid)
    return c, {"df": df_pid, "xvfb": xvfb_pid}


def verify_fort(client):
    from dfagent_harness import observe

    state = observe.collect(
        client, sections=("status", "jobs", "units", "buildings", "stocks")
    )
    st = state.get("status") or {}
    log(f"tick={st.get('year_tick')} date={st.get('date')} paused={st.get('paused')}")
    buildings = (state.get("buildings") or {}).get("list") or []
    stills = [b for b in buildings if b.get("subtype") == "Still"]
    log(
        f"stills: {
            [(b.get('id'), b.get('x1'), b.get('y1'), b.get('z')) for b in stills]
        }"
    )
    assert stills, "still #8 is gone — cannot resume"
    citizens = (state.get("units") or {}).get("citizens") or []
    brewers = {
        c.get("id"): c.get("name")
        for c in citizens
        if "BREWER" in (c.get("labors") or [])
    }
    log(f"brewers: {brewers} citizens={len(citizens)}")
    assert brewers, "no BREWER holder"
    stocks = state.get("stocks") or {}
    log(
        f"stocks: brewable_stacks={stocks.get('brewable_stacks')} "
        f"brewable_rotten_stacks={stocks.get('brewable_rotten_stacks')} "
        f"empty_barrels={stocks.get('empty_barrels')} "
        f"drink={stocks.get('drink_units')}"
    )
    return state, stills[0], brewers, stocks


def gather_plants(client, state):
    """Gather brewable plants until TARGET_STACKS (or timeout)."""
    from dfagent_harness import actions, observe

    citizens = (state.get("units") or {}).get("citizens") or []
    brewer_id = next(
        c.get("id") for c in citizens if "BREWER" in (c.get("labors") or [])
    )
    idle = [c for c in citizens if c.get("idle") and c.get("id") != brewer_id]
    log(
        f"idle non-brewers for gathering: "
        f"{[(c.get('id'), c.get('name')) for c in idle]}"
    )
    gatherers = []
    for c in idle[:2]:
        r = actions.labor_toggle(client, c["id"], "HERBALIST", True)
        log(
            f"labor_toggle HERBALIST on {c.get('name')} id={c['id']}: "
            f"ok={r.ok} reason={r.reason}"
        )
        if r.ok:
            gatherers.append(c["id"])
    assert gatherers, "no gatherer could be given HERBALIST"
    r = actions.designate_gather(client, GATHER_BOX)
    log(
        f"designate_gather {list(GATHER_BOX)}: ok={r.ok} "
        f"reason={r.reason} detail={r.detail}"
    )
    assert r.ok, f"gather designation failed: {r.reason}"
    actions.set_paused(client, False)
    t0 = time.monotonic()
    last_tick = None
    while time.monotonic() - t0 < GATHER_TIMEOUT_S:
        st = observe.collect(client, sections=("status", "jobs", "stocks"))
        tick = st["status"]["year_tick"]
        if last_tick is not None and tick <= last_tick:
            log(f"tick frozen at {tick} — resuming")
            try:
                actions.set_paused(client, False)
            except Exception as exc:  # noqa: BLE001 - poll loop
                log(f"resume failed: {exc!r}")
        last_tick = tick
        stocks_now = st.get("stocks") or {}
        jobs_now = (st.get("jobs") or {}).get("list") or []
        n_gather = sum(1 for j in jobs_now if j.get("type") == "GatherPlants")
        log(
            f"tick {tick}: brewable_stacks="
            f"{stocks_now.get('brewable_stacks')} "
            f"empty_barrels={stocks_now.get('empty_barrels')} "
            f"gather_jobs={n_gather}"
        )
        if (stocks_now.get("brewable_stacks") or 0) >= TARGET_STACKS:
            log(f"gather done: brewable_stacks={stocks_now.get('brewable_stacks')}")
            return dict(stocks_now)
        time.sleep(20)
    raise RuntimeError(f"gather timed out below {TARGET_STACKS} brewable stacks")


def start_daemon():
    cfg = {
        "http_port": HTTP_PORT,
        "df_port": RPC_PORT,
        "display": DISPLAY,
        "df_dir": str(SCRATCH_DF),
        "diary_enabled": False,
        "loop_paused": False,
        "decider": "rule",
        "planner_interval": 10,
    }
    (STATE_DIR / "config.json").write_text(json.dumps(cfg, indent=2))
    env = dict(os.environ)
    env.pop("DFH_AGENT_TOKEN", None)
    r = subprocess.run(
        [
            str(VENV_PY),
            str(WORKTREE / "scripts" / "dfh.py"),
            "start",
            "--state-dir",
            str(STATE_DIR),
            "--port",
            str(HTTP_PORT),
            "--df-port",
            str(RPC_PORT),
            "--display",
            DISPLAY,
            "--no-auth",
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    log(
        f"dfh.py start rc={r.returncode}: {(r.stdout or '').strip()} "
        f"{(r.stderr or '').strip()}"
    )
    if r.returncode != 0:
        raise RuntimeError("dfh.py start failed")
    daemon_pid = int((STATE_DIR / "daemon.pid").read_text().strip())
    log(f"daemon pid={daemon_pid}")
    return daemon_pid


def _journal_rows(after_id: int):
    db = STATE_DIR / "journal.db"
    if not db.exists():
        return []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    try:
        rows = con.execute(
            "SELECT id, tick, kind, detail FROM daemon_events WHERE id > ? ORDER BY id",
            (after_id,),
        ).fetchall()
    finally:
        con.close()
    return [
        {"id": r[0], "tick": r[1], "kind": r[2], "detail": r[3] or ""} for r in rows
    ]


def _http_json(path: str):
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{HTTP_PORT}{path}", timeout=10
        ) as resp:
            return json.loads(resp.read())
    except Exception as exc:  # noqa: BLE001 - liveness probe only
        return {"error": repr(exc)}


def _wait_tick_done(log_path: Path, timeout_s: float = 300) -> int:
    """Wait for the daemon log's first 'tick 1 done' line."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            text = log_path.read_text(errors="replace")
        except OSError:
            text = ""
        if "tick 1 done" in text:
            for line in text.splitlines():
                if "tick 1 done" in line:
                    log(f"daemon tick 1 done: {line.strip()[:200]}")
                    return 1
        time.sleep(5)
    raise RuntimeError("daemon tick 1 did not complete in time")


def main() -> int:
    signal.signal(signal.SIGTERM, _on_term)
    from dfagent_harness import actions, observe

    res: dict = {
        "track": "queue-wait-live-proof",
        "attempt": 2,
        "display": DISPLAY,
        "rpc_port": RPC_PORT,
        "http_port": HTTP_PORT,
        "state_dir": str(STATE_DIR),
    }
    client = None
    daemon_pid = None
    pids = {}
    try:
        client, pids = attach_stack()
        state, still, brewers, stocks = verify_fort(client)
        res["still"] = {"id": still.get("id")}
        res["brewers"] = {str(k): v for k, v in brewers.items()}
        res["stocks_at_start"] = {
            k: stocks.get(k)
            for k in (
                "brewable_stacks",
                "brewable_rotten_stacks",
                "empty_barrels",
                "drink_units",
            )
        }
        res["tick_at_start"] = state["status"]["year_tick"]
        stocks_now = gather_plants(client, state)
        res["stocks_after_gather"] = {
            k: stocks_now.get(k)
            for k in ("brewable_stacks", "empty_barrels", "drink_units")
        }
        # Daemon FIRST, tick 1 done, THEN queue: the daemon's
        # pending clock must start at queue time (attempt-1 lesson).
        daemon_pid = start_daemon()
        res["daemon_pid"] = daemon_pid
        _record_stack(pids["df"], pids["xvfb"], daemon_pid)
        _wait_tick_done(STATE_DIR / "daemon.log")
        # The planner may have queued its own brews during tick 1:
        # top the queue up to N_BREWS instead of blindly queueing 5
        # (queue_job's material fail-fast counts already-queued
        # copies). Planner-queued brews are equally valid proof
        # subjects — a queue_wait row for any of them counts.
        st_jobs = observe.collect(client, sections=("jobs", "status"))
        existing = [
            j.get("id")
            for j in (st_jobs.get("jobs") or {}).get("list") or []
            if j.get("type") == "CustomReaction"
            and j.get("reaction") == "BREW_DRINK_FROM_PLANT"
        ]
        log(f"brews already queued at tick 1: {existing}")
        n = min(
            N_BREWS - len(existing),
            int(stocks_now.get("brewable_stacks") or 0) - len(existing),
            int(stocks_now.get("empty_barrels") or 0) - len(existing),
        )
        job_ids = list(existing)
        if n < 0:
            n = 0
        if len(existing) + n < 4:
            res["outcome"] = "blocked_not_enough_brews"
            res["affordable_brews"] = len(existing) + n
            log(f"BLOCKED: only {len(existing) + n} brews in queue")
            _save_results(res)
            return 2
        if n > 0:
            q = actions.queue_job(client, building_id=still["id"], job="brew", count=n)
            assert q.ok, q.reason
            job_ids += list(q.detail["job_ids"])
        log(
            f"brew queue at still #{still['id']}: jobs {job_ids} "
            f"({len(existing)} planner + {n} mine)"
        )
        res["queued_job_ids"] = job_ids
        tick_now = st_jobs["status"]["year_tick"]
        res["queued_at_tick"] = tick_now
        t0 = time.monotonic()
        last_id = 0
        last_status = 0.0
        wait_rows: list[dict] = []
        stuck_rows: list[dict] = []
        success = False
        drained = False
        while time.monotonic() - t0 < TIMEOUT_S:
            for e in _journal_rows(last_id):
                last_id = max(last_id, e["id"])
                if e["kind"] in ("job_stuck", "job_queue_wait"):
                    log(
                        f"journal id={e['id']} tick={e['tick']} "
                        f"{e['kind']}: {e['detail'][:220]}"
                    )
                if e["kind"] == "job_queue_wait" and any(
                    str(j) in e["detail"] for j in job_ids
                ):
                    wait_rows.append(e)
                if e["kind"] == "job_stuck" and any(
                    str(j) in e["detail"] for j in job_ids
                ):
                    stuck_rows.append(e)
            if wait_rows and not stuck_rows:
                success = True
                break
            if wait_rows and stuck_rows:
                log(
                    "NOTE: both queue_wait and job_stuck rows seen "
                    "for queued brews — continuing to observe"
                )
            if time.monotonic() - last_status > STATUS_EVERY_S:
                last_status = time.monotonic()
                log(f"health: {_http_json('/v1/health')}")
                try:
                    st = observe.collect(client, sections=("status", "jobs"))
                    s = st.get("status") or {}
                    log(
                        f"tick={s.get('year_tick')} paused="
                        f"{s.get('paused')} focus={s.get('focus')} "
                        f"date={s.get('date')}"
                    )
                    res["last_tick_seen"] = s.get("year_tick")
                    live_ids = {
                        j.get("id") for j in (st.get("jobs") or {}).get("list") or []
                    }
                    live_queued = [j for j in job_ids if j in live_ids]
                    log(f"queued brews still listed: {live_queued}")
                    if not live_queued:
                        drained = True
                        if wait_rows and not stuck_rows:
                            success = True
                        elif wait_rows and stuck_rows:
                            log(
                                "queue drained with BOTH row kinds — "
                                "proof's never-job_stuck half fails"
                            )
                        else:
                            log("queue drained with NO queue_wait row")
                        break
                except Exception as exc:  # noqa: BLE001 - poll loop
                    log(f"status collect failed: {exc!r}")
                try:
                    os.kill(daemon_pid, 0)
                except OSError:
                    log("daemon pid is gone — daemon died")
                    break
            time.sleep(POLL_SLEEP_S)
        res["job_queue_wait_rows"] = wait_rows
        res["job_stuck_rows"] = stuck_rows
        res["outcome"] = (
            "proved"
            if success
            else "drained_no_row"
            if drained and not wait_rows
            else "row_but_also_stuck"
            if wait_rows
            else "timeout_no_row"
        )
        res["wall_s"] = round(time.monotonic() - t0, 1)
        log(
            f"outcome={res['outcome']} queue_wait={len(wait_rows)} "
            f"job_stuck={len(stuck_rows)}"
        )
        _save_results(res)
        return 0 if success else 1
    except Exception as exc:  # noqa: BLE001 - driver must report
        log(f"DRIVER FAILED: {exc!r}")
        res["outcome"] = "driver_error"
        res["error"] = repr(exc)
        _save_results(res)
        return 3
    finally:
        try:
            if client is not None:
                actions.set_paused(client, True)
                log("game paused")
        except Exception as exc:  # noqa: BLE001 - best effort
            log(f"pause on exit failed: {exc!r}")
        if daemon_pid is not None:
            r = subprocess.run(
                [
                    str(VENV_PY),
                    str(WORKTREE / "scripts" / "dfh.py"),
                    "stop",
                    "--state-dir",
                    str(STATE_DIR),
                ],
                capture_output=True,
                text=True,
                timeout=180,
            )
            log(f"dfh.py stop rc={r.returncode}: {(r.stdout or '').strip()}")


if __name__ == "__main__":
    raise SystemExit(main())
