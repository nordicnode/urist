#!/usr/bin/env python3
"""prove_chain.py — prove the manager appoint -> office -> order chain.

Runs the FIXED planner (worktree code) on scratch :98 (RPC 5001), on a
fresh copy of the S2 fort (dated backup gen2-region7-00332-0-00338-01-19
— the fort state at decision 3040's era: 61 citizens, 338-01-19):

  P1 reproduce 3040: ensure_manager_office with NO manager appointed
     -> ok=0 "no manager appointed" (the live failure, replayed).
  P0 pre-created order: manager_order_create PrepareMeal x10 with NO
     manager -> created (ok=1, 10/10) — the live #193/#194 shape.
     The question: does it dispatch once manager + office exist?
  P2 chain through Planner.tick (empty model decider, so the safety
     net decides — the live HAL-tick path): tick A appoints Kib
     Rakustzim (13524) manager ok=1 -> tick B injects
     nobles:manager-office ok=1 (chair id + rooms re-read recorded).
  P0 dispatch watch (v2): CONTINUOUS unpause, poll every 20 s for
     up to 600 s — records Kib's pos/job (office visit?), the first
     PrepareMeal job (id/worker/pos + full probe_job_dump.lua), order
     #192 / #16 amount_left, Aban/Catten pos/job. Dispatch = a
     PrepareMeal job exists (v1's amount_left predicate was wrong:
     amount_left drops only when a meal COMPLETES, not on dispatch —
     the run proved a job dispatched while #192 stayed 10/10).
  P2b post-office order: PrepareMeal x2 created AFTER the office ->
     amount_left runs to 0 and raw_food_stacks drops by 2 (meals
     land). Same watch. If the cook freezes again, P2b records
     done=False with the timeline as evidence — the chain is proven
     through dispatch, completion is a fort-state question.

No P3: a first-tick arm from the manager verdict alone (restart
robustness) was tried and reverted — it injected an unasked action
into every fresh Planner's first tick (44 offline tick tests broke).
A manager appointed before a restart is covered by task:cook's
internal office ensure; the chain arms only on appoints this run
observes.

File-only logging (prove_chain.log). Leaves the scratch DF running
(paused). Never touches live (:99 / RPC 5000). The result JSON is
written incrementally after every phase, so a failed assert still
leaves the evidence on disk.
"""
import importlib.util
import json
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/manager-office-ensure")
MAIN = Path("/home/mikey/urist")
SCRATCH = MAIN / "scratch" / "manager-office-ensure"
SCRATCH_DF = SCRATCH / "df"
STATE_DIR = SCRATCH / "state"
PROOF = WORKTREE / "proof" / "manager-office-ensure"
LOG = PROOF / "prove_chain.log"
RESULT = PROOF / "prove_chain_result.json"
SRC_SAVE = (MAIN / "third_party" / "df_47_05" / "data" / "save"
            / "gen2-region7-00332-0-00338-01-19")
DST_SAVE = SCRATCH_DF / "data" / "save" / "s2copy-0119"
KIB = 13524
ABAN = 12520
CATTEN = 8709

sys.path.insert(0, str(WORKTREE / "src"))
sys.path.insert(0, str(WORKTREE / "scripts"))

from dfagent_harness import actions, observe, ui  # noqa: E402
from dfagent_harness.decision_llm import ModelAttempt  # noqa: E402
from dfagent_harness.planner import Decision, Journal, Planner  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "rf_worktree", WORKTREE / "scripts" / "reload_fort.py")
rf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rf)
rf.HARNESS = MAIN
rf.DF_DIR = SCRATCH_DF
rf.SAVE_DIR = SCRATCH_DF / "data" / "save"

result: dict = {"source_save": str(SRC_SAVE)}


def log(msg: str) -> None:
    line = f"[{datetime.now(timezone.utc):%H:%M:%S}] {msg}"
    print(line, flush=True)
    with LOG.open("a") as fh:
        fh.write(line + "\n")


def _save_result() -> None:
    RESULT.write_text(json.dumps(result, indent=2, default=str))


def _detach() -> None:
    import signal
    signal.signal(signal.SIGHUP, signal.SIG_IGN)


