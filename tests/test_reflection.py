"""Reflection/dreaming (R2-28): importance trigger + distillation.

Offline: journal rows are written through the real Journal
(planner.Journal.log_decision, rule decider) so fixtures match
the live row shape; the live proof is
proof/r2-28-reflection/PROOF.md.
"""
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import history, reflection, skills  # noqa: E402
from dfagent_harness.daemon import DaemonConfig  # noqa: E402
from dfagent_harness.events import EventBus  # noqa: E402
from dfagent_harness.planner import Decision, Journal  # noqa: E402
from dfagent_harness.server import create_server  # noqa: E402

PARAMS = {"building_id": 8, "job": "make_barrel", "count": 1}


def _decision(action="queue_job", goal_key="drink:barrel",
              kwargs=None):
    return Decision(priority=2, domain="needs",
                    decision="queue a barrel", reason="drink low",
                    action=action, kwargs=kwargs or dict(PARAMS),
                    goal_key=goal_key)


class TestReflection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.journal = Journal(self.dir / "journal.db")

    def tearDown(self):
        self.tmp.cleanup()

    def _log(self, tick, ok, result=None, **kw):
        self.journal.log_decision(
            _decision(**kw), tick, 125, ok=ok, result=result,
            decider="rule", fallback_reason="decider_rule")

    def test_not_due_skips_without_writes(self):
        self._log(100, True)
        out = reflection.reflect(self.dir)
        self.assertFalse(out["ran"])
        self.assertEqual(out["importance"], 1)
        self.assertFalse(
            (self.dir / "reflection.json").exists())

    def test_event_chatter_weighs_zero(self):
        for _ in range(36):
            self.journal.log_event("new_arrival", "baseline")
        self.journal.log_event("collect_timing", "1.2s")
        self.assertEqual(
            reflection.assess(self.dir, 1)["importance"], 0)
        self.journal.log_event("loop_detected", "same fix x3")
        self.assertEqual(
            reflection.assess(self.dir, 5)["importance"], 5)

    def test_due_distils_and_advances_watermark(self):
        # Two identical successes at distinct ticks (proposal),
        # two same-pattern failures, one shared-cause third
        # failure on another action with the same result text.
        self._log(100, True)
        self._log(200, True)
        self._log(300, False, "no wood available")
        self._log(400, False, "no wood available")
        self._log(500, False, "no wood available",
                  action="build_bed", goal_key="sleep:bed",
                  kwargs={"x": 1})
        # importance: 2*1 + 3*3 = 11
        self.assertTrue(reflection.assess(self.dir, 11)["due"])
        out = reflection.reflect(self.dir, threshold=11)
        self.assertTrue(out["ran"])
        kinds = {x["kind"] for x in out["lessons"]}
        self.assertEqual(kinds, {"skill_proposal",
                                 "repeated_failure",
                                 "shared_cause"})
        proposal = next(x for x in out["lessons"]
                        if x["kind"] == "skill_proposal")
        self.assertTrue(proposal["evidence"]["needs_evidence"])
        self.assertEqual(proposal["evidence"]["sequence"],
                         [{"action": "queue_job",
                           "params": PARAMS}])
        # No candidate was minted: reflection has no metric read.
        self.assertEqual(skills.list_skills(self.dir), [])
        # Watermark advanced: not due again, idempotent counts.
        self.assertEqual(
            reflection.assess(self.dir, 1)["importance"], 0)
        again = reflection.reflect(self.dir, force=True)
        self.assertEqual(again["lessons_added"], [])
        self.assertEqual(
            {x["key"]: x["count"] for x in again["lessons"]},
            {x["key"]: x["count"] for x in out["lessons"]})
        self.assertTrue(all(
            x["first_seen_run"] == 1 and x["last_seen_run"] == 2
            for x in again["lessons"]))

    def test_library_match_reinforces_not_proposes(self):
        skills.record_candidate(self.dir, {
            "name": "queue-barrel-job",
            "sequence": [{"action": "queue_job",
                          "params": PARAMS}],
            "preconditions": ["carpenter's workshop exists"],
            "verification": {"metric": "queued_make_barrel_jobs",
                             "direction": "higher",
                             "description": "barrel jobs queued"},
            "reason": "barrels gate brewing",
            "evidence": {"fort": "r228-clean", "tick_start": 1,
                         "tick_end": 1, "before": 0, "after": 1}})
        self._log(100, True)
        self._log(200, True)
        out = reflection.reflect(self.dir, force=True)
        self.assertEqual([x["kind"] for x in out["lessons"]],
                         ["skill_reinforced"])
        self.assertEqual(
            out["lessons"][0]["evidence"]["skill"],
            "queue-barrel-job")

    def test_single_success_and_bad_kwargs_propose_nothing(self):
        self._log(100, True)
        self._log(100, True)  # same tick: not a second state
        self._log(200, True, action="not_a_catalog_action")
        out = reflection.reflect(self.dir, force=True)
        self.assertEqual(out["lessons"], [])

    def test_malformed_and_corrupt_fail_loudly(self):
        for bad in (0, -1, "20", 2.5, True, None, 100001):
            with self.assertRaises(
                    reflection.ReflectionError, msg=str(bad)):
                reflection.assess(self.dir, bad)
        with self.assertRaises(reflection.ReflectionError):
            reflection.reflect(self.dir, force="yes")
        (self.dir / "reflection.json").write_text("{not json")
        with self.assertRaises(reflection.ReflectionError):
            reflection.read_reflection(self.dir)
        (self.dir / "reflection.json").write_text(json.dumps(
            {"version": 1,
             "watermark": {"decision_id": 0, "event_id": 0},
             "lessons": [{"key": "x", "kind": "bogus",
                          "summary": "s", "count": 1,
                          "evidence": {}, "first_seen_run": 1,
                          "last_seen_run": 1}],
             "runs": []}))
        with self.assertRaises(reflection.ReflectionError):
            reflection.read_reflection(self.dir)

    def test_history_pattern_across_seasons(self):
        for season, tick in (("Spring", 100), ("Summer", 101000)):
            record = history.build_season_record(
                125, season, events=[{"kind": "death",
                                      "tick": tick,
                                      "dwarf": "Urist"}])
            history.write_season_record(self.dir, record)
        out = reflection.reflect(self.dir, force=True)
        self.assertEqual([x["kind"] for x in out["lessons"]],
                         ["history_pattern"])
        self.assertEqual(out["lessons"][0]["count"], 2)
        self.assertEqual(
            out["lessons"][0]["evidence"]["seasons"],
            ["Spring 125", "Summer 125"])

    def test_daemon_config_validation(self):
        cfg = DaemonConfig(reflection_interval_s=5,
                           reflection_threshold=3)
        self.assertEqual(cfg.reflection_threshold, 3)
        for kw in ({"reflection_interval_s": 0},
                   {"reflection_interval_s": "60"},
                   {"reflection_interval_s": True},
                   {"reflection_threshold": 0},
                   {"reflection_threshold": 2.5}):
            with self.assertRaises(ValueError, msg=str(kw)):
                DaemonConfig(**kw)

    def test_empty_state_dir(self):
        empty = self.dir / "empty"
        empty.mkdir()
        out = reflection.read_reflection(empty)
        self.assertEqual(out["lessons"], [])
        self.assertFalse(out["assessment"]["due"])


