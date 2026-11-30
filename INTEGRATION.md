# INTEGRATION — LP-26 stress reduction: craft orders, cooked meals, slabs, temple + therapy-squad investigation

Track: `lp26-stress-reduction`, from `8ff9afb`. Offline-only track:
no daemon, no live tests, no RPC, no game touched. The coordinator
gates the commit alone, merges, and live-proves after merge.

## The problem

LP-26 (gap register): the fort fell a 13th time when Logem Uzolònul,
the sole citizen, went berserk from STRESS — not starvation — during
a resumed-loop proof. The breakdown sequence (gamelog, 2026-11-30
~12:10 UTC): ghost Dastot (Ghostly Brewer) batters Logem → tantrum
→ cancels Gather Plants → stumbling obliviously → cancels Gather
Plants → ghost Ás (Ghostly Miner) batters Logem → "Logem has gone
berserk!" → ghost keeps battering him. The 19 ghosts battering the
sole living dwarf are the proximate trigger. His hunger was ~24.5k
at the fall — nowhere near the 50,885 berserk line — while his
stress sat at level 100000, category 0 ("at breaking point").

Live needs read (tick 158427): PrayOrMeditate focus −140660 ×2 and
−28132 (no temple), CraftObject −70330 (no crafting), EatGoodMeal
−28132 (no cooked meals), BeWithFamily −12584 (UNFIXABLE, family
dead), MakeMerry/BeCreative/AcquireObject/BeExtravagant −13622 to
−14066 (no tavern/performances), Socialize −6292 (UNFIXABLE, sole
citizen). The DF wiki Stress page says recovery takes in-game YEARS
even under ideal conditions (long-term stress decreases ≤43,564/year)
— so the goal is NOT to cure the stress outright. It is to prevent
the BREAKDOWN: keep short-term stress from spiking (satisfy needs
regularly) and remove the ghost trigger. Evidence small reliefs
help: drinking/sleeping/eating each shaved a few points
(100000→99989→99983→99980) when they happened.

## What changed

### (a) Craft orders — DONE (wired, offline-verified)

New pure module `src/dfagent_harness/stress_relief.py`
(`craft_step`, `cook_step`, `worst_need_focus`) + planner rules
1f/1g in `decide()` (priority 4, domain `needs`, after rule 1e,
gated on the last dwarf not being insane).

- Trigger: a citizen's CraftObject focus ≤ −20000 ("deeply unmet":
  focus below zero is unmet; −20000 is twice the stress big move
  of 10000; both live values clear it, −70330 / −28132).
- One step at a time: build a craftsdwarf's workshop → enable
  STONE_CRAFT on the neediest dwarf lacking it → queue one stone
  craft (`make_craft`, plain job MakeCrafts). Guards: a queued
  MakeCrafts suppresses the queue step; the queue gates on
  stone ≥ 1; the build gates on stone ≥ 1 or wood ≥ 1 and a free
  workshop site (first free site, same claim dance as the slab
  rule — the sort-then-dedup keeps a higher-priority still build
  at the same site, so survival still wins the site).
- New action wiring: `WORKSHOP_CATALOG["craftsdwarf"]` (subtype
  `Craftsdwarfs`, 3×3, BOULDER or WOOD — same shape as the still),
  `JOB_SPECS["make_craft"]` (job_type 83, reaction None, skill
  STONECRAFT), `JOB_MATERIALS["make_craft"]` (1 stone),
  `WORKSHOP_MATERIALS["craftsdwarf"]` (stone or wood),
  `suspended_job._JOB_LABOR` (MakeCrafts → STONE_CRAFT),
  `_TYPE_WORKSHOP` (MakeCrafts → Craftsdwarfs), `_JOB_MATERIALS`
  (MakeCrafts → 1 stone) — the drift tests in
  `test_suspended_job.py` now pin all three.
