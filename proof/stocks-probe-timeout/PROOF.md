# stocks-probe-timeout — bounded trader walk

Offline only. No DF/daemon/scratch started, live stack untouched.
Base main abc0f6f. No scratch stack was started, so no teardown.

## Problem

Live `collect_timing` (year-341 fort): `stocks.lua`
20756–30080 ms, latest erroring stocks+items at the 30 s RPC
timeout (justice fix already landed; matinfo/brewable/citizen/
wagon memoisation already landed). Root: `is_trader_held` ran
3–5 DFHack general-ref walks (`getContainer` /
`getHolderUnit` ×2 / `getHolderBuilding` ×2) for EVERY
IN_PLAY item, plus a 15-way `df.item_type` comparison chain
per item for the by_material gate.

## Consumer audit (why bound the walk, not split/cache)

Grepped all consumers of `state["stocks"]` / `state["items"]`
(15 modules): assembler snapshot + trends, attention,
planner rules, materials (brewable/food/ore/flux via
by_material, eat-now via items.by_type, slab via by_type),
clothing (by_type + garments), events stock levels, daemon
gates, diagnose, affordances. Both sections are read every
tick for decisions, so:

- **Items detail to slow cadence: rejected.** by_type/picks
  feed per-tick rules (eat-now, dig pick census, slab,
  clothing); staling them stales decisions, and the walk
  cost is the classification, not the emission — a slow
  items collect would still pay the full walk on refresh.
- **Cross-tick holder/container cache by item id: rejected.**
  No cheap invalidation signal: a hauled item keeps
  in_inventory while its holder changes citizen↔merchant,
  so a cached verdict can silently count trader goods (or
  hide fort stock). Within-collect caching is exact; across
  ticks it is not.
- **Inverted walk (mark non-citizen inventories + wagons):
  rejected.** Equivalence rests on inventory/contained_items
  vectors mirroring every general_ref the current walk reads
  (dead/caged holders, nested containers) — unverifiable
  offline and a silent-miscount risk exactly where the
  trader exclusion matters (caravan present).

Chosen: bound the per-item work, keep every field, no
truncation — every IN_PLAY item is still classified/counted.

## Fix (`stocks.lua`, + assembler surfacing)

1. **Flag fast path.** Neither `in_inventory` (held/contained
   — the seeds-in-a-box signature in the stocks.lua header)
   nor `in_building` (built into/contained in a building,
   wagon included) ⇒ no container/holder/building exists for
   the walk to find ⇒ not trader-held. Skips all 3–5 ref
   walks for the on-ground majority. Because this is flag
   semantics, not construction, it **self-verifies**: every
   64th fast-path item runs the full walk; a mismatch is
   counted, that item takes the full verdict, and the fast
   path disables itself for the rest of the collect.
2. **Container verdict cache.** Container-side holder state
   (none/citizen/trader) + wagon verdict computed once per
   container id per collect (same within-collect purity
   assumption as the landed citizen/wagon caches). Item-side
   reads kept per item where they can differ: own holder
   only when the container has none, own holder building
   always (it can be set independently of the container's —
   cached wagon verdict answers only when the item has
   none). Verdict-identical to the old walk case by case
   (see SELF-REVIEW.md).
3. **by_material gate as a set.** One hash lookup instead of
   up to 15 `df.item_type` lookups per item; gated type list
   unchanged (15 types, pinned).
4. **Explicit walk counters** in `stocks.walk`:
   `{in_play, trader_excluded, fast_path, full_walk,
   container_cache_hits, fast_path_checked,
   fast_path_mismatches}` with
   `in_play = fast_path + full_walk - fast_path_checked`.
   Assembler renders a snapshot warning line iff
   `fast_path_mismatches > 0` (malformed/old collects render
   nothing extra). The bound is never silent.
5. **Section error isolation pinned**: stocks.lua timeout /
   ok=false / garbage loses exactly stocks+items (named in
   `errors`, `section_ms` recorded), other sections land —
   already collect()'s behaviour, now test-pinned for this
   shared-file pair specifically.

Also fixed two stale source pins the walk touched: the
brewable test's pre-memoisation `matinfo.decode(it:getMaterial()`
string (failing on main before this track) and the
in_building occurrence counts in bed/stone tests (second
read is the fast path, gates classification only).

## Tests

- New `tests/test_stocks_probe_timeout.py` (7 tests): Lua
  source pins (fast-path flags, sampled check + self-disable,
  container cache with item-side reads kept, walk fields,
  gate-set completeness), mismatch surfacing (incl.
  malformed walk values), collect resilience ×3 failure
  modes.
- Focused: new + brewable + bed + stone + boulder + vg17 +
  justice + observe + tick-collect-latency **141 passed**;
  assembler + materials + clothing + industries **442
  passed**. Ruff clean on touched files.
- Full offline suite not run (focused per task); coordinator
  merge gate runs the AGENTS.md offline invocation + live
  A/B below. No Lua interpreter offline — Lua pins are
  source-shape; execution proof is the live A/B.

## Live A/B steps for the coordinator

1. Deploy, restart daemon only, 3+ ticks on fort 341.
   `collect_timing`: expect `stocks.lua` well under the
   20756–30080 ms band and no stocks/items section errors.
2. Snapshot/journal stocks.walk: `fast_path_mismatches` must
   be 0, `fast_path_checked` ≈ fast_path/64, identity
   `in_play = fast_path + full_walk - fast_path_checked`.
   Any mismatch ⇒ fast path already self-disabled that
   collect; do not merge until the flag invariant is
   understood live.
3. Headlines/by_material/by_type unchanged vs a pre-deploy
   tick at the same paused state (drink/food/wood/stone/
   bed/picks/by_material rows).
4. Caravan-present check (the exclusion that matters): with
   a caravan at the depot, trader goods still excluded
   (drink/food headlines do not jump by the caravan's
   stock; `trader_excluded` > 0).
5. If stocks.lua still > ~15 s, walk counters say why
   (fast_path share vs container hits); next lever is the
   remaining per-item getType/getStackSize/by_type work or
   is_empty_barrel, measured, not guessed.
