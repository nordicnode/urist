#!/usr/bin/env python3
"""Resolve the liaison topicmeeting freezing the scratch clock,
via the harness's proven programmatic route, then verify the
clock runs. Same route as the 2026-12-07 session."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent
                       / "src"))
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness import actions, dialogs  # noqa: E402

c = DFHackClient(port=5020)


def focus_tick():
    out = c.run_lua(
        "print(dfhack.gui.getCurFocus(true) .. ' tick=' .. "
        "df.global.world.frame_counter)", timeout=60)
    return out.strip()


print("before:", focus_tick(), "paused", actions.get_paused(c))
print("resolve:", dialogs.resolve_topicmeeting(c))
time.sleep(2)
print("after resolve:", focus_tick())
f = focus_tick()
if "dwarfmode/Default" not in f:
    print("dismiss:", dialogs.dismiss_current(c))
else:
    print("focus already dwarfmode/Default; no dismiss")
actions.set_paused(c, False)
time.sleep(10)
print("after 10s unpaused:", focus_tick(),
      "paused", actions.get_paused(c))
