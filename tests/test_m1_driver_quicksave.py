"""Offline tests for the M1 driver's periodic quicksave
(year-run-save-strategy, SCOPE.md §5 item 2).

The driver schedules a mid-run quicksave every N game days
(default 7) and verifies it on disk + journal.db — never from
the quicksave status field. Tested by loading
scripts/m1_driver.py directly, the same pattern as
test_m1_driver_helpers.py, with a fake daemon and temp dirs
standing in for the scratch stack. No game, no daemon.
"""
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

_SPEC = importlib.util.spec_from_file_location(
    "m1_driver",
    Path(__file__).resolve().parent.parent / "scripts" / "m1_driver.py")
m1_driver = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(m1_driver)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dfagent_harness import quicksave_verify as qv  # noqa: E402

SAVE = "region2-00125-04-01"
BACKUP = "region2-00125-04-01-00125-04-17"


class TestQuicksaveIntervalTicks(unittest.TestCase):
    def test_default_seven_days(self):
        self.assertEqual(m1_driver.DEFAULT_QUICKSAVE_EVERY_DAYS, 7.0)
        self.assertEqual(m1_driver.quicksave_interval_ticks(7.0), 8400)

    def test_fractional_days(self):
        self.assertEqual(m1_driver.quicksave_interval_ticks(0.5), 600)
        self.assertEqual(m1_driver.quicksave_interval_ticks(1.0), 1200)

    def test_zero_and_negative_disable(self):
        self.assertEqual(m1_driver.quicksave_interval_ticks(0), 0)
        self.assertEqual(m1_driver.quicksave_interval_ticks(-3.0), 0)

    def test_non_finite_disables(self):
        self.assertEqual(
            m1_driver.quicksave_interval_ticks(float("inf")), 0)
        self.assertEqual(
            m1_driver.quicksave_interval_ticks(float("nan")), 0)

    def test_malformed_input_table(self):
        # Non-numeric input is a programming error, never a
        # guessed interval (malformed-input rule).
        for bad in ("7", None, True, [7.0]):
            with self.assertRaises(TypeError, msg=repr(bad)):
                m1_driver.quicksave_interval_ticks(bad)


class _FakeDaemon:
    """Stands in for DaemonClient: daemon_control names the save
    dir; post() performs the save on disk the way the real
    daemon's _quicksave_if_due does (world.sav advances, dated
    backup lands) — or, when landing=False, reports done while
    writing nothing, the pilot's lying-status case."""

    def __init__(self, save_root: Path, landing: bool = True):
        self.save_root = save_root
        self.landing = landing
        self.posts: list[str] = []

    def daemon_control(self) -> dict:
        return {"save_dir": SAVE, "quicksave": {"state": "idle"}}

    def post(self, path: str, body: dict | None = None) -> dict:
        self.posts.append(path)
        if self.landing:
            base = self.save_root / SAVE
            now = time.time() + 5
            os.utime(base / "world.sav", (now, now))
            backup = self.save_root / BACKUP
            backup.mkdir(exist_ok=True)
            (backup / "world.sav").write_bytes(b"backup")
        return {"accepted": True, "state": "done"}


def _make_driver(tmp: Path, landing: bool = True):
    """A driver instance built without __init__ (no token file,
    no model): only the attributes _quicksave_and_verify reads."""
    state_dir = tmp / "state"
    df_dir = tmp / "df"
    save_root = df_dir / "data" / "save"
    (save_root / SAVE).mkdir(parents=True)
    (save_root / SAVE / "world.sav").write_bytes(b"base")
    state_dir.mkdir(parents=True)
    (state_dir / "config.json").write_text(json.dumps(
        {"df_dir": str(df_dir)}))
    (state_dir / "fort-identity.json").write_text(
        json.dumps({"fort": SAVE}))
    conn = sqlite3.connect(str(state_dir / "journal.db"))
    conn.execute(
        "CREATE TABLE daemon_events (id INTEGER PRIMARY KEY "
        "AUTOINCREMENT, at REAL NOT NULL, tick INTEGER, "
        "year INTEGER, kind TEXT NOT NULL, detail TEXT)")
    conn.commit()
    conn.close()
    driver = m1_driver.M1Driver.__new__(m1_driver.M1Driver)
    driver.args = SimpleNamespace(
        state_dir=str(state_dir),
        quicksave_every_days=7.0)
    driver.daemon = _FakeDaemon(save_root, landing=landing)
    driver.out = tmp / "run.jsonl"
    driver.tick_no = 1
    driver.quicksaves = []
    driver._next_quicksave_tick = None
    return driver, state_dir


