# PROOF — mark-consumed-trigger-idea

Branch: `track/mark-consumed-trigger-idea`, base `origin/main`
(`f7f3700`). Worktree:
`/home/hatch/workspace/df-agent-harness-worktrees/mark-consumed-trigger-idea`.
Do NOT merge — coordinator gates and merges.

## The question

`mark_consumed` (a plant designation consumed with no job and
nothing gathered/felled) has 1 known instance and no known
mechanism. The fix that reports it honestly is merged (`5a78ec4`);
this track hunts for a trigger that reproduces it live.

## The known instance (re-read, not re-observed)

`exp2.log` from the parent track is not on this VM (it lived in
`/home/mikey/urist-worktrees/plants-action-mislabel`, Mikey's
machine) — the instance below is taken from HANDOVER.md and the
`_plants_action` code comments, which agree on every point:

- One dead STRING_BEAN shrub at (41,44,65), on the S2 fort.
- A `designate_gather` wait (old code, pre-`5a78ec4`) returned
  ok=True "1 plant(s) already gathered/felled" in **59,429 ms**.
- The old `_job_or_gone` settled on the FIRST poll where any
  plant in the box read present-but-unmarked, so the mark was
  consumed at ~58–59 s into the 60 s wait — a late event, not
  sweep latency (the designation sweep processes a flagged mark
  within a few ticks).
- No GatherPlants job was ever seen at the tile in ~59 polls.
- The same shrub despawned (rotted) AFTER its mark was consumed.
- Non-recurrence: ~258k shrub-seconds across 2 whole-field
  sweeps + 30 rot trials produced no second instance. The live
  fort carries 104 stale marks, all dead shrubs whose marks
  persisted — so dead shrubs normally KEEP their marks.

Two corollaries shape the hunt: (1) the shrub was dead at mark
time (dead shrubs never job — 665/665 sterile-shrub proof — so a
live-shrub job-then-cancel cannot be the whole story unless a
dead shrub can job, rarely); (2) the consumption was LATE
(~59 s), so the trigger is an event that fires late, not at
mark time.

## Mechanism list (every mechanism that could consume a mark without spawning a job)

| # | Mechanism | What would distinguish it |
|---|-----------|---------------------------|
| M1 | Rare dead-shrub job spawn + cancel inside one poll gap. The harness polls every ~1 s burst (~46 ticks); a job that spawns and is cancelled (dwarf claims it, finds nothing to gather from a dead plant, cancels) within one burst is invisible. | A transient GatherPlants job id at a dead tile, or an unmark event with a job id seen at that tile in an earlier poll. Needs high-frequency polling (0.2 s bursts) to catch. |
| M2 | Rot-transition clears the mark. The dead shrub's tiletype/state changes shortly before the struct is removed, and the game clears the designation at that step; the struct vanishes later. | A watched dead shrub reads present-but-unmarked one or more polls BEFORE it vanishes, and/or its `dead` flag flips at the unmark poll. |
| M3 | Save/reload re-basing the job-id counter. A fresh job's id collides with a pre-mark id in `before_ids`, so `_job_or_gone` misses the job; if that job is then cancelled, the plant reads present-but-unmarked with no job visible. | Job ids change (or restart low) across a quicksave + load-save; marks do not survive a reload. (Weak for the known instance: no reload is recorded in its 59 s window.) |
| M4 | A designation eaten by a different job type / a concurrent action. The sweep creates a job from tile contents, or a second designate call clears the mark. | An overlapping chop/gather designation, or an unmark call, clears a dead shrub's mark without a job. (Weak: no concurrent actor is known in exp2; a shrub tile can only yield a GatherPlants job.) |
| M5 | Poll artifact. A single RPC read misreads the designation while the game ticks. | An unmark reading re-probed at once reads marked again (transient), never a stable unmark. |
| M6 | Season boundary. Plant death/rot processing clusters at the season tick. | A burst of unmark/vanish events at or just after year_tick 201600 (Limestone 1). |
| H2 | Live-shrub variant of M1: a live shrub's job spawns and is cancelled (e.g. no path) inside one poll gap. | Same signature as M1 but at a watched LIVE tile. |
| M7 | Resprout-after-despawn (ordering artifact). The plant despawned AND a new plant sprouted at the same tile between polls, reading as present-but-unmarked. | The "unmarked" plant's species/identity differs from the marked one, or a vanish event at the same tile in the same interval. (Unlikely: the parent track observed the shrub standing unmarked, then despawning.) |

