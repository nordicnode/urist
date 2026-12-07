#!/usr/bin/env python3
"""prove_brew.py — live scratch proof for stuck-brew-jobs (2026-12-06).

Reproduces the live S2 false-stuck brews on a scratch copy and shows
the fix end to end. Scratch triple :110 / RPC 5010 / HTTP 8796; the
live stack (:99 / 5000 / 8766) and the crash-cluster soak (:107 /
5012 / 8795) are never touched. The LIVE save dir is only ever read.

Modes (run with /home/mikey/urist/.venv/bin/python on his machine):
  leg --code base|worktree   Queue 6 brews at still #25 on a fresh
                             load of the S2 copy, unpause, and run
                             the real Daemon._diagnose_suspended_jobs
                             on live collects until the tail jobs'
                             diagnoses fire, then until the brews
                             complete (or time out). BEFORE (base)
                             must journal job_stuck / not_taken for
                             the brews; AFTER (fix) must journal
                             job_queue_wait and no job_stuck, and
                             the brews must complete.
  probe                      Direct probe_site.lua calls live: True
                             to still #25's footprint, False to a
                             1x1 footprint at a solid tile (found
                             via the harness's own column
                             classifier) — plus the live
                             _stuck_job_reachability sets for the
                             queued brews.
  cap --code base|worktree   planner.decide() on the real collected
                             S2 state with drink forced low IN
                             MEMORY ONLY (the game is never written):
                             base queues 5 per idle still, the fix
                             holds <= 4 total brews with 2 brewers.

Auto-suppress is monkeypatched to a no-op in the leg driver: the
proof is about the VERDICTS, and a suspension at the 4800-tick
threshold would stop the tail brews completing and corrupt the
comparison. The suppression mechanism itself is covered by the
unit/daemon tests, not by this leg. Stated here so the PROOF.md
reader is not misled.

File-only logging (prove_brew.log next to this file). Leaves the
scratch DF running (paused) after each mode; teardown is explicit
via scripts/teardown_scratch.py + the recorded stack file.
"""
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

MAIN = Path("/home/mikey/urist")
WORKTREE = Path("/home/mikey/urist-worktrees/stuck-brew-jobs")
SCRATCH = MAIN / "scratch" / "stuck-brew-jobs"
SCRATCH_DF = SCRATCH / "df"
BASE = SCRATCH / "base"
SAVE_NAME = "s2copy-brew"
# The 03-07 backup is the sick fort (1 brewer, rotten plants):
# queue_wait is unobservable there. PROVE_SAVE names an earlier
# backup (e.g. gen2-region7-00332-0-00338-02-15) for a re-run on
# a healthy fort; the results key + state dir gain a suffix so
# the pairs stay separate.
SAVE_SRC = os.environ.get(
    "PROVE_SAVE", "gen2-region7-00332-0-00338-03-07")
SAVE_SHORT = SAVE_SRC.split("-")[-2] + SAVE_SRC.split("-")[-1]
LEG_SUFFIX = "" if SAVE_SHORT == "0307" else "_" + SAVE_SHORT
DISPLAY = ":110"
RPC_PORT = 5010
HTTP_PORT = 8796
STILL_ID = 25
STILL_RECT = {"x1": 110, "y1": 94, "x2": 112, "y2": 96, "z": 65}
STILL_CENTER = [111, 95, 65]
# Brewers are discovered live in _verify_fort: the morning diagnosis
# had two (Aban 12520 + Ustuth 9322), but Aban is absent from the
# 15:46 PT backup's citizen list — the fort is down to 1 brewer.
# The cap and the probe legs use the discovered set, never this.
N_BREWS = 6
# A full collect takes ~43 s on this fort (units 12.8 s, stocks
# 13.3 s — the Lua helpers run on the game thread and freeze the
# sim while they run), while the clean sim rate is ~108 FPS. A
# collect every 5 s would leave the game frozen ~90% of the wall
# time (measured: ~3 ticks/s during the first leg attempt). The
# diagnoser needs only these five sections, and a 30 s sleep
# between collects leaves ~3240 ticks of running per interval —
# plenty of resolution for a 2400-tick gate.
DIAG_SECTIONS = ("status", "jobs", "units", "buildings", "stocks")
SAMPLE_SLEEP_S = 30
DIAG_TIMEOUT_S = 600
DONE_TIMEOUT_S = 900

