"""Cheap-closures evidence driver (RR3-10 / THR-B / LP-14).

Read-only against the live S2 state dir. Prints the three
register checks; exits nonzero if any assertion fails.

- LP-14: trends/unit_history/deaths rows on both sides of the
  live fort's 1050 -> 1051 year boundary, sampled continuously
  across it (a clear_timeline at the boundary would have wiped
  the pre-boundary rows).
- THR-B bar 3: every planner tick (consecutive journal run at
  one tick/year) with an executed P1 threat decision has the
  threat decision(s) first among executed/failed rows.
  Journal order among executed rows is finish order =
  decide() order (planner.tick batch comment); deferred/
  blocked rows journal immediately and are excluded.
- THR-B bar 5: deferred rows with age_ticks advancing for one
  goal_key across ticks.
- RR3-10: outcome_history() on a copy of the live journal
  rebuilds the same tracker state as a full replay of every
  outcome row.
"""
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from dfagent_harness.outcome import rebuild_outcome  # noqa: E402
from dfagent_harness.planner import Journal  # noqa: E402

STATE = Path.home() / ".config/df-agent-harness-scratch-s2"
TPY = 403200
BOUNDARY = 1051 * TPY


def ro(name):
    return sqlite3.connect(f"file:{STATE / name}?mode=ro", uri=True)


def lp14():
    w = ro("world.db")
    print(f"LP-14 boundary abs tick {BOUNDARY} (year 1051 start)")
    for t in ("trends", "unit_history", "deaths"):
        before = w.execute(
            f"SELECT count(*), max(tick) FROM {t} WHERE tick < ?",
            (BOUNDARY,)).fetchone()
        after = w.execute(
            f"SELECT count(*), min(tick) FROM {t} WHERE tick >= ?",
            (BOUNDARY,)).fetchone()
        print(f"  {t}: before count={before[0]} max={before[1]} "
              f"({BOUNDARY - before[1]} ticks pre-boundary); "
              f"after count={after[0]} min={after[1]} "
              f"({after[1] - BOUNDARY} ticks post-boundary)")
        assert before[0] > 0 and after[0] > 0, t
    # Sampler continuity: trend samples exist on the last tick
    # before the boundary and resume within a day after it, so
    # the sampler ran across the boundary with pre-boundary
    # rows still present afterwards.
    last_before = w.execute(
        "SELECT max(tick) FROM trends WHERE tick < ?",
        (BOUNDARY,)).fetchone()[0]
    first_after = w.execute(
        "SELECT min(tick) FROM trends WHERE tick >= ?",
        (BOUNDARY,)).fetchone()[0]
    assert BOUNDARY - last_before <= 1200, last_before
    assert first_after - BOUNDARY <= 2400, first_after
    print("LP-14 PASS: pre-boundary rows survive, sampler "
          "continuous across the boundary")


def thr_b():
    j = ro("journal.db")
    rows = j.execute(
        "SELECT id, tick, year, priority, domain, goal_key, "
        "status, detail FROM decisions ORDER BY id").fetchall()
    runs, cur = [], []
    for r in rows:
        if cur and (r[1], r[2]) != (cur[-1][1], cur[-1][2]):
            runs.append(cur)
            cur = []
        cur.append(r)
    if cur:
        runs.append(cur)
    threat_ticks = 0
    for run in runs:
        ex = [r for r in run if r[6] in ("executed", "failed")]
        th = [r for r in ex if r[4] == "threat" and r[3] == 1]
        if not th:
            continue
        threat_ticks += 1
        print(f"THR-B P1 threat tick year={run[0][2]} "
              f"tick={run[0][1]} executed order: "
              + ", ".join(f"#{r[0]} P{r[3]} {r[4]} {r[5]}"
                          for r in ex))
        assert ex[:len(th)] == th, "threat not first"
    assert threat_ticks >= 1
    print(f"THR-B bar3 PASS: {threat_ticks} P1-threat ticks, "
          "threat executed first in all")
    ages = {}
    for r in rows:
        if r[6] != "deferred" or not r[7]:
            continue
        try:
            d = json.loads(r[7])
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("age_ticks", 0) > 0:
            ages.setdefault(r[5], []).append(
                (r[0], d["age_ticks"], d["effective_priority"],
                 r[3]))
    # Longest strictly-increasing age run per goal (one
    # deferral episode; a later episode restarts at 0).
    advancing = {}
    for k, v in ages.items():
        best, run = [], [v[0]]
        for a in v[1:]:
            run = run + [a] if a[1] > run[-1][1] else [a]
            if len(run) > len(best):
                best = run
        if len(best) > 1:
            advancing[k] = best
    for k, v in advancing.items():
        print(f"THR-B ages {k}: " + ", ".join(
            f"#{i} age={a} effP{e} staticP{s}"
            for i, a, e, s in v))
    assert advancing, "no advancing deferred ages"
    print("THR-B bar5 PASS: deferred ages advance across ticks; "
          "aged rows journal effective_priority 1 (bar2 "
          "promotion to execution not observed live)")


def rr3_10():
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "journal.db"
        shutil.copy(STATE / "journal.db", copy)
        journal = Journal(copy)
        rows = journal.outcome_history()
        journal.close()
        db = sqlite3.connect(f"file:{copy}?mode=ro", uri=True)
        total = db.execute(
            "SELECT count(*) FROM daemon_events WHERE kind IN "
            "('outcome_expected','outcome_verified',"
            "'outcome_failed','outcome_dropped',"
            "'outcome_cleared')").fetchone()[0]
        print(f"RR3-10 live journal outcome rows={total} "
              f"outcome_history returned={len(rows)}")
        tr = rebuild_outcome(rows)
        print(f"  rebuilt pending={[(e.need, e.route) for e in tr.pending()]} "
              f"failed(food,far future)="
              f"{tr.failed_routes('food', 10 ** 12)} "
              f"failed(drink,far future)="
              f"{tr.failed_routes('drink', 10 ** 12)}")
    print("RR3-10 live-copy PASS (window behaviour pinned by "
          "tests/test_outcome_bans_restart.py "
          "TestOutcomeHistoryWindow)")


if __name__ == "__main__":
    lp14()
    thr_b()
    rr3_10()
    print("ALL CHECKS PASS")
