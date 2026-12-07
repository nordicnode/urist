"""Offline tests for the year tier (R2-6, docs/EVALUATION.md).

The year tier on top of scoring.py / evaluation.py: run
configuration, run matrix, wall-clock estimate, year validity,
year milestones (first migrant wave, first siege/ambush, first
winter survived, first mood resolved), year scoring, the
season-baseline comparison, the year manifest, year suite
statistics, and the year report. Tests use synthetic run logs
and a fake events journal (no game, no daemon). Live
verification (a real 336-day suite) is separate and waits for a
scheduled live turn.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import year_tier as yt  # noqa: E402
from dfagent_harness.scoring import parse_run_log  # noqa: E402

REPO = Path(__file__).resolve().parent.parent

UNIT_LINE = ("  {name} (Miner, 42y, F) Idle @ (94, 107, 175) | "
             "stress 0/6 (lvl 0) | hunger 100 thirst 100 sleep 0 | "
             "mood {mood} | wounds 0 | needs: none")

START_TICK = 101323


def _year_log(tmp: Path, name: str = "m1-year.jsonl",
              reason: str = "day complete",
              days: float = 336.0,
              mood: bool = True, citizens_end: int = 10,
              model: str = "qwen3.6-35b") -> Path:
    """A synthetic 336-day year run log: Still built, brew queued,
    one dwarf in a Fey mood that clears, 0 idle ticks, wealth
    flat, citizens 7 -> 10 (a migrant wave by the log path)."""
    start_tick = START_TICK
    end_tick = start_tick + int(days * 1200)
    snap1 = ("Stocks: drink 38, food 32, wood 124, stone 0. "
             "Bed: need 1 BED item to place — have 0\n"
             + UNIT_LINE.format(name="Urist McDwarf", mood="Fey"))
    snap2 = ("Stocks: drink 60, food 40, wood 100, stone 0. "
             "Bed: need 1 BED item to place — have 1\n"
             + UNIT_LINE.format(name="Urist McDwarf",
                                mood="none"))
    recs = [
        {"kind": "run_start", "days": days, "window": 150,
         "model": model, "mock": False,
         "ts": "2026-11-28T07:10:26.000000+00:00"},
        {"kind": "diary_citizens", "when": "start", "count": 7},
        {"kind": "start_tick", "start_tick": start_tick,
         "end_tick": end_tick, "date": "125-04-01"},
        {"kind": "snapshot", "tick_no": 1, "text": snap1,
         "suggestion": "build a still"},
        {"kind": "action", "tick_no": 1, "name": "build_workshop",
         "ok": True, "params": {"kind": "Still", "pos": [94, 107, 175]},
         "phrase": "build a Still"},
        {"kind": "snapshot", "tick_no": 2, "text": snap2,
         "suggestion": "run the brew task"},
        {"kind": "action", "tick_no": 2, "name": "queue_job",
         "ok": True, "params": {"building_id": 8, "job": "brew",
                                "count": 2},
         "phrase": "queue brew x2"},
    ]
    if not mood:
        # No mood at all: both snapshots read mood none.
        recs[3]["text"] = recs[3]["text"].replace(
            "mood Fey", "mood none")
    recs += [
        {"kind": "diary_citizens", "when": "end",
         "count": citizens_end},
        {"kind": "wealth", "when": "start", "fortress_value": 5418},
        {"kind": "wealth", "when": "end", "fortress_value": 6000},
        {"kind": "run_end", "reason": reason, "tick": end_tick,
         "end_tick": end_tick, "actions_taken": 2, "idle_ticks": 0,
         "ts": "2026-11-28T16:15:00.000000+00:00"},
    ]
    p = tmp / name
    p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    return p


def _season_log(tmp: Path, name: str = "m1-season.jsonl") -> Path:
    """An 84-day log (the season tier's shape): scoring it as a
    year must fail loudly."""
    return _year_log(tmp, name=name, days=84.0,
                     reason="day complete")


def _events_file(tmp: Path, name: str = "events.jsonl",
                 migrants: str = "wave", siege: str = "invasion",
                 winter: str = "survived",
                 winter_tick_offset: int = 300000) -> Path:
    """A daemon events journal for a year run.

    migrants: "wave" (3 citizen_new in one season), "trickle"
    (3 citizen_new spread over the year), "one" (a single new
    citizen), "none".
    siege: "invasion" (an invasion event), "party" (3 distinct
    hostiles in one season), "lone" (one hostile), "none".
    winter: "survived" (winter then spring), "no-spring"
    (winter, never spring), "none".
    """
    s = START_TICK
    rows = []
    if migrants == "wave":
        for i, uid in enumerate((101, 102, 103)):
            rows.append({"type": "citizen_new",
                         "tick": s + 100000 + i * 1000,
                         "data": {"unit_id": uid,
                                  "name": f"Migrant {uid}"},
                         "dedup_key": f"citizen_new:{uid}"})
    elif migrants == "trickle":
        for i, uid in enumerate((101, 102, 103)):
            rows.append({"type": "citizen_new",
                         "tick": s + 1000 + i * 150000,
                         "data": {"unit_id": uid,
                                  "name": f"Migrant {uid}"},
                         "dedup_key": f"citizen_new:{uid}"})
    elif migrants == "one":
        rows.append({"type": "citizen_new", "tick": s + 100000,
                     "data": {"unit_id": 101, "name": "Migrant 101"},
                     "dedup_key": "citizen_new:101"})
    if siege == "invasion":
        rows.append({"type": "invasion", "tick": s + 200000,
                     "data": {"args": ["goblin"]},
                     "dedup_key": None})
    elif siege == "party":
        for i, uid in enumerate((11, 12, 13)):
            rows.append({"type": "threat",
                         "tick": s + 200000 + i * 1000,
                         "data": {"unit_id": uid, "race": "goblin"},
                         "dedup_key": f"threat:{uid}"})
    elif siege == "lone":
        rows.append({"type": "threat", "tick": s + 200000,
                     "data": {"unit_id": 11, "race": "wolf"},
                     "dedup_key": "threat:11"})
    if winter == "survived":
        rows.append({"type": "season_change",
                     "tick": s + winter_tick_offset,
                     "data": {"season": "Winter",
                              "season_index": 3},
                     "dedup_key": "season:125:3"})
        rows.append({"type": "season_change", "tick": s + 380000,
                     "data": {"season": "Spring",
                              "season_index": 0},
                     "dedup_key": "season:126:0"})
        rows.append({"type": "year", "tick": s + 380000,
                     "data": {"year": 126},
                     "dedup_key": "year:126"})
    elif winter == "no-spring":
        rows.append({"type": "season_change",
                     "tick": s + winter_tick_offset,
                     "data": {"season": "Winter",
                              "season_index": 3},
                     "dedup_key": "season:125:3"})
    p = tmp / name
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return p


def _registry() -> dict:
    """The real registry shape as of 2026-11-29: S0 ready; S1
    verified with no start save; S2 verified 2026-11-29 with no
    start save registered (its gen saves live only in the
    verification note); S3 screened (seed 310031) but unverified;
    S4-S5 unverified."""
    return {"registry_version": 1, "scenarios": [
        {"id": "S0", "name": "anchor", "kind": "clean-base",
         "save": "region2-00125-04-01-clean", "verified": True},
        {"id": "S1", "name": "forested-flux-metal",
         "kind": "seeded-embark", "world_seed": 20261128,
         "verified": True},
        {"id": "S2", "name": "aquifer", "kind": "seeded-embark",
         "world_seed": 110276, "verified": True,
         "verification_note": "VERIFIED 2026-11-29: gen 1 + gen 2 "
         "agree; saves scenario-saves/S2/gen1-region7-00332-01-15 "
         "and gen2-region7-00332-01-15"},
        {"id": "S3", "name": "shallow-cavern",
         "kind": "seeded-embark", "world_seed": 310031,
         "verified": False},
        {"id": "S4", "name": "metal-poor",
         "kind": "seeded-embark", "world_seed": 410027,
         "verified": False},
        {"id": "S5", "name": "harsh-biome",
         "kind": "seeded-embark", "world_seed": 510271,
         "verified": False},
        {"id": "S6", "name": "held-out", "kind": "seeded-embark",
         "world_seed": 610273, "verified": False, "held_out": True},
    ]}


class TestYearConfig(unittest.TestCase):

    def test_defaults(self):
        cfg = yt.year_tier_config("qwen3.6-35b")
        self.assertEqual(cfg["tier"], "year")
        self.assertEqual(cfg["days"], 336)
        self.assertEqual(cfg["ticks"], 403200)
        self.assertEqual(cfg["decision_ticks"], 2688)
        self.assertEqual(cfg["ticks_per_decision_tick"], 150)
        self.assertEqual(cfg["decision_ticks_per_day"], 8)
        # Throughput D: the driver cap is 6, and the manifest
        # records it — keep this in step with
        # scripts/m1_driver.py MAX_ACTIONS_PER_TICK.
        self.assertEqual(cfg["max_actions_per_tick"], 6)
        self.assertEqual(cfg["provider"], "freeinference")
        self.assertEqual(cfg["scenarios"],
                         ["S0", "S1", "S2", "S3", "S4", "S5"])
        self.assertEqual(cfg["repeats"], 1)
        self.assertEqual(cfg["runs"], 6)

    def test_constants(self):
        self.assertEqual(yt.YEAR_DAYS, 336)
        self.assertEqual(yt.YEAR_TICKS, 336 * 1200)
        self.assertEqual(yt.YEAR_DECISION_TICKS, 336 * 8)

    def test_held_out_refused(self):
        with self.assertRaises(ValueError):
            yt.year_tier_config("qwen3.6-35b",
                                scenarios=["S0", "S6"])

    def test_unknown_scenario_refused(self):
        with self.assertRaises(ValueError):
            yt.year_tier_config("qwen3.6-35b", scenarios=["S9"])

    def test_unknown_provider_refused(self):
        with self.assertRaises(ValueError):
            yt.year_tier_config("qwen3.6-35b", provider="openai")

    def test_bad_repeats_refused(self):
        with self.assertRaises(ValueError):
            yt.year_tier_config("qwen3.6-35b", repeats=0)
        with self.assertRaises(TypeError):
            yt.year_tier_config("qwen3.6-35b", repeats="1")

    def test_empty_model_refused(self):
        with self.assertRaises(ValueError):
            yt.year_tier_config("")


class TestYearMatrix(unittest.TestCase):

    def test_matrix_statuses(self):
        matrix = yt.year_run_matrix(_registry())
        self.assertEqual([m["scenario_id"] for m in matrix],
                         ["S0", "S1", "S2", "S3", "S4", "S5"])
        by_id = {m["scenario_id"]: m for m in matrix}
        self.assertEqual(by_id["S0"]["status"], "ready")
        self.assertEqual(by_id["S0"]["start_save"],
                         "region2-00125-04-01-clean")
        # S1 and S2 are both verified with no start save
        # registered — the matrix must not call either ready,
        # even though S2's gen saves exist in its note.
        self.assertEqual(by_id["S1"]["status"],
                         "blocked-no-start-save")
        self.assertTrue(by_id["S1"]["verified"])
        self.assertEqual(by_id["S2"]["status"],
                         "blocked-no-start-save")
        self.assertTrue(by_id["S2"]["verified"])
        self.assertIsNone(by_id["S2"]["start_save"])
        for sid in ("S3", "S4", "S5"):
            self.assertEqual(by_id[sid]["status"],
                             "blocked-unverified")
        self.assertTrue(all(m["repeat"] == 1 for m in matrix))

    def test_missing_scenario_blocked(self):
        reg = _registry()
        reg["scenarios"] = [s for s in reg["scenarios"]
                            if s["id"] != "S3"]
        by_id = {m["scenario_id"]: m
                 for m in yt.year_run_matrix(reg)}
        self.assertEqual(by_id["S3"]["status"],
                         "blocked-missing-from-registry")

    def test_malformed_registry(self):
        with self.assertRaises(TypeError):
            yt.year_run_matrix(None)
        with self.assertRaises(TypeError):
            yt.year_run_matrix({"scenarios": "S0"})
        with self.assertRaises(TypeError):
            yt.year_run_matrix({"scenarios": [{"id": 3}]})


class TestEstimateWallClock(unittest.TestCase):

    def test_year_estimate(self):
        est = yt.estimate_wall_clock()
        self.assertEqual(est["seconds_per_day"], 97.0)
        self.assertAlmostEqual(est["hours_per_run"], 336 * 97 / 3600,
                               places=2)
        self.assertEqual(est["hours_per_run"], 9.05)
        self.assertAlmostEqual(est["hours_total"], 6 * 336 * 97 / 3600,
                               places=2)
        self.assertEqual(est["hours_total"], 54.32)
        # The daemon's live pace is far slower than the driver
        # pace the estimate uses — the estimate says so, with the
        # number: 2688 decision ticks at 2.5/min is ~17.9 h.
        self.assertAlmostEqual(est["daemon_hours_per_run"], 17.92,
                               places=2)
        self.assertIn("measure actual wall time", est["note"])

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            yt.estimate_wall_clock(days=0)
        with self.assertRaises(ValueError):
            yt.estimate_wall_clock(runs=0)
        with self.assertRaises(TypeError):
            yt.estimate_wall_clock(days="336")


class TestYearValidity(unittest.TestCase):

    def _run(self, tmp, reason="day complete", days=336.0):
        log = _year_log(tmp, reason=reason, days=days)
        return parse_run_log(log)

    def test_day_complete_reason_is_valid_for_year(self):
        with tempfile.TemporaryDirectory() as d:
            run = self._run(Path(d))
            verdict, reason = yt.year_validity(run)
            self.assertEqual(verdict, "valid")
            self.assertIn("day complete", reason)
            self.assertIn("336 days", reason)

    def test_year_complete_reason_is_valid(self):
        with tempfile.TemporaryDirectory() as d:
            run = self._run(Path(d), reason="year complete")
            verdict, _ = yt.year_validity(run)
            self.assertEqual(verdict, "valid")

    def test_fort_death_is_valid(self):
        with tempfile.TemporaryDirectory() as d:
            run = self._run(Path(d), reason="fort died of thirst")
            verdict, _ = yt.year_validity(run)
            self.assertEqual(verdict, "valid")

    def test_infra_is_discarded(self):
        with tempfile.TemporaryDirectory() as d:
            run = self._run(Path(d), reason="daemon crash")
            verdict, _ = yt.year_validity(run)
            self.assertEqual(verdict, "discarded")

    def test_season_log_is_not_a_year_run(self):
        with tempfile.TemporaryDirectory() as d:
            run = self._run(Path(d), days=84.0)
            verdict, reason = yt.year_validity(run)
            self.assertEqual(verdict, "unclassified")
            self.assertIn("not a year run", reason)

    def test_missing_days_is_unclassified(self):
        verdict, _ = yt.year_validity({"run_end": {}})
        self.assertEqual(verdict, "unclassified")

    def test_malformed_run(self):
        with self.assertRaises(TypeError):
            yt.year_validity(None)
        with self.assertRaises(TypeError):
            yt.year_validity("year")


class TestYearMilestones(unittest.TestCase):

    def test_all_four_detected(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            events = _events_file(tmp)
            run = parse_run_log(log)
            achieved, reasons = yt.year_milestones_from_log(
                run, events_path=events)
            self.assertEqual(achieved, {"first migrant wave",
                                        "first siege/ambush",
                                        "first winter survived",
                                        "first mood resolved"})
            self.assertIn("migrant wave",
                          reasons["first migrant wave"])
            self.assertIn("invasion",
                          reasons["first siege/ambush"])
            self.assertIn("winter survived",
                          reasons["first winter survived"])
            self.assertIn("Urist McDwarf",
                          reasons["first mood resolved"])

    def test_migrant_wave_from_log_counts(self):
        # No journal: the citizen count 7 -> 10 is the evidence.
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            run = parse_run_log(log)
            achieved, reasons = yt.year_milestones_from_log(run)
            self.assertIn("first migrant wave", achieved)
            self.assertIn("7 -> 10",
                          reasons["first migrant wave"])
            self.assertIn("no events journal",
                          reasons["first migrant wave"])

    def test_one_new_citizen_is_not_a_wave(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp, citizens_end=8)
            events = _events_file(tmp, migrants="one",
                                  siege="none", winter="none")
            run = parse_run_log(log)
            achieved, reasons = yt.year_milestones_from_log(
                run, events_path=events)
            self.assertNotIn("first migrant wave", achieved)
            self.assertIn("trickle",
                          reasons["first migrant wave"])

    def test_trickle_is_not_a_wave(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            events = _events_file(tmp, migrants="trickle",
                                  siege="none", winter="none")
            run = parse_run_log(log)
            achieved, reasons = yt.year_milestones_from_log(
                run, events_path=events)
            self.assertNotIn("first migrant wave", achieved)
            self.assertIn("trickle",
                          reasons["first migrant wave"])

    def test_no_migrants_at_all(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp, citizens_end=7)
            events = _events_file(tmp, migrants="none",
                                  siege="none", winter="none")
            run = parse_run_log(log)
            achieved, reasons = yt.year_milestones_from_log(
                run, events_path=events)
            self.assertNotIn("first migrant wave", achieved)
            self.assertIn("no citizen_new",
                          reasons["first migrant wave"])

    def test_siege_party_without_invasion_event(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            events = _events_file(tmp, migrants="none",
                                  siege="party", winter="none")
            run = parse_run_log(log)
            achieved, reasons = yt.year_milestones_from_log(
                run, events_path=events)
            self.assertIn("first siege/ambush", achieved)
            self.assertIn("3 distinct hostile",
                          reasons["first siege/ambush"])

    def test_lone_hostile_is_not_a_siege(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            events = _events_file(tmp, migrants="none",
                                  siege="lone", winter="none")
            run = parse_run_log(log)
            achieved, reasons = yt.year_milestones_from_log(
                run, events_path=events)
            self.assertNotIn("first siege/ambush", achieved)
            self.assertIn("lone hostile",
                          reasons["first siege/ambush"])

    def test_siege_not_detectable_without_journal(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            run = parse_run_log(log)
            achieved, reasons = yt.year_milestones_from_log(run)
            self.assertNotIn("first siege/ambush", achieved)
            self.assertIn("not detectable",
                          reasons["first siege/ambush"])

    def test_winter_survived_from_log_counts(self):
        # No journal: a full year from 125-04-01 with the fort
        # alive at 10 citizens necessarily spans winter.
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            run = parse_run_log(log)
            achieved, reasons = yt.year_milestones_from_log(run)
            self.assertIn("first winter survived", achieved)
            self.assertIn("lived through winter",
                          reasons["first winter survived"])

    def test_winter_not_survived_when_run_ends_in_winter(self):
        # A 200-day run from 125-04-01 ends in month 11 (winter):
        # winter began in the journal, no spring followed, and
        # the log never reached the next year — no winter was
        # survived. Winter starts at day 168 (month 10), so the
        # winter event sits at day 168 + 100 ticks.
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp, days=200.0)
            events = _events_file(tmp, migrants="none",
                                  siege="none", winter="no-spring",
                                  winter_tick_offset=201700)
            run = parse_run_log(log)
            achieved, reasons = yt.year_milestones_from_log(
                run, events_path=events)
            self.assertNotIn("first winter survived", achieved)
            self.assertIn("never reached the next year",
                          reasons["first winter survived"])

    def test_winter_journal_gap_falls_back_to_log(self):
        # Journal shows winter but no spring (a polling gap) —
        # the full-year log still proves winter was survived.
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            events = _events_file(tmp, migrants="none",
                                  siege="none", winter="no-spring")
            run = parse_run_log(log)
            achieved, reasons = yt.year_milestones_from_log(
                run, events_path=events)
            self.assertIn("first winter survived", achieved)

    def test_mood_never_seen_is_not_resolved(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp, mood=False)
            run = parse_run_log(log)
            achieved, reasons = yt.year_milestones_from_log(run)
            self.assertNotIn("first mood resolved", achieved)
            self.assertIn("no dwarf seen in a strange mood",
                          reasons["first mood resolved"])

    def test_vanished_dwarf_is_not_resolved(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            # Second snapshot loses the dwarf entirely.
            lines = [json.loads(l) for l in
                     log.read_text().splitlines() if l.strip()]
            for r in lines:
                if r.get("kind") == "snapshot" and \
                        r.get("tick_no") == 2:
                    r["text"] = ("Stocks: drink 60, food 40, "
                                 "wood 100, stone 0.")
            p = tmp / "vanished.jsonl"
            p.write_text("\n".join(json.dumps(r) for r in lines))
            run = parse_run_log(p)
            achieved, reasons = yt.year_milestones_from_log(run)
            self.assertNotIn("first mood resolved", achieved)
            self.assertIn("is not a resolved mood",
                          reasons["first mood resolved"])

    def test_trade_and_artifact_not_detectable(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            events = _events_file(tmp)
            run = parse_run_log(log)
            _, reasons = yt.year_milestones_from_log(
                run, events_path=events)
            self.assertIn("not detectable", reasons["first trade"])
            self.assertIn("not detectable",
                          reasons["first caravan traded"])
            self.assertIn("not detectable",
                          reasons["first artifact"])
            self.assertIn("unvalidated",
                          reasons["first artifact"])

    def test_year_evidence_counts(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            events = _events_file(tmp)
            run = parse_run_log(log)
            ev = yt.year_evidence(run, events_path=events)
            self.assertEqual(ev["citizen_new_events"], 3)
            self.assertEqual(ev["hostile_units"], 0)
            self.assertEqual(ev["invasion_events"], 1)
            self.assertTrue(ev["winter_seen"])
            self.assertEqual(ev["citizens_start"], 7)
            self.assertEqual(ev["citizens_end"], 10)

    def test_year_evidence_unknown_without_journal(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            run = parse_run_log(log)
            ev = yt.year_evidence(run)
            self.assertIsNone(ev["citizen_new_events"])
            self.assertIsNone(ev["hostile_units"])
            self.assertIsNone(ev["invasion_events"])
            self.assertIsNone(ev["winter_seen"])
            self.assertEqual(ev["citizens_end"], 10)


class TestScoreYearRun(unittest.TestCase):

    def test_season_log_raises(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _season_log(tmp)
            with self.assertRaises(ValueError):
                yt.score_year_run(log)

    def test_tickless_failure_scores_observed_days(self):
        # A five-failure run_end has no tick. It must not be scored
        # against the planned end_tick (336 days) when the last
        # clock observation is only 100.04 days in.
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp, reason="model failed 5 ticks in a row")
            recs = [json.loads(line) for line in
                    log.read_text().splitlines() if line]
            for r in recs:
                if r.get("kind") == "run_end":
                    r.pop("tick", None)
            recs.insert(-1, {"kind": "clock_advance",
                             "tick_before": 220000,
                             "tick_after": 221372})
            p = tmp / "m1-year-tickless.jsonl"
            p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
            scored = yt.score_year_run(p)
            self.assertAlmostEqual(scored["days_lasted"], 100.04)
            self.assertAlmostEqual(
                scored["score_v1"]["dimensions"]["survival"], 29.8)
            self.assertEqual(scored["validity"], "unclassified")

    def test_active_multisegment_uses_latest_model_and_in_progress(self):
        # A run_resume after the last run_end starts a current
        # segment. The year report must name the model its calls
        # actually used, not the run_start model, and must not call
        # the old run_end the current verdict.
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            recs = [json.loads(line) for line in
                    log.read_text().splitlines() if line]
            recs += [
                {"kind": "run_resume",
                 "resumed_from": str(log), "prev_last_tick": 504523,
                 "resume_tick": 504523, "tick_gap": 0,
                 "days_planned": 336.0, "start_tick": START_TICK,
                 "end_tick": 504523, "model": "qwen3.6-35b"},
                {"kind": "model_call", "tick_no": 9,
                 "model": "deepseek-v4-flash-0731"},
            ]
            p = tmp / "m1-year-active.jsonl"
            p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
            scored = yt.score_year_run(p)
            self.assertEqual(scored["manifest"]["model"],
                             "deepseek-v4-flash-0731")
            self.assertEqual(scored["run_summary"]["model"],
                             "deepseek-v4-flash-0731")
            self.assertEqual(scored["run_summary"]["end_reason"],
                             "in progress")
            self.assertTrue(
                scored["score_v1"]["evidence"]["in_progress"])
            self.assertEqual(scored["validity"], "in_progress")
            self.assertIn("in progress", scored["validity_reason"])
            self.assertEqual(scored["manifest"]["validity"],
                             "in_progress")
            self.assertNotIn("first winter survived",
                             scored["year_milestones"])
            self.assertIn(
                "in progress",
                scored["year_milestone_reasons"]["first winter survived"])

    def test_year_scores(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            events = _events_file(tmp)
            scored = yt.score_year_run(
                log, events_path=events, scenario_id="S0", repeat=1)
            self.assertEqual(scored["tier"], "year")
            self.assertEqual(scored["days_planned"], 336)
            self.assertEqual(scored["days_lasted"], 336.0)
            self.assertEqual(scored["validity"], "valid")
            self.assertIn("day complete",
                          scored["validity_reason"])
            self.assertIn("composite", scored["score_v1"])
            self.assertEqual(scored["score_v1"]["dimensions"]
                             ["survival"], 100.0)
            self.assertEqual(scored["year_milestones"],
                             ["first migrant wave",
                              "first mood resolved",
                              "first siege/ambush",
                              "first winter survived"])
            # Year milestones ARE folded into v1 (wired 2026-11-29):
            # the v1 milestone set now includes them, at +2 each.
            self.assertEqual(
                scored["year_milestone_bonus_would_be"], 8.0)
            self.assertIn("first migrant wave",
                          scored["score_v1"]["milestones"])
            self.assertIn("first siege/ambush",
                          scored["score_v1"]["milestones"])
            self.assertIn("first winter survived",
                          scored["score_v1"]["milestones"])
            self.assertIn("first mood resolved",
                          scored["score_v1"]["milestones"])
            self.assertEqual(
                scored["year_evidence"]["invasion_events"], 1)
            self.assertIn("manifest", scored)
            self.assertEqual(scored["manifest"]["tier"], "year")

    def test_year_wall_clock_reported(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            scored = yt.score_year_run(log)
            wall = scored["wall_clock"]
            self.assertAlmostEqual(wall["actual_hours"], 9.08,
                                   places=2)
            self.assertEqual(wall["estimated_hours_per_run"], 9.05)
            self.assertAlmostEqual(wall["daemon_hours_per_run"],
                                   17.92, places=2)

    def test_season_baseline_comparison_plumbed(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            baseline = {"median": 88.0, "q1": 85.0, "q3": 91.0,
                        "n": 6, "survival_rate": 1.0}
            scored = yt.score_year_run(log,
                                       season_baseline=baseline)
            comp = scored["season_baseline_comparison"]
            self.assertIsNotNone(comp)
            self.assertEqual(comp["season_median_v1"], 88.0)
            self.assertEqual(comp["season_n"], 6)


class TestCompareToSeasonBaseline(unittest.TestCase):

    def test_within_iqr(self):
        base = {"median": 88.0, "q1": 85.0, "q3": 91.0, "n": 6}
        out = yt.compare_to_season_baseline(87.0, base)
        self.assertTrue(out["within_season_iqr"])
        self.assertAlmostEqual(out["delta"], -1.0, places=1)
        self.assertIn("inside the season-tier IQR", out["verdict"])

    def test_above_iqr(self):
        base = {"median": 88.0, "q1": 85.0, "q3": 91.0, "n": 6}
        out = yt.compare_to_season_baseline(95.0, base)
        self.assertFalse(out["within_season_iqr"])
        self.assertIn("above", out["verdict"])
        self.assertIn("not conclusive", out["verdict"])

    def test_below_iqr(self):
        base = {"median": 88.0, "q1": 85.0, "q3": 91.0, "n": 6}
        out = yt.compare_to_season_baseline(70.0, base)
        self.assertFalse(out["within_season_iqr"])
        self.assertIn("below", out["verdict"])

    def test_thin_baseline_gives_no_comparison(self):
        base = {"median": 88.0, "q1": 85.0, "q3": 91.0, "n": 2}
        out = yt.compare_to_season_baseline(87.0, base)
        self.assertIsNone(out["within_season_iqr"])
        self.assertIn("too thin", out["verdict"])
        out2 = yt.compare_to_season_baseline(
            87.0, {"median": 88.0, "n": 6})
        self.assertIn("too thin", out2["verdict"])

    def test_malformed_inputs(self):
        with self.assertRaises(TypeError):
            yt.compare_to_season_baseline("87", {})
        with self.assertRaises(TypeError):
            yt.compare_to_season_baseline(87.0, None)


class TestYearManifest(unittest.TestCase):

    def test_build_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            events = _events_file(tmp)
            manifest = yt.build_year_manifest(
                log, events_path=events, scenario_id="S0",
                repeat=1)
            self.assertEqual(manifest["tier"], "year")
            self.assertEqual(manifest["validity"], "valid")
            self.assertIn("year", manifest)
            self.assertEqual(manifest["year"]["milestones"],
                             ["first migrant wave",
                              "first mood resolved",
                              "first siege/ambush",
                              "first winter survived"])
            self.assertEqual(
                manifest["year"]["evidence"]["invasion_events"], 1)
            self.assertTrue(any("day complete" in g
                                for g in manifest["gaps"]))
            out = yt.write_year_manifest(
                log, events_path=events, scenario_id="S0", repeat=1)
            self.assertTrue(out.exists())
            self.assertEqual(out.name, "m1-year.jsonl"
                             ".year-manifest.json")
            loaded = yt.load_year_manifest(out)
            self.assertEqual(loaded["tier"], "year")
            self.assertEqual(loaded["year"]["milestones"],
                             ["first migrant wave",
                              "first mood resolved",
                              "first siege/ambush",
                              "first winter survived"])

    def test_manifest_without_events(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            manifest = yt.build_year_manifest(log, scenario_id="S0")
            self.assertIsNone(
                manifest["year"]["evidence"]["invasion_events"])
            self.assertTrue(any("no events journal" in g
                                for g in manifest["gaps"]))


class TestYearSuiteStats(unittest.TestCase):

    def _manifest(self, tmp, name, composite_override=None):
        log = _year_log(tmp, name=name)
        m = yt.build_year_manifest(log, scenario_id="S0",
                                   repeat=1)
        if composite_override is not None:
            m["score_v1"] = dict(m["score_v1"])
            m["score_v1"]["composite"] = composite_override
        return m

    def test_suite_stats(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            m1 = self._manifest(tmp, "a.jsonl", 88.0)
            m1["scenario_id"] = "S0"
            m2 = self._manifest(tmp, "b.jsonl", 92.0)
            m2["scenario_id"] = "S1"
            stats = yt.year_suite_stats([m1, m2])
            self.assertEqual(stats["n"], 2)
            self.assertEqual(stats["median"], 90.0)
            self.assertEqual(stats["survival_rate"], 1.0)
            self.assertEqual(stats["scenarios_covered"],
                             ["S0", "S1"])
            # One repeat per scenario: no reliability rate.
            self.assertIsNone(stats["both_repeats_survived_rate"])
            self.assertIn("first winter survived",
                          stats["year_milestones_seen"])

    def test_malformed_manifests(self):
        with self.assertRaises(TypeError):
            yt.year_suite_stats(None)
        with self.assertRaises(TypeError):
            yt.year_suite_stats([None])


class TestFormatYearSummary(unittest.TestCase):

    def test_summary_shape(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _year_log(tmp)
            events = _events_file(tmp)
            baseline = {"median": 88.0, "q1": 85.0, "q3": 91.0,
                        "n": 6}
            manifest = yt.build_year_manifest(
                log, events_path=events, scenario_id="S0",
                repeat=1, season_baseline=baseline)
            text = yt.format_year_summary(manifest)
            self.assertIn("Year run", text)
            self.assertIn("S0", text)
            self.assertIn("336.0/336 day(s)", text)
            self.assertIn("Score:", text)
            self.assertIn("first migrant wave", text)
            self.assertIn("Wall clock:", text)
            self.assertIn("daemon pace would be", text)
            self.assertIn("Season-tier baseline:", text)
            self.assertIn("Not recorded: first trade", text)

    def test_malformed_manifest(self):
        with self.assertRaises(TypeError):
            yt.format_year_summary(None)


if __name__ == "__main__":
    unittest.main()
