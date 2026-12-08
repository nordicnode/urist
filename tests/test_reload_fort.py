"""Offline tests for scripts/reload_fort.py's PID-based kill and
deblibs launch environment.

The 2026-11-27 incident: a bare `pkill -9 -x Dwarf_Fortress` killed
the main fort while targeting the scratch DF, because pkill matches
by process name and both DFs share it. The fix kills by PID after
confirming the process's cwd is the DF dir being reloaded, and the
relaunch sets the deblibs LD_LIBRARY_PATH itself (apt is locked;
without it DF dies on missing libSDL).
"""

import contextlib
import importlib.util
import io
import os
import signal
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "reload_fort",
    Path(__file__).resolve().parent.parent / "scripts" / "reload_fort.py")
reload_fort = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(reload_fort)


class TestKillDf(unittest.TestCase):
    def _patch_pids(self, pids, cwds):
        """pgrep returns pids; _pid_cwd returns cwds[pid] (None if
        absent, i.e. unreadable). Returns the os.kill mock."""
        pgrep = mock.Mock(return_value=mock.Mock(
            returncode=0,
            stdout="\n".join(str(p) for p in pids) + ("\n" if pids else "")))
        kill = mock.Mock()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(reload_fort.subprocess, "run",
                          return_value=pgrep.return_value).start()
        mock.patch.object(reload_fort, "_pid_cwd",
                          side_effect=lambda pid: cwds.get(pid)).start()
        mock.patch.object(os, "kill", kill).start()
        # The wait loop: os.kill(pid, 0) must raise ProcessLookupError
        # so the pid is seen as gone at once. The mock records every
        # call; the side effect only decides the sig-0 outcome.
        def _kill(pid, sig):
            if sig == 0:
                raise ProcessLookupError(pid)
            return None
        kill.side_effect = _kill
        return kill

    def test_kills_only_pids_in_df_dir(self):
        main = Path("/home/hatch/workspace/df-agent-harness"
                    "/third_party/df_47_05")
        scratch = Path("/home/hatch/workspace/df-agent-harness"
                       "/scratch/m2-embark/df")
        kill = self._patch_pids(
            [6015, 25532], {6015: main, 25532: scratch})
        killed = reload_fort.kill_df(main)
        self.assertEqual(killed, [6015])
        kill.assert_any_call(6015, signal.SIGKILL)
        self.assertNotIn(mock.call(25532, signal.SIGKILL),
                         kill.call_args_list)

    def test_unreadable_cwd_is_left_alone(self):
        main = Path("/home/hatch/workspace/df-agent-harness"
                    "/third_party/df_47_05")
        kill = self._patch_pids([6015, 9999], {6015: main})
        killed = reload_fort.kill_df(main)
        self.assertEqual(killed, [6015])
        self.assertNotIn(mock.call(9999, signal.SIGKILL),
                         kill.call_args_list)

    def test_no_df_running_kills_nothing(self):
        main = Path("/home/hatch/workspace/df-agent-harness"
                    "/third_party/df_47_05")
        kill = self._patch_pids([], {})
        self.assertEqual(reload_fort.kill_df(main), [])
        kill.assert_not_called()

    def test_pgrep_failure_means_no_pids(self):
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(reload_fort.subprocess, "run",
                          return_value=mock.Mock(returncode=1,
                                                 stdout="")).start()
        self.assertEqual(reload_fort._df_pids(), [])


