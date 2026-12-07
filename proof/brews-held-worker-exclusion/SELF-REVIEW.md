# Pre-push self-review — brews-held-worker-exclusion

Re-read the full diff as a critic before pushing. The diff is
tests-only: 4 new tests (1 in `tests/test_materials.py`, 3 in
`tests/test_daemon.py`), a `queued_workers` parameter on the
`TaskBrewGuardTests._state` helper, and the `proof/` files. No
production code changed — the brief's named refinement was
verified unsafe and deliberately not applied (see PROOF.md
§2–§4), so there is no production diff to review.

## Gate checks

- **Untrusted input:** no new function takes untrusted input.
  The new tests stage hand-built state dicts for existing
  functions (`materials.brews_held`, `Daemon.run_task`); no
  new parsing, no HTTP body, no Lua JSON consumer touched.
- **Error paths:** no error paths added or changed. The guard
  tests assert the existing refuse path (`ok: False`,
  "cannot brew: material shortage", `act` not called) and the
  existing allow path (`ok: True`, `act` called once).
- **Duplication:** the three new guard tests share the
  existing `_state` / `_run_brew` helpers; the 7-shape allow
  and refuse tests differ only in `stock` (8 vs 7) and the
  asserted outcome — that mirrors the existing pair
  `test_claimed_brew_counts_once_guard_allows_second` /
  `test_two_real_brews_still_block`, which are kept as-is.
  No block was copied that should have been a helper.
- **Stale comments/docs:** the new test comments state why
  each shape exists, including the reason the worker
  exclusion is rejected; they agree with `held_count`'s
  docstring and the pre-existing
  `test_brews_held_counts_worker_set_queued_brew`. The
  `_state` helper comment was extended, not left stale, for
  the new `queued_workers` parameter. PROOF.md's consumer
  table was checked against the current line numbers.
- **New public endpoints:** none.
- **Fixture values grounded in live-observed game values:**
  the 7/1/8→7 shape is the live-observed 2026-12-05 shape
  (queued=7, in-flight=1, held=8 with 7 real brews); job ids
  1–7 / 42 / 100 are test staging values in the same style as
  the pre-existing tests, not game values. The worker value
  100 matches the citizen id used by the pre-existing
  worker test. No DF enum, gametype, or screen name is
  encoded.
- **Negative control:** the exclusion was applied
  temporarily, confirmed to break exactly the 2
  worker-pinning tests (held 0 instead of 1), and reverted;
  `git diff` shows only the two test files plus `proof/`.
  The `.venv` symlink in the worktree is untracked and is
  NOT staged (never `git add -A`).

## Findings

None. No issues found; nothing in the diff was changed as a
result of this review.

## Verification

- Targeted tests: 30 passed (26 baseline + 4 new).
- Full offline suite (AGENTS.md invocation): 7473 passed,
  2 skipped, 13 deselected, 1680 subtests passed in 316.69s.
- Ruff: `ruff check` on `src/dfagent_harness` + the two touched
  test files: All checks passed (ruff 0.17.6). Repo-wide
  `ruff check .` shows 40 pre-existing errors, all in other
  tracks' `proof/` scratch scripts — none in this diff.
