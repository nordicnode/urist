# INTEGRATION-R2-16 — justice

Track: R2-16, branch `track/r2-16-justice-design`. Status: DESIGN
ONLY (2026-12-04) — no harness code changed by this track; the
implementation track is briefed by this file. Worktree root
already holds `INTEGRATION.md` (R2-1's note), so this is a
separate file — same precedent as R2-4, R2-5, R2-8, R2-15, R2-17,
R2-18.

## What the system is

Grounded in the DF wiki "Justice", "Sheriff", "Captain of the
guard", "Fortress guard", "Hammerer", "Mandate", "Dungeon (zone)"
and "Restraint" pages (via the harness's own `dfq.py` index), and
in df-structures (`df.crime.xml`, `df.law.xml`, `df.mandate.xml`,
`df.incident.xml`, `df.world.xml`, `df.plotinfo.xml`,
`df.d_basics.xml` — master branch; where master disagrees with
the live 0.47.05-r8 binary, the live reading wins and the
disagreement is called out).

Justice punishes crimes committed in the fortress by citizens or
visitors: mandate violations, murder, disorderly conduct,
building destruction, vandalism, theft, and the rest of the
wiki's list. It is administered by a sheriff (small forts) or a
captain of the guard (once a mayor is elected at 50 population —
the sheriff's position disappears and the appointee reverts to
civilian), plus the fortress guard squad and the hammerer.

- **Officers.** Sheriff: appointed by the player on the nobles
  screen; room requirements Modest Office / Quarters / Dining
  Room, 1 chest / cabinet / weapon rack / armor stand; no
  mandates or demands of its own. Captain of the guard: same
  law-enforcement responsibility, heads the fortress guard
  (a 10-strong military squad, otherwise a normal squad), needs
  a mayor first. Hammerer: appointed noble, executioner, no room
  or furniture requirements. A weak sheriff is sometimes a good
  thing — a strong or trained guard can kill with a beating.
- **Crimes (wiki).** Violation of Production Order, Violation of
  Export Prohibition, Violation of Job Order (guild jobs mandated
  by the mayor), Conspiracy to Slow Labor (does not happen),
  Murder, Disorderly Conduct, Building destruction, Vandalism,
  Theft, Robbery, Blood-drinking (not in use), Embezzlement,
  Attempted murder/kidnapping/theft, Kidnapping, Treason,
  Espionage, Bribery. Witnesses sometimes file false reports
  against dwarves they hold grudges against; a vampire caught
  feeding typically files a false report framing another dwarf.
  Murder must be convicted by the player; mandate infractions
  are generally convicted without player input.
- **Reporting.** A crime is reported when witnessed. The justice
  screen's Open cases tab lists open cases oldest-first with the
  injured party, status, and the witnesses who reported it, and
  offers Interrogate / Convict. Closed cases list convictions;
  Cold cases are open cases older than a year; the Convicts tab
  lists everybody convicted with pending sentences and their full
  conviction history; the Intelligence tab holds what
  interrogation uncovered about hostile plots. There is no
  statute of limitations — a delayed sheriff appointment leaves
  a backlog, and the law then proceeds swiftly down the list.
- **Interrogation.** The captain escorts a suspect to their
  office and questions them; success is the captain's social
  skills against the target's. A success yields a confession
  (their own crime, or membership of a villainous organisation,
  possibly naming other members) in a report. Interrogating an
  innocent dwarf has no negative effects besides lost work time.
  Any new arrival can be investigated this way once at least one
  case is open.
- **Punishments, in increasing severity:** beating by a fortress
  guard; imprisonment; hammering by the hammerer. The level is
  set by the civilisation's ethics: PUNISH_SERIOUS is a beating
  or a month in prison; PUNISH_CAPITAL is 8 months in prison or
  50 hammerstrikes. 50+ hammerstrikes counts as an execution and
  deters future immigration. Punishments run sequentially (a jail
  term is fully served before a following hammering). Downgrades:
  if a crime calls for imprisonment and no jail is available,
  the guard downgrades it to a beating (criminal happy, injured
  party unhappy); if a crime calls for hammerstrikes and no
  justice restraint is available, it is downgraded to a beating
  (Bug:5172 — hammering needs a CHAIN, a cage cannot be used).
  Beatings are dangerous: punches to the head have a very high
  fatality rate (Bug:2907); a metal helm on the criminal helps.
  Visitors may flee before punishment is delivered.
- **Jails.** A dungeon zone (Zones menu, Dungeon) holding cages
  and/or chains (restraints). The Fortress guard tab shows the
  total cages + restraints in the dungeon against the number
  requested — approximately one tenth of the population. Chains:
  the prisoner can move in a 3×3×3 cube around the restraint
  (eat, drink, sleep, admire furniture); a tantruming prisoner
  can break the chain and attack. Cages: the prisoner cannot
  move and must be fed and watered by others. A restraint is a
  1-tile building built from a chain or rope (metal from a
  metalsmith's forge, cloth from a clothier's shop).
- **Mandates and demands.** Starting nobles (expedition leader)
  make none; mayor / baron / count / duke / monarch make 1 / 1 /
  2 / 3 / 5 at once. A production mandate gives 3–6 months to
  produce the goods; an export ban lasts about half a year. On
  expiry unfulfilled, the noble is unhappy and one or more
  dwarves are sentenced for the violation (the choice tends
  toward a dwarf with a relevant skill, but can be random); if
  nobody can be sentenced or punished, the noble is unhappy
  again. An export violation incriminates the HAULER who carried
  the banned good to the depot, not the trader — including goods
  traded BEFORE the ban was issued, if the caravan has not left.
  Buying the goods back before the caravan leaves avoids it.
  Only nobles with a preference for an item type issue mandates
  about it. A mandate survives its issuer being replaced
  (Bug:3047).
- **Exemptions.** Dead, insane, in a strange mood, a child or
  baby, non-humanoid, or a position holder with
  `[PUNISHMENT_EXEMPTION]` are exempt from the justice system.
- **The fortress guard.** The first squad in the military list,
  headed by the captain of the guard, otherwise a normal squad:
  equip, schedule, barracks-train like any other. Its members
  drag dwarves to jail and deliver beatings — unwielding any
  weapon first (no substantiated reports of weapon beatings
  since 0.34.11). Not creating a guard (or dissolving it)
  disables the justice system again.

## What the harness must observe

### JUSTICE_READBACK_SPEC (the probe the implementation track lands)

One Lua probe, `lua/probe_justice.lua`, in the pattern of
`probe_burrows.lua` / `mandates.lua`, returning a `justice`
section. What it reads (all verified live to EXIST on the
0.47.05-r8 scratch fort; contents were empty on the clean
base, so field-level read-back of a live crime/punishment is
UNVERIFIED — see below):

- `justice_active`: `df.global.ui.justice_active` (bool; the
  struct calls it `crimes_active`, df-structures
  `df.plotinfo.xml`). Live: `false` on the clean base, no
  sheriff appointed.
- `crimes`: `df.global.world.crimes.all` — a vector of `crime`
  structs. NOTE the container shape: `world.crimes` is a
  `crime_handlerst` with an `.all` vector (live: `.all` reads,
  length 0; `.order_load` does NOT exist in r8 — master
  df-structures has it, the live binary does not). Do NOT
  iterate `world.crimes` directly. Per crime, the struct
  fields per df-structures `df.crime.xml`: `id`, `mode`
  (crime_type — SEE THE ENUM WARNING BELOW), `punishment`
  (`punishmentst`: `hammerstrikes`, `prison_time` in months,
  `flags`: beating / exiled / death_sentence /
  no_prison_available), `criminal` / `accused` / `victim`
  (unit ids) with `*_hf` historical-figure compounds,
  `flags` (`crime_flag`: sentenced / discovered /
  needs_trial — "needs_trial" means the player chooses whom
  to convict), `incident_id`, `event_year` / `event_time`,
  `discovered_year` / `discovered_time`, `site`, `entity`,
  `item_id` (theft), `witnesses` (vector of
  `witness_reportst`: `incident_id`, `crime_id`, `type`
  (`witness_type`: SAW_ACTUAL_INCIDENT, FOUND_BODY,
  SAW_THAT_OBJECT_WAS_MISSING, SAW_DISTURBED_OBJECT,
  SOMEBODY_ADMIRED_OBJECT, CONFESSED,
  COCONSPIRATOR_IMPLICATED), `year` / `year_tick`,
  `witness_id`, `accused_id`, `reported_year` /
  `reported_year_tick`), `agreement_id`.
- `incidents`: `df.global.world.incidents.all` — a vector of
  `incident` structs, the case record behind a crime. Fields
  per `df.incident.xml`: `id`, `type` (`incident_type`: Death,
  Crime, Attack, Escalation, ...), `witnesses` (unit ids),
  `last_witness_year` / `last_witness_year_tick`, `victim` /
  `criminal` (unit ids) with `*_hf`, `*_race`, `*_caste`,
  `crime_id` (-1 when the incident is not a crime),
  `site`, `entity`, `event_year` / `event_time`, `flags`
  (`incident_flag`: announced_missing / discovered / stale),
  `death_cause`, `conflict_level`, `world_x` / `world_y` /
  `world_z`. VERIFIED LIVE on a real Death incident (see
  "What the live probe settled").
- `punishments`: `df.global.ui.punishments` — a vector of
  `punishment` structs (`lawactionst`, df-structures
  `df.law.xml`): `criminal`, `officer`, `beating`, `hammer_strikes`,
  `prison_counter`, `time_to_assign`, `chain` (building id of
  the restraint), `victims` (unit ids). Live: empty vector on
  the clean base. This is the ACTIVE sentences queue — the
  closest thing to "who is about to be punished, by whom,
  how, and where".
- `mandates`: the EXISTING `mandates.lua` probe
  (`events.collect_mandates`, slow cadence). NOTE the
  container shape, verified live: `world.mandates` is a PLAIN
  `vector<mandate*>` in r8 — `.all` does NOT exist
  ("Cannot read field vector<mandate*>.all") — so
  `mandates.lua`'s direct `ipairs(world.mandates)` is
  correct for 0.47.05 and must NOT be "fixed" to `.all`.
  Per-mandate fields per `df.mandate.xml`: `mode` (Export /
  Make / Guild), `item_type` / `item_subtype`, `mat_type` /
  `mat_index`, `amount_total` / `amount_remaining`,
  `timeout_counter` (counts once per 10 frames) /
  `timeout_limit`, `punishment` (`punishmentst`),
  `punish_multiple`, `flags`. The mandate's issuing noble is
  the `unit` (source) pointer. No live mandate has ever been
  read — the field names are struct-level, UNVERIFIED live.
- `officers`: the EXISTING `probe_nobles.lua` route, extended
  with the LAW_ENFORCEMENT and EXECUTIONS responsibilities.
  Live numeric values: LAW_ENFORCEMENT = 1, EXECUTIONS = 13
  (`df.entity_position_responsibility`). Positions on the
  clean base: SHERIFF id 6, CAPTAIN_OF_THE_GUARD id 7,
  HAMMERER id 20; `assignments_by_type` for both
  responsibilities is empty (length 0). The probe must report
  the officer's unit id + name when appointed, and VACANT
  otherwise — never a guess.
- `jail`: from the EXISTING `buildings` section, no new probe:
  Chain buildings (building type 27) and Cage buildings (28)
  with their centres, and Dungeon zones (see the dungeon
  problem below). The jail inventory is Chain/Cage counts,
  how many are occupied (a restraint building's assigned
  unit), and how many sit inside a dungeon zone — the
  game-visible count is cages + restraints IN the dungeon,
  against the ~population/10 request.
- `reports` (EXISTING section): crime witnessing arrives as
  announcements, resolved by `reports.lua` to
  `announcement_type` names. Live-verified values:
  CRIME_WITNESS_HANDOFF = 330, CRIME_WITNESS_STOLEN = 331,
  CRIME_WITNESS_ITEM_MOVED = 332,
  CRIME_WITNESS_ITEM_MISSING = 333; CITIZEN_TANTRUM = 181,
  POSSESSED_TANTRUM = 283; NEW_MANDATE = 273,
  MANDATE_ENDS = 261, NEW_WORK_MANDATE = 279. There is NO
  generic CRIME announcement type — murder / vandalism /
  disorderly conduct witnessing has no announcement kind of
  its own, so the reports section alone cannot catch those;
  the `crimes.all` / `incidents.all` diff is the reliable
  signal, and the announcement types above are the early
  warning for theft.

### The enum warning (do not design past this)

The live DFHack 0.47.05-r8 `df.crime_type` enum has exactly
five values: NONE = -1, Bribery = 0, BringIntoNetwork = 1,
Corruption = 2, Embezzlement = 3 (`_last_item` = 3, probed by
number -1..30). df-structures master lists NINETEEN values
(ProductionOrderViolation, ExportViolation,
JobOrderViolation, ConspiracyToSlowLabor, Murder,
DisorderlyBehavior, BuildingDestruction, Vandalism, Theft,
Robbery, BloodDrinking, Embezzlement, AttemptedMurder,
Kidnapping, AttemptedKidnapping, AttemptedTheft, Treason,
Espionage, Bribery). The r8 enum and master disagree — the
live binary's `crime.mode` numeric meaning for a fortress
crime (murder, vandalism, mandate violation) is UNVERIFIED.
The implementation track MUST dump `mode` as a raw number
on the first live crime and map it then; it must NOT ship a
mode-name table copied from master, and must NOT assume the
r8 4-value enum covers fortress crimes. The same caution
applies to any other master-only field: `crime_handlerst`
`.order_load` and `mandate_handlerst` do not exist in r8
(the mandates container is a plain vector), so master is a
hint, never the source of truth.

### What the harness must NOT assume it can read

- No `justice_case` struct type exists in r8 (probed: nil).
  The "case" is the incident + its linked crime.
- No crime fields on `unit` (probed: none); `unit.status`
  has only `mandate_timeout` matching the keywords. A
  dwarf's criminal status is read from `crimes.all` /
  `incidents.all` / `ui.punishments`, never from the unit.
- `df.new` cannot construct `crime`, `punishment`,
  `punishmentst`, `mandate`, `incident`, `witness_reportst`
  ("invalid option") — the implementation track cannot
  synthesise a crime or mandate for testing, and cannot
  write a punishment into `ui.punishments`. Crimes and
  mandates only ever arrive from the game.
- The fortress guard squad does not exist on the clean base
  (`ui.squads.list` is empty). Whether appointing a captain
  of the guard auto-creates the guard squad is UNVERIFIED.
- The justice screen's per-tab state (which case is
  selected, the Fortress guard tab's requested-restraint
  number) is UI state, not game state — the harness
  recomputes the request as ~population/10 (wiki) and says
  so; it never claims to have read the tab.

## What the module does

`src/dfagent_harness/justice.py` — pure logic over the
observe state (zero harness imports), in the pattern of
`moods.py` / `burrows.py`:

- `detect_new_crimes(prev_crimes, curr_crimes)` — new crime
  ids with mode (raw number + name only when the live-mapped
  table knows it), criminal / accused / victim unit ids,
  `needs_trial` flag, discovered date, witness count. Edge-
  triggered; a crime already present at the baseline fires
  nothing.
- `summarize_case(crime, incidents, citizens)` — one case in
  plain words: what happened (mode), who is accused, who was
  hurt, who reported it, whether it needs the player's
  conviction, and what punishment the struct already carries
  (hammerstrikes / prison months / flags). Unknown is `None`,
  never a guessed name or mode.
- `punishment_readiness(punishments, jail)` — for each active
  punishment: the officer, the sentence (beats /
  hammerstrikes / prison counter), the restraint building id
  when `chain` is set, and whether the sentence will
  downgrade (no jail -> beating; hammering with no free
  chain -> beating). A downgrade is SURFACED, never silently
  accepted.
- `jail_inventory(buildings, zones)` — Chain / Cage counts,
  occupied vs free restraints, how many sit inside a dungeon
  zone (once the dungeon route is proven — until then the
  "inside a dungeon" count is "unknown", never guessed),
  and the requested count (~population/10, labelled as the
  wiki rule, not a game read-back).
- `mandate_watch(mandates, ...)` — per mandate: what is
  wanted, amount remaining, time left from
  `timeout_counter` / `timeout_limit` (counter counts once
  per 10 frames — the conversion to game time is stated in
  the output, not hidden), and the punishment the mandate
  carries. An expiring unfulfilled mandate is a warning,
  never an auto-order: fulfilling it is the model's call
  (a work order for the goods, or buying back a banned
  export before the caravan leaves).
- `justice_snapshot_lines(state, *, limit=3)` — capped lines,
  exceptions only, 0 lines when there is no open case, no
  active punishment, and no expiring mandate.
- `justice_event(prev, curr, *, tick=None)` — a
  `{"kind": "crime", ...}` record on a new crime, a
  `{"kind": "punishment", ...}` record on a new active
  punishment, and a `{"kind": "mandate_expiring", ...}`
  record when a mandate crosses into its final stretch.
  The CRIME_WITNESS_* announcements feed the same event
  through the reports section as an early warning (theft
  only — said so).

## What actions it must offer the model

Deliberately small. Justice is mostly something the harness
OBSERVES and the player decides; the model's levers are the
fort's physical preparation, not the verdicts.

- NO appointment action. Sheriff / captain of the guard /
  hammerer appointment is UI-only (see "Findings"): the
  harness RECOMMENDS an appointment (naming the dwarf and
  the room cost, per MIGRANTS.md's appointment-suggestion
  shape) and a human confirms it on the nobles screen. The
  researched programmatic route (insert into
  `ent.positions.assignments` with the id from
  `next_assignment_id`, plus `position_vector_idx`,
  `histfig2`, and a `histfig_entity_link_positionst` on the
  histfig, read back via
  `dfhack.units.getNoblePositions(unit)`) is UNVERIFIED —
  it is a follow-up probe for a later track, not an action
  this track ships. The harness NEVER appoints a sheriff
  speculatively: appointing one activates punishments, and
  an unprepared fort (no jail) turns every sentence into a
  beating.
- NO convict action; interrogate action ADDED 2026-12-14
  (r2-16-remainder4, superseding the original design):
  `interrogate` drives the justice screen closed-loop and
  the captain posts InterrogateSubject — investigation is a
  model lever, conviction stays the player's. Justice
  activation likewise: appointment alone never flips
  justice_active; opening the status screen with an officer
  seated does, so `activate_justice` + planner rule 7 close
  that gap. Original text: NO convict / interrogate action.
  Conviction and interrogation are initiated on the justice
  screen (UI).
  The InterrogateSubject job (job_type 242) is game-internal
  — the harness observes it in the jobs list, never queues
  it. A case with `needs_trial` is a decision owed to the
  player, surfaced in attention with the accused, the
  witnesses, and the evidence; the harness never picks a
  convict.
- NO fortress-guard creation action. The guard is a military
  squad; creating squads is military-track work, and the
  guard's auto-creation on captain appointment is
  UNVERIFIED. The justice module reports the guard's
  presence/absence (from the squads list) and nothing more.
- `build_furniture` Chain / Cage — PROBE-FIRST, not
  presumed. `act_furniture.lua` is generic over
  `df.building_type` names and Chain (27) / Cage (28)
  resolve, so a Chain may build through the existing route
  once a chain/rope item exists (MakeChain job_type = 121,
  MakeCage = 120) — but no Chain/Cage is in FURNITURE_ITEMS
  and none has ever been built by the harness. The
  implementation track proves it live (chain item -> Chain
  building appears, construction job clears) before listing
  it as an action, and the catalog entry carries the
  material/labor cost (metal chain: forge + Metalcrafting;
  rope: clothier + Clothesmaking).
- Dungeon zone creation — PROBE-FIRST, not presumed. There
  is NO `dungeon` bit in `zone_flags` (live: exactly the 11
  existing kinds + active), and `df.civzone_type.Dungeon`
  does not resolve by name in r8 (by-number lookup resolves
  only to 68/ForgingWorkshop; master puts Dungeon at
  ordinal 96). The candidate route is constructing a Civzone
  and writing the raw integer 96 to its `type` field (the
  field accepts an integer), then verifying the game treats
  it as a dungeon — verified by the Fortress guard tab's
  restraint count moving, or by a guard jailing a criminal
  there. Until that probe lands, `create_zone` gains no
  `dungeon` kind and the planner cannot designate a dungeon.
  The implementation track's first job is that probe, not
  the zone action.
- The planner's justice response, once the above exist, is
  preparation only: build restraints toward the ~pop/10
  request BEFORE appointing a sheriff; keep a helm available
  for a criminal facing a beating (the Bug:2907 note rides
  in the attention text, not in a game action); fulfil or
  buy back around mandates. Nothing in the planner convicts,
  interrogates, appoints, or sentences.

## Planner rules (minimal, R2-16 scope)

1. New crime (edge-triggered event): P1 attention item with
   the `crime` briefing — what, who is accused, who was
   hurt, who reported it, whether it needs the player's
   conviction. No planner step executes a punishment.
2. Active punishment with a downgrade (no jail / no free
   chain): P1 attention item naming the downgrade and the
   missing piece (jail cells / a free chain). The planner
   may emit a `build_furniture` Chain step (once proven) or
   a dungeon-designation step (once proven) — never a
   beating step.
3. Mandate expiring unfulfilled: P2 attention item with the
   remaining amount and time left, and the punishment the
   mandate carries. The planner may emit a work order for
   the mandated goods (manager orders already exist) — it
   never auto-trades a banned good back; that is a decision
   owed to the model with the caravan-departure risk stated.
4. No sheriff / captain appointed AND (open cases exist OR
   a mandate is active): P3 attention item recommending the
   appointment, naming the dwarf (MIGRANTS.md's rule:
   combat skill + steadiness for sheriff; least-to-lose for
   hammerer) and the room cost. The harness never appoints.
5. Jail below the ~pop/10 request while justice is active:
   P2 attention item (build restraints first — a beating is
   what an unprepared fort gets). The request number is
   labelled as the wiki rule.
6. A case with `needs_trial`: decision owed to the PLAYER,
   not the model — the snapshot carries it as "awaiting
   player conviction", and no planner step touches it.

## What the snapshot / attention carry

- The `justice` observe section (FAST — three small vectors
  plus the existing mandates probe on its slow cadence).
- `justice_snapshot_lines(state, limit=3)` in the snapshot:
  one line per open case / active punishment / expiring
  mandate, capped at 3, exceptions only. No new snapshot
  section beyond the attention item + these lines (same
  pattern as R2-17's mood lines feeding attention).
- Attention items: `crime` (P1), `punishment_downgrade`
  (P1), `mandate_expiring` (P2), `no_sheriff` (P3),
  `jail_short` (P2). Each carries its briefing
  (`briefings.py`: `crime`, `punishment_downgrade`,
  `mandate_expiring`, `no_sheriff`, `jail_short` — new
  entries in the existing BRIEFINGS table).
- Events: `crime` (warning), `punishment` (warning),
  `mandate_expiring` (warning), plus the existing `mandate`
  event for a new mandate. Edge-triggered via the
  DiffDetector, same as moods/mandates.
- The diary / fortress-history writer gets one line per
  conviction and per completed punishment (the existing
  history shape; the implementation track wires it once
  the read-back exists).

## What the live probe settled (scratch fort, 2026-12-04)

Run on the region2 clean base (7 citizens at load, 14 after
a migrant wave), scratch DF RPC 5001, display :94
(Xvfb PID 27938, DF PID 27969), save
`region2-00125-04-01` in `scratch/r2-16-justice/df/`.
Probe scripts live in `scratch-tools/` in this worktree
(uncommitted, per the design-track rule).

1. **The containers.** `df.global.world.crimes` is a
   `crime_handlerst`; the list is `.all` (length 0 on the
   clean base). `.order_load` does NOT exist in r8 (master
   df-structures has it). `df.global.world.mandates` is a
   PLAIN vector in r8 — `.all` throws ("Cannot read field
   vector<mandate*>.all"), so the existing `mandates.lua`
   direct iteration is correct and must not be "fixed".
   `df.global.world.incidents.all` reads (length 0 at load,
   1 after a death). `df.global.ui.punishments` reads
   (length 0). `df.global.ui.justice_active` reads `false`.
2. **The officers.** LAW_ENFORCEMENT = 1, EXECUTIONS = 13
   (live numerics). SHERIFF position id 6, CAPTAIN_OF_THE_
   GUARD id 7, HAMMERER id 20; `assignments_by_type` for
   both responsibilities is empty. `df.global.ui.squads.list`
   is empty — no fortress guard squad exists yet.
3. **The enum that isn't.** `df.crime_type` by number
   -1..30 returns only NONE = -1, Bribery = 0,
   BringIntoNetwork = 1, Corruption = 2, Embezzlement = 3.
   The wiki's 19-value list is NOT what r8 exposes. Any
   mode-name table must be built live, from a real crime.
4. **The jobs.** `df.job_type` 0..300, justice matches:
   BeatCriminal = 27, GuardTaxCollector = 30, MakeCage =
   120, MakeChain = 121, ChainAnimal = 156,
   InterrogateSubject = 242. There is NO Jail / Punish /
   EscortPrisoner / ServeSentence job type in 0..300 —
   imprisonment is not a job the harness can queue.
5. **The buildings.** `df.building_type`: Chain = 27,
   Cage = 28, Civzone = 30. FURNITURE_ITEMS has no
   Chain/Cage. `act_furniture.lua` is generic over
   building_type names, so Chain/Cage may build through it
   — unproven.
6. **The dungeon that isn't a bit.** `zone_flags` on a
   freshly constructed Civzone has exactly the 11 known
   kind bits + active (probed by pairs) — no dungeon bit.
   `df.civzone_type` by number resolves Home = 0 through
   ForgingWorkshop = 68 and nothing beyond; `Dungeon`
   does not resolve by name. The type field takes an
   integer, so the raw-96 route is writable — whether the
   game honours it is unproven. (The probe zone, building
   id 8, was deconstructed after the read.)
7. **The incident that is.** A crundle died on the scratch
   fort (victim unit 5529, race CRUNDLE, dead, `death_cause`
   9, `event_time` 153038, world pos 39779/37311/10) and
   `incidents.all` grew 0 -> 1 with a full scalar dump:
   `type` 0 (Death), `crime_id` -1, `criminal` -1, `victim`
   5529, `victim_race` 412, `victim_caste` 1, `entity` -1,
   `site` 436, `event_year` 125, `conflict_level` -1,
   `activity_id` -1. The incident read-back works; a Crime
   incident (type 1) with a linked `crime_id` is the shape
   a witnessed crime will take — not yet observed.
8. **The announcements that are.** `df.announcement_type`
   0..400, justice matches: CITIZEN_TANTRUM = 181,
   POSSESSED_TANTRUM = 283, MANDATE_ENDS = 261,
   NEW_MANDATE = 273, NEW_WORK_MANDATE = 279,
   CRIME_WITNESS_HANDOFF = 330, CRIME_WITNESS_STOLEN = 331,
   CRIME_WITNESS_ITEM_MOVED = 332,
   CRIME_WITNESS_ITEM_MISSING = 333. No generic CRIME type.
9. **The tantrums that made no crime.** Two forced
   breakdowns, ~17 minutes unpaused at ~7 FPS:
   Ral Dalzatolin (5413), stress set to 500000 — "throwing
   a tantrum!" then "gone stark raving mad!" (insanity, not
   a crime); Zulban Rithgemesh (5411), stress 200000 +
   `soldier_mood` forced to Tantrum (2) — the dwarf ended up
   Oblivious ("stumbling around obliviously!"), not Tantrum
   (whether the game overwrote the write or cycled past it
   was not established — the write alone does not hold a
   tantrum). A second tantrum was also observed
   (Logem Uzolnul, expedition leader, "throwing a
   tantrum!"). `crimes.all` stayed 0, `punishments` stayed
   0, `justice_active` stayed false through all of it.
   Forcing stress produces breakdowns; it does not reliably
   produce a RECORDED crime on a sheriff-less fort. Also
   observed: after going insane, Ral no longer reads as a
   citizen (`dfhack.units.isCitizen` false) — the unit
   lists, not the justice module, own that distinction.
10. **The struct that won't construct.** `df.new` fails
    for `crime`, `punishment`, `punishmentst`, `mandate`,
    `incident`, `witness_reportst`, `crime_handlerst`,
    `mandate_handlerst` ("invalid option"). The
    implementation track cannot synthesise justice state
    for tests; live crimes are the only fixtures, and the
    module's tests use hand-built dicts in the observed
    shapes.
11. **The vectors that throw.** DFHack vectors throw on
    out-of-bounds `[0]` instead of returning nil (the first
    watch run died on `crimes.all[0]` of an empty vector
    and lost a whole 10-minute poll series). Any probe or
    module reading `all[0]` / `punishments[0]` must guard
    with the length first. (Also: `#vec` does NOT work on
    these userdata vectors — count with `ipairs`.)

## Still open (not this track — the implementation track inherits these)

- **CRIME_READBACK_SPEC**: the first live `crime` struct
  dump (mode raw number mapped to a name, `punishment`
  compound, `witnesses` vector, `flags` bits) and the
  first live `punishment` (`lawactionst`) dump. Both need a
  real crime + a real sentence on a scratch fort with a
  sheriff appointed (UI) and a jail built. Until then the
  probe's per-crime field reads are struct-level (from
  df-structures master) and the doc's mode table is empty.
- **MANDATE_READBACK_SPEC**: the first live `mandate`
  struct dump (mode, item, amounts, timeout_counter/limit,
  punishment). Needs a mandate-issuing noble (mayor at 50
  population, or a baron) — a long chain on a scratch fort;
  the implementation track may need a scenario fort rather
  than the clean base.
- **DUNGEON_PROBE**: the raw-96 `type` write (or another
  route) proven to make a real dungeon — verified by the
  Fortress guard tab count or by a guard jailing a
  criminal there.
- **RESTRAINT_PROBE**: Chain/Cage through the furniture
  route (chain item -> Chain building, job clears).
- **SHERIFF_APPOINT_PROBE**: the researched programmatic
  appointment route (MIGRANTS.md) verified live, or
  confirmed impossible — either way the doc's "UI-only"
  line gets its proof.
- **GUARD_SQUAD_PROBE**: whether appointing a captain of
  the guard creates the fortress guard squad, and how the
  squad reads back (first squad in `ui.squads.list`).
- **PUNISHMENT_FLOW_PROBE**: a sentenced dwarf actually
  dragged to a chain / beaten / hammered, with the
  `ui.punishments` entry clearing and the downgrade rules
  observed (no jail -> beating; no chain -> beating).
- **INTERROGATION_PROBE**: a case with `needs_trial`,
  interrogation via the justice screen, and the report /
  Intelligence tab result — read-back only; the harness
  never initiates it.

## Wiring points (coordinator / implementation track)

1. **Probe** (`lua/probe_justice.lua`, `observe.py`):
   add a `justice` section (FAST — three small vectors),
   register it in SECTIONS / _SECTION_LUA / _LUA_PROVIDES,
   and land JUSTICE_READBACK_SPEC. The mandates half stays
   on the poller's slow cadence (`collect_mandates`).
2. **Module** (`justice.py`, `tests/test_justice.py`):
   pure logic, zero harness imports, malformed-input tests
   for the probe JSON (the AGENTS.md rule applies to the
   Lua consumer too). Fixtures are hand-built dicts in the
   observed shapes — no synthesised game structs exist.
3. **Events** (`events.DiffDetector`): `_diff_crimes` /
   `_diff_punishments` / `_diff_mandate_expiring`, edge-
   triggered, with the `crime` / `punishment` /
   `mandate_expiring` kinds; the reports section's
   CRIME_WITNESS_* announcements feed the crime event as
   an early warning. Baseline at fort load fires nothing.
4. **Attention** (`attention.build_attention`): the five
   items in "Planner rules", with their briefings.
   `justice_snapshot_lines(state, limit=3)` feeds the
   snapshot; no new snapshot section.
5. **Briefings** (`briefings.py`): `crime`,
   `punishment_downgrade`, `mandate_expiring`, `no_sheriff`,
   `jail_short` — same what/matters/options/cost shape as
   `strange_mood`.
6. **Planner** (`planner.decide`): rules 1–6 above. The
   restraint/dungeon steps are emitted only after their
   probes land; until then the planner surfaces the gap.
7. **Docs**: `ADVANCED_MECHANICS.md` gains §8 (justice),
   written as VERIFIED where this doc's live probe
   settled it and UNVERIFIED elsewhere — it does NOT copy
   the wiki's claims as verified. `docs/OBSERVE.md` gains
   the `justice` section. No README change (coordinator
   decides at the gate; the README is not a changelog).
8. **Catalog**: Chain / Cage rows in the furniture catalog
   ONLY after RESTRAINT_PROBE lands; a `dungeon` zone kind
   ONLY after DUNGEON_PROBE lands. Do not list what is not
   proven.

## Live-proof bar (R2-16 closes when all of these hold)

1. A crime is recorded on a scratch fort
   (`crimes.all` grows, incident type Crime with a linked
   `crime_id`, witnesses listed) and `detect_new_crimes`
   finds it with the right mode (raw number mapped live),
   criminal, victim, and `needs_trial` flag. NOT proven by
   this track — open (two forced breakdowns produced
   tantrums/insanity and 0 crimes).
2. A punishment is issued and served (or downgraded) with
   a sheriff appointed and a jail built: `ui.punishments`
   shows the entry, the officer acts (BeatCriminal job /
   dragging to a chain), the entry clears, and the
   downgrade rules are observed at least once. NOT proven
   — open.
3. A mandate is read live (mode, item, amounts, timeout)
   and its expiry path is observed (fulfilled vs violation
   sentence). NOT proven — open.
4. A dungeon zone is created through the harness route and
   the game counts its restraints (Fortress guard tab or a
   jailing). NOT proven — open (raw-96 route unwritten).
5. A Chain restraint is built through the harness route and
   reads back as a Chain building. NOT proven — open.
6. The `justice` section, events, attention items, and
   planner rules fire end to end on a scratch fort with a
   real crime, and the offline suite + ruff are green.
   NOT proven — open (no code yet).

## Assumptions (challenge them)

- The ~population/10 restraint request is the wiki's rule
  ("approximately one tenth the population"); the game's
  exact requested number is UI state the harness does not
  read, so the module labels it as the wiki rule.
- `punishment.prison_time` is in months (per
  df-structures' `prison_month` original name) and
  `mandate.timeout_counter` counts once per 10 frames (per
  the struct comment) — both struct-level, not live-timed.
- The crime `mode` numeric mapping will be built from the
  first live crime; until then the module carries mode as
  a raw number and names only what the live map knows.
- A tantrum does not by itself create a crime — the crime
  needs a criminal act (destruction / vandalism / assault)
  that is witnessed and reported. The two forced breakdowns
  support this (tantrums observed, 0 crimes) but do not
  prove the witness mechanism; the implementation track's
  crime probe must also establish whether an unwitnessed
  act is recorded at all.
- df-structures master is a hint, never the source of
  truth, for 0.47.05-r8: the live enum and container
  shapes already contradict it in three places
  (crime_type, crimes `.order_load`, mandates handler).

## Findings for the coordinator (not wiring, just facts)

- The mandates probe the harness already ships
  (`mandates.lua` + `collect_mandates` + the `mandate`
  event) is structurally correct for r8 — the container is
  a plain vector, and the "no live instance" caveat in its
  header still stands. R2-16 does not rewrite it; it adds
  the expiry watch on top.
- The nobles appointment story is unchanged: UI-only until
  the researched programmatic route is proven
  (MIGRANTS.md §11). Justice makes the appointment
  question load-bearing (no sheriff = no punishments, but
  also no backlog clearing), so the appointment probe
  should be pulled forward, not left as step-2 remainder.
- Stress is a poor crime-forcing tool: 500000 stress gives
  insanity, a forced `soldier_mood` does not hold a tantrum
  (the dwarf ended up Oblivious instead), and tantrums on a
  sheriff-less fort produced no recorded crime. The implementation track's crime
  probe needs a better forcing function — most plausibly a
  UI-appointed sheriff + a witnessed vandalism, or a
  scenario fort with a mandate-issuing noble — and should
  budget real unpaused time for it.
- Scratch stack for this track: Xvfb :94 (PID 27938), DF
  RPC 5001 (PID 27969), save `region2-00125-04-01` in
  `scratch/r2-16-justice/df/` (main checkout). Kill by PID
  only, never bare-pkill a display server. The fort is left
  PAUSED at tick 166378 with 14 citizens, one insane
  ex-citizen (Ral Dalzatolin), and one Death incident (a
  crundle) — a usable starting point for the implementation
  track's crime probe, not a clean base; restore from
  `saves-clean/` if a clean base is wanted.
