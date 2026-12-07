"""Offline tests for scripts/scratch_daemon.py (LP-26 Udibendok
proof vehicle: the second daemon instance).

Every guard is load-bearing: a scratch start that lands on the
live state dir, the live ports, or the main DF tree would
overwrite the live config/journal or drive the live fort. All
tests run offline in tmp dirs — no daemon, no DF, no network
beyond a loopback socket for the RPC preflight.
"""

import importlib.util
import json
import os
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "scratch_daemon",
    Path(__file__).resolve().parent.parent / "scripts"
    / "scratch_daemon.py")
sd = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sd)


class _DfhStub:
    """Stand-in for scripts/dfh.py's default_state_dir."""

    def __init__(self, live_state_dir):
        self._live = Path(live_state_dir)

    def default_state_dir(self):
        return self._live


def _good_setup(tmp: Path):
    """A scratch setup that must validate: its own state dir,
    a df dir with region5 present, scratch ports."""
    state_dir = tmp / "state"
    df_dir = tmp / "df"
    (df_dir / "data" / "save" / "region5").mkdir(parents=True)
    live = tmp / "live-state"
    return state_dir, df_dir, _DfhStub(live)


class TestScratchConfig(unittest.TestCase):
    def test_config_contents(self):
        cfg = sd.scratch_config("/some/df", sd.DEFAULT_HTTP_PORT, 5001, ":98")
        self.assertEqual(cfg["http_port"], sd.DEFAULT_HTTP_PORT)
        self.assertEqual(cfg["df_port"], 5001)
        self.assertEqual(cfg["display"], ":98")
        self.assertEqual(cfg["df_dir"], "/some/df")
        # Proof runs are instrument runs: no diary model calls,
        # and the loop starts paused until the coordinator
        # verifies the fort and resumes it deliberately.
        self.assertFalse(cfg["diary_enabled"])
        self.assertTrue(cfg["loop_paused"])

    def test_config_keys_are_the_owned_keys(self):
        cfg = sd.scratch_config("/some/df")
        self.assertEqual(set(cfg), set(sd.SCRATCH_CONFIG_KEYS))


class TestPortConstants(unittest.TestCase):
    def test_defaults_point_at_scratch_not_live(self):
        # The live daemon is on 8766 (Dec 3/4 move); the old
        # default WAS 8766 and the old LIVE_HTTP_PORT was the
        # retired 8765, so a bare invocation bound the live
        # port. The default must be a scratch-range port and
        # the guard constant must name the real live port.
        self.assertEqual(sd.DEFAULT_HTTP_PORT, 8770)
        self.assertEqual(sd.LIVE_HTTP_PORT, 8766)
        self.assertNotEqual(sd.DEFAULT_HTTP_PORT, sd.LIVE_HTTP_PORT)
        self.assertEqual(sd.LIVE_DF_PORT, 5000)


class TestValidateSetup(unittest.TestCase):
    def test_good_setup_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir, df_dir, stub = _good_setup(Path(tmp))
            self.assertEqual(
                sd.validate_setup(state_dir, df_dir,
                                  sd.DEFAULT_HTTP_PORT, 5001,
                                  dfh=stub), [])

    def test_live_state_dir_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, df_dir, stub = _good_setup(Path(tmp))
            errs = sd.validate_setup(stub.default_state_dir(),
                                     df_dir, sd.DEFAULT_HTTP_PORT,
                                     5001, dfh=stub)
            self.assertTrue(errs)
            self.assertIn("live", errs[0].lower())

    def test_live_ports_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir, df_dir, stub = _good_setup(Path(tmp))
            for http, df in ((8766, 5001), (8766, 5000)):
                with self.subTest(http=http, df=df):
                    errs = sd.validate_setup(
                        state_dir, df_dir, http, df, dfh=stub)
                    self.assertTrue(errs)
                    self.assertIn("live", " ".join(errs).lower())

    def test_retired_live_port_is_now_an_ordinary_port(self):
        # 8765 was the live port before the Dec 3/4 move and
        # the stale LIVE_HTTP_PORT; nothing live listens there
        # now, so it must validate like any other free port.
        with tempfile.TemporaryDirectory() as tmp:
            state_dir, df_dir, stub = _good_setup(Path(tmp))
            self.assertEqual(
                sd.validate_setup(state_dir, df_dir, 8765, 5001,
                                  dfh=stub), [])

    def test_bad_ports_refused(self):
        # Malformed-input table: non-int, bool, out of range.
        with tempfile.TemporaryDirectory() as tmp:
            state_dir, df_dir, stub = _good_setup(Path(tmp))
            for bad in (0, -1, 65536, 70000, "8766", None, True):
                with self.subTest(bad=bad):
                    errs = sd.validate_setup(
                        state_dir, df_dir, bad, 5001, dfh=stub)
                    self.assertTrue(errs)

    def test_main_df_dir_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir, _, stub = _good_setup(Path(tmp))
            errs = sd.validate_setup(
                state_dir, sd.main_df_dir(), sd.DEFAULT_HTTP_PORT,
                5001, dfh=stub)
            self.assertTrue(
                any("main DF tree" in e for e in errs), errs)


