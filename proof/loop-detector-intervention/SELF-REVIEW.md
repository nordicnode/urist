# SELF-REVIEW — loop-detector-intervention (pre-push gate)

Re-read the full diff as critic before push.

- Untrusted input: journal rows are the input to
  `rebuild_loop_blocks`. Non-list events, non-dict rows,
  non-string detail, unparseable detail, site not 3/6 ints,
  bool/non-int tick, craft-marker rows — all skipped or
  fail-closed, covered by the malformed-row test. The detail
  regex is anchored and lazy on goal_key; a goal_key containing
  " at [..] is blocked until its cause clears :: " could
  misparse site/reason, but goal_keys are harness slugs or
  `action:digest`; worst case is a rebuilt block keyed
  differently from the live decision, which then re-establishes
  — the pre-fix behaviour, never a wrong-site block (site comes
  from the same parse the key does).
- Error paths: journal read failure at construction → no
  blocks, startup proceeds (same shape as craft/eat rebuilds).
  `_prune_rebuilt_loop_blocks` failure in tick → advisory
  `planner_error` journal, tick proceeds, blocks stand.
- Double ownership: craft rows skipped in the general rebuild;
  merge uses `setdefault` so the craft record wins its key.
  The two rewind guards touch disjoint keys.
- Window: newest 1000 block events. A still-open block older
  than the window is lost (re-discovery, pre-fix behaviour);
  an unblock inside the window for a block outside it replays
  as a no-op. No path invents a block.
- Rewind guard: record tick must still equal the engagement
  tick, so a live re-block after restart is never cleared by
  the guard. Year-boundary caveat matches the craft guard and
  is documented in both places.
- No new endpoint, no schema change, no writes except the
  rewind `loop_unblocked` journal event (same kind/shape the
  craft guard writes, and it parses back through the rebuild).
- Duplication: `_prune_rebuilt_loop_blocks` parallels the craft
  guard deliberately (disjoint state: count/backoff vs per-key
  map); merging them would entangle the craft count semantics.
- Stale comments: `_failed` construction comment and the
  detector restart note updated where the rebuild lands;
  PROOF.md §4 names the two residual gaps (HTTP actions route
  bypass, detector history reset) instead of claiming closure.
- Tests: 5 new offline tests in PlannerLoopBlockRebuildTests;
  live proof through the external-decider path on scratch,
  including daemon restart. No live test added (offline suite
  must stay game-free).

Findings: none blocking. One accepted limitation: goal_key
with spaces parses, but a goal_key embedding the full
" at [x, y, z] is blocked..." tail would misparse — accepted
above with bounded worst case.
