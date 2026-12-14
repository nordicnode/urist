# rr3-5-remainder3 — pre-push self-review

Re-read the full diff as critic before push.

- Untrusted input: animals/fishing payloads are
  validated inside animal_planner/fishing (None/
  malformed is silence, pinned by test); mood/justice
  sections degrade inside the extracted helpers exactly
  as in decide() (ValueError/TypeError caught there);
  each net family isolated in try/except so a malformed
  input degrades to that family staying out, never a
  dead tick.
- Suppression: `_route_suppressed` is net-local. A
  model queue_job of the same job name, manager order
  of the same job_type, kitchen exclusion of the same
  plant+type, assign of the same unit, fertilize of
  the same plot, or build of the same workshop/
  furniture kind / zone type suppresses the net copy —
  the brew precedent (same job, different count/box is
  still the same job). Net-vs-net: claimed includes
  earlier net rows, so two families cannot double-fire
  the same kind build; distinct kinds/jobs still ride
  in parallel and the budget sequences execution.
- Claimed sites: animal/fertilizer/fishing/mood
  helpers read the claimed list (model + net rows so
  far) where decide() passes its own list — a model
  build's site is never re-claimed by a net build.
- Log volume: mood/justice diagnosis logs journal per
  model tick exactly as per rule tick (no new rate
  limit invented; distress precedent, stated in code
  and proof). Animal/fishing held logs filtered.
- decide() parity: scripted full-output comparison vs
  origin/main over 7 staged states identical; existing
  animal/fishing/kitchen/mood/justice suites green.
  Extraction moved comments with the blocks; decide()
  keeps pointer comments. The stale net comment
  ("animal/fishing/kitchen-exclusion steps stay
  escalation-only") updated. decide()'s now-unused
  drink/eat warn locals removed (ruff); the helpers
  recompute the same reads from the summary.
- Error paths: family try/except mirrors the
  trend/death/distress/hospital block.
- No new public endpoint; offline tests hit the net
  directly (20 tests).
- Live proof honesty: justice designate and kitchen
  K1/K2/K3/K4 offline-pinned only, named in PROOF;
  staging (potash/fish/boulders/plants createItem,
  justice_active flip, chain placement, forced mood)
  disclosed per leg.

Findings: none blocking. Pre-push review done.
