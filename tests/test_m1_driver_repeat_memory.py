"""Offline tests for RR4-9 cross-turn repetition (thr-ade M1 run).

Live-observed failure shapes pinned here (proof/thr-ade/m1-run.jsonl,
2026-12-14): task:farm {count:2} failed turn 1 ("no crop can be
planted on farm plot #5 this season...") and was re-proposed
unchanged turn 3; dig_to_completion {box:[96,98,55,96,98,55],
mode:"down-stair"} failed turn 2 ("dig site refused: this would
open a new entrance...") and was re-proposed unchanged turn 4.
Outcome feedback was single-turn and the observation identical
turns 2-4, so nothing in the repeat prompt named the failure.

The fix: run-long failure memory rendered every prompt, plus
unchanged repeats inside REPEAT_SUPPRESS_TURNS dropped before
execution. No game, no daemon, no network.
"""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "m1_driver",
    Path(__file__).resolve().parent.parent / "scripts" / "m1_driver.py")
m1_driver = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(m1_driver)

FARM_REASON = ("no crop can be planted on farm plot #5 this season: "
               "no seeds on hand for a crop that grows in this "
               "season and light")
DIG_REASON = ("dig site refused: this would open a new entrance to "
              "the surface — the fort has an entrance already at "
              "(x95, y95)")
DIG_KWARGS = {"box": [96, 98, 55, 96, 98, 55], "mode": "down-stair"}

_SECTIONS = {
    "header": "HEADER", "attention": "ATTENTION",
    "suggestion": "SUGGESTION", "goals": "GOALS",
    "status": "STATUS", "stocks": "STOCKS",
    "placement": "PLACEMENT", "events": "EVENTS"}


def _snap():
    return {"text": "FULL TEXT", "tick": 391707,
            "sections": dict(_SECTIONS),
            "suggestion": "brew at the Still"}


def _driver(tmp, **over):
    args = SimpleNamespace(mock=True, model="x",
                           out=str(Path(tmp) / "m1.jsonl"),
                           days=1.0, window=150, max_ticks=0,
                           noop=False, guidance_off=None)
    args.__dict__.update(over)
    with mock.patch.object(m1_driver, "DaemonClient") as cls:
        daemon = mock.Mock()
        daemon.catalog.return_value = {"actions": []}
        cls.return_value = daemon
        driver = m1_driver.M1Driver(args)
    driver.daemon = daemon
    driver.catalog_text = '{"actions": []}'
    return driver


class TestSignature(unittest.TestCase):
    def test_count_is_not_identity(self):
        self.assertEqual(
            m1_driver.action_signature("task:farm", {"count": 2}),
            m1_driver.action_signature("task:farm", {"count": 5}))

    def test_site_is_identity(self):
        self.assertNotEqual(
            m1_driver.action_signature("build_workshop",
                                       {"kind": "mason",
                                        "pos": [94, 92, 55]}),
            m1_driver.action_signature("build_workshop",
                                       {"kind": "mason",
                                        "pos": [93, 92, 55]}))

    def test_malformed_kwargs_never_raise(self):
        for bad in (None, "x", [1], {"box": object()}):
            self.assertIsInstance(
                m1_driver.action_signature("dig", bad), str)


