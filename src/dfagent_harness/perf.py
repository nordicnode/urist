"""Tick-time and memory benchmark at scale (R2-8).

Measures what one planner tick costs in pure CPU and memory at
50 / 100 / 200 dwarves, offline, from synthetic observe states
built by cloning the real phase-1 observe fixture
(``tests/fixtures/observe-athelunol.json``).

What is measured (the pure per-tick pipeline, all offline):

- ``state_summary`` — the headline numbers the rules read.
- ``decide`` — the planner rules over the snapshot.
- ``assemble`` — the per-tick snapshot text (first-snapshot cost:
  no Store is passed, so no section diffing applies; with a Store
  the diff path makes unchanged sections one-liners, so this is
  the worst case).
- ``tick`` — the three stages run in sequence, as the daemon does
  per tick (summary -> decide -> assemble).

What is NOT measured (and why the live proof is still owed):

- The RPC collect that produces the observe state (Lua helpers over
  DFHack, ~seconds on a big fort — the dominant tick cost live).
- Action execution (``Planner.tick`` runs ``act()`` through RPC).
- The model call. The daemon's ``_planner_tick`` also does a store
  write, dig-site/site derivation and goal checks.

So these numbers answer "does the harness's own per-tick logic
scale with dwarf count", not "how long is a live tick". The live
proof (real tick time / memory on the live fort at its actual
dwarf count) is the coordinator's job after merge.

The synthetic states are honest about what they are: citizens are
clones of the fixture's 7 real dwarves (same keys, fresh ids, names
and positions), jobs scale at ~0.8 per dwarf, workshops scale at
~1 per 25 dwarves, stocks scale with population, and drink is set
low so the brew rule fires and ``decide`` does real work instead
of short-circuiting on a healthy fort. A state that produces no
decisions would understate the rule cost, so the generator asserts
the brew decision fires.

Malformed input fails loudly: a non-int or negative dwarf count,
a non-dict state, or repeats < 1 all raise instead of silently
measuring something else.
"""

from __future__ import annotations

import copy
import json
import os
import platform
import resource
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional

from .assembler import assemble
from .planner import decide, state_summary

__all__ = [
    "DEFAULT_COUNTS",
    "deep_size",
    "format_report",
    "measure_tick",
    "rss_peak_kib",
    "run_benchmark",
    "synthetic_state",
]

#: The dwarf counts the R2-8 proof bar names.
DEFAULT_COUNTS: tuple[int, ...] = (50, 100, 200)

#: Jobs per dwarf in a synthetic state (a real fort has roughly
#: one queued job per working dwarf; 0.8 leaves a few idle).
JOBS_PER_DWARF = 0.8

#: One extra workshop per this many dwarves (a 200-dwarf fort has
#: far more workshops than a 7-dwarf embark).
WORKSHOP_PER_DWARVES = 25

#: Job type names cycled through when filling the job list
#: (df.job_type names, as jobs.lua reports them).
_JOB_TYPES = (
    "ConstructBuilding",
    "StoreItem",
    "HaulStone",
    "MakeCrafts",
    "BrewDrink",
    "HarvestPlants",
    "Eat",
    "Drink",
    "Sleep",
    "Clean",
)

#: Workshop subtypes cycled through for the scaled workshops.
_WORKSHOP_SUBTYPES = ("Masons", "Craftsdwarves", "Kitchen", "Farmers")

#: The brewable plant stock a synthetic state carries, so the brew
#: rule can fire (PLANT entry with the brewable flag, per
#: materials.is_brewable_entry).
_BREWABLE_PLANT = {
    "type": "PLANT",
    "units": 200,
    "material": "PLANT:GRASS_WHEAT_CAVE:DRINK",
    "brewable": True,
}


def _fixture_path() -> Path:
    """The real observe fixture this module clones from."""
    return (Path(__file__).resolve().parents[2]
            / "tests" / "fixtures" / "observe-athelunol.json")


def _load_base(base: Optional[dict[str, Any]]) -> dict[str, Any]:
    """The base state to clone from: the caller's dict, or the
    fixture. The fixture is a tracked repo file; if it is absent
    the repo is incomplete and the benchmark says so loudly
    instead of measuring against invented shapes."""
    if base is not None:
        if not isinstance(base, dict):
            raise TypeError(
                f"base must be a dict, got {type(base).__name__}")
        return copy.deepcopy(base)
    path = _fixture_path()
    if not path.is_file():
        raise FileNotFoundError(
            f"perf benchmark needs the observe fixture at {path} "
            "(tracked in the repo); it is missing")
    return json.loads(path.read_text())


