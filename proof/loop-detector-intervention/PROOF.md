# PROOF — loop-detector-intervention

Branch `track/loop-detector-intervention`, base `origin/main` @
`e5bb731`. Item: HANDOVER gap register R2-1 (loop detector
intervention). No M1 day run. Live S2 never touched; all live
work on a VM scratch stack (:135 / RPC 5034 / HTTP 8810, checked
free before use).

## 0. Verdict

**Intervention is real in the planner path, but it did not
survive a daemon restart (LP-6).** Detection, severity
escalation, backoff, cause-gated blocking, and snapshot
surfacing all already existed and are proven live below through
the external-decider path. The smallest remaining gap: the
general failure memory (`Planner._failed`) was per-daemon-run —
only the craft-futility block was journal-rebuilt — so every
restart reset every other known loop block and the loop
re-ran (six backoff-spread failures, ~20 min at the production
180 s backoff) before severity 2 re-blocked it.

**Fix:** rebuild the general failure memory from the durable
journal at Planner construction, mirroring the craft-futility
rebuild (audit #12 follow-up), with the same rewind guard.
Live-proven: after a daemon restart on the same state dir, the
first repeated futile decision came back `blocked` with zero
new failed executions (4 before, 4 after), and the snapshot
Attention section named the block.

## 1. Map: detection + intervention (before this track)

Detection — `src/dfagent_harness/loop_detector.py`:
- Key = action + canonical kwargs + normalised reason
  (digits → `#`, transient occupancy/advice stripped); goal_key
  rides along for reporting, not part of the key.
- `repeat`: same key 3 consecutive attempts
  (`REPEAT_THRESHOLD=3`, :99). `recurring`: 3 failures of one
  key inside the last 12 attempts (`RECURRING_WINDOW=12`, :100).
  `cycle`: period 2–3 repeating twice in full.
- Severity: 1 on first detection; rises on recurrence after an
  episode closes, and within an open episode every
  `ESCALATION_EVERY=3` verdicts (:116) — an unbroken streak
  reaches severity 2 at its 4th verdict.
- Fed once per executed action from the planner only:
  `Planner._feed_loop_detector` (planner.py:7756) — act()
  actions via `_finish_action`, `ui:` actions inline. A failed
  action keys on its failure cause, a succeeding one on its
  rationale. Blocked/backoff/deferred rows are NOT fed.
  External-decider decisions reach it because
  `ExternalDecider.decide` returns Decisions into the same
  planner tick (decision_llm.py:2022); the HTTP
  `POST /v1/actions/*` route does NOT feed it (see §4).

Intervention — `Planner._handle_loop_verdict` (planner.py:7958):
- Severity 1: journal `loop_detected` once per episode. Alert
  only.
- Severity ≥ 2: goal into backoff (`_record_failure`, 180 s
  production), `note_intervention` (next detection escalates),
  and — only when the action FAILED — `_block`
  (planner.py:8046) records (action, goal_key, site) in the
  failure memory and journals `loop_blocked`. A succeeding
  repeat is never cause-blocked (legitimate production).
- Enforcement: execute loop checks `_is_blocked`
  (planner.py:7230, :8667) before backoff; a matching decision
  is recorded `blocked`, never executed, and the tick's slots
  go to the next decision.
- Clearing: cause-gated, never a timer — `_prune_failures`
  (planner.py:8648) at tick start drops records whose cause
  cleared (`_cause_still_holds`; unknown causes fail closed),
  journalling `loop_unblocked`.
- Model feedback: `Planner.loop_warnings` (planner.py:8676) →
  Attention priority-1 `LOOP:` lines in the daemon snapshot
  (daemon.py:5826) and the HTTP snapshot route
  (routes_observe.py:348); backoff goals surface separately
  via `blocked_goals`.
- Restart (the gap): detector history/severity, `_failed`, and
  `_last_failure` were in-memory per daemon run. Only the
  craft-futility block/count/backoff was journal-rebuilt
  (`rebuild_craft_futility`). LP-6 in the gap register.

## 2. The fix

`src/dfagent_harness/planner.py`:
- `Journal.loop_block_history` (:5144): newest 1000
  `loop_blocked`/`loop_unblocked` events, oldest-first for
  replay; limit validated like `craft_futility_history`.
- `rebuild_loop_blocks` (:5525): replays events by id —
  `loop_blocked` sets (action, goal_key, site), later
  `loop_unblocked` clears it. Parses the exact detail shape
  `_block`/`_prune_failures` write (site `[x, y, z]` or 6-int
  box). Craft-futility rows are skipped (the craft rebuild
  owns that block + count + backoff). Malformed rows are
  skipped, never raised over; a non-int tick engages the block
  with no engagement tick (fail closed).
- Planner construction merges rebuilt blocks into `_failed`
  (never overwriting the craft record) and keeps per-key
  engagement ticks in `_loop_rebuilt_ticks`. A journal failure
  rebuilds to no blocks, never kills startup.
- `_prune_rebuilt_loop_blocks` (:8601), called at tick start
  beside the craft twin: tick ≥ engagement confirms (marker
  drops, cause check governs); tick < engagement = rewound
  past it — block undone and `loop_unblocked` journalled so a
  later restart cannot resurrect it. Year-local-tick caveat is
  the craft guard's (a year-boundary restart can clear a
  late-year block; cost is one re-discovery, never a wedge).

