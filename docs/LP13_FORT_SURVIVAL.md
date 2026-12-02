# LP-13 Fort Survival

Design-complete; **NOT proven live**. Every `UNVERIFIED` mark below
carries its live-verification bar. Nothing in this doc is verified
until the coordinator runs it against the real fort (AGENTS.md:
a unit test alone is not verification, and this track ran offline
only — no daemon, no live tests, no RPC calls, no game).

## 0. The live fort (the spec — do not re-probe)

Fort Erushtathtat, 127-12-23, verified by the coordinator
2026-11-29 ~14:12-14:30 UTC:

| Fact | Value |
| --- | --- |
| Citizens | 7: Mestthos (manager, stress 14723), Kogan (expedition leader, 30421), Catten (planter, 68778), Logem (planter, 13627), Olon (child, 36965), Atîs (baby), Kikrost (baby, new birth). 4 working adults. Kogan + Catten depressed/melancholy, Olon stumbling obliviously |
| Drink | 30u, falling 0.3/day → 92 days left |
| Food | 26u, falling 2.3/day → **11.2 days left. Food is the binding constraint** |
| Wood / stone | 85u / **0u** |
| Brewable plants / empty barrels | 26 / 37 |
| Buildings | Carpenters #7, Still #8, Still #20, Bed x8, FarmPlot x3 (#9 BILBERRY surface, #17 PLUMP HELMET underground, #19 BILBERRY surface), Stockpile x1. **No kitchen, no mason's workshop** |
| Jobs queued | 0 |
| Ghost | Lòr Mebzuthkin, Ghostly Carpenter, following Logem (game report @367203) — died unmemorialized |

Root chain (proven live from game reports): the year-126
starvation crisis left chronic stress (17k–99k) → depression /
berserk / madness → dwarf-on-dwarf killing (Mestthos killed
berserk Sazir with a copper battle axe @374977–374983) → more
stress. 5 citizens died in year 127; the fort fell 11 → 6 (now 7
with the birth).

The planner's last ~12 ticks are ALL `log` distress decisions
(journal.db decisions table, ticks 354106–396113), zero
production decisions.

## 1. Root causes — and two corrections to the brief

### A. Distress-log crowding (planner.py:771–781)

`_distressed` emits a priority-1 `log` decision, always ok=1,
never backs off. At the live levels `decide()` returns NOTHING
else actionable: drink 30 > drink_warn max(20, 7) = 20; food 26 >
food_warn max(15, 7) = 15; the labor rule needs drink/food <=
CRITICAL (5); the kitchen build needs stone >= 1 (stone = 0);
beds 8 >= citizens 7; farms at target; the dig site is exhausted
so `daemon._derive_dig_site` returns None.

**Correction 1 — the mechanism is subtler than "the log eats the
2 slots".** `Planner.execute` (planner.py:1386) logs a `log`
decision and `continue`s WITHOUT incrementing `executed` — a log
does not consume one of the 2 actions/tick (planner.py:1364,
daemon.py:134 `planner_max_actions: int = 2`). The tick is not
crowded out of a slot; it is *empty of anything else to do*.
So the fix is two-part and both parts are needed: rate-limit the
log (so the journal stops filling with identical distress rows)
AND give `decide()` trend-driven production decisions (so the
tick has work again). Either part alone leaves the fort dying
quietly or loudly.

**Fix (implemented in `survival.py`):**
`should_log_distress(distressed, last_signature, last_tick, tick)`
fires only when the distressed SET changes (signature = sorted
(unit id, kinds) pairs, malformed entries skipped) or at least
one in-game day (1200 ticks, `store.TICKS_PER_DAY`) has passed
since the last log. The `Planner` holds `last_signature` /
`last_tick` (stateful part, stays in `Planner`); the gate is
pure. `distress_signature` is the change detector. Moving the
distress record out of the action path entirely is the follow-up:
the Store's snapshot already carries distressed citizens in its
Units exception list, so once the gate lands the `log` decision
can be deleted rather than gated — but deleting it before the
trend rules land would leave distress invisible in the journal,
so gate first, delete second (see docs/integrations/INTEGRATION.md merge order).

