#!/usr/bin/env python3
"""Live proof for store building history (gap R3-P1-1), VM scratch.

Stack: Xvfb :121, DF RPC 5021, daemon HTTP 8797, fresh state dir
~/.config/df-agent-harness-scratch-storebldg-live, clean base
region2-00125-04-01 restored by scratch start_scratch.py.

Phases (argv[1]):
  baseline  paused reads: status, buildings, citizens, labors
  build     POST /v1/actions/build_workshop carpenter (loop paused)
  feed      store row + run-log map miss + diary feed workshops +
            completion phrase for the build day
  demolish  POST deconstruct_building, then feed/store re-check

Every phase appends one JSON record to live-proof.jsonl next to
this script and prints it. The daemon token is read from the
state dir and never printed.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

RPC_PORT = 5021
HTTP = "http://127.0.0.1:8797"
STATE_DIR = Path.home() / ".config" / \
    "df-agent-harness-scratch-storebldg-live"
EMPTY_RUN_LOGS = WORKTREE / "scratch" / "store-building-history" / \
    "no-run-logs"
LOG = HERE / "live-proof.jsonl"


def log(rec: dict) -> None:
    rec["t_wall"] = round(time.time(), 1)
    with open(LOG, "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")
    print(json.dumps(rec, indent=1, default=str), flush=True)


def read(client, section):
    return actions._read_section(client, section, timeout=30.0)


def status_of(client):
    s = read(client, "status")
    return s.get("status") or s


def http(method: str, path: str, body=None, timeout=900):
    token = (STATE_DIR / "token").read_text().strip()
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        HTTP + path, data=data, method=method,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode())


def baseline() -> int:
    client = DFHackClient(port=RPC_PORT)
    paused = actions.get_paused(client)
    status = status_of(client)
    buildings = read(client, "buildings")
    units = read(client, "units")
    cits = units.get("citizens") or []
    log({
        "phase": "baseline",
        "paused": paused,
        "date": status.get("date"),
        "year_tick": status.get("year_tick"),
        "focus": status.get("focus"),
        "buildings": [
            {k: b.get(k) for k in
             ("id", "type", "subtype", "center",
              "construction_stage")}
            for b in buildings.get("list") or []],
        "citizens": [
            {"id": c.get("id"), "name": c.get("name"),
             "pos": c.get("pos"), "idle": c.get("idle"),
             "labors": c.get("labors")}
            for c in cits],
    })
    return 0


def build() -> int:
    kind = sys.argv[2] if len(sys.argv) > 2 else "carpenter"
    pos = [int(x) for x in sys.argv[3].split(",")]
    client = DFHackClient(port=RPC_PORT)
    before = status_of(client)
    code, result = http("POST", "/v1/actions/build_workshop",
                        {"kind": kind, "pos": pos})
    after = status_of(client)
    buildings = read(client, "buildings")
    log({
        "phase": "build",
        "kind": kind, "pos": pos, "http": code,
        "tick_before": before.get("year_tick"),
        "date_before": before.get("date"),
        "tick_after": after.get("year_tick"),
        "date_after": after.get("date"),
        "paused_after": actions.get_paused(client),
        "result": result,
        "buildings_after": [
            {k: b.get(k) for k in
             ("id", "type", "subtype", "center",
              "construction_stage")}
            for b in buildings.get("list") or []],
    })
    return 0 if result.get("ok") else 1


def store_rows():
    db = STATE_DIR / "world.db"
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(
            "SELECT * FROM building_history ORDER BY id")]
    finally:
        con.close()


def feed() -> int:
    """Store row + run-log miss + diary feed for the build day.

    argv: feed <building_id> <center x,y,z> <day_start_year_tick>
    """
    bid = int(sys.argv[2])
    center = tuple(int(x) for x in sys.argv[3].split(","))
    day_start = int(sys.argv[4])
    from dfagent_harness.day_events import (
        read_workshop_map, workshop_map_from_store)
    from dfagent_harness.diary import (
        _completion_phrase, build_diary_feed, diary_prompt)
    from dfagent_harness.store import Store
    from dfagent_harness.planner import Journal

    rows = store_rows()
    row = next((r for r in rows if r["id"] == bid), None)
    EMPTY_RUN_LOGS.mkdir(parents=True, exist_ok=True)
    run_log_map = read_workshop_map(EMPTY_RUN_LOGS)
    store = Store(STATE_DIR / "world.db")
    journal = Journal(STATE_DIR / "journal.db")
    year = 125
    abs_start = year * 403200 + day_start
    abs_end = abs_start + 1199
    store_map = workshop_map_from_store(store, abs_start, abs_end)
    # Bus events only: the scratch df tree's dfh-events.jsonl is a
    # stale watch log from an old fort (year 333) and must not be
    # fed in; the daemon bus recorded this build's completion.
    feed_rec = build_diary_feed(
        store, journal, day_start, year=year,
        state_dir=STATE_DIR, run_logs_dir=EMPTY_RUN_LOGS)
    workshops = feed_rec.get("workshops")
    phrase_store = _completion_phrase(
        "ConstructBuilding", list(center), store_map, {})
    phrase_runlog = _completion_phrase(
        "ConstructBuilding", list(center), run_log_map, {})
    log({
        "phase": "feed",
        "building_id": bid, "center": list(center),
        "day_start_year_tick": day_start,
        "store_row": row,
        "store_rows_total": len(rows),
        "run_log_map": {str(k): v for k, v in
                        run_log_map.items()},
        "run_log_has_center": center in run_log_map,
        "store_map": {str(k): v for k, v in store_map.items()},
        "feed_workshops": workshops,
        "feed_has_center": any(
            w.get("pos") == list(center)
            for w in workshops or []),
        "completion_phrase_store_map": phrase_store,
        "completion_phrase_run_log_map": phrase_runlog,
        "prompt_finished_lines": [
            ln for msg in diary_prompt(feed_rec)
            for ln in str(msg.get("content") or "").splitlines()
            if "Finished:" in ln or "carpenter" in ln],
        "feed_keys": sorted(feed_rec.keys()),
        "feed_events": feed_rec.get("events"),
        "feed_summary": feed_rec.get("summary"),
    })
    ok = bool(row) and row.get("subtype") == "Carpenters" \
        and center not in run_log_map \
        and center in store_map \
        and phrase_store == "the carpenter's workshop"
    return 0 if ok else 1


def demolish() -> int:
    bid = int(sys.argv[2])
    client = DFHackClient(port=RPC_PORT)
    before = status_of(client)
    code, result = http("POST",
                        "/v1/actions/deconstruct_building",
                        {"building_id": bid})
    after = status_of(client)
    buildings = read(client, "buildings")
    log({
        "phase": "demolish",
        "building_id": bid, "http": code,
        "tick_before": before.get("year_tick"),
        "date_before": before.get("date"),
        "tick_after": after.get("year_tick"),
        "date_after": after.get("date"),
        "paused_after": actions.get_paused(client),
        "result": result,
        "building_still_listed": any(
            b.get("id") == bid
            for b in buildings.get("list") or []),
        "store_row_now": next(
            (r for r in store_rows() if r["id"] == bid), None),
    })
    return 0 if result.get("ok") else 1


def demolish_check() -> int:
    """argv: demolish-check <id> <center> <build_day> <later_day>"""
    bid = int(sys.argv[2])
    center = tuple(int(x) for x in sys.argv[3].split(","))
    build_day = int(sys.argv[4])
    later_day = int(sys.argv[5])
    from dfagent_harness.day_events import workshop_map_from_store
    from dfagent_harness.diary import build_diary_feed
    from dfagent_harness.store import Store
    from dfagent_harness.planner import Journal
    store = Store(STATE_DIR / "world.db")
    journal = Journal(STATE_DIR / "journal.db")
    year = 125
    maps = {}
    feeds = {}
    for label, day in (("build_day", build_day),
                       ("later_day", later_day)):
        abs_start = year * 403200 + day
        maps[label] = workshop_map_from_store(
            store, abs_start, abs_start + 1199)
        rec = build_diary_feed(
            store, journal, day, year=year,
            state_dir=STATE_DIR, run_logs_dir=EMPTY_RUN_LOGS)
        feeds[label] = rec.get("workshops")
    row = next((r for r in store_rows() if r["id"] == bid), None)
    log({
        "phase": "demolish-check",
        "building_id": bid, "center": list(center),
        "build_day_start": build_day,
        "later_day_start": later_day,
        "store_row": row,
        "build_day_map_has_center": center in maps["build_day"],
        "later_day_map_has_center": center in maps["later_day"],
        "build_day_feed_workshops": feeds["build_day"],
        "later_day_feed_workshops": feeds["later_day"],
    })
    ok = bool(row) and center in maps["build_day"] \
        and center not in maps["later_day"]
    return 0 if ok else 1


if __name__ == "__main__":
    phase = sys.argv[1]
    raise SystemExit({
        "baseline": baseline, "build": build,
        "feed": feed, "demolish": demolish,
        "demolish-check": demolish_check}[phase]())
