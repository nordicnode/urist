#!/usr/bin/env python3
"""Benchmark the harness tick at scale (R2-8), offline.

    python scripts/bench_tick.py [--counts 50,100,200] [--repeats 5]
                                 [--json] [--output path]

Builds synthetic observe states with the requested dwarf counts
(by cloning the real phase-1 observe fixture) and measures the
pure per-tick pipeline (state_summary + decide + assemble) at each
count. Prints a plain-text table, or the raw results as JSON with
--json (optionally written to --output). No game, no RPC, no
daemon: everything runs offline. Exits 0 on success, 2 on a bad
argument (argparse) or a malformed benchmark input.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Allow running from the repo root without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.perf import (  # noqa: E402
    DEFAULT_COUNTS,
    format_report,
    run_benchmark,
)


def _parse_counts(text: str) -> tuple[int, ...]:
    try:
        counts = tuple(int(part) for part in text.split(",")
                       if part.strip())
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"counts must be comma-separated ints, got {text!r}")
    if not counts:
        raise argparse.ArgumentTypeError("counts must be non-empty")
    if any(count < 0 for count in counts):
        raise argparse.ArgumentTypeError("counts must be >= 0")
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark the harness tick at scale (offline).")
    parser.add_argument(
        "--counts", type=_parse_counts,
        default=DEFAULT_COUNTS,
        help="comma-separated dwarf counts "
             f"(default: {','.join(map(str, DEFAULT_COUNTS))})")
    parser.add_argument(
        "--repeats", type=int, default=5,
        help="timed repeats per stage (default: 5)")
    parser.add_argument(
        "--json", action="store_true",
        help="print the raw benchmark results as JSON")
    parser.add_argument(
        "--output", type=Path, default=None,
        help="also write the raw results as JSON to this path")
    args = parser.parse_args(argv)
    if args.repeats < 1:
        parser.error("--repeats must be >= 1")
    benchmark = run_benchmark(counts=args.counts,
                              repeats=args.repeats)
    if args.output is not None:
        args.output.write_text(json.dumps(benchmark, indent=2))
    if args.json:
        print(json.dumps(benchmark, indent=2))
    else:
        print(format_report(benchmark), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
