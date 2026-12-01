# INTEGRATION — LP-26 stress fix (second track)

Worktree: `~/workspace/df-agent-harness-worktrees/lp26-stress-fix`,
from origin/main HEAD 33cfa66. OFFLINE-ONLY track: no live game, no
daemon, no Mikey machine touched. The coordinator gates the COMMIT
alone, merges, and live-proves. Never push from this track.

## The problem (LP-26, gap register row 245, OPEN)

Logem Uzolònul, sole living citizen of Erushtathtat, stress
100000, category 0 (breaking point), the whole run. Falls 12–31
are one loop: Logem goes berserk from stress and the fort ends.
The 19 ghosts battering him are the proximate trigger (fall-13
sequence, 2026-11-30 ~12:10 UTC: ghost Dastot batters Logem →
tantrum → cancels Gather Plants → ghost Ás batters Logem →
"Logem has gone berserk!").

The prior LP-26 track (merged 0cc3f7e) built the relief rules
(craft/cook), the slab chain, the dig gate, and the stress
protocol — but on the live fort every lever was silent or
blocked: stone 0 blocks the craft queue and the slab chain;
no kitchen exists and the cook rule did not build one; nobody
holds MASON or DETAIL so the slab chain could never be worked;
and the relief steps lost the 2-action budget to brew/gather on
the exact ticks a break was starting. This track unblocks the
levers that can be unblocked offline and adds the guard that
reorders the tick when a break starts. It does NOT cure stress
(wiki: recovery takes in-game YEARS; long-term stress decreases
at most ~43,564/year) and does NOT dig stone (see "Left open").

## What changed

### A. Wood kitchen — `materials.py`, `actions.py`, `catalog.py`
- `WORKSHOP_MATERIALS["kitchen"]` and
  `WORKSHOP_CATALOG["kitchen"]["materials"]`: `["BOULDER"]` →
  `["BOULDER", "WOOD"]`. The stone-only kitchen was an
  unexamined default, not a game rule: DF wiki 23a Kitchen
  infobox says construction "Materials: 1 of Block Stone
  Wood", the general workshop rule is stone/wood/blocks, and
  the still (same class of food workshop) was proven
  wood-buildable live 2026-11-26. The kitchen's OWN wood build
  is UNVERIFIED live — the live-proof bar names it.
- `catalog.py` build_workshop constraint line updated to match.

