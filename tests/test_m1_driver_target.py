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


if __name__ == "__main__":
    unittest.main()
