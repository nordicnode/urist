# INTEGRATION — VG-34: Construction-job starvation

## The problem

Live, 2026-11-30 ~13:36 UTC, main fort Erushtathtat, sole citizen Logem
Uzolònul #5073, stress 100000 category 0 breaking point: the LP-26 relief
rule's build step fired (decision 1686, tick 173774, "build a craftsdwarf's
workshop (craft relief)") and placed workshop #22, but construction did not
finish within the action's 120 s wait (ok=0), and #22 was STILL "under
construction" at tick 189527, ~16,000 game ticks after placement. The
construction labor WAS held (decision 1682, tick 170495, labor_toggle
CARPENTER ok=1 — the VG-33 toggle, proven live). unit_history shows Logem
on PickupEquipment continuously (ticks 179249–183773, hunger 30041) — he
never took the ConstructBuilding job. The game-side job persisted (not
cancelled), so material (wood 85 on hand, stone 0) and site are fine. This
is the same job-starvation shape as VG-18 (Eat never preempts
PickupEquipment). It is NOT a timeout-length issue (16k ticks >> 120 s)
and NOT the labor. VG-34 blocks VG-33: the VG-33 build half was never
proven because the workshop never got built.

## Mechanism finding

Pure "never idle": DF jobs do not preempt, and the job chain rarely leaves
the sole citizen idle. Logem on PickupEquipment continuously for 4524 ticks
(~one ~5000-tick PickupEquipment job) never hit an idle boundary, so the
game's job assignment never ran, so the pending ConstructBuilding job was
never claimed. Evidence that nothing else is in play:

- **Not the labor.** CARPENTER held (decision 1682, ok=1); the VG-33
  fail-fast would have refused to place at all without it
  (`src/dfagent_harness/actions.py:1288` `build_workshop`, labor check
  before placement).
- **Not material or site.** Wood 85 on hand; the job persisted
  uncancelled; the site was probe-verified at placement.
- **Not job priority.** `src/dfagent_harness/jobs.lua` records carry no
  priority field; DF assigns jobs at idle boundaries. The still precedent
  shows constructions ARE taken when a dwarf is idle.
- **Not the wait.** `build_workshop`'s 120 s is wall-clock (~840 game
  ticks at ~7 FPS); #22 was still stage 0 at tick 189527, ~16k ticks
  after placement.
- **Not insanity for the observed window.** A berserk dwarf works no
  jobs, but Logem WAS working PickupEquipment through the window; the
  14th fall came ~13:37 UTC, after.
- **Job presence is the authoritative completion signal.**
  `build_workshop`'s completion predicate is the ConstructBuilding job
  disappearing while the building remains; `construction_stage` is
  corroborating evidence (stage 0 under construction, stage 3 built on
  the still precedent, stage 1+ = built per the VG-33 bar).
- **Attribution limit.** `jobs.lua` records are id, type, pos, suspend,
  job_type, reaction — no material, no worker. `buildings.lua` entries
  are id, type, subtype, x1/y1/x2/y2/z, center, jobs (count),
  contained_items, construction_stage — no material (the action reads it
  via probe_bldg_mat.lua). So the planner cannot attribute ONE labor to a
  pending ConstructBuilding job; the fix uses the labor set
  {CARPENTER, MASON} (`src/dfagent_harness/survival.py:244`).

Secondary findings (fixed in the same track, because each would defeat
the primary fix on its own):

1. `craft_step` had no construction_stage check — once #22 existed it
   proceeded to queue a MakeCrafts on the unbuilt workshop (stage 0), and
   the queued presence then silenced the rule while the workshop was
   still unbuilt.
2. `craft_step` didn't check `has_buildings` — a failed buildings collect
   reads as "no workshop" and it ordered a second build; other planner
   build rules already check `has_b`, rule 1f didn't.
3. `build_workshop` had no idempotency guard — a retry (model or any
   caller) after the ok=0 timeout placed a second workshop while #22
   was pending.
4. `suspended_job.py`'s diagnoser DOES surface the VG-34 shape as
   "unknown" (ConstructBuilding has no attributable labor; holder busy →
   not not_taken) once past STUCK_AFTER_TICKS=2400 — the stall was
   visible to diagnosis, but nothing acted on it.

Residual unknown offline: the pending ConstructBuilding job's suspend
flag — the recorded evidence doesn't carry it. If it were set
(game-suspended, e.g. no path), no idle boundary would help. The fix's
suspend rule skips suspended construction jobs (fail closed); the
live-proof bar must read the flag back.

## What changed

Both directions (a) + (b) — the mechanism supports both, and each alone
leaves a live failure mode (a retry placing a second workshop; a craft
queued on an unbuilt workshop silencing the rule).

### (a) Planner-side: rule 1e2 "Construction boundary"

