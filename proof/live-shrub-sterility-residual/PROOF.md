# PROOF — live-shrub-sterility-residual

Branch `track/live-shrub-sterility-residual`, base `origin/main`
(`0cbf8b6` at branch time). No harness code changed: the finding
is that there is no stable sterile class and no fix to make.
One docs paragraph in `docs/ACTIONS.md` updated to record the
re-measurement. Scripts + raw data live in
`proof/live-shrub-sterility-residual/`.

## The question

Exp3 (2026-12-05, sterile-shrub-gather) left 4 live shrubs out
of 2,070 that never produced a GatherPlants job and still failed
a 30 s re-trial — BILBERRY (39,48,65), FINGER_MILLET (106,68,65),
CRANBERRY (171,176,65), CELERY (173,179,65) — with no known
cause. Live-shrub sterility was already at least partly
transient (6 of 10 earlier residuals later proved fertile).
This track re-measures those four and tests transience
directly.

## What ran (scratch only)

Scratch stack (recorded in
`scratch/live-shrub-sterility-residual/stack.json`):
Xvfb `:118`, DF RPC `5018`, daemon HTTP `8803`, state dir
`scratch/live-shrub-sterility-residual/state`, DF pid 5720
(second start; first start pid 73232), Xvfb pid 4460, daemon
pid 6479 then 11283. Save `gen2-region7-00332-0-00334-07-15`
(334-07-15, 24 citizens, drink 171, food 47, wood 515).

**The exp3 save is not on the VM.** `gen2-region7-00332-0-00336-09-04`
does not exist anywhere on this machine; the newest gen2-region7
save here is 334-07-15, ~2 game-years earlier, same region and
fort. The brief anticipates this ("re-measure first"); the
field drifted, which is itself part of the finding.

## Result 1 — the whole-field re-sweep finds ZERO residuals

`sweep.py` / `sweep.json` (+ `census_z65.json`, `sweep2.log`):

- Census, z=65, 192x192: **1,868 shrubs — 1,584 live, 284 dead**,
  135 already marked (stale marks the save carries).
- The 4 exp3 coordinates on this save: **(39,48,65) and
  (106,68,65) hold no plant at all**; (171,176,65) is a live
  CRANBERRY (brewable), (173,179,65) a live CELERY.
- Marked the whole field (1,733 newly marked, 135 already),
  flagged `checkDesignationsNow`, ran the game in bursts to a
  plateau (3 quiet rounds, **+2,080 ticks**, 9 rounds).
- **Every live shrub got a GatherPlants job: 1,584/1,584 seen
  job tiles. Residuals: 0.** 2 live shrubs vanished (gathered,
  both jobbed); 0 mark-consumed. Final probe: 1,869 total
  (one new shrub sprouted mid-sweep), 1,585 live, 284 dead.

So on the closest available save the residual rate is **0/1,584**,
against exp3's 4/2,070 (0.19%).

## Result 2 — the two surviving exp3 shrubs are fertile at normal latency

`retrial.py` / `retrial.json` (+ `retrial3.log`). Each shrub
unmarked, re-marked, watched for a fresh GatherPlants job
(tick budget 600, wall cap 240 s), with a full feature dump
before and after, and same-species fertile controls:

| shrub | outcome | job | latency |
|---|---|---|---|
| CRANBERRY (171,176,65) — exp3 residual | fertile | 6521 | 3.2 s wall, 312 ticks, 1 burst |
| CELERY (173,179,65) — exp3 residual | fertile | 6522 | 3.1 s wall, 309 ticks, 1 burst |
| CRANBERRY (172,168,65) — control | fertile | 6523 | 3.1 s wall, 322 ticks, 1 burst |
| CRANBERRY (161,179,65) — control | fertile | 6526 | 3.1 s wall, 303 ticks, 1 burst |
| CELERY (169,175,65) — control | fertile | 6527 | 3.1 s wall, 304 ticks, 1 burst |
| CELERY (178,161,65) — control | fertile | 6530 | 3.1 s wall, 303 ticks, 1 burst |

