# DF Agent Harness — Planner

The planner is the brain: an observe → events → decide → verified
action → verify loop (`src/dfagent_harness/planner.py`). One tick
every 30 s, max 2 actions, every decision journalled with its reason
(SQLite `journal.db`, table `decisions`).

## Priority order

| Prio | Domain | What it covers |
|---|---|---|
| 1 | threat | hostile ≤5 tiles of a citizen: unwinnable and a door can be locked — lock the doors (seal) and wait; unwinnable with no door to lock — hold the fort paused, do not send anyone out; winnable — muster is proposed, never auto-executed |
| 1 | needs | drink/food critical; a dwarf in distress; a dwarf in a strange mood (attention) |
| 2 | needs | a strange mood's workshop build / next demanded item |
| 1 | threat | siege-scale hostiles (≥3 at any distance, or 2+ near/critical): create Shelter burrow + civilian alert; lock shelter door once citizens are inside (or hostiles close on the doorway with ≥half inside) and wall the room tile beside the door; clear map lowers alert, removes the wall-seal, re-opens sealed doors |
| 2 | threat | hostile 6–15 tiles: watch (log only); sealable-shelter route: dig stair/doorway/room, make+build door, underground Shelter burrow (before any siege) |
| 2 | nobles | appoint a manager (required — manager orders are never worked without one) |
| 2 | needs | idle hands (rule 1i): mass idleness assigns an idle dwarf to waiting work; meeting area (rule 1h): a breaking or highly stressed dwarf with a deeply unmet Socialize need; labor strip (rule 1h2): a breaking dwarf's non-relief labors toggled off. Rules 1f/1g/1h/1h2/1i also run on model ticks through the safety net (§ below) |
| 2 | needs | drink/food low (warn level): the whole chain in parallel — brew / cook, gather, barrel top-up, still/kitchen links (food-buffer-rot, brew-warn-priority) |
| 4 | needs | stress relief (LP-26): craft / cooked meal when a need is deeply unmet |
| 4 | production | carpenter, kitchen, beds (make or place), barrels |
| 5 | expansion | dig down for stone, food stockpile, farm plot |

Within a tick, decisions are sorted by (priority, domain) and
deduplicated on identical (action, kwargs). A goal in backoff
(180 s after a verification/timeout/precondition failure) is dropped
from the tick, and suppression rules ignore blocked goals — so a
failed still build does not also block the carpenter and the dig
that could unblock it.

## Decision rules per domain

### Needs: drink
- Drink ≤5 (critical) with still(s): brew on each idle still
  (min(5, brewable plants) each), else gather plants (no brewable
  plants), else name the block (`drink:gather:held` log: no
  brewable plants and no gather box), else make barrels (0 barrels
  + carpenter), else build a carpenter (0 barrels, no carpenter).
- Drink ≤5 with no still: build a still first.
- Second still (LP-11): exactly 1 still + drink ≤ warn + a free
  workshop site → build a second still at the first free site
  (priority 2, goal `drink:still2`). One still brews ~2.5
  drink/day against ~3/day at 13 citizens, so one still cannot
  hold the line even when the chain works.
- Drink ≤20 (warn, or 1× citizens if larger): the whole chain
  at priority 2 in parallel (brew-warn-priority) — brew 3 on
  each idle still (capped at `_brew_affordable`), gather when
  plants bind (none in stock or brew-short), top empty barrels
  up to the supply floor (below) counting queued MakeBarrel jobs
  (build a carpenter when none exists), build a still when
  none exists. The old P3 brew-only shape had no warn step for
  0 barrels / 0 plants / no still and deferred behind aged
  production on the non-survival budget.
- Brewing is per-Still: a brew queued at one still no longer
  blocks brewing at another. Queued jobs are matched to a still
  by their `pos` inside its rect; a malformed or missing job
  `pos` is ignored, never counted.
- Standing barrel supply (barrel-throughput): empty barrels are
  a consumable — a brew holds one until the drink is drunk — so
  the supply floor stands like the wood floor, not gated on the
  drink level. Whenever a Still stands, brewable plants are in
  stock, citizens live and wood is not known 0, top empties +
  queued MakeBarrel jobs up to one brew batch per Still
  (`BARREL_SUPPLY_PER_STILL` 5, cap `BARREL_SUPPLY_CAP` 10) at
  needs P2, in `decide()` and riding the safety net on model
  ticks. At drink 331u the warn/critical/trend branches never
  ran, model brew batches (x3/x5/x6) drained the empties to 0,
  and brewing blocked with plants, wood and an idle carpenter
  on hand (live decisions 973/980/989). Known wood 0 stands
  down while wood supply refills the reserve.
- Barrel refill rate (RR3-11): one Carpenters workshop works
  one barrel job at a time however many CARPENTER holders it
  has (~1 barrel per 2000 ticks, scratch jobs 1349-1351 with
  3 holders), so the top-up splits across every Carpenters
  workshop (per-shop goal keys `drink:barrels:<id>`; one shop
  keeps plain `drink:barrels`). The standing step also builds
  a second carpenter when the deficit is deep
  (`BARREL_PARALLEL_MIN_WANT` 4+) behind one shop on a fort
  with 8+ citizens and a verified site, and toggles CARPENTER
  so holders match shops (cap 2). Idle-hands likewise maps a
  queued MakeBarrel queue to CARPENTER (want 2 at 3+ queued).
- Brewable plants = `PLANT:…:DRINK` entries in stocks `by_material`
  (trader-held goods are filtered out of stocks — caravan merchants
  hold most of the fort's apparent drink/food; see OBSERVE.md).

### Needs: wood (wood-supply)
- Wood below the 10u reserve floor (`wood_supply.WOOD_FLOOR`:
  one barrel batch 3 + one bed batch 3 + shelter door 1 +
  wall-seal 1 + bucket/bin 2): the supply steps at priority 2
  in parallel with the drink chain, riding the safety net on
  model ticks — `designate_chop` on the daemon's tree-probed
  chop box (`wood:chop`; in-flight FellTree jobs count 3 logs
  each toward the deficit, backlog cap 10), a CUTWOOD toggle
  when no woodcutter (second at a 3+ felling backlog), a wood
  stockpile when none exists (`wood:stockpile`, second verified
  stockpile site; never the food pile's box while that pile is
  missing), and a HAUL_WOOD toggle only when nobody holds it.
  No chop box at wood <3 is a held log (`wood:chop:held`),
  never a guessed box. The daemon derives the box only below
  the floor (`probe_trees.lua` compact field, cached like the
  shrub field; tight bbox of the nearest tree cluster covering
  the deficit).
- Reserve consumers: craft relief and charcoal burn only wood
  above the floor; beds draw only wood above the barrel-supply
  deficit reserve (supply floor minus empty barrels).
  Model `designate_chop` and wood stockpiles derive needs P2.

### Needs: stone (stone-supply)
- Stone below the 12u reserve floor (`stone_supply.STONE_FLOOR`:
  mason workshop 1 + kitchen 1 + wood furnace 1 + smelter 1 +
  forge 1 + slab 1 + mechanisms 2 + shelter wall-seal 1 + 3
  spare): the supply steps at priority 2 in parallel with the
  drink/wood chains, riding the safety net on model ticks —
  the §5 dig plan (`expansion:dig`, shallow stairs/room then
  the deep column via `stone_dig.next_dig_plan`; in-flight dig
  jobs count ~1 boulder per 4 tiles toward the deficit; gated
  on an able miner and a pick in play; stands down while the
  shelter route digs), a MINE toggle toward two holders, a
  stone stockpile when none exists (`stone:stockpile`, first
  verified stockpile site that is not the food/wood pile's box
  while that pile is missing; standing infrastructure, retries
  at/above the floor), and a HAUL_STONE toggle only when
  nobody holds it. A dig that cannot run below the floor is a
  held log (`expansion:dig:held`) naming the block. Deep
  columns never stand on building-occupied floor (the farm
  plot), prefer floor over undug stone, and may column dug
  floor beside the room box once the room floor is used up; a
  deep room box whose centre is open but which still holds
  solid tiles is dug, not read as exhausted. Usable stone is
  stocks.lua's `stone_units` (usable BOULDER+ROUGH+BLOCKS —
  forbidden/construction stone never reads as reserve).
