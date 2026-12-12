"""Offline tests for the THR-B/D/E measurement pass (2026-12-12).

Three instrumentation gaps the measurement found, each pinned:

1. Deferred journal rows carried no age/effective-priority, so
   step E's Work queue ages and step B's aging promotion were
   unprovable from the journal (detail NULL, static priority
   only). Deferred rows now journal detail
   {age_ticks, effective_priority, budget}.
2. collect_timing/tick_timing rows all had tick NULL, so the
   phase split joined to a tick's decisions only by timestamp
   proximity. Both now journal the game tick; tick_timing also
   carries the planner-tick record counts.
3. scripts/throughput_measure.py — the reproducible read-only
   measurement itself, malformed-input table included (the
   journal is untrusted input to the reader).

No game, no daemon loop, no RPC: fabricated decide() output for
the planner half (the test_throughput_step_e pattern), a
fabricated state for the timing half, a synthetic journal.db
for the script.
"""

import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.planner import Decision, Journal, Planner  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / \
    "observe-athelunol.json"
SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / \
    "throughput_measure.py"


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "throughput_measure", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _decision(priority, domain, goal_key):
    return Decision(priority=priority, domain=domain,
                    decision=f"do {goal_key}", reason="test",
                    action="queue_job", kwargs={"job": "brew"},
                    goal_key=goal_key)


class TestDeferredJournalDetail(unittest.TestCase):
    def test_deferred_rows_journal_age_and_effective_priority(self):
        state = json.loads(FIXTURE.read_text())
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1,
                              max_other_actions_per_tick=0)
            ok = mock.Mock(ok=True, reason="done", fix=None,
                           error_kind=None, detail=None)
            decisions = [_decision(1, "needs", "drink:brew"),
                         _decision(5, "expansion", "dig:room")]
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=decisions), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=ok):
                planner.tick(state, manager=True)
                state["status"]["year_tick"] += 1200
                planner.tick(state, manager=True)
            con = sqlite3.connect(Path(tmp) / "j.db")
            rows = con.execute(
                "SELECT detail FROM decisions "
                "WHERE status='deferred' ORDER BY id").fetchall()
            con.close()
            journal.close()
            self.assertEqual(len(rows), 2)
            first, second = (json.loads(r[0]) for r in rows)
            # First deferral: age 0, no promotion yet.
            self.assertEqual(first, {"age_ticks": 0,
                                     "effective_priority": 5,
                                     "budget": "other"})
            # 1200 game ticks later the age is journaled and the
            # P5 has aged to effective P1 (1200 // 5 steps).
            self.assertEqual(second, {"age_ticks": 1200,
                                      "effective_priority": 1,
                                      "budget": "other"})


class TestTimingJournalTick(unittest.TestCase):
    def _daemon(self, tmp):
        from dfagent_harness.daemon import Daemon, DaemonConfig
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def test_timing_rows_carry_game_tick_and_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon._journal_collect_timing({
                    "meta": {"took_ms": 1234,
                             "section_ms": {"stocks.lua": 900}},
                    "errors": [],
                    "status": {"year": 125, "year_tick": 72000}})
                daemon._journal_tick_timing(
                    {"collect_ms": 1000, "planner_ms": 2000}, 3500,
                    tick=72000,
                    counts={"planner_ticks": 7, "decisions": 3,
                            "executed": 2, "failed": 0,
                            "deferred": 1})
                # Malformed tick/counts degrade to absent/None,
                # never a guessed number, never a raise.
                daemon._journal_tick_timing(
                    {"collect_ms": 5}, 9, tick="soon",
                    counts={"executed": True, "deferred": -1,
                            "planner_ticks": "7"})
                con = sqlite3.connect(Path(tmp) / "journal.db")
                rows = con.execute(
                    "SELECT kind, tick, detail FROM daemon_events "
                    "ORDER BY id").fetchall()
                con.close()
            finally:
                daemon.journal.close()
                daemon.store.close()
            self.assertEqual([r[0] for r in rows],
                             ["collect_timing", "tick_timing",
                              "tick_timing"])
            self.assertEqual(rows[0][1], 72000)
            self.assertEqual(json.loads(rows[0][2])["game_tick"],
                             72000)
            self.assertEqual(rows[1][1], 72000)
            tick_detail = json.loads(rows[1][2])
            self.assertEqual(tick_detail["game_tick"], 72000)
            self.assertEqual(tick_detail["planner_ticks"], 7)
            self.assertEqual(tick_detail["executed"], 2)
            self.assertEqual(tick_detail["deferred"], 1)
            self.assertIsNone(rows[2][1])
            bad = json.loads(rows[2][2])
            self.assertIsNone(bad["game_tick"])
            self.assertNotIn("executed", bad)
            self.assertNotIn("deferred", bad)
            self.assertNotIn("planner_ticks", bad)


