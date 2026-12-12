# Self-review — trading-probe-latency

Re-read the full diff as critic before commit.

- Gate placement: `_at_depot_caravan` reads poller cache
  (cheap, no RPC) and now runs before sell derivation;
  caravan value in the returned cache is unchanged. Depot
  detection unchanged (buildings list/dict handling untouched).
- `trade_possible` defaults True so direct callers/tests keep
  old behaviour; only `_compute_trading` gates.
- Failure path: goods held → build from stale (status names
  it); no goods → None + status. Build failure still None.
  Exactly one trading_error per attempt (stamp before probe,
  unchanged). Gate stamps nothing — verified by test
  (`_item_values_at` stays -inf).
- Adaptive interval: exponent capped (`min(failures-1, 3)`)
  so a corrupt huge failure count cannot overflow float
  conversion in max(); interval attr validated (bool/str/
  ≤0 → default); bool failure count degrades to 2, harmless.
  Interval is in-memory only — daemon restart resets to
  600 s and `_item_values_at=-inf` probes on first depot
  tick; same as before this track.
- Depot refusal key: trade_stockpile_pos is fail-closed on
  malformed stockpiles (returns None → key carries None);
  malformed ctx still disables caching entirely (try/except).
  A refusal derived under entrance-present=True is served
  while the entrance moves — wagon corridor may be stale
  inside the 1800 s TTL; same staleness class as a cached
  successful plan, and the build action re-verifies.
- probe_ms: depot_plan now records cache hits too (calls=1
  per trading compute, ms≈0 on hits) — a semantics change
  from derivation-only, deliberate and documented in PROOF.
  item_values absent when gated (not zero) so "never ran"
  is distinguishable from "ran fast". _probe_timed/_record
  never raise (existing contract).
- No new endpoints, no Lua changes, no snapshot shape change
  beyond sell_status text and gated sell=None (renders as
  the existing "Sell: uncomputed.").
- Existing tests updated only where behaviour deliberately
  changed (entrance-move signature, gated sell_status); the
  previously-failing stale-goods test on main now passes
  unmodified.
- Ruff clean on touched files. Focused suites green (counts
  in PROOF.md). Full offline suite left to merge gate.

No issues found beyond the documented deliberate changes.