- Reserve consumers: craft relief burns only stone above the
  floor, and waits entirely while the other material sits in
  its reserve band (the bare make_craft job carries no
  material and burns what is nearest). The
  mason/smelter/forge/wood-furnace/slab builds are what the
  reserve is for and draw it directly. Model digs
  (`designate_dig`/`dig_to_completion`) and stone stockpiles
  derive needs P2.

### Needs: food
- Food ≤5 (critical) with a kitchen and no PrepareMeal queued:
  cook, capped at what the fail-fast will accept
  (`_cook_affordable`: 2 food stacks per meal, less copies
  already queued) — a x2 ask against 0–3 stacks fails fast every
  tick and never lands a meal. With nothing to cook with, gather
  plants instead (VG-53: cook-or-gather, not cook-instead-of-
  gather — the old shape gathered only when there was no kitchen,
  so a built kitchen starved the fort at food 0). A meal already
  queued stays silent. Kitchen built, nothing to cook, no gather
  box: name the block (`food:gather:held` log).
- Food ≤5 with no kitchen: gather plants.
- Food ≤15 (warn, or 1× citizens if larger) with a kitchen and no
  meal queued: cook, capped as above; with nothing to cook with,
  gather plants instead.

### Needs: animal routes (rule 2b3, animal-planner)
- The daemon probes the herd once per tick
  (`probe_animals.lua`, normalised by `animals.py`) and threads
  it into `decide(animals=...)`; the snapshot's Animals section
  renders the same summary/guidance. No probe = silence.
- Pasture: a grazer with no pasture starves at any food level —
  assign to a pasture with wiki capacity room, else create a
  pen_pasture zone on the daemon's verified grass site
  (`probe_grass_site.lua`, sites["pasture_site"]), else a held
  log (`food:pasture:held`). One assign per tick, priority 2.
- Milk: milk-ready animals at food warn/critical queue
  `milk_creature` at a built farmer's workshop (P3/P1); no shop
  + critical builds the farmer's workshop (P2, `food:farmers`).
- Slaughter: food critical only, surplus non-pets only
  (`animals.slaughter_candidates` keeps up to 2 females + 1
  adult male per race, pregnant females always kept, sole
  animals and juveniles never candidates). Marked + built
  butcher's shop queues `slaughter_animal`; else mark the top
  candidate; no shop builds the butcher's shop (P2,
  `food:butcher`); no site is a held log. MILK/BUTCHER join
  the rule-1b labor wants beside COOK.
- Goal keys are `food:*` and escalation candidates, so the
  survival ladder takes the step over on a model tick that
  keeps ignoring it; held logs never escalate.
- Underground staple urgency (§5): a biome-dead surface plot
  (season-plan fallow carrying `biome_biomes`) or critical
  food/drink raises the underground plot build from P5
  expansion to P2 needs, relaxes the seeds>=5 + still gate to
  any seeds, suppresses another surface build in the dead
  biome, and logs `expansion:farm-underground:held` when no
  dug-room site is derived. The daemon's underground search
  covers the dug building levels below the surface (not just
  surface-1), with the subterranean light gate and soil
  preference (stone = muddied-or-nothing fallback).

### Needs: death diagnoses (R3-P2-2, rule 2d)
- A recent diagnosed thirst death escalates the drink response to
  priority 1 even when the stock level alone would not fire a
  rule (drink above warn, or a warn-level brew sitting at
  priority 3); same for a hunger death -> cook/gather. A level
  rule's brew/gather/cook/still already on the table is re-keyed
  to its `:death` goal key instead of a duplicate going out.
  With no still, a thirst death builds one; with nothing to
  brew/cook and no gather box, the block is named in a log
  decision (`drink:death:held` / `food:death:held`).
- Only the diagnosed need-deaths count, from the Store's
  `diagnose_death` causes ("died of thirst", "died of hunger"),
  within 14 in-game days and in the current calendar year, and
  never a refuted death (the Journal's durable `death_refuted`
  rows). Deaths attributed to another fort (the Store's `fort`
  column, c562f1d) never count either — a same-year death from
  another fort is excluded via `same_fort_save`; unattributed
  rows fail open to the year filter, as in the diary. Wounds, exhaustion and unknown causes have no brew/cook
  response and stay silent here. The daemon threads
  `store.deaths()` + `journal_refuted_deaths()` into
  `planner.tick()` each tick; the model path is unaffected (the
  snapshot already carries deaths for the model to read).

### Needs: kitchen exclusions (VG-52, rule 2b1)
- Drink ≤ warn with a Kitchen, brewable plants in stock, and other
  food above critical: forbid cooking each brewable species in
  stock (`set_kitchen_exclusion`, cook, priority 2 at critical
  and warn) — the cook-forbid protects the brew stock. It never
  fires when the brewables ARE the last food (edible pile without
  them ≤ critical): cooking them is the food supply then.
- Food critical with drink NOT critical and a Still: forbid
  brewing each brewable species (`set_kitchen_exclusion`, brew,
  priority 2) — the brew-forbid protects the food stock. It never
  fires while drink is critical: drink protection outranks meal
  protection, brewing is the drink supply.
- A Cook ban clears once drink is above warn; a Brew ban clears
  once food is above warn (priority 3) — a ban that outlives its
  emergency would bar the kitchen from the plant forever. Only
  what the kitchen section reports is cleared; an unknown section
  clears nothing.
