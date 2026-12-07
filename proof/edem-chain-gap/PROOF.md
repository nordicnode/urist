# Proof — edem-chain-gap (track/edem-chain-gap)

Branch `track/edem-chain-gap`, tip `8bddf0b` (on `origin/main`
`b53e64e`) plus the prune-docstring fix, PROOF.md, SELF-REVIEW.md,
and the dance/S2 proof scripts (committed together; suite re-run
on the final commit before push). Worktree
`/home/mikey/urist-worktrees/edem-chain-gap`. Scratch stack:
display `:116`, RPC `5016`, daemon HTTP `8800`, scratch dir
`/home/mikey/urist/scratch/edem-chain-gap`. Live stack
(:99 / RPC 5000 / HTTP 8766) never touched.

## The fix

`survival.py` `eat_boundary_actions` and `Planner._eat_suspended`
go unit -> SET of job ids (VG-35 shape, was unit -> one job id).
A still-hungry dwarf already in the map falls through to the
suspend branch, so a NEW suspendable long job he took at the
boundary the first suspend created gets suspended too; once fed,
ALL of his suspended jobs resume, one decision per job id.
`rebuild_eat_suspended` accumulates suspends into the set and
discards just the resumed job. Guard rails kept: closed
`EAT_SUSPENDABLE_JOBS` allowlist, `NEED_JOB_TYPES` and
`EAT_NEVER_SUSPEND_JOBS` never suspended, never re-suspend a job
already in the dwarf's set or whose suspend flag is set, a unit
suspended by another rule is that rule's to resume (VG-34).
Composition with stale-suspend: an ok suspend whose detail says
`already_gone` writes NO map entry — the `_already_gone` guard in
`_finish_action` runs before the `setdefault().add()`, so a
re-suspend landing already-gone adds no ghost entry and does not
clobber the first job's entry (unit test
`test_already_gone_resuspend_keeps_first_job_entry`).

## Baseline chain reproduced (edem checkpoint, Mestthos #5412)

Checkpoint: `/home/mikey/urist/scratch/edem-suspend-never-resume/
presuspend-save` (clean base `region2-00125-04-01`, tick ~177821,
Mestthos SLEEPING, hunger 27832). Loads as 125-06-09, citizens
11, drink 7, food 221, wood 123, paused.

### Fast (FPS_CAP 100), state-baseline

| decision | game tick | job | hunger |
|---|---|---|---|
| 15 | 180899 | GatherPlants #359 | 30910 |
| 23 | 186011 | GatherPlants #333 | 36022 |
| 30 | 189083 | GatherPlants #237 | 39094 |
| 36 | 194657 | GatherPlants #265 | 44668 |

Zasit #1714 chained the same way (#224 -> #257, hunger 44642).
Every new suspend landed only after the previous job vanished
and the prune dropped the record — no re-suspend while a job was
in the map. This reproduces the edem finding (hunger 44722) on
baseline.

### Slow (FPS_CAP 10, see below), state-baseline-slow

Mestthos #351 @180063, then silence at tick 4 (game 180344,
281 ticks after the suspend, #351 still in the jobs list — no
prune fired at that tick) and #348 @182651 after the prune.
Zasit #153 @178133, #223 @180063, #209 @182651. Same mechanism
at live-like speed: the rule stays silent while the old job is
still suspended.

## Fixed runs — same chain, no regression

### Fast, state-fixed

Mestthos #359 @180925, #333 @186019, #237 @189094, #266
@193885, #289 @197435 — every one preceded same-tick by a prune
of the previous job. Zero re-suspends, zero resumes. He DID eat
(watch poll tick 206620: hunger 5631, idle, no job) — by luck of
an idle boundary, not via the fix: the map was empty by then
(all suspended jobs had vanished and been pruned), so no resume
fired.

### Slow, state-fixed-slow

Mestthos #352 @180060, #351 @180368, #363 @182647, #357
@182957. Zasit #153 @178133, #223 @180060, #209 @182647. Zero
re-suspends, zero resumes. The daemon wedged on tick 7 (~18 min,
no "tick 7 done", health `tick_stagnant_seconds` 470, guard not
engaged) and was SIGKILLed; the DF was paused by hand and the
run stopped cleanly. Tight vanish bounds from this run:
#352 suspended 180060, gone by 180368 (<=308 ticks); #363
suspended 182647, gone by 182957 (<=310 ticks).

### Dance run, state-dance (timing-controlled, see below)

Mestthos, 9 suspends, hunger 30178 -> 39890:

