# SELF-REVIEW — insane-idle-holders (pre-push gate)

Read the full diff as a critic, not the author, before push.
Root SELF-REVIEW.md untouched; this gate lives under proof/.

## Scope check

- The change is exactly the brief's scope: `idle._holders`
  skips insane citizens, fixing `idle_hands_step`'s
  want-gate and both `_need_route` gates (:619 craft,
  :653 meal) in one place. No other module touched.
  Out-of-scope sites untouched: `stress_relief._has_labor`,
  `suspended_job._labor_holders`, `military.py:877` — no
  diff hunks there (verified: `git diff --stat` shows only
  `idle.py`, `test_idle.py`, plus this proof dir).
- No shared-helper refactor attempted, per the brief. No
  new LP-21 copy: `idle.py` already had the mood sets and
  `_is_insane`; the fix reuses them.
- No Lua, no daemon, no docs changes. No new public
  endpoint. No behaviour change for sane forts (clean-base
  control identical before/after, live).

## Untrusted-input validation

- `_holders` takes snapshot citizen records (untrusted):
  the added `not _is_insane(c)` call sits after the
  `isinstance(c, dict)` guard, and `_is_insane` itself
  never raises on malformed records (missing/mistyped mood
  reads sane — fail open, the module convention, pinned by
  `test_malformed_mood_reads_sane`). The generator still
  checks `isinstance(c.get("labors"), list)` before `in`.
  Malformed-input tests cover non-list citizens, non-dict
  citizens, and non-list labors — all return 0, never raise.
- No new parsing, no HTTP body, no Lua JSON consumer
  touched. The malformed-input rule needs nothing new here.

## Error paths / failure modes

- `idle_hands_step` on an insane-only holder now returns
  the toggle step instead of None — the intended fix, not
  an error-path change. The fail-closed candidate rule is
  untouched (a dwarf with unknown labors still gets no
  toggle: `test_silent_when_only_candidate_labors_unknown`
  still passes).
- The `_need_route` gates now name the missing labor when
  the only holder is insane — the line the breaking dwarf
  gets is actionable (enable the labor on him), not a
  queue-order nobody can work. Verified live-composed both
  ways.
- No tick-vs-run, 400-vs-502, or endpoint surface exists
  in this change.

## Duplication / staleness

- No duplicated blocks added. The `_holders` docstring
  states the contract at all three call sites; the two
  gate comments in the tests cite the current line numbers
  (:619/:653, verified by grep after the docstring shifted
  them from the brief's :611/:645). PROOF.md line numbers
  re-checked the same way (:342, :420-422, :619, :653).
- One wording fix made during review: the first draft of
  the `_holders` docstring said the gates "read 'nobody
  holds' wrong the other way" — muddled; rewritten to say
  the gates read a holder exists when none sane does.
- No stale comments or docs: nothing else in the repo
  documents `_holders`' old counting behaviour (checked:
  no doc references it).

## Tests

- 13 new tests, all in `tests/test_idle.py`, all grounded
  in live-observed values: Logem 5073 Raving mood 6
  (129-07-03), Fikod 4070 Raving mood 6 (gen2 334-05-23),
  clean-base ids 5407/5408. No invented game values: mood
  ids/names are the LP-21 sets, stress categories and focus
  values match the existing tests' conventions (-70330 /
  -28132, same as the neighbouring gate tests).
- VG-49 drift test added for idle's LP-21 copy against
  planner's sets (local import, following the slab
  precedent in `test_lp13_slab.py`).
- Baseline check done: 9 of the 13 fail with the src fix
  stashed; the 4 that pass on base are controls/conventions,
  not fix tests (stated in PROOF.md).
- Full offline suite green (exact AGENTS.md invocation):
  7602 passed, 2 skipped, 13 deselected, 1702 subtests.
  `ruff check` clean on both touched files. `ruff format
  --check` flags both files, but the base files fail it
  identically — pre-existing drift, CI runs `ruff check`
  only.

## Findings

- Two review fixes applied (docstring wording, line-number
  citations). No other findings. No issues blocking push.
