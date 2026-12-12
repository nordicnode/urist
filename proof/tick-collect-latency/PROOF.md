# tick-collect-latency — audit + low-risk wins

Offline only. No DF/daemon/scratch started, live stack untouched,
journal/state read read-only (`mode=ro` sqlite + daemon.log tail).
Base main 600dfc9. No scratch stack was started, so no teardown.

## Headline finding: it is not one collect, it is contention

The tick does **not** collect while unpaused. `_planner_tick`
(daemon.py ~4191) pauses (verified, `paused_read(restore=False)`)
before the full collect and stays paused through decide/act;
unpause is at the tick tail. Action bursts unpause briefly by
design (`actions._wait_for_paused`).

What else runs on DF's single RPC thread during those paused
minutes is the problem:

1. **The event poller lite-collected every 10 s through the whole
   tick.** `EventPoller._run` waits `paused_interval=10s` *after*
   each poll; while the tick holds the game paused for 6+ minutes
   every poll passes the "already paused" gate and runs a lite
   collect (status, units_lite, jobs, reports, justice; +stocks
   and mandates on the 60 s slow cadence), holding the daemon
   lock the whole time. The planner only holds `self.lock` for
   its initial collect, so poller collects interleave with the
   tick's probes at per-RPC granularity (client `_lock`
   serialises calls, not sequences) and block anything needing
   the daemon lock (planner actions, HTTP actions — the 88 s
   `queue_job`). At a lite collect of even 10–20 s under load
   that is roughly 10–18 redundant collects per 360 s tick,
   each re-walking units/jobs/justice, for a detector whose
   diffs during a paused tick mostly re-observe the planner's
   own collect. This is the single largest lever found.
2. **Per-tick derivation probes rival the collect.** See phase
   reconstruction below: snapshot→model-start was 59–144 s.
3. DF rendering at ~84% CPU while paused on a ~1.5-CPU VM means
   every Lua walk above is competing with the render loop;
   nothing in the harness can fix that except asking DF for
   less work (items below) — coordinator may also test DF
   print-mode/FPS-cap settings live, out of scope here.

## Measured phase reconstruction (journal + daemon.log, 2026-12-12 UTC)

Tick-done lines give total + end time; `snapshot`, `gather_box_diag`,
`job_stuck` (from `_diagnose_suspended_jobs`, after `_derive_sites`),
`model_call_timing`, and decision rows timestamp the phases.
Tick start = done − tick_ms (clock starts at the full collect).

| tick | total | collect→snapshot | snapshot→job_stuck (derive_sites etc) | job_stuck→model start (gather etc) | model | actions/tail |
|---|---|---|---|---|---|---|
| A 02:13:27 | 452 s | 313 s | 65 s | ~2 s | 3.1 s* | labor_toggle 59.7 s |
| B 02:21:15 | 370 s | 151 s | 71 s | 65 s (gather_diag 02:18:55) | 2.4 s | 3.4 s + tail |
| C 02:38:06 | 360 s | 280 s | 59 s | 9 s | 11.5 s | ~0 s |

*A's model row is the 02:12:27 call (3,076 ms). Cold ticks (A, C:
first tick after restart) pay cold caches in collect→snapshot:
gather warm-up derivation, trading depot/item-values reprobes
(600 s caches, cold), farm plan. B (warm) still spent 151 s
pre-snapshot and 136 s snapshot→model.

So "collect-dominated" is only half true: the full collect is
inside collect→snapshot alongside flood detection, trading,
mood/thread-reach/stairwell probes, dig/gather warm-ups and
`_record_snapshot` (assemble ×2, ~0.02 s each per the in-code
measurement — not the cost). There was **no journal split** for
any of it: `model_call_timing` existed, collect/tick phases did
not. That gap is fixed below so the next live run measures
instead of reconstructing.

Historical per-section costs already in code (scratch mature
fort, 2026-12-05, daemon.py `_record_snapshot` comment): full
collect 31–40 s; items 15 s, stocks 10 s, units 8 s, buildings
8 s (note items+stocks are one `stocks.lua` call in `collect()`
— those numbers came from separate section collects). Poller
lite was ~1.6 s and stocks ~0.9 s on a 7-citizen fort
(2026-11-26); fort 341 is far past that scale, which is why the
10 s cadence now saturates.

## Collect path trace

