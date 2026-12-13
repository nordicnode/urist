# Gather-box probe cost — 21–90 s/tick root cause + fix (2026-12-12)

Branch `track/gather-box-cost` off main `0b5001c`. Scratch stack:
display `:121`, DFHack RPC 5021, HTTP 8806 (reserved, no daemon
started), state `scratch/gather-box-cost/state`, DF tree
`scratch/gather-box-cost/df` (own copy, saves excluded, removed
after), save `gather-cost-zok` copied from `food-zok-20261212`
(the food-chain Zokunthob copy, 1051-11-22, tick 361371, 26
citizens). Stack recorded at `scratch/gather-box-cost/stack.json`
(DF 28454, Xvfb 25250); teardown at the end of this file. Live
fort untouched (its DF/daemon on :99/5000/8766 throughout; an
earlier attempt in the shared `scratch/m2-embark/df` tree was
killed by another track's reload — hence the own tree copy).
Measurement scripts + raw outputs in `scratch/gather-box-cost/`
(measure.py, measure2.py, measure3.py, measure_after.py,
prove_gather.py + .txt outputs). Wall times are under heavy
multi-track contention on the 1.5-CPU VM (load avg 5–10); Lua
`os.clock` CPU times are the contention-free numbers.

## Diagnosis (measured, same save paused at tick 361371)

13,509 plants in `world.plants.all`; shrubs z55 = 3,449
(edible 707, brewable 1,758, dead 579, marked 31), z54 = 2,016.

Before, per candidate level, `probe_plants.lua` full-map:

- z55: **78.5 / 45.8 / 40.3 s wall** (3 calls), payload 404,191
  bytes of per-shrub JSON objects; a later call hit the 90 s
  timeout boundary (90.0 s). z54: **29.4 s wall**. A derivation
  probing both levels therefore cost ~70–110 s wall — the live
  21–90 s `gather_box` probe_ms.
- Decomposition (Lua CPU): scan `plants.all` 0.04 s;
  classification (raw lookup + material scan per shrub) 0.78 s,
  cached per species 0.05 s; tile-block designation/tiletype
  reads 1.02 s; building the per-shrub tables ~3 s wall;
  **`dfh_encode` JSON encoding 19.0 CPU-s** (pairs + gsub key
  escaping per object) — the dominant cost. Python `json.loads`
  0.007 s. Python scoring (2,005 anchors × 3 pools) 1.4–1.6 s.
- The cross-tick cache keyed on the GatherPlants jobbed set,
  which changes every tick while gathering happens (jobs spawn
  and complete), so it missed exactly when it mattered; centre
  and picked-out changes also forced re-probes although neither
  changes the shrub field.

## Fix (general mechanism, scoring semantics unchanged)

1. **`probe_shrubs.lua`** (new): one `plants.all` scan for ALL
   candidate levels, species classification cached per material,
   tile blocks cached per 16×16 block, field returned as one
   compact `"x,y,z,flags;"` string (flags 1 marked / 2 brewable
   / 4 edible / 8 dead; same fail-closed/fail-open semantics).
   5,465 shrubs (z55+z54) = 64,919 bytes vs 404 KB for z55 alone.
   Remaining Lua cost is the designation/tiletype reads
   (~2.4 CPU-s for two levels; no plant flag bit carries
   dead/marked — verified live, all bits 2–15 false on every
   z55 shrub).
2. **Field cache** in `_derive_gather_box`: the cache stores the
   shrub field keyed on (candidate levels, building count,
   season from the status clock) under the same dual TTL
   (5 planner ticks / 1800 s). The jobbed set, centre, and
   picked-out memory are applied fresh in Python on every call,
   so designating/harvesting/centre moves rescore in
   milliseconds with the box correctly moving off jobbed
   shrubs. Season boundary or building-count change re-probes;
   malformed season/buildings derive uncached; failed/malformed
   probe never cached, count reads unknown (None).
3. **Prefix-sum scoring** (`_score_gather_field`): identical
   food-chain key (useful − travel/10, edible, brewable,
   unmarked total, −distance²), dead/jobbed/marked exclusions
   unchanged; box counts via integral images instead of
   anchors × pools.
4. `probe_plants.lua` (action read-backs): same species
   classification cache + rect/z-first filtering; payload and
   semantics unchanged.

## Live scratch proof (same save, paused tick 361371 unless noted)

- **Equivalence**: compact field vs old per-shrub probe at z55:
  old 3,449, new 3,449, symmetric difference **0** (pos + all
  four flags identical per shrub).
- **Probe cost after**: `probe_shrubs[55,54]` 9.0 / 11.1 / 9.5 s
  wall for BOTH levels (before: 40–78 s for z55 alone + 29 s
  z54). Python rescore of the 5,465-shrub field 105–322 ms
  wall under contention.
- **Derivation (probe_ms equivalent)**: miss 7,405 ms / 4,340 ms
  (two runs, levels [55] from the real collect), **hit 212 ms /
  82 ms**, hit with a changed jobbed set 27 ms — vs 21–90 s/tick
  live before. Box `(132, 55, 55, 142, 65, 55)`,
  brewable_unmarked 1,460 (jobbed-excluded fresh).
- **Gather still targets edible and yields**: box holds 27
  shrubs — 7 live edible (LEEK 4, CABBAGE 3), 12 live brewable
  (RASPBERRY/GRAPE/RYE/QUINOA/WHITE_MILLET), 6 dead, 2 neither.
  `designate_gather` ok, 21 GatherPlants jobs spawned (the 21
  live shrubs). Advanced 361,461 → 364,005 ticks (2,544 ticks):
  **edible_raw_units 7 → 27, food_units 13 → 64**, GatherPlants
  jobs 0 remaining (11 pre-existing jobs also completed in the
  window, so the yield is the box's plus those).

## Tests / gate

- `tests/test_derive_sites_cache.py` updated + new
  `ShrubFieldTests`: live flag combinations, malformed field /
  season tables, edible-beats-brewable scoring, prefix-sum vs
  brute-force equivalence on a 600-shrub two-level field,
  jobbed/picked-out/centre rescore-without-reprobe, season
  miss, malformed-jobs field caching, missing-status uncached.
  36 passed. Gather/diag/ground-level classes in test_daemon /
  test_food_chain / test_lp21_fix converted to the field
  payload: 48 passed.
- Full offline suite (exact AGENTS.md invocation, sparse
  worktree): **8735 passed, 2 skipped, 2 failed** — both
  failures unrelated contention flakes
  (`PlannerLoopTracebackTests.test_tick_failure_logs_traceback`,
  `TestStalePid.test_read_pid_live_daemon_keeps_file`); both
  pass on isolated rerun (2 passed in 2.6 s). Neither touches
  the gather path.
- Ruff clean (`ruff check src/ tests/`: all checks passed);
  `git diff --check` clean.
- Pre-push self-review done: malformed field/season/cache-entry
  inputs fail open to re-probe (tables pinned); failed probe
  never cached and count reads None; scoring key/exclusions
  byte-identical semantics (brute-force equivalence test +
  live field symdiff 0); no new endpoint; diag row format kept
  (cache_hit prefix + per-level outcomes); dead
  `_picked_out_fingerprint` removed. One stated bound: marked
  flags can be TTL-stale (designations are not in the collect)
  — same bound as the previous cache, and the jobbed set (the
  duplicate-designation guard) is always fresh.

## Teardown

`teardown_scratch.py teardown` killed DF 28454 (SIGKILL) and
Xvfb 25250 (SIGTERM) but reported rc=1 (RPC 5021 still
listening at its verify instant); immediate re-check:
`teardown_scratch.py check` rc=0 (both PIDs gone-confirmed,
stack DOWN), ports 5021/8806 free, `:121` socket gone. Scratch
DF tree and the copied save removed; measurement scripts and
outputs kept under `scratch/gather-box-cost/`.