class TestReflectionRoutes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        journal = Journal(self.dir / "journal.db")
        for tick in (100, 200):
            journal.log_decision(
                _decision(), tick, 125, ok=True, decider="rule",
                fallback_reason="decider_rule")
        import types
        stub = types.SimpleNamespace(state_dir=self.dir)
        self.server = create_server(EventBus(), host="127.0.0.1",
                                    port=0, daemon=stub)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def _req(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                          timeout=5)
        conn.request(method, path,
                     body=json.dumps(body) if body is not None
                     else None,
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        data = json.loads(resp.read())
        conn.close()
        return resp.status, data

    def test_read_run_and_malformed(self):
        status, data = self._req("GET", "/v1/reflection")
        self.assertEqual(status, 200)
        self.assertEqual(data["assessment"]["importance"], 2)
        self.assertEqual(data["lessons"], [])
        # Not due at the default threshold: no run, no writes.
        status, data = self._req("POST", "/v1/reflection/run", {})
        self.assertEqual((status, data["ran"]), (200, False))
        status, data = self._req(
            "POST", "/v1/reflection/run", {"force": True})
        self.assertEqual((status, data["ran"]), (200, True))
        self.assertEqual([x["kind"] for x in data["lessons"]],
                         ["skill_proposal"])
        status, data = self._req("GET", "/v1/reflection")
        self.assertEqual(len(data["lessons"]), 1)
        self.assertEqual(len(data["runs"]), 1)
        for method, path, body in (
                ("GET", "/v1/reflection?bogus=1", None),
                ("GET", "/v1/reflection?threshold=abc", None),
                ("GET", "/v1/reflection?threshold=0", None),
                ("POST", "/v1/reflection/run", {"force": "yes"}),
                ("POST", "/v1/reflection/run", {"threshold": 0}),
                ("POST", "/v1/reflection/run", {"bogus": 1}),
                ("POST", "/v1/reflection/run", [1, 2])):
            status, data = self._req(method, path, body)
            self.assertEqual(status, 400, (method, path, data))


if __name__ == "__main__":
    unittest.main()
