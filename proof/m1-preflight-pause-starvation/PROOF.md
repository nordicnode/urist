# M1 pre-flight pause read starves behind the daemon collect — re-measured and fixed

Date: 2026-12-06 (scratch runs ~06:48–07:30 UTC).
Track: `track/m1-preflight-pause-starvation`, worktree
`/home/mikey/urist-worktrees/m1-preflight-pause-starvation`,
base `c85f0f9` (poller-unpause fix `c9af8c4` in history).
Status: **fixed, proven live before/after on the same scratch fort.**

## The question (brief step 1)

The first M1 attempt (2026-12-06 02:17:06) refused a healthy fort
as `game not paused (paused=None)` because the driver's fresh
`/v1/pause` read timed out behind a full collect holding
`rpc_lock`. This track re-measured against the deployed
poller-ownership code (`c9af8c4`) before building anything.

## Setup (real scratch copy, never the live fort)

- Fort: pristine `gen2-region7-00332-0-00337-04-08` restored from
  `scratch/snapshot-affordance-layer/pristine-save/` into the
  shared scratch DF tree, loaded paused: **337-04-08, 32 citizens,
  drink 828, food 59**, tick 109713. Xvfb `:102`, DFHack RPC
  `5002`.
- Daemon: this worktree's code, HTTP `8787`, state dir
  `/tmp/m1-preflight-state`, **DEFAULT intervals** (fast 6 /
  paused 10 / slow 60 / planner 30 — the starving configuration),
  loop paused, diary off, decider rule.
- Driver under test: this worktree's `scripts/m1_driver.py`,
  mock model (no model calls); the repro calls the real
  `M1Driver._preflight` and the driver's exact `DaemonClient`
  pause read.
- The live S2 daemon/fort (8766/5000, :99) were never touched;
  the other track's scratch work (:103/5003/8798) was never
  touched.

## Before — starvation reproduced on current main code

Runner: `run_repro.py` (this proof dir). Phase A: 20 driver-exact
pause reads, 10 s apart, across the poller's cycles. Phase B:
3 rounds — a full collect (`GET /v1/snapshot?fresh=1`) started in
a background thread, the pause read + the real `_preflight`
fired once `/v1/health` reported busy (lock held).

Poller collect durations on this fort (`last_poll_ms`):
8.7–17.5 s; snapshot collects 26.3–63.1 s. The 15 s pause-read
timeout is shorter than both.

| phase | timeout 15 s (before) |
|---|---|
| A — 20 natural reads | **5 starved** (reads 02, 06, 10, 14, 18 — every 4th read, the poller cycle) — `TimeoutError: timed out`, `paused=None`, latency 15.07 s |
| B — pause read inside a collect (3 rounds) | **3/3 timed out** (15.07 s) |
| B — real `_preflight` inside a collect (3 rounds) | **3/3 refused**: `['pause flag unreadable: timed out', 'game not paused (paused=None)']` — the exact 02:17:06 refusal. Drink/citizens passed in all 3 (the fort was healthy; only the pause read starved) |

The poller fix did not close this: it scoped pause-state
*ownership* (writes/restores); the `/v1/pause` read path still
blocks on `rpc_lock` for the whole of any in-flight collect
(`server/routes_health.py`), and the poller holds that lock for
its whole cycle (`EventPoller` takes the daemon lock, which IS
`rpc_lock`).

Full record: `results.json`.

## The fix (one line, driver layer)

`scripts/m1_driver.py`, `_preflight`: the pause-read timeout
**15 s → 120 s**, with a comment recording the measurement.

Why the driver layer, not the daemon:

- The defect is the timeout, not the lock. The read *must*
  hold `rpc_lock`: it is the only read whose freshness the
  guard trusts, and a lock-free read could land inside another
  thread's `paused_read` window and see `paused=True` while the
  game is really running (the transient-pause lie GUARD 3
  exists to prevent). Keeping the lock keeps the semantics;
  only the wait budget changes.
- A daemon-side busy-503 + driver retry would be two files, a
  new error code, and a retry loop for the same outcome.
- 120 s matches the sibling fresh reads in the same function
  (stocks, citizens — both already 120 s) and exceeds the
  longest lock hold measured live (63.1 s snapshot + a
  following poller cycle). A genuinely wedged daemon still
  reports "pause flag unreadable" — on the failure path only,
  after 120 s instead of 15 s.
- Guards untouched: `_preflight` still requires a fresh read
  returning `paused=True`; nothing is skipped or weakened.

Test: `tests/test_m1_driver_helpers.py::TestPreflight::test_pause_read_timeout_survives_a_collect`
pins the timeout at 120 (the stub now records `get()` timeouts).

## After — same scratch fort, same runner, fixed driver

| phase | timeout 120 s (after) |
|---|---|
| A — 20 natural reads | **0 starved, 20/20 `paused=True`**. Latencies show the waits the 15 s timeout could not survive: ~8.6 s (mid-collect) and ~17.2–17.7 s (collect start) on the reads that starved before |
| B — pause read inside a collect (3 rounds) | **3/3 ok, `paused=True`** — latencies 26.3 s, 35.0 s, 35.2 s (waited out the snapshot collect: 26.3 s, 35.0 s, 35.2 s) |
| B — real `_preflight` inside a collect (3 rounds) | **3/3 passed, failures=[]** — `preflight_fresh {"drink": 828, "citizens": 32}`, 35–37 s each |

Full record: `results-after.json`.

Intermediate check (worth one line): the first after-run used
the corrected driver but the repro's direct reads still
hardcoded 15 s — those still timed out 5/20 while the real
`_preflight` passed 3/3 in the same run. That split is itself
the proof the fix is exactly in `_preflight`. The repro was
then fixed (`--pause-timeout`, must match the driver's value)
and re-run for the table above; `results-after.json` is the
corrected run.

## Gate

- Offline suite (exact AGENTS.md invocation, this tree):
  **6890 passed, 2 skipped, 13 deselected, 1506 subtests
  passed** in 224.51 s.
- `TestPreflight`: 8 passed (7 existing + the new pin test).
- Ruff: clean (`ruff check scripts/m1_driver.py
  tests/test_m1_driver_helpers.py`).
- Pre-push self-review: `SELF-REVIEW.md` in the worktree.

## Teardown

Scratch daemon stopped, scratch DF killed by PID after cwd
check, Xvfb `:102` stopped. Live S2 (DF pid 2132383, daemon
8766) verified healthy afterwards. Scratch leftovers (not
deleted — deletions need Mikey's say-so): the scratch DF tree
is shared, `/tmp/m1-preflight-state` (daemon state dir),
`/tmp/m1-preflight-*.log`.

## Follow-ups (for the coordinator — NOT built here)

1. **Run-end pause verification** (`scripts/m1_driver.py`,
   `main()` finally-block): the same `GET /v1/pause` with
   timeout 15 s. It retries once and only prints a warning on
   failure (no refusal), so the consequence is a false
   "pause could not be verified" warning when a run ends
   inside a long collect — same one-line fix, left out because
   the brief scopes this track to pre-flight.
2. **`fort_watch.py`'s pause read** (timeout 10 s) needs no
   change: it already retries until its deadline and treats an
   unreadable read as transient, so a collect in flight just
   delays the guard, never misdecides it.
