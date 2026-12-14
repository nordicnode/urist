# Stress-first intervention (breaking-dwarf protocol)

Design-complete; **NOT proven live**. Every `UNVERIFIED` mark below
carries its live-verification bar. Nothing in this doc is verified
until the coordinator runs it against the real fort (AGENTS.md:
a unit test alone is not verification, and this track runs offline
only — no daemon, no live tests, no RPC calls, no game).

## 0. The live fort (the spec — do not re-probe)

Fort Erushtathtat, 129-04-10, verified by the coordinator
2026-11-29 ~17:20-17:30 UTC:

| Fact | Value |
| --- | --- |
| Citizens | 1: Logem Uzolònul (5073), expedition leader, **stress level 99994, category 0 ("at breaking point")**, wounded (1 wound), labors BREWER / HERBALIST / MINE / PLANT, currently on PickupEquipment 5756 at [29,22,180] |
| Drink / food / stone | 27u / 5u / **0u**; brewable plants 3, food stacks 3 |
| Buildings | Carpenters #7, Still #8, Bed x8, FarmPlot x2, Stockpile x1. **No kitchen, no mason's workshop** |
| Ghosts | Litast, Lòr, Mestthos, Olon Medtobalod, Dastot (battering Logem), Äs — 6+ haunting, none laid to rest |
| Deaths | Atîs died of thirst year 129 tick 97673 (drink 27 in stock); Kikrost starved year 128 tick 371109; Kogan @296109, Olon @261878 |
| Planner behaviour | dig_to_completion still proposed (tick 118552, ok=0, "no Dig job appeared within 60s"); gather ok=1; distress log ok=1 |

Root chain (proven live): the year-126 starvation crisis left
chronic stress → depression / berserk / madness → dwarf-on-dwarf
killing → more stress → ghosts battering the living →
cancellations → no stone → no slab → ghosts keep battering.
The circle is closed: no stone without a dig, no slab without
stone, no rest without a slab.

Mikey's direction (2026-11-29 ~17:00 UTC): the harness has NO
stress-first intervention path. A dwarf at max stress who cancels
every job cannot be helped by a rule that proposes more digs.
This needs a design, not a bandage; if it is designed, it is
verified live.

## 1. Root causes (verified in code + live)

### A. Distress is observed and logged, never acted on

`_distressed` (planner.py:365) detects citizens past a distress
line (stress category 0/1) and decide() 2a logs them through the
distress gate (~0.5 logs/day, survival.py). No production rule
reads the distress list. The early-warning half works; the
early-action half does not exist.

### B. Idle-first labor sort picks the breaking dwarf

Rules 1b/1c (planner.py:597, ~670) sort candidates idle-first,
then peasants, then lowest id, with NO stress term. A dwarf at
breaking point cancels jobs and wanders, which reads as idle — so
he sorts FIRST for every new labor. Live: Logem holds MINE (and
BREWER / HERBALIST / PLANT) at stress 100000, and the 1c miner
rule exists because Kogan held MINE alone for an hour without
mining while stressed. The sort is the bug, not the want.

### C. The dig rule has no stress gate

The dig rule proposes dig_to_completion while stone is 0 and the
room is dug out, regardless of whether any miner can actually
dig. Live: 6 cancellations with an EMPTY reason before the
pick-629 flag clear, plus 3 more after it (year-129 ticks 40917,
61282, 88490) — the pick was ruled out as the cause (DIG
VERDICT, CLOSED: STRESS, not the pick). Each proposal wastes a
tick and each cancellation is a failed job on a dwarf who is
already breaking.

### D. The loop detector blocks late and forgets

It needs 3 failures of the same key to block (loop_detector.py:
REPEAT/RECURRING thresholds), and its failure memory is
in-memory per daemon run (LP-6) — every restart wipes it and the
doomed dig is re-proposed. The failure memory's
`_cause_still_holds` (planner.py:1823) fails closed on
unrecognised reasons, but the dig's failure reason is EMPTY (the
game's own cancellation, no reason given — verified via
dfh-observe.py reports), and nothing records the ACTOR's stress
as the cause. So the block, when it fires, has no stress
semantics and cannot clear on stress recovery.