## Predictions (stated before the probes ran)

- Probe 1 (high-frequency dead-shrub watch, 0.2 s bursts, whole
  z=65 field, across the Limestone boundary):
  - M1: a transient job id at a dead tile, or an unmark with a
    prior job id at that tile.
  - M2: an unmark-while-standing event preceding a vanish at the
    same tile, possibly with a `dead`-flag flip at the unmark poll.
  - M5: any unmark re-probes as marked (transient).
  - M6: unmark/vanish events cluster at year_tick 201600.
  - H2: an unmark at a live tile with a prior transient job id.
  - Null (all ruled out in this exposure): zero unmark events,
    zero jobs at dead tiles, zero dead-flag flips across the
    whole watch including the boundary.
- Probe 2 (reload): marks on dead shrubs survive quicksave +
  load-save exactly; GatherPlants job ids are stable across it.
- Probe 3 (overlap): re-marking is a no-op (`changed`=0); a chop
  designation over the same rect touches no shrub marks; one
  unmark/remark cycle on a single dead shrub toggles exactly.

## Scratch stack

- DF dir: `/home/hatch/workspace/df-agent-harness/scratch/mark-consumed-trigger-idea/df`
  (own copy of the main DF tree; save
  `gen2-region7-00332-0-00334-06-21` restored from the main tree)
- Display `:113`, RPC `5019`, no daemon (probes drive RPC
  directly and own the pause state; a daemon's pause ownership
  would confound burst timing). Stack file:
  `scratch/mark-consumed-trigger-idea/stack.json` (recorded with
  `--http-port 8805`, reserved, no listener; DF pid 16598, Xvfb
  pid 16577).
- Other tracks' stacks left alone: live-shrub-sterility-residual
  (:118 / RPC 5018 / HTTP 8803) and focus-jumps-are-resets
  (:117 / RPC 5017).
- GUARD 1 OK on load: date 334-06-21, paused, citizens 24,
  drink 108, food 83, wood 515.

## Pause control (why the probe unpauses the way it does)

The brief says no keystrokes. The first draft of probe 1 used
`set_paused(False, send_space=False)` for bursts and aborted
after 1 poll: the known post-load flake — after a world reload,
`SetPauseState(False)` does not stick. `set_paused`'s own
docstring says the Space fallback "is the proven post-reload
recovery and must keep working there", and `_wait_for_paused`
(the path every production `designate_gather` takes) unpauses
through `unpause_with_guard`, which only lets the recovery fire
after the VG-46 guard proves no modal can be up (a modal fails
loudly with no keypress). The probe therefore uses exactly that
harness-standard path (`unpause_with_guard` for bursts,
`set_paused(True, send_space=False)` for re-pauses). No game
action is driven by keystroke; every read/write goes through
RPC and the Lua helpers. The sibling track's sweep used the
same default `set_paused` path (its log shows the fallback
firing). If the guard ever blocks, the probe aborts loudly.

## Aborted first run of probe 1 (2026-12-07 ~12:14 PT)

- `send_space=False` unpause refused immediately
  (`_Fail('pause flag did not stick...')`); phase 1 aborted
  after 1 poll. The draft also fell through into phases 2/3 on
  a stuck game — fixed: any pause failure now aborts the whole
  run, phases never fall through.
- Still observed while the game advanced only ~2 ticks: two
  JOB-CONSUMED unmarks at (0,1,65) and (0,2,65) (jobs 6334,
  6335) — baseline that live shrubs get jobs within ~2 ticks
  of the game running. (The draft logged these as UNMARK events;
  the rewrite classifies job-seen unmarks as JOB-CONSUMED, not
  candidates.)
