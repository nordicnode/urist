"""justice-probe-timeout: bounded probe counts, window-aware
event diffing, truncation surfacing, and collect resilience.

Offline only: fabricated sections + a fake collect client +
Lua source-shape pins (no Lua interpreter in the test env —
the live section_ms A/B is the coordinator's, per
proof/justice-probe-timeout/PROOF.md).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import attention as at  # noqa: E402
from dfagent_harness.justice import (  # noqa: E402
    detect_new_crimes,
    justice_event,
    justice_snapshot_lines,
    parse_justice_probe,
    summarize_case,
)
from dfagent_harness.observe import collect  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LUA = ROOT / "src" / "dfagent_harness" / "lua"


def _crime(cid, sentenced=False, **over):
    crime = {"id": cid, "mode": 5, "criminal": 1, "accused": None,
             "victim": None, "incident_id": cid,
             "flags": {"sentenced": sentenced,
                       "needs_trial": True, "discovered": True},
             "witnesses": [{"witness_id": 3}],
             "witness_count": 1,
             "punishment": {"hammerstrikes": 0, "prison_time": 1,
                            "flags": {}}}
    crime.update(over)
    return crime


def _counts(crimes_shown=0, crimes_total=0, open_total=0,
            incidents_shown=0, incidents_total=0,
            incidents_matched=None, punishments_shown=0,
            punishments_total=0):
    if incidents_matched is None:
        incidents_matched = incidents_shown
    return {
        "crimes_total": crimes_total,
        "crimes_open_total": open_total,
        "crimes_shown": crimes_shown,
        "incidents_total": incidents_total,
        "incidents_matched": incidents_matched,
        "incidents_shown": incidents_shown,
        "punishments_total": punishments_total,
        "punishments_shown": punishments_shown,
        "crimes_truncated": crimes_shown < crimes_total,
        "incidents_truncated": incidents_shown < incidents_total,
        "punishments_truncated":
            punishments_shown < punishments_total,
    }


def _section(crimes=(), incidents=(), punishments=(), counts=None,
             **over):
    section = {"justice_active": True, "crimes": list(crimes),
               "incidents": list(incidents),
               "punishments": list(punishments),
               "officers": {"LAW_ENFORCEMENT": [{"id": 1}]},
               "guard": {"squad_count": 1}}
    if counts is not None:
        section["counts"] = counts
    section.update(over)
    return section


def _state(section):
    return {"status": {"year_tick": 100, "year": 341},
            "units": {"citizens": [
                {"id": 1, "name": "Urist", "pos": [1, 1, 1]},
                {"id": 2, "name": "Datan", "pos": [2, 2, 1]}],
                "hostiles": []},
            "buildings": {"list": []},
            "justice": section}


class TestCountsParse(unittest.TestCase):
    def test_truncated_counts_round_trip(self):
        crimes = [_crime(900), _crime(901, sentenced=True)]
        section = _section(
            crimes=crimes,
            counts=_counts(crimes_shown=2, crimes_total=5000,
                           open_total=250,
                           incidents_total=90000))
        parsed = parse_justice_probe(section)
        self.assertEqual(parsed["counts"]["crimes_total"], 5000)
        self.assertEqual(parsed["counts"]["crimes_open_total"], 250)
        self.assertTrue(parsed["counts"]["crimes_truncated"])
        self.assertTrue(parsed["counts"]["incidents_truncated"])
        self.assertFalse(parsed["counts"]["punishments_truncated"])

    def test_old_section_counts_synthesised(self):
        # No counts block: lists were complete, open total is
        # the open crimes carried, nothing truncated.
        section = _section(crimes=[_crime(0), _crime(1, True),
                                   _crime(2)])
        parsed = parse_justice_probe(section)
        counts = parsed["counts"]
        self.assertEqual(counts["crimes_total"], 3)
        self.assertEqual(counts["crimes_open_total"], 2)
        self.assertFalse(counts["crimes_truncated"])

    def test_malformed_counts_raise(self):
        base = _counts(crimes_shown=1, crimes_total=10,
                       open_total=5)
        cases = []
        bad = dict(base, crimes_shown=2)  # != records carried
        cases.append(bad)
        cases.append(dict(base, crimes_total=0))  # total < shown
        cases.append(dict(base, crimes_truncated=False))
        cases.append(dict(base, crimes_total=True))  # bool != int
        cases.append(dict(base, crimes_total=-1))
        cases.append(dict(base, crimes_open_total=99))  # > total
        # Below the 1 open crime actually carried.
        cases.append(dict(base, crimes_open_total=0))
        missing = dict(base)
        del missing["incidents_total"]
        cases.append(missing)
        cases.append("not-a-dict")
        cases.append([1, 2])
        for counts in cases:
            with self.subTest(counts=counts):
                section = _section(crimes=[_crime(1)],
                                   counts=counts)
                with self.assertRaises((ValueError, TypeError)):
                    parse_justice_probe(section)


class TestWitnessCounts(unittest.TestCase):
    def test_capped_witnesses_use_true_total(self):
        crime = _crime(7, witnesses=[{"witness_id": i}
                                     for i in range(20)],
                       witness_count=63)
        new = detect_new_crimes([], [crime])
        self.assertEqual(new[0]["witnesses"], 63)
        case = summarize_case(crime, [], [])
        self.assertEqual(case["witness_count"], 63)
        self.assertTrue(case["witnesses_truncated"])
        self.assertIn("63+ witness(es)", case["summary"])

    def test_witness_count_below_shown_is_malformed(self):
        crime = _crime(7, witness_count=0)  # 1 witness shown
        with self.assertRaises(ValueError):
            parse_justice_probe(_section(crimes=[crime]))
        with self.assertRaises(ValueError):
            parse_justice_probe(_section(crimes=[
                _crime(7, witness_count="many")]))


class TestWindowEventDiff(unittest.TestCase):
    def _truncated_state(self, ids, open_total=250, total=5000):
        crimes = [_crime(i) for i in ids]
        return _state(_section(
            crimes=crimes,
            counts=_counts(crimes_shown=len(crimes),
                           crimes_total=total,
                           open_total=open_total)))

    def test_reentering_old_crime_is_not_new(self):
        # Prev window truncated; curr shows an older open crime
        # (id 50) that re-entered as the backlog shrank, plus
        # the previously shown ones. No event.
        prev = self._truncated_state([900, 901])
        curr = self._truncated_state([50, 900, 901],
                                     open_total=249)
        events = justice_event(prev, curr)
        self.assertEqual(
            [e for e in events if e["kind"] == "crime"], [])

    def test_genuine_new_crime_above_max_fires(self):
        prev = self._truncated_state([900, 901])
        curr = self._truncated_state([50, 900, 901, 5000],
                                     open_total=250, total=5001)
        events = [e for e in justice_event(prev, curr)
                  if e["kind"] == "crime"]
        self.assertEqual([e["id"] for e in events], [5000])

    def test_untruncated_diff_unchanged(self):
        prev = _state(_section(crimes=[_crime(1)]))
        curr = _state(_section(crimes=[_crime(1), _crime(2)]))
        events = [e for e in justice_event(prev, curr)
                  if e["kind"] == "crime"]
        self.assertEqual([e["id"] for e in events], [2])

    def test_punishment_events_suppressed_after_truncation(self):
        pun = {"criminal": 9, "officer": 4, "beating": False,
               "hammer_strikes": 0, "prison_counter": 10,
               "chain": None, "victims": [2], "victim_count": 1}
        prev = _state(_section(
            punishments=[pun],
            counts=_counts(punishments_shown=1,
                           punishments_total=300)))
        curr = _state(_section(
            punishments=[dict(pun, criminal=10)],
            counts=_counts(punishments_shown=1,
                           punishments_total=299)))
        events = [e for e in justice_event(prev, curr)
                  if e["kind"] == "punishment"]
        self.assertEqual(events, [])
        # Untruncated: the same transition fires.
        prev2 = _state(_section(punishments=[pun]))
        curr2 = _state(_section(
            punishments=[dict(pun, criminal=10)]))
        events2 = [e for e in justice_event(prev2, curr2)
                   if e["kind"] == "punishment"]
        self.assertEqual(len(events2), 1)


class TestTruncationSurfacing(unittest.TestCase):
    def test_snapshot_line_carries_hidden_open_count(self):
        crimes = [_crime(900), _crime(901)]
        section = _section(
            crimes=crimes,
            counts=_counts(crimes_shown=2, crimes_total=5000,
                           open_total=250))
        lines = justice_snapshot_lines(_state(section))
        self.assertIn("248 older open case(s) not listed",
                      lines[0])
        self.assertIn("250 open in total", lines[0])
        # Second case line stays a plain case line (attention
        # maps lines[i] to the i-th open case).
        self.assertIn("Case 901", lines[1])
        self.assertNotIn("older open", lines[1])

    def test_attention_aggregate_item(self):
        crimes = [_crime(900)]
        section = _section(
            crimes=crimes,
            counts=_counts(crimes_shown=1, crimes_total=5000,
                           open_total=250,
                           punishments_total=300))
        items = at.build_attention(_state(section), None)
        aggregate = [i for i in items
                     if "not individually listed" in i["text"]]
        self.assertEqual(len(aggregate), 1)
        self.assertIn("249 older open case(s)", aggregate[0]["text"])
        self.assertIn("300 further active punishment(s)",
                      aggregate[0]["text"])
        self.assertEqual(aggregate[0]["priority"], 1)

    def test_no_aggregate_when_nothing_hidden(self):
        section = _section(crimes=[_crime(1)],
                           counts=_counts(crimes_shown=1,
                                          crimes_total=1,
                                          open_total=1))
        items = at.build_attention(_state(section), None)
        self.assertEqual(
            [i for i in items
             if "not individually listed" in i["text"]], [])


class _CollectClient:
    """Justice fails (timeout / ok=false / garbage); status ok."""

    def __init__(self, mode):
        self.mode = mode
        self.resets = 0

    def reset(self):
        self.resets += 1

    def get_version(self):
        return {"dwarf_fortress_version": "v0.47.05",
                "dfhack_version": "0.47.05-r8"}

    def run_lua_json(self, code, timeout=None):
        if "section = 'justice'" in code:
            if self.mode == "timeout":
                raise TimeoutError("RPC timed out after 30s")
            if self.mode == "garbage":
                return ["not", "an", "object"]
            return {"ok": False, "section": "justice",
                    "error": "boom"}
        return {"ok": True, "section": "status",
                "status": {"fort_name": "Test", "paused": True}}


class TestCollectResilience(unittest.TestCase):
    def test_justice_failure_never_loses_whole_collect(self):
        for mode in ("timeout", "error", "garbage"):
            with self.subTest(mode=mode):
                state = collect(_CollectClient(mode),
                                sections=("status", "justice"))
                self.assertIn("status", state)
                self.assertNotIn("justice", state)
                self.assertEqual(len(state["errors"]), 1)
                self.assertEqual(state["errors"][0]["section"],
                                 "justice")
                self.assertIn("probe_justice.lua",
                              state["meta"]["section_ms"])


class TestLuaSourceShape(unittest.TestCase):
    """Source pins: no Lua interpreter offline, so the bound
    itself is pinned by shape; equivalence of shown records
    is by construction (same record builders) and the live
    A/B verifies section_ms + counts on the fort."""

    def test_justice_probe_is_bounded(self):
        src = (LUA / "probe_justice.lua").read_text()
        for const in ("MAX_OPEN_CRIMES = 100",
                      "MAX_RECENT_CRIMES = 50",
                      "MAX_INCIDENTS = 300",
                      "MAX_PUNISHMENTS = 200",
                      "MAX_WITNESSES = 20"):
            self.assertIn(const, src)
        # Lean selection passes: one field read per history
        # element, full records only for the selected window.
        self.assertIn("pcall(read_sentenced, c)", src)
        self.assertIn("pcall(read_link, inc)", src)
        self.assertIn("shown_crime_ids[crime_id]", src)
        # Explicit dropped-history counts.
        for field in ("crimes_total", "crimes_open_total",
                      "incidents_total", "incidents_matched",
                      "punishments_total", "crimes_truncated",
                      "incidents_truncated",
                      "punishments_truncated", "witness_count",
                      "victim_count"):
            self.assertIn(field, src)

    def test_stocks_memoisation_present(self):
        src = (LUA / "stocks.lua").read_text()
        self.assertIn("citizen_cache[holder.id]", src)
        self.assertIn("wagon_cache[hb.id]", src)
        self.assertIn("armor_level_cache[subtype]", src)


if __name__ == "__main__":
    unittest.main()
