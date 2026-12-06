# SELF-REVIEW — gather-family-cold-cache

Pre-push self-review gate (AGENTS.md, Mikey 2026-11-27). Re-read the
full diff as a critic, not as the author. Diff: +31 lines in
`src/dfagent_harness/server/routes_observe.py::snapshot` (one new
block, fresh-collect path, before `assembler.assemble(...)`) plus
new `tests/test_snapshot_gather_cold_cache.py` (6 tests). No other
files changed.

## Gate checklist

- **Untrusted input:** the new block takes none. It reads daemon
  attributes (`_loop_paused`, `_derive_gather_box`) and calls a
  daemon method on the just-collected state dict. No HTTP body,
  query, model reply, or Lua JSON is parsed. The derivation's
  output is consumed by the same guards that already existed:
  `affordances._gather` still requires a tuple box and an int
  count, and a `None` box renders no line. No new parser, no
  new validation surface.
- **Error paths end the right thing:** derivation failure
  (probe error, ReadRefused, anything) is caught by a bare
  `except Exception: pass` and the cache stays cold — the
  snapshot still returns 200 with no gather family, exactly the
  pre-fix behaviour. The comment on the except ("cold cache
  stands") says so. No error is swallowed into a wrong success:
  a failed derivation never yields a guessed box, and the route
  never 503s for a gather-probe failure (the collect itself
  already 503s on its own failures above).
- **No duplicated blocks:** one 10-line derivation block. The
  fc19146 tick-path derivation is a separate call site with a
  different owner and cadence (once per planner tick vs once per
  fetch while paused) — not a copy to dedupe, and merging them
  would couple the route to the tick loop.
- **No stale comments or docs:** the block comment states the
  why (driver mode: no planner tick warms the cache; each fetch
  is one decision tick) and the guard semantics. The adjacent
  `gather_box=` / `gather_brewable_unmarked=` comments still
  describe the same inputs. STATE.md written fresh for this
  track; no doc claims a behaviour the code does not have.
- **New public endpoint:** none. The route already existed; the
  6 offline tests hit it through `_CaptureHandler`, including
  two real-`assemble` rendering tests (family present when
  paused, absent when running). The live BEFORE/AFTER is the
  verification; the unit tests are not presented as verification
  on their own.
- **Malformed-input rule:** no new parser of untrusted input
  (see above). The test file's `_failing_derive` covers the
  failure path offline.

## Critic's findings (and what was done)

1. **First version of the warm-cache test was wrong, not the
   fix.** `test_loop_paused_warm_cache_never_derives` asserted
   cold-only semantics (no derive on a warm cache); the fix
   deliberately re-derives every fetch while paused (freshness).
   The test failed 1/6. I re-checked the design rather than
   weakening the fix: a frozen cache would keep reporting a
   picked-out box after the model gathers from it, and the live
   evidence proves the per-fetch refresh (box moved
   181,159,65,191,169,65 → 31,58,65,41,68,65 and count 501 →
   493 after designate_gather). Test renamed to
   `test_loop_paused_warm_cache_rederives` and now asserts the
   fresh values ride to assemble. 6/6 pass.
2. **First-fetch cost.** The AFTER fetch took 92.2 s vs 79.4 s
   BEFORE (~+13 s, two full-map probe_plants scans + paused_read
   cycles on a cold area cache). Acceptable: fetches in driver
   mode are already 30–90 s, and the derivation is one probe set
   per decision tick — the same cadence the planner tick pays.
   No timeout was lengthened to hide it.
3. **`ruff format --check` is not the gate.** It fails repo-wide
   on pre-existing style (ruff.toml: F rules only, CI runs
   `ruff check src scripts tests`). I ran it once, confirmed the
   diff it wants is overwhelmingly pre-existing lines I did not
   touch, and did not reformat anything — reformatting the file
   would be unrelated churn. `ruff check` is clean on both
   changed files.
4. **Scope held.** No crop/shrub selection changed; the
   unknown-stays-out rule untouched; the sterile-shrub refusal
   (ef5dcb6) untouched (it was correct — see STATE.md); the
   `task:gather` shrubs[0] anchoring untouched; no timeout
   lengthened; no guard weakened. The fix only warms the same
   two cached values the tick already warms, on the one path
   where the tick never runs.
5. **One honest limitation, recorded not hidden.** The AFTER
   snapshot also shows `BLOCKED dig: no derived dig site` — the
   dig-site tick-1 fix (61f55a2) has the same loop-paused
   limitation. Out of scope for this track; named in STATE.md
   for the coordinator, not fixed here.

## Verdict

Pre-push review done, findings above addressed. Uniform
acceptance bar: (1) live verification — BEFORE/AFTER on the
same scratch fort across true restarts, plus the designate
end-to-end; (2) offline suite — 6937 passed, 2 skipped, 13
deselected, 1519 subtests passed in 219.71 s (exact AGENTS.md
invocation); (3) this gate; (4) ruff check clean
(`ruff check src scripts tests`).
