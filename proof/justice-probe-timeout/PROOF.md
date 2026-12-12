# justice-probe-timeout — bounded justice probe

Offline only. No DF/daemon/scratch started, live stack untouched.
Base main 3000402. No scratch stack was started, so no teardown.

## Problem

Live `collect_timing` 2026-12-11 (fort year 341):
`probe_justice.lua` 30,031 ms and errored (30 s RPC timeout),
`stocks.lua` 22,959 ms, jobs 3,428, units 1,628, buildings 811.
The justice probe ran in the full collect AND the poller lite
collect. Root: `world.crimes.all` + `world.incidents.all` are
unbounded history, and the probe full-recorded every element
(~25 `dfh_try` pcalls + `dfh_dump` + witness walk + JSON each).

## Consumer audit (why this bound, not slow cadence/cache)

Grepped all consumers of `state["justice"]`:

- attention: OPEN crimes only (`flags.sentenced ~= true`) via
  `summarize_case(crime, incidents, citizens)` (incident joined
  by `crime_id` or the crime's `incident_id`), active
  punishments (downgrade), officers (no-sheriff), jail +
  `justice_active`.
- snapshot lines: same, capped at 3.
- planner: punishments + jail + `justice_active` (+ mandates,
  separate section). No appoint/convict step exists.
- events (`justice_event`): new-crime diff by id, new-punishment
  diff by tuple. A new crime is at the END of `crimes.all`,
  sentenced or not (mandate crimes auto-convict).
- diary/assembler: no justice reads. `raw` dumps: no reader
  (validator pass-through only; kept for shown records).

Nobody reads sentenced-crime history or non-crime incidents.
Slow cadence / cross-tick caching would still pay the unbounded
walk on refresh and would stale the sheriff/jail/punishment
decisions between refreshes; bounding the walk's expensive part
keeps every collect fresh. Chosen: bound in the probe.

## Fix

`probe_justice.lua` (caps are Lua constants):

- Crimes: one lean pass reading only `flags.sentenced` per
  crime (one pcall, pre-defined function, no closures, no
  per-crime table alloc — parallel-array queues). Full records
  (identical builder/shape as before, plus `witness_count`)
  only for the last **100 open** crimes + last **50 crimes
  overall** (recent window: a crime created AND sentenced
  between polls still fires the new-crime event). Unreadable
  `sentenced` counts as open (unknown is surfaced).
- Incidents: one lean pass reading only `id` + `crime_id`;
  full records only for incidents linked to a shown crime,
  capped **300**.
- Punishments: first **200** of the active queue full-recorded
  (earliest sentence = downgrade-urgent end); total counted.
- Witnesses/victims per record capped **20**, true total in
  `witness_count` / `victim_count`.
- Dropped history explicit: `justice.counts` =
  `{crimes_total, crimes_open_total, crimes_shown,
  incidents_total, incidents_matched, incidents_shown,
  punishments_total, punishments_shown, crimes_truncated,
  incidents_truncated, punishments_truncated}`.
  `parse_justice_probe` validates it strictly (shown counts
  must match carried lists, totals cover shown, flags agree
  with totals, `crimes_open_total` covers open crimes carried;
  malformed table in tests). Older sections without `counts`
  synthesise it from their complete lists.
- Surfacing: snapshot first case line carries
  "(+N older open case(s) not listed; M open in total)"
  (suffixed, not a leading line — attention maps `lines[i]`
  to the i-th open case); first punishment line likewise.
  Attention adds ONE P1 aggregate item for hidden open cases /
  punishments. Sheriff/jail decisions therefore see the true
  backlog, not just the window.
- Witness totals: `detect_new_crimes` and `summarize_case`
  use `witness_count` when present; summary marks a capped
  count "63+ witness(es)" and returns
  `witness_count`/`witnesses_truncated`.
- Window-aware event diff: when the previous section was
  crimes-truncated, an older open crime re-entering the window
  as the backlog shrinks is suppressed (id not above the
  previous shown maximum; recent window always shows the
  newest crimes, ids allocated in creation order — first live
  crime id 0). Punishments have no id, so after a truncated
  queue punishment events are suppressed for that transition
  (re-entry indistinguishable from new); the truncation is
  surfaced by attention/snapshot instead. Untruncated diffs
  are byte-for-byte the old behaviour.
- Section failure: already isolated by `collect()` (error
  recorded, other sections kept, stale-reply reset) — now
  pinned by tests for justice timeout / `ok=false` / garbage
  payloads specifically.

Residual floor: the lean passes still walk both history
vectors (one pcall + 1–2 field reads per element). That is
the floor until a length/index read for `crimes.all` /
`incidents.all` is live-verified (the probe header records
`#vec` as not working on these userdata vectors; other
vectors in the codebase do support `#`, so this is worth one
live probe — if `#world.incidents.all` and reverse indexing
work, the incident pass can early-exit once every shown
crime's incident is found). Expected: the expensive part
(full records + dumps + JSON for all history) drops from
unbounded to ≤150 crimes + ≤300 incidents + ≤200 punishments;
the walk itself should be orders of magnitude under the old
per-element cost. Live A/B below measures it — no number is
claimed offline.

## stocks.lua (23 s): two safe memoisation wins

Same pattern as the landed brewability/material-token caches,
pure functions within one collect, output identical by
construction:

- `isCitizen(holder)` cached by holder unit id and the wagon
  verdict by holder building id — `is_trader_held` ran both
  per IN_PLAY item; thousands of items share a handful of
  holders. The container/holder walks stay per-item.
- Armor level cached by subtype (was a `dfh_try` closure +
  raw walk per armor item; failure still counts as armor,
  subtype read still guarded).

Not attempted: `getContainer`/`getHolderUnit`/
`getHolderBuilding` per item (the trader filter's core walk)
and `add_mat` material reads — no obviously-safe bound
without changing semantics. If stocks stays >10 s after this,
the next lever is a slow-cadence/cached stocks section, which
is a snapshot-freshness design call, not a local fix.

## Tests

- New `tests/test_justice_probe_timeout.py` (15 tests, 13
  subtests): counts round-trip + synthesised old-section
  counts + 10-case malformed counts table; capped witness
  totals (detect/summarize/malformed); window event diff
  (re-entry suppressed, genuine new above max fires,
  untruncated unchanged, punishment suppression + untruncated
  fires); snapshot hidden-open suffix + line mapping;
  attention aggregate item + absent when nothing hidden;
  collect survives justice timeout/error/garbage with other
  sections intact and section_ms recorded; Lua source-shape
  pins (caps, lean reads, counts fields, stocks caches — no
  Lua interpreter in the test env).
- Focused suites: new file + test_justice + test_attention +
  test_observe 256 passed; test_events + test_planner 666
  passed; test_tick_collect_latency included in an earlier
  250-passed run. Ruff clean on touched Python files.
- Full offline suite not run (focused per task); coordinator
  merge gate should run the AGENTS.md offline invocation +
  the live A/B below.

## Live A/B for the coordinator

1. Deploy branch, restart daemon only (no DF restart). Read
   journal `collect_timing`: expect `probe_justice.lua` far
   under the 30 s timeout (was 30,031 ms + error) in both
   full and poller lite collects; `stocks.lua` down from
   22,959 ms by whatever the holder/armor caches save.
2. Snapshot justice section present (no section error);
   `counts` totals plausible for year 341 (crimes/incidents
   totals ≫ shown, truncation flags true); open-case lines /
   attention aggregate match `crimes_open_total`.
3. Verify crime ids are creation-ordered on the fort (max
   shown id vs `crimes_total`; recent window ids ascending) —
   the re-entry guard rests on it.
4. Optional probe: `#df.global.world.incidents.all` and
   reverse indexing — if they work, file the early-exit
   follow-up for the lean incident pass.
5. Stocks headlines/by_material unchanged vs pre-deploy tick
   (memoisation equivalence), garment counts unchanged.
