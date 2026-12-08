#!/usr/bin/env python
"""Live proof probe for snapshot-section-starvation.

Against the scratch daemon (HTTP 8798, loop paused) + scratch DF
(RPC 5022) brought up by bringup.py:

1. GET /v1/snapshot (fresh collect, restashes cache) — critical
   sections present with real numbers/sites.
2. GET /v1/decider/prompt — 200, carries snapshot_age_s.
3. Composed flood on the LIVE collect: 60 hostiles injected into
   the live state (live pos shape) -> real build_attention +
   assemble -> Attention bounded, critical sections present.
   (Before-fix measurement, same items: 14,186 tokens and fit()
   dropped the critical sections — see PROOF.md.)
4. --stale-wait: sleep until the cache is >600 s old, then
   prompt must 503 NO_SNAPSHOT/stale, snapshot must
   fresh-collect (fresh=true), prompt must answer 200 again.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/snapshot-section-starvation")
STATE_DIR = Path("/home/hatch/workspace/df-agent-harness/scratch"
                 "/snapshot-section-starvation/state")
BASE = "http://127.0.0.1:8798"
sys.path.insert(0, str(WT / "src"))

TOKEN = (STATE_DIR / "token").read_text().strip()
CRITICAL = ("stocks", "buildings", "placement", "jobs", "dig")


def req(path, timeout=180):
    r = urllib.request.Request(
        BASE + path, headers={"Authorization": f"Bearer {TOKEN}"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


def main() -> int:
    out = {}
    status, snap = req("/v1/snapshot")
    assert status == 200, (status, snap)
    sections = snap.get("sections") or {}
    out["snapshot"] = {
        "status": status, "fresh": snap.get("fresh"),
        "tick": snap.get("tick"), "tokens": snap.get("tokens"),
        "sections": sorted(sections),
        "critical_present": {k: k in sections for k in CRITICAL},
        "stocks_head": (sections.get("stocks") or "").split("\n")[0],
        "placement_head": (sections.get("placement")
                           or "").split("\n")[:3],
        "attention_tokens": None,
    }
    from dfagent_harness.assembler import TokenAccountant
    out["snapshot"]["attention_tokens"] = TokenAccountant.count(
        sections.get("attention") or "")
    assert all(out["snapshot"]["critical_present"].values()), out

    status, prompt = req("/v1/decider/prompt")
    assert status == 200, (status, prompt)
    out["prompt_fresh"] = {"status": status,
                           "snapshot_tick": prompt.get("snapshot_tick"),
                           "snapshot_age_s": prompt.get("snapshot_age_s")}

    # Composed flood on the live collect.
    from dfhack_rpc import DFHackClient
    from dfagent_harness import observe
    from dfagent_harness.assembler import assemble
    from dfagent_harness.read_safety import paused_read
    client = DFHackClient("127.0.0.1", 5022, timeout=60.0)
    state = paused_read(client, lambda: observe.collect(client))
    citizens = (state.get("units") or {}).get("citizens") or []
    base_pos = (citizens[0].get("pos") if citizens else [90, 90, 65])
    state["units"]["hostiles"] = [
        {"id": 900000 + i, "race": "GOBLIN",
         "pos": [base_pos[0] + (i % 10), base_pos[1], base_pos[2]]}
        for i in range(60)]
    placement = {"workshop": [
        {"pos": [10, 10, base_pos[2]], "kind": "workshop",
         "width": 3, "height": 3, "reachable": True,
         "why": "free + reachable"}]}
    flood = assemble(state, store=None, placement=placement,
                     surface_z=base_pos[2])
    fsections = flood["sections"]
    out["flood"] = {
        "tokens": flood["tokens"], "cuts": flood["cuts"],
        "attention_tokens": TokenAccountant.count(
            fsections.get("attention") or ""),
        "critical_present": {k: k in fsections for k in CRITICAL},
        "stocks_head": (fsections.get("stocks") or "").split("\n")[0],
        "hidden_line": [ln for ln in
                        (fsections.get("attention") or "").split("\n")
                        if "not shown" in ln],
    }
    assert all(out["flood"]["critical_present"].values()), out
    assert out["flood"]["attention_tokens"] < 1500, out

    if "--stale-wait" in sys.argv:
        # Cache was restashed by the first fetch; wait past the
        # 600 s bound (loop paused: no tick refreshes it).
        t0 = time.monotonic()
        while time.monotonic() - t0 < 615:
            time.sleep(15)
        status, prompt = req("/v1/decider/prompt")
        out["prompt_stale"] = {"status": status, "body": prompt}
        assert status == 503, out
        assert prompt["error"]["code"] == "NO_SNAPSHOT", out
        assert prompt["error"]["detail"]["stale"] is True, out
        status, snap2 = req("/v1/snapshot")
        out["snapshot_after_stale"] = {
            "status": status, "fresh": snap2.get("fresh"),
            "tick": snap2.get("tick")}
        assert status == 200 and snap2.get("fresh") is True, out
        status, prompt2 = req("/v1/decider/prompt")
        out["prompt_recovered"] = {
            "status": status,
            "snapshot_age_s": prompt2.get("snapshot_age_s")}
        assert status == 200, out

    print(json.dumps(out, indent=2))
    print("PROBE-OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
