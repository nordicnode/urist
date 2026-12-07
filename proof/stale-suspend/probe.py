#!/usr/bin/env python3
"""Probe the scratch fort: citizens (labors + current job) and jobs.

Usage: .venv/bin/python proof/stale-suspend/probe.py [--root /home/mikey/urist]
Reads via actions._read_section (the sanctioned read path), never
UI keystrokes. Prints one line per citizen and one per job.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--root", default="/home/mikey/urist")
ap.add_argument("--rpc-port", type=int, default=5013)
args = ap.parse_args()
sys.path.insert(0, str(Path(args.root) / "src"))
from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

client = DFHackClient(port=args.rpc_port)
units = actions._read_section(client, "units")
jobs = actions._read_section(client, "jobs")
status = actions._read_section(client, "status")
print(f"tick={status.get('year_tick')} paused={status.get('paused')}")
for c in units.get("citizens") or []:
    job = c.get("job") or {}
    print(f"citizen #{c.get('id')} {c.get('name')} "
          f"labors={c.get('labors')} "
          f"job={job.get('type')}#{job.get('id')} "
          f"hunger={(c.get('counters') or {}).get('hunger')}")
for j in jobs.get("list") or []:
    print(f"job #{j.get('id')} {j.get('type')} "
          f"suspend={j.get('suspend')} pos={j.get('pos')}")
