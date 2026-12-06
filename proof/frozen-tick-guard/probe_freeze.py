"""Probe: does showAutoAnnouncement(MADE_ARTIFACT) raise a modal on
the region2 clean-base fort with the daemon OFF, and does the game
survive it (incl. the migrant wave ~game tick 118k)?

Attempts 2-3 of verify.py fired at (50,50,65) and got idx=nil, no
modal, then DF aborted ~13-15 min in (tick 6 end / migrant wave).
Hypothesis under test: z=65 is outside this map (gather box sits
at z 175-176), so the coord was invalid and no box ever rose; the
crash may be the save's migrant wave, not the fire.

Run on Mikey's machine with the worktree venv, daemon OFF.
Prints map dims, a citizen's live position, the fire result,
focus / popups / tick / paused every 15 s for 180 s, and a
screenshot at the end. Exits 0 if the modal rose and the tick
froze with DF alive; 1 otherwise.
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

TEXT = ("PROBE Kib Rakustzim, Carpenter has created Kanakir Litast "
        "Tathtat, a almond wood hatch cover! He claims it as an "
        "heirloom in the name of the family ancestor Mistum "
        "Worshiphalls.")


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
          f"year={y0} tick={a0} paused={p0}", flush=True)
    # Map dims + a live citizen position for a valid coord.
    info = client.run_lua(
        "local m = df.global.world.map\n"
        "local u = nil\n"
        "for _, unit in ipairs(df.global.world.units.active) do\n"
        "  if unit.civ_id == df.global.ui.civ_id and "
        "unit.flags1.citizen then u = unit break end\n"
        "end\n"
        "print('MAP x='..m.x_count..' y='..m.y_count..' z='..m.z_count)\n"
        "if u then print('UNIT x='..u.pos.x..' y='..u.pos.y.."
        " ' z='..u.pos.z) end\n",
        timeout=15.0)
    print("map/unit:", info.strip(), flush=True)
    # Parse the unit coord out of the Lua output.
    ux, uy, uz = 94, 97, 175
    for line in info.splitlines():
        if line.startswith("UNIT "):
            parts = dict(kv.split("=") for kv in line[5:].split())
            ux, uy, uz = (int(parts["x"]), int(parts["y"]),
                          int(parts["z"]))
    print(f"firing at unit coord ({ux},{uy},{uz})", flush=True)
    print("unpause sticks (raw)?", ap._try_unpause(client), flush=True)
    time.sleep(5)
    y1, yt1, a1, p1 = tick(client)
    print(f"running: tick={a1} paused={p1} "
          f"(advanced {None if a0 is None or a1 is None else a1 - a0})",
          flush=True)
    lua = (
        "local text = [[" + TEXT + "]]\n"
        f"local c = df.coord:new(); c.x={ux}; c.y={uy}; c.z={uz}\n"
        "local ok, idx = pcall(dfhack.gui.showAutoAnnouncement, "
        "df.announcement_type.MADE_ARTIFACT, c, text, 7, false)\n"
        "print('PROBE-FIRE ok='..tostring(ok)..' idx='..tostring(idx))\n"
    )
    print("fire ->", client.run_lua(lua, timeout=15.0).strip(),
          flush=True)
    shot("probe-freeze-a.png")
    ok = False
    frozen_tick = None
    for i in range(12):
        time.sleep(15)
        try:
            f = dialogs.current_focus(client)
            y, yt, a, p = tick(client)
        except Exception as e:  # noqa: BLE001 - DF down reads as fail
            print(f"t+{(i + 1) * 15}s: RPC LOST ({e}) — DF died",
                  flush=True)
            return 1
        pops = ap.read_popups(client)
        print(f"t+{(i + 1) * 15}s: focus={f!r} tick={a} paused={p} "
              f"popups={pops}", flush=True)
        if f != "dwarfmode/Default" and p is False and a is not None:
            if frozen_tick is None:
                frozen_tick = a
            elif a == frozen_tick:
                ok = True
        elif frozen_tick is not None and a != frozen_tick:
            frozen_tick = None
    shot("probe-freeze-b.png")
    print(f"RESULT modal+freeze={'YES' if ok else 'NO'} "
          f"frozen_tick={frozen_tick}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
