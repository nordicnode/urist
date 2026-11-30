# INTEGRATION — widen planner rule 1e, fix the suspend stale-race (VG-29 + VG-26)

Track: `vg29-widen-rule1e`, from `b067ebe`. Offline-only track: no daemon
changes, no live tests, no RPC, no game touched. The coordinator gates
the commit alone, merges, and live-proves after merge.

## The problem

Two gaps, both found live 2026-11-30 during the VG-23 live proof
(see the gap register, VG-29 / VG-26):

- **VG-29 — rule 1e's scope is disproved by live evidence.** Rule 1e
  fired only mid-PickupEquipment at hunger ≥ 30,000. But GatherPlants
  jobs are ALSO long (job #5777 lasted ~14,000 ticks; Logem was on
  GatherPlants #5816 at hunger 32091 and #5783 at 39139) and can hold
  a dwarf past the eat threshold — and rule 1e never fired for them.
  The "only PickupEquipment is proven to hold a dwarf past the
  threshold" scoping is wrong.
- **VG-26 — the suspend acts on a stale read.** Decision 1512 fired
  rule 1e correctly (tick 192889, hunger 36007, mid-PickupEquipment
  job 5864) but the suspend action failed ok=0: "no job #5864 in the
  world jobs list (it finished or was cancelled)". The planner's
  collect snapshot showed #5864, but the action's fresh RPC read did
  not — the job finished in the planner gap. The action verified
  the job still existed, but never verified the dwarf was still on
  it, and the failure text did not name the race — so a failed
  suspend could be read as a fired one.

## What changed

### VG-29 — the widened allowlist (`survival.py`)

`EAT_SUSPENDABLE_JOBS` is now:

| Type(s) | Why in |
|---|---|
| `PickupEquipment` | Proven live (VG-18): ~5,000 ticks/job, chained, held Logem from hunger 40264 to berserk at 50885. |
| `GatherPlants` | Proven live (VG-29): #5777 ~14,000 ticks; Logem on #5816 at hunger 32091 and #5783 at 39139. A gather is a long walk to a distant shrub and back — the same shape as a far-gear PickupEquipment walk. |
| `HaulStone`, `HaulWood`, `HaulItem`, `HaulFood`, `HaulFurniture`, `HaulBody`, `StoreItemInStockpile` | Pure walk-carry-drop jobs, no workshop state, trivially resumable; a far haul is a long walk that can span the eat threshold exactly like a PickupEquipment walk. HaulBody: the corpse waits, no survival cost to the hauler. HaulFood: the rule only fires with food already in stock (`eat_now > 0`), so delaying restocking costs no meal. |

Explicitly OUT, and why (conservative by default — no live evidence,
no suspend):

- **`GiveWater`, `RecoverWounded` — OUT, structurally.** They are
  survival-adjacent hospital jobs: the patient they serve may die
  while the job is suspended, so they are never suspendable however
  hungry the carrier is. They are not merely absent from the
  allowlist: new `EAT_NEVER_SUSPEND_JOBS` guards them explicitly in
  `eat_boundary_actions` (the same belt-and-braces shape as the
  `NEED_JOB_TYPES` guard), so a future allowlist widening cannot
  sweep them in by accident. Any other hospital/medical job is out
  by the closed allowlist even though it is not named.
- **Need jobs — OUT, unchanged.** `NEED_JOB_TYPES` is now
  `{Eat, Drink, Drink2, Sleep}`: `Drink2` added — it is the second
  Drink variant, the same need, and the guard's intent always
  covered it. Suspending one would block the need it serves.
- **FellTree, Dig, PlantSeeds, HarvestPlants, ConstructBuilding,
  Fish, Hunt, workshop jobs (CustomReaction, PrepareMeal, …) — OUT.**
  One tile, one tree, one workshop stint each: short enough to reach
  a boundary on their own, with no observed case past 30,000. If
  live evidence ever shows one holding a dwarf past the threshold,
  it is added with the numbers cited — never on a hunch.

Thresholds unchanged: suspend at hunger 30,000, resume below 10,000
(the 20,000-tick dead band — at most one suspend per hunger cycle).
The margin note in `survival.py` is updated for the longest observed
suspendable job (a 14,000-tick GatherPlants job observed at 30,000 is
suspended at 30,000; even wholly failing it reaches a boundary at
~44,000, past the eat threshold but ~6,000 below the 50,000 starving
line). `resume_job` logic is unchanged in shape.

### VG-26 — the suspend re-verification (`actions.py`)

`_set_job_suspended` now re-verifies, from fresh reads taken in the
action itself (never the decision's snapshot), immediately before
writing the flag:

1. the job still exists in the world jobs list (as before), and
2. — on suspend only, and only when `unit` is given — the dwarf is
   still on that job: new `_verify_unit_still_on_job` takes one
   fresh read of the units section and requires the citizen's
   current job id to equal `job_id`. (Two section reads are needed
   because the jobs list carries no worker; both are fresh reads at
   action time, not the decision's snapshot.)

Either check failing is a clean precondition failure (`ok=False`,
nothing written, the Lua helper never called) with the distinct
text `stale suspend (VG-26 race): … — flag NOT written; decide
again next tick from a fresh state`. The text names the cause in
each case: job gone, unit gone from the units section, dwarf idle,
dwarf on a different job (id named), or a units section too malformed
to verify (fail closed — never write a flag the dwarf cannot be
verified to still be on). A failed suspend is therefore never
mistaken for a fired one, and the existing retry path (decide again
next tick from fresh state) is untouched — the decision retries, the
action does not.

Resume has no dwarf check: a suspended dwarf is idle by design, so
only the job's existence is re-verified. Without a `unit` there is
no dwarf to check, so only the job's existence is verified (the
pre-existing behaviour for unit-less calls).

`diagnose.py`: the suspend/resume layer-4 fix branch now also matches
`vg-26 race` in the reason, so the dwarf-moved-on variant (which
contains no "no job") gets the same fix ("decide again next tick
from a fresh state; do not retry the same job id blindly").

## Files changed

| File | Change |
|---|---|
| `src/dfagent_harness/survival.py` | `EAT_SUSPENDABLE_JOBS` widened (GatherPlants + hauling family + StoreItemInStockpile) with per-group justification; NEW `EAT_NEVER_SUSPEND_JOBS` (`GiveWater`, `RecoverWounded`) + guard in `eat_boundary_actions`; `Drink2` added to `NEED_JOB_TYPES`; margin/scope comments and docstring updated; new name exported |
| `src/dfagent_harness/actions.py` | NEW `_verify_unit_still_on_job` (fresh units-section re-verification before a suspend writes); `_set_job_suspended` calls it on suspend-with-unit and names the race in the job-gone failure too; `suspend_job` / `resume_job` docstrings updated |
| `src/dfagent_harness/diagnose.py` | Suspend/resume layer-4 fix matches `vg-26 race` as well as `no job` |
| `src/dfagent_harness/planner.py` | Rule 1e comment updated to the widened allowlist (no logic change — `decide()` calls `eat_boundary_actions`) |
| `src/dfagent_harness/catalog.py` | `suspend_job` constraints note the widened scope and the VG-26 re-verification |
| `docs/PLANNER.md`, `docs/ACTIONS.md` | Rule 1e + the two actions documented (allowlist, never-suspend sets, re-verification, race text) |
| `tests/test_lp13_survival.py` | `TestEatBoundary`: GatherPlants fires at the live hungers (32091, 39139); every allowlisted type fires; GatherPlants below 30k does not fire; need jobs (incl. Drink2) never fire; hospital jobs never fire at 45000; unproven long-looking types stay out; dead band holds for GatherPlants (no second suspend, resume below 10k); never-suspend set exact + disjoint from allowlist; malformed-input table untouched (still passes) |
| `tests/test_planner.py` | `DecideEatBoundaryTests`: rule 1e through `decide()` suspends a hungry sole citizen mid-GatherPlants at hunger 32091 |
| `tests/test_actions.py` | `FakeGame` citizens gain a current `job`, exposed in the units section; `TestSuspendResumeJob` setUp puts citizen 1 on the job; NEW VG-26 tests: suspend with unit on job writes the flag; dwarf idle / on another job / gone / job gone / malformed units section all fail cleanly with the race text, flag unwritten, helper never called; resume with an idle unit still succeeds; `test_unit_id_is_recorded` now uses the real fake citizen (unit 1) |
| `tests/test_diagnose.py` | Layer-4 fix recognised for the dwarf-moved-on race text |
| `INTEGRATION.md` | This file |

## Verification (offline, in this worktree)

Exact AGENTS.md invocation (the worktree has no `.venv` of its own;
the main repo's venv was used — the tests self-insert the worktree's
`src` on `sys.path`, so they test worktree code):

```
~/workspace/df-agent-harness/.venv/bin/python -m pytest tests/ -q \
  --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

- Baseline (before changes, same invocation): **3010 passed, 2
  skipped, 13 deselected, 434 subtests passed**.
- After changes: **3026 passed, 2 skipped, 13 deselected, 455
  subtests passed** (baseline 3010 → +16 new tests, +21 subtests:
  the GatherPlants/haul allowlist rule tests, the VG-26 race
  tests, the decide-level gather test, and the diagnose race test;
  the pre-final-fix run already showed 3026 and the final tree
  re-ran green at the same count after the self-review fixes).
- `ruff check src tests scripts`: **clean** (`All checks passed!`,
  ruff 0.17.6).

### New tests (counted in the after-change total)

- `test_lp13_survival.py` `TestEatBoundary`: +7 tests
  (`test_gather_plants_suspends_at_live_hunger`,
  `test_every_suspendable_job_type_fires`,
  `test_gather_plants_below_threshold_does_not_fire`,
  `test_hospital_jobs_never_suspended`,
  `test_unproven_long_looking_jobs_stay_out`,
  `test_dead_band_holds_for_gather_plants`,
  `test_never_suspend_set_is_exactly_the_hospital_jobs`) and
  `test_need_jobs_never_suspended` updated (GatherPlants out of the
  never-list, Drink2 in). Subtests: the allowlist table covers all
  9 suspendable types; the never-fire tables cover 6 need/short
  types, 2 hospital types, 8 unproven types.
- `test_planner.py`: +1
  (`test_suspends_hungry_sole_citizen_mid_gather`).
- `test_actions.py` `TestSuspendResumeJob`: +7
  (`test_suspend_with_unit_on_job_writes_flag`,
  `test_suspend_stale_dwarf_moved_on_fails_cleanly`,
  `test_suspend_stale_dwarf_on_other_job_fails_cleanly`,
  `test_suspend_stale_unit_gone_fails_cleanly`,
  `test_suspend_stale_job_gone_names_the_race`,
  `test_suspend_malformed_units_section_fails_cleanly`,
  `test_resume_with_idle_unit_still_succeeds`).
- `test_diagnose.py`: +1
  (`test_stale_suspend_race_names_the_fix`).

### Pre-push self-review gate (done, findings fixed)

Read the full diff as a critic before committing; two findings, both
fixed in this commit:

1. The citizen match in `_verify_unit_still_on_job`
   (`c.get("id") == unit`) would have matched a malformed boolean
   id (`True == 1`). Fixed: the match now requires an int, non-bool
   id, matching the repo's malformed-input discipline everywhere
   else in the rule.
2. The first survival.py edit dropped the `HUNGER_EAT_RESUME`
   comment paragraph (the dead-band explanation). Fixed: the
   paragraph is restored in place above the constants.
3. One test comment overstated its case (the dwarf-idle test
   described as "the live VG-26 shape" when the live shape had
   the job itself gone). Fixed: the comment now names both shapes.

No other findings: every function taking untrusted input validates
types (`eat_boundary_actions` malformed table, `_set_job_suspended`
job_id/unit validation, `_verify_unit_still_on_job` citizen/job
parsing with fail-closed on malformed units section, postcondition
`_require_int` untouched); error paths end the right thing (stale
job / moved-on dwarf = precondition, flag-not-moved / job-vanished
= verification, transport = transport, never a raise out of
`act()`); no duplicated blocks (one shared `_set_job_suspended`,
one shared re-verification helper); no stale comments or docs (the
"only PickupEquipment" texts in `survival.py`, `planner.py`,
`docs/PLANNER.md`, and the catalog updated; the historical
`docs/integrations/INTEGRATION-VG23.md` left alone — it records
VG-23's state at merge, not current state).

## What could NOT be verified offline

- The Lua helper has never run against the real game (same caveat as
  VG-23): the `units` section the re-verification reads is the same
  section the planner already reads for its citizens, and
  `units.lua` emits `job: {type, id, pos}` from
  `u.job.current_job`, so the field the check needs exists in the
  live shape — but no live run has exercised the check yet.
- Whether a suspended-while-carrying GatherPlants dwarf drops his
  gathered plants harmlessly (expected: the game handles it as a
  normal UI suspend, same as PickupEquipment-while-carrying) —
  live-proof must watch for a dropped item or a stuck dwarf.
- The hauling-family entries have no live case of holding a dwarf
  past the threshold yet: they are in on the walk-shape argument
  (pure walk-carry-drop, same as PickupEquipment), not on a live
  observation. If live evidence shows a haul type misbehaving
  under suspend, it comes out of the allowlist with the numbers
  cited.

## Live-proof bar (coordinator, after merge)

The VG-23 bar, widened to the new scope (VG-29 + VG-26 proof bars):

1. Resume the loop on the main fort. Watch for a `suspend_job`
   decision in the journal when a citizen's hunger crosses 30,000
   mid-suspendable-job — ideally mid-GatherPlants (the VG-29 case),
   but a long PickupEquipment or haul job counts: the decision must
   name the job id, the hunger, and the food stock.
2. Confirm the suspend lands in the game: the job's `suspend` flag
   reads set (jobs section), the dwarf goes idle (no current job),
   and the R2-3 diagnosis names the job once as cause `suspended`
   with the `resume_job` suggestion.
3. Confirm he eats: at hunger ~39.7k the Eat job fires, he walks to
   food and eats — hunger must drop to ~1,000, well below berserk
   (50,885).
4. Confirm the resume lands: a `resume_job` decision fires on the
   next planner tick after the meal, the flag reads clear, and the
   dwarf retakes the job (or the next chain link).
5. Confirm the loop stays stable afterwards: no suspend/resume
   flapping (at most one suspend per hunger cycle — the 20,000-tick
   dead band), no stuck `eat_suspended_jobs` count in planner
   status, no R2-3 diagnosis left open for the job.
6. VG-26 watch item: if a suspend decision fires but the job
   finishes in the planner gap, the action must fail with the
   distinct "stale suspend (VG-26 race)" text, write nothing, and
   the decision must retry next tick from fresh state — never a
   silent ok, never a flag written for a finished job.

On success, close VG-29 and VG-26 in the gap register with the
journal decision ids, the suspend/resume ticks, and the hunger
numbers (suspend hunger, eat hunger, post-meal hunger) cited as
proof.
