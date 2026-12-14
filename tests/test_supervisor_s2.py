"""Offline tests for the supervisor repoint to S2 (2026-12-03).

After three VM replacements in one day, each costing ~10k game
ticks plus a manual recovery, the supervisor stack was repointed
from the retired region2 fort to the live S2 fort (Mörulethad):
the stack must bring up exactly the live S2 configuration after
a replacement — Xvfb :99, DF loading the live-save pointer
({save} --exact, lineage anchor DERIVED from the pointer;
2026-12-11: the old folder pin went stale at 332 while the
live fort was the 341 dated backup; 2026-12-14: the
hardcoded fallback anchor named the retired region7 base
while the live lineage was region6), daemon on 8766 / RPC
5000 with the scratch-s2 state
dir, plus the watcher pointed at S2. These tests pin that
configuration in the repo files: a future edit that silently
re-pins the stack to another save, port, or state dir fails
here instead of on the next replacement.

No game, no systemd, no root needed: the unit files and the
install script are parsed as text.
"""
import re
import shlex
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYSTEMD = ROOT / "systemd"
SCRIPT = ROOT / "scripts" / "install-supervisor.sh"

# The retired Mörulethad base: it must NOT appear as a pin
# in any unit or the install script (history comments in
# urist-df-main.service excepted — ExecStart is what runs).
RETIRED_SAVE = "gen2-region7-00332-01-15"
S2_STATE_DIR = "/home/hatch/.config/df-agent-harness-scratch-s2"
S2_UNITS = (
    "urist-xvfb-main.service",
    "urist-df-main.service",
    "urist-daemon.service",
    "urist-fort-watch.service",
)
SCRATCH_UNITS = (
    "urist-xvfb-scratch.service",
    "urist-df-scratch.service",
    "urist-daemon-scratch.service",
)


def _execstart_argv(unit_name: str) -> list[str]:
    """The unit's ExecStart line, parsed as an argv list."""
    text = (SYSTEMD / unit_name).read_text()
    for line in text.splitlines():
        if line.startswith("ExecStart="):
            return shlex.split(line[len("ExecStart="):])
    raise AssertionError(f"{unit_name} has no ExecStart=")


def _wants(target_name: str) -> list[str]:
    text = (SYSTEMD / target_name).read_text()
    for line in text.splitlines():
        if line.startswith("Wants="):
            return line[len("Wants="):].split()
    raise AssertionError(f"{target_name} has no Wants=")


def _timeout_stop_sec(unit_name: str) -> str:
    """The unit's TimeoutStopSec value, as written."""
    text = (SYSTEMD / unit_name).read_text()
    for line in text.splitlines():
        if line.startswith("TimeoutStopSec="):
            return line[len("TimeoutStopSec="):].strip()
    raise AssertionError(f"{unit_name} has no TimeoutStopSec=")


