"""Offline tests for the M1 driver's diary helpers (scripts/).

The diary entry for an M1 day is built from the run's own record:
the model's decisions (as plain phrases), the start/end stocks
parsed from the run's snapshots, and the fort name from the
snapshot header. These helpers are pure functions on the driver's
own data — no game, no daemon — so they are tested here by loading
scripts/m1_driver.py directly.
"""

import importlib.util
import json
import sys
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

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dfagent_harness.catalog import catalog as build_catalog  # noqa: E402


class TestDiaryDecisionText(unittest.TestCase):
    def test_build_workshop(self):
        self.assertEqual(
            m1_driver.diary_decision_text(
                "build_workshop",
                {"kind": "still", "pos": [95, 108, 175]}),
            "build a still at (95, 108, 175)")

    def test_queue_job(self):
        self.assertEqual(
            m1_driver.diary_decision_text(
                "queue_job",
                {"job": "brew", "count": 5, "building_id": 8}),
            "queue brew x5 at building #8")

    def test_queue_job_names_workshop_when_kind_known(self):
        # The queue_job result detail carries the workshop kind
        # (actions.py); the phrase names it so the feed can group
        # queued jobs by workshop instead of a bare building #.
        self.assertEqual(
            m1_driver.diary_decision_text(
                "queue_job",
                {"job": "make_bed", "count": 1, "building_id": 7},
                workshop_kind="Carpenters"),
            "queue make_bed x1 at the Carpenters workshop #7")

    def test_labor_toggle(self):
        self.assertEqual(
            m1_driver.diary_decision_text(
                "labor_toggle",
                {"labor": "BREWER", "unit_name": "Olon",
                 "on": True}),
            "enable BREWER labor on Olon")

    def test_unmapped_action_returns_none(self):
        # A diary phrase must be a clean action phrase — the old
        # "name k=v" fallback leaked raw kwargs into the diary.
        # An unmapped action returns None and the caller skips it.
        self.assertIsNone(m1_driver.diary_decision_text(
            "appoint_noble", {"noble": "manager"}))

    def test_dig_to_completion_uses_start_coordinate(self):
        self.assertEqual(
            m1_driver.diary_decision_text(
                "dig_to_completion",
                {"box": [95, 95, 175, 95, 95, 175],
                 "mode": "down-stair"}),
            "dig a down-stair at (95, 95, 175)")

    def test_manager_order_create(self):
        self.assertEqual(
            m1_driver.diary_decision_text(
                "manager_order_create",
                {"job_type": "MakeBarrel", "amount": 5}),
            "order MakeBarrel x5 from the manager")

    def test_manager_order_remove(self):
        self.assertEqual(
            m1_driver.diary_decision_text(
                "manager_order_remove", {"order_id": 3}),
            "remove manager order #3")

    def test_deconstruct_building(self):
        self.assertEqual(
            m1_driver.diary_decision_text(
                "deconstruct_building", {"building_id": 8}),
            "deconstruct building #8")

    def test_designate_dig(self):
        self.assertEqual(
            m1_driver.diary_decision_text(
                "designate_dig",
                {"box": [90, 100, 175, 94, 104, 175], "mode": "dig"}),
            "dig at (90, 100, 175)")

    def test_build_farm_plot_uses_xyz(self):
        self.assertEqual(
            m1_driver.diary_decision_text(
                "build_farm_plot",
                {"x": 95, "y": 108, "z": 175, "width": 3, "height": 3}),
            "build a farm plot at (95, 108, 175)")


class TestParseSuggestion(unittest.TestCase):
    """The mock runs the snapshot's suggestion verbatim, so the
    parser must read the suggestion's PRIMARY action — the one the
    leading "Suggested action:" clause names first. The mock runs
    of 2026-11-27 drove task:brew three times on a fort with no
    still because the old unanchored regex matched the trailing
    brew-task clause of the still-build suggestion."""

    STILL = ("Suggested action: NO STILL EXISTS, so brewing is "
             "impossible until you build one. Build a still FIRST: "
             "build_workshop kind=still at 94, 107, 175 (a "
             "probe-verified free 3x3 site). If the build reports "
             "'site not free', gather the blocking plant or use the "
             "next free site. Only then run the brew task.")
    BREW = ("Suggested action: run the brew task "
            "(POST /v1/tasks/brew) — the fort is short on drink and "
            "brewing turns plants into drink.")
    BLOCKER = ("Suggested action: gather the brewing materials "
               "first — need 1 empty barrel for brew, have 0. Only "
               "then run the brew task (POST /v1/tasks/brew).")
    THREAT = ("Suggested action: query unit 123 to see what it is "
              "and where it is going — a demon is near the fort.")

    def test_still_build_suggestion_runs_the_build(self):
        # The trailing "Only then run the brew task" is a
        # subordinate mention; the primary explicit build with
        # its site is the runnable action (scripted baseline
        # could never start S0 without it, live 2026-12-14).
        self.assertEqual(
            m1_driver.parse_suggestion(self.STILL),
            ("action", "build_workshop",
             {"kind": "still", "pos": [94, 107, 175]}))

    def test_build_suggestion_without_site_is_none(self):
        # Live-observed 2026-12-14 wording (no site named):
        # build_workshop requires pos, so nothing runnable.
        text = ("Suggested action: NO STILL EXISTS, so brewing "
                "is impossible until you build one. Build a still "
                "FIRST: build_workshop kind=still (a "
                "probe-verified free 3x3 site). Only then run "
                "the brew task.")
        self.assertIsNone(m1_driver.parse_suggestion(text))

    def test_build_suggestion_malformed_site_is_none(self):
        for text in ("Suggested action: build_workshop kind=still "
                     "at x, y, z",
                     "Suggested action: build_workshop kind= at "
                     "1, 2, 3",
                     "Suggested action: build_workshop kind=still "
                     "at 1, 2"):
            self.assertIsNone(m1_driver.parse_suggestion(text))

    def test_brew_suggestion_runs_brew(self):
        self.assertEqual(m1_driver.parse_suggestion(self.BREW),
                         ("task", "brew"))

    def test_blocker_suggestion_names_no_task(self):
        self.assertIsNone(m1_driver.parse_suggestion(self.BLOCKER))

    def test_threat_suggestion_queries_the_unit(self):
        self.assertEqual(m1_driver.parse_suggestion(self.THREAT),
                         ("query", "/v1/unit/123"))

    def test_stockpile_and_farm_suggestions_run(self):
        # Live-observed 2026-12-14 season-baseline suggestions.
        self.assertEqual(
            m1_driver.parse_suggestion(
                "Suggested action: NO FOOD STOCKPILE EXISTS, so "
                "gathered food rots where it falls. Create one "
                "FIRST: create_stockpile category=food at 92, 87, "
                "176 (5x5) (food never spoils in a stockpile). "
                "Then gather/cook/brew as usual."),
            ("action", "create_stockpile",
             {"category": "food", "pos": [92, 87, 176]}))
        self.assertEqual(
            m1_driver.parse_suggestion(
                "Suggested action: NO FARM PLOT EXISTS, so the "
                "fort cannot grow its own food. Build a farm "
                "plot FIRST: build_farm_plot at 90, 90, 174 "
                "(3x3). Then run the farm task."),
            ("action", "build_farm_plot", {"x": 90, "y": 90, "z": 174}))
        self.assertIsNone(m1_driver.parse_suggestion(
            "Suggested action: create_stockpile category=food "
            "(no site named)"))

    def test_empty_suggestion_is_none(self):
        self.assertIsNone(m1_driver.parse_suggestion(None))
        self.assertIsNone(m1_driver.parse_suggestion(""))


class TestParseSnapshotStocks(unittest.TestCase):
    def test_full_section(self):
        sections = {
            "stocks": ("Stocks: drink 39, food 32, wood 124, stone 0, "
                       "brewable plants 33."),
            "status": ("Population: 7 citizens (0 idle, 0 wounded), "
                       "25 animals, 0 hostiles, 37 active units "
                       "(reconciled)."),
        }
        self.assertEqual(m1_driver.parse_snapshot_stocks(sections),
                         {"drink": 39, "food": 32, "wood": 124,
                          "stone": 0, "population": 7})

    def test_diffed_one_liner(self):
        # The snapshot diffs unchanged sections to one-liners, but
        # the parenthetical still carries the numbers.
        sections = {
            "stocks": ("stocks: unchanged (drink 35, food 32, "
                       "wood 124, stone 0, brewable plants 35)."),
            "status": "status: unchanged (7 citizens, 0 hostiles).",
        }
        self.assertEqual(m1_driver.parse_snapshot_stocks(sections),
                         {"drink": 35, "food": 32, "wood": 124,
                          "stone": 0, "population": 7})

    def test_empty_sections(self):
        self.assertEqual(m1_driver.parse_snapshot_stocks({}), {})
        self.assertEqual(m1_driver.parse_snapshot_stocks(None), {})


