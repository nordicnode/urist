"""Offline tests for the events-journal-parked-poller fix.

Two parts, both in the collection/journaling path:

1. The advance-clock hook: a driver run advances the game only
   through POST /v1/control/advance-clock, so the handler runs one
   poller pass after the re-pause — the drain + paused collect +
   diff that journals what the slice moved. The poller is parked
   during driver runs and the driver never runs a planner tick,
   so without this hook the journal stays at its daemon-start
   baseline for the whole run (year-tier pilot: 31 rows, all
   baseline tick 101323, over 8+ days of play).
2. The drain-start offset: a saved offset is meaningless without
   the log file it belongs to (the pilot daemon saved offset 0
   against a nonexistent watcher file; the restart daemon resumed
   from 0 against the real file and replayed 49,980 records from
   other forts into the journal — 31,858 of them inside a 336-day
   run's tick window, including 2 `invasion` + 3 `hostile_spawn`
   from other forts). A fresh state dir now starts the drain at
   the log's current end; a reused state dir keeps the M7 replay.
   The saved offset is bound to the file by (dev, ino) AND a
   SHA-256 of the bytes before the offset — identity alone is not
   enough, since inode numbers are reused after unlink (CI
   2026-12-06: the replaced file reused the inode and the stale
   offset 307 was trusted).

Fixtures are live-observed shapes: the watcher records use the
year-tier pilot's journal rows (job_completed / unit_death /
report with year 125 and 306 ticks), and the offset file uses
the real {"offset": N} shape.
"""

import hashlib
import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import events as ev  # noqa: E402
from dfagent_harness.events import WatcherDrainer  # noqa: E402

LOG_LINES = (
    '{"kind": "JOB_COMPLETED", "worker_id": 15201, "job_id": 31,'
    ' "tick": 59590, "year": 306, "job_type": "GatherPlants",'
    ' "pos": [92, 79, 42]}\n'
    '{"kind": "UNIT_DEATH", "unit_id": 15222, "tick": 67625,'
    ' "year": 306}\n'
    '{"kind": "REPORT", "text": "a dwarf has died", "tick": 67625,'
    ' "year": 306, "time": 1234, "index": 5}\n'
)


def _identity(path):
    st = Path(path).stat()
    return st.st_dev, st.st_ino


