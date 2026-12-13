# Self-review — thr-b-aged-promotion (pre-push gate)

Diff read as critic (planner.py, PLANNER.md, HANDOVER.md,
tests, proof drivers):

- Untrusted input: `_decision_sort_key` consumes ages only
  from `_deferred_ages` (validated ints, malformed degrades to
  no aging — existing tests) and Decision priority/domain
  (effective_priority/domain_rank already validate/degrade).
  No new input surface, no new endpoint.
- Error paths: none added; sort cannot raise on malformed
  domain/age (pinned by existing malformed-aging tests).
- Behaviour change beyond the fix, checked: survival rows now
  sort ahead of aged non-survival rows (previously an effP1
  aged row preceded survival P2). Budgets unchanged, so this
  is execution order only, in the safe direction (threat/
  needs first). Log rows don't spend slots wherever they sort.
  A forged model threat P1 sorted first before this change
  too — no new exposure.
- Starved log/blocked rows: logs journal without spending;
  blocked/backoff don't spend, next row runs. No slot leak.
- R2-5 preserved below threshold and at equal starved ages
  (tests). Oldest-first is the bound; newly-starved rows
  cannot jump older ones (test).
- No duplicated blocks; stale comments updated (decide()
  sort comment, PLANNER.md merge-sort line, sort docstring
  carries both R2-5 and THR-B history).
- Journal detail shape unchanged (exact-keys tests green).

Gate results:
- Live scratch proof: PROOF.md (PROOF-OK, teardown rc=0,
  check rc=0).
- Offline suite, exact AGENTS invocation (main-repo venv):
  first run 9017 passed + 1 failure
  (test_dfh pid-file, unrelated to this diff; passes alone),
  re-run 9018 passed, 2 skipped, 13 deselected, 1963
  subtests. Green.
- Ruff clean on planner.py, test file, proof dir.
- HANDOVER entry in same change; gap-register THR-B row
  updated with verdict.

No findings. Push track branch only; coordinator merges.
