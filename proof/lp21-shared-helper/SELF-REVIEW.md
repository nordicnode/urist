# SELF-REVIEW — lp21-shared-helper (pre-push gate)

Read the full diff as a critic, not as the author, before pushing.
Branch `track/lp21-shared-helper`, base `origin/main` (0fa60a5).
Root SELF-REVIEW.md untouched; this file lives under `proof/`.

## What the diff does

Deletes the seven per-module LP-21 insane-check copies
(idle, planner, slab, stress, stress_relief, suspended_job, ui)
and the per-module `_INSANE_MOOD_*` literal sets; canonical
home is `moods.py` (`INSANE_MOOD_ID_TO_NAME` /
`INSANE_MOOD_IDS` / `INSANE_MOOD_NAMES`, `is_insane`,
`insane_mood_name`). Retargets the import sites (daemon,
survival's 7 deferred planner imports → 1 top-level moods
import), aliases the actions constants/label reader and the
affordances tuple, and replaces the 4 VG-49 drift tests with
import-identity tests plus a canonical-behaviour test class.
`store.py` keeps its lowercase copy deliberately (comment
updated); `detect_moods` keeps its case-insensitive check
deliberately.

## Critic checks

- **Untrusted input:** the only functions taking untrusted
  input here are `moods.is_insane` / `moods.insane_mood_name`
  (snapshot citizen records, Lua JSON). Both validate types:
  non-dict → False/None, bool mood id excluded (bool is an
  int subclass), non-str `mood_name` reads sane, missing keys
  read sane. No path raises on malformed input — pinned by
  `TestIsInsane.test_malformed_mood_reads_sane` and
  `test_non_dict_reads_sane_never_raises`, and by the live
  `predicates_non_dict` probe (after-phase: all False).
- **Error paths:** no error-path routing changed. The one
  behaviour change in the whole diff is the recorded one:
  `idle._is_insane` / `stress._is_insane` raised
  `AttributeError` on a non-dict citizen; the canonical helper
  returns False. Strictly safer, unreachable from live data
  (every call site passes dicts — the live `predicates_live`
  rows are identical before/after on every live citizen on
  all three forts). Nothing else changes: the automated
  before/after diff over the three forts' verify jsonl files
  reports every step IDENTICAL except `baseline`
  (`predicate_notes` — the before tree lacks the new names,
  expected) and `predicates_non_dict` (that one change).
- **Duplicated blocks:** the diff deletes duplication; the
  remaining near-duplicates are the two label functions that
  deliberately keep different orders (planner/ui name-first
  vs moods/actions id-first — recorded in PROOF.md, differing
  only on inconsistent records the collect never produces)
  and the two int-only checks (actions 4150, affordances 743)
  deliberately not widened to `is_insane`. No new duplicated
  block introduced.
- **Stale comments/docs:** every comment naming a deleted
  copy was updated or deleted with the copy (checked by
  grep: no `planner._INSANE_MOOD_*` / `idle._is_insane` /
  `stress._is_insane` references remain in `src/` except
  live ones; `store.py` comments updated to moods). The only
  remaining historical references are in
  `docs/integrations/INTEGRATION-VG49.md` and
  `INTEGRATION-LP21-fix.md` — dated records of past work,
  describing the state at the time; not updated, deliberately
  (rewriting history would be wrong). Test comments naming
  `planner._is_mood_insane` still refer to a name that
  exists (the alias), so they stay true.
- **New public surface:** `moods.is_insane` /
  `moods.insane_mood_name` / the `INSANE_MOOD_*` constants
  are new public helpers. They have OFFLINE tests hitting
  them directly (`TestIsInsane`, `TestInsaneMoodName`,
  `TestCanonicalIdentity` in `tests/test_moods.py`) plus the
  live before/after proof — not live-test-only. No new HTTP
  endpoint, no new action.
- **Import cycles:** `moods.py` imports only `typing`
  (verified). Every new import is `from .moods import ...`
  from a module moods cannot import back. The offline suite
  (7622 passed) imports the whole package, and the live
  daemon ran the worktree code for all three forts — no cycle.
- **Fixtures encoding game values:** the VG-49 fixture
  (Raving, stress category 2, level 50000) is reused
  unchanged from the holder-counts track, which grounded it
  in `tests/test_suspended_job.py:389-397` (live-observed
  shape). No new fixture values invented. The live citizens
  are real records (Logem 5073 mood 6 "Raving" stress
  100000/0; Fikod 4070 mood 6 "Raving" stress 54111/0).
- **Fail-on-base sanity:** the new canonical tests pin
  behaviour the before tree also had (via planner's copy),
  so they would pass on base through the alias — except the
  identity tests, which fail on base by construction (no
  `moods.is_insane` there). The identity assertions are the
  point: they prove the copy is gone, not that behaviour
  changed. Behaviour-unchanged is proven live instead
  (decide() byte-identical on all three forts, both dig
  variants).

## Findings

None blocking. Two notes, both already recorded in PROOF.md:

1. `moods.INSANE_MOOD_ID_TO_NAME` is a plain (mutable) dict,
   aliased by `actions._INSANE_MOOD_ID_TO_NAME`. Same as the
   pre-existing shape (actions already held a plain dict) and
   consistent with the codebase's other mapping constants —
   not changed.
2. `ui._insane_label` still raises on a non-dict citizen
   (its old body had no guard; it is only called after
   `_is_insane` passes on a dict). Kept exactly — adding a
   guard would be a behaviour change, however safe.

## Verdict

Pre-push self-review done, no issues. Offline suite green
(7622 passed, 2 skipped, 13 deselected, 1700 subtests),
`ruff check` clean on all touched files, live proof
byte-identical on 129 / gen2 / clean. Safe to push; merge is
the coordinator's call.
