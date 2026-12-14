"""Offline tests for the VG-10 DF-death crash trigger in fort_watch.

No game, no systemd, no network: the DF dir, save dir, journal
and daemon HTTP API are all temp/fake. The systemctl unit state,
the DF-alive check and the reset-failed call are injected
callables; the restore runs against temp save folders.
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))

from dfagent_harness import fort_reload as fr  # noqa: E402

import fort_watch as fw  # noqa: E402

SAVE = "region2-00125-04-12"
NOW = 1700000000.0

#: Fixture backup sizes (bytes). Both clear the 1 MB integrity
#: floor and are within 2x of each other, so the H6 check
#: passes; the newer is larger, so "newest wins" stays provable
#: by size. Live saves are far larger (region2 ~15.5 MB,
#: S1 35,928,968 bytes) — the H6 tests use the live S1 sizes.
OLD_BACKUP_SIZE = 1_200_000
NEW_BACKUP_SIZE = 1_250_000

_JOURNAL_SCHEMA = """
CREATE TABLE daemon_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    tick INTEGER,
    kind TEXT NOT NULL,
    detail TEXT
);
"""


def _make_journal(tmp: Path, rows=()) -> Path:
    """Temp journal.db; rows are (at, tick, kind, detail)."""
    fd, name = tempfile.mkstemp(dir=tmp, prefix="journal-",
                                suffix=".db")
    os.close(fd)
    db = Path(name)
    conn = sqlite3.connect(str(db))
    conn.executescript(_JOURNAL_SCHEMA)
    for at, tick, kind, detail in rows:
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)", (at, tick, kind, detail))
    conn.commit()
    conn.close()
    return db


def _live_journal(tmp: Path, at: float = NOW,
                 tick: int = 219017) -> Path:
    """A journal whose newest ticked row is a live fort at
    ``tick`` — the daemon's last write before it died."""
    return _make_journal(
        tmp, [(at, tick, "watcher_continuity",
               f"last_tick={tick}")])


def _make_save_tree(tmp: Path, base: str = "dat_only",
                    backups=(("00125-07-01", OLD_BACKUP_SIZE),
                             ("00129-07-03", NEW_BACKUP_SIZE))
                    ) -> tuple[Path, Path]:
    """Temp DF dir + save dir. ``base`` is "dat_only" (fallen /
    crashed: world.dat, no world.sav), "loadable" (world.sav
    present) or "missing" (no base folder at all). Backups are
    (in-game date, world.sav byte count); the newest date wins.
    Sizes are filler bytes — the content is never read, only
    the size (H6) and the date (newest wins)."""
    df_dir = tmp / "df"
    save_dir = df_dir / "data" / "save"
    if base in ("dat_only", "loadable"):
        base_dir = save_dir / SAVE
        base_dir.mkdir(parents=True, exist_ok=True)
        if base == "dat_only":
            (base_dir / "world.dat").write_bytes(b"fallen-world")
        else:
            (base_dir / "world.sav").write_bytes(b"live-world")
    for date, size in backups:
        d = save_dir / f"{SAVE}-{date}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "world.sav").write_bytes(b"x" * size)
    return df_dir, save_dir


def _seed_state(tmp: Path, **kw) -> None:
    """Pre-seed a resurrection state file so poll_once does not
    take the first-run baseline branch (which skips the crash
    check for that poll)."""
    st = fr.ResurrectionState(save=SAVE, last_handled_event_id=0,
                              **kw)
    st.save_to(fr.state_path(tmp, SAVE))


def _healthy_http(drink: int = 25, paused: bool = True):
    """HTTP fakes for a fully successful recovery: health says
    DF reachable, status shows 7 citizens / paused / drink,
    resume + control confirm the loop unpaused. VG-11b: the
    post-restore guard reads paused from /v1/pause and drink
    from /v1/stocks, so the fake answers those too — the
    /v1/status drink/paused stay for gate 2 and other
    callers."""
    def _get(url, token=None, timeout=10):
        if url.endswith("/v1/health"):
            return 200, {"ok": True, "df_reachable": True}
        if url.endswith("/v1/status"):
            return 200, {"population": 7, "paused": paused,
                         "drink": drink, "tick": 219100}
        if url.endswith("/v1/pause"):
            return 200, {"paused": paused}
        if url.endswith("/v1/stocks"):
            return 200, {"drink_units": drink,
                         "food_units": 41}
        if url.endswith("/v1/control/daemon"):
            return 200, {"loop_paused": False}
        return 404, None

    def _post(url, token=None, timeout=10):
        if url.endswith("/v1/control/daemon/resume"):
            return 200, {"ok": True, "loop_paused": False}
        return 404, None

    return _get, _post


def _ctx(tmp: Path, journal_db: Path, df_dir: Path,
         save_dir: Path, **kw) -> fw.WatchContext:
    """WatchContext with fakes: a clock that advances on sleep,
    no real systemctl, no real HTTP unless the test passes
    callables, no real /proc scan."""
    now = [NOW]

    def _now():
        return now[0]

    def _sleep(seconds):
        now[0] += seconds

    ctx = fw.WatchContext(
        state_dir=tmp, save=SAVE, journal_db=journal_db,
        df_dir=df_dir, save_dir=save_dir, now=_now, sleep=_sleep,
        restarter=kw.pop("restarter", lambda unit: True),
        unit_resetter=kw.pop("unit_resetter", lambda unit: True),
        unit_state=kw.pop("unit_state", lambda unit: "active"),
        df_alive=kw.pop("df_alive", lambda: True),
        http_get=kw.pop("http_get", lambda *a, **k: (404, None)),
        http_post=kw.pop("http_post", lambda *a, **k: (404, None)),
        **kw)
    ctx._clock = now  # tests may advance ctx._clock[0]
    return ctx


def _journal_kinds(db: Path) -> list[str]:
    conn = sqlite3.connect(str(db))
    rows = conn.execute(
        "SELECT kind FROM daemon_events ORDER BY id").fetchall()
    conn.close()
    return [r[0] for r in rows]


def _journal_details(db: Path) -> list[tuple[str, str]]:
    conn = sqlite3.connect(str(db))
    rows = conn.execute(
        "SELECT kind, detail FROM daemon_events ORDER BY id"
        ).fetchall()
    conn.close()
    return [(r[0], r[1]) for r in rows]


def _load_continuity(tmp: Path) -> fw.Continuity:
    cont, _ = fw.Continuity.load(
        fw.continuity_path(tmp, SAVE), SAVE)
    return cont


