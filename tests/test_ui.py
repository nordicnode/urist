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
                                _parse_justice_screen,
                                _parse_noble_screen, _screenshot,
                                appoint_noble, create_stockpile,
                                df_window_id, dismiss_dialog,
                                ensure_map_view, fort_loaded,
                                fort_loaded_world, remove_stockpile)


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

    def test_env_inherits_ld_library_path(self):
        # The extracted scratch/tools xdotool needs
        # LD_LIBRARY_PATH (libxdo) to load; a stripped env made
        # the lookup return None with the game up (live scratch
        # 2026-12-08, broker appoint). DISPLAY is overridden,
        # the rest of the caller's env is inherited.
        import os
        import subprocess
        import unittest.mock as mock

        seen = {}

        def fake_run(argv, **kwargs):
            seen["env"] = kwargs.get("env") or {}
            return subprocess.CompletedProcess(argv, 0,
                                               stdout="4194312\n")

        with mock.patch.dict(os.environ,
                             {"LD_LIBRARY_PATH": "/x/lib"}), \
                mock.patch("dfagent_harness.ui.shutil.which",
                           return_value="xdotool"), \
                mock.patch("dfagent_harness.ui.subprocess.run",
                           fake_run):
            self.assertEqual(df_window_id(":133"), "4194312")
        self.assertEqual(seen["env"]["DISPLAY"], ":133")
        self.assertEqual(seen["env"]["LD_LIBRARY_PATH"], "/x/lib")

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


# Nobles-screen rows, grounded live 2026-12-06 (the
# probe_noble_screen.lua output shape: rows as a dict keyed
# "1".., each row carrying its own 0-based display index).
# PRE_MAYOR_ROWS is the pre-mayor fort (region5); POST_MAYOR_ROWS
# is the S2 copy (61 citizens, mayor) — the manager moves from
# row 4 to row 5, and the expedition leader / sheriff rows become
# MAYOR / CAPTAIN_OF_THE_GUARD.
PRE_MAYOR_ROWS = {
    "1": {"row": 0, "code": "EXPEDITION_LEADER", "position_id": 8,
          "assignment_id": 8, "precedence": 110},
    "2": {"row": 1, "code": "MILITIA_COMMANDER", "position_id": 4,
          "assignment_id": 11, "precedence": 120},
    "3": {"row": 2, "code": "SHERIFF", "position_id": 6,
          "assignment_id": 10, "precedence": 130},
    "4": {"row": 3, "code": "HAMMERER", "position_id": 20,
          "assignment_id": 1, "precedence": 150},
    "5": {"row": 4, "code": "MANAGER", "position_id": 10,
          "assignment_id": 6, "precedence": 160},
    "6": {"row": 5, "code": "CHIEF_MEDICAL_DWARF", "position_id": 11,
          "assignment_id": 5, "precedence": 165},
    "7": {"row": 6, "code": "BROKER", "position_id": 12,
          "assignment_id": 4, "precedence": 170},
    "8": {"row": 7, "code": "BOOKKEEPER", "position_id": 13,
          "assignment_id": 3, "precedence": 180},
}
POST_MAYOR_ROWS = {
    "1": {"row": 0, "code": "MAYOR", "position_id": 9,
          "assignment_id": 7, "precedence": 60},
    "2": {"row": 1, "code": "CAPTAIN_OF_THE_GUARD", "position_id": 7,
          "assignment_id": 9, "precedence": 105},
    "3": {"row": 2, "code": "DUNGEON_MASTER", "position_id": 21,
          "assignment_id": 0, "precedence": 108},
    "4": {"row": 3, "code": "MILITIA_COMMANDER", "position_id": 4,
          "assignment_id": 11, "precedence": 120},
    "5": {"row": 4, "code": "HAMMERER", "position_id": 20,
          "assignment_id": 1, "precedence": 150},
    "6": {"row": 5, "code": "MANAGER", "position_id": 10,
          "assignment_id": 6, "precedence": 160},
    "7": {"row": 6, "code": "CHIEF_MEDICAL_DWARF", "position_id": 11,
          "assignment_id": 5, "precedence": 165},
    "8": {"row": 7, "code": "BROKER", "position_id": 12,
          "assignment_id": 4, "precedence": 170},
    "9": {"row": 8, "code": "BOOKKEEPER", "position_id": 13,
          "assignment_id": 3, "precedence": 180},
}


