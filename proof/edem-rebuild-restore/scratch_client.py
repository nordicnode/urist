#!/usr/bin/env python3
"""Minimal client for the edem-rebuild-restore scratch daemon
(HTTP 8801).

Reads the bearer <redacted> from the scratch state dir (override with
EDEM_STATE_DIR). Usage:
  scratch_client.py health
  scratch_client.py resume              — resume the planner loop
  scratch_client.py pause               — pause the planner loop
  scratch_client.py act <action> <kwargs-json>
  scratch_client.py quicksave           — POST /v1/control/quicksave
  scratch_client.py daemon              — GET /v1/control/daemon
    (quicksave state lives here)

NOTE (edem PROOF): the real action endpoint is
POST /v1/actions/{name} with the kwargs dict as the body —
/v1/act 404s.
"""
import json
import os
import sys
import urllib.request
from pathlib import Path

STATE = Path(os.environ.get(
    "EDEM_STATE_DIR",
    "/home/mikey/urist/scratch/edem-rebuild-restore/state"))
BASE = "http://127.0.0.1:8801"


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


def main(argv):
    if not argv or argv[0] == "health":
        print(json.dumps(call("GET", "/v1/health"), indent=1)[:400])
        return 0
    if argv[0] == "resume":
        print(call("POST", "/v1/control/daemon/resume", {}))
        return 0
    if argv[0] == "pause":
        print(call("POST", "/v1/control/daemon/pause", {}))
        return 0
    if argv[0] == "quicksave":
        print(json.dumps(call("POST", "/v1/control/quicksave", {}),
                         indent=1))
        return 0
    if argv[0] == "daemon":
        print(json.dumps(call("GET", "/v1/control/daemon"), indent=1))
        return 0
    if argv[0] == "act":
        print(json.dumps(call("POST", "/v1/actions/" + argv[1],
                              json.loads(argv[2])), indent=1))
        return 0
    print("unknown command", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
