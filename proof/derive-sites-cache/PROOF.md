# derive-sites-cache — ranked plan items 1+2

Offline only. No DF/daemon/scratch started, live stack untouched.
Base main 3000402. No scratch stack was started, so no teardown.
Implements items 1+2 of proof/tick-collect-latency/PROOF.md's
ranked plan (cache `_derive_sites` across ticks, est. 40–65 s/tick;
cache gather_box, est. 30–60 s/tick). Live A/B below is owed —
nothing here is live-verified yet.

## What changed

`src/dfagent_harness/daemon.py` (+ a stamp comment in
`server/routes_observe.py`), new `tests/test_derive_sites_cache.py`.

Both derivations now cache across planner ticks under the same
rules:

- **TTL bound, both kinds:** served for at most
  `DERIVE_SITES_CACHE_TICKS` / `GATHER_BOX_CACHE_TICKS` = 5 planner
  ticks (derivation tick + 4 hits; the 5th tick re-derives) AND at
  most 1800 s wall (`*_CACHE_MAX_AGE_S`), whichever expires first.
  The wall bound is the backstop for callers that never advance
  the planner tick count (loop-paused snapshot route, where each
  fetch is a decision tick). A planner tick counter that goes
  backwards (reset / fort change) or is known on only one side is
  a miss.
- **Invalidation keys from collect data** (below). Any malformed
  key part or malformed cache entry fails open to a fresh
  derivation — the pre-cache behaviour — never a guessed serve.
- **Partial/failed derivations are never cached:** a deadline-cut
  sites derivation (`derive_partial`), any `find_sites` /
  score-context exception, or a gather probe that did not return
  ok on every level clears the entry, so the next tick re-derives
  instead of pinning an incomplete answer for the TTL.
- **Stamps stay honest:** `_sites_cache_at` / `_placement_cache_at`
  are stamped by `_derive_sites` at derivation time and are NOT
  refreshed on a hit (the tick and the snapshot route previously
  re-stamped after every call; both refreshes removed). The
  route's 120 s freshness gate now re-checks the cache cheaply
  (anchor + fingerprints, no RPC) instead of re-deriving, and the
  age it reads is the derivation's true age. A hit journals
  `derive_sites_cache` (age + ticks); a gather hit journals the
  usual `gather_box_diag` row with a `cache_hit` outcome, keeping
  one diag row per call.
- **Mutation isolation:** stored values are deep copies; a hit
  returns a fresh deep copy and restores `_placement_cache` from
  a copy (merging `get_placement` subtype entries added since, so
  a refuse search is not wiped by a sites hit).

### Item 1 — `_derive_sites` key

(Buildings fingerprint, areas fingerprint, centre, surface_z,
reachability-origin presence, blocked-sites fingerprint).

- Buildings fingerprint is strictly stronger than the ranked
  plan's count/centre: count plus per-building (id, type, subtype,
  x1/y1/x2/y2/z, center, zone_kind, construction_stage, stockpile
  categories), order-insensitive. A same-count swap, move, resize
  or construction-stage change misses. Volatile fields
  (contained items, building jobs, crop, trap state) are excluded
  so the key does not churn every tick.
- Areas fingerprint: surface_z + each area's (id, kind, bbox) in
  order (order matters: `spatial.surface_area` falls back to the
  first area).
- Centre/surface_z come from the same `placement_anchor` call the
  derivation already made (areas warm + anchor still run on a hit;
  no RPC when areas are warm), so a centre move is seen.
- Citizens moving (the reachability from-point) do NOT invalidate:
  reachability was verified from inside the fort, and build
  actions re-verify each site at build time (`probe_site` +
  blocked-site substitution). The from-point going None (0
  citizens) does invalidate.
- Blocked-sites memory is in the key: a site that failed a build
  since the derivation is never re-served from cache.
- `_score_ctx` stays the derivation tick's on a hit (buildings are
  key-pinned; threats/entrance age within the TTL). Its consumer
  `_compute_trading` already read it one tick stale; the depot
  plan it feeds is itself cached 600 s.

### Item 2 — `_derive_gather_box` key

(Candidate levels, centre, GatherPlants jobbed set, picked-out
fingerprint, building count.)