class TestAppointNoble(unittest.TestCase):
    """VG-57: appoint_noble's focus guards, plus the closed-loop
    chooser (2026-12-04: the chooser sorts by relevant skill, so
    the blind Down-count appointed the wrong dwarf).

    The live failure (decision 4082, 2026-12-02): keys went out
    while a textviewer (e.g. a berserk announcement) was up, the
    nobles screen never opened, and the trailing Escape landed on
    the map view — opening the Esc main menu (focus 'option',
    daemon event 3347) — while the appointment never registered
    (read-back {}).
    The guards: (1) after 'n', probe that the nobles screen
    actually opened before sending navigation keys; (2) after the
    position Return, probe that the chooser opened — on an
    occupied seat Return views the holder (focus 'unit') instead,
    and the call replaces via 'r' (Escape back to the list, 'r'
    to open the chooser, probing after each key) rather than
    keying blind; any other unexpected focus still refuses
    before any chooser key goes out; (3) navigate the chooser
    closed-loop: read the game's own selection
    (``_chooser_selected_unit``) after every Down and stop on the
    target, never trusting a count; (4) after the chooser
    Return, probe before the trailing Escape and skip it when
    already on the map view. The replace read-back verifies the
    new holder is in the seat and the old holder is out of it;
    (5) an insane target fails fast before 'n' (he never appears
    in the chooser), and every failure exit after the chooser is
    open dismisses it — a stuck Appoint screen blocked the whole
    planner loop live on 2026-12-05.

    The fakes are the existing ui-module seams (the same ones
    TestDialogKeys / TestDfWindowId patch): df_window_id,
    get_focus, _keys, _adult_citizens, probe_nobles,
    _chooser_selected_unit — no new fake harness. Focus strings
    are the live-observed ones: "dwarfmode/Default",
    "layer_noblelist/List" (daemon event 2013),
    "layer_noblelist/Appoint", "textviewer", "unit". The citizen
    name is the live-observed appointee (decisions 4082/4086);
    the unit id is arbitrary. The position rows are the
    live-observed ones (PRE_MAYOR_ROWS / POST_MAYOR_ROWS above):
    manager is row 4 pre-mayor and row 5 once the fort has a
    mayor, so the happy path sends 4 Downs to the position, then
    1 Down past "Leave Vacant" to the single adult citizen in
    the chooser.
    """

    def _run(self, foci, selections=None, citizens=None, target=7,
             position="manager", nobles=None, screens=None,
             screen_rows=None):
        import unittest.mock as mock

        keys_sent = []
        foci_left = list(foci)
        selections_left = list(
            [(None, None), (target, None)] if selections is None
            else selections)
        rows = screen_rows if screen_rows is not None else PRE_MAYOR_ROWS
        screens_left = list(screens) if screens is not None else None
        screen_calls = []

        def fake_screen(client, timeout=None):
            screen_calls.append(1)
            if screens_left is not None:
                if not screens_left:
                    raise AssertionError("unexpected extra screen probe")
                entry = screens_left.pop(0)
                if isinstance(entry, BaseException):
                    raise entry
                return entry
            return {"ok": True, "rows": rows,
                    "cursor": len(screen_calls) - 1}

        def fake_focus(client, timeout=None):
            if not foci_left:
                raise AssertionError("unexpected extra focus probe")
            focus = foci_left.pop(0)
            if isinstance(focus, BaseException):
                raise focus
            return {"ok": True, "focus": focus}

        def fake_selection(client, timeout=None):
            if not selections_left:
                raise AssertionError("unexpected extra selection read")
            entry = selections_left.pop(0)
            if isinstance(entry, BaseException):
                raise entry
            return entry

        def fake_keys(wid, display, *keys, delay=None):
            keys_sent.append(keys)

        if citizens is None:
            citizens = [{"id": 7, "name": "Minkot Seshrakust",
                         "profession": "Miner"}]
        if nobles is None:
            nobles = {"ok": True, "nobles": {"MANAGE_PRODUCTION": {
                "1": {"unit_id": 7, "name": "Minkot Seshrakust"}}}}
        nobles_mock = mock.Mock(return_value=nobles)
        patches = [
            mock.patch("dfagent_harness.ui.df_window_id",
                       return_value="12345"),
            mock.patch("dfagent_harness.ui.get_focus",
                       side_effect=fake_focus),
            mock.patch("dfagent_harness.ui._keys",
                       side_effect=fake_keys),
            mock.patch("dfagent_harness.ui._adult_citizens",
                       return_value=citizens),
            mock.patch("dfagent_harness.ui.probe_nobles", nobles_mock),
            mock.patch("dfagent_harness.ui._chooser_selected_unit",
                       side_effect=fake_selection),
            mock.patch("dfagent_harness.ui._noble_screen",
                       side_effect=fake_screen),
            mock.patch("time.sleep", lambda *a: None),
        ]
        for p in patches:
            p.start()
        try:
            out = appoint_noble(object(), position, target,
                                display=":99")
        finally:
            for p in reversed(patches):
                p.stop()
        flat = [k for keys in keys_sent for k in keys]
        used_selections = (len(selections) if selections is not None
                           else 2) - len(selections_left)
        self._screen_calls = len(screen_calls)
        return (out, flat, len(foci) - len(foci_left),
                used_selections, nobles_mock)

    def test_happy_path_escapes_from_nobles_list(self):
        # List -> Escape: after the chooser Return the game is
        # back on the nobles list, so one trailing Escape closes
        # it to the map — the pre-VG-57 behaviour, kept.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List",
             "layer_noblelist/Appoint", "layer_noblelist/List",
             "dwarfmode/Default"])
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["appointed"]["unit_id"], 7)
        self.assertIn("appointed manager", out["reason"])
        self.assertEqual(
            flat, ["n", "Down", "Down", "Down", "Down", "Return",
                   "Down", "Return", "Escape"])
        self.assertEqual(probes, 5)
        self.assertEqual(sel_reads, 2)
        nobles_mock.assert_called_once()

    def test_trailing_escape_skipped_when_already_on_map(self):
        # The 4082 regression: after the chooser Return the game
        # is ALREADY on the map view (the keys closed everything
        # early). The old code sent a blind trailing Escape, which
        # opens the Esc main menu from dwarfmode. The new code
        # probes first and sends no Escape at all.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List",
             "layer_noblelist/Appoint", "dwarfmode/Default",
             "dwarfmode/Default"])
        self.assertTrue(out["ok"], out)
        self.assertNotIn("Escape", flat)
        self.assertEqual(probes, 5)
        self.assertEqual(sel_reads, 2)
        nobles_mock.assert_called_once()

    def test_nobles_screen_never_opens_refuses_navigation_keys(self):
        # The 4082 shape: a textviewer (berserk announcement) is up
        # when 'n' is sent, so the nobles screen never opens. No
        # navigation key may go out — Downs/Return into a textviewer
        # would navigate whatever is actually open instead.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "textviewer"], selections=[])
        self.assertFalse(out["ok"])
        self.assertIn("did not open the nobles screen", out["reason"])
        self.assertIn("textviewer", out["reason"])
        self.assertEqual(flat, ["n"])
        self.assertEqual(probes, 2)
        self.assertEqual(sel_reads, 0)
        nobles_mock.assert_not_called()

    def test_focus_probe_failure_after_n_refuses(self):
        # A dead focus probe after 'n' is a refusal, never a guess:
        # the caller retries next tick instead of keying blind.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", RuntimeError("RPC down")],
            selections=[])
        self.assertFalse(out["ok"])
        self.assertIn("probe failed", out["reason"])
        self.assertEqual(flat, ["n"])
        self.assertEqual(probes, 2)
        self.assertEqual(sel_reads, 0)
        nobles_mock.assert_not_called()

    def test_focus_probe_failure_after_chooser_return_refuses(self):
        # The same rule for the second guard probe: a failed probe
        # after the chooser Return refuses before any Escape, so a
        # blind Escape can never land on the map view.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List",
             "layer_noblelist/Appoint", RuntimeError("RPC down")])
        self.assertFalse(out["ok"])
        self.assertIn("probe failed", out["reason"])
        self.assertNotIn("Escape", flat)
        self.assertEqual(probes, 4)
        self.assertEqual(sel_reads, 2)
        nobles_mock.assert_not_called()

    def test_unexpected_focus_after_chooser_return_gets_one_escape(self):
        # Any other non-map focus still gets exactly one Escape —
        # that is what the ensure_map_view backstop below would
        # send anyway — and the appointment then verifies as usual.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List",
             "layer_noblelist/Appoint", "textviewer",
             "dwarfmode/Default"])
        self.assertTrue(out["ok"], out)
        self.assertEqual(flat.count("Escape"), 1)
        self.assertEqual(probes, 5)
        self.assertEqual(sel_reads, 2)
        nobles_mock.assert_called_once()

    def test_chooser_skill_sort_steps_past_higher_ranked_dwarf(self):
        # The 2026-12-04 off-by-one: the target is FIRST in
        # observe order, but the chooser sorts another dwarf above
        # it (relevant skill), so the blind count (1 Down) would
        # appoint the wrong dwarf. The closed loop steps past the
        # higher-ranked dwarf and stops on the target instead.
        citizens = [{"id": 7, "name": "Minkot Seshrakust",
                     "profession": "Miner"},
                    {"id": 8, "name": "Second Dwarf",
                     "profession": "Jeweler"}]
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List",
             "layer_noblelist/Appoint", "layer_noblelist/List",
             "dwarfmode/Default"],
            selections=[(None, None), (8, None), (7, None)],
            citizens=citizens)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["appointed"]["unit_id"], 7)
        self.assertEqual(
            flat, ["n", "Down", "Down", "Down", "Down", "Return",
                   "Down", "Down", "Return", "Escape"])
        self.assertEqual(probes, 5)
        self.assertEqual(sel_reads, 3)
        nobles_mock.assert_called_once()

    def test_target_already_selected_returns_at_once(self):
        # The cursor opens on the target (e.g. a remembered
        # position): no chooser Down at all, straight to Return.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List",
             "layer_noblelist/Appoint", "layer_noblelist/List",
             "dwarfmode/Default"],
            selections=[(7, None)])
        self.assertTrue(out["ok"], out)
        self.assertEqual(
            flat, ["n", "Down", "Down", "Down", "Down", "Return",
                   "Return", "Escape"])
        self.assertEqual(probes, 5)
        self.assertEqual(sel_reads, 1)
        nobles_mock.assert_called_once()

    def test_occupied_seat_replaces_via_r(self):
        # On an occupied seat Return views the holder (focus
        # 'unit') instead of opening the chooser. The call now
        # replaces: Escape back to the nobles list, 'r' to open
        # the chooser, then the same closed-loop navigation. The
        # chooser opens on Leave Vacant (None), so 1 Down reaches
        # the single adult citizen — the live-observed 'r'
        # behaviour (2026-12-04). The read-back shows the new
        # holder in the seat and nobody else.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List", "unit",
             "layer_noblelist/List", "layer_noblelist/Appoint",
             "layer_noblelist/List", "dwarfmode/Default"])
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["appointed"]["unit_id"], 7)
        self.assertIn("replaced previous holder", out["reason"])
        self.assertEqual(
            flat, ["n", "Down", "Down", "Down", "Down", "Return",
                   "Escape", "r", "Down", "Return", "Escape"])
        self.assertEqual(probes, 7)
        self.assertEqual(sel_reads, 2)
        nobles_mock.assert_called_once()

    def test_replace_chooser_never_opens_refuses(self):
        # The 'r' after the holder-view Escape must actually open
        # the chooser: if the focus stays on the list, no chooser
        # key may go out.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List", "unit",
             "layer_noblelist/List", "layer_noblelist/List"],
            selections=[])
        self.assertFalse(out["ok"])
        self.assertIn("did not open the replace chooser", out["reason"])
        self.assertEqual(
            flat, ["n", "Down", "Down", "Down", "Down", "Return",
                   "Escape", "r"])
        self.assertEqual(probes, 5)
        self.assertEqual(sel_reads, 0)
        nobles_mock.assert_not_called()

    def test_escape_from_holder_view_lands_elsewhere_refuses(self):
        # The Escape from the holder view must land back on the
        # nobles list — 'r' anywhere else would key blind.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List", "unit",
             "textviewer"],
            selections=[])
        self.assertFalse(out["ok"])
        self.assertIn("did not return to the nobles list", out["reason"])
        self.assertNotIn("r", flat)
        self.assertEqual(
            flat, ["n", "Down", "Down", "Down", "Down", "Return",
                   "Escape"])
        self.assertEqual(probes, 4)
        self.assertEqual(sel_reads, 0)
        nobles_mock.assert_not_called()

    def test_unexpected_focus_after_position_return_refuses(self):
        # Any focus that is neither the chooser nor the holder
        # view still refuses before any chooser key goes out.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List", "textviewer"],
            selections=[])
        self.assertFalse(out["ok"])
        self.assertIn("did not open the chooser", out["reason"])
        self.assertEqual(
            flat, ["n", "Down", "Down", "Down", "Down", "Return"])
        self.assertEqual(probes, 3)
        self.assertEqual(sel_reads, 0)
        nobles_mock.assert_not_called()

    def test_replace_readback_with_old_holder_still_seated_refuses(self):
        # The replacement keys went out, but the read-back still
        # lists the old holder in the seat alongside the new one
        # — the replacement did not displace cleanly, so the call
        # fails rather than reporting success.
        nobles = {"ok": True, "nobles": {"MANAGE_PRODUCTION": {
            "1": {"unit_id": 7, "name": "Minkot Seshrakust"},
            "2": {"unit_id": 8, "name": "Second Dwarf"}}}}
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List", "unit",
             "layer_noblelist/List", "layer_noblelist/Appoint",
             "layer_noblelist/List", "dwarfmode/Default"],
            nobles=nobles)
        self.assertFalse(out["ok"])
        self.assertIn("still in the manager seat", out["reason"])
        self.assertEqual(probes, 7)
        nobles_mock.assert_called_once()

    def test_selection_read_failure_refuses(self):
        # A dead selection read is a refusal, never a guess: the
        # caller retries next tick instead of keying blind — and
        # the open chooser is dismissed on the way out, so the
        # failure cannot leave the Appoint screen open to block
        # the planner loop (live 2026-12-05).
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List",
             "layer_noblelist/Appoint", "layer_noblelist/Appoint",
             "layer_noblelist/List", "dwarfmode/Default"],
            selections=[(None,
                         "chooser selection read failed: RPC down")])
        self.assertFalse(out["ok"])
        self.assertIn("chooser selection read failed", out["reason"])
        self.assertIn("chooser dismissed", out["reason"])
        self.assertEqual(
            flat, ["n", "Down", "Down", "Down", "Down", "Return",
                   "Escape", "Escape"])
        self.assertEqual(probes, 6)
        self.assertEqual(sel_reads, 1)
        nobles_mock.assert_not_called()

    def test_insane_target_fails_fast_without_opening_chooser(self):
        # Live 2026-12-05: Udib Kinrigoth (Melancholy) never
        # appears in the appoint chooser, so opening it for him
        # can only end in the never-selected failure. The call
        # now refuses before 'n' goes out: no keys, no screen,
        # nothing left open.
        citizens = [{"id": 7, "name": "Minkot Seshrakust",
                     "profession": "Miner", "mood": 5,
                     "mood_name": "Melancholy"}]
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default"], selections=[], citizens=citizens)
        self.assertFalse(out["ok"])
        self.assertIn("Melancholy", out["reason"])
        self.assertIn("never appear in the appoint chooser",
                      out["reason"])
        self.assertIn("refusing to open it", out["reason"])
        self.assertEqual(flat, [])
        self.assertEqual(probes, 1)
        self.assertEqual(sel_reads, 0)
        nobles_mock.assert_not_called()

    def test_chooser_stall_dismisses(self):
        # Three Downs that do not move the selection mean the
        # chooser is stuck: the call refuses rather than keying
        # blind — and dismisses the open chooser on the way out.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List",
             "layer_noblelist/Appoint", "layer_noblelist/Appoint",
             "layer_noblelist/List", "dwarfmode/Default"],
            selections=[(None, None), (None, None), (None, None),
                        (None, None)])
        self.assertFalse(out["ok"])
        self.assertIn("did not advance", out["reason"])
        self.assertIn("chooser dismissed", out["reason"])
        self.assertEqual(
            flat, ["n", "Down", "Down", "Down", "Down", "Return",
                   "Down", "Down", "Down", "Escape", "Escape"])
        self.assertEqual(probes, 6)
        self.assertEqual(sel_reads, 4)
        nobles_mock.assert_not_called()

    def test_target_never_selected_refuses(self):
        # The target is not in the chooser at all: the loop walks
        # the whole list (Down past the last dwarf wraps to Leave
        # Vacant) and refuses instead of appointing whoever the
        # blind count would have landed on — and dismisses the
        # open chooser on the way out, so the failure cannot leave
        # the Appoint screen open to block the planner loop (live
        # 2026-12-05: an insane target, 21 advances, stuck screen).
        citizens = [{"id": 7, "name": "Minkot Seshrakust",
                     "profession": "Miner"},
                    {"id": 8, "name": "Second Dwarf",
                     "profession": "Jeweler"},
                    {"id": 9, "name": "Third Dwarf",
                     "profession": "Miner"}]
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List",
             "layer_noblelist/Appoint", "layer_noblelist/Appoint",
             "layer_noblelist/List", "dwarfmode/Default"],
            selections=[(None, None), (8, None), (9, None),
                        (None, None), (8, None)],
            citizens=citizens)
        self.assertFalse(out["ok"])
        self.assertIn("never selected", out["reason"])
        self.assertIn("chooser dismissed", out["reason"])
        self.assertEqual(
            flat, ["n", "Down", "Down", "Down", "Down", "Return",
                   "Down", "Down", "Down", "Down",
                   "Escape", "Escape"])
        self.assertEqual(probes, 6)
        self.assertEqual(sel_reads, 5)
        nobles_mock.assert_not_called()


    def test_manager_on_post_mayor_fort_sends_five_downs(self):
        # The 2999/3046 regression: on the post-mayor fort the
        # manager is row 5, not row 4. The probe reads the live
        # rows, so the call sends 5 Downs and lands on the
        # manager — the old hardcoded order sent 4 and appointed
        # the hammerer instead.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List",
             "layer_noblelist/Appoint", "layer_noblelist/List",
             "dwarfmode/Default"],
            screen_rows=POST_MAYOR_ROWS)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["appointed"]["unit_id"], 7)
        self.assertEqual(
            flat, ["n", "Down", "Down", "Down", "Down", "Down",
                   "Return", "Down", "Return", "Escape"])
        self.assertEqual(probes, 5)
        self.assertEqual(sel_reads, 2)
        self.assertEqual(self._screen_calls, 6)
        nobles_mock.assert_called_once()

    def test_sheriff_maps_to_captain_of_the_guard(self):
        # Post-mayor the sheriff row is CAPTAIN_OF_THE_GUARD
        # (row 1): the call navigates to it, not to the SHERIFF
        # row that no longer exists.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List",
             "layer_noblelist/Appoint", "layer_noblelist/List",
             "dwarfmode/Default"],
            position="sheriff", screen_rows=POST_MAYOR_ROWS)
        self.assertTrue(out["ok"], out)
        self.assertIn("no responsibility mapping", out["reason"])
        self.assertEqual(
            flat, ["n", "Down", "Return", "Down", "Return",
                   "Escape"])
        self.assertEqual(probes, 5)
        self.assertEqual(sel_reads, 2)
        self.assertEqual(self._screen_calls, 2)
        nobles_mock.assert_called_once()

    def test_expedition_leader_maps_to_mayor(self):
        # Post-mayor the leader row is MAYOR (row 0): the cursor
        # already sits on it, so no Down at all — straight Return.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List",
             "layer_noblelist/Appoint", "layer_noblelist/List",
             "dwarfmode/Default"],
            position="expedition_leader",
            screen_rows=POST_MAYOR_ROWS)
        self.assertTrue(out["ok"], out)
        self.assertIn("no responsibility mapping", out["reason"])
        self.assertEqual(
            flat, ["n", "Return", "Down", "Return", "Escape"])
        self.assertEqual(probes, 5)
        self.assertEqual(sel_reads, 2)
        self.assertEqual(self._screen_calls, 1)
        nobles_mock.assert_called_once()

    def test_missing_position_row_refuses(self):
        # A fort with no manager row (7 rows, renumbered): the
        # call refuses after 'n' rather than navigating blind —
        # no Down, no Return, no chooser key.
        kept = [r for r in PRE_MAYOR_ROWS.values()
                if r["code"] != "MANAGER"]
        rows = {str(i + 1): {**r, "row": i}
                for i, r in enumerate(kept)}
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List"],
            selections=[],
            screens=[{"ok": True, "rows": rows, "cursor": 0}])
        self.assertFalse(out["ok"])
        self.assertIn("no manager row", out["reason"])
        self.assertEqual(flat, ["n"])
        self.assertEqual(probes, 2)
        self.assertEqual(sel_reads, 0)
        self.assertEqual(self._screen_calls, 1)
        nobles_mock.assert_not_called()

    def test_position_cursor_stall_refuses(self):
        # Three Downs that do not move the cursor mean the list
        # is stuck: the call refuses rather than keying blind —
        # and never presses Return on the wrong row.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List"],
            selections=[],
            screens=[{"ok": True, "rows": PRE_MAYOR_ROWS,
                      "cursor": 0}] * 4)
        self.assertFalse(out["ok"])
        self.assertIn("did not advance", out["reason"])
        self.assertEqual(flat, ["n", "Down", "Down", "Down"])
        self.assertEqual(probes, 2)
        self.assertEqual(sel_reads, 0)
        self.assertEqual(self._screen_calls, 4)
        nobles_mock.assert_not_called()

    def test_screen_probe_failure_refuses(self):
        # A dead screen probe is a refusal, never a guess: the
        # caller retries next tick instead of keying blind.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List"],
            selections=[],
            screens=[RuntimeError("RPC down")])
        self.assertFalse(out["ok"])
        self.assertIn("probe failed", out["reason"])
        self.assertEqual(flat, ["n"])
        self.assertEqual(probes, 2)
        self.assertEqual(sel_reads, 0)
        self.assertEqual(self._screen_calls, 1)
        nobles_mock.assert_not_called()

    def test_malformed_screen_probe_refuses(self):
        # The probe ran but returned rows as a list, not the
        # keyed object the json.lua prelude produces: the call
        # refuses rather than navigating on a guessed row.
        out, flat, probes, sel_reads, nobles_mock = self._run(
            ["dwarfmode/Default", "layer_noblelist/List"],
            selections=[],
            screens=[{"ok": True,
                      "rows": [{"row": 0, "code": "MANAGER"}],
                      "cursor": 0}])
        self.assertFalse(out["ok"])
        self.assertIn("malformed", out["reason"])
        self.assertEqual(flat, ["n"])
        self.assertEqual(probes, 2)
        self.assertEqual(sel_reads, 0)
        self.assertEqual(self._screen_calls, 1)
        nobles_mock.assert_not_called()


