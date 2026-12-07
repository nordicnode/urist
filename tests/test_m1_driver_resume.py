"""Offline tests for driver resume mode (--resume LOG).

A long run split across driver restarts (crash, machine sleep) is
ONE run, not several: --resume re-opens the run log, keeps the
ORIGINAL run_start (days_planned, start_tick) and extends only
the end. Tested by loading scripts/m1_driver.py directly, the
same pattern as test_m1_driver_emission.py. No game, no network.

The synthetic logs use the record shapes the driver actually
emits (run_start / start_tick / clock_advance / action /
idle_tick / run_end — the pilot log's shapes, SCOPE.md §3);
live verification of the real join is separate (proof/
year-run-resume-story/PROOF.md).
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

from dfagent_harness.scoring import parse_run_log  # noqa: E402
from dfagent_harness.year_tier import score_year_run  # noqa: E402

START_TICK = 100000
DAYS = 7.0
END_TICK = START_TICK + int(DAYS * 1200)


def _segment1(path: Path, *, days: float = DAYS,
              start_tick: int = START_TICK,
              last_tick: int = 102500, tick_no: int = 3,
              run_end: dict | None = None) -> Path:
    """A first segment as a killed driver leaves it: run_start,
    start_tick, one action with a diary phrase, one idle tick,
    clock advances to last_tick — and no run_end (the kill)."""
    end_tick = start_tick + int(days * 1200)
    recs = [
        {"ts": "2026-12-06T07:36:39+00:00", "tick_no": 0,
         "kind": "run_start", "days": days, "window": 150,
         "model": "deepseek-v4.1-flash-1017", "mock": False,
         "noop": False, "scripted": False, "guidance_off": None,
         "harness_commit": "a" * 40, "protocol_version": 1},
        {"ts": "2026-12-06T07:36:40+00:00", "tick_no": 0,
         "kind": "start_tick", "start_tick": start_tick,
         "end_tick": end_tick, "date": "125-04-01"},
        {"ts": "2026-12-06T07:36:41+00:00", "tick_no": 0,
         "kind": "preflight_fresh", "drink": 38, "citizens": 7},
        {"ts": "2026-12-06T07:36:42+00:00", "tick_no": 0,
         "kind": "wealth", "when": "start", "fortress_value": 1000,
         "created_value": 100, "item_count": 10},
        {"ts": "2026-12-06T07:37:00+00:00", "tick_no": 1,
         "kind": "snapshot", "text": "OBS",
         "suggestion": "run the brew task"},
        {"ts": "2026-12-06T07:37:01+00:00", "tick_no": 1,
         "kind": "action", "name": "task:brew", "ok": True,
         "reason": "brew x1 completed",
         "model_reason": "need drink",
         "params": {}, "phrase": "brewed a batch"},
        {"ts": "2026-12-06T07:38:00+00:00", "tick_no": 1,
         "kind": "clock_advance", "tick_before": start_tick,
         "tick_after": 101300, "advanced": 1300,
         "sleep_s": 1.0, "unpaused_s": 1.0, "rate": 100.0,
         "slices": 1, "stuck": False},
        {"ts": "2026-12-06T07:39:00+00:00", "tick_no": 2,
         "kind": "snapshot", "text": "OBS", "suggestion": None},
        {"ts": "2026-12-06T07:39:01+00:00", "tick_no": 2,
         "kind": "idle_tick", "reasoning": "", "stall_ticks": 1},
        {"ts": "2026-12-06T07:40:00+00:00", "tick_no": 2,
         "kind": "clock_advance", "tick_before": 101300,
         "tick_after": last_tick, "advanced": 1200,
         "sleep_s": 1.0, "unpaused_s": 1.0, "rate": 100.0,
         "slices": 1, "stuck": False},
        {"ts": "2026-12-06T07:41:00+00:00", "tick_no": tick_no,
         "kind": "snapshot", "text": "OBS", "suggestion": None},
    ]
    if run_end is not None:
        recs.append(run_end)
    path.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    return path


def _joined_336(path: Path) -> Path:
    """A joined 336-day log as a resumed run leaves it: segment 1
    (killed), a run_resume boundary, segment 2 to a max_ticks end.
    The scorer must accept it as ONE year run."""
    start_tick = START_TICK
    end_tick = start_tick + 336 * 1200
    recs = [
        {"ts": "2026-12-06T07:36:39+00:00", "tick_no": 0,
         "kind": "run_start", "days": 336.0, "window": 150,
         "model": "deepseek-v4.1-flash-1017", "mock": False,
         "noop": False, "scripted": False, "guidance_off": None,
         "harness_commit": "a" * 40, "protocol_version": 1},
        {"ts": "2026-12-06T07:36:40+00:00", "tick_no": 0,
         "kind": "start_tick", "start_tick": start_tick,
         "end_tick": end_tick, "date": "125-04-01"},
        {"ts": "2026-12-06T07:36:42+00:00", "tick_no": 0,
         "kind": "wealth", "when": "start", "fortress_value": 1000,
         "created_value": 100, "item_count": 10},
        {"ts": "2026-12-06T07:36:43+00:00", "tick_no": 0,
         "kind": "diary_citizens", "when": "start", "count": 7},
        {"ts": "2026-12-06T07:37:00+00:00", "tick_no": 1,
         "kind": "snapshot",
         "text": "Stocks: drink 38, food 32, wood 124, stone 0.",
         "suggestion": "run the brew task"},
        {"ts": "2026-12-06T07:37:01+00:00", "tick_no": 1,
         "kind": "action", "name": "task:brew", "ok": True,
         "reason": "brew x1 completed", "model_reason": "need drink",
         "params": {}, "phrase": "brewed a batch"},
        {"ts": "2026-12-06T07:40:00+00:00", "tick_no": 2,
         "kind": "clock_advance", "tick_before": start_tick,
         "tick_after": 102500, "advanced": 2500,
         "sleep_s": 1.0, "unpaused_s": 1.0, "rate": 100.0,
         "slices": 1, "stuck": False},
        {"ts": "2026-12-06T08:00:00+00:00", "tick_no": 2,
         "kind": "run_resume", "resumed_from": str(path),
         "prev_last_tick": 102500, "resume_tick": 102500,
         "tick_gap": 0, "days_planned": 336.0,
         "start_tick": start_tick, "end_tick": end_tick,
         "model": "deepseek-v4.1-flash-1017"},
        {"ts": "2026-12-06T08:01:00+00:00", "tick_no": 3,
         "kind": "snapshot",
         "text": "Stocks: drink 60, food 40, wood 100, stone 0.",
         "suggestion": "run the brew task"},
        {"ts": "2026-12-06T08:01:01+00:00", "tick_no": 3,
         "kind": "action", "name": "task:brew", "ok": True,
         "reason": "brew x1 completed", "model_reason": "need drink",
         "params": {}, "phrase": "brewed a batch"},
        {"ts": "2026-12-06T08:02:00+00:00", "tick_no": 3,
         "kind": "wealth", "when": "end", "fortress_value": 1100,
         "created_value": 120, "item_count": 11},
        {"ts": "2026-12-06T08:02:00+00:00", "tick_no": 3,
         "kind": "diary_citizens", "when": "end", "count": 7},
        {"ts": "2026-12-06T08:02:01+00:00", "tick_no": 3,
         "kind": "run_end", "reason": "max_ticks reached",
         "tick": 103000, "end_tick": end_tick,
         "actions_taken": 2, "idle_ticks": 0},
    ]
    path.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    return path


class TestLoadResumeState(unittest.TestCase):
    def test_killed_run_reads_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _segment1(Path(tmp) / "m1.jsonl")
            state = m1_driver.load_resume_state(path)
            self.assertEqual(state["days_planned"], DAYS)
            self.assertEqual(state["model"],
                             "deepseek-v4.1-flash-1017")
            self.assertEqual(state["start_tick"], START_TICK)
            self.assertEqual(state["end_tick"], END_TICK)
            self.assertEqual(state["last_tick"], 102500)
            self.assertEqual(state["tick_no"], 3)
            self.assertEqual(state["actions_taken"], 1)
            self.assertEqual(state["idle_ticks"], 1)
            self.assertEqual(len(state["diary_decisions"]), 1)
            self.assertEqual(state["diary_decisions"][0]["decision"],
                             "brewed a batch")
            self.assertIsNone(state["run_end"])
            self.assertFalse(state["already_complete"])

    def test_max_ticks_end_is_resumable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _segment1(
                Path(tmp) / "m1.jsonl",
                run_end={"ts": "2026-12-06T07:41:00+00:00",
                         "tick_no": 3, "kind": "run_end",
                         "reason": "max_ticks reached", "tick": 102500,
                         "end_tick": END_TICK})
            state = m1_driver.load_resume_state(path)
            self.assertFalse(state["already_complete"])
            self.assertEqual(state["last_tick"], 102500)

    def test_day_complete_end_is_not_resumable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _segment1(
                Path(tmp) / "m1.jsonl",
                run_end={"ts": "2026-12-06T07:41:00+00:00",
                         "tick_no": 3, "kind": "run_end",
                         "reason": "day complete", "tick": END_TICK,
                         "end_tick": END_TICK,
                         "actions_taken": 1, "idle_ticks": 1})
            state = m1_driver.load_resume_state(path)
            self.assertTrue(state["already_complete"])

    def test_fort_dead_end_is_not_resumable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _segment1(
                Path(tmp) / "m1.jsonl",
                run_end={"ts": "2026-12-06T07:41:00+00:00",
                         "tick_no": 3, "kind": "run_end",
                         "reason": "fort dead", "tick": 103000})
            state = m1_driver.load_resume_state(path)
            self.assertTrue(state["already_complete"])

    def test_malformed_logs(self):
        cases = {
            "missing file": None,
            "empty file": "",
            "garbage only": "not json\n[1, 2]\n",
            "no run_start": (
                '{"kind": "start_tick", "start_tick": 100000, '
                '"end_tick": 108400}\n'),
            "two run_starts": None,  # built below
            "no start_tick": (
                '{"kind": "run_start", "days": 7.0}\n'),
            "two start_ticks": None,  # built below
            "days missing": (
                '{"kind": "run_start", "window": 150}\n'
                '{"kind": "start_tick", "start_tick": 100000, '
                '"end_tick": 108400}\n'),
            "days not a number": (
                '{"kind": "run_start", "days": "seven"}\n'
                '{"kind": "start_tick", "start_tick": 100000, '
                '"end_tick": 108400}\n'),
            "days zero": (
                '{"kind": "run_start", "days": 0}\n'
                '{"kind": "start_tick", "start_tick": 100000, '
                '"end_tick": 108400}\n'),
            "start_tick not an int": (
                '{"kind": "run_start", "days": 7.0}\n'
                '{"kind": "start_tick", "start_tick": "100000", '
                '"end_tick": 108400}\n'),
            "no observed tick": (
                '{"kind": "run_start", "days": 7.0}\n'
                '{"kind": "start_tick", "start_tick": 100000, '
                '"end_tick": 108400}\n'),
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in cases.items():
                with self.subTest(case=name):
                    path = Path(tmp) / "m1.jsonl"
                    if name == "missing file":
                        if path.exists():
                            path.unlink()
                    elif name == "two run_starts":
                        _segment1(path)
                        with open(path, "a") as f:
                            f.write(json.dumps(
                                {"kind": "run_start", "days": 7.0})
                                + "\n")
                    elif name == "two start_ticks":
                        _segment1(path)
                        with open(path, "a") as f:
                            f.write(json.dumps(
                                {"kind": "start_tick",
                                 "start_tick": 102500,
                                 "end_tick": END_TICK}) + "\n")
                    else:
                        path.write_text(text if text is not None
                                        else "")
                    with self.assertRaises(ValueError):
                        m1_driver.load_resume_state(path)


class TestJoinedLogParsesAsOneRun(unittest.TestCase):
    def test_joined_336_log_scores_as_one_year_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _joined_336(Path(tmp) / "m1-year.jsonl")
            run = parse_run_log(path)
            self.assertEqual(run["days_planned"], 336.0)
            self.assertEqual(run["start_tick"], START_TICK)
            self.assertEqual(run["end_tick"],
                             START_TICK + 336 * 1200)
            self.assertEqual(run["model"],
                             "deepseek-v4.1-flash-1017")
            # The scorer accepts the joined log as ONE year run
            # (no raise); the run was cut short by max_ticks, so
            # validity honestly says unclassified, not valid.
            scored = score_year_run(path)
            self.assertEqual(scored["days_planned"], 336)
            self.assertEqual(scored["validity"], "unclassified")
            self.assertIn("max_ticks", scored["validity_reason"])
            self.assertAlmostEqual(
                scored["days_lasted"], (103000 - START_TICK) / 1200.0)

    def test_joined_7_day_log_still_refused_by_year_scorer(self):
        # The 336 guard is NOT weakened: a short joined run is
        # still not a year run.
        with tempfile.TemporaryDirectory() as tmp:
            path = _segment1(Path(tmp) / "m1.jsonl")
            with self.assertRaises(ValueError):
                score_year_run(path)


def _driver(tmp, **over):
    args = SimpleNamespace(mock=False, model="x",
                           out=str(Path(tmp) / "m1.jsonl"),
                           days=DAYS, window=150, max_ticks=0,
                           noop=False, scripted=True,
                           guidance_off=None, resume=None,
                           provider="freepi", daemon_url=None,
                           token_path=None, state_dir=None)
    args.__dict__.update(over)
    with mock.patch.object(m1_driver, "DaemonClient") as cls:
        daemon = mock.Mock()
        daemon.catalog.return_value = {"actions": []}
        cls.return_value = daemon
        driver = m1_driver.M1Driver(args)
    driver.daemon = daemon
    driver.catalog_text = '{"actions": []}'
    return driver


def _log_records(tmp):
    path = Path(tmp) / "m1.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()
            if line.strip()]


class TestResumeDriverRun(unittest.TestCase):
    def _stub_daemon(self, driver):
        daemon = driver.daemon
        daemon.get.return_value = {"paused": True}
        daemon.stocks_fresh.return_value = {"drink_units": 50}
        daemon.units_citizens.return_value = [
            {"id": i, "name": f"Dwarf {i}"} for i in range(7)]
        daemon.daemon_control.return_value = {"loop_paused": True}
        daemon.wealth.return_value = {"fortress_value": 1000,
                                      "created_value": 100,
                                      "item_count": 10}
        daemon.post.return_value = {"advanced": 150,
                                    "tick_after": 102650,
                                    "unpaused_s": 1.0}
        daemon.run_task.return_value = {"ok": True,
                                        "reason": "brew x1 completed"}
        return daemon

    def _snapshots(self, ticks, suggestion=None):
        return [{"text": "OBS", "tick": t, "date": "125-04-01",
                 "sections": {"status": "7 citizens",
                              "stocks": "drink 50"},
                 "suggestion": suggestion} for t in ticks]

    def _run(self, driver):
        with mock.patch(
                "dfagent_harness.store.Store") as store_cls, \
            mock.patch(
                "dfagent_harness.store.default_world_db_path",
                return_value="/tmp/world.db"):
            store_cls.return_value.clear_snapshots.return_value = 0
            return driver.run()

    def test_resume_joins_one_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _segment1(Path(tmp) / "m1.jsonl")
            driver = _driver(tmp, resume=str(path), max_ticks=5)
            self._stub_daemon(driver)
            snaps = self._snapshots([102500, 103000, END_TICK])
            snaps[1]["suggestion"] = (
                "Suggested action: run the brew task")
            driver.daemon.snapshot.side_effect = snaps
            rc = self._run(driver)
            self.assertEqual(rc, 0)
            recs = _log_records(tmp)
            # Exactly ONE run_start and ONE start_tick, both the
            # originals; one run_resume boundary instead.
            starts = [r for r in recs if r.get("kind") == "run_start"]
            self.assertEqual(len(starts), 1)
            self.assertEqual(starts[0]["days"], DAYS)
            ticks = [r for r in recs if r.get("kind") == "start_tick"]
            self.assertEqual(len(ticks), 1)
            self.assertEqual(ticks[0]["start_tick"], START_TICK)
            resumes = [r for r in recs
                       if r.get("kind") == "run_resume"]
            self.assertEqual(len(resumes), 1)
            self.assertEqual(resumes[0]["prev_last_tick"], 102500)
            self.assertEqual(resumes[0]["resume_tick"], 102500)
            self.assertEqual(resumes[0]["tick_gap"], 0)
            self.assertEqual(resumes[0]["start_tick"], START_TICK)
            self.assertEqual(resumes[0]["end_tick"], END_TICK)
            # The run completed as one run: day complete at the
            # ORIGINAL end tick, counters cumulative.
            ends = [r for r in recs if r.get("kind") == "run_end"]
            self.assertEqual(len(ends), 1)
            self.assertEqual(ends[0]["reason"], "day complete")
            # Resume's post-crash pause read and pre-flight's read
            # both outlast a collect (the old resume read was 15 s
            # and could refuse a healthy resume behind a collect).
            pause_timeouts = [
                kwargs["timeout"]
                for args, kwargs in driver.daemon.get.call_args_list
                if args and args[0] == "/v1/pause"]
            self.assertGreaterEqual(len(pause_timeouts), 2)
            self.assertEqual(set(pause_timeouts),
                             {m1_driver.PAUSE_READ_TIMEOUT_S})
            self.assertEqual(ends[0]["tick"], END_TICK)
            self.assertEqual(ends[0]["actions_taken"], 2)
            self.assertEqual(ends[0]["idle_ticks"], 1)
            # No second run-start wealth: the scorer still reads
            # the original start wealth.
            wealths = [r for r in recs
                       if r.get("kind") == "wealth"
                       and r.get("when") == "start"]
            self.assertEqual(len(wealths), 1)
            # tick_no continued past the segment-1 max (3), so
            # the decision-log joins never collide.
            turn_nos = [r["tick_no"] for r in recs
                        if r.get("kind") == "model_turn"]
            self.assertTrue(all(n > 3 for n in turn_nos))
            self.assertTrue(turn_nos)
            # And the joined log parses as one run.
            run = parse_run_log(path)
            self.assertEqual(run["days_planned"], DAYS)
            self.assertEqual(run["start_tick"], START_TICK)

    def test_resume_refused_on_rewind(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _segment1(Path(tmp) / "m1.jsonl")
            before = path.read_bytes()
            driver = _driver(tmp, resume=str(path), max_ticks=5)
            self._stub_daemon(driver)
            # The fort reads an EARLIER tick than the segment
            # ended at: reloaded to an older state.
            driver.daemon.snapshot.side_effect = self._snapshots(
                [102000])
            rc = self._run(driver)
            self.assertEqual(rc, 2)
            self.assertEqual(path.read_bytes(), before)

    def test_resume_refused_on_days_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _segment1(Path(tmp) / "m1.jsonl")
            before = path.read_bytes()
            driver = _driver(tmp, resume=str(path), days=1.0,
                             max_ticks=5)
            self._stub_daemon(driver)
            driver.daemon.snapshot.side_effect = self._snapshots(
                [102500])
            rc = self._run(driver)
            self.assertEqual(rc, 2)
            self.assertEqual(path.read_bytes(), before)

    def test_resume_refused_on_completed_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _segment1(
                Path(tmp) / "m1.jsonl",
                run_end={"ts": "2026-12-06T07:41:00+00:00",
                         "tick_no": 3, "kind": "run_end",
                         "reason": "day complete", "tick": END_TICK,
                         "end_tick": END_TICK,
                         "actions_taken": 1, "idle_ticks": 1})
            before = path.read_bytes()
            driver = _driver(tmp, resume=str(path), max_ticks=5)
            self._stub_daemon(driver)
            driver.daemon.snapshot.side_effect = self._snapshots(
                [END_TICK])
            rc = self._run(driver)
            self.assertEqual(rc, 2)
            self.assertEqual(path.read_bytes(), before)


class TestMainArgResolution(unittest.TestCase):
    """main() resolves --days / --out / --resume before the driver
    starts. The --out default once rode on the --days default's
    `if` (a regression that made `--days 7` without --out leave
    args.out None); these tests pin the resolution."""

    def _main(self, tmp, argv):
        token = Path(tmp) / "token"
        token.write_text("tok")
        full = argv + ["--token-path", str(token)]
        with mock.patch.object(sys, "argv",
                               ["m1_driver.py"] + full), \
             mock.patch.object(m1_driver, "M1Driver") as ctor:
            ctor.return_value.run.return_value = 0
            rc = m1_driver.main()
        return rc, ctor

    def test_explicit_days_without_out_gets_default_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, ctor = self._main(tmp, ["--days", "7", "--mock"])
            self.assertEqual(rc, 0)
            ctor.assert_called_once()
            args = ctor.call_args[0][0]
            self.assertEqual(args.days, 7.0)
            self.assertIn("logs/m1-", args.out)
            self.assertTrue(args.out.endswith(".jsonl"))

    def test_no_days_no_out_defaults_to_one_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, ctor = self._main(tmp, ["--mock"])
            self.assertEqual(rc, 0)
            args = ctor.call_args[0][0]
            self.assertEqual(args.days, 1.0)
            self.assertIn("logs/m1-", args.out)

    def test_resume_without_days_or_out_uses_the_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _segment1(Path(tmp) / "m1.jsonl")
            rc, ctor = self._main(tmp, ["--resume", str(path),
                                        "--mock"])
            self.assertEqual(rc, 0)
            args = ctor.call_args[0][0]
            self.assertEqual(args.out, str(path))
            self.assertEqual(args.days, DAYS)

    def test_resume_with_wrong_days_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _segment1(Path(tmp) / "m1.jsonl")
            rc, ctor = self._main(tmp, ["--resume", str(path),
                                        "--days", "1", "--mock"])
            self.assertEqual(rc, 2)
            ctor.assert_not_called()

    def test_resume_with_other_out_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _segment1(Path(tmp) / "m1.jsonl")
            rc, ctor = self._main(
                tmp, ["--resume", str(path),
                      "--out", str(Path(tmp) / "other.jsonl"),
                      "--mock"])
            self.assertEqual(rc, 2)
            ctor.assert_not_called()

    def test_resume_missing_log_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, ctor = self._main(
                tmp, ["--resume", str(Path(tmp) / "nope.jsonl"),
                      "--mock"])
            self.assertEqual(rc, 2)
            ctor.assert_not_called()


if __name__ == "__main__":
    unittest.main()
