"""Offline tests for throughput step E (observability): the
Work queue section, the split attention cap (P12), and job ages
(P9).

No game needed: the planner's deferred queue is driven from
fabricated decide() output, and the snapshot sections render
from fabricated state dicts — the same shape the live proof
will check against the real decide() output.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.assembler import (TokenAccountant,  # noqa: E402
                                       _attention_items, _jobs,
                                       _work_queue, assemble)
from dfagent_harness.planner import Decision, Journal, Planner  # noqa: E402
from dfagent_harness.store import Store  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "observe-athelunol.json"


def load_state() -> dict:
    return json.loads(FIXTURE.read_text())


def _state(**over):
    """A minimal state assemble() can render end to end."""
    s = {
        "meta": {"schema_version": 1, "fps": 50.0},
        "errors": [],
        "status": {"date": "125-06-02", "year": 125,
                   "year_tick": 72000, "paused": True,
                   "focus": "dwarfmode/Default",
                   "population": {"citizens": 1, "animals": 0},
                   "fort_name": "Erushtathtat"},
        "stocks": {"drink_units": 9, "food_units": 25,
                   "wood_units": 211, "stone_units": 500,
                   "seeds_units": 10, "barrels": 5,
                   "by_material": []},
        "units": {"citizens": [], "hostiles": [],
                  "wildlife": [], "visitors": [], "livestock": [],
                  "total_active_units": 1},
        "buildings": {"summary": [], "list": []},
        "jobs": {"list": [], "manager_orders": []},
        "reports": {"announcements": [], "combat": []},
        "items": {"by_type": []},
    }
    s.update(over)
    return s


class _Detector:
    """Stub for the poll diff's arrival record."""

    def __init__(self, arrivals=None):
        self.arrivals = arrivals or []


def _deferred(priority, domain, decision, age, goal_key):
    return {"priority": priority, "domain": domain,
            "decision": decision, "reason": "test",
            "action": "queue_job", "kwargs": {},
            "goal_key": goal_key, "status": "deferred",
            "ok": None, "age_ticks": age}


class TestDeferredQueue(unittest.TestCase):
    """Planner.deferred_queue(): the deferred list tick() built,
    with ages that advance."""

    def _brew(self):
        return Decision(priority=1, domain="needs",
                        decision="brew drink", reason="drink 2 < 20",
                        action="queue_job",
                        kwargs={"job": "brew", "building_id": 8},
                        goal_key="drink:brew")

    def _gather(self):
        return Decision(priority=2, domain="needs",
                        decision="gather plants",
                        reason="food 5 < 15",
                        action="queue_job",
                        kwargs={"job": "gather"},
                        goal_key="food:gather")

    def _cook(self):
        return Decision(priority=3, domain="needs",
                        decision="cook meal", reason="food low",
                        action="queue_job",
                        kwargs={"job": "cook"},
                        goal_key="food:cook")

    def _ok_act(self):
        result = mock.Mock()
        result.ok = True
        result.reason = "done"
        result.fix = None
        result.error_kind = None
        return result

    def test_queue_mirrors_decide_output(self):
        # Three decisions, cap 1: the first executes, the other
        # two are deferred — the queue is exactly decide() minus
        # the executed, in decide() order, ages 0 on first sight.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1,
                              # Throughput step B: the queue tests pin
                              # the old single-budget shape — cook
                              # (P3 needs) is non-survival, so with
                              # the default other budget of 1 it
                              # would execute instead of deferring.
                              max_other_actions_per_tick=0)
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[self._brew(),
                                          self._gather(),
                                          self._cook()]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()):
                records = planner.tick(state, manager=True)
            self.assertEqual([r["status"] for r in records],
                             ["executed", "deferred", "deferred"])
            queue = planner.deferred_queue()
            self.assertEqual(len(queue), 2)
            self.assertEqual(
                [q["decision"] for q in queue],
                ["gather plants", "cook meal"])
            self.assertEqual(
                [q["goal_key"] for q in queue],
                ["food:gather", "food:cook"])
            self.assertEqual([q["age_ticks"] for q in queue], [0, 0])
            self.assertEqual(
                [r["age_ticks"] for r in records
                 if r["status"] == "deferred"], [0, 0])
            journal.close()

    def test_ages_advance_across_ticks(self):
        # The same two decisions deferred on consecutive ticks
        # 1,200 game ticks apart: ages 0, then 1,200.
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1,
                              # Throughput step B: the queue tests pin
                              # the old single-budget shape — cook
                              # (P3 needs) is non-survival, so with
                              # the default other budget of 1 it
                              # would execute instead of deferring.
                              max_other_actions_per_tick=0)
            decisions = [self._brew(), self._gather(), self._cook()]
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=decisions), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()):
                planner.tick(state, manager=True)
                state["status"]["year_tick"] += 1200
                planner.tick(state, manager=True)
            queue = planner.deferred_queue()
            self.assertEqual([q["age_ticks"] for q in queue],
                             [1200, 1200])
            journal.close()

    def test_queue_empties_and_age_resets(self):
        # A decision that stops being deferred drops out of the
        # queue; a later re-deferral starts its age over at 0
        # (the first-seen entry is pruned with the queue).
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1,
                              # Throughput step B: the queue tests pin
                              # the old single-budget shape — cook
                              # (P3 needs) is non-survival, so with
                              # the default other budget of 1 it
                              # would execute instead of deferring.
                              max_other_actions_per_tick=0)
            with mock.patch("dfagent_harness.planner.act",
                            return_value=self._ok_act()):
                with mock.patch("dfagent_harness.planner.decide",
                                return_value=[self._brew(),
                                              self._gather()]):
                    planner.tick(state, manager=True)
                    state["status"]["year_tick"] += 5000
                with mock.patch("dfagent_harness.planner.decide",
                                return_value=[self._brew()]):
                    planner.tick(state, manager=True)
                self.assertEqual(planner.deferred_queue(), [])
                with mock.patch("dfagent_harness.planner.decide",
                                return_value=[self._brew(),
                                              self._gather()]):
                    planner.tick(state, manager=True)
            queue = planner.deferred_queue()
            self.assertEqual(len(queue), 1)
            self.assertEqual(queue[0]["age_ticks"], 0)
            journal.close()

    def test_queue_is_a_copy(self):
        state = load_state()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=1)
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[self._brew(),
                                          self._gather()]), \
                    mock.patch("dfagent_harness.planner.act",
                               return_value=self._ok_act()):
                planner.tick(state, manager=True)
            queue = planner.deferred_queue()
            queue.clear()
            queue.append({"goal_key": "forged"})
            again = planner.deferred_queue()
            self.assertEqual(len(again), 1)
            self.assertEqual(again[0]["goal_key"], "food:gather")
            journal.close()

    def test_queue_empty_before_any_deferral(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=60.0, max_actions_per_tick=2)
            self.assertEqual(planner.deferred_queue(), [])
            journal.close()


