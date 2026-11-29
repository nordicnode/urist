"""Offline tests for the R2-8 perf benchmark (no game needed).

These are smoke/correctness tests for the benchmark itself: the
synthetic-state generator produces the requested dwarf count, the
benchmark runs and returns numbers at each count, and malformed
input fails loudly. Perf numbers are measurements, not pass/fail
assertions — no test asserts a tick-time threshold.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.perf import (  # noqa: E402
    DEFAULT_COUNTS,
    deep_size,
    format_report,
    measure_tick,
    run_benchmark,
    synthetic_state,
)
from dfagent_harness.planner import decide  # noqa: E402


def test_synthetic_state_exact_dwarf_count():
    for n in (0, 1, 7, 50, 100, 200):
        state = synthetic_state(n)
        citizens = state["units"]["citizens"]
        assert len(citizens) == n
        assert state["units"]["citizen_count"] == n
        assert state["status"]["population"]["citizens"] == n
        # Fresh ids, no two citizens share one.
        ids = [c["id"] for c in citizens]
        assert len(set(ids)) == n


def test_synthetic_state_clones_are_independent():
    a = synthetic_state(50)
    b = synthetic_state(50)
    a["units"]["citizens"][0]["name"] = "MUTATED"
    assert b["units"]["citizens"][0]["name"] != "MUTATED"
    # Building a second state does not mutate the first.
    a["stocks"]["drink_units"] = 999
    assert b["stocks"]["drink_units"] != 999


def test_synthetic_state_scales_jobs_and_workshops():
    state = synthetic_state(200)
    assert len(state["jobs"]["list"]) == int(200 * 0.8)
    subtypes = [b.get("subtype") for b in state["buildings"]["list"]
                if b.get("type") == "Workshop"]
    assert "Still" in subtypes
    assert "Carpenters" in subtypes
    assert len(subtypes) == 2 + 200 // 25


def test_synthetic_state_fires_the_brew_decision():
    # Drink is low, a Still is present, brewable plants and
    # barrels are stocked: decide must do real work (a brew
    # decision), not short-circuit on a healthy fort — otherwise
    # the benchmark would understate the rule cost.
    for n in (50, 100, 200):
        decisions = decide(synthetic_state(n))
        assert any(d.goal_key == "drink:brew" for d in decisions)


def test_synthetic_state_malformed_input():
    with pytest.raises(ValueError):
        synthetic_state(-1)
    with pytest.raises(TypeError):
        synthetic_state("50")
    with pytest.raises(TypeError):
        synthetic_state(50.0)
    with pytest.raises(TypeError):
        synthetic_state(True)
    with pytest.raises(TypeError):
        synthetic_state(50, base="not a dict")
    with pytest.raises(ValueError):
        synthetic_state(50, base={"units": {"citizens": []}})


def test_deep_size_grows_with_state_and_handles_cycles():
    small = synthetic_state(50)
    big = synthetic_state(200)
    assert deep_size(big) > deep_size(small)
    assert deep_size({}) < deep_size({"a": 1})
    cyclic: dict = {"a": 1}
    cyclic["self"] = cyclic
    assert deep_size(cyclic) > 0  # no infinite loop


def test_measure_tick_returns_numbers():
    result = measure_tick(synthetic_state(100), repeats=3)
    assert result["dwarves"] == 100
    assert result["decisions"] >= 1
    for stage in ("state_summary", "decide", "assemble", "tick"):
        stats = result["stages"][stage]
        assert stats["repeats"] == 3
        assert stats["mean_ms"] >= 0
        assert stats["median_ms"] >= 0
        assert stats["min_ms"] <= stats["median_ms"] <= stats["max_ms"]
    assert result["state_bytes"] > 0
    assert result["snapshot_bytes"] > 0
    assert result["snapshot_text_chars"] > 0
    assert result["snapshot_tokens"] > 0
    assert result["rss_peak_kib"] > 0


def test_measure_tick_malformed_input():
    with pytest.raises(TypeError):
        measure_tick("not a dict")
    with pytest.raises(TypeError):
        measure_tick(synthetic_state(50), repeats="3")
    with pytest.raises(ValueError):
        measure_tick(synthetic_state(50), repeats=0)


def test_run_benchmark_default_counts():
    benchmark = run_benchmark(repeats=2)
    assert [r["dwarves"] for r in benchmark["results"]] == list(
        DEFAULT_COUNTS)
    assert benchmark["repeats"] == 2
    assert benchmark["cpus"] >= 1
    assert "python" in benchmark
    # State size grows with dwarf count (the observe dump is held
    # in memory); the snapshot stays near-flat because it is an
    # index (exceptions + counts), not a dump of every dwarf.
    sizes = [r["state_bytes"] for r in benchmark["results"]]
    assert sizes[0] < sizes[1] < sizes[2]
    tokens = [r["snapshot_tokens"] for r in benchmark["results"]]
    assert tokens[2] < 2 * tokens[0]


def test_run_benchmark_malformed_input():
    with pytest.raises(ValueError):
        run_benchmark(counts=())
    with pytest.raises(TypeError):
        run_benchmark(counts=None)
    with pytest.raises(TypeError):
        run_benchmark(counts=(50, "100"))
    with pytest.raises(ValueError):
        run_benchmark(counts=(50, -1))
    with pytest.raises(ValueError):
        run_benchmark(repeats=0)


def test_format_report_renders_a_table():
    benchmark = run_benchmark(counts=(50, 100), repeats=2)
    report = format_report(benchmark)
    assert "50" in report and "100" in report
    assert "ms med" in report
    assert "Caveat" in report
    assert "live proof" in report
    with pytest.raises(TypeError):
        format_report("not a dict")
    with pytest.raises(ValueError):
        format_report({"results": []})


def test_bench_cli_smoke(tmp_path):
    # The CLI runs offline and writes JSON when asked.
    import json
    import subprocess

    out = tmp_path / "bench.json"
    proc = subprocess.run(
        [sys.executable, "scripts/bench_tick.py", "--counts", "50",
         "--repeats", "2", "--json", "--output", str(out)],
        cwd=Path(__file__).resolve().parent.parent,
        capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert [r["dwarves"] for r in data["results"]] == [50]
    assert json.loads(out.read_text())["results"][0]["dwarves"] == 50
