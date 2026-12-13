"""Offline tests for scripts/install-supervisor.sh step 2 (VG-9).

VG-9 (2026-11-29): step 2 only checked whether urist-stack.target
was active, so a partially-failed stack — df-main failed on
start-limit-hit while the target still read active — made the
script exit 0 and repair nothing. Step 2 must now check all four
units: healthy stack -> no-op; partially-failed stack -> repair
just the non-active units in place; inactive target -> handover.

The S2 stack (2026-12-03) is four units: xvfb-main, df-main,
daemon, fort-watch. The scratch units are not supervised and
never appear here.

No game, no systemd, no root needed: the script is driven with a
fake systemctl/id/pgrep on PATH (the established fake-binary
pattern, cf. test_fort_reload.py) and the script's own test seams
URIST_SYSTEMD_UNIT_DIR / URIST_SYSTEMD_RUN_DIR pointing at temp
dirs, so step 1 installs into a scratch dir and the root /
systemd-is-PID-1 guards still run. The real guards are not
weakened: the seams only change which directories are probed, and
the fake id only exists on the test's PATH.
"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parent.parent
          / "scripts" / "install-supervisor.sh")

FOUR = (
    "urist-xvfb-main.service",
    "urist-df-main.service",
    "urist-daemon.service",
    "urist-fort-watch.service",
)

_FAKE_SYSTEMCTL = '''#!/usr/bin/env python3
"""Fake systemctl for install-supervisor tests.

State file JSON: {"target": <state>, "units": {name: <state>},
"broken": [names]}. States: active / failed / inactive /
activating. Every invocation is appended to the log file.
`start` on a broken unit exits 1 and leaves it as-is; otherwise
it makes the unit active (a start on an activating unit waits the
in-progress start out, so it lands active too).
"""
import json
import os
import sys
from pathlib import Path

state_file = Path(os.environ["FAKE_SYSTEMCTL_STATE"])
log_file = Path(os.environ["FAKE_SYSTEMCTL_LOG"])
log_file.open("a").write(" ".join(sys.argv[1:]) + "\\n")
state = json.loads(state_file.read_text())
args = [a for a in sys.argv[1:] if a not in ("--quiet", "--no-pager")]
cmd, names = args[0], args[1:]


def _state_of(name):
    if name == "urist-stack.target":
        return state["target"]
    return state["units"].get(name, "inactive")


if cmd == "is-active":
    for name in names:
        print(_state_of(name))
    sys.exit(0 if all(_state_of(n) == "active" for n in names) else 3)
if cmd == "is-failed":
    sys.exit(0 if _state_of(names[0]) == "failed" else 1)
if cmd == "reset-failed":
    for name in names:
        if state["units"].get(name) == "failed":
            state["units"][name] = "inactive"
    state_file.write_text(json.dumps(state))
    sys.exit(0)
if cmd == "start":
    for name in names:
        if name == "urist-stack.target":
            state["target"] = "active"
            # Starting the target starts its Wants= units too.
            for unit in state["units"]:
                state["units"][unit] = "active"
        elif name in state.get("broken", []):
            state_file.write_text(json.dumps(state))
            sys.exit(1)
        else:
            state["units"][name] = "active"
    state_file.write_text(json.dumps(state))
    sys.exit(0)
if cmd in ("daemon-reload", "enable", "status"):
    if cmd == "status":
        for name in names:
            print(f"● {name} - {_state_of(name)}")
    sys.exit(0)
sys.exit(0)
'''

_FAKE_ID = """#!/bin/sh
if [ "$1" = "-u" ]; then echo 0; else echo "uid=0(root) gid=0(root)"; fi
"""

_FAKE_PGREP = """#!/bin/sh
[ -n "$FAKE_PGREP_LOG" ] && echo "$*" >> "$FAKE_PGREP_LOG"
case "$*" in
  *m1_driver.py*) [ "${FAKE_PGREP_M1:-0}" = "1" ] ;;
  *) exit 1 ;;
esac
"""

_FAKE_PKILL = """#!/bin/sh
[ -n "$FAKE_PKILL_LOG" ] && echo "$*" >> "$FAKE_PKILL_LOG"
exit 0
"""

_FAKE_CURL = """#!/bin/sh
[ -n "$FAKE_CURL_LOG" ] && echo "$*" >> "$FAKE_CURL_LOG"
[ "${FAKE_CURL_HEALTHY:-1}" = "1" ]
"""

_FAKE_GUARD = """#!/bin/sh
# Stand-in for the handover-guard command (URIST_HANDOVER_GUARD_CMD
# seam): exits ${FAKE_GUARD_EXIT:-0}, logging the invocation.
[ -n "$FAKE_GUARD_LOG" ] && echo "$*" >> "$FAKE_GUARD_LOG"
if [ "${FAKE_GUARD_EXIT:-0}" = "0" ]; then
  echo "handover-guard: ALLOW — no manual main-stack process"