class TestWorkQueueSection(unittest.TestCase):
    def _rows(self):
        return [
            _deferred(1, "needs", "brew drink", 14, "drink:brew"),
            _deferred(2, "needs", "gather plants", 9, "food:gather"),
            _deferred(3, "needs", "cook meal", 3, "food:cook"),
            _deferred(4, "needs", "make beds", 2, "production:bed"),
            _deferred(5, "expansion", "dig out room", 20,
                      "expansion:dig"),
        ]

    def test_renders_per_domain_counts_ages_top3(self):
        rows = self._rows() + [
            _deferred(5, "needs", "build kitchen", 1, "prod:kitchen"),
            _deferred(5, "needs", "build carpenter", 1,
                      "prod:carpenter"),
            _deferred(5, "needs", "trade depot", 1, "prod:depot"),
        ]
        text, short = _work_queue(rows)
        self.assertIn("Work queue: 8 pending across 2 domains "
                      "(oldest 20 ticks).", text)
        self.assertIn("needs: 7 pending, oldest 14 ticks — "
                      "brew drink (P1), gather plants (P2), "
                      "cook meal (P3)", text)
        self.assertIn("expansion: 1 pending, oldest 20 ticks — "
                      "dig out room (P5)", text)
        # Only the top 3 per domain are named — the 4th+ needs
        # items count, they are not printed.
        self.assertNotIn("make beds", text)
        self.assertNotIn("build kitchen", text)
        self.assertEqual(short, "8 pending")

    def test_empty_list_is_nothing_pending(self):
        text, short = _work_queue([])
        self.assertIn("nothing pending", text)
        self.assertEqual(short, "0 pending")

    def test_none_is_unavailable_not_empty(self):
        text, short = _work_queue(None)
        self.assertIn("unavailable", text)
        self.assertEqual(short, "unavailable")

    def test_malformed_rows_do_not_crash(self):
        rows = ["not a dict", None, 42,
                {"domain": "needs"},
                {"domain": "needs", "decision": "brew drink",
                 "priority": "high", "age_ticks": -5},
                {"domain": "needs", "decision": "gather plants",
                 "priority": True, "age_ticks": "old"},
                {"domain": None, "decision": None,
                 "priority": None, "age_ticks": None}]
        text, _short = _work_queue(rows)
        self.assertIn("Work queue: 4 pending", text)
        self.assertIn("brew drink", text)
        self.assertIn("gather plants", text)

    def test_section_present_in_snapshot_and_stays_compact(self):
        # Five domains x 8 items each: the section is still a
        # handful of lines — the compact shape, not forty items.
        rows = []
        for domain in ("threat", "needs", "nobles", "production",
                       "expansion"):
            for i in range(8):
                rows.append(_deferred(1 + i % 5, domain,
                                      f"{domain} job {i}", i * 10,
                                      f"{domain}:{i}"))
        snap = assemble(_state(), store=None, detector=_Detector(),
                        deferred=rows)
        self.assertIn("workqueue", snap["sections"])
        text = snap["sections"]["workqueue"]
        self.assertIn("40 pending across 5 domains", text)
        self.assertLess(len(text), 1500)
        self.assertLess(TokenAccountant.count(text), 500)

    def test_snapshot_without_queue_renders_unavailable(self):
        snap = assemble(_state(), store=None, detector=_Detector())
        self.assertIn("workqueue", snap["sections"])
        self.assertIn("unavailable",
                      snap["sections"]["workqueue"])


