# SELF-REVIEW — run-end-pause-verify (pre-push gate)

Diff re-read as critic: `scripts/m1_driver.py`,
`tests/test_m1_driver_helpers.py`, `tests/test_m1_driver_resume.py`,
`proof/run-end-pause-verify/{start_scratch,demo}.py`, PROOF.md.

## Checklist (AGENTS.md pre-push gate)

- Untrusted input validation: `verify_exit_pause` treats the
  `/v1/pause` body as untrusted — only a dict with a real bool
  `paused` is evidence; `None`/`"true"`/`1`/`{}`/non-dict are
  `unverifiable`, pinned by a malformed-input table test.
  `budget_s` is validated (positive finite number, bool refused)
  with its own table. Error text is truncated to 200 chars
  before printing.
- Error paths end the right thing: verification never raises
  into `main()`'s finally (transport errors become the
  `unverifiable` verdict); the exit quicksave still runs only on
  `rc == 0 and verified_paused`; rc 0 + unverified pause → 1;
  an already non-zero rc (pre-flight refusal 2, dead fort 1) is
  preserved, not masked. Resume refusal stays exit 2 with the
  verdict named. No new endpoint, so no new offline endpoint
  test is owed; the new helper and the `main()` contract both
  have offline tests.
- No duplicated blocks: one `verify_exit_pause` now serves
  run-end and resume; one `PAUSE_TIMEOUT_S` serves pre-flight,
  resume, and run-end (the drift that caused this gap).
- Stale comments/docs: module docstring no longer claims
  "never exits with the game running"; `set_paused` comment
  updated (the write does wait on `rpc_lock`); collect-hold
  numbers updated with this track's 31.9–79.7 s measurement.
  README untouched (driver-internal guard, no user-facing
  behaviour change beyond the exit message/status, which the
  docstring now states).
- Guards not weakened: pre-flight fresh-read/drink/citizens/
  loop checks untouched; daemon loop never resumed; quicksave
  gate unchanged. The only contract change is deliberate and
  brief-directed: warn-only → distinct verdict + rc 1 on a
  successful run with an unverified pause. `eval_run` treats a
  non-zero driver rc as infrastructure failure and reloads the
  anchor before rerunning — the right response to a
  possibly-running fort.
- Budget bound: a wedged daemon holds the exit at most
  `PAUSE_VERIFY_BUDGET_S` (180 s) for the pause sequence; each
  call gets only the remaining time (fake-clock test pins the
  timeouts `[120, 61, 31, 30]`). A working write waiting out an
  ~80 s collect plus a read behind a poller collect stays
  inside the budget; if it ever does not, the verdict is an
  honest `unverifiable` + rc 1, never a false verified.
- Live proof honesty: the young-fort stack could not starve the
  old read (9.0 s collect) and that is stated in PROOF.md, not
  hidden; the mature-fort legs show the old 15 s read timing
  out twice inside real collects and the new verification
  succeeding inside a 49.16 s collect. `verified_unpaused` is
  offline-pinned only, stated as such.
- Scratch discipline: stack recorded before daemon start,
  re-recorded with the daemon pid, torn down and `check`-verified
  (rc 0 both), ports/display/pids independently confirmed free.
  Live S2 and Mikey's machine untouched; no model calls.

## Findings

None blocking. One judgement call for the coordinator: the
rc 0 → 1 change on unverified pause supersedes the parked
`track/m1-pause-verify` proposal's warn-only contract — that is
the brief's "make the outcome honest" requirement, and the
merge gate is where it gets accepted or sent back.
