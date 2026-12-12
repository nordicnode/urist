"""Offline tests for scripts/dfh.py's flag handling (H11).

The 2026-11-27 bug: _apply_flags mutated the loaded config with
the --no-auth / --allow-raw security flags, and both _cmd_start
and _cmd_daemon saved the config afterwards — so one debug start
with --no-auth persisted into ~/.config/df-agent-harness/config.json
forever, and every later start ran unauthenticated. The fix splits
persisted flags (ports) from runtime-only flags (no_auth,
allow_raw_actions): the security flags are applied AFTER save_config
and warn loudly when used.
"""

import argparse
import contextlib
import importlib.util
import inspect
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "dfh",
    Path(__file__).resolve().parent.parent / "scripts" / "dfh.py")
dfh = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dfh)


def _args(**kwargs):
    base = {"port": None, "df_port": None, "display": None,
            "state_dir": None, "no_auth": False, "allow_raw": False}
    base.update(kwargs)
    return argparse.Namespace(**base)


class TestResolveStateDir(unittest.TestCase):
    def test_malformed_values_raise(self):
        # Malformed-input table (repo rule): a state dir built
        # from garbage would silently read/write the wrong
        # config, token, and journal.
        for bad in (None, "", "   ", 123, 1.5, True, b"/tmp/x",
                    ["~/x"], {"dir": "x"}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    dfh._resolve_state_dir(bad)

    def test_tilde_expands(self):
        got = dfh._resolve_state_dir("~/.config/df-agent-harness")
        self.assertEqual(
            got, Path.home() / ".config" / "df-agent-harness")

    def test_relative_resolves_absolute(self):
        got = dfh._resolve_state_dir("rel/state")
        self.assertTrue(got.is_absolute())
        self.assertEqual(got, (Path.cwd() / "rel" / "state"))

    def test_state_dir_arg_wins_over_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(dfh._state_dir(_args(state_dir=tmp)),
                             Path(tmp).resolve())

    def test_no_state_dir_arg_uses_default(self):
        self.assertEqual(dfh._state_dir(_args()),
                         dfh.default_state_dir())
        self.assertEqual(dfh._state_dir(), dfh.default_state_dir())


class TestStateDirSpawn(unittest.TestCase):
    """_cmd_start must pass --state-dir to the daemon it spawns:
    without it the child falls back to the default state dir and
    overwrites the LIVE config.json with the scratch ports."""

    def test_start_spawns_child_with_state_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            spawned = {}

            class _Proc:
                pid = 1234

            def _popen(cmd, **kwargs):
                spawned["cmd"] = cmd
                return _Proc()

            with mock.patch.object(dfh.subprocess, "Popen",
                                   side_effect=_popen), \
                 mock.patch.object(dfh, "_wait_healthy",
                                   return_value=True), \
                 mock.patch.object(dfh, "_http_get",
                                   return_value=None), \
                 mock.patch.object(dfh, "load_or_create_token",
                                   return_value="tok"):
                rc = dfh._cmd_start(_args(
                    port=8766, df_port=5001,
                    state_dir=str(state_dir)))
            self.assertEqual(rc, 0)
            cmd = spawned["cmd"]
            self.assertIn("--state-dir", cmd)
            self.assertEqual(
                cmd[cmd.index("--state-dir") + 1],
                str(state_dir.resolve()))
            saved = json.loads(
                (state_dir / "config.json").read_text())
            self.assertEqual(saved["http_port"], 8766)
            self.assertEqual(saved["df_port"], 5001)

    def test_daemon_uses_given_state_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            seen = {}

            class _Daemon:
                def __init__(self, config, state_dir):
                    seen["state_dir"] = state_dir
                    self.token = None
                    self.server = None
                    self._stop = mock.Mock()

                def start(self):
                    pass

                def serve_forever(self):
                    pass

                def stop(self):
                    pass

            old_out, old_err = sys.stdout, sys.stderr
            try:
                with mock.patch.object(dfh, "Daemon", _Daemon), \
                     mock.patch.object(dfh.signal, "signal"):
                    rc = dfh._cmd_daemon(_args(
                        port=8766, df_port=5001,
                        state_dir=str(state_dir)))
            finally:
                sys.stdout, sys.stderr = old_out, old_err
            self.assertEqual(rc, 0)
            self.assertEqual(seen["state_dir"], state_dir.resolve())
            saved = json.loads(
                (state_dir / "config.json").read_text())
            self.assertEqual(saved["http_port"], 8766)

    def test_status_and_stop_accept_state_dir(self):
        # End-to-end argv parse: no daemon in the tmp dir, so
        # both report "not running" (exit 1) without side
        # effects — the point is the flag parses and routes.
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                dfh.main(["status", "--state-dir", tmp]), 1)
            self.assertEqual(
                dfh.main(["stop", "--state-dir", tmp]), 1)


