# SELF-REVIEW — edem-rebuild-restore (pre-push gate)

Gate run 2026-12-06 ~20:40 PST by the successor track agent, on the
full branch diff `85d6bf4..dbe4ef6` (11 files, +862/−22), read as a
critic, not as the author. Scope: the fix commit `88ee03b` (prune +
resume precondition + 6 new tests + 1 fixture change), the proof-script
fix `3c06c5a`, and the checkpoint/PROOF commit `dbe4ef6`.

## Checks

- **Untrusted input.** No new untrusted-input parsers. The prune
  reads the jobs list from the tick's snapshot state (already-shaped
  data); the new flag check uses strict `is True` on both spellings
  (`suspend` / `suspended`), so a non-bool value can never read as
  set. The malformed-value handling in `_prune_suspended_map`
  (non-int / non-iterable value drops the whole unit record) is
  pre-existing and untouched. The resume precondition reads the flag
  from `target_before`, the fresh re-read the action already did
  (VG-26) — no new read path.
- **Error paths.** The resume precondition raises `_Fail`
  ("precondition") BEFORE `_helper_or_fail` — no flag is written,
  and the failure kind matches the missing-job precondition shape
  (stale-suspend). A failed resume leaves the map untouched:
  the tick() bookkeeping gates the map update on `effective_ok`
  (verified in `planner.py` ~7060–7140: suspend sets, resume pops,
  only when `effective_ok`), so the prune drops the stale entry
  on the next tick and the goal backs off at most once. Suspend
  is untouched by the new branch (`if not suspend and not before`).
- **Duplication.** None added. The flag check lives in the one
  shared `_prune_suspended_map` body (both maps), and the
  precondition lives in the one `_set_job_suspended` all resume
  calls go through. No copied blocks.
- **Stale comments / docs.** All touched docstrings were updated
  in the same diff (`_set_job_suspended`, `resume_job`,
  `_prune_suspended_map`, both prune wrappers, both
  `eat_boundary_actions` / `construction_boundary_actions`
  docstrings). Each cites live decision 221 / tick 181185.
  No stale comment left behind.
- **Endpoints.** No new public/HTTP endpoints. No new action.
  The malformed-input test rule needs nothing new (no parser
  touched).
- **Tests.** The replaced `test_resume_is_idempotent` is correct
  to remove: ok=1 on a clear flag is the bug being fixed, not a
  behaviour to keep. The set-flag resume path stays covered by
  `test_resume_clears_flag` ("suspend" spelling) and
  `test_resume_with_suspended_key_set_still_ok` ("suspended"
  spelling). The `test_exact_target_suspend_addresses_the_need`
  fixture change (tick-3 state `state` → post-suspend fresh
  collect `after`) is legitimate and documented: replaying the
  pre-suspend state would model a rewind, where dropping the
  entry is exactly this fix. Fixture values are the classes'
  established live-grounded values (hunger 1019 post-meal,
  job 5754, unit 15196) — no new invented game values.

## Findings

- None blocking. Two observations, both non-defects (above):
  the idempotency test replacement and the fixture change are
  each correct and documented.
- The proof scripts were read in full: `start_scratch.py`
  (edem template, own tree/display/ports), `checkpoint.py`
  (verifies the save landed before copying), `probe.py`
  (lightweight reads only), `watch_journal.py` (sqlite reads
  only), `scratch_client.py` (correct `/v1/actions/{name}`
  endpoint). No issues.

## Verdict

Gate PASSED for the branch push. The offline bar is fully met
(suite green, ruff clean — see PROOF.md). **Not a merge verdict:**
the live before/after proof is BLOCKED (liaison meeting modal —
see PROOF.md "Blocked"), so the uniform bar's live leg is
outstanding and the track must not merge until it is proven or
the coordinator re-scopes it.
