# SELF-REVIEW — planner-first-tick-deadlock (pre-push gate)

Re-read the full diff as a critic before commit + push.
Branch `track/planner-first-tick-deadlock`, base `origin/main` @ `5405278`.

## 1. `daemon.py` — `_first_tick_in_flight`

**What it does:** bool init after `_last_http_snapshot`; `_planner_loop`
sets it around any tick that starts with an empty cache and an
unpaused loop; cleared in a `finally`.

**Checks:**

- Set/clear pairing: `warming` is computed before the inner `try`,
  cleared only `if warming` in the `finally`. A tick that raises
  inside `_planner_tick()` clears the flag, then the outer `except`
  logs the LP-20 daemon_error. A tick that fails before recording a
  snapshot leaves the next tick to warm it. Correct.
- `_pause_guard()` raising jumps to the outer `except` before
  `warming` is evaluated — flag never set, never leaked. Correct.
- The flag is read by HTTP threads while the planner thread writes
  it. A plain bool read/write is atomic under the GIL; the route
  consults it only on the fresh path (cache empty), so a stale True
  with a warm cache is never read (and the cached path returns before
  the check anyway). Acceptable — no lock needed for a single bool.
- `getattr(ctx.daemon, "_first_tick_in_flight", False)` in the route
  means an older daemon or a test stub without the attribute reads
  False. Correct defensive read.
- Edge: a second planner loop (there is only one — `_planner_loop`
  is the sole caller of `_planner_tick` in the daemon; direct
  `_planner_tick` callers in tests bypass the flag, and the route's
  try-acquire still protects them). Fine.
- Edge: shutdown mid-tick — the finally clears the flag when the
  tick returns; if the process exits, moot. Fine.
- **Gap (honest): no offline test for the set/clear lifecycle.**
  Stubbing `_planner_loop` needs near-full Daemon. Proven live
  instead: fixproof2's 29,612 flag-path 503s in the +30 s → +46 s
  first-tick window. Recorded in PROOF.md §9.
- Comment accuracy: the comment says "live 2026-12-06: 0 decisions
  in 9+ min across two restarts; scratch repro2: first decision +120 s
  under dense fetches vs +50 s uncontended" — matches the incident
  and repro2. The `+50 s` uncontended figure is the first agent's
  repro v1 tick time (+40 s) rounded with the fixproof cache-warm
  times (+45–50 s) — close enough, not a precise claim. OK.

## 2. `routes_observe.py` — `snapshot()` fresh path

**Checks:**

- Order: cached path first (warm cache serves even with the flag
  set — pinned by test 6), then flag check, then try-acquire.
  Correct.
- Try-acquire pairing: `acquire(blocking=False)` then
  `try: ... finally: release()`. One acquire, one release. The
  `except ReadRefused` / `except Exception` clauses attach to the
  OUTER try, so the lock is released before error handling. Correct.
- Re-entrancy: `paused_read` → `set_paused` → `_pause_rpc_lock()`
  takes the same RLock a second level from the same thread and
  releases it. Balanced — the route's single level is released in
  its own finally. Correct. The "NOT `with`" comment is load-bearing
  and accurate: a `with` after a successful non-blocking acquire
  would take a second level and leak one on exit.
- `_derive_sites` try-acquire failure → `sites = None`, matching the
  derive-failure path (no stale site served). Cache write happens
  only on acquire success, and a derive returning None still writes
  None + timestamp, exactly as the old code did. Correct.
- `get_placement` try-acquire failure → warm skipped, `placement`
  stays None, snapshot renders without placement — same as the
  existing except-pass path. Correct.
- **Deliberately NOT changed:** the gather/dig blocks later in the
  function still use blocking `with ctx.rpc_lock:`. They run only
  when `_loop_paused` is True, so the planner cannot be ticking and
  cannot starve; a blocking acquire there only waits out a short
  poller collect. Out of scope; left alone.
- **No new untrusted input:** the new code parses nothing from the
  request. The flag is a daemon bool; the error detail is a fixed
  literal dict. `_error` signature use matches existing calls.
- **Behaviour change (flagged, not a bug):** contended fresh fetches
  now get fast 503 `COLLECT_IN_PROGRESS` instead of hanging until
  the collect finishes or the client times out; `?fresh=1` with a
  warm cache also fails fast under contention. New error code on
  this route — the coordinator should know; clients already handle
  503 `NO_SNAPSHOT` and retry. Never a stale snapshot labelled
  fresh (the 503 carries no snapshot).
- Stale-comment check: the surrounding comments about the placement
  warm and the `_derive_sites` cache still describe the code
  accurately. No comment was left describing the old blocking
  acquire. The module docstring / route docstring needed no change
  (no docstring on `snapshot()`).

## 3. `handler.py` + `routes_debug.py` — `/v1/debug/threads`

First agent's code, reviewed here (not written by me):

- Route registration is 2 lines (import + ROUTES entry), same
  pattern as every other route. Correct.