class TestSaveStateAndBackups(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_base_save_state_table(self):
        # Each case gets its own tree: a "loadable" call after a
        # "dat_only" call in the same dir would leave both files.
        cases = (("dat_only", "dat_only"), ("loadable", "loadable"),
                 ("missing", "missing"))
        for i, (base, expected) in enumerate(cases):
            with self.subTest(base=base):
                sub = self.tmp / f"case{i}"
                sub.mkdir()
                _, save_dir = _make_save_tree(sub, base=base)
                self.assertEqual(fw.base_save_state(save_dir, SAVE),
                                 expected)
        # Both files present reads as loadable (a load could
        # work), never as the crash signature.
        sub = self.tmp / "both"
        sub.mkdir()
        _, save_dir = _make_save_tree(sub, base="dat_only")
        (save_dir / SAVE / "world.sav").write_bytes(b"x")
        self.assertEqual(fw.base_save_state(save_dir, SAVE), "both")

    def test_base_save_state_malformed_table(self):
        _, save_dir = _make_save_tree(self.tmp)
        for bad in ("", None, 123, "../evil", "a/b", "a b"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    fw.base_save_state(save_dir, bad)

    def test_newest_backup_by_ingame_date_not_mtime(self):
        _, save_dir = _make_save_tree(self.tmp)
        # Make the OLDER backup's world.sav newer on disk: mtime
        # must not win (reload_fort's rule — mtime lies after a
        # copy).
        old = save_dir / f"{SAVE}-00125-07-01" / "world.sav"
        new = save_dir / f"{SAVE}-00129-07-03" / "world.sav"
        os.utime(old, (NOW + 1000, NOW + 1000))
        os.utime(new, (NOW - 1000, NOW - 1000))
        self.assertEqual(fw.newest_dated_backup(save_dir, SAVE),
                         f"{SAVE}-00129-07-03")

    def test_newest_backup_skips_folders_without_world_sav(self):
        _, save_dir = _make_save_tree(self.tmp, backups=())
        d = save_dir / f"{SAVE}-00129-07-03"
        d.mkdir(parents=True)  # dated, but no world.sav inside
        self.assertIsNone(fw.newest_dated_backup(save_dir, SAVE))

    def test_newest_backup_malformed_save(self):
        _, save_dir = _make_save_tree(self.tmp)
        with self.assertRaises(ValueError):
            fw.newest_dated_backup(save_dir, "../evil")


class TestRestore(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_restore_preserves_fallen_save_and_copies_newest(self):
        _, save_dir = _make_save_tree(self.tmp)
        backup, error = fw.restore_base_from_newest_backup(
            save_dir, SAVE, now=NOW)
        self.assertEqual(backup, f"{SAVE}-00129-07-03")
        self.assertIsNone(error)
        base = save_dir / SAVE
        self.assertEqual((base / "world.sav").stat().st_size,
                         NEW_BACKUP_SIZE)
        # The fallen save is preserved aside, never deleted.
        asides = list(save_dir.glob(f"{SAVE}-dead-*"))
        self.assertEqual(len(asides), 1)
        self.assertEqual((asides[0] / "world.dat").read_bytes(),
                         b"fallen-world")
        # The backup folder itself is untouched (never loaded
        # as-is, never written into).
        self.assertEqual(
            (save_dir / f"{SAVE}-00129-07-03" / "world.sav"
             ).stat().st_size, NEW_BACKUP_SIZE)

    def test_restore_missing_base_needs_no_aside(self):
        _, save_dir = _make_save_tree(self.tmp, base="missing")
        backup, error = fw.restore_base_from_newest_backup(
            save_dir, SAVE, now=NOW)
        self.assertEqual(backup, f"{SAVE}-00129-07-03")
        self.assertIsNone(error)
        self.assertEqual(
            (save_dir / SAVE / "world.sav").stat().st_size,
            NEW_BACKUP_SIZE)
        self.assertEqual(list(save_dir.glob(f"{SAVE}-dead-*")), [])

    def test_restore_refuses_loadable_base(self):
        _, save_dir = _make_save_tree(self.tmp, base="loadable")
        backup, error = fw.restore_base_from_newest_backup(
            save_dir, SAVE, now=NOW)
        self.assertIsNone(backup)
        self.assertIn("not world.dat-only", error)
        self.assertEqual(
            (save_dir / SAVE / "world.sav").read_bytes(),
            b"live-world")

    def test_restore_no_backup(self):
        _, save_dir = _make_save_tree(self.tmp, backups=())
        backup, error = fw.restore_base_from_newest_backup(
            save_dir, SAVE, now=NOW)
        self.assertIsNone(backup)
        self.assertIn("no dated backup", error)
        # The fallen base is untouched.
        self.assertEqual(
            (save_dir / SAVE / "world.dat").read_bytes(),
            b"fallen-world")

    def test_restore_copy_failure_rolls_aside_back(self):
        _, save_dir = _make_save_tree(self.tmp)
        with mock.patch("shutil.copytree",
                        side_effect=OSError("disk full")):
            backup, error = fw.restore_base_from_newest_backup(
                save_dir, SAVE, now=NOW)
        self.assertIsNone(backup)
        self.assertIn("could not copy backup", error)
        # Base is back in place, aside folder gone.
        self.assertEqual(
            (save_dir / SAVE / "world.dat").read_bytes(),
            b"fallen-world")
        self.assertEqual(list(save_dir.glob(f"{SAVE}-dead-*")), [])

    def test_restore_copy_failure_with_failed_rollback_names_aside(self):
        _, save_dir = _make_save_tree(self.tmp)
        real_move = shutil.move
        calls = []

        def _move(src, dst, *a, **k):
            calls.append((src, dst))
            if len(calls) > 1:
                raise OSError("rollback failed")
            return real_move(src, dst, *a, **k)

        with mock.patch("shutil.copytree",
                        side_effect=OSError("disk full")), \
                mock.patch("shutil.move", side_effect=_move):
            backup, error = fw.restore_base_from_newest_backup(
                save_dir, SAVE, now=NOW)
        self.assertIsNone(backup)
        self.assertIn("rollback failed", error)
        self.assertIn("survives aside", error)
        # Base is gone, but the fallen save survives aside.
        self.assertFalse((save_dir / SAVE).exists())
        asides = list(save_dir.glob(f"{SAVE}-dead-*"))
        self.assertEqual(len(asides), 1)
        self.assertEqual((asides[0] / "world.dat").read_bytes(),
                         b"fallen-world")

    def test_crash_signature_stable_and_changes_with_new_tick(self):
        _, save_dir = _make_save_tree(self.tmp)
        sig1 = fw.crash_signature(SAVE, save_dir, 219017)
        sig2 = fw.crash_signature(SAVE, save_dir, 219017)
        self.assertEqual(sig1, sig2)
        self.assertNotEqual(
            sig1, fw.crash_signature(SAVE, save_dir, 219018))
        # A missing world.dat still yields a signature (0:0),
        # never an exception.
        _, save_dir = _make_save_tree(self.tmp, base="missing")
        self.assertTrue(
            fw.crash_signature(SAVE, save_dir, 219017))


class TestPreserveCrashEvidence(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_copies_logs_with_timestamp_names(self):
        df_dir = self.tmp / "df"
        df_dir.mkdir()
        (df_dir / "stderr.log").write_text("double free\n")
        (df_dir / "stdout.log").write_text("")
        harness = self.tmp / "harness"
        (harness / "logs").mkdir(parents=True)
        (harness / "logs" / "dfhack.log").write_text("Aborted\n")
        copied = fw.preserve_crash_evidence(df_dir, harness)
        crash_dir = harness / "logs" / "df-crashes"
        self.assertEqual(sorted(copied),
                         sorted(p.name for p in crash_dir.iterdir()))
        self.assertTrue(any(n.startswith("stderr-")
                            for n in copied))
        self.assertTrue(any(n.startswith("dfhack-")
                            for n in copied))
        # The empty stdout.log is not copied.
        self.assertFalse(any(n.startswith("stdout-")
                             for n in copied))

    def test_missing_logs_is_not_an_error(self):
        df_dir = self.tmp / "df"
        df_dir.mkdir()
        self.assertEqual(
            fw.preserve_crash_evidence(df_dir, self.tmp), [])


class TestContinuity(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_round_trip(self):
        cont = fw.Continuity(
            save=SAVE, last_live_at=NOW, last_live_tick=219017,
            df_absent_since=NOW - 5,
            pending_crash={"signature": "crash:x", "first_seen_at": NOW,
                           "last_attempt_at": NOW, "counted": True,
                           "restored_backup": f"{SAVE}-00129-07-03",
                           "restored_sav_mtime_ns": 123,
                           "restored_sav_size": 456},
            last_handled_crash_signature="crash:old",
            last_handled_crash_at=NOW - 60)
        path = fw.continuity_path(self.tmp, SAVE)
        cont.save_to(path)
        loaded, error = fw.Continuity.load(path, SAVE)
        self.assertIsNone(error)
        self.assertEqual(loaded, cont)

    def test_malformed_table(self):
        path = fw.continuity_path(self.tmp, SAVE)
        bad_docs = (
            "{not json",
            "[1, 2]",
            json.dumps({"version": 99, "save": SAVE}),
            json.dumps({"version": 1, "save": "other-save"}),
            json.dumps({"version": 1, "save": SAVE,
                        "last_live_at": "soon"}),
            json.dumps({"version": 1, "save": SAVE,
                        "last_live_tick": 1.5}),
            json.dumps({"version": 1, "save": SAVE,
                        "pending_crash": {"signature": "x"}}),
            json.dumps({"version": 1, "save": SAVE,
                        "pending_crash": {
                            "signature": "x", "first_seen_at": NOW,
                            "last_attempt_at": NOW,
                            "counted": "yes"}}),
            json.dumps({"version": 1, "save": SAVE,
                        "pending_crash": {
                            "signature": "x", "first_seen_at": NOW,
                            "last_attempt_at": NOW, "counted": True,
                            "restored_backup": 123,
                            "restored_sav_mtime_ns": None,
                            "restored_sav_size": None}}),
            json.dumps({"version": 1, "save": SAVE,
                        "pending_crash": {
                            "signature": "x", "first_seen_at": NOW,
                            "last_attempt_at": NOW, "counted": True,
                            "restored_backup": None,
                            "restored_sav_mtime_ns": 123,
                            "restored_sav_size": None}}),
            json.dumps({"version": 1, "save": SAVE,
                        "last_handled_crash_signature": ""}),
        )
        for doc in bad_docs:
            with self.subTest(doc=doc[:40]):
                path.write_text(doc)
                _, error = fw.Continuity.load(path, SAVE)
                self.assertIsNotNone(error)

    def test_missing_file_is_fresh_not_error(self):
        loaded, error = fw.Continuity.load(
            fw.continuity_path(self.tmp, SAVE), SAVE)
        self.assertIsNone(error)
        self.assertIsNone(loaded.last_live_at)
        self.assertIsNone(loaded.pending_crash)


class TestLatestTickedRow(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_newest_ticked_row_ignores_unticked_rows(self):
        db = _make_journal(self.tmp, [
            (NOW - 100, 219000, "watcher_continuity", "last_tick"),
            (NOW - 10, None, "daemon_stopped", "graceful"),
            (NOW, None, "fort_resurrected", "by watcher"),
        ])
        row = fw.latest_ticked_journal_row(db)
        self.assertEqual(row, {"at": NOW - 100, "tick": 219000})

    def test_no_journal_or_no_ticked_rows_is_none(self):
        self.assertIsNone(
            fw.latest_ticked_journal_row(self.tmp / "nope.db"))
        db = _make_journal(self.tmp, [
            (NOW, None, "daemon_started", "x")])
        self.assertIsNone(fw.latest_ticked_journal_row(db))

    def test_malformed_row_raises(self):
        db = _make_journal(self.tmp, [
            (NOW, "not-a-tick", "watcher_continuity", "x")])
        with self.assertRaises(ValueError):
            fw.latest_ticked_journal_row(db)


class TestDecideCrash(unittest.TestCase):
    def test_first_crash_restarts_and_counts(self):
        state = fr.ResurrectionState(save=SAVE)
        action, kind, detail, new = fw.decide_crash(
            state, "crash:x", False, NOW)
        self.assertEqual(action, "restart")
        self.assertEqual(kind, fr.JOURNAL_RESURRECTED)
        self.assertEqual(new.resurrections, 1)
        self.assertIn("1/3", detail)

    def test_already_counted_retry_does_not_recount(self):
        state = fr.ResurrectionState(save=SAVE, resurrections=1)
        _, _, _, new = fw.decide_crash(state, "crash:x", True, NOW)
        self.assertEqual(new.resurrections, 1)

    def test_retry_allowed_at_max(self):
        # A retry of an already-counted fall is allowed even at
        # the max: it was counted when it first fired.
        state = fr.ResurrectionState(save=SAVE, resurrections=3)
        action, _, _, new = fw.decide_crash(state, "crash:x", True,
                                            NOW)
        self.assertEqual(action, "restart")
        self.assertEqual(new.resurrections, 3)

    def test_fourth_fall_trips_guard(self):
        state = fr.ResurrectionState(save=SAVE, resurrections=3)
        action, kind, detail, new = fw.decide_crash(
            state, "crash:x", False, NOW)
        self.assertEqual(action, "guard_trip")
        self.assertEqual(kind, fr.JOURNAL_GUARD)
        self.assertTrue(new.guard_tripped)
        self.assertIn("fort_watch.py reset", detail)

    def test_guarded_skips_silently(self):
        state = fr.ResurrectionState(save=SAVE, resurrections=3,
                                     guard_tripped=True,
                                     guard_tripped_at=NOW)
        action, kind, detail, new = fw.decide_crash(
            state, "crash:x", False, NOW)
        self.assertEqual((action, kind, detail), ("skip_guarded",
                                                  None, None))
        self.assertTrue(new.guard_tripped)

    def test_first_crash_records_history(self):
        state = fr.ResurrectionState(save=SAVE)
        _, _, _, new = fw.decide_crash(state, "crash:x", False, NOW)
        self.assertEqual(new.fall_history, (
            {"at": NOW, "signature": "crash:x", "kind": "crash"},))

    def test_second_distinct_crash_within_30_min_escalates(self):
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1,
            fall_history=({"at": NOW, "signature": "crash:first",
                           "kind": "crash"},))
        action, kind, detail, new = fw.decide_crash(
            state, "crash:second", False, NOW + 600)
        self.assertEqual(action, "escalate")
        self.assertEqual(kind, fr.JOURNAL_ESCALATION)
        self.assertIn("fort_crash_loop", detail)
        self.assertIn("crash:first", detail)
        self.assertIn("fort_watch.py reset", detail)
        self.assertTrue(new.escalation_tripped)
        self.assertEqual(new.escalated_at, NOW + 600)
        self.assertEqual(new.resurrections, 1)

    def test_second_crash_after_30_min_restarts(self):
        # 31 min apart: outside the crash window, so no
        # escalation — the fort played half an hour and died
        # again, a new problem, not a loop.
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1,
            fall_history=({"at": NOW, "signature": "crash:first",
                           "kind": "crash"},))
        action, kind, _, new = fw.decide_crash(
            state, "crash:second", False, NOW + 31 * 60)
        self.assertEqual(action, "restart")
        self.assertEqual(kind, fr.JOURNAL_RESURRECTED)
        self.assertEqual(new.resurrections, 2)
        self.assertFalse(new.escalation_tripped)

    def test_crash_at_30_min_boundary_escalates(self):
        # The window is inclusive: exactly 30 min still counts.
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1,
            fall_history=({"at": NOW, "signature": "crash:first",
                           "kind": "crash"},))
        action, _, _, _ = fw.decide_crash(
            state, "crash:second", False, NOW + 1800)
        self.assertEqual(action, "escalate")

    def test_same_signature_crash_does_not_escalate(self):
        # Only DISTINCT signatures count: the same unrestored
        # crash re-decided is one fall, not a loop.
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1,
            fall_history=({"at": NOW, "signature": "crash:x",
                           "kind": "crash"},))
        action, _, _, new = fw.decide_crash(
            state, "crash:x", False, NOW + 600)
        self.assertEqual(action, "restart")
        self.assertEqual(new.resurrections, 2)

    def test_game_over_entry_does_not_escalate_crash(self):
        # The crash window counts crashes only: a game_over
        # resurrection 10 min ago does not make this crash a
        # crash-loop (the game_over path's own hour window is
        # what watches mixed pairs from that side).
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1,
            fall_history=({"at": NOW, "signature": "game_over:1",
                           "kind": "game_over"},))
        action, _, _, new = fw.decide_crash(
            state, "crash:x", False, NOW + 600)
        self.assertEqual(action, "restart")
        self.assertEqual(new.resurrections, 2)

    def test_escalated_state_skips_silently(self):
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1, escalation_tripped=True,
            escalated_at=NOW)
        action, kind, detail, new = fw.decide_crash(
            state, "crash:second", False, NOW + 600)
        self.assertEqual((action, kind, detail),
                         ("skip_escalated", None, None))
        self.assertEqual(new.resurrections, 1)

    def test_retry_after_escalation_does_not_restart(self):
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1, escalation_tripped=True,
            escalated_at=NOW)
        action, _, _, _ = fw.decide_crash(state, "crash:x", True,
                                          NOW + 600)
        self.assertEqual(action, "skip_escalated")

    def test_reset_clears_escalation(self):
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1, escalation_tripped=True,
            escalated_at=NOW,
            fall_history=({"at": NOW, "signature": "crash:first",
                           "kind": "crash"},))
        reset = fr.reset_state(state)
        action, _, _, new = fw.decide_crash(
            reset, "crash:second", False, NOW + 600)
        self.assertEqual(action, "restart")
        self.assertEqual(new.resurrections, 1)

    def test_bad_signature_raises(self):
        state = fr.ResurrectionState(save=SAVE)
        for bad in ("", None, 123):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    fw.decide_crash(state, bad, False, NOW)