class TestParseSnapshotStocksText(unittest.TestCase):
    def test_full_stocks_line(self):
        # Run 064517 snap0: the log's snapshot records carry no
        # sections, so the retry must read the numbers out of the
        # rendered text.
        text = ("Erushtathtat, 125-04-01 (tick 101323) paused: True "
                "focus: dwarfmode/Default.\n\n"
                "Stocks: drink 38, food 32, wood 124, stone 0, "
                "brewable plants 38, empty barrels 2, food stacks 7.\n"
                "Population: 7 citizens (25 animals).")
        self.assertEqual(m1_driver.parse_snapshot_stocks_text(text),
                         {"drink": 38, "food": 32, "wood": 124,
                          "stone": 0, "population": 7})

    def test_empty_text(self):
        self.assertEqual(m1_driver.parse_snapshot_stocks_text(""), {})
        self.assertEqual(m1_driver.parse_snapshot_stocks_text(None),
                         {})


class TestDecisionPhraseFromLog(unittest.TestCase):
    def test_logged_phrase_preferred(self):
        rec = {"name": "queue_job",
               "params": {"job": "make_bed", "count": 1,
                          "building_id": 7},
               "phrase": ("queue make_bed x1 at the Carpenters "
                          "workshop #7"),
               "reason": "queued make_bed x1 on building #7"}
        self.assertEqual(
            m1_driver.decision_phrase_from_log(rec),
            "queue make_bed x1 at the Carpenters workshop #7")

    def test_queue_job_recovered_from_reason(self):
        # Run 064517's log has no params and no phrase — the
        # reason is the only record of the job, the count, and
        # the building. Without it every queue_job rendered as
        # "queue a job x1 at building #?" and deduped to one.
        rec = {"name": "queue_job", "params": None,
               "reason": ("queued make_barrel x4 on building #7 "
                          "(jobs [89, 90, 91, 92])")}
        self.assertEqual(
            m1_driver.decision_phrase_from_log(rec),
            "queue make_barrel x4 at building #7")

    def test_queue_job_from_params(self):
        rec = {"name": "queue_job",
               "params": {"job": "brew", "count": 2,
                          "building_id": 8},
               "reason": "queued brew x2 on building #8"}
        self.assertEqual(
            m1_driver.decision_phrase_from_log(rec),
            "queue brew x2 at building #8")

    def test_unmapped_action_returns_none(self):
        rec = {"name": "unknown_action", "params": {},
               "reason": "did something"}
        self.assertIsNone(m1_driver.decision_phrase_from_log(rec))


class TestParseFortName(unittest.TestCase):
    def test_full_header(self):
        snap = {"text": "Erushtathtat, 125-04-02 (tick 102033) "
                        "paused: True focus: dwarfmode/Default."}
        self.assertEqual(m1_driver.parse_fort_name(snap),
                         "Erushtathtat")

    def test_diffed_header(self):
        snap = {"text": "header: unchanged (Erushtathtat, 125-04-02)."}
        self.assertEqual(m1_driver.parse_fort_name(snap),
                         "Erushtathtat")

    def test_live_s2_name_round_trips(self):
        # The live S2 fort is "Mörulethad" (the game renders it
        # so — see the header-spelling test in test_diary.py).
        # The parse must carry the ö and the middle 'e'
        # through untouched, full header and diffed alike.
        full = {
            "text": "Mörulethad, 334-02-18 (tick 54557) "
            "paused: True focus: dwarfmode/Default."
        }
        self.assertEqual(m1_driver.parse_fort_name(full), "Mörulethad")
        diffed = {"text": "header: unchanged (Mörulethad, 334-02-18)."}
        self.assertEqual(m1_driver.parse_fort_name(diffed), "Mörulethad")

    def test_missing(self):
        self.assertEqual(m1_driver.parse_fort_name({}), "")
        self.assertEqual(m1_driver.parse_fort_name(None), "")


class TestSnapshotCitizens(unittest.TestCase):
    def test_full_units_section(self):
        snap = {"sections": {"units": {"citizens": [
            {"id": 1, "name": "Udil Testdwarf"},
            {"id": 2, "name": "Deduk Stakudunib"}]}}}
        self.assertEqual(
            [c["id"] for c in m1_driver._snapshot_citizens(snap)],
            [1, 2])

    def test_diffed_units_section_is_string(self):
        # 2026-11-27 (run #15): the final snapshot diffs the units
        # section to a one-liner STRING, and _snapshot_citizens
        # called .get on it — AttributeError killed the diary
        # write after the run had completed the day. A non-dict
        # units section carries no citizens.
        snap = {"sections": {"units": "units: unchanged (7 citizens)."}}
        self.assertEqual(m1_driver._snapshot_citizens(snap), [])

    def test_missing(self):
        self.assertEqual(m1_driver._snapshot_citizens({}), [])
        self.assertEqual(m1_driver._snapshot_citizens(None), [])
        self.assertEqual(
            m1_driver._snapshot_citizens({"sections": {}}), [])


class _StubDaemon:
    """Stands in for DaemonClient: post() captures the diary body,
    units_citizens() returns canned fresh records (or raises, to
    exercise the fallback). get() answers the pause read;
    stocks_fresh() returns canned fresh stocks (or raises);
    daemon_control() answers the loop state. status() raises: the
    pre-flight must never read the /v1/status lite cache (stale
    after a daemon restart — the run #17 false refusal)."""

    def __init__(self, fresh=None, fail_fresh=False, *, paused=True,
                 drink=38, loop_paused=True, fail_stocks=False):
        self.fresh = fresh or []
        self.fail_fresh = fail_fresh
        self.posted = []
        self.paused = paused
        self.drink = drink
        self.loop_paused = loop_paused
        self.fail_stocks = fail_stocks
        self.get_timeouts: list = []

    def get(self, path, timeout=120):
        self.get_timeouts.append((path, timeout))
        if path == "/v1/pause":
            return {"paused": self.paused}
        raise AssertionError(f"unexpected GET {path}")

    def stocks_fresh(self):
        if self.fail_stocks:
            raise RuntimeError("fresh stocks collect failed")
        return {"drink_units": self.drink}

    def daemon_control(self):
        return {"loop_paused": self.loop_paused}

    def status(self):
        raise AssertionError(
            "/v1/status must not be called by pre-flight (stale cache)")

    def units_citizens(self):
        if self.fail_fresh:
            raise RuntimeError("fresh collect failed")
        return self.fresh

    def post(self, path, body):
        self.posted.append((path, body))
        return {"ok": True, "date": "125-04-06", "path": "diary.md"}


def _fresh_citizen(uid, name):
    return {"id": uid, "name": name, "profession": "Brewer",
            "job": {"type": "CustomReaction"},
            "counters": {"hunger": 100, "thirst": 50,
                         "sleepiness": 0},
            "stress": {"level": 0, "category": 6},
            "wound_count": 0, "wounds": [],
            "needs": [{"name": "Drink", "strength": 10}],
            "relations": [{"type": "deity", "name": "Rakas"}],
            "mood": -1, "mood_name": "none"}


def _snap(units, date="125-04-06", tick=108000):
    return {"tick": tick, "date": date,
            "text": f"Erushtathtat, {date} ...",
            "sections": {
                "stocks": "Stocks: drink 68, food 25, wood 121, stone 0",
                "status": "7 citizens",
                "units": units,
            }}