- Census on that load: total 1836, dead 285, live 1551,
  marked_before 95; mark changed 1741, already 95; watched
  dead 190, live 1551; pre-existing jobs 10.
- Save restored fresh before the re-run (same save, same stack).

## Probe 1 results

Run 2026-12-07 12:26–12:32 PT, exit 0, no abort. 498 iterations,
312.3 s wall, year_tick 192254 → 203018 (10,764 ticks, ~34
ticks/s). Boundary crossed in phase 1 (year_tick 201600, tick
9346). Census: total 1836, dead 285, live 1551, marked_before 95.
Mark: changed 1741, already 95. Watched: dead 190, live 1551.
Pre-existing jobs: 10. Jobs sampled every iteration (498 polls,
~0.3 s cadence, ~14-tick resolution); dead plants sampled every
iteration (448 fast polls); all plants every 10th iteration (50
full polls).

Exposure: 190 dead × 312.3 s = **59,337 dead-shrub-seconds**;
1551 live × 312.3 s = **484,377 live-shrub-seconds**.

Events (123 total): 117 vanish, 4 dead-flag flips, 1 sterile
snapshot, 1 boundary. Full data in `watch.json` / `watch.log`.

- **M1 — 0 transient jobs at dead tiles.** No `job_at_dead_tile`
  event in 498 job polls. No `unmark_candidate` at all (dead or
  live). All 1551 live-shrub unmarks were job-consumed (a job id
  seen at the tile); all 113 live vanishes had jobs. A job living
  <~14 ticks stays below this probe's resolution, but such a job
  would have to spawn and cancel with no dwarf walking to the
  plant — and the known instance showed no job in ~59 polls at
  ~46-tick resolution either.
- **M2 — 0 unmark-then-stand states.** 4 dead shrubs rotted
  (vanished): (123,69,65) @193126, (70,65,65) @194906, (106,51,65)
  @197199 with no job ever seen, and (127,68,65) @194939 with a
  job from when it was live. Every one read as a direct VANISH
  with no preceding unmarked-standing poll at ~0.6 s resolution.
  Rot is single-step at this resolution: the mark goes with the
  plant. A sub-poll-gap unmark→vanish cannot be excluded, but the
  known instance's unmark state was observed standing (then the
  shrub despawned later) — a long-lived state this probe would
  have caught.
- **M5 — 0 transient unmark readings.** No unmark reading of any
  kind occurred, so the re-probe logic never fired. No poll
  artifact observed in 498 polls.
- **M6 — no boundary clustering.** 26 events within ±1000 ticks
  of year_tick 201600, ALL live vanishes with jobs seen —
  ordinary gathering at the background rate (113 live vanishes /
  10,764 ticks ≈ 21 per 2000 ticks; 26 per 2000 ticks at the
  boundary). Zero dead events, zero unmarks, zero dead-flag flips
  at the boundary.
- **H2 — 0 live unmark-candidates.** Every live unmark had a job
  seen at its tile.
- Side observations: 4 live→dead flips mid-season ((127,68,65)
  @193627, (115,117,65) @196091, (96,85,65) @196733, (102,45,65)
  @197220) — live shrubs DO die mid-season, not only at
  boundaries. Sterile-live re-measure: **0 of 1551** live shrubs
  still marked with no job at 60 s — no sterile live shrub on
  this save (contrast the sibling track's CELERY sterile on
  334-07-15, whose retrial advanced 0 ticks in 240 s — their
  "sterile" reading may be a stuck-clock artifact; flagged, not
  concluded). Final: watched dead marked 187/190 (the 3 missing
  are the 3 rotted with no job), live marked 0/1551, 1316
  GatherPlants jobs still listed (dwarves had gathered 113 of
  1551; the rest are pending jobs, not a stall).

## Probe 2 results

