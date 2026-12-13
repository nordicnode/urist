# Outcome-verify proof — survival outcome verification + route escalation (2026-12-12)

Branch `track/outcome-verify` off main `b0abbf4`. Scratch stack:
display `:117`, DFHack RPC 5017, HTTP 8802, state dir
`~/.config/df-agent-harness-scratch-outcome-verify`, DF tree
`scratch/m2-embark/df`, saves copied from the live dated backup
lineage (`gen2-region6-01050-0-01051-11-19` copy, then the
food-chain scratch saves `food-zok-20261212-01051-11-21`).
Live fort read-only throughout (only a dated backup was copied;
the scratch DF tree's remote-server port was set 5001 -> 5017
for the run and restored to 5001 after teardown). The scratch
daemon (8802, loop paused) was stopped before the proof phases:
its paused loop re-paused the game against the driver. Driver:
`driver.py` in this directory; journals `journal-success.db` /
`journal-fail.db`, logs `success.log` / `fail.log`.

## Problem (from proof/food-chain/PROOF.md)

Gather/cook/brew ok=1 meant jobs spawned, never food yielded.
Repeated failure produced journal rows, not escalation, for
~200k ticks while edible stock sat at 0.

## Fix (deterministic planner level, not model prompt)

- New `src/dfagent_harness/outcome.py` (pure, no harness
  imports): route classification by action, per-(need,route)
  metric, verification windows (gather 3600, cook 4800, brew
  6000, butcher/farm infrastructure 7200 ticks), and an
  `OutcomeTracker`. Every executed ok survival action records
  an expected outcome (metric must rise above its tick-start
  baseline within the window; journaled `outcome_expected`).
  Later collects judge by PEAK (yield gets eaten/drunk, so the
  endpoint can sit at baseline): peak above baseline =
  `outcome_verified`; window expiry with no rise =
  `outcome_failed` and the route is banned for two windows.
  Unknown metric never fails a route (twice-window unknown
  drops unverifiable); clock rewind drops expectations; a
  repeat ok does not extend a pending deadline.
- `Planner.tick`: observe/verify before deciding; after decide
  (rule and model ticks alike) drop repeat decisions for
  outcome-failed routes and inject the next available route at
  priority 1 (`outcome_escalated`), or one blocked diagnosis
  per failed-set episode naming every missing route and why
  (`outcome_blocked`, goal `outcome:<need>:blocked`) instead
  of a journal row every tick. Ladders: food gather -> cook ->
  butcher -> fish -> farm; drink brew -> gather -> farm.
  Availability reads the same summary/sites as the survival
  rules. Fish is always unavailable today (no fishery kind /
  fishing action) and a built butcher shop still lacks a
  slaughter action — both named as missing routes, never
  silently skipped. A recovered need clears bans;
  `status()` carries `outcome_pending` /
  `outcome_failed_routes`. Summary gains `livestock` count
  (None when the units collect is missing, never 0).

## Live scratch proof (real mechanics)

Staging, disclosed: pending PrepareMeal orders block the rule
engine's own gather branch on this save (meal in flight), so
tick 1's gather decision is staged in the driver; everything
else — `act()`, collects, outcome recording, later real
`decide()` ticks, escalation — is the real planner against the
real game. Gather box is the food-chain derived rich box
`[80,89,55,90,99,55]`.

Success phase (save at 1051-11-19/21 state, tick 358630,
citizens 26, eat_now 0, drink 57, cookable 0, livestock 14):

- Tick 1: `designate_gather` executed ok, "marked 30 shrub(s);
  24 GatherPlants job(s) spawned";
  `outcome_expected food:gather ... expect eat_now > 0`.
- Advanced 2083 ticks: eat_now 0 -> 11, cookable 10,
  brewable_stacks 3. Tick 2 (real decide):
  `outcome_verified food:gather: eat_now 0 -> peak 11 within
  window`.
- Advanced a further 2514 ticks: eat_now 11, drink 47,
  citizens 26 throughout. `PHASE success OK`.

Fail phase (reloaded `food-zok-20261212-01051-11-21`, tick
360278, eat_now 0, drink 57, livestock 14): staged rich gather
executed ok (30 marked, 24 jobs, expectation recorded), then
every GatherPlants job (24, ids 3167-3190) suspended — jobs
spawned, workers never yield, the ok=1-without-yield shape.

- Advanced 2024 + 2513 ticks: eat_now stayed 0 at both
  collects (drink 57 -> 53 -> 45, citizens 26).
- Tick 3 (real decide): `outcome_failed food:gather: eat_now
  never rose above 0 in 3600 ticks (peak 0, now 0) — ok meant
  jobs spawned, not yield`, then `outcome_escalated food:
  gather failed -> butcher` (cook unavailable: meal already in
  flight / nothing cookable; livestock 14, no shop).
  Escalation decision `outcome:food:butcher` build_workshop
  executed ok: "butcher workshop #10 built at [99, 101, 55]
  (construction_stage 3)", with its own expectation recorded
  (`expect butcher_shops > 0`). Planner status:
  `outcome_pending ['food:butcher']`,
  `outcome_failed_routes ['food:gather']`. `PHASE fail OK`.
- Earlier fail attempt on the same fort (no verified workshop
  site that tick) produced the blocked diagnosis instead:
  `outcome_blocked ... cook: a meal is already in flight;
  butcher: no shop and no verified workshop site; fish: no
  fishery workshop kind or fishing action — missing route;
  farm: 1 plot(s) exist but no verified site for another...`
  — naming every missing route rather than repeating gather.
- Attribution limit, recorded honestly: the metric is
  fort-level. An inedible-only gather box (19 live shrubs,
  GRAPE/OATS/QUINOA/RASPBERRY/RED_BEAN/RYE/SPINACH/
  WHITE_MILLET, zero edible, scanned live) verified because
  background yield raised eat_now 0 -> 4. The need recovered,
  which is what the ladder exists for; per-route yield
  attribution is not claimed.

## Gate

- `tests/test_outcome_verify.py`: 14 passed (classification,
  malformed input, peak verification, failure + bounded ban,
  repeat-ok deadline, unknown-metric, rewind, planner-tick
  escalation to cook, verified gather, blocked diagnosis once
  naming cook/butcher/fish/farm, butcher shop build).
- Focused: planner + food-chain 539 passed.
- Full offline suite (exact AGENTS.md invocation): see
  HANDOVER.md in this directory for the final count.
- Ruff: clean on outcome.py / planner.py / tests / driver.
- Teardown: `teardown_scratch.py teardown --stack
  proof/outcome-verify/stack.json` rc=0 — DF pid 45531
  SIGKILLed, Xvfb pid 12633 SIGTERM exited, stack DOWN, ports
  5017/8802 free, display :117 socket gone. Scratch daemon
  (pid 16093) was stopped earlier via scratch_daemon stop.
  Scratch DF remote-server port restored 5017 -> 5001.
