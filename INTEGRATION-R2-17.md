# INTEGRATION-R2-17 — strange moods/artifacts

Track: R2-17, branch `track/r2-17-moods`. Files: `src/dfagent_harness/moods.py`,
`tests/test_moods.py`, plus the wiring landed 2026-12-04 (probe,
event, attention, planner, catalog, daemon — see "What the second
pass landed" below).

## What the module does

Pure logic over the observe state (zero harness imports). Grounded in
`docs/ADVANCED_MECHANICS.md` section 5 and the DF wiki "Strange mood" /
"Legendary artifact" pages.

- `detect_moods(citizens)` — the dwarves in a strange mood, with stage
  (`announced` / `gathering` / `at_workshop`), normalized mood type,
  claimed-workshop mapping, and the dwarf's skills carried through.
- `workshop_for_skills(skills)` — the workshop a dwarf will claim,
  from their highest-rated moodable skill (fixture job_skill names).
  Uncertain skills (siege engineering, engraving, spinning) are left
  out rather than guessed; the plan then waits for the claim.
- `resolve_claimed_workshop(mood, buildings)` — the claimed workshop
  by matching the mood job's `pos` to a building's `center`.
- `first_demand_hint(mood)` — first-demand hint by mood job; a hint,
  never a claim.
- `demand_have_need(demands, stocks, items)` — have/need per demand in
  the order the dwarf takes them; the first unsatisfied demand is the
  blocker. Unknown stock is `None`, never 0.
- `plan_mood_response(mood, ...)` — the response plan: build the
  workshop (announced), provide the blocking material (gathering /
  at_workshop), the 50,000-tick insanity clock, Fell/Macabre special
  handling. A step that would consume the fort's last critical
  material (the `reserved` map) is returned with
  `decision_owed: True`, never auto-executed.
- `mood_readiness(citizens, ...)` — can a mood start (population >= 20,
  no active mood, artifact cap), and who is eligible / ineligible.
- `summarize_artifacts(artifacts)`, `detect_new_artifacts(prev, curr)`
  — the artifact registry and its diff.
- `assess_mood_outcome(mood, ...)` — `in_progress` / `succeeded` /
  `failed_insane` / `failed_workshop_lost` / `dwarf_gone` / `unknown`.
  Insanity is detected from report text (heuristic, said so); when the
  evidence cannot tell insanity from a quietly ended mood, the answer
  is "unknown" with what is missing.
- `mood_snapshot_lines(state, *, limit=3, ticks_idle=None)` — capped
  lines, exceptions only, 0 lines when no mood is active.
- `mood_event(prev_moods, curr_moods, *, tick=None)` — a
  `{"kind": "strange_mood", ...}` record on a new mood only.
- `parse_mood_probe(raw)` — validates `lua/mood.lua` output into
  the MOOD_DEMAND_SPEC shape (one label per demand); every field
  is type-checked, never trusted. `demand_label(demand)` is the
  plain-words label (`"3 iron bars"`).
- `WORKSHOP_SUBTYPE_TO_KIND` — workshop subtype -> `build_workshop`
  kind for every moodable workshop (GlassFurnace is a Furnace).

## What the second pass landed (2026-12-04)

The wiring the first R2-17 pass left to the coordinator is now in:

1. **The demand probe** (`src/dfagent_harness/lua/mood.lua`,
   `observe.run_mood_probe`, `moods.parse_mood_probe`): reads the
   moody dwarf's current `StrangeMood*`/`SeekArtifact` job's
   `job_items` in order, with the material as a `dfhack.matinfo`
   token (the `stocks.by_material` format) and the raw
   `flags1/2/3` whole values, plus the claimed workshop matched by
   job pos against building centres (subtype read for Workshop
   AND Furnace — a glassmaker claims a GlassFurnace). Cross-check
   only: DFHack `showmood` (compiled plugin, via the guarded
   `/v1/actions/command` route, never a typed endpoint).
2. **The mood-start event** (`events.DiffDetector._diff_moods`):
   `strange_mood` (warning) fires on a new mood, edge-triggered,
   with `dwarf_id` / `dwarf_name` / `mood_type` / `stage`; a mood
   already active at the baseline fires nothing. The detector keeps
   `mood_started` (unit id -> start tick, `None` when the start is
   unknown) for attention's insanity-clock line.
3. **The attention item** (`attention.build_attention`): a P1
   `strange_mood` item with the `strange_mood` briefing — who, what
   mood type, which workshop they claimed (or that none is claimed
   yet), the next demanded item with have/need when the probe ran,
   the mood-start date + 50,000-tick insanity line, and the Fell /
   Macabre note. It flows into the snapshot's attention section;
   no new snapshot section was added.
4. **The planner rules** (`planner.decide` §2d): announced ->
   priority-2 `mood:workshop` `build_workshop` for the highest
   moodable skill's workshop at the first free site (skipped when
   the workshop exists or no site is available); gathering /
   at_workshop -> priority-2 `mood:material` log decision naming
   the blocking demand with have/need. The harness never cheats
   items in; without the probe the planner surfaces nothing.
