"""Offline tests for driver-side quicksave verification
(src/dfagent_harness/quicksave_verify.py).

The verification reads the disk (world.sav mtime + dated backup
set) and journal.db — never the quicksave status field, which the
year-tier pilot proved lies (200 / done while the journal held
QUICKSAVE FAILED). All fixtures are temp dirs + a synthetic
journal.db; no game, no daemon.
"""
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import quicksave_verify as qv  # noqa: E402

SAVE = "region2-00125-04-01"
BACKUP = "region2-00125-04-01-00125-04-17"


def _make_journal(path: Path, rows) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE daemon_events (id INTEGER PRIMARY KEY "
        "AUTOINCREMENT, at REAL NOT NULL, tick INTEGER, "
        "year INTEGER, kind TEXT NOT NULL, detail TEXT)")
    for at, kind, detail in rows:
        conn.execute(
            "INSERT INTO daemon_events (at, kind, detail) "
            "VALUES (?, ?, ?)", (at, kind, detail))
    conn.commit()
    conn.close()


class TestBackupStems(unittest.TestCase):
    def test_short_name_one_stem(self):
        self.assertEqual(qv.backup_stems("region2"), ("region2",))

    def test_long_name_truncated_stem(self):
        # Same rule as daemon._backup_stems: first 20 chars.
        # S2's gen2-region7-00332-01-15 (24 chars) backs up as
        # gen2-region7-00332-0-... — live-observed 2026-12-03.
        self.assertEqual(
            qv.backup_stems("gen2-region7-00332-01-15"),
            ("gen2-region7-00332-01-15", "gen2-region7-00332-0"))