class TestWriteDiaryFreshCitizens(unittest.TestCase):
    """_write_diary prefers fresh full citizen records for the
    diary feed's per-dwarf samples and falls back to the
    snapshot's citizens when the fresh fetch fails."""

    def _driver(self, daemon, snap0, citizens_start_fresh):
        drv = m1_driver.M1Driver.__new__(m1_driver.M1Driver)
        drv.args = SimpleNamespace(mock=False)
        drv.daemon = daemon
        drv.start_tick = 107000
        drv.snap0 = snap0
        drv.diary_decisions = []
        drv.citizens_start_fresh = citizens_start_fresh
        drv.tick_no = 9
        self._tmp = tempfile.TemporaryDirectory()
        drv.out = Path(self._tmp.name) / "log.jsonl"
        return drv

    def tearDown(self):
        if hasattr(self, "_tmp"):
            self._tmp.cleanup()

    def test_fresh_citizens_preferred(self):
        # The final snapshot's units section is diffed to a string
        # (the usual case) — it carries no citizens. The fresh
        # fetch is the only source of per-dwarf samples.
        fresh_end = [_fresh_citizen(5412, "Mestthos"),
                     _fresh_citizen(5410, "Olon")]
        fresh_start = [_fresh_citizen(5412, "Mestthos")]
        daemon = _StubDaemon(fresh=fresh_end)
        drv = self._driver(daemon, _snap("units: unchanged (7 "
                                         "citizens)."),
                           fresh_start)
        drv._write_diary(_snap("units: unchanged (7 citizens)."))
        self.assertEqual(len(daemon.posted), 1)
        path, body = daemon.posted[0]
        self.assertEqual(path, "/v1/control/diary")
        self.assertEqual([c["id"] for c in body["citizens"]],
                         [5412, 5410])
        self.assertEqual([c["id"] for c in body["citizens_start"]],
                         [5412])
        # The fresh records carry the fields the feed needs.
        self.assertEqual(body["citizens"][0]["mood"], -1)
        self.assertEqual(body["citizens"][0]["needs"][0]["name"],
                         "Drink")

    def test_fresh_fetch_failure_falls_back_to_snapshot(self):
        # When the fresh fetch fails, the snapshot's citizens are
        # the fallback (a full units section, as on the first tick).
        snap_units = {"citizens": [
            {"id": 1, "name": "Udil Testdwarf"},
            {"id": 2, "name": "Deduk Stakudunib"}]}
        snap0_units = {"citizens": [
            {"id": 1, "name": "Udil Testdwarf"}]}
        daemon = _StubDaemon(fail_fresh=True)
        drv = self._driver(daemon, _snap(snap0_units), None)
        drv._write_diary(_snap(snap_units))
        self.assertEqual(len(daemon.posted), 1)
        _, body = daemon.posted[0]
        self.assertEqual([c["id"] for c in body["citizens"]], [1, 2])
        self.assertEqual([c["id"] for c in body["citizens_start"]],
                         [1])


class TestPreflight(unittest.TestCase):
    """GUARD 3 decides on FRESH collects, never the snapshot text
    or the /v1/status lite cache. Run #17 (2026-11-27) was refused
    on a healthy fort ("drink 0 < 10 floor" + "citizens 0")
    because snap0 was assembled against stale store baselines from
    the previous daemon instance and the fallback to /v1/status
    returned the poller's lite zeros — the fort was actually drink
    38, 7 citizens, paused."""

    def _driver(self, daemon):
        drv = m1_driver.M1Driver.__new__(m1_driver.M1Driver)
        drv.args = SimpleNamespace(mock=True)
        drv.daemon = daemon
        drv.tick_no = 0
        drv.citizens_start_fresh = None
        self._tmp = tempfile.TemporaryDirectory()
        drv.out = Path(self._tmp.name) / "log.jsonl"
        return drv

    def tearDown(self):
        if hasattr(self, "_tmp"):
            self._tmp.cleanup()

    def _healthy(self, **kw):
        kw.setdefault("fresh", [_fresh_citizen(i, f"D{i}")
                                for i in range(7)])
        return _StubDaemon(**kw)

    def test_healthy_fort_passes_with_empty_snapshot(self):
        # The snapshot text is not consulted at all: an empty snap
        # passes on the fresh reads alone, and the fresh citizen
        # list is stashed for the diary's run-start sample.
        drv = self._driver(self._healthy())
        self.assertEqual(drv._preflight({}), [])
        self.assertEqual(len(drv.citizens_start_fresh), 7)

    def test_stale_zero_snapshot_passes_when_fresh_is_healthy(self):
        # The run #17 case: snap0's stale baselines say drink 0
        # and 0 citizens; the fresh collects say 38 and 7. Pass.
        snap = {"sections": {
            "stocks": "Stocks: drink 0, food 25, wood 121, stone 0",
            "status": "Population: 0 citizens (0 idle, 0 wounded), "
                      "0 animals, 0 hostiles",
        }}
        drv = self._driver(self._healthy())
        self.assertEqual(drv._preflight(snap), [])

    def test_genuinely_low_drink_refused_on_fresh_value(self):
        drv = self._driver(self._healthy(drink=5))
        failures = drv._preflight({})
        self.assertEqual(len(failures), 1)
        self.assertIn("drink 5 < 10", failures[0])
        self.assertIn("fresh collect", failures[0])

    def test_zero_citizens_refused_on_fresh_value(self):
        drv = self._driver(self._healthy(fresh=[]))
        failures = drv._preflight({})
        self.assertTrue(any("citizens 0" in f for f in failures))

    def test_fresh_collect_failure_is_unreadable_not_floor(self):
        # A failed fresh collect is reported as unreadable — never
        # as a floor failure on stale data.
        drv = self._driver(self._healthy(fail_stocks=True))
        failures = drv._preflight({})
        self.assertTrue(any("unreadable" in f for f in failures))
        self.assertFalse(any("floor" in f for f in failures))

    def test_unpaused_game_refused(self):
        drv = self._driver(self._healthy(paused=False))
        failures = drv._preflight({})
        self.assertTrue(any("not paused" in f for f in failures))

    def test_loop_running_refused(self):
        drv = self._driver(self._healthy(loop_paused=False))
        failures = drv._preflight({})
        self.assertTrue(any("loop not paused" in f for f in failures))

    def test_pause_read_timeout_survives_a_collect(self):
        # The pause read waits on rpc_lock, and a collect in flight
        # holds it longer than a short timeout: poller collects run
        # ~17 s and a full snapshot collect 26-63 s (measured live
        # 2026-12-06 on the scratch fort, default 10 s paused
        # interval). The old 15 s timeout starved 5/20 natural
        # reads and 3/3 reads fired inside a collect, refusing a
        # healthy fort as "game not paused (paused=None)". The
        # timeout matches the sibling fresh reads in this function
        # (stocks, citizens, 120 s); pin it, so a shorter timeout
        # cannot silently reintroduce the starvation.
        daemon = self._healthy()
        drv = self._driver(daemon)
        self.assertEqual(drv._preflight({}), [])
        pause_timeouts = [t for p, t in daemon.get_timeouts
                          if p == "/v1/pause"]
        self.assertEqual(pause_timeouts, [120])


class _PauseScriptDaemon:
    """Scripted daemon for verify_exit_pause: each attempt pops
    one (write, read) outcome pair. An outcome that is an
    Exception raises; a read outcome is returned as the
    /v1/pause body verbatim (so malformed bodies are testable).
    Records every (call, timeout) so the budget math is pinned.
    ``advance`` moves a fake clock the test injects as ``now``."""

    def __init__(self, script, clock=None, write_cost=0.0,
                 read_cost=0.0):
        self.script = list(script)
        self.clock = clock if clock is not None else [0.0]
        self.write_cost = write_cost
        self.read_cost = read_cost
        self.calls = []
        self._pending_read = None

    def set_paused(self, paused, timeout=120):
        self.calls.append(("set_paused", paused, timeout))
        cost = self.write_cost
        if isinstance(cost, list):
            cost = cost.pop(0)
        self.clock[0] += cost
        write, self._pending_read = self.script.pop(0)
        if isinstance(write, Exception):
            raise write
        return {"ok": True}

    def get(self, path, timeout=120):
        self.calls.append(("get", path, timeout))
        cost = self.read_cost
        if isinstance(cost, list):
            cost = cost.pop(0)
        self.clock[0] += cost
        read = self._pending_read
        if isinstance(read, Exception):
            raise read
        return read


