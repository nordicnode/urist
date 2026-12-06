"""Step 1 re-measurement for m1-clock-advance-overshoot.

Drives the REAL M1Driver._advance_clock (current main code, no fix)
against the scratch fort: 10 consecutive advances of the M1 window
(150 ticks) from a fresh driver (initial _tick_rate 400.0, exactly
as a real M1 run starts), and records target vs actually-advanced
for each window, with the sleep/unpaused span and the recalibrated
rate the driver believed.

The game is paused between advances, so the tick cannot move except
through the advance itself; each advance's server tick_before must
equal the previous advance's tick_after (chained), which the script
asserts and reports.

Usage (on Mikey's machine, scratch daemon up on 8788):
    /home/mikey/urist/.venv/bin/python \
        proof/m1-clock-advance-overshoot/measure.py \
        [--windows N] [--window TICKS] [--out PATH]

Writes one JSON record per advance to --out (default
/tmp/m1-clock-measure.jsonl) and prints a table + summary.
"""
import argparse
import importlib.util
import json
import sys
import types
from pathlib import Path

WT = Path(__file__).resolve().parent.parent.parent
DAEMON_URL = "http://127.0.0.1:8788"
STATE_DIR = "/tmp/m1-clock-state"
DEFAULT_WINDOW = 150


def load_driver_module():
    spec = importlib.util.spec_from_file_location(
        "m1_driver", WT / "scripts" / "m1_driver.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--windows", type=int, default=10)
    ap.add_argument("--window", type=int, default=DEFAULT_WINDOW)
    ap.add_argument("--out", default="/tmp/m1-clock-measure.jsonl")
    ap.add_argument("--driver-log",
                    default="/tmp/m1-clock-driver.jsonl")
    args = ap.parse_args()
    # Fresh driver log: _advance_clock appends, and the script
    # reads the LAST clock_advance record after each window.
    Path(args.driver_log).unlink(missing_ok=True)

    mod = load_driver_module()
    ns = types.SimpleNamespace(
        mock=True, scripted=False, provider="freepi",
        model=getattr(mod, "DEFAULT_MODEL", "deepseek-v4.1-flash-1017"),
        daemon_url=DAEMON_URL, state_dir=STATE_DIR,
        token_path=None, out=args.driver_log, days=1,
        window=args.window, max_ticks=None, noop=False)
    driver = mod.M1Driver(ns)

    paused = driver.daemon.get("/v1/pause", timeout=15).get("paused")
    print(f"paused before measurement: {paused}")
    if paused is not True:
        print("REFUSING: game not paused at measurement start")
        return 2

    snap = driver.daemon.snapshot(fresh=True)
    current = snap.get("tick")
    print(f"start tick (fresh snapshot): {current} "
          f"date={snap.get('date')}")
    if not isinstance(current, int):
        print(f"REFUSING: no integer start tick: {current!r}")
        return 2

    out_path = Path(args.out)
    driver_log = Path(args.driver_log)
    rows = []
    with open(out_path, "w") as fh:
        for i in range(1, args.windows + 1):
            target = current + args.window
            rate_before = driver._tick_rate
            reached = driver._advance_clock(target, current)
            # _advance_clock logs the record; recover the server
            # numbers from the last clock_advance line it wrote.
            rec = None
            for line in reversed(
                    driver_log.read_text().splitlines()):
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("kind") == "clock_advance":
                    break
                rec = None
            if rec is None:
                print(f"window {i}: NO clock_advance record")
                return 1
            advanced = rec["tick_after"] - rec["tick_before"]
            chained = rec["tick_before"] == current
            row = {
                "window": i, "target_ticks": args.window,
                "tick_before": rec["tick_before"],
                "tick_after": rec["tick_after"],
                "advanced": advanced,
                "overshoot_ticks": advanced - args.window,
                "overshoot_pct": round(
                    100.0 * (advanced - args.window)
                    / args.window, 1),
                "sleep_s": rec["sleep_s"],
                "unpaused_s": rec["unpaused_s"],
                "rate_before": round(rate_before, 1),
                "rate_after": rec["rate"],
                "slices": rec.get("slices"),
                "stuck": rec.get("stuck"),
                "chained": chained,
                "reached": reached,
            }
            rows.append(row)
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            print(f"window {i:2d}: target {args.window:4d} "
                  f"advanced {advanced:4d} "
                  f"({row['overshoot_pct']:+.1f}%) "
                  f"sleep {rec['sleep_s']:.3f}s "
                  f"unpaused {rec['unpaused_s']:.3f}s "
                  f"rate {rate_before:.1f}->{rec['rate']:.1f}/s "
                  f"slices={rec.get('slices')} "
                  f"chained={chained}")
            current = reached

    total_target = args.windows * args.window
    total_advanced = sum(r["advanced"] for r in rows)
    worst = max(rows, key=lambda r: r["overshoot_pct"])
    print(f"TOTAL: target {total_target} advanced {total_advanced} "
          f"({100.0 * (total_advanced - total_target) / total_target:+.1f}%)")
    print(f"WORST window: #{worst['window']} "
          f"{worst['overshoot_pct']:+.1f}% "
          f"({worst['advanced']} vs {args.window})")
    print(f"ALL CHAINED: {all(r['chained'] for r in rows)}")
    paused = driver.daemon.get("/v1/pause", timeout=15).get("paused")
    print(f"paused after measurement: {paused}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