class TestDeblibsEnv(unittest.TestCase):
    # Hermetic: every test builds its own fake deblibs tree in a
    # temp dir instead of reading the machine's scratch/deblibs.
    # On a fresh clone that dir does not exist, and these three
    # tests failed there (assertIsNotNone / KeyError) — the suite
    # must pass on a fresh checkout, not only on the author's
    # machine. The "absent" case is already covered by
    # test_deblibs_path_none_when_absent below.
    def _deblibs_tree(self, tmp, pkgs=None):
        base = Path(tmp) / "scratch" / "deblibs"
        for pkg in (reload_fort._DEBLIB_PKGS if pkgs is None else pkgs):
            (base / pkg / "usr" / "lib" / "x86_64-linux-gnu"
             ).mkdir(parents=True)
        return base

    def test_deblibs_path_includes_all_six_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._deblibs_tree(tmp)
            with mock.patch.object(reload_fort, "HARNESS", Path(tmp)):
                ld = reload_fort.deblibs_ld_library_path()
        self.assertIsNotNone(ld)
        for pkg in reload_fort._DEBLIB_PKGS:
            self.assertIn(pkg, ld)
        # libglu1-mesa is the one a hand-listed path once omitted.
        self.assertIn("libglu1-mesa", ld)

    def test_deblibs_path_none_when_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(reload_fort, "HARNESS",
                                   Path(tmp)):
                self.assertIsNone(reload_fort.deblibs_ld_library_path())

    def test_deblibs_path_partial_extraction(self):
        # Only dirs that exist are included, so a partial
        # extraction never breaks the launch with a dangling entry.
        with tempfile.TemporaryDirectory() as tmp:
            self._deblibs_tree(tmp, pkgs=("libsdl1.2debian",))
            with mock.patch.object(reload_fort, "HARNESS", Path(tmp)):
                ld = reload_fort.deblibs_ld_library_path()
        self.assertIsNotNone(ld)
        self.assertIn("libsdl1.2debian", ld)
        self.assertNotIn("libgl1", ld)

    def test_launch_env_sets_display_and_deblibs(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._deblibs_tree(tmp)
            with mock.patch.object(reload_fort, "HARNESS", Path(tmp)):
                env = reload_fort.launch_env()
        self.assertEqual(env["DISPLAY"], ":99")
        self.assertEqual(env["TERM"], "xterm")
        self.assertIn("libsdl1.2debian", env["LD_LIBRARY_PATH"])

    def test_launch_env_preserves_existing_ld_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._deblibs_tree(tmp)
            with mock.patch.dict(os.environ,
                                 {"LD_LIBRARY_PATH": "/opt/extra/lib"}):
                with mock.patch.object(reload_fort, "HARNESS",
                                       Path(tmp)):
                    env = reload_fort.launch_env()
        self.assertTrue(env["LD_LIBRARY_PATH"].endswith(
            ":/opt/extra/lib"))

    def test_launch_env_pins_x11_despite_wayland_display(self):
        # 2026-12-06: the systemd user units inherit the KDE Plasma
        # session, so a supervised DF gets WAYLAND_DISPLAY=wayland-1
        # and SDL2 picks the Wayland driver — no mapped X window,
        # df_window_id() None, appoint_noble 36/36 failed on live.
        # WAYLAND_DISPLAY alone reproduces the collapse on scratch;
        # SDL_VIDEODRIVER=x11 overrides it. The pin must be present
        # even when the parent env carries the Wayland trigger.
        with tempfile.TemporaryDirectory() as tmp:
            self._deblibs_tree(tmp)
            with mock.patch.dict(os.environ,
                                 {"WAYLAND_DISPLAY": "wayland-1"}):
                with mock.patch.object(reload_fort, "HARNESS",
                                       Path(tmp)):
                    env = reload_fort.launch_env()
        self.assertEqual(env["SDL_VIDEODRIVER"], "x11")

    def test_launch_env_respects_explicit_video_driver(self):
        # setdefault, not a forced set: a caller that chose a
        # driver explicitly keeps it.
        with tempfile.TemporaryDirectory() as tmp:
            self._deblibs_tree(tmp)
            with mock.patch.dict(os.environ,
                                 {"SDL_VIDEODRIVER": "dummy"}):
                with mock.patch.object(reload_fort, "HARNESS",
                                       Path(tmp)):
                    env = reload_fort.launch_env()
        self.assertEqual(env["SDL_VIDEODRIVER"], "dummy")


class TestExactSavePreflight(unittest.TestCase):
    """H3: the --exact pre-flight check — a save folder is only
    loadable when world.sav exists and is non-empty. The check
    reuses list_saves()'s existence test (a folder only appears
    there when world.sav is a file) plus the non-zero size test."""

    def _save_dir(self, tmp, folders):
        """folders: {name: size-or-None}; None means no world.sav
        in that folder."""
        save_dir = Path(tmp) / "save"
        for name, size in folders.items():
            d = save_dir / name
            d.mkdir(parents=True)
            if size is not None:
                (d / "world.sav").write_bytes(b"x" * size)
        return save_dir

    def test_missing_folder_is_not_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = self._save_dir(tmp, {})
            with mock.patch.object(reload_fort, "SAVE_DIR", save_dir):
                self.assertFalse(reload_fort.exact_save_ok(
                    "region2-00125-04-12"))

    def test_folder_without_world_sav_is_not_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = self._save_dir(
                tmp, {"region2-00125-04-12": None})
            with mock.patch.object(reload_fort, "SAVE_DIR", save_dir):
                self.assertFalse(reload_fort.exact_save_ok(
                    "region2-00125-04-12"))

    def test_zero_size_world_sav_is_not_ok(self):
        # A zero-byte world.sav is a destroyed save (2026-11-30:
        # DF died twice and destroyed world.sav both times), not a
        # loadable one.
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = self._save_dir(
                tmp, {"region2-00125-04-12": 0})
            with mock.patch.object(reload_fort, "SAVE_DIR", save_dir):
                self.assertFalse(reload_fort.exact_save_ok(
                    "region2-00125-04-12"))

    def test_nonempty_world_sav_is_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = self._save_dir(
                tmp, {"region2-00125-04-12": 1024})
            with mock.patch.object(reload_fort, "SAVE_DIR", save_dir):
                self.assertTrue(reload_fort.exact_save_ok(
                    "region2-00125-04-12"))


class TestPreflightMain(unittest.TestCase):
    """H3: main() refuses a missing --exact save with exit 2 before
    touching the running DF; a present save proceeds to the reload,
    and a non-exact load keeps its old behavior (no pre-flight)."""

    def _patches(self, tmp, folders):
        """Temp save dir + harness dir for the main() tests; returns
        (save_dir, harness)."""
        save_dir = Path(tmp) / "save"
        for name, size in folders.items():
            d = save_dir / name
            d.mkdir(parents=True)
            if size is not None:
                (d / "world.sav").write_bytes(b"x" * size)
        harness = Path(tmp) / "harness"
        (harness / "logs").mkdir(parents=True)
        df_dir = Path(tmp) / "df"
        df_dir.mkdir()
        (df_dir / "dfhack").write_text("#!/bin/sh\n")
        return save_dir, harness, df_dir

    def test_missing_exact_save_exits_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir, harness, df_dir = self._patches(tmp, {})
            argv = ["reload_fort.py", "region2-00125-04-12", "--exact"]
            with mock.patch.object(reload_fort, "SAVE_DIR", save_dir), \
                    mock.patch.object(reload_fort, "DF_DIR", df_dir), \
                    mock.patch.object(reload_fort, "HARNESS", harness), \
                    mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(reload_fort, "kill_df") as kill, \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(reload_fort.main(),
                                 reload_fort.EXIT_MISSING_SAVE)
                self.assertEqual(reload_fort.EXIT_MISSING_SAVE, 2)
            self.assertIn("region2-00125-04-12", out.getvalue())
            self.assertIn("no world.sav", out.getvalue())
            # The check runs before any kill: the running fort is
            # never touched for a save that does not exist.
            kill.assert_not_called()

    def test_present_exact_save_proceeds_past_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir, harness, df_dir = self._patches(
                tmp, {"region2-00125-04-12": 1024})
            argv = ["reload_fort.py", "region2-00125-04-12", "--exact"]
            with mock.patch.object(reload_fort, "SAVE_DIR", save_dir), \
                    mock.patch.object(reload_fort, "DF_DIR", df_dir), \
                    mock.patch.object(reload_fort, "HARNESS", harness), \
                    mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(
                        reload_fort, "preserve_crash_evidence"), \
                    mock.patch.object(reload_fort, "kill_df",
                                      return_value=[]) as kill, \
                    mock.patch.object(reload_fort.subprocess, "Popen"), \
                    mock.patch.object(
                        reload_fort, "wait_rpc",
                        side_effect=RuntimeError("PROBE-STOP")), \
                    contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "PROBE-STOP"):
                    reload_fort.main()
            # Reached the launch: the pre-flight let a present save
            # through exactly as before.
            kill.assert_called_once()

    def test_nonexact_load_has_no_preflight(self):
        # A bare region with no save at all must NOT exit 2: the
        # non-exact path keeps its existing behavior.
        with tempfile.TemporaryDirectory() as tmp:
            save_dir, harness, df_dir = self._patches(tmp, {})
            argv = ["reload_fort.py", "region2"]
            with mock.patch.object(reload_fort, "SAVE_DIR", save_dir), \
                    mock.patch.object(reload_fort, "DF_DIR", df_dir), \
                    mock.patch.object(reload_fort, "HARNESS", harness), \
                    mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(
                        reload_fort, "preserve_crash_evidence"), \
                    mock.patch.object(reload_fort, "kill_df",
                                      return_value=[]) as kill, \
                    mock.patch.object(reload_fort.subprocess, "Popen"), \
                    mock.patch.object(
                        reload_fort, "wait_rpc",
                        side_effect=RuntimeError("PROBE-STOP")), \
                    contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "PROBE-STOP"):
                    reload_fort.main()
            kill.assert_called_once()


