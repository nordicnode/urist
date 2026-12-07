#!/usr/bin/env python3
"""prove_queue_wait.py — live scratch proof for queue_wait (2026-12-06).

The stuck-brew-jobs fix (merged b53e64e) added a ``queue_wait``
cause: a brew job whose sibling is being worked at the same still
journals as ``job_queue_wait``, never ``job_stuck``. It never fired
live (0 rows in all 4 proof legs) because the brewable plants on
both proof backups were rotten. This driver runs a VM scratch fort
with FRESH brewable plants — the clean base save
``region2-00125-04-01-clean`` — and makes the REAL daemon process
(rule decider, planner loop running) produce a live
``job_queue_wait`` row.

Scratch triple: Xvfb :107 / RPC 5010 / HTTP 8795. The live stack
(:99 / 5000 / 8766) is on Mikey's machine (asleep) and is never
touched; nothing here runs on his machine at all.

Phases (run with the repo .venv python, cwd = this worktree):
  setup   copy DF tree + clean save, start Xvfb :107 + DF, load the
          save paused, record the stack (teardown_scratch.py).
  verify  live collect: still(s), BREWER holders, brewable stocks.
          Fails loudly when the fort cannot brew (blocker, not a
          fake row).
  queue   queue 3 brews at the new still via actions.queue_job
          (3 fresh brewable stacks on the clean base).
  daemon  start the real daemon process (dfh.py start, rule
          decider, loop running, diary off) on HTTP 8795.
  poll    watch the daemon's journal.db (daemon_events table) for
          a job_queue_wait row naming a queued brew job, and
          confirm no job_stuck row names the same job. Timeout
          120 min wall.
  finish  pause the game, stop the daemon, write results JSON.

File-only logging (prove_queue_wait.log next to this file). The
driver leaves the scratch DF up (paused) and the daemon stopped
after finish; teardown is explicit via teardown_scratch.py +
the recorded stack file.
"""

import argparse
import importlib.util
import json
import os
import shutil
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
STATE_DIR = SCRATCH / "driver-state"
SAVE_NAME = "region2-00125-04-01"
CLEAN_SRC = MAIN / "saves-clean" / "region2-00125-04-01-clean"
DISPLAY = ":107"
RPC_PORT = 5010
HTTP_PORT = 8795
N_BREWS = 3  # 3 fresh stacks on the clean base: 1 running + 1 past
# the 2400-tick gate while the 2nd runs + the tail waiter.
POLL_SLEEP_S = 15
STATUS_EVERY_S = 60
TIMEOUT_S = 120 * 60

LOG = Path(__file__).resolve().parent / "prove_queue_wait.log"
RESULTS = Path(__file__).resolve().parent / "prove_queue_wait_results.json"
STACK_OUT = SCRATCH / "stack.json"

for p in (str(WORKTREE / "src"), str(WORKTREE / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)


def log(msg: str) -> None:
    line = f"[{datetime.now(timezone.utc):%H:%M:%S}] {msg}"
    print(line, flush=True)
    with LOG.open("a") as fh:
        fh.write(line + "\n")


def _detach() -> None:
    signal.signal(signal.SIGHUP, signal.SIG_IGN)


def _save_results(data: dict) -> None:
    RESULTS.write_text(json.dumps(data, indent=2, default=str))


def _load_rf():
    spec = importlib.util.spec_from_file_location(
        "rf_qw", WORKTREE / "scripts" / "reload_fort.py"
    )
    rf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rf)
    # HARNESS is the MAIN repo, not the worktree: reload_fort
    # resolves the deblibs LD_LIBRARY_PATH (libSDL etc.) under
    # <HARNESS>/scratch/deblibs, and the worktree has no scratch/
    # (gitignored) — with HARNESS=WORKTREE the lookup returns None
    # and DF dies on libSDL-1.2.so.0 (observed 2026-12-07 after a
    # runtime restart wiped whatever LD_LIBRARY_PATH the earlier
    # runs had inherited). DF_DIR/SAVE_DIR still point at the
    # scratch DF below; only the deblibs/logs root is MAIN.
    rf.HARNESS = MAIN
    rf.DF_DIR = SCRATCH_DF
    rf.SAVE_DIR = SCRATCH_DF / "data" / "save"
    return rf


