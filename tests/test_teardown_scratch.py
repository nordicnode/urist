"""Offline tests for scripts/teardown_scratch.py.

The helper is the only sanctioned way to stop a scratch stack
(2026-12-06: a designate-dig DF sat 4 hours after its track
merged). Every refusal path is tested against a fake /proc tree
— no live process is ever signalled by these tests — plus one
end-to-end teardown of fake processes (python binaries copied
under the DF / Xvfb names so their comm matches, a temp dfh.py
for the daemon) that proves the kill order actually stops a
stack.
"""

import contextlib
import importlib.util
import io
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "teardown_scratch",
    Path(__file__).resolve().parent.parent / "scripts"
    / "teardown_scratch.py")
ts = importlib.util.module_from_spec(_SPEC)
# Dataclasses (Python 3.14) resolve the class's module through
# sys.modules at decoration time: the module must be registered
# before exec, or @dataclass raises AttributeError.
sys.modules["teardown_scratch"] = ts
_SPEC.loader.exec_module(ts)


def _bind_free():
    """A listening socket on an ephemeral 127.0.0.1 port, plus
    the assigned port. The caller hands the socket to a child
    (pass_fds) and closes its own copy, so the child is the
    only listener and the port frees when the child dies —
    no bind-close-rebind race, no fixed port to collide on."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    return sock, sock.getsockname()[1]


def _free_port():
    """An ephemeral port number, for fixtures that name a port
    but never bind it (the fake-/proc tests): no fixed scratch
    port anywhere in this file. The e2e test hardcoding HTTP
    8798 and RPC 5013 failed twice in Phase 2 (2026-12-06/07)
    — once per half — whenever a foreign scratch stack held
    either port; the fake daemon and DF there hold real
    ephemeral listeners instead."""
    sock, port = _bind_free()
    sock.close()
    return port


def _live():
    """A live stack pointing at dirs that exist only in the
    test's temp area, so a fake /proc entry can be made to
    match (or miss) the live markers without touching the
    real live stack."""
    return ts.LiveStack(display=":99", rpc_port=5000,
                        daemon_port=8766, df_dir="/live/df",
                        state_dir="/live/state")


def _stack(**over):
    data = {
        "track": "test-track",
        "df_dir": "/scratch/test/df",
        "state_dir": "/scratch/test/state",
        "display": ":112",
        "http_port": _free_port(),
        "df_port": _free_port(),
        "pids": {"daemon": 111, "df": 222, "xvfb": 333},
    }
    data.update(over)
    return data


class TestValidateStack(unittest.TestCase):
    def test_good_stack_passes(self):
        self.assertEqual(ts.validate_stack(_stack(), _live()), [])

    def test_malformed_table(self):
        # Malformed-input table (repo rule): every bad shape is
        # refused with a named error, never read as a stack.
        bad = [
            None, [], "nope", 42,
            {}, {"track": "x"},
            _stack(track=""), _stack(track=7),
            _stack(df_dir=""), _stack(state_dir=3),
            _stack(display="112"), _stack(display=":x"),
            _stack(display=":99"),
            _stack(http_port=0), _stack(http_port=8766),
            _stack(http_port="12345"), _stack(http_port=True),
            _stack(df_port=5000), _stack(df_port=70000),
            _stack(pids=None), _stack(pids={}),
            _stack(pids={"daemon": None, "df": None,
                         "xvfb": None}),
            _stack(pids={"daemon": "111"}),
            _stack(pids={"daemon": 0}),
            _stack(pids={"daemon": True}),
            _stack(df_dir="/live/df"),
            _stack(state_dir="/live/state"),
        ]
        for item in bad:
            with self.subTest(item=item):
                self.assertTrue(ts.validate_stack(item, _live()))

    def test_null_pids_allowed_when_one_present(self):
        data = _stack(pids={"daemon": None, "df": 222,
                            "xvfb": None})
        self.assertEqual(ts.validate_stack(data, _live()), [])


class TestDefaultLiveResolution(unittest.TestCase):
    """default_live() must name the MAIN checkout's DF tree,
    not the script's own checkout's tree. The old code
    resolved it from repo_root(), which in a linked worktree
    is the worktree — so it refused the worktree's own DF
    copy as "the main DF tree" and let the real live tree
    through unrecognized (same defect as
    scratch_daemon.py's main_df_dir(), audit #12 finding
    5)."""

    def _fake_main(self, tmp: Path) -> Path:
        """A fake main checkout whose .git is the git common
        dir, plus a fake live tree."""
        main = tmp / "main-checkout"
        (main / ".git").mkdir(parents=True)
        (main / "third_party" / "df_47_05").mkdir(parents=True)
        return main

    def test_git_common_dir_resolves_to_main_checkout(self):
        # Unmocked: the real git answer for this checkout.
        # In a linked worktree it is the main checkout's .git;
        # in the main checkout it is its own .git.
        proc = subprocess.run(
            ["git", "-C", str(ts.repo_root()), "rev-parse",
             "--git-common-dir"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        common = Path(proc.stdout.strip())
        if not common.is_absolute():
            common = ts.repo_root() / common
        common = common.resolve()
        self.assertEqual(
            ts.default_live().df_dir,
            str(common.parent / "third_party" / "df_47_05"))

    def test_default_live_uses_git_common_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            main = self._fake_main(Path(tmp))
            with mock.patch.object(
                    ts, "_git_common_dir",
                    return_value=main / ".git"):
                self.assertEqual(
                    ts.default_live().df_dir,
                    str(main / "third_party" / "df_47_05"))

    def test_worktree_df_dir_passes_validate(self):
        # A worktree's own third_party/df_47_05 copy — the
        # exact path the old code refused — validates clean
        # against the resolved live stack.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            main = self._fake_main(tmp)
            worktree_df = (tmp / "worktree" / "third_party"
                           / "df_47_05")
            worktree_df.mkdir(parents=True)
            with mock.patch.object(
                    ts, "_git_common_dir",
                    return_value=main / ".git"):
                live = ts.default_live()
                errors = ts.validate_stack(
                    _stack(df_dir=str(worktree_df)), live)
            self.assertEqual(errors, [], errors)

    def test_live_tree_refused_by_validate(self):
        # The real live tree is refused by identity from any
        # checkout — the old code let it through from a
        # worktree.
        with tempfile.TemporaryDirectory() as tmp:
            main = self._fake_main(Path(tmp))
            with mock.patch.object(
                    ts, "_git_common_dir",
                    return_value=main / ".git"):
                live = ts.default_live()
                errors = ts.validate_stack(
                    _stack(df_dir=str(main / "third_party"
                                      / "df_47_05")),
                    live)
            self.assertTrue(
                any("main DF tree" in e for e in errors), errors)

    def test_symlink_to_live_tree_refused(self):
        # resolve() collapses the symlink, so pointing at the
        # live tree through a link is still the live tree.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            main = self._fake_main(tmp)
            link = tmp / "linked-df"
            os.symlink(main / "third_party" / "df_47_05", link)
            with mock.patch.object(
                    ts, "_git_common_dir",
                    return_value=main / ".git"):
                live = ts.default_live()
                errors = ts.validate_stack(
                    _stack(df_dir=str(link)), live)
            self.assertTrue(
                any("main DF tree" in e for e in errors), errors)

    def test_no_git_falls_back_to_own_checkout_tree(self):
        # git unanswerable: the old behaviour — this
        # checkout's own tree is refused (fail-closed).
        with mock.patch.object(ts, "_git_common_dir",
                               return_value=None):
            self.assertEqual(
                ts.default_live().df_dir,
                str(ts.repo_root() / "third_party" / "df_47_05"))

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
                    ts._git_common_dir(Path(tmp)))


class FakeProc(unittest.TestCase):
    """A fake /proc tree: pid dirs with comm, cmdline, cwd
    symlink, environ, cgroup, stat."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.proc = self.root / "proc"
        self.proc.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, pid, comm=None, cmdline=None, cwd=None,
            display=None, cgroup="", zombie=False):
        d = self.proc / str(pid)
        d.mkdir()
        if comm is not None:
            (d / "comm").write_text(comm + "\n")
        if cmdline is not None:
            (d / "cmdline").write_bytes(
                "\0".join(cmdline).encode() + b"\0")
        if cwd is not None:
            target = self.root / "cwd-target"
            target.mkdir(exist_ok=True)
            (d / "cwd").symlink_to(cwd)
        env = ""
        if display is not None:
            env = f"DISPLAY={display}\0"
        (d / "environ").write_bytes(env.encode())
        (d / "cgroup").write_text(cgroup)
        state = "Z" if zombie else "R"
        (d / "stat").write_text(f"{pid} (prog) {state} 0 0 0")

    def verify(self, pid, role, stack=None, live=None,
               ports_map=None):
        return ts.verify_pid(pid, role, stack or _stack(),
                             live or _live(),
                             str(self.proc), ports_map or {})


