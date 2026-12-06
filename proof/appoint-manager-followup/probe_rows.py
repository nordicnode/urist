#!/usr/bin/env python3
"""probe_rows.py — print the nobles-screen rows (code/position_id) for
whatever fort is loaded on scratch :98. Usage: probe_rows.py <save>
Reloads <save> fresh, opens the nobles screen, dumps the rows via the
probe Lua (read-only), prints JSON. Leaves the game on the nobles
screen (paused).
"""
import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/appoint-manager-followup")
MAIN = Path("/home/mikey/urist")
SCRATCH_DF = MAIN / "scratch" / "m2-embark" / "df"
PROOF = WORKTREE / "proof" / "appoint-manager-followup"

sys.path.insert(0, str(WORKTREE / "src"))
sys.path.insert(0, str(WORKTREE / "scripts"))

from dfagent_harness import actions, ui  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "rf_worktree", WORKTREE / "scripts" / "reload_fort.py")
rf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rf)
rf.HARNESS = MAIN
rf.DF_DIR = SCRATCH_DF
rf.SAVE_DIR = SCRATCH_DF / "data" / "save"

ROWS_LUA = """
local out = {ok = true}
local focus = dfhack.gui.getCurFocus()
out.focus = focus
if focus ~= 'layer_noblelist/List' then
  out.ok = false
  out.error = 'not on the nobles list screen: ' .. tostring(focus)
  result = out
  dfh_print(result)
  return
end
local vs = dfhack.gui.getCurViewscreen()
local rows = {}
for i, inf in ipairs(vs.info) do
  local pos = inf.position
  table.insert(rows, {row = i - 1, precedence = inf.precedence,
    position_id = pos.id, code = pos.code,
    assignment_id = vs.assignments[i] and vs.assignments[i].id or nil})
end
out.rows = rows
for i, l in ipairs(vs.layer_objects) do
  local ok_n, n = pcall(function() return l.num_entries end)
  local ok_c, c = pcall(function() return l.cursor end)
  local ok_a, a = pcall(function() return l.active end)
  if ok_n and n == #rows and ok_a and a then
    out.cursor = ok_c and c or nil
  end
end
result = out
dfh_print(result)
"""


def _detach() -> None:
    import signal
    signal.signal(signal.SIGHUP, signal.SIG_IGN)


def wait_rpc(port: int, timeout: int = 180) -> DFHackClient:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            c = DFHackClient("127.0.0.1", port, timeout=10.0)
            c.connect()
            return c
        except Exception:
            time.sleep(2)
    raise RuntimeError(f"RPC {port} did not come up")


def main() -> int:
    save = sys.argv[1]
    env = rf.launch_env()
    assert env.get("SDL_VIDEODRIVER") == "x11"
    env["DISPLAY"] = ":98"
    print(f"killed stale: {rf.kill_df(SCRATCH_DF)}", flush=True)
    time.sleep(2)
    dflog = open(MAIN / "logs" / "dfhack-scratch.log", "ab")
    subprocess.Popen(["./dfhack"], cwd=SCRATCH_DF, env=env,
                     stdin=subprocess.DEVNULL,
                     stdout=dflog, stderr=subprocess.STDOUT,
                     start_new_session=True, preexec_fn=_detach)
    client = wait_rpc(5001)
    rf.send_space(client)
    time.sleep(2)
    client.run_command("load-save", save)
    state = rf.wait_fort(client)
    st = state.get("status") or {}
    print(f"loaded {save} focus={st.get('focus')} "
          f"paused={st.get('paused')}", flush=True)
    if not st.get("paused"):
        actions.set_paused(client, True)
    wid = ui.df_window_id(":98")
    assert wid is not None
    subprocess.run(["xdotool", "key", "--window", wid, "n"],
                   capture_output=True, timeout=10,
                   env={**__import__("os").environ, "DISPLAY": ":98"},
                   check=True)
    time.sleep(0.8)
    print(f"focus after n: {ui.get_focus(client)}", flush=True)
    prelude = (Path(__file__).resolve().parent.parent.parent
               / "src" / "dfagent_harness" / "lua" / "json.lua")
    # The worktree lua dir (not the proof dir).
    prelude = (WORKTREE / "src" / "dfagent_harness" / "lua" / "json.lua")
    text = client.run_lua(prelude.read_text() + "\n" + ROWS_LUA,
                          timeout=30.0)
    print(text, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
