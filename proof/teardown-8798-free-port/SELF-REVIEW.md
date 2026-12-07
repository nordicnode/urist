# SELF-REVIEW — teardown-8798-free-port (pre-push gate)

Re-read the full diff as a critic, not as the author, before
pushing. Branch: `track/teardown-8798-free-port`, off
`origin/main` (`2fb721c`). One file changed:
`tests/test_teardown_scratch.py` (+129/−35). No production
code touched; no new public endpoints; no functions taking
untrusted input touched.

## Findings (all fixed in the diff)

1. **`test_round_trip` would have broken.** `_stack()` now
   allocates ephemeral ports, so the old two-call shape
   (`write_stack(_stack())`, compare against a fresh
   `_stack()`) would compare different ports and fail. Caught
   while making the edit; fixed to a single stack instance
   used for both write and compare. Verified by the suite
   (29 passed in the file, 7428 passed full suite, twice).
2. **Class docstring mentioned only 8798 after the widening.**
   Fixed to name both ports and both Phase 2 failures (one
   per half).
3. **Non-accepting stub did not reproduce the 8798 failure.**
   A stub that binds 8798 but never accepts fills its listen
   backlog; further connects time out and `port_free` treats a
   connect timeout as free — so the old test passed against it.
   This is a property of `port_free`, not a code bug, and the
   real daemon accepts; the control was redone with an
   accepting listener, which reproduces the failure exactly.
   Noted in PROOF.md §4 so nobody "re-proves" it with a
   non-accepting stub.
4. **`ruff format --check` flags the file.** Checked against
   `origin/main`: the origin file fails the format check too
   (same pre-existing spots: the `_SPEC` block, `_live()`,
   the malformed table). CI enforces only `ruff check`
   (`.github/workflows/lint.yml`), which passes. Deliberately
   did not reformat — a whole-file reformat would be noise on
   top of a focused fix.

## Checks with no findings

- **Untrusted input:** no parser, HTTP body coercion, or Lua
  JSON consumer touched. The new helpers take no input
  (`_bind_free`, `_free_port`); the sleeper string reads one
  env var (`URIST_TEST_LISTEN_FD`) that the test itself sets,
  and a missing/invalid value fails the child loudly, which
  the new `port_free` assertions catch.
- **Error paths:** the fake processes' failure mode is loud
  by construction (see above). `tearDown` closes parent
  socket copies defensively (`close()` on an already-closed
  socket is a no-op; the `OSError` guard is belt-and-braces).
- **Duplication:** `_bind_free` is defined once (moved to the
  top of the file so `_stack()` can use it); the e2e setUp
  and `_free_port` both use it. No duplicated blocks.
- **Stale comments/docs:** the e2e class docstring, the
  `_free_port` docstring, and the setUp comments all describe
  the new behaviour and cite the Phase 2 failures. The
  module docstring still describes the test accurately.
- **Scope:** the coordinator's widening is honoured — no
  hardcoded 8798/5013 remains as a port value anywhere in
  the file (remaining mentions are prose in comments/
  docstrings and the malformed-input string `"12345"`, a
  type check). The audit in PROOF.md §3 covers the other
  tests that name scratch-range ports (8780, 8799: strings/
  argparse only, not the collision class).
- **Fixtures grounded in reality:** the daemon cmdlines in
  the FakeProc tests use the same stack instance passed to
  `verify`, so cmdline port and recorded port cannot drift.
  `test_daemon_live_port_refused` keeps `--port 8766` in the
  cmdline while the stack port is ephemeral — the live-port
  refusal fires before the port-mismatch check, so the test
  still refuses on the live port (asserts `"8766"` in the
  reason).
- **No live impact:** the change is test-only; the helper
  `scripts/teardown_scratch.py` is untouched. The scratch
  stack is down (`check` rc=0, §6 of PROOF.md); nothing
  live was touched at any point (Mikey's machine asleep
  throughout).

## Gate verdict

**Pre-push review done, no open issues.** Suite green twice
(7428 passed, both runs), ruff clean, teardown verified.
Ready to push.
