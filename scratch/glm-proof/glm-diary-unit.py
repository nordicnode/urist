#!/usr/bin/env python3
"""glm-diary-unit.py — in-process proof for the diary bound + lock.

The live diary test (glm-stop-diary.py phase C) shows the real
writer path end to end, but a real model call is usually fast, so
it cannot show the 120s bound firing. These tests exercise the
bound mechanism itself on the real code, without the network:

  B1 bound: _write_diary_entry with a writer that sleeps 30s and
     an instance timeout of 5s raises TimeoutError at ~5s (the
     production class timeout is asserted to be 120.0s); a fast
     writer returns normally.
  B2 lock: concurrent _store_entry calls for distinct dates all
     land intact (no lost/clobbered entries); concurrent same-date
     stores leave exactly one well-formed entry.
  B3 late-write: a slow "day N" store racing a "day N+1" store
     leaves both entries intact (the orphaned-thread scenario at
     the store level).

Usage:
    /home/mikey/urist/.venv/bin/python glm-diary-unit.py \
        --repo /home/mikey/urist-worktrees/glm-tier1-tier2-scratch-proof \
        --out .../scratch/glm-proof/proof-diary-unit
"""
import argparse
import json
import sys
import threading
import time
from pathlib import Path

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    repo = Path(args.repo)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(repo / "src"))

    from dfagent_harness.daemon import Daemon
    from dfagent_harness import diary
    import dfagent_harness.freeinference as fi

    results = {}
    log_lines = []

    def log(msg):
        print(msg, flush=True)
        log_lines.append(msg)

    # ---- production timeout value
    results["production_timeout_s"] = Daemon._DIARY_WRITE_TIMEOUT_S
    log(f"B0: Daemon._DIARY_WRITE_TIMEOUT_S = "
        f"{Daemon._DIARY_WRITE_TIMEOUT_S}")
    assert Daemon._DIARY_WRITE_TIMEOUT_S == 120.0

    # ---- B1: bound fires on a slow writer
    daemon = object.__new__(Daemon)
    tmp = out_dir / "state"
    tmp.mkdir(parents=True, exist_ok=True)
    daemon.state_dir = str(tmp)
    daemon._DIARY_WRITE_TIMEOUT_S = 5.0

    orig_write = diary.write_ai_entry
    orig_client = fi.FreeInferenceClient

    class DummyClient:
        def __init__(self, *a, **k):
            pass

    fi.FreeInferenceClient = DummyClient

    def slow_writer(client, feed, state_dir):
        time.sleep(30)
        return Path(state_dir) / "diary.md"

    diary.write_ai_entry = slow_writer
    t0 = time.time()
    try:
        daemon._write_diary_entry({"date": "2026-12-05"})
        results["B1_slow"] = {"raised": None,
                              "elapsed_s": round(time.time() - t0, 2)}
        log("B1: FAIL — slow writer did NOT raise")
    except TimeoutError as exc:
        el = time.time() - t0
        results["B1_slow"] = {"raised": "TimeoutError", "message": str(exc),
                              "elapsed_s": round(el, 2)}
        log(f"B1: slow writer raised TimeoutError after {el:.2f}s "
            "(bound 5.0s)")
    finally:
        diary.write_ai_entry = orig_write
        fi.FreeInferenceClient = orig_client

    def fast_writer(client, feed, state_dir):
        return Path(state_dir) / "diary.md"

    diary.write_ai_entry = fast_writer
    fi.FreeInferenceClient = DummyClient
    t0 = time.time()
    try:
        daemon._write_diary_entry({"date": "2026-12-05"})
        results["B1_fast"] = {"raised": None,
                              "elapsed_s": round(time.time() - t0, 2)}
        log(f"B1: fast writer returned ok in {time.time() - t0:.2f}s")
    except Exception as exc:  # noqa: BLE001
        results["B1_fast"] = {"raised": type(exc).__name__,
                              "message": str(exc)}
        log(f"B1: FAIL — fast writer raised {exc}")
    finally:
        diary.write_ai_entry = orig_write
        fi.FreeInferenceClient = orig_client

    # ---- B2: concurrent stores serialize
    store_dir = out_dir / "store"
    store_dir.mkdir(parents=True, exist_ok=True)
    errors = []

    def store_one(date, body):
        try:
            diary._store_entry(
                store_dir,
                {"date": date, "date_words": date,
                 "fort_name": "Testfort"},
                body)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{date}: {exc}")

    threads = []
    dates = [f"2026-12-{10 + i:02d}" for i in range(8)]
    for d in dates:
        t = threading.Thread(target=store_one,
                             args=(d, f"entry body for {d}"))
        threads.append(t)
    # Same-date race: two bodies for one date.
    t = threading.Thread(target=store_one,
                         args=("2026-12-20", "same-date body A"))
    threads.append(t)
    t = threading.Thread(target=store_one,
                         args=("2026-12-20", "same-date body B"))
    threads.append(t)
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    md = (store_dir / "diary.md").read_text()
    missing = [d for d in dates if d not in md]
    bodies = [f"entry body for {d}" in md for d in dates]
    # NOTE: the heading embeds the date TWICE ("## {date} — {date_words}"
    # with date_words == date here), so a raw substring count reads 2
    # for one heading — count heading LINES, not occurrences.
    same_date_count = sum(
        1 for line in md.splitlines()
        if line.startswith("## 2026-12-20 "))
    results["B2_lock"] = {
        "errors": errors,
        "dates_missing": missing,
        "bodies_intact": bodies,
        "same_date_heading_count": same_date_count,
        "same_date_has_A_or_B": ("same-date body A" in md)
        or ("same-date body B" in md),
    }
    log(f"B2: missing={missing} bodies_intact={all(bodies)} "
        f"same-date headings={same_date_count} "
        f"errors={errors}")

    # ---- B3: late write for day N vs on-time write for day N+1
    store2 = out_dir / "store2"
    store2.mkdir(parents=True, exist_ok=True)
    diary._store_entry(
        store2,
        {"date": "2026-12-25", "date_words": "2026-12-25",
         "fort_name": "Testfort"},
        "GAP marker for day 25")

    def slow_store():
        # Simulate the orphaned writer: hold the lock path slowly by
        # storing day 25's real entry after day 26 already landed.
        time.sleep(2)
        diary._store_entry(
            store2,
            {"date": "2026-12-25", "date_words": "2026-12-25",
             "fort_name": "Testfort"},
            "REAL entry for day 25 (late)")

    t = threading.Thread(target=slow_store)
    t.start()
    diary._store_entry(
        store2,
        {"date": "2026-12-26", "date_words": "2026-12-26",
         "fort_name": "Testfort"},
        "entry for day 26")
    t.join(timeout=60)
    md2 = (store2 / "diary.md").read_text()
    results["B3_late_write"] = {
        "day25_has_real": "REAL entry for day 25 (late)" in md2,
        "day25_marker_replaced": "GAP marker for day 25" not in md2,
        "day26_intact": "entry for day 26" in md2,
    }
    log(f"B3: {results['B3_late_write']}")

    (out_dir / "proof.json").write_text(
        json.dumps(results, indent=2, default=str))
    (out_dir / "proof.log").write_text("\n".join(log_lines) + "\n")
    log(f"diary-unit: proof written to {out_dir / 'proof.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
