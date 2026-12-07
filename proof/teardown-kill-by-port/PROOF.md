# PROOF — teardown-kill-by-port

## The job

`teardown_scratch.py teardown` only killed the RECORDED daemon
pid. A daemon restarted since the stack was recorded leaves a
live listener the teardown does not know: the
snapshot-endpoint-live-proof track hit exactly that on
2026-12-06 (recorded 45935, live 54876, first teardown rc=1
with port 8799 still listening, hand-SIGTERM after cmdline
verification). This track is the code fix: teardown now also
stops the process listening on a recorded port, after the same
cwd/cmdline verification as a recorded pid.

## What changed

- `scripts/teardown_scratch.py`
  - `port_listeners(stack, ports_map)` — `{role: [pid, ...]}`
    for processes listening on the recorded HTTP/RPC ports,
    excluding the recorded pids (the pid path stops those). A
    pid on both ports is listed under both roles.
  - `verify_port_listeners(stack, live, proc_root, ports_map)`
    — verifies each extra listener with `verify_pid` in the
    port's role (http -> daemon, df RPC -> DF): same
    cwd/cmdline/ports/display/live-marker discipline. Returns
    verified listeners to stop + refusal reasons; a refusal
    names the foreign pid AND its cmdline. A pid resolved once
    is not re-checked under the other role (`seen` set). A
    listener gone by re-check time is skipped, not an error.
  - `_cmd_teardown` — listener verification runs BEFORE any
    kill, so a foreign or live listener refuses the whole run
    (exit 3, nothing killed), exactly like a refused recorded
    pid. Verified listeners are then stopped per role via the
    existing `stop_one` (re-verifies immediately before the
    signal; SIGTERM + grace, then SIGKILL for the daemon;
    SIGKILL by PID for DF). A listener stop failure is a named
    survivor (exit 1). The loop restructure also means a role
    whose recorded pid is `None` still has its verified
    listeners stopped.
  - `check` is unchanged (it already reports the port
    listener). No new CLI flags; exit codes 0/1/2/3 keep their
    meanings. AGENTS.md's scratch-stack section was updated in
    the same change because "kills by PID only" became false.
- `tests/test_teardown_scratch.py` — 12 new tests (see below).
- `AGENTS.md` — scratch-stack section reworded (see above).
- `proof/teardown-kill-by-port/demo_bringup.py` — the live-demo
  bringup (adapted from the snapshot track's `bringup.py`).

## Tests

New tests, all in `tests/test_teardown_scratch.py`:

Fake-/proc unit (`TestPortListeners`, 9 tests):

1. same-stack daemon listener on the HTTP port -> stopped
2. same-stack DF listener on the RPC port -> stopped
3. foreign daemon listener (wrong state dir) -> refused,
   names pid + cmdline, nothing to stop
4. foreign DF listener (wrong cwd) -> refused, names pid +
   cmdline
5. live-marker daemon listener (cmdline `--port 8766`) ->
   refused as live, names 8766
6. live-state-dir daemon listener (`--state-dir /live/state`)
   -> refused as live
7. recorded pid holding its own port is not a listener
8. listener on an unrelated port is ignored
9. one pid on both recorded ports is resolved once (daemon,
   not then refused as a DF)

End-to-end, real processes / real `ss` / real signals
(`TestKillByPortEndToEnd`, 3 tests):

1. stale recorded daemon pid + live same-stack daemon
   listener -> teardown rc=0, listener dead, `check` rc=0
2. foreign listener on the HTTP port -> teardown rc=3, all
   three recorded processes survive, refusal names the pid
   and cmdline
3. live-marker listener (cmdline `--port 8766`) -> teardown
   rc=3, listener survives, refusal names 8766

Results:

- `tests/test_teardown_scratch.py`: **41 passed, 27 subtests
  passed** (29 baseline + 12 new).
- Full offline suite, exact AGENTS.md invocation:
  `.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and
  not TestCatalogLive and not TestDiagnoseLive and not
  TestSitesLive and not TestTasksLive and not TestWikiLive"` —
  **7465 passed, 2 skipped, 13 deselected, 1677 subtests
  passed in 332.10 s**.
- `ruff check` on the changed Python files: **all checks
  passed**.
- Pre-push self-review: `proof/teardown-kill-by-port/
  SELF-REVIEW.md` — no issues.

## Live scratch demonstration (the snapshot track's exact repro)

Real scratch stack, own display/ports only (other tracks'
:116/:118 stacks untouched throughout; live S2 on Mikey's
machine never involved):

- Bringup (`demo_bringup.py up`): Xvfb 72523 on `:121`, DF
  72543 (reused scratch copy
  `scratch/snapshot-endpoint-live-proof/df`, RPC 5014, save
  `region2-00125-04-01` loaded as-is, paused, dwarfmode,
  date 125-04-10, tick 112120), real daemon 72848 on HTTP
  8795 (this worktree's `dfh.py daemon`, loop paused, diary
  off), state dir
  `scratch/teardown-kill-by-port/state`. Stack recorded.
- Restart (`demo_bringup.py restart-daemon`): SIGTERM 72848
  (~60 s graceful stop), relaunch identical argv -> new
  daemon **73664**, healthy on 8795. Stack still records
  72848 — the stale-pid setup.
- **Old code** (HEAD version of the script, run from a temp
  copy, same stale stack file): `daemon pid 72848: already
  gone`, DF SIGKILLed, Xvfb SIGTERMed, then **`http port 8795
  STILL LISTENING` — rc=1**. Survivor verified alive:
  pid 73664, `dfh.py daemon --port 8795 --df-port 5014
  --display :121 --state-dir .../teardown-kill-by-port/state`,
  listening on 127.0.0.1:8795. The 2026-12-06 failure,
  reproduced exactly.
- **New code** (same stale stack file, DF/Xvfb already gone):
  `daemon: pid 73664 listens on the recorded port — verified
  as this stack's daemon, will stop it too`, then `daemon pid
  73664: SIGTERM, exited gracefully` — **rc=0**, all pids
  gone, ports 8795/5014 free, `:121` socket gone.
- `teardown_scratch.py check` after: **rc=0, stack DOWN**.

## Teardown verification

- Demo stack: Xvfb 72523, DF 72543, daemon 72848 (stale) +
  survivor daemon 73664 — all gone-confirmed (`ps` empty for
  each pid), ports 8795/5014 free (`ss` empty), `:121`
  socket gone, `check` rc=0.
- No other stack touched: the :116 stack (DF 73077, daemon
  73447 on 8801) and :118 stack (DF 71043, daemon 73623 on
  8802) were still running at the end of this track's work.
- The temp old-code copy (`scripts/teardown_scratch_old.py`)
  was deleted after the demo; it is not part of the change.
- This track started no other scratch stack. (Unit/e2e test
  processes are torn down by their own `tearDown`.)