class TestFlagSplit(unittest.TestCase):
    def test_persisted_flags_do_not_touch_security(self):
        config = dfh.DaemonConfig()
        dfh._apply_persisted_flags(
            _args(port=9999, df_port=5001, no_auth=True, allow_raw=True),
            config)
        self.assertEqual(config.http_port, 9999)
        self.assertEqual(config.df_port, 5001)
        self.assertFalse(config.no_auth)
        self.assertFalse(config.allow_raw_actions)

    def test_display_flag_persists(self):
        config = dfh.DaemonConfig()
        dfh._apply_persisted_flags(_args(display=":97"), config)
        self.assertEqual(config.display, ":97")

    def test_runtime_flags_apply_in_memory_only(self):
        config = dfh.DaemonConfig()
        dfh._apply_runtime_flags(_args(no_auth=True, allow_raw=True),
                                 config)
        self.assertTrue(config.no_auth)
        self.assertTrue(config.allow_raw_actions)

    def test_runtime_flags_warn(self):
        config = dfh.DaemonConfig()
        with mock.patch.object(sys, "stderr") as err:
            dfh._apply_runtime_flags(
                _args(no_auth=True, allow_raw=True), config)
        text = "".join(call.args[0] for call in err.write.call_args_list)
        self.assertIn("WARNING", text)
        self.assertIn("--no-auth", text)
        self.assertIn("--allow-raw", text)

    def test_runtime_flags_silent_when_unused(self):
        config = dfh.DaemonConfig()
        with mock.patch.object(sys, "stderr") as err:
            dfh._apply_runtime_flags(_args(), config)
        err.write.assert_not_called()

    def test_security_flags_never_reach_config_json(self):
        # The exact bug: save after applying --no-auth/--allow-raw.
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            config = dfh.load_config(state_dir)
            dfh._apply_persisted_flags(
                _args(port=9999, no_auth=True, allow_raw=True), config)
            dfh.save_config(state_dir, config)
            dfh._apply_runtime_flags(
                _args(no_auth=True, allow_raw=True), config)
            reloaded = dfh.load_config(state_dir)
            self.assertEqual(reloaded.http_port, 9999)
            self.assertFalse(reloaded.no_auth)
            self.assertFalse(reloaded.allow_raw_actions)
            # ... but the running config does have them.
            self.assertTrue(config.no_auth)
            self.assertTrue(config.allow_raw_actions)


