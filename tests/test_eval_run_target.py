"""Offline tests for the eval target flags (eval-acceptance-live-url).

The runner must target the live S2 daemon by default (8766 + the
S2 state-dir token) and accept an explicit target via
--daemon-url / --token-path / --state-dir, so a run can be pointed
at a scratch daemon without touching live. Tested by loading
scripts/eval_run.py directly, the same pattern as
test_m1_driver_target.py. No game, no network.
"""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "eval_run",
    Path(__file__).resolve().parent.parent / "scripts" / "eval_run.py")
eval_run = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(eval_run)

LIVE_URL = "http://127.0.0.1:8766"
LIVE_TOKEN = (Path.home() / ".config"
              / "df-agent-harness-scratch-s2" / "token")
SCRATCH_URL = "http://127.0.0.1:8770"


def _resp(payload):
    m = mock.Mock()
    m.read.return_value = json.dumps(payload).encode()
    m.__enter__ = mock.Mock(return_value=m)
    m.__exit__ = mock.Mock(return_value=False)
    return m


class TestLiveDefaults(unittest.TestCase):
    def test_bare_defaults_are_the_live_s2_daemon(self):
        self.assertEqual(eval_run.DAEMON_URL, LIVE_URL)
        self.assertEqual(eval_run.TOKEN_FILE, LIVE_TOKEN)

    def test_resolve_target_bare_is_live(self):
        url, token = eval_run.resolve_target(SimpleNamespace())
        self.assertEqual(url, LIVE_URL)
        self.assertEqual(token, LIVE_TOKEN)


class TestResolveTarget(unittest.TestCase):
    def test_daemon_url_flag_wins(self):
        url, _ = eval_run.resolve_target(SimpleNamespace(
            daemon_url=SCRATCH_URL))
        self.assertEqual(url, SCRATCH_URL)

    def test_token_path_flag_wins(self):
        _, token = eval_run.resolve_target(SimpleNamespace(
            token_path="/tmp/scratch/token"))
        self.assertEqual(token, Path("/tmp/scratch/token"))

    def test_state_dir_derives_token(self):
        url, token = eval_run.resolve_target(SimpleNamespace(
            daemon_url=SCRATCH_URL,
            state_dir="/tmp/scratch-state"))
        self.assertEqual(url, SCRATCH_URL)
        self.assertEqual(token, Path("/tmp/scratch-state/token"))

    def test_token_path_beats_state_dir(self):
        _, token = eval_run.resolve_target(SimpleNamespace(
            token_path="/tmp/explicit/token",
            state_dir="/tmp/scratch-state"))
        self.assertEqual(token, Path("/tmp/explicit/token"))


class TestTargetThreading(unittest.TestCase):
    def test_wait_healthy_polls_the_flagged_url(self):
        seen = []

        def _open(url, timeout=None):
            seen.append(url)
            return _resp({"ok": True, "df_reachable": True})

        with mock.patch.object(eval_run.urllib.request, "urlopen",
                               side_effect=_open):
            self.assertTrue(eval_run._wait_daemon_healthy(
                SCRATCH_URL, timeout=30.0))
        self.assertEqual(seen, [SCRATCH_URL + "/v1/health"])

    def test_wait_healthy_defaults_to_live(self):
        seen = []

        def _open(url, timeout=None):
            seen.append(url)
            return _resp({"ok": True, "df_reachable": True})

        with mock.patch.object(eval_run.urllib.request, "urlopen",
                               side_effect=_open):
            self.assertTrue(eval_run._wait_daemon_healthy(
                timeout=30.0))
        self.assertEqual(seen, [LIVE_URL + "/v1/health"])

    def test_anchor_loaded_reads_the_flagged_snapshot(self):
        anchor_text = ("header: Erushtathtat, 125-04-01 "
                       "(tick 1000) paused: True focus: x\n"
                       "Population: 7 citizens (7 idle)\n")
        seen = []

        def _open(req, timeout=None):
            seen.append(req)
            return _resp({"text": anchor_text})

        with tempfile.TemporaryDirectory() as tmp:
            token_path = Path(tmp) / "token"
            token_path.write_text("scratch-token\n")
            with mock.patch.object(eval_run.urllib.request,
                                   "urlopen", side_effect=_open):
                self.assertTrue(eval_run._anchor_loaded(
                    SCRATCH_URL, token_path))
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].full_url,
                         SCRATCH_URL + "/v1/snapshot")
        self.assertEqual(seen[0].get_header("Authorization"),
                         "Bearer scratch-token")


