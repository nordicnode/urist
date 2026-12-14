# PROOF — RR4-9 model cross-turn repetition (2026-12-14)

Branch `track/rr4-9-repeat-memory` from main `78d4515`. VM only.
Live fort (:99/5000/8766) never touched. Scratch stack
:182 / RPC 5082 / HTTP 8882, brew-warn-base (same pristine save
as thr-ade), recorded at
`~/workspace/df-agent-harness/scratch/rr4-9/stack.json`, torn
down rc=0 and check rc=0 (daemon 43858, DF 43594, Xvfb 43572
all gone, ports free).

## Root cause

thr-ade M1 run (proof/thr-ade/m1-run.jsonl): 53% failure, all
repetition. Reading the run log against the driver code:

- Outcome feedback was **single-turn**: `last_action_results`
  cleared on render. task:farm failed turn 1, was named in the
  turn-2 prompt only, and re-proposed unchanged turn 3.
  dig_to_completion entrance-refused turn 2, re-proposed
  unchanged turn 4.
- The observation was **byte-identical turns 2-4** (same hash,
  tick 391707) and "Recent history: no decisions recorded yet"
  throughout — driver actions never reach the daemon journal
  (loop paused), so the snapshot carries no failure history.
  By the repeat turn, nothing in the prompt said the action had
  already failed.
- build_workshop site-not-free x3 was NOT unchanged repetition:
  the model followed the verified alternative each time and
  units kept walking onto the sites; turn 4 the same pos as
  turn 2 succeeded via auto-relocate. Transient occupancy must
  not be banned forever.
- The live planner loop already has LoopDetector + history
  lines; the M1 driver had neither. That asymmetry is the gap.

## Fix (scripts/m1_driver.py only)

- Run-long failure memory: signature = action + canonical
  kwargs, batch `count` dropped (loop_detector precedent:
  quantity is not identity). Recorded on every executed
  failure (model actions, fallback, exceptions); success
  clears the signature.
- Rendered in **every** prompt as "FAILED ACTIONS THIS RUN —
  DO NOT REPEAT UNCHANGED" (name, params, failure count, last
  turn, reason; cap 8 lines, most recent first). Guidance-off
  group D strips it and disables suppression (ablation
  integrity, same as outcomes).
- **Suppression**: an unchanged re-proposal within
  REPEAT_SUPPRESS_TURNS=3 of its failure is dropped before
  execution, logged `action_dropped_repeat`, and noted in the
  next outcomes. Checked at execution time, so a same-turn
  duplicate of a just-failed action drops too. Window expiry
  allows transient retries. A turn whose every proposal drops
  counts toward stall escalation/fallback.
- Tests: tests/test_m1_driver_repeat_memory.py (11 tests,
  fixtures = the live thr-ade farm/dig/build values, malformed
  kwargs/memory tables).

## Live scratch proof (`run_m1.py`, `m1-run.jsonl`)

Same vehicle as thr-ade: pristine brew-warn-base, scratch
daemon (loop paused, diary OFF, decider rule), real M1 driver
1 day, qwen4-35b-a3b via FreeInference, cost $0.0082.

- 4 model turns, 12 executed, 8 ok / 4 failed = **33% failure
  vs thr-ade 53%**; 3 stale-skipped; 77,030 prompt tokens.
- **Zero executed repeats**: every failure signature executed
  exactly once (task:farm turn 1 no-crop; dig_to_completion
  turn 3 entrance-refused, same box/mode as thr-ade;
  build_workshop mason turn 3 pos [94,92,55] and turn 4 pos
  [93,92,55] — changed parameters following the verified
  alternative, correctly not suppressed, both site-not-free).
- The deterministic leg fired live: turn 4 the model
  re-proposed task:farm {count:2} unchanged **despite** the
  failure-memory section; it was dropped
  (`action_dropped_repeat`, turn 4) and never executed. Prompt
  memory alone does not stop this model re-proposing;
  suppression is what stops the burned execution. Honest
  reading: proposal repetition persists, executed repetition
  is zero.
- dig_to_completion was not re-proposed after its turn-3
  failure (thr-ade re-proposed it two turns later).

Verdict: RR4-9 bar met on scratch — a failed action is not
re-executed unchanged next turn, failure rate 53% -> 33% on
the same fort/save/model, executed-repetition share 100% of
failures -> 0%. Residual: site-not-free remains the top
failure (transient occupancy; auto-relocate exists but did
not fire on these two), and the model still proposes repeats
the driver must drop, wasting a proposal slot.

## Verification

- Targeted: test_m1_driver_repeat_memory + throughput_d +
  emission — 51 passed.
- Full offline suite (exact AGENTS invocation): **9379 passed, 2 skipped, 13 deselected,
  1989 subtests** (705 s; a 3-line malformed-sort guard landed
  after, re-verified by the targeted 11).
- `ruff check scripts/m1_driver.py
  tests/test_m1_driver_repeat_memory.py`: clean.
- Pre-push self-review: logged in HANDOVER entry.
