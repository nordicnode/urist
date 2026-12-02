"""Unit tests for the decision-log window, steps 2 and 3.

Step 2: Journal thread safety (GLM T2a) + the GET /v1/decisions
read API (route tests live in tests/test_server.py, which owns the
in-process HTTP server). Step 3: render_decisions_html + the
daemon's per-tick refresh. No game needed.
"""

import json
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402
from dfagent_harness.decisions import (  # noqa: E402
    DECISIONS_LIMIT,
    decisions_html_path,
    render_decisions_html,
)
from dfagent_harness.diary import render_html  # noqa: E402
from dfagent_harness.planner import Decision, Journal  # noqa: E402


def _decision(priority=1, domain="needs", text="brew drink now",
              reason="drink 2u", action="queue_job",
              kwargs=None, goal="drink:brew"):
    return Decision(priority, domain, text, reason, action,
                    kwargs if kwargs is not None else {},
                    goal)


def _seed(journal):
    """Five rows across domains, outcomes and ticks; returns their
    ids in insertion order."""
    ids = []
    ids.append(journal.log_decision(
        _decision(1, "needs", "brew drink now", "drink 2u"),
        tick=100, year=125, ok=True, result="queued",
        status="executed", fallback_reason="decider_rule"))
    ids.append(journal.log_decision(
        _decision(2, "needs", "gather plants", "food 10u"),
        tick=200, year=125, ok=None,
        result="deferred: action cap reached (2 per tick)",
        status="deferred", fallback_reason="decider_rule"))
    ids.append(journal.log_decision(
        _decision(1, "threat", "flee", "hostile near", "pause", {},
                  "threat:flee"),
        tick=300, year=125, ok=False, result="failed",
        status="failed", fallback_reason="decider_rule"))
    ids.append(journal.log_decision(
        _decision(3, "production", "build a still",
                  "drink 2u, no still", "build_workshop",
                  {"kind": "Still", "pos": (94, 107, 175)},
                  "drink:still"),
        tick=400, year=125, ok=True, result="built",
        status="executed", fallback_reason="decider_rule"))
    ids.append(journal.log_decision(
        _decision(5, "expansion", "dig entrance", "no entrance",
                  "dig", {"box": [1, 2, 3, 4, 5, 6]}, "dig:entrance"),
        tick=500, year=125, ok=None, result="backoff: dig:entrance "
        "failed 30s ago", status="backoff", fallback_reason="decider_rule"))
    return ids


