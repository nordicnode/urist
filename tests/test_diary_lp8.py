"""LP-8 diary fixes (2026-11-30): the three defects in the diary
feed/prompt path, each pinned by a test that fails without the fix.

1. Contradictory 129-05-18 entry: the stock_low food event at tick
   155058 said 0 while the ledger said food 17, and the prompt
   handed the model both ("Ran out: the last of the food ran out
   today." + "Ledger: ... food: 17"). The entry wrote both halves
   ("holds seventeen units of food, though the last of it ran out").
   The feed now reconciles alerts against the ledger, and the
   validator catches pronoun "ran out" claims the old regex missed.
2. Feed staleness: relation states and Store names were read from
   the latest sample overall — a mood first recorded AFTER the day
   end leaked into the day's feed, and a death was named from a
   sample recorded after the day. Both are now day-bounded. The
   dead-absent and baby-never-mood behaviour (landed by e9dcd51)
   is pinned as regression cover.
3. Feed-too-thin skips after a restart (journal.db diary_errors
   3696/3698): the day is skipped silently. The fix leaves a dated
   GAP marker naming what was missing, in the rebuild's "GAP — "
   format, so the reader sees the hole instead of silence.

Rewind: entries past the rewind date are void (void_entries_after);
re-reaching a date overwrites its old entry (write_entry replaces
by date) and the prompt never sees entries dated today or later
(recent_entries filters them) — both pinned here.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import diary, dwarves  # noqa: E402

DAY = 154800  # 129-05-18, year-local day start
YEAR = 129
ABS = YEAR * 403200


class FakeStore:
    """Minimal Store stand-in: trends + deaths + unit history."""

    def __init__(self):
        self._trends = {}
        self._deaths = []
        self._units = {}

    def add_trend(self, metric, tick, value):
        self._trends.setdefault(metric, []).append((tick, value))

    def trend_samples(self, metric):
        return sorted(self._trends.get(metric, []))

    def add_death(self, tick, unit_id, cause, history_ref=""):
        self._deaths.append({"tick": tick, "unit_id": unit_id,
                             "cause": cause,
                             "history_ref": history_ref})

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


def _logem_store(food=17, drink=25):
    """Logem alone on 129-05-18, ledger food/drink as given."""
    store = FakeStore()
    for tick in (DAY, DAY + 1199):
        store.add_unit(101, tick, name="Logem Uzolònul",
                       profession="Miner", mood=-1, mood_name="none",
                       stress_level=90000, stress_category=0,
                       needs=[], wounds=[{"id": 1}], job="",
                       relations=[])
    for metric, value in (("drink", drink), ("food", food),
                          ("wood", 85), ("stone", 0),
                          ("population", 1)):
        store.add_trend(metric, DAY, value)
        store.add_trend(metric, DAY + 1199, value)
    return store


def _prompt_text(feed):
    return "\n".join(m["content"]
                     for m in diary.diary_prompt(feed))


def _feed_summary(food_end=17, drink_end=25):
    return {"summary": {
        "stocks_start": {"food": food_end, "drink": drink_end,
                         "wood": 85, "stone": 0},
        "stocks_end": {"food": food_end, "drink": drink_end,
                       "wood": 85, "stone": 0, "population": 1},
        "decisions": [], "observations": [], "deaths": [],
        "arrivals": 0},
        "dwarves": [], "group_counts": []}


class TestStockAlertReconciliation(unittest.TestCase):
    def test_zero_alert_dropped_when_ledger_nonzero(self):
        kept, dropped = diary._reconcile_stock_alerts(
            {"stocks_end": {"food": 17}},
            [{"kind": "food", "units": 0}])
        self.assertEqual(kept, [])
        self.assertEqual(dropped, [{"kind": "food", "alert_units": 0,
                                    "ledger_end": 17,
                                    "reason":
                                        "ledger contradicts alert"}])
        # A float ledger end contradicts exactly as an int does
        # (the Store returns floats for stocks in one path).
        kept, dropped = diary._reconcile_stock_alerts(
            {"stocks_end": {"food": 17.0}},
            [{"kind": "food", "units": 0}])
        self.assertEqual(kept, [])
        self.assertEqual(dropped[0]["ledger_end"], 17.0)

    def test_zero_alert_kept_when_ledger_zero(self):
        kept, dropped = diary._reconcile_stock_alerts(
            {"stocks_end": {"food": 0}},
            [{"kind": "food", "units": 0}])
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped, [])

    def test_zero_alert_kept_when_ledger_unknown(self):
        # No ground truth for the stock: no call, keep the alert.
        kept, dropped = diary._reconcile_stock_alerts(
            {"stocks_end": {}},
            [{"kind": "food", "units": 0}])
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped, [])

    def test_low_alert_kept(self):
        # An intraday dip the stock later recovered from is not
        # a contradiction: only the zero claim is reconciled.
        kept, dropped = diary._reconcile_stock_alerts(
            {"stocks_end": {"food": 17}},
            [{"kind": "food", "units": 2}])
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped, [])

    def test_malformed_alerts(self):
        # Any function parsing untrusted input gets a
        # malformed-input table: every malformed alert is dropped
        # and recorded, never rendered, and never crashes the feed.
        cases = [
            None, "food", 0, [],
            {}, {"kind": "food"}, {"kind": "food", "units": "0"},
            {"kind": "food", "units": True},
            {"kind": "food", "units": 0.0},
            {"kind": "gold", "units": 0},
            {"units": 0},
        ]
        for alert in cases:
            with self.subTest(alert=alert):
                kept, dropped = diary._reconcile_stock_alerts(
                    {"stocks_end": {"food": 17}}, [alert])
                self.assertEqual(kept, [])
                self.assertEqual(len(dropped), 1)
                self.assertEqual(dropped[0]["reason"],
                                 "malformed alert")

    def test_0518_reproduction_no_ran_out_in_prompt(self):
        """The live 05-18 rows, reproduced: the stock_low food-0
        event at tick 155058 (events.jsonl, year 129) plus the
        planner's "food 0u" decision (journal.db 1317/1268),
        against the ledger's food 17 (diary.md line 4167). The
        prompt must carry exactly one food claim: the ledger's."""
        journal = FakeJournal()
        journal.add_decision(
            155058, "gather plants for food (trend critical)",
            reason="food 0u, 0.0 days left (critical <= 7) and no "
                   "kitchen — gather surface shrubs for raw food now",
            action="designate_gather")
        with tempfile.TemporaryDirectory() as d:
            row = {"seq": 1, "id": "evt-x", "type": "stock_low",
                   "severity": "critical", "urgency": "immediate",
                   "tick": 155058, "year": 129, "source": "poll",
                   "data": {"kind": "food", "units": 0,
                            "threshold": 15}}
            Path(d, "events.jsonl").write_text(
                json.dumps(row) + "\n")
            feed = diary.build_diary_feed(
                _logem_store(), journal, DAY, "Erushtathtat", YEAR,
                state_dir=d)
        text = _prompt_text(feed)
        self.assertNotIn("Ran out", text)
        self.assertIn("food: 17", text)
        self.assertEqual(feed.get("dropped_stock_alerts"), [
            {"kind": "food", "alert_units": 0, "ledger_end": 17,
             "reason": "ledger contradicts alert"}])

    def test_true_zero_still_renders_ran_out(self):
        with tempfile.TemporaryDirectory() as d:
            row = {"seq": 1, "id": "evt-x", "type": "stock_low",
                   "severity": "critical", "urgency": "immediate",
                   "tick": 155058, "year": 129, "source": "poll",
                   "data": {"kind": "food", "units": 0,
                            "threshold": 15}}
            Path(d, "events.jsonl").write_text(
                json.dumps(row) + "\n")
            feed = diary.build_diary_feed(
                _logem_store(food=0), FakeJournal(), DAY,
                "Erushtathtat", YEAR, state_dir=d)
        self.assertIn("Ran out: the last of the food ran out today.",
                      _prompt_text(feed))
        self.assertNotIn("dropped_stock_alerts", feed)