class TestDefaultLiveVerifyPid(FakeProc):
    """The resolved live dir feeds verify_pid too: a DF whose
    cwd is the live tree is refused, and a DF in the
    worktree's own tree verifies — both unmocked, from a
    linked worktree."""

    @unittest.skipUnless(
        ts.default_live().df_dir
        != str((ts.repo_root() / "third_party"
                / "df_47_05").resolve()),
        "only meaningful from a linked worktree")
    def test_live_tree_df_refused(self):
        self.add(222, comm="Dwarf_Fortress",
                 cmdline=["./libs/Dwarf_Fortress"],
                 cwd=ts.default_live().df_dir, display=":112")
        status, reason = self.verify(
            222, "df", stack=_stack(),
            live=ts.default_live())
        self.assertEqual(status, "refuse")
        self.assertIn("main DF", reason)

    @unittest.skipUnless(
        ts.default_live().df_dir
        != str((ts.repo_root() / "third_party"
                / "df_47_05").resolve()),
        "only meaningful from a linked worktree")
    def test_worktree_own_df_ok(self):
        wt_df = str(ts.repo_root() / "third_party" / "df_47_05")
        self.add(222, comm="Dwarf_Fortress",
                 cmdline=["./libs/Dwarf_Fortress"],
                 cwd=wt_df, display=":112")
        status, _ = self.verify(
            222, "df", stack=_stack(df_dir=wt_df),
            live=ts.default_live())
        self.assertEqual(status, "ok")


