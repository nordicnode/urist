# game-tick-waits — proof

Track: game-tick-bounded task waits (R2-1 cadence finding).
Branch `track/game-tick-waits` off main `b47d036`, rebased on
origin/main before push. VM only; live fort untouched.

**Verdict: cadence bound landed and live-proven; R2-1 stays
IN PROGRESS.** Every `_wait_for_paused` wait is now bounded by
game ticks first (wall timeout × 5 ticks; 120 s task wait =
600 ticks, half a day) with the wall timeout as safety cap,
and the advance window ends on its tick target alone
(`planner_interval` is no longer a minimum unpaused window).
Waits terminate on the tick budget live (below), and the
worst-case failing-task decision burn drops from ~11k ticks
(brew shape) / ~1.8k (cook shape) to ~630-730 ticks. The
single-run R2-1 shape — block firing mid-M1-day with the model
changing course — is still owed; this track removes the
cadence collapse that made it unreachable on a fast fort, it
does not itself fire the block.

## Setup

Scratch stack: Xvfb :184, DF RPC 5084, HTTP 8814, DF tree
`scratch/game-tick-waits/df` (main checkout, copy of the r2-1
tree), state `scratch/game-tick-waits/state`, recorded
`stack.json` (this dir). Save `gtw-base` = copy of
`brew-warn-base` as found 2026-12-14 (Zokunthob 1050-11-24,
year_tick 364643, 17 citizens, drink 23, food 230,
cookable 62, brewable 60, empty barrels 0; ~100 ticks/s
unpaused). Pristine copy kept at
`scratch/game-tick-waits/gtw-pristine`. Daemon decider `rule`,
diary off, backoff 180 s. Direct legs ran with the daemon
stopped (its pause guard re-pauses a loop-paused game and
would fight the bursts — observed, log `pause_guard: game was
running while loop paused; re-paused`). Drivers:
`bringup.py`, `measure.py`, `monitor.py` (this dir). Before
legs ran on pre-change code (main `b47d036`); after legs on
this branch. One disclosed accident: the first legitimate-cook
leg was cut by stopping the daemon mid-task (client
RemoteDisconnected at 161 s); it was re-run cleanly (below)
and no number from the cut leg is used.

## Before (wall-bounded)

- Advance window, interval 10 s / target 100 ticks:
  **1,017 ticks in 10.2 s** (reason `target`) — the interval
  binds, overshoot ~10x. Matches R2-1 attempt 1 (1,006).
- Brew-shape wait (never-true, jobs collect per burst),
  timeout 45 s: **4,194 ticks in 45.2 s wall**, 42 iterations
  (~93 ticks/wall-second). A 120 s task wait extrapolates to
  ~11k ticks ≈ 9 game days per timing-out decision.
- Cook-shape wait (never-true, jobs+items collect), timeout
  45 s: **832 ticks in 54.0 s wall**, 5 iterations (predicate
  ~9 s paused each; wall overshoots the cap). A 120 s wait
  extrapolates to ~11 iterations / ~1.8k ticks.
- Legitimate cook task (daemon, wait 120, count 1): **ok,
  416 ticks, 97.5 s wall** (manager order, FOOD stacks 1->2).
  Completion lands inside a 600-tick budget when the job is
  worked promptly.
- make_barrel task: cancelled by the game (no wood), 123
  ticks — cancellation path unchanged.

## Change

- `actions._wait_for_paused(..., tick_budget=derive)`: ends at
  whichever bound fires first — game-tick budget
  (`timeout * WAIT_TICKS_PER_WALL_SECOND`, 5.0) or wall
  `timeout` safety cap. Clock read once per iteration while
  paused, inside the pause RPC lock; overshoot ≤ one burst.
  Explicit `tick_budget` overrides; `None` opts out
  (wall-only, caller owns its tick bound —
  `_wait_construction_ticks` keeps its 38,000-tick workshop
  budget, not capped at the derived 3,000). Malformed explicit
  budgets raise ValueError before touching the game;
  unreadable clock degrades to the wall cap; a rewind never
  expires the tick bound. Expiry prints one daemon-log line
  naming budget, ticks elapsed, wall, cap.
- Reason strings name both bounds via `wait_bound_text`
  ("did not finish within 600 game ticks (120s wall cap)")
  at every task/action wait site in actions.py and daemon.py
  (dig spawn/claim/complete, plants, construction, chair,
  deconstruct, farm appear/finish, cook/smelt/weapon orders,
  single-task jobs). Timeout means "not finished within the
  budget"; the job keeps running in the background.
- `daemon._advance_window`: exits on `advanced >= target`
  alone; `planner_interval` only paces plain-interval exits
  and the first tick. Wall cap unchanged
  (`max(interval, advance_max_seconds)`). Journal stats gain
  `interval_s`. `advance_poll_seconds` default 2.0 -> 0.5
  (overshoot ≤ one poll of game time, ~50 ticks at
  100 ticks/s instead of ~200).
