# INTEGRATION-R2-8.md — performance at scale (R2-8)

Track: R2-8 (performance at scale). Module:
`src/dfagent_harness/perf.py`, CLI `scripts/bench_tick.py`, tests
`tests/test_perf.py` (12 offline tests, all passing; ruff clean).
No shared file was edited. Nothing was pushed. No live game was
touched at any point. (The worktree-root `INTEGRATION.md` is the
combined R2-1/R2-2/R2-3 note — not touched; this is the separate
R2-8 note, same pattern as R2-4's `INTEGRATION-R2-4.md`.)

## Where the benchmark runs from

From the repo root, with the repo venv:

```
.venv/bin/python scripts/bench_tick.py [--counts 50,100,200] [--repeats 5]
.venv/bin/python scripts/bench_tick.py --counts 50,100,200 --repeats 5 --json --output /tmp/bench.json
```

It is offline: synthetic observe states are built by cloning the
real phase-1 observe fixture (`tests/fixtures/observe-athelunol.json`)
to the requested dwarf count. No daemon, no RPC, no game.

## What it measures (and what it does not)

Measured, per dwarf count: `state_summary`, `decide`, `assemble`,
and a combined `tick` stage (the three in sequence), as median ms
over the repeats; deep byte size of the state and of the assembled
snapshot; snapshot tokens; process peak RSS (context only).

NOT measured: the RPC collect that produces the observe state, action
execution through `act()`, and the model call. Those are the live
tick's dominant costs and are the live proof's job (below).

## VM numbers (measured on this VM, repeats=5, python 3.12.3)

| dwarves | summary | decide | assemble | tick | state | snapshot |
|--------:|--------:|-------:|---------:|-----:|------:|---------:|
| 50 | 0.01 ms | 0.12 ms | 0.22 ms | 0.27 ms | 488 KiB | 15 KiB |
| 100 | 0.01 ms | 0.10 ms | 0.26 ms | 0.37 ms | 914 KiB | 15 KiB |
| 200 | 0.01 ms | 0.18 ms | 0.42 ms | 0.59 ms | 1766 KiB | 16 KiB |

Snapshot tokens at 200 dwarves: 1203 (wire 902). Peak RSS after the
run: 33.2 MiB (process-wide peak, not the tick's allocation).

Reading: the pure per-tick pipeline is sub-millisecond at 200
dwarves and grows slowly (0.27 -> 0.59 ms from 50 to 200). The state
itself grows linearly (~8.8 KiB per dwarf) — that is the observe dump
held in memory. The snapshot stays near-flat because it is an index
by design (exceptions, max 8, + profession counts, top 8 — see
`assembler._units`): the full citizen list is never pushed. So the
harness's own logic is not the scaling bottleneck; the collect is
the suspect, and that is what the live proof must measure.

## Where results should be recorded

- The text table (stdout) goes in the coordinator log when the
  benchmark is re-run; the `--output` JSON is the machine-readable
  record (keep it next to the log entry, e.g. under the goal's
  `hidden_files/`).
- When the live proof lands, update the R2-8 row in the gap register
  with the live tick time + memory and the fort's dwarf count at the
  time; the offline numbers above are the baseline to compare
  against, not the proof.

## Live proof (coordinator owns, after merge)

On the live fort, at its actual dwarf count (9 citizens as of
2026-11-28 — far below the 50/100/200 scale, so the live proof is
about the method, not the count):

1. Time one real `_planner_tick` end to end (collect + summary +
   decide + assemble + store write) and report the collect time
   separately from the pure stages — the collect is expected to
   dominate.
2. Report the live observe-state byte size and the live snapshot
   tokens, and compare with the offline table at the nearest count.
3. Confirm the daemon's RSS before/after a run of ticks does not
   grow without bound (no per-tick leak).

Do NOT wire the benchmark into the daemon or the server: it is a
measurement tool, run on demand from the CLI. Do NOT add a
tick-time threshold assertion: the numbers are measurements, and
the VM they were taken on cannot set the bar for the live fort.