class TestDriverQuicksaveAndVerify(unittest.TestCase):
    def test_verified_ok_and_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, _state = _make_driver(Path(tmp))
            verdict = driver._quicksave_and_verify("periodic")
            self.assertEqual(verdict["verdict"], "ok")
            self.assertEqual(verdict["new_backup"], BACKUP)
            self.assertTrue(verdict["world_sav_advanced"])
            # The status field is recorded, informational only —
            # the verdict came from disk, not from it.
            self.assertEqual(verdict.get("status_field"), "done")
            self.assertEqual(len(driver.quicksaves), 1)
            self.assertEqual(driver.daemon.posts,
                             ["/v1/control/quicksave"])
            recs = [json.loads(line) for line in
                    driver.out.read_text().splitlines()]
            self.assertEqual(recs[0]["kind"], "quicksave")
            self.assertEqual(recs[0]["reason"], "periodic")
            self.assertEqual(recs[0]["verdict"], "ok")

    def test_lying_status_field_does_not_pass_a_failed_save(self):
        # The pilot's case: the endpoint reports done while
        # nothing landed. The verdict must be failed, with the
        # status field still visible in the record as "done".
        with tempfile.TemporaryDirectory() as tmp:
            driver, _state = _make_driver(Path(tmp), landing=False)
            real_wait = qv.wait_for_save_signal

            def fast_wait(*args, **kwargs):
                return real_wait(*args, timeout_s=0.05,
                                 step_s=0.01)

            with mock.patch.object(
                    qv, "wait_for_save_signal", fast_wait):
                verdict = driver._quicksave_and_verify("periodic")
            self.assertEqual(verdict["verdict"], "failed")
            self.assertEqual(verdict.get("status_field"), "done")
            self.assertIn("no new dated backup",
                          verdict["reason"])

    def test_unverified_when_state_dir_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, _state = _make_driver(Path(tmp))
            driver.args = SimpleNamespace(state_dir=None,
                                          quicksave_every_days=7.0)
            verdict = driver._quicksave_and_verify("periodic")
            self.assertEqual(verdict["verdict"], "unverified")
            self.assertEqual(driver.daemon.posts, [])

    def test_unverified_when_df_dir_empty(self):
        # The pilot's root cause: "df_dir": "" must read as
        # unknown, never defaulted to a wrong tree.
        with tempfile.TemporaryDirectory() as tmp:
            driver, state = _make_driver(Path(tmp))
            (state / "config.json").write_text(
                json.dumps({"df_dir": ""}))
            verdict = driver._quicksave_and_verify("periodic")
            self.assertEqual(verdict["verdict"], "unverified")
            self.assertEqual(driver.daemon.posts, [])

    def test_save_dir_falls_back_to_identity_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, _state = _make_driver(Path(tmp))

            def no_save_dir():
                return {"quicksave": {"state": "idle"}}

            driver.daemon.daemon_control = no_save_dir
            verdict = driver._quicksave_and_verify("periodic")
            self.assertEqual(verdict["verdict"], "ok")

    def test_verification_crash_never_kills_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver, _state = _make_driver(Path(tmp))

            def boom(*args, **kwargs):
                raise RuntimeError("disk exploded")

            with mock.patch.object(
                    qv, "snapshot_save_state", boom):
                verdict = driver._quicksave_and_verify("periodic")
            self.assertEqual(verdict["verdict"], "unverified")
            self.assertIn("verification crashed",
                          verdict["reason"])


if __name__ == "__main__":
    unittest.main()