class TestCrashTriggerPoll(unittest.TestCase):
    """End-to-end poll_once tests for the VG-10 trigger."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _setup(self, unit_state="failed", df_alive=False,
               base="dat_only", journal_at=NOW, **ctx_kw):
        db = _live_journal(self.tmp, at=journal_at)
        df_dir, save_dir = _make_save_tree(self.tmp, base=base)
        _seed_state(self.tmp)
        return db, df_dir, save_dir, ctx_kw

    def test_failed_unit_dat_only_live_fort_restores(self):
        db, df_dir, save_dir, _ = self._setup()
        get, post = _healthy_http()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True,
                   http_get=get, http_post=post)
        state = fw.poll_once(ctx)
        # VG-10b: the crash path restarts the DF unit AND the
        # daemon unit, in that order, before waiting on health.
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        # Restored from the NEWEST dated backup, into the base.
        self.assertEqual(
            (save_dir / SAVE / "world.sav").stat().st_size,
            NEW_BACKUP_SIZE)
        self.assertEqual(len(list(save_dir.glob(f"{SAVE}-dead-*"))),
                         1)
        self.assertIn(fr.JOURNAL_RESURRECTED, _journal_kinds(db))
        cont = _load_continuity(self.tmp)
        self.assertIsNotNone(cont.last_handled_crash_signature)
        self.assertIsNone(cont.pending_crash)
        # Second poll: handled, no second restart.
        state = fw.poll_once(ctx)
        self.assertEqual(len(restarts), 2)
        self.assertEqual(state.resurrections, 1)

    def test_second_crash_within_30_min_escalates(self):
        # H7 end to end: crash 1 restores; the fort plays 10
        # min and crashes again with a new signature; the
        # watcher must NOT restore a second time — it leaves
        # the fort down with one loud fort_crash_loop event —
        # and a deliberate reset lets a third crash restore.
        db, df_dir, save_dir, _ = self._setup()
        get, post = _healthy_http()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True,
                   http_get=get, http_post=post)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        # The fort plays 10 min (new ticked journal rows) and
        # dies again: a fresh world.dat (new size) at a later
        # tick is a new crash signature.
        ctx._clock[0] += 600
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)",
            (ctx._clock[0], 219500, "watcher_continuity",
             "last_tick=219500"))
        conn.commit()
        conn.close()
        (save_dir / SAVE / "world.sav").unlink()
        (save_dir / SAVE / "world.dat").write_bytes(
            b"fallen-world-again-longer")
        state = fw.poll_once(ctx)
        self.assertEqual(len(restarts), 2)  # no second restore
        self.assertEqual(state.resurrections, 1)
        self.assertTrue(state.escalation_tripped)
        self.assertIn(fr.JOURNAL_ESCALATION, _journal_kinds(db))
        # The fallen base is untouched: no restore (the one
        # dead-* folder is from the first crash's restore).
        self.assertFalse((save_dir / SAVE / "world.sav").exists())
        self.assertEqual(
            len(list(save_dir.glob(f"{SAVE}-dead-*"))), 1)
        self.assertEqual(
            (save_dir / SAVE / "world.dat").read_bytes(),
            b"fallen-world-again-longer")
        # A further poll while escalated: still nothing, and no
        # second escalation journal event.
        state = fw.poll_once(ctx)
        self.assertEqual(len(restarts), 2)
        self.assertEqual(
            _journal_kinds(db).count(fr.JOURNAL_ESCALATION), 1)
        # A deliberate reset clears the escalation; a third
        # crash (new signature again) restores.
        self.assertEqual(fw.cmd_reset(ctx), 0)
        ctx._clock[0] += 600
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)",
            (ctx._clock[0], 219900, "watcher_continuity",
             "last_tick=219900"))
        conn.commit()
        conn.close()
        (save_dir / SAVE / "world.dat").write_bytes(
            b"fallen-world-a-third-time")
        state = fw.poll_once(ctx)
        self.assertEqual(len(restarts), 4)
        self.assertEqual(state.resurrections, 1)
        self.assertFalse(state.escalation_tripped)
        self.assertEqual(
            (save_dir / SAVE / "world.sav").stat().st_size,
            NEW_BACKUP_SIZE)

    def test_sustained_absent_under_active_unit_fires(self):
        db, df_dir, save_dir, _ = self._setup(unit_state="active")
        get, post = _healthy_http()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "active",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True,
                   http_get=get, http_post=post)
        # First poll: absence just started, not sustained.
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [])
        self.assertEqual(state.resurrections, 0)
        # One poll interval later, DF still absent: sustained.
        ctx._clock[0] += fr.POLL_INTERVAL_S
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)

    def test_deliberate_stop_never_resurrects(self):
        db, df_dir, save_dir, _ = self._setup()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "inactive",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [])
        self.assertEqual(state.resurrections, 0)
        # The fallen base is untouched: no restore, no aside.
        self.assertEqual(
            (save_dir / SAVE / "world.dat").read_bytes(),
            b"fallen-world")
        self.assertEqual(list(save_dir.glob(f"{SAVE}-dead-*")), [])

    def test_deactivating_unit_never_fires(self):
        db, df_dir, save_dir, _ = self._setup()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "deactivating",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [])
        self.assertEqual(state.resurrections, 0)

    def test_unknown_unit_state_never_fires(self):
        db, df_dir, save_dir, _ = self._setup()
        restarts = []
        for bad_state in (None, "banana", 123):
            with self.subTest(bad_state=bad_state):
                ctx = _ctx(self.tmp, db, df_dir, save_dir,
                           unit_state=lambda unit, s=bad_state: s,
                           df_alive=lambda: False,
                           restarter=lambda unit: restarts.append(
                               unit) or True)
                state = fw.poll_once(ctx)
                self.assertEqual(restarts, [])
                self.assertEqual(state.resurrections, 0)

    def test_stale_last_live_never_fires(self):
        db, df_dir, save_dir, _ = self._setup(
            journal_at=NOW - fw.LIVE_WINDOW_S - 1)
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [])
        self.assertEqual(state.resurrections, 0)

    def test_loadable_base_never_fires(self):
        db, df_dir, save_dir, _ = self._setup(base="loadable")
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [])
        self.assertEqual(state.resurrections, 0)

    def test_no_backup_logs_loudly_without_restart_or_count(self):
        db = _live_journal(self.tmp)
        df_dir, save_dir = _make_save_tree(self.tmp, backups=())
        _seed_state(self.tmp)
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [])
        self.assertEqual(state.resurrections, 0)
        self.assertIn(fr.JOURNAL_FAILED, _journal_kinds(db))
        # Marked handled: the next poll does not log it again.
        kinds_before = _journal_kinds(db)
        state = fw.poll_once(ctx)
        self.assertEqual(_journal_kinds(db), kinds_before)
        self.assertEqual(restarts, [])

    def test_guard_trips_at_three_and_escalates(self):
        db, df_dir, save_dir, _ = self._setup()
        _seed_state(self.tmp, resurrections=3)
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [])
        self.assertTrue(state.guard_tripped)
        self.assertEqual(_journal_kinds(db).count(fr.JOURNAL_GUARD),
                         1)
        # Later polls: guarded, no second guard event.
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [])
        self.assertEqual(_journal_kinds(db).count(fr.JOURNAL_GUARD),
                         1)

    def test_restart_failure_retries_after_backoff_without_recount(self):
        db, df_dir, save_dir, _ = self._setup()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or False)
        state = fw.poll_once(ctx)
        self.assertEqual(len(restarts), 1)
        self.assertEqual(state.resurrections, 1)
        # Within the backoff: no retry.
        state = fw.poll_once(ctx)
        self.assertEqual(len(restarts), 1)
        # After the backoff: restart-only retry (the restore
        # already landed — no second aside folder), still one
        # resurrection.
        ctx._clock[0] += fr.RETRY_BACKOFF_S + 1
        state = fw.poll_once(ctx)
        self.assertEqual(len(restarts), 2)
        self.assertEqual(state.resurrections, 1)
        self.assertEqual(len(list(save_dir.glob(f"{SAVE}-dead-*"))),
                         1)

    def test_retry_skipped_when_base_no_longer_matches_restore(self):
        db, df_dir, save_dir, _ = self._setup()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or False)
        fw.poll_once(ctx)  # restore lands, restart fails
        self.assertEqual(len(restarts), 1)
        # Someone loads a different save into the base: the
        # pending retry must not restart a stranger's fort.
        (save_dir / SAVE / "world.sav").write_bytes(b"other-save")
        ctx._clock[0] += fr.RETRY_BACKOFF_S + 1
        state = fw.poll_once(ctx)
        self.assertEqual(len(restarts), 1)
        self.assertEqual(state.resurrections, 1)

    def test_new_crash_during_backoff_is_detected_vg12(self):
        # VG-12 (verified live 2026-11-30 ~00:41 UTC): crash 1
        # restored 07-03, its recovery failed, and the fort
        # fell AGAIN ~12 min later — a new world.dat, a new
        # signature — while the pending crash was still inside
        # its 1800s backoff. The watcher did not fire until
        # the backoff elapsed, after df-main had already hit
        # failed (NRestarts=20). A new fall must be detected
        # immediately, on its own terms, not after the backoff.
        # H7 changes what detection DOES for a second crash
        # inside 30 min: it escalates (no restore) instead of
        # restoring again — that is the crash loop H7 exists to
        # stop. What VG-12 proves here is the timing: the
        # escalation fires on this poll, not after the backoff.
        db, df_dir, save_dir, _ = self._setup()
        restarts = []
        attempts = [0]

        def _restarter(unit):
            restarts.append(unit)
            attempts[0] += 1
            # Crash 1's restart fails; later restarts succeed.
            return attempts[0] > 1

        get, post = _healthy_http()
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=_restarter,
                   http_get=get, http_post=post)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT])
        self.assertEqual(state.resurrections, 1)
        cont = _load_continuity(self.tmp)
        self.assertIsNotNone(cont.pending_crash)
        first_signature = cont.last_handled_crash_signature
        # 13 min later — inside the 1800s backoff — the fort
        # falls again: the restored world.sav is gone, a new
        # world.dat is in its place, and the journal's newest
        # ticked row is further on (the fort played after the
        # restore before falling again).
        ctx._clock[0] += 780
        (save_dir / SAVE / "world.sav").unlink()
        (save_dir / SAVE / "world.dat").write_bytes(b"fallen-again")
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)",
            (NOW + 780, 221715, "watcher_continuity",
             "last_tick=221715"))
        conn.commit()
        conn.close()
        state = fw.poll_once(ctx)
        # The new fall is detected NOW, not after the backoff —
        # and because it is the second distinct crash inside
        # 30 min, H7 escalates: no second restore, the fort
        # stays down for a human.
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT])
        self.assertEqual(state.resurrections, 1)
        self.assertTrue(state.escalation_tripped)
        self.assertIn(fr.JOURNAL_ESCALATION, _journal_kinds(db))
        self.assertEqual(
            (save_dir / SAVE / "world.dat").read_bytes(),
            b"fallen-again")
        cont = _load_continuity(self.tmp)
        self.assertIsNone(cont.pending_crash)
        self.assertNotEqual(cont.last_handled_crash_signature,
                            first_signature)

    def test_recovery_failure_after_restore_retries_restart_only(self):
        db, df_dir, save_dir, _ = self._setup()
        restarts = []
        # Health never reports DF reachable: recovery times out.
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True,
                   http_get=lambda *a, **k: (
                       200, {"df_reachable": False}),
                   http_post=lambda *a, **k: (404, None))
        state = fw.poll_once(ctx)
        # VG-10b: the retry restarts the DF unit and the daemon
        # unit (the daemon start is what failed last time).
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        # After the backoff the retry restarts only: still one
        # aside folder, still one resurrection.
        ctx._clock[0] += fr.RETRY_BACKOFF_S + 1
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT,
                                   fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        self.assertEqual(len(list(save_dir.glob(f"{SAVE}-dead-*"))),
                         1)

    def test_drink_below_floor_pauses_loudly_without_loop(self):
        db, df_dir, save_dir, _ = self._setup()
        get, post = _healthy_http(drink=5, paused=True)
        resumes = []
        restarts = []

        def _post(url, token=None, timeout=10):
            if url.endswith("/v1/control/daemon/resume"):
                resumes.append(url)
            return post(url, token, timeout)

        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True,
                   http_get=get, http_post=_post)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        # The loop was NOT resumed (the fort stays paused) and
        # the failure is journaled.
        self.assertEqual(resumes, [])
        self.assertIn(fr.JOURNAL_FAILED, _journal_kinds(db))
        # Marked handled: no restore loop on the next poll.
        state = fw.poll_once(ctx)
        self.assertEqual(len(restarts), 2)
        self.assertEqual(state.resurrections, 1)

    def test_unpaused_after_restore_is_a_guard_failure(self):
        db, df_dir, save_dir, _ = self._setup()
        get, post = _healthy_http(drink=25, paused=False)
        resumes = []

        def _post(url, token=None, timeout=10):
            if url.endswith("/v1/control/daemon/resume"):
                resumes.append(url)
            return post(url, token, timeout)

        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   http_get=get, http_post=_post)
        state = fw.poll_once(ctx)
        self.assertEqual(resumes, [])
        self.assertEqual(state.resurrections, 1)
        self.assertIn(fr.JOURNAL_FAILED, _journal_kinds(db))

    def test_game_over_path_still_works_unchanged(self):
        db = _make_journal(self.tmp, [
            (NOW, 2000, "game_over", "old fall")])
        df_dir, save_dir = _make_save_tree(self.tmp)
        get, post = _healthy_http()
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   http_get=get, http_post=post)
        fr.ResurrectionState(save=SAVE, last_handled_event_id=1
                             ).save_to(fr.state_path(self.tmp, SAVE))
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)",
            (NOW + 1, 2100, "game_over", "new fall"))
        conn.commit()
        conn.close()
        state = fw.poll_once(ctx)
        self.assertEqual(state.resurrections, 1)
        self.assertEqual(state.last_handled_event_id, 2)

    def test_game_over_failure_escalates_to_crash_restore_once(self):
        # The blind game_over reload fails (DF is dead, the base
        # is world.dat-only); the crash path takes over the SAME
        # fall in the same poll, sharing the one count.
        db = _make_journal(self.tmp, [
            (NOW - 60, 219000, "watcher_continuity", "live"),
            (NOW, 219017, "game_over", "fall")])
        df_dir, save_dir = _make_save_tree(self.tmp)
        _seed_state(self.tmp)
        get, post = _healthy_http()
        calls = []

        def _restarter(unit):
            calls.append(unit)
            return len(calls) > 1  # first (blind) fails, second ok

        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=_restarter,
                   http_get=get, http_post=post)
        state = fw.poll_once(ctx)
        # VG-10b: the blind game_over restart touches the DF
        # unit only; the crash restore that follows restarts
        # the DF unit AND the daemon unit.
        self.assertEqual(calls, [fr.DEFAULT_DF_UNIT,
                                 fr.DEFAULT_DF_UNIT,
                                 fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)  # not 2
        self.assertEqual(state.last_handled_event_id, 2)
        self.assertIsNone(state.pending_event_id)
        self.assertEqual(
            (save_dir / SAVE / "world.sav").stat().st_size,
            NEW_BACKUP_SIZE)

    def test_reload_request_skips_crash_check(self):
        db, df_dir, save_dir, _ = self._setup()
        req = self.tmp / "reload-request"
        req.write_text("python scripts/reload_fort.py region2 --exact")
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   reload_request=req,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [])
        self.assertEqual(state.resurrections, 0)

    def test_unconfigured_context_never_runs_crash_check(self):
        # A default-constructed context (no df-dir) must never
        # observe the live save dir or unit.
        db = _live_journal(self.tmp)
        _seed_state(self.tmp)
        restarts = []
        ctx = fw.WatchContext(
            state_dir=self.tmp, save=SAVE, journal_db=db,
            now=lambda: NOW, sleep=lambda s: None,
            restarter=lambda unit: restarts.append(unit) or True,
            unit_state=lambda unit: "failed",
            df_alive=lambda: False,
            http_get=lambda *a, **k: (404, None),
            http_post=lambda *a, **k: (404, None))
        self.assertFalse(ctx.crash_configured)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [])
        self.assertEqual(state.resurrections, 0)

    def test_status_reports_crash_inputs(self):
        import io
        from contextlib import redirect_stdout
        db, df_dir, save_dir, _ = self._setup()
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False)
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(fw.cmd_status(ctx), 0)
        out = json.loads(buf.getvalue())
        crash = out["crash"]
        self.assertEqual(crash["base_save_state"], "dat_only")
        self.assertEqual(crash["newest_backup"],
                         f"{SAVE}-00129-07-03")
        self.assertEqual(crash["df_unit_state"], "failed")
        # VG-10b: the crash block also reports the daemon unit
        # state (the fake returns "failed" for every unit).
        self.assertEqual(crash["daemon_unit_state"], "failed")


class TestDetectCrashBackoffVG12(unittest.TestCase):
    """Direct detect_crash tests for the VG-12 backoff rule:
    the backoff suppresses a retry of the SAME crash only
    while the base is still the restored copy. A new fall
    (base no longer the restored copy) is evaluated by
    Branch B without waiting out the backoff."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _pending(self, save_dir: Path,
                 last_attempt_at: float) -> dict:
        """A pending crash whose restore landed: the base
        world.sav stat as recorded at restore time."""
        st = (save_dir / SAVE / "world.sav").stat()
        return {"signature": "crash:old",
                "first_seen_at": last_attempt_at,
                "last_attempt_at": last_attempt_at,
                "counted": True,
                "restored_backup": "00129-07-03",
                "restored_sav_mtime_ns": st.st_mtime_ns,
                "restored_sav_size": st.st_size}

    def test_same_crash_retry_inside_backoff_still_suppressed(self):
        # Base still the restored copy, df-main failed, 13 min
        # into the backoff: Branch A returns None. The VG-12
        # fix must not weaken this — a retry of the same crash
        # still waits out the backoff.
        db = _live_journal(self.tmp, tick=219017)
        df_dir, save_dir = _make_save_tree(self.tmp, base="loadable")
        cont = fw.Continuity(
            save=SAVE,
            pending_crash=self._pending(save_dir, NOW - 780))
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False)
        self.assertIsNone(fw.detect_crash(
            ctx, fr.ResurrectionState(save=SAVE), cont))

    def test_new_crash_inside_backoff_is_detected(self):
        # Same pending crash, 13 min into the backoff — but
        # the base is no longer the restored copy: the fort
        # fell again (new world.dat, no world.sav) and the
        # journal's newest ticked row moved on. Branch B fires
        # immediately, with a new signature, not counted yet,
        # and not flagged as already restored.
        db = _live_journal(self.tmp, tick=221715)
        df_dir, save_dir = _make_save_tree(self.tmp, base="loadable")
        pending = self._pending(save_dir, NOW - 780)
        (save_dir / SAVE / "world.sav").unlink()
        (save_dir / SAVE / "world.dat").write_bytes(b"fallen-again")
        cont = fw.Continuity(save=SAVE, pending_crash=pending)
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False)
        crash = fw.detect_crash(
            ctx, fr.ResurrectionState(save=SAVE), cont)
        self.assertIsNotNone(crash)
        self.assertNotEqual(crash["signature"],
                            pending["signature"])
        self.assertEqual(crash["base_state"], "dat_only")
        self.assertFalse(crash["restored_already"])
        self.assertFalse(crash["already_counted"])

    def _pointer_fall(self, last_attempt_at: float):
        """Pending crash + a NEW fall in the pointer folder
        while the base is still the untouched restored copy.

        Live shapes (2026-12-14): the daemon quicksave moves
        live-save.json to a dated backup folder
        (source daemon-quicksave), the supervisor then loads
        THAT folder, and a fall leaves it world.dat-only —
        while the base folder's restored world.sav stat still
        matches the pending record exactly, because the base
        was never loaded. The 2026-11-30 VG-12 fix keyed the
        backoff suppression on the base alone, so this fall
        was invisible inside the backoff and, after it, the
        restart-only retry rewound to the older base restore
        instead of evaluating the fresh crash."""
        db = _live_journal(self.tmp, tick=221715)
        df_dir, save_dir = _make_save_tree(self.tmp, base="loadable")
        pending = self._pending(save_dir, last_attempt_at)
        loaded = f"{SAVE}-00129-07-03"
        (save_dir / loaded / "world.sav").unlink()
        (save_dir / loaded / "world.dat").write_bytes(
            b"fallen-again")
        fw.sp.write_pointer(
            self.tmp / fw.sp.POINTER_FILENAME, loaded,
            source="daemon-quicksave", now=NOW - 600)
        cont = fw.Continuity(save=SAVE, pending_crash=pending)
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False)
        return ctx, cont, pending

    def test_pointer_fall_inside_backoff_is_detected(self):
        # 13 min into the backoff, base still the restored
        # copy, pointer folder fallen: Branch B fires now.
        ctx, cont, pending = self._pointer_fall(NOW - 780)
        crash = fw.detect_crash(
            ctx, fr.ResurrectionState(save=SAVE), cont)
        self.assertIsNotNone(crash)
        self.assertNotEqual(crash["signature"],
                            pending["signature"])
        self.assertEqual(crash["base_state"], "dat_only")
        self.assertFalse(crash["restored_already"])
        self.assertFalse(crash["already_counted"])

    def test_pointer_fall_after_backoff_is_not_a_base_rewind(self):
        # After the backoff the fresh fall still wins over the
        # restart-only retry: evaluating it as the old crash
        # would repoint the supervisor at the older base
        # restore and never count or restore the new fall.
        ctx, cont, pending = self._pointer_fall(
            NOW - fr.RETRY_BACKOFF_S - 1)
        crash = fw.detect_crash(
            ctx, fr.ResurrectionState(save=SAVE), cont)
        self.assertIsNotNone(crash)
        self.assertNotEqual(crash["signature"],
                            pending["signature"])
        self.assertFalse(crash["restored_already"])


