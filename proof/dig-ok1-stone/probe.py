#!/usr/bin/env python3
"""Probe for the dig-ok1-stone track against the scratch daemon.

Reads the bearer token from the scratch state dir. Commands:

  snapshot            — print tick/stone/drink/citizens + Dig section
  dig BOX MODE        — POST dig_to_completion (box "x0,y0,z0,x1,y1,z1")
  journal [N]         — last N journal decision rows
  digrows [N]         — last N dig/slab decision rows

Usage (from the worktree):
  proof/dig-ok1-stone/probe.py snapshot
"""
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8805"
STATE = Path("/home/hatch/.config/df-agent-harness-scratch-digok1-stone")


def _token() -> str:
    return (STATE / "token").read_text().strip()


def call(method: str, path: str, body=None, timeout=600):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + _token(),
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read() or b"{}")


def snapshot(wait_warm: bool = True):
    for _ in range(40 if wait_warm else 1):
        snap = call("GET", "/v1/snapshot")
        if "error" not in snap:
            return snap
        time.sleep(15)
    return snap


def _text(snap) -> str:
    text = snap.get("text") or snap.get("snapshot") or ""
    return text if isinstance(text, str) else json.dumps(text)


def show_snapshot() -> None:
    snap = snapshot()
    if "error" in snap:
        print("SNAPSHOT ERROR:", json.dumps(snap))
        return
    text = _text(snap)
    print("snapshot keys:", sorted(snap.keys()))
    # Structured stocks if present, else scrape the text.
    for key in ("tick", "stone", "drink", "food", "wood",
                "citizens", "date"):
        if key in snap:
            print(f"{key}={snap[key]!r}")
    for line in text.splitlines():
        low = line.lower()
        if any(k in low for k in (
                "stone", "dig ", "dig:", "down-stair", "stair",
                "tick", "citizens", "drink", "mason")):
            print(line)
    Path("/tmp/digok1-snap-full.json").write_text(
        json.dumps(snap, indent=1))
    print("(full snapshot saved to /tmp/digok1-snap-full.json)")


def do_dig(box_s: str, mode: str) -> None:
    box = [int(v) for v in box_s.split(",")]
    print(f"dig_to_completion box={box} mode={mode} ...", flush=True)
    t0 = time.time()
    try:
        res = call("POST", "/v1/actions/dig_to_completion",
                   {"box": box, "mode": mode}, timeout=900)
    except Exception as exc:  # noqa: BLE001 - report transport
        print(f"TRANSPORT FAIL after {time.time() - t0:.0f}s: {exc}")
        return
    print(f"took {time.time() - t0:.0f}s")
    print(json.dumps(res, indent=1)[:3000])


def journal_rows(limit=10, where=""):
    con = sqlite3.connect(f"file:{STATE / 'journal.db'}?mode=ro",
                          uri=True)
    try:
        q = ("SELECT id, tick, datetime(at, 'unixepoch'), decider,"
             " goal_key, action, decision, ok, status, result"
             f" FROM decisions {where} ORDER BY id DESC LIMIT ?")
        return con.execute(q, (limit,)).fetchall()
    finally:
        con.close()


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "snapshot"
    if cmd == "snapshot":
        show_snapshot()
        return 0
    if cmd == "dig":
        do_dig(sys.argv[2], sys.argv[3])
        return 0
    if cmd == "journal":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 10
        for r in journal_rows(n):
            print(r)
        return 0
    if cmd == "digrows":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 10
        where = ("WHERE goal_key LIKE 'slab:%' "
                 "OR goal_key = 'expansion:dig' "
                 "OR goal_key LIKE 'expansion:stairwell%' "
                 "OR action = 'dig_to_completion'")
        for r in journal_rows(n, where):
            print(r)
        return 0
    print(f"unknown command {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