- Buffer: a still standing with 1–5 brewable plants (KITCHEN_BUFFER
  = 5) and drink ≤ warn: gather more (`kitchen:buffer:gather`).
  Zero is rule 2's gather, not this rule's; the farm half is the
  existing crop rule (it plants the season plan's crop on any
  plot without a brewable crop — farm_plan.compute_season_plan,
  threaded in as ``farm_plan``; a plot the plan leaves fallow
  logs the plan's reason instead of a guessed crop).
- The raw-eating caveat: exclusions forbid COOKING and BREWING,
  never raw eating. A hungry dwarf still eats a brewable plant
  raw, so the lever alone cannot hold the buffer — it must be
  paired with supply (gather / farm) and prompt brewing.

### Needs: eat/drink boundary (VG-23, widened VG-29; drink 2026-12-12)
- Eat fires ONLY at job boundaries (VG-18: Logem starved to berserk
  at hunger 50885 across a PickupEquipment chain, but ate at once
  when idle at ~39.7k). A hungry dwarf mid-long-job never gets a
  boundary in time, so rule 1e creates one: a sane citizen at hunger
  ≥30000 whose current job is a suspendable long job
  (PickupEquipment — proven live, ~5000 ticks per job, chained —
  GatherPlants — proven live, ~14000 ticks, VG-29 — and
  StoreItemInStockpile; there are no Haul* job types in 0.47.05)
  is suspended (priority 1, `suspend_job`) when food is in stock,
  so he goes idle and Eat fires; each new long job he chains to at
  the created boundary is re-suspended, and once hunger is back
  below 10000 after the meal ALL suspended jobs are resumed
  (priority 2, `resume_job`).
- Drink is boundary-assigned too, it does not preempt mid-job
  (live scratch 2026-12-12: thirst 26001 → 26935 across
  GatherPlants #101, Drink2 only at the boundary, drank to 162).
  Rule 1e4 is the thirst mirror: suspend at thirst ≥30000 with
  drink in stock, resume all below thirst 5000. The boundary
  choice favours Drink over the next gather, so the thirst trap
  needs one very long job rather than a chain — the rule covers
  it at the distress line, where Drink fires at once once idle
  (idle drink line ~20000).
- Suspending must DETACH the worker, not just set the flag (the
  flag alone does not interrupt a dwarf mid-job).
  `dfhack.job.removeWorker(job, cooldown)` only detaches a
  workshop job's worker and returns false for GatherPlants —
  live decisions 698/699 (hunger ~39k mid-GatherPlants, suspend
  ok=0, worker still attached). The Lua helper tries removeWorker
  first, then unlinks the UNIT_WORKER general_ref and the
  worker's current_job; the action verifies no worker remains
  and reports the detach route in detail.
- In model mode the boundary suspend/resume is a survival
  escalation candidate in its own family ("eat"/"thirst"):
  cooking/gathering/brewing supply work does not address it
  (live decisions 700/701 credited the food family and reset
  the ladder while the dwarves stayed stuck), boundary
  candidates are tracked ahead of supply candidates, and the
  ladder takes the step on the first unaddressed tick — an
  exact-target model suspend still holds the count and is
  judged by landing.
- Never fires for an idle citizen, a need job
  (Eat/Drink/Drink2/Sleep — Sleep preempts mid-job), a hospital
  job (GiveWater/RecoverWounded — the patient may die while the
  job is suspended), any other job type (short jobs reach a
  boundary on their own; unproven long-looking types stay out
  until live evidence shows they hold a dwarf past the
  threshold), without stock to consume, or for an insane
  citizen / when the last dwarf is insane. The Planner holds
  unit → job-set resume maps per rule, rebuilt from the journal
  at construction so a restart does not lose pending resumes.
  The suspend action re-verifies from fresh reads immediately
  before writing the flag that the job still exists and the dwarf
  is still on it — a stale job or a dwarf who moved on fails
  cleanly as a precondition with the "stale suspend (VG-26 race)"
  text and writes nothing (VG-26).

### Needs: construction boundary (VG-34)
- The same starvation shape as the eat boundary, generalized
  beyond hunger: DF jobs do not preempt, so a dwarf chained on
  long walk-carry-drop jobs never hits the idle boundary at which
  the game would assign him a pending ConstructBuilding job.
  Live (2026-11-30): craftsdwarf's workshop #22 placed with the
  CARPENTER labor held sat unbuilt ~16,000 ticks while Logem
  stayed on PickupEquipment — the job persisted, material and
  site were fine, the labor was held; he simply never went idle.
  So rule 1e2 suspends the current suspendable job of any sane
  citizen able to take the pending construction (priority 2,
  `suspend_job` — below the eat suspend at 1, so hunger still
  wins the tick, above the relief steps at 4) while a workshop
  construction is pending and no able sane citizen is idle,
  and resumes it (priority 2, `resume_job`) once no workshop
  construction is pending. VG-55 scoped (2026-12-02): no
  MATERIAL labor gates ConstructBuilding uptake (a labor-less
  dwarf built workshops #21-#24 live on Udibendok), so for the
  unmapped kinds the rule suspends whoever is on the long job
  and abstains whenever any dwarf is idle — but a workshop's
  OWN labor does gate its build (clothier needs CLOTHESMAKER,
  forge needs a forge labor), so for those kinds "able" is the
  own-labor holder and the rule suspends the holder's job only
  (non-holders are never suspended for a mapped construction,
  and an idle non-holder does not count as an idle boundary).
  Same guards as 1e: only the
  VG-29 allowlist (PickupEquipment, GatherPlants, the hauling
  family, StoreItemInStockpile) is suspendable; need jobs and
  hospital jobs are never suspended; a suspended construction
  (game-side) or one that already has a worker never triggers
  it; a missing buildings section reads as no corroborated
  construction. The Planner holds the unit → SET of jobs resume
  map (`_construction_suspended`, VG-35 — one entry per
  re-suspension), separate from the eat map because the resume
  triggers differ (construction cleared vs. fed); a same-tick
  double suspend of one job dedups to the eat copy (same action
  + kwargs, higher priority), and each rule skips units the
  other suspended. Gated on the last dwarf not being insane.
  VG-35 re-suspension: if the dwarf takes a different long job
  at the boundary the first suspend creates (live 2026-11-30:
  PickupEquipment #5830 suspended, #5846 taken instead of the
  construction #5828), the rule suspends the new job too, and
  resumes ALL suspended jobs once no construction is pending —
  no suspended job is ever lost. VG-35 gather gate: while a
  workshop construction is pending and the sole sane citizen is
  the only worker, decide() drops every `designate_gather`
  decision (rules 2/2b/2b2) — the daemon re-derives the gather
  box every tick from unmarked shrubs, so each designation is
  fresh supply (live decision 1701 designated 15 more shrubs
  while the construction was pending). The gate is scoped to
  the sole-sane-worker case and never touches brew/cook
  queueing (bounded supply: one decision per idle Still/
  Kitchen). Honest limit (VG-35): re-suspension converges only
  while the competing-job pool does not refill faster than the
  rule drains it — the gate stops the planner refilling it, but
  the game still creates jobs the planner cannot refuse (the
  PickupEquipment ground-gear chain), and the live evidence
  cannot tell whether #5846 was the next chain link (finite
  gear — the pool drains) or a re-creation for the same gear
  (the pool never drains). If the game re-creates
  PickupEquipment for the same gear indefinitely, the rule
  suspends one new job per tick and the construction still
  waits — that is the live-proof watch item. (2026-11-30 ~14:40
  UTC: the VG-34 replay closed VG-33/VG-34 via the prune path —
  both suspended jobs vanished, freeing the one-record map — so
  the persistent-job case this rule is built for is VG-35's
  reframed bar, not yet observed live.)
- The action side matches: `build_workshop` waits on a workshop
  of the requested kind that is already under construction
  instead of placing a second one (see ACTIONS.md), and the
  craft rule does not queue on a stage-0 workshop or order a
  build when the buildings section failed (below).

### Needs: distress
- A citizen past a distress line (starving / dehydrated / exhausted /
  wounded / stressed) logs a priority-1 `needs:distress` decision
  naming the dwarf and the kinds. The decision is a log + a pointer
  to drink/food (the usual cause). A wounded dwarf ALSO fires the
  hospital rule below, so the distress log no longer claims there
  is no hospital.

### Needs: hospital (R2-11; rule 2e)
- The daemon calls `hospital.hospital_summary(state)` once per
  planner tick (triage, staffing, hospital presence, supplies) and
  threads the one next step (`survival.hospital_next_step`) into
  `decide()` as `hospital_step`, with a verified zone site
  (`hospital_zone_site` — from the placement cache, falling back
  to an underground search one level below the surface, where a
  hospital belongs; a built-up fort has no free surface 5x5, and
  the search falls back to 3x3 when no 5x5 fits the dug rooms) when
  the step needs one. Order: hospital zone first (no zone, no treatment),
  then staffing gaps (no diagnostician, no treatment), then
  supplies. The zone step builds via `create_zone`
  (`zone_type` "hospital", 5x5 on a verified surface site, or 3x3
  from the underground search when no 5x5 fits); the staffing
  step enables the missing labor (`labor_toggle`, `on: True`) on
  the best-skilled dwarf the summary names, resolved to a unit id
  by the daemon; the supplies step is a log naming the shortfall.
  A surgery proposal is never auto-queued: `propose_treatment`
  marks it `requires_model_decision`, so it surfaces to the model
  instead. The step is validated in `decide()`, never trusted: a
  zone step without a verified site and a labor step without a
  resolved dwarf degrade to a held log (`:held` goal key), never a
  blind build or a toggle on nobody. The hospital brief is
  journaled (kind `hospital`) only when it changes.
- Known bounds (see `docs/integrations/INTEGRATION-R2-11.md`): triage severity is a
  heuristic over wound count and parts (the observe state carries
  no wound type / bleeding flag); plaster-powder stock, water on
  hand, and crutch need stay `None` (unknown, never zero); the
  zone site is a verified surface 5x5 or an underground 5x5/3x3
  one level below the surface — furniture inside the hospital
  (beds/tables/traction bench/chests) is NOT auto-built, and an
  indoor site near the beds is a follow-up.

### Needs: stress relief (LP-26; VG-55 construction labor; LP-26 stress fix)
- When a citizen's CraftObject or EatGoodMeal need is deeply unmet
  (focus ≤ −20000 — live Logem: CraftObject −70330, EatGoodMeal
  −28132), rules 1f/1g fire one relief step at a time, priority 4,
  domain `needs` (`src/dfagent_harness/stress_relief.py`, pure):
  enable the construction labor for the build material (VG-33:
  CARPENTER for a wood build, MASON for a stone build — retained
  as a sequencing step under VG-55, NOT required to build: no
  labor gates ConstructBuilding uptake, so the build would
  proceed without it), build the
  craftsdwarf's workshop (stone or wood; first free workshop
  site, same claim dance as the slab rule) or the kitchen (LP-26
  stress fix: the meal route owns the kitchen build while the
  need is deeply unmet, stone or wood — the production rule
  skips it in that case, so the fort never orders two kitchens),
  enable the relief labor (STONE_CRAFT / COOK) on the neediest
  dwarf lacking it, then queue one craft (`make_craft`, job
  MakeCrafts — stone OR wood, LP-26 stress fix) / cook 2 meals.
  Guards: one job at a time (a queued MakeCrafts / PrepareMeal
  suppresses the queue step), the craft gates on stone ≥ 1 OR
  wood ≥ 1, the meal gates on ≥ 2 distinct food stacks, and the
  kitchen build gates on a free workshop site (no site, no
  build). VG-34: the craft queue step does not fire on a
  workshop still under construction (`construction_stage` 0 — a
  craft queued on an unbuilt workshop sits unworked and then
  silences the rule), and the build steps do not fire when the
  buildings section failed (`has_buildings` False — a failed
  collect reads as "no workshop" and would order a second
  placement while one is pending). The meal shares goal key
  `food:cook` with the survival cook rules (same action, same
  cause on failure). Meal value gate (2026-12-14): EatGoodMeal
  satisfaction needs a meal over 20☼/unit (or a preferred
  food), so the whole meal-relief route is silent when a good
  meal already exists to eat or no cookable stack's
  superior-quality predicted value crosses 20☼/unit
  (`stress_relief.meal_value_gate` over stocks.lua's value
  read), and its order is capped to the valuable stacks; the
  production kitchen build is no longer suppressed in the
  unsatisfiable case. No value read (old collect) keeps the
  pre-gate behaviour.
- Audit #12 (2026-12-05): the craft-labor toggle fires for the
  neediest dwarf whenever HE lacks the labor for the material the
  queue will pick (stone → STONE_CRAFT, wood → WOOD_CRAFT) — even
  when another dwarf already holds it. The old gate (toggle only
  when nobody holds it) left the neediest dwarf permanently
  ineligible while an incumbent crafter held it: live on S2, Cog
  made every craft (focus ~+350) while Udib's CraftObject focus
  fell −69585 → −130735, because the need is per-dwarf and only
  the maker is relieved — the rule re-queued one craft per
  completion (236 completions of 244 queued, job_accounting) and
  the loop detector fired. The queue also backs off: after 4
  executed queues (the 1st sets the baseline; the next 3 futile,
  `CRAFT_FUTILE_MAX`, planner `_craft_futility_observe`), the
  queue is blocked in the failure memory (`loop_blocked` event,
  `loop_warnings` in the snapshot) until the cause clears — the
  need lifts, the neediest dwarf gains the labor the block reason
  names in "Enable <LABOR>", or his focus rises above the
  engagement focus. Scratch run 1 proved the first version of
  both halves wrong: the toggle named only STONE_CRAFT while the
  queue picked wood (stone 0), so Udib stayed ineligible for the
  crafts actually queued — and the block cleared the instant it
  engaged, because its cause check looked for STONE_CRAFT, which
  he already held. The toggle step is never blocked: enabling
  the labor on the needy dwarf is the fix path. (The stuck
  MakeCrafts job_13392 is a different shape — a job that sits
  unworked and silences the rule — already handled by the
  stuck-job suppressor, not this backoff.)
  Gated on the last dwarf not being insane (an insane dwarf will
  not craft or eat; the slab route remains the lever there).
- The labor steps are the STRESS.md §2.5 relief exception: a
  category-0 dwarf is normally excluded from ALL labor candidacy,
  but STONE_CRAFT / COOK are relief labors — the labor IS the
  relief, and the sole citizen could otherwise never work the job.
  VG-33 adds the construction labor as a second, separate toggle,
  scoped to the workshop-build step only (VG-55: retained as a
  sequencing step, not required — no labor gates
  ConstructBuilding uptake). The
  LP-26 stress fix extends it the same way to the meal route's
  kitchen build and to the slab chain (MASON before the mason's
  build / make_slab / memorial placement, DETAIL before the
  engraving — the make_slab / engraving / placement toggles are
  required, those workshop jobs need their labors; the
  mason's-build toggle is retained sequencing, VG-55). Scoped to exactly these
  labors, only when the matching need is deeply unmet (craft /
  meal) or a named ghost's slab is being worked (slab chain).
  The dig gate and rules 1b/1c are unchanged.
- Imminent-break guard (LP-26 stress fix, rule 1e0):
  `stress_guard.break_imminent` — a category-0 citizen plus a
  fresh trigger event (a job cancellation, a `tantrum_risk`
  distress edge, a ghost battering him) in the last in-game day
  (1200 ticks) logs a priority-1 `needs:break-guard` decision
  and boosts the relief (1f/1g) and slab (4a) steps to priority
  1, so they take the 2-action budget ahead of brew/gather. It
  does not trip on the level alone, and never trips once the
  dwarf is already insane. Deliberately no suppression of
  brew/gather and no priority 0 (see STRESS.md §2.6).

### Needs: survival escalation (2026-12-04)
- Live S2 evidence: Fikod Mistêmseng died of thirst (Store
  diagnosis, thirst counter 65190) while drink sat at 85–94 in
  stock — an insane dwarf who does not drink, not a supply
  failure ("no drink available" is the diagnosis's fixed
  phrasing at thirst >= 20,000, not a stock claim). Food fell
  64 -> 38 -> 34 over two days with 22 of 24 dwarves idle, and
  the model noticed problems in the diary but did not chain a
  multi-step plan. The rule engine already has the survival
  answers, but on LLM ticks it never runs, and the snapshot's
  P1/P2 attention items are skimmable — so the harness does
  two things the snapshot alone cannot.
- Surfacing: the snapshot carries a SURVIVAL block first, ahead
  of Attention, never cut and never diffed away
  (`survival.survival_block_text`, `assembler._survival_section`).
  It fires on a citizen past a distress line, drink/eat-now at
  or below critical (5), a stock trend of 7 days or fewer, or a
  recent diagnosed thirst/hunger death, and names the exact
  first action ("DO THIS FIRST: <the suggestion>"). A dwarf
  past a distress line is also a priority-0 attention item
  (`attention.build_attention`, kind `dying_dwarf`, one item
  per need), naming the dwarf and the exact counter — and when
  he is insane it says plainly that brewing will not save HIM,
  so the model does not misread a breaking-dwarf death as a
  supply failure. The suggestion skips a dying-dwarf item when
  the corresponding stock is ample (drink > 20 / eat-now > 15):
  that is a breaking case, not a supply case. When the last
  living citizen is insane, the block names the slab route
  instead of demanding food or drink no dwarf will take
  (rule 1d2, in snapshot words).
- The ladder (`Planner._survival_escalate`, in `tick()` after
  the model decides): the rule engine's survival answer for
  the state is the need. When the model's decisions address
  the need's family — by ACTION, never the goal_key (the
  decider derives a digest key when the model omits one) —
  the need's count resets. When the model ignores it, the
  count rises; at 2 consecutive ignored ticks — or on the
  FIRST ignored tick when the need is immediate (a dwarf at
  thirst/hunger >= 50000, or a recent diagnosed need-death) —
  the ladder injects the rule engine's top survival decision
  at the front of the tick's decisions, marked in its reason.
  Bounds: at most one injected action per tick, only while
  the need persists, only a survival-candidate goal key
  (`survival.ESCALATION_CANDIDATE_GOAL_KEYS` + prefixes:
  brew/cook/gather, the still/barrels builds, the survival
  labors, the eat suspend/resume; never production, expansion,
  or a log-only block note). The injected decision runs
  through the normal execute loop — survival budget, backoff,
  and failure-memory block all apply — so a failing step
  backs off instead of hammering, and a step that lands
  removes that candidate (the brew is queued at that still,
  the meal is in flight) — with several stills the rule may
  offer the same need at the next still, and the ladder takes
  it while the need persists; it stops when no candidate
  remains, the model takes a survival step, or the need
  clears. The ladder never fires on a rule tick (the
  harness already decided) or when the last dwarf is insane.
  Every takeover is journaled with decider `rule` and
  fallback_reason `survival_escalation`, plus a
  `survival_escalation` journal event — never under the
  model's label.

### Needs: outcome verification + route escalation (2026-12-12)
- Live Zokunthob evidence (proof/food-chain/PROOF.md):
  gather/cook/brew returned ok=1 for ~200k ticks while edible
  stock never moved. ok meant jobs spawned, never that food
  was yielded, and repetition produced journal rows, not
  escalation. `outcome.py` is the deterministic fix, in the
  planner (not the model prompt): every executed survival
  action records an expected outcome — a named stock metric
  that must rise above its tick-start baseline within a
  window (gather 3600 ticks, cook 4800, brew 6000,
  butcher/farm infrastructure 7200) — journaled as
  `outcome_expected`. Later collects verify it by PEAK (a
  working route's yield gets eaten/drunk, so the endpoint can
  sit at baseline): peak above baseline is
  `outcome_verified`; window expiry with no rise is
  `outcome_failed`. An unknown metric never fails a route
  (a bad collect must not invent a failure; twice-window
  unknown drops as unverifiable), a clock rewind drops
  expectations from the rewound future, and a repeat ok does
  not extend a pending deadline.
- Escalation (`Planner._outcome_escalate`, every tick, rule
  and model alike): while the need is still at/below warn, a
  failed route is banned for two windows — repeat decisions
  for it are dropped whichever decider proposed them — and
  the next available route is injected at priority 1
  (`outcome_escalated`): food gather -> cook -> butcher ->
  fish -> farm, drink brew -> gather -> farm. Availability
  reads the same summary/sites as the survival rules (kitchen
  + cookable stock + manager for cook; still + brewable +
  barrels for brew; livestock + shop/site for butcher;
  verified farm site + seeds for farm). Fish is always
  unavailable today (no fishery kind / fishing action) and a
  built butcher shop still lacks a slaughter action — both
  are named as missing routes, never silently skipped. When
  no route is available, one `outcome_blocked` diagnosis per
  failed-set episode names every missing route and why,
  instead of a journal row every tick. A recovered need
  clears its bans; `status()` carries `outcome_pending` /
  `outcome_failed_routes`.

### Needs: idle hands (rule 1i) and meeting area (rule 1h)
- Mass idleness (S2 live 2026-12-03: 22 of 25 dwarves idle
  while the fort stays alive): the snapshot carries a
  priority-2 `mass_idleness` attention item with the idle
  count plus the specific work waiting (queued jobs by type,
  brews at stills, idle workshops, fallow plots — or the
  honest "no work is queued" when nothing waits), and rule
  1i assigns idle dwarves to work already queued: the
  largest waiting job type whose labor is short of its want
  gets one toggle on the best idle workable adult
  (`src/dfagent_harness/idle.py`, pure). The count is
  workable adults only — children, babies, breaking and
  insane dwarves never count — and fires at ≥ 5 idle and ≥
  half the workable adults. The rule never queues new work:
  queueing is the model's job (the item names what to
  queue) and the survival rules' job when drink/food run
  low. Job → labor map: GatherPlants / HERBALIST (want
  scales with the backlog, LP-26 Run B), PlantSeeds / PLANT,
  Dig / MINE, PrepareMeal / COOK, MakeCrafts / STONE_CRAFT,
  Fish / FISH, Hunt / HUNT, brew (CustomReaction inside a
  Still rect) / BREWER.
- Meeting area (rule 1h): a sane category-0 or category-1
  dwarf whose Socialize need is deeply unmet (focus ≤ −20000)
  gets a 3x3 `meeting_area` zone (`create_zone`) at the first
  free site, priority 2, domain `needs`, goal key
  `needs:meeting-area`. Category 1 is the early band: Fikod
  Mistêmseng was highly stressed for a week before he tipped
  into raving, and by category 0 he was already unreachable —
  the rule fires while the dwarf is still sane and reachable.
  The breaking-dwarf attention item carries the intervention
  lines for the dwarf's worst unmet needs (craft / meal relief
  with its live gate, the meeting area, or the honest no-route
  for prayer and the rest); a sane highly stressed dwarf gets
  a P1 early-warning item of his own (`stressed_dwarf`) with
  the same lines; an insane dwarf's item says he takes no
  orders. See STRESS.md §2.4–2.4d.
