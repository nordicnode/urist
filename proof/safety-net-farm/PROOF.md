# safety-net-farm — proof

Branch `track/safety-net-farm` off `origin/main` (`2e36e7a`).
VM only; live fort untouched (all game work on scratch RPC
5044 / HTTP 8834 / display :142).

## Root cause

The farm rule (surface crop set, urgent underground staple
build) lived only inside `decide()`. The daemon derived
`farm_plan` every tick and `_decide_tick` passed it to
`decide()`, but not to `_safety_net_decisions` — so on model
ticks (qwen4 primary) no farm step could fire deterministically.
Live: food 0 edible, dwarves starving (decision 860); PLANT
labor model-improvised (decision 859). PLANT also existed only
in `decide()` rule 1b, under critical/trend conditions.

## Audit: decide() survival steps vs safety net

Already in net before this track: craft relief, cook relief,
meeting area, idle hands, corpse burial, urgent well, urgent
pump, food stockpile, wood supply, manager appoint, broker
appoint.

Fixed here: farm crop set (fallow + seeded), urgent
underground farm build (surface biome dead / food-drink
critical), PLANT labor toggle.

Still decide()-only (enumerated, not fixed here — each is
either escalation-covered, multi-step stateful, or not a
single deterministic step): threat response / seal-unseal /
shelter route; survival labor 1b for HERBALIST/BREWER/COOK/
MILK/BUTCHER; miner labor 1c; last-dwarf-insane handling;
imminent-break guard beyond relief; no-able-worker; eat/drink
boundary suspend/resume; construction boundary + suspended
construction; drink chain (brew/barrels/still/gather); food
chain (gather/cook holds); animal routes; fishing route;
kitchen exclusions; trend survival; death-diagnosis responses;
distress; hospital; strange mood; justice; production
workshops/clothing/beds/industries; expansion digging and
farm scaling (P5 surface build stays rule-tick); trade depot.
Survival escalation injects decide()'s survival step on model
ticks for several of these; the net is the always-on floor.

## Fix

- Extracted decide()'s farm block verbatim into shared
  `_farm_decisions(..., net=False)` (verified: original block
  lines 6081–6299 present byte-identical modulo
  `decisions.append` → `out.append`).
- Net calls it with `net=True`: keeps only P2 `needs`
  `set_farm_crop` / `build_farm_plot`. P5 peacetime surface
  build and fallow/held logs stay rule-tick work.
- PLANT toggle in the shared rule: fires when planting work
  exists (this tick's crop set / plot build, or a built plot
  already carrying a crop) and sane PLANT holders < want
  (2 while food/drink critical, else 1). Rule 1b ranking,
  insane holders don't count, unknown labors fail closed,
  goal key `labor:PLANT:<id>` shared with 1b. In decide(),
  suppressed if 1b/1c already toggled a labor that tick.
- No double-fire: net skips blocked goal keys; a model crop
  set on the same plot, any model farm-plot build, or a model
  PLANT enable suppresses the net copy; `_merge_safety_net`
  build-kind dedup now includes `build_farm_plot`.
- Order (measured live, below): farm before wood in net
  order; crop set before plot build within the farm rule.
  The crop set is ripen-windowed (growdur 300 = 25 days) and
  instant; wood felling and the underground build are not
  time-boxed, and build execution waits burn game ticks.

## Live scratch proof (model mode, empty model actions)

Scratch copy of live save `gen2-region6-01050-0-01051-02-19`
(Zokunthob, 1051-03-01, year tick 67718, 17 citizens, drink
276, food 57, edible raw 0, seeds 153, wood 5). Daemon
`decider="external"`; driver posted `actions=[]` every tick,
so no farm/PLANT action can be the model's.

Disclosed staging (Lua, scratch only): plot #5 (96–98,
102–104, z55) crop cleared (`plant_id` 9 → -1 all seasons),
its 9 planted RYE seed items detached and flagged
`garbage_collect`, PLANT stripped from sole holder Zasit
Nerreg (10127). Result: fallow seeded plot, 0 PLANT holders,
0 PlantSeeds jobs. Run 3 also used `advance_target_ticks=300`
(more planner ticks per game day; survival budget unchanged
at 2/tick).

Run 1 (advance 1200, farm after wood): net farm-crop,
underground build and PLANT toggle fired tick 1 (ids 2–4,
deferred by survival budget); PLANT executed via escalation
ids 7/13 (holders 0 → 2); underground plot built as net row
id 16 (96,92,54, building 15); farm-crop deferred 3 ticks,
aged to effective P1, then vanished — season plan named no
crop for either plot at tick 77157: 19.7 days left in spring
< 25-day ripen need (growdur 300, probed live for RYE /
MUSHROOM_HELMET_PLUMP / WHITE_MILLET / QUINOA). Budget
contention + ripen window is a real measured failure mode;
it motivated the two order changes above. Run 2 confirmed
the build-first variant burns the window in execution waits.

Run 3 (final code): tick 67718 net rows deferred: underground
build (1), PLANT:10201 (2), wood chop/stockpile (3/4);
executed: escalation slaughter-mark (5), **net
`needs:farm-crop` set_farm_crop ok (6)** — RYE plant_index 9,
building 5, seeds_have 29, 9/9 tiles plantable. Tick 68359:
**PLANT toggle executed (7)** — Mistêm Uristalis 10201, PLANT
on (net proposed it tick 1; escalation executed the same goal
key tick 2 — wording precise: net firing is deterministic,
execution credit is escalation's). Holders 0 → 1.
Probes: tick 70020 planted 1, grow_counter 1; 70955 planted
1, gc 10; 71828 planted 2, gc 19,5. Crop planted and growing
with zero model actions. Underground build row id 8 executed
tick 68359 with ok=0 (detail not captured; run 1 proved the
same step building successfully as a net row).

## Tests

`tests/test_safety_net_farm.py`: 15 tests, fixtures grounded
in live observe fixture `observe-athelunol.json` (7 citizens,
PLANT holder Bomrek 15201, seeds 30u) and live plot shape
(FarmPlot stage 3, `crop_index=-1` fallow, 86/RYE standing).
Covers crop set on model tick, PLANT want 1/2, biome-dead
underground build, no logs/P5 on net, no-plan fail-closed,
blocked key, model suppression x3, standing-crop toggle,
malformed plan/state fail-closed, decide sharing, no
double-toggle with 1b, farm-before-wood order.
Targeted: 15 passed; `test_planner.py -k "Farm or Labor"`:
55 passed. Ruff clean. Full offline suite (exact AGENTS
invocation, main checkout venv — worktree has none):
8878 passed, 2 skipped, 13 deselected, 1960 subtests passed
(393.85s).

## Teardown

Scratch stack recorded (`stack3.json`): daemon 38115, DF
38038, Xvfb 29587, display :142, HTTP 8834, RPC 5044.
`teardown_scratch.py teardown` + `check`: stack DOWN, all
PIDs gone, ports 5044/8834 free, display :142 free. Earlier
runs' daemon/DF PIDs (29824/29601, 36797/36554, 36279) were
stopped/killed by verified PID+cwd during reloads; Xvfb
29587 served all runs and is down. Live stack untouched.
