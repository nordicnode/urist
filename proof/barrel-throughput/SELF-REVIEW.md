# barrel-throughput — pre-push self-review

Re-read the full diff as critic before push.

- Untrusted input: no new endpoint, no new parser. The safety-net
  suppression check guards `isinstance(d.kwargs, dict)` before
  reading the model's job; summary fields are internal
  (`citizens` is a len(), `wood`/`drink`/`barrels` pass
  `_stock_int`), and `_barrel_step` already type-checks the
  empty count. A malformed summary degrades to no step (safety
  net wraps in try/except like wood/stone).
- Error paths: known wood 0 stands down instead of queueing a
  doomed precondition failure every tick; unknown wood defers
  to the action precondition. No carpenter + no verified site
  returns None (never a guessed site, existing discipline).
- Duplication: one `_barrel_supply_step` shared by decide() and
  the safety net; one `_barrel_floor` shared by every
  `_barrel_step` caller and the bed reserve. Drink-branch,
  model, and backoff suppression prevent double orders; the
  queued-job guard prevents duplicate orders behind a slow
  carpenter.
- Stale docs: PLANNER.md drink/wood sections and the
  wood_supply floor comment updated in the same change;
  brew-warn test expectations updated with rationale (the
  above-warn no-step expectation was the defect).
- Tests: 13 new offline tests grounded in the live journal
  shape; no new public endpoint to cover.

Suite: exact AGENTS offline invocation — 8988 passed, 2
skipped, 13 deselected, 1959 subtests passed.
Ruff: `ruff check src/ tests/ scripts/` — all checks passed.

Pre-push review done, no issues.