`_planner_loop` → `_planner_tick` → `paused_read(observe.collect)`
(FAST_SECTIONS = 12 sections, 11 Lua files + embedded caravan
dump, sequential RPCs, 30 s timeout each) → `_detect_flood`
(water scan every 10 ticks, cached detection) → `_compute_trading`
(nobles probe; depot plan + item-values dump cached 600 s) →
mood probe (only if mood active) → thread-reach probe (every
tick) → stairwell probe (only when thread stranded) → dig/gather
cold warm-ups → `_record_snapshot` → manager/broker (nobles,
cached per tick) → `_derive_sites` (5× `placement.find_sites`)
→ diagnose/traps/trends → suspended-construction reachability
(probe_site per suspended construction) → `_derive_gather_box`
(probe_plants per candidate level) → farm plan (cached 120 s)
→ `planner.tick` (model + actions; actions do their own
collects/probes/postconditions) → goals/quicksave → post-tick
poller sample (action ticks) → unpause. Concurrently: poller
thread (above), HTTP routes (snapshot serves the tick cache
while the loop runs; fresh collects on other routes queue on
the same lock/RPC), tick-watch, pause guard.

## Redundant full scans (per tick unless noted)

| scan | where | cost driver |
|---|---|---|
| items IN_PLAY + trader-held walk (getContainer/getHolderUnit/getHolderBuilding per item) + matinfo decode per gated stack | stocks.lua | largest section historically |
| units.active ×2 (hf map + main) + per-citizen needs/skills/labors/wounds/inventory/relations/social/traits(50 facets)/emotions | units.lua + json.lua helpers | diary-grade detail every tick |
| units.active again | status.lua | population recount collect already has |
| plants.all | map.lua (counts only), probe_plants (gather, per level), probe_site (**per probe**: plants+units+buildings full scans + canWalkBetween) | gather + up to ~60 probe_site/tick in _derive_sites (5 searches × probe_budget 12) |
| buildings.all (+linked mechanisms/refs) | buildings.lua; again in every probe_site | |
| jobs list + general_refs + manager orders | jobs.lua — in full collect, poller lite, postconditions | |
| crimes/incidents/punishments (history, grows unbounded) | probe_justice.lua — full collect **and** poller lite | year-341 history |
| burrow blocks 16×16 per block | probe_burrows.lua | |
| items.all + canWalkBetween per z-level | probe_thread_reach.lua, every tick | |
| column probe (probe_tile_shapes) | `_derive_dig_site`, called 2–3×/tick (score_ctx inside _derive_sites, planner.tick arg, +stairwell/cold warm) | repeated identical derivation |
| slice renders 41×41 ×2–3 levels | find_sites (shared slice_cache within one derivation — already cached) | re-rendered every tick |
| areas scan_blocks + survey | server context — **cached** (areas: no TTL; survey: season-stale flag, cache-only in tick) | not per-tick; warm was ~70 s at restart (areas_warmed 02:31:04) |
| designations block scan, wealth item-value pass, water bbox scan | on-demand / 10-tick cadence | already gated |

Caching already present: stocks+items one call; slice_cache per
derivation; nobles per tick; depot/item-values 600 s; farm
120 s; areas/survey spatial cache; placement/sites/gather/dig
previous-tick caches for the snapshot; HTTP snapshot tick cache;
mandates on poller slow cadence; flood scan 10-tick + verdict
cache. Missing: anything across ticks for derive_sites,
gather_box, dig_site (even within a tick), thread_reach,
justice, units detail, map/status recounts.

## Implemented (low-risk, no snapshot-content change)

1. **Poller collect suppression during planner ticks**
   (`events.py`, `daemon.py`, `routes_events.py`). Background
   polls drain the watcher (P0 events still publish) but do not
   collect while a tick runs, except **one** lite collect per
   tick episode so the detector/accounting still gets a sample
   of the paused world (a running-game poll during an action
   burst does not spend the allowance). Explicit samples
   (post-tick, advance-clock) pass `force=True`. Estimated
   saving: removes ~9–17 of ~10–18 lite collects per 360 s
   tick and the lock/RPC queueing behind them; wall saving is
   less than the sum (interleaved), plausibly **60–200 s/tick**
   on fort 341 — the A/B below measures it. Behaviour change is
   detector sample *timing* only; diffs land at the one
   mid-tick sample, the post-tick sample, or the next poll.
2. **Section + phase timing journal** (`observe.py`, `daemon.py`).
   `collect()` records `meta.section_ms` keyed by Lua file
   (stocks.lua counted once) + caravans/water; daemon journals
   `collect_timing` (JSON, model_call_timing shape) and
   `tick_timing` (collect/pre_snapshot/snapshot/derive/planner/
   tail/total ms). Additive meta only; malformed timing journals
   nothing. This is the instrument the A/B reads.
3. **Lua source cache** (`lua_source.py`, used by observe +
   actions loaders). mtime/size-keyed; byte-identical chunk,
   edited helpers still picked up next call. Small Python-side
   saving (dozens of 14 KB prelude reads/tick), removes noise
   from section timing.