- Relief-labor exception (STRESS.md §2.5, new): STONE_CRAFT and
  COOK may be toggled onto a category-0 dwarf, because the labor
  IS the relief — with a sole citizen at category 0, the §2.1
  exclusion would make both rules dead code. Scoped to exactly
  these two labors, only when the matching need is deeply unmet,
  one toggle per tick. `rank_candidates`, the dig gate, and rules
  1b/1c are unchanged. **This is a policy call the coordinator
  confirms at merge**: it deliberately amends the STRESS.md §4
  live-proof bar ("no labor_toggle on Logem") for these two
  labors only. The risk is named in the code: a breaking dwarf
  given a relief labor may spend lucid time crafting instead of
  eating/drinking — mitigated by priority 4 (below survival),
  one job at a time, and rule 1e still suspending his job at
  hunger 30,000.

### (b) Cooked meals — DONE (wired, offline-verified)

- Same module, `cook_step`: enable COOK on the neediest dwarf
  lacking it → queue cook ×2 at the kitchen. Guards: a queued
  PrepareMeal suppresses the queue step; the queue gates on
  ≥ 2 distinct food stacks (the cook fail-fast floor). The
  kitchen is NOT built here — the production rule owns kitchen
  builds (stone-gated); with no kitchen the step stays silent.
  Goal key `food:cook` is shared with the survival cook rules
  (same action, same building, same cause on failure).
- `_summary` gains `food_stacks` (stocks.lua already emits it).

### (c) Slabs / memorial for the ghosts — DONE (specs added; planner rule already existed)

- The planner slab route (rule 4a, `slab.next_slab_step`) and the
  `task:make_slab` / `task:engrave_slab` postcondition checks
  already existed — what was missing was the ACTION-level specs
  (GLM T2f): `postcondition._JOB_SPECS` had no make_slab /
  engrave_slab, so `_check_queue_job` for either returned
  "unverifiable", and `_FURNITURE_KINDS` had no "Slab", so the
  memorial placement (`build_furniture` kind Slab) was also
  unverifiable. Both are added now.
- `_check_queue_job` now matches PLAIN jobs (cook, make_slab,
  engrave_slab, make_craft) by the live job-type NAME from the
  jobs list, not by the fixture-derived number — the number
  drifts (PrepareMeal fixture 114 vs live 115; PullLever fixture
  147 vs live 149), while jobs.lua emits the live name. A queue
  that lands under the wrong number FAILS instead of passing:
  the name is the drift detector (test: a job with job_type 83
  but name MintCoins fails the make_craft check). Reaction jobs
  keep numeric+reaction matching. `_PLAIN_JOB_TYPE_NAMES` gains
  209 ConstructSlab, 210 EngraveSlab, 83 MakeCrafts, so manager
  orders for slabs also name the right type.
- No change to the slab rule itself: it already walks build
  mason → make slab → engrave → place, one step at a time, from
  the ghost name (daemon cache or `units.ghosts`). The live
  blockers are unchanged and NOT papered over: stone 0 gates the
  mason build and the slab (same stone the dig would produce,
  and the dig is held by the stress protocol while no miner is
  category ≥ 2), and the place step gates on a journal-counted
  engraved slab + a verified site.

### (d) Temple — SUB-GAP (investigated, no route exists)

- PrayOrMeditate is the biggest deficit (−140660 ×2) and a temple
  is the only thing that satisfies it. Investigated:
  - The DF wiki Zone page: a meeting-area zone "can be made into
    a tavern, temple, library, guildhall or hospital" — in
    0.47.05 a temple is a LOCATION created from a meeting-area
    zone via the locations menu, not a room designated from
    furniture and not a zone kind of its own (placement.py:152
    is consistent: zone kinds temple/barracks do not exist).
  - The harness CAN create the footprint: `create_zone`
    `meeting_area` exists. A bare meeting area does NOT satisfy
    PrayOrMeditate — only a dedicated temple does — so no rule
    was added that would pretend otherwise.
  - No DFHack 0.47.05-r8 script creates a location (searched
    `third_party/df_47_05/hack/scripts/` + docs: no temple /
    location creation script; `list-agreements` only reads
    petitions). The struct IS exposed (`df.abstract_building_templest`
    in `symbols.xml`, referenced by `gui/petitions.lua`), but the
    zone→location link + deity dedication + value computation are
    unverified game internals. Hand-building one in Lua is the
    same class of risk as the missing-BUILDING_HOLDER crash
    (a malformed struct the game touches every tick).
  - No UI-keystroke route either: game actions go through the
    harness API only (AGENTS.md), and the locations menu flow is
    a multi-screen UI interaction, not quarantined pre-game setup.
