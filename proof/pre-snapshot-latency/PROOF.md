# pre-snapshot-latency — per-probe timing + redundant-probe removal

Offline only. No DF/daemon/scratch started, live stack untouched,
no merge/push. Base main abc0f6f. No scratch stack was started,
so no teardown.

Live context (coordinator): tick total 309 s = collect 60 s,
pre_snapshot 158 s, derive 7.6 s, planner 83 s. Pre-snapshot is
flood → trading → mood → thread-reach → stairwell → dig/gather
warm-ups, with no per-probe split in tick_timing. This track
adds that split and removes the redundant work the code audit
found; it does not claim a measured live saving — the next live
ticks' probe_ms is the measurement.

## Audit findings (redundant work per tick)

1. **Failed nobles probe re-ran up to 4× per tick.** `_nobles`
   cached only success; broker + leader (trading, pre-snapshot)
   and manager + broker-present (derive) each re-ran the
   identical failed probe.
2. **Depot refusal re-probed every tick.** `_derive_depot_plan`
   cached only a successful plan despite its docstring claiming
   "buildable or refused" — no-rects / no-stockpile /
   no-entrance / probe-error all re-ran `find_sites` (slice
   renders + probe_site) + the wagon-path probe each tick.
   Worse, the cheap pure checks (stockpile, entrance) ran
   *after* the expensive `find_sites`.
3. **Item-values failure re-walked every item every tick** and
   discarded stale goods it already held (sell list dropped to
   None on a transient probe failure).
4. **Thread-reach uncached**: `items.all` + up to 4
   `canWalkBetween` per z-level, every tick, even when thread
   stock is zero.
5. **Dig site derived 3–4× from the same paused collect**
   (stairwell strand check, cold warm-up, `_derive_sites`
   score context, planner.tick argument), each re-running
   column-class probes.
6. **Gather warm-up never warmed**: a legitimately-None box
   read as "cold cache" forever, so the derivation ran in
   pre_snapshot every tick instead of the derive phase (the
   cross-tick gather cache made the re-ask cheap when probes
   succeed; on probe failure it re-probed every level
   pre-snapshot). Dig warm-up has the same shape but the memo
   (5) caps it at one derivation total.
7. Already fine, left alone: flood water scan (10-tick
   cadence), mood (only when active), stairwell (only when
   stranded), sites/gather cross-tick caches, depot/item-values
   success TTLs (600 s ≈ every other 309 s tick — kept; the
   probe_ms split will show whether raising them is warranted).

## Implemented

1. **Per-probe timing in tick_timing (additive).** `probe_ms`
   dict inside the existing tick_timing JSON: flood, trading,
   mood, thread_reach, stairwell (pre-snapshot) plus nested
   nobles, depot_plan, item_values, dig_site, gather_box, each
   with a `<name>_calls` count so repeated identical probes are
   visible. Nested probes accumulate via a per-tick sink
   (`_record_probe_ms`, no-op outside a tick, never raises).
   Malformed probe entries are dropped at journal time.
   Residual = pre_snapshot_ms − sum(pre-snapshot probes).
2. **Nobles failure cached per tick** (`(tick, None)`, init
   sentinel `(-1, None)` so tick 0 still probes). Unknown
   stays unknown to all four readers; next tick retries.
3. **Depot refusal cache**: refusal status served for
   `DEPOT_PLAN_REFUSAL_CACHE_S` (600 s, same staleness a cached
   plan accepts) or until the context signature (centre,
   surface_z, entrance, stockpiles) changes. "No placement
   context yet" is never cached (resolves within the tick).
   Cheap stockpile/entrance checks moved before `find_sites`
   (multi-block status now names the cheap block first; plan
   outcome unchanged).
4. **Item-values failure backoff** (300 s): failure served
   without re-walking items; stale goods build the sell list
   (status names the staleness) instead of dropping it.
   Malformed (non-dict) dump is a named failure, not a crash.
5. **Thread-reach cache**: key (loom, thread_units, buildings
   fingerprint), TTL 3 planner ticks / 1800 s wall (the
   `_derivation_cache_fresh` shape). Zero thread skips the
   probe entirely (reachable 0, no levels — the Lua's empty-set
   result; stocks headline and probe total agree by design).
   Failure never cached; malformed key derives fresh, stores
   nothing. Digging a new path is bounded by the tick TTL;
   the stairwell rule still carves from cached levels.
6. **Dig-site memo for one collect**: keyed on state object
   identity (strong ref, no id reuse) + planner tick + input
   fingerprint (buildings, citizen positions, areas).
   Same-tick callers derive once; a fresh collect always
   re-derives (tile classes never served across a world
   advance); in-place input mutation misses; malformed
   fingerprint disables the memo. Hits return copies and
   restore `self._dig_site`.
7. **Gather warm-up once**: only until the first derivation
   completes; after that the previous-tick snapshot convention
   applies as it already did for a warm box.

Snapshot equivalence: probe_ms is journal-only. Caches serve
values identical to a fresh derivation under their keys
(thread-reach/dig pinned by test); bounded staleness is the
same class the sites/gather caches already accept, with
action-time re-verification unchanged. The two deliberate
text changes: depot multi-block status precedence, and the
stale-goods sell-list status.

## Tests

- New `tests/test_pre_snapshot_latency.py` (16 tests): probe_ms
  journal + malformed dropping, sink accumulation/counts,
  nobles failure once-per-tick + next-tick retry + raising
  probe, depot refusal cache/signature invalidation/cheap-
  checks-first/no-context-not-cached, item-values backoff/
  stale-goods/malformed dump, thread-reach zero-skip/cache
  equivalence/stock-change miss/TTL miss/failure-not-cached,
  dig memo once-per-collect/mutation-miss/fresh-collect
  re-derive/None memoised, gather warm-up gate.
- Focused suites: test_daemon + test_trading + test_clothing +
  test_digging + snapshot dig/gather/first-tick +
  derive_sites_cache + tick_collect_latency + new file:
  **757 passed, 83 subtests**. Ruff clean on touched files.
- Full offline suite not run (focused per task); coordinator
  merge gate should run the AGENTS.md offline invocation.

## Live A/B for the coordinator

1. Deploy, restart daemon only, 3+ ticks on fort 341.
2. Read `tick_timing`: probe_ms names the real pre_snapshot
   split (expect trading/depot_plan/item_values to dominate
   the old 158 s on refusal/failure ticks, then collapse on
   cached ticks); `*_calls` should read 1 for dig_site/nobles.
3. Verify snapshot shape unchanged, decisions land, game
   unpauses at tick end. If trading still dominates on
   success-TTL ticks, the next lever is the 600 s
   depot/item-values TTLs vs the 309 s tick period.
