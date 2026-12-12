"""Skill library (R2-28 first slice): capture, promotion, drop.

Offline: the store rules and the HTTP routes. The live proof
(two real queue_job successes on scratch promoting a candidate)
is proof/next-step4-r2-28/PROOF.md. Fixture action/params are the
real catalog shape for queue_job (building_id/job/count).
"""
import copy
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import skills  # noqa: E402
from dfagent_harness.events import EventBus  # noqa: E402
from dfagent_harness.server import create_server  # noqa: E402


def _candidate(**overrides):
    payload = {
        "name": "queue-barrel-job",
        "sequence": [{"action": "queue_job",
                      "params": {"building_id": 8,
                                 "job": "make_barrel",
                                 "count": 1}}],
        "preconditions": ["a carpenter's workshop exists",
                          "wood is available"],
        "verification": {
            "metric": "queued_make_barrel_jobs",
            "direction": "higher",
            "description": "make_barrel jobs in the world job list"},
        "reason": "barrels gate brewing; queue one ahead of need",
        "evidence": {"fort": "r228-clean", "tick_start": 101323,
                     "tick_end": 101323, "before": 0, "after": 1},
    }
    payload.update(overrides)
    return payload


def _evidence(**overrides):
    evidence = {"fort": "r228-clean", "tick_start": 102000,
                "tick_end": 102000, "before": 1, "after": 2}
    evidence.update(overrides)
    return evidence


class TestSkillStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_candidate_then_second_success_promotes(self):
        record = skills.record_candidate(self.dir, _candidate())
        self.assertEqual(record["status"], "candidate")
        self.assertEqual(len(record["successes"]), 1)
        # Same success again is not a second success.
        with self.assertRaises(skills.SkillError):
            skills.record_success(
                self.dir, "queue-barrel-job",
                _evidence(tick_start=101323, tick_end=101323,
                          before=0, after=1))
        record = skills.record_success(
            self.dir, "queue-barrel-job", _evidence())
        self.assertEqual(record["status"], "skill")
        self.assertEqual(len(record["successes"]), 2)
        self.assertEqual(
            [r["name"] for r in skills.list_skills(self.dir, "skill")],
            ["queue-barrel-job"])
        self.assertEqual(skills.list_skills(self.dir, "candidate"), [])
        self.assertEqual(
            skills.get_skill(self.dir, "queue-barrel-job")["reason"],
            "barrels gate brewing; queue one ahead of need")

    def test_failed_retest_drops_candidate_keeps_skill(self):
        skills.record_candidate(self.dir, _candidate())
        dropped = skills.record_failure(
            self.dir, "queue-barrel-job",
            _evidence(before=1, after=1, note="no job appeared"))
        self.assertEqual(dropped["status"], "dropped")
        self.assertEqual(skills.list_skills(self.dir), [])
        with self.assertRaises(skills.SkillNotFound):
            skills.get_skill(self.dir, "queue-barrel-job")
        # A promoted skill keeps the failure and stays a skill.
        skills.record_candidate(self.dir, _candidate())
        skills.record_success(self.dir, "queue-barrel-job",
                              _evidence())
        record = skills.record_failure(
            self.dir, "queue-barrel-job",
            _evidence(tick_start=103000, tick_end=103000,
                      before=2, after=2))
        self.assertEqual(record["status"], "skill")
        self.assertEqual(len(record["failures"]), 1)

    def test_duplicate_and_unknown(self):
        skills.record_candidate(self.dir, _candidate())
        with self.assertRaises(skills.SkillConflict):
            skills.record_candidate(self.dir, _candidate())
        with self.assertRaises(skills.SkillNotFound):
            skills.record_success(self.dir, "nope", _evidence())
        with self.assertRaises(skills.SkillError):
            skills.list_skills(self.dir, "promoted")

    def test_malformed_table(self):
        bad_payloads = []
        for mutate in (
                lambda p: p.update(name="Queue Barrel"),
                lambda p: p.update(sequence=[]),
                lambda p: p.update(sequence=[
                    {"action": "fly_to_moon", "params": {}}]),
                lambda p: p.update(sequence=[
                    {"action": "queue_job",
                     "params": {"job": "make_barrel"}}]),
                lambda p: p.update(sequence=[
                    {"action": "queue_job",
                     "params": {"building_id": 8,
                                "job": "make_barrel",
                                "warp": 1}}]),
                lambda p: p.update(sequence=[
                    {"action": "queue_job", "params": "make_barrel"}]),
                lambda p: p.update(preconditions=[]),
                lambda p: p.update(preconditions=[""]),
                lambda p: p.update(reason=""),
                lambda p: p["verification"].update(direction="up"),
                lambda p: p["verification"].update(metric="Jobs!"),
                lambda p: p["evidence"].update(before=1, after=1),
                lambda p: p["evidence"].update(before=2, after=1),
                lambda p: p["evidence"].update(before=True),
                lambda p: p["evidence"].update(tick_start=-1),
                lambda p: p["evidence"].update(tick_end=1),
                lambda p: p["evidence"].update(fort=""),
                lambda p: p.update(extra=1),
                lambda p: p.pop("reason"),
        ):
            payload = copy.deepcopy(_candidate())
            mutate(payload)
            bad_payloads.append(payload)
        for payload in bad_payloads:
            with self.assertRaises(skills.SkillError, msg=str(payload)):
                skills.record_candidate(self.dir, payload)
        self.assertEqual(skills.list_skills(self.dir), [])
        # An improving "failure" is refused, not recorded.
        skills.record_candidate(self.dir, _candidate())
        with self.assertRaises(skills.SkillError):
            skills.record_failure(self.dir, "queue-barrel-job",
                                  _evidence())

    def test_prefetch_offers_promoted_tagged_skills_only(self):
        # Untagged capture loads with events=[] (pre-tag shape).
        record = skills.record_candidate(self.dir, _candidate())
        self.assertEqual(record["events"], [])
        skills.record_success(self.dir, "queue-barrel-job",
                              _evidence())
        self.assertEqual(
            skills.prefetch_for_event(self.dir, "low_drink"), [])
        # A tagged candidate is not pre-fetched until promoted.
        skills.record_candidate(self.dir, _candidate(
            name="queue-barrel-ahead", events=["low_drink"]))
        self.assertEqual(
            skills.prefetch_for_event(self.dir, "low_drink"), [])
        skills.record_success(self.dir, "queue-barrel-ahead",
                              _evidence())
        offered = skills.prefetch_for_event(self.dir, "low_drink")
        self.assertEqual([r["name"] for r in offered],
                         ["queue-barrel-ahead"])
        self.assertEqual(offered[0]["events"], ["low_drink"])
        self.assertEqual(len(offered[0]["successes"]), 2)
        # A kind nobody declared is empty; an unknown kind is
        # refused by name, never a silent empty.
        self.assertEqual(
            skills.prefetch_for_event(self.dir, "invasion"), [])
        for bad in ("bogus_kind", "", None, 7):
            with self.assertRaises(skills.SkillError):
                skills.prefetch_for_event(self.dir, bad)

    def test_malformed_events_refused(self):
        for events in ("low_drink", ["bogus_kind"], ["low_drink",
                       "low_drink"], [7], [None],
                       ["low_drink"] * 21):
            with self.assertRaises(skills.SkillError, msg=str(events)):
                skills.record_candidate(
                    self.dir, _candidate(events=events))
        self.assertEqual(skills.list_skills(self.dir), [])
        # A stored record with a dead tag fails loudly on load.
        record = _candidate(events=["bogus_kind"])
        record.pop("evidence")
        record.update(status="candidate",
                      successes=[_evidence(tick_start=1, tick_end=1,
                                           before=0, after=1)],
                      failures=[])
        (self.dir / "skills.json").write_text(json.dumps(
            {"version": 1, "skills": [record]}))
        with self.assertRaises(skills.SkillError):
            skills.list_skills(self.dir)

    def test_corrupt_store_fails_loudly(self):
        (self.dir / "skills.json").write_text("{not json")
        with self.assertRaises(skills.SkillError):
            skills.list_skills(self.dir)
        # A hand-promoted skill with one success is inconsistent:
        # promotion needs the second live verified success.
        record = _candidate()
        record.pop("evidence")
        record.update(status="skill",
                      successes=[_evidence(tick_start=1, tick_end=1,
                                           before=0, after=1)],
                      failures=[])
        (self.dir / "skills.json").write_text(json.dumps(
            {"version": 1, "skills": [record]}))
        with self.assertRaises(skills.SkillError):
            skills.list_skills(self.dir)


