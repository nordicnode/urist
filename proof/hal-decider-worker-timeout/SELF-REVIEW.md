# SELF-REVIEW — hal-decider-worker-timeout (pre-push gate)

Branch `track/hal-decider-worker-timeout`, tip `cbecc55` (code commit)
+ this review + `proof/hal-decider-worker-timeout/` (second commit).
Reviewer stance: critic, not author. Re-read the full diff of
`cbecc55` (`scripts/hal_decider.py` + `tests/test_hal_decider.py`)
against the repo's standing rules.

## Checked

1. **Untrusted input.** The only new untrusted-input consumer is
   `_error_code` (the daemon's error body) and the retry loop's
   reading of `_request` results. `_error_code` guards every level
   with `isinstance` and degrades to None (fail fast) on any
   non-daemon shape — a malformed body can never raise, and can
   never be mistaken for a retryable code. `FetchError` carries
   only strings/ints. No model replies, Lua JSON, or HTTP bodies
   are parsed anywhere else in the diff.
2. **Error paths end the right thing.** Fail-fast paths raise
   `SystemExit(str(exc))` with the exact legacy message and exit
   1, identical to the old `_request` behaviour (verified: the
   existing CLI tests pass unchanged, and the live
   connection-refused check exits 1 with the daemon-down
   message). Budget exhaustion exits 1 with a message naming the
   cold cache and the next visit. The journal guard in `post`
   still fails open (posts unguarded) and prints the same text.
   A timeout is retried, never mistaken for daemon-down; a
   refusal is never retried. No path can hang: every loop
   iteration returns, raises, or sleeps a bounded interval, and
   the sleep is capped by the remaining budget (a 0 s sleep falls
   through to the loop-top exhaustion raise). `last_error` is
   always set before any iteration that could reach the
   exhaustion message (every non-returning path either sets it
   or raises).
3. **No duplicated blocks.** The retry decision (timeout /
   retryable-code / else-fail-fast) appears twice — once for the
   prompt probe, once for the snapshot fetch — with different
   code sets and different timeouts; collapsing them into one
   helper would hide the per-endpoint difference. The two
   timeout-message constructions in `_request` (bare
   `TimeoutError` vs `URLError`-wrapped) are the two distinct
   urllib failure shapes, not a copy-paste.
4. **No stale comments or docs.** Every new comment states a
   measured grounding (30–40 s warm collect, 4–7 min live cold
   window, 300 s cadence, 900 s cron timeout) with its source.
   The module docstring's fetch paragraph matches the new
   behaviour. The 240 s budget comment's "overshoot by more than
   one attempt's timeout" is a loose upper bound — the real
   overshoot is at most the 5 s snapshot floor — true as written,
   left as is. `docs/HAL_DECIDER_WORKER.md` needs no change: the
   CLI's flags, output JSON shape, and exit codes are unchanged;
   the cron body ("retry once after 30s") is the worker agent's
   instruction, not this CLI's, and the CLI now retries
   internally — the cron-level retry is redundant but harmless.
5. **New behaviour has OFFLINE tests that hit it.** 9 new tests
   in `TestFetchRetry` exercise `_fetch_context` and the real CLI
   via subprocess against a scripted stub daemon — including the
   31 s slow-collect CLI test, which fails on the old code
   (mutation-checked via `git stash`). No new public endpoint
   (worker-side only; no daemon change).
6. **Timeout values are grounded, not guessed.** 120 s = 3x the
   measured 30–40 s warm collect; 240 s covers the last 4 min of
   the measured 4–7 min live cold window; 10 s poll interval vs
   the 30 s planner interval and minute-scale window; 30 s kept
   for prompt/journal/post. The cron overlap check was done
   first (`cron.view`: 5-min interval, `timeout_secs: 900`).
7. **No scope creep.** No daemon code, no planner changes, no
   config changes, no cron changes, no provider imports, no
   token handling changes (the token is never printed; the new
   code paths print only the legacy messages, which contain no
   token — verified: the existing test asserts the token is
   absent from fetch stdout, and it passes).
8. **Live claims.** Every live number in PROOF.md is cited from
   the recorded timelines/summaries or the coordinator log, not
   from memory. The honest gaps are named there (§3e): the 120 s
   value is stub-proven, not live-proven; the scratch cold
   window (~90 s) is shorter than live S2's (~4–7 min); the
   ms-wide restart-between-probe-and-fetch barge residual.

## Findings

None. No issues found; no changes made by this review.

## Verification state at sign-off

- Offline suite (exact AGENTS.md invocation, stack down):
  **7435 passed, 2 skipped, 13 deselected, 1637 subtests
  passed in 360.60s**.
- `ruff check src scripts tests`: **All checks passed!**
- Live proof: old worker fails in 0.8 s (rc=1, 503
  COLLECT_IN_PROGRESS); new worker waits 86.5 s and succeeds
  (rc=0, tick 102634, loop_tick 1); no-fetch baseline cache-warm
  +91.5 s vs +90.2 s with the worker polling (no barge delay);
  connection refused fails fast in <1 s (rc=1).
- Scratch stack DOWN at handoff (`teardown_scratch.py check`
  rc=0, all PIDs gone, 8798 free, :112 free) — the merge-gate
  condition.
