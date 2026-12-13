# food-buffer-verify — pre-push self-review

Re-read the full diff as critic before push. Proof-only:
PROOF.md, this file, HANDOVER entry. No code, no tests, no
endpoint, no untrusted-input surface.

- Claims check: every number in PROOF.md traced to
  census.jsonl rows or journal.db aggregates from the
  scratch run (series, cook/gather 3+3, farm deferred 7,
  blind-hold 1, eat-suspend/resume 2+2). Absolute ticks
  convert year-wrap rows (+403200); the two tick-null
  census rows are the same states as their neighbours and
  are not separate series points.
- Disclosed deviations: advance 1200→12000 after two
  planner ticks (collect cost measured), VM-restart stack
  rebuild, rule-only decider. Verdict wording keeps the
  warn-band dip (min 16) in view; no "always above warn"
  claim.
- Stale docs: HANDOVER entry in same change; register
  queue #2 closure is the coordinator's on merge.

Suite: exact AGENTS offline invocation — 9003 passed, 2
skipped, 13 deselected, 1959 subtests passed (455.60s).
Ruff: `ruff check src/ tests/ scripts/` — all checks passed.
