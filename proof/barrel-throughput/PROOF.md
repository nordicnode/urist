# barrel-throughput — proof

Track: empty-barrel throughput still binding. Branch
`track/barrel-throughput` off `origin/main` `dc1716a`. VM only;
live fort untouched (read-only journal query; all game actions
on scratch RPC 5057).

## Root cause (measured)

Live journal: drink 331u (decision 963, warn ~25), brewable
plants 109-156, wood 12-17, 1 Still, idle Carpenters. The model
brewed in batches sized to the empties on hand (x3/x5/x6,
959/967/970/976), draining them to 0; brewing then BLOCKED at
0 empty barrels (973/980/989) until the model improvised
make_barrel itself. The brew-warn floor (3) only fired inside
the drink warn/critical/trend/death branches — at drink 331
none ran — and under the LLM decider the rule engine runs only
as the safety net, which had wood/stone supply but no barrel
step. An empty barrel is a consumable (a brew holds it until
the drink is drunk), so empties return far slower than a batch
spends them; a floor gated on drink level cannot keep up.

Scratch baseline (brew-warn-base copy, staged disclosed: 3
empties unforbidden of 29 staged-forbidden, drink 23, 2 Stills,
food pile #15 max_barrels 9): model-like brew x3 queued via the
harness API drained empties 3 -> 1 as drink rose 23 -> 31
(above warn 20); further brew queues failed the precondition
("need 5 in total (1 empty barrel each), have 2"). Old-code
daemon journal: zero `drink:barrels` decisions across ticks
364644-366463. Carpenter latency measured in the fix run: one
barrel per ~1450 game ticks (polls 373324/374775/376216, jobs
9 -> 8 -> 7), so a x5 batch needs ~7250 ticks to refill behind
it — the refill must start before the batch lands, not at 0.
Food-pile claim was minor here: final census 1 empty in a pile
of 30 (pile saturated by drink/food barrels); new empties
accumulated brew-available. Wood interaction: barrel orders
drew wood 12 -> 7, wood supply refilled it to 14 in parallel.

## Fix

- `planner.py`: standing barrel supply step
  (`_barrel_supply_step`, needs P2) in `decide()` (2a2b, after
  wood supply) and riding the safety net on model ticks.
  Gated only on a Still standing, brewable plants in stock,
  citizens alive, wood not known 0 (known-0 stands down while
  wood supply refills; the queue would fail its precondition
  every tick). No double-fire: a drink-branch or model
  make_barrel/`drink:barrels` decision suppresses the copy;
  failure backoff (`blocked`) honoured both paths.
- Floor sizing from consumption: `_barrel_floor` = one brew
  batch per Still (`BARREL_SUPPLY_PER_STILL` 5 — critical
  queues x5/Still, model batches reached x6), at least the
  warn batch 3, capped `BARREL_SUPPLY_CAP` 10 so barrel orders
  cannot burn the whole wood reserve at once. All `_barrel_step`
  callers (warn/critical/trend/death/outcome) use it; queued
  MakeBarrel jobs (live CustomReaction / "MAKE WOODEN BARREL"
  shape) count toward it.
- Bed wood reserve is now the supply-floor deficit
  (floor - empties), not a flat 3.
- `docs/PLANNER.md` drink/wood sections updated;
  `wood_supply.py` floor comment updated.

## Live scratch proof

Scratch: Xvfb :157, DF RPC 5057, daemon HTTP 8847, df_dir
`scratch/barrel-throughput/df`, state `scratch/barrel-throughput/state`,
recorded in `scratch/barrel-throughput/stack.json` (re-recorded
on daemon restart for the fix run). Rule decider; brew pressure
= disclosed model-like brew batches queued via the harness API
whenever empties >= 3 and no brew job queued.

Fix run from the blocked shape (tick 368109: drink 45, empty 0,
wood 12, 2 Stills -> floor 10):
- Decision 21 barrel top-up deferred (survival budget cap,
  behind threat dig + wood stockpile); decision 29 tick 371105
  executed, barrel_jobs 0 -> 10.
- Empties 0 -> 1 -> 2 -> 3 (ticks 373324/374775/376216) while
  carpenter queue drained 9 -> 7; brew pressure x3 queued
  (jobs 1280-1282) with refill still in flight.
- Drink 47 -> 70 -> 79; second brew x3 queued (1319-1321);
  drink -> 92 -> 102, empties held 2-3, never 0 after refill
  began.
- Decision 72 tick 384160 top-up executed (barrel_jobs 2 -> 8,
  empty 2 + queued 8 = floor 10); empties -> 4, third brew x4
  queued (1369-1372); end tick 388773 drink 103, empty 3,
  barrel_jobs 6, brew_jobs 4, wood 8 (refilled from 7 to 14
  mid-run by wood supply).

Three sustained brew cycles over ~20k ticks with no
empty-barrel stall; drink buffer 45 -> 103 and holding.

## Tests

- New `tests/test_barrel_throughput.py` (13 tests) grounded in
  the live journal shape (drink 331, plants 147, wood 12):
  blocked shape makes barrels above warn, partial top-up,
  at-floor silence, queued-job guard (live reaction shape),
  per-Still floor + cap, no-plants/no-Still/wood-0 gates,
  carpenter build, critical P1 copy not duplicated, safety-net
  ride + model/backoff suppression.
- Expectation updates in `tests/test_brew_warn_priority.py`
  (8 tests, rationale comments): floor is now 5/Still, queued
  guard at 5, above-warn standing step fires (the old
  no-step expectation was the defect), trend shape covered by
  the standing step.
- Full offline suite (exact AGENTS invocation): 8988 passed,
  2 skipped, 13 deselected, 1959 subtests passed.
- Ruff: `ruff check src/ tests/ scripts/` — all checks passed.

## Teardown

`teardown_scratch.py teardown` on the recorded stack (daemon
43044 SIGTERM graceful, DF 38840 SIGKILL cwd/display verified,
Xvfb 38826 SIGTERM): "stack 'barrel-throughput' is DOWN (all
pids gone, ports free)", `check` rc=0. Scratch DF tree, state
and logs remain under `scratch/barrel-throughput/` in the main
checkout for the coordinator; remove after merge.

## Known gaps

- Survival budget contention: barrel top-ups deferred on
  individual ticks (decisions 21/48/55) behind threat/wood/
  held-log P2s; aging landed them within 1-2 decision ticks.
  The step now competes at P2 standing instead of not existing
  above warn, but 2 slots/tick remains binding on busy ticks.
- Single-carpenter throughput (~1 barrel/1450 ticks) is the
  refill rate; a fort brewing x5 batches faster than that
  still drains the floor. Parallel carpenter capacity was not
  added — the standing floor + early trigger keeps refill
  ahead of drink consumption at observed batch spacing.
