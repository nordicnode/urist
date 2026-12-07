# Self-review — edem-chain-gap (track/edem-chain-gap, tip 8bddf0b + prune-docstring fix)

Pre-push gate, read as a critic. Diff re-read in full on 2026-12-06:
`survival.py` (eat rule, rebuild, construction eat_map), `planner.py`
(signature, `_eat_suspended`, tick normalisation, `_finish_action`,
`status()`), `tests/test_lp13_survival.py` + `tests/test_planner.py`
(12 new tests, updated expectations), proof scripts.

## What the change does

The eat rule's resume map goes unit -> SET of job ids (VG-35 shape,
was unit -> one job id). A still-hungry dwarf already in the map falls
through to the suspend branch, so a NEW suspendable long job he took
at the boundary the first suspend created gets suspended too; once
fed, ALL of his suspended jobs resume, one decision per job id.
`rebuild_eat_suspended` accumulates suspends into the set and
discards just the resumed job. The Planner mirrors it: SET map,
tick normalisation (legacy int -> one-element set), suspend adds,
resume discards just that job, `status()` sums set sizes.

## Checks

- Untrusted input: every map parse goes through `_as_job_id_set`
  (int -> one-element set; list/tuple/set/frozenset -> valid ids
  only; string/None/dict -> empty set; bools are never ids).
  `rebuild_eat_suspended` skips non-dict rows, non-int unit/job,
  failed rows, and unknown goal keys, never raising. A malformed
  value in tick normalisation drops the unit record (same as the
  construction migration). The shared prune drops a malformed
  value's whole unit record rather than leaking it. No path raises
  on attacker-shaped journal/state data.
- Error paths: a failed suspend/resume leaves the map untouched
  (rule re-fires next tick). An ok suspend whose detail says
  `already_gone` writes NO map entry — the `_already_gone` guard
  in `_finish_action` runs before the `setdefault().add()`, so a
  re-suspend landing already-gone adds no ghost entry and does not
  clobber the first job's entry (composition with stale-suspend).
  A journal failure rebuilds to an empty map (Planner wraps the
  call); the rule then re-derives from the next suspend.
- No duplicated blocks: the SET handling mirrors the construction
  map's existing code (same `_as_job_id_set`, same tick
  normalisation shape, same suspend-add / resume-discard /
  prune-drop-one). No new helper duplicates an existing one.
- Stale comments/docs: one found and fixed in this review — the
  `_prune_suspended_map` docstring still said "a value is one job
  id (the eat map) or a set of them (the construction map)"; it
  now says both maps are sets with a legacy int tolerated. The
  rule-1e comment block, `decide()` comment, `__init__` comment,
  `tick()` docstring, `status()` comment, and the construction
  rule's eat_map paragraph were all updated in the commit; no
  other "unit -> job" (int) reference remains in `src/`.
- Offline tests for every new path: 12 new tests — rule-level
  chain-gap re-suspend (live Mestthos numbers: uid 5412, gathers
  #364/#265, hunger 44722), re-suspension accumulating across
  job types, resume-all once fed, resume skipping a vanished job
  but resuming the survivor, need-job / other-rule / no-food
  fall-through guards, malformed set members; Planner tick
  re-suspend + resume-both; already-gone re-suspend keeping the
  first job's entry; rebuild accumulate-two-suspends and
  resume-discards-only-that-job; decide-level resume-all. The
  test that pinned the buggy behaviour
  (`test_no_second_suspend_while_one_pending`) was replaced by
  the chain-gap test, not deleted silently; the dead-band test
  comment was updated (the band is now per-job). Fixtures use
  live-observed values (Mestthos #5412, the real gather ids and
  hunger numbers from the live journal).
- No UI keystrokes, no dig-now, no 50.x, no new public endpoint
  without a test. No changes outside the track's files
  (survival.py, planner.py, the two test files, proof scripts).
- `decide()` signature change is type-only for callers: the only
  production call sites passing `eat_suspended=` are inside
  `planner.py` itself (the two internal decide() calls threading
  the Planner's map). No other `src/` or `scripts/` caller
  constructs an eat map.

## Findings

- One stale docstring (prune, above) — fixed, comment-only.
- No logic defects found. The second guard in the suspend branch
  (job already in our set -> skip) and the suspend-flag check are
  both needed: the set guard catches a job the rule suspended
  (flag set, in our map); the flag check catches a job suspended
  by the game or another rule (flag set, not in our map).
- The `continue` after a fed resume-all is correct when the
  survivor list is empty (all jobs vanished): there is nothing to
  resume, the prune cleans the record, and the dwarf is fed so
  the suspend branch must not run.

## Verdict

Pass. Full offline suite green on the code tip (7399 passed,
2 skipped, 13 deselected, 1631 subtests passed) — re-run on the
final commit before push; ruff clean (`ruff check src scripts
tests`). Live proof is in PROOF.md (baseline chain reproduced on
the edem checkpoint fast + slow; S2-copy vehicle for the
re-suspend / resume-all — the gather vehicle cannot deliver it,
measured, not assumed).
