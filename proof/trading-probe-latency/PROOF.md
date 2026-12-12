# trading-probe-latency — gate the item-values walk, bound its reprobe

Offline only. No DF/daemon/scratch started, live stack untouched,
no merge/push. Base main f7f2dcc. No scratch stack was started,
so no teardown.

Live context (coordinator, 2026-12-11): trading probe_ms
126223 ms (1 call) of pre_snapshot 169 s; tick total 276 s,
collect 24 s; no depot/caravan/broker on the fort.

## Diagnosis

1. **The 126 s is the item-values walk.** `probe_item_values.lua`
   walks every IN_PLAY item with ~a dozen DFHack calls each,
   under a 120 s timeout (`observe.run_item_values_dump`).
   126223 ms ≈ 120 s timeout + ~6 s of buy/depot-plan/nobles/
   agreement. It ran regardless of depot/caravan/broker, even
   though the sell list it feeds is snapshot advice only (no
   planner action consumes `sell`; checked planner.py and all
   `_trading_cache` readers). Buy/agreement/sell-build are pure
   linear Python; depot_plan already had nested timing and was
   not the residual.
2. **Why the 600 s caches don't save the tick:** they were
   calibrated for a 60–70 s tick period (comments say so). At
   the live 276 s period, 600 s = reprobe every ~3rd tick, and
   a probe that now exceeds its 120 s timeout fails every
   reprobe, discarding the sell list and burning 120 s for
   nothing. `ITEM_VALUES_FAILURE_BACKOFF_S` (300 s) existed
   but was never wired.
3. **Depot refusal signature churn:** the refusal key repr'd
   the exact entrance (the dig site's stairs, which move as
   digging progresses) and the full stockpile list, so the
   refusal cache missed whenever the dig site shifted —
   plausibly every tick while digging — re-running find_sites
   + wagon probe. Centre (area bbox) and stockpile pos/size
   are stable; entrance was the churn.
4. **Merge loss found:** main's
   `test_stale_goods_served_on_reprobe_failure` was FAILING
   (1 failed, 15 passed in test_pre_snapshot_latency.py) —
   the pre-snapshot track's stale-goods serving was lost
   against the VG-5 attempt-stamp code. Restored here.
5. Nested probe_ms existed for depot_plan (derivation path
   only — cache hits recorded nothing) but not item_values
   or agreement, which is why the 126 s was an unexplained
   residual inside trading.

## Implemented (daemon.py only)

1. **Cheap gate before the expensive probe:** no depot and no
   at-depot caravan → item-values probe never runs, sell=None,
   status "no trade depot or caravan yet (sell list waits;
   item-values probe skipped)", nothing stamped so the first
   depot tick probes immediately. Depot plan still derives
   (that's how the depot gets built); buy/agreement unchanged.
   Broker deliberately not in the gate (hauling to a depot
   before a broker exists is useful).
2. **Adaptive item-values interval:** base 600 s; consecutive
   failures double it (600→1200→2400→3600 cap, also ≥6× the
   failed probe's duration, so a 120 s timeout waits ≥720 s);
   a slow success stretches its reprobe to 6× its duration
   (walk ≤ ~1/6 of wall time however big the fort grows);
   fast success resets. Malformed interval/failure attrs
   recover to defaults.
3. **Stale goods served on probe failure** (restored), status
   names staleness + retry; sell=None only when no goods were
   ever probed.
4. **Coarse depot-refusal signature:** (centre, surface_z,
   entrance-present, trade-stockpile-pos) instead of exact
   entrance + full stockpile repr. Refusal TTL 600→1800 s
   (~7 live ticks; unblock events invalidate via signature,
   terrain-only unblocks wait the TTL as before). Successful
   plan TTL unchanged at 600 s.
5. **Nested probe_ms:** buy_list, depot_plan (now every call,
   cache hits included, calls=1/tick), sell_list, item_values
   (probe only; absent when gated), agreement. Residual
   trading − (buy+depot+sell+agreement) ≈ nobles + overhead;
   sell_list − item_values = pure build.

Snapshot equivalence: gated sell renders "Sell: uncomputed."
exactly as an uncomputed sell always has (pinned by test);
with a depot, sell list is byte-identical across cached ticks
and built by the same code path as before. Deliberate text
changes: gated sell_status, stale-goods sell_status.

## Tests

- New `tests/test_trading_probe_latency.py` (9 tests): gate
  never probes + no stamp + nested probe_ms shape + snapshot
  line, depot probes once then cached-equivalent, caravan-only
  probes, gate→depot probes immediately, failure doubling/cap,
  slow-success stretch + fast reset (fake clock), malformed
  interval recovery, stale status, coarse refusal key
  (unrelated stockpile hits, trade-stockpile move misses, TTL
  expiry misses).
- Updated: pre_snapshot depot test (entrance move now hits —
  deliberate), test_daemon no-depot sell_status expectation.
- Focused: new + pre_snapshot (25), + test_trading (114),
  test_daemon -k trad/depot/sell/nobles (19, 3 subtests),
  depot_probe + trade_screen + valuation (244). Ruff clean
  on touched files. Full offline suite not run (focused per
  task); coordinator merge gate should run the AGENTS.md
  offline invocation — note main already had the one failing
  stale-goods test, now fixed.

## Live A/B for the coordinator

1. Deploy, restart daemon only, 3+ ticks on fort 341 (no
   depot): trading probe_ms should collapse from 126 s to
   depot_plan+buy+agreement+nobles scale; item_values absent
   from probe_ms; sell_status names the gate.
2. If depot_plan then dominates, its nested ms/calls now show
   hit vs derivation; refusal should hit for ~7 ticks unless
   the signature genuinely changes.
3. Once a depot exists: item_values appears at most every
   adaptive interval; if it times out at 120 s, sell_status
   names stale goods (or failure) and the next attempt is
   ≥720 s out, doubling. Next lever if the walk itself must
   succeed on a big fort: Lua-side type filter before the
   expensive per-item calls (never_sell completeness is the
   equivalence risk), not a longer timeout.
