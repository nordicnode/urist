"""Tests for the HAL diary writer (hal-diary-writer).

Offline only: the routes run against a local test server with
fake Store/Journal stand-ins (the diary-feed fakes, extended
with the two tick accessors the pending computation needs),
and the worker CLI is exercised through its argument parser —
no test here ever touches FreeInference or Free Pi, and no
test touches the live daemon or the live fort. The
malformed-input tables follow the repo's malformed-input rule
(400, never a crash). Live verification (a worker-written
entry on a scratch fort, a deliberately broken entry GAPping,
a thin-feed day GAPping) is in proof/hal-diary-writer/PROOF.md.
"""

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import diary  # noqa: E402
from dfagent_harness.daemon import DaemonConfig  # noqa: E402
from dfagent_harness.events import EventBus  # noqa: E402
from dfagent_harness.server import create_server  # noqa: E402

TOKEN = "hal-diary-test-token"

#: Year 125, Granite 1: the absolute day start of the test fort's
#: first day. The _olons samples (two full samples for one
#: brewer, calm then stressed + thirsty) live at these ticks.
YEAR = 125
DAY0 = YEAR * 403200 + 100800
GOOD = ("Olon Medtobalod spent the day at the still, his hands "
        "shaking a little more with each hour that passed "
        "without a drink. The barrels stood empty and his thirst "
        "gnawed at him, and by evening he was snapping at the "
        "others for no reason at all. I watched him from the "
        "doorway and said nothing. There is nothing to say when "
        "a dwarf is thirsty and the fort has nothing to give.")
#: The same day, but the numbers are wrong: no dwarf was wounded
#: (the feed's day-scoped wound total is 0), so a day claim of
#: two wounded must fail the validator.
BROKEN = ("Two dwarves were wounded today, and Olon Medtobalod "
          "spent the day at the still, his hands shaking a little "
          "more with each hour that passed without a drink. The "
          "barrels stood empty and his thirst gnawed at him.")


class FakeStore:
    """Minimal Store stand-in: trends + deaths + unit history,
    plus the two tick accessors the pending computation reads."""

    def __init__(self):
        self._trends = {}
        self._deaths = []
        self._units = {}

    def add_trend(self, metric, tick, value):
        self._trends.setdefault(metric, []).append((tick, value))

    def trend_samples(self, metric):
        return sorted(self._trends.get(metric, []))

    def latest_sample_tick(self):
        ticks = [t for pts in self._trends.values() for t, _ in pts]
        return max(ticks) if ticks else None

    def earliest_unit_tick(self):
        ticks = [s["tick"] for rows in self._units.values()
                 for s in rows]
        return min(ticks) if ticks else None

    def add_death(self, tick, unit_id, cause):
        self._deaths.append({"tick": tick, "unit_id": unit_id,
                             "cause": cause, "history_ref": ""})

    def deaths(self):
        return list(self._deaths)

    def add_unit(self, uid, tick, **fields):
        sample = {"tick": tick, "unit_id": uid}
        sample.update(fields)
        self._units.setdefault(uid, []).append(sample)

    def unit_ids(self):
        return sorted(self._units)

    def unit_history(self, uid, limit=None):
        rows = sorted(self._units.get(uid, []),
                      key=lambda s: s["tick"])
        return list(rows[-limit:] if limit else rows)


class FakeJournal:
    """Minimal Journal stand-in: decisions + daemon events."""

    def __init__(self):
        self._decisions = []
        self._events = []

    def add_decision(self, tick, decision, reason="", action="",
                     domain="needs", ok=None, result=None):
        self._decisions.append({"tick": tick, "decision": decision,
                                "reason": reason, "action": action,
                                "domain": domain, "ok": ok,
                                "result": result})

    def add_event(self, tick, kind, detail=""):
        self._events.append({"tick": tick, "kind": kind,
                             "detail": detail})

    def recent_decisions(self, limit=100):
        return list(reversed(self._decisions[-limit:]))

    def recent_events(self, limit=100):
        return list(reversed(self._events[-limit:]))

    def log_event(self, kind, detail="", tick=None, year=None):
        self._events.append({"tick": tick, "kind": kind,
                             "detail": detail})
        return len(self._events)

    def kinds(self, kind):
        return [e for e in self._events if e["kind"] == kind]


