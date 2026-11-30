# INTEGRATION-VG23 — create an eat boundary for a hungry citizen

Track: `vg23-eat-boundary`, from `cf16085`. Offline-only track: no daemon
changes, no live tests, no RPC, no game touched. The coordinator gates
the commit alone, merges, and live-proves after merge.

## The problem (VG-23, from the VG-18 characterization)

Eat fires ONLY at job boundaries. Proven live by the coordinator's VG-18
watch (main fort, Logem the sole citizen): hunger crossed ~39.7k while he
was idle → Eat job 5762 taken at once, he walked to food at (139,58,175)
and ate (hunger 41074 → 1019). But Eat NEVER preempts mid-job: in run A
he starved across a PickupEquipment chain (hunger 40264 → 43265 → 50885,
berserk) with 329 edible units around him. A PickupEquipment job targets
a POSITION, not an item (job_items EMPTY, refs only UNIT_WORKER — job
5754 read live; the gear was ARMOR #2398/#2399, HELM #2319, GLOVES #1012
at (29,22,180)), and it chains (5754 → 5756 → CleanSelf → Sleep → Eat),
each PickupEquipment job a long walk (~5000 ticks for 5754). Contrast,
also proven live in the same watch: Sleep DOES preempt mid-job
(CleanSelf → Sleep at sleepiness 57611), and Drink serves readily
(drank at thirst ~26k). So the killer is a long job (especially a
PickupEquipment chain to scattered gear) keeping the sole citizen
mid-job while hunger climbs past the threshold — Eat never gets a
boundary in time.

## Mechanism chosen: suspend the job, resume after the meal (option a)

A new planner survival rule (rule 1e, priority 1, domain `needs`) plus
two new verified actions. The planner suspends the dwarf's current
PickupEquipment job once hunger crosses a safety threshold, so he goes
idle and the game's Eat check fires at the next boundary; after the
meal the planner resumes the job. No new subsystem, no daemon change:
every piece uses an existing seam.

Why (a) and not the alternatives:

- (b) "refuse to queue/assign long jobs when hunger is high" does not
  fit: the planner never assigns PickupEquipment jobs — the GAME
  creates them when a dwarf decides to pick up gear. There is nothing
  to refuse. The only lever on a game-assigned job is suspending it.
- (c) "daemon-side guard" would duplicate the planner's survival-rule
  machinery (pure `decide()`, backoff, journal, loop detector) in the
  daemon for one rule. The planner is the harness's existing seam for
  survival decisions; the rule lives there, the daemon needs no change
  (the resume map lives on the `Planner` instance, threaded into
  `decide()` by `tick()` itself).