- Labor strip (rule 1h2, LP-26/VG-49): a sane category-0
  adult's non-relief labors are toggled off one per tick
  (`idle.labor_strip_step`, goal
  `needs:labor-strip:<cid>:<labor>`, guard-boosted like
  1f/1g, rides the safety net). A category-0 dwarf takes
  no work jobs (VG-49), so queued-work relief cannot
  execute on him; the toggle is instant and needs nothing
  from him. Relief labors (STONE_CRAFT/WOOD_CRAFT/COOK/
  CARPENTER/MASON/DETAIL) are exempt. Holder counting
  excludes category-0 holders everywhere it decides hands
  (idle-hands, PLANT/labor-want/MINE/§11/forge sites,
  and the relief-side `stress_relief._has_labor` /
  `slab._has_labor` copies — vg49-lp26-claim-mood;
  category 1 counts, unreadable stress fails closed) —
  before this, a breaking holder read a labor want as met
  while queued work sat handless. See STRESS.md §2.7.
- Safety net (2026-12-04): rules 1f/1g/1h/1h2/1i run on model
  ticks too, not only when the model fails. The wiring
  before this returned the model's decisions whenever the
  model answered, so these rules only ran on model-failure
  ticks — and S2 shows they then never fired (zero
  `idle:` / `needs:meeting-area` decisions ever; decisions
  785–791 all `llm:deepseek-v4-flash`). On a model tick the
  same factored steps run and merge in (`_safety_net_decisions`
  / `_merge_safety_net`): same conditions, same site
  discipline (the model's decisions count as claimed), a net
  copy dropped when the model already ordered the same goal /
  action / build kind, the merged list sorted like decide()
  sorts (survival tier first; then starved non-survival rows
  deferred ≥10,000 game ticks, oldest first — THR-B bar 2, so
  an aged row eventually executes ahead of a fresh P1 stream
  instead of losing the static tiebreak forever; deferral ages
  survive a daemon restart (RR4-1: rebuilt at Planner
  construction from the journal's deferred rows, rewind-guarded
  on the first live tick, like the loop blocks and outcome
  bans); then
  effective priority with aging, static priority, domain
  rank), the tick's budget caps still applying. Net rows journal as
  decider `rule`, fallback_reason `safety_net` — never as the
  model's — and `safety_net` is not a model failure (no
  "last tick fell back" notice). When the model fails, the
  rule engine decides the whole tick as before and the net
  does not duplicate it. UNVERIFIED live: the next breaking
  dwarf gets an intervention decision on S2, and rules 1h/1i
  fire on the live loop (journal evidence).
