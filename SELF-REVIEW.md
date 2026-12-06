# SELF-REVIEW.md — hal-decider-bridge (pre-push)

Branch `track/hal-decider-bridge`, base `origin/main` @ `4394e60`.
Reviewer: the track agent, before push. Live daemon / live fort
S2 untouched throughout; all verification offline or on scratch.

## What changed

Purely additive bridge, Shape B only (see STATE.md for the file
list). The `llm` path is untouched except the config-value
addition (`"external"`) and the `_model_decider` branch; the
FreeInference / Free Pi provider chain stays in the tree,
tested, and working — the trial is temporary and ends by
flipping config back to `"llm"`. No diary-writer change. No
Shape A. No cron created, no live deploy, no live config flip.

## What was checked

- New tests: `tests/test_hal_decider.py` — 30 passed,
  11 subtests passed (inbox consume-once/overwrite/loop
  counter; body-validation malformed table; decider empty /
  fresh / idle / stale (age 3) / fresh-boundary (age 2) /
  invalid / malformed-entry-never-raises / no-loop-tick;
  `_is_model_decider`; config + `_model_decider` for all
  three values; journal `hal` rows + `hal`-with-reason raises;
  HTTP routes auth / overwrite / 400s / prompt parity
  (byte-identical to `ModelDecider._prompt` on the same
  snapshot) / waiting flag; worker CLI post-invalid exits 2
  without a daemon, fetch against a test server with the
  token never printed).
- Zero-provider-calls is tested, not asserted: the decider
  tests inject a transport that raises `AssertionError` if
  ever called, and every decide() path runs against it.
- Ruff: clean on all changed files (`ruff check src
  tests scripts docs` to be confirmed by the full-suite run).
- Full offline suite: running with the exact AGENTS.md
  invocation (see `/tmp/hal-bridge-suite.log`); result to be
  recorded in STATE.md before push. [DONE: 7072 passed,
  2 skipped, 13 deselected, 1532 subtests; ruff clean —
  after the `loop_tick` getattr fix below.]
- Scratch live verification: pending (see STATE.md §Remaining).
  [DONE — see PROOF.md.]

## Verification findings (added after the scratch run)

5. **`loop_tick` off-by-one, found live.** `_record_snapshot`
   runs before `planner.tick()` increments `planner.ticks`,
   so the cached snapshot for tick N was stamped `N-1`
   while the decider's counter reads `N` at that tick's
   decide(). Fixed by stamping `ticks + 1`; scratch then
   showed loop_tick 1 for tick 1 and 2 for tick 2, matching
   the decider counter. Without the fix every HAL decision
   would have aged one tick faster than designed.
6. **Mid-tick journal reads undercount.** A read taken while
   a tick is still in its postcondition phase shows only
   the deferred rows — executed rows land at `_finish_action`
   after the batch collect. The first HAL tick briefly looked
   like "only the dig landed"; the full row set was there
   once the tick finished. All PROOF numbers come from
   finished ticks only.
7. **The cook trap, caught before it cost a tick.** The
   catalog says `queue_job cook` produces nothing (live
   2026-12-04) — cook only via a `PrepareMeal` manager
   order. The HAL decisions used the manager order, and a
   `PrepareMeal` job was active afterwards. Food still fell
   57 → 37: one cook job cannot outpace 32 dwarves eating.
   That is a fort-economy finding, not a bridge defect, and
   it is recorded as such in PROOF.md rather than smoothed
   over.

## Things I got wrong / corrected

1. argparse: `--daemon-url` / `--state-dir` were top-level
   only, so `hal_decider.py fetch --daemon-url ...` failed
   with "unrecognized arguments". Fixed with a shared parent
   parser so the flags work before and after the subcommand.
   (Caught by my own tests, not by review.)
2. `test_fetch_against_test_server`: `GET /v1/snapshot`
   503s with "no DFHack client" when the test server has no
   client attached. Fixed by attaching a dummy client object
   — the cached path never calls it. (Caught by my own test.)
3. The route test's staleness proof was fragile: the shared
   module inbox's loop counter grows across tests in one
   process, so a hardcoded `base_loop_tick=0` could age out.
   Fixed by basing the posted decisions on the inbox's
   current loop tick.
4. Full-suite first run: 7 failures in
   `TestSnapshotLoopWarnings` — my fresh-path `loop_tick`
   edit read `_planner.ticks` directly, and the tests' fake
   planner stub has no `ticks`. Fixed with
   `getattr(_planner, "ticks", None)`; the 15 warning tests
   plus the 30 hal-decider tests then passed (45 passed).
   The full suite was re-run after the fix.

## Known gaps / honest notes

- The brief's first draft said the decider should "raise" on
  empty/stale/invalid; I return a fallback attempt instead,
  because raising collapses all three cases to the planner's
  single `"decider_error"` reason. This is deliberate and
  documented in the code, STATE.md, and the design — it is a
  deviation from the draft wording, not from its requirement
  (distinct reasons preserved).
- Staleness uses the added `base_loop_tick`, not arrival
  time (arrival-time staleness is unreachable for a
  pop-on-read inbox). A decision without `base_loop_tick`
  skips the check; the worker always sends it.
- Planner changes were required despite the brief's "no
  planner changes" line: `log_decision` would have raised
  `ValueError` on `"hal"` at journal write, and the
  survival ladder would have treated HAL ticks as rule
  ticks. Both are minimal, mechanical, and covered by tests.
- `ExternalDecider` inherits `ModelDecider`'s transport
  plumbing but never calls it; the inheritance is for
  `_validate` / `_prompt` / `_catalog` reuse only. A future
  reader could mistake it for a provider decider — the class
  and module docstrings say otherwise.
- Scratch live proof (HAL share, fallback cases, restart
  drop, zero provider traffic, prompt parity on the real
  fort) is still to run; this review covers the offline
  gates only. Do not push before the suite is green AND the
  scratch proof is written.

## What was NOT done

- No merge, no deploy, no live config flip, no cron.
- No change to the diary writer, the provider modules, or
  any `llm`-path behavior.
- No credential rotated, re-issued, or exposed; the scratch
  token is its own state dir's token, never the live one.
