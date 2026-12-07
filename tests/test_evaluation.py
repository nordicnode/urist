"""Offline tests for the evaluation framework (docs/EVALUATION.md).

The benchmark layer on top of scoring.py: run manifests, the failure
taxonomy, score v2, suite statistics, the scenario registry, the
eval_runs leaderboard table, and the suite runner. These tests use
synthetic run logs and a fake Store (no game, no daemon). Live
verification (scenario generation, a real multi-day suite, the
baselines) is separate and waits for a scheduled live turn.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                      / "scripts"))

from dfagent_harness import evaluation as ev  # noqa: E402
from dfagent_harness.evaluation import (  # noqa: E402
    WEIGHTS_V2, build_manifest,
    classify_action_failure, classify_model_failure,
    composite_v2, craft_share_cap, expansion_score,
    failure_taxonomy, load_scenarios, median,
    milestones_v2_from_log, ordering_verdict, quartiles,
    render_leaderboard_md, suite_stats, validity_verdict)
from dfagent_harness.scoring import Leaderboard  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


def _synthetic_log(tmp: Path, name: str = "m1-test.jsonl",
                   reason: str = "day complete",
                   model: str = "deepseek-v4.1-flash") -> Path:
    """A one-day run log: still built, brew queued, one failed brew
    (material shortage), one IncompleteRead, 0 idle ticks."""
    recs = [
        {"kind": "run_start", "days": 1.0, "window": 150,
         "model": model, "mock": False,
         "ts": "2026-11-27T07:10:26.000000+00:00"},
        {"kind": "diary_citizens", "when": "start", "count": 7},
        {"kind": "start_tick", "start_tick": 101323,
         "end_tick": 102523, "date": "125-04-01"},
        {"kind": "snapshot", "tick_no": 1,
         "text": "Stocks: drink 38, food 32, wood 124, stone 0. "
                 "Bed: need 1 BED item to place — have 0",
         "suggestion": "build a still"},
        {"kind": "action", "tick_no": 1, "name": "build_workshop",
         "ok": True, "params": {"kind": "Still", "pos": [94, 107, 175]},
         "phrase": "build a Still"},
        {"kind": "action", "tick_no": 1, "name": "queue_job",
         "ok": True, "params": {"building_id": 7, "job": "make_bed",
                                "count": 1},
         "phrase": "queue make_bed x1"},
        {"kind": "snapshot", "tick_no": 2,
         "text": "Stocks: drink 35, food 32, wood 124, stone 0. "
                 "Bed: need 1 BED item to place — have 1",
         "suggestion": "run the brew task"},
        {"kind": "action", "tick_no": 2, "name": "queue_job",
         "ok": True, "params": {"building_id": 8, "job": "brew",
                                "count": 2},
         "phrase": "queue brew x2"},
        {"kind": "action", "tick_no": 2, "name": "queue_job",
         "ok": True, "params": {"building_id": 7, "job": "make_barrel",
                                "count": 3},
         "phrase": "queue make_barrel x3"},
        {"kind": "action", "tick_no": 2, "name": "queue_job",
         "ok": False, "params": {"building_id": 8, "job": "brew",
                                 "count": 1},
         "phrase": "queue brew x1",
         "reason": "cannot queue brew x1 on building #8: material "
                   "shortage — need 3 in total (1 empty barrel "
                   "each), have 2 — queue make_barrel at the "
                   "carpenter #7"},
        {"kind": "model_failure", "tick_no": 3,
         "error": "IncompleteRead(0 bytes read)", "consecutive": 1},
        {"kind": "snapshot", "tick_no": 3,
         "text": "Stocks: drink 39, food 32, wood 124, stone 0. "
                 "Bed: need 1 BED item to place — have 1",
         "suggestion": "queue make_barrel"},
        {"kind": "diary_citizens", "when": "end", "count": 7},
        {"kind": "wealth", "when": "start", "fortress_value": 5418},
        {"kind": "wealth", "when": "end", "fortress_value": 5410},
        {"kind": "run_end", "reason": reason, "tick": 102523,
         "end_tick": 102523, "actions_taken": 5, "idle_ticks": 0,
         "ts": "2026-11-27T07:12:03.000000+00:00"},
    ]
    p = tmp / name
    p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    return p


class TestFailureTaxonomy(unittest.TestCase):

    def test_model_failure_kinds(self):
        self.assertEqual(classify_model_failure(
            "IncompleteRead(0 bytes read)"), "transport")
        self.assertEqual(classify_model_failure(
            "Free Pi chat -> HTTP 429: concurrent"), "provider")
        self.assertEqual(classify_model_failure(
            "Free Pi chat -> HTTP 401: bad token"), "provider")
        self.assertEqual(classify_model_failure(
            "JSON parse failed: no choices"), "parse")
        self.assertEqual(classify_model_failure(
            "request timed out after 180s"), "timeout")
        self.assertEqual(classify_model_failure(
            "something entirely new"), "unclassified")

    def test_action_failure_kinds(self):
        self.assertEqual(classify_action_failure(
            "cannot queue brew x1: material shortage — need 3, "
            "have 2 — queue make_barrel at the carpenter #7"),
            "harness_refusal_named_fix")
        self.assertEqual(classify_action_failure(
            "unknown action: frobnicate"), "model_error")
        self.assertEqual(classify_action_failure(
            "no path to the site"), "game_constraint")
        self.assertEqual(classify_action_failure(
            "something entirely new"), "unclassified")

    def test_taxonomy_counts(self):
        from dfagent_harness.scoring import parse_run_log
        with tempfile.TemporaryDirectory() as d:
            log = _synthetic_log(Path(d))
            run = parse_run_log(log)
            tax = failure_taxonomy(run)
        self.assertEqual(tax["model_failures"], {"transport": 1})
        self.assertEqual(tax["action_failures"],
                         {"harness_refusal_named_fix": 1})
        self.assertEqual(tax["model_failures_unclassified"], [])
        self.assertEqual(tax["action_failures_unclassified"], [])


class TestValidity(unittest.TestCase):

    def _run(self, reason):
        from dfagent_harness.scoring import parse_run_log
        with tempfile.TemporaryDirectory() as d:
            log = _synthetic_log(Path(d), reason=reason)
            return parse_run_log(log)

    def test_day_complete_is_valid(self):
        verdict, _ = validity_verdict(self._run("day complete"))
        self.assertEqual(verdict, "valid")

    def test_fort_death_is_valid(self):
        verdict, _ = validity_verdict(
            self._run("fort died of thirst"))
        self.assertEqual(verdict, "valid")

    def test_infra_is_discarded(self):
        verdict, _ = validity_verdict(self._run("VM reboot"))
        self.assertEqual(verdict, "discarded")

    def test_unknown_reason_is_unclassified(self):
        verdict, _ = validity_verdict(self._run("hard error"))
        self.assertEqual(verdict, "unclassified")

    def test_in_progress_is_not_a_finished_verdict(self):
        from dfagent_harness.scoring import parse_run_log
        with tempfile.TemporaryDirectory() as d:
            log = _synthetic_log(Path(d))
            recs = [json.loads(line) for line in
                    log.read_text().splitlines() if line]
            recs.append({"kind": "run_resume",
                         "resumed_from": str(log),
                         "prev_last_tick": 102523,
                         "resume_tick": 102523, "tick_gap": 0,
                         "days_planned": 1.0, "start_tick": 101323,
                         "end_tick": 102523,
                         "model": "deepseek-v4.1-flash"})
            p = Path(d) / "m1-active.jsonl"
            p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
            verdict, reason = validity_verdict(parse_run_log(p))
        self.assertEqual(verdict, "in_progress")
        self.assertIn("in progress", reason)
        self.assertNotIn("day complete", reason)


class TestManifest(unittest.TestCase):

    def test_manifest_fields_and_gaps(self):
        with tempfile.TemporaryDirectory() as d:
            log = _synthetic_log(Path(d))
            m = build_manifest(log, scenario_id="S0", tier="day",
                               repeat=1)
        self.assertEqual(m["manifest_version"], 1)
        self.assertEqual(m["model"], "deepseek-v4.1-flash")
        self.assertEqual(m["model_resolved"],
                         "deepseek-v4.1-flash-1017")
        self.assertEqual(m["provider"], "free-pi")
        self.assertEqual(m["model_params"], {"temperature": 0.2})
        self.assertEqual(m["scenario_id"], "S0")
        self.assertEqual(m["validity"], "valid")
        # Nothing invented: no tokens, no harness commit, no
        # protocol version in a legacy log.
        self.assertIsNone(m["efficiency"]["tokens_in"])
        self.assertIsNone(m["efficiency"]["tokens_out"])
        self.assertIsNone(m["harness_commit"])
        self.assertIsNone(m["protocol_version"])
        self.assertIn("harness_commit (not recorded in the log",
                      " ".join(m["gaps"]))
        self.assertTrue(any(g.startswith("protocol_version")
                            for g in m["gaps"]))
        # Wall clock is derivable from the log timestamps: 97 s.
        self.assertAlmostEqual(m["efficiency"]["wall_clock_s"], 97.0)
        self.assertAlmostEqual(
            m["efficiency"]["wall_clock_s_per_day"], 97.0)
        self.assertEqual(m["efficiency"]["cost_usd"], 0.0)
        # The score is embedded so it can be recomputed.
        # 93.7, not 96.2: GLM P4 — the synthetic log has no store
        # coverage, so needs is 75 (dangerous half unmeasured).
        self.assertAlmostEqual(m["score_v1"]["composite"], 93.7,
                               places=1)

    def test_manifest_with_model_call_records(self):
        with tempfile.TemporaryDirectory() as d:
            log = _synthetic_log(Path(d))
            recs = [json.loads(line) for line in
                    log.read_text().splitlines()]
            recs.insert(2, {"kind": "model_call", "tick_no": 1,
                            "prompt_tokens": 12000,
                            "completion_tokens": 300,
                            "latency_s": 2.5})
            log.write_text("\n".join(json.dumps(r) for r in recs)
                           + "\n")
            m = build_manifest(log)
        self.assertEqual(m["efficiency"]["tokens_in"], 12000)
        self.assertEqual(m["efficiency"]["tokens_out"], 300)
        self.assertEqual(m["efficiency"]["tokens_per_day"], 12300)
        self.assertNotIn("tokens_in / tokens_out (no model_call "
                         "records; the Free Pi client discards the "
                         "usage field)", m["gaps"])

    def test_manifest_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            log = _synthetic_log(Path(d))
            out = ev.write_manifest(log, scenario_id="S0",
                                    tier="day", repeat=1)
            loaded = ev.load_manifest(out)
        self.assertEqual(loaded["scenario_id"], "S0")
        self.assertEqual(loaded["score_v1"]["composite"], 93.7)


class TestScoreV2(unittest.TestCase):

    def test_weights_sum_to_100(self):
        self.assertAlmostEqual(sum(WEIGHTS_V2.values()), 100.0)

    def test_expansion_counts_systems_once(self):
        actions = [
            {"name": "build_workshop", "ok": True,
             "params": {"kind": "Still"}},
            {"name": "queue_job", "ok": True,
             "params": {"job": "make_bed"}},
            {"name": "queue_job", "ok": True,
             "params": {"job": "make_barrel"}},
            {"name": "queue_job", "ok": True,
             "params": {"job": "brew"}},
            {"name": "build_farm_plot", "ok": True, "params": {}},
            {"name": "queue_job", "ok": False,
             "params": {"job": "engrave"}},
        ]
        score, used = expansion_score(actions)
        # Still (no system), make_bed + make_barrel (crafts once),
        # brew (no system), farm plot (farming). Failed engrave
        # does not count.
        self.assertEqual(used, {"crafts", "farming"})
        self.assertAlmostEqual(score, 100.0 * 2 / 8)

    def test_v2_partial_until_gated_dimensions_land(self):
        with tempfile.TemporaryDirectory() as d:
            log = _synthetic_log(Path(d))
            v2 = ev.compute_score_v2(log)
        self.assertIsNone(v2["composite_v2"])
        self.assertFalse(v2["v2_published"])
        self.assertEqual(v2["dimensions_v2"]["expansion"], 12.5)
        self.assertIsNone(v2["dimensions_v2"]["economy"])
        self.assertIsNone(v2["dimensions_v2"]["defense"])
        self.assertIsNone(v2["dimensions_v2"]["diplomacy"])
        self.assertEqual(v2["composite_v1"], 93.7)

    def test_composite_v2_full(self):
        dims = dict(WEIGHTS_V2)
        dims = {k: 100.0 for k in WEIGHTS_V2}
        self.assertEqual(composite_v2(dims, set()), 100.0)
        dims["survival"] = 50.0
        # 25 points of survival at 50 instead of 100: -12.5.
        self.assertAlmostEqual(composite_v2(dims, set()), 87.5)
        self.assertAlmostEqual(
            composite_v2(dims, {"first brew", "first bed"}), 91.5)
        partial = dict(dims)
        partial["economy"] = None
        self.assertIsNone(composite_v2(partial, set()))

    def test_milestones_v2(self):
        from dfagent_harness.scoring import parse_run_log
        with tempfile.TemporaryDirectory() as d:
            log = _synthetic_log(Path(d))
            run = parse_run_log(log)
            achieved, reasons = milestones_v2_from_log(run)
        # No siege, no trade, no artifact, no population rise.
        self.assertEqual(achieved, set())
        self.assertIn("not detectable", reasons["first caravan traded"])
        self.assertIn("not detectable", reasons["first artifact"])

    def test_milestone_siege_survived(self):
        from dfagent_harness.scoring import parse_run_log
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _synthetic_log(tmp)
            events = tmp / "events.jsonl"
            events.write_text(json.dumps(
                {"tick": 101500, "type": "hostile_spawn",
                 "data": {"unit_id": 9999}}) + "\n")
            run = parse_run_log(log)
            achieved, _ = milestones_v2_from_log(run, events)
        self.assertIn("first siege survived", achieved)

    def test_milestone_migrant_wave_housed(self):
        from dfagent_harness.scoring import parse_run_log
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            recs = [json.loads(line) for line in
                    _synthetic_log(tmp).read_text().splitlines()]
            for r in recs:
                if r.get("kind") == "diary_citizens" \
                        and r.get("when") == "end":
                    r["count"] = 10
            log = tmp / "m1-migrants.jsonl"
            log.write_text("\n".join(json.dumps(r) for r in recs)
                           + "\n")
            run = parse_run_log(log)
            achieved, _ = milestones_v2_from_log(run)
        # Population 7 -> 10 and a bed item available (have 1).
        self.assertIn("first migrant wave housed", achieved)

    def test_craft_share_cap_is_proposed_not_adopted(self):
        # Cap binds at the built value: non-craft growth (10) plus
        # min(craft 90, built 40) = 50.
        self.assertEqual(craft_share_cap(100.0, 90.0, 40.0), 50.0)
        self.assertEqual(craft_share_cap(30.0, 10.0, 40.0), 30.0)
        self.assertEqual(craft_share_cap(0.0, 0.0, 0.0), 0.0)


class TestSuiteStats(unittest.TestCase):

    def test_median_and_quartiles(self):
        self.assertEqual(median([1, 2, 3]), 2.0)
        self.assertEqual(median([]), None)
        q1, med, q3 = quartiles([80, 85, 90, 95])
        self.assertEqual(med, 87.5)
        self.assertTrue(q1 < med < q3)

    def test_suite_stats(self):
        entries = [
            {"composite": 91.8, "survived": True, "scenario_id": "S0"},
            {"composite": 91.7, "survived": True, "scenario_id": "S0"},
            {"composite": 40.0, "survived": False, "scenario_id": "S1"},
        ]
        stats = suite_stats(entries)
        self.assertEqual(stats["n"], 3)
        self.assertEqual(stats["median"], 91.7)
        self.assertAlmostEqual(stats["survival_rate"], 2 / 3)
        self.assertEqual(stats["per_scenario"]["S0"]["n"], 2)
        self.assertEqual(stats["per_scenario"]["S1"]["n"], 1)

    def test_both_repeats_survived(self):
        entries = [
            {"composite": 90.0, "survived": True, "scenario_id": "S0"},
            {"composite": 91.0, "survived": True, "scenario_id": "S0"},
            {"composite": 50.0, "survived": True, "scenario_id": "S1"},
            {"composite": 20.0, "survived": False, "scenario_id": "S1"},
        ]
        stats = suite_stats(entries)
        self.assertAlmostEqual(stats["both_repeats_survived_rate"],
                               0.5)

    def test_ordering_verdict(self):
        a = {"q1": 80.0, "q3": 90.0, "median": 85.0}
        b = {"q1": 82.0, "q3": 92.0, "median": 87.0}
        self.assertIn("no ordering established",
                      ordering_verdict(a, b))
        c = {"q1": 91.0, "q3": 95.0, "median": 93.0}
        self.assertIn("ordering established",
                      ordering_verdict(a, c))
        self.assertIn("too few runs",
                      ordering_verdict({"q1": None, "q3": None,
                                        "median": None}, a))


class TestScenarioRegistry(unittest.TestCase):

    def test_loads_and_anchor_verified(self):
        registry = load_scenarios()
        self.assertEqual(len(registry["scenarios"]), 7)
        held_out = [s for s in registry["scenarios"]
                    if s.get("held_out")]
        self.assertEqual(len(held_out), 1)
        self.assertEqual(held_out[0]["id"], "S6")
        # The S0 anchor save lives in saves-clean/, which is
        # local-only (gitignored): on a fresh checkout it is
        # absent and the anchor cannot be verified, so skip that
        # assertion instead of failing (CI has no saves-clean).
        anchor = next((s for s in registry["scenarios"]
                       if s.get("id") == "S0"), None)
        save = anchor.get("save") if anchor else None
        if not save or not (REPO / "saves-clean" / save).is_dir():
            self.skipTest("S0 anchor save not present in saves-clean/")
        self.assertTrue(ev.anchor_verified(registry))
        unverified = [s["id"] for s in registry["scenarios"]
                      if not s.get("verified")]
        self.assertEqual(unverified, [])
        # S2 is verified live: gen 1 + gen 2 agreed (6 matches,
        # target 34,23, region 7, seed 110276, salt warning).
        s2 = next(s for s in registry["scenarios"]
                  if s["id"] == "S2")
        self.assertTrue(s2["verified"])
        self.assertEqual(s2["expected_matches"], 6)
        self.assertEqual(s2["world_region"], 7)
        # S1 is verified live: gen 1 + gen 2 agreed 2026-11-28
        # (42 matches, target 41,46, 7 citizens, 60 drink).
        s1 = next(s for s in registry["scenarios"]
                  if s["id"] == "S1")
        self.assertTrue(s1["verified"])
        self.assertEqual(s1["expected_matches"], 42)
        self.assertEqual(s1["world_region"], 6)
        self.assertEqual(s1["expected_start"]["citizens"], 7)
        self.assertEqual(s1["expected_start"]["drink_units"], 60)
        self.assertEqual(s1["expected_start"]["target_x"], 41)
        self.assertEqual(s1["expected_start"]["target_y"], 46)

    def test_duplicate_ids_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "scenarios.json"
            p.write_text(json.dumps({"scenarios": [
                {"id": "S0", "kind": "clean-base"},
                {"id": "S0", "kind": "clean-base"},
            ]}))
            with self.assertRaises(ValueError):
                load_scenarios(p)

    def test_missing_held_out_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "scenarios.json"
            p.write_text(json.dumps({"scenarios": [
                {"id": "S0", "kind": "clean-base"},
            ]}))
            with self.assertRaises(ValueError):
                load_scenarios(p)


class TestEvalLeaderboard(unittest.TestCase):

    def _manifest(self, tmp, composite=91.8, scenario="S0",
                  repeat=1, tier="day"):
        log = _synthetic_log(tmp, name=f"m1-{repeat}.jsonl")
        m = build_manifest(log, scenario_id=scenario, tier=tier,
                           repeat=repeat)
        m["manifest_path"] = str(log) + ".manifest.json"
        m["harness_version"] = "abc123"
        return m

    def test_record_and_list_eval(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "scores.db"
            lb = Leaderboard(db)
            lb.record_eval(self._manifest(Path(d)))
            lb.record_eval(self._manifest(Path(d), repeat=2))
            rows = lb.list_eval()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["scenario_id"], "S0")
            self.assertEqual(rows[0]["validity"], "valid")
            self.assertEqual(rows[0]["harness_version"], "abc123")
            self.assertIsNone(rows[0]["composite_v2"])
            lb.close()

    def test_rerecord_replaces_row(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "scores.db"
            lb = Leaderboard(db)
            lb.record_eval(self._manifest(Path(d)))
            lb.record_eval(self._manifest(Path(d)))
            self.assertEqual(len(lb.list_eval()), 1)
            lb.close()

    def test_render_leaderboard_empty(self):
        md = render_leaderboard_md([], [
            {"model": "deepseek-v4.1-flash", "composite": 91.8,
             "date": "125-04-01",
             "run_log": "logs/m1-20261127-071025.jsonl"}])
        self.assertIn("No benchmark suite has completed yet", md)
        self.assertIn("smoke-tier", md)
        self.assertIn("91.8", md)


class TestEvalRunCLI(unittest.TestCase):

    def test_plan_day(self):
        import io
        from contextlib import redirect_stdout
        import eval_run
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = eval_run.main(["plan",
                                "--tier", "day"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("runs: 10", out)
        self.assertIn("S0", out)
        self.assertIn("VERIFIED", out)

    def test_plan_two_year_estimate(self):
        import io
        from contextlib import redirect_stdout
        import eval_run
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = eval_run.main(["plan",
                                "--tier", "two-year"])
        self.assertEqual(rc, 0)
        # 12 runs x 672 days x 97 s/day = ~217 h.
        self.assertIn("217", buf.getvalue())

    def test_run_refuses_without_allow_live(self):
        import eval_run
        rc = eval_run.main(["run", "--tier", "day",
                            "--model", "deepseek-v4.1-flash"])
        self.assertEqual(rc, 2)

    def test_baselines_refuse_without_allow_live(self):
        import eval_run
        rc = eval_run.main(["baselines",
                            "--kind", "noop"])
        self.assertEqual(rc, 2)
        rc = eval_run.main(["baselines",
                            "--kind", "scripted"])
        self.assertEqual(rc, 2)

    def test_replay_two_logs(self):
        import io
        from contextlib import redirect_stdout
        import eval_run
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log1 = _synthetic_log(tmp, name="m1-a.jsonl")
            log2 = _synthetic_log(tmp, name="m1-b.jsonl")
            db = tmp / "scores.db"
            # --store/--events point at files that do not exist:
            # without them replay resolves the daemon state dir's
            # live world.db/events.jsonl, and the live fort's real
            # deaths in this window (year 125, ticks 101323-102523)
            # leak into the synthetic score — lives 100 -> 60, so
            # the median drops 93.7 -> 81.7 whenever the live store
            # happens to hold such rows. The 93.7 expectation is
            # the no-store figure (log fallback), so the test must
            # pin that premise instead of depending on ambient
            # state on the machine running it.
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = eval_run.main([
                    "replay", "--tier", "day",
                    "--scenario", "S0", "--logs", str(log1),
                    str(log2), "--record", "--db", str(db),
                    "--store", str(tmp / "no-such-world.db"),
                    "--events", str(tmp / "no-such-events.jsonl")])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("median composite: 93.7", out)
            self.assertIn("survival rate: 100%", out)
            lb = Leaderboard(db)
            self.assertEqual(len(lb.list_eval()), 2)
            lb.close()


class TestReloadAnchor(unittest.TestCase):
    """The supervisor reload path (2026-11-28 fix): the runner
    never kills DF behind the supervisor's back; it restores the
    clean base, writes a reload request, restarts the DF unit,
    and waits for the fresh daemon to report the anchor loaded."""

    def _setup(self, tmp):
        import eval_run
        clean = tmp / "clean-base"
        clean.mkdir()
        (clean / "world.sav").write_text("clean")
        anchor = tmp / "anchor-dir"
        request = tmp / "reload-request"
        token = tmp / "token"
        token.write_text("tok\n")
        return eval_run, clean, anchor, request, token

    def test_success_writes_request_and_restarts_unit(self):
        from unittest import mock
        import eval_run
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _, clean, anchor, request, token = self._setup(tmp)
            with mock.patch.object(eval_run, "CLEAN_BASE", clean), \
                    mock.patch.object(eval_run, "ANCHOR_DIR", anchor), \
                    mock.patch.object(eval_run, "REQUEST_FILE",
                                      request), \
                    mock.patch.object(eval_run, "TOKEN_FILE", token), \
                    mock.patch.object(eval_run.subprocess, "run") as run, \
                    mock.patch.object(eval_run, "_wait_daemon_healthy",
                                      return_value=True), \
                    mock.patch.object(eval_run, "_anchor_loaded",
                                      return_value=True):
                run.return_value = mock.Mock(returncode=0)
                self.assertTrue(eval_run._reload_anchor())
            # Clean base restored into the working save dir.
            self.assertEqual((anchor / "world.sav").read_text(),
                             "clean")
            # Request written (consumed later by run_df, not here).
            self.assertIn("reload_fort.py region2-00125-04-01 "
                          "--exact", request.read_text())
            run.assert_called_once()
            self.assertEqual(
                run.call_args.args[0],
                ["systemctl", "restart", "urist-df-main.service"])

    def test_restore_failure_aborts(self):
        from unittest import mock
        import eval_run
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            with mock.patch.object(eval_run, "CLEAN_BASE",
                                  tmp / "no-such-base"), \
                    mock.patch.object(eval_run, "ANCHOR_DIR",
                                      tmp / "anchor-dir"):
                self.assertFalse(eval_run._reload_anchor())

    def test_systemctl_failure_aborts(self):
        from unittest import mock
        import eval_run
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _, clean, anchor, request, token = self._setup(tmp)
            with mock.patch.object(eval_run, "CLEAN_BASE", clean), \
                    mock.patch.object(eval_run, "ANCHOR_DIR", anchor), \
                    mock.patch.object(eval_run, "REQUEST_FILE",
                                      request), \
                    mock.patch.object(eval_run, "TOKEN_FILE", token), \
                    mock.patch.object(eval_run.subprocess, "run") as run:
                run.return_value = mock.Mock(returncode=1, stderr="x")
                self.assertFalse(eval_run._reload_anchor())

    def test_unhealthy_daemon_aborts(self):
        from unittest import mock
        import eval_run
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _, clean, anchor, request, token = self._setup(tmp)
            with mock.patch.object(eval_run, "CLEAN_BASE", clean), \
                    mock.patch.object(eval_run, "ANCHOR_DIR", anchor), \
                    mock.patch.object(eval_run, "REQUEST_FILE",
                                      request), \
                    mock.patch.object(eval_run, "TOKEN_FILE", token), \
                    mock.patch.object(eval_run.subprocess, "run") as run, \
                    mock.patch.object(eval_run, "_wait_daemon_healthy",
                                      return_value=False):
                run.return_value = mock.Mock(returncode=0)
                self.assertFalse(eval_run._reload_anchor())

    def test_anchor_check_failure_aborts(self):
        from unittest import mock
        import eval_run
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _, clean, anchor, request, token = self._setup(tmp)
            with mock.patch.object(eval_run, "CLEAN_BASE", clean), \
                    mock.patch.object(eval_run, "ANCHOR_DIR", anchor), \
                    mock.patch.object(eval_run, "REQUEST_FILE",
                                      request), \
                    mock.patch.object(eval_run, "TOKEN_FILE", token), \
                    mock.patch.object(eval_run.subprocess, "run") as run, \
                    mock.patch.object(eval_run, "_wait_daemon_healthy",
                                      return_value=True), \
                    mock.patch.object(eval_run, "_anchor_loaded",
                                      return_value=False):
                run.return_value = mock.Mock(returncode=0)
                self.assertFalse(eval_run._reload_anchor())

    def test_anchor_loaded_parses_snapshot(self):
        from unittest import mock
        import eval_run
        anchor_text = ("header: Erushtathtat, 125-04-01 "
                       "(tick 1000) paused: True focus: x\n"
                       "Population: 7 citizens (7 idle)\n")
        live_text = ("header: Erushtathtat, 125-07-10 "
                     "(tick 213000) paused: True focus: x\n"
                     "status: unchanged (9 citizens, 0 hostiles)\n")

        def _resp(text):
            m = mock.Mock()
            m.read.return_value = json.dumps(
                {"text": text}).encode()
            m.__enter__ = mock.Mock(return_value=m)
            m.__exit__ = mock.Mock(return_value=False)
            return m

        with tempfile.TemporaryDirectory() as d:
            token = Path(d) / "token"
            token.write_text("tok\n")
            with mock.patch.object(eval_run, "TOKEN_FILE", token):
                with mock.patch.object(
                        eval_run.urllib.request, "urlopen",
                        return_value=_resp(anchor_text)):
                    self.assertTrue(eval_run._anchor_loaded())
                with mock.patch.object(
                        eval_run.urllib.request, "urlopen",
                        return_value=_resp(live_text)):
                    self.assertFalse(eval_run._anchor_loaded())


class TestGenerateScenario(unittest.TestCase):
    """Offline tests for the scenario generator's pure parts
    (record comparison, region clearing, fort-save discovery).
    The driver itself is live-verified by running it (S1 gen 1+2)."""

    def test_records_agree_identical(self):
        import generate_scenario as gs
        a = {"matches": 3, "citizens": 7, "drink_units": 38,
             "year": 125, "season": "Spring", "target_x": 10,
             "target_y": 20}
        self.assertEqual(gs.records_agree(a, dict(a)), [])

    def test_records_agree_names_differing_fields(self):
        import generate_scenario as gs
        a = {"matches": 3, "citizens": 7, "drink_units": 38,
             "year": 125, "season": "Spring", "target_x": 10,
             "target_y": 20}
        b = dict(a, matches=5, target_y=21)
        self.assertEqual(gs.records_agree(a, b),
                         ["matches", "target_y"])

    def test_records_agree_missing_field_differs(self):
        import generate_scenario as gs
        a = {"matches": 3, "citizens": 7}
        b = {"matches": 3}
        self.assertEqual(gs.records_agree(a, b), ["citizens"])

    def test_reused_world_is_embarkable(self):
        # A reused world is embarkable only when pre-save
        # (world.dat). A post-save (world.sav) world has a fort,
        # and the title screen offers no fresh embark on one
        # (restore proof 2026-11-28: nav failed 3 tries on a
        # restored world.sav world) — the script fails fast.
        import generate_scenario as gs
        fresh = {"reused": False, "world_file": "world.dat"}
        self.assertTrue(gs._reused_world_is_embarkable(fresh))
        dat = {"reused": True, "world_file": ".../world.dat"}
        self.assertTrue(gs._reused_world_is_embarkable(dat))
        sav = {"reused": True, "world_file": ".../world.sav"}
        self.assertFalse(gs._reused_world_is_embarkable(sav))

    def test_restore_failure_falls_back_to_regen(self):
        # A restore that fails verification must not kill the run:
        # the regen from seed is the last resort, and it is still
        # available. The helper logs and returns restored=False.
        import generate_scenario as gs
        from unittest import mock
        with mock.patch.object(
                gs.embark, "restore_world",
                side_effect=gs.embark.EmbarkError("boom")):
            res = gs._restore_if_needed("/nonexistent", 6, 20261128,
                                        "/nonexistent")
        self.assertEqual(res, {"restored": False})

    def test_backup_failure_warns_and_continues(self):
        # A backup failure must never kill a good generation: the
        # 30+ min that went into generating the world is already
        # spent. The helper logs and returns None.
        import generate_scenario as gs
        from unittest import mock
        with mock.patch.object(
                gs.embark, "backup_world",
                side_effect=gs.embark.EmbarkError("boom")):
            res = gs._backup_fresh_world("/nonexistent", 6, 20261128,
                                         "/nonexistent")
        self.assertIsNone(res)

    def test_clear_other_regions(self):
        import generate_scenario as gs
        with tempfile.TemporaryDirectory() as d:
            save = Path(d) / "data" / "save"
            for name in ("region3", "region4", "region6",
                         "region6-00125-04-01", "current"):
                (save / name).mkdir(parents=True)
            gs._clear_other_regions(Path(d), 6)
            left = sorted(p.name for p in save.iterdir())
            self.assertEqual(left, ["current", "region6"])

    def test_clear_other_regions_missing_save_dir(self):
        # A fresh DF copy has no data/save dir yet (DF creates it
        # on first launch) — there is nothing to clear, so return
        # instead of crashing (fresh-clone crash 2026-11-28).
        import generate_scenario as gs
        with tempfile.TemporaryDirectory() as d:
            gs._clear_other_regions(Path(d), 6)
            # No exception, and no dir created as a side effect.
            self.assertFalse((Path(d) / "data").exists())

    def test_clear_other_regions_gen_prefixed_fort_saves(self):
        # FLAG 2 (2026-12-05): a gen copy cloned from the live dir
        # inherits gen2-region7-* fort saves, which do not start
        # with "region" — the old name-only cleanup left them, so
        # "Continue Playing" was first on the title screen and nav
        # died. A dir holding a world file is a fort save whatever
        # its name is, so it must go.
        import generate_scenario as gs
        with tempfile.TemporaryDirectory() as d:
            save = Path(d) / "data" / "save"
            for name in ("region6", "gen2-region7-00332-01-15",
                         "gen2-region7-00332-0-00336-12-03",
                         "gen2-region8-00677-01-15"):
                (save / name / "world.sav").parent.mkdir(
                    parents=True)
                (save / name / "world.sav").touch()
            gs._clear_other_regions(Path(d), 6)
            left = sorted(p.name for p in save.iterdir())
            self.assertEqual(left, ["region6"])

    def test_clear_other_regions_world_dat_and_current(self):
        # A pristine world under a non-region name (world.dat) and
        # a live-play current save (current/world.sav) are both
        # fort-bearing: they must go too. An empty current dir and
        # an unknown dir with no world file are not loadable saves
        # and are left alone.
        import generate_scenario as gs
        with tempfile.TemporaryDirectory() as d:
            save = Path(d) / "data" / "save"
            (save / "region6").mkdir(parents=True)
            (save / "other-world" / "world.dat").parent.mkdir(
                parents=True)
            (save / "other-world" / "world.dat").touch()
            (save / "current" / "world.sav").parent.mkdir(
                parents=True)
            (save / "current" / "world.sav").touch()
            (save / "notes").mkdir(parents=True)
            (save / "notes" / "readme.txt").touch()
            gs._clear_other_regions(Path(d), 6)
            left = sorted(p.name for p in save.iterdir())
            self.assertEqual(left, ["notes", "region6"])

    def test_clear_other_regions_fails_loud_on_survivor(self):
        # Fail loud rather than let a broken nav fail later: if a
        # fort-bearing dir survives the cleanup (here simulated by
        # making the removal a no-op), the helper raises instead of
        # returning cleanly.
        import generate_scenario as gs
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            save = Path(d) / "data" / "save"
            (save / "gen2-region7-00332-01-15").mkdir(parents=True)
            (save / "gen2-region7-00332-01-15" / "world.sav").touch()
            with mock.patch.object(gs.shutil, "rmtree"):
                with self.assertRaises(SystemExit):
                    gs._clear_other_regions(Path(d), 6)

    def test_find_fort_save_newest(self):
        import generate_scenario as gs
        import os
        with tempfile.TemporaryDirectory() as d:
            save = Path(d) / "data" / "save"
            old = save / "region6-00125-04-01"
            new = save / "region6-00126-04-01"
            old.mkdir(parents=True)
            new.mkdir(parents=True)
            os.utime(old, (1000000, 1000000))
            os.utime(new, (2000000, 2000000))
            self.assertEqual(gs._find_fort_save(Path(d), 6), new)

    def test_find_fort_save_none_raises(self):
        import generate_scenario as gs
        with tempfile.TemporaryDirectory() as d:
            save = Path(d) / "data" / "save"
            save.mkdir(parents=True)
            with self.assertRaises(SystemExit):
                gs._find_fort_save(Path(d), 6)

    def test_cli_timeout_and_reuse_world_plumbed(self):
        # --timeout and --reuse-world must reach generate_world
        # (S1 gen 1, 2026-11-28: -gen timed out at the 1800 s default
        # on a quiet box, and the re-run needed both a longer timeout
        # and reuse of the world the orphaned DF finished).
        import generate_scenario as gs
        from unittest import mock
        seen = {}

        def fake_gen(df_dir, region, seed, **kwargs):
            seen.update(kwargs)
            seen["region"] = region
            seen["seed"] = seed
            raise SystemExit(3)

        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "data" / "save").mkdir(parents=True)
            with mock.patch.object(gs.embark, "generate_world",
                                  fake_gen):
                with self.assertRaises(SystemExit) as cm:
                    gs.main(["--scenario", "S1", "--region", "6",
                             "--generation", "1", "--df-dir", d,
                             "--timeout", "3600", "--reuse-world",
                             "--backup-root", str(Path(d) / "backups")])
        self.assertEqual(cm.exception.code, 3)
        self.assertEqual(seen["timeout"], 3600.0)
        self.assertEqual(seen["reuse_world"], True)
        self.assertEqual(seen["region"], 6)
        # Registry seed for S1 (was 20261127 until 2026-11-28: that
        # seed yields 0 fileresult matches at FULL history — and 56
        # at true 250y; 20261128 yields 42 at full history).
        self.assertEqual(seen["seed"], 20261128)

    def test_set_rpc_port_writes_config(self):
        # The gen DF copy was cloned from m2-embark/df (port 5001)
        # while the script waits on 5002; the first gen-1 re-run
        # died that way ("Listening on port 5001" in stderr.log).
        # _set_rpc_port must point the copy at the script's port.
        import json
        import generate_scenario as gs
        with tempfile.TemporaryDirectory() as d:
            cfgdir = Path(d) / "dfhack-config"
            cfgdir.mkdir(parents=True)
            (cfgdir / "remote-server.json").write_text(
                '{"allow_remote": false, "port": 5001}\n')
            gs._set_rpc_port(Path(d), 5002)
            got = json.loads(
                (cfgdir / "remote-server.json").read_text())
            self.assertEqual(got, {"allow_remote": False, "port": 5002})

    def test_wait_window_polls_until_found(self):
        # A single df_window_id check after RPC is racy (second
        # gen-1 re-run died on it); _wait_window must retry.
        import generate_scenario as gs
        from unittest import mock
        calls = {"n": 0}

        def flaky(display):
            calls["n"] += 1
            return None if calls["n"] < 3 else "424242"

        with mock.patch.object(gs.ui, "df_window_id", flaky):
            self.assertEqual(gs._wait_window(":97", timeout=30.0),
                             "424242")
        self.assertEqual(calls["n"], 3)

    def test_wait_window_times_out(self):
        import generate_scenario as gs
        from unittest import mock
        with mock.patch.object(gs.ui, "df_window_id",
                              lambda display: None):
            self.assertIsNone(gs._wait_window(":97", timeout=0.5))

    def test_save_fort_uses_autosave_flag_and_unpause(self):
        # The daemon's verified mechanism (not quicksave, whose
        # overlay never renders while paused): set autosave_request
        # via Lua, unpause, wait for the dated backup dir, re-pause.
        import threading
        import generate_scenario as gs
        from unittest import mock

        class FakeClient:
            def __init__(self):
                self.lua = []

            def run_lua(self, code, timeout=30.0):
                self.lua.append(code)
                return ""

        with tempfile.TemporaryDirectory() as d:
            save = Path(d) / "data" / "save"
            (save / "region6").mkdir(parents=True)
            target = save / "region6-01050-01-14"
            paused = []

            def fake_set_paused(client, paused_flag):
                paused.append(paused_flag)
                return True

            def create_later():
                import time as _t
                _t.sleep(0.3)
                target.mkdir()

            t = threading.Thread(target=create_later)
            client = FakeClient()
            with mock.patch.object(gs, "set_paused", fake_set_paused):
                t.start()
                try:
                    got = gs._save_fort(client, Path(d), 6,
                                        timeout=10.0)
                finally:
                    t.join()
            self.assertEqual(got, target)
            self.assertEqual(client.lua,
                             ["df.global.ui.main.autosave_request = true"])
            self.assertEqual(paused, [False, True])

    def test_save_fort_unpause_timeout_still_polls(self):
        # A timeout on the unpause RPC does not mean the game stayed
        # paused (S1 gen 1, 2026-11-28: SetPauseState timed out, yet
        # the autosave still wrote the dated dir). Poll anyway.
        import threading
        import generate_scenario as gs
        from unittest import mock

        class FakeClient:
            def run_lua(self, code, timeout=30.0):
                return ""

        with tempfile.TemporaryDirectory() as d:
            save = Path(d) / "data" / "save"
            (save / "region6").mkdir(parents=True)
            target = save / "region6-01050-01-15"
            calls = []

            def flaky_set_paused(client, paused_flag):
                calls.append(paused_flag)
                if paused_flag is False:
                    raise TimeoutError("timed out reading 12 bytes")
                return True

            def create_later():
                import time as _t
                _t.sleep(0.3)
                target.mkdir()

            t = threading.Thread(target=create_later)
            with mock.patch.object(gs, "set_paused", flaky_set_paused):
                t.start()
                try:
                    got = gs._save_fort(FakeClient(), Path(d), 6,
                                        timeout=10.0)
                finally:
                    t.join()
            self.assertEqual(got, target)
            self.assertEqual(calls, [False, True])

    def test_save_fort_timeout_repauses(self):
        # No backup dir appears: return None, but the game is still
        # re-paused (a save must never leave it running).
        import generate_scenario as gs
        from unittest import mock

        class FakeClient:
            def run_lua(self, code, timeout=30.0):
                return ""

        with tempfile.TemporaryDirectory() as d:
            save = Path(d) / "data" / "save"
            (save / "region6").mkdir(parents=True)
            paused = []
            with mock.patch.object(
                    gs, "set_paused",
                    lambda c, f: paused.append(f) or True):
                got = gs._save_fort(FakeClient(), Path(d), 6,
                                    timeout=0.5)
            self.assertIsNone(got)
            self.assertEqual(paused, [False, True])

    def test_save_fort_flag_failure_returns_none(self):
        # The Lua flag fails: no save, and set_paused is never called
        # (the game was never unpaused).
        import generate_scenario as gs
        from unittest import mock

        class FakeClient:
            def run_lua(self, code, timeout=30.0):
                raise RuntimeError("lua down")

        with tempfile.TemporaryDirectory() as d:
            save = Path(d) / "data" / "save"
            (save / "region6").mkdir(parents=True)
            with mock.patch.object(gs, "set_paused") as sp:
                got = gs._save_fort(FakeClient(), Path(d), 6)
            self.assertIsNone(got)
            sp.assert_not_called()

    def test_cli_defaults_no_reuse(self):
        # Without the flags, gen 1 regenerates with the 1800 s
        # default — gen 2 must never silently reuse a gen-1 world.
        import generate_scenario as gs
        from unittest import mock
        seen = {}

        def fake_gen(df_dir, region, seed, **kwargs):
            seen.update(kwargs)
            raise SystemExit(3)

        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "data" / "save").mkdir(parents=True)
            with mock.patch.object(gs.embark, "generate_world",
                                  fake_gen):
                with self.assertRaises(SystemExit):
                    gs.main(["--scenario", "S1", "--region", "6",
                             "--generation", "2", "--df-dir", d])
        self.assertEqual(seen["timeout"], 1800.0)
        self.assertEqual(seen["reuse_world"], False)


if __name__ == "__main__":
    unittest.main()


class TestScreenSeeds(unittest.TestCase):
    """Offline tests for the seed screener's pure parts (seed walk,
    accept rule, control validation). screen_one itself is
    live-verified by running it (S2 screening)."""

    def test_candidates_walk_from_registry_seed(self):
        import screen_seeds as ss
        self.assertEqual(ss.candidates(110273, 3),
                         [110273, 110274, 110275])
        # S1's accepted seed (20261128) is the control seed + 1:
        # the walk that found it started at 20261127, then believed
        # dead at 250y. That belief was a MEDIUM ISLAND fallback
        # measurement; at true 250y 20261127 gives 56.
        self.assertEqual(ss.candidates(20261127, 2),
                         [20261127, 20261128])

    def test_accept_bar(self):
        import screen_seeds as ss
        self.assertTrue(ss.accept(42))
        self.assertTrue(ss.accept(5))
        self.assertFalse(ss.accept(4))
        self.assertFalse(ss.accept(0))

    def test_validate_control(self):
        # The control seed must give exactly its expected count at
        # true 250y (56 for 20261127): a determinism smoke check,
        # not a prediction of the full-history count (which is 0
        # for this seed). 0 is now the FAILING value — it is what
        # the MEDIUM ISLAND fallback measured.
        import screen_seeds as ss
        self.assertTrue(ss.validate_control(56))
        self.assertFalse(ss.validate_control(0))
        self.assertFalse(ss.validate_control(1))
        self.assertFalse(ss.validate_control(42))
        self.assertFalse(ss.validate_control(55))

    def test_reuse_world_only_first_seed(self):
        # --reuse-world recovers ONE world (the first seed's, the
        # one a replacement killed the run on). generate_world's
        # reuse path does not check the seed, so reusing past the
        # first seed would re-screen the same world and report its
        # count as the new seed's (burned the first S2 run:
        # 110274-110277 all "measured" 110273's world, 3 each).
        import screen_seeds as ss
        from unittest import mock
        import tempfile
        registry = {"scenarios": [
            {"id": "S2", "kind": "seeded-embark",
             "world_seed": 110273}]}
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(
                    ss, "screen_one",
                    return_value=(3, False)) as scr, \
                    mock.patch.object(
                        ss.ev, "load_scenarios",
                        return_value=registry), \
                    mock.patch.object(
                        ss.ev, "current_harness_commit",
                        return_value="test"), \
                    mock.patch.object(ss, "SCREENING_DIR",
                                      Path(d)):
                rc = ss.main(["--scenario", "S2", "--region", "7",
                              "--seeds", "110273", "110274",
                              "--reuse-world", "--df-dir", d])
        self.assertEqual(rc, 1)  # 3 < bar 5, none accepted
        self.assertEqual(len(scr.call_args_list), 2)
        self.assertTrue(
            scr.call_args_list[0].kwargs["reuse_world"])
        self.assertFalse(
            scr.call_args_list[1].kwargs["reuse_world"])

    def test_crashed_seed_is_skipped_not_fatal(self):
        # A seed whose world gen crashes DF is a dead seed, not a
        # screening failure: the walk records it and moves on.
        # (S2: 110275 crashes 250y -gen at ~15s, rc=134.)
        import screen_seeds as ss
        from unittest import mock
        import tempfile
        import json
        registry = {"scenarios": [
            {"id": "S2", "kind": "seeded-embark",
             "world_seed": 110273}]}
        calls = {"n": 0}

        def fake_screen(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ss.embark.EmbarkError("-gen failed (rc=134)")
            return (10, False)

        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(
                    ss, "screen_one",
                    side_effect=fake_screen), \
                    mock.patch.object(
                        ss.ev, "load_scenarios",
                        return_value=registry), \
                    mock.patch.object(
                        ss.ev, "current_harness_commit",
                        return_value="test"), \
                    mock.patch.object(ss, "SCREENING_DIR",
                                      Path(d)):
                rc = ss.main(["--scenario", "S2", "--region", "7",
                              "--seeds", "110275", "110276",
                              "--df-dir", d])
            record = json.loads((Path(d) / "S2.json").read_text())
        self.assertEqual(rc, 0)
        self.assertEqual(record["accepted_seed"], 110276)
        self.assertEqual(record["tried"][0],
                         {"seed": 110275, "matches": None,
                          "crashed": True})
        self.assertEqual(record["tried"][1]["matches"], 10)


class TestRunSummary(unittest.TestCase):

    def _events(self, tmp: Path) -> Path:
        """Daemon events journal rows inside the synthetic run's
        tick window (101323-102523)."""
        rows = [
            {"tick": 101500, "type": "job_completed",
             "data": {"job_id": 1, "job_type": "MakeBed",
                      "worker_id": 5407}},
            {"tick": 101600, "type": "job_completed",
             "data": {"job_id": 2, "job_type": "MakeBarrel",
                      "worker_id": 5407}},
            {"tick": 101700, "type": "job_completed",
             "data": {"job_id": 3, "job_type": "Eat",
                      "worker_id": 5409}},
            {"tick": 101800, "type": "citizen_new",
             "data": {"unit_id": 5700, "name": "New Migrant"}},
            {"tick": 101900, "type": "unit_death",
             "data": {"unit_id": 5565}},
            {"tick": 102000, "type": "job_cancelled",
             "data": {"job_id": 9, "job_type": "MakeBed"}},
            {"tick": 102100, "type": "dwarf_distress",
             "data": {"unit_id": 5411, "name": "Zulban",
                      "kind": "wounded"}},
            # Outside the window: must not count.
            {"tick": 99999, "type": "job_completed",
             "data": {"job_id": 4, "job_type": "Eat",
                      "worker_id": 5409}},
        ]
        p = tmp / "events.jsonl"
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        return p

    def test_summary_counts(self):
        from dfagent_harness.scoring import run_summary
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _synthetic_log(tmp)
            events = self._events(tmp)
            s = run_summary(log, events_path=events)
        self.assertEqual(s["model"], "deepseek-v4.1-flash")
        self.assertEqual(s["score"]["composite"], 93.7)
        self.assertEqual(s["dwarves"]["start"], 7)
        self.assertEqual(s["dwarves"]["end"], 7)
        self.assertEqual(s["dwarves"]["arrived"], 1)
        self.assertEqual(s["dwarves"]["departed"], 0)
        self.assertEqual(s["buildings"]["workshops_by_kind"],
                         {"Still": 1})
        self.assertEqual(s["buildings"]["farm_plots"], 0)
        self.assertEqual(s["jobs"]["queued_by_job"],
                         {"brew": 2, "make_barrel": 3,
                          "make_bed": 1})
        self.assertEqual(s["jobs"]["queued_units_total"], 6)
        self.assertEqual(s["jobs"]["completed_by_type"],
                         {"Eat": 1, "MakeBarrel": 1, "MakeBed": 1})
        self.assertEqual(s["jobs"]["completed_total"], 3)
        self.assertEqual(s["jobs"]["cancelled_by_type"],
                         {"MakeBed": 1})
        self.assertEqual(s["jobs"]["failed_total"], 1)
        self.assertEqual(s["jobs"]["failed_by_job"], {"brew": 1})
        self.assertEqual(s["units_killed"]["total_unit_deaths"], 1)
        self.assertEqual(s["units_killed"]["citizen_deaths"], 0)
        self.assertEqual(s["units_killed"]["other_unit_deaths"], 1)
        self.assertEqual(s["wealth"]["start"], 5418)
        self.assertEqual(s["wealth"]["end"], 5410)
        self.assertEqual(s["wealth"]["change"], -8)
        self.assertEqual(s["decisions"]["decision_ticks"], 2)
        self.assertEqual(s["decisions"]["actions_taken"], 5)
        self.assertEqual(s["decisions"]["model_failures"], 1)
        self.assertEqual(
            s["decisions"]["failure_taxonomy"]["model_failures"],
            {"transport": 1})
        self.assertEqual(s["threats"]["faced"], 0)
        self.assertEqual(s["threats"]["dwarf_distress_by_kind"],
                         {"wounded": 1})
        # Moods, trades, hostile kills have no event yet: None
        # with a reason, never 0.
        self.assertIsNone(s["moods"])
        self.assertIsNone(s["trades"])
        self.assertIn("moods", s["not_recorded"])
        self.assertIn("trades", s["not_recorded"])
        self.assertIn("hostile_kills", s["not_recorded"])

    def test_summary_without_store_or_events(self):
        from dfagent_harness.scoring import run_summary
        with tempfile.TemporaryDirectory() as d:
            log = _synthetic_log(Path(d))
            s = run_summary(log)
        self.assertEqual(s["dwarves"]["arrived"], None)
        self.assertIsNone(s["units_killed"]["total_unit_deaths"])
        self.assertEqual(s["jobs"]["completed_total"], 0)
        # GLM P4: deaths now come from the log's population trace
        # (7 -> 7), so they are recorded, not "not recorded";
        # only arrivals/departures still need the journal.
        self.assertNotIn("deaths", s["not_recorded"])
        self.assertEqual(s["score"]["evidence"]["deaths_source"],
                         "log")
        self.assertIn("arrivals_departures", s["not_recorded"])

    def test_format_run_summary(self):
        from dfagent_harness.scoring import (
            format_run_summary, run_summary)
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _synthetic_log(tmp)
            s = run_summary(log, events_path=self._events(tmp))
            text = format_run_summary(s)
        self.assertIn("Run summary — deepseek-v4.1-flash", text)
        self.assertIn("Score: 93.7/100", text)
        self.assertIn("Dwarves: 7 -> 7 (1 arrived, 0 died, 0 left)",
                      text)
        self.assertIn("Buildings created: Still x1", text)
        self.assertIn("Wealth: 5418 -> 5410 (-8, -0.1%)", text)
        self.assertIn("moods (no mood event exists", text)

    def test_manifest_includes_run_summary(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _synthetic_log(tmp)
            m = build_manifest(log, events_path=self._events(tmp))
        self.assertIn("run_summary", m)
        self.assertEqual(m["run_summary"]["score"]["composite"], 93.7)
        self.assertEqual(
            m["run_summary"]["buildings"]["workshops_by_kind"],
            {"Still": 1})

    def test_score_run_summary_flag(self):
        import io
        import sys
        from contextlib import redirect_stdout
        from unittest import mock
        import score_run
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _synthetic_log(tmp)
            events = self._events(tmp)
            argv = ["score_run.py", str(log), "--summary",
                    "--store", str(tmp / "no-such.db"),
                    "--events", str(events)]
            buf = io.StringIO()
            with mock.patch.object(sys, "argv", argv):
                with redirect_stdout(buf):
                    rc = score_run.main()
            self.assertEqual(rc, 0)
            out = buf.getvalue()
        self.assertIn("Run summary —", out)
        self.assertIn("Buildings created: Still x1", out)
        self.assertIn("Jobs: 6 queued", out)
