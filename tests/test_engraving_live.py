"""Live integration tests for designate_smooth / designate_engrave (R2-18).

Runs against a real Dwarf Fortress 0.47.05 game on 127.0.0.1:5000
and skips itself (does not fail) when no game is reachable — the
suite must stay green on machines without DF running. Set
DFH_TEST_LIVE=0 to force the skip even when a game is up. Run
against a scratch fort with DFH_TEST_PORT=<scratch RPC port>;
the fort must be the region2 clean base (or a reload of it).
Tiles are discovered fresh at run time (a natural stone floor and
a natural mineral wall on z 175, not hidden, not already smooth,
carrying no engraving) — the tests fail loudly when none remain
instead of reusing a spent tile: reload the clean base and rerun.
Each full run consumes 2 stone floors and 1 mineral wall on the
scratch fort. The game is left paused.

The designation-level verification (bits present on re-read while
paused) is the action's own contract; these tests additionally
prove the game acts on the designation: a DetailWall/DetailFloor
job spawns at the tile and completes (tile SMOOTH, engraving
present in df.global.world.engravings).

Run from the repo root, e.g. against a scratch fort on 5002:

    DFH_TEST_PORT=5002 .venv/bin/python -m pytest \\
        tests/test_engraving_live.py -q
"""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfhack_rpc import DFHackClient, DFHackError  # noqa: E402

HOST = os.environ.get("DFH_TEST_HOST", "127.0.0.1")
PORT = int(os.environ.get("DFH_TEST_PORT", "5000"))
LIVE_DISABLED = os.environ.get("DFH_TEST_LIVE", "1") == "0"
_LUA_DIR = Path(__file__).resolve().parent.parent / "src" \
    / "dfagent_harness" / "lua"

Z = 175

# Find fresh smoothable tiles on z 175: natural-stone FLOOR and
# MINERAL WALL, not hidden, not already smooth, no engraving.
_FIND_TILES_LUA = """
local hard = {STONE=true, FEATURE=true, LAVA_STONE=true,
              MINERAL=true, FROZEN_LIQUID=true}
local engraved = {}
for _, e in ipairs(df.global.world.engravings) do
  engraved[e.pos.x .. ',' .. e.pos.y .. ',' .. e.pos.z] = true
end
local floors = dfh_arr()
local walls = dfh_arr()
for x = 80, 115 do
  for y = 80, 115 do
    local b = dfhack.maps.getTileBlock(x, y, PARAMS.z)
    if b ~= nil then
      local tt = b.tiletype[x % 16][y % 16]
      local attrs = df.tiletype.attrs[tt]
      local mat = tostring(df.tiletype_material[attrs.material])
      local shape = tostring(df.tiletype_shape[attrs.shape])
      local special = tostring(df.tiletype_special[attrs.special])
      local d = b.designation[x % 16][y % 16]
      if not d.hidden and hard[mat] and special ~= 'SMOOTH'
          and d.smooth == 0
          and not engraved[x .. ',' .. y .. ',' .. PARAMS.z] then
        if shape == 'FLOOR' and #floors < 8 then
          floors[#floors+1] = dfh_arr({x, y, PARAMS.z})
        elseif shape == 'WALL' and #walls < 4 then
          walls[#walls+1] = dfh_arr({x, y, PARAMS.z})
        end
      end
    end
  end
end
result = {ok = true, floors = floors, walls = walls}
dfh_print(result)
"""

# Read tiles: shape/material/special/smooth + Detail jobs at the
# tile + engravings at the tile.
_READ_TILES_LUA = """
local out = dfh_arr()
for _, tp in ipairs(PARAMS.tiles) do
  local x, y, z = tp[1], tp[2], tp[3]
  local b = dfhack.maps.getTileBlock(x, y, z)
  local entry = {tile = dfh_arr({x, y, z})}
  if b == nil then
    entry.unallocated = true
  else
    local tt = b.tiletype[x % 16][y % 16]
    local attrs = df.tiletype.attrs[tt]
    local d = b.designation[x % 16][y % 16]
    entry.shape = tostring(df.tiletype_shape[attrs.shape])
    entry.material = tostring(df.tiletype_material[attrs.material])
    entry.special = tostring(df.tiletype_special[attrs.special])
    entry.smooth = d.smooth
    local jobs = dfh_arr()
    local node = df.global.world.jobs.list
    local guard = 0
    while node ~= nil and guard < 100000 do
      guard = guard + 1
      local job = node.item
      if job ~= nil and job.pos.x == x and job.pos.y == y
          and job.pos.z == z then
        jobs[#jobs+1] = {id = job.id,
                         type = tostring(df.job_type[job.job_type])}
      end
      node = node.next
    end
    entry.jobs = jobs
    local engs = dfh_arr()
    for _, e in ipairs(df.global.world.engravings) do
      if e.pos.x == x and e.pos.y == y and e.pos.z == z then
        engs[#engs+1] = {quality = tostring(
          df.item_quality[e.quality]), artist = e.artist}
      end
    end
    entry.engravings = engs
  end
  out[#out+1] = entry
end
result = {ok = true, tiles = out}
dfh_print(result)
"""


