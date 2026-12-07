#!/usr/bin/env python3
"""Re-measure the live-shrub sterility residuals on the scratch fort.

Step 1: census — map bounds, shrub z-levels, live/dead counts.
Writes JSON to proof/live-shrub-sterility-residual/census.json.
Run from the worktree with the main checkout's venv.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

RPC_PORT = 5018
OUT = HERE / "census.json"

MAP_CHUNK = """
local m = df.global.world.map
result = {x_count = m.x_count, y_count = m.y_count,
  z_count = m.z_count, region_x = m.region_x, region_y = m.region_y}
dfh_print(result)
"""


def _run_inline(client, chunk):
    code = (actions._LUA_DIR / "json.lua").read_text() + "\nPARAMS = {}\n" + chunk
    return client.run_lua_json(code, timeout=60.0)


def main() -> int:
    client = DFHackClient(port=RPC_PORT)
    m = _run_inline(client, MAP_CHUNK)
    print("map:", json.dumps(m))
    # Shrub z-distribution via a full-map probe on every z that has
    # shrubs is expensive; probe_plants needs a rect. First find the
    # z levels with a cheap count loop.
    zdist_chunk = """
local by_z = {}
for _, p in ipairs(df.global.world.plants.all) do
  if p.flags.is_shrub then
    local z = p.pos.z
    by_z[z] = (by_z[z] or 0) + 1
  end
end
result = {by_z = by_z}
dfh_print(result)
"""
    z = _run_inline(client, zdist_chunk)
    print("shrubs by z:", json.dumps(z))
    OUT.write_text(json.dumps({"map": m, "shrubs_by_z": z}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
