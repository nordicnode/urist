# Self-review — pre-snapshot-latency

Re-read the full diff as critic before commit.

- **Untrusted input**: tick_timing probe_ms journal drops
  non-numeric/bool/negative entries; item-values dump now
  type-checked (non-dict = named failure, was an AttributeError
  path into the generic except); nobles probe type-checked
  before `.get`; thread-reach key requires int thread_units +
  valid buildings fingerprint or no caching; dig memo requires
  all three fingerprints or no memo. Malformed-input tests
  cover the journal, dump, and cache-key paths.
- **Error paths**: every cache fails open to the pre-change
  behaviour (derive/probe fresh). Failures still read unknown
  (nobles), status-named (depot, sell list), or absent
  (thread reach) — never guessed values. `_record_probe_ms`
  never raises into the tick; sink installed only after the
  collect commits and cleared at tick-done (a tick that raises
  mid-body leaves a dead sink that absorbs between-tick probes
  invisibly until the next tick replaces it — timing loss
  only, no behaviour change).
- **Staleness bounds**: depot refusal 600 s / signature change;
  item-values failure 300 s, stale goods named in status;
  thread-reach 3 ticks / 1800 s, key covers stock/loom/layout;
  dig memo same-collect only. All same class as existing
  sites/gather caches; action-time re-verification untouched.
- **Duplication**: reuses `_derivation_cache_fresh`,
  `_buildings_fingerprint`, `_areas_fingerprint`, `_cache_int`
  rather than new cache machinery.
- **Known deliberate changes**: depot multi-block status
  precedence (cheap block named first); stale-goods sell-list
  status text; gather snapshot after a None derivation uses
  previous-tick convention (as warm box already did).
- **Not done**: Lua thread-reach early-break after a reachable
  sample (would change `levels[].tested` evidence — left for
  live equivalence pinning); raising depot/item-values success
  TTLs (probe_ms data first); gather probe-failure backoff
  (partial-box staleness not accepted here).
- One regression caught by existing suite during development:
  dig memo initially keyed on state identity only, breaking
  in-place-mutated state; fixed with the input fingerprint
  and pinned by test.

Verdict: no open issues; live A/B owed (coordinator), full
offline suite owed at merge gate.
