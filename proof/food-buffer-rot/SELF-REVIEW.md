# Pre-push self-review — food-buffer-rot

Re-read the full diff as critic before push.

Checked:
- Untrusted input: `food_stockpile_state` validates list/dict/
  str types, malformed entries skipped, never raises (tests
  include malformed table). `food_stockpile_decision` validates
  the 6-int box, bools rejected. Assembler suggestion guards
  box ints before arithmetic (finding, fixed in review).
  Buildings.lua categories/max_barrels are best-effort via
  dfh_try; unreadable settings omit fields → planner abstains.
- Error paths: daemon 3x3 fallback search failure/deadline →
  no sites → box None → held log, never an unverified site.
  Safety-net step wrapped like neighbouring steps; blocked
  goal respected; merge dedup by category.
- Duplication: one shared `food_stockpile_decision` for
  decide() + safety net; goal_key kept from the old rule for
  aging/backoff continuity.
- Stale docs: PLANNER.md stockpile bullet rewritten (was the
  forbidden p-menu route); 5x5-only wording corrected to
  5x5-else-3x3 + barrels in review. Planner comment likewise.
- Priority changes scoped to evidence: warn cook/gather P2
  (measured deferrals), cook cap x4; warn brew left P3 (no
  evidence it bound here) and named as a gap in PROOF.md.
- Tests: new file grounded in live shapes; expectation updates
  in planner/collect-blindness/assembler/lp21/vg15/vg17 each
  carry a comment naming the mechanism change.
- No scratch/log/symlink artifacts in git status; only the
  intended source, docs, tests, HANDOVER, proof files.

Findings fixed during review: assembler box-int guard,
PLANNER.md 5x5 wording, planner verified-site comment.
Suite 8781 passed / 2 skipped (exact AGENTS invocation),
ruff clean, scratch stack DOWN verified.
