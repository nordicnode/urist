# SELF-REVIEW — stale suspend (pre-push gate)

Read the full diff as a critic, not the author. Branch
`track/stale-suspend`, base `e6063df`, 9 files, +857/-15.

## What the change does (in one paragraph)

A suspend whose job vanished between the tick-start collect and
the action now returns ok=True "already gone" instead of ok=0
"stale suspend", keyed on positive evidence (the job id was in
this tick's jobs list); the planner does not record such a
suspend in the eat/construction maps; the validator's existence
checks actually run live now (they were dead by shape); the
worker guard drops re-posts of already-suspended jobs (with its
two live-wire-shape bugs fixed); the worker CLI no longer
silently targets the live daemon.

## Checks

- **Untrusted input validation.** `known_jobs` is daemon-owned
  evidence: stripped from model actions in `_DAEMON_KWARGS`
  AND popped again in `act()` before forwarding, so a model
  value can never forge the already-gone evidence. Only
  `suspend_job` accepts it (signature-gated forwarding); a
  caller-supplied non-set reads as no evidence (`_was_seen_job`
  type-checks). `_tick_start_job_ids` skips non-int/bool/missing
  ids per entry, so one malformed entry never poisons the set.
  `drop_already_suspended` normalises both id shapes and both
  ok shapes, and ignores malformed rows (never raises).
  The argparse fix uses `default=SUPPRESS` on the subparser
  copies — a flag given after the subcommand sets it, an absent
  one contributes nothing; defaults still apply when omitted
  (tested).
- **Error paths end the right thing.** Already-gone is ok=True
  (no backoff, no map entry); evidence-absent is the same
  precondition failure as before (fail closed); resume never
  reclassifies; a validation rejection drops the action with a
  `model_action_rejected` event and the tick falls back to the
  rule engine (no failure recorded, no backoff). The worker
  guard is fail-open on journal-fetch failure (posts unguarded)
  and exits 0 with nothing posted when everything drops.
- **No duplicated blocks.** The already-gone construction
  appears twice in `_set_job_suspended` (pre-check + post-write
  vanish) because the two failure sites return different shapes
  (`_Fail` raise vs `ActionResult`); both share the
  `_was_seen_job` predicate and the same reason text family.
  Acceptable — unifying them would obscure which site fired.
- **No stale comments or docs.** The docstrings on
  `_set_job_suspended`, `act()`, `_tick_start_job_ids`,
  `drop_already_suspended`, and the planner call site all
  describe the new behaviour; the catalog/decision_llm comments
  name the reason for the exclusion/stripping. The old
  "decide again next tick" fix text is retained on the
  fail-closed path, where it is still true.
- **New public surface has offline tests.** Every new function
  has tests: `_tick_start_job_ids` / `_was_seen_job` via
  `TestSuspendAlreadyGone` (8), the map suppression via
  planner tests (2), the validator fix via
  `TestValidatorReceivesSectionDicts` (2), the guard via
  `TestDropAlreadySuspendedActions` (10, incl. live wire
  shapes) and `TestCliFlagResolution` (3). No new endpoint.
- **Behaviour deltas, named.** (1) A HAL/LLM action with a job
  or building id not in the tick's collect is now REJECTED at
  validation (previously it reached `act()` and failed there
  with backoff). Intended: fail fast, no poisoning. The
  already-gone reclassification still covers the
  collect->act window. (2) The worker guard now actually drops
  re-posts (previously a no-op live). (3) The CLI now honours
  `--daemon-url`/`--state-dir` in both positions (previously
  it silently used the live daemon — see PROOF.md for the
  incident and its contained impact).
- **Live incident honesty.** The CLI misdirection posted four
  scratch decisions to the live daemon during this track's
  guard check. Verified in the live journal (read-only):
  exactly one executed row (3279, failed suspend, no game
  effect); the others were replaced/stale. This is recorded in
  PROOF.md, not hidden. The fix (SUPPRESS defaults + 3
  regression tests) prevents recurrence.
- **Out of scope, noted not done.** Unit-moved-on stale shape
  (job exists, dwarf moved on) still fails ok=0; the guard
  window is 20 journal rows; the dig in scenario C failed
  (no miner claimed it) but its bursts still opened the
  window — the dig failure is incidental, not load-bearing.

## Verdict

No issues found that block the push. The diff is reviewable,
the tests cover the new behaviour including the live wire
shapes, the suite is green (7342 passed, 0 failed), ruff is
clean, and the live proof covers before/after at both the
action and daemon levels with the hallucinated-id control
holding on both code versions.