class TestValidatorPronounRanOut(unittest.TestCase):
    def test_literal_0518_sentence_rejected(self):
        feed = _feed_summary()
        body = ("Logem Uzolònul ate today. The store still holds "
                "seventeen units of food, though the last of it "
                "ran out according to the event log. He gathered "
                "plants for food himself, since there was no able "
                "worker left for the task at all today.")
        with self.assertRaisesRegex(
                ValueError, "food ran out but the feed says food 17"):
            diary._validate_ai_entry(body, feed)

    def test_pronoun_variants_rejected(self):
        cases = [
            "The last of the drink ran out today.",
            "We had seventeen units of food and then the last of "
            "it ran out.",
            "Wood ran out during the night, or so the record says.",
            "The store held drink, but the last of it ran out.",
        ]
        for sentence in cases:
            with self.subTest(sentence=sentence):
                body = sentence + " " + (
                    "Logem kept working through the day, gathering "
                    "what he could from the stores and the yard.")
                # The message differs by which check fires (the
                # old adjacent-word regex says "no drink left",
                # the new sentence check says "drink ran out"),
                # so assert the rejection, not the wording.
                with self.assertRaises(ValueError):
                    diary._validate_ai_entry(body, _feed_summary())

    def test_true_zero_passes(self):
        feed = _feed_summary(food_end=0)
        body = ("The last of the food ran out today, and Logem "
                "went hungry. He gathered plants for food himself, "
                "since there was no able worker left for the task "
                "at all today, and waited for the next day.")
        self.assertEqual(diary._validate_ai_entry(body, feed), body)

    def test_no_stock_word_passes(self):
        # "Ran out" with no stock in the sentence is not a stock
        # claim: the entry may say a dwarf ran out of the room.
        feed = _feed_summary()
        body = ("Logem ran out of the workshop to the yard and "
                "back again, restless all day. He gathered plants "
                "for food himself, since there was no able worker "
                "left for the task at all today.")
        self.assertEqual(diary._validate_ai_entry(body, feed), body)

    def test_unknown_stock_passes(self):
        feed = {"summary": {"stocks_start": {}, "stocks_end": {},
                             "decisions": [], "observations": [],
                             "deaths": [], "arrivals": 0},
                "dwarves": [], "group_counts": []}
        body = ("The last of the food ran out today, or so the "
                "record says. Logem gathered plants for food "
                "himself, since there was no able worker left for "
                "the task at all today, and waited.")
        self.assertEqual(diary._validate_ai_entry(body, feed), body)