class TestParseNobleScreen(unittest.TestCase):
    """Malformed-input table for _parse_noble_screen (AGENTS.md
    rule: every Lua-JSON consumer validates types). The fixtures
    are the live-observed rows above."""

    CASES = [
        # (output, expected message fragment)
        ({"ok": True, "rows": [{"row": 0}], "cursor": 0},
         "not a non-empty object"),  # rows as a list
        ({"ok": True, "rows": {}, "cursor": 0},
         "not a non-empty object"),  # no rows
        ({"ok": True, "cursor": 0},
         "not a non-empty object"),  # rows missing
        ({"ok": True, "rows": {"a": None}, "cursor": 0},
         "not integers"),  # non-integer row key
        ({"ok": True, "rows": {"1": None, "3": None}, "cursor": 0},
         "not 1..n"),  # gap in the keys
        ({"ok": True, "rows": {"1": "MANAGER"}, "cursor": 0},
         "not an object"),  # row not a dict
        ({"ok": True, "rows": {"1": {"row": "0", "code": "MANAGER",
                                     "position_id": 10,
                                     "assignment_id": 6,
                                     "precedence": 160}},
          "cursor": 0}, "not an int"),  # row index a string
        ({"ok": True, "rows": {"1": {"row": 0, "code": "MANAGER",
                                     "position_id": 10,
                                     "assignment_id": 6,
                                     "precedence": True}},
          "cursor": 0}, "not an int"),  # bool is not an int
        ({"ok": True, "rows": {"1": {"row": 0, "code": 7,
                                     "position_id": 10,
                                     "assignment_id": 6,
                                     "precedence": 160}},
          "cursor": 0}, "not a string"),  # code not a string
        ({"ok": True, "rows": {"1": {"row": 1, "code": "MANAGER",
                                     "position_id": 10,
                                     "assignment_id": 6,
                                     "precedence": 160}},
          "cursor": 0}, "!= 0"),  # row index != key position
        ({"ok": True, "rows": {"1": {"row": 0, "code": "MANAGER",
                                     "position_id": 10,
                                     "assignment_id": 6,
                                     "precedence": 160}},
          "cursor": "0"}, "not an int"),  # cursor a string
        ({"ok": True, "rows": {"1": {"row": 0, "code": "MANAGER",
                                     "position_id": 10,
                                     "assignment_id": 6,
                                     "precedence": 160}},
          "cursor": True}, "not an int"),  # cursor a bool
        ({"ok": True, "rows": {"1": {"row": 0, "code": "MANAGER",
                                     "position_id": 10,
                                     "assignment_id": 6,
                                     "precedence": 160}},
          "cursor": 1}, "out of range"),  # cursor past the rows
        ({"ok": True, "rows": {"1": {"row": 0, "code": "MANAGER",
                                     "position_id": 10,
                                     "assignment_id": 6,
                                     "precedence": 160}},
          "cursor": -1}, "out of range"),  # negative cursor
    ]

    def test_table(self):
        for out, fragment in self.CASES:
            with self.subTest(out=out):
                with self.assertRaisesRegex(ValueError, fragment):
                    _parse_noble_screen(out)

    def test_valid_fixtures_parse(self):
        rows, cursor = _parse_noble_screen(
            {"ok": True, "rows": PRE_MAYOR_ROWS, "cursor": 0})
        self.assertEqual(len(rows), 8)
        self.assertEqual(cursor, 0)
        self.assertEqual(rows[4]["code"], "MANAGER")
        rows, cursor = _parse_noble_screen(
            {"ok": True, "rows": POST_MAYOR_ROWS, "cursor": 0})
        self.assertEqual(len(rows), 9)
        self.assertEqual(cursor, 0)
        self.assertEqual(rows[5]["code"], "MANAGER")



