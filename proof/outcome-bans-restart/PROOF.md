# Outcome bans / failure memory across daemon restarts — proof

Branch `track/outcome-bans-restart` off main `0b5001c`. Scratch
stack: display `:118`, DFHack RPC 5018, HTTP 8803, state dir
`~/.config/df-agent-harness-scratch-outcome-bans`, DF tree
`scratch/m2-embark/df`, save `outcome-bans-zok` (copy of
`food-zok-20261212-01051-11-21`, edible 0, 26 citizens; copy
deleted after teardown, scratch RPC port restored 5018 ->
5001). Live fort read-only throughout (only its journal was
read, for fixture shapes). Driver: `driver.py`; logs
`establish.log`, `daemon-restart.log` (+ `daemon-status.json`),
`restart-check.log`, `expiry.log`, `rewind.log`; journal
`journal.db` (the scratch daemon's own).

## Root cause (what survived a restart before this track)

- Loop blocks (`_failed`): already rebuilt from the journal
  (LP-6, `rebuild_loop_blocks`) with a rewind guard. Craft
  futility likewise. The track brief's "~20 min re-establish"
  premise was stale for blocks.
- Outcome bans + pending expectations (`OutcomeTracker`):
  per-daemon-run only. The journal carried `outcome_*` rows
  but nothing replayed them, so every restart (VM replacements
  restart the daemon often) forgot every ban and the fort
  re-ran the known-failing route for another full window
  (3600-7200 ticks) before re-failing. Recovery clears
  (`clear_need`) were not journaled at all, so a naive replay
  would have resurrected lifted bans.
- LoopDetector history/episodes/severity + `_loop_logged`:
  per-daemon-run. A loop below severity 2, or one whose block
  had cleared, re-established from zero after a restart. The
  journal cannot rebuild it (`loop_detected` rows carry
  neither kwargs nor the normalised reason; decision rows
  carry the rationale, not the failure cause keyed on).

## Fix

- `outcome.rebuild_outcome(events)`: replays `outcome_*`
  journal rows at Planner construction (LP-6 pattern).
  Expected opens pending (repeat never extends), verified
  lifts ban, failed bans until verdict abs tick + 2 windows,
  dropped closes, `outcome_cleared` removes both. Malformed /
  undatable / metric-mismatched rows skipped, never raised.
  A pending window that elapsed wholly unobserved across
  downtime drops unverifiable instead of failing on an unseen
  peak. Ban expiry is a function of absolute tick, so a ban
  expiring during downtime reads expired on the first clock.
- `outcome_cleared` journaled on need recovery and on rewind
  prune, so replay never resurrects a lifted/void ban.
- Rewind (LP-25): `OutcomeTracker.prune_rewound` drops a ban
  whose verdict tick is ahead of the live clock (restart onto
  an older save or mid-run reload) and journals the clear;
  void pending expectations already dropped in `observe`.
  Bans do NOT persist across a rewind: the failure is
  fort-state evidence (workers busy, box empty) from a
  timeline that no longer happened.
- LoopDetector `export_state`/`import_state` (malformed state
  restores nothing) snapshotted atomically to
  `loop-detector-state.json` beside `journal.db` after every
  observation, restored at construction, with the snapshot's
  absolute tick settled against the first live clock: behind
  it = void timeline, memory dropped + `loop_detector_reset`
  journaled + fresh snapshot written.

## Live scratch proof (real mechanics)

Staging disclosed, same as outcome-verify: the gather decision
is staged in the driver (pending PrepareMeal orders block the
rule engine's own gather branch on this save); `act()`,
collects, outcome recording/judging, escalation, daemon and
planner restarts are all real. Gather box
`[80,89,55,90,99,55]`.

- Establish (`establish.log`): gather executed ok, expectation
  recorded (deadline abs 424127078), all 24 GatherPlants jobs
  suspended (ok=1 without yield), advanced 360280 -> 364661.
  Tick: `outcome_failed food:gather: eat_now never rose above
  0 in 3600 ticks`, repeat dropped, blocked diagnosis naming
  cook/butcher/fish/farm. Status `outcome_failed_routes
  ['food:gather']`. PHASE establish OK.
- Daemon restart (`daemon-restart.log`, `daemon-status.json`):
  scratch daemon run 1 pid 33153 stopped; run 2 pid 35131
  (same state dir/journal, loop paused) —
  `GET /v1/control/daemon` planner outcome
  `{'outcome_pending': [], 'outcome_failed_routes':
  ['food:gather']}`: the ban was rebuilt from the journal at
  daemon startup. Stopped again.
- Planner restart-check (`restart-check.log`): fresh Planner
  on the same journal rebuilt the ban with its reason; staged
  gather repeat dropped, blocked diagnosis instead of the
  repeat. PHASE restart-check OK.
- Expiry (`expiry.log`): ban until year-tick 371861 (verdict
  364661 + 7200); advanced 364664 -> 372783, fresh Planner,
  staged gather executed again with a new expectation
  (deadline abs 424139583), `outcome_failed_routes []`.
  PHASE expiry OK.
- Rewind (`rewind.log`): pre-failure save copy reloaded
  (tick 360278, paused verified). Fresh Planner tick:
  `outcome_cleared food:gather cleared: the fort rewound past
  the failure verdict (tick 424123478 < 424127861)`, void
  pending expectation `outcome_dropped ... clock rewound`,
  staged gather executed. PHASE rewind OK.

## Gate

- `tests/test_outcome_bans_restart.py`: 13 tests (live-row
  rebuild/expiry, pending rebuild, unobserved-window drop,
  verified/cleared lift, rewind prune, malformed rows,
  detector state roundtrip + malformed state, planner restart
  ban, rewind restart + no resurrection, recovery clear
  journaled, detector memory across restart, detector rewind
  drop). Fixtures grounded in live S2 journal rows 5411/5429.
- Focused outcome + loop-detector: 61 passed.
- Full offline suite (exact AGENTS.md invocation): 8726
  passed, 1 skipped, 18 failed — every failure environmental
  (13x ENOSPC from the home disk quota in pytest's terminal
  writer, 5x sparse-checkout-missing `scenarios/`); all 18
  rerun green (17 passed, 1 skipped) after adding `scenarios`
  to the sparse checkout. Focused planner+outcome+loop rerun
  after final edits: 586 passed.
- Ruff: clean on outcome.py / loop_detector.py / planner.py /
  tests / driver.
- Pre-push self-review: logged in coordinator log.
- Teardown: `teardown_scratch.py teardown --stack
  proof/outcome-bans-restart/stack.json` rc=0 — DF pid 37881
  SIGKILLed, Xvfb pid 25054 SIGTERM exited, stack DOWN, ports
  5018/8803 free, display :118 socket gone. Scratch daemon
  (pids 33153/35131) stopped via scratch_daemon stop during
  the restart leg. Scratch DF remote-server port restored
  5018 -> 5001; save copy deleted.

## Notes / limits

- Home disk quota was exhausted at track start (worktree
  checkout failed); freed by deleting the regenerable
  `~/.cache/pip` (1.7 GB). Worktree is a sparse checkout
  (src/tests/scripts/docs/systemd + proof dirs); `.venv` is a
  symlink to the main repo's.
- `outcome_history` reads the newest 1000 outcome events; a
  still-open ban older than that window is lost on restart
  (one fresh chance, never a wrong ban) — the LP-6 tradeoff.
- Detector snapshot from a different fort in the same state
  dir with a higher tick would be inherited; same exposure as
  the journal rebuilds, rewind guard covers the tick order.
