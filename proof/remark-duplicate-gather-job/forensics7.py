#!/usr/bin/env python
"""One-off forensics 7: Herbalist skill ratings of 5412 and 5407.
The wiki says a skill check runs per shrub and only proficient+
herbalists always harvest — if both dwarves are dabbling/novice,
the job-vanish-with-plant-standing pattern is a failed skill check,
not a game bug. Read-only.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/remark-duplicate-gather-job")
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.actions import _LUA_DIR  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

PRELUDE = (_LUA_DIR / "json.lua").read_text()

SKILL_LUA = r"""
local out = dfh_arr()
for _, want in ipairs(PARAMS.units) do
  local u = nil
  for _, cand in ipairs(df.global.world.units.active) do
    if cand.id == want then u = cand break end
  end
  if u == nil then
    out[#out + 1] = {id = want, error = 'no such unit'}
  else
    local skills = dfh_arr()
    local soul = dfh_try(function()
      return u.status.current_soul end, nil)
    if soul ~= nil then
      for _, sk in ipairs(soul.skills) do
        local name = dfh_try(function()
          return tostring(df.job_skill[sk.id]) end, nil)
        if name == 'HERBALIST' or name == 'PLANT_GATHERER' then
          skills[#skills + 1] = {skill = name, rating = sk.rating,
                                 experience = sk.experience}
        end
      end
    end
    local name = dfh_try(function()
      return dfhack.TranslateName(dfhack.units.getVisibleName(u)) end, nil)
    out[#out + 1] = {id = want, name = name, herbalist = skills}
  end
end
result = {ok = true, units = out}
dfh_print(result)
"""


def main() -> int:
    client = DFHackClient("127.0.0.1", 5013, timeout=30.0)
    code = (PRELUDE + "\nPARAMS = {units = {5412, 5407}}\n" + SKILL_LUA)
    res = client.run_lua_json(code, timeout=30.0)
    for u in res.get("units") or []:
        print(json.dumps(u))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
