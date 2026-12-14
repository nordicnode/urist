"""Offline tests for the LP-19 fort-fall watcher (fort_reload +
fort_watch). No game, no systemd, no network: the journal is a
temp SQLite DB, the daemon HTTP API is a local http.server, and
the systemctl call is a fake.
"""
import http.server
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))

from dfagent_harness import fort_reload as fr  # noqa: E402

import fort_watch as fw  # noqa: E402

SAVE = "region2-00125-04-12"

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
    """Temp journal.db with daemon_events rows (kind, detail).
    Each call gets its own file, so a test can build two."""
    fd, name = tempfile.mkstemp(dir=tmp, prefix="journal-",
                                suffix=".db")
    os.close(fd)
    db = Path(name)
    conn = sqlite3.connect(str(db))
    conn.executescript(_JOURNAL_SCHEMA)
    for kind, detail in rows:
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)", (1700000000.0, 1000, kind, detail))
    conn.commit()
    conn.close()
    return db


def _ctx(tmp: Path, journal_db: Path, **kw) -> fw.WatchContext:
    """WatchContext with fakes: a clock that advances on sleep
    (so recovery waits terminate), no real systemctl, no real
    HTTP unless the test passes callables."""
    now = [1700000000.0]

    def _now():
        return now[0]

    def _sleep(seconds):
        now[0] += seconds

    ctx = fw.WatchContext(
        state_dir=tmp, save=SAVE, journal_db=journal_db,
        now=_now, sleep=_sleep,
        restarter=kw.pop("restarter", lambda unit: True),
        http_get=kw.pop("http_get", lambda *a, **k: (404, None)),
        http_post=kw.pop("http_post", lambda *a, **k: (404, None)),
        **kw)
    ctx._clock = now  # tests may advance ctx._clock[0]
    return ctx


def _healthy_http():
    """HTTP fakes for a fully successful recovery: health says DF
    reachable, status shows 7 citizens, resume + control confirm
    the loop unpaused."""
    def _get(url, token=None, timeout=10):
        if url.endswith("/v1/health"):
            return 200, {"ok": True, "df_reachable": True}
        if url.endswith("/v1/status"):
            return 200, {"population": 7}
        if url.endswith("/v1/control/daemon"):
            return 200, {"loop_paused": False}
        return 404, None

    def _post(url, token=None, timeout=10):
        if url.endswith("/v1/control/daemon/resume"):
            return 200, {"ok": True, "loop_paused": False}
        return 404, None

    return _get, _post


