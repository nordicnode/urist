# STATE — daemon-cumulative-row-reconciliation (wind-down, 2026-12-05 ~10:00 PT)

Branch: `track/daemon-cumulative-row-reconciliation`
HEAD: `e61ade2` — "Fix job-completion dedup key + bound _event_counted_ids by age"
Base: rebased cleanly onto origin/main `7406932` (was 2654068 at spawn).
Diff: 2 files, +107/−12 (`src/dfagent_harness/events.py` +50, `tests/test_events.py` +69).
No other files on the branch. `scratch/` is gitignored — proof scripts are NOT pushed
(see "Proof evidence" below).

## Done

- Forensic work: the brief's suspect (`_event_counted_ids`) is REFUTED for the
  incident. Real cause: `watcher_record_to_event` minted an id-only dedup key
  `job_completed:{job_id}`; the EventBus 1000-ring dropped the barrel's
  completion because PlantSeeds 13529 (tick 10354) had used the same key.
  The barrel genuinely COMPLETED (watcher log: CustomReaction 13529, tick
  24995, worker 8171); the direct detector's "vanished 1" was wrong (no
  watcher feed).
- FIX 1: dedup key is now `job_completed:{job_id}:{job_type}:{year}:{tick}`.
  Same record replayed still dedups; a different job reusing the id publishes.
- FIX 2: `_age_completed_ids` also evicts `_event_counted_ids` older than
  `_COMPLETED_MAX_AGE` (20 polls). The set was bounded by count only, and job
  ids are NOT monotonic across same-fort reloads — a same-type id reuse could
  suppress the new job's queued count and swallow its vanishing. (This hole
  did not fire in the incident; it is a genuine live hole in the same family.)
- 3 new tests in `tests/test_events.py`, all repro-first and confirmed failing
  pre-fix except the guard: reused-id second completion publishes (exact
  incident rows 13529), same-replay still deduped, reused-id same-type counts
  new job after memory ages.
- Full offline suite post-rebase (exact AGENTS.md invocation): **6724 passed,
  2 skipped, 13 deselected, 1498 subtests passed in 222.06s** (was 6678 before
  the rebase — +46 tests arrived from main). Ruff: **all checks passed**.

## Verified live (scratch)

- Phase A: PASS — the daemon's journal holds BOTH 13529 `job_completed`
  events (`['CustomReaction', 'PlantSeeds']`; PlantSeeds seq 20321). Live
  proof of FIX 1, on the same replay that failed before the fix.
- Phase B, round 1 (race jobs queued before state1): outcomes agreed exactly
  (daemon and direct both cancelled 2 / completed 0 / vanished 0); queued
  differed by 1 (daemon 1, direct 0) — a window-boundary artifact: the bed's
  appearance fell inside the daemon's window but outside my state1→state2 pair.
- Phase B, round 2 (windows aligned: daemon `_prev` synced to the paused
  state, race jobs queued after state1): the daemon's delta is
  (queued 2, completed 1, cancelled 1, vanished 0) and it RECONCILES —
  barrel 13556 completed (watcher completion in the window), bed 13557
  cancelled (new cancel year 244 time 29935). The direct detector reports
  (1, 1, 0, 0): it counts the barrel via its watcher completion but never
  sees the bed at all.

## NOT done / still unproven

- The brief's scope-3 comparison as literally specified (daemon delta ==
  direct delta on the same transition) was NOT achieved. This is a harness
  limitation, not a daemon bug: a single-pair direct detector structurally
  cannot see a job that is queued after state1 and gone before state2 with
  no watcher completion — the documented M7 residual ("short-lived jobs that
  cancel or vanish between samples, with no completion event, are still
  invisible; only completions are recoverable"). The daemon, which samples
  every poll, sees it and accounts it correctly.
- Resume point: to get a literal Phase B PASS, change the comparison harness,
  not the fix — feed the direct detector the daemon's intermediate per-poll
  collects (or otherwise give it the same samples the daemon had), then
  re-run the race. No code change to the fix is indicated by any evidence so
  far. Alternatively the coordinator may accept the daemon's reconciling
  delta + Phase A as sufficient proof and merge.
- Optional Phase C (engineered id reuse after a region reload, fresh state
  dir) was never attempted — wind-down cut it. Not required for the gate.
- Live proof owed after merge (opportunistic, do not manufacture): the next
  live batch where a job id is reused and the second job's outcome is
  recorded in the daemon's accounting.

## Findings for the queue

- `_completed_ids` is keyed by bare id: a stale entry + a different-type job
  reusing the id and vanishing within 20 polls would be mis-bucketed as
  "completed" instead of vanished/cancelled (wrong bucket, not absent
  outcome). Re-keying would change pinned untyped-corroboration behavior
  (`note_completed([7])` must still corroborate a typed FellTree job), so
  it was deliberately left alone. Exact window documented in code comments.
- Same id-only shape on `unit_death:{uid}` — noted, out of scope.

## Proof evidence (where it lives)

- Worktree (gitignored, NOT on the branch):
  `/home/mikey/urist-worktrees/daemon-cumulative-row-reconciliation/scratch/daemon-cumulative-row/`
  — `launch.py` (Xvfb :106 + DF, region5, GUARD 1 pause) and `prove.py`
  (Phases A + B; the Phase B in the file is the round-2 aligned-window version).
- Scratch daemon state dir: `~/.config/df-agent-harness-scratch-daemon-cumulative-row`
  (journal `events.jsonl`; both 13529 completions at seqs around 20321).
- Watcher log: `/home/mikey/scratch-brew-cancel/df/dfh-events.jsonl`
  (25,015 lines; the two 13529 JOB_COMPLETED rows at bytes 2,366,388 and
  2,378,056).
- Scratch setup used: DF dir `/home/mikey/scratch-brew-cancel/df` (region5
  Udibendok, idle), display `:106`, RPC `5003` (DFHACK_PORT override; the
  dir's `remote-server.json` says 5002, untouched), daemon HTTP `8774`.
  Live DF 25808 (:99/5000) and live daemon (8766) were never touched.
- Log-spawning trick (fort had 0 usable wood; all 5 logs `in_building`):
  Lua `dfhack.items.createItem(WOOD, -1, mat_type, mat_index, unit)` —
  it returns the item id (a NUMBER, not an object) and needs a non-nil unit
  arg; `df.coord:new(x,y,z)` worked once for `moveToGround` and failed once,
  but a created log counts as usable stock even without the move. Do NOT use
  the `create-items` Ruby script — it hung the RPC server (120s timeout,
  DF unresponsive until restart).

## Teardown (at wind-down)

Scratch daemon (PID 1684189) + scratch DF (PID 1682980, cwd
`/home/mikey/scratch-brew-cancel/df`) + Xvfb :106 were to be torn down
after the push; see the wind-down report for confirmation. Ports 5003/8774
to be verified free; live DF 25808 left running.