class TestDfPortAndScratchStack(unittest.TestCase):
    """--df-port (audit #11 finding 2): wait_rpc hardcoded RPC
    5000, so a scratch reload could not use reload_fort.py at
    all. The port, DF dir, and display now thread through as
    one named stack; with no overrides every default is the
    live stack exactly as before (5000 / DF_DIR / :99)."""

    def test_wait_rpc_default_targets_5000(self):
        client = mock.Mock()
        with mock.patch.object(reload_fort, "DFHackClient",
                               return_value=client) as ctor:
            self.assertIs(reload_fort.wait_rpc(), client)
        ctor.assert_called_once_with("127.0.0.1", 5000, timeout=10.0)
        client.connect.assert_called_once_with()

    def test_wait_rpc_scratch_port(self):
        client = mock.Mock()
        with mock.patch.object(reload_fort, "DFHackClient",
                               return_value=client) as ctor:
            self.assertIs(
                reload_fort.wait_rpc(df_port=5024), client)
        ctor.assert_called_once_with("127.0.0.1", 5024, timeout=10.0)

    def test_wait_rpc_timeout_names_the_port(self):
        with self.assertRaisesRegex(
                RuntimeError, "RPC 5024 did not come up"):
            reload_fort.wait_rpc(timeout=0, df_port=5024)

    def test_launch_env_scratch_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(reload_fort, "HARNESS", Path(tmp)):
                env = reload_fort.launch_env(":125")
        self.assertEqual(env["DISPLAY"], ":125")

    def _stack(self, tmp):
        """A fake DF install: dfhack stub + one exact save."""
        df_dir = Path(tmp) / "df"
        save = df_dir / "data" / "save" / "region2-00125-04-01"
        save.mkdir(parents=True)
        (save / "world.sav").write_bytes(b"x" * 1024)
        (df_dir / "dfhack").write_text("#!/bin/sh\n")
        harness = Path(tmp) / "harness"
        harness.mkdir()
        return df_dir, harness

    def _run_main(self, argv, harness, df_dir=None):
        patches = [
            mock.patch.object(reload_fort, "HARNESS", harness),
            mock.patch.object(sys, "argv", argv),
            mock.patch.object(
                reload_fort, "preserve_crash_evidence"),
            mock.patch.object(reload_fort, "kill_df",
                              return_value=[]),
            mock.patch.object(reload_fort.subprocess, "Popen"),
            mock.patch.object(
                reload_fort, "wait_rpc",
                side_effect=RuntimeError("PROBE-STOP")),
        ]
        if df_dir is not None:
            patches.append(mock.patch.object(
                reload_fort, "DF_DIR", df_dir))
            patches.append(mock.patch.object(
                reload_fort, "SAVE_DIR",
                df_dir / "data" / "save"))
        mocks = {}
        with contextlib.ExitStack() as stack:
            for patcher in patches:
                entered = stack.enter_context(patcher)
                mocks[patcher.attribute] = entered
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(
                        RuntimeError, "PROBE-STOP"):
                    reload_fort.main()
        return mocks

    def test_main_defaults_are_the_live_stack(self):
        # No overrides: kill/launch DF_DIR on :99, wait on 5000.
        with tempfile.TemporaryDirectory() as tmp:
            df_dir, harness = self._stack(tmp)
            argv = ["reload_fort.py", "region2-00125-04-01",
                    "--exact"]
            mocks = self._run_main(argv, harness, df_dir=df_dir)
        mocks["kill_df"].assert_called_once_with(df_dir)
        mocks["wait_rpc"].assert_called_once_with(df_port=5000)
        popen = mocks["Popen"]
        self.assertEqual(popen.call_args.kwargs["cwd"], df_dir)
        self.assertEqual(
            popen.call_args.kwargs["env"]["DISPLAY"], ":99")

    def test_main_scratch_stack_threads_through(self):
        # --df-dir/--display/--df-port name one scratch stack:
        # saves resolve under it, only it is killed/launched,
        # and the RPC wait targets its port — never the live
        # install, :99, or 5000.
        with tempfile.TemporaryDirectory() as tmp:
            df_dir, harness = self._stack(tmp)
            argv = ["reload_fort.py", "region2-00125-04-01",
                    "--exact", "--df-dir", str(df_dir),
                    "--display", ":125", "--df-port", "5024"]
            mocks = self._run_main(argv, harness)
        resolved = df_dir.resolve()
        mocks["kill_df"].assert_called_once_with(resolved)
        mocks["preserve_crash_evidence"].assert_called_once_with(
            resolved)
        mocks["wait_rpc"].assert_called_once_with(df_port=5024)
        popen = mocks["Popen"]
        self.assertEqual(popen.call_args.kwargs["cwd"], resolved)
        self.assertEqual(
            popen.call_args.kwargs["env"]["DISPLAY"], ":125")

    def test_main_missing_dfhack_refuses_before_kill(self):
        with tempfile.TemporaryDirectory() as tmp:
            df_dir, harness = self._stack(tmp)
            (df_dir / "dfhack").unlink()
            argv = ["reload_fort.py", "region2-00125-04-01",
                    "--exact", "--df-dir", str(df_dir),
                    "--display", ":125", "--df-port", "5024"]
            with mock.patch.object(
                    reload_fort, "HARNESS", harness), \
                    mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(
                        reload_fort, "kill_df") as kill, \
                    contextlib.redirect_stdout(
                        io.StringIO()) as out:
                self.assertEqual(reload_fort.main(),
                                 reload_fort.EXIT_MISSING_DF)
            kill.assert_not_called()
            self.assertIn("no ./dfhack", out.getvalue())

    def test_malformed_port_and_display_rejected(self):
        for argv in (
                ["reload_fort.py", "--df-port", "0"],
                ["reload_fort.py", "--df-port", "65536"],
                ["reload_fort.py", "--df-port", "abc"],
                ["reload_fort.py", "--display", "125"],
                ["reload_fort.py", "--display", ":x"]):
            with self.subTest(argv=argv):
                with mock.patch.object(sys, "argv", argv), \
                        contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as ctx:
                        reload_fort.main()
                self.assertEqual(ctx.exception.code, 2)


