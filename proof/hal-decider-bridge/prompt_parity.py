#!/usr/bin/env python3
"""Prompt parity on the live scratch fort: compare GET
/v1/decider/prompt against a direct ModelDecider._prompt call
on the same snapshot text. Run from the worktree."""
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, "src")
from dfagent_harness.decision_llm import ModelDecider  # noqa: E402

STATE = Path("/home/mikey/urist/scratch/hal-decider-bridge/state")
tok = (STATE / "token").read_text().strip()


def get(p):
    req = urllib.request.Request(
        "http://127.0.0.1:8795" + p,
        headers={"Authorization": f"Bearer {tok}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


snap = get("/v1/snapshot")
text = snap.get("text") or snap.get("snap", {}).get("text", "")
tick = snap.get("snapshot_tick") or snap.get("tick")
prompt = get("/v1/decider/prompt")
d = ModelDecider(None)
cat, omitted = d._catalog()
expected = d._prompt(cat, text, tick)
print("snapshot_tick:", tick,
      "prompt tick:", prompt["snapshot_tick"],
      "loop:", prompt["loop_tick"])
print("omitted:", omitted)
print("messages identical:", prompt["messages"] == expected)
print("system identical:",
      prompt["system"] == expected[0]["content"])
print("user identical:",
      prompt["user"] == expected[1]["content"])
print("system chars:", len(prompt["system"]),
      "user chars:", len(prompt["user"]))
