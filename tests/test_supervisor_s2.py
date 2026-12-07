"""Offline tests for the supervisor repoint to S2 (2026-12-03).

After three VM replacements in one day, each costing ~10k game
ticks plus a manual recovery, the supervisor stack was repointed
from the retired region2 fort to the live S2 fort (Mörulethad):
the stack must bring up exactly the live S2 configuration after
a replacement — Xvfb :99, DF loading gen2-region7-00332-01-15
--exact, daemon on 8766 / RPC 5000 with the scratch-s2 state
dir, plus the watcher pointed at S2. These tests pin that
configuration in the repo files: a future edit that silently
re-pins the stack to another save, port, or state dir fails
here instead of on the next replacement.

No game, no real systemd, no root needed: unit fields are parsed
as text, and installer runs use a throwaway HOME and a fake
systemctl that only records argv.
"""
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYSTEMD = ROOT / "systemd"
USER_SYSTEMD = SYSTEMD / "user"
SCRIPT = ROOT / "scripts" / "install-supervisor.sh"

S2_SAVE = "gen2-region7-00332-01-15"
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
_FAKE_SYSTEMCTL = '''#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_SYSTEMCTL_LOG"
exit 0
'''


def _user_install_env(home: Path) -> tuple[dict[str, str], Path]:
    """A throwaway HOME plus a fake systemctl that only logs argv."""
    bindir = home / "bin"
    bindir.mkdir(exist_ok=True)
    log = home / "systemctl.log"
    fake = bindir / "systemctl"
    fake.write_text(_FAKE_SYSTEMCTL)
    fake.chmod(0o755)
    env = dict(os.environ, HOME=str(home),
               FAKE_SYSTEMCTL_LOG=str(log))
    env.pop("XDG_CONFIG_HOME", None)
    env.pop("URIST_USER_UNIT_DIR", None)
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    return env, log


def _execstart_argv(unit_name: str,
                    directory: Path = SYSTEMD) -> list[str]:
    """The unit's ExecStart line, parsed as an argv list."""
    text = (directory / unit_name).read_text()
    for line in text.splitlines():
        if line.startswith("ExecStart="):
            return shlex.split(line[len("ExecStart="):])
    raise AssertionError(f"{unit_name} has no ExecStart=")


def _wants(target_name: str,
           directory: Path = SYSTEMD) -> list[str]:
    text = (directory / target_name).read_text()
    for line in text.splitlines():
        if line.startswith("Wants="):
            return line[len("Wants="):].split()
    raise AssertionError(f"{target_name} has no Wants=")


# The target's Wants= is the one owner of the local unit list.
USER_UNITS = tuple(_wants("urist-stack.target", USER_SYSTEMD)) + (
    "urist-stack.target",)


def _make_checkout(home: Path, name: str = "urist",
                   omit: str | None = None) -> Path:
    """Copy the installer and user units into a fresh checkout."""
    checkout = home / name
    (checkout / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, checkout / "scripts" / "install-supervisor.sh")
    shutil.copytree(ROOT / "systemd" / "user",
                    checkout / "systemd" / "user")
    if omit is not None:
        (checkout / "systemd" / "user" / omit).unlink()
    return checkout / "scripts" / "install-supervisor.sh"


def _normalized_fields(path: Path) -> dict[str, dict[str, str]]:
    """Parse a unit after normalizing the two deployment roots."""
    home = str(Path.home())
    text = path.read_text()
    for old, new in (("%h/urist", "<repo>"),
                     (home + "/urist", "<repo>"),
                     ("/home/hatch/workspace/df-agent-harness",
                      "<repo>"),
                     ("%h", "<home>"),
                     ("/home/hatch", "<home>"),
                     (home, "<home>")):
        text = text.replace(old, new)
    out: dict[str, dict[str, str]] = {}
    section = None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            out.setdefault(section, {})
        elif "=" in line and section:
            key, value = line.split("=", 1)
            out[section][key.strip()] = value.strip()
    return out


