# PROOF — planner-first-tick-deadlock

Branch `track/planner-first-tick-deadlock`, base `origin/main` @ `5405278`.
Scratch only. The live daemon (8766) and live fort S2 were never touched.

## 0. Verdict up front

**The coordinator's hypothesis was wrong: it is starvation, not an
AB-BA deadlock.** There is no circular wait. There is one lock the
planner starves on — `Daemon.lock`, which IS the server's `rpc_lock`
— plus a second serialization point that stretches every holder's
turn. The fix is fail-fast on the snapshot route's fresh path plus a
planner first-tick priority flag. Proven live on scratch, before and
after, with the numbers in §5.

## 1. The live incident (from the brief)

After the live DF crash 2026-12-06 11:24:46 PT (SIGABRT, DF 2940015),
the live daemon's planner never completed its first tick — twice
(daemons 2998898, 3024653: planner thread 0 CPU, `futex_wait`, no
decisions since 2941, `/v1/decider/prompt` 503 NO_SNAPSHOT,
`/v1/snapshot` hangs). A third restart with the decider cron disabled
and no snapshot fetches landed 12 decisions in ~5 min.

## 2. The lock pair, named from thread stacks

Repro2's `/v1/debug/threads` dumps (`repro2-threads.log`, full dumps;
per-sample analysis in `repro2.summary.log`) show:

**Lock 1 — `Daemon.lock` == server `rpc_lock`.**
`daemon.py:1836`, `server/factory.py:43` — the same `threading.RLock`
object, shared by the planner thread and the HTTP threads.

- Planner thread (tid 3148585), samples +35s → +115s, 0 CPU,
  `futex_wait`, parked here every sample:
  `daemon.py:3923 in _planner_tick: with self.lock:`
  (also seen at `_run_water_scan:10007` and `_nobles:7361`, same lock).
- Snapshot handler threads, e.g. Thread-8 (native 3148599):
  `server/routes_observe.py:172 in snapshot: with ctx.rpc_lock:`
  then inside `paused_read` → `observe.collect` → `run_lua_json` →
  `client.py:274 in call_raw: with self._lock:` (holding rpc_lock
  while waiting on the RPC round-trip).

**Lock 2 — `DFHackClient._lock`** (plain `threading.Lock`,
`dfhack_rpc/client.py:120`, held across each `call_raw` round-trip,
`client.py:274`). It stretches every holder's turn, but it is NOT
part of a circular wait: the observed orders are consistent
(rpc_lock → client._lock) on both sides, and the planner's unguarded
RPC reads (`_compute_trading` → `_derive_sell_list` →
`run_item_values_dump`, no rpc_lock held) take client._lock alone —
no hold-and-wait. Sample +30s catches the planner exactly there:
`client.py:274 in call_raw: with self._lock:` — holding client._lock,
waiting on the socket, rpc_lock NOT held.

**Mechanism (starvation, not deadlock):** the snapshot route's fresh
path takes rpc_lock for a whole cold collect on every fetch while the
cache is empty — and the cache is only warmed by the tick's
`_record_snapshot`, never by the route. CPython's RLock is unfair, so
fresh fetchers barge ahead of the waiting planner indefinitely. With
fetches dense enough the planner never gets the lock. No second lock
is ever held across an rpc_lock acquisition by either side, so no
lock ordering fix is possible or needed — the fix is to stop the
route queueing on the lock at all.

## 3. Reproduction

Rig: `bringup.py` — Xvfb :106, RPC 5006, daemon HTTP 8791, state dir
`~/urist/scratch/planner-first-tick-deadlock/state`, save
`region2-00125-04-01` (year-run save, tick ~117741 at load, date
125-04-15). Daemon restart + concurrent `/v1/snapshot` fetchers.

### 3a. Repro v1 — did NOT reproduce (first agent)

`repro.py`: fetches 45 s apart. Fetch #1 finished in 4.5 s, planner
ticked at +40 s, 12 decisions landed, prompt 200. Each fresh collect
on this scratch fort is only ~4.5 s, so the planner always finds a
gap. Sparse cadence cannot wedge it.

### 3b. Repro v2 — reproduced (this agent)

`repro2.py`: 6 concurrent fetchers in a tight loop, 300 s window,
old code.

| metric | repro2 (old code) |
|---|---|
| planner CPU, +5s → +115s | 0 the whole window (`futex_wait`) |
| planner stack, +35s onward | `daemon.py:3923 _planner_tick: with self.lock:` |
| decisions | 0 until +120 s |
| `/v1/decider/prompt` | 503 NO_SNAPSHOT through the cold window |
| fetcher collects under contention | 21–27 s each (4.2 s uncontended) |
| fetches, whole run | 250,843 — all 200, 0 × 503 (old code never fails fast) |
| FINAL (300 s) | decisions=20, prompt 200, info=119156 bytes |