No round 2 was needed (nothing stayed sterile). The earlier
aborted run already showed the CRANBERRY fertile in 1 burst
(job 6513, 3.1 s, 8 ticks — the 8-tick figure is from the
daemon-driven run; the clean daemon-down figure is 312 ticks).

## Result 3 — no distinguishing feature exists (nothing to distinguish)

Feature dumps (`retrial.json`, `features` / `features_after_r1`):
targets and controls are identical on every readable field —
live `Shrub` tile, `special=0` (not DEAD), shape 17, material
12, variant -1, designation traffic 0, flow_size 0, outside,
light, biome 4 (one control biome 5), geolayer 3, no building
on the tile, hitpoints 100000, site_id -1. Growths: LEAVES
always in season (`timing -1/-1`, 1 in-season growth each);
FLOWERS/FRUIT out of season at year_tick ~219k — same for
targets and controls. `grow_counter` (40k–101k) and
`update_order` (1–8) vary with no pattern separating targets
from controls. Post-trial re-dump: `grow_counter` advanced
~31 ticks, tile still `Shrub`, still 1 in-season growth.

Two dump limits, stated plainly: (a) DFHack 0.47.05-r8 has NO
`plant.growths` field on the plant instance — growth state is
`grow_counter` + flags, timings live on the raw
(`raw.growths[i].timing_1/_2`); the first retrial run died on
this (`Cannot read field plant.growths: not found`) and the
dump was fixed to read timings off the raw. (b) Bitfield values
(plant flags beyond `is_shrub`, `damage_flags`, occupancy
bits, designation bitfields) do not stringify through the
dump's `pairs()` walk — they read as `<unreadable>` — so the
comparison covers all readable scalars but not the anonymous
flag bits. Nothing in the readable set distinguishes the two
ex-residuals from ordinary fertile shrubs.

## Transience: confirmed, and it closes the question

- 2 of the 4 exp3 residuals no longer exist as plants on the
  nearest save (the field turns over: shrubs are gathered, die,
  and sprout — the sweep itself saw 2 gathered and 1 sprouted).
- The other 2 are fertile now at normal latency.
- Together with exp3's own 6-of-10 earlier residuals proving
  fertile on re-trial, live-shrub sterility has now been
  observed to resolve in every re-measured case: 8 of 14
  historical residuals proved fertile on re-measure (6
  earlier + these 2), 2 more are gone plants (no longer in
  the field), and the remaining 4 of the earlier 10 have no
  recorded re-measure — none stands as a known-sterile
  instance. There is no stable sterile class left to name
  and no signature to find.

## Harness verdict: no change — current behaviour is right

- **Do not shorten the gather timeout.** Fertile latency here
  is ~300 ticks / ~3 s wall in one burst; the timeout only
  bites on genuinely dead shrubs (already fail-fasted) and on
  these transient residuals, which resolve on re-trial. The
  timeout decision stays separate, and this track's evidence
  gives it nothing to act on.
- **No new sterile-shrub branch.** There is no rule to write:
  no species, growth-timing, tile, water, traffic, or
  growth-stage pattern distinguishes a residual, because the
  residuals do not persist.
- **Treat residuals as unknown** (current behaviour) stands.
- No harness defect found. No code changed for this reason.

## Corroborated finding (for the queue, already queued)

Re-marking a shrub that already has a GatherPlants job
**duplicates the job**: after the sweep's re-mark the job
list held ~3,150 GatherPlants jobs for 1,584 live shrubs
(round 1: 3,168 jobs, 1,584 seen tiles). This matches the
plants-action-mislabel queued finding (jobs 12401 + 14040 at
(0,1,65)). Job counts must be read as distinct tiles, never
as a job total. Not fixed here — out of scope for this brief,
already queued.

## Method hazards, logged so the next track does not repeat them