class TestVerifyExitPause(unittest.TestCase):
    """Run-end pause verification (GUARD 3 at exit): the write and
    the read wait out a collect in flight (120 s, not the old
    15 s that starved behind rpc_lock), the whole sequence shares
    one 180 s budget, a verified-unpaused read earns a re-pause
    retry, and the three outcomes — verified_paused,
    verified_unpaused, unverifiable — are never conflated."""

    def test_verified_paused_first_attempt(self):
        daemon = _PauseScriptDaemon([(None, {"paused": True})])
        verdict = m1_driver.verify_exit_pause(daemon)
        self.assertEqual(verdict["verdict"], "verified_paused")
        self.assertEqual(verdict["attempts"], 1)
        self.assertIs(verdict["paused"], True)
        # Both calls get the full per-call pause timeout: it must
        # outlast a ~80 s collect holding rpc_lock.
        self.assertEqual(
            daemon.calls,
            [("set_paused", True, m1_driver.PAUSE_TIMEOUT_S),
             ("get", "/v1/pause", m1_driver.PAUSE_TIMEOUT_S)])
        self.assertEqual(m1_driver.PAUSE_TIMEOUT_S, 120)

    def test_unpaused_read_earns_repause_retry(self):
        daemon = _PauseScriptDaemon(
            [(None, {"paused": False}),
             (None, {"paused": True})])
        verdict = m1_driver.verify_exit_pause(daemon)
        self.assertEqual(verdict["verdict"], "verified_paused")
        self.assertEqual(verdict["attempts"], 2)
        self.assertEqual(
            [c[0] for c in daemon.calls],
            ["set_paused", "get", "set_paused", "get"])

    def test_verified_unpaused_after_retry(self):
        daemon = _PauseScriptDaemon(
            [(None, {"paused": False}),
             (None, {"paused": False})])
        verdict = m1_driver.verify_exit_pause(daemon)
        self.assertEqual(verdict["verdict"], "verified_unpaused")
        self.assertEqual(verdict["attempts"], 2)
        self.assertIs(verdict["paused"], False)

    def test_read_failure_is_unverifiable_not_unpaused(self):
        daemon = _PauseScriptDaemon(
            [(None, TimeoutError("timed out")),
             (None, TimeoutError("timed out"))])
        verdict = m1_driver.verify_exit_pause(daemon)
        self.assertEqual(verdict["verdict"], "unverifiable")
        self.assertIsNone(verdict["paused"])
        self.assertIn("timed out", verdict["detail"])

    def test_malformed_pause_bodies_are_unverifiable(self):
        # Untrusted-input table: only a real JSON bool is evidence.
        for body in ({"paused": None}, {"paused": "true"},
                     {"paused": 1}, {}, None, ["paused"]):
            with self.subTest(body=body):
                daemon = _PauseScriptDaemon(
                    [(None, body), (None, body)])
                verdict = m1_driver.verify_exit_pause(daemon)
                self.assertEqual(verdict["verdict"],
                                 "unverifiable")
                self.assertIsNone(verdict["paused"])

    def test_write_failure_still_reads_and_can_verify(self):
        daemon = _PauseScriptDaemon(
            [(RuntimeError("pause flag did not stick"),
              {"paused": True})])
        verdict = m1_driver.verify_exit_pause(daemon)
        self.assertEqual(verdict["verdict"], "verified_paused")
        self.assertIn("did not stick", verdict["detail"])

    def test_write_failure_plus_unpaused_read_is_unpaused(self):
        daemon = _PauseScriptDaemon(
            [(RuntimeError("boom"), {"paused": False}),
             (RuntimeError("boom"), {"paused": False})])
        verdict = m1_driver.verify_exit_pause(daemon)
        self.assertEqual(verdict["verdict"], "verified_unpaused")
        self.assertIn("boom", verdict["detail"])

    def test_unpaused_then_unreadable_is_unverifiable(self):
        # The re-pause was attempted but its outcome is unknown:
        # not "verified unpaused" (stale) and not paused.
        daemon = _PauseScriptDaemon(
            [(None, {"paused": False}),
             (None, TimeoutError("timed out"))])
        verdict = m1_driver.verify_exit_pause(daemon)
        self.assertEqual(verdict["verdict"], "unverifiable")
        self.assertIs(verdict["paused"], False)
        self.assertIn("last verified read was unpaused",
                      verdict["detail"])

    def test_whole_sequence_shares_one_budget(self):
        # A write that waits out a 119 s collect leaves 61 s of
        # the 180 s budget for the read; the retry then gets only
        # what is left, never a fresh 120 s.
        clock = [0.0]
        daemon = _PauseScriptDaemon(
            [(None, {"paused": False}),
             (None, {"paused": True})],
            clock=clock, write_cost=[119.0, 1.0],
            read_cost=[30.0, 1.0])
        verdict = m1_driver.verify_exit_pause(
            daemon, now=lambda: clock[0])
        self.assertEqual(verdict["verdict"], "verified_paused")
        timeouts = [c[2] for c in daemon.calls]
        self.assertEqual(timeouts, [120, 61.0, 31.0, 30.0])

    def test_budget_exhausted_during_write_never_reads(self):
        clock = [0.0]
        daemon = _PauseScriptDaemon(
            [(None, {"paused": True})],
            clock=clock, write_cost=200.0)
        verdict = m1_driver.verify_exit_pause(
            daemon, now=lambda: clock[0])
        self.assertEqual(verdict["verdict"], "unverifiable")
        self.assertEqual(verdict["attempts"], 1)
        self.assertEqual([c[0] for c in daemon.calls],
                         ["set_paused"])
        self.assertIn("budget", verdict["detail"])

    def test_invalid_budget_refused(self):
        daemon = _PauseScriptDaemon([(None, {"paused": True})])
        for bad in (0, -5, float("inf"), float("nan"), True,
                    "180", None):
            with self.subTest(budget=bad):
                with self.assertRaises(ValueError):
                    m1_driver.verify_exit_pause(daemon,
                                                budget_s=bad)


class TestMainExitPauseContract(unittest.TestCase):
    """main()'s finally block: an unverified pause turns a
    successful run's exit into 1 and skips the exit quicksave; a
    verified pause keeps rc and quicksaves; an already non-zero
    rc is preserved, never masked."""

    def _main(self, run_rc, verdict):
        with tempfile.TemporaryDirectory() as tmp:
            token = Path(tmp) / "token"
            token.write_text("tok")
            argv = ["m1_driver.py", "--mock", "--out",
                    str(Path(tmp) / "m1.jsonl"),
                    "--token-path", str(token)]
            with mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(m1_driver,
                                      "M1Driver") as ctor, \
                    mock.patch.object(
                        m1_driver, "verify_exit_pause",
                        return_value=verdict) as verify:
                driver = ctor.return_value
                driver.run.return_value = run_rc
                driver.args.provider = "freepi"
                driver._fi_cost_usd = 0.0
                rc = m1_driver.main()
            return rc, driver, verify

    def _verdict(self, name):
        return {"verdict": name, "attempts": 2,
                "paused": name == "verified_paused",
                "detail": "test detail"}

    def test_verified_paused_keeps_rc_and_quicksaves(self):
        rc, driver, _ = self._main(
            0, self._verdict("verified_paused"))
        self.assertEqual(rc, 0)
        driver._quicksave_and_verify.assert_called_once_with(
            "exit")

    def test_unverifiable_turns_success_into_failure(self):
        rc, driver, _ = self._main(
            0, self._verdict("unverifiable"))
        self.assertEqual(rc, 1)
        driver._quicksave_and_verify.assert_not_called()

    def test_verified_unpaused_turns_success_into_failure(self):
        rc, driver, _ = self._main(
            0, self._verdict("verified_unpaused"))
        self.assertEqual(rc, 1)
        driver._quicksave_and_verify.assert_not_called()

    def test_nonzero_rc_preserved_on_unverified_pause(self):
        rc, driver, _ = self._main(
            2, self._verdict("unverifiable"))
        self.assertEqual(rc, 2)
        driver._quicksave_and_verify.assert_not_called()


class TestParseSnapshotStocksAny(unittest.TestCase):
    """parse_snapshot_stocks_any: the text first, the sections as
    fallback — the one stocks reader both diary paths use."""

    _TEXT = ("Erushtathtat, 125-04-01 (tick 101323) paused: True.\n\n"
             "Stocks: drink 38, food 32, wood 124, stone 0.\n"
             "Population: 7 citizens (25 animals).")
    _SECTIONS = {
        "stocks": "Stocks: drink 39, food 32, wood 124, stone 0",
        "status": "7 citizens",
    }

    def test_text_first_when_present(self):
        snap = {"text": self._TEXT, "sections": self._SECTIONS}
        self.assertEqual(m1_driver.parse_snapshot_stocks_any(snap),
                         {"drink": 38, "food": 32, "wood": 124,
                          "stone": 0, "population": 7})

    def test_sections_fallback_when_text_has_no_stocks(self):
        snap = {"text": "Erushtathtat, 125-04-01 (tick 101323).",
                "sections": self._SECTIONS}
        self.assertEqual(m1_driver.parse_snapshot_stocks_any(snap),
                         {"drink": 39, "food": 32, "wood": 124,
                          "stone": 0, "population": 7})

    def test_empty_when_neither(self):
        self.assertEqual(m1_driver.parse_snapshot_stocks_any({}), {})
        self.assertEqual(m1_driver.parse_snapshot_stocks_any(None), {})

    def test_agrees_with_sections_parse(self):
        # The live path switched to this helper: on a snapshot
        # carrying both, it must read the same numbers as the old
        # sections-only parse (the text is rendered from the same
        # collect).
        snap = {"text": self._TEXT, "sections": {
            "stocks": "Stocks: drink 38, food 32, wood 124, stone 0",
            "status": "7 citizens",
        }}
        self.assertEqual(
            m1_driver.parse_snapshot_stocks_any(snap),
            m1_driver.parse_snapshot_stocks(snap["sections"]))