def wait_rpc(port: int, timeout: int = 180):
    from dfhack_rpc import DFHackClient

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            c = DFHackClient("127.0.0.1", port, timeout=10.0)
            c.connect()
            return c
        except Exception:
            time.sleep(2)
    raise RuntimeError(f"RPC {port} did not come up")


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


def setup_stack(rf):
    """Copy DF tree + clean save, start Xvfb + DF, load save paused."""
    if not SCRATCH_DF.exists():
        src_df = MAIN / "scratch" / "m2-embark" / "df"
        log(f"copying DF tree {src_df} -> {SCRATCH_DF}")
        shutil.copytree(src_df, SCRATCH_DF)
        cfg = SCRATCH_DF / "dfhack-config" / "remote-server.json"
        cfg.write_text('{\n\t"allow_remote" : false,\n\t"port" : 5010\n}\n')
        log("remote-server.json set to port 5010")
    dst_save = SCRATCH_DF / "data" / "save" / SAVE_NAME
    if dst_save.exists():
        shutil.rmtree(dst_save)
    shutil.copytree(CLEAN_SRC, dst_save)
    log(f"copied clean save -> {SAVE_NAME}")
    xvfb_pid = _pid_for("Xvfb :107 ")
    if xvfb_pid is None:
        xvfb_pid = subprocess.Popen(
            ["Xvfb", ":107", "-screen", "0", "1024x768x24"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            preexec_fn=_detach,
        ).pid
        log(f"started Xvfb :107 pid={xvfb_pid}")
        time.sleep(2)
    else:
        log(f"Xvfb :107 already running pid={xvfb_pid}")
    env = rf.launch_env()
    assert env.get("SDL_VIDEODRIVER") == "x11", "fix did not pin x11"
    # Fail fast when the deblibs path is missing: without it DF
    # dies on libSDL-1.2.so.0 and wait_rpc burns its 180 s.
    if "libsdl1.2debian" not in env.get("LD_LIBRARY_PATH", ""):
        raise RuntimeError(
            "deblibs LD_LIBRARY_PATH missing from launch_env — "
            "DF cannot load libSDL (check rf.HARNESS)"
        )
    env["DISPLAY"] = DISPLAY
    killed = rf.kill_df(SCRATCH_DF)
    log(f"killed stale scratch DF pids: {killed}")
    time.sleep(2)
    dflog = open(SCRATCH / "dfhack-scratch-queue-wait.log", "ab")
    df_proc = subprocess.Popen(
        ["./dfhack"],
        cwd=SCRATCH_DF,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=dflog,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        preexec_fn=_detach,
    )
    log(f"started DF pid={df_proc.pid}")
    client = wait_rpc(RPC_PORT)
    log("RPC 5010 up; skipping intro, loading save")
    rf.send_space(client)
    time.sleep(2)
    client.run_command("load-save", SAVE_NAME)
    state = rf.wait_fort(client)
    st = state.get("status") or {}
    log(
        f"loaded: focus={st.get('focus')} date={st.get('date')} "
        f"paused={st.get('paused')} citizens="
        f"{(st.get('population') or {}).get('citizens')} "
        f"tick={st.get('year_tick')}"
    )
    from dfagent_harness import actions

    if not st.get("paused"):
        actions.set_paused(client, True)
    assert actions.get_paused(client) is True
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    _record_stack(df_proc.pid, xvfb_pid)
    log(f"stack recorded: {STACK_OUT}")
    return client, {"df": df_proc.pid, "xvfb": xvfb_pid}


def verify_fort(client):
    """Still(s), BREWER holders, brewable stocks — live."""
    from dfagent_harness import observe

    state = observe.collect(
        client, sections=("status", "jobs", "units", "buildings", "stocks")
    )
    buildings = (state.get("buildings") or {}).get("list") or []
    stills = [b for b in buildings if b.get("subtype") == "Still"]
    still_txt = [
        (b.get("id"), b.get("x1"), b.get("y1"), b.get("z"), b.get("stage"))
        for b in stills
    ]
    log(f"stills: {still_txt}")
    # No assert: the clean base has no still (verified live) — the
    # driver builds one in prepare().
    citizens = (state.get("units") or {}).get("citizens") or []
    brewers = {
        c.get("id"): c.get("name")
        for c in citizens
        if "BREWER" in (c.get("labors") or [])
    }
    log(f"brewers: {brewers}")
    assert brewers, "no BREWER holder in this save"
    for uid, name in brewers.items():
        c = next(x for x in citizens if x.get("id") == uid)
        log(f"brewer {name} id={uid} idle={c.get('idle')} job={c.get('job')}")
    stocks = state.get("stocks") or {}
    log(
        f"stocks: brewable_stacks={stocks.get('brewable_stacks')} "
        f"brewable_plants={stocks.get('brewable_plants')} "
        f"brewable_rotten_stacks={stocks.get('brewable_rotten_stacks')} "
        f"empty_barrels={stocks.get('empty_barrels')} "
        f"drink={stocks.get('drink_units')}"
    )
    try:
        fps = observe.measure_fps(client, sample_seconds=10)
        log(f"measured FPS: {fps}")
    except Exception as exc:  # noqa: BLE001 - informational only
        log(f"measure_fps unavailable: {exc!r}")
        fps = None
    return state, stills, brewers, stocks, fps


def prepare_still_and_barrels(client, state, stills):
    """Build a still (the clean base has none) and make spare barrels.

    A Brew job's material check needs empty_barrels >= 1, so with
    only the fort's 2 empty barrels the 3rd queued brew would read
    no_material while a sibling runs instead of queue_wait. Four
    MakeBarrel jobs at the Carpenters shop fix that with real game
    actions (wood 123 on hand, CARPENTER holder idle at load).
    The still has no own-construction-labor gate (VG-55: built by
    a labor-less dwarf). Returns (still_id, still_pos).
    """
    from dfagent_harness import actions, observe, placement

    buildings = (state.get("buildings") or {}).get("list") or []
    carp = next((b for b in buildings if b.get("subtype") == "Carpenters"), None)
    assert carp is not None, "no Carpenters workshop to make barrels"
    if stills:
        still = stills[0]
        log(f"still already present: id={still.get('id')}")
    else:
        cits = (state.get("units") or {}).get("citizens") or []
        cx = sum((b.get("x1") + b.get("x2")) // 2 for b in buildings) // len(buildings)
        cy = sum((b.get("y1") + b.get("y2")) // 2 for b in buildings) // len(buildings)
        cz = buildings[0].get("z")
        from_pos = tuple(cits[0].get("pos"))
        site = (95, 107, cz)  # probe-verified live fallback
        try:
            found = placement.find_sites(
                client,
                "workshop",
                3,
                3,
                (cx, cy),
                cz,
                from_pos,
                limit=3,
                search_radius=20,
            )
            sites = (found or {}).get("sites") or []
            if sites:
                site = tuple(sites[0]["pos"])
        except Exception as exc:  # noqa: BLE001 - fallback stands
            log(f"find_sites failed, using probed site: {exc!r}")
        log(f"building still at {site} (build_workshop unpauses)")
        still = None
        for attempt in (1, 2, 3):
            try:
                res = actions.build_workshop(client, "still", site)
                log(
                    f"build_workshop still: ok={res.ok} reason="
                    f"{res.reason} detail={res.detail}"
                )
                assert res.ok, f"still build failed: {res.reason}"
                still = {"id": res.detail.get("building_id"), "pos": list(site)}
                break
            except Exception as exc:  # noqa: BLE001 - retry below
                log(
                    f"still build attempt {attempt} failed: {exc!r} — "
                    f"re-reading live buildings (the build may have "
                    f"landed and only the read-back timed out)"
                )
                try:
                    st2 = observe.collect(client, sections=("buildings",))
                    found = next(
                        (
                            b
                            for b in (st2.get("buildings") or {}).get("list") or []
                            if b.get("subtype") == "Still"
                        ),
                        None,
                    )
                except Exception as exc2:  # noqa: BLE001 - retry
                    log(f"buildings re-read failed: {exc2!r}")
                    found = None
                if found is not None:
                    log(
                        f"still #{found.get('id')} present despite "
                        f"build error — proceeding"
                    )
                    still = found
                    break
                if attempt == 3:
                    raise
                time.sleep(5)
        assert still is not None
    # Spare barrels: queue first (game still paused is fine — the
    # jobs sit until the build unpauses it), then wait for them.
    q = actions.queue_job(client, building_id=carp["id"], job="make_barrel", count=4)
    assert q.ok, q.reason
    barrel_jobs = list(q.detail["job_ids"])
    log(f"queued 4 make_barrel at Carpenters #{carp['id']}: jobs {barrel_jobs}")
    t0 = time.monotonic()
    last_tick = None
    while time.monotonic() - t0 < 30 * 60:
        st = observe.collect(client, sections=("status", "jobs", "buildings", "stocks"))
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
        live_barrels = [j for j in jobs_now if j.get("id") in set(barrel_jobs)]
        blds = (st.get("buildings") or {}).get("list") or []
        still_now = next((b for b in blds if b.get("subtype") == "Still"), None)
        log(
            f"tick {tick}: empty_barrels="
            f"{stocks_now.get('empty_barrels')} barrel jobs live="
            f"{len(live_barrels)} still={'yes id=' + str(still_now.get('id')) if still_now else 'no'}"
        )
        if (
            still_now is not None
            and not live_barrels
            and (stocks_now.get("empty_barrels") or 0) >= 5
        ):
            log(
                f"prep done: still #{still_now.get('id')} up, "
                f"empty_barrels={stocks_now.get('empty_barrels')}"
            )
            return still_now.get("id"), (
                still_now.get("x1"),
                still_now.get("y1"),
                still_now.get("z"),
            )
        time.sleep(20)
    raise RuntimeError("prep timed out (still/barrels not ready)")


def _cleanup_state_dir():
    """Stop any daemon the state dir's pid file names, then wipe
    the state dir so the proof journal starts clean.

    A previous driver run can orphan its daemon: SIGTERM does not
    run finally blocks, so a pkill leaves the daemon running on
    the scratch triple (observed 2026-12-06: pid 45076 survived
    and kept ticking against restarted DFs). The game itself is
    restarted from the clean save below, so wiping is safe.
    """
    pid_file = STATE_DIR / "daemon.pid"
    if pid_file.exists():
        try:
            old_pid = int(pid_file.read_text().strip())
        except Exception:  # noqa: BLE001 - no pid to check
            old_pid = None
        try:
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
            log(f"stale daemon stop rc={r.returncode}: {(r.stdout or '').strip()}")
        except Exception as exc:  # noqa: BLE001 - check pid below
            log(f"stale daemon stop failed: {exc!r}")
        if old_pid is not None:
            deadline = time.time() + 15
            while time.time() < deadline:
                try:
                    os.kill(old_pid, 0)
                except OSError:
                    break
                time.sleep(1)
            else:
                raise RuntimeError(
                    f"stale daemon pid {old_pid} still alive after "
                    f"stop — refusing to start over it"
                )
            log(f"stale daemon pid {old_pid} is gone")
    if STATE_DIR.exists():
        shutil.rmtree(STATE_DIR)
    STATE_DIR.mkdir(parents=True, exist_ok=True)


class _Terminated(Exception):
    """SIGTERM received: unwind through finally (pause + stop)."""


def _on_term(signum, frame):  # noqa: ARG001
    raise _Terminated("SIGTERM received")


def start_daemon():
    """Start the real daemon process on the scratch triple."""
    # Pre-write the scratch config: diary off, loop running, rule
    # decider, df_dir = scratch DF. dfh.py start persists its CLI
    # flags over this file (ports/display), the rest survives.
    cfg = {
        "http_port": HTTP_PORT,
        "df_port": RPC_PORT,
        "display": DISPLAY,
        "df_dir": str(SCRATCH_DF),
        "diary_enabled": False,
        "loop_paused": False,
        "decider": "rule",
        # 10 s, not the 30 s default: a planner tick is the only
        # sample the diagnoser gets, and the queue_wait window is
        # ~2800 ticks (~28 s wall at ~95 FPS) — the default
        # ~40 s tick period would give ~1 sample in the window.
        # Sampling cadence, not verdict logic.
        "planner_interval": 10,
    }
    (STATE_DIR / "config.json").write_text(json.dumps(cfg, indent=2))
    env = dict(os.environ)
    if "DFH_AGENT_TOKEN" in env:
        log(
            "WARNING: DFH_AGENT_TOKEN is set — removing for scratch "
            "daemon start so it cannot shadow the scratch token"
        )
        del env["DFH_AGENT_TOKEN"]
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
    pid_file = STATE_DIR / "daemon.pid"
    daemon_pid = int(pid_file.read_text().strip())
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout-min", type=float, default=120)
    args = ap.parse_args()
    timeout_s = args.timeout_min * 60
    # A SIGTERM must unwind through finally (pause the game, stop
    # the daemon) instead of orphaning the daemon — see
    # _cleanup_state_dir.
    signal.signal(signal.SIGTERM, _on_term)
    _cleanup_state_dir()
    rf = _load_rf()
    from dfagent_harness import actions, observe

    res: dict = {
        "track": "queue-wait-live-proof",
        "save": SAVE_NAME,
        "display": DISPLAY,
        "rpc_port": RPC_PORT,
        "http_port": HTTP_PORT,
    }
    client = None
    daemon_pid = None
    pids = {}
    try:
        client, pids = setup_stack(rf)
        state, stills, brewers, stocks, fps = verify_fort(client)
        res["brewers"] = {str(k): v for k, v in brewers.items()}
        res["stocks_at_load"] = {
            k: stocks.get(k)
            for k in (
                "brewable_stacks",
                "brewable_plants",
                "brewable_rotten_stacks",
                "empty_barrels",
                "drink_units",
            )
        }
        res["fps"] = fps
        res["tick_at_load"] = state["status"]["year_tick"]
        still_id, still_pos = prepare_still_and_barrels(client, state, stills)
        res["still"] = {"id": still_id, "pos": list(still_pos)}
        # Re-read stocks after prep: barrels made, plants untouched.
        from dfagent_harness import observe as _obs

        stocks_now = _obs.collect(client, sections=("stocks",)).get("stocks") or {}
        log(
            f"stocks after prep: brewable_stacks="
            f"{stocks_now.get('brewable_stacks')} empty_barrels="
            f"{stocks_now.get('empty_barrels')}"
        )
        res["stocks_after_prep"] = {
            k: stocks_now.get(k)
            for k in (
                "brewable_stacks",
                "brewable_plants",
                "empty_barrels",
                "drink_units",
            )
        }
        n = min(
            N_BREWS,
            int(stocks_now.get("brewable_stacks") or 0),
            int(stocks_now.get("empty_barrels") or 0),
        )
        if n < 3:
            res["outcome"] = "blocked_not_enough_brews"
            res["affordable_brews"] = n
            log(
                f"BLOCKED: only {n} brews affordable — need 3 for a "
                f"wide queue_wait window (1 running + 1 past the "
                f"2400-tick gate + 1 spare)"
            )
            _save_results(res)
            return 2
        q = actions.queue_job(client, building_id=still_id, job="brew", count=n)
        assert q.ok, q.reason
        job_ids = list(q.detail["job_ids"])
        log(f"queued {n} brews at still #{still_id}: jobs {job_ids}")
        res["queued_job_ids"] = job_ids
        res["queued_at_tick"] = state["status"]["year_tick"]
        daemon_pid = start_daemon()
        res["daemon_pid"] = daemon_pid
        _record_stack(pids["df"], pids["xvfb"], daemon_pid)
        # The daemon loop unpauses the game on its first planner
        # tick; confirm it is running rather than assuming.
        t0 = time.monotonic()
        last_id = 0
        last_status = 0.0
        wait_rows: list[dict] = []
        stuck_rows: list[dict] = []
        success = False
        drained = False
        while time.monotonic() - t0 < timeout_s:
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
                # A stuck row for the same job would break the
                # proof's "never job_stuck" half — keep watching:
                # a later queue_wait does not erase it, so note
                # it and keep polling for the full picture.
                log(
                    "NOTE: both queue_wait and job_stuck rows seen "
                    "for queued brews — continuing to observe"
                )
            if time.monotonic() - last_status > STATUS_EVERY_S:
                last_status = time.monotonic()
                h = _http_json("/v1/health")
                log(f"health: {h}")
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
                        # Queue drained: the row either fired or it
                        # never will for this queue — do not idle
                        # out the 120 min timeout.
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
        # Leave the fort paused and the daemon stopped; the stack
        # itself is torn down explicitly afterwards.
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
