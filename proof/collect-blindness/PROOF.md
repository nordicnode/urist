# Collect-blindness proof — survival sections degrade, expansion fired (2026-12-12)

Branch `track/collect-blindness` off main `b0abbf4`. Scratch
stack: display `:116`, DFHack RPC 5016, HTTP 8801, state dir
`scratch/collect-blindness/state`, DF tree
`scratch/collect-blindness/df` (hardlink copy, save copied
real), save `blind-zok-20261212` copied from the live dated
backup `gen2-region6-01050-0-01051-11-28` (1051-11-28,
26 citizens, drink 45, food 1). Live fort untouched (no live
ports used; reload left other DFs alone).

## Diagnosis (profiled first)

The flat 30 s section timeout is a cliff exactly on the two
survival helpers. Baseline collect on the scratch fort while
two other DFs ran on the 1.5-CPU VM (no induced burners yet),
paused, tick 369484:

- `units.lua` 80,492 ms, `stocks.lua` 78,604 ms — both blew
  the 30 s budget and only landed via the new retry (below);
  every other helper ≤1.5 s. `errors=[]`, drink 45, food 1,
  citizens 26 read correctly.
- Pre-fix, both sections would have timed out and been
  recorded under `errors`; `_summary` reads missing stocks as
  drink/food unknown (survival abstains) while buildings/jobs
  still read fine, so expansion/production/nobles rules fired
  and spent the tick over a fort at food 1. Food-chain audit
  measured the same shape live (stocks ~29.6 s, units
  ~27.5 s; two daemon ticks emitted only jail-log +
  food-stockpile, no survival decision).

## Fix (general mechanism)

- **Blindness gate** (`planner.survival_blind_sections`,
  `_blind_gate`): a collect that attempted stocks/units and
  failed/degraded on either (errors entry, missing section,
  or malformed drink/food/citizens/hostiles in a collect
  document; partial collects scope via new
  `meta.sections`) is survival-blind. `decide()` then emits
  only survival decisions (threat P1, needs P1/P2) and logs,
  plus one `collect:blind-hold` log naming the blind
  sections and every held decision. `Planner.tick()` re-applies
  the gate after all injections (manager-office, prerequisite
  dig, survival escalation) and journals held rows `blocked`
  with the reason + a `collect_blind_hold` event — model,
  safety-net, and rule rows alike. Partial hand-built states
  (no collect markers) keep the old decide() contract.
- **Survival-section retry** (`observe.collect`): a failed
  stocks.lua/units.lua on a full-budget collect (timeout
  ≥30 s) retries once at 90 s after a connection reset
  (gather-probe precedent; game paused for tick collects, so
  wall time only). `meta.section_retries` records it;
  `section_ms` covers both attempts. Fast polls never retry.
  The gate is the backstop when the retry also fails.

## Live scratch proof (induced contention)

Six CPU burners + the other DFs on the VM, fort paused
throughout (tick 369484 before and after):

1. **Degraded collect** (`timeout=29`, below the retry
   floor, so no retry): errors on units/stocks/items/
   caravans, `blind=['stocks','units']`, took 327.9 s
   (server-side queueing behind timed-out Lua; proof client
   timeout 120 s inflated the stocks leg — gate result
   unaffected).
   - `decide(degraded)` → only logs:
     `collect:blind-hold` + `justice:jail`; **0 non-survival
     decisions emitted**.
   - `Planner.tick(degraded)` with a model decider proposing
     expansion dig + production craft + survival log:
     records `needs:craft blocked`, `expansion:hall
     blocked`, `collect:blind-hold logged`, `drink:check
     logged`; journal rows match (held rows credited
     `llm:proof`, hold row `rule`); event
     `collect_blind_hold: blind on stocks, units; held 2
     non-survival decision(s): needs:craft, expansion:hall`.
2. **Retry collect** (`timeout=30`, same burners):
   `retries={'units.lua':1,'stocks.lua':1}`, `blind=[]`,
   drink 45 / food 1 / citizens 26 recovered (map/burrows
   still timed out — non-survival, gate correctly stayed
   open). `decide(recovered)` emits expansion again
   (`expansion:food-stockpile`, `expansion:farm`) — the gate
   lifts on a clean survival collect.
3. Baseline leg above is the retry's quieter proof: both
   survival helpers >78 s, recovered, `errors=[]`.

Survival-still-fires leg: offline fixture proof (units-blind
state still emits the drink-critical still build while
expansion/nobles are held; stocks-blind holds to the log) in
`tests/test_collect_blindness.py`, plus the live survival log
firing through tick() above. No live survival *action* was
executed on the degraded state — both sections were blind, so
holding honestly was the correct outcome.

## Gate

- `tests/test_collect_blindness.py`: 17 passed (detection
  table incl. malformed inputs, decide gate, tick journaling,
  collect retry/fast-poll/partial-collect).
- Focused: planner 525 (1 pin updated: malformed-citizens
  craft queue is now blindness-held, asserted), observe +
  tick-collect-latency + stocks-timeout + throughput green
  (2 error-text pins updated for the retry note).
- Full offline suite (exact AGENTS.md invocation, worktree,
  main venv): 8573 passed, 2 skipped, 9 failed — 8 known
  worktree install-supervisor failures + 1 scratch-daemon
  mkdir failure under home disk-quota exhaustion during the
  run; the latter rerun green after freeing space (18 passed
  with the new tests). Pre-push self-review done: malformed
  state/section inputs fail closed, held-row journal credit
  honest per decider, no duplicated gate logic (one
  `_blind_gate`, three call sites).
- Ruff: clean (`ruff check src/ tests/`).
- Teardown: stack recorded at
  `scratch/collect-blindness/stack.json` (daemon 19602, DF
  17049, Xvfb 14928); teardown rc=0 (daemon SIGKILLed after
  180 s SIGTERM grace under load, DF SIGKILLed, Xvfb exited),
  check rc=0, ports 5016/8801 free, :116 socket gone.