class TestFeedDayBound(unittest.TestCase):
    def test_relation_state_not_from_after_day_end(self):
        """A relation's mood from the NEXT day must not leak into
        this day's feed: Atis is calm in-day, "fey" the next day.
        The feed used to take the latest sample overall."""
        rel = [{"unit_id": 102, "type": "friend", "name": "Atis",
                "in_fort": True, "histfig_id": 5}]
        soc = [{"unit_id": 102, "name": "Atis", "in_fort": True,
                "love": 50, "meet_count": 10, "histfig_id": 5}]
        store = _logem_store()
        # Rebuild Logem's samples with the relation attached.
        store._units[101] = []
        for tick in (DAY, DAY + 1199):
            store.add_unit(101, tick, name="Logem Uzolònul",
                           profession="Miner", mood=-1,
                           mood_name="none", stress_category=0,
                           needs=[], wounds=[{"id": 1}], job="",
                           relations=rel, social=soc)
        store.add_unit(102, DAY + 100, name="Atis",
                       profession="Miner", mood=-1, mood_name="none",
                       stress_category=3, needs=[], wounds=[],
                       job="", relations=[], social=[])
        store.add_unit(102, DAY + 2400, name="Atis",
                       profession="Miner", mood=0, mood_name="fey",
                       stress_category=3, needs=[], wounds=[],
                       job="", relations=[], social=[])
        feed = diary.build_diary_feed(store, FakeJournal(), DAY,
                                      "E", YEAR)
        rec = [r for r in feed["dwarves"]
               if r["name"] == "Logem Uzolònul"][0]
        self.assertEqual(
            [t.get("mood") for t in rec.get("social") or []],
            ["none"])
        self.assertNotIn("fey", _prompt_text(feed))

    def test_death_not_named_from_post_day_sample(self):
        """A death is named only when the record had the name by
        the day end: the victim's only full sample is after it."""
        store = _logem_store()
        store.add_death(ABS + DAY + 500, 103, "starved")
        store.add_unit(103, DAY + 2400, name="Ghost Name",
                       profession="Miner", mood=-1, mood_name="none",
                       stress_category=3, needs=[], wounds=[],
                       job="", relations=[])
        feed = diary.build_diary_feed(store, FakeJournal(), DAY,
                                      "E", YEAR)
        self.assertEqual(
            [d.get("name") for d in feed["summary"]["deaths"]],
            [None])
        self.assertNotIn("Ghost Name", _prompt_text(feed))

    def test_dead_dwarf_absent_day_after_death(self):
        store = _logem_store()
        store.add_death(ABS + DAY - 500, 104, "fell")
        store.add_unit(104, DAY - 1200, name="Dead Dwarf",
                       profession="Miner", mood=-1, mood_name="none",
                       stress_category=3, needs=[], wounds=[],
                       job="", relations=[])
        feed = diary.build_diary_feed(store, FakeJournal(), DAY,
                                      "E", YEAR)
        names = [r["name"] for r in feed["dwarves"]]
        self.assertNotIn("Dead Dwarf", names)
        subjects = [t.get("subject") for t in feed["threads"]]
        self.assertNotIn("Dead Dwarf", subjects)
        self.assertNotIn("Dead Dwarf", _prompt_text(feed))

    def test_baby_never_gets_mood(self):
        """Atîs (a baby) was written as "in a strange mood" in
        the live feed. A minor's record reports no mood, in the
        full feed, in the lite feed, and in the prompt."""
        store = _logem_store()
        for tick in (DAY, DAY + 1199):
            store.add_unit(105, tick, name="Atis Baby",
                           profession="Dwarven Baby", mood=0,
                           mood_name="fey", stress_category=3,
                           needs=[], wounds=[], job="",
                           relations=[])
        feed = diary.build_diary_feed(store, FakeJournal(), DAY,
                                      "E", YEAR)
        baby = [r for r in feed["dwarves"]
                if r["name"] == "Atis Baby"]
        self.assertEqual(len(baby), 1)
        self.assertEqual(baby[0]["mood"], "none")
        self.assertNotIn("in a fey mood", _prompt_text(feed))
        # Lite shape (units_lite.lua carries profession + mood):
        # no full sample in the day, so the lite path runs.
        lite = FakeStore()
        lite.add_unit(105, DAY - 5000, name="Atis Baby",
                      profession="Dwarven Baby", mood=-1,
                      mood_name="none", stress_category=3, needs=[],
                      wounds=[], job="", relations=[])
        lite.add_unit(105, DAY + 500, profession="Dwarven Baby",
                      mood=0, mood_name="fey", stress_category=3,
                      needs=[], wounds=[], job="", relations=[],
                      thirst=0)
        lite.add_unit(101, DAY - 5000, name="Logem Uzolònul",
                      profession="Miner", mood=-1, mood_name="none",
                      stress_category=0, needs=[], wounds=[],
                      job="", relations=[])
        lite.add_unit(101, DAY + 500, profession="Miner", mood=-1,
                      mood_name="none", stress_category=0, needs=[],
                      wounds=[], job="", relations=[], thirst=0)
        for metric, value in (("drink", 25), ("food", 17),
                              ("population", 2)):
            lite.add_trend(metric, DAY, value)
            lite.add_trend(metric, DAY + 1199, value)
        lite_feed = diary.build_diary_feed(lite, FakeJournal(), DAY,
                                           "E", YEAR)
        self.assertFalse(lite_feed.get("feed_fresh"))
        baby_lite = [r for r in lite_feed["dwarves"]
                     if r["name"] == "Atis Baby"]
        self.assertEqual(len(baby_lite), 1)
        self.assertEqual(baby_lite[0]["mood"], "none")


