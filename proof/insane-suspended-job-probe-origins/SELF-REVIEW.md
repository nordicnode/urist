# SELF-REVIEW: insane-suspended-job-probe-origins

Pre-push self-review gate (AGENTS.md standing rule), read as a
critic, not the author. Diff: 3 files, +157/−6 —
`src/dfagent_harness/suspended_job.py` (fix + docstring),
`src/dfagent_harness/daemon.py` (docstring only),
`tests/test_suspended_job.py` (6 new tests).

## Checks

- **Untrusted input:** the fix adds no new input surface. It
  calls the existing `_is_mood_insane(h)` on holder dicts that
  `_labor_holders` already yielded; that helper returns False
  on non-dict / missing / malformed mood (fail-open, same rule
  as planner). No new parse, no new endpoint, no new HTTP body
  handling. The daemon docstring change touches no logic.
- **Error paths:** unchanged. `probe_candidates` still raises
  the same TypeError/ValueError on malformed state (covered by
  the pre-existing `test_candidates_malformed_state_raises`,
  untouched and passing). A holder with no usable pos is still
  dropped; a job with no usable origin is still not a
  candidate. The fix only narrows which idle holders reach
  the origins loop.
- **Duplicated blocks:** none added. The filter is one
  predicate in the existing comprehension; no new helper, no
  copy of the mood sets (the LP-21 copy already existed in
  this module and the VG-49 drift test already pins it).
- **Stale comments/docs:** the `probe_candidates` docstring,
  the daemon `_stuck_job_reachability` docstring, and the four
  ``probed``-set contract wordings in the module docstring
  (``not_taken`` cause section, ``_probed_ids`` docstring,
  `observe` docstring) now say "idle sane holder" — the probe
  runs only from sane origins since this fix. Deliberately
  NOT changed: the user-facing `not_taken` verdict strings
  ("probed from every idle holder") — user-facing text, and
  the looseness there is disclosed in PROOF.md; and
  `diagnose_job`'s own comments about its local `idle` list,
  which still includes insane holders and is correctly
  worded. No other doc mentions probe origins.
- **Public endpoints:** none added. Every new test is offline
  (pure `diagnose_job` / `probe_candidates` over composed
  states); the live leg ran through `observe.collect` +
  in-process diagnoser calls, no new endpoint.
- **Fixture grounding (coordinator gate rule):** Logem's
  record (id 5073, mood 6, "Raving", stress 100000/cat 0,
  labors [BREWER, HERBALIST, MINE, PLANT], idle) is his live
  record from the 129 collect in this run; Fikod's (id 4070,
  mood 6, "Raving", stress 54111/cat 0, Miller, idle) is his
  live record from the holder-counts track's gen2 probe. The
  only staged fields are disclosed in the test comments and
  PROOF.md: the fixture pos (the test still's pos, not Logem's
  live pos — he wanders, [146, 52, 175] at load, [159, 74, 174]
  at tick2) and Fikod's BREWER token (he holds no counted
  labor live). No assumed game value is encoded as fact.
- **Scope:** the brief's hole only. `diagnose_job` untouched
  (audit tests pin its already-right verdicts);
  `military.py:877` untouched (checked, harmless);
  no shared-helper refactor (stays flagged-not-done).
- **Line length / style:** no changed line exceeds 79 cols
  (the >79-col lines ruff flags in these files are
  pre-existing, untouched lines).
- **Tests:** 6 new tests; baseline verified — 4 probe tests
  fail with the src fix stashed, 2 audit tests pass without
  it (as expected: they pin already-correct behaviour).
  Full offline suite green (see PROOF.md / final report).

## Findings

None. One deliberate non-fix, recorded in PROOF.md:
`diagnose_job`'s `not_taken` verdict names every idle holder
in its `names` list while the probe now runs only from sane
origins (mixed case). Substance stays true — only a sane
holder could take the job — and the brief's scope is
`probe_candidates` + the no-worker audit, so it was left
alone rather than widened.

## Gate result

Pass — no issues. Push approved by this review.