class TestDaemonRestartVG10b(unittest.TestCase):
    """VG-10b: the crash path restarts the daemon explicitly,
    and a daemon-start failure retries while df-main is active
    and the daemon is down."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    @staticmethod
    def _unit_states(states):
        """unit_state fake dispatching on the unit name."""
        def _state(unit):
            return states.get(unit, "active")
        return _state

    def test_crash_restart_starts_daemon_after_df_main(self):
        db = _live_journal(self.tmp)
        df_dir, save_dir = _make_save_tree(self.tmp)
        _seed_state(self.tmp)
        get, post = _healthy_http()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=self._unit_states(
                       {fr.DEFAULT_DF_UNIT: "failed",
                        fw.DEFAULT_DAEMON_UNIT: "inactive"}),
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True,
                   http_get=get, http_post=post)
        state = fw.poll_once(ctx)
        # (a) DF first, daemon second, before any health wait.
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        self.assertIsNone(_load_continuity(self.tmp).pending_crash)

    def test_custom_daemon_unit_name_is_used(self):
        db = _live_journal(self.tmp)
        df_dir, save_dir = _make_save_tree(self.tmp)
        _seed_state(self.tmp)
        get, post = _healthy_http()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   daemon_unit="custom-daemon.service",
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True,
                   http_get=get, http_post=post)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   "custom-daemon.service"])
        self.assertEqual(state.resurrections, 1)

    def test_daemon_already_running_is_restarted_idempotently(self):
        # (c) The daemon reports active (stale-running) and the
        # crash path still issues its restart: `systemctl
        # restart` is idempotent, and skipping it would leave a
        # daemon holding a stale RPC connection.
        db = _live_journal(self.tmp)
        df_dir, save_dir = _make_save_tree(self.tmp)
        _seed_state(self.tmp)
        get, post = _healthy_http()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=self._unit_states(
                       {fr.DEFAULT_DF_UNIT: "failed",
                        fw.DEFAULT_DAEMON_UNIT: "active"}),
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True,
                   http_get=get, http_post=post)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        self.assertIsNone(_load_continuity(self.tmp).pending_crash)

    def test_daemon_start_failure_retries_while_df_active(self):
        # (b) The df restart succeeds but the daemon start
        # fails: a pending crash is recorded, and the retry
        # fires while df-main is ACTIVE and the daemon is down
        # (Branch A extension) — no re-restore, no recount.
        db = _live_journal(self.tmp)
        df_dir, save_dir = _make_save_tree(self.tmp)
        _seed_state(self.tmp)
        get, post = _healthy_http()
        restarts = []
        daemon_ok = [False]
        states = {fr.DEFAULT_DF_UNIT: "failed",
                  fw.DEFAULT_DAEMON_UNIT: "inactive"}
        alive = [False]

        def _restarter(unit):
            restarts.append(unit)
            if unit == fw.DEFAULT_DAEMON_UNIT:
                return daemon_ok[0]
            return True

        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=self._unit_states(states),
                   df_alive=lambda: alive[0],
                   restarter=_restarter,
                   http_get=get, http_post=post)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        cont = _load_continuity(self.tmp)
        self.assertIsNotNone(cont.pending_crash)
        self.assertEqual(cont.pending_crash["restored_backup"],
                         f"{SAVE}-00129-07-03")
        self.assertIn(fr.JOURNAL_FAILED, _journal_kinds(db))
        # Within the backoff: no retry even though df-main is
        # now active and the daemon is down.
        states[fr.DEFAULT_DF_UNIT] = "active"
        alive[0] = True
        state = fw.poll_once(ctx)
        self.assertEqual(len(restarts), 2)
        # After the backoff: Branch A fires on df active +
        # daemon down; the restore is NOT repeated (one aside
        # folder) and the count stays 1.
        daemon_ok[0] = True
        ctx._clock[0] += fr.RETRY_BACKOFF_S + 1
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT,
                                   fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        self.assertEqual(len(list(save_dir.glob(f"{SAVE}-dead-*"))),
                         1)
        self.assertIsNone(_load_continuity(self.tmp).pending_crash)
        self.assertEqual(
            (save_dir / SAVE / "world.sav").stat().st_size,
            NEW_BACKUP_SIZE)

    def test_deliberate_stop_after_pending_crash_never_fires(self):
        # (d) A pending crash exists (df restart failed), then
        # the whole stack is deliberately stopped: df-main
        # inactive, daemon inactive. Branch A must still never
        # fire — the deliberate-stop distinction survives the
        # VG-10b extension.
        db = _live_journal(self.tmp)
        df_dir, save_dir = _make_save_tree(self.tmp)
        _seed_state(self.tmp)
        restarts = []
        states = {fr.DEFAULT_DF_UNIT: "failed",
                  fw.DEFAULT_DAEMON_UNIT: "inactive"}
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=self._unit_states(states),
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or False)
        state = fw.poll_once(ctx)
        self.assertEqual(len(restarts), 1)
        self.assertEqual(state.resurrections, 1)
        self.assertIsNotNone(_load_continuity(self.tmp).pending_crash)
        states[fr.DEFAULT_DF_UNIT] = "inactive"
        ctx._clock[0] += fr.RETRY_BACKOFF_S + 1
        state = fw.poll_once(ctx)
        self.assertEqual(len(restarts), 1)
        self.assertEqual(state.resurrections, 1)

    def test_game_over_path_restarts_daemon_too(self):
        # (e) The game_over path restarts the daemon explicitly
        # after DF, like the crash path: restarting df-main
        # stops the daemon via Requires= and does not bring it
        # back (live 2026-12-11: daemon stopped 1 s into the
        # game_over restart; the old "daemon is alive there"
        # claim was wrong).
        db = _make_journal(self.tmp, [
            (NOW, 2000, "game_over", "old fall")])
        df_dir, save_dir = _make_save_tree(self.tmp)
        get, post = _healthy_http()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   restarter=lambda unit: restarts.append(unit)
                   or True,
                   http_get=get, http_post=post)
        fr.ResurrectionState(save=SAVE, last_handled_event_id=1
                             ).save_to(fr.state_path(self.tmp, SAVE))
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)",
            (NOW + 1, 2100, "game_over", "new fall"))
        conn.commit()
        conn.close()
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                    fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        self.assertEqual(state.last_handled_event_id, 2)

    def test_daemon_unit_cli_option(self):
        ap = fw.build_parser()
        args = ap.parse_args(["--save", SAVE, "run"])
        self.assertEqual(args.daemon_unit, fw.DEFAULT_DAEMON_UNIT)
        args = ap.parse_args(["--daemon-unit", "custom.service",
                              "--save", SAVE, "run"])
        self.assertEqual(args.daemon_unit, "custom.service")


class TestVerifyPostRestoreGuards(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _ctx_for(self, get):
        now = [NOW]

        def _now():
            return now[0]

        def _sleep(seconds):
            now[0] += seconds

        ctx = fw.WatchContext(
            state_dir=self.tmp, save=SAVE,
            journal_db=self.tmp / "journal.db",
            now=_now, sleep=_sleep, http_get=get,
            http_post=lambda *a, **k: (404, None))
        ctx._clock = now
        return ctx

    def test_guards_pass(self):
        get, _ = _healthy_http(drink=25, paused=True)
        ctx = self._ctx_for(get)
        ok, reason = fw.verify_post_restore_guards(
            ctx, NOW + fr.RECOVERY_TIMEOUT_S)
        self.assertEqual((ok, reason), (True, ""))

    def test_not_paused_fails_fast(self):
        get, _ = _healthy_http(drink=25, paused=False)
        ctx = self._ctx_for(get)
        ok, reason = fw.verify_post_restore_guards(
            ctx, NOW + fr.RECOVERY_TIMEOUT_S)
        self.assertEqual((ok, reason), (False, "not_paused"))
        # No polling: the fake clock did not advance.
        self.assertEqual(ctx._clock[0], NOW)

    def test_drink_low_fails_fast(self):
        get, _ = _healthy_http(drink=9, paused=True)
        ctx = self._ctx_for(get)
        ok, reason = fw.verify_post_restore_guards(
            ctx, NOW + fr.RECOVERY_TIMEOUT_S)
        self.assertEqual((ok, reason), (False, "drink_low"))
        self.assertEqual(ctx._clock[0], NOW)

    def test_unreadable_guard_reads_time_out(self):
        ctx = self._ctx_for(lambda *a, **k: (404, None))
        ok, reason = fw.verify_post_restore_guards(
            ctx, NOW + fr.RECOVERY_TIMEOUT_S)
        self.assertEqual((ok, reason), (False, "guard_timeout"))


class TestDrinkGuardLiveSourceVG11b(unittest.TestCase):
    """VG-11b: the post-restore drink guard reads drink from the
    LIVE stocks read (/v1/stocks), not the poller's lite
    /v1/status — which reports drink 0 whenever the poller's
    last fast collect had no stocks section (live-observed:
    status drink 0, fort drink 26)."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _ctx_for(self, get):
        now = [NOW]

        def _now():
            return now[0]

        def _sleep(seconds):
            now[0] += seconds

        ctx = fw.WatchContext(
            state_dir=self.tmp, save=SAVE,
            journal_db=self.tmp / "journal.db",
            now=_now, sleep=_sleep, http_get=get,
            http_post=lambda *a, **k: (404, None))
        ctx._clock = now
        return ctx

    def _mismatched_get(self, status_drink=0, live_drink=26,
                        status_paused=True, live_paused=True,
                        calls=None):
        """Fake daemon where /v1/status disagrees with the live
        reads: the poller's lite state says one thing, the
        fresh /v1/pause + /v1/stocks reads say another."""
        def get(url, token=None, timeout=10):
            if calls is not None:
                calls.append(url)
            if url.endswith("/v1/health"):
                return 200, {"ok": True, "df_reachable": True}
            if url.endswith("/v1/status"):
                return 200, {"population": 7,
                             "paused": status_paused,
                             "drink": status_drink,
                             "tick": 219100}
            if url.endswith("/v1/pause"):
                return 200, {"paused": live_paused}
            if url.endswith("/v1/stocks"):
                return 200, {"drink_units": live_drink,
                             "food_units": 41}
            if url.endswith("/v1/control/daemon"):
                return 200, {"loop_paused": False}
            return 404, None
        return get

    def test_status_drink_zero_but_live_stocks_26_passes(self):
        # The exact live-observed mismatch: /v1/status reports
        # drink 0 (poller lite state, no stocks section) while
        # the fort actually has 26. The guard must PASS — the
        # old code false-failed terminally here and killed the
        # recovery.
        calls = []
        ctx = self._ctx_for(self._mismatched_get(calls=calls))
        ok, reason = fw.verify_post_restore_guards(
            ctx, NOW + fr.RECOVERY_TIMEOUT_S)
        self.assertEqual((ok, reason), (True, ""))
        # The guard never consulted /v1/status at all: the
        # pass can only have come from the live stocks read.
        self.assertNotIn(f"{fw.DEFAULT_BASE_URL}/v1/status", calls)
        self.assertIn(f"{fw.DEFAULT_BASE_URL}/v1/stocks", calls)
        self.assertIn(f"{fw.DEFAULT_BASE_URL}/v1/pause", calls)

    def test_live_stocks_low_fails_even_when_status_says_high(self):
        # Mirror image: a stale-high /v1/status (drink 25) must
        # not mask a genuinely low live reading — the live
        # source governs, and the failure is still terminal
        # (same backup would fail the same guard).
        ctx = self._ctx_for(self._mismatched_get(
            status_drink=25, live_drink=5))
        ok, reason = fw.verify_post_restore_guards(
            ctx, NOW + fr.RECOVERY_TIMEOUT_S)
        self.assertEqual((ok, reason), (False, "drink_low"))
        self.assertEqual(ctx._clock[0], NOW)

    def test_status_paused_true_but_live_pause_false_fails(self):
        # Paused comes from the live /v1/pause read too: a
        # stale-true /v1/status must not mask a running game.
        ctx = self._ctx_for(self._mismatched_get(
            status_paused=True, live_paused=False))
        ok, reason = fw.verify_post_restore_guards(
            ctx, NOW + fr.RECOVERY_TIMEOUT_S)
        self.assertEqual((ok, reason), (False, "not_paused"))
        self.assertEqual(ctx._clock[0], NOW)

    def test_status_paused_false_but_live_pause_true_passes(self):
        # And the other way: a stale-false /v1/status must not
        # fail a fort that is actually paused with drink 26.
        ctx = self._ctx_for(self._mismatched_get(
            status_paused=False, live_paused=True))
        ok, reason = fw.verify_post_restore_guards(
            ctx, NOW + fr.RECOVERY_TIMEOUT_S)
        self.assertEqual((ok, reason), (True, ""))

    def test_malformed_guard_reads_are_transient(self):
        # Malformed-input table (AGENTS.md rule): a bad pause
        # or stocks body is transient — retried until the
        # deadline, never a terminal decision on a
        # half-established read.
        pause_cases = (
            ("http 404", (404, None)),
            ("non-dict body", (200, ["not", "a", "dict"])),
            ("missing paused", (200, {})),
            ("paused as string", (200, {"paused": "true"})),
            ("paused null", (200, {"paused": None})),
        )
        for label, pause_resp in pause_cases:
            with self.subTest(read="pause", case=label):
                def get(url, token=None, timeout=10,
                        resp=pause_resp):
                    if url.endswith("/v1/pause"):
                        return resp
                    return 200, {"drink_units": 26}
                ctx = self._ctx_for(get)
                ok, reason = fw.verify_post_restore_guards(
                    ctx, NOW + 30)
                self.assertEqual((ok, reason),
                                 (False, "guard_timeout"))
        stocks_cases = (
            ("http 503", (503, {"error": "busy"})),
            ("non-dict body", (200, ["not", "a", "dict"])),
            ("missing drink_units", (200, {})),
            ("drink as string", (200, {"drink_units": "26"})),
            ("drink as bool", (200, {"drink_units": True})),
            ("drink null", (200, {"drink_units": None})),
            ("drink as float", (200, {"drink_units": 26.5})),
        )
        for label, stocks_resp in stocks_cases:
            with self.subTest(read="stocks", case=label):
                def get(url, token=None, timeout=10,
                        resp=stocks_resp):
                    if url.endswith("/v1/pause"):
                        return 200, {"paused": True}
                    if url.endswith("/v1/stocks"):
                        return resp
                    return 404, None
                ctx = self._ctx_for(get)
                ok, reason = fw.verify_post_restore_guards(
                    ctx, NOW + 30)
                self.assertEqual((ok, reason),
                                 (False, "guard_timeout"))
        # A raising HTTP call is transient too.
        with self.subTest(read="pause", case="raises"):
            def get(url, token=None, timeout=10):
                raise RuntimeError("http down")
            ctx = self._ctx_for(get)
            ok, reason = fw.verify_post_restore_guards(
                ctx, NOW + 30)
            self.assertEqual((ok, reason),
                             (False, "guard_timeout"))

    def test_transient_stocks_failure_then_recovery_passes(self):
        # A 503 stocks read is retried, not terminal: the guard
        # passes once the live read lands.
        attempts = []

        def get(url, token=None, timeout=10):
            if url.endswith("/v1/pause"):
                return 200, {"paused": True}
            if url.endswith("/v1/stocks"):
                attempts.append(url)
                if len(attempts) < 3:
                    return 503, {"error": "busy"}
                return 200, {"drink_units": 26}
            return 404, None

        ctx = self._ctx_for(get)
        ok, reason = fw.verify_post_restore_guards(
            ctx, NOW + fr.RECOVERY_TIMEOUT_S)
        self.assertEqual((ok, reason), (True, ""))
        self.assertEqual(len(attempts), 3)

    def test_crash_recovery_completes_on_status_drink_zero(self):
        # End to end through poll_once: the crash path restores
        # the save and the recovery COMPLETES even though
        # /v1/status reports drink 0 — the old guard false-failed
        # here at "post_restore_guard" and left the fort paused
        # with the loop never resumed.
        db = _live_journal(self.tmp)
        df_dir, save_dir = _make_save_tree(self.tmp)
        _seed_state(self.tmp)
        # The get side carries the live-observed mismatch
        # (/v1/status drink 0, live stocks 26); the post side
        # is the healthy fake (resume + control).
        get = self._mismatched_get()
        _, post = _healthy_http()

        def _post(url, token=None, timeout=10):
            if url.endswith("/v1/control/daemon/resume"):
                return 200, {"ok": True, "loop_paused": False}
            return post(url, token, timeout)

        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True,
                   http_get=get, http_post=_post)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        self.assertEqual(
            (save_dir / SAVE / "world.sav").stat().st_size,
            NEW_BACKUP_SIZE)
        self.assertIn(fr.JOURNAL_RESURRECTED, _journal_kinds(db))
        self.assertNotIn(fr.JOURNAL_FAILED, _journal_kinds(db))


