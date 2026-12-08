#!/usr/bin/env python3
"""RA-2 live proof on VM scratch only (:132 / RPC 5031 / HTTP 8807).

--phase before (unmodified main): baseline attention texts, clock
advance past the 300-tick "just arrived" age, and the year-wrap
leg: a live-observed arrival record re-dated to late December,
read in January of the next year (age 3,200 ticks, past the
1,200-tick window) through build_attention.
--phase after (fixed code): same legs with assertions, plus a
daemon restart leg: the journal seed must stop baseline arrivals
re-firing (events.jsonl new_arrival count unchanged, game paused)
and no baseline item may say "just arrived".
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent.parent
MAIN = WORKTREE.parent.parent / "df-agent-harness"
SCRATCH = WORKTREE / "scratch" / "ra2-just-arrived-baselines"
STATE = SCRATCH / "state"
PY = MAIN / ".venv" / "bin" / "python"
BASE = "http://127.0.0.1:8807"
sys.path.insert(0, str(WORKTREE / "src"))


def req(method, path, body=None):
    token = (STATE / "token").read_text().strip()
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=120) as resp:
        return json.loads(resp.read())


def arrivals(items):
    return [i for i in items if i.get("kind") == "new_arrival"]


def journal_arrivals():
    out = []
    for line in (STATE / "events.jsonl").read_text().splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(e, dict) and e.get("type") == "new_arrival":
            out.append(e)
    return out


def yearwrap_leg():
    """Live arrival record, re-dated across the year boundary."""
    from dfagent_harness import attention as at

    class Det:
        def __init__(self, recs):
            self._r = recs

        @property
        def arrivals(self):
            return list(self._r)

    live = journal_arrivals()[0]
    data = dict(live["data"])
    data["at_baseline"] = False
    year = live.get("year") or 125
    legs = {}
    # (label, arrival_tick, arrival_year, now_tick, now_year)
    for label, atick, ayear, ntick, nyear in [
            ("stale_across_year", 402000, year, 2000, year + 1),
            ("fresh_across_year", 403000, year, 100, year + 1),
            ("dated_across_year", 402600, year, 400, year + 1),
            ("future_rewind", 200000, year, 100000, year)]:
        rec = {"tick": atick, "year": ayear, "data": dict(data),
               "at_baseline": False}
        state = {"status": {"year_tick": ntick, "year": nyear},
                 "units": {"citizens": [
                     {"id": 1, "pos": [97, 97, 175]},
                     {"id": 2, "pos": [96, 96, 175]}],
                     "hostiles": []}}
        items = arrivals(at.build_attention(state, Det([rec]),
                                            surface_z=175))
        legs[label] = {
            "age_ticks": (nyear - ayear) * 403200 + ntick - atick,
            "items": [i["text"] for i in items]}
    return {"live_unit": data.get("unit_id"),
            "live_race": data.get("race"), "legs": legs}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["before", "after"],
                    required=True)
    args = ap.parse_args()
    os.environ["NO_PROXY"] = "localhost,127.0.0.1"
    os.environ["no_proxy"] = "localhost,127.0.0.1"
    result = {"phase": args.phase}

    # Baseline attention (poll until the poller has collected).
    items = []
    for _ in range(60):
        try:
            items = req("GET", "/v1/attention").get("attention") or []
        except Exception:
            items = []
        if arrivals(items):
            break
        time.sleep(2)
    base = arrivals(items)
    result["baseline"] = {
        "count": len(base),
        "at_baseline": sum(1 for i in base if i.get("at_baseline")),
        "just_arrived": [i["text"] for i in base
                         if "just arrived" in i["text"]],
        "texts": [i["text"] for i in base[:4]],
        "journal_new_arrival": len(journal_arrivals()),
    }
    print("baseline:", json.dumps(result["baseline"]), flush=True)

    if args.phase == "before":
        adv = req("POST", "/v1/control/advance-clock",
                  {"sleep_s": 8.0})
        items = req("GET", "/v1/attention").get("attention") or []
        after = arrivals(items)
        result["advance"] = {
            "tick_before": adv.get("tick_before"),
            "tick_after": adv.get("tick_after"),
            "advanced": adv.get("advanced"),
            "baseline_just_arrived": [
                i["text"] for i in after
                if i.get("at_baseline")
                and "just arrived" in i["text"]],
            "texts": [i["text"] for i in after[:4]],
        }
        print("advance:", json.dumps(result["advance"]), flush=True)

    result["yearwrap"] = yearwrap_leg()
    print("yearwrap:", json.dumps(result["yearwrap"]), flush=True)

    if args.phase == "after":
        # Daemon restart leg (game stays paused throughout).
        before_n = len(journal_arrivals())
        pid = int((STATE / "daemon.pid").read_text().strip())
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
        assert b"dfh" in cmdline, cmdline
        os.kill(pid, signal.SIGTERM)
        for _ in range(60):
            if not Path(f"/proc/{pid}").exists():
                break
            time.sleep(0.5)
        start = subprocess.run(
            [str(PY), str(WORKTREE / "scripts" / "dfh.py"), "start",
             "--port", "8807", "--df-port", "5031",
             "--display", ":132", "--state-dir", str(STATE)],
            capture_output=True, text=True, timeout=300)
        print("dfh start rc", start.returncode,
              start.stdout.strip(), start.stderr.strip(),
              flush=True)
        if start.returncode != 0:
            # dfh's own health wait can lose to a slow daemon
            # start; the daemon may still come up healthy.
            for _ in range(60):
                try:
                    req("GET", "/v1/attention")
                    break
                except Exception:
                    time.sleep(2)
            else:
                raise RuntimeError("daemon never came up")
        new_pid = int((STATE / "daemon.pid").read_text().strip())
        items = []
        for _ in range(60):
            try:
                items = req("GET", "/v1/attention").get("attention") or []
                break
            except Exception:
                time.sleep(2)
        time.sleep(15)  # let the fresh poller baseline + diff
        items = req("GET", "/v1/attention").get("attention") or []
        after = arrivals(items)
        result["restart"] = {
            "old_pid": pid, "new_pid": new_pid,
            "journal_before": before_n,
            "journal_after": len(journal_arrivals()),
            "attention_arrivals": len(after),
            "baseline_just_arrived": [
                i["text"] for i in after
                if i.get("at_baseline")
                and "just arrived" in i["text"]],
            "texts": [i["text"] for i in after[:4]],
        }
        print("restart:", json.dumps(result["restart"]), flush=True)
        # Re-record stack with the new daemon pid.
        stack = json.loads((SCRATCH / "stack.json").read_text())
        subprocess.run(
            [str(PY), str(WORKTREE / "scripts"
                          / "teardown_scratch.py"), "record",
             "--track", "ra2-just-arrived-baselines",
             "--df-dir", str(SCRATCH / "df"),
             "--state-dir", str(STATE), "--display", ":132",
             "--http-port", "8807", "--df-port", "5031",
             "--df-pid", str(stack["pids"]["df"]),
             "--xvfb-pid", str(stack["pids"]["xvfb"]),
             "--daemon-pid", str(new_pid),
             "--out", str(SCRATCH / "stack.json")],
            check=True, capture_output=True, text=True)

        legs = result["yearwrap"]["legs"]
        assert legs["stale_across_year"]["items"] == [], legs
        assert legs["future_rewind"]["items"] == [], legs
        assert "just arrived" in \
            legs["fresh_across_year"]["items"][0], legs
        assert "arrived on" in \
            legs["dated_across_year"]["items"][0], legs
        assert result["restart"]["journal_after"] == before_n
        assert not result["restart"]["baseline_just_arrived"]
        assert not result["baseline"]["just_arrived"] or all(
            not i.get("at_baseline") for i in base)
        print("DEMO-OK", flush=True)

    (SCRATCH / f"demo-{args.phase}.json").write_text(
        json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