Not changed: detector thresholds/severity, backoff, cause
checks, snapshot rendering. The detector's own history still
resets on restart — the block is the intervention, and it now
survives; severity re-escalation after a restart starts from
the block, not from re-execution.

## 3. Live proof (scratch only)

Stack: own DF copy `scratch/loop-detector-intervention/df`,
clean base `region2-00125-04-01` (125-04-01, 7 citizens,
drink 38, loaded paused), Xvfb :135, RPC 5034, daemon HTTP
8810, decider `external`, diary off. Proof-only compression:
`planner_interval` 5 s and `backoff_s` 1 s (production 30 s /
180 s) so the failure sequence fits the run; thresholds and
code paths are production. Scripts: `start_scratch.py`,
`probe.py`; raw record `results.jsonl`.

Phase 1 — repeated futile decision via
`POST /v1/decider/decision`: `labor_toggle unit_999999 BREWER`
(goal `loop-proof:labor`), once per tick:
- Attempts 1–4 executed and failed: `no citizen matching
  999999` (decision rows 1, 3, 5, 7; ticks 101323–102986).
  The safety net's `ui:appoint_noble` interleaved, so the
  shape detected was `cycle`: severity 1 at attempt 3
  (event 64), severity 2 at attempt 4 (event 70) →
  `loop_blocked` event 71, tick 102986.
- Next submission: decision row 9, status `blocked`,
  `blocked: no citizen matching 999999` — not executed.
  Failed executions: 4.

Phase 2 — daemon restart (pid 84460 → 85019, same state dir
and journal; stack re-recorded with the new pid):
- Same submission: decision row 11, tick 104320, status
  `blocked`. Failed executions still 4 — zero re-execution.
  Before this fix the block reset on restart and this
  submission would have executed and failed again.
- `GET /v1/snapshot` Attention names it:
  `[P1] LOOP: labor_toggle is blocked — no citizen matching
  999999 Do not retry it at this site; ...` (the LOOP line
  names action + cause, not goal_key; the probe's first
  snapshot check looked for the goal_key and was corrected —
  both records are in `results.jsonl`).

Incidental, also rebuilt across the restart: the safety net's
`ui:appoint_noble` loop-blocked itself (event 66, "no Dwarf
Fortress window found on display :135") and its LOOP line was
still in the post-restart snapshot.

Teardown: `teardown_scratch.py teardown --stack
scratch/loop-detector-intervention/stack.json` → rc 0,
"stack 'loop-detector-intervention' is DOWN (all pids gone,
ports free)" — daemon 85019 SIGTERM graceful, DF 84311
SIGKILL after cwd verification, Xvfb 84289 SIGTERM.

## 4. Residual gaps (named, not closed here)

- `POST /v1/actions/*` (routes_actions.py) executes directly:
  no loop-detector feed, no `_is_blocked` check, no decision
  journal row. An external caller repeating a futile action
  there (MCP `act`, m1_driver) is never detected or blocked.
  Wiring it needs a canonical action/kwargs/goal mapping for
  the alias routes and a decision on whether manual operator
  actions should be blockable — a separate track, not the
  smallest safe change.
- Detector history/severity and `_last_failure` backoff still
  reset on restart (only engaged blocks survive). A loop that
  had not yet reached severity 2 re-establishes from zero.

## 5. Tests

New `PlannerLoopBlockRebuildTests` (5 tests,
tests/test_planner.py), grounded in the live journal shapes
(bed site [94, 101, 175] from the 2026-11-29 R2-1 run):
open-block replay + unblock clear, craft-row exclusion,
malformed-row table, history window/limit validation, restart
resumes block and refuses the repeat (different site not
blocked), rewind clears + journals + does not resurrect.

Full offline suite (exact AGENTS.md invocation): 7788 passed, 2 skipped, 13 deselected, 1762 subtests passed in 363.78s (rc 0).
Ruff: clean (`ruff check src/ tests/test_planner.py proof/loop-detector-intervention/*.py`, rc 0).