class TestVerifyPid(FakeProc):
    def test_stale_pid_is_down(self):
        self.assertEqual(self.verify(999, "df")[0], "down")

    def test_zombie_is_down(self):
        self.add(222, comm="Dwarf_Fortress", zombie=True)
        self.assertEqual(self.verify(222, "df")[0], "down")

    def test_df_ok(self):
        self.add(222, comm="Dwarf_Fortress",
                 cmdline=["./libs/Dwarf_Fortress"],
                 cwd="/scratch/test/df", display=":112")
        status, _ = self.verify(222, "df")
        self.assertEqual(status, "ok")

    def test_df_live_cwd_refused(self):
        self.add(222, comm="Dwarf_Fortress",
                 cmdline=["./libs/Dwarf_Fortress"],
                 cwd="/live/df", display=":99")
        status, reason = self.verify(222, "df")
        self.assertEqual(status, "refuse")
        self.assertIn("main DF", reason)

    def test_df_wrong_cwd_refused(self):
        self.add(222, comm="Dwarf_Fortress",
                 cmdline=["./libs/Dwarf_Fortress"],
                 cwd="/scratch/other/df", display=":112")
        status, _ = self.verify(222, "df")
        self.assertEqual(status, "refuse")

    def test_df_live_display_refused(self):
        self.add(222, comm="Dwarf_Fortress",
                 cmdline=["./libs/Dwarf_Fortress"],
                 cwd="/scratch/test/df", display=":99")
        status, _ = self.verify(222, "df")
        self.assertEqual(status, "refuse")

    def test_df_live_rpc_port_refused(self):
        self.add(222, comm="Dwarf_Fortress",
                 cmdline=["./libs/Dwarf_Fortress"],
                 cwd="/scratch/test/df", display=":112")
        status, reason = self.verify(
            222, "df", ports_map={222: {5000}})
        self.assertEqual(status, "refuse")
        self.assertIn("5000", reason)

    def test_df_unreadable_cwd_refused(self):
        self.add(222, comm="Dwarf_Fortress",
                 cmdline=["./libs/Dwarf_Fortress"],
                 cwd=None, display=":112")
        status, _ = self.verify(222, "df")
        self.assertEqual(status, "refuse")

    def test_xvfb_ok(self):
        self.add(333, comm="Xvfb",
                 cmdline=["Xvfb", ":112", "-screen", "0",
                          "1024x768x24"])
        status, _ = self.verify(333, "xvfb")
        self.assertEqual(status, "ok")

    def test_xvfb_live_display_refused(self):
        self.add(333, comm="Xvfb",
                 cmdline=["Xvfb", ":99", "-screen", "0",
                          "1024x768x24"])
        status, reason = self.verify(333, "xvfb")
        self.assertEqual(status, "refuse")
        self.assertIn(":99", reason)

    def test_xvfb_wrong_display_refused(self):
        self.add(333, comm="Xvfb",
                 cmdline=["Xvfb", ":113", "-screen", "0",
                          "1024x768x24"])
        status, _ = self.verify(333, "xvfb")
        self.assertEqual(status, "refuse")

    def test_xvfb_no_display_refused(self):
        self.add(333, comm="Xvfb", cmdline=["Xvfb"])
        status, _ = self.verify(333, "xvfb")
        self.assertEqual(status, "refuse")

    def test_daemon_ok(self):
        stack = _stack()
        self.add(111, comm="python",
                 cmdline=["/x/.venv/bin/python", "/x/scripts/dfh.py",
                          "daemon", "--port",
                          str(stack["http_port"]),
                          "--df-port", str(stack["df_port"]),
                          "--state-dir",
                          "/scratch/test/state", "--display", ":112"],
                 cwd="/scratch/test")
        status, _ = self.verify(111, "daemon", stack=stack)
        self.assertEqual(status, "ok")

    def test_daemon_via_scratch_daemon_ok(self):
        stack = _stack()
        self.add(111, comm="python",
                 cmdline=["/x/.venv/bin/python",
                          "/x/scripts/scratch_daemon.py", "start",
                          "--port", str(stack["http_port"]),
                          "--df-port", str(stack["df_port"]),
                          "--state-dir", "/scratch/test/state"],
                 cwd="/scratch/test")
        status, _ = self.verify(111, "daemon", stack=stack)
        self.assertEqual(status, "ok")

    def test_daemon_live_port_refused(self):
        stack = _stack()
        self.add(111, comm="python",
                 cmdline=["/x/.venv/bin/python", "/x/scripts/dfh.py",
                          "daemon", "--port", "8766",
                          "--df-port", str(stack["df_port"]),
                          "--state-dir",
                          "/scratch/test/state"],
                 cwd="/scratch/test")
        status, reason = self.verify(111, "daemon", stack=stack)
        self.assertEqual(status, "refuse")
        self.assertIn("8766", reason)

    def test_daemon_live_state_dir_refused(self):
        stack = _stack()
        self.add(111, comm="python",
                 cmdline=["/x/.venv/bin/python", "/x/scripts/dfh.py",
                          "daemon", "--port",
                          str(stack["http_port"]),
                          "--df-port", str(stack["df_port"]),
                          "--state-dir", "/live/state"],
                 cwd="/scratch/test")
        status, _ = self.verify(111, "daemon", stack=stack)
        self.assertEqual(status, "refuse")

    def test_daemon_wrong_state_dir_refused(self):
        stack = _stack()
        self.add(111, comm="python",
                 cmdline=["/x/.venv/bin/python", "/x/scripts/dfh.py",
                          "daemon", "--port",
                          str(stack["http_port"]),
                          "--df-port", str(stack["df_port"]),
                          "--state-dir", "/scratch/other/state"],
                 cwd="/scratch/test")
        status, _ = self.verify(111, "daemon", stack=stack)
        self.assertEqual(status, "refuse")

    def test_daemon_not_a_daemon_refused(self):
        stack = _stack()
        self.add(111, comm="python",
                 cmdline=["/x/.venv/bin/python", "/x/scripts/dfh.py",
                          "start", "--port",
                          str(stack["http_port"])],
                 cwd="/scratch/test")
        status, _ = self.verify(111, "daemon", stack=stack)
        self.assertEqual(status, "refuse")

    def test_supervised_refused(self):
        self.add(222, comm="Dwarf_Fortress",
                 cmdline=["./libs/Dwarf_Fortress"],
                 cwd="/scratch/test/df", display=":112",
                 cgroup="0::/system.slice/urist-df-main.service")
        status, reason = self.verify(222, "df")
        self.assertEqual(status, "refuse")
        self.assertIn("supervised", reason)