def _parity_diffs(local: Path, system: Path) -> list[tuple[str, str,
                                                            str, str]]:
    """Non-path fields that differ between a local and VM unit.

    The user watcher alone passes --user so its recovery commands run
    in the user manager; that flag is removed before comparison.
    """
    a = _normalized_fields(local)
    b = _normalized_fields(system)
    if local.name == "urist-fort-watch.service":
        a["Service"]["ExecStart"] = a["Service"]["ExecStart"].replace(
            " --user ", " ")
    diffs = []
    for section in ("Unit", "Service"):
        for key in sorted(set(a.get(section, {}))
                          | set(b.get(section, {}))):
            av = a.get(section, {}).get(key, "<absent>")
            bv = b.get(section, {}).get(key, "<absent>")
            if av != bv:
                diffs.append((section, key, av, bv))
    return diffs


def _timeout_stop_sec(unit_name: str) -> str:
    """The unit's TimeoutStopSec value, as written."""
    text = (SYSTEMD / unit_name).read_text()
    for line in text.splitlines():
        if line.startswith("TimeoutStopSec="):
            return line[len("TimeoutStopSec="):].strip()
    raise AssertionError(f"{unit_name} has no TimeoutStopSec=")


class TestSupervisorUserUnits(unittest.TestCase):
    """The local machine runs user units, not the VM's system units.
    These tests pin the repo's user-unit source set to the real local
    stack: all four services plus the target, no machine-specific
    paths (``%h`` is the user's home), the watcher in the target, and
    the watcher's ``--user`` flag.
    """

    def test_user_unit_sources_exist(self):
        for name in USER_UNITS:
            self.assertTrue((USER_SYSTEMD / name).is_file(), name)
        self.assertIn("urist-fort-watch.service", USER_UNITS)

    def test_user_units_hold_no_checkout_path(self):
        for name in USER_UNITS:
            text = (USER_SYSTEMD / name).read_text()
            self.assertNotIn("/home/hatch", text, name)
            self.assertNotIn("/home/mikey", text, name)
            if name not in ("urist-xvfb-main.service",
                            "urist-stack.target"):
                self.assertIn("%h/urist", text, name)

    def test_user_units_use_the_live_config(self):
        daemon = _execstart_argv("urist-daemon.service", USER_SYSTEMD)
        self.assertEqual(daemon[daemon.index("--port") + 1], "8766")
        self.assertEqual(daemon[daemon.index("--df-port") + 1], "5000")
        self.assertIn("%h/.config/df-agent-harness-scratch-s2", daemon)
        df = _execstart_argv("urist-df-main.service", USER_SYSTEMD)
        self.assertEqual(df[df.index("--display") + 1], ":99")
        self.assertIn(S2_SAVE, df[df.index("--reload-cmd") + 1])
        xvfb = _execstart_argv("urist-xvfb-main.service", USER_SYSTEMD)
        self.assertEqual(xvfb[1], ":99")
        watcher = _execstart_argv("urist-fort-watch.service", USER_SYSTEMD)
        self.assertIn("--user", watcher)
        self.assertIn(S2_SAVE, watcher)

    def test_user_df_unit_starts_the_display_dependency(self):
        # The watcher never calls systemctl for Xvfb directly.
        # Restarting the DF unit is what brings the display back:
        # the user DF unit carries the Xvfb requirement/order.
        text = (USER_SYSTEMD / "urist-df-main.service").read_text()
        self.assertIn("Requires=urist-xvfb-main.service", text)
        self.assertIn("After=urist-xvfb-main.service", text)
        self.assertIn("urist-xvfb-main.service",
                      _wants("urist-stack.target", USER_SYSTEMD))

    def test_user_units_match_their_vm_sources(self):
        # systemd/ is the VM deployment and systemd/user/ the local
        # one; %h and the VM root are different spellings of the
        # same home/repo. Parity is a test, not a one-time manual
        # comparison, so a pin, port, dependency, or restart-policy
        # edit cannot land in only one deployment.
        units = ("urist-xvfb-main.service",
                 "urist-df-main.service",
                 "urist-daemon.service",
                 "urist-fort-watch.service",
                 "urist-stack.target")
        for name in units:
            diffs = _parity_diffs(USER_SYSTEMD / name, SYSTEMD / name)
            self.assertEqual(diffs, [], name)
            # The one intentional difference: a user unit enables
            # for the user's login manager, not multi-user.target.
            self.assertIn("WantedBy=default.target",
                          (USER_SYSTEMD / name).read_text(), name)

    def test_user_install_dry_run_lists_units_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            env, log = _user_install_env(home)
            # A worktree reached through $HOME/urist is the checkout
            # the units reference; the physical ROOT need not be
            # $HOME/urist itself.
            (home / "urist").symlink_to(ROOT, target_is_directory=True)
            proc = subprocess.run(
                ["bash", str(home / "urist" / "scripts" /
                             "install-supervisor.sh"),
                 "--user", "--dry-run"],
                capture_output=True, text=True, timeout=30, env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            unit_dir = home / ".config" / "systemd" / "user"
            self.assertIn(f"unit dir: {unit_dir}", proc.stdout)
            for name in USER_UNITS:
                self.assertIn(f"{unit_dir}/{name} <- "
                              f"{ROOT}/systemd/user/{name}", proc.stdout)
            self.assertFalse(unit_dir.exists())
            self.assertFalse(log.exists())

    def test_user_install_copies_all_units_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            env, log = _user_install_env(home)
            (home / "urist").symlink_to(ROOT, target_is_directory=True)
            script = home / "urist" / "scripts" / "install-supervisor.sh"
            for _ in range(2):
                proc = subprocess.run(
                    ["bash", str(script), "--user"],
                    capture_output=True, text=True, timeout=30, env=env)
                self.assertEqual(proc.returncode, 0, proc.stderr)
            unit_dir = home / ".config" / "systemd" / "user"
            self.assertTrue(unit_dir.is_dir())
            self.assertEqual(sorted(p.name for p in unit_dir.iterdir()),
                             sorted(USER_UNITS))
            for name in USER_UNITS:
                source = (ROOT / "systemd" / "user" / name).read_bytes()
                installed = (unit_dir / name).read_bytes()
                self.assertEqual(installed, source, name)
            self.assertEqual(log.read_text().splitlines(),
                             ["--user daemon-reload",
                              "--user enable urist-stack.target"] * 2)

    def test_user_install_refuses_a_worktree_checkout(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            script = _make_checkout(
                home, name="urist-worktrees/year-run-336")
            env, log = _user_install_env(home)
            proc = subprocess.run(
                ["bash", str(script), "--user"],
                capture_output=True, text=True, timeout=30, env=env)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("must run from the checkout at", proc.stderr)
            self.assertFalse((home / ".config").exists())
            self.assertFalse(log.exists())

    def test_user_install_refuses_missing_source_before_writing(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            script = _make_checkout(home, omit="urist-daemon.service")
            env, log = _user_install_env(home)
            proc = subprocess.run(
                ["bash", str(script), "--user"],
                capture_output=True, text=True, timeout=30, env=env)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("missing user unit source", proc.stderr)
            self.assertIn("urist-daemon.service", proc.stderr)
            self.assertFalse((home / ".config" / "systemd" /
                              "user").exists())
            self.assertFalse(log.exists())

    @unittest.skipIf(os.geteuid() == 0,
                     "root bypasses directory write permissions")
    def test_user_install_refuses_unwritable_destination(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            env, log = _user_install_env(home)
            (home / "urist").symlink_to(ROOT, target_is_directory=True)
            unit_dir = home / ".config" / "systemd" / "user"
            unit_dir.mkdir(parents=True)
            unit_dir.chmod(0o500)
            try:
                proc = subprocess.run(
                    ["bash", str(home / "urist" / "scripts" /
                                 "install-supervisor.sh"),
                     "--user"],
                    capture_output=True, text=True, timeout=30, env=env)
            finally:
                unit_dir.chmod(0o700)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("not writable", proc.stderr)
            self.assertFalse(log.exists())


class TestSupervisorS2Repoint(unittest.TestCase):
    def test_df_main_loads_s2_save_exact(self):
        argv = _execstart_argv("urist-df-main.service")
        self.assertIn("--display", argv)
        self.assertEqual(argv[argv.index("--display") + 1], ":99")
        reload_cmd = argv[argv.index("--reload-cmd") + 1]
        self.assertIn(S2_SAVE, reload_cmd)
        self.assertIn("--exact", reload_cmd.split())
        # The pin must be the S2 save and nothing else: no
        # retired region2 save, no bare region name that would
        # resolve to the newest dated backup.
        self.assertNotIn("region2", reload_cmd)
        self.assertNotIn("region6", reload_cmd)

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
        self.assertIn(f"dfh.py\" stop --state-dir {S2_STATE_DIR}",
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
        self.assertIn(S2_SAVE, text)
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
            self.assertNotIn("region6-01050-01-15", text, name)


if __name__ == "__main__":
    unittest.main()
