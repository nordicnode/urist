# INTEGRATION — VG-35: Construction-boundary re-suspension + gather gate

## The problem

Live, 2026-11-30 ~14:20 UTC, main fort Erushtathtat, sole citizen Logem
Uzolònul #5073, stress 100000 category 0 breaking point: VG-34 rule 1e2
FIRED and its suspend LANDED (decision 1700, tick 185032, suspend
PickupEquipment #5830 ok=1) to create the idle boundary for pending
workshop construction #5828 (ConstructBuilding job at workshop #22's
center (106,106,175), suspend flag read back live via GET /v1/jobs:
False — so the job CAN run, it is starved, not suspended). At that
boundary Logem took a NEW PickupEquipment job #5846 instead of the
construction job; decision 1702 (tick 188154) is the eat rule
suspending #5846. The one-record `_construction_suspended` map blocked
a second suspension, so rule 1e2 stayed silent while #5846 ran;
meanwhile the planner's own gather rule kept designating competing
jobs (decision 1701 designated 15 more shrubs at tick 188154), and
the PickupEquipment ground-gear chain kept spawning hauling jobs.
The workshop never completed before the 15th fall (stress berserk,
~14:20 UTC).

## Outcome while this track worked (2026-11-30 ~14:40 UTC)

VG-33 and VG-34 are now CLOSED — but NOT by this fix. In the VG-34
proof replay (resumed 14:32:03 UTC, tick 173905) workshop #22 is
BUILT (snapshot tick 196487, Craftsdwarfs #22 "(built)"; no second
workshop; GET /v1/jobs at the end shows no ConstructBuilding jobs).
The causal chain: rule 1e2 suspended GatherPlants #5774 (decision
1710, tick 180230, ok=1) and PickupEquipment #5844 (decision 1714,
tick 183350, ok=1); unit_history shows Logem idle 185249–186767,
then on ConstructBuilding 188849–190041. The second suspend could
fire only because #5774 had VANISHED from the world jobs list and
was pruned (journal.db daemon_events 6673, tick 183350); #5844
likewise vanished and was pruned (event 6760, tick 189917). No
resume decision fired — nothing to resume, and the resume half was
therefore NOT exercised. The loop is HELD (tick 203038, 129-07-02,
Logem alive, no 16th fall). VG-35 stays OPEN with a REFRAMED bar:
with a suspended job that does NOT vanish, the construction must
still complete (re-suspension fires on the new job the dwarf takes)
and all suspended jobs must resume once construction clears. The
workshop-completing outcome is already met; the persistent-job case
is now the bar. (Coordinator log 2026-11-30 ~14:40 UTC; gap register
VG-33/VG-34 CLOSED, VG-35 reframed.)

## Mechanism finding

Re-suspension alone does NOT converge — the competing-job supply is
effectively unbounded on the timescale that matters, and the planner
itself is one of the suppliers. The two sources, established from
code + the recorded evidence:

