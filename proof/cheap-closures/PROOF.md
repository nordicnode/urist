# cheap-closures — RR3-10 / THR-B / LP-14

Branch `track/cheap-closures` off origin/main `c279217`.
No scratch stack was started: RR3-10's bar allows journal-
fixture proof, THR-B/LP-14 are checks against the live
journal/world DBs (read-only). Nothing to tear down.

Evidence: `driver.py` (read-only vs live S2 state dir) +
`evidence.log` (its output, 2026-12-13).

## RR3-10 — outcome_history window loses old open bans: FIXED

`Journal.outcome_history` read only the newest 1000 outcome
events; a still-open ban older than that vanished on daemon
restart. Now it returns the newest `limit` rows PLUS every
older row that still determines the rebuilt state — per
(need, route), the opener of a still-pending expectation and
the verdict that engaged a still-open ban, however old
(`outcome.open_state_row_ids`, ≤2 extra rows/route).
`open_state_row_ids` and `rebuild_outcome` share one row
parse (`_classify_row`) and the same transitions, including
the malformed-failed case (closes pending, engages no ban,
earlier ban stays determining), so relevance and replay
cannot disagree. The scan reads every outcome row (140 on
the live journal at proof time; one row per survival-action
verdict) and returns at most limit + 2/route rows.

Proof:
- `tests/test_outcome_bans_restart.py::TestOutcomeHistoryWindow`
  (live S2 detail shapes from journal ids 5411/5429): ban +
  pending buried under 1500 filler verdicts survive
  `outcome_history()` and a fresh-Planner restart leg; a
  cleared ban does not resurrect; small limit still keeps
  open rows; malformed-input table for `open_state_row_ids`.
- Driver: live journal copy — 140 outcome rows, all returned,
  rebuilds to pending drink:brew, no bans (far-future read).

Same-shape remainder (not this row, named for the register):
`loop_block_history` still reads newest-1000 and
`craft_futility_history` oldest-200; a still-open loop block
older than its window has the same restart-loss shape.

## THR-B — threat ordering (bar 3) + ages (bar 5): CLOSED live; bar 2 remains

Driver scan of the live journal (executed/failed rows only —
deferred/blocked journal immediately, executed rows journal
in finish order = decide() order per planner.tick's batch
comment):

- Bar 3: both P1-threat ticks executed threat first —
  1051 tick 318224: #487 threat:shelter_burrow, #488
  threat:shelter_alert, then #489 P3 burial:order;
  tick 318514: #499 threat:shelter, then #500 P2 food:gather.
- Bar 5: needs:craft deferred ages advance 3215 → 13712 →
  26544 ticks (#965/#968/#971), effective_priority 1
  journaled against static P4.
- Bar 2 remainder: an aged row promoted INTO execution was
  not observed live (the aged P4 effP1 kept deferring behind
  fresh P1 production under the R2-5 static tiebreak).
  THR-B stays OPEN on bar 2 alone.

## LP-14 — year boundary wipes timeline: CLOSED

Live S2 crossed year 1050 → 1051 (boundary abs tick
423763200). Read-only counts (driver/evidence.log):

- trends: 1335 rows before (max 423763199, 1 tick
  pre-boundary), 1355+ after (min +1199 ticks)
- unit_history: 3443 before / 4926+ after, same extremes
- deaths: 69 before / 55 after

Pre-boundary rows survive with the sampler continuous across
the boundary — no `clear_timeline` fired. Honest label:
retrospective counts, not a before/after snapshot pair.
Modulo pollution in retrospective feed rebuilds (HANDOVER
note) is a separate issue, not this row's bar.

## Gate

- Offline suite (exact AGENTS invocation, main-repo venv —
  worktree has none): 9006 passed, 2 skipped, 13 deselected, 1963 subtests (455.87s)
- Ruff: clean on changed files.
- Pre-push self-review: done, no issues. Checked subset-
  replay equivalence (open rows + all recent transitions
  replay to the full-history state; second expected ignored,
  in-window verdict/clear still lifts an old ban, malformed
  failed pops pending without engaging a ban), untrusted
  input (malformed rows/ids/abs_tick never raise), no new
  endpoint, docs/HANDOVER/register updated in the same
  change.
- Register rows RR3-10 / THR-B / LP-14 updated with this
  proof cited / remainder named.