5. **The workshop catalog** (`actions.WORKSHOP_CATALOG`,
   `materials.WORKSHOP_MATERIALS`): jeweler, forge, magmaforge
   (stone only — magma-safe), loom, glassfurnace (Furnace),
   butcher, tanner, bowyer, craftsdwarf, mechanic, clothier —
   stone first, wood second for the non-magma kinds.
   `act_build.lua` does a type-aware subtype lookup
   (`df.furnace_type` for Furnaces, `df.workshop_type` otherwise).
6. **The daemon** (`daemon._planner_tick`): when a mood is active,
   the probe runs once per planner tick and lands as
   `state["moods"]` before the snapshot is recorded and the
   planner decides. A failed probe is journaled
   (`mood_probe_error`) and the tick continues with demands
   unknown.

## Live-verified on scratch (2026-12-04, clean base region2, RPC 5004)

- **Forced mood**: `strangemood -force -type fey -skill mason`
  (no `-unit`: the pick is random; a dwarf with an active job
  fails it with "has active job, cannot start mood!" — retry
  until an idle dwarf is picked; took 5 attempts). Dwarf 5410
  Lòr Mebzuthkin, then after a VM replacement re-forced on
  5408 Rakust Cattenaval.
- **The mood job arrives with a null pos**: `StrangeMoodMason`
  with `job_pos [-30000, -30000, -30000]` (DF's unset-coordinate
  sentinel) and no claimed workshop. The first pass read that
  as stage `at_workshop`, so the plan only said "provide 2
  boulders" and never built the workshop (journaled live, ticks
  101323/104425: `mood:material` only, no `mood:workshop`). Fixed
  in `moods.detect_moods`: a mood job at the null pos is stage
  `announced`; `resolve_claimed_workshop` reads a null pos as
  "no workshop claimed yet", not "deconstructed". With the fix
  the planner emits `mood:workshop` (kind mason); with stone 0
  the prerequisite chain converts it to "dig for stone first
  (prerequisite chain: build a Masons ...)".
- **The job names the workshop**: the forced mason mood landed
  on a dwarf whose highest moodable skills are carpentry/bowyer,
  so the skill guess would have built a carpenter's workshop.
  `plan_mood_response` now prefers the job's workshop mapping
  (`MOOD_JOB_TO_WORKSHOP`) and falls back to skills only when
  the job names none (Fell options, Brooding, no job yet).
- **Probe, live**: `2 inorganic boulders`, flags `0/0/64`,
  `claimed_workshop: null`, `job_id 87` — demands exist before
  the claim. Flags unchanged while nothing is fetched.
