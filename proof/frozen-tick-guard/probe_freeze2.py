"""Probe 2: find a freeze that survives the daemon's unpause.

The MADE_ARTIFACT box does NOT freeze the tick against the daemon:
its pause is ordinary, SetPauseState(False) sticks, the clock runs
behind the box (proven by the artifact gate track and by probe_freeze:
tick froze only because nobody unpaused). The frozen-tick guard
needs a state where the tick does NOT advance even though the
daemon's tick loop keeps unpausing — i.e. the LP-17 force-pause
popup (unpause refused) or a textviewer viewscreen (the live
liaison stall shape).

This probe, daemon OFF, fires MIGRANT_ARRIVAL (A_D:D_D:P:R — pause,
no BOX) via the game's own showAutoAnnouncement path, then checks:
  - does a popup appear (popups vector / focus)?
  - does a raw unpause stick? (False after 3 s = force-pause)
  - does the tick advance over 30 s with unpause requested?
Also prints whether dfhack.gui exposes a textviewer function, as a
fallback freeze route.

Exits 0 if the tick stays frozen with unpause refused (force-pause
found); 1 otherwise. Leaves the game paused/frozen on success so
the caller can inspect; the caller restarts the save after.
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

TEXT = ("PROBE2 A migrant has arrived. Urist McProbe, Planter has "
        "migrated to the fortress seeking work and a new life.")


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
    # Textviewer fallback: what does dfhack.gui offer?
    print("gui fns:", client.run_lua(
        "local fns = {}\n"
        "for _, n in ipairs({'textviewer', 'showTextViewer', "
        "'showAnnouncement', 'showPopupAnnouncement'}) do\n"
        "  table.insert(fns, n..'='..type(dfhack.gui[n]))\n"
        "end\n"
        "print(table.concat(fns, ' '))\n",
        timeout=15.0).strip(), flush=True)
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
        "local c = df.coord:new(); c.x=94; c.y=97; c.z=175\n"
        "local ok, idx = pcall(dfhack.gui.showAutoAnnouncement, "
        "df.announcement_type.MIGRANT_ARRIVAL, c, text, 7, false)\n"
        "print('PROBE2-FIRE ok='..tostring(ok)..' idx='..tostring(idx))\n"
    )
    print("fire ->", client.run_lua(lua, timeout=15.0).strip(),
          flush=True)
    time.sleep(3)
    f = dialogs.current_focus(client)
    y, yt, a, p = tick(client)
    print(f"after fire: focus={f!r} tick={a} paused={p} "
          f"popups={ap.read_popups(client)}", flush=True)
    shot("probe2-freeze-a.png")
    # Force-pause test: request unpause, see if it sticks.
    stuck = ap._try_unpause(client)
    time.sleep(3)
    y, yt, a2, p2 = tick(client)
    print(f"unpause sticks? {stuck} tick={a2} paused={p2}", flush=True)
    # Tick-advance test over 30 s with unpause requested twice.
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
    shot("probe2-freeze-b.png")
    return 0 if (frozen and force_paused) else 1


if __name__ == "__main__":
    raise SystemExit(main())
