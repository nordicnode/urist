# PROOF — ra3-advance-clock (RA-3)

## Verdict: ALREADY-FIXED (live-proved end to end; tests added)

RA-3 was reopened because the fix (commit `8803455`, 2026-11-26)
was proven only by a commit reference: no live run showed a DF
death during clock advance ending the driver cleanly. That proof
now exists (below), on current main `52233c8`. No production code
changed — inventing a retry/redesign would contradict RA-3's own
bar ("a DF death should end the run cleanly") and risk a
double-advance: a transport failure mid-slice is ambiguous (the
slice may have run server-side), so re-posting it could advance
the fort past the window. The one real gap found was coverage:
no offline test pinned any of the three call sites. Four tests
added, fixtures grounded in the live-observed exceptions.

## Audit map (current main)

- `scripts/m1_driver.py:1678` — `M1Driver._advance_clock`. It does
  **not** catch transport failures: the slice POST at
  `scripts/m1_driver.py:1745`
  (`daemon.post("/v1/control/advance-clock", ...)`) propagates.
  Slices that landed before the failure are already logged
  (`clock_advance_slice`); the failed advance writes **no**
  `clock_advance` summary, so no record claims a reached tick
  that was never read back. (The stuck-clock advance check at
  :1812 is separately caught and logged `advance_error`.)
- Server side: `src/dfagent_harness/server/routes_events.py:150`
  `advance_clock` holds `rpc_lock` across unpause/sleep/re-pause;
  any RPC failure (incl. DF dying during the sleep, surfacing in
  the finally re-pause) returns HTTP 503 `RPC_ERROR`
  "advance-clock failed: {exc}" (:243).
- Client side: `DaemonClient._req` (`scripts/m1_driver.py:528`)
  turns an HTTP error into
  `RuntimeError("POST /v1/control/advance-clock -> HTTP 503: …")`
  (:540); a dead daemon raises `urllib.error.URLError`
  (connection refused) unwrapped.
- All three callers in `run()` wrap the advance identically —
  log `run_end` "game unreachable during clock advance: {exc}",
  return 1:
  - noop tick: `scripts/m1_driver.py:2243`
  - model-failure tick: `scripts/m1_driver.py:2265`
  - normal tick: `scripts/m1_driver.py:2488`
- `main()`'s finally still runs `verify_exit_pause`; with DF dead
  it reports the distinct `unverifiable` warning and keeps rc 1
  (no exit quicksave on a dead/unverified game).

So today, on a mid-advance transport failure: the exception
propagates out of `_advance_clock`, the run ends cleanly with
rc 1 and a named `run_end`, no further snapshot/decision is
recorded (no phantom tick), and the failure is visible in the
run log and on stdout. A transient failure is not retried —
deliberately, per the ambiguity above; the run is resumable
(`--resume`) after the stack is restored.

## Live proof (VM scratch :128 / RPC 5027 / HTTP 8803)

Stack: own DF copy at `scratch/ra3-advance-clock/df` (rsync of
the main DF tree minus saves, clean base
`region2-00125-04-01`, `remote-server.json` port 5027), Xvfb
:128 (pid 43378), DF pid 43392, daemon HTTP 8803 pid 44170, own
state dir (loop paused, diary off, decider rule). Recorded at
startup with `teardown_scratch.py record`
(`scratch/ra3-advance-clock/stack.json`). Live S2 and Mikey's
machine never touched; no model calls (`--noop`).

`demo.py` legs (raw JSONL + `demo-result.json` in the scratch
dir):

1. **Healthy advance** — `--noop --window 150 --max-ticks 5`:
   rc 0, 5 ticks, `clock_advance` summaries each tick (first:
   101323 -> 101453, +130, 2 slices), `run_end` "max_ticks
   reached", exit pause verified PAUSED, exit quicksave ok.
2. **DF killed mid-advance** — `--noop --window 2000`: after 2
   slices landed (102269 -> 102297 -> 102350) the scratch DF
   (pid 43392, cwd verified as the scratch DF dir) was SIGKILLed.
   Driver exited **0.2 s after the kill, rc 1, no traceback**,
   log kinds exactly `[run_start, preflight_fresh, wealth,
   start_tick, snapshot, noop_tick, clock_advance_slice,
   clock_advance_slice, run_end]`, `run_end` reason:
   `game unreachable during clock advance: POST
   /v1/control/advance-clock -> HTTP 503: {"error": {"code":
   "RPC_ERROR", "message": "advance-clock failed: connection
   closed by server while reading 8 bytes (0 received)", …}}`.
   No `clock_advance` summary, **zero records after run_end**.
   Exit path printed the unverifiable-pause warning (pause read
   503, RPC connection refused) and kept rc 1.
3. **Direct POST, DF dead / daemon up**: `RuntimeError: POST
   /v1/control/advance-clock -> HTTP 503: {…"advance-clock
   failed: could not connect to DFHack RPC at 127.0.0.1:5027:
   [Errno 111] Connection refused"…}`.
4. **Direct POST, daemon stopped** (pid 44170, cmdline verified,
   SIGTERM): `URLError: <urlopen error [Errno 111] Connection
   refused>`, reason `ConnectionRefusedError`.

`DEMO-OK`.

## Tests added

`tests/test_m1_driver_advance_clock_transport.py` (4 tests):
noop / normal / model-failure call sites each end rc 1 with
`run_end` last and exactly snap0+1 snapshots taken (no phantom
tick), using the verbatim live exceptions above (mid-advance
shape: one slice lands 102269 -> 102297, then the failure);
plus `_advance_clock` propagating with the landed slice logged
and no summary. Focused run: **4 passed**.

## Suite / lint / teardown

- Full offline suite, exact AGENTS.md invocation (main-checkout
  venv, run in this worktree): **7738 passed, 2 skipped, 13 deselected, 1749 subtests passed in 321.59 s**.
- Ruff: `ruff check tests/test_m1_driver_advance_clock_transport.py
  proof/ra3-advance-clock/start_scratch.py
  proof/ra3-advance-clock/demo.py` — all checks passed.
- Teardown: `teardown_scratch.py teardown --stack
  scratch/ra3-advance-clock/stack.json` — **rc 0**, stack DOWN
  (daemon 44170 and DF 43392 already gone — killed by the demo
  legs; Xvfb 43378 SIGTERM, exited; ports 5027/8803 free,
  :128 socket free). `check` also rc 0.
- Pre-push self-review: `SELF-REVIEW.md` beside this file.