def _olons_store(day_start=DAY0, next_day_sample=True):
    """One brewer, calm in the morning, stressed and thirsty by
    the day's end — the diary-feed _olons fixture, moved to
    year-125 absolute ticks. A trend sample at the next day's
    start (when next_day_sample) puts 'now' inside the next
    day, so the first day is ended and pending."""
    store = FakeStore()
    store.add_unit(101, day_start, name="Olon Medtobalod",
                   profession="Brewer", mood=-1, mood_name="none",
                   stress_level=40000, stress_category=3,
                   needs=[], wounds=[], job="Brewer",
                   relations=[])
    store.add_unit(101, day_start + 1199, name="Olon Medtobalod",
                   profession="Brewer", mood=-1, mood_name="none",
                   stress_level=85000, stress_category=1,
                   needs=[{"need": "Drink", "focus": -30,
                           "level": 25}],
                   wounds=[], job="Brewer", relations=[])
    store.add_trend("drink", day_start, 38)
    store.add_trend("drink", day_start + 1199, 35)
    if next_day_sample:
        store.add_trend("drink", day_start + 1200, 35)
    return store


class _FakeDaemon:
    """The server context's daemon, stubbed to what the HAL
    diary routes read: config, store, journal, state dir,
    watch log, repo dir, save dir."""

    def __init__(self, store, journal, state_dir,
                 diary_writer="external"):
        self.config = DaemonConfig(diary_writer=diary_writer)
        self.store = store
        self.journal = journal
        self.state_dir = Path(state_dir)
        self.watch_log = None
        self.repo_dir = Path(state_dir)
        self._vg36c_save_dir = ""


def _serve(bus, **kw):
    server = create_server(bus, host="127.0.0.1", port=0, **kw)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