def wait_rpc(port: int, timeout: int = 180) -> DFHackClient:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            c = DFHackClient("127.0.0.1", port, timeout=10.0)
            c.connect()
            return c
        except Exception:
            time.sleep(2)
    raise RuntimeError(f"RPC {port} did not come up")


def _manager_present(client) -> bool:
    probe = actions.nobles(client)
    entries = (probe.get("nobles") or {}).get("MANAGE_PRODUCTION") or []
    return any(isinstance(e, dict) and e.get("unit_id") is not None
               for e in entries)


def _manager_seat(client) -> list:
    probe = actions.nobles(client)
    entries = (probe.get("nobles") or {}).get("MANAGE_PRODUCTION") or []
    return [e.get("unit_id") for e in entries
            if isinstance(e, dict) and e.get("unit_id") is not None]


def _rooms(client) -> list:
    out = actions._run_helper(client, "rooms.lua", {}, timeout=30.0)
    if not out.get("ok", False):
        raise RuntimeError(f"rooms.lua failed: {out.get('error')}")
    return out.get("rooms") or []


def _order_left(client, oid: int):
    cur = observe.collect(client, sections=("jobs",))
    for o in (cur.get("jobs") or {}).get("manager_orders") or []:
        if isinstance(o, dict) and o.get("id") == oid:
            return o.get("amount_left")
    return None  # gone: completed (or removed)


def _raw_stacks(client):
    cur = observe.collect(client, sections=("stocks",))
    stocks = cur.get("stocks") or {}
    return stocks.get("raw_food_stacks")


def _journal_rows(goal_key: str) -> list:
    db = sqlite3.connect(str(STATE_DIR / "journal.db"))
    db.row_factory = sqlite3.Row
    rows = db.execute(
        "SELECT id, tick, action, ok, result, detail, decider,"
        " fallback_reason FROM decisions WHERE goal_key = ?"
        " ORDER BY id",
        (goal_key,)).fetchall()
    db.close()
    return [dict(r) for r in rows]


def _preparemeal_jobs(client):
    cur = observe.collect(client, sections=("jobs",))
    jl = cur.get("jobs") or {}
    out = []
    for j in jl.get("list") or []:
        if isinstance(j, dict) and j.get("type") == "PrepareMeal":
            out.append({k: j.get(k) for k in
                        ("id", "worker", "pos", "suspend",
                         "job_item_count")})
    orders = {o.get("id"): o.get("amount_left")
              for o in jl.get("manager_orders") or []
              if isinstance(o, dict)}
    return out, orders


def _unit_mini(client, uid: int):
    cur = observe.collect(client, sections=("units",))
    for u in (cur.get("units") or {}).get("citizens") or []:
        if isinstance(u, dict) and u.get("id") == uid:
            job = u.get("job") or {}
            return {"pos": u.get("pos"),
                    "job": job.get("type") if job else None,
                    "job_id": job.get("id") if job else None,
                    "idle": u.get("idle"),
                    "sleepiness": (u.get("counters") or {}).get(
                        "sleepiness")}
    return None


def _dump_job(client, jid: int):
    """Full struct dump of one job (items, flags, refs) — paused,
    read-only. Returns the helper output dict."""
    actions.set_paused(client, True)
    try:
        return actions._run_helper(
            client, "probe_job_dump.lua", {"job_ids": [jid]},
            timeout=30.0)
    finally:
        actions.set_paused(client, False)