- Sub-gap recorded in docs/PLANNER.md ("does not do" table) with
  the evidence above. The live-proof bar for closing it: a
  DFHack or harness route that creates a temple location from a
  meeting-area zone and a live read showing a citizen praying /
  the PrayOrMeditate focus rising.

### (e) Therapy Squad — SUB-GAP (investigated, not feasible with current harness)

- The DF wiki Stress page confirms the mechanism: a squad
  scheduled to train all year with NO barracks assigned — "when
  a dwarf is scheduled to train, but has nowhere to train, they
  will actively seek to satisfy any needs" (tavern / library /
  temple / guildhall). In the wiki's testing it was the fastest
  turnaround (positive stress scores 10% → ~5%, only 1 dwarf
  ever reaching unhappy).
- Investigated `military.py`: it has NO squad creation, NO
  scheduling, NO barracks — only `rank_recruits` (pure ranking),
  `size_squad`, uniform checks, and proposal-only orders
  (`station_order` is explicitly "proposal only; the order write
  path is unverified"). Squad creation/scheduling is the `m`
  military screen (UI-only, like the rest of military). The
  structs exist (`df.squadst`, `df.squad_schedulest`,
  `df.squad_order_trainst` in `symbols.xml`), but no DFHack
  0.47.05-r8 script creates a squad or writes a schedule, and
  hand-building a squad + schedule + assignment in Lua is
  unverified struct manipulation of the same class as (d).
- Further blocker for THIS fort: `size_squad` fields at most one
  squad of 5 under 10 citizens and only after a forge + starter
  equipment exist — a 1-dwarf therapy squad is outside its model
  entirely, and Logem is the fort's only specialist (rank_recruits
  blocks drafting the only holder of a critical labor unless
  under attack).
- Sub-gap recorded in docs/PLANNER.md ("does not do" table).
  Design sketch for whoever closes it: create squad (UI or a
  verified DFHack route) → assign the stressed dwarf (use
  `rank_recruits`, but the therapy use inverts its block: the
  stressed dwarf IS the recruit) → set schedule to Train year-round
  → assign NO barracks → verify live that the dwarf seeks needs
  instead of idling (the wiki's claim is the bar, not the schedule
  existing). Do NOT implement the struct-manipulation version
  offline and call it done.

## What could NOT be verified offline

- Whether a bare MakeCrafts job is claimable. A bare job carries
  no material; "Make rock crafts" vs "Make wood crafts" are
  material-specific UI entries sharing job_type MakeCrafts (DF
  wiki: Stone crafter / Finished goods tables). The cook
  precedent does NOT transfer: PrepareMeal self-selects
  ingredients (meals completed live from bare jobs), while a
  craft names its material in the UI. If the queued craft sits
  unclaimed / cancels, the follow-up is explicit material
  job_items in `act_job.lua` (a new Lua param), and the planner
  gate stays stone-only until then. This is the #1 live-proof
  check for (a).
- The MakeCrafts job_type number (83) is fixture-derived and may
  drift live (PrepareMeal 114→115, PullLever 147→149). The
  postcondition now matches by name, so a drifted queue fails
  loudly with the wrong job name in the reason — but the ACTION
  still queues by number, so a drift means the wrong job is
  queued (and caught), not the right one. If live shows a
  different number, JOB_SPECS + the test maps take the live
  value, same as the PullLever precedent (VG-19).
