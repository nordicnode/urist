# SELF-REVIEW.md — m1-clock-advance-overshoot (pre-push gate)

Re-read the full diff as a critic (2026-12-06). Branch
`track/m1-clock-advance-overshoot`, base `origin/main` @ `15b5ab3`.

## Findings (all fixed before commit)

1. **Duplicated comment block in `test_malformed_response_table`.**
   The method's opening comment and the comment before `cases`
   said the same thing. Removed the second block.
2. **Duplicated fake `post()` simulation.** `_ScriptedAdvanceDaemon`
   copy-pasted `_AdvanceClockDaemon.post`'s whole simulation
   fallback. Refactored: it now subclasses `_AdvanceClockDaemon`
   and overrides only the scripted-first-response branch,
   delegating everything else to `super().post()`.
3. **"Never over" overstatement.** The constants comment and the
   `_advance_clock` docstring said the tail "is landed short, never
   over". A slice can still overshoot its own chunk by a few ticks
   when the rate jitters (live post-fix worst window is +4.0%).
   Reworded in both places: the tail is landed short when the
   remainder is within one minimum slice; a slice can still
   overshoot its chunk by a few ticks, but the re-read bounds the
   total.
4. **Tolerance comment precision.** The comment claimed the
   tolerance is `ceil(rate / 4)`; the code computes it on the
   truncated rate (`(int(rate) + 3) // 4`), which can differ by 1
   tick. Comment corrected to say so. The 1-tick difference is
   immaterial (the tolerance is a heuristic bound), but the
   comment must not claim more than the code does.

## Checks

- **Untrusted input:** the only new untrusted-input surface is the
  advance-clock HTTP response body. Every coercion is pinned by
  the malformed-response table: non-int/bool `advanced` → 0
  (stuck path), non-int/bool `tick_after` → slice not counted,
  advance stops (a lying response can never drive the loop through
  all 40 slices while the game runs), non-int/bool `tick_before`
  → chained-tick fallback, non-numeric/<=0 `unpaused_s` → sleep_s
  fallback. No new endpoint, no new public surface.
- **Error paths:** a `post()` transport exception still propagates
  (callers end the tick/run as before — verified: all three
  call sites ignore the return value and day-complete is decided
  from the next snapshot's tick). A zero-advance slice runs the
  advance check once and stops (was: once per call; now once per
  stuck slice, then break — same once, earlier). A bad `tick_after`
  stops the advance without the check (the old code also did not
  run the check for a bad tick_after).
- **Loop bounds:** `CLOCK_MAX_SLICES` (40) bounds a frozen or
  lying clock; the tolerance bounds the tail; the summary record
  always logs (`slices`, `stuck`, totals) even when the loop never
  runs.
- **No duplicated blocks** remain (findings 1–2 fixed).
- **No stale comments or docs:** the old single-window docstring
  is replaced, not left alongside; the CLOCK_* comment records the
  live numbers (M1 run +45%, scratch re-measurement +17.3%).
  `docs/` untouched: the `clock_advance` log kind keeps its fields
  (plus additive `slices`/`stuck`); the new `clock_advance_slice`
  kind is additive and no code consumer reads either kind (only
  docs list them and a fixture contains old-format records).
- **Guards/semantics:** pre-flight guards untouched; day-window
  semantics untouched (window still 150, end_tick unchanged);
  pause-state ownership untouched (same endpoint, same RPC-lock
  hold per unpause — the c9af8c4 scopes are not crossed).
- **Tests:** 5 new tests, all deterministic (simulated game, no
  live dependency); the two exact-value assertions (109847,
  109876) are pinned to the simulation's arithmetic, and the range
  assertions ([-25, +10]) pin the property. The earlier test
  failures during development were test bugs (fake start tick
  mismatch; wrong expectation for bad-`advanced` with valid
  `tick_after`; shared log file across cases) — all fixed in the
  tests, not by weakening the fix.

## Gate result

Pre-push review done, 4 findings, all fixed. No open issues.
