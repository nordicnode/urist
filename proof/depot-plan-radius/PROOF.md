# PROOF — depot-plan-radius (PARTIAL, wound down 2026-12-08)

> **Brought onto `track/trade-caravan-leg` 2026-12-09 (copied, not
> re-run).** The audit and the live geometry below are the evidence the
> trade leg uses for its sixth owed item. Since this branch was written:
> the radius refusal is implemented in `f4b0b73` (`find_sites` refuses a
> radius outside 3..30 instead of clamping, reports `radius_honored` /
> `radius_clipped`, and `plan_depot` refuses an unhonoured radius with
> the radius and cut sides named), and the clean-base r20/r30 sites are
> replayed in `tests/test_trading.py`. The escalation in "Exact next
> step" (r20 -> r30 with `probe_budget >= 30`) is **not built**: it is
> the owner's decision, because on this clean base r30 still yields no
> legal depot site. Live proof is still owed; the cloud VM has no
> display.

## Verdict: AUDIT DONE, NO FIX YET (wind-down order 16:23 PT)

Mikey ordered development wrapped up before the fix was written.
This branch carries the audit + live geometry only. No product
code changed. Suite not run (nothing to test yet).

## Map (pre-fix, origin/main 5e1f2e8)

- Derivation: `daemon.py` `_derive_depot_plan` (~:9189) calls
  `placement.find_sites(client, "depot", 5, 5, centre, surface_z,
  from_pos, limit=5, ctx=ctx)` with NO search_radius/probe_budget,
  so `placement.py:1111` defaults apply: `search_radius=20`,
  `probe_budget=12`, z levels `(surface_z, surface_z+1)`.
  Empty rects -> status "no verified 5x5 depot rects near the
  fort centre" (daemon.py ~:9238). Then trade-stockpile gate,
  then entrance gate, then `depot_probe.plan_depot_from_probe`.
- Rect search: `sites.find_free_rects` returns floor rects
  nearest centre first, capped at probe_budget; each is verified
  by probe_site.lua (free + canWalkBetween reachable from
  from_pos) in `placement.find_sites` (~:1247); scorer hard gates
  for depot: only hostile-within-20 (`placement.py:611`).
- Wagon probe: `lua/probe_depot.lua` — real 3x3-centre BFS flood
  fill to map edge (stairs/trees/buildings/tracks block),
  free/inside (outside_tiles==0)/parking 3x4/edge>=10/
  near_stockpile (Chebyshev <=20)/blocks_corridor gates;
  `trading.depot_site_ok` (trading.py:354) requires ALL gates,
  unknown = refusal. Ranking `depot_probe.rank_depot_candidates`
  prefers legal, then smallest edge_distance.
- Planner rule: planner.py ~:4631 fires build_depot only on a
  buildable plan + no depot. Cached plan re-probed every
  DEPOT_PLAN_REPROBE_S=600 s (daemon.py:910).

## Live geometry (scratch :136/RPC 5035/HTTP 8811, clean base
## region2-00125-04-01, paused; geometry.py, live-proof.jsonl)

Anchor centre (93,105), surface_z 175, from (97,95,175).
Only building: Carpenters workshop (93,105,175). NO stockpile
at all -> trade_stockpile_pos None. Wood 123, stone 0.

Variants (limit 5, same ctx/from):
- A daemon exact r20/b12: 2.23 s, sites
  [93,87,176] [92,87,176] [93,86,176] [92,86,176] [93,85,176]
  (all surface+1 hilltop; surface r20 yielded none)
- B r30/b12: 1.46 s, sites [112,101,175] [113,101,175]
  [114,105,175] [114,104,175] [114,106,175]
- C r20/b30: same as A (2.25 s) — budget is NOT the binder here
- D r30/b30, F r30/b60: same as B (1.55/1.8 s)
- E r40/b30: 0.0 s, NO sites, no blocked — slice render
  apparently fails/empty at that rect size; investigate before
  using radius 40.

Wagon probe on B sites (1.2 s): ALL refused honestly —
inside=false (23-25/25 outside tiles), wagon_accessible=false
(no 3-wide route to edge), near_stockpile unknown (no
stockpile); parking ok except [112,101,175]. legal=0.
So "valid sites at radius 30" (trade-screen-route) means
placement-verified rects only; no legal depot site exists on
the clean base (inside+wagon needs a roofed/ramped site the
clean base does not have). The r20 hilltop rects were not
wagon-probed in this run.

Daemon warm-before leg was started (loop resumed, HTTP 200)
and killed by the wind-down order before the trading cache
settled; the daemon-side refusal was NOT re-reproduced this
run (geometry A suggests state-dependence: with this anchor
r20 returns hilltop rects, so the trade-track refusal likely
came from a later fort state/anchor).

## Exact next step (for local continuation)

1. Reproduce daemon refusal first (warm leg in live_proof.py);
   pin which state/anchor makes r20 empty.
2. Fix in `_derive_depot_plan`: escalate search when the r20
   search yields no rects (or no legal candidate): retry
   search_radius=30 AND probe_budget>=30 (budget must rise or
   the same 12 nearest rects are re-probed and widening is a
   no-op when they fail probe_site). Same verification
   throughout; dedup rects; prefer the nearer radius's sites.
   Do not use radius 40 until the E-variant empty render is
   explained.
3. Tests in tests/test_daemon.py DepotPlanDerivationTests:
   r20 empty -> r30 rects used; r30 also empty -> honest
   refusal status; r20 non-empty -> no second search.
   Update fake_find signatures for new kwargs.
4. Live proof: before refusal, after derivation returns
   verified rect(s) and progresses to the next honest gate
   (stockpile/wagon/inside refusal naming sites), depot built
   via build_depot at a derived rect, decide() would-fire leg
   (live_proof.py build/decide phases ready). Full offline
   suite exact AGENTS.md invocation + ruff.

## Teardown

Stack recorded scratch/depot-plan-radius/stack.json
(daemon 13591, DF 11831, Xvfb 11817, :136/5035/8811).
teardown rc=0 (all pids gone, ports free); check rc=0.
S2 untouched. No merge, no HANDOVER edit, no deploy.
