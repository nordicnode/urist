"""LLM death cause: the model learns WHY a dwarf died.

Fix 1 — the assembler's death line carries the Store's diagnosed
cause (``cause=<diagnosis>``); an undiagnosed death renders
without inventing one; a malformed row never raises.
Fix 2 — a recent diagnosed death is a priority-1 attention item
(kind ``unit_death``) carrying the cause, with the ``unit_death``
briefing attached (which names /v1/memory/why/<unit_id>).
Fix 3 — the decider's prompt lists /v1/memory/why/<unit_id> among
its valid query routes, and the live-prompt strip mirror agrees
with the prompt (so the live prompt still strips the whole query
paragraph); the route itself answers for a dead unit and fails
cleanly (404/400) for a living/unknown/non-integer one.
"""

import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import attention as at  # noqa: E402
from dfagent_harness.assembler import _events, assemble  # noqa: E402
from dfagent_harness.decision_llm import (  # noqa: E402
    SYSTEM_PROMPT, _LIVE_PROMPT_STRIPS, live_system_prompt)
from dfagent_harness.events import EventBus  # noqa: E402
from dfagent_harness.server.context import ServerContext  # noqa: E402
from dfagent_harness.server.routes_journal import memory_why  # noqa: E402
from dfagent_harness.store import Store, diagnose_death  # noqa: E402
from wiki_fixture import WikiFixtureMixin  # noqa: E402


class _CaptureHandler:
    """A fake BaseHTTPRequestHandler: _json/_error write here."""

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


class _StubDetector:
    def __init__(self, arrivals=None):
        self.arrivals = arrivals or []


def _state(tick=200000, year=125, citizens=((97, 97, 175),
                                            (96, 96, 175))):
    """Two citizens (one would fire the last-living-citizen item)."""
    return {
        "status": {"year_tick": tick, "year": year},
        "units": {
            "citizens": [{"id": i + 1, "pos": list(p)}
                         for i, p in enumerate(citizens)],
            "hostiles": [],
        },
        "stocks": {"drink_units": 50, "food_units": 50},
    }


def _death_event(uid, tick=200000, name="Urist McUrist"):
    return {"type": "unit_death", "severity": "warning",
            "tick": tick, "year": 125,
            "data": {"unit_id": uid, "name": name,
                     "citizen": True, "race": "DWARF",
                     "pos": [97, 97, 175]}}


def _thirst_cause():
    cause, _ref = diagnose_death(
        101, [{"tick": 1, "thirst": 25000, "hunger": 0,
               "sleepiness": 0, "wounds": []}])
    return cause


#: Absolute tick for the fixture state (125, year_tick 200000).
_NOW_ABS = 125 * 403200 + 200000


def _death_row(uid, tick=_NOW_ABS - 1000, cause=None, fort="",
               name=None):
    row = {"unit_id": uid, "tick": tick,
           "cause": cause if cause is not None else _thirst_cause(),
           "history_ref": "1", "fort": fort}
    if name is not None:
        row["name"] = name
    return row


