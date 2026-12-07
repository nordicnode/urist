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
  live: PROVEN third session — decision 187, tick 201138,
  resume #518 for Ingish ok=1 after a daemon restart with
  no restore, via re-adoption; see "Fixed" below.)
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

## Baseline — live on scratch, second session (2026-12-06 20:52–21:22 PST)

Second successor, live-proof leg. Baseline worktree
`/home/mikey/urist-worktrees/edem-baseline` (detached
`85d6bf4`, no fix), fresh state dir `state-baseline/`,
scratch triple :117/5017/8801. Restored
`presuspend-save/` (tick 162104, date 125-05-24, 15
citizens, 0 jobs). Daemon started 20:52:48 PST (pid
4053939). Planner ticks 1–15 done (game tick 162104 →
220700); tick 16 was in progress when the liaison
meeting hit (see "Blocked").

- Staged batch (deviation, disclosed): the natural
  planner gather batches are 10–14 jobs, consumed in
  ~13,000 ticks — they cannot sustain the ~29,000-tick
  fed→suspend gap, so the suspend/rebuild/resume would
  never line up. Staged a large batch via the daemon API
  (`designate_gather`, 8 boxes on z175/z176, ~433 jobs).
  The suspend/rebuild/resume remain planner-driven and
  real; only the job supply was staged. The edem run's
  vehicle was likewise a large batch (257+ jobs).
