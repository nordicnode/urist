# SELF-REVIEW — suggest-food-branch-slab-route

Pre-push self-review gate (standing rule). Read the staged diff
as a critic, not as the author. Branch
`track/suggest-food-branch-slab-route`, base `origin/main`
`278229a`. Diff: `assembler.py` +15/−1, `test_assembler.py`
+162, plus `proof/` (PROOF.md, start_scratch.py). Root
SELF-REVIEW.md untouched.

## What the diff does

One change in `suggest()`'s food branch: a breaking (not
hungry) `dying_dwarf` item now tries `_slab_step_suggestion`
with `dig_site` threaded through, returning it when non-None
and `continue`ing otherwise — a line-for-line mirror of the
drink branch directly above it, in its post-merge
(ghost-slab-chain-stone-zero) form. Nothing else in `src/`
is touched.

## Checks

- **Untrusted input:** no new surface. `suggest()` already
  receives state / attention items / sites from the daemon
  collect; `dig_site` is the daemon's derived site, already
  threaded to the drink branch by the merged chain change —
  this diff only passes the same value to the same helper
  from the adjacent branch. `_slab_step_suggestion` wraps
  its body in try/except and degrades to None. No new
  parsing, no new coercion.
- **Error paths:** slab None → `continue`, the exact
  pre-existing fall-through (proactive cook/brew/farm
  below, then None). Slab non-None → return, same as the
  drink branch. `suggest()` is pure guidance text — no
  side effects, no tick/run confusion, no HTTP status to
  get wrong.
- **Duplication:** the two stone-500 tests repeat their
  fixture inline (~30 lines each). Accepted: it matches
  the surrounding style — the drink-branch slab tests
  inline their fixtures the same way — and the stone-zero
  cases share `_slab_food_stone_zero_state`, mirroring
  upstream's `_slab_stone_zero_state`. No logic is
  duplicated; the production change is 4 lines.
- **Stale comments/docs:** the replaced comment ("skip the
  item") is gone; the new comment matches the drink
  branch's merged wording, including the stone-0 note.
  Grep finds no doc or code reference to the old
  food-branch skip behaviour, and no `suggest()` caller
  outside `assembler.py` (the signature is unchanged by
  this diff — `dig_site` was added by the merged chain
  change).
- **No new public endpoint:** none. No new daemon route,
  no new action, no new task.
- **Fixture grounding (coordinator gate rule):** ghost
  Goden Zonurvad, stone 500, site (96, 105, 175) are the
  live S2 drink-branch values; food in stock reads
  edible_raw 25, above the `_dying_food_low` warn line
  (15). The stone-zero helper mirrors the merged
  `_slab_stone_zero_state` (MINE labor on citizen 0 so the
  dig gates pass; without it they fail). No assumed game
  values.
- **Scope:** food branch of `suggest()` plus tests only.
  Drink branch, planner rules, `_slab_step_suggestion`
  untouched. The mid-task rebase (see PROOF.md) was
  resolved by keeping upstream's tests and re-adding the
  food tests after them; the assembler diff applies
  cleanly on the merged base.

## Verification (re-run on the final staged diff)

- Targeted: `tests/test_assembler.py -k
  dying_dwarf_food_insane` — 6 passed.
- Baseline check (src stashed, tests kept): 5 failed,
  1 passed (gates-fail guard-rail) — new tests fail
  without the fix.
- Full offline suite (exact AGENTS.md invocation):
  7570 passed, 2 skipped, 13 deselected, 1694 subtests
  passed in 378.41s.
- `ruff check src scripts tests`: All checks passed.
- Live S1 leg + teardown: see PROOF.md (check exit 0).

## Verdict

No issues found. Pushable; the coordinator merges.
