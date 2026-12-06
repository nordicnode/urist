"""Resume the loop for a bounded window, then pause again.

Usage: tick_check.py <http-port> <state-dir> [seconds=120]
Resumes the planner loop (rule engine — no LLM leg), waits, and
re-pauses. The ticks run Daemon._derive_sites, whose result the
planner caches as _sites_cache; a snapshot fetched within 120 s
afterwards reads the tick's own derivation, not a fresh route
derivation. Prints the loop state before/after and the decisions
count, so the tick evidence is attributable.
"""
import json
import sqlite3
import sys
import time
import urllib.request

port = int(sys.argv[1])
state_dir = sys.argv[2]
wait_s = int(sys.argv[3]) if len(sys.argv) > 3 else 120
token = open(f"{state_dir}/token").read().strip()


def post(path):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        method="POST", data=b"",
        headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.status, resp.read().decode()[:200]


def get_control():
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/control/daemon",
        headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def decisions():
    con = sqlite3.connect(f"file:{state_dir}/journal.db?mode=ro",
                          uri=True, timeout=5.0)
    n = con.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
    con.close()
    return n


print("before:", get_control().get("loop_paused"),
      "decisions:", decisions())
print("resume ->", post("/v1/control/daemon/resume"))
time.sleep(wait_s)
print("after wait: loop_paused:",
      get_control().get("loop_paused"), "decisions:", decisions())
print("pause ->", post("/v1/control/daemon/pause"))
print("after pause: loop_paused:",
      get_control().get("loop_paused"), "decisions:", decisions())
