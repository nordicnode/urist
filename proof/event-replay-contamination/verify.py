#!/usr/bin/env python3
"""Live scratch proof: event-replay contamination.

Leg A: append the live phantom record (unit 10280, year 124 (past-dated vs the year-125 fort, the live shape))
plus a 1200-record job burst (bigger than the bus ring) to the
scratch watch log; the daemon drains and journals them once;
the snapshot Events section must not show the phantom death.
Leg B: stop the daemon, delete drain-offset.json (offset
lost — the live trigger), restart: the whole log replays;
journal counts must not grow (durable identity dedup) and the
snapshot must still not show the phantom.
Leg C is separate (real death) — see PROOF.md.
"""
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path("/home/hatch/workspace/urist-event-replay")
SCRATCH = ROOT / "scratch/event-replay-contamination"
STATE = SCRATCH / "state"
WATCH = SCRATCH / "df/dfh-events.jsonl"
JOURNAL = STATE / "events.jsonl"
HTTP = "http://127.0.0.1:8810"
VENV = "/home/hatch/workspace/df-agent-harness/.venv/bin/python"
results = {}


def journal_counts():
    counts = {}
    phantom = 0
    job_keys = []
    for line in JOURNAL.read_text().splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        counts[e.get("type")] = counts.get(e.get("type"), 0) + 1
        if e.get("type") == "unit_death" and \
                (e.get("data") or {}).get("unit_id") == 10280:
            phantom += 1
        if e.get("type") == "job_completed":
            job_keys.append(e.get("dedup_key"))
    counts["job_completed_distinct"] = len(set(job_keys))
    return counts, phantom


def snapshot_events():
    token = (STATE / "token").read_text().strip()
    req = urllib.request.Request(
        HTTP + "/v1/snapshot",
        headers={"Authorization": f"Bearer {token}"})
    for _ in range(60):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                snap = json.loads(r.read())
            break
        except urllib.error.HTTPError as exc:
            if exc.code != 503:
                raise
            time.sleep(5)  # snapshot cache warming
        except urllib.error.URLError:
            time.sleep(5)  # daemon restarting
    else:
        raise RuntimeError("snapshot stayed 503")
    sections = snap.get("sections") or {}
    return sections.get("events", ""), snap


def wait_for(pred, timeout=120, what=""):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(2)
    print(f"TIMEOUT waiting for {what}", flush=True)
    return False


def daemon(cmd):
    r = subprocess.run(
        [VENV, str(ROOT / "scripts/scratch_daemon.py"),
         "--state-dir", str(STATE),
         "--df-dir", str(SCRATCH / "df"),
         "--http-port", "8810", "--df-port", "5026",
         "--display", ":127", cmd],
        capture_output=True, text=True, timeout=300)
    print(r.stdout[-500:], r.stderr[-500:], flush=True)
    return r.returncode


# Leg A
records = [{"kind": "UNIT_DEATH", "unit_id": 10280,
            "tick": 13854, "year": 124}]
records += [{"kind": "JOB_COMPLETED", "job_id": 90000 + n,
             "job_type": "BrewDrink", "worker_id": 7,
             "tick": 20000 + n, "year": 124}
            for n in range(1200)]
if not WATCH.exists() or WATCH.stat().st_size < 1000:
    with open(WATCH, "a") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")
ok = wait_for(lambda: journal_counts()[1] == 1, 180, "phantom drain")
counts_a, phantom_a = journal_counts()
events_a, _ = snapshot_events()
results["leg_a"] = {
    "drained": ok, "phantom_journal_rows": phantom_a,
    "job_completed_rows": counts_a.get("job_completed", 0),
    "job_completed_distinct":
        counts_a.get("job_completed_distinct", 0),
    "snapshot_shows_phantom": "10280" in events_a,
    "events_section": events_a[:400]}
print("LEG A", json.dumps(results["leg_a"]), flush=True)

# Leg B: offset lost + daemon restart = full replay.
print("stopping daemon", flush=True)
daemon("stop")
time.sleep(3)
(STATE / "drain-offset.json").unlink(missing_ok=True)
print("offset deleted; restarting daemon", flush=True)
daemon("start")
# Give the poller several drain cycles to replay the whole log.
time.sleep(45)
counts_b, phantom_b = journal_counts()
events_b, _ = snapshot_events()
results["leg_b"] = {
    "phantom_journal_rows": phantom_b,
    "job_completed_rows": counts_b.get("job_completed", 0),
    "job_completed_distinct":
        counts_b.get("job_completed_distinct", 0),
    "snapshot_shows_phantom": "10280" in events_b,
    "events_section": events_b[:400]}
print("LEG B", json.dumps(results["leg_b"]), flush=True)

passed = (results["leg_a"]["drained"]
          and phantom_a == 1 and phantom_b == 1
          # No replayed identity duplicated; genuine new
          # completions during the restart window may add rows.
          and counts_b.get("job_completed", 0)
          == counts_b.get("job_completed_distinct", 0)
          and counts_a.get("job_completed", 0)
          == counts_a.get("job_completed_distinct", 0)
          and not results["leg_a"]["snapshot_shows_phantom"]
          and not results["leg_b"]["snapshot_shows_phantom"])
results["passed"] = passed
(ROOT / "proof/event-replay-contamination/results-ab.json"
 ).write_text(json.dumps(results, indent=2))
print("PASSED" if passed else "FAILED")
sys.exit(0 if passed else 1)