class TestSupervisorS2Repoint(unittest.TestCase):
    def test_df_main_loads_s2_save_exact(self):
        argv = _execstart_argv("urist-df-main.service")
        self.assertIn("--display", argv)
        self.assertEqual(argv[argv.index("--display") + 1], ":99")
        reload_cmd = argv[argv.index("--reload-cmd") + 1]
        # No folder pin in the reload command any more: {save}
        # is resolved from the live-save pointer, then loaded
        # --exact. A hard-coded folder here is the stale-pin
        # defect (332 pin vs 341 live fort, 2026-12-11).
        self.assertIn("{save}", reload_cmd.split())
        self.assertNotIn(RETIRED_SAVE, reload_cmd)
        self.assertIn("--exact", reload_cmd.split())
        self.assertNotIn("region2", reload_cmd)
        self.assertNotIn("region6", reload_cmd)
        # Pointer wiring: S2 state dir pointer/journal/denylist,
        # S2 reload-request file. NO --fallback-save anchor
        # pin: the lineage derives from the pointer, so a
        # fort change cannot strand the anchor on a retired
        # fort (2026-12-14).
        self.assertEqual(
            argv[argv.index("--save-pointer") + 1],
            f"{S2_STATE_DIR}/live-save.json")
        self.assertNotIn("--fallback-save", argv)
        self.assertNotIn(RETIRED_SAVE, argv)
        self.assertEqual(
            argv[argv.index("--journal-db") + 1],
            f"{S2_STATE_DIR}/journal.db")
        self.assertEqual(
            argv[argv.index("--dead-saves") + 1],
            f"{S2_STATE_DIR}/dead-saves.txt")
        self.assertEqual(
            argv[argv.index("--request-file") + 1],
            f"{S2_STATE_DIR}/reload-request")
        # install-supervisor.sh must not hardcode an anchor
        # either: its pre-flight resolve derives the lineage
        # from the pointer, same as df-main.
        text = SCRIPT.read_text()
        self.assertNotIn("FALLBACK_SAVE=", text)
        self.assertNotIn(RETIRED_SAVE, text)

    def test_daemon_serves_s2_on_8766(self):
        argv = _execstart_argv("urist-daemon.service")
        self.assertEqual(argv[argv.index("--port") + 1], "8766")
        self.assertEqual(argv[argv.index("--df-port") + 1], "5000")
        self.assertEqual(argv[argv.index("--state-dir") + 1],
                         S2_STATE_DIR)

    def test_stack_target_is_exactly_the_s2_stack(self):
        wants = _wants("urist-stack.target")
        self.assertEqual(sorted(wants), sorted(S2_UNITS))
        for scratch in SCRATCH_UNITS:
            self.assertNotIn(scratch, wants)

    def test_install_script_stack_matches_target(self):
        # install-supervisor.sh's STACK_UNITS must be the same
        # list the target Wants=, or step 2 repairs / step 5
        # verifies a different stack than the target starts.
        text = SCRIPT.read_text()
        m = re.search(r"STACK_UNITS=\(\n(.*?)\n\)", text, re.S)
        self.assertIsNotNone(m, "STACK_UNITS block not found")
        units = re.findall(r"(\S+\.service)", m.group(1))
        self.assertEqual(sorted(units), sorted(S2_UNITS))

    def test_install_script_health_check_is_8766(self):
        # The handover path waits for the daemon on the port the
        # daemon unit actually serves; 8765 is the retired main
        # port and would time out after 5 minutes.
        text = SCRIPT.read_text()
        self.assertIn("http://127.0.0.1:8766/v1/health", text)
        self.assertNotIn("http://127.0.0.1:8765/v1/health", text)

    def test_install_script_stops_the_s2_daemon(self):
        # A bare `dfh.py stop` targets the default state dir
        # (the retired main fort) and would leave the live S2
        # daemon on 8766 running to fight the supervised one.
        text = SCRIPT.read_text()
        # The stop names the S2 state dir via $STATE_DIR,
        # whose production default is the S2 dir.
        self.assertIn('dfh.py" stop --state-dir "$STATE_DIR"',
                      text)
        self.assertIn(
            f'STATE_DIR="${{URIST_STATE_DIR:-{S2_STATE_DIR}}}"',
            text)

    def test_watcher_is_a_vm_system_unit_for_s2(self):
        text = (SYSTEMD / "urist-fort-watch.service").read_text()
        # No Mikey-machine paths anywhere in the file: the S1 user
        # unit this replaced is gone from the VM stack.
        self.assertNotIn("/home/mikey", text)
        # No --user flag on the ExecStart line (the header comment
        # may mention it in prose; the command itself must not
        # carry it — this is a system unit, not a user unit).
        argv = _execstart_argv("urist-fort-watch.service")
        self.assertNotIn("--user", argv)
        # No --save lineage pin (2026-12-14): the watcher
        # derives its anchor from the pointer in the state
        # dir, following a fort change without a unit edit.
        self.assertNotIn("--save", argv)
        self.assertNotIn(RETIRED_SAVE, argv)
        self.assertIn(S2_STATE_DIR, text)
        self.assertIn("WantedBy=multi-user.target", text)

    def test_daemon_stop_timeout_covers_unverified_quicksave(self):
        # 2026-12-03: the stop-time quicksave burns its full 90 s
        # poll when the save cannot be verified, on top of the
        # season record, the fort probe, and the 5 s poller stop —
        # graceful stops measured 96-100 s from the season record
        # alone, and TimeoutStopSec=120 SIGKILLed the 12:36,
        # 15:05, 17:41, and 18:47 stops (the 18:47 one needed
        # ~130 s: a 34 s lock wait behind an in-flight tick + the
        # 90 s poll + teardown). 180 covers the unverified-save
        # worst case with margin; a verified save exits the poll
        # early — the scratch stop measured 90 s with SIGTERM
        # landing mid-tick. Both daemon units share the
        # stop path, so both carry the same value.
        for name in ("urist-daemon.service",
                     "urist-daemon-scratch.service"):
            self.assertEqual(_timeout_stop_sec(name), "180", name)

    def test_no_unit_points_at_the_retired_region2_save(self):
        # The retired fort must not be loadable by any unit the
        # stack starts. (The scratch units are out of the stack
        # and carry their own saves; the check is the S2 units.)
        for name in S2_UNITS:
            text = (SYSTEMD / name).read_text()
            self.assertNotIn("region2-00125-04-12", text, name)
            # No ExecStart may pin ANY save folder/anchor —
            # the pointer is the only source (the S1 base
            # region6-01050-01-15 included; the live gen2-
            # region6 base must not be pinned either, it
            # would go stale the same way).
            argv = _execstart_argv(name)
            self.assertNotIn("--fallback-save", argv, name)
            self.assertNotIn("region6-01050-01-15",
                             " ".join(argv), name)


if __name__ == "__main__":
    unittest.main()