else
  echo "handover-guard: REFUSE — manual main-stack process(es) still alive" >&2
  echo "handover-guard: conflict: pid 9999 Dwarf_Fortress [./libs/Dwarf_Fortress]: DF cwd is the main DF dir" >&2
fi
exit "${FAKE_GUARD_EXIT:-0}"
"""


def _all_active(**overrides):
    units = {name: "active" for name in FOUR}
    units.update(overrides)
    return {"target": "active", "units": units, "broken": []}


class TestInstallSupervisorStep2(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.bindir = self.tmp / "bin"
        self.bindir.mkdir()
        for name, body in (("systemctl", _FAKE_SYSTEMCTL),
                           ("id", _FAKE_ID),
                           ("pgrep", _FAKE_PGREP),
                           ("pkill", _FAKE_PKILL),
                           ("curl", _FAKE_CURL),
                           ("fake-guard", _FAKE_GUARD)):
            p = self.bindir / name
            p.write_text(body)
            p.chmod(0o755)
        self.units_dir = self.tmp / "units"
        self.units_dir.mkdir()
        self.run_dir = self.tmp / "run-systemd"
        self.run_dir.mkdir()
        self.state_file = self.tmp / "state.json"
        self.calls_file = self.tmp / "calls.log"
        self.pgrep_file = self.tmp / "pgrep.log"
        self.pkill_file = self.tmp / "pkill.log"
        self.curl_file = self.tmp / "curl.log"
        self.guard_file = self.tmp / "guard.log"

    def tearDown(self):
        self._td.cleanup()

    def _run(self, state, argv=(), m1=False, guard_exit=0, script=None):
        self.state_file.write_text(json.dumps(state))
        self.calls_file.write_text("")
        self.pgrep_file.write_text("")
        self.pkill_file.write_text("")
        self.curl_file.write_text("")
        self.guard_file.write_text("")
        env = dict(os.environ)
        env["PATH"] = (str(self.bindir) + os.pathsep
                       + env["PATH"])
        env["URIST_SYSTEMD_UNIT_DIR"] = str(self.units_dir)
        env["URIST_SYSTEMD_RUN_DIR"] = str(self.run_dir)
        # Hermetic pointer pre-flight (2026-12-13): without
        # these seams the script resolves the LIVE pointer,
        # whose save lineage changed with the new fort and
        # refuses (rc 7) inside an offline test.
        env["URIST_STATE_DIR"] = str(self.tmp / "state")
        env["URIST_SAVE_DIR"] = str(self.tmp / "save")
        env["FAKE_SYSTEMCTL_STATE"] = str(self.state_file)
        env["FAKE_SYSTEMCTL_LOG"] = str(self.calls_file)
        env["FAKE_PGREP_LOG"] = str(self.pgrep_file)
        env["FAKE_PGREP_M1"] = "1" if m1 else "0"
        env["FAKE_PKILL_LOG"] = str(self.pkill_file)
        env["FAKE_CURL_LOG"] = str(self.curl_file)
        env["FAKE_GUARD_LOG"] = str(self.guard_file)
        env["FAKE_GUARD_EXIT"] = str(guard_exit)
        env["URIST_HANDOVER_GUARD_CMD"] = str(self.bindir / "fake-guard")
        if hasattr(self, "fake_python_file"):
            self.fake_python_file.write_text("")
            env["FAKE_PYTHON_LOG"] = str(self.fake_python_file)
        proc = subprocess.run(
            ["bash", str(script or SCRIPT), *argv],
            capture_output=True, text=True, timeout=60, env=env)
        calls = self.calls_file.read_text().splitlines()
        final = json.loads(self.state_file.read_text())
        return proc, calls, final

    def _calls_starting(self, calls, verb):
        return [c for c in calls if c.startswith(verb + " ")]

    def test_healthy_stack_is_a_noop(self):
        proc, calls, final = self._run(_all_active())
        self.assertEqual(proc.returncode, 0)
        self.assertIn("already supervised", proc.stdout)
        # Step 1 ran (units installed into the scratch dir)...
        # 7 stack/scratch units + prune-scratch service/timer.
        self.assertEqual(len(list(self.units_dir.iterdir())), 9)
        # ...but no unit was reset or started, and the target
        # was never (re)started: the handover was not taken.
        self.assertEqual(self._calls_starting(calls, "reset-failed"),
                         [])
        self.assertEqual(self._calls_starting(calls, "start"), [])
        self.assertEqual(self.pgrep_file.read_text(), "")
        self.assertEqual(final["units"],
                         {name: "active" for name in FOUR})

    def test_failed_unit_repaired_in_place(self):
        # The VG-9 incident: df-main failed, target still active.
        state = _all_active(**{"urist-df-main.service": "failed"})
        proc, calls, final = self._run(state)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("REPAIR-OK", proc.stdout)
        self.assertIn("reset-failed urist-df-main.service", calls)
        self.assertIn("start urist-df-main.service", calls)
        # Only the failed unit was touched; the three healthy
        # units were never reset or started, and the handover
        # (which would kill healthy supervised processes) was
        # not taken: no target start, no pgrep at all.
        self.assertEqual(self._calls_starting(calls, "reset-failed"),
                         ["reset-failed urist-df-main.service"])
        self.assertEqual(self._calls_starting(calls, "start"),
                         ["start urist-df-main.service"])
        self.assertEqual(self.pgrep_file.read_text(), "")
        self.assertEqual(final["units"],
                         {name: "active" for name in FOUR})

    def test_two_failed_units_both_repaired(self):
        state = _all_active(
            **{"urist-df-main.service": "failed",
               "urist-daemon.service": "failed"})
        proc, calls, final = self._run(state)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("REPAIR-OK", proc.stdout)
        self.assertEqual(
            self._calls_starting(calls, "reset-failed"),
            ["reset-failed urist-df-main.service",
             "reset-failed urist-daemon.service"])
        self.assertEqual(
            self._calls_starting(calls, "start"),
            ["start urist-df-main.service",
             "start urist-daemon.service"])
        self.assertEqual(final["units"],
                         {name: "active" for name in FOUR})

    def test_inactive_unit_started_without_reset(self):
        # Inactive is not failed: no reset-failed, just a start.
        state = _all_active(**{"urist-daemon.service": "inactive"})
        proc, calls, final = self._run(state)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("REPAIR-OK", proc.stdout)
        self.assertEqual(self._calls_starting(calls, "reset-failed"),
                         [])
        self.assertEqual(self._calls_starting(calls, "start"),
                         ["start urist-daemon.service"])
        self.assertEqual(final["units"]["urist-daemon.service"],
                         "active")

    def test_activating_unit_started_not_restarted(self):
        # An activating unit is not active yet; start waits the
        # in-progress start out instead of killing it (no
        # restart call anywhere in the repair path).
        state = _all_active(**{"urist-df-main.service": "activating"})
        proc, calls, final = self._run(state)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("REPAIR-OK", proc.stdout)
        self.assertNotIn("restart", " ".join(calls))
        self.assertEqual(self._calls_starting(calls, "start"),
                         ["start urist-df-main.service"])
        self.assertEqual(final["units"]["urist-df-main.service"],
                         "active")

    def test_unrepairable_unit_exits_nonzero(self):
        state = _all_active(**{"urist-df-main.service": "failed"})
        state["broken"] = ["urist-df-main.service"]
        proc, calls, final = self._run(state)
        self.assertEqual(proc.returncode, 6)
        self.assertIn("repair failed", proc.stderr)
        # reset-failed still ran (failed -> inactive); the failed
        # start did not abort the script outright — the final
        # verify decided exit 6.
        self.assertIn("reset-failed urist-df-main.service", calls)
        self.assertIn("start urist-df-main.service", calls)
        self.assertEqual(final["units"]["urist-df-main.service"],
                         "inactive")

    def test_target_inactive_takes_handover_path(self):
        # Target inactive: step 2 must NOT no-op. The handover
        # path is proven entered by step 3 refusing on a live
        # M1 run (exit 3) — before any unit is reset or started.
        state = {"target": "inactive",
                 "units": {name: "inactive" for name in FOUR},
                 "broken": []}
        proc, calls, _ = self._run(state, m1=True)
        self.assertEqual(proc.returncode, 3)
        self.assertIn("M1 run is in progress", proc.stderr)
        self.assertEqual(self._calls_starting(calls, "reset-failed"),
                         [])
        self.assertEqual(self._calls_starting(calls, "start"), [])
        self.assertIn("is-active --quiet urist-stack.target", calls)

    def test_install_only_exits_before_step_2(self):
        state = {"target": "inactive",
                 "units": {name: "inactive" for name in FOUR},
                 "broken": []}
        proc, calls, _ = self._run(state, argv=("--install-only",))
        self.assertEqual(proc.returncode, 0)
        self.assertIn("leaving running processes alone", proc.stdout)
        self.assertEqual(
            [c for c in calls if c.startswith("is-active")], [])
        self.assertEqual(self.pgrep_file.read_text(), "")


def _inactive_stack():
    return {"target": "inactive",
            "units": {name: "inactive" for name in FOUR},
            "broken": []}


class TestInstallSupervisorStep4Guard(unittest.TestCase):
    """Step 4 handover guard (2026-12-03): the guard decision
    lives in scripts/supervisor/handover_guard.py; the script
    only calls it (URIST_HANDOVER_GUARD_CMD seam) and exits 4
    on refuse. The guard's own allow/refuse/fail-closed cases
    are pinned in test_handover_guard.py; these tests pin the
    script's wiring: refuse -> no target start, allow ->
    handover proceeds to HANDOVER-OK.

    Step 4 runs `dfh.py stop` and `kill_df` against the live
    state dir / DF dir, so these tests NEVER run the script
    from a checkout with a real .venv (on the main checkout
    that would stop the live daemon and kill the live DF).
    They run a copy of the script from a scratch harness dir
    whose .venv/bin/python is a stub that only logs: step 4's
    stop/kill calls land on the stub, and pkill/curl are faked
    on PATH like the rest.
    """

    def setUp(self):
        self._inner = TestInstallSupervisorStep2()
        self._inner.setUp()
        # _run is the inner's method (self is the inner object),
        # so the stub-python log path lives on the inner.
        self._inner.fake_python_file = self._inner.tmp / "python.log"
        self.__dict__.update(self._inner.__dict__)
        import shutil
        repo = Path(__file__).resolve().parent.parent
        self.harness = self.tmp / "harness"
        (self.harness / "scripts").mkdir(parents=True)
        (self.harness / "systemd").mkdir()
        shutil.copy(SCRIPT,
                    self.harness / "scripts" / "install-supervisor.sh")
        for unit in (repo / "systemd").glob("urist-*"):
            shutil.copy(unit, self.harness / "systemd" / unit.name)
        venv_bin = self.harness / ".venv" / "bin"
        venv_bin.mkdir(parents=True)
        fake_python = venv_bin / "python"
        fake_python.write_text(
            "#!/bin/sh\n"
            "[ -n \"$FAKE_PYTHON_LOG\" ] && echo \"$*\" >> "
            "\"$FAKE_PYTHON_LOG\"\n"
            "exit 0\n")
        fake_python.chmod(0o755)
        self.fake_python_file = self.tmp / "python.log"
        self.script = self.harness / "scripts" / "install-supervisor.sh"

    def tearDown(self):
        self._inner.tearDown()

    def _run(self, *args, **kwargs):
        kwargs.setdefault("script", self.script)
        return self._inner._run(*args, **kwargs)

    def test_guard_refuse_exits_4_without_starting_target(self):
        proc, calls, final = self._run(_inactive_stack(), guard_exit=4)
        self.assertEqual(proc.returncode, 4)
        self.assertIn("conflict", proc.stderr)
        self.assertIn("not starting the target", proc.stderr)
        # The target was never started and the daemon health
        # check never ran: the handover stopped at the guard.
        self.assertNotIn("start urist-stack.target", calls)
        self.assertEqual(self.curl_file.read_text(), "")
        self.assertEqual(final["target"], "inactive")
        # Step 4 did try to stop the manual stack first (Xvfb :99,
        # dfh stop, kill_df) — all against the stubs, never live.
        self.assertIn("Xvfb :99", self.pkill_file.read_text())
        python_log = self.fake_python_file.read_text()
        self.assertIn("dfh.py stop", python_log)
        self.assertIn("kill_df", python_log)

    def test_guard_allow_proceeds_to_handover_ok(self):
        proc, calls, final = self._run(_inactive_stack(), guard_exit=0)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("HANDOVER-OK", proc.stdout)
        self.assertIn("start urist-stack.target", calls)
        self.assertIn("127.0.0.1:8766/v1/health",
                      self.curl_file.read_text())
        self.assertEqual(final["target"], "active")
        self.assertEqual(final["units"],
                         {name: "active" for name in FOUR})


if __name__ == "__main__":
    unittest.main()