4. **stocks.lua memoisation**: brewability per plant-raw index;
   material token per (type, material, index) incl. the
   BOULDER/ROUGH prefix strip and decode-failure caching.
   Pure functions of the key within one collect; output
   identical by construction. Saves a matinfo decode+getToken
   per gated stack beyond the first of each material.

## Ranked plan (not implemented — needs live proof / design call)

1. **Cache `_derive_sites` across ticks** (invalidate on
   building-count/centre change or N ticks; build actions
   already re-verify). ~60–70 s/tick measured snapshot→job_stuck
   is mostly this. Est. saving 40–65 s/tick. Risk: stale sites
   render in snapshot; mitigated by re-verify + invalidation.
2. **Cache gather_box** until a gather designation/jobbed-set
   change or N ticks. ~65 s on tick B. Shrubs change slowly;
   picked-out clearing already exists. Est. 30–60 s/tick.
3. **Memoise `_derive_dig_site` per tick** (key: state tick).
   2–3 identical derivations → 1. Est. seconds–tens of seconds
   depending on column-probe cost under load; zero behaviour
   change (same state, paused).
4. **probe_site batching / plant-unit-building index**: one Lua
   call verifying N candidate rects with the three full scans
   done once, or pre-filter via slice grid (already rendered).
   Attacks the ~60×(plants+units+buildings) scans inside
   _derive_sites. Bigger Lua change; equivalence must be pinned
   live (free/reachable/problems identical per rect).
5. **Justice slow cadence** (like mandates): crimes/incidents
   history out of FAST_SECTIONS + poller lite, refreshed every
   N ticks / on watcher signal. Snapshot/planner read previous
   value (mandates precedent). Est. unknown until collect_timing
   lands — measure first.
6. **Units detail split**: relations/social/traits/emotions are
   diary/snapshot detail; collect them on a slow cadence or
   only when diary/snapshot needs them, lite citizen core per
   tick. Needs consumer audit; snapshot content changes, so
   test-pin equivalence of planner-visible fields.
7. **Thread-reach cache** keyed by (loom pos, thread units):
   skip probe when unchanged. Small, safe.
8. **status/map recount removal**: derive population/plant
   counts from units/map data already collected, or drop
   map.lua from FAST (size/z/region are static; plant counts
   slow). Small.
9. **Stop-time**: daemon stop timing out 180 s mid-tick is a
   consequence, not a cause — a tick that fits in ~60 s makes
   stop land between ticks. No separate fix proposed; re-check
   after 1–2. (Stop already pauses + quicksaves; do not kill
   mid-tick blindly.)
10. **DF render CPU**: coordinator-side live test of FPS cap /
    print mode on the VM fort; if render drops from 84%, every
    Lua walk above gets faster. Not a code change here.

## Live A/B steps for the coordinator

1. Baseline (current main, if still needed): 3 planner ticks on
   fort 341, record tick-done ms from daemon.log. (Journal
   already has 360/370/452 s.)
2. Deploy this branch, restart daemon only (no DF restart),
   let 3+ ticks run (first tick is cold-cache; compare ticks
   2–3). Read journal:
   `SELECT detail FROM daemon_events WHERE kind IN
   ('collect_timing','tick_timing') ORDER BY id DESC LIMIT 6;`
   Expect: tick total down materially; section_ms names the
   real section costs; derive_ms still ~60 s (plan item 1).
3. Verify detector still samples: job accounting / events keep
   landing (one mid-tick + post-tick sample); freshness ages in
   /v1/status grow during a tick and reset after — expected.
4. Verify snapshot content unchanged in shape (5270-token class
   snapshot, no section errors), decisions still land, game
   unpauses at tick end, stop completes inside 180 s.
5. If tick still >180 s, implement plan 1+2 next (largest
   measured phases), re-run the same A/B.

## Tests

- New `tests/test_tick_collect_latency.py` (9 tests): section_ms
  keying/count-once + failed-section timing; Lua cache
  byte-identical/edit pickup/missing raises; poller suppression
  (one per episode, force, running-game allowance, re-arm,
  unsuppressed unchanged); daemon timing journal + malformed
  journals nothing.
- Focused suites: test_observe + test_bed_count + new file
  58 passed; test_events + parked-poller 190 passed;
  test_daemon 436 passed. Ruff clean on touched files.
- Full offline suite not run (focused per task); coordinator
  merge gate should run the AGENTS.md offline invocation +
  live A/B above. stocks.lua memoisation has no offline Lua
  execution test (no Lua interpreter in the test env; existing
  stocks tests are source-shape) — equivalence is by
  construction and must be confirmed in the live A/B
  (stocks headlines/by_material unchanged vs pre-deploy tick).