- `src/dfagent_harness/survival.py:726` — new pure function
  `construction_boundary_actions(citizens, jobs, buildings,
  construction_suspended=None, eat_suspended=None)`. Suspends
  (priority 2, below eat suspend priority 1 so hunger wins the tick,
  above relief priority 4) when a sane citizen holding CARPENTER or
  MASON is on a suspendable job (EAT_SUSPENDABLE_JOBS — PickupEquipment,
  GatherPlants, hauling family, StoreItemInStockpile) while a workshop
  ConstructBuilding job is pending (unsuspended, no worker, pos == a
  Workshop building's center) and no able citizen is idle. Resumes
  (priority 2) when the unit is in the construction map, the suspended
  job still exists, and no workshop construction is pending. One
  decision per citizen per tick; one unit, one record (the suspended job
  is resumed, never lost, when construction clears). Never fires for an
  idle able citizen, need jobs (Eat/Drink/Drink2/Sleep), hospital jobs
  (GiveWater/RecoverWounded), non-allowlist jobs, game-suspended
  construction, worked construction, orphaned job (pos matches no
  Workshop), missing buildings section, insane citizen, or units in
  either suspend map. `CONSTRUCTION_LABORS` at line 244, with a
  grounding comment and a drift test pinning it to the action's
  labor-by-material table.
- `src/dfagent_harness/survival.py:555` — `eat_boundary_actions`
  gained an optional `other_suspended` param (suspend branch only):
  the eat rule skips units the construction rule suspended.
- `src/dfagent_harness/planner.py:1085` — rule 1e2 block in
  `decide()`, right after rule 1e, gated on not-`_last_dwarf_insane`.
  Rule 1e passes `other_suspended=construction_suspended`. `decide()`
  sorts by (priority, domain) then dedups identical (action, kwargs),
  so a same-tick double suspend of one job dedups to the eat copy.
- `src/dfagent_harness/planner.py:2086` — Planner holds
  `_construction_suspended: dict[int, int]` alongside `_eat_suspended`,
  because the resume triggers differ (construction cleared vs. hunger
  < 10000). `tick()` prunes, threads, and routes outcomes by goal-key
  prefix `needs:construction-` (else the eat map).
- `src/dfagent_harness/planner.py:2616` — shared
  `_prune_suspended_map` helper with `_prune_eat_suspended` /
  `_prune_construction_suspended` wrappers; journalled strings
  preserved exactly; events `eat_suspended_pruned` /
  `construction_suspended_pruned`.
- `src/dfagent_harness/planner.py:2782` — `status()` gained
  `construction_suspended_jobs`.

Honest limit, documented in `docs/PLANNER.md`: the suspend creates ONE
idle boundary. If the dwarf takes a different long job at that boundary
instead of the construction job, the rule stays silent until that job
ends (one-record map blocks re-suspension). Also: if the eat suspension
landed (dedup kept eat), the suspended job's resume waits for the meal
(hunger < 10000) — bounded by the eat threshold (~9.7k ticks margin).

### (b) Action-side: build_workshop pending-construction guard

- `src/dfagent_harness/actions.py:1224` — new helper
  `_pending_workshop_construction(buildings_section, jobs_section,
  subtype)`: parses Lua JSON, fails open (None) on malformed input.
- `src/dfagent_harness/actions.py:1288` — `build_workshop`, after
  kind/pos validation, before the site probe, reads buildings + jobs;
  if a Workshop of the spec subtype has an unsuspended
  ConstructBuilding job at its center, it waits on it via the existing
  `_wait_construction` instead of placing, and returns its outcome (ok
  with finished stage, timeout, or cancellation) with detail
  `already_under_construction: True`, `stage_at_guard`, `stage_final`.
  No second workshop placed. Suspended pending job does NOT trigger the
  guard (wait would burn the timeout; caller places, old behaviour;
  R2-3 diagnosis names the resume). Guard is per-kind (subtype). The
  LP-11 second-still rule converges one tick later (guard waits on
  still #1, then #2 places once #1 is built).
- `src/dfagent_harness/postcondition.py:413` — `_check_build_workshop`
  gained a branch: no new workshop at pos, but a same-subtype workshop
  that was stage 0 in before-state stands stage 1+ in after-state under
  the SAME id → PASS (guard-wait success); elsewhere/still-stage-0
  cases still FAIL. `verify()` signature unchanged (state-inferable).

### (c) craft_step guards

- `src/dfagent_harness/stress_relief.py:310` — build step returns None
  when `summary.get("has_buildings") is False` (missing key defaults to
  True, old behaviour).
- `src/dfagent_harness/stress_relief.py:393` — queue step returns None
  when the workshop's `construction_stage` is exactly int 0
  (missing/non-int stage fails open, old behaviour). The STONE_CRAFT
  toggle still fires while stage 0 (harmless — labor ready when built).

### Not changed

VG-33 fail-fast; relief-labor exception scope; `rank_candidates`; the
dig gate; rules 1b/1c; dfkit; `build_depot` (same shape, out of scope —
noted in the VG-33 doc); `suspended_job.py` (diagnosis already surfaces
VG-34 as "unknown"); `slab.py` (the action guard covers its mason-build
route too).

## Verification

Exact AGENTS.md offline invocation, from the worktree, main repo venv
(`~/workspace/df-agent-harness/.venv/bin/python -m pytest tests/ -q
--ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not
TestTasksLive and not TestWikiLive"`):

- Baseline (commit 5f99a3d, before changes): **3077 passed, 2 skipped,
  13 deselected, 484 subtests passed** (exit 0). The task's "3079" was
  the merged-tree figure; the worktree baseline is 3077.
- After changes: **3128 passed, 2 skipped, 13 deselected, 532 subtests
  passed** (exit 0). Delta +51 tests, +48 subtests — exactly the new
  tests added by this track.
- `ruff check src tests scripts`: **all checks passed**.

New tests (51 tests, 48 subtests):

- `tests/test_lp13_survival.py` — TestConstructionBoundary: live shape,
  MASON holder, all 9 suspendable job types, idle-able citizen, no
  construction labor, non-suspendable jobs, need/hospital jobs, game-
  suspended construction, worked construction, orphaned job pos,
  missing buildings, insane citizen, no second suspend, eat-map skip,
  resume on clear, no resume while another construction pending, no
  resume when job gone, no resume without map, malformed-input table,
  labor-set drift test, eat-rule skip test.
- `tests/test_lp26_stress_relief.py` — no queue on stage 0, queue when
  built, no build when `has_buildings` False, build when present.
- `tests/test_planner.py` — DecideConstructionBoundaryTests (suspend,
  hungry-eat-dedup-wins, idle, no-labor, insane, built workshop, resume,
  no-resume-while-pending, no-resume-without-map) and
  PlannerConstructionSuspensionTests (tick records in the construction
  map only, resume on clear, prune vanished, missing-jobs-section
  prunes nothing, failed suspend doesn't record).
- `tests/test_actions.py` — TestBuild guard tests (waits on pending
  instead of placing — act_build.lua never called, ok, stage 2, detail
  flags; timeout places nothing; suspended pending job places normally;
  other-kind pending places normally) and TestPendingWorkshopConstruction
  (finds pending; malformed-input table; wrong subtype; suspended; pos
  away from center).
- `tests/test_postcondition.py` — waited-on pending workshop passes;
  never-advances fails.
- `tests/test_suspended_job.py` — VG-34 shape diagnoses "unknown" with
  audit trail.

Docs: `docs/PLANNER.md` (new "Needs: construction boundary (VG-34)"
section + 1f VG-34 guards), `docs/ACTIONS.md` (`build_workshop`
"Pending construction (VG-34)" bullet), `docs/STRESS.md` (§2.5 VG-34
paragraph + UNVERIFIED VG-34 bar items).

## Pre-push self-review findings (fixed before committing)

1. **Test wrong, code right (malformed maps).** My first malformed-input
   table in `test_lp13_survival.py` wrongly asserted `[]` for malformed
   MAPS. Corrected: a malformed map reads as no map, so the rule fires
   normally — the code was right, the test was wrong.
2. **`_construction_state(job=None)` swallowed explicit None.**
   The helper's default job (a PickupEquipment record) overrode an
   explicit `job=None` meaning "idle". Fixed with a `_UNSET` sentinel
   in `tests/test_planner.py`.
3. **Edit clobbered a test definition.** An edit deleted the
   `def test_failed_material_probe_is_transport_not_mat_none` line in
   `tests/test_actions.py`, orphaning its body inside another test.
   Repaired by re-inserting the full method into TestBuild and deleting
   the bogus `TestBuildMaterialProbe` class — verified exactly one copy
   exists, TestBuild green (13 passed).
4. **Full-diff critic read.** Re-read the complete `src/` diff (rule
   1e2 ordering vs. 1e dedup, tick() routing, prune wrappers, guard
   fail-open paths, postcondition branch) plus the `tests/` and `docs/`
   diffs. No further findings; the docs' "one idle boundary" honest
   limit and the eat-dedup resume delay are stated in PLANNER.md and
   above rather than hidden.

## What could NOT be verified offline

- Whether the suspend actually produces an idle boundary the game uses
  for the ConstructBuilding job (the still precedent says boundaries
  normally work, but the live fort is the proof).
- Whether the dwarf takes the construction job at the created boundary
  rather than a different long job (the honest limit above).
- The pending ConstructBuilding job's suspend flag in the live evidence
  (recorded evidence doesn't carry it).
- Whether a craft queued on a stage-0 workshop in the live game would
  have been worked once built, or sat unworked (the guard assumes the
  latter, per the rule-silencing shape).
- Anything live: no daemon, no RPC, no scenario gens, no live tests in
  this track by design.

## Live-proof bar (for the coordinator)

1. A craftsdwarf's workshop placed by the relief rule reaches
   construction_stage 1+ / "(built)" with the construction labor held.
2. No second workshop is placed while one is pending (guard: a second
   build order while #22 is pending waits instead of placing).
3. The suspended job resumes once the construction clears, or is
   otherwise not lost (check the construction-suspended map empties and
   the original job's id reappears / completes).
4. Hunger/drink lines are respected while the construction runs (rule 1e
   still fires at hunger 30,000; the eat suspend wins a same-tick
   double suspend).
5. Read back the pending ConstructBuilding job's suspend flag in the
   live evidence — if set, the idle-boundary fix cannot help and the
   cause is elsewhere (e.g. no path).