def _watch(client, seconds: float, interval: float, label: str,
           p0_id: int, p2b_id: int | None = None,
           office_pos: list | None = None,
           done_pred=None) -> dict:
    """Continuous-unpause watch. Polls jobs/units every `interval`
    seconds for `seconds` seconds. Records the first PrepareMeal job
    (with a full struct dump) and whether `done_pred` fires. Returns
    the timeline + first-job evidence."""
    watch: dict = {"label": label, "polls": [], "first_job": None,
                   "first_job_dump": None, "done": False,
                   "elapsed_s": 0.0}
    actions.set_paused(client, False)
    t0 = time.monotonic()
    while time.monotonic() - t0 < seconds:
        time.sleep(interval)
        el = round(time.monotonic() - t0, 1)
        pm, orders = _preparemeal_jobs(client)
        kib = _unit_mini(client, KIB)
        aban = _unit_mini(client, ABAN)
        cat = _unit_mini(client, CATTEN)
        near_office = None
        if office_pos and kib and kib.get("pos"):
            kp = kib["pos"]
            near_office = (abs(kp[0] - office_pos[0])
                           + abs(kp[1] - office_pos[1]) <= 1
                           and kp[2] == office_pos[2])
        poll = {"t": el, "pm_jobs": pm,
                "left_192": orders.get(p0_id),
                "left_16": orders.get(16),
                "left_p2b": orders.get(p2b_id) if p2b_id else None,
                "kib": kib, "kib_near_office": near_office,
                "aban": aban, "catten": cat}
        watch["polls"].append(poll)
        log(f"[{label} t+{el}s] pm={pm} left192={poll['left_192']} "
            f"left16={poll['left_16']} left_p2b={poll['left_p2b']} "
            f"kib={kib} near_office={near_office} "
            f"aban={aban} catten={cat}")
        if pm and watch["first_job"] is None:
            watch["first_job"] = pm[0]
            watch["first_job_dump"] = _dump_job(client, pm[0]["id"])
            log(f"[{label}] first PrepareMeal job {pm[0]} — "
                f"dump: {json.dumps(watch['first_job_dump'])[:800]}")
        if done_pred is not None and done_pred(orders, pm):
            watch["done"] = True
            break
    watch["elapsed_s"] = round(time.monotonic() - t0, 1)
    actions.set_paused(client, True)
    return watch


class _EmptyDecider:
    """A model decider returning no decisions: the tick is a model
    tick whose only rows come from the safety net — the live
    HAL-tick path for the appoint (rule 3 runs in the net)."""

    def decide(self, snapshot_text, *, tick=None, dig_site=None,
               buildings=None, jobs=None):
        return ModelAttempt(decisions=[], decider="llm:prove-empty",
                            fallback_reason=None)


def _launch() -> DFHackClient:
    env = rf.launch_env()
    assert env.get("SDL_VIDEODRIVER") == "x11", "fix did not pin x11"
    env["DISPLAY"] = ":98"
    killed = rf.kill_df(SCRATCH_DF)
    log(f"killed stale scratch DF pids: {killed}")
    time.sleep(2)
    dflog = open(MAIN / "logs" / "dfhack-scratch.log", "ab")
    subprocess.Popen(["./dfhack"], cwd=SCRATCH_DF, env=env,
                     stdin=subprocess.DEVNULL,
                     stdout=dflog, stderr=subprocess.STDOUT,
                     start_new_session=True, preexec_fn=_detach)
    client = wait_rpc(5001)
    log("RPC 5001 up")
    rf.send_space(client)
    time.sleep(2)
    wid = ui.df_window_id(":98")
    log(f"df_window_id(:98) = {wid}")
    assert wid is not None, "no DF window on scratch"
    return client


def _load(client, save: str) -> dict:
    client.run_command("load-save", save)
    state = rf.wait_fort(client)
    st = state.get("status") or {}
    log(f"loaded {save}: focus={st.get('focus')} "
        f"date={st.get('date')} paused={st.get('paused')} "
        f"citizens={(st.get('population') or {}).get('citizens')}")
    if not st.get("paused"):
        actions.set_paused(client, True)
    assert actions.get_paused(client) is True
    return {"focus": st.get("focus"), "date": st.get("date"),
            "citizens": (st.get("population") or {}).get("citizens")}