class TestDeathLineRenders(WikiFixtureMixin, unittest.TestCase):
    """Fix 1: the diagnosed cause on the assembled death line."""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()
        super().tearDown()

    def _seed(self, uid, cause):
        self.store.record_death(_NOW_ABS - 1000, uid, cause, "1")

    def test_thirst_hunger_wounds_render_cause(self):
        cases = [
            (101, _thirst_cause(), "died of thirst"),
            (102, diagnose_death(
                102, [{"tick": 1, "thirst": 0, "hunger": 45000,
                       "sleepiness": 0, "wounds": []}])[0],
             "died of hunger"),
            (103, diagnose_death(
                103, [{"tick": 1, "thirst": 0, "hunger": 0,
                       "sleepiness": 0,
                       "wounds": [{"part": "arm"}]}])[0],
             "died of wounds"),
            (104, diagnose_death(
                104, [{"tick": 1, "thirst": 74184, "hunger": 0,
                       "sleepiness": 0, "wounds": [],
                       "mood": 5, "mood_name": "Melancholy"}])[0],
             "while insane"),
        ]
        for uid, cause, kind in cases:
            with self.subTest(kind=kind):
                self._seed(uid, cause)
                snap = assemble(
                    _state(), store=self.store,
                    detector=_StubDetector(),
                    events=[_death_event(uid)])
                line = snap["sections"]["events"]
                self.assertIn(f"unit_id={uid}", line)
                self.assertIn(f"cause={cause}", line)

    def test_undiagnosed_death_invents_no_cause(self):
        snap = assemble(_state(), store=self.store,
                        detector=_StubDetector(),
                        events=[_death_event(999)])
        self.assertIn("unit_id=999", snap["sections"]["events"])
        self.assertNotIn("cause=", snap["sections"]["events"])

    def test_malformed_death_rows_never_raise(self):
        # Non-dict rows, a non-dict data, a str/bool unit_id, a
        # non-dict deaths map — all degrade to the current line.
        snap = assemble(
            _state(), store=None, detector=_StubDetector(),
            events=[None, "junk",
                    {"type": "unit_death", "data": "not-a-dict"},
                    {"type": "unit_death",
                     "data": {"unit_id": "101"}},
                    {"type": "unit_death",
                     "data": {"unit_id": True}},
                    _death_event(101)])
        self.assertIn("unit_id=101", snap["sections"]["events"])
        self.assertNotIn("cause=", snap["sections"]["events"])
        text, _short = _events([_death_event(101)],
                               deaths_by_unit="junk")
        self.assertIn("unit_id=101", text)
        self.assertNotIn("cause=", text)

    def test_other_fort_row_supplies_no_cause(self):
        # A same-unit-id row from another fort must not supply the
        # cause on this fort's death line (unit ids repeat across
        # forts); the own-fort row does. Unattributed rows fail
        # open (covered by test_thirst_hunger_wounds_render_cause,
        # whose seed carries no fort).
        self.store.record_death(_NOW_ABS - 1000, 101,
                                _thirst_cause(), "1",
                                fort="region2-00125-04-01")
        snap = assemble(_state(), store=self.store,
                        detector=_StubDetector(),
                        events=[_death_event(101)],
                        fort_save_dir="gen2-region7-00332-01-15")
        self.assertNotIn("cause=", snap["sections"]["events"])
        self.store.record_death(_NOW_ABS - 1000, 101,
                                _thirst_cause(), "1",
                                fort="gen2-region7-00332-01-15")
        snap = assemble(_state(), store=self.store,
                        detector=_StubDetector(),
                        events=[_death_event(101)],
                        fort_save_dir="gen2-region7-00332-01-15")
        self.assertIn(f"cause={_thirst_cause()}",
                      snap["sections"]["events"])

    def test_death_in_attention_with_briefing(self):
        # The same snapshot that renders the cause on the death
        # line also surfaces the death in Attention, with the
        # unit_death briefing attached.
        self._seed(101, _thirst_cause())
        snap = assemble(_state(), store=self.store,
                        detector=_StubDetector(),
                        events=[_death_event(101)],
                        fort_save_dir="")
        attention = snap["sections"]["attention"]
        self.assertIn("DEATH: Urist McUrist (unit 101)", attention)
        self.assertIn("died of thirst", attention)
        self.assertIn("/v1/memory/why/101", attention)
        self.assertIn("Briefing: A dwarf has died.", attention)

    def test_name_enriched_from_state_dead_list(self):
        # No death event: the name still resolves from the
        # state's dead list (the dead unit is gone from the
        # living lists, but the collect still names it).
        self._seed(101, _thirst_cause())
        state = _state()
        state["units"]["dead"] = [{"id": 101,
                                   "name": "Urist McUrist"}]
        snap = assemble(state, store=self.store,
                        detector=_StubDetector(), events=[],
                        fort_save_dir="")
        self.assertIn("DEATH: Urist McUrist (unit 101)",
                      snap["sections"]["attention"])