class TestSubcommandFlags(unittest.TestCase):
    def _parse(self, argv):
        seen = {}

        def _capture(args):
            seen["args"] = args
            return 0

        with mock.patch.object(eval_run, "cmd_run",
                               side_effect=_capture), \
                mock.patch.object(eval_run, "cmd_baselines",
                                  side_effect=_capture):
            eval_run.main(argv)
        return seen["args"]

    def test_run_accepts_target_flags(self):
        args = self._parse(["run", "--tier", "day", "--model", "x",
                            "--allow-live", "--daemon-url", SCRATCH_URL,
                            "--state-dir", "/tmp/scratch-state"])
        self.assertEqual(args.daemon_url, SCRATCH_URL)
        self.assertEqual(args.state_dir, "/tmp/scratch-state")
        self.assertIsNone(args.token_path)

    def test_baselines_accepts_target_flags(self):
        args = self._parse(["baselines", "--kind", "noop",
                            "--allow-live", "--token-path",
                            "/tmp/explicit/token"])
        self.assertEqual(args.token_path, "/tmp/explicit/token")
        self.assertIsNone(args.daemon_url)
        self.assertIsNone(args.state_dir)


if __name__ == "__main__":
    unittest.main()


class TestScratchNeverTouchesLive(unittest.TestCase):
    """R2-6/R2-35: a scratch-targeted benchmark must never run the
    live supervisor reload (it restores into the main DF tree and
    restarts urist-df-main.service)."""

    def test_is_live_target_only_exact_live_pair(self):
        self.assertTrue(eval_run.is_live_target(
            LIVE_URL, eval_run.TOKEN_FILE))
        self.assertFalse(eval_run.is_live_target(
            SCRATCH_URL, eval_run.TOKEN_FILE))
        self.assertFalse(eval_run.is_live_target(
            LIVE_URL, Path("/tmp/scratch/token")))

    def test_prepare_anchor_scratch_verifies_only(self):
        with mock.patch.object(eval_run, "_reload_anchor") as reload_, \
                mock.patch.object(eval_run, "_wait_daemon_healthy",
                                  return_value=True), \
                mock.patch.object(eval_run, "_anchor_loaded",
                                  return_value=True):
            self.assertTrue(eval_run._prepare_anchor(
                SCRATCH_URL, Path("/tmp/scratch/token")))
        reload_.assert_not_called()

    def test_prepare_anchor_scratch_refuses_wrong_fort(self):
        with mock.patch.object(eval_run, "_reload_anchor") as reload_, \
                mock.patch.object(eval_run, "_wait_daemon_healthy",
                                  return_value=True), \
                mock.patch.object(eval_run, "_anchor_loaded",
                                  return_value=False):
            self.assertFalse(eval_run._prepare_anchor(
                SCRATCH_URL, Path("/tmp/scratch/token")))
        reload_.assert_not_called()

    def test_prepare_anchor_live_uses_supervisor(self):
        with mock.patch.object(eval_run, "_reload_anchor",
                               return_value=True) as reload_:
            self.assertTrue(eval_run._prepare_anchor(
                LIVE_URL, eval_run.TOKEN_FILE))
        reload_.assert_called_once()

    def test_reload_request_is_live_state_dir(self):
        self.assertEqual(
            eval_run.REQUEST_FILE,
            Path.home() / ".config" / "df-agent-harness-scratch-s2"
            / "reload-request")

    def test_store_events_derive_from_state_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(eval_run._resolve_store(None, tmp))
            self.assertIsNone(eval_run._resolve_events(None, tmp))
            Path(tmp, "events.jsonl").write_text("{}\n")
            self.assertEqual(eval_run._resolve_events(None, tmp),
                             str(Path(tmp) / "events.jsonl"))

    def test_baselines_tier_flag(self):
        seen = {}
        with mock.patch.object(
                eval_run, "cmd_baselines",
                side_effect=lambda a: seen.update(vars(a)) or 0):
            eval_run.main(["baselines", "--kind", "scripted",
                           "--tier", "season", "--allow-live"])
        self.assertEqual(seen["tier"], "season")