class TestBuildDiaryBody(unittest.TestCase):
    """build_diary_body: the single source of truth for the diary
    POST body, used by the live driver and the retry script."""

    def test_assembles_all_nine_fields(self):
        body = m1_driver.build_diary_body(
            start_tick=107000, year=125, fort_name="Erushtathtat",
            decisions=[{"decision": "build a Still"}],
            stocks_start={"drink": 38}, stocks_end={"drink": 68},
            citizens=[{"id": 1}], citizens_start=[{"id": 1}])
        self.assertEqual(body["day_start_tick"], 106800)
        self.assertEqual(body["tick_start"], 107000)
        self.assertEqual(body["year"], 125)
        self.assertEqual(body["fort_name"], "Erushtathtat")
        self.assertEqual(body["decisions"],
                         [{"decision": "build a Still"}])
        self.assertEqual(body["stocks_start"], {"drink": 38})
        self.assertEqual(body["stocks_end"], {"drink": 68})
        self.assertEqual(body["citizens"], [{"id": 1}])
        self.assertEqual(body["citizens_start"], [{"id": 1}])

    def test_day_start_tick_floors_to_the_day(self):
        # start_tick 101323 is mid-day 125-04-01 (day = 1200 ticks,
        # day 84 starts at 100800).
        body = m1_driver.build_diary_body(
            start_tick=101323, year=125, fort_name="",
            decisions=[], stocks_start={}, stocks_end={},
            citizens=[], citizens_start=[])
        self.assertEqual(body["day_start_tick"], 100800)


_RETRY_SPEC = importlib.util.spec_from_file_location(
    "retry_diary",
    Path(__file__).resolve().parent.parent / "scripts" / "retry_diary.py")
retry_diary = importlib.util.module_from_spec(_RETRY_SPEC)
_RETRY_SPEC.loader.exec_module(retry_diary)


class TestBuildRetryBody(unittest.TestCase):
    """retry_diary.build_retry_body reconstructs the same body the
    live driver would have posted, from a run log."""

    def _recs(self):
        return [
            {"kind": "run_start", "start_tick": 101323},
            {"kind": "snapshot", "tick": None, "date": "",
             "text": ("Erushtathtat, 125-04-01 (tick 101323) paused: "
                      "True focus: dwarfmode/Default.\n\n"
                      "Stocks: drink 38, food 32, wood 124, stone 0, "
                      "brewable plants 38.\n"
                      "Population: 7 citizens (25 animals)."),
             "sections": None},
            {"kind": "action", "name": "build_workshop",
             "params": {"kind": "Still", "pos": [95, 108, 175]},
             "phrase": "build a Still at (95, 108, 175)",
             "model_reason": "need drink", "ok": True,
             "reason": "built workshop #8"},
            {"kind": "action", "name": "queue_job", "params": {},
             "model_reason": "", "ok": True,
             "reason": ("queued make_barrel x4 on building #7 "
                        "(jobs [89, 90, 91, 92])")},
            {"kind": "snapshot", "tick": None, "date": "",
             "text": ("Erushtathtat, 125-04-06 (tick 108000) paused: "
                      "True focus: dwarfmode/Default.\n\n"
                      "Stocks: drink 68, food 25, wood 121, stone 0.\n"
                      "Population: 7 citizens (25 animals)."),
             "sections": None},
        ]

    def test_rebuilds_the_live_body(self):
        body = retry_diary.build_retry_body(self._recs())
        self.assertEqual(body["day_start_tick"], 100800)
        self.assertEqual(body["tick_start"], 101323)
        self.assertEqual(body["year"], 125)
        self.assertEqual(body["fort_name"], "Erushtathtat")
        self.assertEqual(
            [d["decision"] for d in body["decisions"]],
            ["build a Still at (95, 108, 175)",
             "queue make_barrel x4 at building #7"])
        self.assertEqual(body["stocks_start"],
                         {"drink": 38, "food": 32, "wood": 124,
                          "stone": 0, "population": 7})
        self.assertEqual(body["stocks_end"],
                         {"drink": 68, "food": 25, "wood": 121,
                          "stone": 0, "population": 7})
        # The log's snapshots carry no units sections, so the
        # retry's citizens are snapshot-only (empty here) — the
        # known limit, documented in retry_diary.py.
        self.assertEqual(body["citizens"], [])
        self.assertEqual(body["citizens_start"], [])

    def test_no_start_tick_raises(self):
        recs = self._recs()
        recs[1]["text"] = "Erushtathtat, 125-04-01 paused: True."
        recs[0] = {"kind": "run_start"}
        with self.assertRaises(ValueError):
            retry_diary.build_retry_body(recs)

    def test_no_snapshots_raises(self):
        with self.assertRaises(ValueError):
            retry_diary.build_retry_body(
                [{"kind": "run_start", "start_tick": 1}])


class TestParseModelReply(unittest.TestCase):
    """parse_model_reply is the single riskiest pure function in the
    repo (external review section 8, 2026-11-27): it had zero tests,
    and the C5 bug — a list kwargs reaching the query route
    extraction outside its try and killing the run — lived exactly
    in the data it fails to validate. Malformed-input table."""

    def test_valid_reply(self):
        reasoning, actions = m1_driver.parse_model_reply(
            '{"reasoning": "brew", "actions": [{"action": "query", '
            '"kwargs": {"route": "/v1/stocks"}, "reason": "check"}]}')
        self.assertEqual(reasoning, "brew")
        self.assertEqual(actions, [{"action": "query",
                                    "kwargs": {"route": "/v1/stocks"},
                                    "reason": "check"}])

    def test_fenced_block(self):
        text = ("```json\n{\"reasoning\": \"\", "
                "\"actions\": []}\n```")
        reasoning, actions = m1_driver.parse_model_reply(text)
        self.assertEqual((reasoning, actions), ("", []))

    def test_prose_wrapped_json(self):
        text = ('Here is my plan: {"reasoning": "dig", "actions": '
                '[{"action": "dig_to_completion", "kwargs": {}}]} '
                'Hope that helps.')
        reasoning, actions = m1_driver.parse_model_reply(text)
        self.assertEqual(reasoning, "dig")
        self.assertEqual(len(actions), 1)

    def test_non_dict_kwargs_raises(self):
        # C5: a list kwargs once sailed through to the query route
        # extraction and killed the run with AttributeError.
        text = '{"actions": [{"action": "query", '
        '"kwargs": ["/v1/stocks"]}]}'
        with self.assertRaises(ValueError):
            m1_driver.parse_model_reply(text)

    def test_non_string_action_raises(self):
        text = '{"actions": [{"action": ["query"], "kwargs": {}}]}'
        with self.assertRaises(ValueError):
            m1_driver.parse_model_reply(text)

    def test_non_list_actions_raises(self):
        with self.assertRaises(ValueError):
            m1_driver.parse_model_reply(
                '{"actions": {"action": "query"}}')

    def test_non_object_reply_raises(self):
        with self.assertRaises(ValueError):
            m1_driver.parse_model_reply('[{"action": "query"}]')

    def test_reply_not_json_raises(self):
        with self.assertRaises(ValueError):
            m1_driver.parse_model_reply("no json here at all")

    def test_malformed_action_skipped(self):
        # A non-dict action, or one without an "action" key, is
        # skipped — only a well-formed action with a bad TYPE
        # raises (a confused model is visible; a junk entry is not).
        text = ('{"actions": [42, {"nope": true}, '
                '{"action": "query", "kwargs": {}}]}')
        _reasoning, actions = m1_driver.parse_model_reply(text)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["action"], "query")

    def test_missing_kwargs_defaults_to_empty_dict(self):
        _reasoning, actions = m1_driver.parse_model_reply(
            '{"actions": [{"action": "query"}]}')
        self.assertEqual(actions[0]["kwargs"], {})


class _ScriptDaemon(_StubDaemon):
    """_StubDaemon plus a scripted snapshot() sequence: each entry
    is a dict to return or an Exception to raise (the last entry
    repeats). pause_daemon_loop and run_task are stubbed."""

    def __init__(self, script, **kw):
        super().__init__(**kw)
        self._script = list(script)
        self._calls = 0
        self.tasks_run = []

    def snapshot(self, fresh=False):
        entry = self._script[min(self._calls, len(self._script) - 1)]
        self._calls += 1
        if isinstance(entry, Exception):
            raise entry
        return entry

    def pause_daemon_loop(self):
        return {"ok": True}

    def run_task(self, name, kwargs=None):
        self.tasks_run.append(name)
        return {"ok": True, "reason": f"task {name} ok"}


