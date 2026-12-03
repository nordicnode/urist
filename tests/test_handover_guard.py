"""Offline tests for the install-supervisor handover guard
(scripts/supervisor/handover_guard.py).

The guard must distinguish main-stack processes from scratch
processes and refuse ONLY on a genuine main-stack conflict.
2026-12-03 20:00 UTC: the old guard refused on ANY
Dwarf_Fortress process, so two tracks' scratch DFs (:97/:98,
RPC 5001/5002, daemons 8767/8768) blocked recovery while nothing
was on :99 / RPC 5000 / 8766.

The decision is a pure function of a process listing
(decide()), so every case below runs without a live system.
The live verification (guard --check against the real process
table, allow with the supervised stack up + scratch DFs running
and refuse on a staged manual main-dir DF) is a manual step,
not part of this file.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts" / "supervisor"))

from handover_guard import (  # noqa: E402
    Decision, MainStack, ProcessInfo, _daemon_flags,
    _norm_display, _xvfb_display, decide)

MAIN_DF_DIR = "/home/hatch/workspace/df-agent-harness/third_party/df_47_05"
MAIN_STATE_DIR = "/home/hatch/.config/df-agent-harness-scratch-s2"
MAIN = MainStack(df_dir=MAIN_DF_DIR, state_dir=MAIN_STATE_DIR)

_PID = [1000]


def _next_pid():
    _PID[0] += 1
    return _PID[0]


def _proc(comm, cmdline=None, cwd=None, display=None,
          supervised=False, ports=()):
    return ProcessInfo(
        pid=_next_pid(), comm=comm,
        cmdline=cmdline if cmdline is not None else [comm],
        cwd=cwd, display=display, supervised=supervised,
        ports=frozenset(ports))


def _xvfb(display, supervised=False):
    return _proc("Xvfb", ["Xvfb", display, "-screen", "0",
                          "1024x768x24"], cwd="/",
                 supervised=supervised)


def _df(cwd, display, ports=(), supervised=False):
    return _proc("Dwarf_Fortress", ["./libs/Dwarf_Fortress"],
                 cwd=cwd, display=display,
                 supervised=supervised, ports=ports)


def _daemon(port=None, df_port=None, state_dir=None,
            supervised=False, ports=()):
    args = ["/home/hatch/workspace/df-agent-harness/.venv/bin/python",
            "/home/hatch/workspace/df-agent-harness/scripts/dfh.py",
            "daemon"]
    if port is not None:
        args += ["--port", str(port)]
    if df_port is not None:
        args += ["--df-port", str(df_port)]
    if state_dir is not None:
        args += ["--state-dir", state_dir]
    return _proc("python", args, cwd="/home/hatch/workspace/df-agent-harness",
                 supervised=supervised, ports=ports)


class TestHandoverGuardAllow(unittest.TestCase):
    def test_no_processes_allows(self):
        decision = decide([], MAIN)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.conflicts, [])

    def test_only_scratch_processes_allow(self):
        # The 2026-12-03 20:00 UTC incident, as a listing: gen
        # display :97, two scratch DFs, two scratch daemons.
        # Nothing on :99 / 5000 / 8766, nothing in the main dir.
        decision = decide([
            _xvfb(":97"),
            _xvfb(":98"),
            _df("/home/hatch/workspace/scratch-df-a", ":97",
                ports={5001}),
            _df("/home/hatch/workspace/scratch-df-b", ":98",
                ports={5002}),
            _daemon(port=8767, df_port=5001,
                    state_dir="/home/hatch/.config/df-agent-harness-scratch-a"),
            _daemon(port=8768, df_port=5002,
                    state_dir="/home/hatch/.config/df-agent-harness-scratch-b"),
        ], MAIN)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.conflicts, [])

    def test_gen_display_97_alone_allows(self):
        # 2026-11-28: :97 being up used to trip the old guard.
        decision = decide([_xvfb(":97")], MAIN)
        self.assertTrue(decision.allowed)

    def test_supervised_main_processes_are_ignored(self):
        # The live stack's own processes, under urist units, are
        # not manual leftovers: a standalone --check while the
        # stack is up must allow.
        decision = decide([
            _xvfb(":99", supervised=True),
            _df(MAIN_DF_DIR, ":99", ports={5000}, supervised=True),
            _daemon(port=8766, df_port=5000, state_dir=MAIN_STATE_DIR,
                    supervised=True, ports={8766}),
        ], MAIN)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.conflicts, [])

    def test_irrelevant_processes_are_ignored(self):
        decision = decide([
            _proc("bash", ["/bin/bash"], cwd="/home/hatch"),
            _proc("python", ["/usr/bin/python3", "something.py"],
                  cwd="/tmp", ports={8080}),
        ], MAIN)
        self.assertTrue(decision.allowed)


class TestHandoverGuardRefuse(unittest.TestCase):
    def _assert_refuse_names(self, decision, proc):
        self.assertFalse(decision.allowed)
        self.assertEqual(len(decision.conflicts), 1)
        self.assertIn(f"pid {proc.pid}", decision.conflicts[0])

    def test_xvfb_99_refuses(self):
        proc = _xvfb(":99")
        self._assert_refuse_names(decide([proc], MAIN), proc)

    def test_xvfb_99_dot_0_refuses(self):
        proc = _xvfb(":99.0")
        self._assert_refuse_names(decide([proc], MAIN), proc)

    def test_df_in_main_dir_refuses(self):
        proc = _df(MAIN_DF_DIR, ":98")
        decision = decide([proc], MAIN)
        self._assert_refuse_names(decision, proc)
        self.assertIn("main DF dir", decision.conflicts[0])

    def test_df_on_display_99_refuses(self):
        proc = _df("/home/hatch/workspace/scratch-df-a", ":99")
        self._assert_refuse_names(decide([proc], MAIN), proc)

    def test_listener_on_rpc_5000_refuses(self):
        # Any process at all holding RPC 5000 is a conflict,
        # even one that is not a DF or a daemon.
        proc = _proc("python", ["/usr/bin/python3", "-m",
                                "http.server", "5000"], ports={5000})
        self._assert_refuse_names(decide([proc], MAIN), proc)

    def test_listener_on_daemon_8766_refuses(self):
        proc = _proc("python", ["/usr/bin/python3", "-m",
                                "http.server", "8766"], ports={8766})
        self._assert_refuse_names(decide([proc], MAIN), proc)

    def test_daemon_on_port_8766_refuses(self):
        proc = _daemon(port=8766, df_port=5001,
                       state_dir="/home/hatch/.config/df-agent-harness-scratch-a")
        self._assert_refuse_names(decide([proc], MAIN), proc)

    def test_daemon_on_rpc_5000_refuses(self):
        # --df-port absent defaults to 5000: a bare
        # `dfh.py daemon` fights for RPC 5000.
        proc = _daemon(port=8769,
                       state_dir="/home/hatch/.config/df-agent-harness-scratch-a")
        self.assertEqual(_daemon_flags(proc), (8769, 5000,
                         "/home/hatch/.config/df-agent-harness-scratch-a"))
        self._assert_refuse_names(decide([proc], MAIN), proc)

    def test_daemon_with_main_state_dir_refuses(self):
        proc = _daemon(port=8769, df_port=5003,
                       state_dir=MAIN_STATE_DIR)
        self._assert_refuse_names(decide([proc], MAIN), proc)

    def test_mixed_scratch_and_one_conflict_refuses_naming_only_it(self):
        scratch = _df("/home/hatch/workspace/scratch-df-a", ":98",
                      ports={5001})
        conflict = _xvfb(":99")
        decision = decide([scratch, conflict], MAIN)
        self.assertFalse(decision.allowed)
        self.assertEqual(len(decision.conflicts), 1)
        self.assertIn(f"pid {conflict.pid}", decision.conflicts[0])
        self.assertNotIn(f"pid {scratch.pid}", decision.conflicts[0])


class TestHandoverGuardFailClosed(unittest.TestCase):
    def test_df_with_unknown_cwd_and_display_refuses(self):
        proc = _df(None, None)
        proc.cmdline = ["./libs/Dwarf_Fortress"]
        decision = decide([proc], MAIN)
        self.assertFalse(decision.allowed)
        self.assertIn("cannot be determined", decision.conflicts[0])

    def test_df_with_known_scratch_cwd_but_unknown_display_refuses(self):
        # Display unknown: it could be :99. Never guessed.
        proc = _df("/home/hatch/workspace/scratch-df-a", None)
        decision = decide([proc], MAIN)
        self.assertFalse(decision.allowed)
        self.assertIn("cannot be determined", decision.conflicts[0])

    def test_df_with_unknown_cwd_but_known_scratch_display_refuses(self):
        # Cwd unknown: it could be the main dir (and would bind
        # RPC 5000 as it finishes starting). Never guessed.
        proc = _df(None, ":98")
        decision = decide([proc], MAIN)
        self.assertFalse(decision.allowed)
        self.assertIn("cannot be determined", decision.conflicts[0])

    def test_xvfb_with_unreadable_cmdline_refuses(self):
        proc = _xvfb(":98")
        proc.cmdline = None
        decision = decide([proc], MAIN)
        self.assertFalse(decision.allowed)
        self.assertIn("cannot be determined", decision.conflicts[0])

    def test_xvfb_with_no_display_arg_refuses(self):
        proc = _proc("Xvfb", ["Xvfb", "-screen", "0", "1024x768x24"],
                     cwd="/")
        decision = decide([proc], MAIN)
        self.assertFalse(decision.allowed)
        self.assertIn("cannot be determined", decision.conflicts[0])

    def test_daemon_with_unreadable_cmdline_is_not_identifiable(self):
        # A daemon is identified BY its cmdline, so one with an
        # unreadable cmdline cannot be identified as a daemon at
        # all — it is outside the guard's scope, not a fail-closed
        # daemon. The listener rule is the backstop: if it holds
        # a main port it still refuses (see the listener tests).
        # In practice cmdline is always readable as root; an
        # unreadable one is a process vanishing mid-scan.
        proc = _daemon(port=8769, df_port=5003,
                       state_dir="/home/hatch/.config/df-agent-harness-scratch-a")
        proc.cmdline = None
        decision = decide([proc], MAIN)
        self.assertTrue(decision.allowed)

    def test_daemon_with_unreadable_cmdline_but_main_port_refuses(self):
        proc = _daemon(port=8769, df_port=5003,
                       state_dir="/home/hatch/.config/df-agent-harness-scratch-a")
        proc.cmdline = None
        proc.ports = frozenset({8766})
        decision = decide([proc], MAIN)
        self.assertFalse(decision.allowed)

    def test_daemon_with_unparseable_port_refuses(self):
        proc = _daemon(port=8769, df_port=5003,
                       state_dir="/home/hatch/.config/df-agent-harness-scratch-a")
        proc.cmdline = proc.cmdline[:3] + ["--port", "notaport"]
        decision = decide([proc], MAIN)
        self.assertFalse(decision.allowed)
        self.assertIn("cannot be determined", decision.conflicts[0])

    def test_daemon_with_dangling_flag_refuses(self):
        proc = _daemon(port=8769, df_port=5003,
                       state_dir="/home/hatch/.config/df-agent-harness-scratch-a")
        proc.cmdline = proc.cmdline[:3] + ["--port"]
        decision = decide([proc], MAIN)
        self.assertFalse(decision.allowed)
        self.assertIn("cannot be determined", decision.conflicts[0])


class TestHandoverGuardParsing(unittest.TestCase):
    def test_display_normalization_table(self):
        cases = [(":99", ":99"), (":99.0", ":99"), (":98", ":98"),
                 (":0", ":0"), ("99", "99"), ("", ""), (None, None)]
        for raw, want in cases:
            with self.subTest(raw=raw):
                self.assertEqual(_norm_display(raw), want)

    def test_xvfb_display_table(self):
        cases = [
            (["Xvfb", ":99", "-screen", "0", "1024x768x24"], ":99"),
            (["Xvfb", ":98"], ":98"),
            (["Xvfb", "-screen", "0", "1024x768x24"], None),
            (["Xvfb"], None),
            (None, None),
        ]
        for cmdline, want in cases:
            with self.subTest(cmdline=cmdline):
                proc = ProcessInfo(pid=1, comm="Xvfb", cmdline=cmdline)
                self.assertEqual(_xvfb_display(proc), want)

    def test_daemon_flags_table(self):
        base = ["/usr/bin/python", "scripts/dfh.py", "daemon"]
        cases = [
            (base + ["--port", "8769", "--df-port", "5003",
                     "--state-dir", "/tmp/s"], (8769, 5003, "/tmp/s")),
            (base + ["--port=8769", "--df-port=5003"], (8769, 5003,
             "~/.config/df-agent-harness")),
            (base, (8765, 5000, "~/.config/df-agent-harness")),
            (base + ["--port"], None),
            (base + ["--port", "abc"], None),
            (None, None),
        ]
        for cmdline, want in cases:
            with self.subTest(cmdline=cmdline):
                proc = ProcessInfo(pid=1, comm="python", cmdline=cmdline)
                self.assertEqual(_daemon_flags(proc), want)

    def test_dfh_start_is_not_a_daemon(self):
        # `dfh.py start` spawns the daemon and exits; only the
        # daemon child holds ports. The launcher must not be
        # classified as a daemon conflict.
        proc = _proc("python", ["/usr/bin/python", "scripts/dfh.py",
                                "start", "--port", "8766"])
        decision = decide([proc], MAIN)
        self.assertTrue(decision.allowed)

    def test_decision_is_a_dataclass_not_a_bool(self):
        decision = decide([], MAIN)
        self.assertIsInstance(decision, Decision)
        self.assertEqual((decision.allowed, decision.conflicts,
                          decision.ignored), (True, [], []))


if __name__ == "__main__":
    unittest.main()
