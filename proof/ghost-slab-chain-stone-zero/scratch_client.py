#!/usr/bin/env python3
"""Minimal client for the ghost-slab-chain-stone-zero scratch daemon.

Reads the bearer token from the scratch state dir. The state dir
is picked by --state (baseline|fixed, default baseline).

Usage (from the worktree):
  scratch_client.py snapshot   — tick/stone/drink/citizens/ghosts
  scratch_client.py journal [N] — last N journal rows
  scratch_client.py slab [N]   — last N slab/dig/1d2 journal rows
  scratch_client.py suggestion — the snapshot's Suggested action line
"""
import json
import sqlite3
import sys
import urllib.request
from pathlib import Path

SCRATCH = Path("/home/hatch/workspace/df-agent-harness/scratch/"
               "ghost-slab-chain-stone-zero")
BASE = "http://127.0.0.1:8800"


def _state_dir() -> Path:
    which = "baseline"
    if "--state" in sys.argv:
        which = sys.argv[sys.argv.index("--state") + 1]
        sys.argv.remove("--state")
        sys.argv.remove(which)
    return SCRATCH / f"state-{which}"


STATE = _state_dir()


def _token() -> str:
    return (STATE / "token").read_text().strip()


def call(method: str, path: str, body=None):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + _token(),
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def snapshot():
    return call("GET", "/v1/snapshot")


def journal_db():
    return STATE / "journal.db"


def rows(limit=10, where=""):
    con = sqlite3.connect(f"file:{journal_db()}?mode=ro", uri=True)
    try:
        q = ("SELECT id, tick, datetime(at, 'unixepoch'), decider,"
             " goal_key, action, decision, ok, status FROM decisions"
             f" {where} ORDER BY id DESC LIMIT ?")
        return con.execute(q, (limit,)).fetchall()
    finally:
        con.close()


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "snapshot"
    if cmd == "snapshot":
        snap = snapshot()
        print(json.dumps(snap, indent=1)[:6000])
        return 0
    if cmd == "suggestion":
        snap = snapshot()
        text = snap.get("text") or snap.get("snapshot") or ""
        if isinstance(text, dict):
            text = json.dumps(text)
        for line in str(text).splitlines():
            if "Suggested action" in line or "SUGGEST" in line:
                print(line)
        print("--- (full snapshot keys:", sorted(snap.keys()), ")")
        return 0
    if cmd == "journal":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 10
        for r in rows(n):
            print(r)
        return 0
    if cmd == "slab":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 10
        where = ("WHERE goal_key LIKE 'slab:%' "
                 "OR goal_key = 'expansion:dig' "
                 "OR goal_key = 'survival:last-dwarf-insane' "
                 "OR action = 'dig_to_completion'")
        for r in rows(n, where):
            print(r)
        return 0
    print(f"unknown command {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
