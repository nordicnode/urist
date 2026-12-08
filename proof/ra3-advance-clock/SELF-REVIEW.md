# SELF-REVIEW — ra3-advance-clock

Diff re-read as critic before push. Changed files only:
`tests/test_m1_driver_advance_clock_transport.py` (new),
`proof/ra3-advance-clock/{start_scratch,demo}.py`, `PROOF.md`,
`SELF-REVIEW.md`. No production code, no HANDOVER.md, no README
(no user-facing behaviour changed).

- Error paths: the tests pin the existing contract at all three
  `_advance_clock` call sites (noop / model-failure / normal):
  rc 1, `run_end` last, no extra snapshot. The model-failure leg
  uses the daemon-dead URLError shape; the other two the
  DF-dead HTTP 503 RuntimeError shape. Both fixtures are
  verbatim from the live scratch legs (request_id is the only
  per-call field, kept as observed).
- Untrusted input: no new parsing. The stub daemon asserts the
  advance path is the only POST, so a future call-site change
  that posts elsewhere fails loudly instead of passing silently.
- No duplicated production blocks; the test harness follows the
  established stub-daemon pattern (test_m1_driver_stall_counter)
  rather than inventing a new one. `_assert_clean_end` is shared
  by the three call-site tests.
- Stale comments/docs: none touched. PROOF.md states the
  no-retry decision and why (mid-slice failure is ambiguous;
  re-posting risks double-advance), so a future reader does not
  "fix" it into a retry without facing that argument.
- Offline coverage: the new tests are offline (no game, no
  network) and run under the exact AGENTS.md invocation; they
  are not `*_live.py` and not in a deselected live class.
- Live proof honesty: leg 2 kills DF after slices land, i.e.
  genuinely mid-advance, not before the first POST. The absent
  `clock_advance` summary on failure is reported as observed
  behaviour, not dressed up as a feature.
- Scratch hygiene: stack recorded at startup, torn down rc 0,
  check rc 0, ports/display free. Demo kills were by PID after
  cwd (DF) / cmdline (daemon) verification; no bare pkill.
  `./dfhack` only, via start_scratch.py.
- Findings: none blocking. One noted behaviour, not changed:
  `run_end` on this path carries no `tick` field (the reason
  string carries the transport error; the last landed slice
  carries the last verified tick). Adding a tick would mean
  threading `reached` through the exception — production change
  beyond RA-3's bar; flagged here for the coordinator instead.
