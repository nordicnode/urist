"""dig_more.py - dig the stone frontier adjacent to the dug z=63 pockets.

Boxes (all WALL stone, adjacent to open floor at z=63):
  A (96,93,63)-(96,96,63)  4 tiles, next to dug (95,93-96)
  singles (92,93), (94,93), (92,96), (94,96) - next to dug pockets
Expected yield ~1 boulder per 3 tiles; need stone 4 -> 7+ for
mason(1) + magmaforge(1) + ashery blocks(4) + 1 spare.
"""
import sys
import time

sys.path.insert(0, '/home/mikey/urist-worktrees/workshop-construction-labors-map/src')
from dfagent_harness import actions
from dfagent_harness.observe import DFHackClient

PRELUDE = open('/home/mikey/urist-worktrees/workshop-construction-labors-map/src/dfagent_harness/lua/json.lua').read()
BOXES = [
    (96, 93, 63, 96, 96, 63),
    (92, 93, 63, 92, 93, 63),
    (94, 93, 63, 94, 93, 63),
    (92, 96, 63, 92, 96, 63),
    (94, 96, 63, 94, 96, 63),
]


def connect():
    client = DFHackClient(port=5002, timeout=60.0)
    for attempt in range(6):
        try:
            client.run_lua("dfh_print('hi')")
            return client
        except Exception as exc:
            print('retry', attempt, exc, flush=True)
            try:
                client.close()
            except Exception:
                pass
            client = DFHackClient(port=5002, timeout=60.0)
            time.sleep(10)
    raise RuntimeError('RPC connect failed')


def shapes(client, box):
    x0, y0, z0, x1, y1, z1 = box
    lua = PRELUDE + """
local ok, err = pcall(function()
  local arr = dfh_arr()
  for x = """ + str(x0) + """, """ + str(x1) + """ do
    for y = """ + str(y0) + """, """ + str(y1) + """ do
      local b = dfhack.maps.getTileBlock(math.floor(x/16)*16, math.floor(y/16)*16, """ + str(z0) + """)
      local shape = 'nil-block'
      if b ~= nil then
        local tt = b.tiletype[x % 16][y % 16]
        shape = tostring(df.tiletype_shape[df.tiletype.attrs[tt].shape])
      end
      arr[#arr+1] = {x=x, y=y, shape=shape}
    end
  end
  result = {ok=true, tiles=arr}
end)
if not ok then result = {ok=false, error=tostring(err)} end
dfh_print(result)
"""
    out = client.run_lua_json(lua, timeout=120.0)
    return [(t['x'], t['y'], t['shape']) for t in out.get('tiles', [])]


def stone(client):
    st = actions._read_section(client, 'stocks', timeout=60.0)
    return st.get('stone_units')


def dig_box(client, box):
    got = shapes(client, box)
    bad = [t for t in got if t[2] != 'WALL']
    if bad:
        print('box', box, 'not all WALL, skipping:', bad, flush=True)
        return False
    for attempt in range(2):
        try:
            t0 = time.monotonic()
            res = actions.dig_to_completion(client, box, mode='dig',
                                            complete_timeout=900.0, surface_z=65)
            print('box', box, 'ok=', res.ok, 'reason=', res.reason,
                  'wall=', round(time.monotonic() - t0, 1), flush=True)
            return res.ok
        except Exception as exc:
            print('box', box, 'attempt', attempt, 'raised:', str(exc)[:300], flush=True)
            time.sleep(5)
    return False


def main():
    client = connect()
    print('stone before:', stone(client), flush=True)
    for box in BOXES:
        dig_box(client, box)
        print('stone now:', stone(client), flush=True)
    print('stone final:', stone(client), flush=True)


if __name__ == '__main__':
    main()
