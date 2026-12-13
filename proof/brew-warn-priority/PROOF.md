# brew-warn-priority — proof

Track: drink/brew warn priority + barrel supply. Branch
`track/brew-warn-priority` off `origin/main` `875d2ad`. VM only;
live fort untouched (read-only journal query; all game actions
on scratch RPC 5032).

## Audit (measured)

Live-save copy (tick 331246, 17 citizens): drink 224u/23 stacks,
empty barrels 8 of 31 total, brewable 9 fresh / 13 rotten stacks,
1 Still, 1 Carpenters, wood 20, no stockpile. Drink warn =
max(20, 17) = 20.

Baseline staging (disclosed Lua: drink trimmed to 18u, empty
barrels forbidden to 0, brewable 9 stacks left): old-code rule
daemon tick 1 (331246) proposed **no brew and no barrel step at
all** — K1 forbids P3 deferred, second-Still build P2 executed;
tick 2 (334400) still no drink-chain decision, drink 17. Warn
brew was P3 (non-survival budget) and the warn branch had no
step for 0 barrels / 0 plants / no Still; barrels were only
made at critical with exactly 0 empty, x3 with no queued guard.
Trend-warn brew was P3 (food trend warn already P2); K1/K4 P3;
model make_barrel derived production P3; thirst-death branch
only logged the barrel block.

Two more defects found live during the fix run:

1. **Food-pile barrel claim.** Once the food stockpile existed
   (max_barrels 9), every new empty barrel was hauled into it;
   brews queued against the empty count cancelled "Needs empty
   food storage item" while the only empty barrel (10387) sat
   idle inside pile #15. `empty_barrels` counted pile-resident
   and in-job empties.
2. **Outcome escalation gathered instead of making barrels.**
   Brew outcome-failed (the cancels above, drink never rose in
   6000 ticks, ban 12000) and the ladder escalated to gather
   repeatedly with 23-48 brewable stacks already in stock; the
   barrel link had no route. First barrels-route metric
   (available empties) false-failed live: 3 barrels made, empty
   peak 1 (claimed between collects) — metric is total barrels.

Also caught live: a queued barrel job is CustomReaction /
"MAKE WOODEN BARREL" (jobs 893-895), not a MakeBarrel job type;
the first queued-guard counted the wrong shape.

## Fix

- `planner.py`: warn drink chain P2 parallel (brew, brew-short/
  zero-plant gather, barrel top-up, Still build); shared
  `_barrel_step` tops empty + queued MakeBarrel jobs to
  `EMPTY_BARREL_FLOOR` 3 (one warn batch) at the carpenter or
  builds one — used at warn P2, critical P1, trend-warn P2,
  thirst-death P1, outcome escalation P1. K1/K4 P2.
- `survival.py`: trend-warn brew P2.
- `stocks.lua`: `empty_barrels` = brew-available (not forbidden,
  not in_job, not stockpile-resident).
- `outcome.py`: drink ladder brew → barrels → gather → farm;
  barrels metric = total barrels; classify make_barrel /
  drink-goal carpenter build.
- `decision_llm.py`: model make_barrel (queue_job + task)
  derives needs P2.
- `docs/PLANNER.md` drink section updated.

## Live scratch proof

Scratch: Xvfb :133, DF RPC 5032, daemon HTTP 8821, df_dir
`scratch/brew-warn-priority/df`, states `state` (baseline +
first fix run) and `state2` (clean final-code run), recorded in
`stack.json` (re-recorded after a VM restart killed the first
stack mid-proof; fort reloaded from daemon quicksave, then the
clean run restarted from the warn-state save, drink 10u, empty
barrels 2, brewable 26 stacks, fresh journal).

Final-code run (state2, rule decider, survival 2 / other 1):
- Tick 349863 id6: brew x2 P2 executed (jobs 1108/1109).
- Drink 10 → 7 → 19 (brew completed, outcome_verified
  10 → peak 19).
- 352570 id25: barrel top-up x2 P2 executed; 354105 id32: x1;
  K1 forbid-cooking P2 executed id26.
- 355352 id39: brew x1 P2 executed; 356795 id45: barrel x1 P2.
- Drink 15 → 28 (above warn 20), held 28 → 27 → 26 across
  ticks to 364279 with no drink-chain deferral starving it;
  kitchen cook-ban cleared on recovery (id81).
- Earlier fix run (state): barrel step x3 executed id38
  (jobs 893-895) from 0 available empties; queued-guard held
  (no duplicate order while 3 queued); pile-resident empty
  excluded from the count live (empty 1 → 0 with barrel 10387
  in pile #15).

Buffer built from drink 10 and held above warn; brew/barrel
steps executed on the survival budget alongside aged
production, not deferred behind it.

## Tests

- New `tests/test_brew_warn_priority.py` (16 tests): warn
  zero-barrel step, brew+barrel parallel P2, floor/queued
  guards (live CustomReaction shape), carpenter build, zero-
  plant and brew-short gather P2, Still build P2, trend brew +
  barrel top-up P2, critical queued guard, model derivation,
  stocks.lua static pin, outcome ladder/classify/metric.
- Expectation updates: test_planner (warn gather/brew P2),
  test_kitchen (K1 P2), test_decision_llm (make_barrel needs
  P2), each with rationale comment.
- Full offline suite (exact AGENTS invocation): 8812 passed,
  2 skipped, 13 deselected, 1961 subtests passed.
- Ruff: `ruff check src/ tests/ scripts/` — all checks passed.

## Teardown

`teardown_scratch.py teardown` on the recorded stack (daemon
6358 SIGTERM graceful, DF 2596 SIGKILL cwd/display verified,
Xvfb 1811 SIGTERM): "stack 'brew-warn-priority' is DOWN (all
pids gone, ports free)", `check` rc=0, ports 5032/8821 free.
First stack was wiped by a VM restart (all processes gone);
stack re-recorded on rebuild. Scratch DF tree and journals
remain under `scratch/brew-warn-priority/` in the main
checkout for the coordinator; remove after merge.

## Known gaps

- Survival budget contention remains: eat-suspends/held logs/
  farm steps deferred brew/barrel steps on individual ticks
  (ids 71/77/87/94). The chain now competes at P2 instead of
  P3/absent, but 2 slots/tick is still the binding constraint
  on busy ticks.
- Wood ran to 1u by proof end (barrels + beds + crafts); no
  wood-supply step was added — barrel making will stall on
  wood like every carpenter job.
- Outcome gather classification: `outcome:drink:gather`
  classifies as food gather (goal does not start with
  "drink") — pre-existing, observed live, not fixed here.
