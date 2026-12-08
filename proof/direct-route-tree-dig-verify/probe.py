#!/usr/bin/env python
"""Live proof: direct-route dig refuses a tree trunk.

Against scratch daemon HTTP 8800 + DF RPC 5024 (bringup.py):
1. Find a surface tree trunk (plants with tree_info; tile_class
   confirmed "tree" via the harness column read).
2. Census before: dig designation on the trunk tile, FellTree
   job count, total dig designations on the map.
3. POST /v1/actions/dig and /v1/actions/designate_dig on the
   trunk tile (mode dig): both must refuse ok=false naming the
   tree trunk / FellTree, error_kind precondition.
4. Census after: unchanged (zero designations created, no
   FellTree queued).
5. Control: an underground stone wall adjacent to a dug floor
   (check_dig_box passes locally) via POST /v1/actions/dig must
   pass the gate (ok=true, designation created).
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/direct-route-tree-dig-verify")
STATE_DIR = Path("/home/hatch/workspace/df-agent-harness/scratch"
                 "/direct-route-tree-dig-verify/state")
BASE = "http://127.0.0.1:8800"
sys.path.insert(0, str(WT / "src"))

TOKEN = (STATE_DIR / "token").read_text().strip()

CENSUS_LUA = """
local x,y,z = %d,%d,%d
local b = dfhack.maps.getTileBlock(x,y,z)
local dig = b and df.tile_dig_designation[b.designation[x%%16][y%%16].dig] or "noblock"
local fell, jobs = 0, 0
local node = df.global.world.jobs.list.next
while node do
  jobs = jobs + 1
  if df.job_type[node.item.job_type] == "FellTree" then fell = fell + 1 end
  node = node.next
end
local desig = 0
for _, blk in ipairs(df.global.world.map.map_blocks) do
  if blk.flags.designated then
    for i=0,15 do for j=0,15 do
      if blk.designation[i][j].dig ~= df.tile_dig_designation.No then
        desig = desig + 1
      end
    end end
  end
end
print(string.format("CENSUS dig=%%s fell=%%d jobs=%%d desig=%%d paused=%%s tick=%%d",
  dig, fell, jobs, desig, tostring(df.global.pause_state),
  df.global.cur_year_tick))
"""


def post(path, body, timeout=120):
    r = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


def census(client, x, y, z):
    out = client.run_lua(CENSUS_LUA % (x, y, z)).strip()
    print(out, flush=True)
    kv = dict(p.split("=", 1) for p in out.split()[1:])
    return {"dig": kv["dig"], "fell": int(kv["fell"]),
            "jobs": int(kv["jobs"]), "desig": int(kv["desig"]),
            "paused": kv["paused"], "tick": int(kv["tick"])}


def main() -> int:
    from dfhack_rpc import DFHackClient
    from dfagent_harness.digging import check_dig_box, tile_class_at

    client = DFHackClient("127.0.0.1", 5024, timeout=30.0)
    out = {}

    # 1. Tree candidates from live plants; confirm tile_class.
    lua = """
local n=0
for _, p in ipairs(df.global.world.plants.all) do
  if p.tree_info ~= nil and n < 40 then
    n=n+1
    print(string.format("TREE %d %d %d", p.pos.x, p.pos.y, p.pos.z))
  end
