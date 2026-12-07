#!/usr/bin/env python3
"""Watch the edem-rebuild-restore scratch journal (sqlite reads
only — no daemon calls, no game reads).

Prints new decision rows and daemon_event rows as they land, one
compact line each. This is the scenario's observation channel
(the edem PROOF's discipline: journal sqlite reads +
lightweight Lua reads only).

Usage (on Mikey's machine):
  /home/mikey/urist/.venv/bin/python \
    proof/edem-rebuild-restore/watch_journal.py \
    /home/mikey/urist/scratch/edem-rebuild-restore/state \
    [--once] [--interval 10]
"""
import json
import sqlite3
import sys
import time
from pathlib import Path


def _rows(db, last_dec, last_ev):
    dec = list(db.execute(
        "SELECT id, tick, action, goal_key, ok, result FROM decisions "
        "WHERE id > ? ORDER BY id ASC", (last_dec,)))
    ev = list(db.execute(
        "SELECT id, tick, kind, detail FROM daemon_events "
        "WHERE id > ? ORDER BY id ASC", (last_ev,)))
    return dec, ev


def main(argv):
    # argv is already sys.argv[1:]: argv[0] is the state dir.
    state_dir = Path(argv[0])
    db_path = state_dir / "journal.db"
    once = "--once" in argv
    interval = 10.0
    for a in argv:
        if a.startswith("--interval="):
            interval = float(a.split("=", 1)[1])
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    last_dec = db.execute(
        "SELECT COALESCE(MAX(id), 0) FROM decisions").fetchone()[0]
    last_ev = db.execute(
        "SELECT COALESCE(MAX(id), 0) FROM daemon_events").fetchone()[0]
    print(f"watching {db_path} from decision {last_dec}, "
          f"event {last_ev}", flush=True)
    while True:
        dec, ev = _rows(db, last_dec, last_ev)
        for (i, tick, action, goal_key, ok, result) in dec:
            last_dec = i
            print(json.dumps(
                {"decision": i, "tick": tick, "action": action,
                 "goal_key": goal_key, "ok": ok,
                 "result": (result or "")[:160]}), flush=True)
        for (i, tick, kind, detail) in ev:
            last_ev = i
            print(json.dumps(
                {"event": i, "tick": tick, "kind": kind,
                 "detail": (detail or "")[:200]}), flush=True)
        if once:
            return 0
        time.sleep(interval)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
