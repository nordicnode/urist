#!/usr/bin/env python3
"""Minimal client for the planner-map-name-suspend scratch daemon.

Reads the bearer <redacted> from the scratch state dir. The state dir
is picked by --state (baseline|fixed, default fixed).

Planner counts come from GET /v1/control/daemon (the route that
serves daemon.status() incl. planner.eat_suspended_jobs); the
snapshot endpoint only carries the decider-prompt shape. Live
citizens/jobs come from scripts/dfh-observe.py (read-only RPC,
like the edem watch.py) — the daemon's own loop is left alone.

Usage (on Mikey's machine, from the worktree):
  scratch_client.py health
  scratch_client.py snapshot   — citizens on jobs + planner counts
  scratch_client.py counts     — eat/construction suspended counts
  scratch_client.py journal [N] — last N suspend/resume journal rows
"""
import json
import sqlite3
import subprocess
import sys
import urllib.request
from pathlib import Path

SCRATCH = Path("/home/mikey/urist/scratch/planner-map-name-suspend")
BASE = "http://127.0.0.1:8802"
WORKTREE = Path("/home/mikey/urist-worktrees/planner-map-name-suspend")
VENV = "/home/mikey/urist/.venv/bin/python"


def _state_dir() -> Path:
    which = "fixed"
    if "--state" in sys.argv:
        which = sys.argv[sys.argv.index("--state") + 1]
        sys.argv.remove("--state")
        sys.argv.remove(which)
    return SCRATCH / f"state-{which}"


# Only consume --state from argv when run as the CLI; an importing
# module (post.py) sets STATE itself and keeps its own argv.
STATE = _state_dir() if __name__ == "__main__" else SCRATCH / "state-fixed"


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


def control():
    return call("GET", "/v1/control/daemon")


def counts(s=None):
    c = control()
    pl = c.get("planner") or {}
    snap = snapshot()
    return {"loop_tick": snap.get("loop_tick"),
            "snapshot_tick": snap.get("snapshot_tick"),
            "planner_ticks": pl.get("ticks"),
            "eat_suspended_jobs": pl.get("eat_suspended_jobs"),
            "construction_suspended_jobs":
                pl.get("construction_suspended_jobs")}


def observe():
    out = subprocess.run(
        [VENV, str(WORKTREE / "scripts" / "dfh-observe.py"),
         "--port", "5018", "--section", "units,jobs,status",
         "--format", "json"],
        capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        raise SystemExit(f"dfh-observe failed: {out.stderr[:300]}")
    return json.loads(out.stdout)


def journal_rows(limit=10):
    db = STATE / "journal.db"
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        cur = con.execute(
            "SELECT id, tick, action, goal_key, kwargs, ok, result, "
            "detail FROM decisions WHERE action IN ('suspend_job', "
            "'resume_job') ORDER BY id DESC LIMIT ?", (limit,))
        rows = cur.fetchall()
    finally:
        con.close()
    out = []
    for r in rows:
        out.append({
            "id": r[0], "tick": r[1], "action": r[2],
            "goal_key": r[3],
            "kwargs": json.loads(r[4]) if isinstance(r[4], str)
            else r[4],
            "ok": r[5], "result": r[6],
            "detail": json.loads(r[7]) if isinstance(r[7], str)
            else r[7]})
    return out


def main(argv):
    if not argv or argv[0] == "health":
        print(json.dumps(call("GET", "/v1/health"), indent=1)[:400])
        return 0
    if argv[0] == "counts":
        print(json.dumps(counts(), indent=1))
        return 0
    if argv[0] == "snapshot":
        print(json.dumps(counts(), indent=1))
        s = observe()
        st = s.get("status") or {}
        print(f"tick={st.get('year_tick')} paused={st.get('paused')}")
        for c in (s.get("units") or {}).get("citizens") or []:
            ctr = c.get("counters") or {}
            job = c.get("job") or {}
            if job.get("id") is not None:
                print(f"  {c.get('name')} id={c.get('id')} "
                      f"hunger={ctr.get('hunger')} "
                      f"thirst={ctr.get('thirst')} "
                      f"job={job.get('type')}#{job.get('id')} "
                      f"idle={c.get('idle')}")
        for j in (s.get("jobs") or {}).get("list") or []:
            if j.get("suspend"):
                print(f"  SUSPENDED job #{j.get('id')} {j.get('type')}")
        return 0
    if argv[0] == "journal":
        n = int(argv[1]) if len(argv) > 1 else 10
        for row in journal_rows(n):
            print(json.dumps(row))
        return 0
    print("unknown command", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
