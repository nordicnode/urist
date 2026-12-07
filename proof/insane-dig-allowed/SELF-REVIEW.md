# SELF-REVIEW — track insane-dig-allowed (pre-push gate)

Branch: `track/insane-dig-allowed`, base `origin/main` 0fa60a5
(fast-forwarded 2026-12-07 from 911425a; the ff brings in the
coordinator's merges of other tracks, including 253ada4
insane-holder-counts and fcec097 insane-stress-relief-has-labor —
those are not this track's changes and are not re-reviewed here).
This track's own diff: `tests/test_stress.py` (+37 lines, 0
deletions) and `proof/insane-dig-allowed/PROOF.md` (+ this file).
No source change: the fix this brief describes was already merged
(253ada4); this track re-verified it live instead of duplicating
it, per the coordinator's heads-up.

## Re-read as a critic

1. **Untrusted input / types.** No new production code, no new
   endpoints, no new parsers. The two new tests construct citizen
   dicts through the existing `citizen()` helper and call only the
   existing `dig_allowed` / `dig_block_reason`. No input validation
   surface added.
2. **Error paths.** None added. The tests assert the False/None
   and exact-reason paths of the merged functions; they do not
   change any error path.
3. **Duplicated blocks.** The two tests share the same Litast
   record values (mood 5, level 3291, category 3) with the
   `dig_allowed` test — deliberate: the second test cross-references
   the first by name in its comment rather than re-deriving the
   values. No copy-paste of logic; both are four-line bodies.
4. **Stale comments / docs.** Checked: the comment on the VG-49
   fixture (level 50000 / category 2) is left untouched — the new
   test adds a NOTE beside it explaining the pair is not a
   reachable state (E1 live probe: level 50000 reads category 0),
   without editing the sibling track's fixture or its comment.
   PROOF.md's scope note was updated to the merged state
   (0fa60a5 / 253ada4) and the old "origin/main does NOT have it
   yet" line is now explicitly superseded in place.
5. **Every new public endpoint has an OFFLINE test.** No new
   endpoint. The two new tests are themselves the offline
   coverage for the merged gate, grounded in live values.
6. **Fixture grounding (repo rule).** Both tests use Litast's
   live-observed values: Melancholy (mood 5), stress level 3291,
   category 3, observed at tick 329443 on the scratch fort and
   stable for five polls (3291→3311) and confirmed in a later
   `observe.collect` (level 3311, category 3). The level-50000 /
   category-2 pair is explicitly flagged as NOT reachable and is
   not reused as a live-grounded value.
7. **Accidental damage found and fixed in this review.** The
   second test's first edit swallowed the `def
   test_mood_name_only_insane_named(self):` line — its body was
   left orphaned inside the new test (suite still green, 66
   passed, because the orphaned assertions happened to pass).
   Caught on re-reading the diff: the `def` line was restored,
   the diff is now purely additive (+37/−0), and
   `tests/test_stress.py` passes 67 (65 original + 2 new, no test
   lost). This is exactly why the gate re-reads the diff, not
   just the suite result.

## Live verification (for the merged code this track re-verifies)

- E3c: Litast went Melancholy at level 3291 / category 3 (live,
  scratch fort, tick 329443, announcement 329300), stable 5 polls.
- Before/after leg (`before_after_leg.py`, log
  `before-after-leg.log`): live collect record for Litast
  (mood 5, Melancholy, level 3311, cat 3) → old category-only
  gate True, merged `dig_allowed` False, `dig_block_reason`
  names "Melancholy (insane, takes no orders)"; composed + sane
  able holder → True / None. Full numbers in PROOF.md.
- E1/E2/E2d/E3/E3b in PROOF.md.

## Gate result

**Pass, no open issues.** Diff is additive-only (tests + proof),
fixtures are live-grounded, no production code touched, the
swallowed-def-line defect was caught and fixed in review, and
the offline suite result is recorded in PROOF.md / the final
report. Ready to push (coordinator merges).