class TestPortListeners(FakeProc):
    """Kill-by-port (2026-12-07): when the recorded daemon pid
    is stale, teardown must resolve the listener on the
    recorded port and verify it with the same discipline as a
    recorded pid. The recorded pid here is 999 (dead) so the
    fake listener pid is the extra one."""

    def _daemon(self, pid, stack, state_dir="/scratch/test/state",
                port=None):
        self.add(pid, comm="python",
                 cmdline=["/x/.venv/bin/python", "/x/scripts/dfh.py",
                          "daemon", "--port",
                          str(port if port is not None
                              else stack["http_port"]),
                          "--df-port", str(stack["df_port"]),
                          "--state-dir", state_dir,
                          "--display", ":112"],
                 cwd="/scratch/test")

    def _listeners(self, stack, ports_map):
        return ts.verify_port_listeners(stack, _live(),
                                        str(self.proc), ports_map)

    def test_daemon_listener_same_stack(self):
        stack = _stack(pids={"daemon": 999, "df": 222,
                             "xvfb": 333})
        self._daemon(111, stack)
        to_stop, refusals = self._listeners(
            stack, {111: {stack["http_port"]}})
        self.assertEqual(refusals, [])
        self.assertEqual(to_stop, {"daemon": [111]})

    def test_df_listener_same_stack(self):
        stack = _stack(pids={"daemon": 111, "df": 999,
                             "xvfb": 333})
        self.add(222, comm="Dwarf_Fortress",
                 cmdline=["./libs/Dwarf_Fortress"],
                 cwd="/scratch/test/df", display=":112")
        to_stop, refusals = self._listeners(
            stack, {222: {stack["df_port"]}})
        self.assertEqual(refusals, [])
        self.assertEqual(to_stop, {"df": [222]})

    def test_foreign_daemon_listener_refused(self):
        stack = _stack(pids={"daemon": 999, "df": 222,
                             "xvfb": 333})
        self._daemon(111, stack, state_dir="/scratch/other/state")
        to_stop, refusals = self._listeners(
            stack, {111: {stack["http_port"]}})
        self.assertEqual(to_stop, {})
        self.assertEqual(len(refusals), 1)
        self.assertIn("111", refusals[0])
        self.assertIn("/scratch/other/state", refusals[0])
        # The refusal names the foreign process's cmdline.
        self.assertIn("dfh.py daemon", refusals[0])

    def test_foreign_df_listener_refused(self):
        stack = _stack(pids={"daemon": 111, "df": 999,
                             "xvfb": 333})
        self.add(222, comm="Dwarf_Fortress",
                 cmdline=["./libs/Dwarf_Fortress"],
                 cwd="/scratch/other/df", display=":112")
        to_stop, refusals = self._listeners(
            stack, {222: {stack["df_port"]}})
        self.assertEqual(to_stop, {})
        self.assertEqual(len(refusals), 1)
        self.assertIn("222", refusals[0])
        self.assertIn("Dwarf_Fortress", refusals[0])

    def test_live_marker_daemon_listener_refused(self):
        # The listener's cmdline claims the live daemon port:
        # refused as live, never killed, even though the stack
        # file itself names no live marker.
        stack = _stack(pids={"daemon": 999, "df": 222,
                             "xvfb": 333})
        self._daemon(111, stack, port=8766)
        to_stop, refusals = self._listeners(
            stack, {111: {stack["http_port"]}})
        self.assertEqual(to_stop, {})
        self.assertEqual(len(refusals), 1)
        self.assertIn("8766", refusals[0])

    def test_live_state_dir_daemon_listener_refused(self):
        stack = _stack(pids={"daemon": 999, "df": 222,
                             "xvfb": 333})
        self._daemon(111, stack, state_dir="/live/state")
        to_stop, refusals = self._listeners(
            stack, {111: {stack["http_port"]}})
        self.assertEqual(to_stop, {})
        self.assertEqual(len(refusals), 1)
        self.assertIn("live state dir", refusals[0])

    def test_recorded_pid_is_not_a_listener(self):
        # The recorded daemon pid holding its own port is the
        # pid path's job, not the listener step's.
        stack = _stack()
        self.assertEqual(
            ts.port_listeners(stack, {111: {stack["http_port"]}}),
            {})

    def test_listener_on_unrelated_port_ignored(self):
        stack = _stack(pids={"daemon": 999, "df": 222,
                             "xvfb": 333})
        self.assertEqual(ts.port_listeners(stack, {111: {1}}), {})

    def test_pid_on_both_ports_resolved_once(self):
        # One process holding both recorded ports verifies once
        # (as the daemon, http first) — it must not then be
        # refused as a DF for having the wrong comm.
        stack = _stack(pids={"daemon": 999, "df": 888,
                             "xvfb": 333})
        self._daemon(111, stack)
        to_stop, refusals = self._listeners(
            stack, {111: {stack["http_port"], stack["df_port"]}})
        self.assertEqual(refusals, [])
        self.assertEqual(to_stop, {"daemon": [111]})


