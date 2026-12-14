# r2-1-single-run — proof

Track: R2-1 remainder — single-run block + change-course
(multi-day scratch until a stubborn loop establishes, now
~3 decision ticks/day + count-jitter fix + repeat memory).
Branch `track/r2-1-single-run` off main `573a106`.
VM only; live fort untouched (read-only journal query for
the live block shape only).

**Verdict: CLOSED (single-run shape proven).** One
continuous model-driven scratch run, 391170 -> 397558
(6388 game ticks, 5.3 in-game days, 1050-12-18 ->
1050-12-24), 57 journal decisions (18 llm rows,
qwen4-35b-a3b). The model stubbornly repeated
`task:stock_drink` (make_barrel step timing out) four
times; the detector escalated severity 1 -> 2, the block
fired mid-run, the snapshot carried the P1 LOOP warning,
and the model's next decisions changed course with no
further `task:stock_drink` attempt. No code change was
needed: the count-jitter fix (b47d036) and game-tick
waits (5c16f8f) already on main made the loop establish
and escalate inside one run. Proof-only change.

## Setup

Scratch stack: Xvfb :182, DF RPC 5082, HTTP 8812, DF tree
`scratch/r2-1/df` (main checkout), state
`scratch/r2-1-single/state`, recorded `stack.json`
(this dir; scratch copy
`scratch/r2-1-single/stack.json`). Daemon decider `llm`
(qwen4-35b-a3b primary), diary off, backoff 180 s (live
value), planner budgets 2/1 (live), advance target 25,
planner interval 1 s — same config shape as the
r2-1-m1-day attempts.

Save: `r2-1-single-base`, a fresh copy of
`brew-warn-base-01050-12-18` (Zokunthob 1050-12-18
winter, tick 391170, 17 citizens, drink 123, food 201,
seeds 158u). Note: the old `r2-1-base` folder no longer
holds the pristine base — loading it gave 1051-01-03,
drink 0 (attempt-5 end state overwrote it); it was left
as-is and the pristine dated copy used instead.

Staging disclosed (lua forbids, game + loop paused,
`stage4.lua`, identical to r2-1-m1-day attempt 4/5):
drink kept 11 (11 stacks forbidden), empty barrels 0
(4 forbidden), wood 0 (17 forbidden), plant food except
plump helmets forbidden (104 stacks; food 9, brewable 9
stacks). Seeds untouched. Model decisions, failures,
detector, snapshot all real. Drivers: `bringup.py`,
`relaunch.py`, `stage4.lua`, `monitor.py`; run log
`monitor.txt` (this dir). Monitor stop shape: advanced
>=1200 AND `loop_blocked` fired AND >=3 llm decision
rows after the block; cap 9600 ticks.

## Run

Early ticks repeated the attempt-4 shape: D1
`task:cook` x3 timeout-failed, D4 `task:farm` failed
(no seeds this season), model gathered/chopped, D19
cook re-proposed (budget-deferred), D23 `task:cook` x4
timeout-failed again. Drink pressure then took over:
the make_barrel jobs queued at carpenter #3 never
finished inside the 600-tick task wait, and the model
kept choosing the composite drink task anyway:

- D37 tick 392883 `task:stock_drink` failed
  (step 1/2 make_barrel timeout), goal drink:stock
- D42 tick 394009 `task:stock_drink` failed, drink:brew
- D46 tick 395040 `task:stock_drink` failed, drink:brew
  -> E191 `loop_detected` recurring count=3
  **severity=1** ticks=[392883, 394009, 395040]
- D47/D48 different-key executions closed the episode
  (suspend_job, labor_toggle); D49-D51 model suspended,
  queued make_barrel directly, rule queued craft
- D52 tick 395902 `task:stock_drink` failed again
  -> E218 `loop_detected` recurring count=3
  **severity=2** ticks=[394009, 395040, 395902]
  -> E219 `loop_blocked`: "task:stock_drink
  goal=drink:brew is blocked until its cause clears"

Block fired at advanced 4732 ticks (day ~4 of the run),
mid-run, in the same continuous run as the failures.

Post-block model course change (no `task:stock_drink`
row after D52; the four stock_drink rows in the whole
journal are D37/D42/D46/D52):

- D54 tick 396655 `build_workshop` goal=drink:barrels
  executed — carpenter workshop #28 built (more barrel
  capacity, the actual bottleneck)
- D56 tick 397426 `suspend_job` goal=needs:zasit-eat
  executed
- D57 tick 397558 `labor_toggle` goal=drink:brew-stock
  executed — HERBALIST enabled (gather side of drink)

Monitor: `STOP success-shape max_tick=397558
advanced=6388 post_block_model=3`, daemon loop paused
(200). Post-block snapshot (tick 397558, 1050-12-24)
carries at P1: "LOOP: task:stock_drink is blocked —
step 1/2 (task:make_barrel) failed: ... Do not retry
it at this site; work on the next goal instead (brew
and gather while drink and food are low)." Stocks then:
drink 4, food 126, wood 47, brewable 31 stacks — the
fort was recovering through the alternative routes
(gather/chop/barrels) while the blocked composite task
stayed off the table.

Journal totals: 57 decisions — llm 10 executed /
7 failed / 1 deferred; rule 18 executed / 2 failed /
19 deferred. Loop events exactly E191/E218/E219 above.

## Why it closed now (vs r2-1-m1-day NOT CLOSED)

- Multi-day: the stubborn loop needed ~4 days to
  establish (drink pressure cycling as barrels/wood
  lagged); the earlier attempts capped at ~1-3 days and
  the model changed course after single failures.
- Game-tick task waits (5c16f8f): decision cadence held
  at ~3 ticks/day even with 600-tick cook/barrel waits,
  so four same-cause failures landed inside the
  detector's 12-attempt recurring window.
- The failure that looped was a composite task
  (`task:stock_drink`) whose step timeout reason is
  identical each time; goal_key jitter
  (drink:stock -> drink:brew) did not split the key.

No general fix was needed or made. Known limits from
the register row stand as previously recorded
(fail-closed non-spatial block until cause clears /
restart; succeeding repeats keep backoff, not block).

## Suite / ruff

- Full offline suite (exact AGENTS invocation):
  9379 passed, 2 skipped, 13 deselected, 1989 subtests, exit 0. Proof-only change (no src/tests edits).
- Ruff: clean on proof scripts (bringup.py,
  relaunch.py, monitor.py).

## Teardown

`teardown_scratch.py teardown --stack
scratch/r2-1-single/stack.json` rc=0 — daemon 75445
SIGTERM exited gracefully, DF 74365 SIGKILLed
(cwd/display verified), Xvfb 73276 SIGTERM exited;
"stack 'r2-1-single-run' is DOWN (all pids gone, ports
free)"; `check` rc=0; ports 8812/5082 free, :182 socket
gone. Scratch state remains under `scratch/r2-1-single/`
in the main checkout for the coordinator; remove after
merge.

## Register

R2-1: single-run block+change-course remainder now
proven; row can close on merge with this proof cited
(detector + intervention + model-in-the-loop single
run). Row updated in the goal register as UNMERGED
pending coordinator merge.