class TestFeedFreshnessHoles(unittest.TestCase):
    """LP-8 residual holes (2026-12-12): stale curr listed as
    today, population inflated by ever-sampled uids, baby mood
    through the lite shape, malformed death rows."""

    def test_stale_curr_dwarf_not_listed_as_today(self):
        # Logem sampled in-day; Stale Dwarf's last full sample is
        # 3 days before the day (dead without a death row yet /
        # departed). Old code listed them alive with that mood.
        store = _logem_store()
        store.add_unit(106, DAY - 3 * 1200, name="Stale Dwarf",
                       profession="Miner", mood=0, mood_name="fey",
                       stress_category=3, needs=[], wounds=[],
                       job="", relations=[])
        feed = diary.build_diary_feed(store, FakeJournal(), DAY,
                                      "E", YEAR)
        names = [r["name"] for r in feed["dwarves"]]
        self.assertIn("Logem Uzolònul", names)
        self.assertNotIn("Stale Dwarf", names)
        self.assertNotIn("in a fey mood", _prompt_text(feed))

    def test_population_not_inflated_by_ever_sampled(self):
        # Trend population is 1 (Logem); a dwarf sampled in a
        # previous year on the same year-day must not inflate it.
        store = _logem_store()
        store.add_unit(107, (YEAR - 1) * 403200 + DAY + 10,
                       name="Last Year", profession="Miner",
                       mood=-1, mood_name="none", stress_category=3,
                       needs=[], wounds=[], job="", relations=[])
        feed = diary.build_diary_feed(store, FakeJournal(), DAY,
                                      "E", YEAR)
        self.assertEqual(feed["population"], 1)
        self.assertNotIn("unnamed_citizens", feed)

    def test_baby_mood_stripped_in_lite_without_profession(self):
        # Lite latest carries mood but NO profession; the full
        # sample says Dwarven Baby. Old lite path kept the mood.
        store = FakeStore()
        store.add_unit(105, DAY - 5000, name="Atis Baby",
                       profession="Dwarven Baby", mood=-1,
                       mood_name="none", stress_category=3, needs=[],
                       wounds=[], job="", relations=[])
        store.add_unit(105, DAY + 500, mood=0, mood_name="fey",
                       stress_category=3, wounds=[], job="",
                       thirst=0)
        store.add_unit(101, DAY - 5000, name="Logem Uzolònul",
                       profession="Miner", mood=-1,
                       mood_name="none", stress_category=0, needs=[],
                       wounds=[], job="", relations=[])
        store.add_unit(101, DAY + 500, mood=-1, mood_name="none",
                       stress_category=0, wounds=[], job="",
                       thirst=0)
        for metric, value in (("drink", 25), ("food", 17),
                              ("population", 2)):
            store.add_trend(metric, DAY, value)
            store.add_trend(metric, DAY + 1199, value)
        feed = diary.build_diary_feed(store, FakeJournal(), DAY,
                                      "E", YEAR)
        baby = [r for r in feed["dwarves"]
                if r["name"] == "Atis Baby"]
        self.assertEqual(len(baby), 1)
        self.assertEqual(baby[0]["mood"], "none")
        subjects = [t.get("subject") for t in feed["threads"]
                    if t.get("kind") == "strange_mood"]
        self.assertNotIn("Atis Baby", subjects)

    def test_dead_uids_malformed_rows(self):
        store = FakeStore()
        for tick, uid in ((True, 1), (DAY, True), ("x", 2),
                          (1.5, 3), (None, 4), (DAY, "5"),
                          (ABS + DAY, 6), (ABS + DAY + 9999, 7)):
            store.add_death(tick, uid, "x")
        store._deaths.append("junk")
        store._deaths.append(None)
        self.assertEqual(
            diary._dead_uids(store, ABS + DAY + 1199), {6})

    def test_is_minor_variants(self):
        for prof in ("Dwarven Baby", "Dwarven Child", "Baby",
                     "child", " dwarven  baby ", "Human Child"):
            self.assertTrue(
                dwarves.is_minor({"profession": prof}), prof)
        for prof in ("Miner", "Babyface", "", None, 5, True):
            self.assertFalse(
                dwarves.is_minor({"profession": prof}), prof)
        self.assertFalse(dwarves.is_minor(None))
        self.assertFalse(dwarves.is_minor({}))

    def test_record_citizens_malformed_identity(self):
        rows = []

        class _Store:
            def record_unit_history(self, tick, uid, **fields):
                rows.append((tick, uid, fields))

        dwarves.record_citizens(_Store(), 100, [
            {"id": True, "name": "Bool"},
            {"id": "7", "name": "Str"},
            {"name": "NoId"},
            {"id": 8, "name": 5, "profession": ["x"],
             "mood": True, "mood_name": 9},
            {"id": 9, "name": "Real", "profession": "Miner",
             "mood": 0, "mood_name": "fey"},
        ])
        self.assertEqual([r[1] for r in rows], [8, 9])
        self.assertEqual(rows[0][2]["name"], "")
        self.assertEqual(rows[0][2]["profession"], "")
        self.assertEqual(rows[0][2]["mood"], -1)
        self.assertEqual(rows[0][2]["mood_name"], "none")
        self.assertEqual(rows[1][2]["mood_name"], "fey")


