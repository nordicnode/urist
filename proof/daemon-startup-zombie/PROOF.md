# PROOF — daemon-startup-zombie

## The job

HANDOVER Known gaps / GLM proof finding 7: "a daemon that fails
to start leaves a zombie + stale `daemon.pid`, and `dfh start`
then refuses."

First finding: the main Dec-5 fix (9c7295b, "dfh: stale pid
files can no longer block a start") is already in main
(b9c8674) — dead/zombie/wrong-process/unparseable pid files are
removed, the health wait fails fast and reaps the child, and
start refuses a port already answering as a dfh daemon. This
track reproduced what remained, live, and fixed the residual
holes:

A. **Non-daemon squatter = false healthy + stale pid.** The
   health wait accepted ANY JSON from `/v1/health` and checked
   health before polling the spawned child. A non-daemon HTTP
   server on the port answering `{"ok": true}` made `dfh start`
   report "healthy" while its own child died at bind, leaving
   `daemon.pid` naming the dead child.
B. **Other-state-dir daemon pid trusted.** `_pid_is_dfh_daemon`
   only checked the cmdline named dfh.py + daemon, not WHICH
   state dir. A pid file naming another state dir's healthy
   daemon made `dfh stop` SIGTERM that healthy daemon and left
   its own state dir's pid file stale.
C. **Foreground daemon startup failure left its pid file** when
   the `dfh start` parent was no longer waiting (timeout /
   Ctrl-C), plus adjacent edges: pid-file write failure orphaned
   the child, Ctrl-C during the health wait tracebacked, and
   `dfh stop` tracebacked on PermissionError.

## What changed

- `scripts/dfh.py`
  - `_is_daemon_health`: only the real shape
    (`{"ok": true, "daemon": "dfh/phase4"}`) counts as health.
  - `_wait_healthy`: polls the spawned child BEFORE the health
    check and again after a healthy answer; squatter JSON is
    never health.
  - `_pid_is_dfh_daemon(pid, state_dir)` /
    `_cmdline_state_dir`: cmdline must be `dfh.py daemon`
    (adjacent tokens) and its `--state-dir` (both forms, last
    wins, relative resolved against the process cwd, absent =
    default state dir) must resolve to this state dir, else
    the pid file is stale. `_read_pid` passes the state dir, so
    start/status/stop all get the check; stop never kills
    blindly.
  - `_remove_own_pid_file`: the foreground daemon removes
    `daemon.pid` on construction/startup failure and on exit,
    only when it names its own pid (never a successor's).
  - `_cmd_start`: pid-file write failure terminates the child
    instead of orphaning it; Ctrl-C ends the wait with a clear
    message and leaves the valid pid file; health-timeout
    message states the daemon is still running (not killed —
    a cold start can exceed the wait, and status/stop keep
    working on the valid pid file). Log fh closed after spawn.
  - `_cmd_stop`: ProcessLookupError = already gone (pid file
    removed, rc 0); PermissionError = reported, rc 1, pid file
    kept. No tracebacks.
- `tests/test_dfh.py` — 10 new tests
  (`TestStartupZombieResidual`): other-state-dir pid stale +
  untouched, wrong-state stop never kills, cmdline state-dir
  forms, health-shape malformed table, squatter JSON never
  healthy, dead child beats daemon health, own-pid removal
  only-own, daemon start failure removes own pid, Ctrl-C
  leaves daemon + pid file, stop permission-denied. Existing
  fake-daemon helper now passes `--state-dir` (real child
  shape); the healthy-wait mock now returns the real health
  shape (fixture-reality rule).
- `proof/daemon-startup-zombie/demo.py` — the live legs below.

## Tests

- `tests/test_dfh.py`: **48 passed, 18 subtests passed**
  (38 baseline + 10 new).
- Full offline suite, exact AGENTS.md invocation:
  `.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and
  not TestCatalogLive and not TestDiagnoseLive and not
  TestSitesLive and not TestTasksLive and not TestWikiLive"`
  (main-checkout venv, run in this worktree) — **7696 passed, 2 skipped, 13 deselected,
  1717 subtests passed in 324.91 s**.
- `ruff check scripts/dfh.py tests/test_dfh.py
  proof/daemon-startup-zombie/demo.py`: **all checks passed**.
- Pre-push self-review: `SELF-REVIEW.md` beside this file.

## Live proof (VM scratch :124 / RPC 5023 / HTTP 8799)

Stack: own DF copy at `scratch/daemon-startup-zombie/df`
(rsync of the main DF tree minus saves, clean base
`region2-00125-04-01` copied in, `remote-server.json` port
5023), Xvfb :124 pid 53586, DF pid 53600, loaded
`dwarfmode/Default`, date 125-04-01, paused, tick 101323.
State dir `scratch/daemon-startup-zombie/state`
(loop_paused, diary off), second state dir `other-state`.
Stack recorded at startup with `teardown_scratch.py record`
(daemon pid added by re-record once healthy: 54292).
Live S2 (Mikey's machine) never touched.

Before the fix:

1. Squatter on 8799 answering `{"ok": true}` (pid 53668):
   `dfh start` → **rc=0 in 0.7 s, "dfh: healthy"** (from the
   squatter), daemon.pid=53678; the child then died
   (`failed to start: [Errno 98] Address already in use`),
   leaving **daemon.pid=53678, proc gone** — stale.
2. Retry after killing the squatter: rc=0, healthy daemon
   53693 (the Dec-5 stale-pid recovery working), health
   `daemon: dfh/phase4`, DF 0.47.05 / DFHack 0.47.05-r8.
3. Wrote 53693 into `other-state/daemon.pid`;
   `dfh stop --state-dir other-state` → **rc=0, "daemon
   (pid 53693) stopped" after 70.4 s** — the healthy daemon
   was killed by the wrong state dir, and
   `state/daemon.pid=53693` was left stale (proc gone,
   health connection refused).

After the fix (same stack, same demo legs):

1. Squatter leg: `dfh start` → **rc=1 in 4.9 s, "daemon
   exited during startup (exit code 1)"**, daemon.pid
   **absent**, child 54265 reaped (`/proc/54265` gone — no
   zombie). Daemon log: bind Errno 98 as before.
2. Retry: rc=0 in 43.1 s, healthy daemon **54292**,
   health `ok: true, daemon: dfh/phase4, df_reachable: true`,
   version 0.47.05 / 0.47.05-r8. `dfh status` rc=0,
   running true, save_dir region2-00125-04-01, loop paused.
3. Wrong-state leg: wrote 54292 into
   `other-state/daemon.pid`; `dfh stop --state-dir
   other-state` → **rc=1 in 0.7 s, "no daemon running
   (stale pid file removed)"**; other-state pid file gone,
   **healthy 54292 untouched** (proc state S, health ok
   before and after, same pid).

## Teardown verification

`teardown_scratch.py teardown --stack
scratch/daemon-startup-zombie/stack.json` → rc=0: daemon
54292 SIGTERM exited gracefully, DF 53600 SIGKILLed, Xvfb
53586 SIGTERM exited, "stack 'daemon-startup-zombie' is DOWN
(all pids gone, ports free)". `check` → rc=0, all three pids
down. Independently: ports 8799/5023 free, `/tmp/.X11-unix/
X124` gone, `ps -p 54292,53600,53586` empty, and
`state/daemon.pid` absent after the graceful exit (the
daemon's own-pid cleanup). Stack file:
`scratch/daemon-startup-zombie/stack.json` (gitignored
scratch, kept with the worktree).