class TestUnitHelpers(unittest.TestCase):
    def test_unit_active_state_parses_show_output(self):
        with mock.patch("subprocess.run") as run:
            run.return_value = mock.Mock(
                returncode=0, stdout="failed\n", stderr="")
            self.assertEqual(fw.unit_active_state("u"), "failed")

    def test_unit_active_state_malformed_table(self):
        cases = (
            mock.Mock(returncode=1, stdout="failed\n", stderr=""),
            mock.Mock(returncode=0, stdout="", stderr=""),
            mock.Mock(returncode=0, stdout="a\nb\n", stderr=""),
        )
        for proc in cases:
            with self.subTest(proc=proc):
                with mock.patch("subprocess.run",
                                return_value=proc):
                    self.assertIsNone(fw.unit_active_state("u"))
        with mock.patch("subprocess.run",
                        side_effect=OSError("no systemctl")):
            self.assertIsNone(fw.unit_active_state("u"))

    def test_reset_failed_unit(self):
        with mock.patch("subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="",
                                         stderr="")
            self.assertTrue(fw.reset_failed_unit("u"))
            run.assert_called_once()
            args = run.call_args[0][0]
            self.assertEqual(args[:2], ["systemctl", "reset-failed"])
        with mock.patch("subprocess.run") as run:
            run.return_value = mock.Mock(returncode=1, stdout="",
                                         stderr="nope")
            self.assertFalse(fw.reset_failed_unit("u"))

    def test_default_df_alive_unknown_without_run_df(self):
        self.assertIsNone(fw.default_df_alive(None))


