"""Offline replay for track/loop-detector-count-discrepancy.

Reproduces, from the VM's live-journal copy
(~/.config/df-agent-harness-scratch-s2/journal.db, last write
2026-12-04 16:21:48 UTC), what the loop detector saw in the VM era,
and shows what the post-move tight brew+craft loop does to the same
detector. No game, no daemon, no live state touched: the journal
copy is read read-only, the detector runs in-process, verdict rows
go to a temp SQLite file.

Faithfulness notes (planner.py, worktree at origin/main 93974bc):
- _feed_loop_detector (planner.py:7352) feeds ONE observation per
  EXECUTED decision: ok NULL rows (deferred/backoff, 209 in this
  copy) never reach the detector, and action='pause' returns early
  on its own branch without feeding. This replay feeds exactly the
  ok-NOT-NULL, non-pause decisions, in id order.
- A failed action keys on its failure cause (the decision's
  `result` column), a succeeding one on its rationale (`reason`).
- _handle_loop_verdict (planner.py:7545) logs a loop_detected row
  only when the verdict's severity EXCEEDS the highest severity
  already logged for (kind, goal_key) in the current daemon run;
  at severity >= 2 it notes an intervention (closing the goal's
  open episodes) and clears the logged entry. The replay mirrors
  that dedup, including note_intervention.
- A daemon restart is a fresh LoopDetector + fresh _loop_logged
  against the SAME journal file (the Journal class only INSERTs;
  no DELETE/rotation exists anywhere in src/).
"""
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, "/home/hatch/workspace/df-agent-harness-worktrees/"
                "loop-detector-count-discrepancy/src")
from dfagent_harness.loop_detector import LoopDetector  # noqa: E402

COPY = Path("/tmp/loop-count-journal-copy.db")
LIVE_CRAFT_REASON = (
    "CraftObject need deeply unmet (focus -82245); craftsdwarf's #22 "
    "idle, no craft queued \u2014 wood 85u on hand")
LIVE_BREW_REASON = "8 brewable plants and 22 empty barrels"


def load_decisions():
    conn = sqlite3.connect(f"file:{COPY}?mode=ro", uri=True)
    rows = conn.execute(
        "SELECT id, action, kwargs, reason, result, ok, tick, goal_key "
        "FROM decisions ORDER BY id ASC").fetchall()
    conn.close()
    return rows


def replay(rows, label):
    """Feed rows through a fresh detector; return (verdicts, rows_logged).

    verdicts: every verdict the detector returns.
    rows_logged: the loop_detected rows _handle_loop_verdict would write
    (mirrors planner.py:7545-7620 dedup + intervention).
    """
    det = LoopDetector()
    logged: dict[tuple[str, str], int] = {}
    verdicts = []
    logged_rows = []
    for (did, action, kwargs_json, reason, result, ok, tick, goal_key) in rows:
        if ok is None or action == "pause":
            continue
        kwargs = json.loads(kwargs_json) if kwargs_json else {}
        ok_b = bool(ok)
        feed_reason = result if (not ok_b and result and result.strip()) else reason
        v = det.observe(action, kwargs, feed_reason, ok=ok_b,
                        tick=tick, goal_key=goal_key)
        if v is None:
            continue
        verdicts.append((did, v))
        kind = v["kind"]
        sev = v["severity"]
        key = (kind, goal_key)
        if logged.get(key, 0) >= sev:
            continue
        logged[key] = sev
        logged_rows.append((did, kind, goal_key, v["count"], sev, v["ticks"]))
        if sev >= 2 and goal_key:
            det.note_intervention(goal_key)
            logged.pop(key, None)
    print(f"[{label}] fed={sum(1 for r in rows if r[5] is not None and r[1] != 'pause')} "
          f"verdicts={len(verdicts)} logged_rows={len(logged_rows)}")
    return verdicts, logged_rows


def main():
    rows = load_decisions()
    print(f"decisions in VM copy: {len(rows)}")

    # --- Part 1: the whole VM-era stream, one detector (most permissive:
    # no restart segmentation, so any streak that could ever form, forms).
    verdicts, logged_rows = replay(rows, "VM-era unsegmented")
    by_goal: dict[str, int] = {}
    for _, kind, goal, count, sev, ticks in logged_rows:
        by_goal[goal] = by_goal.get(goal, 0) + 1
    print("logged rows by goal:", by_goal)
    craft_v = [v for _, v in verdicts if v["goal_key"] == "needs:craft"]
    print("needs:craft verdicts in VM-era stream:", len(craft_v))
    for did, kind, goal, count, sev, ticks in logged_rows:
        print(f"  row~decision {did}: {kind} goal={goal} count={count} "
              f"severity={sev} ticks={ticks}")

    # --- Part 2: the actual journal rows, for comparison.
    conn = sqlite3.connect(f"file:{COPY}?mode=ro", uri=True)
    actual = conn.execute(
        "SELECT id, tick, detail FROM daemon_events "
        "WHERE kind='loop_detected' ORDER BY id").fetchall()
    conn.close()
    print(f"actual loop_detected rows in VM copy: {len(actual)}")
    for rid, tick, detail in actual:
        print(f"  id {rid} tick {tick}: {detail[:110]}")

    # --- Part 3: the post-move tight loop (live decisions 1435-1442
    # shape: brew + craft paired every tick), then a daemon restart
    # mid-loop, against ONE append-only journal list.
    journal: list[tuple[str, str, int, int]] = []  # (kind, goal, count, sev)
    logged: dict[tuple[str, str], int] = {}

    def run_segment(det, pairs, label):
        n = 0
        for i in range(pairs):
            tick = 53337 + i * 1200
            for action, kwargs, reason, goal in (
                    ("queue_job", {"building_id": 1, "job": "brew", "count": 2},
                     LIVE_BREW_REASON, "drink:brew"),
                    ("queue_job", {"building_id": 22, "job": "make_craft",
                                  "count": 1},
                     LIVE_CRAFT_REASON, "needs:craft")):
                v = det.observe(action, kwargs, reason, ok=True,
                                tick=tick, goal_key=goal)
                if v is None:
                    continue
                n += 1
                key = (v["kind"], goal)
                if logged.get(key, 0) >= v["severity"]:
                    continue
                logged[key] = v["severity"]
                journal.append((v["kind"], goal, v["count"], v["severity"]))
                if v["severity"] >= 2 and goal:
                    det.note_intervention(goal)
                    logged.pop(key, None)
        print(f"[{label}] verdicts={n} journal_rows_now={len(journal)}")
        return det

    det = LoopDetector()
    det = run_segment(det, 4, "tight loop, 4 ticks (live 1435-1442 shape)")
    before = len(journal)
    det = LoopDetector()  # daemon restart: detector + _loop_logged reset
    logged = {}
    det = run_segment(det, 4, "after RESTART, 4 more ticks (same journal)")
    print(f"rows before restart: {before}, rows after restart: {len(journal)} "
          f"(append-only: nothing removed, +{len(journal) - before} new)")
    craft_rows = [r for r in journal if r[1] == "needs:craft"]
    print(f"needs:craft rows from 8 ticks of paired looping: {len(craft_rows)}")
    for r in journal:
        print(f"  {r[0]} goal={r[1]} count={r[2]} severity={r[3]}")


if __name__ == "__main__":
    main()
