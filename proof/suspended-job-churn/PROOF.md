# suspended-job-churn — proof

Branch `track/suspended-job-churn` off `origin/main` (`40a1bd3`).
VM only; live fort untouched (scratch RPC 5045 / HTTP 8835 /
display :143, stack recorded at
`scratch/suspended-job-churn/stack.json` in the main checkout).

## Audit (live journal, read-only)

Decisions 880/885/886/888/890: model repeatedly clearing
suspend flags on GatherPlants #625/#847 (ages 214090–276492
ticks), each resume deferred by the non-survival budget cap
except 890. Lifecycle from the journal: #625 eat-suspended
(decision 713), eat-resumed (718), never re-taken (diagnoser
cause `unknown`, path probed reachable), auto-suppressed
(events at ticks 278847/19536/62866); #847 same shape
(745/753, suppressed 348565); #872 suppressed 386985. The
suppression registry is per-run, so every daemon restart
re-presented them as plain suspended jobs (job_stuck
"suspended after 0 ticks" at ticks 85349/115918/…) and the
model spent decisions on janitorial flag-clearing. Suspend
sources audited: eat/drink/construction boundary rules
(planner maps own resume, VG-35), diagnoser auto-suppress
(daemon registry), model suspend_job, game-suspended
construction (rule 1e3/VG-35b). Orphan suspended jobs — in no
map and no registry — had no deterministic owner. A suspended
GatherPlants job also blocks its tile in the gather
derivation's jobbed set, so it blocks fresh marking.

## Fix

Daemon ancient-suspended janitor
(`Daemon._janitor_ancient_suspended`, in
`_diagnose_suspended_jobs` before auto-suppress, paused,
before the planner decides): an orphan suspended job older
than `ANCIENT_SUSPENDED_AFTER_TICKS` (9600, Store first-seen
age) is resumed when a viable holder exists and its plant
target is not known-dead, cancelled by clearing its
designation when stale (no labor holder / dead-gone target /
workshop gone; designation types only), or quarantine-adopted
into the suppression registry when stale with no safe cancel
route (never removeJob, VG-21). Planner-owned suspensions
(eat/drink/construction maps via
`Planner.suspended_owned_job_ids`, VG-35), ConstructBuilding
(rule 1e3), already-quarantined jobs, worker-held jobs, and
all-holders-blocked jobs (VG-49) are never touched; no
planner = fail closed. Cap 3/tick oldest first. Journals
`job_ancient_resumed` / `_cancelled` / `_quarantined` /
`_failed`. Pure verdict/selection in `suspended_job.py`
(`ancient_suspended_verdict`, `select_ancient_suspended`),
malformed-input safe.

## Live scratch proof

Scratch copy of live save `gen2-region6-01050-0-01051-05-08`
(tick 142935, 18 citizens; GatherPlants #847 [179,158,55] and
#872 [174,126,55] suspend=true, live brewable shrubs at both
tiles, idle HERBALISTs incl. Rakust #10164). Disclosed
staging: Store ages seeded to the live journal value 217138;
#872 placed in the eat map (owned-exclusion leg); later
HERBALIST stripped from all 5 holders (no-holder stale leg).
Daemon object + real Planner against scratch RPC, no model:

- Janitor tick 142935: `job_ancient_resumed` #847 age 217138;
  #872 untouched (owned).
- Re-mark of the freed [179,158,55] tile: ok, 1 GatherPlants
  job spawned; final collect tick 144294 shows fresh job
  #1824 at that tile with worker 10123 — gather proceeding,
  #847 suspend=false.
- After HERBALIST strip, janitor tick 143052:
  `job_ancient_cancelled` #872 age 217255, designation
  verified clear, remainder quarantine-adopted; final collect
  #872 suspend=true (inert, hidden), shrub standing unmarked.

## Tests / suite / teardown

9 new tests (8 pure verdict/selection in
`tests/test_suspended_job.py` with live shapes, 1 daemon
janitor wiring test in `tests/test_daemon.py`). Offline suite
and ruff: see HANDOVER entry. Scratch stack torn down
verified: DF pid 44612 and Xvfb pid 43735 gone, ports
5045/8835 + display :143 free, teardown check rc=0.
