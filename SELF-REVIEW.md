# SELF-REVIEW — scratch-teardown-reliability (pre-push gate)

Re-read the full diff as a critic, 2026-12-06 ~12:55 PT.
Files: `AGENTS.md` (+41 lines), `scripts/teardown_scratch.py`
(new, ~600 lines), `tests/test_teardown_scratch.py` (new,
~450 lines), `PROOF.md` (new).

## Checks

- **Untrusted input:** the stack file is parsed JSON from a
  track-written file — `validate_stack` enforces shape (object,
  required keys, non-empty strings, display regex, port ranges,
  positive-int-or-null PIDs, at least one PID) and refuses live
  markers in the recorded values before any PID is looked at.
  Malformed-input table in the tests covers non-dict, missing
  keys, wrong types, booleans-as-ints, live ports/display/dirs.
  `record` validates the same way before writing. `load_stack`
  raises StackError (exit 2) on unreadable/malformed files —
  never a traceback-driven kill. Cmdline flag parsing
  (`_daemon_flags`) returns None on unreadable/missing values
  and the verifier fails closed on None.
- **Error paths end the right thing:** teardown refusal = exit
  3, nothing killed (verified by the refusal proofs + the
  e2e refusal test asserting all fake processes still alive).
  Incomplete teardown = exit 1 naming survivors. Bad stack =
  exit 2. `check` = 0/1/2/3 with the documented meanings.
  `ss` failure fails closed (exit 3) instead of deciding
  without the listener map. A PID recycled between scan and
  signal is caught by the re-verification inside `stop_one`.
- **No duplicated blocks:** the three roles share `verify_pid`
  / `stop_one` / `verify_all`; the live markers live in one
  `LiveStack` (same constants as `handover_guard.py`, not
  copied per call site). The daemon/DF/Xvfb stop paths differ
  only in signal + grace, which is the point.
- **No stale comments or docs:** AGENTS.md additions match the
  helper's actual flags and exit codes (checked against the
  shipped script, not from memory). The script docstring states
  the 180 s grace and why it differs from the brief's 40 s;
  PROOF.md flags the same deviation. No comment claims the
  40 s figure.
- **New public surface has an OFFLINE test:** every
  subcommand (`record` / `teardown` / `check`) is exercised
  offline — `record` refusal, `teardown` e2e on fake
  processes, `check` up/down, plus the fake-/proc refusal
  table. No live-only behaviour: the live proof is in
  PROOF.md, the tests never signal a real process (the e2e
  test kills only processes it spawned).
- **Scope:** no daemon code, no deploy, no live touch. The
  diff touches scripts + tests + AGENTS.md + PROOF.md only.
  `git status` shows exactly those plus `?? .venv` — the
  `.venv` symlink to `/home/mikey/urist/.venv` must NOT be
  added: `.gitignore`'s `.venv/` pattern (trailing slash)
  matches directories only, not a symlink, so `git add -A`
  would sweep it in. Commit lists the five files explicitly.

## Findings

- None blocking. Two judgement calls, both documented in
  PROOF.md: (1) daemon grace 180 s vs the brief's 40 s
  (repo evidence: `STOP_WAIT_TIMEOUT_S` + observed 53–130 s
  graceful stops); (2) stale PIDs treated as already-down
  (exit 0) rather than refused — a stale pidfile after a
  crash must not block teardown.
- One residual risk, accepted: `verify_pid` trusts
  `/proc/<pid>/cwd` + cmdline, which a hostile local process
  could fake — but the threat model here is tracks killing
  the wrong stack by accident, not adversaries, and the
  checks (cwd + cmdline + ports + cgroup) match the repo's
  existing `kill_df` / `handover_guard` bar.

Pre-push review done, no blocking issues.
