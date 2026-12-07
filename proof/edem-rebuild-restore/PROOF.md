# PROOF — edem-rebuild-restore (rebuild + save-restore: a resume must not succeed on a job that was never suspended)

Branch `track/edem-rebuild-restore`. Scratch triple
display :117 / DFHack RPC 5017 / daemon HTTP 8801. The live
daemon/fort (S2, :99/5000/8766) was never touched.

## The gap (live evidence, from the edem PROOF)

Edem PROOF.md, "Rebuild + save-restore interaction": decision
221, tick 181185, `resume GatherPlants for Litast Aknûnònul
(fed)`, job #391, unit #1700, ok=1 — fired through the journal
rebuild, but the job id came from the pre-restore journal (the
checkpoint rewinds the game state while the journal keeps the
old run's rows). The normal restart case (no restore) is
consistent — the journal and the game advance together. The
rewind case is not: a crash recovery rewinds the game ~15 days
while the journal keeps the pre-rewind rows, so the rebuilt map
holds suspends from a future the game no longer has.

## Mechanism (verified in the code)

- `Planner._eat_suspended` is rebuilt at construction by
  `rebuild_eat_suspended` (`survival.py`), replaying journal
  `needs:eat-suspend:<uid>` / `needs:eat-resume:<uid>` rows
  oldest → newest.
- The prune, `_prune_suspended_map` (`planner.py`), dropped
  records whose job or citizen is GONE — but NOT records whose
  job exists and is simply NOT suspended. After a rewind, job
  #391 exists in the rewound game but was never suspended
  there, so the prune kept the stale entry and the resume fired.
- `resume_job` (`_set_job_suspended` in `actions.py`): a
  missing job fails the precondition, but a job that EXISTS
  with an already-clear flag passes the pre-check, the
  flag-clear is a no-op, and the verification (flag reads
  clear) passes — so it returns **ok=1 for doing nothing**.

## The fix (two parts; the choice and why)

1. **Prune (primary, planner-level)** —
   `_prune_suspended_map` (the shared eat/construction body)
   now also drops a record whose job exists but whose suspend
   flag is clear (neither `suspend` nor `suspended` is True).
   A present-but-unsuspended job is not ours in this game
   state — the flag is the game state — exactly like a gone
   job. The phantom resume never fires: no failure, no
   backoff, no ghost-chasing; the drop is journalled like
   every other prune drop. It belongs in the shared body
   because BOTH maps have the same shape: the construction
   resume path also keys on map membership without a flag
   check, so one code path closes both rules. Precedent: the
   VG-35b game-suspended-set prune already prunes to "jobs
   still suspended".
2. **Action precondition (last line)** — `_set_job_suspended`:
   on resume only, a job that exists but whose flag is already
   clear fails closed as a precondition ("not suspended")
   BEFORE any helper call — no flag is written. This closes
   the direct-call shape the prune cannot see: a HAL-posted
   resume with a stale id, or the race where the flag cleared
   between the planner's decision and the action. A failed
   resume backs its goal off at most once: the prune drops the
   stale entry on the next tick, so it never re-fires.

Why not prune-only: a direct call could still lie ok=1.
Why not precondition-only: the planner path would fire, fail,
back off the goal, and re-fire after the backoff (a failed
resume leaves the map untouched) until the job finished.
Why not a rule-level flag check in `eat_boundary_actions`:
the prune runs in tick() on the same state decide() reads,
so a stale entry provably never reaches the rule in the
planner flow — the check would be dead code in production.

Composition with stale-suspend (`0cc3139`): the already-gone
reclassification is suspend-only and writes NO map entry; the
resume side never reclassifies (a vanished job cannot be
resumed). This change touches neither: an ok suspend with
`already_gone` still writes no entry (a non-dict detail reads
as not already-gone), and a failed resume leaves the map
untouched for the prune to drop next tick.

Still holds:
- Re-adoption: only emits resume_job when the flag IS set in
  the snapshot, so the precondition passes. (Unit: re-adopt
  tests unchanged and green.)
- Normal restart (no restore): a genuinely suspended job's
  flag is set, so the prune keeps it and the resume still
  returns ok=1. (Unit: `test_tick_keeps_present_suspended_job`;
  live: NOT run — see "Blocked" below.)
- Suspend stays idempotent (deliberate — edem Fix 1 skips at
  the planner; the stale-suspend already-gone shape is
  unchanged).

## Baseline — live on scratch (before the fix)

NOT REPRODUCED — blocked before the rewind step (see
"Blocked"). What did run, on the scratch stack:

- Stack started 2026-12-06 19:52 PST by the predecessor:
  daemon pid 3987973, DF pid 3970129, Xvfb pid 3970116,
  state `/home/mikey/urist/scratch/edem-rebuild-restore/state`.
  Correction to the handoff: the daemon started AFTER the fix
  commit `88ee03b` (19:29 PST), from the track worktree, so
  the running daemon was on FIXED code, not baseline. A
  baseline phase was never started.
- Clean base `region2-00125-04-01`, rule decider. Two natural
  eat-suspends fired on the fixed daemon: decision 119, tick
  173981, `suspend_job` GatherPlants #197 for unit #5412
  (Mestthos), ok=1; decision 141, tick 188520, `suspend_job`
  GatherPlants #238 for unit #1709, ok=1. Event 247, tick
  192089: `eat_suspended_pruned` — job #238 gone from the
  jobs list (the gather-vanishes-when-suspended shape),
  dropped from the resume map. No resume fired for either
  (both jobs vanished before their dwarf ate).
- Checkpoint `presuspend-save/` taken 19:55 PST (dated
  backup `region2-00125-04-01-00125-05-24`, quicksave verified
  landed by `checkpoint.py`). It predates both suspends and
  the jobs they targeted, so it is NOT a valid rewind target
  for them — the rewind step needs a checkpoint taken after
  the target job exists but before its suspend, which the
  run never reached.

## Fixed — live on scratch (after the fix)

NOT RUN — same blocker. The fixed code did run the whole
session (suspends fired, the gone-job prune fired at event
247), but the rewind + restart comparison was never
executed, so the prune's present-but-unsuspended drop and
the resume precondition were NOT demonstrated live. The
direct-call precondition (resume an unsuspended job) was
also not exercised live — it would have been run after the
planner-phase observation, which never happened.

## Blocked — liaison meeting modal (game-committing, Mikey's call)

2026-12-06 ~20:19 PST (04:19:18 UTC), game tick 221371,
date 125-07-16: the outpost liaison arrived and the game
went to the meeting screen. Journal event 324
(`dialog_dismissed`): textviewer title "The expedition
leader Lòr Mebzuthkin meets with the outpost liaison
Dîshmab Cattentad". Journal event 325 (`dialog_blocked`):
"game on blocking focus 'meeting'; blocking modal
'meeting' is unknown (focus 'meeting' is not in the dialog
allowlist; no prior tick to compare (first sighting —
assumed blocked, no unpause probe)); refusing to dismiss —
returning as a failure". Daemon log, same timestamp:
"blocking focus 'meeting' ... refusing to dismiss".

State since: no planner tick after tick 18 (game tick
221371). Daemon alive (pid 3987973, health ok,
`df_reachable: true`, `busy: true`). Probe 04:25:49 UTC:
tick 221385, paused=false — 14 game ticks in ~6 minutes;
the game is stalled on the meeting screen and the planner
cannot tick while the modal is up. Moldath #2704 sat on Eat
job #316 with hunger 40402 unchanged across the stall.

This is the Urist dialog rule, not a bug in this track: a
game-committing modal must be named and returned as a
failure, never chosen for the player. Dismissing or
advancing the liaison meeting would decide trade business
for the player. The track STOPPED here per the brief — no
workaround, no keystroke, no allowlist change. What unblocks
it: Mikey handles the meeting himself (browser/takeover),
or directs how liaison meetings are to be handled on
scratch runs. Note the meeting will recur on a replay: it
is a seasonal arrival (date ~125-07-16 on this base), so a
restore to `presuspend-save/` (~125-05-24) buys only the
~55,000 ticks until the liaison arrives again.

Procedure notes verified for the successor: pausing the
daemon loop FREEZES the game (probe tick held at 221371
for 60 s while `loop_paused: true`) — so the
checkpoint-after-designate race is winnable by pausing
first, checkpointing, then resuming. The gather vehicle
itself was thin: no new `designate_gather` after decision
135 (tick 184860); the trend rule abstains (food 59.9 days
left, drink 49.0 days left) and the level warn gather needs
`eat_now` ≤ 15 (it hit 15 just before the stall), so the
next suspend was expected via the food-warn gather, not
the trend.

## Tests + suite

- New tests (TDD, red confirmed on baseline first):
  `tests/test_actions.py` TestSuspendResumeJob — 3 new
  (clear-flag resume is a precondition; both flag spellings,
  set and clear). Baseline: 3 failed. After the fix: all pass.
  `tests/test_planner.py` PlannerEatSuspensionTests — 2 new
  (present-but-unsuspended job pruned, journal event names
  "not suspended"; flag-set job kept and resumed);
  PlannerConstructionSuspensionTests — 1 new
  (present-but-unsuspended job drops, flag-set survivor kept).
  Baseline: 2 failed. After the fix: all pass.
  `test_exact_target_suspend_addresses_the_need`: the tick-3
  fixture now uses the post-suspend fresh collect (flag set)
  instead of replaying the pre-suspend state — replaying it
  would model a rewind, where dropping the entry is exactly
  this fix. (First full-suite run caught this: 1 failed; the
  fixture was the unrealistic part, not the prune.)
- Full offline suite, exact AGENTS.md invocation
  (`.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive
  and not TestCatalogLive and not TestDiagnoseLive and not
  TestSitesLive and not TestTasksLive and not TestWikiLive"`):
  **7392 passed, 2 skipped, 13 deselected, 1629 subtests
  passed in 243.02 s** (final run, with `-rs`; an earlier run
  the same evening agreed: 7392 passed, 2 skipped, 1629
  subtests in 232.20 s). The 2 skips are environmental,
  skip-by-design, both gitignored fixtures absent from the
  worktree (worktrees carry neither `third_party/df_47_05`
  nor `saves-clean/`):
  `tests/test_evaluation.py:375` (S0 anchor save not present
  in saves-clean/) and `tests/test_screen_seeds.py:98`
  (stock DF copy absent). Neither is related to this change.
  The predecessor's 7394 passed at `88ee03b` is the same
  suite with those 2 fixture-gated tests passing where the
  fixtures existed; 0 failures in either run.
- Ruff: `ruff check src scripts tests` — **All checks
  passed!** (venv ruff, at the branch tip.)
- Pre-push self-review gate: logged in
  `proof/edem-rebuild-restore/SELF-REVIEW.md` — passed for
  the branch push; not a merge verdict (live leg outstanding).

## Teardown verification

`scripts/teardown_scratch.py teardown --stack
/home/mikey/urist/scratch/edem-rebuild-restore/stack.json`,
2026-12-06 ~20:47 PST. Daemon pid 3987973 SIGTERMed, exited
gracefully; DF pid 3970129 SIGKILLed; Xvfb pid 3970116 SIGTERMed,
exited. `teardown_scratch.py check` exit 0: "stack
'edem-rebuild-restore' is DOWN (all pids gone, ports free)".
Display :117, RPC 5017, daemon HTTP 8801 all free. No files
deleted (teardown stops processes only); the scratch DF tree,
state dir (journal.db), and `presuspend-save/` checkpoint remain
in place for the successor. The background journal watcher was
stopped before teardown. The baseline worktree
`/home/mikey/urist-worktrees/edem-baseline` (detached at
`85d6bf4`, never started) remains in place for the successor's
baseline phase.

## Honest gaps

- The live before/after is UNPROVEN: no baseline phantom
  resume and no fixed prune-drop were demonstrated on the
  scratch fort. The unit tests, suite, and ruff stand; the
  uniform bar's live leg does not. The track must not merge
  on this evidence.
- The normal-restart live check (a genuinely suspended job
  resumes ok=1 after a daemon restart with no restore) is
  also unproven live — unit-covered only
  (`test_tick_keeps_present_suspended_job`).
- Environment notes (not this track's bug): three units
  5595–5597 (the migrant wave, incl. newcomer 5596 at tick
  185512) died with cause unknown ("no history recorded");
  the fort's digging is degraded (decision 196: no miner
  claimed Dig job 318 in 30 s; decision 197: no Dig job
  appeared at the designated tiles in 60 s); 13–14 of 15
  dwarves idle with stone 0 and no gather jobs at the stall.
