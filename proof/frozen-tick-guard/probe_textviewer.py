"""Probe 4: open a real textviewer viewscreen programmatically
(no keystrokes) and check it freezes the tick.

The liaison textviewer is the live-incident shape: a modal dialog
freezes the tick even when the pause flag is clear (daemon comment,
verified live at tick 225920). DFHack Lua can construct viewscreens
(df.viewscreen_jobmanagementst:new() + dfhack.screen.show is the
proven pattern in gui/extended-status.lua). If
df.viewscreen_textviewerst is constructible the same way, the guard
verification can freeze the tick with the game's own modal.

Daemon OFF. Creates the textviewer, shows it, prints its fields,
focus, paused and tick over 60 s (frozen = the modal blocks the
sim), screenshots, then dismisses it with dfhack.screen.dismiss
(the product's own route) and confirms the tick resumes.
Exits 0 if the tick froze with the textviewer up and resumed after
dismiss; 1 otherwise.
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
    # Is the textviewer type constructible? Dump its fields first.
    probe = client.run_lua(
        "local tv = df.viewscreen_textviewerst:new()\n"
        "local keys = {}\n"
        "for k, v in pairs(tv) do\n"
        "  table.insert(keys, tostring(k) .. '=' .. type(v))\n"
        "end\n"
        "table.sort(keys)\n"
        "print('TVFIELDS ' .. table.concat(keys, ' '))\n",
        timeout=15.0)
    print(probe.strip(), flush=True)
    if "TVFIELDS" not in probe:
        print("RESULT textviewer type not constructible", flush=True)
        return 1
    # Show a textviewer with a title. The liaison text is carried
    # in the viewscreen's text fields; an empty one still proves
    # the modal freezes the tick (the guard does not read text).
    show = client.run_lua(
        "local tv = df.viewscreen_textviewerst:new()\n"
        "if tv.title ~= nil then tv.title = 'PROBE4 frozen tick' end\n"
        "dfhack.screen.show(tv)\n"
        "print('TV-SHOWN focus=' .. dfhack.gui.getFocusString())\n",
        timeout=15.0)
    print(show.strip(), flush=True)
    time.sleep(3)
    f = dialogs.current_focus(client)
    y, yt, a, p = tick(client)
    print(f"after show: focus={f!r} tick={a} paused={p}", flush=True)
    shot("probe4-textviewer-a.png")
    frozen = True
    for i in range(4):
        time.sleep(15)
        try:
            f2 = dialogs.current_focus(client)
            y, yt, a2, p2 = tick(client)
        except Exception as e:  # noqa: BLE001 - DF down reads as fail
            print(f"t+{(i + 1) * 15}s: RPC LOST ({e}) — DF died",
                  flush=True)
            return 1
        print(f"t+{(i + 1) * 15}s: focus={f2!r} tick={a2} "
              f"paused={p2}", flush=True)
        if a2 != a:
            frozen = False
    shot("probe4-textviewer-b.png")
    print(f"frozen={frozen} tick={a}", flush=True)
    # Thaw: the product's own programmatic dismiss.
    out = dialogs.dismiss_current(client)
    print(f"dismiss -> {out}", flush=True)
    time.sleep(5)
    f3 = dialogs.current_focus(client)
    y, yt, a3, p3 = tick(client)
    ap._try_unpause(client)
    time.sleep(10)
    y, yt, a4, p4 = tick(client)
    print(f"after dismiss: focus={f3!r} tick={a3}->{a4} "
          f"paused={p4}", flush=True)
    resumed = (f3 == "dwarfmode/Default" and a4 is not None
               and a3 is not None and a4 > a3)
    print(f"RESULT frozen={frozen} resumed={resumed}", flush=True)
    return 0 if (frozen and resumed) else 1


if __name__ == "__main__":
    raise SystemExit(main())
