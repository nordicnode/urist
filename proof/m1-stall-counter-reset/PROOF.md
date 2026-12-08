# PROOF — M1 stall-counter reset bug (gap R2-25)

**Branch:** `track/m1-stall-counter-reset`
**Status: COMPLETE — fix + offline proof + live before/after (2026-12-08).**
Originally partial at the 2026-12-07 wind-down; development resumed
on this VM 2026-12-08 and the live before/after was completed then
(see "Live proof" below).

## Verdict: bug REAL, fix applied, offline-proven, live-proven

The gap-register entry is correct: the stall-counter reset bug was
still present. It is narrower than the register's stale line number
(m1_driver.py:1101) suggested, and narrower than my first read.

## The bug, pinned precisely

`scripts/m1_driver.py`, tick loop, `if not real:` branch
(stall_ticks increments at line 2299; thresholds
`STALL_ESCALATE_TICKS = 3`, `STALL_FALLBACK_TICKS = 6`).

Three candidate resets were read end to end:

1. **Fallback reset — THE BUG (line 2333, before fix).**
   `self.stall_ticks = 0` sat after the fallback's try/except, still
   inside `if parsed is not None:` — so it fired even when the
   fallback attempt **raised** (daemon call errored, nothing
   executed). Consequence: the counter restarted at 0, the
   escalation prompt vanished for three turns, and the fallback was
   not retried for six more idle ticks. A persistently erroring
   fallback hides the stall indefinitely.
2. **Unparseable suggestion — already correct, NOT a bug.** My first
   read put the reset outside `if parsed is not None:`; the
   indentation check (24 spaces = inside the 20-space `if`) proves
   it is inside: when `parse_suggestion` returns None, no reset
   fires and the counter keeps counting. No change made.
3. **Else-branch reset (line 2335) — correct, NOT changed.** It fires
   when the model returned real actions, before they execute — but
   at least one action is always dispatched in that branch
   (`executed = real[:MAX_ACTIONS_PER_TICK]`, MAX = 6, `real`
   non-empty, the loop always runs its first action), so "something
   actually executed" holds in the dispatch sense. It must also
   stay: the escalation prompt says "You have returned no actions
   for N turns", which is only true if the counter counts no-action
   turns. Counting failed-action turns as stalls would make the
   prompt lie.

## The fix (minimal)

`scripts/m1_driver.py`: the reset moved **inside** the fallback
try block, after the daemon call completes (after
`self.actions_taken += 1`). Now it fires only when the fallback
genuinely ran — a completed call, ok or not. On exception there is
no reset: the counter keeps counting, the fallback is retried on
the next idle turn, and the escalation stays on. No threshold,
fallback-mechanism, or prompt change.

## Offline proof (complete)

New file `tests/test_m1_driver_stall_counter.py` (4 tests, driver
run() with scripted idle model + stub daemon):

