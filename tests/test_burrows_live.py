"""Live integration tests for the burrow layer (R2-15).

Runs against a real Dwarf Fortress 0.47.05 game on 127.0.0.1:5000
and skips itself (does not fail) when no game is reachable — the
suite must stay green on machines without DF running. Set
DFH_TEST_LIVE=0 to force the skip even when a game is up. Run
against a scratch fort with DFH_TEST_PORT=<scratch RPC port>;
the fort must be the region2 clean base (or a reload of it) so
no "URIST-TEST" burrow exists yet — the tests fail loudly if one
does, instead of silently reusing a stale burrow.

Every test cleans up after itself: citizens are unassigned and
tiles cleared (via dfhack.burrows.clearUnits / clearTiles, the
documented read-side API — test teardown only, not a harness
action), and the civilian alert is lowered. One deliberate
exception: there is NO burrow delete API in 0.47.05, so the
emptied burrow shells stay behind — an empty burrow restricts
nobody. The game is left paused. The behavioural dig-restriction
proof (alert raised: outside dig unworked for 1009 ticks while
an inside dig completed; alert lowered: the same tile dug
within 999 ticks) was done in scratch probes 2026-12-04 and is
cited here, not re-run — it takes ~17 minutes of game time.

Run from the repo root, e.g. against a scratch fort on 5003:

    DFH_TEST_PORT=5003 .venv/bin/python -m pytest \\
        tests/test_burrows_live.py -q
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

# The clean-base rect used by the create test: open ground on
# z 175, clear of the probe burrow (90-100, 88-98) used in the
# 2026-12-04 scratch probes. Tiles need not be diggable — the
# test verifies tile assignment, not digging.
TEST_RECT = (105, 88, 175, 110, 93, 175)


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
    driver for teardown helpers — not a harness action).
    PARAMS uses the harness's _lua_literal, NOT json.dumps:
    JSON's {"name": ...} colons are a Lua syntax error."""
    from dfagent_harness.actions import _lua_literal
    prelude = (_LUA_DIR / "json.lua").read_text()
    chunk = (prelude + "\nPARAMS = "
             + _lua_literal(params or {}) + "\n" + code)
    return client.run_lua_json(chunk, timeout=30.0)


_CLEAR_BURROW_LUA = """
local b = dfhack.burrows.findByName(PARAMS.name)
if b == nil then
  result = {ok = false, error = "no burrow named " .. PARAMS.name}
else
  dfhack.burrows.clearUnits(b)
  dfhack.burrows.clearTiles(b)
  result = {ok = true, name = PARAMS.name}
end
dfh_print(result)
"""


@unittest.skipUnless(_game_is_up(), "no live game on %s:%d" % (HOST, PORT))
class TestLiveBurrows(unittest.TestCase):
    """Verified live against the region2 clean base (7 citizens)."""

    @classmethod
    def setUpClass(cls):
        cls.client = DFHackClient(HOST, PORT, timeout=30.0)
        cls.client.connect()
        # The suite runs paused; any test that unpauses restores it.
        actions.set_paused(cls.client, True)
        # Start from a known alert state: lowered. The scratch
        # probes left the alert raised on URIST-PROBE.
        actions.set_civilian_alert(cls.client, None)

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

    def _burrows(self):
        return collect(self.client, sections=("burrows",))["burrows"]

    def _burrow_named(self, name):
        return next((b for b in self._burrows()["burrows"]
                     if b["name"] == name), None)

    def _clear_burrow(self, name):
        # Tolerant: a test whose creation failed has nothing
        # to clear, and the teardown must not mask that failure.
        if self._burrow_named(name) is None:
            return
        out = _run_lua(self.client, _CLEAR_BURROW_LUA,
                       {"name": name})
        self.assertTrue(out.get("ok"), out)

    # -- tests ------------------------------------------------------------

    def test_burrows_section_healthy(self):
        section = self._burrows()
        # A fresh clean-base fort has no burrows and the two
        # default alerts; the create probe sees the constructor.
        self.assertEqual(section["burrows"], [])
        self.assertEqual(
            [a["name"] for a in section["alerts"]],
            ["Inactive", "Active/Training"])
        self.assertEqual(section["civ_alert_idx"], 0)
        self.assertTrue(
            section["create_probe"]["constructor_exists"])

    def test_create_burrow_tiles_and_units(self):
        self.assertIsNone(
            self._burrow_named("URIST-TEST"),
            "stale URIST-TEST burrow — restore the clean base "
            "before running the live burrow tests")
        citizens = collect(self.client, sections=("units",)
                           )["units"]["citizens"]
        citizen_ids = sorted(c["id"] for c in citizens)
        self.assertEqual(len(citizen_ids), 7)
        try:
            result = actions.create_burrow(
                self.client, "URIST-TEST", TEST_RECT,
                assign_all_citizens=True)
            self.assertTrue(result.ok)
            self.assertEqual(result.detail["tiles"], 36)
            burrow = self._burrow_named("URIST-TEST")
            self.assertIsNotNone(burrow)
            self.assertEqual(burrow["tiles"], 36)
            self.assertEqual(sorted(burrow["units"]), citizen_ids)
            self.assertEqual(burrow["fg_color"], 11)
            self.assertEqual(burrow["bg_color"], 3)
            self.assertEqual(burrow["tile"], 43)
        finally:
            self._clear_burrow("URIST-TEST")

    def test_create_burrow_duplicate_name_refuses(self):
        try:
            actions.create_burrow(self.client, "URIST-DUP-TEST",
                                  (120, 88, 175, 121, 89, 175))
            with self.assertRaises(Exception) as ctx:
                actions.create_burrow(
                    self.client, "URIST-DUP-TEST",
                    (120, 88, 175, 121, 89, 175))
            self.assertEqual(ctx.exception.kind, "precondition")
        finally:
            self._clear_burrow("URIST-DUP-TEST")

    def test_create_burrow_bad_rect_refuses(self):
        # Refused Python-side, before any RPC write.
        with self.assertRaises(Exception) as ctx:
            actions.create_burrow(self.client, "URIST-BAD",
                                  (110, 88, 175, 105, 93, 175))
        self.assertEqual(ctx.exception.kind, "precondition")
        self.assertIsNone(self._burrow_named("URIST-BAD"))

    def test_set_civilian_alert_raise_and_lower(self):
        try:
            actions.create_burrow(self.client, "URIST-ALERT-TEST",
                                  (130, 88, 175, 131, 89, 175))
            result = actions.set_civilian_alert(
                self.client, "URIST-ALERT-TEST")
            self.assertTrue(result.ok)
            section = self._burrows()
            entry = section["alerts"][section["civ_alert_idx"]]
            self.assertEqual(entry["name"], "Shelter Alert")
            burrow = self._burrow_named("URIST-ALERT-TEST")
            self.assertEqual(entry["burrows"], [burrow["id"]])
            result = actions.set_civilian_alert(self.client, None)
            self.assertTrue(result.ok)
            section = self._burrows()
            self.assertEqual(section["civ_alert_idx"], 0)
            self.assertEqual(section["alerts"][0]["name"],
                             "Inactive")
        finally:
            actions.set_civilian_alert(self.client, None)
            self._clear_burrow("URIST-ALERT-TEST")

    def test_set_civilian_alert_unknown_burrow_refuses(self):
        with self.assertRaises(Exception) as ctx:
            actions.set_civilian_alert(self.client, "NO-SUCH-BURROW")
        self.assertEqual(ctx.exception.kind, "precondition")
        self.assertEqual(self._burrows()["civ_alert_idx"], 0)
