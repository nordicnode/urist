# Proof: rule-1e2-per-kind-able-check

Branch `track/rule-1e2-per-kind-able-check`, code+tests commit `82cf47d`.
Base: origin/main `36f178b`. Live verification: run 5, 2026-12-06, exit 0.

## The change

`construction_boundary_actions` in `src/dfagent_harness/survival.py` resolved
ability through `_mapped_labors`, a union of the labors of ALL pending mapped
kinds. With two mapped kinds pending at once, an idle holder of the OTHER kind
counted as able and blocked the suspend, and a holder of the other kind could
be suspended for a job he cannot take. The fix resolves each pending
construction job to its own kind (job pos → workshop center → subtype → kind)
and counts a citizen as able for THAT job only when he holds one of THAT
kind's labors; `_mapped_labors` / `_is_able` / `idle_able` are gone. No change
to the map, suspend/resume mechanics, VG-34 guard, or timeouts.

## Setup (live, scratch only)

- Pristine save `gen2-region7-00332-0-00337-04-08` (337-04-08, 32 citizens,
  drink 828, food 59, wood 199), own scratch DF tree, display `:107`, RPC
  5007, daemon 8792, state dir `scratch/rule-1e2-per-kind-able-check/state`.
  Live daemon 8766 / live fort S2 never touched.
- Census (live, each run): sole CLOTHESMAKER holder Bembul #13525, sole
  CARPENTER holder Kib #13524 — disjoint holders, so each is able for exactly
  one of the two pending kinds. Second kind is carpenter, not mason: the
  pristine fort has 0 accessible boulders (probe_material BOULDER 0, WOOD
  199), so a mason's workshop cannot be placed there without digging stone
  first; carpenter builds from willow wood.
- Both workshops are placed while the game is PAUSED (same
  `act_build.lua` placement `build_workshop` uses), so both constructions are
  pending in one frozen live state. The firing poll runs BASE (`36f178b`,
  union) and FIXED on that identical frozen state.

## Phase 1 — clothier busy, carpenter idle (run 5)

Frozen firing state, tick 120596, paused, 31 citizens:

- Pending: clothier job 13672, building 43, `[101, 97, 65]`, stage 0;
  carpenter job 13673, building 44, `[110, 89, 65]`, stage 0.
- Bembul #13525 on GatherPlants #13549 (suspendable long job); Kib #13524
  idle.
- **BASE (36f178b): `[]` — silent.** The idle CARPENTER holder counted as
  union-able, so the rule would have left the clothier unbuilt while Bembul
  gathered.
- **FIXED: exactly one `suspend_job`, job 13549, unit 13525 (Bembul).**
  Reason names only the clothier job 13672 and its labor CLOTHESMAKER.
  Kib is never suspended for a job he cannot take.

Live, after unpausing and executing the suspend:

- Suspend of #13549 executed ok.
- Kib took the carpenter's construction job 13673 at tick 121712 (on his
  own, no suspend for him — the per-kind idle gate).
- Bembul took the clothier's construction job 13672 at tick 122747.
- Both constructions cleared; `pending_cleared: true`; no re-suspension
  needed; `resumed: []`.

Firing state: `state-firing-phase1.json`. Full log: `verify.jsonl`.

## Phase 2 — mirror after a pristine reload (run 5)

Frozen firing state, tick 114271, paused, 32 citizens:

- Pending: carpenter job 13459, building 43, `[110, 89, 65]`, stage 0;
  clothier job 13460, building 44, `[101, 97, 65]`, stage 0.
- Kib #13524 on GatherPlants #13352; Bembul #13525 idle.
- **BASE (36f178b): `[]` — silent.** The idle CLOTHESMAKER holder counted
  as union-able.
- **FIXED: exactly one `suspend_job`, job 13352, unit 13524 (Kib).**
  Reason names only the carpenter job 13459 and its labor CARPENTER.

Live, after unpausing and executing the suspend:

- Suspend of #13352 executed ok. Kib then took a new GatherPlants job
  #13321; VG-35 re-suspension fired live and #13321 was suspended too.
- Kib took the carpenter's construction job 13459 at tick 116504.
- Bembul took the clothier's construction job 13460 at tick 120642.
- Both constructions cleared; `pending_cleared: true`; `resumed: []`.

Firing state: `state-firing-phase2.json`. Summary of both phases:
`verify-summary.json` (gate: `base_silent and fixed_fired and taken and
idle_taken` for both phases — all true, script exit 0).

## Gates

- Offline suite, exact AGENTS.md invocation: **7045 passed, 2 skipped,
  13 deselected, 1521 subtests passed in 232.52s** (2026-12-06).
- `TestConstructionBoundary`: **42 passed (37 + 5 new), 54 subtests**.
- Ruff: clean (`ruff check` on the worktree; `ruff format --check` is not
  the repo style and was not used).
- Mutation check: `git stash` of `survival.py` only — 4 of the 5 new tests
  fail on the BASE union code (the two "both holders" tests pass on BASE too,
  as expected: regression pins, not discriminators). Stash popped, fix
  restored.
- No existing test pinned the union behaviour: the only two-kinds test
  (`test_mapped_plus_unmapped_keeps_old_behaviour`, clothier + still) pins
  unmapped fail-open, which the per-kind code preserves; it still passes.
  No test was updated or deleted.

## Honest gaps

- **Resume leg never executed live.** In both phases the suspended
  GatherPlants jobs vanished (finished/cancelled while suspended) before the
  constructions cleared, so no `resume_job` decision ever fired live — same
  shape as the holder-first track. Resume stays unit-test-only.
- **Mason not covered live.** Second kind is carpenter for the boulder
  reason above; the per-kind logic is kind-agnostic (kind resolves from the
  pending job), and the offline tests cover mason + forge + craftsdwarf.
- One citizen died mid-phase-1 (32 → 31, death announcement auto-paused the
  game; the watchdog re-unpaused it). Neither holder was affected.

## Run history (why run 5 is the proof run)

- Run 1: mason as second kind failed — 0 accessible boulders.
- Run 2: firing state did not discriminate (Kib was mid-StoreItemInBag, a
  non-suspendable job, not idle, so BASE and FIXED fired identically);
  Bembul still took the clothier live (worker 13525, probe tick 134658).
  Fix: wait for the busy+idle conjunction, re-checked frozen.
- Run 3: phase 1 discriminated (BASE silent, FIXED one suspend for Bembul,
  tick 120234) and Kib took the carpenter at tick 120244, but the script
  crashed on a VG-26 stale re-suspend (job #13741 finished between decision
  and action). Fix: stale-skip around suspend/resume executions; no gather
  top-ups in the take loop.
- Run 4: phase 1 passed end to end (BASE silent, FIXED one suspend, Bembul
  took clothier 13680 at tick 123398, Kib took carpenter 13681 at tick
  121332, both cleared); phase 2 failed at placement — a unit stood at
  (100,97) on the clothier site while paused. Fix: fall back to the
  daemon's other verified workshop sites when the primary site is busy.
- Run 5: both phases gate-passed, exit 0. Archived logs: `verify-run2.jsonl`,
  `verify-run3.jsonl`, `verify-run4.jsonl`,
  `state-firing-phase1-run2.json`, `state-firing-phase1-run3.json`,
  `state-firing-phase1-run4.json`.

## Scripts

- `verify.py` — the before/after run (BASE loaded via
  `git show 36f178b:...` into `survival_base_36f178b.py`).
- `start_scratch.py` — pristine reload + GUARD 1 (paused after load).
- `census.py`, `census.json` — live holder census.