Sample lines (`repro2.summary.log`):

```
[13:32:37] sample#6 +30s planner_cpu=tid=3148585 utime+stime=0
  wchan=futex_wait decisions=0 prompt_status=503
  planner top: client.py:274 in call_raw: with self._lock:
[13:32:42] sample#7 +35s planner_cpu=tid=3148585 utime+stime=0
  wchan=futex_wait decisions=0 prompt_status=503
  planner top: daemon.py:3923 in _planner_tick: with self.lock:
```

The live wedge needed effectively-dense pressure (worker 30 s
timeout → immediate retry); repro v1's 45 s cadence was too sparse.

## 4. The fix

### `src/dfagent_harness/daemon.py`

- New `self._first_tick_in_flight = False` (after the
  `_last_http_snapshot` init). Managed by `_planner_loop` only: a
  tick that starts with an empty cache and an unpaused loop sets it
  before `_planner_tick()` and clears it in a `finally` (nested
  inside the existing try/except, so the LP-20 error logging still
  works). A tick that fails before recording a snapshot leaves the
  next tick to warm it instead. A paused loop never sets it, so its
  fetches still proceed (they take the try-acquire path in the route).

### `src/dfagent_harness/server/routes_observe.py` — `snapshot()`

Fresh path only; the cached path is untouched:

1. **Flag check:** `_first_tick_in_flight` set → 503
   `COLLECT_IN_PROGRESS` with `{"first_tick_in_flight": true}`. The
   tick is the one that warms the cache this fetch would wait on.
2. **Try-acquire:** rpc_lock taken with non-blocking `acquire()` —
   busy lock → 503 `COLLECT_IN_PROGRESS` with
   `{"first_tick_in_flight": false}` instead of queueing. Correct
   pattern: `acquire()` then `release()` in `finally`, NOT `with`
   (a `with` would take a second re-entrant level and leak one).
   The later re-acquisitions (`_derive_sites`, `get_placement`) also
   use try-acquire and degrade to no-sites on contention. Stale
   sites are NOT served on acquire failure — set to `None`, matching
   the derive-failure path.
3. Never a stale snapshot labelled fresh: the 503 carries no
   snapshot.

### `src/dfagent_harness/server/handler.py` + `routes_debug.py` (new)

`GET /v1/debug/threads` (first agent, 12:22): `sys._current_frames`
stacks for every thread, token-auth via the Handler like every other
route, takes no lock, read-only. It is the diagnostic that named the
lock pair in §2, and it ships with the fix.

### Behaviour change (flagged for the coordinator)

- `?fresh=1` with a warm cache also fails fast (503) under contention
  instead of hanging; plain fetches during the cold window get fast
  503s instead of 30 s-timeout hangs. Clients already handle 503
  `NO_SNAPSHOT`; the new code is `COLLECT_IN_PROGRESS` (retryable).
- `COLLECT_IN_PROGRESS` is a new error code on the snapshot route.

## 5. Fix proof (live on scratch, same rig)

Two runs, same shape as repro2 (6 concurrent fetchers, tight loop).

### 5a. Run 1 — `fixproof.py`, fetchers stop on first 200

| metric | repro2 (before) | fixproof 1 (after) |
|---|---|---|
| cache warm (prompt 200) | +120 s | **+45 s** |
| first decision | +120 s | **+105 s** (5 at once) |
| 503s | 0 | 51,944 (all try-acquire, `first_tick_in_flight: false`) |
| fresh 200 collects | 250,843 (all fetches) | 6 (~3.5–11.1 s each) |
| FINAL | decisions=20 | decisions=11, prompt 200 |

Flag path had 0 occurrences here — all six fetchers exited on their
200s before the first tick started (+30 s), so the flag was never
contended in this run. Run 2 closes that gap.

### 5b. Run 2 — `fixproof2.py`, fetchers loop until stop

| metric | repro2 (before) | fixproof 2 (after) |
|---|---|---|
| cache warm (prompt 200) | +120 s | **+50 s** |
| first decision | +120 s | **+60 s** (1, 7 by +65 s) |
| flag-path 503s | — (no such path) | **29,612 × `first_tick_in_flight: true`**, all in the +30 s → +46 s first-tick window |
| try-acquire 503s | 0 | 53,439 (before the tick started) |
| fresh 200s in the cold window | — | 6 |
| fetch totals | 250,843 × 200 | 83,051 × 503, 75,319 × 200 (mostly cached post-warm) |
| FINAL | decisions=20 | decisions=7, prompt 200 |

