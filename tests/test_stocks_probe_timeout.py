"""stocks-probe-timeout: bounded trader walk, explicit walk
counters, mismatch surfacing, and collect resilience.

Live collect_timing (year-341 fort): stocks.lua 20756-30080 ms,
erroring stocks+items at the 30 s RPC timeout. The trader walk
ran 3-5 DFHack general-ref walks per IN_PLAY item. The bound:
a flag fast path (neither in_inventory nor in_building =>
no container/holder/building to find) with sampled
self-verification that disables itself on mismatch, a
per-container verdict cache, and the by_material gate as a
set. No truncation: every IN_PLAY item is still classified.

Offline only: fabricated sections + a fake collect client +
Lua source-shape pins (no Lua interpreter in the test env —
the live section_ms A/B is the coordinator's, per
proof/stocks-probe-timeout/PROOF.md).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.assembler import _stocks  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LUA = (ROOT / "src" / "dfagent_harness" / "lua"
       / "stocks.lua").read_text()


class TestLuaWalkBound(unittest.TestCase):
    def test_flag_fast_path_with_sampled_verification(self):
        # Fast path only when neither flag is set: held or
        # contained items (in_inventory) and building items
        # (in_building, wagon included) always run the full
        # walk, so trader goods in merchant barrels/wagons are
        # classified exactly as before.
        self.assertIn("not it.flags.in_inventory", LUA)
        self.assertIn("not it.flags.in_building", LUA)
        # Sampled self-verification: every 64th fast-path item
        # runs the full walk; a mismatch counts, takes the
        # full verdict, and disables the fast path for the
        # rest of the collect (never silent).
        self.assertIn("walk_fast_path % 64 == 0", LUA)
        self.assertIn(
            "walk_fast_mismatches = walk_fast_mismatches + 1", LUA)
        self.assertIn("fast_path_disabled = true", LUA)
        self.assertIn("not fast_path_disabled", LUA)

    def test_container_verdict_cache_keeps_item_side_reads(self):
        # Container-side verdicts cached by container id...
        self.assertIn("container_cache[cont.id]", LUA)
        self.assertIn("holder_state == 2", LUA)
        # ...but the item's own holder building is still read
        # per item (it can be set independently of the
        # container's), and the cached wagon verdict only
        # answers when the item has none of its own.
        full = LUA[LUA.index("local function trader_held_full"):]
        full = full[:full.index("local function is_trader_held")]
        self.assertIn(
            "local hb = dfhack.items.getHolderBuilding(it)", full)
        self.assertIn("return cv.wagon", full)
        self.assertIn("cv.holder_state == 0", full)

    def test_walk_counters_emitted(self):
        for field in ("in_play = walk_in_play",
                      "trader_excluded = walk_trader_excluded",
                      "fast_path = walk_fast_path",
                      "full_walk = walk_full",
                      "container_cache_hits = walk_container_hits",
                      "fast_path_checked = walk_fast_checked",
                      "fast_path_mismatches = "
                      "walk_fast_mismatches"):
            self.assertIn(field, LUA)

    def test_mat_gate_set_complete(self):
        start = LUA.index("local mat_gate = {}")
        gate = LUA[start:LUA.index("mat_gate[gated] = true", start)]
        for t in ("DRINK", "FOOD", "MEAT", "FISH", "PLANT",
                  "SEEDS", "BAR", "WOOD", "CLOTH", "THREAD",
                  "SKIN_TANNED", "POWDER_MISC", "BOULDER",
                  "ROUGH", "WEAPON"):
            self.assertIn(f"df.item_type.{t}", gate)
        self.assertIn("if mat_gate[t] then", LUA)


class TestMismatchSurfacing(unittest.TestCase):
    def _state(self, walk):
        stocks = {"drink_units": 10, "food_units": 20,
                  "wood_units": 5, "stone_units": 5}
        if walk is not None:
            stocks["walk"] = walk
        return {"stocks": stocks}

    def test_mismatch_warns_in_snapshot(self):
        text, _short = _stocks(
            self._state({"fast_path_mismatches": 2}), None, 0)
        self.assertIn("Stocks walk warning: 2 sampled", text)
        self.assertIn("may include trader goods", text)

    def test_clean_or_old_walk_renders_nothing_extra(self):
        for walk in ({"fast_path_mismatches": 0}, None, "junk",
                     {"fast_path_mismatches": True},
                     {"fast_path_mismatches": "2"}):
            with self.subTest(walk=walk):
                text, _short = _stocks(self._state(walk), None, 0)
                self.assertNotIn("Stocks walk warning", text)


class _CollectClient:
    """stocks.lua fails (timeout / ok=false / garbage);
    status and jobs succeed."""

    def __init__(self, mode):
        self.mode = mode
        self.resets = 0

    def reset(self):
        self.resets += 1

    def get_version(self):
        return {"dwarf_fortress_version": "v0.47.05",
                "dfhack_version": "0.47.05-r8"}

    def run_lua_json(self, code, timeout=None):
        if "section = 'stocks'" in code:
            if self.mode == "timeout":
                raise TimeoutError("RPC timed out after 30s")
            if self.mode == "garbage":
                return ["not", "an", "object"]
            return {"ok": False, "section": "stocks",
                    "error": "boom"}
        if "section = 'jobs'" in code or '"section": "jobs"' in code:
            return {"ok": True, "section": "jobs",
                    "jobs": {"count": 0, "list": []}}
        return {"ok": True, "section": "status",
                "status": {"fort_name": "Test", "paused": True}}


class TestCollectResilience(unittest.TestCase):
    def test_stocks_failure_never_loses_whole_collect(self):
        # stocks+items share one Lua call: its failure loses
        # exactly those two sections, named in errors, while
        # the rest of the collect lands.
        for mode in ("timeout", "error", "garbage"):
            with self.subTest(mode=mode):
                state = collect(
                    _CollectClient(mode),
                    sections=("status", "stocks", "items", "jobs"))
                self.assertIn("status", state)
                self.assertIn("jobs", state)
                self.assertNotIn("stocks", state)
                self.assertNotIn("items", state)
                self.assertEqual(
                    [e["section"] for e in state["errors"]],
                    ["stocks", "items"])
                self.assertIn("stocks.lua",
                              state["meta"]["section_ms"])


if __name__ == "__main__":
    unittest.main()
