#!/usr/bin/env python3
"""Live proof: suggestion/proposal rejection audit trail.

Modes: before (pre-fix daemon) / after (post-fix daemon).
Forces real rejections through the external-decider path on the
scratch stack (HTTP 8802) and shows where the reasons land:
journal.db daemon_events (sqlite), GET /v1/journal (API), and
the next snapshot's REJECTED lines (model feedback).
"""
import json
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

WT = Path.home() / "workspace/df-agent-harness-worktrees" / \
    "suggestion-rejection-audit"
STATE = WT / "scratch/suggestion-rejection-audit/state"
BASE = "http://127.0.0.1:8802"
TOKEN = (STATE / "token").read_text().strip()


def req(method, path, body=None):
    r = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=120) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def events(kind=None):
    db = sqlite3.connect(STATE / "journal.db")
    q = "SELECT id,tick,kind,detail FROM daemon_events"
    args = ()
    if kind:
        q += " WHERE kind=?"
        args = (kind,)
    rows = db.execute(q + " ORDER BY id", args).fetchall()
    db.close()
    return rows


def wait_event(kind, needle, timeout=180):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for row in events(kind):
            if needle in (row[3] or ""):
                return row
        time.sleep(3)
    return None


def snapshot():
    deadline = time.time() + 300
    while True:
        status, body = req("GET", "/v1/snapshot")
        if status == 200:
            return body
        assert time.time() < deadline, (status, body)
        time.sleep(5)


def post(actions, reasoning):
    snap = snapshot()
    status, body = req("POST", "/v1/decider/decision", {
        "base_snapshot_tick": snap.get("tick"),
        "base_loop_tick": snap.get("loop_tick"),
        "actions": actions, "reasoning": reasoning})
    print(f"POST decision -> {status} {body}")
    return body


def main():
    mode = sys.argv[1]
    print(f"=== mode={mode} ===")
    snap = snapshot()
    print(f"snapshot tick={snap.get('tick')} "
          f"loop_tick={snap.get('loop_tick')}")

    # 1. All-invalid proposal: unknown action + bad building id.
    post([{"action": "frobnicate_widget", "kwargs": {},
           "reason": "audit probe: unknown action"},
          {"action": "queue_job",
           "kwargs": {"building_id": "bldg_999999", "job": "brew"},
           "reason": "audit probe: nonexistent building"}],
         "audit probe 1")
    row = wait_event("model_action_rejected", "frobnicate_widget")
    print("sqlite model_action_rejected:", row)
    row2 = wait_event("model_action_rejected", "queue_job")
    print("sqlite model_action_rejected:", row2)

    # 2. API queryability of the rejection reason.
    status, body = req("GET", "/v1/journal?limit=5")
    print(f"GET /v1/journal -> {status} keys={sorted(body)}")
    status, body = req(
        "GET", "/v1/journal?event_kind=model_action_rejected&limit=5")
    print(f"GET /v1/journal?event_kind=model_action_rejected -> "
          f"{status} keys={sorted(body)}")
    if "events" in body:
        for ev in body["events"]:
            print("  api event:", ev)

    # 3. Duplicate identical proposals (dedup path).
    post([{"action": "set_civilian_alert", "kwargs": {},
           "reason": "audit probe dup A"},
          {"action": "set_civilian_alert", "kwargs": {},
           "reason": "audit probe dup B"}],
         "audit probe 2")
    row = wait_event("model_action_rejected", "duplicate",
                     timeout=90)
    print("sqlite duplicate-rejection event:", row)

    # 4. Inbox overwrite: second POST replaces unconsumed first.
    post([{"action": "frobnicate_overwritten", "kwargs": {},
           "reason": "audit probe overwritten"}],
         "audit probe 3a")
    body = post([{"action": "frobnicate_survivor", "kwargs": {},
                  "reason": "audit probe survivor"}],
                "audit probe 3b")
    print("overwrite replaced flag:", body.get("replaced"))
    row = wait_event("hal_decision_replaced", "frobnicate",
                     timeout=30)
    print("sqlite hal_decision_replaced event:", row)
    row = wait_event("model_action_rejected", "frobnicate_survivor")
    print("sqlite survivor rejection:", row)
    gone = [r for r in events()
            if "frobnicate_overwritten" in (r[3] or "")]
    print("sqlite rows mentioning overwritten action:", gone)

    # 5. Model feedback: REJECTED lines in a later snapshot.
    time.sleep(20)
    snap = snapshot()
    text = snap.get("text") or ""
    lines = [ln for ln in text.splitlines() if "REJECTED" in ln]
    print("snapshot REJECTED lines:", lines)
    print(f"=== mode={mode} done ===")


if __name__ == "__main__":
    main()