### B. Trend-blind thresholds (planner.py:66–69)

`DRINK_WARN 20, DRINK_CRITICAL 5, FOOD_WARN 15, FOOD_CRITICAL 5`
— the drink/food rules fire on LEVELS only. Food 26 falling
2.3/day = 11 days left triggers nothing.

**Correction 2 — the trend data already exists; the planner just
cannot see it.** The Store computes `burn_rate` /
`days_remaining` over a 7-day window (`store.py:451,482`,
`TREND_WINDOW_DAYS = 7`), sampled once per in-game day by
`assembler.sample_daily` (`assembler.py:1215`, called from
`daemon._record_snapshot`, `daemon.py:1442`), and the assembler's
Stocks section already prints "food is falling 2.3/day, 11.2 days
left" (`assembler.py:281`). What is missing is plumbing, not
measurement: `decide()`'s state carries no trend fields
(`_summary`, planner.py:170–202, has levels only) and
`build_attention()` receives no store/trends
(`attention.py:323`, called from `assembler._attention`,
`assembler.py:207`). No new measurement is needed.

**Fix (implemented in `survival.py`):**
`parse_trends` validates an untrusted trends dict
(`{metric: {level, burn_rate, days_left}}`, `days_left` may be
None) into sanitised data — malformed metrics are dropped, never
raised over. `trend_survival_actions(summary, trends, context)`
returns trend-driven decisions: food/drink days-left <= 20 (warn)
→ gather (P2) or cook/brew top-up (P2/P3); <= 7 (critical) → cook
/ brew / gather at P1. At most one decision per stock per tick
(the planner's one-corrective-per-domain rule). When a stock's
trend is missing (`days_left` None: not falling, or fewer than
two samples in the window), that stock's trend rule ABSTAINS —
unknown is never read as safe or critical, and the existing level
rules still run. The labor rule (§1b, planner.py:587) needs the
same treatment at wiring time: extend its critical condition with
"food/drink days-left <= 7" so hands get enabled before the level
hits 5 (see docs/integrations/INTEGRATION.md — a one-line condition change, no new
module function). The kitchen build (§4, planner.py:812) needs no
change once stone exists: it fires on stone >= 1, and the deep
dig (§C) supplies the stone.

Thresholds: warn 20 days, critical 7 days. 20 days is the lead
time a starving fort needs — gather (immediate) + cook (needs a
kitchen: stone, then build, then a cook job) + farm (a 3x3 plot
yields ~8 plants per ~25-day cycle) cannot all happen inside a
week. The live fort at 11.2 days is already inside the warn band
and 4 days from critical.

### C. Kitchen / stone chain (planner.py:812–819)

The kitchen build needs stone >= 1; stone is 0; the z174 soil
room is dug and the dig site is exhausted (LP-10 follow-up:
expansion / deeper-stone dig stage). No stone → no kitchen
(cooking, the food multiplier, unreachable), no mason's workshop
(no slabs, no stone crafts).

**Fix (implemented in `stone_dig.py`):** a deeper-stone dig
stage — the same three-stage dig one level down, on a ROOM-FLOOR
tile beside the stair (`deep_xy`, daemon-derived via
`deep_column_tile`: the nearest room tile whose class at the room
level is "floor"). CORRECTION 2026-11-29: the first version put
the deep down-stair on the stair column (sx, sy, 174); the gate
was fixed to accept a "passage" landing as standable, but the
designation itself refuses it — live decision 1034: "not all
tiles are a valid shape for DownStair" — and a live column probe
showed why: (95, 95, 174) reads "passage" (the up-stair landing)
while the room tiles (95, 96, 174) and (96, 96, 174) read
"floor". A down-stair is designated through a FLOOR, so the deep
column stands on a room-floor tile: `deep_stairs` (down-stair at
(dx, dy, 174)), `deep_upstairs` (up-stair at (dx, dy, 173) — a
down-stair does NOT open the tile below, LP-10), `deep_room`
(room at z173 via `digging.derive_room_box` off the (dx, dy, 174)
tile, same call as the z174 room). The room is soil, so stone
should be one level down; the embark has deep metal/flux.

**Design decision — stage advance is by TILE CLASS, like the
shallow machine (G4, 2026-12-02).** The first version advanced
by JOB COMPLETION — the stage's dig job had to be SEEN in the
snapshot jobs list and then leave it — on the theory that the
z174 landing tile already reads "passage" (it is the up-stair
landing), so its class cannot tell "down-stair designated" from
"down-stair dug". That theory was about the STAIR column, not
the deep column: at `deep_xy` the classes are unambiguous (an
undug room floor reads "floor", a dug down-stair reads
"passage"; the solid tile below reads "soil"/"stone", a dug
up-stair reads "passage"). And job observation deadlocks on a
fast fort: `dig_to_completion` spawns the job and waits for
completion INSIDE one daemon tick, so the job never appears in
any snapshot's jobs list — the stage never leaves
"deep_stairs" and the planner retries the already-dug tile
forever (S1, live 2026-12-02, decisions 150/152/158: the
down-stair at (92, 95, 54) dug ok=1, then the identical box
failed twice at the site check). The daemon now derives the
stage fresh every tick from one column read at `deep_xy`
(daemon._deep_advance): floor → "deep_stairs", passage above
solid → "deep_upstairs", passage above open → "deep_room",
deep room centre open → exhausted. `deep_dig_plan(dig_site,
deep_stage, deep_room, deep_room_centre_class)` is the pure
transition table; the daemon owns the state. `deep_room_box`
shifts a room box one level down (and validates a
daemon-supplied deep box). All three plans carry exactly the
`dig_to_completion` kwargs (box, mode, surface_z, entrance).
The reasons name the ACTUAL room level (room_z) — on S1 "the
z54 room", never the Udibendok-era "z174". The goal_key stays
`expansion:dig` for all three stages, so the existing backoff /
loop-detector identity covers the deep dig too.

### D. Memorial slab for Lòr

Pinned live (probed 2026-12-01, DFHack 0.47.05-r8, forward
`df.job_type` / `df.item_type` lookup — see `slab.py`):
`df.job_type.ConstructSlab` = 212, `df.job_type.EngraveSlab` =
213, `df.item_type.SLAB` = 86. The runtime-enums fixture said
209/210/87 — a stale snapshot whose job_types list compressed
the enum's gaps; its slab entries were realigned to the live
values on 2026-12-01 (nulls mark the gaps; fixture positions
run one above live values). Route (DF wiki: Slab;
STONEWORKING.md §3.1): one stone at the mason's workshop →
ConstructSlab → EngraveSlab at the SAME workshop (labor "Stone
engraving", enums `unit_labors` DETAIL, skill DETAILSTONE) →
build as a memorial (build menu b-f-l; pick the engraved slab by
material, search "memorial" or the creature's name). When a slab
commemorating the deceased is placed, "the ghost's spirit will
be calmed and disappear". A slab needs no body part, unlike a
coffin, so it works although the body is unrecoverable. Depends
on C (mason's needs a boulder).

**Fix (implemented in `slab.py`):** `next_slab_step(summary,
ghost_name, jobs, items_by_type, workshop_sites, engraved_slabs,
place_site)` returns the single next step, one at a time:
build mason → make slab → engrave slab → place memorial.
Each step is a plain decision dict for `decide()` to lift
verbatim. Two harness gaps it does NOT paper over:

- The specs live in `actions.JOB_SPECS` (from the module's
  `SLAB_JOB_SPECS`: plain job types 212/213,
  `reaction_name` None — same shape as `cook`, job_type 115 — NOT
  CustomReaction), and `FURNITURE_ITEMS` has a `"Slab"` entry.
  The placement step uses `build_furniture`
  kind `"Slab"` with a verified 1x1 site; whether that action can
  select the ENGRAVED slab for Lòr (rather than any blank slab)
  is UNVERIFIED — see mark D3.
- `items_by_type` SLAB cannot tell blank from engraved, so the
  place step gates on a caller-supplied `engraved_slabs` count
  that only the journal can supply (a completed EngraveSlab job).
  With it at 0 the place step never fires.

### E. Attention must surface trends + distress + ghost

The live snapshot attention says "nothing needs acting on"
(`assembler._attention_items`, `assembler.py:159`, returns that
string when the list is empty) while food has 11 days left, 3
citizens are past a distress line, and a ghost haunts the fort:
`build_attention` fires low-stock items only at level thresholds
(food <= 15, `attention.py:404`) and has no distress or ghost
item at all. The Units section DOES list distressed citizens as
exceptions (`assembler.py:363`), but exceptions are not
attention — the model reads attention first and the suggestion
derives from it.

**Fix (implemented in `survival.py`):**
`survival_attention_items(summary, trends, distressed, ghosts)`
returns attention-shaped items (`{priority, kind, text, unit_id,
pos, at_baseline, tick, briefing_kind}`): one trend item per
stock at days-left <= 20 (P2) / <= 7 (P1, "CRITICAL on trend …
even though the level is above the warn line"), one distress
item (P2, names capped at 3 + "and N more"), one ghost item per
ghost (P1, naming the memorial-slab route). Briefings reuse the
existing `low_drink` / `low_food` kinds; distress and ghost need
two new `BRIEFINGS` entries (see docs/integrations/INTEGRATION.md) — until then
their briefing is None and the item stands on its text, the same
degradation as `attention._briefing_for`.

### F. Hospital hookup (R2-11 — DESIGN ONLY)

R2-11 is UNMERGED (branch `track/r2-11-hospital`, commit
`e243794`; `hospital.py` is not on this branch). Do NOT merge it
and do NOT implement it here. The mapping is implemented as the
pure function `hospital_next_step(wounded, hospital)` in
`survival.py`, taking the shape `hospital.hospital_summary(state)`
returns on that branch (`{triage: {needs_hospital}, hospital:
{hospital_present}, staffing: {gaps}, supplies: {short}}`) and
returning the single next planner step, or None when there is
nothing wounded or the summary is absent/malformed (unknown is
never read as "no hospital needed"). Order: hospital zone first
(no zone, no treatment), then staffing gaps (no diagnostician, no
treatment), then supplies. A surgery proposal is NEVER auto-queued:
R2-11 marks it `requires_model_decision`, so it surfaces to the
model instead. The wounded list comes from
`wounded_citizens(citizen_list)`, which mirrors
`planner._wounded` (wound_count > 0, malformed entries skipped).
The live fort's wounded state is not in the coordinator's
verified facts — no wounded citizen is recorded — so the hookup
fires on nothing today; it exists so the planner rule is ready
the moment R2-11 merges and a dwarf is hurt.

## 2. Model presentation

Every new system states how its information reaches the model and
what it costs in tokens. The snapshot stays an index (counts,
exceptions, diffs only), never a dump.

| System | Route to the model | Cost |
| --- | --- | --- |
| Trend rules (B) | Planner decisions, not snapshot text: the decision's `reason` carries the numbers ("food 26u, 11.2 days left (warn <= 20) — gather now while there is still time"). The model sees it in the decision list / journal, exactly like today's level-rule reasons. No new snapshot section | 0 tokens when idle; ~30 tokens per fired decision's reason |
| Distress gate (A) | Fewer journal rows, not more: the distress `log` decision fires on change or once/day instead of every tick. The distressed citizens stay visible in the snapshot's Units exception list (`assembler.py:363`), which already exists | Negative: ~12 fewer identical log rows per day in the journal |
| Trend / distress / ghost attention (E) | Attention section, via `build_attention` (new items appended to its list, rendered by the existing `_attention_items`, max 8 items). The suggestion (`assembler.suggest`) scans attention in priority order, so a P1 trend/ghost item automatically becomes the suggested action when it tops the list | At most 3 new items, ~25–35 tokens each, ~120 tokens worst case per tick; trend items fire only while days-left <= 20, distress only while someone is distressed, ghost only while a ghost is known |
| Deep-stone dig (C) | Planner decision, same as the surface dig (`expansion:dig`, reason names the actual room level, e.g. "stone 0u and the z54 room is dug out — carry the stair column one level down"). No new snapshot section | ~30 tokens per fired decision's reason |
| Slab route (D) | Planner decision per stage (reason names the ghost and the step). The ghost attention item (E) names the route in one line. No new snapshot section | ~30 tokens per fired decision's reason; ~30 tokens for the ghost attention item |
| Hospital hookup (F) | Planner decision when R2-11 merges (zone / staffing / supplies). Until then, nothing reaches the model — by design | 0 tokens until merged |

What the model does NOT get: no per-tick trend table, no
per-dwarf stress dump (the distress item caps at 3 names), no
ghost history. The Stocks section already prints burn rates, so
the trend attention item is the only new numbers the model sees
— and only when they matter.

## 3. New modules (this track only — no shared files touched)

| Module | Contents |
| --- | --- |
| `src/dfagent_harness/survival.py` | `parse_trends`, `days_left`, `trend_tier`, `distress_signature`, `should_log_distress`, `trend_survival_actions`, `survival_attention_items`, `wounded_citizens`, `hospital_next_step`. Constants `FOOD/DRINK_DAYS_WARN 20`, `FOOD/DRINK_DAYS_CRITICAL 7`, `TICKS_PER_DAY 1200` |
| `src/dfagent_harness/stone_dig.py` | `is_open`, `deep_room_box`, `deep_dig_plan`, `DEEP_STAGES`, `OPEN_CLASSES` |
| `src/dfagent_harness/slab.py` | `parse_ghost_announcement`, `find_ghosts`, `count_jobs`, `next_slab_step`, `SLAB_JOB_SPECS`, pinned job/item indices 212/213/86 |
| `tests/test_lp13_survival.py`, `tests/test_lp13_stone_dig.py`, `tests/test_lp13_slab.py` | 51 tests, 65 subtests (incl. malformed-input tables for `parse_trends`, `days_left`, `deep_dig_plan`, `parse_ghost_announcement`, `find_ghosts`, `next_slab_step`) |

## 4. UNVERIFIED marks (each with its live-verification bar)

- **UNVERIFIED-1 — distress log stops crowding.** Bar: on the
  live fort with citizens distressed, run the daemon for >= 2
  in-game days and show the journal holds at most 2 distress
  `log` decisions per day (one on set change, one daily repeat)
  AND at least one production decision (`brew` / `gather` /
  `cook` / `dig`) per tick while food is trending down. Offline
  proof so far: gate unit tests only.
- **UNVERIFIED-2 — trend-driven gather/cook fires with food >
  15.** Bar: on the live fort (or a save with food > 15 and
  days-left <= 20), a planner tick emits `food:gather:trend` (or
  `food:cook:trend` with a kitchen) with the reason naming the
  days-left figure, and the gather designation / cook job appears
  in the jobs list. Offline proof so far: `trend_survival_actions`
  returns the decision for the live-fort fixture.
- **UNVERIFIED-3 — stone is dug at z173.** Bar: the deep dig
  runs end to end on the live fort (down-stair at z174, up-stair
  at z173, room at z173, each verified by tile-class change via
  `digging.verify_dig`) and `stone_units` goes from 0 to >= 1.
  Offline proof so far: stage-machine unit tests only. Note the
  job-completion staging ( §1C) is itself unverified — if the
  daemon cannot observe the deep down-stair job leaving the jobs
  list, the stage machine stalls at `deep_stairs` and the bar
  fails there.
- **UNVERIFIED-4 — a kitchen is built and a cook job completes.**
  Bar: after UNVERIFIED-3, the planner builds a kitchen from the
  dug stone (existing §4 rule, stone >= 1) and a `cook` job is
  queued and leaves the jobs list (worked), with food rising or
  the burn rate falling in the next trend sample. Offline proof
  so far: none — no new code; the existing rule is exercised only
  by the stone arriving.
- **UNVERIFIED-5 — a slab is made and placed for Lòr and the
  ghost leaves.** Bar: mason's built → `make_slab` queued and
  worked (SLAB item in stock) → `engrave_slab` queued and worked
  → memorial placed → the game report "Lòr Mebzuthkin, Ghostly
  Carpenter has been put to rest." appears AND Lòr no longer
  appears in the units lists. Offline proof so far: route unit
  tests only; the `JOB_SPECS` / `FURNITURE_ITEMS` additions and
  the engraved-slab selection are unproven (see D3 below).
- **UNVERIFIED-6 — attention names food days-left + distress +
  ghost.** Bar: a live snapshot's Attention section contains a
  food trend line ("11.2 days" or the live figure), a distress
  line naming a citizen, and a ghost line naming Lòr — while the
  snapshot's token count stays within budget (no new section, <=
  3 new items). Offline proof so far: `survival_attention_items`
  unit tests only.
- **UNVERIFIED-D1 — ghost detection via observe state — CLOSED
  AS IMPOSSIBLE, 2026-11-29 (live probe).** The observe state
  cannot see the ghost, and no Lua change fixes it: the four
  journal-confirmed ghosts are in `visitors` with their LIVING
  professions (profession enum CARPENTER / JEWELER / FISH_CLEANER
  / BOWYER, display "Carpenter" etc. — the D1 `profession` field
  IS emitted now, it just never carries "Ghostly "), and
  flags1/flags2 carry no ghost (or dead) field at all in 0.47.05
  DFHack. The "Ghostly " prefix exists only in announcement
  text. So `find_ghosts` returns [] live by construction, and
  the detection path is D2 (reports / journal), not D1. The
  route keys on the announcement / the journal seed, never on [].
- **VG-14 SUPERSEDES D1 (offline, 2026-11-30; live proof owed).**
  D1's "no Lua change fixes it" is refuted: DFHack 0.47.05-r8
  ships `dfhack.units.isGhost` ("The unit is a ghost"; Lua API
  doc + symbol in the vendored build), and the VG-14 collect
  partitions ghosts into their own `units.ghosts` list with it,
  so `find_ghosts` reads the structural list first. The
  profession-prefix route stays impossible (D1's probe stands
  for that route). Live bar: on the restored fort the collect
  reports living 1 + ghosts 20 named.
- **UNVERIFIED-D2 — ghost detection via reports.** Bar: a live
  game report carrying "has risen and is haunting" is visible
  through `reports.lua` / the events poller, and
  `parse_ghost_announcement` returns the name from that live
  text. PROVEN LIVE 2026-11-29 in the journal: 3 rise
  announcements (Litast, Olon, Zulban) and 7 "is following"
  reports for Lòr — the follow shape is the only journal
  evidence for Lòr, so the parser matches both shapes. The
  daemon seeds its ghost names from the journal at start
  (`ghosts_seeded`) and re-parses recent reports each tick.
- **UNVERIFIED-D3 — placing the ENGRAVED slab for Lòr.**
  `build_furniture` kind `"Slab"` (after adding it to
  `FURNITURE_ITEMS`) places A slab — whether the harness can
  select the engraved slab naming Lòr rather than a blank slab
  is unknown (vanilla: build menu b-f-l, search "memorial" / the
  name; the harness's `act_furniture.lua` path has no such
  selection). Bar: live, the placed memorial building is the one
  engraved for Lòr (read back its engraving / name), not a blank
  slab. If the furniture path cannot select, the placement needs
  a new action (constructBuilding with the engraved item id) and
  this mark stays open.
- **UNVERIFIED-F1 — hospital hookup.** Bar: after R2-11 merges,
  a live wounded dwarf produces a `needs:hospital:zone` (or
  staffing / supplies) planner decision from
  `hospital_next_step`, and the R2-11 triage numbers in its
  reason match the live unit's wounds. No live proof is possible
  on this branch — `hospital.py` is not here.