class TestMeasureScript(unittest.TestCase):
    def _journal(self, tmp):
        path = Path(tmp) / "journal.db"
        con = sqlite3.connect(path)
        con.executescript(
            "CREATE TABLE decisions (id INTEGER PRIMARY KEY, "
            "at REAL, tick INTEGER, year INTEGER, priority INTEGER, "
            "domain TEXT, decision TEXT, reason TEXT, action TEXT, "
            "goal_key TEXT, ok INTEGER, result TEXT, "
            "took_ms INTEGER, kwargs TEXT, status TEXT, "
            "decider TEXT, fallback_reason TEXT, detail TEXT);"
            "CREATE TABLE daemon_events (id INTEGER PRIMARY KEY, "
            "at REAL, tick INTEGER, year INTEGER, kind TEXT, "
            "detail TEXT);")
        decisions = [
            # id, tick, pri, domain, action, goal, ok, took, status,
            # detail
            (1, 1000, 1, "needs", "queue_job", "drink:brew", 1,
             4000, "executed", None),
            (2, 1000, 2, "needs", "queue_job", "food:cook", 1,
             6000, "executed", None),
            (3, 1000, 5, "expansion", "designate_dig", "dig:room",
             None, None, "deferred",
             json.dumps({"age_ticks": 0,
                         "effective_priority": 5,
                         "budget": "other"})),
            (4, 2000, 5, "expansion", "designate_dig", "dig:room",
             None, None, "deferred", "not json"),
            (5, 2000, 1, "needs", "task:brew", "drink:task", 0,
             120000, "failed", None),
        ]
        for (rid, tick, pri, domain, action, goal, ok, took,
             status, detail) in decisions:
            con.execute(
                "INSERT INTO decisions VALUES (?,?,?,?,?,?,?,?,?,"
                "?,?,?,?,?,?,?,?,?)",
                (rid, float(rid), tick, 125, pri, domain, "d", "r",
                 action, goal, ok,
                 "deferred: non-survival budget cap reached "
                 "(1 per tick)" if status == "deferred" else "x",
                 took, "{}", status, "rule", "decider_rule",
                 detail))
        events = [
            (1, None, "tick_timing",
             json.dumps({"total_ms": 90000, "planner_ms": 50000})),
            (2, 1000, "tick_timing", "{broken"),
            (3, 1000, "model_call_timing",
             json.dumps({"model": "qwen4-35b-a3b",
                         "outcome": "ok", "kind": "first",
                         "duration_ms": 6000})),
        ]
        for rid, tick, kind, detail in events:
            con.execute(
                "INSERT INTO daemon_events VALUES (?,?,?,?,?,?)",
                (rid, float(rid), tick, 125, kind, detail))
        con.commit()
        con.close()
        return path

    def test_measure_synthetic_journal(self):
        module = _load_script()
        with tempfile.TemporaryDirectory() as tmp:
            report = module.measure(self._journal(tmp))
        self.assertEqual(report["decisions"], 5)
        self.assertEqual(report["planner_groups"], 2)
        self.assertEqual(report["executed_per_group"], {0: 1, 2: 1})
        # Group 1: 2 survival executed, no other executed.
        self.assertEqual(report["groups_2survival_plus_other"], 0)
        self.assertEqual(report["deferred_rows"], 2)
        # One deferred row carries the new age detail, one is
        # malformed JSON — counted, never a crash.
        self.assertEqual(report["deferred_with_age_detail"], 1)
        self.assertEqual(
            report["deferred_repeat_age_ticks"]["median"], 1000)
        self.assertEqual(
            report["took_ms"]["executed"]["queue_job"]["median"],
            5000)
        self.assertEqual(
            report["took_ms"]["failed"]["task:*"]["median"], 120000)
        timing = report["timing"]["tick_timing"]
        self.assertEqual(timing["n"], 2)
        self.assertEqual(timing["tick_null"], 1)
        self.assertEqual(timing["malformed_detail"], 1)
        self.assertEqual(timing["total_ms"]["median"], 90000)
        model = report["timing"]["model_call_timing"]
        self.assertEqual(
            model["by_model_outcome"]
            ["qwen4-35b-a3b/ok/first"]["median"], 6000)

    def test_percentile_and_summarize_edges(self):
        module = _load_script()
        self.assertIsNone(module.percentile([], 90))
        self.assertEqual(module.percentile([5], 95), 5)
        self.assertEqual(module.summarize([]), {"n": 0})
        # Bool/None/str samples are dropped, never coerced.
        self.assertEqual(
            module.summarize([True, None, "9", 10])["n"], 1)


if __name__ == "__main__":
    unittest.main()