class TestWaitTitle(unittest.TestCase):
    """wait_title: the intro movie must end before Space / load-save.

    Live 2026-12-02: a reload that sends Space ~5 s after RPC-up
    and loads ~2 s later collapses the SDL window to 10x10
    unmapped with no key masks; waiting for the title screen first
    leaves a 640x600 mapped window with the masks, and X keys then
    reach the game.
    """

    def _focuses(self, focuses):
        """A fake get_focus answering the given focus strings."""
        it = iter(focuses)

        def _fake(client, timeout=10.0):
            return {"ok": True, "focus": next(it)}

        return _fake

    def test_title_after_movie_returns_true(self):
        client = mock.Mock()
        with mock.patch("dfagent_harness.ui.get_focus",
                        self._focuses(["movieplayer", "movieplayer",
                                       "title"])):
            self.assertTrue(reload_fort.wait_title(
                client, timeout=5.0, interval=0.01))

    def test_already_on_title_returns_at_once(self):
        client = mock.Mock()
        fake = mock.Mock(return_value={"ok": True, "focus": "title"})
        with mock.patch("dfagent_harness.ui.get_focus", fake):
            self.assertTrue(reload_fort.wait_title(
                client, timeout=5.0, interval=0.01))
        fake.assert_called_once()

    def test_timeout_returns_false_and_proceeds(self):
        # The movie never ends (or the probe never reads "title"):
        # fail open, never wedge the reload.
        client = mock.Mock()
        with mock.patch("dfagent_harness.ui.get_focus",
                        self._focuses(["movieplayer"] * 100)), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(reload_fort.wait_title(
                client, timeout=0.05, interval=0.01))

    def test_probe_failures_are_retried_not_raised(self):
        # RPC hiccups and ok=False probes are "not yet", not fatal.
        client = mock.Mock()
        calls = {"n": 0}

        def _flaky(_client, timeout=10.0):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("RPC hiccup")
            if calls["n"] == 2:
                return {"ok": False, "focus": None}
            if calls["n"] == 3:
                return {"ok": True}
            return {"ok": True, "focus": "title"}

        with mock.patch("dfagent_harness.ui.get_focus", _flaky):
            self.assertTrue(reload_fort.wait_title(
                client, timeout=5.0, interval=0.01))
        self.assertEqual(calls["n"], 4)

    def test_non_title_focus_keeps_waiting(self):
        # A stable non-title focus (e.g. a menu) never counts.
        client = mock.Mock()
        with mock.patch("dfagent_harness.ui.get_focus",
                        self._focuses(["dwarfmode/Default"] * 100)), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(reload_fort.wait_title(
                client, timeout=0.05, interval=0.01))