def _good_snap(tick=100000, suggestion=None):
    """A snapshot the tick loop accepts: tick below end_tick, 7
    citizens alive, optional suggestion text."""
    snap = {"tick": tick, "date": "125-04-01", "text": "",
            "sections": {
                "status": "Population: 7 citizens (0 idle, "
                          "0 wounded), 25 animals, 0 hostiles",
                "stocks": "Stocks: drink 38, food 32, wood 124, "
                          "stone 0, brewable plants 1, empty "
                          "barrels 7, food stacks 7."}}
    if suggestion is not None:
        snap["suggestion"] = suggestion
    return snap


class _ScriptedModel:
    """A fake model: chat_full() returns the scripted replies in
    order, then repeats the last one. Records every messages list
    it was called with. Replies are plain text; chat_full wraps
    them in the response dict the driver logs (no usage, so the
    model_call records carry None tokens)."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat_full(self, messages, **kwargs):
        self.calls.append(messages)
        idx = min(len(self.calls) - 1, len(self.replies) - 1)
        return {"content": self.replies[idx], "model": "x",
                "usage": None, "temperature": 0.2}

    def chat(self, messages):
        return self.chat_full(messages)["content"]


class TestModelDecideRetry(unittest.TestCase):
    """In-tick retry of a malformed model reply (Mikey, 2026-11-27):
    a parse failure re-prompts the model in the SAME tick with the
    specific error instead of burning the turn. Bounded at
    MODEL_PARSE_RETRIES; only then does the tick end idle through
    the model-failure path. A parse that fails and then recovers
    still counts as a model failure for scoring, but not toward
    the consecutive-failure cap."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _driver(self, replies, daemon=None, max_ticks=2):
        drv = m1_driver.M1Driver.__new__(m1_driver.M1Driver)
        drv.args = SimpleNamespace(mock=False, days=1, window=150,
                                   max_ticks=max_ticks, model="x",
                                   out=str(Path(self._tmp.name)
                                           / "log.jsonl"))
        drv.out = Path(drv.args.out)
        drv.daemon = daemon if daemon is not None else _StubDaemon()
        drv.model = _ScriptedModel(replies)
        drv._catalog = lambda: "{}"
        drv.tick_no = 0
        drv.stall_ticks = 0
        drv.consecutive_model_failures = 0
        drv.consecutive_snapshot_failures = 0
        drv.query_results = []
        drv.last_action_results = []
        drv.actions_taken = 0
        drv.idle_ticks = 0
        drv.diary_decisions = []
        drv.snap0 = None
        drv.citizens_start_fresh = None
        return drv

    def _run(self, drv):
        # run() clears snapshot baselines via the real Store and
        # sleeps 5 s per snapshot failure — both stubbed out.
        store = mock.Mock()
        store.return_value.clear_snapshots.return_value = 0
        with mock.patch("dfagent_harness.store.Store", store), \
                mock.patch("dfagent_harness.store."
                           "default_world_db_path",
                           return_value="/tmp/nope.db"), \
                mock.patch.object(m1_driver.time, "sleep"):
            return drv.run()

    def _log_records(self, drv):
        out = Path(drv.args.out)
        if not out.exists():
            return []
        return [json.loads(line)
                for line in out.read_text().splitlines() if line]

    def test_retry_recovers_and_counts_as_model_failure(self):
        # Malformed first reply, valid second: the decision comes
        # back, the re-prompt carries the parse error and the bad
        # reply, and the recovery is logged as a model failure
        # (recovered=True) for scoring.
        drv = self._driver([
            "not json at all",
            '{"reasoning": "ok", "actions": '
            '[{"action": "task:brew", "kwargs": {}}]}'])
        reasoning, actions = drv._model_decide(_good_snap())
        self.assertEqual(reasoning, "ok")
        self.assertEqual(actions, [{"action": "task:brew",
                                    "kwargs": {}, "reason": ""}])
        self.assertEqual(len(drv.model.calls), 2)
        retry = drv.model.calls[1]
        self.assertEqual(retry[-2]["role"], "assistant")
        self.assertEqual(retry[-2]["content"], "not json at all")
        self.assertIn("could not be parsed", retry[-1]["content"])
        self.assertIn("JSON object", retry[-1]["content"])
        recs = self._log_records(drv)
        self.assertEqual(
            [r for r in recs if r["kind"] == "model_retry"][0]
            ["attempt"], 1)
        recovered = [r for r in recs
                     if r["kind"] == "model_failure"
                     and r.get("recovered") is True]
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["attempts"], 1)

    def test_retry_exhausts_after_two_reprompts(self):
        # Three bad replies in a row: 1 + MODEL_PARSE_RETRIES
        # model calls, one model_retry per attempt, then the
        # ValueError escapes — run() ends the tick through the
        # model-failure path, which logs the failure itself.
        drv = self._driver(["garbage"] * 3)
        with self.assertRaises(ValueError):
            drv._model_decide(_good_snap())
        self.assertEqual(len(drv.model.calls), 3)
        recs = self._log_records(drv)
        self.assertEqual(
            len([r for r in recs if r["kind"] == "model_retry"]), 3)
        self.assertEqual(
            [r["attempt"] for r in recs
             if r["kind"] == "model_retry"], [1, 2, 3])
        self.assertFalse([r for r in recs
                          if r["kind"] == "model_failure"])

    def test_recovered_parse_does_not_burn_the_turn(self):
        # Run-loop level: a tick whose first reply is malformed
        # still runs the task (the turn is not burned), and the
        # consecutive-failure counter stays at zero.
        daemon = _ScriptDaemon(
            [_good_snap()],
            fresh=[_fresh_citizen(i, f"D{i}") for i in range(7)])
        drv = self._driver([
            "not json at all",
            '{"reasoning": "ok", "actions": '
            '[{"action": "task:brew", "kwargs": {}}]}'],
            daemon=daemon, max_ticks=2)
        drv._advance_clock = lambda target, current: target
        self.assertEqual(self._run(drv), 0)
        self.assertEqual(daemon.tasks_run, ["brew", "brew"])
        self.assertEqual(drv.consecutive_model_failures, 0)
        recs = self._log_records(drv)
        self.assertIn("model_retry", [r["kind"] for r in recs])
        # The recovered failure is logged by _model_decide itself,
        # marked recovered — and the tick loop logged no failure of
        # its own, because the tick succeeded.
        recovered = [r for r in recs
                     if r["kind"] == "model_failure"
                     and r.get("recovered") is True]
        self.assertEqual(len(recovered), 1)
        self.assertFalse([r for r in recs
                          if r["kind"] == "model_failure"
                          and not r.get("recovered")])


