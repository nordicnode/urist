# SELF-REVIEW — insane-stress-relief-has-labor (pre-push gate)

Re-read the full diff as a critic, not the author. Branch
`track/insane-stress-relief-has-labor`, base `origin/main`
278229a. Files: `src/dfagent_harness/stress_relief.py`,
`tests/test_lp26_stress_relief.py`, `docs/STRESS.md`. The root
SELF-REVIEW.md was not touched.

## What the diff does

1. `stress_relief._has_labor`: one added guard — skip citizens
   for whom the module's existing `_is_insane` is True — plus a
   docstring stating the new contract (sane holder only), the
   LP-21 grounding, the VG-49 drift pin, and the fail-open rule
   for malformed moods.
2. `craft_step` docstring: "no citizen holds the labor" ->
   "no sane citizen holds the labor", with the LP-21 note.
3. `tests/test_lp26_stress_relief.py`: new `TestHasLaborInsane`
   (13 tests) + two imports (`_INSANE_MOOD_IDS`,
   `_INSANE_MOOD_NAMES`, `_has_labor`).
4. `docs/STRESS.md` §2.5: one bullet stating the corrected
   contract.

## Checks

- **Untrusted input / type validation.** `_has_labor` takes
  planner-summary citizen records (Lua JSON via the collect).
  The only new predicate is the existing `_is_insane`, which
  already guards: non-dict citizen -> False; mood must be a
  real int in {5,6,7} (bools excluded by `_is_int`) or a str
  name in the set. A malformed mood reads sane (fail-open,
  deliberate — an unreadable record must never silently drop
  a dwarf from relief) and is pinned by
  `test_malformed_mood_reads_sane`. `test_malformed_input_is_false`
  covers non-list citizens, non-dict citizens, and a non-list
  labors value. No new parsing of model replies, HTTP bodies,
  or Lua JSON is introduced; no new public endpoint exists.
- **Error paths end the right thing.** The fix only changes a
  boolean gate. When it flips False, each caller falls into
  its existing path: craft/kitchen build -> `_neediest_without_labor`
  (already insane-filtered) -> toggle on a sane dwarf, or None
  when no sane candidate exists; meal -> same COOK toggle or
  None. No new path is created; the insane-only silence is the
  pre-existing no-candidate behaviour, pinned by the two
  `*_is_silent_not_toggled` tests. No tick/run confusion: these
  are pure functions returning one step or None, unchanged in
  shape.
- **No duplicated blocks.** The fix is a single 2-line guard
  reusing `_is_insane`; no copy of the mood sets, no second
  filter. The drift test is the same two-assert pattern as
  slab/suspended_job.
- **No stale comments or docs.** `craft_step`'s docstring was
  the one place stating the old gate in prose; updated. The
  `labor_toggle` reason strings still say "nobody holds
  <LABOR>": considered deliberately — they now mean "no sane
  citizen holds it", which is the relief semantics, and the
  STRESS.md bullet + `_has_labor` docstring say so. The module
  docstring's relief-labor exception text does not state a
  holder-count contract, so it needs no change. The old
  `test_no_toggle_on_insane_neediest_when_sane_hold_labor`
  etc. still pass unchanged — the fix does not alter the
  incumbent-holder behaviour (audit #12), only the
  insane-holder gate.
- **Scope.** Exactly the brief's one site (`stress_relief._has_labor`
  + its three call sites). `idle._holders`,
  `suspended_job._labor_holders`, `military.py:877` untouched.
  No shared-helper refactor, per the brief (stays
  flagged-not-done; STRESS.md says so).
- **Tests hit the changed code, not only live.** 13 new offline
  tests; the baseline check (src stashed) fails 10 of them
  (7 methods + 3 subtests), proving they pin the fix. The
  VG-49 drift test imports planner inside the method, matching
  the slab precedent. Fixture values: Logem 5073 / mood 6
  "Raving" / stress 100000/0 / labors are live (129 fort,
  re-verified this track); the COOK/MASON/CARPENTER token is
  the only staged field, disclosed in the test class docstring
  and in PROOF.md; the sane citizen 5407 äs Oslanlumash is
  the clean-base live record, re-verified this track.
- **Formatting / lint.** `ruff check` clean on both touched
  code files. The docstring re-wrap (one long line from the
  first edit) was caught on re-read and fixed before the
  final test run.
- **Live proof honesty.** PROOF.md states the live gap
  (neither Logem nor Fikod holds any of the three labors on
  any available save), the discarded partial gen2-after
  collect, and that the decisive evidence is composed — with
  exactly one staged field per check. No invented live proof.

## Findings

None. No issues found; no changes made during this review
beyond the two pre-review fixes already in the diff (the
docstring re-wrap and the test-class docstring dropping the
unused 5408 mention, both made before the final touched-file
run).

Pre-push review done, no issues.
