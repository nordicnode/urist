# PROOF — M1 stall-counter reset bug (gap R2-25)

**Branch:** `track/m1-stall-counter-reset`
**Status: PARTIAL — fix + offline proof complete; live before/after NOT completed.**
Wind-down 2026-12-07: Mikey took development local; this track stops
here. The local AI picks up from HANDOVER.md. What is done is done
and verified; what is open is stated plainly below.

## Verdict: bug REAL, fix applied, offline-proven, live proof OPEN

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

Full offline suite, exact AGENTS.md invocation:
**7627 passed, 2 skipped, 13 deselected, 1708 subtests passed.**
Ruff 0.17.6: clean on both changed files.

## Live proof (OPEN — not completed)

Scratch stack was built and verified: Xvfb :98, scratch DF
(RPC 5001, clean base `region2-00125-04-01`, paused, 7 citizens,
drink 38), scratch daemon (HTTP 8770, state dir
`~/.config/df-agent-harness-scratch-m1stall`, DF 0.47.05 /
DFHack 0.47.05-r8). Still #10 built for real through the harness
API at the snapshot-suggested site (99, 100, 175); the live
suggestion flipped from the unparseable still-build text to the
runnable `run the brew task`. Fault-injection proxy on :8771
verified: health forwards to the daemon, POST /v1/tasks/brew
returns HTTP 500 with the interception logged.

**What blocked it:** the before-run (unfixed HEAD driver) died at
tick 1 — `run_end: game unreachable during clock advance:
'M1Driver' object has no attribute '_tick_rate'`. The runner
builds the driver with `__new__` (offline-test pattern, so no
model client is constructed) but `_advance_clock` needs
`_tick_rate`, an `__init__` attribute the offline tests never
touch because they stub the clock. Root cause is the runner, not
the fix. The runner was patched (`_tick_rate = 400.0`,
`dropped_action_note = ""`, `_next_quicksave_tick = None`,
`quicksaves = []`) but **NOT re-run live** — wind-down stopped
new live work. The before/after live runs are the remaining gap:
re-run `stall_run.py --driver before` then `--driver after`
(8 idle ticks each, ~3 min each) against a fresh scratch stack
and compare the idle_tick stall sequences and fallback attempts.
Runner + proxy + starter scripts are in
`scratch/m1-stall-counter-reset/` (gitignored, in the worktree).

## Out of scope (still open, not touched)

- R2-25's other two items: PROTOCOL.md drift; GOAL.md daemon
  fallback policy (does not exist).
- No threshold / fallback-mechanism / prompt changes.
- Live S2 daemon/fort and year-run stack untouched (Mikey's
  machine asleep). FreeInference key untouched. Other tracks
  (lp21-shared-helper, dig-ok1-stone) untouched — their DF
  (pid 64459, :120) and daemon were never signalled; only :98 /
  5001 / 8770 / 8771 were mine.

## Teardown verification (2026-12-07 ~15:35 PT)

`teardown_scratch.py teardown --stack
scratch/m1-stall-counter-reset/stack.json` — stack DOWN.
Merge-gate check afterwards: exit 0, all three PIDs down.
- Daemon pid 78135: gone, port 8770 free.
- DF pid 77679: gone, RPC port 5001 free.
- Xvfb pid 77664: gone, :98 socket gone
  (`/tmp/.X11-unix/` holds only X120/X121 — other tracks').
- Task-500 proxy (pids 81910/81911): killed by PID, gone,
  port 8771 free.
- No bare pkill was used anywhere. The dig-ok1-stone DF
  (pid 64459) is still running, untouched.