## 2. The design — breaking-dwarf protocol (new pure module `stress.py`)

Three mechanisms, all pure logic over the snapshot + decisions
(no RPC), mirroring survival.py / clock.py. The track implements
the module + tests + docs/integrations/INTEGRATION.md; the coordinator wires it
at merge time.

### 2.1 Stress-aware candidate ranking

- `classify(citizen)` → (level, category, words) from
  dwarves.STRESS_WORDS. Categories
  (dfhack.units.getStressCategory: 0 most stressed, 6 least):
  0 "at breaking point", 1 "highly stressed", 2 "stressed",
  3 "content" (baseline), 4 "relaxed", 5 "very relaxed",
  6 "serene".
- `rank_candidates(citizens)` — sort key: stress band FIRST
  (category >= 2 before 1 before 0), then idle-first, then
  peasant, then lowest id WITHIN a band. Category 0 citizens
  are EXCLUDED from labor candidacy entirely (they cannot be
  given a new labor); category 1 sorts last. Insane citizens
  (mood 5/6/7 Melancholy/Raving/Berserk, LP-21) are EXCLUDED
  the same way: an insane dwarf takes no orders, so ranking
  him is a doomed labor_toggle — and the category check alone
  misses him when his stress reads calmer than breaking
  (VG-49's Raving-with-category-2 case).
- Wiring: planner rules 1b/1c, §11 and the forge toggle use
  `rank_candidates` instead of their inline sort.
- UNVERIFIED: no labor_toggle on a category-0 dwarf for a full
  planner cycle after deploy (live on Logem); in a multi-dwarf
  fort, a stressed dwarf is passed over for a calmer one
  (conditional — needs a migrant wave or a later fort).

### 2.2 Stress-gated dig

- `dig_allowed(miners)` → False when no MINE holder is
  category >= 2 and sane (every holder breaking/highly
  stressed, or insane, or no holder at all — LP-21: an insane
  holder never counts, even at category >= 2, and the block
  reason names his mood instead of the stress category). When
  False, the dig rule stays silent and decide() emits a `log`
  decision naming the reason ("no miner able to dig — Logem at
  breaking point; waiting on stress recovery or migrants")
  instead of proposing a doomed dig.
- Wiring: the dig rule in decide() checks `dig_allowed` before
  proposing dig_to_completion.
- UNVERIFIED: no dig_to_completion decision while Logem is
  category 0 (live); the dig resumes within a few ticks if his
  category rises to >= 2 or a calmer migrant arrives
  (conditional — may not be observable in this fort).

### 2.3 Stress-cause failure block

- `stress_cause(actor, reason)` — an empty/unknown failure
  reason from a category-0/1 actor is recorded as stress-caused:
  reason string "cancelled by a dwarf at breaking point
  (stress category 0)" (or "highly stressed", 1).
- `_cause_still_holds` gains a stress branch: a stress-caused
  record holds while every citizen who could take that action is
  still category <= 1; it clears when the acting dwarf's
  category rises to >= 2 or a calmer candidate exists.
  State-based, matching the existing failure-memory semantics
  (NOT a timer).
- Wiring: the planner's failure-recording path passes the
  actor's stress at failure time; `_cause_still_holds` stress
  branch; `loop_warnings` suggestion names stress and the
  unblock condition.
- UNVERIFIED: the dig block carries a stress cause in
  loop_warnings after deploy (live); the block clears on stress
  recovery (conditional).

### 2.4 Breaking-dwarf attention item

- When a citizen is category 0, the snapshot carries a P1 item:
  "<name> is at breaking point — no production is proposed for
  them; what would unblock it is stress recovery, a calmer
  dwarf, or migrants." The model sees WHY nothing is proposed,
  instead of a silent fort.
- Wiring: attention.build_attention breaking-dwarf item.
- UNVERIFIED: the item appears in GET /v1/snapshot while
  Logem is category 0 (live).
- Idle-and-breaking-dwarf amendment (2026-12-03): the item
  now carries the intervention lines (`idle
  .breaking_interventions`): the dwarf's worst unmet needs
  with the executable route for each — craft / meal relief
  with its live gate (workshop, labor, material, queue),
  the meeting area for Socialize, the honest no-route for
  PrayOrMeditate (a temple is a location, not a zone — no
  DFHack route creates one) and for the rest. An insane
  (raving) dwarf's item says so plainly — insane dwarves
  take no orders and no labor or job can be assigned to
  them — and names only what the fort around him can do
  (the slab route, if a ghost is battering him). The item
  never invents a route: a need with no route says "no
  route", a gate that blocks a route names the gate.
- Early-response amendment (2026-12-04): a sane highly
  stressed (category-1) dwarf with a deeply unmet need
  (focus <= -20000) gets a P1 early-warning item of its own
  (`stress.stressed_dwarf_item`, kind `stressed_dwarf`):
  "<name> is highly stressed — one step from breaking point,
  with <need> deeply unmet (focus <n>). Act now, while he is
  still sane: a raving dwarf takes no orders." — with the
  same intervention lines. Fikod Mistêmseng was highly
  stressed from the 2nd of Hematite and only tipped into
  raving on the 9th: a week of sane, reachable time with a
  visible signal and no item at all, and by category 0 he
  was already raving. The early warning fires one cutoff
  step earlier so the next breaking dwarf is named while an
  intervention can still land. An insane dwarf never gets
  one; a category-1 dwarf with no deeply unmet need gets
  none either (nothing to relieve).
- The "live breaking dwarf (S2: Fikod)" verification line
  below is MOOT, not failed: Fikod died of thirst
  334-06-08, ~7 in-game days BEFORE the intervention
  deployed (Store death row, unit 4070, tick 134845359) —
  the intervention did not fail to reach him, he was already
  dead, and the diary line re-reporting him dead is the
  writer restating, not a second death. The item renders
  (Logem-shaped fixture through the daemon's exact
  build_attention path; scratch verification in
  tests/test_attention.py), and live proof now rides the
  next breaking dwarf.
- UNVERIFIED: the item carries the intervention lines on a
  live breaking dwarf, and the meeting-area line flips once
  a meeting area exists.

### 2.4b Meeting area (Socialize relief, rule 1h)

- A sane category-0 or category-1 dwarf whose Socialize
  need is deeply unmet (focus <= -20000) gets a meeting
  area: `create_zone meeting_area`, a 3x3 zone at the first
  free site (a probe-verified workshop origin; a zone is
  abstract, it exists at once, no construction job). DF wiki
  Zone: idle dwarves congregate in a meeting area, social
  skills rise, "it makes idle dwarves a little less idle".
  The buildings collect now emits the zone kind
  (`buildings.lua`: `zone_kind` from the `zone_flags`,
  best-effort — a Civzone whose kind cannot be read carries
  none, never a guess), so the rule goes silent once a
  meeting area exists and the snapshot's Buildings section
  can tell a meeting area from a pen. An insane dwarf never
  fires this: he will not socialize. Priority 2, needs
  domain, goal key `needs:meeting-area`. Category 1 is the
  early band (see §2.4): the rule fires while the dwarf is
  still sane and reachable, and the cost of firing early is
  one 3x3 zone — the rule goes silent once one exists, so it
  can fire at most once per fort. The rule also runs on
  model ticks through the safety net (§2.4d).
- UNVERIFIED: the rule fires on a live breaking dwarf with a
  deeply unmet Socialize need, the zone appears in the next
  snapshot as `Civzone (meeting_area)`, and no second zone
  is ordered.

### 2.4c Mass idleness (rule 1i + attention item)

- S2 live (2026-12-03): 22 of 25 dwarves idle while the
  fort stays alive — the model keeps the fort alive but does
  not develop it, and the idle count was buried in the
  Population line. Mass idleness is now first-class: an
  attention item (priority 2, kind `mass_idleness`) carrying
  the idle count plus the specific work waiting (queued jobs
  by type, brews at stills, idle workshops, fallow plots —
  or the honest "no work is queued" when nothing waits), and
  a planner rule that assigns idle dwarves to work already
  queued: the largest waiting job type whose labor is short
  of its want gets one toggle on the best idle workable
  adult (stress-aware ranking; category 0 excluded, band
  first, then idle-first). The toggle IS the assignment — an
  idle dwarf does not pick up a job he holds no labor for.
  The count is workable adults only (children, babies,
  breaking and insane dwarves never count); the rule never
  queues new work — queueing is the model's job (the item
  names what to queue) and the survival rules' job when
  drink/food run low. Job -> labor map (`idle.JOB_LABORS`,
  tokens pinned against the runtime enums): GatherPlants /
  HERBALIST (want scales with the backlog, LP-26 Run B),
  PlantSeeds / PLANT, Dig / MINE, PrepareMeal / COOK,
  MakeCrafts / STONE_CRAFT, Fish / FISH, Hunt / HUNT, brew
  (CustomReaction inside a Still rect) / BREWER. The rule
  also runs on model ticks through the safety net (§2.4d).
- UNVERIFIED: the rule toggles a labor on an idle dwarf
  while mass idleness holds on a live fort, and the dwarf
  takes the waiting job (scratch proof below covers the
  toggle + uptake on a scratch fort; live S2 proof is the
  coordinator's).

### 2.4d Safety net: the guardrail rules run on model ticks too

- The wiring fault (2026-12-04): under decider `llm`,
  `_decide_tick` returned the model's decisions whenever
  the model answered, so the rule engine — and with it
  rules 1f/1g/1h/1i — only ran on model-failure ticks.
  S2 journal proof: zero decisions ever with an `idle:` or
  `needs:meeting-area` goal key, all 382 rule rows
  fallbacks (network 246, circuit_breaker_open 128,
  timeout 7, http_502 1), decisions 785–791 all
  `llm:deepseek-v4-flash`. A rule that never fires is not a
  safety net.
- The fix (`planner._safety_net_decisions` /
  `_merge_safety_net`): on a model tick, the same factored
  steps decide() calls (stress_relief craft/meal, idle
  meeting-area / idle-hands) run and merge into the tick's
  decisions — the same conditions (including the LP-26
  guard boost and the last-dwarf-insane gate) and the same
  site discipline (a build/zone claims the first free site
  no decision this tick already claimed, counting the
  model's decisions as claimed). A net copy is dropped when
  the model already ordered the same thing: the same
  goal_key, the same action+kwargs, or — for a build/zone —
  the same kind at any site (one meeting area suffices).
  The merged list is sorted by (effective priority with
  aging, domain rank), the same sort decide() applies, so a
  guard-boosted relief outranks the model's brews on a
  break-imminent tick and a deferred net decision ages into
  execution; the tick's own budget caps still apply, and a
  deferred net row ages like any other decision. The net
  never queues new work beyond what the rules already
  order, and never runs when the model fails — then the
  rule engine decides the whole tick as before, and the net
  does not duplicate it.
- Journal honesty: a net row credits the rule engine
  (decider `rule`, fallback_reason `safety_net`), never the
  model that decided the tick — the decision-log window
  labels rows by who decided. `safety_net` is not a model
  failure: `assembler.previous_tick_fallback` exempts it,
  so a net row never renders a "last tick fell back"
  notice in the snapshot.
- UNVERIFIED (live, coordinator-owned): the next breaking
  dwarf gets an intervention decision on S2, and rules 1h/1i
  fire on the live loop (journal evidence: rows with
  goal keys `needs:meeting-area` / `idle:labor:*`,
  decider `rule`, fallback_reason `safety_net`).

### 2.5 Relief-labor exception (LP-26 — amends §2.1)

§2.1 excludes category-0 citizens from labor candidacy
entirely. LP-26 adds the deliberate, narrow exception:
STONE_CRAFT and COOK are RELIEF labors, not production labors,
and only the matching deeply-unmet need (CraftObject /
EatGoodMeal focus ≤ −20000) opens the exception. A craft or a
cooked meal can only satisfy its need when a dwarf works the
job, and the job can only be worked by a dwarf holding the
labor — with a sole citizen at category 0, the §2.1 exclusion
would make the LP-26 relief rules (planner 1f/1g,
`stress_relief.py`) dead code. VG-33 extends the exception by
one more toggle, scoped to the workshop-build step only: the
CONSTRUCTION labor for the build material (CARPENTER for a
wood build, MASON for a stone build). VG-55: the toggle is
NOT required to build — no labor gates ConstructBuilding
uptake (a labor-less dwarf built workshops #21-#24 live on
Udibendok) — it is retained as a sequencing step so the
live-proved relief flow is not rewired. The
exception is scoped to exactly these labors (STONE_CRAFT, COOK,
plus the construction labor for the one workshop build the
craft rule orders), one toggle per tick per rule, and does NOT
re-enable general candidacy: `rank_candidates` is unchanged,
the dig gate (§2.2) is unchanged, and rules 1b/1c still never
toggle a production labor onto a category-0 dwarf. The risk is
named, not hidden: a breaking dwarf given a relief labor may
spend lucid time crafting instead of eating or drinking —
mitigations are the priority (4, below survival), one job at a
time, and rule 1e, which still suspends his job at hunger
30,000. This amendment is a policy call the coordinator
confirms at merge: it deliberately overrides the §4 bar item 2
below for these labors only.
- Audit #12 (2026-12-05): the relief labor belongs to the neediest
  dwarf, not to whoever already holds it — and it must be the labor
  for the material the queue will pick (stone → STONE_CRAFT, wood →
  WOOD_CRAFT). The need is per-dwarf and only the maker is relieved:
  live on S2, Cog (STONE_CRAFT holder, focus ~+350) made every craft
  while Udib's focus fell −69585 → −130735 — the old nobody-holds
  gate left Udib permanently ineligible, so the rule re-queued one
  craft per completion and the loop detector fired. `craft_step` now
  toggles the matched labor on the neediest dwarf whenever he lacks
  it, even when an incumbent holds it. Scratch run 1 proved the
  first version still wrong: it toggled only STONE_CRAFT while the
  queue picked wood (stone 0, wood ~277u), so Udib gained a labor
  for crafts that were never queued and Cog kept claiming the wood
  ones — and the futility block cleared the instant it engaged,
  because its cause check looked for STONE_CRAFT, which Udib already
  held. (The jobs did not vanish: 236 of 244 queued MakeCrafts
  completed — the audit's "vanishing job" was a misreading of the
  re-queue loop. The stuck job_13392 is a different shape — a job
  that sits unworked and silences the rule — already handled by the
  stuck-job suppressor.)
- Insane holders do not count (LP-21): `stress_relief._has_labor`
  skips citizens with mood 5/6/7 (Melancholy/Raving/Berserk), so
  the construction-labor toggle before a craft/kitchen build and
  the COOK toggle in the meal step fire on the neediest sane
  dwarf lacking the labor even when the only holder is insane —
  an insane holder takes no orders, so counting him would leave
  the workshop unbuilt and the needy dwarf unfed while the rule
  reads "labor held". When no sane citizen qualifies, the step
  stays silent (the existing no-candidate behaviour) instead of
  toggling the insane holder. The mood sets are a module-local
  copy of planner's, pinned by the VG-49 drift test in
  `tests/test_lp26_stress_relief.py`; the shared-helper refactor
  stays flagged-not-done.
- UNVERIFIED: a labor_toggle STONE_CRAFT / COOK on Logem fires
  only while the matching need is deeply unmet, and no other
  labor_toggle on him fires in the same window (live).
- UNVERIFIED (VG-33): a labor_toggle CARPENTER / MASON on
  Logem fires only as the craft rule's workshop-build step
  (goal key `labor:CARPENTER:<id>` / `labor:MASON:<id>`), and
  the wood craftsdwarf's workshop then completes
  (construction_stage 1+).
- VG-34: the construction-labor toggle alone does not build the
  workshop. Enabling CARPENTER on a dwarf chained on long jobs
  changes nothing until he goes idle — the pending
  ConstructBuilding job is never taken (live: workshop #22 sat
  unbuilt ~16,000 ticks with the labor held). Planner rule 1e2
  (the construction boundary, `survival.py`) creates the idle
  boundary by suspending any sane citizen's current suspendable
  job while a workshop construction is pending (VG-55 scoped:
  no MATERIAL labor gates uptake — but a workshop's OWN labor
  does gate its build, so "able" is the own-labor holder for
  those kinds), and resumes it once the construction clears;
  `build_workshop` waits on a
  workshop already under construction instead of placing a
  second one, and the craft rule does not queue on a stage-0
  workshop. This is not a labor exception (no new labor is
  toggled) and does not change the §2.5 scope above.
- UNVERIFIED (VG-34): the craftsdwarf's workshop placed by the
  relief rule reaches construction_stage 1+; no second workshop is placed while
  one is pending; the suspended job resumes once the
  construction clears; hunger/drink lines are respected while
  the construction runs (rule 1e still fires at hunger 30,000).

LP-26 stress fix (this track) extends the exception two ways,
same narrow shape — one toggle per tick per rule, only as a
step of the named route, never general candidacy:

- **Meal route, kitchen build.** The cook rule (`cook_step`)
  now owns the kitchen build while the EatGoodMeal need is
  deeply unmet, from either material (stone or wood — a
  kitchen builds from Block/Stone/Wood, DF wiki 23a), and the
  construction labor for that build (CARPENTER for wood, MASON
  for stone) is toggled first under the same VG-33 clause
  (retained as sequencing under VG-55, not required). The
  production rule skips the kitchen build while the need is
  deep, so the fort never orders two kitchens; it keeps the
  build otherwise, with no labor gate (VG-55: the build fires
  directly whether or not anybody holds MASON).
- **Slab chain.** MASON and DETAIL are relief labors for the
  named-ghost slab route only (`slab.next_slab_step`): MASON
  before the mason's build, before make_slab, and before the
  memorial placement; DETAIL before engrave_slab. The
  make_slab / engraving / placement toggles are required —
  those workshop jobs need their labors — but the MASON-before-
  build toggle is retained sequencing (VG-55: no labor gates
  ConstructBuilding uptake). MASON doubles as the
  mason's-workshop construction labor (already covered by the
  VG-33 clause) and as the make_slab / placement working
  labor; DETAIL is the engrave working labor. The toggles fire
  only when the work step they enable would fire (stone and
  site present, ghost named), and the work step fires instead
  as soon as a holder exists.
- UNVERIFIED (LP-26 stress fix): a labor_toggle CARPENTER /
  MASON on Logem fires only as the meal rule's kitchen-build
  step, and the kitchen then completes (construction_stage
  1+); a labor_toggle MASON / DETAIL fires only as a slab-chain
  step for a named ghost, and the step it enables then fires
  (mason's build / make_slab / engrave_slab / memorial place).

### 2.6 Imminent-break guard (LP-26 stress fix)

A category-0 citizen plus a fresh trigger event — a job
cancellation, a `tantrum_risk` distress edge, a ghost battering
him — means the breakdown is starting this tick
(`stress_guard.break_imminent`, pure). The guard does not stop
a berserk in progress (there is no "calm the dwarf" action);
it reorders the tick: the relief (1f/1g) and slab (4a) steps
are boosted to priority 1 and a priority-1 log decision
(`needs:break-guard`) records why, so the 2-action budget
goes to the only work that addresses the break — satisfy a
need, lay the battering ghost to rest — instead of brew/gather.
It does NOT trip on the level alone (a dwarf can sit at
category 0 for years — a guard that is always on is a mode,
not a guard) and never trips once the dwarf is already insane
(1d2 owns that state). Deliberately no suppression of
brew/gather and no priority 0: the boost alone wins the 2
slots on the live fort (competing brew is priority 3, priority
1 only at drink ≤ 5), and suppression would need invasive
gating of rules 2/2b/2b2/1d plus a shared-goal-key hazard (the
relief cook shares `food:cook` with survival cook). Freshness
is a 1200-tick window (one in-game day) on the event tick —
the daemon hands decide() a rolling 200-event window, and the
planner tick's state is one poll stale at most, so a
current-poll event lands inside the window on the tick after
it is seen. An event with no usable tick never trips.
- UNVERIFIED: a `needs:break-guard` decision appears in the
  journal on a cancellation/battering tick, and the relief or
  slab step it boosted executes that tick. If it never fires,
  first suspect the tick-window basis (the event tick vs the
  snapshot tick).

### 2.7 Labor strip + holder exclusion (LP-26/VG-49)

VG-49: a breaking-point (category 0) dwarf takes no work
jobs at all — Logem idle/mobile 68k+ ticks claiming zero
work while holding CARPENTER/STONE_CRAFT/COOK/HERBALIST/
BREWER/PLANT; need jobs (Sleep/Drink) still fire. Every
queued-work relief (craft 1f, meal 1g, slab 4a) therefore
cannot execute on him, and his held labors actively harm:
holder counts excluded insane holders (LP-21) but counted
sane category-0 holders, so labor wants read as met while
queued work sat handless, and idle-hands stayed silent.

Two general fixes (`idle.labor_strip_step`, planner rule
1h2, rides the safety net, guard-boosted like 1f/1g):

- Holder counting excludes category 0 everywhere it
  decides hands (idle-hands `_holders`, planner
  `_able_holder` at the PLANT/labor-want/MINE/§11/forge
  sites). Category 1 still counts — a highly stressed
  dwarf works. Unreadable stress fails closed.
  Amendment (vg49-lp26-claim-mood): the relief-side copies
  missed it — `stress_relief._has_labor` (COOK +
  construction labors for craft/meal relief) and
  `slab._has_labor` (MASON/DETAIL) excluded only insane
  holders, so a breaking COOK/MASON holder read the
  multi-dwarf meal/slab lever as staffed while queued work
  sat handless. Both now exclude category 0, relief toggle
  candidates prefer an able dwarf over a breaking one
  (category 0 only as the sole-citizen fallback), the craft
  toggle redirects from a breaking neediest/holder to the
  neediest able dwarf, and a sole breaking holder with
  nobody lacking the labor still falls through to the
  build/order step (his labor is the only route; LP-21
  insane-only silence unchanged).
- Rule 1h2 toggles a sane category-0 adult's non-relief
  labors off, one per tick, deterministic order. The
  toggle is instant and needs nothing from the dwarf —
  the relief lever executable on a non-working dwarf.
  Relief labors (STONE_CRAFT/WOOD_CRAFT/COOK/CARPENTER/
  MASON/DETAIL) are exempt: the relief routes toggle
  those deliberately and stripping would fight them.
  Category 1 is not stripped (early-band relief instead);
  insane dwarves are not stripped (already no-holder);
  nor is a breaking dwarf stripped with no other able
  adult — sole-citizen labors are the survival route
  (LP-21 gather).

PrayOrMeditate (Logem's deepest need, focus -140660 x2)
has no working route: hand-building a temple location
(`df.abstract_building_templest` on a meeting-area zone,
deity/religion variants, flags/name/pos/owner copied from
worldgen temples) was live-refuted on scratch 2026-12-13 —
zero Prayer activities in ~110k ticks, focus fell
monotonically, and the all-in variant killed the scratch
DF on unpause (the INTEGRATION-LP26 crash-class risk).
Do not retry hand-built locations. Needs now carry
`deity_id` and civzones carry `location_id`/
`location_type`/`location_deity`, so the intervention
line names the deity honestly and recognizes a temple
that already exists (e.g. made in the UI), where prayer
is the dwarf's own need job.

## 3. Honest limits (what this does NOT do)

- No cure for a 1-dwarf fort at max stress. The protocol keeps
  Logem fed and watered (gather continues) and waits for
  migrants or stress recovery. It does not invent stone, slabs,
  or migrants.
- No burrow/isolation: no DFHack burrow create API in r8
  (R2-15); raw struct manipulation is UNVERIFIED and out of
  scope.
- No hospital: R2-11 unmerged, on hold per the live-proof halt.
- No forced rest: no such harness action exists.
- No ghost relief without a slab: the slab chain still needs
  stone, which needs a dig, which needs a working miner. The
  protocol breaks the WASTED-TICK half of the circle, not the
  stone half.
- The value is early: in a multi-dwarf fort, stressed dwarves
  come off frustrating work BEFORE they break, and the failing
  job goes to a calmer dwarf. That is the driver-level fix
  Mikey asked for ("early-action on the drivers").

## 4. Live-proof bar (the whole design)

On the live fort with Logem at category 0, after the daemon
restarts on the merged + wired code:

1. No dig_to_completion decision for a full planner cycle
   (>= 5 ticks), while gather decisions continue. UNVERIFIED.
2. No labor_toggle on Logem in the same window — EXCEPT a
   relief labor (STONE_CRAFT / COOK) while the matching need is
   deeply unmet (LP-26, §2.5 exception), or the construction
   labor (CARPENTER / MASON) as the craft rule's workshop-build
   step (VG-33, §2.5 extension), or the construction labor as
   the meal rule's kitchen-build step, or MASON / DETAIL as a
   slab-chain step for a named ghost (LP-26 stress fix, §2.5
   extension). UNVERIFIED.
3. loop_warnings / journal loop_blocked carries a stress cause
   for the dig site. UNVERIFIED.
4. The snapshot carries the breaking-dwarf P1 item. UNVERIFIED.
5. (Conditional) The dig resumes if his category rises to >= 2
   or a calmer migrant arrives. UNVERIFIED — may not be
   observable in this fort; do not claim it without the event.

## 5. Files

- New: src/dfagent_harness/stress.py (pure),
  tests/test_stress.py, docs/STRESS.md (this doc).
- LP-26 stress fix (this track): new
  src/dfagent_harness/stress_guard.py (pure) +
  tests/test_stress_guard.py; changed materials.py (kitchen
  wood, make_craft stone-or-wood), actions.py (kitchen
  catalog), catalog.py (kitchen material line),
  stress_relief.py (wood craft, meal-route kitchen build),
  slab.py (MASON/DETAIL toggles), planner.py (guard 1e0,
  relief/slab boost, production kitchen gate + MASON toggle),
  suspended_job.py (alternatives diagnosis), docs/STRESS.md
  (this doc), docs/PLANNER.md, docs/ACTIONS.md.
  INTEGRATION.md in the worktree root lists the gates and the
  live-proof bar per piece.
- Wiring (coordinator at merge): planner.py 1b/1c sort, dig
  rule gate, `_cause_still_holds` stress branch,
  attention.py breaking-dwarf item. docs/integrations/INTEGRATION.md in the track
  worktree lists the exact wiring points.
