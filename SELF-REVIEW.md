# SELF-REVIEW — pre-push gate (m1-preflight-pause-starvation)

Re-read the full diff as a critic, not as the author, before
push. Diff: `scripts/m1_driver.py` (comment + timeout 15 → 120),
`tests/test_m1_driver_helpers.py` (stub records `get()` timeouts
+ one new pin test), `STATE.md` (track state, overwritten per
track convention), `proof/m1-preflight-pause-starvation/`
(new: `run_repro.py`, `start_scratch.py`, `results.json`,
`results-after.json`, `PROOF.md`).

## Checks

- **Untrusted input:** no new function takes untrusted input.
  The changed production line is a timeout kwarg on an existing
  GET; no parsing, no body coercion, no Lua JSON. The repro
  scripts take CLI flags and HTTP JSON from the scratch daemon
  only; `run_repro.py` never evaluates or executes remote
  content. No malformed-input test table is owed (no parser
  touched).
- **Error paths:** `_preflight`'s pause branch is unchanged
  except the wait budget — a timeout still lands in the same
  `except` and reports "pause flag unreadable", and a
  non-`True` value still fails the guard. A wedged daemon
  still refuses the run, only after 120 s instead of 15 s.
  No tick-vs-run or 400-vs-502 question arises (driver-side
  change; no endpoint added or altered).
- **No duplicated blocks:** the comment states the reason once,
  in the one place the timeout lives. The 120 s value is a
  literal matching the sibling fresh reads in the same function
  (which are also literals); introducing a shared constant for
  three call sites in two classes would be churn, not clarity.
- **No stale comments or docs:** the added comment cites the
  live measurement (poller ~17 s, snapshot 26–63 s, 5/20 + 3/3
  starvation, 2026-12-06) and the reason the lock is kept
  (freshness semantics unchanged). The pre-existing comment
  above it (why the snapshot/status cannot answer the pause
  question) is still true and untouched. No doc page describes
  the 15 s value — grepped: no other reference to it.
- **New endpoint:** none. No offline-test obligation from that
  rule; the new pin test exists anyway
  (`test_pause_read_timeout_survives_a_collect`), and it
  asserts the exact timeout the live proof depends on.
- **Scope:** the run-end pause verification (`main()` finally,
  also timeout 15) and `fort_watch.py` (timeout 10) were
  deliberately left alone — the first is a warn-only path
  outside the brief's pre-flight scope, the second already
  retries until its deadline. Both are recorded as follow-ups
  in STATE.md/PROOF.md, not silently dropped.
- **Test-only change:** `_StubDaemon.get` now records
  `(path, timeout)` in `get_timeouts`; additive, no existing
  test depends on the stub NOT recording. All 8 TestPreflight
  tests pass, full offline suite green (6890 passed, 2 skipped,
  13 deselected, 1506 subtests).
- **Proof scripts:** `run_repro.py` refuses the live port 8766
  outright and takes its target from flags; `start_scratch.py`
  kills DF only by PID after a cwd check (via `reload_fort.kill_df`)
  and restores the pristine save into the scratch tree only.
  Neither touches the live daemon, live fort, or any other
  track's scratch work. Both ran live on the scratch stack
  (before + after).
- **Ruff:** clean on both touched Python files.

## Findings

None. No issues found; no changes made during the review.