class TestSnapshotSaveState(unittest.TestCase):
    def _save_root(self, tmp: Path) -> Path:
        root = tmp / "save"
        base = root / SAVE
        base.mkdir(parents=True)
        (base / "world.sav").write_bytes(b"base")
        backup = root / BACKUP
        backup.mkdir()
        (backup / "world.sav").write_bytes(b"backup")
        return root

    def test_reads_mtime_and_backups(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._save_root(Path(tmp))
            snap = qv.snapshot_save_state(root, SAVE)
            self.assertIsInstance(snap["world_sav_mtime"], float)
            self.assertEqual(set(snap["backups"]), {BACKUP})
            self.assertIsInstance(snap["backups"][BACKUP], float)

    def test_unreadable_root_is_unknown_not_guessed(self):
        snap = qv.snapshot_save_state(
            Path("/nonexistent/save-root"), SAVE)
        self.assertIsNone(snap["world_sav_mtime"])
        self.assertEqual(snap["backups"], {})

    def test_partial_backup_reads_none_mtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "save"
            (root / SAVE).mkdir(parents=True)
            (root / SAVE / "world.sav").write_bytes(b"base")
            (root / BACKUP).mkdir()
            snap = qv.snapshot_save_state(root, SAVE)
            self.assertIsNone(snap["backups"][BACKUP])


class TestVerifyQuicksave(unittest.TestCase):
    def _setup(self, tmp: Path, journal_rows=()):
        root = tmp / "save"
        base = root / SAVE
        base.mkdir(parents=True)
        sav = base / "world.sav"
        sav.write_bytes(b"base")
        journal = tmp / "journal.db"
        _make_journal(journal, journal_rows)
        return root, journal

    def _touch(self, path: Path) -> None:
        now = time.time() + 5
        os.utime(path, (now, now))

    def test_ok_new_backup_and_advanced_sav(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, journal = self._setup(Path(tmp))
            before = qv.snapshot_save_state(root, SAVE)
            backup = root / BACKUP
            backup.mkdir()
            (backup / "world.sav").write_bytes(b"backup")
            self._touch(root / SAVE / "world.sav")
            after = qv.snapshot_save_state(root, SAVE)
            verdict = qv.verify_quicksave(
                root, SAVE, journal, before, after, time.time())
            self.assertEqual(verdict["verdict"], "ok")
            self.assertEqual(verdict["new_backup"], BACKUP)
            self.assertTrue(verdict["world_sav_advanced"])

    def test_ok_sav_only_no_new_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, journal = self._setup(Path(tmp))
            before = qv.snapshot_save_state(root, SAVE)
            self._touch(root / SAVE / "world.sav")
            after = qv.snapshot_save_state(root, SAVE)
            verdict = qv.verify_quicksave(
                root, SAVE, journal, before, after, time.time())
            self.assertEqual(verdict["verdict"], "ok_sav_only")
            self.assertTrue(verdict["world_sav_advanced"])

    def test_failed_neither_signal_journal_names_cause(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = time.time()
            root, journal = self._setup(Path(tmp), [
                (now, "daemon_error",
                 "QUICKSAVE FAILED: the save never started "
                 "(blocking dialog) — no new backup appeared"),
            ])
            before = qv.snapshot_save_state(root, SAVE)
            after = qv.snapshot_save_state(root, SAVE)
            verdict = qv.verify_quicksave(
                root, SAVE, journal, before, after, now - 10)
            self.assertEqual(verdict["verdict"], "failed")
            self.assertIn("QUICKSAVE FAILED",
                          verdict["reason"])
            self.assertEqual(len(verdict["journal"]), 1)

    def test_skipped_already_saved_is_not_failure(self):
        # VG-44: the daemon refuses to fire when the target dated
        # backup already holds a complete save. The backup IS the
        # restore point.
        with tempfile.TemporaryDirectory() as tmp:
            now = time.time()
            root, journal = self._setup(Path(tmp), [
                (now, "quicksave_skipped",
                 f"dated backup {BACKUP} already exists; "
                 "quicksave skipped — the existing backup is "
                 "left untouched"),
            ])
            backup = root / BACKUP
            backup.mkdir()
            (backup / "world.sav").write_bytes(b"backup")
            before = qv.snapshot_save_state(root, SAVE)
            after = qv.snapshot_save_state(root, SAVE)
            verdict = qv.verify_quicksave(
                root, SAVE, journal, before, after, now - 10)
            self.assertEqual(verdict["verdict"],
                             "skipped_already_saved")
            self.assertEqual(verdict["new_backup"], BACKUP)

    def test_skipped_partial_backup_is_not_a_restore_point(self):
        # A dir without world.sav is partial, not a restore
        # point — the skip must not read as saved.
        with tempfile.TemporaryDirectory() as tmp:
            now = time.time()
            root, journal = self._setup(Path(tmp), [
                (now, "quicksave_skipped",
                 f"dated backup {BACKUP} already exists; "
                 "quicksave skipped"),
            ])
            (root / BACKUP).mkdir()
            before = qv.snapshot_save_state(root, SAVE)
            after = qv.snapshot_save_state(root, SAVE)
            verdict = qv.verify_quicksave(
                root, SAVE, journal, before, after, now - 10)
            self.assertEqual(verdict["verdict"], "failed")

    def test_failed_overwrite_names_lost_restore_point(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, journal = self._setup(Path(tmp))
            backup = root / BACKUP
            backup.mkdir()
            (backup / "world.sav").write_bytes(b"backup")
            before = qv.snapshot_save_state(root, SAVE)
            self._touch(backup / "world.sav")
            self._touch(root / SAVE / "world.sav")
            after = qv.snapshot_save_state(root, SAVE)
            verdict = qv.verify_quicksave(
                root, SAVE, journal, before, after, time.time())
            self.assertEqual(verdict["verdict"], "failed_overwrite")
            self.assertEqual(verdict["overwritten_backups"], [BACKUP])

    def test_unverified_when_before_snapshot_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, journal = self._setup(Path(tmp))
            before = {"world_sav_mtime": None, "backups": {}}
            after = qv.snapshot_save_state(root, SAVE)
            verdict = qv.verify_quicksave(
                root, SAVE, journal, before, after, time.time())
            self.assertEqual(verdict["verdict"], "unverified")

    def test_journal_rows_before_window_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = time.time()
            root, journal = self._setup(Path(tmp), [
                (now - 1000, "daemon_error", "QUICKSAVE FAILED: old"),
            ])
            before = qv.snapshot_save_state(root, SAVE)
            after = qv.snapshot_save_state(root, SAVE)
            verdict = qv.verify_quicksave(
                root, SAVE, journal, before, after, now - 10)
            self.assertEqual(verdict["verdict"], "failed")
            self.assertEqual(verdict["journal"], [])
            self.assertIn("none recorded", verdict["reason"])


class TestJournalReader(unittest.TestCase):
    def test_missing_file_is_empty(self):
        self.assertEqual(
            qv.read_quicksave_journal_rows(
                Path("/nonexistent/journal.db"), time.time()), [])

    def test_missing_table_is_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "journal.db"
            sqlite3.connect(str(db)).close()
            self.assertEqual(
                qv.read_quicksave_journal_rows(db, time.time()), [])

    def test_malformed_rows_tolerated(self):
        # The malformed-input rule: journal rows are untrusted
        # input. A non-text detail coerces to "" (a BLOB survives
        # SQLite's TEXT affinity as bytes — an int would already
        # be stored as "123"), other kinds are filtered, and the
        # read never raises.
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "journal.db"
            now = time.time()
            _make_journal(db, [
                (now, "daemon_error", b"\x00\x01"),
                (now, "decision", "not a quicksave kind"),
                (now, "quicksave_skipped",
                 "dated backup X already exists; skipped"),
            ])
            rows = qv.read_quicksave_journal_rows(db, now - 10)
            self.assertEqual(
                [r["kind"] for r in rows],
                ["daemon_error", "quicksave_skipped"])
            self.assertEqual(rows[0]["detail"], "")
            self.assertIn("already exists", rows[1]["detail"])

    def test_unrelated_kinds_filtered(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "journal.db"
            now = time.time()
            _make_journal(db, [
                (now, "autosave_request_initial", "true"),
                (now, "save_dir_baseline", "mtime 1.0; backups: none"),
            ])
            self.assertEqual(
                qv.read_quicksave_journal_rows(db, now - 10), [])


class TestStateDirReaders(unittest.TestCase):
    def test_df_dir_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            (state / "config.json").write_text(json.dumps(
                {"df_dir": "/home/mikey/urist/scratch/x/df"}))
            self.assertEqual(
                qv.read_df_dir_from_state_dir(state),
                "/home/mikey/urist/scratch/x/df")

    def test_df_dir_malformed_table(self):
        # Empty string is the pilot's bug ("df_dir": "") — it
        # reads as unknown, never defaulted. Garbage / non-dict /
        # missing are unknown the same way.
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            for bad in ('{"df_dir": ""}', '{"df_dir": 42}',
                        'not json', '[1, 2]'):
                (state / "config.json").write_text(bad)
                self.assertIsNone(
                    qv.read_df_dir_from_state_dir(state), bad)
            self.assertIsNone(
                qv.read_df_dir_from_state_dir(Path(tmp) / "nope"))

    def test_save_dir_from_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            (state / "fort-identity.json").write_text(
                json.dumps({"fort": SAVE}))
            self.assertEqual(
                qv.read_save_dir_from_state_dir(state), SAVE)

    def test_save_dir_malformed_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            for bad in ('{"fort": ""}', '{"fort": 7}',
                        'not json', '{"other": 1}'):
                (state / "fort-identity.json").write_text(bad)
                self.assertIsNone(
                    qv.read_save_dir_from_state_dir(state), bad)


class TestWaitForSaveSignal(unittest.TestCase):
    def test_signal_already_present_returns_at_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "save"
            (root / SAVE).mkdir(parents=True)
            (root / SAVE / "world.sav").write_bytes(b"base")
            before = qv.snapshot_save_state(root, SAVE)
            (root / BACKUP).mkdir()
            (root / BACKUP / "world.sav").write_bytes(b"backup")
            _after, seen = qv.wait_for_save_signal(
                root, SAVE, before, timeout_s=30.0)
            self.assertTrue(seen)

    def test_no_signal_times_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "save"
            (root / SAVE).mkdir(parents=True)
            (root / SAVE / "world.sav").write_bytes(b"base")
            before = qv.snapshot_save_state(root, SAVE)
            _after, seen = qv.wait_for_save_signal(
                root, SAVE, before, timeout_s=0.05, step_s=0.01)
            self.assertFalse(seen)

    def _root_and_before(self, tmp: Path):
        root = Path(tmp) / "save"
        (root / SAVE).mkdir(parents=True)
        (root / SAVE / "world.sav").write_bytes(b"base")
        return root, qv.snapshot_save_state(root, SAVE)

    def test_terminal_skip_row_ends_wait_at_once(self):
        # Live 2026-12-06: a same-date skip took 180.1 s to
        # report because the wait only watched the disk. The
        # journal row is the terminal signal — the wait ends
        # on it instead of burning the whole timeout.
        with tempfile.TemporaryDirectory() as tmp:
            root, before = self._root_and_before(Path(tmp))
            journal = Path(tmp) / "journal.db"
            since = time.time()
            _make_journal(journal, [(
                since + 0.01, "quicksave_skipped",
                f"dated backup {BACKUP} already exists; "
                "quicksave skipped — the existing backup is "
                "left untouched")])
            started = time.monotonic()
            _after, seen = qv.wait_for_save_signal(
                root, SAVE, before, timeout_s=30.0, step_s=0.01,
                journal_db=journal, since_wall=since)
            self.assertFalse(seen)
            self.assertLess(time.monotonic() - started, 5.0)

    def test_terminal_quicksave_error_row_ends_wait(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, before = self._root_and_before(Path(tmp))
            journal = Path(tmp) / "journal.db"
            since = time.time()
            _make_journal(journal, [(
                since + 0.01, "daemon_error",
                "QUICKSAVE FAILED: save dir unknown")])
            started = time.monotonic()
            _after, seen = qv.wait_for_save_signal(
                root, SAVE, before, timeout_s=30.0, step_s=0.01,
                journal_db=journal, since_wall=since)
            self.assertFalse(seen)
            self.assertLess(time.monotonic() - started, 5.0)

    def test_unrelated_error_row_does_not_end_wait(self):
        # A daemon_error about something else is not a
        # quicksave outcome — the save may still land, so the
        # wait runs to its timeout.
        with tempfile.TemporaryDirectory() as tmp:
            root, before = self._root_and_before(Path(tmp))
            journal = Path(tmp) / "journal.db"
            since = time.time()
            _make_journal(journal, [(
                since + 0.01, "daemon_error",
                "watcher hiccup: RPC timeout")])
            started = time.monotonic()
            _after, seen = qv.wait_for_save_signal(
                root, SAVE, before, timeout_s=0.2, step_s=0.01,
                journal_db=journal, since_wall=since)
            self.assertFalse(seen)
            self.assertGreaterEqual(
                time.monotonic() - started, 0.2)

    def test_stale_terminal_row_does_not_end_wait(self):
        # A skip row from before the request is not this
        # save's outcome — only rows since since_wall count.
        with tempfile.TemporaryDirectory() as tmp:
            root, before = self._root_and_before(Path(tmp))
            journal = Path(tmp) / "journal.db"
            since = time.time()
            _make_journal(journal, [(
                since - 60.0, "quicksave_skipped",
                f"dated backup {BACKUP} already exists; "
                "quicksave skipped")])
            started = time.monotonic()
            _after, seen = qv.wait_for_save_signal(
                root, SAVE, before, timeout_s=0.2, step_s=0.01,
                journal_db=journal, since_wall=since)
            self.assertFalse(seen)
            self.assertGreaterEqual(
                time.monotonic() - started, 0.2)


if __name__ == "__main__":
    unittest.main()