class TestLiveDfDirResolution(unittest.TestCase):
    """main_df_dir() must name the MAIN checkout's tree, not
    the script's own checkout's tree. The old code resolved
    it from repo_root(), which in a linked worktree is the
    worktree — so it refused the worktree's own DF copy as
    "the main DF tree" and let the real live tree through
    unrecognized (audit #12 finding 5)."""

    def _fake_main(self, tmp: Path) -> Path:
        """A fake main checkout whose .git is the git common
        dir, plus a fake live tree with region5 present."""
        main = tmp / "main-checkout"
        (main / ".git").mkdir(parents=True)
        (main / "third_party" / "df_47_05" / "data" / "save"
         / "region5").mkdir(parents=True)
        return main

    def test_git_common_dir_resolves_to_main_checkout(self):
        # Unmocked: the real git answer for this checkout.
        # In a linked worktree it is the main checkout's .git;
        # in the main checkout it is its own .git.
        proc = subprocess.run(
            ["git", "-C", str(sd.repo_root()), "rev-parse",
             "--git-common-dir"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        common = Path(proc.stdout.strip())
        if not common.is_absolute():
            common = sd.repo_root() / common
        common = common.resolve()
        self.assertEqual(sd.main_df_dir(),
                         common.parent / "third_party" / "df_47_05")

    def test_main_df_dir_uses_git_common_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            main = self._fake_main(Path(tmp))
            with mock.patch.object(
                    sd, "_git_common_dir",
                    return_value=main / ".git"):
                self.assertEqual(
                    sd.main_df_dir(),
                    main / "third_party" / "df_47_05")

    def test_fake_live_tree_refused_even_with_region5(self):
        # The live tree with region5 present must fail on the
        # identity guard alone — region5 absence must never be
        # the thing standing between a scratch daemon and the
        # live fort.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            main = self._fake_main(tmp)
            state_dir = tmp / "state"
            with mock.patch.object(
                    sd, "_git_common_dir",
                    return_value=main / ".git"):
                errs = sd.validate_setup(
                    state_dir,
                    main / "third_party" / "df_47_05",
                    sd.DEFAULT_HTTP_PORT, 5001,
                    dfh=_DfhStub(tmp / "live-state"))
            self.assertEqual(len(errs), 1, errs)
            self.assertIn("main DF tree", errs[0])

    def test_worktree_df_dir_passes(self):
        # A worktree's own third_party/df_47_05 copy — the
        # exact path the old code refused — validates clean.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            main = self._fake_main(tmp)
            worktree_df = (tmp / "worktree" / "third_party"
                           / "df_47_05")
            (worktree_df / "data" / "save" / "region5").mkdir(
                parents=True)
            with mock.patch.object(
                    sd, "_git_common_dir",
                    return_value=main / ".git"):
                self.assertEqual(
                    sd.validate_setup(tmp / "state", worktree_df,
                                      sd.DEFAULT_HTTP_PORT, 5001,
                                      dfh=_DfhStub(tmp / "live-state")),
                    [])

    def test_symlink_to_live_tree_refused(self):
        # resolve() collapses the symlink, so pointing at the
        # live tree through a link is still the live tree.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            main = self._fake_main(tmp)
            link = tmp / "linked-df"
            os.symlink(main / "third_party" / "df_47_05", link)
            with mock.patch.object(
                    sd, "_git_common_dir",
                    return_value=main / ".git"):
                errs = sd.validate_setup(
                    tmp / "state", link, sd.DEFAULT_HTTP_PORT,
                    5001, dfh=_DfhStub(tmp / "live-state"))
            self.assertTrue(
                any("main DF tree" in e for e in errs), errs)

    def test_no_git_falls_back_to_own_checkout_tree(self):
        # git unanswerable: the old behaviour — this
        # checkout's own tree is refused (fail-closed).
        with mock.patch.object(sd, "_git_common_dir",
                               return_value=None):
            self.assertEqual(
                sd.main_df_dir(),
                sd.repo_root() / "third_party" / "df_47_05")

    def test_git_common_dir_rejects_non_git_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            # A common dir that is not a .git dir (e.g. a bare
            # repo) is not a main checkout: fall back.
            bare = Path(tmp) / "repo.git"
            bare.mkdir()
            with mock.patch("subprocess.run") as run:
                run.return_value = mock.Mock(
                    returncode=0, stdout=str(bare) + "\n")
                self.assertIsNone(
                    sd._git_common_dir(Path(tmp)))

    @unittest.skipUnless(
        sd.main_df_dir().resolve() !=
        (sd.repo_root() / "third_party" / "df_47_05").resolve(),
        "only meaningful from a linked worktree")
    def test_live_worktree_own_df_dir_passes(self):
        # End to end, unmocked, from this worktree: its own
        # third_party/df_47_05 (region5 stubbed) validates,
        # and the real live tree is refused by identity.
        wt_df = (sd.repo_root() / "third_party" / "df_47_05")
        (wt_df / "data" / "save" / "region5").mkdir(
            parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            stub = _DfhStub(Path(tmp) / "live-state")
            self.assertEqual(
                sd.validate_setup(Path(tmp) / "state", wt_df,
                                  sd.DEFAULT_HTTP_PORT, 5001,
                                  dfh=stub), [])
            live = sd.main_df_dir()
            errs = sd.validate_setup(Path(tmp) / "state", live,
                                     sd.DEFAULT_HTTP_PORT, 5001,
                                     dfh=stub)
            self.assertTrue(
                any("main DF tree" in e for e in errs), errs)

    def test_missing_df_dir_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir, _, stub = _good_setup(Path(tmp))
            errs = sd.validate_setup(
                state_dir, Path(tmp) / "no-such-df",
                sd.DEFAULT_HTTP_PORT, 5001, dfh=stub)
            self.assertTrue(errs)

    def test_missing_region5_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir, df_dir, stub = _good_setup(Path(tmp))
            (df_dir / "data" / "save" / "region5").rmdir()
            errs = sd.validate_setup(
                state_dir, df_dir, sd.DEFAULT_HTTP_PORT, 5001,
                dfh=stub)
            self.assertTrue(
                any("region5" in e for e in errs), errs)

    def test_unusable_paths_refused(self):
        for bad in (None, 123, ["x"]):
            with self.subTest(bad=bad):
                errs = sd.validate_setup(bad, "/some/df",
                                         sd.DEFAULT_HTTP_PORT, 5001,
                                         dfh=_DfhStub("/live"))
                self.assertTrue(errs)


class TestConfigRoundTrip(unittest.TestCase):
    def test_absent_config_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            wanted = sd.scratch_config("/some/df")
            ok, _ = sd.write_scratch_config(state_dir, wanted)
            self.assertTrue(ok)
            self.assertEqual(
                json.loads((state_dir / "config.json").read_text()),
                wanted)

    def test_matching_config_is_fine(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            wanted = sd.scratch_config("/some/df")
            sd.write_scratch_config(state_dir, wanted)
            self.assertEqual(
                sd.config_mismatches(state_dir, wanted), [])
            ok, _ = sd.write_scratch_config(state_dir, wanted)
            self.assertTrue(ok)

    def test_matching_config_with_extra_keys_is_left_alone(self):
        # G7 (2026-12-02): init used to rewrite the file with
        # only the six owned keys whenever they matched, silently
        # wiping decider (llm -> rule default) plus all
        # intervals/thresholds minutes before a proof run. A
        # config that already matches must now be left
        # byte-for-byte alone, non-owned keys included.
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            state_dir.mkdir()
            wanted = sd.scratch_config("/some/df")
            existing = dict(wanted)
            existing.update({
                "decider": "llm",
                "tick_interval_s": 30,
                "thresholds": {"stress": 0.8, "drink": 10},
                "notes": ["hand-tuned for the proof run"],
            })
            (state_dir / "config.json").write_text(
                json.dumps(existing, indent=2) + "\n")
            before = (state_dir / "config.json").read_bytes()
            ok, msg = sd.write_scratch_config(state_dir, wanted)
            self.assertTrue(ok, msg)
            self.assertEqual(
                (state_dir / "config.json").read_bytes(), before)
            cfg = json.loads(
                (state_dir / "config.json").read_text())
            self.assertEqual(cfg["decider"], "llm")
            self.assertEqual(cfg["tick_interval_s"], 30)
            self.assertEqual(cfg["thresholds"],
                             {"stress": 0.8, "drink": 10})

    def test_mismatching_config_refuses_without_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            wanted = sd.scratch_config("/some/df")
            sd.write_scratch_config(state_dir, wanted)
            other = sd.scratch_config("/other/df")
            mismatches = sd.config_mismatches(state_dir, other)
            self.assertTrue(
                any("df_dir" in m for m in mismatches), mismatches)
            before = (state_dir / "config.json").read_bytes()
            ok, msg = sd.write_scratch_config(state_dir, other)
            self.assertFalse(ok)
            self.assertIn("--force", msg)
            # ... and the refusal leaves the file untouched.
            self.assertEqual(
                (state_dir / "config.json").read_bytes(), before)
            # ... and --force overwrites.
            ok, _ = sd.write_scratch_config(state_dir, other,
                                            force=True)
            self.assertTrue(ok)
            self.assertEqual(
                json.loads((state_dir / "config.json").read_text()),
                other)

    def test_force_preserves_non_owned_keys(self):
        # --force overrides only the owned-key mismatch refusal,
        # never the merge: a forced overwrite must still keep
        # decider and every other non-owned key.
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            state_dir.mkdir()
            wanted = sd.scratch_config("/some/df")
            existing = dict(wanted)
            existing.update({
                "decider": "llm",
                "tick_interval_s": 30,
                "thresholds": {"stress": 0.8},
            })
            (state_dir / "config.json").write_text(
                json.dumps(existing, indent=2) + "\n")
            other = sd.scratch_config("/other/df")
            ok, _ = sd.write_scratch_config(state_dir, other,
                                            force=True)
            self.assertTrue(ok)
            cfg = json.loads(
                (state_dir / "config.json").read_text())
            for key in sd.SCRATCH_CONFIG_KEYS:
                self.assertEqual(cfg[key], other[key], key)
            self.assertEqual(cfg["decider"], "llm")
            self.assertEqual(cfg["tick_interval_s"], 30)
            self.assertEqual(cfg["thresholds"], {"stress": 0.8})

    def test_malformed_config_refuses_and_force_replaces(self):
        # Malformed / non-dict: still refuses without --force
        # (existing behavior), and the refusal leaves the file
        # untouched; with --force there is nothing parseable
        # to preserve, so the six owned keys are written fresh.
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            state_dir.mkdir()
            wanted = sd.scratch_config("/some/df")
            for bad in ("{not json", "[1, 2]"):
                (state_dir / "config.json").write_text(bad)
                before = (state_dir / "config.json").read_bytes()
                ok, msg = sd.write_scratch_config(state_dir,
                                                  wanted)
                self.assertFalse(ok, bad)
                self.assertIn("--force", msg)
                self.assertEqual(
                    (state_dir / "config.json").read_bytes(),
                    before)
                ok, _ = sd.write_scratch_config(state_dir, wanted,
                                                force=True)
                self.assertTrue(ok, bad)
                self.assertEqual(
                    json.loads(
                        (state_dir / "config.json").read_text()),
                    wanted)

    def test_malformed_config_is_a_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            state_dir.mkdir()
            (state_dir / "config.json").write_text("{not json")
            wanted = sd.scratch_config("/some/df")
            self.assertTrue(sd.config_mismatches(state_dir, wanted))
            (state_dir / "config.json").write_text("[1, 2]")
            self.assertTrue(sd.config_mismatches(state_dir, wanted))

    def test_reinit_never_rotates_the_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            wanted = sd.scratch_config("/some/df")
            sd.write_scratch_config(state_dir, wanted)
            (state_dir / "token").write_text("keep-me\n")
            sd.write_scratch_config(state_dir, wanted)
            self.assertEqual(
                (state_dir / "token").read_text(), "keep-me\n")


class TestRpcReachable(unittest.TestCase):
    def test_closed_port_is_unreachable(self):
        # Bind-then-close gives a port nothing listens on.
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        self.assertFalse(sd.rpc_reachable("127.0.0.1", port))

    def test_listening_socket_is_reachable(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        try:
            self.assertTrue(
                sd.rpc_reachable("127.0.0.1",
                                 sock.getsockname()[1]))
        finally:
            sock.close()

    def test_bad_port_is_unreachable_not_an_error(self):
        self.assertFalse(sd.rpc_reachable("127.0.0.1", 0))
        self.assertFalse(sd.rpc_reachable("127.0.0.1", 99999))


class TestStartGuards(unittest.TestCase):
    def test_env_token_refuses_start(self):
        with mock.patch.dict(os.environ,
                             {"DFH_AGENT_TOKEN": "live-token"}):
            self.assertTrue(sd._guard_start_env())
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(sd._guard_start_env(), [])

    def test_init_writes_config_and_reports_next_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir, df_dir, _ = _good_setup(Path(tmp))
            args = _ns(state_dir=str(state_dir),
                       df_dir=str(df_dir), http_port=sd.DEFAULT_HTTP_PORT,
                       df_port=5001, display=":98", force=False)
            with mock.patch.object(sd, "load_dfh",
                                  return_value=_DfhStub(
                                      Path(tmp) / "live-state")):
                rc = sd._cmd_init(args)
            self.assertEqual(rc, 0)
            cfg = json.loads(
                (state_dir / "config.json").read_text())
            self.assertEqual(cfg["df_dir"], str(df_dir.resolve()))

    def test_start_refuses_without_init(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir, df_dir, stub = _good_setup(Path(tmp))
            args = _ns(state_dir=str(state_dir),
                       df_dir=str(df_dir), http_port=sd.DEFAULT_HTTP_PORT,
                       df_port=5999, display=":98",
                       no_rpc_check=False)
            with mock.patch.object(sd, "load_dfh",
                                  return_value=stub), \
                 mock.patch.dict(os.environ, {}, clear=True):
                rc = sd._cmd_start(args)
            self.assertEqual(rc, 1)

    def test_start_refuses_dead_rpc(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir, df_dir, stub = _good_setup(Path(tmp))
            sd.write_scratch_config(
                state_dir, sd.scratch_config(df_dir.resolve(),
                                             sd.DEFAULT_HTTP_PORT,
                                             5999, ":98"))
            args = _ns(state_dir=str(state_dir),
                       df_dir=str(df_dir), http_port=sd.DEFAULT_HTTP_PORT,
                       df_port=5999, display=":98",
                       no_rpc_check=False)
            with mock.patch.object(sd, "load_dfh",
                                  return_value=stub), \
                 mock.patch.dict(os.environ, {}, clear=True):
                rc = sd._cmd_start(args)
            self.assertEqual(rc, 1)

    def test_start_refuses_mismatched_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir, df_dir, stub = _good_setup(Path(tmp))
            # Config was init'd for a different df dir.
            sd.write_scratch_config(
                state_dir, sd.scratch_config("/elsewhere/df"))
            args = _ns(state_dir=str(state_dir),
                       df_dir=str(df_dir), http_port=sd.DEFAULT_HTTP_PORT,
                       df_port=5999, display=":98",
                       no_rpc_check=True)
            with mock.patch.object(sd, "load_dfh",
                                  return_value=stub), \
                 mock.patch.dict(os.environ, {}, clear=True):
                rc = sd._cmd_start(args)
            self.assertEqual(rc, 1)


def _ns(**kwargs):
    base = {"state_dir": None, "df_dir": None,
            "http_port": sd.DEFAULT_HTTP_PORT,
            "df_port": 5001, "display": ":98", "force": False,
            "no_rpc_check": False}
    base.update(kwargs)
    return type("Args", (), base)()


if __name__ == "__main__":
    unittest.main()
