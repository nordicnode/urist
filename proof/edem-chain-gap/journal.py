#!/usr/bin/env python3
"""Tail the scratch daemon's journal for eat-suspend/resume rows.

Read-only sqlite3 (URI mode=ro) — no game contact, so it cannot
wedge the daemon the way dense full collects can (edem lesson).
Prints each new needs:eat-suspend: / needs:eat-resume: decision
row as it lands, plus a heartbeat line with the latest tick and
decision count every poll so a stalled daemon is visible.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \
    proof/edem-chain-gap/journal.py \
    --state-dir /home/mikey/urist/scratch/edem-chain-gap/state-fixed
"""
import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path


def _rows(db: Path, after: int):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        cur = con.execute(
            "SELECT id, tick, action, goal_key, kwargs, ok, result "
            "FROM decisions WHERE id > ? AND "
            "(goal_key LIKE 'needs:eat-suspend:%' "
            "OR goal_key LIKE 'needs:eat-resume:%') "
            "ORDER BY id", (after,))
        return cur.fetchall()
    finally:
        con.close()


def _latest(db: Path):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        row = con.execute(
            "SELECT MAX(tick), COUNT(*) FROM decisions").fetchone()
        return row
    finally:
        con.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", required=True)
    ap.add_argument("--interval", type=int, default=30)
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()
    db = Path(args.state_dir) / "journal.db"
    last = 0
    while True:
        if not db.exists():
            print("journal.db not present yet", flush=True)
        else:
            try:
                for row in _rows(db, last):
                    last = max(last, row[0])
                    print(json.dumps({
                        "id": row[0], "tick": row[1],
                        "action": row[2], "goal_key": row[3],
                        "kwargs": json.loads(row[4])
                        if isinstance(row[4], str) else row[4],
                        "ok": row[5], "result": row[6],
                    }), flush=True)
                tick, count = _latest(db)
                print(f"heartbeat tick={tick} decisions={count} "
                      f"last_eat_row={last}", flush=True)
            except Exception as exc:  # noqa: BLE001 - tail must not die
                print(f"journal read error: {exc!r}", flush=True)
        if args.once:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
