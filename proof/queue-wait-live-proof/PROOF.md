# PROOF — queue_wait live proof (stuck-brew-jobs follow-up)

Track: `track/queue-wait-live-proof`, repo `nordicnode/urist`,
worktree base `origin/main` @ `d5bbd3f`. **No src change.**
The row fired on the merged fix (`b53e64e`) as-is: this is a
proof-only track.

Drivers:
`proof/queue-wait-live-proof/prove_queue_wait.py` (attempt 1),
`proof/queue-wait-live-proof/prove_queue_wait_2.py` (attempt 2,
the proof), `probe_fort.py` (one-shot live read).
Raw numbers: `prove_queue_wait_results.json` (attempt 1),
`prove_queue_wait_2_results.json` (attempt 2).
Journals (not committed — the results JSONs + this file are the
record; the scratch stack is torn down, the state dirs remain
under `/home/hatch/workspace/df-agent-harness/scratch/
queue-wait-live-proof/`):
`driver-state/journal.db` (attempt 1),
`driver-state-2/journal.db` (attempt 2, the proof).

## The row

Live daemon loop, real daemon process (rule decider,
`planner_interval` 10, diary off), journal
`driver-state-2/journal.db`, table `daemon_events` — read back
with an independent sqlite3 query, not via the driver:

| id | tick | kind | detail |
|----|------|------|--------|
| 78 | 129970 | `job_queue_wait` | Job 170 (CustomReaction / BREW_DRINK_FROM_PLANT) has sat unassigned for 4033 ticks, but job 169 is being worked at the same Still #8 by Mestthos Zassezuk — the queue is draining and this job is next in line, not stuck. |
| 79 | 129970 | `job_queue_wait` | Job 171 (CustomReaction / BREW_DRINK_FROM_PLANT) has sat unassigned for 4033 ticks, but job 169 is being worked at the same Still #8 by Mestthos Zassezuk — the queue is draining and this job is next in line, not stuck. |
| 80 | 129970 | `job_queue_wait` | Job 172 (CustomReaction / BREW_DRINK_FROM_PLANT) has sat unassigned for 4033 ticks, but job 169 is being worked at the same Still #8 by Mestthos Zassezuk — the queue is draining and this job is next in line, not stuck. |

- **0 `job_stuck` rows in the entire attempt-2 journal**
  (sqlite `GROUP BY kind`: `job_queue_wait|3`, no `job_stuck`
  row at all — so no `job_stuck` row for jobs 168–172 either).
- 4033 ticks pending > the 2400-tick `STUCK_AFTER_TICKS` gate.
- The row came out of the daemon's own `_diagnose_suspended_jobs`
  on a live planner tick (daemon log: tick 2 done at game tick
  129970); the journal was never hand-edited. The driver only
  reads `daemon_events`.
- The `queue_wait` cause is exactly the designed shape: a sibling
  of the same type + reaction in progress at the same workshop
  proves reachability, so the waiters journal as `job_queue_wait`,
  never `job_stuck`.

## Fort and setup (attempt 2, the proof)

- Scratch triple: Xvfb `:107` (pid 2206), DFHack RPC 5010,
  daemon HTTP 8795. The live stack (`:99` / 5000 / 8766) is on
  Mikey's machine (asleep) and was never touched; all work is
  VM-side.
- Save: the clean base `region2-00125-04-01-clean`, restored to
  the scratch DF. 7 citizens throughout; one BREWER, Mestthos
  Zassezuk (5412). Still #8 at (95–97, 107–109, z175), built
  during attempt 1's prep via `actions.build_workshop`
  (no own-construction-labor gate for a still — VG-55).
- Stocks at attempt-2 start (tick 119570, 125-04-16):
  `brewable_stacks=0` (attempt 1's brews consumed them),
  `brewable_rotten_stacks=0`, `empty_barrels=6`, `drink=92`.
- Gathering (real game action, harness API): HERBALIST enabled
  on Olon Medtobalod (5409); `designate_gather` over the box
  (137, 83, 175)–(147, 93, 175) marked 15 shrubs (15
  GatherPlants jobs spawned; 45 live — the planner had marked
  more earlier). `brewable_stacks` 0 → 5 in under a minute;
  after gathering: `brewable_stacks=5`, `empty_barrels=7`,
  `drink=90`.
- Daemon-2 (pid 24960, state dir `driver-state-2`, fresh
  journal): started, planner tick 1 done at game tick 125528
  (70,875 ms) **before** the brews were queued — this is the
  attempt-1 lesson (see below).
- Brews queued 08:05:30 UTC at tick 125893: jobs
  **[168, 169, 170, 171, 172]** at still #8 (0 planner + 5
  mine). 5 stacks + 7 barrels on hand, so every waiter's
  material check passes while a sibling runs.
- The row fired on the daemon's tick 2 sample (tick 129970):
  job 169 in progress (Mestthos), jobs 170–172 unassigned
  4033 ticks. Job 168 had completed by then (it left the jobs
  list before the sample; its completion is not separately
  evidenced — only that it was gone and 169 was being worked).
