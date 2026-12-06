# STATE — edem-suspend-never-resume (run-review item 6)

Branch `track/edem-suspend-never-resume`, worktree
`/home/mikey/urist-worktrees/edem-suspend-never-resume`, base
`origin/main` 3aeb09b. Scratch triple: display :114, RPC 5014,
daemon HTTP 8798, state dir
`/home/mikey/urist/scratch/edem-suspend-never-resume/state`,
DF dir `/home/mikey/urist/scratch/edem-suspend-never-resume/df`.
Live :99/5000/8766 never touched; VM checkout read-only.

## Diagnosis (live journal, read-only — 2026-12-06)

Edëm Ulzesttulon (unit #947), PickupEquipment job #15471:

- 11 suspends, all ok=1, decisions 2629 (tick 15410, job #15495,
  hunger 49470) + 2644–2881 (tick 11780, job #15471, hunger
  45840, 2026-12-06 16:01–18:33 UTC). Every one reads the SAME
  frozen snapshot: tick 11780, hunger 45840 — the game was paused
  / the fort restored while the daemon kept ticking (~18 min
  apart, each tick a fresh daemon after a restart).
- 0 `resume_job` decisions for Edëm / #15471 ever. All 17 live
  `resume_job` rows are LLM brew-job resumes (ids <= 2500).
- `job_stuck` flagged #15471 twice ("suspended after 0 ticks").
- `eat_suspended_pruned` dropped #15471 as "gone from the jobs
  list" on 4 daemon restarts (tick 14798/14799) — the map entry
  existed, the job did not (different save point after restores).
- Edëm NOW (world.db unit_history, latest tick 136332182): alive,
  idle, hunger 59061 (starving line 50000), thirst 5219, stress
  category 2, mood none. No death row. Last 28 samples: hunger
  never below 50778 — no meal in the recorded window.

## Root causes (two, both in the rule's own terms)

1. **Suspend branch never checks the flag.** `eat_boundary_actions`
   (survival.py) suspends on citizen.current-job type + hunger +
   food, but never reads `job_by_id[job_id].suspend`. The only
   guard against a second suspend is the in-memory map
   (`uid in eat_suspended`). A re-suspend of an already-suspended
   job verifies ok=1 (setting an already-set flag) — a no-op that
   journals as a fresh suspend.
2. **Resume depends on an in-memory map that restarts wipe.**
   `Planner._eat_suspended` lives only on the Planner instance;
   nothing persists it. The live daemon restarted 5× in the
   window (daemon_started pids 2770787→2841313, ~19 min apart),
   so the map never survived from a suspend to the meal. The
   resume branch keys ONLY on map membership. VG-23's documented
   restart path ("the model resumes via the R2-3 diagnosis")
   failed live: 2 `job_stuck` flags, 0 resumes.

## Fix design (decided, not yet implemented)

- **Fix 1 (survival.py, pure):** suspend branch skips when the
  dwarf's current job is already suspended (`job_by_id` flag set)
  or absent from the jobs list. Makes suspend idempotent across
  ticks, restarts, and frozen snapshots.
- **Fix 2 (survival.py, pure):** resume branch re-adopts from game
  state — a dwarf NOT in the map whose current job is a
  suspendable type, suspended, and hunger < HUNGER_EAT_RESUME
  gets a `resume_job` (same shape/goal_key as the map resume).
  Covers the frozen/restart case where the job pointer survives.
- **Fix 3 (planner.py):** rebuild `_eat_suspended` at Planner
  construction from the durable journal (`recent_decisions`,
  replay ok=1 `suspend_job`/`resume_job` rows with goal keys
  `needs:eat-suspend:*` / `needs:eat-resume:*`). Covers the
  running-game shape, where the dwarf goes idle after suspend
  (job pointer clears, VG-23 live-proof item 2) so Fix 2 cannot
  attribute the job. Read-only derivation, no new schema; a
  journal failure rebuilds to an empty map, never kills startup.
  Stale entries are pruned on the first tick by the existing
  `_prune_eat_suspended` (job/citizen gone, or insane).
- Out of scope: the construction resume map has the same
  restart-wipe shape (VG-34/35) — noted, not fixed here; the
  coordinator can queue it. No `removeJob` (VG-21 forbids it).
  No cancel path: a suspended job the game later cancels is
  pruned as "gone", which is the dwarf-moving-on outcome.

## Scratch proof plan

- Baseline (before fix): clean-base fort, rule decider, drive a
  dwarf to hunger >= 30000 mid long suspendable job (far
  GatherPlants; PickupEquipment if one appears naturally),
  suspend fires, RESTART the daemon (map wipe), let the game run
  to the meal. Expect: no resume, and re-suspends while paused.
- Fixed: same scenario from the same quicksave. Expect: exactly
  one suspend, a `resume_job` after the meal (via Fix 2/3),
  flag clear, dwarf retakes the job (or next link), no
  `job_stuck` re-flag for the same job.
- Quicksave the fort just below the suspend line (hunger ~29000,
  mid-gather) so both runs start from identical state.

## Resume point

- Worktree created, base 3aeb09b. No code changes yet.
- Next: start the scratch stack (proof/edem-suspend-never-resume/
  start_scratch.py, adapted from frozen-tick-guard), load the
  clean base, measure FPS, drive hunger up.