class TestParseJusticeScreen(unittest.TestCase):
    """Malformed-input table for _parse_justice_screen (AGENTS.md
    rule). Fixtures are the live 2026-12-14 shapes: status screen
    page_cursor/visible_pages, justice screen cases/choices."""

    LIVE_STATUS = {"ok": True, "focus": "dfhack/lua/status_overlay",
                   "justice_active": True, "on_justice": False,
                   "page_cursor": 4,
                   "visible_pages": {"1": 0, "2": 1, "3": 2,
                                     "4": 3, "5": 7}}
    LIVE_JUSTICE = {"ok": True, "focus": "justice",
                    "justice_active": True, "on_justice": True,
                    "cur_column": 3, "cursor_right": 0,
                    "jails_present": 0, "jails_needed": 1,
                    "cases": {"1": {"id": 0, "mode": 5,
                                    "criminal": 5409}},
                    "interrogate_choices": {"1": 5409, "2": 5407,
                                            "3": 5408}}

    def test_live_fixtures_parse(self):
        out = _parse_justice_screen(dict(self.LIVE_STATUS))
        self.assertEqual(out["page_cursor"], 4)
        self.assertEqual(out["visible_pages"], [0, 1, 2, 3, 7])
        self.assertTrue(out["justice_active"])
        out = _parse_justice_screen(dict(self.LIVE_JUSTICE))
        self.assertEqual(out["cases"],
                         [{"id": 0, "mode": 5, "criminal": 5409}])
        self.assertEqual(out["interrogate_choices"],
                         [5409, 5407, 5408])
        self.assertEqual(out["jails_needed"], 1)

    def test_empty_lists_parse(self):
        out = _parse_justice_screen(
            {"ok": True, "focus": "dwarfmode/Default",
             "justice_active": False, "on_justice": False,
             "cases": [], "interrogate_choices": []})
        self.assertEqual(out["cases"], [])
        self.assertEqual(out["visible_pages"], [])
        self.assertIsNone(out["page_cursor"])

    CASES = [
        ({"ok": False, "error": "boom"}, "refused"),
        ({"focus": "justice"}, "refused"),  # ok missing
        ({"ok": True, "focus": 7, "justice_active": True,
          "on_justice": True}, "focus not a string"),
        ({"ok": True, "focus": "justice",
          "justice_active": "true", "on_justice": True},
         "justice_active not a bool"),
        ({"ok": True, "focus": "justice", "justice_active": True,
          "on_justice": 1}, "on_justice not a bool"),
        ({"ok": True, "focus": "justice", "justice_active": True,
          "on_justice": True, "page_cursor": True},
         "page_cursor not an int"),
        ({"ok": True, "focus": "justice", "justice_active": True,
          "on_justice": True,
          "visible_pages": {"1": "7"}}, "entry not an int"),
        ({"ok": True, "focus": "justice", "justice_active": True,
          "on_justice": True,
          "cases": {"1": {"id": 0, "mode": "5",
                          "criminal": 5409}}},
         "case mode not an int"),
        ({"ok": True, "focus": "justice", "justice_active": True,
          "on_justice": True, "cases": "none"},
         "cases not a list"),
        ({"ok": True, "focus": "justice", "justice_active": True,
          "on_justice": True,
          "interrogate_choices": {"1": True}},
         "entry not an int"),
    ]

    def test_table(self):
        for out, fragment in self.CASES:
            with self.subTest(out=out):
                with self.assertRaisesRegex(ValueError, fragment):
                    _parse_justice_screen(out)