class TestGapMarker(unittest.TestCase):
    def _refused_feed(self):
        """The 3696/3698 shape: the daemon restarted, the store
        holds no samples for the day, the journal holds no
        decisions for it, and the stocks are the trend only."""
        store = FakeStore()
        store.add_trend("drink", DAY - 50000, 25)
        store.add_trend("food", DAY - 50000, 17)
        feed = diary.build_diary_feed(store, FakeJournal(), DAY,
                                      "E", YEAR)
        self.assertFalse(diary.feed_is_writable(feed)[0])
        return feed

    def test_detail_names_every_missing_anchor(self):
        detail = diary.feed_gap_detail(self._refused_feed())
        for phrase in ("no fresh per-dwarf record",
                       "no usable lite record",
                       "no decisions", "no fresh stocks"):
            self.assertIn(phrase, detail)

    def test_marker_written_dated_and_named(self):
        feed = self._refused_feed()
        summary = feed["summary"]
        with tempfile.TemporaryDirectory() as d:
            diary.write_gap_marker(
                d, summary, diary.feed_gap_detail(feed))
            text = Path(d, "diary.md").read_text()
        self.assertIn("## 129-05-18 — 18th of Malachite, 129", text)
        self.assertIn("GAP — no diary entry for this day:", text)
        self.assertIn("no fresh per-dwarf record", text)
        self.assertIn("no decisions", text)

    def test_real_entry_replaces_marker(self):
        feed = self._refused_feed()
        summary = feed["summary"]
        with tempfile.TemporaryDirectory() as d:
            diary.write_gap_marker(
                d, summary, diary.feed_gap_detail(feed))
            self.assertIn("GAP —",
                          Path(d, "diary.md").read_text())
            diary.write_entry(d, {**summary,
                                  "fort_name": "E",
                                  "deaths": [], "decisions": [],
                                  "events": [], "observations": [],
                                  "distress": [], "arrivals": 0,
                                  "threats": 0,
                                  "stocks_start": {"drink": 25},
                                  "stocks_end": {"drink": 25}})
            text = Path(d, "diary.md").read_text()
        self.assertNotIn("GAP —", text)
        self.assertEqual(text.count("## 129-05-18"), 1)

    def test_failure_reason_names_stage_and_message(self):
        self.assertEqual(
            diary.failure_reason(RuntimeError("model down"),
                                 "write"),
            "the diary writer failed: model down")
        self.assertEqual(
            diary.failure_reason(
                IndexError("tuple index out of range"), "feed"),
            "the day's feed could not be built: "
            "tuple index out of range")
        # Only the first line: a traceback never lands in a marker.
        self.assertEqual(
            diary.failure_reason(
                ValueError("bad output\nTraceback (most recent "
                           "call last):\n  File \"x\", line 1"),
                "write"),
            "the diary writer failed: bad output")
        # An empty message still names something.
        self.assertEqual(
            diary.failure_reason(RuntimeError(), "write"),
            "the diary writer failed: RuntimeError")
        # A long message is capped.
        long = diary.failure_reason(ValueError("x" * 500), "write")
        self.assertTrue(len(long) <= len("the diary writer "
                                         "failed: ") + 200)

    def test_failure_marker_written_dated_and_named(self):
        feed = self._refused_feed()
        summary = feed["summary"]
        reason = diary.failure_reason(
            RuntimeError("model down"), "write")
        with tempfile.TemporaryDirectory() as d:
            path = diary.write_failure_marker(d, summary, reason)
            self.assertIsNotNone(path)
            text = Path(d, "diary.md").read_text()
            entries = diary.parse_entries(text)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["date"], "129-05-18")
        self.assertIn("GAP — no diary entry for this day:", text)
        self.assertIn("the diary writer failed: model down", text)
        self.assertIn("The entry could not be written", text)
        # A marker carries no ledger line.
        self.assertEqual(diary.ledger_stocks(entries[0]["body"]),
                         ({}, {}))

    def test_failure_marker_never_overwrites_real_entry(self):
        # A failure after the entry landed (e.g. the HTML render
        # raising) must not replace the entry with a marker.
        feed = self._refused_feed()
        summary = feed["summary"]
        with tempfile.TemporaryDirectory() as d:
            diary.write_entry(d, {**summary,
                                  "fort_name": "E",
                                  "deaths": [], "decisions": [],
                                  "events": [], "observations": [],
                                  "distress": [], "arrivals": 0,
                                  "threats": 0,
                                  "stocks_start": {"drink": 25},
                                  "stocks_end": {"drink": 25}})
            before = Path(d, "diary.md").read_text()
            got = diary.write_failure_marker(
                d, summary, diary.failure_reason(
                    RuntimeError("model down"), "write"))
            after = Path(d, "diary.md").read_text()
        self.assertIsNone(got)
        self.assertEqual(before, after)
        self.assertNotIn("GAP —", after)

    def test_failure_marker_never_overwrites_existing_marker(self):
        # The first failure stands: a day is never marked twice.
        feed = self._refused_feed()
        summary = feed["summary"]
        with tempfile.TemporaryDirectory() as d:
            diary.write_gap_marker(
                d, summary, diary.feed_gap_detail(feed))
            before = Path(d, "diary.md").read_text()
            got = diary.write_failure_marker(
                d, summary, diary.failure_reason(
                    RuntimeError("model down"), "write"))
            after = Path(d, "diary.md").read_text()
        self.assertIsNone(got)
        self.assertEqual(before, after)
        self.assertIn("no fresh per-dwarf record", after)
        self.assertNotIn("model down", after)

    def test_ai_body_replaces_failure_marker(self):
        # A successful retry replaces the marker with the entry
        # (no duplicate): the AI write path stores through the
        # same _store_entry idempotence as the template path.
        feed = self._refused_feed()
        summary = feed["summary"]
        with tempfile.TemporaryDirectory() as d:
            diary.write_failure_marker(
                d, summary, diary.failure_reason(
                    RuntimeError("model down"), "write"))
            self.assertIn("GAP —",
                          Path(d, "diary.md").read_text())
            diary.write_ai_body(d, summary, "A real entry.\n")
            text = Path(d, "diary.md").read_text()
        self.assertNotIn("GAP —", text)
        self.assertIn("A real entry.", text)
        self.assertEqual(text.count("## 129-05-18"), 1)

    def test_marker_has_no_ledger_scan_back_skips_it(self):
        # The flatten scan-back (_last_published_moves) scans
        # back past flat ledgers; a marker carries no ledger, so
        # it must scan back past the marker too, to the earlier
        # day's move — the silently missing day is not invisible
        # twice over.
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "diary.md").write_text(
                "# Diary of E\n\n"
                "## 129-05-16 — 16th of Malachite, 129\n\n"
                "Drink: 28 -> 22 Food: 42 -> 36.\n\n"
                "A real entry.\n\n"
                "## 129-05-17 — 17th of Malachite, 129\n\n"
                "GAP — no diary entry for this day: the diary "
                "writer failed: model down. The entry could not "
                "be written, so nothing was invented to fill the "
                "day. A later entry for this date replaces this "
                "marker.\n")
            moves = diary._last_published_moves(d, "129-05-18")
        self.assertEqual(moves.get("drink"), (28, 22))
        self.assertEqual(moves.get("food"), (42, 36))

    def test_marker_excluded_from_todays_feed(self):
        # The recent-entries exclusion covers markers: a marker
        # for today never reaches today's prompt, while a marker
        # for a past day is carried as context — the model reads
        # that the previous day has no story, so it does not
        # invent one for it.
        with tempfile.TemporaryDirectory() as d:
            store = FakeStore()
            for tick in (DAY, DAY + 500):
                store.add_unit(101, tick, name="Logem Uzolònul",
                               profession="Miner", mood=-1,
                               mood_name="none", stress_category=0,
                               needs=[], wounds=[], job="",
                               relations=[])
            for metric, value in (("drink", 25), ("food", 17),
                                  ("population", 1)):
                store.add_trend(metric, DAY, value)
                store.add_trend(metric, DAY + 1199, value)
            (Path(d) / "diary.md").write_text(
                "# Diary of E\n\n"
                "## 129-05-16 — 16th of Malachite, 129\n\n"
                "A real entry.\n\n"
                "## 129-05-17 — 17th of Malachite, 129\n\n"
                "GAP — no diary entry for this day: the diary "
                "writer failed: model down.\n\n"
                "## 129-05-18 — 18th of Malachite, 129\n\n"
                "GAP — no diary entry for this day: the diary "
                "writer failed: model down again.\n")
            feed = diary.build_diary_feed(
                store, FakeJournal(), DAY, "E", YEAR, state_dir=d)
        dates = [e["date"] for e in feed["recent_entries"]]
        self.assertIn("129-05-17", dates)
        self.assertNotIn("129-05-18", dates)
        marker = [e for e in feed["recent_entries"]
                  if e["date"] == "129-05-17"][0]
        self.assertTrue(marker["body"].startswith("GAP —"))