- Safety-net farm (2026-12-13): the farm rule's P2 survival
  half rides the net too — fallow seeded plot crop set
  (`needs:farm-crop`, season-plan crop), urgent underground
  staple build (`expansion:farm-underground` at P2 needs when
  the surface biome is dead or food/drink critical), and the
  PLANT labor toggle (want 1, or 2 while food/drink critical;
  rule 1b's ranking and `labor:PLANT:<id>` goal key). One
  shared `_farm_decisions` rule serves decide() (whole rule,
  incl. fallow/held logs) and the net (actionable steps;
  the P5 farm-scaling builds joined the net 2026-12-14,
  RR3-5 remainder4; logs stay rule-tick work). Before
  this the farm rule lived in decide() only, so on model ticks
  it never fired deterministically — live food 0 edible with
  dwarves starving (decision 860), PLANT model-improvised
  (decision 859). A model crop set on the same plot, any model
  farm-plot build, or a model PLANT enable suppresses the
  net's copy.
- Safety-net drink/food (2026-12-13, RR3-5 head): the drink
  chain (rule 2: brew/gather/barrels/Still at critical P1 and
  warn P2, second Still), the food chain (rule 2b: cook/gather
  at critical/warn), the survival labors (rule 1b
  HERBALIST/BREWER/COOK/MILK/BUTCHER — PLANT stays with the
  farm rule — and rule 1c MINE), and the eat/drink boundary
  suspend/resume (rules 1e/1e4) ride the net too, as shared
  blocks (`_drink_decisions`, `_food_decisions`,
  `_survival_labor_decisions`, `_miner_labor_decisions`,
  `_boundary_decisions`) at their decide() priorities (needs
  P1/P2, survival budget; 2 slots/tick, deferred rows age).
  Before this, model ticks got these only via the survival
  escalation ladder: one candidate per tick after 2
  confirmed-ignored ticks, so parallel warn brew+cook and the
  toggles that staff them queued behind each other. In the net
  every unmet labor want is proposed at once on distinct
  dwarves (decide() keeps one toggle per tick); rule 1b fires
  at the warn lines as well as critical/trend, because with
  zero BREWER holders no warn brew row can exist
  (`_brew_affordable` caps at 0). Held logs stay rule-tick
  only; gathers respect the VG-35/backlog gates; a model
  brew/cook/gather/labor-enable/suspend suppresses the net
  copy, and the escalation ladder skips candidates the net
  already carries (its remaining job is the trend/death/
  animal/fishing/kitchen-exclusion remainder).
- Safety-net remainder4 (2026-12-14, RR3-5 last slice):
  production workshops (rule 4 carpenter/kitchen), clothing
  (4c loom/clothier/weave/garments/labors), beds (4b
  place/make), industries (4d furnace/smelter/forge/
  charcoal/smelt/lye), the section-5 stairwell extension
  toward stranded thread, the P5 farm-scaling builds, and
  the trade-depot build ride the net too, as shared helpers
  at their decide() priorities (P4 production / P5
  expansion+depot spend the non-survival budget and age;
  the forge-labor toggle is P2 needs). With the earlier
  RR3-5 slices (threat/seal, farm, wood, stone, drink/food,
  trend/death/distress/hospital, extremis band,
  animal/fishing/kitchen/mood/justice) every enumerated
  decide()-only family now rides the net; only held/fallow
  logs stay rule-tick work. A model copy of the same route
  step (queue job, manager order, workshop/furniture kind,
  depot, dig, labor enable) suppresses the net copy, and a
  build whose tile a claimed decision already took waits a
  tick.
- Honest limit: this is breakdown prevention, not a cure. The DF
  wiki Stress page says recovery takes in-game YEARS even under
  ideal conditions, and lists "being unable to craft an item" /
  "not having decent meals" under "Things that didn't matter" for
  long-term memory — the relief targets short-term focus (live:
  drinking/sleeping/eating each shaved a few points). The fastest
  turnaround, the therapy squad, has no route (see below).
  VERIFIED live 2026-12-04: a bare MakeCrafts job (no material
  in the job) IS claimed and "worked" but vanishes producing
  nothing — the same bare-plain-job defect as the slab. The
  spec now carries explicit material job_items, stone first
  (1 BOULDER → 3 stone crafts, 1 WOOD → 2 oak crafts per job).

### Needs: strange mood (R2-17)
- A moody dwarf cannot build a workshop themselves, so the planner
  builds it: at stage `announced`, the workshop for their highest
  moodable skill (`moods.workshop_for_skills`) becomes a priority-2
  `mood:workshop` `build_workshop` decision (kind from
  `moods.WORKSHOP_SUBTYPE_TO_KIND`) at the first free workshop site
  not already claimed this tick — skipped when the workshop already
  exists, when no site is available, or when no moodable skill is
  known (then the plan waits for the claim).
- At stage `gathering` / `at_workshop`, the next demanded item
  (from `state["moods"]`, the daemon-run `mood.lua` probe) becomes
  a priority-2 `mood:material` log decision naming the item with
  have/need, so the model provides it through normal play. The
  harness never cheats items in. Without the probe the planner
  surfaces nothing — demands are unknown, never guessed.

### Threats
- Hostile distance is Chebyshev distance from the nearest hostile to
  the nearest citizen. ≤5 tiles: priority 1, pause the game, hold.
  6–15 tiles: priority 2, log and watch. >15 tiles: no decision —
  except siege scale: ≥3 hostiles at ANY distance (or 2+ near/
  critical) creates the Shelter burrow if missing and raises the
  civilian alert (Zokunthob 2026-12-12: 28 undead at ~99 tiles read
  "far", no decision fired, 8 citizens died before the next tick).
  Clear map lowers the alert and re-opens doors the seal locked.
- Sealable shelter route (priority 2, before any siege): a surface
  camp has no door to seal, so the planner builds one early from
  the daemon dig site — down-stair, up-stair, a single doorway tile
  beside the landing (direction probed by the daemon: the one
  whose tiles stay capped, not breaching open sky on a slope),
  a 3x3 room behind it (tiles flanking
  the doorway stay solid, so the doorway is the only entrance),
  a wooden door in the doorway, the Shelter burrow over the
  room (a pre-existing surface Shelter burrow is retargeted
  underground via `retarget_burrow`, never read as complete —
  burrow bbox is probed), a food stockpile in the room as
  the siege reserve, and a 1x1 wood stockpile as wall-seal
  material. Open doorway flanks are walled (`build_wall`)
  before the doorway digs. One step per tick, regardless of stone
  stock; §5's stone dig stands down while the route digs. The
  shelter stage is always derived from the doorway/room tiles:
  a dug §5 room (`deep`) does not mean the shelter doorway is
  dug (live decision 548 built a door at a wall tile that way),
  and a direction with open doorway flanks is rejected (a door
  there seals nothing). On a siege trigger the door locks once
  every citizen is inside, or when hostiles are within 25 tiles
  of the doorway with at least half inside, or within 8 tiles
  regardless — hostile distance to a far gatherer no longer
  seals an empty room. A forbidden door alone is NOT a seal
  (live scratch 2026-12-13: citizens touching it clear the
  forbidden bit and a goblin at the landing followed one
  into the room), so with every citizen inside the planner
  also walls the room tile beside the door (`build_wall`,
  material from the wood reserve); stand-down lowers the
  alert first, then removes the wall (`remove_wall`) and
  re-opens the door. While a siege is unsealed the daemon's
  advance window shortens to ~150 ticks so alert → inside →
  lock/wall lands before hostiles cross the map.
- Responses are shelter-only. There is no military (see below), so
  the planner never sends anyone at a threat, armed or not.
- Safety-net threat (2026-12-13): the actionable threat steps
  ride the safety net on model ticks, first in net order — seal
  locks, Shelter burrow create + civilian alert, shelter door
  lock + wall-seal, stand-down (lower alert, remove wall,
  re-open sealed doors), and the sealable-shelter route step.
  Before this the threat block lived in decide() only: on a
  model tick (qwen4 primary) burrow/alert/lock/wall fired only
  if the model chose them — the daemon siege window only
  decided more often (~150-tick advance) and the survival-
  escalation ladder's candidates are food/drink only. One
  shared `_threat_decisions` rule serves decide() (whole rule,
  incl. hold/watch/propose logs and the pause hold) and the net
  (actionable steps only; logs and the pause hold stay
  rule-tick work — the daemon journals threat_hold itself and
  unpauses at tick end, and a pause row would spend a survival
  slot ahead of the alert). Threat P2 (the shelter route) is
  survival budget now, so an aged craft-relief step cannot
  take its slot; the escalation ladder injects behind threat
  P1/P2 steps for the same reason. A model copy (same burrow,
  same alert direction, same door, same wall tile) suppresses
  the net's copy; a model lowering the alert mid-siege does
  not suppress the net's raise.

### Nobles
- Manager (position 10) is appointed first, via the `n` nobles
  screen with xdotool (`ui.appoint_noble`) — a Lua write into
  `assignments_by_type.MANAGE_PRODUCTION` does NOT work (screen stays
  VACANT). The expedition leader (first adult citizen) is appointed.
  Bookkeeper (13) and broker (12) are not yet appointed by the
  planner (see "does not do").

### Production
- **Carpenter** (WORKSHOP_SITES[1]) when none exists and wood ≥1.
  **Kitchen** (WORKSHOP_SITES[2]) when none exists and stone ≥1
  — and the EatGoodMeal need is NOT deeply unmet (LP-26 stress
  fix: while it is, the meal-relief route owns the kitchen build,
  stone or wood, with its own construction toggle; this rule
  skips, so the fort never orders two kitchens). When nobody
  holds MASON the rule toggles it first (stress-aware pick, like
  rules 1b/1c — a breaking dwarf is excluded here; the relief
  route's own toggle covers him while his need is deep), and
  builds on the next tick.
  **Still** is built by the drink rule (first free workshop
  site — LP-26 stress fix: the relief builds run first and may
  already hold the first site, so the still build takes the
  next free one instead of ordering a second build on the
  same tile).
- **Slab route (4a):** one step at a time for a named ghost —
  build the mason's workshop (stone), make a slab, engrave it,
  place the memorial. Each work step is preceded by a labor
  toggle when nobody holds its labor (LP-26 stress fix: MASON
  before the build / make / place, DETAIL before the engrave —
  the chain stalls at its first step without them; children and
  babies are excluded from the toggles). The guard (1e0) boosts
  the slab step to priority 1 on a break-imminent tick.
- **Beds:** when a carpenter exists and beds < citizens: place a bed
  item at a verified site if a placeable bed is in stock (`bed_units`
  — placed beds never count), else queue
  `make_bed` (max 3) if wood ≥1 and no CustomReaction is queued.
- **Barrels:** queued at the carpenter when drink is critical and
  barrels are 0 (see drink rule).
- **Clothing (4c, R2-19, verified live 2026-12-04 on the scratch
  fort):** build the loom (thread ≥1, no Loom), build the
  clothier (cloth ≥1, no Clothiers), weave at the loom
  (weaveable = thread − reserve 10, no WeaveCloth queued),
  make shoes/shirt/trousers at the clothier (makeable = cloth −
  reserve 5, need ≥1, footwear first), with WEAVER /
  CLOTHESMAKER labor wants when a workshop stands and stock ≥1.
  One build per tick across all build rules (a fresh P4 build
  otherwise starves a deferred P5 dig forever on the domain
  tiebreak). The floor is population + population//5 per slot;
  need = shortfall + X/XX replacements; on-hand = IN_PLAY
  totals minus worn. Live: make-shoes / make-shirt /
  make-trousers decisions executed ok, and the loop built the
  loom and clothier itself. Caveat: the thread count includes
  unreachable cavern thread, so the weave rule queues jobs the
  game cancels with "Needs 1 unused thread" once reachable
  thread is spent — reachability-aware counting does not exist
  yet. No planner rules exist for quern/millstone/mechanisms,
  dyeing, milling, processing, shearing, or tanning.

### Expansion
- **Dig:** the stone-supply needs rule above (below the 12u
  floor, not only at stone 0) digs the daemon-derived dig
  site: the down-stair first, then the room one level below,
  then deep columns. The site is area-derived, never
  hardcoded (LP-10).
- **Prerequisite chain:** a build or queue that cannot run for
  want of stone (stone known 0 — the mason's workshop for the
  ghost's memorial slab is the live case: the model retried the
  build twice on S2, decisions 767/772, instead of digging) is
  replaced before it reaches `act()` with the dig that produces
  the stone (`prerequisite.substitute`, applied in
  `Planner.tick` on whichever decider's output — in LLM mode
  the rule engine's §5 dig never runs while the model keeps
  deciding, so the chain has to live here, not in `decide()`).
  The dig spends the build's budget slot that tick; when the dig
  itself cannot run (no site, no able miner, no pick) the build
  is held with the reason named instead of executing a doomed
  build. The substituted dig decision's reason names the chain
  and the replaced decision; one `prerequisite_chain` journal
  event fires per (action, kind). Only stone is substituted —
  the dig is the only prerequisite the harness knows how to
  satisfy; wood/plants/barrels still fail fast at the action.
  A failure-memory block on a "no accessible material" build
  clears the tick the material arrives (`_cause_still_holds`),
  so the chain's dig unblocks the build it exists to serve.
- **Food stockpile (survival, needs P2):** no stockpile that
  accepts food (buildings.lua `stockpile_categories` from
  `settings.flags`; a wood pile does not count, an unreadable
  category abstains) → `create_stockpile` category `food` at
  the daemon's verified `food_stockpile_box` (5×5, else a
  verified 3×3 — no free 5×5 existed near the live fort's
  centre; food piles are created with barrels, one per tile). Food never
  spoils in a stockpile and rots everywhere else, so storage
  is part of the food chain, not expansion: the old expansion
  P5 rule deferred 6/6 proposals on the live fort, which
  reached tick 267926 with no stockpile and gathered food
  rotting on the ground (food-buffer-rot, 2026-12-12). The
  step rides `decide()` and the safety net (model ticks), the
  model derivation treats a food stockpile as survival, and
  no verified site is a held log naming the blocker.
- **Farm plot:** no farm plot + seeds ≥5 + a still exists → build a
  3×3 plot at FARM_SITE (80,80,42). Placement only (see below).

Fixed sites (all z=42 unless noted): still (88,85), carpenter
(92,86), kitchen (next WORKSHOP_SITE), farm (80,80), beds from
(93,93), food stockpile (96,90–100,94), dig stairs (100,100),
dig room (97,97,41–103,103,41), gather box (70,87–92,98).

## The missing-section rule (the duplicate-carpenter fix)

A failed observe section means "unknown", never "zero" or "none".
`_summary` records section presence (`has_buildings`,
`has_stocks`, `has_units`, `has_jobs`, `has_items`) and every rule
that needs a section skips when it is absent. Before this fix the
planner read a failed buildings section as "no carpenter" and built
one per bad tick — three carpenters (#15/#17/#21) on Athelunol,
2026-11-26. The daemon retries next tick; it never acts on a
partial state.

## What the planner does NOT do (and why)

| Missing | Why / status |
|---|---|
| Military squads, training, stationing | Not implemented. Threat response is shelter-only (pause + hold). Creating a squad needs the `m` military screen via keystrokes; weapons/armor assignment needs a working equipment stock — both unprobed. Never send unarmed civilians at a threat. The "therapy squad" (LP-26: a squad scheduled to train with NO barracks, so the dwarf seeks to satisfy needs instead — the fastest stress turnaround per the DF wiki Stress page) has no route either: `military.py` ranks recruits and sizes squads only, orders are proposal-only, and no DFHack 0.47.05-r8 script creates a squad or writes a schedule. |
| Hospital zone (beds, water, soap) | Not implemented. Hospital zones are UI-only (`i` menu); no verified path yet. Wounds heal on their own in the current fort (5 wounded → 0 over the window). |
| Tavern / temple | Not implemented. A temple is a LOCATION created from a meeting-area zone via the locations menu, and no DFHack 0.47.05-r8 script creates a location (the `df.abstract_building_templest` struct is exposed in `symbols.xml`, but the zone→location link + deity dedication are unverified game internals — hand-building one is the same class of risk as the missing holder-ref crash — live-refuted on scratch 2026-12-13: deity/religion/flags/name/pos/owner variants produced zero Prayer activities in ~110k ticks and the all-in variant killed the scratch DF; do not retry). So PrayOrMeditate, the largest live deficit (−140660 ×2), has no route; needs carry `deity_id` and civzones carry location fields so an existing temple is recognized. Stress is logged (distress) and treated by the LP-26 craft/meal relief rules and the meeting-area rule (1h). |
| Meeting area | Implemented (rule 1h, 2026-12-03): a sane category-0 dwarf with a deeply unmet Socialize need gets a 3x3 `meeting_area` zone (`create_zone`) at the first free site; the buildings collect emits the zone kind so the rule goes silent once one exists. |
| Farm-plot crop configuration | Placement only. Configuring crops needs the `q` menu on the plot; unprobed. A plot with no crop configured grows nothing. |
| Fishing / hunting | Not implemented. Gathering covers the same need (raw plants) with a verified path. |
| Bookkeeper / broker appointment | Not implemented. Manager first (it gates all manager orders); the other two use the same `n`-screen path and are a small follow-up. |
| Manager orders | The planner never creates them (only `run_task`/TASK_DEFS does). Manager-order-worked verification is still open. |
| Clothing | Implemented (R2-19, rule 4c — see Production above): loom/clothier builds, weave, make shoes/shirt/trousers, WEAVER/CLOTHESMAKER labor wants. Dyeing, milling, processing, shearing, tanning, and quern/millstone/mechanisms have no planner rules yet. |
| Burrows / civilian alerts | Implemented (R2-15, verified live 2026-12-04): `create_burrow` (direct struct construction) + `set_civilian_alert` (raise/lower); no suspend state in 0.47.05 — assignment / alert is the switch. Planner rules emit the shelter steps (siege alert + sealable-shelter route, see Threats). |

## Verified live on Athelunol (2026-11-25/26)

- Still #14 built (wood, stage 3), manager Udil Sodelkosh
  appointed (position 10, assignment 6).
- Gather designated on GATHER_BOX: 5–6 shrubs marked, GatherPlants
  jobs spawned (ids 262–266, later 407–411, 419+, 442+).
- Carpenters #15 + #17 built (stage 3); farm plot #18 built
  (stage 3); food stockpile #20 created (category `f`).
- `queue_job` make_bed ×3 on carpenter #15 (job_ids [-1,-1,-1] —
  queued, completion not yet verified); bed placement via
  `build_furniture` not yet verified (needs a bed item).
- Brew end-to-end NOT verified: no brewable plants were ever in
  stock (drink plants empty), so the still never brewed.
- Liaison meeting dismissed by the daemon (topicmeeting → `a` →
  takerequests → `Esc` → topicmeeting → `a` → requestagreement →
  `Esc` → textviewer → `Return`).

## Composed tasks and recipes

A composed task (`task:<name>`, daemon `TASK_DEFS`) is one action
name the model calls; the harness runs the whole chain and verifies
the end effect. Single-action tasks (brew, cook, make_bed,
make_barrel, gather, farm) queue one job and wait for it to leave
the job list; a cancelled job is a failure, not a success.

In the live loop (decider=llm, G6) a catalog `task:<name>` proposal
is a first-class decision: the validator accepts it (kwargs
normalised to `count` 1–20 plus the task's catalog params —
`smelt_ore`/`make_weapon` name their required tokens), the planner
routes it to `daemon.run_task` like `drain_flood`, and the outcome
journals under the model's decider credit — executed, or failed
with the runner's have/need reason. It never rejects the whole
tick to rule fallback; only an unknown task name rejects. The live
catalog lists the tasks (no query routes). VERIFIED live
2026-12-12 (G6, `proof/task-actions-live-loop/PROOF.md`): qwen4
proposed `task:brew {count:2}` on a scratch fort, executed under
llm credit, drink 42->92, no rule fallback; broken-precondition
twin failed fast naming have/need. smelt_ore/make_weapon token
kwargs not yet live-run (manager appoint fails headless scratch).

A recipe is a task whose spec carries `steps`: an ordered list run
in sequence, each step verified, a failed step stopping the recipe
with a diagnosis naming the step, why it failed, and the fix
(R3-P0-4, ADVANCED_MECHANICS §0). A step is one of:

- `{"task": "<name>"}` — a sub-task (single-action or another
  recipe, max 3 levels deep; a self-referential recipe fails
  naming the nesting, never recurses forever).
- `{"action": "<name>", "kwargs": {...}}` — one raw harness action,
  verified by its own read-back.
- `{"verify": "<predicate>", ...}` — a state check with no side
  effect: `workshop_exists` (subtype), `building_exists` (type,
  optional subtype), `stock_at_least` (kind drink/food/wood/stone,
  units). An unknown predicate fails, never passes.

Step kwargs support `$param` placeholders resolved from the recipe
call's kwargs (a missing parameter fails the step naming it).
`count` is ignored for recipes (a recipe runs once). The dry-run
plan (`GET /v1/tasks/{name}/plan`) renders a recipe's real steps;
legacy tasks render the same four lines as before.

First recipe: `stock_drink` (make a barrel, then brew) — the live
proof vehicle for the framework. The well recipe is NOT defined
yet: `build_furniture` has no `Well` kind and there is no Well
construction route (ADVANCED_MECHANICS §1), so a well recipe would
fail at its build step with a named reason until that route lands.
The well follows when its route exists; the framework is proven
with `stock_drink`.

## What went wrong live (the honest record)

- **5 citizens died of dehydration** (Kogan Mûthkatost tick 224421,
  Feb Rilbetfath tick 226373, Datan Erushninur tick 224971, Nil
  Idòeton tick ~230445; Deler Stûeegilstinthäd gone, cause
  unrecorded) while drink sat at 0–2u. The drink-critical rules
  existed, but the daemon was stalled (planner stall #1, liaison
  freeze) or crashing through the critical window, and the
  gather → haul → brew chain never produced drink in time. The
  planner's design would have gathered earlier if it had run
  continuously from the baseline — it did not.
- **Three carpenters** from deciding on partial states (fixed by
  the missing-section rule above).
- **Nine game crashes** in the 2026-11-26 window (double-free
  aborts, texture-reset aborts, load aborts), plus a cell reboot
  that wiped apt packages and all processes. The acceptance window
  was never completed crash-free. See ACCEPTANCE.md.

## Model presentation

This section is required by the 2026-11-27 presentation constraint
(GOAL.md, coordinator log 2026-11-27 ~17:47 PT): every new system
must state how its information reaches the model, what it costs,
and what it deliberately does not push. The snapshot stays an
index: counts, exceptions, and diffs only, about 4,700 tokens
typical, never a replacement for full state. Budgets hold (target
30K, warning 60K, compaction 100K, hard cap 140K on a 200K
window), enforced by the assembler's token accountant with its
cut order. No system bolts its own dump onto the snapshot.

### Snapshot: the suggestion, once per tick

The planner's product in the snapshot is one suggested action
per tick, as a default, not an instruction, in this shape:

```
Suggestion: brew 2 at the still (drink 97, floor 70, 3 empty barrels).
```

The suggestion names the action, its parameters, and the
one-line why in game terms. The priority order (§Priority order)
and the decision rules per domain (§Decision rules per domain)
are harness policy; the snapshot carries the outcome, never the
rulebook. The model is told it may reject the suggestion. The
missing-section rule (the duplicate-carpenter fix) is a planner
rule: when a section the suggestion depends on is missing, the
planner says so instead of suggesting from stale state.

**Token cost.** At 7 dwarves, the suggestion as written above is
70 characters: about 23 tokens by the accountant's
3-chars-per-token rate, 17 on the wire. At 50 dwarves the
cost is about the same, about 200 characters: about 66 tokens
by the accountant, 50 on the wire. The suggestion is one action
with its parameters and one why, at any population; it does not
grow with the number of dwarves, the number of goals, or the
number of domains. If a future change makes it grow with any
of those, the change is refused until the suggestion is capped
again.

### Query route: the planner has no route; the catalog does

The planner is not queried. The model asks GET /v1/catalog for
what it can do, GET /v1/snapshot for the state, and the
per-system detail routes when it needs to choose. The planner's
priorities are not a route and are never dumped into the prompt.
When the model rejects the suggestion and acts otherwise, the
planner records the deviation and moves on; it does not argue.

### Briefing: none from this layer

The planner does not brief. Briefings come from briefings.py,
fired by events. The planner's stall handling sharpens the
prompt at 3 idle ticks and runs the snapshot's suggestion as a
fallback at 6 idle ticks; both are planner behavior, not
briefings. The model is never briefed about the planner's own
state.

### Opportunities: the planner feeds them, it is not them

The opportunities section carries at most 3 entries per tick,
each facts plus a query route, from the system docs. The
planner's per-goal backoff applies to build and production
goals, not to labor (§3.3 of LABOR.md), and the planner has no
labor domain. The planner decides which facts are opportunities
by the systems' rules; it never invents an opportunity entry of
its own.

### What the system deliberately does NOT push, and why

- **The priority order.** The priority order (§Priority order)
  is harness policy. The snapshot carries the suggestion it
  produces, never the ordering that produced it. The model
  decides from the fort's state, not from the planner's
  ranking.
- **The decision rules.** The rules per domain are harness
  policy, versioned in this doc. The snapshot carries the
  outcome. A rulebook dump would be a script, and the
  presentation gives the model what it needs to decide, not a
  script to follow (HARNESS_ROLE.md).
- **The goals list.** The planner's goals are not pushed. The
  snapshot carries goals only as the Goals section (assembler
  _goals), capped like every other section. The full goal
  hierarchy is harness state, not model input.
- **Stall handling as a threat.** The sharpened prompt at 3
  idle ticks and the fallback at 6 are behavior, not warnings.
  The snapshot never says "you are stalling". The model is
  told what the fort needs, not how it is performing as a
  planner.