- ok=1 suspends (baseline journal, `decisions` table):
  21 (tick 172687, Mestthos #5412 #205), 22 (172687,
  Litast #1700 #301), 30 (177612, Litast #238), 31
  (177612, Ingish #1690 #317), 40 (181421, Mestthos
  #323), 41 (181421, Litast #257), 51 (185134, Mestthos
  #635), 57 (189201, #600 already gone), 58 (189201, #524
  already gone), 97 (219759, Litast #490). Decisions
  57/58 are the stale-suspend already-gone shape (no map
  entry). Every suspended gather was pruned as gone
  within one planner tick (events 74, 75, 97, 98, 101,
  102, 106, 158 — "gone from the jobs list — dropped
  from the resume map"), including #490 (suspended
  219759, pruned 220700). The
  gather-vanishes-when-suspended shape is confirmed on
  baseline code.
- Chain gap observed live: after a suspend the gatherer
  takes a NEW gather job immediately instead of eating
  (Mestthos 43739 on #631 at tick 185062; Litast 44891
  on #283; Ber 38191 on #632; Ingish 39191 on #533) —
  hunger rises monotonically past the eat line while
  work is available. Unmarking the big z175 box removed
  250 shrubs but left 116 jobs (the game does not remove
  dispatched jobs). The chain broke only when the pool
  shrank: gatherers ate at ~tick 193,000–198,560 (Ber
  689, Ingish 3640, Mestthos 6471 at tick 198560).
- Checkpoint `checkpoint-baseline/` taken 21:10 PST
  (game tick 201138, date 125-06-28; dated backup
  `region2-00125-04-01-00125-06-28`; quicksave verified
  landed). Taken with the loop paused first (game
  frozen) — and the quicksave works while paused.
  Frozen state: Ber #1709 hunger 3269 (Sleep #673),
  Ingish #1690 hunger 6220 (GatherPlants #518),
  Mestthos #5412 hunger 9051 (GatherPlants #520),
  Litast #1700 hunger 14169 (#567); 150 jobs (148
  gathers), 0 suspended, 3 fed (<10000). This is the
  correct rewind-target shape: fed dwarves on jobs that
  exist with the flag clear.
- Why no ticket before the meeting: the fed dwarves'
  suspends are all past the liaison (hunger rises
  ~1/tick; Mestthos 9051 → 30000 at tick ~222,087;
  Ingish 6220 → ~224,918; Ber 3269 → ~227,869; the
  liaison arrives ~221,371). The only pre-meeting
  suspend was Litast's #490 at tick 219759 — but Litast
  was at hunger 14169 at the checkpoint (not fed), so a
  restore would not resume him. The checkpoint batch
  (148 jobs) is consumed at ~7/1,000 ticks, so it would
  also run out before the fed suspends. Near-miss by
  ~700 ticks (Mestthos's suspend vs the liaison).
- Proof-script fix: `checkpoint.py` had the same argv
  off-by-one as `snapshot.py`/`checkpoint_watch.py`
  (read `argv[1]`/`argv[2]` but `main` receives
  `sys.argv[1:]`, so a two-arg call read the dest as the
  state dir and failed with FileNotFoundError). Fixed to
  `argv[0]`/`argv[1]`; the checkpoint above used the
  fixed script. Proof-dir only, no src change; the suite
  numbers below stand.

## Baseline — live on scratch, third session: the phantom (2026-12-06 21:44-22:19 PST)

Third successor, live-proof leg, re-scoped by the coordinator
(see the re-scope note at the end of "Blocked"): the liaison
meeting is handled by the daemon's own built-in topicmeeting
dismissal — designed behavior, not a player choice — so the
run goes THROUGH the meeting and waits out the stall
(bounded: 20 minutes from a refusal).

- Restored `checkpoint-baseline/` (tick 201138) via
  `start_scratch.py --save-src checkpoint-baseline` 21:44
  PST. Snapshot `snap-restore2.json` confirms the
  checkpoint exactly: 15 citizens, 153 jobs (148 gathers),
  0 suspended, fed Ber #1709 3269 (Sleep #673), Ingish
  #1690 6220 (#518), Mestthos #5412 9051 (#520); Litast
  #1700 14169 (#567). GUARD 2 fails (drink 0) — the
  checkpoint's real state (see the second session's note);
  the daemon brews its way out (decision 115, tick 2:
  brew x2 ok=1). The first-leg suspend targets #205 / #301 /
  #238 / #317 / #323 / #257 / #635 are all GONE from the
  rewound game (they vanished when suspended) — only #490
  survives in the checkpoint jobs list, so the phantom has
  to come from the new forward run's suspends.
- Staged batch (deviation, disclosed): 8 `designate_gather`
  boxes on z175/z176 via the daemon API, marking all
  unmarked shrubs the diag reported (95 on z175 + 77 on
  z176 = 172). They yielded ~148 new jobs (some shrubs dead
  or already jobbed): pool 148 -> 296 gathers (snapshot
  `snap-stage1.json`, tick 209773). The task's "~400+" was
  not reachable — the shrub supply on those levels caps at
  ~319 (diag total 210 + 109). The 296-job pool sustained
  the run to tick 238444 with jobs to spare; the suspends
  all landed.
- Baseline daemon started 21:44 PST (pid 4104612,
  edem-baseline worktree, detached 85d6bf4), state
  `state-baseline/` (journal NOT rewound). Ticks 1-9 ran
  (game tick 201138 -> 238444). ok=1 suspends, this run:
  133 (tick 224902, Mestthos #5412 #892), 143 (229137,
  Mestthos #849), 144 (229137, Ingish #1690 #873), 153
  (233649, Litast #1700 #493), 154 (233649, Ingish #732),
  161 (235340, Litast #496), 162 (235340, Ingish #428),
  167 (238444, Ingish #470). Ber #1709 never suspended —
  deferred 3x by the survival budget cap (2/tick;
  decisions 136, 146, 156) while Litast / Ingish /
  Mestthos took the slots. The gather-vanishes prune fired
  for every suspended job within a tick (events 248,
  258-260, 274-275, 287-288).
- Suspend suppression, second live manifestation of the
  bug: tick 4 (collect 220849) contains NO suspend for
  Litast although his hunger was ~33880 (past the 30000
  line), he was on suspendable GatherPlants #805, and food
  was in stock. The journal rebuild had pre-loaded the map
  with the stale entry Litast -> #490 (decision 97, tick
  219759 — a suspend from the future relative to the
  rewound game), and the suspend branch skips a citizen
  already in the map. The stale entry blocked his
  legitimate suspend until #490 vanished (pruned event
  258, tick 233649), after which he suspended #493 (tick
  7) and #496 (tick 8). So the stale map entry both
  fabricates resumes AND suppresses real suspends.
- The meeting, waited out per the re-scope: textviewer
  06:01:50 UTC ("dismissed textviewer dialog
  programmatically", event 237), topicmeeting 06:02:20
  (event 238, "liaison meeting resolved"), bye textviewer
  06:02:50 (event 239). NO 'meeting' focus refusal fired
  in this run — the built-in topicmeeting dismissal
  resolved the meeting before the meeting screen appeared
  as a blocking focus. Tick 5 done 06:05:13 UTC (game tick
  224902), ~4 min after the textviewer appeared. The
  20-minute bound was never approached.
- Journal frozen for the A/B: `state-baseline/` copied to
  `state-baseline-pre-rewind/` at decision 168 / event 292
  (verified identical maxima). Latest ok=1 suspends at the
  freeze: Mestthos -> #849 (dec 143, staged — gone after
  rewind), Ingish -> #470 (dec 167, CHECKPOINT job, flag
  clear), Litast -> #496 (dec 161, CHECKPOINT job, flag
  clear). Ber: no suspend row.
- REWIND + restart (baseline): restored
  `checkpoint-baseline/` again, restarted the baseline
  daemon on `state-baseline/` (pid 4135880). Tick 1 done
  06:17:15 UTC, game tick 201138. The rebuild replayed
  the suspend rows; the prune dropped ONLY the gone job
  (event 309: "#849 for unit #5412 is gone from the jobs
  list") and KEPT the present-but-unsuspended entries
  (#470, #496 — no prune events for them). Then the
  phantom fired:
  - **Decision 174, tick 201138: `resume_job`,
    goal `needs:eat-resume:1690`, ok=1, "job #470
    (GatherPlants) resumed for unit #1690".**
  Ingish was fed (hunger 6220) and on #518 in the rewound
  game; he never suspended #470 there — #470's suspend
  row (decision 167, tick 238444) came from a future the
  game no longer has. This is the decision-221 shape,
  reproduced live on baseline code. Tick 2 (decisions
  176-182) fired no further resume.
- Direct-call shape, baseline: `resume_job` on a live
  unsuspended job via the API (Mestthos #5412, job #454,
  GatherPlants, tick 208325) returned **ok=true**,
  "job #454 (GatherPlants) resumed for unit #5412", with
  before.suspend=false and after.suspend=false — success
  for doing nothing. (A first attempt on Ber #419 hit the
  missing-job precondition instead — the job finished
  between the snapshot and the call; retried on a live
  job.)

## Fixed — live on scratch, third session (2026-12-06 22:20-22:32 PST)

Same journal, same checkpoint, fixed code only. The fixed
daemon ran on `state-fixed/`, a copy of the frozen journal
(`state-baseline-pre-rewind/`, decision 168 / event 292 —
exactly the input the baseline restart saw; the baseline
phase's phantom resume row, decision 174, is NOT in it,
so the comparison is not vacuous). Two runs, both on the
track worktree (b8e0cb7):

- Run 1 — rewind + restart: restored
  `checkpoint-baseline/`, started the fixed daemon (pid
  4142199). Tick 1 done 06:23:54 UTC, game tick 201138.
  The prune dropped all three stale entries:
  - Event 311: "#849 for unit #5412 is gone from the
    jobs list" (gone-job drop, same as baseline).
  - Event 312: "#496 for unit #1700 is **not suspended
    in the game state** — dropped from the resume map".
  - Event 313: "#470 for unit #1690 is **not suspended
    in the game state** — dropped from the resume map".
  Tick 1 decisions 169-174 (log, stockpile, farm, brew,
  still, dig) contain **NO resume_job** — the phantom did
  not fire. The prune's "not suspended" drop is the fix
  working live.
- Direct-call precondition, fixed: `resume_job` on a live
  unsuspended job via the API (Ber #1709, job #428,
  GatherPlants — game frozen by pausing the loop first,
  so the job could not finish mid-call) returned
  **ok=false**, error_kind "precondition": "job #428 is
  not suspended (its suspend flag is already clear — it
  was never suspended in this game state, or it was
  already resumed) — flag NOT written". Contrast baseline
  above (ok=true, flag untouched either way). (Two earlier
  attempts on the fixed daemon hit the missing-job
  precondition instead — the job finished between the
  snapshot and the call while the game was running; the
  paused-loop attempt is the conclusive one.)
- Run 2 — normal restart, no restore: with the loop
  paused (game frozen at tick 201138), Ingish #1690 (fed,
  hunger 6220, on GatherPlants #518) was suspended
  genuinely via the API: ok=true, before.suspend=false ->
  after.suspend=true, and the snapshot confirms #518's
  flag set with Ingish still attached. The daemon was
  stopped (pid 4148983) and restarted (pid 4149640) on
  the same state dir with NO restore; the loop was
  resumed. Tick 1 done 06:30:17 UTC, game tick 201138:
  - The prune re-fired (events 362-364: #849 gone, #496
    "not suspended", #470 "not suspended").
  - **Decision 187, tick 201138: `resume_job`,
    goal `needs:eat-resume:1690`, ok=1, "job #518
    (GatherPlants) resumed for unit #1690".**
  A genuinely suspended job resumes ok=1 after a daemon
  restart with no restore — via re-adoption (the API
  suspend writes no journal row, so the map held no entry
  for it; the fed dwarf on the attached suspended job is
  the resume path). The same tick pruned the phantom
  entries and resumed the genuine one: the fix
  distinguishes them live.

Note on the normal-restart path: it is the re-adoption
route, not a planner suspend + journal row. A planner
suspend + journal row would be the purer shape, but the
gather-vanishes timing makes it a coin flip (the suspended
job usually leaves the list within one planner tick, before
or around when the dwarf eats — observed for #892, #849,
#493, #732, #496, #428 in the forward run). The
re-adoption route is the one the harness actually uses for
restarts ("Still holds" above), and it is what the fix
must not break — a flag-set precondition that broke it
would have failed this check. It passed.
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

Second session, same blocker, on the baseline run:
2026-12-06 21:22 PST (05:22:06 UTC), during planner tick
16 (last planner tick done: 15 at game tick 220700).
Daemon log 05:21:35: "dismissed topicmeeting dialog
programmatically" + "dialog advance pending: liaison
meeting resolved; the bye textviewer appears once the
game runs — verified next tick; tick skipped". Daemon log
05:22:06: "dismissed textviewer dialog programmatically"
+ "blocking focus 'meeting'; blocking modal 'meeting' is
unknown (focus 'meeting' is not in the dialog allowlist;
no prior tick to compare (first sighting — assumed
blocked, no unpause probe)); refusing to dismiss —
returning as a failure". The daemon's own topicmeeting
dismissal happened before the meeting screen (its
built-in handling, not mine); the meeting screen itself
was refused. Per the brief the track STOPPED: daemon
stopped gracefully 05:22:34 UTC (pid 4053939), scratch
stack torn down (`teardown_scratch.py check` exit 0).
The baseline phantom was NOT demonstrated — no ticket
suspend existed before the meeting (see the second
baseline section). The checkpoint `checkpoint-baseline/`
(tick 201138, fed gatherers) and the baseline journal
(104 decisions, 168 events) are preserved for a resume
after the meeting is handled.

Correction to the predecessor's "Blocked" section above:
the daemon log shows the daemon's topicmeeting handling
resolved the first session's meeting and tick 19 ran at
04:30:34 UTC (game tick 224395) — the meeting stalled
the game ~9 min but did not permanently block it. The
"no planner tick after tick 18" line was written before
that log line was seen. This session nonetheless STOPPED
per the brief's explicit instruction: a game-committing
modal is never chosen for the player, and the STOP
instruction names the meeting, not the topicmeeting
sub-dialog. Whether the daemon's built-in topicmeeting
handling counts as choosing for the player is a question
for the coordinator — it is the daemon's designed
behaviour, and it fired in both sessions before the
meeting screen appeared.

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

### Re-scope (coordinator, 2026-12-06 ~21:37 PST)

The STOP-on-meeting instruction above is SUPERSEDED by the
coordinator's re-scope, recorded in the coordinator log:
the liaison meeting is handled by the DAEMON'S OWN
built-in topicmeeting dismissal — designed behavior, a
DFHack programmatic route, not keystrokes, and not the
track choosing trade terms. Evidence (verified by the
coordinator in the session-1 daemon log): the meeting
stalled the game ~9-11 min but did NOT permanently block
it — 04:19:18 the 'meeting' focus was refused, 04:27:29
tick 18 done (game tick 221371), 04:28:03 "dismissed
topicmeeting dialog programmatically", 04:30:34 tick 19
done with 9 decisions, 4 ok, game tick 224395. The
'meeting' focus refusal is a transient first-sighting
stall; the daemon's topicmeeting handling resolves the
meeting to a farewell (the "bye textviewer"), not a trade
agreement — no trade business is decided. The re-scope:
do NOT stop on the refusal — WAIT IT OUT (bounded: if no
planner tick lands within 20 minutes of the refusal, STOP
and report). Do NOT add 'meeting' to the dialog allowlist,
do NOT dismiss anything by keystroke, do NOT advance any
trade. If Mikey disagrees, he can overturn it.

Observed in the third session (this run): the meeting
resolved WITHOUT a 'meeting' refusal at all — textviewer
06:01:50, topicmeeting 06:02:20, bye textviewer 06:02:50,
tick 5 done 06:05:13 (game tick 224902). The stall was
~4 min. The 20-minute bound was never approached. The
meeting is no longer a blocker for this track.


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

Third session (2026-12-06 ~21:37-22:32 PST): NO src/test
code changed — proof-only (PROOF.md). The suite numbers
above (7392 passed, ruff clean) stand as the offline bar
for the branch tip; no re-run was needed.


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

Second session teardown: `scripts/teardown_scratch.py
teardown --stack
/home/mikey/urist/scratch/edem-rebuild-restore/stack.json`,
2026-12-06 ~21:24 PST. The stack.json was re-recorded
first with the current pids (the on-disk one held the
predecessor's stale pids). Daemon pid 4053939 already
stopped gracefully (05:22:34 UTC); DF pid 4053278
SIGKILLed; Xvfb pid 4053265 SIGTERMed, exited.
`teardown_scratch.py check` exit 0: "stack
'edem-rebuild-restore' is DOWN (all pids gone, ports
free)". Display :117, RPC 5017, daemon HTTP 8801 all
free (0 listeners). No files deleted; the scratch DF
tree, `state-baseline/` (journal.db), `state-fixed/`,
`checkpoint-baseline/`, and `presuspend-save/` remain in
place for a resume.

Third session teardown: `scripts/teardown_scratch.py
teardown --stack
/home/mikey/urist/scratch/edem-rebuild-restore/stack.json`,
2026-12-06 ~22:32 PST. Daemon pid 4149640 stopped
gracefully (06:32:10 UTC); DF pid 4148009 SIGKILLed; Xvfb
pid 4103248 SIGTERMed, exited.
`teardown_scratch.py check` exit 0: "stack
'edem-rebuild-restore' is DOWN (all pids gone, ports
free)". Display :117, RPC 5017, daemon HTTP 8801 all
free. (Teardown refused once first: the recorded DF pid
4147998 was the `dfhack` launcher, not the `Dwarf_Fortress`
binary — re-recorded with the binary pid 4148009, then
it worked.) No files deleted; the scratch DF tree,
`state-baseline/`, `state-baseline-pre-rewind/`,
`state-fixed/`, `checkpoint-baseline/`, and
`presuspend-save/` remain in place.


## Honest gaps

- The live before/after is now PROVEN (third session):
  baseline phantom decision 174 (resume #470 for Ingish,
  ok=1) and fixed prune events 312/313 ("not suspended")
  with no phantom resume, on the same journal and the same
  checkpoint; plus the direct-call pair (baseline ok=1 on
  a clear flag vs fixed fail-closed) and the normal-restart
  live check (decision 187, resume #518 ok=1 after a
  restart with no restore). The unit tests, suite, and ruff
  stand; the uniform bar's live leg is met. The track may
  merge on this evidence (coordinator's call).
- Remaining gaps / honest notes:
  - Ber #1709 never suspended in the forward run
    (deferred 3x by the survival budget cap, 2/tick) —
    so there is no Ber suspend row; not needed for the
    proof (Ingish carried the phantom), but the Ber leg
    of the plan did not land.
  - The normal-restart check used the re-adoption route
    (API suspend, no journal row), not a planner suspend +
    journal row — see the note in the Fixed section. The
    gather-vanishes timing makes the planner route a coin
    flip; the re-adoption route is the restart path the
    harness actually uses.
  - The staged batch was ~148 new jobs (pool 296), not
    ~400+ — the shrub supply on z175/z176 caps at ~319.
    It sufficed (all four fed suspends landed; the pool
    never emptied).
  - Preserved for the record: `state-baseline/` (journal
    through decision 182, event 320 — the baseline
    phantom run), `state-baseline-pre-rewind/` (the frozen
    journal at decision 168 / event 292),
    `state-fixed/` (journal through the fixed runs),
    `checkpoint-baseline/`, snapshots
    `snap-restore2.json`, `snap-stage1.json`,
    `snap-phantom.json`, `snap-stall.json`,
    `snap-suspended.json`, `snap-restart-check.json`,
    `watch-baseline2.log`, `watch-fixed.log`, and the old
    `state/` + `presuspend-save/`.
- Environment notes (not this track's bug): three units
  5595–5597 (the migrant wave, incl. newcomer 5596 at tick
  185512) died with cause unknown ("no history recorded");
  the fort's digging is degraded (decision 196: no miner
  claimed Dig job 318 in 30 s; decision 197: no Dig job
  appeared at the designated tiles in 60 s); 13–14 of 15
  dwarves idle with stone 0 and no gather jobs at the stall.
