"""Offline tests for the driver target flags (m1-driver-live-url).

The driver must target the live S2 daemon by default (8766 + the
S2 state-dir token) and accept an explicit target via
--daemon-url / --token-path / --state-dir, so a run can be pointed
at a scratch daemon without touching live. Tested by loading
scripts/m1_driver.py directly, the same pattern as
test_m1_driver_helpers.py. No game, no network.
"""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "m1_driver",
    Path(__file__).resolve().parent.parent / "scripts" / "m1_driver.py")
m1_driver = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(m1_driver)

LIVE_URL = "http://127.0.0.1:8766"
LIVE_TOKEN = (Path.home() / ".config"
              / "df-agent-harness-scratch-s2" / "token")


class TestLiveDefaults(unittest.TestCase):
    def test_bare_defaults_are_the_live_s2_daemon(self):
        self.assertEqual(m1_driver.DAEMON_URL, LIVE_URL)
        self.assertEqual(m1_driver.TOKEN_PATH, LIVE_TOKEN)

    def test_resolve_target_bare_is_live(self):
        url, token = m1_driver.resolve_target(SimpleNamespace())
        self.assertEqual(url, LIVE_URL)
        self.assertEqual(token, LIVE_TOKEN)


class TestResolveTarget(unittest.TestCase):
    def test_daemon_url_flag_wins(self):
        url, _ = m1_driver.resolve_target(SimpleNamespace(
            daemon_url="http://127.0.0.1:8780"))
        self.assertEqual(url, "http://127.0.0.1:8780")

    def test_token_path_flag_wins(self):
        _, token = m1_driver.resolve_target(SimpleNamespace(
            token_path="/tmp/scratch/token"))
        self.assertEqual(token, Path("/tmp/scratch/token"))

    def test_state_dir_derives_token(self):
        url, token = m1_driver.resolve_target(SimpleNamespace(
            daemon_url="http://127.0.0.1:8780",
            state_dir="/tmp/scratch-state"))
        self.assertEqual(url, "http://127.0.0.1:8780")
        self.assertEqual(token, Path("/tmp/scratch-state/token"))

    def test_token_path_beats_state_dir(self):
        _, token = m1_driver.resolve_target(SimpleNamespace(
            token_path="/tmp/explicit/token",
            state_dir="/tmp/scratch-state"))
        self.assertEqual(token, Path("/tmp/explicit/token"))


class TestResolveWorldDbPath(unittest.TestCase):
    def test_state_dir_derives_world_db(self):
        path = m1_driver.resolve_world_db_path(
            SimpleNamespace(state_dir="/tmp/scratch-state"))
        self.assertEqual(path, Path("/tmp/scratch-state/world.db"))

    def test_no_state_dir_uses_harness_default(self):
        with mock.patch(
                "dfagent_harness.store.default_world_db_path",
                return_value=Path("/tmp/default/world.db")) as fn:
            path = m1_driver.resolve_world_db_path(SimpleNamespace())
        self.assertEqual(path, Path("/tmp/default/world.db"))
        fn.assert_called_once_with()


class TestDaemonClientTarget(unittest.TestCase):
    def test_client_reads_token_from_given_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            token_path = Path(tmp) / "token"
            token_path.write_text("scratch-token-value\n")
            client = m1_driver.DaemonClient(
                base="http://127.0.0.1:8780", token_path=token_path)
            self.assertEqual(client.base, "http://127.0.0.1:8780")
            self.assertEqual(client.token, "scratch-token-value")

    def test_driver_wires_flags_to_client(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = SimpleNamespace(
                mock=True, model="x",
                out=str(Path(tmp) / "m1.jsonl"),
                days=1.0, window=150, max_ticks=0,
                noop=False, guidance_off=None,
                daemon_url="http://127.0.0.1:8780",
                state_dir=str(Path(tmp) / "scratch-state"))
            with mock.patch.object(
                    m1_driver, "DaemonClient") as cls:
                cls.return_value = mock.Mock()
                m1_driver.M1Driver(args)
            _, kwargs = cls.call_args
            self.assertEqual(kwargs["base"],
                             "http://127.0.0.1:8780")
            self.assertEqual(
                kwargs["token_path"],
                Path(tmp) / "scratch-state" / "token")


class TestActionPostTimeout(unittest.TestCase):
    """Action/task POSTs outlast the daemon's longest bounded wait.

    build_workshop completes a clothier in ~180 s wall live
    (13,767 ticks, 2026-12-06) and the daemon's wall backstop
    for a build is 600 s — but the driver posted actions with
    the 120 s default, so it logged ``action_error: timed out``
    at 120 s while the daemon completed the build at ~180 s,
    and the run log recorded a failed action for a succeeded
    build. do_action/run_task must use ACTION_POST_TIMEOUT_S
    (660 s: the 600 s backstop + 60 s margin); control POSTs
    (pause/resume, quicksave) and the exit path's pause keep
    the 120 s default.
    """

    def _client(self, tmp):
        token_path = Path(tmp) / "token"
        token_path.write_text("scratch-token-value\n")
        client = m1_driver.DaemonClient(
            base="http://127.0.0.1:8780", token_path=token_path)
        calls = []

        def _rec(method, path, body=None, timeout=120):
            calls.append((method, path, timeout))
            return {"ok": True}

        client._req = _rec
        return client, calls

    def test_timeout_outlasts_daemon_build_backstop(self):
        # Pin the grounding, not just the number: if the
        # daemon's backstop ever grows past this timeout, the
        # driver would time out on a completing build again.
        from dfagent_harness.actions import (
            DEFAULT_BUILD_WALL_BACKSTOP_S)
        self.assertEqual(m1_driver.ACTION_POST_TIMEOUT_S, 660)
        self.assertGreater(m1_driver.ACTION_POST_TIMEOUT_S,
                           DEFAULT_BUILD_WALL_BACKSTOP_S)
        self.assertEqual(DEFAULT_BUILD_WALL_BACKSTOP_S, 600.0)

    def test_do_action_uses_action_post_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            client, calls = self._client(tmp)
            client.do_action("build_workshop",
                             {"kind": "clothier", "pos": [100, 96, 65]})
            self.assertEqual(calls, [("POST", "/v1/actions/build_workshop",
                                      660)])

    def test_run_task_uses_action_post_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            client, calls = self._client(tmp)
            client.run_task("brew")
            self.assertEqual(calls, [("POST", "/v1/tasks/brew", 660)])

    def test_control_posts_keep_120s_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            client, calls = self._client(tmp)
            client.pause_daemon_loop()
            client.resume_daemon_loop()
            client.post("/v1/control/quicksave", {})
            self.assertEqual(calls, [
                ("POST", "/v1/control/daemon/pause", 120),
                ("POST", "/v1/control/daemon/resume", 120),
                ("POST", "/v1/control/quicksave", 120)])

    def test_set_paused_keeps_120s_default(self):
        # The exit path re-pauses the game and verifies it; a
        # wedged daemon must fail that fast, not hang 660 s.
        with tempfile.TemporaryDirectory() as tmp:
            client, calls = self._client(tmp)
            client.set_paused(True)
            self.assertEqual(calls, [("POST", "/v1/actions/pause",
                                      120)])


if __name__ == "__main__":
    unittest.main()