class TestDisplayRequired(unittest.TestCase):
    """No UI function falls back to a display: the display is a
    property of the daemon instance, and a guessed display could
    send keys to another fort's game (a scratch daemon defaulting
    to the live :99)."""

    def test_ui_functions_take_no_default_display(self):
        # A missing display is a TypeError at the call, not a
        # silent :99.
        with self.assertRaises(TypeError):
            dismiss_dialog(object())
        with self.assertRaises(TypeError):
            ensure_map_view(object(), "1")
        with self.assertRaises(TypeError):
            df_window_id()
        with self.assertRaises(TypeError):
            appoint_noble(object(), "manager", 7)
        with self.assertRaises(TypeError):
            create_stockpile(object(), (1, 1, 1, 2, 2, 1))
        with self.assertRaises(TypeError):
            remove_stockpile(object(), 1)

    def test_appoint_noble_consults_the_given_display(self):
        # A daemon configured for :97 looks on :97, never :99.
        import unittest.mock as mock

        seen = {}

        def fake_window_id(display):
            seen["display"] = display
            return None

        with mock.patch("dfagent_harness.ui.df_window_id",
                        side_effect=fake_window_id):
            out = appoint_noble(object(), "manager", 7, display=":97")
        self.assertEqual(seen["display"], ":97")
        self.assertFalse(out["ok"])
        self.assertIn("display :97", out["reason"])


