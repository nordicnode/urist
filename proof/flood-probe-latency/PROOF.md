# flood-probe-latency — proof

Base: main 70eb121. VM only; no DF/daemon/scratch started (per
task), no merge/push. Live probe_ms given: flood 21763,
gather_box 10353, nobles 5867, dig_site 5005, thread_reach 4225.

## Diagnosis
Flood scan already slow-cadence (WATER_SCAN_EVERY_TICKS=10,
150k-tile bbox cap), connectivity cached per scan. The per-tick
cost on the cached scan was quadratic pure Python plus Lua
whole-map block walks:
- detect_flood: every water tile x every building rect (lived
  test), x every citizen, x normal-water rects; _at_risk:
  buildings x flooded tiles. Synthetic live-scale (15,760 water
  tiles, 401 buildings): detect 1787 ms.
- diff_scans recomputed every tick on two unchanged scans
  (~180-208 ms at 15k tiles); plan_response recomputed every
  tick on an unchanged detection (~88 ms at a 5.7k cluster).
- FORT_WATER_SCAN_LUA walked ALL map_blocks (~16k) to find the
  bbox blocks, and read tiletype+tile_info before flow_size.
- FLOOD_CONNECTIVITY_LUA indexed ALL map_blocks up front per
  cluster probe, even for a sealed pocket visiting ~12 tiles.
- Nobles: trivial Lua, 5867 ms live, every planner tick.
- Gather: already cross-tick cached (5 ticks/1800 s, keyed);
  miss cost is per-level shrub probes — no obvious safe win
  (early-exit would change box choice). Left alone.

## Changes (exact-equivalence optimisations + bounded caches)
flood.py: _RectIndex (16x16 cells per z, oversized rects scanned;
same _tile_in_rect answers) for normal/building/at-risk;
citizen 3x3 neighbourhood set (exact Chebyshev-1); one-pass
at-risk counting and cluster stats; _water_tile exact-shape
fast path with full-validation fallback (same errors). Lua:
scan iterates only bbox blocks via dfhack.maps.getTileBlock
(repo-proven: column.lua/act_dig.lua; nil block = unallocated =
absent before), flow_size checked before tile_info (solid test
still on every wet tile — same emitted set); connectivity lazy
per-block getTileBlock cache (nil -> solid, as missing did).
daemon.py: rising diff cached by scan identity; plan cached by
(scan identity, cluster sigs+counts, normal/building rects,
gate ids, outlets, map_size, severity/summary, in-flood ids) —
dwarf entering water re-plans same tick; copy in/out. Nobles
success cached 3 planner ticks / 600 s (thread-reach shape),
failure still same-tick only, ui:appoint_noble invalidates via
_daemon._ui_appoint_noble wrapper.

## Numbers (synthetic above, this VM)
detect 1787 ms -> ~230-294 ms median; diff ~180 ms -> 0 on
unchanged scans; plan ~88 ms -> 0 on unchanged detection
(15 ms uncached after fast path); nobles probe 1/3 ticks worst
case instead of every tick. Lua wins unmeasured offline (no DF
per task): scan block walk ~16k -> bbox blocks only;
connectivity index build -> visited blocks only.

## Tests
New tests/test_flood_probe_latency.py (13): randomised rect
index vs brute force (incl. oversized/negative), at-risk counts
and lived classification vs brute force over 12 seeded
scenarios, malformed tiles still raise, Lua shape pins,
daemon plan/rising cache snapshot-equivalence + mutation
isolation + in-flood replan + new-scan miss, nobles TTL/expiry/
appoint-invalidation/failure-retry.
Focused: test_flood + test_flood_wiring + test_pre_snapshot_
latency + new = 207 passed. test_daemon.py full = 436 passed.
Ruff clean on touched files.

## Live proof owed (coordinator)
Next live tick_timing: flood probe_ms on scan tick and
off-cadence ticks, nobles probe_ms frequency; confirm water
scan tile set unchanged vs pre-change scan on same fort
(getTileBlock route) and connectivity verdicts unchanged.
No scratch stack was started; nothing to tear down.