- `test_errored_fallback_does_not_reset` — **failed before the
  fix, passes after.** Before: 8 idle ticks, fallback erroring at
  6, idle_tick stall sequence `[1,2,3,4,5,6,1,2]`, one fallback
  attempt, escalation gone by tick 8. After: `[1,2,3,4,5,6,7,8]`,
  three attempts (ticks 6, 7, 8), escalation present ("7 turns in
  a row" on the 8th prompt).
- `test_successful_fallback_still_resets` — completed fallback
  still resets (`[1,2,3,4,5,6,1,2]`, one `task:brew` run).
- `test_unparseable_suggestion_never_resets` — still-build
  suggestion (`parse_suggestion` → None) never resets (`1..8`).
- `test_returned_actions_still_reset` — model returning actions
  keeps the counter at 0.

Full offline suite, exact AGENTS.md invocation: 7627 passed at
the wind-down commit; **re-run on the rebased tree (origin/main
ca09834) 2026-12-08: 7665 passed, 2 skipped, 13 deselected, 1708
subtests passed** (310.7 s; main-repo .venv, worktree has none).
Ruff 0.17.6: clean on both changed files.

## Live proof (COMPLETE 2026-12-08)

Fresh VM scratch stack: Xvfb :120 (pid 20820), scratch DF RPC 5001
(pid 20833, clean base `region2-00125-04-01` restored into this
track's own DF tree, paused, 7 citizens, drink 38, date 125-04-01),
scratch daemon HTTP 8770 (pid 21049, fresh state dir
`~/.config/df-agent-harness-scratch-m1stall2`, loop_paused +
diary off, DF 0.47.05 / DFHack 0.47.05-r8), fault-injection proxy
:8771 (pid 21548; forwards verbatim except POST /v1/tasks/* -> 500).
Stack recorded at startup with `teardown_scratch.py record` in
`scratch/m1-stall-counter-reset/stack.json`. Still rebuilt for real
through the harness API: `build_workshop kind=still
pos=[99,100,175]` -> ok, still #8, construction_stage 3, 18.0 s.
Snapshot suggestion flipped from the unparseable still-build text
to `run the brew task (POST /v1/tasks/brew)`.

Runner: `stall_run.py` (scratch, gitignored) drives the real M1
tick loop against the real fort/daemon via the proxy; only the
model is stubbed (returns no actions every turn). Two runner fixes
vs the wind-down attempt: the before-driver is loaded from
`HEAD^:scripts/m1_driver.py` (the fix commit's parent — HEAD itself
is now the fixed driver, so the old `HEAD:` load would have run
fixed code as "before"), and `MAX_TICKS` 8 -> 16 after a first
before-run (m1-before2.jsonl) lost 3 of 8 ticks to snapshot
`COLLECT_IN_PROGRESS` 503s under CPU contention (three scratch DFs
on the VM) and ended at stall 5 with no fallback attempt. That
run is disclosed, not used; both proof runs below used
MAX_TICKS=16 and ended "day complete" at 8 idle ticks.

**Before (unfixed driver, m1-before3.jsonl, 20:27-20:30 UTC):**
preflight drink 33, citizens 7, start tick 103343.
idle_tick stall sequence **[1,2,3,4,5,6,1,2]**, fallback attempts
**1**, fallback errors **1** (`POST /v1/tasks/brew -> HTTP 500`
TASK_500_INJECTED at tick 7), escalation present on model calls
[3,4,5] (0-based) and gone after the errored fallback reset the
counter. Exactly the bug: one errored fallback hid the stall.

**After (fixed driver, m1-after.jsonl, 20:31-20:33 UTC):**
preflight drink 33, citizens 7, start tick 104575.
idle_tick stall sequence **[1,2,3,4,5,6,7,8]**, fallback attempts
**3** (ticks 6,7,8), fallback errors **3**, escalation present on
model calls [3,4,5,6,7] — the counter kept counting, the fallback
retried every idle turn, escalation stayed on. Proxy log shows
exactly 1 + 3 INTERCEPT lines for the two runs. Run-log review:
no new issues beyond the disclosed snapshot-503 tick losses in
the before-run (tick_error, ends the tick not the run — by
design); actions_taken 0 and idle_ticks 8 in both runs, as
scripted. Game left paused (driver exit state; stack then torn
down).

## Out of scope (still open, not touched)

- R2-25's other two items: PROTOCOL.md drift; GOAL.md daemon
  fallback policy (does not exist).
- No threshold / fallback-mechanism / prompt changes.
- Live S2 fort on Mikey's machine CLOSED and untouched; no SSH,
  no deploy. Other tracks' scratch DFs (dig-ok1-stone,
  store-building-history) were running on the VM and were never
  signalled; only :120 / 5001 / 8770 / 8771 were mine.

## Teardown verification (2026-12-08 ~12:34 PT)

Proxy pid 21548 killed by PID after cwd/cmdline check, gone,
port 8771 free. Then `teardown_scratch.py teardown --stack
scratch/m1-stall-counter-reset/stack.json` — stack DOWN
(daemon 21049 SIGTERM graceful, DF 20833 SIGKILLed, Xvfb 20820
SIGTERM). Merge-gate `check` afterwards: exit 0, all three PIDs
down. Ports 5001/8770/8771 free; /tmp/.X11-unix holds only
X121/X122 (other tracks'), no X120. No bare pkill anywhere.