def _get(port, path, token=TOKEN, headers=None):
    req_headers = dict(headers or {})
    if token:
        req_headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post(port, path, body, token=TOKEN, raw=None):
    data = raw if raw is not None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=data,
        headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestParseDiaryDate(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(diary.parse_diary_date("125-04-01"),
                         (125, 100800, 125 * 403200 + 100800))
        self.assertEqual(diary.parse_diary_date("338-01-11"),
                         (338, 12000, 338 * 403200 + 12000))

    def test_malformed_table(self):
        bad = ["", "125", "125-04", "125-04-01-02", "125/04/01",
               "125-13-01", "125-00-01", "125-04-00", "125-04-29",
               "0-04-01", "-1-04-01", "abc-04-01", "125-04-xx",
               None, 1250401, ["125-04-01"]]
        for date in bad:
            with self.subTest(date=date):
                with self.assertRaises(ValueError):
                    diary.parse_diary_date(date)


class TestHalBodyValidation(unittest.TestCase):
    def test_valid_entry_body_normalises(self):
        date, text = diary.validate_hal_entry_body(
            {"date": "125-4-1", "body": "  " + GOOD + "  "})
        self.assertEqual(date, "125-04-01")
        self.assertEqual(text, "  " + GOOD + "  ")

    def test_entry_malformed_table(self):
        bad = [
            ("not a dict", "must be a JSON object"),
            ({"body": GOOD}, "bad diary entry date"),
            ({"date": "125-13-01", "body": GOOD},
             "bad diary entry date"),
            ({"date": "125-04-29", "body": GOOD},
             "bad diary entry date"),
            ({"date": 125, "body": GOOD}, "bad diary entry date"),
            ({"date": "125-04-01"}, "bad diary entry body"),
            ({"date": "125-04-01", "body": ""},
             "bad diary entry body"),
            ({"date": "125-04-01", "body": "   "},
             "bad diary entry body"),
            ({"date": "125-04-01", "body": 42},
             "bad diary entry body"),
        ]
        for body, fragment in bad:
            with self.subTest(body=body):
                with self.assertRaises(ValueError) as ctx:
                    diary.validate_hal_entry_body(body)
                self.assertIn(fragment, str(ctx.exception))

    def test_valid_gap_body(self):
        date, reason = diary.validate_hal_gap_body(
            {"date": "125-04-01",
             "reason": "feed too thin: no fresh per-dwarf record"})
        self.assertEqual(date, "125-04-01")
        self.assertIn("feed too thin", reason)

    def test_gap_malformed_table(self):
        bad = [
            ("not a dict", "must be a JSON object"),
            ({"reason": "x"}, "bad diary gap date"),
            ({"date": "125-04-01"}, "bad diary gap reason"),
            ({"date": "125-04-01", "reason": ""},
             "bad diary gap reason"),
            ({"date": "125-04-01", "reason": 42},
             "bad diary gap reason"),
        ]
        for body, fragment in bad:
            with self.subTest(body=body):
                with self.assertRaises(ValueError) as ctx:
                    diary.validate_hal_gap_body(body)
                self.assertIn(fragment, str(ctx.exception))

    def test_gap_reason_capped(self):
        _date, reason = diary.validate_hal_gap_body(
            {"date": "125-04-01", "reason": "x" * 500})
        self.assertEqual(len(reason), 200)


class TestGapAndRealEntries(unittest.TestCase):
    def _diary_with(self, tmp, entries):
        md = Path(tmp) / "diary.md"
        text = "# Diary of Erushtathtat\n\n"
        for date, words, body in entries:
            text += f"## {date} — {words}\n\n{body}\n\n"
        md.write_text(text)
        return Path(tmp)

    def test_gap_body_detection(self):
        self.assertTrue(diary.is_gap_body(
            "GAP — no diary entry for this day: the feed held "
            "nothing true to write from."))
        self.assertTrue(diary.is_gap_body(
            "\nGAP — no diary entry for this day: x.\n"))
        self.assertFalse(diary.is_gap_body(
            "Olon Medtobalod spent the day at the still."))
        self.assertFalse(diary.is_gap_body(""))
        self.assertFalse(diary.is_gap_body(None))

    def test_real_vs_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = self._diary_with(tmp, [
                ("125-04-01", "1st of Granite, 125",
                 "Olon Medtobalod spent the day at the still."),
                ("125-04-02", "2nd of Granite, 125",
                 "GAP — no diary entry for this day: feed too thin."),
            ])
            self.assertTrue(diary.has_real_entry(state, "125-04-01"))
            self.assertFalse(diary.has_real_entry(state, "125-04-02"))
            self.assertTrue(diary.has_gap_marker(state, "125-04-02"))
            self.assertFalse(diary.has_gap_marker(state, "125-04-01"))
            self.assertFalse(diary.has_real_entry(state, "125-04-03"))
            self.assertEqual(diary.last_real_entry_date(state),
                             "125-04-01")

    def test_no_diary_is_no_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            self.assertFalse(diary.has_real_entry(state, "125-04-01"))
            self.assertIsNone(diary.last_real_entry_date(state))


class TestPendingDays(unittest.TestCase):
    def test_one_ended_day_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = _olons_store()
            pending = diary.pending_diary_days(
                store, Path(tmp), store.latest_sample_tick())
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["date"], "125-04-01")
            self.assertEqual(pending[0]["day_start_tick"], 100800)
            self.assertEqual(pending[0]["year"], 125)
            self.assertFalse(pending[0]["has_gap_marker"])

    def test_no_samples_is_nothing_owed(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = FakeStore()
            self.assertEqual(diary.pending_diary_days(
                store, Path(tmp), None), [])
            self.assertEqual(diary.pending_diary_days(
                store, Path(tmp), store.latest_sample_tick()), [])

    def test_current_day_is_not_pending(self):
        # 'now' inside the first day itself: nothing has ended.
        with tempfile.TemporaryDirectory() as tmp:
            store = _olons_store(next_day_sample=False)
            pending = diary.pending_diary_days(
                store, Path(tmp), store.latest_sample_tick())
            self.assertEqual(pending, [])

    def test_last_real_entry_bounds_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            md = state / "diary.md"
            md.write_text(
                "# Diary of Erushtathtat\n\n"
                "## 125-04-01 — 1st of Granite, 125\n\n"
                "Olon Medtobalod spent the day at the still.\n")
            # Samples on 04-01 and 04-03; now inside 04-04.
            store = _olons_store()
            store.add_trend("drink", DAY0 + 2 * 1200, 35)
            store.add_trend("drink", DAY0 + 3 * 1200, 35)
            pending = diary.pending_diary_days(
                store, state, store.latest_sample_tick())
            # 04-01 is written; 04-02 and 04-03 are owed (the
            # 04-03 trend sample puts 'now' in 04-04).
            self.assertEqual([d["date"] for d in pending],
                             ["125-04-02", "125-04-03"])

    def test_gap_day_stays_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            md = state / "diary.md"
            md.write_text(
                "# Diary of Erushtathtat\n\n"
                "## 125-04-01 — 1st of Granite, 125\n\n"
                "GAP — no diary entry for this day: feed too thin. "
                "The feed held nothing true to write from, so "
                "nothing was invented.\n")
            store = _olons_store()
            pending = diary.pending_diary_days(
                store, state, store.latest_sample_tick())
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["date"], "125-04-01")
            self.assertTrue(pending[0]["has_gap_marker"])

    def test_days_before_first_sample_are_not_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            md = state / "diary.md"
            md.write_text(
                "# Diary of Erushtathtat\n\n"
                "## 125-03-28 — 28th of Obsidian, 125\n\n"
                "Olon Medtobalod spent the day at the still.\n")
            # First sample is 04-01; the 03-29..03-31 gap between
            # the last real entry and the first sample has no
            # feed data and is not owed.
            store = _olons_store()
            pending = diary.pending_diary_days(
                store, state, store.latest_sample_tick())
            self.assertEqual([d["date"] for d in pending],
                             ["125-04-01"])