class TestCmdStartOrdering(unittest.TestCase):
    """_cmd_start must save the config BEFORE applying the runtime
    flags, and must still pass them to the spawned daemon."""

    def test_start_saves_clean_config_but_spawns_insecure(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            spawned = {}

            class _Proc:
                pid = 1234

            def _popen(cmd, **kwargs):
                spawned["cmd"] = cmd
                return _Proc()

            with mock.patch.object(dfh, "_state_dir",
                                   return_value=state_dir), \
                 mock.patch.object(dfh.subprocess, "Popen",
                                   side_effect=_popen), \
                 mock.patch.object(dfh, "_wait_healthy",
                                   return_value=True), \
                 mock.patch.object(dfh, "_http_get",
                                   return_value=None), \
                 mock.patch.object(dfh, "load_or_create_token",
                                   return_value="tok"):
                rc = dfh._cmd_start(_args(port=9999, df_port=5001,
                                          no_auth=True, allow_raw=True))
            self.assertEqual(rc, 0)
            saved = json.loads(
                (state_dir / "config.json").read_text())
            self.assertEqual(saved["http_port"], 9999)
            self.assertEqual(saved["df_port"], 5001)
            self.assertFalse(saved["no_auth"])
            self.assertFalse(saved["allow_raw_actions"])
            self.assertIn("--no-auth", spawned["cmd"])
            self.assertIn("--allow-raw", spawned["cmd"])


    def test_start_forwards_display_to_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            spawned = {}

            class _Proc:
                pid = 1234

            def _popen(cmd, **kwargs):
                spawned["cmd"] = cmd
                return _Proc()

            with mock.patch.object(dfh, "_state_dir",
                                   return_value=state_dir), \
                 mock.patch.object(dfh.subprocess, "Popen",
                                   side_effect=_popen), \
                 mock.patch.object(dfh, "_wait_healthy",
                                   return_value=True), \
                 mock.patch.object(dfh, "_http_get",
                                   return_value=None), \
                 mock.patch.object(dfh, "load_or_create_token",
                                   return_value="tok"):
                rc = dfh._cmd_start(_args(display=":97"))
            self.assertEqual(rc, 0)
            saved = json.loads(
                (state_dir / "config.json").read_text())
            self.assertEqual(saved["display"], ":97")
            self.assertIn("--display", spawned["cmd"])
            self.assertIn(":97", spawned["cmd"])


class TestCmdDaemonOrdering(unittest.TestCase):
    """_cmd_daemon must save the config BEFORE applying the runtime
    flags, and must still hand them to the Daemon it builds."""

    def test_daemon_saves_clean_config_but_runs_insecure(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            seen = {}

            class _Daemon:
                def __init__(self, config, state_dir):
                    seen["config"] = config
                    self.token = None
                    self.server = None
                    self._stop = mock.Mock()

                def start(self):
                    pass

                def serve_forever(self):
                    pass

                def stop(self):
                    pass

            old_out, old_err = sys.stdout, sys.stderr
            try:
                with mock.patch.object(dfh, "_state_dir",
                                       return_value=state_dir), \
                     mock.patch.object(dfh, "Daemon", _Daemon), \
                     mock.patch.object(dfh.signal, "signal"):
                    rc = dfh._cmd_daemon(_args(port=9999, no_auth=True,
                                               allow_raw=True))
            finally:
                sys.stdout, sys.stderr = old_out, old_err
            self.assertEqual(rc, 0)
            saved = json.loads(
                (state_dir / "config.json").read_text())
            self.assertEqual(saved["http_port"], 9999)
            self.assertFalse(saved["no_auth"])
            self.assertFalse(saved["allow_raw_actions"])
            self.assertTrue(seen["config"].no_auth)
            self.assertTrue(seen["config"].allow_raw_actions)


class TestLoopPausedSurvivesStart(unittest.TestCase):
    """VG-28: an explicit loop_paused in config.json must
    survive a daemon start — including an edit that lands
    after dfh's first load, during the start checks. Startup
    used to save its stale in-memory copy over the file."""

    def _write_config(self, state_dir, loop_paused):
        (state_dir / "config.json").write_text(json.dumps(
            {"loop_paused": loop_paused, "display": ":98",
             "http_port": 18766, "df_port": 5001}))

    def test_start_preserves_loop_paused_true_and_false(self):
        for want in (True, False):
            with self.subTest(want=want):
                with tempfile.TemporaryDirectory() as tmp:
                    state_dir = Path(tmp)
                    self._write_config(state_dir, want)

                    class _Proc:
                        pid = 1234

                    with mock.patch.object(
                            dfh, "_state_dir",
                            return_value=state_dir), \
                         mock.patch.object(
                            dfh.subprocess, "Popen",
                            return_value=_Proc()), \
                         mock.patch.object(
                            dfh, "_wait_healthy",
                            return_value=True), \
                         mock.patch.object(
                            dfh, "_http_get", return_value=None), \
                         mock.patch.object(
                            dfh, "load_or_create_token",
                            return_value="tok"):
                        rc = dfh._cmd_start(_args())
                    self.assertEqual(rc, 0)
                    saved = json.loads(
                        (state_dir / "config.json").read_text())
                    self.assertIs(saved["loop_paused"], want)

    def test_start_edit_during_checks_survives(self):
        # The operator edit lands after _cmd_start's first
        # load, while the port check is in flight: the save
        # must reload, not clobber with the stale copy.
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            self._write_config(state_dir, False)

            def _edit_then_free(config):
                self._write_config(state_dir, True)
                return False

            class _Proc:
                pid = 1234

            with mock.patch.object(
                    dfh, "_state_dir", return_value=state_dir), \
                 mock.patch.object(
                    dfh, "_port_has_live_daemon",
                    side_effect=_edit_then_free), \
                 mock.patch.object(
                    dfh.subprocess, "Popen",
                    return_value=_Proc()), \
                 mock.patch.object(
                    dfh, "_wait_healthy", return_value=True), \
                 mock.patch.object(
                    dfh, "load_or_create_token",
                    return_value="tok"):
                rc = dfh._cmd_start(_args())
            self.assertEqual(rc, 0)
            saved = json.loads(
                (state_dir / "config.json").read_text())
            self.assertIs(saved["loop_paused"], True)

    def test_daemon_preserves_loop_paused(self):
        for want in (True, False):
            with self.subTest(want=want):
                with tempfile.TemporaryDirectory() as tmp:
                    state_dir = Path(tmp)
                    self._write_config(state_dir, want)
                    seen = {}

                    class _Daemon:
                        def __init__(self, config, state_dir):
                            seen["config"] = config
                            self.token = None
                            self.server = None
                            self._stop = mock.Mock()

                        def start(self):
                            pass

                        def serve_forever(self):
                            pass

                        def stop(self):
                            pass

                    old_out, old_err = sys.stdout, sys.stderr
                    try:
                        with mock.patch.object(
                                dfh, "_state_dir",
                                return_value=state_dir), \
                             mock.patch.object(
                                dfh, "Daemon", _Daemon), \
                             mock.patch.object(
                                dfh.signal, "signal"):
                            rc = dfh._cmd_daemon(_args())
                    finally:
                        sys.stdout, sys.stderr = old_out, old_err
                    self.assertEqual(rc, 0)
                    self.assertIs(
                        seen["config"].loop_paused, want)
                    saved = json.loads(
                        (state_dir / "config.json").read_text())
                    self.assertIs(saved["loop_paused"], want)


class TestWaitHealthyTimeout(unittest.TestCase):
    """H11-further-raise: _wait_healthy must wait 600 s, not
    240 s. H11's 240 s covered the design's backfill worst case
    (~3.5 min) but cold starts on a loaded machine regularly
    exceed it: measured spawn -> healthy 2026-12-03 is 214 s
    (H11 scratch, 1500 deaths), 224 s (11:56 unloaded, 2820
    deaths), ~239-270 s (15:09, 3053 deaths), ~262-270 s
    (17:47, 3137 deaths), ~325-330 s (18:53, 3224 deaths),
    458 s (20:18 H9 deploy, 3264 deaths, 3 DFs loaded) — 4 of
    6 cold starts past 240 s, warm starts 27-56 s. 600 s
    covers the observed max (458 s) with 142 s / 31% margin."""

    def test_default_timeout_is_600s(self):
        self.assertEqual(dfh.HEALTH_WAIT_TIMEOUT_S, 600.0)
        default = inspect.signature(
            dfh._wait_healthy).parameters["timeout"].default
        self.assertEqual(default, 600.0)

    def test_failing_daemon_still_reports_failure(self):
        # A genuinely-failing daemon still fails — the test uses
        # a short override, never the 600 s default, so the
        # suite does not wait 10 minutes.
        config = dfh.DaemonConfig()
        with mock.patch.object(dfh, "_http_get", return_value=None):
            t0 = time.monotonic()
            self.assertFalse(
                dfh._wait_healthy(config, None, timeout=0.2))
            self.assertLess(time.monotonic() - t0, 30)

    def test_healthy_before_timeout_returns_true(self):
        config = dfh.DaemonConfig()
        calls = {"n": 0}

        def _flaky(url, token, timeout=5.0):
            calls["n"] += 1
            return ({"ok": True, "daemon": "dfh/phase4"}
                        if calls["n"] >= 3 else None)

        with mock.patch.object(dfh, "_http_get", side_effect=_flaky):
            self.assertTrue(
                dfh._wait_healthy(config, None, timeout=30))
        self.assertEqual(calls["n"], 3)

    def test_start_failure_message_names_600s(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)

            class _Proc:
                pid = 1234

            err = io.StringIO()
            with mock.patch.object(dfh.subprocess, "Popen",
                                   return_value=_Proc()), \
                 mock.patch.object(dfh, "_wait_healthy",
                                   return_value=False), \
                 mock.patch.object(dfh, "_http_get",
                                   return_value=None), \
                 mock.patch.object(dfh, "load_or_create_token",
                                   return_value="tok"), \
                 contextlib.redirect_stderr(err):
                rc = dfh._cmd_start(_args(state_dir=str(state_dir)))
            self.assertEqual(rc, 1)
            self.assertIn("600s", err.getvalue())


class TestStopWaitTimeout(unittest.TestCase):
    """dfh stop wait raise: _cmd_stop must wait 180 s, not 75 s —
    the graceful stop runs a forced quicksave first plus a lock
    wait behind an in-flight tick, so a 75 s wait reported failure
    on a healthy stop. Grounding (coordinator log + H11 track):
    scratch graceful stop ~85 s (past the old 75 s wait); live
    supervised stops 53-77 s after the probe-guard fix, ~130 s
    before it (unverified save burning the full 90 s poll).
    180 s covers the observed worst case (~130 s) with margin and
    matches the systemd TimeoutStopSec=180 that bounds the
    daemon's graceful stop."""

    def test_default_timeout_is_180s(self):
        self.assertEqual(dfh.STOP_WAIT_TIMEOUT_S, 180.0)
        default = inspect.signature(
            dfh._cmd_stop).parameters["timeout"].default
        self.assertEqual(default, 180.0)

    def test_failing_daemon_still_reports_failure(self):
        # A genuinely-failing daemon still fails — the test uses
        # a short override, never the 180 s default, so the
        # suite does not wait 3 minutes.
        with tempfile.TemporaryDirectory() as tmp:
            def _never_dies(pid, sig):
                return None

            err = io.StringIO()
            with mock.patch.object(dfh, "_read_pid",
                                   return_value=424242), \
                 mock.patch.object(dfh.os, "kill",
                                   side_effect=_never_dies), \
                 contextlib.redirect_stderr(err):
                t0 = time.monotonic()
                rc = dfh._cmd_stop(_args(state_dir=str(tmp)),
                                   timeout=0.2)
                self.assertLess(time.monotonic() - t0, 30)
            self.assertEqual(rc, 1)

    def test_stopped_before_timeout_returns_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "daemon.pid").write_text("424242")

            def _dies_at_once(pid, sig):
                if sig == dfh.signal.SIGTERM:
                    return None
                raise ProcessLookupError

            out = io.StringIO()
            with mock.patch.object(dfh, "_read_pid",
                                   return_value=424242), \
                 mock.patch.object(dfh.os, "kill",
                                   side_effect=_dies_at_once), \
                 contextlib.redirect_stdout(out):
                rc = dfh._cmd_stop(_args(state_dir=str(tmp)))
            self.assertEqual(rc, 0)
            self.assertIn("stopped", out.getvalue())
            self.assertFalse((state_dir / "daemon.pid").exists())

    def test_stop_failure_message_names_180s(self):
        with tempfile.TemporaryDirectory() as tmp:
            err = io.StringIO()
            with mock.patch.object(dfh, "_read_pid",
                                   return_value=424242), \
                 mock.patch.object(dfh.os, "kill",
                                   return_value=None), \
                 contextlib.redirect_stderr(err):
                rc = dfh._cmd_stop(_args(state_dir=str(tmp)),
                                   timeout=0.2)
            self.assertEqual(rc, 1)
            self.assertIn("180s", err.getvalue())



class TestStalePid(unittest.TestCase):
    """daemon-startup-zombie-stale-pid: a failed daemon start
    must not leave a zombie + stale daemon.pid behind, and
    dfh must never trust a pid file over the live process.

    Pinned 2026-12-05 (pre-fix repro, modes A+B): a daemon
    child that crashed at startup (no display -> ValueError;
    DF down -> TransportError) became a zombie ``[python]
    <defunct>`` (state Z) parented to the still-waiting ``dfh
    start``; ``os.kill(pid, 0)`` succeeds for a zombie, so a
    second start refused ("already running"), status reported
    running:true with health:null, stop SIGTERMed the zombie
    and burned its 180 s wait, and the pid file still held the
    dead pid after the first start exited (zombie reaped by
    init). The fix: _pid_alive rejects zombies via /proc,
    _pid_is_dfh_daemon rejects pid reuse via the cmdline,
    _read_pid removes a stale file, and _wait_healthy fails
    fast (reaping the child) when the spawned daemon exits.
    """

    def _dead_pid(self):
        # A pid whose process has exited AND been reaped.
        proc = subprocess.Popen(
            [sys.executable, "-c", "pass"])
        pid = proc.pid
        proc.wait()
        return pid

    def _zombie_pid(self):
        # A pid whose process has exited but NOT been reaped:
        # the return value is the Popen object (the caller
        # must reap it with .wait() when done).
        proc = subprocess.Popen(
            [sys.executable, "-c", "pass"])
        for _ in range(50):
            if dfh._proc_stat_state(proc.pid) == "Z":
                return proc
            time.sleep(0.1)
        proc.wait()
        self.fail("child did not become a zombie")

    def _fake_daemon_proc(self, tmp, state_dir=None, extra=()):
        # A live process whose cmdline looks exactly like a
        # dfh daemon child: [python, <tmp>/dfh.py, daemon,
        # --state-dir <state_dir>]. The caller must terminate
        # + wait it when done.
        fake = Path(tmp) / "dfh.py"
        fake.write_text("import time\n"
                        "time.sleep(30)\n")
        proc = subprocess.Popen(
            [sys.executable, str(fake), "daemon",
             "--state-dir", str(state_dir or tmp), *extra])
        return proc

    def test_read_pid_dead_pid_removes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "daemon.pid").write_text(
                str(self._dead_pid()))
            self.assertIsNone(dfh._read_pid(state_dir))
            self.assertFalse((state_dir / "daemon.pid").exists())

    def test_read_pid_zombie_removes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            proc = self._zombie_pid()
            try:
                self.assertFalse(dfh._pid_alive(proc.pid))
                (state_dir / "daemon.pid").write_text(str(proc.pid))
                self.assertIsNone(dfh._read_pid(state_dir))
                self.assertFalse(
                    (state_dir / "daemon.pid").exists())
            finally:
                proc.wait()

    def test_read_pid_wrong_process_removes_file(self):
        # This test runner's own pid: alive, but its cmdline
        # is pytest, not a dfh daemon — pid reuse must not
        # block a start.
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "daemon.pid").write_text(str(os.getpid()))
            self.assertTrue(dfh._pid_alive(os.getpid()))
            self.assertIsNone(dfh._read_pid(state_dir))
            self.assertFalse((state_dir / "daemon.pid").exists())

    def test_read_pid_unparseable_removes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "daemon.pid").write_text("not-a-pid\n")
            self.assertIsNone(dfh._read_pid(state_dir))
            self.assertFalse((state_dir / "daemon.pid").exists())

    def test_read_pid_live_daemon_keeps_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            proc = self._fake_daemon_proc(tmp)
            try:
                (state_dir / "daemon.pid").write_text(str(proc.pid))
                self.assertEqual(dfh._read_pid(state_dir), proc.pid)
                self.assertTrue(
                    (state_dir / "daemon.pid").exists())
            finally:
                proc.terminate()
                proc.wait()

    def test_start_with_stale_pid_file_starts_anyway(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "daemon.pid").write_text(
                str(self._dead_pid()))

            class _Proc:
                pid = 1234

            with mock.patch.object(dfh.subprocess, "Popen",
                                   return_value=_Proc()), \
                 mock.patch.object(dfh, "_wait_healthy",
                                   return_value=True), \
                 mock.patch.object(dfh, "_http_get",
                                   return_value=None), \
                 mock.patch.object(dfh, "load_or_create_token",
                                   return_value="tok"):
                rc = dfh._cmd_start(_args(state_dir=str(state_dir)))
            self.assertEqual(rc, 0)
            # The stale pid is gone; the new child's pid is in.
            self.assertEqual(
                (state_dir / "daemon.pid").read_text(), "1234")

    def test_start_child_exit_removes_pid_and_fails_fast(self):
        # The crashed-daemon path: the child exits during the
        # health wait, so start must fail at once (not after
        # 600 s) with no pid file left behind.
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)

            class _Proc:
                pid = 1234

                def poll(self):
                    return 1

            err = io.StringIO()
            t0 = time.monotonic()
            with mock.patch.object(dfh.subprocess, "Popen",
                                   return_value=_Proc()), \
                 mock.patch.object(dfh, "_http_get",
                                   return_value=None), \
                 mock.patch.object(dfh, "load_or_create_token",
                                   return_value="tok"), \
                 contextlib.redirect_stderr(err):
                rc = dfh._cmd_start(_args(state_dir=str(state_dir)))
            self.assertLess(time.monotonic() - t0, 10)
            self.assertEqual(rc, 1)
            self.assertIn("exit code 1", err.getvalue())
            self.assertFalse((state_dir / "daemon.pid").exists())

    def test_start_refuses_when_port_already_answers_health(self):
        # Port-bound mode: without this, start spawned a child
        # that died at bind AFTER start had already reported
        # "healthy" from the other daemon's endpoint, leaving
        # a stale pid file behind. The preflight refuses before
        # spawning (no child, no pid file, no config rewrite).
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            err = io.StringIO()
            with mock.patch.object(
                    dfh, "_http_get",
                    return_value={"daemon": "dfh/phase4",
                                  "ok": True}), \
                 mock.patch.object(
                    dfh.subprocess, "Popen",
                    side_effect=AssertionError("must not spawn")), \
                 contextlib.redirect_stderr(err):
                rc = dfh._cmd_start(_args(state_dir=str(state_dir)))
            self.assertEqual(rc, 1)
            self.assertIn("already answers", err.getvalue())
            self.assertFalse((state_dir / "daemon.pid").exists())
            self.assertFalse((state_dir / "config.json").exists())

    def test_start_proceeds_when_port_answers_non_daemon(self):
        # The shape check: a non-daemon HTTP server answering
        # on the port must not block a start (the child then
        # fails at bind and the health wait — which only
        # accepts the real daemon shape — reports the exit;
        # see TestStartupZombieResidual).
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)

            class _Proc:
                pid = 1234

            with mock.patch.object(dfh.subprocess, "Popen",
                                   return_value=_Proc()), \
                 mock.patch.object(dfh, "_wait_healthy",
                                   return_value=True), \
                 mock.patch.object(dfh, "_http_get",
                                   return_value={"ok": True}), \
                 mock.patch.object(dfh, "load_or_create_token",
                                   return_value="tok"):
                rc = dfh._cmd_start(_args(state_dir=str(state_dir)))
            self.assertEqual(rc, 0)
            self.assertEqual(
                (state_dir / "daemon.pid").read_text(), "1234")


    def test_wait_healthy_returns_fast_when_proc_exits(self):
        config = dfh.DaemonConfig()

        class _Proc:
            def poll(self):
                return 1

        with mock.patch.object(dfh, "_http_get",
                               return_value=None):
            t0 = time.monotonic()
            self.assertFalse(
                dfh._wait_healthy(config, None, timeout=600,
                                  proc=_Proc()))
            self.assertLess(time.monotonic() - t0, 10)

    def test_stop_on_stale_pid_reports_not_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "daemon.pid").write_text(
                str(self._dead_pid()))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = dfh._cmd_stop(_args(state_dir=str(tmp)))
            self.assertEqual(rc, 1)
            self.assertIn("no daemon running", out.getvalue())
            self.assertIn("stale pid file removed", out.getvalue())
            self.assertFalse((state_dir / "daemon.pid").exists())

    def test_status_on_stale_pid_reports_not_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "daemon.pid").write_text(
                str(self._dead_pid()))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = dfh._cmd_status(_args(state_dir=str(tmp)))
            self.assertEqual(rc, 1)
            report = json.loads(out.getvalue())
            self.assertIsNone(report["daemon_pid"])
            self.assertFalse(report["running"])
            self.assertIsNone(report["health"])
            self.assertFalse((state_dir / "daemon.pid").exists())

    def test_stop_reports_stopped_when_daemon_goes_zombie(self):
        # The stop-wait loop used raw kill(pid, 0), which
        # succeeds for a zombie: stop burned its whole wait on
        # a daemon that had already died. A sleeping process
        # SIGTERMed by _cmd_stop dies and goes zombie (its
        # parent, this test process, has not reaped it); stop
        # must report "stopped" at once.
        proc = subprocess.Popen(["sleep", "30"])
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with mock.patch.object(dfh, "_read_pid",
                                       return_value=proc.pid):
                    out = io.StringIO()
                    t0 = time.monotonic()
                    with contextlib.redirect_stdout(out):
                        rc = dfh._cmd_stop(
                            _args(state_dir=str(tmp)), timeout=30)
                    self.assertLess(time.monotonic() - t0, 10)
                self.assertEqual(rc, 0)
                self.assertIn("stopped", out.getvalue())
        finally:
            proc.wait()