- Fort state at the row: paused by the driver right after the
  row fired (08:07:25 UTC); brews 169–172 still queued/running
  at tick ~129970; drink/stocks after the row were not re-read
  (the stack was torn down) — the row itself is the evidence,
  and the after-state beyond the row is stated as observed, not
  inferred.

## Attempt 1 — drained_no_row (why it failed, what changed)

Attempt 1 (same clean base, still #8 built, 4 spare barrels
made at the Carpenters shop: `empty_barrels` 2 → 8) queued
3 brews, jobs [95, 96, 97], at tick ≈110800. Outcome
`drained_no_row`, 0 `job_queue_wait`, 0 `job_stuck`
(`prove_queue_wait_results.json`, wall 388 s).

Root cause, established from the live numbers, not guessed:

1. **The daemon's pending clock starts at ITS first sighting
   of a job, not at queue time.** The daemon started ~1450
   ticks after queueing; its first planner-tick sample read
   tick 112248, when the brews were only ~776–1450 ticks past
   that sighting — below the 2400 gate. By its next sample
   (tick 113024) they were still below the gate; by the sample
   after that the queue had drained (95/96 completed —
   drink 38 → 67, stacks 3 → 1 — and 97 was running alone).
2. **A 3-brew queue is too short.** Brews run ~2000 ticks
   each here, so the tail waiter is only past the gate while
   a sibling runs for ~400 ticks. Attempt 2 queues 5, giving
   the two tail waiters a ~5600-tick window (~7 planner
   samples).

Fixes in attempt 2 (both in the driver, no src change):
daemon started and tick 1 completed BEFORE queueing; 5 brews
after gathering to 5 stacks. (Also: the planner may queue its
own brews during tick 1 — attempt 2 counts them and tops the
queue up instead of blindly queueing 5.)

## Incidents (recorded, not hidden)

- **Orphaned daemon (attempt 1).** Killing the first driver
  run with pkill orphaned its daemon (SIGTERM does not run
  `finally` blocks): pid 45076 kept ticking against restarted
  DFs and owned the state dir, so the next run's `dfh.py start`
  refused ("daemon already running"). The daemon was stopped
  by hand; the driver now stops any daemon the pid file names
  and wipes the state dir at startup, and installs a SIGTERM
  handler that unwinds through `finally` (pause + stop).
  The orphan's ticks 3–6 ran during attempt-1 prep; it
  diagnosed nothing (no brews queued yet) — its journal is
  attempt 1's `driver-state/journal.db`, separate from the
  proof journal.
- **Transient RPC timeout.** One `build_workshop` call failed
  on a read-back timeout (`read-back section 'buildings' failed:
  timed out after 10.0s`) although the still had built. The
  driver now retries the build, re-reading live buildings
  first (the build landed anyway). Two of three builds
  succeeded first try.
- **Runtime restart (~07:42 UTC, 2026-12-07).** Killed all
  processes, wiped /tmp. The stack was rebuilt from the
  recorded state; the restart exposed a real driver bug: the
  driver overrode `rf.HARNESS` to the worktree, so
  `deblibs_ld_library_path` returned None (the worktree has no
  `scratch/deblibs`) and the fresh DF died on
  `libSDL-1.2.so.0`. Earlier runs had inherited an
  `LD_LIBRARY_PATH` the restart wiped. Fixed: `rf.HARNESS`
  is the main repo (deblibs home) with a fail-fast assert on
  the launch env; DF started cleanly after.
- **Arrival over-count (observation, not a proof item).** The
  daemon journaled 45 (attempt 1) / 60 (attempt 2)
  `new_arrival` rows while the live citizen count stayed 7
  (`total_active_units` 50 = 7 citizens + 33 wildlife +
  6 livestock + 4 visitors). The arrival detector counts
  non-citizen units; it did not affect the proof (one brewer
  throughout). Not investigated further.

## Teardown verification

- `teardown_scratch.py teardown --stack
  scratch/queue-wait-live-proof/stack.json` → rc 0:
  daemon 24960 already gone, DF pid 7233 SIGKILLed, Xvfb 2206
  exited, "stack 'queue-wait-live-proof' is DOWN (all pids
  gone, ports free)".
- `teardown_scratch.py check` → rc 0, stack DOWN.
- Ports 5010 / 8795 free, display :107 socket free, all stack
  PIDs gone (verified live after teardown).
- One teardown wart, fixed in the run: the first teardown was
  REFUSED (rc 3) because the stack record held the `./dfhack`
  launcher pid (7220) instead of the game pid — teardown
  requires a `Dwarf_Fortress` process. Re-recorded with the
  game pid (7233, child of 7220, cwd = the scratch DF dir) and
  the teardown went through. Lesson: record the game pid, not
  the launcher pid.
- The other tracks' stacks (e.g. insane-dwarf-labor on :108 /
  5011 / 8796) were never touched; their processes were still
  running at teardown time.
