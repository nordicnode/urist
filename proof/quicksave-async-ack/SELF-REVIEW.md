# quicksave-async-ack — pre-push self-review

Reviewer: Buffy (author), re-read of the full diff as a critic, 2026-12-06.

## Change under review

3 files, +244/−26 (plus this proof dir):

- `src/dfagent_harness/daemon.py` — `request_quicksave()` (worker +
  dedupe), `_quicksave_worker_main()`, `quicksave_status()`,
  `status()` exposes `quicksave`, `stop()` joins an in-flight endpoint
  save before the stop-time save and skips the stop-time save while one
  is running; thread-start failure is state `error`.
- `src/dfagent_harness/server/routes_events.py` — the route returns the
  async ack (`accepted/state/already_running/took_ms`) instead of
  running the save under `rpc_lock` in the request.
- `tests/test_daemon.py` — async/dedupe, worker-error, start-failure,
  endpoint-returns-before-save, and the updated lock-holding test.

## Critical checks

- **Untrusted input:** none. The route takes no body/query and parses
  nothing; the worker's inputs are the daemon's own. No new malformed-
  input table is owed.
- **Error paths end the right thing:**
  - worker save raises → state `error` + `daemon_error` journal row
    (tested);
  - worker thread never starts → state `error`, `finished_at` set, the
    route 503s (tested with `threading.Thread.start` patched to raise) —
    found in this review; the pre-review code left the status reading
    `running` forever;
  - a second request while alive → `already_running: true`, no second
    save (tested);
  - `stop()` while a save is in flight → join (150 s bound); if still
    alive, the stop-time save is skipped and `daemon_error` names it
    (code path, bounded by the stop budget).
- **Lock identity:** the worker takes `self.lock`; `create_server(lock=
  self.lock)` makes that the server's `rpc_lock` (`daemon.py:8014`
  comment, checked against `server/factory.py`). The save still blocks
  every concurrent RPC reader; `/v1/health` answers `busy` without an
  RPC read (live: busy true for the whole 14.4 s save).
- **No duplicated blocks / stale comments:** the old synchronous route
  body is replaced, not left beside the new one. The route comment says
  the save runs on the worker and is pollable at
  `/v1/control/daemon -> quicksave`, which is true.
- **New public behavior has an offline test that hits it:** yes — the
  endpoint test drives the real handler over HTTP (fake daemon with a
  blocking worker) and asserts the POST returns 200 before the save
  releases the lock; the daemon tests cover dedupe/error/start-failure.
- **Docs:** HANDOVER row added in the same merge (branch commit); the
  proof doc carries the live numbers and limits. No catalog change, so
  the compact pin is untouched (route strings are not catalog entries).

## Findings

1. **FIXED (this review):** a `threading.Thread.start()` failure left
   `_quicksave_state = "running"` with no worker, so the status lied.
   Now caught, state `error`, `finished_at` set, exception re-raised to
   the route (503); regression test added.
2. **Residual, accepted:** a save longer than `_quicksave_if_due`'s own
   internal poll budget still ends as the pre-existing honest failure
   (state `error`, journaled); this change does not alter that budget.
3. **Residual, accepted:** the stop join is bounded at 150 s; a worker
   still alive then is reported and the stop-time save is skipped. That
   is the documented "never two saves behind one lock" choice.

## Gate

- Focused: `pytest tests/test_daemon.py -q -k quicksave` → **38 passed**.
- Full offline, exact AGENTS invocation (this worktree):
  **6861 passed, 2 skipped, 13 deselected, 1506 subtests** (211 s).
- Ruff on the changed files: **clean**.
- Live proof: `proof/quicksave-async-ack/PROOF.md` — ack 0.001 s, save
  14.4 s, `already_running` for a second request, health busy during,
  clean after, dated backup on disk.
- Catalog: unchanged (no catalog input changed).