- Auth: `do_GET` enforces the bearer token (`handler.py:105-108`)
  before `_dispatch_safe` — the debug route goes through the same
  gate as every other route. Verified by reading the handler, not
  assumed. Thread stacks are low-sensitivity internals, and the
  endpoint is token-authenticated like the rest.
- Takes no lock (only `sys._current_frames` +
  `threading.enumerate`); read-only; `_MAX_FRAMES=40` caps each
  stack; `linecache.getline` returning "" is handled (line omitted).
  No lock is taken while walking frames, so the endpoint cannot
  wedge the planner the way the snapshot route did — it answered
  throughout repro2 while the planner was starved.
- `sorted(frames.items())` sorts by ident (int) — fine.
  `thread.native_id` — Python 3.8+, the repo runs 3.14. Fine.
- No untrusted input: no query parameters are read.
- Minor: the endpoint has no rate limit, same as every other debug
  route — consistent with the codebase, not a new pattern.

## 4. `tests/test_snapshot_first_tick_deadlock.py` — 7 tests

- Stub pattern copied from `test_snapshot_dig_site_cold_cache.py`
  (fake daemon/client/lock, `ServerContext`, real `snapshot()`).
  Fixtures are synthetic and documented as such; no game values are
  encoded, so the "fixtures grounded in live values" rule does not
  bite.
- Old-vs-new verified by stash: 4 fail / 3 pass on old code, 7 pass
  on the fix. The 3 that pass on old code are the ones that must
  (cache-hit, lock-free 200, flag-does-not-block-cached).
- Test 7 (dense-fetcher threading shape): planner acquires promptly;
  fetch-count bound > 50 in 1 s with a simulated 0.5 s collect. On
  fixed code the fetchers do thousands in 1 s; the bound is loose
  but discriminating (old code: planner never acquires, count ~2).
  Worker threads are daemon threads with a 5 s join timeout — on
  old code the test ends cleanly and the daemon thread lingers
  without blocking pytest exit.
- `token="x" * 32` — the route does not check auth (the Handler
  does); the token field is just part of the context fixture. Fine.
- Malformed-input coverage: the new code adds no request parsing,
  so there is no malformed-input surface to test beyond the existing
  `fresh` handling (unchanged).
- **Coverage gap:** the flag lifecycle has no offline test (§1).
  Nothing else new is untested.

## 5. Proof artifacts

- `repro2.py` / `fixproof.py` / `fixproof2.py` / `bringup.py` —
  scratch-only scripts, stdlib + harness imports, no game actions,
  no UI keystrokes. They stop fetchers, stop daemons, and exit
  cleanly (fixproof2's fetcher loop is bounded by the run's stop
  event).
- `*.summary.log` — trimmed evidence generated by a mechanical
  extractor (`trim-logs.py`, kept on the VM, not committed): every
  non-fetch line plus first/last 5 fetch lines plus exact status
  counts, with the raw file's size + line count in the header so the
  extract is auditable. Raw 12–25 MB logs retained in the worktree,
  uncommitted — **deliberately excluded from the commit** (100 MB of
  per-fetch END lines). The `*.out` files are stdout duplicates of
  the `.log` files — also excluded. `__pycache__` excluded.
- `*-threads.log` (144–588 KB) — full thread dumps, committed as
  the stack evidence for §2.
- `stack.json` (bringup schema) and `stack-teardown.json`
  (teardown-schema, recorded for the teardown) both committed — the
  two schemas differ, which is why the brief's "record it first if
  incomplete" step was needed. Noted in PROOF.md §8.

## 6. Branch / merge readiness

- Branch is 18 commits behind origin/main at push time; main has
  touched `daemon.py`, `routes_observe.py` and `handler.py` since
  the base (merged: hal-decider-bridge, hal-diary-writer,
  year-run-save-strategy, events-journal-parked-poller,
  poisoned-empty-areas-cache). **No rebase attempted** — the
  coordinator gates the merge and owns the rebase; a rebase now
  risks conflicts I would have to resolve and re-verify live with
  no instruction to do so. Stated in PROOF.md §9.
- `git status` shows exactly the intended set: `M daemon.py`, `M
  routes_observe.py`, `M handler.py`, `M STATE.md`, `??
  routes_debug.py`, `?? tests/test_snapshot_first_tick_deadlock.py`,
  `?? proof/planner-first-tick-deadlock/` (with the exclusions in
  §5). Nothing else modified; the VM main checkout was never
  touched.
- Suite green (7147 passed, 2 skipped, 13 deselected, 1544 subtests,
  240.31 s), ruff clean. `ruff format` not enforced (pre-existing
  files fail it too).
- Scratch stack torn down and verified down before this review was
  finalized (teardown `check` exit 0, pids gone, ports 8791/5006
  free, `:106` socket gone). Live daemon/fort untouched throughout.

## Verdict

**Ready to push.** One honest gap (flag lifecycle has no offline
test, proven live instead), one behaviour change to flag at merge
(new `COLLECT_IN_PROGRESS` 503 on the snapshot route), one rebase
decision deferred to the coordinator. No blockers.
