#!/usr/bin/env python3
"""LP-25 live proof driver (VM scratch only, :135/5035/8835).

Stages:
  A0 one planner tick on the pristine fort (ancestor Store
     sample + bus events at the rewound tick).
  A  advance run A >=3600 ticks, one planner tick: real Store
     samples and bus events dated in the run-A span.
  B  reload the pristine save with the daemon UP and loop
     PAUSED; after poller intervals (before any planner tick)
     the Store/bus residue past the rewound clock must be
     void, ancestor rows preserved, timeline_void marker in
     the bus journal, rewind_void journaled with counts.
  C  one planner tick: sampling resumes without wiping the
     ancestor sample (no clear_timeline).
  D  start-half: seed future Store/bus rows directly
     (disclosed fixture: residue left after the diary/season
     future was already voided), restart the daemon loop
     paused; the start check voids them before any tick.
  E  re-reach the run-A span (advance + tick): bus rows in
     the span are all new-timeline (seq past the marker).

Never touches :99/5000/8766. Summary in scratch summary.json.
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (SAVE, SCRATCH, STATE_DIR, WT, client, clock,  # noqa: E402
                    http, journal_rows, status_direct, wait_for)
import bringup  # noqa: E402

sys.path.insert(0, str(WT / "src"))
from dfagent_harness.day_events import read_day_events  # noqa: E402
from dfagent_harness.events import event_absolute_tick  # noqa: E402

SUMMARY: dict = {"checks": []}
TICKS_PER_YEAR = 403200


def check(name: str, ok: bool, detail: str) -> bool:
    SUMMARY["checks"].append({"name": name, "ok": bool(ok),
                              "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}", flush=True)
    return bool(ok)


def store_counts(abs_tick: int) -> dict:
    db = sqlite3.connect(f"file:{STATE_DIR / 'world.db'}?mode=ro",
                         uri=True)
    try:
        out = {}
        for table, col in (("trends", "tick"),
                           ("unit_history", "tick"),
                           ("deaths", "tick"),
                           ("job_first_seen", "first_tick")):
            out[table + "_future"] = db.execute(
                f"SELECT COUNT(*) FROM {table} WHERE {col} > ?",
                (abs_tick,)).fetchone()[0]
            out[table + "_total"] = db.execute(
                f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        out["building_future"] = db.execute(
            "SELECT COUNT(*) FROM building_history "
            "WHERE first_seen_tick > ? OR last_seen_tick > ?",
            (abs_tick, abs_tick)).fetchone()[0]
        out["building_total"] = db.execute(
            "SELECT COUNT(*) FROM building_history").fetchone()[0]
        for table in ("snapshots", "areas", "survey",
                      "job_accounting"):
            out[table + "_total"] = db.execute(
                f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        out["trend_ticks"] = [r[0] for r in db.execute(
            "SELECT DISTINCT tick FROM trends ORDER BY tick")]
        return out
    finally:
        db.close()


def bus_rows() -> list[dict]:
    path = STATE_DIR / "events.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(errors="replace").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            rows.append(event)
    return rows


def bus_future(abs_tick: int) -> list[dict]:
    return [e for e in bus_rows()
            if (dated := event_absolute_tick(e)) is not None
            and dated > abs_tick]


def one_tick(label: str) -> None:
    decs, _ = journal_rows()
    base = decs[-1]["id"] if decs else 0
    code, _ = http("POST", "/v1/control/daemon/resume", {})
    print(f"[{label}] loop resume code={code}", flush=True)
    wait_for(lambda: (journal_rows()[0] or [{}])[-1].get("id", 0)
             > base or None, 900, poll_s=5, label=f"{label} tick")
    code, _ = http("POST", "/v1/control/daemon/pause", {})
    print(f"[{label}] loop pause code={code}", flush=True)
    time.sleep(4)


def advance(c, target_tick: int, label: str) -> tuple[int, int]:
    slices = 0
    while clock(c)[1] < target_tick and slices < 12:
        code, body = http("POST", "/v1/control/advance-clock",
                          {"sleep_s": 30.0}, timeout=180)
        slices += 1
        print(f"[{label}] advance slice {slices}: code={code} "
              f"before={body.get('tick_before')} "
              f"after={body.get('tick_after')}", flush=True)
        if code != 200:
            break
    return clock(c)


def main() -> int:
    c = client()
    year0, tick0 = clock(c)
    abs0 = year0 * TICKS_PER_YEAR + tick0
    st0 = status_direct(c)
    print(f"start year={year0} tick={tick0} abs={abs0} "
          f"population={st0.get('population')}", flush=True)
    SUMMARY["start"] = {"year": year0, "tick": tick0, "abs": abs0}

    # --- A0: ancestor tick on the pristine fort ---
    one_tick("A0")
    year0b, tick0b = clock(c)
    counts0 = store_counts(abs0)
    SUMMARY["A0_store"] = counts0
    SUMMARY["A0_bus_total"] = len(bus_rows())
    print(f"A0 clock {year0b}/{tick0b} store={counts0} "
          f"bus={len(bus_rows())}", flush=True)
    check("A0_ancestor_sample",
          any(t <= abs0 for t in counts0["trend_ticks"]),
          f"trend_ticks={counts0['trend_ticks']} abs0={abs0}")

    # --- A: run A ---
    year_a, tick_a = advance(c, tick0 + 3600, "A")
    one_tick("A")
    year_a, tick_a = clock(c)
    abs_a = year_a * TICKS_PER_YEAR + tick_a
    counts_a = store_counts(abs0)
    future_bus_a = bus_future(abs0)
    SUMMARY["run_a"] = {"year": year_a, "tick": tick_a,
                        "abs": abs_a, "store": counts_a,
                        "bus_future": len(future_bus_a),
                        "bus_total": len(bus_rows()),
                        "bus_max_seq": max(
                            (e.get("seq") or 0 for e in bus_rows()),
                            default=0)}
    print(f"run A {year_a}/{tick_a} store_future="
          f"{ {k: v for k, v in counts_a.items() if 'future' in k} } "
          f"bus_future={len(future_bus_a)}", flush=True)
    check("run_a_advanced", tick_a >= tick0 + 3600,
          f"tick {tick0} -> {tick_a}")
    check("run_a_store_residue_exists",
          counts_a["trends_future"] > 0
          and counts_a["unit_history_future"] > 0,
          f"trends_future={counts_a['trends_future']} "
          f"unit_future={counts_a['unit_history_future']}")
    check("run_a_bus_residue_exists", len(future_bus_a) > 0,
          f"bus_future={len(future_bus_a)} "
          f"types={sorted({e.get('type') for e in future_bus_a})}")

    # --- B: reload pristine, daemon up, loop paused ---
    _decs, evts = journal_rows()
    ev_before = evts[-1]["id"] if evts else 0
    max_seq_a = SUMMARY["run_a"]["bus_max_seq"]
    import subprocess
    proc = subprocess.run(
        [str(bringup.VENV), str(bringup.WT / "scripts"
                                / "reload_fort.py"),
         SAVE, "--exact", "--df-dir", str(bringup.SCRATCH_DF),
         "--display", bringup.DISPLAY,
         "--df-port", str(bringup.DF_PORT)],
        capture_output=True, text=True, timeout=600)
    print(proc.stdout[-1500:], flush=True)
    if proc.returncode != 0:
        print(proc.stderr[-1500:], flush=True)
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
        return st if str(st.get("focus") or "").startswith(
            "dwarfmode") else None
    wait_for(loaded, 300, poll_s=1.5, label="reload dwarfmode")
    year_b, tick_b = clock(c)
    abs_b = year_b * TICKS_PER_YEAR + tick_b
    print(f"rewound {year_b}/{tick_b} abs={abs_b}", flush=True)
    SUMMARY["rewound"] = {"year": year_b, "tick": tick_b,
                          "abs": abs_b}
    check("world_rewound", tick_b < tick_a - 3000,
          f"tick {tick_a} -> {tick_b}")
    time.sleep(10)  # >3 poller intervals, loop still paused
    counts_b = store_counts(abs_b)
    future_bus_b = bus_future(abs_b)
    markers = [e for e in bus_rows()
               if e.get("type") == "timeline_void"]
    _decs, evts = journal_rows()
    new_evts = [e for e in evts if e["id"] > ev_before]
    SUMMARY["B_store"] = counts_b
    SUMMARY["B_bus_future"] = len(future_bus_b)
    SUMMARY["B_markers"] = markers
    SUMMARY["B_new_events"] = [
        {"id": e["id"], "kind": e["kind"],
         "detail": str(e.get("detail"))[:300]} for e in new_evts]
    print(f"B store={counts_b} bus_future={len(future_bus_b)} "
          f"markers={markers}", flush=True)
    print(f"B journal: {SUMMARY['B_new_events']}", flush=True)
    check("B_store_future_voided_paused",
          counts_b["trends_future"] == 0
          and counts_b["unit_history_future"] == 0
          and counts_b["deaths_future"] == 0
          and counts_b["building_future"] == 0
          and counts_b["job_first_seen_future"] == 0,
          str({k: v for k, v in counts_b.items()
               if "future" in k}))
    check("B_ancestor_preserved",
          any(t <= abs_b for t in counts_b["trend_ticks"]),
          f"trend_ticks={counts_b['trend_ticks']} abs_b={abs_b}")
    check("B_bus_future_voided_paused", len(future_bus_b) == 0,
          f"bus_future={len(future_bus_b)}")
    check("B_timeline_void_marker_seq",
          len(markers) == 1
          and (markers[0].get("seq") or 0) > max_seq_a,
          f"markers={markers} run_a_max_seq={max_seq_a}")
    void_rows = [e for e in new_evts
                 if e["kind"] == "rewind_void"]
    check("B_rewind_void_journaled_by_poller",
          bool(void_rows)
          and "voided bus journal rows" in str(
              void_rows[-1].get("detail")),
          str([e.get("detail") for e in void_rows])[:400])
    # A run-A day's feed (bus source isolated) has no run-A fact.
    run_a_day = (tick0 // 1200 + 2) * 1200
    feed = read_day_events(STATE_DIR / "events.jsonl", year_b,
                           run_a_day)
    SUMMARY["B_feed_run_a_day"] = {
        "day_start": run_a_day, "has_events": feed["has_events"],
        "reports": feed["reports"],
        "completions": feed["completions"],
        "deaths": feed["deaths"]}
    check("B_run_a_day_feed_clean", not feed["has_events"],
          f"day={run_a_day} has_events={feed['has_events']} "
          f"reports={feed['reports']} "
          f"completions={len(feed['completions'])}")
    code, body = http("GET", "/v1/status", timeout=30)
    check("B_status_rewound",
          code == 200 and abs((body.get("tick") or -1) - tick_b) <= 5,
          f"status tick={body.get('tick')} direct={tick_b}")

    # --- C: one tick, ancestor sample survives sampling ---
    one_tick("C")
    year_c, tick_c = clock(c)
    counts_c = store_counts(abs_b)
    SUMMARY["C_store"] = counts_c
    check("C_ancestor_survives_tick",
          any(t <= abs_b for t in counts_c["trend_ticks"]),
          f"trend_ticks={counts_c['trend_ticks']}")
    code, body = http("GET", "/v1/snapshot", timeout=180)
    snap_tick = body.get("snapshot_tick") or body.get("tick")
    check("C_snapshot_rewound_timeline",
          code == 200 and snap_tick is not None
          and snap_tick <= tick_c + 5,
          f"code={code} snapshot_tick={snap_tick} direct={tick_c}")

    # --- D: start-half residue seed + daemon restart ---
    future_abs = abs_b + 7200
    db = sqlite3.connect(str(STATE_DIR / "world.db"))
    db.execute("INSERT OR REPLACE INTO trends VALUES "
               "('drink', ?, 1)", (future_abs,))
    db.execute("INSERT OR REPLACE INTO deaths VALUES "
               "(999001, ?, 'seeded run-A death', '', '')",
               (future_abs,))
    db.commit()
    db.close()
    rows = bus_rows()
    # +100: the stopping daemon still publishes (save/stopped)
    # with its in-memory seq; the fixture must not collide.
    seed_seq = max((e.get("seq") or 0 for e in rows), default=0) + 100
    with open(STATE_DIR / "events.jsonl", "a") as fh:
        fh.write(json.dumps({
            "seq": seed_seq, "id": f"evt-{seed_seq}",
            "type": "unit_death", "severity": "warning",
            "urgency": "soon", "tick": tick_b + 7200,
            "year": year_b, "at": int(time.time()),
            "source": "seed",
            "data": {"unit_id": 999001}}) + "\n")
    print(f"D seeded future store/bus rows abs={future_abs} "
          f"seq={seed_seq} (disclosed fixture)", flush=True)
    stack = json.loads((SCRATCH / "stack.json").read_text())
    daemon_pid = stack["pids"]["daemon"]
    _d, evts = journal_rows()
    ev_before_restart = evts[-1]["id"] if evts else 0
    os.kill(daemon_pid, signal.SIGTERM)
    wait_for(lambda: not Path(f"/proc/{daemon_pid}").exists()
             or None, 120, poll_s=1, label="daemon exit")
    new_pid = bringup.start_daemon()
    bringup.record(new_pid)
    year_d, tick_d = clock(c)
    abs_d = year_d * TICKS_PER_YEAR + tick_d
    counts_d = store_counts(abs_d)
    future_bus_d = bus_future(abs_d)
    markers_d = [e for e in bus_rows()
                 if e.get("type") == "timeline_void"]
    _d, evts = journal_rows()
    rows_d = [e for e in evts if e["kind"] == "rewind_void"
              and e["id"] > ev_before_restart]
    SUMMARY["D_store"] = counts_d
    SUMMARY["D_bus_future"] = len(future_bus_d)
    SUMMARY["D_markers"] = markers_d
    print(f"D clock {year_d}/{tick_d} store_future="
          f"{ {k: v for k, v in counts_d.items() if 'future' in k} } "
          f"bus_future={len(future_bus_d)} markers={markers_d}",
          flush=True)
    check("D_start_half_voids_residue",
          counts_d["trends_future"] == 0
          and counts_d["deaths_future"] == 0
          and len(future_bus_d) == 0,
          f"trends_future={counts_d['trends_future']} "
          f"deaths_future={counts_d['deaths_future']} "
          f"bus_future={len(future_bus_d)}")
    check("D_marker_and_journal",
          len(markers_d) >= 2 and bool(rows_d),
          f"markers={len(markers_d)} "
          f"journal={[e.get('detail') for e in rows_d]}"[:400])

    # --- E: re-reach the run-A span on the new timeline ---
    # Stale = published before the B void marker. Rows between
    # the rewound tick and the D restart (seq past the B
    # marker, dated <= the D clock) are new-timeline rows.
    marker_seq = markers[0].get("seq") or 0
    year_e, tick_e = advance(c, tick_a, "E")
    one_tick("E")
    year_e, tick_e = clock(c)
    span_rows = [e for e in bus_rows()
                 if (dated := event_absolute_tick(e)) is not None
                 and abs_b < dated
                 and e.get("type") != "timeline_void"]
    stale = [e for e in span_rows
             if (e.get("seq") or 0) <= marker_seq]
    SUMMARY["E"] = {"year": year_e, "tick": tick_e,
                    "span_bus_rows": len(span_rows),
                    "stale_seq_rows": len(stale),
                    "marker_seq": marker_seq}
    print(f"E clock {year_e}/{tick_e} span_rows={len(span_rows)} "
          f"stale={len(stale)} marker_seq={marker_seq}", flush=True)
    check("E_rereached_span",
          tick_e >= tick_a - 1200,
          f"tick {tick_e} run_a {tick_a}")
    check("E_span_rows_are_new_timeline", len(stale) == 0,
          f"stale={[(e.get('seq'), e.get('type')) for e in stale]}")
    c.close()
    SUMMARY["verdict"] = ("PASS" if all(
        ch["ok"] for ch in SUMMARY["checks"]) else "FAIL")
    out = SCRATCH / "summary.json"
    out.write_text(json.dumps(SUMMARY, indent=2, default=str))
    print(f"verdict {SUMMARY['verdict']} summary {out}", flush=True)
    return 0 if SUMMARY["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
