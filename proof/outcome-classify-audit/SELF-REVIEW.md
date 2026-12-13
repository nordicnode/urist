# outcome-classify-audit — pre-push self-review

Reviewed full diff as critic before commit.

- Untrusted input: classify/goal_need/metric_for/
  records_expectation validate action/kwargs/goal types,
  malformed table test (non-str kind/labor/job_type, list
  job, missing on). metric_values degrades malformed
  buildings entries to skipped, unknown stays None.
- Error paths: unknown baseline metric records nothing;
  enabling steps never record/ban-drop; rebuild rejects a
  metric outside the route's set. No new endpoints/RPC.
- Self-review catch, fixed: mark_slaughter judged on
  eat_now could ban the butcher-shop build that remedies
  it — now an enabling step (identity only); the explicit
  queue_job slaughter_animal at a built shop records.
- Duplication: planner drop check reuses
  outcome.records_expectation; metric sets single-sourced
  in ROUTE_METRICS, completeness test enumerates the real
  catalogs (ACTIONS/JOB_SPECS/TASK_DEFS/WORKSHOP_CATALOG/
  UNIT_LABORS/goal_key literals) instead of a copied list.
- Stale docs/comments: classify docstring names the
  deliberate non-routes (queue_job cook, milk/pasture);
  record() planting comment replaced by the enabling-step
  rule; HANDOVER + PROOF audit table in same change.
- Residual risks: an infrastructure build verifying can
  clear a yield ban on the same route (pre-existing shape
  for butcher shop/farm plot, now also still/kitchen/
  carpenter/fishery) — chain progress clearing the ban is
  the accepted semantics, the next yield step re-records.
  Gather/farm with a digest goal still defaults to food
  (intent unknowable). Milk/pasture remain without a
  ladder route by design, pinned in the allowlist.

Suite: 8955 passed, 2 skipped, 13 deselected, 1959 subtests; 1 failure (test_dfh stale-pid fake-daemon proc died under parallel load) passes alone on rerun and touches no file in this diff.
Ruff: all checks passed.
