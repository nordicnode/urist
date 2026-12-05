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
            return {"ok": True} if calls["n"] >= 3 else None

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


if __name__ == "__main__":
    unittest.main()