class TestTickLoopFailureAccounting(unittest.TestCase):
    """The M1 tick loop's failure accounting (external review
    section 8, 2026-11-27): the snapshot-retry cap (H1), the
    five-failure model cap, and the stall fallback. These were
    validated only by live runs; the loop is driven here with a
    scripted daemon. The Store clear inside run() is stubbed so
    the test never touches the real world.db."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _driver(self, daemon, max_ticks=100):
        drv = m1_driver.M1Driver.__new__(m1_driver.M1Driver)
        drv.args = SimpleNamespace(mock=True, days=1, window=150,
                                   max_ticks=max_ticks, model="x",
                                   out=str(Path(self._tmp.name)
                                           / "log.jsonl"))
        drv.out = Path(drv.args.out)
        drv.daemon = daemon
        drv.tick_no = 0
        drv.stall_ticks = 0
        drv.consecutive_model_failures = 0
        drv.consecutive_snapshot_failures = 0
        drv.query_results = []
        drv.last_action_results = []
        drv.actions_taken = 0
        drv.idle_ticks = 0
        drv.diary_decisions = []
        drv.snap0 = None
        drv.citizens_start_fresh = None
        return drv

    def _run(self, drv):
        # run() clears snapshot baselines via the real Store and
        # sleeps 5 s per snapshot failure — both stubbed out.
        store = mock.Mock()
        store.return_value.clear_snapshots.return_value = 0
        with mock.patch("dfagent_harness.store.Store", store), \
                mock.patch("dfagent_harness.store."
                           "default_world_db_path",
                           return_value="/tmp/nope.db"), \
                mock.patch.object(m1_driver.time, "sleep"):
            return drv.run()

    def _log_kinds(self, drv):
        out = Path(drv.args.out)
        if not out.exists():
            return []
        return [json.loads(line)["kind"]
                for line in out.read_text().splitlines() if line]

    def test_snapshot_cap_ends_run_after_five(self):
        # H1: DF dead + daemon up = every snapshot fails. The old
        # code retried forever; five consecutive failures end the
        # run non-zero, mirroring the model-failure rule.
        daemon = _ScriptDaemon(
            [_good_snap()] + [RuntimeError("daemon down")] * 10,
            fresh=[_fresh_citizen(i, f"D{i}") for i in range(7)])
        drv = self._driver(daemon)
        self.assertEqual(self._run(drv), 2)
        kinds = self._log_kinds(drv)
        self.assertIn("run_end", kinds)
        out = Path(drv.args.out).read_text()
        self.assertIn("snapshot failed 5 ticks in a row", out)

    def test_snapshot_failures_reset_on_success(self):
        # Four failures, one good tick, four more failures: the
        # counter resets on success, so the run does NOT end — it
        # runs to max_ticks instead.
        daemon = _ScriptDaemon(
            [_good_snap(),
             RuntimeError("down"), RuntimeError("down"),
             RuntimeError("down"), RuntimeError("down"),
             _good_snap(),
             RuntimeError("down"), RuntimeError("down"),
             RuntimeError("down"), RuntimeError("down"),
             _good_snap()],
            fresh=[_fresh_citizen(i, f"D{i}") for i in range(7)])
        drv = self._driver(daemon, max_ticks=10)
        drv._model_decide = lambda snap: ("mock", [])
        drv._advance_clock = lambda target, current: target
        self.assertEqual(self._run(drv), 0)

    def test_model_failure_cap_ends_run_after_five(self):
        # Five consecutive model failures end the run (exit 2),
        # mirroring the snapshot cap.
        daemon = _ScriptDaemon(
            [_good_snap()],
            fresh=[_fresh_citizen(i, f"D{i}") for i in range(7)])
        drv = self._driver(daemon, max_ticks=100)
        drv._model_decide = mock.Mock(
            side_effect=RuntimeError("model down"))
        drv._advance_clock = lambda target, current: target
        self.assertEqual(self._run(drv), 2)
        out = Path(drv.args.out).read_text()
        self.assertIn("model failed 5 ticks in a row", out)

    def test_stall_fallback_runs_suggestion(self):
        # Six idle ticks with no model actions: the fallback runs
        # the snapshot's suggestion (task:brew) via the daemon.
        daemon = _ScriptDaemon(
            [_good_snap(
                suggestion="Suggested action: run the brew task")],
            fresh=[_fresh_citizen(i, f"D{i}") for i in range(7)])
        drv = self._driver(daemon, max_ticks=7)
        drv._model_decide = lambda snap: ("mock", [])
        drv._advance_clock = lambda target, current: target
        self.assertEqual(self._run(drv), 0)
        self.assertEqual(daemon.tasks_run, ["brew"])


class TestCatalogCompleteness(unittest.TestCase):
    """P3 (LLM live play): the driver's compact catalog must
    contain every action in ACTIONS. The old CATALOG_MAX_CHARS
    = 20000 silently dropped eight actions from the end of the
    alphabetically sorted list (suspend_job, set_farm_crop,
    resume_job, queue_job, pull_lever, manager_order_remove,
    manager_order_create, link_lever) while the prompt claimed
    the catalog was complete (info-delivery review L3). The
    completeness test FAILS on the old cap — under 20000 the
    emitted catalog lacks queue_job and set_farm_crop — and the
    measurement test pins why: the compact catalog is larger
    than 20000. The driver is built without __init__ (which
    reads the daemon token file); _catalog only needs
    .catalog_text and .daemon.catalog()."""

    def _driver(self):
        drv = object.__new__(m1_driver.M1Driver)
        drv.catalog_text = None
        drv.daemon = SimpleNamespace(catalog=lambda: build_catalog())
        return drv

    def test_compact_catalog_contains_every_action(self):
        drv = self._driver()
        payload = json.loads(drv._catalog())
        names = {a["name"] for a in payload["actions"]}
        expected = {a["name"] for a in build_catalog()["actions"]}
        self.assertEqual(names, expected)
        self.assertNotIn("omitted_actions", payload)
        self.assertIn("queue_job", names)
        self.assertIn("set_farm_crop", names)

    def test_compact_catalog_exceeds_old_cap(self):
        # The old 20000 cap was below the compact catalog's size
        # (27,707 chars at base f2375ba), which is why it dropped
        # actions. If the catalog ever shrinks below 20000 this
        # test fails and the 32000 cap choice (~4.3K headroom over
        # today's size) must be re-measured, not silently kept.
        drv = self._driver()
        self.assertGreater(len(drv._catalog()), 20000)


class TestClockMoved(unittest.TestCase):
    """The stale-plan guard's predicate (live 2026-12-06).

    A long action (build/task wait) unpauses the fort and advances
    the clock past the snapshot the model decided on. The driver
    must skip the rest of that tick's actions rather than run them
    against a world the model never saw: the M1 run's build wait
    moved the fort 9,973 ticks and the following brew was refused
    on a truthful 0-plant state. The predicate must fail open on
    every unreadable tick — a failed snapshot read may never drop
    a real action.
    """

    def test_moved_tick_is_reported(self):
        self.assertEqual(m1_driver.clock_moved(109773, {"tick": 119746}),
                         119746)
        self.assertEqual(m1_driver.clock_moved(109773, {"tick": 109713}),
                         109713)

    def test_same_tick_is_not_a_move(self):
        self.assertIsNone(m1_driver.clock_moved(109773,
                                                {"tick": 109773}))

    def test_unreadable_ticks_fail_open(self):
        for decision, fresh in [
            (None, {"tick": 119746}),
            ("109773", {"tick": 119746}),
            (True, {"tick": 119746}),
            (0, {"tick": 119746}),
            (109773, None),
            (109773, {}),
            (109773, {"tick": None}),
            (109773, {"tick": "119746"}),
            (109773, {"tick": True}),
            (109773, {"tick": 0}),
            (109773, [119746]),
        ]:
            self.assertIsNone(
                m1_driver.clock_moved(decision, fresh),
                f"{decision!r}/{fresh!r} must not report a move")


class TestAdvanceClockSlicing(unittest.TestCase):
    """_advance_clock advances in slices (M1 clock overshoot,
    live 2026-12-06).

    One open-loop sleep for the whole window overshoots: the rate
    it is computed from is read off a short, ramp-affected first
    window (the M1 day run's tick-2 advance slept 1.803 s on an
    83/s estimate and ran 218 ticks for a 150 target, +45%).
    The sliced advance re-reads the tick after every slice, so a
    bad estimate can only overshoot its own slice, never the whole
    window — and the tail is landed short, never over, because a
    further slice would spend the endpoint's 0.25 s floor.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _driver(self, daemon, rate=400.0):
        drv = m1_driver.M1Driver.__new__(m1_driver.M1Driver)
        drv.args = SimpleNamespace(mock=True)
        drv.daemon = daemon
        # A fresh log per driver: _log appends, and several tests
        # build more than one driver in one test method.
        self._n = getattr(self, "_n", 0) + 1
        drv.out = Path(self._tmp.name) / f"log-{self._n}.jsonl"
        drv.tick_no = 0
        drv._tick_rate = rate
        return drv

    def _log_records(self, drv):
        out = Path(drv.out)
        if not out.exists():
            return []
        return [json.loads(line)
                for line in out.read_text().splitlines() if line]

    def test_slices_a_150_window_and_lands_near_target(self):
        # Fresh driver (rate 400, as a real M1 run starts) against
        # a game ticking at a steady 100/s: the old code made ONE
        # call sleeping 150/400 = 0.375 s and then one call at the
        # misread rate; the sliced advance makes 3 calls of at
        # most 0.5 s and lands 16 short (the tail stops inside the
        # 25-tick tolerance rather than spending a 0.25 s minimum
        # slice on it).
        daemon = _AdvanceClockDaemon(true_rate=100.0)
        drv = self._driver(daemon)
        reached = drv._advance_clock(109863, 109713)
        self.assertEqual(len(daemon.calls), 3)
        # No slice sleeps more than ~0.5 s (50 ticks at 100/s);
        # the 0.01 slack is float wobble on 50/rate, not a
        # longer window.
        self.assertLessEqual(max(daemon.calls), 0.51)
        self.assertEqual(reached, 109847)
        self.assertGreaterEqual(reached, 109863 - 25)
        self.assertLessEqual(reached, 109863 + 10)
        recs = self._log_records(drv)
        summary = [r for r in recs if r["kind"] == "clock_advance"]
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0]["slices"], 3)
        self.assertEqual(summary[0]["advanced"], 134)
        self.assertFalse(summary[0]["stuck"])
        self.assertEqual(summary[0]["tick_before"], 109713)
        self.assertEqual(summary[0]["tick_after"], 109847)
        slices = [r for r in recs
                  if r["kind"] == "clock_advance_slice"]
        self.assertEqual(len(slices), 3)
        self.assertEqual([s["tick_before"] for s in slices],
                         [109713, 109741, 109794])

    def test_m1_day_shape_bad_initial_rate_is_bounded(self):
        # The M1 day run's exact shape: the rate going in is 83/s
        # (read off the short first window) while the game really
        # ticks at 121/s. The old single-window call slept
        # 150/83 = 1.807 s and ran ~222 ticks (+48%). The sliced
        # advance still overshoots its FIRST slice (77 for a
        # 50-tick chunk) — but the re-read absorbs it: the total
        # lands 20 short, and no single sleep exceeds 0.75 s.
        daemon = _AdvanceClockDaemon(true_rate=121.0,
                                     start_tick=109746)
        drv = self._driver(daemon, rate=83.0)
        reached = drv._advance_clock(109896, 109746)
        self.assertGreaterEqual(len(daemon.calls), 2)
        self.assertLess(max(daemon.calls), 0.75)
        self.assertGreaterEqual(reached, 109896 - 25)
        self.assertLessEqual(reached, 109896 + 10)
        self.assertEqual(reached, 109876)

    def test_stuck_clock_runs_advance_check_once_and_stops(self):
        # A modal freezes the tick: the first slice advances 0,
        # the advance check runs once, and the advance stops
        # instead of burning all 40 slices against a frozen clock.
        daemon = _AdvanceClockDaemon(stuck_after=0)
        drv = self._driver(daemon)
        reached = drv._advance_clock(109863, 109713)
        self.assertEqual(reached, 109713)
        self.assertEqual(len(daemon.calls), 1)
        self.assertEqual(daemon.advance_checks, 1)
        recs = self._log_records(drv)
        summary = [r for r in recs if r["kind"] == "clock_advance"]
        self.assertEqual(len(summary), 1)
        self.assertTrue(summary[0]["stuck"])
        self.assertEqual(summary[0]["slices"], 1)
        self.assertEqual(summary[0]["advanced"], 0)

    def test_zero_or_tiny_window_makes_no_call(self):
        daemon = _AdvanceClockDaemon()
        drv = self._driver(daemon)
        self.assertEqual(drv._advance_clock(109713, 109713), 109713)
        # An 8-tick window is inside the 25-tick tail tolerance:
        # a 0.25 s minimum slice would run ~25 ticks and overshoot
        # it, so the advance is a no-op (the run loop re-checks
        # day-complete from the snapshot next tick).
        self.assertEqual(drv._advance_clock(109721, 109713), 109713)
        self.assertEqual(daemon.calls, [])

    def test_malformed_response_table(self):
        # The advance-clock response is an HTTP body: every
        # coercion is pinned. A bad `advanced` counts as 0 (stuck
        # path: advance check, stop); a bad `tick_after` cannot be
        # chained (the slice is not counted, no advance check —
        # the clock may not be stuck, the response is just
        # unusable); a bad `tick_before` falls back to the chained
        # tick; a bad `unpaused_s` falls back to sleep_s.
        start = 109713
        cases = [
            # (response, advance_checks, reached, bad_tick_logged)
            # A bad `advanced` counts as 0 (stuck path: advance
            # check, stop) — but the server's tick_after is still
            # authoritative for the tick reached, so the advance
            # returns start + 50 with the check run. A bad
            # `tick_after` cannot be chained (the slice is not
            # counted, no advance check — the clock may not be
            # stuck, the response is just unusable).
            ({"tick_before": start, "tick_after": start + 50,
              "advanced": True, "unpaused_s": 0.5},
             1, start + 50, False),
            ({"tick_before": start, "tick_after": start + 50,
              "advanced": "50", "unpaused_s": 0.5},
             1, start + 50, False),
            ({"tick_before": start, "tick_after": start + 50,
              "advanced": None, "unpaused_s": 0.5},
             1, start + 50, False),
            ({"tick_before": start, "tick_after": "119964",
              "advanced": 50, "unpaused_s": 0.5}, 0, start, True),
            ({"tick_before": start, "tick_after": True,
              "advanced": 50, "unpaused_s": 0.5}, 0, start, True),
            ({"tick_before": start, "tick_after": None,
              "advanced": 50, "unpaused_s": 0.5}, 0, start, True),
        ]
        for res, checks, want, bad_tick in cases:
            daemon = _ScriptedAdvanceDaemon([res])
            drv = self._driver(daemon)
            reached = drv._advance_clock(start + 150, start)
            self.assertEqual(daemon.advance_checks, checks,
                             f"{res} must run {checks} advance checks")
            self.assertEqual(reached, want,
                             f"{res} must reach {want}")
            recs = self._log_records(drv)
            bad = [r for r in recs
                   if r["kind"] == "clock_advance_bad_tick"]
            self.assertEqual(len(bad), 1 if bad_tick else 0,
                             f"{res} bad-tick logging")
            summary = [r for r in recs
                       if r["kind"] == "clock_advance"]
            self.assertEqual(len(summary), 1)
            if bad_tick:
                self.assertEqual(summary[0]["slices"], 0)
            else:
                # A bad `advanced` never calibrates the rate: the
                # slice record still reads the initial 400/s.
                self.assertTrue(summary[0]["stuck"])
                self.assertEqual(summary[0]["slices"], 1)
                slices = [r for r in recs
                          if r["kind"] == "clock_advance_slice"]
                self.assertEqual(slices[0]["rate"], 400.0)
        # tick_before True falls back to the chained tick, and a
        # bad unpaused_s falls back to sleep_s for calibration:
        # both advances still land near target.
        daemon = _ScriptedAdvanceDaemon([
            {"tick_before": True, "tick_after": start + 50,
             "advanced": 50, "unpaused_s": 0.5}])
        drv = self._driver(daemon)
        reached = drv._advance_clock(start + 150, start)
        self.assertGreaterEqual(reached, start + 150 - 25)
        self.assertLessEqual(reached, start + 150 + 10)
        recs = self._log_records(drv)
        first_slice = [r for r in recs
                       if r["kind"] == "clock_advance_slice"][0]
        self.assertEqual(first_slice["tick_before"], start)
        daemon = _ScriptedAdvanceDaemon([
            {"tick_before": start, "tick_after": start + 50,
             "advanced": 50, "unpaused_s": "fast"}])
        drv = self._driver(daemon)
        reached = drv._advance_clock(start + 150, start)
        self.assertGreaterEqual(reached, start + 150 - 25)
        self.assertLessEqual(reached, start + 150 + 10)


