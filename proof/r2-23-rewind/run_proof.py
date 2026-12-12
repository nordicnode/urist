#!/usr/bin/env python3
"""R2-23 live rewind proof driver (VM scratch only, :134/5034/8834).

Stages:
  A  run-A warm: advance the clean fort >=3600 ticks, one planner
     tick (loop resumed then paused) to warm the timeline caches +
     HTTP snapshot; capture /v1/status, /v1/snapshot, /v1/health,
     journal baseline, direct clock/citizens.
  B  seed run-A diary/season future (disclosed fixture: diary is
     off on scratch, so the entries a run-A diary would have
     written are written directly), reload the pristine save with
     the daemon UP and loop PAUSED; capture surfaces immediately
     and after poller intervals — before any planner tick.
  C  resume loop for one tick: the tick-half rewind check must
     void diary/seasons, drop caches, journal rewind_void; capture
     surfaces again; world consistency vs direct collect.
  D  start-half: seed a future diary entry again, restart the
     daemon (loop paused), the start-half check must void it
     before any tick; re-record stack with the new daemon pid.

Every check is recorded in summary.json; the driver never touches
:99/5000/8766.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (SAVE, SCRATCH, STATE_DIR, client, clock, http,  # noqa: E402
                    journal_rows, status_direct, wait_for)
import bringup  # noqa: E402

SUMMARY: dict = {"checks": []}


def check(name: str, ok: bool, detail: str) -> bool:
    SUMMARY["checks"].append({"name": name, "ok": bool(ok),
                              "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}", flush=True)
    return bool(ok)


def surfaces(label: str) -> dict:
    out: dict = {}
    code, body = http("GET", "/v1/status", timeout=30)
    out["status"] = {"code": code, "tick": body.get("tick"),
                     "year": body.get("year"),
                     "population": body.get("population"),
                     "drink": body.get("drink"),
                     "freshness": body.get("freshness")}
    code, body = http("GET", "/v1/snapshot", timeout=180)
    text = body.get("text") or ""
    out["snapshot"] = {"code": code, "fresh": body.get("fresh"),
                       "snapshot_tick": body.get("snapshot_tick"),
                       "tick": body.get("tick"),
                       "age_s": body.get("snapshot_age_s"),
                       "head": text[:300]}
    code, body = http("GET", "/v1/health", timeout=30)
    out["health"] = {"code": code,
                     "tick_stagnant_last_tick":
                         body.get("tick_stagnant_last_tick"),
                     "ready": body.get("ready")}
    print(f"[{label}] status={out['status']} "
          f"snapshot={ {k: v for k, v in out['snapshot'].items() if k != 'head'} } "
          f"health={out['health']}", flush=True)
    SUMMARY[label] = out
    return out


def seed_future(diary_date: str, body: str) -> None:
    diary = STATE_DIR / "diary.md"
    text = diary.read_text() if diary.exists() else (
        "# Diary\n\nOne entry per in-game day.\n\n")
    if f"## {diary_date}" not in text:
        text += f"## {diary_date} — run A\n\n{body}\n\n"
    diary.write_text(text)
    sys.path.insert(0, str(bringup.WT / "src"))
    from dfagent_harness.history import (build_season_record,
                                         write_season_record)
    for season in ("Summer", "Autumn"):
        write_season_record(STATE_DIR,
                            build_season_record(125, season))
    print(f"seeded diary {diary_date} + complete Summer/Autumn 125",
          flush=True)


def main() -> int:
    c = client()
    year0, tick0 = clock(c)
    st0 = status_direct(c)
    print(f"start clock year={year0} tick={tick0} "
          f"citizens={st0.get('population')} drink={st0.get('drink')}",
          flush=True)
    pop0 = st0.get("population")
    citizens0 = pop0.get("citizens") if isinstance(pop0, dict) else pop0
    SUMMARY["start"] = {"year": year0, "tick": tick0,
                        "citizens": citizens0}

    # --- A: advance run A >= 3600 ticks (3 in-game days) ---
    target = tick0 + 3600
    slices = 0
    while clock(c)[1] < target and slices < 12:
        code, body = http("POST", "/v1/control/advance-clock",
                          {"sleep_s": 30.0}, timeout=180)
        slices += 1
        print(f"advance slice {slices}: code={code} "
              f"before={body.get('tick_before')} "
              f"after={body.get('tick_after')}", flush=True)
        if code != 200:
            break
    year_a, tick_a = clock(c)
    print(f"run A clock year={year_a} tick={tick_a} "
          f"(+{tick_a - tick0})", flush=True)
    check("run_a_advanced", tick_a >= target,
          f"tick {tick0} -> {tick_a}")

    # One planner tick to warm caches + snapshot.
    dec0, ev0 = journal_rows()
    base_dec = dec0[-1]["id"] if dec0 else 0
    code, _ = http("POST", "/v1/control/daemon/resume", {})
    print(f"loop resume code={code}", flush=True)

    def tick_done():
        decs, _evts = journal_rows()
        return decs and decs[-1]["id"] > base_dec
    wait_for(tick_done, 900, poll_s=5, label="planner tick")
    code, _ = http("POST", "/v1/control/daemon/pause", {})
    print(f"loop pause code={code}", flush=True)
    time.sleep(4)  # poller refresh while paused
    year_a, tick_a = clock(c)
    SUMMARY["run_a"] = {"year": year_a, "tick": tick_a}
    surf_a = surfaces("A_run_a")
    decs, evts = journal_rows()
    SUMMARY["A_journal"] = {
        "decisions": len(decs), "events": len(evts),
        "last_event_id": evts[-1]["id"] if evts else 0,
        "kinds_tail": [e["kind"] for e in evts[-15:]]}
    check("A_snapshot_names_run_a",
          surf_a["snapshot"]["code"] == 200
          and (surf_a["snapshot"]["snapshot_tick"]
               or surf_a["snapshot"]["tick"] or 0) > tick0,
          f"snapshot_tick={surf_a['snapshot']['snapshot_tick']} "
          f"tick={surf_a['snapshot']['tick']} start={tick0}")
    check("A_status_names_run_a",
          (surf_a["status"]["tick"] or 0) >= tick_a - 5,
          f"status tick={surf_a['status']['tick']} direct={tick_a}")

    # --- B: seed future, reload pristine save, daemon up, paused ---
    # Diary date inside run A (advanced >=3 days from 125-04-01),
    # past the rewound date.
    seed_future("125-04-03", "Run A day three. Void on rewind.")
    _decs, evts = journal_rows()
    ev_before_reload = evts[-1]["id"] if evts else 0
    print(f"reloading {SAVE} via reload_fort.py (DF kill/relaunch, "
          f"daemon up, loop paused) — load-save alone refuses "
          f"outside the title screen, and DF kill/relaunch is the "
          f"production rewind shape", flush=True)
    import subprocess
    proc = subprocess.run(
        [str(bringup.VENV), str(bringup.WT / "scripts"
                                / "reload_fort.py"),
         SAVE, "--exact", "--df-dir", str(bringup.SCRATCH_DF),
         "--display", bringup.DISPLAY,
         "--df-port", str(bringup.DF_PORT)],
        capture_output=True, text=True, timeout=600)
    print(proc.stdout[-2000:], flush=True)
    if proc.returncode != 0:
        print(proc.stderr[-2000:], flush=True)
        raise SystemExit(f"reload_fort rc={proc.returncode}")
    c.close()
    c = client()
    stack = json.loads((SCRATCH / "stack.json").read_text())
    bringup.record(stack["pids"]["daemon"])

    def loaded():
        try:
            st = status_direct(c)
        except Exception:
            return None
        if str(st.get("focus") or "").startswith("dwarfmode"):
            return st
        return None
    st_b = wait_for(loaded, 300, poll_s=1.5, label="reload dwarfmode")
    year_b, tick_b = clock(c)
    print(f"rewound clock year={year_b} tick={tick_b} "
          f"citizens={(st_b or {}).get('population')}", flush=True)
    SUMMARY["rewound"] = {"year": year_b, "tick": tick_b}
    check("world_rewound", tick_b < tick_a - 3000,
          f"tick {tick_a} -> {tick_b}")
    surfaces("B_immediate_paused")
    time.sleep(8)  # >2 poller intervals
    surf_b1 = surfaces("B_after_poller_paused")
    _decs, evts = journal_rows()
    new_evts = [e for e in evts if e["id"] > ev_before_reload]
    SUMMARY["B_new_events"] = [
        {"id": e["id"], "kind": e["kind"],
         "detail": str(e.get("detail"))[:200]} for e in new_evts]
    print(f"B new journal events: {SUMMARY['B_new_events']}",
          flush=True)
    check("B_status_not_void_timeline",
          surf_b1["status"]["code"] == 200
          and abs((surf_b1["status"]["tick"] or -1) - tick_b) <= 5,
          f"status tick={surf_b1['status']['tick']} direct={tick_b} "
          f"void was {tick_a}")
    snap_tick_b = (surf_b1["snapshot"]["snapshot_tick"]
                   or surf_b1["snapshot"]["tick"])
    check("B_snapshot_not_void_timeline",
          surf_b1["snapshot"]["code"] != 200
          or (snap_tick_b is not None and snap_tick_b <= tick_b + 5),
          f"code={surf_b1['snapshot']['code']} "
          f"snapshot_tick={surf_b1['snapshot']['snapshot_tick']} "
          f"tick={surf_b1['snapshot']['tick']} direct={tick_b} "
          f"void was {tick_a}")
    diary_text = (STATE_DIR / "diary.md").read_text()
    SUMMARY["B_diary_has_future"] = "125-04-03" in diary_text
    check("B_rewind_void_journaled_by_poller",
          any(e["kind"] == "rewind_void" for e in new_evts),
          str([e["kind"] for e in new_evts]))
    check("B_no_spurious_arrivals",
          not any(e["kind"] == "new_arrival" for e in new_evts),
          str([e["detail"] for e in new_evts
               if e["kind"] == "new_arrival"]))
    health_tick = surf_b1["health"]["tick_stagnant_last_tick"]
    check("B_health_not_void_timeline",
          health_tick is None
          or health_tick <= 125 * 403200 + tick_b + 5,
          f"health last_tick={health_tick} rewound abs="
          f"{125 * 403200 + tick_b} void abs={125 * 403200 + tick_a}")
    check("B_diary_future_voided_by_poller",
          "Run A day three" not in diary_text,
          f"future present={'Run A day three' in diary_text}")

    # --- C: one planner tick runs the tick-half rewind check ---
    decs, _evts = journal_rows()
    base_dec = decs[-1]["id"] if decs else 0
    code, _ = http("POST", "/v1/control/daemon/resume", {})
    print(f"loop resume (tick leg) code={code}", flush=True)

    def rewind_row():
        _d, ev = journal_rows()
        rows = [e for e in ev if e["kind"] == "rewind_void"
                and e["id"] > ev_before_reload]
        return rows or None
    rows = wait_for(rewind_row, 900, poll_s=5, label="rewind_void row")
    # Let the tick finish (decision lands) then pause.
    wait_for(lambda: (journal_rows()[0] or [{}])[-1].get("id", 0)
             > base_dec, 900, poll_s=5, label="tick decision")
    code, _ = http("POST", "/v1/control/daemon/pause", {})
    print(f"loop pause code={code}", flush=True)
    time.sleep(4)
    year_c, tick_c = clock(c)
    SUMMARY["after_tick"] = {"year": year_c, "tick": tick_c}
    check("C_rewind_void_journaled", bool(rows),
          str([r.get("detail") for r in rows or []])[:400])
    diary_text = (STATE_DIR / "diary.md").read_text()
    check("C_diary_future_voided",
          "Run A day three" not in diary_text
          and "voided" in diary_text,
          f"future present={'Run A day three' in diary_text}")
    from dfagent_harness.history import read_season_record
    summer = read_season_record(STATE_DIR, 125, "Summer")
    autumn = read_season_record(STATE_DIR, 125, "Autumn")
    check("C_season_future_voided", autumn is None,
          f"summer={'present' if summer else 'gone'} "
          f"autumn={'present' if autumn else 'gone'}")
    surf_c = surfaces("C_after_tick")
    snap_tick_c = (surf_c["snapshot"]["snapshot_tick"]
                   or surf_c["snapshot"]["tick"])
    check("C_snapshot_not_void_timeline",
          surf_c["snapshot"]["code"] == 200
          and snap_tick_c is not None
          and tick_b - 5 <= snap_tick_c <= tick_c + 5,
          f"snapshot_tick={snap_tick_c} rewound={tick_b} "
          f"direct={tick_c} void was {tick_a}")
    check("C_status_consistent",
          abs((surf_c["status"]["tick"] or -1) - tick_c) <= 5
          and surf_c["status"]["population"] == citizens0,
          f"status tick={surf_c['status']['tick']} direct={tick_c} "
          f"pop={surf_c['status']['population']} "
          f"start citizens={citizens0}")
    _decs, evts = journal_rows()
    SUMMARY["C_new_events"] = [
        {"id": e["id"], "kind": e["kind"],
         "detail": str(e.get("detail"))[:200]}
        for e in evts if e["id"] > ev_before_reload]

    # --- D: start-half on daemon restart, loop paused ---
    seed_future("125-04-03", "Run A day three again. Void at start.")
    stack = json.loads((SCRATCH / "stack.json").read_text())
    daemon_pid = stack["pids"]["daemon"]
    print(f"restarting daemon pid {daemon_pid} (SIGTERM)", flush=True)
    os.kill(daemon_pid, signal.SIGTERM)
    wait_for(lambda: not Path(f"/proc/{daemon_pid}").exists()
             or None, 60, poll_s=1, label="daemon exit")
    _d, evts = journal_rows()
    ev_before_restart = evts[-1]["id"] if evts else 0
    new_pid = bringup.start_daemon()
    bringup.record(new_pid)
    diary_text = (STATE_DIR / "diary.md").read_text()
    _d, evts = journal_rows()
    rows_d = [e for e in evts if e["kind"] == "rewind_void"
              and e["id"] > ev_before_restart]
    check("D_start_half_voids_before_tick",
          "Run A day three again" not in diary_text,
          f"future present={'Run A day three again' in diary_text} "
          f"rewind rows={[r.get('detail') for r in rows_d]}")
    surf_d = surfaces("D_after_restart")
    year_d, tick_d = clock(c)
    check("D_status_consistent",
          abs((surf_d["status"]["tick"] or -1) - tick_d) <= 5,
          f"status tick={surf_d['status']['tick']} direct={tick_d}")
    c.close()
    SUMMARY["verdict"] = ("PASS" if all(ch["ok"]
                                        for ch in SUMMARY["checks"])
                          else "FAIL")
    out = SCRATCH / "summary.json"
    out.write_text(json.dumps(SUMMARY, indent=2, default=str))
    print(f"verdict {SUMMARY['verdict']} summary {out}", flush=True)
    return 0 if SUMMARY["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