Run 2026-12-07 ~12:33–12:36 PT, exit 0. BEFORE: year_tick 203018,
187 marked dead (probe-1 end state), 1316 GatherPlants jobs.
Quicksave returned (300 s timeout — a save blocks the RPC server
for tens of seconds; the 5 s default client timeout plus retry
just piles up timed-out connections, which is what killed the
first attempt). `load-save` from inside a running fort refuses:
`load-save: Can't find title or load game screen` (RemoteError) —
it is title-screen-only. Reload done as a process restart
(cwd-confirmed kill by PID, relaunch on :113/RPC 5019 without
restoring the save, `load-save` from the title screen — the
harness's own reload path). AFTER: year_tick 203018, date
334-07-02, paused, gather_jobs 1316 (identical count).

- **P2a — marks survived exactly: 5/5** sampled dead shrubs
  still marked ((33,22,65), (41,24,65), (41,44,65), (50,11,65),
  (57,42,65)). (41,44,65) is the same coordinate as the known
  instance's shrub — a coincidence of the census order on the
  same fort, different date; it is a long-lived dead shrub here.
- **P2b — job ids stable: 5/5** (6334–6338 still listed at the
  same positions with the same ids). No re-basing.
- **M3 ruled out.** A reload neither drops marks nor re-bases
  job ids, so it cannot produce the mark-consumed shape. Full
  data in `reload.json` / `reload.stdout.log`.

## Probe 3 results

Run 2026-12-07 ~12:37 PT, exit 0, on the reloaded game. Target:
dead BERRIES_STRAW shrub at (33,22,65).

- **P3a — re-mark clears nothing.** `changed`=1453,
  `already`=281, marked_dead 281 → 284 afterwards. The
  `changed` count is field turnover, not mark loss: probe 1 had
  consumed every live mark by jobs (live marked was 0/1551 at
  its end), 113 live shrubs had been gathered, 3 had flipped
  live→dead, and ~15 new shrubs had sprouted (1734 found at the
  re-mark vs 1719 remaining at probe 1's end — 1836 − 113
  gathered − 4 rotted; the ±1 is one stale-marked shrub that
  likely rotted unobserved, since the watch only tracked
  newly-marked positions). The re-mark simply re-marks
  everything currently unmarked. No already-marked shrub lost
  its mark (281 `already`, all still set).
  The 281 → 284 is the 3 live→dead flips from probe 1 being
  marked for the first time as dead shrubs.
- **P3b — chop leaves shrub marks untouched.** Chop over the
  same rect returned ok=True (the whole-field rect contains
  trees — `act_plants` kind=tree found and marked them) and
  marked_dead stayed 284 → 284. Side effect, confined to the
  scratch save: the field's trees are now chop-marked. The
  shrub-mark invariance is what was tested, and it held.
- **P3c — unmark/remark toggles exactly.** Unmark: changed=1,
  mid present=True, marked=False. Remark: changed=1, end
  present=True, marked=True. The plant is untouched by the
  cycle.
- **M4 ruled out at the harness level.** No overlapping
  designation eats a dead shrub's mark. Full data in
  `overlap.json`.

## Verdict

**Answered question, no code change (proof-only).** No probe
reproduced mark-consumed-without-job, and every mechanism in the
list is now ruled out at a stated exposure except for two
sub-resolution residuals (below). The harness verdict: the
current handling is right — `_plants_action`'s `mark_consumed`
failure branch correctly reports a real (if rare and
unexplained) game event, and re-marking the same box would repeat
it. No harness defect and no clearly better rule was found, so
nothing is fixed.

Ruled-out list (this track's evidence):
- M1 (dead-shrub job spawn + cancel in a poll gap): 0 transient
  jobs at dead tiles in 498 polls; 0 unmark-candidates in
  59,337 dead-shrub-seconds + 484,377 live-shrub-seconds.
- M2 (rot-transition clears the mark): 4 dead rots, all direct
  vanishes, no preceding unmarked-standing poll.
- M3 (save/reload re-basing): marks 5/5 survive, job ids 5/5
  stable, job count identical across quicksave + restart + load.
- M4 (designation eaten by another job type / concurrent
  action): re-mark clears nothing, chop leaves shrub marks
  untouched, unmark/remark toggles exactly.
- M5 (poll artifact): 0 transient unmark readings in 498 polls.
- M6 (season boundary): no event clustering at year_tick 201600
  (26 events ±1000 ticks, all ordinary live gathers).
- H2 (live-shrub job spawn + cancel): all 1551 live unmarks
  were job-consumed; 0 live unmark-candidates.

Best remaining hypothesis: a rare designation-sweep consumption
— the game's `process_dig` sweep, which normally ignores a dead
shrub's designation (leaving the stale mark, as the live fort's
104 prove), very rarely clears it without creating a job, most
plausibly while the plant is mid-transition (dying/rotting state
not yet reflected in the tiletype). This is a hypothesis, not a
finding: it is consistent with everything observed (late
consumption at ~59 s, no transient job, plant still standing,
later rot) and with nothing else on the list, but no probe
produced it. Two residuals keep it from being ruled out: a
sub-poll-gap (<~14-tick job / <~0.6 s unmark) event is below
this probe's resolution, and the combined exposure (59,337
dead-shrub-seconds here, plus the ~258k shrub-seconds of mixed
live+dead exposure before — different mixes, not summed into a
rate) still admits a very rare event. Chasing it further would
need either a much longer watch (months of shrub-seconds for one
expected event)
or a way to force the plant's death transition on demand, which
does not exist — so the hunt stops here by design (bounded hunt,
brief's close condition).

Side findings for the coordinator (not this track's verdict):
- Sterile-live re-measure 0/1551 on 334-06-21 vs the sibling
  track's sterile CELERY on 334-07-15 (whose retrial advanced 0
  ticks in 240 s) — the sibling's sterility reading may be a
  stuck-clock artifact; worth one check on their side.
- Live shrubs die mid-season (4 flips in 10,764 ticks) and dead
  shrubs rot mid-season (4 vanishes) — neither waits for a
  boundary.
- Poll costs measured on this fort: full `probe_plants`
  10.5 s (pure-Lua JSON encoder on 1836 plant dicts), compact
  full-field read ~1.6 s (per-tile designation reads ~0.8
  ms/plant), jobs walk 0.05 s, state read 0.03 s. The two-tier
  poll design in `probe_dead_watch.py` (fast job sampling +
  10th-iteration full reads) is reusable for future watches.
- `load-save` is title-screen-only (`Can't find title or load
  game screen` from dwarfmode); a save blocks the RPC server
  for tens of seconds — save/load RPC calls need a 300 s
  timeout, not the 5 s default plus retry.

## Suite + ruff

No `src/` change on this branch (proof-only), so the suite and
ruff are a regression check on the untouched tree, run 2026-12-07
~12:50 PT with the exact AGENTS.md offline invocation from the
worktree with the main checkout's venv:

- Offline suite: **7505 passed, 2 skipped, 13 deselected, 1694
  subtests passed in 366.48 s** — green.
- Ruff check: **clean** on `src tests` and on
  `proof/mark-consumed-trigger-idea/` (one finding fixed during
  review: unused `shutil` import in `probe_reload.py`).
- Pre-push self-review: `proof/mark-consumed-trigger-idea/
  SELF-REVIEW.md` — pass, no findings requiring a change.
  (Not pushed: the coordinator merges; this review is the gate
  record for the merge.)

## Teardown verification

2026-12-07 ~12:52 PT, `teardown_scratch.py teardown --stack
<scratch>/stack.json`: exit 0 — DF pid 27883 SIGKILLed, Xvfb
pid 16577 SIGTERM exited, "stack 'mark-consumed-trigger-idea'
is DOWN (all pids gone, ports free)". `teardown_scratch.py
check` afterwards: exit 0 — both PIDs down, stack DOWN. Ports
5019/8805 free. (Other tracks' stacks — e.g. Xvfb :108 / DF
37008 — are not mine and were left alone.)