class TestUserFlag(unittest.TestCase):
    """H4: the three systemctl helpers thread --user through."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_restart_df_unit_user_flag(self):
        with mock.patch("subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="",
                                         stderr="")
            self.assertTrue(fw.restart_df_unit("u", user=True))
            self.assertEqual(run.call_args[0][0],
                             ["systemctl", "--user", "restart", "u"])
        with mock.patch("subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="",
                                         stderr="")
            self.assertTrue(fw.restart_df_unit("u"))
            self.assertEqual(run.call_args[0][0],
                             ["systemctl", "restart", "u"])

    def test_unit_active_state_user_flag(self):
        with mock.patch("subprocess.run") as run:
            run.return_value = mock.Mock(
                returncode=0, stdout="failed\n", stderr="")
            self.assertEqual(fw.unit_active_state("u", user=True),
                             "failed")
            self.assertEqual(run.call_args[0][0],
                             ["systemctl", "--user", "show", "u",
                              "--property=ActiveState", "--value"])

    def test_reset_failed_unit_user_flag(self):
        with mock.patch("subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="",
                                         stderr="")
            self.assertTrue(fw.reset_failed_unit("u", user=True))
            self.assertEqual(run.call_args[0][0],
                             ["systemctl", "--user", "reset-failed",
                              "u"])

    def test_context_binds_user_flag_to_helpers(self):
        df_dir = self.tmp / "df"
        save_dir = df_dir / "data" / "save"
        ctx = fw.WatchContext(
            state_dir=self.tmp, save=SAVE, df_dir=df_dir,
            save_dir=save_dir, systemctl_user=True)
        for helper, func in (
                (ctx.restarter, fw.restart_df_unit),
                (ctx.unit_state, fw.unit_active_state),
                (ctx.unit_resetter, fw.reset_failed_unit)):
            self.assertIs(helper.func, func)
            self.assertEqual(helper.keywords, {"user": True})
        ctx = fw.WatchContext(
            state_dir=self.tmp, save=SAVE, df_dir=df_dir,
            save_dir=save_dir)
        for helper in (ctx.restarter, ctx.unit_state,
                       ctx.unit_resetter):
            self.assertEqual(helper.keywords, {"user": False})

    def test_context_user_helpers_call_systemctl_user(self):
        # End to end through the bound partial: a restart via
        # the context runs `systemctl --user restart ...`.
        df_dir = self.tmp / "df"
        save_dir = df_dir / "data" / "save"
        ctx = fw.WatchContext(
            state_dir=self.tmp, save=SAVE, df_dir=df_dir,
            save_dir=save_dir, systemctl_user=True)
        with mock.patch("subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="",
                                         stderr="")
            self.assertTrue(ctx.restarter("u"))
            self.assertEqual(run.call_args[0][0],
                             ["systemctl", "--user", "restart", "u"])

    def test_parser_user_and_dead_saves_flags(self):
        parsed = fw.build_parser().parse_args(
            ["--user", "--dead-saves", "/tmp/x.txt",
             "--save", SAVE, "run"])
        self.assertTrue(parsed.user)
        self.assertEqual(parsed.dead_saves, "/tmp/x.txt")
        parsed = fw.build_parser().parse_args(["--save", SAVE,
                                               "run"])
        self.assertFalse(parsed.user)
        self.assertIsNone(parsed.dead_saves)


class TestDeadSaves(unittest.TestCase):
    """H5: the dead-end denylist (read_dead_saves +
    newest_intact_backup's skip)."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_read_missing_file_is_empty(self):
        self.assertEqual(
            fw.read_dead_saves(self.tmp / "dead-saves.txt"), set())

    def test_read_parses_comments_blanks_whitespace(self):
        path = self.tmp / "dead-saves.txt"
        path.write_text(
            "# S1 has no known dead ends yet\n"
            "\n"
            f"  {SAVE}-00129-07-03  \n"
            f"{SAVE}-00129-07-13\n"
            "# region2 names do not apply to S1\n")
        self.assertEqual(
            fw.read_dead_saves(path),
            {f"{SAVE}-00129-07-03", f"{SAVE}-00129-07-13"})

    def test_read_unreadable_is_empty(self):
        # A directory in place of the file: OSError, not a crash.
        self.assertEqual(
            fw.read_dead_saves(self.tmp), set())

    def test_denied_newest_falls_back(self):
        _, save_dir = _make_save_tree(self.tmp)
        self.assertEqual(
            fw.newest_intact_backup(
                save_dir, SAVE, {f"{SAVE}-00129-07-03"}),
            f"{SAVE}-00125-07-01")

    def test_all_denied_returns_none(self):
        _, save_dir = _make_save_tree(self.tmp)
        self.assertIsNone(fw.newest_intact_backup(
            save_dir, SAVE,
            {f"{SAVE}-00125-07-01", f"{SAVE}-00129-07-03"}))

    def test_denied_non_newest_changes_nothing(self):
        _, save_dir = _make_save_tree(self.tmp)
        self.assertEqual(
            fw.newest_intact_backup(
                save_dir, SAVE, {f"{SAVE}-00125-07-01"}),
            f"{SAVE}-00129-07-03")

    def test_restore_skips_denied_newest(self):
        _, save_dir = _make_save_tree(self.tmp)
        backup, error = fw.restore_base_from_newest_backup(
            save_dir, SAVE, now=NOW,
            denied={f"{SAVE}-00129-07-03"})
        self.assertEqual(backup, f"{SAVE}-00125-07-01")
        self.assertIsNone(error)
        self.assertEqual(
            (save_dir / SAVE / "world.sav").stat().st_size,
            OLD_BACKUP_SIZE)

    def test_crash_flow_uses_denylist(self):
        # Full poll: the denied newest must not be restored.
        db = _live_journal(self.tmp)
        df_dir, save_dir = _make_save_tree(self.tmp)
        _seed_state(self.tmp)
        get, post = _healthy_http()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   denied_saves={f"{SAVE}-00129-07-03"},
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True,
                   http_get=get, http_post=post)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        self.assertEqual(
            (save_dir / SAVE / "world.sav").stat().st_size,
            OLD_BACKUP_SIZE)

    def test_status_reports_denied_saves(self):
        import io
        from contextlib import redirect_stdout
        db = _live_journal(self.tmp)
        df_dir, save_dir = _make_save_tree(self.tmp)
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   denied_saves={f"{SAVE}-00129-07-03"})
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(fw.cmd_status(ctx), 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["crash"]["denied_saves"],
                         [f"{SAVE}-00129-07-03"])
        self.assertEqual(out["crash"]["newest_backup"],
                         f"{SAVE}-00125-07-01")
        # The presence-only newest is still the denied one —
        # the contrast is what shows a skip happened.
        self.assertEqual(out["crash"]["newest_dated"],
                         f"{SAVE}-00129-07-03")


