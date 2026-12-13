# safety-net-drink — proof

Branch `track/safety-net-drink` off `origin/main` (`c0f5f08`).
VM only; live fort untouched (all game work on scratch RPC
5058 / HTTP 8848 / display :158).

## Audit: decide()-only remainder (RR3-5 head)

Already in net before this track: threat/seal/shelter, craft
+ cook relief, meeting area, idle hands, corpse burial,
urgent well/pump, food stockpile, farm + PLANT, wood supply,
barrel supply, stone supply (incl. below-floor MINE),
manager/broker appoint.

Must fire deterministically on model ticks (this track):
drink chain rule 2 (brew/gather/barrels/Still at critical
P1 + warn P2, second Still), food chain rule 2b (cook/gather
critical/warn), survival labors 1b (HERBALIST/BREWER/COOK/
MILK/BUTCHER), miner labor 1c (MINE, at/above stone floor),
eat/drink boundary 1e/1e4 suspend/resume. Before this, the
only deterministic route on a model tick was the survival
escalation ladder: ONE candidate per tick after 2
confirmed-ignored ticks (1 for boundary/immediate), so
parallel warn brew+cook, the toggles staffing them, and the
gathers queued behind each other at planner cadence.

Still decide()-only / escalation-only (named, not fixed
here): trend survival 2b2 and death-diagnosis 2d (fire days
ahead of the level lines — ladder patience is not binding),
kitchen exclusions 2b1, animal routes 2b3, fishing 2b4
(multi-step routes), last-dwarf-insane 1d2, no-able-worker
1d, imminent-break guard beyond relief, construction
boundary 1e2/1e3, distress/hospital/mood/justice,
production/clothing/beds/industries, expansion digging +
farm scaling, trade depot. RR3-5 stays OPEN for these.

## Root cause (second, measured offline)

Rule 1b fired only at critical/trend. With zero BREWER
holders `_brew_affordable` caps at 0, so at warn no brew row
existed at all and no toggle fired either — the warn chain
stalled for the whole warn band until critical. Same shape
for COOK (meal order queued, nobody works it) and
HERBALIST (gather designated, nobody gathers).

## Fix

- Extracted decide() blocks verbatim into shared
  `_survival_labor_decisions`, `_miner_labor_decisions`,
  `_boundary_decisions`, `_drink_decisions`,
  `_food_decisions` (verified: every original line present
  modulo `decisions.append`→`out.append`, section-gate
  reads, claimed-list site discipline, and the 1b reason
  wording). decide() calls them whole (1b one toggle/tick,
  held logs journaled) — parity pinned by the existing
  suite.
- Net calls them after threat, before relief: boundary,
  labors, drink, food, at decide() priorities (needs
  P1/P2 = survival budget; 2 slots/tick, deferred rows
  age). Held logs filtered (well precedent). Gathers gated
  by `_gather_gate_open` (VG-35 sole-dwarf construction +
  LP-26 backlog cap, decide()'s tail-strip checks).
- 1b in the net: all unmet wants proposed at once on
  distinct dwarves (PLANT excluded — farm rule owns it);
  budget + aging sequence execution. 1b condition extended
  to the warn lines in both paths.
- No double-fire: blocked keys skip; model brew/cook/
  gather/labor-enable/suspend/Still-build suppresses the
  net copy (`_model_suppresses_survival`, family-level —
  counts/boxes differ, the job is the same); idle-hands and
  stone toggles suppress same-labor only; the escalation
  ladder skips candidates the net already carries this tick
  (its count tracks only model proposals, so it would
  otherwise inject a duplicate brew/cook/suspend).
- Boundary resume maps threaded into the net; landed
  suspend/resume updates them by goal-key prefix whichever
  path proposed the row.
- Each net block isolated in its own try/except: one
  malformed block degrades to no rows for that block.

## Live scratch proof (model mode, empty model actions)

Scratch copy of brew-warn-base (17 citizens, tick 364643,
2 Stills, Kitchen, Carpenters, brewable stacks 54, cookable
stacks 9 after staging). Daemon `decider="external"`,
advance 600; driver posted `actions=[]` every tick.

Disclosed staging (Lua, scratch only): drink trimmed/
forbidden to 18 usable (warn 20), eat-now forbidden to 12
usable (warn 17), 4 empty barrels unforbidden, HERBALIST/
BREWER/COOK stripped from all citizens (9 labors; holders
0/0/0). MINE holders (2) left — 1c pinned offline.

Run (journal ids, all `rule`/`safety_net`, zero model
actions, zero survival_escalation events):
- Tick 364643: HERBALIST toggle executed (11, holders
  0→1); BREWER (1), COOK (2), barrels (3), food:cook (4),
  food:gather (5) proposed, deferred by survival budget
  behind shelter dig + HERBALIST.
- Tick 365527: COOK toggle (21) + food:cook order (22)
  executed; drink 17, eat_now 12.
- Tick 366162: second HERBALIST executed (30, holders 2);
  BREWER deferred again behind shelter dig.
- Tick 367390: BREWER executed (38, holders 0→1),
  food:gather executed (39); drink 15, eat_now 12.
- Tick 368150: drink:brew proposed (47), deferred behind
  shelter door + farm crop; eat_now 16 at 369338.
- Tick 369338: HERBALIST #3 (57) + BREWER #2 (58)
  executed (backlog/2-Still wants); eat_now 21 at 369964.
- Tick 369964: drink:brew executed (65); eat_now 24,
  barrels 4→3 at 370922 (brew in flight).
- Census 371929: **drink 24, eat_now 27** — both above
  warn, recovered unaided. Drink dipped 18→15 while the
  chain staffed itself; food never dipped below 12.

Budget contention is the honest limit: brew execution
waited ~5 planner ticks behind shelter-route steps, farm
crop, and the labor wants themselves (all P2, aging
rotates). Still strictly ahead of the old shape (ladder:
brew candidate only after BREWER existed, then 2 ignored
ticks, one candidate at a time). Barrel top-ups failed
ok=0 twice (12, 40; wood 1u — precondition), wood chop
executed later (70); barrels never bound the brew (4
empties staged).

## Tests

`tests/test_safety_net_drink.py`: 15 tests, fixtures the
live observe dump (Bomrek 15201 HERBALIST+BREWER+COOK+PLANT,
Udil 15196 MINE) with brew-warn staged mutations. Covers
warn/critical brew+cook parallel, all-wants distinct-dwarf
toggles incl. MINE, decide one-toggle parity, zero-brewer
warn chain, plants-binding gather, backlog gate, held logs
off net, model suppression x2, blocked keys, merge dedup,
boundary suspend + model-suspend suppression, malformed
state fail-closed.
Expectation updates with rationale comments:
`test_hunger_preemption` boundary-first-tick (net row, no
ladder duplicate) and 7 `TestSurvivalEscalationTick` tests
(net-first brew/gather/suspend; ladder coverage retained
where a model proposal suppresses the net — futile/forged/
unverifiable/dying-futile/mocked-net cases unchanged).
Full offline suite (exact AGENTS invocation, main checkout
venv): see SELF-REVIEW.md. Ruff clean.

## Teardown

Scratch stack recorded (`stack.json` in
`scratch/safety-net-drink/`): daemon 50402, DF 50240, Xvfb
50226, display :158, HTTP 8848, RPC 5058.
`teardown_scratch.py teardown` + `check` rc=0: stack DOWN,
all PIDs gone, ports 5058/8848 free. Live stack untouched.
