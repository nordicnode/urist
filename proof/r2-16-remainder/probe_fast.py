#!/usr/bin/env python3
"""R2-16 remainder fast poll: mandate cycle + direct lua
punishment polling (observe.collect is too slow under CPU
contention — a whole prison term can pass between samples).

Usage: probe_fast.py <label> [setup-lua-file]
Setup lua (optional) runs paused before cycling. Verdict
JAILED if any punishment chain>=0; DOWNGRADED if beating>0
with prison_counter 0 after a Make mandate; samples include
officer/criminal job+pos. Scratch RPC 5071 only.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, events  # noqa: E402

LABEL = sys.argv[1]
result = {"label": LABEL, "samples": [], "cycles": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


POLL = r"""
print('tick', df.global.cur_year_tick)
for _, p in ipairs(df.global.ui.punishments) do
  local cu = df.unit.find(p.criminal)
  local ou = df.unit.find(p.officer)
  local cj = cu and cu.job.current_job
  local oj = ou and ou.job.current_job
  print('pun', p.criminal, p.officer, p.beating,
    p.hammer_strikes, p.prison_counter, p.unk_10, p.chain,
    cu and (cu.pos.x..','..cu.pos.y..','..cu.pos.z) or '-',
    cj and df.job_type[cj.job_type] or 'none',
    ou and (ou.pos.x..','..ou.pos.y..','..ou.pos.z) or '-',
    oj and df.job_type[oj.job_type] or 'none')
end
"""


def main():
    c = DFHackClient("127.0.0.1", 5071, timeout=120.0)
    actions.set_paused(c, True)
    if len(sys.argv) > 2:
        result["setup"] = c.run_lua(
            Path(sys.argv[2]).read_text()).strip()
        log("setup: " + result["setup"])
    verdict = "NO_CRIME"
    for cycle in range(14):
        if verdict == "JAILED":
            break
        if not events.collect_mandates(c):
            actions.set_paused(c, True)
            c.run_lua(
                "df.unit.find(5410).status.mandate_timeout = 1")
            deadline = time.monotonic() + 900
            actions.set_paused(c, False)
            while time.monotonic() < deadline:
                time.sleep(2)
                if events.collect_mandates(c):
                    break
                if actions.get_paused(c):
                    actions.set_paused(c, False)
        mandates = events.collect_mandates(c)
        result["cycles"].append(mandates)
        log(f"cycle {cycle}: {mandates}")
        if not mandates:
            break
        actions.set_paused(c, True)
        # Force Make mode (recorded manufacture): export bans
        # expire clean and waste ~3 min/cycle; sentencing
        # mechanics under test are identical.
        c.run_lua("local m=df.global.world.mandates[0] "
                  "m.mode = 1 "
                  "m.timeout_counter = m.timeout_limit - 3")
        seen_pun = False
        deadline = time.monotonic() + 1200
        actions.set_paused(c, False)
        while time.monotonic() < deadline:
            time.sleep(1)
            out = c.run_lua(POLL).strip()
            lines = [ln for ln in out.splitlines()
                     if ln.startswith("pun")]
            tick = out.splitlines()[0] if out else "?"
            for ln in lines:
                f = ln.split()
                key = " ".join(f[:8] + f[9:10] + f[11:12])
                sample = {"tick": tick, "raw": ln, "key": key}
                if not result["samples"] or \
                        result["samples"][-1].get("key") != key:
                    result["samples"].append(sample)
                    log(f"{tick} {ln}")
                beating = int(f[3])
                prison = int(f[5])
                chain = int(f[7])
                if chain >= 0:
                    verdict = "JAILED"
                    seen_pun = True
                elif prison > 0:
                    seen_pun = True
                elif beating > 0 and seen_pun:
                    verdict = "DOWNGRADED"
            if verdict == "JAILED":
                break
            if seen_pun and not lines:
                break
            if not seen_pun and not lines and \
                    not events.collect_mandates(c):
                # mandate ended; give sentencing a few polls
                time.sleep(3)
                out = c.run_lua(POLL).strip()
                if "pun" not in out:
                    break
            if actions.get_paused(c):
                actions.set_paused(c, False)
        if verdict != "NO_CRIME":
            break
    if verdict == "JAILED":
        # Serve: poll until prison_counter drops materially or
        # 240s pass, recording the countdown + criminal pos.
        deadline = time.monotonic() + 240
        actions.set_paused(c, False)
        while time.monotonic() < deadline:
            time.sleep(5)
            out = c.run_lua(POLL).strip()
            log("SERVING " + out.replace("\n", " | "))
            result["samples"].append({"serving": out})
            if "pun" not in out:
                break
            if actions.get_paused(c):
                actions.set_paused(c, False)
    actions.set_paused(c, True)
    result["verdict"] = verdict
    out = Path("/home/hatch/workspace/df-agent-harness/scratch"
               f"/r2-16-remainder/results-{LABEL}.json")
    out.write_text(json.dumps(result, indent=2, default=str))
    log(f"VERDICT {verdict} -> {out}")
    return 0 if verdict == "JAILED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
