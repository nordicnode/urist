"""Snapshot section starvation + stale cache (2026-12-07 live).

Observed live: decider snapshot fetches contained NO Buildings,
Jobs, Placement, Dig, or Stocks sections — only an Attention
flood plus Population. Root cause, in the assembler: the P0/P1
half of Attention was uncapped and every per-citizen /
per-hostile P1 item repeated the same ~700-1000 char briefing,
so the never-cut Attention section grew without bound (60
same-briefing items = 14,186 accountant tokens, measured) and
TokenAccountant.fit() compacted/dropped every cuttable section
trying to reach a target the attention floor alone had blown;
past COMPACTION_TOKENS it dropped them outright. Placement's
cut form was "" — dropped first under any pressure.

Fix: Attention capped in both halves (P0 ranked first),
identical briefings rendered once; Stocks/Buildings/Placement/
Jobs/Dig are NEVER_DROP (compact, never dropped, even in the
aggressive/second passes); Placement's cut form is itself
(already bounded).

Separately the snapshot cache served the same tick across
multiple 5-minute decider visits (age 889.6 s observed): the
cached path had no max age, and a peek failure / paused loop
left the old entry in place indefinitely. Fix:
SNAPSHOT_CACHE_MAX_AGE_S (600 s) — the snapshot route falls
through to a fresh collect (which restashes the cache), the
decider prompt route 503s NO_SNAPSHOT (the worker's retryable
code; it probes the snapshot route to warm a stale cache).
The pre-tick warming guard (0ce26dc) is untouched.

Fixtures: the briefing shape is brief_for("hostile") — the real
briefing attention.build_attention attaches per hostile — and
the hostile text is its live format. Cache entries use the
exact shape daemon._record_snapshot stashes.
"""
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import assembler as assembler_mod  # noqa: E402
from dfagent_harness import observe as observe_mod  # noqa: E402
from dfagent_harness import read_safety as read_safety_mod  # noqa: E402
from dfagent_harness.assembler import (  # noqa: E402
    MAX_HIGH_ATTENTION_ITEMS, TokenAccountant, _attention_items,
    assemble)
from dfagent_harness.briefings import brief_for  # noqa: E402
from dfagent_harness.events import EventBus  # noqa: E402
from dfagent_harness.server import routes_decider, routes_observe  # noqa: E402
from dfagent_harness.server.context import ServerContext  # noqa: E402
from dfagent_harness.server.helpers import (  # noqa: E402
    SNAPSHOT_CACHE_MAX_AGE_S, _snapshot_cache_age_s,
    _snapshot_cache_stale)
from dfagent_harness.store import Store  # noqa: E402


def _hostiles(n):
    return [{"priority": 1, "kind": "threat",
             "text": (f"HOSTILE: a goblin is on the surface, at "
                      f"({i},90,z65), 5 tiles from the nearest "
                      f"dwarf. Keep dwarves away from it."),
             "briefing": brief_for("hostile")}
            for i in range(n)]


class TestAttentionBounded(unittest.TestCase):
    def test_sixty_same_briefing_p1_items_bounded(self):
        # The live flood shape: 60 P1 hostiles, one shared
        # briefing. Was 14,186 accountant tokens; the cap +
        # dedupe bound it to the 16 shown items + one briefing.
        text, short = _attention_items(_hostiles(60))
        self.assertEqual(short, f"{MAX_HIGH_ATTENTION_ITEMS} items")
        self.assertLess(TokenAccountant.count(text), 1000)
        self.assertIn("(+44 more items not shown, "
                      "including 44 urgent)", text)
        # The briefing renders exactly once.
        self.assertEqual(text.count("Briefing:"), 1)

    def test_p0_ranked_ahead_of_p1_flood(self):
        items = _hostiles(30) + [
            {"priority": 0, "kind": "dying_dwarf",
             "text": "SURVIVAL: Urist is dying of thirst "
                     "(thirst 40000)"}]
        text, _short = _attention_items(items)
        self.assertIn("SURVIVAL: Urist", text)
        self.assertLess(text.index("SURVIVAL: Urist"),
                        text.index("HOSTILE"))

    def test_distinct_briefings_each_render_once(self):
        items = [
            {"priority": 1, "kind": "threat", "text": "HOSTILE a",
             "briefing": brief_for("hostile")},
            {"priority": 1, "kind": "threat", "text": "HOSTILE b",
             "briefing": brief_for("hostile")},
            {"priority": 1, "kind": "unit_death", "text": "DEATH c",
             "briefing": brief_for("unit_death")},
        ]
        text, _short = _attention_items(items)
        self.assertEqual(text.count("Briefing:"), 2)

    def test_low_half_cap_and_wording_unchanged(self):
        items = [{"priority": 2, "kind": "x",
                  "text": f"arrival {i}"} for i in range(10)]
        text, short = _attention_items(items)
        self.assertEqual(short, "8 items")
        self.assertIn("(+2 lower-priority items not shown)", text)

    def test_malformed_items_and_briefings_never_raise(self):
        # Malformed-input table: the renderer consumes
        # attention dicts built from Lua JSON; a bad shape
        # degrades, never raises, never repr-dumps.
        cases = [
            None, "nope", 42, [None, "x", 7],
            [{"priority": "high", "text": None}],
            [{"priority": True, "text": "bool priority"}],
            [{"priority": 1, "text": "ok", "briefing": "nope"}],
            [{"priority": 1, "text": "ok",
              "briefing": {"what": {"nested": 1},
                           "wiki": "not-a-list"}}],
            [{"priority": 1, "text": "ok",
              "briefing": {"what": "real",
                           "wiki": [None, {"slug": 5},
                                    {"slug": "Still"}]}}],
            [{"priority": 1, "text": "ok",
              "briefing": {"kind": 7, "what": "real"}}],
        ]
        for case in cases:
            text, short = _attention_items(case)
            self.assertIsInstance(text, str)
            self.assertIsInstance(short, str)
        text, _ = _attention_items(cases[-2])
        self.assertIn("Briefing: real", text)
        self.assertIn("/v1/wiki/Still", text)


