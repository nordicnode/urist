# SELF-REVIEW — daemon-startup-zombie (pre-push gate)

Re-read the full diff as a critic before pushing.

## Untrusted input

- `/v1/health` JSON: `_is_daemon_health` requires a dict,
  `ok is True` (not truthy — `1` rejected, table-tested),
  and `daemon == "dfh/phase4"`, matching the real
  `routes_health.py` payload. Non-dict/list/str/int all
  rejected.
- Pid file contents: unchanged int parse; garbage removed.
- `/proc/<pid>/cmdline`: decoded with replace, tokenised;
  `--state-dir` extraction handles both forms, last wins
  (argparse semantics), empty `=` value does not fall back
  to the default dir. Relative values resolve against the
  process cwd, not ours. Both sides `resolve()`d, so
  symlinked state dirs compare equal.
- No new endpoints; no HTTP body / Lua JSON touched.

## Error paths

- Squatter port: start fails when the child exits, pid file
  removed, child reaped — no zombie, no false healthy.
- Health timeout with child alive: daemon deliberately NOT
  killed (cold starts exceed the wait; killing a
  nearly-healthy daemon is worse), pid file stays valid,
  message now says so. This is the one "failed start leaves
  a process" case that remains, by design and recoverable
  via status/stop.
- Ctrl-C during wait: rc 1, clear message, daemon + pid
  file left valid (daemon is in its own session).
- Pid-file write failure: child terminated, rc 1 — no
  untracked daemon.
- Stop: already-gone rc 0 + pid file removed;
  permission-denied rc 1 + pid file kept; wrong-state-dir
  pid never signalled.
- Daemon construction/start failure and normal exit remove
  only its OWN pid file. Known tiny race: check-then-unlink
  vs a successor writing in between — the successor would
  have to start within that window after this daemon already
  failed/exited; accepted, same class as the existing
  stale-removal paths.
- Unreadable cmdline (other user / no /proc) still falls
  back to `_pid_alive` (pre-existing conservative choice):
  start may refuse, stop may attempt SIGTERM and now
  reports PermissionError cleanly instead of tracebacking.
  On this platform (Linux, same-user daemon) cmdline is
  readable; the live wrong-state leg proved the check.

## Duplication / stale docs

- Health shape string `dfh/phase4` now in two places
  (`_is_daemon_health`, `_port_has_live_daemon`); the latter
  deliberately does not require `ok` (a daemon answering
  health owns the port regardless). Module docstring updated
  for the new stale definition and health-shape rule.
  AGENTS.md daemon paragraph still accurate ("dfh.py stop
  can claim no daemon running when the pid file is stale"
  remains true). README is user-facing and does not document
  pid-file internals; no change needed.

## Tests

- 10 new offline tests, all in `tests/test_dfh.py`, hitting
  the real functions with real child processes where the
  behaviour is process-shaped (wrong-state stop survival is
  a real sleeping fake-daemon process, not a mock kill).
- Fixtures grounded in live shapes: health mock corrected to
  the real payload; fake daemon cmdline now includes
  `--state-dir` as `_cmd_start`/systemd actually spawn it.
- Live legs before/after on scratch :124/5023/8799 in
  PROOF.md; teardown verified rc=0 + check rc=0.

## Verdict

No issues found beyond the documented timeout and
unreadable-cmdline choices above. Pre-push review done.
