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
                           ("pgrep", _FAKE_PGREP)):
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

    def tearDown(self):
        self._td.cleanup()

    def _run(self, state, argv=(), m1=False):
        self.state_file.write_text(json.dumps(state))
        self.calls_file.write_text("")
        self.pgrep_file.write_text("")
        env = dict(os.environ)
        env["PATH"] = (str(self.bindir) + os.pathsep
                       + env["PATH"])
        env["URIST_SYSTEMD_UNIT_DIR"] = str(self.units_dir)
        env["URIST_SYSTEMD_RUN_DIR"] = str(self.run_dir)
        env["FAKE_SYSTEMCTL_STATE"] = str(self.state_file)
        env["FAKE_SYSTEMCTL_LOG"] = str(self.calls_file)
        env["FAKE_PGREP_LOG"] = str(self.pgrep_file)
        env["FAKE_PGREP_M1"] = "1" if m1 else "0"
        proc = subprocess.run(
            ["bash", str(SCRIPT), *argv],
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
        self.assertEqual(len(list(self.units_dir.iterdir())), 7)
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


if __name__ == "__main__":
    unittest.main()