class TestValidateSaveName(unittest.TestCase):
    def test_valid(self):
        for name in ("region2-00125-04-12", "region2", "a.b-c_d", "X"):
            self.assertEqual(fr.validate_save_name(name), name)

    def test_malformed_table(self):
        for bad in ("", None, 123, True, "a/b", "../x", "a b", "-x",
                    "a;b", "a\nb", ".", "..", "a|b", "save name"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    fr.validate_save_name(bad)


class TestStatePath(unittest.TestCase):
    def test_per_save_file(self):
        p = fr.state_path("/tmp/state", SAVE)
        self.assertEqual(p.name, f"fort-resurrection-{SAVE}.json")

    def test_bad_save_rejected(self):
        with self.assertRaises(ValueError):
            fr.state_path("/tmp/state", "../evil")


class TestResurrectionState(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _path(self):
        return fr.state_path(self.tmp, SAVE)

    def test_round_trip(self):
        st = fr.ResurrectionState(
            save=SAVE, resurrections=2, last_handled_event_id=41,
            guard_tripped=False, pending_event_id=42,
            last_restart_attempt_at=1700000001.0)
        st.save_to(self._path())
        loaded, error = fr.ResurrectionState.load(self._path(), SAVE)
        self.assertIsNone(error)
        self.assertEqual(loaded, st)
        # Atomic save leaves no temp file behind.
        self.assertEqual([p.name for p in self.tmp.iterdir()],
                         [self._path().name])

    def test_missing_file_is_fresh_not_error(self):
        loaded, error = fr.ResurrectionState.load(self._path(), SAVE)
        self.assertIsNone(error)
        self.assertEqual(loaded.resurrections, 0)
        self.assertFalse(loaded.guard_tripped)

    def test_corrupt_json_starts_fresh_and_reports(self):
        self._path().write_text("{not json")
        loaded, error = fr.ResurrectionState.load(self._path(), SAVE)
        self.assertIsNotNone(error)
        self.assertEqual(loaded.resurrections, 0)

    def test_wrong_version_starts_fresh_and_reports(self):
        self._path().write_text(json.dumps(
            {"version": 99, "save": SAVE, "resurrections": 1,
             "guard_tripped": False}))
        loaded, error = fr.ResurrectionState.load(self._path(), SAVE)
        self.assertIsNotNone(error)
        self.assertEqual(loaded.resurrections, 0)

    def test_wrong_type_starts_fresh_and_reports(self):
        for bad in ({"version": 1, "save": SAVE, "resurrections": "3",
                     "guard_tripped": False},
                    {"version": 1, "save": SAVE, "resurrections": 1,
                     "guard_tripped": "yes"},
                    {"version": 1, "save": SAVE, "resurrections": -1,
                     "guard_tripped": False},
                    {"version": 1, "save": SAVE, "resurrections": True,
                     "guard_tripped": False}):
            with self.subTest(bad=bad):
                self._path().write_text(json.dumps(bad))
                loaded, error = fr.ResurrectionState.load(
                    self._path(), SAVE)
                self.assertIsNotNone(error)
                self.assertEqual(loaded.resurrections, 0)

    def test_other_save_starts_fresh_and_reports(self):
        self._path().write_text(json.dumps(
            {"version": 1, "save": "other-save", "resurrections": 3,
             "guard_tripped": True}))
        loaded, error = fr.ResurrectionState.load(self._path(), SAVE)
        self.assertIsNotNone(error)
        self.assertFalse(loaded.guard_tripped)


class TestFindUnhandled(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_finds_only_game_over_after_id(self):
        db = _make_journal(self.tmp, [
            ("daemon_started", "up"),
            ("game_over", "fall one"),
            ("dialog_dismissed", "x"),
            ("game_over", "fall two"),
        ])
        events = fr.find_unhandled_game_over_events(db, 0)
        self.assertEqual([e["id"] for e in events], [2, 4])
        self.assertEqual(events[0]["detail"], "fall one")
        self.assertEqual(fr.find_unhandled_game_over_events(db, 2),
                         [events[1]])
        self.assertEqual(fr.find_unhandled_game_over_events(db, 4), [])

    def test_missing_db_is_empty_not_error(self):
        self.assertEqual(fr.find_unhandled_game_over_events(
            self.tmp / "no-such.db", 0), [])
        self.assertIsNone(fr.max_game_over_id(self.tmp / "no-such.db"))

    def test_max_game_over_id(self):
        db = _make_journal(self.tmp, [("game_over", "a"),
                                      ("game_over", "b")])
        self.assertEqual(fr.max_game_over_id(db), 2)
        self.assertIsNone(fr.max_game_over_id(_make_journal(
            self.tmp, [])))

    def test_bad_after_id_table(self):
        db = _make_journal(self.tmp, [])
        for bad in (None, "3", True, -1, 1.5):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    fr.find_unhandled_game_over_events(db, bad)

    def test_malformed_row_raises(self):
        db = self.tmp / "journal.db"
        conn = sqlite3.connect(str(db))
        conn.executescript(_JOURNAL_SCHEMA)
        # `at` stored as non-numeric text (hand-edited / corrupt
        # DB; REAL affinity leaves non-numeric text as TEXT).
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)", ("soon", 1000, "game_over", "fall"))
        conn.commit()
        conn.close()
        with self.assertRaises(ValueError):
            fr.find_unhandled_game_over_events(db, 0)


class TestDecide(unittest.TestCase):
    def test_first_three_falls_restart(self):
        state = fr.ResurrectionState(save=SAVE)
        # Falls more than an hour apart: outside the H7 rate
        # window, so each restarts (rapid successive falls
        # escalate instead — see TestEscalation).
        for n in (1, 2, 3):
            action, kind, detail, state = fr.decide(
                state, n, 1700.0 + n * 4000)
            self.assertEqual(action, "restart")
            self.assertEqual(kind, fr.JOURNAL_RESURRECTED)
            self.assertIn(f"{n}/{fr.MAX_RESURRECTIONS}", detail)
            self.assertEqual(state.resurrections, n)
            # last_handled does NOT advance on decide: only a
            # successful restart+recovery advances it.
            self.assertIsNone(state.last_handled_event_id)
            self.assertEqual(state.pending_event_id, n)

    def test_fourth_fall_trips_guard(self):
        state = fr.ResurrectionState(save=SAVE, resurrections=3)
        action, kind, detail, new = fr.decide(state, 9, 1800.0)
        self.assertEqual(action, "guard_trip")
        self.assertEqual(kind, fr.JOURNAL_GUARD)
        self.assertIn("fort_resurrection_guard", detail)
        self.assertIn("fort_watch.py reset", detail)
        self.assertIn(str(fr.MAX_RESURRECTIONS), detail)
        self.assertTrue(new.guard_tripped)
        self.assertEqual(new.guard_tripped_at, 1800.0)
        self.assertEqual(new.last_handled_event_id, 9)
        self.assertEqual(new.resurrections, 3)

    def test_guarded_state_skips_without_relogging(self):
        state = fr.ResurrectionState(save=SAVE, resurrections=3,
                                     guard_tripped=True,
                                     guard_tripped_at=1800.0)
        action, kind, detail, new = fr.decide(state, 10, 1900.0)
        self.assertEqual(action, "skip_guarded")
        self.assertIsNone(kind)
        self.assertIsNone(detail)
        self.assertEqual(new.resurrections, 3)
        self.assertEqual(new.last_handled_event_id, 10)

    def test_decide_is_pure(self):
        state = fr.ResurrectionState(save=SAVE)
        fr.decide(state, 1, 1700.0)
        self.assertEqual(state.resurrections, 0)

    def test_retry_of_pending_event_does_not_count_again(self):
        # A failed restart for event 3 was counted once; the
        # retry after the backoff must not cost a second
        # resurrection, and must not trip the guard at the max.
        state = fr.ResurrectionState(
            save=SAVE, resurrections=3, pending_event_id=3,
            last_restart_attempt_at=1700.0)
        action, kind, detail, new = fr.decide(state, 3, 3600.0)
        self.assertEqual(action, "restart")
        self.assertEqual(new.resurrections, 3)
        self.assertIn("(retry)", detail)
        self.assertFalse(new.guard_tripped)

    def test_bad_event_id(self):
        with self.assertRaises(ValueError):
            fr.decide(fr.ResurrectionState(save=SAVE), "1", 1700.0)


class TestEscalation(unittest.TestCase):
    """H7: two falls inside the rate window stop restores."""

    def _prior(self, at, signature="crash:prior", kind="crash"):
        return ({"at": at, "signature": signature, "kind": kind},)

    def test_second_resurrection_within_hour_escalates(self):
        # A crash-restore 45 min ago, then a game_over fall:
        # two resurrections within an hour -> stop.
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1,
            fall_history=self._prior(1700.0))
        action, kind, detail, new = fr.decide(state, 2, 1700.0 + 2700)
        self.assertEqual(action, "escalate")
        self.assertEqual(kind, fr.JOURNAL_ESCALATION)
        self.assertIn("fort_crash_loop", detail)
        self.assertIn("fort_watch.py reset", detail)
        self.assertTrue(new.escalation_tripped)
        self.assertEqual(new.escalated_at, 1700.0 + 2700)
        self.assertEqual(new.resurrections, 1)
        self.assertEqual(new.last_handled_event_id, 2)

    def test_resurrection_after_hour_restarts(self):
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1,
            fall_history=self._prior(1700.0))
        action, kind, _, new = fr.decide(state, 2, 1700.0 + 3601)
        self.assertEqual(action, "restart")
        self.assertEqual(kind, fr.JOURNAL_RESURRECTED)
        self.assertEqual(new.resurrections, 2)
        # The 3601s-old entry was pruned on record (outside the
        # longest window); only the new fall is kept.
        self.assertEqual(len(new.fall_history), 1)
        self.assertEqual(new.fall_history[0]["kind"], "game_over")

    def test_resurrection_at_hour_boundary_escalates(self):
        # The window is inclusive: exactly an hour still counts.
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1,
            fall_history=self._prior(1700.0))
        action, _, _, _ = fr.decide(state, 2, 1700.0 + 3600)
        self.assertEqual(action, "escalate")

    def test_escalated_state_skips_without_relogging(self):
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1, escalation_tripped=True,
            escalated_at=1700.0)
        action, kind, detail, new = fr.decide(state, 2, 1800.0)
        self.assertEqual((action, kind, detail),
                         ("skip_escalated", None, None))
        self.assertEqual(new.resurrections, 1)
        self.assertEqual(new.last_handled_event_id, 2)

    def test_retry_after_escalation_does_not_restart(self):
        # A pending retry for an already-counted fall must not
        # restore once the escalation has tripped: the fort
        # stays down.
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1, pending_event_id=1,
            last_restart_attempt_at=1700.0,
            escalation_tripped=True, escalated_at=1750.0)
        action, _, _, new = fr.decide(state, 1, 3600.0)
        self.assertEqual(action, "skip_escalated")
        self.assertEqual(new.resurrections, 1)

    def test_reset_clears_escalation_and_history(self):
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1, escalation_tripped=True,
            escalated_at=1700.0,
            fall_history=self._prior(1700.0))
        new = fr.reset_state(state)
        self.assertFalse(new.escalation_tripped)
        self.assertIsNone(new.escalated_at)
        self.assertEqual(new.fall_history, ())
        # A fall after the reset restores again.
        action, _, _, new = fr.decide(new, 2, 1800.0)
        self.assertEqual(action, "restart")

    def test_restart_records_fall_history(self):
        state = fr.ResurrectionState(save=SAVE)
        _, _, _, new = fr.decide(state, 1, 1700.0)
        self.assertEqual(new.fall_history, (
            {"at": 1700.0, "signature": "game_over:1",
             "kind": "game_over"},))
        # A retry does not record a second entry.
        _, _, _, new = fr.decide(new, 1, 1800.0)
        self.assertEqual(len(new.fall_history), 1)

    def test_history_pruned_on_record(self):
        # An entry older than the longest window can never fire
        # either rule, so recording a new fall drops it.
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1,
            fall_history=self._prior(1700.0))
        _, _, _, new = fr.decide(state, 2, 1700.0 + 7200)
        self.assertEqual(len(new.fall_history), 1)
        self.assertEqual(new.fall_history[0]["kind"], "game_over")

    def test_old_state_file_without_h7_fields_loads(self):
        # A v1 state file written before H7 has no fall_history
        # or escalation fields: it must load cleanly (the live
        # S2 state file is such a file — upgrading must not wipe
        # its N=3 count).
        td = tempfile.TemporaryDirectory()
        try:
            tmp = Path(td.name)
            fr.state_path(tmp, SAVE).write_text(json.dumps(
                {"version": 1, "save": SAVE, "resurrections": 2,
                 "guard_tripped": False}))
            loaded, error = fr.ResurrectionState.load(
                fr.state_path(tmp, SAVE), SAVE)
            self.assertIsNone(error)
            self.assertEqual(loaded.resurrections, 2)
            self.assertEqual(loaded.fall_history, ())
            self.assertFalse(loaded.escalation_tripped)
            self.assertIsNone(loaded.escalated_at)
        finally:
            td.cleanup()

    def test_malformed_history_tolerated(self):
        # Missing/odd timestamps and signatures in the stored
        # history are dropped, never raised — a watcher crash
        # is the worst place for a new crash.
        td = tempfile.TemporaryDirectory()
        try:
            tmp = Path(td.name)
            fr.state_path(tmp, SAVE).write_text(json.dumps(
                {"version": 1, "save": SAVE, "resurrections": 1,
                 "guard_tripped": False,
                 "fall_history": [
                     {"at": 1700000000.0, "signature": "crash:good",
                      "kind": "crash"},
                     {"at": "soon", "signature": "crash:bad-at",
                      "kind": "crash"},
                     {"at": 1700000000.0, "signature": "",
                      "kind": "crash"},
                     {"at": 1700000000.0, "signature": 123,
                      "kind": "crash"},
                     {"at": 1700000000.0,
                      "signature": "crash:bad-kind", "kind": "weird"},
                     "not-a-dict",
                     {"at": True, "signature": "crash:bool",
                      "kind": "crash"},
                     {"at": float("nan"),
                      "signature": "crash:nan", "kind": "crash"},
                     {"signature": "crash:no-at", "kind": "crash"},
                 ]}))
            loaded, error = fr.ResurrectionState.load(
                fr.state_path(tmp, SAVE), SAVE)
            self.assertIsNone(error)
            self.assertEqual(loaded.fall_history, (
                {"at": 1700000000.0, "signature": "crash:good",
                 "kind": "crash"},))
            # The surviving entry still counts: a new fall 10
            # min later escalates.
            action, _, _, _ = fr.decide(loaded, 2, 1700000600.0)
            self.assertEqual(action, "escalate")
            # A non-list history is empty, not an error.
            fr.state_path(tmp, SAVE).write_text(json.dumps(
                {"version": 1, "save": SAVE, "resurrections": 0,
                 "guard_tripped": False,
                 "fall_history": "crash:good"}))
            loaded, error = fr.ResurrectionState.load(
                fr.state_path(tmp, SAVE), SAVE)
            self.assertIsNone(error)
            self.assertEqual(loaded.fall_history, ())
        finally:
            td.cleanup()

    def test_escalation_check_bad_kind_raises(self):
        state = fr.ResurrectionState(save=SAVE)
        with self.assertRaises(ValueError):
            fr.escalation_check(state, "crash:x", "weird", 1700.0)

    def test_escalation_check_tolerates_odd_entries(self):
        # Defence in depth: entries that slipped past the load
        # filter (e.g. built in-memory) are skipped, not raised.
        state = fr.ResurrectionState(
            save=SAVE, fall_history=(
                {"at": "soon", "signature": "crash:x",
                 "kind": "crash"},
                {"at": 1700.0, "signature": "crash:x",
                 "kind": "crash"},
                None,
                {"at": 1700.0, "signature": "crash:y",
                 "kind": "crash"},
            ))
        self.assertIsNone(fr.escalation_check(
            state, "crash:z", "crash", 1700.0 + 3600))
        # The good entries do fire inside the window.
        self.assertIsNotNone(fr.escalation_check(
            state, "crash:z", "crash", 1700.0 + 600))


