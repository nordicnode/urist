# SELF-REVIEW — track/m1-stall-counter-reset (pre-push gate)

Re-read the full diff as a critic. Diff: `scripts/m1_driver.py`
(one reset moved + comment), `tests/test_m1_driver_stall_counter.py`
(new, 4 tests), `proof/m1-stall-counter-reset/PROOF.md` (new),
this file (new). Scratch scaffolding under `scratch/` is gitignored
and not in the diff.

## m1_driver.py — the fix

- The only behavioural change: `self.stall_ticks = 0` moved from
  after the fallback try/except to inside the try, after the
  completed daemon call. All other paths untouched.
- No new untrusted-input surface: the reset is a counter
  assignment; no parsing, no new endpoint, no new public API.
- Error path ends the right thing: an exception in the fallback
  still logs `action_error`, still appends to
  `last_action_results`, still ends the TICK (not the run) — the
  only change is the counter is not reset. The next idle tick
  retries the fallback (bounded: once per idle tick, same as any
  other fallback attempt); no new loop, no unbounded retry.
- No duplicated blocks; the comment states the old position, the
  reason, and the R2-25 reference. No stale comments left: the
  pre-existing "Fallback: run the snapshot's suggestion" comment
  above the gate is still accurate.
- The `ok: False` (completed but failed) case still resets: the
  daemon call genuinely ran. Correct per the brief's "fallback
  genuinely ran" wording, and the successful-fallback test pins
  the ok-True case while the errored-fallback test pins the
  exception case.
- Else-branch reset untouched — reviewed and judged correct (see
  PROOF.md §3): at least one action is always dispatched there,
  and the escalation wording depends on it.
- No threshold, mechanism, or prompt change. No README change
  (user-facing doc, no behaviour a user sees).

## Tests

- Four tests, all driver-level through real `run()` with stub
  daemon/model — the same pattern as
  test_m1_driver_throughput_d.py. No live game needed.
- `test_errored_fallback_does_not_reset` was verified failing
  before the fix (idle stall sequence `[1,2,3,4,5,6,1,2]`,
  one attempt) and passing after (`[1,2,3,4,5,6,7,8]`, three
  attempts, escalation present). The other three are
  characterization/regression guards (successful fallback resets,
  unparseable suggestion never resets, returned actions reset).
- Malformed-input rule: no new parser touched (`parse_suggestion`
  unchanged); nothing to add.
- The test file's `_ScriptDaemon`/`_ScriptedModel` duplicate the
  throughput file's helpers rather than importing them — test
  modules are not a shared package, and the duplication is the
  established pattern in this suite (emission vs throughput).
- Full offline suite green (7627 passed, 2 skipped, 13
  deselected) with the exact AGENTS.md invocation; ruff clean.

## Live proof (completed 2026-12-08, re-review)

- The wind-down gap is closed: live before/after on a fresh VM
  scratch stack (:120/5001/8770, proxy :8771), still rebuilt via
  the harness API, before [1..6,1,2] with 1 errored fallback vs
  after [1..8] with 3 attempts and escalation held. Full numbers
  in PROOF.md. Teardown verified (check exit 0, ports free).
- Runner review notes: the before-driver must load from the fix
  commit's parent (HEAD is fixed code now) — patched and the
  loaded source is the unfixed reset position; MAX_TICKS raised
  to 16 after snapshot-503 tick losses, applied to both runs;
  the discarded first before-run is disclosed in PROOF.md.
- Rebased clean onto origin/main ca09834 (no conflicts; the
  m1_driver.py hunk applies unchanged). The remote
  track/m1-stall-counter-reset already existed at the pre-rebase
  tip c2e7bf1, so pushing the rebased branch under that name
  would be a force-push — prohibited. The rebased branch is
  pushed under a fresh name instead (HANDOVER logs-cleanup-diag
  precedent); coordinator merges from there.
- Suite + ruff re-run on the rebased tree: see PROOF.md / commit.

## Findings: none blocking.