class TestSavedDrainOffsetForLog(unittest.TestCase):
    def _write_offset(self, path, offset, bound_to=None,
                      dev=None, ino=None):
        record = {"offset": offset}
        if bound_to is not None:
            d, i = _identity(bound_to)
            record["log_dev"] = d
            record["log_ino"] = i
        if dev is not None:
            record["log_dev"] = dev
        if ino is not None:
            record["log_ino"] = ino
        Path(path).write_text(json.dumps(record), encoding="utf-8")

    def test_unbound_old_format_is_trusted(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            self._write_offset(off, 42)
            self.assertEqual(
                ev.saved_drain_offset_for_log(off, log), 42)

    def test_bound_matching_file_resumes(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            self._write_offset(off, 42, bound_to=log)
            self.assertEqual(
                ev.saved_drain_offset_for_log(off, log), 42)

    def test_bound_other_file_is_no_saved_offset(self):
        # The pilot replay: an offset saved against one file must
        # never resume into another file's history.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log_a = tmp / "a.jsonl"
            log_a.write_text(LOG_LINES, encoding="utf-8")
            log_b = tmp / "b.jsonl"
            log_b.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            self._write_offset(off, 0, bound_to=log_a)
            self.assertIsNone(
                ev.saved_drain_offset_for_log(off, log_b))

    def test_malformed_identity_is_unbound_trusted(self):
        # A non-int dev/ino, or only one present, is an unbound
        # offset (old/corrupt writer), never a mismatch.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            self._write_offset(off, 7, dev="x", ino=3)
            self.assertEqual(
                ev.saved_drain_offset_for_log(off, log), 7)
            self._write_offset(off, 8, dev=1)
            self.assertEqual(
                ev.saved_drain_offset_for_log(off, log), 8)

    def test_missing_corrupt_non_int_is_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            missing = tmp / "missing.json"
            self.assertIsNone(
                ev.saved_drain_offset_for_log(missing, log))
            corrupt = tmp / "corrupt.json"
            corrupt.write_text("{not json", encoding="utf-8")
            self.assertIsNone(
                ev.saved_drain_offset_for_log(corrupt, log))
            wrong = tmp / "wrong.json"
            wrong.write_text('{"offset": "abc"}', encoding="utf-8")
            self.assertIsNone(
                ev.saved_drain_offset_for_log(wrong, log))

    def test_bound_offset_missing_log_is_none(self):
        # The offset cannot be verified against a file that is not
        # there; the caller starts at 0 (a missing log drains
        # nothing either way).
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            self._write_offset(off, 42, bound_to=log)
            self.assertIsNone(
                ev.saved_drain_offset_for_log(
                    off, tmp / "gone.jsonl"))


class TestDrainStartOffset(unittest.TestCase):
    def _write_offset(self, path, offset, bound_to=None):
        record = {"offset": offset}
        if bound_to is not None:
            d, i = _identity(bound_to)
            record["log_dev"] = d
            record["log_ino"] = i
        Path(path).write_text(json.dumps(record), encoding="utf-8")

    def test_saved_offset_resumes_even_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            self._write_offset(off, 0, bound_to=log)
            journal = tmp / "events.jsonl"
            journal.write_text("{}\n", encoding="utf-8")
            self.assertEqual(
                ev.drain_start_offset(log, off, journal), 0)

    def test_fresh_state_dir_starts_at_eof(self):
        # The year-run setup: fresh state dir, copied DF install
        # whose watcher log holds other forts' history. Starting
        # at EOF journals only what this fort appends.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            journal = tmp / "events.jsonl"
            self.assertEqual(
                ev.drain_start_offset(log, off, journal),
                len(LOG_LINES.encode()))
            # A missing journal file is the same as an empty one.
            self.assertEqual(
                ev.drain_start_offset(
                    log, off, tmp / "nope.jsonl"),
                len(LOG_LINES.encode()))

    def test_reused_state_dir_replays_from_zero(self):
        # The M7 offset-lost recovery: journal history exists, so
        # the first drain replays (and the seed goes unseeded).
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            journal = tmp / "events.jsonl"
            journal.write_text(
                '{"type": "daemon_started"}\n', encoding="utf-8")
            self.assertEqual(
                ev.drain_start_offset(log, off, journal), 0)

    def test_bound_mismatch_fresh_dir_starts_at_eof(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log_a = tmp / "a.jsonl"
            log_a.write_text(LOG_LINES, encoding="utf-8")
            log_b = tmp / "b.jsonl"
            log_b.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            self._write_offset(off, 0, bound_to=log_a)
            journal = tmp / "events.jsonl"
            self.assertEqual(
                ev.drain_start_offset(log_b, off, journal),
                len(LOG_LINES.encode()))

    def test_missing_log_starts_at_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            off = tmp / "drain-offset.json"
            journal = tmp / "events.jsonl"
            self.assertEqual(
                ev.drain_start_offset(
                    tmp / "gone.jsonl", off, journal), 0)


class TestDrainReplayExpected(unittest.TestCase):
    def test_saved_offset_never_replays(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            off.write_text('{"offset": 0}', encoding="utf-8")
            journal = tmp / "events.jsonl"
            journal.write_text("{}\n", encoding="utf-8")
            self.assertFalse(
                ev.drain_replay_expected(off, log, journal))

    def test_no_offset_with_journal_replays(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            journal = tmp / "events.jsonl"
            journal.write_text("{}\n", encoding="utf-8")
            self.assertTrue(
                ev.drain_replay_expected(off, log, journal))

    def test_no_offset_fresh_dir_does_not_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            journal = tmp / "events.jsonl"
            self.assertFalse(
                ev.drain_replay_expected(off, log, journal))


class TestDrainerInitialOffset(unittest.TestCase):
    def test_fresh_start_skips_pre_existing_rows(self):
        # A fresh daemon run against a copied install's watcher
        # log: pre-existing rows are other forts' history and must
        # never be journaled; rows appended after start are.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            d = WatcherDrainer(
                log, offset_path=off,
                initial_offset=len(LOG_LINES.encode()))
            self.assertEqual(d.drain(), [])
            with open(log, "a", encoding="utf-8") as fh:
                fh.write('{"kind": "REPORT", "text": "new",'
                         ' "tick": 101400, "year": 125,'
                         ' "time": 99, "index": 6}\n')
            found = d.drain()
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["type"], "report")
            self.assertEqual(
                found[0]["data"]["text"], "new")

    def test_saved_offset_beats_initial_offset(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            off.write_text('{"offset": 0}', encoding="utf-8")
            d = WatcherDrainer(
                log, offset_path=off,
                initial_offset=len(LOG_LINES.encode()))
            self.assertEqual(d.offset, 0)
            self.assertEqual(len(d.drain()), 3)

    def test_save_binds_identity_and_resume_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            d1 = WatcherDrainer(log, offset_path=off)
            self.assertEqual(len(d1.drain()), 3)
            record = json.loads(off.read_text())
            self.assertEqual(record["offset"], d1.offset)
            d, i = _identity(log)
            self.assertEqual(
                (record["log_dev"], record["log_ino"]), (d, i))
            d2 = WatcherDrainer(log, offset_path=off)
            self.assertEqual(d2.offset, d1.offset)
            self.assertEqual(d2.drain(), [])

    def test_replaced_log_file_does_not_resume(self):
        # A fresh DF copy at the same path: ANOTHER FORT's history,
        # so the content differs from the old file's — the old
        # offset belongs to the old file and must not resume into
        # the new one. (The previous version of this test replaced
        # the file with byte-identical content; no content check
        # can distinguish that from the same file — the bytes
        # before the offset are identical, so the hash matches and
        # resuming is correct — and identity alone is broken by
        # inode reuse after unlink, which CI proved (307 != 0).
        # A real fresh copy always differs in content, so the
        # test uses differing content, which the hash rejects on
        # every filesystem.)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            d1 = WatcherDrainer(log, offset_path=off)
            self.assertEqual(len(d1.drain()), 3)
            log.unlink()
            log.write_text(
                "".join((
                    '{"kind": "REPORT", "text": "other fort",'
                    ' "tick": 1, "year": 306, "time": 1,'
                    ' "index": 1}\n'
                    '{"kind": "REPORT", "text": "other fort 2",'
                    ' "tick": 2, "year": 306, "time": 2,'
                    ' "index": 2}\n'
                    '{"kind": "REPORT", "text": "other fort 3",'
                    ' "tick": 3, "year": 306, "time": 3,'
                    ' "index": 3}\n')),
                encoding="utf-8")
            d2 = WatcherDrainer(log, offset_path=off)
            self.assertEqual(d2.offset, 0)
            self.assertEqual(len(d2.drain()), 3)

    def test_bound_identity_without_tail_hash_is_trusted(self):
        # Live-compat: the live daemon's offset file was written
        # by the pre-hash code (bound dev/ino, no tail_hash) — it
        # must still resume. Only a record that CARRIES a hash
        # is verified against it.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            d, i = _identity(log)
            size = len("".join(LOG_LINES).encode())
            off.write_text(
                json.dumps({"offset": size,
                            "log_dev": d, "log_ino": i}),
                encoding="utf-8")
            self.assertEqual(
                ev.saved_drain_offset_for_log(off, log), size)
            d2 = WatcherDrainer(log, offset_path=off)
            self.assertEqual(d2.offset, size)
            self.assertEqual(d2.drain(), [])

    def test_replaced_log_different_content_does_not_resume(self):
        # Same replacement as above but with different content:
        # the old offset must never resume into another file's
        # history, whatever the filesystem does with the inode.
        # Passes on every filesystem — an identity mismatch
        # rejects, and inode reuse is caught by the tail hash.
        # (The replacement must differ in the bytes BEFORE the
        # offset: lines appended after an identical prefix are
        # an append, not a replacement, and resuming past them
        # is correct.)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            d1 = WatcherDrainer(log, offset_path=off)
            self.assertEqual(len(d1.drain()), 3)
            log.unlink()
            log.write_text(
                "".join((
                    '{"kind": "REPORT", "text": "other fort",'
                    ' "tick": 1, "year": 306, "time": 1,'
                    ' "index": 1}\n'
                    '{"kind": "REPORT", "text": "other fort 2",'
                    ' "tick": 2, "year": 306, "time": 2,'
                    ' "index": 2}\n'
                    '{"kind": "REPORT", "text": "other fort 3",'
                    ' "tick": 3, "year": 306, "time": 3,'
                    ' "index": 3}\n'
                    '{"kind": "REPORT", "text": "other fort 4",'
                    ' "tick": 4, "year": 306, "time": 4,'
                    ' "index": 4}\n'
                    '{"kind": "REPORT", "text": "other fort 5",'
                    ' "tick": 5, "year": 306, "time": 5,'
                    ' "index": 5}\n')),
                encoding="utf-8")
            d2 = WatcherDrainer(log, offset_path=off)
            self.assertEqual(d2.offset, 0)
            self.assertEqual(len(d2.drain()), 5)

    def test_bound_offset_with_wrong_tail_hash_is_rejected(self):
        # CI 2026-12-06: unlink + recreate reused the inode, so
        # identity matched and the stale offset 307 was trusted
        # (AssertionError: 307 != 0). The tail hash is the real
        # check: a record whose hash does not match the file's
        # bytes before the offset is no saved offset, even when
        # (dev, ino) match.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            d1 = WatcherDrainer(log, offset_path=off)
            self.assertEqual(len(d1.drain()), 3)
            record = json.loads(off.read_text())
            self.assertIn("tail_hash", record)
            record["tail_hash"] = "0" * 64
            off.write_text(json.dumps(record), encoding="utf-8")
            self.assertIsNone(
                ev.saved_drain_offset_for_log(off, log))
            d2 = WatcherDrainer(log, offset_path=off)
            self.assertEqual(d2.offset, 0)
            self.assertEqual(len(d2.drain()), 3)

    def test_appended_log_still_resumes(self):
        # Normal growth must NOT invalidate the offset: records
        # appended after the save leave the bytes before the
        # offset untouched, so the tail hash still matches and
        # the drainer resumes instead of replaying.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            d1 = WatcherDrainer(log, offset_path=off)
            self.assertEqual(len(d1.drain()), 3)
            with open(log, "a", encoding="utf-8") as fh:
                fh.write('{"kind": "REPORT", "text": "new",'
                         ' "tick": 101400, "year": 125,'
                         ' "time": 99, "index": 6}\n')
            d2 = WatcherDrainer(log, offset_path=off)
            self.assertEqual(d2.offset, d1.offset)
            found = d2.drain()
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["data"]["text"], "new")

    def test_save_writes_tail_hash(self):
        # The saved record carries the SHA-256 of the bytes
        # before the offset, so a later restart can verify the
        # file is the same history.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "dfh-events.jsonl"
            log.write_text(LOG_LINES, encoding="utf-8")
            off = tmp / "drain-offset.json"
            d1 = WatcherDrainer(log, offset_path=off)
            self.assertEqual(len(d1.drain()), 3)
            record = json.loads(off.read_text())
            expect = hashlib.sha256(
                "".join(LOG_LINES).encode()).hexdigest()
            self.assertEqual(record["tail_hash"], expect)


class _RecordingPoller:
    def __init__(self, fail=False):
        self.calls = 0
        self.fail = fail

    def poll_once(self, force=False):
        self.calls += 1
        if self.fail:
            raise RuntimeError("poller exploded")


class _FakeDaemon:
    def __init__(self, poller):
        self.poller = poller


class _FakeCtx:
    def __init__(self, daemon):
        self.daemon = daemon


class TestSampleEventsAfterAdvance(unittest.TestCase):
    def test_calls_poller_once(self):
        from dfagent_harness.server import routes_events
        poller = _RecordingPoller()
        routes_events._sample_events_after_advance(
            _FakeCtx(_FakeDaemon(poller)))
        self.assertEqual(poller.calls, 1)

    def test_no_daemon_is_noop(self):
        from dfagent_harness.server import routes_events
        routes_events._sample_events_after_advance(_FakeCtx(None))
        routes_events._sample_events_after_advance(_FakeCtx(
            _FakeDaemon(None)))

    def test_poller_failure_is_swallowed(self):
        # The journal is advisory: a failing sample never fails
        # the advance.
        from dfagent_harness.server import routes_events
        poller = _RecordingPoller(fail=True)
        routes_events._sample_events_after_advance(
            _FakeCtx(_FakeDaemon(poller)))
        self.assertEqual(poller.calls, 1)


class _FakeHandler:
    """Minimal BaseHTTPRequestHandler stand-in for _json/_error."""

    def __init__(self):
        self.status = None
        self.wfile = io.BytesIO()
        self.headers = {}

    def send_response(self, status):
        self.status = status

    def send_header(self, key, value):
        pass

    def end_headers(self):
        pass

    def body(self):
        return json.loads(self.wfile.getvalue() or b"{}")


class TestAdvanceClockSamplesEvents(unittest.TestCase):
    def _ctx(self, poller):
        from dfagent_harness.server.context import ServerContext
        from dfagent_harness.events import EventBus
        return ServerContext(
            bus=EventBus(), client=object(), poller=None,
            daemon=_FakeDaemon(poller), token="<redacted>",
            rpc_lock=threading.RLock(), started=0.0,
            allow_raw_actions=False)

    def test_advance_clock_runs_poller_sample(self):
        from dfagent_harness.server import routes_events
        poller = _RecordingPoller()
        ctx = self._ctx(poller)
        handler = _FakeHandler()
        ticks = [101323, 101500]
        with mock.patch.object(
                routes_events, "set_paused"), \
            mock.patch(
                "dfagent_harness.read_safety.paused_read",
                side_effect=lambda c, fn: {
                    "status": {"year_tick": ticks.pop(0)}}):
            routes_events.advance_clock(
                ctx, handler, {}, "/v1/control/advance-clock",
                {"sleep_s": 0.25})
        self.assertEqual(handler.status, 200)
        payload = handler.body()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["tick_before"], 101323)
        self.assertEqual(payload["tick_after"], 101500)
        self.assertEqual(payload["advanced"], 177)
        self.assertEqual(poller.calls, 1)

    def test_advance_clock_without_daemon_still_advances(self):
        from dfagent_harness.server import routes_events
        ctx = self._ctx(None)
        ctx.daemon = None
        handler = _FakeHandler()
        ticks = [101323, 101400]
        with mock.patch.object(
                routes_events, "set_paused"), \
            mock.patch(
                "dfagent_harness.read_safety.paused_read",
                side_effect=lambda c, fn: {
                    "status": {"year_tick": ticks.pop(0)}}):
            routes_events.advance_clock(
                ctx, handler, {}, "/v1/control/advance-clock",
                {"sleep_s": 0.25})
        self.assertEqual(handler.status, 200)
        self.assertTrue(handler.body()["ok"])

    def test_bad_sleep_never_samples(self):
        # A 400 returns before the advance runs, so the poller
        # must not be sampled either.
        from dfagent_harness.server import routes_events
        poller = _RecordingPoller()
        ctx = self._ctx(poller)
        handler = _FakeHandler()
        routes_events.advance_clock(
            ctx, handler, {}, "/v1/control/advance-clock",
            {"sleep_s": "not-a-number"})
        self.assertEqual(handler.status, 400)
        self.assertEqual(poller.calls, 0)


if __name__ == "__main__":
    unittest.main()
