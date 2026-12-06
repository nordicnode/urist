# STATE.md — planner-first-tick-deadlock

Branch `track/planner-first-tick-deadlock`, worktree
`/home/mikey/urist-worktrees/planner-first-tick-deadlock`, base
`origin/main` @ `5405278` (year-run-resume-story merge; branch is
18 commits behind origin/main at push time — fetch first, rebase
decision is the coordinator's at merge time). Scratch only; the live
daemon (8766) and live fort S2 were never touched and are never
touched by this track.

## What this is

After the live DF crash 2026-12-06 11:24:46 PT (#18, SIGABRT),
the live daemon's planner never completed its first tick — twice
(daemons 2998898, 3024653: planner thread 0 CPU, `futex_wait`,
no decisions since 2941, `/v1/decider/prompt` 503 NO_SNAPSHOT,
`/v1/snapshot` hangs). A third restart with the decider cron
DISABLED and no snapshot fetches landed 12 decisions in ~5 min.
Coordinator hypothesis: AB-BA deadlock between the planner's
first cold collect and a concurrent `/v1/snapshot` fetch.

## Status (2026-12-06 ~14:05 PT) — DONE, awaiting coordinator merge

- **The hypothesis was WRONG: starvation, not AB-BA deadlock.**
  Proven from `/v1/debug/threads` stacks during repro2. One lock
  the planner starves on: `Daemon.lock`, which IS the server's
  `rpc_lock` (`daemon.py:1836`, `server/factory.py:43`). Second
  serialization point: `DFHackClient._lock`
  (`dfhack_rpc/client.py:120`), held across each `call_raw`
  round-trip — stretches every holder's turn, but no circular
  wait (observed orders consistent, rpc_lock → client._lock;
  planner's unguarded trading reads take client._lock alone).
  Mechanism: the snapshot route's fresh path takes rpc_lock for a
  whole cold collect on every fetch while the cache is empty
  (cache only warmed by the tick's `_record_snapshot`, never by
  the route); CPython's RLock is unfair, so fresh fetchers barge
  ahead of the waiting planner indefinitely.
- **Repro v1 did NOT reproduce** (first agent, `repro.py`): fetches
  45 s apart, fetch#1 in 4.5 s, planner ticked at +40 s, 12
  decisions. Too sparse.
- **Repro v2 reproduced** (`repro2.py`, 6 concurrent fetchers,
  tight loop, 300 s, old code): planner 0 CPU +5 s → +115 s,
  parked at `daemon.py:3923 _planner_tick: with self.lock:`,
  decisions 0, prompt 503, first decision +120 s; fetcher
  collects 21–27 s each under contention (4.2 s uncontended);
  250,843 fetches, all 200.
- **Fix:** snapshot fresh path fails fast — 503
  `COLLECT_IN_PROGRESS` when the planner's first tick is in
  flight (new `_first_tick_in_flight` flag, set/cleared by
  `_planner_loop` around cache-warming ticks) or when rpc_lock
  is busy (non-blocking try-acquire; `acquire()` + `release()`
  in `finally`, NOT `with`). `_derive_sites` / `get_placement`
  re-acquisitions also try-acquire and degrade to no-sites.
  Cached path untouched; never a stale snapshot labelled fresh.
  `/v1/debug/threads` (`routes_debug.py`, token-auth, no lock)
  ships as the diagnostic.
- **Fix proof, live on scratch** (`fixproof.py`, `fixproof2.py`,
  same rig): cache warm +45 s / +50 s vs +120 s before; first
  decision +60 s / +105 s vs +120 s; flag path proven —
  29,612 × 503 `first_tick_in_flight: true` in the +30 s →
  +46 s first-tick window (run 2); 51,944 / 53,439 ×
  try-acquire 503s; only 6 fresh 200s in the cold window.
  First-decision time varies (+60 s vs +105 s) — the act
  phase's `_wait_for_paused` wall time dominates; the
  lock-bound metric (cache-warm) is consistent.
- **Regression tests** `tests/test_snapshot_first_tick_deadlock.py`:
  7 tests, 7 passed on the fix, **4 fail / 3 pass on old code**
  (verified by git stash).
- **Full offline suite**, exact AGENTS.md invocation, 2026-12-06:
  **7147 passed, 2 skipped, 13 deselected, 1544 subtests passed
  in 240.31 s**. Ruff check passes on `src scripts tests`.
- **Scratch stack torn down and verified down**
  (`scripts/teardown_scratch.py`, stack recorded as
  `stack-teardown.json`; `check` exit 0, all pids gone, ports
  8791/5006 free, `:106` socket gone). Scratch DF had already
  aborted SIGABRT at "Resetting textures" after fixproof2 — the
  known map-load double-free, not this track's problem.
- Proof in `proof/planner-first-tick-deadlock/PROOF.md`;
  pre-push gate in `SELF-REVIEW.md`.

## Files changed

- `src/dfagent_harness/daemon.py` — flag init +
  `_planner_loop` set/clear
- `src/dfagent_harness/server/routes_observe.py` — fresh-path
  fail-fast (flag check + try-acquire)
- `src/dfagent_harness/server/handler.py` — debug route (2 lines)
- `src/dfagent_harness/server/routes_debug.py` (new) —
  `GET /v1/debug/threads`
- `tests/test_snapshot_first_tick_deadlock.py` (new) — 7 tests
- `proof/planner-first-tick-deadlock/` — `bringup.py`,
  `repro.py`, `repro2.py`, `fixproof.py`, `fixproof2.py`,
  `*.summary.log` (trimmed evidence; raw 12–25 MB fetcher
  logs retained in the worktree, uncommitted),
  `*-threads.log`, `stack.json`, `stack-teardown.json`,
  `PROOF.md`, `SELF-REVIEW.md`

## Honest gaps / flags for the coordinator

- Flag lifecycle (`_planner_loop` set/clear) has no offline
  test — proven live on scratch (29,612 flag-path 503s).
- New error code `COLLECT_IN_PROGRESS` (503) on the snapshot
  route; `?fresh=1` with a warm cache also fails fast under
  contention instead of hanging. Clients already handle 503.
- Scratch collect is ~4 s uncontended; live S2's is minutes —
  same mechanism, different scale.
- Branch 18 behind origin/main; main touched `daemon.py`,
  `routes_observe.py`, `handler.py` since the base. No rebase
  attempted — coordinator owns the merge/rebase.

## Scratch stack

- Bringup: `proof/planner-first-tick-deadlock/bringup.py`
  (Xvfb :106, RPC 5006, daemon 8791, state dir
  `~/urist/scratch/planner-first-tick-deadlock/state`, save
  `region2-00125-04-01`, `--mature` = year-run save, tick
  ~117741 at load, date 125-04-15).
- Teardown: `scripts/teardown_scratch.py` with the stack file
  in `proof/planner-first-tick-deadlock/stack-teardown.json`
  (bringup's `stack.json` uses a different schema). DONE —
  verified down 2026-12-06 ~14:03 PT.

## Rules (standing)

Scratch verification only — never the live daemon/fort (S2,
+:99/5000/8766). Never touch the VM main checkout except to read.
Never delete anything, never spend, never send anything as Mikey.
Fish shell on his machine (no bash for-loops, no heredocs).
SSH only via `~/workspace/tools/ssh-via-proxy.sh
mikey@100.73.234.47`. Commit as nordicnode. Fetch first, never
force-push. Always `.venv/bin/python`. No 50.x port, no dig-now,
no UI keystrokes for game actions. DF 0.47.05 only.
