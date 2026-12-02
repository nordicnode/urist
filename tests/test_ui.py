"""Unit tests for the dialog handler (ui.dismiss_dialog).

The live keystroke path needs the game window; these tests cover
what can be checked without it: the known-dialog key map (the
liaison meeting keys, verified live) and the no-window early return.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.ui import (DIALOG_KEYS, _parse_geometry_shell,
                                df_window_id, dismiss_dialog,
                                fort_loaded, fort_loaded_world)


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
    is loaded in dwarf mode.

    The gametype string "DWARF_MAIN" is grounded in a live
    observation, not assumed (standing gate rule, 2026-12-01):
    on 2026-12-01 the coordinator probed the scratch fort while
    the DFHack launcher menu was up and got isWorldLoaded()=true,
    gametype=DWARF_MAIN. The bare "DWARF" string is not a real
    gametype — see test_bare_dwarf_string_is_false."""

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
                               "gametype": "DWARF_MAIN"})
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

    def test_bare_dwarf_string_is_false(self):
        # The old wrong string: live DFHack never returns bare
        # "DWARF" — the fortress-mode gametype is "DWARF_MAIN".
        # An exact match is required, so a reply carrying the old
        # string must read as "no fort", never as loaded. This
        # pins the exact string so the mock can never drift from
        # reality again (VG-50 live repro, 2026-12-01).
        client = self._client({"ok": True, "world_loaded": True,
                               "gametype": "DWARF"})
        self.assertIs(fort_loaded_world(client), False)

    def test_unloaded_world_is_false(self):
        client = self._client({"ok": True, "world_loaded": False,
                               "gametype": "DWARF_MAIN"})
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

    def test_class_search_hit_never_runs_fallback(self):
        # The :99/live shape: --class Dwarf_Fortress finds the
        # game window, so the geometry fallback must not run at
        # all (one xdotool call, no ".*" search, no geometry).
        import subprocess
        import unittest.mock as mock

        calls = []

        def fake_run(argv, **kwargs):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0,
                                             stdout="4194312\n")

        with mock.patch("dfagent_harness.ui.shutil.which",
                        return_value="xdotool"), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           fake_run):
            self.assertEqual(df_window_id(":99"), "4194312")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0],
                         ["xdotool", "search", "--onlyvisible",
                          "--class", "Dwarf_Fortress"])

    def test_fallback_never_returns_root_window(self):
        # The :98/scratch shape, corrected 2026-12-02: window 935
        # is NOT a classless game window, it is the X root window
        # (verified via python3-xlib: parent 0, no WM_CLASS, no
        # WM_NAME, only StructureNotifyMask). --onlyvisible lists
        # it, it fills the 1024x768 screen, and keys sent to it
        # are silently lost — the game never sees them. The root
        # has no owning process, so the fallback must skip it and
        # return None rather than a window id keys go nowhere on.
        import subprocess
        import unittest.mock as mock

        geometries = {
            "935": ("WINDOW=935\nX=0\nY=0\nWIDTH=1024\n"
                    "HEIGHT=768\nSCREEN=0\n"),
            "2097154": ("WINDOW=2097154\nX=9\nY=9\nWIDTH=1\n"
                        "HEIGHT=1\nSCREEN=0\n"),
        }

        def fake_run(argv, **kwargs):
            if argv[1] == "search" and argv[-1] == "Dwarf_Fortress":
                return subprocess.CompletedProcess(argv, 1,
                                                 stdout="")
            if argv[1] == "search":
                self.assertEqual(argv[-1], ".*")
                return subprocess.CompletedProcess(
                    argv, 0, stdout="935\n2097154\n")
            if argv[1] == "getwindowpid":
                # The root window has no _NET_WM_PID.
                return subprocess.CompletedProcess(argv, 0,
                                                 stdout="")
            self.assertEqual(argv[1], "getwindowgeometry")
            return subprocess.CompletedProcess(
                argv, 0, stdout=geometries[argv[-1]])

        with mock.patch("dfagent_harness.ui.shutil.which",
                        return_value="xdotool"), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           fake_run):
            self.assertIsNone(df_window_id(":98"))

    def test_fallback_picks_classless_game_window_over_root(self):
        # A real classless game window (1024x768, owned by a
        # process) is still picked over the root window, which is
        # the same size but has no owning process. The fallback's
        # purpose survives; only the root is excluded.
        import subprocess
        import unittest.mock as mock

        geometries = {
            "935": ("WINDOW=935\nX=0\nY=0\nWIDTH=1024\n"
                    "HEIGHT=768\nSCREEN=0\n"),
            "200": ("WINDOW=200\nX=0\nY=0\nWIDTH=1024\n"
                    "HEIGHT=768\nSCREEN=0\n"),
        }
        pids = {"935": "", "200": "2932362\n"}

        def fake_run(argv, **kwargs):
            if argv[1] == "search" and argv[-1] == "Dwarf_Fortress":
                return subprocess.CompletedProcess(argv, 1,
                                                 stdout="")
            if argv[1] == "search":
                return subprocess.CompletedProcess(
                    argv, 0, stdout="935\n200\n")
            if argv[1] == "getwindowpid":
                return subprocess.CompletedProcess(
                    argv, 0, stdout=pids[argv[-1]])
            self.assertEqual(argv[1], "getwindowgeometry")
            return subprocess.CompletedProcess(
                argv, 0, stdout=geometries[argv[-1]])

        with mock.patch("dfagent_harness.ui.shutil.which",
                        return_value="xdotool"), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           fake_run):
            self.assertEqual(df_window_id(":98"), "200")

    def test_fallback_helpers_only_is_none(self):
        # Only helper windows visible (10x10 and 1x1): both fall
        # below the 100x100 minimum, so the lookup is None rather
        # than a helper id keys would go nowhere on.
        import subprocess
        import unittest.mock as mock

        geometries = {
            "2097153": ("WINDOW=2097153\nX=10\nY=10\nWIDTH=10\n"
                        "HEIGHT=10\nSCREEN=0\n"),
            "2097154": ("WINDOW=2097154\nX=9\nY=9\nWIDTH=1\n"
                        "HEIGHT=1\nSCREEN=0\n"),
        }

        def fake_run(argv, **kwargs):
            if argv[1] == "search" and argv[-1] == "Dwarf_Fortress":
                return subprocess.CompletedProcess(argv, 1,
                                                 stdout="")
            if argv[1] == "search":
                return subprocess.CompletedProcess(
                    argv, 0, stdout="2097153\n2097154\n")
            return subprocess.CompletedProcess(
                argv, 0, stdout=geometries[argv[-1]])

        with mock.patch("dfagent_harness.ui.shutil.which",
                        return_value="xdotool"), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           fake_run):
            self.assertIsNone(df_window_id(":98"))

    def test_fallback_picks_largest_window(self):
        # Two windows above the minimum: the largest by area
        # wins (the game fills the screen; anything else visible
        # is smaller).
        import subprocess
        import unittest.mock as mock

        geometries = {
            "100": ("WINDOW=100\nX=0\nY=0\nWIDTH=800\n"
                    "HEIGHT=600\nSCREEN=0\n"),
            "200": ("WINDOW=200\nX=0\nY=0\nWIDTH=1024\n"
                    "HEIGHT=768\nSCREEN=0\n"),
        }

        def fake_run(argv, **kwargs):
            if argv[1] == "search" and argv[-1] == "Dwarf_Fortress":
                return subprocess.CompletedProcess(argv, 1,
                                                 stdout="")
            if argv[1] == "search":
                return subprocess.CompletedProcess(
                    argv, 0, stdout="100\n200\n")
            if argv[1] == "getwindowpid":
                return subprocess.CompletedProcess(argv, 0,
                                                 stdout="1234\n")
            return subprocess.CompletedProcess(
                argv, 0, stdout=geometries[argv[-1]])

        with mock.patch("dfagent_harness.ui.shutil.which",
                        return_value="xdotool"), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           fake_run):
            self.assertEqual(df_window_id(":98"), "200")

    def test_fallback_skips_malformed_geometry(self):
        # A window whose geometry output is garbage is skipped,
        # never trusted — and the next valid window still wins.
        import subprocess
        import unittest.mock as mock

        geometries = {
            "100": "this is not geometry at all\n",
            "200": ("WINDOW=200\nX=0\nY=0\nWIDTH=1024\n"
                    "HEIGHT=768\nSCREEN=0\n"),
        }

        def fake_run(argv, **kwargs):
            if argv[1] == "search" and argv[-1] == "Dwarf_Fortress":
                return subprocess.CompletedProcess(argv, 1,
                                                 stdout="")
            if argv[1] == "search":
                return subprocess.CompletedProcess(
                    argv, 0, stdout="100\n200\n")
            if argv[1] == "getwindowpid":
                return subprocess.CompletedProcess(argv, 0,
                                                 stdout="1234\n")
            return subprocess.CompletedProcess(
                argv, 0, stdout=geometries[argv[-1]])

        with mock.patch("dfagent_harness.ui.shutil.which",
                        return_value="xdotool"), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           fake_run):
            self.assertEqual(df_window_id(":98"), "200")

    def test_fallback_ignores_non_numeric_ids(self):
        # xdotool output is parsed, not trusted blindly: a junk
        # line in either search result can never become a window
        # id (or a geometry argument).
        import subprocess
        import unittest.mock as mock

        def fake_run(argv, **kwargs):
            if argv[1] == "search" and argv[-1] == "Dwarf_Fortress":
                return subprocess.CompletedProcess(
                    argv, 0, stdout="junk\n4194312\n")
            if argv[1] == "search":
                self.fail("fallback must not run on a class hit")
            self.fail("geometry must not run on a class hit")

        with mock.patch("dfagent_harness.ui.shutil.which",
                        return_value="xdotool"), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           fake_run):
            self.assertEqual(df_window_id(":99"), "4194312")