class TestStoreValidatedEntry(unittest.TestCase):
    def test_good_entry_stores_with_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            feed = diary.build_diary_feed(
                _olons_store(), FakeJournal(), 100800,
                "Erushtathtat", 125, state_dir=state)
            path = diary.store_validated_entry(state, feed, GOOD)
            text = path.read_text()
            self.assertIn("Olon Medtobalod", text)
            self.assertIn("## 125-04-01", text)
            self.assertIn("Drink: 38 -> 35", text)

    def test_broken_entry_raises_and_stores_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            feed = diary.build_diary_feed(
                _olons_store(), FakeJournal(), 100800,
                "Erushtathtat", 125, state_dir=state)
            with self.assertRaises(ValueError) as ctx:
                diary.store_validated_entry(state, feed, BROKEN)
            self.assertIn("wounded", str(ctx.exception))
            self.assertFalse((state / "diary.md").exists())


class TestDaemonConfigDiaryWriter(unittest.TestCase):
    def test_from_dict_external(self):
        cfg = DaemonConfig.from_dict({"diary_writer": "external"})
        self.assertEqual(cfg.diary_writer, "external")
        self.assertEqual(cfg.diary_enabled, True)

    def test_default_is_llm(self):
        self.assertEqual(DaemonConfig().diary_writer, "llm")

    def test_invalid_diary_writer_raises(self):
        with self.assertRaises(ValueError):
            DaemonConfig(diary_writer="bogus")