def _sections(attention_tokens=0, other_tokens=0):
    return [
        {"name": "header", "text": "Fort, 340-01-01 (tick 1).",
         "priority": 99, "cut": None},
        {"name": "attention",
         "text": "Attention: " + "x" * (attention_tokens * 3),
         "priority": 99, "cut": None},
        {"name": "status", "text": "Population: 25 citizens.",
         "priority": 99, "cut": None},
        {"name": "units", "text": "x" * (other_tokens * 3),
         "priority": 10, "cut": lambda: "Units: compacted."},
        {"name": "stocks",
         "text": "Stocks: drink 50, food 10 total "
                 "(edible raw 5).\nmore",
         "priority": 70,
         "cut": lambda: "Stocks: drink 50, food 10 total "
                        "(edible raw 5)."},
        {"name": "buildings", "text": "Buildings: Still #1.\nmore",
         "priority": 50, "cut": lambda: "Buildings: Still #1."},
        {"name": "placement",
         "text": "Placement (verified free + reachable):\n"
                 "  workshop 3x3: (10,10,65).",
         "priority": 55,
         "cut": lambda: "Placement (verified free + "
                        "reachable):\n  workshop 3x3: (10,10,65)."},
        {"name": "jobs", "text": "Jobs: 3 active.\nmore",
         "priority": 55, "cut": lambda: "Jobs: 3 active."},
        {"name": "dig", "text": "Dig: site (1,2,3)\nmore",
         "priority": 50, "cut": lambda: "Dig: site (1,2,3)"},
    ]


CRITICAL = ("stocks", "buildings", "placement", "jobs", "dig")