### B. Wood craft — `materials.py`, `stress_relief.py`, `suspended_job.py`
- New `JOB_MATERIAL_ALTERNATIVES = {"make_craft": [[stone],
  [wood]]}`; `check_job` consults it first (covered when ANY
  set is fully covered; short only when EVERY set is short, and
  then reports all sets' shortages). An unknown stock key covers
  nothing (a failed collect must not invent material — same rule
  as `check_workshop`). `JOB_MATERIALS["make_craft"]` stays
  stone-only as the primary row, so the drift test keeps a single
  row to agree on.
- `craft_step` queue gate: `stone >= 1` → `stone >= 1 OR
  wood >= 1`; the decision/reason name the material on hand.
  This makes the #1 live check testable: whether a bare
  MakeCrafts job lets the dwarf choose wood when stone is 0.
  The bare-job claimability itself is still UNVERIFIED (the cook
  precedent does not transfer: PrepareMeal self-selects
  ingredients, crafts name their material in the UI).
- `suspended_job.py`: new `_JOB_MATERIAL_ALTERNATIVES`
  (keyed by job type) + OR diagnosis in `diagnose_job` — a
  MakeCrafts is short only when every set is short, and the
  verdict then names every short set with each fix. The old AND
  reading told a wood-only fort its craft "needs 1 stone" — the
  exact misdiagnosis the live proof would trip over. Drift test
  extended to the alternatives table both ways.
- Also in `suspended_job._material_fix`: added the missing
  `stone_units` branch ("Dig for stone first…"); it previously
  fell through to the generic default.

### C. Meal-relief kitchen build — `stress_relief.py`, `planner.py`
- `cook_step(summary, workshop_sites=None)` (backward compatible
  — existing one-arg calls still work): while the EatGoodMeal
  need is deeply unmet, the relief route owns the kitchen build
  — construction-labor toggle first (CARPENTER wood / MASON
  stone, VG-33 shape), then `build_workshop` kind kitchen at
  sites[0] (planner re-pins to the first free site). Gates: stone
  ≥ 1 or wood ≥ 1, sites present, `has_buildings` not False
  (VG-34). Goal key `needs:meal:kitchen`.
- Planner production kitchen rule (rule 4): skips while the meal
  need is deeply unmet (relief owns it — the two never order two
  kitchens on one tick) and toggles MASON first when stone is on
  hand and nobody holds it (stress-aware pick via
  `rank_candidates`, like rules 1b/1c — a breaking dwarf is
  excluded there; the relief route's own toggle covers him while
  his need is deep). Builds on the next tick once MASON lands.

### D. Slab-chain labor toggles — `slab.py`, `planner.py`
- `next_slab_step` gains `exclude_professions` (planner rule 4a
  passes `_NONWORKING_PROFESSIONS`) and, before each work step,
  a labor_toggle step when nobody holds its labor: MASON before
  the mason's build (`slab:mason:labor`), MASON before make_slab
  (`slab:make:labor`), DETAIL before engrave_slab
  (`slab:engrave:labor`), MASON before memorial placement
  (`slab:place:labor`). Selection is the lowest-id citizen with
  a labors list lacking the labor, never a child/baby, never a
  citizen without a labors list (fail closed). One toggle per
  tick; the work step fires instead as soon as a holder exists.
- STRESS.md §2.5 extended: MASON + DETAIL are slab-chain relief
  labors, scoped to the named-ghost route; MASON doubles as the
  mason's-workshop construction labor (already covered by the
  VG-33 clause) and the make_slab/place working labor; DETAIL is
  the engrave working labor. §4 bar item 2 updated to include
  them. This also changes the 1d2 first step: the "slab is the
  lever" log now names the MASON toggle (the VG-14/VG-15 tests
  were updated to pin it).

### E. Imminent-break guard — new `stress_guard.py`, `planner.py`
- `break_imminent(citizens, events, tick) -> Optional[str]`,
  pure. Trips when a living citizen is at stress category 0
  (via `stress.classify`, fail-closed to 0) AND a fresh trigger
  event arrived in the last in-game day (1200 ticks, window
  `[tick-1200, tick]`): a `job_cancelled` event naming the
  breaking citizen, a `dwarf_distress` event with data kind
  `tantrum_risk` attributed by unit_id/name to a breaking
  citizen, or a `report` event whose text has "batters" and
  names a breaking citizen. Never trips on the level alone, and
  an event with no usable tick never trips. Malformed input
  never raises (malformed-input test table in
  `tests/test_stress_guard.py`).
- **Accent fold (found by the tests, would have bitten live):**
  names match accent-folded (NFKD → ASCII → casefold) — the
  game's reports fold accents (the citizen record reads "Logem
  Uzolònul" but the fall-13 battering report reads "Logem
  Uzolonul"), so an exact substring match would NEVER trip on
  the battering signal, the proximate trigger. The reason still
  quotes the original text.
- Planner wiring (rule 1e0, right after 1d2, gated on the dwarf
  not already insane): a priority-1 `log` decision
  (`needs:break-guard`, reason names the trigger) plus the
  relief (1f/1g) and slab (4a) steps boosted to priority 1, so
  they take the 2-action budget ahead of brew/gather. Deliberately
  NO suppression of brew/gather and NO priority 0: the boost
  alone wins the 2 slots on the live fort (competing brew is P3,
  P1 only at drink ≤ 5), and suppression would need invasive
  gating of rules 2/2b/2b2/1d plus a shared-goal-key hazard (the
  relief cook shares `food:cook` with survival cook).