class TestHalDiaryRoutes(unittest.TestCase):
    def _daemon(self, store=None, journal=None, tmp=None,
                diary_writer="external"):
        store = store if store is not None else _olons_store()
        journal = journal if journal is not None else FakeJournal()
        return _FakeDaemon(store, journal, tmp,
                           diary_writer=diary_writer)

    def test_pending_lists_the_owed_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            server, port = _serve(
                bus, daemon=self._daemon(tmp=tmp), token=TOKEN)
            try:
                status, body = _get(port, "/v1/diary/pending")
                self.assertEqual(status, 200)
                self.assertEqual(body["current_date"], "125-04-02")
                self.assertIsNone(body["last_real_entry"])
                self.assertEqual(
                    [d["date"] for d in body["pending"]],
                    ["125-04-01"])
                self.assertEqual(body["count"], 1)
            finally:
                server.shutdown()
                server.server_close()

    def test_pending_needs_no_external_mode(self):
        # Pending is a read: the coordinator may read it while
        # the daemon owns the diary too.
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            server, port = _serve(
                bus, daemon=self._daemon(tmp=tmp, diary_writer="llm"),
                token=TOKEN)
            try:
                status, _body = _get(port, "/v1/diary/pending")
                self.assertEqual(status, 200)
            finally:
                server.shutdown()
                server.server_close()

    def test_feed_serves_the_model_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            server, port = _serve(
                bus, daemon=self._daemon(tmp=tmp), token=TOKEN)
            try:
                status, body = _get(port, "/v1/diary/feed")
                self.assertEqual(status, 200)
                self.assertEqual(body["date"], "125-04-01")
                self.assertTrue(body["writable"])
                self.assertEqual(body["gap_reason"], "")
                messages = body["messages"]
                self.assertEqual(len(messages), 2)
                self.assertEqual(messages[0]["role"], "system")
                self.assertEqual(messages[1]["role"], "user")
                self.assertIn("Olon Medtobalod",
                              messages[1]["content"])
                # The served prompt is the same prompt the
                # DeepSeek writer would have been given.
                store = _olons_store()
                feed = diary.build_diary_feed(
                    store, FakeJournal(), 100800, "", 125,
                    state_dir=Path(tmp))
                self.assertEqual(messages, diary.diary_prompt(feed))
            finally:
                server.shutdown()
                server.server_close()

    def test_feed_explicit_date_and_no_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            server, port = _serve(
                bus, daemon=self._daemon(tmp=tmp), token=TOKEN)
            try:
                status, body = _get(
                    port, "/v1/diary/feed?date=125-04-01")
                self.assertEqual(status, 200)
                self.assertEqual(body["date"], "125-04-01")
                # After the entry lands, no day is pending: the
                # dateless feed says so instead of erroring.
                status, body = _post(port, "/v1/diary/entry",
                                     {"date": "125-04-01",
                                      "body": GOOD})
                self.assertEqual(status, 200)
                status, body = _get(port, "/v1/diary/feed")
                self.assertEqual(status, 200)
                self.assertIsNone(body["date"])
                self.assertEqual(body["pending"], [])
            finally:
                server.shutdown()
                server.server_close()

    def test_post_requires_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            server, port = _serve(
                bus, daemon=self._daemon(tmp=tmp), token=TOKEN)
            try:
                status, _body = _post(
                    port, "/v1/diary/entry",
                    {"date": "125-04-01", "body": GOOD}, token=None)
                self.assertEqual(status, 401)
                status, _body = _post(
                    port, "/v1/diary/entry",
                    {"date": "125-04-01", "body": GOOD},
                    token="wrong")
                self.assertEqual(status, 401)
            finally:
                server.shutdown()
                server.server_close()

    def test_entry_lands_validated_with_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            daemon = self._daemon(tmp=tmp)
            server, port = _serve(bus, daemon=daemon, token=TOKEN)
            try:
                status, body = _post(port, "/v1/diary/entry",
                                     {"date": "125-04-01",
                                      "body": GOOD})
                self.assertEqual(status, 200, body)
                self.assertTrue(body["ok"])
                self.assertEqual(body["date"], "125-04-01")
                text = (Path(tmp) / "diary.md").read_text()
                self.assertIn("Olon Medtobalod", text)
                self.assertIn("## 125-04-01", text)
                self.assertIn("Drink: 38 -> 35", text)
                # The daemon journaled the HAL write.
                self.assertEqual(
                    len(daemon.journal.kinds("diary_entry")), 1)
                # A stored entry leaves no rejection row behind.
                self.assertEqual(
                    [e for e in daemon.journal.kinds("diary_error")
                     if "rejected" in e["detail"]], [])
                # The day is no longer pending.
                status, body = _get(port, "/v1/diary/pending")
                self.assertEqual(body["pending"], [])
            finally:
                server.shutdown()
                server.server_close()

    def test_broken_entry_gaps_instead_of_landing(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            daemon = self._daemon(tmp=tmp)
            server, port = _serve(bus, daemon=daemon, token=TOKEN)
            try:
                status, body = _post(port, "/v1/diary/entry",
                                     {"date": "125-04-01",
                                      "body": BROKEN})
                self.assertEqual(status, 422, body)
                self.assertEqual(
                    body["error"]["code"], "DIARY_ENTRY_REJECTED")
                self.assertTrue(body["error"]["detail"]["gap"])
                self.assertIn("wounded",
                              body["error"]["message"])
                text = (Path(tmp) / "diary.md").read_text()
                self.assertIn("## 125-04-01", text)
                self.assertIn("GAP — no diary entry for this day",
                              text)
                self.assertNotIn("Two dwarves were wounded", text)
                # The rejected text is retained in the journal, not
                # only returned to the poster: without this row the
                # entry could never be investigated (the marker
                # keeps only the first line).
                rejected = [e["detail"] for e in daemon.journal.kinds(
                    "diary_error") if "rejected" in e["detail"]]
                self.assertEqual(len(rejected), 1)
                self.assertIn("Two dwarves were wounded", rejected[0])
                # The validator error is carried once, by the
                # note — not duplicated in the log prefix.
                self.assertIn("rejected; Rejected diary entry",
                              rejected[0])
                # The day is still pending (a GAP is not a real
                # entry) and a corrected entry replaces the marker.
                status, body = _get(port, "/v1/diary/pending")
                self.assertEqual(
                    [d["date"] for d in body["pending"]],
                    ["125-04-01"])
                status, body = _post(port, "/v1/diary/entry",
                                     {"date": "125-04-01",
                                      "body": GOOD})
                self.assertEqual(status, 200, body)
                text = (Path(tmp) / "diary.md").read_text()
                self.assertNotIn("GAP —", text)
                self.assertIn("Olon Medtobalod", text)
            finally:
                server.shutdown()
                server.server_close()

    def test_thin_feed_gaps(self):
        # Samples on 04-01 and 04-03 only; 04-02 has no fresh
        # per-dwarf record, no decisions, only trend stocks —
        # the feed is too thin, so the entry GAPs.
        with tempfile.TemporaryDirectory() as tmp:
            store = _olons_store()
            store.add_trend("drink", DAY0 + 2 * 1200, 35)
            store.add_trend("drink", DAY0 + 3 * 1200, 35)
            bus = EventBus()
            daemon = self._daemon(store=store, tmp=tmp)
            server, port = _serve(bus, daemon=daemon, token=TOKEN)
            try:
                status, body = _get(
                    port, "/v1/diary/feed?date=125-04-02")
                self.assertEqual(status, 200)
                self.assertFalse(body["writable"])
                self.assertIn("no fresh per-dwarf record",
                              body["gap_reason"])
                status, body = _post(port, "/v1/diary/entry",
                                     {"date": "125-04-02",
                                      "body": GOOD})
                self.assertEqual(status, 422, body)
                self.assertEqual(body["error"]["code"],
                                 "DIARY_FEED_THIN")
                text = (Path(tmp) / "diary.md").read_text()
                self.assertIn("## 125-04-02", text)
                self.assertIn("GAP — no diary entry for this day",
                              text)
            finally:
                server.shutdown()
                server.server_close()

    def test_gap_route_writes_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            daemon = self._daemon(tmp=tmp)
            server, port = _serve(bus, daemon=daemon, token=TOKEN)
            try:
                status, body = _post(
                    port, "/v1/diary/gap",
                    {"date": "125-04-01",
                     "reason": "feed too thin: no fresh stocks"})
                self.assertEqual(status, 200, body)
                self.assertTrue(body["gap"])
                text = (Path(tmp) / "diary.md").read_text()
                self.assertIn("GAP — no diary entry for this day",
                              text)
                self.assertIn("feed too thin", text)
                # A real entry still replaces the marker.
                status, body = _post(port, "/v1/diary/entry",
                                     {"date": "125-04-01",
                                      "body": GOOD})
                self.assertEqual(status, 200, body)
                text = (Path(tmp) / "diary.md").read_text()
                self.assertNotIn("GAP —", text)
            finally:
                server.shutdown()
                server.server_close()

    def test_real_entry_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            daemon = self._daemon(tmp=tmp)
            server, port = _serve(bus, daemon=daemon, token=TOKEN)
            try:
                status, _body = _post(port, "/v1/diary/entry",
                                      {"date": "125-04-01",
                                       "body": GOOD})
                self.assertEqual(status, 200)
                status, body = _post(port, "/v1/diary/entry",
                                     {"date": "125-04-01",
                                      "body": GOOD})
                self.assertEqual(status, 409)
                self.assertEqual(body["error"]["code"],
                                 "DIARY_ALREADY_WRITTEN")
                status, body = _post(
                    port, "/v1/diary/gap",
                    {"date": "125-04-01", "reason": "x"})
                self.assertEqual(status, 409)
                self.assertEqual(body["error"]["code"],
                                 "DIARY_ALREADY_WRITTEN")
                self.assertIn("Olon Medtobalod",
                              (Path(tmp) / "diary.md").read_text())
            finally:
                server.shutdown()
                server.server_close()

    def test_unended_and_pre_record_days_are_409(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            server, port = _serve(
                bus, daemon=self._daemon(tmp=tmp), token=TOKEN)
            try:
                # 04-02 has not ended (now is inside it).
                status, body = _get(
                    port, "/v1/diary/feed?date=125-04-02")
                self.assertEqual(status, 409)
                self.assertEqual(body["error"]["code"],
                                 "DIARY_DAY_NOT_ENDED")
                # 03-28 predates the first sampled day (04-01).
                status, body = _get(
                    port, "/v1/diary/feed?date=125-03-28")
                self.assertEqual(status, 409)
                self.assertEqual(body["error"]["code"],
                                 "DIARY_DAY_BEFORE_RECORD")
                # A garbage date is a 400, never a crash.
                status, body = _get(
                    port, "/v1/diary/feed?date=125-13-01")
                self.assertEqual(status, 400)
                self.assertEqual(body["error"]["code"],
                                 "BAD_REQUEST")
            finally:
                server.shutdown()
                server.server_close()

    def test_llm_mode_closes_feed_entry_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            server, port = _serve(
                bus, daemon=self._daemon(tmp=tmp, diary_writer="llm"),
                token=TOKEN)
            try:
                for method, path, payload in (
                        ("GET", "/v1/diary/feed", None),
                        ("POST", "/v1/diary/entry",
                         {"date": "125-04-01", "body": GOOD}),
                        ("POST", "/v1/diary/gap",
                         {"date": "125-04-01", "reason": "x"})):
                    if method == "GET":
                        status, body = _get(port, path)
                    else:
                        status, body = _post(port, path, payload)
                    self.assertEqual(status, 409, path)
                    self.assertEqual(
                        body["error"]["code"],
                        "DIARY_WRITER_NOT_EXTERNAL", path)
                # Nothing was written while the daemon owns it.
                self.assertFalse((Path(tmp) / "diary.md").exists())
            finally:
                server.shutdown()
                server.server_close()

    def test_malformed_entry_bodies_are_400(self):
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus()
            server, port = _serve(
                bus, daemon=self._daemon(tmp=tmp), token=TOKEN)
            try:
                for payload in ({"body": GOOD},
                                {"date": "125-13-01", "body": GOOD},
                                {"date": "125-04-01"},
                                {"date": "125-04-01", "body": ""}):
                    status, body = _post(port, "/v1/diary/entry",
                                         payload)
                    self.assertEqual(status, 400, payload)
                    self.assertEqual(body["error"]["code"],
                                     "BAD_REQUEST")
                status, _body = _post(port, "/v1/diary/entry",
                                      None, raw=b"[1, 2]")
                self.assertEqual(status, 400)
            finally:
                server.shutdown()
                server.server_close()


class TestZeroProviderTraffic(unittest.TestCase):
    """The new path imports neither provider module and never
    constructs a provider client: grep the new files. The
    daemon's own diary trigger is gated on diary_writer ==
    'llm' (config test above + the 409 test), so in external
    mode no provider code is reachable from the diary path."""

    def test_new_files_never_mention_providers(self):
        # AST-level, not a prose grep: the docstrings name the
        # providers (to say the path never calls them), so a
        # plain substring check would trip on the warning
        # itself. What must be absent is an import of a provider
        # module and any construction of a provider client.
        import ast

        root = Path(__file__).resolve().parent.parent
        for rel in ("scripts/hal_diary.py",
                    "src/dfagent_harness/server/routes_diary.py"):
            text = (root / rel).read_text()
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn("freeinference",
                                         alias.name.lower(), rel)
                        self.assertNotIn("freepi",
                                         alias.name.lower(), rel)
                elif isinstance(node, ast.ImportFrom):
                    module = (node.module or "").lower()
                    self.assertNotIn("freeinference", module, rel)
                    self.assertNotIn("freepi", module, rel)
            self.assertNotIn("FreeInferenceClient", text, rel)
            self.assertNotIn("FreePiClient", text, rel)

    def test_hal_diary_cli_imports_no_provider(self):
        root = Path(__file__).resolve().parent.parent
        text = (root / "scripts" / "hal_diary.py").read_text()
        imports = [ln for ln in text.splitlines()
                   if ln.startswith(("import ", "from "))]
        joined = "\n".join(imports)
        self.assertNotIn("freeinference", joined)
        self.assertNotIn("freepi", joined)
        self.assertIn("from dfagent_harness.diary import", joined)


if __name__ == "__main__":
    unittest.main()
