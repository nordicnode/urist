# PROOF — dfh-status-health

## The job

HANDOVER known gap (zombie-track finding): `dfh status`'s
`health` field reflects whatever answers on the configured
port, even from another state dir's daemon (SD2 status showed
`health.ok:true` from the SD1 daemon while correctly
reporting `running:false`). Checked current main first
(093e9cb): not fixed — `_cmd_status` relayed the raw
`/v1/health` answer (and `/v1/control/daemon`) from the
configured port with no shape or identity check, and the
health payload carried no identity to check against.

## What changed

- `src/dfagent_harness/server/routes_health.py` — `/v1/health`
  now carries the answering daemon's identity: `pid`
  (`os.getpid()`) and `state_dir` (the daemon's state dir, or
  `null` when no daemon object supplies a real path — never a
  stringified fake). Localhost-only bind; a local caller can
  read the same from `/proc/<pid>/cmdline`.
- `scripts/dfh.py` — `_classify_status_health(resp, pid,
  state_dir)`: status only reports `health.ok:true` for this
  state dir's own daemon — real health shape
  (`_is_daemon_health`, the daemon-startup-zombie check) plus
  identity (answering `state_dir` resolves to this state dir;
  when the pid file names a live daemon, the answering `pid`
  must match it too, so a stale config port pointing at
  another daemon cannot pass). A daemon-shaped answer failing
  identity reports `ok:false, foreign_daemon:true` with an
  error naming both state dirs (fields kept for diagnosis);
  any other JSON reports `ok:false, foreign_daemon:false`
  (non-daemon squatter). `control` is only fetched once the
  answering daemon is proven own. Exit 0 iff pid file names a
  live own daemon AND health is own (before: pid + any JSON).
  No pid file but health identity matches this state dir
  (e.g. systemd-started daemon): `health.ok:true`,
  `running:false`, rc 1 — each field honest on its own.
  A pre-identity (old-code) daemon's health cannot prove
  ownership, so it reports foreign until the daemon is
  restarted on the new code (the normal deploy restart).
- `tests/test_dfh.py` — `TestStatusHealthIdentity` (7 tests):
  own ok, foreign state dir, pid mismatch, no-pid-file own
  identity, squatter, nothing answering, malformed-identity
  table (pid str/bool/None/missing, state_dir
  None/empty/int/list/null-byte/missing, pre-identity shape,
  non-dict JSON).
- `tests/test_server.py` — health carries `pid` +
  `state_dir:null` with no daemon, and the daemon's real
  state dir when one is supplied.
- `docs/DAEMON.md` — health row documents the identity fields
  and the status rule.
- `proof/dfh-status-health/demo.py` — the live legs below.

## Tests

- `tests/test_dfh.py tests/test_server.py`: **159 passed,
  95 subtests passed** (final code, after the null-byte
  guard; an earlier run under scratch-stack load had one
  fake-daemon timing failure in
  `test_read_pid_other_state_dir_daemon_is_stale`, which
  passes alone in 0.59 s and in the final run).
- Full offline suite, exact AGENTS.md invocation
  (main-checkout venv, run in this worktree):
  `.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive
  and not TestCatalogLive and not TestDiagnoseLive and not
  TestSitesLive and not TestTasksLive and not
  TestWikiLive"` — **7711 passed, 2 skipped, 13 deselected,
  1730 subtests passed in 338.36 s**. (The null-byte guard
  landed while this ran; the touched files were re-run
  green on final code per the line above — the guard only
  touches `_classify_status_health`.)
- `ruff check scripts/dfh.py
  src/dfagent_harness/server/routes_health.py
  tests/test_dfh.py tests/test_server.py
  proof/dfh-status-health/demo.py`: all checks passed.
- Pre-push self-review: `SELF-REVIEW.md` beside this file.

## Live proof (VM scratch :124 / RPC 5023 / HTTP 8799)

Stack: own DF copy at `scratch/dfh-status-health/df` (rsync
of the main DF tree minus saves, clean base
`region2-00125-04-01` copied in, `remote-server.json` port
5023), Xvfb :124 pid 8012, DF pid 8028, loaded
`dwarfmode/Default`, date 125-04-01, paused, tick 101323.
Two state dirs, both configured HTTP 8799 / RPC 5023 /
:124, `loop_paused`, diary off: `state` (SD1) and
`other-state` (SD2). Stack recorded at startup with
`teardown_scratch.py record` (daemon pid re-recorded on each
start: 8123, then 9368). Live S2 (Mikey's machine) never
touched.

Before the fix:

1. Squatter on 8799 answering `{"ok": true}` (pid 8116), no
   daemon: `dfh status --state-dir state` → rc=1,
   `running:false`, **`health: {"ok": true}`** and
   **`control: {"ok": true}`** — squatter JSON relayed as
   health and control.
2. `dfh start` on SD1 → healthy daemon 8123, health
   `daemon: dfh/phase4`, DF 0.47.05 / DFHack 0.47.05-r8,
   `df_reachable:true`. Status SD1 → rc=0, running:true,
   health.ok:true, control counters present.
3. Status SD2 (same port, no daemon of its own) → rc=1,
   `daemon_pid:null, running:false`, but
   **`health.ok:true`** with SD1's full health payload — the
   reported bug, reproduced exactly.

After the fix (same stack):

4. New `dfh status` against the still-running pre-fix daemon
   8123: SD1 and SD2 both rc=1, `health.ok:false,
   foreign_daemon:true`, error naming `pid None, state_dir
   None` vs the queried state dir, `control:null` — an
   old-code daemon cannot prove ownership, reported honestly
   instead of trusted.
5. Restarted SD1 on the fixed code (stop rc=0, start healthy,
   daemon 9368): `/v1/health` now carries `pid:9368` and
   `state_dir: .../scratch/dfh-status-health/state`.
   Status SD1 → rc=0, running:true, health.ok:true with
   identity, control present. Status SD2 → rc=1,
   running:false, **`health.ok:false,
   foreign_daemon:true`**, error: "health answered by a
   daemon for a different state dir (pid 9368, state_dir
   '.../state'), not this state dir (.../other-state)",
   `control:null`.
6. Stopped SD1 (rc=0), squatter `{"ok": true}` on 8799
   (pid 10097): status SD1 → rc=1, `health.ok:false,
   foreign_daemon:false`, error "port answered /v1/health
   but not as a dfh daemon", squatter body kept under
   `response`, `control:null`.

## Teardown

`teardown_scratch.py teardown --stack
scratch/dfh-status-health/stack.json` → rc=0: daemon 9368
already gone (stopped in leg 6), DF 8028 SIGKILLed, Xvfb
8012 SIGTERM exited, "stack 'dfh-status-health' is DOWN (all
pids gone, ports free)". `check` → rc=0, all three pids
down. Verified by hand: no listener on 8799/5023,
`/tmp/.X11-unix/X124` gone, pids 8012/8028/8123/9368 all
gone. Stack file:
`scratch/dfh-status-health/stack.json` in this worktree.
