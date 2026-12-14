# Pre-push self-review — r2-6-r2-35-benchmark

Read full diff as critic before push.

- eval_run: is_live_target exact pair only; scratch prepare
  never calls supervisor reload (tests mock-assert); wrong-fort
  scratch refuses. Store/events derive from state-dir; explicit
  flags still win. Baselines --tier/--window validated by
  argparse choices/int; days from TIERS. Model attribution
  passes through build/write manifest (year + base). Driver
  cmd passes --state-dir so periodic quicksave attempts.
  VENV fallback only when worktree .venv absent.
  Known limit: cmd_run scratch repeats>1 will refuse on
  repeat 2 (anchor progressed) and abort suite — honest
  refusal, operator must reset scratch between repeats;
  documented in PROOF, not silently rerun on progressed fort.
- m1_driver: parse_suggestion primary-clause only, explicit
  params required, malformed/no-site -> None (tests);
  subordinate "Only then" split before action search.
  Stall fallback + scripted route handle action kind;
  fallback_succeeded requires ok is True. Fresh snapshot per
  decision tick (cost disclosed; correctness over cache).
- Tests: malformed suggestion table, live/scratch target
  table, state-dir derivation, tier flag. Fakes updated for
  snapshot(fresh=).
- No new endpoints. No stale docs: EVALUATION estimate text
  in eval_run header updated; plan test updated to pilot pace.
- Suite: 9233 passed exact AGENTS invocation; focused rerun
  114 passed after mid-suite edit. Ruff clean changed files.

Findings: none blocking. Residuals in PROOF (headline suite,
model multi-day/siege, scratch repeat reset, snapshot collect
cost).