end
print("TREES_SHOWN "..n)
"""
    print(client.run_lua(lua), flush=True)
    trees = []
    for line in client.run_lua(lua).splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[0] == "TREE":
            trees.append(tuple(int(v) for v in parts[1:]))
    trunk = None
    for (x, y, z) in trees:
        for zz in (z, z + 1, z - 1, z + 2):
            if tile_class_at(client, x, y, zz) == "tree":
                trunk = (x, y, zz)
                break
        if trunk:
            break
    assert trunk, f"no tree-class trunk among {trees[:5]}"
    x, y, z = trunk
    print(f"TRUNK {trunk}", flush=True)
    out["trunk"] = trunk

    before = census(client, x, y, z)
    out["before"] = before
    assert before["dig"] == "No", before

    # 2. Both direct routes on the trunk.
    for name in ("dig", "designate_dig"):
        status, resp = post(f"/v1/actions/{name}",
                            {"box": [x, y, z, x, y, z],
                             "mode": "dig"})
        print(name, status, json.dumps(resp)[:600], flush=True)
        out[name] = {"status": status, "resp": resp}
        assert status == 200, (name, status, resp)
        assert resp.get("ok") is False, (name, resp)
        reason = str(resp.get("reason") or "")
        assert "tree trunk" in reason, (name, reason)
        assert "FellTree" in reason, (name, reason)
        assert resp.get("error_kind") == "precondition", (name, resp)

    after = census(client, x, y, z)
    out["after_tree"] = after
    assert after["dig"] == "No", after
    assert after["fell"] == before["fell"], (before, after)
    assert after["desig"] == before["desig"], (before, after)

    # 3. Control: underground stone wall next to a dug floor.
    lua2 = """
local found = 0
for _, blk in ipairs(df.global.world.map.map_blocks) do
  if found < 60 then
    for i=0,15 do for j=0,15 do
      local tt = blk.tiletype[i][j]
      local attrs = df.tiletype.attrs[tt]
      if attrs.shape == df.tiletype_shape.WALL
         and attrs.material == df.tiletype_material.STONE then
        local wx, wy, wz = blk.map_pos.x+i, blk.map_pos.y+j, blk.map_pos.z
        -- neighbour floor/passage at same z?
        for _, d in ipairs({{1,0},{-1,0},{0,1},{0,-1}}) do
          local nb = dfhack.maps.getTileBlock(wx+d[1], wy+d[2], wz)
          if nb then
            local ntt = nb.tiletype[(wx+d[1])%16][(wy+d[2])%16]
            local na = df.tiletype.attrs[ntt]
            if na.shape == df.tiletype_shape.FLOOR
               or na.shape == df.tiletype_shape.STAIR_UP
               or na.shape == df.tiletype_shape.STAIR_DOWN
               or na.shape == df.tiletype_shape.STAIR_UPDOWN then
              if found < 60 then
                found = found + 1
                print(string.format("CAND %d %d %d", wx, wy, wz))
              end
              break
            end
          end
        end
      end
    end end
  end
end
print("CANDS "..found)
"""
    cands = []
    for line in client.run_lua(lua2).splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[0] == "CAND":
            cands.append(tuple(int(v) for v in parts[1:]))
    print(f"control candidates: {cands[:10]}", flush=True)
    control = None
    for (cx, cy, cz) in cands:
        if cz >= z - 1:  # must be underground, below the surface
            continue
        verdict = check_dig_box(client, (cx, cy, cz, cx, cy, cz),
                                "dig", surface_z=z, entrance=None,
                                allow_new_entrance=False,
                                allow_cavern=False)
        print("cand", (cx, cy, cz), verdict.get("ok"),
              verdict.get("reason"), flush=True)
        if verdict.get("ok"):
            control = (cx, cy, cz)
            break
    assert control, "no legal underground control tile found"
    cx, cy, cz = control
    out["control"] = control
    cbefore = census(client, cx, cy, cz)
    status, resp = post("/v1/actions/dig",
                        {"box": [cx, cy, cz, cx, cy, cz],
                         "mode": "dig"})
    print("control dig", status, json.dumps(resp)[:800], flush=True)
    out["control_resp"] = {"status": status, "resp": resp}
    assert status == 200 and resp.get("ok") is True, resp
    cafter = census(client, cx, cy, cz)
    out["control_before"], out["control_after"] = cbefore, cafter
    # Designation created (or already dug by the action's watch).
    assert cafter["desig"] > cbefore["desig"] or \
        cafter["dig"] != "No" or "designat" in json.dumps(resp), \
        (cbefore, cafter, resp)

    (WT / "proof/direct-route-tree-dig-verify"
     / "probe-results.json").write_text(
        json.dumps(out, indent=2, default=str))
    print("PROBE-OK", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
