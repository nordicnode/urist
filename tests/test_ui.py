"""Unit tests for the dialog handler (ui.dismiss_dialog).

The live keystroke path needs the game window; these tests cover
what can be checked without it: the known-dialog key map (the
liaison meeting keys, verified live) and the no-window early return.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.ui import (DIALOG_KEYS, df_window_id,
                                dismiss_dialog, fort_loaded,
                                fort_loaded_world)


class TestFortLoaded(unittest.TestCase):
    def test_map_and_dialogs_are_loaded(self):
        # A dialog over a loaded fort is still a loaded fort: the
        # world exists, only the map view is covered.
        self.assertTrue(fort_loaded("dwarfmode/Default"))
        self.assertTrue(fort_loaded("topicmeeting"))
        self.assertTrue(fort_loaded("textviewer"))

    def test_load_title_movie_are_not_loaded(self):
        # While the game is on one of these the world is absent or
        # mid-rebuild; world-state Lua reads crashed DF twice live
        # (2026-11-26, double-free at "Resetting textures").
        for focus in ("movieplayer", "title", "loadgame",
                      "dfhack/lua", "dfhack/lua/load_screen"):
            self.assertFalse(fort_loaded(focus), focus)

    def test_none_is_not_loaded(self):
        self.assertFalse(fort_loaded(None))
        self.assertFalse(fort_loaded(""))


class TestFortLoadedWorld(unittest.TestCase):
    """VG-50: fort_loaded_world asks the world, not the focus — a
    DFHack menu focus must not read as "no fort" while the world
    is loaded in dwarf mode."""

    def _client(self, result):
        class _FakeClient:
            def __init__(self):
                self.codes = []

            def run_lua_json(self, code, timeout=None):
                self.codes.append(code)
                if isinstance(result, BaseException):
                    raise result
                return dict(result)

        return _FakeClient()

    def test_loaded_dwarf_world_is_true(self):
        client = self._client({"ok": True, "world_loaded": True,
                               "gametype": "DWARF"})
        self.assertIs(fort_loaded_world(client), True)
        # The probe reads the world, not the focus: isWorldLoaded
        # + gametype, and no world walk (no units/buildings/items).
        self.assertIn("isWorldLoaded", client.codes[0])
        self.assertIn("gametype", client.codes[0])
        self.assertNotIn("world.units", client.codes[0])
        self.assertNotIn("world.buildings", client.codes[0])

    def test_adventure_mode_is_false(self):
        # A loaded world in the wrong mode is not a loaded fort.
        client = self._client({"ok": True, "world_loaded": True,
                               "gametype": "ADVENTURE"})
        self.assertIs(fort_loaded_world(client), False)

    def test_unloaded_world_is_false(self):
        client = self._client({"ok": True, "world_loaded": False,
                               "gametype": "DWARF"})
        self.assertIs(fort_loaded_world(client), False)

    def test_failed_probe_is_none(self):
        # The helper ran and refused (ok False): unknown, never
        # a guessed value.
        client = self._client({"ok": False, "error": "boom"})
        self.assertIsNone(fort_loaded_world(client))

    def test_malformed_reply_is_none(self):
        # Malformed-input table (repo rule, AGENTS.md): the reply
        # is untrusted Lua JSON, so every wrong-typed / missing
        # field degrades to None, never a raise or a guess.
        cases = [
            "not a dict",
            {"ok": True},  # missing both fields
            {"ok": True, "world_loaded": True},  # no gametype
            {"ok": True, "gametype": "DWARF"},  # no world_loaded
            {"ok": True, "world_loaded": "yes",  # not a bool
             "gametype": "DWARF"},
            {"ok": True, "world_loaded": True,
             "gametype": 0},  # not a str
            {"ok": True, "world_loaded": 1,  # 1 is not True
             "gametype": "DWARF"},
        ]
        for bad in cases:
            client = self._client(bad)
            self.assertIsNone(fort_loaded_world(client), bad)

    def test_transport_failure_is_none(self):
        # A dead connection is unknown, not "no fort".
        client = self._client(RuntimeError("RPC down"))
        self.assertIsNone(fort_loaded_world(client))


class TestDialogKeys(unittest.TestCase):
    def test_liaison_meeting_keys(self):
        # Verified live 2026-11-26: the outpost liaison meeting opens
        # as textviewer (greeting) then topicmeeting; "a" closes the
        # topic screen ("Finish peeking in on conversation"). Pressing
        # "a" can also advance to the trade-request list, where ESC
        # means Done (footer text, verified by screenshot).
        self.assertEqual(DIALOG_KEYS["topicmeeting"], "a")
        self.assertEqual(DIALOG_KEYS["textviewer"], "Return")
        self.assertEqual(DIALOG_KEYS["topicmeeting_takerequests"],
                         "Escape")
        self.assertEqual(DIALOG_KEYS["requestagreement"], "Escape")

    def test_only_known_dialogs_are_auto_dismissed(self):
        # Anything else must be left alone, never blind-keyed.
        self.assertEqual(sorted(DIALOG_KEYS),
                         ["requestagreement", "textviewer",
                          "topicmeeting",
                          "topicmeeting_takerequests"])

    def test_no_df_window_returns_not_ok(self):
        # No DF window -> give up before probing or keying anything.
        import unittest.mock as mock

        with mock.patch("dfagent_harness.ui.df_window_id",
                        return_value=None):
            out = dismiss_dialog(object(), display=":99")
        self.assertFalse(out["ok"])
        self.assertEqual(out["focus"], "no DF window")
        self.assertEqual(out["steps"], [])


class TestDfWindowId(unittest.TestCase):
    def test_searches_by_visible_class(self):
        # --name "Dwarf Fortress" is blind: the game window's
        # WM_NAME is UTF-8-typed after DFHack's title-start-rename
        # tweak, and the helper window is named "Dwarf_Fortress"
        # (underscore). --onlyvisible --class finds exactly the
        # viewable game window (verified live 2026-11-28 on :99,
        # :98 and :97).
        import subprocess
        import unittest.mock as mock

        seen = {}

        def fake_run(argv, **kwargs):
            seen["argv"] = argv
            seen["env"] = kwargs.get("env")
            return subprocess.CompletedProcess(argv, 0,
                                             stdout="4194312\n")

        with mock.patch("dfagent_harness.ui.shutil.which",
                        return_value="xdotool"), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           fake_run):
            self.assertEqual(df_window_id(":97"), "4194312")
        self.assertEqual(seen["argv"],
                         ["xdotool", "search", "--onlyvisible",
                          "--class", "Dwarf_Fortress"])
        self.assertEqual(seen["env"]["DISPLAY"], ":97")

    def test_xdotool_found_off_system_path(self):
        # After a VM replacement apt may be locked and recover.sh
        # falls back to an extracted xdotool under scratch/tools.
        # df_window_id must resolve it from the caller's PATH,
        # not from a hardcoded /usr/bin:/bin (2026-11-28: the S3
        # screening failed "no DF window on :97" with the game
        # running, because xdotool only existed in scratch/tools).
        import subprocess
        import unittest.mock as mock

        tools_xdotool = ("/home/x/scratch/tools/xdotool/usr/bin"
                         "/xdotool")
        seen = {}

        def fake_run(argv, **kwargs):
            seen["argv"] = argv
            return subprocess.CompletedProcess(argv, 0,
                                             stdout="4194312\n")

        with mock.patch("dfagent_harness.ui.shutil.which",
                        return_value=tools_xdotool), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           fake_run):
            self.assertEqual(df_window_id(":97"), "4194312")
        self.assertEqual(seen["argv"][0], tools_xdotool)

    def test_xdotool_nowhere_is_none(self):
        # No xdotool anywhere on PATH: return None without
        # invoking a subprocess at all.
        import unittest.mock as mock

        with mock.patch("dfagent_harness.ui.shutil.which",
                        return_value=None), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           side_effect=AssertionError("must not run")):
            self.assertIsNone(df_window_id(":99"))

    def test_returns_last_match(self):
        # A stale window from a previous run can linger (process
        # killed, X window not yet reaped); the newest window is
        # the live DF, so the last match wins (2026-11-28: the
        # first match was a stale id and every key send failed
        # with BadWindow on a desktop Xvfb).
        import subprocess
        import unittest.mock as mock

        def fake_run(argv, **kwargs):
            return subprocess.CompletedProcess(
                argv, 0, stdout="4194300\n4194358\n")

        with mock.patch("dfagent_harness.ui.shutil.which",
                        return_value="xdotool"), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           fake_run):
            self.assertEqual(df_window_id(":97"), "4194358")

    def test_empty_result_is_none(self):
        import subprocess
        import unittest.mock as mock

        def fake_run(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 1, stdout="")

        with mock.patch("dfagent_harness.ui.shutil.which",
                        return_value="xdotool"), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           fake_run):
            self.assertIsNone(df_window_id(":99"))

    def test_xdotool_missing_is_none(self):
        import unittest.mock as mock

        def fake_run(argv, **kwargs):
            raise OSError("no xdotool")

        with mock.patch("dfagent_harness.ui.shutil.which",
                        return_value="xdotool"), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           fake_run):
            self.assertIsNone(df_window_id(":99"))


if __name__ == "__main__":
    unittest.main()
