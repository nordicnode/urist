# rr4-1-ages — pre-push self-review

Critic read of the full diff (planner.py, docs/PLANNER.md, new
tests, proof drivers):

- Untrusted input: journal rows are the input. Every rebuild
  path validates types (goal_key str, abs_tick/age int non-bool,
  detail dict, clear-event JSON parsed defensively); malformed
  rows skip or read age 0, never raise, never promote. Pinned
  by the malformed-row table test. No new HTTP endpoint.
- Error paths: Planner construction wraps each rebuild
  (journal failure → empty state, startup never dies); the
  rewind prune is advisory-wrapped in tick() like its loop/craft
  twins; a lost clear event costs one re-check, not a wedge.
- Resurrection checks: closed deferral episodes (later batch,
  same-batch non-deferred row, rewind clear), cleared loop
  blocks, and cleared craft blocks all have explicit
  not-resurrected tests.
- Duplication: loop-key parse factored into `_loop_block_key`,
  shared by history + rebuild; window-plus-opener shape matches
  outcome_history (RR3-10) rather than inventing a third shape.
- Stale docs: PLANNER.md starved-tier note updated; deferred
  queue/init/history docstrings rewritten where they claimed
  per-run ages. One docstring inaccuracy found and fixed in
  review (deferred_history abs_tick).
- Scan cost: histories now scan all block/unblock rows (live
  journal 10+10, one row per engagement/clear) — same trade as
  outcome_history, stated in docstrings.
- Known limits, stated not hidden: an episode whose goal stops
  being emitted while the game tick does not advance (paused
  repeated ticks, same batch tick) can restore with its age
  unchanged — harmless, end-of-tick prune drops it; downtime
  game-tick advance counts toward age (the decision did wait
  that long in game time; that is the THR-B bound working).
- Suite: 9148 passed; 2 failures proven pre-existing/
  environmental (catalog pin fails identically on clean
  origin/main; dfh pid test passes isolated). Not fixed here —
  catalog pin is another track's measured value; coordinator
  to re-pin.

Verdict: no blocking findings. Push track branch only.