def _game_is_up():
    if LIVE_DISABLED:
        return False
    try:
        with DFHackClient(HOST, PORT, timeout=3.0) as client:
            client.get_version()
    except DFHackError:
        return False
    return True


def _run_lua(client, code, params=None):
    """Run one Lua chunk with the json.lua prelude (test-only
    driver — not a harness action). PARAMS uses the harness's
    _lua_literal, NOT json.dumps: JSON's {"name": ...} colons are
    a Lua syntax error."""
    from dfagent_harness.actions import _lua_literal
    prelude = (_LUA_DIR / "json.lua").read_text()
    chunk = (prelude + "\nPARAMS = "
             + _lua_literal(params or {}) + "\n" + code)
    return client.run_lua_json(chunk, timeout=30.0)


@unittest.skipUnless(_game_is_up(), "no live game on %s:%d" % (HOST, PORT))
class TestLiveEngraving(unittest.TestCase):
    """Verified live against the region2 clean base (7 citizens)."""

    @classmethod
    def setUpClass(cls):
        cls.client = DFHackClient(HOST, PORT, timeout=30.0)
        cls.client.connect()
        # The suite runs paused; any test that unpauses restores it.
        actions.set_paused(cls.client, True)

    @classmethod
    def tearDownClass(cls):
        try:
            actions.set_paused(cls.client, True)
        finally:
            cls.client.quit()

    def setUp(self):
        # A previous test must never leave the game running.
        self.assertTrue(actions.get_paused(self.client),
                        "game left unpaused by a previous test")

    # -- helpers ----------------------------------------------------------

    def _find_tiles(self):
        out = _run_lua(self.client, _FIND_TILES_LUA, {"z": Z})
        self.assertTrue(out.get("ok"), out)
        floors = [tuple(t) for t in out.get("floors") or []]
        walls = [tuple(t) for t in out.get("walls") or []]
        return floors, walls

    def _read_tiles(self, tiles):
        out = _run_lua(self.client, _READ_TILES_LUA,
                       {"tiles": [list(t) for t in tiles]})
        self.assertTrue(out.get("ok"), out)
        return {tuple(t["tile"]): t for t in out["tiles"]}

    def _wait_job(self, tile, job_type, timeout=300):
        """Wait for a job of the type at the tile (spawn proof)."""
        got = actions._wait_for_paused(
            self.client,
            lambda: any(j["type"] == job_type for j in
                        self._read_tiles([tile])[tile]["jobs"]),
            timeout=timeout, burst=1.0)
        self.assertTrue(got,
                        f"no {job_type} job spawned at {tile} in "
                        f"{timeout}s")

    def _wait_done(self, tile, job_type, timeout=600):
        """Wait for the job to finish and the tile to read SMOOTH."""
        got = actions._wait_for_paused(
            self.client,
            lambda: (lambda t: t["special"] == "SMOOTH" and not any(
                j["type"] == job_type for j in t["jobs"]))(
                    self._read_tiles([tile])[tile]),
            timeout=timeout, burst=1.0)
        self.assertTrue(got,
                        f"tile {tile} never became SMOOTH / {job_type} "
                        f"never finished in {timeout}s")

    # -- tests ------------------------------------------------------------

    def test_smooth_floor_end_to_end(self):
        floors, _walls = self._find_tiles()
        self.assertTrue(floors,
                        "no fresh stone floor left on the scratch "
                        "fort — reload the clean base and rerun")
        tile = floors[0]
        box = (tile[0], tile[1], tile[2], tile[0], tile[1], tile[2])
        r = actions.act(self.client, "designate_smooth", box=box)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["smooth_count"], 1)
        self._wait_job(tile, "DetailFloor")
        self._wait_done(tile, "DetailFloor")
        self.assertEqual(
            self._read_tiles([tile])[tile]["smooth"], 0,
            "designation is consumed when the job spawns")

    def test_smooth_wall_end_to_end(self):
        _floors, walls = self._find_tiles()
        self.assertTrue(walls,
                        "no fresh mineral wall left on the scratch "
                        "fort — reload the clean base and rerun")
        tile = walls[0]
        box = (tile[0], tile[1], tile[2], tile[0], tile[1], tile[2])
        r = actions.act(self.client, "designate_smooth", box=box)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["smooth_count"], 1)
        self._wait_job(tile, "DetailWall")
        self._wait_done(tile, "DetailWall")

    def test_engrave_smooth_floor_end_to_end(self):
        floors, _walls = self._find_tiles()
        self.assertTrue(floors,
                        "no fresh stone floor left on the scratch "
                        "fort — reload the clean base and rerun")
        tile = floors[0]
        box = (tile[0], tile[1], tile[2], tile[0], tile[1], tile[2])
        # Smooth first, through the action, to completion.
        r = actions.act(self.client, "designate_smooth", box=box)
        self.assertTrue(r.ok, r.reason)
        self._wait_job(tile, "DetailFloor")
        self._wait_done(tile, "DetailFloor")
        # Then engrave the smoothed tile.
        r2 = actions.act(self.client, "designate_engrave", box=box)
        self.assertTrue(r2.ok, r2.reason)
        self.assertEqual(r2.after["engrave_count"], 1)
        self._wait_job(tile, "DetailFloor")
        got = actions._wait_for_paused(
            self.client,
            lambda: (lambda t: len(t["engravings"]) > 0 and not any(
                j["type"] == "DetailFloor" for j in t["jobs"]))(
                    self._read_tiles([tile])[tile]),
            timeout=600, burst=1.0)
        self.assertTrue(got,
                        f"no engraving appeared at {tile} in 600s")
        eng = self._read_tiles([tile])[tile]["engravings"][0]
        self.assertIn("quality", eng)

    def test_engrave_rough_tile_refuses(self):
        floors, _walls = self._find_tiles()
        self.assertTrue(floors,
                        "no fresh stone floor left on the scratch "
                        "fort — reload the clean base and rerun")
        tile = floors[0]
        box = (tile[0], tile[1], tile[2], tile[0], tile[1], tile[2])
        r = actions.act(self.client, "designate_engrave", box=box)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("not smooth yet", r.reason)

    def test_smooth_already_smooth_tile_refuses(self):
        # Needs a SMOOTH tile: make one first when the fort has
        # none yet (order-independent — unittest runs
        # alphabetically, so the floor test may not have run).
        tile = self._ensure_smooth_tile()
        box = (tile[0], tile[1], tile[2], tile[0], tile[1], tile[2])
        r = actions.act(self.client, "designate_smooth", box=box)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("already smooth", r.reason)

    def _ensure_smooth_tile(self):
        """A hard natural FLOOR/WALL tile whose special is SMOOTH:
        find one, or smooth a fresh floor first."""
        # (_FIND_TILES_LUA only returns unsmoothed tiles, so this
        # uses the same filters, minus the already-smooth refusal.)
        read = _run_lua(self.client, """
local hard = {STONE=true, FEATURE=true, LAVA_STONE=true,
              MINERAL=true, FROZEN_LIQUID=true}
local found = dfh_arr()
for x = 80, 115 do
  for y = 80, 115 do
    local b = dfhack.maps.getTileBlock(x, y, PARAMS.z)
    if b ~= nil then
      local tt = b.tiletype[x % 16][y % 16]
      local attrs = df.tiletype.attrs[tt]
      local mat = tostring(df.tiletype_material[attrs.material])
      local shape = tostring(df.tiletype_shape[attrs.shape])
      local special = tostring(df.tiletype_special[attrs.special])
      local d = b.designation[x % 16][y % 16]
      if hard[mat] and (shape == 'FLOOR' or shape == 'WALL')
          and special == 'SMOOTH' and not d.hidden
          and #found < 1 then
        found[#found+1] = dfh_arr({x, y, PARAMS.z})
      end
    end
  end
end
result = {ok = true, tiles = found}
dfh_print(result)
""", {"z": Z})
        self.assertTrue(read.get("ok"), read)
        tiles = read.get("tiles") or []
        if tiles:
            return tuple(tiles[0])
        floors, _walls = self._find_tiles()
        self.assertTrue(floors,
                        "no fresh stone floor left on the scratch "
                        "fort — reload the clean base and rerun")
        tile = floors[0]
        box = (tile[0], tile[1], tile[2], tile[0], tile[1], tile[2])
        r = actions.act(self.client, "designate_smooth", box=box)
        self.assertTrue(r.ok, r.reason)
        self._wait_job(tile, "DetailFloor")
        self._wait_done(tile, "DetailFloor")
        return tile

    def test_designations_section_splits_smooth_and_engrave(self):
        # The full map-block scan is slow (~4 s unloaded, ~20 s
        # of scan time on this loaded VM — 43 s wall in the
        # 2026-12-04 run) — give it a generous timeout, not the
        # 30 s default.
        state = collect(self.client, sections=("designations",),
                        timeout=180.0)
        des = state.get("designations")
        self.assertIsNotNone(des, state.get("errors"))
        by_value = des.get("smooth_by_value")
        self.assertIsInstance(by_value, list)
        for e in by_value:
            self.assertIn(e["value"], (1, 2))
            self.assertIsInstance(e["count"], int)


if __name__ == "__main__":
    unittest.main()