class TestSkillRoutes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        import types
        stub = types.SimpleNamespace(state_dir=Path(self.tmp.name))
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

    def test_capture_promote_offer_drop(self):
        status, data = self._req("GET", "/v1/skills")
        self.assertEqual((status, data["count"]), (200, 0))
        status, data = self._req(
            "POST", "/v1/skills", _candidate(events=["low_drink"]))
        self.assertEqual(status, 201)
        self.assertEqual(data["status"], "candidate")
        self.assertEqual(data["events"], ["low_drink"])
        # Candidates are never pre-fetched.
        status, data = self._req("GET", "/v1/skills?event=low_drink")
        self.assertEqual((status, data["count"], data["event"]),
                         (200, 0, "low_drink"))
        status, _ = self._req("POST", "/v1/skills", _candidate())
        self.assertEqual(status, 409)
        status, data = self._req(
            "POST", "/v1/skills/queue-barrel-job/success",
            _evidence())
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "skill")
        status, data = self._req("GET", "/v1/skills?status=skill")
        self.assertEqual(data["count"], 1)
        # Promoted + tagged: pre-fetched on its event, not others.
        status, data = self._req("GET", "/v1/skills?event=low_drink")
        self.assertEqual((status, data["count"]), (200, 1))
        self.assertEqual(data["skills"][0]["name"],
                         "queue-barrel-job")
        status, data = self._req(
            "GET", "/v1/skills?event=low_drink&status=skill")
        self.assertEqual((status, data["count"]), (200, 1))
        status, data = self._req("GET", "/v1/skills?event=invasion")
        self.assertEqual((status, data["count"]), (200, 0))
        status, data = self._req("GET", "/v1/skills/queue-barrel-job")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["successes"]), 2)
        # Malformed / unknown legs are 400/404, never 500.
        for method, path, body, want in (
                ("GET", "/v1/skills?status=promoted", None, 400),
                ("GET", "/v1/skills?bogus=1", None, 400),
                ("GET", "/v1/skills?event=bogus_kind", None, 400),
                ("GET", "/v1/skills?event=", None, 400),
                ("GET", "/v1/skills?event=low_drink&status=candidate",
                 None, 400),
                ("POST", "/v1/skills",
                 _candidate(name="bad-tag", events=["bogus"]), 400),
                ("GET", "/v1/skills/nope", None, 404),
                ("POST", "/v1/skills", {"name": "x"}, 400),
                ("POST", "/v1/skills/nope/success", _evidence(), 404),
                ("POST", "/v1/skills/queue-barrel-job/failure",
                 _evidence(tick_start=9, tick_end=9), 400)):
            status, data = self._req(method, path, body)
            self.assertEqual(status, want, (method, path, data))


if __name__ == "__main__":
    unittest.main()