### F. Build-site collision fix — `planner.py`
- New `_first_free_site(workshop_sites, decisions)` helper: the
  first area-derived site no earlier decision this tick claimed
  for a build. The 1f/1g loop and rule 4a already used this dance
  inline (now through the helper, no behaviour change); the
  drink rule's three builds (still, second still, barrels
  carpenter) used FIXED indices ([0]/[1]) with no claim check.
  The LP-26 relief builds run first and take [0] then [1], so a
  drink-rule still at fixed [0] (priority 1, executes first)
  would order a second build on the same tile and the relief
  build would fail at the action — the fix makes the drink
  builds take the first free site. Side effect, now safe: the
  barrels-carpenter build no longer requires 2+ sites (the
  `len > 1` gate was an artifact of the fixed [1] index); with
  one free site it builds there. The production carpenter
  (fixed [1]) and kitchen (fixed [2]) rules were left as-is: the
  2-action budget + priority ordering serializes them away from
  the relief builds (both relief builds firing take both slots;
  one firing leaves [1]/[2] free), and rule 4a runs after them
  and re-pins.

### G. Drive-by fix found in self-review — `materials.py`, `trading.py`, `catalog.py`
- "WOODCUTTER" is not a labor: the runtime enum is CUTWOOD
  (`unit_labors`), the skill is WOODCUTTING (`job_skills`).
  Three strings named the non-existent token — the materials
  `_WOOD_1` gather string, the trading depot-wood gather string,
  and the catalog `labor_toggle` param example ("e.g. MINER,
  CARPENTER, MASON, BREWER, WOODCUTTER, HERBALIST" — the one the
  model reads to choose labor names; a toggle with WOODCUTTER
  would fail with 'unknown labor', the same class as the
  PLANT_GATHERER→HERBALIST correction of 2026-11-26). All three
  now say CUTWOOD. Docs prose (`docs/WOODWORKING.md`) left
  alone — prose, not a token passed to the API.

### Docs
- `docs/STRESS.md`: §2.5 extended (meal-route kitchen build,
  slab-chain MASON/DETAIL), new §2.6 (guard, incl. the
  non-suppression decision and the tick-window basis), §4 bar
  item 2, §5 file list.
- `docs/PLANNER.md`: 1f/1g (kitchen build, wood craft, guard),
  Production (kitchen gate + MASON toggle, slab route 4a, still
  first-free site).
- `docs/ACTIONS.md`: kitchen wood material, make_craft OR,
  fail-fast alternatives note.
- Prior track's `docs/integrations/INTEGRATION-LP26.md` NOT
  edited; gap register NOT edited (coordinator owns it).

## VG-47 determination (does NOT block the LP-26 levers)

VG-47: brew `queue_job` ×3 on Still #8 fails postcondition
0→0, 11 identical rows (gap register row 277; first found
2026-12-01 ~03:20 UTC). Mechanism, established from code:

1. Planner rule 2b2 fires at drink ≤ DRINK_WARN (20) with count
   3, gated on `s["barrels"] > 0` — TOTAL barrels.
2. `queue_job`'s fail-fast (`materials.check_job`) needs 1 EMPTY
   barrel per job.
3. `act()` never raises — a fail-fast becomes ActionResult
   ok=False — but the planner runs `_verify_postcondition`
   UNCONDITIONALLY after act() (planner.py:2460) and logs
   `postcondition_failed` even when the action failed fast.