- The jobbed set is the designation signal available in the
  collect: designating a box spawns GatherPlants jobs and
  harvesting completes them, so either misses. A bare designation
  that has not jobbed yet is not in the collect (designations are
  not a FAST section), so within the TTL the box can be
  re-suggested; `designate_gather` re-probes the shrubs itself
  and records picked-out on "no shrubs", and picked-out is in the
  key, so that path self-corrects. This is the ranked plan's
  "designation/jobbed-set change" as far as collect data allows.
- Building count: a building placed on the box's shrubs misses
  (count only — construction-stage churn must not miss).
- A missing/malformed jobs or buildings section still derives
  (fail open toward gathering, as before) but never caches:
  unknown jobbed set is not "no jobs" for caching.
- The field count (`_gather_brewable_unmarked`) is stored and
  restored with the box. A cached None box (nothing unmarked
  left) is a real entry, so the tick's cold-cache warm-up re-ask
  while the box is None is free.
- The stored key re-reads picked-out AFTER the derivation's
  `clear_containing`, so the next tick's key matches the
  post-derivation memory it will actually see.

## Snapshot staleness, stated plainly

Within the TTL the snapshot/planner can see sites and a gather
box up to 4 planner ticks old when nothing in the keys changed.
What can still change underneath: a unit/plant/item moving onto a
site, a dig completing (tiles/reachability), shrubs dying or
regrowing, a designation not yet jobbed. Every consumer that acts
re-verifies: build actions probe the site, `designate_gather`
probes the shrubs, blocked/picked-out records invalidate. The
failure mode is a refused action with a fix hint (and a blocked /
picked-out record that forces re-derivation next tick), not a bad
build or a duplicate designation. Staleness is bounded by the
dual TTL and visible: derivation stamps are not refreshed, hits
are journaled with age.

## Tests

- New `tests/test_derive_sites_cache.py`: 29 passed. Hit (no
  re-probe, identical sites/box/count, stamps unrefreshed,
  mutation isolation, citizen-move still hits, unrelated job
  still hits, None box cached), miss per key part (building
  count, same-count move, areas, blocked record; jobbed set,
  picked-out, centre, building count), both TTLs + future stamp,
  partial/failed never cached, malformed buildings/jobs derive
  uncached, malformed-entry tables fail open, fingerprint helper
  tables, get_placement subtype entry survives a hit, and
  snapshot equivalence: `assemble()` text identical for miss vs
  hit inputs (sites + placement + gather box + count).
- Focused existing suites: test_derive_sites +
  test_tick_collect_latency + snapshot gather/dig cold-cache
  36 passed; test_daemon 436 passed; test_server 104 passed.
- Ruff clean on touched files.
- Full offline suite not run (focused per task); coordinator
  merge gate should run the AGENTS.md offline invocation + the
  live A/B below.

## Live A/B steps for the coordinator

1. Baseline: with tick-collect-latency deployed, record 3+ ticks
   of journal `tick_timing` (derive_ms) + `gather_box_diag` rows
   on the live fort. Expect derive_ms ≈ 120 s class (sites ~60 s
   + gather ~65 s on the measured ticks).
2. Deploy this branch, restart daemon only (no DF restart). Let
   6+ planner ticks run. Read journal:
   `SELECT detail FROM daemon_events WHERE kind IN
   ('tick_timing','derive_sites_cache','gather_box_diag')
   ORDER BY id DESC LIMIT 30;`
   Expect: tick 1 derives (no hit rows); ticks 2–5 journal
   `derive_sites_cache hit age_s=…` + `gather_box_diag …
   cache_hit …` and derive_ms drops by roughly the sites+gather
   share (est. 70–125 s/tick combined on hit ticks); tick 6
   re-derives (TTL), or earlier on any tick where a building was
   placed/completed, a gather was designated/harvested, or a
   build failed (blocked record) — that tick's derive_ms spikes
   back, which is the invalidation working, not a regression.
3. Verify content: snapshot sites/gather box on hit ticks match
   the derivation tick's (same coordinates/count in the Gather
   and Placement lines), decisions still land, a build at a
   cached site either builds or refuses with the usual fix hint
   and the next tick re-derives (blocked record), a gather
   designation on the cached box spawns jobs and the next tick's
   box moves on (jobbed-set miss — no duplicate designations of
   the same shrubs).
4. Verify stop completes inside 180 s and tick total is down
   materially vs the tick-collect-latency baseline; if derive_ms
   on hit ticks is still large, the remainder is
   diagnose/suspended-reachability/farm-plan (ranked items 3+),
   not these two derivations.
