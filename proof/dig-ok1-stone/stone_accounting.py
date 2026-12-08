#!/usr/bin/env python3
"""Stone accounting probe for dig-ok1-stone (direct RPC, no daemon).

Census every BOULDER/ROUGH/BLOCKS item in IN_PLAY (the exact
population stocks.lua counts as stone_units, minus in_building)
with id/pos/flags, plus stocks.lua stone_units, so a stair/room
carve's yield can be accounted item-by-item: did a boulder spawn,
where, and does the stock read see it?

Usage: stone_accounting.py [label]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent
                       / "src"))
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.actions import _run_helper  # noqa: E402
from dfagent_harness import digging  # noqa: E402

CLIENT = DFHackClient(port=5020)

LUA = r"""
local rows = {}
for _, it in ipairs(df.global.world.items.other.IN_PLAY) do
  local t = it:getType()
  if t == df.item_type.BOULDER or t == df.item_type.ROUGH
      or t == df.item_type.BLOCKS then
    rows[#rows+1] = string.format(
      "%s id=%d pos=(%d,%d,%d) stack=%d forbid=%s in_building=%s "
      .. "on_ground=%s in_job=%s",
      tostring(df.item_type[t]), it.id, it.pos.x, it.pos.y,
      it.pos.z, it:getStackSize(), tostring(it.flags.forbid),
      tostring(it.flags.in_building),
      tostring(it.flags.on_ground), tostring(it.flags.in_job))
  end
end
print("STONE_ITEMS_BEGIN")
for _, r in ipairs(rows) do print(r) end
print("STONE_ITEMS_END count=" .. #rows)
"""


def main() -> int:
    label = sys.argv[1] if len(sys.argv) > 1 else "now"
    for attempt in range(12):
        try:
            return _once(label)
        except Exception as exc:  # RPC busy under daemon tick
            print(f"retry {attempt}: {exc}", flush=True)
            import time; time.sleep(10)
    return 1


def _once(label: str) -> int:
    out = _run_helper(CLIENT, "stocks.lua", {})
    sk = out.get("stocks") or out
    print(f"[{label}] stocks stone_units={sk.get('stone_units')} "
          f"stone_stacks={sk.get('stone_stacks')}")
    print(CLIENT.run_lua(LUA, timeout=60))
    shapes = digging.tile_shapes(
        CLIENT, [(92, 96, 64), (92, 96, 63), (95, 95, 64),
                 (95, 95, 63)])
    print(f"[{label}] shapes "
          f"{ {str(k): v for k, v in shapes.items()} }")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
