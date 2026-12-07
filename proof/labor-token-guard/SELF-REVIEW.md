# SELF-REVIEW — labor-token guard (pre-push gate)

Re-read the full diff as a critic (2026-12-06 ~23:45 PT).
Files: `src/dfagent_harness/actions.py` (+163),
`tests/test_actions.py` (+67), `docs/ACTIONS.md` (1 bullet).

Note: the repo-root `SELF-REVIEW.md` already holds another
track's review (edem-suspend-never-resume, from the base commit),
so this track's review lives here, next to its PROOF.md.

## Checks

* **Untrusted input validated.** `labor` comes from the model via
  the daemon. `_validate_labor_token` handles: non-string
  (None/int/list — precondition, never a TypeError out of `act()`),
  empty string, wrong case (`plant`→PLANT), unknown tokens. A
  >80-char token is truncated in the reason so a pathological
  token cannot bloat the response/journal. `unit` validation is
  unchanged (pre-existing empty-name / no-citizen preconditions).
* **Error paths end the right thing.** The guard raises
  `_Fail("precondition")`; `act()` maps it to ok=0 /
  error_kind=precondition — nothing written, outcome known.
  Verified live (3 failures) and offline (15 subtests).
* **No duplicated blocks.** The guard is one function called once
  at the top of `labor_toggle`; the suggestion logic is one
  helper. The "Valid labors include" sample string appeared in
  two branches — **fixed during review** by hoisting it to
  `_LABOR_SAMPLE`.
* **No stale comments or docs.** `docs/ACTIONS.md` `labor_toggle`
  bullet updated (the failure no longer comes "from the helper").
  The catalog prose already says PLANT, not FARMING — no change
  needed there. The `UNIT_LABORS` comment records the brief's
  84-vs-83 correction and the regenerate-from-fixture rule.
* **New public surface has an OFFLINE test.** `UNIT_LABORS` is
  exported in `__all__` and pinned by
  `test_unit_labors_matches_runtime_fixture`; the guard itself is
  covered by the malformed-input table + valid control. No new
  endpoint (the HTTP route already existed).
* **No scope creep.** The insane-dwarf latent was checked and
  deliberately NOT folded in (different check, different lines);
  it is recorded in PROOF.md §5 for its own track. Lua untouched.
* **Fixture grounding.** The 83-name set was generated from the
  fixture by script, not hand-typed; the equality test fails
  loudly on drift. Alias map entries are each grounded in the
  catalog or a live failure (see code comments).
* **Suggestion quality.** Verified before writing the code that
  difflib alone misleads on the two motivating tokens
  (FARMING→PAPERMAKING, FARMER→SHEARER); aliases take precedence.
  difflib is stdlib, cutoff 0.6, max 3, sorted-set cost trivial.

## Findings fixed during review

1. Long-token truncation missing in the unknown-string branch —
   fixed (`{labor!r:.80}`).
2. "Valid labors include" sample string duplicated across two
   branches — fixed (`_LABOR_SAMPLE` constant).

Both are string-construction-only changes; `TestLabor` re-run
green after them (6 passed, 15 subtests) and `ruff check` clean.
The full offline suite was re-run on the exact pushed code
(see PROOF.md §3/§7).

## Verdict

Pre-push review done, no open issues. Ready to push.
