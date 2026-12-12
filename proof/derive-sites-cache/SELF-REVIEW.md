# Self-review — derive-sites-cache

Re-read the full diff as critic before commit.

## Findings checked

- **Silent staleness** — the main risk. Bounded three ways:
  collect-derived keys (buildings/areas/centre/blocked; jobbed
  set/picked-out/centre/levels/building count), dual TTL (5
  planner ticks + 1800 s wall), and derivation stamps that hits
  do not refresh, so every freshness reader sees true age. Hits
  journal their age. Residual within-TTL changes (unit/plant on
  a site, completed dig, shrub death/regrowth, unjobbed
  designation) are caught by action-time re-verification
  (probe_site, designate_gather's shrub probe) and the
  blocked/picked-out records those failures write are in the
  keys, forcing re-derivation next tick.
- **Designation invisibility**: designations are not a FAST
  collect section, so "designation change" is implemented as the
  jobbed-set change (jobs spawn on designation, complete on
  harvest). Stated in PROOF, not papered over. Adding the
  designations block scan to the tick collect to close this
  would cost more than the cache saves.
- **Partial/failed pinning**: deadline-cut sites, any find_sites
  or score-context exception, and any non-ok gather level probe
  clear the entry instead of caching. A transient RPC failure
  cannot pin empty sites / a subset-level box for 5 ticks.
  Test-pinned. (Score-context failure also covers offline stubs
  with no store — they simply never cache.)
- **Malformed input**: every fingerprint validates types (bools
  excluded from ints, present-but-wrong-type is malformed,
  missing optional fields read as None); malformed state derives
  uncached; malformed cache entries (non-dict, NaN/future stamp,
  wrong payload shapes, key mismatch, tick backwards, tick known
  on one side only) fail open to recompute. Tables test-pinned.
- **Key churn**: volatile building fields (contained items,
  building jobs, crop, trap state) excluded; citizens moving do
  not miss sites; unrelated jobs do not miss gather. Construction
  stage IS in the sites key — a building under construction
  re-derives each stage change, which is correct (occupancy is
  changing) at some cache-hit cost during builds.
- **Placement cache interplay**: a sites hit restores the
  derivation's placement dict but merges get_placement subtype
  entries added since; placement stamp stays at derivation time
  (first cut kept the newer stamp — caught in review: that would
  let get_placement serve restored workshop sites as fresh).
  get_placement's own whole-cache stamp semantics unchanged.
- **Route interplay**: removing the route/tick `_sites_cache_at`
  refreshes means the snapshot route's 120 s gate re-checks the
  cache (anchor + fingerprints, no RPC) on fetches past 120 s
  when a still site is needed, and serves the bounded-TTL sites.
  That is the intended trade, stated in PROOF; the alternative
  (refreshing the stamp) is exactly the silent-staleness hole.
- **_score_ctx / dig site on hit**: score context stays the
  derivation tick's (documented; trading already read it a tick
  stale, depot plan cached 600 s). The tick still derives the
  dig site separately for planner.tick; only the score-context
  copy is skipped on a hit.
- **Threading**: planner thread and HTTP route can both call
  _derive_sites (pre-existing; route try-acquires rpc_lock).
  Cache entry is one dict assigned whole; a hit deep-copies out
  of the entry it read, so a concurrent store cannot tear it.
  Worst case is a duplicate derivation, as before.
- **Fort change / reload under one daemon**: buildings
  fingerprint (sites) and centre/levels/jobbed (gather) change
  with the fort; a reload to a coincidentally identical building
  set is bounded by the TTLs. Daemon restart drops both entries
  (per-run state, like blocked/picked-out).
- **No new RPCs**; net RPC change is strictly fewer probes on
  hit ticks. Snapshot content on a hit is byte-identical to the
  derivation tick's for the same state (test-pinned via
  assemble()).

## Not done / owed

- Live A/B (PROOF.md) — derive_ms before/after on the live fort,
  hit journal rows, build/gather re-verification behaviour.
  Nothing is live-verified yet; do not merge on offline tests
  alone per AGENTS.md.
- Ranked items 3+ (dig-site memoisation, probe_site batching,
  justice cadence, …) untouched, per task scope.
- Full offline suite not run; focused suites listed in PROOF.