class TestFailureMemoryPrompt(unittest.TestCase):
    def test_failure_renders_every_turn_not_once(self):
        # The thr-ade shape: farm fails turn 1, outcomes show it
        # turn 2 only; the memory must still name it turn 3+.
        with tempfile.TemporaryDirectory() as tmp:
            driver = _driver(tmp)
            driver.tick_no = 1
            driver._record_outcome("task:farm", {"count": 2},
                                   False, FARM_REASON)
            for turn in (2, 3, 4):
                driver.tick_no = turn
                user = driver._prompt(_snap())[1]["content"]
                self.assertIn("FAILED ACTIONS THIS RUN", user)
                self.assertIn("task:farm", user)
                self.assertIn("no crop can be planted", user)

    def test_success_clears_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = _driver(tmp)
            driver.tick_no = 2
            driver._record_outcome("dig_to_completion", DIG_KWARGS,
                                   False, DIG_REASON)
            driver.tick_no = 6
            driver._record_outcome("dig_to_completion", DIG_KWARGS,
                                   True, "dug")
            user = driver._prompt(_snap())[1]["content"]
            self.assertNotIn("FAILED ACTIONS THIS RUN", user)

    def test_group_d_strips_memory_and_suppression(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = _driver(tmp, guidance_off="d")
            driver.tick_no = 1
            driver._record_outcome("task:farm", {"count": 2},
                                   False, FARM_REASON)
            driver.tick_no = 2
            user = driver._prompt(_snap())[1]["content"]
            self.assertNotIn("FAILED ACTIONS THIS RUN", user)
            self.assertIsNone(driver._repeat_of_failure(
                "task:farm", {"count": 2}))

    def test_lines_capped_and_malformed_skipped(self):
        memory = {f"a{i}": {"name": f"a{i}", "params": {},
                            "reason": "x", "failures": 1,
                            "last_turn": i}
                  for i in range(20)}
        memory["bad"] = "not a dict"
        lines = m1_driver.failure_memory_lines(memory)
        self.assertEqual(len(lines),
                         m1_driver.FAILURE_MEMORY_LINES)
        self.assertIn("a19", lines[0])  # most recent first
        self.assertEqual(m1_driver.failure_memory_lines(None), [])
        self.assertEqual(m1_driver.failure_memory_lines("x"), [])


class TestRepeatSuppression(unittest.TestCase):
    def test_thr_ade_repeats_suppressed(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = _driver(tmp)
            driver.tick_no = 1
            driver._record_outcome("task:farm", {"count": 2},
                                   False, FARM_REASON)
            driver.tick_no = 2
            driver._record_outcome("dig_to_completion", DIG_KWARGS,
                                   False, DIG_REASON)
            # Turn 3 farm repeat, turn 4 dig repeat (live shape).
            driver.tick_no = 3
            self.assertIsNotNone(driver._repeat_of_failure(
                "task:farm", {"count": 2}))
            driver.tick_no = 4
            self.assertIsNotNone(driver._repeat_of_failure(
                "dig_to_completion", dict(DIG_KWARGS)))

    def test_changed_parameters_not_suppressed(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = _driver(tmp)
            driver.tick_no = 2
            driver._record_outcome(
                "build_workshop",
                {"kind": "mason", "pos": [94, 92, 55]}, False,
                "site not free: unit at 94,94")
            driver.tick_no = 3
            # The verified alternative site from the failure reason
            # is a different action, never suppressed.
            self.assertIsNone(driver._repeat_of_failure(
                "build_workshop",
                {"kind": "mason", "pos": [93, 92, 55]}))

    def test_window_expires_for_transient_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = _driver(tmp)
            driver.tick_no = 2
            driver._record_outcome(
                "build_workshop",
                {"kind": "mason", "pos": [94, 92, 55]}, False,
                "site not free: unit at 94,94")
            driver.tick_no = 2 + m1_driver.REPEAT_SUPPRESS_TURNS + 1
            self.assertIsNone(driver._repeat_of_failure(
                "build_workshop",
                {"kind": "mason", "pos": [94, 92, 55]}))

    def test_failure_count_accumulates(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = _driver(tmp)
            for turn in (1, 5):
                driver.tick_no = turn
                driver._record_outcome("task:farm", {"count": 2},
                                       False, FARM_REASON)
            lines = m1_driver.failure_memory_lines(
                driver.failure_memory)
            self.assertEqual(len(lines), 1)
            self.assertIn("failed x2", lines[0])
            self.assertIn("last turn 5", lines[0])


if __name__ == "__main__":
    unittest.main()
