# r2-1-m1-day — proof

Track: R2-1 remainder — full M1 day, block fires mid-run, model
changes course. Branch `track/r2-1-m1-day` off main `84bca79`.
VM only; live fort read-only journal queries only.

**Verdict: NOT CLOSED.** Five scratch attempts ran full
model-driven days (and beyond); in every attempt the model
changed course after a single failure — failure-memory
surfacing + snapshot guidance prevented the loop from ever
reaching the block. One general root cause was found and
fixed (detector count jitter, below). The block mechanism
itself is already live-proven on the live fort (journal
`loop_blocked` task:farm 2026-12-12-era rows 1392/6387,
task:gather row 4338, needs:craft rows; severity-2
`loop_detected` rows 1391/4337/6386) and in parts 2026-11-29,
but the single-run shape the row demands — block firing
mid-M1-day with the model then changing course — is still
owed. Register stays IN PROGRESS with the remainder refined
below.

## Setup (all attempts)

Scratch stack: Xvfb :182, DF RPC 5082, HTTP 8812, DF tree
`scratch/r2-1/df` (main checkout), state
`scratch/r2-1/state`, recorded `stack.json` (this dir).
Save `r2-1-base` = copy of `brew-warn-base` (Zokunthob
1050-12-18 winter, tick 391170, 17 citizens, drink 123,
food 201, seeds 158u, farm plots #5/#17/#22/#24, beds 3/17),
restored pristine before each attempt. Daemon decider `llm`
(qwen4-35b-a3b primary; one http_429_concurrent fallback tick
in attempt 3 from colliding with the live decider), diary
off, backoff 180 s (live value), planner budgets 2/1 (live).
Staging disclosed per attempt (lua forbids, game + loop
paused); model decisions, failures, detector, snapshot all
real. Drivers: `bringup.py`, `relaunch.py`, `stage*.lua`,
`monitor.py`; logs `monitor3/4/5.log`.

## Attempts

1. advance_target 100, planner_interval 10; staging v1
   (forbid seeds + plant food except plump helmets, food 9).
   Model tick 1: task:cook x6 timeout-failed, gather
   executed. Advance window advanced **1006 ticks in 10.1 s**
   — the window waits BOTH planner_interval wall and target
   ticks, and the small fort runs ~100 t/s, so the interval
   binds and a "day" is ~1 decision tick. Day-shape invalid;
   reset. (Advance overshoot on fast forts is by-design
   minimums, not a bug; M1 cadence needs interval ~1 s.)
2. advance 50, interval 1, poll 0.25; staging v2 (forbid
   seeds + all plant food: food 0 critical, drink 123).
   Tick 1 model: task:farm {count:1} failed "no crop can be
   planted on farm plot #5 this season: … no seeds on hand"
   (the live shape), gather executed. Ticks at +297/+892:
   kitchen-exclusion, gather, dig — no farm repeat. Action
   waits unpause at ~100 t/s, so cadence was ~300-600
   ticks/decision; day ends in ~3 ticks. Reset.
3. FPS_CAP 10 in scratch init (ineffective — advance still
   ~110 ticks/1.1 s), staging v2, advance 50. Full run
   391170 -> 394580 (3410 ticks, 6 planner ticks, 5 model
   ticks + 1 rule fallback on 429): farm failed once
   (tick 1), model then gathered, toggled HERBALIST, cleared
   kitchen ban, resumed gather jobs, brewed x2. No loop, no
   block. `monitor3.log`.
4. Staging v4 (drink 11, empty barrels forbidden, wood
   forbidden, plant food except plump helmets: food 9,
   brewable 9), advance 25. Tick 1: task:cook **x3**
   timeout-failed (order #0, FOOD 0->0), task:farm failed,
   gather executed. Tick 2 (+1014, cook wait): task:cook
   **x2** timeout-failed (order #1, same cause), HERBALIST
   toggle, dig. Tick 3: rule chop failed again. Run
   391170 -> 394864, no block. `monitor4.log`.
   **Root cause found here:** the model repeats the failing
   cook, but jitters the batch count (x3, then x2; live
   journal task:cook x6/x5/x3, task:brew x3/x4/x5), and the
   detector keyed on full kwargs — one loop split into
   sub-threshold keys, severity never reached 2.
5. Count-jitter fix (below) + staging v4 rerun. Run
   391170 -> 392819 (1649 ticks > 1 day, 6 planner ticks,
   6 model calls): farm failed once (tick 1), model
   gathered, toggled CARPENTER/HERBALIST, cook deferred then
   task:cook x4 timeout-failed (tick 6, order #1). No
   repeated same-cause failure reached threshold; no loop
   events. Model changed course after each single failure.
   `monitor5.log`.

## Fix

`loop_detector.py`: a **failed** attempt's batch `count` is
dropped from the loop key (quantity is model jitter, not
identity — same shape as the goal_key/rationale split).
Site/job/kind still split keys; succeeding attempts keep
count (production batches are different work). Caller's
kwargs never mutated; non-JSON kwargs still raise.
Persisted detector history from before the fix keys count
actions differently — those entries age out of the window;
no wrong block can result (keys only merge, and only for
failed attempts with identical action+cause).

Tests: `tests/test_loop_detector.py`
TestCountJitterNormalisation (5 tests, fixtures grounded in
the scratch/live values above: cook x3 order #0 / x2 order
#1 exact reasons, gather box [157,3,55,167,13,55], bed pos
[94,101,175]): count-jittered failures flag recurring
severity 1, recurrence escalates to severity 2 (the block
bar), succeeding batches keep count identity, other kwargs
still split, malformed count keys without raising +
non-JSON still raises. Focused: 39 passed.

The fix is **not live-verified by a firing block** — attempt
5's model never repeated a failure enough times. It is
verified offline against live-observed values; the live
firing leg remains part of the owed remainder.

## Why the block does not fire in a scratch M1 day

- Snapshot guidance + failure-memory surfacing work: after
  one farm/cook failure the model does the suggested
  alternative (gather, herbalist, chop, kitchen ban). The
  loop the block exists for is now rare by design.
- Cadence: task waits are wall-bounded (120 s cook/brew,
  180 s dig) and unpause the game; at ~100 t/s on a small
  fort one tick advances 250-1000+ ticks, so a 1200-tick
  day holds 2-6 decision ticks — too few for 4 same-cause
  failures inside the detector's 12-attempt window unless
  the model stubbornly repeats an instant-precondition
  failure every tick. On the live fort (~7 t/s under load)
  the same waits advance ~10x fewer ticks and the loop has
  room to establish — which is where blocks have fired.
- Remaining honest routes to close: (a) a longer scratch
  run (multi-day) until a stubborn loop establishes, then
  block + change inside that run; (b) accept the live-fort
  journal blocks + scratch day as combined proof
  (coordinator call); (c) game-tick-bounded task waits
  (cadence fix, broader change, own track).

## Suite / ruff

- Full offline suite (exact AGENTS invocation): pre-fix
  9177 passed, 2 skipped, 13 deselected; post-fix 9182 passed, 2 skipped, 13 deselected, 1973 subtests, exit 0. See
  SELF-REVIEW.md in this dir.
- Ruff: clean on loop_detector.py + test file.

## Teardown

`teardown_scratch.py teardown --stack
scratch/r2-1/stack.json` rc=0 — daemon 51009 SIGTERM
exited gracefully, DF 50729 SIGKILLed (cwd/display
verified), Xvfb 32817 SIGTERM exited; "stack 'r2-1-m1-day'
is DOWN (all pids gone, ports free)"; `check` rc=0.
Scratch tree remains under `scratch/r2-1/` in the main
checkout for the coordinator; remove after merge.

## Register

R2-1 stays IN PROGRESS. Remainder refined: single-run
block-fires-mid-run + model-changes-course still owed;
count-jitter detector split fixed (this branch); scratch
M1 days show guidance preventing the loop and wall-bounded
task waits collapsing decision cadence on fast forts.