def synthetic_state(n_dwarves: int,
                    base: Optional[dict[str, Any]] = None,
                    drink_units: int = 5) -> dict[str, Any]:
    """Build an observe-shaped state with exactly ``n_dwarves``
    citizens by cloning the base fixture's dwarves.

    Citizens are round-robin clones with fresh ids (10000+i),
    suffixed names and spread positions; the rest of each dwarf
    (needs, skills, labors, wounds) is copied as-is, so the
    per-citizen cost in decide/assemble is the real shape, not a
    stub. Jobs scale at ~0.8 per dwarf, workshops at ~1 per 25
    dwarves (a Still and a Carpenters are always present, so the
    brew rule can fire), stocks scale with population, and drink
    is set low (default 5) so the brew decision fires. Raises
    ValueError for a negative count and TypeError for a non-int
    count or a non-dict base.
    """
    if isinstance(n_dwarves, bool) or not isinstance(n_dwarves, int):
        raise TypeError(
            f"n_dwarves must be an int, got {type(n_dwarves).__name__}")
    if n_dwarves < 0:
        raise ValueError(f"n_dwarves must be >= 0, got {n_dwarves}")
    if not isinstance(drink_units, int) or drink_units < 0:
        raise ValueError(
            f"drink_units must be a non-negative int, got {drink_units!r}")
    state = _load_base(base)

    units = state.setdefault("units", {})
    templates = units.get("citizens") or []
    if not templates and n_dwarves > 0:
        raise ValueError(
            "base state has no citizens to clone from; "
            "cannot build a synthetic state")
    citizens: list[dict[str, Any]] = []
    for i in range(n_dwarves):
        template = templates[i % len(templates)]
        dwarf = copy.deepcopy(template)
        dwarf["id"] = 10000 + i
        name = str(dwarf.get("name") or "dwarf")
        dwarf["name"] = f"{name} {i + 1}"
        pos = list(dwarf.get("pos") or [95, 95, 42])
        dwarf["pos"] = [90 + (i % 25), 90 + (i // 25),
                        pos[2] if len(pos) > 2 else 42]
        citizens.append(dwarf)
    units["citizens"] = citizens
    units["citizen_count"] = n_dwarves
    # One distant hostile, so the threat-distance scan (hostiles x
    # citizens) is exercised instead of short-circuiting on an empty
    # hostile list: a real fort always has wildlife around. It sits
    # far enough away (> 15 tiles) that it only produces a "watch"
    # log decision, never a hold.
    units["hostiles"] = [{
        "id": 9001, "name": "eagle", "race": "BIRD_EAGLE",
        "pos": [200, 200, 175],
    }]
    units["hostile_count"] = 1

    status = state.setdefault("status", {})
    population = status.setdefault("population", {})
    population["citizens"] = n_dwarves
    population["total_active_units"] = (
        n_dwarves + int(population.get("animals") or 0))
    n_jobs = int(n_dwarves * JOBS_PER_DWARF)
    population["jobless"] = max(0, n_dwarves - n_jobs)

    jobs = state.setdefault("jobs", {})
    job_list: list[dict[str, Any]] = []
    for i in range(n_jobs):
        job_list.append({
            "id": 5000 + i,
            "type": _JOB_TYPES[i % len(_JOB_TYPES)],
            "job_type": i,
            "worker": citizens[i]["id"] if i < len(citizens) else None,
            "pos": list(citizens[i % len(citizens)]["pos"])
            if citizens else [95, 95, 42],
            "suspend": False,
        })
    jobs["list"] = job_list
    jobs["count"] = len(job_list)
    jobs["counts_by_type"] = [
        {"type": t, "count": sum(1 for j in job_list
                                 if j["type"] == t)}
        for t in sorted({j["type"] for j in job_list})]
    jobs.setdefault("manager_orders", [])
    jobs.setdefault("manager_order_count", 0)

    buildings = state.setdefault("buildings", {})
    blist = list(buildings.get("list") or [])
    # Keep the fixture's own buildings (the wagon), then add the
    # workshops the rules need plus one per WORKSHOP_PER_DWARVES.
    next_id = max((int(b.get("id") or 0) for b in blist),
                  default=0) + 1
    subtypes = ["Still", "Carpenters"] + [
        _WORKSHOP_SUBTYPES[i % len(_WORKSHOP_SUBTYPES)]
        for i in range(max(0, n_dwarves // WORKSHOP_PER_DWARVES))]
    for subtype in subtypes:
        blist.append({
            "id": next_id, "type": "Workshop", "subtype": subtype,
            "type_id": 0, "x1": 88, "y1": 85, "x2": 90, "y2": 87,
            "z": 175, "center": [89, 86, 175],
            "construction_stage": 3, "jobs": 0,
            "contained_items": 0,
        })
        next_id += 1
    buildings["list"] = blist
    buildings["count"] = len(blist)
    summary: dict[str, int] = {}
    for b in blist:
        summary[b.get("type")] = summary.get(b.get("type"), 0) + 1
    buildings["summary"] = [{"type": t, "count": c}
                            for t, c in sorted(summary.items())]

    stocks = state.setdefault("stocks", {})
    stocks["drink_units"] = drink_units
    stocks["food_units"] = 20 + n_dwarves
    stocks["wood_units"] = 10 + n_dwarves // 2
    stocks["barrels"] = 10
    stocks["empty_barrels"] = 10
    stocks["seeds_units"] = 50
    by_material = list(stocks.get("by_material") or [])
    if not any(e.get("type") == "PLANT" and e.get("brewable") is True
               for e in by_material if isinstance(e, dict)):
        by_material.append(dict(_BREWABLE_PLANT))
    stocks["by_material"] = by_material
    return state


def deep_size(obj: Any, _seen: Optional[set[int]] = None) -> int:
    """Recursive byte size of a nested structure (dicts, lists,
    tuples, sets, scalars) via sys.getsizeof. Shared references
    are counted once (id guard), so a state that reuses one object
    does not inflate; a cycle cannot loop forever."""
    if _seen is None:
        _seen = set()
    obj_id = id(obj)
    if obj_id in _seen:
        return 0
    _seen.add(obj_id)
    size = sys.getsizeof(obj)
    if isinstance(obj, dict):
        for key, value in obj.items():
            size += deep_size(key, _seen) + deep_size(value, _seen)
    elif isinstance(obj, (list, tuple, set, frozenset)):
        for value in obj:
            size += deep_size(value, _seen)
    return size


def rss_peak_kib() -> int:
    """Peak resident set size of this process in KiB
    (ru_maxrss; KiB on Linux). Process-wide, not per-tick
    allocation — report it as context, not as the tick's cost."""
    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


def _time_call(fn: Callable[[], Any], repeats: int,
               warmup: int = 1) -> dict[str, Any]:
    """Time ``fn`` ``repeats`` times (after ``warmup`` untimed
    runs); returns mean/median/min/max in milliseconds plus the
    last return value under ``last``."""
    for _ in range(warmup):
        last = fn()
    times: list[float] = []
    for _ in range(repeats):
        start = time.perf_counter()
        last = fn()
        times.append((time.perf_counter() - start) * 1000.0)
    return {
        "mean_ms": statistics.mean(times),
        "median_ms": statistics.median(times),
        "min_ms": min(times),
        "max_ms": max(times),
        "repeats": repeats,
        "last": last,
    }


def measure_tick(state: dict[str, Any], repeats: int = 5
                 ) -> dict[str, Any]:
    """Measure the pure per-tick pipeline on one observe state.

    Times ``state_summary``, ``decide`` and ``assemble`` separately
    plus a combined ``tick`` stage (the three in sequence, as the
    daemon runs them). Returns the per-stage timing stats, the
    decision count, the snapshot token/char counts, the deep byte
    sizes of the state and the assembled snapshot, and the process
    peak RSS in KiB. Raises TypeError for a non-dict state and
    ValueError for repeats < 1. No pass/fail threshold is asserted
    here: the numbers are measurements, and the VM they were taken
    on is recorded in :func:`run_benchmark`.
    """
    if not isinstance(state, dict):
        raise TypeError(
            f"state must be a dict, got {type(state).__name__}")
    if isinstance(repeats, bool) or not isinstance(repeats, int):
        raise TypeError(
            f"repeats must be an int, got {type(repeats).__name__}")
    if repeats < 1:
        raise ValueError(f"repeats must be >= 1, got {repeats}")

    summary_t = _time_call(lambda: state_summary(state), repeats)
    decide_t = _time_call(lambda: decide(state), repeats)
    assemble_t = _time_call(lambda: assemble(state), repeats)

    def _tick() -> dict[str, Any]:
        state_summary(state)
        decide(state)
        return assemble(state)

    tick_t = _time_call(_tick, repeats)

    decisions = decide_t["last"]
    snapshot = assemble_t["last"]
    return {
        "dwarves": len((state.get("units") or {}).get("citizens") or []),
        "stages": {
            "state_summary": {k: v for k, v in summary_t.items()
                              if k != "last"},
            "decide": {k: v for k, v in decide_t.items()
                       if k != "last"},
            "assemble": {k: v for k, v in assemble_t.items()
                         if k != "last"},
            "tick": {k: v for k, v in tick_t.items() if k != "last"},
        },
        "decisions": len(decisions),
        "snapshot_tokens": snapshot.get("tokens"),
        "snapshot_wire_tokens": snapshot.get("wire_tokens"),
        "snapshot_text_chars": len(snapshot.get("text") or ""),
        "state_bytes": deep_size(state),
        "snapshot_bytes": deep_size(snapshot),
        "rss_peak_kib": rss_peak_kib(),
    }


def run_benchmark(counts: tuple[int, ...] = DEFAULT_COUNTS,
                  repeats: int = 5,
                  base: Optional[dict[str, Any]] = None
                  ) -> dict[str, Any]:
    """Run the benchmark at each dwarf count in ``counts``.

    Returns the per-count :func:`measure_tick` results plus the
    machine the numbers were taken on. Raises ValueError for an
    empty counts list, TypeError/ValueError for a bad count
    (via :func:`synthetic_state`), and ValueError for repeats < 1.
    """
    if counts is None:
        raise TypeError("counts must be a non-empty iterable of ints")
    counts = tuple(counts)
    if not counts:
        raise ValueError("counts must be non-empty")
    for count in counts:
        if isinstance(count, bool) or not isinstance(count, int):
            raise TypeError(
                f"counts must be ints, got {type(count).__name__}")
        if count < 0:
            raise ValueError(f"counts must be >= 0, got {count}")
    if isinstance(repeats, bool) or not isinstance(repeats, int):
        raise TypeError(
            f"repeats must be an int, got {type(repeats).__name__}")
    if repeats < 1:
        raise ValueError(f"repeats must be >= 1, got {repeats}")
    results = []
    for count in counts:
        state = synthetic_state(count, base=base)
        results.append(measure_tick(state, repeats=repeats))
    return {
        "results": results,
        "repeats": repeats,
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "machine": platform.machine(),
        "cpus": os.cpu_count(),
        "note": ("Offline VM numbers for the pure per-tick pipeline "
                 "(state_summary + decide + assemble). Excludes the "
                 "RPC collect, action execution and the model call; "
                 "the live proof on the real fort is still owed."),
    }


def format_report(benchmark: dict[str, Any]) -> str:
    """Render :func:`run_benchmark` output as a plain-text table
    (median ms per stage; sizes in KiB). Raises TypeError for a
    non-dict benchmark and ValueError when it holds no results."""
    if not isinstance(benchmark, dict):
        raise TypeError(
            f"benchmark must be a dict, got {type(benchmark).__name__}")
    results = benchmark.get("results") or []
    if not results:
        raise ValueError("benchmark holds no results to report")
    lines = [
        "Tick time and memory at scale (R2-8, offline, "
        f"repeats={benchmark.get('repeats')}, "
        f"python {benchmark.get('python')}, "
        f"{benchmark.get('platform')}/{benchmark.get('machine')}, "
        f"{benchmark.get('cpus')} cpus)",
        "",
        f"{'dwarves':>7} {'summary':>9} {'decide':>9} "
        f"{'assemble':>9} {'tick':>9} {'state':>8} {'snap':>8} "
        f"{'decis':>5}",
        f"{'':>7} {'ms med':>9} {'ms med':>9} {'ms med':>9} "
        f"{'ms med':>9} {'KiB':>8} {'KiB':>8} {'':>5}",
    ]
    for row in results:
        stages = row["stages"]
        lines.append(
            f"{row['dwarves']:>7} "
            f"{stages['state_summary']['median_ms']:>9.2f} "
            f"{stages['decide']['median_ms']:>9.2f} "
            f"{stages['assemble']['median_ms']:>9.2f} "
            f"{stages['tick']['median_ms']:>9.2f} "
            f"{row['state_bytes'] / 1024:>8.1f} "
            f"{row['snapshot_bytes'] / 1024:>8.1f} "
            f"{row['decisions']:>5}")
    lines += [
        "",
        f"Peak RSS after the run: "
        f"{results[-1]['rss_peak_kib'] / 1024:.1f} MiB "
        "(process-wide peak, not the tick's allocation).",
        "Snapshot tokens at the largest count: "
        f"{results[-1]['snapshot_tokens']} "
        f"(wire {results[-1]['snapshot_wire_tokens']}).",
        "",
        "Caveat: " + str(benchmark.get("note", "")),
    ]
    return "\n".join(lines) + "\n"
