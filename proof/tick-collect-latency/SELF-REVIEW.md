# Self-review — tick-collect-latency

Re-read the full diff as critic before commit.

## Findings checked

- **Poller suppression starving the detector** — the main risk.
  Mitigated by design: one lite collect per suppression episode
  (allowance claimed only once the game is confirmed paused, so
  an action-burst running poll doesn't spend it), watcher drain
  never suppressed, post-tick + advance-clock samples force.
  Worst case on a no-action tick: detector diffs land one sample
  later than the old every-10 s cadence. Accounting dedup is
  inside the detector and unchanged. Test-pinned.
- **Suppression flag races**: planner thread flips it while a
  poll holds the daemon lock — guarded by its own lock; the
  gate check and allowance claim are each atomic. A poll that
  started before suppression may still collect once — harmless
  (that is the episode's sample in effect).
- **Daemon loop exception safety**: suppression cleared in
  `finally`, including when `_planner_tick` raises; the loop's
  existing except/journal path unchanged. Duck-typed pollers
  without the method are tolerated (`getattr` + callable).
- **`poll_once(force=...)` signature**: all production callers
  updated (post-tick, advance-clock sample); background `_run`
  uses the default. Two test fakes updated to accept `force`.
  Grep confirms no other `poll_once` definitions/callers.
- **Timing journal malformed input**: `_journal_collect_timing`
  / `_journal_tick_timing` validate dict/number shapes (bools
  excluded), journal nothing on malformed input, and swallow
  journal failures — timing can never kill a tick. Test-pinned
  including the malformed table.
- **Section timing keying**: stocks/items share one entry
  (counted once, matching the one RPC); failed sections are
  timed; caravans/water keyed by section (embedded probes).
  `meta.section_ms` is additive — assembler/snapshot content
  untouched, existing observe tests green.
- **Lua source cache**: mtime_ns+size key; edit pickup tested;
  missing file raises as before. Race (edit between stat and
  read) can serve one stale chunk for that call — same as the
  uncached read racing an edit. Thread-safe dict access.
- **stocks.lua memoisation**: brewability keyed by raw index
  (pure); token keyed by (itype, material, index) with the
  BOULDER/ROUGH strip inside the cached value and itype in the
  key, so no cross-type token leakage; decode failure cached
  as `false` = old early return; material reads guarded with
  dfh_try so a raising read skips the stack instead of failing
  the section (caught in review — first cut called
  getMaterial() unguarded in the key). No offline Lua execution
  test exists; live A/B must confirm stocks output unchanged.
- **Phase stamps**: collect stamp includes pause verification;
  derive stamp sits after farm-plan derivation, before the
  frozen-tick guard; planner stamp after the flood-warning
  scan of records. A tick that raises mid-body journals no
  tick_timing (same as no tick-done line today) — acceptable,
  noted in PROOF.
- **No behaviour change to snapshot content**; no new RPCs;
  net RPC change is strictly fewer background collects.

## Not done / owed

- Live A/B (coordinator): tick wall time, collect/tick timing
  rows, detector sampling, stocks equivalence, stop <180 s.
- Full offline suite: focused suites run (observe, bed_count,
  events, parked-poller, daemon, new file); merge gate runs
  the AGENTS.md offline invocation.
- Ranked plan items 1–10 in PROOF.md are not implemented;
  derive_sites/gather caching is the next lever if the A/B
  still shows >180 s ticks.
