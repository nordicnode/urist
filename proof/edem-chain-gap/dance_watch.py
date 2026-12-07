#!/usr/bin/env python3
"""Watch for Mestthos's next eat-suspend, then freeze the game.

The dance (see dance_burst.py) needs the game frozen with the
suspended job still in the jobs list. Triggering on the planner
tick's "done" line is TOO LATE: the game advances ~2000 ticks
during a tick's execution (the tick is slow, the game runs), so
by the "done" line the dwarf has already taken the next job and
the old one has vanished (watch #3 froze at tick 180401's done
line, but the game was already at 182600 and job #356 was gone).
This script therefore triggers on the suspend ROW appearing in
the journal (during the tick, right after the decide phase) and
pauses the DAEMON LOOP FIRST — the tick-end unpause returns
early when the loop is paused, so the game is never unpaused by
the finishing tick — then pauses the GAME. It prints the suspend
(job id, tick, hunger) and exits. The game stays paused and the
loop stays paused until the operator resumes them.

Baseline: only a suspend with a decision id greater than the max
id at startup counts (an older suspend is stale — watch #2 fired
on a pre-existing row and froze the game before the next tick
could run).

Usage:
  dance_watch.py --unit 5412 --state dance [--timeout 1800]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import time
import urllib.request
from pathlib import Path

SCRATCH = Path("/home/mikey/urist/scratch/edem-chain-gap")
BASE = "http://127.0.0.1:8800"


def _token(state_dir: Path) -> str:
    return (state_dir / "token").read_text().strip()


def _http(method: str, path: str, token: str, body=None):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--unit", type=int, default=5412)
    ap.add_argument("--state", default="dance")
    ap.add_argument("--timeout", type=float, default=1800.0)
    args = ap.parse_args(argv)
    state_dir = SCRATCH / f"state-{args.state}"
    token = _token(state_dir)
    db_path = state_dir / "journal.db"
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        baseline = con.execute(
            "SELECT MAX(id) FROM decisions").fetchone()[0] or 0
        con.close()
    except sqlite3.Error:
        baseline = 0
    print(f"baseline max decision id: {baseline}", flush=True)
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            rows = con.execute(
                "SELECT id, tick, kwargs, reason FROM decisions "
                "WHERE goal_key = ? AND id > ? AND ok = 1 "
                "ORDER BY id ASC LIMIT 1",
                (f"needs:eat-suspend:{args.unit}", baseline)
            ).fetchall()
            con.close()
        except sqlite3.Error:
            rows = []
        if rows:
            row = rows[0]
            kwargs = json.loads(row[2]) if row[2] else {}
            print(f"SUSPEND seen: decision {row[0]} tick {row[1]} "
                  f"job {kwargs.get('job_id')} unit {args.unit}",
                  flush=True)
            print(f"reason: {(row[3] or '')[:160]}", flush=True)
            # Loop FIRST: the finishing tick's tail skips its
            # unpause when the loop is paused, so the game is
            # never unpaused by it. Then the game.
            print(_http("POST", "/v1/control/daemon/pause",
                        token, {}), flush=True)
            print(_http("POST", "/v1/actions/pause", token,
                        {"paused": True}), flush=True)
            print(f"FROZEN: loop paused, game paused, "
                  f"old job {kwargs.get('job_id')}", flush=True)
            return 0
        time.sleep(0.5)
    print("TIMEOUT waiting for a suspend for unit "
          f"{args.unit}", flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