class TestParseGeometryShell(unittest.TestCase):
    # Malformed-input table for the getwindowgeometry --shell
    # parser: the fallback trusts its output to choose which
    # window gets keystrokes, so every bad shape must yield None
    # (or the right size), never a guessed size or a crash.
    CASES = [
        # (input, expected)
        ("", None),
        ("WINDOW=935\nX=0\nY=0\nSCREEN=0\n", None),  # no size
        ("WINDOW=935\nX=0\nY=0\nWIDTH=1024\nSCREEN=0\n",
         None),  # no HEIGHT
        ("WINDOW=935\nX=0\nY=0\nHEIGHT=768\nSCREEN=0\n",
         None),  # no WIDTH
        ("WIDTH=abc\nHEIGHT=768\n", None),  # non-integer WIDTH
        ("WIDTH=1024\nHEIGHT=768x\n", None),  # non-integer HEIGHT
        ("WIDTH=1024x768\nHEIGHT=768\n", None),  # glued size
        ("WIDTH=-1\nHEIGHT=768\n", None),  # negative WIDTH
        ("WIDTH=1024\nHEIGHT=-5\n", None),  # negative HEIGHT
        ("WIDTH=\nHEIGHT=768\n", None),  # empty WIDTH
        ("WIDTH=1024\nHEIGHT=768\n", (1024, 768)),  # minimal
        ("WINDOW=935\nX=0\nY=0\nWIDTH=1024\nHEIGHT=768\n"
         "SCREEN=0\n", (1024, 768)),  # full output
        ("WIDTH= 1024 \nHEIGHT= 768 \n", (1024, 768)),  # padding
        ("garbage line\nWIDTH=1024\nHEIGHT=768\nEXTRA=1\n",
         (1024, 768)),  # junk lines ignored
        ("WIDTH=0\nHEIGHT=0\n", (0, 0)),  # degenerate but parseable
        ("WIDTH=1\nHEIGHT=1\n", (1, 1)),  # helper size parses
    ]

    def test_table(self):
        for text, expected in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(_parse_geometry_shell(text),
                                 expected)


if __name__ == "__main__":
    unittest.main()