#: Live S1 world.sav sizes (bytes), read off Mikey's machine
#: 2026-12-02: base save region6-01050-01-15 and its dated
#: backups, newest first. Growth over ~2.5 in-game years is
#: +2.6% — the 2x integrity band is generous against these.
S1_SIZES = (("01053-02-08", 35_928_968),
            ("01052-12-25", 35_900_340),
            ("01052-12-04", 35_878_425),
            ("01052-11-04", 35_822_601),
            ("01050-06-15", 35_028_792))


class TestBackupIntegrity(unittest.TestCase):
    """H6: the backup integrity check on restore selection,
    grounded in live S1 world.sav sizes."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _sized_tree(self, backups):
        """Save tree whose world.sav files are sparse files of
        the given sizes — st_size is real, no bytes are written
        (a 36 MB fixture must not cost 36 MB of writes)."""
        df_dir = self.tmp / "df"
        save_dir = df_dir / "data" / "save"
        base_dir = save_dir / SAVE
        base_dir.mkdir(parents=True, exist_ok=True)
        (base_dir / "world.dat").write_bytes(b"fallen-world")
        for date, size in backups:
            d = save_dir / f"{SAVE}-{date}"
            d.mkdir(parents=True, exist_ok=True)
            with open(d / "world.sav", "wb") as fh:
                fh.truncate(size)
        return df_dir, save_dir

    def test_all_good_picks_newest_live_sizes(self):
        _, save_dir = self._sized_tree(S1_SIZES)
        self.assertEqual(
            fw.newest_intact_backup(save_dir, SAVE),
            f"{SAVE}-01053-02-08")

    def test_torn_newest_falls_back(self):
        backups = (("01053-02-08", 123_456),) + S1_SIZES[1:]
        _, save_dir = self._sized_tree(backups)
        self.assertEqual(
            fw.newest_intact_backup(save_dir, SAVE),
            f"{SAVE}-01052-12-25")

    def test_zero_newest_falls_back(self):
        backups = (("01053-02-08", 0),) + S1_SIZES[1:]
        _, save_dir = self._sized_tree(backups)
        self.assertEqual(
            fw.newest_intact_backup(save_dir, SAVE),
            f"{SAVE}-01052-12-25")

    def test_oversize_newest_falls_back(self):
        # 100 MB is >2x the largest older backup (35,900,340):
        # not a plausible save, a corrupt one.
        backups = (("01053-02-08", 100_000_000),) + S1_SIZES[1:]
        _, save_dir = self._sized_tree(backups)
        self.assertEqual(
            fw.newest_intact_backup(save_dir, SAVE),
            f"{SAVE}-01052-12-25")

    def test_single_good_backup_passes(self):
        _, save_dir = self._sized_tree(S1_SIZES[:1])
        self.assertEqual(
            fw.newest_intact_backup(save_dir, SAVE),
            f"{SAVE}-01053-02-08")

    def test_single_tiny_backup_rejected(self):
        _, save_dir = self._sized_tree((("01053-02-08", 500_000),))
        self.assertIsNone(fw.newest_intact_backup(save_dir, SAVE))

    def test_ratio_boundaries(self):
        # Reference is the older backup (20,000,000 bytes):
        # exactly 2x passes, one byte over fails; exactly
        # half passes, one byte under fails.
        _, save_dir = self._sized_tree(
            (("01052-12-25", 20_000_000),
             ("01053-02-08", 40_000_000)))
        self.assertEqual(
            fw.newest_intact_backup(save_dir, SAVE),
            f"{SAVE}-01053-02-08")
        _, save_dir = self._sized_tree(
            (("01052-12-25", 20_000_000),
             ("01053-02-08", 40_000_001)))
        self.assertEqual(
            fw.newest_intact_backup(save_dir, SAVE),
            f"{SAVE}-01052-12-25")
        _, save_dir = self._sized_tree(
            (("01052-12-25", 20_000_000),
             ("01053-02-08", 10_000_000)))
        self.assertEqual(
            fw.newest_intact_backup(save_dir, SAVE),
            f"{SAVE}-01053-02-08")
        _, save_dir = self._sized_tree(
            (("01052-12-25", 20_000_000),
             ("01053-02-08", 9_999_999)))
        self.assertEqual(
            fw.newest_intact_backup(save_dir, SAVE),
            f"{SAVE}-01052-12-25")

    def test_torn_reference_does_not_poison_newest(self):
        # The middle backup is torn-small (5 MB); the newest is
        # a good 35,928,968. The reference is the LARGEST older
        # backup, so the torn middle one cannot reject the good
        # newest.
        _, save_dir = self._sized_tree(
            (("01052-12-25", 35_900_340),
             ("01052-12-26", 5_000_000),
             ("01053-02-08", 35_928_968)))
        self.assertEqual(
            fw.newest_intact_backup(save_dir, SAVE),
            f"{SAVE}-01053-02-08")

    def test_newest_dated_backup_is_presence_only(self):
        # The primitive still returns a torn newest — only the
        # intact pick (what the restore path uses) rejects it.
        _, save_dir = self._sized_tree(
            (("01053-02-08", 123_456),) + S1_SIZES[1:])
        self.assertEqual(fw.newest_dated_backup(save_dir, SAVE),
                         f"{SAVE}-01053-02-08")

    def test_restore_refuses_when_all_rejected(self):
        _, save_dir = self._sized_tree(
            (("01052-12-25", 100), ("01053-02-08", 200)))
        backup, error = fw.restore_base_from_newest_backup(
            save_dir, SAVE, now=NOW)
        self.assertIsNone(backup)
        self.assertIn("human must pick", error)
        # The fallen base is untouched.
        self.assertEqual(
            (save_dir / SAVE / "world.dat").read_bytes(),
            b"fallen-world")

    def test_restore_records_chosen_size_in_journal(self):
        # Full crash flow with live S1 sizes: the resurrection
        # journal event names the chosen backup and its
        # world.sav size.
        db = _live_journal(self.tmp)
        df_dir, save_dir = self._sized_tree(S1_SIZES)
        _seed_state(self.tmp)
        get, post = _healthy_http()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   unit_state=lambda unit: "failed",
                   df_alive=lambda: False,
                   restarter=lambda unit: restarts.append(unit)
                   or True,
                   http_get=get, http_post=post)
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                   fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        self.assertEqual(
            (save_dir / SAVE / "world.sav").stat().st_size,
            35_928_968)
        resurrected = [
            detail for kind, detail in _journal_details(db)
            if kind == fr.JOURNAL_RESURRECTED]
        self.assertEqual(len(resurrected), 1)
        self.assertIn(f"{SAVE}-01053-02-08", resurrected[0])
        self.assertIn("35928968", resurrected[0])


#: Live S2 fort (2026-12-03, data/save): the base folder is
#: 24 chars, so DF backs it up under its first 20 chars.
S2_SAVE = "gen2-region7-00332-01-15"
S2_STEM = "gen2-region7-00332-0"
#: Live S2 dated backups, oldest first (the folder names as
#: DF wrote them — do not "fix" them to the full save name).
S2_BACKUP_DATES = ("00332-04-27", "00332-08-01", "00332-11-21",
                   "00332-12-06", "00333-01-01", "00333-02-05")


class TestBackupStemS2(unittest.TestCase):
    """S2 stem: DF truncates a >20-char save folder to its
    first 20 chars for autobackups, so the watcher's crash
    path must match the truncated stem — never a wrong
    restore, and a contested stem refuses loudly."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _s2_tree(self, base="dat_only",
                 dates=S2_BACKUP_DATES, size=NEW_BACKUP_SIZE):
        """Scratch save dir with the S2 base + dated backups
        under the truncated stem; sparse world.sav files, so
        sizes are real and no bytes are written."""
        df_dir = self.tmp / "df"
        save_dir = df_dir / "data" / "save"
        if base in ("dat_only", "loadable"):
            base_dir = save_dir / S2_SAVE
            base_dir.mkdir(parents=True, exist_ok=True)
            if base == "dat_only":
                (base_dir / "world.dat").write_bytes(b"fallen-world")
            else:
                (base_dir / "world.sav").write_bytes(b"live-world")
        for date in dates:
            d = save_dir / f"{S2_STEM}-{date}"
            d.mkdir(parents=True, exist_ok=True)
            with open(d / "world.sav", "wb") as fh:
                fh.truncate(size)
        return df_dir, save_dir

    def test_stems_short_name_is_itself(self):
        self.assertEqual(fw._backup_stems(SAVE), (SAVE,))
        self.assertEqual(fw._backup_stems("region1"), ("region1",))

    def test_stems_long_name_adds_truncation(self):
        self.assertEqual(fw._backup_stems(S2_SAVE),
                         (S2_SAVE, S2_STEM))
        # Exactly 20 chars: no truncation, one stem.
        self.assertEqual(fw._backup_stems("0123456789" * 2),
                         ("0123456789" * 2,))

    def test_s2_newest_intact_is_newest_dated(self):
        _, save_dir = self._s2_tree()
        self.assertEqual(fw.newest_dated_backup(save_dir, S2_SAVE),
                         f"{S2_STEM}-00333-02-05")
        self.assertEqual(fw.newest_intact_backup(save_dir, S2_SAVE),
                         f"{S2_STEM}-00333-02-05")

    def test_s2_restore_copies_newest(self):
        _, save_dir = self._s2_tree()
        backup, error = fw.restore_base_from_newest_backup(
            save_dir, S2_SAVE, now=NOW)
        self.assertEqual(backup, f"{S2_STEM}-00333-02-05")
        self.assertIsNone(error)
        self.assertEqual(
            (save_dir / S2_SAVE / "world.sav").stat().st_size,
            NEW_BACKUP_SIZE)

    def test_s2_no_backups_refuses(self):
        _, save_dir = self._s2_tree(dates=())
        self.assertIsNone(fw.newest_intact_backup(save_dir, S2_SAVE))
        backup, error = fw.restore_base_from_newest_backup(
            save_dir, S2_SAVE, now=NOW)
        self.assertIsNone(backup)
        self.assertIn("no dated backup", error)

    def test_s2_torn_newest_falls_back(self):
        # Newest backup torn-small: the previous one wins.
        _, save_dir = self._s2_tree()
        newest = save_dir / f"{S2_STEM}-00333-02-05" / "world.sav"
        with open(newest, "wb") as fh:
            fh.truncate(123_456)
        self.assertEqual(fw.newest_intact_backup(save_dir, S2_SAVE),
                         f"{S2_STEM}-00333-01-01")

    def test_short_names_still_resolve(self):
        # region1 (live shape): base + one dated backup under
        # the full name, newest by in-game date.
        df_dir = self.tmp / "df"
        save_dir = df_dir / "data" / "save"
        base_dir = save_dir / "region1"
        base_dir.mkdir(parents=True, exist_ok=True)
        (base_dir / "world.dat").write_bytes(b"fallen-world")
        d = save_dir / "region1-00306-07-01"
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "world.sav", "wb") as fh:
            fh.truncate(NEW_BACKUP_SIZE)
        self.assertEqual(
            fw.newest_intact_backup(save_dir, "region1"),
            "region1-00306-07-01")

    def test_contested_truncated_stem_refuses(self):
        # A sibling save truncating to the same 20 chars:
        # the stem is ambiguous, so it is dropped — no match,
        # never the sibling's backup.
        _, save_dir = self._s2_tree()
        sib = save_dir / "gen2-region7-00332-01-16"
        sib.mkdir(parents=True, exist_ok=True)
        (sib / "world.sav").write_bytes(b"x" * NEW_BACKUP_SIZE)
        self.assertIsNone(fw.newest_dated_backup(save_dir, S2_SAVE))
        self.assertIsNone(fw.newest_intact_backup(save_dir, S2_SAVE))
        backup, error = fw.restore_base_from_newest_backup(
            save_dir, S2_SAVE, now=NOW)
        self.assertIsNone(backup)
        self.assertIn("no dated backup", error)
        # The sibling has no full-stem backups either.
        self.assertIsNone(fw.newest_intact_backup(
            save_dir, "gen2-region7-00332-01-16"))

    def test_sibling_backup_folders_do_not_contest(self):
        # The S2 backups themselves share the truncated stem;
        # they are the lineage, not competitors.
        _, save_dir = self._s2_tree()
        self.assertEqual(fw.newest_intact_backup(save_dir, S2_SAVE),
                         f"{S2_STEM}-00333-02-05")

    def test_restore_aside_folder_does_not_contest(self):
        # A previous crash restore moves the fallen base aside
        # as <save>-dead-<UTC ts>; that folder truncates to the
        # same 20 chars, but it is this save's own aside — the
        # NEXT crash must still resolve the newest backup.
        _, save_dir = self._s2_tree()
        aside = save_dir / f"{S2_SAVE}-dead-20261203-095945"
        aside.mkdir(parents=True, exist_ok=True)
        (aside / "world.dat").write_bytes(b"fallen-world")
        self.assertEqual(fw.newest_intact_backup(save_dir, S2_SAVE),
                         f"{S2_STEM}-00333-02-05")