class TestResetState(unittest.TestCase):
    def test_reset_clears_count_and_guard_but_keeps_handled(self):
        state = fr.ResurrectionState(
            save=SAVE, resurrections=3, last_handled_event_id=9,
            guard_tripped=True, guard_tripped_at=1800.0,
            pending_event_id=9, last_restart_attempt_at=1800.0)
        new = fr.reset_state(state)
        self.assertEqual(new.resurrections, 0)
        self.assertFalse(new.guard_tripped)
        self.assertIsNone(new.guard_tripped_at)
        self.assertIsNone(new.pending_event_id)
        self.assertEqual(new.last_handled_event_id, 9)


class TestAppendJournal(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_appends_and_reads_back(self):
        db = _make_journal(self.tmp, [("game_over", "fall")])
        row_id = fr.append_journal_event(db, fr.JOURNAL_RESURRECTED,
                                         "resurrecting")
        self.assertIsNotNone(row_id)
        conn = sqlite3.connect(str(db))
        kind, detail = conn.execute(
            "SELECT kind, detail FROM daemon_events WHERE id = ?",
            (row_id,)).fetchone()
        conn.close()
        self.assertEqual(kind, fr.JOURNAL_RESURRECTED)
        self.assertEqual(detail, "resurrecting")

    def test_missing_db_returns_none(self):
        self.assertIsNone(fr.append_journal_event(
            self.tmp / "no-such.db", fr.JOURNAL_GUARD, "x"))

    def test_bad_kind_raises(self):
        db = _make_journal(self.tmp, [])
        for bad in ("", None, 123):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    fr.append_journal_event(db, bad, "x")


class TestStatusPredicates(unittest.TestCase):
    def test_is_fort_loaded_table(self):
        cases = [
            ({"population": 7}, True),
            ({"population": 1}, True),
            ({"population": 0}, False),
            ({"population": -1}, False),
            ({"population": "7"}, False),
            ({"population": True}, False),
            ({}, False),
            (None, False),
            ("population 7", False),
            ({"population": 7.0}, False),
        ]
        for status, want in cases:
            with self.subTest(status=status):
                self.assertEqual(fr.is_fort_loaded(status), want)

    def test_daemon_resumed_table(self):
        cases = [
            ({"loop_paused": False}, True),
            ({"loop_paused": True}, False),
            ({}, False),
            ({"loop_paused": "false"}, False),
            ({"loop_paused": 0}, False),
            (None, False),
        ]
        for control, want in cases:
            with self.subTest(control=control):
                self.assertEqual(fr.daemon_resumed(control), want)

    def test_should_skip_poll(self):
        with tempfile.TemporaryDirectory() as td:
            req = Path(td) / "reload-request"
            self.assertFalse(fr.should_skip_poll(req))
            req.write_text("x")
            self.assertTrue(fr.should_skip_poll(req))


class _TestHandler(http.server.BaseHTTPRequestHandler):
    """Serves canned bodies per path for the HTTP helper tests."""
    bodies = {}

    def _serve(self):
        body = self.bodies.get(self.path, (404, b""))
        status, raw = body
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._serve()

    def do_POST(self):
        self._serve()

    def log_message(self, *args):
        pass


class TestHttpJson(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), _TestHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def test_good_json(self):
        _TestHandler.bodies["/ok"] = (
            200, json.dumps({"population": 7}).encode())
        status, body = fr.http_get_json(self._url("/ok"))
        self.assertEqual((status, body), (200, {"population": 7}))

    def test_malformed_json_raises(self):
        _TestHandler.bodies["/bad"] = (200, b"{not json")
        with self.assertRaises(ValueError):
            fr.http_get_json(self._url("/bad"))

    def test_non_object_json_raises(self):
        _TestHandler.bodies["/list"] = (200, b"[1, 2]")
        with self.assertRaises(ValueError):
            fr.http_get_json(self._url("/list"))

    def test_error_status_returns_body(self):
        _TestHandler.bodies["/err"] = (
            503, json.dumps({"error": "down"}).encode())
        status, body = fr.http_get_json(self._url("/err"))
        self.assertEqual((status, body), (503, {"error": "down"}))

    def test_error_status_empty_body_returns_none(self):
        _TestHandler.bodies["/empty-err"] = (503, b"")
        status, body = fr.http_get_json(self._url("/empty-err"))
        self.assertEqual((status, body), (503, None))

    def test_post(self):
        _TestHandler.bodies["/resume"] = (
            200, json.dumps({"ok": True}).encode())
        status, body = fr.http_post_json(self._url("/resume"),
                                         token="sekret")
        self.assertEqual((status, body), (200, {"ok": True}))


class TestHandleEvent(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _journal_kinds(self, db):
        conn = sqlite3.connect(str(db))
        rows = conn.execute(
            "SELECT kind FROM daemon_events ORDER BY id").fetchall()
        conn.close()
        return [r[0] for r in rows]

    def test_successful_resurrection(self):
        db = _make_journal(self.tmp, [("game_over", "fall")])
        get, post = _healthy_http()
        calls = []
        ctx = _ctx(self.tmp, db, http_get=get, http_post=post,
                   restarter=lambda unit: calls.append(unit) or True)
        state = fr.ResurrectionState(save=SAVE)
        new = fw.handle_event(ctx, state, {"id": 1, "detail": "fall"})
        # DF first, then the daemon explicitly: restarting
        # df-main stops the daemon via Requires= and does not
        # bring it back (VG-10b; live again 2026-12-11).
        self.assertEqual(calls, [fr.DEFAULT_DF_UNIT,
                                 fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(new.resurrections, 1)
        self.assertEqual(new.last_handled_event_id, 1)
        self.assertIsNone(new.pending_event_id)
        self.assertIn(fr.JOURNAL_RESURRECTED, self._journal_kinds(db))

    def test_restart_failure_keeps_pending_and_counts(self):
        db = _make_journal(self.tmp, [("game_over", "fall")])
        ctx = _ctx(self.tmp, db, restarter=lambda unit: False)
        state = fr.ResurrectionState(save=SAVE)
        new = fw.handle_event(ctx, state, {"id": 1, "detail": "fall"})
        # Counted (a restart was spent) but NOT advanced past: the
        # next poll retries after the backoff.
        self.assertEqual(new.resurrections, 1)
        self.assertIsNone(new.last_handled_event_id)
        self.assertEqual(new.pending_event_id, 1)
        self.assertIn(fr.JOURNAL_FAILED, self._journal_kinds(db))

    def test_recovery_failure_keeps_pending(self):
        db = _make_journal(self.tmp, [("game_over", "fall")])
        # Health never reports DF reachable: recovery times out
        # (deadline reached at once — the fake clock never moves,
        # so _wait_for exits immediately).
        ctx = _ctx(self.tmp, db,
                   http_get=lambda *a, **k: (200, {"df_reachable": False}),
                   http_post=lambda *a, **k: (404, None))
        state = fr.ResurrectionState(save=SAVE)
        new = fw.handle_event(ctx, state, {"id": 1, "detail": "fall"})
        self.assertEqual(new.resurrections, 1)
        self.assertIsNone(new.last_handled_event_id)
        self.assertEqual(new.pending_event_id, 1)
        self.assertIn(fr.JOURNAL_FAILED, self._journal_kinds(db))

    def test_guard_trip_never_calls_restarter(self):
        db = _make_journal(self.tmp, [("game_over", "fall")])
        calls = []
        ctx = _ctx(self.tmp, db,
                   restarter=lambda unit: calls.append(unit) or True)
        state = fr.ResurrectionState(save=SAVE, resurrections=3)
        new = fw.handle_event(ctx, state, {"id": 9, "detail": "fall"})
        self.assertEqual(calls, [])
        self.assertTrue(new.guard_tripped)
        self.assertEqual(new.last_handled_event_id, 9)
        self.assertIn(fr.JOURNAL_GUARD, self._journal_kinds(db))

    def test_escalation_never_calls_restarter(self):
        db = _make_journal(self.tmp, [("game_over", "fall")])
        calls = []
        ctx = _ctx(self.tmp, db,
                   restarter=lambda unit: calls.append(unit) or True)
        # A crash-restore 10 min ago, then this game_over fall:
        # two resurrections within an hour -> stop, loud log.
        state = fr.ResurrectionState(
            save=SAVE, resurrections=1,
            fall_history=({"at": 1700000000.0,
                           "signature": "crash:prior",
                           "kind": "crash"},))
        new = fw.handle_event(ctx, state, {"id": 9, "detail": "fall"})
        self.assertEqual(calls, [])
        self.assertTrue(new.escalation_tripped)
        self.assertEqual(new.resurrections, 1)
        self.assertEqual(new.last_handled_event_id, 9)
        self.assertIn(fr.JOURNAL_ESCALATION, self._journal_kinds(db))

    def test_resume_failure_is_recovery_failure(self):
        db = _make_journal(self.tmp, [("game_over", "fall")])

        def _get(url, token=None, timeout=10):
            if url.endswith("/v1/health"):
                return 200, {"df_reachable": True}
            if url.endswith("/v1/status"):
                return 200, {"population": 7}
            if url.endswith("/v1/control/daemon"):
                return 200, {"loop_paused": True}
            return 404, None

        ctx = _ctx(self.tmp, db, http_get=_get,
                   http_post=lambda *a, **k: (500, None))
        state = fr.ResurrectionState(save=SAVE)
        new = fw.handle_event(ctx, state, {"id": 1, "detail": "fall"})
        self.assertIsNone(new.last_handled_event_id)
        self.assertEqual(new.pending_event_id, 1)
        self.assertIn(fr.JOURNAL_FAILED, self._journal_kinds(db))


class TestPollOnce(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_first_run_fresh_fall_resurrects(self):
        # No state file and no live evidence after the fall:
        # the fall is still the fort's latest chapter, so a
        # first-start watcher resurrects it (2026-12-11: blanket
        # first-run baselining is gone; only stale falls seed
        # the watermark — see TestStaleGameOver). The earlier of
        # two falls is stale by the later fall itself.
        db = _make_journal(self.tmp, [("game_over", "old fall"),
                                      ("game_over", "newer fall")])
        get, post = _healthy_http()
        calls = []
        ctx = _ctx(self.tmp, db, http_get=get, http_post=post,
                   restarter=lambda unit: calls.append(unit) or True)
        state = fw.poll_once(ctx)
        self.assertEqual(calls, [fr.DEFAULT_DF_UNIT,
                                 fw.DEFAULT_DAEMON_UNIT])
        self.assertEqual(state.last_handled_event_id, 2)
        self.assertEqual(state.resurrections, 1)
        # Second poll sees nothing new.
        state = fw.poll_once(ctx)
        self.assertEqual(len(calls), 2)

    def test_corrupt_state_baselines_without_restarting(self):
        db = _make_journal(self.tmp, [("game_over", "old fall")])
        calls = []
        ctx = _ctx(self.tmp, db,
                   restarter=lambda unit: calls.append(unit) or True)
        fr.state_path(self.tmp, SAVE).write_text("{corrupt")
        state = fw.poll_once(ctx)
        self.assertEqual(calls, [])
        self.assertEqual(state.last_handled_event_id, 1)
        self.assertEqual(state.resurrections, 0)

    def test_new_fall_after_handled_watermark_resurrects(self):
        db = _make_journal(self.tmp, [("game_over", "old fall")])
        get, post = _healthy_http()
        ctx = _ctx(self.tmp, db, http_get=get, http_post=post)
        fr.ResurrectionState(save=SAVE, last_handled_event_id=1
                             ).save_to(fr.state_path(self.tmp, SAVE))
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)",
            (1700000001.0, 2000, "game_over", "new fall"))
        conn.commit()
        conn.close()
        state = fw.poll_once(ctx)
        self.assertEqual(state.resurrections, 1)
        self.assertEqual(state.last_handled_event_id, 2)

    def test_second_fall_within_hour_escalates(self):
        db = _make_journal(self.tmp, [("game_over", "old fall")])
        get, post = _healthy_http()
        calls = []
        ctx = _ctx(self.tmp, db, http_get=get, http_post=post,
                   restarter=lambda unit: calls.append(unit) or True)
        fr.ResurrectionState(save=SAVE, last_handled_event_id=1
                             ).save_to(fr.state_path(self.tmp, SAVE))
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)",
            (1700000001.0, 2000, "game_over", "new fall"))
        conn.commit()
        conn.close()
        state = fw.poll_once(ctx)
        self.assertEqual(len(calls), 2)  # DF + daemon, once
        self.assertEqual(state.resurrections, 1)
        # A second fall 45 min later: two resurrections within
        # an hour -> no second restart, escalation tripped.
        ctx._clock[0] += 45 * 60
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)",
            (1700002701.0, 3000, "game_over", "second fall"))
        conn.commit()
        conn.close()
        state = fw.poll_once(ctx)
        self.assertEqual(len(calls), 2)  # DF + daemon, once
        self.assertEqual(state.resurrections, 1)
        self.assertTrue(state.escalation_tripped)
        conn = sqlite3.connect(str(db))
        kinds = [r[0] for r in conn.execute(
            "SELECT kind FROM daemon_events ORDER BY id").fetchall()]
        conn.close()
        self.assertIn(fr.JOURNAL_ESCALATION, kinds)
        # A third fall while escalated: still no restart, and
        # no second escalation journal event.
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)",
            (1700002801.0, 4000, "game_over", "third fall"))
        conn.commit()
        conn.close()
        state = fw.poll_once(ctx)
        self.assertEqual(len(calls), 2)  # DF + daemon, once
        conn = sqlite3.connect(str(db))
        kinds = [r[0] for r in conn.execute(
            "SELECT kind FROM daemon_events ORDER BY id").fetchall()]
        conn.close()
        self.assertEqual(kinds.count(fr.JOURNAL_ESCALATION), 1)

    def test_second_fall_after_hour_restarts(self):
        db = _make_journal(self.tmp, [("game_over", "old fall")])
        get, post = _healthy_http()
        calls = []
        ctx = _ctx(self.tmp, db, http_get=get, http_post=post,
                   restarter=lambda unit: calls.append(unit) or True)
        fr.ResurrectionState(save=SAVE, last_handled_event_id=1
                             ).save_to(fr.state_path(self.tmp, SAVE))
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)",
            (1700000001.0, 2000, "game_over", "new fall"))
        conn.commit()
        conn.close()
        state = fw.poll_once(ctx)
        self.assertEqual(len(calls), 2)  # DF + daemon
        # A second fall 61 min later is outside the window.
        ctx._clock[0] += 61 * 60
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)",
            (1700003661.0, 3000, "game_over", "second fall"))
        conn.commit()
        conn.close()
        state = fw.poll_once(ctx)
        self.assertEqual(len(calls), 4)  # DF + daemon, twice
        self.assertEqual(state.resurrections, 2)
        self.assertFalse(state.escalation_tripped)

    def test_backoff_skips_recent_failed_restart(self):
        db = _make_journal(self.tmp, [("game_over", "fall")])
        calls = []
        ctx = _ctx(self.tmp, db,
                   restarter=lambda unit: calls.append(unit) or False)
        # Seed a state as if a restart for event 1 just failed.
        st = fr.ResurrectionState(save=SAVE, resurrections=1,
                                  pending_event_id=1,
                                  last_restart_attempt_at=1700000000.0)
        st.save_to(fr.state_path(self.tmp, SAVE))
        state = fw.poll_once(ctx)
        self.assertEqual(calls, [])  # backed off, no new restart
        self.assertEqual(state.pending_event_id, 1)
        # After the backoff elapses the same event retries.
        ctx._clock[0] += fr.RETRY_BACKOFF_S + 1
        state = fw.poll_once(ctx)
        self.assertEqual(len(calls), 1)

    def test_reload_request_skips_poll(self):
        db = _make_journal(self.tmp, [("game_over", "fall")])
        req = self.tmp / "reload-request"
        req.write_text("python scripts/reload_fort.py region2 --exact")
        calls = []
        ctx = _ctx(self.tmp, db, reload_request=req,
                   restarter=lambda unit: calls.append(unit) or True)
        # Pre-seed state so this is not a first-run baseline.
        fr.ResurrectionState(save=SAVE,
                             last_handled_event_id=0).save_to(
                                 fr.state_path(self.tmp, SAVE))
        state = fw.poll_once(ctx)
        self.assertEqual(calls, [])
        self.assertEqual(state.resurrections, 0)