Why suspend, not cancel: `dfhack.job.removeJob` is forbidden — it
leaves zombie job listings that poison workshop dispatch (VG-21,
proven live 2026-11-30). A manual unlink+delete of a job struct
crashed the game once. `job.flags.suspend` is the harness's established
pattern (the R2-3 diagnoser deals with suspended jobs; `dig_to_completion`
already treats a suspended job as not-covering its tiles), and it is
reversible: the job stays listed and resumable. The eat threshold
itself is untouched (it is the game's, ~39.7k).

### Seams used

- `survival.eat_boundary_actions()` — pure decision logic, the
  `trend_survival_actions` shape (plain decision dicts lifted verbatim
  into `Decision()` calls by `decide()`). Keeps `decide()` pure and
  the rule unit-testable without a game.
- `planner.decide()` rule 1e, placed after rule 1d (no able worker)
  and before rule 2 (drink) — survival first, in priority order. Gated
  on not-last-dwarf-insane (rule 1d2's state: food cannot save a dwarf
  who will not eat).
- `actions.suspend_job` / `actions.resume_job` — one Lua helper,
  `lua/act_job_suspend.lua` (walks `world.jobs.list` like `jobs.lua`,
  sets `job.flags.suspend`), with the standard action contract:
  before-read of the `jobs` section, mutation, re-read verification
  of the flag. Registered in `ACTIONS` (so the HTTP route and the
  catalog pick them up with no further wiring) and in the
  postcondition verifier (`postcondition._check_suspend_job` /
  `_check_resume_job`, which read the flag from `state_after`).
- `Planner._eat_suspended` — the resume map (unit id → job id).
  `decide()` cannot tell our suspension from the game's from state
  alone (a suspended job carries no "who suspended it"), so the map
  is the resume mechanism: `tick()` threads it into `decide()`,
  records it on a successful suspend, clears it on a successful
  resume, and prunes it (`_prune_eat_suspended`, journalled) when
  the job vanishes, the citizen is gone, or the citizen goes insane.
  `Planner.status()` gains `eat_suspended_jobs` (count) so the
  live-proof can see a stuck resume.
- `suspended_job.py` — the R2-3 diagnoser's suggestion text now names
  `resume_job` instead of saying no unsuspend action exists (that was
  true until this track; VG-23 is the merge-time call the docstring
  deferred). A job we suspend is diagnosed once as cause `suspended`
  (flag set, fires at any age) with the resume suggestion — expected
  noise, one journal event per episode; the diagnosis clears when the
  resume lands.
- `diagnose.py` — a failed suspend/resume naming a missing job gets
  its layer-4 fix ("the job finished or was cancelled — decide again
  next tick from a fresh state").
- Docs: `docs/PLANNER.md` (rule 1e), `docs/ACTIONS.md`
  (`suspend_job` / `resume_job`), `catalog.py` NOTES (params,
  constraints, examples for both actions).

### Scope guards (what the rule does NOT do)

- Only `PickupEquipment` is suspended (`EAT_SUSPENDABLE_JOBS`) — the
  only type proven live to hold a dwarf past the eat threshold. Short
  jobs reach a boundary on their own.
- Never suspends a need job (`NEED_JOB_TYPES`: Eat/Drink/Sleep — an
  explicit guard, so even a future edit adding one to the suspendable
  set cannot suspend it). Sleep preempts and Drink serves already;
  suspending Eat would block the meal itself.
- Only fires with food in stock (`eat_now > 0` — edible raw + prepared
  meals, never the legacy food total). With nothing to eat, suspending
  gains no meal, and the dwarf may as well finish the job or gather.
- Only fires for a sane citizen with a current job (idle citizens get
  the Eat check on their own) and never when the last dwarf is insane.
- One unit, one record: a citizen already in the resume map gets no
  second suspension. The live evidence is a SEQUENTIAL chain (5754
  completes, then 5756 is created), so no second PickupEquipment job
  exists while the first is suspended — but see the live-proof watch
  item below if the watch shows otherwise.
- No pause/unpause anywhere (the daemon owns the clock); no eat
  threshold change; no `removeJob`; no dfkit change; no daemon change.

## Thresholds and their justification (live numbers)

| Constant | Value | Live grounding |
|---|---|---|
| `HUNGER_EAT_SUSPEND` | 30,000 | see margin below |
| `HUNGER_EAT_RESUME` | 10,000 | post-meal hunger is ~1,019 (VG-18 V25) |
| `EAT_THRESHOLD` (reference only, never a rule input) | 39,726 | lower of the two live eat observations (run B: 39,726; VG-18 watch: ~40,069) |

Supporting live numbers (VG-18, 2026-11-30, do not re-probe): hunger
rises ~1/tick; a PickupEquipment job takes ~5,000 ticks (job 5754);
the chain held Logem from hunger 40,264 past 43,265 to berserk at
50,885; the starving line in the distress rule is 50,000; the daemon
plans every 30 s wall (`planner_interval`), ~210 game ticks at ~7 FPS;
a failed suspend backs off 180 s wall, ~1,260 ticks, before its retry.

Margin arithmetic for the 30,000 suspend line — 9,726 ticks to the eat
boundary (39,726 − 30,000):

- a full ~5,000-tick PickupEquipment job remainder, plus
- a ~1,000-tick walk to food after Eat fires, plus
- planner latency (~210 ticks per observation gap), plus
- one backoff retry (~1,260 ticks),

with ~2,400 ticks to spare. The margin satisfies the task's stated bar
(a full long job plus the walk to food) AND the suspend mechanism's own
bar (the suspend lands one planner tick after the crossing — the margin
only needs to cover observation + retry, and 9,726 ticks is ~7× that).

Even with the mechanism wholly failing, a dwarf at 30,000 finishing a
full 5,000-tick job reaches a boundary at ~35,000 — still below the eat
threshold — and a job would need to run 20,000 ticks past 30,000 to
reach the 50,000 starving line (no observed job is that long). The walk
to food after Eat fires lands hunger at ~41,000, ~9,000 below starving.

Idle cost is bounded by the job scope: the rule fires only while the
dwarf is mid-PickupEquipment (rare episodes — embark, migrants,
re-equip), not for every job, so the ~8-day idle (30,000 → 39,726)
happens only in the exact configuration that killed Logem in run A.

Resume at 10,000: after eating hunger is ~1,019, so the resume fires
on the next planner tick after the meal. The 20,000-tick dead band
(30,000 suspend / 10,000 resume) means no flapping — a resumed dwarf
needs 20,000 more ticks of hunger to re-trigger, by which time the job
is done or he has eaten again.

## Files changed

| File | Change |
|---|---|
| `src/dfagent_harness/lua/act_job_suspend.lua` | NEW — set/clear `job.flags.suspend` by job id (list walk, guard 100000, same as `jobs.lua`); missing job is a precondition, bad types are errors |
| `src/dfagent_harness/survival.py` | NEW `eat_boundary_actions()` + `HUNGER_EAT_SUSPEND` / `HUNGER_EAT_RESUME` / `EAT_THRESHOLD` / `EAT_SUSPENDABLE_JOBS` / `NEED_JOB_TYPES` (all exported) |
| `src/dfagent_harness/actions.py` | NEW `suspend_job` / `resume_job` (+ shared `_set_job_suspended`, jobs-section read-back verification); registered in `ACTIONS` and `__all__` |
| `src/dfagent_harness/planner.py` | NEW rule 1e in `decide()` (+ `eat_suspended` param); NEW `Planner._eat_suspended` map, `_prune_eat_suspended()`, map update in `tick()`, `eat_suspended_jobs` in `status()` |
| `src/dfagent_harness/postcondition.py` | NEW `_check_suspend_job` / `_check_resume_job` (shared `_check_job_suspended`), registered in `_CHECKS` |
| `src/dfagent_harness/catalog.py` | NEW NOTES entries (params, constraints, examples) for both actions |
| `src/dfagent_harness/suspended_job.py` | R2-3 suggestion text now names `resume_job` (was: "no harness action to unsuspend a job yet") |
| `src/dfagent_harness/diagnose.py` | NEW suspend/resume layer-4 fix branch for a vanished job |
| `docs/PLANNER.md`, `docs/ACTIONS.md` | Rule 1e + the two actions documented |
| `tests/test_lp13_survival.py` | NEW `TestEatBoundary` (live-shape suspend/resume, thresholds, need-job/short-job/no-food/insane guards, per-citizen scope, malformed-input table) |
| `tests/test_planner.py` | NEW `DecideEatBoundaryTests` (rule 1e through `decide()`) + `PlannerEatSuspensionTests` (map record/clear/prune/fail-does-not-record/missing-section-prunes-nothing) |
| `tests/test_actions.py` | NEW `TestSuspendResumeJob` (FakeGame `act_job_suspend.lua` simulation incl. a `suspend_noop` read-back trap, idempotency, missing-job precondition, malformed job/unit id tables); `act_job_suspend.lua` added to the FakeClient marker list |
| `tests/test_postcondition.py` | NEW `TestSuspendResume` (pass/fail/unverifiable/malformed) + `ACTION_KWARGS` entries for both actions |

## Verification (offline, in this worktree)

Exact AGENTS.md invocation (the worktree has no `.venv` of its own;
the main repo's venv was used — the tests self-insert the worktree's
`src` on `sys.path`, so they test worktree code):

```
~/workspace/df-agent-harness/.venv/bin/python -m pytest tests/ -q \
  --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

- Baseline (before changes, same invocation): **2911 passed, 2
  skipped, 13 deselected, 394 subtests passed**.
- After changes: **2956 passed, 2 skipped, 13 deselected, 434
  subtests passed** (baseline 2911 → +45 new tests: the eat-boundary
  rule, the two actions, the postcondition checks, the catalog
  entries, and the prune-guard test).
- `ruff check src tests scripts`: **clean** (`All checks passed!`).
- New Lua helper is covered by `TestLuaHelpersSyntax` (globs every
  `*.lua` in the lua dir; no `#` comment lines).

### Fail-without-fix evidence (TDD red, before implementation)

New tests written first, run against the pre-fix code:

- `test_lp13_survival.py`: collection error — `ImportError: cannot
  import name 'HUNGER_EAT_RESUME'` (the new names did not exist).
- `test_planner.py` + `test_actions.py` (new classes only):
  **27 failed, 6 passed** — the 6 passes were the negative tests
  (no-suspend-when-fed etc.), which pass vacuously without the rule;
  every positive test (suspend fires, resume fires, map recorded,
  flag flips) failed.
- The two coverage gates then failed on the implementation pass until
  the catalog NOTES entries and the postcondition checks landed
  (`test_every_action_has_an_example`,
  `test_every_action_has_a_check`) — the gates caught the missing
  pieces, which is what they are for.

### Pre-push self-review gate (done, findings fixed)

Read the full diff as a critic before committing; two findings, both
fixed in this commit:

1. `_prune_eat_suspended` dropped records when the jobs section was
   missing (a failed collect read as "gone") — contradicting its own
   docstring. Fixed: prune returns early unless both `has_jobs` and
   `has_units` hold; pinned by
   `test_missing_jobs_section_prunes_nothing`.
2. `NEED_JOB_TYPES` was defined but never used. Fixed: it is now an
   explicit guard in `eat_boundary_actions` (a need job is never
   suspended even if a future edit adds its type to the
   suspendable set).
3. The `Planner.__init__` comment wrongly said a fresh suspend
   decision could clear a stale map entry after a daemon restart.
   Fixed: the restart path is the R2-3 diagnosis naming `resume_job`
   for the model.

No other findings: every function taking untrusted input validates
types (`eat_boundary_actions` malformed table, `_set_job_suspended`
job_id/unit validation, postcondition `_require_int`, Lua PARAMS
type checks); error paths end the right thing (missing job =
precondition, flag-not-moved / job-vanished = verification,
transport = transport, never a raise out of `act()`); no duplicated
blocks (one shared `_set_job_suspended`, one shared
`_check_job_suspended`); no stale comments or docs (the three
"no unsuspend action" texts in `suspended_job.py` updated; the
historical line in `docs/integrations/INTEGRATION.md` left alone —
it records R2-3's state at merge, not current state).

## What could NOT be verified offline

- The Lua helper has never run against the real game: `df.global
  .world.jobs.list` walk, `job.flags.suspend` write, and the claim
  that a suspended mid-walk dwarf abandons the job promptly are all
  offline-unproven. The FakeGame only proves the Python plumbing.
- Whether suspending a dwarf mid-PickupEquipment while he carries a
  piece of gear drops the gear harmlessly (expected: the game handles
  it as a normal UI suspend) — live-proof must watch for a dropped
  item or a stuck dwarf.
- The planner tick cadence assumption (~210 game ticks between
  observations at ~7 FPS) is the daemon's configured
  `planner_interval` (30 s) — if the live loop runs slower, the
  margin still holds (9,726 ticks ≈ 46 planner ticks), but the
  live-proof should note the observed tick gap.
- The sequential-chain assumption behind the one-record map: if the
  game ever holds TWO PickupEquipment jobs for one dwarf at once,
  the second is not suspended while the first is pending (see the
  live-proof watch item below).

## Live-proof bar (coordinator, after merge)

Controlled loop resume with the watch running (the VG-18 watch shape).
The loop resumes ONLY after this fix is gated, merged, and live-proved
(VG-23 is the loop-resume condition).

1. Resume the loop on the main fort (Logem the sole citizen, hunger
   wherever it stands). Watch for a `suspend_job` decision in the
   journal when his hunger crosses 30,000 mid-PickupEquipment:
   the decision must name the job id, the hunger, and the food stock.
2. Confirm the suspend lands in the game: the job's `suspend` flag
   reads set (jobs section), Logem goes idle (no current job), and
   the R2-3 diagnosis names the job once as cause `suspended` with
   the `resume_job` suggestion.
3. Confirm he eats: at hunger ~39.7k the Eat job fires, he walks to
   food and eats — hunger must drop to ~1,000, well below berserk
   (50,885). Either the job was suspended at the threshold and he
   ate, or he ate at a boundary with hunger well below berserk.
4. Confirm the resume lands: a `resume_job` decision fires on the
   next planner tick after the meal, the flag reads clear, and Logem
   retakes the PickupEquipment job (or the next chain link).
5. Confirm the loop stays stable afterwards: no suspend/resume
   flapping (at most one suspend per hunger cycle — the 20,000-tick
   dead band), no stuck `eat_suspended_jobs` count in planner
   status, no R2-3 diagnosis left open for the job, and the fort
   continues (gather/brew/cook rules still fire; the dig-held and
   stress-protocol rules are untouched by this change).
6. Watch items (report, do not block unless they bite):
   - If Logem takes a SECOND PickupEquipment job while the first is
     suspended, the one-record map must become unit → [jobs]
     (see "Scope guards" above).
   - If a suspended-while-carrying dwarf drops gear somewhere odd,
     note where; the job must still resume cleanly.
   - If the daemon restarts mid-episode, the map is lost: the job
     stays suspended until the model resumes it via the R2-3
     diagnosis — verify that path works rather than leaving the job
     stuck.
   - If a suspend fails (transport), the retry must land within one
     backoff (~1,260 ticks) and still beat the eat threshold.

On success, close VG-23 in the gap register with the journal
decision ids, the suspend/resume ticks, and the hunger numbers
(suspend hunger, eat hunger, post-meal hunger) cited as proof.