class TestPortFree(unittest.TestCase):
    def test_bound_port_not_free_then_free(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.listen(1)
        try:
            self.assertFalse(ts.port_free(port))
        finally:
            sock.close()
        self.assertTrue(ts.port_free(port))


class TestLoadStack(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "stack.json"
            stack = _stack()
            ts.write_stack(path, stack)
            self.assertEqual(ts.load_stack(path, _live()), stack)

    def test_missing_file(self):
        with self.assertRaises(ts.StackError):
            ts.load_stack("/nonexistent/stack.json", _live())

    def test_malformed_json(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "stack.json"
            path.write_text("{not json")
            with self.assertRaises(ts.StackError):
                ts.load_stack(path, _live())


#: A fake process that holds the listening socket handed to it
#: on fd URIST_TEST_LISTEN_FD, then sleeps: the teardown check
#: can see the listener go away when the process is killed.
_LISTENER_SLEEPER = (
    "import os, socket, time\n"
    "_sock = socket.fromfd(int(os.environ["
    "\"URIST_TEST_LISTEN_FD\"]), socket.AF_INET, "
    "socket.SOCK_STREAM)\n"
    "time.sleep(120)\n"
)


class TestEndToEnd(unittest.TestCase):
    """A real stack of fake processes: the python binary
    copied under the DF / Xvfb names (so comm matches), a
    temp dfh.py for the daemon. Teardown must stop all three
    and check must then report the stack down.

    The fake daemon and DF each hold a real listener on an
    ephemeral port (bound 127.0.0.1:0 in setUp, handed to the
    child by fd) so the teardown check genuinely sees a
    listener go away — and so the test never depends on a
    fixed scratch port being free. It used to hardcode HTTP
    8798 and RPC 5013: any foreign scratch stack sitting on
    either port made the post-teardown check report the stack
    up (two false failures in Phase 2, 2026-12-06/07 — one
    per half)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.df_dir = self.root / "df"
        self.state_dir = self.root / "state"
        self.df_dir.mkdir()
        self.state_dir.mkdir()
        self.procs = []
        self._socks = []
        sleeper = "import time; time.sleep(120)\n"
        # Ephemeral ports, bound here and held by the children:
        # bind 127.0.0.1:0, read back the assigned port, hand
        # the socket to the child via pass_fds, then close the
        # parent's copy so the child is the only listener.
        http_sock, http_port = _bind_free()
        df_sock, df_port = _bind_free()
        self._socks = [http_sock, df_sock]
        # Fake DF: python binary named Dwarf_Fortress, cwd the
        # scratch df dir, DISPLAY the stack display, holding
        # the df-port listener.
        df_exe = self.root / "Dwarf_Fortress"
        shutil.copy(sys.executable, df_exe)
        env = dict(os.environ, DISPLAY=":199",
                   URIST_TEST_LISTEN_FD=str(df_sock.fileno()))
        self.df = subprocess.Popen(
            [str(df_exe), "-c", _LISTENER_SLEEPER],
            cwd=str(self.df_dir),
            env=env, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            pass_fds=(df_sock.fileno(),))
        self.procs.append(self.df)
        df_sock.close()
        # Fake Xvfb: python binary named Xvfb, display on the
        # cmdline.
        xvfb_exe = self.root / "Xvfb"
        shutil.copy(sys.executable, xvfb_exe)
        self.xvfb = subprocess.Popen(
            [str(xvfb_exe), "-c", sleeper, ":199", "-screen",
             "0", "1024x768x24"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(self.xvfb)
        # Fake daemon: temp dfh.py, daemon cmdline, holding the
        # http-port listener.
        dfh = self.root / "dfh.py"
        dfh.write_text(_LISTENER_SLEEPER)
        env = dict(os.environ,
                   URIST_TEST_LISTEN_FD=str(http_sock.fileno()))
        self.daemon = subprocess.Popen(
            [sys.executable, str(dfh), "daemon", "--port",
             str(http_port), "--df-port", str(df_port),
             "--state-dir",
             str(self.state_dir), "--display", ":199"],
            env=env, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            pass_fds=(http_sock.fileno(),))
        self.procs.append(self.daemon)
        http_sock.close()
        self.stack = {
            "track": "test-e2e",
            "df_dir": str(self.df_dir),
            "state_dir": str(self.state_dir),
            "display": ":199",
            "http_port": http_port,
            "df_port": df_port,
            "pids": {"daemon": self.daemon.pid,
                     "df": self.df.pid, "xvfb": self.xvfb.pid},
        }
        self.stack_file = self.root / "stack.json"
        ts.write_stack(self.stack_file, self.stack)

    def tearDown(self):
        for proc in self.procs:
            try:
                proc.kill()
            except (ProcessLookupError, PermissionError):
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        for sock in self._socks:
            try:
                sock.close()
            except OSError:
                pass
        self.tmp.cleanup()

    def test_teardown_stops_all_three(self):
        # The fake DF really looks like a DF to the verifier.
        self.assertEqual(
            ts.read_proc(self.df.pid, "/proc").comm,
            "Dwarf_Fortress")
        self.assertEqual(
            ts.read_proc(self.xvfb.pid, "/proc").comm, "Xvfb")
        # The fake daemon and DF are real listeners on their
        # ephemeral ports: the check must see the listeners go
        # away, not just the PIDs. (If a child failed to hold
        # its socket this fails here, loudly, instead of the
        # test passing vacuously.)
        self.assertFalse(ts.port_free(self.stack["http_port"]))
        self.assertFalse(ts.port_free(self.stack["df_port"]))
        rc = ts.main(["check", "--stack", str(self.stack_file)])
        self.assertEqual(rc, 1, "check must report the stack up")
        rc = ts.main(["teardown", "--stack", str(self.stack_file),
                      "--daemon-grace-seconds", "5"])
        self.assertEqual(rc, 0)
        for proc in self.procs:
            self.assertIsNotNone(proc.poll())
        rc = ts.main(["check", "--stack", str(self.stack_file)])
        self.assertEqual(rc, 0, "check must report the stack down")

    def test_teardown_refuses_wrong_df_dir_and_kills_nothing(self):
        bad = dict(self.stack)
        bad["df_dir"] = str(self.root / "other-df")
        bad_file = self.root / "bad.json"
        ts.write_stack(bad_file, bad)
        rc = ts.main(["teardown", "--stack", str(bad_file),
                      "--daemon-grace-seconds", "5"])
        self.assertEqual(rc, 3)
        for proc in self.procs:
            self.assertIsNone(proc.poll(),
                              "refusal must kill nothing")

    def test_record_refuses_live_markers(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "stack.json"
            rc = ts.main(["record", "--track", "t",
                          "--df-dir", "/x/df", "--state-dir",
                          "/x/state", "--display", ":99",
                          "--http-port", str(_free_port()),
                          "--df-port", str(_free_port()),
                          "--out", str(out)])
            self.assertEqual(rc, 2)
            self.assertFalse(out.exists())


class TestKillByPortEndToEnd(unittest.TestCase):
    """The snapshot-endpoint-live-proof repro (2026-12-06),
    end to end: the stack file records a daemon pid that is
    already dead, but a same-stack daemon still holds the
    recorded HTTP port. Teardown must stop that listener —
    the old code returned rc=1 with the port still listening.
    The foreign and live-marker cases must refuse (rc=3) and
    kill nothing."""

    def _dead_pid(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "pass"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        proc.wait()
        return proc.pid

    def _start(self, daemon_pid, daemon_port="recorded",
               daemon_state_dir="recorded"):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.df_dir = self.root / "df"
        self.state_dir = self.root / "state"
        self.df_dir.mkdir()
        self.state_dir.mkdir()
        self.procs = []
        self._socks = []
        sleeper = "import time; time.sleep(120)\n"
        http_sock, http_port = _bind_free()
        df_sock, df_port = _bind_free()
        self._socks = [http_sock, df_sock]
        if daemon_port == "recorded":
            daemon_port = http_port
        if daemon_state_dir == "recorded":
            daemon_state_dir = self.state_dir
        if daemon_state_dir == "foreign":
            daemon_state_dir = self.root / "other-state"
        df_exe = self.root / "Dwarf_Fortress"
        shutil.copy(sys.executable, df_exe)
        env = dict(os.environ, DISPLAY=":199",
                   URIST_TEST_LISTEN_FD=str(df_sock.fileno()))
        self.df = subprocess.Popen(
            [str(df_exe), "-c", _LISTENER_SLEEPER],
            cwd=str(self.df_dir),
            env=env, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            pass_fds=(df_sock.fileno(),))
        self.procs.append(self.df)
        df_sock.close()
        xvfb_exe = self.root / "Xvfb"
        shutil.copy(sys.executable, xvfb_exe)
        self.xvfb = subprocess.Popen(
            [str(xvfb_exe), "-c", sleeper, ":199", "-screen",
             "0", "1024x768x24"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(self.xvfb)
        dfh = self.root / "dfh.py"
        dfh.write_text(_LISTENER_SLEEPER)
        env = dict(os.environ,
                   URIST_TEST_LISTEN_FD=str(http_sock.fileno()))
        self.daemon = subprocess.Popen(
            [sys.executable, str(dfh), "daemon", "--port",
             str(daemon_port), "--df-port", str(df_port),
             "--state-dir", str(daemon_state_dir),
             "--display", ":199"],
            env=env, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            pass_fds=(http_sock.fileno(),))
        self.procs.append(self.daemon)
        http_sock.close()
        self.stack = {
            "track": "test-kill-by-port",
            "df_dir": str(self.df_dir),
            "state_dir": str(self.state_dir),
            "display": ":199",
            "http_port": http_port,
            "df_port": df_port,
            "pids": {"daemon": daemon_pid,
                     "df": self.df.pid, "xvfb": self.xvfb.pid},
        }
        self.stack_file = self.root / "stack.json"
        ts.write_stack(self.stack_file, self.stack)

    def tearDown(self):
        for proc in getattr(self, "procs", []):
            try:
                proc.kill()
            except (ProcessLookupError, PermissionError):
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        for sock in getattr(self, "_socks", []):
            try:
                sock.close()
            except OSError:
                pass
        if hasattr(self, "tmp"):
            self.tmp.cleanup()

    def _teardown_captured(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            rc = ts.main(["teardown", "--stack",
                          str(self.stack_file),
                          "--daemon-grace-seconds", "5"])
        return rc, out.getvalue() + err.getvalue()

    def test_stale_daemon_pid_listener_torn_down(self):
        self._start(daemon_pid=self._dead_pid())
        self.assertFalse(ts.port_free(self.stack["http_port"]))
        rc = ts.main(["check", "--stack", str(self.stack_file)])
        self.assertEqual(rc, 1, "check must report the stack up")
        rc, _ = self._teardown_captured()
        self.assertEqual(rc, 0)
        self.assertIsNotNone(self.daemon.poll(),
                             "port listener must be stopped")
        rc = ts.main(["check", "--stack", str(self.stack_file)])
        self.assertEqual(rc, 0, "check must report the stack down")

    def test_foreign_listener_refused_and_survives(self):
        self._start(daemon_pid=self._dead_pid(),
                    daemon_state_dir="foreign")
        rc, text = self._teardown_captured()
        self.assertEqual(rc, 3)
        for proc in self.procs:
            self.assertIsNone(proc.poll(),
                              "refusal must kill nothing")
        self.assertIn(str(self.daemon.pid), text)
        self.assertIn("other-state", text)
        self.assertIn("dfh.py daemon", text)

    def test_live_marker_listener_refused(self):
        # The listener's cmdline claims the live daemon port
        # 8766: refused as live, never killed.
        self._start(daemon_pid=self._dead_pid(), daemon_port=8766)
        rc, text = self._teardown_captured()
        self.assertEqual(rc, 3)
        self.assertIsNone(self.daemon.poll(),
                          "live listener must survive")
        self.assertIn("8766", text)


if __name__ == "__main__":
    unittest.main()