class _AdvanceClockDaemon(_StubDaemon):
    """Simulates POST /v1/control/advance-clock against a game
    ticking at a fixed true rate: each call advances
    true_rate * (sleep_s + overhead_s) ticks, rounded, and
    reports unpaused_s = sleep_s + overhead_s. `stuck_after`
    freezes the clock from that slice on (a modal dialog)."""

    def __init__(self, true_rate=100.0, overhead_s=0.03,
                 start_tick=109713, stuck_after=None):
        super().__init__()
        self.true_rate = true_rate
        self.overhead_s = overhead_s
        self.tick = start_tick
        self.stuck_after = stuck_after
        self.calls = []
        self.advance_checks = 0

    def post(self, path, body):
        self.posted.append((path, body))
        if path == "/v1/control/advance":
            self.advance_checks += 1
            return {"ok": True, "dismissed": None}
        if path != "/v1/control/advance-clock":
            return {"ok": True}
        sleep_s = body["sleep_s"]
        n = len(self.calls)
        if self.stuck_after is not None and n >= self.stuck_after:
            advanced = 0
        else:
            advanced = int(round(
                self.true_rate * (sleep_s + self.overhead_s)))
        before = self.tick
        self.tick += advanced
        self.calls.append(sleep_s)
        return {"ok": True, "tick_before": before,
                "tick_after": self.tick, "advanced": advanced,
                "sleep_s": sleep_s,
                "unpaused_s": round(sleep_s + self.overhead_s, 3)}


class _ScriptedAdvanceDaemon(_AdvanceClockDaemon):
    """_AdvanceClockDaemon with scripted first responses (for the
    malformed-response table): each advance-clock call pops one
    scripted response, then falls back to the simulation."""

    def __init__(self, responses, **kw):
        super().__init__(**kw)
        self.responses = list(responses)

    def post(self, path, body):
        if path == "/v1/control/advance-clock" and self.responses:
            self.posted.append((path, body))
            res = dict(self.responses.pop(0))
            after = res.get("tick_after")
            if isinstance(after, int) \
                    and not isinstance(after, bool):
                self.tick = after
            return res
        return super().post(path, body)


if __name__ == "__main__":
    unittest.main()