class TestJournalLocked(unittest.TestCase):
    """GLM T2a: the planner thread writes while HTTP threads read.
    Three writers + three readers hammering one Journal must not
    raise (no "database is locked", no cross-thread use error)
    and must not lose a write."""

    def test_concurrent_read_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            errs: list[BaseException] = []
            barrier = threading.Barrier(6)

            def writer():
                try:
                    barrier.wait(timeout=10)
                    for i in range(30):
                        journal.log_decision(
                            _decision(), tick=1000 + i, year=125,
                            ok=True, status="executed", fallback_reason="decider_rule")
                except BaseException as exc:  # noqa: BLE001
                    errs.append(exc)

            def reader():
                try:
                    barrier.wait(timeout=10)
                    for _ in range(30):
                        journal.decisions_query(limit=10)
                        journal.recent_decisions(limit=5)
                        journal.decision_counts()
                        journal.decision_total()
                        journal.latest_decision_id()
                except BaseException as exc:  # noqa: BLE001
                    errs.append(exc)

            threads = [threading.Thread(target=writer)
                       for _ in range(3)]
            threads += [threading.Thread(target=reader)
                        for _ in range(3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)
            self.assertEqual(errs, [])
            self.assertEqual(journal.decision_total(), 90)
            journal.close()


class TestDecisionsQuery(unittest.TestCase):
    def _journal(self, tmp):
        journal = Journal(Path(tmp) / "j.db")
        self.addCleanup(journal.close)
        return journal

    def test_filters_and_newest_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            ids = _seed(journal)
            rows = journal.decisions_query()
            self.assertEqual([r["id"] for r in rows],
                             list(reversed(ids)))
            rows = journal.decisions_query(domain="needs")
            self.assertEqual([r["id"] for r in rows],
                             [ids[1], ids[0]])
            rows = journal.decisions_query(ok=True)
            self.assertEqual([r["id"] for r in rows],
                             [ids[3], ids[0]])
            rows = journal.decisions_query(ok=False)
            self.assertEqual([r["id"] for r in rows], [ids[2]])
            rows = journal.decisions_query(tick_start=150,
                                           tick_end=450)
            self.assertEqual([r["tick"] for r in rows],
                             [400, 300, 200])
            rows = journal.decisions_query(limit=2)
            self.assertEqual([r["id"] for r in rows],
                             [ids[4], ids[3]])
            rows = journal.decisions_query(limit=2,
                                           before_id=ids[3])
            self.assertEqual([r["id"] for r in rows],
                             [ids[2], ids[1]])
            self.assertEqual(
                journal.decision_count(domain="needs"), 2)
            self.assertEqual(journal.decision_count(ok=True), 2)
            self.assertEqual(journal.decision_total(), 5)
            self.assertEqual(journal.latest_decision_id(), ids[4])

    def test_limit_clamps_to_1000(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            _seed(journal)
            rows = journal.decisions_query(limit=5000)
            self.assertEqual(len(rows), 5)

    def test_empty_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            self.assertEqual(journal.decisions_query(), [])
            self.assertEqual(journal.decision_count(), 0)
            self.assertEqual(journal.decision_total(), 0)
            self.assertIsNone(journal.latest_decision_id())

    def test_malformed_filters_are_value_errors(self):
        # The malformed-input table for decisions_query: every bad
        # value raises ValueError (the route maps it to a 400),
        # never a 500 and never a silently guessed filter.
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            _seed(journal)
            bad = [
                {"domain": "bogus"},
                {"domain": ""},
                {"domain": "NEEDS"},
                {"ok": 1},
                {"ok": "true"},
                {"limit": 0},
                {"limit": -1},
                {"limit": "10"},
                {"limit": True},
                {"tick_start": -1},
                {"tick_end": -5},
                {"tick_start": "100"},
                {"tick_end": 1.5},
                {"tick_start": 300, "tick_end": 100},
                {"before_id": -1},
                {"before_id": "3"},
                {"before_id": True},
            ]
            for kwargs in bad:
                with self.subTest(kwargs=kwargs):
                    with self.assertRaises(ValueError):
                        journal.decisions_query(**kwargs)
                    # decision_count takes no limit / cursor, so
                    # only the filter kwargs apply to it.
                    count_kwargs = {
                        k: v for k, v in kwargs.items()
                        if k not in ("limit", "before_id")}
                    if count_kwargs:
                        with self.assertRaises(ValueError):
                            journal.decision_count(**count_kwargs)


class TestDecisionsRender(unittest.TestCase):
    def _html(self, tmp, seed=True, fort="Testfort"):
        journal = Journal(Path(tmp) / "j.db")
        self.addCleanup(journal.close)
        if seed:
            _seed(journal)
        path = render_decisions_html(
            journal, decisions_html_path(tmp), fort_name=fort)
        return path.read_text(), journal

    def test_rows_present_with_labels_and_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            text, _ = self._html(tmp)
            # Every seeded decision is in the embedded JSON.
            for phrase in ("brew drink now", "gather plants",
                           "build a still", "dig entrance"):
                self.assertIn(phrase, text)
            # Decider label on every live row (design Rule 0):
            # the row's own decider from the journal — "rule"
            # for these seeded rule rows (LLM live play, step 2)
            # — never a label the window invents.
            self.assertIn('"decider": "rule"', text)
            # Statuses + outcomes, including the deferred row.
            self.assertIn("deferred", text)
            self.assertIn("backoff", text)
            # A pass never reads "verified passed".
            self.assertNotIn("verified passed", text)
            self.assertIn("reported ok", text)
            # Freshness stamp + showing line.
            self.assertIn("showing all 5", text)
            self.assertIn("through tick 500", text)
            self.assertIn("generated ", text)
            # Date derived from tick + year (125-01-01 .. 125-01-02
            # are day 1 ticks 0..1199; tick 500 is 125-01-01).
            self.assertIn("125-01-01", text)
            # Link back to the diary reader.
            self.assertIn('href="diary.html"', text)
            # Navigation: day index, domain chips, outcome select,
            # pending toggle, search box, jump-to-latest.
            for token in ('id="index"', 'id="domain-chips"',
                          'id="outcome"', 'id="pending"',
                          'id="search"', 'id="jump-latest"'):
                self.assertIn(token, text)

    def test_empty_reason_reads_no_reason_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            self.addCleanup(journal.close)
            journal.log_decision(
                _decision(reason=""), tick=100, year=125, ok=True,
                status="executed", fallback_reason="decider_rule")
            path = render_decisions_html(
                journal, decisions_html_path(tmp))
            text = path.read_text()
            self.assertIn("no reason given", text)

    def test_pre_step1_row_reads_not_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            self.addCleanup(journal.close)
            journal.log_decision(_decision(), tick=100, year=125,
                                 ok=None, fallback_reason="decider_rule")
            path = render_decisions_html(
                journal, decisions_html_path(tmp))
            text = path.read_text()
            self.assertIn("not recorded", text)
            self.assertIn("outcome unknown", text)

    def test_cap_500_with_showing_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            self.addCleanup(journal.close)
            for i in range(600):
                journal.log_decision(_decision(), tick=i, year=125,
                                     ok=True, status="executed", fallback_reason="decider_rule")
            path = render_decisions_html(
                journal, decisions_html_path(tmp))
            text = path.read_text()
            self.assertIn("showing latest 500 of 600", text)
            # Only 500 rows embedded: the embedded JSON's ids run
            # 101..600 (newest first, so 600 down to 101).
            m = re.search(r"var DATA = (\{.*?\});\n", text, re.S)
            self.assertIsNotNone(m)
            data = json.loads(m.group(1))
            self.assertEqual(len(data["decisions"]), 500)
            self.assertEqual(data["total"], 600)
            self.assertEqual(data["limit"], DECISIONS_LIMIT)
            self.assertEqual(data["decisions"][0]["id"], 600)
            self.assertEqual(data["decisions"][-1]["id"], 101)

    def test_script_breakout_escaped(self):
        # diary.py:3773 — a reason containing </script> must not
        # break out of the embedded JSON.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            self.addCleanup(journal.close)
            journal.log_decision(
                _decision(reason="x </script><script>alert(1)</script>"),
                tick=100, year=125, ok=True, status="executed", fallback_reason="decider_rule")
            path = render_decisions_html(
                journal, decisions_html_path(tmp))
            text = path.read_text()
            # Exactly one literal </script>: the page's own closer.
            self.assertEqual(text.count("</script>"), 1)
            self.assertIn("<\\/script>", text)

    def test_empty_journal_renders(self):
        with tempfile.TemporaryDirectory() as tmp:
            text, _ = self._html(tmp, seed=False)
            self.assertIn("showing all 0", text)
            self.assertIn("no ticks yet", text)
            self.assertIn("No decisions yet", text)


class TestDiaryDecisionsLink(unittest.TestCase):
    def test_diary_reader_links_to_decisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "diary.md"
            md.write_text("# Diary of Testfort\n\n## 125-01-01\n\nText.\n")
            html_path = Path(tmp) / "diary.html"
            render_html(md, html_path, "Testfort")
            text = html_path.read_text()
            self.assertIn('href="decisions.html"', text)


class TestDaemonDecisionsRefresh(unittest.TestCase):
    def _daemon(self, tmp):
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def test_refresh_writes_once_then_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            _seed(daemon.journal)
            state = {"status": {"fort_name": "Testfort"}}
            html_path = decisions_html_path(tmp)
            self.assertFalse(html_path.exists())
            daemon._refresh_decisions_html(state)
            self.assertTrue(html_path.exists())
            self.assertIn("brew drink now", html_path.read_text())
            mtime = html_path.stat().st_mtime_ns
            time.sleep(0.01)
            daemon._refresh_decisions_html(state)
            self.assertEqual(html_path.stat().st_mtime_ns, mtime)
            # One more decision lands: the next refresh rewrites.
            daemon.journal.log_decision(
                _decision(text="a new decision"), tick=600, year=125,
                ok=True, status="executed", fallback_reason="decider_rule")
            time.sleep(0.01)
            daemon._refresh_decisions_html(state)
            self.assertGreater(html_path.stat().st_mtime_ns, mtime)
            self.assertIn("a new decision", html_path.read_text())
            daemon.journal.close()
            daemon.store.close()

    def test_refresh_never_raises(self):
        # A broken journal (or a render failure) must not kill the
        # tick: the refresh prints and returns.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.journal.close()
            daemon.journal._db = None  # type: ignore[assignment]
            daemon._refresh_decisions_html({"status": {}})
            daemon.store.close()


if __name__ == "__main__":
    unittest.main()
