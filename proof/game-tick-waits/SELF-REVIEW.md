# game-tick-waits — pre-push self-review

Re-read the full diff as critic before push.

- Untrusted input: explicit `tick_budget` validated
  (bool/str/NaN/inf/negative/container raise ValueError
  before any game touch; malformed table in tests). Derived
  budget from a malformed wall timeout (HTTP `wait` can be
  negative/NaN via `_req_float`) returns None — wall-only old
  behaviour, no invented bound, no crash. Clock read parses
  via `read_game_date` (strict two-int parse, range-checked);
  anything else is None and degrades to the wall cap.
- Error paths: tick expiry returns None exactly like wall
  expiry, so every caller's timeout handling (tick vs run,
  task fail vs transport) is unchanged. TransportError
  tolerance untouched; clock read never raises into the wait.
  Predicate success is checked before budget expiry, so a job
  completing in the burst that crosses the budget still
  reports success (legitimate-cook shape, tested).
- Read safety: clock read inside the pause RPC lock while
  paused, same shape as the predicate. Entry anchor read may
  run while the game is running (advance-window precedent,
  two globals); drift before the first pause counts against
  the budget — conservative, bounded by one pause RPC.
- No duplicated blocks: one derivation (`wait_tick_budget`),
  one bound-text helper used at all 20 reason sites; workshop
  construction opts out explicitly with a comment rather than
  a second mechanism.
- Stale comments/docs: advance-window docstring, config
  comment, DAEMON.md table, ACTIONS.md timeout kind updated.
  `planner_interval` name kept for config compatibility;
  semantics documented at definition and in DAEMON.md.
- Advance window: cap floor `max(interval, max_seconds)`
  preserved so a config with max < interval keeps its old
  worst-case window; siege target shrink unchanged; plain-
  interval exits unchanged; journal stats only gain a field.
- Behaviour risk named in PROOF: completion verification
  budget (600 ticks) is below the brew route window (6000);
  timeouts on slow-but-working jobs will read as failures
  while the job completes in background. Outcome windows and
  loop detector are the backstops; per-task budgets are the
  follow-up if live blocks rise. Construction (non-workshop)
  and dig-complete budgets likewise bound verification, not
  the work itself.
- Tests: new offline tests hit the wait directly (no new
  public endpoint). Fixtures grounded in live-observed ticks
  (364643, ~100/burst, 416-tick cook), not assumed values.
- Live legs ran on code before one cosmetic move (clock read
  into the pause lock); bound logic identical, unit tests
  re-run after the move. Disclosed here, not hidden.

No issues found beyond the named watch item.
