"""Offline tests for the eval runner's scoring wiring (GLM P4).

The runner (scripts/eval_run.py) must pass the Store and the events
journal into the manifest builders — run, replay, AND baselines.
These tests drive the real replay path offline (synthetic log +
real sqlite Store, no game, no daemon) and assert the manifest it
writes reports a death recorded at an ABSOLUTE store tick: the
original bug was that eval_run never passed a store at all, so
every manifest reported lives=100/deaths=0 by construction.
"""
import importlib.util
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import evaluation as ev  # noqa: E402
from dfagent_harness.store import Store  # noqa: E402

_EVAL_RUN = (Path(__file__).resolve().parent.parent
             / "scripts" / "eval_run.py")


def _load_eval_run():
    spec = importlib.util.spec_from_file_location(
        "eval_run_under_test", _EVAL_RUN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _synthetic_log(tmp: Path) -> Path:
    """A one-day run log: 7 citizens throughout, stocks never
    zero, day complete."""
    recs = [
        {"kind": "run_start", "days": 1.0, "window": 150,
         "model": "deepseek-v4.1-flash", "mock": False},
        {"kind": "diary_citizens", "when": "start", "count": 7},
        {"kind": "start_tick", "start_tick": 101323,
         "end_tick": 102523, "date": "125-04-01"},
        {"kind": "snapshot", "tick_no": 1,
         "text": ("Population: 7 citizens.\n"
                  "Stocks: drink 38, food 32, wood 124, stone 0."),
         "suggestion": ""},
        {"kind": "snapshot", "tick_no": 2,
         "text": ("Population: 7 citizens.\n"
                  "Stocks: drink 35, food 32, wood 124, stone 0."),
         "suggestion": ""},
        {"kind": "diary_citizens", "when": "end", "count": 7},
        {"kind": "wealth", "when": "start", "fortress_value": 5418},
        {"kind": "wealth", "when": "end", "fortress_value": 5410},
        {"kind": "run_end", "reason": "day complete", "tick": 102647,
         "end_tick": 102523, "actions_taken": 0, "idle_ticks": 0},
    ]
    p = tmp / "eval-test.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    return p


def _store_with_death(tmp: Path) -> Path:
    """A real world.db with one citizen death at an ABSOLUTE tick
    (125 * 403200 + 102000) inside the run window, plus one
    unit_history sample in-window below the dangerous thresholds
    (so needs is measured 100, not neutral)."""
    db = tmp / "world.db"
    store = Store(db)
    store.record_death(125 * 403200 + 102000, 5407,
                       "died of thirst")
    store.record_unit_history(125 * 403200 + 101500, 5407,
                              hunger=1000, thirst=5000)
    store.close()
    return db


class TestEvalRunPassesStore(unittest.TestCase):
    def test_manifest_with_recorded_death(self):
        # The GLM P4 manifest regression: a manifest built from a
        # run WITH a recorded death must not report lives=100 /
        # deaths=0.
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _synthetic_log(tmp)
            db = _store_with_death(tmp)
            store = Store(db)
            try:
                manifest = ev.build_manifest(
                    log, store=store, scenario_id="S0", tier="day",
                    repeat=1, harness_commit="test")
            finally:
                store.close()
            score_v1 = manifest["score_v1"]
            self.assertEqual(score_v1["dimensions"]["lives"], 60.0)
            self.assertEqual(len(score_v1["evidence"]["deaths"]), 1)
            self.assertEqual(
                score_v1["evidence"]["deaths_source"], "store")
            self.assertEqual(score_v1["dimensions"]["needs"], 100.0)
            self.assertEqual(
                manifest["score_v2"]["dimensions_v2"]["lives"],
                60.0)

    def test_manifest_without_store_uses_log_fallback(self):
        # Same log, no store: lives comes from the population
        # trace (7 -> 7, no deaths) and needs is neutral on its
        # dangerous half.
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _synthetic_log(tmp)
            manifest = ev.build_manifest(
                log, store=None, scenario_id="S0", tier="day",
                repeat=1, harness_commit="test")
            score_v1 = manifest["score_v1"]
            self.assertEqual(score_v1["dimensions"]["lives"], 100.0)
            self.assertEqual(
                score_v1["evidence"]["deaths_source"], "log")
            self.assertEqual(score_v1["dimensions"]["needs"], 75.0)

    def test_replay_writes_manifest_with_store(self):
        # End to end through the runner's replay command: --store
        # + --write-manifests + --record lands a corrected eval
        # row in the scores db.
        eval_run = _load_eval_run()
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _synthetic_log(tmp)
            db = _store_with_death(tmp)
            scores_db = tmp / "scores.db"
            rc = eval_run.main([
                "replay", "--tier", "day",
                "--model", "deepseek-v4.1-flash",
                "--logs", str(log),
                "--store", str(db),
                "--write-manifests", "--record",
                "--db", str(scores_db),
            ])
            self.assertEqual(rc, 0)
            manifest = ev.load_manifest(
                Path(str(log) + ".manifest.json"))
            self.assertEqual(
                manifest["score_v1"]["dimensions"]["lives"], 60.0)
            self.assertEqual(
                len(manifest["score_v1"]["evidence"]["deaths"]), 1)
            from dfagent_harness.scoring import Leaderboard
            lb = Leaderboard(scores_db)
            try:
                rows = lb.list_eval()
            finally:
                lb.close()
            self.assertEqual(len(rows), 1)
            self.assertEqual(
                rows[0]["composite_v1"],
                manifest["score_v1"]["composite"])
            self.assertEqual(
                rows[0]["dimensions"]["lives"], 60.0)

    def test_replay_without_store_file_falls_back(self):
        # --store pointing at a missing file: the runner warns
        # and scores from the log alone (no crash, no silent 100
        # on the dangerous half).
        eval_run = _load_eval_run()
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            log = _synthetic_log(tmp)
            rc = eval_run.main([
                "replay", "--tier", "day",
                "--model", "deepseek-v4.1-flash",
                "--logs", str(log),
                "--store", str(tmp / "no-such-world.db"),
                "--write-manifests",
            ])
            self.assertEqual(rc, 0)
            manifest = ev.load_manifest(
                Path(str(log) + ".manifest.json"))
            self.assertEqual(
                manifest["score_v1"]["evidence"]["deaths_source"],
                "log")
            self.assertEqual(
                manifest["score_v1"]["dimensions"]["needs"], 75.0)


class _FakeSnapResp:
    """A urlopen response: the snapshot body as JSON bytes."""

    def __init__(self, text: str):
        self._body = json.dumps({"text": text}).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


#: The anchor snapshot: paused, 125-04-01, 7 citizens — what
#: _anchor_loaded accepts.
_GOOD_ANCHOR_TEXT = (
    "paused: True\n"
    "date: 125-04-01\n"
    "Population: 7 citizens\n"
    "Stocks: drink 38, food 32.")


def _warming_503() -> urllib.error.HTTPError:
    """The daemon's warming 503, as urlopen raises it."""
    body = json.dumps({
        "error": {
            "code": "COLLECT_IN_PROGRESS",
            "message": "the snapshot cache is still warming; retry "
                       "after the first tick lands",
            "detail": {"warming": True}}}).encode()
    return urllib.error.HTTPError(
        "http://127.0.0.1:9/v1/snapshot", 503, "Service Unavailable",
        hdrs=None, fp=io.BytesIO(body))


def _other_503(code: str) -> urllib.error.HTTPError:
    body = json.dumps({
        "error": {"code": code, "message": "not the anchor"}}).encode()
    return urllib.error.HTTPError(
        "http://127.0.0.1:9/v1/snapshot", 503, "Service Unavailable",
        hdrs=None, fp=io.BytesIO(body))


class TestAnchorLoadedWarmingRetry(unittest.TestCase):
    """_anchor_loaded must wait out a warming snapshot 503, not
    fail the suite (snapshot-pre-tick-guard: the route 503s
    COLLECT_IN_PROGRESS while the first tick warms the cache, and
    this check runs right after _wait_daemon_healthy — inside
    that window)."""

    def _run(self, urlopen_side_effect, monotonic_values):
        eval_run = _load_eval_run()
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            token = tmp / "token"
            token.write_text("x" * 32)
            sleeps: list[float] = []
            with mock.patch("urllib.request.urlopen",
                            side_effect=urlopen_side_effect), \
                    mock.patch("time.sleep",
                               side_effect=lambda s: sleeps.append(s)), \
                    mock.patch("time.monotonic",
                               side_effect=monotonic_values):
                ok = eval_run._anchor_loaded(
                    "http://127.0.0.1:9", token)
            return ok, sleeps

    def test_warming_503_then_success(self):
        ok, sleeps = self._run(
            [_warming_503(), _warming_503(),
             _FakeSnapResp(_GOOD_ANCHOR_TEXT)],
            [1000.0, 1001.0, 1002.0])
        self.assertTrue(ok)
        self.assertEqual(sleeps, [10.0, 10.0])

    def test_non_retryable_503_fails_fast(self):
        ok, sleeps = self._run(
            [_other_503("GAME_NOT_RUNNING")], [1000.0])
        self.assertFalse(ok)
        self.assertEqual(sleeps, [])

    def test_warming_503_past_deadline_fails(self):
        # Deadline is entry + 150 s: a 503 after it fails fast
        # instead of waiting forever on a daemon that never warms.
        ok, sleeps = self._run(
            [_warming_503()], [1000.0, 1200.0])
        self.assertFalse(ok)
        self.assertEqual(sleeps, [])

    def test_malformed_503_body_fails_fast(self):
        # Malformed-input rule: an unparseable 503 body is not
        # retryable — it fails fast, never raises, never waits.
        bad = urllib.error.HTTPError(
            "http://127.0.0.1:9/v1/snapshot", 503,
            "Service Unavailable", hdrs=None,
            fp=io.BytesIO(b"not json"))
        ok, sleeps = self._run([bad], [1000.0])
        self.assertFalse(ok)
        self.assertEqual(sleeps, [])

    def test_warming_retry_does_not_consume_empty_text_retry(self):
        # Warming retries are their own bounded loop: a 503, then
        # an empty snapshot, then the anchor must still verify —
        # the empty-text retry (sleep 30, one retry) is untouched.
        ok, sleeps = self._run(
            [_warming_503(), _FakeSnapResp(""),
             _FakeSnapResp(_GOOD_ANCHOR_TEXT)],
            [1000.0, 1001.0])
        self.assertTrue(ok)
        self.assertEqual(sleeps, [10.0, 30.0])


if __name__ == "__main__":
    unittest.main()