- Docs: DAEMON.md config table, ACTIONS.md timeout kind.

Derived budgets: task/order/farm-finish 120 s -> 600 ticks;
dig complete 180 s -> 900; job spawn / farm appear 60 s ->
300; claim 30 s -> 150 (120 s drain claim -> 600);
construction (non-workshop) 120 s -> 600; deconstruct 60 s
-> 300. On a slow fort (effective pace under 5
ticks/wall-second) the wall cap binds first, exactly as
before — live-fort behaviour is unchanged where the fort is
slow; the tick bound only bites where cadence was collapsing.

## After (tick-bounded, same scratch fort)

- Advance window, interval 10 s / target 100: **116 ticks in
  1.4 s** (reason `target`; one watchdog reunpause from the
  still-stopping daemon's pause guard). Overshoot 16 ticks,
  not 917.
- Brew-shape wait, timeout 120 s: **tick budget fired —
  628 ticks in 7.0 s wall**, 7 iterations, log line
  `wait tick budget 600 reached (628 ticks, 7.0s wall; cap
  120s)`. Before-shape burn for the same wait: ~11k ticks.
- Cook-shape wait, timeout 120 s: **tick budget fired —
  727 ticks in 54.2 s wall**, 5 iterations. Before-shape:
  ~1.8k ticks / ~130 s wall.
- Legitimate cook task (daemon on new code, wait 120):
  **ok, 112 ticks** around the task call (order #2, FOOD
  stacks 2->3) — completion verification still lands.
- Decision cadence run (rule decider, advance_target 50,
  planner_interval 1, poll 0.25): **1,217 game ticks, 3
  completed decision ticks + a 4th in progress (35 decision
  rows), 2.96 decision ticks per 1200 ticks**, 439 s wall.
  Per-tick advance windows: 69 and 80 ticks for target 50
  (reason `target`). Comparison is indicative, not controlled:
  R2-1 attempt 3 (llm decider, advance 50) ran 3,410 ticks /
  6 planner ticks = 2.1/day; attempt 5 (advance 25) 4.4/day.
  The controlled comparison is the leg table above: a
  decision whose task wait times out now burns ≤ ~730 ticks
  + advance overshoot instead of ~1.8k-11k + interval
  overshoot, so the failing-task shape that collapsed R2-1
  cadence holds ~1.6+ decision ticks/day worst case and
  ~3/day in the measured rule run.

## Tests

`tests/test_game_tick_waits.py` (10 tests, fixtures grounded
in the live values above: start tick 1050/364643, ~100
ticks/burst, legitimate-cook 416-tick completion): derived
budget terminates on ticks (6 bursts, 600 ticks, wall << cap),
explicit budget + one-burst overshoot, zero budget, success
before budget, opt-out never reads the clock, unreadable
clock and rewind degrade to wall cap, malformed-budget table
raises before touching the game, helper tables.
`tests/test_tick_throughput.py`: fast-fort interval does not
bind (interval 10 / target 100 ends < 5 s wall, < 1000 ticks),
poll default 0.5. Focused: 80 passed (game-tick-waits +
tick-throughput + pause-ownership + loop-detector).

## Suite / ruff

- Full offline suite (exact AGENTS invocation): 9224 passed, 2 skipped, 13 deselected, 1973 subtests, exit 0 (suite on 81a4c6b; rebased onto 875b7b5, HANDOVER-only conflict, focused tests re-run green)
- Ruff: clean on actions.py, daemon.py, both test files.
- Pre-push self-review: SELF-REVIEW.md in this dir.

## Teardown

`teardown_scratch.py teardown --stack
scratch/game-tick-waits/stack.json` rc=0 — daemon 71216
SIGTERM exited gracefully, DF 66240 SIGKILLed (cwd/display
verified), Xvfb 65802 SIGTERM exited; "stack
'game-tick-waits' is DOWN (all pids gone, ports free)";
`check` rc=0. Scratch tree remains under
`scratch/game-tick-waits/` in the main checkout for the
coordinator; remove after merge.

## Register

R2-1 stays IN PROGRESS. Remainder refined: cadence collapse
fixed generally (tick-bounded waits + target-only advance
window, this branch); single-run block-fires-mid-run +
model-changes-course still owed, now reachable at ~3
decision ticks/day on a fast fort (multi-day run or
combined-evidence call). Watch item post-deploy: task
timeouts now read "not finished within 600 game ticks" for
jobs that would have completed in 600-2800 ticks (brew
route window is 6000); if loop blocks on brew/cook timeouts
rise on the live fort, per-task explicit budgets are the
follow-up, not a rate change.