class TestStaleGameOver(unittest.TestCase):
    """2026-12-11 live bug: fort_watch acted on OLD game_over
    20753 from pulled state — the fort had been resurrected by
    hand and played to year 341 (decisions to 4933) — stopped
    the daemon, timed out the df-main restart at 120 s, and
    left a pending retry. A fall the journal proves the fort
    lived past must be marked handled, never resurrected."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _poll(self, db, seed=True, **state_kw):
        df_dir, save_dir = _make_save_tree(self.tmp,
                                           base="loadable")
        get, post = _healthy_http()
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   restarter=lambda unit: restarts.append(unit)
                   or True,
                   http_get=get, http_post=post)
        if seed:
            fr.ResurrectionState(
                save=SAVE, last_handled_event_id=0,
                **state_kw).save_to(fr.state_path(self.tmp, SAVE))
        return fw.poll_once(ctx), restarts, ctx

    def _add_decisions(self, db, rows):
        conn = sqlite3.connect(str(db))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS decisions ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, "
            "tick INTEGER)")
        for at, tick in rows:
            conn.execute(
                "INSERT INTO decisions (at, tick) VALUES (?, ?)",
                (at, tick))
        conn.commit()
        conn.close()

    def test_stale_fall_with_later_decisions_never_resurrects(self):
        # The incident shape: state file exists but never
        # marked the fall handled; decisions prove the fort
        # was played for days afterwards.
        db = _make_journal(self.tmp, [
            (NOW - 86400, 200000, "game_over", "fort fallen")])
        self._add_decisions(db, [(NOW - 80000, 150000),
                                 (NOW - 60, 219017)])
        state, restarts, ctx = self._poll(db)
        self.assertEqual(restarts, [])
        self.assertEqual(state.resurrections, 0)
        self.assertEqual(state.last_handled_event_id, 1)
        self.assertIn(fr.JOURNAL_STALE, _journal_kinds(db))
        # And it stays handled: no repeat on the next poll.
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [])
        self.assertEqual(
            _journal_kinds(db).count(fr.JOURNAL_STALE), 1)

    def test_stale_fall_with_later_ticked_row(self):
        db = _make_journal(self.tmp, [
            (NOW - 86400, 200000, "game_over", "fort fallen"),
            (NOW - 60, 219017, "watcher_continuity",
             "last_tick=219017")])
        state, restarts, _ = self._poll(db)
        self.assertEqual(restarts, [])
        self.assertEqual(state.last_handled_event_id, 1)
        self.assertEqual(state.resurrections, 0)

    def test_fresh_fall_after_last_live_resurrects(self):
        db = _make_journal(self.tmp, [
            (NOW - 3600, 219000, "watcher_continuity", "live"),
            (NOW - 60, 219017, "game_over", "fort fallen")])
        state, restarts, _ = self._poll(db)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                    fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        self.assertEqual(state.last_handled_event_id, 2)

    def test_already_handled_event_never_repeats(self):
        db = _make_journal(self.tmp, [
            (NOW - 60, 219017, "game_over", "fort fallen")])
        df_dir, save_dir = _make_save_tree(self.tmp,
                                           base="loadable")
        restarts = []
        ctx = _ctx(self.tmp, db, df_dir, save_dir,
                   restarter=lambda unit: restarts.append(unit)
                   or True)
        fr.ResurrectionState(save=SAVE, last_handled_event_id=1,
                             resurrections=1).save_to(
                                 fr.state_path(self.tmp, SAVE))
        state = fw.poll_once(ctx)
        self.assertEqual(restarts, [])
        self.assertEqual(state.resurrections, 1)

    def test_first_start_only_game_over_resurrects(self):
        # No state file, no later activity: still the fort's
        # latest chapter, so first start resurrects it.
        db = _make_journal(self.tmp, [
            (NOW - 60, 219017, "game_over", "fort fallen")])
        state, restarts, _ = self._poll(db, seed=False)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                    fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)
        self.assertEqual(state.last_handled_event_id, 1)

    def test_first_start_stale_fall_seeds_watermark(self):
        db = _make_journal(self.tmp, [
            (NOW - 86400, 200000, "game_over", "fort fallen")])
        self._add_decisions(db, [(NOW - 60, 219017)])
        state, restarts, _ = self._poll(db, seed=False)
        self.assertEqual(restarts, [])
        self.assertEqual(state.resurrections, 0)
        self.assertEqual(state.last_handled_event_id, 1)
        loaded, error = fr.ResurrectionState.load(
            fr.state_path(self.tmp, SAVE), SAVE)
        self.assertIsNone(error)
        self.assertEqual(loaded.last_handled_event_id, 1)

    def test_pending_retry_cleared_by_later_decisions(self):
        # A restart the watcher timed out on actually worked:
        # decisions resumed, so the pending retry must die at
        # once — not re-restart the recovered fort after the
        # backoff. Count stays spent (it was counted once).
        db = _make_journal(self.tmp, [
            (NOW - 3600, 219017, "game_over", "fort fallen")])
        self._add_decisions(db, [(NOW - 60, 210000)])
        state, restarts, _ = self._poll(
            db, resurrections=1, pending_event_id=1,
            last_restart_attempt_at=NOW - 3500)
        self.assertEqual(restarts, [])
        self.assertIsNone(state.pending_event_id)
        self.assertEqual(state.last_handled_event_id, 1)
        self.assertEqual(state.resurrections, 1)

    def test_intent_and_lifecycle_rows_are_not_evidence(self):
        # fort_resurrected is journaled BEFORE the restart it
        # announces and daemon_started also fires against a
        # title screen: neither may cancel a fresh fall.
        db = _make_journal(self.tmp, [
            (NOW - 3600, 219017, "game_over", "fort fallen"),
            (NOW - 3500, None, "fort_resurrected", "intent"),
            (NOW - 3400, None, "daemon_started", "pid 1"),
            (NOW - 3300, None, "fort_resurrection_failed",
             "restart failed")])
        state, restarts, _ = self._poll(db)
        self.assertEqual(restarts, [fr.DEFAULT_DF_UNIT,
                                    fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.resurrections, 1)

    def test_same_tick_row_inside_grace_is_shutdown_noise(self):
        db = _make_journal(self.tmp, [
            (NOW - 3600, 219017, "game_over", "fort fallen"),
            (NOW - 3590, 219017, "season", "in-flight tick")])
        state, restarts, _ = self._poll(db)
        self.assertEqual(len(restarts), 2)
        self.assertEqual(state.resurrections, 1)

    def test_continuity_last_live_after_fall_is_stale(self):
        db = _make_journal(self.tmp, [
            (NOW - 86400, 200000, "game_over", "fort fallen")])
        fw.Continuity(save=SAVE, last_live_at=NOW - 60,
                      last_live_tick=219017).save_to(
                          fw.continuity_path(self.tmp, SAVE))
        state, restarts, _ = self._poll(db)
        self.assertEqual(restarts, [])
        self.assertEqual(state.last_handled_event_id, 1)

    def test_malformed_evidence_never_restarts_blind(self):
        db = _make_journal(self.tmp, [
            (NOW - 3600, 219017, "game_over", "fort fallen")])
        self._add_decisions(db, [("not-a-time", 210000)])
        state, restarts, _ = self._poll(db)
        self.assertEqual(restarts, [])
        self.assertEqual(state.resurrections, 0)
        self.assertEqual(state.last_handled_event_id, 0)

    def test_status_reports_stale_apart_from_unhandled(self):
        import io
        from contextlib import redirect_stdout
        db = _make_journal(self.tmp, [
            (NOW - 86400, 200000, "game_over", "stale fall"),
            (NOW - 60, 219017, "game_over", "fresh fall")])
        self._add_decisions(db, [(NOW - 80000, 150000)])
        # The decision predates the fresh fall but postdates
        # the stale one; the later fall also condemns the
        # earlier. Only the fresh fall is actionable.
        df_dir, save_dir = _make_save_tree(self.tmp,
                                           base="loadable")
        ctx = _ctx(self.tmp, db, df_dir, save_dir)
        _seed_state(self.tmp)
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(fw.cmd_status(ctx), 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(
            [e["id"] for e in out["unhandled_game_over"]], [2])
        self.assertEqual(
            [e["id"] for e in out["stale_game_over"]], [1])
        self.assertIn("evidence", out["stale_game_over"][0])

    def test_restart_timeout_covers_stop_and_start(self):
        # systemctl restart waits: daemon stop (180) + DF stop
        # (30) + DF start-to-ready (600). The old 120 s timed
        # out a healthy restart live on 2026-12-11.
        self.assertGreaterEqual(fr.RESTART_TIMEOUT_S, 180 + 30
                                + 600)


if __name__ == "__main__":
    unittest.main()
