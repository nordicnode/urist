# rr3-11-barrel-refill — pre-push self-review

Re-read the full diff as critic before push.

- Untrusted input: `_barrel_steps` / `_carpenter_labor_step`
  validate types (bool-excluded ints, dict/list checks,
  profession exclusion, insane holders excluded);
  `waiting_work` malformed jobs read as no barrel jobs.
  Malformed-input tests pin both.
- Error paths: no carpenter + no site -> no decision
  (never a guessed site); wood cap prevents the
  guaranteed material-precondition failure; per-shop
  goal keys isolate failure backoff; decide()/safety-net
  gates suppress double-fire and honour blocked keys.
- Audit of the restarted agent's work: job citations
  corrected to observed scratch jobs 1349-1351
  (~2000 ticks/claim, not 1473-1478/~1300); staffing
  shop count made explicit (built_second flag, not
  len(out) arithmetic); unused test import removed.
- Known minor: plain `drink:barrels` in backoff
  suppresses the whole standing step for that tick even
  if a second shop exists — safe direction, next tick
  re-fires under per-shop keys once the plain key
  clears. Outcome-escalation route emits only the first
  split copy; queued guard tops up next tick (documented
  in `_barrel_step`).
- No duplicated blocks; PLANNER.md updated; no new
  endpoints.

Suite: exact AGENTS offline invocation — 9177 passed (rebased on 47e39d4),
2 skipped, 13 deselected, 1973 subtests passed.
Ruff: `ruff check src/ tests/ scripts/` all checks
passed. Pre-push review done, no blocking issues.