def _diary_text(entries):
    """diary.md text from [(date, date_words, body)]."""
    out = "# Diary of Erushtathtat\n\n"
    for date, words, body in entries:
        out += f"## {date} — {words}\n\n{body}\n\n"
    return out


class TestVoidEntriesAfter(unittest.TestCase):
    def _diary(self, d):
        entries = [
            ("129-04-21", "21st of Slate, 129", "Old day."),
            ("129-04-22", "22nd of Slate, 129", "Rewind day."),
            ("129-04-23", "23rd of Slate, 129", "Run A day."),
            ("129-07-02", "2nd of Galena, 129", "Run A last day."),
        ]
        Path(d, "diary.md").write_text(_diary_text(entries))
        return d

    def test_voids_future_keeps_past_and_present(self):
        with tempfile.TemporaryDirectory() as d:
            self._diary(d)
            voided = diary.void_entries_after(
                d, "129-04-22",
                "fort rewound to the 129-04-22 save")
            self.assertEqual(voided, ["129-04-23", "129-07-02"])
            text = Path(d, "diary.md").read_text()
            self.assertIn("## 129-04-21", text)
            self.assertIn("## 129-04-22", text)
            self.assertNotIn("## 129-04-23", text)
            self.assertNotIn("## 129-07-02", text)
            self.assertNotIn("Run A day.", text)
            self.assertIn("entries after 129-04-22 were voided",
                          text)
            self.assertIn("fort rewound to the 129-04-22 save",
                          text)

    def test_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            self._diary(d)
            diary.void_entries_after(
                d, "129-04-22", "fort rewound to the 129-04-22 save")
            second = diary.void_entries_after(
                d, "129-04-22", "fort rewound to the 129-04-22 save")
            text = Path(d, "diary.md").read_text()
        self.assertEqual(second, [])
        self.assertEqual(
            text.count("entries after 129-04-22 were voided"), 1)

    def test_bad_date_raises(self):
        with tempfile.TemporaryDirectory() as d:
            self._diary(d)
            for bad in ("garbage", "", "129-04"):
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError):
                        diary.void_entries_after(d, bad, "x")
            # Nothing was voided by the refused calls.
            self.assertIn("## 129-07-02",
                          Path(d, "diary.md").read_text())

    def test_missing_diary_voids_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(
                diary.void_entries_after(d, "129-04-22", "x"), [])

    def test_rewrite_never_sees_future_entries(self):
        """The prompt's recent entries exclude today and later:
        rewriting 04-23 after the rewind never shows the model
        the run-A 04-23..07-02 entries."""
        with tempfile.TemporaryDirectory() as d:
            self._diary(d)
            store = FakeStore()
            for tick in (127200, 127200 + 1199):
                store.add_unit(101, tick, name="Logem Uzolònul",
                               profession="Miner", mood=-1,
                               mood_name="none", stress_category=0,
                               needs=[], wounds=[], job="",
                               relations=[])
            for metric, value in (("drink", 25), ("food", 17),
                                  ("population", 1)):
                store.add_trend(metric, 127200, value)
                store.add_trend(metric, 127200 + 1199, value)
            feed = diary.build_diary_feed(
                store, FakeJournal(), 127200, "Erushtathtat", YEAR,
                state_dir=d)
        dates = [e["date"] for e in feed["recent_entries"]]
        self.assertTrue(all(x < "129-04-23" for x in dates))
        self.assertNotIn("Run A day.", _prompt_text(feed))


if __name__ == "__main__":
    unittest.main()
