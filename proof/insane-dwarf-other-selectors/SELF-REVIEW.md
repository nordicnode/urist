# SELF-REVIEW — insane-dwarf-other-selectors (pre-push gate)

Re-read the full diff as a critic, not as the author, before
any push. Branch `track/insane-dwarf-other-selectors`, base
`origin/main` (3e2b26a). 9 files, +390/−46.

## What was checked

### Untrusted input validation

- `stress.rank_candidates`: the new `_is_insane` call sits
  AFTER `classify()` — a citizen with a malformed stress
  dict still raises `TypeError` exactly as before (the
  malformed table still passes). `_is_insane` itself never
  raises: mood id goes through the strict-int check (bools
  excluded), and the `mood_name in frozenset` test is
  guarded by `isinstance(name, str)` — an unhashable name
  cannot reach the set lookup. (Note: `planner._is_mood_insane`
  does NOT guard its name lookup the same way — pre-existing,
  not mine, not touched.)
- `slab._is_insane` / `_first_without_labor`: same guards;
  the function never raises (its existing contract, preserved
  — the malformed-citizens tests still pass, plus the new
  malformed-mood table).
- Malformed mood reads **sane** (fail open) in both new
  checks, matching the `actions._insane_mood_name` /
  `idle._is_insane` / `stress._is_insane` convention, and
  pinned by tests (bool mood, float mood, str mood, lowercase
  name, non-str name, None mood). The one asymmetry worth
  naming: `stress.classify` fails CLOSED (unreadable stress
  → category 0 → excluded) while mood fails OPEN. That is the
  established split across all copies, not a new invention.

### Error paths end the right thing

- Insane-only candidate set → the rule stays silent (1b/1c/
  §11), the forge build is held with a log (`production:
  forge:held`), the slab chain fires the work step (the
  existing no-candidate fall-through). No crash, no doomed
  toggle, no new decision type. Verified by the new tests and
  by the live decide() runs (identical decision lists on
  both forts before/after, except the slab selection itself).
- `rank_candidates` still returns a new list, input untouched
  (existing test passes unchanged).

### Duplication

- The insane rule is now a sixth copy (planner, idle, stress,
  actions, slab, suspended_job). Deliberate: the VG-49
  pattern is copy + drift test, and the modules deliberately
  avoid imports (stress.py's zero-import rule; slab.py's
  shape). The slab copy gets a drift test (same pattern as
  suspended_job's). A shared helper would be a cleaner design
  but a bigger refactor across import-free modules — flagged
  in PROOF.md, not done here.

### Stale comments / docs

- Fixed in this diff: the slab module comment said
  "rank_candidates is unchanged" — false after this track
  (reworded); STRESS.md §2.1 gains the insane exclusion and
  its wiring line now names §11 + forge (it previously named
  only 1b/1c); planner 1b/1c comments name the exclusion.
- Checked and left alone: PLANNER.md and INTEGRATION.md do
  not state the ranking rule anywhere, so no change was owed
  there. The `idle.py` toggle comment (`_is_workable` filters
  insane) is still accurate.

### New public endpoints

- None. No daemon, HTTP, or MCP surface changed.

### Tests that changed shape (not weakened)

- Three pre-existing tests pinned the bug (the slab chain
  emitting `enable MASON on Logem Uzolònul`, Berserk, sole
  citizen). Updated to the corrected behaviour: the chain now
  goes straight to the mason build (`slab:mason`), and the
  ghost-naming assertions moved to the build step, same
  ghosts, same intent. The `slab:mason:labor` goal is now
  asserted ABSENT in those states — the point of the fix.
  No assertion was dropped without a replacement.
- Two of my own new-test comments were wrong on first
  writing (the 1b silent test claimed rule 1d owns the
  diagnosis — it does not fire in that state; the 1c silent
  test claimed the dig hold log owns the state — the dig
  proceeds on the able holder). Both corrected before commit;
  the dig-proceeds claim was verified by running decide()
  on that exact state (one decision: `dig_to_completion`,
  `expansion:dig`).

### Mistakes caught during the work (not shipped)

- A typo introduced in the first stress.py edit ("an list")
  — caught on re-read, fixed, diff verified clean.
- A test edit landed the new `TestRankCandidates` tests in
  `TestClassify` (the `test_malformed` anchor matched 8
  places) — caught by re-reading the file, moved to the
  right class, structure re-verified by grep.
- The verify script's slab-step record overwrote its own
  `"step"` label in the BEFORE runs (key collision) — values
  preserved, fixed before the AFTER runs, disclosed in
  PROOF.md.

### Scope discipline

- `dig_allowed`, the `_holders` counts, and
  `slab._has_labor` have the same latent shape (insane
  holder counts as able/holding). None is named in the brief;
  none is touched. All three are flagged in PROOF.md as
  follow-up candidates with their own live bars.
- `labor_toggle` item 3 needed no code: dd1141f already did
  it. Re-verified live, not re-implemented.
- No keystrokes, no dialog changes, no live deploys, no
  spending, nothing sent/posted as Mikey, no deletions, no
  force-push. Scratch stacks torn down after each lifecycle
  and verified with the teardown check (final: exit 0, all
  PIDs gone, ports 5011/8796 free, :108 socket gone).

## Findings

No blocking issues. Two non-blocking notes for the
coordinator (both in PROOF.md): the six-copy LP-21 rule
wants a shared helper one day, and the three same-class
exposures above want their own tracks.

## Verification behind this review

- Full offline suite (exact AGENTS.md invocation): 7533
  passed, 2 skipped, 13 deselected, 1694 subtests.
- Touched files: 952 passed, 232 subtests.
- `ruff check` clean on all of `src/` + `tests/`.
- Live: 129-07-03, gen2 334-05-23, clean base — see
  `proof/insane-dwarf-other-selectors/PROOF.md`.
