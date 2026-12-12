# Self-review — wells-water-security

Pre-push gate read as critic (no push/merge this track).

- Untrusted input: wells.py counts are malformed-safe
  (bool/negative/str -> unknown; unknown holds named, never
  blind production). build_well validates pos (3 non-bool
  ints), probe shapes, accessible counts, returned id.
  Daemon scan validates candidate pos entries. Planner
  validates well_sites via _bed_sites shape check.
- Error paths: site/component refusals are precondition
  with the fix named; helper transport vs verification
  split preserved; construction timeout/cancel return
  ok=False with building evidence, never silent success.
- Duplication: component tables exist in wells.py,
  actions.WELL_COMPONENTS, materials/postcondition/
  suspended drift tables — the drift tests pin the copies
  (they failed first, then were updated, as designed).
- Known weaknesses, accepted + labelled UNVERIFIED:
  bucket emptiness unchecked in build_well (planner counts
  empty only); chain order can pend forever without
  forge/metal (attention names components; no loop);
  scan cost unmeasured live (radius 20, 15 s timeout,
  failure = no sites + no cache, so a broken probe
  re-scans per derivation — watch at live proof);
  active/dry not read back.
- Catalog prose tightening removed teaching detail from
  set_item_forbidden/lock/unlock; meaning preserved,
  caps now have ~1000 chars headroom, omitted [].
- Safety net: urgent actionable steps only; held logs
  rule-tick only (fixed after escalation test caught a
  log every model tick).
- No stale docs: wells.py/act_well.lua/probe headers carry
  UNVERIFIED marks; PROOF.md lists the live bar.