LOG = Path(__file__).resolve().parent / "prove_brew.log"
RESULTS = Path(__file__).resolve().parent / "prove_brew_results.json"


def log(msg: str) -> None:
    line = f"[{datetime.now(timezone.utc):%H:%M:%S}] {msg}"
    print(line, flush=True)
    with LOG.open("a") as fh:
        fh.write(line + "\n")


def _detach() -> None:
    import signal
    signal.signal(signal.SIGHUP, signal.SIG_IGN)


def _results() -> dict:
    if RESULTS.exists():
        return json.loads(RESULTS.read_text())
    return {}


def _jsonable(obj):
    """Normalize for json.dumps: any non-string key becomes its
    str, tuples become lists — a save must never die on a key."""
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    return obj


def _save_results(data: dict) -> None:
    RESULTS.write_text(json.dumps(_jsonable(data), indent=2))


def _load_code(code: str):
    """Put the leg's src + scripts first on sys.path and import rf."""
    if code == "base":
        src, scripts = BASE / "src", BASE / "scripts"
    else:
        src, scripts = WORKTREE / "src", WORKTREE / "scripts"
    for p in (str(src), str(scripts)):
        if p not in sys.path:
            sys.path.insert(0, p)
    spec = importlib.util.spec_from_file_location(
        "rf_leg", scripts / "reload_fort.py")
    rf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rf)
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
    out = subprocess.run(["pgrep", "-f", pattern], capture_output=True,
                         text=True)
    pids = [int(p) for p in out.stdout.split() if p.strip().isdigit()]
    return pids[0] if pids else None