So the rows are most likely fail-fast refusals (prime suspect:
total-vs-empty barrel mismatch; also possibly no brewable
plants) mislabeled as queue failures. The shared queue path is
proven live by PrepareMeal (5 meals, item 1854) and make_bed
(runs #12–14); brew is a CustomReaction job with different
inputs and different postcondition matching (type+reaction vs
plain-job NAME matching). **VG-47 does not block the LP-26
levers** — craft (plain job, name-matched) and cook (plain job,
proven live) do not go through the brew path. Its own track
must read the Still's inputs live. Candidate one-line fix for
the VG-47 track (NOT implemented here — VG-47 is queued after
LP-26, and it changes shared journaling semantics): skip the
postcondition check when result.ok is False.

## Left open (decisions needed, not mine to make)

- **Dig / stone / picks.** NOT adding a relief-dig exception:
  dig jobs cancelled 9× with empty reason at high stress
  (stress.py docstring); the pick confound (all 3 picks FOREIGN;
  Logem carries pick 629 but cannot use it; flag-clear on pick
  629 is an OPEN POLICY DECISION, NOT flipped — coordinator/Mikey
  decision). A relief dig would likely burn ticks and re-arm the
  loop detector for zero chance. Stone 0 therefore still blocks
  the slab chain and the stone craft — the wood craft and wood
  kitchen are the levers that do not need stone. The remaining
  blocker: stone needs a dig, a dig needs a working miner at
  category ≥ 2, and the only citizen is category 0.
- **Temple / therapy squad.** No route exists (prior track,
  recorded in PLANNER.md "does not do" table). Not re-litigated.
- **PrayOrMeditate / family / socialize needs.** Unfixable on a
  1-dwarf fort (family dead, no temple API, sole citizen).
  The goal stays breakdown prevention, not a cure.

## Gates (uniform bar)

- Offline suite, exact AGENTS.md invocation:
  `.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and
  not TestCatalogLive and not TestDiagnoseLive and not
  TestSitesLive and not TestTasksLive and not TestWikiLive"`
  — **3425 passed, 2 skipped, 13 deselected, 708 subtests
  passed** (baseline before this track: 3370 passed, 692
  subtests — +55 tests, +16 subtests, 0 failures).
- `ruff check src scripts tests`: **all checks passed**
  (pyflakes-only config; `ruff format` is not enforced by this
  repo and even pre-existing files fail it — no format churn).
- Pre-push self-review (re-read full diff as a critic):
  - Found and fixed in review: (1) `_alternative_covered`
    initially used `check_requirements`' empty list as
    "covered" — an unknown stock key would have passed the
    fail-fast; now coverage requires every row known and
    sufficient. (2) The guard's exact name match could never
    trip on the live battering text (accent fold) — fixed with
    `_fold`, pinned by a mixed-accent test. (3) The guard's
    `dwarf_distress` branch did not attribute the event — a
    tantrum risk for another dwarf would have tripped this
    dwarf's guard; now attributed by unit_id/name when present.
    (4) `slab._first_without_labor` kept a set exclusion as a
    set — `in` on a set raises for an unhashable profession;
    now coerced to tuple. (5) The relief builds created a
    same-site collision with the drink rule's fixed-index builds
    — fixed with `_first_free_site` in the drink rule.
    (6) `WOODCUTTER` is not a labor (CUTWOOD is) — fixed in
    three strings. (7) `suspended_job._material_fix` had no
    stone branch — added.
  - Checked, no issues: every function taking untrusted input
    validates types (guard malformed table, slab malformed
    citizens, `_first_free_site` malformed sites/positions,
    `worst_need_focus` malformed citizens); every error path
    ends the right thing (fail-fast refusals stay refusals,
    unknown sections abstain, no-site means no build, no
    candidate means silent); no duplicated blocks (the site
    claim dance is now one helper); no stale comments/docs
    (PLANNER/ACTIONS/STRESS updated with the changes, including
    the still first-free site); every new public endpoint has an
    OFFLINE test (`break_imminent`, `cook_step` sites param,
    `next_slab_step` toggles, `_first_free_site` via the still
    test, alternatives check/diagnosis).
  - Tests updated, not weakened: three pre-existing relief
    tests now assert both relief routes firing (the meal route
    is no longer silent without a kitchen); three VG-14/VG-15
    tests now assert the MASON toggle as the slab chain's first
    step; `test_no_queue_without_stone` became
    `test_no_queue_without_stone_or_wood` + a wood-queue test;
    `test_silent_without_kitchen` became the kitchen-build test
    set. No test was deleted without a replacement asserting
    the new behaviour.

## Live-proof bar (coordinator, after merge)

Per piece, on the live fort (Logem category 0, stone 0, wood
85, drink 19-20, food ~325, save e6287738 / pinned 07-16
backup a00521b9). The fort falls every few minutes, so each
bar is one observable landing, not a long run; the long-run
bar (tens of thousands of ticks without a stress berserk, or
stress measurably dropping) is the coordinator's run after
these land:

1. **Wood kitchen:** a `needs:meal:kitchen` build_workshop
   decision executes and the kitchen completes
   (construction_stage 1+) — this is the UNVERIFIED wood-build
   claim for the kitchen specifically. Then a `food:cook`
   queue completes (meals in stock) and Logem's EatGoodMeal
   focus moves (live: -28132).
2. **Wood craft:** a `needs:craft` queue_job executes on wood
   while stone is 0, AND the job is claimed and a craft enters
   stock — the queue alone does NOT pass this bar (the #1 check
   is the claim, not the queue). If it sits unclaimed, the
   follow-up is explicit material job_items in `act_job.lua`
   (already named in ACTIONS.md).
3. **Slab toggles:** once stone exists (dig resumes — see Left
   open), `slab:mason:labor` / `slab:make:labor` /
   `slab:engrave:labor` / `slab:place:labor` fire one per tick
   and each enables its work step (mason's build / make_slab /
   engrave_slab / memorial place). Until stone exists the slab
   rule stays silent by design — that silence is correct, not a
   failure.
4. **Guard:** a `needs:break-guard` decision appears in the
   journal on a cancellation/battering tick, and the relief or
   slab step it boosted executes that tick. If it never fires,
   first suspect the tick-window basis (the event tick vs the
   snapshot tick: the guard assumes the planner tick's state is
   one poll stale at most, so a current-poll event lands inside
   the 1200-tick window on the tick after it is seen).
5. **Production kitchen gate:** with the meal need deeply unmet,
   no `production:kitchen` decision appears on a tick where
   `needs:meal:kitchen` does; with the need not deep and MASON
   held, `production:kitchen` builds at the fixed site.
6. **Site collision:** no two build_workshop decisions on one
   tick share a position (check the journal); a still build on
   a relief-build tick lands on the next free site.
7. **Stress readings:** Logem's stress level/category after each
   landing (drinking/sleeping/eating each shaved a few points
   live: 100000 → 99989 → 99983 → 99980). Any landing that does
   NOT move the readings is still a landing — report the
   readings, do not claim relief from the queue alone.

## Files changed

- `src/dfagent_harness/stress_guard.py` (NEW, 226 lines)
- `src/dfagent_harness/materials.py` (alternatives table +
  check_job, kitchen wood, WOODCUTTER→CUTWOOD)
- `src/dfagent_harness/actions.py` (kitchen catalog wood)
- `src/dfagent_harness/catalog.py` (kitchen material line,
  labor_toggle example CUTWOOD)
- `src/dfagent_harness/stress_relief.py` (wood craft gate,
  cook_step kitchen build)
- `src/dfagent_harness/slab.py` (MASON/DETAIL toggles,
  exclude_professions)
- `src/dfagent_harness/planner.py` (guard 1e0 + boosts,
  relief/slab/drink first-free sites, production kitchen gate
  + MASON toggle)
- `src/dfagent_harness/suspended_job.py` (alternatives
  diagnosis, stone fix string)
- `src/dfagent_harness/trading.py` (depot-wood CUTWOOD)
- `docs/STRESS.md`, `docs/PLANNER.md`, `docs/ACTIONS.md`
- `tests/test_stress_guard.py` (NEW, 247 lines)
- `tests/test_lp26_stress_relief.py`, `tests/test_lp13_slab.py`,
  `tests/test_materials.py`, `tests/test_suspended_job.py`,
  `tests/test_planner.py`, `tests/test_vg14_ghost_exclusion.py`,
  `tests/test_vg15_dead_exclusion.py`