- **The claim is a building job link, not a job pos**: the dwarf
  claimed the Masons workshop (game announcement, tick 144597)
  and stood in it, but his job pos stayed the -30000 null
  sentinel — the probe's centre match reported `claimed_workshop:
  null`. The claim lives in the building's job list (job 87 in
  building #14's jobs, probed directly). `mood.lua` now matches
  the claim by job id first (centre match is the fallback), and
  `plan_mood_response` / `mood_snapshot_lines` take the probe's
  claim so a claimed dwarf gets the demands path, never a second
  `build_workshop` step.
- **Artifact completed, live**: the dwarf fetched the 2 boulders
  (stone 3 → 1), began "a mysterious construction" (tick
  147243), and created `Kengkodor Dolekróth Ninur`, a limestone
  statue (artifact item id 1669, quality 5, mat 0/167), at tick
  152754 — and became a Legendary Mason. The full mood path
  (detect → probe → attention → plan → build → claim → fetch →
  artifact) is proven on scratch. The 50,000-tick deadline did
  not fire: the claim at 144597 and construction at 147243 came
  inside it, and the countdown's exact start/pause rules were not
  re-derived — do not quote 151323 as the deadline.
- **HTTP snapshot**: `/v1/snapshot` assembles fresh and never
  sees the tick's `state["moods"]` — the daemon caches the probe
  (`_moods_cache`, cleared when no mood is active or the probe
  fails) and the route attaches it, so the peek agrees with the
  tick snapshot the live decider gets.

## Still open (not this track)

- **ARTIFACT_READBACK_SPEC** (new Lua, e.g. `artifacts.lua`): the
  artifact list (`name`, `creator_id`, `creator_name`, `item_type`,
  `material`, `value`). No artifact section exists in the observe
  state today. Until this lands, the registry is empty and outcomes
  that need it are "unknown".
- **ticks_idle tracking**: the daemon does not yet track ticks
  since the dwarf last made progress on the mood (the insanity
  countdown resets after every item brought and does not run while
  fetching, working, or traveling). Attention shows the mood-start
  date and the 50,000-tick fact, not a live countdown; the
  `ticks_idle` argument of `mood_snapshot_lines` /
  `plan_mood_response` is still None on the live path.
- **Readiness pre-build**: `mood_readiness` is not yet called on
  any cadence; the planner does not pre-build a likely-claimed
  workshop before a mood starts.

## Wiring points (coordinator)

1. **Per-tick detection, after the state collect** (`daemon.py::_planner_tick`):
   call `detect_moods(state["units"]["citizens"])`. On a new mood
   (compare with the previous tick's list via `mood_event`), fire the
   event system and journal it; a mood start is a major event.
   — LANDED: the poller's `DiffDetector._diff_moods` fires it, and
   `_planner_tick` runs the probe (see "What the second pass
   landed").
2. **Prompt section**: `mood_snapshot_lines(state, ticks_idle=...)`
   into the snapshot (capped at 3 lines; the daemon tracks
   `ticks_idle` per moody dwarf as ticks since the dwarf last made
   progress -- the countdown resets after every item brought and does
   not run while fetching, working, or traveling, so the daemon must
   reset it on progress, not just on tick count).
   — PARTLY LANDED: the lines feed the attention item
   (`attention.build_attention`), which is a snapshot section;
   `ticks_idle` tracking is still open (see "Still open").
3. **Response planning**: `plan_mood_response(mood, buildings=...,
   stocks=..., demands=...)` in the planner's survival section. The
   `build_workshop` step must be queued for a dwarf OTHER than the
   moody one (a moody dwarf cannot build a workshop themselves).
   Steps with `decision_owed: True` go to the model as a decision,
   never auto-executed. The `reserved` map comes from the planner's
   critical-material reserves (e.g. last adamantine, last wood when
   it is the only fuel).
   — LANDED as `planner.decide` §2f (the `reserved` map is not
   wired: the planner passes no reserves today, so a
   reserve-breaching demand is surfaced as a `mood:material` log
   decision with the reason in its text, not held for a separate
   reserve decision).
4. **Readiness**: `mood_readiness` on the designations cadence (not
   per tick); when `can_mood` is True and a workshop the fort lacks
   is the likely claim, the planner may pre-build it -- the claim
   follows the highest moodable skill, which the module names.
   — OPEN (see "Still open").
5. **Artifacts**: `summarize_artifacts` feeds the fortress-history
   writer (one artifact line per season record) once
   ARTIFACT_READBACK_SPEC lands; `detect_new_artifacts` fires the
   artifact event. — OPEN (no artifact read-back yet).
6. **Briefing**: the existing `strange_mood` briefing in
   `briefings.py:102-110` already covers the shape; point it at
   `plan_mood_response` for the material list once demands are
   readable. — LANDED: the briefing attaches to the attention item
   (`attention.build_attention`); the material list reaches the
   model through the attention text + the `mood:material` planner
   decision, not through the briefing body.

## Probes the coordinator must still land (fully specified in the module)

- **ARTIFACT_READBACK_SPEC** (new Lua, e.g. `artifacts.lua`): the
  artifact list (`name`, `creator_id`, `creator_name`, `item_type`,
  `material`, `value`). No artifact section exists in the observe
  state today. Until this lands, the registry is empty and outcomes
  that need it are "unknown".

MOOD_DEMAND_SPEC is landed (`lua/mood.lua` + `observe.run_mood_probe`
+ `moods.parse_mood_probe`).

## Shared-file changes the coordinator must make

- None: the daemon / planner / attention / event wiring and the
  `mood.lua` probe are all in this track. What is left for the
  coordinator is the gate (merge + deploy) and the live proof on
  the next real S2 mood (see the brief: the mood-start event, the
  claimed workshop, and the demanded materials in the
  snapshot/attention, and the model acting on it).

## Live-proof bar (ADVANCED_MECHANICS section 5)

The live fort has 7 citizens; a real mood needs >= 20 dwarves, so
live verification needs a synthetic force or a bigger fort. Do not
claim a live mood verification that did not happen.

1. Force a mood on the scratch fort (`strangemood -force -unit -type
   <type> -skill <skill>`) and confirm `detect_moods` finds it with
   the right type, stage, and claimed workshop (pos matches the
   building centre).
2. Confirm `MOOD_DEMAND_SPEC` returns the demanded materials in
   order, and `demand_have_need` agrees with the live stocks.
3. Build the claimed workshop through the composed task and confirm
   the dwarf claims it (stage moves announced -> at_workshop).
4. Provide the demanded materials and confirm the artifact is built
   (game pauses and centers; `assess_mood_outcome` reports
   `succeeded`; the artifact appears in the registry).
5. On a second forced mood, withhold the materials and confirm the
   50,000-tick insanity countdown is tracked and the outcome reports
   `failed_insane` (or `dwarf_gone`) rather than a guessed status.
6. Confirm the skill -> workshop table: force moods on dwarves whose
   highest moodable skill differs and check the claim matches
   `workshop_for_skills` (this also settles whether siege
   engineering / engraving / spinning are moodable -- if a claim
   lands on a skill the table omits, extend the table).

## Assumptions (all in the module docstring; challenge them)

- Skill -> workshop table uses the fixture's df.job_skill names;
  siege engineering, engraving, and spinning are deliberately
  omitted (moodability uncertain).
- Baby = age 0 (age is in years from dfhack.units.getAge); the exact
  baby boundary is UNVERIFIED.
- `stone_units` counts boulders, rough gems, and blocks together, so
  a BOULDER/ROUGH demand's have is an upper bound; said so in the
  output.
- Insanity detection from report text is a substring heuristic on
  the five wiki phrases, matched only when the dwarf's name is in
  the same string.
- The `df.mood_type` runtime spellings are UNVERIFIED; mood names
  are matched case-insensitively against the five wiki names and
  anything else is "unknown".