class TestAttentionSplit(unittest.TestCase):
    def _item(self, priority, text):
        return {"priority": priority, "kind": "test", "text": text}

    def test_p1_items_survive_a_threat_heavy_tick(self):
        # Two P1 items plus ten P2 items: the old flat cap of 8
        # would drop the second P1 (or both, once threats fill
        # the list); the split keeps both P1 in full and caps
        # only the P2 half at 8.
        items = [self._item(1, "survival one"),
                 self._item(1, "survival two")]
        items += [self._item(2, f"arrival {i}") for i in range(10)]
        text, short = _attention_items(items)
        self.assertIn("survival one", text)
        self.assertIn("survival two", text)
        self.assertIn("arrival 7", text)
        self.assertNotIn("arrival 8", text)
        self.assertIn("(+2 lower-priority items not shown)", text)
        self.assertEqual(short, "10 items")

    def test_p0_always_shown_and_missing_priority_is_low(self):
        items = [self._item(0, "critical zero"),
                 {"kind": "test", "text": "no priority"}]
        items += [self._item(3, f"low {i}") for i in range(9)]
        text, _short = _attention_items(items)
        self.assertIn("critical zero", text)
        # The priority-less item degrades to the capped half:
        # it is shown here only because it sorts early in that
        # half — the tail of the low half is what gets cut.
        self.assertIn("no priority", text)
        self.assertNotIn("low 7", text)
        self.assertNotIn("low 8", text)
        self.assertIn("(+2 lower-priority items not shown)", text)

    def test_empty_list_unchanged(self):
        text, short = _attention_items([])
        self.assertEqual(text, "Attention: nothing needs acting on.")
        self.assertEqual(short, "0 items")


class TestJobAges(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _jobs_state(self, jobs):
        return _state(jobs={"list": jobs, "manager_orders": []})

    def test_blocked_job_carries_age_first(self):
        # The VG-18 shape: a job blocked for 8,843 ticks reads
        # with its age before its reason, and the by-type line
        # carries the oldest age for the type.
        jobs = [{"type": "Mine", "id": 1},
                {"type": "RecoverWounded", "id": 5670,
                 "suspend": True, "reason": "no path"}]
        snap = assemble(self._jobs_state(jobs), store=self.store,
                        detector=_Detector())
        jobs_text = snap["sections"]["jobs"]
        self.assertIn("0 ticks old", jobs_text)
        state2 = self._jobs_state(jobs)
        state2["status"]["year_tick"] += 8843
        snap2 = assemble(state2, store=self.store,
                         detector=_Detector())
        jobs_text2 = snap2["sections"]["jobs"]
        self.assertIn("RecoverWounded (job_5670), 8843 ticks old "
                      "(no path)", jobs_text2)
        self.assertIn("RecoverWounded 1 (oldest 8843 ticks)",
                      jobs_text2)
        # The age comes before the reason on the line.
        line = [ln for ln in jobs_text2.split("\n")
                if "RecoverWounded" in ln and "ticks old" in ln][0]
        self.assertLess(line.index("8843"), line.index("no path"))

    def test_job_ages_prune_completed_jobs(self):
        ages = self.store.job_ages(1000, [1, 2, 3])
        self.assertEqual(ages, {1: 0, 2: 0, 3: 0})
        ages = self.store.job_ages(2000, [1])
        self.assertEqual(ages, {1: 1000})
        # Job 2 completed and is gone from the live set: its
        # row is pruned, so a later job reusing id 2 starts over.
        ages = self.store.job_ages(3000, [1, 2])
        self.assertEqual(ages[2], 0)
        self.assertEqual(ages[1], 2000)

    def test_job_ages_rebase_on_reload(self):
        self.store.job_ages(1000, [7])
        # A reload to an earlier save: the first-seen tick is
        # ahead of the current clock — re-base, never negative.
        ages = self.store.job_ages(500, [7])
        self.assertEqual(ages, {7: 0})

    def test_job_ages_ignore_malformed_ids(self):
        ages = self.store.job_ages(1000, [1, "x", True, None, 2.5])
        self.assertEqual(ages, {1: 0})

    def test_no_store_means_no_ages_never_a_crash(self):
        jobs = [{"type": "Mine", "id": 1, "suspend": True,
                 "reason": "no path"}]
        text, _short = _jobs(self._jobs_state(jobs))
        self.assertIn("Mine (job_1) (no path)", text)
        self.assertNotIn("ticks old", text)

    def test_bool_or_string_job_id_has_no_age(self):
        jobs = [{"type": "Mine", "id": True, "suspend": True},
                {"type": "FellTree", "id": "x", "suspend": True}]
        snap = assemble(self._jobs_state(jobs), store=self.store,
                        detector=_Detector())
        jobs_text = snap["sections"]["jobs"]
        self.assertIn("Blocked/cancelled: 2.", jobs_text)
        self.assertNotIn("ticks old", jobs_text)


if __name__ == "__main__":
    unittest.main()
