"""Dump the dfhack.gui / dfhack.screen API surface available on this
DFHack (0.47.05-r8), looking for any viewscreen/textviewer constructor
the frozen-tick guard verification could use to open a real textviewer
(the live liaison-stall shape) without keystrokes.
"""
import sys
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/frozen-tick-guard")
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness.observe import DFHackClient  # noqa: E402


def main():
    client = DFHackClient(port=5013)
    for table in ("dfhack.gui", "dfhack.screen", "dfhack"):
        lua = (
            "local t = {}\n"
            f"for k, v in pairs({table}) do\n"
            "  table.insert(t, k .. '=' .. type(v))\n"
            "end\n"
            "table.sort(t)\n"
            "print(table.concat(t, ' '))\n"
        )
        print(f"--- {table} ---")
        print(client.run_lua(lua, timeout=15.0).strip(), flush=True)
    print(client.run_lua(
        "print('ViewScreen=' .. type(dfhack.gui.ViewScreen) .. "
        "' TextViewer=' .. type(dfhack.gui.TextViewer) .. "
        "' getFocusString=' .. type(dfhack.gui.getFocusString))",
        timeout=15.0).strip(), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
