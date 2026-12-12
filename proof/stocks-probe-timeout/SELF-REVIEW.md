# stocks-probe-timeout — self-review (pre-push gate)

Diff re-read as critic. Findings: none blocking; notes below.

## Equivalence check, trader_held_full vs old is_trader_held

- Container, holder trader: old true before wagon check; new
  holder_state==2 true. ✓
- Container, holder citizen: old holder=citizen (item holder
  never read), wagon from item hb else container hb. New:
  holder_state==1 skips item holder; item hb read, wagon
  verdict from it, else cached container wagon. ✓
- Container, no holder: old falls to item holder, then item
  hb else container hb. New holder_state==0 reads item
  holder; same hb order. ✓
- No container: identical reads in identical order. ✓
- Cached wagon never overrides an item-side holder building
  (the seeds-in-box case) — deliberately kept per-item.
- Lua precedence: `hb ~= nil and building_is_wagon(hb) or
  false` and `holder_is_citizen(holder) and 1 or 2` both
  yield strict booleans/ints. ✓
- Sampled fast-path item: counted in fast_path, full_walk
  and fast_path_checked; identity in PROOF.md holds. A
  sampled trader verdict excludes the item, increments
  mismatches + trader_excluded, disables fast path. Items
  fast-pathed before a mismatch may be miscounted that one
  collect — explicit via walk counters + snapshot warning,
  not silent. Residual risk accepted: sampling every 64th
  bounds detection latency within a collect; the live A/B
  (mismatches==0, caravan check) is the merge gate.
- Within-collect purity: container verdict cache assumes a
  container's holder/building don't change mid-collect —
  same assumption as landed citizen/wagon caches; collect
  runs paused in the planner tick, poller lite may interleave
  an action burst (pre-existing exposure, not widened in
  kind).
- mat_gate set: 15 types, same list as old chain (pinned);
  `t` is getType() enum, hashable as before (by_type[t]
  already keyed on it). ✓
- stocks.walk: numbers only, nested table like garments;
  assembler reads it defensively (dict/int/not-bool),
  malformed values render nothing (tested). No consumer
  validates stocks keys strictly (grep: trends/assembler
  read named keys). ✓
- Untrusted input: walk comes from Lua JSON; assembler
  type-checks before formatting. Collect fake-client tests
  cover timeout/ok=false/garbage for the shared file. ✓
- Pin updates (brewable decode string, in_building counts,
  boulder gate shape) preserve the original assertions'
  intent; brewable pin was already failing on main. ✓

## Not done, deliberately

Slow-cadence items split, cross-tick id cache, inverted
inventory walk — rejected in PROOF.md consumer audit.
Full offline suite + live A/B are coordinator merge gates.