1. **The planner's own gather designations (the renewing source).**
   The daemon re-derives the gather box every tick from the richest
   cluster of UNMARKED brewable shrubs
   (`src/dfagent_harness/daemon.py:2789` `_derive_gather_box` —
   "the 11x11 rect around the richest cluster of UNMARKED brewable
   shrubs"), so each `designate_gather` marks a FRESH box, never a
   re-mark of the last one (the LP-4 fix deliberately moved away
   from re-designating the same shrubs). Decision 1701 designated
   15 more shrubs at tick 188154 while the construction was
   pending. The map holds ~389 shrubs at z175 (same docstring), so
   at ~15 shrubs a box the planner can keep designating new
   GatherPlants jobs for ~26 more boxes — and each GatherPlants job
   runs ~14,000 ticks (VG-29, `src/dfagent_harness/survival.py:167`).
   Rules 2/2b/2b2 re-fire every tick while drink/food are critical
   or low, so the supply renews faster than suspensions could ever
   drain it: suspending one job per boundary while the planner
   designates a new box per tick is a losing race. This source is
   planner-ordered, so it is gateable — and it MUST be gated, or
   re-suspension cannot converge.
2. **The PickupEquipment ground-gear chain (the game-created source).**
   The planner never assigns PickupEquipment jobs — the GAME creates
   them when a dwarf decides to pick up gear
   (`docs/integrations/INTEGRATION-VG23.md`, "Why (a) and not the
   alternatives", option (b)). A PickupEquipment job targets a
   POSITION, not an item (job 5754 read live; the gear was ARMOR
   #2398/#2399, HELM #2319, GLOVES #1012 at (29,22,180)), and it
   chains (~5000 ticks per job, 5754 → 5756 → CleanSelf → Sleep →
   Eat, `src/dfagent_harness/survival.py:112-123`). The live evidence
   cannot distinguish the two readings of #5846 appearing right
   after #5830's suspension: the next chain link for the NEXT piece
   of ground gear (finite gear — the pool drains, re-suspension
   converges) or a re-creation for the SAME gear #5830 served (the
   pool never drains — re-suspension alone spins forever, one new
   suspend per tick, construction still waiting). The ground-gear
   count is finite in principle, but the re-creation reading cannot
   be ruled out from the recorded evidence, so it is the live-proof
   watch item, not something an offline pass can settle.

The asymmetry that makes re-suspension the right shape here (and the
reason the eat rule's one-record map is NOT the same bug): Eat fires
at ANY idle boundary once hunger crosses ~39.7k — the meal does not
have to win a job-assignment lottery against competing jobs, so one
suspend is enough for the eat rule. The ConstructBuilding job, by
contrast, must WIN the game's job assignment at a boundary against
every other pending job. Each re-suspension removes one competitor
from the pool (a suspended job is not assigned) until the pool is
empty — that is the convergence argument, and it holds only while no
new jobs arrive. Hence BOTH directions: (a) re-suspension drains the
pool, (b) the gather gate stops the planner refilling it.

Other long jobs: the hauling family and StoreItemInStockpile are
already in the suspendable allowlist (VG-29) and are drained by
re-suspension the same way; `queue_job` brew/cook are NOT gated
(bounded supply — one decision per idle Still/Kitchen with an empty
queue, unlike the re-designating gather box), and `build_workshop`
placements for other subtypes are NOT gated either (no live evidence
one fired during the window; the VG-34 per-subtype guard and the
craft_step guards cover the observed second-workshop shape).

Refinement from the ~14:40 UTC replay: in the observed run the
competing-job pool drained by VANISHING, not by re-suspension —
both suspended jobs (#5774, #5844) left the world jobs list and were
pruned, which freed the one-record map for the second suspend. So
the live evidence now shows the vanishing path works as designed,
and the persistent case — a suspended job that stays in the jobs
list while the dwarf takes a new long job — has NO live observation
either way. That is precisely the reframed bar, and it is the case
this fix is built for: with #5774 persistent, tick 2's re-suspension
of #5844 fires on the next planner tick (no prune needed), and when
the construction clears, both jobs resume. The
`test_tick_persistent_sequence_re_suspends_then_resumes_all` test
walks exactly that counterfactual sequence end to end through
`tick()`.

## What changed

Both directions (a) + (b) — the mechanism needs both, and each alone
leaves a live failure mode (re-suspension alone loses the race
against fresh gather boxes; the gate alone leaves the already-queued
PickupEquipment/GatherPlants jobs competing at every boundary).

### (a) Re-suspension — the resume map is unit -> SET of jobs

- `src/dfagent_harness/survival.py` — new public pure helper
  `pending_workshop_constructions(citizens, jobs, buildings)`:
  the pending-construction computation extracted from
  `construction_boundary_actions` (unsuspended, unworked,
  pos == a Workshop center). A missing/malformed section reads
  as no pending construction — including a missing citizens
  section, without which no job can be proven unworked (a
  malformed-input test caught the first version returning a job
  for `citizens=None`; see self-review finding 1). Rule 1e2 and
  the decide() gather gate both read this one list, so the two
  cannot disagree about whether a construction is pending.
- `src/dfagent_harness/survival.py` — new private helper
  `_as_job_id_set(value)`: a resume-map value as a set of job
  ids. An int reads as a one-element set (the legacy VG-34
  shape), an iterable of ints as the valid ids, anything else
  as empty — malformed entries dropped, never raised over.
- `src/dfagent_harness/survival.py` — `construction_boundary_actions`
  rewritten around the set map: a citizen already in the map
  whose current job is a NEW suspendable job (not one already
  in his set, and whose record is not already suspended) gets
  that job suspended too — one suspend decision per citizen per
  tick, each suspension removing one competitor from the pool.
  When no construction is pending, the rule emits one resume
  decision PER suspended job id (sorted, same goal key
  `needs:construction-resume:{uid}`), so no suspended job is
  ever lost; a vanished job is skipped (the Planner prunes it).
  The eat-map skip still applies in the suspend branch (the
  eat rule owns a meal suspension and its resume), and the
  resume branch still fires regardless of the eat map (a
  cleared construction resumes its jobs even while a meal
  suspension is outstanding). The eat rule's `other_suspended`
  parsing accepts the set/list/int shapes, and a unit counts
  as other-suspended only with at least one valid job id (an
  empty set reads as no map). The docstring's honest limit is
  rewritten for VG-35 (convergence needs a non-refilling pool;
  the PickupEquipment re-creation reading is the watch item).
- `src/dfagent_harness/planner.py` — `Planner._construction_suspended`
  is now `dict[int, set[int]]`; `tick()` normalizes legacy
  int values to sets at tick start (shape migration, silent),
  records a suspend with `setdefault(...).add(job)`, and on
  resume discards just that job, dropping the unit key when
  the set empties. `decide()`'s `construction_suspended` param
  accepts `dict[int, Any]` (int or set values — existing
  callers/tests passing the legacy shape keep working).
  `_prune_suspended_map` is generalized to int-or-set values:
  vanished jobs drop one at a time and the unit key goes only
  when its set empties; a malformed value drops the whole unit
  record with a journal event. `status()` reports
  `construction_suspended_jobs` as the number of suspended
  JOBS (sum of set sizes), not units, so the live-proof can
  see a stuck resume.
- Known coupling, kept deliberately: all resumes for one unit
  share the goal key `needs:construction-resume:{uid}`, so a
  failed resume of one job backs off the sibling resumes on
  the same key for `backoff_s`. Resume failures are rare (a
  flag clear with re-read verification) and the delay is one
  backoff window; per-job goal keys would have broken the
  VG-34 tests' exact-key assertions for no live benefit.

### (b) Gather gate — decide() drops designate_gather while a construction is pending

- `src/dfagent_harness/planner.py` — in `decide()`, just before
  the sort/dedup: while a workshop construction is pending
  (same `pending_workshop_constructions` list as rule 1e2) AND
  the able dwarf is the only sane worker (exactly one sane
  citizen, holding CARPENTER or MASON), every `designate_gather`
  decision is dropped. Narrowly scoped: a fort with two or more
  sane citizens keeps gathering (another dwarf does it while
  the builder builds); a sole citizen without the construction
  labor keeps gathering (he cannot construct anyway); brew/cook
  `queue_job` decisions are never gated. The construction window
  is one job; drink/food do not meaningfully worsen across it,
  and the eat rule still fires. Model-initiated gathers (the
  daemon's model path, not `decide()`) are outside this gate —
  the live-proof watch must check the journal for them during
  the window.

### Docs

- `docs/PLANNER.md` — the construction-boundary section now
  describes the set map, re-suspension, the gather gate, and
  the rewritten VG-35 honest limit (replacing the VG-34 "ONE
  idle boundary" paragraph).

### Not changed

VG-33 fail-fast; relief-labor exception scope; the VG-34
`build_workshop` guard; `rank_candidates`; the dig gate; rules
1b/1c; dfkit; the eat rule's one-record map (its convergence
argument is different — see the mechanism finding above);
`suspended_job.py`; `slab.py`.

## Verification

Exact AGENTS.md offline invocation, from the worktree, main repo venv
(`~/workspace/df-agent-harness/.venv/bin/python -m pytest tests/ -q
--ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not
TestTasksLive and not TestWikiLive"`):

- Baseline (commit 881d84f, before changes): **3128 passed,
  2 skipped, 13 deselected, 532 subtests passed** (exit 0). The
  task's "3130" is the merged-tree figure; the worktree at
  881d84f gives 3128 (the same worktree/merged-tree discrepancy
  VG-34 noted: 3077 worktree / 3079 merged-tree).
- After changes: **3147 passed, 2 skipped, 13 deselected,
  549 subtests passed** (exit 0). Delta +19 tests, +17 subtests
  — exactly the new tests added by this track (18 in the first
  pass, plus the persistent-sequence test added for the
  reframed bar).
- `ruff check src tests scripts`: **all checks passed**.

New tests (19 tests, 17 subtests):

- `tests/test_lp13_survival.py` — TestConstructionBoundary: the
  exact VG-35 live shape re-suspends #5846 (both map shapes);
  re-suspension accumulates across job types (GatherPlants third
  link); resume-all on clear (two resume decisions, both ids);
  resume skips a vanished job but resumes the survivor;
  malformed construction-map values table (bad member in a set,
  list value, empty set / None / non-int as no map);
  `pending_workshop_constructions` tests (finds pending; worked /
  game-suspended / orphaned / malformed / missing-section out);
  eat rule skips a construction-suspended unit for set/list/int
  values and fires for an empty set. The old
  `test_no_second_suspend_while_one_pending` is renamed
  `test_no_re_suspend_of_already_suspended_job` (same body: a
  current job whose record is ALREADY suspended is not
  re-suspended — the VG-35 change is that a NEW unsuspended job
  is).
- `tests/test_planner.py` — DecideConstructionBoundaryTests:
  re-suspend through decide() (both map shapes), resume-all
  through decide(); DecideConstructionGatherGateTests (gate drops
  the drink gather for the sole able citizen; gather fires with
  no pending construction, with two sane citizens, when the sole
  citizen lacks the labor; food gather gated too; brew not
  gated); PlannerConstructionSuspensionTests: map assertions
  updated to set shape (legacy int seeds kept where they prove
  normalization); second suspend accumulates across ticks;
  partial resume (max_actions=1) discards one job and keeps the
  other; prune drops a vanished job and keeps the survivor;
  status() counts jobs, not units; the persistent-sequence test
  (`test_tick_persistent_sequence_re_suspends_then_resumes_all`)
  walks the reframed bar end to end through `tick()` — suspend
  GatherPlants #5774, re-suspend PickupEquipment #5844 while
  #5774 PERSISTS in the jobs list, both resume when the
  construction clears.

## Pre-push self-review findings (fixed before committing)

1. **Test caught a real fail-open in the new helper.**
   `pending_workshop_constructions(None, [construction_job],
   [workshop])` returned the job as pending: with no citizens
   the `working` set is empty, so no worker could be proven.
   Fixed: a non-list citizens section returns [] (fail closed —
   a missing section reads as no pending construction, like
   every other section). The redundant `isinstance` guard on
   the working-set loop was removed in the same edit.
2. **Tick-time `AttributeError` on legacy map values.**
   The first full-file run showed `tick()`'s resume path
   calling `.discard` on a legacy int seed (`{15196: 5754}`).
   Fixed with a tick-start normalization (int → one-element
   set, iterable → set of valid ints, malformed → dropped);
   the existing tests that seed the legacy shape now prove the
   migration instead of breaking on it.
3. **A dead line in the restructured rule.**
   The first rewrite left an unreachable `if not pending:
   continue` after the resume branch (pending is non-empty
   wherever control reaches it). Removed, replaced with a
   comment naming the fall-through to the suspend branch.
4. **Prune drop-block was convoluted.**
   The first generalized `_prune_suspended_map` used a
   ternary-as-statement (`value.discard(...) if ... else None`)
   and three drop paths. Rewritten: normalize list/tuple to a
   set once, then one drop path (discard per job; delete the
   unit key when the set empties or the value was a bare int).
5. **Full-diff critic read.** Re-read the complete `src/` diff
   (rule restructure, gate placement, tick recording, prune,
   status), the `tests/` diff, and the docs diff. Findings 1–4
   above are the fixes; no further findings.
6. **Reframe check (2026-11-30 ~14:40 UTC coordinator update).**
   Verified the implementation against the reframed bar before
   touching the doc: the persistent-job case is exactly what
   re-suspension + resume-all covers (no code path assumes a
   suspended job vanishes — the prune path is unchanged
   behaviour for jobs that do vanish). Added the
   persistent-sequence end-to-end test as the offline encoding
   of the reframed bar, and updated the problem statement, the
   mechanism finding, and the live-proof bar below to the
   reframe. No code change was needed for the reframe itself.

## What could NOT be verified offline

- Whether the dwarf takes the construction job at a created
  boundary rather than yet another long job (the pool-drain
  argument says he eventually must, if the pool does not
  refill — the game-side refill question is the watch item).
- Whether PickupEquipment #5846 was the next chain link or a
  re-creation for the same gear #5830 served (see the mechanism
  finding — the two readings decide whether re-suspension
  converges).
- Whether the game ever picks ConstructBuilding over a queued
  GatherPlants/PickupEquipment job at an idle boundary at all
  (the still precedent says constructions complete when a dwarf
  is idle, but the boundary lottery itself is game-side).
- Whether a model-initiated gather designation during the
  window re-fills the pool (the gate covers planner rules only).
- Anything live: no daemon, no RPC, no scenario gens, no live
  tests in this track by design.

## Live-proof bar (for the coordinator)

REFRAMED 2026-11-30 ~14:40 UTC (VG-33/VG-34 CLOSED via the prune
path — workshop #22 "(built)" at snapshot tick 196487). The
workshop-completing outcome is already met; the bar is now the
PERSISTENT-JOB case:

1. With a suspended job that does NOT vanish (stays in the world
   jobs list while the dwarf takes a new long job), re-suspension
   fires on the new job — the construction still completes
   (construction_stage 1+ / "(built)" with the construction labor
   held). Check the journal for the sequence: suspend, new long
   job taken, re-suspended (map holding both), construction taken.
2. ALL suspended jobs resume once construction clears (none lost)
   — check the construction-suspended map empties AND every
   suspended job id reappears / completes (the
   `construction_suspended_jobs` status count is jobs, not
   units, since VG-35). The VG-34 replay never exercised this:
   both suspended jobs vanished (prune events 6673/6760), so no
   resume decision fired there.
3. No second workshop is placed while one is pending (guard: a
   second build order while #22 is pending waits instead of
   placing).
4. Hunger/drink lines are respected while the construction runs
   (rule 1e still fires at hunger 30,000; the eat suspend wins
   a same-tick double suspend).
5. **VG-35 watch items.** (a) Confirm no NEW `designate_gather`
   decision fires while the construction is pending and Logem is
   the sole sane worker (planner rules); check the journal for a
   MODEL-initiated gather in the same window, which the gate
   cannot stop. (b) If the sequence spins — suspend, new
   PickupEquipment, suspend, new PickupEquipment, … with no
   construction taken across many boundaries — that is the
   re-creation reading: the game is re-creating PickupEquipment
   for the same gear, and the fix needs a new lever (a new gap,
   not a re-run of this one). Note the job ids and positions:
   same pos as the suspended job's gear means re-creation; a new
   pos means the next chain link.
