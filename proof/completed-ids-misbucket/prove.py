#!/usr/bin/env python
"""Reproduce the _completed_ids cross-type mis-bucket live, pre/post fix.

Shape of the bug (see the brief): ``DiffDetector._completed_ids`` is
keyed by bare job id. A watcher JOB_COMPLETED for job N (type T1) lands
in it; a DIFFERENT-type job later reuses id N and vanishes within 20
polls; the diff buckets the vanished job as "completed" — wrong bucket,
not an absent outcome.

Live firing path (worked out from the code, not assumed): the
corroboration is CONSUMED when the original job's own vanishing is
diffed, so a same-run reload cannot fire it — the entry must arrive
pre-baseline, i.e. via a daemon restart + full watcher-log replay
(unseeded detector corroborates every pre-baseline completion into
``_completed_ids``). The original job never appears in any sample of
the new run, so its vanishing is never diffed and the entry stays
live until a reused id vanishes under it.

Procedure (all on the own scratch stack: :116 / RPC 5016 / HTTP 8801,
save region2-00125-04-01, loop_paused, diary off):
  Phase A (old daemon up): designate one Dig tile (job A) and a
    3-wide Dig corridor west into solid rock; let the miners dig.
    The watcher logs ~51 Dig JOB_COMPLETED rows; their ids
    (87..~137) are the stale map the Phase B batch reuses after
    the reload. (Autonomous completions alone fatten far too
    slowly: 180 s of game left only 6 stale ids.)
  Stop the old daemon (game stays paused; wait for the PROCESS to
    exit, not just health-down — its graceful shutdown holds the
    HTTP port ~30 s after it stops answering).
  Reload the same save (load-save): the job-id counter re-bases to
    the save-time value, so new jobs reuse ids from the pre-reload
    run.
  Phase B is a batch of GatherPlants jobs with DUPLICATES, because
    that is the only way a job leaves the list without completing:
    GatherPlants jobs do NOT leave on unmark (the docs' "cleanup"
    reading is wrong — what the live test saw was a dwarf gathering
    the shrub; verified 2026-12-07: a far batch's 83/84 jobs sat
    listed after ~11,000 ticks, and a near batch's exits were all
    legitimate gathers). Marking the near-fort shrub box, unmarking,
    and marking again puts TWO jobs on each shrub (verified live:
    64 live jobs after a remark; 7 then left with no completion
    row while 17 were gathered). When a dwarf gathers a shrub, one
    job completes legitimately and its duplicate drops — the drop
    has no completion row, so the diff must bucket it vanished /
    cancelled, and the pre-fix code mis-buckets it completed iff
    its id carries a stale completion of another type. The batch
    is designated while the game is paused; the only gathers
    before the new daemon starts are the few in the inter-mark
    unmark's burst windows, and those rows are for set-1 ids not
    in the B set, so they cannot fake a legit completion.
  Start a NEW daemon on the OLD state dir with drain-offset.json
    deleted — the offset-lost replay path (drain_replay_expected /
    drain_start_offset). The first drain replays the whole watcher
    log from byte 0 and the detector is unseeded: every
    pre-baseline completion corroborates into _completed_ids
    (poll 0). A FRESH state dir would NOT replay — its first drain
    starts at the log's end and the detector is seeded-empty, so
    the new daemon never sees the stale completions at all.
    Wait for the baseline to seed the batch's jobs queued
    (GatherPlants queued == len(batch jobs)).
  Gather run: unpause the game (re-unpausing on every outcome
    check, because the loop-paused daemon re-pauses it ~18 s after
    each unpause). Dwarves gather the shrubs; each gather completes
    one job and drops its duplicate; the daemon counts the
    outcomes. The run must finish inside the 20-poll corroboration
    window (_COMPLETED_MAX_AGE): the stale entries seeded at poll
    0 age out after 20 polls (~2-3 min), and a drop diffed after
    that counts vanished even pre-fix. The batch is small
    (~20 shrubs) so the run lands in ~90 s.
  Analysis (no assumptions — join the evidence): stale[id] = the last
    JOB_COMPLETED type for that id in the watcher log before the new
    daemon started. legit[id] = the batch job has a GatherPlants
    completion row (it was gathered); dropped = batch jobs with no
    row. For each dropped job: cross-type iff stale[id] exists and
    != "GatherPlants"; same-type iff stale[id] == "GatherPlants".
    Pre-fix expectation: GatherPlants completed == #dropped with
      ANY stale entry + #legit. The mis-bucket count is
      #dropped-cross-type.
    Post-fix expectation: GatherPlants completed == #dropped
      same-type + #legit.
  The script reports which hypothesis the observation matches, and
  fails distinctly (SETUP-FAIL) when fewer than 5 dropped-cross
  jobs could fire — that would mean the setup did not create the
  mis-bucket robustly, not that the code is fixed.

Usage: <main venv python> prove.py
  Writes prove-results.json in this proof dir. Exits 0 when the
  observation matches the pre-fix hypothesis (mis-bucket observed)
  OR the post-fix hypothesis (mis-bucket gone) — the verdict is in
  the output + the JSON, keyed to which code is running; exits 2 on
  SETUP-FAIL or any procedural failure.
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bringup  # noqa: E402  (own stack constants + start/stop helpers)

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

REPO = bringup.REPO
WT = bringup.WT
VENV = bringup.VENV
SCRATCH = bringup.SCRATCH
SCRATCH_DF = bringup.SCRATCH_DF
SAVE = bringup.SAVE
DISPLAY = bringup.DISPLAY
DF_PORT = bringup.DF_PORT
PORT = bringup.PORT
STATE_DIR = bringup.STATE_DIR
PROOF_DIR = bringup.PROOF_DIR
WATCH_LOG = SCRATCH_DF / "dfh-events.jsonl"
RESULTS = PROOF_DIR / "prove-results.json"

# Dig tiles: z=177 mountainside face, wall row adjacent to the open
# fort interior (probed live 2026-12-07: open area east of x~80).
A_BOX = (79, 60, 177, 79, 60, 177)          # one tile: job A
# Dig corridor: 3-wide tunnel west into solid rock, all-WALL
# (x=20..79 at y=56..58, z=177, probed live 2026-12-07); the face
# is the 3 tiles at x=79, open floor at x=80. Designated in Phase
# A so ~50 Dig jobs complete and fatten the stale map.
DIG_BOX = (30, 56, 177, 79, 58, 177)
DIG_TARGET = 51                            # job A + 50 corridor digs
# Gather box: the 20x20 shrub patch at (95,105,175) with ~17-25
# shrubs (probed live 2026-12-07), just south-east of the fort
# interior at (97,95,175) — the live test's proven spot
# (92,101,175) is its neighbour. The box is SMALL on purpose:
# the stale entries the replay seeds live only 20 polls
# (_COMPLETED_MAX_AGE), ~2-3 min at the daemon's poll rate, so
# the whole gather run must finish inside that window — a
# 45-shrub box's 5-minute run lets the entries age out before
# the late drops (observed 2026-12-07: 47 completed == 47 log
# rows, zero mis-buckets, because the replay never happened on
# that run). The shrubs MUST be near the fort: far-away shrubs
# (z=124, ~50 levels down) were tried 2026-12-07 and their jobs
# NEVER vanished on unmark — 83/84 still listed after ~11,000
# unpaused ticks, even with process_dig flagged.
# (FellTree was tried first and abandoned: per docs/ACTIONS.md,
# FellTree jobs NEVER leave the game list on unmark, so the batch
# sat there and the outcomes wait timed out. Dig was abandoned
# earlier: only face-adjacent tiles spawn Dig jobs, so a deep box
# yields a digging front of ~4 live jobs that complete as fast as
# they spawn.)
B_BOX = (95, 105, 175, 114, 124, 175)
B_TYPE = "GatherPlants"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def token() -> str:
    return (STATE_DIR / "token").read_text().strip()


def http(path: str, method: str = "GET",
         body: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token()}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90.0) as resp:
        return json.loads(resp.read().decode())


def rpc() -> DFHackClient:
    return DFHackClient("127.0.0.1", DF_PORT, timeout=30.0)


def keep_running() -> None:
    """Re-unpause the game (best effort).

    The daemon runs loop_paused, so its poller re-pauses the game
    ~10-18 s after any unpause and leaves it paused (the tick that
    would unpause it is skipped). Any phase that needs the game to
    tick — digging, gathering — must re-unpause on every wait poll,
    or the game sits paused and the wait times out (that is why
    Phase A once left only 6 stale ids in 180 s: the game was
    paused for most of it).
    """
    try:
        http("/v1/actions/pause", "POST", {"paused": False})
    except Exception:  # noqa: BLE001 - next poll retries
        pass


def read_store() -> dict[str, dict[str, int]]:
    db = STATE_DIR / "world.db"
    if not db.exists():
        return {}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT job_type, queued, completed, cancelled, vanished "
            "FROM job_accounting").fetchall()
    finally:
        con.close()
    return {t: {"queued": q, "completed": c, "cancelled": x, "vanished": v}
            for t, q, c, x, v in rows}


def read_watcher_completions() -> list[dict]:
    """All JOB_COMPLETED rows in the watcher log, in file order."""
    out: list[dict] = []
    if not WATCH_LOG.exists():
        return out
    for line in WATCH_LOG.read_text().splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict) and rec.get("kind") == "JOB_COMPLETED":
            out.append(rec)
    return out


def rpc_jobs(c: DFHackClient) -> dict[int, str]:
    st = collect(c, sections=("jobs",))
    jobs = (st.get("jobs") or {}).get("list") or []
    return {j["id"]: j.get("type") for j in jobs
            if isinstance(j, dict) and isinstance(j.get("id"), int)}


def tile_shape(c: DFHackClient, x: int, y: int, z: int) -> str:
    out = c.run_lua(
        f"print(df.tiletype.attrs[dfhack.maps.getTileType({x},{y},{z})]"
        ".shape)")
    return out.strip()


def wait_for(desc: str, pred, timeout_s: float,
             interval: float = 5.0):
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = pred()
        if last:
            return last
        time.sleep(interval)
    raise SystemExit(f"TIMEOUT waiting for {desc} (last={last!r})")


def main() -> int:
    results: dict = {"phase": "start", "save": SAVE}
    t_start = time.monotonic()

    # ---- Phase A: one Dig job completes under the old daemon ----
    log("Phase A: designate single dig tile via HTTP")
    designated = False
    try:
        r = http("/v1/actions/dig", "POST", {"box": list(A_BOX)})
        log(f"dig A: ok={r.get('ok')} reason={r.get('reason')}")
        designated = bool(r.get("ok"))
    except urllib.error.HTTPError as exc:
        log(f"dig A HTTP {exc.code}: {exc.read()!r}")
    if not designated:
        # The HTTP dig gate is a model-facing chokepoint (needs a
        # derived dig site); the same harness action via RPC is the
        # track-probe route, and the accounting path under test is
        # identical either way.
        log("HTTP dig refused — falling back to RPC designate_dig")
        with rpc() as c:
            r = actions.designate_dig(c, box=A_BOX, mode="dig")
            log(f"dig A via RPC: ok={r.ok} reason={r.reason}")
            if not r.ok:
                raise SystemExit(f"dig A failed: {r.reason}")
    log("unpause (HTTP)")
    http("/v1/actions/pause", "POST", {"paused": False})
    n_job: dict = {}

    def _a_done():
        keep_running()
        with rpc() as c:
            jobs = rpc_jobs(c)
            dig = {i: t for i, t in jobs.items() if t == "Dig"}
            comps = [r for r in read_watcher_completions()
                     if r.get("job_type") == "Dig"]
            if comps and not dig:
                # Dig job gone from the list and a Dig completion
                # is logged: it completed (not merely vanished —
                # nothing undesignated it).
                n_job["id"] = comps[-1].get("job_id")
                n_job["completions"] = comps
                return True
            if dig:
                n_job["live_dig"] = dig
                return False
            if n_job.get("live_dig") and not comps:
                # The Dig job left the list with NO completion row:
                # cancelled or otherwise lost, not completed. Fail
                # fast with the evidence instead of timing out.
                raise SystemExit(
                    "job A vanished without completing "
                    f"(was live: {n_job['live_dig']})")
            return False

    wait_for("Dig job A to complete", _a_done, 300.0, interval=5.0)
    n_id = n_job["id"]
    log(f"job A completed: id={n_id} type=Dig "
        f"(watcher Dig completions: {len(n_job['completions'])})")
    results["job_a"] = {"id": n_id, "type": "Dig"}
    # Fatten the stale-completion map with a Dig corridor: a 3-wide
    # tunnel west into solid rock (all-WALL, probed live 2026-12-07;
    # the face is the 3 tiles at x=79, open floor at x=80). The
    # digging front advances as tiles are dug, so ~50 Dig jobs
    # complete in a minute or two — and their ids (87..~137) are
    # exactly the range the Phase B batch reuses after the reload.
    # (Autonomous completions alone fatten far too slowly: 180 s of
    # game left only 6 stale ids, cross=2 — a 2-job signal is too
    # fragile for a mechanism with a coin flip per job.)
    # The HTTP dig gate refuses a new tunnel ("would open a new
    # entrance to the surface — no planned entrance is known"), so
    # designate the corridor via RPC, the track-probe route (same
    # harness action, same accounting path as the HTTP route).
    # The action's verification is strict (150 == 150) and the
    # rect comes up 147/150 — a few tiles never take the bit, for
    # reasons in the game's designation lifecycle, not the rect:
    # the rect is all-WALL and the digging proceeds. Accept a
    # partial verification (>= 100 designated) and let the Dig
    # wait below be the real gate.
    import re
    with rpc() as c:
        r = actions.designate_dig(c, box=DIG_BOX, mode="dig")
        log(f"dig corridor via RPC: ok={r.ok} reason={r.reason}")
        if not r.ok:
            m = re.search(r"observed (\d+) designated", r.reason or "")
            if not m or int(m.group(1)) < 100:
                raise SystemExit(f"dig corridor failed: {r.reason}")

    def _dig_fat():
        keep_running()
        comps = [rec for rec in read_watcher_completions()
                 if rec.get("job_type") == "Dig"]
        return len(comps) >= DIG_TARGET or None

    wait_for(f"watcher Dig completions >= {DIG_TARGET}", _dig_fat,
             600.0, interval=5.0)
    dig_n = len([rec for rec in read_watcher_completions()
                 if rec.get("job_type") == "Dig"])
    log(f"stale map fattened: {dig_n} Dig completions in the log")
    results["dig_completions"] = dig_n
    http("/v1/actions/pause", "POST", {"paused": True})
    # The job's whole life fell between paused collects (designated
    # and unpaused in the same second), so no sample ever saw it
    # live — the count lands through the drain's event-counting
    # (note_watcher_completions), not the diff. Give the poller a
    # few drains to deliver it before reading the store.
    def _a_counted():
        s = read_store()
        return (s.get("Dig") or {}).get("completed", 0) >= 1 or None

    wait_for("old daemon to count job A completed", _a_counted, 60.0,
             interval=5.0)
    store_a = read_store()
    log(f"old daemon store after A: Dig={store_a.get('Dig')}")
    results["store_after_a"] = store_a.get("Dig")
    if not store_a.get("Dig", {}).get("completed", 0) >= 1:
        raise SystemExit("old daemon did not count job A completed — "
                         f"store={store_a}")

    # ---- Stop the old daemon ----
    # SIGTERM to the recorded pid directly: this daemon was started
    # with `dfh.py daemon` (foreground), which writes no pid file,
    # so `dfh.py stop` reports "no daemon running" (AGENTS.md).
    log("stopping old daemon (SIGTERM to recorded pid)")
    stack = json.loads((SCRATCH / "stack.json").read_text())
    old_pid = stack["pids"]["daemon"]
    try:
        os.kill(old_pid, signal.SIGTERM)
    except ProcessLookupError:
        log(f"old daemon pid {old_pid} already gone")

    def _daemon_down():
        # The process itself must be GONE, not just its HTTP
        # endpoint: the graceful shutdown (drain + flush + stop-time
        # quicksave + pause game) stops answering health ~30 s
        # before the process exits, and the port stays bound until
        # it does — a new daemon started on the merely-quiet port
        # fails to bind with EADDRINUSE (2026-12-07: old daemon
        # SIGTERMed 09:26:28, health down by 09:26:58, still holding
        # 8801 at 09:27:28 when the new daemon failed to start; its
        # shutdown then dragged past 09:29 because the reload had
        # already killed DF under it). Also wait for the port to
        # answer nothing, so a TIME_WAIT straggler cannot fool the
        # bind either.
        try:
            os.kill(old_pid, 0)
            return False
        except ProcessLookupError:
            pass
        try:
            http("/v1/health")
            return False
        except Exception:  # noqa: BLE001 - any failure means down
            return True

    wait_for("daemon process to exit", _daemon_down, 120.0,
             interval=2.0)

    # ---- Reload the same save (re-bases the job-id counter) ----
    # load-save only works from the title/load screen, NOT from a
    # loaded fort ("Can't find title or load game screen") — so the
    # reload is kill + relaunch + load-save, like reload_fort.py
    # but with this stack's DF dir / display / RPC port.
    log("reloading save: kill DF, relaunch, load-save (daemon down)")
    df_pids = bringup.pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress")
    log(f"killing scratch DF pids {df_pids} (cwd-verified)")
    for pid in df_pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    for _ in range(40):
        if not bringup.pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress"):
            break
        time.sleep(0.25)
    else:
        raise SystemExit("scratch DF would not die")
    # The old daemon's stop-time quicksave rewrote world.sav in the
    # base folder (see bringup.restore_save): re-restore the
    # pristine save while DF is down, or the reload loads the
    # post-Phase-A state and the id counter never re-bases.
    bringup.restore_save()
    bringup.start_df()
    # connect_rpc returns an already-connected client (like the
    # snapshot bringup, use it bare — no `with`, that re-enters
    # connect() and raises "already connected").
    c = bringup.connect_rpc()
    try:
        c.run_command("load-save", SAVE)
        st = bringup.wait_for_fort(c)
        paused = actions.get_paused(c)
        tick = c.run_lua("print(df.global.cur_year_tick)").strip()
        shape = tile_shape(c, *A_BOX[:3])
    finally:
        c.close()
    log(f"reloaded: focus={st.get('focus')} paused={paused} tick={tick} "
        f"A-tile shape={shape}")
    if tick != "101323":
        raise SystemExit(f"reload did not re-base to the save tick: "
                         f"tick={tick} (expected 101323)")
    if paused is not True:
        with rpc() as c:
            actions.set_paused(c, True)
    results["reload_tick"] = tick

    # ---- Designate the B shrub box twice (daemon down, so RPC) ----
    # Duplicate jobs are the exit mechanism: GatherPlants jobs do
    # NOT leave the list when their designation is cleared — the
    # docs' "cleanup" reading is wrong; what the live test saw was
    # a dwarf gathering the shrub. The jobs leave only when a dwarf
    # gathers the shrub (legit completion, has a log row) or when
    # the shrub is gone and the game drops the now-impossible job
    # (no row — the mis-bucket signal). One job per shrub gives
    # only the first exit. Marking the box, unmarking, and marking
    # again puts TWO jobs on each shrub (verified live 2026-12-07:
    # 64 live jobs after a remark; 7 jobs then left with no
    # completion row while 17 were gathered). The game is paused
    # throughout, so the only gathers are the few in the unmark's
    # own burst windows.
    log("designating B shrub box (set 1) via RPC")
    with rpc() as c:
        r = actions.designate_gather(c, box=B_BOX, mark=True)
        log(f"gather B set 1: ok={r.ok} reason={r.reason}")
        if not r.ok:
            raise SystemExit(f"gather B set 1 failed: {r.reason}")
        live1 = {i: t for i, t in rpc_jobs(c).items() if t == B_TYPE}
        log(f"live {B_TYPE} after set 1: {len(live1)}")
        r = actions.designate_gather(c, box=B_BOX, mark=False)
        log(f"unmark B between sets: ok={r.ok} reason={r.reason}")
        if not r.ok:
            raise SystemExit(f"gather B unmark failed: {r.reason}")
        r = actions.designate_gather(c, box=B_BOX, mark=True)
        log(f"gather B set 2: ok={r.ok} reason={r.reason}")
        if not r.ok:
            raise SystemExit(f"gather B set 2 failed: {r.reason}")
        actions.set_paused(c, False)
    b_jobs: dict = {}

    def _b_spawned():
        with rpc() as c:
            jobs = rpc_jobs(c)
            gath = {i: t for i, t in jobs.items() if t == B_TYPE}
            if len(gath) >= 30:
                b_jobs.update(gath)
                return True
            return False

    wait_for(f">=30 {B_TYPE} jobs spawned", _b_spawned, 120.0,
             interval=1.0)
    with rpc() as c:
        actions.set_paused(c, True)
        # Definitive B set: every GatherPlants job live once paused
        # (a few more may have spawned between the spawn check and
        # the pause landing — the baseline seeds exactly this set).
        b_jobs = {i: t for i, t in rpc_jobs(c).items() if t == B_TYPE}
    log(f"B jobs spawned: {len(b_jobs)} {B_TYPE} jobs, "
        f"ids {min(b_jobs)}..{max(b_jobs)}, "
        f"job A id {n_id} reused: {n_id in b_jobs}")
    results["job_b"] = {"count": len(b_jobs),
                        "ids": sorted(b_jobs),
                        "a_id_reused": n_id in b_jobs}

    # Snapshot the stale-completion map BEFORE the new daemon starts:
    # the full log is what its first drain replays.
    stale: dict[int, str] = {}
    for rec in read_watcher_completions():
        jid, jtype = rec.get("job_id"), rec.get("job_type")
        if isinstance(jid, int) and isinstance(jtype, str):
            stale[jid] = jtype
    log(f"stale completions in log: {len(stale)} distinct ids")
    results["stale_ids"] = len(stale)
    cross = [i for i in b_jobs
             if stale.get(i) is not None and stale[i] != B_TYPE]
    same = [i for i in b_jobs if stale.get(i) == B_TYPE]
    log(f"B join: cross-type stale={len(cross)} {cross[:10]} "
        f"same-type stale={len(same)} {same} "
        f"no stale={len(b_jobs) - len(cross) - len(same)}")
    results["join"] = {"cross": cross, "same": same,
                       "no_stale": len(b_jobs) - len(cross) - len(same)}
    if len(cross) < 5:
        RESULTS.write_text(json.dumps(results, indent=2))
        log(f"SETUP-FAIL: only {len(cross)} B jobs carry a cross-type "
            "stale entry — the Dig corridor did not fatten the map "
            "enough for the mis-bucket to fire robustly")
        return 2

    # ---- Start the NEW daemon on the OLD state dir (replay) ----
    # NOT a fresh state dir: a fresh dir starts the drain at the
    # log's end and the detector seeded-empty, so the new daemon
    # NEVER sees the pre-baseline completions and the mis-bucket
    # cannot fire (learned the hard way 2026-12-07: a full
    # fresh-dir run counted 47 completed == 47 log rows, zero
    # mis-buckets). Reusing the old daemon's state dir with
    # drain-offset.json deleted is the offset-lost replay path:
    # the first drain replays the whole watcher log from byte 0
    # and the detector is unseeded, so every pre-baseline
    # completion corroborates into _completed_ids (poll 0).
    # The Store and journal carry over (the Dig row stays 65/50);
    # only GatherPlants is read for the verdict.
    log("starting new daemon (replay state dir -> full log replay, "
        "unseeded detector)")
    dproc = bringup.start_daemon(fresh=False)
    health = bringup.wait_health()
    log(f"new daemon healthy: pid={dproc.pid} ok={health.get('ok')}")
    # The DF pid changed at the reload and the daemon pid changed
    # here: re-record the stack so teardown_scratch's merge-gate
    # check verifies against the LIVE pids, not the bringup ones.
    xvfb_pid = stack["pids"]["xvfb"]
    df_now = bringup.pids_by_cwd(SCRATCH_DF, "Dwarf_Fortress")
    if len(df_now) != 1:
        raise SystemExit(f"expected 1 scratch DF pid, found {df_now}")
    bringup.record_stack(xvfb_pid, df_now[0], dproc.pid)

    def _baselined():
        s = read_store()
        gath = s.get(B_TYPE) or {}
        return gath.get("queued", 0) >= len(b_jobs) or None

    wait_for(f"baseline to seed {B_TYPE} queued", _baselined, 120.0,
             interval=5.0)
    store_base = read_store()
    log(f"new daemon store at baseline: {B_TYPE}="
        f"{store_base.get(B_TYPE)} (all types: {store_base})")
    results["store_baseline"] = store_base
    if store_base.get(B_TYPE, {}).get("completed", 0) != 0:
        raise SystemExit(f"new daemon counted {B_TYPE} completions "
                         "BEFORE the gather run: "
                         f"{store_base.get(B_TYPE)}")

    # ---- Gather run: dwarves work the shrubs, duplicates drop ----
    # No final unmark — the exit is the gathering itself (one job
    # per shrub completes legitimately; its duplicate drops when
    # the shrub is gone). The game must keep ticking, but the
    # daemon (loop_paused) re-pauses it ~18 s after each unpause,
    # so the outcomes predicate re-unpauses on every check.
    log("gather run: unpausing (re-unpause on every outcome check)")
    http("/v1/actions/pause", "POST", {"paused": False})

    def _outcomes_done():
        keep_running()
        s = read_store()
        gath = s.get(B_TYPE) or {}
        total = (gath.get("completed", 0) + gath.get("cancelled", 0)
                 + gath.get("vanished", 0))
        return total >= len(b_jobs) or None

    wait_for("all B outcomes counted", _outcomes_done, 600.0,
             interval=5.0)
    # Leave the game paused for the analysis (and for the next
    # bringup's teardown): the daemon re-pauses it on its next
    # poll anyway, but make it explicit.
    try:
        http("/v1/actions/pause", "POST", {"paused": True})
    except Exception:  # noqa: BLE001 - best effort only
        pass
    store_final = read_store()
    gath_final = store_final.get(B_TYPE) or {}
    log(f"new daemon store final: {B_TYPE}={gath_final}")
    results["store_final"] = store_final

    # Any GatherPlants JOB_COMPLETED rows for B ids? A B job a dwarf
    # gathered has a row and counts completed under BOTH hypotheses.
    # A B job with NO row left the list by duplicate-drop (its
    # shrub was gathered under the other job) — the signal jobs.
    # Note the Phase B unmark's bursts gathered a few shrubs before
    # the new daemon started; those rows are for set-1 ids NOT in
    # the B set (those jobs are already gone), so they cannot fake
    # a legit completion for a B job — the join below only counts
    # rows for ids actually in the B set.
    from collections import Counter
    gath_rows = Counter(rec.get("job_id")
                        for rec in read_watcher_completions()
                        if rec.get("job_type") == B_TYPE)
    legit_b = [i for i in b_jobs if gath_rows.get(i, 0) >= 1]
    dropped_b = [i for i in b_jobs if gath_rows.get(i, 0) == 0]
    log(f"{B_TYPE} completion rows by id: {dict(gath_rows)} — legit B "
        f"completions: {len(legit_b)}, dropped B (no row): "
        f"{len(dropped_b)}")
    results["legit_b_completions"] = legit_b
    results["dropped_b"] = dropped_b

    observed = gath_final.get("completed", 0)
    any_stale = {i for i in b_jobs if stale.get(i) is not None}
    same_stale = {i for i in b_jobs if stale.get(i) == B_TYPE}
    # The mis-bucket fires only on DROPPED jobs (no completion row):
    # a legitimately completed cross job counts completed under both
    # hypotheses and carries no signal. Dropped-with-stale is the
    # firing set; the union formulas below are identical to
    # dropped-with-stale + legit (a legit job with a stale entry is
    # counted once either way).
    dropped_cross = [i for i in dropped_b
                     if stale.get(i) is not None and stale[i] != B_TYPE]
    dropped_same = [i for i in dropped_b if stale.get(i) == B_TYPE]
    results["dropped_cross"] = dropped_cross
    results["dropped_same"] = dropped_same
    expected_prefix = len(any_stale | set(legit_b))
    expected_fixed = len(same_stale | set(legit_b))
    results["observed_gatherplants_completed"] = observed
    results["expected_prefix"] = expected_prefix
    results["expected_fixed"] = expected_fixed
    results["elapsed_s"] = round(time.monotonic() - t_start, 1)
    RESULTS.write_text(json.dumps(results, indent=2))

    q = gath_final.get("queued", 0)
    tot = (gath_final.get("completed", 0) + gath_final.get("cancelled", 0)
           + gath_final.get("vanished", 0))
    log(f"window: {B_TYPE} queued={q} outcomes={tot} "
        f"reconcile={q == tot}")
    if legit_b:
        log(f"NOTE: {len(legit_b)} legit B completions fold into both "
            "expectations — see JSON")
    if observed == expected_prefix and observed != expected_fixed:
        log(f"MIS-BUCKET-OBSERVED: {B_TYPE} completed={observed} == "
            f"pre-fix expectation ({expected_prefix} = dropped-cross "
            f"{len(dropped_cross)} + dropped-same {len(dropped_same)} "
            f"+ legit {len(legit_b)}); the cross-type mis-bucket "
            f"fired for {len(dropped_cross)} dropped jobs")
        results["verdict"] = "mis-bucket-observed"
        RESULTS.write_text(json.dumps(results, indent=2))
        return 0
    if observed == expected_fixed:
        log(f"FIXED: {B_TYPE} completed={observed} == post-fix "
            f"expectation (dropped-same {len(dropped_same)} + legit "
            f"{len(legit_b)}); the {len(dropped_cross)} dropped "
            f"cross-type reuses counted vanished/cancelled, not "
            f"completed")
        results["verdict"] = "fixed"
        RESULTS.write_text(json.dumps(results, indent=2))
        return 0
    log(f"UNEXPECTED: observed={observed} matches neither pre-fix "
        f"({expected_prefix}) nor post-fix ({expected_fixed})")
    results["verdict"] = "unexpected"
    RESULTS.write_text(json.dumps(results, indent=2))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
