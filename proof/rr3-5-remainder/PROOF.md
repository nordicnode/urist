# rr3-5-remainder — proof

Branch `track/rr3-5-remainder` off `origin/main` (`6a44113`).
VM only; live fort untouched (all game work on scratch
display :196 / DF RPC 5096 / HTTP 8896, own DF copy under
`scratch/rr3-5-remainder/df` in the main checkout, save
`brew-warn-base`). Stack file:
`~/workspace/df-agent-harness/scratch/rr3-5-remainder/stack.json`.
Approved by Mikey 2026-12-14 10:38 PT after the first
attempt was blocked at worktree creation.

## Scope

The RR3-5 subset named in the track brief: trend survival
2b2 (+ trend-warn barrel top-up), death-diagnosis 2d,
distress 2c, hospital 2e. These lived in decide() only:
on model ticks a trend-critical brew waited for the
escalation ladder's patience, a thirst-death response
fired one candidate after the ignored count, the distress
log never journaled, and a wounded fort got no hospital
zone/staffing step unless the model chose it.

RR3-5 remainder after this track (honest, still OPEN):
last-dwarf-insane 1d2, imminent-break guard beyond
relief, no-able-worker 1d, construction boundary
1e2/1e3, animal routes 2b3, fishing 2b4, kitchen
exclusions 2b1, strange mood 2f, justice 2g,
production/clothing/beds/industries, expansion digging
+ farm scaling, trade depot.

## Fix

- Extracted decide() blocks 2b2/2d/2c/2e verbatim into
  shared `_trend_decisions`, `_death_decisions`,
  `_distress_decisions`, `_hospital_decisions`
  (scripted extraction; transformations limited to
  `decisions.append`->`out.append`, section-gate reads
  recomputed from the summary, claimed/prior list for
  site discipline and death escalation, and credit
  preservation when death escalation re-keys a net row).
  decide() calls them whole at the same position (held
  logs journaled, death escalation re-keys its list in
  place) — parity pinned by the existing suite plus a
  pinned pre-existing shape (trend brew + thirst death:
  identical-action dedup keeps the trend copy, verified
  identical on origin/main).
- Net runs them after the level drink/food chains,
  before relief, at decide() priorities. Death
  escalation re-keys only the net's own rows (`prior`
  is the net list); a model row is never re-keyed.
  Threaded into the net: deaths/refuted/hospital
  step+zone site/fort_save_dir/distress sig+tick/now_tick
  (`_decide_tick` passes what decide() already got).
- Held logs filtered (well precedent) except distress:
  already rate-limited by signature/day, journals on
  model ticks exactly like rule ticks; tick()'s
  signature update reads it back off the merged list.
- Family-level model suppression extended in
  `_model_suppresses_survival`: trend/death brew/cook/
  still variants suppressed by a model (or earlier net
  level) copy; barrel rows suppressed by a model
  make_barrel only (split per-shop copies must not
  suppress each other — net-credited rows exempt).
  Hospital: model hospital zone suppresses the net
  zone; same-labor enable suppresses staffing (existing
  labor check). Gathers respect `_gather_gate_open`.
  Blocked goal keys skip. Each family isolated in its
  own try/except; malformed deaths/hospital/distress/
  trend inputs fail closed (pinned by test).
- Escalation ladder unchanged mechanically: trend/death
  candidates now carry net rows, so the ladder skips
  them via its existing net-key check; its remaining
  job is animal/fishing/kitchen (comment updated).

## Live scratch proof (model mode, empty model actions)

Scratch copy of brew-warn-base (Zokunthob, 17 citizens,
tick 372321, year 1050; drink 23, eat_now 27, barrels 2,
brewable stacks 61, 2 wounded, hospital zone present,
staffing gap diagnostician). Daemon `decider="external"`,
advance 600; driver posted `actions=[]` every poll.
Every row below is `rule`/`safety_net`; zero model
actions. DF v0.47.05 / DFHack 0.47.05-r8 probe OK.

Disclosed staging (scratch only): citizen 10122
`counters2.thirst_timer=31000` (distress); seeded Store
death row (unit 999001, "died of thirst (thirst 65190)",
fort brew-warn-base — re-seeded once after the game
advanced past the 14-day recency window while planner
ticks ran slow under CPU contention); hospital zone
building 13 deconstructed via Lua (the staffing step's
candidate resolves to nobody — no DIAGNOSE skill in the
fort — so it degrades to the held log the net filters,
exactly as decide() holds it; the zone step is the
executable hospital leg here); seeded drink trend
samples (6 daily samples, slope 10.67/day against drink
32 = 3.0 days left; the daemon's own samples deleted
first, disclosed).

Run (journal ids):
- Distress: id 1, tick 372321, `needs:distress` log
  logged — "Kûbuk Ildomdumat (thirsty) … drink 23 is in
  stock — thirst is transient". First model tick.
- Hospital: id 12, tick 373537, `needs:hospital:zone`
  create_zone deferred (budget); id 17, tick 390609,
  executed ok=1 ("2 wounded citizen(s) and no hospital
  zone exists").
- Death: silent while a brew was in flight (the rule's
  own in-flight pass, ticks 372321–390609, drink
  23->33); after re-seed with barrels 10 and no brew
  queued, id 22, tick 392544, `drink:brew:death`
  queue_job executed ok=1 ("drink 32u — 1 dwarf died of
  thirst 1 in-game day ago; still #1 idle"). Drink 32 is
  above the warn line (20): the level chain alone would
  not have brewed.
- Trend: id 24, tick 393647, trend-warn barrel top-up
  `drink:barrels:3` make_barrel executed ok=1 ("drink
  31u, 3.1 days left (trend warn <= 20)"); id 26, tick
  394285, `drink:brew:trend` queue_job executed ok=1
  ("drink 45u, 4.7 days left (critical <= 7) … 1 brew
  affordable and 9 empty barrels"). Level silent
  throughout (drink 31–45, warn 20).

Honest limits: hospital staffing leg not executed live
(no resolvable candidate in this fort; held-log parity
pinned offline, staffing execution pinned offline);
death/trend inputs seeded as disclosed (a real death
diagnosis and a real 7-day burn slope are Store
mechanics already proven elsewhere — this track proves
the net carries the families on model ticks); planner
ticks ran minutes apart under CPU contention (other
tracks' scratch DFs + a parallel suite), so game time
advanced in large steps between ticks.

## Tests

`tests/test_safety_net_remainder.py`: 25 tests, live
observe dump fixture with healthy-by-default staging.
Covers trend critical brew/cook, trend-warn barrel
top-up, model suppression (brew/barrel), gather backlog
gate, blocked keys, death thirst/hunger, death
escalation of a net level row in place with credit
preserved, model suppression, held-log filtering
(death/hospital zone/supplies) with decide() parity,
refuted death silence, distress log + signature rate
limit + blocked, hospital zone/staffing + suppression,
malformed-input fail-closed, decide() trend+death
dedup parity.
Full offline suite (exact AGENTS invocation, main
checkout venv, worktree src): **9385 passed, 2 skipped,
13 deselected, 1981 subtests** (740s under contention).
Ruff clean.

## Teardown

Scratch stack recorded (`stack.json` in
`scratch/rr3-5-remainder/`): daemon 36688, DF 35739,
Xvfb 35703, display :196, HTTP 8896, RPC 5096.
`teardown_scratch.py teardown` + `check` rc=0: stack
DOWN, all PIDs gone, ports 5096/8896 free (daemon
SIGKILLed after its 180s SIGTERM grace expired under
contention). Live stack untouched.