class TestStartupZombieResidual(unittest.TestCase):
    """daemon-startup-zombie residual holes, pinned live
    2026-12-08 on scratch :124/RPC 5023/HTTP 8799 (the Dec-5
    stale-pid fix was already in main):

    A. A non-daemon HTTP squatter on the HTTP port answering
       {"ok": true} made `dfh start` report "healthy" in
       0.7 s while its own child died at bind (Errno 98),
       leaving daemon.pid naming the dead child. The health
       wait accepted any JSON and checked health before the
       child. Fix: only the real health shape counts, and
       the child is polled first.
    B. A pid file naming ANOTHER state dir's healthy daemon
       was trusted: `dfh stop` on the wrong state dir
       SIGTERMed that healthy daemon (70 s graceful stop)
       and left its own state dir's pid file stale. Fix:
       the cmdline --state-dir must resolve to this state
       dir, else the pid file is stale.
    C. A foreground daemon failing at startup left its pid
       file behind when the dfh start parent was no longer
       waiting. Fix: the daemon removes its own pid file
       (only its own) on startup failure and on exit.
    """

    def _fake_daemon_proc(self, tmp, state_dir):
        fake = Path(tmp) / "dfh.py"
        fake.write_text("import time\ntime.sleep(30)\n")
        return subprocess.Popen(
            [sys.executable, str(fake), "daemon",
             "--state-dir", str(state_dir)])

    def test_read_pid_other_state_dir_daemon_is_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            mine = Path(tmp) / "mine"
            other = Path(tmp) / "other"
            mine.mkdir()
            other.mkdir()
            proc = self._fake_daemon_proc(tmp, other)
            try:
                (mine / "daemon.pid").write_text(str(proc.pid))
                self.assertIsNone(dfh._read_pid(mine))
                self.assertFalse((mine / "daemon.pid").exists())
                # The other daemon is untouched and still
                # counts for ITS state dir.
                self.assertTrue(dfh._pid_alive(proc.pid))
                (other / "daemon.pid").write_text(str(proc.pid))
                self.assertEqual(dfh._read_pid(other), proc.pid)
            finally:
                proc.terminate()
                proc.wait()

    def test_stop_other_state_dir_never_kills_healthy(self):
        with tempfile.TemporaryDirectory() as tmp:
            mine = Path(tmp) / "mine"
            other = Path(tmp) / "other"
            mine.mkdir()
            other.mkdir()
            proc = self._fake_daemon_proc(tmp, other)
            try:
                (mine / "daemon.pid").write_text(str(proc.pid))
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = dfh._cmd_stop(_args(state_dir=str(mine)))
                self.assertEqual(rc, 1)
                self.assertIn("no daemon running", out.getvalue())
                self.assertTrue(dfh._pid_alive(proc.pid))
            finally:
                proc.terminate()
                proc.wait()

    def test_cmdline_state_dir_forms(self):
        pid = os.getpid()
        self.assertEqual(
            dfh._cmdline_state_dir(
                pid, ["dfh.py", "daemon", "--state-dir=/a/b"]),
            Path("/a/b").resolve())
        self.assertEqual(
            dfh._cmdline_state_dir(
                pid, ["dfh.py", "daemon", "--state-dir", "/a",
                      "--state-dir", "/b"]),
            Path("/b").resolve())
        self.assertEqual(
            dfh._cmdline_state_dir(pid, ["dfh.py", "daemon"]),
            dfh.default_state_dir().resolve())

    def test_is_daemon_health_table(self):
        for bad in (None, [], "ok", 1, {}, {"ok": True},
                    {"daemon": "dfh/phase4"},
                    {"ok": 1, "daemon": "dfh/phase4"},
                    {"ok": True, "daemon": "other"}):
            with self.subTest(bad=bad):
                self.assertFalse(dfh._is_daemon_health(bad))
        self.assertTrue(dfh._is_daemon_health(
            {"ok": True, "daemon": "dfh/phase4",
             "df_reachable": True}))

    def test_wait_healthy_squatter_json_never_healthy(self):
        config = dfh.DaemonConfig()

        class _Proc:
            def poll(self):
                return 1

        with mock.patch.object(dfh, "_http_get",
                               return_value={"ok": True}):
            t0 = time.monotonic()
            self.assertFalse(dfh._wait_healthy(
                config, None, timeout=600, proc=_Proc()))
            self.assertLess(time.monotonic() - t0, 10)
            # Even with no child to poll, squatter JSON is
            # not health: the wait times out.
            self.assertFalse(dfh._wait_healthy(
                config, None, timeout=0.2))

    def test_wait_healthy_dead_child_beats_daemon_health(self):
        # Health answering from SOME daemon while our child
        # already exited is failure, not success.
        config = dfh.DaemonConfig()

        class _Proc:
            def poll(self):
                return 1

        with mock.patch.object(
                dfh, "_http_get",
                return_value={"ok": True,
                              "daemon": "dfh/phase4"}):
            self.assertFalse(dfh._wait_healthy(
                config, None, timeout=600, proc=_Proc()))

    def test_remove_own_pid_file_only_own(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            pf = state_dir / "daemon.pid"
            pf.write_text(str(os.getpid()))
            dfh._remove_own_pid_file(state_dir)
            self.assertFalse(pf.exists())
            pf.write_text("424242")
            dfh._remove_own_pid_file(state_dir)
            self.assertTrue(pf.exists())
            pf.write_text("garbage")
            dfh._remove_own_pid_file(state_dir)
            self.assertTrue(pf.exists())

    def test_cmd_daemon_start_failure_removes_own_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "daemon.pid").write_text(
                str(os.getpid()))

            class _Daemon:
                def __init__(self, config, state_dir):
                    self.token = None
                    self.server = None
                    self._stop = mock.Mock()

                def start(self):
                    raise OSError(98, "Address already in use")

            old_out, old_err = sys.stdout, sys.stderr
            try:
                with mock.patch.object(dfh, "Daemon", _Daemon), \
                     mock.patch.object(dfh.signal, "signal"):
                    rc = dfh._cmd_daemon(
                        _args(state_dir=str(state_dir)))
            finally:
                sys.stdout, sys.stderr = old_out, old_err
            self.assertEqual(rc, 1)
            self.assertFalse((state_dir / "daemon.pid").exists())

    def test_start_ctrl_c_leaves_daemon_and_pid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)

            class _Proc:
                pid = 1234

            err = io.StringIO()
            with mock.patch.object(dfh.subprocess, "Popen",
                                   return_value=_Proc()), \
                 mock.patch.object(
                     dfh, "_wait_healthy",
                     side_effect=KeyboardInterrupt), \
                 mock.patch.object(dfh, "_http_get",
                                   return_value=None), \
                 mock.patch.object(dfh, "load_or_create_token",
                                   return_value="tok"), \
                 contextlib.redirect_stderr(err):
                rc = dfh._cmd_start(_args(state_dir=str(state_dir)))
            self.assertEqual(rc, 1)
            self.assertIn("still starting", err.getvalue())
            self.assertEqual(
                (state_dir / "daemon.pid").read_text(), "1234")

    def test_stop_permission_denied_reports_not_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "daemon.pid").write_text("424242")
            err = io.StringIO()
            with mock.patch.object(dfh, "_read_pid",
                                   return_value=424242), \
                 mock.patch.object(dfh.os, "kill",
                                   side_effect=PermissionError), \
                 contextlib.redirect_stderr(err):
                rc = dfh._cmd_stop(_args(state_dir=str(state_dir)))
            self.assertEqual(rc, 1)
            self.assertIn("permission denied", err.getvalue())
            self.assertTrue((state_dir / "daemon.pid").exists())