class TestSendSpaceWaitsForTitle(unittest.TestCase):
    """send_space waits for the title screen before the keypress."""

    def test_waits_then_sends_down_and_up(self):
        client = mock.Mock()
        waited = []
        with mock.patch.object(reload_fort, "wait_title",
                               side_effect=lambda c: waited.append(c)
                               or True):
            reload_fort.send_space(client)
        self.assertEqual(waited, [client])
        self.assertEqual(client.call.call_count, 2)
        first, second = client.call.call_args_list
        # PassKeyboardEvent down (type 2, state 1) then up (3, 0),
        # Space (sym 32).
        self.assertEqual(first.args[0], "PassKeyboardEvent")
        self.assertEqual(first.args[1].type, 2)
        self.assertEqual(first.args[1].state, 1)
        self.assertEqual(first.args[1].sym, 32)
        self.assertEqual(second.args[1].type, 3)
        self.assertEqual(second.args[1].state, 0)

    def test_proceeds_when_title_wait_times_out(self):
        # Fail-open: a title wait that returns False must not stop
        # the Space from being sent.
        client = mock.Mock()
        with mock.patch.object(reload_fort, "wait_title",
                               return_value=False):
            reload_fort.send_space(client)
        self.assertEqual(client.call.call_count, 2)


class TestResolveSaveBackupStem(unittest.TestCase):
    """resolve_save: a >20-char save backs up under its first 20
    chars (S2 live shape), so the stem argument resolves to the
    newest dated backup; a contested stem resolves to nothing,
    never to another save's backup."""

    def _save_dir(self, tmp, folders):
        """folders: {name: size-or-None}; None means no world.sav
        in that folder."""
        save_dir = Path(tmp) / "save"
        for name, size in folders.items():
            d = save_dir / name
            d.mkdir(parents=True)
            if size is not None:
                (d / "world.sav").write_bytes(b"x" * size)
        return save_dir

    def _s2_folders(self):
        """Live S2 shape: base folder + six dated backups under
        the truncated stem gen2-region7-00332-0."""
        folders = {"gen2-region7-00332-01-15": 1024}
        for date in ("00332-04-27", "00332-08-01", "00332-11-21",
                     "00332-12-06", "00333-01-01", "00333-02-05"):
            folders[f"gen2-region7-00332-0-{date}"] = 1024
        return folders

    def _resolve(self, save_dir, region):
        with mock.patch.object(reload_fort, "SAVE_DIR", save_dir), \
                contextlib.redirect_stdout(io.StringIO()):
            return reload_fort.resolve_save(region)

    def test_s2_stem_arg_resolves_newest(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = self._save_dir(tmp, self._s2_folders())
            self.assertEqual(
                self._resolve(save_dir, "gen2-region7-00332-0"),
                "gen2-region7-00332-0-00333-02-05")

    def test_s2_full_name_arg_is_used_as_given(self):
        # A dated-looking name is taken literally (the pin
        # relies on --exact, not on this path).
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = self._save_dir(tmp, self._s2_folders())
            self.assertEqual(
                self._resolve(save_dir, "gen2-region7-00332-01-15"),
                "gen2-region7-00332-01-15")

    def test_short_save_still_resolves(self):
        # region2 shape, unchanged: the world-name argument
        # resolves to the newest dated backup, not the base.
        folders = {"region2": 1024,
                   "region2-00125-04-01": 1024,
                   "region2-00125-07-01": 1024}
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = self._save_dir(tmp, folders)
            self.assertEqual(self._resolve(save_dir, "region2"),
                             "region2-00125-07-01")

    def test_no_backups_returns_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = self._save_dir(
                tmp, {"gen2-region7-00332-01-15": 1024})
            self.assertEqual(
                self._resolve(save_dir, "gen2-region7-00332-0"),
                "gen2-region7-00332-0")

    def test_contested_stem_resolves_to_nothing(self):
        # A sibling save truncating to the same 20 chars: the
        # stem is ambiguous, so no dated backup is picked — the
        # argument comes back unresolved rather than pointing
        # at the sibling's backup.
        folders = self._s2_folders()
        folders["gen2-region7-00332-01-16"] = 1024
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = self._save_dir(tmp, folders)
            self.assertEqual(
                self._resolve(save_dir, "gen2-region7-00332-0"),
                "gen2-region7-00332-0")

    def test_restore_aside_does_not_contest_stem(self):
        # A previous restore's <save>-dead-<ts> aside folder
        # truncates to the same 20 chars, but it is this
        # save's own aside — the stem still resolves.
        folders = self._s2_folders()
        folders["gen2-region7-00332-01-15-dead-20261203-095945"] = None
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = self._save_dir(tmp, folders)
            aside = (save_dir / "gen2-region7-00332-01-15-dead-"
                     "20261203-095945")
            (aside / "world.dat").write_bytes(b"fallen-world")
            self.assertEqual(
                self._resolve(save_dir, "gen2-region7-00332-0"),
                "gen2-region7-00332-0-00333-02-05")


if __name__ == "__main__":
    unittest.main()
