# Self-review — track/m1-end-diary-wound-mismatch (2026-12-06)

Re-read the full diff as a critic before pushing. Diff: 3 files,
`src/dfagent_harness/diary.py`, `src/dfagent_harness/dwarves.py`,
`tests/test_diary_feed.py` (+463/−18 before the refactor below).

## What the change does

- G1: a wound number in a multi-dwarf sentence is checked
  against the nearest preceding dwarf's count when the text
  between name and number is an adjacent carrying construction
  (`_wound_dwarf_adjacent` + `_WOUND_ADJACENT_MIDDLE_RE`).
- G2: `diff_unit_samples` `wound_new` carries a `count`;
  `build_diary_feed` sums it into `feed["wounds_new_today"]`
  (full-sample path only); the prompt renders it inside the
  Wounded parens; the validator checks a day-marked wound-noun
  number against the day total or the all-time total.

## Checks

- **Untrusted input:** model text enters only through the
  existing regexes; the new patterns are the same kind (no new
  parsing of untrusted structure). The `count` field is
  internal (diff output), never model text. No new endpoints,
  no new HTTP coercions, no new files written by the daemon.
- **Error paths:** the one new raise is a ValueError whose
  first line is the validator error (the
  failure_reason/gap-marker contract is intact). The `continue`
  in the day branch continues the keyword loop, same as the
  existing skips. A day-marked number with no day total in the
  feed is skipped, the existing missing-ground-truth convention.
- **Duplicated blocks:** sentence slicing is extracted to
  `_sentence_start`/`_sentence_text`, shared by the wound
  helpers and the day-marker check. One late fix during this
  review: `_wound_dwarf_adjacent` duplicated the sent_start
  computation inline; extracted to `_sentence_start`
  (mirror-verified, full suite re-run green after it).
- **Stale comments/docs:** the VG-38 comment block above the
  branch is still accurate; `_check_group_claims` docstring
  unchanged and accurate; `add()`/`dwarf_record` docstrings
  updated; prompt comment updated. No HANDOVER.md change
  (the coordinator owns it).
- **Tests:** 13 new methods — both shapes and the failure
  modes (wrong per-dwarf count rejects naming the true count;
  wrong day claim rejects naming both totals; totality wins;
  bare claim still rejects; day claim with no day total
  unverified; `two new wounded dwarves` stays unmatched).
  Feed-level tests for the new key (present with a count,
  absent/0 on lite). Fixtures use the M1-exact feed (12 of 32,
  total 31, Aban 8, new-today 8) — live-observed values from
  the rebuilt M1 feed, not assumed.
- **Validator not weakened:** every number is still checked
  against a real feed number; several previously-unchecked
  forms ("eight new wounds", "eight fresh wounds", list
  counts) are now checked. The bare `N wounds` check is
  unchanged.

## Known gaps (not fixed here)

- Dwarf-form day claim ("eight dwarves were wounded today"
  vs the all-time 12) — same shape one level up, d13ee23f
  territory.
- Retention picker can misattribute the failing sentence
  (scratch id=140); live daemon runs retention code now, but
  only one retained row has landed (id=8222, food/ledger).
- The M1 end-diary route returns the error without journaling
  it — no journal trace for an M1 end-diary failure.

## Verdict

Ship. Suite green (6909 passed, 2 skipped, 1510 subtests),
ruff clean, scratch proof before/after plus a real-model leg.
No unresolved review findings.
