# PROOF — edem-suspend-never-resume (run-review item 6)

Branch `track/edem-suspend-never-resume`. Scratch triple
display :114 / DFHack RPC 5014 / daemon HTTP 8798. The live
daemon/fort (S2, :99/5000/8766) was never touched. The live
S2 journal evidence below is read-only (a backup copy queried
via sqlite3); the diagnosis numbers are from that journal.

## The bug (live S2, 2026-12-06)

Edëm Ulzesttulon (unit #947) on PickupEquipment job #15471 was
suspended 11 times, all ok=1 — decision 2629 (tick 15410, job
#15495, hunger 49470) plus decisions 2644–2881 (tick 11780, job
#15471, hunger 45840, 16:01:30–18:33:20 UTC). Every suspend
reason reads the SAME frozen snapshot (tick 11780, hunger
45840): the game sat paused while the daemon kept ticking
(5 restarts, ~19 min apart). 0 `resume_job` decisions for Edëm
/ #15471 ever (all 17 live `resume_job` rows are LLM brew-job
resumes). `job_stuck` flagged #15471 twice ("suspended after 0
ticks — a suspended job never runs until it is resumed").
`eat_suspended_pruned` dropped #15471 as "gone from the jobs
list" on 4 restarts. Edëm now (world.db): alive, idle, hunger
59061 (starving line 50000), no meal in the recorded window.

Root causes (two):
1. The suspend branch never checked the job's suspend flag — the
   only guard against a second suspend was the in-memory map
   (`uid in eat_suspended`). Re-suspending an already-suspended
   job verifies ok=1 (a no-op) and journals as a fresh suspend.
2. The resume depends on that in-memory map, which restarts wipe.
   The resume branch keys ONLY on map membership, so after a
   restart there is no resume — even though the game state still
   names the job.

## The fix (3 parts)

- Fix 1 (`survival.eat_boundary_actions`, suspend branch): skip
  the suspend when the dwarf's current job is already suspended
  (flag set in the jobs list, key `suspend` or `suspended`).
  A job absent from the jobs list (or a malformed list) does
  NOT skip — the action itself fails its precondition loudly
  then (pinned by
  `test_malformed_jobs_list_blocks_resume_not_suspend`).
- Fix 2 (`survival.eat_boundary_actions`, resume branch):
  re-adopt from game state. A dwarf NOT in the map whose current
  job is a suspendable type, suspended, and hunger < 10000
  (HUNGER_EAT_RESUME) gets a `resume_job` (same shape/goal_key
  `needs:eat-resume:{uid}`). Checked AFTER the VG-34
  `other`-rule skip. Never fires for non-suspendable types
  (e.g. suspended CustomReaction) or while still hungry.
- Fix 3 (`planner.Journal.eat_suspend_history` + `Planner`
  construction + `survival.rebuild_eat_suspended`): rebuild
  `_eat_suspended` at Planner construction from the durable
  journal (replay oldest→newest by id; ok==1 suspend sets,
  ok==1 resume pops; malformed rows skipped, never raised).
  A journal failure rebuilds to an empty map, never kills
  startup.

## Baseline — live on scratch (before the fix)

Scratch fort, clean base `region2-00125-04-01`, rule decider.
Mestthos Zassezuk (#5412, the only HERBALIST holder) on a far
gather (box [150,30,175,191,60,175], 42 shrubs; later NE+SE
boxes for 257 more jobs). The daemon suspended his gathers:

| decision | tick | dwarf | job | ok |
|---|---|---|---|---|
| 99 | 182189 | Mestthos #5412 | GatherPlants #364 | 1 |
| 112 | 212103 | Litast #1700 | GatherPlants #235 | 1 |
| 126 | 221279 | Litast #1700 | GatherPlants (new) | 1 |
| 127 | 221279 | Zasit #1714 | GatherPlants (new) | 1 |
| 132 | 226210 | Litast #1700 | GatherPlants (new) | 1 |
| 133 | 226210 | Zasit #1714 | GatherPlants (new) | 1 |

The restart re-suspend is live in this table: Litast was
suspended at 212103 (decision 112, daemon 3637724), the daemon
was SIGKILLed and restarted (3675809) at ~22:25 UTC, and the
new daemon suspended Litast AGAIN at 221279 (decision 126)
and 226210 (decision 132) — the map was wiped, so the guard
was gone. That is the bug, reproduced on scratch.

GatherPlants finding (changes the vehicle): suspended job
#364 (decision 99, tick 182189) had VANISHED from the jobs
list by tick 191304 (suspended count 0; 94 GatherPlants jobs
remain). The game cancels a suspended gather, so there is
nothing to resume and no `job_stuck` — the prune is the
correct outcome for gathers. The live bug is
PickupEquipment-shaped (job #15471 PERSISTED suspended).
No PickupEquipment job and no haul job appeared in this
scratch fort in ~3 h of play (migrants arrive at hunger ~0,
so their ~5000-tick PickupEquipment never meets hunger
30000; the non-herbalists were idle or on short jobs at
their 30000 crossings). A persisting-job live resume is
therefore NOT demonstrated here — see "Honest gaps".

## Fixed — live on scratch (after the fix)

The checkpoint `presuspend-save/` (tick ~177821, Mestthos
SLEEPING, hunger 27832) was restored and the fixed daemon
started (pid 3716872, then 3729637 after a restart).

- Fresh suspend on fixed code: decision 239, tick 196921,
  `suspend GatherPlants so Mestthos Zassezuk can eat`,
  job #374, unit #5412, ok=1.
- Restart test (Fix 3): the daemon was stopped cleanly
  (tick 7 done 23:15:09, game tick 213118; `dfh daemon:
  stopped` 23:15:21) and restarted (pid 3729637, loop
  resumed). Its tick 1 (23:17:00, game tick 214832, 7
  decisions, 2 ok) contains NO re-suspend for Mestthos —
  he is in the map rebuilt from the journal (decision 239),
  so the suspend branch skipped him. On baseline the same
  restart produced a re-suspend (Litast 112 → 126 → 132
  above). Fix 3 works live.
- Resume via the rebuild (decision 221, tick 181185,
  `resume GatherPlants for Litast Aknûnònul (fed)`,
  job #391, unit #1700, ok=1): fired through the journal
  rebuild — BUT the job id came from the pre-restore journal
  (the checkpoint rewinds the game state while the journal
  keeps the old run's rows), so the job identity is
  confounded by the save restore. It is NOT claimed as a
  clean resume proof; it shows the rebuild path fires, and
  it exposes the rebuild+restore interaction (see gaps).

## Tests + suite

- New tests (TDD, red confirmed on baseline first):
  `tests/test_lp13_survival.py` TestEatBoundary — 7 new
  (2 Fix-1, 1 Fix-2 re-adopt, 4 Fix-2 guards); baseline
  `-k "already_suspended or readopt"`: 4 failed, 3 passed.
  After the fix: **9 passed** (the 7 new + 2 matching
  pre-existing).
  `tests/test_planner.py` PlannerEatSuspensionTests +
  JournalDecisionLogTests — 8 new (6 rebuild, 2
  `eat_suspend_history`); baseline `-k "rebuild or
  eat_suspend_history"`: 8 failed, 5 passed. After the fix:
  **9 passed, 4 subtests passed**.
- Full offline suite, exact AGENTS.md invocation:
  **7260 passed, 2 skipped, 13 deselected, 1605 subtests
  passed in 247.12 s**, plus `tests/test_teardown_scratch.py`
  **29 passed, 27 subtests passed** (re-run with the scratch
  daemon down). The single failure in the full run was
  `test_teardown_stops_all_three`, an environmental port
  collision: the test uses HTTP 8798, which this track's live
  scratch daemon held at the time. With the daemon down the
  test passes (1 passed in 0.71 s); it is not a regression.
- Ruff: `ruff check src scripts tests` — **All checks
  passed!** (`ruff format` is not enforced in this repo:
  untouched `daemon.py` also "would be reformatted".)

## Environment notes (not this track's bug)

- FIVE DF SIGABRT crashes on this stack (13:40, 13:47,
  14:03, 14:39, 15:17 PST 2026-12-06), part of a
  machine-wide crash storm (6 DFs in ~36 min, incl. the
  crash-cluster track's own DF and the live S2 DF at 14:29
  PST). The live-df-crash-cluster track owns it. The free
  run (daemon stopped, game unpaused, only Lua tick reads)
  survived the migrant wave (ticks 116664–120500) with no
  crash; the 4th run's DF survived ~34 min (ticks
  101323–239621).
- Daemon wedge (once): after tick 1 the planner never
  ticked again (busy=true, 3+ min, SIGTERM ignored — main
  thread stuck in tick 2). Likely starved by dense manual
  full collects + watch polls on the unfair RLock
  (the mechanism the planner-first-tick-deadlock track
  proved). SIGKILL was needed. Lesson applied: during the
  scenario, NO manual full collects and NO watch polls —
  journal sqlite reads + lightweight Lua reads only.
- `scratch_client.py act` is stale (POSTs `/v1/act`, 404);
  the real endpoint is `POST /v1/actions/{name}` with the
  kwargs dict as the body. Used direct calls instead.
- Checkpoint drink was 7 (GUARD 2 failed on the restore) —
  the fort is drink-tight; the daemon's brew rule handles
  it. Not this track.

## Honest gaps

- No persisting-job live resume. The fix's resume path for
  a job that stays suspended (PickupEquipment, the live
  shape) is proven at unit level (Fix 2 re-adopt + Fix 3
  rebuild tests, live-grounded values: Edëm hunger 45840,
  job 15471, post-meal hunger 1019) and motivated by the
  live S2 journal, but NOT demonstrated live on scratch —
  the scratch fort produced only gathers (which vanish when
  suspended) and no haul/PickupEquipment at hunger >= 30000.
  A follow-up needs a PickupEquipment trigger (migrant
  re-equip or a squad assignment — the harness has no squad
  action) or a proven-persisting haul.
- Fix 1's live demo needs the frozen-snapshot condition
  (game paused, daemon ticking on a stale state) — the live
  Edëm shape. Not reproduced on scratch (the daemon's tick
  unpauses the game, so the state does not freeze across
  ticks). Unit-tested.
- Chain gap (finding, out of scope): the single-record map
  lets a dwarf take a NEW long job after the first suspend
  and keep working past the eat line — Mestthos reached
  hunger 44722 while chaining gathers (decision 99
  suspended #364; he took #265 and kept going). The VG-35
  construction rule already re-suspends each new link (unit
  -> SET); the eat rule does not. Worth a follow-up, not
  this fix.
- Rebuild + save-restore interaction: after a save restore
  rewinds the game, the journal's job ids are stale and the
  rebuild can resume a job that was never suspended in the
  rewound state (decision 221 above). The normal restart
  case (no restore) is consistent — the journal and the game
  advance together. The `resume_job` action returns ok=1
  when clearing an already-clear flag; a flag-set
  precondition on resume would close this. Not changed
  here (out of scope).

## Teardown verification

`scripts/teardown_scratch.py teardown --stack
/home/mikey/urist/scratch/edem-suspend-never-resume/stack.json`,
2026-12-06 ~23:30 UTC. Daemon pid 3729637 already gone
(stopped cleanly before the push), DF pid 3716102 already
gone (5th SIGABRT, 15:17 PST), Xvfb pid 3147072 SIGTERMed
and exited. `teardown_scratch.py check` exit 0: "stack
'edem-suspend-never-resume' is DOWN (all pids gone, ports
free)". Display :114, RPC 5014, daemon HTTP 8798 all free.
No files deleted (teardown stops processes only); the
scratch DF tree, state dir (journal.db), and
presuspend-save/ checkpoint remain in place.
