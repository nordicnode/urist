# SELF-REVIEW — stuck-brew-jobs

Pre-push gate: read the diff as a critic. Branch
`track/stuck-brew-jobs`, base `1fa8c3e`. 7 files, +1365/−70.
Suite: 7340 passed, 2 skipped, 13 deselected, 1617 subtests
passed (exact AGENTS.md invocation). Ruff check clean on all 7
touched files.

## What this change does

- Layer A (`suspended_job.py`): new cause `queue_wait` (a
  sibling same type + reaction is being worked at the same
  workshop — the queue is draining, the job is next, not stuck);
  `not_taken` is now a PROBED verdict only (job in the daemon's
  `probed` set); unprobed jobs with an idle holder fall through
  to `unknown` with "pathing was not probed" in the checks.
  New `probe_candidates(state)` accessor. `SUPPRESSIBLE_CAUSES`
  unchanged (`not_taken`, `unknown`) — `queue_wait` is not
  suppressible and journals as `job_queue_wait`, never
  `job_stuck`.
- Layer B (`daemon.py`): `_stuck_job_reachability(state)` —
  one `probe_site.lua` call per idle holder per candidate,
  stopping at first success; probe failure degrades to "not
  probed" (unknown), never false no-path, never a dead tick.
  Wired into `_diagnose_suspended_jobs` before `observe()`.
- Layer C (`planner.py`): `_brew_affordable` caps total held
  brews at 2 per sane BREWER holder (`_BREWS_PER_BREWER = 2`),
  fail-open when the summary carries no labor info, strict 0
  when labor info exists but no brewer holds BREWER.

## Critic's notes

1. **The `not_taken` retirement is the right call, and the
   evidence for it is live.** The base code diagnosed the 6
   S2 brews as "most likely unreachable (no path)" at 6624
   ticks pending while the still was reachable and a sibling
   brewed there. The old default guessed at a path it never
   tested. The new default (unknown + "pathing was not probed")
   says what it knows. The risk — a genuinely unreachable job
   now reads `unknown` instead of `not_taken` when the daemon
   never probes it — is bounded: the daemon probes every
   candidate every tick, and `probe_candidates` only skips jobs
   with no idle holder (in which case the busy-holder branch
   already returns no diagnosis). A job with an idle holder
   past the gate IS a candidate, so it IS probed.
2. **`queue_wait` placement is correct.** After `no_material`
   (a job that cannot run at the front of the queue is a
   material problem, not a queue wait) and before `no_worker`
   (a working sibling proves a holder exists). It fires
   whether holders are idle or all busy — the wait is the same
   wait either way. It is checked before `breaking_point`,
   which is right: a sibling in progress means the workshop
   works, regardless of another holder's stress.
3. **`_sibling_in_progress` is the fiddliest piece, and it
   holds up.** Same type + reaction, same building footprint
   (id + rect; id-less records match by rect), worker must
   resolve to a real citizen (a workers-map id with no citizen
   behind it is a gone worker, not work in progress). Field
   jobs are excluded via `_workshop_for` — a busy neighbour in
   a field proves nothing about this job's site. A job with no
   resolvable building matches only on identical pos, and
   `workshop_missing` runs before `queue_wait` anyway.
4. **The daemon probe's failure modes are all
   fail-closed-to-unknown.** A probe that raises, returns a
   non-dict, or returns a non-bool `reachable` marks that
   holder unprobed; a job is `probed` only when EVERY idle
   holder was probed with a definitive False. One bad
   candidate never blocks the others; a malformed state
   returns empty sets. The worst case is a wasted tick, never
   a false verdict and never a dead tick. Cost: one RPC per
   idle holder per candidate per tick, stopping at first
   success — the AFTER leg's samples stayed ~58 s apart, so
   no measurable loop slowdown on this fort. On a fort with
   many stuck jobs AND many idle holders of the same labor,
   this could add RPCs per tick; acceptable — candidates are
   only jobs past the gate, and the probe is what makes
   `not_taken` a true verdict.
5. **The 0-brewer strictness is deliberate and safe.** With
   labor info and zero brewers, `_brew_affordable` returns 0.
   The safety net is rule 1b (BREWER toggles on when drink is
   critical, so the brew queues the next tick) — verified by
   the two `test_brew_is_not_gated` tests, which were fixed by
   giving the sole citizen BREWER labor, preserving their
   intent (brew is not gated by the construction/backlog
   gates), not by softening the cap.
6. **The test updates that changed existing expectations are
   all justified by the Layer A semantic change, not by
   convenience.** `test_tick_snapshot_passes_stuck_jobs`
   (test_daemon.py) and
   `test_live_gather_flood_through_real_diagnoser`
   (test_assembler.py) now expect `unknown` for unprobed
   idle-holder jobs — that IS the new behavior. The six
   planner count tests now expect capped values, with comments
   citing the cap. The hand-built
   `test_gather_not_taken_names_idle_herbalists` still expects
   `(not_taken)` — correct, it renders hand-built rows.
7. **Correction to an earlier nit (checked, not a bug).** I
   first flagged the probe-failure print's `dfh planner:`
   prefix as a copy-paste error — it is not: that prefix is
   used 43 times across `daemon.py` for the daemon's planner
   loop. No fix needed.

## What is NOT proven live (honest gaps)

- `queue_wait` never fired on either backup (0 rows in all
  four legs). The 1-brew experiment proved why: the brewable
  plants are rotten on both backups (Aban cancelled brew
  15943 at tick 50735 on 02-15, "Needs unrotten …"; Ustuth
  cancelled at 91935 on 03-07). No brew can start, so no
  sibling is ever in progress for the verdict to observe.
  Proven by unit tests (`TestDiagnoseQueueWait`, live-grounded
  fixtures) + daemon tests (`StuckJobReachabilityTests`:
  queue_wait journals as `job_queue_wait`), not live. A live
  `queue_wait` needs a fort with fresh brewable plants.
- The probe leg's daemon-level check (c) failed 3× on 338-03-07
  (paused game, then brews vanished before sampling). The
  substance is proven by the AFTER leg's journal ("probed
  reachable" rows), but (c) as literally specified is not.
- The design's walled-off-still construction was not attempted;
  the mechanism probe (reachable still + unreachable solid
  tile) + the unit test is the composition.

## Out of scope, not touched

Crash cluster, diary, decider, suppression-registry reset,
PlantSeeds game-side cause. No changes to the live daemon/fort
or any other track's files. Branch contains only this track's
7 source/test files + `proof/stuck-brew-jobs/` (STATE.md,
PROOF.md, SELF-REVIEW.md, prove_brew.py,
prove_brew_results.json).
