# SELF-REVIEW — dfh-status-health (pre-push gate)

Re-read the full diff as a critic before pushing.

## Checks

- **Untrusted input**: `/v1/health` JSON is untrusted (any
  local process can squat the port). `_classify_status_health`
  validates shape (`_is_daemon_health`: dict, `ok is True`,
  `daemon == "dfh/phase4"`), pid type (int, not bool),
  state_dir type (non-empty str). Found in review:
  `Path(...).resolve()` on a claimed state_dir with an
  embedded null byte raises `ValueError`, and a symlink loop
  raises `RuntimeError` — both now caught and treated as
  failed identity, with a null-byte case added to the
  malformed-identity table. Non-dict JSON (list/str/int) is
  reported as squatter `response`, never indexed.
- **Error paths**: nothing answering → `health:null`,
  rc 1 (unchanged). Foreign/squatter → `ok:false`, rc 1,
  `control:null` (control is not even fetched, so a foreign
  daemon's counters can never be dressed up as this one's,
  and status makes one fewer request to a squatter). Own
  daemon → rc 0 only with a live pid file too; identity-
  matching health without a pid file is `health.ok:true` +
  `running:false` + rc 1, each field honest separately.
- **Identity semantics**: state_dir match is the identity;
  pid cross-check applies only when the pid file names a
  live own daemon (already cmdline-verified by `_read_pid`).
  That covers the stale-config-port case (own daemon running
  elsewhere, port owned by another daemon) without breaking
  systemd-started daemons that have no pid file. A
  pre-identity daemon reports foreign until restarted —
  deliberate: ownership unprovable is not ownership. Deploy
  restarts the daemon anyway; noted in PROOF.md.
- **Health route**: `pid`/`state_dir` added to the
  unauthenticated payload. Bind is 127.0.0.1 only and the
  same facts are in `/proc/<pid>/cmdline` for any local
  caller; no token or journal data exposed. A daemon fake
  without a real path reports `state_dir:null` (isinstance
  check), never a stringified mock — pinned by test.
- **Consumers**: health consumers read named fields
  (`ok`, `df_reachable`, tick-watch); two additive fields
  break nothing. `_wait_healthy`/`_port_has_live_daemon`
  unchanged — start still refuses any daemon-shaped answer
  on the port, which is correct for start. Status report
  shape unchanged (`daemon_pid/running/health/control/auth/
  token_file`); only `health` contents and the rc rule got
  stricter. Anything parsing `health.ok` now gets the truth.
- **Duplication/stale docs**: classifier sits beside
  `_is_daemon_health` and reuses it; dfh.py module docstring
  and docs/DAEMON.md health row updated in the same change.
- **Offline tests for new surface**: classifier + status
  legs in `TestStatusHealthIdentity` (incl. malformed
  table), health identity fields in `tests/test_server.py`.
  Live legs in PROOF.md cover own/foreign/squatter/old-code.

## Findings

One, fixed in review: null-byte/symlink-loop crash in
identity resolution (above). No other issues.