1. **Scratch daemons start with the loop RUNNING.** `dfh.py
   start` does not pause the loop; the brief's "scratch
   daemons start loop-paused" has to be done by hand
   (`POST /v1/control/daemon/pause`). The first daemon here
   ran planner tick 1 at 11:34 (7 decisions, 3 ok) and a
   second tick during the sweep (tick 221003: 3 failed
   `suspend_job` attempts on in-flight GatherPlants jobs +
   logs) before I noticed and paused it. Audited in
   `journal.db` (20 decisions total): **no plant/gather action
   in any daemon decision** — the sweep's job attribution is
   uncontaminated — but the daemon's own tick cycle drove
   much of the sweep's tick advance, and its `pause_guard`
   later fought my bursts. The clean latencies are the
   retrial3 ones (daemon down), not the sweep's.
2. **The 334-07-15 save carries a pending liaison meeting.**
   Focus `topicmeeting` freezes the game even unpaused
   (year_tick stuck at 218923 through retrial2's whole run;
   retrial2 was killed before its wall cap could record a
   false "sterile"). The daemon's built-in dialog advance
   clears it (`dismissed topicmeeting dialog programmatically`,
   then the bye textviewer — same as the first instance at
   11:38). I resumed the loop ~2 min for exactly that, then
   paused it again; the resumed tick's decisions repeat tick
   1's set (no plant actions). No keystrokes were sent by
   me; no dialog code was changed.
3. **RPC handshake timeout.** The 5 s default `DFHackClient`
   timeout trips on the handshake when the game is busy
   creating jobs (sweep1 died on it). The scripts here use
   `timeout=30.0` plus a 4-attempt retry wrapper. Fixed in
   the track scripts only.
4. **Runtime restart mid-track.** The exec service restarted
   ~11:45, killing the whole stack (DF 73232, Xvfb :118,
   daemon 74138, retrial pid 82581) and wiping /tmp. The
   stack was rebuilt from scratch (new DF 5720, new daemon
   6479, re-recorded stack.json) and the worktree files
   (`sweep.json`, `census_z65.json`) survived on disk.
5. **Worktree has no `scratch/deblibs`.** `reload_fort`
   resolves deblibs off the repo root, so launching DF from
   the worktree gets `LD_LIBRARY_PATH=None` and DF dies on
   `libSDL-1.2.so.0` (second start_scratch run failed this
   way; the first run inherited the path from the pre-restart
   environment). `start_scratch.py` now falls back to the main
   checkout's deblibs explicitly.
6. **`pkill -f <pattern>` matches your own shell.** Killing
   the retrial with `pkill -f retrial.py` SIGTERMed my own
   exec (pattern in my command line). Kill by exact PID.

## Teardown verification

`teardown_scratch.py teardown --stack
scratch/live-shrub-sterility-residual/stack.json` (2026-12-07
~12:15 UTC): daemon pid 6479 already gone (stopped earlier via
`dfh.py stop`), DF pid 5720 SIGKILLed (cwd-verified), Xvfb pid
4460 SIGTERM, exited — "stack 'live-shrub-sterility-residual'
is DOWN (all pids gone, ports free)". `teardown_scratch.py
check` on the same stack file: exit 0, all three pids down.
Independent verification: no DF/Xvfb of mine remains, ports
5018/8803 free, `/tmp/.X118-lock` gone. Other tracks' stacks
left untouched (focus-jumps-are-resets DF on :117, a
mark-consumed-trigger-idea DF on :113 — both still running).

## Gate

- Offline suite (exact AGENTS.md invocation): **7,494 passed,
  2 skipped, 13 deselected, 1,684 subtests passed in 325.26 s**
  (`proof/live-shrub-sterility-residual/suite.log`).
- Ruff check: **clean on every file this track touched**
  (`proof/live-shrub-sterility-residual/`, `docs/ACTIONS.md`).
  Repo-wide `ruff check .` reports 41 errors — all
  pre-existing on `origin/main` (verified by running it in
  the main checkout); this track added one F841 during
  development (unused `pre_ids` in `sweep.py`) and removed it
  before committing.
- Pre-push self-review: `proof/live-shrub-sterility-residual/SELF-REVIEW.md`
- Catalog: untouched (no code changed; no catalog impact to measure).