def ensure_stack(rf) -> tuple:
    """Copy the DF tree + S2 backup (first run only), start Xvfb:110
    + DF, load the save copy, pause. Returns (client, pids)."""
    if not SCRATCH_DF.exists():
        src_df = MAIN / "scratch" / "m2-embark" / "df"
        log(f"copying DF tree {src_df} -> {SCRATCH_DF} (2.7 GB)")
        shutil.copytree(src_df, SCRATCH_DF)
        cfg = SCRATCH_DF / "dfhack-config" / "remote-server.json"
        cfg.write_text('{\n\t"allow_remote" : false,\n\t"port" : 5010\n}\n')
        log("remote-server.json set to port 5010")
    # Pinned: both legs must load the IDENTICAL save, so the
    # before/after comparison is clean even if the live fort
    # writes a newer backup mid-proof.
    src_save = (MAIN / "third_party" / "df_47_05" / "data" / "save"
                / SAVE_SRC)
    dst_save = SCRATCH_DF / "data" / "save" / SAVE_NAME
    if dst_save.exists():
        shutil.rmtree(dst_save)
    shutil.copytree(src_save, dst_save)
    log(f"copied {src_save.name} -> {SAVE_NAME}")
    xvfb_pid = _pid_for("Xvfb :110 ")
    if xvfb_pid is None:
        xvfb_pid = subprocess.Popen(
            ["Xvfb", ":110", "-screen", "0", "1024x768x24"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True,
            preexec_fn=_detach).pid
        log(f"started Xvfb :110 pid={xvfb_pid}")
        time.sleep(2)
    else:
        log(f"Xvfb :110 already running pid={xvfb_pid}")
    env = rf.launch_env()
    assert env.get("SDL_VIDEODRIVER") == "x11", "fix did not pin x11"
    env["DISPLAY"] = DISPLAY
    killed = rf.kill_df(SCRATCH_DF)
    log(f"killed stale scratch DF pids: {killed}")
    time.sleep(2)
    dflog = open(MAIN / "logs" / "dfhack-scratch-stuck-brew.log", "ab")
    df_proc = subprocess.Popen(
        ["./dfhack"], cwd=SCRATCH_DF, env=env,
        stdin=subprocess.DEVNULL, stdout=dflog,
        stderr=subprocess.STDOUT, start_new_session=True,
        preexec_fn=_detach)
    log(f"started DF pid={df_proc.pid}")
    client = wait_rpc(RPC_PORT)
    log("RPC 5010 up; skipping intro, loading copy")
    rf.send_space(client)
    time.sleep(2)
    client.run_command("load-save", SAVE_NAME)
    state = rf.wait_fort(client)
    st = state.get("status") or {}
    log(f"loaded: focus={st.get('focus')} date={st.get('date')} "
        f"paused={st.get('paused')} citizens="
        f"{(st.get('population') or {}).get('citizens')}")
    from dfagent_harness import actions
    if not st.get("paused"):
        actions.set_paused(client, True)
    assert actions.get_paused(client) is True
    # Record the stack (daemon pid None: no daemon process runs —
    # the driver drives the Daemon class in-process).
    state_dir = SCRATCH / "driver-state"
    state_dir.mkdir(parents=True, exist_ok=True)
    stack_out = SCRATCH / "stack.json"
    subprocess.run([
        "/home/mikey/urist/.venv/bin/python",
        str(WORKTREE / "scripts" / "teardown_scratch.py"), "record",
        "--track", "stuck-brew-jobs", "--df-dir", str(SCRATCH_DF),
        "--state-dir", str(state_dir), "--display", DISPLAY,
        "--http-port", str(HTTP_PORT), "--df-port", str(RPC_PORT),
        "--df-pid", str(df_proc.pid), "--xvfb-pid", str(xvfb_pid),
        "--out", str(stack_out)], check=False)
    log(f"stack recorded: {stack_out}")
    return client, {"df": df_proc.pid, "xvfb": xvfb_pid}


def _brew_jobs(state, job_ids):
    jobs = (state.get("jobs") or {}).get("list") or []
    return [j for j in jobs if j.get("id") in set(job_ids)]


def _verify_fort(client, sections=None):
    """Still #25, the live brewers, stocks — the live shape.
    Returns (state, brewers {id: name}). ``sections`` restricts
    the collect (the leg passes DIAG_SECTIONS: a full collect
    takes ~43 s and freezes the sim); None means the default
    full collect."""
    from dfagent_harness import observe
    if sections is None:
        state = observe.collect(client)
    else:
        state = observe.collect(client, sections=sections)
    buildings = (state.get("buildings") or {}).get("list") or []
    still = next((b for b in buildings if b.get("id") == STILL_ID),
                 None)
    assert still is not None, "still #25 missing from this save"
    assert still.get("subtype") == "Still", still
    assert (still.get("x1"), still.get("y1"), still.get("x2"),
            still.get("y2"), still.get("z")) == (
                STILL_RECT["x1"], STILL_RECT["y1"], STILL_RECT["x2"],
                STILL_RECT["y2"], STILL_RECT["z"]), still
    citizens = (state.get("units") or {}).get("citizens") or []
    brewers = {c.get("id"): c.get("name") for c in citizens
               if "BREWER" in (c.get("labors") or [])}
    assert brewers, "no BREWER holder in this save"
    for uid, name in brewers.items():
        c = next(x for x in citizens if x.get("id") == uid)
        log(f"brewer {name} id={uid} idle={c.get('idle')} "
            f"job={c.get('job')}")
    stocks = state.get("stocks") or {}
    log(f"stocks: brewable_stacks={stocks.get('brewable_stacks')} "
        f"brewable_plants={stocks.get('brewable_plants')} "
        f"empty_barrels={stocks.get('empty_barrels')} "
        f"drink={stocks.get('drink_units')}")
    return state, brewers


def _make_daemon(code: str, state_dir: Path):
    from dfagent_harness.daemon import Daemon, DaemonConfig
    return Daemon(config=DaemonConfig(), state_dir=state_dir)


def cmd_leg(code: str) -> int:
    rf = _load_code(code)
    from dfagent_harness import actions, observe
    results = _results()
    key = f"leg_{code}{LEG_SUFFIX}"
    client, _pids = ensure_stack(rf)
    state, brewers = _verify_fort(client, sections=DIAG_SECTIONS)
    stocks = state.get("stocks") or {}
    n = min(N_BREWS, int(stocks.get("brewable_stacks") or 0),
            int(stocks.get("empty_barrels") or 0))
    assert n >= 4, f"only {n} brews affordable — cannot reproduce"
    res = actions.queue_job(client, building_id=STILL_ID, job="brew",
                            count=n)
    assert res.ok, res.reason
    job_ids = list(res.detail["job_ids"])
    log(f"queued {n} brews at still #25: jobs {job_ids}")
    leg = {"code": code, "queued_job_ids": job_ids,
           "queued_at_tick": state["status"]["year_tick"],
           "brewers": brewers, "still": STILL_ID}
    state_dir = SCRATCH / f"{key}-state"
    # A clean journal per run: the daemon appends to journal.db,
    # so a reused state dir would mix two legs' rows.
    if state_dir.exists():
        shutil.rmtree(state_dir)
    daemon = _make_daemon(code, state_dir)
    daemon.client = client
    # The proof is about verdicts, not suppression (see module
    # docstring): keep the queue intact past the 4800 threshold.
    daemon._auto_suppress_stuck_jobs = lambda state: None
    actions.set_paused(client, False)
    assert actions.get_paused(client) is False
    log("unpaused; diagnosing on live collects")
    t0 = time.monotonic()
    tick0 = None
    last_tick = None
    diagnosed: set[int] = set()
    diag_done = False
    done = False
    seen_events: set[tuple] = set()
    frozen_samples = 0
    resumes = 0
    while time.monotonic() - t0 < DIAG_TIMEOUT_S + DONE_TIMEOUT_S:
        try:
            state = observe.collect(client, sections=DIAG_SECTIONS)
        except Exception as exc:  # noqa: BLE001 - a crash ends the leg
            log(f"collect failed: {exc!r} — DF may have crashed")
            break
        tick = state["status"]["year_tick"]
        if tick0 is None:
            tick0 = tick
        # Tick-freeze detection (BEFORE leg lesson): the game
        # auto-pauses (a death announcement freezes it) and the
        # driver would otherwise collect a frozen state forever
        # while the brews never drain. A frozen tick while the
        # game should be running resumes it, and the resume is
        # counted in the results.
        if last_tick is not None and tick <= last_tick:
            frozen_samples += 1
            log(f"tick frozen at {tick} (sample {frozen_samples}) — "
                f"resuming")
            try:
                actions.set_paused(client, False)
                resumes += 1
            except Exception as exc:  # noqa: BLE001 - log and retry
                log(f"resume failed: {exc!r}")
        last_tick = tick
        stocks_now = state.get("stocks") or {}
        log(f"tick {tick}: brewable_stacks="
            f"{stocks_now.get('brewable_stacks')} drink="
            f"{stocks_now.get('drink_units')}")
        daemon._diagnose_suspended_jobs(state)
        # recent_events is newest-first: track by (kind, tick,
        # detail) so each journal row is logged once.
        events = daemon.journal.recent_events(limit=200)
        for e in events:
            evkey = (e["kind"], e["tick"], e["detail"])
            if e["kind"] in ("job_stuck", "job_queue_wait") \
                    and evkey not in seen_events:
                seen_events.add(evkey)
                log(f"tick {tick}: {e['kind']}: {e['detail'][:200]}")
        live = _brew_jobs(state, job_ids)
        live_ids = {j.get("id") for j in live}
        stuck_rows = [e for e in events
                      if e["kind"] == "job_stuck"
                      and any(str(j) in e["detail"] for j in job_ids)]
        wait_rows = [e for e in events
                     if e["kind"] == "job_queue_wait"
                     and any(str(j) in e["detail"] for j in job_ids)]
        diagnosed |= {j for j in job_ids
                      if any(str(j) in e["detail"]
                             for e in stuck_rows + wait_rows)}
        if not diag_done and len(diagnosed) == len(job_ids):
            diag_done = True
            leg["diagnosed_at_tick"] = tick
            leg["diagnosed_wall_s"] = round(time.monotonic() - t0, 1)
            leg["job_stuck_rows"] = len(stuck_rows)
            leg["job_queue_wait_rows"] = len(wait_rows)
            log(f"all {len(job_ids)} brews diagnosed at tick {tick} "
                f"({leg['diagnosed_wall_s']}s wall): "
                f"stuck={len(stuck_rows)} queue_wait={len(wait_rows)}")
        if diag_done and not live_ids:
            done = True
            leg["completed_at_tick"] = tick
            leg["completed_wall_s"] = round(time.monotonic() - t0, 1)
            log(f"all {len(job_ids)} brews completed at tick {tick} "
                f"({leg['completed_wall_s']}s wall)")
            break
        # Early exit (2026-12-06): a brew that is worked from the
        # start and completes never sits unassigned, so it never
        # appears in a verdict row and the strict all-6 diag_done
        # never fires — the leg would burn the full timeout after
        # the queue already drained. Once the queue is gone and at
        # least one verdict was recorded, the evidence is in.
        if not live_ids and diagnosed:
            done = True
            leg["completed_at_tick"] = tick
            leg["completed_wall_s"] = round(time.monotonic() - t0, 1)
            log(f"queue drained at tick {tick} with "
                f"{len(diagnosed)}/{len(job_ids)} brews diagnosed "
                f"({leg['completed_wall_s']}s wall)")
            break
        if diag_done and time.monotonic() - t0 > DIAG_TIMEOUT_S + 900:
            break
        # A full collect freezes the sim for ~28 s (the section
        # Lua runs on the game thread); sleep 30 s between samples
        # so the game actually runs (~3240 ticks per interval at
        # the measured ~108 FPS).
        time.sleep(SAMPLE_SLEEP_S)
    actions.set_paused(client, True)
    events = daemon.journal.recent_events(limit=200)
    leg["done"] = done
    leg["diag_done"] = diag_done
    leg["frozen_samples"] = frozen_samples
    leg["resumes"] = resumes
    leg["final_tick"] = last_tick
    leg["ticks_elapsed"] = (last_tick - tick0) if (
        tick0 is not None and last_tick is not None) else None
    leg["job_stuck_details"] = [
        e["detail"] for e in events if e["kind"] == "job_stuck"]
    leg["job_queue_wait_details"] = [
        e["detail"] for e in events if e["kind"] == "job_queue_wait"]
    leg["job_ids_diagnosed"] = sorted(diagnosed)
    results[key] = leg
    _save_results(results)
    daemon.journal.close()
    daemon.store.close()
    log(f"LEG {code} done: diag_done={diag_done} done={done} "
        f"stuck={len(leg['job_stuck_details'])} "
        f"queue_wait={len(leg['job_queue_wait_details'])}")
    return 0 if (diag_done and done) else 1


def cmd_probe() -> int:
    rf = _load_code("worktree")
    from dfagent_harness import actions, observe
    from dfagent_harness.actions import _run_helper
    from dfagent_harness import digging
    results = _results()
    client, _pids = ensure_stack(rf)
    state, brewers = _verify_fort(client, sections=DIAG_SECTIONS)
    # (a) Reachable: from each brewer to still #25's footprint.
    citizens = (state.get("units") or {}).get("citizens") or []
    probe: dict = {}
    for uid, name in brewers.items():
        c = next(x for x in citizens if x.get("id") == uid)
        pos = c.get("pos")
        out = _run_helper(client, "probe_site.lua",
                          {"x": STILL_RECT["x1"], "y": STILL_RECT["y1"],
                           "z": STILL_RECT["z"], "width": 3, "height": 3,
                           "from_x": pos[0], "from_y": pos[1],
                           "from_z": pos[2]})
        probe[f"still25_from_{uid}"] = out.get("reachable")
        log(f"probe still #25 from {name} {pos}: "
            f"reachable={out.get('reachable')}")
    # (b) Unreachable: a 1x1 footprint at a solid tile. Scan
    # columns near the fort at z=65 for a solid class ("stone" or
    # "soil" — undug, unwalkable).
    rock = None
    for x in range(60, 170, 10):
        for y in range(60, 170, 10):
            classes = digging.column_classes_at(client, x, y, [65])
            if (classes.get(65) or "") in ("stone", "soil"):
                rock = (x, y, 65)
                break
        if rock:
            break
    assert rock is not None, "no solid tile found near the fort"
    log(f"solid tile ({classes.get(65)}): {rock}")
    first_brewer = next(iter(brewers))
    c0 = next(x for x in citizens if x.get("id") == first_brewer)
    pos = c0.get("pos")
    out = _run_helper(client, "probe_site.lua",
                      {"x": rock[0], "y": rock[1], "z": rock[2],
                       "width": 1, "height": 1,
                       "from_x": pos[0], "from_y": pos[1],
                       "from_z": pos[2]})
    probe["solid_tile"] = {"pos": list(rock),
                           "class": classes.get(65),
                           "reachable": out.get("reachable")}
    log(f"probe solid tile {rock} from {pos}: "
        f"reachable={out.get('reachable')}")
    # (c) The daemon's own reachability on the live state: queue
    # 6 brews (the AFTER leg's shape — the tail survives: with 2,
    # Ustuth claimed-and-cancelled both before the first sample),
    # prime the diagnoser, then read the sets.
    res = actions.queue_job(client, building_id=STILL_ID, job="brew",
                            count=6)
    assert res.ok, res.reason
    job_ids = list(res.detail["job_ids"])
    log(f"queued probe brews: {job_ids}")
    state_dir = SCRATCH / "probe-state"
    if state_dir.exists():
        shutil.rmtree(state_dir)
    daemon = _make_daemon("worktree", state_dir)
    daemon.client = client
    daemon._auto_suppress_stuck_jobs = lambda state: None
    state = observe.collect(client, sections=DIAG_SECTIONS)
    daemon._suspended_jobs.probe_candidates(state)
    # The age gate is 2400 ticks (~22 s running at ~108 FPS).
    # The game loads PAUSED: unpause so the queued brews age
    # past the gate (the first probe run forgot this and the
    # daemon returned empty sets for brews that had never aged).
    # Then retry for an idle-holder window: probe_candidates
    # needs at least one idle BREWER holder, and Ustuth may be
    # working a brew (or a need) when the first attempt lands.
    actions.set_paused(client, False)
    time.sleep(25)
    reachable: set = set()
    probed: set = set()
    listed: list = []
    for attempt in range(4):
        state = observe.collect(client, sections=DIAG_SECTIONS)
        live_ids = {j.get("id") for j in
                    (state.get("jobs") or {}).get("jobs") or []}
        listed = sorted(set(job_ids) & live_ids)
        if not listed:
            log(f"probe attempt {attempt}: no queued brews listed "
                f"(cancelled/completed)")
            break
        citizens = (state.get("units") or {}).get("citizens") or []
        ustuth = next((c for c in citizens
                       if c.get("id") == first_brewer), None)
        log(f"probe attempt {attempt}: listed={listed} "
            f"Ustuth idle={(ustuth or {}).get('idle')} "
            f"job={(ustuth or {}).get('job')}")
        reachable, probed = daemon._stuck_job_reachability(state)
        if set(listed) <= set(reachable):
            break
        time.sleep(15)
    probe["daemon_listed_at_probe"] = listed
    probe["daemon_reachable_for_queued_brews"] = sorted(reachable)
    probe["daemon_probed_for_queued_brews"] = sorted(probed)
    probe["queued_job_ids"] = job_ids
    log(f"daemon reachability for queued brews {job_ids}: "
        f"reachable={sorted(reachable)} probed={sorted(probed)}")
    results["probe"] = probe
    _save_results(results)
    daemon.journal.close()
    daemon.store.close()
    actions.set_paused(client, True)
    ok = (all(probe.get(f"still25_from_{uid}") is True
               for uid in brewers)
          and probe["solid_tile"]["reachable"] is False
          and probe.get("daemon_listed_at_probe")
          and set(probe["daemon_listed_at_probe"]) <= set(reachable)
          and not (set(probe["daemon_listed_at_probe"])
                   & set(probed)))
    log(f"PROBE {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


def cmd_cap(code: str) -> int:
    rf = _load_code(code)
    from dfagent_harness import observe, planner
    results = _results()
    client, _pids = ensure_stack(rf)
    state, brewers = _verify_fort(client)
    # In-memory only: drink forced low so the brew branch runs.
    # The game is never written; this is the real collected S2
    # state (real brewers, real stills, real stocks) with one
    # field varied to reach the decision.
    import copy as _copy
    trial = _copy.deepcopy(state)
    trial["stocks"]["drink_units"] = 2
    decisions = planner.decide(trial)
    brews = [d for d in decisions if d.goal_key == "drink:brew"]
    total = sum(d.kwargs.get("count", 0) for d in brews)
    cap = {"code": code,
           "brewers": [c.get("name") for c in
                       (state.get("units") or {}).get("citizens") or []
                       if "BREWER" in (c.get("labors") or [])],
           "brew_decisions": [
               {"building_id": d.kwargs.get("building_id"),
                "count": d.kwargs.get("count")} for d in brews],
           "total_brews": total}
    log(f"CAP {code}: brewers={cap['brewers']} "
        f"brews={cap['brew_decisions']} total={total}")
    results[f"cap_{code}"] = cap
    _save_results(results)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="mode", required=True)
    p_leg = sub.add_parser("leg")
    p_leg.add_argument("--code", choices=["base", "worktree"],
                       required=True)
    sub.add_parser("probe")
    p_cap = sub.add_parser("cap")
    p_cap.add_argument("--code", choices=["base", "worktree"],
                       required=True)
    args = ap.parse_args()
    if args.mode == "leg":
        return cmd_leg(args.code)
    if args.mode == "probe":
        return cmd_probe()
    return cmd_cap(args.code)


if __name__ == "__main__":
    raise SystemExit(main())