| decision | tick | job | hunger |
|---|---|---|---|
| 23 | 180167 | #351 | 30178 |
| 30 | 180401 | #356 | 30412 |
| 37 | 182600 | #363 | 32611 |
| 45 | 182901 | #357 | 32912 |
| 56 | 186287 | #237 | 36298 |
| 67 | 187074 | #229 | 37085 |
| 78 | 187380 | #232 | 37391 |
| 85 | 188252 | #236 | 38263 |
| 93 | 189879 | #240 | 39890 |

Zasit, 6 suspends, hunger 36770 -> 46011 (#153, #223, #209,
#259, #258, #260). Zero re-suspends, zero eat-resume decisions
in the whole run. Every suspend was preceded same-tick by a
prune of the previous job.

## Why the re-suspend never fires live on scratch (measured)

Planner ticks land 300-5000 game ticks apart on scratch
(median ~1500 on the fast runs, ~310-2000 on the slow/dance
runs; ticks take 40-400 s wall). A suspended gather vanishes
<=308-310 ticks after its suspend (tight bounds above: the
dwarf abandons it when he takes a new job, and the game cancels
it within a few hundred ticks). The re-suspend window — the
planner tick landing after the dwarf takes the new job but
before the old job vanishes — is ~50-300 ticks wide. Result:
0 re-suspends in 20+ links across 5 runs (baseline fast/slow,
fixed fast/slow, dance). The fix does not change gather
behaviour — it only adds re-suspends, which never get the chance
to fire — and the chain runs to the meal line exactly as on
baseline (Mestthos 39890, Zasit 46011, past the ~39726 eat line).

The re-suspend and resume-all ARE proven at the rule level by
12 new unit tests with live-grounded fixtures (Mestthos #5412,
the real gather ids and hunger numbers), including
re-suspension accumulating across job types, resume-all once
fed, resume skipping a vanished job but resuming the survivor,
and the already-gone composition. The shape is the VG-35
construction rule's, which DID fire live (PickupEquipment
#5830 -> #5846, ~5000 ticks per job, persisted). The gather
vehicle is what cannot deliver it on scratch, not the rule.

## FPS_CAP 10 does not slow the simulation

`[FPS_CAP:10]` was set in the SCRATCH tree's `data/init/init.txt`
only (main install still `[FPS_CAP:100]`, verified). `df.global.
enabler.fps` reads 10.0 — but that is the PAUSED render rate.
Unpaused, the game still advances ~45 ticks/s (tick 3: 1927
ticks in 43 s). The cap does not limit the simulation under
Xvfb + DFHack RPC. The slow runs' long ticks (357-429 s) are
collect stalls, not a slower game. This is recorded so the next
track does not re-try FPS_CAP as a speed control.

## S2-copy vehicle (state-s2copy)

A read-only copy of the live S2 fort's newest dated backup
(`gen2-region7-00332-0-00338-09-21`, in-game 338-09-21, 51 MB)
was loaded on the scratch stack (`start_scratch_s2.py`; the
live fort was never touched). Loaded: 338-09-21, citizens 26,
drink 433, food 44, paused. Survey at tick 292927: job mix 32
GatherPlants, 3 PlantSeeds, 2 Sleep, 1 each MakeShoes /
MakeArmor / MakePants / PrepareMeal / Fish / CustomReaction —
ZERO PickupEquipment jobs and ZERO haul jobs. Eight dwarves at
hunger >=28850 (Sibrek 77839, Nil 48996, Lor 39742, Zasit
39655, Etur 37585 on PrepareMeal, Mosus 35838, Minkot 29595,
Edem 28850), mostly idle. The run ticked 1-6 (game 292927 ->
293858) with ZERO eat decisions: the idle hungry dwarves ate
while idle instead of taking jobs, and the only mid-job dwarf
was on PrepareMeal (not suspendable). The VG-46 post-reload
unpause flake fired 3 times (Space retry, "cleared it") before
the game started advancing (~310 ticks/tick from tick 4).
Conclusion: the PickupEquipment vehicle does not exist in the
current state of either fort — it is a transient event (a dwarf
equipping), not a steady state. The S2 copy was stopped and the
edem checkpoint reloaded for the dance.

## The timing-controlled dance (state-dance)

Because scratch planner spacing (300-5000 game ticks) is 10-20x
live's (~210), the dance reproduces live's cadence by freezing
the game the moment the dwarf takes a new job, so the daemon's
next tick observes (in map + new job) with the old job still
present. Tools (committed in `proof/edem-chain-gap/`):
`dance_watch.py` (freeze on a journalled suspend),
`dance_burst.py` (unpause, catch the new job, pause atomically
in-DF), `dance_catch.py` (integrated watch + catch).
Three attempts, all three lost the link:
- Attempt 1: `dance_burst.py` had a wrong WORKTREE path
  (`parent.parent` instead of `parent.parent.parent`), so every
  poll errored for the full 120 s timeout while the game ran on;
  job #351 was gone by the check. Fixed, plus a fail-fast guard.
- Attempt 2: `dance_watch.py` triggered on the tick's "done"
  line — too late, because the game advances ~2000 ticks during
  a tick's execution; by the freeze the game was at 182600 and
  #356 was gone. Fixed to trigger on the journalled suspend
  row (loop paused first, so the finishing tick's tail skips
  its unpause).
- Attempt 3 (integrated `dance_catch.py`, persistent RPC
  client): caught the new job #230 at tick 186767, but #237 was
  already gone — the game had advanced 480 ticks between the
  suspend and the catch, and the poll still queues behind the
  daemon's RPC activity. The daemon's poller also unpauses the
  game for its collects, eroding any freeze by ~50-250 ticks
  per collect.
The remaining deterministic route I can see is a DFHack
repeat-util callback on the game thread (no RPC latency), which
I did not build; it is a follow-up, not part of this track. The
dance scripts are committed as evidence of the attempts and for
reuse.

## Already-gone composition

No live occurrence: no re-suspend ever fired, so no
already-gone re-suspend could occur. Covered by unit test
(`test_already_gone_resuspend_keeps_first_job_entry`: preset
legacy int map `{15196: 5754}`, re-suspend landing already-gone
keeps the first job's entry and adds no ghost entry) and by the
shared `_already_gone` guard in `_finish_action`, which runs
before any map write.

## Suite, ruff, self-review

- Full offline suite (exact AGENTS.md invocation) on the code
  tip `8bddf0b`: **7399 passed, 2 skipped, 13 deselected, 1631
  subtests passed in 234.59 s** (base `0cc3139` was 7348; +12
  new tests, +39 from the stuck-brew merge in between). Re-run
  on the final commit before push.
- Targeted `tests/test_lp13_survival.py tests/test_planner.py`
  after the docstring fix: 602 passed, 304 subtests passed.
- Ruff (`ruff check src scripts tests`): all checks passed.
- Pre-push self-review: `proof/edem-chain-gap/SELF-REVIEW.md`
  (one stale docstring found and fixed; no logic defects).

## Honest gaps

- The re-suspend firing and the resume-all are NOT demonstrated
  live on scratch. The reason is measured (gather vanish
  <=310 ticks vs planner spacing 300-5000; 0 in 20+ links;
  the dance defeated by RPC latency + poller erosion), not
  assumed. They are proven at the rule level (12 unit tests,
  live-grounded) and by the VG-35 construction precedent.
  What would demonstrate them live: a PickupEquipment vehicle
  (a fort state where a dwarf chains PickupEquipment at hunger
  >=30000 — absent from both forts' current state), a live-fort
  demonstration via the coordinator, or the in-DF callback
  follow-up above.
- The slow-tick stall (ticks 2/4 taking 357-429 s, game
  advancing ~300 ticks in 6-7 min) is unestablished in cause
  (CPU contention with other tracks' scratch DFs + the live
  fort is the leading suspicion; the same game ticks were slow
  in both slow runs, so it is game-state-dependent, not random).
- `scratch_client.py snapshot` returns empty (`tick=None`);
  unused — journal + dfh-observe were the evidence sources.
- The fixed-slow daemon wedged on tick 7 (~18 min, guard not
  engaged) and was SIGKILLed; the DF was paused by hand. The
  S2-copy daemon's tick 7 behaved the same way (slow, guard
  not engaged) before it was stopped cleanly.

## Teardown

`teardown_scratch.py teardown --stack .../stack.json`:
daemon pid 4079106 already gone (SIGKILLed by hand first — it
ignored `dfh.py stop` while mid-tick, as the fixed-slow daemon
did), DF pid 4078330 SIGKILLed, Xvfb pid 3952280 SIGTERM, stack
DOWN. `teardown_scratch.py check`: stack DOWN, exit 0. The
baseline worktree
`/home/mikey/urist-worktrees/edem-chain-gap-baseline` (detached,
created only for baseline runs) was removed. The scratch dir
itself (`/home/mikey/urist/scratch/edem-chain-gap`) was left in
place by teardown (state dirs + journals retained on disk, not
deleted); the raw evidence export is
`proof/edem-chain-gap/dance-evidence.txt` in the worktree.