class TestStatusHealthIdentity(unittest.TestCase):
    """dfh-status-health: status relayed whatever answered the
    configured port — a second state dir on the same port
    showed running:false beside the first daemon's
    health.ok:true (reproduced live 2026-12-08, scratch
    :124/RPC 5023/HTTP 8799). Health only reports ok for
    this state dir's own daemon (shape + pid/state_dir
    identity); foreign/squatter answers report ok:false."""

    def _own_health(self, state_dir, pid=4242):
        return {"ok": True, "daemon": "dfh/phase4", "pid": pid,
                "state_dir": str(state_dir), "df_reachable": True}

    def _status(self, tmp, pid, health_resp):
        def fake_get(url, token, timeout=5.0):
            if url.endswith("/v1/health"):
                return health_resp
            return {"poll_count": 7}
        out = io.StringIO()
        with mock.patch.object(dfh, "_read_pid", return_value=pid), \
             mock.patch.object(dfh, "_http_get",
                               side_effect=fake_get), \
             contextlib.redirect_stdout(out):
            rc = dfh._cmd_status(_args(state_dir=str(tmp)))
        return rc, json.loads(out.getvalue())

    def test_status_own_daemon_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, report = self._status(
                tmp, 4242, self._own_health(Path(tmp).resolve()))
            self.assertEqual(rc, 0)
            self.assertTrue(report["running"])
            self.assertTrue(report["health"]["ok"])
            self.assertEqual(report["control"], {"poll_count": 7})

    def test_status_foreign_daemon_not_ok(self):
        # The reproduced bug: SD2, no daemon of its own, same
        # port as SD1's healthy daemon.
        with tempfile.TemporaryDirectory() as tmp:
            foreign = self._own_health(Path(tmp) / "other-state")
            rc, report = self._status(tmp, None, foreign)
            self.assertEqual(rc, 1)
            self.assertFalse(report["running"])
            self.assertFalse(report["health"]["ok"])
            self.assertTrue(report["health"]["foreign_daemon"])
            self.assertIn("different state dir",
                          report["health"]["error"])
            self.assertIsNone(report["control"])

    def test_status_pid_mismatch_not_ok(self):
        # Own state dir's daemon running, but the configured
        # port answers from a different pid (stale config).
        with tempfile.TemporaryDirectory() as tmp:
            resp = self._own_health(Path(tmp).resolve(), pid=9999)
            rc, report = self._status(tmp, 4242, resp)
            self.assertEqual(rc, 1)
            self.assertTrue(report["running"])
            self.assertFalse(report["health"]["ok"])
            self.assertTrue(report["health"]["foreign_daemon"])
            self.assertIsNone(report["control"])

    def test_status_no_pid_file_own_state_dir_health_ok(self):
        # Daemon answering for this state dir but no pid file
        # (e.g. systemd-started): health is honestly ok,
        # running/rc still say the pid file is missing.
        with tempfile.TemporaryDirectory() as tmp:
            rc, report = self._status(
                tmp, None, self._own_health(Path(tmp).resolve()))
            self.assertEqual(rc, 1)
            self.assertFalse(report["running"])
            self.assertTrue(report["health"]["ok"])
            self.assertEqual(report["control"], {"poll_count": 7})

    def test_status_squatter_not_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, report = self._status(tmp, 4242, {"ok": True})
            self.assertEqual(rc, 1)
            self.assertFalse(report["health"]["ok"])
            self.assertFalse(report["health"]["foreign_daemon"])
            self.assertEqual(report["health"]["response"],
                             {"ok": True})
            self.assertIsNone(report["control"])

    def test_status_nothing_answering(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, report = self._status(tmp, 4242, None)
            self.assertEqual(rc, 1)
            self.assertIsNone(report["health"])
            self.assertIsNone(report["control"])

    def test_classify_malformed_identity_table(self):
        # Untrusted HTTP JSON: every malformed identity is
        # foreign, never ok, never a crash.
        state_dir = Path("/tmp/some-state").resolve()
        base = self._own_health(state_dir)
        bads = [
            {**base, "pid": "4242"},
            {**base, "pid": True},
            {**base, "pid": None},
            {k: v for k, v in base.items() if k != "pid"},
            {**base, "state_dir": None},
            {**base, "state_dir": ""},
            {**base, "state_dir": 123},
            {**base, "state_dir": [str(state_dir)]},
            {**base, "state_dir": "/tmp/x\x00y"},
            {k: v for k, v in base.items() if k != "state_dir"},
            # Pre-identity daemon shape (old code): ownership
            # unprovable, so not ok.
            {"ok": True, "daemon": "dfh/phase4",
             "df_reachable": True},
            [], "ok", 1,
        ]
        for bad in bads:
            with self.subTest(bad=bad):
                health, is_own = dfh._classify_status_health(
                    bad, 4242, state_dir)
                self.assertFalse(is_own)
                self.assertFalse(health["ok"])


if __name__ == "__main__":
    unittest.main()
