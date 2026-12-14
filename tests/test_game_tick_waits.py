"""Game-tick-bounded task waits (game-tick-waits, R2-1 cadence).

Live shape being fixed (scratch 2026-12-14, 17-citizen Zokunthob
at year_tick 364643, ~100 ticks/s unpaused): a never-completing
brew-shape wait advanced 4,194 ticks in 45 s wall and a
cook-shape wait 832 ticks in 54 s wall, so a wall-bounded 120 s
task wait burned ~11k / ~1.8k game ticks per decision and a
1200-tick day held 2-6 decision ticks (R2-1 proof). Waits are
now bounded by game ticks (timeout * 5, so 120 s -> 600 ticks,
half a day) with the wall timeout as safety cap. A legitimate
cook on the same fort completed in 416 ticks, inside the budget.

Fixtures are those live-observed values: the scratch start tick
and ~100 ticks per burst iteration (brew shape). The clock seam
(actions._wait_abs_tick) is scripted; pause control is stubbed
the same shape as TestWaitForPausedTransport.
"""

import math
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import actions  # noqa: E402

#: Scratch fort load tick, 2026-12-14: year 1050, year_tick 364643.
START_TICK = 1050 * 403200 + 364643
#: Measured brew-shape advance per burst iteration (~100 ticks).
BURST_TICKS = 100


class _ScriptedWait:
    """Run _wait_for_paused against a scripted game clock.

    Each burst unpause (set_paused False) advances the clock by
    ``step`` ticks, the live brew-shape rate. Entry is paused, so
    the only set_paused calls are burst unpause / re-pause pairs.
    """

    def __init__(self, step=BURST_TICKS, clock=None):
        self.tick = START_TICK
        self.step = step
        self.clock = clock  # callable overriding the tick read
        self.clock_reads = 0
        self.bursts = 0
        self.predicate_calls = 0

    def _abs_tick(self, client):
        self.clock_reads += 1
        if self.clock is not None:
            return self.clock()
        return self.tick

    def _set_paused(self, client, paused, send_space=True):
        if not paused:
            self.bursts += 1
            self.tick += self.step

    def run(self, predicate_values, timeout=120.0, **kwargs):
        values = list(predicate_values)

        def predicate():
            self.predicate_calls += 1
            return values.pop(0) if values else None

        with mock.patch.object(actions, "get_paused",
                               return_value=True), \
                mock.patch.object(actions, "set_paused",
                                  side_effect=self._set_paused), \
                mock.patch.object(actions, "_wait_abs_tick",
                                  side_effect=self._abs_tick):
            started = time.monotonic()
            result = actions._wait_for_paused(
                mock.Mock(), predicate, timeout=timeout,
                burst=0.01, **kwargs)
            return result, time.monotonic() - started


class TestWaitTickBudget(unittest.TestCase):
    def test_derived_budget_terminates_on_ticks_not_wall(self):
        # 120 s wall cap, derived budget 600 ticks: at the live
        # ~100 ticks/burst the wait ends after 6 bursts, in well
        # under a second of wall — not after 120 s / ~11k ticks.
        wait = _ScriptedWait()
        result, wall = wait.run([None] * 50, timeout=120.0)
        self.assertIsNone(result)
        self.assertEqual(wait.bursts, 6)
        self.assertEqual(wait.tick - START_TICK, 600)
        self.assertLess(wall, 5.0)

    def test_explicit_budget_overrides_derived(self):
        wait = _ScriptedWait()
        result, _wall = wait.run([None] * 50, timeout=120.0,
                                 tick_budget=250)
        self.assertIsNone(result)
        # Overshoot is at most one burst past the budget.
        self.assertEqual(wait.bursts, 3)
        self.assertEqual(wait.tick - START_TICK, 300)

    def test_zero_budget_expires_after_first_predicate(self):
        wait = _ScriptedWait()
        result, _wall = wait.run([None] * 5, timeout=120.0,
                                 tick_budget=0)
        self.assertIsNone(result)
        self.assertEqual(wait.bursts, 0)
        self.assertEqual(wait.predicate_calls, 1)

    def test_predicate_success_before_budget(self):
        # The legitimate-cook shape: completes at 416 ticks,
        # inside the 600-tick budget — success, not timeout.
        wait = _ScriptedWait(step=416)
        result, _wall = wait.run([None, "done"], timeout=120.0)
        self.assertEqual(result, "done")
        self.assertEqual(wait.bursts, 1)

    def test_opt_out_is_wall_only_and_never_reads_clock(self):
        # _wait_construction_ticks shape: caller owns the tick
        # bound (38,000), inner wait must not derive one.
        wait = _ScriptedWait(step=100000)
        result, wall = wait.run([None] * 50, timeout=0.05,
                                tick_budget=None)
        self.assertIsNone(result)
        self.assertEqual(wait.clock_reads, 0)
        self.assertLess(wall, 5.0)

    def test_unreadable_clock_degrades_to_wall_cap(self):
        wait = _ScriptedWait(clock=lambda: None)
        result, wall = wait.run([None] * 50, timeout=0.05)
        self.assertIsNone(result)
        self.assertLess(wall, 5.0)

    def test_rewind_never_expires_tick_bound(self):
        ticks = iter([START_TICK, START_TICK - 5000])
        wait = _ScriptedWait(
            clock=lambda: next(ticks, START_TICK - 5000))
        result, wall = wait.run([None] * 50, timeout=0.05)
        self.assertIsNone(result)
        self.assertLess(wall, 5.0)

    def test_malformed_tick_budget_raises_before_touching_game(self):
        for bad in (True, "600", math.nan, math.inf, -1, [], {}):
            wait = _ScriptedWait()
            with self.assertRaises(ValueError, msg=repr(bad)):
                wait.run([None], timeout=120.0, tick_budget=bad)
            self.assertEqual(wait.bursts, 0, repr(bad))
            self.assertEqual(wait.predicate_calls, 0, repr(bad))


class TestWaitBudgetHelpers(unittest.TestCase):
    def test_wait_tick_budget_table(self):
        self.assertEqual(actions.wait_tick_budget(120.0), 600.0)
        self.assertEqual(actions.wait_tick_budget(30.0), 150.0)
        self.assertEqual(actions.wait_tick_budget(180.0), 900.0)
        for bad in (0, -5, math.nan, math.inf, True, "120", None):
            self.assertIsNone(actions.wait_tick_budget(bad),
                              repr(bad))

    def test_wait_bound_text_names_both_bounds(self):
        self.assertEqual(actions.wait_bound_text(120.0),
                         "600 game ticks (120s wall cap)")
        self.assertEqual(actions.wait_bound_text(60.0),
                         "300 game ticks (60s wall cap)")
        self.assertEqual(
            actions.wait_bound_text(600.0, tick_budget=None),
            "600s")
        self.assertEqual(
            actions.wait_bound_text(600.0, tick_budget=38000),
            "38000 game ticks (600s wall cap)")


if __name__ == "__main__":
    unittest.main()