- The live fort's stone is 0 and the dig is held by the stress
  protocol: on the CURRENT fort state, the craft queue step and
  the whole slab chain are blocked on stone. The workshop build
  (wood) and the labor toggles can still fire. Stone arrives
  only via a dig, which needs a miner at category ≥ 2 — i.e.
  via stress recovery or migrants, the same circle STRESS.md §0
  names. This track does not break that circle; it adds the
  relief that can run while it holds.
- The wiki's own caveat, recorded honestly: its Stress-page
  testing lists "being unable to craft an item" and "not having
  decent meals" under "Things that didn't matter" for LONG-term
  memory. The relief targets short-term focus (the live
  drinking/sleeping/eating shaves), not a cure. If live-proof
  shows no focus movement after crafts/meals complete, the
  rules are still correct to keep (they satisfy the needs the
  game tracks) but the LP-26 proof bar must be met by survival
  + ghost rest, not by them.

## Files changed

| File | Change |
|---|---|
| `src/dfagent_harness/stress_relief.py` | NEW pure module: `worst_need_focus`, `craft_step`, `cook_step`, thresholds/labors/job constants, relief-labor exception documented |
| `src/dfagent_harness/planner.py` | `_summary` gains `food_stacks`; rules 1f/1g after 1e (priority 4, domain `needs`, gated on last dwarf not insane; build site re-pinned like rule 4a) |
| `src/dfagent_harness/actions.py` | `WORKSHOP_CATALOG["craftsdwarf"]` (Craftsdwarfs, stone or wood); `JOB_SPECS["make_craft"]` (83, None, STONECRAFT) with drift warning |
| `src/dfagent_harness/materials.py` | `JOB_MATERIALS["make_craft"]` (1 stone); `WORKSHOP_MATERIALS["craftsdwarf"]` (stone or wood) |
| `src/dfagent_harness/suspended_job.py` | `_JOB_LABOR` MakeCrafts → STONE_CRAFT; `_TYPE_WORKSHOP` MakeCrafts → Craftsdwarfs; `_JOB_MATERIALS` MakeCrafts → 1 stone (drift-test grounding) |
| `src/dfagent_harness/postcondition.py` | `_JOB_SPECS` + make_slab/engrave_slab/make_craft; `_PLAIN_JOB_TYPE_NAMES` + 209/210/83; `_FURNITURE_KINDS` + Slab; `_check_queue_job` matches plain jobs by NAME (drift detector) |
| `src/dfagent_harness/catalog.py` | `build_workshop` kinds + Craftsdwarf materials sentence |
| `docs/PLANNER.md` | Rules 1f/1g section; priority table row; "does not do" updates (temple sub-gap with evidence, therapy-squad sub-gap) |
| `docs/ACTIONS.md` | `build_workshop` craftsdwarf kind; new `queue_job` section (plain-job name matching, slab specs, make_craft UNVERIFIED claim) |
| `docs/STRESS.md` | §2.5 relief-labor exception; §4 bar item 2 amended for relief labors |
| `tests/test_lp26_stress_relief.py` | NEW: 24 tests (pinned enums, worst-focus incl. malformed table, craft/cook step tables, threshold, no-spam, malformed summaries) |
| `tests/test_planner.py` | `DecideStressReliefTests`: 7 decide-level tests (live Logem shape through `decide()`) |
| `tests/test_postcondition.py` | `TestQueueJob`: +6 (slab/craft by name, drift-detector fail, cook by name at both numbers, manager-order naming); `TestBuildFurniture`: +1 (Slab placement) |
| `tests/test_suspended_job.py` | Grounding maps gain STONECRAFT → STONE_CRAFT and 83 → MakeCrafts |
| `INTEGRATION.md` | This file |

## Verification (offline, in this worktree)