Planner CPU accumulated from +30 s (0 → 12 ticks by the end), never
starved. Sample lines (`fixproof2.summary.log`):

```
[13:52:25] sample#6 +30s planner_cpu=tid=3474046 utime+stime=0
  decisions=0 prompt_status=503 fetch_counts={'503': 53551, '200': 5}
  planner top: client.py:274 in call_raw: with self._lock:
[13:52:35] sample#8 +40s planner_cpu=tid=3474046 utime+stime=1
  decisions=0 prompt_status=503 fetch_counts={'503': 72006, '200': 6}
  planner top: client.py:230 in _recv_exact: chunk = self._sock.recv(remaining)
```

First-decision time varies run to run (+105 s vs +60 s) because the
act phase's `_wait_for_paused` wall time dominates; the lock-bound
metric — cache-warm +45–50 s vs +120 s — is consistent.

### 5c. Scale honesty

The scratch fort's uncontended collect is ~4 s; live S2's cold
collect is minutes, so the live wedge was longer — the mechanism is
identical, the scale differs. The fix's magnitude on scratch is
bounded by the scratch fort's short collects.

## 6. Regression tests

`tests/test_snapshot_first_tick_deadlock.py` — 7 tests, self-contained
stub pattern copied from `test_snapshot_dig_site_cold_cache.py`:

1. cache-hit serves without the lock;
2. empty cache + lock held → 503, collect never runs;
3. empty cache + flag set + lock free → 503, collect never runs;
4. empty cache + lock free → 200, one collect;
5. `?fresh=1` + lock held → 503;
6. flag does not block a cached snapshot;
7. dense-fetcher threading shape test (planner acquires promptly;
   fetch-count bound > 50 in 1 s with a simulated 0.5 s collect).

**7 passed on the fix. Verified 4 fail / 3 pass on old code** by
`git stash push -- src/dfagent_harness/server/routes_observe.py`,
running, then `git stash pop` (fix restored; diff intact).

## 7. Suite + ruff

Exact AGENTS.md invocation, 2026-12-06:

```
7147 passed, 2 skipped, 13 deselected, 1544 subtests passed in 240.31s
```

`ruff check src scripts tests` → "All checks passed!". `ruff format`
is NOT enforced — pre-existing files (`handler.py`, `daemon.py`) also
fail `format --check`.

## 8. Teardown verification

`scripts/teardown_scratch.py` (sanctioned helper; the bringup
`stack.json` used a different schema, so a conforming stack was
recorded first as `stack-teardown.json`):

- Scratch DF (pid 3415608) had already aborted with SIGABRT at
  "Resetting textures" after fixproof2 ended — the known map-load
  double-free, not this track's problem. Daemon 3473888 was still up
  (focus probes failing, RPC 5006 refused).
- Teardown: daemon SIGTERM, exited gracefully; df already gone;
  Xvfb :106 SIGTERM, exited. `teardown_scratch: stack
  'planner-first-tick-deadlock' is DOWN (all pids gone, ports free)`.
- Independent `check`: exit 0, all three pids down, ports 8791/5006
  free, `:106` socket gone.

## 9. Honest gaps

- The flag lifecycle (`_planner_loop` set/clear) has **no offline
  test** — stubbing `_planner_loop` needs near-full Daemon. It is
  proven live on scratch instead (fixproof2's 29,612 flag-path 503s).
- Repro v1 (sparse 45 s fetches) did not reproduce; only dense
  cadence did.
- The `?fresh=1` fail-fast behaviour change (§4) is new surface for
  clients.
- The branch is 18 commits behind origin/main at push time, and main
  has touched `daemon.py`, `routes_observe.py` and `handler.py`
  since the base (merged tracks: hal-decider-bridge, hal-diary-writer,
  year-run-save-strategy, events-journal-parked-poller,
  poisoned-empty-areas-cache). No rebase was attempted — the
  coordinator gates the merge and owns the rebase.

## Files

- `src/dfagent_harness/daemon.py` — flag init + `_planner_loop`
- `src/dfagent_harness/server/routes_observe.py` — fresh-path
  fail-fast (flag check + try-acquire)
- `src/dfagent_harness/server/handler.py` — debug route (2 lines)
- `src/dfagent_harness/server/routes_debug.py` — new, `/v1/debug/threads`
- `tests/test_snapshot_first_tick_deadlock.py` — new, 7 tests
- `proof/planner-first-tick-deadlock/` — `bringup.py`, `repro.py`,
  `repro2.py`, `fixproof.py`, `fixproof2.py`, `*.summary.log`
  (trimmed evidence; raw 12–25 MB fetcher logs retained in the
  worktree, uncommitted), `*-threads.log` (full thread dumps),
  `stack.json`, `stack-teardown.json`
