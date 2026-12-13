# outcome-classify-audit — proof

Track: audit `outcome.classify` against every action/goal_key
the planner+model can emit; fix generally with a completeness
test. Branch `track/outcome-classify-audit` off `origin/main`
`1d114f1`. VM only; live fort untouched (all game actions on
scratch RPC 5053).

## Audit table (before fix)

| Shape (emitter) | Before | Class |
|---|---|---|
| `designate_gather` goal `outcome:drink:gather` (outcome ladder) | food gather, metric eat_now | misclassified family — live on brew-warn proof; brewable-only yield false-fails, bans FOOD gather, drink gather never verified/banned (self-banning) |
| `build_farm_plot` goal `outcome:drink:farm` | food farm | misclassified family |
| `build_workshop` carpenter goal `outcome:drink:barrels` | None | unclassified (goal does not start with "drink") |
| `designate_gather` goal `kitchen:buffer:gather` (K4 brew-buffer) | food gather | misclassified family |
| `build_workshop` kind `Butcher`/`Fishery`/`Carpenter`/`Still` (model, catalog example capitalised) | None | unclassified (classify matched lowercase only; action layer lowercases) |
| `task:make_barrel`, `task:stock_drink` (model composed tasks) | None | unclassified — no record, ban bypass |
| `manager_order_create` job_type `MakeBarrel` (catalog example) | None | unclassified |
| `queue_job` `slaughter_animal`, `mark_slaughter` (animal planner, `food:slaughter*`) | None | unclassified yield (only the shop build classified) |
| `build_workshop` still (`drink:still*`) / kitchen (`production:kitchen`) | None | unclassified infrastructure |
| `labor_toggle` BREWER/COOK/BUTCHER/HERBALIST/PLANT | None | unclassified (only FISH/CLEAN_FISH classified) |
| carpenter build (drink goal) | drink barrels, metric total_barrels | metric mismatch — building a carpenter makes no barrel; false-fail bans make_barrel, the remedy (self-banning) |
| fishery build, FISH/CLEAN_FISH labor | food fish, metric eat_now | metric mismatch — infrastructure/enabling judged on eventual yield |
| `set_farm_crop` / `task:farm` planting | food farm, record-excluded but ban-dropped | self-banning — planting the existing plot dropped while the plot-build route was banned (the remedy excluded itself) |
| `queue_job` cook (`food:cook:trend`, model) | None | deliberate, kept: direct PrepareMeal produces nothing (live 2026-12-04); crediting it would ban the manager-order cook that works |
| milk/pasture/farmer's workshop, kitchen exclusions, stockpiles, trade | None | deliberate, kept: no ladder route / no yield metric; state-guarded by animal/kitchen rules. Now explicit allowlist, not silent |
| gather/farm with derived digest goal (`designate_gather:<digest>`) | food default | kept: intent unknowable, edible is the stricter test; model slugs naming a need segment (`gather-for-brew`) now parse |

## Fix

- `outcome.goal_need`: segment scan — `outcome:drink:*`,
  `drink:*`, `food:*`, `kitchen:buffer:gather`, model slugs.
- `outcome.classify`: task:make_barrel/stock_drink, manager
  MakeBarrel, slaughter/mark_slaughter, still/kitchen builds,
  survival labor enables, kind lowercasing.
- Per-action honest metrics (`metric_for` + `ROUTE_METRICS`):
  infrastructure builds move building counts (stills /
  kitchens / carpenter_shops / fishery_shops / butcher_shops /
  farm_plots), yield steps move stock (drink / meals /
  total_barrels / brewable_units / eat_now). Journal rebuild
  accepts any metric in the route's set, no other.
- Enabling steps (planting, labor enables) classify for
  identity but never record and are never ban-dropped
  (`records_expectation`; planner drop check uses it).
- Completeness test (`tests/test_outcome_classify_audit.py`,
  16 tests): enumerates ACTIONS (49), JOB_SPECS (40),
  TASK_DEFS (23), WORKSHOP_CATALOG kinds (24), UNIT_LABORS,
  manager job_types, and every goal_key literal in src/;
  each must classify or sit in an explicit allowlist with a
  reason (exact-equality both directions, stale allowlist
  fails). Canonical escalation shape per ladder route must
  classify back to its own route.

## Live scratch proof

Scratch: Xvfb :151, DF RPC 5053, daemon HTTP 8843, df_dir
`scratch/outcome-classify-audit/df` (main checkout), state
`scratch/outcome-classify-audit/state`, save `brew-warn-base`
(live-save copy, 1050-11-24, 17 citizens, drink 23, edible
96, brewable 127u), rule decider, stack recorded in
`scratch/outcome-classify-audit/stack.json`.
Disclosed staging: drink trimmed 23 -> 18 by Lua (below warn
20); journal seeded with `outcome_failed` drink:brew +
drink:barrels rows (ids 30/31, tick 364643) so the ladder's
next route is gather.

- Tick 364644: `outcome_escalated` "drink: barrels/brew
  failed -> gather; drink still at 18u (warn 20)".
- Decision 9: `designate_gather` goal `outcome:drink:gather`
  executed, 18 shrubs marked in [175,94,55,185,104,55].
- Event 54: `outcome_expected` **"drink:gather via
  designate_gather (outcome:drink:gather): expect
  brewable_units > 127"** — under the old code this row read
  food:gather / eat_now.
- Tick 365613: ladder re-injected gather (decision 19
  executed) while the expectation was pending; no duplicate
  expectation row (repeat ok does not extend the deadline).
- Tick 367472: event 71 `outcome_verified` **"drink:gather
  via designate_gather: brewable_units 127 -> peak 148
  within window"**. (Event 72: the expansion farm plot also
  verified food:farm farm_plots 2 -> 3.)

## Tests

- New `tests/test_outcome_classify_audit.py` (16 tests):
  completeness enumeration, goal shapes, drink-gather
  record/verify/ban family, infrastructure metrics,
  enabling-step exclusion, ban-drop remedy kept, rebuild
  metric gate, malformed table.
- Full offline suite (exact AGENTS invocation): 8955 passed, 2 skipped, 13 deselected, 1959 subtests; 1 failure (test_dfh stale-pid fake-daemon proc died under parallel load) passes alone on rerun and touches no file in this diff.
- Ruff: `ruff check src/ tests/ scripts/` — all checks passed.

## Teardown

`teardown_scratch.py teardown` on the recorded stack (daemon
29354 SIGTERM graceful, DF 28696 SIGKILL cwd/display
verified, Xvfb 28672 SIGTERM): "stack
'outcome-classify-audit' is DOWN (all pids gone, ports
free)", `check` rc=0, ports 5053/8843 + display :151 free.
Scratch tree/journal remain under
`scratch/outcome-classify-audit/` in the main checkout for
the coordinator; remove after merge.