class TestFitNeverDrop(unittest.TestCase):
    def test_aggressive_compaction_keeps_critical_compact(self):
        # Past COMPACTION_TOKENS the old fit dropped every
        # cuttable section: only header/attention/status
        # survived — the exact live shape. Now the critical
        # core survives compacted, units still drops.
        kept, cuts = TokenAccountant().fit(
            _sections(other_tokens=120000))
        names = [s["name"] for s in kept]
        for name in CRITICAL:
            self.assertIn(name, names)
        self.assertNotIn("units", names)
        self.assertTrue(any(c.startswith("COMPACTION:")
                            for c in cuts))
        by_name = {s["name"]: s["text"] for s in kept}
        self.assertIn("drink 50", by_name["stocks"])
        self.assertIn("(10,10,65)", by_name["placement"])

    def test_attention_floor_over_target_keeps_critical(self):
        # Attention floor alone over target: the first pass
        # compacts everything else; critical sections must
        # survive in compact form, not drop.
        kept, _cuts = TokenAccountant().fit(
            _sections(attention_tokens=40000))
        names = [s["name"] for s in kept]
        for name in CRITICAL:
            self.assertIn(name, names)

    def test_second_pass_never_drops_critical(self):
        # Compacted forms still over target + floor fits: the
        # second pass drops units, never the critical core.
        sections = _sections()
        sections[3] = {"name": "units",
                       "text": "x" * (40000 * 3), "priority": 10,
                       "cut": lambda: "y" * (35000 * 3)}
        kept, _cuts = TokenAccountant().fit(sections)
        names = [s["name"] for s in kept]
        self.assertNotIn("units", names)
        for name in CRITICAL:
            self.assertIn(name, names)

    def test_protected_cut_returning_empty_keeps_first_line(self):
        sections = _sections(attention_tokens=35000,
                             other_tokens=40000)
        for s in sections:
            if s["name"] in CRITICAL:
                s["cut"] = lambda: ""
        kept, _cuts = TokenAccountant().fit(sections)
        by_name = {s["name"]: s["text"] for s in kept}
        for name in CRITICAL:
            self.assertIn(name, by_name)
            self.assertNotIn("\nmore", by_name[name])

    def test_assemble_flood_keeps_critical_sections(self):
        # End to end through assemble(): 60 loop blocks (P1,
        # the planner's live shape) plus a minimal fort state.
        # Every critical section is present in the snapshot.
        state = {
            "status": {"focus": "dwarfmode/Default",
                       "year_tick": 1000, "date": "340-01-01",
                       "citizens": 25, "paused": True},
            "stocks": {"drink_units": 50, "food_units": 10,
                       "edible_raw_units": 5},
            "buildings": {"list": []},
            "units": {"citizens": [], "ghosts": [],
                      "hostiles": []},
            "jobs": {"list": [], "manager_orders": []},
        }
        loops = [{"action": f"build_workshop_{i}",
                  "site": [i, 90, 65],
                  "reason": "no verified site"} for i in range(60)]
        placement = {"workshop": [
            {"pos": [10, 10, 65], "kind": "workshop",
             "width": 3, "height": 3, "reachable": True,
             "why": "free + reachable"}]}
        snap = assemble(state, store=None, loops=loops,
                        placement=placement)
        for name in CRITICAL:
            self.assertIn(name, snap["sections"], name)
        self.assertIn("drink 50", snap["sections"]["stocks"])
        self.assertIn("(10,10,65)", snap["sections"]["placement"])
        self.assertIn("more items not shown",
                      snap["sections"]["attention"])


STATE = {
    "status": {"focus": "dwarfmode/Default", "year_tick": 1000,
               "date": "125-04-15", "citizens": 5, "drink": 100},
    "stocks": {"drink_units": 100},
    "buildings": {"list": []},
    "units": {"citizens": [], "ghosts": []},
}
SNAP = {"text": "snap text", "tokens": 1, "sections": {},
        "wire_tokens": 1, "tick": 1000, "cuts": [],
        "suggestion": "", "cost": {}}


class _CaptureHandler:
    def __init__(self):
        self.status = None
        self.wfile = io.BytesIO()

    def send_response(self, status):
        self.status = status

    def send_header(self, _name, _value):
        pass

    def end_headers(self):
        pass

    @property
    def payload(self):
        return json.loads(self.wfile.getvalue().decode())


class _StubDaemon:
    def __init__(self, tmp, loop_paused=True, age_s=0.0):
        self.store = Store(Path(tmp) / "world.db")
        self.planner = None
        self._sites_cache = []
        self._sites_cache_at = time.monotonic()
        self._placement_cache = {}
        self._trading_cache = None
        self._ghosts_cache = []
        self._farm_plan = None
        self._loop_paused = loop_paused
        self._dig_site = None
        self._gather_box = None
        self._gather_brewable_unmarked = None
        self._last_http_snapshot = {
            "snap": dict(SNAP), "tick": 1000, "loop_tick": 5,
            "assembled_at": time.monotonic() - age_s}

    def get_placement(self, kind, width, height):
        raise AssertionError("get_placement must not run")


class TestStaleCacheGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._patchers = []
        self.collect_calls = 0

    def tearDown(self):
        for p in self._patchers:
            p.stop()
        self.tmp.cleanup()

    def _patch_collect(self):
        def _collect(_client):
            self.collect_calls += 1
            return dict(STATE)

        for target, kw in (
                (observe_mod, {"side_effect": _collect}),
                (read_safety_mod,
                 {"side_effect": lambda _c, fn: fn()})):
            name = "collect" if target is observe_mod \
                else "paused_read"
            patcher = mock.patch.object(target, name, **kw)
            patcher.start()
            self._patchers.append(patcher)
        spy = mock.patch.object(
            assembler_mod, "assemble",
            side_effect=lambda state, **kw: dict(SNAP))
        spy.start()
        self._patchers.append(spy)

    def _ctx(self, daemon, lock=None):
        return ServerContext(
            bus=EventBus(), client=object(), poller=None,
            daemon=daemon, token="x" * 32,
            rpc_lock=lock or threading.RLock(),
            started=time.monotonic(), allow_raw_actions=False,
            spatial_cache={"areas": None, "survey": None})

    def test_age_helper_malformed_table(self):
        self.assertIsNone(_snapshot_cache_age_s(None))
        self.assertIsNone(_snapshot_cache_age_s("nope"))
        self.assertIsNone(_snapshot_cache_age_s({}))
        self.assertIsNone(_snapshot_cache_age_s(
            {"assembled_at": "soon"}))
        self.assertIsNone(_snapshot_cache_age_s(
            {"assembled_at": True}))
        self.assertTrue(_snapshot_cache_stale(None))
        self.assertTrue(_snapshot_cache_stale({}))
        fresh = {"assembled_at": time.monotonic()}
        self.assertFalse(_snapshot_cache_stale(fresh))
        old = {"assembled_at":
               time.monotonic() - SNAPSHOT_CACHE_MAX_AGE_S - 1}
        self.assertTrue(_snapshot_cache_stale(old))

    def test_fresh_cache_served_without_collect(self):
        self._patch_collect()
        daemon = _StubDaemon(self.tmp.name, age_s=45.0)
        handler = _CaptureHandler()
        routes_observe.snapshot(self._ctx(daemon), handler, {},
                                "/v1/snapshot", None)
        self.assertEqual(handler.status, 200)
        self.assertFalse(handler.payload["fresh"])
        self.assertEqual(self.collect_calls, 0)

    def test_stale_cache_fresh_collects_and_restashes(self):
        # The 889.6 s live shape: past the bound the route
        # collects current state instead of re-serving the
        # duplicate tick, and restashes the cache so the
        # prompt route answers again.
        self._patch_collect()
        daemon = _StubDaemon(self.tmp.name, age_s=889.6)
        handler = _CaptureHandler()
        routes_observe.snapshot(self._ctx(daemon), handler, {},
                                "/v1/snapshot", None)
        self.assertEqual(handler.status, 200)
        self.assertTrue(handler.payload["fresh"])
        self.assertEqual(self.collect_calls, 1)
        self.assertFalse(_snapshot_cache_stale(
            daemon._last_http_snapshot))

    def test_stale_cache_lock_held_503_retryable(self):
        # Loop running, tick in flight (lock held): the stale
        # fetch 503s COLLECT_IN_PROGRESS instead of serving the
        # duplicate — distinguishable from warming (no detail).
        self._patch_collect()
        daemon = _StubDaemon(self.tmp.name, loop_paused=False,
                             age_s=889.6)
        lock = threading.RLock()
        lock.acquire()
        result = {}
        try:
            def _run():
                handler = _CaptureHandler()
                routes_observe.snapshot(
                    self._ctx(daemon, lock), handler, {},
                    "/v1/snapshot", None)
                result["handler"] = handler

            th = threading.Thread(target=_run, daemon=True)
            th.start()
            th.join(timeout=5.0)
        finally:
            lock.release()
        self.assertFalse(th.is_alive())
        self.assertEqual(result["handler"].status, 503)
        self.assertEqual(
            result["handler"].payload["error"]["code"],
            "COLLECT_IN_PROGRESS")
        self.assertEqual(self.collect_calls, 0)

    def test_prompt_route_stale_503_no_snapshot(self):
        daemon = _StubDaemon(self.tmp.name, age_s=889.6)
        handler = _CaptureHandler()
        routes_decider.decider_prompt(
            self._ctx(daemon), handler, {},
            "/v1/decider/prompt", None)
        self.assertEqual(handler.status, 503)
        err = handler.payload["error"]
        self.assertEqual(err["code"], "NO_SNAPSHOT")
        self.assertTrue(err["detail"]["stale"])
        self.assertGreaterEqual(
            err["detail"]["snapshot_age_s"], 889.0)

    def test_prompt_route_fresh_cache_carries_age(self):
        daemon = _StubDaemon(self.tmp.name, age_s=45.0)
        handler = _CaptureHandler()
        routes_decider.decider_prompt(
            self._ctx(daemon), handler, {},
            "/v1/decider/prompt", None)
        self.assertEqual(handler.status, 200)
        self.assertGreaterEqual(
            handler.payload["snapshot_age_s"], 45.0)
        self.assertLess(handler.payload["snapshot_age_s"], 120.0)
        # RR4-7: every served prompt carries its measured
        # token budget by part, within both budgets.
        budget = handler.payload["prompt_budget"]
        self.assertTrue(budget["within_catalog_budget"])
        self.assertTrue(budget["within_prompt_budget"])
        self.assertGreater(
            budget["parts"]["catalog"]["accountant_tokens"], 0)


if __name__ == "__main__":
    unittest.main()
