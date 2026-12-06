#!/usr/bin/env python3
"""Probe wall-tile materials on z=65 and z=64 (read-only).

For every '#' (WALL) tile in the scan window, report the tiletype
material (STONE vs SOIL vs other). Stone walls are the boulder source
for mason/forge/magmaforge (stone 0 on this fort). Also reports the
down-stair tiles on z=65 (route down to the revealed z=64 rooms).

Usage (on Mikey's machine):
  /home/mikey/urist/.venv/bin/python \\
    proof/workshop-construction-labors-map/probe_materials.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness.observe import DFHackClient  # noqa: E402

RPC_PORT = 5002
LUA = r"""
local ok, err = pcall(function()
  local cur_bx, cur_by, cur_bz, cur_b = nil, nil, nil, nil
  local function block_at(x, y, zz)
    local bx, by = x // 16, y // 16
    if bx ~= cur_bx or by ~= cur_by or zz ~= cur_bz then
      cur_bx, cur_by, cur_bz = bx, by, zz
      cur_b = dfhack.maps.getTileBlock(bx * 16, by * 16, zz)
    end
    return cur_b
  end
  local out = {}
  for _, z in ipairs({65, 64, 63, 62, 61, 60, 59, 58}) do
    local mats = {}
    local examples = dfh_arr()
    for y = 60, 130 do
      for x = 60, 140 do
        local b = block_at(x, y, z)
        if b ~= nil then
          local lx, ly = x % 16, y % 16
          local d = b.designation[lx][ly]
          if d ~= nil and not d.hidden then
            local tt = b.tiletype[lx][ly]
            local attrs = df.tiletype.attrs[tt]
            local shape = tostring(df.tiletype_shape[attrs.shape])
            if shape == 'WALL' then
              local mat = tostring(df.tiletype_material[attrs.material])
              mats[mat] = (mats[mat] or 0) + 1
              if mat == 'STONE' and #examples < 12 then
                examples[#examples+1] = {x=x, y=y, z=z}
              end
            end
          end
        end
      end
    end
    out['z' .. z] = {materials = mats, stone_examples = examples}
  end
  local stairs = dfh_arr()
  for y = 60, 130 do
    for x = 60, 140 do
      local b = block_at(x, y, 65)
      if b ~= nil then
        local lx, ly = x % 16, y % 16
        local d = b.designation[lx][ly]
        if d ~= nil and not d.hidden then
          local tt = b.tiletype[lx][ly]
          local shape = tostring(df.tiletype_shape[df.tiletype.attrs[tt].shape])
          if shape == 'STAIR_DOWN' or shape == 'STAIR_UPDOWN' then
            stairs[#stairs+1] = {x=x, y=y, z=65, shape=shape}
          end
        end
      end
    end
  end
  out.stairs_z65 = stairs
  result = {ok = true, walls = out}
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
"""


def connect() -> DFHackClient:
    client = DFHackClient(port=RPC_PORT, timeout=60.0)
    for attempt in range(6):
        try:
            client.run_lua("dfh_print('hi')")
            return client
        except Exception as exc:
            print(f"RPC attempt {attempt + 1} failed: {exc}", flush=True)
            try:
                client.close()
            except Exception:
                pass
            client = DFHackClient(port=RPC_PORT, timeout=60.0)
            time.sleep(10)
    raise SystemExit("RPC never answered")


def main() -> int:
    prelude = (WORKTREE / "src" / "dfagent_harness" / "lua"
               / "json.lua").read_text()
    client = connect()
    out = client.run_lua_json(prelude + "\n" + LUA, timeout=120.0)
    print(json.dumps(out, indent=2))
    (HERE / "wall-materials.json").write_text(
        json.dumps(out, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
