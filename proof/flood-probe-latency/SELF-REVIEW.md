# flood-probe-latency — self-review (critic pass)

- Rect index: cell bucketing exact (rect in every overlapped
  cell; oversized >64 cells always scanned); randomised vs
  brute force incl. negative coords/big rects. hits() order
  differs from list order — only consumer counts, order-free.
- _at_risk: all rects validated in list order before counting
  (same raise behaviour); entry order = building list order,
  counts = distinct flooded positions per rect, as before.
- Citizen set: 3x3 same-z neighbourhood == Chebyshev-1 rule.
- _water_tile fast path: type() is int excludes bool; range/
  depth/liquid checks mirror full validation; anything else
  falls through to the original errors. Extra keys ignored,
  as before.
- Lua scan: bbox-block iteration covers exactly the bbox
  (clamped local ranges); nil block skipped = absent block
  before; flow-first still solid-tests wet tiles. Tile ORDER
  changes (z/bx/by) — consumers cluster-sort/diff-map/set, no
  snapshot order dependence found. getTileBlock with negative
  bbox coords returns nil (daemon bbox is non-negative anyway).
- Lua connectivity: lazy cache, nil->false->solid identical;
  BFS order/budget/verdict untouched. No lua binary on VM:
  syntax checked by balance + shape tests only — live owed.
- Plan cache key audited against plan_response reads:
  clusters (scan identity + normal rects determine tile sets;
  sigs+counts pin identity/order), gates, outlets, map_size,
  building rects, severity/summary, in-flood ids. Malformed
  key parts fail open to fresh compute. Deepcopy in/out.
- Rising cache: scan refs held, identity compare — no id-reuse
  aliasing; span in key.
- Nobles: success-only cross-tick, 3 ticks/600 s; tick reset
  (restart) misses; appoint invalidates in finally (even on
  failure); holder death bounded by TTL (documented). Other
  appoint routes: planner ui_appoint is the only daemon route
  found; direct HTTP appoint would ride the TTL.
- Gather untouched (already keyed cache; no safe win).
- No new endpoints; untrusted-input paths unchanged in shape.