class TestScreenshot(unittest.TestCase):
    """_screenshot must not silently no-op (appoint incidentals).

    The old version ran xwd+convert and swallowed everything:
    on a machine without xwd (Mikey's) it wrote nothing and
    said nothing, and nonzero exits were ignored everywhere.
    Now: xwd+convert, then ImageMagick import, then scrot;
    each must exit 0 and leave a non-empty file, else a
    warning is logged and False returned.
    """

    def _run_with(self, present, results):
        """Call _screenshot with a fake PATH/toolset.

        ``present`` = tool names shutil.which finds; ``results``
        maps tool name -> returncode (the fake runner writes a
        non-empty output file on exit 0, like the real tools).
        Returns (ok, calls).
        """
        import subprocess
        import tempfile
        import unittest.mock as mock

        calls = []

        def fake_run(argv, **kwargs):
            calls.append(argv[0])
            rc = results.get(argv[0], 0)
            if rc == 0:
                Path(argv[-1]).write_bytes(b"\x89PNG-fake")
            return subprocess.CompletedProcess(
                argv, rc, stdout=b"", stderr=b"boom" if rc else b"")

        def fake_which(name, path=None):
            return f"/usr/bin/{name}" if name in present else None

        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "shot.png"
            with mock.patch("dfagent_harness.ui.shutil.which",
                            side_effect=fake_which), \
                    mock.patch("dfagent_harness.ui.subprocess.run",
                               side_effect=fake_run):
                ok = _screenshot(":126", out)
            return ok, calls

    def test_xwd_convert_route(self):
        ok, calls = self._run_with({"xwd", "convert", "import"}, {})
        self.assertTrue(ok)
        self.assertEqual(calls, ["xwd", "convert"])

    def test_missing_xwd_falls_back_to_import(self):
        # Mikey's machine: no xwd, ImageMagick import present.
        ok, calls = self._run_with({"import", "scrot"}, {})
        self.assertTrue(ok)
        self.assertEqual(calls, ["import"])

    def test_nonzero_xwd_falls_back(self):
        ok, calls = self._run_with(
            {"xwd", "convert", "import"}, {"xwd": 1})
        self.assertTrue(ok)
        self.assertEqual(calls, ["xwd", "import"])

    def test_no_tools_warns_and_returns_false(self):
        with self.assertLogs("dfagent_harness.ui",
                             level="WARNING") as logs:
            ok, calls = self._run_with(set(), {})
        self.assertFalse(ok)
        self.assertEqual(calls, [])
        self.assertIn("xwd/convert not on PATH", logs.output[0])

    def test_all_tools_failing_warns_and_returns_false(self):
        with self.assertLogs("dfagent_harness.ui",
                             level="WARNING") as logs:
            ok, calls = self._run_with(
                {"xwd", "convert", "import", "scrot"},
                {"xwd": 1, "import": 1, "scrot": 1})
        self.assertFalse(ok)
        self.assertEqual(calls, ["xwd", "import", "scrot"])
        self.assertIn("exited 1", logs.output[0])

    def test_exit_zero_but_no_file_is_failure(self):
        import subprocess
        import tempfile
        import unittest.mock as mock

        def fake_run(argv, **kwargs):
            return subprocess.CompletedProcess(
                argv, 0, stdout=b"", stderr=b"")

        with tempfile.TemporaryDirectory() as d:
            with mock.patch(
                    "dfagent_harness.ui.shutil.which",
                    side_effect=lambda n, path=None: f"/usr/bin/{n}"), \
                    mock.patch("dfagent_harness.ui.subprocess.run",
                               side_effect=fake_run), \
                    self.assertLogs("dfagent_harness.ui",
                                    level="WARNING"):
                self.assertFalse(
                    _screenshot(":126", Path(d) / "shot.png"))


if __name__ == "__main__":
    unittest.main()