class TestResetAndStatusCommands(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_reset_command(self):
        db = _make_journal(self.tmp, [("game_over", "fall")])
        st = fr.ResurrectionState(save=SAVE, resurrections=3,
                                  last_handled_event_id=1,
                                  guard_tripped=True,
                                  guard_tripped_at=1700000000.0)
        st.save_to(fr.state_path(self.tmp, SAVE))
        ctx = _ctx(self.tmp, db)
        self.assertEqual(fw.cmd_reset(ctx), 0)
        loaded, _ = fr.ResurrectionState.load(
            fr.state_path(self.tmp, SAVE), SAVE)
        self.assertEqual(loaded.resurrections, 0)
        self.assertFalse(loaded.guard_tripped)
        self.assertEqual(loaded.last_handled_event_id, 1)
        conn = sqlite3.connect(str(db))
        kinds = [r[0] for r in conn.execute(
            "SELECT kind FROM daemon_events ORDER BY id").fetchall()]
        conn.close()
        self.assertIn(fr.JOURNAL_RESET, kinds)

    def test_status_command_reports_state(self):
        db = _make_journal(self.tmp, [("game_over", "fall")])
        ctx = _ctx(self.tmp, db)
        self.assertEqual(fw.cmd_status(ctx), 0)

    def test_systemd_unit_execstart_parses(self):
        # LP-19 live catch (2026-11-29): the shipped unit ran
        # `fort_watch.py run --save ...`, which argparse rejects
        # (--save is a global option, it must precede the
        # subcommand) — the watcher crash-looped with exit 2
        # until a coordinator caught it live. The unit's
        # ExecStart args must parse under the real parser.
        # The unit targets the live S2 fort on the VM (2026-12-03
        # repoint): system unit, VM repo paths, port 8766, state
        # dir df-agent-harness-scratch-s2 — NOT the retired
        # region2 main fort and NOT the S1 user unit on Mikey's
        # machine it replaced.
        unit = (Path(__file__).resolve().parent.parent
                / "systemd" / "urist-fort-watch.service")
        execstart = None
        for line in unit.read_text().splitlines():
            if line.startswith("ExecStart="):
                execstart = line[len("ExecStart="):]
        self.assertIsNotNone(execstart)
        args = execstart.split()[2:]  # drop interpreter + script
        parsed = fw.build_parser().parse_args(args)
        self.assertEqual(parsed.command, "run")
        # No --save pin (2026-12-14): the lineage anchor
        # derives from the live-save pointer; the old pin
        # named the retired region7 base while the live
        # lineage was region6.
        self.assertIsNone(parsed.save)
        self.assertFalse(parsed.user)
        self.assertEqual(parsed.df_unit,
                         "urist-df-main.service")
        self.assertEqual(parsed.daemon_unit,
                         "urist-daemon.service")
        self.assertEqual(parsed.base_url, "http://127.0.0.1:8766")
        self.assertEqual(parsed.df_dir,
                         "/home/hatch/workspace/df-agent-harness"
                         "/third_party/df_47_05")
        self.assertEqual(
            parsed.save_dir,
            "/home/hatch/workspace/df-agent-harness"
            "/third_party/df_47_05/data/save")
        self.assertEqual(
            parsed.state_dir,
            "/home/hatch/.config/df-agent-harness-scratch-s2")
        self.assertEqual(
            parsed.reload_request,
            "/home/hatch/.config/df-agent-harness-scratch-s2"
            "/reload-request")

    def test_run_before_save_is_rejected(self):
        # The order the old unit used: argparse puts --save
        # after the subcommand, where it is unrecognised.
        with self.assertRaises(SystemExit):
            fw.build_parser().parse_args(
                ["run", "--save", SAVE])


if __name__ == "__main__":
    unittest.main()