class TestDeathAttention(WikiFixtureMixin, unittest.TestCase):
    """Fix 2: a recent death is a unit_death attention item."""

    def _items(self, deaths, **kwargs):
        return at.build_attention(_state(), _StubDetector([]),
                                  deaths=deaths, **kwargs)

    def _death_items(self, deaths, **kwargs):
        return [it for it in self._items(deaths, **kwargs)
                if it.get("kind") == "unit_death"]

    def test_death_item_carries_cause_and_briefing(self):
        items = self._death_items([_death_row(101)])
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["priority"], 1)
        self.assertEqual(item["unit_id"], 101)
        self.assertIn("died of thirst", item["text"])
        self.assertIn("/v1/memory/why/101", item["text"])
        briefing = item.get("briefing")
        self.assertIsInstance(briefing, dict)
        self.assertEqual(briefing.get("kind"), "unit_death")
        self.assertIn("died", briefing.get("what", ""))

    def test_name_used_when_known_else_bare_unit_id(self):
        named = self._death_items([_death_row(101, name="Urist")])
        self.assertIn("Urist (unit 101)", named[0]["text"])
        # No name, no dwarf claim: the Store row carries no
        # race, and the scratch fort's recent deaths were
        # crundles, not citizens.
        unnamed = self._death_items([_death_row(101)])
        self.assertIn("DEATH: unit 101 —", unnamed[0]["text"])
        self.assertNotIn("dwarf", unnamed[0]["text"])

    def test_unknown_cause_row_renders_not_invents(self):
        row = _death_row(
            101, cause="unknown cause — no need at threshold, "
                       "no wounds in the last sample")
        items = self._death_items([row])
        self.assertEqual(len(items), 1)
        self.assertIn("unknown cause", items[0]["text"])

    def test_stale_future_and_other_fort_deaths_absent(self):
        cases = [
            ("stale (20 days ago)",
             _death_row(101, tick=_NOW_ABS - 20 * 1200)),
            ("future", _death_row(101, tick=_NOW_ABS + 1200)),
            ("other fort",
             _death_row(101, fort="region2-00125-04-01")),
        ]
        for label, row in cases:
            with self.subTest(label=label):
                items = self._death_items(
                    [row], fort_save_dir="gen2-region7-00332-01-15")
                self.assertEqual(items, [], label)

    def test_same_fort_backup_row_counts(self):
        row = _death_row(101, fort="gen2-region7-00332-01-15-dup")
        items = self._death_items(
            [row], fort_save_dir="gen2-region7-00332-01-15")
        self.assertEqual(len(items), 1)

    def test_malformed_rows_skipped_never_raise(self):
        rows = [None, "junk", {"unit_id": "101", "tick": 1,
                                "cause": "died of thirst"},
                {"unit_id": True, "tick": 1, "cause": "died of thirst"},
                {"unit_id": 101, "tick": "1", "cause": "died of thirst"},
                {"unit_id": 101, "tick": 1},
                {"unit_id": 101, "tick": 1, "cause": ""},
                {"unit_id": 101, "tick": 1, "cause": "   "},
                _death_row(101)]
        items = self._death_items(rows)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["unit_id"], 101)

    def test_no_clock_abstains(self):
        state = {"status": {}, "units": {"citizens": [], "hostiles": []}}
        items = at.build_attention(state, _StubDetector([]),
                                   deaths=[_death_row(101)])
        self.assertEqual(
            [it for it in items if it.get("kind") == "unit_death"],
            [])

    def test_more_than_five_deaths_overflow(self):
        rows = [_death_row(100 + i, tick=_NOW_ABS - 100 - i)
                for i in range(6)]
        items = self._items(rows)
        deaths = [it for it in items if it.get("kind") == "unit_death"]
        overflow = [it for it in items
                    if it.get("kind") == "deaths_overflow"]
        self.assertEqual(len(deaths), at.MAX_DEATH_ITEMS)
        self.assertEqual(len(overflow), 1)
        self.assertIn("1 more died recently", overflow[0]["text"])
        # Most recent first.
        self.assertEqual(deaths[0]["unit_id"], 100)


class TestDeciderMemoryWhyRoute(unittest.TestCase):
    """Fix 3: the decider may query /v1/memory/why/<unit_id>."""

    def test_prompt_lists_memory_why_route(self):
        self.assertIn("/v1/memory/why/<unit_id>", SYSTEM_PROMPT)

    def test_prompt_and_strip_mirror_agree(self):
        # The live-prompt strips must match the prompt verbatim,
        # or the live prompt keeps a stale query paragraph.
        for src, _replacement in _LIVE_PROMPT_STRIPS:
            self.assertIn(src, SYSTEM_PROMPT,
                          f"strip no longer matches prompt: "
                          f"{src[:60]!r}")

    def test_live_prompt_still_strips_query_paragraph(self):
        prompt = live_system_prompt()
        self.assertNotIn("/v1/memory/why", prompt)
        self.assertNotIn("/v1/wiki", prompt)


class TestMemoryWhyRoute(WikiFixtureMixin, unittest.TestCase):
    """Fix 3: the route answers for a dead unit, fails cleanly
    for a living/unknown/non-integer one (real handler, seeded
    Store — the route's contract is unchanged)."""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")
        self.store.record_death(_NOW_ABS - 1000, 101,
                                _thirst_cause(), "1")
        daemon = type("StubDaemon", (), {"store": self.store})()
        self.ctx = ServerContext(
            bus=EventBus(), client=None, poller=None,
            daemon=daemon, token="<redacted>",
            rpc_lock=threading.RLock(),
            started=time.monotonic(), allow_raw_actions=False)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()
        super().tearDown()

    def _call(self, path):
        handler = _CaptureHandler()
        memory_why(self.ctx, handler, {}, path, None)
        return handler

    def test_dead_unit_returns_diagnosis(self):
        handler = self._call("/v1/memory/why/101")
        self.assertEqual(handler.status, 200)
        payload = handler.payload
        self.assertEqual(payload["unit_id"], 101)
        self.assertIn("died of thirst", payload["answer"])
        self.assertIn("died of thirst",
                      payload["death"]["cause"])

    def test_living_unit_fails_cleanly_404(self):
        handler = self._call("/v1/memory/why/102")
        self.assertEqual(handler.status, 404)
        self.assertEqual(handler.payload["error"]["code"], "NOT_FOUND")

    def test_unknown_unit_fails_cleanly_404(self):
        handler = self._call("/v1/memory/why/99999")
        self.assertEqual(handler.status, 404)

    def test_non_integer_id_fails_cleanly_400(self):
        handler = self._call("/v1/memory/why/abc")
        self.assertEqual(handler.status, 400)
        self.assertEqual(handler.payload["error"]["code"],
                         "BAD_REQUEST")


if __name__ == "__main__":
    unittest.main()