def main() -> int:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    LOG.unlink(missing_ok=True)
    # Fresh journal each run: the v1 run's rows would otherwise
    # pollute _journal_rows (it filters by goal_key only).
    for suffix in ("", "-wal", "-shm"):
        (STATE_DIR / f"journal.db{suffix}").unlink(missing_ok=True)
    log("prove_chain: starting (v2 — dispatch watch)")
    # Fresh S2 copy every run (the live save dir is only read).
    if DST_SAVE.exists():
        shutil.rmtree(DST_SAVE)
    shutil.copytree(SRC_SAVE, DST_SAVE)
    copied = sum(f.stat().st_size for f in DST_SAVE.rglob("*")
                 if f.is_file())
    log(f"copied {SRC_SAVE.name} -> {DST_SAVE.name} ({copied} bytes)")
    client = _launch()
    result["loaded"] = _load(client, "s2copy-0119")
    assert result["loaded"]["citizens"] == 61, result["loaded"]
    assert result["loaded"]["date"] == "338-01-19", result["loaded"]

    # Baseline: no manager, rooms inventory, food, jobs, orders.
    result["baseline_manager_seat"] = _manager_seat(client)
    assert result["baseline_manager_seat"] == [], \
        result["baseline_manager_seat"]
    rooms = _rooms(client)
    chairs = [r for r in rooms if r.get("type") == "Chair"]
    unassigned = [r for r in chairs if not r.get("is_room")]
    offices = [r for r in rooms
               if r.get("is_room")
               and "Office" in str(r.get("description") or "")]
    result["baseline_rooms"] = {
        "chairs": len(chairs), "unassigned_chairs": len(unassigned),
        "offices": [(r.get("building_id"), r.get("owner_id"),
                     r.get("description")) for r in offices]}
    log(f"baseline rooms: {result['baseline_rooms']}")
    buildings = observe.collect(client, sections=("buildings",))
    subs = sorted({b.get("subtype") for b in
                   (buildings.get("buildings") or {}).get("list") or []
                   if isinstance(b, dict) and b.get("subtype")})
    result["baseline_workshops"] = subs
    log(f"baseline workshops: {subs}")
    result["baseline_raw_stacks"] = _raw_stacks(client)
    log(f"baseline raw_food_stacks: {result['baseline_raw_stacks']}")
    pm0, orders0 = _preparemeal_jobs(client)
    result["baseline_pm_jobs"] = pm0
    result["baseline_orders_n"] = len(orders0)
    cur = observe.collect(client, sections=("jobs",))
    all_orders = (cur.get("jobs") or {}).get("manager_orders") or []
    result["baseline_orders_untouched"] = all(
        o.get("amount_left") == o.get("amount_total")
        for o in all_orders if isinstance(o, dict))
    result["baseline_jobs_n"] = len(
        (cur.get("jobs") or {}).get("list") or [])
    log(f"baseline jobs: n={result['baseline_jobs_n']} "
        f"PrepareMeal={pm0} orders_n={len(all_orders)} "
        f"all_untouched={result['baseline_orders_untouched']}")
    assert pm0 == [], "a PrepareMeal job already exists at baseline"
    assert result["baseline_orders_untouched"] is True
    _save_result()

    # P1: replay decision 3040 — office ensure with no manager.
    t0 = time.monotonic()
    p1 = actions.ensure_manager_office(client)
    result["p1_ensure_no_manager"] = {
        "ok": p1.ok, "reason": p1.reason,
        "took_s": round(time.monotonic() - t0, 1)}
    log(f"P1 ensure with no manager: ok={p1.ok} "
        f"reason={p1.reason!r}")
    assert p1.ok is False
    assert "no manager appointed" in p1.reason
    _save_result()

    # P0: create the PrepareMeal x10 order with no manager (the
    # live #193/#194 shape) — it is created, 10/10, unvalidated.
    p0 = actions.manager_order_create(
        client, job_type="PrepareMeal", amount=10)
    assert p0.ok, p0.reason
    p0_id = (p0.detail or {}).get("order_id")
    result["p0_order"] = {"order_id": p0_id, "reason": p0.reason,
                          "left": _order_left(client, p0_id)}
    log(f"P0 pre-created order #{p0_id}: {p0.reason} "
        f"left={result['p0_order']['left']}")
    assert result["p0_order"]["left"] == 10
    _save_result()

    # P2: drive Planner.tick with the empty decider (model ticks;
    # the safety net appoints). Tick A appoints, tick B ensures.
    journal = Journal(STATE_DIR / "journal.db")
    planner = Planner(
        client=client, journal=journal, backoff_s=180.0,
        display=":98", ui_appoint=ui.appoint_noble,
        model_decider=_EmptyDecider())
    appointed = False
    for attempt in range(1, 6):
        state = observe.collect(client)
        mgr = _manager_present(client)
        log(f"P2 tick A{attempt}: manager={mgr}")
        planner.tick(state, manager=mgr, sites=None,
                     snapshot_text="PROOF")
        if _manager_seat(client) == [KIB]:
            appointed = True
            break
        time.sleep(5)
    result["p2_appointed"] = appointed
    assert appointed, "appoint did not land in 5 ticks"
    appt_rows = _journal_rows("nobles:manager")
    result["p2_appoint_rows"] = appt_rows
    appt_summary = [(r["id"], r["ok"], (r["result"] or "")[:80])
                    for r in appt_rows if r["ok"] == 1]
    log(f"P2 appoint rows: {appt_summary}")
    assert any(r["ok"] == 1 for r in appt_rows)
    assert planner._manager_office_pending is True

    ensured = False
    for attempt in range(1, 6):
        state = observe.collect(client)
        mgr = _manager_present(client)
        log(f"P2 tick B{attempt}: manager={mgr} "
            f"pending={planner._manager_office_pending}")
        planner.tick(state, manager=mgr, sites=None,
                     snapshot_text="PROOF")
        rows = _journal_rows("nobles:manager-office")
        if any(r["ok"] == 1 for r in rows):
            ensured = True
            break
        time.sleep(5)
    result["p2_ensured"] = ensured
    assert ensured, "office ensure did not land in 5 ticks"
    office_rows = _journal_rows("nobles:manager-office")
    result["p2_office_rows"] = office_rows
    office_summary = [(r["id"], r["ok"], (r["result"] or "")[:120])
                      for r in office_rows]
    log(f"P2 office rows: {office_summary}")
    assert planner._manager_office_pending is False
    # The office reads back on the game: a room owned by Kib.
    rooms = _rooms(client)
    mine = [r for r in rooms
            if r.get("owner_id") == KIB
            and "Office" in str(r.get("description") or "")]
    result["p2_office_readback"] = [
        (r.get("building_id"), r.get("description")) for r in mine]
    log(f"P2 office read-back for Kib: {result['p2_office_readback']}")
    assert len(mine) >= 1
    # Chair pos for the office-visit watch (building center).
    office_pos = None
    bld = observe.collect(client, sections=("buildings",))
    for b in (bld.get("buildings") or {}).get("list") or []:
        if isinstance(b, dict) and b.get("id") == mine[0].get(
                "building_id"):
            office_pos = b.get("center")
            break
    result["p2_office_pos"] = office_pos
    log(f"P2 office chair pos: {office_pos}")
    _save_result()

    # P0 dispatch watch: does a PrepareMeal job appear now that
    # manager + office exist? (v1 waited on amount_left < 10 and
    # missed the dispatch — the meal never completed.)
    watch0 = _watch(client, 600.0, 20.0, "P0", p0_id,
                    office_pos=office_pos,
                    done_pred=lambda orders, pm: bool(pm))
    result["p0_dispatch_watch"] = watch0
    log(f"P0 dispatch watch: first_job={watch0['first_job']} "
        f"elapsed={watch0['elapsed_s']}s done={watch0['done']}")
    _save_result()
    assert watch0["done"], "no PrepareMeal job dispatched in 600 s"

    # P2b: post-office order x2 -> completes (left 0) and raw
    # stacks drop by 2 (two meals cooked).
    before_raw = _raw_stacks(client)
    p2b = actions.manager_order_create(
        client, job_type="PrepareMeal", amount=2)
    assert p2b.ok, p2b.reason
    p2b_id = (p2b.detail or {}).get("order_id")
    log(f"P2b post-office order #{p2b_id} created, raw={before_raw}")
    watch2 = _watch(
        client, 600.0, 20.0, "P2b", p0_id, p2b_id=p2b_id,
        office_pos=office_pos,
        done_pred=lambda orders, pm: orders.get(p2b_id) in (0, None))
    after_raw = _raw_stacks(client)
    result["p2b_order"] = {
        "order_id": p2b_id, "done": bool(watch2["done"]),
        "left": _order_left(client, p2b_id),
        "raw_before": before_raw, "raw_after": after_raw,
        "wait_s": watch2["elapsed_s"], "watch": watch2}
    log(f"P2b order #{p2b_id} done={watch2['done']} "
        f"left={result['p2b_order']['left']} raw "
        f"{before_raw} -> {after_raw} "
        f"wait={watch2['elapsed_s']}s")
    _save_result()
    assert watch2["done"], "post-office order never completed"
    assert after_raw == before_raw - 2, result["p2b_order"]

    journal.close()
    _save_result()
    log("PROVE-CHAIN done — result in prove_chain_result.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
