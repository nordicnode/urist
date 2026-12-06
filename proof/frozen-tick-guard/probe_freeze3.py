"""Probe 3: dfhack.gui.showPopupAnnouncement as the freeze.

MIGRANT_ARRIVAL (P, no BOX) only pauses briefly; unpause sticks and
the tick runs on. The LP-17 force-pause popup ("Press Enter to close
window", unpause refused) is the shape that freezes the tick against
the daemon. DFHack exposes showPopupAnnouncement directly — the
candidate for that window.

Daemon OFF. Fires showPopupAnnouncement with the LP-17-style text,
then checks focus / paused / popups, whether a raw unpause sticks,
and whether the tick advances over 30 s with unpause requested.
Exits 0 if the tick stays frozen with unpause refused.
"""
import subprocess
import sys
import time
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/frozen-tick-guard")
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import dialogs  # noqa: E402
from dfagent_harness import announcement_popup as ap  # noqa: E402
from dfagent_harness.observe import DFHackClient, collect  # noqa: E402
from dfhack_rpc.proto import CoreProtocol_pb2 as core  # noqa: E402
from dfhack_rpc.proto import RemoteFortressReader_pb2 as rfr  # noqa: E402

TEXT = ("PROBE3 The hamlet of Metfevries, a half day's travel to the "
        "northeast, has been conquered and now looks to your thriving "
        "economy for its future prosperity. Press Enter to close window.")


def tick(client):
    st = collect(client, sections=("status",))
    s = (st.get("status") or {}) if isinstance(st, dict) else {}
    y = s.get("year")
    yt = s.get("year_tick")
    return y, yt, (None if y is None or yt is None else
                   y * 403200 + yt), s.get("paused")


def shot(name):
    out = Path("/home/mikey/urist/scratch/frozen-tick-guard") / name
    subprocess.run(["import", "-window", "root", str(out)],
                   env={"DISPLAY": ":113", "PATH": "/usr/bin:/bin"},
                   check=False, timeout=30)
    print(f"screenshot -> {out} exists={out.exists()} "
          f"size={out.stat().st_size if out.exists() else 0}",
          flush=True)


def main():
    client = DFHackClient(port=5013)
    y0, yt0, a0, p0 = tick(client)
    print(f"baseline: focus={dialogs.current_focus(client)!r} "
          f"tick={a0} paused={p0}", flush=True)
    print("unpause sticks (raw)?", ap._try_unpause(client), flush=True)
    time.sleep(5)
    y1, yt1, a1, p1 = tick(client)
    print(f"running: tick={a1} paused={p1} "
          f"(advanced {None if a0 is None or a1 is None else a1 - a0})",
          flush=True)
    lua = (
        "local text = [[" + TEXT + "]]\n"
        "local ok = pcall(dfhack.gui.showPopupAnnouncement, "
        "text, 7, false)\n"
        "print('PROBE3-FIRE ok='..tostring(ok))\n"
    )
    print("fire ->", client.run_lua(lua, timeout=15.0).strip(),
          flush=True)
    time.sleep(3)
    f = dialogs.current_focus(client)
    y, yt, a, p = tick(client)
    print(f"after fire: focus={f!r} tick={a} paused={p} "
          f"popups={ap.read_popups(client)}", flush=True)
    shot("probe3-freeze-a.png")
    stuck = ap._try_unpause(client)
    time.sleep(3)
    y, yt, a2, p2 = tick(client)
    print(f"unpause sticks? {stuck} tick={a2} paused={p2}", flush=True)
    for i in range(2):
        ap._try_unpause(client)
        time.sleep(15)
        y, yt, a3, p3 = tick(client)
        print(f"t+{(i + 1) * 15 + 6}s: tick={a3} paused={p3} "
              f"focus={dialogs.current_focus(client)!r}", flush=True)
    frozen = (a is not None and a2 == a and a3 == a)
    force_paused = (p2 is True and stuck is False)
    print(f"RESULT frozen={frozen} force_paused={force_paused} "
          f"tick={a}", flush=True)
    shot("probe3-freeze-b.png")
    return 0 if (frozen and force_paused) else 1


if __name__ == "__main__":
    raise SystemExit(main())