Exact AGENTS.md invocation (the worktree has no `.venv` of its
own; the main repo's venv was used — the tests self-insert the
worktree's `src` on `sys.path`, so they test worktree code):

```
~/workspace/df-agent-harness/.venv/bin/python -m pytest tests/ -q \
  --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

- Baseline (before changes, same invocation): **3026 passed, 2
  skipped, 13 deselected, 455 subtests passed**.
- After changes: **3064 passed, 2 skipped, 13 deselected, 476
  subtests passed** (baseline 3026 → +38 tests, +21 subtests:
  24 stress-relief unit tests, 7 decide-level relief tests,
  7 postcondition queue-job tests + 1 furniture test; the
  suspended-job grounding tests pass on the updated maps).
- `ruff check src tests scripts`: **clean** (`All checks passed!`).

### New tests (counted in the after-change total)

- `test_lp26_stress_relief.py`: 24 tests (pinned enums incl.
  MakeCrafts 83 / STONE_CRAFT / Craftsdwarfs; worst-focus live
  shape + deepest-across-citizens + malformed-input table;
  craft build from wood, no-build without material/site,
  relief-labor toggle on the breaking dwarf, queue, no-spam
  while queued, no-queue without stone, silence below threshold,
  inclusive threshold, neediest-toggle selection, holder skips
  toggle; cook toggle, queue, silence without kitchen, no-spam,
  2-stack floor, silence below threshold; malformed summaries).
- `test_planner.py` `DecideStressReliefTests`: 7 tests (build
  from wood, STONE_CRAFT toggle on the breaking dwarf, craft
  queue, COOK toggle, meal queue, silence when needs not deep,
  silence when last dwarf insane).
- `test_postcondition.py`: +7 (6 queue-job: make_slab /
  engrave_slab / make_craft pass by name; wrong-name-with-right-number FAILS
  — the drift detector; cook passes by name at both 114 and
  115; manager order names ConstructSlab; + 1 furniture: Slab placement passes).
- `test_suspended_job.py` grounding: updated maps (STONECRAFT,
  83 → MakeCrafts); the two tests that failed on the first
  full-suite run (labor/materials agreement) pass after the
  `suspended_job.py` rows landed.

### Pre-push self-review gate (done, findings fixed)

Read the full diff as a critic before committing; findings, all
fixed in this commit:

1. The first full-suite run failed 2 tests
   (`TestTablesGrounded::test_labor_agrees_with_job_specs`,
   `test_materials_agree_with_job_materials`): the new
   `JOB_SPECS["make_craft"]` had no grounding rows in
   `suspended_job.py` and no entries in the test's own maps.
   Fixed: `_JOB_LABOR`, `_TYPE_WORKSHOP`, `_JOB_MATERIALS`
   rows + test map entries (STONECRAFT → STONE_CRAFT,
   83 → MakeCrafts). The drift tests did exactly their job —
   a new JOB_SPECS entry cannot land ungrounded.
2. `ruff` flagged an unused import (`CRAFT_LABOR` in
   `test_lp26_stress_relief.py`). Fixed: removed.
3. A test name overstated its case
   (`test_neediest_lacking_labor_wins` asserted the queue step
   while a holder existed). Fixed: split into a toggle-selection
   test (deepest neediest without the labor wins the toggle)
   and a holder-skips-toggle test.
4. A confused docstring parenthetical in `stress_relief.py`
   (NEED_FOCUS_DEEP: "two big moves (NEED_BIG_MOVE is 25 — no,
   the stress big move is 10000…)"). Fixed: plain statement
   (twice `dwarves.STRESS_BIG_MOVE` = 10000).
5. The decide-level meal test's goal-key filter missed
   `food:cook` (the relief meal shares the survival key), so the
   test asserted 0 == 1 against a rule that had actually fired.
   Fixed: the filter includes the shared key, with a comment.
   (Caught by the test run, not the review — recorded here
   because the filter shape is the kind of thing the review is
   for.)
6. The review caught a robustness gap its own change widened:
   `_count_jobs_named` (which the new name-matching branch now
   routes cook/slab/craft through) did not skip non-dict jobs
   entries — a malformed jobs list would raise AttributeError
   out of `verify()` instead of the ValueError the malformed
   contract promises. Fixed: the generator now guards with
   `isinstance(j, dict)`, matching `_count_jobs`. (The lever
   checks already routed through it; the guard protects them
   too.)

No other findings: every function taking untrusted input
validates types (`worst_need_focus` malformed table,
`craft_step`/`cook_step` non-dict summaries read as None,
`_check_queue_job` bool-is-not-int via `_require_int`,
`_count_jobs_named` skips non-dict entries); error paths end
the right thing (no workshop/site/material/need → silent None,
never a raise out of `decide()`; unknown job → unverifiable,
never a pass); no duplicated blocks (one shared `_workshop` /
`_queued_jobs` / `_neediest_without_labor` in the new module,
one shared name-match branch in `_check_queue_job`); no stale
comments or docs (the "planner does NOT do" temple/tavern row
and the military row are updated to the LP-26 findings; the
historical `docs/integrations/INTEGRATION-VG29.md` and the gap
register are left alone — the coordinator owns the register);
every new public function has an offline test (the new module
is fully covered; `queue_job` name-matching is covered for all
four plain jobs).

Known review-noted limits (kept, not fixed — see "What could
NOT be verified offline"): the craft build takes the first free
workshop site, which can be sites[0] when no still exists — the
sort-then-dedup protects the higher-priority still build at the
same site (same shape as the slab rule, and the still wins the
dedup), so the worst case is a dropped craft build retried next
tick; `check_job` is AND over requirements, so a stone-OR-wood
craft row cannot be expressed in `JOB_MATERIALS` (stone-only
row + stone-only planner gate, documented).

## Live-proof bar (coordinator, after merge)

The LP-26 proof bar from the gap register: the fort survives a
long resumed-loop run (tens of thousands of ticks) with Logem at
breaking point without a stress berserk, or his stress
measurably drops. Per-piece bars:

1. **Craft workshop**: a `build_workshop` kind craftsdwarf
   decision fires, the workshop appears in the buildings list
   (subtype `Craftsdwarfs`); material read-back shows stone or
   wood consumed.
2. **Relief labor**: a `labor_toggle` STONE_CRAFT (and COOK, once
   a kitchen exists) fires on Logem while the matching need is
   deeply unmet, ok=1, read-back verified — and NO other
   labor_toggle on him fires in the same window (STRESS.md §4
   bar 2 as amended).
3. **Craft claimed (the critical check)**: a `queue_job`
   make_craft decision fires, the job appears in the jobs list
   with type name `MakeCrafts` (if the name reads anything else,
   STOP: the 83 index drifted — correct JOB_SPECS + the test
   maps to the live number, same as the PullLever precedent),
   a dwarf claims it, and a craft appears in stock. If the job
   sits unclaimed or cancels repeatedly, that is a DISCOVERY, not
   a pass — the follow-up is explicit material job_items in
   `act_job.lua`.
4. **Cooked meal**: a `queue_job` cook decision fires on the
   relief key, a PrepareMeal completes, a meal is eaten, and the
   EatGoodMeal focus moves (any direction is evidence; the
   number, not the claim, is the proof).
5. **Slab**: a `queue_job` make_slab decision fires, the
   postcondition PASSES by name (ConstructSlab in the jobs list),
   then engrave, then the memorial is placed — and the named
   ghost's "has been put to rest" announcement appears. (Stone 0
   still gates this whole chain on the live fort; the bar is
   conditional on stone existing.)
6. **Stress**: across the run, Logem's stress level is read at
   intervals; the bar is met by survival without a berserk over
   tens of thousands of ticks, or by a measured drop. A single
   craft/meal completing is NOT the bar — the wiki caveat above
   applies.
7. **Watch items**: while a craft/meal runs, hunger and drink
   must not cross their lines (rule 1e must still fire if hunger
   crosses 30,000 — the relief labor must not starve him); no
   suspend/resume flapping on the craft job; no second craft
   queued while one is running.

On success, close LP-26 in the gap register with the journal
decision ids, the stress readings (before/after), the ghost
rest announcement if any, and the tick span of the survival run
cited as proof. (d) and (e) stay OPEN as sub-gaps with the
evidence above until a temple route / therapy-squad route is
found and proven.
