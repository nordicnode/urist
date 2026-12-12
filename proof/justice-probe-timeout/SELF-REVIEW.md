# justice-probe-timeout — self-review (pre-push gate, offline)

Re-read the full diff as critic. Findings fixed in-branch:

1. `counts.crimes_open_total` was not validated against the
   open crimes actually carried — a counts block could claim
   0 open while carrying open cases, hiding the backlog from
   snapshot/attention. Now `open_shown` is passed to
   `_validate_counts` and the total must cover it; malformed
   case added to the table.
2. stocks armor memoisation initially called
   `it:getSubtype()` unguarded, where the old code had it
   inside `dfh_try` — a throwing subtype read would have
   killed the whole stocks section instead of counting as
   armor. Guard restored; cache keyed only on a read subtype.
3. Lean crime pass allocated a `{idx, ref}` table per history
   element. Queues are now parallel refs/idxs arrays.
4. Synthesised-counts placeholder (`crimes_open_total =
   crimes`, overwritten by caller) replaced by passing the
   real open count in.

Checked, no change:

- Untrusted input: counts/witness_count/victim_count all
  type-checked (bool is not an int), shown-vs-total and
  flag-vs-total contradictions raise; consumers degrade a
  malformed section to no justice items, never a crash
  (attention/planner/snapshot/event paths unchanged there).
- Error paths: justice timeout/`ok=false`/garbage in
  `collect()` records one section error, keeps other
  sections, still records section_ms — pinned by tests.
- Snapshot/attention line mapping: truncation note is a
  suffix on the first case line, so `lines[i]` still maps to
  the i-th open case; second line asserted plain in tests.
- Event diff: untruncated behaviour identical (test);
  truncated re-entry suppressed for crimes, punishment
  events suppressed only after a truncated queue (documented
  trade-off, aggregate attention item covers the backlog).
- Lua: caps are constants; queues track head/tail explicitly
  (no `#` on holed tables); selected crimes merged dedup by
  vector index and sorted back to vector order; incident
  match by either join key `summarize_case` uses; `-1`
  link ids cannot false-match (no crime/incident id is -1);
  officers/guard code untouched; record builders are the old
  bodies plus count fields.
- stocks caches: keyed by unit/building id, pure within one
  collect; `holder.id`/`hb.id` are always ints on DF
  units/buildings (same assumption as existing `it.id`
  reads). No output field changes.
- Docs: OBSERVE.md justice section, observe.py docstrings,
  justice.py module doc updated to the bounded shape; no
  stale "three small vectors" claims left in touched files.

Residual risks (live A/B owns them): lean-pass walk cost on
the real history sizes; crime-id creation-order assumption
behind the re-entry guard; Lua syntax has no offline
interpreter check (source-shape pins only, same as existing
stocks tests).
