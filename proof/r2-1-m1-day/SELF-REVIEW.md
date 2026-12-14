# SELF-REVIEW — r2-1-m1-day (pre-push gate)

Re-read the full diff as a critic (2026-12-14).
Branch `track/r2-1-m1-day` off main `84bca79`.

## Files

- `src/dfagent_harness/loop_detector.py` — failed attempts
  drop batch `count` from the loop key
  (`_canonical_kwargs(drop_count=ok is False)`), module
  docstring normalisation note.
- `tests/test_loop_detector.py` — TestCountJitterNormalisation,
  5 tests grounded in live/scratch-observed values.
- `HANDOVER.md` — dated branch entry (NOT closed, remainder
  refined).
- `proof/r2-1-m1-day/` — PROOF.md, this file, drivers
  (bringup/relaunch/stage*.lua/monitor), monitor logs,
  stack.json.

## Critic checks

- Untrusted input: kwargs come from model replies via the
  planner. `observe` already validates types (dict kwargs,
  str action/reason/goal_key, bool/None ok, int/None tick)
  and raises on malformed. The change only removes one key
  from a copy before canonical JSON; a malformed count
  (str/None/set) on a failed attempt is dropped without
  raising (pinned by test), non-JSON values elsewhere still
  raise ValueError. Caller's dict never mutated (new dict
  built). No new endpoint, no HTTP/Lua parsing touched.
- Error paths: no new failure mode. Detector verdicts still
  never end tick/run (planner `_handle_loop_verdict`
  unchanged). Severity/block bar unchanged — only key
  identity for failed attempts merges across count jitter.
- False-positive risk: succeeding attempts keep count, so
  production batches cannot merge into a repeat loop
  (pinned). Failed attempts merge only when action + all
  other kwargs + normalised cause are identical — site/job
  splits pinned by test. A goal legitimately retrying with
  different counts against a transient cause could now
  block at the 4th failure where before it needed the same
  count; that is the intended loop definition (same action,
  same cause, no progress), and the block is cause-gated,
  not a timer.
- Persistence: pre-fix detector state files carry count in
  history kwargs; those entries key apart from post-fix
  attempts and age out of the 24-attempt window. No wrong
  block: merging only happens among post-fix failed
  attempts. Import validation unchanged.
- Duplication/stale docs: normalisation rationale lives in
  the module docstring next to the other stripping rules;
  AGENTS.md/docs do not describe detector keying in detail
  (checked: no count-keying claim to update).
- Proof honesty: PROOF.md verdict is NOT CLOSED; attempts,
  staging, cadence limits, and the fix's missing live
  firing leg are all stated. No claim that the block fired
  in scratch. Live-journal block rows cited by id.
- Scratch discipline: stack recorded before run, teardown
  + check rc=0, PIDs/ports in PROOF.md. Live fort untouched
  (read-only journal queries).

## Gate results

- Focused: `pytest tests/test_loop_detector.py -q` — 39 passed.
- Full offline suite (exact AGENTS invocation): 9182 passed, 2 skipped, 13 deselected, 1973 subtests, exit 0 (465.83s)
- Ruff: clean on changed src/test files.
- Pre-push self-review: this file; coordinator log entry
  appended at push.
