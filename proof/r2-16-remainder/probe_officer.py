#!/usr/bin/env python3
"""R2-16 remainder: watch the existing punishment (sheriff
5413 criminal, officer forced to captain 5411 by lua —
recorded manufacture) with dialog dismissal, fast lua poll.
Scratch RPC 5071 only."""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, dialogs  # noqa: E402

POLL = r"""
print('tick', df.global.cur_year_tick, dfhack.gui.getCurFocus())
for _, p in ipairs(df.global.ui.punishments) do
  local cu = df.unit.find(p.criminal)
  local ou = df.unit.find(p.officer)
  local cj = cu and cu.job.current_job
  local oj = ou and ou.job.current_job
  print('pun', p.criminal, p.officer, p.beating,
    p.prison_counter, p.unk_10, p.chain,
    cu and (cu.pos.x..','..cu.pos.y..','..cu.pos.z) or '-',
    cj and df.job_type[cj.job_type] or 'none',
    ou and (ou.pos.x..','..ou.pos.y..','..ou.pos.z) or '-',
    oj and df.job_type[oj.job_type] or 'none')
end
"""


def main():
    c = DFHackClient("127.0.0.1", 5071, timeout=60.0)
    last = ""
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        focus = c.run_lua(
            "print(dfhack.gui.getCurFocus())").strip()
        if focus.startswith("textviewer"):
            print("dismiss", dialogs.dismiss_current(c),
                  flush=True)
        elif "topicmeeting" in focus or focus == "meeting":
            print("resolve", dialogs.resolve_topicmeeting(c),
                  flush=True)
        actions.set_paused(c, False)
        time.sleep(2)
        out = c.run_lua(POLL).strip().replace("\n", " | ")
        key = " ".join(out.split()[3:])
        if key != last:
            last = key
            print(out, flush=True)
        if "pun" not in out:
            break
        if "chain" in out:
            pass
        # jailed: chain field (6th pun field) >= 0
        for part in out.split("|"):
            f = part.split()
            if f and f[0] == "pun" and int(f[6]) >= 0:
                print("JAILED", flush=True)
                time.sleep(30)
                print(c.run_lua(POLL), flush=True)
                actions.set_paused(c, True)
                return 0
            if f and f[0] == "pun" and int(f[3]) > 0:
                print("DOWNGRADED", flush=True)
                actions.set_paused(c, True)
                return 1
    actions.set_paused(c, True)
    print("TIMEOUT", flush=True)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
