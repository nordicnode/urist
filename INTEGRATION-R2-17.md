# INTEGRATION-R2-17 — strange moods/artifacts

Track: R2-17, branch `track/r2-17-moods`. Files: `src/dfagent_harness/moods.py`,
`tests/test_moods.py`. No shared file touched.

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

## Wiring points (coordinator)

1. **Per-tick detection, after the state collect** (`daemon.py::_planner_tick`):
   call `detect_moods(state["units"]["citizens"])`. On a new mood
   (compare with the previous tick's list via `mood_event`), fire the
   event system and journal it; a mood start is a major event.
2. **Prompt section**: `mood_snapshot_lines(state, ticks_idle=...)`
   into the snapshot (capped at 3 lines; the daemon tracks
   `ticks_idle` per moody dwarf as ticks since the dwarf last made
   progress -- the countdown resets after every item brought and does
   not run while fetching, working, or traveling, so the daemon must
   reset it on progress, not just on tick count).
3. **Response planning**: `plan_mood_response(mood, buildings=...,
   stocks=..., demands=...)` in the planner's survival section. The
   `build_workshop` step must be queued for a dwarf OTHER than the
   moody one (a moody dwarf cannot build a workshop themselves).
   Steps with `decision_owed: True` go to the model as a decision,
   never auto-executed. The `reserved` map comes from the planner's
   critical-material reserves (e.g. last adamantine, last wood when
   it is the only fuel).
4. **Readiness**: `mood_readiness` on the designations cadence (not
   per tick); when `can_mood` is True and a workshop the fort lacks
   is the likely claim, the planner may pre-build it -- the claim
   follows the highest moodable skill, which the module names.
5. **Artifacts**: `summarize_artifacts` feeds the fortress-history
   writer (one artifact line per season record) once
   ARTIFACT_READBACK_SPEC lands; `detect_new_artifacts` fires the
   artifact event.
6. **Briefing**: the existing `strange_mood` briefing in
   `briefings.py:102-110` already covers the shape; point it at
   `plan_mood_response` for the material list once demands are
   readable.

## Probes the coordinator must land (fully specified in the module)

- **MOOD_DEMAND_SPEC** (new Lua, e.g. `mood.lua`): read the moody
  dwarf's current `StrangeMood*`/`SeekArtifact` job's `job_items`
  (`df.job` has `job_items`; each carries `item_type`,
  `item_subtype`, `mat_type`, `mat_index`, `quantity`, flags).
  Output is the demands list in the order the dwarf takes them.
  Cross-check only: DFHack `showmood` (compiled plugin, via the
  guarded `/v1/actions/command` route, never a typed endpoint).
  Until this lands, demands are "unknown" and the plan waits.
- **ARTIFACT_READBACK_SPEC** (new Lua, e.g. `artifacts.lua`): the
  artifact list (`name`, `creator_id`, `creator_name`, `item_type`,
  `material`, `value`). No artifact section exists in the observe
  state today. Until this lands, the registry is empty and outcomes
  that need it are "unknown".

## Shared-file changes the coordinator must make

- None to `daemon.py` / `planner.py` beyond calling the module at
  the points above (the coordinator owns the wiring).
- No Lua changes are in this track; the two probes above are new
  files for the coordinator (or a follow-up track) to write.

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
