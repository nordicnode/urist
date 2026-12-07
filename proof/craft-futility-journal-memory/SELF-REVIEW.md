# SELF-REVIEW — craft-futility-journal-memory

Pre-push self-review gate (standing rule): re-read the full diff
as a critic, not as the author. Diff: `src/dfagent_harness/
planner.py` (+284/−5), `tests/test_planner.py` (+380, 9 new tests
+ 3 helpers). No push is made by this track; this review is for
the coordinator's merge gate.

## Checked

- **Untrusted input.** The only new parser of untrusted input is
  `rebuild_craft_futility()` (journal rows: SQLite content that
  can predate this code and can be hand-edited). It validates
  everything: non-list input → empty state; non-dict rows skipped;
  kind must be `loop_blocked`/`loop_unblocked`; detail must be a
  str containing the marker AND `goal=needs:craft`; reason is the
  text after the last ` :: ` (whole detail when absent); tick must
  be a non-bool int (else None — fail closed, the rewind guard then
  cannot compare and the block stands); `at` must be numeric
  (else 0.0 — backoff reads expired); the focus regex can only
  yield ints (`int()` guarded by `try/except ValueError`).
  Malformed-input tests pin all of these
  (`test_rebuild_skips_malformed_rows`). `Journal.
  craft_futility_history()` validates `limit` exactly like
  `eat_suspend_history` and passes the marker as a bound parameter
  (the marker contains no LIKE wildcards). No other function in
  the diff parses untrusted input.
- **Error paths end the right thing.** The construction rebuild is
  wrapped in `try/except` (never kills startup — mirrors the VG-23
  eat rebuild); the tick() guard call is wrapped like the prunes
  (advisory, logs `planner_error`, never kills the tick). The guard
  itself fails closed on a malformed/missing tick (block stands).
  A journal failure rebuilds to the empty state; the loop then
  re-derives the count from the next queues, as before.
- **No duplicated blocks.** One finding, fixed during review:
  `rebuild_craft_futility()` built the empty-state literal twice
  (`empty` + `state`). Removed — a single `state` literal is built
  up front and returned for non-list input.
- **No stale comments or docs.** The two "never persisted" comments
  (`_last_failure`, `_craft_futile`) are corrected to name the
  rebuild. No docs mention the block (checked `docs/`,
  `HANDOVER.md` — zero hits for the marker), so no doc update is
  owed. The `CRAFT_FUTILE_REASON` / "fell from" format contract
  comment is untouched and still true: the rebuild parses the same
  format `_cause_still_holds` parses.
- **No new public endpoint**, so no endpoint test is owed. No new
  schema, no new journal writes at construction (rebuild is
  read-only); the only new journal write is the guard's
  `loop_unblocked`, which the existing replay consumes.
- **Ordering hazard caught by reading, not by tests.** The rebuild
  was first placed right after the `_craft_futile` init — before
  `self._failed = {}` exists — which would have raised
  `AttributeError` inside the `try`, silently swallowed by the
  `except`, leaving the rebuild a no-op. Moved below the `_failed`
  init with a comment saying why. Verified by the smoke run and by
  `test_restart_rebuilds_block_and_count_from_journal` (would have
  failed on the old placement: `_failed` empty).
- **Scope.** Only the craft-futility block is rebuilt. No other
  backoff state touched; threshold (`CRAFT_FUTILE_MAX` = 3, block
  on the 4th queue) and engagement rule unchanged; `_prune_failures`
  deliberately NOT changed (it must not reset the count — the
  re-test-after-labor-gain path relies on the count surviving the
  prune). The `_craft_futility_observe` change is one condition leg
  (unknown needy), active only for rebuilt records (fresh state has
  `focus` None, so the first conjunct already fails) plus the
  malformed-citizen case where the id is genuinely unknown — both
  correct under the new leg.
- **Tests.** 9 new tests, all passing (25 in the class). The
  restart tests use the real drive (4 mocked-`decide`/`act` ticks
  engaging the real block) plus a fresh Planner over the same
  journal file — the restart shape, not a mock of the rebuild.
  The rewind test pins the guard distinctly from the cause check
  (focus still below engagement focus at the rewound tick). The
  retest test pins the unknown-needy leg (count 3 → 4). One test
  failure found during development (`backoff` instead of
  `executed` in the retest test) was real behavior — the rebuilt
  backoff record stamped at the engagement seconds ago still
  applies — fixed in the test with `backoff_s=0.0`, mirroring the
  existing live test, with a comment; no production code was bent
  to fit the test.

## Findings

- Fixed during review: duplicated empty-state literal (above);
  rebuild placement before `_failed` existed (above).
- No outstanding findings. No issues left open.

## Verification (run by this track)

- `tests/test_planner.py -k CraftFutility`: 25 passed.
- Craft + eat-rebuild selection: 36 passed.
- Full offline suite (exact AGENTS.md invocation): 7492 passed, 2
  skipped, 13 deselected, 1684 subtests passed in 308.47s (exit 0).
  (Started before the self-review dedup fix; that fix is
  behavior-neutral and the affected selection was re-run after it:
  36 passed.)
- `ruff check` on both touched files: all checks passed.
- Live scratch demonstration: not run — see PROOF.md for why.
  No scratch stack was started, so no teardown was needed.
